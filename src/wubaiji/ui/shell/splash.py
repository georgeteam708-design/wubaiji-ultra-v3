"""Warm-Ivory animated startup splash (`760×460`) matching v2.0.0 `v2_splash.png`.

Design invariants:
- Pure PySide6 `QPainter` rendering driven strictly by `ui/theme/tokens.py` (ZERO hardcoded hexes).
- Loads crisp multi-res light brand emblem via `load_app_icon_pixmap(200)`.
- Skipped cleanly under `--check-boot`, `offscreen` tests, or `WUBAIJI_NO_SPLASH=1`.
"""

from __future__ import annotations

import math
from typing import override

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.icons import load_app_icon_pixmap
from wubaiji.ui.theme.painting import ui_font
from wubaiji.ui.theme.tokens import CHROME_COLOR_TOKENS, EDITOR_IVORY, GLASS_TOKENS

SPLASH_WIDTH: int = 760
SPLASH_HEIGHT: int = 460


def build_splash_background(width: int, height: int, ratio: float = 1.0) -> QPixmap:
    """Render cached offscreen Warm-Ivory architectural grid card for the startup splash."""
    dpr = max(1.0, float(ratio))
    base = QPixmap(round(width * dpr), round(height * dpr))
    base.setDevicePixelRatio(dpr)
    base.fill(Qt.GlobalColor.transparent)

    painter = QPainter(base)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    painter.setPen(QPen(QColor(EDITOR_IVORY["border"]), 1.0))
    painter.setBrush(QColor(EDITOR_IVORY["panel"]))
    painter.drawRoundedRect(QRectF(0.5, 0.5, width - 1.0, height - 1.0), 14.0, 14.0)

    grad = QLinearGradient(0.0, float(height), float(width), 0.0)
    grad.setColorAt(0.0, QColor(EDITOR_IVORY["panel"]))
    grad.setColorAt(0.55, QColor(EDITOR_IVORY["surface"]))
    grad.setColorAt(1.0, QColor(EDITOR_IVORY["panel"]))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(grad)
    painter.drawRoundedRect(QRectF(1.0, 1.0, width - 2.0, height - 2.0), 13.0, 13.0)

    grid = QColor(EDITOR_IVORY["border"])
    grid.setAlpha(24)
    painter.setPen(QPen(grid, 1.0))
    for x in range(46, width, 46):
        painter.drawLine(QPointF(float(x), 1.0), QPointF(float(x), float(height - 64)))
    for y in range(46, height - 64, 46):
        painter.drawLine(QPointF(1.0, float(y)), QPointF(float(width - 1), float(y)))

    footer_clip = QPainterPath()
    footer_clip.addRoundedRect(QRectF(1.0, 1.0, width - 2.0, height - 2.0), 13.0, 13.0)
    painter.setClipPath(footer_clip)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(EDITOR_IVORY["panel"]))
    painter.drawRect(QRectF(1.0, float(height - 64), float(width - 2), 63.0))

    divider = QColor(EDITOR_IVORY["border"])
    divider.setAlpha(78)
    painter.setPen(QPen(divider, 1.0))
    painter.drawLine(QPointF(1.0, float(height - 64)), QPointF(float(width - 1), float(height - 64)))
    painter.end()
    return base


