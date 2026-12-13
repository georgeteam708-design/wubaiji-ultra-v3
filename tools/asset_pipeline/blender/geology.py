"""Blender-only erosion pass. Preserve discontinuous loop UVs and pigment across welded geometry."""

from __future__ import annotations

from itertools import pairwise
from math import cos, sin, tau
from random import Random

import bmesh
import bpy
import numpy as np
from estuary import EAST, Geometry
from mathutils import Vector

_RANGE = (" / ridgeline", " / watershed")
_SHORE = (
    " / tidal arch",
    " / fault scarps",
    " / intertidal stacks",
    " / sea cliffs",
    " / snowfields",
    " / tidewater glacier",
    " / limestone bluffs",
    " / travertine",
    " / littoral",
    " / broken rim",
    " / jointed capes",
    " / lava deltas",
)


def _relief(x, y, z):
    """Dipping strata broken by vertical channels, sampled in metres across all UV islands."""
    dip = z + x * 0.105 + y * 0.062 + np.sin(x * 0.23 + y * 0.35) * 0.44
    rill = np.abs(np.sin(0.99 * x + 1.21 * y - 0.11 * z + np.sin(z * 0.54) * 0.38))
    bed = np.tanh(2.8 * np.sin(dip * 1.72 + 0.23 * np.sin(2.2 * x + y)))
    grain = np.sin(4.2 * x + y + np.sin(4.1 * z)) * np.cos(z * 5.44 + y * 2.39)
    wave = np.cos(x * 0.52 - z * 0.23) * np.sin(y * 0.39 + z * 0.46)
    return 0.32 * wave + 0.16 * bed - 0.42 * (1 - rill) ** 4 + 0.068 * grain


def _sculpt(mesh, far):
    xyz = np.empty((len(mesh.vertices), 3), np.float32)
    axes = np.empty_like(xyz)
    mesh.vertices.foreach_get("co", xyz.ravel())
    mesh.vertices.foreach_get("normal", axes.ravel())
    x, y, z = xyz.T
    weight = np.clip((z + 0.1) * 0.54, 0.0, 1.0)
    if far:
        # Keep the shared divide fixed on both sides of the watershed.
        radius = np.hypot(x, y)
        weight *= np.clip((153 - radius) * 0.4, 0.0, 1.0) + np.clip((radius - 172) * 0.33, 0.0, 1.0)
        lift = 2.0 * _relief(x / 4.2, y / 4.2, z / 4.2) + _relief(x, y, z)
    else:
        lift = _relief(x, y, z)
    xyz += axes * (lift * weight)[:, None]
    mesh.vertices.foreach_set("co", xyz.ravel())
    mesh.update()


def _wear(mesh, far, cuts):
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=0.00002)
        # Leave outer border samples alone. Two batches can share a profile.
        interior = [v for v in bm.verts if not v.is_boundary]
        for _ in range(2 if far else 1):
            bmesh.ops.smooth_vert(
                bm, verts=interior, factor=0.36 if far else 0.17, use_axis_x=True, use_axis_y=True, use_axis_z=True
            )
        bmesh.ops.subdivide_edges(bm, edges=bm.edges[:], cuts=cuts, use_grid_fill=True)
        for face in bm.faces:
            face.smooth = True
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def _forest_rock(mesh):
    """Recover the bank and headlands before erosion. The layout combines them
    with very thin needles, ridge cards and cedar stems using the same scan.
    """
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.remove_doubles(bm, verts=bm.verts[:], dist=0.00002)
        remove = []
        for vertex in bm.verts:
            if vertex.tag:
                continue
            vertex.tag = True
            island = [vertex]
            for point in island:
                for edge in point.link_edges:
                    near = edge.other_vert(point)
                    if not near.tag:
                        near.tag = True
                        island.append(near)
            # The smallest scree has five seven-point rings and a cap.
            # Tall trunks extend much farther below the lake than the banks.
            if len(island) < 36 or not -2.1 < min(v.co.z for v in island) < -0.55:
                remove.extend(island)
        bmesh.ops.delete(bm, geom=remove, context="VERTS")
        if not bm.faces:
            raise ValueError(f"No submerged bank in {mesh.name}")
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def _finish_surface(obj, far, *, forest=False):
    mesh = obj.data
    with bpy.context.temp_override(active_object=obj, object=obj):
        if mesh.has_custom_normals:
            bpy.ops.mesh.customdata_custom_splitnormals_clear()
    if forest:
        _forest_rock(mesh)
    _wear(mesh, far, 2 if obj.name.endswith(" / tidal arch") else 1)
    _sculpt(mesh, far)


