"""Compact, responsive groups for the bottom dock and narrow inspector."""

from __future__ import annotations

from typing import override

from PySide6.QtCore import Qt
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QBoxLayout,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyleOptionComboBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.icons import load_tabler_pixmap
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import RHINE_PALETTE


class ClipChoice(QComboBox):
    """Make the master's borderless dropdown area recognizable as a choice."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._arrow = QLabel(self)
        self._arrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_widget_semantic_props(self._arrow, role="muted", repolish=False)
        self._arrow.setPixmap(load_tabler_pixmap("chevron-down", size=13, color=RHINE_PALETTE["muted"]))

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        self._arrow.setGeometry(
            self.style().subControlRect(
                QStyle.ComplexControl.CC_ComboBox, option, QStyle.SubControl.SC_ComboBoxArrow, self
            )
        )


class ClipName(QLabel):
    """User-defined labels must never set the inspector's minimum width."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def show_name(self, value: str) -> None:
        self.setToolTip(value)
        self.setAccessibleName(value)
        self.setText(self.fontMetrics().elidedText(value, Qt.TextElideMode.ElideRight, self.contentsRect().width()))

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self.show_name(self.accessibleName())


class ClipPage(QScrollArea):
    """Keep editors alive when the dock changes between columns and a vertical stack."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        body = QWidget(self)
        set_widget_semantic_props(body, role="subpage", repolish=False)
        root = QVBoxLayout(body)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(0)
        self._groups = QHBoxLayout()
        self._groups.setSpacing(8)
        root.addLayout(self._groups)
        root.addStretch()
        self.setWidget(body)

    def section(self, title: str, icon: str) -> QFormLayout:
        card = QFrame(self.widget())
        set_widget_semantic_props(card, role="card", repolish=False)
        self._groups.addWidget(card, 1)
        content = QVBoxLayout(card)
        content.setContentsMargins(12, 10, 12, 12)
        content.setSpacing(9)
        header = QHBoxLayout()
        header.setSpacing(6)
        glyph = QLabel(card)
        set_widget_semantic_props(glyph, role="muted", repolish=False)
        glyph.setPixmap(load_tabler_pixmap(icon, size=17, color=RHINE_PALETTE["accent"]))
        header.addWidget(glyph)
        label = QLabel(title, card)
        set_widget_semantic_props(label, role="card-title", repolish=False)
        header.addWidget(label, 1)
        content.addLayout(header)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(6)
        content.addLayout(form)
        content.addStretch()
        return form

    def finish(self) -> None:
        for form in self.findChildren(QFormLayout):
            for row in range(form.rowCount()):
                item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
                if item is not None and isinstance(label := item.widget(), QLabel):
                    set_widget_semantic_props(label, role="muted", repolish=False)
        for spin in self.findChildren(QAbstractSpinBox):
            # Text entry is one undoable edit. Stepping still commits at once.
            spin.setKeyboardTracking(False)
        for check in self.findChildren(QCheckBox):
            check.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        count = self._groups.count()
        threshold = count * 232 + (count - 1) * self._groups.spacing() + 16
        direction = QBoxLayout.Direction
        self._groups.setDirection(direction.LeftToRight if event.size().width() >= threshold else direction.TopToBottom)
        super().resizeEvent(event)


class ClipTabs(QTabWidget):
    """Show the full tab titles whenever there is room to do so."""

    _TITLES = (
        ("时序与保持", "时序"),
        ("淡入淡出与分组", "过渡"),
        ("灯跟踪 ALC 2.0", "灯跟踪"),
        ("电机与泵预充", "机泵"),
        ("效果与视觉媒体", "效果"),
    )

    def add_page(self, page: ClipPage) -> None:
        page.finish()
        title, _ = self._TITLES[self.count()]
        index = self.addTab(page, title)
        self.setTabToolTip(index, title)
        self.tabBar().setAccessibleTabName(index, title)

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        compact = event.size().width() < 560
        for i in range(self.count()):
            title = self._TITLES[i][int(compact)]
            if title != self.tabText(i):
                self.setTabText(i, title)
        super().resizeEvent(event)
