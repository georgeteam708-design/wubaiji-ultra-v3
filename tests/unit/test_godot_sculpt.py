"""Sculpt edits share one undoable, revision-checked stage transaction."""

from __future__ import annotations

from typing import Any

import pytest
from msgspec.structs import replace
from tests.harness import ScenarioHarness
from tests.unit.test_godot_arrangement import _document, _edit, _payload

from wubaiji.application.commands import with_document_tracks
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import ClipFadeConfig, Track
from wubaiji.infrastructure._godot_arrangement import ClipEdit, arrangement
from wubaiji.infrastructure.godot_cues import edit_command, revision

pytestmark = pytest.mark.unit


def _faded(**changes: Any) -> ProjectDocument:
    doc = _document()
    track = doc.tracks[0]
    first, second = track.clips
    fade = ClipFadeConfig(
        fade_in=0.25,
        fade_out=0.5,
        fade_direction="left",
        fade_type_ratio_in={"pump": 0.65},
        transition_curve_in="linear",
        transition_curve_out="exp",
    )
    clip = replace(first, fade=replace(fade, **changes))
    return with_document_tracks(doc, (replace(track, clips=(clip, second)),))


def test_projection_distinguishes_dmx_roles_and_only_exports_editable_fades() -> None:
    doc = _faded()
    tracks = (*doc.tracks, Track("folder", is_folder=True), Track("mod", is_audio_mod=True))
    main, folder, mod = arrangement(with_document_tracks(doc, tracks))["tracks"]
    assert "is_folder" not in main
    assert "is_audio_mod" not in main
    assert main["kind"] == folder["kind"] == mod["kind"] == "dmx"
    assert folder["is_folder"] is True
    assert mod["is_audio_mod"] is True
    first, second = main["clips"]
    assert first == {
        "id": "move",
        "name": "水柱",
        "start": 1.0,
        "duration": 3.0,
        "rate": 0.5,
        "fade_in": 0.25,
        "fade_out": 0.5,
        "curve": "exp",
    }
    assert not {"fade_in", "fade_out", "curve"}.intersection(second)


def test_sculpt_fade_only_and_retimed_clips_share_one_undo() -> None:
    with ScenarioHarness(initial_document=_faded(), load_builtins=False) as harness:
        doc = harness.ctx.session.document
        first, second = doc.tracks[0].clips
        edits = [
            _edit(start=1.0, duration=3.0, rate=0.5, fade_in=0, curve="linear"),
            _edit(clip="keep", start=0.25, duration=2.0, fade_in=1.0, fade_out=1.0, curve="exp"),
        ]
        bus = harness.ctx.commands
        result = bus.execute(edit_command(doc, _payload(doc, edits=edits)))
        moved, faded = result.tracks[0].clips
        assert faded == replace(first, fade=replace(first.fade, fade_in=0.0, transition_curve_out="linear"))
        assert moved == replace(
            second,
            timing=replace(second.timing, start_time=0.25, duration=2.0, playback_rate=2.5),
            fade=replace(second.fade, fade_in=1.0, fade_out=1.0, transition_curve_out="exp"),
        )
        assert result.programs[1].tracks == result.tracks
        assert result.programs[0] is doc.programs[0]
        restored = bus.undo()
        assert restored is not None
        assert restored.tracks == doc.tracks
        assert restored.programs == doc.programs
        assert not bus.can_undo()
        redone = bus.redo()
        assert redone is not None
        assert redone.tracks == result.tracks
        assert redone.programs == result.programs
        assert not harness.sent_dmx_frames()


def test_omitted_fields_preserve_existing_fade_even_on_shorter_clip() -> None:
    doc = _faded(transition_curve_out="legacy")
    assert "curve" not in arrangement(doc)["tracks"][0]["clips"][0]
    original = doc.tracks[0].clips[0]
    for changes in ({}, {"fade_out": 0.0}):
        edit = _edit(start=0.0, duration=0.25, **changes)
        updated = edit_command(doc, _payload(doc, edits=[edit])).apply(doc).tracks[0].clips[0]
        assert updated.fade == replace(original.fade, **changes)


def test_fade_only_preserves_existing_order_of_simultaneous_clips() -> None:
    doc = _faded()
    track = doc.tracks[0]
    first, second = track.clips
    aligned = replace(second, timing=replace(second.timing, start_time=first.start_time))
    doc = with_document_tracks(doc, (replace(track, clips=(first, aligned)),))
    edit = _edit(start=1.0, duration=3.0, rate=0.5, fade_out=0.0)
    changed = edit_command(doc, _payload(doc, edits=[edit])).apply(doc)
    assert changed.tracks[0].clips == (replace(first, fade=replace(first.fade, fade_out=0.0)), aligned)


@pytest.mark.parametrize("edge", ["fade_in", "fade_out"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), -0.5])
def test_nonfinite_or_negative_edge_is_rejected_before_json_encoding(edge: str, value: float) -> None:
    # JSON would encode a non-finite float as null, masking an invalid model value.
    with pytest.raises(ValueError, match="淡"):
        ClipEdit(**_edit(**{edge: value}))
    with pytest.raises(ValueError, match="淡"):
        arrangement(_faded(**{edge: value}))


@pytest.mark.parametrize(
    "bad",
    [
        {"fade_in": -0.01},
        {"fade_out": -0.01},
        {"fade_in": 1.0001},
        {"fade_out": 1.0001},
        {"fade_in": True},
        {"fade_out": "0"},
        {"fade_in": None},
        {"fade_out": None},
        {"fade_in": float("nan")},
        {"fade_out": float("inf")},
        {"curve": None},
        {"curve": "sine"},
        {"curve": ""},
        {"curve": False},
    ],
)
def test_invalid_sculpt_rejects_the_whole_batch(bad: dict[str, Any]) -> None:
    doc = _faded()
    edits = [_edit(clip="keep", fade_in=0.125), _edit(**bad)]
    with pytest.raises(ValueError, match=r"淡|曲线|片段|\$\.edits"):
        edit_command(doc, _payload(doc, edits=edits))


@pytest.mark.parametrize("change", [{"fade_in": 0.0}, {"fade_out": 0.625}, {"transition_curve_out": "linear"}])
def test_concurrent_fade_change_conflicts_at_validation_and_execution(change: dict[str, Any]) -> None:
    doc = _faded()
    payload = _payload(doc, edits=[_edit(fade_in=0.75)])
    command = edit_command(doc, payload)
    concurrent = _faded(**change)
    assert revision(doc) != revision(concurrent)
    with pytest.raises(ValueError, match="合并"):
        edit_command(concurrent, payload)
    with pytest.raises(ValueError, match="合并"):
        command.apply(concurrent)
