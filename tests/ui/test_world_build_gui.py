"""Isolated Windows input dispatch, stage drafts and project mutations."""

from __future__ import annotations

import math
from collections.abc import Iterator
from itertools import combinations

import msgspec
import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent
from PySide6.QtWidgets import QApplication, QComboBox, QDoubleSpinBox, QPlainTextEdit, QPushButton, QSpinBox, QWidget
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.world_pick import StageView
from wubaiji.ui.shell import _world_build
from wubaiji.ui.shell._dx12_viewport_helpers import _NativeHwndSurface
from wubaiji.ui.shell._world_build import WorldBuild
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui
type Stage = tuple[ScenarioHarness, _NativeHwndSurface, WorldBuild]
_LEFT = Qt.MouseButton.LeftButton
_RIGHT = Qt.MouseButton.RightButton
_MIDDLE = Qt.MouseButton.MiddleButton
_NONE = Qt.KeyboardModifier.NoModifier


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
            "environmentState": {"water_y": 0.25, "water": True},
        },
        type=StageView,
    )
    monkeypatch.setattr(_world_build, "world_position", lambda _host, *args: view.project(*args))
    monkeypatch.setattr(_world_build, "read_stage_view", lambda _host: view)
    profile = FixtureProfile(id="led", name="LED", channel_count=3)
    with ScenarioHarness(initial_document=ProjectDocument(fixture_profiles=(profile,))) as harness:
        host = QWidget()
        host.resize(800, 530)
        surface = _NativeHwndSurface(host)
        surface.resize(800, 400)
        bar = WorldBuild(harness.ctx, surface, host)
        bar.move(25, 410)
        apply_master_stylesheet(host)
        host.show()
        gui.processEvents()
        try:
            yield harness, surface, bar
        finally:
            bar.cancel()
            host.close()
            host.deleteLater()
            gui.processEvents()


def _button(bar: WorldBuild, name: str) -> QPushButton:
    button = bar.findChild(QPushButton, f"worldBuild_{name}")
    assert button is not None
    return button


def _mouse(surface: QWidget, x: int, y: int, button: Qt.MouseButton = _LEFT) -> None:
    pos = QPointF(x, y)
    actions = (
        ((QEvent.Type.MouseButtonPress, button), (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton))
        if button
        else ((QEvent.Type.MouseMove, button),)
    )
    for kind, held in actions:
        event = QMouseEvent(kind, pos, surface.mapToGlobal(pos), button, held, _NONE)
        QApplication.sendEvent(surface, event)


def test_free_repeated_camera_input_and_cancel(stage: Stage) -> None:
    h, surface, bar = stage
    packets: list[object] = []
    events: list[str] = []
    surface.input_emitted.connect(packets.append)
    bar.cancelled.connect(lambda: events.append("cancel"))
    assert not bar.isVisible()
    bar.begin("wall")
    assert bar.isVisible()
    assert bar.width() <= 760
    assert bar.height() <= 98
    assert bar.mode == "free"
    _mouse(surface, 400, 200)
    _mouse(surface, 407, 202)
    rows = h.ctx.session.document.substores.engine3d_state.scene_assets
    assert len(rows) == 2
    assert rows[0]["position"] == pytest.approx([0, 0.25, 0])
    assert rows[1]["position"] == pytest.approx([0.35, 0.25, 0.1])
    assert not packets
    _mouse(surface, 400, 200, _MIDDLE)
    pos = QPointF(300, 200)
    wheel = QWheelEvent(
        pos,
        surface.mapToGlobal(pos),
        QPoint(),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        _NONE,
        Qt.ScrollPhase.ScrollUpdate,
        False,
    )
    QApplication.sendEvent(surface, wheel)
    assert len(packets) == 3
    _mouse(surface, 400, 200, _RIGHT)
    assert not bar.active
    assert events == ["cancel"]
    assert len(packets) == 3
    _mouse(surface, 400, 200)
    assert len(packets) == 5
    assert h.ctx.commands.undo() is not None
    assert len(h.ctx.session.document.substores.engine3d_state.scene_assets) == 1


