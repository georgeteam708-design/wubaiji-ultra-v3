"""Shared MCP server tool inventory, type literals, and runtime service contracts."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Literal, Protocol, runtime_checkable

from wubaiji.domain.enums import UiMode
from wubaiji.domain.project import ProjectDocument
from wubaiji.ports.registries import IEffectRegistry, IWorkspaceRegistry
from wubaiji.ports.services import (
    IAudioEngine,
    IEventBus,
    ILiveMixerService,
    IPlaybackService,
    IProjectSession,
    IRender3DHost,
    IUndoService,
)

from .harness import PolicyGate

# Authoritative 55-tool inventory matching `golden_baselines/feature_ui_parity_manifest.json`
EXPECTED_MCP_TOOL_NAMES: Final[tuple[str, ...]] = (
    "describe_application",
    "read_current_screen",
    "read_project",
    "read_edit_context",
    "get_fixtures",
    "read_output",
    "read_clip_frames",
    "list_effects",
    "discover_workbench",
    "discover_ui",
    "list_ui_panels",
    "read_canvas",
    "read_control",
    "list_ui_items",
    "read_3d_view",
    "video_export_status",
    "list_workspaces",
    "workspace_task_status",
    "read_topview_canvas",
    "read_effect_draft",
    "read_preset_draft",
    "job_status",
    "select_fixtures",
    "set_channels",
    "release_channels",
    "transport",
    "history",
    "set_scene_pose",
    "authoring",
    "operate_3d_view",
    "start_video_export",
    "cancel_video_export",
    "apply_effect",
    "edit_effect_draft",
    "edit_preset_draft",
    "navigate_ui",
    "save_project",
    "operate_ui",
    "timeline_edit",
    "clip_keyframe_edit",
    "clip_post_edit",
    "dispatch_scene_ops",
    "fixture_group_ops",
    "switch_ui_mode",
    "create_show_project",
    "define_fixture_type",
    "patch_fixtures",
    "import_project_audio",
    "read_modifier_studio",
    "preview_modifier_studio",
    "edit_modifier_studio",
    "programme_edit",
    "read_spatial_authoring",
    "plan_spatial_authoring",
    "edit_spatial_authoring",
)

PresetFamily = Literal["clip_post", "audio_mod", "matrix"]
PresetAction = Literal["stage", "preview", "stop_preview", "discard", "save"]
HoldModeLiteral = Literal["none", "last_frame", "last_cycle"]
NavigationPage = Literal[
    "timeline",
    "effect",
    "clip_post",
    "audio_mod",
    "matrix",
    "programmer",
    "topview",
    "dispatch",
    "linker",
    "patch",
    "monitor",
    "network",
    "programs",
    "settings",
    "engine3d",
    "minimal_studio",
    "scene_vault",
    "workspace_module",
]
TimelineAction = Literal[
    "read",
    "add_track",
    "delete_track",
    "move_track",
    "create_clip",
    "create_placeholder",
    "move_clip",
    "resize_clip",
    "split_clip",
    "delete_clip",
    "set_speed",
    "set_direction",
    "set_wings",
    "set_light_tracking",
    "set_hold",
    "set_fades",
    "rename",
]
DirectionLiteral = Literal[
    "none",
    "ltr",
    "rtl",
    "ftb",
    "btf",
    "cw",
    "ccw",
    "ctr",
    "rtc",
    "alt",
    "alt_block",
    "wave",
    "cascade",
    "rev_cascade",
    "zigzag",
    "random",
]
SpatialSection = Literal[
    "actions",
    "boat",
    "groups",
    "dispatch",
    "device_catalogue",
    "selection",
    "hierarchy",
    "terrain",
    "curves",
    "route_runner",
    "3d_settings",
    "viewport",
    "models",
    "model_surfaces",
    "cameras",
    "switchers",
    "camera_pilot",
    "camera_tracks",
    "projectors",
    "screens",
    "lasers",
    "fireworks",
    "drone_points",
    "fill_points",
    "point_layout",
    "point_layout_devices",
    "point_layout_csv",
]

_MAX_RECEIPTS: Final[int] = 256


@runtime_checkable
class IMcpUiAdapter(Protocol):
    """Optional L4 UI introspection/navigation adapter injected at CompositionRoot (never required)."""

    def current_screen(self, workspace_id: str | None, offset: int, limit: int) -> dict[str, Any]: ...
    def discover_ui(self, **kwargs: Any) -> dict[str, Any]: ...
    def read_control(
        self, handle: str, text_offset: int, text_limit: int, workspace_id: str | None
    ) -> dict[str, Any]: ...
    def list_items(
        self, handle: str, parent_path: list[int] | None, offset: int, limit: int, workspace_id: str | None
    ) -> dict[str, Any]: ...
    def navigate(self, page: str, target_id: str | None, independent: bool) -> dict[str, Any]: ...
    def operate(self, handle: str, operation: str, value: Any, workspace_id: str | None) -> dict[str, Any]: ...


@dataclass
class McpRuntimeServices:
    """Pure L1 service container powering all 55 MCP tools (zero Qt/UI imports)."""

    session: IProjectSession
    playback: IPlaybackService
    mixer: ILiveMixerService
    undo: IUndoService
    render3d: IRender3DHost
    effects: IEffectRegistry | None = None
    workspaces: IWorkspaceRegistry | None = None
    audio: IAudioEngine | None = None
    event_bus: IEventBus | None = None
    policy_gate: PolicyGate | None = None
    ui_adapter: IMcpUiAdapter | None = None
    save_handler: Callable[[ProjectDocument, str | None], str] | None = None
    video_export_starter: Callable[[str, Mapping[str, Any]], dict[str, Any]] | None = None
    video_export_canceller: Callable[[str, str], dict[str, Any]] | None = None
    selected_fixture_ids: list[str] = field(default_factory=list)
    ui_mode: UiMode = UiMode.CLASSIC
