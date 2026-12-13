"""Verify the isolated note worker without installing model dependencies in the app."""

from __future__ import annotations

import sys
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest
from tests.harness import ScenarioHarness

from wubaiji.application.music_guide import NoteIndex
from wubaiji.application.music_phrase_selection import PhraseFilter, select_phrase
from wubaiji.domain.transcription import NoteTranscript, TranscribedNote
from wubaiji.infrastructure import _music_worker as worker
from wubaiji.infrastructure import music_transcription as reader

pytestmark = pytest.mark.unit


def _key(dt: float, velocity: int, channel: int = 0, pitch: int = 60) -> SimpleNamespace:
    return SimpleNamespace(type="note_on", time=dt, channel=channel, note=pitch, velocity=velocity)


def _cc(dt: float, value: int, channel: int = 0, control: int = 64) -> SimpleNamespace:
    return SimpleNamespace(type="control_change", time=dt, channel=channel, control=control, value=value)


def test_midi_pedal_extends_only_released_keys_on_its_channel_and_skips_drums() -> None:
    messages = [
        _key(0, 90),
        _key(0, 70, channel=1),
        _key(0, 50, channel=9),
        _cc(0.125, 64),
        _cc(0, 127, channel=9),
        _key(0.125, 0),
        _key(0, 0, channel=1),
        _key(0, 0, channel=9),
        _cc(0.25, 100),
        _key(0, 80, pitch=62),
        _cc(0.5, 63),
        _key(0.5, 0, pitch=62),
    ]
    assert sorted(worker._midi_notes(messages)) == [
        (0, 0.25, 60, 50, 9, -1),
        (0, 0.25, 60, 70, 1, -1),
        (0, 1, 60, 90, 0, -1),
        (0.5, 1.5, 62, 80, 0, -1),
    ]


def test_midi_pedal_retrigger_and_track_end_keep_original_attacks() -> None:
    messages = [
        _cc(0, 127),
        _key(0, 80),
        SimpleNamespace(type="note_off", time=0.25, channel=0, note=60),
        SimpleNamespace(type="program_change", time=0, channel=0, program=0),
        _key(0.25, 65),
        _key(0.25, 0),
        _key(0, 70, pitch=72),  # No matching release, even at end of file.
        SimpleNamespace(type="end_of_track", time=0.75),
    ]
    assert worker._midi_notes(messages) == [(0, 0.5, 60, 80, 0, -1), (0.5, 1.5, 60, 65, 0, 0)]


@pytest.mark.parametrize(
    ("control", "released_end", "held_end"),
    [(120, 0.5, 0.5), (121, 0.5, 0.75), (123, 1, 1)],
)
def test_midi_channel_modes_respect_pedal_and_held_keys(control: int, released_end: float, held_end: float) -> None:
    messages = [
        _cc(0, 127),
        _key(0, 90),
        _key(0, 90, pitch=62),
        _key(0.25, 0),
        _cc(0.25, 0, control=control),
        _key(0.25, 0, pitch=62),
        _cc(0.25, 0),
    ]
    assert sorted(worker._midi_notes(messages)) == [(0, released_end, 60, 90, 0, -1), (0, held_end, 62, 90, 0, -1)]


def test_midi_overlapping_keys_sustain_only_the_last_release_without_extra_accents() -> None:
    messages = [_cc(0, 64), _key(0, 90), _key(0.125, 75), _key(0.125, 0), _key(0.125, 0), _cc(0.625, 0)]
    notes = tuple(TranscribedNote(*row) for row in worker._midi_notes(messages))
    assert notes == (TranscribedNote(0, 0.25, 60, 90, 0, -1), TranscribedNote(0.125, 1, 60, 75, 0, -1))
    with ScenarioHarness(load_builtins=False) as h:
        before = h.ctx.session.document
        guide = h.ctx.music_guide
        job = guide.begin()
        assert job is not None
        assert guide.finish(job, NoteIndex(NoteTranscript(notes, "MIDI")))
        index = guide.index
        assert index is not None
        assert index.between(0.75, 1) == (notes[1],)
        assert not index.between(1, 2)
        assert index.accents(0, 2, gap=0.1) == (0, 0.125)
        assert select_phrase(index, (0, 0.25), PhraseFilter.SUSTAIN).notes == (notes[1],)
        assert h.ctx.session.document is before
        assert not h.ctx.session.is_dirty
        assert not h.sent_dmx_frames()


