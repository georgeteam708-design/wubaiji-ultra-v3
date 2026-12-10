"""Tier-3 contract tests for headless format codecs & golden-baseline wire parity."""

from __future__ import annotations

import io
import json
import math
import struct
import zipfile
from pathlib import Path
from typing import Any

import pytest

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxFrame
from wubaiji.domain.effects import ClipPostProgram, CurveMapping, CurvePoint, EffectProgramV3
from wubaiji.domain.enums import ClipRunMode, HoldMode, TrackKind
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.substores import DelayPresetsDoc, ProjectSubstores
from wubaiji.domain.timeline import (
    Clip,
    ClipEffectRef,
    ClipFadeConfig,
    ClipLightTrackingConfig,
    ClipMetadata,
    ClipPostConfig,
    ClipSequentialConfig,
    ClipTiming,
    TimelineMarker,
    TimelineProgram,
    Track,
)
from wubaiji.infrastructure.codecs import (
    CodecRegistry,
    DdsfCodec,
    DepenceCodec,
    DfixFixtureCodec,
    DmxtCodec,
    GdtfCodec,
    MvrCodec,
    MvrXchangeCommit,
    MvrXchangeHub,
    MvrXchangeStation,
    OflFixtureCodec,
    OtioCodec,
    OtioInterchangeError,
    PatchCsvCodec,
    QfpyroCodec,
    build_xchange_message,
    parse_dmxt_json,
    parse_xchange_message,
    register_builtin_codecs,
)
from wubaiji.infrastructure.codecs.fixture_codec import expand_builtin_ofl_profiles
from wubaiji.ports.registries import IFormatCodec

_CLEAN_ROOT = Path(__file__).resolve().parents[2]
_REF_ROOT = _CLEAN_ROOT.parent / "01-源码-worktree"
_VECTORS_PATH = _CLEAN_ROOT / "golden_baselines" / "contracts" / "dmxt_v1_v2_v3_and_formats_vectors.json"


@pytest.fixture(scope="module")
def vectors() -> dict[str, Any]:
    return json.loads(_VECTORS_PATH.read_text(encoding="utf-8"))


@pytest.mark.contract
def test_pluggy_codec_registry_wires_all_10_headless_codecs() -> None:
    reg: CodecRegistry = register_builtin_codecs()
    all_codecs = reg.list_all()
    assert len(all_codecs) == 10
    expected_ids = {"dmxt", "depence", "dfix", "patch-csv", "ofl", "mvr", "gdtf", "otio", "ddsf", "qfpyro"}
    assert {c.descriptor.codec_id for c in all_codecs} == expected_ids
    for codec in all_codecs:
        assert isinstance(codec, IFormatCodec)

    assert reg.find_by_extension(".dmxt")[0].descriptor.codec_id == "dmxt"
    assert reg.find_by_extension("depence")[0].descriptor.codec_id == "depence"
    assert reg.find_by_extension(".mvr", for_export=True)[0].descriptor.codec_id == "mvr"
    assert reg.find_by_extension(".otio")[0].descriptor.codec_id == "otio"


