"""OASE-inspired twin pump show rig, based on the 45076 and Comet Prec 30-30.

https://www.oase-professional.com/en/family/product/p/45076-multi-directional-drive-xl-2d-dmx-02-int.html
The four independent lamp mounts are an original stage adaptation, not the
manufacturer's 45077 lighting accessory. Bearing positions and pump plumbing are
illustrative. All geometry is authored in mm and converted once at export.
"""

from __future__ import annotations

from itertools import pairwise
from math import cos, sin, tau
from typing import Final

from tools.generate_worlds import ZERO, Coat, Paint, V, World, X, Y, Z, add, cross, lathe, mul, orbit, rod, unit
from tools.stage_fittings import _case as housing

_CENTER: Final = -185.0
_THREAD: Final = 30.0
_LIP: Final = 884.0 + 550.0 - _THREAD
_AXLE: Final = 759.0
_LAMP_Y: Final = 774.0
_CENTERS: Final = ((325, 600), (-395, 600), (-395, -600), (325, -600))
PIVOT: Final = (_CENTER / 1000, _AXLE / 1000, 0.0)
LAMP_PIVOTS: Final = tuple((x / 1000, _LAMP_Y / 1000, z / 1000) for x, z in _CENTERS)
LAMP_ARM: Final = 0.224
LENS_RADIUS: Final = 0.072
OUTLET: Final = (_CENTER / 1000, _LIP / 1000, 0.0)

_INOX: Final[Paint] = ("Brushed 316Ti", 0.76, 0.34, ZERO), (194, 199, 204)
_EDGE: Final[Paint] = ("Turned stainless", 0.82, 0.226, ZERO), (222, 226, 227)
_CAST: Final[Paint] = ("Cast steel", 0.64, 0.42, ZERO), (113, 125, 133)
_BLACK: Final[Paint] = ("Black polymer", 0.08, 0.42, ZERO), (32, 36, 42)
_CABLE: Final[Paint] = _BLACK[0], (17, 21, 26)
_GLASS: Final[Paint] = ("Reflective lens preview", 0.30, 0.14, ZERO), (157, 190, 198)
_DIODE: Final[Paint] = _GLASS[0], (227, 235, 218)


class _Rig(World):
    def __init__(self, detail: bool) -> None:
        super().__init__(45076)
        self.scale = (0.001, 0.001, 0.001)
        self.detail = detail
        self.part("0")


def _screw(w: _Rig, p: V, axis: V, r: float = 7) -> None:
    if not w.detail:
        return
    lathe(w, p, [(-1, r * 1.32), (1.5, r * 1.32)], _CAST, 10, axis)
    lathe(w, p, [(1, r), (r * 0.72, r), (r * 0.91, 0.84 * r)], _EDGE, 6, axis)


def _line(w: _Rig, path: list[V], radius: float, paint: Paint, n: int = 10) -> None:
    """A continuous swept hose. Average the tangents at each bend."""
    n = n if w.detail else min(n, 8)
    previous = []
    side = Y
    for i, point in enumerate(path):
        a, b = path[max(0, i - 1)], path[min(len(path) - 1, i + 1)]
        tangent = unit((b[0] - a[0], b[1] - a[1], b[2] - a[2]))
        up = unit(cross(tangent, side))
        side = cross(up, tangent)
        rim = [
            add(point, add(mul(side, radius * cos(tau * j / n)), mul(up, radius * sin(tau * j / n)))) for j in range(n)
        ]
        if previous:
            w.span(previous, rim, paint, split=True)
        previous = rim


