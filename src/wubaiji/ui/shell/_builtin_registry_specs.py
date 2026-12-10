"""Builtin panel catalog groups, 26 PanelSpec definitions, and 6 canonical WorkspaceLayoutSpec specs."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor

PanelWidgetFactory = Callable[[Any, Any], Any]

# =============================================================================
# 4 Canonical Panel Catalog Groups + Standalone Viewport
# =============================================================================

PANEL_CATALOG_GROUPS: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    (
        "三维舞台",
        ("scene3d_view", "scene3d_objects", "scene3d_library", "scene3d_properties"),
    ),
    (
        "编曲与演出",
        (
            "timeline",
            "programme",
            "programmer",
            "effects",
            "matrix",
            "clip_studio",
            "dispatch",
            "oarsmen_stage",
            "modifier_studio",
        ),
    ),
    (
        "平面与配接",
        ("topview", "patch", "fixture_groups", "processor", "network", "monitor"),
    ),
    (
        "脚本与助手",
        (
            "route_animator",
            "audio_mod_draw",
            "audio_mod_editor",
            "joystick",
            "ai_chat",
            "tutorial",
        ),
    ),
)

STANDALONE_VIEWPORT_GROUP: Final[str] = "独立视口"


@dataclass(frozen=True, slots=True)
class PanelSpec:
    """Canonical metadata for one of the 26 Wubaiji ULTRA workbench panels."""

    panel_id: str
    object_name: str
    title: str
    icon_name: str
    catalog_group: str
    in_panel_catalog: bool
    default_dock_zone: str  # Center | Left | Right | Top | Bottom
    closable: bool = True
    minimal_mode_title: str | None = None
    scrollable_min_width: int | None = None
    is_extra_dock: bool = False
    shortcut: str | None = None
    preferred_neighbors: tuple[str, ...] = ()
    order: int = 100

    def display_title(self, ui_mode: UiMode = UiMode.CLASSIC) -> str:
        """Return localized dock title honoring Minimal Mode overrides."""
        if ui_mode == UiMode.MINIMAL and self.minimal_mode_title:
            return self.minimal_mode_title
        return self.title

    def to_panel_descriptor(self) -> PanelDescriptor:
        """Convert to L1 pure `PanelDescriptor` contract."""
        return PanelDescriptor(
            panel_id=self.panel_id,
            title=self.title,
            icon_name=self.icon_name,
            default_dock_zone=self.default_dock_zone.lower(),
            shortcut=self.shortcut or "",
            supported_ui_modes=(UiMode.CLASSIC, UiMode.MINIMAL),
            workspace_presets=tuple(
                layout.layout_id
                for layout in WORKSPACE_LAYOUT_SPECS.values()
                if self.panel_id in layout.recommended_panels or self.panel_id in layout.open_panels
            )
            or ("construction",),
            closable=self.closable,
            singleton=True,
            order=self.order,
        )


PANEL_SPECS: Final[tuple[PanelSpec, ...]] = (
    PanelSpec(
        panel_id="timeline",
        object_name="workspace_timeline",
        title="时间线",
        minimal_mode_title="极简时间线",
        icon_name="timeline-event",
        catalog_group="编曲与演出",
        in_panel_catalog=True,
        default_dock_zone="Bottom",
        closable=False,
        scrollable_min_width=None,
        is_extra_dock=False,
        shortcut=None,
        preferred_neighbors=("scene3d_library", "scene3d_view", "patch"),
        order=10,
    ),
    PanelSpec(
        panel_id="topview",
        object_name="workspace_topview",
        title="TopView 视图",
        minimal_mode_title=None,
        icon_name="layout-grid",
        catalog_group="平面与配接",
        in_panel_catalog=True,
        default_dock_zone="Bottom",
        closable=True,
        scrollable_min_width=None,
        is_extra_dock=False,
        shortcut="Ctrl+2",
        preferred_neighbors=("scene3d_view", "timeline", "network"),
        order=20,
    ),
    PanelSpec(
        panel_id="processor",
        object_name="workspace_processor",
        title="关联器 Linker",
        minimal_mode_title=None,
        icon_name="git-merge",
        catalog_group="平面与配接",
        in_panel_catalog=True,
        default_dock_zone="Bottom",
        closable=True,
        scrollable_min_width=None,
        is_extra_dock=False,
        shortcut=None,
        preferred_neighbors=("clip_studio", "network", "programmer"),
        order=30,
    ),
    PanelSpec(
        panel_id="viewer",
        object_name="workspace_viewer",
        title="三维视口",
        minimal_mode_title=None,
        icon_name="cube",
        catalog_group=STANDALONE_VIEWPORT_GROUP,
        in_panel_catalog=False,
        default_dock_zone="Center",
        closable=False,
        scrollable_min_width=None,
        is_extra_dock=False,
        shortcut=None,
        preferred_neighbors=(),
        order=40,
    ),
    PanelSpec(
        panel_id="programme",
        object_name="workspace_programme",
        title="节目",
        minimal_mode_title=None,
        icon_name="playlist",
        catalog_group="编曲与演出",
        in_panel_catalog=True,
        default_dock_zone="Left",
        closable=True,
        scrollable_min_width=0,
        is_extra_dock=False,
        shortcut=None,
        preferred_neighbors=("scene3d_objects", "fixture_groups", "patch"),
        order=50,
    ),
    PanelSpec(
        panel_id="programmer",
        object_name="workspace_programmer",
        title="编程器",
        minimal_mode_title="统一效果创作台",
        icon_name="adjustments",
        catalog_group="编曲与演出",
        in_panel_catalog=True,
        default_dock_zone="Right",
        closable=True,
        scrollable_min_width=0,
        is_extra_dock=False,
        shortcut="Ctrl+1",
        preferred_neighbors=("scene3d_properties", "effects", "monitor"),
        order=60,
    ),
    PanelSpec(
        panel_id="network",
        object_name="workspace_network",
        title="控制接入",
        minimal_mode_title=None,
        icon_name="network",
        catalog_group="平面与配接",
        in_panel_catalog=True,
        default_dock_zone="Right",
        closable=True,
        scrollable_min_width=0,
        is_extra_dock=False,
        shortcut="Ctrl+9",
        preferred_neighbors=("monitor", "programmer", "scene3d_properties"),
        order=70,
    ),
    PanelSpec(
        panel_id="monitor",
        object_name="workspace_monitor",
        title="输出监视",
        minimal_mode_title=None,
        icon_name="activity",
        catalog_group="平面与配接",
        in_panel_catalog=True,
        default_dock_zone="Right",
        closable=True,
        scrollable_min_width=430,
        is_extra_dock=False,
        shortcut=None,
        preferred_neighbors=("network", "programmer", "scene3d_properties"),
        order=80,
    ),
    PanelSpec(
        panel_id="patch",
        object_name="workspace_patch",
        title="配接",
        minimal_mode_title=None,
        icon_name="plug-connected",
        catalog_group="平面与配接",
        in_panel_catalog=True,
        default_dock_zone="Left",
        closable=True,
        scrollable_min_width=360,
        is_extra_dock=False,
        shortcut="Ctrl+6",
        preferred_neighbors=("fixture_groups", "programme", "scene3d_library"),
        order=90,
    ),
    PanelSpec(
        panel_id="fixture_groups",
        object_name="workspace_fixture_groups",
        title="设备组",
        minimal_mode_title=None,
        icon_name="folder",
        catalog_group="平面与配接",
        in_panel_catalog=True,
        default_dock_zone="Left",
        closable=True,
        scrollable_min_width=0,
        is_extra_dock=False,
        shortcut="Ctrl+5",
        preferred_neighbors=("patch", "programme", "network"),
        order=100,
    ),
    PanelSpec(
        panel_id="effects",
        object_name="workspace_effects",
        title="效果预设库",
        minimal_mode_title=None,
        icon_name="sparkles",
        catalog_group="编曲与演出",
        in_panel_catalog=True,
        default_dock_zone="Bottom",
        closable=True,
        scrollable_min_width=None,
        is_extra_dock=False,
        shortcut="Ctrl+3",
        preferred_neighbors=("programmer", "scene3d_view", "scene3d_properties", "scene3d_library", "matrix"),
        order=110,
    ),
    PanelSpec(
        panel_id="matrix",
        object_name="workspace_matrix",
        title="矩阵幻灯片",
        minimal_mode_title=None,
        icon_name="layout-grid",
        catalog_group="编曲与演出",
        in_panel_catalog=True,
        default_dock_zone="Bottom",
        closable=True,
        scrollable_min_width=360,
        is_extra_dock=False,
        shortcut="Ctrl+7",
        preferred_neighbors=("effects", "programmer", "scene3d_library"),
        order=120,
    ),
    PanelSpec(
        panel_id="dispatch",
        object_name="workspace_dispatch",
        title="调度台",
        minimal_mode_title="效果存储台",
        icon_name="broadcast",
        catalog_group="编曲与演出",
        in_panel_catalog=True,
        default_dock_zone="Right",
        closable=True,
        scrollable_min_width=430,
        is_extra_dock=False,
        shortcut="Ctrl+4",
        preferred_neighbors=("programmer", "monitor", "scene3d_properties"),
        order=130,
    ),
    PanelSpec(
        panel_id="clip_studio",
        object_name="workspace_clip_studio",
        title="Clip 处理",
        minimal_mode_title=None,
        icon_name="cards",
        catalog_group="编曲与演出",
        in_panel_catalog=True,
        default_dock_zone="Bottom",
        closable=True,
        scrollable_min_width=360,
        is_extra_dock=False,
        shortcut="Ctrl+8",
        preferred_neighbors=("effects", "programmer", "timeline"),
        order=140,
    ),
    PanelSpec(
        panel_id="tutorial",
        object_name="workspace_tutorial",
        title="教程与说明书",
        minimal_mode_title=None,
        icon_name="book",
        catalog_group="脚本与助手",
        in_panel_catalog=True,
        default_dock_zone="Right",
        closable=True,
        scrollable_min_width=780,
        is_extra_dock=False,
        shortcut=None,
        preferred_neighbors=("scene3d_properties", "programmer", "monitor"),
        order=150,
    ),
    PanelSpec(
        panel_id="route_animator",
        object_name="workspace_route_animator",
        title="跑动编排",
        minimal_mode_title=None,
        icon_name="route",
        catalog_group="脚本与助手",
        in_panel_catalog=True,
        default_dock_zone="Right",
        closable=True,
        scrollable_min_width=360,
        is_extra_dock=True,
        shortcut=None,
        preferred_neighbors=("topview", "effects", "programmer"),
        order=160,
    ),
    PanelSpec(
        panel_id="audio_mod_draw",
        object_name="workspace_audio_mod_draw",
        title="音频调制 Draw",
        minimal_mode_title=None,
        icon_name="wave-sine",
        catalog_group="脚本与助手",
        in_panel_catalog=True,
        default_dock_zone="Right",
        closable=True,
        scrollable_min_width=0,
        is_extra_dock=True,
        shortcut=None,
        preferred_neighbors=("timeline", "scene3d_view", "effects", "programmer"),
        order=170,
    ),
    PanelSpec(
        panel_id="audio_mod_editor",
        object_name="workspace_audio_mod_editor",
        title="音频调制编辑",
        minimal_mode_title=None,
        icon_name="adjustments",
        catalog_group="脚本与助手",
        in_panel_catalog=True,
        default_dock_zone="Right",
        closable=True,
        scrollable_min_width=360,
        is_extra_dock=True,
        shortcut=None,
        preferred_neighbors=("audio_mod_draw", "timeline", "programmer"),
        order=180,
    ),
    PanelSpec(
        panel_id="joystick",
        object_name="workspace_joystick",
        title="外接摇杆设备",
        minimal_mode_title=None,
        icon_name="device-gamepad-2",
        catalog_group="脚本与助手",
        in_panel_catalog=True,
        default_dock_zone="Right",
        closable=True,
        scrollable_min_width=0,
        is_extra_dock=True,
        shortcut=None,
        preferred_neighbors=("network", "programmer", "scene3d_properties"),
        order=190,
    ),
    PanelSpec(
        panel_id="ai_chat",
        object_name="workspace_ai_chat",
        title="AI 助手",
        minimal_mode_title=None,
        icon_name="message-chatbot",
        catalog_group="脚本与助手",
        in_panel_catalog=True,
        default_dock_zone="Right",
        closable=True,
        scrollable_min_width=None,
        is_extra_dock=True,
        shortcut=None,
        preferred_neighbors=("scene3d_properties", "programmer", "monitor"),
        order=200,
    ),
    PanelSpec(
        panel_id="scene3d_view",
        object_name="workspace_scene3d_view",
        title="三维视口",
        minimal_mode_title=None,
        icon_name="cube",
        catalog_group="三维舞台",
        in_panel_catalog=True,
        default_dock_zone="Center",
        closable=True,
        scrollable_min_width=None,
        is_extra_dock=False,
        shortcut=None,
        preferred_neighbors=("topview", "timeline", "network"),
        order=210,
    ),
    PanelSpec(
        panel_id="scene3d_objects",
        object_name="workspace_scene3d_objects",
        title="三维对象",
        minimal_mode_title=None,
        icon_name="list-tree",
        catalog_group="三维舞台",
        in_panel_catalog=True,
        default_dock_zone="Right",
        closable=True,
        scrollable_min_width=None,
        is_extra_dock=False,
        shortcut=None,
        preferred_neighbors=("scene3d_properties", "programmer", "monitor"),
        order=220,
    ),
    PanelSpec(
        panel_id="scene3d_library",
        object_name="workspace_scene3d_library",
        title="三维组件库",
        minimal_mode_title=None,
        icon_name="packages",
        catalog_group="三维舞台",
        in_panel_catalog=True,
        default_dock_zone="Bottom",
        closable=True,
        scrollable_min_width=430,
        is_extra_dock=False,
        shortcut=None,
        preferred_neighbors=("timeline", "effects", "patch"),
        order=230,
    ),
    PanelSpec(
        panel_id="scene3d_properties",
        object_name="workspace_scene3d_properties",
        title="三维属性",
        minimal_mode_title=None,
        icon_name="list-details",
        catalog_group="三维舞台",
        in_panel_catalog=True,
        default_dock_zone="Right",
        closable=True,
        scrollable_min_width=None,
        is_extra_dock=False,
        shortcut=None,
        preferred_neighbors=("programmer", "scene3d_objects", "monitor"),
        order=240,
    ),
    PanelSpec(
        panel_id="oarsmen_stage",
        object_name="workspace_oarsmen_stage",
        title="平面编排 Boat Oarsmen",
        minimal_mode_title=None,
        icon_name="compass",
        catalog_group="编曲与演出",
        in_panel_catalog=True,
        default_dock_zone="Center",
        closable=True,
        scrollable_min_width=None,
        is_extra_dock=True,
        shortcut=None,
        preferred_neighbors=(),
        order=250,
    ),
    PanelSpec(
        panel_id="modifier_studio",
        object_name="workspace_modifier_studio",
        title="信号修改器工坊",
        minimal_mode_title=None,
        icon_name="git-merge",
        catalog_group="编曲与演出",
        in_panel_catalog=True,
        default_dock_zone="Right",
        closable=True,
        scrollable_min_width=None,
        is_extra_dock=True,
        shortcut=None,
        preferred_neighbors=(),
        order=260,
    ),
)

PANEL_SPECS_BY_ID: Final[dict[str, PanelSpec]] = {spec.panel_id: spec for spec in PANEL_SPECS}

# =============================================================================
# 6 Canonical Workspace Layouts (5 Classic + 1 Minimal Studio)
# =============================================================================

DEFAULT_CLASSIC_WORKSPACE: Final[str] = "construction"
MINIMAL_WORKSPACE_ID: Final[str] = "minimal_studio"

MINIMAL_TITLE_OVERRIDES: Final[dict[str, str]] = {
    "programmer": "统一效果创作台",
    "dispatch": "效果存储台",
    "timeline": "极简时间线",
}


@dataclass(frozen=True, slots=True)
class WorkspaceSplitSpec:
    """Single dock split step relative to an anchor panel (or root when `anchor` is None)."""

    panel: str
    anchor: str | None
    side: str  # Center | Left | Right | Top | Bottom


@dataclass(frozen=True, slots=True)
class WorkspaceTabSpec:
    """Tab pairing specification (e.g. Quad workspace stacked tabs)."""

    panel: str
    tab_with: str


@dataclass(frozen=True, slots=True)
class WorkspaceLayoutSpec:
    """Canonical specification for one of the 6 Wubaiji ULTRA workspace layouts."""

    layout_id: str
    title: str
    ui_mode: UiMode
    shortcut: str | None
    in_top_bar: bool
    recommended_panels: tuple[str, ...]
    splits: tuple[WorkspaceSplitSpec, ...]
    quad_tabs: tuple[WorkspaceTabSpec, ...] = ()
    companion_tabs: tuple[WorkspaceTabSpec, ...] = ()
    open_panels: tuple[str, ...] = ()
    alternate_stage_tabs: tuple[str, ...] = ()
    pane_title_overrides: Mapping[str, str] = ()  # type: ignore[assignment]
    primary_stage_ratio: float = 0.72


WORKSPACE_LAYOUT_SPECS: Final[dict[str, WorkspaceLayoutSpec]] = {
    "construction": WorkspaceLayoutSpec(
        layout_id="construction",
        title="3D 建造",
        ui_mode=UiMode.CLASSIC,
        shortcut="Ctrl+Shift+1",
        in_top_bar=True,
        recommended_panels=("scene3d_view", "scene3d_objects", "scene3d_library", "scene3d_properties"),
        splits=(
            WorkspaceSplitSpec("scene3d_view", None, "Center"),
            WorkspaceSplitSpec("scene3d_objects", "scene3d_view", "Right"),
            WorkspaceSplitSpec("scene3d_library", "scene3d_view", "Bottom"),
            WorkspaceSplitSpec("scene3d_properties", "scene3d_objects", "Bottom"),
        ),
        companion_tabs=(WorkspaceTabSpec("ai_chat", "scene3d_properties"),),
        pane_title_overrides={},
        primary_stage_ratio=0.72,
    ),
    "arrangement": WorkspaceLayoutSpec(
        layout_id="arrangement",
        title="编曲与时间线",
        ui_mode=UiMode.CLASSIC,
        shortcut="Ctrl+Shift+2",
        in_top_bar=True,
        recommended_panels=("timeline", "programme", "programmer", "topview"),
        splits=(
            WorkspaceSplitSpec("timeline", None, "Center"),
            WorkspaceSplitSpec("programme", "timeline", "Left"),
            WorkspaceSplitSpec("programmer", "timeline", "Right"),
            WorkspaceSplitSpec("topview", "timeline", "Top"),
        ),
        pane_title_overrides={},
        primary_stage_ratio=0.68,
    ),
    "control": WorkspaceLayoutSpec(
        layout_id="control",
        title="控制接入与输出",
        ui_mode=UiMode.CLASSIC,
        shortcut="Ctrl+Shift+3",
        in_top_bar=True,
        recommended_panels=("network", "monitor", "fixture_groups", "patch"),
        splits=(
            WorkspaceSplitSpec("network", None, "Center"),
            WorkspaceSplitSpec("monitor", "network", "Right"),
            WorkspaceSplitSpec("fixture_groups", "network", "Bottom"),
            WorkspaceSplitSpec("patch", "monitor", "Bottom"),
        ),
        pane_title_overrides={},
        primary_stage_ratio=0.55,
    ),
    "oarsmen": WorkspaceLayoutSpec(
        layout_id="oarsmen",
        title="平面编排舞台",
        ui_mode=UiMode.CLASSIC,
        shortcut=None,
        in_top_bar=True,
        recommended_panels=("oarsmen_stage", "dispatch", "timeline"),
        splits=(
            WorkspaceSplitSpec("oarsmen_stage", None, "Center"),
            WorkspaceSplitSpec("dispatch", "oarsmen_stage", "Right"),
            WorkspaceSplitSpec("timeline", "oarsmen_stage", "Bottom"),
        ),
        pane_title_overrides={},
        primary_stage_ratio=0.92,
    ),
    "quad": WorkspaceLayoutSpec(
        layout_id="quad",
        title="四分屏全能",
        ui_mode=UiMode.CLASSIC,
        shortcut="Ctrl+Shift+4",
        in_top_bar=False,
        recommended_panels=(
            "scene3d_view",
            "scene3d_properties",
            "programmer",
            "timeline",
            "scene3d_library",
            "effects",
            "topview",
        ),
        splits=(
            WorkspaceSplitSpec("scene3d_view", None, "Center"),
            WorkspaceSplitSpec("scene3d_properties", "scene3d_view", "Right"),
            WorkspaceSplitSpec("timeline", "scene3d_view", "Bottom"),
            WorkspaceSplitSpec("scene3d_library", "scene3d_properties", "Bottom"),
        ),
        quad_tabs=(
            WorkspaceTabSpec("programmer", "scene3d_properties"),
            WorkspaceTabSpec("effects", "scene3d_library"),
            WorkspaceTabSpec("topview", "scene3d_library"),
        ),
        companion_tabs=(WorkspaceTabSpec("ai_chat", "scene3d_properties"),),
        pane_title_overrides={},
        primary_stage_ratio=0.58,
    ),
    MINIMAL_WORKSPACE_ID: WorkspaceLayoutSpec(
        layout_id=MINIMAL_WORKSPACE_ID,
        title="极简模式 (Minimal Studio)",
        ui_mode=UiMode.MINIMAL,
        shortcut="Ctrl+Shift+M",
        in_top_bar=False,
        open_panels=("dispatch", "oarsmen_stage", "programmer", "scene3d_view", "timeline", "topview"),
        recommended_panels=("scene3d_view", "programmer", "dispatch", "timeline"),
        splits=(
            WorkspaceSplitSpec("scene3d_view", None, "Center"),
            WorkspaceSplitSpec("programmer", "scene3d_view", "Right"),
            WorkspaceSplitSpec("dispatch", "programmer", "Right"),
            WorkspaceSplitSpec("timeline", None, "Bottom"),
        ),
        alternate_stage_tabs=("topview", "oarsmen_stage"),
        pane_title_overrides=MINIMAL_TITLE_OVERRIDES,
        primary_stage_ratio=0.66,
    ),
}

CLASSIC_LAYOUT_IDS: Final[tuple[str, ...]] = ("construction", "arrangement", "control", "oarsmen", "quad")
ALL_LAYOUT_IDS: Final[tuple[str, ...]] = (*CLASSIC_LAYOUT_IDS, MINIMAL_WORKSPACE_ID)
