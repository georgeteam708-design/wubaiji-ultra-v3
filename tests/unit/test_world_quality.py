"""Verify the exact WB3D quality and environment packets with no GPU or window."""

from __future__ import annotations

import json
from dataclasses import replace
from typing import Any

import pytest

from wubaiji.domain.enums import RenderBackendKind
from wubaiji.infrastructure._wb3d_wire import CommandPayloadKind as Cmd
from wubaiji.infrastructure._wb3d_wire import QueryPayloadKind, Wb3dWireCodec
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost
from wubaiji.infrastructure.world_quality import (
    QUALITY_PRESETS,
    RENDER_SCALES,
    WorldQuality,
    apply_quality,
    restore_quality,
    snapshot_quality,
)
from wubaiji.ports.fakes import FakeRender3DHost

pytestmark = pytest.mark.unit


class _Stage:
    """Record the actual native adapter's packets and inject failures after its cache update."""

    def __init__(self) -> None:
        self.packets: list[bytes] = []
        self.queries = 0
        self.fail_once: Cmd | None = None
        self.state: dict[str, Any] = {
            "backend": "native_cpp_dx12",
            "quality": {
                "bloom": True,
                "ssrEnabled": True,
                "upscaleMode": "native",
                "renderScale": 0.75,
                "livePerformanceMode": True,
            },
            "b390_framegen": {"requested_fg_mode": "xess_fg_2x", "fg_mode": "off", "rcas_sharpness": 0.0},
            "viewMode": {"mode": "cad"},
            "hdr": {"active": True},
            "liveMode": False,
            "fixtureSpotShadowActive": False,
        }

    def query_fb(self, packet: bytes) -> bytes:
        self.queries += 1
        request = Wb3dWireCodec.decode_envelope(packet)
        assert request.inner_kind == QueryPayloadKind.QUERY_INSPECT
        return Wb3dWireCodec.encode_reply_generic_json(json.dumps(self.state), query_id=request.request_id)

    def submit_command_fb(self, packet: bytes) -> None:
        command = Wb3dWireCodec.decode_envelope(packet)
        assert command.token == "main"
        assert command.inner_kind in (Cmd.CMD_SET_QUALITY, Cmd.CMD_SET_ENVIRONMENT)
        if self.fail_once == command.inner_kind:
            self.fail_once = None
            raise RuntimeError("preview failed")
        self.packets.append(packet)

    def close(self) -> None:
        return None


@pytest.mark.parametrize(("name", "mode"), [("performance", 4), ("balanced", 1), ("quality", 0)])
def test_presets_send_only_supported_wb3d_fields(name: str, mode: int) -> None:
    stage = _Stage()
    host = Dx12Render3DHost(bridge=stage, headless=True)
    preset = QUALITY_PRESETS[name]
    assert preset.preset == name
    assert WorldQuality.from_dict(json.loads(json.dumps(preset.to_dict()))) == preset
    assert apply_quality(host, preset)
    assert stage.queries == 1
    command = Wb3dWireCodec.decode_envelope(stage.packets[0])
    assert command.inner_kind == Cmd.CMD_SET_QUALITY
    config = command.data["quality"]
    assert config["upscale_mode"] == mode
    assert config["render_scale"] == 1.0
    assert config["hdr_display_enabled"]
    assert config["rcas_sharpness"] == 0.0
    assert json.loads(config["b390_profile_json"]) == {
        "fg_mode": "xess_fg_2x",
        "bloom": name != "performance",
        "ssrEnabled": name == "quality",
        "fixtureSpotShadow": name == "quality",
    }
    assert len(stage.packets) == (2 if name == "performance" else 1)
    if name == "performance":
        env = Wb3dWireCodec.decode_envelope(stage.packets[1])
        assert env.inner_kind == Cmd.CMD_SET_ENVIRONMENT
        assert not env.data["reflection_enabled"]
        assert not env.data["contact_splash"]
        assert env.data["rain_quality"] == 0
        assert env.data["rain_enabled"]
        assert env.data["clouds_enabled"]