def _frame(w: _Rig) -> None:
    # Folded long channels and the four independently levelled feet.
    for s in (-1, 1):
        z = 498 * s
        housing(w, (-30, 139, z), (1360, 115, 74), _INOX)
        housing(w, (-30, 86, z), (1360, 9, 89), _EDGE)
        housing(w, (-30, 192, z), (1360, 9, 89), _EDGE)
        for x in (-625, 565):
            foot = s * 466
            lathe(w, (x, 0, foot), [(0, 42), (15, 42), (22, 37), (26, 24)], _BLACK, 24 if w.detail else 8)
            lathe(w, (x, 20, foot), [(0, 15), (9, 15), (10, 10), (71, 10)], _EDGE, 16 if w.detail else 8)
            lathe(w, (x, 62, foot), [(0, 20), (16, 20)], _CAST, 6)
            housing(w, (x, 81, z), (121, 11, 89), _INOX)
            for dx in (-44, 44):
                _screw(w, (x + dx, 105, z + 37 * s), mul(Z, s))
    for x in (-625, 565):
        housing(w, (x, 140, 0), (113, 113, 956), _INOX)
        # Trestle legs taper inward on the transverse plane, leaving the lower bay open.
        for s in (-1, 1):
            rings = []
            for h, offset, width in ((170, 448, 153), (253, 410, 144), (711, 81, 134), (805, 39, 119)):
                rings.append(
                    [(x + a * width / 2, h, s * offset - b * 79) for a, b in ((1, 1), (-1, 1), (-1, -1), (1, -1))]
                )
            for lo, hi in pairwise(rings):
                w.span(lo, hi, _INOX, (0.82, 1))
            w.face(rings[-1], _INOX)
            housing(w, (x, 202, s * 457), (125, 87, 29), _INOX)
            for dx in (-43, 43):
                _screw(w, (x + dx, 225, 472 * s), mul(Z, s))
        housing(w, (x, _AXLE, 0), (122, 152, 197), _INOX)
        housing(w, (x, _AXLE + 80, 0), (123, 9, 199), _EDGE)
        for dx in (-45, 45):
            for dz in (-77, 77):
                _screw(w, (x + dx, _AXLE + 84, dz), Y)
    for x in (-268, -102):
        housing(w, (x, 204, 488), (45, 37, 64), _INOX)
    housing(w, (-185, 222, 488), (278, 12, 104), _CAST)
    housing(w, (-185, 283, 489), (255, 120, 89), _BLACK)
    housing(w, (-185, 283, 532), (250, 110, 8), _CABLE)
    for x in (-294, -76):
        for y in (248, 318):
            _screw(w, (x, y, 536), Z, 3.8)


