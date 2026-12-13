"""The stage tree publishes one unambiguous editing target without rebuilding on selection."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QApplication, QPushButton, QTreeWidgetItem
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureInstance
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import Environment3DDoc, ProjectSubstores
from wubaiji.ui.panels.scene3d.objects_panel import Scene3DObjectsPanel
from wubaiji.ui.panels.scene3d.viewmodel import Scene3DObjectRow, Scene3DViewModel

pytestmark = pytest.mark.gui
type Scene = tuple[ScenarioHarness, Scene3DObjectsPanel, Scene3DViewModel]


@pytest.fixture
def scene(gui: QApplication) -> Iterator[Scene]:
    env = Environment3DDoc(
        scene_assets=(
            {"id": "screen", "component": "wall", "name": "冰屏", "position": [1, 2, 3]},
            {"id": "stage", "component": "scene_model", "name": "舞台模型", "position": [4, 5, 6]},
        ),
        virtual_fill_points=({"id": "fill", "name": "侧光", "position": [-1, 0, 3]},),
    )
    doc = ProjectDocument(
        fixtures=tuple(FixtureInstance(id=f"fx{i}", name=f"喷头 {i}") for i in range(128)),
        substores=ProjectSubstores(engine3d_state=env),
    )
    with ScenarioHarness(initial_document=doc, load_builtins=False) as h:
        panel = Scene3DObjectsPanel(h.ctx)
        inspector = Scene3DViewModel(h.ctx)
        panel.resize(440, 360)
        panel.show()
        gui.processEvents()
        try:
            yield h, panel, inspector
            assert not h.sent_dmx_frames()
        finally:
            inspector.close()
            panel.close()
            panel.deleteLater()
            gui.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _node(panel: Scene3DObjectsPanel, label: str) -> QTreeWidgetItem:
    (node,) = panel.tree.findItems(label, Qt.MatchFlag.MatchExactly)
    return node


def _button(panel: Scene3DObjectsPanel, name: str) -> QPushButton:
    btn = panel.findChild(QPushButton, name)
    assert btn is not None
    return btn


def test_scene_tree_switches_target_without_rebuilding(scene: Scene, monkeypatch: pytest.MonkeyPatch) -> None:
    h, panel, inspector = scene
    tree = panel.tree
    source = h.ctx.session.document
    delete = _button(panel, "scene3dDeleteFixtures")
    relink = _button(panel, "scene3dRelinkModel")
    jet = _node(panel, "喷头 0")
    scans = 0
    hierarchy = panel.view_model.list_hierarchy_rows

    def counted(query: str = "", *, category: str = "all") -> tuple[Scene3DObjectRow, ...]:
        nonlocal scans
        scans += 1
        return hierarchy(query, category=category)

    monkeypatch.setattr(panel.view_model, "list_hierarchy_rows", counted)
    for label, target in (("冰屏", "screen"), ("舞台模型", "stage"), ("侧光", "fill")):
        tree.setCurrentItem(jet)
        assert inspector.selected_fixture_ids() == ("fx0",)
        assert delete.isEnabled()
        tree.setCurrentItem(_node(panel, label))
        assert inspector.selected_asset_ids() == (target,)
        assert not h.ctx.selection.fixture_ids
        pose = inspector.active_transform()
        assert pose is not None
        assert pose.fixture_id == target
        assert relink.isVisible() == (target == "stage")
        assert not delete.isEnabled()
        delete.click()
        assert panel.view_model.delete_selected_fixtures() == 0
    tree.setCurrentItem(jet)
    tree.setCurrentItem(_node(panel, "天气与大气"))
    assert inspector.active_item_id == "env:weather"
    assert not delete.isEnabled()
    assert inspector.active_transform() is None
    tree.setCurrentItem(jet)
    tree.clearSelection()
    assert not delete.isEnabled()
    assert not h.ctx.selection.fixture_ids
    inspector.select_assets(("stage",))
    assert tree.selectedItems() == [_node(panel, "舞台模型")]
    tree.clearSelection()
    assert not inspector.selected_asset_ids()
    assert relink.isHidden()
    assert not scans
    assert _node(panel, "喷头 0") is jet
    assert h.ctx.session.document is source


def test_scene_tree_flags_keep_live_rows_and_protect_locked_members(scene: Scene, gui: QApplication) -> None:
    h, panel, inspector = scene
    tree = panel.tree
    source = h.ctx.session.document
    model = _node(panel, "舞台模型")
    tree.setCurrentItem(model)
    tree.scrollToItem(model)
    gui.processEvents()
    offset = tree.verticalScrollBar().value()
    assert offset > 0
    visible = model.icon(2).cacheKey()
    tree.itemClicked.emit(model, 2)
    assert model.icon(2).cacheKey() != visible
    tree.itemClicked.emit(model, 3)
    gui.processEvents()
    assert tree.verticalScrollBar().value() == offset
    assert _node(panel, "舞台模型") is model
    assert not _button(panel, "scene3dRelinkModel").isEnabled()
    assert not inspector.update_selected_transform(1, 2, 3)
    tree.itemClicked.emit(model, 3)
    assert _button(panel, "scene3dRelinkModel").isEnabled()
    inspector.select_fixtures(("fx1", "fx2"))
    delete = _button(panel, "scene3dDeleteFixtures")
    assert delete.isEnabled()
    assert len(tree.selectedItems()) == 2
    jet = _node(panel, "喷头 1")
    tree.itemClicked.emit(jet, 3)
    assert not delete.isEnabled()
    delete.click()
    assert inspector.delete_selected_fixtures() == 0
    assert h.ctx.session.document is source
    tree.itemClicked.emit(jet, 3)
    assert delete.isEnabled()
    delete.click()
    assert len(h.ctx.session.document.fixtures) == 126
    assert h.ctx.commands.undo() is not None
    assert h.ctx.session.document.fixtures == source.fixtures
