"""Round 2B regression tests for BUG-CORE-06b and BUG-CORE-08 through BUG-CORE-15.

Exercises domain round-trips, QFPYRO/MVR/OFL/DFIX/PatchCSV/OTIO codecs, multi-program
evaluation, ProjectSession/CommandBus dirty & patch_rev tracking, AIService confirmation
policy, MCP & MicroSculpt undo/channel/split/revert semantics, and audio seek/BPM guards.
Zero Qt imports, zero private-attribute reflection.
"""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable
from pathlib import Path

import msgspec
import pygdtf
import pytest

from wubaiji.application import AIRegistry
from wubaiji.application.ai_service import (
    AIService,
    PolicyConfirmationRequiredError,
    PolicyGate,
)
from wubaiji.application.commands import (
    CommandBus,
    InMemoryUndoService,
    UpsertFixtureCommand,
    UpsertTrackCommand,
    get_document_tracks,
    with_document_tracks,
)
from wubaiji.application.live_mixer_service import LiveMixerService, PurePythonMixerBackend
from wubaiji.application.playback_service import PlaybackService, PurePythonTimelineBackend
from wubaiji.application.project_session import ProjectSession
from wubaiji.domain.ai import AIModeRequest, AIPlanProposal
from wubaiji.domain.audio import MusicStructureEvent
from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    DmxFrame,
    DmxMixRequest,
    NetworkConfig,
)
from wubaiji.domain.effects import CurveMapping, CurvePoint, EffectMacroSpec
from wubaiji.domain.enums import DmxLayerId, DmxProtocol, PolicyOutcome, TrackKind
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile, HydraulicNetworkSpec
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.timeline import (
    Clip,
    ClipAudioModRef,
    ClipTiming,
    ClipVisualMediaRef,
    TimelineMarker,
    TimelineProgram,
    Track,
)
from wubaiji.infrastructure.ai import (
    McpRuntimeServices,
    MicroSculptSession,
    WubaijiMcpRuntime,
    preview_micro_sculpt,
)
from wubaiji.infrastructure.audio.capture import AudioEngine, BPMDetector, _fold_bpm_range
from wubaiji.infrastructure.audio.modulator import MusicToEffectBridge
from wubaiji.infrastructure.codecs import (
    DfixFixtureCodec,
    DmxtCodec,
    MvrCodec,
    OflFixtureCodec,
    OtioCodec,
    OtioInterchangeError,
    PatchCsvCodec,
    QfpyroCodec,
)
from wubaiji.infrastructure.codecs.visual_media_codec import flatten_qfpyro_doc
from wubaiji.ports.fakes import FakeAIProvider, FakeClock, FakeDmxTransport, FakeEventBus, FakeRender3DHost
from wubaiji.ports.registries import IAIProvider

_REPO_ROOT = Path(__file__).resolve().parents[2]
_EXAMPLES_DIR = _REPO_ROOT / "examples"


def _dmx_bytes(values: dict[int, int]) -> bytes:
    buf = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    for idx, val in values.items():
        buf[idx] = val & 0xFF
    return bytes(buf)


def _dmx_mask(indices: list[int]) -> bytes:
    buf = bytearray(DMX_CHANNELS_PER_UNIVERSE)
    for idx in indices:
        buf[idx] = 1
    return bytes(buf)


def _make_mcp_runtime(
    doc: ProjectDocument | None = None,
    *,
    bind_session_undo: bool = True,
) -> tuple[WubaijiMcpRuntime, ProjectSession, InMemoryUndoService, LiveMixerService]:
    clock = FakeClock()
    bus = FakeEventBus()
    undo = InMemoryUndoService(clock=clock)
    session = ProjectSession(
        initial_document=doc or ProjectDocument(),
        undo_service=undo if bind_session_undo else None,
        event_bus=bus,
        clock=clock,
    )
    mixer = LiveMixerService(
        transport=FakeDmxTransport(),
        backend=PurePythonMixerBackend(),
        event_bus=bus,
        clock=clock,
    )
    playback = PlaybackService(mixer=mixer, backend=PurePythonTimelineBackend(), event_bus=bus, clock=clock)
    playback.load_project(session.document)
    runtime = WubaijiMcpRuntime(
        McpRuntimeServices(
            session=session,
            playback=playback,
            mixer=mixer,
            undo=undo,
            render3d=FakeRender3DHost(),
            event_bus=bus,
        )
    )
    return runtime, session, undo, mixer


# =============================================================================
# BUG-CORE-06b: MCP _mutate() and MicroSculptSession.confirm() atomic Undo/Redo
# =============================================================================


@pytest.mark.unit
@pytest.mark.parametrize("bind_session_undo", [True, False], ids=["wired_session", "detached_session"])
def test_r2_bug_core_06b_mcp_sequential_mutations_undo_redo_no_skip_or_loss(bind_session_undo: bool) -> None:
    prof = FixtureProfile(id="p1", name="Pump 1ch", channel_count=1, channels=("pump",))
    initial = ProjectDocument(
        fixture_profiles=(prof,),
        fixtures=(
            FixtureInstance(id="f1", def_id="p1", name="P1", universe=1, start_channel=1),
            FixtureInstance(id="f2", def_id="p1", name="P2", universe=1, start_channel=2),
        ),
    )
    runtime, session, _undo, _mixer = _make_mcp_runtime(initial, bind_session_undo=bind_session_undo)

    # Sequential MCP mutations: 2 -> 3 -> 4 fixtures
    rev = str(session.document.revision)
    runtime.call_tool(
        "patch_fixtures",
        {"fixture_def_id": "p1", "count": 1, "name_prefix": "AddedA", "universe": 1, "revision": rev},
    )
    assert len(session.document.fixtures) == 3

    rev = str(session.document.revision)
    runtime.call_tool(
        "patch_fixtures",
        {"fixture_def_id": "p1", "count": 1, "name_prefix": "AddedB", "universe": 1, "revision": rev},
    )
    assert len(session.document.fixtures) == 4

    # 1st undo: 4 -> 3 (must NOT skip 3!), 2nd undo: 3 -> 2
    u1 = runtime.call_tool("history", {"action": "undo", "revision": str(session.document.revision)})
    assert u1["result"]["applied"] is True
    assert len(session.document.fixtures) == 3

    u2 = runtime.call_tool("history", {"action": "undo", "revision": str(session.document.revision)})
    assert u2["result"]["applied"] is True
    assert len(session.document.fixtures) == 2

    # 1st redo: 2 -> 3, 2nd redo: 3 -> 4 (must NOT lose latest edit!)
    r1 = runtime.call_tool("history", {"action": "redo", "revision": str(session.document.revision)})
    assert r1["result"]["applied"] is True
    assert len(session.document.fixtures) == 3

    r2 = runtime.call_tool("history", {"action": "redo", "revision": str(session.document.revision)})
    assert r2["result"]["applied"] is True
    assert len(session.document.fixtures) == 4


