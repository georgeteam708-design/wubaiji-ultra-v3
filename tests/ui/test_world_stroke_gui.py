"""Freehand placement is a reversible draft, even across release and camera changes."""

from __future__ import annotations

from unittest.mock import Mock

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget
from tests.ui.test_world_build_gui import Stage, _assert_children_fit, _button, _key, _mouse
from tests.ui.test_world_build_gui import stage as stage

from wubaiji.ui.shell import _world_build

pytestmark = pytest.mark.gui
_PRESS = QEvent.Type.MouseButtonPress
_MOVE = QEvent.Type.MouseMove
_RELEASE = QEvent.Type.MouseButtonRelease


def _draw(surface: QWidget, kind: QEvent.Type, x: int, y: int) -> None:
    left, no = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
    point = QPointF(x, y)
    event = QMouseEvent(
        kind,
        point,
        surface.mapToGlobal(point),
        no if kind == _MOVE else left,
        no if kind == _RELEASE else left,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(surface, event)


@pytest.mark.parametrize("tool", ["fixture:led", "wall"])
def test_drag_release_extend_adjust_and_place_once(stage: Stage, tool: str, monkeypatch: pytest.MonkeyPatch) -> None:
    harness, surface, bar = stage
    source = harness.ctx.session.document
    view = Mock(wraps=_world_build.read_stage_view)
    monkeypatch.setattr(_world_build, "read_stage_view", view)
    bar.begin(tool)
    _button(bar, "stroke").click()
    assert bar._grid.currentData() == 0.0
    _draw(surface, _PRESS, 201, 200)
    _draw(surface, _MOVE, 202, 200)
    _draw(surface, _MOVE, 281, 200)
    _draw(surface, _MOVE, 281, 140)
    assert not bar._apply.isEnabled()
    _draw(surface, _RELEASE, 361, 140)
    assert view.call_count == 1
    assert len(bar._anchors) == 4
    assert bar._apply.isEnabled()
    assert harness.ctx.session.document is source
    assert not harness.ctx.commands.can_undo()
    _mouse(surface, 361, 200)
    assert len(bar._anchors) == 5
    _key(surface, Qt.Key.Key_Backspace)
    assert len(bar._anchors) == 4
    _button(bar, "back").click()
    assert len(bar._anchors) == 3
    _mouse(surface, 361, 140)
    bar._height.setValue(1.25)
    bar._count.setValue(12)
    assert len(bar._draft) == 12
    bar._measure.setCurrentIndex(1)
    bar._pitch.setValue(1.0)
    assert len(bar._draft) == 12
    bar._pitch.setValue(0.5)
    assert len(bar._draft) == 23
    bar._reverse.click()
    assert bar._draft[0] == pytest.approx((-1.95, 1.5, -3))
    assert bar._draft[-1] == pytest.approx((-9.95, 1.5, 0))
    planned = bar._draft
    assert harness.ctx.session.document is source
    _key(surface, Qt.Key.Key_Return)
    result = harness.ctx.session.document
    env = result.substores.engine3d_state
    if tool == "wall":
        actual = [row["position"] for row in env.scene_assets]
    else:
        actual = [env.owned_positions[fixture.id] for fixture in result.fixtures]
        assert [fixture.start_channel for fixture in result.fixtures] == list(range(1, 70, 3))
    for given, expected in zip(actual, planned, strict=True):
        assert given == pytest.approx(expected)
    assert not bar._draft
    assert harness.ctx.commands.undo() is not None
    assert not harness.ctx.commands.can_undo()
    assert harness.ctx.session.document.substores == source.substores
    assert not harness.ctx.session.document.fixtures
    assert not harness.sent_dmx_frames()


def test_closed_stroke_no_double_patch_and_invalid_spacing_disarms(stage: Stage) -> None:
    harness, surface, bar = stage
    source = harness.ctx.session.document
    bar.begin("fixture:led")
    _button(bar, "stroke").click()
    bar._count.setValue(8)
    for point in ((300, 200), (400, 200), (400, 100), (300, 100), (300, 200)):
        _mouse(surface, *point)
    assert len(set(bar._draft)) == 8
    bar._measure.setCurrentIndex(1)
    bar._pitch.setValue(0.01)
    assert not bar._draft
    assert not bar._apply.isEnabled()
    _key(surface, Qt.Key.Key_Return)
    assert harness.ctx.session.document is source
    bar._pitch.setValue(2.0)
    assert len(bar._draft) == 10
    _key(surface, Qt.Key.Key_Delete)
    assert not bar._anchors
    assert not bar._apply.isEnabled()
    _mouse(surface, 140, 150)
    _mouse(surface, 410, 180)
    _mouse(surface, 410, 180, Qt.MouseButton.RightButton)
    assert not bar.active
    assert harness.ctx.session.document is source
    assert not harness.ctx.commands.can_undo()


def test_deactivation_and_stale_release_do_not_extend_a_stroke(stage: Stage) -> None:
    harness, surface, bar = stage
    bar.begin("wall")
    _button(bar, "stroke").click()
    _draw(surface, _PRESS, 200, 150)
    _draw(surface, _MOVE, 310, 140)
    QApplication.sendEvent(surface, QEvent(QEvent.Type.WindowDeactivate))
    _draw(surface, _RELEASE, 710, 200)
    assert len(bar._anchors) == 2
    _draw(surface, _PRESS, 410, 150)
    replacement = harness.ctx.session.new_project("新场地")
    _draw(surface, _RELEASE, 710, 200)
    assert not bar.active
    assert harness.ctx.session.document is replacement
    assert not harness.ctx.commands.can_undo()


def test_stroke_keeps_draft_and_controls_across_resizes(stage: Stage) -> None:
    _, surface, bar = stage
    bar.begin("fixture:led")
    _button(bar, "stroke").click()
    bar._measure.setCurrentIndex(1)
    bar._height.setValue(-1.5)
    _mouse(surface, 280, 220)
    _mouse(surface, 500, 210)
    planned = bar._draft
    assert planned
    for w in (750, 720, 719, 680, 636, 635, 525, 524, 398, 397, 379, 350, 320, 315, 296, 750):
        bar.resize(w, 94)
        QApplication.processEvents()
        assert bar.width() == w
        _assert_children_fit(bar)
        _assert_children_fit(bar._array_box)
        assert bar._draft == planned
        for item in (bar._measure, bar._height, bar._pitch, bar._back, bar._reverse, bar._apply):
            assert item.isVisible()
            assert item.isEnabled()
    _button(bar, "line").click()
    assert bar._height.isHidden()
    assert not bar._anchors
    _mouse(surface, 410, 200)
    _mouse(surface, 470, 200)
    assert all(y == pytest.approx(0.25) for _, y, _ in bar._draft)
