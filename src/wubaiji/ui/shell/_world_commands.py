"""An in-stage command browser backed by the existing actions and their submenus."""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import QAction, QKeyEvent, QPainter, QPaintEvent, QPen, QRegion, QResizeEvent
from PySide6.QtWidgets import QAbstractButton, QFrame, QMenu, QScrollArea, QWidget

from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.motion import DURATION_FOCUS_MS, DURATION_POPUP_MS, should_freeze_ui_motion
from wubaiji.ui.theme.painting import chamfer_path, qcolor

from ._world_commands_guard import CommandGuard
from ._world_commands_paint import paint_body, paint_header, paint_row
from ._world_home import Key, raised
from ._world_hud import HudKey
from ._world_live import LiveAction

_NAV = frozenset(
    (
        Qt.Key.Key_Left,
        Qt.Key.Key_Right,
        Qt.Key.Key_Up,
        Qt.Key.Key_Down,
        Qt.Key.Key_Home,
        Qt.Key.Key_End,
        Qt.Key.Key_PageUp,
        Qt.Key.Key_PageDown,
        Qt.Key.Key_Tab,
        Qt.Key.Key_Backtab,
        Qt.Key.Key_Escape,
        Qt.Key.Key_Backspace,
        Qt.Key.Key_Space,
        Qt.Key.Key_Return,
        Qt.Key.Key_Enter,
    )
)
_PANEL_PREFIX = "menu_action_panel_toggle_"
_HEADER = 42
_INSET = 8
_STEP = 40


def _caption(text: str) -> str:
    return re.sub(r"\(&[A-Za-z]\)", "", text).replace("&", "").strip()


def _branch_symbol(label: str) -> str:
    return {
        "设置": "settings",
        "文件": "folder-open",
        "编辑": "edit",
        "视图": "eye",
        "面板": "layout-grid",
        "传输": "player-play",
        "网络": "network",
        "AI": "message-chatbot",
        "帮助": "help-circle",
        "导入": "file-import",
        "导出": "file-export",
        "工作区布局": "layout",
        "三维渲染模式": "box",
    }.get(label, "")


class _HeaderKey(QAbstractButton):
    def __init__(self, parent: QWidget, label: str, callback: Callable[[], None]) -> None:
        super().__init__(parent)
        self.setAccessibleName(label)
        self.setText(label)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(40, _HEADER)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.clicked.connect(callback)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        if self.underMouse() or self.isDown():
            with QPainter(self) as p:
                path = chamfer_path(QRectF(self.rect()).adjusted(5, 6, -5, -5), 5)
                p.fillPath(path, qcolor("brand_orange", 65 if self.isDown() else 32))


class CommandButton(Key):
    """Mirror a QAction without assigning its shortcut a second time."""

    def __init__(self, page: QWidget, deck: CommandDeck, action: QAction, divider: bool) -> None:
        super().__init__(_caption(action.text()), "", page, self._activate)
        self.action = action
        self.divider = divider
        self.deck = deck
        self.setObjectName(action.objectName().replace("menu_action_", "worldCommand_"))
        self._hint = deck.shortcut(action)
        icon = _branch_symbol(self.text()) if action.menu() is not None else ""
        self._icon = load_tabler_icon(icon, size=20) if icon else None
        self._sync()
        action.changed.connect(self._sync)
        self.installEventFilter(deck)

    def _sync(self) -> None:
        action = self.action
        self.setText(_caption(action.text()))
        self.setAccessibleName(self.text())
        detail = action.status if isinstance(action, LiveAction) else self._hint
        self.setAccessibleDescription("   ".join(filter(None, (self.text(), detail))))
        self.setEnabled(action.isEnabled())
        self.setCheckable(action.isCheckable())
        if action.objectName().startswith(_PANEL_PREFIX):
            panel = action.objectName().removeprefix(_PANEL_PREFIX)
            self.setChecked(self.deck.world.tool == panel)
        else:
            self.setChecked(action.isChecked())
        self.update()

    def nextCheckState(self) -> None:  # noqa: N802
        # QAction.trigger owns toggling, including exclusive groups.
        return

    def _activate(self) -> None:
        self.deck.activate(self)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        action = self.action
        with QPainter(self) as p:
            paint_row(
                p,
                QRectF(self.rect()),
                self.text(),
                icon=action.property("worldSymbol") or self._icon or action.icon(),
                hint=self._hint,
                branch=action.menu() is not None,
                checkable=self.isCheckable() and not (self.deck.anchor and self.deck.anchor.strip.vertical),
                checked=self.isChecked(),
                radio=action.radio if isinstance(action, LiveAction) else None,
                hot=float(self._hover.currentValue() or 0.0),
                focused=self.hasFocus(),
                pressed=self.isDown(),
                enabled=self.isEnabled(),
            )


