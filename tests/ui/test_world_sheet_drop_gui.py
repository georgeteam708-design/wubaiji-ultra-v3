"""Drag a live scene card into the stage timeline without starting a native drag loop."""

from __future__ import annotations

import json
from collections.abc import Iterator
from unittest.mock import patch

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QDrag, QDragEnterEvent, QDragMoveEvent, QDropEvent, QMouseEvent
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QWidget
from tests.ui.test_r3_minimal_timeline_regressions import _sample_project
from tests.ui.test_world_sheet_gui import _Window
from tests.ui.test_world_sheet_gui import stage as stage

from wubaiji.application.commands import get_document_tracks
from wubaiji.ui.panels.dispatch import scene_grid
from wubaiji.ui.panels.dispatch.panel import DispatchPanel
from wubaiji.ui.panels.dispatch.scene_grid import SCENE_MIME_TYPE, SceneGridWidget
from wubaiji.ui.panels.timeline.panel import TimelinePanel

pytestmark = pytest.mark.gui


class _CardMouseEvent(QMouseEvent):
    """Expose the grid's integer position accessor through Qt 6's floating-point API."""

    def pos(self) -> QPoint:
        return self.position().toPoint()


@pytest.fixture
def scene_stage(stage: _Window) -> Iterator[_Window]:
    session = stage.ctx.session
    original = session.document
    scene = {
        "id": "mist",
        "name": "暖雾",
        "trigger_mode": "flash",
        "duration_s": 2.5,
        "fixture_ids": ["fx_1"],
        "channel_values": {"dimmer": 218, "R": 241, "G": 156, "B": 60},
    }
    stage.registry.register_widget_factory("dispatch", DispatchPanel)
    stage.registry.register_widget_factory("timeline", lambda ctx, parent: TimelinePanel(ctx, parent=parent))
    session.new_project(document=_sample_project(with_dispatch_entries=(scene,)))
    try:
        yield stage
    finally:
        stage.world.close_tool()
        session.new_project(document=original)


def _mist_card(grid: SceneGridWidget) -> QWidget:
    QApplication.processEvents()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    return next(w for w in grid.findChildren(QWidget) if w.isVisible() and w.toolTip().startswith("#1 暖雾"))


def _assert_drag_hint(tile: QWidget) -> None:
    assert "不触发播放" in tile.toolTip()
    assert "左键触发" not in tile.toolTip()


def _drag_card(grid: SceneGridWidget, panel: DispatchPanel) -> QDrag:
    scene = panel.view_model.scenes()[0]
    tile = _mist_card(grid)
    _assert_drag_hint(tile)
    center = tile.rect().center()
    assert tile.visibleRegion().contains(center)
    pressed, released = QSignalSpy(grid.scene_pressed), QSignalSpy(grid.scene_released)
    captured: list[QDrag] = []

    class LocalDrag(QDrag):
        def exec(self, *actions: Qt.DropAction, **_kwargs: Qt.DropAction) -> Qt.DropAction:
            assert actions == (Qt.DropAction.CopyAction,)
            captured.append(self)
            return Qt.DropAction.CopyAction

    left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton

    def mouse(kind: QEvent.Type, pos: QPoint, button: Qt.MouseButton, held: Qt.MouseButton) -> QMouseEvent:
        return _CardMouseEvent(kind, pos, tile.mapToGlobal(pos), button, held, Qt.KeyboardModifier.NoModifier)

    with patch.object(scene_grid, "QDrag", LocalDrag):
        tile.mousePressEvent(mouse(QEvent.Type.MouseButtonPress, center, left, left))
        assert pressed.count() == 1
        assert not scene.active
        # Dispatch normally rebuilds its grid on a live press. Let any stale tiles be destroyed now.
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert tile in grid.findChildren(QWidget)
        end = center + QPoint(15, 0)
        tile.mouseMoveEvent(mouse(QEvent.Type.MouseMove, end, none, left))
        tile.mouseReleaseEvent(mouse(QEvent.Type.MouseButtonRelease, end, left, none))
        assert released.count() == 1
    assert not scene.active
    (drag,) = captured
    assert drag.source() is tile
    return drag


