"""Engineering controls stay reachable when a workspace has little horizontal space."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QEvent, QPoint, QRect
from PySide6.QtGui import QAction
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QAbstractButton, QApplication, QMainWindow, QToolButton

from wubaiji.domain.enums import UiMode
from wubaiji.ui.shell.registry import WorkspaceRegistry
from wubaiji.ui.shell.toolbar import WorkspaceToolBar
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui


@pytest.fixture
def workspace(gui: QApplication) -> Iterator[tuple[QMainWindow, WorkspaceToolBar]]:
    window = QMainWindow()
    apply_master_stylesheet(window)
    toolbar = WorkspaceToolBar(WorkspaceRegistry(), window)
    window.addToolBar(toolbar)
    window.resize(1440, 200)
    window.show()
    try:
        gui.processEvents()
        yield window, toolbar
    finally:
        window.close()
        window.deleteLater()
        gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _button(bar: WorkspaceToolBar, name: str) -> QToolButton:
    button = bar.findChild(QToolButton, name)
    assert button is not None
    return button


def _menu(bar: WorkspaceToolBar, name: str) -> list[QAction]:
    button = _button(bar, name)
    assert button.isVisible()
    menu = button.menu()
    assert menu is not None
    return menu.actions()


def _resize(window: QMainWindow, width: int) -> None:
    window.resize(width, 200)
    # QMainWindow posts a second layout request when the controls wrap.
    for _ in range(5):
        QApplication.processEvents()


@pytest.mark.parametrize("dpi_percent", [100.0, 150.0])
def test_no_overflow_or_live_signals_on_resize(
    workspace: tuple[QMainWindow, WorkspaceToolBar], dpi_percent: float
) -> None:
    window, bar = workspace
    apply_master_stylesheet(window, dpi_percent=dpi_percent)
    spies = [
        QSignalSpy(signal)
        for signal in (
            bar.world_requested,
            bar.light_output_toggled,
            bar.linker_toggled,
            bar.clear_all_requested,
            bar.workspace_requested,
            bar.audio_source_changed,
        )
    ]
    for width in (1440, 1080, 960, 800, 640, 530, 480, 410, 320, 530, 960, 1440):
        _resize(window, width)
        assert bar.width() >= width
        assert bar.width() <= max(450, width)
        for name in (
            "workspace_world_btn",
            "program_light_control",
            "program_linker_control",
            "workspace_clear_all_btn",
        ):
            assert _button(bar, name).isVisible()
        rects: list[QRect] = []
        for button in bar.findChildren(QAbstractButton):
            if not button.isVisible():
                continue
            assert button.objectName() != "qt_toolbar_ext_button"
            rect = QRect(button.mapTo(bar, QPoint()), button.size())
            assert bar.rect().contains(rect), (button.text(), rect, width)
            assert rect.width() >= button.sizeHint().width(), (button.text(), rect, width)
            assert all(not rect.intersects(other) for other in rects), (button.text(), rect, width)
            rects.append(rect)
    assert all(spy.count() == 0 for spy in spies)


def test_menu_and_tabs_share_workspace_and_audio_selection(workspace: tuple[QMainWindow, WorkspaceToolBar]) -> None:
    window, bar = workspace
    audio = QSignalSpy(bar.audio_source_changed)
    layouts = QSignalSpy(bar.workspace_requested)
    bar.workspace_requested.connect(lambda key: bar.sync_active_workspace(key, UiMode.CLASSIC))
    assert _button(bar, "workspace_tab_construction").isChecked()
    _button(bar, "workspace_audio_file").click()
    _resize(window, 360)
    audio_actions = {action.data(): action for action in _menu(bar, "workspace_audio_switch")}
    assert audio_actions["file"].isChecked()
    audio_actions["mic"].trigger()
    assert _button(bar, "workspace_audio_switch").text() == "麦克风"
    assert not audio_actions["file"].isChecked()
    assert audio_actions["mic"].isChecked()

    actions = _menu(bar, "workspace_switch")
    point = next(action for action in actions if action.text() == "二维点集布置")
    assert point.isVisible()
    control = next(action for action in actions if action.data() == "control")
    control.trigger()
    assert control.isChecked()
    assert not point.isVisible()
    assert _button(bar, "workspace_switch").text() == control.text()
    _resize(window, 1440)
    assert _button(bar, "workspace_tab_control").isChecked()
    assert _button(bar, "workspace_audio_mic").isChecked()
    assert not _button(bar, "constructionPointLayout").isVisible()
    _button(bar, "workspace_tab_construction").click()
    assert _button(bar, "constructionPointLayout").isVisible()
    assert [layouts.at(i) for i in range(layouts.count())] == [["control"], ["construction"]]
    assert [audio.at(i) for i in range(audio.count())] == [["file"], ["mic"]]


def test_compact_commands_and_live_buttons_are_independent(workspace: tuple[QMainWindow, WorkspaceToolBar]) -> None:
    window, bar = workspace
    _resize(window, 360)
    world = QSignalSpy(bar.world_requested)
    clear = QSignalSpy(bar.clear_all_requested)
    light = QSignalSpy(bar.light_output_toggled)
    linker = QSignalSpy(bar.linker_toggled)
    _button(bar, "workspace_world_btn").click()
    assert world.count() == 1
    for title, signal in (
        ("切换到极简模式", bar.ui_mode_toggle_requested),
        ("切换过渡音效", bar.transition_sound_toggle_requested),
        ("二维点集布置", bar.point_layout_requested),
        ("打开关联器面板", bar.linker_open_requested),
        ("命令面板", bar.command_palette_requested),
    ):
        spy = QSignalSpy(signal)
        action = next(a for a in _menu(bar, "workspace_switch") if a.text().startswith(title))
        action.trigger()
        assert spy.count() == 1, title

    bar.sync_active_workspace("minimal_studio", UiMode.MINIMAL)
    assert _button(bar, "workspace_switch").text() == "极简模式"
    assert bar.mode_toggle_button.isChecked()
    assert light.count() == linker.count() == clear.count() == 0
    bar.light_control_button.click()
    bar.linker_control_button.click()
    assert light.count() == linker.count() == 1
    assert light.at(0) == [False]
    assert linker.at(0) == [True]
    _resize(window, 1440)
    assert bar.light_control_button.text() == "灯光关"
    assert bar.linker_control_button.text() == "关联器开"
    assert _button(bar, "constructionPointLayout").isVisible()
    assert clear.count() == 0
    _button(bar, "workspace_clear_all_btn").click()
    assert clear.count() == 1
