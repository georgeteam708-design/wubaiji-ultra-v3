"""Wire-level orbit swaps and failure recovery, without a display or GPU."""

from __future__ import annotations

import copy
import json
import math
import struct
from pathlib import Path

import pytest

from wubaiji.application.orbit_view import orbit_centers, orbit_pose
from wubaiji.domain.enums import Visual3DMode
from wubaiji.infrastructure._wb3d_wire import CommandPayloadKind as Cmd
from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec
from wubaiji.infrastructure._wb3d_wire_fb import _FbTableView
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost
from wubaiji.infrastructure.world_environments import WORLDS
from wubaiji.infrastructure.world_orbit import OrbitLighting, OrbitScene, orbit_progress, set_orbit_camera
from wubaiji.ports.fakes import FakeRender3DHost

pytestmark = pytest.mark.unit


@pytest.fixture
def models(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    dst = tmp_path / "assets/worlds/orbit"
    dst.mkdir(parents=True)
    source = Path(__file__).resolve().parents[2] / "assets/worlds/brush/house.glb"
    mesh = source.read_bytes()
    for key in (*(world.key for world in WORLDS), "free", "sky"):
        (dst / (key + ".glb")).write_bytes(mesh)
    monkeypatch.setenv("WUBAIJI_ENGINE3D_RESOURCE_ROOT", str(tmp_path))
    return dst


def _host() -> FakeRender3DHost:
    host = FakeRender3DHost()
    host.environment_state.update(solar_hour=0.0, rain_mm_h=7.0)
    state = {
        "viewportUx": {"overlays": {"showGrid": False, "showGuides": False, "showFrameTiming": True}},
        "safeFrame": {"enabled": True, "targetAspect": 1.25, "passepartoutAlpha": 0.0},
        "tool": {"tool": "rotate"},
        "names": True,
        "liveMode": False,
    }
    host.query_handler = lambda _: Wb3dWireCodec.encode_reply_generic_json(json.dumps(state))
    return host


def test_six_planets_and_their_sky_restore_the_rig(models: Path) -> None:
    host = _host()
    initial = copy.deepcopy(host.environment_state)
    scene = OrbitScene(host, category_mask=17)
    assert scene.enter()
    assert scene.active
    assert scene.enter()
    assert host.environment_state == initial
    frames = host.submitted_commands_fb
    cfg, tools, look, sky, assets = map(Wb3dWireCodec.decode_envelope, frames)
    assert {cfg.token, tools.token, look.token, sky.token, assets.token} == {"orbit"}
    assert cfg.inner_kind == Cmd.CMD_CONFIGURE_SCENE
    assert cfg.data["scene_token"] == "orbit"
    assert not cfg.data["fixtures"]
    assert not cfg.data["domain_universes"]
    assert not cfg.data["show_idle"]
    assert tools.inner_kind == Cmd.CMD_SET_VIEWPORT_TOOLS
    assert tools.data["overlays_mask"] == 0
    assert tools.data["category_visibility_mask"] == 32
    assert tools.data["live_mode"]
    assert not tools.data["safe_frame"]["enabled"]
    assert not tools.data["names_visible"]
    assert look.inner_kind == Cmd.CMD_SET_ENVIRONMENT
    assert look.data["mode_transition_instant"]
    assert look.data["visual_mode"] == Visual3DMode.ANIME_GENSHIN
    assert not look.data["soft_kuwahara"]
    assert look.data["solar_hour"] == 21.75
    assert look.data["sunlight_scale"] == 4.5
    assert look.data["azimuth_radians"] == pytest.approx(-0.453)
    assert look.data["art"]["stars"]
    for field in ("water_enabled", "reflection_enabled", "rain_enabled", "clouds_enabled", "device_overlay"):
        assert not look.data[field]
    assert sky.inner_kind == Cmd.CMD_SET_SCENE_ASSETS
    assert b"wbj.orbit/sky" in frames[3]
    assert b"wbj.orbit/tide" not in frames[3]
    assert assets.inner_kind == Cmd.CMD_SET_SCENE_ASSETS
    buf = frames[-1]
    command = _FbTableView(buf, struct.unpack_from("<I", buf)[0]).table(2)
    assert command is not None
    body = command.table(3)
    assert body is not None
    assert body.bool(3)
    assert not body.table_vec(2)
    entries = body.table_vec(0)
    assert len(entries) == 7
    for i, key in enumerate((*(world.key for world in WORLDS), "free")):
        row = entries[i + 1]
        assert row.string(0) == f"wbj.orbit/{key}"
        assert row.string(2) == (models / (key + ".glb")).as_uri()
        assert row.vec3f(3) == pytest.approx(orbit_centers()[i])
        assert row.vec3f(4) == pytest.approx((0, i * 60, 0))
    assert entries[6].string(1) == "自由存档"
    assert entries[0].vec3f(3) == (0, 150, 0)
    assert entries[0].string(2) == (models / "sky.glb").as_uri()
    assert all(row.bool(7) and row.bool(6, True) and row.vec3f(5) == (1, 1, 1) for row in entries)
    pose = orbit_pose(0.0, 16 / 9)
    set_orbit_camera(host, pose)
    camera = Wb3dWireCodec.decode_envelope(frames[5])
    assert camera.inner_kind == Cmd.CMD_SET_CAMERA
    assert camera.token == "orbit"
    assert camera.data["pose"]["target"] == pytest.approx(pose["target"])
    assert scene.leave()
    assert scene.leave()
    assert not scene.active
    reset, original, view = map(Wb3dWireCodec.decode_envelope, frames[6:])
    assert {reset.token, original.token, view.token} == {"main"}
    assert reset.data["scene_token"] == "main"
    assert original.data["solar_hour"] == 0
    assert original.data["rain_mm_h"] == 7
    assert original.data["water_enabled"]
    assert view.data["overlays_mask"] == 245
    assert view.data["category_visibility_mask"] == 17
    assert view.data["tool"] == 2
    assert view.data["names_visible"]
    assert not view.data["live_mode"]
    assert view.data["safe_frame"] == {"enabled": True, "aspect_ratio": 1.25, "opacity": 0.0}
    assert initial == host.environment_state


def test_camera_rotation_preserves_native_temporal_history(models: Path) -> None:
    host = _host()
    host.environment_state.update(azimuth_radians=1.5, visual_mode=Visual3DMode.STYLIZED_2D_GRAPHIC)
    initial = copy.deepcopy(host.environment_state)
    scene = OrbitScene(host)
    frames = host.submitted_commands_fb
    scene.set_camera(orbit_pose(math.pi, 1.6))
    assert not frames
    assert scene.enter()
    del frames[:]
    for yaw in (math.tau - 0.01, 0.01, math.tau):
        scene.set_camera(orbit_pose(yaw, 1.6, zoom=0.7))
    assert all(Wb3dWireCodec.decode_envelope(frame).inner_kind == Cmd.CMD_SET_CAMERA for frame in frames)
    assert len(frames) == 3
    for i in range(1, 7):
        yaw = i * math.tau / 6
        start = len(frames)
        scene.set_camera(orbit_pose(yaw, 1.6))
        scene.set_camera(orbit_pose(yaw, 1.6, zoom=1.0))
        first, second = map(Wb3dWireCodec.decode_envelope, frames[start:])
        assert first.token == second.token == "orbit"
        assert first.inner_kind == second.inner_kind == Cmd.CMD_SET_CAMERA
    assert scene.leave()
    restored = Wb3dWireCodec.decode_envelope(frames[-2])
    assert restored.data["visual_mode"] == Visual3DMode.STYLIZED_2D_GRAPHIC
    assert restored.data["azimuth_radians"] == 1.5
    assert restored.token == "main"
    assert host.environment_state == initial
    count = len(frames)
    scene.set_camera(orbit_pose(math.pi, 1.6))
    assert len(frames) == count


def test_reentry_resets_bearing_and_preserves_explicit_zero_light(models: Path) -> None:
    host = _host()
    lighting = OrbitLighting(sunlight_scale=0, solar_hour=0, azimuth_radians=0)
    scene = OrbitScene(host, lighting=lighting)
    pose = orbit_pose(-0.01, 1.6)
    for _ in range(2):
        assert scene.enter()
        count = len(host.submitted_commands_fb)
        with pytest.raises(ValueError, match="有限值"):
            scene.set_camera({**pose, "yaw": math.nan})
        scene.set_camera(pose)
        scene.set_camera(pose)
        assert len(host.submitted_commands_fb) == count + 2
        packets = (Wb3dWireCodec.decode_envelope(frame) for frame in host.submitted_commands_fb[:count])
        light = next(p for p in packets if p.token == "orbit" and p.inner_kind == Cmd.CMD_SET_ENVIRONMENT)
        assert light.data["azimuth_radians"] == 0
        assert light.data["sunlight_scale"] == light.data["solar_hour"] == 0
        assert scene.leave()


def test_invalid_sky_does_not_evict_the_stage(models: Path) -> None:
    host = _host()
    (models / "sky.glb").write_bytes(b"glTF")
    assert not OrbitScene(host).enter()
    assert not host.submitted_commands_fb


def test_progress_is_read_only_and_rejects_invalid_inspection() -> None:
    host = FakeRender3DHost()
    assert orbit_progress(host) is None
    state = {"sceneAssets": {"loading": 4, "failed": 1, "models": 2}}
    host.query_handler = lambda _: Wb3dWireCodec.encode_reply_generic_json(json.dumps(state))
    assert orbit_progress(host) == (4, 1, 2)
    state["sceneAssets"]["failed"] = -1
    assert orbit_progress(host) is None
    assert not host.submitted_commands_fb


def test_orthographic_override_and_locked_export_camera_survive_retry(models: Path) -> None:
    class RetryTools(FakeRender3DHost):
        reject_once = True

        def submit_command_fb(self, fb_bytes: bytes) -> None:
            packet = Wb3dWireCodec.decode_envelope(fb_bytes)
            if self.reject_once and packet.token == "main" and packet.inner_kind == Cmd.CMD_SET_VIEWPORT_TOOLS:
                self.reject_once = False
                raise RuntimeError("busy")
            super().submit_command_fb(fb_bytes)

    host = RetryTools()
    state = {
        "viewportUx": {"orthoOverride": True, "exportCameraView": True, "lockCameraToView": True},
        "camera": {"target": [3, 4, 5], "distance": 120.0, "yaw_radians": 0.5, "pitch_radians": 0.2},
    }
    host.query_handler = lambda _: Wb3dWireCodec.encode_reply_generic_json(json.dumps(state))
    scene = OrbitScene(host)
    assert scene.enter()
    assert not scene.leave()
    assert scene.leave()
    packets = list(map(Wb3dWireCodec.decode_envelope, host.submitted_commands_fb))
    enter, leave = (pkt.data for pkt in packets if pkt.inner_kind == Cmd.CMD_SET_CAMERA)
    assert enter["toggle_ortho"]
    assert leave["toggle_ortho"]
    assert enter["set_lock_to_view"]
    assert not enter["lock_to_view"]
    assert leave["set_lock_to_view"]
    assert leave["lock_to_view"]
    assert leave["pose"]["target"] == (3, 4, 5)
    assert leave["pose"]["distance"] == 120.0
    assert packets[-1].inner_kind == Cmd.CMD_SET_VIEWPORT_TOOLS


def test_waits_for_a_real_native_bridge(models: Path) -> None:
    host = Dx12Render3DHost(eager_bridge=False)
    try:
        assert not OrbitScene(host).enter()
    finally:
        host.close()


def test_upload_failure_restores_and_can_retry(models: Path) -> None:
    class RefuseAssets(FakeRender3DHost):
        blocked = True

        def submit_command_fb(self, fb_bytes: bytes) -> None:
            if self.blocked and Wb3dWireCodec.decode_envelope(fb_bytes).inner_kind == Cmd.CMD_SET_SCENE_ASSETS:
                self.blocked = False
                raise RuntimeError("upload failed")
            super().submit_command_fb(fb_bytes)

    host = RefuseAssets()
    scene = OrbitScene(host)
    assert not scene.enter()
    assert not scene.active
    commands = list(map(Wb3dWireCodec.decode_envelope, host.submitted_commands_fb))
    assert [frame.token for frame in commands] == ["orbit"] * 3 + ["main"] * 3
    assert commands[-2].data["water_enabled"]
    assert scene.enter()
    assert scene.leave()
