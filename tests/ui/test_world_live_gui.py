"""In-game live controls mirror the engineering toolbar without opening any devices."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QToolButton
from tests.ui.test_world_hud_gui import _click, _closed, _focused, _open_menu, _press
from tests.ui.test_world_hud_gui import stage as stage

from wubaiji.application.project_session import TOPIC_PROJECT_CHANGED
from wubaiji.ui.shell._world_commands import CommandButton, CommandDeck
from wubaiji.ui.shell.main_window import MainWindow
from wubaiji.ui.shell.toolbar import WorkspaceToolBar

pytestmark = pytest.mark.gui


@pytest.fixture(autouse=True)
def isolate_live_handlers(monkeypatch: pytest.MonkeyPatch) -> None:
    # Replace the slots before the shared stage fixture constructs MainWindow and connects signals.
    def ignore_change(_window: MainWindow, _value: str | bool) -> None:
        return

    # The linker's in-memory document handler stays connected so undo is exercised, too.
    for slot in ("_on_audio_source_changed", "_on_light_output_toggled"):
        monkeypatch.setattr(MainWindow, slot, ignore_change)


def _live_rows(deck: CommandDeck, labels: dict[str, str]) -> dict[str, CommandButton]:
    rows = [b for b in deck.buttons if b.action.objectName().startswith("worldLive_")]
    assert rows == deck.buttons[-len(labels) :]
    assert len(deck.buttons) > len(labels)
    assert rows[0].divider
    assert [b.action.objectName() for b in rows] == ["worldLive_" + key for key in labels]
    for row, label in zip(rows, labels.values(), strict=True):
        assert row.text() == row.accessibleName() == label
        assert row.isVisible()
        assert row.isCheckable()
        assert row.action.isCheckable()
    return dict(zip(labels, rows, strict=True))


def _audio(bar: WorkspaceToolBar, key: str) -> QToolButton:
    button = bar.findChild(QToolButton, "workspace_audio_" + key)
    assert button is not None
    return button


def _assert_source(bar: WorkspaceToolBar, rows: dict[str, CommandButton], selected: str) -> None:
    assert [key for key, row in rows.items() if row.isChecked()] == [selected]
    assert [key for key, row in rows.items() if row.action.isChecked()] == [selected]
    assert [key for key in rows if _audio(bar, key).isChecked()] == [selected]
    assert _audio(bar, "switch").text() == _audio(bar, selected).text()


def _click_row(deck: CommandDeck, row: CommandButton) -> None:
    center = row.rect().center()
    assert deck.childAt(row.mapTo(deck, center)) is row
    _click(row, center)
    assert deck.isVisible()


def test_music_uses_one_source_and_reselecting_it_does_not_restart_capture(stage: MainWindow) -> None:
    world, bar = stage.world, stage.workspace_bar
    assert not bar.isVisible()
    audio = QSignalSpy(bar.audio_source_changed)
    deck = _open_menu(world, world.tabs["音乐"], "audio_mod_draw")
    rows = _live_rows(deck, {"sim": "模拟音源", "file": "文件音源", "mic": "麦克风音源"})
    assert _focused(deck) is deck.buttons[0]
    _assert_source(bar, rows, "sim")
    assert audio.count() == 0

    _press(deck, Qt.Key.Key_End)
    _press(deck, Qt.Key.Key_Up)
    assert _focused(deck) is rows["file"]
    _press(deck, Qt.Key.Key_Return)
    _assert_source(bar, rows, "file")
    assert audio.count() == 1
    assert audio.at(0) == ["file"]
    _click_row(deck, rows["mic"])
    _assert_source(bar, rows, "mic")
    _click_row(deck, rows["mic"])
    _assert_source(bar, rows, "mic")
    assert audio.count() == 2
    assert audio.at(1) == ["mic"]

    _audio(bar, "sim").click()
    _assert_source(bar, rows, "sim")
    _press(deck, Qt.Key.Key_Escape)
    _closed(world)
    assert [audio.at(i) for i in range(audio.count())] == [["file"], ["mic"], ["sim"]]


def test_light_and_linker_track_toolbar_changes_while_control_menu_stays_open(stage: MainWindow) -> None:
    world, bar = stage.world, stage.workspace_bar
    light, linker = QSignalSpy(bar.light_output_toggled), QSignalSpy(bar.linker_toggled)
    clear = QSignalSpy(bar.clear_all_requested)
    document = stage.ctx.session.document
    assert document.substores.processor_state.enabled
    deck = _open_menu(world, world.tabs["控制"], "patch")
    rows = _live_rows(deck, {"light": "灯光输出", "linker": "通道关联器"})
    assert _focused(deck) is deck.buttons[0]
    assert stage.ctx.session.document is document

    def check(light_on: bool, linker_on: bool) -> None:
        assert deck.isVisible()
        assert stage.ctx.session.document.substores.processor_state.enabled == linker_on
        for key, button, expected in (
            ("light", bar.light_control_button, light_on),
            ("linker", bar.linker_control_button, linker_on),
        ):
            assert rows[key].isChecked() == rows[key].action.isChecked() == button.isChecked() == expected

    check(True, True)
    assert light.count() == linker.count() == 0
    _press(deck, Qt.Key.Key_End)
    assert _focused(deck) is rows["linker"]
    _press(deck, Qt.Key.Key_Space)
    check(True, False)
    _click_row(deck, rows["light"])
    check(False, False)
    bar.linker_control_button.click()
    check(False, True)
    bar.light_control_button.click()
    check(True, True)
    _press(deck, Qt.Key.Key_Escape)
    _closed(world)
    stage.ctx.commands.undo()
    restored = stage.ctx.session.document
    assert not restored.substores.processor_state.enabled
    deck = _open_menu(world, world.tabs["控制"], "patch")
    rows = _live_rows(deck, {"light": "灯光输出", "linker": "通道关联器"})
    check(True, False)
    assert stage.ctx.session.document is restored
    _press(deck, Qt.Key.Key_Escape)
    assert [light.at(i) for i in range(light.count())] == [[False], [True]]
    assert [linker.at(i) for i in range(linker.count())] == [[False], [True]]
    assert clear.count() == 0


def test_live_linker_follows_undo_and_releases_its_subscription(stage: MainWindow, gui: QApplication) -> None:
    world, bar = stage.world, stage.workspace_bar
    world.resize(360, 480)
    gui.processEvents()
    initial = stage.event_bridge.subscriber_count(TOPIC_PROJECT_CHANGED)
    linker = QSignalSpy(bar.linker_toggled)
    deck = _open_menu(world, world.tabs["控制"], "patch")
    assert stage.event_bridge.subscriber_count(TOPIC_PROJECT_CHANGED) == initial + 1
    _press(deck, Qt.Key.Key_End)
    row = _focused(deck)
    assert row.isChecked()
    assert deck.childAt(row.mapTo(deck, row.rect().center())) is row
    _press(deck, Qt.Key.Key_Return)
    assert not row.isChecked()
    for change, expected in ((stage.ctx.commands.undo, True), (stage.ctx.commands.redo, False)):
        change()
        gui.processEvents()
        assert row.isChecked() == bar.linker_control_button.isChecked() == expected
        assert ("已开启" if expected else "已关闭") in row.accessibleDescription()
        assert linker.count() == 1
    _press(deck, Qt.Key.Key_Escape)
    gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert stage.event_bridge.subscriber_count(TOPIC_PROJECT_CHANGED) == initial


def test_disabled_toolbar_choices_are_skipped_and_reopening_is_silent(stage: MainWindow) -> None:
    world, bar = stage.world, stage.workspace_bar
    audio, linker = QSignalSpy(bar.audio_source_changed), QSignalSpy(bar.linker_toggled)
    for category, menu, key, button, previous in (
        ("音乐", "audio_mod_draw", "mic", _audio(bar, "mic"), "file"),
        ("控制", "patch", "linker", bar.linker_control_button, "light"),
    ):
        for enabled in (False, True):
            button.setEnabled(enabled)
            deck = _open_menu(world, world.tabs[category], menu)
            row = next(b for b in deck.buttons if b.action.objectName() == "worldLive_" + key)
            assert row.isEnabled() == row.action.isEnabled() == enabled
            button.setEnabled(not enabled)
            assert row.isEnabled() == row.action.isEnabled() == (not enabled)
            button.setEnabled(enabled)
            _press(deck, Qt.Key.Key_End)
            focused = _focused(deck)
            assert isinstance(focused, CommandButton)
            assert focused.action.objectName() == "worldLive_" + (key if enabled else previous)
            if not enabled:
                before = button.isChecked()
                row.click()
                assert row.isChecked() == button.isChecked() == before
            _press(deck, Qt.Key.Key_Escape)
            _closed(world)
            assert audio.count() == linker.count() == 0
