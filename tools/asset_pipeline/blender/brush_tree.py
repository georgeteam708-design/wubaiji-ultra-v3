"""Build the freestanding, solid garden maple. Run in Blender's background interpreter."""

from __future__ import annotations

import argparse
import sys
from itertools import pairwise
from math import cos, pi, sin, tau
from pathlib import Path
from random import Random

import bmesh
import bpy
import numpy as np
from mathutils import Vector

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE))

from estuary import EAST, UP, Geometry, radial  # noqa: E402

# Centreline, radius in metres. Long low limbs carry the broad side of the crown.
SPINE = (
    (0.0, 0.0, 0.0, 0.213),
    (0.014, -0.003, 0.092, 0.182),
    (0.049, 0.008, 0.27, 0.153),
    (0.087, 0.042, 0.60, 0.128),
    (0.065, 0.032, 0.90, 0.116),
    (-0.015, -0.025, 1.21, 0.112),
    (-0.136, -0.034, 1.49, 0.091),
    (-0.194, -0.061, 1.78, 0.081),
    (-0.176, -0.079, 2.08, 0.069),
    (-0.072, -0.046, 2.36, 0.060),
    (0.024, 0.036, 2.66, 0.052),
    (0.11, 0.11, 2.91, 0.039),
    (0.095, 0.164, 3.17, 0.030),
    (0.008, 0.16, 3.41, 0.020),
    (-0.01, 0.24, 3.66, 0.009),
)
# Branch collar, azimuth, horizontal reach, tip height, signed sweep of the elbow.
LIMBS = (
    (4, 0.18, 1.43, 1.94, -0.21),
    (5, 3.53, 1.32, 2.19, 0.16),
    (6, 1.99, 1.33, 2.35, 0.18),
    (7, 5.03, 1.32, 2.64, -0.27),
    (8, 2.85, 1.19, 2.79, 0.25),
    (8, 0.98, 1.24, 2.96, -0.18),
    (9, 4.03, 1.09, 3.17, 0.16),
    (10, 5.83, 1.06, 3.28, -0.19),
    (11, 2.37, 0.88, 3.42, -0.18),
    (12, 0.74, 0.75, 3.61, 0.09),
    (12, 4.57, 0.70, 3.69, -0.15),
    (13, 3.10, 0.42, 3.85, 0.07),
    (7, 6.05, 1.01, 2.52, 0.21),
)


def _tube(batch, centers, radii, sides, phase, *, root=False, trunk=False):
    """Parallel transport along bending limbs. Seal both ends, including buried ends."""
    rings = []
    axis = None
    for j, (p, radius) in enumerate(zip(centers, radii, strict=True)):
        tangent = (centers[min(j + 1, len(centers) - 1)] - centers[max(0, j - 1)]).normalized()
        if trunk and j == 0:
            tangent = UP
        if axis is None:
            axis = tangent.cross(EAST if abs(tangent.z) > 0.92 else UP).normalized()
        else:
            axis = (axis - tangent * axis.dot(tangent)).normalized()
        cross = tangent.cross(axis)
        ring = []
        for i in range(sides):
            angle = tau * i / sides + phase
            grain = 0.48 * sin(7 * angle + 0.8 * p.z) + 0.52 * sin(13 * angle - 0.65 * p.z)
            groove = grain * (0.088 if trunk else 0.052)
            delta = (axis * cos(angle) + cross * sin(angle)) * radius * (1 + groove)
            if root:
                delta.z *= min(0.74, p.z / radius)
            vertex = p + delta
            if root:
                vertex.z = max(0.0, vertex.z)
            sun = min(1.0, 0.58 + vertex.z * 0.93)
            sun *= 0.82 + grain * 0.38 + 0.11 * cos(3 * angle - 2.1 * vertex.z)
            tone = (0.237, 0.145, 0.093) if radius > 0.025 else (0.215, 0.101, 0.056)
            ring.append(batch.point(vertex, tone, sun))
        rings.append(ring)
    for a, b in pairwise(rings):
        batch.faces.extend((a[i - 1], a[i], b[i], b[i - 1]) for i in range(sides))
    batch.faces.append(tuple(reversed(rings[0])))
    batch.faces.append(tuple(rings[-1]))


def _roots(batch, reduced):
    rng = Random(567)
    for i in range(7):
        theta = 2.399963 * i + rng.uniform(-0.21, 0.18)
        direction = radial(theta)
        side = UP.cross(direction) * rng.choice((-1, 1))
        length = rng.uniform(0.34, 0.59)
        flare = rng.uniform(0.056, 0.112)
        points = (
            direction * 0.063 + UP * (3.08 * flare),
            direction * 0.141 + side * 0.021 + UP * (1.45 * flare),
            direction * 0.2 + side * 0.013 + UP * (0.63 * flare),
            direction * (0.7 * length) - side * 0.048 + UP * (0.32 * flare),
            direction * (0.84 * length) - side * 0.044 + UP * 0.012,
            direction * length + side * rng.uniform(-0.081, 0.017) + UP * 0.002,
        )
        radii = (0.051, flare * 0.78, flare, flare * 0.59, 0.017, 0.004)
        _tube(batch, points, radii, 5 if reduced else 10, theta, root=True)


