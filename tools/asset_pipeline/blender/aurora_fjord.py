"""Build the polar fjord as an independent Blender master and packed runtime mesh."""

from __future__ import annotations

import argparse
import sys
from itertools import pairwise
from math import atan2, cos, pi, radians, sin, tau
from pathlib import Path
from random import Random

import bmesh
import bpy
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[2]))

from aether import _projection
from aurora_roofs import station_roofs
from aurora_shore import add_foreshore
from aurora_strata import refine_terrain
from build import LAYOUTS, export, studio
from estuary import UP, Geometry, radial
from geology import finish_rock
from surfaces import _nodes
from world_profiles import DRIFT_ICE

GNEISS = (0.112, 0.145, 0.192)
STONE = (0.48, 0.58, 0.64)
BRONZE = (0.51, 0.253, 0.091)
SLATE = (0.046, 0.089, 0.127)
ICE = (0.182, 0.423, 0.63)
SNOW = (0.69, 0.87, 0.96)
LOW = Vector((56, 107, 14.5)).freeze()
HIGH = Vector((80, 83, 26.5)).freeze()


def _backslopes(obj):
    """Pay for the roof and shore detail on distant slopes, locking the shared divide."""
    basin = not obj.name.endswith("watershed")
    boundary = set()
    if basin:
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            boundary = {v.index for v in bm.verts if v.is_boundary}
        finally:
            bm.free()
    group = obj.vertex_groups.new(name="Beyond the divide")
    far = []
    protected = set()
    for v in obj.data.vertices:
        interior = v.index not in boundary if basin else v.co.xy.length > 184
        if interior:
            far.append(v.index)
        else:
            protected.add(tuple(v.co))
    group.add(far, 1.0, "REPLACE")
    modifier = obj.modifiers.new(name="Far rock", type="DECIMATE")
    modifier.vertex_group = group.name
    modifier.ratio = 0.72 if obj.name.endswith("snowfields") else 0.50 if basin else 0.30
    with bpy.context.temp_override(active_object=obj, object=obj):
        bpy.ops.object.modifier_apply(modifier=modifier.name)
    obj.vertex_groups.remove(obj.vertex_groups["Beyond the divide"])
    if protected.difference(tuple(v.co) for v in obj.data.vertices):
        raise RuntimeError("The two slopes no longer share the same ridge")


def _station_moraine(mesh):
    """Weld split normals before erosion only on the back wall of the two stations."""

    def sector(v, margin=0):
        return radians(21 - margin) < atan2(v.co.x, v.co.y) < radians(61 + margin)

    def relax(bm, rounds):
        inner = [v for v in bm.verts if v.co.z > 1.4 and sector(v) and not v.is_boundary]
        for _ in range(rounds):
            bmesh.ops.smooth_vert(bm, verts=inner, factor=0.51, use_axis_x=True, use_axis_y=True, use_axis_z=True)

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.remove_doubles(bm, verts=[v for v in bm.verts if sector(v, 4)], dist=0.00002)
        relax(bm, 3)
        active = [e for e in bm.edges if all(sector(v) and v.co.z > 1.3 for v in e.verts)]
        bmesh.ops.subdivide_edges(bm, edges=active, cuts=2, use_grid_fill=True)
        relax(bm, 3)
        bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 3])
        for e in bm.edges:
            if all(sector(v, 2) for v in e.verts):
                e.smooth = True
        for face in bm.faces:
            if all(sector(v, 2) for v in face.verts):
                face.smooth = True
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    if mesh.has_custom_normals:
        values = [
            (0, 0, 0) if radians(19) < atan2(p.x, p.y) < radians(63) else tuple(loop.normal)
            for loop in mesh.loops
            for p in (mesh.vertices[loop.vertex_index].co,)
        ]
        mesh.normals_split_custom_set(values)


