"""Bathymetry of a drowned world, sampled directly on the unit sphere."""

from __future__ import annotations

import numpy as np

from tools.orbit_mesh import Field, Point, Terrain, fbm, mix, noise, smooth


def _spreading_floor(p: Point, shift: Field, crags: Field) -> Field:
    """Twin flanks of a spreading ridge, displaced along transform faults."""
    x, y, z = p
    along = 0.76 * y - 0.64 * x + 0.07 * shift
    across = 0.64 * y + 0.76 * x - 0.14 * z + 0.23 * np.sin(5.8 * along + z)
    offset = 0.027 * np.tanh(4.3 * np.sin(34 * along + shift))
    axis = np.abs(across + 0.074 * shift + offset)
    shoulder = 1 - smooth(0.009, 0.24, axis)
    rift = 1 - smooth(0.0, 0.022, axis)
    flanks = np.exp(-8.5 * axis) * (0.024 + 0.021 * crags)
    return flanks + 0.006 * shoulder - 0.014 * rift


def depths(p: Point) -> Terrain:
    """Cut abyssal trenches, submarine canyons and volcanic arcs into the shelves."""
    x, y, z = p
    shift = fbm(p, 4.8, 806, 5)
    drift = fbm(p, 3.1, 713, 5, 0.47)
    q = x + 0.17 * drift, y - 0.14 * shift, z + 0.11 * (drift + shift)
    margin = fbm(q, 2.07, 152, 6, 0.48) + 0.21 * drift - 0.068
    knolls = fbm(q, 13.5, 102, 4, 0.55)
    crags = (1 - np.minimum(1, np.abs(knolls))) ** 3
    sediment = noise(p, 148, 605)
    slope = smooth(-0.16, 0.096, margin)
    bank = smooth(-0.004, 0.21, margin)
    shelf = 0.022 * slope + 0.019 * bank + 0.013 * smooth(0.14, 0.59, margin)
    canyon = (1 - smooth(0.0, 0.066, np.abs(shift + 0.23 * knolls))) * slope * (1 - bank)
    divide = _spreading_floor(p, shift, crags)
    plate = 0.84 * x - 0.34 * z - 0.28 * y - 0.31 * np.cos(4.6 * y + z) + 0.085 * drift + 0.023 * shift
    trench = (1 - smooth(0, 0.052, np.abs(plate))) * (0.71 + 0.29 * smooth(-0.3, 0.2, drift))
    arc = 1 - smooth(0.018, 0.15, np.abs(plate + 0.117 + 0.045 * knolls))
    height = -0.016 + 0.008 * drift + 0.005 * shift + shelf - 0.013 * canyon
    height += divide * (1 - 0.64 * bank) - 0.020 * trench + arc * (0.011 + 0.017 * crags)
    height += (knolls + 0.24 * sediment) * (0.003 + 0.009 * slope + 0.004 * arc)
    height = np.clip(height, -0.035, 0.065)

    # Light loss with depth and local mineral colour. The normals supply the
    # changing light direction as the camera moves around the planet.
    depth = height + 0.002 * sediment
    bed = mix((5, 13, 32), (14, 36, 68), smooth(-0.035, -0.011, depth))
    bed = mix(bed, (19, 65, 100), smooth(-0.016, 0.013, depth))
    bed = mix(bed, (45, 91, 119), smooth(0.002, 0.033, depth))
    limestone = mix((43, 98, 126), (128, 169, 175), 0.21 + crags * 0.38 + knolls * 0.60 + 0.26 * drift)
    bed = mix(bed, limestone, smooth(0.019, 0.057, depth))
    gloss = 0.69 - 0.43 * slope - 0.17 * arc + 0.07 * trench
    return Terrain(bed, height, gloss)
