"""Verify original timing, per-track occupancy and one-command history for musical phrases."""

from __future__ import annotations

import msgspec
import pytest
from tests.harness import ScenarioHarness

from wubaiji.application.music_guide import NoteIndex
from wubaiji.domain.dmx import DmxFrame
from wubaiji.domain.enums import HoldMode
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipTiming, TimelineProgram, Track
from wubaiji.domain.transcription import NoteTranscript, TranscribedNote
from wubaiji.ui.panels.timeline._phrase import plan_phrase
from wubaiji.ui.panels.timeline.viewmodel import TimelineViewModel

pytestmark = pytest.mark.unit


def _clip(name: str, start: float, duration: float = 0.2) -> Clip:
    return Clip(
        name,
        frames=(DmxFrame(1, 0, bytes([92]) + bytes(511)),),
        timing=ClipTiming(start_time=start, duration=duration, playback_rate=0.75),
    )


def _notes(*times: float) -> NoteIndex:
    return NoteIndex(NoteTranscript(tuple(TranscribedNote(t, t + 0.12, 60, 0, 0, 1) for t in times), "MIDI"))


def test_multi_track_group_offsets_conflicts_original_data_and_undo() -> None:
    a, b = _clip("a", 0), _clip("b", 0.2)
    tracks = (Track("left", clips=(a,)), Track("right", clips=(_clip("occupied", 2.33), b)))
    program = TimelineProgram("p", tracks=tracks)
    doc = ProjectDocument(programs=(program, TimelineProgram("other")), tracks=tracks)
    doc = msgspec.structs.replace(doc, metadata=msgspec.structs.replace(doc.metadata, current_program_id="p"))
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        vm = TimelineViewModel(h.ctx)
        idx = _notes(0.0, 0.25, 0.5, 0.9, 1.5, 2.0, 2.9)
        token = h.ctx.music_guide.begin()
        assert token
        assert h.ctx.music_guide.finish(token, idx)
        vm.select_clip("a")
        vm.select_clip("b", additive=True)
        plan = plan_phrase(vm.document, vm.selected_clip_ids, vm.is_track_locked, idx, (0, 3), 0.5)
        assert plan.starts == pytest.approx((0.5, 1.0, 1.4, 2.5))
        assert plan.skipped == 3
        assert not h.dmx.sent_frames
        assert vm.tracks == tracks
        assert vm.place_phrase(plan) == 8
        assert len(set(vm.selected_clip_ids)) == 8
        assert vm.document.programs[1] == doc.programs[1]
        assert vm.document.programs[0].tracks == vm.tracks
        assert vm.place_phrase(plan) == 0
        assert plan.additions["right"][0].start_time == pytest.approx(0.7)
        assert plan.additions["left"][0].frames is a.frames
        assert plan.additions["left"][0].timing.playback_rate == 0.75
        assert not h.dmx.sent_frames
        assert h.ctx.commands.undo() is not None
        assert vm.tracks == tracks
        assert h.ctx.commands.redo() is not None
        assert len(vm.tracks[0].clips) == 5


def test_busy_track_does_not_consume_preview_limit_and_nested_clips_are_respected() -> None:
    track = Track("t", clips=(_clip("short", 2), _clip("long", 0, 20), _clip("source", 21)))
    idx = _notes(*range(100))
    doc = ProjectDocument(tracks=(track,))
    plan = plan_phrase(doc, ("source",), lambda _: False, idx, (0, 90), 0)
    assert len(plan.starts) == 16
    assert plan.capped
    assert plan.starts[:2] == (20, 22)
    assert plan.skipped == 21


def test_excluding_low_confidence_and_selecting_drums_within_a_chord() -> None:
    idx = NoteIndex(
        NoteTranscript(
            (
                TranscribedNote(0, 1, 60, 90, 0, 1),
                TranscribedNote(0, 1, 36, 66, 9, 0),
                TranscribedNote(1, 2, 36, 44, 9, 0, 0.3),
                TranscribedNote(1.5, 2, 61, 66, 0, 1),
            ),
            "MIDI",
        )
    )
    doc = ProjectDocument(tracks=(Track("t", clips=(_clip("a", 4),)),))
    plan = plan_phrase(doc, ("a",), lambda _: False, idx, (0, 2), 0, lambda note: note.channel == 9)
    assert plan.starts == (0.0,)


def test_plan_invalidated_by_lock_document_and_music_replacement() -> None:
    doc = ProjectDocument(tracks=(Track("t", clips=(_clip("a", 0),)),))
    idx = _notes(1)
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        vm = TimelineViewModel(h.ctx)
        token = h.ctx.music_guide.begin()
        assert token
        assert h.ctx.music_guide.finish(token, idx)
        vm.select_clip("a")
        plan = plan_phrase(vm.document, vm.selected_clip_ids, vm.is_track_locked, idx, (0, 2), 0)
        vm.toggle_lock("t")
        assert not vm.place_phrase(plan)
        with pytest.raises(ValueError, match="锁定"):
            plan_phrase(vm.document, vm.selected_clip_ids, vm.is_track_locked, idx, (0, 2), 0)
        vm.toggle_lock("t")
        vm.toggle_solo("t")
        assert not vm.place_phrase(plan)
        plan = plan_phrase(vm.document, vm.selected_clip_ids, vm.is_track_locked, idx, (0, 2), 0)
        h.ctx.music_guide.clear()
        assert not vm.place_phrase(plan)
        assert len(vm.tracks[0].clips) == 1


def test_hold_and_empty_clips_cannot_be_multiplied() -> None:
    for clip in (
        Clip("a"),
        msgspec.structs.replace(
            _clip("a", 0), timing=ClipTiming(duration=1, hold_mode=next(x for x in HoldMode if x != HoldMode.NONE))
        ),
    ):
        doc = ProjectDocument(tracks=(Track("t", clips=(clip,)),))
        with pytest.raises(ValueError, match=r"保持|录制帧"):
            plan_phrase(doc, ("a",), lambda _: False, _notes(1), (0, 3), 0)