# Forest cascades. Each row specifies a sill in Blender metres, the next
# plunge pool's centre, and (sill offset, touchdown offset, half width).
_GROVE = (
    (
        (-45, 97, 23.6, 4.7),
        (-45, 94, 14.1),
        (
            (-3.8, -4.2, 0.25),
            (-3, -3.4, 0.64),
            (-1.4, -1.9, 1.03),
            (-0.2, -0.34, 0.72),
            (0.9, 1.12, 0.62),
            (2.9, 3.12, 0.83),
            (3.87, 4.27, 0.17),
        ),
    ),
    (
        (-45, 92, 14.1, 5.9),
        (-44, 89, 7.4),
        (
            (-4.88, -5.4, 0.36),
            (-3.38, -4.76, 0.98),
            (-2.1, -2.73, 0.51),
            (-0.92, -1.52, 0.27),
            (1.42, 1.09, 1.04),
            (2.54, 2.98, 0.76),
            (4.11, 4.94, 0.49),
        ),
    ),
    (
        (-44, 87, 7.4, 7.1),
        (-43, 83.3, 0),
        (
            (-5.87, -7.47, 0.66),
            (-4.95, -6.27, 0.54),
            (-3.75, -5.12, 0.34),
            (-2.32, -3.7, 0.91),
            (-0.69, -1.59, 1.26),
            (0.76, 0.14, 0.48),
            (3.3, 3.8, 0.24),
            (4.99, 6.37, 0.86),
            (5.9, 7.01, 0.28),
        ),
    ),
)
_SPRING = (
    (
        (35, 102, 11.2, 3.1),
        (33.7, 99, 5.2),
        ((-2.48, -2.81, 0.31), (-1.6, -1.59, 0.8), (-0.48, -0.35, 0.65), (1.25, 1.04, 0.79), (2.4, 2.39, 0.31)),
    ),
    (
        (33.7, 95.65, 5.2, 4.0),
        (28.45, 91.58, 0),
        (
            (-3.31, -3.5, 0.27),
            (-2.31, -2.89, 0.73),
            (-1.23, -1.4, 0.45),
            (0.26, 0.19, 0.87),
            (1.4, 1.73, 0.67),
            (2.91, 2.4, 0.32),
        ),
    ),
)


class _Water(Geometry):
    """Closed sweeps. Ring basis is +X and the outward normal in the YZ plane."""

    def __init__(self):
        super().__init__()
        self.uv = []

    def sample(self, p, color, u, distance):
        self.uv.append((u, 1.0 - distance))  # The glTF exporter inverts V.
        return self.point(p, color)

    def skin(self, rings):
        for lower, upper in pairwise(rings):
            for k, v in enumerate(lower):
                self.faces.append((lower[k - 1], v, upper[k], upper[k - 1]))
        for ring, sign in ((rings[0], -1), (rings[-1], 1)):
            mid = sum((self.vertices[i] for i in ring), Vector()) / len(ring)
            u, v = self.uv[ring[0]]
            center = self.sample(mid, self.colors[ring[0]][:3], u, 1.0 - v + 0.1 * sign)
            for k, v in enumerate(ring):
                self.faces.append((ring[(k - sign) % len(ring)], v, center))

    def replace(self, name, material):
        obj = bpy.data.objects[name]
        mesh = obj.data
        mesh.clear_geometry()
        mesh.materials.clear()
        mesh.materials.append(material)
        mesh.from_pydata(self.vertices, [], self.faces)
        mesh.shade_smooth()
        color = mesh.color_attributes.new("Flow", "FLOAT_COLOR", "POINT")
        color.data.foreach_set("color", np.asarray(self.colors, dtype=np.float32).ravel())
        mesh.color_attributes.active_color = color
        uv = mesh.uv_layers.new()
        uv.data.foreach_set("uv", np.asarray([self.uv[v.vertex_index] for v in mesh.loops], dtype=np.float32).ravel())
        mesh.update()


