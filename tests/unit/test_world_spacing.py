"""Target spacing reuses the canonical snapped path and placement contracts."""

from __future__ import annotations

import math

import pytest

from wubaiji.application import world_spacing
from wubaiji.application.world_layout import MAX_LAYOUT_POINTS, WorldPoint, layout_path_length, layout_points
from wubaiji.application.world_spacing import spaced_layout_points

pytestmark = pytest.mark.unit

ORIGIN = (0.0, 0.0, 0.0)
LINE = (ORIGIN, (3.0, 4.0, 0.0))
RING = (ORIGIN, (0.0, 5.0, 1.0))
ARC = ((1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, 0.0, 1.0))
CURVE = ((-1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (1.0, 0.0, 0.0))


@pytest.mark.parametrize(
    ("mode", "anchors", "length", "spacing", "expected"),
    [
        ("line", LINE, 5.0, 2.0, 4),
        ("line", LINE, 5.0, 2.01, 3),
        ("ring", RING, math.tau, 1.0, 6),
        ("arc", ARC, 1.5 * math.pi, 1.0, 6),
        ("curve", CURVE, math.sqrt(5) + math.asinh(2) / 2, 0.5, 7),
    ],
)
def test_nearest_spacing_reuses_original_layout(
    mode: str, anchors: tuple[WorldPoint, ...], length: float, spacing: float, expected: int
) -> None:
    assert layout_path_length(mode, anchors) == pytest.approx(length)
    points = spaced_layout_points(mode, anchors, spacing=spacing, limit=expected)
    assert points == layout_points(mode, anchors, count=expected)
    assert len(set(points)) == expected
    if mode == "arc":
        assert anchors[1] in points
    with pytest.raises(ValueError, match=f"超过 {expected - 1}"):
        spaced_layout_points(mode, anchors, spacing=spacing, limit=expected - 1)


def test_height_and_grid_affect_path_length_before_rounding() -> None:
    anchors = ((1.0, 0.0, 0.0), (0.0, 3.0, -1.0), (0.0, 6.0, 1.0))
    assert layout_path_length("arc", anchors) == pytest.approx(math.hypot(math.pi / 2, 3) + math.hypot(math.pi, 3))
    assert len(spaced_layout_points("arc", anchors, spacing=1.0)) == 9
    unsnapped = ((-0.4, 1.0, 0.0), (1.4, 1.0, 0.0))
    assert len(spaced_layout_points("line", unsnapped, spacing=0.25)) == 8
    snapped = spaced_layout_points("line", unsnapped, spacing=0.25, grid=1.0)
    assert len(snapped) == 5
    assert snapped[1] == (0.25, 1.0, 0.0)


@pytest.mark.parametrize(
    ("mode", "anchors", "minimum"),
    [("line", LINE, 2), ("ring", RING, 3), ("arc", ARC, 3), ("curve", CURVE, 3)],
)
def test_long_spacing_keeps_required_samples(mode: str, anchors: tuple[WorldPoint, ...], minimum: int) -> None:
    points = spaced_layout_points(mode, anchors, spacing=1e30)
    assert len(points) == minimum
    assert points == layout_points(mode, anchors, count=minimum)
    with pytest.raises(ValueError, match="至少"):
        spaced_layout_points(mode, anchors, spacing=1e30, limit=minimum - 1)


@pytest.mark.parametrize("spacing", [0.0, -1.0, math.nan, math.inf, True])
def test_reject_invalid_target_spacing(spacing: float) -> None:
    with pytest.raises(ValueError, match="目标间距"):
        spaced_layout_points("line", LINE, spacing=spacing)


@pytest.mark.parametrize("limit", [0, -1, True, MAX_LAYOUT_POINTS + 1])
def test_reject_invalid_limit(limit: int) -> None:
    with pytest.raises(ValueError, match="上限"):
        spaced_layout_points("line", LINE, spacing=1.0, limit=limit)


def test_invalid_and_collapsed_paths_are_rejected() -> None:
    with pytest.raises(ValueError, match="仅适用于"):
        spaced_layout_points("mirror", LINE, spacing=1.0)
    with pytest.raises(ValueError, match="重合"):
        spaced_layout_points("ring", RING, spacing=1.0, grid=4.0)
    with pytest.raises(ValueError, match="范围"):
        spaced_layout_points("line", ((1e308, 0, 0), (-1e308, 0, 0)), spacing=1e308)
    with pytest.raises(ValueError, match="共线"):
        spaced_layout_points("arc", (ORIGIN, (1, 0, 1), (2, 0, 2)), spacing=0.1)


def test_refuse_oversized_paths_before_sampling(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("over-budget request allocated a point array")

    monkeypatch.setattr(world_spacing, "layout_points", unexpected)
    for spacing in (0.005, 1e-320):
        with pytest.raises(ValueError, match="超过 512"):
            spaced_layout_points("curve", CURVE, spacing=spacing)
