"""HiDPI QPainter Warm-Ivory timeline ruler with loop handles, beat/section ticks, markers & scrub head.

Pure PySide6 + QPainter (zero PyQt6, zero QGraphicsView, zero hardcoded colors).
"""

from __future__ import annotations

from typing import Final, override

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QMouseEvent, QPainter, QPaintEvent, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from wubaiji.ui.theme.painting import qcolor

from .viewmodel import TimelineViewModel, format_ruler_tick, pick_ruler_interval

RULER_HEIGHT_PX: Final[int] = 36
MARKER_STRIP_H: Final[int] = 12
SUB_TICKS: Final[int] = 4
LOOP_HANDLE_HIT_PX: Final[float] = 7.0
MARKER_HIT_PX: Final[float] = 8.0


class TimelineRulerWidget(QWidget):
    """HiDPI QPainter timecode/beats ruler with interactive loop brace, markers & scrub head."""

    def __init__(self, vm: TimelineViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._drag_mode: str = ""
        self._drag_marker_index: int = -1
        self.setObjectName("timelineRuler")
        self.setFixedHeight(RULER_HEIGHT_PX)
        self.setMouseTracking(True)
        self._unsub = vm.subscribe(self.update)

    @override
    def closeEvent(self, event: object) -> None:
        self._unsub()
        super().closeEvent(event)  # type: ignore[arg-type]

    # ── Mouse Interactions ───────────────────────────────────────────────────

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position()
        x, y = pos.x(), pos.y()

        if y <= MARKER_STRIP_H + 2:
            for idx, marker in enumerate(self._vm.markers):
                mx = self._vm.time_to_px(marker.t)
                if abs(x - mx) <= MARKER_HIT_PX:
                    self._drag_mode = "marker"
                    self._drag_marker_index = idx
                    self._vm.scrub_to(marker.t)
                    event.accept()
                    return

        loop = self._vm.loop_region
        if loop is not None:
            lx0 = self._vm.time_to_px(loop.start)
            lx1 = self._vm.time_to_px(loop.end)
            if abs(x - lx0) <= LOOP_HANDLE_HIT_PX:
                self._drag_mode = "loop_in"
                event.accept()
                return
            if abs(x - lx1) <= LOOP_HANDLE_HIT_PX:
                self._drag_mode = "loop_out"
                event.accept()
                return

        self._drag_mode = "scrub"
        t = self._vm.px_to_time(x)
        snapped = self._vm.snap_time(t, bypass=bool(event.modifiers() & Qt.KeyboardModifier.AltModifier))
        self._vm.scrub_to(snapped.snapped_s)
        event.accept()

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not self._drag_mode:
            self._update_hover_cursor(event.position().x(), event.position().y())
            super().mouseMoveEvent(event)
            return
        bypass = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        raw_t = self._vm.px_to_time(event.position().x())
        t = self._vm.snap_time(raw_t, bypass=bypass).snapped_s

        if self._drag_mode == "scrub":
            self._vm.scrub_to(t)
        elif self._drag_mode == "marker" and self._drag_marker_index >= 0:
            self._vm.move_marker(self._drag_marker_index, t)
        elif self._drag_mode == "loop_in" and self._vm.loop_region is not None:
            end = self._vm.loop_region.end
            if t < end - 0.05:
                self._vm.set_loop_region(t, end, enabled=self._vm.loop_region.enabled)
        elif self._drag_mode == "loop_out" and self._vm.loop_region is not None:
            start = self._vm.loop_region.start
            if t > start + 0.05:
                self._vm.set_loop_region(start, t, enabled=self._vm.loop_region.enabled)
        event.accept()

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_mode:
            self._drag_mode = ""
            self._drag_marker_index = -1
            event.accept()
            return
        super().mouseReleaseEvent(event)

    @override
    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= MARKER_STRIP_H + 2:
            t = self._vm.px_to_time(event.position().x())
            self._vm.add_marker(t, f"Cue {len(self._vm.markers) + 1}")
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def _update_hover_cursor(self, x: float, y: float) -> None:
        loop = self._vm.loop_region
        if loop is not None and (
            abs(x - self._vm.time_to_px(loop.start)) <= LOOP_HANDLE_HIT_PX
            or abs(x - self._vm.time_to_px(loop.end)) <= LOOP_HANDLE_HIT_PX
        ):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
            return
        if y <= MARKER_STRIP_H + 2:
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            return
        self.setCursor(Qt.CursorShape.ArrowCursor)

    # ── HiDPI Warm-Ivory QPainter Rendering ──────────────────────────────────

    @override
    def paintEvent(self, _event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())

        grad = QLinearGradient(0.0, 0.0, 0.0, h)
        grad.setColorAt(0.0, qcolor("surface"))
        grad.setColorAt(1.0, qcolor("panel"))
        painter.fillRect(QRectF(0.0, 0.0, w, h), grad)
        painter.fillRect(QRectF(0.0, 0.0, w, float(MARKER_STRIP_H)), qcolor("surface_elevated"))

        self._paint_loop_region(painter, w, h)
        self._paint_beat_and_section_ticks(painter, w)
        self._paint_second_ticks(painter, w, h)
        self._paint_markers(painter, w)
        self._paint_playhead(painter, w, h)

        painter.setPen(QPen(qcolor("border"), 1.0))
        painter.drawLine(QPointF(0.0, h - 0.5), QPointF(w, h - 0.5))
        painter.end()

    def _paint_loop_region(self, painter: QPainter, w: float, h: float) -> None:
        loop = self._vm.loop_region
        if loop is None:
            return
        x0 = self._vm.time_to_px(loop.start)
        x1 = self._vm.time_to_px(loop.end)
        if x1 < 0.0 or x0 > w:
            return
        cx0 = max(0.0, x0)
        cx1 = min(w, x1)
        base = qcolor("SELECT_BLUE" if loop.enabled else "muted")
        fill = QColor(base)
        fill.setAlpha(46 if loop.enabled else 24)
        painter.fillRect(QRectF(cx0, float(MARKER_STRIP_H), max(1.0, cx1 - cx0), h - MARKER_STRIP_H), fill)
        painter.setPen(QPen(base, 2.0))
        painter.drawLine(QPointF(cx0, float(MARKER_STRIP_H) + 1.0), QPointF(cx1, float(MARKER_STRIP_H) + 1.0))
        painter.setBrush(base)
        painter.setPen(Qt.PenStyle.NoPen)
        for hx in (x0, x1):
            if -6.0 <= hx <= w + 6.0:
                painter.drawRoundedRect(QRectF(hx - 3.0, float(MARKER_STRIP_H), 6.0, 10.0), 2.0, 2.0)

    def _paint_beat_and_section_ticks(self, painter: QPainter, w: float) -> None:
        grid = self._vm.beat_grid
        t0, t1 = self._vm.viewport.visible_time_range()
        beat_pen = QPen(qcolor("border"), 1.0)
        bar_pen = QPen(qcolor("SELECT_BLUE"), 1.2)
        if grid is not None and grid.beat_times:
            downbeats = set(grid.downbeat_times)
            for bt in grid.beat_times:
                if bt < t0 - 1.0 or bt > t1 + 1.0:
                    continue
                x = self._vm.time_to_px(bt)
                if 0.0 <= x <= w:
                    is_bar = bt in downbeats
                    painter.setPen(bar_pen if is_bar else beat_pen)
                    painter.drawLine(
                        QPointF(x, float(MARKER_STRIP_H)),
                        QPointF(x, float(MARKER_STRIP_H) + (7.0 if is_bar else 4.0)),
                    )
        else:
            beat_step = 60.0 / self._vm.bpm
            if beat_step * self._vm.viewport.px_per_sec >= 8.0:
                start_k = max(0, int(t0 / beat_step))
                end_k = int(t1 / beat_step) + 1
                for k in range(start_k, min(end_k + 1, start_k + 400)):
                    x = self._vm.time_to_px(k * beat_step)
                    if 0.0 <= x <= w:
                        is_bar = k % 4 == 0
                        painter.setPen(bar_pen if is_bar else beat_pen)
                        painter.drawLine(
                            QPointF(x, float(MARKER_STRIP_H)),
                            QPointF(x, float(MARKER_STRIP_H) + (6.0 if is_bar else 3.0)),
                        )

        sec_pen = QPen(qcolor("rhine_amber"), 1.5)
        for evt in self._vm.structure_events:
            if evt.t < t0 - 1.0 or evt.t > t1 + 1.0:
                continue
            if evt.event_type in ("section", "section_change", "boundary") or evt.prev_section:
                x = self._vm.time_to_px(evt.t)
                if 0.0 <= x <= w:
                    painter.setPen(sec_pen)
                    painter.drawLine(QPointF(x, float(MARKER_STRIP_H)), QPointF(x, float(RULER_HEIGHT_PX)))

    def _paint_second_ticks(self, painter: QPainter, w: float, h: float) -> None:
        scale = self._vm.viewport.px_per_sec
        interval = pick_ruler_interval(scale)
        t0, t1 = self._vm.viewport.visible_time_range()
        first = int(t0 / interval) * interval
        major_pen = QPen(qcolor("lane_major"), 1.0)
        sub_pen = QPen(qcolor("lane_grid"), 1.0)
        ink = qcolor("muted")
        font = QFont(self.font())
        font.setPixelSize(10)
        painter.setFont(font)

        t = first
        steps = 0
        while t <= t1 + interval and steps < 500:
            x = self._vm.time_to_px(t)
            if -80.0 <= x <= w + 80.0:
                painter.setPen(major_pen)
                painter.drawLine(QPointF(x, h - 11.0), QPointF(x, h))
                painter.setPen(ink)
                painter.drawText(
                    QRectF(x + 3.0, float(MARKER_STRIP_H), 74.0, h - MARKER_STRIP_H - 4.0),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    format_ruler_tick(t, interval),
                )
                sub = interval / float(SUB_TICKS)
                for k in range(1, SUB_TICKS):
                    sx = self._vm.time_to_px(t + k * sub)
                    if 0.0 <= sx <= w:
                        painter.setPen(sub_pen)
                        painter.drawLine(QPointF(sx, h - 5.0), QPointF(sx, h))
            t = round(t + interval, 9)
            steps += 1

    def _paint_markers(self, painter: QPainter, w: float) -> None:
        font = QFont(self.font())
        font.setPixelSize(9)
        painter.setFont(font)
        for marker in self._vm.markers:
            x = self._vm.time_to_px(marker.t)
            if x < -100.0 or x > w + 20.0:
                continue
            color = QColor(marker.color) if marker.color else qcolor("rhine_amber")
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            flag = QRectF(x, 1.0, min(92.0, max(24.0, len(marker.text) * 7.0 + 10.0)), float(MARKER_STRIP_H) - 2.0)
            painter.drawRoundedRect(flag, 3.0, 3.0)
            painter.setPen(qcolor("glass_top"))
            painter.drawText(
                flag.adjusted(3.0, 0.0, -2.0, 0.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                marker.text or "Cue",
            )

    def _paint_playhead(self, painter: QPainter, w: float, h: float) -> None:
        x = self._vm.time_to_px(self._vm.playhead_s)
        if x < -10.0 or x > w + 10.0:
            return
        color = qcolor("warm_amber")
        halo = qcolor("brand_orange")
        painter.setPen(QPen(halo, 1.0))
        painter.setBrush(color)
        tri = QPolygonF(
            [
                QPointF(x - 6.0, float(MARKER_STRIP_H)),
                QPointF(x + 6.0, float(MARKER_STRIP_H)),
                QPointF(x, float(MARKER_STRIP_H) + 8.0),
            ]
        )
        painter.drawPolygon(tri)
        painter.setPen(QPen(halo, 1.5))
        painter.drawLine(QPointF(x, float(MARKER_STRIP_H) + 7.0), QPointF(x, h))


__all__ = ["MARKER_STRIP_H", "RULER_HEIGHT_PX", "TimelineRulerWidget"]
