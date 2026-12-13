"""Build a contemporary performance basin and a bronze-screened civic theatre.

From the repository, in an external Blender 5.3 process:
blender --background --factory-startup --python tools/asset_pipeline/blender/quay.py -- --out reports/quay
Pass --masters reports/quay to republish the edited master into another folder.
The light levels are for the game's night exposure, with the water rendered separately.

Architectural references: https://heatherwick.com/project/bund-finance-centre/
https://www.kingscrossstation.co.uk/things-to-do/granary-square-fountains/
https://www.snohetta.com/projects/shanghai-grand-opera-house and
https://www.dpa.com.sg/projects/esplanade-theatres-on-the-bay/
The buildings, lighting and geometry are original. The basalt uses the project's
packed Poly Haven CC0 scan, as documented in tools/asset_pipeline/terrain/NOTICE.md.
"""

from __future__ import annotations

import argparse
import sys
from itertools import pairwise
from math import cos, exp, pi, sin, tau
from pathlib import Path
from random import Random

import bpy
from mathutils import Vector

# Coordinates in the local frame of each facade. +Y is away from the basin.
SLATE = (0.059, 0.063, 0.079)
STONE = (0.412, 0.366, 0.306)
FRAME = (0.071, 0.045, 0.033)
COPPER = (0.491, 0.264, 0.104)
CHARCOAL = (0.022, 0.029, 0.042)
WARM = (1.0, 0.74, 0.47)
CANOPY = (0.04, 0.077, 0.033)
HEIGHT = 1.35
FRONT = 0.31
PITCH = tau / 18
UP = Vector((0, 0, 1)).freeze()


def polar(a, r, z):
    return Vector((r * sin(a), r * cos(a), z))


def _shade(c, s):
    return tuple(min(1, v * s) for v in c)


