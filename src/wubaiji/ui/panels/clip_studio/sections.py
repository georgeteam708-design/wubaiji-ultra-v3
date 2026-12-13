"""Compact, responsive groups for the bottom dock and narrow inspector."""

from __future__ import annotations

from collections.abc import Callable
from typing import override

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QIcon, QResizeEvent, QShowEvent
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyleOptionComboBox,
    QTabBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.theme.icons import load_tabler_icon, load_tabler_pixmap
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import RHINE_PALETTE


class ClipPrompt(QWidget):
    """Resolve the current host on demand as ADS lends this widget to the stage."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        set_widget_semantic_props(self, role="subpage", repolish=False)
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(10)
        self._hint = QLabel("选择要编辑的片段", self)
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        guidance = "在时间线或极简时间线中单击一个片段，即可调整时序、过渡、灯光、机泵与效果。"
        self._hint.setToolTip(guidance)
        self._hint.setAccessibleDescription(guidance)
        set_widget_semantic_props(self._hint, role="card-title", repolish=False)
        layout.addWidget(self._hint)
        self._open = QPushButton(load_tabler_icon("timeline-event", size=16), "打开时间线", self)
        self._open.setObjectName("clipOpenTimeline")
        self._open.setMinimumHeight(30)
        self._open.setToolTip(guidance)
        self._open.clicked.connect(self._open_timeline)
        set_widget_semantic_props(self._open, variant="primary", repolish=False)
        layout.addWidget(self._open, 0, Qt.AlignmentFlag.AlignCenter)

    def _route(self) -> Callable[[str], object] | None:
        window = self.window()
        registry = getattr(window, "registry", None)
        if registry is not None and not registry.has_plugin_widget("timeline"):
            return None
        world = getattr(window, "world", None)
        if world is not None and world.active:
            return world.show_tool
        host = getattr(window, "dock_host", None)
        return host.focus_panel if host is not None else None

    def _open_timeline(self) -> None:
        if route := self._route():
            route("timeline")

    @override
    def showEvent(self, event: QShowEvent) -> None:
        self._open.setVisible(self._route() is not None)
        super().showEvent(event)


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
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(0)
        self._groups = QGridLayout()
        self._groups.setSpacing(6)
        self._cards: list[QFrame] = []
        self._options: list[tuple[QCheckBox, str, str]] = []
        self._columns = 1
        self._inset = 10
        root.addLayout(self._groups)
        root.addStretch()
        self.setWidget(body)

    def section(self, title: str, icon: str, *, summary: QLabel | None = None) -> QFormLayout:
        card = QFrame(self.widget())
        set_widget_semantic_props(card, role="card", repolish=False)
        self._groups.addWidget(card, len(self._cards), 0)
        self._cards.append(card)
        content = QVBoxLayout(card)
        content.setContentsMargins(self._inset, 7, self._inset, 8)
        content.setSpacing(6)
        header = QHBoxLayout()
        header.setSpacing(6)
        glyph = QLabel(card)
        set_widget_semantic_props(glyph, role="muted", repolish=False)
        glyph.setPixmap(load_tabler_pixmap(icon, size=17, color=RHINE_PALETTE["accent"]))
        header.addWidget(glyph)
        label = QLabel(title, card)
        set_widget_semantic_props(label, role="card-title", repolish=False)
        header.addWidget(label, 1)
        if summary is not None:
            header.addWidget(summary)
        content.addLayout(header)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        form.setHorizontalSpacing(8)
        form.setVerticalSpacing(5)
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
            title = check.text()
            wrapped = title.replace(" (", "\n(").replace("（", "\n（")
            if wrapped != title:
                check.setAccessibleName(title)
                self._options.append((check, title, wrapped))

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        # A vertical bar can resize the viewport again. Reserve its width to avoid oscillation.
        count = len(self._cards)
        available = self.width() - self.verticalScrollBar().sizeHint().width() - 12
        gap = self._groups.spacing()
        columns = min(count, max(1, (available + gap) // (232 + gap)))
        inset = 4 if available < 232 else 10
        if self._inset != inset:
            self._inset = inset
            for card in self._cards:
                if layout := card.layout():
                    layout.setContentsMargins(inset, 7, inset, 8)
        if columns and self._options:
            # Keep the full qualifier on a second line if it would widen the inspector.
            inner = (available + gap) // columns - gap - 2 * (inset + 1)
            for check, title, wrapped in self._options:
                indicator = check.style().pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth, None, check)
                text = wrapped if check.fontMetrics().horizontalAdvance(title) + indicator + 8 > inner else title
                if check.text() != text:
                    check.setText(text)
        if columns and columns != self._columns:
            self._columns = columns
            for card in self._cards:
                self._groups.removeWidget(card)
            for i, card in enumerate(self._cards):
                row, col = divmod(i, columns)
                span = columns - col if i == count - 1 else 1
                self._groups.addWidget(card, row, col, 1, span)
                self._groups.setColumnStretch(i, int(i < columns))
        super().resizeEvent(event)


class _ClipTabBar(QTabBar):
    """Qt normally reserves extra text space even for a tab with only a glyph."""

    @override
    def tabSizeHint(self, index: int) -> QSize:
        hint = super().tabSizeHint(index)
        if not self.tabText(index):
            hint.setWidth(min(48, hint.width()))
        return hint

    @override
    def minimumTabSizeHint(self, index: int) -> QSize:
        return self.tabSizeHint(index)


class ClipTabs(QTabWidget):
    """Show the full tab titles whenever there is room to do so."""

    _TITLES = (
        ("时序与保持", "时序", "clock"),
        ("淡入淡出与分组", "过渡", "wave-sine"),
        ("灯跟踪 ALC 2.0", "灯跟踪", "bulb"),
        ("电机与泵预充", "机泵", "gauge"),
        ("效果与视觉媒体", "效果", "sparkles"),
    )

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setTabBar(_ClipTabBar(self))
        self.setIconSize(QSize(14, 14))
        self._font_key = ""
        self._full_width = self._short_width = 0

    def add_page(self, page: ClipPage) -> None:
        page.finish()
        title = self._TITLES[self.count()][0]
        index = self.addTab(page, title)
        self.setTabToolTip(index, title)
        self.tabBar().setAccessibleTabName(index, title)

    def _labels(self, *, compact: bool, icons: bool = False) -> None:
        for i in range(self.count()):
            full, short, icon = self._TITLES[i]
            title = "" if icons else short if compact else full
            if title != self.tabText(i):
                self.setTabText(i, title)
                self.setTabIcon(i, load_tabler_icon(icon, size=14) if icons else QIcon())

    @override
    def resizeEvent(self, event: QResizeEvent) -> None:
        bar = self.tabBar()
        font_key = bar.font().key()
        if font_key != self._font_key:
            # Measure the styled bar only when text metrics change, never for each pixel of a resize.
            self._font_key = font_key
            self._labels(compact=False)
            self._full_width = bar.sizeHint().width()
            self._labels(compact=True)
            self._short_width = bar.sizeHint().width()
        width = event.size().width()
        self._labels(compact=width < self._full_width, icons=width < self._short_width)
        super().resizeEvent(event)
