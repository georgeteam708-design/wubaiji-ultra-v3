"""Bake static sky visibility for opaque architectural surfaces, in world metres.

The fourth vertex colour component carries diffuse visibility, never sunlight
or opacity. A single BVH handles shadows between meshes without an AO texture.
"""

from __future__ import annotations

from math import cos, sin, sqrt

from mathutils import Vector
from mathutils.bvhtree import BVHTree

_RADIUS = 13.0
_BIAS = 0.024
_SAMPLES = 24


def _hemisphere():
    for index in range(_SAMPLES):
        up = (index + 0.5) / _SAMPLES
        radius = sqrt(1.0 - up * up)
        angle = 2.3999632297 * index
        yield Vector((cos(angle) * radius, sin(angle) * radius, up))


def _access(tree, samples, vertex):
    normal = vertex.normal
    point = vertex.co + normal * _BIAS
    total = blocked = 0.0
    for ray in samples:
        weight = 0.25 + 0.75 * max(0.0, normal.dot(ray))
        total += weight
        _, _, _, distance = tree.ray_cast(point, ray, _RADIUS)
        if distance is not None:
            blocked += weight * (1.0 - distance / _RADIUS) ** 2
    return max(0.19, 1.0 - blocked / total)


def bake_sky(objects, materials):
    """Accept evaluated geometry in the shared, untransformed Blender frame."""
    vertex_list, faces, receivers = [], [], []
    for obj in objects:
        if obj.type != "MESH" or obj.data.materials[0].name not in materials:
            continue
        if not obj.matrix_world.is_identity:
            raise ValueError(f"Apply transforms before baking sky visibility for {obj.name}")
        mesh = obj.data
        layer = mesh.color_attributes.active_color
        if layer is None or layer.domain != "POINT":
            raise ValueError(f"Expected a point colour on {mesh.name}")
        base = len(vertex_list)
        vertex_list.extend(vertex.co.copy() for vertex in mesh.vertices)
        faces.extend(tuple(base + i for i in polygon.vertices) for polygon in mesh.polygons)
        receivers.append((mesh, layer))
    if not receivers:
        raise ValueError("No architecture found for sky bake")
    tree = BVHTree.FromPolygons(vertex_list, faces)
    samples = tuple(_hemisphere())
    for mesh, layer in receivers:
        for vertex, color in zip(mesh.vertices, layer.data, strict=True):
            color.color[3] = _access(tree, samples, vertex)
