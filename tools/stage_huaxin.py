"""Huaxin internal slip ring drive and an illustrative three-light pump skid.

The manufacturer specifies only the bare drive envelope and nominal connections.
All profiles below are original in mm. World scales the single mesh to metres.
https://huaxinfountain.com/zh/fountain-products/motion-controlled-jet-systems/multi-directional-drive-2d/
"""

from __future__ import annotations

from itertools import pairwise
from math import cos, sin, tau
from typing import Final

from tools.generate_landscape import block
from tools.generate_worlds import ZERO, Paint, V, World, X, Y, Z, add, lathe, orbit, rod
from tools.landscape_materials import Brush
from tools.stage_fittings import _bolts, _case

_DECK: Final = 36
_HEIGHT: Final = 779
_TIP: Final = 115
OUTLET: Final = (0.084, (_DECK + _HEIGHT + _TIP) / 1000, 0.0)

_STEEL: Final[Paint] = ("SUS304 satin", 0.81, 0.32, ZERO), (192, 198, 202)
_CAST: Final[Paint] = ("Cast stainless", 0.64, 0.44, ZERO), (143, 152, 159)
_RIM: Final[Paint] = ("Turned edge", 0.89, 0.22, ZERO), (222, 226, 229)
_SEAL: Final[Paint] = ("EPDM", 0.03, 0.61, ZERO), (25, 30, 34)
_GLASS: Final[Paint] = ("Reflective lens preview", 0.21, 0.13, ZERO), (113, 156, 179)
_CORE: Final[Paint] = _GLASS[0], (241, 220, 159)
_DARK: Final[Paint] = _CAST[0], (64, 76, 84)


def _cord(w: World, points: list[V], r: float = 4) -> None:
    for a, b in pairwise(points):
        rod(w, a, b, r, _SEAL, n=7)


def _drive(w: World) -> None:
    """Bare envelope X -121..219, Z ±121, Y 0..779 relative to the deck."""
    base = (0, _DECK, 0)
    lathe(
        w,
        base,
        [
            (0, 119),
            (2, 121),
            (8, 121),
            (10, 119),
            (10, 68),
            (15, 66),
            (44, 64),
            (122, 43),
            (132, 42),
            (254, 42),
            (258, 39),
        ],
        _STEEL,
        48,
    )
    for i in range(4):
        a = tau * i / 4
        orbit(w, (0, 46.2, 0), Y, 101, 12, 1, _DARK, a - 0.31, 0.62, 10)
        rod(w, (101 * cos(a), 46, -101 * sin(a)), (101 * cos(a), 53, -101 * sin(a)), 8, _RIM, n=6)
    for h in (125, 240):
        orbit(w, (0, h + _DECK, 0), Y, 43, 3, 5, _RIM, n=32)
    # The pump union enters the side of the pedestal, on the DN65 axis.
    lathe(w, (0, 221, 0), [(16, 41), (62, 41), (67, 45), (86, 45), (89, 42)], _CAST, 32, Z)
    orbit(w, (0, 221, 87), Z, 38, 10, 7, _RIM, n=32)
    lathe(
        w,
        base,
        [
            (250, 37),
            (276, 37),
            (280, 50),
            (291, 50),
            (294, 60),
            (350, 60),
            (357, 66),
            (369, 66),
            (374, 48),
            (397, 48),
            (402, 44),
            (620, 44),
            (625, 40),
            (674, 40),
            (679, 37),
            (715, 37),
        ],
        _CAST,
        40,
    )
    for h, r, depth in (
        (279, 45, 7),
        (302, 61, 6),
        (344, 62, 7),
        (371, 61, 5),
        (389, 50, 12),
        (427, 46, 5),
        (584, 46, 5),
        (630, 41, 4),
    ):
        orbit(w, (0, h + _DECK, 0), Y, r, 5, depth, _RIM, n=36)
    lathe(w, base, [(431, 45), (580, 45)], _STEEL, 40)
    _bolts(w, (0, 406, 0), 55, 5, 8)
    for h in (311, 322, 333):
        orbit(w, (0, h + _DECK, 0), Y, 60, 8, 4, _STEEL, n=36)
    # Lower gearbox cover and transverse motor can.
    lathe(w, (0, 359, 0), [(37, 40), (61, 40), (65, 47), (75, 47), (79, 39)], _STEEL, 32, Z)
    _bolts(w, (0, 359, 78), 39, 4, 8, Z)
    _case(w, (77, 359, 0), (61, 89, 99), _CAST)
    _case(w, (161, 359, 0), (116, 94, 94), _STEEL)
    for x in (100, 110, 211):
        _case(w, (x, 359, 0), (4, 98, 98), _RIM if x != 110 else _SEAL)
    _head(w)
    _cord(
        w,
        [(174, 320, 0), (174, 276, 0), (155, 242, -6), (111, 221, -24), (87, 184, -31), (80, 119, -24), (64, 46, -46)],
    )
    _cord(w, [(-94, 632, 0), (-114, 606, 0), (-114, 541, 0), (-87, 488, 0), (-46, 474, 0)])


