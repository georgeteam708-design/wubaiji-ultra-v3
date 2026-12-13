"""Test the WB3D camera and picking contract without rendering or issuing commands."""

from __future__ import annotations

import math
from itertools import combinations
from typing import Any

import pytest

from wubaiji.application.orbit_view import orbit_centers, orbit_pose, pick_orbit
from wubaiji.application.world_layout import WorldPoint
from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec

pytestmark = pytest.mark.unit
_RADIUS = 6.1


def _camera_space(pose: dict[str, Any], point: WorldPoint) -> WorldPoint:
    """Forward lookAtRH transform with positive distance down the optical axis."""
    yaw, pitch = pose["yaw"], pose["pitch"]
    sy, cy, sp, cp = math.sin(yaw), math.cos(yaw), math.sin(pitch), math.cos(pitch)
    back = (sy * cp, sp, cy * cp)
    eye = [p + k * pose["distance"] for p, k in zip(pose["target"], back, strict=True)]
    offset = [p - e for p, e in zip(point, eye, strict=True)]
    return (
        math.sumprod(offset, (cy, 0.0, -sy)),
        math.sumprod(offset, (-sy * sp, cp, -cy * sp)),
        -math.sumprod(offset, back),
    )


def _screen(pose: dict[str, Any], point: WorldPoint, w: int, h: int) -> tuple[float, float]:
    x, y, z = _camera_space(pose, point)
    scale = h / (2 * math.tan(math.radians(pose["fov_deg"]) / 2) * z)
    return w / 2 + scale * x, h / 2 - scale * y


def _check_silhouette(
    pose: dict[str, Any], point: WorldPoint, w: int, h: int, *, hud: int = 120, radius: float = _RADIUS
) -> float:
    x, y, z = _camera_space(pose, point)
    tangent = math.tan(math.radians(pose["fov_deg"]) / 2)
    # Extreme rays in each principal plane are tangents to the sphere.
    right = math.atan2(abs(x), z) + math.asin(radius / math.hypot(x, z))
    top = math.atan2(y, z) + math.asin(radius / math.hypot(y, z))
    bottom = math.atan2(-y, z) + math.asin(radius / math.hypot(y, z))
    assert math.tan(right) < tangent * w / h
    assert math.tan(top) < tangent
    assert h * (1 + math.tan(bottom) / tangent) / 2 <= h - hud + 1e-8
    return h * (math.tan(top) + math.tan(bottom)) / (2 * tangent)


def _check_clearance(pose: dict[str, Any]) -> None:
    # Each silhouette is a cone of rays. Comparing their half angles also
    # catches off-axis overlaps, where projections are no longer circles.
    centers = [_camera_space(pose, point) for point in orbit_centers()]
    for a, b in combinations(centers, 2):
        da, db = math.hypot(*a), math.hypot(*b)
        separation = math.acos(math.sumprod(a, b) / (da * db))
        assert separation > math.asin(_RADIUS / da) + math.asin(_RADIUS / db)


def test_orbit_order_initial_perspective_and_wb3d_roundtrip() -> None:
    centers = orbit_centers()
    assert len(centers) == 6
    for i, (x, y, z) in enumerate(centers):
        assert y == 150.0
        assert math.hypot(x, z) == pytest.approx(30)
        assert math.atan2(x, z) % math.tau == pytest.approx(i * math.tau / 6)
    pose = orbit_pose(0, 16 / 9)
    assert pose["target"] == pytest.approx((0, 137.2, 0))
    assert pose["distance"] == 94
    assert pose["pitch"] == 0.58
    assert math.radians(pose["fov_deg"]) == pytest.approx(0.77)
    encoded = Wb3dWireCodec.encode_cmd_set_camera(pose=pose)
    actual = Wb3dWireCodec.decode_envelope(encoded).data["pose"]
    assert not actual["ortho"]
    for key in ("yaw", "pitch", "roll", "fov_deg", "distance", "target"):
        assert actual[key] == pytest.approx(pose[key])
    for i, center in enumerate(centers):
        x, y = _screen(pose, center, 1920, 1080)
        assert pick_orbit(actual, x, y, 1920, 1080) == i
        assert pick_orbit(actual, x / 2, y / 2, 960, 540) == i


def test_foreground_world_occupies_twenty_to_twenty_five_percent_of_full_hd_height() -> None:
    w, h = 1920, 1080
    for degree in range(360):
        pose = orbit_pose(math.radians(degree), w / h)
        foreground = min(orbit_centers(), key=lambda c: _camera_space(pose, c)[2])
        # Both the nominal 5.5 m surface and its outer picking envelope fit.
        assert h * 0.20 <= _check_silhouette(pose, foreground, w, h, radius=5.5)
        assert _check_silhouette(pose, foreground, w, h) <= h * 0.25


