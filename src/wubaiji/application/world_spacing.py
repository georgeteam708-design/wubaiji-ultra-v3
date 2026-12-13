"""Choose a fixture count from the desired spacing along an entire path."""

from __future__ import annotations

import math

from .world_layout import MAX_LAYOUT_POINTS, WorldPoint, layout_path_length, layout_points


def spaced_layout_points(
    mode: str,
    anchors: tuple[WorldPoint, ...],
    *,
    spacing: float,
    grid: float = 0.0,
    limit: int = 512,
) -> tuple[WorldPoint, ...]:
    """Fit the nearest whole number of intervals to a target spacing in metres.

    Open paths include both ends. A ring closes on its first fixture. A circular
    arc retains the through fixture, so its two sides can have different spacing.
    """
    length = layout_path_length(mode, anchors, grid=grid)
    minimum = 2 if mode == "line" else 3
    count = interval_count(length, spacing, minimum=minimum, closed=mode == "ring", limit=limit)
    return layout_points(mode, anchors, count=count, grid=grid)


def interval_count(length: float, spacing: float, *, minimum: int, closed: bool, limit: int) -> int:
    """Convert a path length to placements, omitting a duplicate endpoint for closed paths."""
    if isinstance(spacing, bool) or not math.isfinite(spacing) or spacing <= 0:
        raise ValueError("目标间距必须是大于零的有限数值")
    if type(limit) is not int or not 1 <= limit <= MAX_LAYOUT_POINTS:
        raise ValueError(f"数量上限必须在 1 到 {MAX_LAYOUT_POINTS} 之间")
    if limit < minimum:
        raise ValueError(f"此布局至少需要 {minimum} 个点，超过数量上限 {limit}")
    # Reject an overflowing ratio before converting it to an integer or
    # constructing a point array. Halfway cases round toward the denser layout.
    intervals = length / spacing
    extra = 0 if closed else 1
    if intervals >= limit - extra + 0.5:
        raise ValueError(f"按目标间距布置将超过 {limit} 个点，请增大间距")
    return max(minimum, math.floor(intervals + 0.5) + extra)
