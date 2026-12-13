"""Low-profile controls for the native 3D world selector and stage workspace."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEvent, QObject, QRect, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QColor, QIcon, QKeyEvent, QPainter, QPaintEvent, QPen, QRegion, QResizeEvent
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QWidget

from wubaiji.infrastructure.world_environments import ORBIT_KEYS as _WORLD_KEYS
from wubaiji.infrastructure.world_environments import WORLDS
from wubaiji.ui.theme.icons import load_tabler_icon
from wubaiji.ui.theme.motion import animate_float, should_freeze_ui_motion
from wubaiji.ui.theme.painting import chamfer_path, mono_font, paint_canvas_bed, ui_font
from wubaiji.ui.theme.tokens import BRAND_ORANGE, RHINE_PALETTE

from ._world_home_details import map_details

_CENTER = Qt.AlignmentFlag.AlignCenter
_LEFT = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft


def tone(key: str) -> QColor:
    return QColor(RHINE_PALETTE[key])


def raised(widget: QWidget) -> None:
    # D3D12 owns a native child HWND. Overlapping interactive surfaces must be siblings above it.
    widget.setAttribute(Qt.WidgetAttribute.WA_NativeWindow, True)
    widget.setAttribute(Qt.WidgetAttribute.WA_NoMousePropagation, True)
    widget.raise_()


class Surface(QWidget):
    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as painter:
            painter.fillRect(self.rect(), tone("panel"))
            painter.setPen(tone("hairline"))
            painter.drawRect(self.rect().adjusted(0, 0, -1, -1))


class Key(QAbstractButton):
    """Keyboard accessible action with a short hover transition and a persistent active state."""

    def __init__(
        self, text: str, icon: str, parent: QWidget, action: Callable[[], Any], *, primary: bool = False
    ) -> None:
        super().__init__(parent)
        self.setText(text)
        self.setAccessibleName(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFixedHeight(38)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.primary = primary
        self.glyph = (
            load_tabler_icon(icon, size=18, color=RHINE_PALETTE["accent_fg" if primary else "ink"]) if icon else QIcon()
        )
        self.clicked.connect(action)
        self._hover = QVariantAnimation(self)
        self._hover.setDuration(0 if should_freeze_ui_motion() else 135)
        self._hover.setStartValue(0.0)
        self._hover.setEndValue(1.0)
        self._hover.valueChanged.connect(lambda _v: self.update())

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(33 + len(self.text()) * 15, 38)

    def enterEvent(self, event: Any) -> None:  # noqa: N802
        self._hover.setDuration(0 if should_freeze_ui_motion() else 135)
        self._hover.setDirection(QVariantAnimation.Direction.Forward)
        self._hover.start()
        super().enterEvent(event)

    def leaveEvent(self, event: Any) -> None:  # noqa: N802
        self._hover.setDuration(0 if should_freeze_ui_motion() else 180)
        self._hover.setDirection(QVariantAnimation.Direction.Backward)
        self._hover.start()
        super().leaveEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            rect = self.rect()
            p.fillRect(rect, tone("accent" if self.primary else "selected_soft" if self.isChecked() else "surface"))
            p.setOpacity(float(self._hover.currentValue() or 0) * 0.65)
            p.fillRect(rect, tone("accent_pressed" if self.primary else "selected_soft"))
            p.setOpacity(1.0)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(tone("accent_fg" if self.primary else "ink"))
            p.setFont(ui_font(10 if self.height() > 42 else 9, bold=True))
            width = p.fontMetrics().horizontalAdvance(self.text())
            icon = 22 if not self.glyph.isNull() and self.width() > width + 25 else 0
            if icon:
                self.glyph.paint(p, QRect((rect.width() - width - icon) // 2, (rect.height() - 18) // 2, 18, 18))
            p.drawText(rect.adjusted(icon, 0, 0, 0), _CENTER, self.text())
            if self.isChecked() or self.isDown():
                p.fillRect(0, self.height() - 3, self.width(), 3, tone("selected_strong" if self.primary else "accent"))
            if self.hasFocus():
                p.setPen(QPen(tone("accent_fg" if self.primary else "focus_ring"), 1, Qt.PenStyle.DashLine))
                p.drawRect(rect.adjusted(3, 3, -4, -4))


_BREAKPOINT = 760
_NAVIGATION = (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End)
_CONFIRM = (Qt.Key.Key_Return, Qt.Key.Key_Enter)


class _HomeAction(Key):
    """Compact controls for the native stage overlay. No map artwork or viewport of its own."""

    def __init__(
        self,
        text: str,
        icon: str,
        parent: QWidget,
        action: Callable[[], Any],
        *,
        direction: int = 0,
        primary: bool = False,
    ) -> None:
        super().__init__(text, icon, parent, action, primary=primary)
        self.direction = direction
        self.setMinimumHeight(0)
        self.setMaximumHeight(180)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            bounds = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            face = chamfer_path(bounds, 8 if self.primary else 6)
            p.fillRect(self.rect(), QColor(BRAND_ORANGE) if self.primary else tone("surface"))
            if self.isChecked():
                p.fillPath(face, tone("selected_soft"))
            progress = float(self._hover.currentValue() or 0)
            p.setOpacity(0.58 if self.isDown() else 0.34 * progress)
            p.fillPath(face, tone("selected_strong" if self.primary else "selected_soft"))
            p.setOpacity(1)
            p.setPen(tone("accent" if self.isChecked() else "ink"))
            if self.isDown():
                p.translate(0, 1)
            if self.direction:
                self._arrow(p, progress)
            elif self.primary:
                self._enter(p, bounds, progress)
            else:
                self._label(p, bounds)
            if self.hasFocus():
                inset = chamfer_path(bounds.adjusted(3, 3, -3, -3), 4)
                if self.focusPolicy() and self.testAttribute(Qt.WidgetAttribute.WA_KeyboardFocusChange):
                    p.strokePath(inset, QPen(tone("ink" if self.primary else "focus_ring"), 1.3))

    def _arrow(self, p: QPainter, progress: float) -> None:
        x, y = self.width() / 2, self.height() / 2
        p.save()
        p.translate(x + progress * 2 * self.direction, y)
        p.scale(self.direction, 1)
        p.setPen(
            QPen(tone("accent" if self.underMouse() else "ink"), 2.3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        )
        p.drawLine(-3, -7, 4, 0)
        p.drawLine(-3, 7, 4, 0)
        p.restore()

    def _label(self, p: QPainter, bounds: QRectF) -> None:
        p.setFont(ui_font(9, bold=True))
        tw = p.fontMetrics().horizontalAdvance(self.text())
        advance = 22 if self.width() >= tw + 34 and not self.glyph.isNull() else 0
        if advance:
            self.glyph.paint(p, QRect((self.width() - tw - advance) // 2, (self.height() - 17) // 2, 17, 17))
        p.drawText(bounds.adjusted(advance, 0, 0, 0), _CENTER, self.text())

    def _enter(self, p: QPainter, bounds: QRectF, progress: float) -> None:
        p.setFont(ui_font(12.5 if self.height() > 42 else 11, bold=True))
        p.drawText(bounds.adjusted(20, 0, -95, 0), _LEFT, self.text())
        x, y = self.width() - 32 + round(progress * 6), self.height() // 2
        if self.hasFocus():
            p.setFont(mono_font(9, bold=True))
            p.drawText(QRectF(x - 67, y - 11, 48, 22), _CENTER, "ENTER")
        p.setPen(QPen(tone("ink"), 1.9))
        p.drawLine(x - 8, y, x + 10, y)
        p.drawLine(x + 3, y - 7, x + 10, y)
        p.drawLine(x + 3, y + 7, x + 10, y)


class WorldHome(Surface):
    """Low-profile controls for the live 3D selector. The host owns picking and document changes."""

    chosen = Signal(str)
    preview = Signal(str)
    workbench = Signal()
    open_project = Signal()
    import_requested = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("worldHome")
        self.setAccessibleName("选择星球")
        self.title = ""
        self.key = ""
        self._info = QRect()
        self._index = 0.0
        self.previous = _HomeAction("上一颗", "", self, lambda: self._step(-1), direction=-1)
        self.next = _HomeAction("下一颗", "", self, lambda: self._step(1), direction=1)
        self.start = _HomeAction("进入场地", "", self, lambda: self.chosen.emit(self.key), primary=True)
        self.free = _HomeAction("自由存档", "box", self, self._custom)
        self._progress = ""
        self.open = _HomeAction("打开工程", "folder-open", self, self.open_project.emit)
        self.engineering = _HomeAction("工程模式", "adjustments", self, self.workbench.emit)
        self.previous.setToolTip("上一颗星球（←）")
        self.next.setToolTip("下一颗星球（→）")
        self._actions = (self.previous, self.next, self.start, self.free, self.open, self.engineering)
        for button, name in zip(
            self._actions,
            ("previousWorld", "nextWorld", "startWorld", "freeWorld", "openWorld", "startEngineering"),
            strict=True,
        ):
            button.setObjectName(name)
            button.installEventFilter(self)
        self.select("", notify=False)

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return 92 if width >= _BREAKPOINT else 142

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(900, self.heightForWidth(900))

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        w, h = self.width(), self.height()
        compact = w < _BREAKPOINT
        margin = 1
        gap = 5 if compact else 7
        side = min(60, max(46, w // 15))
        action_w = w - 2 * margin if compact else max(316, round(w * 0.39))
        x = w - margin - action_w
        edge = w - margin if compact else x - 14
        info_h = h - 84 if compact else h - 2 * margin
        self.previous.setGeometry(margin, margin, side, info_h)
        self.next.setGeometry(edge - side, margin, side, info_h)
        self._info = QRect(margin + side + gap, margin, edge - margin - 2 * side - 2 * gap, info_h)
        if compact:
            self.start.setGeometry(x, h - margin - 37, action_w, 37)
            small_y = h - margin - 37 - gap - 33
            small_h = 33
        else:
            self.start.setGeometry(x, margin, action_w, h - 2 * margin - gap - 38)
            small_y = h - margin - 38
            small_h = 38
        unit = (action_w - 2 * gap) // 3
        for i, button in enumerate((self.free, self.open, self.engineering)):
            left = x + i * (unit + gap)
            button.setGeometry(left, small_y, unit if i < 2 else w - margin - left, small_h)
        mask = QRegion()
        for rect in [self._info, *(control.geometry() for control in self._actions)]:
            mask |= QRegion(chamfer_path(QRectF(rect), 8).toFillPolygon().toPolygon())
        self.setMask(mask)
        self.update()

    def _position(self, index: float) -> None:
        self._index = index
        self.update(self._info)

    def show_progress(self, message: str) -> None:
        if message != self._progress:
            self._progress = message
            self.update()

    def _custom(self) -> None:
        if self.key:
            self.select("")
        else:
            self.import_requested.emit()

    def _step(self, delta: int) -> None:
        if self.key in _WORLD_KEYS:
            index = (_WORLD_KEYS.index(self.key) + delta) % len(_WORLD_KEYS)
        else:
            index = 0 if delta > 0 else -1
        self.select(_WORLD_KEYS[index])

    def select(self, key: str, *, notify: bool = True) -> None:
        changed = key != self.key
        self.key = key
        if key in _WORLD_KEYS and changed:
            animate_float(
                self,
                "orbit-index",
                (self._index, _WORLD_KEYS.index(key)),
                self._position,
                duration=320,
                force_instant=not notify,
            )
        self.free.setText("自由存档" if key else "导入模型")
        self.free.setAccessibleName(self.free.text())
        self.free.setToolTip("前往自建场景" if key else "在自由场地加载 GLB、glTF、FBX 或 OBJ 模型")
        self.start.setText("进入场地" if key else "空白场地")
        self.start.setAccessibleName(self.start.text())
        self.start.setEnabled(key in _WORLD_KEYS)
        feature, area = map_details(key)
        name = next((world.name for world in WORLDS if world.key == key), "自由存档" if not key else "未识别地图")
        description = f"{name}。{feature}。{area}。左右方向键切换星球。"
        self.setAccessibleDescription(description)
        self.start.setAccessibleDescription(description)
        self.start.setToolTip(f"进入{name}" if self.start.isEnabled() else area)
        self.update()
        if changed and notify and self.start.isEnabled():
            self.preview.emit(key)

    def _navigate(self, key: int) -> None:
        if key == Qt.Key.Key_Home:
            self.select(_WORLD_KEYS[0])
        elif key == Qt.Key.Key_End:
            self.select(_WORLD_KEYS[-1])
        else:
            self._step(1 if key == Qt.Key.Key_Right else -1)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if not isinstance(event, QKeyEvent) or event.modifiers() not in (
            Qt.KeyboardModifier.NoModifier,
            Qt.KeyboardModifier.KeypadModifier,
        ):
            return False
        key = event.key()
        if key not in _NAVIGATION and key not in _CONFIRM and key != Qt.Key.Key_Space:
            return False
        if event.type() == QEvent.Type.ShortcutOverride:
            event.accept()
            return True
        if event.type() == QEvent.Type.KeyPress and not event.isAutoRepeat():
            if key in _NAVIGATION:
                self._navigate(key)
            elif isinstance(watched, QAbstractButton) and (key in _CONFIRM or watched is not self.start):
                watched.click()
        event.accept()
        return True

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.modifiers() != Qt.KeyboardModifier.NoModifier or event.key() not in (*_NAVIGATION, *_CONFIRM):
            super().keyPressEvent(event)
            return
        if not event.isAutoRepeat():
            if event.key() in _CONFIRM:
                self.start.click()
            else:
                self._navigate(event.key())
        event.accept()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            bounds = QRectF(self.rect())
            paint_canvas_bed(p, bounds, style="cream")
            p.fillRect(bounds.adjusted(1, 1, -1, -1), tone("panel"))
            if not self._info.isEmpty():
                p.translate(self._info.topLeft())
                self._paint_info(p)

    def _paint_info(self, p: QPainter) -> None:
        w, h = self._info.width(), self._info.height()
        compact = self.width() < _BREAKPOINT
        feature, _ = map_details(self.key)
        if self._progress:
            feature = self._progress
        world = next((world for world in WORLDS if world.key == self.key), None)
        name = world.name if world else "自由存档" if not self.key else "未识别地图"
        box = QRectF(0, 0, w, h)
        p.setClipRect(box)
        p.fillRect(box, tone("surface"))
        p.translate(12, 2 if compact else 8)
        w -= 24
        title_h = 25 if compact else 36
        p.setFont(ui_font(14 if compact else 19, bold=True))
        p.setPen(tone("ink"))
        p.drawText(QRectF(1, 0, w, title_h), _LEFT, name)
        label_w = p.fontMetrics().horizontalAdvance(name) + 13
        if self.key in _WORLD_KEYS:
            index = _WORLD_KEYS.index(self.key)
            p.setPen(tone("accent"))
            p.setFont(mono_font(9, bold=True))
            if w >= label_w + 120:
                p.drawText(QRectF(label_w, 1, 70, title_h), _LEFT, f"{index + 1:02} / {len(_WORLD_KEYS):02}")
            minutes = round(world.hour * 60) if world else 0
            p.setPen(tone("muted"))
            p.drawText(
                QRectF(w - 54, 1, 53, title_h),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{minutes // 60:02}:{minutes % 60:02}" if world else "自建",
            )
        p.setPen(tone("muted_selected"))
        p.setFont(ui_font(9 if compact else 10, bold=True))
        feature = p.fontMetrics().elidedText(feature, Qt.TextElideMode.ElideRight, w - 2)
        p.drawText(QRectF(1, title_h, w - 2, 20 if compact else 25), _LEFT, feature)
        stride = w / len(_WORLD_KEYS)
        y = h - (7 if compact else 18)
        for index in range(len(_WORLD_KEYS)):
            p.fillRect(QRectF(index * stride + 1, y, stride - 4, 2), tone("hairline"))
        p.fillRect(QRectF(self._index * stride + 1, y - 1, stride - 4, 3), QColor(BRAND_ORANGE))
