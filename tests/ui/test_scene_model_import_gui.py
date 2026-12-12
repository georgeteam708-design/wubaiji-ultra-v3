"""Model references from the scene library and the existing objects panel."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QPushButton, QTabWidget, QWidget
from tests.harness import ScenarioHarness

from wubaiji.ui.panels.scene3d.library_panel import Scene3DLibraryPanel
from wubaiji.ui.panels.scene3d.objects_panel import Scene3DObjectsPanel

pytestmark = pytest.mark.gui


def _child[T: QWidget](parent: QWidget, cls: type[T], name: str = "") -> T:
    child = parent.findChild(cls, name) if name else parent.findChild(cls)
    assert child is not None
    return child


@pytest.fixture
def library(
    gui: QApplication, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[tuple[ScenarioHarness, Scene3DLibraryPanel]]:
    original_open = QFileDialog.open

    def open_picker(dialog: QFileDialog) -> None:
        dialog.setOption(QFileDialog.Option.DontUseNativeDialog)
        dialog.setDirectory(str(tmp_path))
        original_open(dialog)

    monkeypatch.setattr(QFileDialog, "open", open_picker)
    with ScenarioHarness(load_builtins=False) as h:
        h.ctx.session.mark_saved(str(tmp_path / "show.dmxt"))
        panel = Scene3DLibraryPanel(h.ctx)
        panel.resize(760, 480)
        panel.show()
        _child(panel, QTabWidget).setCurrentIndex(1)
        gui.processEvents()
        try:
            yield h, panel
        finally:
            panel.close()
            panel.deleteLater()
            gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _choose(panel: Scene3DLibraryPanel, *, double_click: bool = False) -> QFileDialog:
    cards = panel.component_list
    item = next(
        cards.item(i) for i in range(cards.count()) if cards.item(i).data(Qt.ItemDataRole.UserRole) == "scene_model"
    )
    cards.setCurrentItem(item)
    if double_click:
        cards.itemDoubleClicked.emit(item)
    else:
        _child(panel, QPushButton, "scene3dPlaceSelected").click()
    dialog = _child(panel, QFileDialog, "sceneModelPicker")
    assert dialog.isVisible()
    assert dialog.fileMode() == QFileDialog.FileMode.ExistingFile
    return dialog


def test_card_import_relink_and_undo(
    library: tuple[ScenarioHarness, Scene3DLibraryPanel], gui: QApplication, tmp_path: Path
) -> None:
    h, panel = library
    source = tmp_path / "演出.obj"
    source.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="ascii")
    objects = Scene3DObjectsPanel(h.ctx)
    objects.show()
    try:
        picker = _choose(panel, double_click=True)
        picker.selectFile(str(source))
        picker.accept()
        gui.processEvents()
        status = _child(panel, QLabel, "sceneModelStatus")
        assert status.isVisible()
        assert source.name in status.text()
        (asset,) = h.ctx.session.document.substores.engine3d_state.scene_assets
        assert asset["asset_path"] == source.name
        tree = objects.tree
        (node,) = tree.findItems(source.stem, Qt.MatchFlag.MatchExactly)
        tree.setCurrentItem(node)
        relink = _child(objects, QPushButton, "scene3dRelinkModel")
        assert relink.isVisible()
        target = source.rename(tmp_path / "renamed.obj")
        relink.click()
        picker = _child(objects, QFileDialog, "sceneModelPicker")
        picker.selectFile(str(target))
        picker.accept()
        gui.processEvents()
        (updated,) = h.ctx.session.document.substores.engine3d_state.scene_assets
        assert updated == {**asset, "asset_path": target.name}
        assert h.ctx.commands.undo() is not None
        assert h.ctx.session.document.substores.engine3d_state.scene_assets == (asset,)
        assert h.ctx.commands.undo() is not None
        assert not h.ctx.session.document.substores.engine3d_state.scene_assets
        assert status.isHidden()
        assert relink.isHidden()
    finally:
        objects.close()
        objects.deleteLater()


def test_cancel_and_failed_import_are_non_mutating(
    library: tuple[ScenarioHarness, Scene3DLibraryPanel], gui: QApplication, tmp_path: Path
) -> None:
    h, panel = library
    before = h.ctx.session.document
    status = _child(panel, QLabel, "sceneModelStatus")
    _choose(panel).reject()
    gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert status.isHidden()
    assert h.ctx.session.document is before
    source = tmp_path / "removed.obj"
    source.touch()
    picker = _choose(panel)
    picker.selectFile(str(source))
    source.unlink()
    # Simulate a file removed after the OS validated the selection.
    picker.done(QFileDialog.DialogCode.Accepted.value)
    gui.processEvents()
    assert status.isVisible()
    assert "导入失败" in status.text()
    assert h.ctx.session.document is before
    assert not h.ctx.session.is_dirty
    assert h.ctx.commands.undo() is None


def test_pending_chooser_is_rejected_on_project_change_and_close(
    library: tuple[ScenarioHarness, Scene3DLibraryPanel], gui: QApplication
) -> None:
    h, panel = library
    picker = _choose(panel)
    h.ctx.session.new_project()
    assert not picker.isVisible()
    gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    before = h.ctx.session.document
    picker = _choose(panel)
    assert panel.close()
    assert not picker.isVisible()
    assert h.ctx.session.document is before
    assert not h.ctx.session.is_dirty


def test_repeated_placement_keeps_card_and_recomputes_address(
    library: tuple[ScenarioHarness, Scene3DLibraryPanel],
) -> None:
    h, panel = library
    place = _child(panel, QPushButton, "scene3dPlaceSelected")
    cards = panel.component_list
    wall = next(cards.item(i) for i in range(cards.count()) if cards.item(i).data(Qt.ItemDataRole.UserRole) == "wall")
    cards.setCurrentItem(wall)
    place.click()
    place.click()
    assets = h.ctx.session.document.substores.engine3d_state.scene_assets
    assert [asset["component"] for asset in assets] == ["wall", "wall"]
    _child(panel, QTabWidget).setCurrentIndex(0)
    devices = panel.device_list
    devices.setCurrentRow(1)
    profile_id = devices.currentItem().data(Qt.ItemDataRole.UserRole)
    place.click()
    place.click()
    first, second = h.ctx.session.document.fixtures
    assert first.def_id == second.def_id == profile_id
    profile = h.ctx.session.document.get_fixture_profile(first.def_id)
    assert profile is not None
    assert second.start_channel == first.start_channel + profile.effective_channel_count()
