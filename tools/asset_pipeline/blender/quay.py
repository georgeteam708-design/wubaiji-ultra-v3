"""Build a contemporary performance basin and a bronze-screened civic theatre.

From the repository, in an external Blender 5.3 process:
blender --background --factory-startup --python tools/asset_pipeline/blender/quay.py -- --out reports/quay
Pass --masters reports/quay to republish the edited master into another folder.
The light levels are for the game's night exposure, with the water rendered separately.

Architectural references: https://heatherwick.com/project/bund-finance-centre/
and https://www.kingscrossstation.co.uk/things-to-do/granary-square-fountains/
The buildings, signs and geometry are original. The basalt uses the project's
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
import numpy as np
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
        self.sprays = Geometry()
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
            self.sign(i, top + 0.56)
            self.box(self.shell, (2, 9, top + 1.76), (10.21, 5.1, 1.19), SLATE)
            for j in range(4):
                self.box(self.iron, (-8.7 + 3.6 * j, 3.31, top + 1.72), (2.46, 3.39, 0.97), STONE)
                self.box(self.shell, (-8.7 + 3.6 * j, 3.31, top + 2.17), (2.25, 3.12, 0.19), SLATE)

    def sign(self, index, z):
        # Hand-drawn monoline venue signs. Each stroke is a narrow, real
        # emissive strip set slightly proud of the dark parapet.
        letters = {
            "A": "072 35",
            "C": "8763012",
            "E": "8763012 35",
            "F": "87630 35",
            "G": "876301254",
            "I": "17",
            "L": "60 02",
            "M": "06482",
            "N": "0628",
            "O": "012587630",
            "P": "0678543",
            "R": "0678543 42",
            "S": "876345210",
            "T": "678 71",
            "U": "6301258",
            "V": "618",
        }
        words = {
            2: "MUSE",
            3: "PIER",
            5: "CAFE",
            7: "PORT",
            10: "RIVE",
            12: "ORION",
            14: "LUMEN",
            16: "ATELIER",
            17: "PIER",
        }
        if index not in words:
            return
        word = words[index]
        color = (0.264, 0.545, 1) if index in (2, 12) else (0.77, 0.73, 0.61)
        for j, character in enumerate(word):
            x = (j - (len(word) - 1) * 0.5) * 1.21
            for stroke in letters[character].split():
                path = [self.pos(x + ((int(c) % 3) - 1) * 0.38, -1.973, z + (int(c) // 3 - 1) * 0.442) for c in stroke]
                for a, b in pairwise(path):
                    offset = (b - a).cross(self.n).normalized() * 0.041
                    self.letters.faces.append(
                        tuple(self.letters.point(v, color) for v in (a - offset, b - offset, b + offset, a + offset))
                    )

    def theatre(self):
        # A folded cornice and an independently hung screen of bronze blades.
        # Do not put a tower behind the tallest jet in the programme.
        edge = []
        curtain = []
        for i in range(153):
            u = i / 152
            a = FRONT + (u - 0.5) * 1.052
            y = 94.25 + 1.34 * cos(2 * tau * u)
            h = 14.18 + 1.38 * cos(2 * tau * u + 1.71) + 5.15 * sin(pi * u) ** 1.2
            e = 8.2 + 1.17 * cos(2 * tau * u - 0.38) + 1.05 * sin(4 * tau * u)
            self.frame(a, y)
            curtain.append(
                [
                    (a, y - 0.18, h - 0.33),
                    (a, y - 0.22, e + 1.21),
                    (a, y - 0.39, e + 1.01),
                    (a, y - 0.39, e + 0.89),
                    (a, y - 0.147, e + 0.83),
                    (a, y - 0.18, e + 0.12),
                    (a, y - 0.096, e),
                    (a, y + 0.71, e),
                ]
            )
            if i % 7 == 0:
                self.box(self.copper, (0, 0, (h + e) * 0.5), (0.131, 0.79, h - e), FRAME)
            if i in (12, 13, 43, 89, 133, 134):
                self.panel(self.lit, (0, -0.416, e + 0.67), 0.092, 1.15, (0.16, 0.084, 0.027))
            if i % 8 == 0:
                self.box(self.shell, (0, 1.87, (h + HEIGHT) / 2), (0.38, 0.62, h - HEIGHT), SLATE)
                self.box(self.copper, (0, 2.32, h - 0.66), (0.42, 5.11, 0.42), FRAME)
            edge.append(
                [
                    (a, y - 0.42, h + 0.18),
                    (a, y - 0.42, h - 0.15),
                    (a, y + 6, h - 1.6),
                    (a, 111.5, 14),
                    (a, 111.5, 13.21),
                    (a, y + 6, h - 1.96),
                    (a, y - 0.58, h - 0.47),
                ]
            )
        for i, (first, second) in enumerate(pairwise(curtain)):
            for j in range(7):
                mesh = self.copper if j in (1, 2, 3, 5) else self.shell
                c = FRAME if not j else _shade(COPPER, 0.45 + 0.22 * sin(i * 0.21))
                if j == 2 and (i in range(6, 24) or i in range(39, 56) or i in range(125, 149)):
                    mesh = self.strip
                    c = (0.177, 0.093, 0.047)
                points = [first[j + 1], second[j + 1], second[j], first[j]]
                mesh.faces.append(tuple(mesh.point(polar(*p), c) for p in points))
        for first, second in pairwise(edge):
            for j in range(6):
                mesh = self.strip if not j else self.copper if j in (1, 5) else self.shell
                c = (0.158, 0.102, 0.067) if not j else COPPER if j in (1, 5) else SLATE
                points = [first[j], first[j + 1], second[j + 1], second[j]]
                mesh.faces.append(tuple(mesh.point(polar(*p), c) for p in points))
        for i in (-1, 1):
            self.frame(FRONT + i * 0.52, 96)
            self.box(self.stone, (0, 2.6, 7.37), (2.12, 8.4, 12.19), STONE)
            self.panel(self.strip, (0, -1.62, 7.6), 0.098, 9.12, (0.75, 0.53, 0.34))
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

        for i in range(21):
            theta = i * tau / 21 - 0.09
            self.frame(theta, 88.4 + self.rng.uniform(-1.33, 1.24))
            c = self.pos(0, 0, HEIGHT + 0.45)
            self.box(self.stone, (0, 0, HEIGHT + 0.21), (4.2, 2.81, 0.42), SLATE)
            self.box(self.copper, (0, 0, HEIGHT + 0.44), (4.38, 2.99, 0.089), FRAME)
            self.panel(self.strip, (0, -1.41, 1.69), 3.67, 0.045, (0.21, 0.17, 0.13))
            stem = c + UP * self.rng.uniform(1.88, 2.83)
            self.shell.sweep(((c, 0.16), (stem, 0.108)), FRAME, 7)
            for k in range(7):
                d = polar(k * tau / 7 + self.rng.random(), self.rng.uniform(1.16, 2.164), self.rng.uniform(1.21, 2.44))
                self.shell.rail(stem - UP * 0.4, stem + d, 0.065, FRAME)
                for j in range(3):
                    crown = stem + d + polar(j * tau / 3, 0.56, 0.53 if j > 0 else -0.17)
                    self.crown(crown, self.rng.uniform(0.74, 1.14))
            self.frame(theta + 0.042, 85.9)
            base = self.pos(0, 0, HEIGHT)
            self.iron.sweep(
                ((base, 0.13), (base + UP * 0.42, 0.13), (base + UP * 0.58, 0.063), (base + UP * 3.86, 0.063)), FRAME, 7
            )
            self.letters.sweep(((base + UP * 3.85, 0.074), (base + UP * 4.18, 0.33)), (0.98, 0.89, 0.64), 8)
            self.iron.sweep(((base + UP * 4.17, 0.371), (base + UP * 4.29, 0.29)), FRAME, 8)

    def crown(self, p, r):
        from aether_groves import _spray

        _spray(self.sprays, self.spray_rng, p, (r * 1.29, r * 1.17), _shade(CANOPY, 1.87), 4)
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

        sprig = self.sprays.output("Platanus sprays", 0.76)
        sprig.data.materials[0] = bpy.data.materials["Maple foliage"]
        uv = np.array(((0, 0), (1, 0), (1, 1), (0, 1)), np.float32)
        sprig.data.uv_layers.new().data.foreach_set("uv", np.tile(uv, (len(self.sprays.faces), 1)).ravel())
        sprig.data.update()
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
    from aether_groves import _leaf_material
    from build import LAYOUTS, export

    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(LAYOUTS / "tide.glb")):
        raise ValueError("Missing source basalt scan")
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(LAYOUTS / "brush/tree.glb")):
        raise ValueError("Missing tree material")
    _leaf_material()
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
