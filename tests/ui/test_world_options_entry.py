"""Both launch and in-stage entry points use the same embedded options and return focus."""

from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtTest import QSignalSpy, QTest
from PySide6.QtWidgets import QAbstractButton, QApplication
from tests.harness import ScenarioHarness
from tests.ui.test_stage_world import _finish_preview
from tests.ui.test_stage_world import stage as stage

from wubaiji.ui.shell._world_commands import CommandButton
from wubaiji.ui.shell._world_options_preferences import load_preferences
from wubaiji.ui.shell.main_window import MainWindow

pytestmark = pytest.mark.gui


def test_options_isolate_editor_bindings_and_keep_the_configured_close_key(
    stage: tuple[ScenarioHarness, MainWindow],
) -> None:
    harness, window = stage
    world = window.world
    harness.settings.set("ui_mode_transition_sound", False)
    world.enter(home=True, fresh=True)
    window.show()
    window.activateWindow()
    _finish_preview(window)
    for close_key in ("Ctrl+W", "F8"):
        if close_key == "F8":
            harness.settings.set("shortcuts", {"panel.close_active": close_key, "edit.delete": "Ctrl+W"})
            window.apply_live_settings()
        world.settings_key.click()
        panel = world.options
        preset = panel.findChild(QAbstractButton, "worldOptions_preset")
        assert preset is not None
        assert window.focusWidget() is preset
        QTest.keyClick(preset, Qt.Key.Key_Left)
        for binding in ("Delete" if close_key == "Ctrl+W" else "Ctrl+W", "Ctrl+X", "Ctrl+Z"):
            sequence = QKeySequence(binding)
            (shortcut,) = [s for s in window.findChildren(QShortcut) if s.isEnabled() and s.key() == sequence]
            triggered = QSignalSpy(shortcut.activated)
            ambiguous = QSignalSpy(shortcut.activatedAmbiguously)
            QTest.keySequence(preset, sequence)
            assert triggered.count() == ambiguous.count() == 0, binding
            assert panel.isVisible()
            assert window.focusWidget() is preset
        dismissed = QSignalSpy(panel.dismissed)
        QTest.keySequence(preset, QKeySequence(close_key))
        assert dismissed.count() == 1
        assert panel.isHidden()
        assert window.focusWidget() is world.settings_key
        assert load_preferences(window).quality is None


def test_options_from_launch_and_hud_keep_the_project_untouched(stage: tuple[ScenarioHarness, MainWindow]) -> None:
    harness, window = stage
    world = window.world
    source = harness.ctx.session.document
    harness.settings.set("ui_mode_transition_sound", False)
    window.resize(1152, 768)
    world.enter(home=True, fresh=True)
    window.show()
    _finish_preview(window)
    assert world.orbit.active
    assert world.settings_key.isVisible()
    world.settings_key.click()
    panel = world.options
    assert panel.window() is window
    assert panel.isVisible()
    assert not world.home.isEnabled()
    assert world.rect().contains(panel.geometry())
    preset = panel.findChild(QAbstractButton, "worldOptions_preset")
    assert preset is not None
    QTest.keyClick(preset, Qt.Key.Key_Left)
    QTest.keyClick(preset, Qt.Key.Key_Q)
    music = panel.findChild(QAbstractButton, "worldOptions_music_volume")
    assert music is not None
    assert music.isVisible()
    assert world.music.volume == 0
    music.setFocus()
    QTest.keyClick(music, Qt.Key.Key_End)
    assert world.music.volume == 1
    QTest.keyClick(music, Qt.Key.Key_Escape)
    assert world.music.volume == 0
    assert panel.isHidden()
    assert world.home.isEnabled()
    assert world.orbit.active
    assert load_preferences(window).quality is None
    assert harness.settings.get("world_options") is None
    assert window.focusWidget() is world.settings_key

    world.home.free.click()
    world.home.start.click()
    _finish_preview(window)
    assert not world.orbit.active
    world.top_keys["file"].click()
    QApplication.processEvents()
    entry = next(
        b
        for b in world.findChildren(CommandButton)
        if b.action.property("worldCommand") == "file.settings" and b.isVisible()
    )
    entry.click()
    QApplication.processEvents()
    assert panel.isVisible()
    assert not world.view.isEnabled()
    assert window.focusWidget() is preset
    QTest.keyClick(preset, Qt.Key.Key_Home)
    QTest.keyClick(preset, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert panel.isHidden()
    assert world.view.isEnabled()
    quality = load_preferences(window).quality
    assert quality is not None
    assert quality.preset == "performance"
    assert harness.settings.get("world_options")["music_volume"] == 0
    assert harness.ctx.session.document is source
    assert not harness.ctx.session.is_dirty
    assert not harness.sent_dmx_frames()
