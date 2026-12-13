"""Patinated brass instruments, stone colonnades and open lanterns of the sky court."""

from __future__ import annotations

from itertools import pairwise
from math import cos, pi, sin, tau
from random import Random

from estuary import EAST, UP, Geometry, radial
from mathutils import Vector

TRAVERTINE = (0.96, 0.88, 0.738)
RECESS = (0.56, 0.456, 0.34)
GILT = (0.874, 0.515, 0.16)
BRONZE = (0.364, 0.19, 0.087)
OBSIDIAN = (0.512, 0.318, 0.124)
ICE = (0.28, 0.68, 1)
NORTH = Vector((0, 1, 0)).freeze()


def _strip(mesh, sections, color, close=False):
    rings = [[mesh.point(p, color) for p in points] for points in sections]
    if close:
        rings.append(rings[0])
    else:
        mesh.faces.extend((tuple(rings[0]), tuple(reversed(rings[-1]))))
    for a, b in pairwise(rings):
        for j in range(len(a)):
            mesh.faces.append((a[j - 1], b[j - 1], b[j], a[j]))


def _ring(mesh, origin, x, y, radius, width, depth, color, steps=80, span=tau):
    normal = x.cross(y).normalized()
    sections = []
    for i in range(steps if span == tau else steps + 1):
        angle = span * i / steps
        d = x * cos(angle) + y * sin(angle)
        sections.append(
            [
                origin + d * (radius + k * 0.5 * depth) + normal * (side * 0.5 * width)
                for k, side in ((-1, -1), (1, -1), (1, 1), (-1, 1))
            ]
        )
    _strip(mesh, sections, color, span == tau)


def _disc(batch, point, r, h, color=TRAVERTINE, n=60):
    batch.sweep(((point - UP * h, r), (point - UP * h * 0.22, r), (point, r - min(h * 0.17, 0.073))), color, n)


def _column(batch, root, height, thick, steps=12):
    profile = (
        (0, 1.53),
        (0.039, 1.53),
        (0.062, 1.23),
        (0.088, 1.23),
        (0.11, 1),
        (0.89, 0.86),
        (0.9, 1.07),
        (0.93, 1.07),
        (0.962, 1.44),
        (1, 1.44),
    )
    batch.sweep([(root + UP * height * z, thick * k) for z, k in profile], TRAVERTINE, steps)


def _arch(batch, a, b, rise, width, detail):
    # A semicircular barrel and flat spandrel make the actual opening, including the soffit.
    axis = (b - a).normalized()
    side = axis.cross(UP)
    radius = 0.5 * (b - a).length
    center = (a + b) * 0.5 + UP * rise
    sections = []
    for i in range(detail + 1):
        theta = pi * i / detail
        d = axis * cos(theta) + UP * sin(theta)
        arch = center + radius * d
        edge = center + radius * (axis * cos(theta) + UP * 1.12)
        sections.append([p + side * k * width for p, k in ((arch, -1), (edge, -1), (edge, 1), (arch, 1))])
    _strip(batch, sections, TRAVERTINE)
    _ring(batch, center, axis, UP, radius, width * 2.22, radius * 0.093, TRAVERTINE, detail, pi)


def _finial(metal, p, s):
    profile = (
        (-0.05, 0.39),
        (0.33, 0.34),
        (0.48, 0.17),
        (0.78, 0.24),
        (1.16, 0.098),
        (1.34, 0.155),
        (1.73, 0.084),
        (2.73, 0.014),
    )
    metal.sweep([(p + UP * z * s, w * s) for z, w in profile], GILT, 10)


