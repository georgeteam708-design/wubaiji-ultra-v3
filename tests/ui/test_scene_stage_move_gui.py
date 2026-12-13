"""Drag a real inspector selection over the stage without connecting a renderer."""

from __future__ import annotations

import math
from collections.abc import Iterator

import msgspec
import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QPushButton, QWidget
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureInstance, resolve_fixture_position_m
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.substores import Environment3DDoc, ProjectSubstores
from wubaiji.infrastructure.world_pick import StageView
from wubaiji.ui.panels.scene3d import _stage_move
from wubaiji.ui.panels.scene3d.properties_panel import Scene3DPropertiesPanel
from wubaiji.ui.shell._dx12_viewport_helpers import _NativeHwndSurface
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui
type Stage = tuple[ScenarioHarness, _NativeHwndSurface, Scene3DPropertiesPanel, StageView]
_LEFT = Qt.MouseButton.LeftButton
_RIGHT = Qt.MouseButton.RightButton
_NONE = Qt.KeyboardModifier.NoModifier
_PRESS = QEvent.Type.MouseButtonPress
_MOVE = QEvent.Type.MouseMove
_RELEASE = QEvent.Type.MouseButtonRelease


@pytest.fixture
def stage(gui: QApplication, monkeypatch: pytest.MonkeyPatch) -> Iterator[Stage]:
    view = msgspec.convert(
        {
            "camera": {
                "target": [0, 0, 0],
                "distance": 10,
                "yaw_radians": 0,
                "pitch_radians": math.pi / 2,
                "vertical_fov_radians": math.pi / 2,
            },
            "viewportUx": {"ortho": True},
            "environmentState": {"water_y": -0.25, "water": False},
        },
        type=StageView,
    )
    monkeypatch.setattr(_stage_move, "read_stage_view", lambda _host: view)
    wall = {
        "id": "wall",
        "name": "冰屏",
        "component": "wall",
        "position": [3.25, 1.75, -2.5],
        "rotation_deg": [-2, 17, 9],
    }
    env = Environment3DDoc(
        scene_assets=(wall,),
        owned_positions={"a": (1.0, 2.0, 3.0), "b": (6.0, 3.0, 0.0)},
    )
    doc = ProjectDocument(
        fixtures=(FixtureInstance(id="a"), FixtureInstance(id="b", start_channel=2)),
        substores=ProjectSubstores(engine3d_state=env),
    )
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        host = QWidget()
        host.resize(1180, 640)
        surface = _NativeHwndSurface(host)
        surface.resize(800, 400)
        panel = Scene3DPropertiesPanel(h.ctx, host)
        panel.setGeometry(805, 0, 370, 640)
        apply_master_stylesheet(host)
        host.show()
        gui.processEvents()
        try:
            yield h, surface, panel, view
            assert not h.sent_dmx_frames()
        finally:
            panel.close()
            host.close()
            host.deleteLater()
            gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _pointer(
    surface: QWidget,
    kind: QEvent.Type,
    x: int,
    y: int,
    modifiers: Qt.KeyboardModifier = _NONE,
    button: Qt.MouseButton = _LEFT,
    *,
    other_buttons: Qt.MouseButton = Qt.MouseButton.NoButton,
) -> None:
    pos = QPointF(x, y)
    changed = Qt.MouseButton.NoButton if kind == _MOVE else button
    held = other_buttons if kind == _RELEASE else button | other_buttons
    QApplication.sendEvent(surface, QMouseEvent(kind, pos, surface.mapToGlobal(pos), changed, held, modifiers))


def _arm(panel: Scene3DPropertiesPanel) -> None:
    button = panel.findChild(QPushButton, "sceneTransformMove")
    assert button is not None
    assert button.isEnabled()
    button.click()