def _exposure(mesh, glacier, moraine):
    """Dipping joints cut the shore, narrow blue crevasses cut the glacier front."""
    vertices = np.empty((len(mesh.vertices), 3), np.float32)
    normals = np.empty_like(vertices)
    mesh.vertices.foreach_get("co", vertices.ravel())
    mesh.vertices.foreach_get("normal", normals.ravel())
    x, y, z = vertices.T
    strength = np.clip(z / 3, 0, 1) * np.clip((np.hypot(x, y) - 77) / 4, 0, 1)
    if moraine:
        spread = np.abs(np.arctan2(x, y) - radians(41))
        strength *= 1 - 0.76 * np.clip((radians(21) - spread) / radians(4), 0, 1)
    seam = 0.78 * x - 0.39 * y + z * 0.18 + 0.8 * np.sin(0.2 * x + 0.3 * y)
    cuts = np.exp(-9 * np.sin(seam) ** 2) * strength
    ripple = 0.52 * np.sin(x * 0.52 + y * 0.29 - z * 0.31) + 0.36 * np.sin(seam * 0.41)
    offset = strength * ripple - cuts * (0.91 if glacier else 0.63)
    vertices += normals * offset[:, None]
    # Keep the rock below the station's floor, including the rear snow shelf.
    for site, radius in ((HIGH, 5.8), (LOW, 7.4)):
        distance = np.hypot(x - site.x, y - site.y)
        z -= np.maximum(0, z - site.z + 0.28) * np.clip(1 + (radius - distance) / 3, 0, 1)
    mesh.vertices.foreach_set("co", vertices.ravel())
    mesh.update()
    mesh.vertices.foreach_get("normal", normals.ravel())
    color = mesh.color_attributes.active_color
    rgba = np.empty((len(color.data), 4), np.float32)
    color.data.foreach_get("color", rgba.ravel())
    slope = np.clip((normals[:, 2] - 0.29) * 2.1, 0, 1)
    snow = slope * np.clip((z + ripple * 3 - (2 if glacier else 12)) / 7, 0, 1)
    if color.domain == "CORNER":
        indices = np.empty(len(mesh.loops), np.int32)
        mesh.loops.foreach_get("vertex_index", indices)
        cuts, snow = cuts[indices], snow[indices]
    rgb = rgba[:, :3]
    rgb *= 1 - cuts[:, None] * (0.64, 0.41, 0.25)
    rgb += (SNOW - rgb) * (0.63 * snow[:, None])
    color.data.foreach_set("color", rgba.ravel())


def _icefall(ice, cliff, rng):
    # Each root straddles the actual eroded surface, including on the overhang.
    surface = BVHTree.FromObject(cliff, bpy.context.evaluated_depsgraph_get())
    for bearing, height, count, length in ((-63, 37, 14, 5), (-58, 33, 21, 9), (-54, 32, 16, 4), (-51, 23, 7, 3)):
        for i in range(count):
            t = (i + rng.random()) / count - 0.5
            direction = radial(radians(90 - bearing - t * count * 0.21))
            hit, _, _, _ = surface.ray_cast((0, 0, height + sin(8 * t) * 0.5), direction, 94)
            if hit is None:
                continue
            radius = rng.uniform(0.19, 0.46)
            h = length * (1 - abs(t)) * rng.uniform(0.41, 1.03)
            lip = hit - direction * (0.47 + radius)
            ice.sweep(
                (
                    (lip - UP * h, 0.018),
                    (lip - UP * h * 0.51, radius * 0.44),
                    (lip - UP * h * 0.21, radius * 0.72),
                    (hit - direction * 0.45, radius * 1.58),
                    (hit + direction * 0.32 + UP * 0.43, radius * 1.25),
                ),
                tuple(c * rng.uniform(0.8, 1.15) for c in ICE),
                8,
            )


def _floes(ice, rng):
    for bearing, radius, size in DRIFT_ICE:
        for i in range(8):
            p = radial(pi / 2 - bearing + rng.uniform(-0.095, 0.095)) * (radius + rng.uniform(-3, 3))
            scale = size * rng.uniform(0.13, 0.34) * (1 if i % 3 else 0.51)
            h = max(0.24, scale * rng.uniform(0.23, 0.94))
            count = rng.randint(7, 13)
            tilt = radial(rng.random() * tau)
            ribs = [radial((j + rng.uniform(0, 0.47)) * tau / count) * rng.uniform(0.67, 1.0) for j in range(count)]
            rings = []
            for z, width, paint in ((-0.68, 1, SLATE), (0.16, 0.93, ICE), (0.84, 0.8, ICE), (1, 0.63, SNOW)):
                ring = []
                for d in ribs:
                    height = z * h * (1 + d.dot(tilt) * 0.59)
                    ring.append(ice.point(p + scale * (d * width + tilt * z * 0.19) + UP * height, paint))
                rings.append(ring)
            for a, b in pairwise(rings):
                ice.faces.extend((a[k - 1], a[k], b[k], b[k - 1]) for k in range(count))
            ice.faces.extend((tuple(reversed(rings[0])), tuple(rings[-1])))


def _turn(g, base, profile, color, sides=48):
    g.sweep([(base + UP * h, r) for h, r in profile], color, sides)


