"""Programme workbench with independent row selection and timeline activation."""

from __future__ import annotations

from typing import Any, override

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtGui import QCloseEvent, QResizeEvent
from PySide6.QtWidgets import (
    QBoxLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets import SearchFilterBar

from ._table import ProgrammeTable
from .viewmodel import ProgrammeViewModel


class ProgrammePanel(QWidget):
    def __init__(self, ctx: Any = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspace_programme")
        set_widget_semantic_props(self, role="panel", repolish=False)
        self._vm = ProgrammeViewModel(ctx)
        self._active_id = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)
        self._toolbar = self._build_toolbar()
        root.addWidget(self._toolbar)
        self._empty = self._build_empty_state()
        root.addWidget(self._empty, 1)
        self._table = ProgrammeTable(self)
        self._table.doubleClicked.connect(self._on_activate)
        self._table.activated.connect(self._on_activate)
        self._table.selectionModel().selectionChanged.connect(self._sync_actions)
        root.addWidget(self._table, 1)
        self._unsub = self._vm.subscribe(self._refresh)
        self.destroyed.connect(self._vm.close)
        self._refresh()

    def _build_toolbar(self) -> QWidget:
        toolbar = QWidget(self)
        set_widget_semantic_props(toolbar, role="panel", repolish=False)
        # The expanded row must not constrain the width of its own compact layout.
        toolbar.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._bar = QHBoxLayout(toolbar)
        self._bar.setContentsMargins(0, 0, 0, 0)
        self._bar.setSpacing(6)
        find = QHBoxLayout()
        self._search = SearchFilterBar("筛选节目名称…", show_count_badge=True, parent=toolbar)
        self._search.line_edit.setAccessibleName("筛选节目")
        self._search.line_edit.setToolTip("按节目名称或 ID 筛选")
        self._search.setMaximumWidth(360)
        self._search.text_changed.connect(self._vm.set_filter)
        self._search.search_submitted.connect(self._focus_results)
        find.addWidget(self._search, 1)
        find.addStretch()
        self._new = QPushButton(load_tabler_icon("plus"), "新建", toolbar)
        self._new.setToolTip("新建节目时间线")
        set_widget_semantic_props(self._new, variant="primary", repolish=False)
        self._new.setMinimumHeight(28)
        self._new.clicked.connect(self._on_create)
        find.addWidget(self._new)
        self._bar.addLayout(find, 1)

        self._actions = QHBoxLayout()
        self._actions.setSpacing(4)
        self._actions.addStretch()
        self._switch = QPushButton(load_tabler_icon("switch-horizontal"), "切换", toolbar)
        self._switch.setToolTip("切换活动时间线，也可双击节目或按回车")
        self._switch.clicked.connect(self._on_switch)
        self._duplicate = QPushButton("复制", toolbar)
        self._duplicate.clicked.connect(self._on_duplicate)
        self._rename = QPushButton("重命名", toolbar)
        self._rename.clicked.connect(self._on_rename)
        self._delete = QPushButton("删除", toolbar)
        self._delete.clicked.connect(self._on_delete)
        for button in (self._switch, self._duplicate, self._rename, self._delete):
            button.setMinimumHeight(28)
            self._actions.addWidget(button)
        self._bar.addLayout(self._actions)
        return toolbar

    def _build_empty_state(self) -> QWidget:
        empty = QWidget(self)
        set_widget_semantic_props(empty, role="panel", repolish=False)
        layout = QVBoxLayout(empty)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint = QLabel(empty)
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_widget_semantic_props(self._hint, role="card-title", repolish=False)
        layout.addWidget(self._hint)
        self._start = QPushButton(empty)
        self._start.setMinimumHeight(30)
        self._start.clicked.connect(self._on_start)
        layout.addWidget(self._start, 0, Qt.AlignmentFlag.AlignCenter)
        return empty

    @property
    def view_model(self) -> ProgrammeViewModel:
        return self._vm

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._arrange_toolbar()

    def _arrange_toolbar(self) -> None:
        if self._toolbar.isHidden():
            return
        actions_width = self._actions.minimumSize().width()
        self._toolbar.setMinimumWidth(actions_width)
        self._search.count_badge.setVisible(self.width() >= 330)
        compact = self.width() < actions_width + self._new.sizeHint().width() + 260
        direction = QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight
        if self._bar.direction() != direction:
            self._bar.setDirection(direction)
            self._toolbar.updateGeometry()
            if layout := self.layout():
                layout.activate()

    def _focus_results(self) -> None:
        if self._table.isVisible():
            self._table.setFocus()

    def _on_activate(self, index: QModelIndex) -> None:
        program_id = index.data(Qt.ItemDataRole.UserRole)
        # Qt can emit both doubleClicked and activated for one gesture.
        if program_id and program_id != self._active_id:
            self._vm.activate_program(program_id)

    def _on_switch(self) -> None:
        selected = self._table.selected()
        if selected and not selected.is_active:
            self._vm.activate_program(selected.program_id)

    def _on_start(self) -> None:
        if self._vm.total_count:
            self._search.clear()
            self._search.line_edit.setFocus()
        else:
            self._on_create()

    def _reveal(self, program_id: str) -> None:
        if not self._table.reveal(program_id):
            self._search.clear()
            self._table.reveal(program_id)
        self._focus_results()

    def _on_create(self) -> None:
        self._reveal(self._vm.create_program().program_id)

    def _on_duplicate(self) -> None:
        selected = self._table.selected()
        if selected and (copy := self._vm.duplicate_program(selected.program_id)):
            self._reveal(copy.program_id)

    def _on_rename(self) -> None:
        selected = self._table.selected()
        if not selected:
            return
        text, ok = QInputDialog.getText(self, "重命名节目", "新节目名称", text=selected.name)
        if ok and text.strip() != selected.name and self._vm.rename_program(selected.program_id, text):
            self._reveal(selected.program_id)

    def _on_delete(self) -> None:
        selected = self._table.selected()
        if selected:
            self._vm.delete_program(selected.program_id)

    def _sync_actions(self) -> None:
        selected = self._table.selected()
        self._switch.setEnabled(selected is not None and not selected.is_active)
        self._duplicate.setEnabled(selected is not None)
        self._rename.setEnabled(selected is not None)
        can_delete = self._vm.total_count > 1
        self._delete.setEnabled(selected is not None and can_delete)
        variant = "danger" if self._delete.isEnabled() else ""
        if self._delete.property("variant") != variant:
            set_widget_semantic_props(self._delete, variant=variant)
        self._delete.setToolTip("删除所选节目" if can_delete else "至少保留一个节目")

    def _refresh(self) -> None:
        items = self._vm.list_items()
        total = self._vm.total_count
        selected = self._table.selected()
        active = self._vm.active_program_id()
        target = selected.program_id if selected and active == self._active_id else active
        self._active_id = active
        self._table.programmes.present(items)
        self._toolbar.setVisible(bool(total))
        self._table.setVisible(bool(items))
        self._empty.setVisible(not items)
        self._search.set_count(len(items), suffix=f" / {total}" if len(items) != total else "")
        self._search.count_badge.setToolTip(f"共 {len(items)} 个节目 · 双击切换活动时间线")
        current = self._table.selected()
        if not items:
            self._hint.setText("没有匹配的节目" if total else "每个节目都有独立的时间线和伴音")
            self._start.setText("清除筛选" if total else "新建节目")
            self._start.setIcon(load_tabler_icon("x" if total else "plus"))
            variant = "" if total else "primary"
            if self._start.property("variant") != variant:
                set_widget_semantic_props(self._start, variant=variant)
        elif (not current or current.program_id != target) and not (
            self._table.reveal(target) or self._table.reveal(active)
        ):
            self._table.selectRow(0)
        self._sync_actions()
        self._arrange_toolbar()

    @override
    def closeEvent(self, event: QCloseEvent) -> None:
        self._unsub()
        self._vm.close()
        super().closeEvent(event)
