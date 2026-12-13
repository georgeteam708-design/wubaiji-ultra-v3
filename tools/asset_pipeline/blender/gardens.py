"""Batched vegetation and stone for the forest basin and three harbour components."""

from __future__ import annotations

import itertools
from math import cos, hypot, sin, tau
from random import Random

import bmesh
import bpy
import numpy as np
from estuary import EAST, IRON, UP, Geometry, radial
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree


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


# Forest only. All positions below are Blender metres, Z up, the pool at Z=0.
_FIR = ((0.044, 0.104, 0.068), (0.072, 0.147, 0.075), (0.076, 0.133, 0.088), (0.102, 0.16, 0.069))
_LAUREL = ((0.16, 0.234, 0.083), (0.25, 0.25, 0.073), (0.092, 0.202, 0.094), (0.34, 0.139, 0.038))


def _needle_relief(material):
    """Seamless, opaque pinnae lit from a packed relief and diffuse pigment."""
    from surfaces import SIZE, _field, _image

    rng = np.random.default_rng(8149)
    field = _field(rng, 23, 18)
    depth = 0.21 * field + 0.064 * _field(rng, 117, 64)

    def mark(a, b, width, tone):
        delta = b - a
        low = np.floor(np.minimum(a, b) - width).astype(int)
        high = np.ceil(np.maximum(a, b) + width).astype(int)
        y, x = np.ogrid[low[1] : high[1] + 1, low[0] : high[0] + 1]
        f = np.clip(((x - a[0]) * delta[0] + (y - a[1]) * delta[1]) / max(0.001, delta @ delta), 0, 1)
        dist = np.hypot(x - a[0] - f * delta[0], y - a[1] - f * delta[1])
        edge = np.clip(width * (0.39 + 0.74 * np.sin(f * 3.13)) - dist, 0, 1)
        idx = y % SIZE, x % SIZE
        depth[idx] = depth[idx] * (1 - edge) + edge * tone * (0.61 + 0.39 * f)

    for _ in range(284):
        root = rng.uniform(0, SIZE, 2)
        angle = rng.uniform(-1.06, 1.06)
        axis = np.array([sin(angle), cos(angle)])
        side = np.array([axis[1], -axis[0]])
        length = rng.uniform(48, 117)
        tone = rng.uniform(0.23, 1.0)
        mark(root, root + axis * length, 1.59, tone * 0.68)
        for k in range(20):
            t = (k + rng.random()) / 20
            base = root + axis * (t * length)
            end = base + axis * rng.uniform(9, 27) + side * ((-1 if k % 2 else 1) * (1.08 - t) * rng.uniform(17, 35))
            mark(base, end, rng.uniform(1.38, 4.52), tone * rng.uniform(0.61, 1.17))
    slope = [np.roll(depth, 1, axis) - np.roll(depth, -1, axis) for axis in (1, 0)]
    normal = np.stack([*slope, np.full_like(depth, 0.64)], axis=-1)
    normal = 0.5 + 0.5 * normal / np.linalg.norm(normal, axis=2, keepdims=True)
    grain = np.clip(0.39 + 0.68 * depth + 0.11 * field, 0.15, 1.0)
    tree = material.node_tree
    shader = tree.nodes["Principled BSDF"]
    paint = tree.nodes.new("ShaderNodeTexImage")
    paint.image = _image("Needle pigment", grain[:, :, None] * np.array([0.94, 1.0, 0.91]), True)
    base = shader.inputs["Base Color"]
    mix = tree.nodes.new("ShaderNodeMixRGB")
    mix.blend_type = "MULTIPLY"
    mix.inputs[0].default_value = 1
    tree.links.new(base.links[0].from_socket, mix.inputs[2])
    tree.links.new(paint.outputs["Color"], mix.inputs[1])
    tree.links.new(mix.outputs[0], base)
    image = tree.nodes.new("ShaderNodeTexImage")
    image.image = _image("Needle relief", normal)
    bump = tree.nodes.new("ShaderNodeNormalMap")
    tree.links.new(image.outputs["Color"], bump.inputs["Color"])
    tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    paint.location = (-810, 170)
    mix.location = (-310, 210)
    image.location = (-810, -250)
    bump.location = (-310, -220)


