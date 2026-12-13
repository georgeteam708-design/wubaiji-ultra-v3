"""The stage picker owns no data and only confirmed choices modify the active project."""

from __future__ import annotations

from pathlib import Path

import msgspec
import pytest
from PySide6.QtWidgets import QApplication
from tests.harness import ScenarioHarness
from tests.ui.test_stage_world import _finish_preview
from tests.ui.test_stage_world import stage as stage
from tests.ui.test_world_import import _wait

from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.scene_snapshot import import_model
from wubaiji.infrastructure.world_environments import WORLDS
from wubaiji.infrastructure.world_maps import with_world, world_key
from wubaiji.ui.shell import _world_import as picker
from wubaiji.ui.shell._world_import import WorldImport
from wubaiji.ui.shell.main_window import MainWindow

pytestmark = pytest.mark.gui
type Stage = tuple[ScenarioHarness, MainWindow]


@pytest.fixture
def model(stage: Stage, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    harness, window = stage
    monkeypatch.setattr(picker, "_home", lambda: tmp_path)
    old, new = tmp_path / "旧物件.obj", tmp_path / "自建码头.obj"
    for path in (old, new):
        path.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="ascii")
    base = with_world(ProjectDocument(), WORLDS[1].key)
    source = import_model(base, source=str(old), project_file=None, identity="existing", position=(7, 0, 2))
    harness.ctx.session.new_project(document=source)
    window.world.enter()
    window.show()
    _finish_preview(window)
    assert isinstance(window.world.importer, WorldImport)
    assert window.world.importer.isHidden()
    return new


def _free(window: MainWindow) -> WorldImport:
    world = window.world
    world.open_home()
    _finish_preview(window)
    assert world.home.key == WORLDS[1].key
    world.home.free.click()
    assert world.home.key == ""
    assert world.importer.isHidden()
    world.home.free.click()
    QApplication.processEvents()
    assert world.importer.isVisible()
    assert world.importer.parentWidget() is world
    assert world.importer.window() is window
    assert not world.view.isEnabled()
    assert not world.home.isEnabled()
    assert world.rect().contains(world.importer.geometry())
    return world.importer


def _confirm(panel: WorldImport, path: Path) -> None:
    panel._path.setText(str(path))
    panel._go.click()
    _wait(lambda: panel._token is None)
    assert panel._confirm.isEnabled()
    panel._confirm.click()
    _wait(lambda: panel._token is None)
    assert panel.isHidden()


@pytest.mark.parametrize("free_world", [True, False])
def test_one_action_imports_and_undo_restores_the_whole_stage(stage: Stage, model: Path, free_world: bool) -> None:
    harness, window = stage
    world, session = window.world, harness.ctx.session
    original = session.document
    if free_world:
        panel = _free(window)
    else:
        world._select("scene_model")
        panel = world.importer
        assert panel.isVisible()
    assert session.document is original
    assert not harness.ctx.commands.can_undo()
    _confirm(panel, model)
    _finish_preview(window)
    changed = session.document
    assert world.active
    assert world.palette_bar.isVisible()
    assert world.home.isHidden()
    assert not world.orbit.active
    assert world.view.isEnabled()
    assert session.is_dirty
    assert world_key(changed) == ("" if free_world else world_key(original))
    assets = changed.substores.engine3d_state.scene_assets
    assert assets[:-1] == original.substores.engine3d_state.scene_assets
    assert assets[-1]["asset_path"] == model.resolve().as_posix()
    assert assets[-1]["component"] == "scene_model"
    assert changed.fixtures == original.fixtures
    world.top_keys["undo"].click()
    _finish_preview(window)
    assert session.document == msgspec.structs.replace(original, revision=session.document.revision)
    assert not harness.ctx.commands.can_undo()
    assert not session.is_dirty
    world.top_keys["redo"].click()
    _finish_preview(window)
    assert session.document == msgspec.structs.replace(changed, revision=session.document.revision)
    assert not harness.sent_dmx_frames()


def test_back_or_cancel_restores_free_preview_without_mutation(stage: Stage, model: Path) -> None:
    harness, window = stage
    world = window.world
    source = harness.ctx.session.document
    panel = _free(window)
    world.escape()
    assert panel.isHidden()
    assert world.home.isVisible()
    assert world.home.key == ""
    assert world.home.isEnabled()
    assert world.view.isEnabled()
    assert world.active
    assert world.orbit.active
    world.home.free.click()
    assert panel.isVisible()
    panel._cancel.click()
    assert panel.isHidden()
    assert world.home.isVisible()
    assert world.home.key == ""
    world._import_model(str(model))
    assert harness.ctx.session.document is source
    assert not harness.ctx.commands.can_undo()
    assert not harness.ctx.session.is_dirty
    assert not harness.sent_dmx_frames()


def test_file_disappearing_before_stage_commit_keeps_existing_scenery(stage: Stage, model: Path) -> None:
    harness, window = stage
    original = harness.ctx.session.document
    panel = _free(window)
    panel.chosen.emit(str(model.with_name("已移动.obj")))
    assert panel.isHidden()
    assert window.world.home.isVisible()
    assert window.world.home.isEnabled()
    assert harness.ctx.session.document is original
    assert not harness.ctx.commands.can_undo()
    assert not harness.ctx.session.is_dirty
    assert not harness.sent_dmx_frames()


def test_stale_choice_cannot_modify_another_project_or_the_same_project_after_leave(stage: Stage, model: Path) -> None:
    harness, window = stage
    world, session = window.world, harness.ctx.session
    panel = _free(window)
    replacement = session.new_project("替换后的工程")
    panel.chosen.emit(str(model))
    _finish_preview(window)
    assert session.document is replacement
    assert not session.is_dirty
    assert not harness.ctx.commands.can_undo()
    world.leave()
    assert panel.isHidden()
    world.enter()
    world._open_import()
    assert panel.isVisible()
    world.leave()
    assert panel.isHidden()
    panel.chosen.emit(str(model))
    _finish_preview(window)
    assert session.document is replacement
    assert not session.is_dirty
    assert not harness.ctx.commands.can_undo()
    assert not harness.sent_dmx_frames()