def _fall(water, rng, lip, pool, stream):
    """A channel rolls over the rim, accelerates, then penetrates the receiving basin."""
    x, y, z, _ = lip
    u, v, w = pool
    a, b, width = stream
    phase = rng.uniform(0, tau)
    x += a
    y += sin(a * 1.6) * 0.21
    u += b
    v += rng.uniform(-0.39, 0.36)
    height = z - w + 0.38
    length = y - v
    rings = []
    previous = None
    distance = 0
    sections = 10 if width > 0.49 else 6
    for t in (-0.70, -0.31, 0, 0.043, 0.095, 0.17, 0.27, 0.38, 0.51, 0.64, 0.77, 0.88, 0.95, 1):
        f = max(t, 0)
        run = f * length if t >= 0 else t * min(3.4, length)
        crest = Vector((x + (u - x) * f + 0.095 * sin(phase + t * 5), y - run, z - height * f * f))
        crest.z -= max(0, -t - 0.27) * 0.6
        if previous is not None:
            distance += (crest - previous).length
        previous = crest
        normal = Vector((0, -2 * height * f, length)).normalized()
        radius = width * (1 - 0.25 * sin(f * 3.5) + 0.12 * sin(phase + t * 8) + 0.044 * cos(phase + t * 24))
        depth = min(0.245, 0.08 + width * 0.17) * (1 + 0.17 * cos(phase + t * 14))
        ring = []
        for j in range(sections):
            angle = j * tau / sections
            r = cos(angle)
            wave = 0.11 * sin(phase + 7 * r + 11 * t) + 0.16 * sin(phase + 13 * r - t * 5)
            p = crest + EAST * (radius * r) + normal * (depth * sin(angle) * (1 + wave))
            foam = min(1, 0.13 + f * 0.36 + abs(r) ** 4 * 0.21 + max(0, f - 0.8) * 3 + wave * 0.29)
            ring.append(water.sample(p, (foam, -normal.y, abs(r) ** 3), x + width * r, distance))
        rings.append(ring)
    water.skin(rings)
    return Vector((previous.x, v, w))


def _pool(water, lip, source):
    x, y, z, width = lip
    length = 5.9 if source else 4.5
    rings = []
    for t in (0, 0.14, 0.31, 0.55, 0.77, 0.91, 1):
        ring = []
        for j in range(20):
            a = tau * j / 20
            r = cos(a)
            span = width * (1.01 + 0.08 * sin(t * 3.4))
            high = sin(a)
            offset = (0.19 * sin(7 * r + x * 0.6) + 0.11 * cos(4 * r)) * t
            p = Vector((x + span * r, y + 0.38 + length * (1 - t) + offset, z - 0.38))
            p.z += (0.43 + 0.04 * sin(t * 18 + r * 12)) * (1 - r**6 if high > 0 else high)
            p.z -= max(0, t - 0.91) * 3.8
            froth = 0.14 if source else 0.17 + 0.53 * max(0, 1.0 - abs(t - 0.57) * 4)
            ring.append(water.sample(p, (froth, 0, abs(r) ** 4), x + width * r, t * length))
        rings.append(ring)
    water.skin(rings)


def _boil(water, rng, center, width):
    """Low, irregular water mounds straddle each impact line."""
    p = center + EAST * rng.uniform(-0.09, 0.12)
    p.y -= rng.uniform(0.12, 0.43)
    rings = []
    for t in (-0.95, -0.34, 0.29, 0.94):
        ring = []
        for j in range(8):
            a = j * tau / 8
            size = (1 - t * t) ** 0.5 * rng.uniform(0.88, 1.16)
            heave = 0.19 if t < 0 else 0.099
            q = p + Vector(((width * 1.46 + 0.23) * cos(a) * size, -1.02 * t, sin(a) * size * heave))
            ring.append(water.sample(q, (1, 0, 0.8), q.x, t + 1))
        rings.append(ring)
    water.skin(rings)


