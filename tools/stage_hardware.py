"""Original metric stage props. The references and envelope sources are listed in stage_equipment."""

from __future__ import annotations

from itertools import pairwise
from math import cos, pi, sin, tau
from typing import Final

from tools.generate_landscape import block
from tools.generate_worlds import ZERO, Loop, Paint, V, World, X, Y, Z, add, lathe, mul, orbit, rod, tint, unit
from tools.landscape_materials import Brush

_CASE: Final[Paint] = ("Powder coated housing", 0.38, 0.49, ZERO), (58, 66, 76)
_LID: Final[Paint] = _CASE[0], (74, 82, 92)
_VENT: Final[Paint] = ("Graphite", 0.23, 0.64, ZERO), (20, 24, 29)
_GRIP: Final[Paint] = _VENT[0], (33, 37, 45)
_ALLOY: Final[Paint] = ("Machined aluminium", 0.79, 0.318, ZERO), (183, 191, 198)
_STEEL: Final[Paint] = _ALLOY[0], (119, 128, 136)
_EDGE: Final[Paint] = _ALLOY[0], (77, 85, 98)
_OPTIC: Final[Paint] = ("Coated optic", 0.28, 0.125, (0.001, 0.003, 0.006)), (23, 39, 56)
_LAMP: Final[Paint] = ("Amber indicator", 0.06, 0.24, (0.76, 0.218, 0.026)), (242, 151, 58)
_SCREEN: Final[Paint] = ("Black polymer diffuser", 0.097, 0.574, ZERO), (27, 32, 39)
_BACK: Final[V] = (0, 0, -1)


def _fillet(body: Brush, p: V, size: V, radius: float, paint: Paint, subdivisions: int = 3) -> None:
    """Round the elevation and give both end panels a narrow bevel to pick up highlights."""
    x, y, z = p
    w, h, d = mul(size, 0.5)
    bevel = min(radius * 0.29, d * 0.42)
    outline = []
    for i, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
        for j in range(subdivisions + 1):
            theta = (i + j / subdivisions) * pi * 0.5
            outline.append((x + sx * (w - radius), y + sy * (h - radius), cos(theta), sin(theta)))
    rings = []
    for dz, r in ((-d, radius - bevel), (-d + bevel, radius), (d - bevel, radius), (d, radius - bevel)):
        rings.append([(cx + dx * r, cy + dy * r, z + dz) for cx, cy, dx, dy in outline])
    body.face(rings[0][::-1], paint)
    for a, b in pairwise(rings):
        body.span(a, b, paint, (0.93, 1.0))
    body.face(rings[-1], paint)


def _hardware(body: Brush, p: V, r: float, direction: V) -> None:
    """Captive, recessed caps. The dark centre avoids a painted specular dot."""
    lathe(body, p, [(0, r), (0.21 * r, r), (0.35 * r, 0.79 * r)], _STEEL, 10, direction)
    rod(body, add(p, mul(direction, r * 0.33)), add(p, mul(direction, r * 0.37)), r * 0.47, _VENT, n=6)


def _lens(body: Brush, y: float, z: float) -> None:
    center = (0.0, y, z - 0.009)
    lathe(body, center, [(0, 0.078), (0.012, 0.078), (0.016, 0.074), (0.021, 0.074), (0.025, 0.069)], _GRIP, 56, Z)
    orbit(body, (0, y, z + 0.009), Z, 0.074, 0.003, 0.005, _EDGE, n=56, bevel=True)
    lathe(body, (0, y, z + 0.015), [(0, 0.067), (0.029, 0.067), (0.031, 0.063), (0.047, 0.063)], _CASE, 56, Z)
    for step in range(72):
        a = tau * step / 72
        x, dy = 0.067 * cos(a), 0.067 * sin(a)
        rod(body, (x, y + dy, z + 0.019), (x, y + dy, z + 0.041), 0.00106, _GRIP, n=5)
    for offset, r, width, metal in (
        (0.046, 0.063, 0.003, _STEEL),
        (0.053, 0.063, 0.002, _EDGE),
        (0.059, 0.061, 0.007, _GRIP),
        (0.063, 0.055, 0.003, _STEEL),
    ):
        orbit(body, (0, y, z + offset), Z, r, width, 0.003, metal, n=56)
    lathe(body, (0, y, z + 0.059), [(0, 0.062), (0.003, 0.062), (0.004, 0.058)], _VENT, 56, Z)
    _coating(body, (0, y, z + 0.0633), 0.05)


