"""Native, virtual programme rows with a persistent active indicator."""

from __future__ import annotations

from typing import override

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView, QWidget

from wubaiji.ui.theme.painting import qcolor

from .viewmodel import ProgrammeItemView

type _Index = QModelIndex | QPersistentModelIndex
_ROOT = QModelIndex()
_HEADERS = ("状态", "节目名称", "轨道", "Clips", "伴音")
_STATE, _NAME, _TRACKS, _CLIPS, _AUDIO = range(len(_HEADERS))


class _Programmes(QAbstractTableModel):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.rows: tuple[ProgrammeItemView, ...] = ()

    def present(self, rows: tuple[ProgrammeItemView, ...]) -> None:
        old = self.rows
        if len(old) != len(rows) or any(a.program_id != b.program_id for a, b in zip(old, rows, strict=True)):
            self.beginResetModel()
            self.rows = rows
            self.endResetModel()
            return
        self.rows = rows
        for index, (a, b) in enumerate(zip(old, rows, strict=True)):
            if a != b:
                self.dataChanged.emit(self.index(index, 0), self.index(index, len(_HEADERS) - 1))

    @override
    def rowCount(self, parent: _Index = _ROOT) -> int:
        return 0 if parent.isValid() else len(self.rows)

    @override
    def columnCount(self, parent: _Index = _ROOT) -> int:
        return 0 if parent.isValid() else len(_HEADERS)

    @override
    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if orientation == Qt.Orientation.Horizontal and 0 <= section < len(_HEADERS):
            if role == Qt.ItemDataRole.DisplayRole:
                return _HEADERS[section]
            if role == Qt.ItemDataRole.TextAlignmentRole and section in (_STATE, _TRACKS, _CLIPS):
                return Qt.AlignmentFlag.AlignCenter
        return None

    @override
    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid() or not 0 <= index.row() < len(self.rows):
            return None
        row = self.rows[index.row()]
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            if col == _AUDIO:
                return row.audio_path.replace("\\", "/").rsplit("/", 1)[-1] or "—"
            return ("★ 当前" if row.is_active else "", row.name, row.track_count, row.clip_count)[col]
        if role == Qt.ItemDataRole.UserRole:
            return row.program_id
        if role == Qt.ItemDataRole.ToolTipRole:
            details = f"{row.name} ({row.track_count} 轨 / {row.clip_count} Clips)\n{row.program_id}"
            if row.audio_path:
                details += f"\n伴音: {row.audio_path}"
            return f"{details}\n双击切换活动时间线"
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (_STATE, _TRACKS, _CLIPS):
            return Qt.AlignmentFlag.AlignCenter
        if role == Qt.ItemDataRole.ForegroundRole:
            if col == _STATE and row.is_active:
                return qcolor("accent")
            if col == _AUDIO:
                return qcolor("muted")
        return None


class ProgrammeTable(QTableView):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAccessibleName("节目列表")
        self.setAccessibleDescription("双击或按回车切换活动时间线")
        self.programmes = _Programmes(self)
        self.setModel(self.programmes)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.verticalHeader().hide()
        header = self.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header.setSectionResizeMode(_NAME, QHeaderView.ResizeMode.Stretch)

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        metrics = self.fontMetrics()
        column = max(50, metrics.horizontalAdvance("状态") + 20, metrics.horizontalAdvance("★ 当前") + 8)
        self.verticalHeader().setDefaultSectionSize(max(30, metrics.height() + 10))
        for index in (_STATE, _TRACKS, _CLIPS):
            self.setColumnWidth(index, column)
        width = self.viewport().width()
        self.setColumnHidden(_AUDIO, width < 9 * column)
        if not self.isColumnHidden(_AUDIO):
            self.setColumnWidth(_AUDIO, width // 3)

    def selected(self) -> ProgrammeItemView | None:
        selection = self.selectionModel().selectedRows()
        return self.programmes.rows[selection[0].row()] if selection else None

    def reveal(self, program_id: str) -> bool:
        for index, row in enumerate(self.programmes.rows):
            if row.program_id == program_id:
                self.selectRow(index)
                self.scrollTo(self.programmes.index(index, _NAME))
                return True
        return False
