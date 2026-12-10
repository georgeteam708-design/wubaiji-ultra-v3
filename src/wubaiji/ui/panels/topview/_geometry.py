"""Pure headless TopView 2D camera, geometry, floorplan & point-layout helpers (ZERO Qt)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

GRID_BASE_STEP: Final[float] = 25.0
MIN_VIEW_SCALE: Final[float] = 0.005
MAX_VIEW_SCALE: Final[float] = 12.0

SelectionTool = Literal["select", "box", "lasso", "ring", "line", "spiral", "point_layout"]
AlignMode = Literal["left", "right", "top", "bottom", "center_x", "center_y"]
DistributeAxis = Literal["x", "y"]
MirrorAxis = Literal["x", "y"]
PointLayoutShape = Literal["line", "arc", "circle", "grid", "polyline", "polygon"]


def grid_step_for(view_scale: float, base: float = GRID_BASE_STEP) -> float:
    """Compute adaptive world grid step matching legacy TopView rulers & WGSL grid."""
    scale = max(1e-6, float(view_scale or 1.0))
    step = float(base)
    while step * scale < 16.0:
        step *= 2.0
    while step * scale > 120.0 and step > 6.25:
        step /= 2.0
    return step


def snap_to_step(value: float, step: float) -> float:
    """Snap a scalar coordinate to the nearest grid multiple."""
    s = float(step or 0.0)
    if s <= 0.0:
        return float(value)
    return round(float(value) / s) * s


def point_in_polygon(px: float, py: float, polygon: Sequence[tuple[float, float]]) -> bool:
    """Standard ray-casting point-in-polygon check."""
    n = len(polygon)
    if n < 3:
        return False
    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        intersects = ((yi > py) != (yj > py)) and (px < (xj - xi) * (py - yi) / ((yj - yi) or 1e-12) + xi)
        if intersects:
            inside = not inside
        j = i
    return inside


def _point_to_segment_distance(
    px: float,
    py: float,
    ax: float,
    ay: float,
    bx: float,
    by: float,
) -> tuple[float, float]:
    """Return `(distance, t_proj)` from `(px, py)` to segment `AB`."""
    dx, dy = bx - ax, by - ay
    len2 = dx * dx + dy * dy
    if len2 <= 1e-12:
        return math.hypot(px - ax, py - ay), 0.0
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / len2))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return math.hypot(px - proj_x, py - proj_y), t


@dataclass
class Camera2D:
    """2D world <-> screen camera transform (world unit = 1 cm)."""

    scale: float = 0.25
    offset_x: float = 400.0
    offset_y: float = 300.0
    viewport_w: float = 800.0
    viewport_h: float = 600.0

    def world_to_screen(self, wx: float, wy: float) -> tuple[float, float]:
        return (wx * self.scale + self.offset_x, wy * self.scale + self.offset_y)

    def screen_to_world(self, sx: float, sy: float) -> tuple[float, float]:
        s = max(MIN_VIEW_SCALE, self.scale)
        return ((sx - self.offset_x) / s, (sy - self.offset_y) / s)

    def pan_by(self, dx_px: float, dy_px: float) -> None:
        self.offset_x += float(dx_px)
        self.offset_y += float(dy_px)

    def zoom_at(self, factor: float, sx: float, sy: float) -> None:
        wx, wy = self.screen_to_world(sx, sy)
        new_scale = max(MIN_VIEW_SCALE, min(MAX_VIEW_SCALE, self.scale * float(factor)))
        self.scale = new_scale
        self.offset_x = sx - wx * new_scale
        self.offset_y = sy - wy * new_scale

    def fit_to_bounds(
        self,
        min_x: float,
        min_y: float,
        max_x: float,
        max_y: float,
        *,
        margin_px: float = 48.0,
    ) -> None:
        span_x = max(10.0, max_x - min_x)
        span_y = max(10.0, max_y - min_y)
        avail_w = max(80.0, self.viewport_w - 2.0 * margin_px)
        avail_h = max(80.0, self.viewport_h - 2.0 * margin_px)
        self.scale = max(MIN_VIEW_SCALE, min(MAX_VIEW_SCALE, avail_w / span_x, avail_h / span_y))
        cx = 0.5 * (min_x + max_x)
        cy = 0.5 * (min_y + max_y)
        self.offset_x = 0.5 * self.viewport_w - cx * self.scale
        self.offset_y = 0.5 * self.viewport_h - cy * self.scale


@dataclass(frozen=True, slots=True)
class FloorplanOverlay:
    """Background floorplan image transform state persisted in TopViewDoc."""

    image_path: str = ""
    visible: bool = True
    locked: bool = False
    opacity: float = 0.45
    offset_x: float = 0.0
    offset_y: float = 0.0
    scale_x: float = 1.0
    scale_y: float = 1.0
    rotation_deg: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "image_path": self.image_path,
            "visible": self.visible,
            "locked": self.locked,
            "opacity": self.opacity,
            "offset_x": self.offset_x,
            "offset_y": self.offset_y,
            "scale_x": self.scale_x,
            "scale_y": self.scale_y,
            "rotation_deg": self.rotation_deg,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> FloorplanOverlay:
        if not isinstance(raw, Mapping):
            return cls()
        return cls(
            image_path=str(raw.get("image_path", "") or ""),
            visible=bool(raw.get("visible", True)),
            locked=bool(raw.get("locked", False)),
            opacity=max(0.0, min(1.0, float(raw.get("opacity", 0.45)))),
            offset_x=float(raw.get("offset_x", 0.0)),
            offset_y=float(raw.get("offset_y", 0.0)),
            scale_x=max(0.01, float(raw.get("scale_x", 1.0))),
            scale_y=max(0.01, float(raw.get("scale_y", 1.0))),
            rotation_deg=float(raw.get("rotation_deg", 0.0)),
        )


@dataclass(frozen=True, slots=True)
class FixtureTelemetry:
    """Live DMX layer telemetry projection for a single fixture."""

    fixture_id: str
    intensity: float = 0.0
    rgb: tuple[int, int, int] = (255, 255, 255)
    hydraulic_level: float = 0.0
    active: bool = False


@dataclass(frozen=True, slots=True)
class PointLayoutSpec:
    """Planar point-layout generator configuration."""

    shape: PointLayoutShape = "line"
    start: tuple[float, float] = (-200.0, 0.0)
    end: tuple[float, float] = (200.0, 0.0)
    count: int = 8
    rows: int = 2
    radius: float = 150.0
    start_angle_deg: float = 0.0
    sweep_deg: float = 360.0
    sides: int = 5
    polyline_points: tuple[tuple[float, float], ...] = ()


def _resample_poly(verts: Sequence[tuple[float, float]], count: int, *, closed: bool) -> list[tuple[float, float]]:
    if len(verts) < 2 or count <= 0:
        return list(verts[:count])
    segs: list[tuple[tuple[float, float], tuple[float, float], float]] = []
    total = 0.0
    m = len(verts)
    limit = m if closed else m - 1
    for i in range(limit):
        a = verts[i]
        b = verts[(i + 1) % m]
        d = math.hypot(b[0] - a[0], b[1] - a[1])
        segs.append((a, b, d))
        total += d
    if total <= 1e-9:
        return [verts[0]] * count
    out: list[tuple[float, float]] = []
    denom = float(count if closed else max(1, count - 1))
    for i in range(count):
        target = total * (i / denom)
        acc = 0.0
        pt = verts[-1]
        for a, b, d in segs:
            if acc + d >= target or d <= 1e-9:
                frac = 0.0 if d <= 1e-9 else max(0.0, min(1.0, (target - acc) / d))
                pt = (a[0] + (b[0] - a[0]) * frac, a[1] + (b[1] - a[1]) * frac)
                break
            acc += d
        out.append(pt)
    return out


def generate_point_layout(spec: PointLayoutSpec) -> list[tuple[float, float]]:
    """Generate planar 2D points for line, arc, circle, grid, polyline, or polygon."""
    n = max(1, int(spec.count))
    sx, sy = spec.start
    ex, ey = spec.end
    if spec.shape == "line":
        if n == 1:
            return [(0.5 * (sx + ex), 0.5 * (sy + ey))]
        return [(sx + (ex - sx) * (i / (n - 1)), sy + (ey - sy) * (i / (n - 1))) for i in range(n)]
    if spec.shape in ("circle", "arc"):
        rad = max(1.0, float(spec.radius))
        sweep = 360.0 if spec.shape == "circle" else float(spec.sweep_deg)
        closed = spec.shape == "circle" or abs(sweep) >= 359.5
        denom = float(n if closed else max(1, n - 1))
        a0 = math.radians(spec.start_angle_deg)
        da = math.radians(sweep)
        return [
            (sx + rad * math.cos(a0 + da * (i / denom)), sy + rad * math.sin(a0 + da * (i / denom))) for i in range(n)
        ]
    if spec.shape == "grid":
        rows = max(1, min(n, int(spec.rows)))
        cols = max(1, math.ceil(n / rows))
        pts: list[tuple[float, float]] = []
        for r in range(rows):
            fy = 0.5 if rows == 1 else r / (rows - 1)
            for c in range(cols):
                if len(pts) >= n:
                    return pts
                fx = 0.5 if cols == 1 else c / (cols - 1)
                pts.append((sx + (ex - sx) * fx, sy + (ey - sy) * fy))
        return pts
    if spec.shape == "polygon":
        sides = max(3, int(spec.sides))
        rad = max(1.0, float(spec.radius))
        verts = [
            (
                sx + rad * math.cos(2.0 * math.pi * k / sides - math.pi / 2.0),
                sy + rad * math.sin(2.0 * math.pi * k / sides - math.pi / 2.0),
            )
            for k in range(sides)
        ]
        return _resample_poly(verts, n, closed=True)
    verts_poly = list(spec.polyline_points) if len(spec.polyline_points) >= 2 else [(sx, sy), (ex, ey)]
    return _resample_poly(verts_poly, n, closed=False)


__all__ = [
    "GRID_BASE_STEP",
    "MAX_VIEW_SCALE",
    "MIN_VIEW_SCALE",
    "AlignMode",
    "Camera2D",
    "DistributeAxis",
    "FixtureTelemetry",
    "FloorplanOverlay",
    "MirrorAxis",
    "PointLayoutShape",
    "PointLayoutSpec",
    "SelectionTool",
    "_point_to_segment_distance",
    "generate_point_layout",
    "grid_step_for",
    "point_in_polygon",
    "snap_to_step",
]
