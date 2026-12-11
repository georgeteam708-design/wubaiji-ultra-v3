"""Full WB3D FlatBuffers decoders for commands, queries, replies, and all 21 events.

Private submodule for `wubaiji.infrastructure._wb3d_wire`.
Matches `native/schemas/engine3d.fbs` (`namespace wubaiji.engine3d.wire;`).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from wubaiji.infrastructure._wb3d_wire_fb import (
    CommandPayloadKind,
    EventPayloadKind,
    QueryPayloadKind,
    QueryReplyPayloadKind,
    _FbTableView,
)


def decode_camera_pose(tbl: _FbTableView) -> dict[str, Any]:
    return {
        "eye": tbl.vec3f(0, (0.0, 0.0, 0.0)),
        "target": tbl.vec3f(1, (0.0, 0.0, 0.0)),
        "up": tbl.vec3f(2, (0.0, 1.0, 0.0)),
        "fov_deg": tbl.f32(3, 45.0),
        "yaw": tbl.f32(4, 0.0),
        "pitch": tbl.f32(5, 0.12),
        "roll": tbl.f32(6, 0.0),
        "distance": tbl.f32(7, 24.0),
        "ortho": tbl.bool(8, False),
    }


def decode_visual_object_ref(tbl: _FbTableView | None) -> dict[str, Any] | None:
    if tbl is None:
        return None
    return {
        "kind": tbl.u8(0, 0),
        "role": tbl.string(1, ""),
        "id": tbl.string(2, ""),
    }


def decode_fixture_pose_update(tbl: _FbTableView) -> dict[str, Any]:
    return {
        "fixture_id": tbl.string(0, ""),
        "position": tbl.vec3f(1, (0.0, 0.0, 0.0)),
        "rotation_deg": tbl.vec3f(2, (0.0, 0.0, 0.0)),
        "scale": tbl.f32(3, 1.0),
    }


def decode_fixture_rig_entry(tbl: _FbTableView) -> dict[str, Any]:
    return {
        "id": tbl.string(0, ""),
        "name": tbl.string(1, ""),
        "label": tbl.string(2, ""),
        "family": tbl.string(3, ""),
        "device_library_id": tbl.string(4, ""),
        "universe": tbl.u32(5, 0),
        "base_offset": tbl.i32(6, -1),
        "anchor": tbl.vec3f(7, (0.0, 0.0, 0.0)),
        "rotation_deg": tbl.vec3f(8, (0.0, 0.0, 0.0)),
        "light_mode": tbl.string(9, ""),
        "water_input_ids": tbl.string_vec(10),
        "pipe_loss": tbl.f32(11, 0.0),
        "check_valve_decay": tbl.f32(12, 0.0),
        "alc_enabled": tbl.bool(13, False),
        "alc_target_id": tbl.string(14, ""),
        "alc_gain": tbl.f32(15, 1.0),
        "move_in_dry": tbl.bool(16, False),
        "spec_json": tbl.string(17, ""),
    }


def decode_quality_config(tbl: _FbTableView) -> dict[str, Any]:
    return {
        "upscale_mode": tbl.u8(0, 1),
        "xess_quality": tbl.u8(1, 2),
        "fsr_quality": tbl.u8(2, 2),
        "frame_gen_enabled": tbl.bool(3, False),
        "rcas_sharpness": tbl.f32(4, 0.25),
        "render_scale": tbl.f32(5, 1.0),
        "shadow_quality": tbl.u8(6, 2),
        "particle_budget": tbl.u32(7, 250000),
        "hdr_display_enabled": tbl.bool(8, False),
        "max_fps": tbl.u32(9, 120),
        "b390_profile_json": tbl.string(10, ""),
    }


def _decode_weather_key(tbl: _FbTableView) -> dict[str, Any]:
    st_tbl = tbl.table(1)
    state: dict[str, Any] = {}
    if st_tbl is not None:
        state = {
            "wind_m_s": st_tbl.vec3f(0, (0.0, 0.0, 0.0)),
            "rain_mm_h": st_tbl.f32(1, 0.0),
            "wetness": st_tbl.f32(2, 0.0),
            "fog_extinction_per_m": st_tbl.f32(3, 0.0),
            "cloud_cover": st_tbl.f32(4, 0.0),
            "gust_amplitude_m_s": st_tbl.f32(5, 0.0),
        }
    return {"time_seconds": tbl.f64(0, 0.0), "state": state}


def decode_environment_config(env_tbl: _FbTableView) -> dict[str, Any]:
    out: dict[str, Any] = {
        "visual_mode": env_tbl.u8(0, 0),
        "soft_kuwahara": env_tbl.bool(1, False),
        "hdr_preview": env_tbl.bool(2, True),
        "solar_hour": env_tbl.f32(3, 10.5),
        "day_length_seconds": env_tbl.f32(4, 0.0),
        "azimuth_radians": env_tbl.f32(5, 0.4),
        "sunlight_scale": env_tbl.f32(6, 1.0),
        "water_body_color": env_tbl.vec3f(7, (0.025, 0.24, 0.30)),
        "cloud_cover": env_tbl.f32(8, 0.0),
        "fog_extinction": env_tbl.f32(9, 0.0),
        "rain_mm_h": env_tbl.f32(10, 0.0),
        "wind_xz": env_tbl.vec2f(11, (0.0, 0.0)),
        "snow_density": env_tbl.f32(12, 0.0),
        "wetness": env_tbl.f32(13, 0.0),
        "gust_amplitude": env_tbl.f32(14, 0.0),
        "gust_period_seconds": env_tbl.f32(15, 8.0),
        "atmosphere_enabled": env_tbl.bool(16, True),
        "rain_enabled": env_tbl.bool(17, True),
        "water_y": env_tbl.f32(18, -0.02),
        "contact_splash": env_tbl.bool(19, True),
        "wind_enabled": env_tbl.bool(20, False),
        "water_enabled": env_tbl.bool(21, True),
        "reflection_enabled": env_tbl.bool(22, True),
        "rain_quality": env_tbl.i32(23, 1),
        "clouds_enabled": env_tbl.bool(24, True),
        "device_overlay": env_tbl.bool(25, True),
    }
    art_tbl = env_tbl.table(26)
    if art_tbl is not None:
        out["art"] = {
            "sky": art_tbl.bool(0, True),
            "weather": art_tbl.bool(1, True),
            "ocean": art_tbl.bool(2, True),
            "cloud_coverage_bias": art_tbl.f32(3, 0.0),
            "cloud_altitude_km": art_tbl.f32(4, 1.4),
            "wave_scale": art_tbl.f32(5, 1.0),
            "aerial": art_tbl.bool(6, False),
            "aerial_distance_m": art_tbl.f32(7, 4200.0),
            "stars": art_tbl.bool(8, True),
            "aurora": art_tbl.bool(9, False),
            "moon": art_tbl.bool(10, True),
        }
    lp_tbl = env_tbl.table(27)
    if lp_tbl is not None:
        out["lighting_policy"] = {
            "enabled": lp_tbl.bool(0, False),
            "integrated_lamps": lp_tbl.bool(1, True),
            "lamp_intensity": lp_tbl.f32(2, 10.0),
            "range_m": lp_tbl.f32(3, 22.0),
            "inner_degrees": lp_tbl.f32(4, 25.0),
            "outer_degrees": lp_tbl.f32(5, 60.0),
            "source_radius_m": lp_tbl.f32(6, 0.15),
            "source_response": lp_tbl.f32(7, 0.18),
            "volume_response": lp_tbl.f32(8, 1.0),
            "night_lamp_only": lp_tbl.bool(9, False),
        }
    wk_tables = env_tbl.table_vec(28)
    if wk_tables:
        out["weather_keys"] = [_decode_weather_key(k) for k in wk_tables]
    wn_tbl = env_tbl.table(29)
    if wn_tbl is not None:
        out["imported_water_normal"] = {
            "path": wn_tbl.string(0, ""),
            "origin": wn_tbl.vec2f(1, (0.0, 0.0)),
            "tangent_u": wn_tbl.vec2f(2, (1.0, 0.0)),
            "tangent_v": wn_tbl.vec2f(3, (0.0, 1.0)),
            "inverse_period": wn_tbl.vec2f(4, (1.0, 1.0)),
            "bump_scale": wn_tbl.f32(5, 0.0),
        }
    return out


# ── Command Payload Decoders ─────────────────────────────────────────────────


def _dec_cmd_configure_scene(body: _FbTableView) -> dict[str, Any]:
    data: dict[str, Any] = {
        "scene_token": body.string(0, ""),
        "document_revision": body.u64(1, 0),
        "generation": body.u64(2, 0),
        "domain_universes": body.u32_vec(3),
        "fixtures": [decode_fixture_rig_entry(f) for f in body.table_vec(4)],
        "show_idle": body.bool(8, True),
        "ordered_control_delivery": body.bool(9, False),
        "rig_models_json": body.string(10, ""),
        "limit_width": body.u32(11, 0),
        "limit_height": body.u32(12, 0),
        "limit_fps": body.u32(13, 0),
    }
    env_tbl = body.table(5)
    if env_tbl is not None:
        data["environment"] = decode_environment_config(env_tbl)
    qual_tbl = body.table(6)
    if qual_tbl is not None:
        data["quality"] = decode_quality_config(qual_tbl)
    cam_tbl = body.table(7)
    if cam_tbl is not None:
        data["camera"] = decode_camera_pose(cam_tbl)
    return data


def _dec_cmd_upsert_fixture(body: _FbTableView) -> dict[str, Any]:
    fix_tbl = body.table(0)
    return {"fixture": decode_fixture_rig_entry(fix_tbl) if fix_tbl is not None else None}


def _dec_cmd_move_fixtures(body: _FbTableView) -> dict[str, Any]:
    return {
        "updates": [decode_fixture_pose_update(u) for u in body.table_vec(0)],
        "commit_undo": body.bool(1, True),
    }


def _dec_cmd_set_selection(body: _FbTableView) -> dict[str, Any]:
    out: dict[str, Any] = {
        "fixture_ids": body.string_vec(0),
        "selection_mode": body.u8(2, 0),
        "isolate_selected": body.bool(3, False),
        "has_isolate_flag": body.bool(4, False),
    }
    vo = decode_visual_object_ref(body.table(1))
    if vo is not None:
        out["visual_object"] = vo
    return out


def _dec_cmd_box_select(body: _FbTableView) -> dict[str, Any]:
    return {
        "x0": body.f32(0, 0.0),
        "y0": body.f32(1, 0.0),
        "x1": body.f32(2, 0.0),
        "y1": body.f32(3, 0.0),
        "modifiers": body.u32(4, 0),
    }


def _dec_cmd_set_camera(body: _FbTableView) -> dict[str, Any]:
    out: dict[str, Any] = {
        "has_preset": body.bool(1, False),
        "preset": body.u8(2, 0),
        "frame_all": body.bool(3, False),
        "frame_selection": body.bool(4, False),
        "frame_model_id": body.string(5, ""),
        "store_bookmark_key": body.string(7, ""),
        "recall_bookmark_key": body.string(8, ""),
        "toggle_ortho": body.bool(9, False),
        "set_lock_to_view": body.bool(10, False),
        "lock_to_view": body.bool(11, False),
        "toggle_export_camera_view": body.bool(12, False),
        "set_walk_fly": body.bool(13, False),
        "walk_fly": body.bool(14, False),
        "set_underwater_inspect": body.bool(15, False),
        "underwater_inspect": body.bool(16, False),
    }
    pose_tbl = body.table(0)
    if pose_tbl is not None:
        out["pose"] = decode_camera_pose(pose_tbl)
    bms = body.table_vec(6)
    if bms:
        out["bookmarks"] = [
            {"key": bm.string(0, ""), "pose": decode_camera_pose(p) if (p := bm.table(1)) is not None else None}
            for bm in bms
        ]
    return out


def _dec_cmd_set_environment(body: _FbTableView) -> dict[str, Any]:
    data: dict[str, Any] = {}
    env_tbl = body.table(0)
    if env_tbl is not None:
        data.update(decode_environment_config(env_tbl))
    data["mode_transition_instant"] = body.bool(1, False)
    data["mode_transition_override"] = body.f32(2, -1.0)
    return data


def _dec_cmd_set_quality(body: _FbTableView) -> dict[str, Any]:
    qual_tbl = body.table(0)
    return {"quality": decode_quality_config(qual_tbl) if qual_tbl is not None else {}}


def _dec_cmd_set_viewport_tools(body: _FbTableView) -> dict[str, Any]:
    out: dict[str, Any] = {
        "has_tool": body.bool(0, False),
        "tool": body.u8(1, 0),
        "cancel_tool": body.bool(2, False),
        "has_transform_space": body.bool(3, False),
        "transform_space": body.u8(4, 0),
        "has_pivot_mode": body.bool(5, False),
        "pivot_mode": body.u8(6, 0),
        "has_cad_precision": body.bool(7, False),
        "cad_precision_m": body.f32(8, 0.05),
        "has_overlays_mask": body.bool(9, False),
        "overlays_mask": body.u32(10, 0xFFFFFFFF),
        "has_category_visibility_mask": body.bool(11, False),
        "category_visibility_mask": body.u32(12, 0xFFFFFFFF),
        "has_show_idle": body.bool(14, False),
        "show_idle": body.bool(15, True),
        "has_names_visible": body.bool(16, False),
        "names_visible": body.bool(17, False),
        "clear_hover_preview": body.bool(18, False),
        "has_live_mode": body.bool(19, False),
        "live_mode": body.bool(20, False),
    }
    sf = body.table(13)
    if sf is not None:
        out["safe_frame"] = {
            "enabled": sf.bool(0, False),
            "aspect_ratio": sf.f32(1, 1.7777778),
            "opacity": sf.f32(2, 0.55),
        }
    return out


def _dec_cmd_offline_video_control(body: _FbTableView) -> dict[str, Any]:
    return {
        "action": body.u8(0, 7),
        "job_id": body.string(1, ""),
        "width": body.u32(2, 1920),
        "height": body.u32(3, 1080),
        "fps": body.f32(4, 60.0),
        "hdr": body.bool(5, False),
        "hdr_white_nits": body.f32(6, 203.0),
        "hdr_peak_nits": body.f32(7, 1000.0),
        "freeze_xess_fg": body.bool(8, True),
        "show_seconds": body.f64(9, 0.0),
        "authored_seconds": body.f64(10, 0.0),
        "frame_index": body.i64(11, 0),
    }


def _dec_cmd_recording_control(body: _FbTableView) -> dict[str, Any]:
    return {"start": body.bool(0, False), "record_id": body.string(1, "")}


_CMD_DECODERS: dict[int, Callable[[_FbTableView], dict[str, Any]]] = {
    int(CommandPayloadKind.CMD_CONFIGURE_SCENE): _dec_cmd_configure_scene,
    int(CommandPayloadKind.CMD_UPSERT_FIXTURE): _dec_cmd_upsert_fixture,
    int(CommandPayloadKind.CMD_MOVE_FIXTURES): _dec_cmd_move_fixtures,
    int(CommandPayloadKind.CMD_SET_SELECTION): _dec_cmd_set_selection,
    int(CommandPayloadKind.CMD_BOX_SELECT): _dec_cmd_box_select,
    int(CommandPayloadKind.CMD_SET_CAMERA): _dec_cmd_set_camera,
    int(CommandPayloadKind.CMD_SET_ENVIRONMENT): _dec_cmd_set_environment,
    int(CommandPayloadKind.CMD_SET_QUALITY): _dec_cmd_set_quality,
    int(CommandPayloadKind.CMD_SET_VIEWPORT_TOOLS): _dec_cmd_set_viewport_tools,
    int(CommandPayloadKind.CMD_OFFLINE_VIDEO_CONTROL): _dec_cmd_offline_video_control,
    int(CommandPayloadKind.CMD_RECORDING_CONTROL): _dec_cmd_recording_control,
}


def decode_command_payload(kind: int, body: _FbTableView | None) -> dict[str, Any]:
    if body is None:
        return {}
    decoder = _CMD_DECODERS.get(kind)
    return decoder(body) if decoder is not None else {}


# ── Query Payload Decoders ───────────────────────────────────────────────────


def decode_query_payload(kind: int, body: _FbTableView | None) -> dict[str, Any]:
    if body is None:
        return {}
    if kind == QueryPayloadKind.QUERY_DEVICE_LIBRARY_CATALOG:
        return {"family_filter": body.string(0, "")}
    if kind == QueryPayloadKind.QUERY_VALIDATE_ADMISSION:
        out: dict[str, Any] = {
            "section": body.string(0, ""),
            "fixtures": [decode_fixture_rig_entry(f) for f in body.table_vec(2)],
            "domain_universes": body.u32_vec(3),
            "packet_capacity": body.u64(4, 262144),
            "fixed_step_seconds": body.f64(5, 1.0 / 120.0),
            "maximum_ports": body.u32(6, 65536),
            "payload_json": body.string(7, ""),
        }
        env_tbl = body.table(1)
        if env_tbl is not None:
            out["environment"] = decode_environment_config(env_tbl)
        return out
    if kind == QueryPayloadKind.QUERY_HIT_TEST:
        return {
            "x": body.f32(0, 0.0),
            "y": body.f32(1, 0.0),
            "include_asset": body.bool(2, True),
            "operator_mode": body.bool(3, False),
        }
    if kind == QueryPayloadKind.QUERY_SCENE_POINT:
        return {"x": body.f32(0, 0.0), "y": body.f32(1, 0.0)}
    if kind == QueryPayloadKind.QUERY_FRAME_TIMING:
        return {"reset": body.bool(0, False)}
    if kind == QueryPayloadKind.QUERY_CONTROL_PRESENT_RECEIPTS:
        return {"after_cursor": body.u64(0, 0), "limit": body.u32(1, 64)}
    if kind == QueryPayloadKind.QUERY_SNAPSHOT_PNG:
        return {"width": body.u32(0, 0), "height": body.u32(1, 0)}
    if kind == QueryPayloadKind.QUERY_OPERATOR_READ_3D:
        return {
            "request_id": body.string(0, ""),
            "include_fixtures": body.bool(1, True),
            "include_visuals": body.bool(2, True),
        }
    return {}


# ── Query Reply Payload Decoders (ALL 7 variants) ────────────────────────────


def _dec_reply_camera_state(body: _FbTableView) -> dict[str, Any]:
    pose_tbl = body.table(0)
    return {
        "pose": decode_camera_pose(pose_tbl) if pose_tbl is not None else None,
        "moving": body.bool(1, False),
        "authored": body.bool(2, False),
        "walk_fly": body.bool(3, False),
    }


def _dec_reply_hit_test(body: _FbTableView) -> dict[str, Any]:
    return {
        "hit": body.bool(0, False),
        "fixture_id": body.string(1, ""),
        "asset_id": body.string(2, ""),
        "visual_object": decode_visual_object_ref(body.table(3)),
        "world_point": body.vec3f(4, (0.0, 0.0, 0.0)),
        "distance_m": body.f32(5, 0.0),
    }


def _dec_reply_scene_point(body: _FbTableView) -> dict[str, Any]:
    return {
        "valid": body.bool(0, False),
        "point": body.vec3f(1, (0.0, 0.0, 0.0)),
    }


def _dec_reply_selection_handle(body: _FbTableView) -> dict[str, Any]:
    return {
        "visible": body.bool(0, False),
        "screen_xy": body.vec2f(1, (0.0, 0.0)),
    }


def _dec_reply_gpu_hardware(body: _FbTableView) -> dict[str, Any]:
    return {
        "adapter_name": body.string(0, ""),
        "vendor_id": body.u32(1, 0),
        "device_id": body.u32(2, 0),
        "dedicated_vram_mb": body.u64(3, 0),
        "is_warp": body.bool(4, False),
        "hdr_capable": body.bool(5, False),
        "xess_available": body.bool(6, False),
        "xess_fg_available": body.bool(7, False),
        "fsr3_available": body.bool(8, False),
    }


def _dec_reply_snapshot_png(body: _FbTableView) -> dict[str, Any]:
    return {
        "width": body.u32(0, 0),
        "height": body.u32(1, 0),
        "png_bytes": body.bytes_vec(2),
        "sha256_hex": body.string(3, ""),
    }


def _dec_reply_generic_json(body: _FbTableView) -> dict[str, Any]:
    return {"json_utf8": body.string(0, "")}


_REPLY_DECODERS: dict[int, Callable[[_FbTableView], dict[str, Any]]] = {
    int(QueryReplyPayloadKind.REPLY_CAMERA_STATE): _dec_reply_camera_state,
    int(QueryReplyPayloadKind.REPLY_HIT_TEST): _dec_reply_hit_test,
    int(QueryReplyPayloadKind.REPLY_SCENE_POINT): _dec_reply_scene_point,
    int(QueryReplyPayloadKind.REPLY_SELECTION_HANDLE): _dec_reply_selection_handle,
    int(QueryReplyPayloadKind.REPLY_GPU_HARDWARE): _dec_reply_gpu_hardware,
    int(QueryReplyPayloadKind.REPLY_SNAPSHOT_PNG): _dec_reply_snapshot_png,
    int(QueryReplyPayloadKind.REPLY_GENERIC_JSON): _dec_reply_generic_json,
}


def decode_reply_payload(kind: int, body: _FbTableView | None) -> dict[str, Any]:
    if body is None:
        return {}
    decoder = _REPLY_DECODERS.get(kind)
    return decoder(body) if decoder is not None else {}


# ── Event Payload Decoders (ALL 21 variants) ─────────────────────────────────


def _dec_evt_ready(b: _FbTableView) -> dict[str, Any]:
    return {
        "token": b.string(0, ""),
        "backend": b.string(1, ""),
        "adapter_name": b.string(2, ""),
        "is_warp": b.bool(3, False),
    }


def _dec_evt_capabilities(b: _FbTableView) -> dict[str, Any]:
    return {
        "hdr_capable": b.bool(0, False),
        "xess_available": b.bool(1, False),
        "xess_fg_available": b.bool(2, False),
        "fsr3_available": b.bool(3, False),
        "offline_video_supported": b.bool(4, True),
        "supported_modes": b.u8_vec(5),
    }


def _dec_evt_ack(b: _FbTableView) -> dict[str, Any]:
    return {
        "token": b.string(0, ""),
        "sequence": b.i64(1, 0),
        "tick": b.i64(2, 0),
        "applied_frames": b.u64(3, 0),
    }


def _dec_evt_camera_changed(b: _FbTableView) -> dict[str, Any]:
    pose = b.table(0)
    return {
        "pose": decode_camera_pose(pose) if pose is not None else None,
        "authored": b.bool(1, False),
    }


def _dec_evt_camera_bookmark(b: _FbTableView) -> dict[str, Any]:
    pose = b.table(2)
    return {
        "key": b.string(0, ""),
        "action": b.string(1, ""),
        "pose": decode_camera_pose(pose) if pose is not None else None,
    }


def _dec_evt_selection_changed(b: _FbTableView) -> dict[str, Any]:
    return {
        "fixture_ids": b.string_vec(0),
        "visual_object": decode_visual_object_ref(b.table(1)),
    }


def _dec_evt_selection_handle(b: _FbTableView) -> dict[str, Any]:
    return {
        "visible": b.bool(0, False),
        "screen_xy": b.vec2f(1, (0.0, 0.0)),
    }


def _dec_evt_fixture_transform(b: _FbTableView) -> dict[str, Any]:
    return {
        "updates": [decode_fixture_pose_update(u) for u in b.table_vec(0)],
        "commit": b.bool(1, False),
        "operation": b.string(2, ""),
    }


def _dec_evt_fixture_upserted(b: _FbTableView) -> dict[str, Any]:
    return {"fixture_id": b.string(0, "")}


def _dec_evt_visual_object_event(b: _FbTableView) -> dict[str, Any]:
    return {
        "ref": decode_visual_object_ref(b.table(0)),
        "transformed": b.bool(1, False),
        "position": b.vec3f(2, (0.0, 0.0, 0.0)),
        "rotation_deg": b.vec3f(3, (0.0, 0.0, 0.0)),
    }


def _dec_evt_scene_asset_event(b: _FbTableView) -> dict[str, Any]:
    return {
        "asset_id": b.string(0, ""),
        "transformed": b.bool(1, False),
        "position": b.vec3f(2, (0.0, 0.0, 0.0)),
        "rotation_deg": b.vec3f(3, (0.0, 0.0, 0.0)),
        "scale": b.vec3f(4, (1.0, 1.0, 1.0)),
    }


def _dec_evt_library_drop(b: _FbTableView) -> dict[str, Any]:
    return {
        "device_library_id": b.string(0, ""),
        "world_position": b.vec3f(1, (0.0, 0.0, 0.0)),
        "screen_xy": b.vec2f(2, (0.0, 0.0)),
    }


def _dec_evt_models_ready(b: _FbTableView) -> dict[str, Any]:
    return {
        "loaded_count": b.u32(0, 0),
        "failed_count": b.u32(1, 0),
    }


def _dec_evt_programme_visual_ready(b: _FbTableView) -> dict[str, Any]:
    return {
        "token": b.string(0, ""),
        "programme_id": b.string(1, ""),
        "revision": b.u64(2, 0),
        "ok": b.bool(3, True),
        "summary_json": b.string(4, ""),
    }


def _dec_evt_stats(b: _FbTableView) -> dict[str, Any]:
    return {
        "fps": b.f32(0, 0.0),
        "frame_ms": b.f32(1, 0.0),
        "gpu_ms": b.f32(2, 0.0),
        "draw_calls": b.u32(3, 0),
        "active_particles": b.u32(4, 0),
        "vram_used_mb": b.f32(5, 0.0),
        "upscaler_active": b.u8(6, 0),
        "visual_mode": b.u8(7, 0),
    }


def _dec_evt_viewport_ux_state(b: _FbTableView) -> dict[str, Any]:
    return {
        "tool": b.u8(0, 0),
        "transform_space": b.u8(1, 0),
        "pivot_mode": b.u8(2, 0),
        "selection_mode": b.u8(3, 0),
        "ortho": b.bool(4, False),
        "walk_fly": b.bool(5, False),
        "isolated_count": b.u32(6, 0),
        "lock_camera_to_view": b.bool(7, False),
        "export_camera_view": b.bool(8, False),
        "underwater_inspect": b.bool(9, False),
        "modal_operation": b.string(10, ""),
        "modal_axis": b.i32(11, -1),
        "modal_numeric": b.string(12, ""),
    }


def _dec_evt_axis_gizmo_snap(b: _FbTableView) -> dict[str, Any]:
    return {"preset": b.u8(0, 0)}


def _dec_evt_record_done(b: _FbTableView) -> dict[str, Any]:
    return {
        "record_id": b.string(0, ""),
        "frame_count": b.u64(1, 0),
        "ok": b.bool(2, True),
    }


def _dec_evt_device_recovered(b: _FbTableView) -> dict[str, Any]:
    return {"attempt": b.u32(0, 0)}


def _dec_evt_error(b: _FbTableView) -> dict[str, Any]:
    return {
        "code": b.string(0, ""),
        "message": b.string(1, ""),
    }


def _dec_evt_generic_json(b: _FbTableView) -> dict[str, Any]:
    return {
        "slot": b.string(0, ""),
        "payload_json": b.string(1, ""),
    }


_EVENT_DECODERS: dict[int, Callable[[_FbTableView], dict[str, Any]]] = {
    int(EventPayloadKind.EVT_READY): _dec_evt_ready,
    int(EventPayloadKind.EVT_CAPABILITIES): _dec_evt_capabilities,
    int(EventPayloadKind.EVT_ACK): _dec_evt_ack,
    int(EventPayloadKind.EVT_CAMERA_CHANGED): _dec_evt_camera_changed,
    int(EventPayloadKind.EVT_CAMERA_BOOKMARK): _dec_evt_camera_bookmark,
    int(EventPayloadKind.EVT_SELECTION_CHANGED): _dec_evt_selection_changed,
    int(EventPayloadKind.EVT_SELECTION_HANDLE): _dec_evt_selection_handle,
    int(EventPayloadKind.EVT_FIXTURE_TRANSFORM): _dec_evt_fixture_transform,
    int(EventPayloadKind.EVT_FIXTURE_UPSERTED): _dec_evt_fixture_upserted,
    int(EventPayloadKind.EVT_VISUAL_OBJECT_EVENT): _dec_evt_visual_object_event,
    int(EventPayloadKind.EVT_SCENE_ASSET_EVENT): _dec_evt_scene_asset_event,
    int(EventPayloadKind.EVT_LIBRARY_DROP): _dec_evt_library_drop,
    int(EventPayloadKind.EVT_MODELS_READY): _dec_evt_models_ready,
    int(EventPayloadKind.EVT_PROGRAMME_VISUAL_READY): _dec_evt_programme_visual_ready,
    int(EventPayloadKind.EVT_STATS): _dec_evt_stats,
    int(EventPayloadKind.EVT_VIEWPORT_UX_STATE): _dec_evt_viewport_ux_state,
    int(EventPayloadKind.EVT_AXIS_GIZMO_SNAP): _dec_evt_axis_gizmo_snap,
    int(EventPayloadKind.EVT_RECORD_DONE): _dec_evt_record_done,
    int(EventPayloadKind.EVT_DEVICE_RECOVERED): _dec_evt_device_recovered,
    int(EventPayloadKind.EVT_ERROR): _dec_evt_error,
    int(EventPayloadKind.EVT_GENERIC_JSON): _dec_evt_generic_json,
}


def decode_event_payload(kind: int, body: _FbTableView | None) -> dict[str, Any]:
    if body is None:
        return {}
    decoder = _EVENT_DECODERS.get(kind)
    return decoder(body) if decoder is not None else {}


__all__ = [
    "decode_camera_pose",
    "decode_command_payload",
    "decode_environment_config",
    "decode_event_payload",
    "decode_fixture_pose_update",
    "decode_fixture_rig_entry",
    "decode_quality_config",
    "decode_query_payload",
    "decode_reply_payload",
    "decode_visual_object_ref",
]
