"""Spec-compliant pure-Python FlatBuffers "WB3D" wire codec (schema v3, zero JS strings).

Matches `native/schemas/engine3d.fbs` (`namespace wubaiji.engine3d.wire;`).
"""

from __future__ import annotations

import struct
from collections.abc import Mapping, Sequence
from typing import Any, Final

from wubaiji.domain.enums import Visual3DMode
from wubaiji.infrastructure._wb3d_wire_decode import (
    decode_command_payload,
    decode_environment_config,
    decode_event_payload,
    decode_query_payload,
    decode_reply_payload,
)
from wubaiji.infrastructure._wb3d_wire_fb import (
    WB3D_FILE_IDENTIFIER,
    WB3D_SCHEMA_VERSION,
    CommandPayloadKind,
    DecodedWb3dEnvelope,
    EventPayloadKind,
    QueryPayloadKind,
    QueryReplyPayloadKind,
    WirePayloadKind,
    _FbBuilder,
    _FbTableView,
)
from wubaiji.infrastructure._wb3d_wire_tables import (
    ENVIRONMENT_ART_KEYS,
    LIGHTING_POLICY_KEYS,
    apply_lighting_source_preset,
    as_vec2,
    as_vec3,
    as_vec4,
    build_camera_bookmark,
    build_camera_pose,
    build_environment_art,
    build_environment_config,
    build_fixture_pose_update,
    build_fixture_rig_entry,
    build_lighting_policy,
    build_quality_config,
    build_visual_object_ref,
    default_environment_art,
    default_environment_state,
    default_lighting_policy,
    normalize_environment_art,
    normalize_lighting_policy,
)

_REQUIRED_FIELD_COMMANDS: Final[frozenset[CommandPayloadKind]] = frozenset(
    {
        CommandPayloadKind.CMD_CONFIGURE_SCENE,
        CommandPayloadKind.CMD_UPSERT_FIXTURE,
        CommandPayloadKind.CMD_MOVE_FIXTURES,
        CommandPayloadKind.CMD_SET_ENVIRONMENT,
        CommandPayloadKind.CMD_SET_QUALITY,
    }
)