class _Page(QWidget):
    """Row positions depend on available stage width, never on the overall desktop."""

    def __init__(self) -> None:
        super().__init__()
        self.rules: list[int] = []
        self.marker = QRectF()
        self._travel = QVariantAnimation(self)
        self._travel.setDuration(DURATION_FOCUS_MS)
        self._travel.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._travel.valueChanged.connect(self._mark)

    def _mark(self, rect: QRectF) -> None:
        # A jump across the grid dirties two rows, never the intervening area.
        self.update(self.marker.toAlignedRect())
        self.marker = rect
        self.update(rect.toAlignedRect())

    def focus_row(self, rect: QRectF, *, snap: bool = False) -> None:
        start = self.marker
        self._travel.stop()
        if snap or start.isEmpty() or start == rect or should_freeze_ui_motion():
            self._mark(rect)
            return
        self._travel.setCurrentTime(0)
        self._travel.setStartValue(start)
        self._travel.setEndValue(rect)
        self._travel.start()

    def layout_rows(self, buttons: list[CommandButton], columns: int) -> int:
        self.rules.clear()
        col = y = 0
        for i, button in enumerate(buttons):
            if button.divider:
                y += 8 + (_STEP if col else 0)
                self.rules.append(y - 5)
                col = 0
            last = i + 1 == len(buttons) or buttons[i + 1].divider
            left = col * self.width() // columns
            right = self.width() if last else (col + 1) * self.width() // columns
            button.setGeometry(left + 1, y, right - left - 2, _STEP - 2)
            col += 1
            if last or col == columns:
                col = 0
                y += _STEP
        self.update()
        return y

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.fillRect(event.rect(), qcolor("surface"))
            for y in self.rules:
                p.fillRect(8, y, self.width() - 16, 1, qcolor("hairline"))
            if not self.marker.isEmpty():
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                path = chamfer_path(self.marker.adjusted(1, 1, -1, -1), 6)
                p.fillPath(path, qcolor("selected_soft", 136))
                # Only bring the edge into focus on arrival. A line travelling
                # through a glyph looks like a strikethrough on the way past.
                opacity = 1.0
                if self._travel.state() == QVariantAnimation.State.Running:
                    end = self._travel.endValue()
                    delta = (end.center() - self.marker.center()).manhattanLength()
                    opacity = max(0.0, 1 - delta / 6)
                if opacity:
                    p.strokePath(path, QPen(qcolor("focus_ring", round(255 * opacity)), 1.6))