def test_multiple_previews_restore_exact_values_without_overwriting_weather() -> None:
    stage = _Stage()
    host = Dx12Render3DHost(bridge=stage, headless=True)
    host.set_environment_state(rain_quality=2, solar_hour=0.0, clouds_enabled=False, rain_enabled=False)
    baseline = snapshot_quality(host, WorldQuality(shadows=False))
    assert baseline is not None
    assert baseline.cad
    assert baseline.live_performance
    assert not baseline.quality.shadows
    assert baseline.quality.preset == "custom"
    assert apply_quality(host, QUALITY_PRESETS["balanced"], baseline)
    assert apply_quality(host, QUALITY_PRESETS["performance"], baseline)
    host.set_environment_state(art={"wave_scale": 0.8}, rain_mm_h=11.0, wind_xz=(1.0, -3.5))
    assert restore_quality(host, baseline)
    assert stage.queries == 1
    command, env = map(Wb3dWireCodec.decode_envelope, stage.packets[-2:])
    config = command.data["quality"]
    assert config["render_scale"] == 0.75
    assert config["upscale_mode"] == 0
    assert json.loads(config["b390_profile_json"])["fixtureSpotShadow"] is False
    assert env.data["reflection_enabled"]
    assert env.data["contact_splash"]
    assert env.data["rain_quality"] == 2
    assert env.data["solar_hour"] == 0.0
    assert not env.data["clouds_enabled"]
    assert not env.data["rain_enabled"]
    assert env.data["rain_mm_h"] == 11.0
    assert env.data["wind_xz"] == (1.0, -3.5)
    assert env.data["art"]["wave_scale"] == pytest.approx(0.8)


def test_restore_external_upscale_tier_and_ignore_inactive_shadow_draw_flag() -> None:
    stage = _Stage()
    stage.state["b390_framegen"]["upscale_mode"] = "ultra_quality"
    host = Dx12Render3DHost(bridge=stage, headless=True)
    baseline = snapshot_quality(host)
    assert baseline is not None
    assert baseline.quality.shadows
    assert apply_quality(host, WorldQuality(), baseline)
    assert restore_quality(host, baseline)
    restored = Wb3dWireCodec.decode_envelope(stage.packets[-1]).data["quality"]
    assert restored["upscale_mode"] == 2
    assert restored["xess_quality"] == 4


@pytest.mark.parametrize("failure", [Cmd.CMD_SET_QUALITY, Cmd.CMD_SET_ENVIRONMENT])
def test_partial_failure_reverts_native_and_cached_state(failure: Cmd) -> None:
    stage = _Stage()
    host = Dx12Render3DHost(bridge=stage, headless=True)
    previous = host.environment_state
    stage.fail_once = failure
    assert not apply_quality(host, QUALITY_PRESETS["performance"])
    assert host.environment_state == previous
    commands = [Wb3dWireCodec.decode_envelope(packet) for packet in stage.packets]
    last = [command.data["quality"] for command in commands if command.inner_kind == Cmd.CMD_SET_QUALITY][-1]
    assert last["upscale_mode"] == 0
    assert json.loads(last["b390_profile_json"])["bloom"]


@pytest.mark.parametrize("value", [None, [], {}, {"aa": "auto"}, {"aa": "dxr"}, {"splash": "false"}, {"rain": 1}])
def test_damaged_local_data_leaves_map_in_control(value: object) -> None:
    assert WorldQuality.from_dict(value) is None
    if isinstance(value, dict) and value and value != {"aa": "auto"}:
        assert WorldQuality.from_dict({**WorldQuality().to_dict(), **value}) is None


def test_missing_backend_invalid_replies_and_closed_session_do_not_submit() -> None:
    quality = WorldQuality()
    assert not apply_quality(None, quality)
    assert not apply_quality(FakeRender3DHost(), quality)
    host = FakeRender3DHost(backend_kind=RenderBackendKind.DX12_WARP)
    for payload in (b"", b"bad", b"\xff" * 4 + b"WB3D", Wb3dWireCodec.encode_reply_generic_json("{}")):
        host.query_handler = lambda _, packet=payload: packet
        assert not apply_quality(host, quality)
    assert not apply_quality(host, replace(quality, aa="invalid"))
    host.close()
    assert not apply_quality(host, quality)
    assert not host.submitted_commands_fb
    assert not host.environment_updates