def _coating(body: Brush, center: V, r: float) -> None:
    """Use curved optical glass with continuous normals and concentric coating colours."""
    surface = body.surface(_OPTIC[0])
    rings: list[tuple[Loop, Loop, tuple[int, int, int]]] = []
    count = 56
    for extent, color in (
        (1, (22, 45, 66)),
        (0.962, (52, 81, 117)),
        (0.935, (14, 25, 38)),
        (0.82, (34, 67, 86)),
        (0.738, (11, 26, 48)),
        (0.71, (42, 51, 83)),
        (0.53, (18, 15, 29)),
        (0.24, (15, 22, 39)),
    ):
        coords = []
        normals = []
        for i in range(count):
            angle = tau * i / count
            x = extent * cos(angle)
            y = extent * sin(angle)
            coords.append(add(center, (x * r, y * r, 0.0027 * (1 - extent**2))))
            normals.append(unit((0.61 * x, 0.61 * y, 1)))
        rings.append((coords, normals, color))
    for (a, na, ca), (b, nb, cb) in pairwise(rings):
        for j in range(count):
            surface.face([a[j - 1], a[j], b[j], b[j - 1]], [ca, ca, cb, cb], [na[j - 1], na[j], nb[j], nb[j - 1]])
    cap, normals, color = rings[-1]
    for j in range(count):
        surface.face(
            (cap[j - 1], cap[j], add(center, (0, 0, 0.0027))),
            (color, color, (7, 12, 24)),
            (normals[j - 1], normals[j], Z),
        )


def _projector(body: Brush, w: float, h: float, z: float) -> None:
    for side in (-1, 1):
        x = side * 0.311 * w
        _fillet(body, (x, 0.49 * h, z - 0.007), (0.176, h * 0.69, 0.009), 0.012, _VENT)
        for row in range(12):
            y = 0.035 + row * 0.0101
            block(body, (x, y, z - 0.0032), (0.162, 0.0033, 0.0064), _LID)
        for post in (-1, 0, 1):
            block(body, (x + 0.052 * post, 0.49 * h, z - 0.002), (0.003, 0.113, 0.002), _CASE)
        for edge in (0.033, 0.145):
            _hardware(body, (side * 0.277, edge, z - 0.009), 0.0038, Z)
    _lens(body, h * 0.5, z)
    for i in range(4):
        block(body, (-0.213 + i * 0.011, 0.161, z - 0.006), (0.007, 0.003, 0.007), _LAMP if i == 0 else _EDGE)


def _glass(body: Brush, center: float, z: float) -> None:
    """Model the tinted pane and weak interference colour of the recessed aperture."""
    surface = body.surface(_OPTIC[0])
    previous = []
    for radius, tone in (
        (0.0, 10),
        (0.010, 14),
        (0.011, 28),
        (0.0117, 17),
        (0.012, 40),
        (0.014, 18),
        (0.022, 23),
        (1.0, 16),
    ):
        ring = []
        for i in range(32):
            angle = tau * i / 32
            dx, dy = cos(angle) * 0.042, sin(angle) * 0.0265
            scale = 1 / max(abs(cos(angle)), abs(sin(angle))) if radius == 1 else radius / (dx * dx + dy * dy) ** 0.5
            x, y = dx * scale, dy * scale
            value = int(tone + 6 * (y / 0.0265) + 13 * max(0.0, 1 - abs(x * 0.66 - y + 0.002) * 75))
            ring.append(((x, center + y, z), (value, value + 8, value + 19)))
        if previous:
            for j in range(32):
                face = [previous[j - 1], ring[j - 1], ring[j]]
                if radius > 0.010:
                    face.append(previous[j])
                surface.face([p for p, c in face], [c for p, c in face], [Z] * len(face))
        previous = ring


def _laser(body: Brush, w: float, h: float, z: float) -> None:
    center = 0.53 * h
    _fillet(body, (0, center, z - 0.007), (0.153, 0.092, 0.009), 0.009, _VENT)
    _fillet(body, (0, center, z - 0.0037), (0.108, 0.074, 0.005), 0.007, _STEEL)
    _fillet(body, (0, center, z - 0.0028), (0.101, 0.068, 0.004), 0.005, _GRIP)
    _fillet(body, (0, center, z - 0.001), (0.089, 0.058, 0.0016), 0.003, _OPTIC, 2)
    _glass(body, center, z)
    for side in (-1, 1):
        for offset in (-0.031, 0.031):
            _hardware(body, (side * 0.065, center + offset, z - 0.0026), 0.0036, Z)
        for i in range(6):
            block(body, (side * 0.065, center + 0.006 * i - 0.016, z - 0.002), (0.014, 0.002, 0.002), _CASE)
        for level in (0.024, 0.104):
            _hardware(body, (side * 0.449 * w, level, z - 0.009), 0.0028, Z)
    block(body, (0, center + 0.041, z - 0.002), (0.025, 0.0026, 0.002), _LAMP)


