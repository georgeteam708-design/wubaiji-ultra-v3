"""Compact, keyboard-accessible buttons used by the stage construction palette."""

from __future__ import annotations

from html import escape

from PySide6.QtCore import QEasingCurve, QEvent, QPointF, QRectF, Qt, QVariantAnimation, Signal
from PySide6.QtGui import (
    QEnterEvent,
    QFontMetrics,
    QHideEvent,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QToolButton, QWidget

from wubaiji.ui.panels.scene3d.cards import build_device_card_pixmap
from wubaiji.ui.panels.scene3d.catalog import AuxiliaryComponentCard
from wubaiji.ui.theme.motion import (
    DURATION_MICRO_MS,
    DURATION_PRESS_MS,
    DURATION_RELEASE_MS,
    DURATION_SNAP_MS,
    should_freeze_ui_motion,
)
from wubaiji.ui.theme.painting import chamfer_path, mono_font, qcolor, ui_font

from ._world_palette_icons import device_miniature, paint_tool_icon
from ._world_palette_search import PaletteEntry

type Choice = AuxiliaryComponentCard | PaletteEntry
HEADER_HEIGHT = 38
_CENTER = Qt.AlignmentFlag.AlignCenter
_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter


def _draw_label(p: QPainter, rect: QRectF, text: str, *, center: bool = False, device: bool = False) -> None:
    # Keep variant numbers visible when neighboring models have a long common prefix.
    suffix = device and rect.width() >= 78 and any(c.isdigit() for c in text[-5:])
    mode = Qt.TextElideMode.ElideMiddle if suffix else Qt.TextElideMode.ElideRight
    label = p.fontMetrics().elidedText(text, mode, max(0, int(rect.width())))
    p.drawText(rect, _CENTER if center else _LEFT, label)


def _keycap(p: QPainter, text: str, rect: QRectF, active: bool) -> None:
    if active:
        p.fillPath(chamfer_path(rect, 3), qcolor("accent"))
    p.setPen(qcolor("accent_fg" if active else "muted"))
    p.setFont(mono_font(8, bold=True))
    p.drawText(rect, _CENTER, text)


def _paint_miniature(p: QPainter, card: Choice, rect: QRectF, active: bool) -> None:
    if isinstance(card, PaletteEntry) and card.device is not None:
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        thumb = build_device_card_pixmap(card.device, size=84)
        p.drawPixmap(rect.toRect(), device_miniature(thumb))
    else:
        paint_tool_icon(p, card.key, rect, active)


class PageTab(QToolButton):
    def __init__(self, page: str, text: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.page = page
        self.setObjectName(f"world_page_{page}")
        self.setText(text)
        self.setAccessibleName(text)
        self.setToolTip("设备库 · 按 / 搜索" if page == "devices" else text)
        self.setCheckable(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(28)

    def fit(self, icons: bool) -> None:
        self.setFixedWidth((74 if icons else 43) + (13 if self.page == "devices" else 0))

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            on = self.isChecked()
            rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
            path = chamfer_path(rect, 5)
            if on or self.underMouse() or self.isDown():
                p.fillPath(path, qcolor("selected_soft" if on else "surface_hover"))
            if self.hasFocus():
                p.strokePath(path, QPen(qcolor("focus_ring"), 1))
            if self.width() >= 74:
                paint_tool_icon(p, self.page, QRectF(9, 4, 20, 20), on)
                rect.adjust(24, 0, 0, 0)
            p.setPen(qcolor("accent_pressed" if on else "muted_selected"))
            p.setFont(ui_font(9.5, bold=True))
            p.drawText(rect, _CENTER, self.text())


class _Button(QAbstractButton):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not event.isAutoRepeat():
                self.click()
            event.accept()
            return
        super().keyPressEvent(event)


class ToolButton(_Button):
    navigate = Signal(int)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.modifiers() == Qt.KeyboardModifier.NoModifier and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            self.navigate.emit(-1 if event.key() == Qt.Key.Key_Left else 1)
            event.accept()
            return
        super().keyPressEvent(event)

    def __init__(self, number: int, card: Choice, title: str, detail: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.number = number
        self._full_width = self._cut_left = 0
        # One interruptible animation for both face lighting (x) and the selection flash (y).
        self._light = QPointF()
        self._feedback: QVariantAnimation | None = None
        self.pressed.connect(self._press)
        self.released.connect(self._release)
        self.clicked.connect(self._confirm)
        self.bind(card, title, detail)

    def place_in_rail(self, start: int, end: int, width: int, height: int) -> None:
        # Qt clips the artwork to the visible hit rectangle. Keep the full text layout while sliding.
        self._full_width = end - start
        self._cut_left = max(0, -start)
        x = max(0, start)
        self.setGeometry(x, 0, max(0, min(end, width) - x), height)

    def _set_light(self, value: QPointF) -> None:
        self._light = value
        self.update()

    def _reset_light(self) -> None:
        if self._feedback is not None:
            self._feedback.stop()
        self._light = QPointF(float(self.isVisible() and self.isEnabled() and self.underMouse()), 0)

    def _fade(self, intensity: float, duration: int, *, confirm: bool = False) -> None:
        if self._feedback is not None:
            self._feedback.stop()
        target = QPointF(intensity, 0)
        start = QPointF(self._light.x(), 1.0) if confirm else self._light
        if not self.isVisible() or not self.isEnabled() or start == target or should_freeze_ui_motion():
            self._set_light(target)
            return
        if self._feedback is None:
            self._feedback = QVariantAnimation(self)
            self._feedback.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._feedback.valueChanged.connect(self._set_light)
        self._feedback.setDuration(duration)
        self._feedback.setStartValue(start)
        self._feedback.setEndValue(target)
        self._feedback.start()

    def _press(self) -> None:
        self._fade(2.0, DURATION_PRESS_MS)

    def _release(self) -> None:
        self._fade(float(self.underMouse()), DURATION_RELEASE_MS)

    def _confirm(self, checked: bool) -> None:
        if checked:
            self._fade(float(self.underMouse()), DURATION_SNAP_MS, confirm=True)

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        super().enterEvent(event)
        if self.isEnabled() and not self.isDown():
            self._fade(1.0, DURATION_MICRO_MS)

    def leaveEvent(self, event: QEvent) -> None:  # noqa: N802
        super().leaveEvent(event)
        self._fade(0.0, DURATION_MICRO_MS)

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        self._reset_light()
        super().hideEvent(event)

    def changeEvent(self, event: QEvent) -> None:  # noqa: N802
        super().changeEvent(event)
        if event.type() == QEvent.Type.EnabledChange:
            self._reset_light()

    def bind(self, card: Choice, title: str, detail: str) -> None:
        self._reset_light()
        self.setDown(False)
        self.card = card
        self.detail = detail
        self.setObjectName(f"world_{card.key}")
        self.setAccessibleName(card.label)
        self.setText(title)
        self.setCheckable(card.key != "scene_model")
        if card.key == "scene_model":
            action = "导入 GLB、glTF、FBX 或 OBJ"
        elif card.key.startswith("brush:"):
            action = "点击场景绘制，右键取消"
        else:
            action = "点击场景放置，右键取消"
        info = f"{card.label} · {detail}"
        if card.key.startswith("fixture:"):
            info += f"\n编号 {card.key.removeprefix('fixture:')}"
        hint = f"{info}\n按 {self.number} 选择 · {action}"
        self.setToolTip("<qt>" + escape(hint).replace("\n", "<br>") + "</qt>")
        self.setAccessibleDescription(hint)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            active = self.isChecked()
            width = self._full_width or self.width()
            p.translate(-self._cut_left, 0)
            rect = QRectF(0, 0, width, self.height()).adjusted(1.5, 1.5, -1.5, -2.5)
            path = chamfer_path(rect, 6)
            hot = self._light.x() if self.isEnabled() else 0.0
            pulse = self._light.y() if active else 0.0
            down = self.isDown()
            if active:
                p.fillPath(path, qcolor("selected_soft"))
            if hot or down or pulse:
                wash = QLinearGradient(rect.topLeft(), rect.bottomRight())
                wash.setColorAt(0, qcolor("accent" if down else "selected_strong", 58 if down else round(78 * hot)))
                wash.setColorAt(1, qcolor("warm_amber", round(17 * hot + 116 * pulse)))
                p.fillPath(path, wash)
            if active or down:
                span = (width - 16) * (1.0 - 0.72 * pulse)
                rail = QRectF((width - span) / 2, rect.bottom() - 2, span, 3)
                p.fillRect(rail, qcolor("accent" if down else "brand_orange"))
            if self.hasFocus():
                p.strokePath(
                    chamfer_path(rect.adjusted(3, 3, -3, -3), 3), QPen(qcolor("focus_ring"), 1, Qt.PenStyle.DotLine)
                )
            self._draw_content(p, active, width)
            if width >= 70:
                _keycap(p, str(self.number), QRectF(6, 6, 15, 15), active)

    def _draw_content(self, p: QPainter, active: bool, w: int) -> None:
        h = self.height()
        device = isinstance(self.card, PaletteEntry) and self.card.key.startswith("fixture:")
        if not device and w < 130:
            side = min(34, w - (43 if w >= 70 else 8), h - 29)
            paint_tool_icon(p, self.card.key, QRectF((w - side) / 2, 5, side, side), active)
            p.setFont(ui_font(9, bold=True))
            p.setPen(qcolor("ink"))
            title = "导入模型" if self.card.key == "scene_model" else self.text()
            if p.fontMetrics().horizontalAdvance(title) > w - 10 and isinstance(self.card, AuxiliaryComponentCard):
                title = self.card.badge
            _draw_label(p, QRectF(2, h - 26, w - 4, 20), title, center=True)
            return
        side = 44 if w >= 155 else 36
        start = 22 if device else max(19, (w - 114) // 2)
        icon = QRectF(start, (h - side) / 2 - 1, side, side)
        _paint_miniature(p, self.card, icon, active)
        x = icon.right() + 8
        p.setFont(ui_font(9.5 if device else 10.5, bold=True))
        p.setPen(qcolor("ink"))
        if not device:
            _draw_label(p, QRectF(x, 0, w - x - 7, h), self.text())
            return
        _draw_label(p, QRectF(x, h / 2 - 23, w - x - 9, 22), self.text(), device=True)
        p.setFont(ui_font(8.5))
        p.setPen(qcolor("accent" if active else "muted"))
        detail = self.detail
        if isinstance(self.card, PaletteEntry) and p.fontMetrics().horizontalAdvance(detail) > w - x - 9:
            # Keep the footprint readable even for a long water-jet family name.
            suffix = f"  {self.card.channel_count}CH"
            room = int(w - x - 9) - p.fontMetrics().horizontalAdvance(suffix)
            family = detail.partition(" · ")[0]
            detail = p.fontMetrics().elidedText(family, Qt.TextElideMode.ElideRight, max(0, room)) + suffix
        if w >= 285:
            detail += f"   ·   编号 {self.card.key.removeprefix('fixture:')}"
        _draw_label(p, QRectF(x, h / 2, w - x - 9, 20), detail)


class SearchButton(_Button):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setFixedSize(94, 28)
        self.setObjectName("world_quick_search")
        self.setText("搜索设备")
        self.setAccessibleName(self.text())
        self.setToolTip("搜索设备 · /")

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            hot = self.underMouse() or self.hasFocus()
            if hot:
                p.fillPath(chamfer_path(QRectF(self.rect()), 4), qcolor("selected_soft"))
            _keycap(p, "/", QRectF(7, 5, 18, 18), self.isDown())
            p.setFont(ui_font(9))
            p.setPen(qcolor("accent" if hot else "muted"))
            p.drawText(QRectF(31, 0, 56, 28), _CENTER, self.text())


class FoldButton(_Button):
    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("world_fold")
        self.setText("收起")
        self.setAccessibleName("收起舞台搭建栏")
        self.setFixedHeight(HEADER_HEIGHT)
        self.setCheckable(True)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            w = self.width()
            hot = self.underMouse() or self.hasFocus()
            toggle = QRectF(self.rect()).adjusted(0, 5, -2, -5)
            if hot:
                p.fillPath(chamfer_path(toggle, 5), qcolor("selected_soft"))
            p.setPen(QPen(qcolor("accent" if hot else "muted_selected"), 1.6))
            p.setFont(ui_font(9, bold=True))
            if w >= 60:
                p.drawText(toggle.adjusted(0, 0, -18, 0), _CENTER, self.text())
            x, dy = w - 17, -2 if self.isChecked() else 2
            p.drawPolyline(QPolygonF([QPointF(x - 5, 19 - dy), QPointF(x, 19 + dy), QPointF(x + 5, 19 - dy)]))


class ToolStatus(_Button):
    """Reveal a selected device even when the user is browsing a different group."""

    def __init__(self, fold: FoldButton, parent: QWidget) -> None:
        super().__init__(parent)
        self.fold = fold
        self.current: Choice | None = None
        self.page = "stage"
        self.setObjectName("world_current")
        self.setFixedHeight(HEADER_HEIGHT)
        self.setAccessibleName("当前工具")

    def set_current(self, card: Choice | None) -> None:
        self.current = card
        description = ""
        if card is not None:
            self.setMaximumWidth(min(205, QFontMetrics(ui_font(9.5, bold=True)).horizontalAdvance(card.label) + 51))
            action = "点击场景绘制" if card.key.startswith("brush:") else "点击场景放置"
            description = f"{card.label} · {action} · 右键取消"
        self.fold.setAccessibleDescription(description)
        self.setAccessibleDescription(description)
        tip = "定位当前设备" if self.page == "devices" and card else "展开或收起工具栏"
        self.setToolTip(f"<qt>{escape(description)}<br>{tip}</qt>" if description else tip)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        if self.current is None:
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = QRectF(self.rect()).adjusted(3, 4, -3, -4)
            if self.underMouse() or self.isDown():
                p.fillPath(chamfer_path(rect, 5), qcolor("selected_soft" if self.isDown() else "surface_hover"))
            if self.hasFocus():
                p.strokePath(chamfer_path(rect, 5), QPen(qcolor("focus_ring"), 1, Qt.PenStyle.DotLine))
            x = 9
            if self.width() >= 38:
                _paint_miniature(p, self.current, QRectF(x, 7, 24, 24), True)
                x += 30
            p.setFont(ui_font(9.5, bold=True))
            p.setPen(qcolor("accent"))
            label = self.current.label
            available = self.width() - x - 6
            if (
                isinstance(self.current, AuxiliaryComponentCard)
                and p.fontMetrics().horizontalAdvance(label) > available
            ):
                label = self.current.badge
            if available >= 24:
                _draw_label(p, QRectF(x, 0, available, HEADER_HEIGHT), label, device=self.page == "devices")