@pytest.mark.parametrize(("mode", "expected"), [("line", 5), ("ring", 5), ("arc", 5), ("curve", 5), ("mirror", 2)])
def test_draft_commit_then_one_undo(stage: Stage, mode: str, expected: int) -> None:
    h, surface, bar = stage
    before = h.ctx.session.document
    bar.begin("wall")
    _button(bar, mode).click()
    spin = bar.findChild(QSpinBox)
    assert spin is not None
    spin.setValue(5)
    apply = _button(bar, "apply")
    _mouse(surface, 400, 200)
    _mouse(surface, 540, 210, Qt.MouseButton.NoButton)
    assert not apply.isEnabled()
    _mouse(surface, 540, 210)
    if mode in ("arc", "curve"):
        assert not apply.isEnabled()
        _mouse(surface, 600, 120)
    assert h.ctx.session.document is before
    assert apply.isEnabled()
    assert bar.grab().width() > 0
    apply.click()
    assert not apply.isEnabled()
    assert len(h.ctx.session.document.substores.engine3d_state.scene_assets) == expected
    assert bar.active
    assert h.ctx.commands.undo() is not None
    assert not bar.active
    assert not h.ctx.session.document.substores.engine3d_state.scene_assets


def _key(surface: QWidget, key: Qt.Key) -> None:
    QApplication.sendEvent(surface, QKeyEvent(QEvent.Type.KeyPress, key, _NONE))


def test_curve_backspace_then_enter_places_only_the_revised_draft(stage: Stage) -> None:
    h, surface, bar = stage
    before = h.ctx.session.document
    bar.begin("fixture:led")
    _button(bar, "curve").click()
    apply = _button(bar, "apply")
    for x, y in ((200, 200), (400, 70), (600, 220)):
        _mouse(surface, x, y)
    assert apply.isEnabled()
    _key(surface, Qt.Key.Key_Backspace)
    _key(surface, Qt.Key.Key_Return)
    assert not apply.isEnabled()
    assert h.ctx.session.document is before
    _mouse(surface, 540, 240)
    _button(bar, "reverse").click()
    _key(surface, Qt.Key.Key_Return)
    doc = h.ctx.session.document
    coords = doc.substores.engine3d_state.owned_positions
    assert len(doc.fixtures) == 8
    assert coords[doc.fixtures[0].id] == pytest.approx((7, 0.25, 2))
    assert coords[doc.fixtures[-1].id] == pytest.approx((-10, 0.25, 0))
    assert [f.start_channel for f in doc.fixtures] == list(range(1, 25, 3))
    assert not apply.isEnabled()
    assert h.ctx.commands.undo() is not None
    assert not h.ctx.session.document.fixtures
    assert not h.sent_dmx_frames()


@pytest.mark.parametrize(("mode", "count"), [("line", 6), ("ring", 31)])
def test_control_spacing_updates_without_arming_rejected_drafts(stage: Stage, mode: str, count: int) -> None:
    h, surface, bar = stage
    bar.begin("wall")
    _button(bar, mode).click()
    measure = bar.findChild(QComboBox, "worldBuild_measure")
    pitch = bar.findChild(QDoubleSpinBox, "worldBuild_spacing")
    assert measure is not None
    assert pitch is not None
    measure.setCurrentIndex(1)
    _mouse(surface, 400, 200)
    _mouse(surface, 600, 200)
    pitch.setValue(0.01)
    assert not _button(bar, "apply").isEnabled()
    _key(surface, Qt.Key.Key_Return)
    assert not h.ctx.commands.can_undo()
    pitch.setValue(2.0)
    _button(bar, "reverse").click()
    apply = _button(bar, "apply")
    assert str(count) in apply.text()
    apply.click()
    rows = h.ctx.session.document.substores.engine3d_state.scene_assets
    assert len(rows) == count
    assert rows[0]["position"] == pytest.approx((10, 0.25, 0))
    if mode == "line":
        assert rows[1]["position"] == pytest.approx((8, 0.25, 0))
        assert rows[-1]["position"] == pytest.approx((0, 0.25, 0))
    else:
        assert rows[1]["position"][2] < 0
        assert rows[-1]["position"][2] > 0


