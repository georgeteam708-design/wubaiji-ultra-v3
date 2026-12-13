"""Paint the stage command sheet. The host owns geometry, focus, and input."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QIcon, QLinearGradient, QPainter, QPainterPath, QPen

from wubaiji.ui.theme.painting import chamfer_path, mono_font, qcolor, ui_font
from wubaiji.ui.theme.tokens import BRAND_ORANGE

from ._world_hud import _plate
from ._world_hud_icons import paint_hud_icon

_LEFT = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
_HINTS = QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform


def paint_body(p: QPainter, rect: QRectF) -> None:
    """Keep the command sheet on the same surface as the HUD strip."""
    p.save()
    p.setRenderHints(_HINTS)
    _plate(p, rect)
    p.restore()


def _stroke(p: QPainter, ink: str, width: float, *points: tuple[float, float]) -> None:
    path = QPainterPath(QPointF(*points[0]))
    for x, y in points[1:]:
        path.lineTo(x, y)
    pen = QPen(qcolor(ink), width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    p.strokePath(path, pen)


def _caption(p: QPainter, rect: QRectF, label: str, ink: str) -> None:
    if rect.width() > 0:
        shown = p.fontMetrics().elidedText(label, Qt.TextElideMode.ElideRight, int(rect.width()))
        p.setPen(qcolor(ink))
        p.drawText(rect, _LEFT, shown)


def paint_header(p: QPainter, rect: QRectF, title: str, symbol: str, *, back: bool = False, shift: float = 0.0) -> None:
    """Reserve a 40 px square at each end for the host's back and close controls."""
    p.save()
    p.setRenderHints(_HINTS)
    p.setClipRect(rect, Qt.ClipOperation.IntersectClip)
    band = rect.adjusted(1, 1, -1, 0)
    wash = QLinearGradient(band.topLeft(), band.topRight())
    wash.setColorAt(0, qcolor("selected_soft", 148))
    wash.setColorAt(0.55, qcolor("glass_rim", 90))
    wash.setColorAt(1, qcolor("glass_top", 45))
    p.fillPath(chamfer_path(band, 8), wash)
    p.fillRect(QRectF(rect.left() + 9, rect.bottom() - 1, rect.width() - 18, 1), qcolor("border", 135))
    p.fillRect(QRectF(rect.left() + 9, rect.bottom() - 2, 24 + abs(shift) * 3, 2), qcolor(BRAND_ORANGE))
    left, cy, right = rect.left() + 20, rect.center().y(), rect.right() - 20
    if back:
        _stroke(p, "accent", 2.3, (left + 3, cy - 6), (left - 3, cy), (left + 3, cy + 6))
    elif symbol:
        paint_hud_icon(p, symbol, QRectF(left - 13, cy - 13, 26, 26), active=True)
    p.setFont(ui_font(11, bold=True))
    _caption(p, rect.adjusted(40 + shift, 0, -42, 0), title, "ink")
    for dy in (-5, 5):
        _stroke(p, "muted_selected", 1.8, (right - 5, cy - dy), (right + 5, cy + dy))
    p.restore()


def _row_face(p: QPainter, rect: QRectF, checked: bool, hot: float, focused: bool, pressed: bool) -> None:
    if not (checked or hot or focused or pressed):
        return
    area = rect.adjusted(1, 1, -1, -1)
    path = chamfer_path(area, 6)
    if checked:
        wash = QLinearGradient(area.topLeft(), area.topRight())
        wash.setColorAt(0, qcolor("selected_strong", 155))
        wash.setColorAt(1, qcolor("selected_soft", 105))
        p.fillPath(path, wash)
        p.fillRect(QRectF(area.left() + 2, area.center().y() - 9, 3, 18), qcolor("accent"))
    if focused or hot:
        p.fillPath(path, qcolor(BRAND_ORANGE, max(14 if focused else 0, round(38 * hot))))
    if pressed:
        p.fillPath(path, qcolor("accent", 40))


