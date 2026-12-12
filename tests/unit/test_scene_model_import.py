"""Library model references use one reversible project change and no placeholder objects."""

from __future__ import annotations

from pathlib import Path

import pytest
from tests.harness import ScenarioHarness

from wubaiji.ui.panels.scene3d.viewmodel import Scene3DViewModel

pytestmark = pytest.mark.unit


def test_model_card_requires_a_path_and_invalid_files_leave_history_unchanged(tmp_path: Path) -> None:
    with ScenarioHarness(load_builtins=False) as h:
        vm = Scene3DViewModel(h.ctx)
        before = h.ctx.session.document
        assert vm.spawn_component_card("scene_model") is None
        assert vm.import_model_file("") is None
        with pytest.raises(ValueError, match="unsupported-model"):
            vm.import_model_file(str(tmp_path / "text.txt"))
        with pytest.raises(FileNotFoundError):
            vm.import_model_file(str(tmp_path / "missing.obj"))
        assert h.ctx.session.document is before
        assert not h.ctx.session.is_dirty
        assert h.ctx.commands.undo() is None
        vm.close()


def test_import_and_relink_preserve_identity_and_undo_in_single_steps(tmp_path: Path) -> None:
    with ScenarioHarness(load_builtins=False) as h:
        vm = Scene3DViewModel(h.ctx)
        session = h.ctx.session
        session.mark_saved(str(tmp_path / "show.dmxt"))
        original = session.document
        first = tmp_path / "舞台 1.OBJ"
        first.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="ascii")
        key = vm.import_model_file(str(first))
        assert key
        assert session.document.revision == original.revision + 1
        (asset,) = session.document.substores.engine3d_state.scene_assets
        assert asset["id"] == key
        assert asset["asset_path"] == first.name
        assert asset["format"] == "obj"
        assert any(row.item_id == key and row.label == first.stem for row in vm.list_hierarchy_rows())
        second = first.rename(tmp_path / "新模型.obj")
        assert vm.toggle_lock(key)
        with pytest.raises(ValueError, match="uneditable-model"):
            vm.import_model_file(str(second), replace_id=key)
        assert not vm.toggle_lock(key)
        assert vm.import_model_file(str(second), replace_id=key) == key
        (updated,) = session.document.substores.engine3d_state.scene_assets
        assert updated == {**asset, "asset_path": second.name}
        assert h.ctx.commands.undo() is not None
        assert session.document.substores.engine3d_state.scene_assets == (asset,)
        assert h.ctx.commands.undo() is not None
        assert not session.document.substores.engine3d_state.scene_assets
        assert not session.is_dirty
        assert h.ctx.commands.redo() is not None
        assert session.document.substores.engine3d_state.scene_assets == (asset,)
        assert not h.dmx.sent_frames
        vm.close()
