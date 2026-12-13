"""Exercise StageWorld and ADS ownership with inert panel factories and a QWidget viewport."""

from __future__ import annotations

from collections.abc import Iterator
from functools import partial
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QAbstractButton, QApplication, QLineEdit, QMainWindow, QStackedWidget, QWidget
from tests.harness import ScenarioHarness

from wubaiji.application.context import ApplicationContext
from wubaiji.ports.registries import PanelDescriptor
from wubaiji.ui.panels.minimal import MINIMAL_TIMELINE_DESCRIPTOR, SCENE_VAULT_DESCRIPTOR, UNIFIED_STUDIO_DESCRIPTOR
from wubaiji.ui.shell.dock_host import _MINIMAL_PANEL_SWAPS, DockWorkspaceHost
from wubaiji.ui.shell.registry import WorkspaceRegistry, register_simple_panel
from wubaiji.ui.shell.shortcuts import ShortcutManager
from wubaiji.ui.shell.world import StageWorld
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui


class _Viewport(QWidget):
    @property
    def surface(self) -> QWidget:
        return self

    def show_edit_tools(self, visible: bool) -> None:
        self.tools_visible = visible


class _WorkspaceBar(QWidget):
    world_requested = Signal()


class _WideEditor(QLineEdit):
    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(904, 32)


