"""First-class `PySide6QtAds.CDockManager` workspace host supporting all 6 v2.0.0 layouts.

Design invariants:
- Strictly `PySide6` + `PySide6QtAds` (`CDockManager` / `CDockWidget` / `CDockAreaWidget`).
- ZERO duplicate `setStyleSheet()` on `CDockManager` (master QSS in `ui/theme/stylesheet.py`
  is the single source of truth for all ADS dock chrome).
- Exact v2.0.0 `[⊞ 模块]` grouped pane switcher + `[⤢]` maximize button mounted on every
  `CDockAreaTitleBar`, matching `v2_*.png`.
- Exact v2.0.0 per-workspace splitter proportions across ALL 6 layouts:
  - `construction`: 73%/27% H; left 66%/34% V; right 44%/56% V
  - `arrangement`: 18%/56%/26% H; center `topview`/`timeline` 44%/56% V
  - `control`: 48%/52% H; left 52%/48% V; right 50%/50% V
  - `oarsmen`: `oarsmen_stage` 72% / `dispatch` 28% H; top 74% / `timeline` 26% V
    (internal canvas inside `SpatialChoreographyPanel` stays >=92%!)
  - `quad`: 52%/48% H; left 54%/46% V; right 54%/46% V (primary tabs focused cleanly!)
  - `minimal_studio`: 47%/32%/21% H; top 63% / `timeline` 37% V
- Keeps live panel widgets (including the DX12 HWND viewport) alive across layout switches
  so swapchains are never destroyed on Classic <-> Minimal transitions.
"""

from __future__ import annotations

import base64
import logging
from typing import Any, Final

import PySide6QtAds as QtAds
import shiboken6
from PySide6.QtCore import QByteArray, QObject, QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QMainWindow,
    QMenu,
    QSplitter,
    QStackedWidget,
    QToolButton,
    QWidget,
)

from wubaiji.domain.enums import UiMode
from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.stylesheet import clear_qtads_default_stylesheet, set_widget_semantic_props
from wubaiji.ui.theme.tokens import CHROME_COLOR_TOKENS, EDITOR_IVORY

from .registry import (
    DEFAULT_CLASSIC_WORKSPACE,
    MINIMAL_WORKSPACE_ID,
    PanelSpec,
    WorkspaceLayoutSpec,
    WorkspaceRegistry,
)

_LOG = logging.getLogger(__name__)

_SIDE_TO_ADS_AREA: dict[str, Any] = {
    "Center": QtAds.CenterDockWidgetArea,
    "Left": QtAds.LeftDockWidgetArea,
    "Right": QtAds.RightDockWidgetArea,
    "Top": QtAds.TopDockWidgetArea,
    "Bottom": QtAds.BottomDockWidgetArea,
}

# Canonical Classic dock slots that mount specialized Minimal Studio panels in `UiMode.MINIMAL`.
_MINIMAL_PANEL_SWAPS: Final[dict[str, str]] = {
    "programmer": "unified_studio",
    "dispatch": "scene_vault",
    "timeline": "minimal_timeline",
}

# Exact v2.0.0 workspace proportion specs (`engine3d_workspace_modes.py:429-454`)
WORKSPACE_PAIR_RATIOS: Final[dict[str, tuple[tuple[str, Qt.Orientation, int], ...]]] = {
    "construction": (
        ("scene3d_objects", Qt.Orientation.Horizontal, 27),
        ("scene3d_library", Qt.Orientation.Vertical, 34),
        ("scene3d_properties", Qt.Orientation.Vertical, 56),
    ),
    "control": (
        ("network", Qt.Orientation.Horizontal, 48),
        ("fixture_groups", Qt.Orientation.Vertical, 48),
        ("patch", Qt.Orientation.Vertical, 50),
    ),
    "oarsmen": (
        ("oarsmen_stage", Qt.Orientation.Horizontal, 72),
        ("timeline", Qt.Orientation.Vertical, 26),
    ),
    "quad": (
        ("scene3d_view", Qt.Orientation.Horizontal, 52),
        ("timeline", Qt.Orientation.Vertical, 46),
        ("scene3d_library", Qt.Orientation.Vertical, 46),
    ),
}

WORKSPACE_ROW_RATIOS: Final[dict[str, tuple[tuple[str, str, str], tuple[int, int, int]]]] = {
    "arrangement": (("programme", "timeline", "programmer"), (18, 56, 26)),
    MINIMAL_WORKSPACE_ID: (("scene3d_view", "programmer", "dispatch"), (47, 32, 21)),
}