def _head(w: World) -> None:
    pivot = (0, 749, 0)
    lathe(
        w,
        pivot,
        [
            (-121, 26),
            (-116, 34),
            (-109, 34),
            (-106, 41),
            (-43, 41),
            (-39, 38),
            (46, 38),
            (52, 35),
            (108, 35),
            (116, 27),
        ],
        _STEEL,
        40,
        X,
    )
    _case(w, (-75, 749, 0), (71, 80, 85), _CAST)
    _case(w, (-75, 620, 0), (86, 129, 86), _STEEL)
    for h, d, c in ((683, 6, _SEAL), (690, 7, _RIM), (698, 8, _CAST)):
        _case(w, (-75, h, 0), (92, d, 94), c)
    rod(w, (-75, 699, 0), (-75, 722, 0), 30, _CAST, n=28)
    for x, c in ((-111, _RIM), (46, _SEAL), (53, _RIM)):
        orbit(w, (x, 749, 0), X, 36, 6, 6, c, n=32)
    for y in (719, 779):
        for z in (-32, 32):
            rod(w, (-117, y, z), (-109, y, z), 5, _RIM, n=6)
    # DN50 male spigot and thread crests. The slip ring stays inside the column.
    lathe(w, (84, 749, 0), [(0, 35), (37, 35), (41, 30), (66, 30)], _STEEL, 32)
    for i in range(7):
        orbit(w, (84, 792 + 3 * i, 0), Y, 30, 3, 1.6, _RIM, n=28)


def _nozzle(w: World) -> None:
    start = (84, _DECK + _HEIGHT, 0)
    lathe(w, start, [(-2, 33), (15, 33), (22, 28), (29, 27), (87, 15), (92, 15)], _STEEL, 36)
    lathe(w, start, [(2, 36), (13, 36)], _RIM, 6)
    orbit(w, add(start, (0, 102, 0)), Y, 12.5, 5, 26, _RIM, n=40, bevel=True)
    rod(w, add(start, (0, 91, 0)), add(start, (0, 93, 0)), 10.4, _SEAL, n=32)
    orbit(w, add(start, (0, 103, 0)), Y, 10, 1, 20, _DARK, n=36)


def _base(w: Brush) -> None:
    for x in (-259, 259):
        block(w, (x, 18, 98), (62, 36, 560), _CAST)
        for z in (-158, 353):
            rod(w, (x, 36, z), (x, 42, z), 10, _RIM, n=6)
    for z in (-103, 104, 235, 311):
        block(w, (0, 18, z), (456, 36, 44), _STEEL)
    block(w, (0, 31, 0), (248, 10, 166), _STEEL)
    for x in (-254, 254):
        for z in (-100, 138):
            _case(w, (x, 43, z), (60, 14, 62), _STEEL)
            for s in (-1, 1):
                rod(w, (x + 20 * s, 48, z), (x + 20 * s, 55, z), 5, _RIM, n=6)
    # Three optical heads stand clear of both motor covers.
    for x, z in ((-254, 138), (254, 138), (0, -140)):
        if not x:
            block(w, (0, 26, -139), (74, 20, 78), _CAST)
        rod(w, (x, 36, z), (x, 618, z), 13, _STEEL, n=20)
        lathe(w, (x, 36, z), [(0, 24), (26, 24), (29, 19), (68, 17)], _CAST, 20)
        orbit(w, (x, 576, z), Y, 14, 4, 10, _RIM, n=20)
        _lamp(w, x, z)
    for s in (-1, 1):
        rod(w, (s * 254, 200, 138), (s * 254, 41, -100), 10, _STEEL, n=16)
        rod(w, (s * 254, 256, 138), (s * 254, 43, 311), 10, _STEEL, n=16)
        _cord(
            w,
            [(s * 281, 639, 138), (s * 284, 599, 134), (s * 271, 568, 135), (s * 271, 80, 135), (s * 261, 40, 87)],
            3.5,
        )