class _Window(QMainWindow):
    stage_drained = Signal()
    world_changing = Signal()
    world_changed = Signal(str)

    def __init__(self, ctx: ApplicationContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.registry = WorkspaceRegistry()
        self.created: list[str] = []
        self.sounds: list[str] = []
        self.messages: list[str] = []
        self.sound_player = SimpleNamespace(play_world=self.sounds.append)
        self.runtime_driver = self
        self.workspace_bar = _WorkspaceBar(self)
        self.panel_bar = QWidget(self)
        self.status_bar_widget = self.statusBar()
        self.shortcut_manager = ShortcutManager(self)
        for descriptor in (
            PanelDescriptor("channel_controller", "通道直接测试", "sliders"),
            MINIMAL_TIMELINE_DESCRIPTOR,
            SCENE_VAULT_DESCRIPTOR,
            UNIFIED_STUDIO_DESCRIPTOR,
        ):
            register_simple_panel(self.registry, descriptor)
        for spec in self.registry.list_specs():
            self.registry.register_widget_factory(spec.panel_id, partial(self._make_panel, spec.panel_id))
        self.registry.register_widget_factory("scene3d_view", lambda _ctx, parent: _Viewport(parent))
        self.dock_host = DockWorkspaceHost(self, self.registry, ctx)
        self.dx12_viewport = self.dock_host.ensure_panel_dock("scene3d_view").widget()
        actions = ("file.open", "file.settings", "transport.play_pause", "transport.stop", "edit.undo", "edit.redo")
        self.world = StageWorld(self, dict.fromkeys(actions, self._unexpected_action))
        apply_master_stylesheet(self)

    def _make_panel(self, pid: str, _ctx: ApplicationContext, parent: QWidget) -> QWidget:
        self.created.append(pid)
        editor = QLineEdit(parent)
        editor.setObjectName(f"probe_{pid}")
        return editor

    def show_status_message(self, message: str) -> None:
        self.messages.append(message)

    def _unexpected_action(self) -> None:
        pytest.fail("Panel navigation dispatched a non-panel action")


@pytest.fixture
def stage(gui: QApplication) -> Iterator[_Window]:
    with ScenarioHarness(load_builtins=False) as harness:
        window = _Window(harness.ctx)
        source = harness.ctx.session.document
        try:
            window.resize(1180, 720)
            window.show()
            window.world.enter()
            gui.processEvents()
            assert window.world.active
            assert window.world.palette_bar.isVisible()
            yield window
            assert harness.ctx.session.document is source
            assert not harness.sent_dmx_frames()
        finally:
            window.shortcut_manager.clear()
            window.world.leave()
            window.dock_host.shutdown()
            window.close()
            window.deleteLater()
            gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            gui.processEvents()


def _tab(world: StageWorld, pid: str) -> QAbstractButton:
    tab = world.frame.findChild(QAbstractButton, f"worldSheetTab_{pid}")
    assert tab is not None, pid
    assert tab.isVisible(), pid
    assert tab.isEnabled(), pid
    return tab


def _tab_ids(strip: QWidget) -> list[str]:
    prefix = "worldSheetTab_"
    return [
        button.objectName().removeprefix(prefix)
        for button in strip.findChildren(QAbstractButton)
        if button.objectName().startswith(prefix)
    ]


def _current_panel(world: StageWorld, pid: str) -> QWidget:
    mounted = world.sheet_scroll.widget()
    panel = mounted.currentWidget() if isinstance(mounted, QStackedWidget) else mounted
    assert isinstance(panel, QLineEdit)
    assert panel.objectName() == f"probe_{pid}"
    return panel


def test_all_registered_panels_reachable_once_and_viewports_return_to_stage(stage: _Window, gui: QApplication) -> None:
    world = stage.world
    registered = {spec.panel_id for spec in stage.registry.list_specs()}
    assert len(registered) == 30
    views = ("viewer", "scene3d_view")
    panels: dict[str, QWidget] = {}
    world.show_tool("timeline")
    gui.processEvents()
    group = world.sheet_ui.group
    for category in _tab_ids(world.sheet_ui.chooser):
        if group.text() != category:
            group.click()
            _tab(world, category).click()
            gui.processEvents()
        assert group.text() == category
        for pid in _tab_ids(world.sheet_tabs):
            assert pid not in panels
            _tab(world, pid).click()
            gui.processEvents()
            assert world.tool == pid
            assert _tab(world, pid).isChecked()
            panels[pid] = _current_panel(world, pid)
    assert set(panels) == registered.difference(views)
    assert len(set(panels.values())) == len(panels)
    world.close_tool()
    for pid, expected in panels.items():
        world.show_tool(pid)
        assert _current_panel(world, pid) is expected
    world.close_tool()
    slots = {page: slot for slot, page in _MINIMAL_PANEL_SWAPS.items()}
    for pid, expected in panels.items():
        dock = stage.dock_host.panel_dock(slots.get(pid, pid))
        assert dock is not None
        stack = dock.widget()
        if pid in slots:
            assert stage.dock_host.panel_dock(pid) is None
        if isinstance(stack, QStackedWidget):
            assert stack.indexOf(expected) >= 0
            assert stack.currentWidget() is panels[slots.get(pid, pid)]
        else:
            assert stack is expected
    for view in views:
        world.show_tool("programme")
        world.show_tool(view)
        assert not world.tool
        assert world.sheet_scroll.widget() is None
        assert world.palette_bar.isVisible()
        assert stage.dx12_viewport.parentWidget() is world
    assert stage.dock_host.panel_dock("viewer") is None
    assert sorted(stage.created) == sorted(panels)


@pytest.mark.parametrize(("slot", "page"), tuple(_MINIMAL_PANEL_SWAPS.items()))
def test_minimal_page_uses_classic_mode_stack_and_restores_it(
    stage: _Window, gui: QApplication, slot: str, page: str
) -> None:
    world = stage.world
    dock = stage.dock_host.ensure_panel_dock(slot)
    stack = dock.widget()
    assert isinstance(stack, QStackedWidget)
    classic = stack.currentWidget()
    world.show_tool(slot)
    assert _current_panel(world, slot) is classic
    world.show_tool(page)
    gui.processEvents()
    assert world.tool == page
    assert world.sheet_scroll.widget() is stack
    minimal = _current_panel(world, page)
    assert minimal is not classic
    assert stage.dock_host.panel_dock(page) is None
    world.show_tool(slot)
    assert _current_panel(world, slot) is classic
    world.show_tool(page)
    assert _current_panel(world, page) is minimal
    world.dismiss.click()
    assert dock.widget() is stack
    assert stack.currentWidget() is classic
    assert stage.dock_host.panel_widget(slot) is classic
    assert stage.created == [slot, page]


@pytest.mark.parametrize("page", ["timeline", "minimal_timeline"])
def test_narrow_sheet_uses_current_editor_minimum_then_restores_ads_width(
    stage: _Window, gui: QApplication, page: str
) -> None:
    stage.registry.register_widget_factory(page, lambda _ctx, parent: _WideEditor(parent))
    stage.resize(632, 510)
    world = stage.world
    dock = stage.dock_host.ensure_panel_dock("timeline")
    stack = dock.widget()
    assert isinstance(stack, QStackedWidget)
    original = stack.currentWidget()
    width = stack.minimumWidth()
    assert width == 220
    world.show_tool(page)
    gui.processEvents()
    editor = stack.currentWidget()
    assert isinstance(editor, _WideEditor)
    assert world.sheet_scroll.widget() is stack
    assert stack.minimumWidth() == editor.minimumSizeHint().width()
    assert stack.width() >= editor.minimumSizeHint().width()
    assert world.sheet_scroll.horizontalScrollBar().maximum() > 0
    assert world.rect().contains(world.frame.geometry())
    world.close_tool()
    gui.processEvents()
    assert dock.widget() is stack
    assert stack.currentWidget() is original
    assert stack.minimumWidth() == width


def test_group_navigation_preserves_live_mode_stack_and_unsaved_editor(stage: _Window, gui: QApplication) -> None:
    world = stage.world
    docks = stage.dock_host
    timeline = docks.ensure_panel_dock("timeline")
    stack = timeline.widget()
    editor = docks.panel_widget("timeline")
    assert isinstance(stack, QStackedWidget)
    assert isinstance(editor, QLineEdit)
    assert stack.currentWidget() is editor
    editor.setText("现场未提交的第 11 段")
    world.show_tool("timeline")
    gui.processEvents()
    assert world.sheet_scroll.widget() is stack
    assert timeline.widget() is None
    assert stage.created == ["timeline"]
    active = _tab(world, "timeline")
    assert active.isChecked()
    previous = world.sheet
    active.click()
    assert world.sheet is previous
    assert world.tool == "timeline"
    assert stage.created == ["timeline"]

    _tab(world, "programme").click()
    gui.processEvents()
    assert world.tool == "programme"
    assert _tab(world, "programme").isChecked()
    assert not _tab(world, "timeline").isChecked()
    assert timeline.widget() is stack
    programme = docks.panel_widget("programme")
    assert isinstance(programme, QLineEdit)
    assert world.sheet_scroll.widget() is programme
    programme.setText("未保存的节目名称")
    _tab(world, "timeline").click()
    gui.processEvents()
    assert docks.ensure_panel_dock("programme").widget() is programme
    assert programme.text() == "未保存的节目名称"
    assert world.sheet_scroll.widget() is stack
    assert stack.currentWidget() is editor
    assert editor.text() == "现场未提交的第 11 段"
    assert stage.created == ["timeline", "programme"]
    world.show_tool("timeline")
    assert world.sheet is None
    assert not world.tool
    assert timeline.widget() is stack
    assert world.sheet_scroll.widget() is None
    assert world.palette_bar.isVisible()


def test_uninstalled_sibling_is_omitted_and_empty_dock_cannot_displace_live_tool(
    stage: _Window, gui: QApplication
) -> None:
    world = stage.world
    stage.registry.unregister_panel("clip_studio")
    assert stage.registry.get_spec("clip_studio") is not None
    assert not stage.registry.has_plugin_widget("clip_studio")
    stage.registry.register_widget_factory("programme", lambda _ctx, _parent: None)
    world.show_tool("timeline")
    gui.processEvents()
    assert "clip_studio" not in _tab_ids(world.sheet_tabs)
    mounted = world.sheet_scroll.widget()
    _tab(world, "programme").click()
    gui.processEvents()
    assert stage.messages
    assert world.tool == "timeline"
    assert world.sheet_scroll.widget() is mounted
    assert _tab(world, "timeline").isChecked()
    assert not _tab(world, "programme").isChecked()
    assert stage.created == ["timeline"]


def test_dismiss_escape_and_exit_restore_the_same_docks(stage: _Window, gui: QApplication) -> None:
    world = stage.world
    world.palette_bar.show_page("terrain")
    world.show_tool("effects")
    gui.processEvents()
    effects = world.sheet_scroll.widget()
    assert effects is not None
    assert not world.palette_bar.isVisible()
    world.dismiss.click()
    assert world.sheet_scroll.widget() is None
    assert stage.dock_host.ensure_panel_dock("effects").widget() is effects
    assert not world.frame.isVisible()
    assert world.palette_bar.isVisible()
    assert world.palette_bar.page == "terrain"
    world.show_tool("effects")
    assert world.sheet_scroll.widget() is effects
    world.escape()
    assert world.sheet is None
    assert world.palette_bar.isVisible()
    world.show_tool("effects")
    assert world.sheet_scroll.widget() is effects
    world.leave()
    gui.processEvents()
    assert stage.created == ["effects"]
    assert world.sheet is None
    assert not world.active
    assert stage.dock_host.ensure_panel_dock("effects").widget() is effects
    assert stage.dock_host.ensure_panel_dock("scene3d_view").widget() is stage.dx12_viewport


def test_unavailable_tool_and_empty_minimal_page_keep_active_editor(stage: _Window) -> None:
    world = stage.world
    stage.registry.unregister_panel("effects")
    stage.registry.register_widget_factory("minimal_timeline", lambda _ctx, _parent: None)
    world.show_tool("timeline")
    original = _current_panel(world, "timeline")
    for unavailable in ("effects", "minimal_timeline"):
        world.show_tool(unavailable)
        assert world.tool == "timeline"
        assert _current_panel(world, "timeline") is original
    assert len(stage.messages) == 2
    assert stage.dock_host.panel_dock("effects") is None


def test_category_picker_returns_to_last_tool_without_loading_siblings(stage: _Window, gui: QApplication) -> None:
    world = stage.world
    world.show_tool("programme")
    programme = world.sheet_scroll.widget()
    world.show_tool("matrix")
    matrix = world.sheet_scroll.widget()
    gui.processEvents()
    group = world.frame.findChild(QAbstractButton, "worldSheetGroup")
    assert group is not None
    group.click()
    assert group.isChecked()
    assert world.sheet_scroll.widget() is matrix
    group.click()
    assert _tab(world, "matrix").isChecked()
    group.click()
    _tab(world, "编排").click()
    gui.processEvents()
    assert world.tool == "programme"
    assert world.sheet_scroll.widget() is programme
    assert _tab(world, "programme").isChecked()
    group.click()
    _tab(world, "效果").click()
    gui.processEvents()
    assert world.tool == "matrix"
    assert world.sheet_scroll.widget() is matrix
    assert stage.created == ["programme", "matrix"]


def test_browsing_narrow_tabs_never_mounts_a_panel_until_selected(stage: _Window, gui: QApplication) -> None:
    world = stage.world
    stage.resize(632, 510)
    world.show_tool("patch")
    gui.processEvents()
    active = _tab(world, "patch")
    assert active.isChecked()
    next_page = world.frame.findChild(QAbstractButton, "worldSheetNext")
    assert next_page is not None
    assert next_page.isVisible()
    assert next_page.isEnabled()
    for _ in range(6):
        if not next_page.isEnabled():
            break
        next_page.click()
    assert not next_page.isEnabled()
    assert world.tool == "patch"
    assert stage.created == ["patch"]
    _tab(world, "joystick").click()
    gui.processEvents()
    assert world.tool == "joystick"
    assert _tab(world, "joystick").isChecked()
    assert stage.created == ["patch", "joystick"]
    for width in (1270, 580):
        stage.resize(width, 680)
        gui.processEvents()
        assert _tab(world, "joystick").isChecked()


def test_keyboard_navigation_reveals_last_tab_before_activation(stage: _Window, gui: QApplication) -> None:
    world = stage.world
    stage.resize(632, 510)
    world.show_tool("patch")
    gui.processEvents()
    first = _tab(world, "patch")
    first.setFocus()
    gui.sendEvent(first, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_End, Qt.KeyboardModifier.NoModifier))
    last = _tab(world, "joystick")
    assert stage.focusWidget() is last
    assert stage.created == ["patch"]
    assert world.tool == "patch"
    gui.sendEvent(last, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier))
    gui.processEvents()
    assert world.tool == "joystick"
    assert _tab(world, "joystick").isChecked()
    assert stage.created == ["patch", "joystick"]


