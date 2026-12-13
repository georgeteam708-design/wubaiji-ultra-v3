"""The tide crossing. All dimensions are in Blender metres, with Z up."""

from itertools import pairwise
from math import cos, pi, sin, tau

from estuary import COPPER, HONEY, IRON, UP, deck
from estuary import SPAN_SIDE as SIDE

ALONG = SIDE.cross(UP).freeze()
VERDIGRIS = (0.087, 0.29, 0.25)
BRASS = (0.78, 0.399, 0.11)
PIERS = ((0.155, 17.0), (0.77, 13.6))
ENDS = (0.018, 0.955)


def _loft(mesh, rows, color):
    """Connect closed, counterclockwise cross sections, including end caps."""
    rings = [[mesh.point(p, color) for p in row] for row in rows]
    # Tangent generation for the normal-mapped limestone expects triangles or quads.
    for ring in (rings[0][::-1], rings[-1]):
        mesh.faces.extend((ring[0], a, b) for a, b in pairwise(ring[1:]))
    for a, b in pairwise(rings):
        for j in range(len(a)):
            mesh.faces.append((a[j - 1], a[j], b[j], b[j - 1]))


def _masonry(mesh, center, profile, color=HONEY):
    cut = ((1, 0.72), (0.72, 1), (-0.72, 1), (-1, 0.72), (-1, -0.72), (-0.72, -1), (0.72, -1), (1, -0.72))
    _loft(mesh, [[center + UP * h + ALONG * x * a + SIDE * y * b for x, y in cut] for h, a, b in profile], color)


def _chord(mesh, path, radius, color, sides=6):
    """Continuous rails, without coincident caps or loose ends at every bay."""
    section = [radius * (SIDE * cos(i * tau / sides) + UP * sin(i * tau / sides)) for i in range(sides)]
    _loft(mesh, [[center + offset for offset in section] for center in path], color)


def _buttresses(stone, origin, low):
    # Dark wet plinth, salt line, projecting cutwaters and a blind arcade on each face.
    foot = origin + UP * low
    _masonry(stone, foot, [(-0.24, 3.82, 6.66), (2.66, 3.76, 6.58), (3.21, 3.44, 6.31)], (0.118, 0.108, 0.095))
    _masonry(stone, foot, [(3.13, 3.48, 6.33), (3.45, 3.52, 6.38), (3.78, 3.04, 5.98)], (0.68, 0.54, 0.398))
    shaft = -low - 6.82
    for sign in (-1, 1):
        face = SIDE * sign
        _masonry(
            stone,
            foot + face * 5.78,
            [(-0.17, 2.24, 2.42), (2.9, 2.16, 2.26), (3.5, 1.97, 2.17), (5.73, 0.84, 0.27)],
            (0.26, 0.219, 0.168),
        )

        def line(x, h, face=face):
            return foot + UP * (h + 3.52) + face * (5.74 - 0.74 * h / shaft) + ALONG * x

        for x in (-1.36, 1.36):
            rows = []
            for h, w, d in (
                (0, 0.43, 0.47),
                (0.71, 0.43, 0.44),
                (0.92, 0.31, 0.32),
                (shaft - 2.4, 0.26, 0.32),
                (shaft - 2.2, 0.36, 0.42),
                (shaft - 1.97, 0.36, 0.42),
            ):
                p = line(x, h)
                rows.append([p + ALONG * a + SIDE * b for a, b in ((-w, -d), (w, -d), (w, d), (-w, d))])
            _loft(stone, rows, (0.545, 0.426, 0.32))
        rows = []
        for j in range(21):
            theta = pi * j / 20
            rows.append(
                [
                    line(-cos(theta) * r, shaft - 2.05 + sin(theta) * r) + SIDE * y
                    for r, y in ((1.11, -0.32), (1.11, 0.32), (1.61, 0.32), (1.61, -0.32))
                ]
            )
        _loft(stone, rows, (0.626, 0.495, 0.366))


