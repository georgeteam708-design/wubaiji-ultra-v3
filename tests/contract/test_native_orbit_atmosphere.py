"""Check the planet boundary and its light in one headless DX12 WARP session."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest
from numpy.typing import NDArray

from wubaiji.application.orbit_view import orbit_centers
from wubaiji.domain.enums import RenderBackendKind, Visual3DMode
from wubaiji.infrastructure._wb3d_wire import QueryPayloadKind, Wb3dWireCodec
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost, probe_native_core
from wubaiji.ports.services import OfflineRenderSpec

pytestmark = pytest.mark.contract

_SIZE = 224
_FOV = 45.0
_DISTANCE_RADII = 3.2
_PLANET_ID = "wbj.orbit/tide"
# Exercise a different location and scale from Tide's authored placement.
_CENTER = orbit_centers()[1]
_SCALE = 0.75
_ASSET = Path(__file__).resolve().parents[2] / "assets/worlds/orbit/tide.glb"


def _camera(radius: float, yaw: float = 0.0) -> dict[str, object]:
    return {"target": _CENTER, "distance": _DISTANCE_RADII * radius, "yaw": yaw, "pitch": 0, "fov_deg": _FOV}


def _configure(host: Dx12Render3DHost, token: str, radius: float) -> None:
    host.submit_command_fb(
        Wb3dWireCodec.encode_cmd_configure_scene(
            token=token, show_idle=False, camera=_camera(radius), quality={"upscale_mode": 0, "shadow_quality": 0}
        )
    )
    host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_viewport_tools(token=token, overlays_mask=0, live_mode=True))
    _lighting(host, token, Visual3DMode.FANTASY_AAA)


def _lighting(host: Dx12Render3DHost, token: str, mode: Visual3DMode) -> None:
    host.submit_command_fb(
        Wb3dWireCodec.encode_cmd_set_environment(
            token=token,
            instant=True,
            visual_mode=mode,
            solar_hour=22.5,
            sunlight_scale=4.0,
            water_enabled=False,
            reflection_enabled=False,
            clouds_enabled=False,
            atmosphere_enabled=False,
            rain_enabled=False,
            device_overlay=False,
            art={"sky": False, "stars": False, "ocean": False, "aurora": False, "weather": False},
        )
    )


def _capture(
    host: Dx12Render3DHost, token: str, asset_id: str, *, locked: bool = True
) -> tuple[NDArray[np.int16], int]:
    row = {
        "id": asset_id,
        "asset_path": _ASSET.as_uri(),
        "position": _CENTER,
        "scale": (_SCALE,) * 3,
        "locked": locked,
    }
    host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_scene_assets(token=token, assets=[row]))
    return _frame(host)


def _frame(host: Dx12Render3DHost, *, yaw: float = 0.0) -> tuple[NDArray[np.int16], int]:
    frame = host.render_offline_frame(OfflineRenderSpec(width=_SIZE, height=_SIZE, advance_history=False))
    reply = Wb3dWireCodec.decode_envelope(host.query_fb(Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_INSPECT)))
    assert reply.ok, reply.error_message
    state = json.loads(reply.data["json_utf8"])
    assert state["camera"]["yaw_radians"] == pytest.approx(yaw, abs=1e-5)
    scene = state["sceneAssets"]
    assert scene["models"] == 1, scene
    assert scene["loading"] == scene["failed"] == 0, scene
    rows = np.frombuffer(frame.pixels, dtype=np.uint8).reshape(_SIZE, frame.stride_bytes)
    image = rows[:, : _SIZE * 4].reshape(_SIZE, _SIZE, 4)[:, :, :3].astype(np.int16)
    return image, state["drawCalls"]


def _projection() -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
    # A centred sphere subtends asin(radius / distance). Leave room for relief and edge AA.
    focal = 0.5 * _SIZE / math.tan(math.radians(_FOV / 2))
    radius_px = focal / math.sqrt(_DISTANCE_RADII**2 - 1)
    axis = (np.arange(_SIZE, dtype=np.float64) + 0.5 - _SIZE / 2) / radius_px
    x, y = np.meshgrid(axis, axis)
    return x, y, np.hypot(x, y)


def _check_illumination(planet: NDArray[np.int16], ordinary: NDArray[np.int16]) -> None:
    x, y, radius = _projection()
    day = (x < -0.45) & (y < 0)
    night = (x > 0.45) & (y > 0)
    surface = radius < 0.87
    limb = (radius > 1.025) & (radius < 1.05)
    delta = planet - ordinary
    assert np.median(np.abs(delta[surface])) > 12, "The surface should use its own illumination"
    assert np.median(planet[day & surface]) > np.median(planet[night & surface]) + 40, "Missing terminator"
    red, _, blue = np.median(delta[day & limb], axis=0)
    assert blue > 25, "Scattering should extend beyond the lit silhouette"
    assert blue > red + 10, "Tide's atmosphere should be blue"
    assert np.median(np.abs(delta[night & limb])) < 5, "The unlit limb should fade"
    assert np.percentile(np.abs(delta[radius > 1.35]), 99) <= 2, "Keep the distant background intact"


def _check_camera_light(host: Dx12Render3DHost, radius: float) -> None:
    # Set this mode once. The second frame changes only camera yaw.
    _lighting(host, "orbit", Visual3DMode.ANIME_GENSHIN)
    front, _ = _capture(host, "orbit", _PLANET_ID)
    yaw = math.radians(120)
    host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_camera(token="orbit", pose=_camera(radius, yaw)))
    turned, _ = _frame(host, yaw=yaw)
    x, y, r = _projection()
    limb = (r > 1.025) & (r < 1.05)
    for image in (front, turned):
        blue = image[:, :, 2]
        assert np.median(blue[limb & (x > 0.7)]) > np.median(blue[limb & (x < -0.7)]) + 25
        vertical = limb & (np.abs(x) < 0.2)
        assert np.median(blue[vertical & (y < 0)]) > np.median(blue[vertical & (y > 0)]) + 10


def test_only_locked_orbit_planets_receive_a_local_atmosphere() -> None:
    if not probe_native_core().has_dx12:
        pytest.skip("No DX12 extension")
    host = Dx12Render3DHost(dll_path=None, headless=True, prefer_warp=True, eager_bridge=False)
    if not host.has_native_dll:
        pytest.skip("No DX12 native library")

    from tools.orbit_surface import RADIUS

    try:
        assert host.activate_native_bridge(width=_SIZE, height=_SIZE, headless=True, prefer_warp=True)
        assert host.backend_kind == RenderBackendKind.DX12_WARP
        _configure(host, "main", RADIUS * _SCALE)
        ordinary, draws = _capture(host, "main", "user/tide")
        project = _capture(host, "main", _PLANET_ID)
        _configure(host, "orbit", RADIUS * _SCALE)
        planet, planet_draws = _capture(host, "orbit", _PLANET_ID)
        controls = {
            "project token": project,
            "unlocked": _capture(host, "orbit", _PLANET_ID, locked=False),
            "user ID": _capture(host, "orbit", "user/tide"),
            "sky ID": _capture(host, "orbit", "wbj.orbit/sky"),
            "mismatched GLB": _capture(host, "orbit", "wbj.orbit/cloud"),
        }
        for case, (image, count) in controls.items():
            assert count == draws, case
            np.testing.assert_array_equal(image, ordinary, err_msg=case)
        assert planet_draws == draws + 1, "Only the planet should add a single atmosphere draw"
        _check_illumination(planet, ordinary)
        _check_camera_light(host, RADIUS * _SCALE)
    finally:
        host.close()
