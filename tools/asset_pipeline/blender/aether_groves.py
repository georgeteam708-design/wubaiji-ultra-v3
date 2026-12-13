"""Batch orchard trees, vines and wisteria into three materials for the floating gardens."""

from __future__ import annotations

from itertools import pairwise
from math import tau
from random import Random

import bmesh
import bpy
import numpy as np
from estuary import IRON, UP, Geometry, radial
from mathutils import Matrix, Vector


def _maples(layouts, points):
    source = layouts / "brush" / "tree.glb"
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(source)):
        raise RuntimeError("Could not load the orchard tree")
    bpy.data.objects.remove(bpy.data.objects["Maple / forest floor"], do_unlink=True)
    for name in ("Maple / scaffold and twigs", "Maple / sprays"):
        obj = bpy.data.objects[name]
        mesh = obj.data
        with bpy.context.temp_override(active_object=obj, object=obj):
            if mesh.has_custom_normals:
                bpy.ops.mesh.customdata_custom_splitnormals_clear()
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            originals = [*bm.verts, *bm.edges, *bm.faces]
            roots = list(bm.verts)
            for point, angle, size in points:
                copy = bmesh.ops.duplicate(bm, geom=originals)
                turn = Matrix.Rotation(angle, 3, "Z")
                for v in copy["geom"]:
                    if isinstance(v, bmesh.types.BMVert):
                        v.co = point + turn @ v.co * size
            bmesh.ops.delete(bm, geom=roots, context="VERTS")
            bm.to_mesh(mesh)
        finally:
            bm.free()
        mesh.update()


def _leaf_material():
    # Bake a reusable neutral mask. The green, lilac and autumn pigments are per vertex.
    material = bpy.data.materials["Maple foliage"]
    image = bpy.data.images.new("Filigree", width=256, height=256, alpha=True)
    rng = np.random.default_rng(841)
    v, u = np.mgrid[-1:1:256j, -1:1:256j].astype(np.float32)
    mono = np.zeros_like(v)
    for _ in range(248):
        angle = rng.random() * tau
        radius = rng.random() ** 0.7 * 0.86
        dx = u - np.cos(angle) * radius
        dy = v - np.sin(angle) * radius
        twist = angle + rng.uniform(-0.91, 0.91)
        a = dx * np.cos(twist) + dy * np.sin(twist)
        b = dy * np.cos(twist) - dx * np.sin(twist)
        leaf = (a / rng.uniform(0.08, 0.18)) ** 2 + np.abs(b / rng.uniform(0.033, 0.081))
        mono = np.where(leaf < 1, rng.uniform(0.55, 1) * (1.0 - 0.28 * leaf), mono)
    rgba = np.zeros((256, 256, 4), np.float32)
    rgba[:, :, :3] = mono[:, :, None]
    rgba[:, :, 3] = np.where(mono > 0, 1, 0)
    image.pixels.foreach_set(rgba.ravel())
    image.update()
    image.pack()
    for node in material.node_tree.nodes:
        if node.type == "TEX_IMAGE":
            node.image = image
    mesh = bpy.data.objects["Maple / sprays"].data
    colors = mesh.color_attributes.active_color
    values = np.empty((len(colors.data), 4), np.float32)
    colors.data.foreach_get("color", values.ravel())
    values[:, :3] *= (1.64, 0.43, 0.066)
    colors.data.foreach_set("color", values.ravel())
    return material


def _spray(batch, rng, center, extent, paint, count=4):
    for i in range(count):
        d = radial(tau * (i + rng.uniform(0.0, 0.31)) / count)
        tangent = UP.cross(d)
        a = tangent * extent[0]
        b = (UP + d * rng.uniform(-0.8, 0.95)) * extent[1]
        p = center + d * extent[0] * 0.24
        batch.faces.append(
            tuple(batch.point(p + a * x + b * y, paint, 1 + 0.39 * y) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1)))
        )


