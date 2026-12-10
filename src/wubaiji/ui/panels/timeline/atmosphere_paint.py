"""Rhine-Lab Warm-Ivory musical-score clip card painter for Timeline Atmosphere Mode.

Pure PySide6 (ZERO PyQt6, ZERO hardcoded `#RRGGBB` literals, ZERO inline QSS,
ZERO global mutable singletons). All 57 `score_*` tokens come from `wubaiji.ui.theme.tokens`.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QLinearGradient, QPainter, QPen, QPolygonF

from wubaiji.ui.theme.painting import mono_font, qcolor, ui_font
from wubaiji.ui.theme.tokens import GLASS_TOKENS

from ._atmosphere_fx import (
    PlotRenderSpecs,
    channel_color,
    paint_effect_family_stage,
    paint_post_ops_visuals,
    paint_source_motif_stage,
    paint_value_time_plot,
)
from ._score_helpers import fit_fixture_thumbnail, fixture_thumbnail_cells
from .score_semantics import format_score_headline, format_score_value

_SOURCE_TOKEN_PREFIX: Final[dict[str, str]] = {
    "programmer_step": "score_prog",
    "recorded_fx": "score_rec",
    "effect": "score_fx",
    "dispatch": "score_disp",
    "route": "score_route",
    "command": "score_cmd",
}

_POST_OP_COLORS: Final[dict[str, str]] = {
    "direction": "score_post_dir",
    "smooth": "score_post_smooth",
    "motor_opt": "score_post_motor",
    "hold": "score_post_hold",
    "light_track": "score_post_track",
    "precharge": "score_post_precharge",
    "fade": "score_post_dir",
    "limiter": "score_post_limit",
    "studio_sheet": "score_post_studio",
}


@dataclass(frozen=True, slots=True)
class AtmosphereCardHitZones:
    """Interactive sub-regions recorded during Atmosphere score card paint."""

    channel_pills: tuple[tuple[QRectF, str], ...] = ()
    plot_rect: QRectF | None = None
    fixture_rect: QRectF | None = None


@dataclass(frozen=True, slots=True)
class AtmosphereCardRenderState:
    """Per-clip rendering context passed to `paint_atmosphere_card`."""

    duration_s: float
    selected: bool = False
    hovered: bool = False
    unit: str = "percent"
    selected_channel: str = ""
    phase: float = 0.35
    playhead_u: float | None = None
    hover_u: float | None = None
    time_span: tuple[float, float] | None = None


def _source_palette(source_kind: str) -> dict[str, QColor]:
    prefix = _SOURCE_TOKEN_PREFIX.get(source_kind, "score_rec")
    return {
        "top": qcolor(f"{prefix}_top"),
        "bot": qcolor(f"{prefix}_bot"),
        "border": qcolor(f"{prefix}_border"),
        "accent": qcolor(f"{prefix}_accent"),
        "pill": qcolor(f"{prefix}_pill"),
    }


def _paint_card_shell(
    p: QPainter,
    rect: QRectF,
    pal: Mapping[str, QColor],
    source_kind: str,
    selected: bool,
    hovered: bool,
    phase: float,
) -> None:
    shadow = qcolor("shadow_soft", 44 if selected else 24)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(shadow)
    p.drawRoundedRect(rect.translated(0.0, 2.0), 10.0, 10.0)

    grad = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    grad.setColorAt(0.0, pal["top"])
    grad.setColorAt(1.0, pal["bot"])
    p.setBrush(grad)
    border_col = qcolor("brand_orange") if selected else (qcolor("rim_warm") if hovered else pal["border"])
    p.setPen(QPen(border_col, 1.8 if selected else 1.1))
    p.drawRoundedRect(rect, 10.0, 10.0)

    # Top specular glass rim
    p.setPen(QPen(qcolor("rim_top", 215), 1.0))
    p.drawLine(QPointF(rect.left() + 8.0, rect.top() + 1.5), QPointF(rect.right() - 8.0, rect.top() + 1.5))

    # Left source-provenance accent bar
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(pal["accent"])
    p.drawRoundedRect(QRectF(rect.left() + 3.0, rect.top() + 8.0, 3.0, max(6.0, rect.height() - 16.0)), 1.5, 1.5)

    # Subtle source motif (REC pulse dot / programmer ticks)
    if source_kind == "recorded_fx":
        pulse = 0.55 + 0.45 * math.sin(phase * 1.8)
        dot = QColor(pal["accent"])
        dot.setAlpha(round(135 + 115 * pulse))
        p.setBrush(dot)
        p.drawEllipse(QPointF(rect.right() - 10.0, rect.top() + 10.0), 2.5, 2.5)
    elif source_kind == "programmer_step":
        p.setPen(QPen(pal["border"], 1.0))
        x = rect.left() + 16.0
        while x < rect.right() - 16.0:
            p.drawLine(QPointF(x, rect.top() + 2.0), QPointF(x, rect.top() + 4.5))
            x += 18.0


def _paint_header(
    p: QPainter,
    row: QRectF,
    score: Mapping[str, Any],
    pal: Mapping[str, QColor],
    duration_s: float,
    unit: str,
) -> None:
    x = row.left()
    src_txt = str(score.get("source_label") or "片段")
    f_badge = ui_font(7.5, bold=True)
    p.setFont(f_badge)
    bw = QFontMetrics(f_badge).horizontalAdvance(src_txt) + 12.0
    badge = QRectF(x, row.top() + 2.0, bw, 17.0)
    p.setPen(QPen(pal["border"], 1.0))
    p.setBrush(pal["pill"])
    p.drawRoundedRect(badge, 6.0, 6.0)
    p.setPen(pal["accent"])
    p.drawText(badge, Qt.AlignmentFlag.AlignCenter, src_txt)
    x += bw + 6.0

    rgb_swatch = score.get("rgb_swatch")
    if isinstance(rgb_swatch, (list, tuple)) and len(rgb_swatch) >= 3 and row.width() >= 110.0:
        sw_col = QColor(int(rgb_swatch[0]), int(rgb_swatch[1]), int(rgb_swatch[2]))
        p.setPen(QPen(qcolor("border"), 0.8))
        p.setBrush(sw_col)
        p.drawEllipse(QPointF(x + 5.0, row.top() + 10.5), 4.5, 4.5)
        x += 14.0

    dur_txt = f"{duration_s:.2f}s"
    f_dur = mono_font(8)
    dw = QFontMetrics(f_dur).horizontalAdvance(dur_txt) + 6.0
    p.setFont(f_dur)
    p.setPen(qcolor("muted"))
    p.drawText(
        QRectF(row.right() - dw, row.top() + 2.0, dw, 17.0),
        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
        dur_txt,
    )

    tag_space = 0.0
    tags = list(score.get("wing_block_tags") or ())
    if tags and row.right() - dw - x > 140.0:
        tag_txt = "·".join(tags[:2])
        tw = min(76.0, float(QFontMetrics(f_badge).horizontalAdvance(tag_txt)) + 10.0)
        tag_rect = QRectF(row.right() - dw - tw - 4.0, row.top() + 2.5, tw, 16.0)
        p.setFont(f_badge)
        p.setBrush(qcolor("pill_bg", 215))
        p.setPen(QPen(qcolor("pill_border"), 1.0))
        p.drawRoundedRect(tag_rect, 5.0, 5.0)
        p.setPen(qcolor("muted"))
        p.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, tag_txt)
        tag_space = tw + 8.0

    title = format_score_headline(score, unit)
    f_title = ui_font(9.0, bold=True)
    p.setFont(f_title)
    avail = max(12.0, row.right() - dw - tag_space - x - 4.0)
    elided = QFontMetrics(f_title).elidedText(title, Qt.TextElideMode.ElideRight, int(avail))
    p.setPen(qcolor("ink"))
    p.drawText(QRectF(x, row.top(), avail, 20.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided)


def _paint_narrow_header(p: QPainter, rect: QRectF, accent: QColor, score: Mapping[str, Any]) -> None:
    f = ui_font(7.5, bold=True)
    p.setFont(f)
    p.setPen(accent)
    title = str(score.get("source_label") or "FX")
    row = QRectF(rect.left() + 2.0, rect.top() + 1.0, rect.width() - 4.0, 18.0)
    text = QFontMetrics(f).elidedText(title, Qt.TextElideMode.ElideRight, max(4, int(row.width())))
    p.drawText(row, Qt.AlignmentFlag.AlignCenter, text)


def _paint_channel_pills(
    p: QPainter,
    row: QRectF,
    series: Sequence[Mapping[str, Any]],
    active_key: str,
) -> tuple[tuple[QRectF, str], ...]:
    if len(series) <= 1 or row.width() < 110.0:
        return ()
    rects: list[tuple[QRectF, str]] = []
    font = ui_font(7.5, bold=True)
    fm = QFontMetrics(font)
    p.setFont(font)
    x = row.left()
    choices: list[tuple[str, str, QColor]] = [
        (str(s["key"]), str(s["label"]), channel_color(str(s.get("kind") or "other"), s.get("rgb"))) for s in series[:4]
    ]
    choices.append(("__all__", "总览", qcolor("accent")))
    for key, label, col in choices:
        w = min(64.0, float(fm.horizontalAdvance(label)) + 12.0)
        if x + w > row.right():
            break
        r = QRectF(x, row.top(), w, row.height())
        is_act = (key == active_key) or (active_key == "" and key == choices[0][0])
        p.setBrush(col if is_act else qcolor("pill_bg", 215))
        p.setPen(QPen(col if is_act else qcolor("pill_border"), 1.0))
        p.drawRoundedRect(r, 5.0, 5.0)
        p.setPen(qcolor("score_map_core") if is_act else qcolor("ink"))
        p.drawText(
            r, Qt.AlignmentFlag.AlignCenter, fm.elidedText(label, Qt.TextElideMode.ElideRight, max(4, int(w - 6)))
        )
        rects.append((r, key))
        x += w + 4.0
    return tuple(rects)


def _paint_post_pills(p: QPainter, row: QRectF, post_ops: Sequence[Mapping[str, Any]]) -> None:
    if not post_ops or row.width() < 60.0:
        return
    font = ui_font(7.5)
    fm = QFontMetrics(font)
    p.setFont(font)
    x = row.left()
    for op in post_ops:
        lbl = str(op.get("label") or "")
        if not lbl:
            continue
        tok = _POST_OP_COLORS.get(str(op.get("kind") or ""), "score_post_dir")
        col = qcolor(GLASS_TOKENS.get(tok, tok))
        pw = min(116.0, float(fm.horizontalAdvance(lbl)) + 12.0)
        if x + pw > row.right():
            break
        pill = QRectF(x, row.top(), pw, row.height())
        fill = QColor(col)
        fill.setAlpha(28)
        p.setBrush(fill)
        p.setPen(QPen(col, 1.0))
        p.drawRoundedRect(pill, 5.0, 5.0)
        p.setPen(col)
        p.drawText(
            pill, Qt.AlignmentFlag.AlignCenter, fm.elidedText(lbl, Qt.TextElideMode.ElideRight, max(4, int(pw - 6)))
        )
        x += pw + 4.0


def _paint_point_batch(p: QPainter, points: QPolygonF, color: QColor, diameter: float) -> None:
    if not points.isEmpty():
        p.setPen(QPen(color, diameter, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawPoints(points)


def paint_fixture_minimap(
    p: QPainter,
    box: QRectF,
    fmap: Mapping[str, Any],
    accent: QColor,
    phase: float,
) -> None:
    """Paint embedded TopView fixture footprint mini-map inside an Atmosphere score card."""
    p.setBrush(qcolor("score_map_bg"))
    p.setPen(QPen(qcolor("score_map_border"), 1.0))
    p.drawRoundedRect(box, 7.0, 7.0)

    f_cnt = mono_font(7, bold=True)
    p.setFont(f_cnt)
    cnt = f"{fmap.get('active_count', 0)}/{fmap.get('total_count', 0)}"
    has_footer = box.width() >= float(QFontMetrics(f_cnt).horizontalAdvance(cnt)) + 8.0
    pad_x = min(5.0, box.width() * 0.15)
    inner = box.adjusted(pad_x, 4.0, -pad_x, -13.0 if has_footer else -4.0)

    p.setPen(QPen(qcolor("score_map_grid"), 1.0, Qt.PenStyle.DashLine))
    p.drawLine(QPointF(inner.left(), inner.center().y()), QPointF(inner.right(), inner.center().y()))
    p.drawLine(QPointF(inner.center().x(), inner.top()), QPointF(inner.center().x(), inner.bottom()))

    dots = fmap.get("dots") or ()
    if dots and inner.width() > 2.0 and inner.height() > 2.0:
        extent_raw = fmap.get("extent") or (1.0, 1.0)
        extent = (float(extent_raw[0]), float(extent_raw[1]))
        scale = fit_fixture_thumbnail(inner.width(), inner.height(), extent)
        pts = fixture_thumbnail_cells(
            (
                (
                    inner.width() * 0.5 + (float(dot[0]) - 0.5) * scale,
                    inner.height() * 0.5 + (float(dot[1]) - 0.5) * scale,
                    int(dot[2]),
                )
                for dot in dots
            ),
            1.0,
        )
        peers = QPolygonF([QPointF(float(x), float(y)) for x, y, active in pts if not active])
        selected = QPolygonF([QPointF(float(x), float(y)) for x, y, active in pts if active])
        p.save()
        p.translate(inner.left(), inner.top())
        _paint_point_batch(p, peers, qcolor("score_map_peer"), 1.5)
        if selected.count() <= 16:
            halo = QColor(accent)
            halo.setAlpha(round(92 + 24 * math.sin(phase * 1.4)))
            _paint_point_batch(p, selected, halo, 5.0)
        _paint_point_batch(p, selected, accent, 2.2)
        p.restore()

    p.setPen(qcolor("muted"))
    if has_footer:
        p.drawText(box.adjusted(4.0, 0.0, -4.0, -2.0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, cnt)
    tlbl = str(fmap.get("type_label") or "")
    if tlbl and box.width() >= 68.0:
        p.drawText(
            box.adjusted(5.0, 0.0, -30.0, -2.0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom, tlbl[:6]
        )


def _stacked_regions(
    rect: QRectF,
    top: float,
    fmap: Mapping[str, Any],
    post_ops: Sequence[Mapping[str, Any]],
) -> tuple[QRectF, QRectF | None, QRectF | None]:
    bottom = rect.bottom() - 5.0
    width = rect.width()
    post_rect: QRectF | None = None
    if post_ops and width >= 70.0 and bottom - top >= 58.0:
        post_rect = QRectF(rect.left() + 8.0, bottom - 14.0, width - 16.0, 14.0)
        bottom = post_rect.top() - 3.0
    height = max(1.0, bottom - top)
    map_rect: QRectF | None = None
    if fmap.get("dots") and width >= 18.0 and height >= 36.0:
        map_h = min(46.0, max(22.0, height * 0.40))
        pad = min(7.0, width * 0.10)
        map_rect = QRectF(rect.left() + pad, bottom - map_h, width - 2.0 * pad, map_h)
        height = max(1.0, map_rect.top() - top - 4.0)
    return QRectF(rect.left() + 7.0, top, max(4.0, width - 14.0), height), map_rect, post_rect


def paint_atmosphere_card(
    p: QPainter,
    rect: QRectF,
    score: Mapping[str, Any],
    state: AtmosphereCardRenderState,
) -> AtmosphereCardHitZones:
    """Render complete Rhine-Lab Warm-Ivory choreography score card inside `rect`."""
    if rect.width() < 16.0 or rect.height() < 20.0:
        return AtmosphereCardHitZones()

    source_kind = str(score.get("source_kind") or "recorded_fx")
    pal = _source_palette(source_kind)
    _paint_card_shell(p, rect, pal, source_kind, state.selected, state.hovered, state.phase)

    if rect.height() >= 28.0:
        if rect.width() < 82.0:
            _paint_narrow_header(p, rect, pal["accent"], score)
        else:
            header = QRectF(rect.left() + 8.0, rect.top() + 3.0, rect.width() - 16.0, 20.0)
            _paint_header(p, header, score, pal, state.duration_s, state.unit)

    series = list(score.get("channel_series") or ())
    y_top = min(rect.top() + 25.0, rect.bottom() - 11.0)
    channel_pills: tuple[tuple[QRectF, str], ...] = ()
    if len(series) > 1 and rect.height() >= 86.0 and rect.width() > 112.0:
        pill_box = QRectF(rect.left() + 8.0, y_top, rect.width() - 15.0, 16.0)
        channel_pills = _paint_channel_pills(p, pill_box, series, state.selected_channel)
        y_top += 18.0

    post_ops = list(score.get("post_ops") or ())
    fmap = score.get("fixture_map") or {}
    stage_rect, map_rect, post_rect = _stacked_regions(rect, y_top, fmap, post_ops)

    plot_rect: QRectF | None = None
    if series:
        specs = PlotRenderSpecs(
            phase=state.phase,
            unit=state.unit,
            playhead_u=state.playhead_u,
            hover_u=state.hover_u,
            timing=score.get("timing"),
            time_span=state.time_span,
        )
        plot_rect = paint_value_time_plot(p, stage_rect, series, state.selected_channel, specs)
    elif source_kind == "effect":
        paint_effect_family_stage(
            p, stage_rect, str(score.get("effect_family") or "wave"), int(score.get("effect_variant") or 0), state.phase
        )
    else:
        paint_source_motif_stage(p, stage_rect, source_kind, state.phase)

    paint_post_ops_visuals(p, rect, stage_rect, post_ops, state.phase)
    if map_rect is not None:
        p.save()
        p.setClipRect(map_rect, Qt.ClipOperation.IntersectClip)
        paint_fixture_minimap(p, map_rect, fmap, pal["accent"], state.phase)
        p.restore()
    if post_rect is not None:
        _paint_post_pills(p, post_rect, post_ops)

    return AtmosphereCardHitZones(channel_pills=channel_pills, plot_rect=plot_rect, fixture_rect=map_rect)


def paint_clip_with_atmosphere_blend(
    p: QPainter,
    rect: QRectF,
    score: Mapping[str, Any],
    state: AtmosphereCardRenderState,
    progress: float,
    base_paint_fn: Callable[[], None],
) -> AtmosphereCardHitZones:
    """Cross-fade between compact Programming clip and Atmosphere score card during morph."""
    prog = max(0.0, min(1.0, float(progress)))
    if prog <= 0.01:
        base_paint_fn()
        return AtmosphereCardHitZones()
    if prog < 0.98:
        base_paint_fn()
        p.save()
        p.setOpacity(prog)
        zones = paint_atmosphere_card(p, rect, score, state)
        p.restore()
        return zones
    return paint_atmosphere_card(p, rect, score, state)


def format_score_tooltip(score: Mapping[str, Any], unit: str = "percent") -> str:
    """Build multi-line hover tooltip summarizing score provenance, curves, post-ops & fixtures."""
    lines = [f"[{score.get('source_label', '')}] {format_score_headline(score, unit)}"]
    series = list(score.get("channel_series") or ())
    if series:
        for s in series[:4]:
            uk = str(s.get("unit_kind", "dmx"))
            rs = float(s.get("raw_scale", 255.0))
            orig = "控件原始轨迹" if s.get("origin") == "control_trajectory" else "DMX 输出采样"
            samples = s.get("samples") or (0.0,)
            sv = format_score_value(float(samples[0]), s.get("start_dmx"), unit, unit_kind=uk, raw_scale=rs)
            ev = format_score_value(float(samples[-1]), s.get("end_dmx"), unit, unit_kind=uk, raw_scale=rs)
            lines.append(f"· {s['label']} ({orig}): {sv} → {ev}")
        if len(series) > 4:
            lines.append(f"… 另有 {len(series) - 4} 路通道")
    else:
        lines.append("无独立通道曲线采样（按事件/预设驱动）")
    ops = [str(op.get("label")) for op in (score.get("post_ops") or ()) if op.get("label")]
    if ops:
        lines.append("后处理: " + " | ".join(ops))
    fmap = score.get("fixture_map") or {}
    if fmap.get("total_count"):
        lines.append(f"同类设备: {fmap.get('active_count', 0)} / {fmap['total_count']}")
    return "\n".join(lines)


__all__ = [
    "AtmosphereCardHitZones",
    "AtmosphereCardRenderState",
    "format_score_tooltip",
    "paint_atmosphere_card",
    "paint_clip_with_atmosphere_blend",
    "paint_fixture_minimap",
]