def _cradle(w: _Rig) -> None:
    w.part("1")
    # Hollow octagonal swing frame with clipped corners and a return at the upper lip.
    rings = []
    for height, offset in ((614, 34), (618, 38), (727, 38), (731, 34), (731, -34), (727, -38), (618, -38), (614, -34)):
        q = (2**0.5 - 1) * offset
        points = (
            (370 + q, 260 + offset),
            (460 + offset, 170 + q),
            (460 + offset, -170 - q),
            (370 + q, -260 - offset),
            (-430 - q, -260 - offset),
            (-520 - offset, -170 - q),
            (-520 - offset, 170 + q),
            (-430 - q, 260 + offset),
        )
        rings.append([(x, height, z) for x, z in points])
    for i, ring in enumerate(rings):
        w.span(rings[i - 1], ring, _EDGE if i in (1, 3, 5, 7) else _INOX)
    for s in (-1, 1):
        x = -625 if s < 0 else 565
        w.part("1")
        housing(w, (x - s * 105, 737, 0), (73, 95, 126), _CAST)
        axis = mul(X, s)
        lathe(
            w,
            (x, _AXLE, 0),
            [(-157, 43), (-99, 43), (-97, 57), (-87, 57), (-84, 48), (64, 48), (66, 54), (74, 54)],
            _EDGE,
            32 if w.detail else 12,
            axis,
        )
        w.part("0")
        orbit(w, (x + 62 * s, _AXLE, 0), axis, 64, 24, 14, _CAST, n=32 if w.detail else 10)
        for j in range(6):
            a = j * tau / 6
            _screw(w, (x + 69 * s, _AXLE + 64 * cos(a), 64 * sin(a)), axis, 5)
    # Two feed collars pierce the external pillow blocks.
    for x, sign in ((-746.5, -1), (691, 1)):
        orbit(w, (x - sign * 31, _AXLE, 0), X, 41.5, 7, 62, _EDGE, n=36 if w.detail else 10)
        for j in range(6 if w.detail else 0):
            orbit(w, (x - sign * (4 + j * 3), _AXLE, 0), X, 44.7, 2, 1.4, _CAST, n=24)
    w.part("1")
    for z in (-203, 203):
        housing(w, (_CENTER, 745, z), (157, 30, 143), _EDGE)
        housing(w, (_CENTER, 782, z), (111, 101, 113), _INOX)
        for dx in (-65, 65):
            for dz in (-53, 53):
                _screw(w, (_CENTER + dx, 755, z + dz), Y)
    w.part("2")
    lathe(
        w,
        (_CENTER, _AXLE, 0),
        [(-264, 52), (-110, 52), (-99, 86), (-74, 95), (74, 95), (99, 86), (110, 52), (264, 52)],
        _INOX,
        40 if w.detail else 12,
        Z,
    )
    for s in (-1, 1):
        orbit(w, (_CENTER, _AXLE, 117 * s), Z, 66, 26, 13, _CAST, n=32 if w.detail else 10)
    lathe(
        w, (_CENTER, 810, 0), [(0, 70), (27, 70), (41, 58), (61, 58), (63, 68), (74, 68)], _EDGE, 48 if w.detail else 12
    )
    w.part("1")
    # Compact axial motor and guard on the rocking cross member.
    housing(w, (118, 686, 0), (464, 20, 169), _INOX)
    housing(w, (82, 674, 0), (108, 31, 491), _CAST)
    for x in (215, 303):
        housing(w, (x, 695, 0), (22, 28, 132), _CAST)
    for x in (-79, 170, 325):
        for z in (-74, 74):
            _screw(w, (x, 696, z), Y, 5.3)
    housing(w, (68, 737, 0), (250, 86, 150), _INOX)
    lathe(w, (178, 736, 0), [(0, 62), (12, 65), (150, 65), (157, 60)], _CAST, 28 if w.detail else 10, X)
    for x in (204, 300, 324):
        orbit(w, (x, 736, 0), X, 65, 7, 9, _EDGE, n=28 if w.detail else 10)
    w.part("0")
    housing(w, (634, 274, -70), (72, 216, 142), _INOX)
    housing(w, (697, 296, -70), (99, 198, 212), _BLACK)
    for j in range(8):
        housing(w, (695, 221 + j * 21, -70), (100, 7, 220), _CAST)
    housing(w, (664, 557, 0), (48, 477, 103), _CAST)
    housing(w, (689, 540, 0), (5, 402, 78), _BLACK)
    for y in (377, 620):
        for z in (-30, 30):
            _screw(w, (691, y, z), X, 5)


def _nozzle(w: _Rig) -> None:
    """Comet Prec 30-30, 95 x 550 mm with a genuinely open 30 mm bore."""
    w.part("2")
    n = 48 if w.detail else 12
    base = _LIP - 550
    rings = []
    for h, r in (
        (0, 43),
        (34, 43),
        (36, 47.5),
        (182, 47.5),
        (184, 47.5),
        (255, 47.5),
        (259, 42),
        (355, 42),
        (357, 42),
        (421, 42),
        (422, 35),
        (430, 30),
        (548, 30),
        (550, 29),
        (550, 15),
        (482, 15),
        (36, 31),
        (0, 31),
        (0, 43),
    ):
        rings.append([(_CENTER + r * cos(tau * i / n), base + h, -r * sin(tau * i / n)) for i in range(n)])
    for i, (a, b) in enumerate(pairwise(rings)):
        paint = _EDGE if i in (3, 4, 5, 7, 8, 9, 13) else _CABLE if i > 13 else _BLACK
        w.span(a, b, paint)
    if w.detail:
        # The sealing bands surround the stem, leaving the exit entirely open.
        orbit(w, (_CENTER, base + 40, 0), Y, 48, 5, 9, _EDGE, n=40)
        orbit(w, (_CENTER, base + 269, 0), Y, 43, 4, 6, _CAST, n=40)
        for i in range(8):
            angle = tau * i / 8
            _screw(w, (_CENTER + 58 * cos(angle), 884, 58 * sin(angle)), Y, 4.8)


