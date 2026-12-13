"""Placement bounds shared by transient WB3D markers and committed objects."""

from __future__ import annotations

from typing import Final

from wubaiji.application.world_layout import WorldPoint

type Points = tuple[WorldPoint, ...]
MAX_BATCH: Final = 512


def validate_points(points: Points) -> None:
    if not isinstance(points, tuple) or not 1 <= len(points) <= MAX_BATCH:
        raise ValueError(f"一次可放置 1 至 {MAX_BATCH} 个对象。")
    for point in points:
        if (
            not isinstance(point, tuple)
            or len(point) != 3
            or not all(type(v) in (int, float) and -1e6 <= v <= 1e6 for v in point)
        ):
            raise ValueError("每个位置都需要有效的 X、Y、Z 米制坐标。")
