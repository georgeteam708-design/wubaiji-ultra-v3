"""Interactive BezierCurveEditorWidget previewing and editing `CurveMapping`."""

from __future__ import annotations

import math
from typing import override

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
)
from PySide6.QtWidgets import QWidget

from wubaiji.domain.effects import CurveMapping, CurvePoint
from wubaiji.ui.theme.painting import mono_font, paint_grid_lines, qcolor
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props


class BezierCurveEditorWidget(QWidget):
    """HiDPI QPainter curve editor backed by immutable `wubaiji.domain.effects.CurveMapping`.

    Supports:
    - Exact `CurveMapping.evaluate(x)` curve preview (including monotonic cubic Bezier handles).
    - Dragging control points and Bezier handles (`c1`/`c2`).
    - Double-click on empty plot to insert a point; right-click on an interior point to delete it.
    - Fine `Shift+drag` (0.15x precision) and optional playhead vertical cursor.
    """

    curve_changed = Signal(object)  # CurveMapping

    _PAD = 14.0
    _HIT_RADIUS_PX = 9.0

    def __init__(
        self,
        curve: CurveMapping | None = None,
        *,
        x_max: float = 255.0,
        y_max: float = 255.0,
        compact_lane_mode: bool = False,
        alternate_bg: bool = False,
        show_axes: bool = True,
        show_footer: bool | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._x_max = max(1e-3, float(x_max))
        self._y_max = max(1e-3, float(y_max))
        self._compact_lane_mode = bool(compact_lane_mode)
        self._alternate_bg = bool(alternate_bg)
        self._show_axes = bool(show_axes)
        self._show_footer = (not self._compact_lane_mode) if show_footer is None else bool(show_footer)
        self._curve = curve or CurveMapping(points=(CurvePoint(0.0, 0.0), CurvePoint(self._x_max, self._y_max)))
        self._selected_idx: int | None = None
        self._drag_target: tuple[str, int] | None = None  # ("pt"|"c1"|"c2", idx)
        self._press_pos = QPointF(0.0, 0.0)
        self._press_curve: CurveMapping | None = None
        self._playhead_x: float | None = None

        if self._compact_lane_mode:
            self.setMinimumSize(120, 48)
        else:
            self.setMinimumSize(180, 140)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        set_widget_semantic_props(
            self,
            role="curve-editor",
            variant="lane" if self._compact_lane_mode else "bezier",
            active=False,
            repolish=False,
        )

    # ── Public API ───────────────────────────────────────────────────────────

    def curve(self) -> CurveMapping:
        return self._curve

    def set_curve(self, curve: CurveMapping, *, emit_signal: bool = False) -> None:
        pts = tuple(sorted(curve.points, key=lambda p: p.x))
        self._curve = CurveMapping(
            points=pts or (CurvePoint(0.0, 0.0), CurvePoint(self._x_max, self._y_max)),
            source=curve.source,
            expression=curve.expression,
            expression_parameters=dict(curve.expression_parameters),
        )
        if self._selected_idx is not None and self._selected_idx >= len(self._curve.points):
            self._selected_idx = None
        self.update()
        if emit_signal:
            self.curve_changed.emit(self._curve)

    def set_domain(self, x_max: float, y_max: float) -> None:
        self._x_max = max(1e-3, float(x_max))
        self._y_max = max(1e-3, float(y_max))
        self.update()

    def set_playhead_x(self, x: float | None) -> None:
        self._playhead_x = float(x) if x is not None else None
        self.update()

    def reset_linear(self) -> None:
        self.set_curve(
            CurveMapping(points=(CurvePoint(0.0, 0.0), CurvePoint(self._x_max, self._y_max))),
            emit_signal=True,
        )

    # ── Geometry mapping ─────────────────────────────────────────────────────

    def _plot_rect(self) -> QRectF:
        pad = 6.0 if self._compact_lane_mode else self._PAD
        footer_h = 14.0 if self._show_footer else 0.0
        return QRectF(
            pad,
            pad,
            max(20.0, self.width() - 2.0 * pad),
            max(20.0, self.height() - 2.0 * pad - footer_h),
        )

    def _to_screen(self, x: float, y: float) -> QPointF:
        r = self._plot_rect()
        nx = max(0.0, min(1.0, float(x) / self._x_max))
        ny = max(0.0, min(1.0, float(y) / self._y_max))
        return QPointF(r.left() + nx * r.width(), r.bottom() - ny * r.height())

    def _to_domain(self, pos: QPointF) -> tuple[float, float]:
        r = self._plot_rect()
        nx = max(0.0, min(1.0, (pos.x() - r.left()) / max(1.0, r.width())))
        ny = max(0.0, min(1.0, (r.bottom() - pos.y()) / max(1.0, r.height())))
        return nx * self._x_max, ny * self._y_max

    def _hit_test(self, pos: QPointF) -> tuple[str, int] | None:
        pts = self._curve.points
        for idx, pt in enumerate(pts):
            if pt.c1x is not None and pt.c1y is not None:
                c1s = self._to_screen(pt.c1x, pt.c1y)
                if math.hypot(pos.x() - c1s.x(), pos.y() - c1s.y()) <= self._HIT_RADIUS_PX:
                    return ("c1", idx)
            if pt.c2x is not None and pt.c2y is not None:
                c2s = self._to_screen(pt.c2x, pt.c2y)
                if math.hypot(pos.x() - c2s.x(), pos.y() - c2s.y()) <= self._HIT_RADIUS_PX:
                    return ("c2", idx)
        for idx, pt in enumerate(pts):
            ps = self._to_screen(pt.x, pt.y)
            if math.hypot(pos.x() - ps.x(), pos.y() - ps.y()) <= self._HIT_RADIUS_PX:
                return ("pt", idx)
        return None

    # ── Mouse events ─────────────────────────────────────────────────────────

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        pos = event.position()
        hit = self._hit_test(pos)
        if event.button() == Qt.MouseButton.RightButton:
            if hit is not None and hit[0] == "pt" and 0 < hit[1] < len(self._curve.points) - 1:
                pts = list(self._curve.points)
                pts.pop(hit[1])
                self._selected_idx = None
                self.set_curve(
                    CurveMapping(points=tuple(pts), source="manual"),
                    emit_signal=True,
                )
            event.accept()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        if hit is not None:
            self._drag_target = hit
            self._selected_idx = hit[1]
            self._press_pos = pos
            self._press_curve = self._curve
            set_widget_semantic_props(self, active=True)
            self.update()
        event.accept()

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_target is None or self._press_curve is None:
            super().mouseMoveEvent(event)
            return
        kind, idx = self._drag_target
        pts = list(self._press_curve.points)
        if not (0 <= idx < len(pts)):
            return
        pt = pts[idx]
        fine = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        if fine:
            r = self._plot_rect()
            dx = ((event.position().x() - self._press_pos.x()) / max(1.0, r.width())) * self._x_max * 0.15
            dy = ((self._press_pos.y() - event.position().y()) / max(1.0, r.height())) * self._y_max * 0.15
            base_x = pt.x if kind == "pt" else (pt.c1x if kind == "c1" and pt.c1x is not None else (pt.c2x or pt.x))
            base_y = pt.y if kind == "pt" else (pt.c1y if kind == "c1" and pt.c1y is not None else (pt.c2y or pt.y))
            nx = max(0.0, min(self._x_max, base_x + dx))
            ny = max(0.0, min(self._y_max, base_y + dy))
        else:
            nx, ny = self._to_domain(event.position())

        if kind == "pt":
            # Keep endpoints pinned in X and interior points strictly ordered between neighbors
            if idx == 0:
                nx = 0.0
            elif idx == len(pts) - 1:
                nx = self._x_max
            else:
                lo_x = pts[idx - 1].x + 1e-4
                hi_x = pts[idx + 1].x - 1e-4
                nx = max(lo_x, min(hi_x, nx))
            pts[idx] = CurvePoint(x=nx, y=ny, c1x=pt.c1x, c1y=pt.c1y, c2x=pt.c2x, c2y=pt.c2y)
        elif kind == "c1":
            pts[idx] = CurvePoint(x=pt.x, y=pt.y, c1x=nx, c1y=ny, c2x=pt.c2x, c2y=pt.c2y)
        else:
            pts[idx] = CurvePoint(x=pt.x, y=pt.y, c1x=pt.c1x, c1y=pt.c1y, c2x=nx, c2y=ny)

        self._curve = CurveMapping(points=tuple(pts), source="manual")
        self.update()
        self.curve_changed.emit(self._curve)
        event.accept()

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._drag_target is not None and event.button() == Qt.MouseButton.LeftButton:
            self._drag_target = None
            self._press_curve = None
            set_widget_semantic_props(self, active=False)
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    @override
    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mouseDoubleClickEvent(event)
            return
        hit = self._hit_test(event.position())
        if hit is not None:
            # Double-clicking a point toggles Bezier handles for that point
            kind, idx = hit
            if kind == "pt":
                pts = list(self._curve.points)
                pt = pts[idx]
                if pt.c1x is None and pt.c2x is None:
                    span = self._x_max * 0.12
                    c1x = max(0.0, pt.x - span) if idx > 0 else None
                    c2x = min(self._x_max, pt.x + span) if idx < len(pts) - 1 else None
                    pts[idx] = CurvePoint(
                        x=pt.x,
                        y=pt.y,
                        c1x=c1x,
                        c1y=pt.y if c1x is not None else None,
                        c2x=c2x,
                        c2y=pt.y if c2x is not None else None,
                    )
                else:
                    pts[idx] = CurvePoint(x=pt.x, y=pt.y)
                self.set_curve(CurveMapping(points=tuple(pts), source="manual"), emit_signal=True)
            event.accept()
            return

        nx, ny = self._to_domain(event.position())
        pts = list(self._curve.points)
        pts.append(CurvePoint(x=nx, y=ny))
        pts.sort(key=lambda p: p.x)
        self._selected_idx = next((i for i, p in enumerate(pts) if abs(p.x - nx) < 1e-6), None)
        self.set_curve(CurveMapping(points=tuple(pts), source="manual"), emit_signal=True)
        event.accept()

    # ── QPainter Rendering ───────────────────────────────────────────────────

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        _ = event
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        r = self._plot_rect()
        bg_token = "lane_odd" if self._alternate_bg else ("lane_even" if self._compact_lane_mode else "surface")
        p.setPen(QPen(qcolor("border"), 1.0))
        p.setBrush(qcolor(bg_token))
        p.drawRoundedRect(r, 4.0 if self._compact_lane_mode else 6.0, 4.0 if self._compact_lane_mode else 6.0)
        if self._show_axes:
            paint_grid_lines(p, r, subdivisions=4, center_cross=not self._compact_lane_mode)

        # Sample exact CurveMapping.evaluate across horizontal pixels
        samples = max(48, int(r.width() // 2))
        path = QPainterPath()
        for idx in range(samples + 1):
            frac = idx / samples
            x_val = frac * self._x_max
            y_val = self._curve.evaluate(x_val)
            pt_screen = self._to_screen(x_val, y_val)
            if idx == 0:
                path.moveTo(pt_screen)
            else:
                path.lineTo(pt_screen)

        # Soft fill under curve
        fill_path = QPainterPath(path)
        fill_path.lineTo(QPointF(r.right(), r.bottom()))
        fill_path.lineTo(QPointF(r.left(), r.bottom()))
        fill_path.closeSubpath()
        p.fillPath(fill_path, qcolor("accent_bright", 38))

        p.setPen(QPen(qcolor("accent_bright"), 2.0))
        p.drawPath(path)

        # Optional live playhead cursor
        if self._playhead_x is not None:
            px = self._to_screen(self._playhead_x, 0.0).x()
            p.setPen(QPen(qcolor("rhine_teal"), 1.5, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(px, r.top()), QPointF(px, r.bottom()))

        # Control points & Bezier handles
        for idx, pt in enumerate(self._curve.points):
            ps = self._to_screen(pt.x, pt.y)
            for cx, cy in ((pt.c1x, pt.c1y), (pt.c2x, pt.c2y)):
                if cx is not None and cy is not None:
                    hs = self._to_screen(cx, cy)
                    p.setPen(QPen(qcolor("rhine_teal", 180), 1.0, Qt.PenStyle.DashLine))
                    p.drawLine(ps, hs)
                    p.setPen(QPen(qcolor("rhine_teal"), 1.3))
                    p.setBrush(qcolor("surface"))
                    p.drawEllipse(hs, 3.8, 3.8)

            selected = idx == self._selected_idx
            p.setPen(QPen(qcolor("accent" if selected else "ink"), 1.5))
            p.setBrush(qcolor("selected_strong" if selected else "surface"))
            p.drawEllipse(ps, 5.2 if selected else 4.2, 5.2 if selected else 4.2)

        # Footer info
        if self._show_footer:
            footer = QRectF(r.left(), r.bottom() + 2.0, r.width(), 14.0)
            p.setFont(mono_font(8))
            p.setPen(QPen(qcolor("muted")))
            if self._selected_idx is not None and 0 <= self._selected_idx < len(self._curve.points):
                sp = self._curve.points[self._selected_idx]
                info = f"PT {self._selected_idx + 1}/{len(self._curve.points)}  X={sp.x:.2f}  Y={sp.y:.2f}"
            else:
                info = f"{len(self._curve.points)} pts · 双击增点/切手柄 · 右键删点"
            p.drawText(footer, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, info)
        p.end()
