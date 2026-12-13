"""Original tidal observatories. Distances are in metres, facade details in drum radii."""

from __future__ import annotations

from itertools import pairwise
from math import cos, pi, sin, tau

if __package__:
    from . import generate_worlds as g
else:
    import generate_worlds as g

_COPPER: g.Coat = ("Weathered copper", 0.52, 0.36, (0.081, 0.056, 0.032))
_STONE: g.Paint = g.ROCK, (237, 206, 161)
_ASHLAR: g.Paint = g.TILE, (219, 188, 143)
_TRIM: g.Paint = g.TILE, (252, 220, 172)
_PATINA: g.Paint = _COPPER, (57, 135, 125)
_IRON: g.Paint = g.TILE, (64, 51, 44)


def _arcade(w: g.World, p: g.V, r: float, n: int, low: float, high: float, *, undercroft: bool = False) -> None:
    """Build the openings into the actual drum. Each arch has a reveal and inset glass."""
    half = sin(pi / n)
    plane = cos(pi / n)
    sill = low + 0.12 * (high - low)
    spring = low + 0.69 * (high - low)
    for i in range(n):
        theta = (i + 0.5) * tau / n
        front = g.direction(theta)
        right = g.direction(theta + pi / 2)

        def at(x: float, y: float, relief: float = 0.0, front: g.V = front, right: g.V = right) -> g.V:
            step = g.add(g.mul(front, plane + relief), g.mul(right, x))
            return g.add(p, g.mul(g.add(step, (0, y, 0)), r))

        def arch(width: float, depth: float, base: float, at=at) -> list[g.V]:
            curve = [at(width * cos(k * pi / 4), spring + width * sin(k * pi / 4), depth) for k in range(5)]
            return [at(-width, base, depth), at(width, base, depth), *curve]

        wall = [at(-half, low), at(half, low), *(at(half * k / 2, high) for k in (2, 1, 0, -1, -2))]
        width = half * (0.41 if undercroft else 0.46)
        opening = arch(width, 0.0, sill)
        w.span(wall, opening, _STONE if undercroft else _ASHLAR, (0.92, 1.05))
        if not undercroft:
            bevel = arch(width * 0.77, 0.035, sill + 0.02)
            w.span(opening, bevel, _TRIM)
            opening = bevel
        recess = arch(width * 0.71, -0.084, sill + 0.024)
        w.span(opening, recess, _STONE if undercroft else g.BRONZE, (0.94, 0.36))
        hue = (47, 39, 34) if undercroft else (62, 108, 119) if i % 4 else (206, 133, 55)
        w.face(recess, (g.TILE, hue), (0.52, 0.52, 1, 1.18, 1.26, 1.18, 1))
        if not undercroft:
            for a, b, c, d in (
                (-0.009, 0.009, sill + 0.026, spring + width * 0.69),
                (-width * 0.72, width * 0.72, spring - 0.016, spring),
            ):
                w.face((at(a, c, -0.05), at(b, c, -0.05), at(b, d, -0.05), at(a, d, -0.05)), g.GOLD)


def _lantern(w: g.World, p: g.V, r: float) -> None:
    """Octagonal lantern under a patinated rain cap with a tapering finial."""
    g.lathe(
        w, p, [(0, r), (0.22 * r, 1.08 * r), (0.35 * r, 0.83 * r), (1.24 * r, 0.83 * r)], (g.TILE, (255, 178, 71)), 8
    )
    for i in range(8):
        foot = g.add(p, g.mul(g.direction(i * tau / 8), 0.84 * r))
        g.rod(w, foot, g.add(foot, (0, 1.26 * r, 0)), r * 0.082, g.BRONZE, n=3)
    g.lathe(w, p, [(1.18 * r, 1.1 * r), (1.33 * r, 1.1 * r), (1.87 * r, 0.22 * r)], _PATINA, 8)
    g.lathe(w, p, [(1.85 * r, 0.14 * r), (2.1 * r, 0.21 * r), (2.75 * r, 0.036 * r)], g.GOLD, 5)