def _bed(rock, rng, lip, source):
    """Wet dipping strata down to the lake floor, with a sheltered source at the back."""
    from gardens import _clinker

    x, y, z, width = lip
    face = Vector((0, -1, 0))
    rings = []
    for elevation, spread in ((-1.2, 1.16), (z * 0.48, 1.04), (z - 2.2, 0.94), (z - 0.72, 1.01), (z - 0.21, 1)):
        ring = []
        for j in range(28):
            a = j * tau / 28
            u, v = cos(a), sin(a)
            radius = spread + rng.uniform(-0.033, 0.032)
            px = x + (width + 1.54) * radius * u * (1.8 - 0.8 * u * u)
            py = y + 4.03 + 3.9 * radius * v * (1.74 - 0.74 * v * v)
            pz = elevation + rng.uniform(-0.13, 0.04)
            color = (0.082, 0.09, 0.062) if elevation > z - 1.1 else (0.058, 0.054, 0.047)
            ring.append(rock.point(Vector((px, py, pz)), color, rng.uniform(0.58, 1.33)))
        rings.append(ring)
    for lower, upper in pairwise(rings):
        for j, v in enumerate(lower):
            rock.faces.append((lower[j - 1], v, upper[j], upper[j - 1]))
    for ring, sign in ((rings[0], -1), (rings[-1], 1)):
        center = rock.point(Vector((x, y + 3.82, z - 0.27 if sign > 0 else -1.2)), (0.056, 0.066, 0.048))
        for j, v in enumerate(ring):
            rock.faces.append((ring[(j - sign) % len(ring)], v, center))
    for side in (-1, 1):
        for k in range(7):
            p = Vector((x + side * (width + rng.uniform(-0.33, 1.11)), y + k * 0.92, z - 0.41))
            _clinker(rock, rng, p, EAST, face, rng.uniform(0.8, 1.72), 1.5, rng.uniform(0.63, 1.49))
    if source:
        for j in range(-4, 5):
            p = Vector((x + j * width * 0.26, y + 6.27, z - 0.49))
            _clinker(rock, rng, p, EAST, face, 1.78, 1.88, rng.uniform(1.43, 3.04))
    for _ in range(15):
        p = Vector((x + rng.uniform(-width, width), y + rng.uniform(0.07, 0.86), z - rng.uniform(0.5, 4.41)))
        _clinker(rock, rng, p, EAST, face, rng.uniform(0.44, 1.23), 0.94, rng.uniform(0.52, 1.07))
    flanks = Random(int(z * 74))
    for side in (-1, 1):
        for j in range(5):
            w = width + flanks.uniform(0.7, 2.5)
            p = Vector((x + side * w, y + j * 1.13, min(z * 0.41, flanks.uniform(0.64, 3.15))))
            _clinker(rock, flanks, p, EAST, face, flanks.uniform(1.87, 3.11), 2.36, p.z + 0.53)


def _cascades():
    from gardens import _forest_pbr

    rng = Random(351)
    rock = Geometry()
    material = bpy.data.materials["Tufa spray"].copy()
    material.name = "Tufa cascade"
    for name, stages in (("Grove / upper falls", _GROVE), ("Orchard / spring", _SPRING)):
        water = _Water()
        for index, (lip, pool, streams) in enumerate(stages):
            _pool(water, lip, index == 0)
            _bed(rock, rng, lip, index == 0)
            for stream in streams:
                end = _fall(water, rng, lip, pool, stream)
                _boil(water, rng, end, stream[2])
        water.replace(name, material)
    rock.colors = [(r * 0.28, g * 0.32, b * 0.24, 1) if r > 0.13 else (r, g, b, 1) for r, g, b, _ in rock.colors]
    _forest_pbr(rock.output("Grove / cascade beds", 0.84))


def _terrace(shore):
    """Inset the shore beneath the stairs, gallery and rotunda after planting."""
    mesh = shore.data
    xyz = np.empty((len(mesh.vertices), 3), np.float32)
    mesh.vertices.foreach_get("co", xyz.ravel())
    x, y, z = xyz.T
    for edge, height in (
        (np.maximum(abs(x - 47.5) - 2.92, abs(y - 68.78) - 3.46), np.maximum(-0.37, (y - 66) * 0.635 - 0.34)),
        (np.maximum(abs(x - 52.9) - 8.9, abs(y - 75) - 4.1), 3.26),
        (np.hypot(x - 66, y - 73) - 7.85, 4.08),
    ):
        # Preserve local relief and avoid welding entire rock walls to one plane.
        z -= np.maximum(z - height, 0) * 0.986 * np.clip(1 - edge / 1.63, 0, 1)
    mesh.vertices.foreach_set("co", xyz.ravel())
    mesh.update()


def finish_rock(obj):
    if obj.name == "Verdant canopy / old growth":
        bpy.data.objects.remove(obj, do_unlink=True)
        return
    if obj.name == "Grove / travertine":
        # Both banks must be finished before casting planting rays.
        return
    if obj.name == "Grove / littoral":
        from gardens import forest

        wall = bpy.data.objects["Grove / travertine"]
        for land in (obj, wall):
            _finish_surface(land, False, forest=True)
        bpy.context.view_layer.update()
        forest(obj, wall)
        _terrace(obj)
        _cascades()
        return
    far = obj.name.endswith(_RANGE)
    if not (far or obj.name.endswith(_SHORE)):
        return
    _finish_surface(obj, far)