@pytest.mark.contract
def test_dmxt_legacy_quirks_v3_roundtrip_and_edge_invariants() -> None:
    codec = DmxtCodec()

    # Non-standard JSON (BOM + NaN + Infinity) + R131 (precharge_lead_ms=0.0) + EDGE-03 (max_brightness=0)
    raw_legacy = (
        '\ufeff{"version": 1, "name": "NaN_Legacy_Test", "bpm": 128.0, "aux": NaN, "inf_val": Infinity,'
        '"programs": [{"id": "p1", "name": "Main", "tracks": [{"id": "t1", "name": "Light", "universes": [1],'
        '"clips": [{"id": "c1", "track_id": "t1", "start_time": 1.0, "duration": 2.0,'
        '"precharge_enabled": true, "precharge_lead_ms": 0.0,'
        '"light_tracking_max_brightness": 0,'
        '"frames": [[128, 255, 0, 0]]}]}]}]}'
    ).encode("utf-8")

    parsed = parse_dmxt_json(raw_legacy)
    assert math.isnan(parsed["aux"])
    assert math.isinf(parsed["inf_val"])

    imp = codec.decode(raw_legacy)
    doc = imp.document
    assert doc.metadata.name == "NaN_Legacy_Test"
    clip = doc.programs[0].tracks[0].clips[0]
    assert clip.post.precharge_lead_ms == 0.0
    assert clip.light_tracking.max_brightness == 0
    assert list(clip.frames[0].data[:4]) == [128, 255, 0, 0]

    # Full v3 roundtrip (all 88 Clip fields, CurveMapping, ClipPostProgram, ProjectSubstores, binary DMXT3)
    frame_bytes = bytes([10, 20, 30, 40, 50, 60]) + bytes(DMX_CHANNELS_PER_UNIVERSE - 6)
    rich_clip = Clip(
        id="c_rich",
        track_id="t1",
        timing=ClipTiming(
            start_time=0.5,
            duration=4.0,
            playback_rate=1.25,
            run_mode=ClipRunMode.PINGPONG,
            hold_mode=HoldMode.LAST_FRAME,
        ),
        fade=ClipFadeConfig(fade_in=0.2, fade_out=0.3, transition_curve="Smooth"),
        sequential=ClipSequentialConfig(fade_groups=1, fade_group_mirror=True),
        light_tracking=ClipLightTrackingConfig(max_brightness=0),
        post=ClipPostConfig(
            curve=CurveMapping(points=(CurvePoint(0.0, 0.0), CurvePoint(255.0, 255.0))),
            precharge_enabled=True,
            precharge_lead_ms=0.0,
            post_process_programs=(ClipPostProgram(name="Boost", outputs={"dimmer": "x * 1.2"}),),
        ),
        effect=ClipEffectRef(
            preset_name="Rainbow",
            is_preset_clip=True,
            effect_program_v3=EffectProgramV3(name="Wave", outputs={"dimmer": "0.8"}),
            macro_values={"macro_1": 0.8},
        ),
        metadata=ClipMetadata(label="Rich"),
        frames=(DmxFrame(universe=1, timestamp=0.0, data=frame_bytes),),
    )
    rich_doc = ProjectDocument(
        metadata=ProjectMetadata(name="V3_Rich", bpm=140.0, current_program_id="p1"),
        programs=(
            TimelineProgram(
                id="p1",
                name="Act I",
                tracks=(Track(id="t1", name="T1", kind=TrackKind.DMX, universes=(1,), clips=(rich_clip,)),),
            ),
        ),
        substores=ProjectSubstores(
            delay_function_presets=DelayPresetsDoc(
                presets={"p": CurveMapping(points=(CurvePoint(0.0, 0.0), CurvePoint(1.0, 1.0)))}
            )
        ),
    )

    for binary_mode in (False, True):
        exported = codec.encode(rich_doc, options={"binary": binary_mode})
        assert codec.sniff(exported.payload, "out.dmxt")
        reimported = codec.decode(exported.payload).document
        assert reimported.metadata.name == "V3_Rich"
        assert reimported.metadata.bpm == 140.0
        assert "p" in reimported.substores.delay_function_presets.presets
        rc = reimported.programs[0].tracks[0].clips[0]
        assert rc.timing.hold_mode == HoldMode.LAST_FRAME
        assert rc.sequential.fade_group_mirror is True
        assert rc.effect.effect_program_v3 is not None
        assert rc.effect.effect_program_v3.name == "Wave"
        assert rc.effect.macro_values == {"macro_1": 0.8}
        assert rc.post.post_process_programs[0].name == "Boost"
        assert rc.post.precharge_lead_ms == 0.0
        assert rc.light_tracking.max_brightness == 0
        assert list(rc.frames[0].data[:6]) == [10, 20, 30, 40, 50, 60]


@pytest.mark.contract
def test_real_narcissus_dmxt_readonly_load() -> None:
    narcissus = _REF_ROOT / "水仙十字.dmxt"
    if not narcissus.is_file():
        pytest.skip(f"Reference fixture missing: {narcissus}")

    codec = DmxtCodec()
    raw = narcissus.read_bytes()
    assert codec.sniff(raw[:512], narcissus.name)
    res = codec.decode(raw)
    doc = res.document
    assert len(doc.programs) == 2
    assert len(doc.programs[0].tracks) == 25
    assert len(doc.programs[1].tracks) == 13
    assert sum(len(t.clips) for t in doc.programs[0].tracks) == 31
    assert sum(len(t.clips) for t in doc.programs[1].tracks) == 42
    assert len(doc.fixture_groups) == 48
    assert len(doc.splines) == 15
    assert isinstance(doc.substores.delay_function_presets, DelayPresetsDoc)


