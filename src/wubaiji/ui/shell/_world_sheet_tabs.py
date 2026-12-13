"""A single row of sibling tools for the stage drawer. The host owns panel activation."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QEvent, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QFontMetrics, QKeyEvent, QPainter, QPaintEvent, QPen, QResizeEvent, QWheelEvent
from PySide6.QtWidgets import QSizePolicy, QToolButton, QWidget

from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.painting import chamfer_path, qcolor, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from ._world_home import Key

type _Tools = tuple[tuple[str, str, str], ...]
_GAP = 4
_COMPACT = 108
_NAVIGATION = (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End)
_TAB_KEYS = (*_NAVIGATION, Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter)
_PLAIN = (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier)


class _Tab(Key):
    def __init__(self, strip: SheetTabs, pid: str, title: str, icon: str) -> None:
        super().__init__(title, icon, strip, self._request)
        self.strip = strip
        self.pid = pid
        self.setObjectName(f"worldSheetTab_{pid}")
        self.setIcon(self.glyph if not self.glyph.isNull() else load_tabler_icon("layout-sidebar", size=18))
        self.setCheckable(True)
        self.setToolTip(title)
        self.setAccessibleDescription("左右键浏览，回车切换工具")
        self.caption = ui_font(9.5, bold=True)
        self.preferred = min(212, max(86, QFontMetrics(self.caption).horizontalAdvance(title) + 48))

    def nextCheckState(self) -> None:  # noqa: N802
        # A request may fail to load a panel. Only set_tools confirms the change.
        return

    def _request(self) -> None:
        if not self.isChecked():
            self.strip.requested.emit(self.pid)

    def event(self, event: QEvent) -> bool:
        # Reserve navigation and confirmation before window shortcuts (Home, Space) fire.
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and isinstance(event, QKeyEvent)
            and event.modifiers() in _PLAIN
            and event.key() in _TAB_KEYS
        ):
            event.accept()
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in _TAB_KEYS and event.modifiers() not in _PLAIN:
            event.ignore()
            return
        if event.key() in _NAVIGATION:
            self.strip.navigate(self, event.key())
            event.accept()
            return
        super().keyPressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            active = self.isChecked()
            box = QRectF(self.rect()).adjusted(0.5, 1.5, -0.5, -1.5)
            path = chamfer_path(box, 6)
            p.fillPath(path, qcolor("selected_soft" if active else "surface"))
            hot = float(self._hover.currentValue() or 0)
            if hot or self.isDown():
                p.fillPath(path, qcolor("selected_strong", 165 if self.isDown() else int(96 * hot)))
            p.strokePath(path, QPen(qcolor("brand_orange" if active else "hairline"), 1))
            if active:
                p.fillRect(QRectF(8, box.bottom() - 2, self.width() - 16, 3), qcolor("brand_orange"))
            if self.hasFocus():
                ring = chamfer_path(box.adjusted(3, 3, -3, -3), 4)
                p.strokePath(ring, QPen(qcolor("focus_ring"), 1, Qt.PenStyle.DotLine))
            p.setFont(self.caption)
            p.setPen(qcolor("accent_pressed" if active else "ink"))
            offset = 24 if self.width() >= 64 else 0
            title = p.fontMetrics().elidedText(
                self.text(), Qt.TextElideMode.ElideRight, max(0, self.width() - offset - 14)
            )
            if offset:
                x = (self.width() - p.fontMetrics().horizontalAdvance(title) - offset) // 2
                self.icon().paint(p, QRect(x, 10, 18, 18))
            p.drawText(self.rect().adjusted(offset, 0, 0, 0), Qt.AlignmentFlag.AlignCenter, title)


class SheetTabs(QWidget):
    """Keep the selected tool in view on resize. Browsing hidden tools never mounts them."""

    requested = Signal(str)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("worldSheetTabs")
        self.setAccessibleName("同组工具")
        self.setFixedHeight(42)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._tools: _Tools = ()
        self._tabs: list[_Tab] = []
        self._first = self._selected = 0
        self._capacity = 1
        self._previous = self._arrow(-1)
        self._next = self._arrow(1)

    def _arrow(self, step: int) -> QToolButton:
        button = QToolButton(self)
        button.setObjectName("worldSheetPrevious" if step < 0 else "worldSheetNext")
        button.setAccessibleName("上一页工具" if step < 0 else "下一页工具")
        button.setToolTip(button.accessibleName())
        button.setArrowType(Qt.ArrowType.LeftArrow if step < 0 else Qt.ArrowType.RightArrow)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        set_widget_semantic_props(button, role="tool", repolish=False)
        button.clicked.connect(partial(self._page, step))
        button.hide()
        return button

    def set_tools(self, tools: _Tools, active: str) -> None:
        if tools != self._tools:
            for button in self._tabs:
                button.hide()
                button.setObjectName("")
                button.deleteLater()
            self._tools = tools
            self._tabs = [_Tab(self, *tool) for tool in tools]
            self._first = 0
        self._selected = 0
        for i, tab in enumerate(self._tabs):
            tab.setChecked(tab.pid == active)
            if tab.isChecked():
                self._selected = i
        self._arrange(self._selected)

    def _arrange(self, reveal: int) -> None:
        count = len(self._tabs)
        width = self.width()
        paged = count > 1 and sum(min(t.preferred, _COMPACT) + _GAP for t in self._tabs) > width + _GAP
        gutter = min(34, width // 4) if paged else 0
        available = width - 2 * gutter
        self._capacity = max(1, (available + _GAP) // (_COMPACT + _GAP)) if paged else max(1, count)
        self._first = max(0, min(self._first, reveal, count - self._capacity))
        self._first = max(self._first, reveal - self._capacity + 1)
        end = self._first + self._capacity
        for arrow, x in ((self._previous, 0), (self._next, width - gutter + _GAP)):
            arrow.setVisible(paged)
            if paged:
                arrow.setGeometry(x, 4, max(0, gutter - _GAP), 34)
        self._previous.setEnabled(self._first > 0)
        self._next.setEnabled(end < count)

        visible = self._tabs[self._first : end]
        widths = [min(tab.preferred, _COMPACT) for tab in visible]
        extra = available - _GAP * (len(visible) - 1) - sum(widths)
        for i, tab in enumerate(visible):
            grow = min(extra, tab.preferred - widths[i])
            widths[i] += grow
            extra -= grow
        x = gutter
        for i, tab in enumerate(self._tabs):
            shown = self._first <= i < end
            tab.setVisible(shown)
            if shown:
                stop = reveal if self._first <= reveal < end else self._first
                tab.setFocusPolicy(Qt.FocusPolicy.StrongFocus if i == stop else Qt.FocusPolicy.ClickFocus)
                span = widths[i - self._first] + min(30, extra // len(visible))
                tab.setGeometry(x, 2, span, 38)
                x += span + _GAP

    def navigate(self, origin: _Tab, key: int) -> None:
        if key in (Qt.Key.Key_Home, Qt.Key.Key_End):
            target = 0 if key == Qt.Key.Key_Home else len(self._tabs) - 1
        else:
            delta = -1 if key == Qt.Key.Key_Left else 1
            target = (self._tabs.index(origin) + delta) % len(self._tabs)
        self._arrange(target)
        self._tabs[target].setFocus(Qt.FocusReason.TabFocusReason)

    def _page(self, step: int) -> None:
        self._first = max(0, min(self._first + step * self._capacity, len(self._tabs) - self._capacity))
        self._arrange(self._first)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.angleDelta().y() or event.angleDelta().x()
        if delta and self._capacity < len(self._tabs):
            self._page(-1 if delta > 0 else 1)
        event.accept()

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        self._arrange(self._selected)
