"""Metric UVs and folded coastal strata, baked once before the ice attachment pass."""

from __future__ import annotations

from itertools import pairwise

import bmesh
import bpy
import numpy as np
from world_profiles import FJORD_WEST


def _field(x, y):
    """Smooth a deterministic rock field in metres without introducing texture assets."""
    i = np.floor(x).astype(np.int32)
    j = np.floor(y).astype(np.int32)
    a = x - i
    b = y - j
    a *= a * (3 - 2 * a)
    b *= b * (3 - 2 * b)

    def sample(u, v):
        value = np.sin(42.142 * u + 76.597 * v) * 31893.323
        return 2 * (value - np.floor(value)) - 1

    lower = sample(i, j) * (1 - a) + sample(i + 1, j) * a
    upper = sample(i, j + 1) * (1 - a) + sample(i + 1, j + 1) * a
    return lower * (1 - b) + upper * b


def _west_profile():
    """A continuous cliff with a rolled crest and return down its reverse slope."""
    # The layout bends every column by the same azimuth as a function of height.
    # At the western overhang that folds adjacent triangles back over one another.
    # Keep the authored bearings in order and instead vary relief along the radius.
    t = np.linspace(-104, -39, 151)
    bearing, height = np.asarray(FJORD_WEST, dtype=float).T
    crest = np.interp(t, bearing, height)
    # Carry the shoulder beneath the hanging ice at the east end of the headland.
    crest = np.maximum(crest, np.interp(t, (-61, -53, -50, -47, -39), (23, 46, 29, 10, 1)))
    crest *= np.clip((t + 104) / 6, 0, 1)
    crest = np.convolve(np.pad(crest, 3, mode="edge"), (0.04, 0.09, 0.21, 0.32, 0.21, 0.09, 0.04), "valid")
    u = np.radians(t) * 88
    crest += np.minimum(1, crest / 13) * (4.2 * _field(u / 6, 7.5) + 1.84 * _field(u / 1.7, 3.2))
    f = np.linspace(0, 1, 57)[:, None]
    z = -1.9 + f * (crest + 1.9)
    fracture = _field(u / 9 + 0.042 * z, z / 8)
    strata = z + 0.37 * u + 1.76 * fracture
    ribs = _field((u - z * 0.31 + fracture) / 3.9, z / 10)
    ledges = np.tanh(1.65 * _field(u / 5.5, strata / 2.48))
    grain = _field(u * 0.69, strata * 0.75)
    hood = np.exp(-(((z - 33 - 2.6 * fracture) / 4.8) ** 2))
    notches = 1 - np.abs(_field((u + z * 0.12 + fracture) / 5.7, z / 9))
    radius = 87.5 + 2.53 * fracture + 1.97 * ribs + 1.12 * ledges + 0.52 * grain
    radius += 1.54 * _field(u / 19, z / 15) - 3.43 * hood + 2.5 * f**13 + 1.73 * notches**4
    # Short dipping ledges catch the run-off above the ice instead of one rounded bulge.
    runoff = z + 0.31 * (u + 89) - 0.53 * ribs
    apron = 1.28 * np.exp(-np.square((runoff - 33.8) / 0.93))
    apron += 0.85 * np.exp(-np.square((runoff - 30.6) / 1.14))
    radius -= apron * np.clip(1 - np.square((u + 89) / 15), 0, 1)
    top = radius[-1]
    back = np.array((0.08, 0.23, 0.44, 0.7, 1))[:, None]
    radius = np.vstack((radius, top + 21 * back))
    z = np.vstack((z, crest - (crest + 2) * back**1.7))
    return np.stack((radius * np.sin(np.radians(t)), radius * np.cos(np.radians(t)), z), axis=-1)


def _rebuild_west(mesh):
    # Replace only the open gneiss strip. The freestanding sea stacks use Mineral.
    slot = mesh.materials.find("Ice bounce")
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        west = {v for face in bm.faces if face.material_index == slot for v in face.verts if v.co.x < 0}
        if not west or any(face.material_index != slot for v in west for face in v.link_faces):
            raise ValueError("Expected a separate western fjord wall")
        bmesh.ops.delete(bm, geom=list(west), context="VERTS")
        rows = [[bm.verts.new(p) for p in row] for row in _west_profile()]
        for a, b in pairwise(rows):
            for i in range(1, len(a)):
                face = bm.faces.new((a[i - 1], a[i], b[i], b[i - 1]))
                face.material_index = slot
                face.smooth = True
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) == 4])
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def _soften(mesh, points, corners, strength):
    """Relax short folds without moving the waterline or the two station sockets."""
    edges = np.empty((len(mesh.edges), 2), np.int32)
    mesh.edges.foreach_get("vertices", edges.ravel())
    sources, ends = np.concatenate((edges, edges[:, ::-1])).T
    count = np.maximum(1, np.bincount(sources, minlength=len(points)))
    x, y, z = points.T
    weight = np.clip((z - 0.8) * 0.6, 0, 1) * np.clip((np.hypot(x, y) - 80) * 0.3, 0, 1)
    mineral = mesh.materials.find("Mineral")
    if mineral != -1:
        slots = np.empty(len(mesh.polygons), np.int32)
        mesh.polygons.foreach_get("material_index", slots)
        weight[x < 0] *= 0.43
        weight[corners[np.repeat(slots == mineral, 3)]] = 0
    for cx, cy in ((56, 107), (80, 83)):
        weight *= np.clip((np.hypot(x - cx, y - cy) - 8.5) * 0.25, 0, 1)
    for _ in range(2):
        for axis in points.T:
            average = np.bincount(sources, axis[ends], minlength=len(points)) / count
            axis[:] += np.clip(average - axis, -0.74, 0.74) * strength * weight
    mesh.vertices.foreach_set("co", points.ravel())
    mesh.update()


