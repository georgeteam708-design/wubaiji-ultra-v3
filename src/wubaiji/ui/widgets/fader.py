"""Commercial-grade RangeFaderWidget with bipolar/unipolar rendering, fan bands, and precision input."""

from __future__ import annotations

from typing import override

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QEnterEvent,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QWheelEvent,
)
from PySide6.QtWidgets import QMenu, QWidget

from wubaiji.ui.theme.painting import mono_font, qcolor
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class RangeFaderWidget(QWidget):
    """HiDPI QPainter horizontal range fader supporting bipolar 128-center & unipolar 0-baseline.

    Features:
    - Bipolar (128-center) vs unipolar (0-baseline) track fill rendering.
    - `flat`, `one_way` (Ctrl+drag), and `two_way` (Alt+drag) fan spread modes with wing dividers.
    - Fine `Shift+drag` (0.1x precision) for exact DMX positioning.
    - Double-click resets to neutral (`128` when bipolar, `0` when unipolar) and collapses fan to `flat`.
    - Keyboard stepping (`Left`/`Right`/`Up`/`Down` ±1, `Shift` ±10, `PageUp`/`PageDown` ±16, `Home`/`End`).
    - Wheel relative step (±1, `Shift`/`Ctrl` ±10).
    """

    value_changed = Signal(float)
    range_changed = Signal(str, str, float, float)  # ch_type, mode, base, target
    strip_release_requested = Signal(str)

    _HEIGHT = 28
    _PAD_X = 10
    _HANDLE_R = 6.5

    def __init__(
        self,
        ch_type: str = "dimmer",
        color: str = "accent_bright",
        label: str = "",
        *,
        bipolar: bool = False,
        neutral_value: int | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._ch_type = ch_type
        self._color = color
        self._label = label or ch_type
        self._bipolar = bool(bipolar)
        self._neutral = int(neutral_value) if neutral_value is not None else (128 if self._bipolar else 0)
        self._mode = "flat"
        self._base = float(self._neutral)
        self._target = float(self._neutral)
        self._wings = 1
        self._block_size = 1

        self._dragging = False
        self._hover = False
        self._press_x = 0.0
        self._press_base = self._base
        self._press_target = self._target
        self._press_mode = "flat"

        self.setMinimumSize(130, self._HEIGHT)
        self.setFixedHeight(self._HEIGHT)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        set_widget_semantic_props(
            self,
            role="fader",
            variant="bipolar" if self._bipolar else "unipolar",
            active=False,
            repolish=False,
        )

    # ── Public API ───────────────────────────────────────────────────────────

    @property
    def ch_type(self) -> str:
        return self._ch_type

    def is_bipolar(self) -> bool:
        return self._bipolar

    def neutral_value(self) -> int:
        return self._neutral

    def set_bipolar(self, bipolar: bool, *, neutral_value: int | None = None) -> None:
        self._bipolar = bool(bipolar)
        self._neutral = int(neutral_value) if neutral_value is not None else (128 if self._bipolar else 0)
        set_widget_semantic_props(self, variant="bipolar" if self._bipolar else "unipolar")

    def set_value(self, value: float) -> None:
        clamped = max(0.0, min(255.0, float(value)))
        self._mode = "flat"
        self._base = clamped
        self._target = clamped
        self.update()

    def value(self) -> float:
        return self._target

    def set_state(self, mode: str, base: float, target: float) -> None:
        self._mode = mode if mode in ("flat", "one_way", "two_way") else "flat"
        self._base = max(0.0, min(255.0, float(base)))
        self._target = max(0.0, min(255.0, float(target)))
        self.update()

    def state(self) -> tuple[str, float, float]:
        return self._mode, self._base, self._target

    def set_wing_block(self, wings: int, block_size: int) -> None:
        self._wings = max(1, int(wings))
        self._block_size = max(1, int(block_size))
        self.update()

    def reset_to_neutral(self) -> None:
        self._mode = "flat"
        self._base = float(self._neutral)
        self._target = float(self._neutral)
        self.update()
        self.value_changed.emit(self._target)
        self.range_changed.emit(self._ch_type, self._mode, self._base, self._target)

    # ── Coordinate helpers ───────────────────────────────────────────────────

    def _track_rect(self) -> QRectF:
        rect = self.rect()
        return QRectF(
            float(self._PAD_X),
            4.0,
            max(10.0, float(rect.width() - 2 * self._PAD_X)),
            max(8.0, float(rect.height() - 8)),
        )

    def _x_for(self, val: float) -> float:
        r = self._track_rect()
        return r.left() + r.width() * max(0.0, min(1.0, float(val) / 255.0))

    def _v_from_x(self, x: float) -> float:
        r = self._track_rect()
        if r.width() <= 0.0:
            return 0.0
        t = (float(x) - r.left()) / r.width()
        return max(0.0, min(255.0, t * 255.0))

    def _shift_by_delta(self, delta: float) -> None:
        if self._mode == "flat":
            nxt = max(0.0, min(255.0, self._target + delta))
            self._base = nxt
            self._target = nxt
        else:
            lo = min(self._base, self._target)
            hi = max(self._base, self._target)
            clamped = delta
            if lo + clamped < 0.0:
                clamped = -lo
            if hi + clamped > 255.0:
                clamped = 255.0 - hi
            self._base = max(0.0, min(255.0, self._base + clamped))
            self._target = max(0.0, min(255.0, self._target + clamped))
        self.update()
        self.value_changed.emit(self._target)
        self.range_changed.emit(self._ch_type, self._mode, self._base, self._target)

    # ── Qt input events ──────────────────────────────────────────────────────

    @override
    def enterEvent(self, event: QEnterEvent) -> None:
        self._hover = True
        self.update()
        super().enterEvent(event)

    @override
    def leaveEvent(self, event: object) -> None:
        self._hover = False
        self.update()

    @override
    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        menu = QMenu(self)
        reset_act = menu.addAction(f"归位 ({self._neutral})")
        release_act = menu.addAction(f"释放调用层 ({self._ch_type})")
        chosen = menu.exec(event.globalPos())
        if chosen is reset_act:
            self.reset_to_neutral()
        elif chosen is release_act:
            self.strip_release_requested.emit(self._ch_type)

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self._dragging = True
        self._press_x = float(event.position().x())
        self._press_base = self._base
        self._press_target = self._target
        self._press_mode = self._mode
        set_widget_semantic_props(self, active=True)
        # Shift+press starts fine drag from current position without jumping
        if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self._update_from_pointer(float(event.position().x()), event.modifiers())
        event.accept()

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            self._update_from_pointer(float(event.position().x()), event.modifiers())
            event.accept()
            return
        super().mouseMoveEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._update_from_pointer(float(event.position().x()), event.modifiers())
            self._dragging = False
            set_widget_semantic_props(self, active=False)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    @override
    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset_to_neutral()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    @override
    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = event.angleDelta().y() / 120.0
        if abs(steps) < 1e-6:
            return
        fast_mods = Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.ControlModifier
        mult = 10.0 if (event.modifiers() & fast_mods) else 1.0
        self._shift_by_delta(steps * mult)
        event.accept()

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        mods = event.modifiers()
        step = 10.0 if (mods & Qt.KeyboardModifier.ShiftModifier) else 1.0
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Up):
            self._shift_by_delta(step)
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Down):
            self._shift_by_delta(-step)
        elif key == Qt.Key.Key_PageUp:
            self._shift_by_delta(16.0)
        elif key == Qt.Key.Key_PageDown:
            self._shift_by_delta(-16.0)
        elif key == Qt.Key.Key_Home:
            self.set_value(0.0)
            self.value_changed.emit(self._target)
            self.range_changed.emit(self._ch_type, self._mode, self._base, self._target)
        elif key == Qt.Key.Key_End:
            self.set_value(255.0)
            self.value_changed.emit(self._target)
            self.range_changed.emit(self._ch_type, self._mode, self._base, self._target)
        elif key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
            self.reset_to_neutral()
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def _update_from_pointer(self, pos_x: float, mods: Qt.KeyboardModifier) -> None:
        r = self._track_rect()
        cur_v = self._v_from_x(pos_x)
        press_v = self._v_from_x(self._press_x)
        if mods & Qt.KeyboardModifier.AltModifier:
            mode = "two_way"
            base = self._press_base
            target = cur_v
        elif mods & Qt.KeyboardModifier.ControlModifier:
            mode = "one_way"
            base = self._press_base
            target = cur_v
        elif mods & Qt.KeyboardModifier.ShiftModifier:
            # Fine Shift-drag: 0.1x sensitivity relative to press point
            delta_px = pos_x - self._press_x
            delta_v = (delta_px / max(1.0, r.width())) * 255.0 * 0.1
            mode = self._press_mode
            if mode == "flat":
                nxt = max(0.0, min(255.0, self._press_target + delta_v))
                base, target = nxt, nxt
            else:
                base = max(0.0, min(255.0, self._press_base + delta_v))
                target = max(0.0, min(255.0, self._press_target + delta_v))
        else:
            if self._press_mode == "flat":
                mode = "flat"
                base = cur_v
                target = cur_v
            else:
                delta = cur_v - press_v
                mode = self._press_mode
                base = max(0.0, min(255.0, self._press_base + delta))
                target = max(0.0, min(255.0, self._press_target + delta))
        self.set_state(mode, base, target)
        self.value_changed.emit(self._target)
        self.range_changed.emit(self._ch_type, self._mode, self._base, self._target)

    # ── QPainter Rendering ───────────────────────────────────────────────────

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        col = qcolor(self._color)
        fill = QColor(col)
        fill.setAlpha(200 if self._dragging else (125 if self._hover else 78))

        r = self._track_rect()
        cy = r.top() + r.height() * 0.5
        tx = self._x_for(self._target)
        bx = self._x_for(self._base)
        nx = self._x_for(float(self._neutral))

        # Track groove
        border_key = "accent_bright" if self.hasFocus() else ("border_hover" if self._hover else "border")
        p.setPen(QPen(qcolor(border_key), 1.0))
        p.setBrush(qcolor("surface_hover" if (self._hover and not self._dragging) else "input"))
        p.drawRoundedRect(r, 4.0, 4.0)

        is_range = self._mode != "flat" and abs(self._base - self._target) >= 0.5
        if self._mode == "two_way" and is_range:
            span = abs(self._target - self._base)
            lx = self._x_for(max(0.0, self._base - span))
            rx = self._x_for(min(255.0, self._base + span))
            self._paint_fan_band(p, r, lx, rx, col, fill)
            p.setPen(QPen(col, 1.5))
            p.drawLine(QPointF(bx, r.top() + 2.0), QPointF(bx, r.bottom() - 2.0))
        elif self._mode == "one_way" and is_range:
            lx, rx = min(bx, tx), max(bx, tx)
            self._paint_fan_band(p, r, lx, rx, col, fill)
            p.setPen(QPen(col, 1.5))
            p.setBrush(qcolor("input"))
            p.drawEllipse(QPointF(bx, cy), 3.5, 3.5)
        elif self._bipolar:
            # Bipolar fill originates from neutral 128 center
            lx, rx = min(nx, tx), max(nx, tx)
            if rx - lx > 0.5:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fill)
                p.drawRoundedRect(QRectF(lx, r.top() + 2.0, rx - lx, r.height() - 4.0), 3.0, 3.0)
            p.setPen(QPen(qcolor("muted", 160), 1.25))
            p.drawLine(QPointF(nx, r.top() + 2.0), QPointF(nx, r.bottom() - 2.0))
        else:
            # Unipolar fill originates from 0 baseline
            if tx > r.left():
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(fill)
                p.drawRoundedRect(QRectF(r.left(), r.top() + 2.0, tx - r.left(), r.height() - 4.0), 3.0, 3.0)

        # Handle thumb
        handle_col = col.lighter(150) if self._dragging else (col.lighter(120) if self._hover else col)
        p.setPen(QPen(handle_col, 1.8))
        p.setBrush(qcolor("panel"))
        p.drawEllipse(QPointF(tx, cy), self._HANDLE_R, self._HANDLE_R)
        p.setPen(QPen(qcolor("border"), 1.0))
        p.setBrush(col)
        p.drawEllipse(QPointF(tx, cy), 2.8, 2.8)

        # Numeric readout
        val_int = round(self._target)
        if is_range:
            text = f"{round(self._base)}..{val_int}"
        elif self._bipolar:
            signed = val_int - self._neutral
            text = f"{val_int} ({signed:+d})"
        else:
            pct = round((self._target / 255.0) * 100.0)
            text = f"{val_int} ({pct}%)"

        p.setFont(mono_font(8))
        text_rect = r.adjusted(self._HANDLE_R + 4.0, 0.0, -6.0, 0.0)
        p.setPen(QPen(qcolor("ink")))
        p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, text)
        p.end()

    def _paint_fan_band(
        self,
        p: QPainter,
        r: QRectF,
        lx: float,
        rx: float,
        col: QColor,
        fill: QColor,
    ) -> None:
        if rx - lx <= 0.5:
            return
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(lx, r.top() + 2.0, rx - lx, r.height() - 4.0), 3.0, 3.0)
        wings = max(1, self._wings)
        if wings > 1:
            seg_w = (rx - lx) / wings
            seg_col = QColor(col.red(), col.green(), col.blue(), 135)
            p.setPen(QPen(seg_col, 1.0))
            for idx in range(1, wings):
                sx = lx + idx * seg_w
                p.drawLine(QPointF(sx, r.top() + 3.0), QPointF(sx, r.bottom() - 3.0))