class _Canopy(Geometry):
    """Opaque, closed, smoothly shaded shoots. All dimensions are local metres."""

    def __init__(self):
        super().__init__()
        self.rng = Random(7105)
        self.uv = []

    def sweep(self, path, paint, count=6):
        begin = len(self.faces)
        super().sweep(path, paint, count)
        for face in self.faces[begin:]:
            self.uv.extend(
                ((0, 0), (0.14, 0), (0.09, 0.22)) if len(face) == 3 else ((0, 0), (0.08, 0), (0.08, 0.2), (0, 0.2))
            )

    def shoot(self, root, tip, breadth, depth, bend, pigment, gain, sides=4, rows=2, *, woody=False):
        # A tapered spine between two poles. The unequal shoulders turn along
        # the axis and retain volume when looking along the length of a limb.
        rng = self.rng
        delta = tip - root
        axis = delta.normalized()
        parallel = bend.dot(axis)
        limit = 0.18 * delta.length
        bend = bend + axis * (max(-limit, min(limit, parallel)) - parallel)
        cross = breadth - axis * breadth.dot(axis)
        if cross.length < 0.1 * breadth.length:
            cross = axis.cross(UP if abs(axis.z) < 0.85 else EAST)
        side = cross.normalized()
        lift = axis.cross(side)
        offset = rng.uniform(-0.54, 0.54)
        radius = breadth.length
        start = self.point(root, IRON if woody else pigment, 0.28 * gain)
        fresh = tuple(min(1.0, v * w) for v, w in zip(pigment, (1.48, 1.14, 0.81), strict=True))
        end = self.point(tip, fresh, 1.48 * gain)
        ustep = max(1, round(radius * 2.7)) / sides
        vstep = max(0.14, delta.length * 0.68) / (rows + 1)
        origin = (tip.x * 0.715 + tip.z * 0.57) % 1
        # A common pole UV prevents one vertex split per wedge at each end.
        pole = origin + (sides - 2) * ustep * 0.5
        previous = []
        for j in range(rows):
            f = (j + 1) / (rows + 1)
            center = root.lerp(tip, f) + bend * (4 * f * (1 - f))
            spread = (0.81 + 0.21 * sin(tau * f * 0.5)) * (1.33 - 0.64 * f)
            ring = []
            for k in range(sides):
                angle = tau * k / sides + offset + 0.29 * j
                normal = cos(angle) * side + sin(angle) * lift
                reach = side * (radius * cos(angle)) + lift * (depth * sin(angle))
                pos = center + reach * (spread * rng.uniform(0.82, 1.16))
                light = gain * (0.78 + 0.35 * f + 0.27 * normal.z) * rng.uniform(0.84, 1.11)
                ring.append(self.point(pos, pigment, light))
            for k, v in enumerate(ring):
                u0, u1 = origin + (k - 1) * ustep, origin + k * ustep
                v0, v1 = j * vstep, (j + 1) * vstep
                if previous:
                    self.faces.append((previous[k - 1], previous[k], v, ring[k - 1]))
                    self.uv.extend(((u0, v0), (u1, v0), (u1, v1), (u0, v1)))
                else:
                    self.faces.append((start, v, ring[k - 1]))
                    self.uv.extend(((pole, 0), (u1, v1), (u0, v1)))
                if j == rows - 1:
                    self.faces.append((ring[k - 1], v, end))
                    self.uv.extend(((u0, v1), (u1, v1), (pole, v1 + vstep)))
            previous = ring

    def bake(self):
        # Closed surfaces need no two-sided draw or opacity mask. Preserve the
        # foliage material name so moving.gdshader still handles wind and snow.
        mesh = self.output("Sea pines / crowns", 0.79).data
        mesh.materials[0].use_backface_culling = True
        mesh.uv_layers.new().data.foreach_set("uv", np.asarray(self.uv, np.float32).ravel())
        _needle_relief(mesh.materials[0])
        mesh.shade_smooth()
        # Acute notches can put the smoothed normal behind a serrated edge.
        # Keep only those individual facets sharp, without moving their tips.
        normals = np.empty((len(mesh.vertices), 3), dtype=np.float32)
        mesh.vertices.foreach_get("normal", normals.ravel())
        faces = np.empty((len(mesh.polygons), 3), dtype=np.float32)
        mesh.polygons.foreach_get("normal", faces.ravel())
        indices = np.empty(len(mesh.loops), dtype=np.int32)
        mesh.loops.foreach_get("vertex_index", indices)
        starts = np.empty(len(mesh.polygons), dtype=np.int32)
        mesh.polygons.foreach_get("loop_start", starts)
        average = np.add.reduceat(normals[indices], starts)
        for i in np.flatnonzero(np.einsum("ij,ij->i", faces, average) < 0):
            mesh.polygons[int(i)].use_smooth = False
        mesh.update()


