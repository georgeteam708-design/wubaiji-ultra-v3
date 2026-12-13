"""Offline conifer crowns. Reuse the panorama's surface and its seeded planting order."""

from __future__ import annotations

from itertools import pairwise
from math import cos, sin, tau
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .generate_worlds import RGB, Surface, V, World


def _spray(surface: Surface, root: V, axis: V, lateral: V, leaf: RGB, lobes: list[tuple[float, float]]) -> None:
    """Separate pendulous tufts along a bent twig, with a lighter growing tip."""
    if __package__:
        from .generate_worlds import add, mul, tint
    else:
        from generate_worlds import add, mul, tint

    count = len(lobes) + 1
    spine: list[tuple[V, RGB]] = []
    # Reuse the existing growth samples so planting order and branch heights remain stable.
    for i in range(count + 1):
        jitter = 0.31 * (lobes[i - 1][0] - lobes[i - 1][1]) if 0 < i < count else 0.0
        t = (i + jitter) / count
        bow = sin(t * tau * 0.5)
        drift = mul(lateral, (lobes[0][0] - 1) * bow * 0.34)
        offset = (drift[0], -abs(lateral[1]) * 0.29 * bow, drift[2])
        spine.append((add(add(root, mul(axis, t)), offset), tint(leaf, 0.50 + 0.41 * t)))
    for i, (start, end) in enumerate(pairwise(spine)):
        for side in (-1, 1):
            t = (i + 0.5) / count
            u, v = lobes[i % len(lobes)]
            amount, curl = (u, v) if side == 1 else (v, u)
            spread = amount * (1.44 - 0.78 * t)
            along = min(1.09, t + (0.08 + 0.29 * curl) * (1.19 - t))
            arc = mul(lateral, spread * side)
            sag = -abs(lateral[1]) * spread * (0.19 + 0.72 * curl)
            point = add(add(root, mul(axis, along)), (arc[0], sag, arc[2]))
            first, last = (start, end) if side > 0 else (end, start)
            surface.face((first[0], last[0], point), (first[1], last[1], tint(leaf, 0.69 + t * 0.25 + 0.19 * curl)))


