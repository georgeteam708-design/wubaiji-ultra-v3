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
from quay_frontage import STOREY, loggia, penthouse, recess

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


def inner_bank(a):
    return min(257.8, 248 + 11 * cos(9 * a) + 6 * sin(18 * a))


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
        self.architecture = Random(149288)
        # Facade detail must never change parcel positions, trees or bridge clearance.
        self.frontage = Random(58312)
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
                    polar(a, inner_bank(a), 1.61),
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
                q.frame(a + 0.018 + direction * 0.088, 163.7)
                self.wall(0, 0, 1.31, 8.6, 8.4, 2, GLASS[2], 0)
                q.box(q.shell, (0, 0, 8.53), (9.27, 9.3, 0.45), SLATE)
                q.panel(q.letters, (0, -4.72, 8.53), 8.96, 0.25, (0.43, 0.24, 0.097))
                self.grass(a + direction * 0.057, 154, 1.32, 4.22)
            self.highway(
                [
                    polar(a + 0.035 * sin(pi * t), 129 + 153 * t, 1.45 + 6.2 * sin(pi * t) ** 2 + 0.35 * t)
                    for t in np.linspace(0, 1, 28)
                ],
                11,
                True,
            )

    def wall(self, x, y, z, w, d, floors, c, bevel, bay=None):
        q = self.q
        h = floors * STOREY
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
        if bay:
            path[1:1] = bay.outline(-d)
        points = [q.pos(x + a, y + b, z) for a, b in path]
        roof = [p + UP * h for p in points]
        q.shell.faces.append(tuple(q.shell.point(p, SLATE) for p in roof))
        # Avoid fractional window cells on corners. Integer offsets distinguish
        # lit rooms on opposite facades even if two buildings are the same height.
        for i, p in enumerate(points):
            face = (points[i - 1], p, roof[i], roof[i - 1])
            if bay and i in (2, 4):
                # Inner returns shade the recessed glass from either side.
                q.shell.faces.append(
                    tuple(
                        q.shell.point(point, SLATE, shade)
                        for point, shade in zip(face, (0.44, 0.39, 0.72, 0.86), strict=True)
                    )
                )
                continue
            rng = self.frontage if bay and 1 <= i <= 4 else self.rng
            u = rng.randrange(1, 120) * 32
            v = rng.randrange(1, 120) * 32
            n = max(1, round((p - points[i - 1]).length / 1.62))
            tint = GLASS[0] if bay and i == 3 else c
            self.walls.panel(face, tint, ((u, v), (u + n, v), (u + n, v + floors), (u, v + floors)))
        return z + h

    def tower(self, floors, w, d, base):
        q = self.q
        rng = self.rng
        tint = rng.choice(GLASS)
        style = rng.randrange(4)
        step = round(floors * 0.32) if floors > 10 and style in (1, 2) else 0
        corner = w * 0.14 if style == 3 else 0
        near = q.origin.length < 200
        detailed = near or (floors > 6 and q.origin.length < 400 and self.frontage.random() < 0.72)
        bay = recess(self.frontage, w, corner, near, style) if detailed else None
        h = self.wall(0, 0, base, w, d, floors - step, tint, corner, bay)
        if bay:
            loggia(q, self.frontage, bay, base, floors - step, d, style, near)
        self.reveal(w, d, h, floors - step, corner, style, bay)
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
            if floors < 15 or style == 0:
                q.box(q.iron, (shift - w * 0.13, 0, h + 3.18), (w * 0.38, d * 0.48, 2.09), STONE)
                q.box(q.shell, (shift - w * 0.13, 0, h + 4.26), (w * 0.41, d * 0.51, 0.24), SLATE)
            crown = rng.choice(ACCENTS)
            q.box(q.shell, (shift, 0, h + 1.13), (w * 0.81, d * 0.71, 2.34), SLATE)
            penthouse(q, self.frontage, shift, -d * 0.355, h, w * 0.81, 2.27, near)
            if style in (0, 2):
                q.box(q.copper, (shift, 0, h - 0.23), (w + 0.31, d + 0.28, 0.53), STONE)
                q.panel(q.letters, (shift, -d * 0.5 - 0.174, h - 0.23), w, 0.37, crown)
            if floors >= 15:
                self.lantern(shift, h, w, d, crown, style)
        else:
            self.plant_room(shift, 0, h, w, d, floors)

    def lantern(self, x, h, w, d, c, style):
        q = self.q
        if style == 1:
            q.box(q.shell, (x, 0, h + 3.1), (w * 0.46, d * 0.48, 5.21), SLATE)
            penthouse(q, self.frontage, x, -d * 0.24, h + 2.32, w * 0.46, 3.34, False)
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
                q.box(q.stone, (x - side * 3.7, y, 1.29), (2.28, 41.96, 0.18), STONE)
                for i in range(5):
                    self.copse(a + x / (342 + y), 342 + y + i * 7.8 - 15.6, 1.28, self.architecture.uniform(3.3, 6.65))

    def grass(self, a, r, z, h):
        q = self.q
        from quay_grove import crown_shoots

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
            crown_shoots(q, center, radius, count=4)

    def plant_room(self, x, y, z, w, d, floors):
        """Group rooftop equipment over the service cores."""
        q = self.q
        rng = self.architecture
        z += 0.02
        if floors <= 4:
            p = (x - w * 0.16, y, z + 0.51)
            q.box(q.shell, p, (w * 0.4, d * 0.67, 1.11), SLATE)
            q.box(q.iron, (p[0], p[1], z + 1.13), (w * 0.42, d * 0.71, 0.27), STONE)
            if q.origin.length < 200:
                penthouse(q, self.frontage, p[0], y - d * 0.335, z, w * 0.4, 0.99, True)
            if rng.random() < 0.5:
                q.box(q.shell, (x + w * 0.25, y, z + 0.33), (w * 0.22, d * 0.6, 0.81), STONE)
            return
        size = min(w, d)
        r = size * 0.146
        p = q.pos(x - w * 0.207, y, z)
        if rng.random() < 0.34:
            q.copper.sweep(
                (
                    (p - UP * 0.03, r * 0.83),
                    (p + UP * 1.1, r * 0.79),
                    (p + UP * 1.15, r),
                    (p + UP * 4.56, r),
                    (p + UP * 5.54, r * 0.17),
                ),
                STONE,
                8,
            )
            q.box(q.iron, (x + w * 0.217, y, z + 1.29), (w * 0.34, d * 0.72, 2.7), SLATE)
        else:
            h = rng.uniform(2.5, 6.8)
            q.box(q.iron, (x - w * 0.15, y, z + h * 0.5 - 0.1), (w * 0.49, d * 0.74, h), SLATE)
            q.box(q.shell, (x + w * 0.26, y, z + 1.07), (w * 0.26, d * 0.56, 2.29), STONE)
            q.box(q.shell, (x - w * 0.15, y, z + h), (w * 0.52, d * 0.77, 0.37), STONE)
            if floors > 7 or q.origin.length < 200:
                penthouse(q, self.frontage, x - w * 0.15, y - d * 0.37, z, w * 0.49, h - 0.19, q.origin.length < 200)
            if floors > 12:
                q.iron.rail(p + UP * (h - 0.1), p + UP * (h + 6), 0.18, SLATE)
        # The skyline carries narrow mechanical service levels and setback brows.
        if floors > 8:
            for k in range(3, floors, 5):
                q.panel(q.copper, (x, y - d * 0.5 - 0.07, z - 3.57 * k), w, 0.72, SLATE)

    def reveal(self, w, d, h, floors, corner, style, bay):
        q = self.q
        r = self.architecture
        # Keep a 2.6 m deep covered entrance between the street and the lobby.
        depth = d * 0.5
        if d <= 16 or q.origin.length < 200:
            span = w * 0.52
            q.box(q.shell, (0, -depth - 1.01, 4.67), (span, 2.66, 0.48), SLATE)
            for side in (-1, 1):
                q.box(q.copper, (span * 0.435 * side, -depth - 1.81, 3.01), (0.31, 0.33, 3.21), STONE)
            q.panel(q.letters, (0, -depth - 2.362, 4.69), span * 0.63, 0.163, (0.39, 0.29, 0.19))
        if floors < 4:
            return
        if style in (0, 2):
            # For a recessed facade, stagger sunshades over the solid wings.
            bottom = h - floors * STOREY
            for k in range(2, floors, 4):
                span = w + 0.25
                center = 0
                if bay:
                    side = 1 if k % 8 == 2 else -1
                    span = 0.5 * (w - bay.width) - side * bay.x
                    center = side * (w - span) * 0.5
                q.box(q.shell, (center, -depth - 0.29, bottom + STOREY * k), (span, 0.91, 0.39), SLATE)
                q.panel(q.iron, (center, -depth - 0.76, bottom + 0.11 + STOREY * k), span, 0.124, STONE)
        else:
            for side in (-1, 1):
                q.box(
                    q.shell,
                    (side * (w * 0.5 - corner - 0.58), -depth - 0.22, (h + 1.5) * 0.5),
                    (0.59, 0.64, h - 1.45),
                    STONE if style == 1 else SLATE,
                )
        if floors > 7 and r.random() > 0.6:
            q.box(q.shell, (0, -depth - 0.86, h - 1.17), (w * 0.45, 2.09, 1.44), SLATE)

    def promenade(self, a, b):
        """A planted apron and a paved cycleway follow the survey contour."""
        q = self.q
        rng = self.architecture
        bank = np.linspace(a, b, 76)
        rows = []
        for angle in bank:
            low = inner_bank(angle)
            high = 275 + 3.2 * sin(12 * angle) * sin(pi * (angle - a) / (b - a)) - 6.8
            rows.append([polar(angle, t, 1.651) for t in (low + 0.09, low + 1.11, low + 3.64, high - 1.07, high)])
        for first, second in pairwise(rows):
            for i, (mesh, color) in enumerate(
                ((q.stone, STONE), (q.deck, (0.189, 0.172, 0.154)), (q.shell, (0.046, 0.092, 0.051)), (q.stone, STONE))
            ):
                mesh.faces.append(
                    tuple(mesh.point(p, color) for p in (first[i], second[i], second[i + 1], first[i + 1]))
                )
        count = round((b - a) * 259 / 11.3)
        for i in range(count):
            angle = a + (b - a) * (i + 0.5) / count
            if any(abs(sin((angle - bear) * 0.5)) < 0.025 for bear in BRIDGES):
                continue
            low = inner_bank(angle)
            high = 275 + 3.2 * sin(12 * angle) * sin(pi * (angle - a) / (b - a)) - 6.8
            width = high - low
            # Turn each seat to follow the local embankment tangent. Keep the
            # bollard outside the pavilion footprint even after changing frames.
            p = polar(angle, low + 2.55, 1.62)
            tangent = polar(angle + 0.012, inner_bank(angle + 0.012), 0) - polar(
                angle - 0.012, inner_bank(angle - 0.012), 0
            )
            q.t = tangent.normalized()
            q.n = UP.cross(q.t)
            q.origin = polar(angle, low + 1.82, 0)
            q.box(q.shell, (0, 0.08, 1.92), (6.17, 0.76, 0.64), STONE)
            q.panel(q.strip, (0, -0.313, 1.87), 2.31, 0.149, (0.25, 0.17, 0.083))
            if i % 9 in (1, 2, 3) and width > 18:
                self.canopy(angle, low + 10.1)
            elif width > 11:
                self.copse(angle, low + width * 0.58, 1.65, rng.uniform(3.34, 5.37))
            if i % 2 == 0:
                p += tangent.normalized() * 3.47
                q.iron.rail(p, p + UP * 4.55, 0.089, SLATE)
                q.letters.rail(p + UP * 4.46, p + UP * 4.89, 0.22, (0.58, 0.46, 0.31))

    def canopy(self, a, r):
        q = self.q
        q.frame(a, r)
        q.box(q.stone, (0, 0, 1.84), (10.42, 7.52, 0.55), STONE)
        q.box(q.shell, (0, 1.91, 3.49), (7.37, 1.62, 2.92), SLATE)
        q.panel(q.lit, (0, 1.08, 3.42), 6.48, 1.99, (0.39, 0.31, 0.24))
        for s in (-1, 1):
            q.box(q.iron, (3.28 * s, -2.69, 3.54), (0.19, 0.25, 3.36), SLATE)
        q.box(q.copper, (0, 0, 5.19), (10.61, 7.62, 0.49), STONE)
        q.box(q.shell, (0, 0.23, 5.56), (9.8, 6.91, 0.44), SLATE)
        q.panel(q.letters, (0, -3.83, 5.21), 8.22, 0.113, (0.85, 0.47, 0.21))

    def copse(self, a, r, z, h):
        """Layered silhouettes read as soft canopies from the far shore."""
        from quay_grove import crown_shoots

        q = self.q
        rng = self.architecture
        p = polar(a, r, z)
        q.shell.sweep(((p, 0.192), (p + UP * h * 0.78, 0.125)), SLATE, 4)
        for k in range(3):
            center = p + polar(a + k * tau / 3, h * 0.23, rng.uniform(0.54, 0.98) * h)
            extent = h * rng.uniform(0.31, 0.46)
            tint = (rng.uniform(0.041, 0.082), rng.uniform(0.096, 0.178), rng.uniform(0.041, 0.064))
            q.leaves.sweep(
                (
                    (center - UP * 0.47 * extent, 0.59 * extent),
                    (center + UP * 0.43 * extent, 0.71 * extent),
                    (center + UP * 0.91 * extent, 0.23 * extent),
                ),
                (0.027, 0.057, 0.018),
                4,
            )
            crown_shoots(q, center, extent, count=5, tint=tint)

    def outskirts(self):
        """Fill service parcels beyond the arterial, clear of the four bridge approaches."""
        q = self.q
        rng = self.architecture
        for lo, hi in ISLANDS:
            self.promenade(lo, hi)
            for row in (444, 464, 485):
                n = round((hi - lo) * row / 20)
                for i in range(n):
                    a = lo + (hi - lo) * (i + 0.5) / n
                    reach = 477 + 30 * sin(12 * a) + 16 * sin(19 * a)
                    if row + 23 > reach:
                        continue
                    q.frame(a, row)
                    w = rng.uniform(10.1, 16.5)
                    d = rng.uniform(9.01, 13.1)
                    floors = rng.randint(3, 10)
                    top = self.wall(0, 0, 1.58, w, d, floors, rng.choice(GLASS), 0)
                    self.plant_room(0, 0, top, w, d, floors)
            # Stone curbs interrupt otherwise uniform port paving at each side of the road.
            for r in (342, 403):
                arc = np.linspace(lo, hi, 76)
                radii = [r + 3.2 * sin(12 * a) * sin(pi * (a - lo) / (hi - lo)) for a in arc]
                for side in (-1, 1):
                    for i in range(len(arc) - 1):
                        angle = (arc[i] + arc[i + 1]) * 0.5
                        if min(abs(angle - x) for x in np.linspace(lo + 0.05, hi - 0.05, 6)) * r < 8:
                            continue
                        path = [
                            polar(arc[k], radii[k] + s * side, 1.671)
                            for k, s in ((i, 6.2), (i + 1, 6.2), (i + 1, 8.12), (i, 8.12))
                        ]
                        if side < 0:
                            path.reverse()
                        q.stone.faces.append(tuple(q.stone.point(p, STONE) for p in path))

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
                            w, d = rng.uniform(8.9, 15.8), rng.uniform(6.8, 8.5)
                            # Preserve the full 7 m arterial and a one metre verge.
                            gap = min(a - start, start + span - a)
                            w = min(w, 2 * ((r - d * 0.5) * sin(gap) - 4.5))
                            floors = rng.randint(1, 4)
                            top = self.wall(0, 0, 1.59, w, d, floors, rng.choice(GLASS), 0)
                            self.plant_room(0, 0, top, w, d, floors)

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
                w, d = rng.uniform(12, 21), rng.uniform(9, 18)
                top = self.wall(0, 0, 1.88, w, d, floors, rng.choice(GLASS), 0)
                self.plant_room(0, 0, top, w, d, floors)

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
                    if row < 2:
                        # Slide parcels inward at street corners, leaving the
                        # twin-tower blades and lobby columns off the pavement.
                        offset = (lane - round(lane)) * (hi - lo - 0.1) * r / 5
                        a += (1 if offset > 0 else -1) * max(0.0, 17.1 - abs(offset)) / r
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
        self.outskirts()
        self.walls.output("Harbour curtain walls", 0.26, 0.42)
        self.road.output("Harbour asphalt", 0.67, 0.02)


def build_city(quay):
    districts = Districts(quay)
    districts.waterways()
    districts.streets()
