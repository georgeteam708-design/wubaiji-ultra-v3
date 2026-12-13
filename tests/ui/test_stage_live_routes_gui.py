"""Linked navigation uses the existing StageWorld and ADS docks with fake transports."""

from __future__ import annotations

from collections.abc import Iterator
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtWidgets import QApplication, QLineEdit, QSlider
from tests.ui.test_world_sheet_gui import _current_panel, _Window
from tests.ui.test_world_sheet_gui import stage as stage

from wubaiji.domain.enums import UiMode
from wubaiji.ui.panels.dispatch.panel import DispatchPanel
from wubaiji.ui.panels.patch import ChannelControllerPanel, register_panels
from wubaiji.ui.panels.timeline.panel import TimelinePanel
from wubaiji.ui.shell._godot_player import StagePlayer, _Export, studio_routes
from wubaiji.ui.shell._world_sheet import VIEW_PANELS
from wubaiji.ui.shell.dock_host import _MINIMAL_PANEL_SWAPS
from wubaiji.ui.shell.registry import MINIMAL_WORKSPACE_ID, PANEL_SPECS, WORKSPACE_LAYOUT_SPECS

pytestmark = pytest.mark.gui


@pytest.fixture
def player(stage: _Window) -> Iterator[StagePlayer]:
    # The inert shell omits workspace shortcuts. Use the real stage dispatcher
    # for these keys, with an assertion if it escapes to a legacy action.
    world = stage.world
    for layout in WORKSPACE_LAYOUT_SPECS:
        key = f"workspace.{layout}"
        world.commands[key] = partial(world._dispatch, key, stage._unexpected_action)
    linked = StagePlayer(stage)
    linked.job = _Export(stage.ctx.session)
    try:
        yield linked
    finally:
        linked._release_job()


def _focused_editor(stage: _Window, slot: str, page: str) -> QLineEdit:
    assert stage.world.active
    assert stage.world.tool == slot
    editor = _current_panel(stage.world, page)
    assert isinstance(editor, QLineEdit)
    assert editor is stage.dock_host.panel_widget(slot)
    assert editor.isVisible()
    # Test the window's own focus target even on an inactive private desktop.
    assert stage.focusWidget() is editor
    return editor


def test_linked_panel_routes_refocus_existing_docks(stage: _Window, player: StagePlayer, gui: QApplication) -> None:
    snapshot = player.job
    editors: dict[str, QLineEdit] = {}
    routes = [str(row["id"]) for row in studio_routes() if row["group"] != "工作区"]
    assert routes == [*(spec.panel_id for spec in PANEL_SPECS), "channel_controller"]
    for pid in routes:
        player._route(pid)
        gui.processEvents()
        assert player.job is snapshot
        assert stage.world.active
        assert stage.dock_host.ui_mode == UiMode.CLASSIC
        if pid in VIEW_PANELS:
            assert stage.world.sheet is None
            assert stage.dx12_viewport.parentWidget() is stage.world
            assert stage.focusWidget() is stage.dx12_viewport.surface
            continue
        editor = _focused_editor(stage, pid, pid)
        editors[pid] = editor
        editor.setText(pid)
        stage.world.view.surface.setFocus()
        player._route(pid)
        assert _focused_editor(stage, pid, pid) is editor
    assert stage.dock_host.panel_dock("viewer") is None
    assert len(editors) == len(routes) - len(VIEW_PANELS)
    for pid, editor in editors.items():
        player._route(pid)
        assert _focused_editor(stage, pid, pid) is editor
        assert editor.text() == pid
    assert sorted(stage.created) == sorted(editors)


