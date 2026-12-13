"""Equal arc intervals on open and closed 3D strokes, before any device is allocated."""

from __future__ import annotations

import math
from itertools import pairwise

import pytest

from wubaiji.application.world_layout import WorldPoint
from wubaiji.application.world_stroke import MAX_STROKE_ANCHORS, stroke_points

pytestmark = pytest.mark.unit
_ORIGIN = (0.0, 0.0, 0.0)
_LINE = (_ORIGIN, (5.0, 0.0, 0.0))
_SQUARE = (_ORIGIN, (4.0, 0.0, 0.0), (4.0, 0.0, 4.0), (0.0, 0.0, 4.0), _ORIGIN)


def test_corners_are_resampled_across_the_entire_path_not_per_segment() -> None:
    anchors = (_ORIGIN, (3.0, 0.0, 0.0), (3.0, 0.0, 4.0), (6.0, 0.0, 4.0))
    expected = (_ORIGIN, (2, 0, 0), (3, 0, 1), (3, 0, 3), (4, 0, 4), (6, 0, 4))
    assert stroke_points(anchors, count=6) == expected
    assert stroke_points(anchors, spacing=2.0) == expected
    assert stroke_points(anchors[::-1], count=6) == expected[::-1]


def test_height_is_part_of_the_arc_and_interpolated_in_metres() -> None:
    path = (_ORIGIN, (0.0, 3.0, 4.0), (0.0, 8.0, 4.0))
    result = stroke_points(path, spacing=2.5)
    assert result == (_ORIGIN, (0, 1.5, 2), (0, 3, 4), (0, 5.5, 4), (0, 8, 4))
    assert all(math.dist(a, b) == pytest.approx(2.5) for a, b in pairwise(result))


def test_closed_shape_keeps_hard_corners_and_does_not_allocate_an_extra_fixture() -> None:
    loop = stroke_points(_SQUARE, spacing=2.0)
    assert loop == stroke_points(_SQUARE, count=8)
    assert loop[::2] == _SQUARE[:-1]
    assert len(set(loop)) == 8
    assert all(math.dist(a, b) == pytest.approx(2.0) for a, b in pairwise((*loop, loop[0])))
    assert len(stroke_points(_SQUARE, spacing=1000)) == 3
    with pytest.raises(ValueError, match="随绘数量"):
        stroke_points(_SQUARE, count=2)
    with pytest.raises(ValueError, match="超过"):
        stroke_points(_SQUARE, spacing=2, limit=7)


def test_duplicate_drag_samples_and_grid_collisions_do_not_change_a_valid_path() -> None:
    path = (_ORIGIN, _ORIGIN, (0.1, 0.0, 0.1), (3.1, 0.0, 0.1), (3.1, 0.0, 0.1))
    snapped = stroke_points(path, grid=1.0, count=3)
    assert snapped == (_ORIGIN, (1.5, 0, 0), (3, 0, 0))
    result = stroke_points(path, count=3)
    assert result[0] == _ORIGIN
    assert result[-1] == path[-1]
    assert result[1] != snapped[1]
    assert stroke_points((*_SQUARE[:-1], (0.1, 0.0, 0.1)), count=4, grid=1.0) == _SQUARE[:-1]
    with pytest.raises(ValueError, match="重合"):
        stroke_points(path[:3], count=3, grid=1.0)


def test_spacing_rounds_halfway_to_the_denser_array_and_keeps_exact_non_grid_ends() -> None:
    path = ((1.125, 0.125, -0.75), (6.125, 0.125, -0.75))
    positions = stroke_points(path, spacing=2.0)
    assert len(positions) == 4
    assert positions[0] == path[0]
    assert positions[-1] == path[-1]
    assert positions[1] == pytest.approx((1.125 + 5 / 3, 0.125, -0.75))
    assert stroke_points(path, spacing=1e250) == path


def test_large_gesture_and_output_budgets_are_independent() -> None:
    path = tuple((float(i), 1.25, 0.0) for i in range(MAX_STROKE_ANCHORS))
    result = stroke_points(path, count=512)
    assert len(result) == 512
    assert result[0] == path[0]
    assert result[-1] == path[-1]
    assert all(a[0] < b[0] for a, b in pairwise(result))
    with pytest.raises(ValueError, match="控制点"):
        stroke_points((*path, path[-1]), count=2)
    with pytest.raises(ValueError, match="随绘数量"):
        stroke_points(path, count=513)
    with pytest.raises(ValueError, match="超过"):
        stroke_points(path, spacing=1.0)


@pytest.mark.parametrize(
    "anchors",
    [
        (),
        (_ORIGIN,),
        (_ORIGIN, _ORIGIN),
        (_ORIGIN, (math.nan, 0.0, 0.0)),
        (_ORIGIN, (0.0, -math.inf, 0.0)),
        ((1e308, 0.0, 0.0), (-1e308, 0.0, 0.0)),
        (_ORIGIN, (1e256, 0.0, 0.0), (1e256, 1.0, 0.0)),
    ],
)
def test_reject_nonfinite_or_unmeasurable_strokes(anchors: tuple[WorldPoint, ...]) -> None:
    with pytest.raises(ValueError, match=r"坐标|控制点|路径"):
        stroke_points(anchors, count=8)


@pytest.mark.parametrize("spacing", [0.0, -1.0, math.inf, math.nan, 5e-324, True])
def test_reject_unusable_spacing_before_allocating_points(spacing: float) -> None:
    with pytest.raises(ValueError, match="间距"):
        stroke_points(_LINE, spacing=spacing)


def test_exactly_one_density_control_and_valid_output_limits_are_required() -> None:
    with pytest.raises(ValueError, match="请选择"):
        stroke_points(_LINE)
    with pytest.raises(ValueError, match="请选择"):
        stroke_points(_LINE, count=8, spacing=1.0)
    for count in (0, 1, True):
        with pytest.raises(ValueError, match="随绘数量"):
            stroke_points(_LINE, count=count)
    for limit in (0, 1, True, MAX_STROKE_ANCHORS + 1):
        with pytest.raises(ValueError, match="数量"):
            stroke_points(_LINE, count=2, limit=limit)
    for grid in (-0.5, math.inf, math.nan):
        with pytest.raises(ValueError, match="网格"):
            stroke_points(_LINE, count=2, grid=grid)
