"""Build the floating observatory from its river lips out. All coordinates here use Blender Z up."""

from __future__ import annotations

from itertools import pairwise
from math import sin, tau
from random import Random

import bpy
import numpy as np
from aether_fabric import Architecture
from estuary import UP, Geometry, radial
from mathutils import Vector
from surfaces import _nodes

# x, depth, height, stone radius. The first four downstream edges meet the Godot cascades.
ISLANDS = (
    (-52, 90.25, 22, 17),
    (-22, 129, 15, 12),
    (54, 91.75, 23, 19),
    (70, 98.85, 24, 12),
    (-16, 215, 30, 10),
    (47, 211, 26, 13),
    (-86, 83, 22, 14),
    (91, 117, 25, 14),
    (123, 2, 21, 17),
    (-119, -17, 28, 19),
    (53, -145, 21, 17),
    (-38, -189, 33, 14),
    (-147, 162, 16, 12),
    (147, -111, 23, 9),
)


def _projection(mesh, unit):
    # Local dominant-axis projection avoids stretching on the undersides of the floating islands.
    xyz = np.empty((len(mesh.vertices), 3), np.float32)
    mesh.vertices.foreach_get("co", xyz.ravel())
    corners = np.empty(len(mesh.loops), np.int32)
    mesh.loops.foreach_get("vertex_index", corners)
    normals = np.empty((len(mesh.polygons), 3), np.float32)
    count = np.empty(len(normals), np.int32)
    mesh.polygons.foreach_get("normal", normals.ravel())
    mesh.polygons.foreach_get("loop_total", count)
    axis = np.repeat(np.abs(normals).argmax(axis=1), count)
    x, y, z = xyz[corners].T
    coords = np.column_stack((np.where(axis == 0, y, x), np.where(axis == 2, y, z)))
    mesh.uv_layers.new(name="Metric stone").data.foreach_set("uv", (coords / unit).ravel())
    mesh.update()


def _mountains():
    # Place the snow line well below the sculpted ridge. Make a full panorama for orbit views.
    steps = 1304
    samples = 76
    v, a = np.mgrid[0:samples, 0:steps]
    u = a * (tau / steps)
    s = v / (samples - 1)
    radius = 242 + s * 355 + 13 * np.cos(4 * u + 5 * s) + 4 * np.sin(48 * u - 4 * s)
    x = radius * np.sin(u)
    y = radius * np.cos(u)
    theta = u + 0.022 * np.cos(19 * s + 6 * u) + 0.018 * np.sin(41 * u + 4 * s)
    ridge = 0.71 + 0.064 * np.sin(9 * theta) + 0.083 * np.sin(21 * theta + 0.2) + 0.11 * np.cos(41 * theta - 1.44)
    weight = np.exp(-(((np.sin(u - 0.072)) / 0.1) ** 2))
    ridge += 0.46 * weight
    spine = 0.604 + 0.097 * np.sin(5 * u) + 0.049 * np.sin(31 * u)
    height = 53 * ridge * np.maximum(0.0, 1 - 2.47 * np.abs(spine - s)) ** 1.4
    grit = np.zeros_like(height)
    for k, w in ((0.027, 9), (0.068, 4), (0.15, 2.5), (0.31, 1.25), (0.544, 0.46)):
        grit += w * (0.48 - np.abs(np.sin(k * x + 0.56 * np.sin(k * y)) * np.cos(k * y + 0.64 * np.sin(1.36 * k * x))))
    z = height + grit * 1.62 - 5.0
    corners = np.arange(steps * (samples - 1), dtype=np.int32).reshape(-1, steps)
    next_col = np.roll(corners, -1, axis=1)
    faces = np.stack([corners, next_col, next_col + steps, corners + steps], axis=-1).reshape(-1, 4)
    mesh = bpy.data.meshes.new("Glacial basin")
    mesh.from_pydata(np.stack([x, y, z], axis=-1).reshape(-1, 3).tolist(), [], faces.tolist())
    mesh.update()
    mesh.shade_smooth()
    normal = np.empty((len(mesh.vertices), 3), np.float32)
    mesh.vertices.foreach_get("normal", normal.ravel())
    snow = np.clip((z.ravel() - 19 + grit.ravel() * 1.27) / 12, 0, 1) * np.clip((normal[:, 2] - 0.66) * 3.95, 0, 1)
    rgba = np.ones((len(mesh.vertices), 4), np.float32)
    rgba[:, :3] = np.array([0.082, 0.144, 0.238]) * (1 - snow[:, None]) + snow[:, None] * np.array([0.918, 0.967, 1])
    colors = mesh.color_attributes.new("Color", "BYTE_COLOR", "POINT")
    colors.data.foreach_set("color", rgba.ravel())
    mesh.color_attributes.active_color = colors
    obj = bpy.data.objects.new("Glacial basin", mesh)
    bpy.context.scene.collection.objects.link(obj)
    mesh.materials.append(bpy.data.materials["Mineral"])
    uv = np.stack([x / 13, y / 13], axis=-1).reshape(-1, 2)
    mesh.uv_layers.new(name="Glacial scree").data.foreach_set("uv", uv[faces].astype(np.float32).ravel())
    mesh.update()