WORKSPACE_EXTRA_VERTICAL_RATIOS: Final[dict[str, tuple[str, int]]] = {
    "arrangement": ("timeline", 56),
    MINIMAL_WORKSPACE_ID: ("timeline", 37),
}


def _splitter_placements(area: Any, orientation: Qt.Orientation) -> dict[QSplitter, int]:
    """Walk parent `QSplitter` lineage of a `CDockAreaWidget` for a given orientation."""
    result: dict[QSplitter, int] = {}
    child: QWidget | None = area
    parent = child.parentWidget() if child is not None else None
    while isinstance(parent, QSplitter):
        if parent.orientation() == orientation and child is not None:
            idx = parent.indexOf(child)
            if idx >= 0:
                result[parent] = idx
        child = parent
        parent = parent.parentWidget()
    return result


def _weighted_sizes(
    sizes: list[int],
    index: int,
    percent: int,
    *,
    min_pane: int = 160,
) -> list[int] | None:
    if index < 0 or index >= len(sizes) or len(sizes) < 2:
        return None
    shown = [i for i, sz in enumerate(sizes) if sz > 0]
    if len(shown) != 2 or index not in shown:
        if len(sizes) != 2:
            return None
        shown = [0, 1]
    other = next(i for i in shown if i != index)
    new = list(sizes)
    full = max(min_pane * 2, sizes[index] + sizes[other])
    target_px = round(full * percent / 100.0)
    clamped = max(min_pane, min(full - min_pane, target_px))
    new[index] = clamped
    new[other] = max(min_pane, full - clamped)
    return new


def _apply_row_weights(
    splitter: QSplitter,
    indices: tuple[int, int, int],
    weights: tuple[int, int, int],
    *,
    min_pane: int = 220,
) -> bool:
    sizes = list(splitter.sizes())
    if len(sizes) < 3 or len(set(indices)) != 3:
        return False
    total = sum(sizes[i] for i in indices)
    if total <= 0:
        total = max(min_pane * 3, splitter.width())
    allocated = [max(min_pane, round(total * pct / 100.0)) for pct in weights]
    diff = total - sum(allocated)
    allocated[1] = max(min_pane, allocated[1] + diff)
    for idx, val in zip(indices, allocated, strict=True):
        sizes[idx] = val
    splitter.setSizes(sizes)
    return True