def test_home_and_space_on_tabs_override_only_the_focused_window_shortcuts(stage: _Window, gui: QApplication) -> None:
    world = stage.world
    transport: list[str] = []
    stage.shortcut_manager.bind_all(
        {
            "transport.rewind": partial(transport.append, "rewind"),
            "transport.play_pause": partial(transport.append, "play"),
        }
    )
    stage.resize(632, 510)
    stage.activateWindow()
    stage.dx12_viewport.setFocus()
    gui.processEvents()
    # Positive control: the window shortcuts really are active outside the strip.
    QTest.keyClick(stage.dx12_viewport, Qt.Key.Key_Home)
    QTest.keyClick(stage.dx12_viewport, Qt.Key.Key_Space)
    assert transport == ["rewind", "play"]
    transport.clear()
    world.show_tool("joystick")
    gui.processEvents()
    last = _tab(world, "joystick")
    last.setFocus()
    QTest.keyClick(last, Qt.Key.Key_Home)
    first = _tab(world, "patch")
    assert stage.focusWidget() is first
    assert world.tool == "joystick"
    QTest.keyClick(first, Qt.Key.Key_Space)
    gui.processEvents()
    assert world.tool == "patch"
    assert _tab(world, "patch").isChecked()
    assert not transport


@pytest.mark.parametrize(
    ("width", "height", "engineering", "left"),
    [(632, 510, False, 116), (1380, 860, False, 116), (812, 590, True, 116), (1380, 860, True, 322)],
)
def test_half_height_sheet_and_expansion_respect_reserved_space(
    stage: _Window, gui: QApplication, width: int, height: int, engineering: bool, left: int
) -> None:
    world = stage.world
    stage.resize(width, height)
    world.show_tool("patch")
    borrowed = world.sheet
    if engineering:
        world.top_keys["exit"].click()
    gui.processEvents()
    rect = world.frame.geometry()
    assert world.sheet is borrowed
    assert world.view is stage.dx12_viewport
    assert world.engineering is engineering
    assert world.production.isVisible() == (left == 322)
    if engineering:
        assert not world.view.geometry().intersects(rect)
        assert world.view.x() == left
        assert world.view.width() == rect.width()
    if left == 322:
        assert world.production.geometry().right() < rect.left()
    assert rect.left() == left
    assert world.width() - rect.right() - 1 == 14
    assert world.height() - rect.bottom() - 1 == 14
    assert rect.top() >= 68
    assert 0 < rect.height() <= world.height() // 2
    assert not rect.intersects(world.bar.geometry())
    assert world.sheet_scroll.viewport().height() > 0
    assert world.frame.rect().contains(world.sheet_scroll.geometry())
    for button in (world.expand, world.dismiss, _tab(world, "patch")):
        assert button.isVisible()
        assert world.childAt(button.mapTo(world, button.rect().center())) is button

    world.expand.click()
    gui.processEvents()
    expanded = world.frame.geometry()
    assert expanded.top() == 68
    assert expanded.bottomLeft() == rect.bottomLeft()
    assert expanded.bottomRight() == rect.bottomRight()
    assert expanded.height() > rect.height()
    world.show_tool("timeline")
    gui.processEvents()
    assert world.expand.isChecked()
    assert world.frame.geometry() == expanded
    world.expand.click()
    gui.processEvents()
    assert 0 < world.frame.height() <= world.height() // 2
    world.expand.click()
    world.dismiss.click()
    assert not world.expand.isChecked()
    assert world.palette_bar.isVisible()


def test_borrowed_panel_restores_its_scroll_positions(stage: _Window, gui: QApplication) -> None:
    world = stage.world
    panel = stage.dock_host.ensure_panel_dock("timeline").widget()
    panel.setMinimumSize(1800, 1300)
    world.show_tool("timeline")
    gui.processEvents()
    horizontal = world.sheet_scroll.horizontalScrollBar()
    vertical = world.sheet_scroll.verticalScrollBar()
    horizontal.setValue(280)
    vertical.setValue(310)
    assert (horizontal.value(), vertical.value()) == (280, 310)
    world.show_tool("programme")
    gui.processEvents()
    assert (horizontal.value(), vertical.value()) == (0, 0)
    world.show_tool("timeline")
    gui.processEvents()
    assert world.sheet_scroll.widget() is panel
    assert (horizontal.value(), vertical.value()) == (280, 310)
