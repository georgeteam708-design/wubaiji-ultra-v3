"""Commercial-grade ColorWheelWidget supporting RGB / RGBW / HSV color mixing."""

from __future__ import annotations

import math
from typing import Final, override

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QConicalGradient,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QRadialGradient,
    QWheelEvent,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from wubaiji.ui.theme.painting import mono_font, qcolor
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props
from wubaiji.ui.theme.tokens import CHROME_COLOR_TOKENS, clamp01

from .fader import RangeFaderWidget

BASE_SWATCHES: Final[tuple[tuple[str, int, int, int], ...]] = (
    ("红", 255, 0, 0),
    ("橙", 255, 153, 0),
    ("黄", 255, 255, 0),
    ("绿", 0, 255, 0),
    ("青", 0, 255, 255),
    ("蓝", 0, 0, 255),
    ("紫", 153, 0, 255),
    ("品红", 255, 0, 255),
)


def hsv_to_rgb(h: float, s: float, v: float) -> tuple[int, int, int]:
    """Pure HSV(0..360, 0..1, 0..1) -> RGB(0..255)."""
    h = float(h) % 360.0
    s = clamp01(s)
    v = clamp01(v)
    c = v * s
    x = c * (1.0 - abs((h / 60.0) % 2.0 - 1.0))
    m = v - c
    seg = int(h // 60.0) % 6
    rgb = (
        (c, x, 0.0),
        (x, c, 0.0),
        (0.0, c, x),
        (0.0, x, c),
        (x, 0.0, c),
        (c, 0.0, x),
    )[seg]
    return (
        round((rgb[0] + m) * 255.0),
        round((rgb[1] + m) * 255.0),
        round((rgb[2] + m) * 255.0),
    )


def rgb_to_hsv(r: int, g: int, b: int) -> tuple[float, float, float]:
    """Pure RGB(0..255) -> HSV(0..360, 0..1, 0..1)."""
    rf = max(0, min(255, int(r))) / 255.0
    gf = max(0, min(255, int(g))) / 255.0
    bf = max(0, min(255, int(b))) / 255.0
    mx, mn = max(rf, gf, bf), min(rf, gf, bf)
    span = mx - mn
    if span <= 1e-9:
        hue = 0.0
    elif mx == rf:
        hue = (60.0 * ((gf - bf) / span)) % 360.0
    elif mx == gf:
        hue = 60.0 * ((bf - rf) / span) + 120.0
    else:
        hue = 60.0 * ((rf - gf) / span) + 240.0
    sat = 0.0 if mx <= 1e-9 else span / mx
    return hue, sat, mx


class _HueSatWheelCanvas(QWidget):
    """Pure QPainter hue-saturation disc + brightness bar."""

    hsv_changed = Signal(float, float, float)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._h = 0.0
        self._s = 1.0
        self._v = 1.0
        self._drag_mode: str | None = None  # "disc" | "val"
        self.setMinimumSize(170, 145)
        self.setCursor(Qt.CursorShape.CrossCursor)

    def hsv(self) -> tuple[float, float, float]:
        return self._h, self._s, self._v

    def set_hsv(self, h: float, s: float, v: float) -> None:
        self._h = float(h) % 360.0
        self._s = clamp01(s)
        self._v = clamp01(v)
        self.update()

    def _disc_rect(self) -> QRectF:
        bar_space = 24.0
        side = max(48.0, min(float(self.width()) - bar_space - 16.0, float(self.height()) - 12.0))
        return QRectF(6.0, (self.height() - side) * 0.5, side, side)

    def _val_rect(self) -> QRectF:
        disc = self._disc_rect()
        return QRectF(disc.right() + 10.0, disc.top(), 14.0, disc.height())

    def _pick_disc(self, pos: QPointF) -> None:
        disc = self._disc_rect()
        radius = disc.width() * 0.5
        dx = pos.x() - disc.center().x()
        dy = pos.y() - disc.center().y()
        self._h = math.degrees(math.atan2(-dy, dx)) % 360.0
        self._s = clamp01(math.hypot(dx, dy) / max(1.0, radius))
        self.update()
        self.hsv_changed.emit(self._h, self._s, self._v)

    def _pick_val(self, pos: QPointF) -> None:
        vr = self._val_rect()
        self._v = clamp01((vr.bottom() - pos.y()) / max(1.0, vr.height()))
        self.update()
        self.hsv_changed.emit(self._h, self._s, self._v)

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position()
        if self._val_rect().adjusted(-4.0, -4.0, 4.0, 4.0).contains(pos):
            self._drag_mode = "val"
            self._pick_val(pos)
        else:
            self._drag_mode = "disc"
            self._pick_disc(pos)
        event.accept()

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_mode == "val":
            self._pick_val(event.position())
        elif self._drag_mode == "disc":
            self._pick_disc(event.position())
        else:
            super().mouseMoveEvent(event)
            return
        event.accept()

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._drag_mode = None
        super().mouseReleaseEvent(event)

    @override
    def wheelEvent(self, event: QWheelEvent) -> None:
        steps = event.angleDelta().y() / 120.0
        if abs(steps) < 1e-6:
            return
        step = 0.05 if (event.modifiers() & Qt.KeyboardModifier.ShiftModifier) else 0.01
        self._v = clamp01(self._v + steps * step)
        self.update()
        self.hsv_changed.emit(self._h, self._s, self._v)
        event.accept()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        disc = self._disc_rect()
        center = disc.center()
        radius = disc.width() * 0.5

        conical = QConicalGradient(center, 0.0)
        for deg in range(0, 361, 60):
            r, g, b = hsv_to_rgb(float(deg), 1.0, 1.0)
            conical.setColorAt(deg / 360.0, QColor(r, g, b))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(conical)
        p.drawEllipse(disc)

        sat_grad = QRadialGradient(center, radius)
        sat_grad.setColorAt(0.0, QColor(255, 255, 255, 255))
        sat_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setBrush(sat_grad)
        p.drawEllipse(disc)

        # Brightness attenuation veil
        if self._v < 0.999:
            p.setBrush(QColor(0, 0, 0, round((1.0 - self._v) * 230.0)))
            p.drawEllipse(disc)

        p.setPen(QPen(qcolor("border"), 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(disc)

        # Disc reticle
        rad = math.radians(self._h)
        reticle = QPointF(
            center.x() + math.cos(rad) * self._s * radius,
            center.y() - math.sin(rad) * self._s * radius,
        )
        p.setPen(QPen(qcolor("ink"), 2.2))
        p.drawEllipse(reticle, 5.5, 5.5)
        p.setPen(QPen(qcolor("surface"), 1.4))
        p.drawEllipse(reticle, 4.5, 4.5)

        # Value bar
        vr = self._val_rect()
        top_rgb = hsv_to_rgb(self._h, self._s, 1.0)
        val_grad = QLinearGradient(vr.left(), vr.top(), vr.left(), vr.bottom())
        val_grad.setColorAt(0.0, QColor(*top_rgb))
        val_grad.setColorAt(1.0, QColor(0, 0, 0))
        p.setPen(QPen(qcolor("border"), 1.0))
        p.setBrush(val_grad)
        p.drawRoundedRect(vr, 4.0, 4.0)

        vy = vr.bottom() - self._v * vr.height()
        p.setPen(QPen(qcolor("surface"), 2.0))
        p.drawLine(QPointF(vr.left() - 2.0, vy), QPointF(vr.right() + 2.0, vy))
        p.end()


class ColorWheelWidget(QWidget):
    """Commercial-grade RGB / RGBW / HSV color wheel widget with swatch strip and W fader."""

    color_changed = Signal(int, int, int, int)  # r, g, b, w (0..255)
    hsv_changed = Signal(float, float, float)  # h, s, v

    def __init__(
        self,
        *,
        mode: str = "rgbw",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._mode = mode.lower() if mode.lower() in ("rgb", "rgbw", "hsv") else "rgbw"
        self._r = 255
        self._g = 128
        self._b = 40
        self._w = 0

        set_widget_semantic_props(self, role="color-picker", variant=self._mode, active=False, repolish=False)

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(6)

        # Mode switch & live readout bar
        top_row = QHBoxLayout()
        top_row.setContentsMargins(0, 0, 0, 0)
        top_row.setSpacing(4)
        self._mode_buttons: dict[str, QPushButton] = {}
        for key, title in (("rgb", "RGB"), ("rgbw", "RGBW"), ("hsv", "HSV")):
            btn = QPushButton(title, self)
            btn.setCheckable(True)
            btn.setChecked(key == self._mode)
            set_widget_semantic_props(btn, role="pill", active=(key == self._mode), repolish=False)
            btn.clicked.connect(lambda _=False, m=key: self.set_mode(m))
            self._mode_buttons[key] = btn
            top_row.addWidget(btn)
        top_row.addStretch(1)
        self._readout = QLabel("", self)
        self._readout.setFont(mono_font(8))
        set_widget_semantic_props(self._readout, role="readout", repolish=False)
        top_row.addWidget(self._readout)
        root.addLayout(top_row)

        self._wheel = _HueSatWheelCanvas(self)
        self._wheel.set_hsv(*rgb_to_hsv(self._r, self._g, self._b))
        self._wheel.hsv_changed.connect(self._on_wheel_hsv)
        root.addWidget(self._wheel, 1)

        # Channel faders for precision RGB / W / HSV editing
        self._white_fader = RangeFaderWidget("W", CHROME_COLOR_TOKENS["white_fader"], "白 W", parent=self)
        self._white_fader.value_changed.connect(self._on_white_changed)
        root.addWidget(self._white_fader)

        # Quick QLC+ 8-base color swatches
        swatch_row = QHBoxLayout()
        swatch_row.setContentsMargins(0, 0, 0, 0)
        swatch_row.setSpacing(3)
        for name, sr, sg, sb in BASE_SWATCHES:
            sw = QPushButton("", self)
            sw.setFixedSize(20, 16)
            sw.setToolTip(name)
            set_widget_semantic_props(sw, role="swatch", variant=f"#{sr:02X}{sg:02X}{sb:02X}", repolish=False)
            sw.clicked.connect(lambda _=False, r=sr, g=sg, b=sb: self.set_rgbw(r, g, b, 0, emit_signal=True))
            swatch_row.addWidget(sw)
        swatch_row.addStretch(1)
        root.addLayout(swatch_row)

        self._sync_ui()

    def mode(self) -> str:
        return self._mode

    def set_mode(self, mode: str) -> None:
        norm = mode.lower() if mode.lower() in ("rgb", "rgbw", "hsv") else "rgbw"
        self._mode = norm
        set_widget_semantic_props(self, variant=self._mode)
        for key, btn in self._mode_buttons.items():
            btn.setChecked(key == self._mode)
            set_widget_semantic_props(btn, active=(key == self._mode))
        self._sync_ui()

    def rgbw(self) -> tuple[int, int, int, int]:
        return self._r, self._g, self._b, self._w

    def hsv(self) -> tuple[float, float, float]:
        return self._wheel.hsv()

    def set_rgbw(self, r: int, g: int, b: int, w: int = 0, *, emit_signal: bool = False) -> None:
        self._r = max(0, min(255, int(r)))
        self._g = max(0, min(255, int(g)))
        self._b = max(0, min(255, int(b)))
        self._w = max(0, min(255, int(w)))
        self._wheel.set_hsv(*rgb_to_hsv(self._r, self._g, self._b))
        self._white_fader.set_value(float(self._w))
        self._sync_ui()
        if emit_signal:
            self.color_changed.emit(self._r, self._g, self._b, self._w)
            self.hsv_changed.emit(*self._wheel.hsv())

    def _on_wheel_hsv(self, h: float, s: float, v: float) -> None:
        self._r, self._g, self._b = hsv_to_rgb(h, s, v)
        self._sync_ui()
        self.hsv_changed.emit(h, s, v)
        self.color_changed.emit(self._r, self._g, self._b, self._w)

    def _on_white_changed(self, value: float) -> None:
        self._w = max(0, min(255, round(value)))
        self._sync_ui()
        self.color_changed.emit(self._r, self._g, self._b, self._w)

    def _sync_ui(self) -> None:
        self._white_fader.setVisible(self._mode == "rgbw")
        if self._mode == "hsv":
            h, s, v = self._wheel.hsv()
            self._readout.setText(f"H{h:03.0f} S{s * 100:02.0f}% V{v * 100:02.0f}%")
        elif self._mode == "rgbw":
            self._readout.setText(f"R{self._r} G{self._g} B{self._b} W{self._w}")
        else:
            self._readout.setText(f"#{self._r:02X}{self._g:02X}{self._b:02X}")
