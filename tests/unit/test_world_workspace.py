"""Stage keyboard routes use the live sheet and registry without a QApplication."""

from __future__ import annotations

from functools import partial
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent, QObject
from tests.harness import ScenarioHarness

from wubaiji.domain.enums import UiMode
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.panels.minimal import MINIMAL_TIMELINE_DESCRIPTOR, SCENE_VAULT_DESCRIPTOR, UNIFIED_STUDIO_DESCRIPTOR
from wubaiji.ui.shell._main_window_actions import resolve_active_timeline_vm
from wubaiji.ui.shell._world_sheet import VIEW_PANELS, SheetController
from wubaiji.ui.shell.dock_host import _MINIMAL_PANEL_SWAPS
from wubaiji.ui.shell.registry import WorkspaceRegistry, register_simple_panel
from wubaiji.ui.shell.world import StageWorld

pytestmark = pytest.mark.unit


class _Host:
    def __init__(self) -> None:
        self._ui_mode = UiMode.CLASSIC
        self.panel_dock = Mock()
        self.panel_widget = Mock()
        self._sync_mode_stack_for_panel = Mock()

    @property
    def ui_mode(self) -> UiMode:
        return self._ui_mode


@pytest.fixture
def world() -> Any:
    registry = WorkspaceRegistry()
    for descriptor in (
        MINIMAL_TIMELINE_DESCRIPTOR,
        SCENE_VAULT_DESCRIPTOR,
        UNIFIED_STUDIO_DESCRIPTOR,
        PanelDescriptor("extension.tools", "扩展工具", "settings"),
    ):
        register_simple_panel(registry, descriptor)
    for spec in registry.list_specs():
        registry.register_widget_factory(spec.panel_id, Mock())
    host = _Host()
    owner = Mock(registry=registry, dock_host=host)
    stage: Any = QObject()
    stage.active = True
    stage.owner = owner
    stage.tool = ""
    stage._old = [(owner.panel_bar, True)]
    stage._overlay = None
    stage._tool_actions = {"help.tutorial_panel": "tutorial"}
    stage._command_deck = Mock(return_value=None)
    stage.set_engineering = Mock()
    stage.home = Mock()
    stage.rail = Mock()
    owner.world = stage
    sheet: Any = SimpleNamespace(world=stage, paired=False, _slot=SheetController._slot)
    sheet.tool_id = partial(SheetController.tool_id, sheet)
    stage.sheet_ui = sheet
    stage._workspace = partial(StageWorld._workspace, stage)
    stage.dispatch = partial(StageWorld._dispatch, stage, action=Mock(side_effect=AssertionError("legacy route")))

    def close() -> None:
        stage.tool = ""
        stage.sheet_ui.paired = False

    def show(pid: str) -> None:
        target = stage.sheet_ui.tool_id(pid)
        stage.tool = "" if stage.tool == target else target

    def switch(slot: str, mode: UiMode) -> None:
        assert slot in _MINIMAL_PANEL_SWAPS
        assert mode == host.ui_mode
        assert not stage.tool
        assert not stage.sheet_ui.paired

    stage.show_tool = Mock(side_effect=show)
    stage.close_tool = Mock(side_effect=close)
    host._sync_mode_stack_for_panel.side_effect = switch
    return stage


def test_jump_refocuses_and_only_toggle_closes(world: Any) -> None:
    world.dispatch("panel.programmer")
    world.dispatch("panel.programmer")
    world.show_tool.assert_called_once_with("programmer")
    assert world.owner.dock_host.panel_widget.return_value.setFocus.call_count == 2
    world.dispatch("panel.toggle.programmer")
    assert not world.tool
    world.dispatch("panel.toggle.extension.tools")
    assert world.tool == "extension.tools"
    world.dispatch("help.tutorial_panel")
    world.dispatch("help.tutorial_panel")
    assert world.tool == "tutorial"


