"""Branch-borne London plane clusters for the quay, in Blender metres.

Spiral terminal growth is an opaque, closed folded lamina with different
upper and lower veins. Stem and leaf colours remain in the two shared batches.
"""

from __future__ import annotations

from math import cos, sin

from mathutils import Vector

_BARK = (0.072, 0.048, 0.028)
_GREEN = ((0.052, 0.109, 0.024), (0.073, 0.136, 0.031), (0.035, 0.082, 0.021))


def _blade(mesh, stem, direction, side, length, paint):
    # The vein runs above the shoulders. The lower rib encloses a real volume
    # that shades differently from below, including under a grazing sun.
    long = direction * length
    mid = stem + long * 0.47
    axis = direction.cross(side).normalized()
    if axis.z < 0:
        side, axis = -side, -axis
    normal = axis * length
    span = side * (0.39 * length)
    loop = (
        mesh.point(stem, paint, 0.54),
        mesh.point(mid - span, paint, 1.13),
        mesh.point(stem + long - normal * 0.16, paint, 1.32),
        mesh.point(mid + span + normal * 0.05, paint, 0.93),
    )
    vein = mesh.point(mid + normal * 0.155, paint, 1.04)
    underside = mesh.point(mid - normal * 0.095, paint, 0.69)
    for i in range(4):
        mesh.faces.append((loop[i - 1], loop[i], vein))
        mesh.faces.append((loop[i], loop[i - 1], underside))


def crown_shoots(quay, center, size, *, count=11, tint=None):
    rng = quay.spray_rng
    phase = rng.random() * 6.283185307
    vertical = Vector((0, 0, 1))
    for i in range(count):
        angle = phase + i * 2.39996323
        radial = Vector((cos(angle), sin(angle), 0))
        side = vertical.cross(radial)
        rise = (i / (count - 1) - 0.4) * 1.78 + rng.uniform(-0.095, 0.095)
        branch = (radial + vertical * rise).normalized()
        tip = center + branch * size * rng.uniform(0.85, 1.07)
        root = center.lerp(tip, 0.38)
        quay.shell.sweep(((root, size * 0.021), (tip, size * 0.007)), _BARK, 3)
        color = tint or rng.choice(_GREEN)
        for j, tilt in enumerate((0.84, -0.71, 0.42, -0.29, 0.05)):
            bud = root.lerp(tip, 0.51 + 0.12 * j)
            direction = (branch + tilt * side + vertical * rng.uniform(-0.42, 0.46)).normalized()
            across = (side - direction * direction.dot(side)).normalized()
            _blade(quay.leaves, bud, direction, across, size * rng.uniform(0.195, 0.395), color)
