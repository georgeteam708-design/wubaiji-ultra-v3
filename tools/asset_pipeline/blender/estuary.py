"""Detail the tidal observatories and build wind-shaped pine groves on the sculpted shore."""

from __future__ import annotations

import math
from itertools import pairwise
from math import cos, pi, sin, tau
from random import Random

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

UP = Vector((0, 0, 1)).freeze()
EAST = Vector((1, 0, 0)).freeze()
DRUMS = ((77, 93, 27, 6.94, 16), (-16, 119, 16, 3.43, 12), (29, 133, 8, 1.64, 12))
HONEY = (0.68, 0.495, 0.332)
COPPER = (0.29, 0.157, 0.07)
IRON = (0.086, 0.058, 0.043)
SPAN_START = Vector((-14, 117, 17.15)).freeze()
SPAN_AXIS = Vector((88, -28, 11.15)).freeze()
SPAN_SIDE = UP.cross(SPAN_AXIS).normalized().freeze()


def radial(theta):
    return Vector((cos(theta), sin(theta), 0))


def deck(t, offset=0, rise=0):
    """Common alignment for the cables, abutments, walkway and lamps."""
    return SPAN_START + SPAN_AXIS * t + SPAN_SIDE * offset + UP * (rise + 2.6 * t * (1 - t))


class Geometry:
    """Combine like materials by feature instead of creating one object per leaf or column."""

    def __init__(self):
        self.vertices = []
        self.colors = []
        self.faces = []

    def point(self, p, rgb, shade=1.0):
        self.vertices.append(p)
        self.colors.append((*[min(1, c * shade) for c in rgb], 1))
        return len(self.vertices) - 1

    def sweep(self, path, paint, count=6):
        """Sweep the profile along the line through its first and last centers."""
        axis = (path[-1][0] - path[0][0]).normalized()
        along = axis.cross(EAST if abs(axis.z) > 0.91 else UP).normalized()
        across = axis.cross(along)
        dirs = [cos(i * tau / count) * along + sin(i * tau / count) * across for i in range(count)]
        rings = []
        for center, radius in path:
            rings.append([self.point(center + d * radius, paint) for d in dirs])
        self.faces.extend((rings[0][0], rings[0][k + 1], rings[0][k]) for k in range(1, count - 1))
        for a, b in pairwise(rings):
            for i in range(count):
                self.faces.append((a[i - 1], a[i], b[i], b[i - 1]))
        self.faces.extend((rings[-1][0], rings[-1][k], rings[-1][k + 1]) for k in range(1, count - 1))

    def rail(self, a, b, r, paint=COPPER):
        self.sweep(((a, r), (b, r)), paint, 5)

    def output(self, name, rough=0.72, metal=0.0):
        if not self.faces:
            raise ValueError(f"No geometry for {name}")
        mesh = bpy.data.meshes.new(name)
        mesh.from_pydata(self.vertices, [], self.faces)
        mesh.update()
        color = mesh.color_attributes.new("Color", "BYTE_COLOR", "POINT")
        color.data.foreach_set("color", np.array(self.colors, dtype=np.float32).ravel())
        mesh.color_attributes.active_color = color
        material = bpy.data.materials.new(name)
        nodes = material.node_tree.nodes
        shader = nodes.get("Principled BSDF")
        shader.inputs["Roughness"].default_value = rough
        shader.inputs["Metallic"].default_value = metal
        tint = nodes.new("ShaderNodeVertexColor")
        tint.layer_name = color.name
        tint.location = (-270, 210)
        material.node_tree.links.new(tint.outputs["Color"], shader.inputs["Base Color"])
        mesh.materials.append(material)
        obj = bpy.data.objects.new(name, mesh)
        bpy.context.scene.collection.objects.link(obj)
        return obj


def _arcade(stone, metal, base, r, count):
    """Fluted pilasters and a balustrade that follows the existing polygonal cornice."""
    trim = (
        (0.425, 0.061),
        (0.48, 0.061),
        (0.50, 0.046),
        (0.56, 0.034),
        (1.045, 0.028),
        (1.065, 0.04),
        (1.105, 0.04),
        (1.119, 0.056),
        (1.157, 0.056),
    )
    for i in range(count):
        v = radial(tau * i / count)
        p = base + r * 1.002 * v
        stone.sweep([(p + z * r * UP, w * r) for z, w in trim], HONEY, 18)
        a = base + r * (v * 1.065 + UP * 1.26)
        b = base + r * (radial(tau * (i + 1) / count) * 1.065 + UP * 1.26)
        for u in (0.058, 0.137):
            offset = UP * r * u
            metal.rail(a + offset, b + offset, r * 0.005)
        for k in range(6):
            start = a.lerp(b, k / 6)
            metal.rail(start, start + UP * r * 0.14, r * (0.009 if not k else 0.004), IRON)
        # Carved segments around each arch. The face passes just forward of the existing reveal.
        center = radial(tau * (i + 0.5) / count)
        side = UP.cross(center)
        spring = base + r * (center * (cos(pi / count) + 0.038) + UP * (0.43 + 0.69 * 0.73))
        for j in range(9):
            coeff = sin(pi / count)
            block = 1.0 + 0.08 * sin(1.92 * j)
            radius = (0.568 if j == 4 else 0.51) * coeff
            ends = []
            for phase in (j + 0.03, j + 0.97):
                angle = phase * pi / 9
                d = cos(angle) * side + sin(angle) * UP
                ends.append(
                    [
                        stone.point(spring + r * (d * u + center * depth), HONEY, block)
                        for u, depth in (
                            (0.379 * coeff, -0.036),
                            (radius, -0.046),
                            (radius, 0.001),
                            (0.379 * coeff, 0.001),
                        )
                    ]
                )
            left, right = ends
            stone.faces.extend((tuple(left), tuple(reversed(right))))
            for k in range(4):
                stone.faces.append((left[k], left[k - 1], right[k - 1], right[k]))


