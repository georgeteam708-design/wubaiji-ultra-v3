"""Bounded, Qt-free source previews for the timeline. No effect execution or mixer calls."""

from __future__ import annotations

from bisect import bisect_left
from collections import OrderedDict
from dataclasses import dataclass
from itertools import islice
from math import ceil, isfinite
from operator import attrgetter

import msgspec
import numpy as np

from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxFrame
from wubaiji.domain.effects import CurveMapping
from wubaiji.domain.enums import ClipRunMode
from wubaiji.domain.timeline import Clip

from .score_semantics import _series_from_trajectories, macro_display_name

type _Line = tuple[tuple[float, float], ...]
_FRAME_LIMIT = 96
_GRID = tuple(i / 64 for i in range(65))


@dataclass(frozen=True, slots=True)
class ClipPreview:
    curves: tuple[_Line, ...] = ()
    label: str = ""
    kind: str = "empty"
    secondary: str = ""
    parameters: tuple[tuple[str, float], ...] = ()


def _bounded[T](items: tuple[T, ...], limit: int) -> tuple[T, ...]:
    """Evenly sample by index, always retaining both endpoints."""
    if len(items) <= limit:
        return items
    return tuple(items[i * (len(items) - 1) // (limit - 1)] for i in range(limit))


def _curve_line(curve: CurveMapping, scale: float, phases: _Line = ()) -> _Line:
    points = curve.points
    if not points:
        return ()
    # Include actual knots so a narrow peak between grid samples remains visible.
    if not phases:
        knots = {p.x / scale for p in _bounded(points, 32) if 0 < p.x < scale}
        phases = tuple((x, x) for x in sorted(knots.union(_GRID)))
    out: list[tuple[float, float]] = []
    for x, phase in phases:
        segment = curve
        if len(points) > 32:
            # CurveMapping.evaluate scans from the beginning. Restrict it to
            # the surrounding knots while keeping the domain Bezier evaluator.
            hi = min(len(points) - 1, max(1, bisect_left(points, phase * scale, key=attrgetter("x"))))
            segment = CurveMapping(points=points[hi - 1 : hi + 1])
        y = segment.evaluate(phase * scale) / scale
        if not isfinite(y):
            return ()
        out.append((x, max(0.0, min(1.0, y))))
    return tuple(out)


def macro_line(
    clip: Clip, curve: CurveMapping, duration: float, *, markers: list[tuple[float, float]] | None = None
) -> _Line:
    """Project the editable V3 source envelope onto the current clip or drag extent."""
    effect, timing = clip.effect, clip.timing
    if effect.effect_program_v3 is None or duration <= 0:
        line = _curve_line(curve, 1.0)
        if markers is not None:
            knots = {p.x for p in _bounded(curve.points, 32)}
            markers.extend((x, y) for x, y in line if x in knots)
        return line
    # Native evaluator.rs apply_effect_v3 uses the original effect span for
    # phase, but the clip source duration for wrapping and reversal.
    extent = duration * max(0.001, timing.playback_rate)
    source = timing.source_duration if timing.source_duration > 0 else extent
    span = effect.effect_source_span if effect.effect_source_span > 0 else timing.source_duration
    span = span if span > 0 else duration
    offset = effect.effect_source_offset
    if not all(isfinite(v) for v in (extent, source, span, offset)) or source <= 0:
        return ()
    mode = timing.run_mode
    if timing.resize_cycle and clip.frames:
        recorded = max((f.timestamp for f in _sample_frames(clip) if isfinite(f.timestamp)), default=0.0)
        if recorded > 1e-6:
            extended = extent > (source + 1e-6 if timing.source_duration > 0 else recorded + 0.05)
            if mode == ClipRunMode.NORMAL and extended:
                mode, source = ClipRunMode.LOOP, recorded
            elif mode in (ClipRunMode.REVERSE, ClipRunMode.PINGPONG):
                source = recorded
    knots = [p.x * span - offset for p in _bounded(curve.points, 32)]
    axis, times = _traversal(mode, extent, source, knots, envelope=True)
    phases = tuple((x, max(0.0, min(1.0, (t + offset) / span))) for x, t in zip(axis, times, strict=True))
    line = _curve_line(curve, 1.0, phases)
    if markers is not None and line:
        # Only mark real editable source points, once per traversal. A held endpoint
        # can otherwise produce dozens of false keyframes on a stretched clip.
        stamps = {round(t, 9) for t in knots}
        previous = None
        for point, t in zip(line, times, strict=True):
            stamp = round(t, 9)
            if stamp in stamps and stamp != previous:
                markers.append(point)
            previous = stamp
    return line


def _parameters(clip: Clip) -> ClipPreview:
    program = clip.effect.effect_program_v3
    params: list[tuple[str, float]] = []
    for spec in program.macros if program else ():
        value = clip.effect.macro_values.get(spec.key, spec.default_value)
        span = spec.max_value - spec.min_value
        if not (isfinite(value) and isfinite(span)):
            continue
        norm = (value - spec.min_value) / span if span > 0 else 0.5
        params.append((macro_display_name(spec.key, spec.label)[:8], max(0.0, min(1.0, norm))))
    return ClipPreview(label="宏参数", kind="parameters", parameters=tuple(params)) if params else ClipPreview()


def _macro_preview(clip: Clip) -> ClipPreview | None:
    program = clip.effect.effect_program_v3
    labels = {m.key: m.label for m in program.macros} if program else {}
    curves: list[_Line] = []
    names: list[str] = []
    for key, env in islice(clip.effect.macro_envelopes.items(), 8):
        line = macro_line(clip, env, clip.duration)
        if line:
            names.append(macro_display_name(key, labels.get(key, ""))[:8])
            curves.append(line)
            if len(curves) == 2:
                break
    return ClipPreview(tuple(curves), names[0], "macro", names[1] if len(names) > 1 else "") if curves else None


def _trajectory_preview(clip: Clip) -> ClipPreview | None:
    # Keep Atmosphere's joystick, strip, range and FX units, even on long recordings.
    trimmed = {k: _bounded(seq, 96) for k, seq in islice(clip.metadata.trajectories.items(), 8)}
    subset = msgspec.structs.replace(clip, metadata=msgspec.structs.replace(clip.metadata, trajectories=trimmed))
    try:
        series, _, _ = _series_from_trajectories(subset, clip.duration)
    except (ValueError, TypeError, OverflowError):
        # Legacy trajectories contain user-defined payloads. Prefer the actual
        # frame data when the stored axis values are not numeric.
        return None
    if not series:
        return None
    lines: list[_Line] = []
    for entry in series[:2]:
        samples = entry["samples"]
        lines.append(tuple((i / (len(samples) - 1), float(y)) for i, y in enumerate(samples)))
    secondary = str(series[1]["label"])[:8] if len(series) > 1 else ""
    return ClipPreview(tuple(lines), str(series[0]["label"])[:8], "trajectory", secondary)


def _source_times(clip: Clip, span: float, stamps: list[float]) -> tuple[tuple[float, ...], list[float]]:
    """Follow PlaybackService traversal using clip-local time and source seconds."""
    mode = clip.timing.run_mode
    extent = (clip.duration if clip.duration > 0 else span) * max(0.0, clip.timing.playback_rate)
    if not isfinite(extent) or not isfinite(span) or span <= 0:
        return (0.0, 1.0), [stamps[-1], stamps[-1]]
    return _traversal(mode, extent, span, stamps, envelope=False)


def _traversal(
    mode: ClipRunMode, extent: float, span: float, stamps: list[float], *, envelope: bool
) -> tuple[tuple[float, ...], list[float]]:
    reverse = mode == ClipRunMode.REVERSE
    if mode in (ClipRunMode.LOOP, ClipRunMode.PINGPONG) or (envelope and reverse and extent > span):
        # Add source knots to the grid, retaining sub-grid pulses in short loops
        # and avoiding a flat line when playback cycles coincide with the grid.
        ping = mode == ClipRunMode.PINGPONG
        turns = ceil(min(16, extent / span))
        knots = _bounded(tuple(t for t in stamps if 0 < t < span), max(2, 32 // max(1, turns)))
        extra = {
            (turn * span + (span - t if reverse or (ping and turn % 2) else t)) / extent
            for turn in range(turns)
            for t in knots
        }
        # Sample both sides of loop discontinuities instead of drawing a
        # spurious ramp or depending on rounding exactly at the wrap.
        for turn in range(1, turns + 1):
            edge = turn * span / extent
            if ping:
                extra.add(edge)
            else:
                delta = min(1e-7, 0.001 * span / extent)
                extra.update((edge - delta, edge + delta))
        axis = tuple(sorted(set(_GRID).union(x for x in extra if 0 < x < 1)))
        if ping:
            return axis, [span - abs(x * extent % (2 * span) - span) for x in axis]
        if reverse:
            return axis, [span - x * extent % span for x in axis]
        return axis, [x * extent % span for x in axis]
    # Preserve exact timestamps, including short pulses and the hold after source end.
    xs = set(_GRID) if envelope else {0.0, 1.0}
    if extent:
        xs.update((span - t if reverse else t) / extent for t in stamps if 0 <= t <= span)
        xs.add(span / extent)
    axis = tuple(sorted(x for x in xs if 0 <= x <= 1))
    times = [min(x * extent, span) for x in axis]
    return axis, [span - t for t in times] if reverse else times


def _channel_line(clip: Clip, universe: int, samples: dict[float, bytes]) -> tuple[int, int, _Line, str] | None:
    stamps = sorted(samples)
    matrix = np.frombuffer(b"".join(samples[t] for t in stamps), dtype=np.uint8).reshape(-1, DMX_CHANNELS_PER_UNIVERSE)
    active = clip.active_channels_by_universe.get(universe)
    indices: list[int] | None = None
    if active is not None:
        indices = [c - 1 for c in active[:DMX_CHANNELS_PER_UNIVERSE] if 1 <= c <= DMX_CHANNELS_PER_UNIVERSE]
        if not indices:
            return None
        matrix = matrix[:, indices]
    span = clip.timing.source_duration if clip.timing.source_duration > 0 else stamps[-1]
    axis, times = _source_times(clip, span, stamps)
    # Rank only the portion of the source inside the visible interval. A fixed
    # full-on channel must not hide a varying channel in the same universe.
    lo = bisect_left(stamps, min(times))
    hi = bisect_left(stamps, max(times)) + 1
    visible = matrix[max(0, lo - 1) : hi]
    if len(stamps) > 1 and (min(times) > stamps[0] or max(times) < stamps[-1]):
        # Interpolate the two cut edges for every channel. A swing outside a
        # trimmed clip must not outweigh changes inside it.
        visible = visible.astype(np.float64)
        for edge, target in ((0, min(times)), (-1, max(times))):
            right = max(1, min(len(stamps) - 1, bisect_left(stamps, target)))
            left = right - 1
            alpha = max(0.0, min(1.0, (target - stamps[left]) / (stamps[right] - stamps[left])))
            visible[edge] = matrix[left] * (1.0 - alpha) + matrix[right] * alpha
    swings = np.ptp(visible, axis=0)
    peaks = visible.max(axis=0)
    column = int(np.argmax(swings if swings.any() else peaks))
    values = np.interp(times, stamps, matrix[:, column])
    line = tuple((x, float(y) / 255.0) for x, y in zip(axis, values, strict=True))
    address = (indices[column] if indices is not None else column) + 1
    return int(swings[column]), int(peaks[column]), line, f"U{universe}.{address:03}"


def _sample_frames(clip: Clip) -> tuple[DmxFrame, ...]:
    # Sample adjacent universes together. A stride divisible by the number
    # of interleaved universes could otherwise pick only the first one.
    frames = clip.frames
    width = min(8, len(clip.clip_universes))
    if width <= 1 or len(frames) <= _FRAME_LIMIT:
        return _bounded(frames, _FRAME_LIMIT)
    groups = _FRAME_LIMIT // width
    starts = (i * (len(frames) - width) // (groups - 1) for i in range(groups))
    return tuple(frame for i in starts for frame in frames[i : i + width])


def _frame_preview(clip: Clip) -> ClipPreview | None:
    groups: dict[int, dict[float, bytes]] = {}
    for frame in _sample_frames(clip):
        if isfinite(frame.timestamp) and (frame.universe in groups or len(groups) < 8):
            groups.setdefault(frame.universe, {})[frame.timestamp] = frame.data
    candidates = (_channel_line(clip, u, rows) for u, rows in groups.items())
    best = max((item for item in candidates if item is not None), key=lambda item: item[:2], default=None)
    return ClipPreview((best[2],), best[3], "frames") if best else None


def _preview(clip: Clip) -> ClipPreview:
    if clip.effect.macro_envelopes and (macro := _macro_preview(clip)):
        return macro
    if clip.metadata.trajectories and (trajectory := _trajectory_preview(clip)):
        return trajectory
    if clip.frames and (frames := _frame_preview(clip)):
        return frames
    if clip.post.curve and (line := _curve_line(clip.post.curve, 255.0)):
        return ClipPreview((line,), "映射", "curve")
    return _parameters(clip)


class ClipPreviewCache:
    """Per-canvas LRU. Retain normalized points only, never a Clip or recording."""

    def __init__(self, max_entries: int = 512) -> None:
        self._limit = max(1, max_entries)
        self._entries: OrderedDict[str, tuple[tuple[object, ...], ClipPreview]] = OrderedDict()

    def get(self, clip: Clip, *, duration: float | None = None) -> ClipPreview:
        # Frozen Clip edits replace the affected structures. Moving or relabelling
        # the same source does not require re-sampling it.
        timing = clip.timing
        if duration is not None and duration != timing.duration:
            timing = msgspec.structs.replace(timing, duration=duration)
            clip = msgspec.structs.replace(clip, timing=timing)
        key = (
            id(clip.effect.macro_envelopes),
            id(clip.effect.effect_program_v3),
            id(clip.effect.macro_values),
            clip.effect.effect_source_offset,
            clip.effect.effect_source_span,
            id(clip.metadata.trajectories),
            id(clip.post.curve),
            id(clip.active_channels_by_universe),
            id(clip.frames),
            len(clip.frames),
            len(clip.clip_universes),
            timing.duration,
            timing.source_duration,
            timing.playback_rate,
            timing.run_mode,
            timing.resize_cycle,
        )
        hit = self._entries.get(clip.id)
        if hit is not None and hit[0] == key:
            self._entries.move_to_end(clip.id)
            return hit[1]
        result = _preview(clip)
        self._entries[clip.id] = (key, result)
        self._entries.move_to_end(clip.id)
        if len(self._entries) > self._limit:
            self._entries.popitem(last=False)
        return result

    def invalidate(self, clip_id: str | None = None) -> None:
        if clip_id is None:
            self._entries.clear()
        else:
            self._entries.pop(clip_id, None)

    def __len__(self) -> int:
        return len(self._entries)
