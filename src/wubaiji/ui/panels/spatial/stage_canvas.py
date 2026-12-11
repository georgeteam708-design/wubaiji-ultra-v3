"""Boat Oarsmen 2D/3D Spatial Choreography Warm-Ivory QPainter stage canvas."""

from __future__ import annotations

import math
from typing import Any, override

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPainterPath, QPen, QWheelEvent
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.painting import mono_font, paint_floating_pill, ui_font
from wubaiji.ui.theme.tokens import CANVAS_STAGE_TOKENS, GLASS_TOKENS
from wubaiji.ui.widgets.canvas_base import PanZoomCanvasWidget

from .viewmodel import SpatialChoreographyViewModel, Vec3


class SpatialStageCanvas(PanZoomCanvasWidget):
    """Warm-Ivory HiDPI QPainter stage canvas occupying >=92% of the Boat Oarsmen viewport."""

    play_toggle_requested = Signal()

    def __init__(self, vm: SpatialChoreographyViewModel, parent: QWidget | None = None) -> None:
        super().__init__(
            bed_style="oarsmen",
            grid_mode="lines",
            grid_step_world=2.0,
            major_every=5,
            initial_zoom=28.0,
            min_zoom=4.0,
            max_zoom=160.0,
            y_up=False,
            show_grid=True,
            show_axes=True,
            parent=parent,
        )
        self.vm = vm
        self.setObjectName("spatialStageCanvas")
        self._drawing_rail = False
        self._rail_stroke: list[Vec3] = []
        self._unsub = vm.add_listener(self.update)

    @override
    def closeEvent(self, event: Any) -> None:
        self._unsub()
        super().closeEvent(event)

    @override
    def paint_grid(self, painter: QPainter, rect: QRectF) -> None:
        super().paint_grid(painter, rect)
        origin = self.world_to_screen(0.0, 0.0)
        painter.save()
        painter.setFont(mono_font(8))
        painter.setPen(QColor(CANVAS_STAGE_TOKENS["muted"]))
        if rect.left() <= origin.x() <= rect.right() - 20.0 and rect.top() <= origin.y() <= rect.bottom() - 16.0:
            painter.drawText(QPointF(origin.x() + 5.0, origin.y() - 5.0), "0")
        if rect.top() <= origin.y() <= rect.bottom() - 10.0:
            painter.drawText(QPointF(rect.right() - 18.0, origin.y() - 5.0), "X")
        if rect.left() <= origin.x() <= rect.right() - 16.0:
            painter.drawText(QPointF(origin.x() + 5.0, rect.bottom() - 46.0), "Y")
        painter.restore()

    @override
    def paint_content(self, painter: QPainter, rect: QRectF) -> None:
        _ = rect
        self._draw_rails(painter)
        self._draw_rays_and_ghosts(painter)
        self._draw_fixtures_and_poses(painter)

    @override
    def paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        self._draw_zoom_pill(painter, rect)
        self._draw_bottom_scrubber(painter, rect)

    def _draw_rails(self, painter: QPainter) -> None:
        rail = self.vm.active_rail()
        pts = tuple(self._rail_stroke) if len(self._rail_stroke) >= 2 else (rail.points if rail is not None else ())
        if len(pts) < 2:
            return
        path = QPainterPath()
        path.moveTo(self.world_to_screen(pts[0][0], pts[0][1]))
        for p in pts[1:]:
            path.lineTo(self.world_to_screen(p[0], p[1]))
        if rail is not None and rail.closed and not self._rail_stroke:
            path.closeSubpath()
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(CANVAS_STAGE_TOKENS["rail_orange"]), 2.2))
        painter.drawPath(path)

    def _draw_rays_and_ghosts(self, painter: QPainter) -> None:
        if self.vm.assignment_rays:
            ray_col = QColor(CANVAS_STAGE_TOKENS["border"])
            ray_col.setAlpha(170)
            painter.setPen(QPen(ray_col, 1.15, Qt.PenStyle.DashLine))
            for src, dst in self.vm.assignment_rays:
                painter.drawLine(self.world_to_screen(src[0], src[1]), self.world_to_screen(dst[0], dst[1]))
        ghost_edge = QColor(CANVAS_STAGE_TOKENS["ghost_teal"])
        ghost_fill = QColor(ghost_edge)
        ghost_fill.setAlpha(72)
        painter.setPen(QPen(ghost_edge, 1.5))
        painter.setBrush(ghost_fill)
        for pt in self.vm.ghost_targets:
            painter.drawEllipse(self.world_to_screen(pt[0], pt[1]), 5.5, 5.5)

    def _draw_fixtures_and_poses(self, painter: QPainter) -> None:
        base_map = self.vm.fixture_base_positions_m()
        base_fill = QColor(CANVAS_STAGE_TOKENS["card"])
        base_edge = QColor(CANVAS_STAGE_TOKENS["muted"])
        pose_fill = QColor(CANVAS_STAGE_TOKENS["selection_fill"])
        pose_edge = QColor(CANVAS_STAGE_TOKENS["selection"])
        for fid, base in base_map.items():
            sp_base = self.world_to_screen(base[0], base[1])
            painter.setBrush(base_fill)
            painter.setPen(QPen(base_edge, 1.2))
            painter.drawEllipse(sp_base, 4.0, 4.0)
            pose = self.vm.live_poses.get(fid)
            if pose is not None:
                sp_pose = self.world_to_screen(pose[0], pose[1])
                painter.setBrush(pose_fill)
                painter.setPen(QPen(pose_edge, 1.7))
                painter.drawEllipse(sp_pose, 6.0, 6.0)

    def _draw_zoom_pill(self, painter: QPainter, rect: QRectF) -> None:
        if rect.height() < 80.0:
            return
        pct = max(1, round((self.zoom / 28.0) * 100.0))
        pill_rect = QRectF(12.0, rect.bottom() - 40.0, 52.0, 26.0)
        paint_floating_pill(painter, pill_rect, radius=6.0, fill_alpha=242)
        painter.save()
        painter.setFont(mono_font(8))
        painter.setPen(QColor(CANVAS_STAGE_TOKENS["ink"]))
        painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, f"{pct}%")
        painter.restore()

    def _draw_bottom_scrubber(self, painter: QPainter, rect: QRectF) -> None:
        if rect.width() < 260.0 or rect.height() < 100.0:
            return
        bar_w = min(460.0, rect.width() * 0.56)
        bar_rect = QRectF(rect.center().x() - bar_w * 0.5, rect.bottom() - 42.0, bar_w, 32.0)
        paint_floating_pill(painter, bar_rect, radius=10.0, fill_alpha=239)

        painter.save()
        track_left = bar_rect.left() + 14.0
        track_right = bar_rect.right() - 14.0
        track_span = max(20.0, track_right - track_left)
        tick_col = QColor(GLASS_TOKENS["lane_major"])
        painter.setPen(QPen(tick_col, 1.0))
        for i in range(9):
            tx = track_left + track_span * (i / 8.0)
            tick_h = 7.0 if i % 2 == 0 else 4.0
            painter.drawLine(QPointF(tx, bar_rect.top() + 3.0), QPointF(tx, bar_rect.top() + 3.0 + tick_h))

        u = (self.vm.playhead_s / max(0.2, self.vm.duration_s)) % 1.0
        px = track_left + track_span * u
        painter.setPen(QPen(QColor(CANVAS_STAGE_TOKENS["selection"]), 2.0))
        painter.drawLine(QPointF(px, bar_rect.top() + 4.0), QPointF(px, bar_rect.bottom() - 4.0))

        painter.setFont(ui_font(8.0))
        painter.setPen(QColor(CANVAS_STAGE_TOKENS["muted"]))
        status = f"{self.vm.formation_kind} · {self.vm.inversion_mode} · {self.vm.playhead_s:.2f}s"
        painter.drawText(bar_rect.adjusted(14.0, 8.0, -14.0, -2.0), Qt.AlignmentFlag.AlignCenter, status)
        painter.restore()

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._should_start_pan(event):
            super().mousePressEvent(event)
            return
        pos = event.position()
        if event.button() == Qt.MouseButton.LeftButton and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self._drawing_rail = True
            wx, wy = self.screen_to_world(pos.x(), pos.y())
            self._rail_stroke = [(wx, wy, 0.0)]
            return
        if event.button() == Qt.MouseButton.LeftButton:
            wx, wy = self.screen_to_world(pos.x(), pos.y())
            radius = max(1.0, math.hypot(wx, wy))
            self.vm.apply_formation(center=(0.0, 0.0), radius_m=radius)

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.is_panning:
            super().mouseMoveEvent(event)
            return
        if self._drawing_rail:
            pos = event.position()
            wx, wy = self.screen_to_world(pos.x(), pos.y())
            self._rail_stroke.append((wx, wy, 0.0))
            self.update()
            return
        super().mouseMoveEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.is_panning:
            super().mouseReleaseEvent(event)
            return
        if self._drawing_rail:
            self._drawing_rail = False
            if len(self._rail_stroke) >= 2:
                self.vm.add_rail(self._rail_stroke, name="Drawn Rail")
            self._rail_stroke = []
            self.update()
            return
        super().mouseReleaseEvent(event)

    @override
    def wheelEvent(self, event: QWheelEvent) -> None:
        super().wheelEvent(event)

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space:
            self.play_toggle_requested.emit()
            event.accept()
            self.update()
        else:
            super().keyPressEvent(event)


__all__ = ["SpatialStageCanvas"]