@pytest.mark.unit
@pytest.mark.parametrize("bind_session_undo", [True, False], ids=["wired_session", "detached_session"])
def test_r2_bug_core_06b_micro_sculpt_sequential_confirm_undo_redo(bind_session_undo: bool) -> None:
    prof = FixtureProfile(id="p_rgb", name="RGB", channel_count=4, channels=("dimmer", "R", "G", "B"))
    fx = FixtureInstance(id="fx_1", def_id="p_rgb", name="Spot 1", universe=1, start_channel=1)
    doc = ProjectDocument(fixture_profiles=(prof,), fixtures=(fx,))
    undo = InMemoryUndoService()
    session = ProjectSession(initial_document=doc, undo_service=undo if bind_session_undo else None)
    cmd_bus = CommandBus(session, undo)
    mixer = LiveMixerService(backend=PurePythonMixerBackend())
    sculpt = MicroSculptSession(session=session, undo_service=undo, mixer=mixer)

    # First confirm: dimmer -> 120
    prev1 = preview_micro_sculpt(
        ("fx_1",), {("fx_1", "dimmer"): 0}, {"decision": "review", "edits": [{"op": "set", "ch": "dimmer", "v": 120}]}
    )
    sculpt.stage(prev1)
    sculpt.confirm(label="Sculpt 1")
    assert session.document.substores.programmer_state.extra["sculpted_cells"]["fx_1:dimmer"] == 120

    # Second confirm: dimmer -> 240
    prev2 = preview_micro_sculpt(
        ("fx_1",), {("fx_1", "dimmer"): 120}, {"decision": "review", "edits": [{"op": "set", "ch": "dimmer", "v": 240}]}
    )
    sculpt.stage(prev2)
    sculpt.confirm(label="Sculpt 2")
    assert session.document.substores.programmer_state.extra["sculpted_cells"]["fx_1:dimmer"] == 240

    # Undo 1 -> 120, Undo 2 -> base (no sculpted_cells)
    cmd_bus.undo()
    assert session.document.substores.programmer_state.extra["sculpted_cells"]["fx_1:dimmer"] == 120
    cmd_bus.undo()
    assert "sculpted_cells" not in session.document.substores.programmer_state.extra

    # Redo 1 -> 120, Redo 2 -> 240
    cmd_bus.redo()
    assert session.document.substores.programmer_state.extra["sculpted_cells"]["fx_1:dimmer"] == 120
    cmd_bus.redo()
    assert session.document.substores.programmer_state.extra["sculpted_cells"]["fx_1:dimmer"] == 240


# =============================================================================
# BUG-CORE-08: Domain legacy .dmxt round-trip fields, falsy zeros, JSON null
# =============================================================================