class WarmIvorySplash(QWidget):
    """760×460 Warm-Ivory animated startup splash featuring the official light brand emblem."""

    def __init__(self, *, min_show_ms: int = 800, title: str = "雾白纪 ULTRA") -> None:
        flags = Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowDoesNotAcceptFocus
        super().__init__(None, flags)
        self.setObjectName("wubaiji_warm_ivory_splash")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setWindowTitle(title)
        self._w = SPLASH_WIDTH
        self._h = SPLASH_HEIGHT
        self.resize(self._w, self._h)
        self._center_on_screen()

        self._t: int = 0
        self._msg: str = "正在启动…"
        self._exiting: bool = False
        self._fade_started: bool = False
        self._min_show_ms: int = max(0, int(min_show_ms))

        self._elapsed = QElapsedTimer()
        self._elapsed.start()

        self._status_font = ui_font(9.0)
        self._brand_font = ui_font(13.0, weight=QFont.Weight.DemiBold)
        self._brand_width = QFontMetrics(self._brand_font, self).horizontalAdvance(title) + 4
        self._icon_pix = load_app_icon_pixmap(200)
        self._base = build_splash_background(self._w, self._h, self.devicePixelRatioF())

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _center_on_screen(self) -> None:
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            x = geo.left() + (geo.width() - self._w) // 2
            y = geo.top() + (geo.height() - self._h) // 2
            self.move(x, y)

    def show_message(self, message: str) -> None:
        self._msg = str(message)
        self.update()

    def showMessage(self, message: str) -> None:  # noqa: N802
        self.show_message(message)

    def begin_exit(self, *, immediate: bool = False) -> None:
        if immediate or self._min_show_ms <= 0:
            self._timer.stop()
            self.close()
            return
        if self._fade_started:
            return
        self._fade_started = True
        remain = self._min_show_ms - int(self._elapsed.elapsed())
        if remain > 0:
            QTimer.singleShot(remain, self._start_fade)
        else:
            self._start_fade()

    def _start_fade(self) -> None:
        self._exiting = True

    def _tick(self) -> None:
        self._t += 1
        if self._exiting:
            nxt = max(0.0, self.windowOpacity() - 0.12)
            self.setWindowOpacity(nxt)
            if nxt <= 0.02:
                self._timer.stop()
                self.close()
                return
        self.update()

    def _draw_backdrop_fx(self, painter: QPainter, iy: int, isz: int, bob: int) -> None:
        cx = self._w * 0.5
        cy = float(iy) + isz * 0.5 + float(bob)
        glow_r = (isz + 140) * 0.5
        spot_a = 34 + int(22 * (1.0 + math.sin(self._t * 0.038)))

        amber = QColor(GLASS_TOKENS["caustic_amber"])
        cream = QColor(GLASS_TOKENS["caustic_cream"])
        sky = QColor(CHROME_COLOR_TOKENS["splash_sweep_blue"])

        spot = QRadialGradient(cx, cy, glow_r)
        cream.setAlpha(spot_a)
        spot.setColorAt(0.00, cream)
        amber.setAlpha(28)
        spot.setColorAt(0.52, amber)
        sky.setAlpha(14)
        spot.setColorAt(0.85, sky)
        sky_zero = QColor(sky)
        sky_zero.setAlpha(0)
        spot.setColorAt(1.00, sky_zero)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QBrush(spot))
        painter.drawEllipse(QRectF(cx - glow_r, cy - glow_r, glow_r * 2.0, glow_r * 2.0))

        band_x = ((self._t * 4.6) % (self._w + 520)) - 420
        sweep_amber = QColor(CHROME_COLOR_TOKENS["splash_sweep_amber"])
        sweep_zero = QColor(sweep_amber)
        sweep_zero.setAlpha(0)
        sweep_mid = QColor(GLASS_TOKENS["caustic_amber"])
        sweep_mid.setAlpha(16)
        band = QLinearGradient(0.0, 0.0, 340.0, 0.0)
        band.setColorAt(0.0, sweep_zero)
        band.setColorAt(0.5, sweep_mid)
        band.setColorAt(1.0, sweep_zero)
        painter.save()
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(1.0, 1.0, self._w - 2.0, self._h - 2.0), 13.0, 13.0)
        painter.setClipPath(clip)
        painter.setBrush(QBrush(band))
        painter.translate(band_x, 0.0)
        painter.shear(0.25, 0.0)
        painter.drawRect(QRectF(0.0, -2.0, 340.0, float(self._h + 4)))
        painter.restore()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.drawPixmap(0, 0, self._base)

        def _fade(t0: float, speed: float = 15.0) -> float:
            return max(0.0, min(1.0, (self._t - t0) * speed / 100.0))

        isz = 200
        ix = (self._w - isz) // 2
        iy = int(self._h * 0.36) - isz // 2
        bob = int(3.0 * math.sin(self._t * 0.032))
        self._draw_backdrop_fx(p, iy, isz, bob)

        sc = 0.96 + 0.04 * _fade(1.0, 22.0)
        if not self._icon_pix.isNull():
            p.setOpacity(max(0.25, _fade(0.0, 25.0)))
            target = QRectF(
                ix + isz * (1.0 - sc) * 0.5,
                iy + isz * (1.0 - sc) * 0.5 + bob,
                isz * sc,
                isz * sc,
            )
            p.drawPixmap(target, self._icon_pix, QRectF(self._icon_pix.rect()))
            p.setOpacity(1.0)

        sy = self._h - 64
        p.setPen(QColor(EDITOR_IVORY["ink"]))
        p.setFont(self._brand_font)
        p.drawText(
            QRectF(24.0, float(sy), float(self._brand_width), 64.0),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self.windowTitle(),
        )

        px0 = float(48 + self._brand_width)
        px1 = float(self._w - 24)
        span = max(20.0, px1 - px0)
        p.setPen(QPen(QColor(EDITOR_IVORY["border"]), 3.0))
        p.drawLine(QPointF(px0, float(sy + 24)), QPointF(px1, float(sy + 24)))

        seg, echo = 170.0, 100.0
        period = span + seg + echo
        ph = (self._t * 3.4) % period
        sx = px0 + ph - seg - echo

        a0, a1 = max(px0, sx - echo), min(px1, sx)
        if a1 > a0:
            t_col0 = QColor(CHROME_COLOR_TOKENS["splash_sweep_amber"])
            t_col0.setAlpha(0)
            t_col1 = QColor(GLASS_TOKENS["caustic_amber"])
            t_col1.setAlpha(110)
            tail = QLinearGradient(sx - echo, float(sy + 24), sx, float(sy + 24))
            tail.setColorAt(0.0, t_col0)
            tail.setColorAt(1.0, t_col1)
            p.setPen(QPen(QBrush(tail), 3.0))
            p.drawLine(QPointF(a0, float(sy + 24)), QPointF(a1, float(sy + 24)))

        b0, b1 = max(px0, sx), min(px1, sx + seg)
        if b1 > b0:
            s0 = QColor(CHROME_COLOR_TOKENS["splash_sweep_blue"])
            s0.setAlpha(0)
            s1 = QColor(CHROME_COLOR_TOKENS["splash_sweep_blue_hi"])
            s1.setAlpha(240)
            line = QLinearGradient(sx, float(sy + 24), sx + seg, float(sy + 24))
            line.setColorAt(0.0, s0)
            line.setColorAt(0.5, s1)
            line.setColorAt(1.0, s0)
            p.setPen(QPen(QBrush(line), 3.0))
            p.drawLine(QPointF(b0, float(sy + 24)), QPointF(b1, float(sy + 24)))

        p.setPen(QColor(EDITOR_IVORY["muted"]))
        p.setFont(self._status_font)
        p.drawText(
            QRectF(px0, float(sy + 34), span, 20.0),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            self._msg,
        )
        p.end()


__all__ = [
    "SPLASH_HEIGHT",
    "SPLASH_WIDTH",
    "WarmIvorySplash",
    "build_splash_background",
]
