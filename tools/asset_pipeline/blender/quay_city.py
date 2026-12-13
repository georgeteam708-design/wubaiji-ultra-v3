"""Build the harbour districts and their fixed bridge approaches in authored metres.

The embankments, parcels and lights are original. Street and facade cells use
UVs in metres or storeys, read by game/living/skyline.gdshaderinc. This keeps
the district independent of camera position, time and the show's layout scale.
"""

from __future__ import annotations

from itertools import pairwise
from math import cos, pi, sin, tau
from random import Random

import numpy as np
from estuary import Geometry
from mathutils import Vector

UP = Vector((0, 0, 1)).freeze()
STONE = (0.214, 0.195, 0.179)
SLATE = (0.051, 0.063, 0.081)
GLASS = (
    (0.066, 0.104, 0.138),
    (0.109, 0.144, 0.175),
    (0.156, 0.14, 0.151),
    (0.215, 0.191, 0.163),
    (0.073, 0.082, 0.112),
)
ACCENTS = ((0.49, 0.29, 0.117), (0.21, 0.34, 0.56), (0.34, 0.16, 0.49), (0.48, 0.35, 0.31))
BRIDGES = (-0.92, 1.15, 2.72, 4.26)
# Districts are deliberately staggered across the channel, with open shipping lanes.
ISLANDS = ((-1.71, 0.06), (0.34, 1.63), (1.94, 3.49), (3.69, 4.43))


def polar(a, r, h):
    return Vector((sin(a) * r, cos(a) * r, h))


class Panels:
    """One mesh for all facades or all carriageways, independent UVs per face."""

    def __init__(self):
        self.geo = Geometry()
        self.uv = []

    def panel(self, points, color, coords):
        self.geo.faces.append(tuple(self.geo.point(p, color) for p in points))
        self.uv.extend((u, 1 - v) for u, v in coords)

    def output(self, name, roughness, metal):
        mesh = self.geo.output(name, roughness, metal).data
        mesh.uv_layers.new().data.foreach_set("uv", np.asarray(self.uv, dtype=np.float32).ravel())
        mesh.update()