def _make_flagged_encrypted_zip(entry_name: str, dummy_payload: bytes = b"\xaa" * 24) -> bytes:
    """Build a synthetic ZIP archive whose single entry has the encryption flag (`0x1`) set."""
    name_bytes = entry_name.encode("utf-8")
    comp_len = len(dummy_payload)
    uncomp_len = 12
    flag_bits = 0x1 | 0x800
    local_hdr = struct.pack(
        "<IHHHHHIIIHH",
        0x04034B50,
        20,
        flag_bits,
        0,
        0,
        0x5421,
        0,
        comp_len,
        uncomp_len,
        len(name_bytes),
        0,
    )
    local_part = local_hdr + name_bytes + dummy_payload
    cd_hdr = struct.pack(
        "<IHHHHHHIIIHHHHHII",
        0x02014B50,
        20,
        20,
        flag_bits,
        0,
        0,
        0x5421,
        0,
        comp_len,
        uncomp_len,
        len(name_bytes),
        0,
        0,
        0,
        0,
        0,
        0,
    )
    cd_part = cd_hdr + name_bytes
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(cd_part), len(local_part), 0)
    return local_part + cd_part + eocd


def _make_plain_zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    return buf.getvalue()


@pytest.mark.contract
def test_dfix_unencrypted_roundtrip_and_encrypted_rejection() -> None:
    # Default encode/decode writes & reads standard unencrypted ZIP (no credentials required)
    codec = DfixFixtureCodec()
    doc = ProjectDocument(
        fixture_profiles=(
            FixtureProfile(
                id="dfix_wash_1",
                name="LED Wash 6ch",
                channel_count=6,
                channels=("dimmer", "R", "G", "B", "W", "motor_x"),
                family="par",
            ),
        )
    )
    exported_plain = codec.encode(doc)
    assert codec.sniff(exported_plain.payload, "fixture.dfix")
    reimported = codec.decode(exported_plain.payload).document
    assert len(reimported.fixture_profiles) == 1
    p = reimported.fixture_profiles[0]
    assert p.channel_count == 6
    assert p.channels == ("dimmer", "R", "G", "B", "W", "motor_x")

    # Plain XML .dfix also decodes cleanly without ZIP wrapper
    with zipfile.ZipFile(io.BytesIO(exported_plain.payload)) as zf:
        plain_xml = zf.read("Package.xml")
    assert codec.sniff(plain_xml, "fixture.dfix")
    assert len(codec.decode(plain_xml).document.fixture_profiles) == 1

    # Encrypted proprietary .dfix MUST be cleanly rejected with open-standard export guidance
    encrypted_dfix = _make_flagged_encrypted_zip("Package.xml")
    with pytest.raises(ValueError, match=r"does not decrypt.*MVR 1\.6.*GDTF 1\.2"):
        codec.decode(encrypted_dfix)


