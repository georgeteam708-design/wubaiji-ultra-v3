"""Pure world-space placement. X/Z form the ground plane, Y is height in metres."""

from __future__ import annotations

import math
from typing import Final

WorldPoint = tuple[float, float, float]
MAX_LAYOUT_POINTS: Final = 4096
_MAX_TEXT_LENGTH: Final = MAX_LAYOUT_POINTS * 128


def _point(x: float, y: float, z: float, grid: float = 0.0) -> WorldPoint:
    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)):
        raise ValueError("坐标必须是有限数值")
    if grid:
        # Nearest multiple with ties to even, without overflowing x / grid.
        x -= math.remainder(x, grid)
        z -= math.remainder(z, grid)
        if not math.isfinite(x) or not math.isfinite(z):
            raise ValueError("吸附后的坐标超出范围")
    return x, y, z


def _check_grid(grid: float) -> None:
    if grid < 0 or not math.isfinite(grid):
        raise ValueError("网格间距必须为零或正数")


def parse_layout_points(text: str, *, height: float = 0.0, grid: float = 0.0) -> tuple[WorldPoint, ...]:
    """Read X Z or X Y Z rows, preserving input order, including coincident fixtures."""
    _check_grid(grid)
    if len(text) > _MAX_TEXT_LENGTH:
        raise ValueError("坐标文本过长，请分批输入")
    points: list[WorldPoint] = []
    rows = text.replace("，", ",").replace("；", "\n").replace(";", "\n")
    for number, row in enumerate(rows.splitlines(), 1):
        if not row.strip():
            continue
        if len(points) >= MAX_LAYOUT_POINTS:
            raise ValueError(f"一次最多放置 {MAX_LAYOUT_POINTS} 个点")
        fields = row.split(",", 3) if "," in row else row.split(None, 3)
        try:
            if len(fields) == 2:
                x, z = map(float, fields)
                y = height
            else:
                x, y, z = map(float, fields)
            points.append(_point(x, y, z, grid))
        except ValueError as exc:
            raise ValueError(f"第 {number} 行坐标无效，请输入 X Z 或 X Y Z") from exc
    if not points:
        raise ValueError("请至少输入一个坐标点")
    return tuple(points)


def _line(a: WorldPoint, b: WorldPoint, count: int) -> tuple[WorldPoint, ...]:
    if count < 2 or a == b:
        raise ValueError("直线至少需要两个点，首尾不能重合")
    points = [a]
    for i in range(1, count - 1):
        t = i / (count - 1)
        points.append(_point(a[0] * (1 - t) + b[0] * t, a[1] * (1 - t) + b[1] * t, a[2] * (1 - t) + b[2] * t))
    points.append(b)
    return tuple(points)


def _ring(center: WorldPoint, edge: WorldPoint, count: int) -> tuple[WorldPoint, ...]:
    x, y, z = center
    dx, dz = edge[0] - x, edge[2] - z
    if count < 3 or (dx == 0 and dz == 0):
        raise ValueError("圆环至少需要三个点，请将起点移离圆心")
    points = [(edge[0], y, edge[2])]
    for i in range(1, count):
        angle = math.tau * i / count
        c, s = math.cos(angle), math.sin(angle)
        points.append(_point(x + dx * c - dz * s, y, z + dx * s + dz * c))
    return tuple(points)


def _arc(a: WorldPoint, b: WorldPoint, c: WorldPoint, count: int) -> tuple[WorldPoint, ...]:
    # Translate and scale before computing the circumcentre. A small local arc
    # may be placed far from the scene origin.
    ux, uz = b[0] - a[0], b[2] - a[2]
    vx, vz = c[0] - a[0], c[2] - a[2]
    scale = max(abs(ux), abs(uz), abs(vx), abs(vz))
    if count < 3 or not scale or not math.isfinite(scale):
        raise ValueError("圆弧需要三个不同的平面控制点")
    ux, uz, vx, vz = ux / scale, uz / scale, vx / scale, vz / scale
    cross = ux * vz - uz * vx
    if abs(cross) <= 1e-10:
        raise ValueError("控制点重合或接近共线，请移开中间点或改用直线")
    uu, vv = ux * ux + uz * uz, vx * vx + vz * vz
    cx = (uu * vz - vv * uz) / (2 * cross)
    cz = (vv * ux - uu * vx) / (2 * cross)
    direction = math.copysign(1.0, cross)
    start = math.atan2(-cz, -cx)
    middle = (direction * (math.atan2(uz - cz, ux - cx) - start)) % math.tau
    sweep = (direction * (math.atan2(vz - cz, vx - cx) - start)) % math.tau
    if not 0 < middle < sweep:
        raise ValueError("圆弧过于平缓，请移开中间点")

    # Reserve one sample for the through point even on a major arc. Distribute
    # remaining intervals proportionally and interpolate height on each side.
    cut = min(count - 2, max(1, round((count - 1) * middle / sweep)))
    points = [a]
    for lo, hi, left, right, steps in ((0.0, middle, a, b, cut), (middle, sweep, b, c, count - 1 - cut)):
        for i in range(1, steps):
            t = i / steps
            angle = direction * (lo + (hi - lo) * t)
            # 2 sin²(a/2) retains precision for shallow arcs where 1 - cos(a) rounds to zero.
            k = 2 * math.sin(angle / 2) ** 2
            s = math.sin(angle)
            x = a[0] + (cx * k + cz * s) * scale
            z = a[2] + (cz * k - cx * s) * scale
            points.append(_point(x, left[1] * (1 - t) + right[1] * t, z))
        points.append(right)
    return tuple(points)


def layout_points(
    mode: str, anchors: tuple[WorldPoint, ...], *, count: int, grid: float = 0.0
) -> tuple[WorldPoint, ...]:
    """Snap only picked controls. Free, mirror and explicit points have fixed output sizes.

    Line includes both endpoints. Ring starts on the picked bearing at centre
    height. Arc includes all three controls in order. Mirror uses the plane X = pivot.x.
    """
    _check_grid(grid)
    if type(count) is not int or not 1 <= count <= MAX_LAYOUT_POINTS or len(anchors) > MAX_LAYOUT_POINTS:
        raise ValueError(f"点数必须在 1 到 {MAX_LAYOUT_POINTS} 之间")
    needed = {"free": 1, "line": 2, "ring": 2, "arc": 3, "mirror": 2, "points": len(anchors)}.get(mode)
    if needed is None:
        raise ValueError("未知的布置方式")
    if not needed or len(anchors) != needed:
        raise ValueError(f"请提供 {needed or 1} 个控制点")
    points = tuple(_point(x, y, z, grid) for x, y, z in anchors)
    if mode in ("free", "points"):
        return points
    a, b = points[0], points[1]
    if mode == "line":
        return _line(a, b, count)
    if mode == "ring":
        return _ring(a, b, count)
    if mode == "arc":
        return _arc(a, b, points[2], count)
    if a[0] == b[0]:
        raise ValueError("点位落在镜像轴上，请将镜像轴移开")
    return a, _point(b[0] + (b[0] - a[0]), a[1], a[2])
