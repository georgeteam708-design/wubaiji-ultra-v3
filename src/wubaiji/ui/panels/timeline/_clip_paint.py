"""Compact clip drawing. Keep normalized geometry independent of the view and playback."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Sequence

from PySide6.QtCore import QLineF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QTransform

from wubaiji.domain.enums import ClipRunMode, TrackKind
from wubaiji.domain.timeline import Clip
from wubaiji.ui.theme.painting import qcolor

from ._clip_preview import ClipPreview, ClipPreviewCache, macro_line
from ._vm_types import DragSession, TrackLaneRow

type _Paths = tuple[QPainterPath, ...]
_CENTRE = Qt.AlignmentFlag.AlignCenter
_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter


def _alpha(colour: QColor, alpha: int) -> QColor:
    result = QColor(colour)
    result.setAlpha(alpha)
    return result


def _ink(colour: QColor) -> QColor:
    """Even very light user track colours need a legible contour on the paper."""
    if colour.lightness() > 212:
        return qcolor("muted")
    return colour.darker(145) if colour.lightness() > 95 else colour


def _label(clip: Clip, row: TrackLaneRow) -> str:
    program = clip.effect.effect_program_v3
    return (
        clip.metadata.label
        or clip.effect.preset_name
        or (program.name if program else "")
        or (clip.id if row.kind == TrackKind.DMX else row.display_name)
    )


def _properties(clip: Clip, preview: ClipPreview | None) -> list[str]:
    labels = []
    if clip.light_tracking.enabled:
        labels.append("跟灯")
    if clip.post.post_process_programs:
        labels.append(f"后处理 {len(clip.post.post_process_programs)}")
    if clip.fade.fade_out > 0:
        labels.append(f"出 {clip.fade.fade_out:g}s")
    if clip.fade.fade_in > 0:
        labels.append(f"入 {clip.fade.fade_in:g}s")
    if clip.visual_media and clip.visual_media.water_reflection_enabled:
        labels.append("水幕反射")
    if clip.timing.run_mode != ClipRunMode.NORMAL:
        names = {
            ClipRunMode.LOOP: "循环",
            ClipRunMode.REVERSE: "反向",
            ClipRunMode.PINGPONG: "往返",
            ClipRunMode.ONCE: "单次",
        }
        labels.append(names.get(clip.timing.run_mode, str(clip.timing.run_mode)))
    if preview is not None and preview.label:
        name = f"{preview.label} / {preview.secondary}" if preview.secondary else preview.label
        labels.append(f"源帧 {name}" if preview.kind == "frames" else name)
    return labels


def clip_tooltip(clip: Clip, row: TrackLaneRow, preview: ClipPreview | None) -> str:
    """Keep hidden details accessible even when the clip is too small to show a title."""
    timing = f"{clip.start_time:.3f} – {clip.end_time:.3f} 秒"
    tags = " · ".join(reversed(_properties(clip, preview)))
    params = " · ".join(f"{name} {value:.0%}" for name, value in preview.parameters) if preview else ""
    return "\n".join(filter(None, (_label(clip, row), timing, tags, params)))


def _legend(p: QPainter, box: QRectF, right: float, preview: ClipPreview, ink: QColor) -> float:
    """Match each label to its plotted line even on a monochrome display."""
    entries = ((preview.secondary, qcolor("accent"), Qt.PenStyle.DashLine), (preview.label, ink, Qt.PenStyle.SolidLine))
    widths = [p.fontMetrics().horizontalAdvance(name) + 23 for name, _, _ in entries]
    if right - sum(widths) < box.left() + 74:
        return right
    for (name, color, style), width in zip(entries, widths, strict=True):
        right -= width
        p.setPen(QPen(color, 1.3, style))
        p.drawLine(QPointF(right, box.center().y()), QPointF(right + 13, box.center().y()))
        p.drawText(QRectF(right + 16, box.top(), width - 15, box.height()), _LEFT, name)
    return right


def _header(
    p: QPainter, box: QRectF, clip: Clip, row: TrackLaneRow, preview: ClipPreview | None, duration: float, ink: QColor
) -> None:
    """Fit right-hand details first while reserving space for at least a short title."""
    f = QFont(p.font())
    f.setPixelSize(10)
    p.setFont(f)
    fm = p.fontMetrics()
    right = box.right()
    if box.width() >= 103:
        timing = f"{duration:.2f}s"
        width = fm.horizontalAdvance(timing)
        if width < box.width() - 48:
            p.setPen(qcolor("muted"))
            p.drawText(QRectF(right - width, box.top(), width + 1, box.height()), _CENTRE, timing)
            right -= width + 6
    if box.width() >= 135:
        tags = _properties(clip, preview)
        if preview and preview.secondary:
            edge = _legend(p, box, right, preview, ink)
            if edge < right:
                right = edge
                tags.pop()
        for tag in tags:
            width = fm.horizontalAdvance(tag) + 10
            if right - width < box.left() + 74:
                continue
            badge = QRectF(right - width, box.center().y() - 7, width, 14)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_alpha(ink, 21))
            p.drawRoundedRect(badge, 3, 3)
            p.setPen(ink)
            p.drawText(badge, _CENTRE, tag)
            right -= width + 4
    available = int(right - box.left())
    if available < 15:
        return
    f.setPixelSize(11)
    f.setWeight(QFont.Weight.DemiBold)
    p.setFont(f)
    name = _label(clip, row)
    text = p.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, available)
    if text and text != "…":
        p.setPen(qcolor("ink"))
        p.drawText(QRectF(box.left(), box.top(), available, box.height()), _LEFT, text)


def _rail(p: QPainter, rect: QRectF, base: QColor, selected: bool, hover: bool) -> None:
    if rect.width() < 8:
        p.fillRect(rect, qcolor("accent") if selected else _alpha(base, 205 if hover else 157))
        return
    grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    grad.setColorAt(0, qcolor("glass_top"))
    grad.setColorAt(1, qcolor("surface"))
    radius = min(4.0, rect.width() * 0.23)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(rect, radius, radius)
    tint = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    tint.setColorAt(0, _alpha(base, 10 if not selected else 22))
    tint.setColorAt(1, _alpha(base, 43 if not selected else 62))
    p.setBrush(tint)
    p.drawRoundedRect(rect, radius, radius)
    p.setBrush(Qt.BrushStyle.NoBrush)
    edge = qcolor("accent") if selected else _alpha(_ink(base), 230 if hover else 139)
    p.setPen(QPen(edge, 1.9 if selected else 1.35 if hover else 1))
    p.drawRoundedRect(rect, radius, radius)
    if rect.width() >= 9:
        p.setPen(QPen(base, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(QPointF(rect.left() + 3, rect.top() + 2.1), QPointF(rect.right() - 3, rect.top() + 2.1))


def _trim_grips(p: QPainter, r: QRectF, selected: bool) -> None:
    if r.width() < 18 or r.height() < 15:
        return
    h = min(14.0, r.height() * 0.38)
    for x in (r.left() + 2.7, r.right() - 2.7):
        line = QLineF(x, r.center().y() - h / 2, x, r.center().y() + h / 2)
        p.setPen(QPen(qcolor("glass_top"), 3.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(line)
        p.setPen(QPen(qcolor("accent" if selected else "muted"), 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(line)


def _fades(p: QPainter, clip: Clip, plot: QRectF, duration: float) -> None:
    if duration <= 0:
        return
    edges = (
        (clip.fade.fade_in, clip.fade.fade_in_direction, plot.left(), 1),
        (clip.fade.fade_out, clip.fade.fade_out_direction, plot.right(), -1),
    )
    for seconds, direction, x, sign in edges:
        if seconds <= 0:
            continue
        corner = QPointF(x + sign * plot.width() * min(seconds / duration, 1.0), plot.top())
        start = QPointF(x, plot.bottom())
        p.setBrush(qcolor("accent", 28 if direction == "none" else 54))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawPolygon(QPolygonF([start, QPointF(x, plot.top()), corner]))
        p.setPen(QPen(qcolor("accent", 205), 1.1))
        p.drawLine(start, corner)
        if plot.width() >= 52 and plot.height() >= 14:
            p.setBrush(qcolor("surface"))
            p.drawEllipse(corner, 2.35, 2.35)


def paint_waveform(p: QPainter, rect: QRectF, peaks: Sequence[float], color: str) -> None:
    """Sample the on-screen source interval, including after zooming into a long take."""
    if not peaks or rect.width() <= 0:
        return
    visible = rect.intersected(QRectF(p.viewport()))
    if visible.width() <= 0:
        return
    count = max(2, min(480, int(visible.width() / 2.2)))
    middle = rect.center().y()
    bars = []
    for i in range(count):
        x = visible.left() + i * visible.width() / (count - 1)
        f = min(1.0, max(0.0, (x - rect.left()) / rect.width()))
        amplitude = peaks[round(f * (len(peaks) - 1))] * rect.height() * 0.5
        if amplitude <= 0:
            continue
        bars.append(QLineF(x, middle - amplitude, x, middle + amplitude))
    if not bars:
        return
    p.setPen(QPen(_alpha(_ink(QColor(color)), 184), 1.4))
    p.drawLines(bars)


def _camera(p: QPainter, plot: QRectF, clip: Clip, duration: float, ink: QColor) -> None:
    if duration <= 0 or plot.width() < 8:
        return
    cy = plot.center().y()
    p.setPen(QPen(_alpha(ink, 100), 1))
    p.drawLine(QPointF(plot.left(), cy), QPointF(plot.right(), cy))
    positions = {plot.left(), plot.right()}
    for keys in clip.metadata.trajectories.values():
        for seconds, _ in keys:
            if 0 <= seconds <= duration:
                positions.add(plot.left() + plot.width() * seconds / duration)
    size = min(3.7, plot.height() * 0.35)
    p.setPen(QPen(ink, 1))
    p.setBrush(qcolor("KEYFRAME_GOLD"))
    for x in positions:
        p.drawPolygon(
            QPolygonF([QPointF(x, cy - size), QPointF(x + size, cy), QPointF(x, cy + size), QPointF(x - size, cy)])
        )


def _paths(preview: ClipPreview) -> _Paths:
    paths = []
    for points in preview.curves:
        if not points:
            continue
        path = QPainterPath()
        path.moveTo(points[0][0], 1 - points[0][1])
        for x, y in points[1:]:
            path.lineTo(x, 1 - y)
        paths.append(path)
    return tuple(paths)


def _parameters(p: QPainter, box: QRectF, preview: ClipPreview, ink: QColor) -> None:
    """Static knob positions use independent bars, never a fabricated time series."""
    width = box.width() / len(preview.parameters)
    if width < 4:
        return
    show_labels = width >= 53 and box.height() >= 19
    font = QFont(p.font())
    font.setPixelSize(10)
    p.setFont(font)
    fm = p.fontMetrics()
    for i, (label, value) in enumerate(preview.parameters):
        x = box.left() + i * width
        gap = min(12, width * 0.15)
        bar = QRectF(x, box.center().y() + (4 if show_labels else -2), width - gap, 4)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_alpha(ink, 40))
        p.drawRoundedRect(bar, 2, 2)
        p.setBrush(ink)
        bar.setWidth(bar.width() * value)
        p.drawRoundedRect(bar, 2, 2)
        if show_labels:
            text = f"{label}  {value:.0%}"
            text = fm.elidedText(text, Qt.TextElideMode.ElideRight, int(width - gap))
            p.setPen(ink)
            p.drawText(QRectF(x, bar.top() - 14, width - gap, 13), _LEFT, text)


class CompactClipPainter:
    """A canvas owns its samples and vector paths. Moving, selecting and zooming reuse both."""

    def __init__(self) -> None:
        self.samples = ClipPreviewCache()
        self._geometry: OrderedDict[int, tuple[ClipPreview, _Paths]] = OrderedDict()
        self._sublanes: OrderedDict[tuple[str, str], tuple[ClipPreview, QPainterPath, QPolygonF]] = OrderedDict()

    def paint_macro_lane(self, p: QPainter, clip: Clip, key: str, plot: QRectF) -> None:
        curve = clip.effect.macro_envelopes.get(key)
        if curve is None:
            return
        source = self.samples.get(clip)
        cache_key = (clip.id, key)
        hit = self._sublanes.get(cache_key)
        if hit is None or hit[0] is not source:
            knots: list[tuple[float, float]] = []
            points = macro_line(clip, curve, clip.duration, markers=knots)
            if not points:
                return
            path = _paths(ClipPreview((points,)))[0]
            markers = QPolygonF([QPointF(x, 1 - y) for x, y in knots])
            self._sublanes[cache_key] = (source, path, markers)
            if len(self._sublanes) > 256:
                self._sublanes.popitem(last=False)
        else:
            _, path, markers = hit
        self._sublanes.move_to_end(cache_key)
        matrix = QTransform().translate(plot.left(), plot.top()).scale(plot.width(), plot.height())
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(qcolor("accent"), 1.5))
        p.drawPath(matrix.map(path))
        if plot.width() > 46 and not markers.isEmpty():
            p.setBrush(qcolor("surface"))
            p.setPen(QPen(qcolor("accent"), 1.25))
            last = plot.left() - 8
            projected = matrix.map(markers)
            for i in range(projected.size()):
                pos = projected.at(i)
                if pos.x() - last >= 7:
                    p.drawEllipse(pos, 2.3, 2.3)
                    last = pos.x()

    def _curves(self, p: QPainter, plot: QRectF, preview: ClipPreview, base: QColor, ink: QColor) -> None:
        key = id(preview)
        cached = self._geometry.get(key)
        if cached is None:
            cached = (preview, _paths(preview))
            self._geometry[key] = cached
            if len(self._geometry) > 512:
                self._geometry.popitem(last=False)
        else:
            self._geometry.move_to_end(key)
        matrix = QTransform().translate(plot.left(), plot.top()).scale(plot.width(), plot.height())
        if plot.height() > 18 and plot.width() > 80:
            p.setPen(QPen(_alpha(ink, 60), 0.8, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(plot.left(), plot.center().y()), QPointF(plot.right(), plot.center().y()))
        for i, path in enumerate(cached[1]):
            line = matrix.map(path)
            if not i:
                area = QPainterPath(line)
                area.lineTo(line.currentPosition().x(), plot.bottom())
                area.lineTo(line.elementAt(0).x, plot.bottom())
                area.closeSubpath()
                grad = QLinearGradient(plot.topLeft(), plot.bottomLeft())
                grad.setColorAt(0, _alpha(base, 126))
                grad.setColorAt(1, _alpha(base, 47))
                p.fillPath(area, grad)
            p.setPen(QPen(qcolor("accent") if i else ink, 1.3, Qt.PenStyle.DashLine if i else Qt.PenStyle.SolidLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(line)

    def paint(
        self,
        p: QPainter,
        clip: Clip,
        rect: QRectF,
        row: TrackLaneRow,
        *,
        selected: bool,
        hovered: bool,
        duration: float,
        peaks: Sequence[float] = (),
    ) -> None:
        p.save()
        if row.track.muted:
            p.setOpacity(p.opacity() * 0.57)
        base = QColor(row.accent_color)
        if not base.isValid():
            base = qcolor("rhine_amber")
        ink = _ink(base)
        r = rect.adjusted(0.5, 0.5, -0.5, -0.5)
        _rail(p, r, base, selected, hovered)
        if r.width() >= 8:
            self._content(p, clip, r, row, duration, base, ink, peaks)
        if selected or hovered:
            _trim_grips(p, r, selected)
        p.restore()

    def _content(
        self,
        p: QPainter,
        clip: Clip,
        r: QRectF,
        row: TrackLaneRow,
        duration: float,
        base: QColor,
        ink: QColor,
        peaks: Sequence[float],
    ) -> None:
        preview = self.samples.get(clip, duration=duration) if row.kind == TrackKind.DMX else None
        inset = 5.5 if r.width() > 30 else 2.0
        visible = r.intersected(QRectF(p.viewport()))
        has_header = visible.width() >= 38 and r.height() >= (30 if preview and preview.curves else 21)
        if has_header:
            _header(
                p,
                QRectF(visible.left() + inset, r.top() + 3, visible.width() - 2 * inset, 16),
                clip,
                row,
                preview,
                duration,
                ink,
            )
        plot_inset = 1.5 if preview and preview.curves else inset
        plot = r.adjusted(plot_inset, 22 if has_header else 6, -plot_inset, -4)
        if plot.height() < 4 or plot.width() < 3:
            return
        if preview is not None:
            if preview.curves:
                self._curves(p, plot, preview, base, ink)
            elif preview.parameters:
                visible_plot = plot.intersected(QRectF(p.viewport()))
                _parameters(p, visible_plot, preview, ink)
            _fades(p, clip, plot, duration)
        elif row.kind == TrackKind.AUDIO:
            paint_waveform(p, plot, peaks, row.accent_color)
        elif row.kind in (TrackKind.CAMERA, TrackKind.CAMERA_SWITCHER):
            _camera(p, plot, clip, duration, ink)


def paint_drag_origin(p: QPainter, rect: QRectF) -> None:
    p.save()
    p.setPen(QPen(qcolor("accent", 154), 1.0, Qt.PenStyle.DashLine))
    p.setBrush(qcolor("accent", 20))
    p.drawRoundedRect(rect, 4, 4)
    p.restore()


def paint_drag_time(
    p: QPainter, rect: QRectF, drag: DragSession, width: float, height: float, *, video_overlap: bool = False
) -> None:
    _, start, duration = drag.preview_clips[drag.anchor_clip_id]
    end = start + duration
    anchor = rect.right() if drag.mode == "trim_right" else rect.left()
    text = f"{start:.3f} – {end:.3f} s   ·   {duration:.3f} s"
    p.save()
    edge = qcolor("danger" if video_overlap else "accent")
    if video_overlap:
        text = "视频重叠，松开取消   ·   " + text
        p.setPen(QPen(edge, 2))
        p.setBrush(_alpha(edge, 20))
        p.drawRoundedRect(rect, 4, 4)
    font = QFont(p.font())
    font.setPixelSize(11)
    font.setWeight(QFont.Weight.DemiBold)
    p.setFont(font)
    w = min(width - 4.0, p.fontMetrics().horizontalAdvance(text) + 16.0)
    left = max(2.0, min(width - w - 2.0, anchor - w * 0.5))
    y = rect.top() - 23.0 if rect.top() >= 24 else min(rect.bottom() + 2, height - 23.0)
    pill = QRectF(left, max(1.0, y), w, 21.0)
    p.setPen(QPen(edge, 1.1))
    p.setBrush(qcolor("surface"))
    p.drawRoundedRect(pill, 4, 4)
    p.setPen(edge)
    p.drawText(pill, _CENTRE, p.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(1, int(w) - 8)))
    p.restore()