@pytest.mark.parametrize(("w", "h"), [(2560, 1080), (1920, 1080), (960, 540), (800, 600), (720, 960), (640, 360)])
@pytest.mark.parametrize("pitch", [0.25, 0.58, 0.92, 1.45])
def test_entire_orbit_stays_clickable_and_above_controls(w: int, h: int, pitch: float) -> None:
    distances = set()
    hud = 137 if w >= 800 else 177
    # The six-world arrangement repeats after each 60-degree rotation.
    for degree in range(60):
        pose = orbit_pose(math.radians(degree), w / h, pitch=pitch, hud_fraction=hud / h)
        distances.add(pose["distance"])
        _check_clearance(pose)
        for i, center in enumerate(orbit_centers()):
            _check_silhouette(pose, center, w, h, hud=hud)
            x, y = _screen(pose, center, w, h)
            assert pick_orbit(pose, x, y, w, h) == i
    assert len(distances) == 1


def test_compact_home_keeps_selected_sphere_above_both_rows_during_approach() -> None:
    w, h, hud = 640, 360, 177
    center = orbit_centers()[0]
    for step in range(21):
        pose = orbit_pose(0, w / h, zoom=step / 20, pitch=0.34, hud_fraction=hud / h)
        _check_silhouette(pose, center, w, h, hud=hud)
        assert pick_orbit(pose, *_screen(pose, center, w, h), w, h) == 0


@pytest.mark.parametrize(("w", "h"), [(1920, 1080), (640, 360), (360, 800)])
def test_zoom_increases_apparent_size_without_losing_target(w: int, h: int) -> None:
    for i, center in enumerate(orbit_centers()):
        depth = math.inf
        for zoom in (0.0, 0.2, 0.5, 0.8, 1.0):
            pose = orbit_pose(i * math.tau / 6, w / h, zoom, hud_fraction=120 / h)
            _check_silhouette(pose, center, w, h)
            x, y = _screen(pose, center, w, h)
            assert x == pytest.approx(w / 2)
            assert pick_orbit(pose, x, y, w, h) == i
            next_depth = _camera_space(pose, center)[2]
            assert next_depth < depth
            depth = next_depth
        assert pick_orbit(pose, w / 2, h / 2, w, h) == i


def test_nearest_sphere_wins_even_if_far_sphere_comes_first() -> None:
    a, b = orbit_centers()[:2]
    pose = orbit_pose(0, 1)
    pose.update(target=a, pitch=0, yaw=math.atan2(b[0] - a[0], b[2] - a[2]))
    assert pick_orbit(pose, 100, 100, 200, 200) == 1
    pose["distance"] = 10
    assert pick_orbit(pose, 100, 100, 200, 200) == 0


def test_silhouette_uses_sphere_intersection_not_screen_boxes() -> None:
    pose = orbit_pose(0, 1)
    pose.update(target=orbit_centers()[0], distance=15, pitch=0, fov_deg=90)
    radius = 100 * _RADIUS / math.sqrt(15**2 - _RADIUS**2)
    assert pick_orbit(pose, 100, 100 + radius - 0.01, 200, 200) == 0
    assert pick_orbit(pose, 100, 100 + radius + 0.01, 200, 200) is None
    assert pick_orbit(pose, 100 + radius * 0.8, 100 + radius * 0.8, 200, 200) is None


def test_inspect_radian_fields_roll_and_orthographic_offsets() -> None:
    pose = {
        "target": orbit_centers()[0],
        "distance": 40.0,
        "yaw_radians": 0.0,
        "pitch_radians": 0.0,
        "roll_radians": math.pi / 2,
        "vertical_fov_radians": math.pi / 2,
        "ortho": True,
    }
    x = orbit_centers()[1][0]
    assert pick_orbit(pose, 100, 100 + 100 * x / 40, 200, 200) == 1
    assert pick_orbit(pose, 100, 100 - 100 * x / 40, 200, 200) == 5


def test_invalid_pose_or_outside_view_does_not_select() -> None:
    pose = orbit_pose(0, 1)
    assert pick_orbit(pose, 0, 0, 100, 100) is None
    assert pick_orbit({}, 50, 50, 100, 100) is None
    for x, y, w, h in [(-1, 50, 100, 100), (50, 100, 100, 100), (0, 0, 0, 0), (math.nan, 2, 10, 10)]:
        assert pick_orbit(pose, x, y, w, h) is None
    for change in ({"distance": 0}, {"yaw": math.nan}, {"target": ()}, {"fov_deg": math.inf}):
        assert pick_orbit({**pose, **change}, 50, 50, 100, 100) is None
    for aspect in (0.0, -1.0, math.nan):
        with pytest.raises(ValueError, match="宽高比"):
            orbit_pose(0, aspect)
    assert orbit_pose(0, 1, zoom=7) == orbit_pose(0, 1, zoom=1)
    assert orbit_pose(0, 1, zoom=-7) == orbit_pose(0, 1, zoom=0)
