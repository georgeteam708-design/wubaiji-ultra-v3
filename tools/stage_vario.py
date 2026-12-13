"""Static reciprocating fountain assembly for the stage catalogue.

CN107377288A figures 1, 3 and 7 inform the nozzle and cam drive.
http://www.ytlpq.cn/blowhead1.html (cabinet and horizontal motor proportions)
https://patents.google.com/patent/CN107377288A/zh
The scale, skid, pump and lighting package are authored estimates. All dimensions
are in metres. The outlet is the centre of the rim in the straight-jet pose.
"""

from __future__ import annotations

from itertools import pairwise
from math import cos, sin, tau
from typing import Final

from tools.generate_worlds import (
    ZERO,
    Paint,
    Profile,
    V,
    World,
    X,
    Y,
    Z,
    add,
    cross,
    direction,
    lathe,
    mul,
    orbit,
    rod,
    unit,
)
from tools.stage_fittings import _bolts, _case

OUTLET: Final = (0.0, 0.88, 0.09)
_STEEL: Final[Paint] = ("Satin stainless", 0.79, 0.32, ZERO), (175, 186, 194)
_RIM: Final[Paint] = ("Cut edges", 0.86, 0.21, ZERO), (221, 226, 232)
_DARK: Final[Paint] = ("Blue cast housing", 0.4, 0.36, ZERO), (46, 76, 95)
_BLACK: Final[Paint] = ("Rubber", 0.04, 0.68, ZERO), (26, 33, 38)
_BRASS: Final[Paint] = ("Bronze bush", 0.76, 0.29, ZERO), (204, 151, 84)
_LENS: Final[Paint] = ("Optical cup", 0.34, 0.13, ZERO), (88, 151, 183)
_DIODE: Final[Paint] = ("Ceramic", 0.09, 0.22, ZERO), (245, 227, 177)


def _turn(w: World, p: V, profile: Profile, paint: Paint, n: int = 64, axis: V = Y, *, hollow: bool = False) -> None:
    """Smooth around the spindle, retaining sharp changes across the profile."""
    side = cross(axis, X)
    dirs = [direction(i * tau / n, X, side) for i in range(n)]
    rings = [[add(add(p, mul(axis, h)), mul(d, r)) for d in dirs] for h, r in profile]
    surface = w.surface(paint[0])
    if not hollow:
        w.face(rings[0][::-1], paint)
        w.face(rings[-1], paint)
    for ((h, r), (k, s)), (a, b) in zip(pairwise(profile), pairwise(rings), strict=True):
        normals = [unit(add(mul(d, k - h), mul(axis, r - s))) for d in dirs]
        for i in range(n):
            left, right = normals[i - 1], normals[i]
            surface.face((a[i - 1], a[i], b[i], b[i - 1]), [paint[1]] * 4, (left, right, right, left))


_GREEN: Final[Paint] = ("Motor enamel", 0.23, 0.29, ZERO), (17, 151, 55)
_RED: Final[Paint] = ("Deflector", 0.34, 0.27, ZERO), (205, 29, 34)
_CAP: Final[Paint] = ("Cam cover", 0.38, 0.29, ZERO), (137, 41, 130)
_PANEL: Final[Paint] = ("Folded stainless", 0.61, 0.39, ZERO), (188, 192, 197)


def _screen(w: World) -> None:
    """Pierced sheet. Each cell joins a square perimeter to an octagonal bore."""
    n = 26
    step = 0.336 / n
    dirs = [(cos(tau * i / 8), sin(tau * i / 8)) for i in range(8)]
    for i in range(n):
        x = (i + 0.5) * step - 0.168
        for j in range(n):
            y = 0.1 + (j + 0.5) * step
            edge = [
                (x + u * step * 0.5 / max(abs(u), abs(v)), y + v * step * 0.5 / max(abs(u), abs(v)), 0.175)
                for u, v in dirs
            ]
            front = [(x + u * 0.0034, y + v * 0.0034, 0.175) for u, v in dirs]
            back = [(x + u * 0.0029, y + v * 0.0029, 0.172) for u, v in dirs]
            w.span(edge, front, _PANEL)
            w.span(front, back, _DARK)