def _stretched(points, corners, uv):
    """Check the final triangle chart, including narrow triangles on distant slopes."""
    a, b, c = points[corners.reshape(-1, 3)].transpose(1, 0, 2)
    p, q = b - a, c - a
    s, t, w = uv.reshape(-1, 3, 2).transpose(1, 0, 2)
    u, v = t - s, w - s
    # Ratio + reciprocal of the UV differential's two singular values.
    metric = np.square(p[:, :, None] * v[:, None, :] - q[:, :, None] * u[:, None, :]).sum(axis=(1, 2))
    area = np.linalg.norm(np.cross(p, q), axis=1) * np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0])
    return metric >= (4 + 1 / 4) * area


def _project(mesh, points, corners, period, inclination):
    """Follow the basin on walls, using planar fallback for the cross-cutting faces."""
    x, y, z = points.T
    radius = np.hypot(x, y)
    angle = np.arctan2(x, y)
    if inclination is None:
        # The backslope extends from 165 m to 680 m. A common angular chart
        # stretches by four times there, so map the plateau in world metres.
        along, across = x, y
    else:
        along = np.median(radius) * angle
        across = z * np.cos(inclination) + radius * np.sin(inclination)
    # Bend the scan bedding at a much longer wavelength than the secondary relief
    # sampled in Godot. A single UV chart wraps the western and eastern cliffs.
    bend = 0.58 * _field(along / 7.3, across / 7.8) + 0.79 * _field(along / 16.2, across / 12)
    main = np.column_stack((along + 0.12 * across + 0.66 * bend, across - 0.12 * along + bend))
    count = np.empty(len(mesh.polygons), np.int32)
    face = np.empty((len(count), 3), np.float32)
    mesh.polygons.foreach_get("loop_total", count)
    mesh.polygons.foreach_get("normal", face.ravel())
    bearing = angle[corners[np.cumsum(count) - 1]]
    radial = np.sin(bearing) * face[:, 0] + np.cos(bearing) * face[:, 1]
    fit = face[:, 2] if inclination is None else -np.cos(inclination) * radial + np.sin(inclination) * face[:, 2]
    if not np.all(count == 3):
        raise ValueError(f"Expected triangulated terrain for UVs on {mesh.name}")
    project = np.abs(fit) <= 0.4
    uv = main[corners]
    mineral = mesh.materials.find("Mineral")
    if mineral != -1:
        # Preserve existing box charts on the small talus instead of splitting
        # an island at each facet. Their layout tile is 0.56 * 15.5 metres.
        original = np.empty((len(corners), 2), np.float32)
        mesh.uv_layers.active.data.foreach_get("uv", original.ravel())
        slot = np.empty(len(count), np.int32)
        mesh.polygons.foreach_get("material_index", slot)
        project[slot == mineral] = False
        keep = np.repeat(slot == mineral, count)
        uv[keep] = original[keep] * 8.68
    project |= _stretched(points, corners, uv)
    axis = np.repeat(np.where(project, np.abs(face).argmax(axis=1), 3), count)
    for projection, pair in enumerate(((y, z), (-x, z), (x, y))):
        mask = axis == projection
        uv[mask] = np.column_stack(pair)[corners[mask]]
    mesh.uv_layers.active.data.foreach_set("uv", np.asarray(uv / period, np.float32).ravel())


def _repair_tangents(mesh):
    """Use the face frame on thin folds where the smoothed corner has no usable tangent."""
    mesh.update()
    count = np.empty(len(mesh.polygons), np.int32)
    mesh.polygons.foreach_get("loop_total", count)
    idx = np.repeat(np.arange(len(count)), count)
    tangents = np.empty((len(mesh.loops), 3), np.float32)
    for _ in range(3):
        mesh.calc_tangents()
        mesh.loops.foreach_get("tangent", tangents.ravel())
        mesh.free_tangents()
        invalid = np.flatnonzero(np.sum(tangents**2, axis=1) < 0.99)
        if not len(invalid):
            break
        for face in np.unique(idx[invalid]):
            mesh.polygons[int(face)].use_smooth = False
        mesh.update()


