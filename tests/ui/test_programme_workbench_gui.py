"""Exercise the real programme workbench against an in-memory project."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QApplication, QInputDialog, QPushButton
from tests.harness import ScenarioHarness

from wubaiji.application.commands import UpsertTrackCommand
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import TimelineProgram, Track
from wubaiji.ui.panels.programme.panel import ProgrammePanel
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui


@pytest.fixture
def workbench(gui: QApplication) -> Iterator[tuple[ProgrammePanel, ScenarioHarness]]:
    with ScenarioHarness(load_builtins=False) as harness:
        panel = ProgrammePanel(harness.ctx)
        apply_master_stylesheet(panel)
        panel.resize(670, 270)
        panel.show()
        gui.processEvents()
        try:
            yield panel, harness
        finally:
            panel.close()
            panel.deleteLater()
            gui.processEvents()


def test_empty_create_duplicate_switch_and_undo(workbench: tuple[ProgrammePanel, ScenarioHarness]) -> None:
    panel, harness = workbench
    assert [b.text() for b in panel.findChildren(QPushButton) if b.isVisible()] == ["新建节目"]
    panel._start.click()
    original = panel.view_model.active_program_id()
    assert not panel._switch.isEnabled()
    assert not panel._delete.isEnabled()
    panel._duplicate.click()
    copy = panel._table.selected()
    assert copy
    assert not copy.is_active
    assert panel._switch.isEnabled()
    assert panel._delete.isEnabled()
    assert panel.view_model.active_program_id() == original
    resets = QSignalSpy(panel._table.programmes.modelReset)
    harness.ctx.commands.execute(UpsertTrackCommand(Track(id="one")))
    assert panel._table.selected() == copy
    assert panel._table.programmes.index(0, 2).data() == 1
    panel._switch.click()
    assert panel._table.programmes.index(1, 0).data() == "★ 当前"
    assert panel.view_model.active_program_id() == copy.program_id
    assert not panel._switch.isEnabled()
    assert harness.ctx.commands.undo() is not None
    assert panel.view_model.active_program_id() == original
    assert not panel._switch.isEnabled()
    assert resets.count() == 0
    panel._table.selectRow(1)
    panel._table.activated.emit(panel._table.programmes.index(1, 1))
    assert panel.view_model.active_program_id() == copy.program_id
    panel._delete.click()
    assert panel.view_model.active_program_id() == original
    assert not panel._delete.isEnabled()
    assert not harness.dmx.sent_frames


def test_filter_no_matches_and_rename_preserve_real_name(workbench: tuple[ProgrammePanel, ScenarioHarness]) -> None:
    panel, harness = workbench
    first = panel.view_model.create_program("★ 夜幕 (终场)")
    second = panel.view_model.create_program("留白")
    panel._search.set_text("夜幕")
    assert panel._search.count_badge.text() == "1 / 2"
    assert panel._switch.isEnabled()
    with patch.object(QInputDialog, "getText", return_value=("序幕", True)) as prompt:
        panel._rename.click()
        assert prompt.call_args.kwargs["text"] == first.name
    selected = panel._table.selected()
    assert selected
    assert selected.program_id == first.program_id
    assert selected.name == "序幕"
    assert panel.view_model.active_program_id() == second.program_id
    assert panel._search.text() == ""
    before = harness.ctx.session.document
    panel._search.set_text("不存在")
    assert panel._hint.text() == "没有匹配的节目"
    assert panel._start.text() == "清除筛选"
    assert not panel._delete.isEnabled()
    assert (
        len([b for b in panel.findChildren(QPushButton) if b.isVisible() and b.property("variant") == "primary"]) == 1
    )
    panel._start.click()
    assert panel._table.isVisible()
    assert harness.ctx.session.document is before
    panel._search.set_text("不存在")
    panel._new.click()
    assert not panel._search.text()
    assert panel._table.programmes.rowCount() == 3


def test_narrow_toolbar_and_hidden_audio_detail(
    workbench: tuple[ProgrammePanel, ScenarioHarness], gui: QApplication
) -> None:
    panel, _ = workbench
    row = panel.view_model.create_program("山间延绵的灯火" * 12)
    table = panel._table
    for width in (1138, 320, 676):
        panel.resize(width, 270)
        gui.processEvents()
        assert panel.width() == width
        assert not table.horizontalScrollBar().maximum()
        assert table.isColumnHidden(4) == (width == 320)
        assert row.name in table.programmes.index(0, 1).data(Qt.ItemDataRole.ToolTipRole)
        buttons = [button.geometry() for button in panel._toolbar.findChildren(QPushButton)]
        for i, rect in enumerate(buttons):
            assert panel._toolbar.rect().contains(rect)
            assert all(not rect.intersects(other) for other in buttons[:i])


def test_programme_legacy_actions_and_double_click_switch_once(
    workbench: tuple[ProgrammePanel, ScenarioHarness],
) -> None:
    panel, harness = workbench
    first = TimelineProgram(id="a", name="序曲", audio_path="music/intro.wav")
    second = TimelineProgram(id="b", name="尾声", audio_path="music/outro.wav", tracks=(Track(id="out"),))
    harness.ctx.session.replace_document(ProjectDocument(programs=(first, second)))
    assert {"新建", "复制", "重命名", "删除"} <= {
        button.text() for button in panel._toolbar.findChildren(QPushButton) if button.isVisible()
    }
    assert panel._delete.property("variant") == "danger"
    assert panel._search.line_edit.placeholderText() == "筛选节目名称…"
    table = panel._table
    model = table.programmes
    assert model.headerData(3, Qt.Orientation.Horizontal) == "Clips"
    table.selectRow(1)
    assert panel.view_model.active_program_id() == first.id
    index = model.index(1, 1)
    detail = index.data(Qt.ItemDataRole.ToolTipRole)
    assert "1 轨 / 0 Clips" in detail
    assert "伴音: music/outro.wav" in detail
    assert "双击切换活动时间线" in detail
    with patch.object(panel.view_model, "activate_program", wraps=panel.view_model.activate_program) as activate:
        table.doubleClicked.emit(index)
        assert panel.view_model.active_program_id() == second.id
        table.activated.emit(index)
        activate.assert_called_once_with(second.id)
    doc = harness.ctx.session.document
    assert doc.tracks == second.tracks
    assert doc.metadata.audio_path == second.audio_path
    assert harness.ctx.commands.undo() is not None
    assert panel.view_model.active_program_id() == first.id
    assert not harness.sent_dmx_frames()
