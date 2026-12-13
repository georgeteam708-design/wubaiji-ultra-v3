"""Original static trim for the installed display models, in Y-up metres.

The dimensions come from the floor-normalized high.parts.json ranges of each
asset. US6250570B1, CN214717848U and US4852801A identify the source silhouettes.
Keep the authored outlet, pivot, lens, moving tube and lamp group data intact.
"""

from __future__ import annotations

from math import cos, sin, tau
from typing import Final

from tools.generate_worlds import ZERO, Paint, V, World, X, Y, Z, add, lathe, mul, orbit, rod

_STEEL: Final[Paint] = ("Brushed steel", 0.79, 0.31, ZERO), (185, 193, 202)
_DARK: Final[Paint] = ("Anodised housing", 0.58, 0.39, ZERO), (57, 69, 81)
_BRONZE: Final[Paint] = ("Bronze insert", 0.74, 0.34, ZERO), (183, 125, 73)
_SEAL: Final[Paint] = ("Seal", 0.05, 0.68, ZERO), (26, 31, 36)


def _case(w: World, p: V, size: V, paint: Paint = _DARK) -> None:
    """Extrude with clipped corners so edges still catch a narrow highlight."""
    x, y, z = p
    a, b, c = mul(size, 0.5)
    d = min(a, b, c) * 0.32
    outline = [(a - d, b), (-a + d, b), (-a, b - d), (-a, d - b), (d - a, -b), (a - d, -b), (a, d - b), (a, b - d)]
    back = [(x + i, y + j, z - c) for i, j in outline]
    front = [(x + i, y + j, z + c) for i, j in outline]
    w.face(back[::-1], paint)
    w.span(back, front, paint, (0.89, 1.0))
    w.face(front, paint)


def _bolts(w: World, p: V, radius: float, head: float, count: int, axis: V = Y) -> None:
    # Recess the fastener roots into their flange, including on inclined low LODs.
    for i in range(count):
        a = (i + 0.5) * tau / count
        u, v = radius * cos(a), radius * sin(a)
        offset = (0.0, u, v) if axis == X else ((u, v, 0.0) if axis == Z else (u, 0.0, v))
        base = add(p, offset)
        lathe(w, base, [(-head * 0.64, head), (head * 0.37, head), (head * 0.58, head * 0.78)], _STEEL, 6, axis)


def _band(w: World, y: float, radius: float, width: float, height: float, paint: Paint = _DARK, x: float = 0) -> None:
    # Extend only inwards to meet the chord of the source's octagonal far mesh.
    # Tiny straps use a single highlight edge; keep bevels on heavier couplings.
    lip = max(0.0, radius * 0.078 - width * 0.5)
    n = 16 if radius < 0.022 else 32
    orbit(
        w,
        (x, y, 0),
        Y,
        radius - lip * 0.5,
        width + lip,
        height,
        paint,
        n=n,
        bevel=height > 0.23 * radius and width > 0.17 * radius,
    )


def _gimbal(w: World, yaw: bool) -> None:
    _band(w, 0.018, 0.238, 0.008, 0.008)
    _bolts(w, (0, 0.025, 0), 0.214, 0.009, 10)
    _band(w, 0.048, 0.098, 0.018, 0.032)
    _band(w, 0.073, 0.1, 0.008, 0.006, _BRONZE)
    if yaw:
        # A hollow slewing ring supports both posts without capping the feed.
        _band(w, 0.10, 0.156, 0.067, 0.022, _STEEL)
        _band(w, 0.088, 0.144, 0.037, 0.01)
        _bolts(w, (0, 0.111, 0), 0.161, 0.006, 12)
        _case(w, (0.158, 0.078, -0.142), (0.098, 0.082, 0.012))
    else:
        _band(w, 0.087, 0.073, 0.067, 0.015, _STEEL)
    for sign in (-1, 1):
        x = sign * 0.16
        if not yaw:
            _case(w, (x, 0.06, 0), (0.067, 0.073, 0.082))
            _case(w, (x, 0.031, 0), (0.084, 0.015, 0.117), _STEEL)
        lathe(w, (x, 0.092 if not yaw else 0.108, 0), [(0, 0.031), (0.012, 0.031), (0.032, 0.019)], _DARK, 18)
        orbit(w, (x, 0.25, 0), X, 0.024, 0.008, 0.022, _BRONZE, n=20)
        orbit(w, (0, 0.25, sign * 0.12), Z, 0.022, 0.007, 0.022, _BRONZE, n=20)
    for axis, dist in ((X, 0.2525), (Z, 0.2125)):
        p = add((0, 0.25, 0), mul(axis, dist))
        lathe(w, p, [(-0.002, 0.044), (0.005, 0.044), (0.009, 0.04)], _STEEL, 24, axis)
        orbit(w, add(p, mul(axis, 0.009)), axis, 0.029, 0.006, 0.004, _DARK, n=24)
        _bolts(w, add(p, mul(axis, 0.009)), 0.035, 0.0035, 6, axis)
    _band(w, 0.291, 0.025, 0.006, 0.013, _BRONZE)