def _rear(body: Brush, w: float, h: float, z: float) -> None:
    # Connector silhouettes on a recessed plate. No equipment branding or control labels.
    _fillet(body, (0, 0.47 * h, -z + 0.006), (w * 0.864, h * 0.638, 0.006), 0.008, _VENT)
    for i in range(4):
        x = (-0.36 + 0.09 * i) * w
        y = 0.54 * h
        radius = min(0.029 * w, 0.012)
        rod(body, (x, y, -z + 0.004), (x, y, -z + 0.001), radius, _STEEL, n=12)
        rod(body, (x, y, -z + 0.0011), (x, y, -z + 0.00035), radius * 0.74, _VENT, n=12)
        for a in (0, tau / 3, 2 * tau / 3):
            px, py = x + radius * 0.39 * cos(a), y + radius * 0.39 * sin(a)
            rod(body, (px, py, -z + 0.00045), (px, py, -z + 0.00021), radius * 0.119, _ALLOY, n=8)
        for offset in (-1, 1):
            block(
                body,
                (x + offset * radius * 0.83, y + offset * radius * 0.86, -z + 0.0023),
                (radius * 0.57, radius * 0.62, 0.0023),
                _EDGE,
            )
    block(body, (0.199 * w, 0.53 * h, -z + 0.003), (0.254 * w, 0.251 * h, 0.004), _EDGE)
    block(body, (0.199 * w, 0.53 * h, -z + 0.001), (0.229 * w, 0.202 * h, 0.002), _OPTIC)
    for i in range(3):
        block(
            body,
            ((0.276 - i * 0.043) * w, 0.358 * h, -z + 0.002),
            (w * 0.018, h * 0.014, 0.0026),
            _LAMP if i == 0 else _STEEL,
        )
    for i in range(6):
        block(body, ((0.096 + i * 0.043) * w, 0.285 * h, -z + 0.002), (0.019 * w, 0.061 * h, 0.0028), _LID)
    for side in (-1, 1):
        for level in (0.212, 0.714):
            _hardware(body, (side * 0.39 * w, level * h, -z + 0.003), 0.003, _BACK)


def optics(laser: bool) -> bytes:
    w, h, d = (0.185, 0.125, 0.200) if laser else (0.586, 0.185, 0.492)
    z = d * 0.5
    body = Brush(0)
    body.part("Laser" if laser else "Projector")
    _fillet(body, (0, h * 0.51, -0.002), (w - 0.009, h * 0.86, d - 0.014), h * 0.111, _CASE)
    _fillet(body, (0, h * 0.909, -0.002), (w - 0.006, h * 0.038, d - 0.024), h * 0.011, _VENT)
    _fillet(body, (0, h * 0.95, -0.002), (w - 0.004, h * 0.072, d - 0.018), h * 0.029, _LID)
    block(body, (0, 0.987 * h, -0.196 * d), (0.43 * w, 0.007 * h, 0.23 * d), _GRIP)
    block(body, (0, 0.992 * h, -0.196 * d), (0.423 * w, 0.008 * h, 0.222 * d), _CASE)
    for i in range(8):
        block(body, (0, 0.997 * h, (-0.27 + 0.021 * i) * d), (0.37 * w, 0.005 * h, 0.012 * d), _VENT)
    for side in (-1, 1):
        block(body, (0.392 * w * side, 0.987 * h, 0), (0.058 * w, 0.007 * h, 0.648 * d), _GRIP)
        block(body, (0.392 * w * side, 0.992 * h, 0), (0.042 * w, 0.009 * h, 0.632 * d), _LID)
        for sign in (-1, 1):
            point = (0.392 * w * side, 0.0, 0.371 * d * sign)
            lathe(
                body,
                point,
                [
                    (0, 0.072 * h),
                    (0.011 * h, 0.086 * h),
                    (0.057 * h, 0.086 * h),
                    (0.062 * h, 0.06 * h),
                    (0.093 * h, 0.06 * h),
                ],
                _GRIP,
                16,
            )
            lathe(
                body,
                add(point, mul(Y, h)),
                [(-0.024 * h, 0.004), (-0.014 * h, 0.004), (-0.004 * h, 0.003), (0, 0.003)],
                _VENT,
                12,
            )
        block(body, ((w * 0.5 - 0.0045) * side, h * 0.49, -0.007), (0.002, h * 0.60, d * 0.689), _VENT)
        for i in range(11):
            block(
                body, ((w * 0.5 - 0.0026) * side, h * (0.216 + 0.054 * i), -0.007), (0.0052, h * 0.021, d * 0.652), _LID
            )
        for z_pos in (-0.241 * d, 0.241 * d):
            block(body, ((w * 0.5 - 0.0034) * side, h * 0.49, z_pos), (0.0038, h * 0.55, 0.004), _CASE)
    if laser:
        _laser(body, w, h, z)
    else:
        _projector(body, w, h, z)
    _rear(body, w, h, z)
    return body.geometry_binary()