@pytest.mark.unit
def test_r2_bug_core_08_domain_legacy_roundtrip_zeros_and_null_guards() -> None:
    # NetworkConfig: grand_master_gain & sacn_priority=0 preserved
    net = NetworkConfig(
        protocol=DmxProtocol.SACN,
        sacn_priority=0,
        grand_master_gain=0.42,
    )
    net_rt = NetworkConfig.from_legacy_dict(net.to_legacy_dict())
    assert net_rt.sacn_priority == 0
    assert net_rt.grand_master_gain == pytest.approx(0.42)
    assert NetworkConfig.from_legacy_dict({"sacn_priority": None, "grand_master_gain": 0.0}).sacn_priority == 100
    assert NetworkConfig.from_legacy_dict({"grand_master_gain": 0.0}).grand_master_gain == 0.0

    # FixtureProfile: gdtf_type_id, device_library_id, family preserved
    prof = FixtureProfile(
        id="fp_1",
        name="Jet Pro",
        channel_count=2,
        channels=("pump", "valve"),
        gdtf_type_id="gdtf-uuid-001",
        device_library_id="devlib-001",
        family="fountain",
    )
    prof_rt = FixtureProfile.from_legacy_dict(prof.to_legacy_dict())
    assert prof_rt.gdtf_type_id == "gdtf-uuid-001"
    assert prof_rt.device_library_id == "devlib-001"
    assert prof_rt.family == "fountain"

    # FixtureInstance: hydraulic preserved (including explicit 0.0 alc_gain)
    hyd = HydraulicNetworkSpec(
        water_input_ids=("pump_1", "pump_2"),
        pipe_loss=0.15,
        check_valve_decay=0.05,
        alc_enabled=True,
        alc_target_id="nozzle_1",
        alc_gain=0.0,
    )
    fx = FixtureInstance(id="fx_1", def_id="fp_1", name="Nozzle 1", hydraulic=hyd)
    fx_rt = FixtureInstance.from_legacy_dict(fx.to_legacy_dict())
    assert fx_rt.hydraulic == hyd

    # EffectMacroSpec: curve preserved
    curve = CurveMapping(points=(CurvePoint(0.0, 0.0), CurvePoint(128.0, 200.0), CurvePoint(255.0, 255.0)))
    macro = EffectMacroSpec(
        key="macro_1", label="Intensity", min_value=0.0, max_value=1.0, default_value=0.0, curve=curve
    )
    macro_rt = EffectMacroSpec.from_legacy_dict(macro.to_legacy_dict())
    assert macro_rt.curve == curve
    assert macro_rt.default_value == 0.0

    # Clip: visual_media & audio_mod preserved
    vm = ClipVisualMediaRef(
        media_kind=TrackKind.FIREWORK,
        asset_id="asset_fw_1",
        start_us=1000,
        duration_us=5_000_000,
        water_reflection_enabled=True,
    )
    am = ClipAudioModRef(enabled=True, modulation_track_id="mod_1", rule_ids=("r1", "r2"), wet=0.0)
    clip = Clip(id="c_media", track_id="t1", visual_media=vm, audio_mod=am)
    clip_rt = Clip.from_legacy_dict(clip.to_legacy_dict())
    assert clip_rt.visual_media == vm
    assert clip_rt.audio_mod == am

    # Clip JSON null guards & falsy-zero vs None distinction
    null_clip = Clip.from_legacy_dict(
        {
            "id": "c_null",
            "track_id": "t1",
            "motor_limit_scale": None,
            "pump_master_scale": None,
            "light_tracking_threshold": None,
            "light_tracking_attack": 0.0,
            "light_tracking_release": 0.0,
            "light_tracking_max_brightness": 0,
            "precharge_lead_ms": 0.0,
            "precharge_level": None,
            "motor_force_accel": None,
            "motor_force_cruise": None,
            "motor_force_decel": None,
            "motor_transition_phase_amount": None,
        }
    )
    assert null_clip.post.motor_limit_scale == pytest.approx(1.0)
    assert null_clip.post.pump_master_scale == pytest.approx(1.0)
    assert null_clip.light_tracking.threshold == 128
    assert null_clip.light_tracking.attack == pytest.approx(0.01)
    assert null_clip.light_tracking.release == pytest.approx(0.01)
    assert null_clip.light_tracking.max_brightness == 0
    assert null_clip.post.precharge_lead_ms == 0.0
    assert null_clip.post.precharge_level == 13
    assert null_clip.post.motor_force_accel == pytest.approx(0.2)
    assert null_clip.post.motor_force_cruise == pytest.approx(0.6)
    assert null_clip.post.motor_force_decel == pytest.approx(0.2)
    assert null_clip.post.motor_transition_phase_amount == pytest.approx(1.0)

    # Explicit zero overrides preserved cleanly
    zero_clip = Clip.from_legacy_dict(
        {
            "id": "c_zero",
            "track_id": "t1",
            "motor_limit_scale": 0.0,
            "pump_master_scale": 0.0,
            "light_tracking_threshold": 0,
            "precharge_level": 0,
            "motor_force_accel": 0.0,
            "motor_transition_phase_amount": 0.0,
        }
    )
    assert zero_clip.post.motor_limit_scale == 0.0
    assert zero_clip.post.pump_master_scale == 0.0
    assert zero_clip.light_tracking.threshold == 0
    assert zero_clip.post.precharge_level == 0
    assert zero_clip.post.motor_force_accel == 0.0
    assert zero_clip.post.motor_transition_phase_amount == 0.0


@pytest.mark.unit
def test_r2_bug_core_08_all_five_examples_dmxt_roundtrip_cleanly() -> None:
    codec = DmxtCodec()
    dmxt_files = sorted(_EXAMPLES_DIR.glob("*.dmxt"))
    assert len(dmxt_files) == 5
    for path in dmxt_files:
        imp1 = codec.decode(path.read_bytes())
        assert imp1.warnings == ()
        enc = codec.encode(imp1.document)
        imp2 = codec.decode(enc.payload)
        assert imp2.warnings == ()
        assert imp1.document == imp2.document


# =============================================================================
# BUG-CORE-09: QFPYRO falsy-zero overrides & drift-free lossless round-trip
# =============================================================================


@pytest.mark.unit
def test_r2_bug_core_09_qfpyro_zero_fields_and_drift_free_roundtrip() -> None:
    # 1) flatten_qfpyro_doc preserves explicit 0.0 fields
    flat = flatten_qfpyro_doc(
        {
            "format": "qfpyro",
            "version": "1.0",
            "name": "ZeroTest",
            "atmosphere": {"smoke_scale": 0.0, "flash_scale": 0.0},
            "racks": [{"id": "r1", "count": 3, "origin": [5.0, 0.0, 0.0], "span_m": 0.0}],
            "effects": {"e1": {"pattern": "peony", "color": "#ff0000", "smoke_density": 0.8, "flash_intensity": 2.0}},
            "salvos": [
                {"rack_id": "r1", "effect_id": "e1", "mode": "fan", "time": 1.0, "angle_spread_deg": 0.0},
                {"rack_id": "r1", "effect_id": "e1", "mode": "chase_lr", "time": 2.0, "interval_s": 0.0},
            ],
        }
    )
    events = flat["events"]
    assert len(events) == 6
    # Rack span_m=0.0 keeps all 3 slots at origin x=5.0 (not spread across 24.0m)
    assert all(ev["position"][0] == pytest.approx(5.0) for ev in events)
    # Fan angle_spread_deg=0.0 stays 0.0 (not 35.0)
    assert all(ev["angle_deg"][2] == pytest.approx(0.0) for ev in events[:3])
    # Chase interval_s=0.0 keeps all 3 events at t=2.0 (not +0.08s steps)
    assert all(ev["time"] == pytest.approx(2.0) for ev in events[3:])
    # smoke_scale=0.0 and flash_scale=0.0 scale smoke_density & flash_intensity to 0.0
    assert all(ev["smoke_density"] == pytest.approx(0.0) for ev in events)
    assert all(ev["flash_intensity"] == pytest.approx(0.0) for ev in events)

    # 2) Repeated decode -> encode -> decode has zero time/altitude drift and preserves 12 extended params
    codec = QfpyroCodec()
    src = {
        "format": "qfpyro",
        "version": "1.0",
        "name": "Precision Aerial",
        "duration_s": 12.0,
        "events": [
            {
                "id": "shell_1",
                "time": 2.0,
                "pattern": "crossette",
                "color": "#ff3300",
                "color_end": "#00ff00",
                "position": [1.5, 2.0, -3.0],
                "height_m": 40.0,
                "duration_s": 2.5,
                "count": 320,
                "spread": 11.5,
                "radius": 0.06,
                "trail_seconds": 0.4,
                "drag": 1.25,
                "glitter": 1.5,
                "smoke_density": 0.75,
                "flash_intensity": 3.5,
                "sub_burst_count": 6,
                "sub_burst_delay": 0.7,
                "ring_axis": [0.0, 1.0, 0.0],
                "strobe_hz": 14.0,
                "seed": 4242,
            }
        ],
    }
    doc1 = codec.decode(json.dumps(src).encode("utf-8")).document
    rt1_payload = codec.encode(doc1).payload
    rt1_json = json.loads(rt1_payload.decode("utf-8"))
    ev1 = rt1_json["events"][0]

    doc2 = codec.decode(rt1_payload).document
    rt2_payload = codec.encode(doc2).payload
    rt2_json = json.loads(rt2_payload.decode("utf-8"))
    ev2 = rt2_json["events"][0]

    for ev in (ev1, ev2):
        assert ev["time"] == pytest.approx(2.0, abs=1e-3)
        assert ev["position"] == pytest.approx([1.5, 2.0, -3.0], abs=1e-3)
        assert ev["height_m"] == pytest.approx(40.0, abs=1e-3)
        assert ev["color_end"].lower() == "#00ff00"
        assert ev["glitter"] == pytest.approx(1.5)
        assert ev["smoke_density"] == pytest.approx(0.75)
        assert ev["flash_intensity"] == pytest.approx(3.5)
        assert ev["sub_burst_count"] == 6
        assert ev["sub_burst_delay"] == pytest.approx(0.7)
        assert ev["ring_axis"] == pytest.approx([0.0, 1.0, 0.0])
        assert ev["strobe_hz"] == pytest.approx(14.0)
        assert ev["spread"] == pytest.approx(11.5)
        assert ev["radius"] == pytest.approx(0.06)
        assert ev["trail_seconds"] == pytest.approx(0.4)
        assert ev["drag"] == pytest.approx(1.25)
        assert ev["seed"] == 4242