class Districts:
    def __init__(self, quay):
        self.q = quay
        self.rng = Random(78641)
        self.walls = Panels()
        self.road = Panels()

    def shore(self, segments, color):
        q = self.q
        for first, second in pairwise(segments):
            a, b = first
            c, d = second
            q.shell.faces.append(tuple(q.shell.point(v, color) for v in (a, c, d, b)))
            for x, y in ((c, a), (b, d)):
                q.sea.faces.append(tuple(q.sea.point(v, STONE) for v in (x, y, y - UP * 4, x - UP * 4)))

    def highway(self, points, width, bridge=False):
        q = self.q
        span = 0
        slab = UP * 1.22
        previous = None
        for i, c in enumerate(points):
            heading = points[min(i + 1, len(points) - 1)] - points[max(0, i - 1)]
            half = heading.cross(UP).normalized() * (width * 0.5)
            a, b = c + half, c - half
            if previous:
                p, r = previous
                end = span + (a - p).length
                self.road.panel((p, a, b, r), SLATE, ((span, 0), (end, 0), (end, 1), (span, 1)))
                span = end
                if bridge:
                    for u, v in ((p, a), (b, r)):
                        q.shell.faces.append(tuple(q.shell.point(t, SLATE) for t in (u, u - slab, v - slab, v)))
                    q.shell.faces.append(tuple(q.shell.point(t - slab, SLATE) for t in (p, r, b, a)))
            if bridge and i % 5 == 3:
                # Keep the shaft vertical. Grade only the bearing ring, which
                # seats 0.30 m into the soffit even on the steepest approach.
                bearing = c - slab + UP * 0.30
                shaft = c - UP * (c.z + 2.0)
                q.shell.sweep(((shaft, 1.08), (bearing - UP * 1.42, 1.17), (bearing, 3.1)), STONE, 8)
                tangent = heading - UP * heading.z
                grade = tangent * (heading.z / tangent.length_squared)
                for point in q.shell.vertices[-8:]:
                    point.z += grade.dot(point - bearing)
                post = c + half * 0.967
                q.iron.rail(post, post + UP * 3.56, 0.093, SLATE)
                q.letters.rail(post + UP * 3.56, post + UP * 3.56 - half * 0.18, 0.154, (0.94, 0.83, 0.47))
            previous = (a, b)

    def waterways(self):
        q = self.q
        self.shore(
            [
                (polar(a, 147, 1.35), polar(a, 194 + 9 * sin(a * 7) + 12 * cos(a * 5) + 8 * sin(a * 11), 1.35))
                for a in np.linspace(0, tau, 145)
            ],
            (0.129, 0.13, 0.138),
        )
        self.highway([polar(a, 129, 1.397) for a in np.linspace(0, tau, 136)], 9.5)
        for lo, hi in ISLANDS:
            arc = np.linspace(lo, hi, 76)
            bank = [
                (
                    polar(a, 248 + 11 * cos(9 * a) + 6 * sin(18 * a), 1.61),
                    polar(a, 477 + 30 * sin(12 * a) + 16 * sin(19 * a), 1.61),
                )
                for a in arc
            ]
            self.shore(bank, (0.103, 0.103, 0.125))
            # Connect cross streets back into the coastal boulevard.
            for a in (lo + 0.019, hi - 0.019):
                self.highway([polar(a, r, 1.704) for r in (271, 409)], 6)
            for x, y in (bank[0], bank[-1][::-1]):
                q.sea.faces.append(tuple(q.sea.point(p, STONE) for p in (x, y, y - UP * 4, x - UP * 4)))
            for r in (275, 342, 403):
                self.highway([polar(a, r + 3.2 * sin(12 * a) * sin(pi * (a - lo) / (hi - lo)), 1.68) for a in arc], 12)
            for a in np.linspace(lo + 0.05, hi - 0.05, 6):
                self.highway([polar(a, r, 1.725) for r in (273, 405)], 7)
        for a in BRIDGES:
            for direction in (-1, 1):
                q.frame(a + 0.018 + direction * 0.088, 162)
                self.wall(0, 0, 1.31, 8.6, 11.3, 2, GLASS[2], 0)
                q.box(q.shell, (0, 0, 8.53), (9.27, 12.4, 0.45), SLATE)
                q.panel(q.letters, (0, -6.36, 8.53), 8.96, 0.25, (0.43, 0.24, 0.097))
                self.grass(a + direction * 0.057, 154, 1.32, 4.22)
            self.highway(
                [
                    polar(a + 0.035 * sin(pi * t), 129 + 153 * t, 1.45 + 6.2 * sin(pi * t) ** 2 + 0.35 * t)
                    for t in np.linspace(0, 1, 28)
                ],
                11,
                True,
            )

    def wall(self, x, y, z, w, d, floors, c, bevel):
        q = self.q
        h = floors * 3.57
        w *= 0.5
        d *= 0.5
        path = (
            [
                (-w + bevel, -d),
                (w - bevel, -d),
                (w, -d + bevel),
                (w, d - bevel),
                (w - bevel, d),
                (-w + bevel, d),
                (-w, d - bevel),
                (-w, -d + bevel),
            ]
            if bevel
            else [(-w, -d), (w, -d), (w, d), (-w, d)]
        )
        points = [q.pos(x + a, y + b, z) for a, b in path]
        roof = [p + UP * h for p in points]
        q.shell.faces.append(tuple(q.shell.point(p, SLATE) for p in roof))
        # Avoid fractional window cells on corners. Integer offsets distinguish
        # lit rooms on opposite facades even if two buildings are the same height.
        for i, p in enumerate(points):
            u = self.rng.randrange(1, 120) * 32
            v = self.rng.randrange(1, 120) * 32
            n = max(1, round((p - points[i - 1]).length / 1.62))
            self.walls.panel(
                (points[i - 1], p, roof[i], roof[i - 1]), c, ((u, v), (u + n, v), (u + n, v + floors), (u, v + floors))
            )
        return z + h

    def tower(self, floors, w, d, base):
        q = self.q
        rng = self.rng
        tint = rng.choice(GLASS)
        style = rng.randrange(4)
        step = round(floors * 0.32) if floors > 10 and style in (1, 2) else 0
        corner = w * 0.14 if style == 3 else 0
        h = self.wall(0, 0, base, w, d, floors - step, tint, corner)
        shift = 0
        if step:
            shift = rng.choice((-1, 1)) * w * 0.11
            q.box(q.shell, (0, 0, h), (w + 0.55, d + 0.55, 0.72), SLATE)
            w *= 0.73
            d *= 0.84
            h = self.wall(shift, 0, h, w, d, step, tint, 0)
        if style == 3 and floors >= 6:
            # Offset external shadow fins flank the chamfered corners.
            for side in (-1, 1):
                x = 0.311 * w * side
                q.box(q.iron, (x, -d * 0.5, h * 0.5 + 1.31), (0.54, 1.21, h - 0.56), SLATE)
                q.panel(q.letters, (x, -d * 0.5 - 0.64, h * 0.54), 0.18, h * 0.71, (0.21, 0.117, 0.044))
        if floors > 7:
            crown = rng.choice(ACCENTS)
            q.box(q.shell, (shift, 0, h + 1.13), (w * 0.81, d * 0.71, 2.34), SLATE)
            if style in (0, 2):
                q.box(q.copper, (shift, 0, h - 0.23), (w + 0.31, d + 0.28, 0.53), STONE)
                q.panel(q.letters, (shift, -d * 0.5 - 0.174, h - 0.23), w, 0.37, crown)
            if floors >= 15:
                self.lantern(shift, h, w, d, crown, style)
        else:
            q.box(q.shell, (w * 0.1, 0, h + 0.64), (w * 0.47, d * 0.52, 1.31), STONE if style == 1 else SLATE)

    def lantern(self, x, h, w, d, c, style):
        q = self.q
        if style == 1:
            q.box(q.shell, (x, 0, h + 3.1), (w * 0.46, d * 0.48, 5.21), SLATE)
            q.box(q.letters, (x, 0, h + 5.77), (w * 0.465, d * 0.485, 0.37), c)
        elif style == 3:
            q.shell.sweep(((q.pos(x, 0, h), w * 0.35), (q.pos(x, 0, h + 5), w * 0.25)), SLATE, 12)
            q.letters.sweep(((q.pos(x, 0, h + 4.9), w * 0.255), (q.pos(x, 0, h + 5.48), w * 0.25)), c, 12)
        else:
            q.panel(q.letters, (x + w * 0.41, -d * 0.5 - 0.1, h * 0.81), 0.42, h * 0.34, c)
        if self.rng.random() < 0.48:
            mast = h + self.rng.uniform(11.5, 19)
            q.iron.sweep(((q.pos(x, 0, h), 0.41), (q.pos(x, 0, mast), 0.14)), SLATE, 5)
            q.box(q.letters, (x, 0, mast), (0.61, 0.61, 0.71), (0.91, 0.018, 0.01))

    def viaduct(self, a, b, r):
        """Variable camber, tall paired steel arches over the navigation span."""
        q = self.q
        run = (b - a) * r
        steps = 36
        width = 10.5
        deck = []
        for i in range(steps + 1):
            u = i / steps
            deck.append(polar(a + (b - a) * u, r, 1.69 + 6.6 * sin(pi * u) ** 2))
        self.highway(deck, width, True)
        if r > 380:
            return
        for side in (-1, 1):
            rail = []
            arch = []
            for i in range(steps + 1):
                t = i / steps
                offset = polar(a + t * (b - a), 1, 0)
                seat = deck[i] + offset * (side * 5.22)
                crown = seat + UP * 1.08
                rail.append(crown)
                if i % 3 == 0:
                    q.copper.rail(seat, crown, 0.17, SLATE)
                if 5 <= i <= 31:
                    sag = sin((i - 5) * pi / 26)
                    tip = crown + (UP * run * 0.158 - offset * side * 2.74) * sag
                    arch.append(tip)
                    if i % 2 == 0:
                        q.copper.rail(crown, tip, 0.077, STONE)
            for mesh, path, thick, color in ((q.strip, rail, 0.13, (0.73, 0.63, 0.41)), (q.shell, arch, 0.59, STONE)):
                for u, v in pairwise(path):
                    mesh.rail(u, v, thick, color)
                    if mesh is q.shell:
                        q.letters.rail(u + UP * 0.51, v + UP * 0.51, 0.193, (0.65, 0.43, 0.19))

    def marina(self):
        """Plant the shore and light the terraces without per-tree scene nodes."""
        q = self.q
        rng = Random(6339)
        for i in range(109):
            a = tau * i / 109
            if any(abs(sin((a - b) * 0.5)) < 0.065 for b in BRIDGES):
                continue
            r = 194 + 9 * sin(a * 7) + 12 * cos(a * 5) + 8 * sin(a * 11)
            q.frame(a, r - 4.1)
            if r > 182 and i % 7 in (2, 3, 4):
                # Mooring floats and a covered pontoon.
                q.box(q.shell, (0, 9, 0.55), (2.4, 21, 0.68), STONE)
                q.box(q.letters, (0, 17, 1.22), (0.28, 0.28, 1.15), (0.41, 0.33, 0.23))
                for j in range(2):
                    q.box(q.stone, (2.3, 8.4 + 6.6 * j, 0.66), (1.88, 5.6, 0.87), STONE)
                    q.box(q.shell, (2.3, 7.4 + 6.6 * j, 1.31), (1.49, 2.81, 0.59), SLATE)
            else:
                q.box(q.shell, (0, -2, 1.46), (8.7, rng.uniform(4, 7), 0.43), (0.041, 0.086, 0.052))
                self.grass(a, r - 6, 1.43, 2.2 + rng.random() * 2.7)
            if r > 190:
                q.frame(a, r - 18)
                self.wall(0, 0, 1.32, 9.36, 11.5, rng.randint(1, 3), rng.choice(GLASS), 0)

    def spire(self, height, tint):
        """Chamfered, stepped pairs of vertical blades flanking a recessed lantern."""
        q = self.q
        for side in (-1, 1):
            x = side * 5.42
            h = self.wall(x, 0, 1.59, 10.3, 15.22, height + side * 2, tint, 1.93)
            top = h + 8.1
            q.box(q.shell, (x, 0, h + 2.1), (8.1, 13.1, 4.23), SLATE)
            q.box(q.letters, (x, 0, h + 4.38), (8.28, 13.3, 0.51), (0.55, 0.46, 0.31))
            for i in (-1, 1):
                edge = x + i * 3.08
                q.box(q.iron, (edge, -7.72, top / 2 + 0.91), (0.71, 1.22, top - 1.44), STONE)
                if side == i:
                    q.panel(q.letters, (edge, -8.36, h * 0.648), 0.46, h * 0.65, (0.192, 0.348, 0.914))
                else:
                    q.box(q.letters, (edge, -7.82, top), (0.75, 1.24, 0.55), (0.98, 0.037, 0.012))
            for z in range(11, int(h) - 3, 14):
                q.box(q.shell, (x, 0, z), (10.55, 15.49, 0.67), SLATE)
        q.box(q.copper, (0, 0, 32), (4, 8, 59), SLATE)
        for z in (68, 82):
            q.box(q.shell, (0, -1, z), (4, 6, 2.43), SLATE)
            q.panel(q.letters, (0, -4.03, z), 4, 0.64, (0.28, 0.59, 0.91))

    def headland(self, a, side):
        """Low floodable terraces to soften the street ends along the inlet."""
        q = self.q
        q.frame(a, 342)
        for j, (y, s) in enumerate(((-49, 18), (-6, 13), (36, 24), (74, 17))):
            x = side * (s * 0.5 - 3.0)
            q.box(q.shell, (x, y, -0.14), (s, 43.1 if j == 0 else 42.2, 2.66), STONE)
            q.box(q.shell, (x, y, 1.19), (s - 0.1, 42.0, 0.19), (0.057, 0.118, 0.045))
            q.box(q.strip, (side * (s - 3.01), y, 1.22), (0.136, 35.74, 0.148), (0.36, 0.29, 0.15))
            if j in (0, 2):
                for i in range(4):
                    p = q.pos(x, y + i * 9 - 13.5, 1.28)
                    q.leaves.sweep(((p, 2.65), (p + UP * 3.92, 3.17), (p + UP * 6.19, 0.8)), (0.061, 0.117, 0.053), 6)

    def grass(self, a, r, z, h):
        q = self.q
        from aether_groves import _spray

        p = polar(a, r, z)
        q.shell.sweep(((p, 0.24), (p + UP * h * 0.77, 0.17)), SLATE, 4)
        green = (0.031, 0.057, 0.039)
        rng = q.spray_rng
        for k in range(3):
            offset = polar(k * tau / 3 + a, rng.uniform(0.13, 0.29) * h, rng.uniform(0.58, 0.94) * h)
            center = p + offset
            radius = rng.uniform(0.23, 0.44) * h
            q.leaves.sweep(
                ((center - UP * radius * 0.71, radius * 0.51), (center, radius), (center + UP * radius, 0.17 * radius)),
                green,
                4,
            )
            _spray(q.sprays, rng, center, (radius * 1.38, radius * 1.42), (0.095, 0.154, 0.062), 2)

    def inland(self):
        """Small-grain blocks and a distant, discontinuous shore across the inlet."""
        q = self.q
        rng = Random(4576)
        for lo, hi in ISLANDS:
            span = (hi - lo - 0.1) / 5
            for sector in range(5):
                start = lo + 0.05 + span * sector
                for r in (289, 327, 357, 389):
                    count = max(2, round((span * r - 16) / 20))
                    for i in range(count):
                        a = start + span * (i + 0.5) / count
                        q.frame(a, r)
                        if rng.random() < 0.22:
                            self.grass(a, r, 1.61, rng.uniform(4, 7))
                        else:
                            self.wall(
                                0,
                                0,
                                1.59,
                                rng.uniform(8.9, 15.8),
                                rng.uniform(6.8, 8.5),
                                rng.randint(1, 4),
                                rng.choice(GLASS),
                                0,
                            )
            for a in np.linspace(lo + 0.019, hi - 0.019, 30):
                h = rng.uniform(3.3, 6.52)
                self.grass(a, 269 + 3 * sin(a * 12), 1.58, h)
        horizon = np.linspace(0, tau, 218)
        self.shore(
            [
                (polar(a, 552 + 17 * cos(11 * a) + 7 * sin(29 * a), 1.9), polar(a, 631 + 12 * cos(13 * a), 1.9))
                for a in horizon
            ],
            SLATE,
        )
        for row in range(2):
            for i in range(120):
                a = tau * (i + rng.random() * 0.43) / 120
                if row == 1 and rng.random() < 0.25:
                    continue
                q.frame(a, 579 + row * 28 + rng.uniform(-5, 5))
                floors = round((6 + 15 * sin(3 * a - 0.61) ** 2) * rng.uniform(0.5, 1.4))
                if 0 < a < 0.5:
                    floors = min(4, floors)
                self.wall(0, 0, 1.88, rng.uniform(12, 21), rng.uniform(9, 18), floors, rng.choice(GLASS), 0)

    def streets(self):
        q = self.q
        rng = self.rng
        for i in range(35):
            a = i * tau / 35
            if any(abs(sin((a - b) * 0.5)) < 0.069 for b in BRIDGES):
                continue
            q.frame(a, 150 + rng.uniform(-2.5, 2.5))
            self.tower(
                rng.randint(3, 5) if i not in (5, 14, 19, 31) else 8, rng.uniform(15, 23), rng.uniform(12, 19), 1.33
            )
            q.frame(a + 0.064, 143)
            q.box(q.stone, (0, 0, 2.73), (6.1, 8.1, 2.92), STONE)
            q.frame(a, 121)
            q.box(q.shell, (0, 0, 1.48), (15, 3.46, 0.28), SLATE)
            for k in range(2):
                p = q.pos(k * 7 - 3.5, 0, 1.56)
                q.iron.rail(p, p + UP * 3.55, 0.122, SLATE)
                q.crown(p + UP * 4, 1.99)
        for lo, hi in ISLANDS:
            for row, r in enumerate((307, 372, 422)):
                count = round((hi - lo) * r / (33 if row != 2 else 23))
                for i in range(count):
                    a = lo + (hi - lo) * (i + 0.5) / count
                    lane = (a - lo - 0.05) / ((hi - lo - 0.1) / 5)
                    if abs(lane - round(lane)) * (hi - lo - 0.1) * r / 5 < 12:
                        continue
                    q.frame(a, r + rng.uniform(-2, 2))
                    height = 4 + int(20 * max(0, cos((a + 0.41) * 4.22)) ** 2 * rng.uniform(0.35, 1.1))
                    if a < 0.62 and a > -0.06:
                        height = min(height, 7)
                    if row == 2:
                        height = rng.randint(4, 14)
                    if row == 1 and (abs(a + 0.25) < 0.022 or abs(a - 1.07) < 0.024 or abs(a - 2.91) < 0.045):
                        self.spire(27, GLASS[0])
                        continue
                    self.tower(height, rng.uniform(15, 21), rng.uniform(12, 16), 1.59)
        self.marina()
        self.inland()
        for lower, upper in ISLANDS:
            self.headland(lower, -1)
            self.headland(upper, 1)
        self.viaduct(0.06, 0.34, 342)
        self.viaduct(1.63, 1.94, 403)
        self.viaduct(3.49, 3.69, 342)
        self.viaduct(4.43, tau - 1.71, 403)
        self.walls.output("Harbour curtain walls", 0.26, 0.42)
        self.road.output("Harbour asphalt", 0.67, 0.02)


def build_city(quay):
    districts = Districts(quay)
    districts.waterways()
    districts.streets()