@pytest.mark.contract
def test_depence_codec_unencrypted_xml_slot1_mode_isolation_and_refusals() -> None:
    package_xml = (
        b'<?xml version="1.0" encoding="utf-8"?>\n'
        b'<Syncronorm_PackageFile Version="4.0">'
        b'<Object TypeName="TFixture" Name="Jet-A" GUID="fix-a" PosX="100" PosY="50" PosZ="-200">'
        b'  <Mode Name="CustomMode" GUID="shared-mode">'
        b'    <Source Slot1="2" Name="Dimmer" Feature="TFeature_Dimmer">'
        b'      <Feature TypeName="TFeature_Dimmer" Minimum_Value="0" Maximum_Value="1"/>'
        b"    </Source>"
        b'    <Source Slot1="4" Name="Pan" Feature="TFeature_MotorPan">'
        b'      <Feature TypeName="TFeature_MotorPan" Minimum_Value="0" Maximum_Value="1"/>'
        b"    </Source>"
        b"  </Mode>"
        b"</Object>"
        b'<Patch><Items><Item IsPatched="True" FixtureGUID="fix-a" ModeGUID="shared-mode" '
        b'dmxLine="1" dmxChan="10"/></Items></Patch>'
        b'<Group TypeName="V3D.TSelectionGroup" Name="FrontJets" GUID="grp-1">'
        b'  <ITEMS><Item FixtureGUID="fix-a" SelectionIndex="0"/></ITEMS>'
        b"</Group>"
        b'<Object TypeName="TSpline3D" Name="ArcPath" GUID="spl-1" PosX="0" PosY="0" PosZ="0">'
        b'  <Points><Point X="0" Y="0" Z="0"/><Point X="100" Y="0" Z="200"/></Points>'
        b"</Object>"
        b"</Syncronorm_PackageFile>"
    )

    codec = DepenceCodec()

    # 1. Plain XML payload decodes cleanly without ZIP wrapper
    assert codec.sniff(package_xml, "show.depence")
    plain_res = codec.decode(package_xml)
    assert len(plain_res.document.fixtures) == 1

    # 2. Unencrypted ZIP with proprietary binary containers: parses XML cleanly, refuses to rip binary models/textures
    archive = _make_plain_zip(
        {
            "project.xml": package_xml,
            "Content/Geometry.dat": b"opaque-proprietary-binary",
            "Content/resource.depack": b"opaque-proprietary-textures",
        }
    )
    res = codec.decode(archive)
    doc = res.document
    assert len(doc.fixtures) == 1
    fx = doc.fixtures[0]
    # Slot1 min=2 => start_channel = 10 + (2 - 1) = 11, slots [2, 3(placeholder), 4] -> 3 channels
    assert fx.universe == 2
    assert fx.start_channel == 11
    prof = doc.get_fixture_profile(fx.def_id)
    assert prof is not None
    assert prof.channel_count == 3
    assert prof.channels[0] == "dimmer"
    assert prof.channels[2] == "motor_x"
    assert len(doc.fixture_groups) == 1
    assert len(doc.splines) == 1
    assert "glb_models" not in res.metadata
    assert any("FBX" in w and "glTF/GLB" in w and "MVR 1.6" in w for w in res.warnings)

    # 3. Encrypted .depence archive MUST be cleanly refused (zero circumvention)
    encrypted_archive = _make_flagged_encrypted_zip("project.xml")
    with pytest.raises(ValueError, match=r"does not decrypt.*MVR 1\.6.*GDTF 1\.2"):
        codec.decode(encrypted_archive)

    # 4. Security: XXE/DTD forbidden on unencrypted XML
    evil_xml = b'<!DOCTYPE foo [<!ENTITY xxe "bad">]><Syncronorm_PackageFile/>'
    evil_zip = _make_plain_zip({"project.xml": evil_xml})
    with pytest.raises(ValueError, match="DTD/ENTITY"):
        codec.decode(evil_zip)


@pytest.mark.contract
def test_patch_csv_and_ofl_codecs_roundtrip() -> None:
    csv_codec = PatchCsvCodec()
    csv_bytes = (
        "\ufeffChecked;ID;Name;Universe;StartChannel;DMXAddr;StagePos;Maker;Channels;PosX;PosZ;PosX_m;PosZ_m;RotX;RotZ\n"
        "1;1;Beam 230W;1;1;1.001;Truss;Generic;16;150.0;-250.0;1.5;-2.5;10.0;45.0\n"
        "1;2;Holder Node;1;17;1.017;Truss;Generic;0;0;0;0;0;0;0\n"
    ).encode("gb18030")
    res = csv_codec.decode(csv_bytes)
    assert len(res.document.fixtures) == 1
    assert len(res.warnings) == 1  # ch=0 container skipped
    fx = res.document.fixtures[0]
    assert fx.world_x == pytest.approx(150.0)
    assert fx.world_z == pytest.approx(250.0)  # Y_AXIS_SIGN = -1.0

    exported_csv = csv_codec.encode(res.document)
    re_res = csv_codec.decode(exported_csv.payload)
    assert re_res.document.fixtures[0].world_z == pytest.approx(250.0)

    # Built-in 46 OFL fixtures + single OFL JSON roundtrip
    builtin_profiles = expand_builtin_ofl_profiles()
    assert len(builtin_profiles) >= 46
    assert any("Beam 7R" in p.name for p in builtin_profiles)
    ofl_codec = OflFixtureCodec()
    ofl_json = json.dumps(
        {
            "name": "Test Spot",
            "categories": ["Moving Head"],
            "availableChannels": {
                "Dimmer": {"capability": {"type": "Intensity"}},
                "Pan": {"capability": {"type": "Pan"}},
                "Red": {"capability": {"type": "ColorIntensity", "color": "Red"}},
            },
            "modes": [{"name": "3ch", "channels": ["Dimmer", "Pan", "Red"]}],
        }
    ).encode("utf-8")
    ofl_doc = ofl_codec.decode(ofl_json).document
    assert ofl_doc.fixture_profiles[0].channels == ("dimmer", "motor_x", "R")
    ofl_re = ofl_codec.decode(ofl_codec.encode(ofl_doc).payload).document
    assert ofl_re.fixture_profiles[0].channel_count == 3


