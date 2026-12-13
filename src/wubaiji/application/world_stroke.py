"""Place fixtures at equal arc distances along a freehand shoreline in world metres."""

from __future__ import annotations

import math
from itertools import pairwise
from typing import Final

from .world_layout import MAX_LAYOUT_POINTS, WorldPoint, layout_points
from .world_spacing import interval_count

MAX_STROKE_ANCHORS: Final = MAX_LAYOUT_POINTS


def stroke_points(
    anchors: tuple[WorldPoint, ...],
    *,
    count: int | None = None,
    spacing: float | None = None,
    grid: float = 0.0,
    limit: int = 512,
) -> tuple[WorldPoint, ...]:
    """Resample once in O(samples + placements). Only the picked anchors may snap.

    Keep hard corners, arbitrary height changes and exact open ends. Returning to
    the first coordinate deliberately closes the path without double-patching it.
    """
    if (count is None) == (spacing is None):
        raise ValueError("请选择数量或间距")
    if type(limit) is not int or not 1 <= limit <= MAX_LAYOUT_POINTS:
        raise ValueError(f"数量上限必须在 1 到 {MAX_LAYOUT_POINTS} 之间")
    if not 2 <= len(anchors) <= MAX_STROKE_ANCHORS:
        raise ValueError(f"随绘需要 2 到 {MAX_STROKE_ANCHORS} 个控制点")
    controls = layout_points("points", anchors, count=len(anchors), grid=grid)
    path = [controls[0]]
    ends = [0.0]
    for a, b in pairwise(controls):
        if a == b:
            continue
        end = ends[-1] + math.dist(a, b)
        if not math.isfinite(end) or end <= ends[-1]:
            raise ValueError("路径长度超出范围")
        ends.append(end)
        path.append(b)
    if len(path) < 2:
        raise ValueError("控制点重合，请拉开距离")
    closed = path[0] == path[-1]
    minimum = 3 if closed else 2
    if spacing is not None:
        count = interval_count(ends[-1], spacing, minimum=minimum, closed=closed, limit=limit)
    if type(count) is not int or not minimum <= count <= limit:
        raise ValueError(f"随绘数量须在 {minimum} 到 {limit} 之间")
    intervals = count if closed else count - 1
    result = [path[0]]
    j = 1
    for i in range(1, intervals):
        target = ends[-1] * (i / intervals)
        while ends[j] < target:
            j += 1
        a, b = path[j - 1], path[j]
        t = (target - ends[j - 1]) / (ends[j] - ends[j - 1])
        result.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t))
    if not closed:
        result.append(path[-1])
    return tuple(result)
