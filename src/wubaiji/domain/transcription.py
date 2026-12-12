"""Read-only musical observations, separate from authored tracks and playback audio."""

from __future__ import annotations

import math

import msgspec


def pitch_name(value: int) -> str:
    names = ("C", "C♯", "D", "D♯", "E", "F", "F♯", "G", "G♯", "A", "A♯", "B")
    return f"{names[value % 12]}{value // 12 - 1}"


class TranscribedNote(msgspec.Struct, frozen=True):
    """Seconds relative to the source. Program -1 and confidence None mean unknown."""

    start_s: float
    end_s: float
    pitch: int
    velocity: int
    channel: int
    program: int
    confidence: float | None = None

    def __post_init__(self) -> None:
        if not (0 <= self.start_s < self.end_s and math.isfinite(self.end_s)):
            raise ValueError("Invalid note interval")
        if not (0 <= self.pitch <= 127 and 0 <= self.velocity <= 127):
            raise ValueError("Invalid MIDI pitch or velocity")
        if not (0 <= self.channel <= 15 and -1 <= self.program <= 127):
            raise ValueError("Invalid MIDI channel or program")
        if self.confidence is not None and not 0 <= self.confidence <= 1:
            raise ValueError("Invalid transcription confidence")


class NoteTranscript(msgspec.Struct, frozen=True):
    notes: tuple[TranscribedNote, ...]
    source: str
