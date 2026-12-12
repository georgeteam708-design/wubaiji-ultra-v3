"""Stage keys in an isolated Qt window, without live audio capture or DMX devices."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from tests.harness import ScenarioHarness

from wubaiji.app import discover_and_register_panels
from wubaiji.domain.enums import PlaybackState, RecordState
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipTiming, Track
from wubaiji.ui.panels.timeline.panel import TimelinePanel
from wubaiji.ui.panels.topview.panel import TopViewPanel
from wubaiji.ui.shell.main_window import MainWindow
from wubaiji.ui.shell.registry import WorkspaceRegistry

pytestmark = pytest.mark.gui
type Stage = tuple[ScenarioHarness, MainWindow]


@pytest.fixture
def stage(gui: QApplication) -> Iterator[Stage]:
    clip = Clip(id="c", track_id="t", timing=ClipTiming(start_time=0, duration=30))
    with ScenarioHarness(initial_document=ProjectDocument(tracks=(Track(id="t", clips=(clip,)),))) as harness:
        registry = WorkspaceRegistry()
        discover_and_register_panels(registry, harness.ctx)
        window = MainWindow(harness.ctx, registry=registry)
        try:
            window.world.enter(home=True)
            window.show()
            window.activateWindow()
            gui.processEvents()
            yield harness, window
            assert not harness.sent_dmx_frames()
        finally:
            window.shutdown()
            window.close()
            window.deleteLater()
            gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            gui.processEvents()


def test_home_does_not_start_transport_and_escape_stops_before_cancel(
    stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    harness, window = stage
    world = window.world
    playback = harness.ctx.playback
    cues: list[str] = []
    monkeypatch.setattr(window.sound_player, "play_world", cues.append)
    world.home.start.setFocus()
    QTest.keyClick(world.home.start, Qt.Key.Key_Space)
    QTest.keyClick(world.home.start, Qt.Key.Key_R)
    assert world.home.isVisible()
    assert playback.telemetry().state == PlaybackState.IDLE
    assert harness.ctx.recorder.state == RecordState.IDLE
    QTest.keyClick(world.home.start, Qt.Key.Key_Return)
    assert not world.home.isVisible()
    surface = world.view.surface
    surface.setFocus()
    QTest.keyClick(surface, Qt.Key.Key_Space)
    assert playback.telemetry().state == PlaybackState.PLAYING
    world.sync_transport()
    assert world.top_keys["play"].text() == "暂停"
    QTest.keyClick(surface, Qt.Key.Key_Escape)
    assert playback.telemetry().state == PlaybackState.IDLE
    world.sync_transport()
    assert world.top_keys["play"].text() == "播放"
    assert not world.home.isVisible()
    world.builder.begin("wall")
    QTest.keyClick(surface, Qt.Key.Key_Escape)
    assert not world.builder.active
    assert cues.count("cancel") == 1
    world.top_keys["stop"].click()
    assert not world.home.isVisible()
    QTest.keyClick(surface, Qt.Key.Key_Escape)
    assert world.home.isVisible()
    assert cues.count("cancel") == 2


def test_rebinding_stop_preserves_stage_cancel_and_engineering_stop(stage: Stage) -> None:
    harness, window = stage
    world = window.world
    world.home.start.click()
    surface = world.view.surface
    harness.settings.set("shortcuts", {"transport.stop": "F8"})
    window.apply_live_settings()
    world.builder.begin("wall")
    surface.setFocus()
    QTest.keyClick(surface, Qt.Key.Key_Escape)
    assert not world.builder.active
    world.top_keys["play"].click()
    assert harness.ctx.playback.telemetry().state == PlaybackState.PLAYING
    QTest.keyClick(surface, Qt.Key.Key_F8)
    assert harness.ctx.playback.telemetry().state == PlaybackState.IDLE
    harness.settings.set("shortcuts", {})
    window.apply_live_settings()
    world.builder.begin("wall")
    QTest.keyClick(surface, Qt.Key.Key_Escape)
    assert not world.builder.active
    world.leave()
    QApplication.processEvents()
    harness.ctx.playback.play()
    QTest.keyClick(surface, Qt.Key.Key_Escape)
    assert harness.ctx.playback.telemetry().state == PlaybackState.IDLE
    assert not world.active


def test_legacy_edit_commands_require_a_visible_timeline(stage: Stage) -> None:
    harness, window = stage
    world = window.world
    source = harness.ctx.session.document
    world.show_tool("timeline")
    panel = window.dock_host.panel_widget("timeline")
    assert isinstance(panel, TimelinePanel)
    panel.view_model.select_clip("c")
    panel.view_model.scrub_to(3)
    world.dismiss.click()
    surface = world.view.surface
    surface.setFocus()
    QTest.keyClick(surface, Qt.Key.Key_Delete)
    QTest.keyClick(surface, Qt.Key.Key_S)
    QTest.keyClick(surface, Qt.Key.Key_X, Qt.KeyboardModifier.ControlModifier)
    QTest.keyClick(surface, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
    assert harness.ctx.session.document is source
    world.open_home()
    QTest.keyClick(world.home.start, Qt.Key.Key_Delete)
    assert harness.ctx.session.document is source
    world.show_tool("timeline")
    panel.setFocus()
    QTest.keyClick(panel, Qt.Key.Key_Delete)
    assert not harness.ctx.session.document.tracks[0].clips
    world.top_keys["undo"].click()
    assert harness.ctx.session.document.tracks == source.tracks


def test_menu_entries_reveal_active_world_tools(stage: Stage) -> None:
    _, window = stage
    world = window.world
    world.home.start.click()
    for action, target in (
        ("output.network_config", "network"),
        ("output.sntc_sync", "network"),
        ("ai.open_assistant", "ai_chat"),
        ("help.tutorial_panel", "tutorial"),
        ("view.point_layout", "topview"),
    ):
        world.commands[action]()
        assert world.tool == target
        widget = window.dock_host.panel_widget(target)
        assert widget is not None
        assert widget.isVisible()
        if target == "topview":
            assert isinstance(widget, TopViewPanel)
            assert widget.vm.tool == "point_layout"
    assert world.active
    assert not window.dock_host.manager.isVisible()
