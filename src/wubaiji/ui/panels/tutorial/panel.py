"""Thin PySide6 offline `tutorial` dock panel (`QTextBrowser` + system browser, ZERO QtWebEngine)."""

from __future__ import annotations

import re
from typing import Any, override

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QTextDocument
from PySide6.QtWidgets import (
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets import EmptyStateBanner, SearchFilterBar

from .viewmodel import TutorialDocumentEntry, TutorialViewModel


def _rich_text(entry: TutorialDocumentEntry) -> str:
    """Translate the manual's browser-only grid into native rich-text blocks."""
    html = entry.html_content
    if entry.doc_id == "user_manual":
        html = re.sub(
            r'(<a class="toc-item" href="[^"]+">)<span class="num">([^<]+)</span>'
            r'<span class="t"><b>(.*?)</b><span>(.*?)</span></span></a>',
            r"<p>\2　\1<b>\3</b></a>　\4</p>",
            html,
        )
    # QTextBrowser ignores HTML5 section and navigation tags. Give them
    # explicit text anchors, including the nested quick start.
    return re.sub(r"""<(?:section|nav)\b[^>]*\sid=["']([^"']+)["'][^>]*>""", r'<a name="\1"></a>', html)


class _Reader(QTextBrowser):
    """Keep normal QTextBrowser history and anchor scrolling across local chapters."""

    def __init__(self, vm: TutorialViewModel, parent: QWidget) -> None:
        super().__init__(parent)
        path = vm.manual_path()
        self._manual = QUrl.fromLocalFile(str(path.resolve())) if path else QUrl("qrc:/tutorial/index.html")
        self._entries = {entry.doc_id: entry for entry in vm.list_entries()}
        self._anchors = {anchor: entry.doc_id for entry in self._entries.values() for anchor in entry.anchors}
        self.setOpenExternalLinks(True)

    def page(self, doc_id: str) -> QUrl:
        url = QUrl(self._manual)
        if doc_id != "user_manual":
            url.setQuery(doc_id)
        return url

    @override
    def doSetSource(
        self, name: QUrl | str, /, type: QTextDocument.ResourceType = QTextDocument.ResourceType.UnknownResource
    ) -> None:
        url = self.source().resolved(QUrl(name))
        target = self._anchors.get(url.fragment())
        if target and url.path() == self._manual.path():
            routed = self.page(target)
            routed.setFragment(url.fragment())
            url = routed
        super().doSetSource(url, type)

    @override
    def loadResource(self, type: int, name: QUrl | str, /) -> Any:
        url = QUrl(name)
        if type == QTextDocument.ResourceType.HtmlResource.value and url.path() == self._manual.path():
            entry = self._entries.get(url.query() or "user_manual")
            if entry:
                return _rich_text(entry)
        return super().loadResource(type, name)


class TutorialPanel(QWidget):
    """Offline documentation & built-in Chinese quick-reference panel with zero QtWebEngine."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        _ = ctx
        self.setObjectName("workspace_tutorial")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = TutorialViewModel()
        self._rows: dict[str, int] = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        back = QToolButton(self)
        forward = QToolButton(self)
        for key, arrow, label in (
            (back, Qt.ArrowType.LeftArrow, "后退"),
            (forward, Qt.ArrowType.RightArrow, "前进"),
        ):
            key.setArrowType(arrow)
            key.setAccessibleName(label)
            key.setToolTip(label)
            key.setEnabled(False)
            bar.addWidget(key)
        self._search = SearchFilterBar(
            "搜索雾白纪 ULTRA 离线手册与章节指南…",
            show_count_badge=True,
            parent=self,
        )
        self._search.text_changed.connect(self._populate_list)
        bar.addWidget(self._search, 1)

        ext_btn = QPushButton("系统浏览器打开", self)
        set_widget_semantic_props(ext_btn, role="pill", variant="primary", repolish=False)
        ext_btn.clicked.connect(self._open_external)
        bar.addWidget(ext_btn)
        root.addLayout(bar)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self._list = QListWidget(splitter)
        self._list.setMinimumWidth(180)
        self._list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._list.setUniformItemSizes(True)
        self._list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self._list.currentItemChanged.connect(self._on_item_selected)

        right_host = QWidget(splitter)
        right_layout = QVBoxLayout(right_host)
        right_layout.setContentsMargins(0, 0, 0, 0)
        self._empty_banner = EmptyStateBanner(
            "雾白纪 ULTRA 离线文档",
            "未找到匹配的离线文档页面，请清空筛选或选择左侧条目。",
            icon_name="book",
            parent=right_host,
        )
        right_layout.addWidget(self._empty_banner)

        self._browser = _Reader(self._vm, right_host)
        self._browser.sourceChanged.connect(self._sync_list)
        back.clicked.connect(self._browser.backward)
        forward.clicked.connect(self._browser.forward)
        self._browser.backwardAvailable.connect(back.setEnabled)
        self._browser.forwardAvailable.connect(forward.setEnabled)
        right_layout.addWidget(self._browser, 1)

        splitter.addWidget(self._list)
        splitter.addWidget(right_host)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 3)
        root.addWidget(splitter, 1)

        self._populate_list("")

    @property
    def view_model(self) -> TutorialViewModel:
        return self._vm

    def _populate_list(self, query: str, preferred: str = "") -> None:
        self._list.clear()
        self._rows.clear()
        entries = self._vm.list_entries(query)
        self._search.set_count(len(entries))
        row_size = QSize(0, max(28, self._list.fontMetrics().height() + 10))
        for row, entry in enumerate(entries):
            item = QListWidgetItem(entry.title, self._list)
            item.setData(Qt.ItemDataRole.UserRole, entry)
            item.setSizeHint(row_size)
            item.setToolTip(entry.title)
            self._rows[entry.doc_id] = row
        has_docs = self._list.count() > 0
        self._empty_banner.setVisible(not has_docs)
        self._browser.setVisible(has_docs)
        if has_docs:
            self._list.setCurrentRow(self._rows.get(preferred, 0))

    def _sync_list(self, url: QUrl) -> None:
        doc_id = url.query() or "user_manual"
        with QSignalBlocker(self._list):
            if doc_id not in self._rows:
                with QSignalBlocker(self._search):
                    self._search.clear()
                self._populate_list("", doc_id)
            elif self._list.currentRow() != self._rows[doc_id]:
                self._list.setCurrentRow(self._rows[doc_id])

    def _on_item_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        entry = current.data(Qt.ItemDataRole.UserRole)
        if not isinstance(entry, TutorialDocumentEntry):
            return
        source = self._browser.page(entry.doc_id)
        if source != self._browser.source():
            self._browser.setSource(source)
            if entry.doc_id == "user_manual" and "toc" in entry.anchors:
                self._browser.scrollToAnchor("toc")

    def _open_external(self) -> None:
        target = self._vm.manual_path()
        if target:
            url = QUrl.fromLocalFile(str(target.resolve()))
            page = self._browser.source()
            fragment = page.fragment()
            if not fragment and page.query().startswith("chapter:"):
                fragment = page.query().removeprefix("chapter:")
            if fragment:
                url.setFragment(fragment)
            QDesktopServices.openUrl(url)