class Wb3dWireCodec:
    """Encoder & decoder for `native/schemas/engine3d.fbs` (`"WB3D"`, schema v3, zero JS strings)."""

    @staticmethod
    def has_wb3d_identifier(payload: bytes) -> bool:
        return len(payload) >= 8 and payload[4:8] == WB3D_FILE_IDENTIFIER

    @staticmethod
    def _wrap_envelope(b: _FbBuilder, kind: WirePayloadKind, payload_off: int) -> bytes:
        b.start_table(3)
        b.add_u32(0, WB3D_SCHEMA_VERSION, default=0, force=True)
        b.add_u8(1, int(kind), default=0, force=True)
        b.add_offset(2, payload_off)
        env_off = b.end_table()
        return b.finish(env_off, WB3D_FILE_IDENTIFIER)

    @classmethod
    def _wrap_command(
        cls,
        b: _FbBuilder,
        *,
        command_id: int,
        token: str,
        kind: CommandPayloadKind,
        payload_off: int,
    ) -> bytes:
        tok_off = b.create_string(token) if token else 0
        b.start_table(4)
        b.add_u64(0, command_id, default=0)
        b.add_offset(1, tok_off)
        b.add_u8(2, int(kind), default=0, force=True)
        b.add_offset(3, payload_off)
        cmd_off = b.end_table()
        return cls._wrap_envelope(b, WirePayloadKind.ENGINE_COMMAND, cmd_off)

    @classmethod
    def _wrap_query(
        cls,
        b: _FbBuilder,
        *,
        query_id: int,
        kind: QueryPayloadKind,
        payload_off: int,
    ) -> bytes:
        b.start_table(3)
        b.add_u64(0, query_id, default=0)
        b.add_u8(1, int(kind), default=0, force=True)
        b.add_offset(2, payload_off)
        q_off = b.end_table()
        return cls._wrap_envelope(b, WirePayloadKind.ENGINE_QUERY, q_off)

    # ── Command Encoders (All 14 CommandPayload variants) ────────────────────

    @staticmethod
    def _build_environment_art(b: _FbBuilder, art: Mapping[str, Any] | None) -> int:
        return build_environment_art(b, art)

    @staticmethod
    def _build_lighting_policy(b: _FbBuilder, lighting_policy: Mapping[str, Any] | None) -> int:
        return build_lighting_policy(b, lighting_policy)

    @classmethod
    def encode_cmd_set_environment(
        cls,
        *,
        visual_mode: Visual3DMode = Visual3DMode.FANTASY_AAA,
        soft_kuwahara: bool = False,
        hdr_preview: bool = True,
        solar_hour: float = 10.5,
        day_length_seconds: float = 0.0,
        azimuth_radians: float = 0.4,
        sunlight_scale: float = 1.0,
        water_body_color: Sequence[float] = (0.025, 0.24, 0.30),
        cloud_cover: float = 0.45,
        fog_extinction: float = 0.0,
        rain_mm_h: float = 0.0,
        wind_xz: Sequence[float] = (0.0, 0.0),
        snow_density: float = 0.0,
        wetness: float = 0.0,
        gust_amplitude: float = 0.0,
        gust_period_seconds: float = 8.0,
        atmosphere_enabled: bool = True,
        rain_enabled: bool = True,
        water_y: float = -0.02,
        contact_splash: bool = True,
        wind_enabled: bool = False,
        water_enabled: bool = True,
        reflection_enabled: bool = True,
        rain_quality: int = 1,
        clouds_enabled: bool = True,
        device_overlay: bool = True,
        art: Mapping[str, Any] | None = None,
        lighting_policy: Mapping[str, Any] | None = None,
        instant: bool = False,
        mode_transition_override: float = -1.0,
        token: str = "",
        command_id: int = 0,
        weather_keys: Sequence[Mapping[str, Any]] | None = None,
        imported_water_normal: Mapping[str, Any] | None = None,
    ) -> bytes:
        b = _FbBuilder(initial_size=512)
        env_off = build_environment_config(
            b,
            {
                "visual_mode": visual_mode,
                "soft_kuwahara": soft_kuwahara,
                "hdr_preview": hdr_preview,
                "solar_hour": solar_hour,
                "day_length_seconds": day_length_seconds,
                "azimuth_radians": azimuth_radians,
                "sunlight_scale": sunlight_scale,
                "water_body_color": water_body_color,
                "cloud_cover": cloud_cover,
                "fog_extinction": fog_extinction,
                "rain_mm_h": rain_mm_h,
                "wind_xz": wind_xz,
                "snow_density": snow_density,
                "wetness": wetness,
                "gust_amplitude": gust_amplitude,
                "gust_period_seconds": gust_period_seconds,
                "atmosphere_enabled": atmosphere_enabled,
                "rain_enabled": rain_enabled,
                "water_y": water_y,
                "contact_splash": contact_splash,
                "wind_enabled": wind_enabled,
                "water_enabled": water_enabled,
                "reflection_enabled": reflection_enabled,
                "rain_quality": rain_quality,
                "clouds_enabled": clouds_enabled,
                "device_overlay": device_overlay,
                "art": art,
                "lighting_policy": lighting_policy,
                "weather_keys": weather_keys,
                "imported_water_normal": imported_water_normal,
            },
        )
        b.start_table(3)
        b.add_offset(0, env_off)
        b.add_bool(1, bool(instant), default=False)
        b.add_f32(2, float(mode_transition_override), default=-1.0)
        cmd_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_SET_ENVIRONMENT,
            payload_off=cmd_off,
        )

    @classmethod
    def encode_cmd_configure_scene(
        cls,
        *,
        token: str,
        document_revision: int = 0,
        generation: int = 0,
        domain_universes: Sequence[int] = (),
        show_idle: bool = True,
        ordered_control_delivery: bool = False,
        rig_models_json: str = "",
        command_id: int = 0,
        fixtures: Sequence[Mapping[str, Any]] = (),
        environment: Mapping[str, Any] | None = None,
        quality: Mapping[str, Any] | None = None,
        camera: Mapping[str, Any] | None = None,
        limit_width: int = 0,
        limit_height: int = 0,
        limit_fps: int = 0,
    ) -> bytes:
        b = _FbBuilder(initial_size=1024)
        tok_off = b.create_string(token)
        dom_off = b.create_u32_vector(domain_universes) if domain_universes else 0
        fix_off = b.create_offset_vector([build_fixture_rig_entry(b, f) for f in fixtures]) if fixtures else 0
        env_off = build_environment_config(b, environment) if environment is not None else 0
        qual_off = build_quality_config(b, quality) if quality is not None else 0
        cam_off = build_camera_pose(b, camera) if camera is not None else 0
        rig_off = b.create_string(rig_models_json) if rig_models_json else 0

        b.start_table(14)
        b.add_offset(0, tok_off)
        b.add_u64(1, document_revision, default=0)
        b.add_u64(2, generation, default=0)
        b.add_offset(3, dom_off)
        b.add_offset(4, fix_off)
        b.add_offset(5, env_off)
        b.add_offset(6, qual_off)
        b.add_offset(7, cam_off)
        b.add_bool(8, show_idle, default=True)
        b.add_bool(9, ordered_control_delivery, default=False)
        b.add_offset(10, rig_off)
        b.add_u32(11, max(0, int(limit_width)), default=0)
        b.add_u32(12, max(0, int(limit_height)), default=0)
        b.add_u32(13, max(0, int(limit_fps)), default=0)
        cfg_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_CONFIGURE_SCENE,
            payload_off=cfg_off,
        )

    @classmethod
    def encode_cmd_upsert_fixture(
        cls,
        fixture: Mapping[str, Any],
        *,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        fix_off = build_fixture_rig_entry(b, fixture)
        b.start_table(1)
        b.add_offset(0, fix_off)
        cmd_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_UPSERT_FIXTURE,
            payload_off=cmd_off,
        )

    @classmethod
    def encode_cmd_move_fixtures(
        cls,
        updates: Sequence[Mapping[str, Any]],
        *,
        commit_undo: bool = True,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        upd_vec = b.create_offset_vector([build_fixture_pose_update(b, u) for u in updates])
        b.start_table(2)
        b.add_offset(0, upd_vec)
        b.add_bool(1, bool(commit_undo), default=True)
        cmd_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_MOVE_FIXTURES,
            payload_off=cmd_off,
        )

    @classmethod
    def encode_cmd_set_selection(
        cls,
        fixture_ids: Sequence[str],
        *,
        selection_mode: int = 0,
        isolate_selected: bool | None = None,
        visual_object: Mapping[str, Any] | None = None,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        ids_off = b.create_string_vector(fixture_ids)
        vo_off = build_visual_object_ref(b, visual_object) if visual_object is not None else 0
        b.start_table(5)
        b.add_offset(0, ids_off)
        b.add_offset(1, vo_off)
        b.add_u8(2, selection_mode, default=0)
        if isolate_selected is not None:
            b.add_bool(3, bool(isolate_selected), default=False, force=True)
            b.add_bool(4, True, default=False, force=True)
        sel_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_SET_SELECTION,
            payload_off=sel_off,
        )

    @classmethod
    def encode_cmd_box_select(
        cls,
        x0: float,
        y0: float,
        x1: float,
        y1: float,
        *,
        modifiers: int = 0,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        b.start_table(5)
        b.add_f32(0, x0, default=0.0, force=True)
        b.add_f32(1, y0, default=0.0, force=True)
        b.add_f32(2, x1, default=0.0, force=True)
        b.add_f32(3, y1, default=0.0, force=True)
        b.add_u32(4, modifiers, default=0)
        box_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_BOX_SELECT,
            payload_off=box_off,
        )

    @classmethod
    def encode_cmd_set_camera(
        cls,
        *,
        preset: int | None = None,
        frame_all: bool = False,
        frame_selection: bool = False,
        toggle_ortho: bool = False,
        token: str = "",
        command_id: int = 0,
        pose: Mapping[str, Any] | None = None,
        frame_model_id: str = "",
        bookmarks: Sequence[Mapping[str, Any]] = (),
        store_bookmark_key: str = "",
        recall_bookmark_key: str = "",
        lock_to_view: bool | None = None,
        toggle_export_camera_view: bool = False,
        walk_fly: bool | None = None,
        underwater_inspect: bool | None = None,
    ) -> bytes:
        b = _FbBuilder(initial_size=512)
        pose_off = build_camera_pose(b, pose) if pose is not None else 0
        fmod_off = b.create_string(frame_model_id) if frame_model_id else 0
        bms_off = b.create_offset_vector([build_camera_bookmark(b, bm) for bm in bookmarks]) if bookmarks else 0
        store_off = b.create_string(store_bookmark_key) if store_bookmark_key else 0
        recall_off = b.create_string(recall_bookmark_key) if recall_bookmark_key else 0

        b.start_table(17)
        b.add_offset(0, pose_off)
        if preset is not None:
            b.add_bool(1, True, default=False, force=True)
            b.add_u8(2, int(preset), default=0, force=True)
        b.add_bool(3, frame_all, default=False)
        b.add_bool(4, frame_selection, default=False)
        b.add_offset(5, fmod_off)
        b.add_offset(6, bms_off)
        b.add_offset(7, store_off)
        b.add_offset(8, recall_off)
        b.add_bool(9, toggle_ortho, default=False)
        if lock_to_view is not None:
            b.add_bool(10, True, default=False, force=True)
            b.add_bool(11, bool(lock_to_view), default=False, force=True)
        b.add_bool(12, toggle_export_camera_view, default=False)
        if walk_fly is not None:
            b.add_bool(13, True, default=False, force=True)
            b.add_bool(14, bool(walk_fly), default=False, force=True)
        if underwater_inspect is not None:
            b.add_bool(15, True, default=False, force=True)
            b.add_bool(16, bool(underwater_inspect), default=False, force=True)
        cam_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_SET_CAMERA,
            payload_off=cam_off,
        )

    @classmethod
    def encode_cmd_set_quality(
        cls,
        quality: Mapping[str, Any],
        *,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        qual_off = build_quality_config(b, quality)
        b.start_table(1)
        b.add_offset(0, qual_off)
        cmd_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_SET_QUALITY,
            payload_off=cmd_off,
        )

    @classmethod
    def encode_cmd_set_viewport_tools(
        cls,
        *,
        tool: int | None = None,
        cancel_tool: bool = False,
        transform_space: int | None = None,
        pivot_mode: int | None = None,
        cad_precision_m: float | None = None,
        overlays_mask: int | None = None,
        category_visibility_mask: int | None = None,
        safe_frame: Mapping[str, Any] | None = None,
        show_idle: bool | None = None,
        names_visible: bool | None = None,
        clear_hover_preview: bool = False,
        live_mode: bool | None = None,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        sf_off = 0
        if safe_frame is not None:
            b.start_table(3)
            b.add_bool(0, bool(safe_frame.get("enabled", False)), default=False, force=True)
            b.add_f32(1, float(safe_frame.get("aspect_ratio", 1.7777778)), default=1.7777778, force=True)
            b.add_f32(2, float(safe_frame.get("opacity", 0.55)), default=0.55, force=True)
            sf_off = b.end_table()
        b.start_table(21)
        if tool is not None:
            b.add_bool(0, True, default=False, force=True)
            b.add_u8(1, int(tool), default=0, force=True)
        b.add_bool(2, bool(cancel_tool), default=False)
        if transform_space is not None:
            b.add_bool(3, True, default=False, force=True)
            b.add_u8(4, int(transform_space), default=0, force=True)
        if pivot_mode is not None:
            b.add_bool(5, True, default=False, force=True)
            b.add_u8(6, int(pivot_mode), default=0, force=True)
        if cad_precision_m is not None:
            b.add_bool(7, True, default=False, force=True)
            b.add_f32(8, float(cad_precision_m), default=0.05, force=True)
        if overlays_mask is not None:
            b.add_bool(9, True, default=False, force=True)
            b.add_u32(10, int(overlays_mask) & 0xFFFFFFFF, default=0xFFFFFFFF, force=True)
        if category_visibility_mask is not None:
            b.add_bool(11, True, default=False, force=True)
            b.add_u32(12, int(category_visibility_mask) & 0xFFFFFFFF, default=0xFFFFFFFF, force=True)
        b.add_offset(13, sf_off)
        if show_idle is not None:
            b.add_bool(14, True, default=False, force=True)
            b.add_bool(15, bool(show_idle), default=True, force=True)
        if names_visible is not None:
            b.add_bool(16, True, default=False, force=True)
            b.add_bool(17, bool(names_visible), default=False, force=True)
        b.add_bool(18, bool(clear_hover_preview), default=False)
        if live_mode is not None:
            b.add_bool(19, True, default=False, force=True)
            b.add_bool(20, bool(live_mode), default=False, force=True)
        cmd_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_SET_VIEWPORT_TOOLS,
            payload_off=cmd_off,
        )

    @classmethod
    def encode_cmd_set_scene_assets(
        cls,
        *,
        assets: Sequence[Mapping[str, Any]] | None = None,
        virtual_fill_points: Sequence[Mapping[str, Any]] | None = None,
        point_layout_json: str = "",
        library_ghost_op: int = 0,
        library_ghost_payload_json: str = "",
        library_ghost_xy: tuple[float, float] | None = None,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        assets_off = 0
        if assets is not None:
            a_offs: list[int] = []
            for a in assets:
                id_off = b.create_string(str(a.get("id", "")))
                name_off = b.create_string(str(a["name"])) if a.get("name") else 0
                path_off = b.create_string(str(a["asset_path"])) if a.get("asset_path") else 0
                b.start_table(8)
                b.add_offset(0, id_off)
                b.add_offset(1, name_off)
                b.add_offset(2, path_off)
                b.add_struct_vec3f(3, as_vec3(a.get("position"), (0.0, 0.0, 0.0)))
                b.add_struct_vec3f(4, as_vec3(a.get("rotation_deg"), (0.0, 0.0, 0.0)))
                b.add_struct_vec3f(5, as_vec3(a.get("scale"), (1.0, 1.0, 1.0)))
                b.add_bool(6, bool(a.get("visible", True)), default=True)
                b.add_bool(7, bool(a.get("locked", False)), default=False)
                a_offs.append(b.end_table())
            assets_off = b.create_offset_vector(a_offs)
        vf_off = 0
        if virtual_fill_points is not None:
            v_offs: list[int] = []
            for p in virtual_fill_points:
                pid_off = b.create_string(str(p.get("id", "")))
                b.start_table(6)
                b.add_offset(0, pid_off)
                b.add_struct_vec3f(1, as_vec3(p.get("position"), (0.0, 0.0, 0.0)))
                b.add_struct_vec3f(2, as_vec3(p.get("color"), (1.0, 1.0, 1.0)))
                b.add_f32(3, float(p.get("intensity", 1.0)), default=1.0)
                b.add_f32(4, float(p.get("range_m", 15.0)), default=15.0)
                b.add_bool(5, bool(p.get("enabled", True)), default=True)
                v_offs.append(b.end_table())
            vf_off = b.create_offset_vector(v_offs)
        pl_off = b.create_string(point_layout_json) if point_layout_json else 0
        gp_off = b.create_string(library_ghost_payload_json) if library_ghost_payload_json else 0
        b.start_table(8)
        b.add_offset(0, assets_off)
        b.add_bool(1, assets is not None, default=False)
        b.add_offset(2, vf_off)
        b.add_bool(3, virtual_fill_points is not None, default=False)
        b.add_offset(4, pl_off)
        b.add_u8(5, int(library_ghost_op), default=0)
        b.add_offset(6, gp_off)
        b.add_struct_vec2f(7, as_vec2(library_ghost_xy, (0.0, 0.0)) if library_ghost_xy is not None else None)
        cmd_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_SET_SCENE_ASSETS,
            payload_off=cmd_off,
        )

    @classmethod
    def encode_cmd_set_visual_media(
        cls,
        *,
        objects: Sequence[Mapping[str, Any]] | None = None,
        programme_visual_sources_json: str | None = None,
        laser_test_pattern: int = -1,
        trigger_firework_id: str = "",
        trigger_firework_origin: Sequence[float] | None = None,
        trigger_firework_dir: Sequence[float] | None = None,
        trigger_firework_color: Sequence[float] | None = None,
        trigger_firework_apex_m: float = 24.0,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        objs_off = 0
        if objects is not None:
            o_offs: list[int] = []
            for o in objects:
                ref_raw = o.get("ref")
                ref_map: Mapping[str, Any] = ref_raw if isinstance(ref_raw, Mapping) else o
                ref_off = build_visual_object_ref(b, ref_map)
                name_off = b.create_string(str(o["name"])) if o.get("name") else 0
                src_off = b.create_string(str(o["source_path"])) if o.get("source_path") else 0
                par_off = b.create_string(str(o["params_json"])) if o.get("params_json") else 0
                b.start_table(9)
                b.add_offset(0, ref_off)
                b.add_offset(1, name_off)
                b.add_offset(2, src_off)
                b.add_struct_vec3f(3, as_vec3(o.get("position"), (0.0, 0.0, 0.0)))
                b.add_struct_vec3f(4, as_vec3(o.get("rotation_deg"), (0.0, 0.0, 0.0)))
                b.add_struct_vec3f(5, as_vec3(o.get("scale"), (1.0, 1.0, 1.0)))
                b.add_bool(6, bool(o.get("visible", True)), default=True)
                b.add_bool(7, bool(o.get("water_reflection_enabled", False)), default=False)
                b.add_offset(8, par_off)
                o_offs.append(b.end_table())
            objs_off = b.create_offset_vector(o_offs)
        pvs_off = b.create_string(programme_visual_sources_json) if programme_visual_sources_json is not None else 0
        fw_off = b.create_string(trigger_firework_id) if trigger_firework_id else 0
        b.start_table(10)
        b.add_offset(0, objs_off)
        b.add_bool(1, objects is not None, default=False)
        b.add_offset(2, pvs_off)
        b.add_bool(3, programme_visual_sources_json is not None, default=False)
        b.add_i32(4, int(laser_test_pattern), default=-1)
        b.add_offset(5, fw_off)
        b.add_struct_vec3f(
            6, as_vec3(trigger_firework_origin, (0.0, 0.0, 0.0)) if trigger_firework_origin is not None else None
        )
        b.add_struct_vec3f(
            7, as_vec3(trigger_firework_dir, (0.0, 1.0, 0.0)) if trigger_firework_dir is not None else None
        )
        b.add_struct_vec3f(
            8, as_vec3(trigger_firework_color, (1.0, 0.72, 0.22)) if trigger_firework_color is not None else None
        )
        b.add_f32(9, float(trigger_firework_apex_m), default=24.0)
        cmd_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_SET_VISUAL_MEDIA,
            payload_off=cmd_off,
        )

    @classmethod
    def encode_cmd_set_spatial_overlays(
        cls,
        *,
        rails: Sequence[Mapping[str, Any]] | None = None,
        ghosts: Sequence[Mapping[str, Any]] | None = None,
        topview_guides_json: str = "",
        curve_guides_json: str = "",
        live_imag_enabled: bool | None = None,
        live_imag_camera: Mapping[str, Any] | None = None,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        rails_off = 0
        if rails is not None:
            r_offs: list[int] = []
            for r in rails:
                rid_off = b.create_string(str(r["id"])) if r.get("id") else 0
                pts = r.get("points", ())
                pts_off = b.create_vec3f_vector(pts) if pts else 0
                b.start_table(5)
                b.add_offset(0, rid_off)
                b.add_offset(1, pts_off)
                b.add_struct_vec4f(2, as_vec4(r.get("color"), (1.0, 1.0, 1.0, 1.0)))
                b.add_f32(3, float(r.get("width_m", r.get("width", 0.12))), default=0.12)
                b.add_bool(4, bool(r.get("dashed", False)), default=False)
                r_offs.append(b.end_table())
            rails_off = b.create_offset_vector(r_offs)
        ghosts_off = 0
        if ghosts is not None:
            g_offs: list[int] = []
            for g in ghosts:
                fid_off = b.create_string(str(g["fixture_id"])) if g.get("fixture_id") else 0
                b.start_table(4)
                b.add_offset(0, fid_off)
                b.add_struct_vec3f(1, as_vec3(g.get("position"), (0.0, 0.0, 0.0)))
                b.add_f32(2, float(g.get("yaw_rad", 0.0)), default=0.0)
                b.add_struct_vec4f(3, as_vec4(g.get("color"), (0.4, 0.8, 1.0, 0.5)))
                g_offs.append(b.end_table())
            ghosts_off = b.create_offset_vector(g_offs)
        tv_off = b.create_string(topview_guides_json) if topview_guides_json else 0
        cg_off = b.create_string(curve_guides_json) if curve_guides_json else 0
        cam_off = build_camera_pose(b, live_imag_camera) if live_imag_camera is not None else 0
        b.start_table(9)
        b.add_offset(0, rails_off)
        b.add_bool(1, rails is not None, default=False)
        b.add_offset(2, ghosts_off)
        b.add_bool(3, ghosts is not None, default=False)
        b.add_offset(4, tv_off)
        b.add_offset(5, cg_off)
        if live_imag_enabled is not None:
            b.add_bool(6, True, default=False, force=True)
            b.add_bool(7, bool(live_imag_enabled), default=False, force=True)
        b.add_offset(8, cam_off)
        cmd_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_SET_SPATIAL_OVERLAYS,
            payload_off=cmd_off,
        )

    @classmethod
    def encode_cmd_offline_video_control(
        cls,
        *,
        action: int = 7,
        job_id: str = "",
        width: int = 1920,
        height: int = 1080,
        fps: float = 60.0,
        hdr: bool = False,
        hdr_white_nits: float = 203.0,
        hdr_peak_nits: float = 1000.0,
        freeze_xess_fg: bool = True,
        show_seconds: float = 0.0,
        authored_seconds: float = 0.0,
        frame_index: int = 0,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        jid_off = b.create_string(job_id) if job_id else 0
        b.start_table(12)
        b.add_u8(0, max(0, min(8, int(action))), default=7, force=True)
        b.add_offset(1, jid_off)
        b.add_u32(2, max(0, int(width)), default=1920)
        b.add_u32(3, max(0, int(height)), default=1080)
        b.add_f32(4, float(fps), default=60.0)
        b.add_bool(5, bool(hdr), default=False)
        b.add_f32(6, float(hdr_white_nits), default=203.0)
        b.add_f32(7, float(hdr_peak_nits), default=1000.0)
        b.add_bool(8, bool(freeze_xess_fg), default=True)
        b.add_f64(9, float(show_seconds), default=0.0)
        b.add_f64(10, float(authored_seconds), default=0.0)
        b.add_i64(11, int(frame_index), default=0)
        cmd_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_OFFLINE_VIDEO_CONTROL,
            payload_off=cmd_off,
        )

    @classmethod
    def encode_cmd_recording_control(
        cls,
        *,
        start: bool,
        record_id: str = "",
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        b = _FbBuilder()
        rid_off = b.create_string(record_id) if record_id else 0
        b.start_table(2)
        b.add_bool(0, bool(start), default=False, force=True)
        b.add_offset(1, rid_off)
        cmd_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=CommandPayloadKind.CMD_RECORDING_CONTROL,
            payload_off=cmd_off,
        )

    @classmethod
    def encode_cmd_generic(
        cls,
        kind: CommandPayloadKind,
        *,
        token: str = "",
        command_id: int = 0,
    ) -> bytes:
        """Encode any optional-field `CommandPayloadKind` empty/default command table."""
        if kind == CommandPayloadKind.NONE:
            raise ValueError("CommandPayloadKind.NONE is invalid")
        if kind in _REQUIRED_FIELD_COMMANDS:
            raise ValueError(
                f"{kind.name} has required FlatBuffers fields and cannot be encoded as an empty table; "
                "use its dedicated Wb3dWireCodec encoder"
            )
        b = _FbBuilder()
        b.start_table(0)
        empty_off = b.end_table()
        return cls._wrap_command(
            b,
            command_id=command_id,
            token=token,
            kind=kind,
            payload_off=empty_off,
        )

    # ── Query Encoders (All 20 QueryPayload variants) ────────────────────────

    @staticmethod
    def _build_query_validate_admission(b: _FbBuilder, p: Mapping[str, Any]) -> int:
        sec_off = b.create_string(str(p["section"])) if p.get("section") else 0
        env_raw = p.get("environment")
        env_off = build_environment_config(b, env_raw) if isinstance(env_raw, Mapping) else 0
        fix_raw = p.get("fixtures")
        fix_off = (
            b.create_offset_vector([build_fixture_rig_entry(b, f) for f in fix_raw if isinstance(f, Mapping)])
            if isinstance(fix_raw, Sequence) and not isinstance(fix_raw, (str, bytes)) and fix_raw
            else 0
        )
        dom_raw = p.get("domain_universes")
        dom_off = (
            b.create_u32_vector([int(u) for u in dom_raw])
            if isinstance(dom_raw, Sequence) and not isinstance(dom_raw, (str, bytes)) and dom_raw
            else 0
        )
        pj_off = b.create_string(str(p["payload_json"])) if p.get("payload_json") else 0
        b.start_table(8)
        b.add_offset(0, sec_off)
        b.add_offset(1, env_off)
        b.add_offset(2, fix_off)
        b.add_offset(3, dom_off)
        if "packet_capacity" in p:
            b.add_u64(4, int(p["packet_capacity"]), default=262144)
        if "fixed_step_seconds" in p:
            b.add_f64(5, float(p["fixed_step_seconds"]), default=1.0 / 120.0)
        if "maximum_ports" in p:
            b.add_u32(6, int(p["maximum_ports"]), default=65536)
        b.add_offset(7, pj_off)
        return b.end_table()

    @classmethod
    def encode_query(
        cls,
        kind: QueryPayloadKind,
        *,
        query_id: int = 1,
        params: Mapping[str, Any] | None = None,
    ) -> bytes:
        """Encode any of the 20 `QueryPayload` variants into a verified `"WB3D"` `WireEnvelope`."""
        if kind == QueryPayloadKind.NONE:
            raise ValueError("QueryPayloadKind.NONE is invalid")
        p = params or {}
        b = _FbBuilder()

        if kind == QueryPayloadKind.QUERY_DEVICE_LIBRARY_CATALOG:
            fam_off = b.create_string(str(p["family_filter"])) if p.get("family_filter") else 0
            b.start_table(1)
            b.add_offset(0, fam_off)
            q_off = b.end_table()
        elif kind == QueryPayloadKind.QUERY_VALIDATE_ADMISSION:
            q_off = cls._build_query_validate_admission(b, p)
        elif kind == QueryPayloadKind.QUERY_HIT_TEST:
            b.start_table(4)
            b.add_f32(0, float(p.get("x", 0.0)), default=0.0, force=True)
            b.add_f32(1, float(p.get("y", 0.0)), default=0.0, force=True)
            b.add_bool(2, bool(p.get("include_asset", True)), default=True)
            b.add_bool(3, bool(p.get("operator_mode", False)), default=False)
            q_off = b.end_table()
        elif kind == QueryPayloadKind.QUERY_SCENE_POINT:
            b.start_table(2)
            b.add_f32(0, float(p.get("x", 0.0)), default=0.0, force=True)
            b.add_f32(1, float(p.get("y", 0.0)), default=0.0, force=True)
            q_off = b.end_table()
        elif kind == QueryPayloadKind.QUERY_FRAME_TIMING:
            b.start_table(1)
            b.add_bool(0, bool(p.get("reset", False)), default=False)
            q_off = b.end_table()
        elif kind == QueryPayloadKind.QUERY_CONTROL_PRESENT_RECEIPTS:
            b.start_table(2)
            b.add_u64(0, int(p.get("after_cursor", 0)), default=0)
            b.add_u32(1, int(p.get("limit", 64)), default=64)
            q_off = b.end_table()
        elif kind == QueryPayloadKind.QUERY_SNAPSHOT_PNG:
            b.start_table(2)
            b.add_u32(0, int(p.get("width", 0)), default=0)
            b.add_u32(1, int(p.get("height", 0)), default=0)
            q_off = b.end_table()
        elif kind == QueryPayloadKind.QUERY_OPERATOR_READ_3D:
            rid_off = b.create_string(str(p["request_id"])) if p.get("request_id") else 0
            b.start_table(3)
            b.add_offset(0, rid_off)
            b.add_bool(1, bool(p.get("include_fixtures", True)), default=True)
            b.add_bool(2, bool(p.get("include_visuals", True)), default=True)
            q_off = b.end_table()
        else:
            b.start_table(0)
            q_off = b.end_table()

        return cls._wrap_query(b, query_id=query_id, kind=kind, payload_off=q_off)

    @classmethod
    def encode_reply_generic_json(
        cls,
        json_utf8: str,
        *,
        query_id: int = 1,
        ok: bool = True,
        error_message: str = "",
    ) -> bytes:
        b = _FbBuilder()
        json_off = b.create_string(json_utf8)
        b.start_table(1)
        b.add_offset(0, json_off)
        rep_body_off = b.end_table()

        err_off = b.create_string(error_message) if error_message else 0
        b.start_table(5)
        b.add_u64(0, query_id, default=0)
        b.add_bool(1, ok, default=True, force=True)
        b.add_offset(2, err_off)
        b.add_u8(3, int(QueryReplyPayloadKind.REPLY_GENERIC_JSON), default=0, force=True)
        b.add_offset(4, rep_body_off)
        rep_off = b.end_table()
        return cls._wrap_envelope(b, WirePayloadKind.ENGINE_QUERY_REPLY, rep_off)

    @classmethod
    def encode_programme_clock_update(
        cls,
        *,
        token: str,
        programme_id: str,
        revision: int,
        position_us: int,
        playing: bool,
    ) -> bytes:
        b = _FbBuilder()
        tok_off = b.create_string(token)
        pid_off = b.create_string(programme_id)
        b.start_table(5)
        b.add_offset(0, tok_off)
        b.add_offset(1, pid_off)
        b.add_u64(2, revision, default=0)
        b.add_i64(3, position_us, default=0)
        b.add_bool(4, playing, default=False)
        pc_off = b.end_table()
        return cls._wrap_envelope(b, WirePayloadKind.PROGRAMME_CLOCK_UPDATE, pc_off)

    @staticmethod
    def _decode_environment_config(env_tbl: _FbTableView) -> dict[str, Any]:
        return decode_environment_config(env_tbl)

    @classmethod
    def decode_envelope(cls, payload: bytes) -> DecodedWb3dEnvelope:
        """Verify and decode a `"WB3D"` `WireEnvelope` binary payload."""
        if not cls.has_wb3d_identifier(payload):
            raise ValueError("Invalid WB3D FlatBuffer: missing 'WB3D' file identifier")
        root_off = struct.unpack_from("<I", payload, 0)[0]
        env = _FbTableView(payload, root_off)
        schema_version = env.u32(0, WB3D_SCHEMA_VERSION)
        if schema_version != WB3D_SCHEMA_VERSION:
            raise ValueError(f"Unsupported WB3D schema_version: {schema_version}")
        pkind = WirePayloadKind(env.u8(1, 0))
        inner = env.table(2)
        if inner is None:
            return DecodedWb3dEnvelope(schema_version=schema_version, payload_kind=pkind)

        if pkind == WirePayloadKind.ENGINE_COMMAND:
            ckind = inner.u8(2, 0)
            return DecodedWb3dEnvelope(
                schema_version=schema_version,
                payload_kind=pkind,
                inner_kind=ckind,
                request_id=inner.u64(0, 0),
                token=inner.string(1, ""),
                data=decode_command_payload(ckind, inner.table(3)),
            )

        if pkind == WirePayloadKind.ENGINE_QUERY:
            qkind = inner.u8(1, 0)
            return DecodedWb3dEnvelope(
                schema_version=schema_version,
                payload_kind=pkind,
                inner_kind=qkind,
                request_id=inner.u64(0, 0),
                data=decode_query_payload(qkind, inner.table(2)),
            )

        if pkind == WirePayloadKind.ENGINE_QUERY_REPLY:
            rkind = inner.u8(3, 0)
            return DecodedWb3dEnvelope(
                schema_version=schema_version,
                payload_kind=pkind,
                inner_kind=rkind,
                request_id=inner.u64(0, 0),
                ok=inner.bool(1, True),
                error_message=inner.string(2, ""),
                data=decode_reply_payload(rkind, inner.table(4)),
            )

        if pkind == WirePayloadKind.EVENT_BATCH:
            events_out: list[dict[str, Any]] = []
            for ev in inner.table_vec(0):
                ev_kind = ev.u8(2, 0)
                events_out.append(
                    {
                        "event_seq": ev.u64(0, 0),
                        "timestamp_us": ev.i64(1, 0),
                        "payload_kind": ev_kind,
                        "payload": decode_event_payload(ev_kind, ev.table(3)),
                    }
                )
            return DecodedWb3dEnvelope(
                schema_version=schema_version,
                payload_kind=pkind,
                data={"events": events_out},
            )

        if pkind == WirePayloadKind.PROGRAMME_CLOCK_UPDATE:
            return DecodedWb3dEnvelope(
                schema_version=schema_version,
                payload_kind=pkind,
                token=inner.string(0, ""),
                data={
                    "programme_id": inner.string(1, ""),
                    "revision": inner.u64(2, 0),
                    "position_us": inner.i64(3, 0),
                    "playing": inner.bool(4, False),
                },
            )

        return DecodedWb3dEnvelope(schema_version=schema_version, payload_kind=pkind)


__all__ = [
    "ENVIRONMENT_ART_KEYS",
    "LIGHTING_POLICY_KEYS",
    "WB3D_FILE_IDENTIFIER",
    "WB3D_SCHEMA_VERSION",
    "CommandPayloadKind",
    "DecodedWb3dEnvelope",
    "EventPayloadKind",
    "QueryPayloadKind",
    "QueryReplyPayloadKind",
    "Wb3dWireCodec",
    "WirePayloadKind",
    "apply_lighting_source_preset",
    "default_environment_art",
    "default_environment_state",
    "default_lighting_policy",
    "normalize_environment_art",
    "normalize_lighting_policy",
]