def _lamp(w: World, x: float, z: float) -> None:
    p = (x, 610, z)
    lathe(w, p, [(0, 18), (9, 18), (16, 44), (23, 48), (54, 48), (59, 55), (69, 55), (72, 62), (77, 62)], _STEEL, 36)
    for h in (30, 39, 48):
        orbit(w, (x, 610 + h, z), Y, 49, 6, 4, _CAST, n=28)
    rod(w, (x, 687, z), (x, 689, z), 54, _SEAL, n=36)
    orbit(w, (x, 690, z), Y, 57, 11, 7, _RIM, n=40, bevel=True)
    _bolts(w, (x, 694, z), 57, 3, 6)
    for i in range(10):
        theta = i * tau / 9
        r = 0 if i == 9 else 34
        c = (x + r * cos(theta), 689, z + r * sin(theta))
        lathe(w, c, [(0, 10), (2, 10), (3, 8)], _RIM, 12)
        lathe(w, c, [(3, 8), (5, 7), (6, 4)], _GLASS, 12)
        rod(w, add(c, (0, 6, 0)), add(c, (0, 6.6, 0)), 3, _CORE, n=10)


def _pump(w: Brush) -> None:
    p = (0, 147, 265)
    lathe(
        w,
        p,
        [
            (-237, 53),
            (-232, 67),
            (-224, 72),
            (-75, 72),
            (-72, 78),
            (-55, 78),
            (-48, 60),
            (-32, 60),
            (-30, 94),
            (-24, 100),
            (32, 100),
            (40, 90),
            (44, 67),
            (75, 64),
            (81, 56),
        ],
        _CAST,
        40,
        X,
    )
    for x in (-185, 9):
        block(w, (x, 61, 265), (36, 50, 123), _CAST)
        block(w, (x, 42, 265), (64, 12, 150), _STEEL)
        for z in (205, 325):
            rod(w, (x, 47, z), (x, 57, z), 8, _RIM, n=6)
    for i in range(24):
        a = tau * i / 24
        y, z = 147 + 73 * cos(a), 265 + 73 * sin(a)
        rod(w, (-216, y, z), (-86, y, z), 4, _STEEL, n=6)
    for x, r in ((-218, 74), (-80, 75), (-30, 96), (32, 98), (75, 64)):
        orbit(w, add(p, (x, 0, 0)), X, r, 6, 9, _STEEL, n=36)
    _bolts(w, add(p, (39, 0, 0)), 84, 6, 10, X)
    _case(w, (-145, 225, 265), (90, 47, 83), _STEEL)
    _case(w, (-145, 248, 265), (96, 9, 90), _DARK)
    _cord(w, [(-145, 227, 225), (-146, 212, 162), (-155, 168, 140), (-165, 55, 121), (-110, 38, 103)])
    # Ribbed intake screen, end plate and union to the DN65 port.
    rod(w, (77, 147, 265), (190, 147, 265), 49, _DARK, n=32)
    for i in range(18):
        a = tau * i / 18
        y, z = 147 + 51 * cos(a), 265 + 51 * sin(a)
        rod(w, (78, y, z), (191, y, z), 2.6, _STEEL, n=5)
    for x in (82, 111, 137, 163, 190):
        orbit(w, (x, 147, 265), X, 53, 6, 5, _RIM, n=24)
    lathe(w, p, [(190, 56), (196, 56), (200, 49)], _STEEL, 32, X)
    lathe(w, (0, 221, 0), [(82, 37), (188, 37), (207, 45), (249, 45)], _STEEL, 32, Z)
    for z in (104, 119):
        orbit(w, (0, 221, z), Z, 47, 30, 12, _RIM, n=32, bevel=True)
    orbit(w, (0, 221, 111), Z, 48, 21, 5, _SEAL, n=32)
    _bolts(w, (0, 221, 125), 51, 5, 8, Z)


def build() -> bytes:
    """One indexed mesh for the entire freestanding fixture. Never alter live anchors."""
    w = Brush(0)
    w.part("Huaxin internal slip ring 2D assembly")
    w.scale = (0.001, 0.001, 0.001)
    _drive(w)
    _nozzle(w)
    _base(w)
    _pump(w)
    return w.geometry_binary()
