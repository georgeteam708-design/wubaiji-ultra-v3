"""Read-only MCP tool & resource registrations (tools 1..22 + qascade://application)."""

from __future__ import annotations

import json
from typing import Any, Literal

import msgspec
from mcp.server.mcpserver import MCPServer
from mcp.types import ToolAnnotations

from wubaiji.application.playback_service import PlaybackService
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.world_maps import world_key

from ._mcp_dispatcher import _McpDispatcher
from ._mcp_types import McpRuntimeServices, PresetFamily


def _discover_workbench_rows(
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    section: str,
    query: str,
    module_id: str | None,
    offset: int,
    limit: int,
) -> dict[str, Any]:
    panels = services.workspaces.list_panels() if services.workspaces is not None else ()
    q_lower = query.lower()
    rows = [
        {"id": p.descriptor.panel_id, "title": p.descriptor.title, "dock_zone": p.descriptor.default_dock_zone}
        for p in panels
        if (not query or q_lower in p.descriptor.title.lower() or q_lower in p.descriptor.panel_id.lower())
        and (module_id is None or p.descriptor.panel_id == module_id)
    ]
    return {"section": section, **dispatcher._paginate(rows, max(0, offset), max(1, limit))}


def _godot_stage(doc: ProjectDocument) -> dict[str, Any]:
    """Describe inputs to a Godot preview. Do not export, load assets or poll a player."""
    env = doc.substores.engine3d_state
    return {
        "source": "project_snapshot",
        "live": False,
        "revision": str(doc.revision),
        "world": world_key(doc),
        "water_y_m": env.water_y,
        "fixture_count": len(doc.fixtures),
        "visible_asset_count": sum(asset.get("visible") is not False for asset in env.scene_assets),
        "fill_point_count": len(env.virtual_fill_points),
        "duration_s": PlaybackService.compute_duration(doc),
        "marker_count": len(doc.markers),
    }


def _godot_cues(doc: ProjectDocument, offset: int, limit: int) -> dict[str, Any]:
    """Page only marker times. Never resolve a soundtrack path or disclose cue labels."""
    active = doc.active_program()
    start = max(0, offset)
    total = len(doc.markers)
    stop = min(total, start + max(1, min(500, limit)))
    return {
        "source": "project_snapshot",
        "live": False,
        "revision": str(doc.revision),
        "audio_referenced": bool(doc.metadata.audio_path.strip() or (active and active.audio_path.strip())),
        "loop": msgspec.to_builtins(doc.loop),
        "items": [{"index": i, "time_s": doc.markers[i].t} for i in range(start, stop)],
        "total": total,
        "offset": start,
        "next_offset": stop if stop < total else None,
    }


def _build_read_3d_view(
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    section: str,
    offset: int,
    limit: int,
    point: dict[str, Any] | None,
    workspace_id: str | None,
) -> dict[str, Any]:
    if section == "godot_stage":
        if workspace_id not in (None, "main"):
            raise ValueError("Godot preview data belongs to the main project session")
        return _godot_stage(dispatcher.doc)
    env3d = dispatcher.doc.substores.engine3d_state
    if section == "camera":
        return {"camera": msgspec.to_builtins(env3d.camera_rig), "workspace_id": workspace_id or "main"}
    if section == "hardware":
        return {"backend": services.render3d.backend_kind.value, "ready": services.render3d.is_ready}
    if section == "assets":
        return dispatcher._paginate(list(env3d.scene_assets), max(0, offset), max(1, limit))
    if section == "point":
        return {"point": point, "hit": None}
    return {
        "backend": services.render3d.backend_kind.value,
        "ready": services.render3d.is_ready,
        "visual_mode": int(env3d.visual_mode),
        "soft_kuwahara": env3d.soft_kuwahara,
        "hdr_preview": env3d.hdr_preview,
        "workspace_id": workspace_id or "main",
    }


