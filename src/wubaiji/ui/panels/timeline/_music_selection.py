"""Review a note subset locally. Nothing is applied until the user confirms."""

from __future__ import annotations

from collections import Counter
from typing import override

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from wubaiji.application.music_guide import NoteIndex, is_reliable_onset
from wubaiji.application.music_phrase_selection import PhraseFilter, PhraseSelection, select_phrase
from wubaiji.domain.transcription import TranscribedNote, pitch_name
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from ._note_roll import _hint

type _Cell = QModelIndex | QPersistentModelIndex
_EMPTY = QModelIndex()


class _Candidates(QAbstractTableModel):
    """Render only visible rows. Identical observations share one check state."""

    _HEADERS = ("选用", "节目位置 / s", "音高", "时长 / ms", "力度", "置信度", "用途")
    changed = Signal()

    def __init__(self, parent: QWidget, offset: float) -> None:
        super().__init__(parent)
        self._offset = offset
        self._notes: tuple[TranscribedNote, ...] = ()
        self._start = 0.0
        self._counts: Counter[TranscribedNote] = Counter()
        self.excluded: set[TranscribedNote] = set()
        self.count = 0
        self.has_duplicates = False

    def present(self, selection: PhraseSelection, excluded: set[TranscribedNote]) -> None:
        self.beginResetModel()
        self._start = selection.interval[0]
        self._notes = selection.notes
        self._counts = Counter(self._notes)
        self.has_duplicates = len(self._counts) < len(self._notes)
        self.excluded = excluded.intersection(self._counts)
        self.count = len(self._notes) - sum(self._counts[n] for n in self.excluded)
        self.endResetModel()
        self.changed.emit()

    @override
    def rowCount(self, parent: _Cell = _EMPTY) -> int:
        return 0 if parent.isValid() else len(self._notes)

    @override
    def columnCount(self, parent: _Cell = _EMPTY) -> int:
        return 0 if parent.isValid() else len(self._HEADERS)

    @override
    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if (
            role == Qt.ItemDataRole.DisplayRole
            and orientation == Qt.Orientation.Horizontal
            and 0 <= section < len(self._HEADERS)
        ):
            return self._HEADERS[section]
        return None

    @override
    def flags(self, index: _Cell) -> Qt.ItemFlag:
        flags = super().flags(index)
        if index.column() == 0:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    @override
    def data(self, index: _Cell, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid() or not 0 <= index.row() < len(self._notes):
            return None
        note = self._notes[index.row()]
        if role == Qt.ItemDataRole.CheckStateRole and index.column() == 0:
            return Qt.CheckState.Unchecked if note in self.excluded else Qt.CheckState.Checked
        if role == Qt.ItemDataRole.ToolTipRole:
            return _hint(note, self._offset)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignCenter
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        use = "起音候选"
        if note in self.excluded:
            use = "已排除"
        elif note.start_s < self._start:
            use = "延音 · 仅解读"
        elif not is_reliable_onset(note):
            use = "低置信 · 仅解读"
        return (
            "",
            f"{note.start_s + self._offset:.3f}",
            pitch_name(note.pitch),
            str(round(1000 * (note.end_s - note.start_s))),
            str(note.velocity or "未知"),
            f"{note.confidence:.0%}" if note.confidence is not None else "未知",
            use,
        )[index.column()]

    @override
    def setData(self, index: _Cell, value: object, role: int = Qt.ItemDataRole.EditRole) -> bool:
        if role != Qt.ItemDataRole.CheckStateRole or index.column() != 0 or not 0 <= index.row() < len(self._notes):
            return False
        note = self._notes[index.row()]
        keep = value in (Qt.CheckState.Checked, Qt.CheckState.Checked.value)
        if keep == (note not in self.excluded):
            return False
        if keep:
            self.excluded.remove(note)
            self.count += self._counts[note]
        else:
            self.excluded.add(note)
            self.count -= self._counts[note]
        first, last = (0, len(self._notes) - 1) if self._counts[note] > 1 else (index.row(), index.row())
        self.dataChanged.emit(self.index(first, 0), self.index(last, len(self._HEADERS) - 1))
        self.changed.emit()
        return True


class MusicSelectionDialog(QDialog):
    chosen = Signal(object)

    def __init__(
        self,
        index: NoteIndex,
        interval: tuple[float, float],
        offset: float,
        previous: PhraseSelection | None,
        parent: QWidget,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("musicSelectionDialog")
        self.setWindowTitle("选用音符")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(726, 455)
        self._index, self._interval = index, interval
        self.offset = offset
        self._modes = tuple(PhraseFilter)
        self._edits: dict[PhraseFilter, set[TranscribedNote]] = {}
        initial = previous.mode if previous is not None else PhraseFilter.ALL
        self._base = select_phrase(index, interval, initial)
        if previous is not None:
            self._edits[initial] = {n for n in self._base.notes if not previous.accepts(n)}
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 13, 16, 14)
        root.setSpacing(9)
        top = QHBoxLayout()
        root.addLayout(top)
        self._mode = QComboBox()
        self._mode.setObjectName("musicSelectionMode")
        self._mode.setAccessibleName("音符筛选规则")
        self._mode.addItems([m.value for m in self._modes])
        self._mode.setCurrentIndex(self._modes.index(initial))
        self._mode.currentIndexChanged.connect(self._switch)
        top.addWidget(self._mode)
        a, b = interval
        top.addWidget(QLabel(f"节目时间  {a + offset:.3f} – {b + offset:.3f} 秒"))
        top.addStretch()
        self._reset = QPushButton("恢复勾选")
        self._reset.setObjectName("musicRestoreChecks")
        self._reset.setAutoDefault(False)
        self._reset.clicked.connect(self._restore)
        top.addWidget(self._reset)
        self._model = _Candidates(self, offset)
        self._model.changed.connect(self._status)
        table = QTableView()
        table.setAccessibleName("选区音符")
        table.setObjectName("musicSelectionNotes")
        table.setModel(self._model)
        table.verticalHeader().hide()
        table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for column, width in ((0, 56), (1, 106), (6, 138)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            table.setColumnWidth(column, width)
        root.addWidget(table, 1)
        self._summary = QLabel()
        self._summary.setObjectName("musicSelectionSummary")
        self._summary.setWordWrap(True)
        footer = QHBoxLayout()
        root.addLayout(footer)
        footer.addWidget(self._summary, 1)
        cancel = QPushButton("取消")
        cancel.setObjectName("musicSelectionCancel")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        footer.addWidget(cancel)
        self._use = QPushButton()
        self._use.setObjectName("musicSelectionUse")
        self._use.setDefault(True)
        set_widget_semantic_props(self._use, variant="primary", repolish=False)
        self._use.clicked.connect(self._confirm)
        footer.addWidget(self._use)
        self._present()

    def _switch(self, row: int) -> None:
        self._edits[self._base.mode] = self._model.excluded
        self._base = select_phrase(self._index, self._interval, self._modes[row])
        self._present()

    def _present(self) -> None:
        rule = self._base.mode.explanation
        self._mode.setToolTip(rule)
        self._mode.setAccessibleDescription(rule)
        self._model.present(self._base, self._edits.get(self._base.mode, set()))

    def _restore(self) -> None:
        self._model.present(self._base, set())

    def _status(self) -> None:
        count = self._model.count
        candidates = len(self._base.notes)
        text = f"选区 {self._base.total} 个音符"
        if candidates != self._base.total:
            text += f" · 符合规则 {candidates}"
        if candidates != count:
            text += f" · 已排除 {candidates - count}"
        if not self._base.notes:
            text += "　请更换规则或重选乐句"
        elif self._model.has_duplicates:
            text += "　相同音符同步勾选"
        self._summary.setText(text)
        self._use.setEnabled(bool(count))
        self._use.setText(f"选用 {count} 个音符")
        self._reset.setEnabled(bool(self._model.excluded))

    def _confirm(self) -> None:
        if self._model.count:
            self.chosen.emit(self._base.without(frozenset(self._model.excluded)))
            self.accept()