def _pump(w: World) -> None:
    for x in (-0.157, 0.073):
        _case(w, (x, 0.038, 0), (0.035, 0.048, 0.137))
        for z in (-0.078, 0.078):
            rod(w, (x, 0.024, z), (x, 0.036, z), 0.008, _STEEL, n=6)
    _case(w, (-0.045, 0.189, 0), (0.122, 0.041, 0.086))
    _case(w, (-0.045, 0.212, 0), (0.127, 0.007, 0.09), _STEEL)
    for i in range(6):
        _case(w, (-0.084 + 0.015 * i, 0.191, 0.043), (0.006, 0.019, 0.005), _SEAL)
    # Fan shroud, coupling, and the two separate flange faces.
    lathe(w, (-0.17, 0.10, 0), [(-0.013, 0.066), (-0.009, 0.076), (0.003, 0.076)], _DARK, 32, X)
    for i in range(-4, 5):
        _case(w, (-0.184, 0.1 + i * 0.011, 0), (0.004, 0.005, 0.098 - abs(i) * 0.009), _STEEL)
    for x in (0.064, 0.093):
        orbit(w, (x, 0.10, 0), X, 0.076, 0.01, 0.012, _DARK, n=32, bevel=True)
    for axis, p in ((X, (0.24, 0.10, 0)), (Y, (0.12, 0.25, 0))):
        orbit(w, add(p, mul(axis, -0.004)), axis, 0.042, 0.035, 0.015, _STEEL, n=32, bevel=True)
        orbit(w, add(p, mul(axis, 0.004)), axis, 0.032, 0.005, 0.005, _BRONZE, n=28)
        _bolts(w, add(p, mul(axis, 0.004)), 0.049, 0.0048, 6, axis)
        rod(w, add(p, mul(axis, -0.002)), add(p, mul(axis, 0.0005)), 0.028, _SEAL, n=28)


def _luminaire(w: World) -> None:
    _band(w, 0.009, 0.09, 0.004, 0.012)
    _bolts(w, (0, 0.025, 0), 0.08, 0.004, 8)
    _band(w, 0.034, 0.046, 0.019, 0.02)
    _band(w, 0.088, 0.065, 0.005, 0.004, _BRONZE)
    _band(w, 0.11, 0.068, 0.006, 0.009)
    _bolts(w, (0, 0.114, 0), 0.064, 0.0025, 10)
    # Bezel stays outside the 59 mm optical face.
    orbit(w, (0, 0.114, 0), Y, 0.061, 0.003, 0.003, _STEEL, n=36)


def _winch(w: World) -> None:
    # Keep the ferrule above the 882 mm payout boundary in winch.gdshader.
    _case(w, (0.105, 1.065, 0), (0.16, 0.015, 0.142), _STEEL)
    _case(w, (-0.124, 1.007, 0), (0.018, 0.145, 0.104))
    rod(w, (-0.142, 0.972, 0), (-0.111, 0.972, 0), 0.026, _BRONZE, n=20)
    for i in range(8):
        orbit(w, (-0.099 + 0.012 * i, 0.972, 0), X, 0.066, 0.006, 0.009, _DARK, n=20)
    _case(w, (0, 0.917, 0), (0.04, 0.025, 0.049), _STEEL)
    _band(w, 0.898, 0.01, 0.012, 0.02, _BRONZE)
    for i in range(7):
        _case(w, (0.072 + i * 0.02, 0.999, 0.091), (0.009, 0.067, 0.004), _SEAL)
    for x in (-0.165, 0.165):
        for z in (-0.095, 0.095):
            rod(w, (x, 1.059, z), (x, 1.073, z), 0.01, _STEEL, n=6)


def _tank(w: World, twin: bool) -> None:
    r = 0.235 if twin else 0.25
    for y in (0.54, 1.7, 2.26) if twin else (0.74, 2.73):
        _band(w, y, r, 0.022, 0.066)
        _band(w, y + 0.038, r, 0.013, 0.012, _STEEL)
    _case(w, (0, 1.43, r), (0.185, 0.23, 0.015), _DARK)
    _case(w, (0, 1.49, r + 0.008), (0.141, 0.029, 0.005), _BRONZE)
    for i in range(3):
        _case(w, (0, 1.425 - 0.026 * i, r + 0.008), (0.134, 0.008, 0.004), _STEEL)
    if twin:
        _band(w, 0.068, 0.224, 0.091, 0.061)
        _band(w, 0.129, 0.116, 0.044, 0.075, _DARK, 0.48)
        _case(w, (0.48, 0.031, 0), (0.197, 0.062, 0.193))
        for y in (0.42, 1.26):
            _band(w, y, 0.13, 0.016, 0.045, _STEEL, 0.48)
            _band(w, y, 0.235, 0.02, 0.045, _STEEL)
            _case(w, (0.29, y, 0), (0.16, 0.042, 0.087))
    else:
        _band(w, 0.32, 0.299, 0.103, 0.077)
        _band(w, 0.45, 0.31, 0.048, 0.035, _STEEL)
        _band(w, 0.082, 0.076, 0.035, 0.037, _DARK, -0.48)


