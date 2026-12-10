"""HiDPI QPainter interactive Warm-Ivory Fountain Route Graph, Train Chase & Coverage canvas."""

from __future__ import annotations

import math
from typing import Any, override

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPen, QWheelEvent
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.painting import ui_font
from wubaiji.ui.theme.tokens import CANVAS_PAPER_TOKENS, GLASS_TOKENS
from wubaiji.ui.widgets.canvas_base import PanZoomCanvasWidget

from .viewmodel import RouteAnimatorViewModel


class RouteGraphCanvas(PanZoomCanvasWidget):
    """Interactive Warm-Ivory route graph canvas with node/edge/switch editing, trains & coverage halos."""

    def __init__(self, vm: RouteAnimatorViewModel, parent: QWidget | None = None) -> None:
        super().__init__(
            bed_style="route",
            grid_mode="dots",
            grid_step_world=50.0,
            major_every=4,
            initial_zoom=0.35,
            min_zoom=0.04,
            max_zoom=4.0,
            y_up=False,
            show_grid=True,
            show_axes=False,
            parent=parent,
        )
        self.vm = vm
        self.setObjectName("routeGraphCanvas")
        self.setMinimumSize(260, 220)
        self._dragging_node = False
        self._connect_from_id: str = ""
        self._unsub = vm.add_listener(self.update)

    @override
    def closeEvent(self, event: Any) -> None:
        self._unsub()
        super().closeEvent(event)

    def _hit_node(self, pos: QPointF) -> str | None:
        for nid, node in self.vm.nodes.items():
            sp = self.world_to_screen(node.x, node.y)
            if math.hypot(pos.x() - sp.x(), pos.y() - sp.y()) <= 12.0:
                return nid
        return None

    @override
    def paint_content(self, painter: QPainter, rect: QRectF) -> None:
        _ = rect
        self._draw_coverage_halos(painter)
        self._draw_edges(painter)
        self._draw_nodes(painter)
        self._draw_trains(painter)

    @override
    def paint_overlay(self, painter: QPainter, rect: QRectF) -> None:
        if not self.vm.nodes:
            self._draw_empty_target(painter, rect)

    def _draw_empty_target(self, painter: QPainter, rect: QRectF) -> None:
        painter.save()
        cx, cy = rect.center().x(), rect.center().y() - 18.0
        ring_col = QColor(CANVAS_PAPER_TOKENS["selection_fill"])
        core_col = QColor(CANVAS_PAPER_TOKENS["selection"])
        for rad, alpha in ((34.0, 55), (22.0, 95), (12.0, 150)):
            c = QColor(ring_col)
            c.setAlpha(alpha)
            painter.setPen(QPen(c, 1.3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(QPointF(cx, cy), rad, rad)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(core_col)
        painter.drawEllipse(QPointF(cx, cy), 4.5, 4.5)

        painter.setFont(ui_font(10.0, bold=True))
        painter.setPen(QColor(CANVAS_PAPER_TOKENS["ink"]))
        painter.drawText(
            QRectF(cx - 140.0, cy + 44.0, 280.0, 20.0),
            Qt.AlignmentFlag.AlignCenter,
            "从 TopView 选择设备",
        )
        painter.setFont(ui_font(8.5))
        painter.setPen(QColor(CANVAS_PAPER_TOKENS["muted"]))
        painter.drawText(
            QRectF(cx - 170.0, cy + 66.0, 340.0, 20.0),
            Qt.AlignmentFlag.AlignCenter,
            "左键点击画布创建路径节点 · 滚轮缩放 · 中键/Alt+左键平移",
        )
        painter.restore()

    def _draw_coverage_halos(self, painter: QPainter) -> None:
        doc = self.vm.document()
        halo_base = QColor(GLASS_TOKENS["score_route_accent"])
        for fx in doc.fixtures:
            cov = self.vm.coverage_by_fixture.get(fx.id, 0.0)
            if cov <= 0.02:
                continue
            sp = self.world_to_screen(fx.pos_x, fx.pos_y)
            r = 8.0 + 16.0 * cov
            col = QColor(halo_base)
            col.setAlpha(int(45 + 140 * cov))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(col)
            painter.drawEllipse(sp, r, r)

    def _draw_edges(self, painter: QPainter) -> None:
        active_edges: set[str] = set()
        for nid, node in self.vm.nodes.items():
            if node.is_switch:
                out = self.vm.outgoing_edges(nid)
                if out:
                    active_edges.add(out[node.active_branch % len(out)].edge_id)
        idle_col = QColor(CANVAS_PAPER_TOKENS["border"])
        active_col = QColor(CANVAS_PAPER_TOKENS["selection"])
        for eid, edge in self.vm.edges.items():
            a = self.vm.nodes.get(edge.src_id)
            b = self.vm.nodes.get(edge.dst_id)
            if a is None or b is None:
                continue
            pa, pb = self.world_to_screen(a.x, a.y), self.world_to_screen(b.x, b.y)
            is_active = eid in active_edges
            painter.setPen(QPen(active_col if is_active else idle_col, 2.4 if is_active else 1.6))
            painter.drawLine(pa, pb)
            mid = QPointF(pa.x() + (pb.x() - pa.x()) * 0.7, pa.y() + (pb.y() - pa.y()) * 0.7)
            ang = math.atan2(pb.y() - pa.y(), pb.x() - pa.x())
            for side in (-2.5, 2.5):
                tip = QPointF(
                    mid.x() - 7.0 * math.cos(ang + side * 0.3),
                    mid.y() - 7.0 * math.sin(ang + side * 0.3),
                )
                painter.drawLine(mid, tip)

    def _draw_nodes(self, painter: QPainter) -> None:
        painter.setFont(ui_font(8.0))
        node_fill = QColor(CANVAS_PAPER_TOKENS["card"])
        switch_fill = QColor(CANVAS_PAPER_TOKENS["selection_fill"])
        border_idle = QColor(CANVAS_PAPER_TOKENS["border"])
        border_sel = QColor(CANVAS_PAPER_TOKENS["selection"])
        text_ink = QColor(CANVAS_PAPER_TOKENS["ink"])
        for nid, node in self.vm.nodes.items():
            sp = self.world_to_screen(node.x, node.y)
            is_sel = nid == self.vm.selected_node_id
            painter.setBrush(switch_fill if node.is_switch else node_fill)
            painter.setPen(QPen(border_sel if (is_sel or node.is_switch) else border_idle, 2.0 if is_sel else 1.3))
            painter.drawEllipse(sp, 7.0, 7.0)
            painter.setPen(text_ink)
            painter.drawText(QPointF(sp.x() + 9.0, sp.y() + 4.0), node.name)

    def _draw_trains(self, painter: QPainter) -> None:
        head_col = QColor(CANVAS_PAPER_TOKENS["train_red"])
        car_col = QColor(GLASS_TOKENS["caustic_rose"])
        rim_col = QColor(CANVAS_PAPER_TOKENS["crosshair_halo"])
        for _tid, cars in self.vm.car_positions.items():
            for idx, (cx, cy) in enumerate(cars):
                sp = self.world_to_screen(cx, cy)
                r = 6.5 if idx == 0 else 4.8
                painter.setBrush(head_col if idx == 0 else car_col)
                painter.setPen(QPen(rim_col, 1.4))
                painter.drawEllipse(sp, r, r)

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._should_start_pan(event):
            super().mousePressEvent(event)
            return
        pos = event.position()
        if event.button() != Qt.MouseButton.LeftButton:
            return
        hit = self._hit_node(pos)
        if hit is not None:
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier and self._connect_from_id:
                self.vm.add_edge(self._connect_from_id, hit)
                self._connect_from_id = hit
            else:
                self.vm.selected_node_id = hit
                self._connect_from_id = hit
                self._dragging_node = True
        else:
            wx, wy = self.screen_to_world(pos.x(), pos.y())
            node = self.vm.add_node(wx, wy)
            if self._connect_from_id:
                self.vm.add_edge(self._connect_from_id, node.node_id)
            self._connect_from_id = node.node_id
        self.update()

    @override
    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        hit = self._hit_node(event.position())
        if hit is not None:
            self.vm.toggle_switch(hit)

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self.is_panning:
            super().mouseMoveEvent(event)
            return
        pos = event.position()
        if self._dragging_node and self.vm.selected_node_id:
            wx, wy = self.screen_to_world(pos.x(), pos.y())
            self.vm.move_node(self.vm.selected_node_id, wx, wy)
            return
        super().mouseMoveEvent(event)

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self.is_panning:
            super().mouseReleaseEvent(event)
            return
        self._dragging_node = False
        super().mouseReleaseEvent(event)

    @override
    def wheelEvent(self, event: QWheelEvent) -> None:
        super().wheelEvent(event)


__all__ = ["RouteGraphCanvas"]