def _register_core_read_tools(
    server: MCPServer,
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    read_hint: ToolAnnotations,
) -> None:
    @server.resource("qascade://application")
    async def application_state() -> str:
        """Current console overview and native capability catalog entry point."""
        return json.dumps(dispatcher.capabilities(), ensure_ascii=False)

    @server.tool(annotations=read_hint)
    async def describe_application() -> dict[str, Any]:
        """Read software capabilities, revision, current program and coordinate-domain meanings."""
        return dispatcher.capabilities()

    @server.tool(annotations=read_hint)
    async def read_current_screen(workspace_id: str | None = None, offset: int = 0, limit: int = 24) -> dict[str, Any]:
        """Read current application window, visible controls, active tabs/dialog and canvas handles."""
        if services.ui_adapter is not None:
            return services.ui_adapter.current_screen(workspace_id, offset, limit)
        return {
            "headless": True,
            "workspace_id": workspace_id or "main",
            "ui_mode": services.ui_mode.value,
            "items": [],
        }

    @server.tool(annotations=read_hint)
    async def read_project(
        section: Literal[
            "overview", "fixtures", "fixture_defs", "fixture_groups", "tracks", "programs", "state", "godot_cues"
        ] = "overview",
        offset: int = 0,
        limit: int = 100,
        state_field: str | None = None,
        *,
        state_path: list[str | int] | None = None,
        keys_only: bool = False,
    ) -> dict[str, Any]:
        """Read project data. godot_cues pages this session's marker times (seconds), loop and audio reference flag."""
        if section == "godot_cues":
            return _godot_cues(dispatcher.doc, offset, limit)
        return dispatcher.read_project(section, offset, limit, state_field, state_path, keys_only)

    @server.tool(annotations=read_hint)
    async def read_edit_context(ids: list[str] | None = None) -> dict[str, Any]:
        """Read current program, selection and compact patch/layout/channel semantics."""
        target_ids = list(ids) if ids is not None else list(services.selected_fixture_ids)
        return {
            "revision": str(dispatcher.doc.revision),
            "current_program_id": dispatcher.doc.metadata.current_program_id,
            "selected_ids": target_ids,
            "fixtures": dispatcher.get_fixtures(target_ids)["items"],
        }

    @server.tool(annotations=read_hint)
    async def get_fixtures(ids: list[str]) -> dict[str, Any]:
        """Read patch and independent 3D positions by UUID."""
        return dispatcher.get_fixtures(ids)

    @server.tool(annotations=read_hint)
    async def read_output(universes: list[int]) -> dict[str, Any]:
        """Read cached console output without sending hardware packets."""
        return dispatcher.read_output(universes)

    @server.tool(annotations=read_hint)
    async def read_clip_frames(clip_id: str, offset: int = 0, limit: int = 16) -> dict[str, Any]:
        """Read up to 64 recorded DMX frames from an active-program clip."""
        return dispatcher.read_clip_frames(clip_id, offset, limit)

    @server.tool(annotations=read_hint)
    async def list_effects(offset: int = 0, limit: int = 50, *, query: str = "") -> dict[str, Any]:
        """Search and list registered effect presets."""
        return dispatcher.list_effects(offset, limit, query)

    _ = application_state  # Registered with @server.resource