@pytest.mark.contract
def test_mvr_16_sub_01mm_roundtrip_gdtf_and_xchange(vectors: dict[str, Any]) -> None:
    mvr_codec = MvrCodec()
    gdtf_codec = GdtfCodec()

    prof = FixtureProfile(
        id="p_beam",
        name="Beam 6ch",
        channel_count=6,
        channels=("dimmer", "R", "G", "B", "motor_x", "motor_y"),
    )
    fx1 = FixtureInstance(
        id="fx-001",
        def_id="p_beam",
        name="FountainJet-01",
        universe=2,
        start_channel=17,
        pos_x=123.456,
        pos_y=-45.678,
        pos_z=89.012,
        world_x=123.456,
        world_z=-45.678,
        rot_x=15.0,
        rot_y=-30.0,
        rot_z=45.0,
    )
    doc = ProjectDocument(fixture_profiles=(prof,), fixtures=(fx1,))

    mvr_out = mvr_codec.encode(doc)
    assert mvr_codec.sniff(mvr_out.payload, "scene.mvr")
    mvr_in = mvr_codec.decode(mvr_out.payload).document
    assert len(mvr_in.fixtures) == 1
    fx_back = mvr_in.fixtures[0]
    assert fx_back.universe == 2
    assert fx_back.start_channel == 17
    # Position error << 0.1 mm (= 0.01 cm)
    err_mm = max(
        abs(fx_back.world_x - fx1.world_x) * 10.0,
        abs(fx_back.world_z - fx1.world_z) * 10.0,
        abs(fx_back.pos_z - fx1.pos_z) * 10.0,
    )
    assert err_mm < 0.01

    # GDTF proxy encode/decode
    gdtf_out = gdtf_codec.encode(doc)
    assert gdtf_codec.sniff(gdtf_out.payload, "proxy.gdtf")
    gdtf_in = gdtf_codec.decode(gdtf_out.payload)
    assert gdtf_in.document.fixture_profiles[0].channel_count == 6
    assert gdtf_in.metadata["manufacturer"] == "Qascade"

    # MVR-xchange golden wire hex check
    xvec = vectors["mvr_gdtf"]["mvr_xchange_framing"]
    frame = build_xchange_message(xvec["parsed_type"], xvec["parsed_payload"])
    assert frame.hex() == xvec["wire_hex"]
    kind, parsed_payload = parse_xchange_message(frame)
    assert kind == xvec["parsed_type"]
    assert parsed_payload == xvec["parsed_payload"]

    hub = MvrXchangeHub()
    station = MvrXchangeStation(station_uuid="aaa", station_name="Wubaiji")
    join_kind, join_body = parse_xchange_message(hub.join(station))
    assert join_kind == "MVR_JOIN_RET"
    assert join_body["OK"] is True
    hub.publish_commit(MvrXchangeCommit(file_uuid="f1", station_uuid="aaa"), mvr_out.payload)
    assert hub.request_commit_bytes("f1") == mvr_out.payload


