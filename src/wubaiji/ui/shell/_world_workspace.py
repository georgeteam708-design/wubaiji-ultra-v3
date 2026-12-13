"""Route workspace and panel commands while StageWorld owns the live dock contents."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QAction

from wubaiji.domain.enums import UiMode

from ._world_sheet import _PAIR_SLOTS, VIEW_PANELS
from .dock_host import _MINIMAL_PANEL_SWAPS, MINIMAL_WORKSPACE_ID

if TYPE_CHECKING:
    from .world import StageWorld


def _focus(world: StageWorld, pid: str) -> bool:
    """Jump to an editor without invoking show_tool's same-panel toggle."""
    target = world.sheet_ui.tool_id(pid)
    paired = world.sheet_ui.paired and target in _PAIR_SLOTS
    if target != world.tool and not paired:
        world.show_tool(pid)
        if target in VIEW_PANELS:
            return not world.tool
        if world.tool != target:
            return False
    elif (deck := world._command_deck()) is not None and deck.isVisible():
        deck.dismiss(restore=False)
    panel = world.owner.dock_host.panel_widget(world.sheet_ui._slot(target))
    if panel is not None:
        panel.setFocus(Qt.FocusReason.ShortcutFocusReason)
    return True


def _cycle(world: StageWorld) -> bool:
    registry = world.owner.registry
    # Registry order includes plugins outside the traditional four menu groups.
    # In Minimal mode a page and its classic dock resolve to the same live editor.
    tools = tuple(
        spec.panel_id
        for spec in registry.list_specs()
        if spec.panel_id not in VIEW_PANELS
        and registry.has_plugin_widget(spec.panel_id)
        and world.sheet_ui.tool_id(spec.panel_id) == spec.panel_id
    )
    current = world.tool
    if world.sheet_ui.paired:
        dispatch = world.owner.dock_host.panel_widget("dispatch")
        focus = world.focusWidget()
        if dispatch is not None and focus is not None and (dispatch is focus or dispatch.isAncestorOf(focus)):
            current = "dispatch"
    start = tools.index(current) + 1 if current in tools else 0
    return any(_focus(world, pid) for pid in tools[start:] + tools[:start])


def dispatch_panel(world: StageWorld, key: str, target: str | None = None) -> bool:
    if key == "panel.close_active":
        world.escape()
    elif key == "panel.cycle":
        return _cycle(world)
    elif key.startswith("panel.toggle."):
        world.show_tool(key.removeprefix("panel.toggle."))
    else:
        return _focus(world, target or key.removeprefix("panel."))
    return True


def _editor_pages(world: StageWorld, mode: UiMode) -> None:
    # ADS cannot toggleView(False) on a never-docked panel created by the sheet.
    # Leave its saved layout and dock areas alone. The same mode flag also selects
    # the right page for lazy stacks created after this command.
    host = world.owner.dock_host
    host._ui_mode = mode
    for slot in _MINIMAL_PANEL_SWAPS:
        host._sync_mode_stack_for_panel(slot, mode)
        dock = host.panel_dock(slot)
        if dock is not None:
            dock.setWindowTitle(world.owner.registry.get_spec(slot).display_title(mode))


class _StageControls(QObject):
    """Restore the borrowed editor mode and toolbar check when StageWorld.leave hides it."""

    def __init__(self, world: StageWorld) -> None:
        super().__init__(world)
        self.world = world
        self.original = world.owner.dock_host.ui_mode
        self.toolbar = world.owner.findChild(QAction, "menu_action_view_toggle_panel_toolbar")
        world.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.Type.HideToParent and not self.world.active:
            world = self.world
            world.removeEventFilter(self)
            if world.owner.dock_host.ui_mode != self.original:
                _editor_pages(world, self.original)
            if self.toolbar is not None:
                self.toolbar.setChecked(any(w is world.owner.panel_bar and visible for w, visible in world._old))
            self.setParent(None)
            self.deleteLater()
        return False


def _controls(world: StageWorld) -> _StageControls:
    return world.findChild(_StageControls, options=Qt.FindChildOption.FindDirectChildrenOnly) or _StageControls(world)


def _switch_mode(world: StageWorld, mode: UiMode) -> None:
    if world.owner.dock_host.ui_mode != mode:
        _controls(world)
        world.close_tool()
        _editor_pages(world, mode)


def _editors(world: StageWorld, *, toggle: bool) -> None:
    host = world.owner.dock_host
    slot = world.sheet_ui._slot(world.tool)
    minimal = host.ui_mode == UiMode.MINIMAL or slot != world.tool
    mode = UiMode.CLASSIC if toggle and minimal else UiMode.MINIMAL
    installed = world.owner.registry.has_plugin_widget
    available = [
        pid
        for pid, page in _MINIMAL_PANEL_SWAPS.items()
        if installed(pid) and (mode == UiMode.CLASSIC or installed(page))
    ]
    if not available:
        world.owner.show_status_message("没有可用的对应编辑器")
        return
    if slot not in available:
        slot = available[0]
    if world.sheet_ui.paired and mode == host.ui_mode:
        world.close_tool()
    _switch_mode(world, mode)
    _focus(world, slot)


def activate_workspace(world: StageWorld, key: str) -> None:
    if key in ("workspace.hide_optional", "workspace.reset_layout"):
        world.close_tool()
        world.builder.cancel()
    elif key == "workspace.maximize_pane":
        if world.tool:
            world.expand.click()
    elif key == "view.toggle_panel_toolbar":
        action = _controls(world).toolbar
        if world.home.isHidden():
            world.rail.setVisible(world.rail.isHidden())
        if action is not None:
            action.setChecked(not world.rail.isHidden())
    elif key in ("workspace.toggle_ui_mode", f"workspace.{MINIMAL_WORKSPACE_ID}"):
        _editors(world, toggle=key == "workspace.toggle_ui_mode")
    else:
        pid = {
            "workspace.construction": "scene3d_objects",
            "workspace.arrangement": "timeline",
            "workspace.control": "monitor",
            "workspace.oarsmen": "oarsmen_stage",
            "workspace.quad": "topview",
        }.get(key)
        if pid:
            _switch_mode(world, UiMode.CLASSIC)
            world.set_engineering(True)
            _focus(world, pid)
