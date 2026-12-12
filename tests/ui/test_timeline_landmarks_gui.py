"""Classic timeline ruler gestures and responsive transport controls on Windows Qt."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QEvent, QPointF, QRect, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QLabel, QLineEdit, QToolButton
from tests.harness import ScenarioHarness

from wubaiji.domain.enums import TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import LoopRegion, Track
from wubaiji.ui.panels.timeline.panel import TimelinePanel
from wubaiji.ui.panels.timeline.ruler import MARKER_STRIP_H
from wubaiji.ui.theme.icons import load_toolbar_icon
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui


@pytest.fixture
def timeline(gui: QApplication) -> Iterator[TimelinePanel]:
    tracks = (Track(id="first"), Track(id="second"), Track(id="video", kind=TrackKind.VIDEO))
    with ScenarioHarness(initial_document=ProjectDocument(tracks=tracks), load_builtins=False) as h:
        panel = TimelinePanel(h.ctx)
        try:
            apply_master_stylesheet(panel)
            panel.resize(720, 320)
            panel.show()
            gui.processEvents()
            yield panel
        finally:
            panel.close()


def _ruler_event(panel: TimelinePanel, kind: QEvent.Type, time_s: float, *, y: float = 6.0, drag: bool = False) -> None:
    pos = QPointF(panel.view_model.time_to_px(time_s), y)
    button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
    held = Qt.MouseButton.LeftButton if drag or kind == QEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton
    event = QMouseEvent(kind, pos, panel.ruler.mapToGlobal(pos), button, held, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(panel.ruler, event)


def _button(panel: TimelinePanel, name: str) -> QToolButton:
    button = panel.toolbar.findChild(QToolButton, name)
    assert button is not None
    assert button.isVisible()
    return button


def test_nearest_dense_marker_is_previewed_then_moved_once(timeline: TimelinePanel) -> None:
    vm = timeline.view_model
    vm.set_magnetic_enabled(False)
    vm.add_marker(2.0, "A")
    vm.add_marker(2.1, "<B>")
    original = vm.markers
    revision = vm.document.revision
    # Both flags fall inside the eight-pixel hit radius.
    _ruler_event(timeline, QEvent.Type.MouseMove, 2.09)
    assert "&lt;B&gt;" in timeline.ruler.toolTip()
    _ruler_event(timeline, QEvent.Type.MouseButtonPress, 2.09)
    assert vm.playhead_s == 2.1
    _ruler_event(timeline, QEvent.Type.MouseMove, 1.5, drag=True)
    assert timeline.ruler.preview_marker_time == pytest.approx(1.5)
    assert vm.markers == original
    _ruler_event(timeline, QEvent.Type.MouseButtonRelease, 1.5)
    assert timeline.ruler.preview_marker_time is None
    assert [(m.text, m.t) for m in vm.markers] == [("<B>", 1.5), ("A", 2.0)]
    assert vm.document.revision == revision + 1
    assert vm.ctx.commands.undo() is not None
    assert vm.markers == original


def test_removing_dragged_marker_does_not_retarget_its_neighbor(timeline: TimelinePanel) -> None:
    vm = timeline.view_model
    vm.add_marker(2.0, "A")
    neighbor = vm.add_marker(2.1, "B")
    _ruler_event(timeline, QEvent.Type.MouseButtonPress, 2.0)
    _ruler_event(timeline, QEvent.Type.MouseMove, 4.0, drag=True)
    assert timeline.ruler.preview_marker_time == pytest.approx(4.0)
    assert vm.remove_marker(0)
    revision = vm.document.revision
    pending = timeline.ruler.grab().toImage()
    _ruler_event(timeline, QEvent.Type.MouseButtonRelease, 4.0)
    assert timeline.ruler.preview_marker_time is None
    assert timeline.ruler.grab().toImage() == pending
    assert vm.markers == (neighbor,)
    assert vm.document.revision == revision
    assert vm.ctx.commands.undo() is not None
    assert [m.text for m in vm.markers] == ["A", "B"]


def test_hover_draws_timecode_without_seeking_and_clears_on_leave(timeline: TimelinePanel) -> None:
    vm = timeline.view_model
    vm.scrub_to(1.25)
    ruler = timeline.ruler
    hover_x = vm.time_to_px(4.5)
    badge = QRect(round(hover_x) - 30, 2, 60, MARKER_STRIP_H - 4)
    QApplication.sendEvent(ruler, QEvent(QEvent.Type.Leave))
    baseline = ruler.grab(badge).toImage()
    _ruler_event(timeline, QEvent.Type.MouseMove, 4.5, y=MARKER_STRIP_H + 8)
    first = ruler.grab(badge).toImage()
    assert first != baseline
    # Pan one second under the stationary pointer. Only the displayed time changes.
    vm.pan_by_px(vm.viewport.px_per_sec)
    assert vm.px_to_time(hover_x) == pytest.approx(5.5)
    assert ruler.grab(badge).toImage() != first
    assert vm.playhead_s == 1.25
    QApplication.sendEvent(ruler, QEvent(QEvent.Type.Leave))
    assert ruler.grab(badge).toImage() == baseline
    assert vm.playhead_s == 1.25


def test_compact_toolbar_keeps_editing_and_transport_controls(timeline: TimelinePanel, gui: QApplication) -> None:
    toolbar = timeline.toolbar
    timecode = toolbar.findChild(QLineEdit, "timelineTimecodeJump")
    assert timecode is not None
    fps = next(label for label in toolbar.findChildren(QLabel) if "fps" in label.text())
    for width, show_fps in ((720, True), (600, False), (720, True)):
        timeline.resize(width, timeline.height())
        gui.processEvents()
        assert toolbar.width() == width
        assert fps.isVisible() == show_fps
        assert timecode.isVisible()
        assert toolbar.mode_switch.isVisible()
        for name in ("timelinePlayBtn", "timelineLoopBtn", "timelineTrackOptions"):
            assert toolbar.rect().contains(_button(timeline, name).geometry())


def test_loop_menu_uses_playhead_and_tracks_undo(timeline: TimelinePanel) -> None:
    vm = timeline.view_model
    loop = _button(timeline, "timelineLoopBtn")
    menu = loop.menu()
    assert menu is not None
    mark_in, mark_out, clear = [action for action in menu.actions() if not action.isSeparator()]
    assert not clear.isEnabled()
    vm.scrub_to(1.25)
    mark_in.trigger()
    assert loop.isChecked()
    assert clear.isEnabled()
    vm.scrub_to(3.75)
    mark_out.trigger()
    assert vm.loop_region == LoopRegion(start=1.25, end=3.75, enabled=True)
    loop.click()
    disabled = LoopRegion(start=1.25, end=3.75, enabled=False)
    assert not loop.isChecked()
    assert vm.loop_region == disabled
    clear.trigger()
    assert vm.loop_region is None
    assert not clear.isEnabled()
    assert vm.ctx.commands.undo() is not None
    assert vm.loop_region == disabled
    assert clear.isEnabled()


def test_track_options_require_an_eligible_selection(timeline: TimelinePanel) -> None:
    vm = timeline.view_model
    menu = _button(timeline, "timelineTrackOptions").menu()
    assert menu is not None
    move, precharge = menu.actions()
    original = vm.tracks
    assert not vm.selected_track_ids
    menu.aboutToShow.emit()
    assert not move.isEnabled()
    move.trigger()
    assert vm.tracks == original
    vm.select_track("video")
    menu.aboutToShow.emit()
    assert not move.isEnabled()
    vm.select_track("second")
    menu.aboutToShow.emit()
    assert move.isEnabled()
    assert not move.isChecked()
    move.trigger()
    menu.aboutToShow.emit()
    assert move.isChecked()
    assert [track.move_in_dry for track in vm.tracks] == [False, True, False]
    previous = vm.precharge_global
    precharge.trigger()
    assert vm.precharge_global != previous
    assert precharge.isChecked() == vm.precharge_global


def test_play_icon_changes_only_on_transport_transitions(timeline: TimelinePanel) -> None:
    vm = timeline.view_model
    button = _button(timeline, "timelinePlayBtn")
    size = button.iconSize()
    play = load_toolbar_icon("play", size=size.width()).pixmap(size).toImage()
    pause = load_toolbar_icon("pause", size=size.width()).pixmap(size).toImage()
    assert not play.isNull()
    assert not pause.isNull()
    assert play != pause
    assert button.icon().pixmap(size).toImage() == play
    button.click()
    assert vm.is_playing
    assert button.property("active") == "true"
    assert button.icon().pixmap(size).toImage() == pause
    active_key = button.icon().cacheKey()
    vm.scrub_to(2.25)
    assert button.icon().cacheKey() == active_key
    button.click()
    assert not vm.is_playing
    assert button.property("active") == "false"
    assert button.icon().pixmap(size).toImage() == play
