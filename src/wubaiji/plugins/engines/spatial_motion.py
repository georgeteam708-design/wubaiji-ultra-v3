"""Headless Boat Oarsmen 2D/3D spatial choreography, 9 formations, rails & SecondOrderDynamics.

Zero Qt imports, zero global mutable singletons, SciPy/NumPy clean-room algorithms.
Single source of truth for `SecondOrderDynamics` and `OneEuroFilter`.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Final, Literal

import numpy as np

from wubaiji.ports.services import SpatialPoseOverride

Vec3 = tuple[float, float, float]
_TWO_PI: Final[float] = 2.0 * math.pi
_EPS: Final[float] = 1e-9
_SVG_TOKEN_RE: Final[re.Pattern[str]] = re.compile(r"[MmLlHhVvCcQqZz]|[-+]?(?:\d*\.\d+|\d+)(?:[eE][-+]?\d+)?")

FORMATION_GENERATORS: Final[tuple[str, ...]] = (
    "butterfly",
    "circle_formation",
    "line",
    "matrix",
    "polygon",
    "rose_curve",
    "star",
    "svg_path",
    "text_outline",
)

FormationKind = Literal[
    "butterfly",
    "circle_formation",
    "line",
    "matrix",
    "polygon",
    "rose_curve",
    "star",
    "svg_path",
    "text_outline",
]


class InversionMode(StrEnum):
    """Intra-group path response rule (`M`-key choreography)."""

    RIGID = "rigid"
    MIRROR_LR = "mirror_lr"
    MIRROR_FB = "mirror_fb"
    ODD_EVEN = "odd_even"
    PING_PONG = "ping_pong"


INVERSION_MODES: Final[tuple[str, ...]] = tuple(m.value for m in InversionMode)


class TransitionStyle(StrEnum):
    """Path shape used when transitioning between formations."""

    ARC = "arc"
    VORTEX = "vortex"
    CANON = "canon"


TRANSITION_STYLES: Final[tuple[str, ...]] = tuple(s.value for s in TransitionStyle)


class MotionQualityPreset(StrEnum):
    """Aerial / stage motion dynamics presets."""

    AERIAL = "aerial"
    CINEMATIC = "cinematic"
    SNAPPY = "snappy"
    FLOATY = "floaty"
    LINEAR = "linear"


QUALITY_DYNAMICS_PARAMS: Final[dict[MotionQualityPreset, dict[str, float]]] = {
    MotionQualityPreset.AERIAL: {
        "f": 2.4,
        "zeta": 0.88,
        "r": 0.15,
        "max_speed": 12.0,
        "max_lat_accel": 6.5,
        "max_tan_accel": 9.0,
    },
    MotionQualityPreset.CINEMATIC: {
        "f": 1.6,
        "zeta": 0.95,
        "r": 0.0,
        "max_speed": 8.0,
        "max_lat_accel": 4.0,
        "max_tan_accel": 5.5,
    },
    MotionQualityPreset.SNAPPY: {
        "f": 4.2,
        "zeta": 0.78,
        "r": 0.65,
        "max_speed": 18.0,
        "max_lat_accel": 12.0,
        "max_tan_accel": 16.0,
    },
    MotionQualityPreset.FLOATY: {
        "f": 1.1,
        "zeta": 0.68,
        "r": -0.2,
        "max_speed": 6.0,
        "max_lat_accel": 3.0,
        "max_tan_accel": 4.0,
    },
    MotionQualityPreset.LINEAR: {
        "f": 12.0,
        "zeta": 1.0,
        "r": 0.0,
        "max_speed": 100.0,
        "max_lat_accel": 1000.0,
        "max_tan_accel": 1000.0,
    },
}

QUALITY_PRESETS: Final[dict[str, dict[str, float]]] = {
    preset.value: cfg for preset, cfg in QUALITY_DYNAMICS_PARAMS.items()
}


@dataclass(frozen=True, slots=True)
class SpatialChoreographyPose:
    """Fixture-ID keyed pose override (convertible to `SpatialPoseOverride`)."""

    fixture_id: str
    x: float
    y: float
    z: float
    yaw_deg: float = 0.0
    valid: bool = True

    def to_port_override(self, fixture_index: int) -> SpatialPoseOverride:
        return SpatialPoseOverride(
            fixture_index=fixture_index,
            x=self.x,
            y=self.y,
            z=self.z,
            yaw_rad=math.radians(self.yaw_deg),
        )


def parse_inversion_mode(value: InversionMode | str | None) -> InversionMode:
    if isinstance(value, InversionMode):
        return value
    raw = str(value or "").strip().lower()
    for mode in InversionMode:
        if mode.value == raw:
            return mode
    return InversionMode.RIGID


def parse_transition_style(value: TransitionStyle | str | None) -> TransitionStyle:
    if isinstance(value, TransitionStyle):
        return value
    raw = str(value or "").strip().lower()
    for style in TransitionStyle:
        if style.value == raw:
            return style
    return TransitionStyle.ARC


# ---------------------------------------------------------------------------
# Filters & SecondOrderDynamics (Single Source of Truth)
# ---------------------------------------------------------------------------


def _lowpass_alpha(dt: float, cutoff_hz: float) -> float:
    tau = 1.0 / (_TWO_PI * max(cutoff_hz, 1e-6))
    return 1.0 / (1.0 + tau / max(dt, 1e-6))


class OneEuroFilter:
    """Clean-room 1 Euro adaptive low-pass filter for N-D pose trajectories."""

    def __init__(self, *, min_cutoff: float = 1.2, beta: float = 0.04, d_cutoff: float = 1.0) -> None:
        self.min_cutoff = float(min_cutoff)
        self.beta = float(beta)
        self.d_cutoff = float(d_cutoff)
        self._x_prev: np.ndarray | None = None
        self._dx_prev: np.ndarray | None = None

    def reset(self) -> None:
        self._x_prev = None
        self._dx_prev = None

    def filter(self, value: Sequence[float] | np.ndarray, dt: float) -> np.ndarray:
        x = np.asarray(value, dtype=np.float64)
        if not bool(np.all(np.isfinite(x))):
            if self._x_prev is not None and self._x_prev.shape == x.shape:
                return self._x_prev.copy()
            return np.zeros_like(x)
        if self._x_prev is None or self._dx_prev is None or self._x_prev.shape != x.shape:
            self._x_prev = x.copy()
            self._dx_prev = np.zeros_like(x)
            return x.copy()
        if not math.isfinite(dt) or dt <= 0.0:
            return self._x_prev.copy()
        step = float(dt)
        dx = (x - self._x_prev) / step
        a_d = _lowpass_alpha(step, self.d_cutoff)
        dx_hat = a_d * dx + (1.0 - a_d) * self._dx_prev
        speed = float(np.linalg.norm(dx_hat))
        cutoff = self.min_cutoff + self.beta * speed
        a_x = _lowpass_alpha(step, cutoff)
        x_hat = a_x * x + (1.0 - a_x) * self._x_prev
        self._x_prev = x_hat
        self._dx_prev = dx_hat
        return x_hat.copy()


class SecondOrderDynamics:
    """Vectorized procedural second-order spring damper (f, zeta, r) with pole clamping."""

    def __init__(
        self,
        initial: Sequence[float] | Sequence[Vec3] | np.ndarray = (),
        *,
        f: float = 2.4,
        zeta: float = 0.88,
        r: float = 0.15,
    ) -> None:
        x0 = np.asarray(initial, dtype=np.float64)
        self._xp = x0.copy()
        self._y = x0.copy()
        self._yd = np.zeros_like(x0)
        self.k1 = 0.0
        self.k2 = 0.0
        self.k3 = 0.0
        self.set_params(f=f, zeta=zeta, r=r)

    @classmethod
    def from_preset(
        cls,
        initial: Sequence[float] | Sequence[Vec3] | np.ndarray,
        preset: MotionQualityPreset | str = MotionQualityPreset.AERIAL,
    ) -> SecondOrderDynamics:
        try:
            key = (
                preset if isinstance(preset, MotionQualityPreset) else MotionQualityPreset(str(preset).strip().lower())
            )
        except ValueError:
            key = MotionQualityPreset.AERIAL
        cfg = QUALITY_DYNAMICS_PARAMS[key]
        return cls(initial, f=cfg["f"], zeta=cfg["zeta"], r=cfg["r"])

    def set_params(self, *, f: float, zeta: float, r: float) -> None:
        freq = max(float(f), 0.05)
        damp = max(float(zeta), 0.05)
        resp = float(r)
        omega = _TWO_PI * freq
        self.k1 = damp / (math.pi * freq)
        self.k2 = 1.0 / (omega * omega)
        self.k3 = resp * damp / omega

    def reset(self, value: Sequence[float] | Sequence[Vec3] | np.ndarray) -> None:
        arr = np.asarray(value, dtype=np.float64)
        self._xp = arr.copy()
        self._y = arr.copy()
        self._yd = np.zeros_like(arr)

    @property
    def position(self) -> np.ndarray:
        return self._y.copy()

    @property
    def velocity(self) -> np.ndarray:
        return self._yd.copy()

    def update(
        self,
        dt: float,
        target: Sequence[float] | Sequence[Vec3] | np.ndarray,
        *,
        target_velocity: np.ndarray | None = None,
    ) -> np.ndarray:
        x = np.asarray(target, dtype=np.float64)
        if not bool(np.all(np.isfinite(x))):
            return self._y.copy() if x.shape == self._y.shape else np.zeros_like(x)
        if x.shape != self._y.shape:
            self.reset(x)
            return self._y.copy()
        if not math.isfinite(dt) or dt <= 0.0:
            return self._y.copy()
        step = float(dt)
        if target_velocity is None:
            xd = (x - self._xp) / step
        else:
            xd = np.asarray(target_velocity, dtype=np.float64)
            if xd.shape != x.shape or not bool(np.all(np.isfinite(xd))):
                return self._y.copy()
        self._xp = x.copy()
        k2_stable = max(self.k2, step * step * 0.5 + step * self.k1 * 0.5, step * self.k1)
        y_next = self._y + step * self._yd
        accel = (x + self.k3 * xd - y_next - self.k1 * self._yd) / k2_stable
        yd_next = self._yd + step * accel
        if not bool(np.all(np.isfinite(y_next))) or not bool(np.all(np.isfinite(yd_next))):
            return self._y.copy()
        self._y = y_next
        self._yd = yd_next
        return self._y.copy()


@dataclass(frozen=True, slots=True)
class CurvatureSpeedProfile:
    """TOPPRA-style curvature-clamped timing table over a polyline."""

    arc_lengths: np.ndarray
    curvatures: np.ndarray
    speeds: np.ndarray
    times: np.ndarray
    total_length: float
    total_time: float

    def normalized_arc_at(self, u_time: float) -> float:
        if self.total_length <= _EPS or self.total_time <= _EPS or self.times.size < 2:
            return max(0.0, min(1.0, float(u_time)))
        t_query = max(0.0, min(1.0, float(u_time))) * self.total_time
        return max(0.0, min(1.0, float(np.interp(t_query, self.times, self.arc_lengths)) / self.total_length))


def compute_curvature_speed_profile(
    points: Sequence[Vec3] | np.ndarray,
    *,
    max_speed: float = 12.0,
    max_lat_accel: float = 6.5,
    max_tan_accel: float = 9.0,
    closed: bool = False,
) -> CurvatureSpeedProfile:
    pts = np.asarray(points, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[0] < 2:
        z = np.zeros(max(1, pts.shape[0] if pts.ndim == 2 else 1), dtype=np.float64)
        return CurvatureSpeedProfile(z, z, np.ones_like(z), z, 0.0, 0.0)
    if pts.shape[1] == 2:
        pts = np.column_stack([pts, np.zeros(pts.shape[0], dtype=np.float64)])
    diffs = np.diff(pts, axis=0)
    ds = np.linalg.norm(diffs, axis=1)
    arc = np.concatenate([[0.0], np.cumsum(ds)])
    n = pts.shape[0]
    kappa = np.zeros(n, dtype=np.float64)
    for i in range(n):
        if not closed and (i == 0 or i == n - 1):
            continue
        v1 = pts[i] - pts[(i - 1) % n]
        v2 = pts[(i + 1) % n] - pts[i]
        v3 = pts[(i + 1) % n] - pts[(i - 1) % n]
        denom = float(np.linalg.norm(v1) * np.linalg.norm(v2) * np.linalg.norm(v3))
        if denom > _EPS:
            kappa[i] = (2.0 * float(np.linalg.norm(np.cross(v1, v2)))) / denom
    v = np.minimum(float(max_speed), np.sqrt(float(max_lat_accel) / np.maximum(kappa, 1e-6))).copy()
    if not closed and v.size >= 2:
        v[0] = min(v[0], max(0.25, 0.25 * float(v[0])))
        v[-1] = min(v[-1], max(0.25, 0.25 * float(v[-1])))
    accel2 = 2.0 * max(float(max_tan_accel), 0.1)
    for i in range(ds.size):
        v[i + 1] = min(v[i + 1], math.sqrt(v[i] * v[i] + accel2 * ds[i]))
    for i in range(ds.size - 1, -1, -1):
        v[i] = min(v[i], math.sqrt(v[i + 1] * v[i + 1] + accel2 * ds[i]))
    speeds = np.maximum(v, 0.1)
    dt_seg = np.where(ds > _EPS, 2.0 * ds / np.maximum(speeds[:-1] + speeds[1:], 1e-6), 0.0)
    times = np.concatenate([[0.0], np.cumsum(dt_seg)])
    return CurvatureSpeedProfile(arc, kappa, speeds, times, float(arc[-1]), float(times[-1]))


def compute_mograph_delays(count: int, *, delay_spread: float = 0.15, leader_index: int = 0) -> list[float]:
    n = max(0, count)
    if n <= 1:
        return [0.0] * n
    spread = max(0.0, min(0.40, float(delay_spread)))
    leader = max(0, min(n - 1, leader_index))
    max_dist = max(leader, n - 1 - leader, 1)
    return [spread * (abs(i - leader) / float(max_dist)) for i in range(n)]


def evaluate_delayed_progress(base_u: float, delays: Sequence[float], *, loop: bool = False) -> list[float]:
    u = float(base_u)
    if loop:
        return [(u - d) % 1.0 for d in delays]
    return [max(0.0, min(1.0, (u - d) / max(1e-4, 1.0 - d))) for d in delays]


# ---------------------------------------------------------------------------
# Polyline / Rail Operations & Inversion / Flow Advection
# ---------------------------------------------------------------------------


def _dist3(a: Sequence[float], b: Sequence[float]) -> float:
    return math.sqrt((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2 + (b[2] - a[2]) ** 2)


def sample_polyline_at(points: Sequence[Vec3], u: float, *, closed: bool = False) -> tuple[Vec3, float]:
    n = len(points)
    if n == 0:
        return (0.0, 0.0, 0.0), 0.0
    if n == 1:
        p0 = points[0]
        return (float(p0[0]), float(p0[1]), float(p0[2])), 0.0
    pts = [*points, *([points[0]] if closed and _dist3(points[0], points[-1]) > _EPS else [])]
    cum = [0.0]
    for i in range(1, len(pts)):
        cum.append(cum[-1] + _dist3(pts[i - 1], pts[i]))
    total = cum[-1]
    if total <= _EPS:
        return (float(pts[0][0]), float(pts[0][1]), float(pts[0][2])), 0.0
    s = ((float(u) % 1.0) if closed else max(0.0, min(1.0, float(u)))) * total
    lo, hi = 0, len(cum) - 2
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if cum[mid] <= s:
            lo = mid
        else:
            hi = mid - 1
    seg_len = max(cum[lo + 1] - cum[lo], _EPS)
    frac = max(0.0, min(1.0, (s - cum[lo]) / seg_len))
    a, b = pts[lo], pts[lo + 1]
    pos = (a[0] + (b[0] - a[0]) * frac, a[1] + (b[1] - a[1]) * frac, a[2] + (b[2] - a[2]) * frac)
    yaw_deg = math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
    return pos, yaw_deg


# ---------------------------------------------------------------------------
# 9 Parametric Formations + Anti-Crossing Assignment
# ---------------------------------------------------------------------------


def generate_line(
    start: tuple[float, float],
    end: tuple[float, float],
    count: int,
    *,
    z: float = 0.0,
) -> list[Vec3]:
    n = max(0, count)
    if n == 0:
        return []
    if n == 1:
        return [(0.5 * (start[0] + end[0]), 0.5 * (start[1] + end[1]), float(z))]
    return [
        (
            start[0] + (end[0] - start[0]) * (i / float(n - 1)),
            start[1] + (end[1] - start[1]) * (i / float(n - 1)),
            float(z),
        )
        for i in range(n)
    ]


def generate_matrix(
    origin: tuple[float, float],
    end: tuple[float, float],
    count: int,
    *,
    rows: int = 2,
    row_spacing: float = 0.0,
    bend_angle_deg: float = 0.0,
    z: float = 0.0,
) -> list[Vec3]:
    n = max(0, count)
    if n == 0:
        return []
    r_cnt = max(1, min(n, rows))
    cols = max(1, math.ceil(n / float(r_cnt)))
    dx, dy = end[0] - origin[0], end[1] - origin[1]
    width = max(math.hypot(dx, dy), 1e-3)
    ux, uy = dx / width, dy / width
    nx, ny = -uy, ux
    spacing = float(row_spacing) if abs(row_spacing) > _EPS else (width / max(cols - 1, 1))
    pts: list[Vec3] = []
    if abs(bend_angle_deg) > 1.0:
        bend_rad = math.radians(max(-350.0, min(350.0, float(bend_angle_deg))))
        radius = width / max(abs(bend_rad), 1e-4)
        mid_x, mid_y = 0.5 * (origin[0] + end[0]), 0.5 * (origin[1] + end[1])
        base_ang = math.atan2(dy, dx)
        sign = 1.0 if bend_rad >= 0.0 else -1.0
        cx = mid_x - sign * math.sin(base_ang) * radius
        cy = mid_y + sign * math.cos(base_ang) * radius
        c_ang = math.atan2(mid_y - cy, mid_x - cx)
        for r in range(r_cnt):
            rad = max(0.1, radius + (r - 0.5 * (r_cnt - 1)) * spacing)
            for c in range(cols):
                if len(pts) >= n:
                    return pts
                frac = 0.0 if cols == 1 else (c / float(cols - 1)) - 0.5
                ang = c_ang + frac * bend_rad
                pts.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang), float(z)))
        return pts
    for r in range(r_cnt):
        row_off = (r - 0.5 * (r_cnt - 1)) * spacing
        for c in range(cols):
            if len(pts) >= n:
                return pts
            t = 0.5 if cols == 1 else c / float(cols - 1)
            pts.append(
                (origin[0] + ux * (t * width) + nx * row_off, origin[1] + uy * (t * width) + ny * row_off, float(z))
            )
    return pts


def generate_circle_formation(
    center: tuple[float, float],
    radius: float,
    count: int,
    *,
    rings: int = 1,
    arc_deg: float = 360.0,
    start_angle_deg: float = 0.0,
    spiral_turns: float = 0.0,
    clockwise: bool = False,
    z: float = 0.0,
) -> list[Vec3]:
    n = max(0, count)
    if n == 0:
        return []
    r_max = max(0.05, float(radius))
    direction = -1.0 if clockwise else 1.0
    start_rad = math.radians(float(start_angle_deg))
    if abs(spiral_turns) > _EPS:
        return [
            (
                center[0]
                + r_max
                * math.sqrt((i + 1) / float(n))
                * math.cos(start_rad + spiral_turns * direction * _TWO_PI * ((i + 1) / float(n))),
                center[1]
                + r_max
                * math.sqrt((i + 1) / float(n))
                * math.sin(start_rad + spiral_turns * direction * _TWO_PI * ((i + 1) / float(n))),
                float(z),
            )
            for i in range(n)
        ]
    ring_cnt = max(1, min(n, rings))
    arc_rad = math.radians(max(5.0, min(360.0, float(arc_deg))))
    closed = abs(arc_deg) >= 359.5
    weights = [ri + 1 for ri in range(ring_cnt)]
    counts = [max(1, round(n * (w / sum(weights)))) for w in weights]
    while sum(counts) > n:
        counts[max(range(ring_cnt), key=lambda i: counts[i])] -= 1
    while sum(counts) < n:
        counts[-1] += 1
    pts: list[Vec3] = []
    for ri, k in enumerate(counts):
        rad = r_max * ((ri + 1) / float(ring_cnt))
        denom = float(k) if closed else float(max(1, k - 1))
        for j in range(k):
            ang = start_rad + direction * arc_rad * (j / denom)
            pts.append((center[0] + rad * math.cos(ang), center[1] + rad * math.sin(ang), float(z)))
    return pts


def generate_polygon(
    corner_a: tuple[float, float],
    corner_b: tuple[float, float],
    count: int,
    *,
    sides: int = 4,
    solid: bool = False,
    square: bool = False,
    z: float = 0.0,
) -> list[Vec3]:
    n = max(0, count)
    if n == 0:
        return []
    cx = 0.5 * (corner_a[0] + corner_b[0])
    cy = 0.5 * (corner_a[1] + corner_b[1])
    hw = max(0.05, 0.5 * abs(corner_b[0] - corner_a[0]))
    hh = max(0.05, 0.5 * abs(corner_b[1] - corner_a[1]))
    if square:
        hw = hh = max(hw, hh)
    if solid and sides == 4:
        aspect = max(0.2, min(5.0, hw / max(hh, _EPS)))
        cols = max(1, round(math.sqrt(n * aspect)))
        rows = max(1, math.ceil(n / float(cols)))
        out: list[Vec3] = []
        for r in range(rows):
            fy = 0.0 if rows == 1 else (2.0 * r / float(rows - 1) - 1.0)
            for c in range(cols):
                if len(out) >= n:
                    return out
                fx = 0.0 if cols == 1 else (2.0 * c / float(cols - 1) - 1.0)
                out.append((cx + fx * hw, cy + fy * hh, float(z)))
        return out
    s_cnt = max(3, sides)
    if s_cnt == 4:
        verts: list[Vec3] = [
            (cx - hw, cy - hh, float(z)),
            (cx + hw, cy - hh, float(z)),
            (cx + hw, cy + hh, float(z)),
            (cx - hw, cy + hh, float(z)),
        ]
    else:
        rad = max(hw, hh)
        verts = [
            (
                cx + rad * math.cos(_TWO_PI * i / s_cnt - math.pi / 2.0),
                cy + rad * math.sin(_TWO_PI * i / s_cnt - math.pi / 2.0),
                float(z),
            )
            for i in range(s_cnt)
        ]
    return [sample_polyline_at(verts, i / float(n), closed=True)[0] for i in range(n)]


def generate_rose_curve(
    center: tuple[float, float], radius: float, count: int, *, petals: int = 5, z: float = 0.0
) -> list[Vec3]:
    n = max(0, count)
    k = max(2, petals)
    period = math.pi if (k % 2 == 1) else _TWO_PI
    return [
        (
            center[0]
            + float(radius) * math.cos(k * (period * i / float(max(1, n)))) * math.cos(period * i / float(max(1, n))),
            center[1]
            + float(radius) * math.cos(k * (period * i / float(max(1, n)))) * math.sin(period * i / float(max(1, n))),
            float(z),
        )
        for i in range(n)
    ]


def generate_star(
    center: tuple[float, float],
    radius: float,
    count: int,
    *,
    points: int = 5,
    inner_ratio: float = 0.42,
    z: float = 0.0,
) -> list[Vec3]:
    if count <= 0:
        return []
    tips = max(3, points)
    verts = [
        (
            center[0]
            + (float(radius) if i % 2 == 0 else float(radius) * float(inner_ratio))
            * math.cos((math.pi * i / tips) - math.pi / 2.0),
            center[1]
            + (float(radius) if i % 2 == 0 else float(radius) * float(inner_ratio))
            * math.sin((math.pi * i / tips) - math.pi / 2.0),
            float(z),
        )
        for i in range(tips * 2)
    ]
    return [sample_polyline_at(verts, i / float(count), closed=True)[0] for i in range(count)]


def generate_butterfly(center: tuple[float, float], radius: float, count: int, *, z: float = 0.0) -> list[Vec3]:
    n = max(0, count)
    scale = float(radius) / 3.5
    pts: list[Vec3] = []
    for i in range(n):
        t = (_TWO_PI * i) / float(max(1, n))
        r = math.exp(math.cos(t)) - 2.0 * math.cos(4.0 * t) + math.sin(t / 12.0) ** 5
        pts.append((center[0] + scale * r * math.sin(t), center[1] + scale * r * math.cos(t), float(z)))
    return pts


def _normalize_2d_points(
    raw: Sequence[tuple[float, float]], center: tuple[float, float], scale: float, z: float
) -> list[Vec3]:
    arr = np.asarray(raw, dtype=np.float64)
    min_xy = np.min(arr, axis=0)
    max_xy = np.max(arr, axis=0)
    mid = 0.5 * (min_xy + max_xy)
    span = max(float(np.max(max_xy - min_xy)), _EPS)
    norm = (arr - mid) / (0.5 * span) * float(scale)
    return [(float(p[0]) + center[0], float(p[1]) + center[1], float(z)) for p in norm]


def _parse_svg_floats(tokens: list[str], idx: int, count: int) -> list[float] | None:
    if idx + count > len(tokens):
        return None
    vals: list[float] = []
    for k in range(count):
        tok = tokens[idx + k]
        if tok.isalpha():
            return None
        try:
            v = float(tok)
        except ValueError:
            return None
        if not math.isfinite(v):
            return None
        vals.append(v)
    return vals


def sample_svg_path(
    d_string: str,
    count: int,
    *,
    center: tuple[float, float] = (0.0, 0.0),
    scale: float = 1.0,
    z: float = 0.0,
) -> list[Vec3]:
    n = max(0, count)
    if n == 0:
        return []
    tokens = _SVG_TOKEN_RE.findall(str(d_string or ""))
    poly: list[tuple[float, float]] = []
    cur, start = [0.0, 0.0], [0.0, 0.0]
    idx, cmd = 0, ""
    while idx < len(tokens):
        tok = tokens[idx]
        if tok.isalpha():
            cmd = tok
            idx += 1
            if cmd in {"Z", "z"}:
                poly.append((start[0], start[1]))
                cur = list(start)
            continue
        rel, up = cmd.islower(), cmd.upper()
        if up in {"M", "L"}:
            vals = _parse_svg_floats(tokens, idx, 2)
            if vals is None:
                idx += 1
                continue
            cur[0] = (cur[0] + vals[0]) if rel else vals[0]
            cur[1] = (cur[1] + vals[1]) if rel else vals[1]
            if up == "M":
                start = list(cur)
            poly.append((cur[0], cur[1]))
            idx += 2
            cmd = "l" if cmd == "m" else ("L" if cmd == "M" else cmd)
        elif up in {"H", "V"}:
            vals = _parse_svg_floats(tokens, idx, 1)
            if vals is None:
                idx += 1
                continue
            axis = 0 if up == "H" else 1
            cur[axis] = (cur[axis] + vals[0]) if rel else vals[0]
            poly.append((cur[0], cur[1]))
            idx += 1
        elif up == "C":
            vals = _parse_svg_floats(tokens, idx, 6)
            if vals is None:
                idx += 1
                continue
            x0, y0 = cur
            x1, y1 = (x0 + vals[0], y0 + vals[1]) if rel else (vals[0], vals[1])
            x2, y2 = (x0 + vals[2], y0 + vals[3]) if rel else (vals[2], vals[3])
            x3, y3 = (x0 + vals[4], y0 + vals[5]) if rel else (vals[4], vals[5])
            for step in range(1, 9):
                t = step / 8.0
                mt = 1.0 - t
                poly.append(
                    (
                        mt**3 * x0 + 3 * mt**2 * t * x1 + 3 * mt * t**2 * x2 + t**3 * x3,
                        mt**3 * y0 + 3 * mt**2 * t * y1 + 3 * mt * t**2 * y2 + t**3 * y3,
                    )
                )
            cur[0], cur[1] = x3, y3
            idx += 6
        elif up == "Q":
            vals = _parse_svg_floats(tokens, idx, 4)
            if vals is None:
                idx += 1
                continue
            x0, y0 = cur
            x1, y1 = (x0 + vals[0], y0 + vals[1]) if rel else (vals[0], vals[1])
            x2, y2 = (x0 + vals[2], y0 + vals[3]) if rel else (vals[2], vals[3])
            for step in range(1, 9):
                t = step / 8.0
                mt = 1.0 - t
                poly.append((mt * mt * x0 + 2 * mt * t * x1 + t * t * x2, mt * mt * y0 + 2 * mt * t * y1 + t * t * y2))
            cur[0], cur[1] = x2, y2
            idx += 4
        else:
            idx += 1
    if len(poly) < 2:
        rad = max(0.5, float(scale))
        return [
            (center[0] + rad * math.cos(_TWO_PI * i / n), center[1] + rad * math.sin(_TWO_PI * i / n), float(z))
            for i in range(n)
        ]
    centered = _normalize_2d_points(poly, center, scale, z)
    return [sample_polyline_at(centered, i / float(max(1, n - 1)), closed=False)[0] for i in range(n)]


def sample_text_outline(
    text: str,
    count: int,
    *,
    center: tuple[float, float] = (0.0, 0.0),
    scale: float = 4.0,
    z: float = 0.0,
) -> list[Vec3]:
    """Pure headless deterministic glyph outline sampler (zero Qt font dependency)."""
    n = max(0, count)
    clean = str(text or "").strip()
    if n == 0:
        return []
    if not clean:
        span = float(scale)
        return [(center[0] - span + (2.0 * span * i / max(1, n - 1)), center[1], float(z)) for i in range(n)]
    pts: list[tuple[float, float]] = []
    for idx, ch in enumerate(clean):
        ox = idx * 1.4
        code = ord(ch)
        for k in range(12):
            ang = (_TWO_PI * k) / 12.0 + (code % 7) * 0.15
            rx = 0.45 + 0.12 * math.cos((code % 5 + 2) * ang)
            ry = 0.65 + 0.12 * math.sin((code % 3 + 2) * ang)
            pts.append((ox + rx * math.cos(ang), ry * math.sin(ang)))
    centered = _normalize_2d_points(pts, center, scale, z)
    return [sample_polyline_at(centered, i / float(max(1, n - 1)), closed=False)[0] for i in range(n)]


def generate_formation(kind: str, count: int, **kwargs: Any) -> list[Vec3]:
    """Uniform dispatch table across all 9 Boat Oarsmen formation generators."""
    center = kwargs.get("center", (0.0, 0.0))
    radius = float(kwargs.get("radius", 3.0))
    has_center_or_radius = "center" in kwargs or "radius" in kwargs
    span_end = kwargs.get("span_end")
    line_start = kwargs.get(
        "start",
        (center[0] - radius, center[1]) if has_center_or_radius else (-2.0, 0.0),
    )
    line_end = span_end or kwargs.get(
        "end",
        (center[0] + radius, center[1]) if has_center_or_radius else (2.0, 0.0),
    )
    poly_a = kwargs.get(
        "corner_a",
        (center[0] - radius, center[1] - radius) if has_center_or_radius else (-2.0, -2.0),
    )
    poly_b = kwargs.get(
        "corner_b",
        (center[0] + radius, center[1] + radius) if has_center_or_radius else (2.0, 2.0),
    )
    z_val = float(kwargs.get("z", 0.0))
    matrix_origin = kwargs.get(
        "origin",
        line_start if has_center_or_radius or span_end is not None else (-2.0, -1.0),
    )
    matrix_end = span_end or kwargs.get(
        "end",
        (center[0] + radius, center[1]) if has_center_or_radius else (2.0, -1.0),
    )
    dispatch: dict[str, Callable[..., list[Vec3]]] = {
        "line": lambda c: generate_line(line_start, line_end, c, z=z_val),
        "matrix": lambda c: generate_matrix(
            matrix_origin,
            matrix_end,
            c,
            rows=int(kwargs.get("rows", 2)),
            z=z_val,
        ),
        "circle_formation": lambda c: generate_circle_formation(
            center,
            radius,
            c,
            rings=int(kwargs.get("rings", 1)),
            z=z_val,
        ),
        "polygon": lambda c: generate_polygon(
            poly_a,
            poly_b,
            c,
            sides=int(kwargs.get("sides", 4)),
            solid=bool(kwargs.get("solid", False)),
            z=z_val,
        ),
        "rose_curve": lambda c: generate_rose_curve(
            center,
            radius,
            c,
            petals=int(kwargs.get("petals", 5)),
            z=z_val,
        ),
        "star": lambda c: generate_star(
            center,
            radius,
            c,
            points=int(kwargs.get("points", kwargs.get("sides", 5))),
            z=z_val,
        ),
        "butterfly": lambda c: generate_butterfly(center, radius, c, z=z_val),
        "svg_path": lambda c: sample_svg_path(
            str(kwargs.get("d_string", kwargs.get("svg_d", "M -1 -1 L 1 -1 L 1 1 L -1 1 Z"))),
            c,
            center=center,
            scale=float(kwargs.get("scale", max(0.2, radius / 4.0) if "radius" in kwargs else 2.0)),
            z=z_val,
        ),
        "text_outline": lambda c: sample_text_outline(
            str(kwargs.get("text", "ULTRA")),
            c,
            center=center,
            scale=float(kwargs.get("scale", kwargs.get("height", max(1.0, radius) if "radius" in kwargs else 4.0))),
            z=z_val,
        ),
    }
    fn = dispatch.get(kind)
    if fn is None:
        raise KeyError(f"Unknown formation generator: {kind!r}")
    return fn(count)


def apply_inversion(targets: Sequence[Vec3], mode: InversionMode | str) -> list[Vec3]:
    """Apply intra-group spatial inversion (`rigid`, `mirror_lr`, `mirror_fb`, `odd_even`, `ping_pong`)."""
    inv_mode = parse_inversion_mode(mode)
    n = len(targets)
    if n == 0 or inv_mode == InversionMode.RIGID:
        return list(targets)
    if inv_mode == InversionMode.MIRROR_LR:
        cx = sum(p[0] for p in targets) / n
        return [(2.0 * cx - p[0], p[1], p[2]) for p in targets]
    if inv_mode == InversionMode.MIRROR_FB:
        cy = sum(p[1] for p in targets) / n
        return [(p[0], 2.0 * cy - p[1], p[2]) for p in targets]
    if inv_mode == InversionMode.ODD_EVEN:
        return [targets[i] for i in range(0, n, 2)] + [targets[i] for i in range(1, n, 2)]
    return list(reversed(targets))


def assign_anti_crossing(sources: Sequence[Vec3], targets: Sequence[Vec3]) -> list[int]:
    """Minimum-distance + 2-opt segment untangle assignment."""
    return assign_formation_targets(sources, targets, untangle=True)


def _segments_intersect(a1: Vec3, a2: Vec3, b1: Vec3, b2: Vec3) -> bool:
    def _ccw(p: Vec3, q: Vec3, r: Vec3) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    d1, d2 = _ccw(a1, a2, b1), _ccw(a1, a2, b2)
    d3, d4 = _ccw(b1, b2, a1), _ccw(b1, b2, a2)
    return (d1 * d2 < -_EPS) and (d3 * d4 < -_EPS)


def untangle_assignment(
    source_positions: Sequence[Vec3],
    target_positions: Sequence[Vec3],
    assignment: Sequence[int],
    *,
    max_passes: int = 12,
) -> list[int]:
    order = [int(x) for x in assignment]
    n = len(order)
    for _ in range(max(1, max_passes)):
        swapped = False
        for i in range(n):
            for j in range(i + 1, n):
                if _segments_intersect(
                    source_positions[i], target_positions[order[i]], source_positions[j], target_positions[order[j]]
                ):
                    order[i], order[j] = order[j], order[i]
                    swapped = True
        if not swapped:
            break
    return order


def assign_formation_targets(
    source_positions: Sequence[Vec3],
    target_positions: Sequence[Vec3],
    *,
    sparse_k: int = 32,
    untangle: bool = False,
) -> list[int]:
    n = min(len(source_positions), len(target_positions))
    if n == 0:
        return []
    from scipy.optimize import linear_sum_assignment

    src = np.asarray(source_positions[:n], dtype=np.float64)[:, :2]
    dst = np.asarray(target_positions[:n], dtype=np.float64)[:, :2]
    if n <= 256 or sparse_k >= n:
        diff = src[:, None, :] - dst[None, :, :]
        cost = np.sum(diff * diff, axis=2)
    else:
        from scipy.spatial import KDTree

        tree = KDTree(dst)
        k = min(n, max(8, sparse_k))
        dists, idxs = tree.query(src, k=k)
        cost = np.full((n, n), (float(np.max(dists)) + 1.0) ** 2 * 100.0, dtype=np.float64)
        cost[np.arange(n)[:, None], idxs] = dists * dists
    _, col_ind = linear_sum_assignment(cost)
    assignment = [int(c) for c in col_ind]
    if untangle and n >= 4:
        assignment = untangle_assignment(source_positions[:n], target_positions[:n], assignment)
    return assignment


def apply_intra_group_inversion(
    fixture_ids: Sequence[str],
    base_positions: dict[str, Vec3],
    rail_points: Sequence[Vec3],
    progress_u: float,
    *,
    mode: InversionMode | str = InversionMode.RIGID,
    delay_spread: float = 0.0,
    closed: bool = False,
) -> list[SpatialChoreographyPose]:
    inv_mode = parse_inversion_mode(mode)
    ids = [str(fid) for fid in fixture_ids]
    if not ids:
        return []
    coords = [base_positions.get(fid, (0.0, 0.0, 0.0)) for fid in ids]
    cx = sum(p[0] for p in coords) / len(coords)
    cy = sum(p[1] for p in coords) / len(coords)
    origin_pt, _ = sample_polyline_at(rail_points, 0.0, closed=closed)
    delays = compute_mograph_delays(len(ids), delay_spread=delay_spread)
    prog_list = evaluate_delayed_progress(progress_u, delays, loop=closed)
    out: list[SpatialChoreographyPose] = []
    for idx, fid in enumerate(ids):
        bx, by, bz = base_positions.get(fid, (0.0, 0.0, 0.0))
        if inv_mode == InversionMode.RIGID:
            inverted = False
        elif inv_mode == InversionMode.ODD_EVEN:
            inverted = (idx % 2) == 1
        elif inv_mode == InversionMode.MIRROR_LR:
            inverted = bx > cx + _EPS or (abs(bx - cx) <= _EPS and idx >= len(ids) // 2)
        elif inv_mode == InversionMode.MIRROR_FB:
            inverted = by > cy + _EPS or (abs(by - cy) <= _EPS and idx >= len(ids) // 2)
        else:
            inverted = idx >= len(ids) // 2
        u_eff = prog_list[idx]
        if inverted and inv_mode in {InversionMode.PING_PONG, InversionMode.ODD_EVEN}:
            u_eff = (1.0 - u_eff) % 1.0 if closed else max(0.0, min(1.0, 1.0 - u_eff))
        pt, yaw = sample_polyline_at(rail_points, u_eff, closed=closed)
        dx, dy, dz = pt[0] - origin_pt[0], pt[1] - origin_pt[1], pt[2] - origin_pt[2]
        if inverted and inv_mode == InversionMode.MIRROR_LR:
            dx, yaw = -dx, 180.0 - yaw
        elif inverted and inv_mode == InversionMode.MIRROR_FB:
            dy, yaw = -dy, -yaw
        elif inverted and inv_mode in {InversionMode.PING_PONG, InversionMode.ODD_EVEN}:
            yaw = (yaw + 180.0) % 360.0
        out.append(SpatialChoreographyPose(fid, bx + dx, by + dy, bz + dz, yaw, True))
    return out


def evaluate_formation_transition(
    fixture_ids: Sequence[str],
    source_map: dict[str, Vec3],
    target_map: dict[str, Vec3],
    progress_u: float,
    *,
    style: TransitionStyle | str = TransitionStyle.ARC,
    arc_bend: float = 0.25,
    canon_stagger: float = 0.20,
    vortex_turns: float = 0.35,
) -> list[SpatialChoreographyPose]:
    tr_style = parse_transition_style(style)
    ids = [str(fid) for fid in fixture_ids]
    if not ids:
        return []
    coords = [source_map.get(fid, (0.0, 0.0, 0.0)) for fid in ids]
    cx = sum(p[0] for p in coords) / len(coords)
    cy = sum(p[1] for p in coords) / len(coords)
    stagger = max(0.0, min(0.65, float(canon_stagger))) if tr_style == TransitionStyle.CANON else 0.0
    delays = compute_mograph_delays(len(ids), delay_spread=stagger)
    prog_list = evaluate_delayed_progress(max(0.0, min(1.0, float(progress_u))), delays, loop=False)
    out: list[SpatialChoreographyPose] = []
    for idx, fid in enumerate(ids):
        src = source_map.get(fid, (0.0, 0.0, 0.0))
        dst = target_map.get(fid, src)
        u = prog_list[idx]
        if tr_style == TransitionStyle.VORTEX:
            sx, sy = src[0] - cx, src[1] - cy
            dx, dy = dst[0] - cx, dst[1] - cy
            r0, r1 = math.hypot(sx, sy), math.hypot(dx, dy)
            a0, a1 = math.atan2(sy, sx), math.atan2(dy, dx)
            da = ((a1 - a0 + math.pi) % _TWO_PI) - math.pi
            ang = a0 + da * u + math.sin(math.pi * u) * (_TWO_PI * vortex_turns)
            rad = r0 + (r1 - r0) * u
            out.append(
                SpatialChoreographyPose(
                    fid,
                    cx + rad * math.cos(ang),
                    cy + rad * math.sin(ang),
                    src[2] + (dst[2] - src[2]) * u,
                    math.degrees(ang),
                    True,
                )
            )
        else:
            vx, vy = dst[0] - src[0], dst[1] - src[1]
            nx, ny = -vy, vx
            arc_h = 4.0 * u * (1.0 - u) * arc_bend
            tx = vx + nx * (4.0 * (1.0 - 2.0 * u) * arc_bend)
            ty = vy + ny * (4.0 * (1.0 - 2.0 * u) * arc_bend)
            out.append(
                SpatialChoreographyPose(
                    fid,
                    src[0] + vx * u + nx * arc_h,
                    src[1] + vy * u + ny * arc_h,
                    src[2] + (dst[2] - src[2]) * u,
                    math.degrees(math.atan2(ty, tx)),
                    True,
                )
            )
    return out


__all__: Final[list[str]] = [
    "FORMATION_GENERATORS",
    "INVERSION_MODES",
    "QUALITY_DYNAMICS_PARAMS",
    "QUALITY_PRESETS",
    "TRANSITION_STYLES",
    "CurvatureSpeedProfile",
    "FormationKind",
    "InversionMode",
    "MotionQualityPreset",
    "OneEuroFilter",
    "SecondOrderDynamics",
    "SpatialChoreographyPose",
    "SpatialPoseOverride",
    "TransitionStyle",
    "Vec3",
    "apply_intra_group_inversion",
    "apply_inversion",
    "assign_anti_crossing",
    "assign_formation_targets",
    "compute_curvature_speed_profile",
    "compute_mograph_delays",
    "evaluate_delayed_progress",
    "evaluate_formation_transition",
    "generate_butterfly",
    "generate_circle_formation",
    "generate_formation",
    "generate_line",
    "generate_matrix",
    "generate_polygon",
    "generate_rose_curve",
    "generate_star",
    "parse_inversion_mode",
    "parse_transition_style",
    "sample_polyline_at",
    "sample_svg_path",
    "sample_text_outline",
    "untangle_assignment",
]
