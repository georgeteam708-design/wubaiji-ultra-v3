"""Time proportions of the selected clip's fade envelope, with no playback or device I/O."""

from __future__ import annotations

from typing import override

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QLinearGradient, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import QWidget

from wubaiji.application.playback_service import compress_wing_spans
from wubaiji.domain.timeline import Clip
from wubaiji.ui.theme.motion import animate_float
from wubaiji.ui.theme.painting import paint_canvas_bed, paint_grid_lines, qcolor


class FadeEnvelope(QWidget):
    """Show the playback evaluator's effective in/out spans, including overlap compression."""

    def __init__(self, parent: QWidget, *, compact: bool = False) -> None:
        super().__init__(parent)
        self.setAccessibleName("淡入与淡出时长占比")
        self.setFixedHeight(66 if compact else 120)
        self._spans = (0.0, 0.0, 0.0)
        self._compressed = False
        self._emphasis = 0.0

    def set_clip(self, clip: Clip) -> None:
        _, fade_in, _, fade_out = compress_wing_spans(
            clip.duration,
            clip.sequential.seq_delay_in,
            clip.fade.fade_in,
            clip.sequential.seq_delay_out,
            clip.fade.fade_out,
        )
        spans = (clip.duration, fade_in, fade_out)
        compressed = fade_in < clip.fade.fade_in or fade_out < clip.fade.fade_out
        if spans == self._spans and compressed == self._compressed:
            return
        newly_compressed = compressed and not self._compressed
        self._spans = spans
        self._compressed = compressed
        text = f"淡入 {fade_in:.3f} s，淡出 {fade_out:.3f} s，片段时长 {clip.duration:.3f} s"
        if compressed:
            text += "。过渡超出片段时长，播放时按比例压缩。"
        self.setToolTip(text)
        self.setAccessibleDescription(text)
        if newly_compressed and self.isVisible():
            # Signal the transition without interpolating effective playback values.
            animate_float(self, "compression", (1.0, 0.0), self._set_emphasis)
        self.update()

    def _set_emphasis(self, value: float) -> None:
        self._emphasis = value
        self.update()

    @override
    def paintEvent(self, event: QPaintEvent) -> None:
        duration, fade_in, fade_out = self._spans
        with QPainter(self) as painter:
            bounds = QRectF(self.rect())
            paint_canvas_bed(painter, bounds, style="cream", top_rim=False)
            if duration <= 0 or self.width() < 40:
                return
            caption = self.fontMetrics().height() + 4
            plot = bounds.adjusted(7, 8, -7, -caption - 5)
            paint_grid_lines(painter, plot, subdivisions=4)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            rise = QPointF(plot.left() + plot.width() * fade_in / duration, plot.top())
            fall = QPointF(plot.right() - plot.width() * fade_out / duration, plot.top())
            profile = QPainterPath(plot.bottomLeft() if fade_in else plot.topLeft())
            profile.lineTo(rise)
            profile.lineTo(fall)
            if fade_out:
                profile.lineTo(plot.bottomRight())
            fill = QPainterPath(profile)
            fill.lineTo(plot.bottomRight())
            fill.lineTo(plot.bottomLeft())
            tint = QLinearGradient(plot.topLeft(), plot.bottomLeft())
            tint.setColorAt(0, qcolor("brand_orange", 90))
            tint.setColorAt(1, qcolor("brand_orange", 12))
            painter.fillPath(fill, tint)
            painter.setPen(QPen(qcolor("brand_orange"), 2))
            painter.drawPath(profile)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(qcolor("accent"))
            radius = 3.0 + 2.0 * self._emphasis if self._compressed else 3.0
            for point in (rise, fall):
                painter.drawEllipse(point, radius, radius)
            labels = bounds.adjusted(5, self.height() - caption, -5, 0)
            self._draw_caption(painter, labels)

    def _draw_caption(self, painter: QPainter, labels: QRectF) -> None:
        _, fade_in, fade_out = self._spans
        left, right = f"淡入 {fade_in:.2f} s", f"淡出 {fade_out:.2f} s"
        status = "已压缩" if self._compressed else ""
        advance = self.fontMetrics().horizontalAdvance
        available = (labels.width() - advance(status)) / 2 - 4
        if max(advance(left), advance(right)) > available:
            left, right = f"{fade_in:.2f} s", f"{fade_out:.2f} s"
        if max(advance(left), advance(right)) <= available:
            painter.setPen(qcolor("muted"))
            painter.drawText(labels, Qt.AlignmentFlag.AlignLeft, left)
            painter.drawText(labels, Qt.AlignmentFlag.AlignRight, right)
        if status:
            painter.setPen(qcolor("accent"))
            painter.drawText(labels, Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop, status)