def _spray(crown, base, end, width, depth, tint, gain, count):
    """A closed lobed crown with a raised spine, a keel and pendant branches.

    The two poles lie on either side of the centreline. Projecting the rim
    onto its own growth plane preserves the serrations and keeps UVs shared.
    """
    rng = crown.rng
    delta = end - base
    length = delta.length
    axis = delta.normalized()
    side = axis.cross(UP if abs(axis.z) < 0.94 else EAST).normalized()
    lean = rng.uniform(-0.49, 0.49)
    side = cos(lean) * side + sin(lean) * axis.cross(side)
    up = axis.cross(side)
    if up.z < 0:
        side, up = -side, -up
    center = base.lerp(end, 0.5) - up * (0.39 * depth)
    top = crown.point(center + up * depth, tint, gain * 1.03)
    low = crown.point(center - up * depth, tint, gain * 0.31)
    ring = []
    uv = []
    for j in range(count):
        branch = j % 2 == 0
        angle = tau * (j + rng.uniform(-0.17, 0.17)) / count
        radius = rng.uniform(0.94, 1.19) if branch else rng.uniform(0.51, 0.79)
        u, v = radius * cos(angle), radius * sin(angle)
        point = center + 0.5 * delta * u + side * (v * width)
        point += up * depth * rng.uniform(-0.43, 0.38)
        brightness = gain * (0.86 + 0.31 * u + 0.34 * branch) * rng.uniform(0.74, 1.22)
        if j == count // 2:
            point = base
            u, v = -1, 0
        ring.append(crown.point(point, IRON if j == count // 2 else tint, brightness))
        uv.append((v * width * 0.63, u * length * 0.31))
    for k, index in enumerate(ring):
        crown.faces.extend(((ring[k - 1], index, top), (index, ring[k - 1], low)))
        crown.uv.extend((uv[k - 1], uv[k], (0, 0), uv[k], uv[k - 1], (0, 0)))
    return center


def _fir_limb(crown, base, ray, h, fraction, extent, tint, lod, index):
    rng = crown.rng
    side = UP.cross(ray)
    length = extent * rng.uniform(0.83, 1.13)
    width = max(h * 0.043, length * rng.uniform(0.32, 0.48))
    rise = 0.73 * fraction - 0.58 + rng.uniform(-0.12, 0.13)
    tip = base + (ray + rise * UP) * length
    gain = (0.51 + 0.67 * fraction) * rng.uniform(0.77, 1.08)
    count = (8, 10, 14, 22)[lod]
    center = _spray(crown, base, tip, width, width * 0.58, tint, gain, count)
    for k in range((0, 0, 1, 3)[lod]):
        sign = -1 if (k + index) % 2 else 1
        arm = ray * length * rng.uniform(0.34, 0.61) + side * sign * width * rng.uniform(0.64, 1.65)
        arm += UP * width * rng.uniform(-1.09, 0.55)
        start = center.lerp(base, 0.12) if k == 0 else center
        _spray(crown, start, start + arm, width * 0.54, width * 0.27, tint, gain * 1.16, 8 if lod == 2 else 12)


def _fir(wood, crown, foot, h, lod):
    """Progressively rising leaders over broad pendant lower whorls."""
    rng = crown.rng
    drift = radial(rng.random() * tau) * rng.uniform(0.023, 0.095)
    bark = rng.choice(((0.146, 0.081, 0.038), (0.102, 0.072, 0.052), (0.169, 0.116, 0.076)))
    tint = rng.choice(_FIR)
    spread = rng.uniform(0.283, 0.38)

    def trunk(f):
        return foot + h * (UP * f + drift * (f + 0.17 * sin(f * 5)))

    profile = ((-0.14, 0.043), (0.04, 0.027), (0.47, 0.017), (0.96, 0.004))
    wood.sweep([(trunk(f), w * h) for f, w in profile], bark, (4, 4, 5, 8)[lod])
    phase = rng.uniform(0, tau)
    count = (13, 17, 22, 32)[lod]
    start = rng.uniform(0.16, 0.26)
    for j in range(count):
        f = start + (0.93 - start) * (j + rng.uniform(0.02, 0.75)) / count
        ray = radial(phase + j * 2.39996 + rng.uniform(-0.27, 0.27))
        length = h * spread * (1 - f) ** 0.43
        base = trunk(f)
        if lod == 3 and j < 17:
            footpoint = base + length * (0.36 * ray - 0.093 * UP)
            wood.sweep(
                ((base, 0.008 * h), (footpoint, 0.0049 * h), (base + length * (0.71 * ray - 0.12 * UP), 0.023)), bark, 3
            )
        _fir_limb(crown, base, ray, h, f, length, tint, lod, j)
    # Split the crown leader into an uneven upright whorl.
    top = trunk(0.81)
    for j in range(2 if lod < 2 else 4):
        direction = radial(phase + j * 2.39)
        end = trunk(1.021 - 0.034 * j) + direction * (h * (0.019 + 0.016 * j))
        _spray(crown, top, end, 0.062 * h, 0.041 * h, tint, 0.97, 8 if lod < 2 else 12)


def _thicket(wood, crown, foot, h, lod):
    rng = crown.rng
    tint = rng.choice(_LAUREL)
    fork = foot + h * (0.21 * UP + radial(rng.random() * tau) * 0.065)
    wood.sweep(((foot - UP * h * 0.19, h * 0.05), (fork, h * 0.031)), IRON, 5)
    for j in range(5):
        d = radial(j * 2.4 + rng.random())
        p = fork + h * (d * rng.uniform(0.14, 0.34) + UP * rng.uniform(0.12, 0.56))
        wood.sweep(((fork, 0.016 * h), (p, 0.007 * h)), IRON, 3)
        size = rng.uniform(0.18, 0.27) * h
        start = p.lerp(fork, 0.49)
        tip = p + size * (0.74 * d + 1.33 * UP)
        center = _spray(crown, start, tip, size * 0.83, size * 0.6, tint, 0.91, 12 if lod == 1 else 18)
        for k in range(2 if lod == 1 else 3):
            direction = radial(k * 2.41 + 0.72 * j)
            tip = center + size * (direction * rng.uniform(1.02, 1.77) + UP * rng.uniform(-0.72, 1.3))
            _spray(crown, center, tip, size * 0.51, size * 0.32, tint, rng.uniform(0.84, 1.15), 8 if lod == 1 else 10)


def _plantable(p, h):
    # Leave sightlines through the two springs and the front of the glasshouse.
    if p is None or p.z < 0.48 or hypot(p.x, p.y) < 76.5 + 0.46 * h:
        return False
    if 40 < p.x < 75 and 48 < p.y < 84:
        return False
    if p.y < 107 and (-54 < p.x < -32 or 26 < p.x < 42):
        return False
    return not (-75 < p.x < -20 and 102 < p.y < 127 and p.z + h > 23.0)


def _groves(wood, crown, rng, surfaces):
    # Preserve the seven principal cedars of the original composition. Heights
    # and ground coordinates are measured from their bole profiles in metres.
    cedars = [
        (103.9552, -14.5254, 28.4617),
        (79.843, 65.7209, 26.4201),
        (92.5746, 35.7302, 31.429),
        (-93.4122, 0.3259, 28.5815),
        (81.9569, 41.4402, 26.3223),
        (-101.3509, -16.8915, 23.5147),
        (-65.3397, 63.3269, 25.2302),
    ]
    sites = []
    stands = []
    for tree, distance, spread, limit, height in zip(
        surfaces, (91, 112, 143), (14, 8, 16), (93, 81, 83), (15, 12, 7), strict=True
    ):
        placed = 0
        for i in range(1800):
            angle = rng.uniform(-1.77, 1.77)
            radius = distance + rng.uniform(-spread, spread)
            point = Vector((sin(angle) * radius, cos(angle) * radius, 95))
            pos, normal, _, _ = tree.ray_cast(point, -UP, 100)
            if pos is None or normal.z < 0.32:
                continue
            # Crests are staggered in height. Large cedars belong on the wings.
            large = distance == 91 and abs(angle) > 0.59 and i % 5 == 0
            h = rng.uniform(17, 32) if large else height * rng.uniform(0.29, 1.19)
            if abs(angle) < 0.20:
                h *= 0.54
            if not _plantable(pos, h) or any((p - pos).length < 0.143 * (k + h) for p, k in sites):
                continue
            sites.append((pos, h))
            lod = 2 if distance == 91 else 1 if distance == 112 else 0
            broad = not large and distance < 140 and rng.random() < 0.38
            stands.append((pos, h * 0.68 if broad else min(h, 17), lod, broad))
            placed += 1
            if placed == limit:
                break
        if placed == 0:
            raise ValueError("Missing a forest elevation band")
    for x, y, height in cedars:
        foot, _, _, _ = surfaces[0].ray_cast(Vector((x, y, 95)), -UP, 100)
        i = min((i for i, (_, _, lod, _) in enumerate(stands) if lod == 2), key=lambda i: (stands[i][0] - foot).length)
        stands[i] = foot, height, 3, False
    for location, h, lod, broad in stands:
        p = location
        # Keep the trunk and pendant boughs behind the upper spring pool.
        if 28 < p.x < 41 and 106 < p.y < 111:
            p, _, _, _ = surfaces[1].ray_cast(Vector((p.x, 115, 95)), -UP, 100)
            if p is None:
                raise ValueError("Missing planting shelf behind the spring")
        if broad:
            _thicket(wood, crown, p, h, lod)
        else:
            _fir(wood, crown, p, h, lod)


def _outcrops(rock, crown, rng, shore):
    discarded = _Canopy()
    discarded.rng = crown.rng
    for _ in range(680):
        ray = radial(rng.uniform(-0.22, 3.46))
        sample = ray * rng.uniform(79, 103)
        p, normal, _, _ = shore.ray_cast(sample + UP * 30, -UP, 34)
        if p is None or p.z > 6.0 or p.z < -0.62:
            continue
        size = rng.uniform(0.24, 1.54)
        # Consume the same random sequence at excluded sites, so moving a stair
        # never replants the rest of the lake. Only the keep-out samples are discarded.
        blocked = (
            (44 < p.x < 51 and 64 < p.y < 73) or (58 < p.x < 74 and 65 < p.y < 80) or (44 < p.x < 62 and 70 < p.y < 80)
        )
        batch, foliage = (discarded, discarded) if blocked else (rock, crown)
        _clinker(
            batch, rng, p - UP * size * 0.21, UP.cross(ray), ray, size, 0.71 * size, rng.uniform(0.41, 0.83) * size
        )
        if normal.z > 0.46 and p.z > 0.17:
            for j in range(2):
                foot = p - UP * 0.14 * size
                tip = p + size * (0.78 * UP + ray * (j - 0.5))
                foliage.shoot(
                    foot,
                    tip,
                    UP.cross(ray) * size * 0.45,
                    size * 0.38,
                    UP * size * 0.19,
                    rng.choice(_FIR),
                    1,
                    4,
                    2,
                    woody=True,
                )


class _Glasshouse:
    """One cast-iron conservatory on the original plinth, dimensions in metres."""

    brass = (0.61, 0.336, 0.112)
    iron = (0.091, 0.069, 0.052)
    bronze = (0.354, 0.187, 0.074)
    limestone = (0.49, 0.374, 0.247)
    ochre = (0.244, 0.153, 0.093)
    glass_color = (0.055, 0.12, 0.16)

    def __init__(self, crown):
        self.panes = Geometry()
        self.frame = Geometry()
        self.base = Geometry()
        self.lamps = Geometry()
        self.rng = Random(1848)
        self.crown = crown

    def pane(self, a, b, c, d, brightness=1):
        tint = brightness * self.rng.uniform(0.905, 1.095)
        self.panes.faces.append(
            tuple(
                self.panes.point(p, self.glass_color, tint * gain)
                for p, gain in zip((a, b, c, d), (0.82, 0.82, 1.08, 1.08), strict=True)
            )
        )

    def bead(self, path, width, tint):
        # Continuous triangular moulding. Each normal points away from the glass.
        prev = None
        for p, side, normal in path:
            row = [
                self.frame.point(p + width * delta, tint, gain)
                for delta, gain in ((side, 0.74), (normal * 1.28, 1.15), (-side, 0.88))
            ]
            if prev:
                for i in range(3):
                    self.frame.faces.append((prev[i - 1], prev[i], row[i], row[i - 1]))
            prev = row

    def fern(self, foot, outward, height):
        side = UP.cross(outward)
        color = self.rng.choice(_LAUREL[:3])
        # Each tuft grows from within the sill. The regular bilateral lobes
        # alternate on an arching rachis and share the same wind material.
        foot -= UP * 0.095
        for angle in (-0.91, -0.46, 0.04, 0.5, 0.96):
            length = height * self.rng.uniform(0.54, 1.0)
            axis = length * (side * sin(angle) + UP * cos(angle))
            lean = self.rng.uniform(-0.15, 0.15)
            tip = foot + axis * 0.91 + outward * lean
            width = (side * cos(angle) - UP * sin(angle)) * min(0.16, 0.12 * length)
            bend = UP * (0.12 * length) + outward * 0.106
            self.crown.shoot(foot, tip, width, 0.081, bend, color, 1.76, 4, 2, woody=True)
            for k in range(4):
                t = 0.31 + 0.151 * k
                p = foot.lerp(tip, t) + bend * (4 * t * (1 - t))
                end = p + axis * 0.172 + width * ((-1 if k % 2 else 1) * 1.97)
                self.crown.shoot(p, end, width * 0.69, 0.066, outward * 0.054, color, 2.07, 3, 1)

    def lantern(self, p):
        self.frame.sweep([(p + z * UP, r) for z, r in ((-0.42, 0.07), (-0.27, 0.205), (-0.22, 0.19))], self.bronze)
        self.lamps.sweep(((p - UP * 0.23, 0.147), (p + UP * 0.22, 0.191)), (1, 0.68, 0.29))
        self.frame.sweep([(p + z * UP, r) for z, r in ((0.21, 0.25), (0.37, 0.095), (0.46, 0.047))], self.brass)

    def palm(self, foot, outward, height):
        """Tapered, jointed petioles carrying pairs of solid curved pinnae."""
        side = UP.cross(outward)
        top = foot + UP * height
        self.crown.sweep(
            ((foot - 0.13 * UP, 0.113), (foot + UP * height * 0.55 + side * 0.078, 0.076), (top, 0.064)), self.ochre, 6
        )
        for i in range(7):
            lean = (i - 3) / 3
            reach = side * (1.71 * lean) + outward * self.rng.uniform(-0.31, 0.27)
            high = 0.95 - abs(lean) * 0.28 + 0.13 * sin(i * 1.68 + foot.x)
            leaf = self.rng.choice(_LAUREL[:3])
            path = [(top - UP * 0.045, 0.047)]
            for j in range(8):
                t = (j + 1) / 8
                rise = high * (t * (1.81 - t * (0.68 + 0.41 * abs(lean)))) - 0.83 * t * t * abs(lean)
                p = top + t * reach + UP * rise + side * (0.117 * sin(t * 3.13 + i))
                path.append((p, 0.046 - 0.032 * t))
                for sign in (-1, 1):
                    length = (0.13 + 0.36 * sin(t * 3.13)) * self.rng.uniform(0.8, 1.15)
                    tip = p + length * (side * sign * 0.53 - UP * (0.56 + 0.38 * abs(lean)) + outward * 0.31)
                    self.crown.shoot(
                        p, tip, outward * (0.17 * length), 0.11 * length, UP * (0.14 * length), leaf, 1.75, 3, 1
                    )
            self.crown.sweep(path, leaf, 3)

    def rotunda(self):
        origin = Vector((66, 73, 0))
        n = 36
        rays = [radial(i * tau / n) for i in range(n + 1)]

        def ring(z, r, width, color):
            self.bead(((origin + r * d + z * UP, UP, d) for d in rays), width, color)

        def drum(batch, profile, tint, steps=n):
            batch.sweep([(origin + z * UP, r) for z, r in profile], tint, steps)

        drum(
            self.base,
            (
                (-1.5, 6.83),
                (2.92, 6.79),
                (3.07, 6.94),
                (3.32, 6.94),
                (3.53, 6.7),
                (4.31, 6.7),
                (4.48, 6.96),
                (4.69, 6.96),
            ),
            self.limestone,
        )
        ring(3.63, 6.7, 0.073, self.iron)
        ring(4.73, 6.89, 0.094, self.brass)
        # Glass sits back from the colonnade, with a planted sill in the reveal.
        profile = [(4.67, 5.72), (7.89, 5.72), (10.53, 5.72), (10.58, 6.71), (11.72, 6.71)]
        profile += [(11.72 + 6.93 * sin(j * 0.154), 6.71 * cos(j * 0.154)) for j in range(1, 10)]
        for k, ((z, r), (h, s)) in enumerate(itertools.pairwise(profile)):
            low = origin + z * UP
            high = origin + h * UP
            for d, e in itertools.pairwise(rays):
                self.pane(
                    low + r * d, low + r * e, high + s * e, high + s * d, 0.52 if k < 3 else 0.89 + 0.046 * (k - 3)
                )
            if k >= 4:
                ring(z, r, 0.065 if k == 4 else 0.034, self.bronze if k % 3 else self.brass)
        for z, r, w, color in (
            (7.89, 6.62, 0.065, self.iron),
            (10.54, 6.75, 0.14, self.bronze),
            (10.77, 6.75, 0.064, self.brass),
            (11.64, 6.8, 0.112, self.iron),
        ):
            ring(z, r, w, color)
        for j, d in enumerate(rays[:-1]):
            side = d.cross(UP)
            p = origin + 6.62 * d
            self.bead(
                (
                    (origin + r * d + z * UP, side, cos(k * 0.154) * d + sin(k * 0.154) * UP)
                    for k, (z, r) in enumerate(profile[4:])
                ),
                0.052 if j % 2 else 0.09,
                self.brass if not j % 2 else self.bronze,
            )
            if j % 2:
                self.frame.rail(p + UP * 4.65, p + UP * 11.76, 0.046, self.iron)
                foot = origin + 6.08 * d + UP * 4.68
                self.fern(foot, d, self.rng.uniform(1.8, 4.32))
                if j in (21, 25, 29, 33):
                    self.palm(foot + side * 0.29, d, 3.83 if j == 25 else 2.93)
                continue
            self.frame.sweep(
                [
                    (p + z * UP, r)
                    for z, r in (
                        (4.66, 0.207),
                        (5.09, 0.193),
                        (5.26, 0.109),
                        (10.01, 0.094),
                        (10.36, 0.215),
                        (10.61, 0.215),
                        (10.74, 0.082),
                        (11.76, 0.082),
                    )
                ],
                self.bronze,
                6,
            )
            for sign in (-1, 1):
                self.frame.rail(p + UP * 9.72, p + UP * 10.54 + side * (sign * 0.81), 0.047, self.brass)
            # A row of elliptical iron lights between sill and dome.
            between = radial((j + 1) * tau / n)
            axis = UP.cross(between)
            center = origin + 6.78 * between + UP * 11.19
            self.bead(
                (
                    (center + 0.98 * cos(a) * axis + 0.409 * sin(a) * UP, between, cos(a) * axis + sin(a) * UP)
                    for a in (k * tau / 12 for k in range(13))
                ),
                0.046,
                self.brass,
            )
            if j % 6 == 2:
                hook = p + UP * 9.11 - d * 0.47
                self.lantern(hook)
                self.frame.rail(hook + UP * 0.4, hook + UP * 1.52, 0.029, self.iron)
        drum(self.frame, ((18.44, 1.43), (18.62, 1.52), (18.73, 1.22)), self.bronze, 18)
        for d, e in itertools.pairwise(rays[::3]):
            a, b = origin + d * 1.12, origin + e * 1.12
            self.pane(a + UP * 18.72, b + UP * 18.72, b + UP * 19.72, a + UP * 19.72)
            self.frame.rail(a + UP * 18.66, a + UP * 19.76, 0.073, self.brass)
        drum(self.frame, ((19.67, 1.37), (19.8, 1.34), (19.99, 0.81), (20.36, 0.29), (20.72, 0.092)), self.bronze, 18)
        drum(self.frame, ((20.58, 0.094), (20.77, 0.26), (20.93, 0.167), (21.64, 0.019)), self.brass, 10)

    def arcade(self):
        front = Vector((0, -1, 0))
        left = Vector((45, 75, 8.35))
        roof = [cos(j * tau / 24) * front + sin(j * tau / 24) * UP for j in range(13)]
        span = 15.94
        steps = 14
        # A curved barrel on a stepped plinth joins the west side of the palm dome.
        for z, w, h, color in (
            (0.79, 6.51, 4.58, self.ochre),
            (2.98, 6.83, 0.29, self.limestone),
            (3.36, 6.49, 0.5, self.ochre),
            (3.66, 6.73, 0.23, self.limestone),
        ):
            _box(self.base, (45 + 0.5 * span, 75, z), (span + 0.32, w, h), color)
        for i in range(steps + 1):
            p = left + EAST * (span * i / steps)
            q = p + EAST * (span / steps)
            self.bead(
                ((p + d * 3.1, -EAST, d) for d in roof), 0.057 if i % 2 else 0.097, self.bronze if i % 2 else self.brass
            )
            if i < steps:
                for d, e in itertools.pairwise(roof):
                    self.pane(p + d * 3.1, q + d * 3.1, q + e * 3.1, p + e * 3.1)
            for sign in (-1, 1):
                face = sign * front
                top = p + 3.11 * face
                self.frame.rail(top - 4.64 * UP, top + 0.06 * UP, 0.057 if i % 2 else 0.105, self.bronze)
                if i < steps:
                    a, b = (p, q) if sign == 1 else (q, p)
                    a, b = a + face * 2.35, b + face * 2.35
                    for z, h in ((-4.65, -2.14), (-2.14, 0)):
                        self.pane(a + UP * z, b + UP * z, b + UP * h, a + UP * h, 0.61)
                if sign == 1 and 4 <= i < steps and i % 3:
                    foot = top - 0.42 * face - 4.59 * UP
                    self.fern(foot, face, self.rng.uniform(1.23, 3.67))
                    if i in (5, 10):
                        self.palm(foot + 0.37 * EAST, face, 2.4 if i == 5 else 3.11)
        for j, d in enumerate(roof):
            a = left + 3.1 * d
            self.frame.rail(
                a, a + EAST * span, 0.145 if j in (0, 6, 12) else 0.036, self.brass if j % 6 == 0 else self.iron
            )
        for sign in (-1, 1):
            face = sign * front
            for z, w, h in ((6.21, 0.095, 0.107), (8.18, 0.34, 0.22), (8.4, 0.37, 0.089)):
                _box(
                    self.frame,
                    (45 + span * 0.5, 75 - sign * 3.11, z),
                    (span + 0.16, w, h),
                    self.brass if z > 8.3 else self.bronze,
                )
            # Window returns and soffit close the cavity above the foliage.
            a, b = left + face * 2.35, left + face * 3.1
            _box(self.frame, ((a + b) * 0.5 + EAST * span * 0.5), (span, 0.76, 0.08), self.iron)
        # West fanlight, with a circular boss and radial glazing bars.
        for a, b in itertools.pairwise(roof):
            self.pane(left + b * 0.33, left + a * 0.33, left + a * 3.1, left + b * 3.1)
            self.frame.rail(left + a * 0.26, left + a * 3.1, 0.037, self.brass)
        self.frame.sweep(
            ((left + 0.04 * EAST, 0.41), (left - 0.16 * EAST, 0.34), (left - 0.23 * EAST, 0.16)), self.brass, 12
        )
        for i in range(7):
            a = left + front * (i / 3 - 1) * 3.1
            self.frame.rail(a, a - 4.61 * UP, 0.056, self.bronze)
            if i < 6:
                b = a + front * (3.1 / 3)
                for z, h in ((-4.65, -2.14), (-2.14, 0)):
                    self.pane(a + z * UP, b + z * UP, b + h * UP, a + h * UP, 0.73)
        for z in (0, -2.14):
            self.frame.rail(left + front * 3.19 + z * UP, left - front * 3.19 + z * UP, 0.097, self.brass)

    def portico(self):
        front = Vector((0, -1, 0))
        center = Vector((47.5, 71.34, 6.32))
        for sign in (-1, 1):
            foot = center + sign * 1.35 * EAST
            self.base.sweep(
                [
                    (foot + UP * z, w)
                    for z, w in ((-2.95, 0.29), (-2.42, 0.29), (-2.3, 0.22), (-0.2, 0.175), (-0.09, 0.28), (0, 0.28))
                ],
                self.limestone,
                8,
            )
            self.frame.rail(foot - 1.11 * UP, foot - 1.11 * UP + front * 0.41, 0.052, self.bronze)
            self.lantern(foot - 1.11 * UP + front * 0.41)
            a = center + sign * 0.56 * EAST
            self.pane(a - 0.56 * EAST - 2.94 * UP, a + 0.56 * EAST - 2.94 * UP, a + 0.56 * EAST, a - 0.56 * EAST, 0.49)
            _box(self.frame, a - 2.54 * UP, (1.13, 0.142, 0.81), self.bronze)
            _box(self.frame, a - 2.53 * UP + front * 0.091, (0.89, 0.084, 0.54), self.iron)
            self.frame.rail(
                a - sign * 0.397 * EAST + front * 0.112 - 1.93 * UP,
                a - sign * 0.397 * EAST + front * 0.112 - 1.37 * UP,
                0.046,
                self.brass,
            )
        for x in (-1.12, -0.56, 0, 0.56, 1.12):
            _box(self.frame, center + EAST * x - 1.29 * UP, (0.076, 0.126, 2.58), self.bronze)
        for z in (0, -0.83, -2.16):
            _box(self.frame, center + z * UP, (2.57, 0.155, 0.094), self.brass)
        arch = [EAST * cos(j * tau / 28) + UP * sin(j * tau / 28) for j in range(15)]
        for r, w, color in ((1.37, 0.17, self.bronze), (1.15, 0.053, self.brass), (0.54, 0.04, self.brass)):
            self.bead(((center + d * r, front, d) for d in arch), w, color)
        for j, (d, e) in enumerate(itertools.pairwise(arch)):
            self.pane(center + 0.081 * e, center + 0.081 * d, center + 1.38 * d, center + 1.38 * e, 0.91)
            if j % 2 == 0:
                self.frame.rail(center, center + 1.19 * d, 0.038, self.brass)
            self.pane(
                center + e * 1.38, center + d * 1.38, center + d * 1.38 - front * 1.02, center + e * 1.38 - front * 1.02
            )
        self.frame.rail(center - front * 0.046, center + front * 0.151, 0.19, self.brass)
        for j in range(14):
            h = 3.59 - 0.259 * j
            _box(
                self.base,
                (47.5, 71.46 - j * 0.405, h / 2 - 0.23),
                (4.66, 0.421, h + 0.46),
                self.limestone if j % 2 else (0.413, 0.314, 0.208),
            )
        for sign in (-1, 1):
            p = Vector((47.5 + sign * 2.23, 71.23, 3.51))
            q = p + 13 * (0.405 * front - 0.259 * UP)
            for k in range(14):
                foot = p.lerp(q, k / 13)
                self.frame.rail(foot - UP * 0.06, foot + UP * 1.06, 0.072 if k % 4 == 0 else 0.035, self.iron)
            for z in (0.31, 1.03):
                self.frame.rail(p + UP * z, q + UP * z, 0.062, self.brass)
            self.lantern(q + UP * 1.39)

    def build(self):
        self.rotunda()
        self.arcade()
        self.portico()
        counts = [len(g.faces) for g in (self.panes, self.frame, self.base, self.lamps)]
        for batch in (self.frame, self.base, self.lamps):
            offset = len(self.panes.vertices)
            self.panes.vertices.extend(batch.vertices)
            self.panes.colors.extend(batch.colors)
            self.panes.faces.extend(tuple(offset + i for i in f) for f in batch.faces)
        obj = self.panes.output("Palm House glass", 0.145, 0.31)
        mesh = obj.data
        mesh.name = "Palm House / conservatory"
        # The glTF exporter inverts V. Godot sees each pane from sill (0) to lintel (1).
        uv = np.zeros((len(mesh.loops), 2), dtype=np.float32)
        uv[: 4 * counts[0]] = np.tile(((0, 1), (1, 1), (1, 0), (0, 0)), (counts[0], 1))
        mesh.uv_layers.new().data.foreach_set("uv", uv.ravel())
        for name, rough, metal in (("Palm House bronze", 0.30, 0.68), ("Palm House stone", 0.77, 0)):
            material = mesh.materials[0].copy()
            material.name = name
            shader = material.node_tree.nodes["Principled BSDF"]
            shader.inputs["Roughness"].default_value = rough
            shader.inputs["Metallic"].default_value = metal
            mesh.materials.append(material)
        mesh.materials.append(bpy.data.materials["Solstice"])
        mesh.polygons.foreach_set("material_index", np.repeat(np.arange(4, dtype=np.int32), counts))
        mesh.update()
        # The importer is still walking its original object list. Keep the node alive.
        bpy.data.objects["Grove / glasshouse"].data = mesh
        bpy.data.objects.remove(obj, do_unlink=True)


def _forest_pbr(obj, *, bark=False):
    """Use the packed cliff scan for new ledges and a fluted relief tile for wood."""
    mesh = obj.data
    mesh.shade_smooth()
    layer = mesh.uv_layers.new()
    for face in mesh.polygons:
        k = max(range(3), key=lambda i: abs(face.normal[i]))
        for loop in face.loop_indices:
            p = mesh.vertices[mesh.loops[loop].vertex_index].co
            uv = (p[(k + 1) % 3], p[(k + 2) % 3])
            if bark and k != 2:
                uv = (p[1 - k], p.z)
            layer.data[loop].uv = (uv[0] * 0.56, uv[1] * 0.34)
    if not bark:
        mesh.materials[0] = bpy.data.materials["Mineral"]
        return
    from surfaces import _field, _image

    rng = np.random.default_rng(221)
    height = _field(rng, 47, 6) + 0.47 * _field(rng, 151, 24) + 0.24 * _field(rng, 212, 116)
    axes = [np.roll(height, 1, axis) - np.roll(height, -1, axis) for axis in (1, 0)]
    normal = np.stack([*axes, np.ones_like(height)], axis=-1)
    texture = 0.5 + 0.5 * normal / np.linalg.norm(normal, axis=2, keepdims=True)
    tree = mesh.materials[0].node_tree
    image = tree.nodes.new("ShaderNodeTexImage")
    image.image = _image("Cedar bark relief", texture)
    image.location = (-680, -280)
    bump = tree.nodes.new("ShaderNodeNormalMap")
    bump.location = (-380, -280)
    tree.links.new(image.outputs["Color"], bump.inputs["Color"])
    tree.links.new(bump.outputs["Normal"], tree.nodes["Principled BSDF"].inputs["Normal"])


def forest(shore, wall):
    """Baked ground, solid limbs and closed crowns with kinematic wind at the tips."""
    rng = Random(14357)
    wood, crown, rock = Geometry(), _Canopy(), Geometry()
    graph = bpy.context.evaluated_depsgraph_get()
    surfaces = [
        BVHTree.FromObject(obj, graph) for obj in (shore, wall, bpy.data.objects["Ravine / headwaters / ridgeline"])
    ]
    _groves(wood, crown, rng, surfaces)
    _outcrops(rock, crown, rng, surfaces[0])
    _Glasshouse(crown).build()
    rock.colors = [(r * 0.25, g * 0.30, b * 0.21, 1) for r, g, b, _ in rock.colors]
    _forest_pbr(wood.output("Grove / bark", 0.94), bark=True)
    _forest_pbr(rock.output("Grove / tufa ledges", 0.83))
    crown.bake()