def _cabinet(body: Brush, x: float, y: float) -> None:
    # Four replaceable tiles per cabinet. A separate latch spine and corner
    # reinforcements give the rear a silhouette even while the screen is dark.
    block(body, (x, y, 0.014), (0.499, 0.499, 0.046), _GRIP)
    for i in (-1, 1):
        for j in (-1, 1):
            shade = 1 + 0.019 * i + 0.008 * j
            block(
                body,
                (x + i * 0.1245, y + j * 0.1245, 0.0405),
                (0.248, 0.248, 0.009),
                (_SCREEN[0], tint(_SCREEN[1], shade)),
            )
            block(body, (x + i * 0.195, y + j * 0.207, -0.018), (0.074, 0.053, 0.044), _CASE)
        block(body, (x + i * 0.152, y, -0.019), (0.019, 0.454, 0.028), _EDGE)
        block(body, (x, y + i * 0.209, -0.015), (0.477, 0.015, 0.027), _EDGE)
        block(body, (x + i * 0.215, y, -0.024), (0.055, 0.072, 0.036), _CASE)
        block(body, (x + i * 0.215, y, -0.043), (0.023, 0.047, 0.004), _LID)
    _fillet(body, (x, y, -0.0245), (0.152, 0.354, 0.035), 0.021, _CASE, 1)
    block(body, (x, y, -0.0425), (0.121, 0.223, 0.002), _VENT)
    for i in range(5):
        block(body, (x, y + i * 0.028 - 0.056, -0.044), (0.087, 0.011, 0.002), _LID)
    block(body, (x + 0.038, y - 0.143, -0.044), (0.017, 0.006, 0.002), _LAMP)


def wall() -> bytes:
    body = Brush(0)
    body.part("LED wall")
    # Eight by four nominal 500 mm cabinets. Front and base retain the gallery datum.
    for i in range(8):
        for j in range(4):
            _cabinet(body, 0.5 * i - 1.75, 0.5 * j + 0.25)
    for side in (-1, 1):
        block(body, (0, 1 + side * 0.996, 0.002), (4, 0.008, 0.058), _CASE)
        block(body, (side * 1.996, 1, 0.002), (0.008, 1.984, 0.058), _CASE)
    return body.geometry_binary()


def _chord(body: World, y: float, z: float) -> None:
    """Continuous normals on the long 48 mm tube, including the bore."""
    surface = body.surface(_ALLOY[0])
    for i in range(24):
        for radius, sign in ((0.024, 1), (0.021, -1)):
            points, normals = [], []
            corners = [(-0.918, i), (-0.918, i + 1), (0.918, i + 1), (0.918, i)]
            for x, index in corners[::sign]:
                a = tau * index / 24
                direction = (0.0, cos(a), sin(a))
                points.append(add((x, y, z), mul(direction, radius)))
                normals.append(mul(direction, sign))
            surface.face(points, [_ALLOY[1]] * 4, normals)
        for side in (-1, 1):
            cap = []
            for index, r in [(i, 0.021), (i, 0.024), (i + 1, 0.024), (i + 1, 0.021)][::side]:
                a = tau * index / 24
                cap.append((side * 0.918, y + r * cos(a), z + r * sin(a)))
            surface.face(cap, [_STEEL[1]] * 4, [mul(X, side)] * 4)


def truss() -> bytes:
    body = World(0)
    body.part("Square truss")
    # 2 m x 287 mm, 48 mm OD main chords and 16 mm diagonal tubes.
    for i, side in enumerate((-0.1195, 0.1195)):
        for level in (0.024, 0.263):
            _chord(body, level, side)
            for end in (-1, 1):
                orbit(body, (end * 0.9588, level, side), X, 0.02035, 0.0067, 0.0824, _STEEL, n=24, bevel=True)
                orbit(body, (end * 0.928, level, side), X, 0.0231, 0.0018, 0.004, _ALLOY, n=24)
                rod(body, (end * 0.964, level - 0.019, side), (end * 0.964, level + 0.019, side), 0.0046, _EDGE, n=8)
        for j in range(8):
            x = -0.896 + j * 0.224
            a, b = (0.024, 0.263) if (i + j) % 2 else (0.263, 0.024)
            rod(body, (x, a, side), (x + 0.224, b, side), 0.008, _ALLOY, n=10)
            y = 0.024 if i == 0 else 0.263
            rod(body, (x, y, a - 0.1435), (x + 0.224, y, b - 0.1435), 0.008, _ALLOY, n=10)
        for end in (-0.896, 0.896):
            rod(body, (end, 0.024, side), (end, 0.263, side), 0.009, _ALLOY, n=12)
            y = 0.024 if i == 0 else 0.263
            rod(body, (end, y, -0.1195), (end, y, 0.1195), 0.009, _ALLOY, n=12)
    return body.binary()
