"""Synthetic phrase review through the existing note index, prompt and placement paths."""

from __future__ import annotations

import json
import math

import pytest
from tests.harness import ScenarioHarness

from wubaiji.application.music_guide import NoteIndex
from wubaiji.application.music_phrase_selection import PhraseFilter, select_phrase
from wubaiji.domain.dmx import DmxFrame
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipTiming, Track
from wubaiji.domain.transcription import NoteTranscript, TranscribedNote
from wubaiji.infrastructure.ai import music_reading
from wubaiji.ui.panels.timeline._phrase import plan_phrase
from wubaiji.ui.panels.timeline.viewmodel import TimelineViewModel

pytestmark = pytest.mark.unit


def _note(start: float, pitch: int, *, channel: int = 0, confidence: float | None = None) -> TranscribedNote:
    # MuScriptor has no velocity or original MIDI channel. Channel 9 marks drums.
    return TranscribedNote(start, start + 0.25, pitch, 0, channel, -1, confidence)


def _index(*notes: TranscribedNote) -> NoteIndex:
    return NoteIndex(NoteTranscript(notes, "MuScriptor Large"))


def test_all_preserves_overlap_but_filtered_attacks_are_half_open() -> None:
    released = _note(0.75, 58)
    held = TranscribedNote(0.0, 3.0, 91, 0, 0, -1)
    first = _note(1.0, 60, confidence=0.5)
    uncertain = _note(1.5, 88, confidence=0.499)
    tail = _note(1.99, 63)
    following = _note(2.0, 76)
    index = _index(uncertain, following, held, released, tail, first)
    all_notes = select_phrase(index, (1.0, 2.0))
    assert all_notes.mode is PhraseFilter.ALL
    assert all_notes.notes == (held, first, uncertain, tail)
    top = select_phrase(index, (1.0, 2.0), PhraseFilter.TOP)
    assert top.notes == (first, tail)
    assert top.total == all_notes.total == 4
    assert index.accents(*all_notes.interval, accept=all_notes.accepts) == (1.0, 1.99)
    assert top.notes[-1] is tail
    assert tail.end_s > 2.0
    assert select_phrase(index, (1.0, 2.0)) == all_notes


def test_chords_anchor_on_first_eligible_note_and_break_equal_pitch_ties_by_time() -> None:
    # 0.15 is exactly a new group despite 0.1 + 0.05 rounding slightly upwards.
    low = _note(0.1, 52)
    high = _note(0.14, 75)
    tie = _note(0.149, 75)
    next_low = _note(0.15, 44)
    next_high = _note(0.18, 68)
    drum = _note(0.07, 90, channel=9)
    uncertain = _note(0.08, 92, confidence=0.1)
    index = _index(tie, high, next_low, next_high, uncertain, low, drum)
    span = (-0.5, 1.0)
    assert select_phrase(index, span, PhraseFilter.TOP).notes == (high, next_high)
    assert select_phrase(index, span, PhraseFilter.BASS).notes == (low, next_low)
    assert select_phrase(index, span, PhraseFilter.DRUMS).notes == (drum,)


def test_sustain_uses_original_duration_even_when_selection_ends_early() -> None:
    half = TranscribedNote(0.2, 0.7, 62, 0, 0, -1)
    short = TranscribedNote(0.3, 0.799, 71, 0, 0, -1)
    drum = TranscribedNote(0.4, 1.5, 36, 0, 9, -1)
    low_score = TranscribedNote(0.5, 1.75, 50, 0, 0, -1, 0.1)
    index = _index(half, short, drum, low_score)
    result = select_phrase(index, (0.0, 0.6), PhraseFilter.SUSTAIN)
    assert result.notes == (half,)
    assert result.total == 4
    assert "1/4" in result.summary
    assert "500" in result.mode.explanation
    assert "缺少力度" in music_reading.summarize_music(result.notes)


@pytest.mark.parametrize("span", [(1.0, 1.0), (1.0, 0.0), (3.0, 4.0)])
def test_empty_interval_never_falls_back_to_whole_score(span: tuple[float, float]) -> None:
    note = _note(0.9, 64)
    index = _index(note)
    for mode in PhraseFilter:
        result = select_phrase(index, span, mode)
        assert result.notes == ()
        assert result.total == 0
        assert not result.accepts(note)


