"""Exercise the bundled document in Qt, without opening native external applications."""

from __future__ import annotations

from collections.abc import Iterator
from unittest.mock import patch

import pytest
from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QTextBrowser

from wubaiji.ui.panels.tutorial.panel import TutorialPanel
from wubaiji.ui.widgets import SearchFilterBar

pytestmark = pytest.mark.gui


@pytest.fixture
def reader(gui: QApplication) -> Iterator[tuple[TutorialPanel, QTextBrowser, SearchFilterBar]]:
    panel = TutorialPanel()
    panel.resize(900, 410)
    panel.show()
    gui.processEvents()
    try:
        browser = panel.findChild(QTextBrowser)
        search = panel.findChild(SearchFilterBar)
        assert browser is not None
        assert search is not None
        yield panel, browser, search
    finally:
        panel.close()
        panel.deleteLater()
        gui.processEvents()


def test_start_page_does_not_typeset_the_whole_manual(
    reader: tuple[TutorialPanel, QTextBrowser, SearchFilterBar],
) -> None:
    panel, browser, _ = reader
    assert browser.source().toLocalFile()
    assert "目录" in browser.toPlainText()
    assert browser.document().characterCount() < 15_000
    assert len(panel.view_model.list_entries()) > 40


def test_toc_link_and_every_indexed_chapter_load_in_the_reader(
    reader: tuple[TutorialPanel, QTextBrowser, SearchFilterBar],
) -> None:
    panel, browser, _ = reader
    title = browser.document().find("时间线编辑 Timeline")
    assert not title.isNull()
    link = title.charFormat().anchorHref()
    assert link == "#ch7"
    browser.setSource(QUrl(link))
    assert "时间线编辑" in browser.toPlainText()
    browser.backward()
    for entry in panel.view_model.list_entries():
        if not entry.doc_id.startswith("chapter:"):
            continue
        fragment = entry.doc_id.removeprefix("chapter:")
        browser.setSource(QUrl(f"#{fragment}"))
        assert browser.source().query() == entry.doc_id
        assert entry.title in browser.toPlainText()


def test_chapter_links_history_filter_and_reopen(
    reader: tuple[TutorialPanel, QTextBrowser, SearchFilterBar], gui: QApplication
) -> None:
    panel, browser, search = reader
    manual = browser.source()
    browser.setSource(QUrl("#ch7"))
    gui.processEvents()
    assert "时间线编辑" in browser.toPlainText()
    assert browser.source().fragment() == "ch7"
    assert browser.document().characterCount() < 35_000
    browser.setSource(QUrl("#feature:matrix.panel"))
    assert "功能索引" in browser.toPlainText()
    browser.backward()
    assert browser.source().fragment() == "ch7"
    browser.backward()
    assert browser.source() == manual
    browser.forward()
    assert browser.source().fragment() == "ch7"
    search.set_text("无匹配-零条记录")
    assert not browser.isVisible()
    search.set_text("安全联锁")
    assert browser.isVisible()
    assert "安全联锁" in browser.toPlainText()
    search.set_text("逐控件参考")
    assert "逐控件参考" in browser.toPlainText()
    browser.setSource(QUrl("#ultra-v2-quickstart"))
    assert "快速开始" in browser.toPlainText()
    assert not search.text()
    browser.setSource(QUrl("#toc"))
    gui.processEvents()
    assert "目录" in browser.toPlainText()
    assert browser.verticalScrollBar().value() > 0
    browser.setSource(QUrl("#appendix"))
    gui.processEvents()
    assert "附录" in browser.toPlainText()
    link = browser.source()
    with patch.object(QDesktopServices, "openUrl", return_value=True) as launch:
        panel._open_external()
    intended = QUrl(manual)
    intended.setFragment("appendix")
    launch.assert_called_once_with(intended)
    panel.close()
    panel.show()
    gui.processEvents()
    assert browser.source() == link
    assert "附录" in browser.toPlainText()