def _lanterns(metal, glass):
    for sign in (-1, 1):
        for t in (0.08, 0.235, 0.33, 0.43, 0.53, 0.63, 0.70, 0.856):
            foot = deck(t, sign * 2.1, -0.08)
            cap = foot + UP * 2.48
            metal.rail(foot, cap, 0.092, IRON)
            metal.sweep(((cap - UP * 0.26, 0.132), (cap, 0.28), (cap + UP * 0.06, 0.26)), COPPER)
            glass.sweep(((cap, 0.185), (cap + UP * 0.55, 0.215)), (1, 0.438, 0.132))
            metal.sweep(((cap + UP * 0.54, 0.28), (cap + UP * 0.63, 0.28), (cap + UP * 0.87, 0.041)), IRON)
            for k in range(3):
                post = cap + radial(tau * k / 3) * 0.196
                metal.rail(post, post + 0.55 * UP, 0.016)


def architecture():
    stone, metal, glass = Geometry(), Geometry(), Geometry()
    for x, y, z, r, n in DRUMS:
        _arcade(stone, metal, Vector((x, y, z)), r, n)
    _lanterns(metal, glass)
    stone.output("Limestone voussoirs")
    metal.output("Bronze gallery", 0.34, 0.78)
    lights = glass.output("Causeway lanterns", 0.33)
    shader = lights.data.materials[0].node_tree.nodes.get("Principled BSDF")
    shader.inputs["Emission Color"].default_value = (1, 0.42, 0.075, 1)
    shader.inputs["Emission Strength"].default_value = 5.0


def _basal_ico():
    bm = bmesh.new()
    try:
        bmesh.ops.create_icosphere(bm, subdivisions=1, radius=1)
        bm.verts.index_update()
        return [v.co.copy() for v in bm.verts], [tuple(v.index for v in f.verts) for f in bm.faces]
    finally:
        bm.free()


def _needles(canopy, ico, rng, tip, width, color):
    offset = len(canopy.vertices)
    for v in ico[0]:
        p = tip + Vector((v.x, v.y, v.z * 0.57)) * width * rng.uniform(0.72, 1.33)
        canopy.point(p, color, (0.72 + 0.53 * v.z) * rng.uniform(0.5, 1.35))
    canopy.faces.extend(tuple(offset + i for i in face) for face in ico[1])


def _pine(wood, canopy, ico, rng, root, h):
    lean = radial(rng.uniform(-2.5, 2.4))
    knee = root + h * (0.08 * lean + 0.35 * UP)
    fork = root + h * (0.17 * lean + 0.59 * UP)
    wood.sweep(((root - UP * h * 0.23, h * 0.048), (knee, 0.032 * h), (fork, 0.02 * h)), IRON, 5)
    color = rng.choice(((0.070, 0.110, 0.041), (0.18, 0.175, 0.05), (0.075, 0.094, 0.046), (0.091, 0.16, 0.08)))
    for i in range(5):
        spoke = radial(tau * (i + rng.uniform(0, 0.46)) / 5)
        crown = fork + (UP * (0.42 if i == 0 else rng.uniform(0.18, 0.35)) + spoke * (0.07 if i == 0 else 0.26)) * h
        wood.sweep(((knee if i % 2 else fork, 0.014 * h), (crown, 0.005 * h)), IRON, 3)
        first = len(canopy.vertices)
        for j in range(3):
            tufts = radial(j * tau / 3 + 0.69 * i)
            _needles(canopy, ico, rng, crown + 0.088 * h * tufts, rng.uniform(0.113, 0.197) * h, color)
        tips = canopy.vertices[first:]
        for j in range(2):
            d = radial(j * pi + i)
            # Grow each small sprig from the actual tuft surface, including on windward branches.
            aim = crown + h * (0.189 * d + rng.uniform(-0.039, 0.046) * UP)
            sprig = min(tips, key=lambda p: (p - aim).length_squared)
            _needles(canopy, ico, rng, sprig, rng.uniform(0.043, 0.097) * h, color)


def grove():
    deps = bpy.context.evaluated_depsgraph_get()
    rng = Random(421)
    ico = _basal_ico()
    wood, canopy = Geometry(), Geometry()
    for name, amount in (("fault scarps", 120), ("tidal arch", 42)):
        obj = bpy.data.objects["Estuary / " + name]
        surface = BVHTree.FromObject(obj, deps)
        # Keep branches away from the observatories, tower stairs and hanging walkway.
        vertices = obj.data.vertices
        sites = []
        for _ in range(2200):
            p = vertices[rng.randrange(len(vertices))].co
            pos, normal, _, _ = surface.ray_cast((p.x, p.y, 110), -UP, 120)
            if pos is None or normal.z < 0.59 or pos.z < 2.8 or math.hypot(pos.x, pos.y) < 81:
                continue
            if any(math.hypot(x - pos.x, y - pos.y) < 1.45 * r + 1.1 for x, y, _, r, _ in DRUMS):
                continue
            t = (pos.x - SPAN_START.x) / SPAN_AXIS.x
            if -0.04 < t < 1.012 and abs(pos.y - SPAN_START.y - t * SPAN_AXIS.y) < 7:
                continue
            if any((pos - q).length < 2.4 for q in sites):
                continue
            sites.append(pos)
            _pine(wood, canopy, ico, rng, pos, rng.uniform(1.7, 5.4))
            if len(sites) == amount:
                break
    wood.output("Sea pines / bark", 0.91)
    needles = canopy.output("Sea pines / crowns", 0.89)
    needles.data.shade_smooth()