def _feet(w: World, sign: int) -> None:
    x = sign * 0.226
    _case(w, (sign * 0.214, 0.071, 0), (0.073, 0.007, 0.35), _PANEL)
    for z in (-0.15, 0.15):
        p = (x, 0, z)
        _turn(w, p, [(0, 0.032), (0.004, 0.032), (0.007, 0.03), (0.022, 0.016), (0.024, 0.011)], _STEEL, 32)
        rod(w, add(p, (0, 0.023, 0)), add(p, (0, 0.126, 0)), 0.006, _RIM, n=20)
        for h in (0.058, 0.075):
            lathe(w, add(p, (0, h, 0)), [(0, 0.01), (0.007, 0.01), (0.009, 0.008)], _STEEL, 6)
        for i in range(8):
            orbit(w, add(p, (0, 0.087 + i * 0.005, 0)), Y, 0.006, 0.001, 0.0014, _STEEL, n=12)
    for z in (-0.082, 0.082):
        _case(w, (sign * 0.18, 0.482, z), (0.03, 0.046, 0.024), _BLACK)
    _case(w, (sign * 0.18, 0.508, 0), (0.03, 0.019, 0.184), _BLACK)


def _cable(w: World, z: float) -> None:
    p = (0.2, 0.407, z)
    lathe(w, p, [(0, 0.017), (0.009, 0.017), (0.011, 0.015)], _RIM, 6, X)
    lathe(w, p, [(0.01, 0.014), (0.022, 0.014), (0.026, 0.01)], _STEEL, 24, X)
    # A swept jacket keeps the four service loops round through the bends.
    rings = []
    for i in range(33):
        t = i / 32
        x = 0.225 + 0.16 * t - 0.30 * t * t + 0.16 * t**3
        y = 0.407 - 0.79 * t * t + 0.5 * t**3
        tangent = unit((0.16 - 0.60 * t + 0.48 * t * t, -1.58 * t + 1.5 * t * t, 0))
        side = cross(tangent, Z)
        rings.append([add((x, y, z), mul(direction(j * tau / 12, Z, side), 0.006)) for j in range(12)])
    for a, b in pairwise(rings):
        w.span(a, b, _BLACK)
    w.face(rings[-1], _DARK)


def _cabinet(w: World) -> None:
    for h in (0.071, 0.461):
        _case(w, (0, h, 0), (0.4, 0.008, 0.35), _PANEL)
    _case(w, (0, 0.266, -0.172), (0.395, 0.387, 0.006), _PANEL)
    for sign in (-1, 1):
        _feet(w, sign)
        _case(w, (sign * 0.197, 0.266, 0), (0.006, 0.387, 0.347), _PANEL)
        _case(w, (sign * 0.184, 0.266, 0.173), (0.032, 0.388, 0.004), _PANEL)
        for h in (0.092, 0.268, 0.446):
            rod(w, (sign * 0.185, h, 0.174), (sign * 0.185, h, 0.178), 0.0035, _STEEL, n=6)
        for z in (-0.153, 0.153):
            for h in (0.092, 0.446):
                rod(w, (sign * 0.199, h, z), (sign * 0.203, h, z), 0.0035, _STEEL, n=6)
    for h in (0.087, 0.449):
        _case(w, (0, h, 0.173), (0.336, 0.026, 0.004), _PANEL)
    _screen(w)
    for z in (-0.133, -0.045, 0.043, 0.131):
        _cable(w, z)


def _pump(w: World) -> None:
    """Estimated internal submersible cartridge, directly under the vertical feed."""
    p = (0, 0, 0.09)
    _turn(
        w, p, [(0.074, 0.071), (0.089, 0.071), (0.095, 0.055), (0.275, 0.055), (0.285, 0.062), (0.3, 0.062)], _DARK, 40
    )
    for i in range(24):
        foot = add(p, mul(direction(i * tau / 24), 0.056))
        lathe(w, foot, [(0.099, 0.002), (0.105, 0.004), (0.27, 0.004), (0.279, 0.002)], _STEEL, 6)
    _turn(w, p, [(0.298, 0.065), (0.314, 0.069), (0.353, 0.069), (0.383, 0.036), (0.461, 0.035)], _STEEL, 48)
    for h in (0.315, 0.325, 0.335, 0.345):
        orbit(w, add(p, (0, h, 0)), Y, 0.069, 0.002, 0.005, _BLACK, n=40)
    for x in (-0.086, 0.086):
        _case(w, (x, 0.258, 0.09), (0.017, 0.365, 0.021), _STEEL)
    _case(w, (0, 0.447, 0.09), (0.2, 0.023, 0.119), _DARK)


