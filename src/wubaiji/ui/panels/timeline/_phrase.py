"""Place an authored, possibly staggered DMX motif at musical attacks in the active programme."""

from __future__ import annotations

import math
import uuid
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass

import msgspec

from wubaiji.application.commands import get_document_tracks, with_document_tracks
from wubaiji.application.music_guide import NoteIndex
from wubaiji.domain.enums import HoldMode, TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import PROJECT_END_US, Clip, Track
from wubaiji.domain.transcription import TranscribedNote

_EPS = 1e-8
_MAX_COPIES = 16


@dataclass(frozen=True, slots=True)
class PhrasePlan:
    document: ProjectDocument
    selected: tuple[str, ...]
    index: NoteIndex
    interval: tuple[float, float]
    offset: float
    starts: tuple[float, ...]
    additions: dict[str, tuple[Clip, ...]]
    skipped: int
    capped: bool

    def updated_document(self) -> ProjectDocument:
        tracks = []
        for tr in get_document_tracks(self.document):
            more = self.additions.get(tr.id)
            if more:
                clips = sorted((*tr.clips, *more), key=lambda c: (c.start_time, c.id))
                tracks.append(msgspec.structs.replace(tr, clips=tuple(clips)))
            else:
                tracks.append(tr)
        return with_document_tracks(self.document, tracks)


def _sources(
    tracks: tuple[Track, ...], selected: tuple[str, ...], locked: Callable[[str], bool]
) -> dict[str, list[Clip]]:
    wanted = set(selected)
    if not 1 <= len(wanted) <= 32:
        raise ValueError("先在轨道上选中 1 至 32 个录制片段，可跨轨组合。")
    found: dict[str, list[Clip]] = {}
    for tr in tracks:
        for clip in tr.clips:
            if clip.id not in wanted:
                continue
            if locked(tr.id):
                raise ValueError(f"「{tr.name}」已锁定。请解锁或取消选择该轨的片段。")
            if (
                tr.kind != TrackKind.DMX
                or tr.is_audio_mod
                or tr.is_folder
                or clip.visual_media
                or clip.audio_mod
                or not clip.frames
                or not 0 <= clip.start_time < clip.end_time < math.inf
            ):
                raise ValueError("请选择有录制帧和有效时长的 DMX 片段。")
            if clip.timing.hold_mode != HoldMode.NONE or clip.timing.hold_last_frame:
                raise ValueError("所选片段含末帧保持，可能延续到下一次起音。请先关闭保持。")
            found.setdefault(tr.id, []).append(clip)
    if {c.id for row in found.values() for c in row} != wanted or sum(map(len, found.values())) != len(wanted):
        raise ValueError("片段选择已变化，请重新选择。")
    return found


def _occupied(track: Track) -> tuple[list[float], list[float]]:
    # Prefix maxima also catch a long clip wrapping a shorter, disjoint neighbour.
    starts, ends = [], []
    latest = 0.0
    for clip in sorted(track.clips, key=lambda c: c.start_time):
        if not math.isfinite(clip.end_time) or not math.isfinite(clip.start_time):
            raise ValueError("轨道中有无效片段时间，无法检查重叠。")
        starts.append(clip.start_time)
        latest = max(latest, clip.end_time)
        ends.append(latest)
    return starts, ends


def _collides(window: tuple[list[float], list[float]], clip: Clip, delta: float) -> bool:
    starts, ends = window
    pos = bisect_left(starts, clip.end_time + delta - _EPS)
    return pos > 0 and ends[pos - 1] > clip.start_time + delta + _EPS


def plan_phrase(
    document: ProjectDocument,
    selected: tuple[str, ...],
    locked: Callable[[str], bool],
    index: NoteIndex,
    interval: tuple[float, float],
    offset: float,
    accept: Callable[[TranscribedNote], bool] | None = None,
) -> PhrasePlan:
    tracks = get_document_tracks(document)
    source = _sources(tracks, selected, locked)
    origin = min(c.start_time for clips in source.values() for c in clips)
    span = max(c.end_time for clips in source.values() for c in clips) - origin
    windows = {tr.id: _occupied(tr) for tr in tracks if tr.id in source}
    end = min(interval[1] + offset, PROJECT_END_US / 1e6)
    if not math.isfinite(offset) or not all(map(math.isfinite, interval)):
        raise ValueError("选区时间无效，请重新框选。")
    starts: list[float] = []
    skipped = 0
    # Bound work even with malformed or exceptionally dense transcriptions.
    attacks = index.accents(*interval, gap=0.05, limit=2049, accept=accept)
    capped = len(attacks) > 2048
    for attack in attacks[:2048]:
        t = attack + offset
        if t + span > end + _EPS:
            skipped += 1
            continue
        if (
            t < 0
            or (starts and t < starts[-1] + span - _EPS)
            or any(_collides(windows[tid], cl, t - origin) for tid, clips in source.items() for cl in clips)
        ):
            skipped += 1
            continue
        if len(starts) == _MAX_COPIES:
            capped = True
            break
        starts.append(t)
    additions = {
        tid: tuple(
            msgspec.structs.replace(
                cl,
                id=f"clip_{uuid.uuid4().hex}",
                track_id=tid,
                timing=msgspec.structs.replace(cl.timing, start_time=t + (cl.start_time - origin)),
            )
            for t in starts
            for cl in clips
        )
        for tid, clips in source.items()
    }
    return PhrasePlan(document, selected, index, interval, offset, tuple(starts), additions, skipped, capped)
