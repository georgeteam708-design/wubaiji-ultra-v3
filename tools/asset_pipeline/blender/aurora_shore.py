"""Fit fractured bedrock to the two polar stations and continue it into the surf."""

from __future__ import annotations

from itertools import pairwise
from math import copysign, cos, exp, hypot, radians, sin, tau
from random import Random

import bmesh
import bpy
from aether import _projection
from estuary import UP, Geometry, radial
from mathutils.bvhtree import BVHTree

# Profiles run from a buried heel to a broken cap. Two recessed courses mark weaker beds.
_BEDS = (
    (-0.88, 0.78, 0.47),
    (0.08, 1, 0.76),
    (0.4, 0.84, 0.68),
    (0.51, 0.89, 0.88),
    (0.77, 0.69, 0.98),
    (0.94, 0.39, 1.12),
)
_SCREE = ((-0.73, 0.83, 0.54), (0.4, 1, 0.82), (0.92, 0.69, 1.04))
_SLATE = ((0.24, 0.307, 0.385), (0.33, 0.36, 0.394), (0.26, 0.259, 0.255), (0.385, 0.428, 0.47))


def _corner(x):
    return copysign(abs(x) ** 0.84, x)


def _shade(p, wall, value):
    """Bake a short contact falloff and irregular tide mark into the existing colour channel."""
    spray = p.z + 0.15 * sin(p.x * 2.8 - p.y * 0.84)
    gain = value * (0.51 + 0.49 * min(1.0, max(0, spray + 0.06)))
    if wall:
        site, radius = wall
        clearance = max(0, hypot(p.x - site.x, p.y - site.y) - radius + 0.26)
        gain *= 1 - 0.57 * exp(-clearance * 1.9)
    return gain


def _slab(batch, rng, root, along, length, width, height, wall=None, bed=False, snow=False):
    across = UP.cross(along)
    count = 9 if bed else 6
    if wall and not snow:
        # Retain the surveyed fits along the low station's stair flight.
        count = 11 if bed else 7
    paint = rng.choice(_SLATE)
    if snow:
        shade = 0.79 + paint[1] * 0.52
        paint = tuple(shade * c for c in (0.214, 0.277, 0.325))
    contour = []
    for i in range(count):
        a = tau * (i + rng.uniform(-0.2, 0.2)) / count
        d = along * (_corner(cos(a)) * length) + across * (_corner(sin(a)) * width)
        contour.append(d * rng.uniform(0.81, 1.07))
    # The same planes dip across neighbouring fragments. Keep the centre line under the cap.
    rake = along * (length * rng.uniform(-0.19, 0.13)) + across * (width * 0.17)
    if wall and bed:
        rake += across * (width * 0.39)
    strike = root.x * 2.71 + root.y * 1.19
    rings = []
    for level, taper, shade in _BEDS if bed else _SCREE:
        ring = []
        layer = paint
        if snow:
            frost = max(0, level - 0.45) * (0.65 + 0.23 * cos(strike))
            layer = tuple(a + (b - a) * frost for a, b in zip(paint, (0.68, 0.82, 0.91), strict=True))
        for i, d in enumerate(contour):
            bedding = (d.x * 0.145 - d.y * 0.1) / height
            width_noise = 1.0
            if wall and bed:
                bedding = d.dot(across) * 0.25 / width + d.dot(along) * sin(strike) * 0.23 / length
                bedding += 0.084 * sin(strike + 2.6 * i)
                width_noise += 0.13 * sin(strike + 2.1 * i + 4.1 * level)
            dip = min(0.26, max(-0.26, bedding))
            lift = height * (level + dip + rng.uniform(-0.024, 0.024))
            p = root + d * (taper * width_noise) + rake * level + UP * lift
            ring.append(batch.point(p, layer, _shade(p, wall, shade * rng.uniform(0.92, 1.08))))
        rings.append(ring)
    for a, b in pairwise(rings):
        for k in range(count):
            batch.faces.append((a[k - 1], a[k], b[k], b[k - 1]))
    for ring, level, gain in ((rings[0][::-1], -0.78, 0.46), (rings[-1], 1, 1.16)):
        p = root + (UP * height + rake) * level
        hub = batch.point(p, layer if level > 0 else paint, _shade(p, wall, gain))
        for k in range(count):
            batch.faces.append((ring[k - 1], ring[k], hub))