class DockWorkspaceHost(QObject):
    """Clean first-class PySide6-QtAds dock manager managing all 26 panels & 6 layouts."""

    layout_changed = Signal(str, str)  # (layout_id, ui_mode.value)
    panel_visibility_changed = Signal(str, bool)  # (panel_id, visible)
    active_panel_changed = Signal(str)

    def __init__(
        self,
        main_window: QMainWindow,
        registry: WorkspaceRegistry,
        ctx: Any,
        *,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent or main_window)
        self._window = main_window
        self._registry = registry
        self._ctx = ctx
        self._configure_ads_flags()

        self._manager = QtAds.CDockManager(main_window)
        clear_qtads_default_stylesheet(self._manager)
        self._manager.setObjectName("wubaiji_dock_manager")
        self._configure_ads_icons()
        self._manager.focusedDockWidgetChanged.connect(self._on_focused_dock_changed)

        self._docks: dict[str, Any] = {}
        self._widgets: dict[str, QWidget] = {}
        self._mode_stacks: dict[str, QStackedWidget] = {}
        self._classic_widgets: dict[str, QWidget] = {}
        self._minimal_widgets: dict[str, QWidget] = {}
        self._active_layout_id: str = DEFAULT_CLASSIC_WORKSPACE
        self._last_classic_layout_id: str = DEFAULT_CLASSIC_WORKSPACE
        self._ui_mode: UiMode = UiMode.CLASSIC
        self._maximized_panel_id: str | None = None
        self._pre_maximize_state: QByteArray | None = None
        self._saved_states: dict[str, str] = {}
        self._active_switcher_menu: QMenu | None = None
        self._shutdown_done: bool = False

        self._proportion_timer = QTimer(self)
        self._proportion_timer.setSingleShot(True)
        self._proportion_timer.timeout.connect(self._apply_workspace_proportions)

        self._switcher_timer = QTimer(self)
        self._switcher_timer.setSingleShot(True)
        self._switcher_timer.timeout.connect(self._attach_all_area_switchers)

        for sig_name in ("dockAreaCreated", "dockAreasAdded", "stateRestored", "floatingWidgetCreated"):
            sig = getattr(self._manager, sig_name, None)
            if sig is not None:
                sig.connect(self._schedule_switcher_attach)

    @staticmethod
    def _configure_ads_flags() -> None:
        flags = QtAds.CDockManager.eConfigFlag
        QtAds.CDockManager.setConfigFlag(flags.OpaqueSplitterResize, True)
        QtAds.CDockManager.setConfigFlag(flags.FocusHighlighting, True)
        QtAds.CDockManager.setConfigFlag(flags.DockAreaHasCloseButton, False)
        QtAds.CDockManager.setConfigFlag(flags.DockAreaHasUndockButton, True)
        QtAds.CDockManager.setConfigFlag(flags.DockAreaHasTabsMenuButton, True)
        QtAds.CDockManager.setConfigFlag(flags.ActiveTabHasCloseButton, True)
        QtAds.CDockManager.setConfigFlag(flags.AlwaysShowTabs, True)
        QtAds.CDockManager.setConfigFlag(flags.EqualSplitOnInsertion, False)
        native_flag = getattr(flags, "FloatingContainerForceNativeTitleBar", None)
        if native_flag is not None:
            QtAds.CDockManager.setConfigFlag(native_flag, True)

    def _configure_ads_icons(self) -> None:
        """Bind crisp Warm-Ivory dark-ink Tabler icons onto QtAds (styling lives in master QSS)."""
        icon_provider = QtAds.CDockManager.iconProvider()
        if icon_provider is None:
            return
        ink = CHROME_COLOR_TOKENS["dock_icon_ink"]
        icon_bindings = (
            (QtAds.TabCloseIcon, "x"),
            (QtAds.DockAreaCloseIcon, "x"),
            (QtAds.DockAreaMenuIcon, "chevron-down"),
            (QtAds.DockAreaUndockIcon, "arrows-maximize"),
            (QtAds.DockAreaMinimizeIcon, "minus"),
        )
        for icon_id, tabler_name in icon_bindings:
            icon = load_tabler_icon(tabler_name, size=14, color=ink)
            if not icon.isNull():
                icon_provider.registerCustomIcon(icon_id, icon)

    # ── ADS Titlebar `[⊞ 模块]` Switcher & `[⤢]` Maximize ──────────────────

    def _schedule_switcher_attach(self, *_args: Any) -> None:
        if not self._shutdown_done and not self._switcher_timer.isActive():
            self._switcher_timer.start(0)

    def _iter_dock_areas(self) -> list[Any]:
        areas: list[Any] = []
        if not shiboken6.isValid(self._manager):
            return areas
        containers: list[Any] = [self._manager]
        for flt in self._manager.floatingWidgets():
            if flt is not None and shiboken6.isValid(flt):
                dc = flt.dockContainer() if hasattr(flt, "dockContainer") else flt
                if dc is not None and shiboken6.isValid(dc):
                    containers.append(dc)
        for container in containers:
            if not hasattr(container, "dockAreaCount"):
                continue
            for idx in range(container.dockAreaCount()):
                area = container.dockArea(idx)
                if area is not None and shiboken6.isValid(area):
                    areas.append(area)
        return areas

    def _attach_all_area_switchers(self) -> None:
        if self._shutdown_done:
            return
        for area in self._iter_dock_areas():
            self._attach_area_switcher(area)

    def _attach_area_switcher(self, area: Any) -> None:
        if area is None or not shiboken6.isValid(area) or not hasattr(area, "titleBar"):
            return
        title_bar = area.titleBar()
        if title_bar is None or not shiboken6.isValid(title_bar):
            return
        if title_bar.findChild(QToolButton, "QuadModuleSwitcher") is not None:
            return

        ink = EDITOR_IVORY["ink"]
        switch_btn = QToolButton(title_bar)
        switch_btn.setObjectName("QuadModuleSwitcher")
        switch_btn.setText("模块")
        switch_btn.setIcon(load_tabler_icon("layout-grid", size=13, color=ink))
        switch_btn.setIconSize(QSize(13, 13))
        switch_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        switch_btn.setToolTip("在本分屏内切换或拆分功能模块")
        switch_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        set_widget_semantic_props(switch_btn, role="dock_switcher", repolish=False)
        switch_btn.clicked.connect(lambda _c=False, a=area, b=switch_btn: self._popup_area_switcher(a, b))

        max_btn = QToolButton(title_bar)
        max_btn.setObjectName("QuadMaximizeButton")
        max_btn.setIcon(load_tabler_icon("arrows-maximize", size=13, color=ink))
        max_btn.setIconSize(QSize(13, 13))
        max_btn.setToolTip("最大化 / 还原当前分屏 (Alt+`)")
        max_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        set_widget_semantic_props(max_btn, role="dock_switcher", repolish=False)
        max_btn.clicked.connect(lambda _c=False, a=area: self._maximize_dock_area(a))

        if hasattr(title_bar, "insertWidget") and hasattr(title_bar, "tabBar"):
            tab_idx = title_bar.indexOf(title_bar.tabBar())
            pos = max(0, tab_idx + 1)
            title_bar.insertWidget(pos, switch_btn)
            title_bar.insertWidget(pos + 1, max_btn)
        else:
            lay = title_bar.layout()
            if lay is not None:
                lay.addWidget(switch_btn)
                lay.addWidget(max_btn)

    def _popup_area_switcher(self, area: Any, anchor_btn: QToolButton) -> None:
        if area is None or not shiboken6.isValid(area):
            return
        if self._active_switcher_menu is not None and shiboken6.isValid(self._active_switcher_menu):
            self._active_switcher_menu.close()
            self._active_switcher_menu.deleteLater()

        menu = QMenu(anchor_btn)
        menu.setObjectName("QuadModuleSwitchMenu")
        current = area.currentDockWidget() if hasattr(area, "currentDockWidget") else None
        current_pid = current.property("panel_id") if current is not None and shiboken6.isValid(current) else None

        self._populate_switcher_menu(menu, current_pid, lambda pid: self._switch_area_to_panel(area, pid))
        menu.addSeparator()
        ink = EDITOR_IVORY["ink"]
        for title, icon_name, side in (
            ("向右拆分放入模块", "layout-columns", "Right"),
            ("向下拆分放入模块", "layout-rows", "Bottom"),
        ):
            sub = menu.addMenu(load_tabler_icon(icon_name, size=14, color=ink), title)
            self._populate_switcher_menu(sub, None, lambda pid, s=side: self._split_area_with_panel(area, pid, s))

        self._active_switcher_menu = menu
        menu.popup(anchor_btn.mapToGlobal(anchor_btn.rect().bottomLeft()))

    def _populate_switcher_menu(self, menu: QMenu, current_pid: Any, on_pick: Any) -> None:
        for group_idx, (group_name, specs) in enumerate(self._registry.catalog_groups()):
            if group_idx > 0:
                menu.addSeparator()
            hdr = menu.addAction(group_name)
            hdr.setEnabled(False)
            for spec in specs:
                icon = load_tabler_icon(spec.icon_name, size=14)
                act = menu.addAction(icon, spec.display_title(self._ui_mode))
                if current_pid is not None:
                    act.setCheckable(True)
                    act.setChecked(spec.panel_id == current_pid)
                act.triggered.connect(lambda _c=False, pid=spec.panel_id: on_pick(pid))

    def _switch_area_to_panel(self, area: Any, panel_id: str) -> None:
        if area is None or not shiboken6.isValid(area):
            return
        dock = self.ensure_panel_dock(panel_id)
        if dock.dockAreaWidget() is not area:
            self._manager.addDockWidgetTabToArea(dock, area)
        dock.toggleView(True)
        dock.setAsCurrentTab()
        dock.raise_()
        self._schedule_switcher_attach()

    def _split_area_with_panel(self, area: Any, panel_id: str, side: str) -> None:
        if area is None or not shiboken6.isValid(area):
            return
        dock = self.ensure_panel_dock(panel_id)
        area_flag = _SIDE_TO_ADS_AREA.get(side, QtAds.RightDockWidgetArea)
        self._manager.addDockWidget(area_flag, dock, area)
        dock.toggleView(True)
        dock.setAsCurrentTab()
        dock.raise_()
        self._schedule_switcher_attach()

    def _maximize_dock_area(self, area: Any) -> None:
        if area is not None and shiboken6.isValid(area) and hasattr(area, "currentDockWidget"):
            cur = area.currentDockWidget()
            if cur is not None and shiboken6.isValid(cur):
                pid = cur.property("panel_id")
                if isinstance(pid, str) and pid:
                    self.focus_panel(pid)
        self.toggle_maximize_active_pane()

    # ── Public Properties ────────────────────────────────────────────────────

    @property
    def manager(self) -> Any:
        return self._manager

    @property
    def registry(self) -> WorkspaceRegistry:
        return self._registry

    @property
    def active_layout_id(self) -> str:
        return self._active_layout_id

    @property
    def last_classic_layout_id(self) -> str:
        return self._last_classic_layout_id

    @property
    def ui_mode(self) -> UiMode:
        return self._ui_mode

    @property
    def panels(self) -> dict[str, Any]:
        """Mapping of `panel_id -> CDockWidget` for orchestrators (e.g. FLIP transition)."""
        return self._docks

    # ── Dock Panel Lifecycle & Dual-Mode Stacks ──────────────────────────────

    def ensure_panel_dock(self, panel_id: str) -> Any:
        """Lazily instantiate and cache the `CDockWidget` and inner widget for `panel_id`."""
        existing = self._docks.get(panel_id)
        if existing is not None and shiboken6.isValid(existing):
            return existing

        spec = self._registry.get_spec(panel_id)
        if spec is None:
            raise KeyError(f"Unknown panel_id {panel_id!r}")

        title = spec.display_title(self._ui_mode)
        dock = self._manager.createDockWidget(title)
        dock.setObjectName(spec.object_name)
        dock.setProperty("panel_id", spec.panel_id)

        icon = load_tabler_icon(spec.icon_name, size=15)
        if not icon.isNull():
            dock.setIcon(icon)

        dock.setFeature(QtAds.CDockWidget.DockWidgetFeature.DockWidgetClosable, spec.closable)
        dock.setFeature(QtAds.CDockWidget.DockWidgetFeature.DockWidgetDeleteOnClose, False)
        dock.setFeature(QtAds.CDockWidget.DockWidgetFeature.DeleteContentOnClose, False)

        inner_widget = self._registry.create_panel_widget(panel_id, self._ctx, dock)
        if isinstance(inner_widget, QWidget):
            if panel_id in _MINIMAL_PANEL_SWAPS:
                stack = QStackedWidget(dock)
                stack.setObjectName(f"mode_stack_{panel_id}")
                stack.setMinimumWidth(220)
                stack.addWidget(inner_widget)
                self._mode_stacks[panel_id] = stack
                self._classic_widgets[panel_id] = inner_widget
                dock.setWidget(stack)
                self._widgets[panel_id] = inner_widget
                self._sync_mode_stack_for_panel(panel_id, self._ui_mode)
            else:
                if spec.scrollable_min_width and spec.scrollable_min_width > 0:
                    inner_widget.setMinimumWidth(min(spec.scrollable_min_width, 280))
                if panel_id in ("scene3d_view", "viewer"):
                    dock.setWidget(inner_widget, QtAds.CDockWidget.eInsertMode.ForceNoScrollArea)
                else:
                    dock.setWidget(inner_widget)
                self._widgets[panel_id] = inner_widget

        dock.viewToggled.connect(lambda visible, pid=panel_id: self.panel_visibility_changed.emit(pid, bool(visible)))
        self._docks[panel_id] = dock
        return dock

    def _sync_mode_stack_for_panel(self, panel_id: str, ui_mode: UiMode) -> None:
        """Mount/activate Classic or Minimal Studio widget inside a dual-mode dock stack."""
        stack = self._mode_stacks.get(panel_id)
        if stack is None or not shiboken6.isValid(stack):
            return
        if ui_mode == UiMode.MINIMAL:
            minimal_pid = _MINIMAL_PANEL_SWAPS.get(panel_id)
            min_widget = self._minimal_widgets.get(panel_id)
            if (
                (min_widget is None or not shiboken6.isValid(min_widget))
                and minimal_pid
                and self._registry.has_plugin_widget(minimal_pid)
            ):
                created = self._registry.create_panel_widget(minimal_pid, self._ctx, stack)
                if isinstance(created, QWidget):
                    min_widget = created
                    self._minimal_widgets[panel_id] = min_widget
                    stack.addWidget(min_widget)
            if min_widget is not None and shiboken6.isValid(min_widget):
                stack.setCurrentWidget(min_widget)
                self._widgets[panel_id] = min_widget
                return
        classic = self._classic_widgets.get(panel_id)
        if classic is not None and shiboken6.isValid(classic):
            stack.setCurrentWidget(classic)
            self._widgets[panel_id] = classic

    def panel_dock(self, panel_id: str) -> Any | None:
        dock = self._docks.get(panel_id)
        return dock if dock is not None and shiboken6.isValid(dock) else None

    def panel_widget(self, panel_id: str) -> QWidget | None:
        widget = self._widgets.get(panel_id)
        return widget if widget is not None and shiboken6.isValid(widget) else None

    # ── 6-Workspace Layout Engine & Exact Proportions ────────────────────────

    def apply_workspace_layout(
        self,
        layout_id: str,
        *,
        restore_saved: bool = False,
    ) -> WorkspaceLayoutSpec:
        """Apply one of the 6 canonical workspace layouts with exact v2 proportions."""
        layout = self._registry.get_layout(layout_id)
        if layout is None:
            raise KeyError(f"Unknown workspace layout {layout_id!r}")

        if self._maximized_panel_id is not None:
            self._maximized_panel_id = None
            self._pre_maximize_state = None

        self._active_layout_id = layout.layout_id
        self._ui_mode = layout.ui_mode
        if layout.ui_mode == UiMode.CLASSIC:
            self._last_classic_layout_id = layout.layout_id

        self._apply_title_overrides(layout)
        for pid in tuple(self._mode_stacks):
            self._sync_mode_stack_for_panel(pid, self._ui_mode)

        if (
            restore_saved
            and layout.layout_id in self._saved_states
            and self.restore_layout_state(layout.layout_id, self._saved_states[layout.layout_id])
        ):
            self._schedule_switcher_attach()
            self.schedule_layout_proportions()
            self.layout_changed.emit(layout.layout_id, self._ui_mode.value)
            return layout

        required_panels = self._collect_layout_panel_ids(layout)
        for pid, dock in list(self._docks.items()):
            if pid not in required_panels and shiboken6.isValid(dock):
                dock.toggleView(False)

        area_by_panel: dict[str, Any] = {}
        for split in layout.splits:
            dock = self.ensure_panel_dock(split.panel)
            area_flag = _SIDE_TO_ADS_AREA.get(split.side, QtAds.CenterDockWidgetArea)
            anchor_area = area_by_panel.get(split.anchor) if split.anchor else None
            if anchor_area is not None and shiboken6.isValid(anchor_area):
                created_area = self._manager.addDockWidget(area_flag, dock, anchor_area)
            else:
                created_area = self._manager.addDockWidget(area_flag, dock)
            dock.toggleView(True)
            dock.setAsCurrentTab()
            tab_w = dock.tabWidget()
            if tab_w is not None and shiboken6.isValid(tab_w):
                tab_w.show()
            if created_area is not None:
                area_by_panel[split.panel] = created_area

        for tab_spec in (*layout.quad_tabs, *layout.companion_tabs):
            dock = self.ensure_panel_dock(tab_spec.panel)
            target_area = area_by_panel.get(tab_spec.tab_with)
            if target_area is not None and shiboken6.isValid(target_area):
                self._manager.addDockWidgetTabToArea(dock, target_area)
                dock.toggleView(True)
                area_by_panel[tab_spec.panel] = target_area

        # Keep primary split tabs active (e.g. `scene3d_library` focused in `quad`, not `topview`)
        for split in layout.splits:
            primary_dock = self.panel_dock(split.panel)
            if primary_dock is not None:
                primary_dock.setAsCurrentTab()

        if layout.alternate_stage_tabs and "scene3d_view" in area_by_panel:
            stage_area = area_by_panel["scene3d_view"]
            if shiboken6.isValid(stage_area):
                for alt_pid in layout.alternate_stage_tabs:
                    alt_dock = self.ensure_panel_dock(alt_pid)
                    self._manager.addDockWidgetTabToArea(alt_dock, stage_area)
                    alt_dock.toggleView(True)
                primary_dock = self.panel_dock("scene3d_view")
                if primary_dock is not None:
                    primary_dock.setAsCurrentTab()

        self._apply_title_overrides(layout)
        self._attach_all_area_switchers()
        self._apply_workspace_proportions()
        self.schedule_layout_proportions()

        self.layout_changed.emit(layout.layout_id, self._ui_mode.value)
        return layout

    def schedule_layout_proportions(self) -> None:
        """Schedule post-layout settle pass so QtAds honors exact ratios after geometry layout."""
        if not self._shutdown_done:
            self._proportion_timer.start(0)

    def _panel_placements(self, panel_id: str, orientation: Qt.Orientation) -> dict[QSplitter, int]:
        dock = self.panel_dock(panel_id)
        if dock is None or dock.isClosed() or dock.isInFloatingContainer():
            return {}
        area = dock.dockAreaWidget()
        if area is None or not shiboken6.isValid(area):
            return {}
        return _splitter_placements(area, orientation)

    def _size_pair(self, panel_id: str, orientation: Qt.Orientation, percent: int) -> None:
        min_pane = 220 if orientation == Qt.Orientation.Horizontal else 150
        for splitter, index in self._panel_placements(panel_id, orientation).items():
            sizes = list(splitter.sizes())
            if sum(sizes) <= 0:
                win_span = self._window.width() if orientation == Qt.Orientation.Horizontal else self._window.height()
                total = max(min_pane * 2, win_span)
                sizes = [total // max(1, len(sizes))] * len(sizes)
            new_sizes = _weighted_sizes(sizes, index, percent, min_pane=min_pane)
            if new_sizes is not None:
                splitter.setSizes(new_sizes)
                return

    def _size_row(self, panel_ids: tuple[str, str, str], weights: tuple[int, int, int]) -> None:
        left_p, center_p, right_p = (self._panel_placements(pid, Qt.Orientation.Horizontal) for pid in panel_ids)
        for splitter in center_p:
            if splitter in left_p and splitter in right_p:
                indices = (left_p[splitter], center_p[splitter], right_p[splitter])
                if _apply_row_weights(splitter, indices, weights, min_pane=220):
                    return
        # Nested 2-way horizontal splitters fallback (e.g. `(left | (center | right))`)
        self._size_pair(panel_ids[0], Qt.Orientation.Horizontal, weights[0])
        rem = max(1, weights[1] + weights[2])
        self._size_pair(panel_ids[1], Qt.Orientation.Horizontal, round(weights[1] * 100 / rem))

    def _apply_workspace_proportions(self) -> None:
        """Apply exact v2.0.0 proportions for all 6 layouts (`construction`..`minimal_studio`)."""
        if self._shutdown_done or not shiboken6.isValid(self._manager):
            return
        lid = self._active_layout_id
        if lid in WORKSPACE_ROW_RATIOS:
            keys, weights = WORKSPACE_ROW_RATIOS[lid]
            self._size_row(keys, weights)
            extra = WORKSPACE_EXTRA_VERTICAL_RATIOS.get(lid)
            if extra is not None:
                self._size_pair(extra[0], Qt.Orientation.Vertical, extra[1])
            return
        for panel_id, orientation, percent in WORKSPACE_PAIR_RATIOS.get(lid, ()):
            self._size_pair(panel_id, orientation, percent)

    @staticmethod
    def _collect_layout_panel_ids(layout: WorkspaceLayoutSpec) -> set[str]:
        ids = {split.panel for split in layout.splits}
        ids.update(tab.panel for tab in layout.quad_tabs)
        ids.update(tab.panel for tab in layout.companion_tabs)
        ids.update(layout.alternate_stage_tabs)
        return ids

    def _apply_title_overrides(self, layout: WorkspaceLayoutSpec) -> None:
        overrides = layout.pane_title_overrides
        for pid, dock in self._docks.items():
            if not shiboken6.isValid(dock):
                continue
            spec: PanelSpec | None = self._registry.get_spec(pid)
            if spec is None:
                continue
            title = overrides.get(pid) if layout.ui_mode == UiMode.MINIMAL else None
            dock.setWindowTitle(title or spec.title)

    # ── Panel Show / Hide / Focus / Maximize / Persistence ───────────────────

    def toggle_panel(self, panel_id: str, visible: bool | None = None) -> bool:
        """Show, hide, or toggle a panel by `panel_id`, returning its new open state."""
        dock = self.ensure_panel_dock(panel_id)
        if dock.dockAreaWidget() is None:
            spec = self._registry.get_spec(panel_id)
            zone = spec.default_dock_zone if spec is not None else "Right"
            self._manager.addDockWidget(_SIDE_TO_ADS_AREA.get(zone, QtAds.RightDockWidgetArea), dock)
        target_visible = dock.isClosed() if visible is None else bool(visible)
        dock.toggleView(target_visible)
        if target_visible:
            dock.setAsCurrentTab()
            dock.raise_()
        self._schedule_switcher_attach()
        return not dock.isClosed()

    def focus_panel(self, panel_id: str) -> bool:
        """Open (if closed), raise, and focus `panel_id`."""
        opened = self.toggle_panel(panel_id, visible=True)
        dock = self.panel_dock(panel_id)
        if dock is not None:
            dock.setAsCurrentTab()
            dock.raise_()
            inner = self.panel_widget(panel_id)
            if inner is not None:
                inner.setFocus()
            self.active_panel_changed.emit(panel_id)
        return opened

    def is_panel_visible(self, panel_id: str) -> bool:
        dock = self.panel_dock(panel_id)
        return dock is not None and not dock.isClosed()

    def visible_panel_ids(self) -> tuple[str, ...]:
        return tuple(pid for pid, dock in self._docks.items() if shiboken6.isValid(dock) and not dock.isClosed())

    def cycle_panels(self) -> str | None:
        """Cycle focus across currently open panels (`Ctrl+Tab`)."""
        open_ids = list(self.visible_panel_ids())
        if not open_ids:
            return None
        current = self.focused_panel_id()
        next_idx = (open_ids.index(current) + 1) % len(open_ids) if current in open_ids else 0
        next_id = open_ids[next_idx]
        self.focus_panel(next_id)
        return next_id

    def focused_panel_id(self) -> str | None:
        focused = self._manager.focusedDockWidget()
        if focused is not None and shiboken6.isValid(focused):
            pid = focused.property("panel_id")
            if isinstance(pid, str) and pid:
                return pid
        return None

    def close_active_panel(self) -> bool:
        """Close the currently focused closable panel (`Ctrl+W`)."""
        pid = self.focused_panel_id()
        if pid is None:
            return False
        spec = self._registry.get_spec(pid)
        if spec is not None and not spec.closable:
            return False
        dock = self.panel_dock(pid)
        if dock is None:
            return False
        dock.toggleView(False)
        return True

    def toggle_maximize_active_pane(self) -> bool:
        """Toggle maximizing the currently focused pane (`Alt+grave`)."""
        if self._maximized_panel_id is not None:
            state = self._pre_maximize_state
            self._maximized_panel_id = None
            self._pre_maximize_state = None
            if state is not None:
                self._manager.restoreState(state)
            else:
                self.apply_workspace_layout(self._active_layout_id)
            self._schedule_switcher_attach()
            return False

        target = self.focused_panel_id()
        if target is None:
            open_ids = self.visible_panel_ids()
            target = open_ids[0] if open_ids else None
        if target is None:
            return False

        self._pre_maximize_state = self._manager.saveState()
        self._maximized_panel_id = target
        for pid, dock in self._docks.items():
            if pid != target and shiboken6.isValid(dock):
                dock.toggleView(False)
        self.focus_panel(target)
        return True

    def hide_optional_panels(self) -> None:
        """Minimal clean view (`Ctrl+Shift+0`): keep primary stage/timeline, hide closable extras."""
        keep = {"scene3d_view", "timeline"}
        for pid, dock in self._docks.items():
            if pid not in keep and shiboken6.isValid(dock):
                spec = self._registry.get_spec(pid)
                if spec is None or spec.closable:
                    dock.toggleView(False)

    def save_layout_state(self, layout_id: str | None = None) -> str:
        """Serialize current ADS dock layout to a base64 ASCII string."""
        key = layout_id or self._active_layout_id
        raw = bytes(self._manager.saveState().data())
        encoded = base64.b64encode(raw).decode("ascii")
        self._saved_states[key] = encoded
        return encoded

    def restore_layout_state(self, layout_id: str, encoded_state: str) -> bool:
        """Restore a previously serialized base64 ADS dock layout."""
        if not encoded_state:
            return False
        try:
            raw = base64.b64decode(encoded_state.encode("ascii"))
        except (ValueError, UnicodeEncodeError):
            _LOG.warning("Corrupt saved ADS layout state for %s", layout_id)
            return False
        layout = self._registry.get_layout(layout_id)
        if layout is not None:
            for pid in self._collect_layout_panel_ids(layout):
                self.ensure_panel_dock(pid)
        ok = bool(self._manager.restoreState(QByteArray(raw)))
        if ok:
            self._schedule_switcher_attach()
        return ok

    def export_all_saved_states(self) -> dict[str, str]:
        self.save_layout_state(self._active_layout_id)
        return dict(self._saved_states)

    def load_saved_states(self, states: dict[str, Any]) -> None:
        for key, val in states.items():
            if isinstance(key, str) and isinstance(val, str) and val:
                self._saved_states[key] = val

    def _on_focused_dock_changed(self, _old: Any, new_dock: Any) -> None:
        if new_dock is not None and shiboken6.isValid(new_dock):
            pid = new_dock.property("panel_id")
            if isinstance(pid, str) and pid:
                self.active_panel_changed.emit(pid)

    def shutdown(self) -> None:
        """Cleanly release ADS dock manager resources without `sip.delete` hacks."""
        if self._shutdown_done:
            return
        self._shutdown_done = True
        self._proportion_timer.stop()
        self._switcher_timer.stop()
        if self._active_switcher_menu is not None and shiboken6.isValid(self._active_switcher_menu):
            self._active_switcher_menu.close()
            self._active_switcher_menu.deleteLater()
        self._active_switcher_menu = None
        # Child widgets in ADS stacks can disappear without receiving a close event.
        # Release panel listeners before the final playback telemetry is dispatched.
        for widget in {*self._widgets.values(), *self._classic_widgets.values(), *self._minimal_widgets.values()}:
            if shiboken6.isValid(widget):
                widget.close()
        self._docks.clear()
        self._widgets.clear()
        self._mode_stacks.clear()
        self._classic_widgets.clear()
        self._minimal_widgets.clear()
        if shiboken6.isValid(self._manager):
            self._manager.deleteLater()


__all__ = [
    "DEFAULT_CLASSIC_WORKSPACE",
    "MINIMAL_WORKSPACE_ID",
    "WORKSPACE_EXTRA_VERTICAL_RATIOS",
    "WORKSPACE_PAIR_RATIOS",
    "WORKSPACE_ROW_RATIOS",
    "DockWorkspaceHost",
]