@pytest.mark.contract
def test_otio_roundtrip_and_security_rejections() -> None:
    codec = OtioCodec()
    doc = ProjectDocument(
        metadata=ProjectMetadata(name="Act I", current_program_id="prog_1"),
        markers=(TimelineMarker(t=2.0, text="Drop", color="#EF994B"),),
        programs=(
            TimelineProgram(
                id="prog_1",
                name="Act I",
                tracks=(
                    Track(
                        id="tr_1",
                        name="MainTrack",
                        clips=(
                            Clip(id="c1", track_id="tr_1", timing=ClipTiming(start_time=1.0, duration=2.0)),
                            Clip(id="c2", track_id="tr_1", timing=ClipTiming(start_time=1.5, duration=1.0)),
                        ),
                    ),
                ),
            ),
        ),
    )
    exported = codec.encode(doc)
    assert codec.sniff(exported.payload, "show.otio")
    reimported = codec.decode(exported.payload).document
    assert reimported.programs[0].name == "Act I"
    assert len(reimported.programs[0].tracks) == 2  # overlapping clips split across 2 lanes
    assert reimported.markers[0].t == pytest.approx(2.0)
    assert reimported.markers[0].color == "#EF994B"

    # Security rejections
    bad_payloads = [
        b'{"OTIO_SCHEMA": "Timeline.1", "name": "a", "name": "b"}',
        b'{"OTIO_SCHEMA": "Timeline.1", "x": NaN}',
        b'{"OTIO_SCHEMA": "Timeline.1", "OTIO_REF": "bad"}',
        b'{"OTIO_SCHEMA": "Timeline.1", "tracks": {"OTIO_SCHEMA": "Evil.99"}}',
        (
            b'{"OTIO_SCHEMA": "Timeline.1", "name": "x", "tracks": {"OTIO_SCHEMA": "Stack.1", "children": '
            b'[{"OTIO_SCHEMA": "Track.1", "children": [{"OTIO_SCHEMA": "Clip.1", '
            b'"media_reference": {"OTIO_SCHEMA": "ExternalReference.1", "target_url": "javascript:alert(1)"}}]}]}}'
        ),
    ]
    for bad in bad_payloads:
        with pytest.raises(OtioInterchangeError):
            codec.decode(bad)


@pytest.mark.contract
def test_ddsf_and_qfpyro_codecs_and_schema_validation(vectors: dict[str, Any]) -> None:
    # DDSF Y/Z coordinate swap & roundtrip
    ddsf_codec = DdsfCodec()
    ddsf_bytes = json.dumps(
        {
            "version": 1,
            "duration": 4.0,
            "drone_count": 1,
            "drones": [{"id": 7}],
            "keyframes": [
                {
                    "time": 0.0,
                    "items": [
                        {"drone_id": 7, "type": "position", "value": [1.0, 2.0, 3.0]},
                        {"drone_id": 7, "type": "color", "value": [1.0, 0.5, 0.0]},
                    ],
                }
            ],
        }
    ).encode("utf-8")
    ddsf_doc = ddsf_codec.decode(ddsf_bytes).document
    e3d = json.loads(ddsf_doc.programs[0].visual_media.assets[0].inline_json)
    assert e3d["tracks"][0]["keys"][0]["position"] == [1.0, 3.0, 2.0]  # Y and Z swapped
    ddsf_re = json.loads(ddsf_codec.encode(ddsf_doc).payload.decode("utf-8"))
    assert ddsf_re["drones"] == [{"id": 7}]

    # QFPYRO real showcase validation against schema
    qfpyro_codec = QfpyroCodec()
    showcase = _REF_ROOT / "examples" / "grand_finale_showcase.qfpyro.json"
    schema_file = _REF_ROOT / "schemas" / "qfpyro.v1.schema.json"
    if showcase.is_file() and schema_file.is_file():
        raw_qf = showcase.read_bytes()
        assert qfpyro_codec.sniff(raw_qf[:512], showcase.name)
        res = qfpyro_codec.decode(raw_qf, options={"schema_path": schema_file, "extended_events": True})
        asset = res.document.programs[0].visual_media.assets[0]
        assert asset.duration_us == vectors["qfpyro"]["event_count_extended"]
        assert asset.kind == TrackKind.FIREWORK

        # Round-trip export must remain schema-valid
        exported_qf = qfpyro_codec.encode(res.document)
        reimported_qf = qfpyro_codec.decode(exported_qf.payload, options={"schema_path": schema_file})
        assert reimported_qf.document.programs[0].visual_media.assets[0].kind == TrackKind.FIREWORK

    # Schema rejection for unknown properties / bad format
    with pytest.raises(ValueError, match="schema validation failed"):
        qfpyro_codec.decode(json.dumps({"format": "qfpyro", "version": "1.0", "unknown_field": 123}).encode("utf-8"))