def _drive(w: World) -> None:
    _case(w, (0, 0.469, 0.09), (0.13, 0.009, 0.135), _STEEL)
    for x in (-0.052, 0.052):
        for z in (0.035, 0.145):
            lathe(w, (x, 0.473, z), [(0, 0.006), (0.005, 0.006), (0.006, 0.005)], _RIM, 6)
    p = (0, 0.552, 0)
    _turn(w, p, [(-0.182, 0.037), (-0.176, 0.042), (-0.011, 0.042), (-0.008, 0.04)], _GREEN, 64, Z)
    lathe(w, p, [(-0.198, 0.011), (-0.186, 0.011), (-0.181, 0.015)], _STEEL, 6, Z)
    _turn(
        w,
        p,
        [
            (-0.01, 0.044),
            (-0.006, 0.05),
            (0.025, 0.05),
            (0.03, 0.046),
            (0.04, 0.039),
            (0.045, 0.033),
            (0.134, 0.033),
            (0.138, 0.045),
            (0.149, 0.045),
        ],
        _STEEL,
        64,
        Z,
    )
    for z in (-0.008, 0.029, 0.137):
        orbit(w, add(p, (0, 0, z)), Z, 0.043, 0.007, 0.004, _RIM, n=48)
    _turn(w, p, [(0.148, 0.045), (0.155, 0.045), (0.157, 0.043)], _CAP, 56, Z)
    _bolts(w, (0, 0.552, 0.157), 0.038, 0.005, 8, Z)
    _case(w, (0, 0.601, 0.01), (0.026, 0.009, 0.035), _STEEL)


def _head(w: World) -> None:
    p = (0, 0, OUTLET[2])
    _turn(w, p, [(0.473, 0.046), (0.482, 0.046), (0.49, 0.039), (0.602, 0.039), (0.612, 0.035), (0.747, 0.035)], _STEEL)
    for h in (0.494, 0.604):
        orbit(w, add(p, (0, h, 0)), Y, 0.039, 0.006, 0.008, _RIM, n=64, bevel=True)
    _turn(
        w,
        p,
        [
            (0.747, 0.035),
            (0.875, 0.035),
            (0.877, 0.0355),
            (0.8795, 0.0355),
            (0.88, 0.035),
            (0.88, 0.031),
            (0.879, 0.03),
            (0.747, 0.03),
            (0.747, 0.035),
        ],
        _STEEL,
        96,
        hollow=True,
    )
    rod(w, add(p, (0, 0.746, 0)), add(p, (0, 0.868, 0)), 0.006, _RIM, n=32)
    orbit(w, add(p, (0, 0.806, 0)), Y, 0.028, 0.004, 0.012, _STEEL, n=48)
    orbit(w, add(p, (0, 0.806, 0)), Y, 0.008, 0.004, 0.025, _BRASS, n=32)
    for d in (X, Z):
        rod(
            w, add(p, add((0, 0.806, 0), mul(d, -0.028))), add(p, add((0, 0.806, 0), mul(d, 0.028))), 0.002, _STEEL, n=6
        )
    _turn(
        w,
        p,
        [
            (0.86, 0.008),
            (0.867, 0.016),
            (0.872, 0.024),
            (0.877, 0.024),
            (0.878, 0.023),
            (0.878, 0.005),
            (0.876, 0.004),
            (0.86, 0.004),
            (0.86, 0.008),
        ],
        _RED,
        96,
        hollow=True,
    )
    rod(w, add(p, (0, 0.865, 0)), add(p, (0, 0.873, 0)), 0.0041, _BLACK, n=24)


def _lights(w: World) -> None:
    """Additional flush optics beside the flange, without an external light rack."""
    for x in (-0.091, 0.091):
        p = (x, 0.465, 0.09)
        _turn(w, p, [(-0.003, 0.021), (0.002, 0.021), (0.004, 0.019)], _RIM, 40)
        _turn(w, p, [(0.003, 0.017), (0.0045, 0.017)], _BLACK, 40)
        for i in range(7):
            a = add(p, mul(direction(tau * i / 6), 0.0105 if i < 6 else 0))
            _turn(w, a, [(0.004, 0.0046), (0.005, 0.0046), (0.006, 0.004), (0.007, 0.002)], _LENS, 16)
            rod(w, add(a, (0, 0.0069, 0)), add(a, (0, 0.0072, 0)), 0.0015, _DIODE, n=12)


def build() -> bytes:
    """Return a single glTF mesh with the feet on the Y=0 plane."""
    w = World(0)
    w.part("Reciprocating vario")
    _cabinet(w)
    _pump(w)
    _drive(w)
    _head(w)
    _lights(w)
    return w.binary()
