"""Warm-Ivory HiDPI QPainter thumbnail card renderer for `Scene3DLibraryPanel`.

ZERO hardcoded `#RRGGBB` literals — all colors resolve through `ui/theme/painting.py`.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

from wubaiji.ui.theme.icons import load_tabler_pixmap
from wubaiji.ui.theme.painting import qcolor, ui_font

from .catalog import AuxiliaryComponentCard, Scene3DDeviceCard

_DEVICE_CARD_CACHE: dict[tuple[str, str, str, int], QPixmap] = {}
_COMP_CARD_CACHE: dict[tuple[str, int], QPixmap] = {}


def _paint_status_badge(painter: QPainter, size: int, text: str, bg_token: str) -> None:
    if not text:
        return
    font = ui_font(max(7.5, size * 0.095), bold=True)
    painter.setFont(font)
    fm = painter.fontMetrics()
    w = float(fm.horizontalAdvance(text) + 10)
    h = float(fm.height() + 3)
    rect = QRectF(float(size) - w - 5.0, 5.0, w, h)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(qcolor(bg_token, 224))
    painter.drawRoundedRect(rect, h * 0.5, h * 0.5)
    painter.setPen(qcolor("glass_top"))
    painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


def build_device_card_pixmap(card: Scene3DDeviceCard, size: int = 84) -> QPixmap:
    """Render a rounded Warm-Ivory device thumbnail card with verified PNG or crisp vector glyph."""
    key = (card.thumbnail_path, card.icon_name, card.status_badge, int(size))
    cached = _DEVICE_CARD_CACHE.get(key)
    if cached is not None:
        return cached

    side = max(44, int(size))
    pix = QPixmap(side, side)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

    frame = QRectF(0.5, 0.5, float(side) - 1.0, float(side) - 1.0)
    radius = max(5.0, side * 0.09)
    path = QPainterPath()
    path.addRoundedRect(frame, radius, radius)

    src_pix = QPixmap(card.thumbnail_path) if card.thumbnail_path else QPixmap()
    if not src_pix.isNull():
        painter.fillPath(path, qcolor("surface_elevated"))
        painter.save()
        painter.setClipPath(path)
        painter.drawPixmap(frame.toRect(), src_pix)
        painter.restore()
    else:
        grad = QLinearGradient(0.0, 0.0, 0.0, float(side))
        grad.setColorAt(0.0, qcolor("surface_elevated"))
        grad.setColorAt(1.0, qcolor("panel"))
        painter.fillPath(path, grad)
        glyph_side = max(20, int(side * 0.44))
        glyph = load_tabler_pixmap(card.icon_name, size=glyph_side, color=qcolor("muted").name())
        if not glyph.isNull():
            gx = (side - glyph_side) // 2
            gy = int(side * 0.28)
            painter.drawPixmap(gx, gy, glyph_side, glyph_side, glyph)

    badge_token = {
        "实景": "status_ok",
        "演示": "status_info",
        "工程": "accent",
    }.get(card.status_badge, "muted")
    _paint_status_badge(painter, side, card.status_badge, badge_token)

    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(qcolor("pill_border"), 1.0))
    painter.drawPath(path)
    painter.end()

    _DEVICE_CARD_CACHE[key] = pix
    return pix


def build_device_card_icon(card: Scene3DDeviceCard, size: int = 84) -> QIcon:
    pix = build_device_card_pixmap(card, size=size)
    icon = QIcon(pix)
    icon.addPixmap(pix, QIcon.Mode.Selected)
    return icon


def build_component_card_pixmap(spec: AuxiliaryComponentCard, size: int = 84) -> QPixmap:
    """Render a Warm-Ivory frosted card for one of the 11 Depence R4 auxiliary components."""
    key = (spec.key, int(size))
    cached = _COMP_CARD_CACHE.get(key)
    if cached is not None:
        return cached

    side = max(44, int(size))
    pix = QPixmap(side, side)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    frame = QRectF(0.5, 0.5, float(side) - 1.0, float(side) - 1.0)
    radius = max(5.0, side * 0.10)
    path = QPainterPath()
    path.addRoundedRect(frame, radius, radius)

    grad = QLinearGradient(0.0, 0.0, 0.0, float(side))
    grad.setColorAt(0.0, qcolor("surface_elevated"))
    grad.setColorAt(1.0, qcolor("surface_glass_bot"))
    painter.fillPath(path, grad)

    accent = qcolor(spec.accent_token)
    disc_r = side * 0.27
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(qcolor(spec.accent_token, 32))
    painter.drawEllipse(QRectF(side * 0.5 - disc_r, side * 0.52 - disc_r, disc_r * 2.0, disc_r * 2.0))

    glyph_side = max(20, int(side * 0.40))
    glyph = load_tabler_pixmap(spec.icon_name, size=glyph_side, color=accent.name())
    if not glyph.isNull():
        gx = (side - glyph_side) // 2
        gy = int(side * 0.52 - glyph_side * 0.5)
        painter.drawPixmap(gx, gy, glyph_side, glyph_side, glyph)

    _paint_status_badge(painter, side, spec.badge, spec.accent_token)

    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(qcolor("pill_border"), 1.0))
    painter.drawPath(path)
    painter.setPen(QPen(qcolor("rim_top", 200), 1.0))
    painter.drawLine(int(side * 0.12), 2, int(side * 0.88), 2)
    painter.end()

    _COMP_CARD_CACHE[key] = pix
    return pix


def build_component_card_icon(spec: AuxiliaryComponentCard, size: int = 84) -> QIcon:
    pix = build_component_card_pixmap(spec, size=size)
    icon = QIcon(pix)
    icon.addPixmap(pix, QIcon.Mode.Selected)
    return icon


__all__ = [
    "build_component_card_icon",
    "build_component_card_pixmap",
    "build_device_card_icon",
    "build_device_card_pixmap",
]
