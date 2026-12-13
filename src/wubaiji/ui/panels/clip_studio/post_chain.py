"""Compact, ordered post-processing controls for the active clip."""

from __future__ import annotations

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QHeaderView,
    QLabel,
    QStackedLayout,
    QStyleOptionHeader,
    QTreeWidget,
    QTreeWidgetItem,
    QWidget,
)

from wubaiji.domain.effects import ClipPostProgram
from wubaiji.domain.enums import CHANNEL_LABELS
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class _ChainHeader(QHeaderView):
    """Keep model and accessibility labels intact when the dock needs two lines."""

    def __init__(self, parent: QTreeWidget) -> None:
        super().__init__(Qt.Orientation.Horizontal, parent)
        self.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.setStretchLastSection(False)
        self.sectionResized.connect(self.updateGeometry)

    def resizeEvent(self, event: QResizeEvent, /) -> None:  # noqa: N802
        super().resizeEvent(event)
        if self.count() == 2:
            self.resizeSection(1, min(event.size().width() // 2, max(92, self.sectionSizeHint(1))))

    def _wraps(self, column: int) -> bool:
        return 0 < self.sectionSize(column) < self.sectionSizeHint(column)

    def sizeHint(self) -> QSize:  # noqa: N802
        hint = super().sizeHint()
        if any(self._wraps(index) for index in range(self.count())):
            hint.setHeight(hint.height() + self.fontMetrics().lineSpacing())
        return hint

    def initStyleOptionForIndex(self, option: QStyleOptionHeader, column: int, /) -> None:  # noqa: N802
        super().initStyleOptionForIndex(option, column)
        if self._wraps(column):
            option.text = option.text.replace(" / ", " /\n").replace("输出通道", "输出\n通道")


class PostChain(QWidget):
    """Show the supplied chain, requesting toggles by zero-based program index."""

    toggled = Signal(int)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._programs: tuple[ClipPostProgram, ...] = ()
        self.setMinimumHeight(110)
        self.setMaximumHeight(140)
        self._stack = QStackedLayout(self)
        self._stack.setContentsMargins(0, 0, 0, 0)
        self._empty = QLabel("当前片段没有后处理程序", self)
        self._empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_widget_semantic_props(self._empty, role="muted", repolish=False)
        self._stack.addWidget(self._empty)

        tree = self._tree = QTreeWidget(self)
        tree.setObjectName("clipPostChain")
        tree.setAccessibleName("后处理程序及输出通道")
        header = _ChainHeader(tree)
        tree.setHeader(header)
        tree.setHeaderLabels(["启用 / 程序", "输出通道"])
        header_item = tree.headerItem()
        if header_item is not None:
            for column in range(tree.columnCount()):
                header_item.setToolTip(column, header_item.text(column))
        tree.setRootIsDecorated(False)
        tree.setUniformRowHeights(True)
        tree.setAlternatingRowColors(True)
        tree.setSelectionMode(QTreeWidget.SelectionMode.NoSelection)
        tree.setEditTriggers(QTreeWidget.EditTrigger.NoEditTriggers)
        tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        tree.itemChanged.connect(self._on_changed)
        self._stack.addWidget(tree)

    def set_programs(self, programs: tuple[ClipPostProgram, ...]) -> None:
        """Reconcile rows in place, preserving scroll position and keyboard focus."""
        if programs == self._programs:
            return
        with QSignalBlocker(self._tree):
            while self._tree.topLevelItemCount() > len(programs):
                self._tree.takeTopLevelItem(self._tree.topLevelItemCount() - 1)
            for index, program in enumerate(programs):
                if index < len(self._programs) and program == self._programs[index]:
                    continue
                item = self._tree.topLevelItem(index)
                if item is None:
                    item = QTreeWidgetItem(self._tree)
                    item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setSizeHint(0, QSize(0, 28))
                summary = "、".join(
                    CHANNEL_LABELS[code].removesuffix(f" {code.capitalize()}") for code in program.outputs
                )
                item.setText(0, f"{index + 1:02d}  {program.name}")
                item.setCheckState(0, Qt.CheckState.Checked if program.enabled else Qt.CheckState.Unchecked)
                item.setText(1, summary)
                item.setToolTip(0, program.name)
                item.setToolTip(1, "、".join(CHANNEL_LABELS[code] for code in program.outputs))
            self._programs = programs
        self._stack.setCurrentWidget(self._tree if programs else self._empty)

    def _on_changed(self, item: QTreeWidgetItem, column: int) -> None:
        if column != 0:
            return
        index = self._tree.indexOfTopLevelItem(item)
        if not 0 <= index < len(self._programs):
            return
        current = Qt.CheckState.Checked if self._programs[index].enabled else Qt.CheckState.Unchecked
        if item.checkState(0) == current:
            return
        # Only the next model snapshot can confirm a toggle, including after a rejected edit.
        with QSignalBlocker(self._tree):
            item.setCheckState(0, current)
        self.toggled.emit(index)