class Quay:
    def __init__(self):
        from estuary import Geometry

        self.rng = Random(170622)
        self.stone = Geometry()
        self.sea = Geometry()
        self.deck = Geometry()
        self.iron = Geometry()
        self.copper = Geometry()
        self.shell = Geometry()
        self.glass = Geometry()
        self.lit = Geometry()
        self.strip = Geometry()
        self.letters = Geometry()
        self.leaves = Geometry()

        self.spray_rng = Random(94741)
        self.interiors = Random(6640)
        self.frame(0, 0)

    def frame(self, a, r):
        self.n = polar(a, 1, 0)
        self.t = Vector((cos(a), -sin(a), 0))
        self.origin = self.n * r

    def pos(self, x, y, h):
        return self.origin + self.t * x + self.n * y + UP * h

    def box(self, mesh, p, size, c, *, trim=False):
        """Architectural prisms. Thin mullions omit concealed side and cap surfaces."""
        x, y, h = p
        dx, dy, dz = (v / 2 for v in size)
        front = self.pos(x, y - dy, h)
        half = self.t * dx
        up = UP * dz
        a = [
            mesh.point(front + half * s + up * v, c, shade)
            for s, v, shade in ((-1, -1, 0.76), (1, -1, 0.8), (1, 1, 1), (-1, 1, 0.96))
        ]
        mesh.faces.append(tuple(a))
        if trim:
            return
        back = front + self.n * (2 * dy)
        b = [
            mesh.point(back + half * s + up * v, c, 0.76 if v < 0 else 0.91)
            for s, v in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]
        mesh.faces.append(tuple(reversed(b)))
        for i in range(4):
            mesh.faces.append((a[i - 1], b[i - 1], b[i], a[i]))

    def panel(self, mesh, p, w, h, color):
        self.box(mesh, p, (w, 0, h), color, trim=True)

    def band(self, mesh, profile, color, n=144, a=0, b=tau):
        # Increase radius outwards and height upwards. The step profile winds
        # from the submerged quay face up onto the dry horizontal paving.
        rows = []
        for radius, height, shade in profile:
            rows.append([mesh.point(polar(a + (b - a) * i / n, radius, height), color, shade) for i in range(n + 1)])
        for low, high in pairwise(rows):
            for j in range(n):
                mesh.faces.append((low[j], low[j + 1], high[j + 1], high[j]))

    def revetment(self):
        self.band(self.sea, [(76.65, -5, 0.23), (76.65, -0.08, 0.52), (76.67, 0.24, 0.76)], (0.58, 0.58, 0.58))
        for i in range(4):
            r = 76.50 + i * 0.81
            z = 0.23 + i * 0.28
            self.band(
                self.stone,
                [
                    (r, z, 0.32),
                    (r, z + 0.215, 0.67),
                    (r - 0.026, z + 0.258, 1.03),
                    (r + 0.001, z + 0.28, 1.1),
                    (r + 0.815, z + 0.28, 0.98),
                ],
                (0.28, 0.245, 0.198),
            )
        self.band(
            self.deck,
            [
                (79.74, HEIGHT, 1),
                (84, HEIGHT, 1),
                (93, HEIGHT, 0.81),
                (113, HEIGHT, 0.51),
                (147, HEIGHT, 0.22),
            ],
            (0.21, 0.186, 0.174),
        )
        for r in (80.2, 83.4, 92.8):
            self.band(self.copper, [(r, HEIGHT + 0.01, 0.48), (r + 0.084, HEIGHT + 0.01, 0.78)], COPPER)
        for i in range(96):
            a = i * tau / 96
            self.frame(a, 77)
            if i % 3 != 1:
                self.panel(self.strip, (0, -0.52, 0.396), 1.33, 0.041, (0.33, 0.22, 0.16))
            if i % 2 == 0:
                self.box(self.iron, (0, 3.86, 1.745), (0.135, 0.135, 0.79), CHARCOAL)
                self.box(self.strip, (0, 3.86, 2.095), (0.145, 0.145, 0.086), (0.83, 0.76, 0.58))
                self.box(self.iron, (0, 3.86, 2.17), (0.174, 0.174, 0.066), FRAME)
                self.panel(self.lit, (0, 3.79, 1.86), 0.074, 0.249, (0.063, 0.041, 0.026))
            if i % 4 == 1:
                for z in (1.7, 1.94, 2.23):
                    self.box(self.iron, (0, 3.1, z), (6.22, 0.036, 0.041), FRAME)
                for x in (-3.04, 0, 3.04):
                    self.box(self.iron, (x, 3.1, 1.8), (0.054, 0.054, 0.95), FRAME)
            if i % 4 == 0:
                self.box(self.stone, (0, 5.2, 1.55), (4.43, 0.81, 0.4), SLATE)
                self.box(self.copper, (0, 5.2, 1.77), (4.59, 0.92, 0.092), COPPER)
                self.panel(self.strip, (0, 4.79, 1.66), 3.7, 0.038, (0.19, 0.16, 0.11))

    def furnishings(self, x, y, z, width, level, bright):
        # Keep storefront details dimensional. Opaque objects and the recessed
        # back wall share no transparent surfaces or billboard shortcuts.
        rng = self.interiors
        count = rng.choice((1, 2, 3))
        shade = _shade((0.129, 0.063, 0.024), bright + 0.06)
        counter = rng.choice((0.58, 0.86, 1.12))
        side = rng.choice((-1, 1))
        typ = rng.randrange(4) if not level else rng.choice((2, 3))
        if typ == 0:
            # A set of hand-thrown ceramic silhouettes on individual plinths.
            for k in range(count):
                u = x + side * width * 0.11 + (k - (count - 1) * 0.5) * 0.86
                h = counter + rng.uniform(-0.16, 0.23)
                self.box(self.lit, (u, y + 0.93, z + h * 0.5), (0.59, 0.55, h), shade)
                self.panel(self.strip, (u, y + 0.64, z + h - 0.06), 0.47, 0.031, (0.56, 0.45, 0.32))
                p = self.pos(u, y + 0.93, z + h)
                s = rng.uniform(0.41, 0.92)
                self.iron.sweep(
                    (
                        (p, 0.127),
                        (p + UP * s * 0.28, 0.24),
                        (p + UP * s * 0.63, 0.18),
                        (p + UP * s * 0.81, 0.091),
                        (p + UP * s, 0.093),
                    ),
                    FRAME,
                    7,
                )
        elif typ == 1:
            # Coffee counter, under-counter light, stools, and upright menus.
            self.box(self.lit, (x, y + 1.43, z + 0.49), (width * 0.75, 0.63, 0.98), shade)
            self.panel(self.strip, (x, y + 1.09, z + 0.91), width * 0.75, 0.034, (0.43, 0.29, 0.11))
            self.panel(self.iron, (x + side * 1.46, y + 1.45, z + 1.39), 0.51, 0.84, CHARCOAL)
            for k in (-1, 0, 1):
                u = x + 0.845 * k
                self.box(self.iron, (u, y + 0.62, z + 0.63), (0.48, 0.33, 0.116), FRAME)
                for sign in (-1, 1):
                    self.panel(self.iron, (u + sign * 0.16, y + 0.55, z + 0.31), 0.067, 0.62, FRAME)
        elif typ == 2:
            # A branchlike installation behind a recessed display case.
            p = self.pos(x - width * 0.26 * side, y + 1.58, z)
            self.shell.sweep(((p, 0.22), (p + UP * 0.65, 0.32)), SLATE, 7)
            for _ in range(4):
                tip = p + self.t * rng.uniform(-0.8, 0.8) + UP * rng.uniform(1.67, 2.55)
                self.iron.rail(p + UP * 0.54, tip, 0.04, FRAME)
                self.shell.sweep(((tip - UP * 0.34, 0.15), (tip, 0.33), (tip + UP * 0.47, 0.097)), CANOPY, 6)
            self.panel(self.lit, (x + side * 0.72, y + 1.52, z + 0.35), 1.47, 0.7, shade)
            self.panel(self.iron, (x + side * 0.72, y + 1.5, z + 0.79), 1.53, 0.18, SLATE)
        else:
            # Backlit shelving at the upper windows.
            for k in range(3):
                u = x + side * width * 0.151
                h = z + 0.61 + k * 0.68
                self.panel(self.iron, (u, y + 1.35, h), width * 0.52, 0.092, FRAME)
                for i in range(rng.randrange(1, 5)):
                    ht = rng.uniform(0.11, 0.41)
                    self.panel(
                        self.iron, (u + (i - 1.5) * 0.51, y + 1.46, h + ht * 0.5), rng.uniform(0.09, 0.35), ht, CHARCOAL
                    )
            for j in (-1, 1):
                self.panel(self.iron, (u + j * width * 0.24, y + 1.34, z + 1.17), 0.068, 2.34, FRAME)
        if level == 0:
            # The lobby's brass sill tilts into a shaded stone soffit.
            self.panel(self.lit, (x, y - 0.12, z + 0.081), width - 0.14, 0.162, shade)
            self.panel(self.lit, (x, y - 0.09, z + 4.10), width - 0.069, 0.266, _shade(shade, 0.7))
            self.panel(self.strip, (x, y - 0.10, z + 3.994), width - 0.14, 0.036, _shade(WARM, 0.22 * bright))
            for k in (-1, 1):
                self.panel(self.iron, (x + 0.093 * k, y - 0.165, z + 1.12), 0.037, 0.71, FRAME)
            self.panel(self.iron, (x, y - 0.157, z + 1.74), 0.043, 3.48, FRAME)
            self.panel(self.lit, (x - width * 0.5 + 0.106, y - 0.162, z + 1.87), 0.075, 3.68, shade)

    def room(self, x, y, z, width, h, level):
        """Actual recessed bays. Sample asymmetric pools of light on their back walls."""
        rng = self.rng
        tint = rng.choice(((1, 0.74, 0.55), (1, 0.47, 0.28), (0.95, 0.85, 0.86), (0.84, 0.8, 1)))
        bright = rng.choice((0.024, 0.064, 0.13, 0.22, 0.44, 0.62)) * (0.36 if level else 0.73)
        spot = rng.uniform(0.26, 0.74)
        back = y + 2.16
        rows = []
        for v in (0, 0.2, 0.52, 0.89, 1):
            ids = []
            for u in (0, 0.12, 0.28, 0.44, 0.60, 0.76, 0.88, 1):
                cone = exp(-(((u - spot) / (0.36 - 0.194 * v)) ** 2))
                amount = bright * (0.07 + 1.09 * cone + 0.035 * v) * (1 - 0.57 * (u in (0, 1)))
                p = self.pos(x + width * (u - 0.5), back, z + h * v)
                ids.append(self.lit.point(p, tint, amount))
            rows.append(ids)
        for first, second in pairwise(rows):
            for k in range(7):
                self.lit.faces.append((first[k], first[k + 1], second[k + 1], second[k]))
        self.panel(self.glass, (x, y - 0.03, z + h * 0.5), width - 0.044, h, (0.20, 0.28, 0.36))
        self.box(self.iron, (x - width * 0.5, y, z + h * 0.5), (0.125, 0.31, h), FRAME)
        for dx in (-0.166, 0.166):
            self.panel(self.iron, (x + width * dx, y - 0.068, z + h * 0.5), 0.055, h, FRAME)
        self.panel(self.iron, (x, y - 0.071, z + h * 0.82), width, 0.067, FRAME)
        if bright > 0.13:
            self.panel(self.strip, (x, y + 0.3, z + h - 0.095), width * 0.82, 0.049, _shade(WARM, bright * 0.66))
            for i in (-1, 1):
                p = x + i * width * 0.21
                self.panel(self.iron, (p, y + 0.65, z + h * 0.86), 0.026, h * 0.29, FRAME)
                self.box(self.lit, (p, y + 0.65, z + h * 0.702), (0.43, 0.36, 0.16), _shade(tint, 0.97))
        self.furnishings(x, y, z, width, level, bright)

    def block(self, i):
        angle = FRONT + PITCH * i
        rng = self.rng
        levels = (2, 2, 2, 1, 2, 3, 1, 2, 1, 1, 2, 1, 2, 2, 2, 1, 2, 2)[i]
        front = rng.uniform(99, 105) if i not in (0, 1, 17) else 100
        self.frame(angle, front)
        width = 30 if i % 4 else 32
        top = HEIGHT + levels * 5.18
        shell = _shade(rng.choice((STONE, SLATE, FRAME)), rng.uniform(0.63, 1.34))
        self.box(self.shell, (0, 9, (HEIGHT + top) / 2), (width, 10.84, top - HEIGHT), shell)
        for sign in (-1, 1):
            self.box(
                self.shell, (sign * (width / 2 - 0.52), 1.5, (HEIGHT + top) / 2), (1.09, 4.45, top - HEIGHT), shell
            )
        bays = 4 if i % 3 else 5
        span = (width - 2.1) / bays
        for level in range(levels):
            z = HEIGHT + level * 5.18
            inset = 0.51 * level
            self.box(self.shell, (0, 1.2, z + 0.14), (width + 0.11, 6.35, 0.28), SLATE)
            for j in range(bays):
                self.room((j - 0.5 * bays + 0.5) * span, inset, z + 0.28, span, 4.25, level)
            self.box(self.shell, (0, 1.32, z + 4.89), (width + 0.18, 6.11, 0.73), shell)
            self.box(self.copper, (0, -1.78, z + 4.68), (width + 0.26, 0.29, 0.17), COPPER)
            if level == 0:
                for j in range(0, bays + 1, 2):
                    x = (j - 0.5 * bays) * span
                    self.box(self.shell, (x, -1.69, z + 2.37), (0.37, 0.58, 4.74), shell)
                    self.panel(self.strip, (x, -1.987, z + 2.33), 0.048, 3.46, (0.42, 0.27, 0.16))
            if level and i % 3 == 1:
                self.box(self.copper, (0, -1.89, z + 1.13), (width, 0.09, 0.089), COPPER)
                for k in range(13):
                    self.panel(self.iron, ((k - 6) * width / 13, -1.86, z + 0.66), 0.064, 0.88, FRAME)
        self.box(self.shell, (0, 6.48, top + 0.55), (width + 0.25, 16.85, 1.21), shell)
        self.box(self.copper, (0, 6.55, top + 1.20), (width + 0.31, 17.08, 0.12), _shade(COPPER, 0.65))
        # Recess plant rooms into the shopping roofs. The sculpted theatre
        # already roofs the first three blocks with its continuous cornice.
        if i not in (0, 1, 17):
            self.arcade(i, top + 0.56, width)
            self.box(self.shell, (2, 9, top + 1.76), (10.21, 5.1, 1.19), SLATE)
            for j in range(4):
                self.box(self.iron, (-8.7 + 3.6 * j, 3.31, top + 1.72), (2.46, 3.39, 0.97), STONE)
                self.box(self.shell, (-8.7 + 3.6 * j, 3.31, top + 2.17), (2.25, 3.12, 0.19), SLATE)

    def arcade(self, i, z, width):
        """Shade the shops with fabric awnings and inset cornice lights."""
        # The main entry stays open. The smaller galleries have no advertising boards.
        self.panel(self.iron, (0, -1.972, z), width - 1.52, 0.76, CHARCOAL)
        self.panel(self.copper, (0, -2.002, z + 0.24), width - 1.31, 0.064, COPPER)
        self.panel(self.lit, (0, -2.014, z - 0.16), width - 1.20, 0.12, (0.115, 0.077, 0.044))
        for k in (-1, 1):
            x = k * (width * 0.5 - 2.71)
            self.box(self.stone, (x, -1.93, z), (0.41, 0.42, 1.06), STONE)
            self.panel(self.lit, (x, -2.15, z), 0.19, 0.56, (0.39, 0.31, 0.24))
        if i % 3 == 0:
            return
        paint = (0.205, 0.149, 0.111) if i % 2 else (0.095, 0.113, 0.141)
        for side in (-1, 1):
            x = side * width * 0.256
            tip = HEIGHT + 3.72
            rail = width * 0.174
            pts = [
                self.pos(x + s * rail, t, h)
                for s, t, h in ((-1, -3.74, tip), (1, -3.74, tip), (1, -1.87, tip + 0.73), (-1, -1.87, tip + 0.73))
            ]
            self.shell.faces.append(tuple(self.shell.point(p, paint) for p in pts))
            self.panel(self.shell, (x, -3.74, tip - 0.111), 2 * rail, 0.224, paint)
            self.panel(self.lit, (x, -3.747, tip - 0.19), 2 * rail, 0.038, (0.47, 0.34, 0.18))
            for j in (-1, 1):
                ledge = self.pos(x + rail * j * 0.88, -3.69, tip - 0.092)
                self.iron.rail(ledge, self.pos(x + rail * j * 0.88, -1.819, tip + 0.72), 0.048, FRAME)
                self.iron.rail(ledge, self.pos(x + rail * j * 0.88, -1.821, tip - 0.55), 0.039, FRAME)

    def _foyer_section(self, i, a, y, h, e):
        # A curved back wall behind the glass. The brighter bands are local
        # grazers, not one constant glow across the whole frontage.
        u = i / 152
        floor = e + 1.14
        ceiling = h - 0.39
        depth = 1.31 + 0.43 * sin(7 * tau * u)
        warmth = 0.46 + 0.39 * sin(tau * u * 3.47 + 0.83) + 0.15 * sin(13 * tau * u)
        timber = (0.89, 0.61, 0.37)
        glazed = (0.48, 0.655, 0.89)
        mat = tuple(
            t * (0.31 + 0.69 * warmth) + g * (0.69 - 0.69 * warmth) for t, g in zip(timber, glazed, strict=True)
        )
        fan = 0.44 + 0.34 * cos(15 * tau * u) + 0.22 * cos(9 * tau * u - 0.71)
        row = []
        for v in (0, 0.04, 0.126, 0.33, 0.63, 0.85, 0.954, 1):
            r = y + depth - 0.51 * sin(pi * v)
            z = floor + v * (ceiling - floor)
            # The stone parapet hides the uplight. Diffuse skylight in the
            # centre is intentionally darker than the first row of shops.
            spread = exp(-(((v - 0.095) / 0.162) ** 2))
            bounce = exp(-(((v - 0.928) / 0.196) ** 2))
            intensity = (0.016 + 0.084 * spread + 0.097 * bounce + 0.024 * v) * (0.37 + 0.78 * fan)
            row.append(self.lit.point(polar(a, r, z), mat, intensity))
        return row

    def _structure(self, i, a, y, h, e):
        """Forked load-bearing ribs sit behind the raised leading edge."""
        self.frame(a, y)
        # A thin shadow gap and a deeper bronze mullion share the same reveal.
        lower = e + 1.11
        upper = h - 0.295
        if i % 4 == 0:
            self.iron.rail(self.pos(0, 0.006, lower), self.pos(0, -0.561, upper), 0.057, FRAME)
            if i % 8 == 0:
                self.copper.rail(self.pos(0, -0.078, lower), self.pos(0, -0.667, upper), 0.038, COPPER)
        if i % 16 != 4:
            return
        # Outer stone footing and an open V-head between the two balcony rails.
        base = self.pos(0, 0.48, HEIGHT)
        fork = self.pos(0, 0.23, e - 0.82)
        self.stone.sweep(
            ((base, 0.521), (base + UP * 0.41, 0.521), (base + UP * 0.53, 0.386), (fork, 0.267)), STONE, 10
        )
        self.copper.sweep(((fork - UP * 0.12, 0.289), (fork + UP * 0.155, 0.331)), COPPER, 10)
        self.copper.sweep(((base + UP * 0.405, 0.527), (base + UP * 0.475, 0.527)), COPPER, 10)
        # A floor washer is aimed along the column. Its projected falloff
        # follows the taper so the stone still reads at night.
        pairs = []
        for t, intensity in ((0.05, 0.05), (0.12, 0.22), (0.36, 0.071), (0.69, 0.021), (1, 0.013)):
            p = base.lerp(fork, t) - self.n * (0.43 - 0.144 * t)
            w = 0.059 + 0.125 * t
            pairs.append([self.lit.point(p + self.t * w * s, WARM, intensity) for s in (-1, 1)])
        for left, right in pairwise(pairs):
            self.lit.faces.append((left[0], left[1], right[1], right[0]))
        for side in (-1, 1):
            tip = self.pos(side * 2.22, 0.04, e + 1.13)
            self.stone.sweep(((fork, 0.211), (tip, 0.138)), STONE, 8)
            self.copper.rail(fork - self.n * 0.21, tip - self.n * 0.16, 0.041, COPPER)
        if i not in (4, 148):
            pendant = self.pos(0, -0.57, e - 1.47)
            self.iron.rail(self.pos(0, -0.57, e + 0.29), pendant, 0.034, FRAME)
            self.copper.sweep(((pendant - UP * 0.18, 0.40), (pendant + UP * 0.14, 0.18)), COPPER, 10)
            self.lit.sweep(((pendant - UP * 0.275, 0.32), (pendant - UP * 0.174, 0.376)), (0.49, 0.38, 0.26), 10)

    @staticmethod
    def _balcony(a, y, e):
        return [
            (a, y - 0.055, e + 1.141),
            (a, y - 0.61, e + 1.022),
            (a, y - 0.685, e + 0.966),
            (a, y - 0.68, e + 0.806),
            (a, y - 0.291, e + 0.782),
            (a, y - 0.315, e + 0.147),
            (a, y - 0.409, e + 0.068),
            (a, y - 0.405, e - 0.052),
            (a, y + 2.06, e - 0.11),
        ]

    @staticmethod
    def _roof(a, y, h):
        return [
            (a, y - 0.667, h - 0.411),
            (a, y - 1.415, h - 0.249),
            (a, y - 1.423, h - 0.044),
            (a, y - 1.336, h + 0.222),
            (a, y + 0.04, h + 0.209),
            (a, y + 6, max(13.69, h - 1.36)),
            (a, 111.5, 14),
            (a, 111.5, 13.43),
            (a, y + 6, max(13.23, h - 1.82)),
            (a, y - 0.667, h - 0.411),
        ]

    def _balcony_bays(self, curtain, roof, foyer):
        for i, (first, second) in enumerate(pairwise(curtain)):
            for j in range(8):
                layer = self.copper
                color = _shade(COPPER, 0.54 + 0.31 * cos(i * 0.17))
                if j in (2, 6):
                    layer = self.strip
                    color = (0.34, 0.21, 0.099) if j == 2 else (0.082, 0.047, 0.019)
                elif j == 4:
                    layer = self.lit
                    color = _shade((0.096, 0.049, 0.028), 0.68 + 0.24 * sin(i * 0.26))
                points = [first[j + 1], second[j + 1], second[j], first[j]]
                layer.faces.append(tuple(layer.point(polar(*p), color) for p in points))
            pane = [first[0], second[0], roof[i + 1][0], roof[i][0]]
            self.glass.faces.append(tuple(self.glass.point(polar(*p), (0.112, 0.171, 0.241)) for p in pane))
            # Handrail within the recessed upper gallery. The glass can be
            # seen between rails even at a grazing angle from the promenade.
            a, b = (polar(*v[0]) + UP * 0.47 for v in (first, second))
            self.iron.faces.append(tuple(self.iron.point(p, FRAME) for p in (a, b, b + UP * 0.065, a + UP * 0.065)))
            if i % 8 == 0:
                theta, radius, z = first[0]
                self.frame(theta, radius)
                self.box(self.iron, (0, 0.06, z + 0.293), (0.088, 0.21, 0.62), FRAME)
            for j in range(len(foyer[i]) - 1):
                left, right = foyer[i], foyer[i + 1]
                self.lit.faces.append((left[j], right[j], right[j + 1], left[j + 1]))

    def _cornice(self, roof):
        """Continuous folded roof. Wind slabs outwards on both faces."""
        for i, (first, second) in enumerate(pairwise(roof)):
            for j in range(9):
                layer = self.copper if j in (0, 2, 3, 7) else self.shell
                color = COPPER if layer is self.copper else SLATE
                if j == 1:
                    layer = self.strip
                    color = (0.384, 0.268, 0.159)
                elif j == 8:
                    layer = self.lit
                    color = (0.065, 0.042, 0.027)
                elif j in (4, 5):
                    color = _shade((0.121, 0.157, 0.183), 0.92 + 0.056 * sin(i * 0.72))
                points = [first[j], second[j], second[j + 1], first[j + 1]]
                layer.faces.append(tuple(layer.point(polar(*p), color) for p in points))
            if i % 4 == 0:
                for j in (4, 5):
                    p, q = polar(*first[j]), polar(*first[j + 1])
                    self.iron.rail(p + UP * 0.057, q + UP * 0.057, 0.067, FRAME)
                p, q = polar(*first[8]), polar(*first[9])
                self.copper.rail(p - UP * 0.111, q - UP * 0.116, 0.145, FRAME)

    def _rib(self, path, widths, glow):
        """A tapered champagne bronze section with a recessed luminous arris."""
        # Path runs upwards and then across the front. Keep the section
        # perpendicular to the centreline on the local tangent plane.
        profiles = []
        for j, (point, width) in enumerate(zip(path, widths, strict=True)):
            tangent = (path[min(j + 1, len(path) - 1)] - path[max(0, j - 1)]).normalized()
            out = Vector((-point.x, -point.y, 0)).normalized()
            side = tangent.cross(out).normalized()
            normal = side.cross(tangent).normalized()
            shape = ((-1, -0.16), (-1, 0.102), (-0.57, 0.152), (0.41, 0.152), (1, 0.084), (1, -0.16))
            profiles.append([point + side * (x * width) + normal * z for x, z in shape])
        for a, b in pairwise(profiles):
            for i in range(6):
                pts = (a[i - 1], a[i], b[i], b[i - 1])
                layer = self.lit if i == 3 and glow else self.copper
                paint = (0.137, 0.096, 0.06) if layer is self.lit else _shade(COPPER, 0.48 if i in (1, 5) else 1.1)
                layer.faces.append(tuple(layer.point(p, paint) for p in pts))

    def _fan_roof(self, curtain, roof):
        # Each branch joins its neighbour above one of nine structural bays.
        # The ribbon is offset in front of the glazing along the entire arc.
        for i in range(4, 149, 16):
            for sign in (-1, 1):
                if not 0 <= i + sign * 8 < len(roof):
                    continue
                path = []
                widths = []
                for k in range(9):
                    j = i + k * sign
                    a = roof[j][0][0]
                    t = k / 8
                    curve = (2 * t - t * t) ** 0.533
                    foot = polar(*curtain[j][0])
                    ridge = polar(*roof[j][0])
                    p = foot.lerp(ridge, curve * 0.956)
                    path.append(p - polar(a, 0.216, 0))
                    widths.append(0.222 - 0.125 * curve)
                self._rib(path, widths, True)
            # A recessed bronze shoe spans the two roots at the balcony.
            a, r, z = curtain[i][0]
            self.frame(a, r)
            self.box(self.copper, (0, -0.289, 0.08 + z), (0.54, 0.62, 0.51), COPPER)
            self.panel(self.lit, (0, -0.609, z + 0.092), 0.32, 0.164, (0.34, 0.24, 0.13))

    def _esplanade(self):
        """Two bands of edge-set stone with flush brass lighting on the upper terrace."""
        self.band(self.stone, [(83.58, HEIGHT + 0.017, 0.67), (84.04, HEIGHT + 0.017, 0.95)], (0.22, 0.192, 0.162))
        self.band(self.iron, [(84.05, HEIGHT + 0.019, 0.53), (84.183, HEIGHT + 0.019, 0.57)], FRAME)
        for i in range(88):
            a = FRONT + tau * i / 88
            self.frame(a, 83.82)
            # A wide radial course and short ribs divide the paving. The
            # sockets clear the handrails and stop before the first planter.
            self.box(self.stone, (0, 1.52, HEIGHT + 0.012), (0.32, 2.89, 0.029), (0.189, 0.165, 0.137))
            if i % 2:
                continue
            self.box(self.iron, (0, -0.026, HEIGHT + 0.022), (0.65, 0.32, 0.042), CHARCOAL)
            self.box(self.lit, (0, -0.026, HEIGHT + 0.052), (0.45, 0.155, 0.026), (0.29, 0.209, 0.145))
        for sign in (-1, 1):
            self.frame(FRONT, 89.7)
            for side in (-1, 1):
                x = sign * 5.98 + 0.063 * side
                low = self.pos(x, -0.094, HEIGHT + 1.01)
                high = self.pos(x, 2.71, HEIGHT + 1.917)
                self.copper.rail(low, high, 0.049, COPPER)
                for t in (0.05, 0.55, 0.98):
                    p = low.lerp(high, t)
                    self.iron.rail(p - UP * 0.975, p, 0.038, SLATE)
            self.box(self.iron, (sign * 8.53, 3.86, HEIGHT + 0.989), (1.54, 1.51, 0.16), CHARCOAL)
            self.box(self.stone, (sign * 8.53, 3.86, HEIGHT + 1.36), (1.42, 1.39, 0.62), STONE)
            self.box(self.strip, (sign * 8.53, 3.86, HEIGHT + 1.695), (1.44, 1.41, 0.071), (0.27, 0.17, 0.088))
            self.box(self.copper, (sign * 8.53, 3.86, HEIGHT + 1.769), (1.53, 1.5, 0.093), FRAME)

    def theatre(self):
        # Transparent entrance above the balcony with a sheltered colonnade.
        roof = []
        curtain = []
        foyer = []
        for i in range(153):
            u = i / 152
            a = FRONT + (u - 0.5) * 1.052
            y = 94.25 + 1.34 * cos(2 * tau * u)
            h = 14.18 + 1.38 * cos(2 * tau * u + 1.71) + 5.15 * sin(pi * u) ** 1.2
            e = 8.2 + 1.17 * cos(2 * tau * u - 0.38) + 1.05 * sin(4 * tau * u)
            roof.append(self._roof(a, y, h))
            curtain.append(self._balcony(a, y, e))
            foyer.append(self._foyer_section(i, a, y, h, e))
            self._structure(i, a, y, h, e)
        self._balcony_bays(curtain, roof, foyer)
        self._cornice(roof)
        self._fan_roof(curtain, roof)
        self._esplanade()
        for index in (0, -1):
            # Close the gable at the boundary of the two arcades.
            profile = roof[index][:-1]
            if index == -1:
                profile = profile[::-1]
            self.copper.faces.append(tuple(self.copper.point(polar(*p), FRAME) for p in profile))
        for i in (-1, 1):
            self.frame(FRONT + i * 0.52, 96)
            self.box(self.stone, (0, 2.6, 7.37), (2.12, 8.4, 12.19), STONE)
            self.box(self.iron, (0, -1.624, 7.43), (1.31, 0.23, 11.12), FRAME)
            for k in (-1, 0, 1):
                self.box(self.copper, (0.46 * k, -1.776, 7.6), (0.113, 0.239, 10.91), COPPER)
            self.panel(self.strip, (0, -1.9, 7.6), 0.098, 9.12, (0.75, 0.53, 0.34))
            self.box(self.iron, (0, 2.6, 13.51), (2.55, 8.62, 0.341), FRAME)
        self.frame(FRONT, 89.7)
        for i in range(6):
            self.box(
                self.stone,
                (0, i * 0.48, HEIGHT + 0.074 + i * 0.154),
                (21.12 - i * 0.34, 0.50, 0.157),
                (0.31, 0.29, 0.24),
            )
            for side in (-1, 1):
                self.panel(
                    self.strip,
                    (side * (9.79 - 0.17 * i), i * 0.48 - 0.26, HEIGHT + 0.104 + i * 0.154),
                    1.33,
                    0.057,
                    (0.42, 0.35, 0.15),
                )
        self.box(self.stone, (0, 4.81, HEIGHT + 0.425), (19.3, 4.43, 0.996), (0.29, 0.252, 0.226))
        for k in range(7):
            self.box(self.copper, ((k - 3) * 2.07, 5, 2.71), (0.28, 0.35, 0.74), FRAME)
            self.panel(self.lit, ((k - 3) * 2.07, 4.82, 2.91), 0.14, 0.18, WARM)

    def trees(self):
        from estuary import Geometry

        for i in range(21):
            theta = i * tau / 21 - 0.09
            self.frame(theta, 88.4 + self.rng.uniform(-1.33, 1.24))
            c = self.pos(0, 0, HEIGHT + 0.45)
            self.box(self.stone, (0, 0, HEIGHT + 0.21), (4.2, 2.81, 0.42), SLATE)
            # Soil beds are the authoring anchors for both tree levels. Their
            # bounds move with a revised promenade without a second layout file.
            for sign in (-1, 1):
                self.box(self.copper, (0, sign * 1.43, HEIGHT + 0.44), (4.38, 0.13, 0.09), FRAME)
                self.box(self.copper, (sign * 2.12, 0, HEIGHT + 0.44), (0.14, 2.76, 0.09), FRAME)
            self.panel(self.strip, (0, -1.41, 1.69), 3.67, 0.045, (0.21, 0.17, 0.13))
            soil = Geometry()
            self.box(soil, (0, 0, HEIGHT + 0.43), (4.1, 2.7, 0.04), (0.054, 0.038, 0.018))
            soil.output(f"Tree well {i:02d}", 0.96)
            for _ in range(7):
                a = self.rng.uniform(0.0, tau)
                q = c + polar(a, self.rng.uniform(0.47, 1.13), 0.04)
                self.stone.sweep(((q - UP * 0.04, 0.099), (q + UP * 0.055, 0.061)), SLATE, 6)
            self.frame(theta + 0.042, 85.9)
            base = self.pos(0, 0, HEIGHT)
            self.iron.sweep(
                ((base, 0.13), (base + UP * 0.42, 0.13), (base + UP * 0.58, 0.063), (base + UP * 3.86, 0.063)), FRAME, 7
            )
            self.letters.sweep(((base + UP * 3.85, 0.074), (base + UP * 4.18, 0.33)), (0.98, 0.89, 0.64), 8)
            self.iron.sweep(((base + UP * 4.17, 0.371), (base + UP * 4.29, 0.29)), FRAME, 8)

    def crown(self, p, r):
        from quay_grove import crown_shoots

        crown_shoots(self, p, r)
        r *= 0.80
        rng = self.rng
        color = _shade(CANOPY, rng.uniform(0.47, 1.66))
        rings = []
        for z, radius in ((-0.67, 0.46), (-0.16, 1), (0.54, 0.79)):
            row = []
            for j in range(7):
                offset = polar(
                    -j * tau / 7 + z * 0.2, r * radius * rng.uniform(0.86, 1.23), r * (z + rng.uniform(-0.13, 0.13))
                )
                row.append(self.leaves.point(p + offset, color, (0.62 + 0.34 * z) * rng.uniform(0.66, 1.27)))
            rings.append(row)
        for bottom, top in pairwise(rings):
            for i in range(7):
                self.leaves.faces.append((bottom[i - 1], bottom[i], top[i], top[i - 1]))
        self.leaves.faces.append(tuple(reversed(rings[0])))
        self.leaves.faces.append(tuple(rings[-1]))

    def output(self):
        from aether import _projection
        from surfaces import _nodes

        wall = self.sea.output("Basalt waterline")
        wall.data.materials[0] = bpy.data.materials["Mineral"]
        _projection(wall.data, 3.22)
        floor = self.deck.output("Wet flamed granite", 0.23, 0.0)
        _projection(floor.data, 5.1)
        mat = floor.data.materials[0]
        _nodes(mat, False)
        nodes = mat.node_tree.nodes
        shader = nodes.get("Principled BSDF")
        rough = shader.inputs["Roughness"]
        factor = nodes.new("ShaderNodeMath")
        factor.operation = "MULTIPLY"
        factor.inputs[1].default_value = 0.345
        mat.node_tree.links.new(rough.links[0].from_socket, factor.inputs[0])
        mat.node_tree.links.new(factor.outputs[0], rough)
        self.stone.output("Promenade limestone", 0.59)
        self.iron.output("Blackened mullions", 0.27, 0.68)
        self.copper.output("Bronze gallery", 0.285, 0.77)
        self.shell.output("Basalt ceramic", 0.49, 0.11)
        foliage = self.leaves.output("Terraces / wisteria and cypresses")
        # Each branch and leaf is a closed shell, including its underside.
        foliage.data.materials[0].use_backface_culling = True
        for face in foliage.data.polygons:
            face.use_smooth = True
        glass = self.glass.output("Solar glass", 0.126, 0.29)
        shader = glass.data.materials[0].node_tree.nodes.get("Principled BSDF")
        shader.inputs["Alpha"].default_value = 0.19
        for batch, name, emission, strength in (
            (self.lit, "Promenade lighting", (1, 0.687, 0.476), 0.86),
            (self.strip, "Causeway lanterns", (1, 0.63, 0.31), 1.17),
            (self.letters, "Solstice", (0.93, 0.94, 1), 1.16),
        ):
            obj = batch.output(name, 0.37)
            mat = obj.data.materials[0]
            shader = mat.node_tree.nodes.get("Principled BSDF")
            shader.inputs["Emission Color"].default_value = (*emission, 1)
            shader.inputs["Emission Strength"].default_value = strength


