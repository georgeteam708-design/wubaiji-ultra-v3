"""Continuous seams for the breached caldera. All coordinates are in metres."""

from __future__ import annotations

from itertools import pairwise
from math import cos, sin
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tools.generate_worlds import Paint, V, World


# Index ranges on the 144-sector cone. Secondary branches cool before reaching the lake.
_STREAMS = {103: (0, 22), 109: (0, 22), 114: (0, 10), 106: (16, 22), 110: (18, 22), 105: (0, 6), 112: (0, 6)}


def _lerp(a: V, b: V, t: float) -> V:
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)


def _section(left: V, right: V, k: int, i: int, start: int, end: int) -> tuple[V, ...]:
    # Both sides of a ring evaluate the same profile. Split channels pinch
    # out at their ends and the turbulent hot seam wanders within its bed.
    phase = k * 0.57 + i * 11.3
    center = 0.5 + 0.18 * sin(phase) + 0.086 * cos(phase * 2.67)
    fade = min(1.0, (k - start * 3 + 0.18) / 4 if start else 1, (end * 3 - k + 0.18) / 5 if end < 22 else 1)
    width = (0.173 + 0.084 * sin(phase * 2.31) + 0.044 * cos(phase * 3.6)) * fade
    core = center + width * 0.5 * cos(phase * 2.9)
    return (
        left,
        _lerp(left, right, max(0.022, center - width)),
        _lerp(left, right, core - width * 0.22),
        _lerp(left, right, core + width * 0.22),
        _lerp(left, right, min(0.978, center + width)),
        right,
    )


def channel(w: World, i: int, j: int, quad: tuple[V, ...], crust: Paint, hot: Paint, core: Paint) -> bool:
    limits = _STREAMS.get(i)
    if not limits or not limits[0] <= j < limits[1]:
        return False
    a, b, c, d = quad
    rows = [_section(_lerp(a, d, k / 3), _lerp(b, c, k / 3), j * 3 + k, i, *limits) for k in range(4)]
    for k, (lo, hi) in enumerate(pairwise(rows)):
        pulse = sin(5.81 * i + (3 * j + k) * 1.64)
        for s, paint in enumerate((crust, hot, core if pulse > -0.21 else hot, hot, crust)):
            # A broken skin on alternating banks leaves a continuous hot thread.
            skin = (s == 1 and pulse < -0.53) or (s == 3 and pulse > 0.49)
            w.face((lo[s], lo[s + 1], hi[s + 1]), crust if skin and s == 1 else paint)
            w.face((lo[s], hi[s + 1], hi[s]), crust if skin and s == 3 else paint)
    return True
