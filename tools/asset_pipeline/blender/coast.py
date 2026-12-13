"""Add the high divide, terraces and catenary footbridge to the tidal harbor."""

from __future__ import annotations

from itertools import pairwise
from math import pi

import bpy
import numpy as np
from estuary import COPPER, HONEY, IRON, UP, Geometry, radial
from mathutils import Vector


def carve():
    for obj in bpy.context.scene.objects:
        if not obj.name.endswith((" / watershed", " / tidal arch")):
            continue
        mesh = obj.data
        xyz = np.empty((len(mesh.vertices), 3), np.float32)
        mesh.vertices.foreach_get("co", xyz.ravel())
        x, y, z = xyz.T
        far = obj.name.endswith(" / watershed")
        if far:
            u = np.arctan2(x, y)
            r = np.hypot(x, y)
            ridge = np.exp(-(((r - 407) / 75) ** 2) - ((u - 0.05) / 0.48) ** 4) * np.clip((r - 178) / 30, 0, 1)
            ridge *= np.clip(0.85 + 0.21 * np.cos(14 * u), 0.53, 1)
            z += ridge * (
                47 + 15 * np.cos(22 * u + 0.02 * r) + 7 * np.cos(64 * u - 0.06 * r) + 4 * np.cos(141 * u + 0.1 * r)
            )
        else:
            z -= np.maximum(0, z - 29) * 0.29
        mesh.vertices.foreach_set("co", xyz.ravel())
        mesh.update()
        if far:
            color = mesh.color_attributes.active_color
            rgba = np.empty((len(color.data), 4), np.float32)
            color.data.foreach_get("color", rgba.ravel())
            normals = np.empty_like(xyz)
            mesh.vertices.foreach_get("normal", normals.ravel())
            snow = np.clip((z - 47 + 3 * np.sin(x + y)) / 10, 0, 1) * np.clip((normals[:, 2] - 0.1) * 2, 0, 1)
            if color.domain == "CORNER":
                idx = np.empty(len(mesh.loops), np.int32)
                mesh.loops.foreach_get("vertex_index", idx)
                snow = snow[idx]
            rgb = rgba[:, :3]
            rgb[:] = rgb * (0.47, 0.63, 0.82) * (1 - snow[:, None]) + snow[:, None] * (0.96, 0.99, 1)
            color.data.foreach_set("color", rgba.ravel())


def _bridge(stone, iron, light):
    axis = Vector((88, -28, 11.2))
    side = UP.cross(axis).normalized()

    def deck(t):
        return Vector((-14, 117, 16.8)) + axis * t - UP * (24.8 * t * (1 - t))

    for t in (0.06, 0.91):
        center = deck(t)
        for sign in (-1, 1):
            anchor = center + side * sign * 1.83
            outline = (
                (-17, 1.34),
                (-1, 1.08),
                (-0.6, 1.20),
                (0.60, 1.20),
                (0.95, 0.86),
                (8.4, 0.72),
                (8.6, 0.96),
                (9.05, 0.96),
                (9.25, 0.67),
            )
            stone.sweep([(anchor + UP * z, r) for z, r in outline], HONEY, 12)
            iron.sweep(
                [(anchor + UP * z, r) for z, r in ((9.22, 0.72), (9.52, 0.45), (9.8, 0.38), (11.4, 0.055))], COPPER, 12
            )
            for i in range(6):
                d = radial(pi * i / 3)
                iron.rail(anchor + UP + d * 0.84, anchor + UP * 8.43 + d * 0.7, 0.113)
                light.rail(anchor + UP * 1.52 + d * 0.94, anchor + UP * 7.96 + d * 0.815, 0.041)
        for h in (7.65, 8.64):
            pos = center + UP * h
            iron.rail(pos - side * 1.83, pos + side * 1.83, 0.17)
    for sign in (-1, 1):
        strand = []
        edge = []
        for i in range(41):
            u = i / 40
            p = deck(0.06 + 0.85 * u) + sign * side * 1.83
            q = p + UP * (2.4 + 6.6 * (1 - 2 * u) ** 2)
            strand.append(q)
            edge.append(p)
            iron.rail(p, q, 0.045, IRON)
            iron.rail(p, p - side * sign * 1.2, 0.117, IRON)
        for a, b in pairwise(strand):
            iron.rail(a, b, 0.128, IRON)
        for a, b in pairwise(edge):
            iron.rail(a, b, 0.126)
            light.rail(a + UP * 0.14, b + UP * 0.14, 0.055)


def _terraces(stone, iron, light):
    for radius, h in ((13, 23), (18, 16)):
        row = []
        for j in range(33):
            d = radial(-pi * 1.06 + pi * 1.08 * j / 32)
            p = Vector((77, 93, h)) + d * radius
            row.append(p)
            if not j % 2:
                outline = ((-h, 0.73), (-2, 0.52), (-1.23, 0.94), (-0.85, 0.94), (-0.6, 0.65))
                stone.sweep([(p + UP * z, r) for z, r in outline], HONEY, 10)
            for k in (0, 0.5):
                q = p + pi * radius / 32 * k * UP.cross(d)
                iron.rail(q, q + UP * 1.14, 0.064)
                if not j % 3 and not k:
                    light.rail(q + UP * 1.14, q + UP * 1.52, 0.094)
        for a, b in pairwise(row):
            for z in (-0.44, -0.8):
                stone.rail(a + UP * z, b + UP * z, 0.53, HONEY)
            iron.rail(a + UP * 1.14, b + UP * 1.14, 0.073)
            light.rail(a + UP * 0.02, b + UP * 0.02, 0.076)
            center = Vector((77, 93, h))
            stone.faces.append(tuple(stone.point(p, HONEY) for p in (center, a, b)))


def suspension():
    stone, iron, light = Geometry(), Geometry(), Geometry()
    _bridge(stone, iron, light)
    _terraces(stone, iron, light)
    stone.output("Promenade limestone")
    iron.output("Aqueduct bronze", 0.34, 0.69)
    lights = light.output("Promenade lighting")
    shader = lights.data.materials[0].node_tree.nodes.get("Principled BSDF")
    shader.inputs["Emission Color"].default_value = (1, 0.448, 0.126, 1)
    shader.inputs["Emission Strength"].default_value = 3.8
