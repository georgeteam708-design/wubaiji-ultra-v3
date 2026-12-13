"""Warm-Ivory interactive ruler and polymorphic track header widgets for MinimalTimeline."""

from __future__ import annotations

import math
from typing import Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QLinearGradient,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPaintEvent,
    QPen,
    QResizeEvent,
    QWheelEvent,
)
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from wubaiji.domain.timeline import Track
from wubaiji.ui.theme.painting import mono_font, qcolor, ui_font
from wubaiji.ui.theme.stylesheet import set_widget_semantic_props

from .viewmodel import MinimalTimelineViewModel

ROW_HEIGHT_PX: Final[int] = 56
HEADER_WIDTH_PX: Final[int] = 176
RULER_HEIGHT_PX: Final[int] = 28


def visible_rows(vm: MinimalTimelineViewModel, height: int) -> range:
    top = vm.scroll_y_px
    return range(top // ROW_HEIGHT_PX, min(len(vm.tracks), (top + height + ROW_HEIGHT_PX - 1) // ROW_HEIGHT_PX))


class TimelineStatus(QLabel):
    """Keep transient edit feedback inside the free span of the transport row."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self._message = ""
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        set_widget_semantic_props(self, role="muted", repolish=False)

    def sync(self, message: str) -> None:
        if self._message != message:
            self._message = message
            self.setToolTip(message)
            self._fit()

    def _fit(self) -> None:
        self.setText(
            self.fontMetrics().elidedText(self._message, Qt.TextElideMode.ElideRight, max(0, self.width() - 4))
        )

    def resizeEvent(self, event: QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit()


def ruler_step_s(px_per_sec: float) -> float:
    """Return a clean human-readable major ruler tick interval in seconds."""
    for step in (0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0, 30.0, 60.0):
        if step * px_per_sec >= 56.0:
            return step
    return 60.0


class MinimalRulerWidget(QWidget):
    """Warm-Ivory interactive time ruler with playhead scrub for Minimal Timeline."""

    def __init__(self, vm: MinimalTimelineViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self._scrubbing = False
        self.setFixedHeight(RULER_HEIGHT_PX)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._unsub = vm.subscribe(self.update)
        self.destroyed.connect(self._unsub)

    def closeEvent(self, event: object) -> None:  # noqa: N802
        self._unsub()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _px_to_time(self, x_px: float) -> float:
        return max(0.0, (x_px + self._vm.scroll_x_px) / max(4.0, self._vm.px_per_sec))

    def _time_to_px(self, time_s: float) -> float:
        return time_s * self._vm.px_per_sec - self._vm.scroll_x_px

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._scrubbing = True
            self._vm.scrub_to(self._px_to_time(event.position().x()))
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._scrubbing:
            self._vm.scrub_to(self._px_to_time(event.position().x()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._scrubbing and event.button() == Qt.MouseButton.LeftButton:
            self._scrubbing = False
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())

        grad = QLinearGradient(0.0, 0.0, 0.0, h)
        grad.setColorAt(0.0, qcolor("surface_elevated"))
        grad.setColorAt(1.0, qcolor("panel"))
        p.fillRect(QRectF(0.0, 0.0, w, h), grad)

        p.setPen(QPen(qcolor("border"), 1.0))
        p.drawLine(QPointF(0.0, h - 0.5), QPointF(w, h - 0.5))

        step = ruler_step_s(self._vm.px_per_sec)
        t_start = max(0.0, self._px_to_time(0.0))
        t_end = self._px_to_time(w) + step
        tick_t = math.floor(t_start / step) * step

        p.setFont(mono_font(9))
        while tick_t <= t_end:
            tx = self._time_to_px(tick_t)
            if -40.0 <= tx <= w + 40.0:
                p.setPen(QPen(qcolor("lane_major"), 1.0))
                p.drawLine(QPointF(tx, h - 10.0), QPointF(tx, h))
                p.setPen(qcolor("muted"))
                label = f"{tick_t:g}s"
                advance = p.fontMetrics().horizontalAdvance(label)
                left = tx + 8.0
                playhead = self._time_to_px(self._vm.playhead_s)
                if left + advance < w and not left - 6.0 < playhead < left + advance + 6.0:
                    p.drawText(QRectF(left, 1.0, advance + 2.0, 17.0), Qt.AlignmentFlag.AlignVCenter, label)
            mid_x = self._time_to_px(tick_t + step * 0.5)
            if 0.0 <= mid_x <= w:
                p.setPen(QPen(qcolor("lane_grid"), 1.0))
                p.drawLine(QPointF(mid_x, h - 5.0), QPointF(mid_x, h))
            tick_t += step

        px = self._time_to_px(self._vm.playhead_s)
        if -10.0 <= px <= w + 10.0:
            cap = QPainterPath()
            cap.moveTo(px - 6.0, 2.0)
            cap.lineTo(px + 6.0, 2.0)
            cap.lineTo(px + 6.0, 10.0)
            cap.lineTo(px, 17.0)
            cap.lineTo(px - 6.0, 10.0)
            cap.closeSubpath()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qcolor("fl_playhead"))
            p.drawPath(cap)
            p.setPen(QPen(qcolor("fl_playhead"), 1.4))
            p.drawLine(QPointF(px, 16.0), QPointF(px, h))
        p.end()


class MinimalTrackHeaderWidget(QWidget):
    """Warm-Ivory polymorphic track headers with color stripe and FL M/S/R LEDs."""

    def __init__(self, vm: MinimalTimelineViewModel, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._vm = vm
        self.setFixedWidth(HEADER_WIDTH_PX)
        self.setMouseTracking(True)
        self._unsub = vm.subscribe(self.update)
        self.destroyed.connect(self._unsub)

    def closeEvent(self, event: object) -> None:  # noqa: N802
        self._unsub()
        super().closeEvent(event)  # type: ignore[arg-type]

    def _led_rects(self, y0: float) -> tuple[tuple[str, QRectF], ...]:
        w = float(self.width())
        btn_y = y0 + 29.0
        return (
            ("muted", QRectF(w - 66.0, btn_y, 18.0, 18.0)),
            ("solo", QRectF(w - 44.0, btn_y, 18.0, 18.0)),
            ("arm", QRectF(w - 22.0, btn_y, 18.0, 18.0)),
        )

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return
        pos = event.position()
        idx = int((pos.y() + self._vm.scroll_y_px) // ROW_HEIGHT_PX)
        tracks = self._vm.tracks
        if 0 <= idx < len(tracks):
            track = tracks[idx]
            for flag, rect in self._led_rects(float(idx * ROW_HEIGHT_PX - self._vm.scroll_y_px)):
                if rect.contains(pos):
                    self._vm.toggle_track_flag(track.id, flag)
                    event.accept()
                    return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        pos = event.position()
        idx = int((pos.y() + self._vm.scroll_y_px) // ROW_HEIGHT_PX)
        tracks = self._vm.tracks
        hint = ""
        flag = ""
        if 0 <= idx < len(tracks):
            rects = self._led_rects(float(idx * ROW_HEIGHT_PX - self._vm.scroll_y_px))
            flag = next((name for name, rect in rects if rect.contains(pos)), "")
            track = tracks[idx]
            hint = {"muted": "静音", "solo": "独奏", "arm": "准备录制"}.get(
                flag, f"{track.name} · {track.kind.value.upper()} · {len(track.clips)} 片段"
            )
        self.setCursor(Qt.CursorShape.PointingHandCursor if flag else Qt.CursorShape.ArrowCursor)
        self.setToolTip(hint)
        super().mouseMoveEvent(event)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        delta = event.pixelDelta().y() or round(event.angleDelta().y() * ROW_HEIGHT_PX / 120)
        if delta and len(self._vm.tracks) * ROW_HEIGHT_PX > self.height():
            self._vm.scroll_to(self._vm.scroll_x_px, self._vm.scroll_y_px - delta)
            event.accept()
            return
        super().wheelEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = float(self.width())
        h = float(self.height())
        p.fillRect(QRectF(0.0, 0.0, w, h), qcolor("panel"))

        tracks = self._vm.tracks
        for idx in visible_rows(self._vm, self.height()):
            track = tracks[idx]
            y0 = float(idx * ROW_HEIGHT_PX - self._vm.scroll_y_px)
            row_rect = QRectF(0.0, y0, w, float(ROW_HEIGHT_PX))
            p.fillRect(row_rect, qcolor("surface" if idx % 2 == 0 else "panel"))
            p.fillRect(QRectF(0.0, y0 + 2.0, 4.0, float(ROW_HEIGHT_PX - 4)), QColor(track.color))

            p.setFont(ui_font(9.0, bold=True))
            p.setPen(qcolor("ink"))
            name = p.fontMetrics().elidedText(track.name, Qt.TextElideMode.ElideRight, int(w - 22))
            p.drawText(QRectF(10.0, y0 + 5.0, w - 16.0, 20.0), Qt.AlignmentFlag.AlignVCenter, name)

            p.setFont(ui_font(8.5))
            p.setPen(qcolor("muted"))
            sub = f"{track.kind.value.upper()} · {len(track.clips)} 片段"
            sub = p.fontMetrics().elidedText(sub, Qt.TextElideMode.ElideRight, int(w - 80))
            p.drawText(QRectF(10.0, y0 + 29.0, w - 78.0, 18.0), Qt.AlignmentFlag.AlignVCenter, sub)

            self._paint_led_strip(p, track, y0)

            p.setPen(QPen(qcolor("hairline"), 1.0))
            p.drawLine(QPointF(0.0, y0 + ROW_HEIGHT_PX - 0.5), QPointF(w, y0 + ROW_HEIGHT_PX - 0.5))

        p.setPen(QPen(qcolor("border"), 1.0))
        p.drawLine(QPointF(w - 0.5, 0.0), QPointF(w - 0.5, h))
        p.end()

    def _paint_led_strip(self, p: QPainter, track: Track, y0: float) -> None:
        states = {
            "muted": (track.muted, "M", "danger"),
            "solo": (track.solo, "S", "fl_led_solo"),
            "arm": (self._vm.is_track_armed(track.id), "R", "record_red"),
        }
        p.setFont(mono_font(8, bold=True))
        for flag, rect in self._led_rects(y0):
            active, tag, active_tok = states[flag]
            p.setBrush(qcolor(active_tok) if active else qcolor("input"))
            p.setPen(QPen(qcolor(active_tok if active else "border"), 1.0))
            p.drawRoundedRect(rect, 4.0, 4.0)
            p.setPen(qcolor("glass_top" if active else "muted"))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, tag)


__all__ = [
    "HEADER_WIDTH_PX",
    "ROW_HEIGHT_PX",
    "RULER_HEIGHT_PX",
    "MinimalRulerWidget",
    "MinimalTrackHeaderWidget",
    "TimelineStatus",
    "ruler_step_s",
    "visible_rows",
]