@pytest.mark.parametrize("percent", RENDER_SCALES)
def test_native_scale_packets_and_legacy_preferences(percent: int) -> None:
    stage = _Stage()
    host = Dx12Render3DHost(bridge=stage, headless=True)
    choice = WorldQuality(scale=percent)
    assert apply_quality(host, choice)
    config = Wb3dWireCodec.decode_envelope(stage.packets[0]).data["quality"]
    assert config["upscale_mode"] == 0
    assert config["render_scale"] == pytest.approx(percent / 100)
    assert choice.preset == ("quality" if percent == 100 else "custom")
    data = choice.to_dict()
    assert WorldQuality.from_dict(data) == choice
    del data["scale"]
    assert WorldQuality.from_dict(data) == WorldQuality()


@pytest.mark.parametrize("value", [0, 49, 101, "67", False, None])
def test_invalid_saved_scale(value: object) -> None:
    assert WorldQuality.from_dict({**WorldQuality().to_dict(), "scale": value}) is None


@pytest.mark.parametrize(("mode", "wire_mode"), [("fsr1", 4), ("auto", 1)])
def test_engine_managed_scaling_ignores_manual_value(mode: str, wire_mode: int) -> None:
    stage = _Stage()
    host = Dx12Render3DHost(bridge=stage, headless=True)
    name = "performance" if mode == "fsr1" else "balanced"
    choice = replace(QUALITY_PRESETS[name], scale=50)
    assert choice.preset == name
    assert apply_quality(host, choice)
    config = Wb3dWireCodec.decode_envelope(stage.packets[0]).data["quality"]
    assert config["upscale_mode"] == wire_mode
    assert config["render_scale"] == 1.0


def test_resolution_uses_submitted_dimensions_even_when_scale_or_viewport_differs() -> None:
    stage = _Stage()
    host = Dx12Render3DHost(bridge=stage, headless=True)
    stage.state["intelPlatform"] = {
        "renderResolution": [134, 67],
        "outputResolution": [200, 100],
        "viewportResolution": [2560, 1440],
        "monitorResolution": [3840, 2160],
    }
    stage.state["viewMode"]["mode"] = "render"
    stage.state["quality"]["upscaleMode"] = "auto_drs"
    stage.state["quality"]["renderScale"] = 0.6700000166893005
    before = snapshot_quality(host)
    assert before is not None
    assert before.render_size is None
    assert before.output_size is None
    stage.state["totalFrames"] = 23
    snapshot = snapshot_quality(host)
    assert snapshot is not None
    assert snapshot.frame_count == 23
    assert snapshot.render_size == (134, 67)
    assert snapshot.output_size == (200, 100)
    assert snapshot.quality.aa == "auto"
    assert snapshot.quality.scale == 100
    stage.state["intelPlatform"].update(renderResolution=[1, 1], outputResolution=[False, 240])
    after = snapshot_quality(host)
    assert after is not None
    assert after.render_size is None
    assert after.output_size is None
    assert not stage.packets


def test_cad_does_not_discard_saved_manual_scale_during_preview() -> None:
    stage = _Stage()
    stage.state["totalFrames"] = 18
    stage.state["quality"]["renderScale"] = 1.0
    stage.state["intelPlatform"] = {"renderResolution": [200, 100], "outputResolution": [200, 100]}
    host = Dx12Render3DHost(bridge=stage, headless=True)
    saved = WorldQuality(scale=67)
    baseline = snapshot_quality(host, saved)
    assert baseline is not None
    assert baseline.quality == saved
    assert baseline.render_size == (200, 100)
    assert restore_quality(host, baseline)
    config = Wb3dWireCodec.decode_envelope(stage.packets[0]).data["quality"]
    assert config["render_scale"] == pytest.approx(0.67)