def _station(batch, rng, terrain, site, radius, faults, snow=False):
    wall = (site, radius)
    for angle, extent, rise in faults:
        d = radial(radians(angle))
        axis = radial(radians(angle + rng.uniform(56, 90)))
        for i in range(5):
            # Fracture fans become finer away from the contact. Leave the gallery floor clean.
            order = 1 if not i else rng.uniform(0.13, 0.49)
            delta = 0.35 if not i else extent * rng.uniform(0.76, 2.16)
            start = site + d * (radius + delta)
            if i:
                start += axis * (extent * rng.uniform(-1.6, 1.6))
            hits = [tree.ray_cast(start + UP * 40, -UP, 75) for tree in terrain]
            floor, normal = max(
                ((p, n) for p, n, _, _ in hits if p is not None), key=lambda item: item[0].z, default=(None, None)
            )
            if floor is None or floor.z < -0.1:
                continue
            h = min(rise * order, (site.z - 1.53 - floor.z) * 0.78)
            if h < 0.14:
                continue
            length = extent * order
            width = length * rng.uniform(0.48, 0.84)
            tangent = axis
            if snow:
                # Align with the contour line on the steep clock headland. Shorter facets
                # follow the exposed bed rather than standing proud of the cliff.
                if normal.z < 0.91:
                    tangent = UP.cross(normal).normalized()
                    if tangent.dot(axis) < 0:
                        tangent = -tangent
                length *= 0.69 + 0.13 * cos(angle)
                width *= 0.4 + 0.21 * normal.z
                h *= 0.46 + 0.16 * sin(angle)
            _slab(batch, rng, floor, tangent, length, width, h, wall, not i, snow)


def _skerries(batch, rng, terrain):
    # Keep channels between the low skerries open. Search the real shoreline from the lagoon.
    for bearing, scale in (
        (-62, 1.72),
        (-45, 1.08),
        (-31, 2.7),
        (-26, 1.46),
        (-16, 2.12),
        (-12, 3.13),
        (-7, 1.96),
        (-2, 1.18),
        (6, 1.71),
        (23, 1.28),
        (34, 2.65),
        (41, 2.12),
        (47, 1.13),
        (55, 2.93),
        (63, 2.39),
    ):
        d = radial(radians(90 - bearing))
        hits = [tree.ray_cast(UP * 0.21, d, 126)[0] for tree in terrain]
        shore = min((hit.length for hit in hits if hit is not None), default=None)
        if shore is None:
            continue
        along = radial(radians(rng.uniform(-42, -16)))
        for j in range(6):
            size = scale * (1 if not j else rng.uniform(0.13, 0.58))
            offset = scale * (0.34 if not j else rng.uniform(0.36, 2.6))
            root = d * (shore - offset) + UP.cross(d) * (scale * rng.uniform(-1.94, 1.94))
            if root.dot(d) < 78 + 1.8 * size:
                continue
            _slab(
                batch, rng, root, along, size, size * rng.uniform(0.35, 0.83), size * rng.uniform(0.24, 0.74), bed=not j
            )


def add_foreshore(low, high):
    """Append one coloured rock mesh after the stations and coastline have been sculpted."""
    deps = bpy.context.evaluated_depsgraph_get()
    terrain = [
        BVHTree.FromObject(bpy.data.objects["Boreal / " + key], deps)
        for key in ("sea cliffs", "moraine", "tidewater glacier")
    ]
    batch = Geometry()
    rng = Random(772)
    _station(
        batch,
        rng,
        terrain,
        low,
        7.3,
        (
            (154, 1.74, 3.42),
            (177, 2.8, 6.62),
            (-165, 2.42, 7.22),
            (-147, 2.8, 5.85),
            (-138, 1.86, 1.47),
            (-121, 2.18, 1.69),
            (-100, 1.68, 1.1),
            (-68, 2.58, 2.76),
            (-48, 2.01, 4.12),
            (-38, 2.4, 3.7),
            (-24, 1.8, 2.52),
        ),
    )
    _station(
        batch,
        rng,
        terrain,
        high,
        5.7,
        (
            (155, 1.6, 1.8),
            (-166, 2.06, 1.26),
            (-148, 1.34, 1.08),
            (-124, 1.4, 2.9),
            (-116, 1.61, 2.51),
            (-94, 1.62, 1.2),
            (-72, 1.96, 1.47),
            (-42, 2.1, 4.44),
            (-27, 1.91, 4.81),
            (24, 1.42, 1.7),
        ),
        snow=True,
    )
    _skerries(batch, rng, terrain)
    mesh = batch.output("Boreal / storm deposits").data
    mesh.materials[0] = bpy.data.materials["Mineral"]
    # Split twisted ledges before choosing a projection axis. A single UV plane for
    # a warped quad can invert the tangent frame on one side of its diagonal.
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) == 4], quad_method="BEAUTY")
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    mesh.shade_smooth()
    mesh.set_sharp_from_angle(angle=radians(54))
    _projection(mesh, 3.64)
