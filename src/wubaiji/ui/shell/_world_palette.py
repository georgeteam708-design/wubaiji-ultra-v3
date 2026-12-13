"""Stage construction hotbar. The host owns placement, imports and document changes."""

from __future__ import annotations

from functools import partial
from typing import Any, Final

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, QSize, Qt, Signal, Slot
from PySide6.QtGui import (
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QRegion,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from wubaiji.ui.panels.scene3d.catalog import AUXILIARY_BY_KEY
from wubaiji.ui.theme.painting import qcolor
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.widgets.common_chrome import SearchFilterBar

from ._world_palette_controls import HEADER_HEIGHT, Choice, FoldButton, PageTab, SearchButton, ToolButton, ToolStatus
from ._world_palette_motion import DeviceRail, plate
from ._world_palette_search import PaletteEntry, device_entries, filter_devices
from .shortcuts import _is_editable_focus_widget

# Compact display copy only. The keys, accessible names and operations come from the scene library.
_TOOLS: Final = (
    ("projector", "投影机", "视频投射"),
    ("wall", "LED 冰屏", "透明屏幕"),
    ("waterscreen_arc", "弧形水幕", "雾化投影"),
    ("fill", "补光点", "虚拟光源"),
    ("scene_model", "场景模型", "导入文件"),
)
_OPEN: Final = 112
_FILTER_HEIGHT: Final = 33
_PAGES: Final = (("stage", "舞台"), ("devices", "设备库"), ("terrain", "地形"))
_BRUSHES: Final = (
    PaletteEntry("brush:land", "地块", "铺设草地"),
    PaletteEntry("brush:water", "水面", "绘制水域"),
    PaletteEntry("brush:house", "房屋", "单栋建筑"),
    PaletteEntry("brush:village", "村庄", "成组建筑"),
    PaletteEntry("brush:bridge", "桥梁", "跨越水面"),
    PaletteEntry("brush:tree", "林木", "种植树木"),
    PaletteEntry("brush:erase", "擦除", "清除地形"),
)


class WorldPalette(QWidget):
    """Raise component requests only. A model request delegates immediately to the file picker."""

    selected = Signal(str)
    cancelled = Signal()
    _document_changed = Signal()

    def __init__(self, parent: QWidget | None = None, *, ctx: Any = None) -> None:
        super().__init__(parent)
        self._ctx = ctx
        self._page = "stage"
        self._profiles: object = None
        self._entries: tuple[PaletteEntry, ...] = ()
        self._matches: tuple[PaletteEntry, ...] = ()
        self._first = 0
        self._capacity = 1
        self._fixed_shape = QRegion()
        self.setObjectName("world_palette")
        self.setAccessibleName("舞台搭建")
        self.setMinimumWidth(296)
        self.setMaximumWidth(980)
        self.setFixedHeight(_OPEN)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation)
        self._root = QVBoxLayout(self)
        self._root.setContentsMargins(0, 0, 0, 0)
        self._root.setSpacing(0)
        self._top = self._top_row()
        self._root.addLayout(self._top)
        self._row = QHBoxLayout()
        self._row.setContentsMargins(8, 0, 8, 8)
        self._row.setSpacing(5)
        self._root.addLayout(self._row, 1)
        self._tools = [
            self._add_card(i, AUXILIARY_BY_KEY[key], title, detail) for i, (key, title, detail) in enumerate(_TOOLS, 1)
        ]
        self._terrain = [self._add_card(i, card, card.label, card.detail) for i, card in enumerate(_BRUSHES, 1)]
        self._previous = self._arrow(-1)
        self._empty = self._empty_row()
        self._row.addWidget(self._empty, 1)
        # Bind only the current page. A project can have thousands of profiles.
        self._rail = DeviceRail(self)
        self._row.addWidget(self._rail, 1)
        self._slots = [self._add_card(i, PaletteEntry("", "", ""), "", "", rail=self._rail) for i in range(1, 6)]
        self._next = self._arrow(1)
        self._rail.moved.connect(self._apply_shape)
        self._sync_page()
        if parent is not None:
            # StageWorld also owns the viewport. Listen only for keys left unhandled by
            # the focused widget and the host's configurable shortcuts.
            parent.installEventFilter(self)
        if ctx is not None:
            self._document_changed.connect(self._sync_profiles)
            unsubscribe = ctx.session.subscribe_changes(lambda _doc: self._document_changed.emit())
            self.destroyed.connect(unsubscribe)

    @property
    def page(self) -> str:
        return self._page

    def _empty_row(self) -> QWidget:
        box = QWidget(self)
        box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        set_widget_semantic_props(box, role="empty-state", repolish=False)
        layout = QHBoxLayout(box)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label = QLabel("没有匹配的设备", box)
        label.setObjectName("world_empty")
        set_widget_semantic_props(label, role="muted", repolish=False)
        layout.addWidget(label)
        reset = QToolButton(box)
        reset.setObjectName("world_devices_reset")
        reset.setText("清除筛选")
        reset.setCursor(Qt.CursorShape.PointingHandCursor)
        set_widget_semantic_props(reset, role="tool", repolish=False)
        reset.clicked.connect(self._reset_filter)
        layout.addWidget(reset)
        return box

    def _top_row(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(8, 0, 4, 0)
        row.setSpacing(4)
        self._tabs = QButtonGroup(self)
        self._pages: dict[str, PageTab] = {}
        for page, text in _PAGES:
            tab = PageTab(page, text, self)
            tab.setChecked(page == self._page)
            self._tabs.addButton(tab)
            self._pages[page] = tab
            tab.clicked.connect(partial(self.show_page, page))
            row.addWidget(tab)
        self._filters = QWidget(self)
        set_widget_semantic_props(self._filters, role="search-bar", repolish=False)
        self._filters.setFixedHeight(_FILTER_HEIGHT)
        self._build_filters()
        row.addWidget(self._filters)
        self._header = FoldButton(self)
        self._header.clicked.connect(self._fold)
        self._status = ToolStatus(self._header, self)
        self._status.clicked.connect(self._reveal)
        self._status.hide()
        row.addWidget(self._status, 1)
        row.addStretch()
        self._jump = SearchButton(self)
        self._jump.clicked.connect(self._find)
        row.addWidget(self._jump)
        row.addWidget(self._header)
        return row

    def _build_filters(self) -> None:
        row = QHBoxLayout(self._filters)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(5)
        self._origin = QComboBox(self._filters)
        self._origin.setObjectName("world_device_group")
        self._origin.setAccessibleName("设备来源")
        self._origin.setFixedSize(81, 27)
        self._origin.addItem("全部 ▾", "")
        self._origin.addItem("工程 ▾", "工程")
        self._origin.addItem("已安装 ▾", "设备库")
        self._origin.addItem("内置 ▾", "内置")
        self._origin.currentIndexChanged.connect(self._filter)
        self._origin.installEventFilter(self)
        row.addWidget(self._origin)
        self._bar = SearchFilterBar(parent=self._filters)
        self._search = self._bar.line_edit
        self._search.setObjectName("world_device_filter")
        self._search.setAccessibleName("搜索设备、水型或编号")
        self._search.setToolTip("按 / 搜索名称、编号、水型或通道，例如「水下灯 6CH」\n空格组合条件，回车选取本组首项")
        self._search.setFixedHeight(27)
        self._search.textChanged.connect(self._filter)
        self._search.returnPressed.connect(self._submit)
        row.addWidget(self._bar, 1)
        self._range = QLabel(self._filters)
        self._range.setObjectName("world_device_range")
        self._range.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_widget_semantic_props(self._range, role="muted", repolish=False)
        row.addWidget(self._range)

    def _add_card(
        self, number: int, item: Choice, title: str, detail: str, *, rail: DeviceRail | None = None
    ) -> ToolButton:
        button = ToolButton(number, item, title, detail, rail or self)
        button.clicked.connect(partial(self._choose, button))
        button.navigate.connect(partial(self._move_focus, button))
        if rail is None:
            self._row.addWidget(button, 1)
        else:
            button.pressed.connect(rail.hold)
            button.released.connect(rail.release)
        return button

    def _arrow(self, direction: int) -> QToolButton:
        arrow = QToolButton(self)
        forward = direction > 0
        arrow.setObjectName("world_devices_next" if forward else "world_devices_previous")
        arrow.setAccessibleName("下一组设备" if forward else "上一组设备")
        arrow.setToolTip("下一组 · PgDn" if forward else "上一组 · PgUp")
        arrow.setArrowType(Qt.ArrowType.RightArrow if forward else Qt.ArrowType.LeftArrow)
        arrow.setCursor(Qt.CursorShape.PointingHandCursor)
        arrow.setFixedSize(30, 48)
        set_widget_semantic_props(arrow, role="tool", repolish=False)
        arrow.clicked.connect(partial(self._scroll, direction))
        self._row.addWidget(arrow)
        return arrow

    def show_page(self, page: str) -> None:
        """Switch shelves, cancelling any active gesture before exposing another tool."""
        if page not in self._pages:
            raise ValueError("未知的建造分类")
        if page != self._page:
            self._cancel()
        self._page = self._status.page = page
        self._pages[page].setChecked(True)
        self._header.setChecked(False)
        self._fold(False)
        if page == "devices":
            self._load_devices()

    def _sync_page(self) -> None:
        expanded = not self._header.isChecked()
        for card in self._tools:
            card.setVisible(expanded and self._page == "stage")
        for card in self._terrain:
            card.setVisible(expanded and self._page == "terrain")
        self._fit()
        self._status.update()

    def _fit(self) -> None:
        folded = self._header.isChecked()
        devices = not folded and self._page == "devices"
        w = self.width()
        separate = devices and w < 560
        for tab in self._pages.values():
            tab.fit(w >= (740 if devices and not separate else 440))
        if separate and self._top.indexOf(self._filters) >= 0:
            self._top.removeWidget(self._filters)
            self._root.insertWidget(1, self._filters, 0, Qt.AlignmentFlag.AlignHCenter)
        elif not separate and self._root.indexOf(self._filters) >= 0:
            self._root.removeWidget(self._filters)
            self._top.insertWidget(len(self._pages), self._filters)
        self._filters.setVisible(devices)
        self._jump.setVisible(w >= 715 and self._page != "devices")
        self._header.setFixedWidth(32 if w < 440 or (devices and not separate and w < 815) else 64)
        if devices:
            span = w - 16 if separate else min(410, 286 + (w - 560) // 3)
            self._filters.setFixedWidth(span)
            self._bar.set_placeholder("搜索名称、编号或通道" if span >= 370 else "搜索设备")
        self._sync_devices()
        target = HEADER_HEIGHT if folded else _OPEN + (_FILTER_HEIGHT if separate else 0)
        if self.height() != target:
            self.setFixedHeight(target)

    @Slot()
    def _sync_profiles(self) -> None:
        if self._page == "devices" and self._profiles is not self._ctx.session.document.fixture_profiles:
            self._load_devices()

    def _load_devices(self) -> None:
        if self._ctx is not None:
            self._profiles = self._ctx.session.document.fixture_profiles
        self._entries = device_entries(self._ctx)
        self._filter()

    @Slot()
    def _filter(self) -> None:
        self._rail.reset()
        self._first = 0
        self._matches = filter_devices(self._entries, self._search.text(), self._origin.currentData())
        current = self._status.current
        if current and current.key.startswith("fixture:"):
            index = next((i for i, item in enumerate(self._matches) if item.key == current.key), None)
            if index is None:
                self._cancel()
            else:
                self._status.set_current(self._matches[index])
                self._first = index // self._capacity * self._capacity
        self._sync_devices()

    def _reset_filter(self) -> None:
        with QSignalBlocker(self._origin):
            self._origin.setCurrentIndex(0)
        if self._search.text():
            self._search.clear()
        else:
            self._filter()
        self._search.setFocus()

    def _submit(self) -> None:
        if self._matches:
            button = self._slots[0]
            button.setFocus()
            if not button.isChecked():
                button.click()

    def _sync_devices(self) -> None:
        enabled = self._page == "devices" and not self._header.isChecked()
        self._empty.setVisible(enabled and not self._matches)
        capacity = max(1, min(len(self._slots), (self.width() - 92) // 163))
        current = self._status.current
        if self._page == "devices" and capacity != self._capacity:
            # Anchor a visible selection when the host narrows. Never scan the library on resize.
            visible = self._matches[self._first : self._first + self._capacity]
            anchor = next((i for i, item in enumerate(visible, self._first) if item is current), self._first)
            self._first = anchor // capacity * capacity
        self._capacity = capacity
        total = len(self._matches)
        self._first = min(self._first, max(0, total - capacity))
        last = min(total, self._first + capacity)
        bounds = str(last) if last - self._first <= 1 else f"{self._first + 1}–{last}"
        self._range.setText(f"{bounds} / {total}" if total else "0 项")
        self._previous.setVisible(enabled and total > capacity)
        self._next.setVisible(enabled and total > capacity)
        self._previous.setEnabled(self._first > 0)
        self._next.setEnabled(last < total)
        for i, slot in enumerate(self._slots, self._first):
            active = enabled and i < last
            if active:
                item = self._matches[i]
                if slot.card is not item or not slot.objectName():
                    slot.bind(item, item.label, item.detail)
                slot.setChecked(current is item)
            else:
                slot.setObjectName("")
                slot.setChecked(False)
            slot.setVisible(active)
        self._rail.show_cards(self._slots[: last - self._first] if enabled else [])

    def _visible_cards(self) -> list[ToolButton]:
        if self._page == "devices":
            return self._slots[: min(self._capacity, len(self._matches))]
        return self._terrain if self._page == "terrain" else self._tools

    def _reveal(self) -> None:
        current = self._status.current
        if self._page != "devices" or current is None:
            self._header.click()
            return
        if self._header.isChecked():
            self._header.click()
        self._rail.reset()
        index = self._matches.index(current)
        self._first = index // self._capacity * self._capacity
        self._sync_devices()
        self._slots[index - self._first].setFocus()

    def _move_focus(self, tool: ToolButton, direction: int) -> None:
        cards = self._visible_cards()
        cards[(tool.number - 1 + direction) % len(cards)].setFocus(Qt.FocusReason.TabFocusReason)

    def _find(self) -> None:
        if self._page != "devices":
            self.show_page("devices")
        elif self._header.isChecked():
            self._header.click()
        self._search.setFocus()
        self._search.selectAll()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if watched is self._origin:
            if isinstance(event, QWheelEvent) and QApplication.activePopupWidget() is None:
                self.wheelEvent(event)
                return True
            return False
        if event.type() == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
            return self._handle_key(event)
        return False

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if not self._handle_key(event):
            super().keyPressEvent(event)

    def _handle_key(self, event: QKeyEvent) -> bool:
        if not self.isVisible() or not self.isEnabled() or event.modifiers() != Qt.KeyboardModifier.NoModifier:
            return False
        key = event.key()
        if self._search.hasFocus() and key == Qt.Key.Key_Escape:
            if self._search.text():
                self._search.clear()
            else:
                self._pages["devices"].setFocus()
        elif not self._search.hasFocus() and _is_editable_focus_widget(QApplication.focusWidget()):
            return False
        elif key == Qt.Key.Key_Slash and not self._search.hasFocus():
            if not event.isAutoRepeat():
                self._find()
        elif self._header.isChecked():
            return False
        elif self._page == "devices" and key in (Qt.Key.Key_PageUp, Qt.Key.Key_PageDown):
            self._scroll(-1 if key == Qt.Key.Key_PageUp else 1)
        elif Qt.Key.Key_1 <= key <= Qt.Key.Key_7 and not self._search.hasFocus():
            index = key - Qt.Key.Key_1
            cards = self._visible_cards()
            if index >= len(cards):
                return False
            if not event.isAutoRepeat():
                cards[index].click()
        else:
            return False
        event.accept()
        return True

    def _scroll(self, direction: int) -> None:
        self._rail.clear_wheel()
        self._page_by(direction)

    def _page_by(self, pages: int) -> None:
        if not pages or self._rail.held():
            return
        # The last group may overlap its predecessor to fill the row. Align
        # navigation to group boundaries so going back restores the same cards.
        capacity = self._capacity
        index = (self._first + capacity - 1) // capacity
        target = max(0, min((index + pages) * capacity, len(self._matches) - capacity))
        if self._first == target:
            return
        self._first = target
        self._sync_devices()
        self._rail.slide(pages)

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()
        self._root.activate()
        self._shape()

    def event(self, event: QEvent) -> bool:
        handled = super().event(event)
        if event.type() in (QEvent.Type.Show, QEvent.Type.LayoutRequest) and self.isVisible():
            self._shape()
        return handled

    def _shape(self) -> None:
        # Only the three related category tabs share a plate. The scene owns all other gaps.
        tabs = self._pages["stage"].geometry().united(self._pages["terrain"].geometry())
        shape = plate(tabs.adjusted(-1, -2, 1, 2))
        for item in (self._status, self._header, self._jump, self._filters):
            if not item.isHidden():
                inset = 4 if item in (self._status, self._header) else 2 if item is self._filters else 0
                shape |= plate(item.geometry().adjusted(0, inset, 0, -inset))
        for item in (self._previous, self._next, self._empty, *self._tools, *self._terrain):
            if not item.isHidden():
                shape |= plate(item.geometry())
        self._fixed_shape = shape
        self._apply_shape()

    @Slot()
    def _apply_shape(self) -> None:
        shape = self._fixed_shape
        if not self._rail.isHidden():
            shape = shape.united(self._rail.visible_slots())
        if not shape.isEmpty() and shape != self.mask():
            self.setMask(shape)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        if self._page == "devices" and not self._header.isChecked():
            self._page_by(self._rail.wheel_steps(event))
            event.accept()
            return
        super().wheelEvent(event)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(880, self.height())

    def _fold(self, folded: bool) -> None:
        self._row.setContentsMargins(8, 0, 8, 0 if folded else 8)
        action = "展开" if folded else "收起"
        self._header.setText(action)
        self._header.setAccessibleName(f"{action}舞台搭建栏")
        self._sync_page()
        self.updateGeometry()

    def _choose(self, tool: ToolButton) -> None:
        if self._status.current is not None and self._status.current.key == tool.card.key:
            self._cancel()
            return
        if tool.card.key == "scene_model":
            self._cancel()
        else:
            self.clear_selection()
            tool.setChecked(True)
            self._status.set_current(tool.card)
            self._status.show()
        self.selected.emit(tool.card.key)

    def clear_selection(self) -> None:
        """Synchronise after placement, viewport cancellation or tool changes without re-emitting."""
        for tool in (*self._tools, *self._terrain, *self._slots):
            tool.setChecked(False)
        self._status.set_current(None)
        self._status.hide()

    def _cancel(self) -> None:
        if self._status.current is not None:
            self.clear_selection()
            self.cancelled.emit()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.RightButton:
            self._cancel()
            event.accept()
            return
        super().mousePressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setClipRegion(self.mask())
            p.fillRect(event.rect(), qcolor("surface"))
