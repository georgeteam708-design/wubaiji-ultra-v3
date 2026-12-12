"""Geometry and missing-host checks independent of Qt and DX12."""

import math

import msgspec
import pytest

from wubaiji.infrastructure.world_pick import StageView, world_position
from wubaiji.ports.fakes import FakeRender3DHost

pytestmark = pytest.mark.unit


def view(ortho: bool = False, water: bool = True) -> StageView:
    return msgspec.convert(
        {
            "camera": {
                "target": [0, 0, 0],
                "distance": 10,
                "yaw_radians": 0,
                "pitch_radians": math.pi / 4,
                "vertical_fov_radians": math.pi / 2,
            },
            "viewportUx": {"ortho": ortho},
            "environmentState": {"water_y": 0, "water": water},
        },
        type=StageView,
    )


@pytest.mark.parametrize("ortho", [False, True])
def test_center_origin_side_and_device_scale(ortho: bool) -> None:
    camera = view(ortho)
    assert camera.project(100, 50, 200, 100) == pytest.approx((0, 0, 0))
    assert camera.project(150, 50, 200, 100) == pytest.approx((10, 0, 0))
    assert camera.project(300, 100, 400, 200) == pytest.approx((10, 0, 0))
    assert camera.project(75, 75, 200, 100) == pytest.approx(
        (-5, 0, math.sqrt(50)) if ortho else (-10 / 3, 0, math.sqrt(50) / 1.5)
    )
    assert camera.project(0, 50, 200, 100) == pytest.approx((-20, 0, 0))


@pytest.mark.parametrize(
    ("x", "y", "w", "h"),
    [
        (-1, 1, 50, 50),
        (50, 0, 50, 50),
        (0, 50, 50, 50),
        (0, 0, 0, 1),
        (0, 0, 1, 0),
        (math.inf, 1, 50, 50),
        (1, math.nan, 50, 50),
    ],
)
def test_reject_outside_before_query(x: float, y: float, w: int, h: int) -> None:
    host = FakeRender3DHost()

    def forbidden(_: bytes) -> bytes:
        raise AssertionError("unexpected query")

    host.query_handler = forbidden
    assert world_position(host, x, y, w, h) is None


def test_horizon_disabled_plane_and_invalid_reply() -> None:
    assert view().project(100, 0, 200, 100) is None
    assert view(water=False).project(100, 50, 200, 100) is None
    assert world_position(None, 10, 10, 20, 20) is None
    host = FakeRender3DHost()
    assert world_position(host, 10, 10, 20, 20) is None
    host.query_handler = lambda _req: b"bad"
    assert world_position(host, 10, 10, 20, 20) is None
    host.query_handler = lambda req: req
    assert world_position(host, 10, 10, 20, 20) is None
    assert not host.submitted_commands_fb
