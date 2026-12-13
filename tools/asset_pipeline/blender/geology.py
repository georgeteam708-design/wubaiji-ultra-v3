"""Blender-only erosion pass. Preserve discontinuous loop UVs and pigment across welded geometry."""

from __future__ import annotations

import bmesh
import bpy
import numpy as np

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


def finish_rock(obj):
    far = obj.name.endswith(_RANGE)
    if not (far or obj.name.endswith(_SHORE)):
        return
    mesh = obj.data
    with bpy.context.temp_override(active_object=obj, object=obj):
        if mesh.has_custom_normals:
            bpy.ops.mesh.customdata_custom_splitnormals_clear()
    _wear(mesh, far, 2 if obj.name.endswith(" / tidal arch") else 1)
    _sculpt(mesh, far)
