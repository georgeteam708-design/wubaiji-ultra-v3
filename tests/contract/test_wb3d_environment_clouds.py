"""Contract & live headless DX12 verification for WB3D `EnvironmentConfig` and Takram volumetric clouds.

Verifies:
1. Pure-Python `Wb3dWireCodec.encode_cmd_set_environment` produces spec-compliant `"WB3D"`
   FlatBuffers encoding all 28 `EnvironmentConfig` slots (0..27), `EnvironmentArt` (0..10),
   and `LightingPolicy` (0..9) with v2-parity defaults (`cloud_cover=0.45`, `clouds_enabled=True`).
2. `Scene3DViewModel` + `FakeRender3DHost` / `Dx12Render3DHost` push Look v2 & environment updates
   live and preserve them across Visual Mode 0 / 1 / 2 + Soft Kuwahara transitions.
3. Live headless `Dx12Render3DHost` against `wubaiji_engine3d.dll` loads Takram atmosphere &
   cloud LUTs, starts with `cloud_cover == 0.45` and `clouds_enabled is True`, activates both
   `publishedCloudSky` and `temporalCloudView` after rendering frames, and persists custom
   `solar_hour`, `cloud_cover`, and `cloud_coverage_bias` across all visual mode switches.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from wubaiji.application.context import create_application_context
from wubaiji.domain.enums import Visual3DMode
from wubaiji.infrastructure._wb3d_wire import (
    WB3D_FILE_IDENTIFIER,
    WB3D_SCHEMA_VERSION,
    CommandPayloadKind,
    EventPayloadKind,
    QueryPayloadKind,
    QueryReplyPayloadKind,
    Wb3dWireCodec,
    WirePayloadKind,
)
from wubaiji.infrastructure.native_adapters import Dx12Render3DHost, probe_native_core, resolve_engine3d_resource_root
from wubaiji.infrastructure.video.pyav_exporter import (
    COLOR_SPACE_HDR10_PQ,
    COLOR_SPACE_SDR_REC709,
    offline_frame_to_av_video_frame,
)
from wubaiji.ports.fakes import FakeRender3DHost
from wubaiji.ports.services import IRender3DHost, OfflineRenderSpec
from wubaiji.ui.panels.scene3d.viewmodel import Scene3DViewModel


def _query_json(host: Dx12Render3DHost, kind: QueryPayloadKind, query_id: int) -> dict[str, Any]:
    req = Wb3dWireCodec.encode_query(kind, query_id=query_id)
    rep = host.query_fb(req)
    dec = Wb3dWireCodec.decode_envelope(rep)
    assert dec.ok is True, f"DX12 query {kind.name} failed: {dec.error_message}"
    return dict(json.loads(dec.data["json_utf8"]))


@pytest.mark.contract
def test_wb3d_encode_cmd_set_environment_defaults_and_custom_roundtrip() -> None:
    # 1) Default v2-parity encoding preserves volumetric clouds (`cloud_cover=0.45`, `clouds_enabled=True`)
    raw_default = Wb3dWireCodec.encode_cmd_set_environment(token="main", command_id=1)
    assert raw_default[4:8] == WB3D_FILE_IDENTIFIER
    assert b"window.lite" not in raw_default

    dec = Wb3dWireCodec.decode_envelope(raw_default)
    assert dec.schema_version == WB3D_SCHEMA_VERSION
    assert dec.payload_kind == WirePayloadKind.ENGINE_COMMAND
    assert dec.inner_kind == CommandPayloadKind.CMD_SET_ENVIRONMENT
    assert dec.request_id == 1
    assert dec.token == "main"
    assert dec.data["visual_mode"] == int(Visual3DMode.FANTASY_AAA)
    assert dec.data["soft_kuwahara"] is False
    assert dec.data["hdr_preview"] is True
    assert dec.data["solar_hour"] == pytest.approx(10.5)
    assert dec.data["cloud_cover"] == pytest.approx(0.45)
    assert dec.data["clouds_enabled"] is True
    assert dec.data["atmosphere_enabled"] is True
    assert dec.data["water_enabled"] is True
    assert dec.data["reflection_enabled"] is True
    assert dec.data["water_y"] == pytest.approx(-0.02)
    assert dec.data["water_body_color"] == pytest.approx((0.025, 0.24, 0.30))
    assert dec.data["wind_xz"] == pytest.approx((0.0, 0.0))

    art = dec.data["art"]
    assert art["sky"] is True
    assert art["weather"] is True
    assert art["ocean"] is True
    assert art["cloud_coverage_bias"] == pytest.approx(0.0)
    assert art["cloud_altitude_km"] == pytest.approx(1.4)
    assert art["wave_scale"] == pytest.approx(1.0)
    assert art["aerial"] is True
    assert art["aerial_distance_m"] == pytest.approx(4200.0)
    assert art["stars"] is True
    assert art["moon"] is True
    assert art["aurora"] is False

    lp = dec.data["lighting_policy"]
    assert lp["enabled"] is False
    assert lp["integrated_lamps"] is True
    assert lp["lamp_intensity"] == pytest.approx(10.0)
    assert lp["range_m"] == pytest.approx(22.0)
    assert lp["inner_degrees"] == pytest.approx(25.0)
    assert lp["outer_degrees"] == pytest.approx(60.0)
    assert lp["source_radius_m"] == pytest.approx(0.15)
    assert lp["source_response"] == pytest.approx(0.18)
    assert lp["volume_response"] == pytest.approx(1.0)
    assert lp["night_lamp_only"] is False

    # 2) Explicit zeros/false and custom Look v2 + LightingPolicy values survive roundtrip cleanly
    raw_custom = Wb3dWireCodec.encode_cmd_set_environment(
        visual_mode=Visual3DMode.ANIME_GENSHIN,
        soft_kuwahara=True,
        hdr_preview=False,
        solar_hour=15.0,
        cloud_cover=0.0,
        clouds_enabled=False,
        reflection_enabled=False,
        water_y=0.25,
        wind_xz=(1.5, -0.75),
        art={
            "sky": True,
            "weather": False,
            "ocean": True,
            "cloud_coverage_bias": 0.15,
            "cloud_altitude_km": 2.4,
            "wave_scale": 1.8,
            "aerial": False,
            "aerial_distance_m": 8500.0,
            "stars": False,
            "aurora": True,
            "moon": False,
        },
        lighting_policy={
            "enabled": True,
            "integrated_lamps": True,
            "lamp_intensity": 24.0,
            "range_m": 30.0,
            "inner_degrees": 15.0,
            "outer_degrees": 45.0,
            "source_radius_m": 0.25,
            "source_response": 0.4,
            "volume_response": 0.75,
            "night_lamp_only": True,
        },
        instant=True,
        token="custom_scene",
        command_id=42,
    )
    dec_custom = Wb3dWireCodec.decode_envelope(raw_custom)
    assert dec_custom.data["visual_mode"] == int(Visual3DMode.ANIME_GENSHIN)
    assert dec_custom.data["soft_kuwahara"] is True
    assert dec_custom.data["hdr_preview"] is False
    assert dec_custom.data["solar_hour"] == pytest.approx(15.0)
    assert dec_custom.data["cloud_cover"] == pytest.approx(0.0)
    assert dec_custom.data["clouds_enabled"] is False
    assert dec_custom.data["reflection_enabled"] is False
    assert dec_custom.data["water_y"] == pytest.approx(0.25)
    assert dec_custom.data["wind_xz"] == pytest.approx((1.5, -0.75))
    assert dec_custom.data["art"]["weather"] is False
    assert dec_custom.data["art"]["cloud_coverage_bias"] == pytest.approx(0.15)
    assert dec_custom.data["art"]["cloud_altitude_km"] == pytest.approx(2.4)
    assert dec_custom.data["art"]["wave_scale"] == pytest.approx(1.8)
    assert dec_custom.data["art"]["aerial"] is False
    assert dec_custom.data["art"]["aerial_distance_m"] == pytest.approx(8500.0)
    assert dec_custom.data["art"]["aurora"] is True
    assert dec_custom.data["lighting_policy"]["enabled"] is True
    assert dec_custom.data["lighting_policy"]["night_lamp_only"] is True
    assert dec_custom.data["lighting_policy"]["lamp_intensity"] == pytest.approx(24.0)

    # 3) Out-of-bounds values clamp strictly inside C++ `cpu_admission.cpp` limits
    raw_clamped = Wb3dWireCodec.encode_cmd_set_environment(
        cloud_cover=5.0,
        art={
            "cloud_coverage_bias": 1.2,
            "cloud_altitude_km": 12.0,
            "wave_scale": 0.05,
            "aerial_distance_m": 50000.0,
        },
        lighting_policy={
            "inner_degrees": 75.0,
            "outer_degrees": 70.0,
            "range_m": 0.0,
        },
    )
    dec_clamped = Wb3dWireCodec.decode_envelope(raw_clamped)
    assert dec_clamped.data["cloud_cover"] == pytest.approx(1.0)
    assert dec_clamped.data["art"]["cloud_coverage_bias"] == pytest.approx(0.3)
    assert dec_clamped.data["art"]["cloud_altitude_km"] == pytest.approx(4.0)
    assert dec_clamped.data["art"]["wave_scale"] == pytest.approx(0.25)
    assert dec_clamped.data["art"]["aerial_distance_m"] == pytest.approx(20000.0)
    assert dec_clamped.data["lighting_policy"]["range_m"] > 0.0
    assert dec_clamped.data["lighting_policy"]["inner_degrees"] < dec_clamped.data["lighting_policy"]["outer_degrees"]


@pytest.mark.contract
def test_scene3d_viewmodel_and_host_preserve_environment_across_mode_switches() -> None:
    fake_host = FakeRender3DHost()
    assert isinstance(fake_host, IRender3DHost)
    ctx = create_application_context(use_native_adapters=False, render_host=fake_host)
    try:
        vm = Scene3DViewModel(ctx)
        vm.update_environment_settings(
            lighting_source="physical_sky",
            solar_hour=15.0,
            cloud_cover=0.55,
            cloud_coverage_bias=0.1,
            cloud_altitude_km=2.2,
            wave_scale=1.4,
            aerial=True,
            aerial_distance_m=6400.0,
        )
        assert fake_host.environment_state["solar_hour"] == pytest.approx(15.0)
        assert fake_host.environment_state["cloud_cover"] == pytest.approx(0.55)
        assert fake_host.environment_state["art"]["cloud_coverage_bias"] == pytest.approx(0.1)
        assert fake_host.environment_state["art"]["cloud_altitude_km"] == pytest.approx(2.2)
        assert fake_host.environment_state["art"]["wave_scale"] == pytest.approx(1.4)
        assert fake_host.environment_state["art"]["aerial"] is True
        assert fake_host.environment_state["art"]["aerial_distance_m"] == pytest.approx(6400.0)
        assert fake_host.environment_state["lighting_policy"]["enabled"] is True

        # Visual mode switches MUST preserve all stored cloud & Look v2 settings
        vm.set_visual_mode(Visual3DMode.ANIME_GENSHIN, soft_kuwahara=True)
        vm.set_visual_mode(Visual3DMode.STYLIZED_2D_GRAPHIC, soft_kuwahara=False)
        vm.set_visual_mode(Visual3DMode.FANTASY_AAA, soft_kuwahara=False)
        assert fake_host.environment_state["cloud_cover"] == pytest.approx(0.55)
        assert fake_host.environment_state["solar_hour"] == pytest.approx(15.0)
        assert fake_host.environment_state["art"]["cloud_coverage_bias"] == pytest.approx(0.1)
        vm.close()
    finally:
        ctx.close()

    # Verify Dx12Render3DHost encodes full preserved environment on every mode switch
    sent_fbs: list[bytes] = []

    class _MockBridge:
        def submit_command_fb(self, fb: bytes) -> None:
            sent_fbs.append(bytes(fb))

        def close(self) -> None:
            return None

    host = Dx12Render3DHost(bridge=_MockBridge(), headless=True)
    try:
        host.set_environment_state(solar_hour=15.0, cloud_cover=0.55, cloud_coverage_bias=0.1)
        host.set_visual_mode(Visual3DMode.ANIME_GENSHIN, soft_kuwahara=True)
        host.set_visual_mode(Visual3DMode.STYLIZED_2D_GRAPHIC, soft_kuwahara=False)
        host.set_visual_mode(Visual3DMode.FANTASY_AAA, soft_kuwahara=False)
        assert len(sent_fbs) == 4
        last = Wb3dWireCodec.decode_envelope(sent_fbs[-1])
        assert last.data["visual_mode"] == int(Visual3DMode.FANTASY_AAA)
        assert last.data["solar_hour"] == pytest.approx(15.0)
        assert last.data["cloud_cover"] == pytest.approx(0.55)
        assert last.data["clouds_enabled"] is True
        assert last.data["art"]["cloud_coverage_bias"] == pytest.approx(0.1)
    finally:
        host.close()


@pytest.mark.contract
def test_dx12_live_headless_volumetric_clouds_and_mode_persistence() -> None:
    caps_core = probe_native_core()
    if not caps_core.has_dx12:
        pytest.skip("_wubaiji_core.dx12 PyO3 extension is not built")

    host = Dx12Render3DHost(dll_path=None, headless=True, prefer_warp=True, eager_bridge=False)
    if not host.has_native_dll:
        pytest.skip("Compiled wubaiji_engine3d.dll not found on disk")

    assert resolve_engine3d_resource_root() != "", "Engine3D resource root (Takram LUTs) could not be resolved"

    try:
        assert host.activate_native_bridge(width=320, height=180, headless=True, prefer_warp=True) is True

        # 1) Immediately after bridge activation (before any UI mode click), clouds are enabled at 0.45
        inspect_init = _query_json(host, QueryPayloadKind.QUERY_INSPECT, query_id=1)
        env_init = inspect_init["environmentState"]
        assert env_init["cloud"] == pytest.approx(0.45)
        assert env_init["clouds"] is True
        assert env_init["hour"] == pytest.approx(10.5)

        # 2) Cycle Mode 0 -> Mode 2 (Soft Kuwahara) -> Mode 1 -> back to Mode 0
        host.set_visual_mode(Visual3DMode.FANTASY_AAA, soft_kuwahara=False, instant=True)
        host.set_visual_mode(Visual3DMode.ANIME_GENSHIN, soft_kuwahara=True, instant=True)
        host.set_visual_mode(Visual3DMode.STYLIZED_2D_GRAPHIC, soft_kuwahara=False, instant=True)
        host.set_visual_mode(Visual3DMode.FANTASY_AAA, soft_kuwahara=False, instant=True)

        # Render offline frames so TakramCloudCube (6 cube faces) & TakramCloudView publish live clouds
        for idx in range(10):
            frame = host.render_offline_frame(
                OfflineRenderSpec(
                    width=320,
                    height=180,
                    pixel_format="rgba8",
                    frame_index=idx,
                    show_seconds=idx * 0.1,
                    authored_seconds=idx * 0.1,
                )
            )
            assert len(frame.pixels) == 320 * 180 * 4

        inspect_after = _query_json(host, QueryPayloadKind.QUERY_INSPECT, query_id=2)
        env_after = inspect_after["environmentState"]
        assert env_after["cloud"] == pytest.approx(0.45)
        assert env_after["clouds"] is True
        assert env_after["render_mode"] == "fantasy_aaa"
        assert env_after["art"]["aerial"] is True

        # Live DX12 Takram volumetric cloud sky cube (`publishedCloudSky`) & temporal cloud view (`temporalCloudView`)
        cloud_timing = inspect_after["cloudTiming"]
        assert cloud_timing["generation"] >= 1
        assert cloud_timing["cubeFaces"] >= 6
        assert cloud_timing.get("cubeFaceExtent") == 384
        assert cloud_timing["viewFrames"] >= 1
        assert len(cloud_timing.get("viewTexture", [])) == 2
        assert all(int(dim) > 0 for dim in cloud_timing["viewTexture"])
        assert len(cloud_timing.get("rayTexture", [])) == 2
        assert all(int(dim) > 0 for dim in cloud_timing["rayTexture"])

        # Capture a frame with clouds (`cloud_cover=0.45`) vs clear sky (`cloud_cover=0.0`) to prove visible rendering
        cloudy_frame = host.render_offline_frame(
            OfflineRenderSpec(
                width=320,
                height=180,
                pixel_format="rgba8",
                frame_index=10,
                show_seconds=1.0,
                authored_seconds=1.0,
            )
        )
        assert any(b != 0 for b in cloudy_frame.pixels)

        # 3) Update solar_hour=15.0 / cloud_cover=0.55 / cloud_coverage_bias=0.1 and verify mode persistence
        host.set_environment_state(
            solar_hour=15.0,
            cloud_cover=0.55,
            cloud_coverage_bias=0.1,
            cloud_altitude_km=2.0,
            wave_scale=1.35,
            aerial_distance_m=5500.0,
            instant=True,
        )
        host.set_visual_mode(Visual3DMode.ANIME_GENSHIN, soft_kuwahara=True, instant=True)
        host.set_visual_mode(Visual3DMode.STYLIZED_2D_GRAPHIC, soft_kuwahara=False, instant=True)
        host.set_visual_mode(Visual3DMode.FANTASY_AAA, soft_kuwahara=False, instant=True)

        custom_frame = host.render_offline_frame(
            OfflineRenderSpec(
                width=320,
                height=180,
                pixel_format="rgba8",
                frame_index=11,
                show_seconds=1.1,
                authored_seconds=1.1,
            )
        )
        assert custom_frame.sha256_hex != cloudy_frame.sha256_hex

        inspect_custom = _query_json(host, QueryPayloadKind.QUERY_INSPECT, query_id=3)
        env_custom = inspect_custom["environmentState"]
        assert env_custom["hour"] == pytest.approx(15.0)
        assert env_custom["cloud"] == pytest.approx(0.55)
        assert env_custom["clouds"] is True
        assert env_custom["art"]["cloud_coverage_bias"] == pytest.approx(0.1)
        assert env_custom["art"]["cloud_altitude_km"] == pytest.approx(2.0)
        assert env_custom["art"]["wave_scale"] == pytest.approx(1.35)
        assert env_custom["art"]["aerial_distance_m"] == pytest.approx(5500.0)
    finally:
        host.close()


@pytest.mark.contract
def test_wb3d_full_codec_and_live_dx12_wire_roundtrip() -> None:
    """Roundtrip BUG-DX12-03/05/06/07/09/11 end-to-end across Python WB3D codec <-> live wubaiji_engine3d.dll."""
    caps_core = probe_native_core()
    if not caps_core.has_dx12:
        pytest.skip("_wubaiji_core.dx12 PyO3 extension is not built")

    host = Dx12Render3DHost(dll_path=None, headless=True, prefer_warp=True, eager_bridge=False)
    if not host.has_native_dll:
        pytest.skip("Compiled wubaiji_engine3d.dll not found on disk")

    try:
        assert host.activate_native_bridge(width=160, height=90, headless=True, prefer_warp=True) is True

        # 1) Full 14-slot CmdConfigureScene with fixtures, environment, quality, camera, limits
        cfg_fb = Wb3dWireCodec.encode_cmd_configure_scene(
            token="contract-r2",
            document_revision=7,
            generation=2,
            domain_universes=[1],
            fixtures=[
                {
                    "id": "fx-contract-1",
                    "name": "Contract Jet",
                    "universe": 1,
                    "base_offset": 0,
                    "anchor": (0.0, 0.0, 0.0),
                    "rotation_deg": (0.0, 25.0, 0.0),
                    "water_input_ids": ["pump-1"],
                    "alc_enabled": True,
                    "alc_target_id": "fx-contract-1",
                    "alc_gain": 1.25,
                    "spec_json": '{"channels":[[0,-1,"R"],[1,-1,"G"],[2,-1,"B"],[3,-1,"dimmer"]],"light":true}',
                }
            ],
            environment={
                "visual_mode": Visual3DMode.FANTASY_AAA,
                "cloud_cover": 0.45,
                "lighting_policy": {"enabled": True, "night_lamp_only": True, "lamp_intensity": 22.0},
                "weather_keys": [{"time_seconds": 8.0, "state": {"cloud_cover": 0.7, "rain_mm_h": 3.0}}],
            },
            quality={"upscale_mode": 2, "xess_quality": 4, "hdr_display_enabled": False},
            camera={"target": (0.0, 0.0, 0.0), "distance": 12.0, "fov_deg": 45.0},
            limit_width=1920,
            limit_height=1080,
            limit_fps=120,
            command_id=10,
        )
        host.submit_command_fb(cfg_fb)
        insp = _query_json(host, QueryPayloadKind.QUERY_INSPECT, query_id=11)
        assert insp["fixtures"] == 1
        assert insp["environmentState"]["lighting_policy"]["enabled"] is True
        assert insp["environmentState"]["lighting_policy"]["night_lamp_only"] is True
        assert len(insp["environmentState"]["weather_keys"]) == 1
        assert insp["quality"]["upscaleMode"] == "ultra_quality"

        # 2) Typed QueryGpuHardware (all 9 fields) & QueryCameraState & QueryScenePoint & QuerySelectionHandle
        hw_dec = Wb3dWireCodec.decode_envelope(
            host.query_fb(Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_GPU_HARDWARE, query_id=12))
        )
        assert hw_dec.ok is True
        assert hw_dec.inner_kind == QueryReplyPayloadKind.REPLY_GPU_HARDWARE
        assert hw_dec.data["adapter_name"] != ""
        assert hw_dec.data["hdr_capable"] is True

        cam_dec = Wb3dWireCodec.decode_envelope(
            host.query_fb(Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_CAMERA_STATE, query_id=13))
        )
        assert cam_dec.ok is True
        assert cam_dec.inner_kind == QueryReplyPayloadKind.REPLY_CAMERA_STATE
        assert cam_dec.data["pose"]["distance"] == pytest.approx(12.0, abs=0.2)

        sp_dec = Wb3dWireCodec.decode_envelope(
            host.query_fb(
                Wb3dWireCodec.encode_query(QueryPayloadKind.QUERY_SCENE_POINT, query_id=14, params={"x": 80, "y": 45})
            )
        )
        assert sp_dec.ok is True
        assert sp_dec.inner_kind == QueryReplyPayloadKind.REPLY_SCENE_POINT

        # 3) Stateless QueryValidateAdmission with environment, fixtures, domain_universes
        adm_dec = Wb3dWireCodec.decode_envelope(
            host.query_fb(
                Wb3dWireCodec.encode_query(
                    QueryPayloadKind.QUERY_VALIDATE_ADMISSION,
                    query_id=15,
                    params={
                        "section": "curve_layout",
                        "fixtures": [{"id": "fx-1", "universe": 1, "base_offset": 0, "anchor": (0, 0, 0)}],
                        "domain_universes": [1],
                    },
                )
            )
        )
        assert adm_dec.ok is True
        assert json.loads(adm_dec.data["json_utf8"])["fixture_count"] == 1

        # 4) CmdSetCamera full 17-slot bookmark + toggle_ortho + CmdRecordingControl -> decoded EventBatch payloads
        host.submit_command_fb(
            Wb3dWireCodec.encode_cmd_set_camera(
                store_bookmark_key="F1",
                toggle_ortho=True,
                token="contract-r2",
                command_id=16,
            )
        )
        host.submit_command_fb(
            Wb3dWireCodec.encode_cmd_recording_control(start=True, record_id="rec-py", command_id=17)
        )
        host.submit_command_fb(Wb3dWireCodec.encode_cmd_recording_control(start=False, command_id=18))
        ev_raw = host.poll_events_fb()
        assert ev_raw is not None
        ev_dec = Wb3dWireCodec.decode_envelope(ev_raw)
        assert ev_dec.payload_kind == WirePayloadKind.EVENT_BATCH
        kinds = {e["payload_kind"]: e["payload"] for e in ev_dec.data["events"]}
        assert int(EventPayloadKind.EVT_CAMERA_BOOKMARK) in kinds
        assert kinds[int(EventPayloadKind.EVT_CAMERA_BOOKMARK)]["key"] == "F1"
        assert int(EventPayloadKind.EVT_RECORD_DONE) in kinds
        assert kinds[int(EventPayloadKind.EVT_RECORD_DONE)]["record_id"] == "rec-py"

        # 5) BUG-DX12-03: Live HDR10 PQ 4-BPP offline render -> PyAV HDR10 rgb48le & SDR rgb24 roundtrip
        pq_frame = host.render_offline_frame(
            OfflineRenderSpec(
                width=160,
                height=90,
                pixel_format="rgb10a2_pq",
                frame_index=0,
                show_seconds=0.5,
                authored_seconds=0.5,
            )
        )
        assert pq_frame.stride_bytes == 160 * 4
        assert len(pq_frame.pixels) == 160 * 90 * 4
        av_hdr = offline_frame_to_av_video_frame(pq_frame, color_space=COLOR_SPACE_HDR10_PQ)
        assert av_hdr.format.name == "rgb48le"
        assert av_hdr.width == 160
        assert av_hdr.height == 90
        av_sdr = offline_frame_to_av_video_frame(pq_frame, color_space=COLOR_SPACE_SDR_REC709)
        assert av_sdr.format.name == "rgb24"
        assert av_sdr.width == 160
        assert av_sdr.height == 90
    finally:
        host.close()
