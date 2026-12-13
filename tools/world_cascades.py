"""Terraced springs in the forest. Geometry is baked once, in metres, without run-time effects."""

from __future__ import annotations

import itertools
from collections.abc import Callable
from math import cos, radians, sin, tau
from random import Random
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .generate_worlds import RGB, Surface, V


class Spring:
    """Local coordinates follow the winding bank. The second coordinate runs towards the pool."""

    def __init__(self, stone: Surface, water: Surface, bearing: float, offset: Callable[[float], float]) -> None:
        self.stone = stone
        self.water = water
        self.angle = radians(bearing)
        self.offset = offset
        self.rng = Random(round(bearing * 100))

    def point(self, across: float, run: float, height: float) -> V:
        t = self.angle + across / 112
        r = 112 + self.offset(t) - run
        return r * sin(t), height, -r * cos(t)

    def shelf(self, x: float, run: float, h: float, width: float, depth: float) -> None:
        """An undercut ledge with darker wet flanks and a broken moss-covered cap."""
        rings = []
        rng = self.rng
        for i in range(14):
            t = tau * i / 14
            jut = rng.uniform(0.85, 1.15)
            level = h + width * (0.16 * cos(t + run) + 0.12 * sin(3 * t - 2 * run)) + rng.uniform(-0.46, 0.31)
            section = []
            for y, scale, pigment in (
                (-0.7, 1.24, (36, 55, 51)),
                (0.39 * level, 1.04, (68, 72, 52)),
                (0.71 * level, 0.97, (58, 74, 53)),
                (level - 0.44, 0.89, (113, 102, 78)),
                (level, 0.76, (65, 94, 48)),
            ):
                s = scale * jut * rng.uniform(0.92, 1.09)
                p = self.point(x + width * cos(t) * s, run - depth * sin(t) * s, y)
                k = rng.uniform(0.69, 1.23)
                color = round(pigment[0] * k), round(pigment[1] * k), round(pigment[2] * k)
                section.append((p, color))
            rings.append(section)
        for i, right in enumerate(rings):
            left = rings[i - 1]
            for j, (a, b) in enumerate(itertools.pairwise(left)):
                for tri in ((a, right[j], right[j + 1]), (a, right[j + 1], b)):
                    pos, colors = zip(*tri, strict=True)
                    self.stone.face(pos, colors)
            self.stone.face(
                (left[-1][0], right[-1][0], self.point(x, run, h)), (left[-1][1], right[-1][1], (89, 107, 64))
            )

    def spill(self, start: V, end: V, width: float, strips: int) -> None:
        """The lip projects a single curved surface. The stream narrows and breaks up as it accelerates."""
        x, y, h = start
        u, v, k = end
        rng = self.rng
        bands = []
        for i in range(strips + 1):
            lateral = 2 * i / strips - 1
            rib = rng.uniform(-0.42, 0.42)
            shade = rng.uniform(-0.32, 0.35) - 0.42 * lateral**2
            course = []
            for t in (0, 0.19, 0.35, 0.5, 0.63, 0.78, 0.89, 1):
                fall = t * t
                spread = width * (1 - 0.27 * t + (1.21 if k < 0 else 0.38) * t**5)
                xx = x + (u - x) * t + lateral * spread + t * rng.uniform(-0.27, 0.27)
                yy = y + (v - y) * t + rib + rng.uniform(-0.32, 0.32) + t**4 * 0.76 * cos(9 * lateral)
                if k > 0:
                    yy -= t**6 * (1.4 + 1.1 * abs(lateral))
                zz = h + (k - h) * fall + 0.27 * sin(6 * t + rib) + rng.uniform(-0.18, 0.18)
                froth = min(1.0, max(0, 0.14 + shade + 0.31 * t + 0.39 * t**4 + rng.uniform(-0.48, 0.52)))
                color = round(33 + 216 * froth), round(78 + 175 * froth), round(81 + 171 * froth)
                course.append((self.point(xx, yy, zz), color))
            bands.append(course)
        for left, right in itertools.pairwise(bands):
            for j, (a, b) in enumerate(itertools.pairwise(left)):
                for tri in ((b, right[j + 1], right[j]), (b, right[j], a)):
                    pos, colors = zip(*tri, strict=True)
                    self.water.face(pos, colors)
        self.splash(u, v, k, width)

    def splash(self, x: float, run: float, y: float, width: float) -> None:
        """Short, irregular fans radiate downstream from the impact zone."""
        rng = self.rng
        for _ in range(8 if y < 0 else 0):
            a = x + rng.uniform(-1.4, 1.4) * width
            b = run + rng.uniform(-0.31, 1.65)
            base = max(0.07, y) + rng.uniform(-0.05, 0.14)
            size = rng.uniform(0.24, 1.03)
            crown = self.point(a, b, base + 0.39 * size)
            ring = []
            for j in range(6):
                t = tau * j / 6
                ring.append(self.point(a + size * cos(t), b - 0.82 * size * sin(t), base))
            for j, p in enumerate(ring):
                gleam = self.rng.randint(135, 240)
                self.water.face((ring[j - 1], p, crown), ((57, 112, 119), (102, 144, 129), (gleam, gleam, gleam)))
        for _ in range(22):
            a = x + rng.uniform(-1.15, 1.15) * width
            b = run + rng.uniform(0, 2.2)
            f = rng.random()
            base = max(0.12, y) + 0.24 + f * f * 1.52
            r = rng.uniform(0.024, 0.087) * (1.3 - 0.7 * f)
            highlight: RGB = 235, 241, 232
            self.water.face(
                (
                    self.point(a - r, b, base),
                    self.point(a + r, b, base - 0.04),
                    self.point(a + 0.6 * r, b + 0.04, base + 2.69 * r),
                ),
                ((108, 149, 136), highlight, highlight),
            )