# =============================================================================
# BUG-CORE-10: MVR multi-mode GDTF, OFL multi-profile, DFIX, Patch CSV, OTIO
# =============================================================================


def _build_two_mode_gdtf(tmp_path: Path) -> bytes:
    fx = pygdtf.FixtureType()
    fx.name = fx.short_name = fx.long_name = "DualModeFixture"
    fx.manufacturer = "TestCo"
    fx.description = "Two-mode fixture"
    fx.fixture_type_id = "11111111-2222-3333-4444-555555555555"
    fx.geometries = [pygdtf.Geometry(name="Body")]
    fx.feature_groups = [
        pygdtf.FeatureGroup(
            name="Dimmer",
            pretty="Dimmer",
            features=[pygdtf.Feature(name="Dimmer")],
        ),
        pygdtf.FeatureGroup(
            name="Color",
            pretty="Color",
            features=[pygdtf.Feature(name="RGB")],
        ),
    ]
    attrs = [
        ("Dimmer", "Dimmer.Dimmer"),
        ("ColorAdd_R", "Color.RGB"),
        ("ColorAdd_G", "Color.RGB"),
        ("ColorAdd_B", "Color.RGB"),
    ]
    for name, feat in attrs:
        fx.attributes.append(pygdtf.Attribute(name=name, pretty=name, feature=pygdtf.NodeLink("FeatureGroups", feat)))

    def _ch(offset: int, attr: str) -> pygdtf.DmxChannel:
        link = pygdtf.NodeLink("Attributes", attr)
        return pygdtf.DmxChannel(
            offset=[offset],
            geometry="Body",
            logical_channels=[
                pygdtf.LogicalChannel(
                    attribute=link, channel_functions=[pygdtf.ChannelFunction(name=attr, attribute=link)]
                )
            ],
        )

    fx.dmx_modes = [
        pygdtf.DmxMode(name="ModeA_1ch", geometry="Body", dmx_channels=[_ch(1, "Dimmer")]),
        pygdtf.DmxMode(
            name="ModeB_3ch",
            geometry="Body",
            dmx_channels=[_ch(1, "ColorAdd_R"), _ch(2, "ColorAdd_G"), _ch(3, "ColorAdd_B")],
        ),
    ]
    out_path = tmp_path / "DualModeFixture.gdtf"
    pygdtf.FixtureTypeWriter(fx).write_gdtf(out_path)
    return out_path.read_bytes()


