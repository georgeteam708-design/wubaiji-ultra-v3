"""Standalone worker for the user's isolated MuScriptor interpreter.

Only the parent opens the source path. This script reads a seekable stdin and
writes bounded note data in its private working directory. No project imports.
"""

from __future__ import annotations

import importlib
import json
import math
import os
import sys
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, BinaryIO

_Row = tuple[float, float, int, int, int, int]
_MAX_NOTES = 100_000


def _external(module: str) -> Any:
    """These packages belong only to the externally configured virtual environment."""
    return importlib.import_module(module)


def _midi_notes(messages: Any) -> list[_Row]:
    """Mido's merged iterator yields delta seconds, incorporating every tempo change."""
    active: dict[tuple[int, int], deque[tuple[float, int, int]]] = defaultdict(deque)
    programs = [-1] * 16
    notes: list[_Row] = []
    time_s = 0.0
    starts = 0
    for msg in messages:
        time_s += msg.time
        if msg.type == "program_change":
            programs[msg.channel] = msg.program
        elif msg.type in ("note_on", "note_off"):
            queue = active[msg.channel, msg.note]
            if msg.type == "note_on" and msg.velocity:
                starts += 1
                if starts > _MAX_NOTES:
                    raise OverflowError
                queue.append((time_s, msg.velocity, programs[msg.channel]))
            elif queue:
                start, velocity, program = queue.popleft()
                if time_s > start:
                    notes.append((start, time_s, msg.note, velocity, msg.channel, program))
    return notes


def _read_midi(source: BinaryIO) -> list[_Row]:
    midi = _external("mido").MidiFile(file=source)
    if midi.type == 2 or midi.ticks_per_beat <= 0:
        raise ValueError("Expected a single PPQN timeline")
    return _midi_notes(midi)


def _programs() -> dict[str, int]:
    """MuScriptor provides one representative program per MT3 instrument group."""
    mt3 = _external("muscriptor.tokenizer.mt3")
    groups = mt3.get_group_program_map("MT3_FULL_PLUS", misc_programs="SINGLETON_GROUPS", is_mt3=True)
    return {
        name: group[0]
        for name, gid in mt3.MT3_FULL_PLUS_GROUP_NAMES.items()
        if (group := groups.get(gid)) and 0 <= group[0] <= 127
    }


def _audio_notes(events: Any, note_end: type, programs: dict[str, int], duration: float) -> list[_Row]:
    """Use the source time axis, before the MIDI exporter shifts the pickup measure."""
    notes: list[_Row] = []
    for event in events:
        if not isinstance(event, note_end):
            continue
        onset = event.start_event
        if not math.isfinite(onset.start_time) or not math.isfinite(event.end_time):
            continue
        start = max(0.0, float(onset.start_time))
        end = min(duration, float(event.end_time))
        if start >= end:
            continue
        if len(notes) >= _MAX_NOTES:
            raise OverflowError
        # Audio events have neither MIDI velocity nor channel. Reserve channel 9 for drums.
        drum = onset.instrument == "drums"
        program = -1 if drum else programs.get(onset.instrument, -1)
        notes.append((start, end, int(onset.pitch), 0, 9 if drum else 0, program))
    return notes


def _transcribe(source: BinaryIO, weights: Path) -> list[_Row]:
    with _external("soundfile").SoundFile(source) as audio:
        duration = audio.frames / audio.samplerate
        if not 0.0 < duration <= 900 or audio.frames * audio.channels > 96_000_000:
            raise OverflowError
        samples = audio.read(dtype="float32", always_2d=True).mean(axis=1)
        rate = audio.samplerate
    torch = _external("torch")
    if not torch.xpu.is_available():
        raise SystemExit(4)
    muscriptor = _external("muscriptor")
    model = muscriptor.TranscriptionModel.load_model(weights_path=weights, device="xpu")
    with torch.inference_mode():
        events = model.transcribe((torch.from_numpy(samples), rate), batch_size=1)
        return _audio_notes(events, muscriptor.NoteEndEvent, _programs(), duration)


def main() -> int:
    if os.name == "nt":
        # A frozen Windows parent can pass its private DLL search directory to children.
        import ctypes

        ctypes.windll.kernel32.SetDllDirectoryW(None)
    try:
        if sys.argv[1] == "midi":
            notes = _read_midi(sys.stdin.buffer)
        else:
            notes = _transcribe(sys.stdin.buffer, Path(sys.argv[2]))
        notes.sort()
        with Path("notes.json").open("w", encoding="utf-8") as output:
            json.dump(notes, output, allow_nan=False, separators=(",", ":"))
    except ImportError:
        return 3
    except OverflowError:
        return 5
    except (ValueError, EOFError, OSError, ZeroDivisionError):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