def forest_falls(stone: Surface, water: Surface, offset: Callable[[float], float], *, east: bool = False) -> None:
    """A stepped western ravine and a smaller spring behind the conservatory."""
    if east:
        s = Spring(stone, water, 20.4, offset)
        s.shelf(0, 2.6, 5.2, 5.3, 3.7)
        s.shelf(-4, 4.1, 3.3, 2.9, 2.6)
        s.spill((-2, -1, 11.4), (0.6, 5.4, 4.7), 1.31, 7)
        s.spill((1.9, -1, 11.5), (1, 4.3, 4.5), 0.79, 4)
        s.spill((-1.8, 3.8, 5.7), (-3.1, 10.3, -0.2), 0.8, 5)
        s.spill((0.3, 4, 5.7), (2.4, 9.2, -0.2), 1.39, 6)
        return
    s = Spring(stone, water, -25.7, offset)
    s.shelf(0.4, 2.4, 13.4, 7.5, 3.6)
    s.shelf(-1.3, 6, 6.7, 7.2, 4.4)
    s.shelf(-3.4, 6.8, 9.4, 2.9, 2.9)
    s.shelf(4.6, 7.8, 7.8, 3.4, 3.7)
    s.spill((2.8, -1.5, 23.8), (-0.4, 5.2, 13.6), 1.76, 8)
    s.spill((-1.3, -0.8, 23.6), (-2.2, 5.6, 12.9), 0.67, 4)
    s.spill((3.9, -0.3, 23.5), (3.1, 4.9, 12.4), 0.55, 3)
    s.spill((-1, 3.8, 14.5), (-3.6, 8.5, 7.7), 1.21, 6)
    s.spill((0.6, 4, 14.1), (2.4, 9.4, 7.1), 1.44, 7)
    s.spill((-0.9, 5.1, 13.4), (-1.5, 9.3, 6.7), 0.38, 3)
    s.spill((-2.4, 6.8, 8.5), (-6.7, 14.5, -0.22), 0.94, 5)
    s.spill((0.3, 7.7, 7.5), (-2.8, 15, -0.22), 1.5, 7)
    s.spill((3.3, 8.6, 8.4), (5.8, 13.5, -0.22), 0.58, 3)