def _block(batch, p, direction, depth, width, height, color):
    side = UP.cross(direction)
    corners = [(direction * x * depth + side * y * width) * 0.5 for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
    a, b = ([batch.point(p + c + UP * z, color) for c in corners] for z in (0, height))
    batch.faces.extend((tuple(reversed(a)), tuple(b)))
    batch.faces.extend((a[i - 1], a[i], b[i], b[i - 1]) for i in range(4))


def _stairs(stone, metal):
    # One continuous arched flight on a battered masonry cheek, with a lower service door.
    def corner(i):
        return radial(radians(-155 + 70 * i / 30))

    rail = []
    for i in range(30):
        d = corner(i + 0.5)
        h = -5.12 + 0.18 * i
        p = LOW + UP * h + d * 8.07
        _block(stone, p - UP * 0.25, d, 2.64, 0.418, 0.25, (0.426, 0.411, 0.37) if i % 3 else (0.506, 0.49, 0.468))
        # The radial width overlaps the retaining wall and the steps to either side.
        _block(stone, p - UP * 6.52, d, 2.25, 0.40, 6.35, (0.16, 0.173, 0.187))
        if i % 3 == 0 or i == 29:
            q = p + d * 1.17
            metal.rail(q - UP * 0.11, q + UP * 0.99, 0.07, SLATE)
            rail.append(q)
    for a, b in pairwise(rail):
        for h in (0.49, 0.97):
            metal.rail(a + UP * h, b + UP * h, 0.052, BRONZE)
    front = corner(0)
    p = LOW + front * 7.51 - UP * 5.12
    _block(stone, p - UP * 5.9, front, 3.26, 2.3, 5.88, GNEISS)
    _block(stone, p - UP * 0.21, front, 3.56, 2.49, 0.21, STONE)
    axis = radial(radians(-162))
    sill = LOW + axis * 7.02 - UP * 5.06
    _block(metal, sill, axis, 0.29, 1.42, 2.38, SLATE)
    _block(stone, sill + UP * 2.29, axis, 0.72, 2.05, 0.23, STONE)
    _block(metal, sill + axis * 0.16 + UP * 1.68, axis, 0.08, 1.08, 0.4, (0.013, 0.026, 0.039))
    _block(metal, sill + axis * 0.18 + UP * 0.12, axis, 0.07, 0.055, 1.52, BRONZE)
    _block(metal, sill + axis * 0.23 + UP * 0.98, axis, 0.09, 0.41, 0.081, BRONZE)
    for sign in (-1, 1):
        _block(stone, sill + UP.cross(axis) * sign * 0.81, axis, 0.43, 0.22, 2.36, STONE)


def _gallery(stone, metal, glass, site, radius, count):
    low = site == LOW
    foot = (
        (-site.z - 1, radius + 0.74),
        (-5.57, radius - 0.24),
        (-3.52, radius - 0.39),
        (-3.38, radius - 0.26),
        (-3.17, radius - 0.26),
        (-3.11, radius - 0.5),
        (-1.14, radius - 0.55),
        (-0.96, radius - 0.46),
        (-0.73, radius - 0.28),
        (-0.45, radius - 0.27),
        (-0.19, radius + 0.04),
    )
    toe = len(stone.vertices)
    _turn(stone, site, foot, GNEISS)
    for idx in range(toe, len(stone.vertices)):
        p = stone.vertices[idx]
        # Weathering is strongest beneath the projecting eaves and at the spray line.
        run = 0.13 * sin(p.x * 2.3 + p.y * 1.97) + 0.06 * cos(p.x * 4.05)
        gain = (0.84 + run) * max(0.36, min(1, p.z / 6.0, 0.45 + 0.52 * (site.z - p.z)))
        stone.colors[idx] = (*(c * gain for c in GNEISS), 1)
    _turn(stone, site, ((-0.24, radius + 0.08), (-0.12, radius + 0.22), (0.18, radius + 0.22), (0.32, radius)), STONE)
    _turn(metal, site, ((-0.5, radius - 0.14), (-0.39, radius - 0.13), (-0.34, radius - 0.21)), SLATE)
    wall = radius - 1.49
    _turn(
        stone,
        site,
        (
            (0.28, wall + 0.16),
            (0.74, wall + 0.16),
            (0.89, wall - 0.11),
            (2.86, wall - 0.11),
            (3, wall + 0.25),
            (3.37, wall + 0.28),
        ),
        (0.25, 0.255, 0.248),
    )
    _turn(metal, site, ((3.23, wall + 0.58), (3.4, wall + 0.63), (3.58, wall + 0.33)), SLATE)
    offset = -2.24
    for i in range(count):
        angle = offset + tau * i / count
        d = radial(angle)
        side = UP.cross(d)
        window = site + d * (wall - 0.015)
        half = side * wall * sin(pi / count) * (0.72 if low else 0.60)
        a, b = window - half, window + half
        lintel = 2.75 if low else 2.38
        if (i + 1) % 5:
            pane = glass if i in ((0, 1, 5, 7, 8, 13, 16) if low else (0, 3, 4, 6, 10, 13)) else metal
            paint = (0.29, 0.183, 0.095) if pane == glass else (0.021, 0.062, 0.076)
            pane.faces.append(
                tuple(pane.point(q + UP * z, paint) for q, z in ((a, 0.93), (b, 0.93), (b, lintel), (a, lintel)))
            )
            for z in (0.92, lintel - 0.41, lintel):
                metal.rail(a + UP * z, b + UP * z, 0.067, BRONZE)
            for p in (a, b, window):
                metal.rail(p + UP * 0.9, p + UP * lintel, 0.059, SLATE)
            _block(stone, window + UP * 0.757, d, 0.45, half.length * 2 + 0.28, 0.176, STONE)
            _block(metal, window + UP * (lintel - 0.04), d, 0.43, half.length * 2 + 0.24, 0.12, SLATE)
        buttress = radial(angle + pi / count)
        _block(stone, site + buttress * (wall + 0.027) + UP * 0.3, buttress, 0.47, 0.44, 2.98, STONE)
        _block(stone, site + buttress * (wall + 0.116) + UP * 2.68, buttress, 0.62, 0.64, 0.4, GNEISS)
        if not low or not -2.92 < angle < -1.29:
            _block(
                stone, site + buttress * (radius - 0.59) - UP * 2.15, buttress, 0.71, 0.43, 2.04, (0.325, 0.329, 0.32)
            )
        post = site + d * (radius - 0.13)
        end = site + radial(angle + tau / count) * (radius - 0.13)
        metal.rail(post + UP * 0.27, post + UP * 1.39, 0.064, SLATE)
        if not low or not -1.65 < angle < -1.3:
            for z in (0.85, 1.37):
                metal.rail(post + UP * z, end + UP * z, 0.055, BRONZE)


def _turret(stone, axis):
    # A clipped square, so each face has a real flat wall behind the dial.
    side = UP.cross(axis)
    corners = ((1, 0.74), (0.74, 1), (-0.74, 1), (-1, 0.74), (-1, -0.74), (-0.74, -1), (0.74, -1), (1, -0.74))
    rows = []
    for z, r, tone in (
        (3.4, 3.25, 0.54),
        (3.82, 3.25, 0.69),
        (4.08, 2.98, 0.95),
        (4.46, 2.98, 0.84),
        (4.59, 3.09, 0.62),
        (4.78, 2.91, 0.72),
        (9.14, 2.91, 0.93),
        (9.32, 3.09, 0.68),
        (9.55, 3.22, 0.97),
        (9.67, 3.22, 0.7),
    ):
        rows.append([stone.point(HIGH + UP * z + (axis * x + side * y) * r, STONE, tone) for x, y in corners])
    for row, top in pairwise(rows):
        stone.faces.extend((row[k - 1], row[k], top[k], top[k - 1]) for k in range(8))
    for cap in (rows[0][::-1], rows[-1]):
        stone.faces.extend((cap[0], a, b) for a, b in pairwise(cap[1:]))


def _clock(stone, metal, glass):
    _turret(stone, radial(-2.23))
    for i in range(4):
        d = radial(-2.23 + i * pi / 2)
        side = UP.cross(d)
        center = HIGH + UP * 6.92 + d * 3.14
        for sign in (-1, 1):
            _block(stone, center + side * sign * 2.05 - d * 0.24 - UP * 2.32, d, 0.36, 0.31, 4.66, GNEISS)
            _block(stone, center + side * sign * 2.05 - d * 0.19 + UP * 1.93, d, 0.53, 0.5, 0.37, STONE)
        metal.sweep(
            [(center + d * z, r) for z, r in ((-0.43, 2.16), (-0.22, 2.11), (-0.07, 2.04), (0.04, 2.04))], SLATE, 48
        )
        metal.sweep(((center + d * 0.03, 1.94), (center + d * 0.1, 1.92)), BRONZE, 48)
        glass.sweep(((center + d * 0.07, 1.73), (center + d * 0.12, 1.73)), (0.94, 0.785, 0.536), 48)
        hub = center + d * 0.18
        for j in range(12):
            ray = UP * cos(j * tau / 12) + side * sin(j * tau / 12)
            mark = hub - d * 0.031
            metal.rail(
                mark + ray * (1.09 if not j % 3 else 1.27), mark + ray * 1.61, 0.114 if not j % 3 else 0.08, SLATE
            )
        metal.rail(hub, hub + UP * 0.49 - side * 0.79, 0.131, SLATE)
        metal.rail(hub, hub + UP * 0.8 + side * 0.93, 0.096, SLATE)
        metal.sweep(((hub - d * 0.07, 0.185), (hub + d * 0.135, 0.158)), BRONZE, 12)


def _finish_landmarks(stone, metal, glass):
    masonry = stone.output("Promenade limestone")
    _projection(masonry.data, 3.35)
    _nodes(masonry.data.materials[0], False)
    bronze = metal.output("Bronze gallery", 0.46, 0.67)
    lights = glass.output("Causeway lanterns", 0.29)
    for obj, label in ((masonry, "stonework"), (bronze, "meridian observatory"), (lights, "illuminated dials")):
        obj.name = obj.data.name = "Sidereal clock / " + label
        obj.data.shade_smooth()
        obj.data.set_sharp_from_angle(angle=radians(38))
    shader = lights.data.materials[0].node_tree.nodes.get("Principled BSDF")
    shader.inputs["Emission Color"].default_value = (1, 0.565, 0.242, 1)
    shader.inputs["Emission Strength"].default_value = 0.91


def _batch_slopes(target, source):
    """Keep each region editable but only submit one surface per matching shader and map."""
    a, b = (bpy.data.objects["Boreal / " + name] for name in (target, source))
    if b.data.materials[0] != a.data.materials[0] or len(b.data.materials) != 1:
        raise ValueError(f"Unexpected cliff material on {b.name}")
    group = b.vertex_groups.new(name=source)
    group.add(list(range(len(b.data.vertices))), 1.0, "REPLACE")
    with bpy.context.temp_override(active_object=a, selected_editable_objects=[a, b]):
        if "FINISHED" not in bpy.ops.object.join():
            raise RuntimeError(f"Could not join {source} to {target}")


def build(output):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.gltf(filepath=str(LAYOUTS / "aurora.glb")):
        raise RuntimeError("Cannot read aurora layout")
    for obj in list(bpy.context.scene.objects):
        if obj.name.endswith(("observatory", "station", "hanging ice", "drift ice")):
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if not mesh.users:
                bpy.data.meshes.remove(mesh)
            continue
        finish_rock(obj)
        if obj.name.endswith(("watershed", "ridgeline", "snowfields")):
            _backslopes(obj)
        if obj.name.endswith(("sea cliffs", "glacier", "moraine", "snowfields")):
            moraine = obj.name.endswith("moraine")
            if moraine:
                _station_moraine(obj.data)
            _exposure(obj.data, obj.name.endswith("glacier"), moraine)
    refine_terrain()
    bpy.context.view_layer.update()
    ice, stone, metal, glass = Geometry(), Geometry(), Geometry(), Geometry()
    rng = Random(1203)
    _icefall(ice, bpy.data.objects["Boreal / sea cliffs"], rng)
    _floes(ice, rng)
    mesh = ice.output("Boreal / fractured ice", 0.32).data
    mesh.shade_smooth()
    mesh.set_sharp_from_angle(angle=radians(42))
    _gallery(stone, metal, glass, LOW, 7.3, 19)
    _gallery(stone, metal, glass, HIGH, 5.7, 14)
    _stairs(stone, metal)
    station_roofs(LOW, HIGH, metal, glass)
    _clock(stone, metal, glass)
    _finish_landmarks(stone, metal, glass)
    bpy.context.view_layer.update()
    add_foreshore(LOW, HIGH)
    _batch_slopes("sea cliffs", "moraine")
    _batch_slopes("tidewater glacier", "snowfields")
    bpy.context.view_layer.update()
    export(output / "aurora.glb")
    studio(output / "aurora.blend", False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1 :])
    output = args.out.resolve()
    root = LAYOUTS.parent.parent
    if any(output.is_relative_to(root / name) for name in ("assets", "game")):
        parser.error("Choose an isolated build directory")
    output.mkdir(parents=True, exist_ok=True)
    build(output)


if __name__ == "__main__":
    main()
