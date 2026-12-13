"""Exercise the paired stage drawer with the existing inert ADS panel factories."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtWidgets import QAbstractButton, QApplication, QLineEdit, QScrollArea, QSplitter, QStackedWidget
from tests.ui.test_world_sheet_gui import _current_panel, _Window
from tests.ui.test_world_sheet_gui import stage as stage

from wubaiji.domain.enums import UiMode
from wubaiji.ui.shell.dock_host import _MINIMAL_PANEL_SWAPS, MINIMAL_WORKSPACE_ID

pytestmark = pytest.mark.gui

_SLOTS = ("timeline", "dispatch")
type _Stacks = dict[str, QStackedWidget]


@pytest.fixture
def stacks(stage: _Window) -> _Stacks:
    result: _Stacks = {}
    for pid in _SLOTS:
        stack = stage.dock_host.ensure_panel_dock(pid).widget()
        assert isinstance(stack, QStackedWidget)
        editor = stack.currentWidget()
        assert isinstance(editor, QLineEdit)
        assert editor is stage.dock_host.panel_widget(pid)
        editor.setText(f"{pid} 未提交的编辑")
        result[pid] = stack
    return result


def _assert_original(stage: _Window, stacks: _Stacks) -> None:
    for pid, stack in stacks.items():
        editor = stack.currentWidget()
        assert isinstance(editor, QLineEdit)
        assert editor is stage.dock_host.panel_widget(pid)
        assert editor.objectName() == f"probe_{pid}"
        assert editor.text() == f"{pid} 未提交的编辑"
        assert stage.created.count(pid) == 1


def _assert_paired(stage: _Window, stacks: _Stacks) -> QSplitter:
    world = stage.world
    assert world.sheet_ui.paired
    assert world.tool == "timeline"
    assert world.sheet is not None
    assert world.sheet.widget is stacks["timeline"]
    assert world.frame.isVisible()
    assert not world.palette_bar.isVisible()
    split = world.frame.findChild(QSplitter, "worldSheetSplit")
    dispatch = world.frame.findChild(QScrollArea, "worldDispatchContent")
    assert split is not None
    assert split.isVisible()
    assert not split.childrenCollapsible()
    assert dispatch is not None
    regions: list[QRect] = []
    for pid, area in (("timeline", world.sheet_scroll), ("dispatch", dispatch)):
        dock = stage.dock_host.panel_dock(pid)
        assert dock is not None
        assert dock.widget() is None
        assert split.isAncestorOf(area)
        assert area.widget() is stacks[pid]
        assert stacks[pid].isVisible()
        editor = stacks[pid].currentWidget()
        assert editor is not None
        assert editor.isVisible()
        viewport = area.viewport()
        region = QRect(viewport.mapTo(split, QPoint()), viewport.size())
        assert not region.isEmpty()
        assert split.rect().contains(region)
        regions.append(region)
    assert not regions[0].intersects(regions[1])
    _assert_original(stage, stacks)
    return split


def _assert_restored(stage: _Window, stacks: _Stacks) -> None:
    world = stage.world
    assert not world.sheet_ui.paired
    assert not world.tool
    assert world.sheet is None
    assert world.sheet_scroll.widget() is None
    dispatch = world.frame.findChild(QScrollArea, "worldDispatchContent")
    assert dispatch is not None
    assert dispatch.widget() is None
    assert not world.frame.isVisible()
    assert not world.expand.isChecked()
    for pid, stack in stacks.items():
        dock = stage.dock_host.panel_dock(pid)
        assert dock is not None
        assert dock.widget() is stack
    _assert_original(stage, stacks)


@pytest.mark.parametrize("engineering", [False, True])
def test_pair_reuses_both_live_stacks_across_layouts_and_expansion(
    stage: _Window, stacks: _Stacks, gui: QApplication, engineering: bool
) -> None:
    world = stage.world
    stage.resize(1380, 860)
    world.set_engineering(engineering)
    assert world.show_pair()
    gui.processEvents()
    split = _assert_paired(stage, stacks)
    assert split.orientation() == Qt.Orientation.Horizontal
    assert not world.expand.isChecked()
    assert world.frame.height() <= world.height() // 2
    borrowed = world.sheet
    assert world.show_pair()
    assert world.sheet is borrowed
    assert _assert_paired(stage, stacks) is split
    world.top_keys["exit"].click()
    gui.processEvents()
    assert world.engineering is not engineering
    assert _assert_paired(stage, stacks) is split
    if world.engineering:
        assert not world.frame.geometry().intersects(world.view.geometry())
    compact = world.frame.geometry()
    world.expand.click()
    gui.processEvents()
    assert world.expand.isChecked()
    assert world.frame.height() > compact.height()
    assert _assert_paired(stage, stacks) is split
    world.expand.click()
    gui.processEvents()
    assert world.frame.geometry() == compact
    split.moveSplitter(360, 1)
    preferred = split.sizes()
    assert preferred[0] == 360
    stage.resize(632, 510)
    gui.processEvents()
    assert world.rect().contains(world.frame.geometry())
    assert _assert_paired(stage, stacks) is split
    assert split.orientation() == Qt.Orientation.Vertical
    stage.resize(1380, 860)
    gui.processEvents()
    assert split.orientation() == Qt.Orientation.Horizontal
    assert split.sizes() == preferred
    assert sorted(stage.created) == sorted(_SLOTS)


def test_pair_first_open_on_narrow_stage_uses_expanded_drawer(
    stage: _Window, stacks: _Stacks, gui: QApplication
) -> None:
    stage.resize(632, 510)
    world = stage.world
    assert world.show_pair()
    gui.processEvents()
    assert world.expand.isChecked()
    assert world.frame.height() > world.height() // 2
    assert world.rect().contains(world.frame.geometry())
    assert _assert_paired(stage, stacks).orientation() == Qt.Orientation.Vertical
    world.dismiss.click()
    _assert_restored(stage, stacks)


def test_minimal_layout_temporarily_shows_classic_pair_then_restores_both_pages(
    stage: _Window, stacks: _Stacks, gui: QApplication
) -> None:
    world = stage.world
    host = stage.dock_host
    world.leave()
    classic = {slot: stack.currentWidget() for slot, stack in stacks.items()}
    host.apply_workspace_layout(MINIMAL_WORKSPACE_ID)
    gui.processEvents()
    assert host.ui_mode == UiMode.MINIMAL
    minimal: dict[str, QLineEdit] = {}
    for slot, stack in stacks.items():
        page = stack.currentWidget()
        assert isinstance(page, QLineEdit)
        assert page is host.panel_widget(slot)
        assert page.objectName() == f"probe_{_MINIMAL_PANEL_SWAPS[slot]}"
        assert page is not classic[slot]
        page.setText(f"{slot} 极简页草稿")
        minimal[slot] = page
    created = stage.created.copy()
    world.enter()
    assert world.show_pair()
    gui.processEvents()
    _assert_paired(stage, stacks)
    assert host.ui_mode == UiMode.MINIMAL
    for slot, stack in stacks.items():
        assert stack.currentWidget() is classic[slot]
        assert not minimal[slot].isVisible()
    world.dismiss.click()
    gui.processEvents()
    assert not world.sheet_ui.paired
    assert host.ui_mode == UiMode.MINIMAL
    assert stage.created == created
    for slot, stack in stacks.items():
        assert host.ensure_panel_dock(slot).widget() is stack
        assert host.panel_widget(slot) is minimal[slot]
        assert stack.currentWidget() is minimal[slot]
        assert minimal[slot].text() == f"{slot} 极简页草稿"


@pytest.mark.parametrize("entry", _SLOTS)
def test_pair_button_returns_to_the_invoking_editor(stage: _Window, gui: QApplication, entry: str) -> None:
    world = stage.world
    world.show_tool(entry)
    gui.processEvents()
    editor = _current_panel(world, entry)
    assert stage.created == [entry]
    button = world.frame.findChild(QAbstractButton, "worldSheetPair")
    assert button is not None
    assert button.isVisible()
    assert button.isEnabled()
    assert not button.isChecked()
    button.click()
    gui.processEvents()
    assert world.sheet_ui.paired
    assert editor.isVisible()
    assert button.isVisible()
    assert button.isEnabled()
    assert button.isChecked()
    button.click()
    gui.processEvents()
    assert not world.sheet_ui.paired
    assert not button.isChecked()
    assert world.tool == entry
    assert _current_panel(world, entry) is editor
    assert sorted(stage.created) == sorted(_SLOTS)


@pytest.mark.parametrize("close", ["dismiss", "escape", "leave"])
def test_closing_pair_returns_both_stacks_to_ads(
    stage: _Window, stacks: _Stacks, gui: QApplication, close: str
) -> None:
    world = stage.world
    world.palette_bar.show_page("terrain")
    original = {pid: (stack.minimumSize(), stack.autoFillBackground()) for pid, stack in stacks.items()}
    assert world.show_pair()
    world.expand.click()
    gui.processEvents()
    _assert_paired(stage, stacks)
    if close == "leave":
        world.leave()
        assert not world.active
        assert not world.show_pair()
        assert stage.dock_host.ensure_panel_dock("scene3d_view").widget() is stage.dx12_viewport
    elif close == "escape":
        world.escape()
    else:
        world.dismiss.click()
    gui.processEvents()
    _assert_restored(stage, stacks)
    for pid, stack in stacks.items():
        assert (stack.minimumSize(), stack.autoFillBackground()) == original[pid]
    if close != "leave":
        assert world.palette_bar.isVisible()
        assert world.palette_bar.page == "terrain"


@pytest.mark.parametrize("pid", [*_SLOTS, "programme", "minimal_timeline", "scene_vault"])
def test_single_tool_releases_the_pair_and_can_reopen_it(
    stage: _Window, stacks: _Stacks, gui: QApplication, pid: str
) -> None:
    world = stage.world
    assert world.show_pair()
    world.show_tool(pid)
    gui.processEvents()
    assert not world.sheet_ui.paired
    assert world.tool == pid
    editor = _current_panel(world, pid)
    assert editor.isVisible()
    for slot, stack in stacks.items():
        if stack is not world.sheet_scroll.widget():
            assert stage.dock_host.ensure_panel_dock(slot).widget() is stack
    assert world.show_pair()
    gui.processEvents()
    _assert_paired(stage, stacks)
    world.close_tool()
    _assert_restored(stage, stacks)


@pytest.mark.parametrize(("entry", "missing"), [("timeline", "dispatch"), ("dispatch", "timeline")])
@pytest.mark.parametrize("uninstalled", [True, False])
def test_unavailable_partner_never_displaces_the_current_editor(
    stage: _Window, gui: QApplication, entry: str, missing: str, uninstalled: bool
) -> None:
    world = stage.world
    if uninstalled:
        stage.registry.unregister_panel(missing)
    else:
        stage.registry.register_widget_factory(missing, lambda _ctx, _parent: None)
    world.show_tool(entry)
    gui.processEvents()
    original = world.sheet
    editor = _current_panel(world, entry)
    if uninstalled:
        button = world.frame.findChild(QAbstractButton, "worldSheetPair")
        assert button is None or not button.isVisible() or not button.isEnabled()
    before = len(stage.messages)
    assert not world.show_pair()
    gui.processEvents()
    assert len(stage.messages) > before
    assert not world.sheet_ui.paired
    assert world.tool == entry
    assert world.sheet is original
    assert _current_panel(world, entry) is editor
    assert editor.isVisible()
    assert stage.created == [entry]