# The five pointed lobes and the sinus between each pair share a curved rim.
# Two ridges close on the rim. No backface copies, textures or cutout polygons.
PALM = (
    (0.0, 0.0),
    (0.21, -0.13),
    (0.18, -0.49),
    (0.38, -0.29),
    (0.49, -0.47),
    (0.73, -0.52),
    (0.54, -0.139),
    (0.728, -0.168),
    (1.0, 0.0),
    (0.744, 0.154),
    (0.55, 0.135),
    (0.75, 0.50),
    (0.52, 0.49),
    (0.38, 0.30),
    (0.15, 0.46),
    (0.20, 0.12),
)
CLUSTER = (
    (0, 0),
    (0.21, -0.47),
    (0.39, -0.29),
    (0.77, -0.49),
    (0.65, -0.14),
    (1.0, 0.0),
    (0.67, 0.14),
    (0.72, 0.47),
    (0.4, 0.31),
    (0.16, 0.45),
)


class Canopy(Geometry):
    def __init__(self):
        super().__init__()
        self.rims = set()
        self.uvs = []

    def blade(self, base, normal, forward, size, pigment, fold, *, cluster=False):
        side = normal.cross(forward).normalized()
        lift = forward.cross(side)
        along = size * forward
        across = side * size * (1.06 + fold)
        outline = CLUSTER if cluster else PALM
        rise = 0.195 if cluster else 0.132
        thickness = size * (0.28 if cluster else 0.042)
        centre = base + along * 0.333 + lift * (rise * size)
        top = self.point(centre, pigment, 0.89)
        bottom = self.point(centre - thickness * lift, pigment, 0.66)
        self.uvs.extend(((0.333, 0.5), (0.333, 0.5)))
        ring = []
        for u, v in outline:
            bow = 0.35 * u * (1 - u) - 0.39 * v * v + v * fold + 0.041 * sin(u * 4.3 * pi)
            p = base + along * u + across * v + lift * (bow * size)
            self.uvs.append((u, 0.5 - v))
            ring.append(self.point(p, pigment, 0.69 + 0.32 * u + 0.34 * abs(v)))
        self.rims.update(ring)
        for i, point in enumerate(ring):
            last = ring[i - 1]
            self.faces.extend(((top, last, point), (bottom, point, last)))

    def finish(self):
        obj = _output(self, "canopy", "Maple foliage", 0.78)
        # glTF's V coordinate is flipped relative to Blender's UV origin.
        uv = obj.data.uv_layers.new(name="Leaf")
        corners = np.asarray([loop.vertex_index for loop in obj.data.loops])
        uv.uv.foreach_set("vector", np.asarray(self.uvs, dtype=np.float32)[corners].ravel())
        for edge in obj.data.edges:
            if edge.vertices[0] in self.rims and edge.vertices[1] in self.rims:
                edge.use_edge_sharp = True
        obj.data.update()


def _output(batch, label, paint, roughness):
    obj = batch.output(paint, roughness)
    obj.name = obj.data.name = "Maple / " + label
    obj.data.materials[0].use_backface_culling = True
    obj.data.shade_smooth()
    return obj


def _tip(wood, leaves, base, end, season, seed, reduced):
    rng = Random(seed)
    aim = (end - base).normalized()
    across = aim.cross(UP).normalized()
    bend = (base + end) * 0.5 + UP * rng.uniform(-0.052, 0.031) + across * rng.uniform(-0.041, 0.041)
    light = min(1.0, max(0.43, 0.58 + 0.19 * (end.z - 1.7) + 0.12 * sin(seed)))
    tone = Vector((0.53 + 0.38 * season, 0.79 - 0.22 * season, 0.23 - 0.13 * season)) * light
    if reduced:
        leaves.blade(base, UP, aim, (end - base).length + 0.139, tone, 0.06 * sin(seed), cluster=True)
        return
    _tube(wood, (base, bend, end), (0.009, 0.006, 0.0026), 4, seed * 0.1)
    phase = rng.uniform(-0.66, 0.66)
    nodes = 3
    for node in range(nodes):
        at = (node + 1) / nodes
        bud = base.lerp(bend, at * 2) if at <= 0.5 else bend.lerp(end, 2 * at - 1)
        turn = phase + (node % 2) * 1.26 + 0.31 * node
        for sign in (-1, 1):
            flank = (cos(turn) * across + sin(turn) * aim.cross(across)) * sign
            outward = aim * (0.46 + at * 0.44) + flank * 0.78
            outward.z = outward.z * 0.52 + rng.uniform(-0.52, 0.21)
            forward = outward.normalized()
            normal = UP + across * rng.uniform(-0.79, 0.79)
            color = tone * rng.uniform(0.70, 1.23)
            color.y *= rng.uniform(0.78, 1.13)
            leaves.blade(bud, normal, forward, rng.uniform(0.144, 0.24), color, rng.uniform(-0.17, 0.17))


