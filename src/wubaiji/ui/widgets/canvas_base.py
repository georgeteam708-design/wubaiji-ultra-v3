"""Shared Warm-Ivory 2D Pan/Zoom CAD & Stage Canvas base (`PanZoomCanvasWidget` + `paint_canvas_bed`).

Designed for immediate consumption by Wave 2 2D drawing panels (`topview`, `spatial`,
`route`, `audio_mod_draw`, `clip_studio`, `modifier`):
- Paints the exact v2.0.0 Warm-Ivory paper bed (`#E5DFD4 -> #D8D0C2`, `#DFD8CC` TopView,
  `#DFD8CB` Oarsmen, `#FCF9F4` Route/Matrix) via `paint_canvas_bed()`.
- Draws crisp minor (`#C8C0B2`) / major (`#B5AB9A`) grids (line or dot mode) + origin axes (`#998C78`).
- Provides smooth wheel zoom (`1.12x` around cursor), middle/right-drag pan (`Alt+Left` also supported),
  exact world <-> screen transforms, and public `cursor_screen_pos` & `cursor_world_pos` properties.
- ZERO hardcoded hex literals, ZERO inline `setStyleSheet()`.
"""

from __future__ import annotations

import math
from typing import override

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPen, QWheelEvent
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.painting import paint_canvas_bed, paint_floating_pill
from wubaiji.ui.theme.tokens import CANVAS_PAPER_TOKENS