def test_bad_adjustment_and_reset_cannot_commit_an_older_draft(stage: Stage) -> None:
    h, surface, bar = stage
    before = h.ctx.session.document
    bar.begin("fixture:led")
    _button(bar, "line").click()
    apply = _button(bar, "apply")
    _mouse(surface, 300, 120)
    _mouse(surface, 530, 220)
    assert apply.isEnabled()
    _mouse(surface, 300, 120)
    assert not apply.isEnabled()
    _key(surface, Qt.Key.Key_Return)
    _mouse(surface, 560, 220)
    assert apply.isEnabled()
    _button(bar, "reset").click()
    assert not apply.isEnabled()
    _mouse(surface, 460, 210)
    assert not apply.isEnabled()
    _key(surface, Qt.Key.Key_Escape)
    assert not bar.active
    assert h.ctx.session.document is before
    assert not h.ctx.commands.can_undo()


def _assert_children_fit(widget: QWidget) -> None:
    children = widget.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
    visible = [item for item in children if item.isVisible()]
    for child in visible:
        assert widget.rect().contains(child.geometry()), (child.objectName(), child.geometry(), widget.size())
    for a, b in combinations(visible, 2):
        assert not a.geometry().intersects(b.geometry()), (a.objectName(), b.objectName(), widget.size())


@pytest.mark.parametrize("tool", ["fixture:led", "brush:village", "brush:tree"])
def test_stage_strip_fits_narrow_and_full_screens(stage: Stage, tool: str) -> None:
    _, surface, bar = stage
    bar.begin(tool)
    if tool == "fixture:led":
        _button(bar, "curve").click()
        measure = bar.findChild(QComboBox, "worldBuild_measure")
        assert measure is not None
        measure.setCurrentIndex(1)
        for pos in ((100, 240), (400, 110), (650, 250)):
            _mouse(surface, *pos)
    for width in (750, 680, 636, 635, 525, 524, 495, 414, 413, 398, 397, 375, 340, 296, 750):
        bar.resize(width, 94)
        QApplication.processEvents()
        assert bar.width() == width
        _assert_children_fit(bar)
        for item in bar.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
            if item.isVisible():
                _assert_children_fit(item)
        if tool == "fixture:led":
            assert _button(bar, "apply").isEnabled()
            picker = bar.findChild(QComboBox, "worldBuild_mode")
            assert picker
            assert picker.isVisible() != _button(bar, "curve").isVisible()
            assert picker.currentData() == "curve"


def test_compact_selector_preserves_the_current_tool_and_draft_across_resize(stage: Stage) -> None:
    h, surface, bar = stage
    bar.resize(380, 94)
    bar.begin("fixture:led")
    picker = bar.findChild(QComboBox, "worldBuild_mode")
    assert picker is not None
    assert picker.isVisible()
    picker.activated.emit(picker.findData("line"))
    assert bar.mode == "line"
    _mouse(surface, 120, 170)
    _mouse(surface, 510, 190)
    bar.resize(750, 94)
    QApplication.processEvents()
    assert _button(bar, "line").isChecked()
    assert _button(bar, "apply").isEnabled()
    bar.resize(380, 94)
    QApplication.processEvents()
    picker.activated.emit(picker.findData("ring"))
    assert bar.mode == "ring"
    assert not _button(bar, "apply").isEnabled()
    _key(surface, Qt.Key.Key_Return)
    assert not h.ctx.session.document.fixtures


