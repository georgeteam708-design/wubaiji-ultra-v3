"""Single-nozzle WB3D pixel contracts using software DX12 and in-memory frames only."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pytest
from numpy.typing import NDArray

from wubaiji.domain.dmx import DmxUniverseFrame
from wubaiji.domain.enums import Visual3DMode
from wubaiji.infrastructure._wb3d_wire import QueryPayloadKind, Wb3dWireCodec
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost, probe_native_core
from wubaiji.ports.services import OfflineRenderSpec

pytestmark = pytest.mark.contract

_WIDTH, _HEIGHT = 128, 224


def _inspect(host: Dx12Render3DHost) -> dict[str, Any]:
    reply = Wb3dWireCodec.decode_envelope(host.query_fb(Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_INSPECT)))
    assert reply.ok, reply.error_message
    return json.loads(reply.data["json_utf8"])


def _frame(host: Dx12Render3DHost, index: int, *, lit: bool) -> NDArray[np.int16]:
    # No transport, playback driver, or physical output is opened by the offline renderer.
    lamp = bytes((100, 195, 255, 255)) if lit else bytes(4)
    channels = bytes([255 if index else 0]) + lamp + bytes(507)
    frame = host.render_offline_frame(
        OfflineRenderSpec(
            width=_WIDTH, height=_HEIGHT, frame_index=index, show_seconds=index / 10, authored_seconds=index / 10
        ),
        [DmxUniverseFrame(universe=1, channels=channels, revision=index + 1)],
    )
    rows = np.frombuffer(frame.pixels, dtype=np.uint8).reshape(_HEIGHT, frame.stride_bytes)
    return rows[:, : _WIDTH * 4].reshape(_HEIGHT, _WIDTH, 4)[:, :, :3].astype(np.int16)


def _check_profile(image: NDArray[np.int16], *, near: bool) -> float:
    # Crop the airborne column above the nozzle and below breakup, excluding pool, rig and crown.
    band = image[40:178, 44:84] if near else image[90:166, 44:84]
    intensity = band.max(axis=2)
    peak = intensity.max(axis=1, keepdims=True)
    center = intensity[:, 18:22].max(axis=1)
    assert np.percentile(center, 5) > 64, "The pump must sustain a visible core along the column"
    assert np.median(band[:, 18:22, 2]) > np.median(band[:, 18:22, 0]), "Keep the fixture's blue tint"
    # Normalize each row to allow for droplet shading, lamp intensity and tone mapping.
    relative = intensity / np.maximum(peak, 1)
    width = np.median(np.count_nonzero(relative > 0.25, axis=1))
    feather = np.count_nonzero((relative > 0.10) & (relative < 0.80), axis=1)
    steepest = np.abs(np.diff(relative, axis=1)).max(axis=1)
    assert np.median(feather) >= (4 if near else 2), "A rectangular sprite has no intermediate edge samples"
    assert np.percentile(steepest, 90) < (0.50 if near else 0.70), "The edge should fade across multiple pixels"
    return float(width)


def test_lamp_only_jet_respects_blackout_and_keeps_a_feathered_core() -> None:
    if not probe_native_core().has_dx12:
        pytest.skip("No DX12 extension")
    host = Dx12Render3DHost(dll_path=None, headless=True, prefer_warp=True, eager_bridge=False)
    if not host.has_native_dll:
        pytest.skip("No DX12 native library")

    pose = {"target": (0, 1.2, 0), "yaw": 0.0, "pitch": 0.0, "distance": 3.5, "fov_deg": 38.0}
    spec = {
        "channels": [[0, -1, "pump"], [1, -1, "R"], [2, -1, "G"], [3, -1, "B"], [4, -1, "dimmer"]],
        "water": {"role": "jet", "height": 4.0, "pump": "pump", "nozzle_radius_m": 0.045},
        "light": True,
    }
    try:
        assert host.activate_native_bridge(width=_WIDTH, height=_HEIGHT, headless=True, prefer_warp=True)
        host.submit_command_fb(
            Wb3dWireCodec.encode_cmd_configure_scene(
                token="main",
                generation=1,
                domain_universes=(1,),
                show_idle=False,
                camera=pose,
                fixtures=[{"id": "water-jet", "universe": 1, "base_offset": 0, "spec_json": json.dumps(spec)}],
            )
        )
        host.set_environment_state(
            instant=True,
            visual_mode=Visual3DMode.FANTASY_AAA,
            water_enabled=False,
            clouds_enabled=False,
            atmosphere_enabled=False,
            reflection_enabled=False,
            device_overlay=False,
            wind_xz=(1.0, 0.0),
            wind_enabled=False,
            lighting_policy={"enabled": True, "night_lamp_only": True},
            art={"sky": False, "ocean": False, "stars": False, "aurora": False, "weather": False},
        )
        host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_camera(pose=pose, token="main"))
        dry = _frame(host, 0, lit=False)
        dark = [_frame(host, index, lit=False) for index in range(1, 7)]
        state = _inspect(host)
        assert state["environmentState"]["lighting_policy"]["night_lamp_only"]
        assert state["visibleJets"] == 1
        assert state["lamps"] == 0
        assert 0 < state["submittedWaterParticles"] <= state["particles"]
        # In lamp-only blackout, water must not generate its own highlights.
        # Allow a small readback tolerance for driver-dependent rounding on the fixed dark background.
        black_peak = max(int(np.max((frame - dry)[40:178, 44:84])) for frame in dark[-3:])
        assert black_peak <= 16, "An unlit stream must not produce bright flecks"
        near_width = _check_profile(_frame(host, 7, lit=True), near=True)
        wide = {**pose, "target": (0, 2.0, 0), "distance": 7.0}
        host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_camera(pose=wide, token="main"))
        for index in range(8, 11):
            _frame(host, index, lit=True)
        far_width = _check_profile(_frame(host, 11, lit=True), near=False)
        assert 1.3 < near_width / max(1, far_width) < 3.0, "Projected width should follow camera distance"
    finally:
        host.close()