@pytest.mark.parametrize("active", [True, False], ids=["stage", "classic"])
def test_direct_test_refocuses_registered_panel_without_touching_mixer(
    stage: _Window, player: StagePlayer, gui: QApplication, active: bool
) -> None:
    if not active:
        stage.world.leave()
    mixer = Mock()
    register_panels(stage.registry, SimpleNamespace(mixer=mixer))
    route = "channel_controller"
    player._route(route)
    gui.processEvents()
    panel = stage.dock_host.panel_widget(route)
    assert isinstance(panel, ChannelControllerPanel)
    sliders = panel.findChildren(QSlider)
    assert len(sliders) == 16
    assert all(slider.isVisible() for slider in sliders)
    assert panel.isVisible()
    if active:
        assert stage.world.tool == route
    else:
        assert stage.dock_host.is_panel_visible(route)
    player._route(route)
    gui.processEvents()
    assert stage.dock_host.panel_widget(route) is panel
    assert stage.focusWidget() is panel
    assert not mixer.mock_calls


def test_linked_workspaces_preserve_mode_and_borrowed_pages(stage: _Window, player: StagePlayer) -> None:
    classic = {
        "construction": "scene3d_objects",
        "arrangement": "timeline",
        "control": "monitor",
        "oarsmen": "oarsmen_stage",
        "quad": "topview",
    }
    assert {*classic, MINIMAL_WORKSPACE_ID} == set(WORKSPACE_LAYOUT_SPECS)
    for layout, pid in classic.items():
        player._route(layout)
        assert stage.world.engineering
        assert stage.dock_host.ui_mode == UiMode.CLASSIC
        _focused_editor(stage, pid, pid)
    for slot, page in _MINIMAL_PANEL_SWAPS.items():
        player._route(slot)
        original = _focused_editor(stage, slot, slot)
        original.setText(slot)
        player._route(MINIMAL_WORKSPACE_ID)
        assert not stage.world.engineering
        assert stage.dock_host.ui_mode == UiMode.MINIMAL
        minimal = _focused_editor(stage, slot, page)
        assert minimal is not original
        player._route(slot)
        assert _focused_editor(stage, slot, page) is minimal
        player._route("arrangement")
        assert stage.world.engineering
        assert stage.dock_host.ui_mode == UiMode.CLASSIC
        player._route(slot)
        assert _focused_editor(stage, slot, slot) is original
        assert original.text() == slot
        assert stage.created.count(page) == 1
        assert stage.dock_host.panel_dock(page) is None


def test_linked_pair_refocuses_the_real_timeline_and_dispatch(
    stage: _Window, player: StagePlayer, gui: QApplication
) -> None:
    stage.registry.register_widget_factory("dispatch", DispatchPanel)
    stage.registry.register_widget_factory("timeline", lambda ctx, parent: TimelinePanel(ctx, parent=parent))
    player._route("arrangement")
    timeline = stage.dock_host.panel_widget("timeline")
    assert isinstance(timeline, TimelinePanel)
    assert stage.world.show_pair()
    gui.processEvents()
    dispatch = stage.dock_host.panel_widget("dispatch")
    assert isinstance(dispatch, DispatchPanel)
    for pid, panel in (("dispatch", dispatch), ("timeline", timeline), ("dispatch", dispatch)):
        player._route(pid)
        gui.processEvents()
        assert stage.world.sheet_ui.paired
        assert stage.dock_host.panel_widget(pid) is panel
        assert panel.isVisible()
        assert stage.focusWidget() is panel
    player._route("topview")
    assert not stage.world.sheet_ui.paired
    assert stage.dock_host.panel_widget("dispatch") is dispatch
    assert stage.dock_host.panel_widget("timeline") is timeline


def test_linked_navigation_respects_open_stage_options(stage: _Window, player: StagePlayer, gui: QApplication) -> None:
    player._route("timeline")
    editor = _focused_editor(stage, "timeline", "timeline")
    stage.world.commands["file.settings"]()
    gui.processEvents()
    assert stage.world.options.isVisible()
    assert not stage.world.view.isEnabled()
    focus = stage.focusWidget()
    for route in ("patch", "construction"):
        count = len(stage.messages)
        player._route(route)
        assert len(stage.messages) > count
        assert stage.world.options.isVisible()
        assert stage.world.tool == "timeline"
        assert stage.focusWidget() is focus
    stage.world.options.dismissed.emit()
    player._route("timeline")
    assert _focused_editor(stage, "timeline", "timeline") is editor
