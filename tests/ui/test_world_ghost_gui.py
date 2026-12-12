"""Project through the stage surface without moving a desktop cursor or using a GPU."""

from __future__ import annotations

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QPushButton, QWidget
from tests.harness import ScenarioHarness
from tests.unit.test_scene_snapshot import payload

from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec
from wubaiji.ui.shell._world_build import WorldBuild

pytestmark = pytest.mark.gui


def _hover(surface: QWidget, x: float) -> None:
    pos = QPointF(x, 150.25)
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        pos,
        surface.mapToGlobal(pos),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(surface, event)


@pytest.mark.parametrize("ending", ["exit", "cancel", "snap", "mode", "project"])
def test_ghost_uses_logical_pixels_and_does_not_reappear_after_clear(gui: QApplication, ending: str) -> None:
    with ScenarioHarness(load_builtins=False) as harness:
        harness.render3d.query_handler = lambda _: Wb3dWireCodec.encode_reply_generic_json(
            '{"camera":{"target":[0,0,0],"distance":10,"yaw_radians":0,"pitch_radians":1,"vertical_fov_radians":1},'
            '"viewportUx":{"ortho":false},"environmentState":{"water_y":0.1,"water":true}}'
        )
        parent = QWidget()
        parent.resize(820, 460)
        surface = QWidget(parent)
        surface.setMouseTracking(True)
        surface.resize(820, 320)
        bar = WorldBuild(harness.ctx, surface, parent)
        bar.move(0, 330)
        parent.show()
        try:
            gui.processEvents()
            source = harness.ctx.session.document
            bar.begin("projector")
            _hover(surface, 280.5)
            commands = harness.render3d.submitted_commands_fb
            assert [payload(raw).u8(5) for raw in commands] == [1, 2]
            assert payload(commands[-1]).vec2f(7) == (280.5, 150.25)
            assert harness.ctx.session.document is source
            assert not harness.ctx.commands.can_undo()
            _hover(surface, 380)
            if ending == "exit":
                gui.sendEvent(surface, QEvent(QEvent.Type.Leave))
            elif ending == "cancel":
                bar.cancel()
            elif ending == "snap":
                grid = bar.findChild(QComboBox, "worldBuild_grid")
                assert grid is not None
                grid.setCurrentIndex(1)
                _hover(surface, 550)
            elif ending == "mode":
                line = bar.findChild(QPushButton, "worldBuild_line")
                assert line is not None
                line.click()
                _hover(surface, 550)
            else:
                harness.ctx.session.new_project()
            count = len(commands)
            assert payload(commands[-1]).u8(5) == 3
            QTest.qWait(60)
            assert len(commands) == count
            assert not harness.ctx.session.is_dirty
            assert not harness.sent_dmx_frames()
        finally:
            bar.cancel()
            parent.close()
            parent.deleteLater()
            gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
