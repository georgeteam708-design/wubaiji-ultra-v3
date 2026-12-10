"""High-performance QAbstractTableModel + QSortFilterProxyModel patch table (11,382+ fixtures)."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QBrush
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.panels.patch.viewmodel import PatchRow
from wubaiji.ui.theme.painting import qcolor
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

COLUMNS: tuple[tuple[str, str], ...] = (
    ("设备名称", "name"),
    ("类型", "profile_name"),
    ("宇宙", "universe"),
    ("起始通道", "start_channel"),
    ("通道数", "channel_count"),
    ("占用区间", "span_label"),
    ("状态", "status_label"),
)
COL_NAME, COL_TYPE, COL_UNI, COL_START, COL_COUNT, COL_SPAN, COL_STATUS = range(7)


class PatchTableModel(QAbstractTableModel):
    """Virtual table model supporting 11,382+ fixtures smoothly without QTableWidget stalls."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[PatchRow] = []

    def set_rows(self, rows: Sequence[PatchRow]) -> None:
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()

    def row_at(self, row_idx: int) -> PatchRow | None:
        if 0 <= row_idx < len(self._rows):
            return self._rows[row_idx]
        return None

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: N802, B008
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:  # noqa: N802, B008
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(  # noqa: N802
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal:
            return COLUMNS[section][0] if 0 <= section < len(COLUMNS) else None
        return str(section + 1)

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if not index.isValid():
            return None
        row = self.row_at(index.row())
        if row is None:
            return None
        col = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            attr = COLUMNS[col][1]
            return getattr(row, attr)
        if role == Qt.ItemDataRole.UserRole:
            return row.fixture_id
        if role == Qt.ItemDataRole.ToolTipRole:
            return (
                f"{row.name} ({row.profile_name})\n"
                f"U{row.universe} {row.span_label} ({row.channel_count} ch) · {row.status_label}"
            )
        if role == Qt.ItemDataRole.TextAlignmentRole and col in (COL_UNI, COL_START, COL_COUNT):
            return int(Qt.AlignmentFlag.AlignCenter)
        if row.conflict:
            if role == Qt.ItemDataRole.BackgroundRole:
                return QBrush(qcolor("status_err", 40))
            if role == Qt.ItemDataRole.ForegroundRole:
                return QBrush(qcolor("status_err"))
        return None


class PatchFilterProxyModel(QSortFilterProxyModel):
    """Numeric-aware column sorting + fast search filtering for PatchTableModel."""

    def lessThan(  # noqa: N802
        self,
        source_left: QModelIndex | QPersistentModelIndex,
        source_right: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        left_val = self.sourceModel().data(source_left, Qt.ItemDataRole.DisplayRole)
        right_val = self.sourceModel().data(source_right, Qt.ItemDataRole.DisplayRole)
        if isinstance(left_val, (int, float)) and isinstance(right_val, (int, float)):
            return float(left_val) < float(right_val)
        return str(left_val or "").casefold() < str(right_val or "").casefold()


class PatchTableWidget(QWidget):
    """Filterable, sortable patch table view with conflict indicator and bulk actions."""

    renumber_requested = Signal(list)
    delete_requested = Signal(list)
    filter_changed = Signal(str, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._model = PatchTableModel(self)
        self._proxy = PatchFilterProxyModel(self)
        self._proxy.setSourceModel(self._model)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        bar = QHBoxLayout()
        self._search = QLineEdit(self)
        self._search.setPlaceholderText("搜索设备名称 / 类型 / 宇宙 (支持 11,382+ 台)…")
        self._search.textChanged.connect(self._emit_filter)
        bar.addWidget(self._search, 1)

        self._conflicts_only = QCheckBox("仅显示冲突", self)
        self._conflicts_only.toggled.connect(self._emit_filter)
        bar.addWidget(self._conflicts_only)

        self._summary = QLabel("0 台设备", self)
        set_widget_semantic_props(self._summary, role="badge", repolish=False)
        bar.addWidget(self._summary)

        self._renumber_btn = QPushButton("重编号选中", self)
        set_widget_semantic_props(self._renumber_btn, role="pill", repolish=False)
        self._renumber_btn.clicked.connect(lambda: self.renumber_requested.emit(self.selected_fixture_ids()))
        bar.addWidget(self._renumber_btn)

        self._delete_btn = QPushButton("删除选中", self)
        set_widget_semantic_props(self._delete_btn, role="pill", variant="danger", repolish=False)
        self._delete_btn.clicked.connect(lambda: self.delete_requested.emit(self.selected_fixture_ids()))
        bar.addWidget(self._delete_btn)
        root.addLayout(bar)

        self._table = QTableView(self)
        self._table.setModel(self._proxy)
        self._table.setSortingEnabled(True)
        self._table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self._table.setAlternatingRowColors(True)
        self._table.verticalHeader().setDefaultSectionSize(24)
        self._table.horizontalHeader().setSectionResizeMode(COL_NAME, QHeaderView.ResizeMode.Stretch)
        self._table.horizontalHeader().setSectionResizeMode(COL_TYPE, QHeaderView.ResizeMode.ResizeToContents)
        root.addWidget(self._table, 1)

    def _emit_filter(self) -> None:
        self.filter_changed.emit(self._search.text(), self._conflicts_only.isChecked())

    def set_rows(self, rows: Sequence[PatchRow], *, conflict_count: int = 0) -> None:
        self._model.set_rows(rows)
        if conflict_count > 0:
            self._summary.setText(f"{len(rows)} 台 · {conflict_count} 冲突")
        else:
            self._summary.setText(f"{len(rows)} 台")

    def selected_fixture_ids(self) -> list[str]:
        sel_model = self._table.selectionModel()
        if sel_model is None:
            return []
        ids: list[str] = []
        for idx in sel_model.selectedRows():
            src = self._proxy.mapToSource(idx)
            row = self._model.row_at(src.row())
            if row is not None:
                ids.append(row.fixture_id)
        return ids
