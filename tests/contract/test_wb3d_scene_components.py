"""Exercise the WB3D scene contract through PyO3 and a headless WARP session."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from wubaiji.infrastructure._wb3d_wire import QueryPayloadKind, Wb3dWireCodec
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost, probe_native_core

pytestmark = pytest.mark.contract
_TOKEN = "scene-contract"
_POSITION = (0.0, 4.0, 0.0)


@pytest.fixture
def scene_host() -> Iterator[Dx12Render3DHost]:
    if not probe_native_core().has_dx12:
        pytest.skip("Native DX12 bridge is unavailable")
    host = Dx12Render3DHost(dll_path=None, headless=True, prefer_warp=True, eager_bridge=False)
    try:
        if not host.has_native_dll:
            pytest.skip("Compiled wubaiji_engine3d.dll not found")
        assert host.activate_native_bridge(width=192, height=108, headless=True, prefer_warp=True)
        host.submit_command_fb(Wb3dWireCodec.encode_cmd_configure_scene(token=_TOKEN, generation=1))
        host.submit_command_fb(
            Wb3dWireCodec.encode_cmd_set_camera(
                token=_TOKEN, pose={"target": _POSITION, "distance": 15.0, "yaw": 0.0, "pitch": 0.0, "fov_deg": 45.0}
            )
        )
        yield host
    finally:
        host.close()


def _inspect(host: Dx12Render3DHost) -> dict[str, Any]:
    request = Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_INSPECT)
    reply = Wb3dWireCodec.decode_envelope(host.query_fb(request))
    assert reply.ok, reply.error_message
    return dict(json.loads(reply.data["json_utf8"]))


def _query_center(host: Dx12Render3DHost, kind: QueryPayloadKind) -> dict[str, Any]:
    request = Wb3dWireCodec.encode_query(kind, params={"x": 96, "y": 54})
    reply = Wb3dWireCodec.decode_envelope(host.query_fb(request))
    assert reply.ok, reply.error_message
    return dict(reply.data)


def _hit(host: Dx12Render3DHost) -> dict[str, Any] | None:
    ref = _query_center(host, QueryPayloadKind.QUERY_HIT_TEST)["visual_object"]
    return dict(ref) if ref else None


def _select(host: Dx12Render3DHost, **ref: Any) -> dict[str, Any]:
    host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_selection((), token=_TOKEN, visual_object=ref))
    return dict(_inspect(host)["viewportUx"])


def test_scene_selection_explicit_empty_ref_deselects_visual(scene_host: Dx12Render3DHost) -> None:
    wall = {"kind": 4, "role": "video-wall", "id": "screen"}
    scene_host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_visual_media(token=_TOKEN, objects=[wall]))
    assert _select(scene_host, **wall)["selectedVisual"]["id"] == "screen"
    assert not _select(scene_host)["selectedVisual"]["id"]
    assert _select(scene_host, **wall)["selectedVisual"]["id"] == "screen"
    scene_host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_selection((), token="old", visual_object={}))
    assert _inspect(scene_host)["viewportUx"]["selectedVisual"]["id"] == "screen"
    scene_host.submit_command_fb(Wb3dWireCodec.encode_cmd_configure_scene(token="next", generation=2))
    scene_host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_selection((), token="next", visual_object=wall))
    assert not _inspect(scene_host)["viewportUx"]["selectedVisual"]["id"]


def test_scene_invalid_media_batch_keeps_previous_anchors(scene_host: Dx12Render3DHost) -> None:
    media = Wb3dWireCodec.encode_cmd_set_visual_media
    ref = {"kind": 4, "role": "video-projector", "id": "previous"}
    second = {"kind": 3, "id": "other", "position": (5.0, 4.0, 0.0)}
    scene_host.submit_command_fb(media(token=_TOKEN, objects=[dict(ref, position=_POSITION), second]))
    assert _hit(scene_host) == ref
    replacement = dict(ref, id="next")
    for invalid in (
        [dict(ref, id="")],
        [replacement, replacement],
        [dict(replacement, params_json='{"brightness":"unknown"}')],
        [dict(replacement, params_json='{"throw_distance":"unknown"}')],
        [dict(replacement, params_json='{"throw_ratio":"unknown"}')],
    ):
        with pytest.raises(RuntimeError):
            scene_host.submit_command_fb(media(token=_TOKEN, objects=invalid))
        assert _hit(scene_host) == ref
        assert _select(scene_host, kind=3, id="other")["selectedVisual"]["id"] == "other"


@pytest.mark.parametrize(
    ("kind", "role"),
    [(1, "drone-point"), (2, "firework-point"), (3, "laser-point"), (4, "video-projector")],
)
def test_scene_media_hit_and_removal(scene_host: Dx12Render3DHost, kind: int, role: str) -> None:
    media = Wb3dWireCodec.encode_cmd_set_visual_media
    ref = {"kind": kind, "id": "anchor"}
    entry = dict(ref, position=_POSITION)
    scene_host.submit_command_fb(media(token=_TOKEN, objects=[entry]))
    assert _hit(scene_host) == dict(ref, role=role)
    assert _select(scene_host, **ref)["selectedVisual"] == {"id": "anchor", "role": role}
    scene_host.submit_command_fb(media(token="old", objects=[]))
    assert _hit(scene_host) == dict(ref, role=role)
    for replacement in ([], [dict(entry, visible=False)]):
        scene_host.submit_command_fb(media(token=_TOKEN, objects=[entry]))
        assert _select(scene_host, **ref)["selectedVisual"]["id"] == "anchor"
        scene_host.submit_command_fb(media(token=_TOKEN, objects=replacement))
        assert _hit(scene_host) is None
        assert not _inspect(scene_host)["viewportUx"]["selectedVisual"]["id"]
        assert not _select(scene_host, **ref)["selectedVisual"]["id"]


@pytest.fixture
def model(tmp_path: Path) -> dict[str, Any]:
    mesh = tmp_path / "样板 %23 #1.OBJ"
    mesh.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="ascii")
    return {"id": "shell", "asset_path": mesh.as_uri(), "position": (-4.0, 2.0, 5.0), "scale": (2.0, 2.0, 2.0)}


def test_world_backdrops_render_without_blocking_model_interaction(
    scene_host: Dx12Render3DHost, model: dict[str, Any]
) -> None:
    assets = Wb3dWireCodec.encode_cmd_set_scene_assets
    camera = Wb3dWireCodec.encode_cmd_set_camera
    user = dict(model, id="wbj.world/tide-user", position=(-1.0, 3.0, 0.0))
    empty_point = _query_center(scene_host, QueryPayloadKind.QUERY_SCENE_POINT)
    for key in ("tide", "cloud", "aurora", "forest", "ember"):
        backdrop = dict(model, id=f"wbj.world/{key}", position=(-1.0, 3.0, 5.0), locked=True)
        scene_host.submit_command_fb(assets(token=_TOKEN, assets=[backdrop]))
        state = _inspect(scene_host)["sceneAssets"]
        assert state["models"] == state["triangles"] == 1
        assert not _query_center(scene_host, QueryPayloadKind.QUERY_HIT_TEST)["hit"]
        assert _query_center(scene_host, QueryPayloadKind.QUERY_SCENE_POINT) == empty_point
        assert not _select(scene_host, kind=0, id=backdrop["id"])["selectedAsset"]
        before = _query_center(scene_host, QueryPayloadKind.QUERY_CAMERA_STATE)
        scene_host.submit_command_fb(camera(token=_TOKEN, frame_model_id=backdrop["id"]))
        assert _query_center(scene_host, QueryPayloadKind.QUERY_CAMERA_STATE) == before
        scene_host.submit_command_fb(assets(token=_TOKEN, assets=[backdrop, user]))
        hit = _query_center(scene_host, QueryPayloadKind.QUERY_HIT_TEST)
        assert hit["asset_id"] == user["id"]
        assert hit["world_point"] == pytest.approx(_POSITION, abs=1e-3)
        assert _select(scene_host, kind=0, id=user["id"])["selectedAsset"] == user["id"]
    # A matching name or a lock on its own cannot turn a project mesh into a world.
    for other in (
        dict(user, id="wbj.world/tide"),
        dict(user, id="wbj.world/forest"),
        dict(user, id="wbj.world/ember"),
        dict(user, id="wbj.world/ember-user", locked=True),
        dict(user, locked=True),
    ):
        scene_host.submit_command_fb(assets(token=_TOKEN, assets=[other]))
        assert _query_center(scene_host, QueryPayloadKind.QUERY_HIT_TEST)["asset_id"] == other["id"]
    scene_host.submit_command_fb(camera(token=_TOKEN, frame_model_id=user["id"]))
    assert _query_center(scene_host, QueryPayloadKind.QUERY_CAMERA_STATE)["moving"]


def test_scene_selection_owners_and_same_token_refresh(scene_host: Dx12Render3DHost, model: dict[str, Any]) -> None:
    light = {"id": "light", "position": (1.0, 2.0, -3.0)}
    scene_host.submit_command_fb(
        Wb3dWireCodec.encode_cmd_set_scene_assets(token=_TOKEN, assets=[model], virtual_fill_points=[light])
    )
    drone = {"kind": 1, "id": "swarm"}
    scene_host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_visual_media(token=_TOKEN, objects=[drone]))
    assert _select(scene_host, kind=5, id="light")["selectedVisual"]["id"] == "light"
    assert _inspect(scene_host)["tool"]["pivot"] == [1.0, 2.0, -3.0]
    owner = _select(scene_host, kind=0, id="shell")
    assert owner["selectedAsset"] == "shell"
    assert not owner["selectedVisual"]["id"]
    owner = _select(scene_host, **drone)
    assert not owner["selectedAsset"]
    assert owner["selectedVisual"]["id"] == "swarm"
    scene_host.submit_command_fb(Wb3dWireCodec.encode_cmd_set_selection((), token=_TOKEN, selection_mode=1))
    assert _inspect(scene_host)["viewportUx"]["selectedVisual"]["id"] == "swarm"
    scene_host.submit_command_fb(Wb3dWireCodec.encode_cmd_configure_scene(token=_TOKEN, generation=2))
    assert not _select(scene_host, kind=5, id="light")["selectedVisual"]["id"]
    assert _select(scene_host, **drone)["selectedVisual"]["id"] == "swarm"
    assert _select(scene_host, kind=0, id="shell")["selectedAsset"] == "shell"
    assert not _select(scene_host)["selectedAsset"]


def test_scene_assets_reject_bad_batch_without_partial_mutation(
    scene_host: Dx12Render3DHost, model: dict[str, Any]
) -> None:
    light = {"id": "fill", "position": _POSITION, "color": (0, 0.25, 1), "intensity": 0, "range_m": 0.01}
    disabled = [{"id": f"off-{i}", "enabled": False} for i in range(8)]
    assets = Wb3dWireCodec.encode_cmd_set_scene_assets
    scene_host.submit_command_fb(assets(token=_TOKEN, assets=[model], virtual_fill_points=[light, *disabled]))
    state = _inspect(scene_host)["sceneAssets"]
    assert state["models"] == state["triangles"] == 1
    assert state["failed"] == 0
    assert _select(scene_host, kind=0, id="shell")["selectedAsset"] == "shell"
    assert _inspect(scene_host)["tool"]["pivot"] == [-4.0, 2.0, 5.0]
    assert _hit(scene_host) == {"kind": 5, "role": "fill-light", "id": "fill"}
    scene_host.submit_command_fb(assets(token="old", assets=[], virtual_fill_points=[]))
    for bad in (
        assets(token=_TOKEN, assets=[], virtual_fill_points=[light, light]),
        assets(token=_TOKEN, assets=[dict(model, scale=(2.0, 3.0, 2.0))], virtual_fill_points=[]),
    ):
        with pytest.raises(RuntimeError):
            scene_host.submit_command_fb(bad)
        assert _inspect(scene_host)["sceneAssets"]["models"] == 1
        assert _hit(scene_host) == {"kind": 5, "role": "fill-light", "id": "fill"}
    scene_host.submit_command_fb(assets(token=_TOKEN, assets=[]))
    assert not _inspect(scene_host)["viewportUx"]["selectedAsset"]
    assert _select(scene_host, kind=5, id="fill")["selectedVisual"]["id"] == "fill"
    scene_host.submit_command_fb(assets(token=_TOKEN, virtual_fill_points=[]))
    assert not _inspect(scene_host)["viewportUx"]["selectedVisual"]["id"]
    assert _hit(scene_host) is None
    scene_host.submit_command_fb(assets(token=_TOKEN, assets=[model]))
    assert _select(scene_host, kind=0, id="shell")["selectedAsset"] == "shell"
    scene_host.submit_command_fb(assets(token=_TOKEN, assets=[dict(model, visible=False)]))
    assert not _inspect(scene_host)["viewportUx"]["selectedAsset"]
    scene_host.submit_command_fb(Wb3dWireCodec.encode_cmd_configure_scene(token="next", generation=2))
    assert not _inspect(scene_host)["sceneAssets"]["models"]