def _film(w: World) -> None:
    # The source has three independent skids. Tie them together below the swept yoke.
    for sign in (-1, 1):
        for x in (sign * 1.72, sign * 5.17):
            _case(w, (x, 0.09, 0), (0.178, 0.137, 7.04))
            for z in (-3.5, 0.0, 3.5):
                _case(w, (x, 0.168, z), (0.39, 0.037, 0.39), _STEEL)
                _bolts(w, (x, 0.186, z), 0.153, 0.021, 4)
        for z in (-3.5, 3.5):
            for x in (sign * 1.7, sign * 5.3):
                _case(w, (x, 0.96, z), (0.113, 1.6, 0.112))
                rod(w, (x, 1.32, z), (x - sign * 0.61, 0.14, z), 0.047, _STEEL, n=12)
        rod(w, (sign * 1.72, 1.64, 0), (sign * 2.75, 0.14, 0), 0.054, _STEEL, n=12)
    _band(w, 0.203, 0.157, 0.091, 0.092)
    _bolts(w, (0, 0.249, 0), 0.16, 0.019, 8)


def _return_lead(w: World, end: V, side: int, r: float, bend: float, socket_x: float) -> None:
    """Round off the open-ended sensor and power leads at their original diameter."""
    x, y, z = end
    # Follow the lead into a half-loop. Its second straight runs back to the enclosure.
    last: list[V] = []
    for i in range(13):
        angle = tau * i / 24
        u, v = side * sin(angle), cos(angle)
        loop = []
        for k in range(8):
            around = tau * k / 8
            radial = bend + r * cos(around)
            loop.append((x + u * radial, y - bend + v * radial, z + side * r * sin(around)))
        if last:
            w.span(last, loop, _SEAL)
        last = loop
    floor = y - 2 * bend
    rod(w, (x, floor, z), (socket_x, floor, z), r, _SEAL, n=8)
    rod(w, (socket_x, floor, z), (socket_x + side * r * 5, floor, z), r * 2.2, _BRONZE, n=12)
    rod(w, (x - side * r * 3, y, z), (x + side * r, y, z), r * 1.22, _SEAL, n=10)


def _axial(w: World) -> None:
    _case(w, (-0.53, 0.094, 0), (0.372, 0.064, 0.415))
    _band(w, 0.673, 0.188, 0.092, 0.084, _DARK, -0.53)
    for sign in (-1, 1):
        _case(w, (sign * 0.254, 0.805, 0.254), (0.043, 1.465, 0.04))
        _case(w, (sign * 0.254, 0.805, -0.254), (0.043, 1.465, 0.04))
    for i in range(6):
        _case(w, (0, 0.37 + i * 0.086, 0.292), (0.332, 0.029, 0.026))
    _case(w, (0, 1.218, 0.292), (0.339, 0.169, 0.034))
    _case(w, (0, 1.24, 0.31), (0.276, 0.046, 0.007), _BRONZE)
    orbit(w, (0.564, 1.88, 0), X, 0.144, 0.056, 0.067, _DARK, n=30, bevel=True)
    _bolts(w, (0.597, 1.88, 0), 0.15, 0.012, 8, X)
    _band(w, 1.349, 0.087, 0.052, 0.049, _DARK, -0.53)
    rod(w, (-0.53, 1.326, 0), (-0.53, 1.392, 0), 0.035, _BRONZE, n=14)
    rod(w, (0.416, 0.78, 0.08), (0.471, 0.78, 0.08), 0.026, _BRONZE, n=14)
    _return_lead(w, (0.78, 0.78, 0.08), 1, 0.009, 0.132, 0.264)
    _return_lead(w, (-0.98, 1.61, 0), -1, 0.013, 0.246, -0.74)


def _swirl(w: World) -> None:
    _band(w, 0.057, 0.298, 0.143, 0.082)
    _bolts(w, (0, 0.098, 0), 0.32, 0.022, 8)
    for y in (0.889, 1.446):
        _band(w, y, 0.571, 0.032, 0.047, _STEEL)
    _band(w, 1.176, 0.569, 0.024, 0.051)
    orbit(w, (0.43, 1.075, 0.805), Z, 0.156, 0.045, 0.046, _DARK, n=32, bevel=True)
    _bolts(w, (0.43, 1.075, 0.828), 0.156, 0.013, 6, Z)
    _band(w, 0.762, 0.207, 0.026, 0.038, _BRONZE)


def dress(body: World, key: str) -> None:
    """Append only local fittings to a floor-normalized neutral pose."""
    if key in ("jet_dual_basic", "jet_three_axis"):
        _gimbal(body, key == "jet_three_axis")
    elif key == "pump":
        _pump(body)
    elif key == "light_rgbw":
        _luminaire(body)
    elif key == "light_winch":
        _winch(body)
    elif key in ("jet_air", "jet_air_rig"):
        _tank(body, key == "jet_air_rig")
    elif key == "jet_film":
        _film(body)
    elif key in ("jet_axial", "jet_vario_rig"):
        _axial(body)
    elif key in ("jet_swirl", "jet_reversible"):
        _swirl(body)
