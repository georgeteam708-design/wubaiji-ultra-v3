"""Make the six original harbour construction brushes in metres, Y up and +Z forward.

Run python -m tools.generate_landscape to update the self-contained GLBs.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence
from itertools import pairwise
from math import cos, pi, sin, sqrt, tau
from pathlib import Path

from tools.generate_worlds import (
    GOLD,
    HONEY,
    RGB,
    ROCK,
    TILE,
    ZERO,
    Loop,
    Paint,
    V,
    World,
    Z,
    add,
    blade,
    bough,
    direction,
    lathe,
    mul,
    rod,
    tint,
)

BASE = Path(__file__).resolve().parents[1] / "assets" / "worlds" / "brush"
LIME: Paint = ROCK, (255, 231, 185)
ASH: Paint = ROCK, (142, 136, 135)
OAK: Paint = ROCK, (123, 69, 46)
BEAM: Paint = ROCK, (76, 50, 51)
SHUTTER: Paint = TILE, (29, 133, 142)
SLATE: Paint = TILE, (34, 76, 99)
CORAL: RGB = (219, 80, 48)
AMBER: Paint = ("Amber panes", 0.08, 0.22, (0.86, 0.32, 0.054)), (255, 204, 103)
# The native importer recognises Water, Pool and similar names as physical
# catch basins. The decorative brush must not affect the stage plane or jets.
LAGOON: Paint = ("Lagoon enamel", 0.23, 0.14, (0.002, 0.07, 0.13)), (40, 186, 200)


def prism(w: World, outline: Sequence[tuple[float, float]], back: float, front: float, paint: Paint) -> None:
    """Extrude a convex counterclockwise elevation along Z."""
    a = [(x, y, back) for x, y in outline]
    b = [(x, y, front) for x, y in outline]
    w.face(a[::-1], paint)
    w.span(a, b, paint, (0.87, 1.0))
    w.face(b, paint)


def block(w: World, p: V, size: V, paint: Paint) -> None:
    x, y, z = p
    a, b, c = mul(size, 0.5)
    prism(w, [(x - a, y - b), (x + a, y - b), (x + a, y + b), (x - a, y + b)], z - c, z + c, paint)


def tile(top: float, cap: Paint, bank: Sequence[tuple[float, Paint]]) -> World:
    """An unbroken unit hexagon. Keep identical edge vertices on neighbouring tiles."""
    w = World(19)
    w.part("Shore")
    h = sqrt(3) / 2

    def rim(y: float) -> Loop:
        return [(1, y, 0), (0.5, y, -h), (-0.5, y, -h), (-1, y, 0), (-0.5, y, h), (0.5, y, h)]

    edge = rim(-0.52)
    w.face(edge[::-1], bank[0][1])
    for height, paint in bank:
        after = rim(height)
        w.span(edge, after, paint, (0.66, 1))
        edge = after
    w.part("Surface")
    center = (0.16, top, -0.12)
    for i in range(6):
        w.face([edge[i - 1], edge[i], center], cap, (1, 1, 1.13 if i in (1, 4) else 1.04))
    return w


def land() -> World:
    sod: Paint = ROCK, (133, 193, 93)
    return tile(0.45, sod, [(0.17, (ROCK, (141, 94, 70))), (0.34, (ROCK, (209, 151, 95))), (0.45, sod)])


def water() -> World:
    return tile(0.08, LAGOON, [(0.08, (ROCK, (26, 97, 123)))])


def gables(w: World) -> None:
    w.part("Pavilion / overlapping clay courses")
    for side in (-1, 1):

        def eave(t: float, s: int = side) -> tuple[float, float]:
            return -0.32 + (2 * s + 0.32) * t, 3.73 - 1.9 * t + 0.43 * t * t

        for i in range(5):
            x0, y0 = eave(i / 5)
            x1, y1 = eave(min(1, (i + 1.22) / 5))
            outline = [(x0, y0 - 0.12), (x1, y1 - 0.13), (x1, y1), (x0, y0)]
            prism(w, outline[::side], -1.71, 1.71, (TILE, tint(CORAL, 1.11 - i * 0.058)))
        block(w, (side * 1.90, 2.13, 0), (0.16, 0.13, 3.43), BEAM)
    rod(w, (-0.32, 3.72, -1.75), (-0.32, 3.72, 1.75), 0.102, (TILE, (177, 60, 45)), n=8)
    for z in (-1.68, 1.68):
        lathe(w, (-0.32, 3.71, z), [(0, 0.088), (0.095, 0.11), (0.27, 0.022)], GOLD, 6)
    block(w, (1.09, 3.10, -0.79), (0.42, 1.20, 0.49), LIME)
    block(w, (1.09, 3.64, -0.79), (0.52, 0.13, 0.57), OAK)
    block(w, (1.09, 3.74, -0.79), (0.37, 0.10, 0.43), BEAM)


def arch(w: World, radius: float, z: float, paint: Paint) -> None:
    center = -0.32
    points = [(center - radius, 0.18), (center + radius, 0.18)]
    points.extend((center + radius * cos(i * pi / 8), 1.38 + radius * sin(i * pi / 8)) for i in range(9))
    prism(w, points, 1.39, z, paint)


def house() -> World:
    w = World(20)
    w.part("Pavilion / masonry")
    block(w, (0, 0.15, 0), (3.66, 0.30, 3.02), ASH)
    prism(w, [(-1.72, 0.22), (1.72, 0.22), (1.72, 2.26), (-0.32, 3.65), (-1.72, 2.26)], -1.4, 1.4, LIME)
    for side in (-1, 1):
        for sign in (-1, 1):
            block(w, (side * 1.67, 1.21, sign * 1.38), (0.15, 1.95, 0.15), OAK)
        block(w, (0, 2.09, side * 1.43), (3.63, 0.115, 0.13), BEAM)
        block(w, (side * 1.75, 1.17, 0), (0.08, 0.92, 1.2), BEAM)
        block(w, (side * 1.79, 1.17, 0), (0.045, 0.73, 1.03), AMBER)
        block(w, (side * 1.82, 1.17, 0), (0.032, 0.8, 0.064), OAK)
        block(w, (side * 1.82, 1.24, 0), (0.032, 0.064, 1.08), OAK)
    gables(w)
    w.part("Pavilion / front door and roundel")
    for r, z, coat in ((0.53, 1.49, BEAM), (0.445, 1.51, SHUTTER), (0.35, 1.52, SLATE)):
        arch(w, r, z, coat)
    for z, y in ((1.61, 0.066), (1.48, 0.177)):
        block(w, (-0.32, y, z), (1.2, 0.132, 0.28), LIME)
    lathe(w, (-0.085, 0.94, 1.52), [(0, 0.042), (0.065, 0.055)], GOLD, 6, Z)
    for y, r in ((2.58, 0.3), (1.42, 0.20)):
        lathe(w, (-0.32, y, 1.37), [(0, r), (0.18, r)], BEAM, 12, Z)
        lathe(w, (-0.32, y, 1.55), [(0, r * 0.78), (0.028, r * 0.78)], AMBER, 12, Z)
        for s in (-1, 1):
            rod(w, (-0.32 - r * 0.6, y - r * 0.6 * s, 1.58), (-0.32 + r * 0.6, y + r * 0.6 * s, 1.58), 0.02, GOLD, n=4)
    w.part("Pavilion / shutters")
    for x in (-1.24, 0.94):
        block(w, (x, 1.26, 1.44), (0.54, 0.83, 0.09), BEAM)
        block(w, (x, 1.26, 1.49), (0.44, 0.73, 0.045), AMBER)
        block(w, (x, 1.26, 1.52), (0.045, 0.77, 0.04), OAK)
        block(w, (x, 1.32, 1.52), (0.49, 0.046, 0.04), OAK)
        for s in (-1, 1):
            block(w, (x + s * 0.36, 1.26, 1.45), (0.14, 0.8, 0.1), SHUTTER)
        block(w, (x, 0.81, 1.51), (0.78, 0.10, 0.24), OAK)
    return w


def tower() -> World:
    w = World(21)
    w.part("Tide bell / bastion")
    lathe(w, ZERO, [(0, 1.06), (0.17, 1.06), (0.33, 0.91)], ASH, 8, phase=pi / 8)
    lathe(w, ZERO, [(0.26, 0.91), (0.51, 0.86), (1.8, 0.68), (2.15, 0.89)], LIME, 8, phase=pi / 8)
    for height, radius in ((0.44, 0.9), (1.71, 0.74), (2.11, 0.95)):
        lathe(w, ZERO, [(height, radius), (height + 0.09, radius)], OAK, 8, phase=pi / 8)
    for j in range(8):
        d = direction(j * pi / 4)
        side = direction((j + 2) * pi / 4)
        foot = add(mul(d, 0.789), (0, 0.70, 0))
        head = add(mul(d, 0.684), (0, 1.51, 0))
        blade(w, foot, head, side, 0.148, 0.068, SLATE, 0.62)
        blade(w, add(foot, mul(d, 0.043)), add(head, mul(d, 0.043)), side, 0.072, 0.054, AMBER, 0.62)
    w.part("Tide bell / gallery")
    lathe(w, ZERO, [(2.17, 0.98), (2.31, 1.04), (2.37, 0.89)], SLATE, 8, phase=pi / 8)
    lathe(w, ZERO, [(2.34, 0.54), (2.97, 0.46)], AMBER, 8, phase=pi / 8)
    for j in range(8):
        d = direction((j + 0.5) * pi / 4)
        rod(w, add(mul(d, 0.73), (0, 2.34, 0)), add(mul(d, 0.58), (0, 2.99, 0)), 0.057, BEAM, n=4)
    w.part("Tide bell / folded copper")
    lathe(w, ZERO, [(2.92, 1.055), (3.01, 1.085)], GOLD, 8, phase=pi / 8)
    lathe(w, ZERO, [(3.01, 1.10), (3.15, 0.77), (3.61, 0.265), (3.85, 0.088)], SHUTTER, 8, phase=pi / 8)
    lathe(w, ZERO, [(3.68, 0.22), (3.75, 0.22), (3.87, 0.085), (4.15, 0.015)], GOLD, 8)
    return w


def tree() -> World:
    w = World(22)
    w.part("Saffron maple / bent trunk")
    lathe(w, ZERO, [(0, 0.33), (0.26, 0.2), (1.19, 0.16)], OAK, 7)
    rod(w, (0, 1.08, 0), (-0.27, 2.09, 0.07), 0.175, OAK, 0.112, 6)
    rod(w, (-0.27, 2.01, 0.07), (0.16, 3.25, 0), 0.121, OAK, 0.058, 6)
    w.part("Saffron maple / foliage")
    for j in range(7):
        t = j * tau / 7
        branch = mul(direction(t), 1.04 if j % 2 else 0.87)
        tip = add(branch, (0, 2.12 + j * 0.13, 0))
        rod(w, (-0.15, 1.23 + j * 0.13, 0.04), tip, 0.085, OAK, 0.034, 5)
        bough(w, tip, 0.77, 0.55, (222, 102, 53) if j % 2 else (238, 143, 45))
    bough(w, (-0.39, 3.03, 0.18), 0.93, 0.68, (251, 168, 42))
    bough(w, (0.26, 3.37, -0.13), 0.95, 0.71, (251, 194, 68))
    return w


def bridge() -> World:
    w = World(23)
    w.part("Moonwalk / arch")

    def rise(x: float) -> float:
        return 0.45 + 0.86 * (1 - (x / 5) ** 2)

    def cross_section(x: float) -> Loop:
        y = rise(x)
        under = y - 0.39 - 0.32 * (x / 5) ** 6
        return [(x, under, -1.5), (x, y, -1.5), (x, y, 1.5), (x, under, 1.5)]

    road = [cross_section(i * 5 / 8) for i in range(-8, 9)]
    w.face(road[0][::-1], ASH)
    w.face(road[-1], ASH)
    for i, (a, b) in enumerate(pairwise(road)):
        for j, paint in enumerate((ASH, LIME, (ROCK, (201, 137, 88) if i % 2 else (224, 168, 111)), LIME)):
            w.face([a[j - 1], a[j], b[j], b[j - 1]], paint, (0.85, 1, 1, 0.85))
    w.part("Moonwalk / gilt balustrades")
    for s in (-1, 1):
        z = 1.316 * s
        tops = []
        for i in range(-4, 5):
            x = i * 1.18
            y = rise(x)
            tops.append((x, y + 0.59, z))
            block(w, (x, y + 0.24, z), (0.148, 0.68, 0.148), SHUTTER)
            block(w, (x, y + 0.58, z), (0.193, 0.12, 0.193), GOLD)
            if i in (-4, 0, 4):
                lathe(w, (x, y, z), [(0.64, 0.12), (0.73, 0.19), (0.98, 0.14)], HONEY, 6)
                lathe(w, (x, y, z), [(0.98, 0.184), (1.045, 0.184), (1.24, 0.021)], SLATE, 6)
        for a, b in pairwise(tops):
            rod(w, a, b, 0.052, GOLD, n=4)
            rod(w, add(a, (0, -0.30, 0)), add(b, (0, -0.30, 0)), 0.033, OAK, n=4)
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