def hemlock(w: World, p: V, h: float) -> None:
    """Wind-bent leader, irregular tiers and drooping lateral sprays."""
    if __package__:
        from .generate_worlds import ROCK, Y, add, cross, direction, mul, rod, tint
    else:
        from generate_worlds import ROCK, Y, add, cross, direction, mul, rod, tint

    rng = w.random
    stem = add((0, h, 0), mul(direction(tau * rng.random()), h * 0.048))
    rod(w, add(p, (0, -2.5, 0)), add(p, stem), 0.014 * h, (ROCK, (71, 54, 39)), 0.0016 * h, 4)
    pigment = rng.choice(((51, 80, 63), (61, 89, 60), (75, 93, 56), (46, 80, 67)))
    width = h * rng.uniform(0.148, 0.21)
    # Two five-value samples per bough keep subsequent island and bank draws stable.
    samples = 213 if h >= 29 else 85 if h > 20 else 28
    surface = w.surface(ROCK)
    for i in range(samples // 2):
        f = (i + 0.37) / (samples // 2)
        t = 0.16 + 0.84 * f + rng.uniform(-0.22, 0.22) / (samples // 2)
        ray = direction(i * 2.4 + rng.uniform(-0.41, 0.41))
        side = cross(Y, ray)
        size = width * rng.uniform(0.72, 1.27) * (1 - f) ** 0.42
        sag = rng.uniform(0.26, 0.69) - 0.31 * f
        reach = mul(add(ray, (0, -sag, 0)), size)
        spread = size * rng.uniform(0.31, 0.53)
        fan = add(mul(side, spread), (0, -spread * 0.91, 0))
        color = tint(pigment, (0.91 + 0.34 * f - 0.12 * ray[0]) * rng.uniform(0.82, 1.19))
        a, b, c, d = (rng.uniform(0.69, 1.34) for _ in range(4))
        lobes = [(a, b), (c, d), (0.75 * d, 0.75 * a)]
        root = add(p, mul(stem, t))
        _spray(surface, root, reach, fan, color, lobes)
        if h > 12 and i % 2 == 0:
            # Old boughs fork out of the lower half before the last flush of needles.
            fork = add(root, mul(reach, 0.46))
            tangent = direction(0.83 if a > b else -0.83, ray, side)
            growth = mul(add(tangent, (0, -0.42 * c, 0)), size * 0.64)
            wing = mul(add(cross(Y, tangent), (0, -0.85, 0)), size * 0.19)
            _spray(surface, fork, growth, wing, tint(color, 1.08), [(b, a)])
    if samples % 2:
        leader = add(p, mul(stem, 0.972))
        ray = direction(rng.random() * tau)
        lobes = [(rng.uniform(0.6, 1.2), rng.uniform(0.6, 1.2)) for _ in range(2)]
        _spray(surface, leader, mul(add(ray, Y), h * 0.032), mul(cross(Y, ray), h * 0.014), pigment, lobes)


def redcedar(w: World, p: V, h: float) -> None:
    """Fluted buttress, curved limbs and layered sprays of pendulous scale leaves."""
    if __package__:
        from .generate_worlds import ROCK, Y, add, cross, diff, direction, mul, rod, tint
    else:
        from generate_worlds import ROCK, Y, add, cross, diff, direction, mul, rod, tint

    rng = w.random
    drift = mul(direction(rng.uniform(0, tau)), h * 0.077)
    bend = mul(cross(Y, drift), 0.61)

    def leader(t: float) -> V:
        return add(add(p, (0, t * h, 0)), add(mul(drift, t), mul(bend, sin(4.1 * t))))

    tree = w.surface(ROCK)
    prev: list[tuple[V, RGB]] = []
    for t, radius in ((-0.36, 0.092), (0.045, 0.059), (0.21, 0.032), (0.41, 0.025), (0.73, 0.018), (1, 0.004)):
        ring = []
        for i in range(10):
            angle = i * tau / 10 + 0.26 * t
            flute = cos(5 * angle)
            r = radius * h * (1 + (0.52 if t < 0.1 else 0.11) * flute)
            q = add(leader(t), mul(direction(angle), r))
            bark = (69, 73, 40) if t <= 0.05 else (99, 73, 49)
            ring.append((q, tint(bark, rng.uniform(0.69, 1.15) * (0.89 + 0.24 * flute))))
        if prev:
            for i in range(10):
                for tri in ((prev[i - 1], prev[i], ring[i]), (prev[i - 1], ring[i], ring[i - 1])):
                    tree.face([corner[0] for corner in tri], [corner[1] for corner in tri])
        prev = ring
    for i in range(14):
        t = 0.16 + i * 0.061 + rng.uniform(-0.018, 0.018)
        ray = direction(i * 2.39 + rng.uniform(-0.69, 0.69))
        side = cross(Y, ray)
        reach = h * rng.uniform(0.14, 0.24) * (1 - t) ** 0.38
        base = leader(t)
        limb = add(mul(ray, reach), (0, reach * (rng.uniform(-0.26, 0.18) + 0.39 * t), 0))
        end = add(base, limb)
        elbow = add(add(base, mul(limb, 0.53)), add(mul(side, rng.uniform(-0.22, 0.22) * reach), (0, -reach * 0.15, 0)))
        rod(w, base, elbow, h * 0.007, (ROCK, (83, 64, 42)), h * 0.004, 3)
        rod(w, elbow, end, h * 0.004, (ROCK, (76, 62, 38)), 0.026, 3)
        for j in range(6):
            s = (j + 1) / 3
            start = add(base, mul(diff(elbow, base), s)) if s <= 1 else add(elbow, mul(diff(end, elbow), s - 1))
            off = rng.uniform(0.52, 1.26) * (-1 if j % 2 else 1)
            span = reach * rng.uniform(0.49, 0.79)
            leaf = tint((84, 115, 64), rng.uniform(0.75, 1.24) * (0.73 + j * 0.07 + t * 0.24))
            lobes = [(rng.uniform(0.64, 1.39), rng.uniform(0.64, 1.39)) for _ in range(6)]
            axis = direction(off, ray, side)
            drop = 0.49 * lobes[0][0] + 0.25 - 0.25 * t
            lateral = add(mul(cross(Y, axis), 0.30 * span), (0, -span * 0.42, 0))
            _spray(tree, start, mul(add(axis, (0, -drop, 0)), span), lateral, leaf, lobes)
