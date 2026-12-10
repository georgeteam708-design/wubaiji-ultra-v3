"""Dedicated Warm-Ivory visualizers & ambient dot lattice for Timeline Atmosphere Mode.

Pure PySide6 (ZERO PyQt6, ZERO hardcoded `#RRGGBB` literals, ZERO inline QSS).
All colors are resolved exclusively from `wubaiji.ui.theme.tokens` / `painting.qcolor`.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF

from wubaiji.ui.theme.painting import mono_font, qcolor, ui_font
from wubaiji.ui.theme.tokens import GLASS_TOKENS

from .score_semantics import format_score_value

_CHANNEL_KIND_TOKENS: Final[dict[str, str]] = {
    "motor_x": "score_motor_a",
    "motor_y": "score_motor_y",
    "motor_z": "score_motor_z",
    "pump": "score_pump_a",
    "valve": "score_valve_a",
    "effect_param": "score_fx_accent",
}


@dataclass(frozen=True, slots=True)
class PlotRenderSpecs:
    """Immutable value-time plot styling & scrub parameters."""

    phase: float
    unit: str
    playhead_u: float | None = None
    hover_u: float | None = None
    timing: Mapping[str, Any] | None = None
    time_span: tuple[float, float] | None = None


def _rgba(key_or_hex: str, alpha: int) -> QColor:
    col = qcolor(key_or_hex)
    if not col.isValid():
        col = qcolor("brand_orange")
    col.setAlpha(max(0, min(255, int(alpha))))
    return col


def channel_color(kind: str, rgb: Sequence[int] | None = None) -> QColor:
    """Resolve Warm-Ivory score curve stroke color for channel domain kind or RGB triplet."""
    if kind == "color_light" and rgb and len(rgb) >= 3:
        return QColor(int(rgb[0]), int(rgb[1]), int(rgb[2]))
    token = _CHANNEL_KIND_TOKENS.get(kind, "score_fire_a")
    return qcolor(token)


def paint_ambient_dot_lattice(
    painter: QPainter,
    rect: QRectF,
    *,
    phase: float = 0.35,
    progress: float = 1.0,
    cursor: QPointF | None = None,
    spacing: int = 28,
) -> None:
    """Paint subtle Warm-Ivory architectural dot field on timeline canvas in Atmosphere Mode."""
    if progress <= 0.02 or rect.width() < 24.0 or rect.height() < 24.0:
        return
    step = float(max(16, int(spacing)))
    base_col = qcolor("dot_base")
    glow_col = qcolor("dot_pearl")
    scale_alpha = max(0.0, min(1.0, float(progress))) * 0.45

    painter.save()
    painter.setPen(Qt.PenStyle.NoPen)
    cx = cursor.x() if cursor is not None else -1e6
    cy = cursor.y() if cursor is not None else -1e6
    r2_limit = 140.0 * 140.0

    y = rect.top() + step * 0.5
    while y < rect.bottom() - 4.0:
        x = rect.left() + step * 0.5
        while x < rect.right() - 4.0:
            wave = 0.5 + 0.5 * math.sin(x * 0.017 + y * 0.011 - phase)
            prox = 0.0
            if cursor is not None:
                d2 = (x - cx) * (x - cx) + (y - cy) * (y - cy)
                if d2 < r2_limit:
                    u = 1.0 - math.sqrt(d2) / 140.0
                    prox = u * u
            col = QColor(glow_col if prox > 0.25 else base_col)
            col.setAlpha(round((44 + 110 * (wave * 0.45 + prox * 0.55)) * scale_alpha))
            painter.setBrush(col)
            rad = 0.95 + wave * 0.35 + prox * 0.9
            painter.drawEllipse(QPointF(x, y), rad, rad)
            x += step
        y += step
    painter.restore()


# ── Value-Time Curve Stage ───────────────────────────────────────────────────


def _pick_series(series_list: Sequence[Mapping[str, Any]], selected_key: str) -> Mapping[str, Any] | None:
    return next((s for s in series_list if s.get("key") == selected_key), series_list[0] if series_list else None)


def _plot_geometry(rect: QRectF, left_pad: float, time_span: tuple[float, float] | None) -> QRectF:
    if time_span is None:
        return rect.adjusted(left_pad, 6.0, -6.0, -5.0)
    start, end = time_span
    pad = min(5.0, 0.22 * rect.height())
    return QRectF(start, rect.top() + pad, max(4.0, end - start), max(4.0, rect.height() - 2.0 * pad))


def _axis_labels(unit: str, entry: Mapping[str, Any] | None) -> tuple[str, str]:
    if entry is not None and entry.get("unit_kind") == "param":
        scale = float(entry.get("raw_scale", 1.0) or 1.0)
        return (f"{scale:.1f}".rstrip("0").rstrip(".") or "1", "0")
    return ("255", "0") if unit == "dmx" else ("100%", "0%")


def _paint_plot_backdrop(
    p: QPainter,
    rect: QRectF,
    unit: str,
    entry: Mapping[str, Any] | None = None,
    *,
    time_span: tuple[float, float] | None = None,
) -> QRectF:
    p.setBrush(qcolor("score_plot_bg"))
    p.setPen(QPen(qcolor("score_plot_grid"), 1.0))
    p.drawRoundedRect(rect, 7.0, 7.0)
    left_pad = 30.0 if rect.width() >= 120.0 else 6.0
    plot = _plot_geometry(rect, left_pad, time_span)

    p.setPen(QPen(_rgba("score_plot_grid", 175), 1.0, Qt.PenStyle.DashLine))
    p.drawLine(QPointF(plot.left(), plot.center().y()), QPointF(plot.right(), plot.center().y()))
    for frac in (0.25, 0.5, 0.75):
        bx = plot.left() + plot.width() * frac
        p.setPen(QPen(_rgba("score_plot_grid", 115), 0.8, Qt.PenStyle.DotLine))
        p.drawLine(QPointF(bx, plot.top()), QPointF(bx, plot.bottom()))

    if left_pad > 12.0:
        hi_txt, lo_txt = _axis_labels(unit, entry)
        p.setFont(mono_font(7))
        p.setPen(qcolor("muted"))
        p.drawText(
            QRectF(rect.left() + 2.0, rect.top() + 2.0, left_pad - 4.0, 12.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
            hi_txt,
        )
        p.drawText(
            QRectF(rect.left() + 2.0, rect.bottom() - 13.0, left_pad - 4.0, 12.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
            lo_txt,
        )
    return plot


def _paint_envelope_zones(p: QPainter, plot: QRectF, timing: Mapping[str, Any] | None) -> None:
    if not isinstance(timing, Mapping) or plot.width() < 40.0:
        return
    in_r = max(0.0, min(0.45, float(timing.get("in_r", 0.0) or 0.0)))
    out_r = max(0.0, min(0.45, float(timing.get("out_r", 0.0) or 0.0)))
    hm = str(timing.get("hold_mode", "none") or "none")
    p.setPen(Qt.PenStyle.NoPen)
    if in_r > 0.01:
        p.setBrush(_rgba("score_post_dir", 26))
        tri_in = QPolygonF(
            [
                QPointF(plot.left(), plot.bottom()),
                QPointF(plot.left() + plot.width() * in_r, plot.top()),
                plot.topLeft(),
            ]
        )
        p.drawPolygon(tri_in)
    if out_r > 0.01 and hm == "none":
        p.setBrush(_rgba("score_post_dir", 26))
        tri_out = QPolygonF(
            [QPointF(plot.right() - plot.width() * out_r, plot.top()), plot.topRight(), plot.bottomRight()]
        )
        p.drawPolygon(tri_out)
    elif hm in ("last_frame", "last_cycle"):
        hw = max(6.0, plot.width() * 0.10)
        p.setBrush(_rgba("score_post_hold", 28))
        p.drawRect(QRectF(plot.right() - hw, plot.top(), hw, plot.height()))


def _paint_kind_bars(p: QPainter, plot: QRectF, samples: Sequence[float], kind: str, col: QColor, phase: float) -> None:
    n = len(samples)
    slot = plot.width() / max(1, n)
    p.setPen(Qt.PenStyle.NoPen)
    for i, v in enumerate(samples):
        if kind == "valve" and v < 0.08:
            continue
        shimmer = 0.88 + 0.12 * math.sin(phase * 1.4 + i * 0.5) if kind == "pump" else 1.0
        h = max(2.0, plot.height() * v * shimmer)
        bw = max(2.0, slot * (0.55 if kind == "pump" else 0.72))
        bx = plot.left() + i * slot + (slot - bw) * 0.5
        fill = QColor(col)
        fill.setAlpha(round((58 + 72 * v) if kind == "pump" else (125 + 85 * v)))
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(bx, plot.bottom() - h, bw, h), 1.5, 1.5)


def _paint_kind_fill(p: QPainter, plot: QRectF, samples: Sequence[float], kind: str, col: QColor, phase: float) -> None:
    if len(samples) < 2:
        return
    if kind in ("pump", "valve"):
        _paint_kind_bars(p, plot, samples, kind, col, phase)
        return
    grad = QLinearGradient(plot.topLeft(), plot.bottomLeft())
    top_col, bot_col = QColor(col), QColor(col)
    top_col.setAlpha(92)
    bot_col.setAlpha(10)
    grad.setColorAt(0.0, top_col)
    grad.setColorAt(1.0, bot_col)
    area = QPainterPath(QPointF(plot.left(), plot.bottom()))
    denom = float(len(samples) - 1)
    for i, v in enumerate(samples):
        area.lineTo(plot.left() + (i / denom) * plot.width(), plot.bottom() - v * plot.height())
    area.lineTo(plot.right(), plot.bottom())
    area.closeSubpath()
    p.fillPath(area, QBrush(grad))


def _paint_tracer_bead(
    p: QPainter, plot: QRectF, entry: Mapping[str, Any], col: QColor, specs: PlotRenderSpecs
) -> None:
    scrub_u = specs.hover_u if specs.hover_u is not None else specs.playhead_u
    if scrub_u is None:
        return
    samples = list(entry.get("samples") or (0.0, 0.0))
    n = len(samples)
    u = max(0.0, min(1.0, float(scrub_u)))
    fidx = u * max(1, n - 1)
    i0, i1 = min(n - 1, int(fidx)), min(n - 1, int(fidx) + 1)
    val = samples[i0] + (samples[i1] - samples[i0]) * (fidx - i0)
    bx = plot.left() + u * plot.width()
    by = plot.bottom() - val * plot.height()

    line_col = _rgba("brand_orange" if specs.hover_u is not None else "fl_playhead", 210)
    p.setPen(QPen(line_col, 1.5))
    p.drawLine(QPointF(bx, plot.top()), QPointF(bx, plot.bottom()))

    glow = QColor(col)
    glow.setAlpha(75)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(glow)
    p.drawEllipse(QPointF(bx, by), 6.0, 6.0)
    p.setBrush(col)
    p.drawEllipse(QPointF(bx, by), 3.0, 3.0)
    p.setBrush(qcolor("score_map_core"))
    p.drawEllipse(QPointF(bx, by), 1.3, 1.3)

    if plot.width() < 80.0:
        return
    v_txt = format_score_value(
        val,
        round(val * 255.0),
        specs.unit,
        unit_kind=str(entry.get("unit_kind", "dmx")),
        raw_scale=float(entry.get("raw_scale", 255.0)),
    )
    dur = float((specs.timing or {}).get("duration", 0.0) or 0.0)
    lbl = f"{v_txt}@{u * dur:.2f}s" if (specs.hover_u is not None and dur > 0.0) else v_txt
    f = mono_font(7, bold=True)
    pw = max(34.0, float(QFontMetrics(f).horizontalAdvance(lbl)) + 10.0)
    px = max(plot.left() + 2.0, min(plot.right() - pw - 2.0, bx - pw * 0.5))
    py = max(plot.top(), by - 17.0) if by > plot.top() + 18.0 else min(plot.bottom() - 14.0, by + 5.0)
    pill = QRectF(px, py, pw, 14.0)
    p.setBrush(_rgba("pill_bg", 235))
    p.setPen(QPen(col, 1.0))
    p.drawRoundedRect(pill, 4.0, 4.0)
    p.setFont(f)
    p.setPen(col)
    p.drawText(pill, Qt.AlignmentFlag.AlignCenter, lbl)


def _paint_step_delta(p: QPainter, plot: QRectF, entry: Mapping[str, Any], col: QColor, unit: str) -> None:
    prev_raw, end_raw = entry.get("prev_dmx"), entry.get("end_dmx")
    if not (entry.get("is_step") and prev_raw is not None and end_raw is not None and plot.width() >= 76.0):
        return
    p_dmx, e_dmx = round(float(prev_raw)), round(float(end_raw))
    if p_dmx == e_dmx:
        return
    p_v = max(0.0, min(1.0, float(prev_raw) / 255.0))
    prev_y = plot.bottom() - p_v * plot.height()
    base_col = QColor(col)
    base_col.setAlpha(140)
    p.setPen(QPen(base_col, 1.1, Qt.PenStyle.DashLine))
    p.drawLine(QPointF(plot.left(), prev_y), QPointF(plot.right(), prev_y))

    e_v = max(0.0, min(1.0, float(end_raw) / 255.0))
    uk, rs = str(entry.get("unit_kind", "dmx")), float(entry.get("raw_scale", 255.0))
    delta_txt = (
        f"{format_score_value(p_v, p_dmx, unit, unit_kind=uk, raw_scale=rs)}"
        f" → {format_score_value(e_v, e_dmx, unit, unit_kind=uk, raw_scale=rs)}"
    )
    f = mono_font(7, bold=True)
    w = min(plot.width() - 8.0, float(QFontMetrics(f).horizontalAdvance(delta_txt)) + 10.0)
    box = QRectF(plot.left() + 4.0, plot.top() + 3.0, w, 14.0)
    p.setBrush(_rgba("pill_bg", 225))
    p.setPen(QPen(base_col, 1.0))
    p.drawRoundedRect(box, 4.0, 4.0)
    p.setFont(f)
    p.setPen(qcolor("ink"))
    p.drawText(box, Qt.AlignmentFlag.AlignCenter, delta_txt)


def _paint_single_curve(p: QPainter, plot: QRectF, entry: Mapping[str, Any], specs: PlotRenderSpecs) -> None:
    samples = list(entry.get("samples") or (0.0, 0.0))
    kind = str(entry.get("kind") or "other")
    col = channel_color(kind, entry.get("rgb"))
    _paint_envelope_zones(p, plot, specs.timing)
    _paint_kind_fill(p, plot, samples, kind, col, specs.phase)
    n = len(samples)
    pts = [
        QPointF(plot.left() + (i / float(max(1, n - 1))) * plot.width(), plot.bottom() - v * plot.height())
        for i, v in enumerate(samples)
    ]
    path = QPainterPath(pts[0])
    for i in range(len(pts) - 1):
        mid = QPointF((pts[i].x() + pts[i + 1].x()) * 0.5, (pts[i].y() + pts[i + 1].y()) * 0.5)
        path.quadTo(pts[i], mid)
    path.lineTo(pts[-1])
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(col, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawPath(path)
    _paint_step_delta(p, plot, entry, col, specs.unit)
    _paint_tracer_bead(p, plot, entry, col, specs)


def _paint_multi_traces(
    p: QPainter, plot: QRectF, series_list: Sequence[Mapping[str, Any]], specs: PlotRenderSpecs
) -> None:
    _paint_envelope_zones(p, plot, specs.timing)
    for s in series_list[:4]:
        samples = list(s.get("samples") or ())
        if len(samples) < 2:
            continue
        path = QPainterPath()
        denom = float(len(samples) - 1)
        for i, v in enumerate(samples):
            pt = QPointF(plot.left() + (i / denom) * plot.width(), plot.bottom() - v * plot.height())
            if i == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(channel_color(str(s.get("kind") or "other"), s.get("rgb")), 1.65))
        p.drawPath(path)
    scrub_u = specs.hover_u if specs.hover_u is not None else specs.playhead_u
    if scrub_u is not None:
        u = max(0.0, min(1.0, float(scrub_u)))
        sx = plot.left() + u * plot.width()
        p.setPen(QPen(_rgba("brand_orange" if specs.hover_u is not None else "fl_playhead", 205), 1.5))
        p.drawLine(QPointF(sx, plot.top()), QPointF(sx, plot.bottom()))


def paint_value_time_plot(
    p: QPainter,
    rect: QRectF,
    series_list: Sequence[Mapping[str, Any]],
    selected_key: str,
    specs: PlotRenderSpecs,
) -> QRectF:
    """Paint frosted single-channel or multi-trace Value-Time curve stage; return inner plot rect."""
    chosen = None if (selected_key == "__all__" and len(series_list) > 1) else _pick_series(series_list, selected_key)
    plot = _paint_plot_backdrop(p, rect, specs.unit, chosen, time_span=specs.time_span)
    if chosen is None and len(series_list) > 1:
        _paint_multi_traces(p, plot, series_list, specs)
        return plot
    if chosen is not None:
        _paint_single_curve(p, plot, chosen, specs)
    return plot


# ── Effect Family & Source Motif Visualizers ─────────────────────────────────


def _paint_fire(p: QPainter, area: QRectF, variant: int, phase: float) -> None:
    count = 10 + variant * 4
    slot = area.width() / count
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(count):
        lvl = 0.35 + 0.60 * (0.5 + 0.5 * math.sin(phase * 2.2 + i * 1.45 + variant))
        h = area.height() * lvl
        grad = QLinearGradient(0.0, area.bottom() - h, 0.0, area.bottom())
        grad.setColorAt(0.0, _rgba("score_fire_b", 220))
        grad.setColorAt(1.0, _rgba("score_fire_a", 70))
        p.setBrush(grad)
        p.drawRoundedRect(QRectF(area.left() + i * slot + 1.0, area.bottom() - h, max(3.0, slot * 0.65), h), 2.0, 2.0)


def _paint_wave(p: QPainter, area: QRectF, variant: int, phase: float) -> None:
    p.setBrush(Qt.BrushStyle.NoBrush)
    for layer, key in enumerate(("score_wave_a", "score_wave_b")):
        path = QPainterPath()
        for i in range(22):
            u = i / 21.0
            y = area.center().y() + math.sin(u * (5.0 + variant * 1.6) - phase * 1.4 + layer * 1.2) * (
                area.height() * 0.36
            )
            pt = QPointF(area.left() + u * area.width(), y)
            if i == 0:
                path.moveTo(pt)
            else:
                path.lineTo(pt)
        p.setPen(QPen(_rgba(key, 215 - layer * 50), 2.0 - layer * 0.4))
        p.drawPath(path)


def _paint_aurora(p: QPainter, area: QRectF, variant: int, phase: float) -> None:
    grad = QLinearGradient(area.topLeft(), area.bottomRight())
    grad.setColorAt(0.0, _rgba("score_aurora_a", 110))
    grad.setColorAt(max(0.15, min(0.85, 0.5 + 0.5 * math.sin(phase * 0.9 + variant))), _rgba("score_aurora_b", 155))
    grad.setColorAt(1.0, _rgba("score_fx_accent", 90))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawRoundedRect(area, 5.0, 5.0)
    p.setBrush(_rgba("score_map_core", 210))
    for i in range(4 + variant):
        px = area.left() + ((i + 0.5 + 0.15 * math.sin(phase + i)) / (4.5 + variant)) * area.width()
        py = area.top() + (0.3 + 0.4 * (0.5 + 0.5 * math.cos(phase * 1.3 + i))) * area.height()
        p.drawEllipse(QPointF(px, py), 2.0, 2.0)


def _paint_chase(p: QPainter, area: QRectF, variant: int, phase: float) -> None:
    nodes = 7 + variant * 2
    pos = abs(((phase * 0.55) % 2.0) - 1.0) * (nodes - 1) if variant == 1 else ((phase * 0.55) % 1.0) * (nodes - 1)
    p.setPen(Qt.PenStyle.NoPen)
    for i in range(nodes):
        glow = max(0.15, 1.0 - abs(i - pos) * 0.48)
        cx = area.left() + (i + 0.5) * (area.width() / nodes)
        p.setBrush(_rgba("score_chase_a", round(60 + 185 * glow)))
        p.drawEllipse(QPointF(cx, area.center().y()), 2.6 + 2.8 * glow, 2.6 + 2.8 * glow)


def _paint_motor_fx(p: QPainter, area: QRectF, variant: int, phase: float) -> None:
    count = 6 + variant * 2
    slot = area.width() / count
    for i in range(count):
        cx = area.left() + (i + 0.5) * slot
        dx = math.sin(math.sin(phase * 1.2 + i * 0.6 + variant) * 0.65) * area.height() * 0.36
        top, tip = QPointF(cx, area.top() + 3.0), QPointF(cx + dx, area.bottom() - 4.0)
        p.setPen(QPen(_rgba("score_motor_a", 185), 1.6))
        p.drawLine(top, tip)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_rgba("score_motor_z", 220))
        p.drawEllipse(tip, 2.6, 2.6)


_FAMILY_PAINTERS: Final[dict[str, Any]] = {
    "fire": _paint_fire,
    "wave": _paint_wave,
    "aurora": _paint_aurora,
    "chase": _paint_chase,
    "motor": _paint_motor_fx,
}


def paint_effect_family_stage(p: QPainter, rect: QRectF, family: str, variant: int, phase: float) -> None:
    """Paint exclusive visual motif for each of the 5 Effect families."""
    p.setBrush(qcolor("score_plot_bg"))
    p.setPen(QPen(qcolor("score_plot_grid"), 1.0))
    p.drawRoundedRect(rect, 7.0, 7.0)
    area = rect.adjusted(6.0, 5.0, -6.0, -5.0)
    if area.width() >= 24.0 and area.height() >= 12.0:
        _FAMILY_PAINTERS.get(family, _paint_wave)(p, area, variant, phase)


def paint_source_motif_stage(p: QPainter, rect: QRectF, source_kind: str, phase: float) -> None:
    """Paint fallback motif for dispatch / route / command clips without numeric curves."""
    p.setBrush(qcolor("score_plot_bg"))
    p.setPen(QPen(qcolor("score_plot_grid"), 1.0))
    p.drawRoundedRect(rect, 7.0, 7.0)
    area = rect.adjusted(8.0, 6.0, -8.0, -6.0)
    if area.width() < 20.0 or area.height() < 10.0:
        return
    if source_kind == "dispatch":
        for i in range(7):
            x = area.left() + (i + 0.5) * (area.width() / 7.0)
            p.setPen(QPen(_rgba("score_plot_grid", 220), 2.0))
            p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            fy = area.bottom() - (0.2 + 0.65 * (0.5 + 0.5 * math.sin(phase * 1.1 + i * 0.85))) * area.height()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(qcolor("score_disp_accent"))
            p.drawRoundedRect(QRectF(x - 4.5, fy - 2.5, 9.0, 5.0), 2.0, 2.0)
        return
    if source_kind == "route":
        path = QPainterPath(QPointF(area.left(), area.bottom() - 4.0))
        path.cubicTo(
            QPointF(area.left() + area.width() * 0.35, area.top()),
            QPointF(area.left() + area.width() * 0.65, area.bottom()),
            QPointF(area.right(), area.top() + 4.0),
        )
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_rgba("score_route_accent", 175), 1.8))
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(qcolor("score_route_accent"))
        p.drawEllipse(path.pointAtPercent((phase * 0.18) % 1.0), 4.0, 4.0)
        return
    arc = QPainterPath()
    for i in range(18):
        u = i / 17.0
        y = (
            area.center().y()
            - abs(math.sin(u * math.pi * 2.0 + phase * 0.8)) * (area.height() * 0.36)
            + area.height() * 0.14
        )
        pt = QPointF(area.left() + u * area.width(), y)
        if i == 0:
            arc.moveTo(pt)
        else:
            arc.lineTo(pt)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(qcolor("score_cmd_accent"), 1.8))
    p.drawPath(arc)
    if area.width() >= 96.0:
        p.setFont(ui_font(7.5))
        p.setPen(qcolor("muted"))
        p.drawText(
            area.adjusted(0.0, 0.0, -2.0, 0.0),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
            "事件触发 · 无曲线记录",
        )


# ── Post-Processing Visual Overlays ──────────────────────────────────────────


def _paint_direction_sweep(p: QPainter, area: QRectF, dir_code: str, groups: int, phase: float) -> None:
    n = max(2, min(8, groups if groups > 1 else 4))
    raw_u = (phase * 0.25) % 1.0
    u = 1.0 - raw_u if dir_code in ("rtl", "btf", "ccw", "rev_cascade") else raw_u
    slot_w = area.width() / n
    p.setPen(Qt.PenStyle.NoPen)
    for idx in range(n):
        pos = (idx + 0.5) / n
        if dir_code == "ctr":
            ref = abs(pos - 0.5) * 2.0
        elif dir_code == "rtc":
            ref = 1.0 - abs(pos - 0.5) * 2.0
        else:
            ref = pos
        glow = max(0.0, 1.0 - abs(ref - u) * 2.8)
        if glow > 0.05:
            p.setBrush(_rgba("score_post_dir", round(45 + 165 * glow)))
            p.drawRoundedRect(
                QRectF(area.left() + idx * slot_w + 1.0, area.top() + 1.5, max(2.0, slot_w - 2.0), 3.0), 1.5, 1.5
            )


def paint_post_ops_visuals(
    p: QPainter,
    card_rect: QRectF,
    stage_rect: QRectF,
    post_ops: Sequence[Mapping[str, Any]],
    phase: float,
) -> None:
    """Paint subtle Warm-Ivory overlay cues for every active post-processing transform."""
    for op in post_ops:
        kind = str(op.get("kind") or "")
        meta = op.get("meta") or {}
        if kind == "direction":
            _paint_direction_sweep(
                p, stage_rect, str(meta.get("dir_code") or "ltr"), int(meta.get("groups") or 1), phase
            )
        elif kind == "hold":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_rgba("score_post_hold", 190))
            p.drawRoundedRect(
                QRectF(card_rect.right() - 4.0, card_rect.top() + 8.0, 3.0, card_rect.height() - 16.0), 1.5, 1.5
            )
        elif kind == "precharge":
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_rgba("score_post_precharge", 190))
            p.drawRoundedRect(
                QRectF(card_rect.left() + 3.0, card_rect.top() + 14.0, 3.0, card_rect.height() - 28.0), 1.5, 1.5
            )
        elif kind == "light_track":
            raw_col = str(meta.get("color") or "")
            tok = raw_col if raw_col.startswith("#") else GLASS_TOKENS["score_post_track"]
            p.setPen(QPen(_rgba(tok, 155), 2.0))
            p.drawLine(
                QPointF(stage_rect.left() + 6.0, stage_rect.bottom() - 1.0),
                QPointF(stage_rect.right() - 6.0, stage_rect.bottom() - 1.0),
            )
        elif kind == "smooth":
            p.setPen(QPen(_rgba("score_post_smooth", 160), 1.5))
            p.drawLine(
                QPointF(stage_rect.left() + 4.0, stage_rect.top() + 1.5),
                QPointF(stage_rect.right() - 4.0, stage_rect.top() + 1.5),
            )
        elif kind == "limiter":
            p.setPen(QPen(_rgba("score_post_limit", 170), 1.1, Qt.PenStyle.DashLine))
            p.drawLine(
                QPointF(stage_rect.left() + 4.0, stage_rect.top() + 4.0),
                QPointF(stage_rect.right() - 4.0, stage_rect.top() + 4.0),
            )


__all__ = [
    "PlotRenderSpecs",
    "channel_color",
    "paint_ambient_dot_lattice",
    "paint_effect_family_stage",
    "paint_post_ops_visuals",
    "paint_source_motif_stage",
    "paint_value_time_plot",
]
