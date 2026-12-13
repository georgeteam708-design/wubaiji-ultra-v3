"""Miniatures for the world builder, drawn on a shared 40-unit grid."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QPixmapCache, QPolygonF

from wubaiji.ui.theme.painting import qcolor


def _points(*points: tuple[int, int]) -> QPolygonF:
    return QPolygonF([QPointF(x, y) for x, y in points])


def _face(p: QPainter, color: str, *points: tuple[int, int]) -> None:
    p.setBrush(qcolor(color))
    p.drawPolygon(_points(*points))


def _beam(p: QPainter, color: str, *points: tuple[int, int]) -> None:
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    gradient = QLinearGradient(QPointF(*points[0]), QPointF(*points[1]))
    gradient.setColorAt(0, qcolor(color))
    gradient.setColorAt(1, qcolor(color, 65))
    p.setBrush(gradient)
    p.drawPolygon(_points(*points))
    p.restore()


def _projector(p: QPainter) -> None:
    _beam(p, "warm_amber", (23, 18), (39, 5), (39, 35), (23, 26))
    _face(p, "archive_crease_ao", (2, 12), (15, 17), (15, 32), (2, 27))
    _face(p, "surface", (2, 12), (14, 7), (28, 12), (15, 17))
    _face(p, "archive_frosted_side", (15, 17), (28, 12), (28, 27), (15, 32))
    p.drawLine(5, 18, 11, 20)
    p.drawLine(5, 22, 11, 24)
    p.setBrush(qcolor("rhine_amber"))
    p.drawEllipse(QRectF(18, 16, 10, 12))
    p.setBrush(qcolor("muted_selected"))
    p.drawEllipse(QRectF(21, 16, 9, 12))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(qcolor("glass_top"))
    p.drawEllipse(QPointF(26, 20), 1.5, 2)


def _wall(p: QPainter) -> None:
    p.drawLine(8, 25, 8, 32)
    p.drawLine(29, 26, 29, 36)
    p.drawLine(4, 32, 12, 32)
    p.drawLine(24, 36, 34, 36)
    _face(p, "ink", (3, 10), (34, 3), (37, 5), (37, 30), (34, 32), (3, 27))
    _face(p, "muted", (3, 10), (34, 3), (34, 32), (3, 27))
    _face(p, "rhine_amber", (3, 18), (12, 18), (12, 28), (3, 27))
    p.setBrush(qcolor("archive_amber"))
    p.drawPolygon(_points((12, 8), (22, 6), (22, 18), (12, 18)))
    p.drawLine(22, 18, 22, 30)
    p.drawLine(22, 18, 34, 18)
    p.setPen(QPen(qcolor("glass_top", 210), 1.7))
    p.drawLine(25, 13, 30, 8)
    p.drawLine(29, 14, 31, 12)


def _waterscreen(p: QPainter) -> None:
    gradient = QLinearGradient(20, 7, 20, 31)
    gradient.setColorAt(0, qcolor("archive_amber"))
    gradient.setColorAt(1, qcolor("accent"))
    p.setBrush(gradient)
    p.drawChord(QRectF(2, 7, 36, 42), 0, 180 * 16)
    p.save()
    p.setPen(QPen(qcolor("glass_top"), 1.8))
    for x, y in ((6, 21), (11, 14), (20, 10), (29, 14), (34, 21)):
        p.drawLine(20, 28, x, y)
    p.restore()
    p.setBrush(qcolor("archive_amber"))
    p.drawRoundedRect(QRectF(14, 26, 12, 5), 1, 1)
    p.drawLine(10, 35, 30, 35)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(qcolor("rhine_amber"))
    for x, y in ((6, 9), (14, 4), (32, 6)):
        p.drawEllipse(QPointF(x, y), 1.5, 1.5)


def _fill(p: QPainter) -> None:
    _beam(p, "warm_amber", (18, 22), (24, 37), (39, 32), (28, 13))
    p.drawLine(10, 25, 10, 35)
    p.drawLine(3, 35, 17, 35)
    p.drawPolyline(_points((3, 16), (3, 25), (14, 25), (14, 17)))
    _face(p, "muted", (4, 11), (13, 2), (26, 11), (15, 23))
    p.drawLine(7, 14, 16, 5)
    p.setBrush(qcolor("surface"))
    p.drawEllipse(QPointF(13, 14), 2.6, 2.6)
    p.translate(22, 17)
    p.rotate(45)
    p.setBrush(qcolor("archive_amber"))
    p.drawEllipse(QRectF(-4, -10, 8, 20))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(qcolor("glass_top"))
    p.drawEllipse(QRectF(-2, -6, 4, 12))


def _model(p: QPainter) -> None:
    _face(p, "archive_frosted_side", (3, 12), (18, 20), (18, 37), (3, 29))
    _face(p, "border_hover", (18, 20), (33, 12), (33, 29), (18, 37))
    _face(p, "surface", (3, 12), (18, 4), (33, 12), (18, 20))
    p.drawLine(10, 8, 25, 16)
    _face(p, "rhine_amber", (27, 2), (34, 2), (34, 11), (38, 11), (31, 20), (23, 11), (27, 11))


def _cottage(p: QPainter, x: int, y: int, scale: float) -> None:
    p.save()
    p.translate(x, y)
    p.scale(scale, scale)
    _face(p, "archive_paper", (2, 11), (10, 1), (19, 11), (19, 23), (2, 23))
    _face(p, "archive_line", (19, 11), (26, 8), (26, 20), (19, 23))
    _face(p, "rhine_amber", (10, 1), (18, 0), (28, 9), (19, 12))
    p.drawLine(0, 13, 10, 1)
    p.setBrush(qcolor("archive_amber_text"))
    p.drawRect(8, 15, 5, 8)
    p.setBrush(qcolor("archive_amber"))
    p.drawEllipse(QPointF(10, 9), 2, 2)
    p.restore()


def _pine(p: QPainter, x: int, y: int, scale: float) -> None:
    p.save()
    p.translate(x, y)
    p.scale(scale, scale)
    p.setBrush(qcolor("archive_amber_text"))
    p.drawRect(7, 16, 3, 10)
    _face(p, "accent", (8, 0), (15, 10), (12, 10), (17, 20), (0, 20), (5, 10), (2, 10))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(qcolor("archive_amber"))
    p.drawPolygon(_points((8, 3), (8, 18), (3, 18), (7, 9), (5, 9)))
    p.restore()


def _terrain_tool(p: QPainter, key: str) -> None:
    if key == "erase":
        p.setBrush(qcolor("selected_strong"))
        p.drawPolygon(_points((3, 24), (22, 4), (36, 17), (20, 33), (12, 33)))
        _face(p, "archive_paper", (3, 24), (11, 16), (25, 28), (20, 33), (12, 33))
        p.drawLine(11, 33, 37, 33)
        p.drawLine(30, 29, 33, 29)
        return

    water = key in ("water", "bridge")
    _face(p, "muted" if water else "border_hover", (2, 24), (20, 15), (38, 24), (38, 29), (20, 38), (2, 29))
    p.drawLine(20, 32, 20, 38)
    p.setBrush(qcolor("archive_crease_ao" if water else "selected_soft"))
    p.drawPolygon(_points((2, 24), (20, 14), (38, 24), (20, 33)))
    if key == "land":
        _face(p, "archive_amber_text", (5, 15), (33, 14), (33, 19), (18, 26), (5, 19))
        p.setBrush(qcolor("archive_amber"))
        p.drawPolygon(_points((5, 15), (20, 7), (33, 14), (18, 22)))
        p.drawLine(18, 22, 18, 26)
        _face(p, "accent", (18, 15), (12, 12), (10, 7), (16, 8), (18, 12), (21, 4), (28, 2), (25, 10))
    elif key == "water":
        p.setBrush(qcolor("rhine_amber"))
        drop = QPainterPath(QPointF(20, 2))
        drop.cubicTo(46, 32, -6, 32, 20, 2)
        p.drawPath(drop)
        p.setPen(QPen(qcolor("surface"), 1.8))
        p.drawLine(16, 15, 18, 11)
        p.drawArc(QRectF(9, 18, 22, 10), 185 * 16, 170 * 16)
    elif key == "house":
        _cottage(p, 6, 5, 1.0)
    elif key == "village":
        _cottage(p, 10, 2, 0.7)
        _cottage(p, 1, 12, 0.64)
        _cottage(p, 17, 13, 0.72)
    elif key == "bridge":
        _face(p, "archive_amber", (2, 22), (7, 16), (17, 13), (25, 14), (36, 19), (36, 24), (23, 19), (15, 19), (2, 27))
        for x, y in ((3, 21), (12, 15), (23, 14), (35, 19)):
            p.drawLine(x, y, x, y - 6)
        p.drawPolyline(_points((3, 15), (12, 9), (23, 8), (35, 13)))
    elif key == "tree":
        _pine(p, 20, 5, 0.84)
        _pine(p, 5, 2, 1.1)


def _category(p: QPainter, key: str) -> None:
    """Simple, high-contrast silhouettes for the 18px tabs."""
    if key == "stage":
        p.drawPolyline(_points((3, 25), (20, 34), (37, 25)))
        _face(p, "rhine_amber", (3, 15), (20, 6), (37, 15), (20, 24))
    elif key == "terrain":
        _face(p, "accent", (2, 32), (16, 6), (30, 32))
        _face(p, "archive_paper", (18, 32), (29, 14), (38, 32))
    else:
        p.setBrush(qcolor("archive_amber"))
        p.drawEllipse(QPointF(20, 14), 10, 10)
        p.drawPolyline(_points((5, 14), (5, 27), (35, 27), (35, 14)))
        p.drawLine(20, 27, 20, 35)
        p.drawLine(10, 35, 30, 35)


def _draw(p: QPainter, key: str, active: bool) -> None:
    small = key in ("stage", "terrain", "devices")
    width = 3.0 if small else 1.65
    ink = qcolor("ink" if active else "muted_selected")
    p.setPen(QPen(ink, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    if key.startswith("brush:"):
        _terrain_tool(p, key.removeprefix("brush:"))
    elif key == "projector":
        _projector(p)
    elif key == "wall":
        _wall(p)
    elif key == "waterscreen_arc":
        _waterscreen(p)
    elif key == "fill":
        _fill(p)
    elif key == "scene_model":
        _model(p)
    else:
        _category(p, key)


def paint_tool_icon(p: QPainter, key: str, rect: QRectF, active: bool = False) -> None:
    """Center a miniature in logical coordinates. Share Qt's bounded cache across palettes."""
    side = min(rect.width(), rect.height())
    if side <= 0:
        return
    if key.startswith("fixture:"):
        key = "devices"
    pixels = max(1, round(side * p.device().devicePixelRatioF()))
    cache_key = f"wubaiji.world.{key}.{pixels}.{int(active)}"
    pixmap = QPixmap()
    if not QPixmapCache.find(cache_key, pixmap):
        pixmap = QPixmap(pixels, pixels)
        pixmap.fill(Qt.GlobalColor.transparent)
        with QPainter(pixmap) as icon:
            icon.setRenderHint(QPainter.RenderHint.Antialiasing)
            icon.scale(pixels / 40, pixels / 40)
            _draw(icon, key, active)
        QPixmapCache.insert(cache_key, pixmap)
    target = QRectF(0, 0, side, side)
    target.moveCenter(rect.center())
    p.drawPixmap(target, pixmap, QRectF(pixmap.rect()))


def device_miniature(source: QPixmap) -> QPixmap:
    """Map the library preview and its status badge to ink and ivory in this shelf only."""
    cache_key = f"wubaiji.world.device.{source.cacheKey()}"
    result = QPixmap()
    if source.isNull() or QPixmapCache.find(cache_key, result):
        return result
    result = QPixmap(source.size())
    result.fill(Qt.GlobalColor.transparent)
    with QPainter(result) as painter:
        painter.drawImage(0, 0, source.toImage().convertToFormat(QImage.Format.Format_Grayscale8))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Multiply)
        painter.fillRect(result.rect(), qcolor("selected_soft"))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)
        painter.fillRect(result.rect(), qcolor("ink"))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        painter.drawPixmap(0, 0, source)
    QPixmapCache.insert(cache_key, result)
    return result