def _studio(target):
    scene = bpy.context.scene
    scene.name = "Quay"
    camera = bpy.data.objects.new("Promenade", bpy.data.cameras.new("Auditorium"))
    scene.collection.objects.link(camera)
    camera.location = polar(FRONT + pi, 55, 5.4)
    camera.rotation_euler = (polar(FRONT, 0, 4) - camera.location).to_track_quat("-Z", "Y").to_euler()
    camera.data.lens = 34
    camera.data.clip_end = 1200
    scene.camera = camera
    scene.world = bpy.data.worlds.new("Blue hour")
    scene.world.node_tree.nodes.get("Background").inputs["Color"].default_value = (0.007, 0.013, 0.035, 1)
    light = bpy.data.objects.new("Moon", bpy.data.lights.new("Moonlight", "SUN"))
    scene.collection.objects.link(light)
    light.data.energy = 0.31
    light.data.color = (0.47, 0.6, 1)
    light.rotation_euler = (0.55, 0.2, -0.41)
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 20
    scene.render.filepath = "//quay.png"
    bpy.context.preferences.filepaths.save_version = 0
    bpy.data.orphans_purge(do_recursive=True)
    if "FINISHED" not in bpy.ops.wm.save_as_mainfile(filepath=str(target), compress=True):
        raise RuntimeError("Cannot save Quay master")


def build(output):

    from build import LAYOUTS, export

    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(LAYOUTS / "tide.glb")):
        raise ValueError("Missing source basalt scan")

    for obj in list(bpy.context.scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    quay = Quay()
    quay.revetment()
    for i in range(18):
        quay.block(i)
    from quay_city import build_city

    build_city(quay)
    quay.theatre()
    quay.trees()
    quay.output()
    from sky_visibility import bake_sky

    bake_sky(
        bpy.context.scene.objects,
        {"Promenade limestone", "Blackened mullions", "Basalt ceramic", "Bronze gallery", "Harbour curtain walls"},
    )
    bpy.context.scene.name = "Quay"
    export(output / "quay.glb")
    _studio(output / "quay.blend")


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from build import LAYOUTS, publish

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--masters", type=Path)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    dest = args.out.resolve()
    if dest.is_relative_to(LAYOUTS.parent):
        parser.error("Use a separate build directory to protect runtime files")
    dest.mkdir(parents=True, exist_ok=True)
    if args.masters:
        publish(args.masters.resolve() / "quay.blend", dest / "quay.glb")
    else:
        build(dest)


if __name__ == "__main__":
    main()