def _spray(wood, leaves, p, angle, seed, reduced):
    rng = Random(seed)
    forward = radial(angle)
    side = UP.cross(forward)
    reach = rng.uniform(0.29, 0.51)
    tip = p + forward * reach + UP * rng.uniform(0.08, 0.315)
    knee = p.lerp(tip, 0.49) + side * rng.uniform(-0.083, 0.083) - UP * 0.034
    _tube(wood, (p, knee, tip), (0.024, 0.0145, 0.006), 4 if reduced else 6, 0.07 * seed)
    season = rng.uniform(-0.20, 1.13)
    for k, fork in enumerate((-1.50, 1.33, -1.03, 0.83, -0.15)):
        if k == 4 and seed % 13 == 0:
            # Thin the crowded inner forks and keep the leaf surface within 16-bit indices.
            continue
        turn = fork + rng.uniform(-0.29, 0.29)
        root = p.lerp(knee, 0.46 + 0.39 * k) if k < 2 else knee.lerp(tip, (k - 1) / 3)
        reach = rng.uniform(0.18, 0.29)
        rise = rng.uniform(-0.13, 0.22) if k != 2 else rng.uniform(0.15, 0.29)
        end = root + radial(angle + turn) * reach + UP * rise
        _tip(wood, leaves, root, end, season, 37 * seed + k, reduced)


def _bough(wood, leaves, index, reduced):
    anchor, angle, reach, z, sweep = LIMBS[index]
    start = Vector(SPINE[anchor][:3])
    direction = radial(angle)
    end = start + direction * reach
    end.z = z
    side = UP.cross(direction)
    collar = start.lerp(end, 0.18) + side * sweep * 0.37 + UP * 0.073
    elbow = start.lerp(end, 0.41) + side * sweep + UP * 0.056
    split = start.lerp(end, 0.74) + side * sweep * 0.23 - UP * 0.098
    radius = min(SPINE[anchor][3] * 0.81, 0.082)
    path = (start, collar, elbow, split, end)
    _tube(wood, path, (radius, radius * 0.83, radius * 0.63, radius * 0.41, 0.011), 5 if reduced else 10, index)
    rng = Random(9083 + index)
    for k, yaw in enumerate((1.12, -1.24, 0.88, -0.81, 0.16)):
        base = elbow.lerp(split, k * 0.41) if k < 3 else split.lerp(end, 0.48 + (k - 3) * 0.52)
        _spray(wood, leaves, base, angle + yaw + rng.uniform(-0.29, 0.29), 130 * index + k, reduced)


def _grow(reduced):
    wood = Geometry()
    leaves = Canopy()
    _roots(wood, reduced)
    _tube(wood, [Vector(row[:3]) for row in SPINE], [row[3] for row in SPINE], 9 if reduced else 34, 0.0, trunk=True)
    for index in range(len(LIMBS)):
        _bough(wood, leaves, index, reduced)
    _output(wood, "wood", "Maple bark", 0.91)
    leaves.finish()
    bpy.context.view_layer.update()


def validate_master(scene):
    """Refuse a legacy cutout or an open mesh before publishing over a valid pair."""
    models = [obj for obj in scene.objects if obj.type == "MESH"]
    if len(models) != 2:
        raise ValueError("Expected two solid brush surfaces. Rebuild tree.blend with --scene tree")
    expected = {"Maple bark", "Maple foliage"}
    for obj in models:
        mesh = obj.data
        if len(mesh.materials) != 1 or mesh.materials[0].name not in expected:
            raise ValueError(f"Unexpected solid tree material on {obj.name}")
        paint = mesh.materials[0]
        expected.remove(paint.name)
        if not paint.use_backface_culling or any(node.type == "TEX_IMAGE" for node in paint.node_tree.nodes):
            raise ValueError(f"Only opaque vertex colours are supported for {obj.name}")
        geometry = bmesh.new()
        try:
            geometry.from_mesh(mesh)
            if not geometry.faces or any(not edge.is_contiguous for edge in geometry.edges):
                raise ValueError(f"Open or inconsistent geometry in {obj.name}")
        finally:
            geometry.free()


def export_lod(output: Path):
    """Use the same parametric branch positions on rebuild and master re-export."""
    from build import export

    bpy.ops.wm.read_factory_settings(use_empty=True)
    _grow(True)
    export(output / "tree_lod.glb")


def build_tree(output: Path, preview: bool = False):
    """Call before importing any brush or applying the legacy spray duplication."""
    from build import export, studio

    if output.resolve().is_relative_to(HERE.parents[2] / "assets"):
        raise ValueError("Write the candidate outside the source assets")
    output.mkdir(parents=True, exist_ok=True)
    export_lod(output)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _grow(False)
    validate_master(bpy.context.scene)
    export(output / "tree.glb")
    studio(output / "tree.blend", preview, brush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    build_tree(parser.parse_args(sys.argv[sys.argv.index("--") + 1 :]).out.resolve())
