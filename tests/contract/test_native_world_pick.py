"""Test against the same native plane projector that handles a library drop (no window)."""

from __future__ import annotations

import pytest

from wubaiji.infrastructure._wb3d_wire import QueryPayloadKind, Wb3dWireCodec
from wubaiji.infrastructure._wb3d_wire_fb import EventPayloadKind
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost, probe_native_core
from wubaiji.infrastructure.world_pick import read_stage_view, world_position

pytestmark = pytest.mark.contract


def native_drop(host: Dx12Render3DHost, x: float, y: float) -> tuple[float, float, float]:
    host.poll_events_fb()
    host.push_input(kind=6, x=x, y=y, text_or_key="QASCADE-COMPONENT/1\nfill")
    batch = host.poll_events_fb()
    assert batch
    events = Wb3dWireCodec.decode_envelope(batch).data["events"]
    (drop,) = (e["payload"] for e in events if e["payload_kind"] == EventPayloadKind.EVT_LIBRARY_DROP)
    return drop["world_position"]


@pytest.mark.parametrize("dpi", [1.0, 1.5, 2.0])
def test_world_pick_matches_native_library_drop(dpi: float) -> None:
    if not probe_native_core().has_dx12:
        pytest.skip("No DX12 extension")
    host = Dx12Render3DHost(dll_path=None, headless=True, prefer_warp=True, eager_bridge=False)
    if not host.has_native_dll:
        pytest.skip("No DX12 native library")
    width, height = round(512 * dpi), round(288 * dpi)
    try:
        assert host.activate_native_bridge(width=width, height=height, dpi_scale=dpi, headless=True, prefer_warp=True)
        pose = {"target": (0, 1, 0), "pitch": 0.6, "yaw": 0.5, "roll": 0.2, "distance": 12, "fov_deg": 55}
        host.submit_command_fb(
            Wb3dWireCodec.encode_cmd_configure_scene(
                token="main",
                domain_universes=(1,),
                camera=pose,
                environment={"water_y": 1},
                fixtures=[{"id": "block", "anchor": (0, 1, 0)}],
            )
        )
        raw = host.query_fb(Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_SCENE_POINT, params={"x": 256, "y": 144}))
        hit = Wb3dWireCodec.decode_envelope(raw).data
        assert hit["valid"]
        assert hit["point"][1] > 1.05
        for ortho in (False, True):
            if ortho:
                host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_camera(toggle_ortho=True, token="main"))
            view = read_stage_view(host)
            assert view is not None
            assert view.viewport.ortho == ortho
            assert world_position(host, width / 2, height / 2, width, height) == pytest.approx((0, 1, 0), abs=1e-6)
            for x, y in ((256, 144), (341.333, 216), (172, 189.333), (50, 105.333)):
                point = world_position(host, x * dpi, y * dpi, width, height)
                assert point is not None
                assert point == view.project(x * dpi, y * dpi, width, height)
                assert point == pytest.approx(native_drop(host, x, y), abs=0.001)
    finally:
        host.close()
