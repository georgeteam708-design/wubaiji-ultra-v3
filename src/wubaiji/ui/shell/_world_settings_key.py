"""An unboxed settings action above the native orbit viewport."""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QApplication, QWidget

from wubaiji.ui.theme.icons import load_tabler_pixmap
from wubaiji.ui.theme.painting import qcolor, ui_font
from wubaiji.ui.theme.tokens import RHINE_PALETTE

from ._world_composition import update_child_pixels
from ._world_home import Key

_LOG = logging.getLogger(__name__)


class OrbitSettingsKey(Key):
    """Keep the full rectangular hit target even where only the sky is visible."""

    def __init__(self, parent: QWidget, action: Callable[[], Any]) -> None:
        super().__init__("选项", "", parent, action)
        self.setObjectName("orbitSettingsKey")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self._native = sys.platform == "win32" and QApplication.platformName() == "windows"
        self.setProperty("stagePerPixel", self._native)
        self._last: tuple[Any, ...] = ()
        self._image = QImage()

    def _gear(self, painter: QPainter, x: float, center_y: float, hot: float) -> None:
        def icon(token: str) -> None:
            pixmap = load_tabler_pixmap("settings", size=22, color=RHINE_PALETTE[token], dpr=self.devicePixelRatioF())
            painter.drawPixmap(QPointF(-11, -11), pixmap)

        painter.save()
        painter.translate(x + 11, center_y)
        painter.rotate(hot * 30)
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            painter.save()
            painter.translate(dx, dy)
            icon("ink")
            painter.restore()
        icon("selected_strong" if hot > 0.1 else "accent_fg")
        painter.restore()

    def _render(self, hot: float) -> QImage:
        ratio = self.devicePixelRatioF()
        image = QImage(self.size() * ratio, QImage.Format.Format_ARGB32_Premultiplied)
        image.setDevicePixelRatio(ratio)
        # Windows passes clicks through fully transparent pixels. A 1/255
        # alpha keeps the empty area interactive without a visible plate.
        image.fill(qcolor("ink", 1))
        with QPainter(image) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.translate(0, 1 if self.isDown() else 0)
            text = QPainterPath()
            text.addText(QPointF(), ui_font(11.5, bold=True), self.text())
            bounds = text.boundingRect()
            x = (self.width() - bounds.width() - 29) / 2
            cy = self.height() / 2
            self._gear(painter, x, cy, hot)
            text.translate(x + 29 - bounds.left(), cy - bounds.center().y())
            pen = QPen(qcolor("ink", 220), 2.3)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.strokePath(text, pen)
            painter.fillPath(text, qcolor("selected_strong" if self.isDown() else "accent_fg"))
            if self.hasFocus() or hot:
                line = QPainterPath()
                span = (self.width() / 2 - x) * (1 if self.hasFocus() else hot)
                line.moveTo(self.width() / 2 - span, cy + 14)
                line.lineTo(self.width() / 2 + span, cy + 14)
                painter.strokePath(line, QPen(qcolor("ink"), 3.5))
                painter.strokePath(line, QPen(qcolor("warm_amber"), 1.8))
        return image

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        handle = int(self.winId()) if self._native and not self.isWindow() else 0
        hot = float(self._hover.currentValue() or 0)
        state = (handle, self.size(), self.devicePixelRatioF(), self.isDown(), self.hasFocus(), hot, self.text())
        if state != self._last:
            self._image = self._render(hot)
            self._last = state
            if handle:
                try:
                    if not update_child_pixels(handle, self._image):
                        _LOG.debug("Using Qt-only settings control")
                except (OSError, AttributeError):
                    _LOG.debug("Per-pixel settings control unavailable", exc_info=True)
        with QPainter(self) as painter:
            painter.drawImage(QPointF(), self._image)
