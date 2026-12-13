"""Shared Warm-Ivory / Rhine Lab QPainter primitives driven exclusively by `tokens.py`.

All 2D drawing canvases (`topview`, `spatial`, `route`, `matrix`, `audio_mod_draw`,
`clip_studio`, `modifier`, and reusable `ui/widgets/*`) use these helpers so ZERO
hardcoded `#RRGGBB` literals appear outside `ui/theme/tokens.py`.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen

from .fonts import current_brand_face, preferred_families
from .tokens import (
    BRAND_BODY_WEIGHT,
    BRAND_BUNDLED_FAMILIES,
    BRAND_TITLE_WEIGHT,
    CANVAS_PAPER_TOKENS,
    MODIFIER_CANVAS_TOKENS,
    MONO_FONT_FAMILIES,
    RHINE_CHAMFER_PX,
    UI_FONT_FAMILIES,
    get_theme_color,
)


def qcolor(key: str, alpha: int = 255, *, variant: str = "warm_ivory") -> QColor:
    """Resolve a semantic token key (from `tokens.py`) to a `QColor` with clamped alpha."""
    raw = get_theme_color(key, variant=variant)
    col = QColor(raw)
    if alpha < 255:
        col.setAlpha(max(0, min(255, int(alpha))))
    return col


def _stack_font(families: tuple[str, ...], weight: QFont.Weight | None) -> QFont:
    font = QFont()
    face = current_brand_face()
    if face is not None:
        families = preferred_families(families, face.family)
    # QFont() inherits the verified style and native weight from the app.
    # A second weight request can silently switch to another family member.
    if face and face.bundled and face.family in BRAND_BUNDLED_FAMILIES:
        font.setWeight(QFont.Weight(BRAND_TITLE_WEIGHT if weight and weight > BRAND_BODY_WEIGHT else BRAND_BODY_WEIGHT))
    elif weight is not None and not (face and face.is_brand):
        font.setWeight(weight)
    font.setFamilies(list(families))
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    return font


def mono_font(point_size: int = 9, *, bold: bool = False) -> QFont:
    """Create a crisp tabular monospace-first font for numeric / 16-bit readouts."""
    font = _stack_font(MONO_FONT_FAMILIES, QFont.Weight.Bold if bold else QFont.Weight.Normal)
    font.setPointSize(max(6, int(point_size)))
    return font


def ui_font(point_size: float = 9.0, *, bold: bool = False, weight: QFont.Weight | None = None) -> QFont:
    """Create a brand-stack UI font using `UI_FONT_FAMILIES` with antialiasing."""
    if weight is None and bold:
        weight = QFont.Weight.Bold
    font = _stack_font(UI_FONT_FAMILIES, weight)
    if point_size > 0.0:
        font.setPointSizeF(float(point_size))
    return font


def chamfer_path(rect: QRectF, chamfer: float = float(RHINE_CHAMFER_PX)) -> QPainterPath:
    """Build an 8-vertex chamfered octagon path (Rhine Lab dossier geometry)."""
    c = max(0.0, min(float(chamfer), rect.width() * 0.45, rect.height() * 0.45))
    x0, y0, x1, y1 = rect.left(), rect.top(), rect.right(), rect.bottom()
    path = QPainterPath()
    path.moveTo(x0 + c, y0)
    path.lineTo(x1 - c, y0)
    path.lineTo(x1, y0 + c)
    path.lineTo(x1, y1 - c)
    path.lineTo(x1 - c, y1)
    path.lineTo(x0 + c, y1)
    path.lineTo(x0, y1 - c)
    path.lineTo(x0, y0 + c)
    path.closeSubpath()
    return path


def paint_canvas_bed(
    painter: QPainter,
    rect: QRectF,
    *,
    style: str = "paper",
    top_rim: bool = True,
) -> None:
    """Paint the canonical v2.0.0 Warm-Ivory 2D drawing canvas bed.

    Styles:
    - `"paper"` (default): vertical gradient `#E5DFD4 -> #D8D0C2` + subtle top rim
    - `"topview"`: `#DFD8CC` CAD parchment bed
    - `"oarsmen"`: `#DFD8CB` full-bleed warm stone stage bed
    - `"cream"` / `"route"` / `"matrix"`: `#FCF9F4` pure cream-ivory bed
    - `"modifier"`: `#EFEAE1` node graph paper bed
    - `"clip_studio"`: `#E2D9CA` warm dossier bed
    - `"monitor"`: `#EAE3D7` DMX monitor / histogram bed
    """
    painter.save()
    norm = str(style or "paper").strip().lower()
    if norm == "paper":
        grad = QLinearGradient(rect.left(), rect.top(), rect.left(), rect.bottom())
        grad.setColorAt(0.0, QColor(CANVAS_PAPER_TOKENS["bg_top"]))
        grad.setColorAt(1.0, QColor(CANVAS_PAPER_TOKENS["bg_bottom"]))
        painter.fillRect(rect, grad)
    else:
        flat_hex = {
            "topview": CANVAS_PAPER_TOKENS["bed_topview"],
            "oarsmen": CANVAS_PAPER_TOKENS["bed_oarsmen"],
            "cream": CANVAS_PAPER_TOKENS["bed_route"],
            "route": CANVAS_PAPER_TOKENS["bed_route"],
            "matrix": CANVAS_PAPER_TOKENS["bed_matrix"],
            "clip_studio": CANVAS_PAPER_TOKENS["bed_clip_studio"],
            "monitor": CANVAS_PAPER_TOKENS["bed_monitor"],
            "modifier": MODIFIER_CANVAS_TOKENS["graph_bg"],
        }.get(norm, CANVAS_PAPER_TOKENS["bg"])
        painter.fillRect(rect, QColor(flat_hex))

    if top_rim and rect.height() >= 2.0:
        rim = QColor(CANVAS_PAPER_TOKENS["rim_highlight"])
        rim.setAlpha(65)
        painter.setPen(QPen(rim, 1.0))
        painter.drawLine(QPointF(rect.left(), rect.top() + 0.5), QPointF(rect.right(), rect.top() + 0.5))
    painter.restore()


def paint_floating_pill(
    painter: QPainter,
    rect: QRectF,
    *,
    radius: float = 16.0,
    fill_alpha: int = 239,
) -> None:
    """Paint a v2 Warm-Ivory floating pill overlay with soft shadow and crisp warm border."""
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    r = max(2.0, min(float(radius), rect.height() * 0.5, rect.width() * 0.5))

    shadow_col = QColor(CANVAS_PAPER_TOKENS["shadow_soft"])
    shadow_col.setAlpha(28)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(shadow_col)
    painter.drawRoundedRect(rect.translated(0.0, 2.0), r, r)

    fill_col = QColor(CANVAS_PAPER_TOKENS["pill_bg"])
    fill_col.setAlpha(max(0, min(255, int(fill_alpha))))
    border_col = QColor(CANVAS_PAPER_TOKENS["pill_border"])
    painter.setPen(QPen(border_col, 1.0))
    painter.setBrush(fill_col)
    painter.drawRoundedRect(rect, r, r)
    painter.restore()


def paint_grid_lines(
    painter: QPainter,
    rect: QRectF,
    *,
    subdivisions: int = 4,
    center_cross: bool = True,
    minor_color: str = "lane_grid",
    major_color: str = "lane_major",
) -> None:
    """Paint subtle Warm-Ivory architectural grid lines inside a plot or pad area."""
    painter.save()
    n = max(2, int(subdivisions))
    minor_col = qcolor(minor_color, 165)
    major_col = qcolor(major_color, 215)
    painter.setPen(minor_col)
    for i in range(1, n):
        t = i / n
        if center_cross and i * 2 == n:
            continue
        x = rect.left() + rect.width() * t
        y = rect.top() + rect.height() * t
        painter.drawLine(QPointF(x, rect.top()), QPointF(x, rect.bottom()))
        painter.drawLine(QPointF(rect.left(), y), QPointF(rect.right(), y))
    if center_cross:
        painter.setPen(major_col)
        cx = rect.center().x()
        cy = rect.center().y()
        painter.drawLine(QPointF(cx, rect.top()), QPointF(cx, rect.bottom()))
        painter.drawLine(QPointF(rect.left(), cy), QPointF(rect.right(), cy))
    painter.restore()


__all__ = [
    "chamfer_path",
    "mono_font",
    "paint_canvas_bed",
    "paint_floating_pill",
    "paint_grid_lines",
    "qcolor",
    "ui_font",
]
