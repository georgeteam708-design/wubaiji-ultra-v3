"""Thin PySide6 view for the `programme` (节目) workbench panel."""

from __future__ import annotations

from typing import Any, override

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets import EmptyStateBanner, SearchFilterBar

from .viewmodel import ProgrammeViewModel


class ProgrammePanel(QWidget):
    """Commercial-grade `programme` panel managing show `TimelineProgram` playlists."""

    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_programme")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = ProgrammeViewModel(ctx)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        self._summary_label = QLabel("节目列表", self)
        set_widget_semantic_props(self._summary_label, role="panel-subtitle", repolish=False)
        root.addWidget(self._summary_label)

        self._search = SearchFilterBar("筛选节目名称…", show_count_badge=True, parent=self)
        self._search.text_changed.connect(self._vm.set_filter)
        root.addWidget(self._search)

        self._empty_banner = EmptyStateBanner(
            "暂无节目",
            "点击下方「新建」创建一个节目时间线",
            icon_name="playlist",
            action_text="新建节目",
            parent=self,
        )
        self._empty_banner.action_clicked.connect(self._on_create)
        root.addWidget(self._empty_banner, 1)

        self._list = QListWidget(self)
        self._list.itemDoubleClicked.connect(self._on_activate_item)
        root.addWidget(self._list, 1)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)

        add_btn = QPushButton("新建", self)
        set_widget_semantic_props(add_btn, role="pill", variant="primary", repolish=False)
        add_btn.clicked.connect(self._on_create)
        btn_row.addWidget(add_btn)

        dup_btn = QPushButton("复制", self)
        set_widget_semantic_props(dup_btn, role="pill", repolish=False)
        dup_btn.clicked.connect(self._on_duplicate)
        btn_row.addWidget(dup_btn)

        ren_btn = QPushButton("重命名", self)
        set_widget_semantic_props(ren_btn, role="pill", repolish=False)
        ren_btn.clicked.connect(self._on_rename)
        btn_row.addWidget(ren_btn)

        del_btn = QPushButton("删除", self)
        set_widget_semantic_props(del_btn, role="pill", variant="danger", repolish=False)
        del_btn.clicked.connect(self._on_delete)
        btn_row.addWidget(del_btn)
        root.addLayout(btn_row)

        self._unsub = self._vm.subscribe(self._refresh)
        self._refresh()

    @property
    def view_model(self) -> ProgrammeViewModel:
        return self._vm

    def _selected_program_id(self) -> str | None:
        item = self._list.currentItem()
        if item is None:
            return None
        pid = item.data(Qt.ItemDataRole.UserRole)
        return str(pid) if pid else None

    def _on_activate_item(self, item: QListWidgetItem) -> None:
        pid = item.data(Qt.ItemDataRole.UserRole)
        if pid:
            self._vm.activate_program(str(pid))

    def _on_create(self) -> None:
        self._vm.create_program()

    def _on_duplicate(self) -> None:
        pid = self._selected_program_id()
        if pid:
            self._vm.duplicate_program(pid)

    def _on_rename(self) -> None:
        pid = self._selected_program_id()
        if not pid:
            return
        cur = self._list.currentItem()
        current_name = cur.text().lstrip("★ ").split(" (", 1)[0] if cur is not None else ""
        text, ok = QInputDialog.getText(self, "重命名节目", "新节目名称:", text=current_name)
        if ok and text.strip():
            self._vm.rename_program(pid, text.strip())

    def _on_delete(self) -> None:
        pid = self._selected_program_id()
        if pid:
            self._vm.delete_program(pid)

    def _refresh(self) -> None:
        items = self._vm.list_items()
        self._list.clear()
        has_items = bool(items)
        self._empty_banner.setVisible(not has_items)
        self._list.setVisible(has_items)
        for row in items:
            prefix = "★ " if row.is_active else "  "
            label = f"{prefix}{row.name} ({row.track_count} 轨 / {row.clip_count} Clips)"
            item = QListWidgetItem(label, self._list)
            item.setData(Qt.ItemDataRole.UserRole, row.program_id)
            if row.audio_path:
                item.setToolTip(f"伴音: {row.audio_path}")
            if row.is_active:
                self._list.setCurrentItem(item)
        self._search.set_count(len(items))
        self._summary_label.setText(f"共 {len(items)} 个节目 · 双击切换活动时间线")

    @override
    def closeEvent(self, event: object) -> None:
        self._unsub()
        self._vm.close()
        super().closeEvent(event)  # type: ignore[arg-type]
