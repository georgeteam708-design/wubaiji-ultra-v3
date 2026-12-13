"""Read-only, source-time note selections shared by the roll, local reading and placement."""

from __future__ import annotations

import math
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from enum import StrEnum
from operator import gt, lt

from wubaiji.domain.transcription import TranscribedNote

from .music_guide import MIN_ONSET_CONFIDENCE, NoteIndex, is_reliable_onset

_GROUP_MS = 50
_SUSTAIN_MS = 500
_EPSILON_S = 1e-9  # Absorb rounding at boundaries such as 0.15 - 0.10.


class PhraseFilter(StrEnum):
    ALL = "全部音符"
    TOP = "同起音最高音"
    BASS = "同起音最低音"
    DRUMS = "打击声部"
    SUSTAIN = "长音"

    @property
    def explanation(self) -> str:
        threshold = f"跳过置信度低于 {MIN_ONSET_CONFIDENCE} 的音符。"
        if self is PhraseFilter.ALL:
            return f"保留与选区相交的所有音符，含左侧延音。编排只用区内起音，{threshold}"
        scope = f"只取区内起音，{threshold}"
        if self is PhraseFilter.DRUMS:
            return f"{scope}只选打击声部（MIDI 第 10 通道）。"
        if self is PhraseFilter.SUSTAIN:
            return f"{scope}排除打击声部，原时长至少 {_SUSTAIN_MS} 毫秒。"
        extreme = "最高音" if self is PhraseFilter.TOP else "最低音"
        return f"{scope}排除打击声部，与组首起音相差不足 {_GROUP_MS} 毫秒的音符取一个{extreme}，同音高取最早。"


@dataclass(frozen=True, slots=True)
class PhraseSelection:
    """A snapshot bound to the original transcript. Keep this value to restore a review."""

    index: NoteIndex
    interval: tuple[float, float]
    mode: PhraseFilter
    notes: tuple[TranscribedNote, ...]
    total: int
    _members: frozenset[TranscribedNote] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_members", frozenset(self.notes))

    @property
    def summary(self) -> str:
        return f"{self.mode.value} · 选用 {len(self.notes)}/{self.total} 个音符"

    def matches(self, index: NoteIndex | None, interval: tuple[float, float]) -> bool:
        return self.index is index and self.interval == interval

    def accepts(self, note: TranscribedNote) -> bool:
        """Constant-time predicate for NoteIndex.accents and roll highlighting."""
        return note in self._members

    def without(self, excluded: frozenset[TranscribedNote]) -> PhraseSelection:
        """Mute reviewed notes without promoting runners-up or changing the original count."""
        if self._members.isdisjoint(excluded):
            return self
        return replace(self, notes=tuple(note for note in self.notes if note not in excluded))


def _voice(notes: Iterable[TranscribedNote], *, highest: bool) -> Iterator[TranscribedNote]:
    """Group from the first eligible attack, never from a later replacement in that group."""
    chosen: TranscribedNote | None = None
    anchor = 0.0
    prefer = gt if highest else lt
    for note in notes:
        if chosen is None or note.start_s - anchor >= _GROUP_MS / 1000 - _EPSILON_S:
            if chosen is not None:
                yield chosen
            anchor = note.start_s
            chosen = note
        elif prefer(note.pitch, chosen.pitch):
            chosen = note
    if chosen is not None:
        yield chosen


def select_phrase(
    index: NoteIndex, interval: tuple[float, float], mode: PhraseFilter = PhraseFilter.ALL
) -> PhraseSelection:
    """Review only the intersecting notes. Velocity zero is unknown for MuScriptor."""
    if not all(map(math.isfinite, interval)):
        raise ValueError("选区时间无效，请重新框选。")
    mode = PhraseFilter(mode)
    visible = index.between(*interval)
    if mode is PhraseFilter.ALL:
        return PhraseSelection(index, interval, mode, visible, len(visible))
    drums = mode is PhraseFilter.DRUMS
    attacks = (
        note
        for note in visible
        if note.start_s >= interval[0] and (note.channel == 9) == drums and is_reliable_onset(note)
    )
    if mode is PhraseFilter.SUSTAIN:
        notes = tuple(n for n in attacks if n.end_s - n.start_s >= _SUSTAIN_MS / 1000 - _EPSILON_S)
    elif drums:
        notes = tuple(attacks)
    else:
        notes = tuple(_voice(attacks, highest=mode is PhraseFilter.TOP))
    return PhraseSelection(index, interval, mode, notes, len(visible))