def test_midi_pairs_overlaps_per_channel_and_remembers_program_at_onset() -> None:
    def event(kind: str, dt: float, channel: int = 0, velocity: int = 0) -> SimpleNamespace:
        return SimpleNamespace(type=kind, time=dt, channel=channel, note=60, velocity=velocity, program=0)

    messages = [
        event("note_on", 0, velocity=77),
        event("program_change", 0.25),
        event("note_on", 0.25, velocity=64),
        event("note_on", 0.25, channel=1, velocity=40),
        event("note_off", 0.25),
        event("note_on", 0.25, channel=1),
        event("set_tempo", 0.25),
        event("note_on", 0.5),
    ]
    assert worker._midi_notes(messages) == [
        (0, 1, 60, 77, 0, -1),
        (0.75, 1.25, 60, 40, 1, -1),
        (0.5, 2, 60, 64, 0, 0),
    ]


def test_stream_uses_raw_seconds_and_does_not_invent_velocity_or_confidence() -> None:
    class End:
        def __init__(self, start: float, end: float, instrument: str) -> None:
            self.start_event = SimpleNamespace(start_time=start, pitch=60, instrument=instrument)
            self.end_time = end

    events = [object(), End(0.125, 0.5, "piano"), End(0.5, 1, "drums"), End(1, 3, "other"), End(3, 4, "piano")]
    rows = worker._audio_notes(events, End, {"piano": 0}, 2.0)
    assert rows == [(0.125, 0.5, 60, 0, 0, 0), (0.5, 1, 60, 0, 9, -1), (1, 2, 60, 0, 0, -1)]
    assert all(TranscribedNote(*row).confidence is None for row in rows)


def test_requires_explicit_interpreter_and_local_weights(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WUBAIJI_MUSCRIPTOR_HOME", raising=False)
    midi = tmp_path / "score.midi"
    midi.write_bytes(b"MThd")
    with pytest.raises(ValueError, match="MuScriptor"):
        reader.transcribe_file(midi)
    monkeypatch.setenv("WUBAIJI_MUSCRIPTOR_HOME", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="解释器"):
        reader.transcribe_file(midi)
    interpreter = tmp_path / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    interpreter.parent.mkdir(parents=True)
    interpreter.touch()
    assert reader._command(None, midi=True) == [
        str(interpreter),
        "-I",
        "-B",
        "-X",
        "utf8",
        str(Path(worker.__file__)),
        "midi",
    ]
    with pytest.raises(FileNotFoundError, match="权重"):
        reader._command(tmp_path, midi=False)


def test_worker_receives_only_input_handle_and_isolated_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "original music.MID"
    path.write_bytes(b"MThd")
    monkeypatch.setenv("HF_TOKEN", "must-not-propagate")
    script = """
import os, sys
from pathlib import Path
assert sys.stdin.buffer.read() == b'MThd'
assert os.environ['HF_HUB_OFFLINE'] == '1'
assert 'HF_TOKEN' not in os.environ
assert len(sys.argv) == 1
assert Path.home() == Path.cwd()
Path('notes.json').write_text('[[0.125,0.75,60,95,0,-1]]')
"""
    monkeypatch.setattr(reader, "_command", lambda root, *, midi: [sys.executable, "-I", "-B", "-c", script])
    transcript = reader.transcribe_file(path, tmp_path)
    assert transcript.source == "MIDI"
    assert transcript.notes == (TranscribedNote(0.125, 0.75, 60, 95, 0, -1),)
    assert list(tmp_path.iterdir()) == [path]


def test_cancelled_before_launch_or_during_wait_and_timeout(tmp_path: Path) -> None:
    cancel = Event()
    cancel.set()
    with pytest.raises(InterruptedError):
        reader.transcribe_file(tmp_path / "missing.wav", cancel=cancel)
    source = tmp_path / "input.mid"
    source.write_bytes(b"MThd")
    blocking = [sys.executable, "-I", "-B", "-c", "import time; time.sleep(15)"]
    with source.open("rb") as stream:
        with pytest.raises(InterruptedError):
            reader._run(blocking, stream, tmp_path, 30, cancel)
        with pytest.raises(TimeoutError):
            reader._run(blocking, stream, tmp_path, 0.05, None)
