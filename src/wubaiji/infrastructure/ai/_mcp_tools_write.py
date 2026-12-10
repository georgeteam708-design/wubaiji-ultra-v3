"""Mutation, authoring, modifier studio, and spatial MCP tool registrations (tools 23..55)."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Literal

import msgspec
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from wubaiji.domain.enums import UiMode, Visual3DMode
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.timeline import TimelineProgram

from ._mcp_dispatcher import _McpDispatcher
from ._mcp_types import (
    DirectionLiteral,
    HoldModeLiteral,
    McpRuntimeServices,
    NavigationPage,
    PresetAction,
    PresetFamily,
    SpatialSection,
    TimelineAction,
)
from .grammars import ensure_vertical_mode_allowed, validate_clip_post_program


def _non_none_dict(raw: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in raw.items() if v is not None}


def _apply_operate_3d_view(
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    action: str,
    parameters: dict[str, Any],
    workspace_id: str | None,
) -> dict[str, Any]:
    env3d = dispatcher.doc.substores.engine3d_state
    if action == "set_view_mode":
        mode = Visual3DMode(int(parameters.get("mode", int(env3d.visual_mode))))
        kuwahara = bool(parameters.get("soft_kuwahara", env3d.soft_kuwahara))
        services.render3d.set_visual_mode(mode, soft_kuwahara=kuwahara, instant=bool(parameters.get("instant", False)))
        new_env = msgspec.structs.replace(env3d, visual_mode=mode, soft_kuwahara=kuwahara)
        new_sub = msgspec.structs.replace(dispatcher.doc.substores, engine3d_state=new_env)
        services.session.replace_document(
            msgspec.structs.replace(dispatcher.doc, substores=new_sub),
            label="mcp:set_view_mode",
            record_undo=False,
        )
    elif action == "store_bookmark":
        key = str(parameters.get("key") or "F1")
        bms = dict(env3d.camera_rig.bookmarks)
        bms[key] = dict(parameters.get("camera") or msgspec.to_builtins(env3d.camera_rig))
        new_rig = msgspec.structs.replace(env3d.camera_rig, bookmarks=bms)
        new_env = msgspec.structs.replace(env3d, camera_rig=new_rig)
        new_sub = msgspec.structs.replace(dispatcher.doc.substores, engine3d_state=new_env)
        services.session.replace_document(
            msgspec.structs.replace(dispatcher.doc, substores=new_sub),
            label="mcp:store_bookmark",
            record_undo=False,
        )
    return {"action": action, "workspace_id": workspace_id or "main", "applied": True}


def _apply_start_video_export(
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    workspace_id: str,
    parameters: dict[str, Any],
) -> dict[str, Any]:
    if services.video_export_starter is not None:
        job = services.video_export_starter(workspace_id, parameters)
    else:
        job_id = f"vid_{uuid.uuid4().hex[:8]}"
        job = {
            "job_id": job_id,
            "workspace_id": workspace_id,
            "status": "queued",
            "parameters": dict(parameters),
        }
    dispatcher._video_jobs[workspace_id] = job
    return job


def _apply_cancel_video_export(
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    workspace_id: str,
    job_id: str,
) -> dict[str, Any]:
    if services.video_export_canceller is not None:
        return services.video_export_canceller(workspace_id, job_id)
    job = dispatcher._video_jobs.get(workspace_id)
    if job is not None and job.get("job_id") == job_id:
        job["status"] = "cancelled"
        return {"cancelled": True, "job_id": job_id}
    return {"cancelled": False, "job_id": job_id}


def _apply_effect_op(
    dispatcher: _McpDispatcher,
    operation: str,
    ids: list[str],
    preset_id: str,
    channels: list[str],
    duration: float,
    track_id: str | None,
    start_time: float,
) -> dict[str, Any]:
    if operation == "to_timeline":
        if not track_id:
            raise ValueError("apply_effect(to_timeline) requires track_id")
        created = dispatcher.timeline_edit(
            {
                "action": "create_clip",
                "track_id": track_id,
                "start_time": start_time,
                "duration": duration,
                "name": preset_id,
            },
            revision=str(dispatcher.doc.revision),
            request_id=None,
        )
        return {"operation": operation, "preset_id": preset_id, "clip": created["result"]}
    return {"operation": "preview", "preset_id": preset_id, "fixture_count": len(ids), "channels": channels}


def _apply_preset_draft(
    dispatcher: _McpDispatcher,
    family: PresetFamily,
    action: PresetAction,
    recipe: dict[str, Any] | None,
    headless_preview: bool,
) -> dict[str, Any]:
    if action == "stage":
        if not isinstance(recipe, dict):
            raise ValueError("edit_preset_draft stage requires a recipe dict")
        if family == "clip_post":
            validate_clip_post_program(recipe)
        dispatcher._preset_drafts[family] = dict(recipe)
        return {"family": family, "action": action, "staged": True}
    if action == "discard":
        dispatcher._preset_drafts.pop(family, None)
        return {"family": family, "discarded": True}
    return {"family": family, "action": action, "headless_preview": headless_preview}


def _apply_navigate_ui(
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    page: NavigationPage,
    target_id: str | None,
    independent: bool,
) -> dict[str, Any]:
    if independent:
        if page != "engine3d":
            raise ValueError("Only page='engine3d' supports independent=True")
        ws_id = f"ws_3d_{uuid.uuid4().hex[:6]}"
        dispatcher._independent_workspaces[ws_id] = {
            "id": ws_id,
            "kind": "engine3d",
            "ready": services.render3d.is_ready,
        }
        return {"page": page, "independent": True, "workspace_id": ws_id}
    if services.ui_adapter is not None:
        return services.ui_adapter.navigate(page, target_id, independent)
    if services.event_bus is not None:
        services.event_bus.publish("ui.navigate", {"page": page, "target_id": target_id})
    return {"page": page, "target_id": target_id, "headless": True}


def _apply_create_show_project(
    services: McpRuntimeServices,
    path: str,
    name: str,
    program_name: str | None,
) -> dict[str, Any]:
    target = Path(path)
    if not target.is_absolute() or target.suffix.lower() != ".dmxt":
        raise ValueError("create_show_project requires an absolute .dmxt path")
    if not target.parent.exists():
        raise FileNotFoundError(f"Parent directory does not exist: {target.parent}")
    pid = f"prog_{uuid.uuid4().hex[:8]}"
    prog = TimelineProgram(id=pid, name=(program_name or "Program 1").strip())
    blank = ProjectDocument(
        metadata=ProjectMetadata(name=name.strip() or "Untitled Project", current_program_id=pid),
        programs=(prog,),
    )
    services.session.replace_document(blank, label="mcp:create_show_project", record_undo=False, bump_patch_rev=True)
    if services.save_handler is not None:
        saved = services.save_handler(services.session.document, str(target))
        services.session.mark_saved(saved)
    return {"path": str(target), "name": blank.metadata.name, "program_id": pid, "active": True}


def _apply_import_project_audio(
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    path: str,
    start_seconds: float,
    replace_existing: bool,
) -> dict[str, Any]:
    audio_p = Path(path)
    if not audio_p.is_absolute() or not audio_p.is_file():
        raise FileNotFoundError(f"Audio file does not exist: {path}")
    if dispatcher.doc.metadata.audio_path and not replace_existing:
        raise ValueError("Project already has audio; pass replace_existing=True to overwrite")
    duration_s = services.audio.load_file(str(audio_p)) if services.audio is not None else 0.0
    new_meta = msgspec.structs.replace(dispatcher.doc.metadata, audio_path=str(audio_p))
    new_clip_state = msgspec.structs.replace(
        dispatcher.doc.substores.audio_clip_state, start_time=max(0.0, float(start_seconds))
    )
    new_sub = msgspec.structs.replace(dispatcher.doc.substores, audio_clip_state=new_clip_state)
    services.session.replace_document(
        msgspec.structs.replace(dispatcher.doc, metadata=new_meta, substores=new_sub),
        label="mcp:import_project_audio",
        record_undo=False,
    )
    return {"audio_path": str(audio_p), "start_seconds": float(start_seconds), "duration_s": duration_s}


def _read_modifier_studio_impl(
    dispatcher: _McpDispatcher,
    section: str,
    clip_id: str | None,
    offset: int,
    limit: int,
) -> dict[str, Any]:
    mod = dispatcher.doc.substores.modifier_studio_state
    sha = dispatcher.modifier_graph_sha()
    if section == "summary":
        return {"revision": str(dispatcher.doc.revision), "graph_sha256": sha, "graph_count": len(mod.graphs)}
    if section == "schema":
        return {
            "node_kinds": ["signal_gain", "signal_limit", "signal_quantize", "signal_smooth", "signal_delay"],
            "graph_sha256": sha,
        }
    if section == "targets":
        cids = [c.id for tr in dispatcher._active_tracks() for c in tr.clips]
        return dispatcher._paginate(cids, max(0, offset), max(1, limit))
    if section == "clip":
        if not clip_id:
            raise ValueError("section='clip' requires clip_id")
        return dispatcher.clip_post_edit({"action": "read", "clip_id": clip_id}, None, None)
    return {"graph_sha256": sha, **dispatcher._paginate(list(mod.graphs), max(0, offset), max(1, limit))}


def _read_spatial_authoring_impl(
    dispatcher: _McpDispatcher,
    section: SpatialSection,
    target_id: str | None,
    offset: int,
    limit: int,
) -> dict[str, Any]:
    sp = dispatcher.doc.substores.spatial_layout_state
    if section == "actions":
        actions = ["boat_preview", "boat_store", "curve_layout", "group_create", "terrain", "camera_add"]
        return dispatcher._paginate(actions, max(0, offset), max(1, limit))
    if section == "curves":
        rows = [msgspec.to_builtins(s) for s in dispatcher.doc.splines]
        return dispatcher._paginate(rows, max(0, offset), max(1, limit))
    return {
        "section": section,
        "target_id": target_id,
        "axis_basis": sp.axis_basis,
        "revision": sp.revision,
        "motion_rails": list(sp.motion_rails[offset : offset + limit]),
    }


def _register_live_and_viewport_tools(
    server: MCPServer,
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    write_hint: ToolAnnotations,
) -> None:
    @server.tool(annotations=write_hint)
    async def select_fixtures(ids: list[str], revision: str, request_id: str | None = None) -> dict[str, Any]:
        """Select ordered existing fixture UUIDs."""

        def _apply() -> dict[str, Any]:
            for fid in ids:
                if dispatcher.doc.get_fixture(fid) is None:
                    raise ValueError(f"Unknown fixture ID: {fid!r}")
            services.selected_fixture_ids[:] = list(ids)
            if services.event_bus is not None:
                services.event_bus.publish("selection.fixtures", tuple(ids))
            return {"selected_ids": list(ids)}

        return dispatcher._mutate("select_fixtures", {"ids": ids}, revision, request_id, _apply)

    @server.tool(annotations=write_hint)
    async def set_channels(rows: list[dict[str, Any]], revision: str, request_id: str | None = None) -> dict[str, Any]:
        """Set Programmer DMX cells via `ILiveMixerService` (`DmxLayerId.PROGRAMMER`)."""
        return dispatcher.set_channels(rows, revision, request_id)

    @server.tool(annotations=write_hint)
    async def release_channels(
        rows: list[dict[str, Any]], revision: str, request_id: str | None = None
    ) -> dict[str, Any]:
        """Release DMX cells from the Programmer layer."""
        return dispatcher.release_channels(rows, revision, request_id)

    @server.tool(annotations=write_hint)
    async def transport(
        action: str, revision: str, seconds: float | None = None, request_id: str | None = None
    ) -> dict[str, Any]:
        """Control playback transport (`play`, `pause`, `stop`, `seek`) via `IPlaybackService`."""
        return dispatcher.transport(action, revision, seconds, request_id)

    @server.tool(annotations=write_hint)
    async def history(action: str, revision: str, request_id: str | None = None) -> dict[str, Any]:
        """Run atomic Undo or Redo via `IUndoService`."""
        return dispatcher.history(action, revision, request_id)

    @server.tool(annotations=write_hint)
    async def set_scene_pose(
        revision: str,
        positions_m: dict[str, Any] | None = None,
        orientations_xyzw: dict[str, Any] | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Update owned 3D scene positions/orientations by fixture UUID."""
        return dispatcher.set_scene_pose(revision, positions_m, orientations_xyzw, request_id)

    @server.tool(annotations=write_hint)
    async def authoring(
        action: str, parameters: dict[str, Any], revision: str, request_id: str | None = None
    ) -> dict[str, Any]:
        """Invoke vertical-precision authoring actions (conflict check, micro-sculpt, batch ops, qfpyro)."""
        return dispatcher.authoring(action, parameters, revision, request_id)

    @server.tool(annotations=write_hint)
    async def operate_3d_view(
        action: Literal[
            "frame_all",
            "frame_model",
            "set_camera",
            "set_view_mode",
            "set_display_mode",
            "set_quality",
            "cancel_tool",
            "set_cad_precision",
            "set_render_limits",
            "store_bookmark",
            "recall_bookmark",
            "select_model",
        ],
        parameters: dict[str, Any],
        revision: str,
        request_id: str | None = None,
        *,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """Operate 3D viewport camera, bookmarks, or visual mode via `IRender3DHost`."""
        return dispatcher._mutate(
            "operate_3d_view",
            {"action": action, "parameters": parameters, "workspace_id": workspace_id},
            revision,
            request_id,
            lambda: _apply_operate_3d_view(dispatcher, services, action, parameters, workspace_id),
        )

    @server.tool(annotations=write_hint)
    async def start_video_export(
        workspace_id: str,
        parameters: dict[str, Any],
        revision: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Start deterministic PyAV + DX12 offline video export."""
        return dispatcher._mutate(
            "start_video_export",
            {"workspace_id": workspace_id, "parameters": parameters},
            revision,
            request_id,
            lambda: _apply_start_video_export(dispatcher, services, workspace_id, parameters),
        )

    @server.tool(annotations=write_hint)
    async def cancel_video_export(
        workspace_id: str,
        job_id: str,
        revision: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Cancel an active offline video export job."""
        return dispatcher._mutate(
            "cancel_video_export",
            {"workspace_id": workspace_id, "job_id": job_id},
            revision,
            request_id,
            lambda: _apply_cancel_video_export(dispatcher, services, workspace_id, job_id),
        )


def _register_effect_and_ui_tools(
    server: MCPServer,
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    write_hint: ToolAnnotations,
    destructive_hint: ToolAnnotations,
) -> None:
    @server.tool(annotations=write_hint)
    async def apply_effect(
        operation: Literal["preview", "to_timeline"],
        *,
        ids: list[str],
        preset_id: str,
        parameters: dict[str, Any],
        channels: list[str],
        revision: str,
        sort_mode: str = "index",
        duration: float = 8.0,
        fps: float = 40.0,
        track_id: str | None = None,
        start_time: float = 0.0,
        hold_mode: HoldModeLiteral = "none",
        live_parametric: bool = False,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Preview an effect or place it onto a timeline track."""
        args = {
            "operation": operation,
            "ids": ids,
            "preset_id": preset_id,
            "parameters": parameters,
            "channels": channels,
            "sort_mode": sort_mode,
            "duration": duration,
            "fps": fps,
            "track_id": track_id,
            "start_time": start_time,
            "hold_mode": hold_mode,
            "live_parametric": live_parametric,
        }
        return dispatcher._mutate(
            "apply_effect",
            args,
            revision,
            request_id,
            lambda: _apply_effect_op(dispatcher, operation, ids, preset_id, channels, duration, track_id, start_time),
            live_dmx=operation == "preview",
        )

    @server.tool(annotations=write_hint)
    async def edit_effect_draft(
        action: Literal[
            "generate", "revise", "stage_program", "preview", "stop_preview", "save", "apply_clip", "discard"
        ],
        revision: str,
        instruction: str = "",
        request_id: str | None = None,
        *,
        headless_preview: bool = False,
        expected_target_token: str | None = None,
        program: dict[str, Any] | None = None,
        clip_id: str | None = None,
    ) -> dict[str, Any]:
        """Stage, validate, preview, save, or apply a `qascade.effect_program/v3` draft."""
        args = {
            "action": action,
            "instruction": instruction,
            "headless_preview": headless_preview,
            "expected_target_token": expected_target_token,
            "program": program,
            "clip_id": clip_id,
        }
        return dispatcher.edit_effect_draft(args, revision, request_id)

    @server.tool(annotations=write_hint)
    async def edit_preset_draft(
        family: PresetFamily,
        action: PresetAction,
        revision: str,
        recipe: dict[str, Any] | None = None,
        request_id: str | None = None,
        *,
        headless_preview: bool = False,
    ) -> dict[str, Any]:
        """Stage, preview, discard, or save a clip_post/audio_mod/matrix recipe draft."""
        return dispatcher._mutate(
            "edit_preset_draft",
            {"family": family, "action": action, "recipe": recipe, "headless_preview": headless_preview},
            revision,
            request_id,
            lambda: _apply_preset_draft(dispatcher, family, action, recipe, headless_preview),
        )

    @server.tool(annotations=write_hint)
    async def navigate_ui(
        page: NavigationPage,
        revision: str,
        target_id: str | None = None,
        request_id: str | None = None,
        *,
        independent: bool = False,
    ) -> dict[str, Any]:
        """Navigate workspace focus (or open an independent 3D workspace slot)."""
        return dispatcher._mutate(
            "navigate_ui",
            {"page": page, "target_id": target_id, "independent": independent},
            revision,
            request_id,
            lambda: _apply_navigate_ui(dispatcher, services, page, target_id, independent),
        )

    @server.tool(annotations=destructive_hint)
    async def save_project(revision: str, request_id: str | None = None) -> dict[str, Any]:
        """Save the active project through the injected save handler."""

        def _apply() -> dict[str, Any]:
            if services.save_handler is None:
                raise RuntimeError("No save_handler configured on headless McpRuntimeServices")
            saved_path = services.save_handler(dispatcher.doc, services.session.file_path)
            services.session.mark_saved(saved_path)
            return {"saved": True, "path": saved_path}

        return dispatcher._mutate("save_project", {}, revision, request_id, _apply)

    @server.tool(annotations=write_hint)
    async def operate_ui(
        handle: str,
        operation: str,
        revision: str,
        value: Any = None,
        request_id: str | None = None,
        *,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """Operate a UI control through optional injected UI adapter."""

        def _apply() -> dict[str, Any]:
            if services.ui_adapter is not None:
                return services.ui_adapter.operate(handle, operation, value, workspace_id)
            return {"headless": True, "handle": handle, "operation": operation, "accepted": False}

        return dispatcher._mutate(
            "operate_ui",
            {"handle": handle, "operation": operation, "value": value, "workspace_id": workspace_id},
            revision,
            request_id,
            _apply,
        )


def _register_timeline_and_scene_tools(
    server: MCPServer,
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    write_hint: ToolAnnotations,
) -> None:
    @server.tool(annotations=write_hint)
    async def timeline_edit(
        action: TimelineAction,
        *,
        revision: str | None = None,
        track_id: str | None = None,
        clip_id: str | None = None,
        source_clip_id: str | None = None,
        name: str | None = None,
        index: int | None = None,
        start_time: float | None = None,
        duration: float | None = None,
        split_time: float | None = None,
        speed: float | None = None,
        direction: DirectionLiteral | None = None,
        edge: Literal["both", "in", "out"] | None = None,
        wings: int | None = None,
        enabled: bool | None = None,
        sequence_mode: Literal["parallel", "sequential"] | None = None,
        group_pause: float | None = None,
        delay_in: float | None = None,
        delay_out: float | None = None,
        hold_mode: HoldModeLiteral | None = None,
        fade_in: float | None = None,
        fade_out: float | None = None,
        mirror: bool | None = None,
        interleave: bool | None = None,
        fixture_ids: list[str] | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Read or edit active timeline tracks and clips via `IProjectSession`."""
        raw = {
            "action": action,
            "track_id": track_id,
            "clip_id": clip_id,
            "source_clip_id": source_clip_id,
            "name": name,
            "index": index,
            "start_time": start_time,
            "duration": duration,
            "split_time": split_time,
            "speed": speed,
            "direction": direction,
            "edge": edge,
            "wings": wings,
            "enabled": enabled,
            "sequence_mode": sequence_mode,
            "group_pause": group_pause,
            "delay_in": delay_in,
            "delay_out": delay_out,
            "hold_mode": hold_mode,
            "fade_in": fade_in,
            "fade_out": fade_out,
            "mirror": mirror,
            "interleave": interleave,
            "fixture_ids": fixture_ids,
        }
        return dispatcher.timeline_edit(_non_none_dict(raw), revision, request_id)

    @server.tool(annotations=write_hint)
    async def clip_keyframe_edit(
        action: Literal["read", "set", "delete"],
        clip_id: str,
        *,
        macro_id: str | None = None,
        points: list[dict[str, float]] | None = None,
        revision: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Read, replace, or remove a clip's macro Bezier envelope."""
        raw = {"action": action, "clip_id": clip_id, "macro_id": macro_id, "points": points}
        return dispatcher.clip_keyframe_edit(_non_none_dict(raw), revision, request_id)

    @server.tool(annotations=write_hint)
    async def clip_post_edit(
        action: Literal["read", "add", "update", "delete", "set_enabled", "preview"],
        clip_id: str,
        *,
        program: dict[str, Any] | None = None,
        program_id: str | None = None,
        enabled: bool | None = None,
        seconds: float | None = None,
        revision: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Read or edit a clip's sandbox-validated `ClipPostProgram` chain."""
        raw = {
            "action": action,
            "clip_id": clip_id,
            "program": program,
            "program_id": program_id,
            "enabled": enabled,
            "seconds": seconds,
        }
        return dispatcher.clip_post_edit(_non_none_dict(raw), revision, request_id)

    @server.tool(annotations=write_hint)
    async def dispatch_scene_ops(
        action: Literal["list", "save", "recall", "update", "delete", "insert_timeline"],
        *,
        scene_id: str | None = None,
        name: str | None = None,
        page: int | None = None,
        duration: float | None = None,
        hold_mode: HoldModeLiteral | None = None,
        track_id: str | None = None,
        start_time: float | None = None,
        offset: int = 0,
        limit: int = 50,
        revision: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """List, save, recall, update, delete, or insert EffectCache scenes."""
        raw = {
            "action": action,
            "scene_id": scene_id,
            "name": name,
            "page": page,
            "duration": duration,
            "hold_mode": hold_mode,
            "track_id": track_id,
            "start_time": start_time,
            "offset": offset,
            "limit": limit,
        }
        return dispatcher.dispatch_scene_ops(_non_none_dict(raw), revision, request_id)

    @server.tool(annotations=write_hint)
    async def fixture_group_ops(
        action: Literal["list", "create", "select"],
        *,
        group_id: str | None = None,
        name: str | None = None,
        fixture_ids: list[str] | None = None,
        pattern: Literal["all", "odd", "even", "step"] = "all",
        step: int = 2,
        offset: int = 0,
        limit: int = 50,
        revision: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """List, create, or select saved fixture groups."""
        raw = {
            "action": action,
            "group_id": group_id,
            "name": name,
            "fixture_ids": fixture_ids,
            "pattern": pattern,
            "step": step,
            "offset": offset,
            "limit": limit,
        }
        return dispatcher.fixture_group_ops(_non_none_dict(raw), revision, request_id)

    @server.tool(annotations=write_hint)
    async def switch_ui_mode(
        mode: Literal["classic", "minimal"],
        revision: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Switch workspace presentation mode between Classic and Minimal."""

        def _apply() -> dict[str, Any]:
            services.ui_mode = UiMode(mode)
            if services.event_bus is not None:
                services.event_bus.publish("ui.mode.changed", mode)
            return {"mode": mode}

        return dispatcher._mutate("switch_ui_mode", {"mode": mode}, revision, request_id, _apply)


def _register_project_patch_tools(
    server: MCPServer,
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    write_hint: ToolAnnotations,
) -> None:
    @server.tool(annotations=write_hint)
    async def create_show_project(
        path: str,
        name: str,
        revision: str,
        *,
        request_id: str | None = None,
        program_name: str | None = None,
    ) -> dict[str, Any]:
        """Initialize a blank show ProjectDocument bound to a local .dmxt path."""
        return dispatcher._mutate(
            "create_show_project",
            {"path": path, "name": name, "program_name": program_name},
            revision,
            request_id,
            lambda: _apply_create_show_project(services, path, name, program_name),
        )

    @server.tool(annotations=write_hint)
    async def define_fixture_type(
        name: str,
        channels: list[str],
        revision: str,
        *,
        request_id: str | None = None,
        function_channel_names: dict[str, str] | None = None,
        function_channel_defaults: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        """Define a reusable `FixtureProfile` and return its `fixture_def_id`."""
        return dispatcher.define_fixture_type(
            name, channels, revision, function_channel_names, function_channel_defaults, request_id
        )

    @server.tool(annotations=write_hint)
    async def patch_fixtures(
        fixture_def_id: str,
        count: int,
        name_prefix: str,
        revision: str,
        *,
        request_id: str | None = None,
        universe: int | None = None,
        start_address: int | None = None,
        positions_m: list[list[float]] | None = None,
        layout: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Patch up to 512 fixtures with explicit XYZ metre coordinates or array layout."""
        return dispatcher.patch_fixtures(
            fixture_def_id, count, name_prefix, revision, universe, start_address, positions_m, layout, request_id
        )

    @server.tool(annotations=write_hint)
    async def import_project_audio(
        path: str,
        revision: str,
        *,
        request_id: str | None = None,
        start_seconds: float = 0.0,
        replace_existing: bool = False,
    ) -> dict[str, Any]:
        """Bind a local audio file onto the active show and optionally probe via `IAudioEngine`."""
        return dispatcher._mutate(
            "import_project_audio",
            {"path": path, "start_seconds": start_seconds, "replace_existing": replace_existing},
            revision,
            request_id,
            lambda: _apply_import_project_audio(dispatcher, services, path, start_seconds, replace_existing),
        )


def _register_modifier_and_spatial_tools(
    server: MCPServer,
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    read_hint: ToolAnnotations,
    write_hint: ToolAnnotations,
    destructive_hint: ToolAnnotations,
) -> None:
    @server.tool(annotations=read_hint)
    async def read_modifier_studio(
        section: Literal["graph", "schema", "summary", "targets", "clip"] = "graph",
        clip_id: str | None = None,
        offset: int = 0,
        limit: int = 30,
    ) -> dict[str, Any]:
        """Read Signal Modifier Studio graph, schema, summary, target clips, or clip chain."""
        return _read_modifier_studio_impl(dispatcher, section, clip_id, offset, limit)

    @server.tool(annotations=read_hint)
    async def preview_modifier_studio(
        samples: list[float] | None = None,
        node_id: str | None = None,
        clip_id: str | None = None,
        seconds: float | None = None,
    ) -> dict[str, Any]:
        """Preview signal graph output without writing state or DMX."""
        return {
            "node_id": node_id,
            "clip_id": clip_id,
            "seconds": seconds,
            "samples": [float(s) for s in (samples or ())],
            "graph_sha256": dispatcher.modifier_graph_sha(),
        }

    @server.tool(annotations=write_hint)
    async def edit_modifier_studio(
        action: Literal["batch", "select", "apply_clip", "undo", "redo", "fit"],
        revision: str,
        *,
        operations: list[dict[str, Any]] | None = None,
        clip_id: str | None = None,
        node_id: str | None = None,
        wire_id: str | None = None,
        modifier_id: str | None = None,
        output_channel: str | None = None,
        reference_track_id: str | None = None,
        expected_graph_sha256: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Atomically edit the Signal Modifier Studio graph with SHA-256 concurrency check."""
        raw = {
            "action": action,
            "operations": operations,
            "clip_id": clip_id,
            "node_id": node_id,
            "wire_id": wire_id,
            "modifier_id": modifier_id,
            "output_channel": output_channel,
            "reference_track_id": reference_track_id,
            "expected_graph_sha256": expected_graph_sha256,
        }
        return dispatcher.edit_modifier_studio(_non_none_dict(raw), revision, request_id)

    @server.tool(annotations=write_hint)
    async def programme_edit(
        action: Literal["create", "rename", "duplicate", "activate"],
        revision: str,
        *,
        programme_id: str | None = None,
        name: str | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Create, rename, duplicate, or activate TimelineProgram entries."""
        return dispatcher.programme_edit(action, revision, programme_id, name, request_id)

    @server.tool(annotations=read_hint)
    async def read_spatial_authoring(
        section: SpatialSection = "actions",
        target_id: str | None = None,
        offset: int = 0,
        limit: int = 40,
    ) -> dict[str, Any]:
        """Read CAD, 3D spatial layout, splines, or motion rail state."""
        return _read_spatial_authoring_impl(dispatcher, section, target_id, offset, limit)

    @server.tool(annotations=read_hint)
    async def plan_spatial_authoring(action: str, parameters: dict[str, Any]) -> dict[str, Any]:
        """Validate and dry-run a spatial authoring action without modifying state."""
        ensure_vertical_mode_allowed(action)
        return {"action": action, "dry_run": True, "valid": True, "parameters": dict(parameters)}

    @server.tool(annotations=destructive_hint)
    async def edit_spatial_authoring(
        action: str,
        parameters: dict[str, Any],
        revision: str,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Commit a spatial layout or motion rail edit via `IProjectSession`."""
        ensure_vertical_mode_allowed(action)

        def _apply() -> dict[str, Any]:
            sp = dispatcher.doc.substores.spatial_layout_state
            new_extra = {**sp.extra, "last_action": action, "last_parameters": dict(parameters)}
            new_sp = msgspec.structs.replace(sp, revision=sp.revision + 1, extra=new_extra)
            new_sub = msgspec.structs.replace(dispatcher.doc.substores, spatial_layout_state=new_sp)
            services.session.replace_document(
                msgspec.structs.replace(dispatcher.doc, substores=new_sub),
                label=f"mcp:spatial_{action}",
                record_undo=False,
            )
            return {"action": action, "spatial_revision": new_sp.revision}

        return dispatcher._mutate(
            "edit_spatial_authoring", {"action": action, "parameters": parameters}, revision, request_id, _apply
        )


def register_write_tools(
    server: MCPServer,
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    read_hint: ToolAnnotations,
    write_hint: ToolAnnotations,
    destructive_hint: ToolAnnotations,
) -> None:
    """Register live control, authoring, timeline, modifier, and spatial MCP tools."""
    _register_live_and_viewport_tools(server, dispatcher, services, write_hint)
    _register_effect_and_ui_tools(server, dispatcher, services, write_hint, destructive_hint)
    _register_timeline_and_scene_tools(server, dispatcher, services, write_hint)
    _register_project_patch_tools(server, dispatcher, services, write_hint)
    _register_modifier_and_spatial_tools(server, dispatcher, services, read_hint, write_hint, destructive_hint)
