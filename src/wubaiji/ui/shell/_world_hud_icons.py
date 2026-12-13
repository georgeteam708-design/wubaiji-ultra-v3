"""Original stage HUD emblems on a 32-unit grid, shared through Qt's bounded pixmap cache."""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPen, QPixmap, QPixmapCache, QPolygonF, QRadialGradient

from wubaiji.ui.theme.painting import qcolor


def _face(p: QPainter, color: str, *points: tuple[int, int]) -> None:
    p.setBrush(qcolor(color))
    p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))


def _disc(p: QPainter, x: int, y: int, radius: float, color: str) -> None:
    p.setBrush(qcolor(color))
    p.drawEllipse(QPointF(x, y), radius, radius)


def _planet(p: QPainter, brass: str) -> None:
    p.translate(16, 16)
    p.rotate(-27)
    orbit = QRectF(-15, -4, 30, 8)
    p.drawArc(orbit, 0, 180 * 16)
    globe = QRadialGradient(QPointF(-3, -6), 16)
    globe.setColorAt(0, qcolor("selected_strong"))
    globe.setColorAt(0.4, qcolor("rhine_amber"))
    globe.setColorAt(0.72, qcolor("accent"))
    globe.setColorAt(1, qcolor("ink"))
    p.setBrush(globe)
    p.drawEllipse(QPointF(0, 0), 10.5, 10.5)
    p.setPen(Qt.PenStyle.NoPen)
    _disc(p, -3, -6, 1.7, "glass_top")
    p.setPen(QPen(qcolor(brass), 2.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    p.drawArc(orbit, 0, -180 * 16)


def _camera(p: QPainter) -> None:
    _face(
        p,
        "archive_frosted_side",
        (2, 11),
        (5, 8),
        (9, 8),
        (12, 4),
        (20, 4),
        (23, 8),
        (27, 8),
        (30, 11),
        (30, 24),
        (27, 27),
        (5, 27),
        (2, 24),
    )
    _disc(p, 16, 17, 7, "ink")
    p.setPen(Qt.PenStyle.NoPen)
    _disc(p, 17, 18, 4, "rhine_amber")
    _disc(p, 17, 17, 2.5, "accent_pressed")
    _disc(p, 14, 15, 2, "glass_top")
    _disc(p, 26, 12, 1.5, "accent")


def _folder(p: QPainter, brass: str) -> None:
    _face(p, "rhine_amber", (3, 26), (3, 5), (12, 5), (16, 9), (27, 9), (27, 26))
    _face(p, brass, (3, 26), (7, 13), (30, 13), (26, 26))
    p.setPen(Qt.PenStyle.NoPen)
    _face(p, "glass_rim", (8, 15), (26, 15), (23, 17), (8, 17))


def _return_arrow(p: QPainter, key: str, ink: str) -> None:
    if key == "redo":
        p.translate(32, 0)
        p.scale(-1, 1)
    path = QPainterPath(QPointF(3, 13))
    path.lineTo(13, 4)
    path.lineTo(13, 10)
    path.cubicTo(24, 10, 29, 14, 29, 26)
    path.cubicTo(25, 18, 21, 17, 13, 17)
    path.lineTo(13, 23)
    path.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(qcolor(ink))
    p.drawPath(path)


def _workbench(p: QPainter, brass: str) -> None:
    p.setBrush(qcolor("ink"))
    p.drawRoundedRect(QRectF(3, 5, 26, 19), 3, 3)
    p.drawLine(16, 24, 16, 28)
    p.drawLine(10, 28, 22, 28)
    p.fillRect(6, 8, 12, 13, qcolor("glass_rim"))
    p.fillRect(21, 8, 5, 5, qcolor(brass))
    p.fillRect(21, 16, 5, 5, qcolor("archive_frosted_side"))


def _transport(p: QPainter, key: str, ink: str) -> None:
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(qcolor(ink))
    if key == "pause":
        for x in (6, 19):
            p.drawRoundedRect(QRectF(x, 4, 7, 24), 1.8, 1.8)
    elif key == "stop":
        p.drawRoundedRect(QRectF(5, 5, 22, 22), 3.5, 3.5)
    else:
        p.setPen(QPen(qcolor(ink), 2.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        _face(p, ink, (7, 4), (27, 16), (7, 28))


def _weather(p: QPainter, key: str, brass: str, inverse: bool) -> None:
    if key == "sky":
        _disc(p, 15, 17, 12, "muted_selected" if inverse else "archive_frosted_top")
        p.drawLine(15, 10, 15, 17)
        p.drawLine(15, 17, 21, 20)
        _disc(p, 24, 7, 5, brass)
        return
    if key == "clear":
        _disc(p, 16, 16, 8, brass)
        p.translate(16, 16)
        for _ in range(8):
            p.drawLine(11, 0, 14, 0)
            p.rotate(45)
        return
    if key == "baseline":
        _disc(p, 22, 10, 7, brass)
        p.translate(-1, 5)
    cloud = QPainterPath(QPointF(9, 21))
    cloud.cubicTo(1, 21, 1, 10, 8, 10)
    cloud.cubicTo(10, 1, 23, 2, 24, 10)
    cloud.cubicTo(31, 10, 31, 21, 24, 21)
    cloud.closeSubpath()
    p.setBrush(qcolor("muted_selected" if inverse else "archive_frosted_top"))
    p.drawPath(cloud)
    if key == "baseline":
        return
    drops = qcolor("accent_fg" if inverse else "accent")
    p.setPen(QPen(drops, 2.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    if key == "clouds":
        wind = QPainterPath(QPointF(4, 26))
        wind.lineTo(15, 26)
        wind.cubicTo(21, 26, 21, 14, 12, 15)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(wind)
    elif key == "mist":
        p.drawLine(4, 25, 21, 25)
        p.drawLine(12, 29, 27, 29)
    elif key == "rain":
        for x in (9, 17, 25):
            p.drawLine(x, 25, x - 2, 29)
    else:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(drops)
        for x, y in ((8, 26), (16, 29), (24, 26)):
            p.drawEllipse(QPointF(x, y), 2.1, 2.1)


def _build(p: QPainter, brass: str) -> None:
    _face(p, "rhine_amber", (4, 9), (16, 15), (16, 29), (4, 23))
    _face(p, brass, (16, 15), (28, 9), (28, 23), (16, 29))
    _face(p, "glass_rim", (4, 9), (16, 3), (28, 9), (16, 15))
    p.drawLine(10, 6, 22, 12)
    p.drawLine(22, 12, 22, 17)


def _timeline(p: QPainter, brass: str) -> None:
    for x, y, width, color in ((3, 8, 17, "glass_rim"), (12, 19, 17, brass)):
        p.setBrush(qcolor(color))
        p.drawRoundedRect(QRectF(x, y, width, 7), 2, 2)
    p.drawLine(3, 22, 7, 22)
    p.drawLine(25, 11, 29, 11)
    p.drawLine(12, 5, 12, 29)
    _face(p, "rhine_amber", (8, 3), (16, 3), (12, 8))


def _effects(p: QPainter, brass: str) -> None:
    _face(p, brass, (13, 4), (17, 14), (24, 17), (17, 20), (13, 29), (9, 20), (2, 17), (9, 14))
    _face(p, "glass_rim", (25, 2), (29, 7), (25, 12), (21, 7))
    p.setPen(Qt.PenStyle.NoPen)
    _face(p, "glass_top", (13, 10), (13, 17), (7, 17), (11, 15))
    _face(p, "rhine_amber", (26, 21), (30, 25), (26, 29), (22, 25))


def _music(p: QPainter, brass: str) -> None:
    _face(p, "rhine_amber", (12, 7), (27, 3), (27, 10), (12, 14))
    p.setBrush(qcolor(brass))
    for x, y in ((12, 24), (27, 20)):
        p.drawLine(x, y - 11, x, y)
        p.drawEllipse(QRectF(x - 10, y - 4, 10, 8))


def _mixer(p: QPainter, brass: str) -> None:
    for x, y, fill in ((6, 12, brass), (16, 21, "glass_rim"), (26, 9, brass)):
        p.drawLine(x, 4, x, 28)
        p.setBrush(qcolor(fill))
        p.drawRoundedRect(QRectF(x - 3.5, y - 3, 7, 6), 1.5, 1.5)


def _draw(p: QPainter, key: str, active: bool, inverse: bool) -> None:
    ink = "accent_fg" if inverse else "ink" if active else "muted_selected"
    brass = "warm_amber" if active else "archive_amber"
    p.setPen(QPen(qcolor(ink), 2.45, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    match key:
        case "map":
            _planet(p, brass)
        case "file":
            _folder(p, brass)
        case "undo" | "redo":
            _return_arrow(p, key, ink)
        case "camera":
            _camera(p)
        case "sky" | "baseline" | "clear" | "clouds" | "rain" | "mist" | "snow":
            _weather(p, key, brass, inverse)
        case "play" | "pause" | "stop":
            _transport(p, key, ink)
        case "exit":
            _workbench(p, brass)
        case "packages":
            _build(p, brass)
        case "timeline-event":
            _timeline(p, brass)
        case "sparkles":
            _effects(p, brass)
        case "wave-sine":
            _music(p, brass)
        case "adjustments":
            _mixer(p, brass)
        case _:
            raise ValueError(f"Unknown stage HUD emblem: {key!r}")


def paint_hud_icon(p: QPainter, key: str, rect: QRectF, active: bool = False, *, inverse: bool = False) -> None:
    """Fit one icon to its logical slot. Reuse the raster only at the requested physical resolution."""
    side = min(rect.width(), rect.height())
    if side <= 0:
        return
    pixels = max(1, round(side * p.device().devicePixelRatioF()))
    cache_key = f"wubaiji.hud.{key}.{pixels}.{int(active)}.{int(inverse)}"
    pixmap = QPixmap()
    if not QPixmapCache.find(cache_key, pixmap):
        pixmap = QPixmap(pixels, pixels)
        pixmap.fill(Qt.GlobalColor.transparent)
        with QPainter(pixmap) as icon:
            icon.setRenderHint(QPainter.RenderHint.Antialiasing)
            icon.scale(pixels / 32, pixels / 32)
            _draw(icon, key, active, inverse)
        QPixmapCache.insert(cache_key, pixmap)
    target = QRectF(0, 0, side, side)
    target.moveCenter(rect.center())
    p.drawPixmap(target, pixmap, QRectF(pixmap.rect()))