def _drop_card(window: _Window, timeline: TimelinePanel, drag: QDrag) -> None:
    mime = drag.mimeData()
    assert mime is not None
    assert mime.text() == "暖雾"
    assert json.loads(bytes(mime.data(SCENE_MIME_TYPE).data()))["scene_id"] == "mist"
    canvas, vm = timeline.canvas, timeline.view_model
    row = vm.track_rows()[0]
    bounds = canvas.visibleRegion().boundingRect()
    point = QPoint(
        bounds.left() + min(90, bounds.width() // 3), round(row.y_top + row.base_height / 2 - vm.viewport.scroll_y_px)
    )
    assert canvas.acceptDrops()
    assert window.world.frame.childAt(canvas.mapTo(window.world.frame, point)) is canvas
    start = vm.snap_time(vm.px_to_time(point.x())).snapped_s
    session = window.ctx.session
    before = session.document
    args = (Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    enter = QDragEnterEvent(QPointF(point), *args)
    canvas.dragEnterEvent(enter)
    assert enter.isAccepted()
    move = QDragMoveEvent(QPointF(point), *args)
    canvas.dragMoveEvent(move)
    assert move.isAccepted()
    assert session.document is before
    drop = QDropEvent(QPointF(point), *args)
    canvas.dropEvent(drop)
    assert drop.isAccepted()
    target, *other = get_document_tracks(session.document)
    original, *untouched = get_document_tracks(before)
    assert other == untouched
    assert len(target.clips) == len(original.clips) + 1
    (clip,) = (c for c in target.clips if c not in original.clips)
    assert clip.metadata.scene_id == "mist"
    assert clip.metadata.label == "暖雾"
    assert clip.start_time == pytest.approx(start)
    assert clip.duration == 2.5
    assert list(clip.frames[0].data[:4]) == [218, 241, 156, 60]
    assert window.ctx.commands.undo() is not None
    assert get_document_tracks(session.document) == get_document_tracks(before)


@pytest.mark.parametrize("width", [1360, 720])
def test_pair_drag_commits_once_without_firing_and_restores_flash(
    scene_stage: _Window, gui: QApplication, width: int
) -> None:
    window = scene_stage
    window.resize(width, 850)
    world = window.world
    world.show_tool("dispatch")
    panel = window.dock_host.panel_widget("dispatch")
    assert isinstance(panel, DispatchPanel)
    grid = panel.findChild(SceneGridWidget)
    assert grid is not None
    live_hint = _mist_card(grid).toolTip()
    assert "左键触发" in live_hint
    assert "不触发播放" not in live_hint
    assert world.show_pair()
    gui.processEvents()
    timeline = window.dock_host.panel_widget("timeline")
    assert grid.isVisible()
    assert isinstance(timeline, TimelinePanel)
    assert timeline.isVisible()
    before = window.ctx.session.document
    drag = _drag_card(grid, panel)
    assert window.ctx.session.document is before
    _drop_card(window, timeline, drag)
    previous = _mist_card(grid)
    grid.set_scenes(panel.view_model.scenes())
    rebuilt = _mist_card(grid)
    assert rebuilt is not previous
    _assert_drag_hint(rebuilt)
    world.sheet_ui.pair_key.click()
    gui.processEvents()
    assert not world.sheet_ui.paired
    assert world.tool == "dispatch"
    assert window.dock_host.panel_widget("dispatch") is panel
    assert grid.isVisible()
    assert _mist_card(grid).toolTip() == live_hint
    grid.scene_pressed.emit("mist")
    assert panel.view_model.scenes()[0].active
    grid.scene_released.emit("mist")
    assert not panel.view_model.scenes()[0].active
    assert _mist_card(grid).toolTip() == live_hint


def test_vertical_pair_keeps_drop_target_when_shrunk_to_half_height(scene_stage: _Window, gui: QApplication) -> None:
    scene_stage.resize(632, 510)
    world = scene_stage.world
    assert world.show_pair()
    gui.processEvents()
    assert world.expand.isChecked()
    world.expand.click()
    gui.processEvents()
    assert world.frame.height() <= world.height() // 2
    panel = scene_stage.dock_host.panel_widget("dispatch")
    timeline = scene_stage.dock_host.panel_widget("timeline")
    assert isinstance(panel, DispatchPanel)
    assert isinstance(timeline, TimelinePanel)
    grid = panel.findChild(SceneGridWidget)
    assert grid is not None
    _drop_card(scene_stage, timeline, _drag_card(grid, panel))
