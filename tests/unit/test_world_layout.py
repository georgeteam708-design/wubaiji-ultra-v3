"""World placement in metres. No renderer, UI, or project required."""

from __future__ import annotations

import math

import pytest

from wubaiji.application.world_layout import MAX_LAYOUT_POINTS, WorldPoint, layout_points, parse_layout_points

pytestmark = pytest.mark.unit

ORIGIN = (0.0, 0.0, 0.0)


def test_free_default_and_mirror_preserve_source_height_and_depth() -> None:
    position = (-1.12345, 0.375, 2.0625)
    assert layout_points("free", (position,), count=8) == (position,)
    assert layout_points("mirror", (position, (1, 99, 88)), count=8) == (position, (3.12345, 0.375, 2.0625))
    assert layout_points("free", (position,), count=1, grid=0.5) == ((-1, 0.375, 2),)


def test_line_snaps_only_endpoints_and_interpolates_height() -> None:
    points = layout_points("line", ((-0.1, 0.25, 0.2), (1.1, 3.25, 2.8)), count=4, grid=1.0)
    assert points[0] == (0.0, 0.25, 0.0)
    assert points[1] == pytest.approx((1 / 3, 1.25, 1))
    assert points[2] == pytest.approx((2 / 3, 2.25, 2))
    assert points[3] == (1, 3.25, 3)


def test_ring_starts_at_picked_bearing_without_seam_or_minimum_radius() -> None:
    points = layout_points("ring", ((-2, 3, 4), (-2, 10, 4.01)), count=4)
    for point, expected in zip(points, ((-2, 3, 4.01), (-2.01, 3, 4), (-2, 3, 3.99), (-1.99, 3, 4)), strict=True):
        assert point == pytest.approx(expected)


def test_arc_follows_long_way_via_middle_and_reverses() -> None:
    start, through, end = (1.0, 1.0, 0.0), (0.0, 5.0, -1.0), (0.0, 1.0, 1.0)
    points = layout_points("arc", (start, through, end), count=7)
    assert points[0] == start
    assert points[2] == through
    assert points[4] == pytest.approx((-1, 3, 0))
    assert points[-1] == end
    reverse = layout_points("arc", (end, through, start), count=7)
    for a, b in zip(points, reversed(reverse), strict=True):
        assert a == pytest.approx(b)


def test_arc_at_large_world_offset_preserves_all_three_controls() -> None:
    anchors = ((1e8 - 1, 0, -1e8), (1e8, 2, -1e8 + 1), (1e8 + 1, 0, -1e8))
    points = layout_points("arc", anchors, count=5)
    assert points[::2] == anchors
    for x, _, z in points:
        assert math.hypot(x - 1e8, z + 1e8) == pytest.approx(1, abs=1e-7)


@pytest.mark.parametrize("rise", [1e-8, 1.0, 1e4])
def test_curve_follows_parabola_at_equal_arc_lengths_even_at_sharp_bends(rise: float) -> None:
    anchors = ((-1.0, 0.0, 0.0), (0.0, 0.0, rise), (1.0, 0.0, 0.0))
    points = layout_points("curve", anchors, count=101)
    assert points[::50] == anchors

    # For z = rise * (1 - x²), integrate sqrt(1 + (2 * rise * x)²).
    def distance(x: float) -> float:
        slope = 2 * rise
        return (x * math.hypot(1, slope * x) + math.asinh(slope * x) / slope) / 2

    for i, (x, y, z) in enumerate(points):
        assert y == 0
        assert z == pytest.approx(rise * (1 - x * x), abs=rise * 1e-12)
        assert distance(x) / distance(1) == pytest.approx((i - 50) / 50, abs=1e-11)
    if rise == 1:
        assert math.hypot(points[25][0], points[25][2]) < 0.99  # inside the unit semicircle


def test_curve_reverses_and_samples_the_whole_path_in_metres() -> None:
    # Chord lengths are 2 and 4, so the interpolating curve reaches B at t = 1/3.
    a, b, c = (0, 3, 0), (2, 3, 0), (2, 5.4, 3.2)
    points = layout_points("curve", (a, b, c), count=18)
    assert (points[0], points[-1]) == (a, c)
    assert b not in points
    reverse = layout_points("curve", (c, b, a), count=18)
    for point, other in zip(points, reversed(reverse), strict=True):
        assert point == pytest.approx(other, abs=1e-11)
        x, y, z = point
        t = (x + z / 0.8) / 6
        assert x == pytest.approx(8 * t - 6 * t * t)
        assert y == pytest.approx(3 + 0.75 * z)


