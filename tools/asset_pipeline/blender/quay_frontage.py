"""Setback loggias, occupied roof levels and louvred service cores for Quay.

Joost van Dongen's interior mapping paper motivates the division of labour:
keep repeated rooms in the existing UV shader, give the important silhouettes,
glazing recesses and parapets real depth. No scene lights or glass overdraw.
https://www.proun-game.com/Oogst3D/CODING/InteriorMapping/InteriorMapping.pdf
"""

from __future__ import annotations

from dataclasses import dataclass

STOREY = 3.57
ZINC = (0.067, 0.091, 0.114)
BRASS = (0.342, 0.177, 0.078)
PALE = (0.315, 0.274, 0.225)
CERAMIC = (0.119, 0.084, 0.064)
REEDS = (0.063, 0.097, 0.041)
# Linear pigments on the existing Solstice material. Its radiance follows dusk.
TENANTS = ((0.198, 0.122, 0.061), (0.124, 0.161, 0.21), (0.152, 0.099, 0.072), (0.126, 0.128, 0.15))


def toned(rgb, level):
    return tuple(value * level for value in rgb)


def wash(q, x, y, z, width, height, tint):
    """Indirect light below a lintel. Vertex falloff avoids an extra texture."""
    g = q.letters
    ids = []
    for side, dz, value in ((-1, 0, 0.044), (1, 0, 0.058), (1, height, 0.82), (-1, height, 1.0)):
        ids.append(g.point(q.pos(x + side * width * 0.5, y, z + dz), tint, value))
    g.faces.append(tuple(ids))


@dataclass(frozen=True)
class Recess:
    x: float
    width: float
    depth: float

    def outline(self, y):
        left = self.x - self.width * 0.5
        right = self.x + self.width * 0.5
        return [(left, y), (left, y + self.depth), (right, y + self.depth), (right, y)]


def recess(rng, width, chamfer, near, style):
    # Offset a bay towards the end of one wing. Keep it inside the chamfers.
    span = width - 2 * chamfer
    fraction = (0.36, 0.29, 0.48, 0.38)[style]
    offset = rng.choice((-1, 1)) * rng.uniform(0.06, 0.17) if style != 3 else 0
    return Recess(offset * span, fraction * span, rng.uniform(1.38, 2.26) if near else 1.07)


def _balcony(q, bay, y, z, paint, near, rng):
    """A slab and a narrow metal parapet leave the upper bay open."""
    x = bay.x
    width = bay.width + 0.32
    projection = 0.64 if near else 0.35
    reach = projection + bay.depth
    lip = y - projection
    q.box(q.shell, (x, lip + reach * 0.5, z), (width, reach + 0.04, 0.24), paint)
    q.panel(q.iron, (x, lip - 0.036, z + 0.53), width - 0.05, 0.74, ZINC)
    q.panel(q.copper, (x, lip - 0.064, z + 0.94), width, 0.112, BRASS)
    if not near:
        return
    for side in (-1, 1):
        q.box(q.iron, (x + side * (width * 0.5 - 0.13), y - 0.21, z + 0.54), (0.113, 0.87, 0.91), ZINC)
    if rng.random() < 0.54:
        side = rng.choice((-1, 1))
        q.box(q.shell, (x + side * width * 0.23, y - 0.23, z + 0.9), (width * 0.39, 0.62, 0.35), CERAMIC)
        q.box(q.shell, (x + side * width * 0.23, y - 0.23, z + 1.18), (width * 0.37, 0.58, 0.29), REEDS)


def loggia(q, rng, bay, base, floors, d, style, near):
    """Build only the occupied side of the block. The back wall is the actual facade."""
    y = -d * 0.5
    rear = y + bay.depth
    paint = (PALE, ZINC, CERAMIC, BRASS)[style]
    warm = rng.choice(TENANTS)
    first = rng.choice((1, 2))
    step = (1, 2, 1, 2)[style] if near else rng.choice((3, 4))
    # Vertical blades extend past the parapet and shade real, inset offices.
    for sign in (-1, 1):
        x = bay.x + sign * (bay.width * 0.5 + 0.108)
        h = floors * STOREY + (0.56 if sign == 1 else 0.19)
        q.box(q.iron, (x, y + 0.01, base + h * 0.5), (0.31, 0.65, h), paint)
    for k in range(first, floors, step):
        z = base + STOREY * k
        if style != 1 and (near or k > 2):
            _balcony(q, bay, y, z, paint, near, rng)
        if rng.random() < 0.56 or k + step >= floors:
            # One occupied room behind the outer parapet, with a sliver of
            # ceiling light. The rest keep their procedural glazing in full.
            side = rng.choice((-1, 1))
            x = bay.x + side * bay.width * 0.227
            w = bay.width * rng.uniform(0.29, 0.44)
            wash(q, x, rear - 0.08, z + 0.86, w, 2.01, toned(warm, rng.uniform(0.6, 1.43)))
            q.panel(q.letters, (x, rear - 0.105, z + 2.92), w, 0.142, toned(warm, 1.45))
            if near:
                q.panel(q.iron, (x + w * 0.17, rear - 0.135, z + 1.96), 0.104, 2.2, ZINC)
    if near:
        # Project only the top shading blade over the pool-facing face.
        top = base + floors * STOREY
        q.box(q.copper, (bay.x, y + 0.44, top), (bay.width + 1.06, 3.31, 0.28), paint)
        q.panel(q.letters, (bay.x, y - 1.23, top - 0.088), bay.width, 0.098, warm)


def penthouse(q, rng, x, front, bottom, width, height, near):
    """Give the rooftop core alternating screened vents or a warm roof lounge."""
    paint = rng.choice((ZINC, BRASS, CERAMIC, PALE))
    tint = rng.choice(TENANTS)
    level = bottom + height * 0.51
    span = width * rng.uniform(0.58, 0.87)
    center = x + (width - span) * rng.uniform(-0.4, 0.4)
    if rng.random() < 0.47:
        wash(q, center, front - 0.055, bottom + height * 0.14, span, height * 0.69, tint)
        for k in range(1, 4 if near else 2):
            u = k / (4 if near else 2) - 0.5
            q.panel(q.iron, (center + span * u, front - 0.09, level), 0.175, height * 0.86, ZINC)
    else:
        q.panel(q.iron, (center, front - 0.05, level), span, height * 0.77, ZINC)
        for v in (0.35, 0.55, 0.75):
            q.panel(q.copper, (center, front - 0.086, bottom + height * v), span, height * 0.084, paint)
        if near:
            wash(q, center, front - 0.11, bottom + height * 0.59, span, height * 0.26, toned(tint, 0.44))
    if near:
        q.box(q.iron, (x, front, bottom + height), (width + 0.43, 1.28, 0.19), paint)
        q.panel(q.letters, (x, front - 0.652, bottom + height - 0.051), width * 0.78, 0.092, tint)
        # A stepped intake and an exhaust flue break up the skyline.
        side = rng.choice((-1, 1))
        stack = rng.uniform(0.84, 1.94)
        q.box(
            q.iron, (x + width * 0.32 * side, front + 1.34, bottom + height + stack * 0.45), (0.89, 0.83, stack), ZINC
        )
