"""Commercial-grade XYJoystickWidget with 16-bit precision readout, spring-return, and instant R record."""

from __future__ import annotations

import math
from typing import override

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QEnterEvent,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QWidget

from wubaiji.domain.fixtures import motor_8bit_to_16bit_pair
from wubaiji.ui.theme.painting import mono_font, paint_grid_lines, qcolor
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import clamp01


class XYJoystickWidget(QWidget):
    """HiDPI QPainter 2D/3D joystick pad with 16-bit readout and optional spring-return.

    Explicitly obeys product veto: NO 2-beat Pre-Roll / 3-2-1-REC countdown.
    Pressing `R` toggles instant recording immediately.
    """

    position_changed = Signal(float, float)  # normalized [0..1, 0..1]
    position_16bit_changed = Signal(int, int)  # 16-bit [0..65535, 0..65535]
    record_toggled = Signal(bool)
    bind_clicked = Signal()

    def __init__(
        self,
        *,
        spring_return: bool = False,
        astrolabe_well: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._x = 0.5
        self._y = 0.5
        self._target_x = 0.5
        self._target_y = 0.5
        self._spring_return = bool(spring_return)
        self._astrolabe_well = bool(astrolabe_well)
        self._dragging = False
        self._hover = False
        self._binding_mode = False
        self._recording = False
        self._press_pos = QPointF(0.0, 0.0)
        self._press_xy = (0.5, 0.5)

        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._step_spring)

        self.setMinimumSize(172, 172)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        set_widget_semantic_props(
            self,
            role="joystick",
            variant="astrolabe" if self._astrolabe_well else "xy",
            active=False,
            repolish=False,
        )

    # ── Public API ───────────────────────────────────────────────────────────

    def position(self) -> tuple[float, float]:
        return self._x, self._y

    def position_16bit(self) -> tuple[int, int]:
        cx, fx = motor_8bit_to_16bit_pair(self._x * 255.0)
        cy, fy = motor_8bit_to_16bit_pair(self._y * 255.0)
        return (cx << 8) | fx, (cy << 8) | fy

    def position_8bit_pairs(self) -> tuple[tuple[int, int], tuple[int, int]]:
        return (
            motor_8bit_to_16bit_pair(self._x * 255.0),
            motor_8bit_to_16bit_pair(self._y * 255.0),
        )

    def set_position(self, x: float, y: float, *, emit_signal: bool = False) -> None:
        self._x = clamp01(x)
        self._y = clamp01(y)
        self._target_x = self._x
        self._target_y = self._y
        self.update()
        if emit_signal:
            self._emit_position()

    def set_spring_return(self, enabled: bool) -> None:
        self._spring_return = bool(enabled)
        self._sync_timer()
        self.update()

    def is_spring_return(self) -> bool:
        return self._spring_return

    def set_binding_mode(self, enabled: bool) -> None:
        self._binding_mode = bool(enabled)
        self.setCursor(Qt.CursorShape.PointingHandCursor if self._binding_mode else Qt.CursorShape.CrossCursor)
        self.update()

    def set_recording(self, recording: bool) -> None:
        """Instant record state (no countdown / no pre-roll)."""
        rec = bool(recording)
        if self._recording == rec:
            return
        self._recording = rec
        set_widget_semantic_props(self, active=self._recording)
        self.record_toggled.emit(self._recording)

    def is_recording(self) -> bool:
        return self._recording

    # ── Internal spring & geometry ───────────────────────────────────────────

    def _pad_rect(self) -> QRectF:
        side = max(40.0, float(min(self.width(), self.height())) - 40.0)
        left = (self.width() - side) * 0.5
        top = 12.0
        return QRectF(left, top, side, side)

    def _sync_timer(self) -> None:
        if not self.isVisible():
            self._timer.stop()
            return
        if self._spring_return and not self._dragging and (abs(self._x - 0.5) > 1e-4 or abs(self._y - 0.5) > 1e-4):
            if not self._timer.isActive():
                self._timer.start()
        else:
            self._timer.stop()

    def _step_spring(self) -> None:
        if not self._spring_return or self._dragging:
            self._timer.stop()
            return
        dx = 0.5 - self._x
        dy = 0.5 - self._y
        if math.hypot(dx, dy) < 0.002:
            self._x, self._y = 0.5, 0.5
            self._timer.stop()
        else:
            self._x += dx * 0.22
            self._y += dy * 0.22
        self._emit_position()
        self.update()

    def _emit_position(self) -> None:
        self.position_changed.emit(self._x, self._y)
        u16_x, u16_y = self.position_16bit()
        self.position_16bit_changed.emit(u16_x, u16_y)

    # ── Qt events ────────────────────────────────────────────────────────────

    @override
    def showEvent(self, event: object) -> None:
        self._sync_timer()

    @override
    def hideEvent(self, event: object) -> None:
        self._dragging = False
        self._timer.stop()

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
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._binding_mode and event.button() == Qt.MouseButton.LeftButton:
            self.bind_clicked.emit()
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        self._dragging = True
        self._press_pos = event.position()
        self._press_xy = (self._x, self._y)
        self._timer.stop()
        if not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self._apply_pointer(event.position(), fine=False)
        event.accept()

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._dragging:
            fine = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._apply_pointer(event.position(), fine=fine)
            event.accept()
            return
        super().mouseMoveEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self._sync_timer()
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    @override
    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self._binding_mode:
            self.set_position(0.5, 0.5, emit_signal=True)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_R:
            # Instant record toggle — zero Pre-Roll / countdown
            self.set_recording(not self._recording)
            event.accept()
            return
        step = 0.002 if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 0.02
        if key == Qt.Key.Key_Left:
            self.set_position(self._x - step, self._y, emit_signal=True)
        elif key == Qt.Key.Key_Right:
            self.set_position(self._x + step, self._y, emit_signal=True)
        elif key == Qt.Key.Key_Up:
            self.set_position(self._x, self._y - step, emit_signal=True)
        elif key == Qt.Key.Key_Down:
            self.set_position(self._x, self._y + step, emit_signal=True)
        elif key in (Qt.Key.Key_Home, Qt.Key.Key_Space):
            self.set_position(0.5, 0.5, emit_signal=True)
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def _apply_pointer(self, pos: QPointF, *, fine: bool) -> None:
        pad = self._pad_rect()
        if fine:
            dx = (pos.x() - self._press_pos.x()) / max(1.0, pad.width()) * 0.12
            dy = (pos.y() - self._press_pos.y()) / max(1.0, pad.height()) * 0.12
            self._x = clamp01(self._press_xy[0] + dx)
            self._y = clamp01(self._press_xy[1] + dy)
        else:
            self._x = clamp01((pos.x() - pad.left()) / max(1.0, pad.width()))
            self._y = clamp01((pos.y() - pad.top()) / max(1.0, pad.height()))
        self._emit_position()
        self.update()

    # ── QPainter Rendering ───────────────────────────────────────────────────

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        pad = self._pad_rect()
        border_key = (
            "running"
            if self._recording
            else ("rhine_teal" if self._binding_mode else ("accent_bright" if self._dragging else "border"))
        )
        if self._astrolabe_well:
            well_grad = QLinearGradient(pad.left(), pad.top(), pad.left(), pad.bottom())
            well_grad.setColorAt(0.0, qcolor("astro_deep_top"))
            well_grad.setColorAt(1.0, qcolor("astro_deep_bot"))
            p.setPen(QPen(qcolor("astro_ring_gold" if not self._recording else "running"), 1.5))
            p.setBrush(well_grad)
            p.drawRoundedRect(pad, 12.0, 12.0)
            paint_grid_lines(
                p,
                pad.adjusted(4.0, 4.0, -4.0, -4.0),
                subdivisions=4,
                center_cross=True,
                minor_color="crt_grid_line",
                major_color="astro_muted_ink",
            )
            p.setPen(QPen(qcolor("astro_ring_gold", 120), 1.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(pad.center(), pad.width() * 0.34, pad.height() * 0.34)
        else:
            p.setPen(QPen(qcolor(border_key), 1.6 if (self._recording or self._binding_mode) else 1.0))
            p.setBrush(qcolor("surface"))
            p.drawRoundedRect(pad, 6.0, 6.0)
            paint_grid_lines(p, pad, subdivisions=4, center_cross=True)

        center = pad.center()
        tip = QPointF(pad.left() + self._x * pad.width(), pad.top() + self._y * pad.height())

        # Vector tether
        idle_accent = "astro_ring_gold" if self._astrolabe_well else "accent_bright"
        accent = qcolor("running" if self._recording else ("rhine_teal" if self._binding_mode else idle_accent))
        tether = qcolor("running" if self._recording else ("astro_star_ink" if self._astrolabe_well else "accent"), 155)
        p.setPen(QPen(tether, 1.5))
        p.drawLine(center, tip)

        # Crosshair reticle at tip
        p.setPen(QPen(accent, 1.8))
        p.setBrush(qcolor("astro_deep_top" if self._astrolabe_well else "surface"))
        p.drawEllipse(tip, 7.0, 7.0)
        p.setBrush(accent)
        p.drawEllipse(tip, 2.8, 2.8)

        # 16-bit precision readout footer
        (cx, fx), (cy, fy) = self.position_8bit_pairs()
        u16_x, u16_y = self.position_16bit()
        rec_tag = " [REC]" if self._recording else ""
        readout = f"X {cx:03d}.{fx:03d} ({u16_x:5d})  Y {cy:03d}.{fy:03d} ({u16_y:5d}){rec_tag}"
        p.setFont(mono_font(8, bold=self._recording))
        p.setPen(QPen(qcolor("running" if self._recording else "ink")))
        footer = QRectF(4.0, pad.bottom() + 4.0, max(10.0, self.width() - 8.0), 20.0)
        p.drawText(footer, Qt.AlignmentFlag.AlignCenter, readout)
        p.end()