def test_curve_grid_only_snaps_picks_and_keeps_precision_at_large_offset() -> None:
    x, z = 1e8, -1e8
    anchors = ((x - 1.1, 0.125, z), (x, 0.125, z + 1.1), (x + 0.9, 0.125, z))
    points = layout_points("curve", anchors, count=5, grid=1)
    assert points[::2] == ((x - 1, 0.125, z), (x, 0.125, z + 1), (x + 1, 0.125, z))
    assert points[1][0] == pytest.approx(x - 0.61073868, abs=1e-7)


def test_curve_straight_path_and_maximum_count() -> None:
    anchors = (ORIGIN, (0.1, 0, 0), (4, 0, 0))
    assert layout_points("curve", anchors, count=5) == layout_points("line", anchors[::2], count=5)
    full = layout_points("curve", (ORIGIN, (1, 0, 10), (1.01, 0, 0)), count=MAX_LAYOUT_POINTS)
    assert len(full) == len(set(full)) == MAX_LAYOUT_POINTS


@pytest.mark.parametrize(
    ("anchors", "count", "grid", "reason"),
    [
        ((ORIGIN, (1, 0, 2)), 3, 0, "控制点"),
        ((ORIGIN, (1, 0, 2), (3, 0, 0)), 2, 0, "至少"),
        ((ORIGIN, (1, 0, 2), (3, 0, 0)), MAX_LAYOUT_POINTS + 1, 0, "点数"),
        ((ORIGIN, (0.1, 1, 0), (1, 0, 2)), 3, 1, "重合"),
        ((ORIGIN, (1, 0, 2), (1, 0, 2)), 3, 0, "重合"),
        ((ORIGIN, (1, 0, 2), ORIGIN), 3, 0, "重合"),
        ((ORIGIN, (2, 0, 2), (1, 0, 1)), 8, 0, "折返"),
        ((ORIGIN, (2, 0, 0), (1, 0, 1e-14)), 8, 0, "折返"),
        ((ORIGIN, (1e308, 0, 0), (-1e308, 0, 0)), 4, 0, "范围"),
        (((1e16, 0, 0), (1e16 + 2, 0, 0), (1e16 + 4, 0, 0)), 8, 0, "精度"),
    ],
)
def test_curve_degenerate_controls(anchors: tuple[WorldPoint, ...], count: int, grid: float, reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        layout_points("curve", anchors, count=count, grid=grid)


def test_explicit_points_accept_spreadsheet_rows_and_default_height() -> None:
    points = parse_layout_points(" -1.25\t4 \r\n\n 0，0，0 ; 1.5  2  -3 ", height=7)
    assert points == ((-1.25, 7.0, 4.0), ORIGIN, (1.5, 2.0, -3.0))
    assert layout_points("points", points, count=1) == points
    assert parse_layout_points("1.1,0.25,-2.1", grid=1) == ((1, 0.25, -2),)


@pytest.mark.parametrize("row", ["1", "1,,2", "1 2 3 4", "-inf 0", "x y z", "nan 4"])
def test_bad_row_does_not_silently_shift_following_fixtures(row: str) -> None:
    with pytest.raises(ValueError, match="第 2 行"):
        parse_layout_points(f"0 0\n{row}\n3 4")


@pytest.mark.parametrize(
    ("mode", "anchors", "reason"),
    [
        ("unknown", (ORIGIN,), "未知"),
        ("free", (), "控制点"),
        ("free", ((math.inf, 0, 0),), "有限数值"),
        ("line", (ORIGIN, ORIGIN), "首尾"),
        ("ring", (ORIGIN, (0, 4, 0)), "圆心"),
        ("arc", (ORIGIN, (1, 3, 1), (2, 1, 2)), "共线"),
        ("arc", (ORIGIN, (1, 0, 0), ORIGIN), "重合"),
        ("mirror", (ORIGIN, (0, 8, 9)), "镜像轴"),
    ],
)
def test_invalid_or_collapsed_layout_is_rejected(mode: str, anchors: tuple[WorldPoint, ...], reason: str) -> None:
    with pytest.raises(ValueError, match=reason):
        layout_points(mode, anchors, count=4)


def test_grid_collapse_and_input_budgets() -> None:
    with pytest.raises(ValueError, match="首尾"):
        layout_points("line", (ORIGIN, (0.1, 0, -0.1)), count=3, grid=1)
    with pytest.raises(ValueError, match="网格间距"):
        layout_points("free", (ORIGIN,), count=1, grid=math.nan)
    with pytest.raises(ValueError, match="点数"):
        layout_points("ring", (ORIGIN, (1, 0, 1)), count=10**90)
    with pytest.raises(ValueError, match="最多放置"):
        parse_layout_points("1 2\n" * (MAX_LAYOUT_POINTS + 1))
    with pytest.raises(ValueError, match="至少输入"):
        parse_layout_points("  ")
