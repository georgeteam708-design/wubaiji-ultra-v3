"""Blender modelling pass for the three repeatedly placed harbour components."""

from __future__ import annotations

import itertools
from math import cos, sin, tau
from random import Random

import bmesh
import bpy
from estuary import EAST, IRON, UP, Geometry, radial
from mathutils import Matrix, Vector


def _clinker(batch, rng, center, tangent, face, length, width, height):
    """Uneven, dipping rock slabs: wet footing, outward nose, bevel and lichen cap."""
    tint = rng.choice(((0.28, 0.231, 0.18), (0.18, 0.179, 0.154), (0.245, 0.25, 0.191), (0.27, 0.23, 0.165)))
    tilt = rng.uniform(-0.36, 0.36)
    rings = []
    sides = 6
    for z, radius, gain in ((-1, 0.64, 0.16), (0.04, 1, 0.69), (0.75, 0.82, 0.84), (1, 0.48, 1.1)):
        ring = []
        for j in range(sides):
            angle = tau * (j + 0.08 * z) / sides
            extent = rng.uniform(0.74, 1.19) * radius
            p = center + extent * (length * cos(angle) * tangent - width * sin(angle) * face)
            p += UP * (z + tilt * cos(angle) + rng.uniform(-0.16, 0.16)) * height
            ring.append(batch.point(p, tint, gain * rng.uniform(2.45, 3.52)))
        rings.append(ring)
    for i in range(1, sides - 1):
        batch.faces.append((rings[0][0], rings[0][i + 1], rings[0][i]))
        batch.faces.append((rings[-1][0], rings[-1][i], rings[-1][i + 1]))
    for lower, upper in itertools.pairwise(rings):
        for j in range(sides):
            batch.faces.append((lower[j - 1], lower[j], upper[j], upper[j - 1]))


def _sedge(batch, rng, foot, scale, lean, *, bank_tint=True):
    for j in range(8):
        direction = radial(j * tau / 8)
        side = direction.cross(UP)
        drift = lean + direction * rng.uniform(0.26, 0.83)
        height = scale * rng.uniform(0.43, 1.14)
        base = foot + direction * 0.17 * scale
        tip = base + (UP + drift) * height
        width = 0.058 * scale * side
        color = rng.choice(((0.125, 0.139, 0.029), (0.263, 0.204, 0.06), (0.14, 0.22, 0.06)))
        if bank_tint:
            color = tuple(min(0.92, channel * 3.8) for channel in color)
        a = batch.point(base - width, color, 0.45)
        b = batch.point(base + width, color, 0.45)
        c = batch.point(base.lerp(tip, 0.5) - 0.17 * height * drift, color, 0.91)
        d = batch.point(tip, color, 1.22)
        batch.faces.extend(((a, b, c), (a, c, d), (b, d, c)))


def bank():
    """Keep the level hexagonal turf and butt joints; dress only the exposed apron below them."""
    rng = Random(667)
    batch = Geometry()
    for j in range(6):
        end = radial((j + 1) * tau / 6)
        start = radial(j * tau / 6)
        tangent = end - start
        normal = tangent.cross(UP)
        for k in range(6):
            p = start.lerp(end, (k + rng.uniform(0.18, 0.82)) / 6)
            size = rng.uniform(0.097, 0.189)
            _clinker(batch, rng, p + 0.056 * UP, tangent, normal, size, size * 0.84, size * 0.88)
            if k % 2:
                _clinker(batch, rng, p + 0.105 * normal, tangent, normal, 0.08, 0.074, 0.069)
            _sedge(batch, rng, p + 0.116 * UP + normal * 0.047, 0.132, normal * 0.42)
        for k in range(3):
            base = start.lerp(end, (k + 0.6) / 3)
            _sedge(batch, rng, base * 0.974 + 0.431 * UP, 0.076, normal * 1.63 - 1.36 * UP)
    apron = batch.output("Littoral / rubble and reeds", 0.89).data
    apron.materials[0] = bpy.data.materials["Mineral"]
    apron.shade_smooth()
    uv = apron.uv_layers.new()
    for face in apron.polygons:
        drop = max(range(3), key=lambda i: abs(face.normal[i]))
        for index in face.loop_indices:
            p = apron.vertices[apron.loops[index].vertex_index].co
            u, v = (p[(drop + 1) % 3], p[(drop + 2) % 3])
            uv.data[index].uv = (u * 0.92, v * 0.92)


def maple():
    """Fill gaps between the original maple sprays, sharing their alpha-cutout material."""
    mesh = bpy.data.objects["Maple / sprays"].data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        extra = bmesh.ops.duplicate(bm, geom=[*bm.verts, *bm.edges, *bm.faces])
        leaves = [v for v in extra["geom"] if isinstance(v, bmesh.types.BMVert)]
        turn = Matrix.Rotation(0.47, 3, "Z")
        for v in leaves:
            point = turn @ v.co
            point.xy *= 0.91
            point.z = 0.87 * point.z + 0.245
            v.co = point
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def _box(batch, center, size, color):
    p = Vector(center)
    a, b, c = size
    rings = []
    for side in (-1, 1):
        rings.append(
            [
                batch.point(p + Vector((x * a, y * b, side * c)) * 0.5, color, 0.86 + side * 0.14)
                for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))
            ]
        )
    bottom, top = rings
    batch.faces.extend((tuple(reversed(bottom)), tuple(top)))
    for k in range(4):
        batch.faces.append((bottom[k - 1], bottom[k], top[k], top[k - 1]))


def cottage():
    rng = Random(78)
    batch = Geometry()
    clay = (0.281, 0.085, 0.038)
    # Caps bridge the stepped tiles at the ridge. Rod radii are in metres.
    for k in range(16):
        a = Vector((-0.32, -1.738 + 0.215 * k, 3.875))
        batch.sweep(((a, 0.093), (a + Vector((0, 0.221, 0)), 0.106)), clay, 9)
    # Angled timber braces and awning over the actual opening.
    for x in (-0.835, 0.195):
        a = Vector((x, -1.408, 1.985))
        batch.rail(a, a + Vector((0, -0.42, 0.246)), 0.046, IRON)
    for k in range(3):
        _box(batch, (-0.32, -1.479 - 0.15 * k, 2.393 - 0.059 * k), (1.317, 0.20, 0.074), clay)
    for x, y, width in ((0.965, -1.535, 0.907), (-1.201, -1.535, 0.626), (0.886, 1.535, 0.87), (-0.859, 1.535, 0.86)):
        _box(batch, (x, y, 0.844), (width, 0.31, 0.174), IRON)
        _box(batch, (x, y, 0.90), (width + 0.046, 0.338, 0.048), (0.245, 0.137, 0.075))
        for j in range(6):
            foot = Vector((x + width * (j / 6 - 0.416), y, 0.918))
            _sedge(batch, rng, foot, 0.114, 0.23 * EAST, bank_tint=False)
    # Ceramic chimney pots with a recessed, dark flue.
    for side in (-1, 1):
        vent = Vector((1.09, 0.79 + side * 0.093, 3.914))
        batch.sweep(
            ((vent, 0.083), (vent + 0.233 * UP, 0.07), (vent + 0.255 * UP, 0.092), (vent + 0.296 * UP, 0.092)), clay, 10
        )
        batch.sweep(((vent + 0.294 * UP, 0.055), (vent + 0.297 * UP, 0.064)), (0.018, 0.011, 0.009), 10)
    batch.output("Pavilion / clay and window gardens", 0.74)


def build_brush(key):
    {"land": bank, "tree": maple, "house": cottage}[key]()
