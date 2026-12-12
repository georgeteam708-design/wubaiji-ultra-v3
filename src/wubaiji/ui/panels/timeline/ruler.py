"""HiDPI QPainter Warm-Ivory timeline ruler with loop handles, beat/section ticks, markers & scrub head.

Pure PySide6 + QPainter (zero PyQt6, zero QGraphicsView, zero hardcoded colors).
"""

from __future__ import annotations

import math
from html import escape
from typing import Final, override

from PySide6.QtCore import QEvent, QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QHideEvent,
    QKeyEvent,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QWidget

from wubaiji.domain.timeline import TimelineMarker
from wubaiji.ui.theme.painting import qcolor

from .viewmodel import TimelineViewModel, format_mmss_ff, format_ruler_tick, pick_ruler_interval

RULER_HEIGHT_PX: Final[int] = 40
MARKER_STRIP_H: Final[int] = 16
MARKER_MAX_WIDTH: Final[float] = 128.0
SUB_TICKS: Final[int] = 4
LOOP_HANDLE_HIT_PX: Final[float] = 7.0
MARKER_HIT_PX: Final[float] = 8.0


class TimelineRulerWidget(QWidget):
    """HiDPI QPainter timecode/beats ruler with interactive loop brace, markers & scrub head."""

    def __init__(self, vm: TimelineViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._hover_x: float | None = None
        self._drag_mode: str = ""
        self._drag_marker_index: int = -1
        self._drag_marker_orig: TimelineMarker | None = None
        self._preview_marker_t: float | None = None
        self._drag_loop_orig: tuple[float, float, bool] | None = None
        self._preview_loop: tuple[float, float, bool] | None = None
        self.setObjectName("timelineRuler")
        self.setFixedHeight(RULER_HEIGHT_PX)
        self.setMouseTracking(True)
        self._unsub = vm.subscribe(self.update)

    @property
    def preview_marker_time(self) -> float | None:
        return self._preview_marker_t

    @property
    def preview_loop_region(self) -> tuple[float, float, bool] | None:
        return self._preview_loop

    def cancel_drag(self) -> None:
        """Discard any in-flight ruler marker/loop preview cleanly without committing Undo."""
        if self._drag_mode:
            self._drag_mode = ""
            self._drag_marker_index = -1
            self._drag_marker_orig = None
            self._preview_marker_t = None
            self._drag_loop_orig = None
            self._preview_loop = None
            self.update()

    @override
    def hideEvent(self, event: QHideEvent) -> None:
        self._hover_x = None
        self.cancel_drag()
        super().hideEvent(event)

    @override
    def leaveEvent(self, event: QEvent) -> None:
        self._set_hover(None)
        super().leaveEvent(event)

    def _set_hover(self, x: float | None) -> None:
        if self._hover_x == x:
            return
        for position in (self._hover_x, x):
            if position is not None:
                self.update(int(position) - 120, 0, 241, self.height())
        self._hover_x = x

    @override
    def closeEvent(self, event: object) -> None:
        self.cancel_drag()
        self._unsub()
        super().closeEvent(event)  # type: ignore[arg-type]

    @override
    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape and self._drag_mode:
            self.cancel_drag()
            event.accept()
            return
        super().keyPressEvent(event)

    # ── Mouse Interactions ───────────────────────────────────────────────────

    def _resolve_drag_marker_index(
        self,
        orig_idx: int,
        orig_marker: TimelineMarker | None,
    ) -> int:
        markers = self._vm.markers
        if orig_marker is not None:
            if 0 <= orig_idx < len(markers) and markers[orig_idx] == orig_marker:
                return orig_idx
            for idx, item in enumerate(markers):
                if item == orig_marker:
                    return idx
        return -1

    @override
    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position()
        x, y = pos.x(), pos.y()
        self._set_hover(None)

        if y <= MARKER_STRIP_H + 2:
            idx = self._vm.marker_at(x, MARKER_HIT_PX)
            if idx is not None:
                marker = self._vm.markers[idx]
                self._drag_mode = "marker"
                self._drag_marker_index = idx
                self._drag_marker_orig = marker
                self._preview_marker_t = marker.t
                self._vm.scrub_to(marker.t)
                self.update()
                event.accept()
                return

        loop = self._vm.loop_region
        if loop is not None:
            lx0 = self._vm.time_to_px(loop.start)
            lx1 = self._vm.time_to_px(loop.end)
            if abs(x - lx0) <= LOOP_HANDLE_HIT_PX:
                self._drag_mode = "loop_in"
                self._drag_loop_orig = (loop.start, loop.end, loop.enabled)
                self._preview_loop = (loop.start, loop.end, loop.enabled)
                self.update()
                event.accept()
                return
            if abs(x - lx1) <= LOOP_HANDLE_HIT_PX:
                self._drag_mode = "loop_out"
                self._drag_loop_orig = (loop.start, loop.end, loop.enabled)
                self._preview_loop = (loop.start, loop.end, loop.enabled)
                self.update()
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
            self._preview_marker_t = max(0.0, t)
            self.update()
        elif self._drag_mode == "loop_in" and self._preview_loop is not None:
            _cur_start, end, enabled = self._preview_loop
            if t < end - 0.05:
                self._preview_loop = (max(0.0, t), end, enabled)
                self.update()
        elif self._drag_mode == "loop_out" and self._preview_loop is not None:
            start, _cur_end, enabled = self._preview_loop
            if t > start + 0.05:
                self._preview_loop = (start, t, enabled)
                self.update()
        event.accept()

    @override
    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._drag_mode:
            mode = self._drag_mode
            orig_idx = self._drag_marker_index
            orig_marker = self._drag_marker_orig
            preview_t = self._preview_marker_t
            orig_loop = self._drag_loop_orig
            preview_loop = self._preview_loop

            self._drag_mode = ""
            self._drag_marker_index = -1
            self._drag_marker_orig = None
            self._preview_marker_t = None
            self._drag_loop_orig = None
            self._preview_loop = None

            if mode == "marker" and preview_t is not None:
                resolved = self._resolve_drag_marker_index(orig_idx, orig_marker)
                if resolved >= 0 and (orig_marker is None or abs(preview_t - orig_marker.t) > 1e-6):
                    self._vm.move_marker(resolved, preview_t)
            elif mode in ("loop_in", "loop_out") and preview_loop is not None and orig_loop is not None:
                start_s, end_s, enabled = preview_loop
                if abs(start_s - orig_loop[0]) > 1e-6 or abs(end_s - orig_loop[1]) > 1e-6:
                    self._vm.set_loop_region(start_s, end_s, enabled=enabled)
            self.update()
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
        self._set_hover(x if y > MARKER_STRIP_H + 2 else None)
        marker_idx = self._vm.marker_at(x, MARKER_HIT_PX) if y <= MARKER_STRIP_H + 2 else None
        if marker_idx is not None:
            marker = self._vm.markers[marker_idx]
            self.setToolTip(f"<b>{marker.t:.2f} s</b> · {escape(marker.text or 'Cue')}")
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            return
        if self.toolTip():
            self.setToolTip("")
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

        self._paint_beat_and_section_ticks(painter)
        self._paint_loop_region(painter, w, h)
        self._paint_second_ticks(painter, w, h)
        self._paint_markers(painter, w)
        if self._hover_x is not None:
            self._paint_hover(painter, w, h, self._hover_x)
        self._paint_playhead(painter, w, h)

        painter.setPen(QPen(qcolor("border"), 1.0))
        painter.drawLine(QPointF(0.0, h - 0.5), QPointF(w, h - 0.5))
        painter.end()

    def _paint_hover(self, painter: QPainter, w: float, h: float, x: float) -> None:
        label = format_mmss_ff(self._vm.px_to_time(x), self._vm.timecode_fps)
        font = QFont(self.font())
        font.setPixelSize(10)
        painter.setFont(font)
        width = painter.fontMetrics().horizontalAdvance(label) + 14.0
        left = max(0.0, min(w - width, x - width * 0.5))
        painter.setPen(QPen(qcolor("rhine_code"), 1.0, Qt.PenStyle.DotLine))
        painter.drawLine(QPointF(x, MARKER_STRIP_H), QPointF(x, h))
        badge = QRectF(left, 0.0, width, float(MARKER_STRIP_H))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(qcolor("rhine_code"))
        painter.drawRoundedRect(badge, 3.0, 3.0)
        painter.setPen(qcolor("glass_top"))
        painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)

    def _paint_loop_region(self, painter: QPainter, w: float, h: float) -> None:
        if self._drag_mode in ("loop_in", "loop_out") and self._preview_loop is not None:
            loop_start, loop_end, loop_enabled = self._preview_loop
        else:
            loop = self._vm.loop_region
            if loop is None:
                return
            loop_start, loop_end, loop_enabled = loop.start, loop.end, loop.enabled
        x0 = self._vm.time_to_px(loop_start)
        x1 = self._vm.time_to_px(loop_end)
        if x1 < 0.0 or x0 > w:
            return
        cx0 = max(0.0, x0)
        cx1 = min(w, x1)
        base = qcolor("SELECT_BLUE" if loop_enabled else "muted")
        fill = QColor(base)
        fill.setAlpha(26 if loop_enabled else 16)
        painter.fillRect(QRectF(cx0, float(MARKER_STRIP_H), max(1.0, cx1 - cx0), h - MARKER_STRIP_H), fill)
        painter.setPen(QPen(base, 2.0))
        painter.drawLine(QPointF(cx0, float(MARKER_STRIP_H) + 1.0), QPointF(cx1, float(MARKER_STRIP_H) + 1.0))
        painter.setBrush(base)
        painter.setPen(Qt.PenStyle.NoPen)
        for hx in (x0, x1):
            if -6.0 <= hx <= w + 6.0:
                painter.drawRoundedRect(QRectF(hx - 3.0, float(MARKER_STRIP_H), 6.0, 7.0), 2.0, 2.0)

    def _paint_beat_and_section_ticks(self, painter: QPainter) -> None:
        lines = self._vm.visible_grid()
        top = float(MARKER_STRIP_H)
        for positions, token, length, width in (
            (lines.beats, "border", 3.0, 1.0),
            (lines.bars, "SELECT_BLUE", 6.0, 1.4),
            (lines.sections, "rhine_amber", 7.0, 2.5),
        ):
            if positions:
                painter.setPen(QPen(qcolor(token), width))
                painter.drawLines([QLineF(x, top, x, top + length) for x in positions])

    def _paint_second_ticks(self, painter: QPainter, w: float, h: float) -> None:
        view = self._vm.viewport
        interval = pick_ruler_interval(view.px_per_sec)
        t0, t1 = view.visible_time_range()
        font = QFont(self.font())
        font.setPixelSize(11)
        painter.setFont(font)
        painter.setPen(qcolor("muted_selected"))
        majors: list[QLineF] = []
        minors: list[QLineF] = []
        step_px = interval * view.px_per_sec / SUB_TICKS
        for i in range(math.floor(t0 / interval), math.floor(t1 / interval) + 1):
            t = i * interval
            x = view.time_to_px(t)
            majors.append(QLineF(x, h - 11.0, x, h))
            painter.drawText(QPointF(x + 4.0, h - 6.0), format_ruler_tick(t, interval))
            for k in range(1, SUB_TICKS):
                sx = x + k * step_px
                if 0.0 <= sx <= w:
                    minors.append(QLineF(sx, h - 4.0, sx, h))
        painter.setPen(QPen(qcolor("lane_major"), 1.0))
        painter.drawLines(majors)
        if minors:
            painter.setPen(QPen(qcolor("lane_grid"), 1.0))
            painter.drawLines(minors)

    def _paint_markers(self, painter: QPainter, w: float) -> None:
        markers = self._vm.markers
        if not markers:
            return
        visible = self._vm.visible_marker_indices(MARKER_MAX_WIDTH)
        cues = [(self._vm.time_to_px(markers[i].t), i) for i in visible]
        if self._preview_marker_t is not None:
            idx = self._resolve_drag_marker_index(self._drag_marker_index, self._drag_marker_orig)
            if idx >= 0:
                cues = [cue for cue in cues if cue[1] != idx]
                cues.append((self._vm.time_to_px(self._preview_marker_t), idx))
                cues.sort()
        font = QFont(self.font())
        font.setPixelSize(10)
        painter.setFont(font)
        painter.setPen(qcolor("ink"))
        metrics = painter.fontMetrics()
        for n, (x, idx) in enumerate(cues):
            right = cues[n + 1][0] if n + 1 < len(cues) else w
            space = min(MARKER_MAX_WIDTH, right - x - 3.0)
            marker = markers[idx]
            color = QColor(marker.color)
            if not color.isValid():
                color = qcolor("rhine_amber")
            painter.fillRect(QRectF(x, 2.0, 3.0, MARKER_STRIP_H - 4.0), color)
            if space < 26.0:
                continue
            text = metrics.elidedText(marker.text or "Cue", Qt.TextElideMode.ElideRight, int(space - 11.0))
            if not text.strip("… "):
                continue
            width = min(space, metrics.horizontalAdvance(text) + 11.0)
            color.setAlpha(34)
            painter.fillRect(QRectF(x + 3.0, 2.0, width - 3.0, MARKER_STRIP_H - 4.0), color)
            painter.drawText(QPointF(x + 6.0, MARKER_STRIP_H - 4.0), text)

    def _paint_playhead(self, painter: QPainter, w: float, h: float) -> None:
        x = self._vm.time_to_px(self._vm.playhead_s)
        if x < -10.0 or x > w + 10.0:
            return
        color = qcolor("warm_amber")
        halo = qcolor("fl_playhead")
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