def _socket(w: _Rig, x: int, z: int, outer: int) -> None:
    """Fixed outrigger, rocking X yoke and Z spindle in the moving cradle."""
    side = 1 if z > 0 else -1
    w.part("0")
    housing(w, (x, 194, side * 555), (337, 24, 150), _INOX)
    for sign in (-1, 1):
        leg = x + sign * 143
        housing(w, (leg, 478, z), (31, 570, 39), _INOX)
        housing(w, (leg, 213, z), (53, 22, 55), _CAST)
        housing(w, (leg, _LAMP_Y, z), (39, 57, 53), _CAST)
        _screw(w, (leg, 208, side * 515), Y, 5.3)
        if w.detail:
            housing(w, (leg, 479, z + side * 20), (15, 493, 4), _CAST)
            rod(w, (leg, 204, side * 505), (leg, 330, z), 8, _EDGE, n=10)
            for y in (265, 700):
                _screw(w, (leg, y, z + side * 21), mul(Z, side), 4)
            orbit(w, (leg + sign * 20, _LAMP_Y, z), X, 19, 9, 7, _EDGE, n=20)
    w.part(str(outer))
    for sign in (-1, 1):
        housing(w, (x + sign * 109, _LAMP_Y, z), (18, 26, 210), _INOX)
        housing(w, (x, _LAMP_Y, z + sign * 98), (208, 26, 18), _INOX)
        rod(w, (x + sign * 106, _LAMP_Y, z), (x + sign * 168, _LAMP_Y, z), 14, _EDGE, n=20 if w.detail else 8)
        if w.detail:
            orbit(w, (x, _LAMP_Y, z + sign * 92), Z, 18, 11, 21, _CAST, n=20)
            for dx in (-91, 91):
                _screw(w, (x + dx, _LAMP_Y + 13, z + sign * 98), Y, 4)
    w.part(str(outer + 1))
    center = (x, _LAMP_Y, z)
    rod(w, (x, _LAMP_Y, z - 111), (x, _LAMP_Y, z + 111), 13, _EDGE, n=18 if w.detail else 8)
    lathe(
        w,
        center,
        [(-21, 23), (-12, 28), (15, 28), (24, 20), (117, 20), (123, 43), (134, 43)],
        _CAST,
        24 if w.detail else 8,
    )
    if w.detail:
        for y in (805, 877):
            orbit(w, (x, y, z), Y, 21, 5, 6, _EDGE, n=24)
        _line(
            w,
            [(x, 911, z), (x + 25, 886, z - 13), (x + 32, 839, z - 21), (x + 18, 798, z - 7), (x, 782, z)],
            4.2,
            _CABLE,
        )


def _lighting(w: _Rig) -> None:
    for index, (x, z) in enumerate(_CENTERS):
        _socket(w, x, z, 10 + index * 4)
        lathe(w, (x, 900, z), [(0, 50), (5, 57), (18, 59), (76, 79), (83, 92), (85, 92)], _INOX, 40 if w.detail else 12)
        orbit(w, (x, 992, z), Y, 82, 20, 16, _EDGE, n=48 if w.detail else 12, bevel=w.detail)
        if not w.detail:
            lathe(w, (x, 984, z), [(0, 72), (14, 72)], _GLASS, 12)
            continue
        for h, r in ((930, 66), (946, 72), (962, 77)):
            orbit(w, (x, h, z), Y, r, 8, 5, _CAST, n=28)
        # Recess seven triads of emitters behind a stainless rim.
        lathe(w, (x, 984, z), [(0, 72), (4, 72)], _GLASS, 40)
        for j in range(8):
            t = tau * j / 8
            _screw(w, (x + 82 * sin(t), 996.5, z + 82 * cos(t)), Y, 3.7)
        for j in range(7):
            t = tau * j / 6
            radius = 0 if j == 6 else 47
            for k in range(3):
                u = t + tau * k / 3
                q = (x + radius * sin(t) + 11 * sin(u), 988, z + radius * cos(t) + 11 * cos(u))
                lathe(w, q, [(0, 9.4), (5, 9.4), (8, 8.2)], _CAST, 12)
                lathe(w, add(q, (0, 7.9, 0)), [(0, 7), (1, 5.7), (2.1, 2.9)], _DIODE, 12)


