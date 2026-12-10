"""Thin PySide6 offline `tutorial` dock panel (`QTextBrowser` + system browser, ZERO QtWebEngine)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets import EmptyStateBanner, SearchFilterBar

from .viewmodel import TutorialDocumentEntry, TutorialViewModel


class TutorialPanel(QWidget):
    """Offline documentation & built-in Chinese quick-reference panel with zero QtWebEngine."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        _ = ctx
        self.setObjectName("workspace_tutorial")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = TutorialViewModel()
        self._current_path: Path | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        bar = QHBoxLayout()
        bar.setSpacing(6)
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

        self._browser = QTextBrowser(right_host)
        self._browser.setOpenExternalLinks(True)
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

    def _populate_list(self, query: str) -> None:
        self._list.clear()
        entries = self._vm.list_entries(query)
        self._search.set_count(len(entries))
        for entry in entries:
            item = QListWidgetItem(entry.title, self._list)
            item.setData(Qt.ItemDataRole.UserRole, entry)
        has_docs = self._list.count() > 0
        self._empty_banner.setVisible(not has_docs)
        self._browser.setVisible(has_docs)
        if has_docs:
            self._list.setCurrentRow(0)
        else:
            self._current_path = None

    def _on_item_selected(self, current: QListWidgetItem | None, _previous: QListWidgetItem | None) -> None:
        if current is None:
            return
        entry = current.data(Qt.ItemDataRole.UserRole)
        if not isinstance(entry, TutorialDocumentEntry):
            return
        if entry.path is not None and entry.path.is_file():
            self._current_path = entry.path
            self._browser.setSource(QUrl.fromLocalFile(str(entry.path.resolve())))
        elif entry.html_content:
            self._current_path = self._vm.manual_path()
            self._browser.setHtml(entry.html_content)

    def _open_external(self) -> None:
        target = self._current_path or self._vm.manual_path()
        if target is not None and target.is_file():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target.resolve())))