@pytest.mark.unit
def test_r2_bug_core_10_five_codec_fixes(tmp_path: Path) -> None:
    # (1) MvrCodec matches fixture <GDTFMode> across all GDTF modes
    gdtf_bytes = _build_two_mode_gdtf(tmp_path)
    gsd_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<GeneralSceneDescription verMajor="1" verMinor="6">'
        b'<Scene><Layers><Layer name="Stage"><ChildList>'
        b'<Fixture name="F_ModeA" uuid="aaaaaaaa-0000-0000-0000-000000000001">'
        b"<GDTFSpec>DualModeFixture.gdtf</GDTFSpec><GDTFMode>ModeA_1ch</GDTFMode>"
        b'<Addresses><Address break="0">1.001</Address></Addresses>'
        b"</Fixture>"
        b'<Fixture name="F_ModeB" uuid="aaaaaaaa-0000-0000-0000-000000000002">'
        b"<GDTFSpec>DualModeFixture.gdtf</GDTFSpec><GDTFMode>ModeB_3ch</GDTFMode>"
        b'<Addresses><Address break="0">1.010</Address></Addresses>'
        b"</Fixture>"
        b"</ChildList></Layer></Layers></Scene></GeneralSceneDescription>"
    )
    mvr_buf = io.BytesIO()
    with zipfile.ZipFile(mvr_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("GeneralSceneDescription.xml", gsd_xml)
        zf.writestr("DualModeFixture.gdtf", gdtf_bytes)
    mvr_doc = MvrCodec().decode(mvr_buf.getvalue()).document
    fx_a = next(f for f in mvr_doc.fixtures if f.name == "F_ModeA")
    fx_b = next(f for f in mvr_doc.fixtures if f.name == "F_ModeB")
    prof_a = mvr_doc.get_fixture_profile(fx_a.def_id)
    prof_b = mvr_doc.get_fixture_profile(fx_b.def_id)
    assert prof_a is not None
    assert prof_a.channels == ("dimmer",)
    assert prof_b is not None
    assert prof_b.channels == ("R", "G", "B")

    # (2) OflFixtureCodec multi-profile round-trip via {"ofl_fixtures": [...]}
    ofl_codec = OflFixtureCodec()
    ofl_doc = ProjectDocument(
        fixture_profiles=(
            FixtureProfile(id="p1", name="Par 3ch", channel_count=3, channels=("R", "G", "B")),
            FixtureProfile(id="p2", name="Spot 2ch", channel_count=2, channels=("dimmer", "motor_x")),
        )
    )
    ofl_bytes = ofl_codec.encode(ofl_doc).payload
    assert ofl_codec.sniff(ofl_bytes, "library.json") is True
    ofl_re = ofl_codec.decode(ofl_bytes).document
    assert len(ofl_re.fixture_profiles) == 2
    assert ofl_re.fixture_profiles[0].channels == ("R", "G", "B")
    assert ofl_re.fixture_profiles[1].channels == ("dimmer", "motor_x")

    # (3) DfixFixtureCodec preserves channel defaults via <ControlData DMXHomeValue> and accepts JSON list
    dfix_codec = DfixFixtureCodec()
    dfix_doc = ProjectDocument(
        fixture_profiles=(
            FixtureProfile(
                id="dfix_1",
                name="Motor Head",
                channel_count=2,
                channels=("motor_x", "function_1"),
                function_channel_defaults={"motor_x": 128, "function_1": 77},
            ),
        )
    )
    dfix_rt = dfix_codec.decode(dfix_codec.encode(dfix_doc).payload).document
    assert dfix_rt.fixture_profiles[0].function_channel_defaults == {"motor_x": 128, "function_1": 77}

    json_list_bytes = json.dumps([dfix_doc.fixture_profiles[0].to_legacy_dict()]).encode("utf-8")
    dfix_list_rt = dfix_codec.decode(json_list_bytes).document
    assert len(dfix_list_rt.fixture_profiles) == 1
    assert dfix_list_rt.fixture_profiles[0].name == "Motor Head"

    # (4) PatchCsvCodec preserves stage depth (pos_y / world_z) cleanly across encode -> decode
    csv_codec = PatchCsvCodec()
    csv_src = ProjectDocument(
        fixture_profiles=(FixtureProfile(id="p_jet", name="Jet", channel_count=1, channels=("valve",)),),
        fixtures=(
            FixtureInstance(
                id="fx_depth",
                def_id="p_jet",
                name="Jet 1",
                universe=1,
                start_channel=1,
                pos_x=120.0,
                pos_y=500.0,
                pos_z=0.0,
                world_x=120.0,
                world_z=500.0,
            ),
            FixtureInstance(
                id="fx_pos_only",
                def_id="p_jet",
                name="Jet 2",
                universe=1,
                start_channel=2,
                pos_x=-80.0,
                pos_y=350.0,
                pos_z=0.0,
                world_x=0.0,
                world_z=0.0,
            ),
        ),
    )
    csv_rt = csv_codec.decode(csv_codec.encode(csv_src).payload).document
    assert csv_rt.fixtures[0].pos_x == pytest.approx(120.0)
    assert csv_rt.fixtures[0].pos_y == pytest.approx(500.0)
    assert csv_rt.fixtures[0].world_z == pytest.approx(500.0)
    assert csv_rt.fixtures[0].pos_z == pytest.approx(0.0)
    assert csv_rt.fixtures[1].pos_x == pytest.approx(-80.0)
    assert csv_rt.fixtures[1].pos_y == pytest.approx(350.0)
    assert csv_rt.fixtures[1].world_z == pytest.approx(350.0)

    # (5) OtioCodec normalizes named & non-hex marker colors without crashing on decode
    otio_codec = OtioCodec()
    otio_doc = ProjectDocument(
        metadata=ProjectMetadata(name="Markers"),
        markers=(
            TimelineMarker(t=1.0, text="Blue Cue", color="BLUE"),
            TimelineMarker(t=2.0, text="Short Hex", color="#0f8"),
            TimelineMarker(t=3.0, text="Fallback", color="not-a-color"),
        ),
    )
    otio_rt = otio_codec.decode(otio_codec.encode(otio_doc).payload).document
    assert [m.color for m in otio_rt.markers] == ["#6E98D3", "#00ff88", "#FFFFFF"]

    # Invalid raw OTIO metadata RGB still rejected cleanly
    bad_otio = (
        b'{"OTIO_SCHEMA": "Timeline.1", "name": "Bad", "tracks": {"OTIO_SCHEMA": "Stack.1", "children": [], '
        b'"markers": [{"OTIO_SCHEMA": "Marker.2", "name": "X", "color": "WHITE", '
        b'"marked_range": {"OTIO_SCHEMA": "TimeRange.1", '
        b'"start_time": {"OTIO_SCHEMA": "RationalTime.1", "value": 0, "rate": 25}, '
        b'"duration": {"OTIO_SCHEMA": "RationalTime.1", "value": 0, "rate": 25}}, '
        b'"metadata": {"wubaiji.timeline": {"rgb": "BAD_HEX"}}}]}}'
    )
    with pytest.raises(OtioInterchangeError):
        otio_codec.decode(bad_otio)


# =============================================================================
# BUG-CORE-11: Empty active TimelineProgram & empty current_program_id decode
# =============================================================================


@pytest.mark.unit
def test_r2_bug_core_11_empty_active_program_and_dmxt_default_program_id() -> None:
    clip_p1 = Clip(
        id="cl_p1",
        track_id="tr_p1",
        clip_universes=(1,),
        active_channels_by_universe={1: (1,)},
        frames=(DmxFrame(universe=1, timestamp=0.0, data=_dmx_bytes({0: 200})),),
        timing=ClipTiming(start_time=0.0, duration=4.0, source_duration=4.0),
    )
    tr_p1 = Track(id="tr_p1", name="P1 Track", kind=TrackKind.DMX, universes=(1,), clips=(clip_p1,))
    doc = ProjectDocument(
        metadata=ProjectMetadata(name="TwoProgs", current_program_id="p2"),
        tracks=(tr_p1,),  # Stale root tracks from p1 while active p2 is empty!
        programs=(
            TimelineProgram(id="p1", name="Program 1", tracks=(tr_p1,)),
            TimelineProgram(id="p2", name="Empty Program 2", tracks=()),
        ),
    )

    # 1) PlaybackService & PurePythonTimelineBackend must NOT evaluate p1's stale root tracks
    backend = PurePythonTimelineBackend()
    backend.load_document(doc)
    assert backend.evaluate_at(1.0) == {}
    assert PlaybackService.compute_duration(doc) == 0.0

    # 2) get_document_tracks / with_document_tracks respect empty active program
    assert get_document_tracks(doc) == ()
    tr_p2 = Track(id="tr_p2", name="P2 Track", kind=TrackKind.DMX, universes=(1,))
    doc_updated = with_document_tracks(doc, (tr_p2,))
    assert doc_updated.programs[0].tracks == (tr_p1,)
    assert doc_updated.programs[1].tracks == (tr_p2,)
    assert doc_updated.tracks == (tr_p2,)

    # Legacy show with programs=() still uses root doc.tracks
    legacy_doc = ProjectDocument(metadata=ProjectMetadata(name="Legacy"), tracks=(tr_p1,), programs=())
    assert get_document_tracks(legacy_doc) == (tr_p1,)
    backend.load_document(legacy_doc)
    assert backend.evaluate_at(1.0)[1][0][0] == 200

    # 3) MCP _active_tracks respects empty active program
    runtime, _session, _undo, _mixer = _make_mcp_runtime(doc)
    read_tr = runtime.call_tool("read_project", {"section": "tracks"})
    assert read_tr["total"] == 0

    # 4) legacy_dmxt_adapter defaults empty current_program_id to programs[0].id
    raw_dmxt = json.dumps(
        {
            "version": 2,
            "name": "NoCurrentId",
            "current_program_id": "",
            "programs": [
                {
                    "id": "prog_first",
                    "name": "First",
                    "audio_path": "song_a.wav",
                    "tracks": [{"id": "t_first", "name": "Track 1", "universes": [1], "clips": []}],
                }
            ],
        }
    ).encode("utf-8")
    decoded = DmxtCodec().decode(raw_dmxt).document
    assert decoded.metadata.current_program_id == "prog_first"
    assert decoded.metadata.audio_path == "song_a.wav"
    active_prog = decoded.active_program()
    assert active_prog is not None
    assert decoded.tracks == active_prog.tracks
    assert len(decoded.tracks) == 1


# =============================================================================
# BUG-CORE-12: Fixture undo bumps patch_rev & clears is_dirty back to saved state
# =============================================================================


@pytest.mark.unit
def test_r2_bug_core_12_fixture_undo_bumps_patch_rev_and_clears_dirty() -> None:
    bus = FakeEventBus()
    undo = InMemoryUndoService()
    session = ProjectSession(initial_document=ProjectDocument(), undo_service=undo, event_bus=bus)
    cmd_bus = CommandBus(session, undo, event_bus=bus)

    assert session.is_dirty is False
    assert session.document.patch_rev == 0

    fx = FixtureInstance(id="fx_1", name="Jet 1", universe=1, start_channel=1)
    cmd_bus.execute(UpsertFixtureCommand(fixture=fx))
    assert session.is_dirty is True
    assert session.document.patch_rev == 1

    # Undo fixture edit -> patch_rev MUST advance (1 -> 2) AND is_dirty MUST return to False!
    cmd_bus.undo()
    assert len(session.document.fixtures) == 0
    assert session.document.patch_rev == 2
    assert session.is_dirty is False

    # Redo fixture edit -> patch_rev advances (2 -> 3) AND is_dirty becomes True again
    cmd_bus.redo()
    assert len(session.document.fixtures) == 1
    assert session.document.patch_rev == 3
    assert session.is_dirty is True

    # Mark saved at current state -> non-fixture edit + undo clears is_dirty without bumping patch_rev
    session.mark_saved("show.dmxt")
    assert session.is_dirty is False
    saved_patch = session.document.patch_rev
    cmd_bus.execute(UpsertTrackCommand(Track(id="tr_1", name="Lights")))
    assert session.is_dirty is True
    assert session.document.patch_rev == saved_patch
    cmd_bus.undo()
    assert session.is_dirty is False
    assert session.document.patch_rev == saved_patch

    # Aborted fixture transaction rollback also bumps patch_rev & clears is_dirty
    cmd_bus.begin_transaction("Abort fixture")
    cmd_bus.execute(UpsertFixtureCommand(fixture=FixtureInstance(id="fx_tmp", name="Tmp", universe=1, start_channel=5)))
    assert session.document.patch_rev == saved_patch + 1
    assert session.is_dirty is True
    cmd_bus.rollback_transaction()
    assert len(session.document.fixtures) == 1
    assert session.document.patch_rev == saved_patch + 2
    assert session.is_dirty is False


# =============================================================================
# BUG-CORE-13: AIService.run_mode enforces PolicyOutcome.REQUIRE_CONFIRMATION
# =============================================================================


class _CountingAIMode:
    def __init__(self) -> None:
        self.calls = 0

    @property
    def mode_id(self) -> str:
        return "layout_refine"

    @property
    def display_name(self) -> str:
        return "Layout Refine"

    @property
    def requires_grammar(self) -> bool:
        return False

    def plan(
        self,
        request: AIModeRequest,
        project: ProjectDocument,
        provider: IAIProvider,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AIPlanProposal:
        _ = (project, provider, is_cancelled)
        self.calls += 1
        return AIPlanProposal(
            proposal_id="prop_1",
            request_id=request.request_id,
            mode_id=self.mode_id,
            summary="Planned",
        )


@pytest.mark.unit
def test_r2_bug_core_13_ai_service_run_mode_enforces_require_confirmation() -> None:
    registry = AIRegistry()
    mode = _CountingAIMode()
    registry.register_mode(mode)
    registry.register_provider(FakeAIProvider(provider_id="fake", responses=["ok"]))

    gate = PolicyGate(require_confirmation_for_mutations=True)
    ai = AIService(registry, policy_gate=gate)
    req = AIModeRequest(request_id="req_1", mode_id="layout_refine", prompt="arrange arc")
    doc = ProjectDocument()

    # Unconfirmed call MUST NOT invoke mode.plan and MUST raise PolicyConfirmationRequiredError (a PermissionError)
    with pytest.raises(PolicyConfirmationRequiredError) as exc_info:
        ai.run_mode(req, doc)
    assert isinstance(exc_info.value, PermissionError)
    assert exc_info.value.decision.outcome == PolicyOutcome.REQUIRE_CONFIRMATION
    assert mode.calls == 0

    # Explicit confirmation via confirmed=True allows execution
    proposal = ai.run_mode(req, doc, confirmed=True)
    assert proposal.summary == "Planned"
    assert mode.calls == 1

    # Explicit confirmation via request.context["policy_approved"] also works
    approved_req = msgspec.structs.replace(req, request_id="req_2", context={"policy_approved": True})
    proposal2 = ai.run_mode(approved_req, doc)
    assert proposal2.request_id == "req_2"
    assert mode.calls == 2


# =============================================================================
# BUG-CORE-14: MCP channels, patch units/overflow, split_clip, MicroSculpt revert
# =============================================================================


@pytest.mark.unit
def test_r2_bug_core_14_mcp_channels_patch_split_and_micro_sculpt_revert() -> None:
    prof_1ch = FixtureProfile(id="p1", name="Pump", channel_count=1, channels=("pump",))
    prof_4ch = FixtureProfile(id="p4", name="RGBW", channel_count=4, channels=("R", "G", "B", "W"))
    initial = ProjectDocument(
        fixture_profiles=(prof_1ch, prof_4ch),
        fixtures=(
            FixtureInstance(id="f1", def_id="p1", name="P1", universe=1, start_channel=1),
            FixtureInstance(id="f2", def_id="p1", name="P2", universe=1, start_channel=2),
            FixtureInstance(id="f3", def_id="p4", name="EndU1", universe=1, start_channel=509),
        ),
    )
    runtime, session, undo, mixer = _make_mcp_runtime(initial)

    # (1) set_channels merges & release_channels removes only specified channels
    runtime.call_tool(
        "set_channels",
        {"rows": [{"fixture_id": "f1", "channel": "pump", "value": 111}], "revision": str(session.document.revision)},
    )
    runtime.call_tool(
        "set_channels",
        {"rows": [{"fixture_id": "f2", "channel": "pump", "value": 222}], "revision": str(session.document.revision)},
    )
    mix1 = mixer.mix_universe(1)
    assert mix1.channels[0] == 111
    assert mix1.channels[1] == 222

    runtime.call_tool(
        "release_channels",
        {"rows": [{"fixture_id": "f1", "channel": "pump"}], "revision": str(session.document.revision)},
    )
    mix2 = mixer.mix_universe(1)
    assert mix2.channels[0] == 0
    assert mix2.channels[1] == 222  # f2 preserved!
    assert DmxLayerId.PROGRAMMER not in mixer.channel_owners(1)[0]
    assert DmxLayerId.PROGRAMMER in mixer.channel_owners(1)[1]

    # (2) patch_fixtures aligns world_x/z cm units with pos & advances universe on channel > 512 overflow
    res_patch = runtime.call_tool(
        "patch_fixtures",
        {
            "fixture_def_id": "p4",
            "count": 1,
            "name_prefix": "Overflow",
            "universe": 1,
            "positions_m": [[2.5, 1.0, -3.0]],
            "revision": str(session.document.revision),
        },
    )
    new_fid = res_patch["result"]["fixture_ids"][0]
    new_fx = session.document.get_fixture(new_fid)
    assert new_fx is not None
    assert new_fx.universe == 2
    assert new_fx.start_channel == 1
    assert new_fx.pos_x == pytest.approx(250.0)
    assert new_fx.pos_y == pytest.approx(300.0)
    assert new_fx.pos_z == pytest.approx(100.0)
    assert new_fx.world_x == pytest.approx(250.0)
    assert new_fx.world_z == pytest.approx(300.0)

    # (3) timeline_edit("split_clip") slices & re-zeroes frames at split offset
    clip = Clip(
        id="cl_split",
        track_id="tr_1",
        clip_universes=(1,),
        active_channels_by_universe={1: (1,)},
        frames=(
            DmxFrame(universe=1, timestamp=0.0, data=_dmx_bytes({0: 10})),
            DmxFrame(universe=1, timestamp=2.0, data=_dmx_bytes({0: 200})),
            DmxFrame(universe=1, timestamp=4.0, data=_dmx_bytes({0: 250})),
        ),
        timing=ClipTiming(start_time=0.0, duration=4.0, source_duration=4.0),
    )
    tr = Track(id="tr_1", name="Main", kind=TrackKind.DMX, universes=(1,), clips=(clip,))
    session.replace_document(msgspec.structs.replace(session.document, tracks=(tr,)), record_undo=False)
    split_res = runtime.call_tool(
        "timeline_edit",
        {
            "action": "split_clip",
            "track_id": "tr_1",
            "clip_id": "cl_split",
            "split_time": 2.0,
            "revision": str(session.document.revision),
        },
    )
    left_clip, right_clip = session.document.tracks[0].clips
    assert left_clip.id == split_res["result"]["left_clip_id"]
    assert right_clip.id == split_res["result"]["right_clip_id"]
    assert [(f.timestamp, f.data[0]) for f in left_clip.frames] == [(0.0, 10), (2.0, 200)]
    assert [(f.timestamp, f.data[0]) for f in right_clip.frames] == [(0.0, 200), (2.0, 250)]

    # Mid-segment split interpolates cleanly at split point
    split_mid = runtime.call_tool(
        "timeline_edit",
        {
            "action": "split_clip",
            "track_id": "tr_1",
            "clip_id": right_clip.id,
            "split_time": 3.0,
            "revision": str(session.document.revision),
        },
    )
    mid_left, mid_right = session.document.tracks[0].clips[1], session.document.tracks[0].clips[2]
    assert mid_left.id == split_mid["result"]["left_clip_id"]
    assert [(f.timestamp, f.data[0]) for f in mid_left.frames] == [(0.0, 200), (1.0, 225)]
    assert [(f.timestamp, f.data[0]) for f in mid_right.frames] == [(0.0, 225), (1.0, 250)]

    # (4) MicroSculptSession.revert() restores ONLY scoped channels (never locks all 512 channels)
    mixer.clear_layer(DmxLayerId.PROGRAMMER, None)
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.FADER,
            universe=1,
            channels=_dmx_bytes({10: 175}),
            active_mask=_dmx_mask([10]),
        )
    )
    mixer.submit_layer(
        DmxMixRequest(
            layer=DmxLayerId.PROGRAMMER,
            universe=1,
            channels=_dmx_bytes({508: 40}),
            active_mask=_dmx_mask([508]),
        )
    )
    sculpt = MicroSculptSession(session=session, undo_service=undo, mixer=mixer)
    preview = preview_micro_sculpt(
        ("f3",),
        {("f3", "red"): 40},
        {"decision": "review", "edits": [{"op": "set", "ch": "red", "v": 230}]},
    )
    sculpt.stage(preview)
    assert mixer.mix_universe(1).channels[508] == 230
    assert mixer.mix_universe(1).channels[10] == 175

    sculpt.revert()
    owners_after = mixer.channel_owners(1)
    assert mixer.mix_universe(1).channels[508] == 40
    assert mixer.mix_universe(1).channels[10] == 175
    assert DmxLayerId.PROGRAMMER in owners_after[508]
    assert DmxLayerId.PROGRAMMER not in owners_after[10]
    assert all(DmxLayerId.PROGRAMMER not in owners_after[i] for i in range(DMX_CHANNELS_PER_UNIVERSE) if i != 508)

    # Revert when PROGRAMMER was previously empty releases all 512 channels
    mixer.clear_layer(DmxLayerId.PROGRAMMER, None)
    sculpt.stage(preview)
    assert mixer.mix_universe(1).channels[508] == 230
    sculpt.revert()
    owners_empty = mixer.channel_owners(1)
    assert mixer.mix_universe(1).channels[508] == 0
    assert mixer.mix_universe(1).channels[10] == 175
    assert all(DmxLayerId.PROGRAMMER not in owners_empty[i] for i in range(DMX_CHANNELS_PER_UNIVERSE))


