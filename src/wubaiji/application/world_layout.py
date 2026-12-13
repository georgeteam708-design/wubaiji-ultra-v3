"""Pure world-space placement. X/Z form the ground plane, Y is height in metres."""

from __future__ import annotations

import math
from dataclasses import dataclass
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


@dataclass(frozen=True, slots=True)
class _Arc:
    scale: float
    cx: float
    cz: float
    direction: float
    middle: float
    sweep: float


def _arc_geometry(a: WorldPoint, b: WorldPoint, c: WorldPoint) -> _Arc:
    # Translate and scale before computing the circumcentre. A small local arc
    # may be placed far from the scene origin.
    ux, uz = b[0] - a[0], b[2] - a[2]
    vx, vz = c[0] - a[0], c[2] - a[2]
    scale = max(abs(ux), abs(uz), abs(vx), abs(vz))
    if not scale or not math.isfinite(scale):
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
    return _Arc(scale, cx, cz, direction, middle, sweep)


def _arc(a: WorldPoint, b: WorldPoint, c: WorldPoint, count: int) -> tuple[WorldPoint, ...]:
    if count < 3:
        raise ValueError("圆弧至少需要三个点")
    arc = _arc_geometry(a, b, c)
    middle, sweep = arc.middle, arc.sweep

    # Reserve one sample for the through point even on a major arc. Distribute
    # remaining intervals proportionally and interpolate height on each side.
    cut = min(count - 2, max(1, round((count - 1) * middle / sweep)))
    points = [a]
    for lo, hi, left, right, steps in ((0.0, middle, a, b, cut), (middle, sweep, b, c, count - 1 - cut)):
        for i in range(1, steps):
            t = i / steps
            angle = arc.direction * (lo + (hi - lo) * t)
            # 2 sin²(a/2) retains precision for shallow arcs where 1 - cos(a) rounds to zero.
            k = 2 * math.sin(angle / 2) ** 2
            s = math.sin(angle)
            x = a[0] + (arc.cx * k + arc.cz * s) * arc.scale
            z = a[2] + (arc.cz * k - arc.cx * s) * arc.scale
            points.append(_point(x, left[1] * (1 - t) + right[1] * t, z))
        points.append(right)
    return tuple(points)


def _primitive(x: float, speed: float, bend: float) -> float:
    """Integral of hypot(speed, bend * x) from zero, including the straight limit."""
    if not bend:
        return speed * x
    return (x * math.hypot(speed, bend * x) + speed**2 * (math.asinh(bend * x / speed) / bend)) / 2


@dataclass(frozen=True, slots=True)
class _Curve:
    scale: float
    ratio: float
    offset: WorldPoint
    speed: float
    bend: float
    start: float
    end: float

    def parameter(self, fraction: float) -> float:
        # Seek the length from the minimum-speed point. Both simple bounds
        # overestimate the root, so Newton approaches it from the convex side.
        target = self.start * (1 - fraction) + self.end * fraction
        speed, bend = self.speed, self.bend
        distance = abs(target)
        x = min(distance / speed, math.sqrt(2 * distance / bend))
        for _ in range(8):
            error = _primitive(x, speed, bend) - distance
            if abs(error) <= 1e-15 * distance:
                break
            x -= error / math.hypot(speed, bend * x)
        return (math.copysign(x, target) + self.ratio + 0.5) / 2


def _curve_geometry(a: WorldPoint, b: WorldPoint, c: WorldPoint) -> _Curve:
    first, second = math.dist(a, b), math.dist(b, c)
    scale = first + second
    if not math.isfinite(scale):
        raise ValueError("曲线坐标跨度超出范围")
    if len({(x, z) for x, _, z in (a, b, c)}) != 3:
        raise ValueError("曲线选点在平面上重合，请移开控制点")

    # Chord-length interpolation. If u and v are the two unit chord vectors,
    # P(t) = A + t(C - A) + scale * t(1 - t)(u - v) passes through B at ratio.
    u = tuple((b[i] - a[i]) / first for i in range(3))
    v = tuple((c[i] - b[i]) / second for i in range(3))
    offset = (u[0] - v[0], u[1] - v[1], u[2] - v[2])
    ratio = first / scale
    # u + v is perpendicular to u - v. This puts the speed integral in the
    # form hypot(speed, bend * x) for x = 2t - ratio - 1/2, without subtracting
    # nearly equal squared lengths on shallow curves.
    speed = math.hypot(*(p + q for p, q in zip(u, v, strict=True))) / 2
    bend = math.hypot(*offset)
    dx, dz = (c[0] - a[0]) / scale, (c[2] - a[2]) / scale
    cross = dx * offset[2] - dz * offset[0]
    chord_sq = dx * dx + dz * dz
    reversing = abs(dx * offset[0] + dz * offset[2]) > chord_sq
    if speed < 1e-10 or (reversing and abs(cross) <= 1e-10 * chord_sq):
        raise ValueError("曲线接近原路折返，请移开经过点")
    start = _primitive(-0.5 - ratio, speed, bend)
    end = _primitive(1.5 - ratio, speed, bend)
    return _Curve(scale, ratio, offset, speed, bend, start, end)


