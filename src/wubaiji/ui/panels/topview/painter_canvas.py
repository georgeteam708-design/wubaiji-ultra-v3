"""HiDPI QPainter 2D TopView canvas inheriting `PanZoomCanvasWidget` with WGPU underlay."""

from __future__ import annotations

import math
from typing import Any, override

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.painting import mono_font, paint_floating_pill, ui_font
from wubaiji.ui.theme.tokens import CANVAS_PAPER_TOKENS, EDITOR_IVORY, GLASS_TOKENS
from wubaiji.ui.widgets.canvas_base import PanZoomCanvasWidget

from .viewmodel import GRID_BASE_STEP, MAX_VIEW_SCALE, MIN_VIEW_SCALE, PointLayoutSpec, TopViewViewModel, grid_step_for
from .wgpu_surface import TopViewWgpuOwner

_RULER_TOP_H = 22.0
_RULER_LEFT_W = 28.0


class TopViewPainterCanvas(PanZoomCanvasWidget):
    """Warm-Ivory HiDPI 2D CAD canvas hosting hit-testing, rulers, minimap & WGPU underlay."""

    def __init__(self, vm: TopViewViewModel, parent: QWidget | None = None, *, enable_wgpu: bool = True) -> None:
        super().__init__(
            bed_style="topview",
            grid_mode="lines",
            grid_step_world=GRID_BASE_STEP,
            major_every=4,
            initial_zoom=vm.camera.scale,
            min_zoom=MIN_VIEW_SCALE,
            max_zoom=MAX_VIEW_SCALE,
            y_up=False,
            show_grid=True,
            show_axes=True,
            parent=parent,
        )
        self.vm = vm
        self.setObjectName("topViewCanvas")
        self._dragging_fixtures = False
        self._drag_last_world: tuple[float, float] = (0.0, 0.0)
        self._drag_origin_world: tuple[float, float] = (0.0, 0.0)
        self._drag_current_world: tuple[float, float] = (0.0, 0.0)
        self._lasso_world: list[tuple[float, float]] = []
        self._drag_active = False
        self._floorplan_pixmap: QPixmap | None = None
        self._floorplan_path: str = ""
        self._wgpu_active_frame = False
        self._wgpu_owner: TopViewWgpuOwner | None = TopViewWgpuOwner(self, vm) if enable_wgpu else None
        self._sync_from_camera()
        self._unsub = vm.add_listener(self._on_vm_changed)

    def _on_vm_changed(self) -> None:
        self._sync_from_camera()
        self.update()

    def _sync_from_camera(self) -> None:
        cam = self.vm.camera
        self._zoom = max(self._min_zoom, min(self._max_zoom, float(cam.scale)))
        self._pan_x = float(cam.offset_x) - 0.5 * float(max(1, self.width()))
        self._pan_y = float(cam.offset_y) - 0.5 * float(max(1, self.height()))

    @override
    def effective_grid_step(self) -> float:
        return grid_step_for(self.vm.camera.scale)

    @override
    def world_to_screen(self, wx: float, wy: float) -> QPointF:
        sx, sy = self.vm.camera.world_to_screen(wx, wy)
        return QPointF(sx, sy)

    @override
    def screen_to_world(self, sx: float, sy: float) -> tuple[float, float]:
        return self.vm.camera.screen_to_world(sx, sy)

    @override
    def pan_by(self, dx: float, dy: float) -> None:
        self.vm.camera.pan_by(dx, dy)
        self._sync_from_camera()
        self.update()
        self.view_changed.emit()

    @override
    def set_zoom(self, scale: float, *, anchor_screen: QPointF | None = None) -> None:
        cur = max(MIN_VIEW_SCALE, self.vm.camera.scale)
        clamped = max(self._min_zoom, min(self._max_zoom, float(scale)))
        if abs(clamped - cur) <= 1e-9:
            return
        ax = anchor_screen.x() if anchor_screen is not None else 0.5 * float(self.width())
        ay = anchor_screen.y() if anchor_screen is not None else 0.5 * float(self.height())
        self.vm.camera.zoom_at(clamped / cur, ax, ay)
        self._sync_from_camera()
        self.update()
        self.view_changed.emit()

    @override
    def closeEvent(self, event: Any) -> None:
        self._unsub()
        if self._wgpu_owner is not None:
            self._wgpu_owner.close()
        super().closeEvent(event)

    @override
    def resizeEvent(self, event: Any) -> None:
        self.vm.camera.viewport_w = float(max(1, self.width()))
        self.vm.camera.viewport_h = float(max(1, self.height()))
        self._sync_from_camera()
        super().resizeEvent(event)

    def _ensure_floorplan_pixmap(self) -> QPixmap | None:
        path = self.vm.floorplan.image_path
        if not path:
            self._floorplan_pixmap = None
            self._floorplan_path = ""
            return None
        if path != self._floorplan_path:
            pix = QPixmap(path)
            self._floorplan_pixmap = pix if not pix.isNull() else None
            self._floorplan_path = path
        return self._floorplan_pixmap

    @override
    def paintEvent(self, event: Any) -> None:
        self._wgpu_active_frame = self._wgpu_owner is not None and self._wgpu_owner.before_canvas_paint()
        super().paintEvent(event)

    @override
    def paint_background(self, painter: QPainter, rect: QRectF) -> None:
        if not self._wgpu_active_frame:
            super().paint_background(painter, rect)

    @override
    def paint_grid(self, painter: QPainter, rect: QRectF) -> None:
        if not self._wgpu_active_frame:
            super().paint_grid(painter, rect)

    @override
    def paint_content(self, painter: QPainter, rect: QRectF) -> None:
        _ = rect
        self._draw_floorplan(painter)
        if not self._wgpu_active_frame:
            self._draw_fixtures(painter)
        else:
            self._draw_telemetry_halos_and_badges(painter)
        self._draw_wing_bands(painter)
        self._draw_point_layout_preview(painter)
        self._draw_selection_overlay(painter)

    @override
    def paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        if not self.vm.fixtures() and not self._drag_active and not self.vm.point_layout_preview:
            self._draw_empty_state(painter, rect)
        self._draw_rulers(painter, rect)
        self._draw_minimap(painter, rect)
        self._draw_hud_pill(painter, rect, wgpu_active=self._wgpu_active_frame)

    def _draw_floorplan(self, painter: QPainter) -> None:
        fp = self.vm.floorplan
        if not fp.visible or not fp.image_path:
            return
        cam = self.vm.camera
        sx, sy = cam.world_to_screen(fp.offset_x, fp.offset_y)
        painter.save()
        painter.setOpacity(fp.opacity)
        painter.translate(sx, sy)
        painter.rotate(fp.rotation_deg)
        pix = self._ensure_floorplan_pixmap()
        if pix is not None:
            w = pix.width() * fp.scale_x * cam.scale
            h = pix.height() * fp.scale_y * cam.scale
            painter.drawPixmap(QRectF(-0.5 * w, -0.5 * h, w, h), pix, QRectF(pix.rect()))
        else:
            w = 400.0 * fp.scale_x * cam.scale
            h = 300.0 * fp.scale_y * cam.scale
            painter.setPen(QPen(QColor(CANVAS_PAPER_TOKENS["border"]), 1.0, Qt.PenStyle.DashLine))
            painter.drawRect(QRectF(-0.5 * w, -0.5 * h, w, h))
        painter.restore()

    def _draw_fixtures(self, painter: QPainter) -> None:
        cam = self.vm.camera
        selected_set = set(self.vm.selected_ids)
        radius = max(4.5, min(14.0, 8.0 * (cam.scale / 0.25) ** 0.35))
        fill_idle = QColor(CANVAS_PAPER_TOKENS["card"])
        edge_idle = QColor(CANVAS_PAPER_TOKENS["border"])
        fill_sel = QColor(CANVAS_PAPER_TOKENS["selection_fill"])
        edge_sel = QColor(CANVAS_PAPER_TOKENS["selection"])
        for fx in self.vm.fixtures():
            sx, sy = cam.world_to_screen(fx.pos_x, fx.pos_y)
            if not (-24 <= sx <= self.width() + 24 and -24 <= sy <= self.height() + 24):
                continue
            telem = self.vm.telemetry.get(fx.id)
            if telem is not None and telem.active:
                halo_r = radius + 4.0 + 5.0 * telem.intensity
                col = QColor(*telem.rgb, int(70 + 140 * telem.intensity))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(col)
                painter.drawEllipse(QPointF(sx, sy), halo_r, halo_r)
            is_sel = fx.id in selected_set
            painter.setBrush(fill_sel if is_sel else fill_idle)
            painter.setPen(QPen(edge_sel if is_sel else edge_idle, 1.8 if is_sel else 1.2))
            painter.drawEllipse(QPointF(sx, sy), radius, radius)
        self._draw_order_badges(painter, radius)

    def _draw_telemetry_halos_and_badges(self, painter: QPainter) -> None:
        cam = self.vm.camera
        radius = max(4.5, min(14.0, 8.0 * (cam.scale / 0.25) ** 0.35))
        for fx in self.vm.fixtures():
            telem = self.vm.telemetry.get(fx.id)
            if telem is not None and telem.active:
                sx, sy = cam.world_to_screen(fx.pos_x, fx.pos_y)
                halo_r = radius + 4.0 + 5.0 * telem.intensity
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(*telem.rgb, int(70 + 130 * telem.intensity)))
                painter.drawEllipse(QPointF(sx, sy), halo_r, halo_r)
        self._draw_order_badges(painter, radius)

    def _draw_order_badges(self, painter: QPainter, radius: float) -> None:
        if not self.vm.show_order_badges or not self.vm.selected_ids:
            return
        cam = self.vm.camera
        fmap = self.vm.fixture_map()
        painter.setFont(mono_font(8, bold=True))
        painter.setPen(QColor(CANVAS_PAPER_TOKENS["ink"]))
        for idx, fid in enumerate(self.vm.selected_ids[:256], start=1):
            fx = fmap.get(fid)
            if fx is None:
                continue
            sx, sy = cam.world_to_screen(fx.pos_x, fx.pos_y)
            painter.drawText(QPointF(sx + radius + 3.0, sy - radius + 2.0), str(idx))

    def _draw_wing_bands(self, painter: QPainter) -> None:
        if not self.vm.wing_bands_visible or self.vm.wing_count <= 1:
            return
        cam = self.vm.camera
        fmap = self.vm.fixture_map()
        ids = self.vm.selected_ids or [fx.id for fx in self.vm.fixtures()]
        for idx, fid in enumerate(ids):
            fx = fmap.get(fid)
            if fx is None:
                continue
            _, hex_col = self.vm.wing_band_for_index(idx)
            sx, sy = cam.world_to_screen(fx.pos_x, fx.pos_y)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor(hex_col), 2.0))
            painter.drawEllipse(QPointF(sx, sy), 12.0, 12.0)

    def _draw_point_layout_preview(self, painter: QPainter) -> None:
        pts = self.vm.point_layout_preview
        if not pts:
            return
        cam = self.vm.camera
        teal = QColor(GLASS_TOKENS["rhine_teal"])
        fill = QColor(teal)
        fill.setAlpha(110)
        painter.setPen(QPen(teal, 1.5, Qt.PenStyle.DashLine))
        painter.setBrush(fill)
        prev_sp: QPointF | None = None
        for wx, wy in pts:
            sx, sy = cam.world_to_screen(wx, wy)
            sp = QPointF(sx, sy)
            if prev_sp is not None:
                painter.drawLine(prev_sp, sp)
            painter.drawEllipse(sp, 4.5, 4.5)
            prev_sp = sp

    def _draw_selection_overlay(self, painter: QPainter) -> None:
        if not self._drag_active:
            return
        cam = self.vm.camera
        s0 = cam.world_to_screen(*self._drag_origin_world)
        s1 = cam.world_to_screen(*self._drag_current_world)
        p0, p1 = QPointF(*s0), QPointF(*s1)
        tool = self.vm.tool
        sel_edge = QColor(CANVAS_PAPER_TOKENS["selection"])
        sel_fill = QColor(CANVAS_PAPER_TOKENS["selection_fill"])
        sel_fill.setAlpha(64)
        painter.setPen(QPen(sel_edge, 1.5, Qt.PenStyle.DashLine))
        painter.setBrush(sel_fill)
        if tool == "box":
            painter.drawRect(QRectF(p0, p1).normalized())
        elif tool == "lasso" and len(self._lasso_world) >= 2:
            path = QPainterPath()
            first = cam.world_to_screen(*self._lasso_world[0])
            path.moveTo(QPointF(*first))
            for pt in self._lasso_world[1:]:
                sp = cam.world_to_screen(*pt)
                path.lineTo(QPointF(*sp))
            painter.drawPath(path)
        elif tool in ("ring", "spiral"):
            r = math.hypot(p1.x() - p0.x(), p1.y() - p0.y())
            painter.drawEllipse(p0, r, r)
            if tool == "ring":
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(p0, r * 0.5, r * 0.5)
        elif tool == "line":
            painter.drawLine(p0, p1)

    def _draw_empty_state(self, painter: QPainter, rect: QRectF) -> None:
        painter.save()
        cx, cy = rect.center().x(), rect.center().y()
        title_rect = QRectF(cx - 140.0, cy - 18.0, 280.0, 22.0)
        sub_rect = QRectF(cx - 160.0, cy + 6.0, 320.0, 20.0)
        painter.setFont(ui_font(10.0, bold=True))
        painter.setPen(QColor(CANVAS_PAPER_TOKENS["ink"]))
        painter.drawText(title_rect, Qt.AlignmentFlag.AlignCenter, "画布为空")
        painter.setFont(ui_font(8.5))
        painter.setPen(QColor(CANVAS_PAPER_TOKENS["muted"]))
        painter.drawText(sub_rect, Qt.AlignmentFlag.AlignCenter, "拖入设备组，或绘制图形。")
        painter.restore()

    def _draw_rulers(self, painter: QPainter, rect: QRectF) -> None:
        if rect.width() < 120.0 or rect.height() < 100.0:
            return
        painter.save()
        strip_bg = QColor(EDITOR_IVORY["panel"])
        strip_bg.setAlpha(232)
        border_col = QColor(CANVAS_PAPER_TOKENS["border"])
        muted_col = QColor(CANVAS_PAPER_TOKENS["muted"])
        top_rect = QRectF(_RULER_LEFT_W, 0.0, rect.width() - _RULER_LEFT_W, _RULER_TOP_H)
        left_rect = QRectF(0.0, _RULER_TOP_H, _RULER_LEFT_W, rect.height() - _RULER_TOP_H)
        corner_rect = QRectF(0.0, 0.0, _RULER_LEFT_W, _RULER_TOP_H)

        painter.fillRect(top_rect, strip_bg)
        painter.fillRect(left_rect, strip_bg)
        painter.fillRect(corner_rect, strip_bg)
        painter.setPen(QPen(border_col, 1.0))
        painter.drawLine(QPointF(0.0, _RULER_TOP_H), QPointF(rect.right(), _RULER_TOP_H))
        painter.drawLine(QPointF(_RULER_LEFT_W, 0.0), QPointF(_RULER_LEFT_W, rect.bottom()))

        cam = self.vm.camera
        step_cm = max(50.0, self.effective_grid_step() * 2.0)
        wx0, wy0 = cam.screen_to_world(_RULER_LEFT_W, _RULER_TOP_H)
        wx1, wy1 = cam.screen_to_world(rect.right(), rect.bottom())
        painter.setFont(mono_font(7))

        x_val = math.floor(min(wx0, wx1) / step_cm) * step_cm
        while x_val <= max(wx0, wx1):
            sx, _ = cam.world_to_screen(x_val, 0.0)
            if sx >= _RULER_LEFT_W:
                painter.setPen(border_col)
                painter.drawLine(QPointF(sx, _RULER_TOP_H - 5.0), QPointF(sx, _RULER_TOP_H))
                painter.setPen(muted_col)
                painter.drawText(QPointF(sx + 3.0, _RULER_TOP_H - 7.0), f"{x_val / 100.0:.0f}m")
            x_val += step_cm

        y_val = math.floor(min(wy0, wy1) / step_cm) * step_cm
        while y_val <= max(wy0, wy1):
            _, sy = cam.world_to_screen(0.0, y_val)
            if sy >= _RULER_TOP_H + 10.0:
                painter.setPen(border_col)
                painter.drawLine(QPointF(_RULER_LEFT_W - 5.0, sy), QPointF(_RULER_LEFT_W, sy))
                painter.setPen(muted_col)
                painter.drawText(QPointF(3.0, sy - 2.0), f"{y_val / 100.0:.0f}m")
            y_val += step_cm
        painter.restore()

    def _draw_minimap(self, painter: QPainter, rect: QRectF) -> None:
        if rect.width() < 340.0 or rect.height() < 240.0:
            return
        mw, mh = 128.0, 82.0
        mm_rect = QRectF(rect.right() - mw - 12.0, rect.bottom() - mh - 12.0, mw, mh)
        painter.save()
        bg = QColor(GLASS_TOKENS["surface_elevated"])
        bg.setAlpha(242)
        painter.setPen(QPen(QColor(GLASS_TOKENS["glass_card_border"]), 1.0))
        painter.setBrush(bg)
        painter.drawRoundedRect(mm_rect, 6.0, 6.0)

        painter.setPen(QPen(QColor(GLASS_TOKENS["lane_grid"]), 1.0))
        painter.drawLine(
            QPointF(mm_rect.center().x(), mm_rect.top() + 4.0),
            QPointF(mm_rect.center().x(), mm_rect.bottom() - 4.0),
        )
        painter.drawLine(
            QPointF(mm_rect.left() + 4.0, mm_rect.center().y()),
            QPointF(mm_rect.right() - 4.0, mm_rect.center().y()),
        )

        fxs = self.vm.fixtures()
        if fxs:
            xs = [fx.pos_x for fx in fxs]
            ys = [fx.pos_y for fx in fxs]
            span = max(200.0, max(xs) - min(xs), max(ys) - min(ys))
            cx, cy = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys))
            sel = set(self.vm.selected_ids)
            for fx in fxs:
                nx = mm_rect.center().x() + ((fx.pos_x - cx) / span) * (mw - 20.0)
                ny = mm_rect.center().y() + ((fx.pos_y - cy) / span) * (mh - 16.0)
                dot_col = QColor(CANVAS_PAPER_TOKENS["selection"] if fx.id in sel else CANVAS_PAPER_TOKENS["muted"])
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(dot_col)
                painter.drawEllipse(QPointF(nx, ny), 2.2, 2.2)
        painter.restore()

    def _draw_hud_pill(self, painter: QPainter, rect: QRectF, *, wgpu_active: bool) -> None:
        pct = max(1, round((self.vm.camera.scale / 0.25) * 100.0))
        mode_tag = "WGPU" if wgpu_active else "2D"
        text = f"缩放 {pct}% ({mode_tag}) | 滚轮缩放 · 中键/Alt+左键平移 · F 适配 · 选中 {len(self.vm.selected_ids)}"
        painter.save()
        painter.setFont(ui_font(8.5))
        fm = painter.fontMetrics()
        w = min(rect.width() - 160.0, float(fm.horizontalAdvance(text)) + 24.0)
        if w >= 120.0:
            pill_rect = QRectF(_RULER_LEFT_W + 10.0, rect.bottom() - 36.0, w, 24.0)
            paint_floating_pill(painter, pill_rect, radius=10.0, fill_alpha=236)
            painter.setPen(QColor(CANVAS_PAPER_TOKENS["ink"]))
            painter.drawText(pill_rect.adjusted(10.0, 0.0, -10.0, 0.0), Qt.AlignmentFlag.AlignVCenter, text)
        painter.restore()

    # ── Mouse & Wheel Interactions ──────────────────────────────────────────

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._should_start_pan(event):
            super().mousePressEvent(event)
            return
        pos = event.position()
        self._cursor_screen_pos = pos
        if event.button() != Qt.MouseButton.LeftButton:
            return
        wx, wy = self.vm.camera.screen_to_world(pos.x(), pos.y())
        additive = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        toggle = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if self.vm.tool == "select":
            hit = self.vm.hit_test(wx, wy)
            if hit is not None:
                if hit not in self.vm.selected_ids or toggle:
                    self.vm.click_select(wx, wy, additive=additive, toggle=toggle)
                self._dragging_fixtures = True
                self._drag_last_world = (wx, wy)
            else:
                self._drag_active = True
                self._drag_origin_world = (wx, wy)
                self._drag_current_world = (wx, wy)
        else:
            self._drag_active = True
            self._drag_origin_world = (wx, wy)
            self._drag_current_world = (wx, wy)
            self._lasso_world = [(wx, wy)]
        self.update()

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.is_panning:
            super().mouseMoveEvent(event)
            return
        pos = event.position()
        self._cursor_screen_pos = pos
        wx, wy = self.vm.camera.screen_to_world(pos.x(), pos.y())
        if self._dragging_fixtures:
            dx = wx - self._drag_last_world[0]
            dy = wy - self._drag_last_world[1]
            self._drag_last_world = (wx, wy)
            self.vm.move_fixtures(dx, dy, snap=False)
            return
        if self._drag_active:
            self._drag_current_world = (wx, wy)
            if self.vm.tool == "lasso":
                self._lasso_world.append((wx, wy))
            elif self.vm.tool == "point_layout":
                dist = math.hypot(wx - self._drag_origin_world[0], wy - self._drag_origin_world[1])
                spec = PointLayoutSpec(
                    shape=self.vm.point_layout_spec.shape,
                    start=self._drag_origin_world,
                    end=(wx, wy),
                    count=self.vm.point_layout_spec.count,
                    rows=self.vm.point_layout_spec.rows,
                    radius=max(10.0, dist),
                )
                self.vm.update_point_layout_preview(spec)
            self.update()
            return
        self.cursor_moved.emit(wx, wy)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.is_panning:
            super().mouseReleaseEvent(event)
            return
        if self._dragging_fixtures:
            self._dragging_fixtures = False
            if self.vm.snap_enabled:
                self.vm.move_fixtures(0.0, 0.0, snap=True, label="Snap moved TopView fixtures")
            return
        if not self._drag_active:
            return
        self._drag_active = False
        additive = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        x0, y0 = self._drag_origin_world
        x1, y1 = self._drag_current_world
        tool = self.vm.tool
        if tool in ("select", "box"):
            if math.hypot(x1 - x0, y1 - y0) < 4.0:
                self.vm.click_select(x1, y1, additive=additive)
            else:
                self.vm.box_select(x0, y0, x1, y1, additive=additive)
        elif tool == "lasso":
            self.vm.lasso_select(self._lasso_world, additive=additive)
        elif tool == "ring":
            outer = max(10.0, math.hypot(x1 - x0, y1 - y0))
            self.vm.ring_select(x0, y0, outer * 0.5, outer, additive=additive)
        elif tool == "line":
            self.vm.line_select(x0, y0, x1, y1, additive=additive)
        elif tool == "spiral":
            max_r = max(10.0, math.hypot(x1 - x0, y1 - y0))
            self.vm.spiral_select(x0, y0, max_r, additive=additive)
        self.update()

    @override
    def wheelEvent(self, event: QWheelEvent) -> None:
        super().wheelEvent(event)

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_F:
            self.vm.fit_to_fixtures()
        elif event.key() == Qt.Key.Key_Escape:
            self.vm.clear_selection()
        else:
            super().keyPressEvent(event)


__all__ = ["TopViewPainterCanvas"]