def _bench(mesh, points):
    """Break up the line of the moraine overlooking the two stations without moving either footing."""
    x, y, z = points.T
    back = np.clip((np.hypot(x, y) - 111) / 7, 0, 1) * np.clip((z - 6) / 10, 0, 1)
    for cx, cy in ((56, 107), (80, 83)):
        back *= np.clip((np.hypot(x - cx, y - cy) - 14) / 5, 0, 1)
    strike = 0.79 * x - 0.61 * y
    spur = _field(strike * 0.19, z * 0.12)
    fold = np.tanh(2.7 * _field((strike - 0.31 * z) / 5, (0.27 * strike + z + spur) / 2.7))
    shelf = back * (0.87 * spur + 0.41 * fold)
    x -= 0.54 * shelf
    y -= 0.86 * shelf
    z += 1.4 * shelf
    mesh.vertices.foreach_set("co", points.ravel())
    mesh.update()


def _pigment(mesh, points, corners, kind):
    """Build metre-scale tonal variation under the existing albedo, ORM and normal maps."""
    color = mesh.color_attributes.active_color
    rgba = np.empty((len(color.data), 4), np.float32)
    color.data.foreach_get("color", rgba.ravel())
    normals = np.empty_like(points)
    mesh.vertices.foreach_get("normal", normals.ravel())
    x, y, z = points.T
    s = 0.57 * x + 0.84 * y
    fold = _field(s / 10.4, z / 12.1)
    bed = 0.33 * s + z + 1.63 * fold
    joint = _field(s / 3.8, bed / 1.67)
    veins = np.exp(-52 * (joint - 0.18) ** 2) * np.clip(fold + 0.2, 0, 1)
    crust = np.clip((normals[:, 2] + 0.19 * fold - 0.41) * 2, 0, 1)
    crust *= np.clip((z - 11 + 3 * joint) / 14, 0, 1)
    factor = 0.95 + 0.19 * fold + 0.13 * joint
    rgb = rgba[:, :3]
    if kind == "sea cliffs":
        material = np.empty(len(mesh.polygons), np.int32)
        lengths = np.empty_like(material)
        mesh.polygons.foreach_get("material_index", material)
        mesh.polygons.foreach_get("loop_total", lengths)
        west = (x[corners] < 0) & (np.repeat(material, lengths) == mesh.materials.find("Ice bounce"))
        slate = 0.86 + 0.29 * _field(s / 5.6, bed / 2.5) + 0.18 * joint
        gneiss = slate[corners, None] * (0.108, 0.143, 0.195)
        fringe = np.clip((z - 4) / 10, 0, 1) * np.clip((-x - 50) / 15, 0, 1)
        rgb += (gneiss - rgb) * fringe[corners, None] * 0.76
        rgb[west] = gneiss[west]
        rgba[west, 3] = 1
    if kind == "tidewater glacier":
        rgb *= (0.8 + 0.2 * factor[corners, None]) * (0.87, 1.02, 1.04)
    else:
        rgb *= factor[corners, None]
        rgb += veins[corners, None] * (0.092, 0.1, 0.11)
        rgb += ((0.69, 0.79, 0.86) - rgb) * crust[corners, None] * 0.33
    color.data.foreach_set("color", np.clip(rgba, 0, 1).ravel())
    mesh.update()


def refine_terrain():
    """Run immediately after the terrain pass, before casting the hanging ice roots."""
    for kind, scale, dip, strength in (
        ("sea cliffs", 6.7, 0.08, 0.37),
        ("moraine", 9.4, 0.56, 0.0),
        ("snowfields", 11.2, 0.36, 0.33),
        ("tidewater glacier", 8.9, 0.42, 0.19),
    ):
        mesh = bpy.data.objects["Boreal / " + kind].data
        if kind == "sea cliffs":
            _rebuild_west(mesh)
        points = np.empty((len(mesh.vertices), 3), np.float32)
        mesh.vertices.foreach_get("co", points.ravel())
        corners = np.empty(len(mesh.loops), np.int32)
        mesh.loops.foreach_get("vertex_index", corners)
        if strength:
            _soften(mesh, points, corners, strength)
        if kind == "moraine":
            _bench(mesh, points)
        _project(mesh, points, corners, scale, dip)
        _pigment(mesh, points, corners, kind)
        _repair_tangents(mesh)
    for name, scale, dip in (("Outer range / watershed", 34.2, None), ("Boreal / divide / ridgeline", 18.6, 0.33)):
        mesh = bpy.data.objects[name].data
        points = np.empty((len(mesh.vertices), 3), np.float32)
        corners = np.empty(len(mesh.loops), np.int32)
        mesh.vertices.foreach_get("co", points.ravel())
        mesh.loops.foreach_get("vertex_index", corners)
        _project(mesh, points, corners, scale, dip)
        _repair_tangents(mesh)
    bpy.context.view_layer.update()
