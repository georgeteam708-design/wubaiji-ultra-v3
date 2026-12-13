"""Recess the pass behind the crossing and scatter wave-cut ledges along the inner reef."""

from __future__ import annotations

from itertools import pairwise
from math import atan2, cos, sin, tau
from random import Random

import bpy
import numpy as np
from aether import _projection
from estuary import UP, Geometry, radial
from mathutils import Vector


def _positions(mesh):
    xyz = np.empty((len(mesh.vertices), 3), np.float32)
    mesh.vertices.foreach_get("co", xyz.ravel())
    return xyz


def _seat_western_flake(mesh):
    """Seat the projecting shale flake on the west scarp after the erosion pass."""
    xyz = _positions(mesh)
    # Select by the contact point, not vertex order. Never move the parent outcrop.
    seed = (-125.607, 38.475, 19.733)
    attached = np.linalg.norm(xyz - seed, axis=1) < 0.02
    if not attached.any():
        return
    edges = np.empty((len(mesh.edges), 2), np.int32)
    mesh.edges.foreach_get("vertices", edges.ravel())
    a, b = edges.T
    while attached.sum() <= 64:
        boundary = attached[a] ^ attached[b]
        if not boundary.any():
            xyz[attached] += (0.38, -0.05, -0.23)
            mesh.vertices.foreach_set("co", xyz.ravel())
            mesh.update()
            return
        attached[edges[boundary]] = True


def _pass(mesh):
    """Keep the original rock topology, UV islands and shared watershed seam."""
    xyz = _positions(mesh)
    x, y, z = xyz.T
    r = np.hypot(x, y)
    angle = np.arctan2(x, y + 42)
    # Cut a saddle behind the deck. Apply the same vertical falloff on both adjoining meshes.
    saddle = np.exp(-(((angle - 0.145) / 0.182) ** 4))
    z -= np.maximum(z, 0) * saddle * (0.46 + 0.08 * np.sin(angle * 31))
    # Broken crests on either flank, with corries that turn across the face of the range.
    mask = np.exp(-(((r - 406) / 78) ** 2)) * np.clip((r - 190) / 65, 0, 1)
    trend = angle + 0.00052 * (r - 406) + 0.011 * np.sin(r * 0.053)
    left = np.maximum(0, 1 - np.abs(trend + 0.074) / 0.107)
    right = np.maximum(0, 1 - np.abs(trend - 0.338) / 0.14)
    flutes = np.abs(np.sin(trend * 84 + 0.58 * np.cos(170 * trend)))
    z += mask * (left * 35 + right * 27) * (1 - 0.42 * flutes)
    mesh.vertices.foreach_set("co", xyz.ravel())
    mesh.update()


def _sites(mesh):
    # Take the inner edge of the actual sculpted stacks instead of placing stones on a fixed arc.
    xyz = _positions(mesh)
    waterline = xyz[np.abs(xyz[:, 2]) < 0.42]
    points = {}
    for x, y, _ in waterline:
        key = round(atan2(x, y) * 55)
        p = Vector((x, y, 0))
        if key not in points or p.length_squared < points[key].length_squared:
            points[key] = p
    return list(points.values())


def _ledge(rock, rng, root, along, size):
    """Fractured slabs have a submerged heel and an inclined, salt-bleached upper face."""
    across = UP.cross(along) * rng.uniform(0.39, 0.81)
    height = rng.uniform(0.32, 0.88) * size
    tint = rng.choice(((0.54, 0.42, 0.32), (0.46, 0.434, 0.393), (0.44, 0.34, 0.27)))
    sides = rng.randrange(9, 13)
    rim = []
    for i in range(sides):
        a = tau * (i + rng.uniform(-0.21, 0.21)) / sides
        rim.append((along * cos(a) + across * sin(a)) * rng.uniform(0.81, 1.14))
    rings = []
    for level, scale, shade in ((-1, 0.86, 0.31), (0.07, 1, 0.53), (0.73, 0.86, 0.86), (0.92, 0.63, 1.18)):
        row = []
        for d in rim:
            z = height * (level + 0.21 * d.dot(along) + rng.uniform(-0.08, 0.08))
            p = root + d * size * scale + UP * z
            row.append(rock.point(p, tint, shade * rng.uniform(0.86, 1.11)))
        rings.append(row)
    for lo, hi in pairwise(rings):
        for i in range(sides):
            rock.faces.append((lo[i - 1], lo[i], hi[i], hi[i - 1]))
    for ring, level, shade in ((rings[0][::-1], -1.1, 0.32), (rings[-1], 1, 1.21)):
        hub = rock.point(root + UP * (height * level), tint, shade)
        for i in range(sides):
            rock.faces.append((ring[i - 1], ring[i], hub))


def build_landscape():
    _seat_western_flake(bpy.data.objects["Estuary / fault scarps"].data)
    for obj in bpy.context.scene.objects:
        if obj.name.endswith((" / ridgeline", " / watershed")):
            _pass(obj.data)
    rng = Random(8634)
    sites = _sites(bpy.data.objects["Estuary / intertidal stacks"].data)
    rng.shuffle(sites)
    rock = Geometry()
    chosen = []
    for site in sites:
        if any((other - site).length < 4.8 for other in chosen):
            continue
        chosen.append(site)
        sea = -site.normalized()
        along = radial(rng.uniform(-0.62, 0.42))
        width = rng.uniform(0.92, 2.08)
        for j in range(7):
            size = width * (1 - j * 0.13)
            root = site + sea * width * (0.53 + 0.22 * j) + along * rng.uniform(-1, 1) * width
            if root.length > 76 + 1.3 * size:
                _ledge(rock, rng, root, along, size)
        if len(chosen) == 28:
            break
    obj = rock.output("Estuary / storm ledges")
    obj.data.materials[0] = bpy.data.materials["Mineral"]
    obj.data.shade_smooth()
    _projection(obj.data, 4.1)
