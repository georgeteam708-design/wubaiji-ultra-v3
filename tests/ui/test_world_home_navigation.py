"""World home selection, focus and confirmation using only widget-local Qt events."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QAbstractButton, QApplication, QWidget

from wubaiji.infrastructure.world_environments import ORBIT_KEYS, WORLDS
from wubaiji.ui.shell._world_home import WorldHome
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui


@pytest.fixture
def home(gui: QApplication) -> Iterator[WorldHome]:
    host = QWidget()
    host.resize(930, 318)
    picker = WorldHome(host)
    apply_master_stylesheet(host)
    picker.setGeometry(host.rect())
    picker.title = "选择星球"
    picker.select(WORLDS[0].key, notify=False)
    host.show()
    picker.start.setFocus()
    gui.processEvents()
    try:
        yield picker
    finally:
        host.close()
        host.deleteLater()
        gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gui.processEvents()


def _press(widget: QWidget, key: Qt.Key, *, repeat: bool = False) -> None:
    modifiers = Qt.KeyboardModifier.KeypadModifier if key == Qt.Key.Key_Enter else Qt.KeyboardModifier.NoModifier
    for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        event = QKeyEvent(kind, key, modifiers, "", repeat)
        QApplication.sendEvent(widget, event)


def _buttons(home: WorldHome) -> tuple[QAbstractButton, ...]:
    return home.previous, home.next, home.free, home.start, home.open, home.engineering


def _signals(home: WorldHome) -> tuple[list[str], list[str]]:
    previews: list[str] = []
    choices: list[str] = []
    home.preview.connect(previews.append)
    home.chosen.connect(choices.append)
    return previews, choices


def test_viewport_sync_is_silent_and_reselecting_a_planet_does_not_preview_twice(home: WorldHome) -> None:
    previews, choices = _signals(home)
    for key in (*(world.key for world in WORLDS), ""):
        home.select(key, notify=False)
        assert home.key == key
        home.select(key)
    assert not previews
    assert not choices
    target = WORLDS[2].key
    home.select(target)
    home.select(target)
    assert previews == [target]
    assert not choices
    home.start.click()
    assert choices == [target]


def test_planet_controls_cycle_both_ways_including_free(home: WorldHome) -> None:
    previews, choices = _signals(home)
    keys = list(ORBIT_KEYS)
    previous = list(reversed(keys))
    forward = [*keys[1:], keys[0]]
    for button, sequence in ((home.previous, previous), (home.next, forward)):
        for key in sequence:
            button.click()
            assert home.key == key
    assert previews == previous + forward
    assert not choices


def test_free_preview_requires_explicit_start_and_arrows_return_to_builtins(home: WorldHome) -> None:
    previews, choices = _signals(home)
    imports: list[str] = []
    home.import_requested.connect(lambda: imports.append(home.key))
    home.free.click()
    assert not imports
    home.free.click()
    assert imports == [""]
    assert home.key == ""
    assert previews == [""]
    assert not choices
    home.start.click()
    assert choices == [""]
    home.start.setFocus()
    _press(home.start, Qt.Key.Key_Right)
    assert home.window().focusWidget() is home.start
    assert home.key == WORLDS[0].key
    home.free.click()
    home.start.setFocus()
    _press(home.start, Qt.Key.Key_Left)
    assert home.window().focusWidget() is home.start
    assert home.key == WORLDS[-1].key
    assert previews == ["", WORLDS[0].key, "", WORLDS[-1].key]
    assert choices == [""]
    _press(home.start, Qt.Key.Key_Return)
    assert choices == ["", WORLDS[-1].key]


def test_every_focused_control_navigates_planets_and_claims_home_before_transport(home: WorldHome) -> None:
    previews, choices = _signals(home)
    for button in _buttons(home):
        home.select(WORLDS[0].key, notify=False)
        previews.clear()
        for key, index in ((Qt.Key.Key_Left, -1), (Qt.Key.Key_Right, 0), (Qt.Key.Key_End, -1), (Qt.Key.Key_Home, 0)):
            button.setFocus()
            assert home.window().focusWidget() is button
            if key == Qt.Key.Key_Home:
                override = QKeyEvent(QEvent.Type.ShortcutOverride, key, Qt.KeyboardModifier.NoModifier)
                QApplication.sendEvent(button, override)
                assert override.isAccepted()
            _press(button, key)
            assert home.key == ORBIT_KEYS[index]
        assert previews == [ORBIT_KEYS[-1], ORBIT_KEYS[0]] * 2
    assert not choices


def test_tab_reaches_all_six_visible_actions_without_changing_the_planet(home: WorldHome) -> None:
    previews, choices = _signals(home)
    controls = _buttons(home)
    home.start.setFocus()
    seen: set[QWidget] = set()
    for _ in controls:
        focused = home.window().focusWidget()
        assert isinstance(focused, QAbstractButton)
        assert focused in controls
        assert focused.isVisible()
        assert focused.isEnabled()
        assert focused.accessibleName() or focused.text()
        assert focused.focusPolicy() & Qt.FocusPolicy.TabFocus
        seen.add(focused)
        _press(focused, Qt.Key.Key_Tab)
    assert seen == set(controls)
    assert home.key == WORLDS[0].key
    assert not previews
    assert not choices


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter])
def test_enter_triggers_only_the_focused_action_and_space_never_starts(home: WorldHome, key: Qt.Key) -> None:
    previews, choices = _signals(home)
    actions: list[str] = []
    home.workbench.connect(lambda: actions.append("engineering"))
    home.open_project.connect(lambda: actions.append("open"))
    for button in (home.next, home.previous, home.free, home.open, home.engineering):
        button.setFocus()
        _press(button, key)
    assert previews == [WORLDS[1].key, WORLDS[0].key, ""]
    assert actions == ["open", "engineering"]
    assert not choices
    home.start.setFocus()
    _press(home.start, Qt.Key.Key_Space)
    _press(home.start, key, repeat=True)
    assert not choices
    _press(home.start, key)
    assert choices == [""]
    assert actions == ["open", "engineering"]