def _portal(stone, metal, glow, t, h):
    origin = deck(t)
    low = -origin.z - 2.0
    _buttresses(stone, origin, low)
    _masonry(
        stone,
        origin,
        [
            (low, 3.35, 6.18),
            (low + 3, 3.26, 6.06),
            (low + 3.52, 2.85, 5.74),
            (-3.3, 2.09, 5),
            (-2.7, 2.42, 5.54),
            (-2, 2.42, 5.54),
            (-1.85, 2, 5.1),
        ],
        (0.46, 0.335, 0.23),
    )
    _masonry(stone, origin, [(-1.88, 2, 5.11), (-0.56, 2, 5.11), (-0.35, 2.21, 5.32), (-0.16, 2.21, 5.32)])
    for sign in (-1, 1):
        p = origin + SIDE * sign * 3.56
        _masonry(
            stone,
            p,
            [
                (-0.21, 1.93, 1.63),
                (0.38, 1.93, 1.63),
                (0.69, 1.73, 1.43),
                (h - 2, 1.26, 1.1),
                (h - 1.63, 1.55, 1.34),
                (h - 0.5, 1.55, 1.34),
                (h - 0.24, 1.72, 1.46),
                (h, 1.72, 1.46),
            ],
        )
        _masonry(
            metal,
            p,
            [
                (h - 0.04, 1.8, 1.55),
                (h + 0.34, 1.8, 1.55),
                (h + 0.78, 1.11, 0.97),
                (h + 1.36, 0.74, 0.6),
                (h + 1.52, 0.74, 0.6),
                (h + 2.7, 0.11, 0.1),
            ],
            VERDIGRIS,
        )
        for x in (-0.66, 0.66):
            bottom = p + ALONG * x + SIDE * sign * 1.43 + UP * 0.65
            top = p + ALONG * x + SIDE * sign * 1.1 + UP * (h - 1.93)
            metal.rail(bottom, top, 0.136, BRASS)
            glow.rail(bottom + SIDE * sign * 0.121, top + SIDE * sign * 0.121, 0.059)
        for z in (h - 1.57, h - 0.52):
            _masonry(metal, p, [(z, 1.61, 1.4), (z + 0.14, 1.61, 1.4)], BRASS)

    # The soffit is a continuous elliptical arch between the two legs.
    def course(i):
        a = pi * i / 24
        return [
            origin + ALONG * x + SIDE * (2.9 * cos(a)) + UP * (h - 5.15 + z + 2.66 * sin(a))
            for x, z in ((-1, 0), (1, 0), (1, 0.87), (-1, 0.87))
        ]

    _loft(stone, [course(i) for i in range(25)], HONEY)
    _masonry(stone, origin, [(h - 1.7, 1.14, 3.57), (h - 0.46, 1.14, 3.57), (h - 0.19, 1.34, 3.58)])
    for face in (-1, 1):
        p = origin + ALONG * face * 1.16 + UP * (h - 1.1)
        metal.rail(p - SIDE * 2.46, p + SIDE * 2.46, 0.11, VERDIGRIS)
        metal.sweep(((p - ALONG * face * 0.14, 0.94), (p + ALONG * face * 0.11, 0.94)), BRASS, 24)
        glow.sweep(((p + ALONG * face * 0.1, 0.68), (p + ALONG * face * 0.14, 0.68)), HONEY, 24)


def _cables(metal, sign):
    (a, h), (b, k) = PIERS

    def saddle(t, z):
        return deck(t, sign * 3.56, z - 0.68)

    for t, z, end in ((a, h, ENDS[0]), (b, k, ENDS[1])):
        metal.rail(saddle(t, z), deck(end, sign * 2.64, -0.53), 0.23, IRON)
    cables = []
    for j in range(41):
        u = j / 40
        t = a + (b - a) * u
        q = saddle(t, h + (k - h) * u - 43 * u * (1 - u))
        cables.append(q)
        if j % 2 == 0 and 2 <= j <= 38:
            p = deck(t, sign * 2.54, -0.48)
            metal.rail(p, q, 0.074, IRON)
            metal.rail(q - UP * 0.21, q + UP * 0.23, 0.268, BRASS)
            metal.rail(p, p - SIDE * sign * 0.55, 0.16, VERDIGRIS)
    _chord(metal, cables, 0.233, IRON, 10)


def _girders(metal, glow, steps, sign):
    for z, r, color in (
        (-0.36, 0.24, VERDIGRIS),
        (-1.94, 0.17, IRON),
        (0.62, 0.048, COPPER),
        (1.17, 0.089, BRASS),
    ):
        y = sign * (2.26 if z < 0 else 2.1)
        _chord(metal, (deck(t, y, z) for t in steps), r, color)
    _chord(glow, (deck(t, sign * 2.34, -0.088) for t in steps), 0.078, COPPER, 4)
    for t in steps:
        post = deck(t, sign * 2.1)
        metal.rail(post - UP * 0.12, post + UP * 1.21, 0.081, IRON)
    for i, (prev, t) in enumerate(pairwise(steps)):
        u, v = (-1.94, -0.4) if i % 2 else (-0.4, -1.94)
        metal.rail(deck(prev, sign * 2.26, u), deck(t, sign * 2.26, v), 0.118, VERDIGRIS)
    for t in steps[::2]:
        metal.rail(deck(t, sign * 2.26, -1.93), deck(t, 0, -0.54), 0.111, IRON)


def crossing(stone, metal, glow):
    for t, h in PIERS:
        _portal(stone, metal, glow, t, h)
    for t in ENDS:
        _masonry(stone, deck(t), [(-14, 2, 4.65), (-2, 1.7, 4.12), (-1.56, 1.98, 4.34), (-0.19, 1.98, 4.34)])
    a, b = ENDS
    steps = [a + (b - a) * i / 44 for i in range(45)]
    _loft(
        stone,
        [[deck(t, y, z) for y, z in ((-2.31, -0.61), (2.31, -0.61), (2.31, 0), (-2.31, 0))] for t in steps],
        (0.58, 0.405, 0.263),
    )
    for sign in (-1, 1):
        _cables(metal, sign)
        _girders(metal, glow, steps, sign)