# =============================================================================
# BUG-CORE-15: BPMDetector & MusicToEffectBridge backward seek; _fold_bpm_range
# =============================================================================


@pytest.mark.unit
def test_r2_bug_core_15_bpm_fold_guard_and_backward_seek_recovery() -> None:
    # 1) _fold_bpm_range terminates cleanly on <= 0, +/-inf, NaN
    assert _fold_bpm_range(0.0) == 0.0
    assert _fold_bpm_range(-60.0) == 0.0
    assert _fold_bpm_range(float("inf")) == 0.0
    assert _fold_bpm_range(float("-inf")) == 0.0
    assert _fold_bpm_range(float("nan")) == 0.0
    assert _fold_bpm_range(60.0) == pytest.approx(120.0)
    assert _fold_bpm_range(240.0) == pytest.approx(120.0)

    # 2) BPMDetector recovers immediately after backward seek / loop wrap
    det = BPMDetector()
    assert det.update(10.0, 0.9) is True
    assert det.update(1.0, 0.9) is True
    assert det.update(1.5, 0.9) is True
    assert det.update(2.0, 0.9) is True
    assert det.update(2.5, 0.9) is True
    assert 115.0 <= det.bpm <= 125.0

    # 3) AudioEngine.seek() / stop() reset BPM detector state cleanly
    clock = FakeClock()
    engine = AudioEngine(clock=clock)
    try:
        engine.seek(5.0)
        assert engine.position_s() == pytest.approx(5.0)
        engine.stop()
        assert engine.position_s() == pytest.approx(0.0)
    finally:
        engine.close()

    # 4) MusicToEffectBridge recovers cleanly on backward seek for section_change, bar_change & analysis_tick
    bridge = MusicToEffectBridge()
    bridge.set_enabled(True)
    bridge.modulator.set_global_enabled(True)
    bridge.modulator.set_type_enabled("light", True)

    sec1 = bridge.on_structure_event(
        MusicStructureEvent(t=10.0, event_type="section_change", section_label="chorus", has_audio=True)
    )
    assert len(sec1) >= 1
    bar1 = bridge.on_structure_event(
        MusicStructureEvent(t=10.2, event_type="bar_change", bar_number=8, section_label="chorus", has_audio=True)
    )
    assert len(bar1) >= 1
    tick1 = bridge.on_analysis_tick(MusicStructureEvent(t=10.3, event_type="tick", rms=0.8, has_audio=True))
    assert len(tick1) >= 1

    # Seek backward to t=1.0: all three event types MUST fire without freezing!
    sec2 = bridge.on_structure_event(
        MusicStructureEvent(t=1.0, event_type="section_change", section_label="verse", has_audio=True)
    )
    assert len(sec2) >= 1
    bar2 = bridge.on_structure_event(
        MusicStructureEvent(t=1.1, event_type="bar_change", bar_number=1, section_label="verse", has_audio=True)
    )
    assert len(bar2) >= 1
    tick2 = bridge.on_analysis_tick(MusicStructureEvent(t=1.2, event_type="tick", rms=0.6, has_audio=True))
    assert len(tick2) >= 1