def test_stage_move_reveals_covered_surface_before_taking_input(stage: Stage, gui: QApplication) -> None:
    h, surface, panel, _ = stage
    panel.view_model.select_assets(("wall",))
    shelf = QWidget(surface.window())
    shelf.setObjectName("worldToolSheet")
    shelf.setGeometry(surface.window().rect())
    panel.setParent(shelf)
    panel.setGeometry(0, 40, 625, 207)
    expand = QPushButton(shelf)
    expand.setObjectName("worldSheetExpand")
    expand.setCheckable(True)
    expand.setChecked(True)

    def collapse() -> None:
        shelf.move(0, 360)
        surface.resize(800, 360)

    expand.clicked.connect(collapse)
    shelf.show()
    panel.show()
    gui.processEvents()
    _arm(panel)
    assert not expand.isChecked()
    assert surface.height() == 360
    assert surface.cursor().shape() == Qt.CursorShape.CrossCursor
    _pointer(surface, _PRESS, 400, 180)
    _pointer(surface, _RELEASE, 400, 180)
    (wall,) = h.ctx.session.document.substores.engine3d_state.scene_assets
    assert tuple(wall["position"]) == (0, 1.75, 0)
    assert surface.cursor().shape() != Qt.CursorShape.CrossCursor


def test_stage_drag_uses_selected_plane_and_commits_group_once(stage: Stage) -> None:
    h, surface, panel, view = stage
    h.ctx.selection.set_fixtures(("a", "b"))
    source = h.ctx.session.document
    _arm(panel)
    _pointer(surface, _PRESS, 380, 225)
    _pointer(surface, _MOVE, 410, 210)
    _pointer(surface, _MOVE, 430, 245)
    assert h.ctx.session.document is source
    _pointer(surface, _RELEASE, 480, 240)
    plane = msgspec.structs.replace(view, environment=msgspec.structs.replace(view.environment, water_y=2.0))
    expected = plane.project(480, 240, surface.width(), surface.height(), allow_dry=True)
    assert expected is not None
    edited = h.ctx.session.document
    owned = edited.substores.engine3d_state.owned_positions
    a, b = edited.fixtures
    assert resolve_fixture_position_m(a, owned) == pytest.approx(expected)
    assert resolve_fixture_position_m(b, owned) == pytest.approx((expected[0] + 5, 3, expected[2] - 3))
    assert edited.substores.engine3d_state.scene_assets == source.substores.engine3d_state.scene_assets
    _pointer(surface, _PRESS, 200, 100)
    _pointer(surface, _RELEASE, 300, 150)
    assert h.ctx.session.document is edited
    assert h.ctx.commands.undo() is not None
    assert h.ctx.session.document.substores == source.substores
    assert h.ctx.session.document.fixtures == source.fixtures
    assert h.ctx.commands.undo() is None
    assert h.ctx.commands.redo() is not None
    assert h.ctx.session.document.substores == edited.substores


def test_stage_perspective_drag_projects_xz_at_wall_height(stage: Stage, monkeypatch: pytest.MonkeyPatch) -> None:
    h, surface, panel, view = stage
    perspective = msgspec.structs.replace(
        view,
        camera=msgspec.structs.replace(view.camera, pitch_radians=0.72, yaw_radians=0.51),
        viewport=msgspec.structs.replace(view.viewport, ortho=False),
    )
    monkeypatch.setattr(_stage_move, "read_stage_view", lambda _host: perspective)
    panel.view_model.select_assets(("wall",))
    plane = msgspec.structs.replace(perspective, environment=msgspec.structs.replace(view.environment, water_y=1.75))
    expected = plane.project(535, 247, surface.width(), surface.height(), allow_dry=True)
    assert expected is not None
    _arm(panel)
    _pointer(surface, _PRESS, 380, 225)
    _pointer(surface, _MOVE, 495, 234)
    _pointer(surface, _RELEASE, 535, 247)
    (wall,) = h.ctx.session.document.substores.engine3d_state.scene_assets
    x, y, z = wall["position"]
    assert y == 1.75
    assert (x, z) == pytest.approx((expected[0], expected[2]), abs=0.0005)