@pytest.mark.parametrize("mode", [UiMode.CLASSIC, UiMode.MINIMAL])
def test_cycle_visits_each_installed_editor_once_in_registry_order(world: Any, mode: UiMode) -> None:
    registry = world.owner.registry
    registry.unregister_panel("effects")
    world.owner.dock_host._ui_mode = mode
    excluded = VIEW_PANELS | {"effects"}
    if mode == UiMode.MINIMAL:
        excluded = excluded.union(_MINIMAL_PANEL_SWAPS.values())
    expected = [s.panel_id for s in registry.list_specs() if s.panel_id not in excluded]
    assert expected[0] == "timeline"
    assert {"tutorial", "extension.tools"}.issubset(expected)
    for pid in [*expected, expected[0]]:
        assert world.dispatch("panel.cycle")
        assert world.tool == pid
    for pid in expected[1:]:
        registry.unregister_panel(pid)
    assert world.dispatch("panel.cycle")
    assert world.tool == "timeline"
    registry.unregister_panel("timeline")
    assert not world.dispatch("panel.cycle")
    assert world.tool == "timeline"


@pytest.mark.parametrize(("slot", "page"), tuple(_MINIMAL_PANEL_SWAPS.items()))
def test_workspace_switches_live_editor_slots_and_preserves_stage(world: Any, slot: str, page: str) -> None:
    host = world.owner.dock_host
    world.tool = slot
    for key in ("workspace.toggle_ui_mode", "workspace.minimal_studio"):
        world.dispatch(key)
        assert host.ui_mode == UiMode.MINIMAL
        assert world.tool == slot
        assert world.sheet_ui.tool_id(page) == slot
    world.owner.switch_ui_mode.assert_not_called()
    assert host._sync_mode_stack_for_panel.call_count == 3
    world.dispatch("workspace.toggle_ui_mode")
    assert world.active
    assert world.tool == slot
    assert host.ui_mode == UiMode.CLASSIC
    world.set_engineering.assert_not_called()
    world.dispatch("panel.toggle." + page)
    assert world.tool == page
    if slot == "timeline":
        assert resolve_active_timeline_vm(world.owner) is host.panel_widget.return_value.view_model
        host.panel_widget.assert_called_with("timeline")
    world.dispatch("workspace.toggle_ui_mode")
    assert world.tool == slot
    assert host.ui_mode == UiMode.CLASSIC


def test_rail_and_classic_workspace_commands_do_not_leave_the_world(world: Any) -> None:
    with ScenarioHarness(load_builtins=False) as harness:
        world.owner.ctx = harness.ctx
        source = harness.ctx.session.document
        world.home.isHidden.return_value = True
        world.rail.isHidden.return_value = False
        world.dispatch("view.toggle_panel_toolbar")
        world.rail.setVisible.assert_called_once_with(False)
        world.set_engineering.assert_not_called()
        world.owner.switch_ui_mode.assert_not_called()
        world.tool = "timeline"
        world.sheet_ui.paired = True
        world.dispatch("workspace.minimal_studio")
        assert not world.sheet_ui.paired
        for layout, pid in (
            ("construction", "scene3d_objects"),
            ("arrangement", "timeline"),
            ("control", "monitor"),
            ("oarsmen", "oarsmen_stage"),
            ("quad", "topview"),
        ):
            world.dispatch("workspace." + layout)
            assert world.active
            assert world.tool == pid
            assert world.owner.dock_host.ui_mode == UiMode.CLASSIC
        assert harness.ctx.session.document is source
        assert not harness.sent_dmx_frames()


def test_editor_mode_is_temporary_and_ignores_window_minimization(world: Any) -> None:
    from wubaiji.ui.shell._world_workspace import _StageControls

    world.dispatch("workspace.minimal_studio")
    guard = world.findChild(_StageControls)
    assert guard is not None
    guard.eventFilter(world, QEvent(QEvent.Type.HideToParent))
    assert world.owner.dock_host.ui_mode == UiMode.MINIMAL
    world.close_tool()
    world.active = False
    guard.eventFilter(world, QEvent(QEvent.Type.HideToParent))
    assert world.owner.dock_host.ui_mode == UiMode.CLASSIC
    assert not world.findChildren(_StageControls)
    world.owner.findChild.return_value.setChecked.assert_called_once_with(True)