def _register_ui_3d_read_tools(
    server: MCPServer,
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    read_hint: ToolAnnotations,
) -> None:
    @server.tool(annotations=read_hint)
    async def discover_workbench(
        section: Literal["modules", "menus"] = "modules",
        query: str = "",
        module_id: str | None = None,
        offset: int = 0,
        limit: int = 24,
    ) -> dict[str, Any]:
        """Enumerate workbench modules or menus via IWorkspaceRegistry."""
        return _discover_workbench_rows(dispatcher, services, section, query, module_id, offset, limit)

    @server.tool(annotations=read_hint)
    async def discover_ui(
        text: str = "",
        offset: int = 0,
        limit: int = 100,
        visible_only: bool = False,
        *,
        parent_handle: str | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """Discover constructed UI actions/controls if a UI host is attached."""
        if services.ui_adapter is not None:
            return services.ui_adapter.discover_ui(
                text=text,
                offset=offset,
                limit=limit,
                visible_only=visible_only,
                parent_handle=parent_handle,
                workspace_id=workspace_id,
            )
        return {"headless": True, "items": [], "total": 0}

    @server.tool(annotations=read_hint)
    async def list_ui_panels(
        offset: int = 0,
        limit: int = 40,
        visible_only: bool = False,
        *,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """List registered workspace panels."""
        _ = (visible_only, workspace_id)
        panels = services.workspaces.list_panels() if services.workspaces is not None else ()
        rows = [msgspec.to_builtins(p.descriptor) for p in panels]
        return dispatcher._paginate(rows, max(0, offset), max(1, limit))

    @server.tool(annotations=read_hint)
    async def read_canvas(
        handle: str | None = None,
        offset: int = 0,
        limit: int = 25,
        *,
        seconds: float | None = None,
        kind: str | None = None,
        include_unmapped: bool = False,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """List or read painted canvases (headless returns metadata summary)."""
        return {
            "handle": handle,
            "kind": kind,
            "seconds": seconds,
            "include_unmapped": include_unmapped,
            "workspace_id": workspace_id or "main",
            "canvases": [],
            "offset": offset,
            "limit": limit,
        }

    @server.tool(annotations=read_hint)
    async def read_control(
        handle: str,
        *,
        text_offset: int = 0,
        text_limit: int = 8000,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """Read a UI control via optional UI adapter."""
        if services.ui_adapter is not None:
            return services.ui_adapter.read_control(handle, text_offset, text_limit, workspace_id)
        return {"headless": True, "handle": handle, "available": False}

    @server.tool(annotations=read_hint)
    async def list_ui_items(
        handle: str,
        parent_path: list[int] | None = None,
        offset: int = 0,
        limit: int = 100,
        *,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """List items in a table/list/tree control via optional UI adapter."""
        if services.ui_adapter is not None:
            return services.ui_adapter.list_items(handle, parent_path, offset, limit, workspace_id)
        return {"headless": True, "handle": handle, "items": [], "total": 0}

    @server.tool(annotations=read_hint)
    async def read_3d_view(
        section: Literal["summary", "camera", "hardware", "point", "assets", "godot_stage"] = "summary",
        offset: int = 0,
        limit: int = 40,
        *,
        point: dict[str, Any] | None = None,
        workspace_id: str | None = None,
    ) -> dict[str, Any]:
        """Read the DX12 view or godot_stage (this session's preview inputs, no live player telemetry)."""
        return _build_read_3d_view(dispatcher, services, section, offset, limit, point, workspace_id)

    @server.tool(annotations=read_hint)
    async def video_export_status(workspace_id: str) -> dict[str, Any]:
        """Read status of an offline PyAV/DX12 video export job."""
        job = dispatcher._video_jobs.get(workspace_id)
        return {"workspace_id": workspace_id, "job": job, "active": bool(job and job.get("status") == "running")}


def _register_workspace_draft_read_tools(
    server: MCPServer,
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    read_hint: ToolAnnotations,
) -> None:
    @server.tool(annotations=read_hint)
    async def list_workspaces() -> dict[str, Any]:
        """List synchronized independent workspaces."""
        return {"workspaces": [{"id": "main", "kind": "main"}, *dispatcher._independent_workspaces.values()]}

    @server.tool(annotations=read_hint)
    async def workspace_task_status(workspace_id: str) -> dict[str, Any]:
        """Read offline task summary for an independent workspace."""
        return {"workspace_id": workspace_id, "task": dispatcher._video_jobs.get(workspace_id)}

    @server.tool(annotations=read_hint)
    async def read_topview_canvas(offset: int = 0, limit: int = 50) -> dict[str, Any]:
        """Read persisted TopView canvas layout items."""
        tv = dispatcher.doc.substores.topview_state
        return {
            "active_page_id": tv.active_page_id,
            **dispatcher._paginate(list(tv.shapes), max(0, offset), max(1, limit)),
        }

    @server.tool(annotations=read_hint)
    async def read_effect_draft(include_program: bool = False) -> dict[str, Any]:
        """Read Effect draft state, target scope, and optional v3 program source."""
        out: dict[str, Any] = {
            "has_draft": dispatcher._effect_draft is not None,
            "target_token": dispatcher._effect_draft_token,
            "target_scope": {
                "selected_count": len(services.selected_fixture_ids),
                "fixture_sample": list(services.selected_fixture_ids[:16]),
            },
        }
        if include_program:
            out["program"] = dispatcher._effect_draft
        return out

    @server.tool(annotations=read_hint)
    async def read_preset_draft(family: PresetFamily) -> dict[str, Any]:
        """Read current editable preset draft for clip_post, audio_mod, or matrix."""
        return {"family": family, "draft": dispatcher._preset_drafts.get(family)}

    @server.tool(annotations=read_hint)
    async def job_status(job_id: str) -> dict[str, Any]:
        """Read an existing idempotent mutation receipt by job_id / request_id."""
        rec = dispatcher._receipts.get(job_id)
        return rec if rec is not None else {"job_id": job_id, "status": "not_found"}


def register_read_tools(
    server: MCPServer,
    dispatcher: _McpDispatcher,
    services: McpRuntimeServices,
    read_hint: ToolAnnotations,
) -> None:
    """Register `qascade://application` resource and the 22 read/discovery MCP tools."""
    _register_core_read_tools(server, dispatcher, services, read_hint)
    _register_ui_3d_read_tools(server, dispatcher, services, read_hint)
    _register_workspace_draft_read_tools(server, dispatcher, services, read_hint)
