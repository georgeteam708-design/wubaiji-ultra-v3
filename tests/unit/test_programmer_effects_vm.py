"""Headless Tier-1 unit tests for Programmer, Effect Browser, Modifier Studio, and Dispatch ViewModels.

Strictly ZERO Qt / QApplication usage (`pytest -m unit`).
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from types import SimpleNamespace
from typing import Any

import pytest

from wubaiji.domain.ai import AIModeRequest, AIPlanProposal, LocalModelManifest, McpToolInvocation, PolicyDecision
from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxMixRequest, DmxUniverseFrame, SafetyInterlockRule
from wubaiji.domain.effects import (
    CurveMapping,
    CurvePoint,
    EffectMacroSpec,
    EffectPresetMeta,
    EffectProgramV3,
    EffectVariableDef,
    ParameterEnvelope,
)
from wubaiji.domain.enums import DmxLayerId, InterlockState, PolicyOutcome, TrackKind
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipTiming, Track
from wubaiji.plugins.effects.registry import EffectRegistry
from wubaiji.ports.fakes import FakeClock
from wubaiji.ports.registries import EffectEvalContext
from wubaiji.ui.panels.dispatch.viewmodel import DispatchViewModel
from wubaiji.ui.panels.effects.viewmodel import FAVORITES_CATEGORY, EffectBrowserViewModel
from wubaiji.ui.panels.modifier.viewmodel import (
    MODIFIER_DOMAINS,
    MODIFIER_NODE_CATALOG,
    ModifierStudioViewModel,
)
from wubaiji.ui.panels.programmer.viewmodel import (
    FanTopology,
    ProgrammerViewModel,
    evaluate_fan_values,
)

# -----------------------------------------------------------------------------
# Minimal Headless Fakes for Session, Selection, Mixer, Effects Plugin & AI
# -----------------------------------------------------------------------------


class _MemorySession:
    def __init__(self, doc: ProjectDocument) -> None:
        self._doc = doc
        self._subs: list[Callable[[ProjectDocument], None]] = []
        self.labels: list[str] = []

    @property
    def document(self) -> ProjectDocument:
        return self._doc

    @property
    def file_path(self) -> str | None:
        return None

    @property
    def is_dirty(self) -> bool:
        return bool(self.labels)

    def replace_document(
        self,
        document: ProjectDocument,
        *,
        label: str = "",
        record_undo: bool = True,
        bump_patch_rev: bool = False,
    ) -> ProjectDocument:
        _ = record_undo
        self._doc = document.with_bumped_revision(bump_patch=bump_patch_rev)
        self.labels.append(label)
        for fn in list(self._subs):
            fn(self._doc)
        return self._doc

    def mark_saved(self, file_path: str) -> None:
        _ = file_path

    def subscribe_changes(self, handler: Callable[[ProjectDocument], None]) -> Callable[[], None]:
        self._subs.append(handler)
        return lambda: self._subs.remove(handler)


class _MemorySelection:
    def __init__(self, fixture_ids: tuple[str, ...] = (), clip_ids: tuple[str, ...] = ()) -> None:
        self.selected_fixture_ids = fixture_ids
        self.selected_clip_ids = clip_ids


class _MemoryMixer:
    def __init__(self) -> None:
        self.submitted: list[DmxMixRequest] = []
        self.cleared: list[DmxLayerId] = []
        self._layers: dict[tuple[DmxLayerId, int], DmxMixRequest] = {}
        self._interlock = InterlockState.DISARMED
        self._gm = 1.0

    def submit_layer(self, request: DmxMixRequest) -> None:
        self.submitted.append(request)
        self._layers[(request.layer, request.universe)] = request

    def clear_layer(self, layer: DmxLayerId, universe: int | None = None) -> None:
        self.cleared.append(layer)
        for key in list(self._layers):
            if key[0] == layer and (universe is None or key[1] == universe):
                del self._layers[key]

    def release_all(self) -> None:
        self._layers.clear()

    def set_grand_master(self, gain: float) -> None:
        self._gm = gain

    def grand_master(self) -> float:
        return self._gm

    def set_interlock_rules(self, rules: Sequence[SafetyInterlockRule]) -> None:
        _ = rules

    def arm_interlock(self) -> None:
        self._interlock = InterlockState.ARMED

    def disarm_interlock(self) -> None:
        self._interlock = InterlockState.DISARMED

    def trigger_blackout(self, reason: str = "") -> None:
        _ = reason
        self._interlock = InterlockState.BLACKOUT

    def reset_interlock(self) -> None:
        self._interlock = InterlockState.DISARMED

    @property
    def interlock_state(self) -> InterlockState:
        return self._interlock

    def mix_universe(self, universe: int) -> DmxUniverseFrame:
        buf = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        mask = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        for (_layer, uni), req in self._layers.items():
            if uni != universe:
                continue
            for idx in range(DMX_CHANNELS_PER_UNIVERSE):
                if req.active_mask[idx]:
                    buf[idx] = req.channels[idx]
                    mask[idx] = 1
        return DmxUniverseFrame(universe=universe, channels=bytes(buf), active_mask=bytes(mask))

    def flush_to_hardware(self, universes: Sequence[int] | None = None) -> int:
        _ = universes
        return 0

    def snapshot_universe(self, universe: int) -> DmxUniverseFrame | None:
        return self.mix_universe(universe)


class _SampleEffectPlugin:
    def __init__(self, presets: tuple[EffectPresetMeta, ...]) -> None:
        self._presets = presets

    @property
    def plugin_id(self) -> str:
        return "sample_plugin"

    @property
    def editions(self) -> tuple[str, ...]:
        return ("std", "lab")

    def list_presets(self) -> tuple[EffectPresetMeta, ...]:
        return self._presets

    def evaluate(
        self,
        preset_id: str,
        ctx: EffectEvalContext,
        fixtures: Sequence[FixtureInstance],
    ) -> Mapping[str, Mapping[str, int]]:
        _ = preset_id
        amp = float(ctx.params.get("amplitude", 1.0))
        out: dict[str, dict[str, int]] = {}
        n = max(1, len(fixtures))
        for idx, fx in enumerate(fixtures):
            val = max(0, min(255, round(255.0 * amp * ((ctx.phase + idx / n) % 1.0))))
            out[fx.id] = {"dimmer": val, "R": val}
        return out


class _FakeAIService:
    def __init__(self, program: EffectProgramV3) -> None:
        self.program = program
        self.requests: list[AIModeRequest] = []

    def evaluate_policy(self, action: str, arguments: Mapping[str, Any]) -> PolicyDecision:
        _ = arguments
        return PolicyDecision(decision_id="d1", action=action, outcome=PolicyOutcome.ALLOW)

    def run_mode(
        self,
        request: AIModeRequest,
        document: ProjectDocument,
        *,
        provider_id: str | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> AIPlanProposal:
        _ = (document, provider_id, is_cancelled)
        self.requests.append(request)
        return AIPlanProposal(
            proposal_id="prop_1",
            request_id=request.request_id,
            mode_id=request.mode_id,
            summary=f"Generated {self.program.name}",
            effect_program=self.program,
        )

    def invoke_mcp_tool(self, invocation: McpToolInvocation, document: ProjectDocument) -> Mapping[str, Any]:
        _ = (invocation, document)
        return {}

    def list_local_models(self) -> tuple[LocalModelManifest, ...]:
        return ()

    def active_local_model(self) -> LocalModelManifest | None:
        return None


def _make_sample_context(preset_count: int = 23) -> SimpleNamespace:
    profile = FixtureProfile(
        id="prof_fountain_16b",
        name="16-bit Fountain Head",
        channel_count=10,
        channels=("dimmer", "R", "G", "B", "motor_x", "motor_x_fine", "motor_y", "motor_y_fine", "motor_z", "pump"),
        function_channel_defaults={"motor_z": 0},
    )
    fixtures = tuple(
        FixtureInstance(
            id=f"fx_{i}",
            def_id=profile.id,
            name=f"Nozzle {i}",
            universe=1,
            start_channel=1 + i * 10,
        )
        for i in range(4)
    )
    doc = ProjectDocument(
        fixture_profiles=(profile,),
        fixtures=fixtures,
        tracks=(Track(id="trk_main", name="Main DMX", kind=TrackKind.DMX),),
    )

    presets = tuple(
        EffectPresetMeta(
            preset_id=f"preset_{i:04d}",
            name=f"Wave {i}",
            category=f"Cat/{i % 23:02d}",
            description=f"Test preset {i}",
            channels=("dimmer", "R"),
            params=({"key": "speed", "default": 1.0, "min_val": 0.1, "max_val": 10.0},),
        )
        for i in range(preset_count)
    )
    eff_reg = EffectRegistry()
    eff_reg.register_effect_plugin(_SampleEffectPlugin(presets))

    ai_prog = EffectProgramV3(
        name="Lotus Ripple V3",
        macros=(
            EffectMacroSpec(key="macro_1", label="Speed", min_value=0.1, max_value=4.0, default_value=1.2),
            EffectMacroSpec(key="macro_2", label="Spread", min_value=0.0, max_value=1.0, default_value=0.5),
            EffectMacroSpec(key="macro_3", label="Height", min_value=0.0, max_value=1.0, default_value=0.8),
        ),
        variables=(EffectVariableDef(name="wave", expr="sin(t * macro_1 + u * macro_2)"),),
        outputs={"dimmer": "clamp(wave * 127.5 + 127.5, 0.0, 255.0)"},
        intent="Vertical precision wave",
    )

    return SimpleNamespace(
        session=_MemorySession(doc),
        selection=_MemorySelection(fixture_ids=tuple(fx.id for fx in fixtures)),
        mixer=_MemoryMixer(),
        effects=eff_reg,
        ai=_FakeAIService(ai_prog),
        clock=FakeClock(initial_monotonic_s=10.0),
    )


# -----------------------------------------------------------------------------
# Pure Qt-Free Boundary & ViewModel Tests
# -----------------------------------------------------------------------------


@pytest.mark.unit
def test_viewmodels_import_without_qt() -> None:
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import sys; "
                "import wubaiji.ui.panels.programmer._vm_types; "
                "import wubaiji.ui.panels.programmer.viewmodel; "
                "import wubaiji.ui.panels.effects.viewmodel; "
                "import wubaiji.ui.panels.modifier.viewmodel; "
                "import wubaiji.ui.panels.dispatch.viewmodel; "
                "import wubaiji.ui.panels.programme.viewmodel; "
                "import wubaiji.ui.panels.tutorial.viewmodel; "
                "assert 'PySide6' not in sys.modules; "
                "assert 'PyQt6' not in sys.modules"
            ),
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0, probe.stderr


@pytest.mark.unit
def test_programmer_capability_grouping_16bit_fan_cues_envelopes_joystick() -> None:
    ctx = _make_sample_context()
    vm = ProgrammerViewModel(ctx)

    groups = vm.groups()
    codes = {g.channel_code for g in groups}
    assert {"dimmer", "R", "G", "B", "motor_x", "motor_y", "motor_z", "pump"} == codes
    # Fine channels must be folded into their coarse 16-bit parent
    assert "motor_x_fine" not in codes

    mx = vm.get_group("motor_x")
    mz = vm.get_group("motor_z")
    dim = vm.get_group("dimmer")
    assert mx is not None
    assert mx.is_bipolar
    assert mx.neutral_value == 128
    assert mx.has_16bit
    # motor_z honors explicit function_channel_defaults["motor_z"] == 0
    assert mz is not None
    assert mz.neutral_value == 0
    assert dim is not None
    assert not dim.is_bipolar
    assert dim.neutral_value == 0

    # 16-bit precision encoding + fan topology spread (4 fixtures, 2 wings, mirrored)
    vm.set_topology(wings=2, block_size=1, mirror=True, reverse=False)
    updated_mx = vm.set_channel_range("motor_x", mode="one_way", base=64.0, target=128.5)
    assert updated_mx is not None
    assert updated_mx.coarse == 128
    assert updated_mx.fine == 128
    assert updated_mx.value_16bit == (128 << 8) | 128
    # Wing 0: [64, 128.5], Wing 1 mirrored: [128.5, 64]
    assert updated_mx.fixture_values["fx_0"] == pytest.approx(64.0)
    assert updated_mx.fixture_values["fx_1"] == pytest.approx(128.5)
    assert updated_mx.fixture_values["fx_2"] == pytest.approx(128.5)
    assert updated_mx.fixture_values["fx_3"] == pytest.approx(64.0)

    # Verify DMX submission onto DmxLayerId.PROGRAMMER
    assert any(req.layer == DmxLayerId.PROGRAMMER for req in ctx.mixer.submitted)

    # Pure fan evaluation sanity for two_way
    two_way = evaluate_fan_values(4, mode="two_way", base=128.0, target=178.0, topology=FanTopology(wings=1))
    assert two_way[0] == pytest.approx(78.0)
    assert two_way[-1] == pytest.approx(178.0)

    # Cue store CRUD
    cue = vm.save_cue("Intro Look")
    assert len(vm.cues()) == 1
    vm.clear_all()
    mx_after_clear = vm.get_group("motor_x")
    assert mx_after_clear is not None
    assert not mx_after_clear.active
    assert vm.recall_cue(cue.cue_id) is True
    assert vm.get_group("motor_x").active  # type: ignore[union-attr]
    assert vm.update_cue(cue.cue_id, name="Updated Look") is not None
    assert vm.cues()[0].name == "Updated Look"
    assert vm.delete_cue(cue.cue_id) is True
    assert len(vm.cues()) == 0

    # Parameter envelope bind & evaluation
    env = ParameterEnvelope(
        id="env_ramp",
        name="Ramp",
        curve=CurveMapping(points=(CurvePoint(0.0, 0.0), CurvePoint(1.0, 1.0))),
        loop=True,
    )
    vm.save_envelope(env, duration_s=4.0)
    binding = vm.bind_envelope_to_channel("dimmer", "env_ramp", min_output=0.0, max_output=200.0)
    assert binding is not None
    assert vm.evaluate_bound_channel("dimmer", 2.0) == pytest.approx(100.0)
    assert vm.unbind_envelope("dimmer") is True

    # Joystick binding & instant R record (NO pre-roll)
    vm.assign_joystick_axis("x", "motor_x", scale=1.0, invert=False)
    assert vm.toggle_joystick_record() is True
    vm.apply_joystick_position(0.25, 0.75, timestamp_s=10.0)
    vm.apply_joystick_position(0.75, 0.50, timestamp_s=10.5)
    assert vm.toggle_joystick_record() is False
    assert len(vm.joystick_recorded_samples()) == 2
    assert len(ctx.session.document.substores.trajectory_curves_data.curves) == 1
    assert any(req.layer == DmxLayerId.JOYSTICK for req in ctx.mixer.submitted)


@pytest.mark.unit
def test_effect_browser_catalog_macros_preview_bake_vault_and_ai() -> None:
    ctx = _make_sample_context(preset_count=1060)
    vm = EffectBrowserViewModel(ctx)

    assert len(vm.all_presets()) == 1060
    assert len(vm.categories()) == 23

    # Search & favorites filter
    vm.set_search(query="Wave 1059")
    assert len(vm.filtered_presets()) == 1
    assert vm.filtered_presets()[0].preset_id == "preset_1059"

    assert vm.toggle_favorite("preset_1059") is True
    vm.set_search(query="", category=FAVORITES_CATEGORY)
    assert [m.preset_id for m in vm.filtered_presets()] == ["preset_1059"]

    # Select preset & preview DMX
    vm.select_preset("preset_1059")
    vm.update_params(speed_hz=2.0, bpm=128.0, amplitude=0.8, wings=2, mirror=True)
    vm.set_preview_enabled(True)
    vm.tick_preview(0.25)
    assert any(req.layer == DmxLayerId.EFFECT for req in ctx.mixer.submitted)
    vm.set_preview_enabled(False)
    assert DmxLayerId.EFFECT in ctx.mixer.cleared

    # Bake to timeline Clip
    clip = vm.bake_to_timeline(start_time=2.0, duration=1.0, sample_rate_hz=10.0)
    assert clip is not None
    assert len(clip.frames) == 10
    assert clip.effect.preset_name == "preset_1059"
    assert len(ctx.session.document.tracks[0].clips) == 1

    # Save to SceneVault / Dispatch
    vault_entry = vm.save_to_scene_vault(name="Vault Wave")
    assert vault_entry is not None
    assert len(ctx.session.document.substores.dispatch_state.effect_cache.entries) == 1

    # Vertical-precision AI effect_program/v3 + 3..5 macros
    proposal = vm.generate_ai_effect_v3("温柔荷花波浪")
    assert proposal is not None
    assert vm.active_program_v3() is not None
    assert len(vm.active_program_v3().macros) == 3  # type: ignore[union-attr]
    vm.set_macro_value("macro_1", 2.5)
    assert vm.params().macro_values["macro_1"] == pytest.approx(2.5)

    custom_meta = vm.save_custom_preset(vm.active_program_v3())  # type: ignore[arg-type]
    assert custom_meta.preset_id in {p.preset_id for p in vm.all_presets()}


@pytest.mark.unit
def test_modifier_studio_11_nodes_5_domains_compile_bypass_solo_and_clip_attach() -> None:
    ctx = _make_sample_context()
    # Add a clip and mark it selected
    clip = Clip(id="clip_mod_1", track_id="trk_main", timing=ClipTiming(start_time=0.0, duration=4.0))
    trk = Track(id="trk_main", name="Main", kind=TrackKind.DMX, clips=(clip,))
    ctx.session.replace_document(
        ProjectDocument(
            tracks=(trk,),
            fixtures=ctx.session.document.fixtures,
            fixture_profiles=ctx.session.document.fixture_profiles,
        ),
        label="seed clip",
    )
    ctx.selection.selected_clip_ids = ("clip_mod_1",)

    vm = ModifierStudioViewModel(ctx)
    assert len(MODIFIER_DOMAINS) == 5
    assert len(MODIFIER_NODE_CATALOG) == 11

    # Add all 11 node kinds
    created_ids = [vm.add_node(spec.kind).node_id for spec in MODIFIER_NODE_CATALOG]
    assert len(vm.nodes()) == 11

    # Compile full chain
    compiled = vm.compile_post_program()
    assert len(compiled.signal_chain) == 11
    assert list(compiled.outputs.keys()) == ["dimmer"]
    assert compiled.precharge_ms == 500

    # Bypass first node & reorder last node up
    vm.set_bypass(created_ids[0], True)
    assert len(vm.compile_post_program().signal_chain) == 10
    assert vm.move_node(created_ids[-1], -1) is True

    # Solo narrows active chain exclusively to soloed enabled nodes
    vm.set_solo(created_ids[6], True)
    solo_compiled = vm.compile_post_program()
    assert len(solo_compiled.signal_chain) == 1
    assert solo_compiled.signal_chain[0].kind == MODIFIER_NODE_CATALOG[6].kind

    # Curve preview + preset save/load + attach to clip
    curve = vm.preview_transfer_curve(points=9)
    assert len(curve.points) == 9
    vm.save_preset("Silk Curve")
    assert "Silk Curve" in vm.preset_names()
    assert vm.apply_to_selected_clip() is True
    updated_clip = ctx.session.document.tracks[0].clips[0]
    assert len(updated_clip.post.post_process_programs) == 1


@pytest.mark.unit
def test_dispatch_scenes_flash_latch_solo_chase_projection_and_drag() -> None:
    ctx = _make_sample_context()
    vm = DispatchViewModel(ctx)

    s_latch = vm.add_scene("Latch Look", trigger_mode="latch", channel_values={"dimmer": 200})
    s_flash = vm.add_scene("Flash Strobe", trigger_mode="flash", channel_values={"dimmer": 255})
    s_solo1 = vm.add_scene("Solo A", trigger_mode="solo", solo_group="grp1", channel_values={"R": 255})
    s_solo2 = vm.add_scene("Solo B", trigger_mode="solo", solo_group="grp1", channel_values={"B": 255})

    # Latch toggle
    assert vm.press_scene(s_latch.scene_id) is True
    assert vm.get_scene(s_latch.scene_id).active is True  # type: ignore[union-attr]
    assert vm.projection().total_active_channels > 0
    assert vm.press_scene(s_latch.scene_id) is True
    assert vm.get_scene(s_latch.scene_id).active is False  # type: ignore[union-attr]

    # Flash press/release
    vm.press_scene(s_flash.scene_id)
    assert vm.get_scene(s_flash.scene_id).active is True  # type: ignore[union-attr]
    vm.release_scene(s_flash.scene_id)
    assert vm.get_scene(s_flash.scene_id).active is False  # type: ignore[union-attr]

    # Solo mutual exclusion inside grp1
    vm.press_scene(s_solo1.scene_id)
    assert vm.get_scene(s_solo1.scene_id).active is True  # type: ignore[union-attr]
    vm.press_scene(s_solo2.scene_id)
    assert vm.get_scene(s_solo1.scene_id).active is False  # type: ignore[union-attr]
    assert vm.get_scene(s_solo2.scene_id).active is True  # type: ignore[union-attr]

    # Chase runner (tap tempo + pingpong stepping)
    vm.tap_tempo(timestamp_s=1.0)
    bpm = vm.tap_tempo(timestamp_s=1.5)
    assert bpm == pytest.approx(120.0)
    vm.set_chase_steps((s_solo1.scene_id, s_solo2.scene_id))
    vm.set_chase_params(direction="pingpong", crossfade=0.25)
    assert vm.start_chase() is True
    assert vm.chase().active_scene_id == s_solo1.scene_id
    assert vm.advance_chase_step() == s_solo2.scene_id
    assert vm.advance_chase_step() == s_solo1.scene_id
    vm.stop_chase()
    assert not vm.chase().running

    # Drag-to-timeline drop
    payload = vm.build_drag_payload(s_latch.scene_id)
    assert payload is not None
    assert payload["scene_id"] == s_latch.scene_id
    dropped = vm.drop_scene_to_timeline(s_latch.scene_id, start_time=4.0)
    assert dropped is not None
    assert dropped.metadata.scene_id == s_latch.scene_id


@pytest.mark.unit
def test_register_panels_exports_without_qapplication() -> None:
    from wubaiji.ui.panels.dispatch import register_panels as reg_dispatch
    from wubaiji.ui.panels.effects import register_panels as reg_effects
    from wubaiji.ui.panels.joystick import register_panels as reg_joystick
    from wubaiji.ui.panels.modifier import register_panels as reg_modifier
    from wubaiji.ui.panels.programme import register_panels as reg_programme
    from wubaiji.ui.panels.programmer import register_panels as reg_programmer
    from wubaiji.ui.panels.tutorial import register_panels as reg_tutorial
    from wubaiji.ui.shell.registry import SimplePanelRegistration

    class _FakeRegistry:
        def __init__(self) -> None:
            self.descriptors: dict[str, Any] = {}
            self.factories: dict[str, Any] = {}

        def register_panel(self, panel: Any) -> None:
            self.descriptors[panel.descriptor.panel_id] = panel

        def register_factory(self, panel_id: str, factory: Any) -> None:
            self.factories[panel_id] = factory

    reg = _FakeRegistry()
    ctx = _make_sample_context()
    reg_programmer(reg, ctx)
    reg_effects(reg, ctx)
    reg_modifier(reg, ctx)
    reg_dispatch(reg, ctx)
    reg_programme(reg, ctx)
    reg_joystick(reg, ctx)
    reg_tutorial(reg, ctx)

    expected = {"programmer", "effects", "modifier_studio", "dispatch", "programme", "joystick", "tutorial"}
    assert set(reg.descriptors.keys()) == expected
    assert set(reg.factories.keys()) == {"programmer", "effects", "modifier_studio", "dispatch"}
    assert all(isinstance(entry, SimplePanelRegistration) for entry in reg.descriptors.values())
