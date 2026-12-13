"""Compact stage controls. Keep the two native siblings above the DX12 viewport."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QEasingCurve, QPointF, QRect, QRectF, Qt, QVariantAnimation
from PySide6.QtGui import (
    QEnterEvent,
    QFocusEvent,
    QHideEvent,
    QKeyEvent,
    QLinearGradient,
    QPainter,
    QPaintEvent,
    QPen,
    QRegion,
    QResizeEvent,
)
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.motion import DURATION_MICRO_MS, DURATION_PRESS_MS, DURATION_RELEASE_MS, should_freeze_ui_motion
from wubaiji.ui.theme.painting import chamfer_path, mono_font, qcolor, ui_font

from ._world_home import Key
from ._world_hud_icons import paint_hud_icon
from .shortcuts import ShortcutManager

_CENTER = Qt.AlignmentFlag.AlignCenter
_MENU_KEYS = frozenset(("file", "sky", "camera"))
# Extra space after reserving a square hit target for every visible command.
_GROUPS = (
    (("map", 82), ("sky", 51), ("camera", 51)),
    (("play", 108), ("stop", 44)),
    (("file", 45), ("undo", 6), ("redo", 6), ("exit", 89)),
)


def _plate(p: QPainter, rect: QRectF) -> None:
    """One translucent ivory surface, clipped to the same corners as the native hit mask."""
    wash = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    wash.setColorAt(0, qcolor("surface", 239))
    wash.setColorAt(1, qcolor("panel", 218))
    p.fillPath(chamfer_path(rect, 9), wash)


class HudStrip(QWidget):
    """Shape the HWND only on resize. The stage stays visible and clickable between groups."""

    def __init__(self, parent: QWidget, shortcuts: ShortcutManager, *, vertical: bool = False) -> None:
        super().__init__(parent)
        self.vertical = vertical
        self.shortcuts = shortcuts
        self.keys: dict[str, HudKey] = {}
        self._plates: list[QRect] = []

    def add(self, key: str, label: str, action: Callable[[], Any], shortcut_id: str = "") -> HudKey:
        button = HudKey(self, key, label, action, shortcut_id)
        self.keys[key] = button
        return button

    def step(self, origin: HudKey, delta: int) -> None:
        items = [button for button in self.keys.values() if button.isVisible() and button.isEnabled()]
        if origin in items:
            items[(items.index(origin) + delta) % len(items)].setFocus(Qt.FocusReason.TabFocusReason)

    def _layout_bar(self) -> None:
        compact = self.width() < 706  # Original 730 px window breakpoint, minus both 12 px margins.
        for key in ("undo", "redo"):
            self.keys[key].setVisible(not compact)
        groups = [[(key, weight) for key, weight in group if not self.keys[key].isHidden()] for group in _GROUPS]
        gap = 10 if self.width() >= 600 else 5
        usable = self.width() - 2 * gap - 24
        count = sum(map(len, groups))
        minimum = min(38, usable // count)
        extra = usable - count * minimum
        total = sum(weight for group in groups for _, weight in group)
        x = weight_before = 0
        for group in groups:
            left = x
            x += 4
            for i, (key, weight) in enumerate(group):
                width = minimum + round(extra * (weight_before + weight) / total) - round(extra * weight_before / total)
                button = self.keys[key]
                button.divider = i > 0 and key not in ("stop", "sky", "redo")
                button.setGeometry(x, 4, width, 38)
                weight_before += weight
                x += width
            x += 4
            self._plates.append(QRect(left, 0, x - left, self.height()))
            x += gap

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        self._plates.clear()
        if self.vertical:
            for i, button in enumerate(self.keys.values()):
                button.setGeometry(0, i * 51, self.width(), 46)
                self._plates.append(button.geometry())
        else:
            self._layout_bar()
        mask = QRegion()
        for rect in self._plates:
            mask |= QRegion(chamfer_path(QRectF(rect), 9).toFillPolygon().toPolygon())
        self.setMask(mask)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            for rect in self._plates:
                if event.rect().intersects(rect):
                    _plate(painter, QRectF(rect))


class HudKey(Key):
    """A live command with a separate popup indicator and tool selection state."""

    key = ""

    def __init__(self, strip: HudStrip, key: str, label: str, action: Callable[[], Any], shortcut_id: str) -> None:
        super().__init__(label, "", strip, action, primary=key == "play")
        self.strip = strip
        self.key = self.symbol = key
        self.shortcut_id = shortcut_id
        self.divider = False
        self._expanded = False
        self._seconds = 0
        self._clock = "00:00"
        self._light = QPointF()
        self._feedback: QVariantAnimation | None = None
        self._hover.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self.pressed.connect(self._feedback_to)
        self.released.connect(self._release)
        self.toggled.connect(self._feedback_to)
        self.setCheckable(strip.vertical)
        if strip.vertical:
            self.setFixedHeight(46)
        self._hint()

    def setText(self, text: str) -> None:  # noqa: N802
        super().setText(text)
        if self.key == "exit":
            self.setAccessibleName(text)
            self._hint()
            self.update()

    def _hint(self) -> None:
        label = self.text()
        if self.key == "map":
            hint = f"{label} · 选择地图"
        elif self.strip.vertical:
            hint = f"{label} · 打开工具菜单  →"
        elif self.key in _MENU_KEYS:
            hint = f"{label} · 打开菜单  ↓"
        elif self.shortcut_id:
            bindings = self.strip.shortcuts.shortcut_sequences(self.shortcut_id)
            hint = "   ".join((label, *bindings))
        else:
            hint = label
        self.setToolTip(hint)
        self.setAccessibleDescription(hint)

    def set_status(self, label: str, symbol: str) -> None:
        self.symbol = symbol
        self.setText(label)
        self.setAccessibleName(label)
        self._hint()
        self.update()

    def sync_playback(self, playing: bool, position_s: float) -> None:
        symbol = "pause" if playing else "play"
        if symbol != self.symbol:
            self.set_status("暂停" if playing else "播放", symbol)
        seconds = max(0, int(position_s))
        if self._seconds != seconds:
            self._seconds = seconds
            self._clock = f"{seconds // 60:02d}:{seconds % 60:02d}"
            self.update()

    def nextCheckState(self) -> None:  # noqa: N802
        # Opening a category is not a tool change. StageWorld owns the checked state.
        return

    def set_expanded(self, expanded: bool) -> None:
        self._expanded = expanded
        self._feedback_to()
        self.update()

    def _set_light(self, light: QPointF) -> None:
        self._light = light
        self.update()

    def _release(self) -> None:
        self._feedback_to(rebound=True)

    def _feedback_to(self, *, rebound: bool = False) -> None:
        """Track depth and emphasis together. Reversal always starts on the displayed frame."""
        if self._feedback is not None:
            self._feedback.stop()
        active = self._expanded or self.isChecked() or self.hasFocus()
        target = QPointF(float(self.isDown()), float(active))
        start = self._light
        if not self.isVisible() or should_freeze_ui_motion() or (start == target and not rebound):
            self._set_light(target)
            return
        if self._feedback is None:
            self._feedback = QVariantAnimation(self)
            self._feedback.valueChanged.connect(self._set_light)
        anim = self._feedback
        anim.setCurrentTime(0)
        if rebound:
            anim.setDuration(DURATION_RELEASE_MS)
            anim.setEasingCurve(QEasingCurve.Type.Linear)
            peak = QPointF(max(0.52, start.x()), start.y())
            anim.setKeyValues([(0.0, start), (0.12, peak), (0.58, QPointF(-0.17, target.y())), (1.0, target)])
        else:
            anim.setDuration(DURATION_PRESS_MS if self.isDown() else DURATION_MICRO_MS)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.setKeyValues([(0.0, start), (1.0, target)])
        anim.start()

    def hideEvent(self, event: QHideEvent) -> None:  # noqa: N802
        if self._feedback is not None:
            self._feedback.stop()
        self._hover.stop()
        self._hover.setCurrentTime(0)
        self._light = QPointF(0, float(self.isChecked()))
        super().hideEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        key = event.key()
        arrows = (Qt.Key.Key_Up, Qt.Key.Key_Down) if self.strip.vertical else (Qt.Key.Key_Left, Qt.Key.Key_Right)
        if event.modifiers() == Qt.KeyboardModifier.NoModifier:
            if key in arrows:
                self.strip.step(self, 1 if key == arrows[1] else -1)
                event.accept()
                return
            if (self.strip.vertical and key == Qt.Key.Key_Right) or (self.key in _MENU_KEYS and key == Qt.Key.Key_Down):
                if not event.isAutoRepeat():
                    self.click()
                event.accept()
                return
        super().keyPressEvent(event)

    def focusInEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        self._hint()
        super().focusInEvent(event)
        self._feedback_to()

    def focusOutEvent(self, event: QFocusEvent) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self._feedback_to()

    def enterEvent(self, event: QEnterEvent) -> None:  # noqa: N802
        self._hint()
        super().enterEvent(event)

    def _paint_face(self, p: QPainter, r: QRectF, hot: float, inverse: bool) -> None:
        if self.divider:
            p.fillRect(QRectF(0, 10, 1, r.height() - 20), qcolor("border", 140))
        depth, emphasis = self._light.x(), self._light.y()
        pad = max(0.0, depth * 1.6)
        area = r.adjusted(pad, pad, -pad, -pad)
        path = chamfer_path(area, 9 if self.strip.vertical else 6)
        if inverse:
            p.fillPath(path, qcolor("accent"))
            if hot:
                p.fillPath(path, qcolor("glass_top", round(26 * hot)))
        elif emphasis or hot:
            p.fillPath(path, qcolor("selected_strong", round(100 * emphasis + 52 * hot)))
        if self.isChecked():
            height = 13 + 12 * emphasis
            p.fillRect(QRectF(1, r.center().y() - height / 2, 3, height), qcolor("brand_orange"))
        if depth > 0:
            p.fillPath(path, qcolor("ink", round(40 * depth)))
        if self._expanded or self.hasFocus():
            width = (area.width() - 16) * (0.4 + 0.6 * emphasis)
            focus = QRectF(area.center().x() - width / 2, area.bottom() - 4, width, 2.5)
            p.fillRect(focus, qcolor("glass_top" if inverse else "accent"))

    def _paint_chevron(self, p: QPainter, x: float, y: float) -> None:
        p.save()
        p.translate(x, y)
        if self.strip.vertical:
            p.rotate(-90)
        if self._expanded:
            p.rotate(180)
        pen = QPen(qcolor("accent" if self._expanded or self.isChecked() else "muted"), 1.65)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        for side in (-1, 1):
            p.drawLine(QPointF(3 * side, -1.5), QPointF(0, 1.5))
        p.restore()

    def _paint_caption(self, p: QPainter, r: QRectF, hot: float, inverse: bool) -> None:
        rail = self.strip.vertical
        compact = not rail and r.width() < (106 if self.key == "exit" else 82)
        icon = 28 if rail or self.key == "map" else 20 if compact else 22
        font = ui_font(10.5 if rail or inverse else 9 if compact else 9.5, bold=True)
        p.setFont(font)
        label = p.fontMetrics().horizontalAdvance(self.text())
        if self.key == "exit" and label + icon + 14 > r.width():
            text = self.text()
            if label + 6 > r.width():
                p.setFont(ui_font(8, bold=True))
                text = text[:2] + "\n" + text[2:]
            p.setPen(qcolor("ink"))
            p.drawText(r, _CENTER, text)
            return
        menu = rail or self.key in _MENU_KEYS
        arrow = (10 if compact else 13) if menu else 0
        caption = label + 6 if label + icon + arrow + 14 <= r.width() else 0
        clock = 0
        if self.primary and caption:
            p.setFont(mono_font(10, bold=True))
            digits = p.fontMetrics().horizontalAdvance(self._clock)
            if digits + caption + icon + 30 <= r.width():
                clock = digits + 18
        x = (r.width() - icon - caption - arrow - clock) / 2
        cy = r.center().y()
        lift = max(hot, self._light.y()) * 1.5
        icon_box = QRectF(x, cy - icon / 2 - lift, icon, icon)
        paint_hud_icon(p, self.symbol, icon_box, self.isChecked() or self._expanded, inverse=inverse)
        x += icon
        ink = "accent_fg" if inverse else "ink"
        if caption:
            p.setFont(font)
            p.setPen(qcolor(ink))
            p.drawText(QRectF(x + 6, cy - 15, label, 30), _CENTER, self.text())
            x += caption
        if arrow:
            self._paint_chevron(p, x + arrow - 3, cy)
        if clock:
            p.fillRect(QRectF(x + 9, cy - 8, 1, 16), qcolor("glass_rim", 120))
            p.setFont(mono_font(10, bold=True))
            p.drawText(QRectF(x + 18, cy - 15, clock - 18, 30), _CENTER, self._clock)

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        hot = float(self._hover.currentValue() or 0)
        inverse = self.primary
        with QPainter(self) as p:
            p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
            rect = QRectF(self.rect())
            self._paint_face(p, rect, hot, inverse)
            scale = self.devicePixelRatioF()
            p.translate(0, round(self._light.x() * 2 * scale) / scale)
            self._paint_caption(p, rect, hot, inverse)
