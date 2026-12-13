"""A cutout must expose the same background before and after the dense-light depth prepass."""

from __future__ import annotations

import base64
import json
import struct
from pathlib import Path

import numpy as np
import pytest

from wubaiji.domain.enums import RenderBackendKind
from wubaiji.infrastructure._wb3d_wire import QueryPayloadKind, Wb3dWireCodec
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost, probe_native_core
from wubaiji.ports.services import OfflineRenderSpec

pytestmark = pytest.mark.contract
_WIDTH, _HEIGHT = 192, 108
_LIGHTS = "KHR_lights_punctual"
# White RGBA8, 8 by 8, with a transparent 4 by 4 central square.
_MASK = (
    "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAgAAAAICAYAAADED76LAAAA"
    "GElEQVR4nGP4TwAwkKKAAQ0PhAKCjsQKAGRl7xGC6B1GAAAAAElFTkSuQmCC"
)


def _write_scene(path: Path, count: int) -> None:
    # Both quads share geometry. The blue cutout is a metre in front of the red backing.
    positions = (-3.4, -2.4, 0, 3.4, -2.4, 0, 3.4, 2.4, 0, -3.4, 2.4, 0)
    uvs = (0, 1, 1, 1, 1, 0, 0, 0)
    data = struct.pack("<20f6H", *positions, *uvs, 0, 1, 2, 0, 2, 3)
    primitive = {"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2}
    # Keep lights outside attenuation range so crossing the threshold changes only coverage.
    lights = [{"translation": [250 + i, 100, 0], "extensions": {_LIGHTS: {"light": 0}}} for i in range(count)]
    doc = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": list(range(count + 2))}],
        "extensionsUsed": [_LIGHTS],
        "extensions": {_LIGHTS: {"lights": [{"type": "point", "range": 1, "intensity": 0.02}]}},
        "nodes": [{"mesh": 0, "translation": [0, 5, 0]}, {"mesh": 1, "translation": [0, 5, -1]}, *lights],
        "meshes": [{"primitives": [{**primitive, "material": i}]} for i in (0, 1)],
        "materials": [
            {
                "alphaMode": "MASK",
                "alphaCutoff": 0.5,
                "doubleSided": True,
                "emissiveFactor": [0.001, 0.03, 0.45],
                "pbrMetallicRoughness": {
                    "baseColorFactor": [0.01, 0.04, 0.65, 1],
                    "metallicFactor": 0,
                    "baseColorTexture": {"index": 0},
                },
            },
            {
                "doubleSided": True,
                "emissiveFactor": [0.72, 0.025, 0.002],
                "pbrMetallicRoughness": {"baseColorFactor": [0.85, 0.02, 0.005, 1], "metallicFactor": 0},
            },
        ],
        "images": [{"uri": _MASK}],
        "textures": [{"source": 0}],
        "buffers": [
            {
                "uri": "data:application/octet-stream;base64," + base64.b64encode(data).decode("ascii"),
                "byteLength": len(data),
            }
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": offset, "byteLength": size} for offset, size in ((0, 48), (48, 32), (80, 12))
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 4,
                "type": "VEC3",
                "min": [-3.4, -2.4, 0],
                "max": [3.4, 2.4, 0],
            },
            {"bufferView": 1, "componentType": 5126, "count": 4, "type": "VEC2"},
            {"bufferView": 2, "componentType": 5123, "count": 6, "type": "SCALAR"},
        ],
    }
    path.write_text(json.dumps(doc), encoding="utf-8")


def _check_cutout(host: Dx12Render3DHost, path: Path, lamps: int) -> None:
    _write_scene(path, lamps)
    row = {"id": "cutout", "asset_path": path.as_uri(), "format": "gltf"}
    host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_scene_assets(token="main", assets=[row]))
    tick = lamps - 126
    frame = host.render_offline_frame(
        OfflineRenderSpec(width=_WIDTH, height=_HEIGHT, frame_index=tick, show_seconds=tick / 30)
    )
    reply = Wb3dWireCodec.decode_envelope(host.query_fb(Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_INSPECT)))
    assert reply.ok, reply.error_message
    state = json.loads(reply.data["json_utf8"])
    assert state["sceneAssets"]["triangles"] == 4, state["sceneAssets"]
    assert state["sceneAssets"]["textures"] == 1
    assert state["lamps"] == lamps, state["sceneAssets"]
    rows = np.frombuffer(frame.pixels, dtype=np.uint8).reshape(_HEIGHT, frame.stride_bytes)
    pixels = rows[:, : _WIDTH * 4].reshape(_HEIGHT, _WIDTH, 4)
    front = np.median(pixels[44:64, 42:50, :3], axis=(0, 1))
    hole = np.median(pixels[44:64, 82:110, :3], axis=(0, 1))
    assert front[2] > front[0] + 45, (lamps, "Missing blue foreground", front)
    assert hole[0] > hole[2] + 45, (lamps, "Masked texels occluded the red backing", hole)


def test_masked_geometry_does_not_occlude_its_cutout_on_dense_rigs(tmp_path: Path) -> None:
    if not probe_native_core().has_dx12:
        pytest.skip("No DX12 extension")
    host = Dx12Render3DHost(dll_path=None, headless=True, prefer_warp=True, eager_bridge=False)
    try:
        if not host.has_native_dll:
            pytest.skip("No DX12 native library")
        assert host.activate_native_bridge(width=_WIDTH, height=_HEIGHT, headless=True, prefer_warp=True)
        assert host.backend_kind == RenderBackendKind.DX12_WARP
        host.submit_command_fb(
            Wb3dWireCodec.encode_cmd_configure_scene(
                token="main",
                show_idle=False,
                camera={"target": (0, 5, 0), "distance": 8, "yaw": 0, "pitch": 0.02, "fov_deg": 39},
                quality={"upscale_mode": 0},
            )
        )
        host.submit_command_fb(
            Wb3dWireCodec.encode_cmd_set_viewport_tools(token="main", overlays_mask=0, live_mode=True)
        )
        host.submit_command_fb(
            Wb3dWireCodec.encode_cmd_set_environment(
                token="main",
                instant=True,
                solar_hour=13.0,
                water_enabled=False,
                reflection_enabled=False,
                clouds_enabled=False,
                atmosphere_enabled=False,
                rain_enabled=False,
                device_overlay=False,
                art={"sky": False, "stars": False, "ocean": False, "aurora": False, "weather": False},
            )
        )
        # The first offline frame has dt=0. A positive step populates the imported lights.
        host.render_offline_frame(OfflineRenderSpec(width=_WIDTH, height=_HEIGHT))
        for lamps in (127, 128):
            _check_cutout(host, tmp_path / f"cutout-{lamps}.gltf", lamps)
    finally:
        host.close()
