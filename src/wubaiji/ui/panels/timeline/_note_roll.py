"""Read-only note observations, aligned to the master timeline's logical viewport."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent, QPixmap, QWheelEvent
from PySide6.QtWidgets import QWidget

from wubaiji.application.music_guide import NoteIndex
from wubaiji.domain.transcription import TranscribedNote, pitch_name
from wubaiji.ui.theme.painting import mono_font, paint_canvas_bed
from wubaiji.ui.theme.tokens import RHINE_PALETTE as P

from .viewmodel import TimelineViewModel

_FAMILIES = (
    "钢琴",
    "音高打击",
    "风琴",
    "吉他",
    "贝斯",
    "弦乐",
    "合奏",
    "铜管",
    "簧管",
    "笛",
    "合成主音",
    "合成铺底",
    "合成效果",
    "民族乐器",
    "打击",
    "音效",
)


def _hint(note: TranscribedNote, offset: float) -> str:
    family = "未标注" if note.program < 0 else _FAMILIES[note.program // 8]
    if note.channel == 9:
        family = "打击"
    confidence = "未提供置信度" if note.confidence is None else f"置信度 {note.confidence:.0%}"
    return (
        f"{pitch_name(note.pitch)}    {note.start_s + offset:.3f} – {note.end_s + offset:.3f} 秒\n"
        f"参考音色 {family}    力度 {note.velocity or '未知'}    {confidence}"
    )


class NoteRoll(QWidget):
    selection_changed = Signal()

    def __init__(self, vm: TimelineViewModel, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("timelineNoteRoll")
        self.setFixedHeight(101)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self._vm = vm
        self._index: NoteIndex | None = None
        self._key: tuple[object, ...] = ()
        self._image = QPixmap()
        self._x = -1
        self._origin: float | None = None
        self._selection: tuple[float, float] | None = None
        self._notes: list[tuple[QRectF, TranscribedNote]] = []

    @property
    def offset(self) -> float:
        return self._vm.audio_start_s

    def interval(self) -> tuple[float, float]:
        a, b = self._selection or self._vm.viewport.visible_time_range()
        return a - self.offset, b - self.offset

    def sync(self, index: NoteIndex | None) -> None:
        view = self._vm.viewport
        key = (index, view.scroll_x_px, view.px_per_sec, self.offset, self.size(), self.devicePixelRatioF())
        if index is not self._index:
            self._origin = self._selection = None
            self._index = index
            self.setToolTip("")
        x = int(view.time_to_px(self._vm.playhead_s))
        if self._key != key:
            self._key = key
            self._image = QPixmap()
            self.update()
        elif self._x != x:
            self.update(self._x - 2, 0, 5, self.height())
            self.update(x - 2, 0, 5, self.height())
        self._x = x

    def _render(self, painter: QPainter) -> None:
        self._notes.clear()
        paint_canvas_bed(painter, QRectF(self.rect()))
        index = self._index
        if not index or not index.notes:
            painter.setPen(QColor(P["muted"]))
            text = "导入 MIDI 或转录音频 · 原音源保持不变" if not index else "没有识别到音符"
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, text)
            return
        low, high = index.low - 2, index.high + 2
        if high - low < 12:
            high = low + 12
        step = self.height() / (high - low + 1)
        view = self._vm.viewport
        painter.setFont(mono_font(7))
        painter.setPen(QColor(P["muted"]))
        shade = QColor(P["border"])
        shade.setAlpha(46)
        for pitch in range(low, high + 1):
            y = (high - pitch) * step
            if pitch % 12 in (1, 3, 6, 8, 10):
                painter.fillRect(QRectF(0, y, self.width(), step), shade)
            elif pitch % 12 == 0:
                painter.fillRect(QRectF(0, y + step, self.width(), 1), QColor(P["hairline"]))
                if step >= 1.4 and 0 <= pitch <= 127:
                    painter.drawText(QPointF(3, max(10, y + step - 1)), pitch_name(pitch))
        for x in self._vm.visible_grid().bars:
            painter.fillRect(QRectF(x, 0, 1, self.height()), QColor(P["hairline"]))
        start, end = view.visible_time_range()
        offset = self.offset
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        for note in index.between(start - offset, end - offset):
            a = max(-2.0, view.time_to_px(note.start_s + offset))
            b = min(self.width() + 2.0, view.time_to_px(note.end_s + offset))
            rect = QRectF(a, (high - note.pitch) * step, max(3.0, b - a - 1), max(3.25, step - 0.6))
            color = QColor(P["rhine_amber" if note.channel == 9 else "rhine_code" if note.pitch < 60 else "rhine_teal"])
            color.setAlpha(224 if note.confidence is None else round(90 + 165 * note.confidence))
            painter.setBrush(color)
            painter.drawRoundedRect(rect, 1.5, 1.5)
            self._notes.append((rect, note))

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        if self._image.isNull() or self._image.size() != self.size() * self.devicePixelRatioF():
            self._image = QPixmap(self.size() * self.devicePixelRatioF())
            self._image.setDevicePixelRatio(self.devicePixelRatioF())
            with QPainter(self._image) as cache:
                self._render(cache)
        with QPainter(self) as painter:
            painter.drawPixmap(0, 0, self._image)
            if self._selection:
                x, y = map(self._vm.time_to_px, self._selection)
                color = QColor(P["rhine_amber"])
                color.setAlpha(48)
                painter.fillRect(QRectF(x, 0, y - x, self.height()), color)
                for edge in (x, y):
                    painter.fillRect(QRectF(edge, 0, 1, self.height()), QColor(P["accent"]))
            painter.fillRect(QRectF(self._x, 0, 1.5, self.height()), QColor(P["rhine_amber"]))

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = self._vm.px_to_time(event.position().x())

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._origin is not None:
            self._select(event.position().x())
            return
        for rect, note in reversed(self._notes):
            if rect.contains(event.position()):
                self.setToolTip(_hint(note, self.offset))
                return
        self.setToolTip("拖选音符时间范围 · 单击恢复可见范围 · 滚轮缩放")

    def _select(self, x: float) -> None:
        if self._origin is None:
            return
        end = self._vm.px_to_time(min(float(self.width()), max(0.0, x)))
        a, b = sorted((self._origin, end))
        self._selection = (a, b) if (b - a) * self._vm.viewport.px_per_sec > 3.0 else None
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if self._origin is not None and event.button() == Qt.MouseButton.LeftButton:
            self._select(event.position().x())
            self._origin = None
            self.selection_changed.emit()

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802
        self._vm.zoom_at(1.2 ** (event.angleDelta().y() / 120), anchor_x_px=event.position().x())
        self.selection_changed.emit()
        event.accept()