class PanZoomCanvasWidget(QWidget):
    """Reusable Warm-Ivory 2D world-coordinate pan/zoom canvas with crisp grids & axes."""

    view_changed = Signal()
    cursor_moved = Signal(float, float)  # (world_x, world_y)

    _ZOOM_FACTOR = 1.12

    def __init__(
        self,
        *,
        bed_style: str = "paper",
        grid_mode: str = "lines",
        grid_step_world: float = 1.0,
        major_every: int = 5,
        initial_zoom: float = 40.0,
        min_zoom: float = 4.0,
        max_zoom: float = 600.0,
        y_up: bool = False,
        show_grid: bool = True,
        show_axes: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._bed_style: str = bed_style
        self._grid_mode: str = grid_mode if grid_mode in ("lines", "dots") else "lines"
        self._grid_step_world: float = max(1e-4, float(grid_step_world))
        self._major_every: int = max(2, int(major_every))
        self._zoom: float = max(1e-4, float(initial_zoom))
        self._min_zoom: float = max(1e-5, float(min_zoom))
        self._max_zoom: float = max(self._min_zoom, float(max_zoom))
        self._y_up: bool = bool(y_up)
        self._show_grid: bool = bool(show_grid)
        self._show_axes: bool = bool(show_axes)

        self._pan_x: float = 0.0
        self._pan_y: float = 0.0
        self._panning: bool = False
        self._pan_button: Qt.MouseButton = Qt.MouseButton.NoButton
        self._pan_last_pos: QPointF = QPointF(0.0, 0.0)
        self._cursor_screen_pos: QPointF = QPointF(0.0, 0.0)

        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(160, 120)

    # ── Public Properties ────────────────────────────────────────────────────

    @property
    def zoom(self) -> float:
        """Current zoom scale in logical pixels per world unit."""
        return self._zoom

    @zoom.setter
    def zoom(self, value: float) -> None:
        self.set_zoom(value)

    @property
    def pan_x(self) -> float:
        """Horizontal screen offset of world origin from widget center (px)."""
        return self._pan_x

    @property
    def pan_y(self) -> float:
        """Vertical screen offset of world origin from widget center (px)."""
        return self._pan_y

    @property
    def cursor_screen_pos(self) -> QPointF:
        """Latest mouse cursor position in widget-local screen coordinates."""
        return QPointF(self._cursor_screen_pos)

    @property
    def cursor_world_pos(self) -> tuple[float, float]:
        """Latest mouse cursor position converted into world coordinates."""
        return self.screen_to_world(self._cursor_screen_pos.x(), self._cursor_screen_pos.y())

    @property
    def bed_style(self) -> str:
        return self._bed_style

    @bed_style.setter
    def bed_style(self, value: str) -> None:
        self._bed_style = str(value or "paper")
        self.update()

    @property
    def grid_mode(self) -> str:
        return self._grid_mode

    @grid_mode.setter
    def grid_mode(self, value: str) -> None:
        self._grid_mode = "dots" if str(value).lower() == "dots" else "lines"
        self.update()

    @property
    def show_grid(self) -> bool:
        return self._show_grid

    @show_grid.setter
    def show_grid(self, enabled: bool) -> None:
        self._show_grid = bool(enabled)
        self.update()

    @property
    def show_axes(self) -> bool:
        return self._show_axes

    @show_axes.setter
    def show_axes(self, enabled: bool) -> None:
        self._show_axes = bool(enabled)
        self.update()

    @property
    def is_panning(self) -> bool:
        return self._panning

    # ── Coordinate Math & View Controls ──────────────────────────────────────

    def world_to_screen(self, wx: float, wy: float) -> QPointF:
        """Convert world coordinates `(wx, wy)` to widget-local screen `QPointF`."""
        cx = self.width() * 0.5 + self._pan_x
        cy = self.height() * 0.5 + self._pan_y
        sx = cx + float(wx) * self._zoom
        sy = cy - float(wy) * self._zoom if self._y_up else cy + float(wy) * self._zoom
        return QPointF(sx, sy)

    def screen_to_world(self, sx: float, sy: float) -> tuple[float, float]:
        """Convert widget-local screen coordinates `(sx, sy)` to world `(wx, wy)`."""
        cx = self.width() * 0.5 + self._pan_x
        cy = self.height() * 0.5 + self._pan_y
        inv = 1.0 / max(1e-6, self._zoom)
        wx = (float(sx) - cx) * inv
        wy = (cy - float(sy)) * inv if self._y_up else (float(sy) - cy) * inv
        return wx, wy

    def set_zoom(self, scale: float, *, anchor_screen: QPointF | None = None) -> None:
        """Set zoom clamped to `[min_zoom, max_zoom]`, optionally keeping `anchor_screen` fixed."""
        clamped = max(self._min_zoom, min(self._max_zoom, float(scale)))
        if abs(clamped - self._zoom) <= 1e-9:
            return
        if anchor_screen is not None:
            wx, wy = self.screen_to_world(anchor_screen.x(), anchor_screen.y())
            self._zoom = clamped
            after = self.world_to_screen(wx, wy)
            self._pan_x += anchor_screen.x() - after.x()
            self._pan_y += anchor_screen.y() - after.y()
        else:
            self._zoom = clamped
        self.update()
        self.view_changed.emit()

    def set_pan(self, pan_x: float, pan_y: float) -> None:
        self._pan_x = float(pan_x)
        self._pan_y = float(pan_y)
        self.update()
        self.view_changed.emit()

    def pan_by(self, dx: float, dy: float) -> None:
        self.set_pan(self._pan_x + float(dx), self._pan_y + float(dy))

    def reset_view(self, *, default_zoom: float | None = None) -> None:
        """Reset pan to origin and optionally restore zoom."""
        self._pan_x = 0.0
        self._pan_y = 0.0
        if default_zoom is not None:
            self._zoom = max(self._min_zoom, min(self._max_zoom, float(default_zoom)))
        self.update()
        self.view_changed.emit()

    def fit_world_bounds(
        self,
        min_x: float,
        min_y: float,
        max_x: float,
        max_y: float,
        *,
        padding_px: float = 36.0,
    ) -> None:
        """Frame world bounding box cleanly inside the current viewport."""
        span_x = max(1e-4, float(max_x) - float(min_x))
        span_y = max(1e-4, float(max_y) - float(min_y))
        avail_w = max(24.0, float(self.width()) - 2.0 * float(padding_px))
        avail_h = max(24.0, float(self.height()) - 2.0 * float(padding_px))
        zoom = max(self._min_zoom, min(self._max_zoom, avail_w / span_x, avail_h / span_y))
        mid_x = (float(min_x) + float(max_x)) * 0.5
        mid_y = (float(min_y) + float(max_y)) * 0.5
        self._zoom = zoom
        self._pan_x = -mid_x * zoom
        self._pan_y = mid_y * zoom if self._y_up else -mid_y * zoom
        self.update()
        self.view_changed.emit()

    # ── Adaptive Grid Step & Overridable Paint Hooks ─────────────────────────

    def effective_grid_step(self) -> float:
        """Compute readable world-space grid step so screen spacing stays within `[18, 90]px`."""
        step = self._grid_step_world
        px_step = step * self._zoom
        while px_step < 18.0:
            step *= 2.0
            px_step = step * self._zoom
        while px_step > 90.0:
            step *= 0.5
            px_step = step * self._zoom
        return step

    def paint_background(self, painter: QPainter, rect: QRectF) -> None:
        """Paint the Warm-Ivory paper canvas bed (override to customize)."""
        paint_canvas_bed(painter, rect, style=self._bed_style, top_rim=True)

    def paint_grid(self, painter: QPainter, rect: QRectF) -> None:
        """Paint crisp Warm-Ivory minor/major grid lines or dots plus origin axes."""
        if not self._show_grid and not self._show_axes:
            return
        painter.save()
        step = self.effective_grid_step()
        w_min_x, w_top_y = self.screen_to_world(rect.left(), rect.top())
        w_max_x, w_bot_y = self.screen_to_world(rect.right(), rect.bottom())
        x_lo, x_hi = min(w_min_x, w_max_x), max(w_min_x, w_max_x)
        y_lo, y_hi = min(w_top_y, w_bot_y), max(w_top_y, w_bot_y)

        ix_start = math.floor(x_lo / step) - 1
        ix_end = math.ceil(x_hi / step) + 1
        iy_start = math.floor(y_lo / step) - 1
        iy_end = math.ceil(y_hi / step) + 1

        minor_col = QColor(CANVAS_PAPER_TOKENS["grid_minor"])
        major_col = QColor(CANVAS_PAPER_TOKENS["grid_major"])
        axis_col = QColor(CANVAS_PAPER_TOKENS["axis"])

        if self._show_grid:
            if self._grid_mode == "dots":
                minor_pen = QPen(minor_col, 1.4)
                major_pen = QPen(major_col, 2.0)
                max_pts = 160
                if (ix_end - ix_start) <= max_pts and (iy_end - iy_start) <= max_pts:
                    for ix in range(ix_start, ix_end + 1):
                        wx = ix * step
                        is_maj_x = ix % self._major_every == 0
                        for iy in range(iy_start, iy_end + 1):
                            wy = iy * step
                            pt = self.world_to_screen(wx, wy)
                            painter.setPen(major_pen if (is_maj_x and iy % self._major_every == 0) else minor_pen)
                            painter.drawPoint(pt)
            else:
                minor_pen = QPen(minor_col, 1.0)
                major_pen = QPen(major_col, 1.0)
                for ix in range(ix_start, ix_end + 1):
                    if self._show_axes and ix == 0:
                        continue
                    sx = self.world_to_screen(ix * step, 0.0).x()
                    painter.setPen(major_pen if ix % self._major_every == 0 else minor_pen)
                    painter.drawLine(QPointF(sx, rect.top()), QPointF(sx, rect.bottom()))
                for iy in range(iy_start, iy_end + 1):
                    if self._show_axes and iy == 0:
                        continue
                    sy = self.world_to_screen(0.0, iy * step).y()
                    painter.setPen(major_pen if iy % self._major_every == 0 else minor_pen)
                    painter.drawLine(QPointF(rect.left(), sy), QPointF(rect.right(), sy))

        if self._show_axes:
            origin = self.world_to_screen(0.0, 0.0)
            painter.setPen(QPen(axis_col, 1.25))
            if rect.left() <= origin.x() <= rect.right():
                painter.drawLine(QPointF(origin.x(), rect.top()), QPointF(origin.x(), rect.bottom()))
            if rect.top() <= origin.y() <= rect.bottom():
                painter.drawLine(QPointF(rect.left(), origin.y()), QPointF(rect.right(), origin.y()))

        painter.restore()

    def paint_content(self, painter: QPainter, rect: QRectF) -> None:
        """Override in subclasses to paint fixtures, paths, nodes, or stage poses."""
        _ = (painter, rect)

    def paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        """Override in subclasses to paint HUD pills, selection marquees, or cursors."""
        _ = (painter, rect)

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        self.paint_background(painter, rect)
        self.paint_grid(painter, rect)
        self.paint_content(painter, rect)
        self.paint_overlay(painter, rect)
        painter.end()

    # ── Pan / Zoom Mouse & Wheel Interaction ─────────────────────────────────

    def _should_start_pan(self, event: QMouseEvent) -> bool:
        btn = event.button()
        if btn in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            return True
        return bool(btn == Qt.MouseButton.LeftButton and (event.modifiers() & Qt.KeyboardModifier.AltModifier))

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        self._cursor_screen_pos = event.position()
        if self._should_start_pan(event):
            self._panning = True
            self._pan_button = event.button()
            self._pan_last_pos = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        self._cursor_screen_pos = pos
        if self._panning:
            delta = pos - self._pan_last_pos
            self._pan_last_pos = pos
            self.pan_by(delta.x(), delta.y())
            event.accept()
            return
        wx, wy = self.screen_to_world(pos.x(), pos.y())
        self.cursor_moved.emit(wx, wy)
        super().mouseMoveEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._cursor_screen_pos = event.position()
        if self._panning and event.button() == self._pan_button:
            self._panning = False
            self._pan_button = Qt.MouseButton.NoButton
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    @override
    def wheelEvent(self, event: QWheelEvent) -> None:
        pos = event.position()
        self._cursor_screen_pos = pos
        delta_y = event.angleDelta().y()
        if delta_y == 0:
            super().wheelEvent(event)
            return
        steps = delta_y / 120.0
        factor = self._ZOOM_FACTOR**steps
        self.set_zoom(self._zoom * factor, anchor_screen=pos)
        event.accept()


__all__ = [
    "PanZoomCanvasWidget",
    "paint_canvas_bed",
    "paint_floating_pill",
]
