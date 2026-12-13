"""Orbits for five built-in worlds and one custom scene in WB3D’s Y-up space."""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Final

from .world_layout import WorldPoint

_Y: Final = 150.0
_ORBIT: Final = 30.0
_RADIUS: Final = 6.1
_FOV: Final = 0.77
_OVERVIEW_PITCH: Final = 0.58
_CENTERS: Final = tuple(
    (_ORBIT * math.sin(i * math.tau / 6), _Y, _ORBIT * math.cos(i * math.tau / 6)) for i in range(6)
)


def orbit_centers() -> tuple[WorldPoint, ...]:
    """World order begins at +Z and advances toward +X."""
    return _CENTERS


def _frame_distance(aspect: float, pitch: float, height: float, radius: float, hud_fraction: float) -> float:
    # Keep each sphere a full radius inside the four inclined frustum planes.
    # Maximise over the continuous orbit, not just the six current bearings,
    # so a rotation never pumps the camera in and out on narrow screens.
    sp, cp = math.sin(pitch), math.cos(pitch)
    tangent = math.tan(_FOV / 2)
    side = 1 / (0.93 * tangent * aspect)
    top = 1 / (0.93 * tangent)
    bottom = 1 / ((1 - 2 * hud_fraction) * tangent)
    return height * sp + max(
        radius * math.hypot(cp, side) + _RADIUS * math.hypot(1, side),
        radius * abs(cp - sp * top) + height * cp * top + _RADIUS * math.hypot(1, top),
        radius * abs(cp + sp * bottom) - height * cp * bottom + _RADIUS * math.hypot(1, bottom),
    )


def orbit_pose(
    yaw: float, aspect: float, zoom: float = 0.0, pitch: float = _OVERVIEW_PITCH, *, hud_fraction: float = 0.15
) -> dict[str, Any]:
    """Build a perspective CameraPose. Yaw and pitch are in radians, aspect is width / height.

    A yaw of i * tau / 6 faces world i. Zoom moves continuously from the full
    system to the point on the orbit at the given bearing. Pass the height of
    the lower controls divided by the viewport height to reserve up to 49.5%.
    """
    if not all(math.isfinite(v) for v in (yaw, aspect, zoom, pitch, hud_fraction)) or aspect <= 0:
        raise ValueError("相机参数必须为有限值，画面宽高比必须大于零")
    aspect = max(0.05, aspect)
    zoom = min(1.0, max(0.0, zoom))
    hud_fraction = min(0.495, max(0.15, hud_fraction))
    compact = max(0.0, (hud_fraction - 0.36) / (0.5 - 0.36))
    # Keep all six silhouettes separate in overview. Only the selected
    # world needs to stay in frame as the camera approaches it.
    min_pitch = (_OVERVIEW_PITCH + 0.06 * compact) * (1 - zoom) + 0.15 * zoom
    pitch = min(1.45, max(min_pitch, pitch))
    if abs(yaw) > 1000:
        yaw = math.remainder(yaw, math.tau)
    normal = min(hud_fraction, 0.36)
    high = 12.8 + 16 * (normal - 0.15)
    low = 3.0 + 9 * max(0.0, normal - 0.18)
    if compact:
        # The two-row controls on a 640x360 surface occupy almost half its
        # height. Move the lowest tangent towards the optical axis rather
        # than pulling the camera to infinity as the usable bottom FOV shrinks.
        edge = _RADIUS / math.cos(pitch)
        high += compact * (_ORBIT * math.tan(pitch) + edge - high)
        low += compact * (edge - low)
    overview = max(94.0, _frame_distance(aspect, pitch, high, _ORBIT, hud_fraction))
    close = max(44.0, _frame_distance(aspect, pitch, low, 0.0, max(0.18, hud_fraction)))
    radius = _ORBIT * zoom
    return {
        "target": (radius * math.sin(yaw), _Y - high * (1 - zoom) - low * zoom, radius * math.cos(yaw)),
        "distance": overview * (1 - zoom) + close * zoom,
        "yaw": yaw,
        "pitch": pitch,
        "roll": 0.0,
        "fov_deg": math.degrees(_FOV),
        "ortho": False,
    }


def _first_hit(
    side: float, up: float, depth: float, right: float, rise: float, near: float, far: float
) -> float | None:
    """Intersect a sphere in camera space. The ray parameter is forward depth."""
    norm_sq = 1 + right * right + rise * rise
    middle = (side * right + up * rise + depth) / norm_sq
    offset = math.hypot(side - right * middle, up - rise * middle, depth - middle)
    if offset > _RADIUS:
        return None
    half = math.sqrt((_RADIUS - offset) * (_RADIUS + offset) / norm_sq)
    hit = middle - half if middle - half >= near else middle + half
    return hit if near <= hit <= far else None


def pick_orbit(pose: Mapping[str, Any], x: float, y: float, w: float, h: float) -> int | None:
    """Hit the nearest visible world. Use top-left coordinates in the same units as w/h.

    Accept the camera command, decoded WB3D pose or QueryInspect camera fields.
    Unavailable or invalid views produce no selection.
    """
    try:
        tx, ty, tz = (float(v) for v in pose["target"])
        distance = float(pose["distance"])
        yaw = float(pose["yaw"] if "yaw" in pose else pose["yaw_radians"])
        pitch = float(pose["pitch"] if "pitch" in pose else pose["pitch_radians"])
        roll = float(pose.get("roll", pose.get("roll_radians", 0.0)))
        fov = math.radians(float(pose["fov_deg"])) if "fov_deg" in pose else float(pose["vertical_fov_radians"])
        near = float(pose.get("near_plane", 0.05))
        far = float(pose.get("far_plane", 4000.0))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if not all(math.isfinite(v) for v in (tx, ty, tz, distance, yaw, pitch, roll, fov, near, far, x, y, w, h)):
        return None
    if not (0 <= x < w and 0 <= y < h and distance > 0 and 0 < fov < math.pi and 0 < near < far):
        return None

    # Same right/up basis and top-left NDC as CameraState::view_matrix and
    # projection_matrix. Work in camera space to avoid building inverse matrices.
    sy, cy = math.sin(yaw), math.cos(yaw)
    sp, cp = math.sin(pitch), math.cos(pitch)
    sr, cr = math.sin(roll), math.cos(roll)
    u = (2 * x / w - 1) * max(0.05, w / h)
    v = 1 - 2 * y / h
    extent = math.tan(fov / 2)
    ortho = bool(pose.get("ortho", False))
    if ortho:
        extent, near = max(0.35, distance * extent), -500.0
    right, rise = extent * (u * cr - v * sr), extent * (u * sr + v * cr)
    origin_x, origin_y = 0.0, 0.0
    if ortho:
        origin_x, origin_y = right, rise
        right, rise = 0.0, 0.0
    best = max(far, 5 * distance)
    selected = None
    for i, (cx, cy_world, cz) in enumerate(_CENTERS):
        dx, dy, dz = cx - tx, cy_world - ty, cz - tz
        radial = dx * sy + dz * cy
        side = dx * cy - dz * sy - origin_x
        up = dy * cp - radial * sp - origin_y
        depth = distance - radial * cp - dy * sp
        hit = _first_hit(side, up, depth, right, rise, near, best)
        if hit is not None:
            best, selected = hit, i
    return selected
