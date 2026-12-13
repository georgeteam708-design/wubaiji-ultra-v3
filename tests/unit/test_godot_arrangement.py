"""Round-trip stage timing and nozzle-display edits without real outputs."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import msgspec
import pytest
from msgspec.structs import replace
from tests.harness import ScenarioHarness

from wubaiji.domain.enums import UiMode
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.timeline import Clip, ClipMetadata, ClipTiming, TimelineProgram, Track
from wubaiji.infrastructure._godot_arrangement import arrangement
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.godot_cues import edit_command, receive_cues, revision
from wubaiji.infrastructure.godot_stage import _rig, export_stage

pytestmark = pytest.mark.unit


def _document() -> ProjectDocument:
    clip = Clip("move", track_id="main", timing=ClipTiming(1.0, 3.0, 0.5, 20.0), metadata=ClipMetadata(label="水柱"))
    fixed = Clip("keep", track_id="main", timing=ClipTiming(4.0, 1.0))
    tracks = (Track("main", "水秀", clips=(clip, fixed)),)
    active = TimelineProgram("live", tracks=tracks)
    nozzle = FixtureInstance("A", def_id="pump", preview_physical={"water": {"height_m": 5}})
    return ProjectDocument(
        metadata=ProjectMetadata(current_program_id="live"),
        tracks=tracks,
        programs=(TimelineProgram("other", tracks=tracks), active),
        fixture_profiles=(FixtureProfile("pump", channels=("pump",)),),
        fixtures=(nozzle,),
    )


def _payload(doc: ProjectDocument, **fields: Any) -> bytes:
    return msgspec.json.encode({"revision": revision(doc), "markers": doc.markers, "loop": doc.loop, **fields})


def _edit(**changes: Any) -> dict[str, Any]:
    return {"track": "main", "clip": "move", "start": 6.5, "duration": 2.0, "rate": 2.5, **changes}


def _nozzle(**changes: Any) -> dict[str, Any]:
    return {"id": "A", "height_m": 23.4, "nozzle_radius_m": 0.026, **changes}


@pytest.mark.parametrize("mode", [UiMode.CLASSIC, UiMode.MINIMAL])
def test_arrangement_edits_use_one_undo_snapshot(mode: UiMode) -> None:
    doc = _document()
    with ScenarioHarness(initial_document=doc, initial_ui_mode=mode, load_builtins=False) as harness:
        original = harness.ctx.session.document
        assert arrangement(original)["tracks"][0]["clips"][0]["rate"] == 0.5
        payload = _payload(
            original,
            edits=[_edit()],
            fixture_edits=[_nozzle()],
            markers=[{"t": 1.0, "text": "起"}],
            loop={"start": 1, "end": 6},
        )
        bus = harness.ctx.commands
        changed = bus.execute(edit_command(original, payload))
        assert changed.tracks[0].clips[1].timing == ClipTiming(6.5, 2.0, 2.5, 20.0)
        assert changed.programs[1].tracks is changed.tracks
        assert changed.programs[0] is original.programs[0]
        assert changed.tracks[0].clips[0] is original.tracks[0].clips[1]
        assert changed.markers[0].text == "起"
        assert changed.loop is not None
        assert _rig(changed).fixtures[0]["max_height_m"] == 23.4
        # The session invalidates its fixture cache for any preview change.
        before = original.fixtures[0]
        assert replace(changed.fixtures[0], preview_physical=before.preview_physical) == before
        assert changed.fixture_profiles is original.fixture_profiles
        undo = bus.undo()
        assert undo is not None
        assert undo.tracks == original.tracks
        assert undo.fixtures == original.fixtures
        assert undo.loop == original.loop
        assert undo.markers == original.markers
        assert not bus.can_undo()
        redo = bus.redo()
        assert redo is not None
        assert redo.tracks == changed.tracks
        assert redo.fixtures == changed.fixtures
        assert not harness.sent_dmx_frames()


@pytest.mark.parametrize(("height", "radius"), [(0, 0), (250, 0.5), (14.25, 0.0235)])
def test_nozzle_overrides_survive_dmxt_round_trip(height: float, radius: float) -> None:
    doc = _document()
    physical = {
        "water": {"height_m": 12, "nozzle_radius_m": 0.3, "pump_channel": "pump"},
        "real_display_override": {"mode": "custom", "values": {"height_m": 8, "lamp_mount": "fixed"}},
        "unknown": {"keep": True},
    }
    nozzle = replace(doc.fixtures[0], preview_physical=physical)
    doc = replace(doc, fixtures=(nozzle, FixtureInstance("spare", def_id="pump", start_channel=2)))
    payload = _payload(doc, fixture_edits=[_nozzle(height_m=height, nozzle_radius_m=radius)])
    edited = edit_command(doc, payload).apply(doc)
    assert edited.fixtures[1] is doc.fixtures[1]
    assert edited.fixtures[0].preview_physical["water"] is physical["water"]
    assert edited.fixtures[0].preview_physical["unknown"] is physical["unknown"]
    assert physical["real_display_override"]["values"] == {"height_m": 8, "lamp_mount": "fixed"}
    assert edited.fixture_profiles is doc.fixture_profiles
    assert edited.fixtures[0].start_channel == doc.fixtures[0].start_channel
    codec = DmxtCodec()
    saved = codec.decode(codec.encode(edited).payload).document
    override = saved.fixtures[0].preview_physical["real_display_override"]
    assert override["mode"] == "custom"
    assert override["values"]["lamp_mount"] == "fixed"
    row = _rig(saved).fixtures[0]
    assert row["max_height_m"] == height
    assert row["nozzle_radius_m"] == radius
    assert row["nozzle_radius_authored"]


def test_root_only_programme_projects_only_timing_and_retains_unrelated_fields() -> None:
    doc = _document()
    track = doc.tracks[0]
    first, second = track.clips
    original = replace(doc, programs=(), metadata=ProjectMetadata(audio_path="private.wav"))
    projection = arrangement(original)
    assert set(projection) == {"tracks"}
    assert set(projection["tracks"][0]) == {"id", "name", "kind", "clips"}
    assert projection["tracks"][0]["clips"][0] == {
        "id": "move",
        "name": "水柱",
        "start": 1.0,
        "duration": 3.0,
        "rate": 0.5,
    }
    assert "private.wav" not in str(projection)
    edited = edit_command(original, _payload(original, edits=[_edit(), _edit(clip="keep", start=0.125)])).apply(
        original
    )
    after, moved = edited.tracks[0].clips
    assert after.id == second.id
    assert after.start_time == 0.125
    assert moved.metadata is first.metadata
    assert moved.frames is first.frames
    assert moved.fade is first.fade
    assert moved.effect is first.effect
    assert edited.metadata is original.metadata
    assert not edited.programs


@pytest.mark.parametrize(
    "change",
    [
        {"clip": "missing"},
        {"track": "missing"},
        {"track": " "},
        {"clip": "a" * 257},
        {"clip": None},
        {"rate": True},
        {"rate": 0},
        {"rate": 100.01},
        {"rate": "2"},
        {"start": -0.01},
        {"start": 86400},
        {"duration": 0},
        {"duration": 0.023},
        {"duration": float("inf")},
        {"frames": []},
    ],
)
def test_invalid_retiming_is_rejected(change: dict[str, Any]) -> None:
    doc = _document()
    with pytest.raises(ValueError, match=r"片段|轨道|\$\.edits"):
        edit_command(doc, _payload(doc, edits=[_edit(**change)]))


@pytest.mark.parametrize(
    "change",
    [
        {"id": "missing"},
        {"id": "pump-only"},
        {"id": "off"},
        {"id": "bad-address"},
        {"id": "lamp"},
        {"height_m": True},
        {"height_m": -0.1},
        {"height_m": 251},
        {"nozzle_radius_m": 0.5001},
        {"nozzle_radius_m": -0.1},
        {"nozzle_radius_m": float("nan")},
        {"start_channel": 5},
    ],
)
def test_only_original_visible_nozzles_can_be_edited(change: dict[str, Any]) -> None:
    doc = _document()
    fixtures = (
        *doc.fixtures,
        FixtureInstance("pump-only", def_id="pump", preview_physical={"water": {"emitter": False}}),
        FixtureInstance("off", def_id="pump", preview_physical={"water": {"role": "none"}}),
        FixtureInstance("bad-address", def_id="pump", start_channel=9999),
        FixtureInstance("lamp", def_id="rgb"),
    )
    doc = replace(
        doc,
        fixtures=fixtures,
        fixture_profiles=(*doc.fixture_profiles, FixtureProfile("rgb", channels=("R", "G", "B"))),
    )
    with pytest.raises(ValueError, match=r"喷口|\$\.fixture_edits"):
        edit_command(doc, _payload(doc, edits=[_edit()], fixture_edits=[_nozzle(**change)]))


def test_rejects_duplicates_and_excessive_payloads() -> None:
    doc = _document()
    for changes in (
        {"edits": [_edit(), _edit()]},
        {"fixture_edits": [_nozzle(), _nozzle()]},
        {"edits": [_edit()] * 4097},
        {"fixture_edits": [_nozzle()] * 8193},
    ):
        with pytest.raises(ValueError, match=r"重复|length <="):
            edit_command(doc, _payload(doc, **changes))
    with pytest.raises(ValueError, match="2 MiB"):
        edit_command(doc, b" " * (2 * 1024 * 1024 + 1))


def test_cut_exports_absolute_times_without_source_content(tmp_path: Path) -> None:
    doc = _document()
    stage = export_stage(doc, tmp_path / "fragment.json", start_s=1.25, duration_s=0.4, fps=5)
    data = msgspec.json.decode(stage.read_bytes())
    assert data["start_s"] == 1.25
    assert data["revision"] == revision(doc)
    assert data["arrangement"] == arrangement(doc)
    assert data["arrangement"]["tracks"][0]["clips"][0]["start"] == 1.0
    change = _payload(doc, edits=[_edit()], fixture_edits=[_nozzle(height_m=0, nozzle_radius_m=0)])
    after = edit_command(doc, change).apply(doc)
    changed = export_stage(after, tmp_path / "edited.json", start_s=1.25, duration_s=0.4, fps=5)
    snapshot = msgspec.json.decode(changed.read_bytes())
    assert snapshot["revision"] != data["revision"]
    assert snapshot["arrangement"]["tracks"][0]["clips"][1]["rate"] == 2.5
    assert snapshot["fixtures"][0]["max_height_m"] == 0
    assert snapshot["fixtures"][0]["nozzle_radius_m"] == 0
    assert snapshot["fixtures"][0]["nozzle_radius_authored"]


def test_ambiguous_targets_and_malformed_existing_overrides_are_preserved() -> None:
    doc = _document()
    first = doc.tracks[0]
    repeated = replace(first, clips=(*first.clips, first.clips[0]))
    for ambiguous in (
        replace(doc, programs=(doc.programs[1], doc.programs[1])),
        replace(doc, programs=(), tracks=(first, first)),
        replace(doc, programs=(), tracks=(repeated,)),
    ):
        with pytest.raises(ValueError, match="重复"):
            edit_command(ambiguous, _payload(ambiguous, edits=[_edit()]))
    broken = replace(doc.fixtures[0], preview_physical={"real_display_override": {"values": "legacy"}})
    invalid = replace(doc, fixtures=(broken,))
    with pytest.raises(ValueError, match="格式"):
        edit_command(invalid, _payload(invalid, fixture_edits=[_nozzle()]))


def test_changed_original_definition_or_imported_water_rejects_a_stale_nozzle() -> None:
    doc = _document()
    payload = _payload(doc, fixture_edits=[_nozzle()])
    redefined = replace(doc, fixture_profiles=(replace(doc.fixture_profiles[0], channels=("pump", "valve")),))
    engine = replace(doc.substores.engine3d_state, extra={"depence_kinematics": {"pump": {"water": {"height": 12.5}}}})
    imported = replace(doc, substores=replace(doc.substores, engine3d_state=engine))
    for changed in (imported, redefined):
        with pytest.raises(ValueError, match="合并"):
            edit_command(changed, payload)


def test_conflicts_between_validation_and_execution_are_rejected() -> None:
    doc = _document()
    payload = _payload(doc, edits=[_edit()], fixture_edits=[_nozzle()])
    command = edit_command(doc, payload)
    timing = edit_command(doc, _payload(doc, edits=[_edit(start=19)])).apply(doc)
    display = edit_command(doc, _payload(doc, fixture_edits=[_nozzle(height_m=38)])).apply(doc)
    switched = replace(doc, metadata=replace(doc.metadata, current_program_id="other"))
    for stale in [timing, display, switched, replace(doc, revision=1)]:
        with pytest.raises(ValueError, match="合并"):
            command.apply(stale)
        with pytest.raises(ValueError, match="合并"):
            edit_command(stale, payload)


def test_failed_transfer_retains_ticket_and_entire_original(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APPDATA", str(tmp_path))
    ticket = "b" * 32
    inbox = tmp_path / "WubaijiUltra/Stage/inbox"
    inbox.mkdir(parents=True)
    payload = inbox / f"{ticket}.cues"
    with ScenarioHarness(initial_document=_document(), load_builtins=False) as harness:
        doc = harness.ctx.session.document
        payload.write_bytes(_payload(doc, edits=[_edit()], fixture_edits=[_nozzle(id="other")]))
        with pytest.raises(ValueError, match="喷口"):
            receive_cues(harness.ctx, ticket)
        assert payload.exists()
        assert harness.ctx.session.document is doc
        assert not harness.ctx.commands.can_undo()
        assert not harness.sent_dmx_frames()
