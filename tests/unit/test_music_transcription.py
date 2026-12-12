"""Verify the isolated note worker without installing model dependencies in the app."""

from __future__ import annotations

import sys
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from wubaiji.domain.transcription import TranscribedNote
from wubaiji.infrastructure import _music_worker as worker
from wubaiji.infrastructure import music_transcription as reader

pytestmark = pytest.mark.unit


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