def test_coordinates_grid_project_change_and_escape(stage: Stage) -> None:
    h, surface, bar = stage
    bar.begin("fixture:led")
    _button(bar, "points").click()
    coordinates = bar.findChild(QPlainTextEdit)
    assert coordinates is not None
    apply = _button(bar, "apply")
    coordinates.setPlainText("0 1\n1,,2")
    assert not apply.isEnabled()
    coordinates.setPlainText("0.12 1\n2 0.25 3")
    grid = bar.findChild(QComboBox, "worldBuild_grid")
    assert grid is not None
    grid.setCurrentIndex(grid.findData(1.0))
    assert apply.isEnabled()
    apply.click()
    doc = h.ctx.session.document
    env = doc.substores.engine3d_state
    assert tuple(env.owned_positions.values()) == ((0.0, env.water_y, 1.0), (2.0, 0.25, 3.0))
    coordinates.setPlainText("3 4")
    assert apply.isEnabled()
    h.ctx.session.new_project()
    assert not bar.active
    apply.click()
    assert not h.ctx.session.document.fixtures
    bar.begin("wall")
    QApplication.sendEvent(surface, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, _NONE))
    assert not bar.isVisible()


def test_landscape_commit_preview_and_cancel_are_one_gesture(stage: Stage) -> None:
    from unittest.mock import patch

    from PySide6.QtWidgets import QCheckBox

    from wubaiji.ui.shell import _world_brush

    harness, surface, bar = stage
    ctx = harness.ctx
    original = ctx.session.document
    bar.begin("brush:village")
    reserve = bar.findChild(QComboBox, "brush_reserve")
    auto = bar.findChild(QCheckBox, "brushAuto")
    confirm = bar.findChild(QPushButton, "brush_apply")
    assert reserve is not None
    assert auto is not None
    assert confirm is not None
    with patch.object(_world_brush, "read_stage_view", _world_build.read_stage_view):
        _mouse(surface, 400, 200)
        assert ctx.session.document is original
        reserve.setCurrentIndex(0)
        auto.setChecked(False)
        _mouse(surface, 400, 200)
        assert confirm.isEnabled()
        assert ctx.session.document is original
        _mouse(surface, 400, 200, _RIGHT)
        assert not bar.active
        assert ctx.session.document is original
        bar.begin("brush:village")
        _mouse(surface, 400, 200)
        confirm.click()
        assert len(ctx.session.document.substores.engine3d_state.scene_assets) == 14
        assert ctx.commands.undo() is not None
        assert not ctx.session.document.substores.engine3d_state.scene_assets
        assert not bar.active
        assert not harness.sent_dmx_frames()


def test_brush_interpolation_and_switch_back_to_free_placement(stage: Stage) -> None:
    from unittest.mock import patch

    from wubaiji.ui.shell import _world_brush

    harness, surface, bar = stage
    bar.begin("brush:land")
    reserve = bar.findChild(QComboBox, "brush_reserve")
    assert reserve is not None
    reserve.setCurrentIndex(0)
    with patch.object(_world_brush, "read_stage_view", _world_build.read_stage_view):
        for kind, x, buttons in (
            (QEvent.Type.MouseButtonPress, 130, _LEFT),
            (QEvent.Type.MouseButtonRelease, 670, Qt.MouseButton.NoButton),
        ):
            pt = QPointF(x, 200)
            QApplication.sendEvent(surface, QMouseEvent(kind, pt, surface.mapToGlobal(pt), _LEFT, buttons, _NONE))
    doc = harness.ctx.session.document
    assert len(doc.substores.engine3d_state.scene_assets) >= 5
    assert doc.patch_rev == 0
    bar.begin("wall")
    assert bar.mode == "free"
    _mouse(surface, 400, 200)
    assert harness.ctx.session.document.substores.engine3d_state.scene_assets[-1]["component"] == "wall"