def _spire(batch, rng, top, radius, height, n, hero=False):
    # Vertical joints share a common rake through all strata, with shorter overhanging plates.
    slope = radial(rng.random() * tau) * rng.uniform(0.13, 0.37)
    facets = [rng.uniform(0.7, 1.09) for _ in range(n)]
    rows = []
    shades = (0.46, 0.53, 0.77, 0.69, 0.82, 0.72, 0.54, 0.31)
    color = rng.choice(((0.332, 0.411, 0.526), (0.427, 0.458, 0.536), (0.49, 0.482, 0.456), (0.373, 0.409, 0.49)))
    for k, (t, f) in enumerate(
        (
            (1, 0.035),
            (0.876, 0.223),
            (0.66, 0.363),
            (0.56, 0.381),
            (0.276, 0.73),
            (0.193, 0.883),
            (0.075, 1.07),
            (0, 0.89),
        )
    ):
        row = []
        for i in range(n):
            angle = tau * i / n
            drift = (rng.random() - 0.5) * 0.096 if k not in (0, 7) else 0.0
            fluting = (0.85 + 0.15 * sin(16 * angle)) if hero else 1
            size = radius * f * facets[i] * fluting * rng.uniform(0.928, 1.068)
            p = top - height * UP * (t + drift) + radial(angle) * size + t * radius * slope
            row.append(batch.point(p, color, shades[k] * rng.uniform(1.52, 2.36)))
        rows.append(row)
    for a, b in pairwise(rows):
        for i in range(n):
            batch.faces.append((a[i - 1], a[i], b[i], b[i - 1]))
    tip = batch.point(top - height * UP + radius * slope, color)
    head = batch.point(top, color)
    for i in range(n):
        batch.faces.append((tip, rows[0][i], rows[0][i - 1]))
        batch.faces.append((head, rows[-1][i - 1], rows[-1][i]))


def _undercroft(rock, rng, p, r, front):
    _spire(rock, rng, p - UP * 0.41, r * 0.94, r * 0.982, 84 if front else 44, True)
    if front:
        for k in range(19):
            d = radial(tau * (k + rng.random()) / 19)
            t = rng.uniform(0.049, 0.375)
            root = p - UP * r * t + d * r * (0.734 - t)
            _spire(rock, rng, root, r * rng.uniform(0.088, 0.237), r * rng.uniform(0.23, 0.718), 12)
    n = 46 if front else 25
    for k in range(n):
        q = radial(k * tau / n)
        radius = r * rng.uniform(0.067, 0.222)
        ext = r * rng.uniform(0.62, 0.89)
        height = r * rng.uniform(0.17, 0.51)
        if k % 4 == 0:
            height *= 1.54
        _spire(rock, rng, p + q * ext - UP * 0.8, radius, height, 12 if front else 8)
        if k % 4 == 2:
            shard = p + q * ext - UP * (height + r * rng.uniform(0.08, 0.17))
            _spire(rock, rng, shard, radius * 0.34, height * 0.22, 6)


def _buildings(building, rock, rng):
    for index, (x, y, h, r) in enumerate(ISLANDS):
        p = Vector((x, y, h))
        building.platform(p, r)
        _undercroft(rock, rng, p, r, index < 4)
        if index == 2:
            building.armillary(p + Vector((-4, -0.37, 0)))
        elif index not in (1, 6, 7):
            offset = Vector((4.84, 1.15, 0)) if index == 3 else Vector((0, 0, 0))
            building.gallery(p + offset, r * (0.56 if index == 0 else 0.5), index in (0, 3))
        for k in range(3 if index in (0, 2) else 2):
            theta = k * 1.365 + 0.21 if index == 2 else k * 1.478 + 0.39
            building.obelisk(p + radial(theta) * r * 0.835, r * 0.61 * rng.uniform(0.72, 1.31))
    spans = (
        ((-99, 74, 22), (-53, 89, 22), 7, 11.4),
        ((-52, 92, 22), (-26, 128, 15), 7, 6.1),
        ((66, 103, 23), (94, 116, 25), 5, 5.6),
    )
    for span in spans:
        supports = building.viaduct(*span)
        for footing in supports:
            _spire(rock, rng, footing - UP * 0.22, rng.uniform(3.83, 5.51), rng.uniform(3.28, 7.75), 20)
            for k in range(6):
                d = radial(tau * (k + rng.random()) / 6)
                _spire(
                    rock,
                    rng,
                    footing - UP * 0.31 + d * rng.uniform(1.23, 2.87),
                    rng.uniform(0.4, 1.86),
                    rng.uniform(0.9, 4.1),
                    7,
                )


def build_gardens(layouts):
    from aether_groves import orchards

    building = Architecture()
    rock = Geometry()
    _mountains()
    _buildings(building, rock, Random(838))
    cliffs = rock.output("Suspended basalt")
    cliffs.data.materials[0] = bpy.data.materials["Mineral"]
    _projection(cliffs.data, 4.84)
    masonry = building.output()
    _projection(masonry.data, 4.2)
    _nodes(masonry.data.materials[0], False)
    orchards(layouts, ISLANDS)