def _turret(w: g.World, p: g.V, r: float) -> None:
    """Alternate recessed stair lights with solid octagonal piers."""
    g.lathe(w, p, [(-0.64 * r, 0.43 * r), (0.35 * r, 0.218 * r), (0.59 * r, 0.18 * r)], _STONE, 8)
    g.lathe(w, p, [(0.56 * r, 0.203 * r), (0.61 * r, 0.203 * r)], _TRIM, 8)
    for i in range(8):
        radial = g.direction((i + 0.5) * tau / 8)
        across = g.direction((i + 0.5) * tau / 8 + pi / 2)

        def frame(half: float, lo: float, hi: float, depth: float, d: g.V = radial, u: g.V = across) -> list[g.V]:
            mid = g.add(p, g.mul(d, depth * r))
            return [
                g.add(mid, g.add(g.mul(u, x * r), (0, y * r, 0)))
                for x, y in ((-half, lo), (half, lo), (half, hi), (-half, hi))
            ]

        wall = frame(0.18 * sin(pi / 8), 0.61, 1.22, 0.18 * cos(pi / 8))
        if i % 2:
            w.face(wall, _ASHLAR)
        else:
            trim = frame(0.035, 0.76, 1.09, 0.166)
            recess = frame(0.021, 0.78, 1.07, 0.14)
            w.span(wall, trim, _ASHLAR)
            w.span(trim, recess, g.BRONZE)
            w.face(recess, _IRON)
    g.lathe(w, p, [(1.21 * r, 0.185 * r), (1.26 * r, 0.205 * r), (1.33 * r, 0.205 * r)], _TRIM, 8)
    g.lathe(w, p, [(1.33 * r, 0.22 * r), (1.4 * r, 0.2 * r), (1.72 * r, 0.02 * r)], _PATINA, 8)
    g.rod(w, g.add(p, (0, 1.7 * r, 0)), g.add(p, (0, 1.88 * r, 0)), 0.027 * r, g.GOLD, 0.006 * r, 5)


def observatory(w: g.World, p: g.V, r: float) -> None:
    """Stepped masonry foot, copper drum and two flanking stair turrets."""
    large = r > 5
    n = 16 if large else 12

    def turn(profile: g.Profile, paint: g.Paint, sides: int = n) -> None:
        g.lathe(w, p, [(y * r, d * r) for y, d in profile], paint, sides)

    if large:
        turn([(-1.38, 1.39), (-0.53, 1.35)], _STONE, 12)
        _arcade(w, p, 1.35 * r, 12, -0.53 / 1.35, 0.13 / 1.35, undercroft=True)
        turn([(0.13, 1.35), (0.29, 1.03), (0.36, 1.04)], _STONE, 12)
    else:
        turn([(-1.38, 1.39), (-0.09, 1.35), (0.18, 1.24), (0.36, 1.04)], _STONE)
    turn([(0.34, 1.09), (0.39, 1.12), (0.43, 1.04)], _TRIM)
    _arcade(w, p, r, n, 0.43, 1.16)
    turn([(1.15, 1.02), (1.19, 1.11), (1.25, 1.11), (1.28, 1.025)], _TRIM)
    turn([(1.245, 1.125), (1.27, 1.125)], g.BRONZE)
    crown = g.add(p, (0, 1.27 * r, 0))
    g.copper_dome(w, crown, r, _COPPER)
    if r < 3:
        return
    _lantern(w, g.add(crown, (0, 0.811 * r, 0)), 0.13 * r)
    if not large:
        return
    for side in (-1, 1):
        foot = g.add(p, (side * r * 0.82, 0, r * 0.79))
        _turret(w, foot, r)


def tide_span(w: g.World, a: g.V, b: g.V) -> None:
    """Suspended timber walk with two cable planes and a triangulated lower chord."""
    axis = g.diff(b, a)
    side = g.unit(g.cross(axis, g.Y))
    bays = 19

    def point(t: float, across: float = 0, up: float = 0) -> g.V:
        deck = g.add(g.add(a, g.mul(axis, t)), (0, up - 24.8 * t * (1 - t), 0))
        return g.add(deck, g.mul(side, across))

    steps = bays * 5
    for j in range(steps):
        start, end = j / steps, (j + 0.985) / steps
        plank = g.TILE, g.tint((147, 105, 68), 0.93 + 0.12 * sin(2.39 * j))
        w.face((point(start, -1), point(start, 1), point(end, 1), point(end, -1)), plank)
    for sign in (-1, 1):
        frames = []
        for i in range(bays + 1):
            t = i / bays
            deck = point(t, sign * 0.92)
            wire = point(t, sign * 0.92, 1.4 + 4.1 * (1 - 2 * t) ** 2)
            beam = point(t, sign * 0.92, -0.73)
            rail = point(t, sign * 0.92, 1.12)
            g.rod(w, beam, wire, 0.086, _IRON, n=3)
            frames.append((deck, wire, beam, rail))
        for i, (left, right) in enumerate(pairwise(frames)):
            for k, size, paint in ((0, 0.16, _IRON), (1, 0.137, g.BRONZE), (2, 0.085, _IRON), (3, 0.068, g.BRONZE)):
                g.rod(w, left[k], right[k], size, paint, n=3)
            g.rod(w, left[0 if i % 2 else 2], right[2 if i % 2 else 0], 0.069, _IRON, n=3)