def _curve(a: WorldPoint, b: WorldPoint, c: WorldPoint, count: int) -> tuple[WorldPoint, ...]:
    if count < 3:
        raise ValueError("曲线至少需要三个点")
    curve = _curve_geometry(a, b, c)
    dx, dy, dz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    ox, oy, oz = curve.offset
    points = [a]
    for i in range(1, count - 1):
        fraction = i / (count - 1)
        t = curve.parameter(fraction) if curve.bend else fraction
        k = curve.scale * t * (1 - t)
        points.append(_point(a[0] + (dx * t + ox * k), a[1] + (dy * t + oy * k), a[2] + (dz * t + oz * k)))
    points.append(c)
    if len({(x, z) for x, _, z in points}) != count:
        raise ValueError("曲线间距小于坐标精度，请减少数量或放大范围")
    return tuple(points)


def _controls(mode: str, anchors: tuple[WorldPoint, ...], grid: float) -> tuple[WorldPoint, ...]:
    _check_grid(grid)
    needed = {"free": 1, "line": 2, "ring": 2, "arc": 3, "curve": 3, "mirror": 2, "points": len(anchors)}.get(mode)
    if needed is None:
        raise ValueError("未知的布置方式")
    if not needed or len(anchors) != needed:
        raise ValueError(f"请提供 {needed or 1} 个控制点")
    return tuple(_point(x, y, z, grid) for x, y, z in anchors)


def layout_path_length(mode: str, anchors: tuple[WorldPoint, ...], *, grid: float = 0.0) -> float:
    """Measure a snapped layout in metres, without generating any fixture points."""
    if mode not in ("line", "ring", "arc", "curve"):
        raise ValueError("目标间距仅适用于直线、圆环、圆弧或曲线")
    points = _controls(mode, anchors, grid)
    a, b = points[:2]
    if mode == "line":
        length = math.dist(a, b)
    elif mode == "ring":
        length = math.tau * math.hypot(b[0] - a[0], b[2] - a[2])
    elif mode == "arc":
        c = points[2]
        arc = _arc_geometry(a, b, c)
        radius = math.hypot(arc.cx, arc.cz)
        first = math.hypot(radius * arc.middle * arc.scale, b[1] - a[1])
        second = math.hypot(radius * (arc.sweep - arc.middle) * arc.scale, c[1] - b[1])
        length = first + second
    else:
        curve = _curve_geometry(a, b, points[2])
        length = (curve.end - curve.start) * 0.5 * curve.scale
    if not math.isfinite(length):
        raise ValueError("路径长度超出范围")
    if not length:
        raise ValueError("控制点重合，请拉开距离")
    return length


def layout_points(
    mode: str, anchors: tuple[WorldPoint, ...], *, count: int, grid: float = 0.0
) -> tuple[WorldPoint, ...]:
    """Snap only picked controls. Free, mirror and explicit points have fixed output sizes.

    Line includes both endpoints. Ring starts on the picked bearing at centre
    height. Arc includes all three controls in order. Mirror uses the plane X = pivot.x.
    Curve follows a quadratic through all three picks at uniform 3D arc intervals.
    Only its endpoints are guaranteed to receive fixtures.
    """
    if type(count) is not int or not 1 <= count <= MAX_LAYOUT_POINTS or len(anchors) > MAX_LAYOUT_POINTS:
        raise ValueError(f"点数必须在 1 到 {MAX_LAYOUT_POINTS} 之间")
    points = _controls(mode, anchors, grid)
    if mode in ("free", "points"):
        return points
    a, b = points[0], points[1]
    if mode == "line":
        return _line(a, b, count)
    if mode == "ring":
        return _ring(a, b, count)
    if mode == "arc":
        return _arc(a, b, points[2], count)
    if mode == "curve":
        return _curve(a, b, points[2], count)
    if a[0] == b[0]:
        raise ValueError("点位落在镜像轴上，请将镜像轴移开")
    return a, _point(b[0] + (b[0] - a[0]), a[1], a[2])
