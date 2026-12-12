"""Session-only score ownership and half-open note queries."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import msgspec
import pytest
from tests.harness import ScenarioHarness

from wubaiji.application.commands import SetMarkersCommand
from wubaiji.application.music_guide import MusicGuide, NoteIndex
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.timeline import TimelineMarker, TimelineProgram
from wubaiji.domain.transcription import NoteTranscript, TranscribedNote
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.ui.panels.audio.viewmodel import AudioSourceViewModel
from wubaiji.ui.panels.programme.viewmodel import ProgrammeViewModel

pytestmark = pytest.mark.unit


def _note(start: float, end: float, pitch: int, confidence: float | None = None) -> TranscribedNote:
    return TranscribedNote(start, end, pitch, 0, 0, -1, confidence)


def _load(guide: MusicGuide) -> NoteIndex:
    job = guide.begin()
    assert job is not None
    index = NoteIndex(NoteTranscript((_note(1.0, 1.5, 60),), "MIDI"))
    assert guide.finish(job, index)
    assert not guide.busy
    assert guide.index is index
    return index


def test_note_index_preserves_sustained_notes_and_collapses_chords_only_for_accents() -> None:
    held = _note(0.0, 9.0, 42)
    high = _note(1.0, 1.5, 80)
    low = _note(1.0, 2.0, 60, 0.50)
    faint = _note(2.5, 3.0, 62, 0.49)
    run = _note(1.15, 1.9, 54)
    tail = _note(4.0, 4.5, 72)
    index = NoteIndex(NoteTranscript((high, run, tail, low, held, faint), "MIDI"))
    assert index.source == "MIDI"
    assert (index.low, index.high, index.duration_s) == (42, 80, 9.0)
    assert index.between(1.0, 1.15) == (held, low, high)
    assert index.between(1.5, 2.5) == (held, low, run)
    assert index.between(2.5, 4.0) == (held, faint)
    assert index.between(8.0, 8.0) == ()
    assert index.between(9.0, 10.0) == ()
    assert index.accents(1.0, 5.0) == (1.0, 4.0)
    assert index.accents(1.0, 4.0) == (1.0,)
    assert index.accents(0.0, 6.0, limit=2) == (0.0, 1.0)


def test_music_guide_does_not_edit_show_and_survives_marker_updates() -> None:
    with ScenarioHarness(load_builtins=False) as h:
        before = h.ctx.session.document
        guide = h.ctx.music_guide
        index = _load(guide)
        assert h.ctx.session.document is before
        assert not h.ctx.session.is_dirty
        assert not h.sent_dmx_frames()
        h.ctx.commands.execute(SetMarkersCommand((TimelineMarker(1.0, "水幕"),)))
        assert guide.index is index
        assert h.ctx.commands.undo() is not None
        assert guide.index is index
        h.ctx.session.new_project(document=before)
        assert guide.index is None


def test_reopening_same_project_rejects_an_in_flight_result() -> None:
    with ScenarioHarness(load_builtins=False) as h:
        session = h.ctx.session
        codec = DmxtCodec()
        h.ctx.codecs.register(codec)
        data = codec.encode(session.document).payload
        guide = h.ctx.music_guide
        stale = _load(guide)
        job = guide.begin()
        assert job is not None
        session.open_bytes(data)
        assert job.is_set()
        assert guide.index is None
        assert not guide.finish(job, stale)
        assert guide.index is None


def test_replacing_audio_or_programme_invalidates_music_guide() -> None:
    doc = ProjectDocument(
        metadata=ProjectMetadata(current_program_id="a", audio_path="song.wav"),
        programs=(TimelineProgram("a", audio_path="song.wav"), TimelineProgram("b", audio_path="song.wav")),
    )
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        guide = h.ctx.music_guide
        _load(guide)
        assert ProgrammeViewModel(h.ctx).activate_program("b")
        assert guide.index is None
        _load(guide)
        session = h.ctx.session
        metadata = msgspec.structs.replace(session.document.metadata, audio_path="replacement.wav")
        session.replace_document(msgspec.structs.replace(session.document, metadata=metadata))
        assert guide.index is None
        _load(guide)
        AudioSourceViewModel(h.audio, session, h.events).load_audio_file("different.wav")
        assert guide.index is None


def test_concurrent_jobs_share_one_slot_and_cancelled_results_stay_discarded() -> None:
    with ScenarioHarness(load_builtins=False) as h:
        guide = h.ctx.music_guide
        stale = _load(guide)
        gate = Barrier(4, timeout=5.0)

        def begin() -> Event | None:
            gate.wait()
            return guide.begin()

        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(begin) for _ in range(4)]
            (job,) = [ticket for future in futures if (ticket := future.result()) is not None]
        guide.clear()
        assert job.is_set()
        assert guide.busy
        assert guide.begin() is None
        assert not guide.finish(job, stale)
        assert not guide.busy
        fresh = _load(guide)
        assert not guide.finish(job, stale)
        assert guide.index is fresh


def test_source_and_queued_report_do_not_survive_project_or_programme_changes() -> None:
    with ScenarioHarness(load_builtins=False) as h:
        guide = h.ctx.music_guide
        audio = AudioSourceViewModel(h.audio, h.ctx.session, h.events)
        audio.load_audio_file("previous-show.wav")
        assert guide.source_path == "previous-show.wav"
        ticket = guide.begin()
        assert ticket is not None
        assert guide.finish(ticket)
        assert not ticket.is_set()
        current = ProjectDocument(metadata=ProjectMetadata(audio_path="current-show.wav"))
        h.ctx.session.new_project(document=current)
        assert ticket.is_set()
        assert guide.source_path == "current-show.wav"
        audio.load_audio_file("manual.wav")
        assert guide.source_path == "manual.wav"
        meta = msgspec.structs.replace(current.metadata, current_program_id="b", audio_path="show-b.wav")
        h.ctx.session.replace_document(msgspec.structs.replace(current, metadata=meta), label="switch")
        assert guide.source_path == "show-b.wav"
        h.ctx.session.new_project()
        assert guide.source_path == ""
        assert h.audio.loaded_path == "manual.wav"