def _cypress(batch, leaves, rng, p, h):
    batch.rail(p, p + UP * h * 0.6, 0.043 * h, IRON)
    rows = []
    shade = rng.choice(((0.034, 0.062, 0.025), (0.074, 0.118, 0.063), (0.087, 0.128, 0.031)))
    for t, w in ((0.11, 0.033), (0.23, 0.119), (0.36, 0.095), (0.51, 0.086), (0.74, 0.058), (0.89, 0.031), (1, 0.008)):
        layer = []
        for j in range(8):
            d = radial((j + rng.uniform(0.0, 0.28)) * tau / 8)
            tip = p + h * (UP * (t + rng.uniform(-0.037, 0.037)) + d * w * rng.uniform(0.69, 1.43))
            layer.append(batch.point(tip, shade, rng.uniform(0.39, 1.5) * (0.52 + t)))
        rows.append(layer)
        if 0.18 < t < 0.97:
            for j in range(8):
                d = radial((j + rng.random()) * tau / 8)
                tip = p + (d * w + UP * t) * h
                _spray(leaves, rng, tip, (h * 0.067, h * 0.145), shade, 3)
    for a, b in pairwise(rows):
        for i in range(len(a)):
            batch.faces.append((a[i - 1], a[i], b[i], b[i - 1]))
    batch.faces.extend((tuple(reversed(rows[0])), tuple(rows[-1])))


def _vine(batch, rng, p, d, scale, bloom):
    leaves = rng.choice(((0.062, 0.145, 0.037), (0.106, 0.152, 0.039), (0.062, 0.111, 0.039), (0.129, 0.199, 0.062)))
    tangent = UP.cross(d)
    center = p + d * 0.22 * scale
    for j in range(5):
        tip = center + scale * (tangent * (j - 2) * 0.37 + UP * rng.uniform(0.06, 0.5))
        _spray(batch, rng, tip, (1.08 * scale, 0.86 * scale), leaves, 7)
    for j in range(5):
        root = center + tangent * ((j - 2) * scale * 0.294)
        length = scale * rng.uniform(1.2, 4.17)
        color = (
            rng.choice(((0.53, 0.358, 0.616), (0.733, 0.689, 0.852), (0.463, 0.257, 0.667)))
            if bloom and j % 3
            else leaves
        )
        for k in range(6):
            tip = root + scale * (d * 0.36 + tangent * rng.uniform(-0.16, 0.16)) - UP * length * k / 6
            w = (0.38 - k * 0.051) * scale
            _spray(batch, rng, tip, (w * 1.34, length * 0.204), color, 3)


def orchards(layouts, islands):
    rng = Random(183)
    canopy = Geometry()
    leaves = Geometry()
    points = []
    for index, (x, y, h, r) in enumerate(islands):
        p = Vector((x, y, h))
        # Gaps at the four stone lips are reserved for the live water curtains.
        for k in range(17 if index < 4 else 7):
            t = (k + rng.random()) * tau / (17 if index < 4 else 7)
            d = radial(t)
            q = p + d * r
            if index < 4 and q.y < y and abs(q.x - (-47, -22, 57, 68)[index]) < 4:
                continue
            _vine(leaves, rng, q, d, rng.uniform(0.83, 1.59), rng.random() < 0.59)
        for _ in range(8 if index < 4 else 4):
            angle = rng.uniform(-0.14, 3.81)
            point = p + radial(angle) * r * rng.uniform(0.666, 0.91)
            _cypress(canopy, leaves, rng, point, rng.uniform(0.252, 0.571) * r)
        for j in range(4 if index in (0, 1, 2) else 1):
            angle = 1.1 + j * 1.35 + rng.random() * 0.57
            point = p + radial(angle) * r * 0.788 - UP * 0.16
            points.append((point, rng.uniform(0, tau), rng.uniform(1.03, 1.49)))
    foliage = canopy.output("Terraces / wisteria and cypresses", 0.85)
    foliage.data.shade_smooth()
    _maples(layouts, points)
    obj = leaves.output("Terraces / cuttings", 0.84)
    color = obj.data.color_attributes.active_color
    tint = np.empty((len(color.data), 4), np.float32)
    color.data.foreach_get("color", tint.ravel())
    tint[:, :3] *= 2.754
    color.data.foreach_set("color", tint.ravel())
    obj.data.materials[0] = _leaf_material()
    uv = np.array(((0, 0), (1, 0), (1, 1), (0, 1)), np.float32)
    obj.data.uv_layers.new().data.foreach_set("uv", np.tile(uv, (len(leaves.faces), 1)).ravel())
    obj.data.update()
