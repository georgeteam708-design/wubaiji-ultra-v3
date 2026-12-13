"""Make the six original harbour construction brushes in metres, Y up and +Z forward.

Run python -m tools.generate_landscape to update the self-contained GLBs.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from itertools import pairwise
from math import hypot, pi, sqrt
from pathlib import Path
from struct import Struct

from tools.generate_worlds import (
    RGB,
    ROCK,
    ZERO,
    Coat,
    Loop,
    Paint,
    Surface,
    V,
    Z,
    add,
    diff,
    direction,
    lathe,
    mul,
    rod,
    tint,
    unit,
)
from tools.landscape_materials import Brush
from tools.landscape_tree import BARK, grow_maple

BASE = Path(__file__).resolve().parents[1] / "assets" / "worlds" / "brush"
TILE: Coat = "Weathered ceramic", 0.0, 0.76, ZERO
LIME: Paint = ROCK, (198, 185, 160)
ASH: Paint = ROCK, (121, 117, 111)
OAK: Paint = ROCK, (104, 77, 55)
BEAM: Paint = ROCK, (67, 56, 48)
SHUTTER: Paint = TILE, (64, 86, 81)
SLATE: Paint = TILE, (53, 61, 65)
CORAL: RGB = (147, 81, 58)
GOLD: Paint = ("Aged brass", 0.73, 0.49, ZERO), (156, 126, 84)
AMBER: Paint = ("Amber panes", 0.0, 0.21, (0.105, 0.061, 0.024)), (91, 82, 72)
HONEY: Paint = ("Frosted panes", 0.0, 0.39, (0.19, 0.106, 0.058)), (212, 194, 163)
# The native importer recognises Water, Pool and similar names as physical
# catch basins. The decorative brush must not affect the stage plane or jets.
LAGOON: Paint = ("Lagoon enamel", 0.0, 0.18, ZERO), (61, 121, 133)


def _rounded(normal: V, total: V) -> V:
    """Round towards the vertex normal but keep steep folds within 17 degrees of the face."""
    projection = sum(a * b for a, b in zip(normal, total, strict=True))
    if projection <= 0:
        return normal
    tangent = diff(total, mul(normal, projection))
    length = hypot(*tangent)
    if length <= 0.30 * projection:
        return unit(total)
    return unit(add(normal, mul(tangent, 0.30 / length)))


def _soften(surface: Surface) -> None:
    """Bake smooth normals into the Brush vertex stream, welding matching corners offline."""
    vertex = Struct("<6f4H")
    totals: dict[V, V] = {}
    for x, y, z, nx, ny, nz, *_ in vertex.iter_unpack(surface.vertices):
        p = (x, y, z)
        totals[p] = add(totals.get(p, ZERO), (nx, ny, nz))

    remap: list[int] = []
    packed: dict[bytes, int] = {}
    for x, y, z, nx, ny, nz, *color in vertex.iter_unpack(surface.vertices):
        normal = _rounded((nx, ny, nz), totals[x, y, z])
        key = vertex.pack(x, y, z, *normal, *color)
        remap.append(packed.setdefault(key, len(packed)))
    surface.ids = packed
    surface.vertices = bytearray().join(packed)
    surface.indices = [remap[i] for i in surface.indices]


def prism(w: Brush, outline: Sequence[tuple[float, float]], back: float, front: float, paint: Paint) -> None:
    """Extrude a convex counterclockwise elevation along Z."""
    a = [(x, y, back) for x, y in outline]
    b = [(x, y, front) for x, y in outline]
    w.face(a[::-1], paint)
    w.span(a, b, paint, (0.87, 1.0))
    w.face(b, paint)


def block(w: Brush, p: V, size: V, paint: Paint) -> None:
    x, y, z = p
    a, b, c = mul(size, 0.5)
    prism(w, [(x - a, y - b), (x + a, y - b), (x + a, y + b), (x - a, y + b)], z - c, z + c, paint)


def _rim(y: float) -> Loop:
    h = sqrt(3) / 2
    return [(1, y, 0), (0.5, y, -h), (-0.5, y, -h), (-1, y, 0), (-0.5, y, h), (0.5, y, h)]


def _cap(w: Brush, rim: Loop, paint: Paint) -> None:
    """Vary the interior tones, leaving all shared edges level and identically tinted."""
    w.part("Surface")
    y = rim[0][1]
    core = [(0.62, y, -0.17), (-0.43, y, -0.25), (-0.09, y, 0.58)]
    light = (1.041, 0.946, 1.016)
    w.face(core, paint, light)
    for i, p in enumerate(core):
        a, b, c = rim[2 * i - 2], rim[2 * i - 1], rim[2 * i]
        w.face([a, b, core[i - 1]], paint, (1, 1, light[i - 1]))
        w.face([b, c, p], paint, (1, 1, light[i]))
        w.face([core[i - 1], b, p], paint, (light[i - 1], 1, light[i]))


def land() -> Brush:
    """Alternate recessed shelves with mineral seams running down to the waterline."""
    w = Brush(19)
    w.part("Shore")
    floor, top = _rim(-0.52), _rim(0.45)
    turf: RGB = (239, 240, 229)
    wet: RGB = (100, 123, 122)
    w.face(floor[::-1], (ROCK, wet))
    shore = w.parts[w.name][ROCK]
    # A neighbouring plot one level down meets this wall at 0.45 - 0.6 / 3.
    # Keep the rock flush through that join, carving only above it.
    ledge = [(x, y, z) for (x, _, z), y in zip(top, (0.253, 0.285, 0.26, 0.312, 0.254, 0.28), strict=True)]
    # Six exposed corners carry the whole eroded shelf. Vary both the rock's
    # setback and the thickness of the root mat without moving any join.
    profile = ((0.35, 0.116), (0.405, 0.063), (0.342, 0.154), (0.407, 0.038), (0.365, 0.123), (0.385, 0.07))
    recess = [(x * (1 - inset), y, z * (1 - inset)) for (x, _, z), (y, inset) in zip(top, profile, strict=True)]
    # Reuse the same colour at every occurrence of a point, including the turf seam.
    soil: tuple[RGB, ...] = (
        (229, 226, 218),
        (209, 217, 192),
        (238, 233, 224),
        (214, 209, 198),
        (199, 207, 203),
        (227, 229, 206),
    )
    root: RGB = (171, 168, 136)
    for i in range(6):
        a, b = ledge[i - 1], ledge[i]
        c, d = top[i], top[i - 1]
        p, q = recess[i - 1], recess[i]
        u, v = floor[i - 1], floor[i]
        left, right = soil[i - 1], soil[i]
        shore.face([u, v, b, a], [wet, wet, right, left])
        shore.face([a, b, q], [left, right, root])
        shore.face([a, q, p], [left, root, root])
        shore.face([p, q, d], [root, root, turf])
        shore.face([q, c, d], [root, turf, turf])
    _soften(shore)
    _cap(w, top, (("Meadow", 0.0, 0.93, ZERO), turf))
    return w


def water() -> Brush:
    w = Brush(19)
    w.part("Shore")
    floor, top = _rim(-0.52), _rim(0.08)
    tile: Paint = ROCK, (58, 78, 78)
    w.face(floor[::-1], tile)
    w.span(floor, top, tile, (0.66, 1))
    _cap(w, top, LAGOON)
    return w


def gables(w: Brush) -> None:
    """Stagger the clay courses. Only expose the lip of each overlapping row."""
    w.part("Pavilion / overlapping clay courses")
    for side in (-1, 1):

        def eave(t: float, s: int = side) -> tuple[float, float]:
            return -0.32 + (2 * s + 0.32) * t, 3.885 - 1.9 * t + 0.43 * t * t

        for i in range(6):
            x0, y0 = eave(i / 6)
            x1, y1 = eave((i + 1) / 6)
            cuts = [-1.71, *((j + (i % 2) / 2) * 3.42 / 8 for j in range(-3 - i % 2, 4)), 1.71]
            for a, b in pairwise(cuts):
                tile_color = tint(CORAL, w.random.uniform(0.84, 1.03) - i * 0.008)
                top = [(x0, y0, b), (x1, y1 + 0.032, b), (x1, y1 + 0.032, a), (x0, y0, a)]
                w.face(top[::side], (TILE, tile_color), (0.81, 1.02, 0.95, 0.76))
            # Dark fascia, stepped bargeboards and a single soffit under each row.
            low, high = y1 - 0.16, y0 - 0.16
            bottom = y1 if i < 5 else low
            lip = [(x1, bottom, 1.71), (x1, bottom, -1.71), (x1, y1 + 0.032, -1.71), (x1, y1 + 0.032, 1.71)]
            w.face(lip[::side], (TILE, tint(CORAL, 0.68)))
            outline = [(x0, high), (x1, low), (x1, y1 + 0.032), (x0, y0)]
            for end in (-1, 1):
                w.face([(x, y, end * 1.71) for x, y in outline[:: side * end]], (TILE, tint(CORAL, 0.78)))
            w.part("Pavilion / timber")
            w.face(
                [(x0, high, -1.71), (x1, low, -1.71), (x1, low, 1.71), (x0, high, 1.71)][::side],
                BEAM,
            )
            w.part("Pavilion / overlapping clay courses")
    rod(w, (-0.32, 3.88, -1.75), (-0.32, 3.88, 1.75), 0.085, (TILE, tint(CORAL, 0.82)), n=6)
    w.part("Pavilion / masonry")
    block(w, (1.09, 3.15, -0.79), (0.37, 1.30, 0.42), ASH)
    block(w, (1.09, 3.77, -0.79), (0.46, 0.085, 0.51), BEAM)
    block(w, (1.09, 3.86, -0.79), (0.29, 0.145, 0.34), (ROCK, (69, 66, 62)))


def _pavilion_base(w: Brush) -> None:
    """Undercut the sill and grade the stone from damp footing to sunlit coping."""
    base: Loop = []
    for y, x, z, paint in (
        (0, 1.90, 1.57, ASH),
        (0.049, 1.86, 1.535, (ROCK, (78, 81, 77))),
        (0.085, 1.79, 1.465, ASH),
        (0.224, 1.79, 1.465, (ROCK, (130, 122, 109))),
        (0.263, 1.815, 1.49, ASH),
    ):
        ring = [(x, y, -z), (-x, y, -z), (-x, y, z), (x, y, z)]
        if base:
            w.span(base, ring, paint, (0.46 if y < 0.06 else 0.73, 0.97))
        else:
            w.face(ring[::-1], paint)
        base = ring
    w.face(base, ASH)


def _wall_point(side: int, flank: bool, u: float, y: float, depth: float = 0) -> V:
    """Wall coordinates, with positive depth measured out from the lime render."""
    if flank:
        return side * (1.72 + depth), y, -side * u
    return side * u, y, side * (1.4 + depth)


def _opening(w: Brush, side: int, flank: bool, left: float, right: float, *, door: bool = False) -> None:
    """Cut a deep splayed reveal into the wall, then set timber and glass inside it."""
    bottom, top = (0.263, 2.27) if door else (0.91, 2.045)
    center = (left + right) / 2
    width = right - left

    def point(u: float, y: float, depth: float) -> V:
        return _wall_point(side, flank, u, y, depth)

    def quad(a: float, b: float, lo: float, hi: float, depth: float) -> Loop:
        return [point(a, lo, depth), point(b, lo, depth), point(b, hi, depth), point(a, hi, depth)]

    def bar(a: float, b: float, lo: float, hi: float, depth: float, *, upright: bool = False) -> None:
        # The ends join the surrounding frame, so only three sides are exposed.
        back = quad(a, b, lo, hi, -0.151)
        front = quad(a, b, lo, hi, depth)
        for j in (0, 2) if upright else (1, 3):
            w.face([back[j - 1], back[j], front[j], front[j - 1]], BEAM, (0.57, 0.57, 0.9, 0.9))
        w.face(front, OAK, (0.74, 0.78, 0.98, 0.93))

    aperture = quad(left, right, bottom, top, 0)
    inner = quad(left + 0.022, right - 0.022, bottom + 0.022, top - 0.022, -0.09)
    w.span(aperture, inner, LIME, (0.79, 0.45))
    w.part("Pavilion / front door" if door else "Pavilion / timber")
    frame = quad(left + 0.077, right - 0.077, bottom + 0.077, top - 0.077, -0.069)
    glass = quad(left + 0.086, right - 0.086, bottom + 0.086, top - 0.086, -0.145)
    w.span(inner, frame, OAK, (0.69, 1.04))
    w.span(frame, glass, BEAM, (0.93, 0.51))
    a, b = left + 0.086, right - 0.086
    if door:
        w.face(glass, (ROCK, (71, 88, 82)), (0.5, 0.52, 0.93, 0.98))
        for y in (0.46, 1.03, 1.45, 2.09):
            bar(a, b, y - 0.047, y + 0.047, -0.112)
        bar(center - 0.035, center + 0.035, bottom + 0.08, top - 0.08, -0.101, upright=True)
        for s in (-1, 1):
            w.face(
                quad(center + s * 0.036, center + s * 0.295, 1.49, 2.045, -0.137)[::s],
                AMBER,
                (0.51, 0.55, 0.95, 0.9)[::s],
            )
        lathe(w, point(b - 0.074, 1.23, -0.147), [(0, 0.025), (0.076, 0.038)], GOLD, 5, Z)
    else:
        levels = (bottom + 0.086, 1.35, 1.66, top - 0.086)
        for lo, hi in pairwise(levels):
            pane: Paint = AMBER[0], (116, 132, 137) if lo > 1.6 else (82, 78, 69)
            for x0, x1 in ((a, center), (center, b)):
                w.face(quad(x0, x1, lo, hi, -0.145), pane, (0.50, 0.64, 0.92, 0.76))
        bar(center - 0.018, center + 0.018, levels[0], levels[-1], -0.107, upright=True)
        for y in levels[1:-1]:
            bar(a, b, y - 0.013, y + 0.013, -0.114)
        w.part("Pavilion / masonry")
        sill = (0.212, 0.059, width + 0.11) if flank else (width + 0.11, 0.059, 0.212)
        block(w, point(center, bottom - 0.017, 0.011), sill, ASH)
    w.part("Pavilion / plaster")


def _facade(w: Brush, side: int, *, flank: bool) -> None:
    """Bake contact darkening into render bordering the real window openings."""
    w.part("Pavilion / plaster")
    if flank:
        gaps = ((-0.61, 0.61),)
    elif side == 1:
        gaps = ((-1.524, -0.935), (-0.814, 0.174), (0.566, 1.391))
    else:
        gaps = ((-1.24, -0.47), (0.47, 1.24))

    def point(u: float, h: float) -> V:
        return _wall_point(side, flank, u, h)

    def band(left: float, right: float, heights: tuple[tuple[float, float], ...]) -> None:
        for (lo, dark), (hi, light) in pairwise(heights):
            face = [point(left, lo), point(right, lo), point(right, hi), point(left, hi)]
            w.face(face, LIME, (dark, dark, light, light))

    half = 1.4 if flank else 1.72
    courses = ((0.263, 0.41), (0.41, 0.83), (0.91, 0.93), (2.045, 0.91), (2.45, 0.49))
    start = -half
    for left, right in gaps:
        door = not flank and side == 1 and left < 0 < right
        band(start, left, courses)
        if not door:
            band(left, right, (*courses[:2], (0.81, 0.91), (0.91, 0.51)))
        band(left, right, ((2.27 if door else 2.045, 0.74), courses[-1]))
        _opening(w, side, flank, left, right, door=door)
        start = right
    band(start, half, courses)
    if not flank:
        w.face([point(-half, 2.45), point(half, 2.45), point(-0.32 * side, 3.79)], LIME, (0.49, 0.49, 0.38))


def house() -> Brush:
    w = Brush(20)
    w.part("Pavilion / masonry")
    _pavilion_base(w)
    for z, y, width, height in ((1.63, 0.064, 1.19, 0.128), (1.49, 0.195, 1.11, 0.134)):
        block(w, (-0.32, y, z), (width, height, 0.28), ASH)
    for side in (-1, 1):
        _facade(w, side, flank=False)
        _facade(w, side, flank=True)
        w.part("Pavilion / timber")
        for sign in (-1, 1):
            block(w, (side * 1.695, 1.30, sign * 1.39), (0.101, 2.125, 0.096), OAK)
        block(w, (0, 2.364, side * 1.419), (3.54, 0.116, 0.108), BEAM)
        block(w, (side * 1.90, 2.282, 0), (0.134, 0.127, 3.43), BEAM)
        for x in (-1.54, 1.54):
            rod(w, (x, 2.376, side * 1.404), (-0.32, 3.65, side * 1.404), 0.067, OAK, n=4)
        # A vent high in each gable sits behind angled timber louvres.
        block(w, (-0.32, 2.86, side * 1.407), (0.41, 0.43, 0.071), BEAM)
        for i in range(5):
            h = 2.706 + i * 0.077
            z = side * 1.461
            w.face(
                [(-0.506, h - 0.023, z), (-0.134, h - 0.023, z), (-0.134, h + 0.025, z), (-0.506, h + 0.025, z)][
                    ::side
                ],
                OAK,
                (0.92, 0.92, 0.59, 0.59)[::side],
            )
            w.face(
                [
                    (-0.506, h + 0.025, z),
                    (-0.134, h + 0.025, z),
                    (-0.134, h + 0.043, side * 1.441),
                    (-0.506, h + 0.043, side * 1.441),
                ][::side],
                OAK,
                (1.05, 1.05, 0.66, 0.66)[::side],
            )
        zinc: Paint = GOLD[0], (80, 83, 77)
        gutter = (side * 1.934, 2.257, -1.69)
        rod(w, gutter, (gutter[0], gutter[1], 1.69), 0.062, zinc, n=6)
        elbow = (side * 1.772, 2.04, -1.238)
        heel = (elbow[0], 0.413, elbow[2])
        rod(w, (gutter[0], gutter[1], elbow[2]), elbow, 0.039, zinc, n=4)
        rod(w, elbow, heel, 0.039, zinc, n=6)
        rod(w, heel, (side * 1.907, 0.266, elbow[2]), 0.039, zinc, n=4)
    gables(w)
    return w


def _belfry_roof(w: Brush) -> None:
    """Lightly seamed metal roof over a shaded soffit, with a vent at the crown."""
    ribs = [direction(i * pi / 8) for i in range(16)]

    def fold(y: float, radius: float, lift: float) -> Loop:
        return [
            add(mul(d, radius + (lift if i % 2 else 0)), (0, y + (lift if i % 2 else 0), 0)) for i, d in enumerate(ribs)
        ]

    seat = fold(3.04, 0.50, 0)
    hem = fold(3.01, 0.96, 0.009)
    lip = fold(3.07, 0.98, 0.009)
    hip = fold(3.19, 0.78, 0.014)
    neck = fold(3.69, 0.185, 0)
    w.face(seat[::-1], BEAM)
    w.span(seat, hem, BEAM, (0.55, 1), split=True)
    w.span(hem, lip, GOLD, (0.78, 1.04), split=True)
    w.span(lip, hip, SHUTTER, (0.74, 1.05), split=True)
    w.span(hip, neck, SHUTTER, (0.96, 1.16), split=True)
    w.face(neck, SHUTTER)
    _soften(w.parts[w.name][TILE])
    lathe(w, ZERO, [(3.65, 0.19), (3.8, 0.17), (3.82, 0.22), (3.96, 0.038)], GOLD, 8)


def _belfry_window(w: Brush, angle: float) -> None:
    """Follow the taper of the stone wall with a narrow reveal and a recessed pane."""
    normal, side = direction(angle), direction(angle + pi / 2)

    def frame(half_width: float, depth: float) -> Loop:
        corners = [(-1, 0.79), (1, 0.79), (1, 1.54), (-1, 1.54)]
        return [
            add(add(mul(normal, 0.86 - 0.126 * y + depth), mul(side, s * half_width)), (0, y, 0)) for s, y in corners
        ]

    sill = frame(0.155, 0.05)
    glass = frame(0.096, 0.016)
    w.span(frame(0.155, -0.02), sill, ASH, (0.75, 1))
    w.span(sill, glass, BEAM, (1, 0.58))
    w.face(glass, AMBER, (0.87, 0.87, 0.48, 0.48))


def tower() -> Brush:
    w = Brush(21)
    w.part("Tide bell / bastion")
    lathe(w, ZERO, [(0, 1.31), (0.095, 1.24), (0.14, 1.11)], (ROCK, (97, 92, 90)), 8, phase=pi / 8)
    lathe(w, ZERO, [(0.12, 1.08), (0.24, 1.08), (0.33, 0.91)], ASH, 8, phase=pi / 8)
    lathe(w, ZERO, [(0.26, 0.91), (0.51, 0.86), (1.8, 0.68), (2.15, 0.89)], LIME, 8, phase=pi / 8)
    for height, radius in ((0.44, 0.9), (1.71, 0.74), (2.11, 0.95)):
        lathe(w, ZERO, [(height, radius), (height + 0.075, radius)], ASH, 8, phase=pi / 8)
    for j in range(4):
        _belfry_window(w, j * pi / 2)
    w.part("Tide bell / gallery")
    lathe(w, ZERO, [(2.17, 0.98), (2.31, 1.04), (2.37, 0.89)], SLATE, 8, phase=pi / 8)
    lathe(w, ZERO, [(2.34, 0.66), (3.06, 0.66)], AMBER, 8, phase=pi / 8)
    for j in range(8):
        d = direction((j + 0.5) * pi / 4)
        rod(w, add(mul(d, 0.68), (0, 2.34, 0)), add(mul(d, 0.68), (0, 3.06, 0)), 0.045, BEAM, n=4)
        foot = add(mul(d, 1.05), (0, 0.13, 0))
        head = add(mul(d, 0.78), (0, 0.71, 0))
        rod(w, foot, head, 0.105, ASH, 0.05, 4)
    w.part("Tide bell / folded copper")
    _belfry_roof(w)
    return w


def tree() -> Brush:
    w = Brush(22)
    grow_maple(w)
    _soften(w.parts["Maple / scaffold and twigs"][BARK])
    return w


def _bridge_rise(x: float) -> float:
    return 0.45 + 0.86 * (1 - (x / 5) ** 2)


def _bridge_section(x: float, side: int) -> Loop:
    """Step the arch ring, recessed spandrel and coping back inside the original span."""
    y = _bridge_rise(x)
    flare = (x / 5) ** 4
    under = y - 0.46 - 0.61 * flare
    section = [
        (under, 1.40),
        (under + 0.215 + 0.25 * flare, 1.45),
        (y - 0.185, 1.36),
        (y - 0.125, 1.5),
        (y, 1.5),
        (y, 1.08),
    ]
    return [(x, h, side * (1.5 if abs(x) == 5 else width)) for h, width in section]


def _deck_bay(w: Brush, a: Loop, b: Loop, c: Loop, d: Loop) -> None:
    """Split the travel surface into weathered cross planks, sharing the kerb edges."""

    def seams(p: V, q: V) -> Loop:
        if abs(p[0]) == 5 or abs(q[0]) == 5:
            return [p, q]
        return [p, add(mul(p, 2 / 3), mul(q, 1 / 3)), add(mul(p, 1 / 3), mul(q, 2 / 3)), q]

    left, right = seams(a[-1], c[-1]), seams(b[-1], d[-1])
    if len(left) == 2:
        # Keep a full-width transverse stone at the landing, with a dark bedding joint.
        shade = (0.82, 0.82, 0.57, 0.57) if a[0][0] == -5 else (0.57, 0.57, 0.82, 0.82)
        w.face([left[0], right[0], right[1], left[1]], ASH, shade)
    else:
        w.part("Moonwalk / deck")
        for (u, v), (p, q) in zip(pairwise(left), pairwise(right), strict=True):
            timber: Paint = ROCK, tint((166, 128, 91), w.random.uniform(0.86, 1.07))
            w.face([u, p, q, v], timber, (0.64, 0.73, 1.03, 1.0))
        w.part("Moonwalk / arch")
    for side, outer, inner, strip in ((-1, a[4], c[4], left), (1, b[4], d[4], right)):
        # The terminal kerbs taper to a single point at the bank.
        if inner != strip[-1]:
            w.face([outer, strip[-1], inner][::-side], ASH, (0.78, 0.91, 0.77))
        for u, v in pairwise(strip):
            if outer != u:
                w.face([outer, u, v][::-side], ASH, (0.78, 0.91, 0.91))


def _bridge_arch(w: Brush) -> None:
    # An odd number of bays puts the central keystone directly beneath the lamps.
    stations = [-5, *(4.72 * i / 13 for i in range(-13, 14, 2)), 5]
    road = [(_bridge_section(x, -1), _bridge_section(x, 1)) for x in stations]
    for end, (a, b) in ((-1, road[0]), (1, road[-1])):
        for j in range(4):
            w.face([a[j], a[j + 1], b[j + 1], b[j]][::end], ASH)
    for i, ((a, b), (c, d)) in enumerate(pairwise(road)):
        stone: Paint = ROCK, (176, 154, 125) if i == 7 else tint((151, 133, 104), w.random.uniform(0.79, 1.11))
        for side, start, stop in ((-1, a, c), (1, b, d)):
            for j, paint in enumerate((stone, ASH, (ROCK, (73, 70, 66)), (ROCK, (120, 113, 102)))):
                # The apron flares at each landing, so these quads are not planar.
                face = [start[j], start[j + 1], stop[j + 1], stop[j]][::-side]
                shades = [0.58, 0.94, 1.0, 0.71][::-side]
                w.face(face[:3], paint, shades[:3])
                w.face([face[0], face[2], face[3]], paint, (shades[0], shades[2], shades[3]))
        w.face([b[0], a[0], c[0], d[0]], ASH, (0.68, 0.68, 0.68, 0.68))
        _deck_bay(w, a, b, c, d)
    for side in (-1, 1):
        # A tapered key with a brass face locks into the dark
        # reveal on each side of the crown, inside the existing clearance.
        back, front = sorted((side * 1.32, side * 1.476))
        outline = [(0, 0.75), (0.18, 0.82), (0.26, 1.19), (-0.26, 1.19), (-0.18, 0.82)]
        prism(w, outline, back, front, (ROCK, (164, 148, 119)))
        back, front = sorted((side * 1.461, side * 1.499))
        prism(w, [(0, 0.85), (0.137, 1.01), (0, 1.15), (-0.137, 1.01)], back, front, (GOLD[0], (135, 86, 37)))
        x = side * 4.33
        block(w, (x, -0.215, 0), (0.99, 0.75, 2.93), ASH)
        block(w, (x, 0.222, 0), (1.12, 0.16, 2.98), (ROCK, (138, 130, 118)))
        # Projecting quoins on the springing line knit the vault into each bank.
        for edge in (-1, 1):
            z = edge * 1.368
            p = x - side * 0.55
            block(w, (p, -0.24, z), (0.405, 0.71, 0.263), (ROCK, (90, 91, 83)))
            block(w, (p, 0.142, z), (0.48, 0.111, 0.237), (ROCK, (129, 122, 108)))


def _bridge_post(w: Brush, x: float, y: float, z: float, *, lit: bool) -> None:
    def square(h: float, r: float) -> Loop:
        return [(x + r, y + h, z - r), (x - r, y + h, z - r), (x - r, y + h, z + r), (x + r, y + h, z + r)]

    foot = square(-0.065, 0.100)
    stem = square(0.108, 0.039)
    head = square(0.824, 0.035)
    cap = square(0.879, 0.064)
    iron: Paint = GOLD[0], (67, 71, 67)
    w.span(foot, stem, iron, (0.68, 0.85))
    w.span(stem, head, iron, (0.81, 1.04))
    w.span(head, cap, GOLD, (0.61, 0.88))
    if lit:
        globe = square(0.923, 0.085)
        collar = square(1.134, 0.106)
        eave = square(1.167, 0.128)
        w.span(cap, globe, iron)
        w.span(collar, eave, iron)

        def divisions(ring: Loop, index: int) -> Loop:
            # Split each side into two narrow corner bars and a frosted centre.
            a, b = ring[index - 1], ring[index]
            return [a, add(mul(a, 0.926), mul(b, 0.074)), add(mul(a, 0.074), mul(b, 0.926)), b]

        for i in range(4):
            lower, upper = divisions(globe, i), divisions(collar, i)
            for j, material in enumerate((iron, HONEY, iron)):
                w.face([lower[j], lower[j + 1], upper[j + 1], upper[j]], material, (0.76, 0.83, 0.65, 0.63))
            w.face([eave[i - 1], eave[i], (x, y + 1.275, z)], SLATE, (0.79, 0.8, 1.09))
    else:
        w.face(cap, GOLD)


def _handrail(w: Brush, tops: Loop, offset: float, r: float, paint: Paint) -> None:
    """A continuous rail needs end caps only at the two landings."""
    sections = [[(x, y + offset + dy, z + dz) for dy, dz in ((r, 0), (0, r), (-r, 0), (0, -r))] for x, y, z in tops]
    w.face(sections[0][::-1], paint)
    w.face(sections[-1], paint)
    for a, b in pairwise(sections):
        w.span(a, b, paint, (0.89, 1))


def bridge() -> Brush:
    w = Brush(23)
    w.part("Moonwalk / arch")
    _bridge_arch(w)
    for s in (-1, 1):
        w.part("Moonwalk / gilt balustrades")
        z = 1.316 * s
        tops = []
        for i in range(-3, 4):
            x = i * 4.72 / 3
            y = _bridge_rise(x)
            tops.append((x, y + 0.864, z))
            _bridge_post(w, x, y, z, lit=i in (-3, 0, 3))
        _handrail(w, tops, -0.416, 0.024, (GOLD[0], (76, 78, 71)))
        w.part("Moonwalk / handrail")
        _handrail(w, tops, 0, 0.043, OAK)
    return w


BRUSHES = (house, tower, tree, bridge, land, water)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=BASE)
    out = parser.parse_args().out
    out.mkdir(parents=True, exist_ok=True)
    for make in BRUSHES:
        (out / f"{make.__name__}.glb").write_bytes(make().binary())


if __name__ == "__main__":
    main()