def _installation(w: _Rig) -> None:
    """Two estimated inline pump units on a separate internal skid."""
    w.part("0")
    for x in (-334, 274):
        housing(w, (x, 127, 0), (240, 40, 953), _CAST)
        for z in (-182, 81):
            housing(w, (x, 175, z), (193, 70, 48), _INOX)
        lathe(
            w,
            (x, 270, 0),
            [
                (-323, 76),
                (-311, 91),
                (-288, 96),
                (-62, 96),
                (-47, 85),
                (-21, 82),
                (0, 103),
                (12, 116),
                (82, 116),
                (98, 103),
                (124, 66),
                (165, 64),
            ],
            _CAST,
            32 if w.detail else 12,
            Z,
        )
        for z, r in ((-288, 96), (-72, 96), (5, 115), (85, 115), (161, 67)):
            orbit(w, (x, 270, z), Z, r, 10, 12, _EDGE, n=32 if w.detail else 10)
        for i in range(16 if w.detail else 0):
            angle = tau * i / 16
            p = (x + 97 * cos(angle), 270 + 97 * sin(angle), -276)
            rod(w, p, add(p, (0, 0, 193)), 5.5, _INOX, n=5)
        lathe(w, (x, 270, 164), [(0, 61), (109, 61), (117, 53)], _BLACK, 28 if w.detail else 10, Z)
        for i in range(8 if w.detail else 0):
            orbit(w, (x, 270, 170 + 14 * i), Z, 61, 7, 5, _INOX, n=24)
        for i in range(10 if w.detail else 0):
            angle = tau * i / 10
            p = (x + 61 * cos(angle), 270 + 61 * sin(angle), 170)
            rod(w, p, add(p, (0, 0, 102)), 3.2, _EDGE, n=5)
        sign = 1 if x > 0 else -1
        _line(
            w,
            [
                (x, 348, 49),
                (x + sign * 7, 420, 49),
                (x + sign * 38, 466, 45),
                (x + sign * 90, 485, 38),
                (x + sign * 198, 492, 29),
                (x + sign * 263, 526, 14),
                (x + sign * 299, 613, 0),
                (x + sign * 306, _AXLE, 0),
            ],
            43,
            _CAST,
            22,
        )
        orbit(w, (x, 395, 49), Y, 50, 25, 15, _EDGE, n=28 if w.detail else 10)
        _line(
            w,
            [(x, 297, -292), (x + 51, 231, -340), (x + 113, 163, -370), (528, 172, -353), (618, 248, -146)],
            8,
            _CABLE,
        )
    _line(
        w,
        [(-58, 292, 490), (81, 276, 484), (287, 256, 469), (500, 252, 454), (606, 264, 381), (671, 302, 8)],
        7,
        _CABLE,
    )


def assembly(*, detail: bool) -> tuple[World, dict[Coat, bytearray]]:
    """Batch by finish while retaining disjoint indices at every bearing."""
    w = _Rig(detail)
    _frame(w)
    _cradle(w)
    _nozzle(w)
    _lighting(w)
    _installation(w)
    merged = World(45076)
    merged.part("OASE MDD XL 2D / four-lamp stage adaptation")
    owners: dict[Coat, bytearray] = {}
    for node, part in w.parts.items():
        for coat, surface in part.items():
            target = merged.surface(coat)
            ids = owners.setdefault(coat, bytearray())
            offset = len(ids)
            target.vertices.extend(surface.vertices)
            target.indices.extend(offset + i for i in surface.indices)
            ids.extend(bytes([int(node)]) * len(surface.ids))
    return merged, owners


def build() -> bytes:
    """Return a stationary workshop model with the same neutral bind pose."""
    return assembly(detail=True)[0].binary()
