"""Timeline-local time indexes. Keep exact snap targets separate from display density."""

from __future__ import annotations

import math
from bisect import bisect_left, bisect_right
from collections.abc import Iterable
from dataclasses import dataclass

from wubaiji.domain.audio import BeatGrid, MusicStructureEvent
from wubaiji.domain.timeline import TimelineMarker, Track

from ._vm_types import TimelineViewport


def nearest(times: tuple[float, ...], t: float) -> float | None:
    """Return the closest timestamp, choosing the earlier one on a tie."""
    if not times:
        return None
    i = bisect_left(times, t)
    if i == len(times) or (i and t - times[i - 1] <= times[i] - t):
        return times[i - 1]
    return times[i]


class MarkerIndex:
    """Keep original document indices for editing even when an import is out of order."""

    def __init__(self, markers: tuple[TimelineMarker, ...]) -> None:
        self.markers = markers
        self.indices = tuple(sorted(range(len(markers)), key=lambda i: markers[i].t))
        self.times = tuple(markers[i].t for i in self.indices)

    def between(self, start: float, end: float) -> tuple[int, ...]:
        return self.indices[bisect_left(self.times, start) : bisect_right(self.times, end)]

    def hit(self, t: float, radius: float) -> int | None:
        closest = nearest(self.times, t)
        if closest is None or abs(t - closest) > radius:
            return None
        # At a shared timestamp only the last flag carries the visible label.
        return self.indices[bisect_right(self.times, closest) - 1]


class ClipEdges:
    """Retain the document order for equidistant edges and skip clips being dragged."""

    def __init__(self, tracks: tuple[Track, ...]) -> None:
        self.tracks = tracks
        clips = (clip for track in tracks for clip in track.clips)
        self.edges = sorted(
            (max(0.0, t), order, clip.id) for order, clip in enumerate(clips) for t in (clip.start_time, clip.end_time)
        )
        self.end = self.edges[-1][0] if self.edges else 0.0

    def closest(self, t: float, radius: float, exclude: frozenset[str]) -> float | None:
        start = bisect_left(self.edges, (t - radius, -1, ""))
        best: tuple[float, int, float] | None = None
        for i in range(start, len(self.edges)):
            edge, order, clip_id = self.edges[i]
            if edge > t + radius:
                break
            if clip_id not in exclude:
                candidate = (abs(edge - t), order, edge)
                if best is None or candidate < best:
                    best = candidate
        return best[2] if best else None


@dataclass(frozen=True, slots=True)
class GridLines:
    """Logical x coordinates shared by the ruler and the lane canvas."""

    beats: tuple[float, ...]
    bars: tuple[float, ...]
    sections: tuple[float, ...]


def _time_index(values: Iterable[float]) -> tuple[float, ...]:
    return tuple(sorted(t for t in values if math.isfinite(t) and t >= 0.0))


def _project(
    times: tuple[float, ...], view: TimelineViewport, gap_px: float, *, bars: tuple[float, ...] = ()
) -> tuple[float, ...]:
    """Use world-space buckets so a one-pixel pan never changes the grid phase."""
    start, end = view.visible_time_range()
    i = bisect_left(times, start)
    stop = bisect_right(times, end)
    gap_s = gap_px / view.px_per_sec
    result: list[float] = []
    while i < stop:
        t = times[i]
        bucket = math.floor(t / gap_s)
        if i == 0 or math.floor(times[i - 1] / gap_s) != bucket:
            bar = nearest(bars, t)
            if bar is None or abs(t - bar) >= gap_s:
                result.append(view.time_to_px(t))
        i += 1
        limit = (bucket + 1) * gap_s
        if i < stop and times[i] < limit:
            i = bisect_left(times, limit, i, stop)
    return tuple(result)


def _regular_grid(view: TimelineViewport, bpm: float) -> tuple[tuple[float, ...], tuple[float, ...]]:
    step = 60.0 / bpm
    spacing = step * view.px_per_sec
    start, end = view.visible_time_range()
    # Always anchor the fallback 4/4 grid to time zero, including at overview zoom.
    stride = 1 if spacing >= 8.0 else 4 * math.ceil(8.0 / (4 * spacing))
    first = max(0, math.ceil(start / (step * stride))) * stride
    beats: list[float] = []
    bars: list[float] = []
    for k in range(first, math.floor(end / step) + 1, stride):
        (beats if k % 4 else bars).append(view.time_to_px(k * step))
    return tuple(beats), tuple(bars)


class AudioGrid:
    """One per timeline. Invalidate on source changes, never on playhead motion."""

    def __init__(self) -> None:
        self._beat_step = 0.0
        self.beats: tuple[float, ...] = ()
        self.bars: tuple[float, ...] = ()
        self.sections: tuple[float, ...] = ()
        self._key: tuple[float, ...] = ()
        self._lines = GridLines((), (), ())

    def set_beats(self, grid: BeatGrid | None) -> None:
        self.beats = _time_index(grid.beat_times) if grid else ()
        self.bars = _time_index(grid.downbeat_times) if grid else ()
        self._beat_step = 60.0 / grid.bpm if grid and grid.bpm > 0 else 0.0
        self._key = ()

    def set_sections(self, boundaries: tuple[float, ...], events: tuple[MusicStructureEvent, ...]) -> None:
        times = set(boundaries)
        times.update(
            evt.t for evt in events if evt.event_type in ("section", "section_change", "boundary") or evt.prev_section
        )
        self.sections = _time_index(times)
        self._key = ()

    def project(self, view: TimelineViewport, bpm: float) -> GridLines:
        key = (view.px_per_sec, view.scroll_x_px, view.viewport_width_px, bpm)
        if key != self._key:
            if self.beats or self.bars:
                bars = _project(self.bars, view, 8.0)
                # Suppress the entire subdivision before pixel bucketing would
                # give a steady rhythm a misleading syncopated appearance.
                if self.bars and 0.0 < self._beat_step * view.px_per_sec < 8.0:
                    beats = ()
                else:
                    beats = _project(self.beats, view, 8.0, bars=self.bars)
            else:
                beats, bars = _regular_grid(view, bpm)
            self._lines = GridLines(beats, bars, _project(self.sections, view, 3.0))
            self._key = key
        return self._lines