def test_stage_wall_shift_height_and_control_yaw_are_independent_edits(stage: Stage) -> None:
    h, surface, panel, _ = stage
    panel.view_model.select_assets(("wall",))
    source = h.ctx.session.document
    (wall,) = source.substores.engine3d_state.scene_assets
    _arm(panel)
    shift = Qt.KeyboardModifier.ShiftModifier
    _pointer(surface, _PRESS, 400, 200, shift)
    _pointer(surface, _MOVE, 425, 150, shift)
    assert h.ctx.session.document is source
    _pointer(surface, _RELEASE, 444, 115, shift)
    raised = h.ctx.session.document
    (lifted,) = raised.substores.engine3d_state.scene_assets
    assert lifted == {**wall, "position": [3.25, 2.6, -2.5]}
    _arm(panel)
    ctrl = Qt.KeyboardModifier.ControlModifier
    _pointer(surface, _PRESS, 400, 200, ctrl)
    _pointer(surface, _MOVE, 430, 180, ctrl)
    assert h.ctx.session.document is raised
    _pointer(surface, _RELEASE, 448, 250, ctrl)
    turned = h.ctx.session.document
    assert turned.substores.engine3d_state.scene_assets == ({**lifted, "rotation_deg": [-2, 65, 9]},)
    assert turned.fixtures == source.fixtures
    assert h.ctx.commands.undo() is not None
    assert h.ctx.session.document.substores == raised.substores
    assert h.ctx.commands.undo() is not None
    assert h.ctx.session.document.substores == source.substores
    assert h.ctx.commands.redo() is not None
    assert h.ctx.commands.redo() is not None
    assert h.ctx.session.document.substores == turned.substores


def test_stage_right_press_cancels_even_when_left_is_released_first(stage: Stage) -> None:
    h, surface, panel, _ = stage
    panel.view_model.select_assets(("wall",))
    source = h.ctx.session.document
    _arm(panel)
    _pointer(surface, _PRESS, 400, 200)
    _pointer(surface, _MOVE, 510, 130)
    _pointer(surface, _PRESS, 510, 130, button=_RIGHT, other_buttons=_LEFT)
    _pointer(surface, _RELEASE, 510, 130, button=_LEFT, other_buttons=_RIGHT)
    assert h.ctx.session.document is source
    _pointer(surface, _RELEASE, 510, 130, button=_RIGHT)
    assert h.ctx.session.document is source
    assert h.ctx.commands.undo() is None


@pytest.mark.parametrize("reason", ["escape", "right", "surface", "panel", "selection", "document", "outside"])
def test_stage_cancel_never_commits_an_old_preview(stage: Stage, reason: str) -> None:
    h, surface, panel, _ = stage
    panel.view_model.select_assets(("wall",))
    source = h.ctx.session.document
    _arm(panel)
    _pointer(surface, _PRESS, 400, 200)
    _pointer(surface, _MOVE, 510, 130)
    assert h.ctx.session.document is source
    if reason == "escape":
        QApplication.sendEvent(surface, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, _NONE))
    elif reason == "right":
        _pointer(surface, _PRESS, 510, 130, button=_RIGHT)
        _pointer(surface, _RELEASE, 510, 130, button=_RIGHT)
    elif reason == "surface":
        surface.hide()
    elif reason == "panel":
        panel.hide()
    elif reason == "selection":
        h.ctx.selection.set_fixtures(("b",))
    elif reason == "document":
        replacement = msgspec.structs.replace(source, metadata=ProjectMetadata(name="另一个场地"))
        h.ctx.session.new_project(document=replacement)
        source = h.ctx.session.document
    elif reason == "outside":
        _pointer(surface, _RELEASE, -15, 180)
    _pointer(surface, _RELEASE, 500, 120)
    assert h.ctx.session.document is source
    assert h.ctx.commands.undo() is None