@pytest.mark.parametrize("span", [(math.nan, 1), (0, math.inf), (-math.inf, 3)])
def test_nonfinite_selection_is_rejected(span: tuple[float, float]) -> None:
    with pytest.raises(ValueError, match="选区时间无效"):
        select_phrase(_index(_note(0, 72)), span)


def test_exclusion_does_not_promote_a_chord_mate_or_mutate_the_original() -> None:
    low = _note(0.0, 55)
    high = _note(0.0, 72)
    next_note = _note(1.0, 67)
    index = _index(high, low, next_note)
    original = index.notes
    span = (0.0, 2.0)
    selection = select_phrase(index, span, PhraseFilter.TOP)
    review = selection.without(frozenset({high}))
    assert review.notes == (next_note,)
    assert review.total == 3
    assert "1/3" in review.summary
    assert not review.accepts(low)
    assert not review.accepts(high)
    assert review.accepts(next_note)
    assert review.without(frozenset({next_note})).notes == ()
    assert selection.notes == (high, next_note)
    assert selection.without(frozenset()).notes == (high, next_note)
    assert index.notes is original
    assert original == (low, high, next_note)
    assert review.matches(index, span)
    assert not review.matches(index, (0.0, 1.0))
    assert not review.matches(_index(*original), span)
    assert not review.matches(None, span)


def test_cancelled_retranscription_keeps_review_until_a_new_score_is_accepted() -> None:
    first, second = _note(1.0, 60), _note(2.0, 64)
    span = (0.0, 3.0)
    index = _index(first, second)
    replacement = _index(first, second)
    with ScenarioHarness(load_builtins=False) as h:
        h.audio.load_file("synthetic.wav")
        h.audio.seek(1.25)
        guide = h.ctx.music_guide
        token = guide.begin()
        assert token is not None
        assert guide.finish(token, index)
        review = select_phrase(index, span, PhraseFilter.TOP).without(frozenset({first}))
        cancelled = guide.begin()
        assert cancelled is not None
        cancelled.set()
        assert not guide.finish(cancelled, replacement)
        assert review.matches(guide.index, span)
        assert review.notes == (second,)
        retry = guide.begin()
        assert retry is not None
        assert guide.finish(retry, replacement)
        assert not review.matches(guide.index, span)
        assert h.audio.loaded_path == "synthetic.wav"
        assert h.audio.position_s() == 1.25
        assert not h.sent_dmx_frames()


def test_reviewed_notes_drive_local_prompt_and_reversible_placement_without_output() -> None:
    clip = Clip("source", frames=(DmxFrame(1, 0),), timing=ClipTiming(start_time=5, duration=0.2))
    track = Track("track", clips=(clip,))
    kick = _note(1.0, 36, channel=9)
    snare = _note(2.0, 38, channel=9)
    index = _index(kick, _note(1.5, 60), snare)
    with ScenarioHarness(initial_document=ProjectDocument(tracks=(track,)), load_builtins=False) as h:
        guide = h.ctx.music_guide
        token = guide.begin()
        assert token is not None
        assert guide.finish(token, index)
        vm = TimelineViewModel(h.ctx)
        vm.select_clip(clip.id)
        before = vm.document
        choice = select_phrase(index, (1.0, 3.0), PhraseFilter.DRUMS).without(frozenset({kick}))
        prompt = music_reading._request(choice.notes, "建议动作").messages[-1]["content"]
        assert json.loads(prompt.splitlines()[1]) == [[2.0, 0.25, 38, 0, 9, -1]]
        plan = plan_phrase(
            before, vm.selected_clip_ids, vm.is_track_locked, choice.index, choice.interval, 0.25, choice.accepts
        )
        assert plan.starts == (2.25,)
        assert vm.document is before
        assert not h.ctx.session.is_dirty
        assert vm.place_phrase(plan) == 1
        assert vm.tracks[0].clips[0].start_time == 2.25
        assert h.ctx.commands.undo() is not None
        assert vm.tracks == (track,)
        assert guide.index is index
        assert h.audio.loaded_path == ""
        assert not h.sent_dmx_frames()
