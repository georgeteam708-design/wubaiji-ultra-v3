"""Regression probes for real stage sheets at compact and expanded sizes."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import QApplication, QLineEdit, QPushButton, QTabWidget, QToolButton, QWidget
from tests.ui.test_world_hud_gui import stage as stage

from wubaiji.ui.panels.ai.assistant_panel import AIAssistantPanel
from wubaiji.ui.shell.main_window import MainWindow
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui


def _reachable(root: QWidget, widget: QWidget) -> None:
    rect = QRect(widget.mapTo(root, QPoint()), widget.size())
    context = widget.objectName(), rect, root.size()
    assert widget.isVisible(), context
    assert widget.isEnabled(), context
    assert root.rect().contains(rect), context
    assert root.childAt(rect.center()) is widget, context
    assert widget.visibleRegion().boundingRect().contains(widget.rect().adjusted(2, 2, -2, -2)), context


def test_camera_transform_rail_clears_world_navigation(stage: MainWindow, gui: QApplication) -> None:
    apply_master_stylesheet(stage)
    world = stage.world
    view = world.view
    world._edit_tools(True)
    rail = view.findChild(QWidget, "dx12_gizmo_rail")
    assert rail is not None
    tools = rail.findChildren(QToolButton)
    assert len(tools) == 7
    for width, height, engineering in ((1280, 720, False), (1600, 900, False), (1024, 768, True), (960, 540, False)):
        stage.resize(width, height)
        world.set_engineering(engineering)
        gui.processEvents()
        world.motion.finish()
        bounds = QRect(rail.mapTo(world, QPoint()), rail.size())
        assert not bounds.intersects(world.rail.geometry())
        if not engineering:
            assert view.geometry() == world.rect().adjusted(0, 52, 0, 0)
        for tool in tools:
            _reachable(world, tool)
            assert rail.rect().contains(tool.geometry())
    world._edit_tools(False)
    gui.processEvents()
    assert view.surface.geometry() == view.rect()
    world._edit_tools(True)
    world.leave()
    gui.processEvents()
    assert rail.x() == 0


def test_assistant_composer_stays_above_the_fold(stage: MainWindow, gui: QApplication) -> None:
    apply_master_stylesheet(stage)
    world = stage.world
    world.show_tool("ai_chat")
    panel = world.sheet_scroll.widget()
    assert isinstance(panel, AIAssistantPanel)
    prompt = next(box for box in panel.findChildren(QLineEdit) if "微调需求" in box.placeholderText())
    send = next(button for button in panel.findChildren(QPushButton) if button.text() == "执行")
    before = stage.ctx.session.document
    prompt.setText("计划检查西岸设备，暂不发送")
    for width, height, expanded in ((1280, 720, False), (1600, 900, True), (1024, 768, True), (1280, 720, False)):
        stage.resize(width, height)
        world.set_engineering(width == 1024)
        if expanded != world.expand.isChecked():
            world.expand.click()
        gui.processEvents()
        world.motion.finish()
        assert world.sheet_scroll.verticalScrollBar().maximum() == 0
        assert world.sheet_scroll.horizontalScrollBar().maximum() == 0
        switcher = panel.findChild(QTabWidget, "aiWorkspace")
        assert switcher is not None
        assert switcher.count() == 3
        for index in (0, 2, 1, 0):
            switcher.setCurrentIndex(index)
            gui.processEvents()
            _reachable(world, prompt)
            _reachable(world, send)
            assert prompt.text() == "计划检查西岸设备，暂不发送"
            assert switcher.currentWidget().isVisible()
    world.dismiss.click()
    assert stage.ctx.session.document is before
    assert not world.tool
    assert world.palette_bar.isVisible()