class CommandDeck(QWidget):
    """One native child of StageWorld; only the transient root QMenu is owned here."""

    def __init__(self, world: Any) -> None:
        super().__init__(world)
        self.hide()
        self.world = world
        self.anchor: HudKey | None = None
        self._root: QMenu | None = None
        self._trail: list[QAction] = []
        self._scroll = QScrollArea(self)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._page = _Page()
        self._scroll.setWidget(self._page)
        self.buttons: list[CommandButton] = []
        self._columns = 1
        self._back = _HeaderKey(self, "返回上级", self.back)
        self._close = _HeaderKey(self, "关闭菜单", self.dismiss)
        self._guard = CommandGuard(self, world.view.surface, self._outside)
        self._ids = {"menu_action_" + key.replace(".", "_"): key for key in world.commands}
        self._shift = 0.0
        self._reveal = QVariantAnimation(self)
        self._reveal.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._reveal.setDuration(DURATION_POPUP_MS)
        self._reveal.valueChanged.connect(self._shift_title)
        raised(self)

    def _shift_title(self, value: float) -> None:
        self._shift = value
        self.update(0, 0, self.width(), _HEADER)

    def _enter_page(self, returning: bool) -> None:
        self._reveal.stop()
        if should_freeze_ui_motion():
            self._shift_title(0.0)
            return
        self._reveal.setCurrentTime(0)
        self._reveal.setStartValue(-9.0 if returning else 9.0)
        self._reveal.setEndValue(0.0)
        self._reveal.start()

    def shortcut(self, action: QAction) -> str:
        name = action.objectName()
        if name.startswith(_PANEL_PREFIX):
            command = "panel." + name.removeprefix(_PANEL_PREFIX)
        else:
            command = action.property("worldCommand") or self._ids.get(name)
        if command:
            bindings = self.world.owner.shortcut_manager.shortcut_sequences(command)
            return " / ".join(bindings)
        return action.shortcut().toString()

    def present(self, menu: QMenu, anchor: HudKey) -> None:
        same = self.anchor is anchor
        self.dismiss()
        if same:
            menu.deleteLater()
            return
        self.setObjectName(menu.objectName())
        self._root = menu
        self.anchor = anchor
        anchor.set_expanded(True)
        self._guard.arm(anchor)
        self._populate()

    def _outside(self) -> None:
        self.dismiss(restore=False)

    def dismiss(self, *, restore: bool = True) -> None:
        if self.anchor is None:
            return
        anchor, self.anchor = self.anchor, None
        self._guard.disarm()
        anchor.set_expanded(False)
        self.hide()
        self._clear_page()
        self._trail.clear()
        if self._root is not None:
            self._root.deleteLater()
            self._root = None
        if restore and anchor.isVisible() and anchor.isEnabled():
            anchor.setFocus(Qt.FocusReason.OtherFocusReason)

    def _clear_page(self) -> None:
        self._reveal.stop()
        self._page.focus_row(QRectF(), snap=True)
        for button in self.buttons:
            button.hide()
            button.deleteLater()
        self.buttons.clear()

    def _populate(self, restore: QAction | None = None) -> None:
        menu = self._trail[-1].menu() if self._trail else self._root
        if not isinstance(menu, QMenu) or self.anchor is None:
            return
        self._clear_page()
        self._back.setVisible(bool(self._trail))
        title = _caption(menu.title()) if self._trail else ("天气" if self.anchor.key == "sky" else self.anchor.text())
        self.setAccessibleName(title)
        divider = False
        for action in menu.actions():
            if not action.isVisible():
                continue
            if action.isSeparator():
                divider = bool(self.buttons)
                continue
            button = CommandButton(self._page, self, action, divider)
            self.buttons.append(button)
            divider = False
            button.show()
        self.reflow()
        self.show()
        self.raise_()
        self.update()
        items = [b for b in self.buttons if b.isEnabled()]
        if items:
            current = next((b for b in items if b.action is restore), None)
            selected = next((b for b in items if b.isChecked() and not isinstance(b.action, LiveAction)), None)
            self._focus(current or selected or items[0])
        self._enter_page(restore is not None)

    def activate(self, button: CommandButton) -> None:
        if button not in self.buttons or not button.isEnabled():
            return
        action = button.action
        if action.menu() is not None:
            self._trail.append(action)
            self._populate()
            return
        if isinstance(action, LiveAction):
            if not (action.radio and action.isChecked()):
                action.trigger()
            return
        self.dismiss()
        name = action.objectName()
        if name.startswith(_PANEL_PREFIX):
            # The engineering QAction check belongs to ADS, not to the borrowed stage panel.
            self.world.commands["panel.toggle." + name.removeprefix(_PANEL_PREFIX)]()
        else:
            action.trigger()

    def back(self) -> None:
        if self._trail:
            self._populate(self._trail.pop())
        else:
            self.dismiss()

    def _room(self) -> tuple[int, int, int, int]:
        world = self.world
        left = world.content_left
        top = world.bar.geometry().bottom() + _INSET
        right, bottom = world.width() - _INSET, world.height() - _INSET
        if world.rail.isVisible():
            left = max(left, world.rail.geometry().right() + _INSET)
        left = min(left, max(0, right - 190))
        for widget in (world.palette_bar, world.builder, world.importer):
            if widget.isVisible() and widget.y() >= top + 100:
                bottom = min(bottom, widget.y() - _INSET)
        frame = getattr(world, "frame", None)
        if isinstance(frame, QWidget) and frame.isVisible():
            if frame.y() >= top + 150:
                bottom = min(bottom, frame.y() - _INSET)
            elif frame.x() >= left + 300:
                right = min(right, frame.x() - _INSET)
        return left, top, right, bottom

    def reflow(self) -> None:
        anchor = self.anchor
        if anchor is None:
            return
        left, top, right, bottom = self._room()
        side = anchor.strip.vertical
        available = max(1, right - left)
        self._columns = 2 if not side and not self._trail and available >= 444 else 1
        width = min(462 if self._columns == 2 else 340 if self._trail else 292, available)
        self._page.setFixedWidth(max(1, width - 2 * _INSET))
        full = self._page.layout_rows(self.buttons, self._columns)
        height = min(full + _HEADER + 12, max(1, bottom - top), 490)
        point = anchor.mapTo(self.world, anchor.rect().center())
        x = left if side else max(left, min(right - width, point.x() - width // 2))
        y = max(top, min(bottom - height, point.y() - _HEADER // 2)) if side else top
        self.setGeometry(x, y, width, height)
        self._close.move(width - 40, 0)
        self._scroll.setGeometry(_INSET, _HEADER + 4, width - 2 * _INSET, height - _HEADER - 12)
        scroll = self._scroll
        policy = Qt.ScrollBarPolicy
        needs_bar = full > scroll.height()
        scroll.setVerticalScrollBarPolicy(policy.ScrollBarAlwaysOn if needs_bar else policy.ScrollBarAlwaysOff)
        extra = scroll.verticalScrollBar().sizeHint().width() if needs_bar else 0
        self._page.setFixedSize(max(1, scroll.width() - extra), full)
        self._page.layout_rows(self.buttons, self._columns)
        current = self.focusWidget()
        if isinstance(current, CommandButton) and current in self.buttons:
            scroll.ensureWidgetVisible(current, 0, 1)
            self._page.focus_row(QRectF(current.geometry()), snap=True)
        self.raise_()

    def _focus(self, button: CommandButton) -> None:
        button.setFocus(Qt.FocusReason.TabFocusReason)
        self._scroll.ensureWidgetVisible(button, 0, 1)

    def _move(self, current: CommandButton, key: int) -> None:
        enabled = [b for b in self.buttons if b.isEnabled()]
        if current not in enabled:
            return
        index = enabled.index(current)
        step = max(1, self._scroll.height() // _STEP) * self._columns
        targets: dict[int, int] = {
            Qt.Key.Key_Home: 0,
            Qt.Key.Key_End: -1,
            Qt.Key.Key_PageUp: max(0, index - step),
            Qt.Key.Key_PageDown: min(len(enabled) - 1, index + step),
            Qt.Key.Key_Up: index - self._columns,
            Qt.Key.Key_Down: index + self._columns,
            Qt.Key.Key_Backtab: index - 1,
            Qt.Key.Key_Left: index - 1,
        }
        target = targets.get(key, index + 1)
        self._focus(enabled[target % len(enabled)])

    def _navigate(self, button: CommandButton, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Tab and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            key = Qt.Key.Key_Backtab
        if key in (Qt.Key.Key_Backspace, Qt.Key.Key_Escape) or (key == Qt.Key.Key_Left and self._trail):
            if not event.isAutoRepeat():
                self.back()
        elif key in (Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Space) or (
            key == Qt.Key.Key_Right and button.action.menu() is not None
        ):
            if not event.isAutoRepeat():
                button.click()
        elif key == Qt.Key.Key_Left and self._columns == 1:
            self.back()
        elif key in _NAV:
            self._move(button, key)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if not isinstance(watched, CommandButton):
            return False
        if event.type() == QEvent.Type.FocusIn:
            self._page.focus_row(QRectF(watched.geometry()))
        if not isinstance(event, QKeyEvent):
            return False
        if event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
            return False
        if event.type() == QEvent.Type.ShortcutOverride and event.key() in _NAV:
            event.accept()
            return True
        if event.type() == QEvent.Type.KeyPress:
            # Unbound keys must not bubble to the placement palette behind the sheet.
            event.accept()
            self._navigate(watched, event)
            return True
        return False

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        self.setMask(QRegion(chamfer_path(QRectF(self.rect()), 9).toFillPolygon().toPolygon()))

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        if self.anchor is None:
            return
        with QPainter(self) as p:
            paint_body(p, QRectF(self.rect()))
            header = QRectF(0, 0, self.width(), _HEADER)
            paint_header(
                p, header, self.accessibleName(), self.anchor.symbol, back=bool(self._trail), shift=self._shift
            )
