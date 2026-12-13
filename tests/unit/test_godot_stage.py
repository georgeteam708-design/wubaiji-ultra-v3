"""Godot stage snapshots from a real bundled show and isolated patch fixtures."""

from __future__ import annotations

import base64
import json
import struct
from pathlib import Path
from typing import Any

import pytest
from msgspec.structs import replace
from tests.harness import ScenarioHarness

from wubaiji.application.playback_service import PlaybackService
from wubaiji.domain.dmx import DmxFrame
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile, HydraulicNetworkSpec
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.substores import AudioClipStateDoc, ProjectSubstores
from wubaiji.domain.timeline import Clip, ClipTiming, TimelineProgram, Track
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.godot_stage import export_preview, export_stage
from wubaiji.infrastructure.native_adapters import NativeTimelineBackend
from wubaiji.infrastructure.scene_snapshot import import_model
from wubaiji.infrastructure.world_environments import WORLDS

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).resolve().parents[2]


def _read(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf8"))


def _rig(packet: bytes, *rows: tuple[FixtureProfile, FixtureInstance], duration: float = 1.0) -> ProjectDocument:
    frames = tuple(DmxFrame(1, t, packet.ljust(512, b"\0")) for t in (0.0, duration))
    clip = Clip(
        id="burst",
        track_id="pool",
        frames=frames,
        timing=ClipTiming(duration=duration),
        active_channels_by_universe={1: tuple(range(1, len(packet) + 1))},
    )
    return ProjectDocument(
        fixture_profiles=tuple(p for p, f in rows),
        fixtures=tuple(f for p, f in rows),
        tracks=(Track(id="pool", clips=(clip,)),),
    )


def test_empty_view_has_worlds_and_never_sends(tmp_path: Path) -> None:
    with ScenarioHarness(load_builtins=False) as h:
        before = h.ctx.session.document
        data = _read(export_preview(before, tmp_path / "stage" / "empty.json"))
        assert h.ctx.session.document is before
        assert not h.sent_dmx_frames()
    assert data["schema"] == 1
    assert data["world"] == ""
    assert data["frame_count"] == 1
    assert not data["fixtures"]
    assert not data["devices"]
    assert all(data[k] == "" for k in ("samples", "lamps", "directions", "lifts"))
    assert [w["key"] for w in data["worlds"]] == [w.key for w in WORLDS]
    assert all(Path(w["path"]).is_file() for w in data["worlds"])


def test_bay_show_matches_every_channel_at_cut_without_altering_project(tmp_path: Path) -> None:
    demo = _ROOT / "tests/fixtures/stage/bay_stage.dmxt"
    original = demo.read_bytes()
    doc = DmxtCodec().decode(original).document
    data = _read(export_stage(doc, tmp_path / "cut.json", start_s=4.5, duration_s=1.25, fps=24))
    assert demo.read_bytes() == original
    assert len(data["models"]) == 50
    assert all(Path(m["path"]).is_absolute() for m in data["models"])
    assert len(data["fixtures"]) == 64
    assert not data["devices"]
    assert data["fixtures"][0]["position"] == [14.5, 0, -4.5]
    assert data["water_y"] == pytest.approx(-0.02)
    assert (data["start_s"], data["duration"], data["frame_count"], data["fps"]) == (4.5, 1.25, 30, 24)
    raw = base64.b64decode(data["samples"], validate=True)
    assert len(raw) == 30 * 64 * 4
    assert all(row["active"] for row in data["fixtures"])
    backend = PlaybackService(backend=NativeTimelineBackend())
    backend.load_project(doc)
    for i in range(30):
        packet = backend.evaluate_at(4.5 + i / 24)[1].channels
        expected = b"".join(bytes([packet[x + 3]]) + packet[x : x + 3] for x in range(0, 320, 5))
        assert raw[i * 256 : (i + 1) * 256] == expected


@pytest.mark.parametrize("mount", ["sleeve", "fixed", "frame", "unknown"])
def test_snapshot_preserves_authored_installation_and_explicit_zero(tmp_path: Path, mount: str) -> None:
    nozzle = FixtureProfile(id="n", channels=("valve", "R", "G", "B"))
    instance = FixtureInstance(
        id="unit",
        def_id="n",
        preview_physical={"lamp_mount": mount, "water": {"role": "fan", "nozzle_radius_m": 0.0}},
    )
    doc = _rig(bytes([255, 0, 0, 0]), (nozzle, instance))
    row = _read(export_preview(doc, tmp_path / "nozzle.json"))["fixtures"][0]
    assert row.get("lamp_mount") == (None if mount == "unknown" else mount)
    assert row["nozzle_radius_authored"]
    assert row["nozzle_radius_m"] == 0


def test_sandbox_identity_separates_projects_without_exposing_paths(tmp_path: Path) -> None:
    def identity(directory: str) -> str:
        path = str(tmp_path / directory / "lake.dmxt")
        return str(_read(export_preview(ProjectDocument(), tmp_path / "preview.json", project_file=path))["sandbox_id"])

    first = identity("east")
    assert first == identity("east/./")
    assert first != identity("west")
    assert len(bytes.fromhex(first)) == 32


def test_hidden_pump_hydraulics_gate_and_dimming(tmp_path: Path) -> None:
    inlet = FixtureProfile(id="in", channels=("pump",))
    pump = FixtureInstance(id="supply", def_id="in", preview_physical={"water": {"emitter": False}})
    jet = FixtureProfile(id="j", channels=("valve", "R", "G", "B", "W", "dimmer", "function_1"))
    fx = FixtureInstance(
        id="jet",
        def_id="j",
        start_channel=2,
        hydraulic=HydraulicNetworkSpec(("supply",), pipe_loss=0.25),
        preview_physical={
            "water": {"role": "fan", "gate_channel": "function_1", "open_ranges": [{"dmx_min": 0, "dmx_max": 0}]}
        },
    )
    document = _rig(bytes([200, 255, 220, 20, 0, 10, 128, 0]), (jet, fx), (inlet, pump))
    data = _read(export_stage(document, tmp_path / "rig.json", fps=1))
    assert [x["role"] for x in data["fixtures"]] == ["fan"]
    assert [x["role"] for x in data["devices"]] == ["pump"]
    assert base64.b64decode(data["samples"]) == bytes([150, 115, 15, 5])
    closed = _rig(bytes([200, 255, 220, 20, 0, 10, 128, 1]), (jet, fx), (inlet, pump))
    assert base64.b64decode(_read(export_stage(closed, tmp_path / "rig.json", fps=1))["samples"])[0] == 0


def test_lamp_only_and_target_direction_after_batch_boundary(tmp_path: Path) -> None:
    nozzle = FixtureProfile(
        id="axis", channels=("pump", "motor_x", "motor_x_fine"), motor_ranges={"motor_x": (-90, 90)}
    )
    fx = FixtureInstance(id="turn", def_id="axis", rot_y=90)
    lamp = FixtureProfile(id="rgb", channels=("R", "G", "B"))
    head = FixtureInstance(id="head", def_id="rgb", start_channel=4)
    doc = _rig(bytes([240, 255, 255, 90, 13, 76]), (nozzle, fx), (lamp, head))
    data = _read(export_stage(doc, tmp_path / "turn.json", fps=65))
    assert data["direction_count"] == data["lamp_count"] == 1
    assert data["fixtures"][0]["direction_index"] == data["devices"][0]["lamp_index"] == 0
    assert base64.b64decode(data["directions"]) == bytes([255, 128, 128]) * 65
    assert base64.b64decode(data["lamps"]) == bytes([90, 13, 76]) * 65
    data = _read(export_preview(replace(doc, fixtures=(head,)), tmp_path / "lamp.json"))
    assert not data["fixtures"]
    assert not data["samples"]
    assert base64.b64decode(data["lamps"]) == bytes([90, 13, 76]) * 30


def test_auto_budget_and_atomic_replacement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from wubaiji.infrastructure import godot_stage

    monkeypatch.setattr(godot_stage, "_MAX_FRAMES", 7)
    doc = _rig(b"\xff", (FixtureProfile(id="jet", channels=("pump",)), FixtureInstance(id="a", def_id="jet")))
    target = tmp_path / "camera.json"
    data = _read(export_preview(doc, target))
    assert data["fps"] == 7
    assert data["frame_count"] == 7
    with pytest.raises(ValueError, match="预算"):
        export_stage(doc, target, fps=8)
    monkeypatch.setattr(godot_stage, "_MAX_FRAMES", 4)
    with pytest.raises(ValueError, match="预算"):
        export_preview(doc, target)
    assert _read(target) == data
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("fps", [0, -1, 121, True])
def test_invalid_frame_rate(tmp_path: Path, fps: int) -> None:
    with pytest.raises(ValueError, match="采样率"):
        export_stage(ProjectDocument(), tmp_path / "bad.json", fps=fps)


def test_invalid_timing_or_output_suffix(tmp_path: Path) -> None:
    doc = ProjectDocument()
    with pytest.raises(ValueError, match="JSON"):
        export_stage(doc, tmp_path / "project.dmxt")
    with pytest.raises(ValueError, match="起点"):
        export_stage(doc, tmp_path / "stage.json", start_s=-1)
    with pytest.raises(ValueError, match="时长"):
        export_preview(doc, tmp_path / "stage.json", duration_s=float("nan"))


@pytest.mark.parametrize("extension", ["wav", "MP3", "ogg"])
def test_audio_alignment_across_cuts_programmes_and_replacement(tmp_path: Path, extension: str) -> None:
    source = tmp_path / "素材" / f"原声 1.{extension}"
    source.parent.mkdir()
    source.write_bytes(b"audio reference only")
    project = tmp_path / "演出.dmxt"
    timeline = _rig(b"\x01", duration=15).tracks
    settings = AudioClipStateDoc(start_time=3.5, gain_db=-3.0, muted=True, fade_out=2.0)
    programme = TimelineProgram(
        id="selected",
        tracks=timeline,
        audio_path=source.relative_to(tmp_path).as_posix(),
        audio_clip_state={"start_time": 0.0, "muted": False, "gain_db": 0.0, "fade_in": 1.0},
    )
    document = ProjectDocument(
        metadata=ProjectMetadata(current_program_id="selected"),
        programs=(TimelineProgram(id="other"), programme),
        substores=ProjectSubstores(audio_clip_state=settings),
    )
    target = tmp_path / "cache" / "view.json"
    data = _read(export_preview(document, target, project_file=str(project), start_s=6.5, duration_s=2.0))
    assert data["audio_path"] == source.as_posix()
    assert data["audio_status"] == "ready"
    assert data["audio_offset"] == 0.0
    assert data["audio_gain_db"] == 0.0
    assert not data["audio_muted"]
    assert (data["audio_fade_in"], data["audio_fade_out"]) == (1.0, 2.0)
    assert data["start_s"] == 6.5
    # Replacing the root source before programme sync must select its new start, gain and mute.
    changed = replace(document, metadata=replace(document.metadata, audio_path=source.as_uri()))
    updated = _read(export_preview(changed, target, start_s=6.5))
    assert updated["audio_offset"] == 3.5
    assert updated["audio_gain_db"] == -3.0
    assert updated["audio_muted"]
    assert updated["audio_path"] == source.as_posix()
    assert source.read_bytes() == b"audio reference only"
    assert list(target.parent.iterdir()) == [target]


@pytest.mark.parametrize(
    ("reference", "status"),
    [
        ("", "empty"),
        ("missing.wav", "missing"),
        ("file.flac", "unsupported"),
        ("https://example.org/a.ogg", "unsupported"),
    ],
)
def test_missing_or_nonlocal_audio_does_not_block_the_stage(tmp_path: Path, reference: str, status: str) -> None:
    document = ProjectDocument(metadata=ProjectMetadata(audio_path=reference))
    data = _read(export_preview(document, tmp_path / "view.json", project_file=str(tmp_path / "show.dmxt")))
    assert data["audio_status"] == status
    assert data["audio_path"] == ""


@pytest.mark.parametrize("binary", [True, False])
def test_resource_references_are_relative_to_the_model(tmp_path: Path, binary: bool) -> None:
    project = tmp_path / "工程.dmxt"
    source = tmp_path / "模型" / ("anchor.glb" if binary else "anchor.gltf")
    source.parent.mkdir()
    external = source.parent / "石 材.png"
    external.write_bytes(b"image")

    def save(uri: str) -> None:
        body = json.dumps(
            {
                "asset": {"version": "2.0"},
                "images": [{"uri": uri}],
                "buffers": [{"uri": "data:application/octet-stream;base64,AA=="}],
            }
        ).encode()
        if binary:
            body += b" " * (-len(body) % 4)
            body = struct.pack("<4sIII4s", b"glTF", 2, len(body) + 20, len(body), b"JSON") + body
        source.write_bytes(body)

    save("石%20材.png")
    document = import_model(
        ProjectDocument(), source=str(source), project_file=str(project), identity="m", position=(1, 2, 3)
    )
    output = tmp_path / "other" / "stage.json"
    data = _read(export_stage(document, output, project_file=str(project)))
    assert data["models"][0]["path"] == source.as_posix()
    assert data["models"][0]["position"] == [1, 2, 3]
    with pytest.raises(ValueError, match="unanchored"):
        export_stage(document, output)
    for uri in ("不存在.png", "%2E%2E/other.png", "https://example.org/image.png"):
        save(uri)
        with pytest.raises(ValueError, match="模型资源"):
            export_stage(document, output, project_file=str(project))
    assert _read(output) == data
