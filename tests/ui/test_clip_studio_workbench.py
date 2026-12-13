"""Exercise the Clip inspector at the stage shelf and engineering dock sizes."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QPoint, QPointF, QSize, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QStyle, QStyleOptionHeader, QVBoxLayout, QWidget
from tests.harness import ScenarioHarness

from wubaiji.application.commands import with_document_tracks
from wubaiji.domain import Clip, ClipFadeConfig, ClipTiming, ProjectDocument, Track
from wubaiji.domain.effects import ClipPostProgram
from wubaiji.ui.panels.clip_studio.panel import ClipStudioPanel
from wubaiji.ui.panels.clip_studio.sections import ClipPage
from wubaiji.ui.theme.stylesheet import apply_master_stylesheet

pytestmark = pytest.mark.gui


class _Host(QWidget):
    def __init__(self, harness: ScenarioHarness) -> None:
        super().__init__()
        self.stage_requests: list[str] = []
        self.dock_requests: list[str] = []
        self.world = SimpleNamespace(active=True, show_tool=self.stage_requests.append)
        self.dock_host = SimpleNamespace(focus_panel=self.dock_requests.append)
        self.registry = SimpleNamespace(has_plugin_widget=lambda pid: pid == "timeline")
        self.ctx = harness.ctx
        self.panel = ClipStudioPanel(self.ctx, parent=self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.panel)
        apply_master_stylesheet(self)


@pytest.fixture
def host(gui: QApplication) -> Iterator[_Host]:
    clip = Clip("lake", track_id="water", timing=ClipTiming(duration=6.0), fade=ClipFadeConfig(fade_in=1, fade_out=2))
    document = with_document_tracks(ProjectDocument(), [Track("water", clips=(clip,))])
    with ScenarioHarness(initial_document=document, load_builtins=False) as harness:
        window = _Host(harness)
        try:
            window.resize(1138, 272)
            window.show()
            gui.processEvents()
            yield window
            assert not harness.sent_dmx_frames()
            assert not window.ctx.commands.can_undo()
        finally:
            window.panel.close()
            window.close()
            window.deleteLater()
            gui.processEvents()


def test_empty_action_follows_the_live_host_and_disappears_without_a_route(host: _Host, gui: QApplication) -> None:
    panel = host.panel
    button = panel.findChild(QPushButton, "clipOpenTimeline")
    assert button is not None
    assert button.isVisible()
    assert button.property("variant") == "primary"
    assert "时间线或极简时间线" in button.toolTip()
    assert not panel._header.isVisible()
    before = host.ctx.session.document
    button.click()
    assert host.stage_requests == ["timeline"]
    assert not host.dock_requests
    host.world.active = False
    button.click()
    assert host.dock_requests == ["timeline"]
    host.ctx.selection.set_clips(("lake",))
    gui.processEvents()
    assert not button.isVisible()
    assert panel._header.isVisible()
    host.registry.has_plugin_widget = lambda _pid: False
    host.ctx.selection.set_clips(())
    gui.processEvents()
    assert panel._empty_banner.isVisible()
    assert not button.isVisible()
    assert host.ctx.session.document is before


def test_all_pages_reflow_without_losing_the_active_editor(host: _Host, gui: QApplication) -> None:
    host.ctx.selection.set_clips(("lake",))
    tabs = host.panel._tabs
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        page = tabs.currentWidget()
        assert isinstance(page, ClipPage)
        for width, height, columns in ((1138, 272, 3), (676, 606, 2), (260, 410, 1), (1138, 272, 3)):
            host.resize(width, height)
            gui.processEvents()
            gui.processEvents()
            assert host.panel.size() == QSize(width, height)
            assert tabs.currentWidget() is page
            cards = page._cards
            assert len({card.x() for card in cards}) == min(columns, len(cards))
            assert page.horizontalScrollBar().maximum() == 0
            if columns > 1:
                assert page.verticalScrollBar().maximum() == 0


def test_scaled_tabs_keep_all_five_destinations_in_view(host: _Host, gui: QApplication) -> None:
    apply_master_stylesheet(host, dpi_percent=150)
    host.ctx.selection.set_clips(("lake",))
    tabs = host.panel._tabs
    bar = tabs.tabBar()
    tabs.setCurrentIndex(4)
    for width in (1138, 676, 510, 260, 360, 1138):
        host.resize(width, 510)
        gui.processEvents()
        gui.processEvents()
        assert tabs.currentIndex() == 4
        for index in range(tabs.count()):
            assert bar.rect().contains(bar.tabRect(index))
            assert tabs.tabToolTip(index) == bar.accessibleTabName(index)
            assert tabs.tabText(index) or not tabs.tabIcon(index).isNull()
        if width == 1138:
            assert tabs.tabText(4) == tabs.tabToolTip(4)


def test_original_clip_terms_and_document_keys_are_available(host: _Host, gui: QApplication) -> None:
    host.ctx.selection.set_clips(("lake",))
    gui.processEvents()
    panel = host.panel
    tabs = panel._tabs
    assert [tabs.tabText(i) for i in range(tabs.count())] == [
        "时序与保持",
        "淡入淡出与分组",
        "灯跟踪 ALC 2.0",
        "电机与泵预充",
        "效果与视觉媒体",
    ]
    assert {
        "保持恢复淡出",
        "方向作用边",
        "分组翼块数",
        "分组顺序模式",
        "最大亮度 (0=灭灯)",
        "起音 Attack",
        "释音 Release",
        "电机行程限幅",
        "电机限速",
        "电机力度预设",
        "预充提前量 (允许 0ms)",
        "预充 DMX 电平",
        "视觉媒体类型",
        "媒体资源 ID",
    } <= {label.text() for label in tabs.findChildren(QLabel)}
    assert panel._lt_enabled.accessibleName() == "启用灯跟踪 (Live ALC 2.0)"
    assert panel._precharge_chk.accessibleName() == "启用水泵预充 (Precharge)"
    assert panel._vm_water_refl.accessibleName() == "视频水幕反射（默认关闭）"
    header = panel._post_chain._tree.headerItem()
    assert header is not None
    assert [header.text(0), header.text(1)] == ["启用 / 程序", "输出通道"]
    for combo in (panel._run_mode, panel._fade_edge, panel._seq_mode, panel._curve):
        assert combo.toolTip() == combo.currentData()
        for index in range(combo.count()):
            assert combo.itemData(index, Qt.ItemDataRole.ToolTipRole) == combo.itemData(index)


def test_post_chain_wraps_only_the_painted_heading(host: _Host, gui: QApplication) -> None:
    host.ctx.selection.set_clips(("lake",))
    host.panel._tabs.setCurrentIndex(4)
    chain = host.panel._post_chain
    chain.set_programs((ClipPostProgram("水幕柔化", {"pump": "pump"}),) * 5)
    tree = chain._tree
    item = tree.headerItem()
    assert item is not None
    header = tree.header()
    apply_master_stylesheet(host, dpi_percent=150)
    for width in (260, 1138, 260):
        host.resize(width, 510)
        gui.processEvents()
        gui.processEvents()
        assert tree.isVisible()
        for column, title in enumerate(("启用 / 程序", "输出通道")):
            assert item.text(column) == title
            assert item.toolTip(column) == title
            option = QStyleOptionHeader()
            header.initStyleOption(option)
            option.rect = header.rect()
            option.rect.setWidth(header.sectionSize(column))
            header.initStyleOptionForIndex(option, column)
            rect = header.style().subElementRect(QStyle.SubElement.SE_HeaderLabel, option, header)
            lines = option.text.splitlines()
            assert "".join(option.text.split()) == "".join(title.split())
            if width == 260 and column == 0:
                assert len(lines) == 2
            if width == 1138:
                assert option.text == title
            assert all(option.fontMetrics.horizontalAdvance(line) <= rect.width() for line in lines)
            assert len(lines) * option.fontMetrics.height() <= rect.height()


def test_narrow_dock_wraps_qualifiers_without_dropping_text(host: _Host, gui: QApplication) -> None:
    apply_master_stylesheet(host, dpi_percent=150)
    host.ctx.selection.set_clips(("lake",))
    panel = host.panel
    for width in (260, 1138):
        host.resize(width, 510)
        for index, check in enumerate((panel._lt_enabled, panel._precharge_chk, panel._vm_water_refl), start=2):
            panel._tabs.setCurrentIndex(index)
            gui.processEvents()
            gui.processEvents()
            page = panel._tabs.currentWidget()
            assert isinstance(page, ClipPage)
            assert page.horizontalScrollBar().maximum() == 0
            assert "".join(check.text().split()) == "".join(check.accessibleName().split())
            if width == 1138:
                assert check.text() == check.accessibleName()


def test_native_wheel_edits_and_undo_are_available_without_clicking_first(host: _Host, gui: QApplication) -> None:
    host.ctx.selection.set_clips(("lake",))
    panel = host.panel
    host.resize(300, 280)
    panel._tabs.setFocus()
    gui.processEvents()
    for editor in (panel._dur_spin, panel._run_mode):
        assert not editor.hasFocus()
        before = panel.view_model.active_clip
        event = QWheelEvent(
            QPointF(2, 2),
            QPointF(editor.mapToGlobal(QPoint(2, 2))),
            QPoint(),
            QPoint(0, -120),
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
            Qt.ScrollPhase.ScrollUpdate,
            False,
        )
        QApplication.sendEvent(editor, event)
        assert panel.view_model.active_clip != before
        assert host.ctx.commands.undo() is not None
        assert panel.view_model.active_clip == before


def test_compressed_fade_uses_playback_spans_even_with_motion_reduced(
    host: _Host, gui: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("wubaiji.ui.theme.motion.should_freeze_ui_motion", lambda: True)
    host.ctx.selection.set_clips(("lake",))
    panel = host.panel
    host.resize(260, 410)
    panel._tabs.setCurrentIndex(1)
    gui.processEvents()
    panel._dur_spin.setValue(1.5)
    preview = panel._fade_preview
    assert preview._compressed
    # Playback caps each wing at 1.5 s first, then scales the resulting 1:1.5 pair.
    assert preview._spans == pytest.approx((1.5, 0.6, 0.9))
    assert "压缩" in preview.accessibleDescription()
    assert preview._emphasis == 0
    assert not preview.grab().isNull()
    assert host.ctx.commands.undo() is not None
    assert not preview._compressed
