"""Peak-preserving narrow-width sampler matching legacy `effect_width_support.py`."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from wubaiji.plugins.effects.ordering import spatial_phase_index, width_factor

_NOISE_WAVES = frozenset({"Random", "S&H", "Wander"})


def _peaks(values: Sequence[float]) -> tuple[list[int], list[tuple[float, float]]]:
    q = [int(value * 255) for value in values]
    starts = [i for i in range(len(q)) if q[i] != q[i - 1]]
    if not starts:
        return q, []
    peaks: list[tuple[float, float]] = []
    ends = [*starts[1:], starts[0] + len(q)]
    for start, end in zip(starts, ends, strict=True):
        if q[start] > q[start - 1] and q[start] > q[end % len(q)]:
            center = ((start + end - 1) / 2) % len(q)
            peaks.append((center, (end - start - 1) / 2))
    return q, sorted(peaks)


def _valley(q: Sequence[int], left: float, right: float) -> float:
    indices = range(math.ceil(left), math.floor(right) + 1)
    minimum = min(q[index % len(q)] for index in indices)
    bottom = [index for index in indices if q[index % len(q)] == minimum]
    return (bottom[0] + bottom[-1]) / 2


def _sample(values: Sequence[float], location: float) -> float:
    left = math.floor(location)
    fraction = location - left
    a, b = values[left % len(values)], values[(left + 1) % len(values)]
    return a + (b - a) * fraction


def _peak_value(values: Sequence[float], center: float, half: float) -> float:
    return max(values[index % len(values)] for index in range(math.ceil(center - half), math.floor(center + half) + 1))


def _cell_value(
    values: Sequence[float],
    index: int,
    edges: tuple[float, float, float, float],
    *,
    width: float,
    peak: float,
) -> float:
    old_left, old_right, new_left, new_right = edges
    if index < new_left:
        return _sample(values, old_left + (index - new_left) / width)
    if index > new_right:
        return _sample(values, old_right + (index - new_right) / width)
    return peak


def _compressed_cell(
    values: Sequence[float],
    output: list[float],
    cell: tuple[float, float, float, float],
    width: float,
) -> None:
    center, half, left, right = cell
    core = max(half * width, min(half, 0.5))
    old_left, old_right = center - half, center + half
    new_left, new_right = center - core, center + core
    left_tail, right_tail = old_left - left, right - old_right
    start, end = new_left - left_tail * width, new_right + right_tail * width
    peak = _peak_value(values, center, half)
    for index in range(math.ceil(start), math.floor(end) + 1):
        output[index % len(values)] = _cell_value(
            values,
            index,
            (old_left, old_right, new_left, new_right),
            width=width,
            peak=peak,
        )


def _cells(q: Sequence[int], peaks: Sequence[tuple[float, float]]) -> list[tuple[float, float, float, float]]:
    n = len(q)
    out: list[tuple[float, float, float, float]] = []
    for i, (center, half) in enumerate(peaks):
        previous = peaks[i - 1][0]
        following = peaks[(i + 1) % len(peaks)][0]
        if previous >= center:
            previous -= n
        if following <= center:
            following += n
        out.append((center, half, _valley(q, previous, center), _valley(q, center, following)))
    return out


def _phase_window(values: Sequence[float], phases: Sequence[float], width: float) -> list[float]:
    half = width / 2
    return [value if abs(phase % 1 - 0.5) <= half else 0.0 for value, phase in zip(values, phases, strict=True)]


def compress_support(values: Sequence[float], phases: Sequence[float], width: float, noise: bool) -> list[float]:
    """Compress wave peak support when width < 1 while preserving peak amplitudes."""
    if len(values) < 4:
        return list(values)
    if noise:
        return _phase_window(values, phases, width)
    q, peaks = _peaks(values)
    if not peaks:
        return _phase_window(values, phases, width)
    output = [0.0] * len(values)
    for cell in _cells(q, peaks):
        _compressed_cell(values, output, cell, width)
    return output


def _lookup_sampler(
    values: Sequence[float],
    phases: Sequence[float],
    params: Mapping[str, Any],
    *,
    noise: bool = False,
) -> Callable[[float], float]:
    compressed = compress_support(values, phases, width_factor(params), noise)
    lookup = dict(zip(phases, compressed, strict=True))
    return lookup.__getitem__


def generic_sampler(
    name: str,
    params: Mapping[str, Any],
    t: float,
    sorted_fx: Sequence[tuple[int, Any]],
    functions: Mapping[str, Callable[[float], float]],
) -> Callable[[float], float]:
    """Return wave sampler adjusted for narrow `effect_width` if < 1.0."""
    fn = functions.get(name, functions["Sine"])
    if width_factor(params) >= 0.999:
        return fn
    speed = float(params.get("speed", 1.0))
    step = float(params.get("phase_step", 0.1))
    n = len(sorted_fx)
    phases = [
        t * speed + spatial_phase_index(params, str(getattr(fi, "id", "")), i, n) * step
        for i, (_orig, fi) in enumerate(sorted_fx)
    ]
    values = [fn(phase) for phase in phases]
    return _lookup_sampler(values, phases, params, noise=name in _NOISE_WAVES)


def scalar_sampler(
    shape: str,
    params: Mapping[str, Any],
    t: float,
    n: int,
    fn: Callable[[str, float, float], float],
) -> Callable[[float], float] | None:
    """Return compressed scalar sampler for curated kernels when `effect_width` < 1.0."""
    if width_factor(params) >= 0.999:
        return None
    speed = float(params.get("speed", 1.0))
    frequency = float(params.get("spatial_freq", 1.0))
    duty = float(params.get("duty", 0.5))
    phases = [i / max(1, n - 1) * frequency - t * speed for i in range(n)]
    values = [fn(shape, phase, duty) for phase in phases]
    return _lookup_sampler(values, phases, params)


def scalar_at(
    sampler: Callable[[float], float] | None,
    shape: str,
    phase: float,
    duty: float,
    fn: Callable[[str, float, float], float],
) -> float:
    return fn(shape, phase, duty) if sampler is None else sampler(phase)


__all__ = [
    "compress_support",
    "generic_sampler",
    "native_chase_byte",
    "scalar_at",
    "scalar_sampler",
    "temporal_finish",
]


_NATIVE_CUMULATIVE = frozenset({"wipe", "build", "dissolve", "levelbar"})


def _grid_step(params: Mapping[str, Any], n: int) -> float:
    if n <= 1:
        return 1.0
    direction = params.get("direction", "正向")
    step = 2.0 if direction in {"中心向外", "两侧向中"} else 1.0
    return step / (n - 1)


def native_chase_byte(
    kind: str,
    sample: tuple[float, float, float, int],
    params: Mapping[str, Any],
    values: tuple[float, int, int],
    clamp_fn: Callable[[float], float],
) -> int:
    """Retain original range and quantization after narrowing cumulative chase support."""
    weight, lo, hi = values
    wf = width_factor(params)
    if kind in _NATIVE_CUMULATIVE and weight and wf < 0.999:
        pos, head, t, n = sample
        if kind == "levelbar":
            speed = float(params.get("speed", 1.0))
            head = 0.5 - 0.5 * math.cos(t * speed * 2 * math.pi)
        span = 1.0 - head if kind == "dissolve" else head
        support = max(span * wf, _grid_step(params, n))
        if kind == "dissolve":
            weight = weight if pos <= head + support else 0.0
        else:
            weight = weight if pos >= head - support else 0.0
    return int(lo + clamp_fn(weight) * (hi - lo))


def temporal_finish(
    role: tuple[str, str],
    ef: Any,
    params: Mapping[str, Any],
    sorted_fx: Sequence[tuple[int, Any]],
) -> None:
    """Narrow spatial support on ordered fountain/time channels."""
    wf = width_factor(params)
    family, kind = role
    uniform = (
        (kind in {"burst", "crown"})
        if family == "fountain"
        else (kind != "sh" and float(params.get("spread", 0.0)) == 0.0)
    )
    if wf >= 0.999 or uniform:
        return
    default_ch = "pump" if family == "fountain" else "dimmer"
    channel = str(params.get("ch_type", default_ch))
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    if hi == lo:
        return
    indices = [orig_i for orig_i, _fi in sorted_fx]
    values = [int(ef.values[idx][channel]) for idx in indices]
    normalized = [(v - lo) / (hi - lo) for v in values]
    if kind == "sh" or (family == "fountain" and kind == "cross"):
        ordered = sorted(range(len(values)), key=lambda i: (-normalized[i], i))
        retained = {
            idx for rank, idx in enumerate(ordered) if rank == 0 or math.floor((rank + 1) * wf) > math.floor(rank * wf)
        }
        supported = [v if i in retained else lo for i, v in enumerate(values)]
    else:
        phases = [i / max(1, len(normalized) - 1) for i in range(len(normalized))]
        compressed = compress_support(normalized, phases, wf, False)
        low_b, high_b = min(lo, hi), max(lo, hi)
        supported = [max(low_b, min(high_b, lo + round(v * (hi - lo)))) for v in compressed]
    for idx, val in zip(indices, supported, strict=True):
        ef.values[idx][channel] = val