def _symbol(p: QPainter, icon: QIcon | str | None, x: float, cy: float, active: bool) -> None:
    if isinstance(icon, str) and icon:
        paint_hud_icon(p, icon, QRectF(x - 12, cy - 12, 24, 24), active)
    elif isinstance(icon, QIcon) and not icon.isNull():
        icon.paint(p, QRectF(x - 10, cy - 10, 20, 20).toRect())
    else:
        p.save()
        p.translate(x, cy)
        p.rotate(45)
        p.fillRect(QRectF(-4, -4, 8, 8), qcolor("accent" if active else "muted_selected"))
        p.fillRect(QRectF(-2, -2, 4, 4), qcolor("archive_amber" if active else "glass_top"))
        p.restore()


def _toggle(p: QPainter, x: float, cy: float, on: bool) -> None:
    path = chamfer_path(QRectF(x - 8, cy - 8, 16, 16), 4)
    if on:
        p.fillPath(path, qcolor("accent"))
        _stroke(p, "glass_top", 2, (x - 4, cy), (x - 1, cy + 3), (x + 4, cy - 3))
    else:
        p.strokePath(path, QPen(qcolor("muted", 195), 1.3))


def _live_indicator(p: QPainter, right: float, cy: float, on: bool, radio: bool) -> float:
    p.save()
    ink = qcolor("accent" if on else "muted")
    p.setPen(Qt.PenStyle.NoPen)
    if radio:
        center = QPointF(right - 8, cy)
        p.setPen(QPen(ink, 1.6))
        p.drawEllipse(center, 7.5, 7.5)
        if on:
            p.setBrush(ink)
            p.drawEllipse(center, 3.2, 3.2)
    else:
        p.setBrush(ink)
        p.drawRoundedRect(QRectF(right - 30, cy - 8, 30, 16), 8, 8)
        p.setBrush(qcolor("glass_top"))
        p.drawEllipse(QPointF(right - (8 if on else 22), cy), 5.5, 5.5)
        p.setPen(qcolor("muted_selected"))
        p.setFont(ui_font(9, bold=True))
        p.drawText(QRectF(right - 54, cy - 11, 20, 22), Qt.AlignmentFlag.AlignCenter, "开" if on else "关")
    p.restore()
    return right - (25 if radio else 58)


def _shortcut(p: QPainter, rect: QRectF, hint: str, label: str) -> QRectF:
    """Keep the whole command name before adding a secondary key cap."""
    available = rect.width() - p.fontMetrics().horizontalAdvance(label) - 10
    p.save()
    p.setFont(mono_font(9, bold=True))
    width = max(23, p.fontMetrics().horizontalAdvance(hint) + 12)
    if width <= available:
        box = QRectF(rect.right() - width, rect.center().y() - 10, width, 20)
        p.fillPath(chamfer_path(box, 4), qcolor("muted", 22))
        p.setPen(qcolor("muted_selected"))
        p.drawText(box, Qt.AlignmentFlag.AlignCenter, hint)
        rect = rect.adjusted(0, 0, -width - 10, 0)
    p.restore()
    return rect


def paint_row(
    p: QPainter,
    rect: QRectF,
    label: str,
    *,
    icon: QIcon | str | None = None,
    hint: str = "",
    branch: bool = False,
    checkable: bool = False,
    checked: bool = False,
    radio: bool | None = None,
    hot: float = 0.0,
    focused: bool = False,
    pressed: bool = False,
    enabled: bool = True,
) -> None:
    p.save()
    p.setRenderHints(_HINTS)
    p.setClipRect(rect, Qt.ClipOperation.IntersectClip)
    if not enabled:
        p.setOpacity(p.opacity() * 0.55)
        hot, pressed, focused = 0.0, False, False
    _row_face(p, rect, checked, hot, focused, pressed)
    if pressed:
        p.translate(0, 1)
    cy = rect.center().y()
    _symbol(p, icon, rect.left() + 21, cy, checked or focused)
    right = rect.right() - 11
    if branch:
        _stroke(p, "accent" if focused else "muted", 2, (right - 6, cy - 5), (right - 1, cy), (right - 6, cy + 5))
        right -= 16
    if radio is not None:
        right = _live_indicator(p, right, cy, checked, radio)
    elif checkable or checked:
        _toggle(p, right - 8, cy, checked)
        right -= 25
    caption = rect.adjusted(40, 0, right - rect.right(), 0)
    p.setFont(ui_font(9.5 if rect.width() < 230 else 10, bold=checked or focused))
    if hint:
        caption = _shortcut(p, caption, hint, label)
    _caption(p, caption, label, "ink")
    p.restore()
