"""File actions must keep a dirty session alive until the user chooses to leave."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import msgspec
import pytest
from tests.harness import ScenarioHarness

from wubaiji.application.commands import SetProjectMetadataCommand

pytestmark = pytest.mark.gui


def _edit(harness: ScenarioHarness, name: str) -> None:
    ctx = harness.ctx
    ctx.commands.execute(
        SetProjectMetadataCommand(metadata=msgspec.structs.replace(ctx.session.document.metadata, name=name))
    )
    assert ctx.session.is_dirty


def test_cancel_preserves_document_undo_and_runtime(gui: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    from wubaiji.ui.shell.main_window import MainWindow

    buttons = QMessageBox.StandardButton
    with ScenarioHarness() as h:
        session = h.ctx.session
        target = tmp_path / "other.dmxt"
        session.save_as(target)
        _edit(h, "保留修改")
        edited = session.document
        win = MainWindow(h.ctx)
        try:
            monkeypatch.setattr(QMessageBox, "warning", lambda *_: buttons.Cancel)
            win._action_file_new()
            assert not win._open_project_path(target)
            assert not win.close()
            assert win.runtime_driver.is_running
            assert session.document is edited
            assert session.is_dirty
            assert h.ctx.commands.can_undo()
            assert h.ctx.commands.undo() is not None
            assert not session.is_dirty
            assert h.ctx.commands.redo() is not None
            monkeypatch.setattr(QMessageBox, "warning", lambda *_: buttons.Discard)
            assert not win._open_project_path(tmp_path / "missing.dmxt")
            assert session.is_dirty
            assert h.ctx.commands.can_undo()
            assert win._open_project_path(target)
            assert not session.is_dirty
            assert not h.ctx.commands.can_undo()
            assert session.document.metadata.name != "保留修改"
        finally:
            win.shutdown()
            win.close()


def test_save_before_leaving_handles_cancel_failure_and_retry(
    gui: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from wubaiji.ui.shell.main_window import MainWindow

    buttons = QMessageBox.StandardButton
    errors: list[str] = []
    target = tmp_path / "新工程.dmxt"
    blocked = tmp_path / "blocked"
    blocked.write_bytes(b"occupied")
    paths = iter(("", str(blocked / "file.dmxt"), str(target)))
    monkeypatch.setattr(QMessageBox, "warning", lambda *_: buttons.Save)
    monkeypatch.setattr(QMessageBox, "critical", lambda _parent, _title, message: errors.append(message))
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (next(paths), ""))
    with ScenarioHarness() as h:
        session = h.ctx.session
        _edit(h, "未命名修改")
        edited = session.document
        win = MainWindow(h.ctx)
        try:
            win._action_file_new()
            assert session.document is edited
            assert not errors
            assert not win.close()
            assert len(errors) == 1
            assert session.document is edited
            assert session.is_dirty
            assert h.ctx.commands.can_undo()
            win._action_file_new()
            assert not session.is_dirty
            assert not session.file_path
            session.open_file(target)
            assert session.document.metadata.name == "未命名修改"
            _edit(h, "覆盖保存")
            assert win.close()
            assert not win.runtime_driver.is_running
            assert not session.is_dirty
            session.open_file(target)
            assert session.document.metadata.name == "覆盖保存"
        finally:
            win.shutdown()
            win.close()


def test_import_only_source_suggests_dmxt_and_ignores_nested_open(
    gui: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from PySide6.QtWidgets import QFileDialog, QMessageBox

    from wubaiji.ui.shell.main_window import MainWindow

    source = tmp_path / "导入.depence"
    source.write_bytes(b"<Project/>")
    output = source.with_suffix(".dmxt")
    buttons = QMessageBox.StandardButton
    with ScenarioHarness() as h:
        session = h.ctx.session
        session.open_file(source)
        _edit(h, "修改后的工程")
        win = MainWindow(h.ctx)

        def choose_save(*_args: object) -> QMessageBox.StandardButton:
            monkeypatch.setattr(QMessageBox, "warning", lambda *_: buttons.Discard)
            assert not win._open_project_path(source)
            return buttons.Save

        try:
            monkeypatch.setattr(QMessageBox, "warning", choose_save)
            monkeypatch.setattr(QMessageBox, "critical", lambda *_: pytest.fail("Unexpected save error"))
            monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda _parent, _title, path, _filter: (path, ""))
            win._action_file_new()
            assert source.read_bytes() == b"<Project/>"
            assert not session.file_path
            session.open_file(output)
            assert session.document.metadata.name == "修改后的工程"
        finally:
            win.shutdown()
            win.close()
