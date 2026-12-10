"""HiDPI QPainter Warm-Ivory 2D Matrix preview grid canvas."""

from __future__ import annotations

import math
from typing import Any, override

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.painting import mono_font, paint_canvas_bed, paint_grid_lines, ui_font
from wubaiji.ui.theme.tokens import CANVAS_PAPER_TOKENS, EDITOR_IVORY, GLASS_TOKENS

from .viewmodel import MatrixSlideshowViewModel


class MatrixPreviewGrid(QWidget):
    """Interactive Warm-Ivory 2D matrix fixture grid supporting click/drag brush paint & live shading."""

    def __init__(self, vm: MatrixSlideshowViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.vm = vm
        self.setObjectName("matrixPreviewGrid")
        self.setMinimumSize(220, 180)
        self._painting = False
        self._paint_value = 1.0
        self._unsub = vm.add_listener(self.update)

    @override
    def closeEvent(self, event: Any) -> None:
        self._unsub()
        super().closeEvent(event)

    def _cell_center(self, gx: float, gy: float) -> QPointF:
        pad = 28.0
        w = max(20.0, float(self.width()) - 2.0 * pad)
        h = max(20.0, float(self.height()) - 2.0 * pad)
        return QPointF(pad + gx * w, pad + gy * h)

    def _hit_cell_index(self, pos: QPointF) -> int | None:
        best_idx: int | None = None
        best_d = 18.0
        for idx, cell in enumerate(self.vm.cells):
            c = self._cell_center(cell.gx, cell.gy)
            d = math.hypot(pos.x() - c.x(), pos.y() - c.y())
            if d <= best_d:
                best_d = d
                best_idx = idx
        return best_idx

    @override
    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(0.0, 0.0, float(self.width()), float(self.height()))
        paint_canvas_bed(painter, rect, style="matrix", top_rim=True)

        frame_rect = rect.adjusted(10.0, 10.0, -10.0, -10.0)
        painter.setPen(QPen(QColor(GLASS_TOKENS["glass_card_border"]), 1.0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(frame_rect, 6.0, 6.0)
        paint_grid_lines(
            painter,
            frame_rect,
            subdivisions=8,
            center_cross=True,
            minor_color="lane_grid",
            major_color="lane_major",
        )

        if not self.vm.cells:
            painter.setFont(ui_font(9.5, bold=True))
            painter.setPen(QColor(EDITOR_IVORY["ink"]))
            painter.drawText(
                frame_rect.adjusted(12.0, -14.0, -12.0, -14.0),
                Qt.AlignmentFlag.AlignCenter,
                "请先选择设备组",
            )
            painter.setFont(ui_font(8.5))
            painter.setPen(QColor(EDITOR_IVORY["muted"]))
            painter.drawText(
                frame_rect.adjusted(12.0, 12.0, -12.0, 12.0),
                Qt.AlignmentFlag.AlignCenter,
                "(从设备组面板选择泵/阀设备组)",
            )
            painter.end()
            return

        off_col = QColor(GLASS_TOKENS["surface_elevated"])
        idle_border = QColor(GLASS_TOKENS["glass_card_border"])
        active_border = QColor(CANVAS_PAPER_TOKENS["selection"])
        default_on = QColor(GLASS_TOKENS["fl_meter_lo"])
        ink_col = QColor(EDITOR_IVORY["ink"])

        n = len(self.vm.cells)
        radius = max(5.0, min(16.0, 140.0 / max(4.0, math.sqrt(max(1, n)))))
        painter.setFont(mono_font(7, bold=True))
        for idx, cell in enumerate(self.vm.cells):
            pt = self._cell_center(cell.gx, cell.gy)
            lvl = max(0.0, min(1.0, cell.level))
            cr, cg, cb = cell.rgb
            target_col = default_on if (cr, cg, cb) == (255, 255, 255) else QColor(cr, cg, cb)
            fill = QColor(
                round(off_col.red() + (target_col.red() - off_col.red()) * lvl),
                round(off_col.green() + (target_col.green() - off_col.green()) * lvl),
                round(off_col.blue() + (target_col.blue() - off_col.blue()) * lvl),
            )
            painter.setBrush(fill)
            painter.setPen(QPen(active_border if lvl > 0.5 else idle_border, 1.8 if lvl > 0.5 else 1.2))
            painter.drawEllipse(pt, radius, radius)
            if n <= 64:
                painter.setPen(ink_col)
                rect_lbl = QRectF(pt.x() - radius, pt.y() - radius, 2.0 * radius, 2.0 * radius)
                painter.drawText(rect_lbl, Qt.AlignmentFlag.AlignCenter, str(idx + 1))
        painter.end()

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            return
        idx = self._hit_cell_index(event.position())
        if idx is not None:
            self._painting = True
            self._paint_value = 0.0 if self.vm.cells[idx].level > 0.5 else self.vm.brush_level
            self.vm.set_cell_level(idx, self._paint_value)

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._painting:
            idx = self._hit_cell_index(event.position())
            if idx is not None:
                self.vm.set_cell_level(idx, self._paint_value)

    @override
    def mouseReleaseEvent(self, _event: QMouseEvent) -> None:
        self._painting = False


__all__ = ["MatrixPreviewGrid"]
