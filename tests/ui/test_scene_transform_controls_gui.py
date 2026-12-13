"""Edit poses through the actual properties panel with an in-memory project and renderer."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPoint, QRect, QSize
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QPushButton, QScrollArea, QWidget
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import Environment3DDoc, ProjectSubstores
from wubaiji.ui.panels.scene3d.properties_panel import Scene3DPropertiesPanel
from wubaiji.ui.panels.scene3d.viewmodel import Scene3DViewModel
from wubaiji.ui.panels.scene3d.world_builder import WorldBuilder
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui
type Inspector = tuple[ScenarioHarness, Scene3DViewModel, Scene3DPropertiesPanel, QPushButton]

_POSITION = (2.123456789, 0.75, -4.234567891)
_ROTATION = (10.234567891, 15.0, -6.987654321)


@pytest.fixture
def inspector(gui: QApplication) -> Iterator[Inspector]:
    env = Environment3DDoc(owned_positions={"lamp": _POSITION}, owned_orientations={"lamp": _ROTATION})
    doc = ProjectDocument(
        fixtures=(FixtureInstance(id="lamp", def_id="p", name="舞台灯"),),
        fixture_profiles=(FixtureProfile(id="p", channels=("R",)),),
        substores=ProjectSubstores(engine3d_state=env),
    )
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        objects = Scene3DViewModel(h.ctx)
        objects.select_fixtures(("lamp",))
        host = QWidget()
        host.resize(460, 740)
        panel = Scene3DPropertiesPanel(h.ctx, host)
        panel.setGeometry(host.rect())
        apply_master_stylesheet(host)
        host.show()
        gui.processEvents()
        try:
            apply = panel.findChild(QPushButton, "sceneTransformApply")
            assert apply is not None
            scroll = panel.findChild(QScrollArea)
            if scroll is not None and scroll.isAncestorOf(apply):
                scroll.ensureWidgetVisible(apply)
            yield h, objects, panel, apply
            assert not h.sent_dmx_frames()
        finally:
            objects.dispose()
            panel.close()
            host.close()
            host.deleteLater()
            gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            gui.processEvents()


def _spin(panel: Scene3DPropertiesPanel, axis: str) -> QDoubleSpinBox:
    spin = panel.findChild(QDoubleSpinBox, "scene" + axis)
    assert spin is not None, axis
    return spin


def _editable(panel: Scene3DPropertiesPanel, *, position: bool, rotation: bool) -> None:
    for axis in "XYZ":
        assert _spin(panel, "Position" + axis).isEnabled() == position
        assert _spin(panel, "Rotation" + axis).isEnabled() == rotation


def test_apply_height_and_yaw_once_keeps_full_precision_on_unedited_axes(inspector: Inspector) -> None:
    h, _, panel, apply = inspector
    before = h.ctx.session.document
    history = h.ctx.commands.history()
    _editable(panel, position=True, rotation=True)
    apply.click()
    assert h.ctx.session.document is before
    assert h.ctx.commands.history() == history

    height, yaw = _spin(panel, "PositionY"), _spin(panel, "RotationY")
    assert (height.value(), yaw.value()) == (0.75, 15)
    height.setValue(1.375)
    yaw.setValue(-25.5)
    assert apply.isEnabled()
    assert h.ctx.session.document is before
    apply.click()
    edited = h.ctx.session.document
    env = edited.substores.engine3d_state
    assert env.owned_positions["lamp"] == (_POSITION[0], 1.375, _POSITION[2])
    assert env.owned_orientations["lamp"] == (_ROTATION[0], -25.5, _ROTATION[2])
    assert edited.fixtures[0].pos_z == 137.5
    assert len(h.ctx.commands.history()) == len(history) + 1
    apply.click()
    assert h.ctx.session.document is edited
    assert h.ctx.commands.undo() is not None
    assert h.ctx.session.document.substores.engine3d_state == before.substores.engine3d_state
    assert (height.value(), yaw.value()) == (0.75, 15)
    assert not h.ctx.session.is_dirty
    assert h.ctx.commands.redo() is not None
    assert h.ctx.session.document.substores.engine3d_state == env
    assert (height.value(), yaw.value()) == (1.375, -25.5)


def test_device_model_fill_and_empty_selection_never_reuse_a_previous_draft(
    inspector: Inspector, tmp_path: Path
) -> None:
    h, objects, panel, apply = inspector
    original = h.ctx.session.document
    _spin(panel, "PositionX").setValue(17)
    source = tmp_path / "stage.obj"
    source.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="ascii")
    model_id = objects.import_model_file(str(source))
    assert model_id
    assert not h.ctx.selection.fixture_ids
    _editable(panel, position=True, rotation=True)
    assert _spin(panel, "PositionX").value() == 0
    _spin(panel, "PositionZ").setValue(-3.25)
    _spin(panel, "RotationX").setValue(25)
    _spin(panel, "RotationZ").setValue(-10)
    apply.click()
    (model,) = h.ctx.session.document.substores.engine3d_state.scene_assets
    assert model["id"] == model_id
    assert tuple(model["position"]) == (0, 0, -3.25)
    assert tuple(model["rotation_deg"]) == (25, 0, -10)

    (key,) = WorldBuilder(h.ctx).place("fill", ((3, 2, 1),))
    _editable(panel, position=True, rotation=False)
    _spin(panel, "PositionY").setValue(0)
    apply.click()
    changed = h.ctx.session.document
    env = changed.substores.engine3d_state
    (fill,) = env.virtual_fill_points
    assert fill["id"] == key
    assert tuple(fill["position"]) == (3, 0, 1)
    assert "rotation_deg" not in fill
    assert env.scene_assets == (model,)
    assert changed.fixtures == original.fixtures
    assert env.owned_positions == {"lamp": _POSITION}
    assert env.owned_orientations == {"lamp": _ROTATION}

    objects.select_fixtures(())
    _editable(panel, position=False, rotation=False)
    assert not apply.isEnabled()
    apply.click()
    assert h.ctx.session.document is changed


def test_lock_cancels_pending_height_change_and_blocks_apply(inspector: Inspector) -> None:
    h, objects, panel, apply = inspector
    initial = h.ctx.session.document
    _spin(panel, "PositionY").setValue(8)
    assert apply.isEnabled()
    assert objects.toggle_lock("lamp")
    _editable(panel, position=False, rotation=False)
    assert not apply.isEnabled()
    apply.click()
    assert not objects.toggle_lock("lamp")
    _editable(panel, position=True, rotation=True)
    assert _spin(panel, "PositionY").value() == 0.75
    assert h.ctx.session.document is initial
    assert not h.ctx.commands.can_undo()


def test_transform_controls_fit_drawer_and_narrow_panel_without_scrolling(
    inspector: Inspector, gui: QApplication
) -> None:
    _, _, panel, apply = inspector
    controls = [_spin(panel, kind + axis) for kind in ("Position", "Rotation") for axis in "XYZ"]
    scroll = panel.findChild(QScrollArea)
    assert scroll is not None
    # Discard the fixture's initial ensureWidgetVisible adjustment before exercising either layout.
    scroll.verticalScrollBar().setValue(0)
    for size in (QSize(625, 207), QSize(370, 640), QSize(625, 207)):
        panel.window().resize(size)
        panel.resize(size)
        gui.processEvents()
        assert panel.size() == size
        assert scroll.horizontalScrollBar().maximum() == 0, size
        assert not scroll.horizontalScrollBar().isVisible()
        assert scroll.verticalScrollBar().value() == 0, size
        for widget in (*controls, apply):
            container = scroll.viewport() if scroll.isAncestorOf(widget) else panel
            bounds = QRect(widget.mapTo(container, QPoint()), widget.size())
            context = (size, widget.objectName(), bounds, container.rect())
            assert widget.isVisible(), context
            assert bounds.isValid(), context
            assert container.rect().contains(bounds), context
            hit = panel.childAt(widget.mapTo(panel, widget.rect().center()))
            assert hit is widget or (hit is not None and widget.isAncestorOf(hit)), context