class Architecture:
    def __init__(self):
        self.marble = Geometry()
        self.metal = Geometry()
        self.shine = Geometry()
        self.globe = Geometry()
        self.patina = Geometry()

    def gallery(self, center, radius, hero=False):
        batch = self.marble
        steps = 16 if hero else 12
        h = radius * 0.64
        _disc(batch, center + UP * 0.16, radius * 1.19, 0.42)
        _disc(batch, center + UP * 0.35, radius * 1.125, 0.21)
        base = center + UP * 0.35
        top = base + UP * (h + radius * sin(pi / steps) * 1.12)
        for i in range(steps):
            angle = i * tau / steps
            d = radial(angle)
            a = base + radius * d
            b = base + radius * radial(angle + tau / steps)
            _column(batch, a, h, radius * 0.044, 16 if hero else 9)
            if hero:
                for k in (0.12, 0.89):
                    p = a + UP * h * k
                    _disc(self.metal, p, radius * 0.053, 0.082, GILT, 16)
            _arch(batch, a, b, h, radius * 0.065, 16 if hero else 10)
            if i < steps // 2:
                _ring(self.metal, top, d, UP, radius * 0.917, radius * 0.047, radius * 0.035, GILT, 38, pi)
            if hero:
                cornice = top + d * radius * 1.087
                self.metal.rail(cornice, cornice + UP * radius * 0.09, 0.086, GILT)
                if not i % 2:
                    _finial(self.metal, cornice + UP * radius * 0.096, radius * 0.055)
                for j in range(6):
                    q = a + d * (radius * 0.026) + radial(tau * j / 6) * radius * 0.024
                    self.metal.rail(q, q + UP * radius * 0.54, radius * 0.005, GILT)
        for ratio, offset, depth, color in (
            (1, 0.012, 0.049, RECESS),
            (1, 0.085, 0.1, TRAVERTINE),
            (1, 0.102, 0.021, RECESS),
        ):
            _ring(
                batch,
                top + UP * offset * radius,
                EAST,
                NORTH,
                radius * ratio,
                depth * radius,
                0.181 * radius,
                color,
                steps * 4,
            )
        for h in (0.18, 0.65):
            d = radius * 0.917
            _ring(
                self.metal,
                top + UP * h * d,
                EAST,
                NORTH,
                d * (1 - h * h) ** 0.5,
                0.021 * radius,
                0.028 * radius,
                GILT,
                64,
            )
        _finial(self.metal, top + UP * radius * 0.88, radius * 0.197)
        if hero:
            for h in (0.774, 0.794, 0.842):
                r = radius * (0.917**2 - h * h) ** 0.5
                _ring(self.metal, top + UP * h * radius, EAST, NORTH, r, 0.038 * radius, 0.041 * radius, GILT, 76)
            n = 16
            for i in range(n):
                a = top + radius * 0.31 * radial(tau * i / n) + UP * radius * 0.865
                b = top + radius * 0.59 * radial(tau * (i + 0.47) / n) + UP * radius * 0.703
                c = top + radius * 0.31 * radial(tau * (i + 1) / n) + UP * radius * 0.865
                self.metal.rail(a, b, 0.042, GILT)
                self.metal.rail(b, c, 0.042, GILT)
            for k in range(3):
                _disc(batch, center + UP * (0.76 + k * 0.3), radius * (0.42 - k * 0.067), 0.43, TRAVERTINE, 48)
            _finial(self.metal, center + UP * 1.47, radius * 0.159)

    def viaduct(self, start, end, count, depth):
        left, right = Vector(start), Vector(end)
        chord = right - left
        rise = chord.z
        chord.z = 0
        step = chord / count
        r = step.length * 0.5
        side = step.cross(UP).normalized()
        supports = []
        for i in range(count + 1):
            footing = left + step * i + UP * (rise * i / count)
            footing.z -= depth + r
            supports.append(footing)
            _disc(self.marble, footing + UP * 0.055, 1.92, 0.41, TRAVERTINE, 24)
            _column(self.marble, footing, depth, r * 0.143)
            if i == count:
                continue
            initial = len(self.marble.vertices)
            _arch(self.marble, footing, footing + step, depth, r * 0.426, 12)
            for point in self.marble.vertices[initial:]:
                point.z += (point - footing).dot(step) * rise / (count * step.length_squared)
            cap = footing + UP * (depth + r * 1.213)
            for sign in (-1, 1):
                p = cap + side * sign * r * 0.42
                self.marble.rail(p, p + step + UP * (rise / count), r * 0.126, TRAVERTINE)
                self.metal.rail(p + UP * 0.66, p + UP * 0.66 + step + UP * (rise / count), 0.057, GILT)
                for j in range(5):
                    post = p + step * (j / 5)
                    post.z += rise / count * j / 5
                    self.metal.rail(post, post + UP * 0.69, 0.047, BRONZE)
        return supports

    def obelisk(self, p, h):
        profile = (
            (0, 0.144),
            (0.09, 0.144),
            (0.115, 0.101),
            (0.137, 0.068),
            (0.85, 0.044),
            (0.876, 0.102),
            (0.922, 0.102),
            (0.949, 0.077),
            (1, 0.047),
        )
        self.marble.sweep([(p + UP * h * z, h * r) for z, r in profile], TRAVERTINE, 8)
        _finial(self.metal, p + UP * h, h * 0.127)
        for i in range(4):
            d = radial(i * pi * 0.5) * h
            self.metal.rail(p + d * 0.066 + UP * h * 0.12, p + d * 0.043 + UP * h * 0.86, 0.011 * h, GILT)

    def platform(self, p, r):
        sides = 80 if r > 11 else 48
        for z, h, factor, tint in (
            (-0.81, 0.46, 0.973, RECESS),
            (-0.51, 0.31, 1, TRAVERTINE),
            (-0.19, 0.33, 0.983, TRAVERTINE),
            (-0.02, 0.18, 1.007, TRAVERTINE),
        ):
            _disc(self.marble, p + UP * z, r * factor, h, tint, sides)
        _ring(self.metal, p - UP * 0.204, EAST, NORTH, r * 1.006, 0.085, 0.034, GILT, sides)
        for factor in (0.804, 0.76):
            _ring(self.metal, p - UP * 0.012, EAST, NORTH, r * factor, 0.025, 0.076, GILT, sides)

    def _engraving(self, p, x, y, radius, width, depth, n):
        normal = x.cross(y).normalized()
        _ring(self.metal, p, x, y, radius, width, depth, OBSIDIAN, n * 3)
        for sign in (-1, 1):
            _ring(self.metal, p + normal * sign * width * 0.458, x, y, radius, 0.133 * width, 1.28 * depth, GILT, n * 3)
        # Two inlaid copper paths follow the braided central fret around the graduated brass.
        for sign in (-1, 1):
            line = []
            for i in range(n * 3 + 1):
                t = i * tau / (n * 3)
                d = x * cos(t) + y * sin(t)
                line.append(p + d * (radius + 0.509 * depth) + normal * sign * width * 0.293 * sin(t * n / 3))
            for a, b in pairwise(line):
                self.patina.rail(a, b, 0.037)
        for i in range(n):
            v = tau * i / n
            d = x * cos(v) + y * sin(v)
            tangent = y * cos(v) - x * sin(v)
            q = p + d * (radius + 0.525 * depth)
            extent = width * (0.316 if not i % 3 else 0.147)
            self.metal.rail(q - normal * extent, q + normal * extent, 0.036, GILT)
            if i % 3 == 0:
                foot = q + tangent * 0.21
                root = foot + d * 0.014
                corners = (
                    root + normal * 0.32 * width,
                    root + tangent * 0.23,
                    root - normal * 0.32 * width,
                    root - tangent * 0.23,
                )
                for a, b in pairwise((*corners, corners[0])):
                    self.metal.rail(a, b, 0.032, GILT)
            if i % 9 == 0:
                self.shine.rail(q - d * 0.01, q + d * 0.12, 0.118, ICE)

    def armillary(self, p):
        for height, r, h, tint in (
            (0.62, 10.3, 0.72, TRAVERTINE),
            (0.76, 9.9, 0.15, RECESS),
            (1.2, 9.34, 0.46, TRAVERTINE),
        ):
            _disc(self.marble, p + UP * height, r, h, tint, 96)
        for i in range(12):
            v = radial(i * tau / 12)
            lower = p + v * 8.78 + UP * 1.18
            upper = p + v * 6.06 + UP * 3.38
            self.metal.sweep(((lower, 0.43), (upper, 0.268)), BRONZE, 12)
        _ring(self.metal, p + UP * 3.35, EAST, NORTH, 6.24, 0.606, 0.74, GILT, 128)
        center = p + UP * 11.17
        # Distinct ecliptic, equatorial and meridian planes with inset graduation marks.
        x = (EAST + UP * 0.345).normalized()
        y = x.cross(NORTH).normalized()
        self._engraving(center, x, (NORTH + y * 0.61).normalized(), 13.3, 1.7, 0.45, 108)
        self._engraving(center, radial(-0.224), UP, 10.84, 1.287, 0.353, 90)
        self._engraving(center, (x * 1.168 + NORTH).normalized(), y, 10.29, 1.186, 0.284, 72)
        self._engraving(center, x, (NORTH - y * 0.198).normalized(), 7.86, 0.844, 0.228, 72)
        pole = Vector((0.362, 0.228, 0.904)).normalized()
        self.metal.rail(center - pole * 11.57, center + pole * 11.77, 0.094, GILT)
        _finial(self.metal, center + pole * 11.54, 0.72)
        for k in range(3):
            yy = radial(0.28 + pi * k / 3)
            _ring(self.metal, center, yy, UP, 4.35, 0.088, 0.14, GILT, 72)
        _ring(self.shine, center, x, NORTH, 4.47, 0.12, 0.15, ICE, 88)
        _ring(self.shine, center + UP * 0.41, x, NORTH, 4.86, 0.056, 0.056, ICE, 88)
        profile = [(center + UP * 3.83 * sin(pi * i / 32), 3.83 * cos(pi * i / 32)) for i in range(-15, 16)]
        self.globe.sweep(profile, (0.026, 0.17, 0.68), 72)
        rng = Random(2518)
        for i in range(247):
            z = rng.uniform(-0.97, 0.97)
            d = radial(rng.random() * tau) * (1 - z * z) ** 0.5 + UP * z
            point = center + d * rng.uniform(3.846, 3.944)
            weight = rng.uniform(0.013, 0.054)
            self.shine.rail(point - d * 0.078, point + d * 0.032, weight, ICE)
            if not i % 12:
                self.shine.rail(point - UP * 0.191, point + UP * 0.191, 0.017, ICE)
                self.shine.rail(point - EAST * 0.13, point + EAST * 0.13, 0.014, ICE)
        for k in range(2):
            path = []
            for i in range(148):
                t = i * tau / 147
                a = radial(t)
                z = 1.47 * sin(2 * t + tau * k / 3) + 0.21 * cos(6 * t)
                path.append(center + a * (3.86**2 - z * z) ** 0.5 + UP * z)
            for a, b in pairwise(path):
                self.shine.rail(a, b, 0.011, ICE)
        for j in (0, 4):
            z = (j - 2) * 1.149
            t = (3.83**2 - z * z) ** 0.5
            _ring(self.shine, center + UP * z, EAST, NORTH, t, 0.035, 0.051, ICE, 72)

    def output(self):
        stone = self.marble.output("Ivory arcade", 0.58)
        self.metal.output("Armillary / engraved brass", 0.276, 0.823)
        self.patina.output("Armillary / copper braid", 0.318, 0.796)
        crystal = self.globe.output("Armillary / blue crystal", 0.156, 0.47)
        crystal.data.shade_smooth()
        lights = self.shine.output("Armillary / stellar marks", 0.23)
        for obj, color, strength in ((crystal, (0.003, 0.035, 0.393, 1), 1.17), (lights, (0.42, 0.81, 1, 1), 3.4)):
            shader = obj.data.materials[0].node_tree.nodes.get("Principled BSDF")
            shader.inputs["Emission Color"].default_value = color
            shader.inputs["Emission Strength"].default_value = strength
        return stone
