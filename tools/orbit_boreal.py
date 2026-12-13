"""An icebound ocean, wind-driven pack, compression ridges and auroral haze."""

from __future__ import annotations

import numpy as np

from tools.orbit_mesh import Field, Point, Terrain, fbm, mix, noise, smooth


def _borealis(p: Point, rgb: Field, vapor: Field) -> Field:
    """Fold a pair of diffuse luminous curtains around a tilted magnetic axis."""
    x, y, z = p
    pole = np.abs(0.94 * y - 0.21 * z - 0.27 * x)
    winds = fbm((x, y * 0.6, z), 3.8, 1517, 4)
    ribbon = pole + 0.155 * winds + 0.018 * vapor
    rays = fbm((x, y * 0.13, z), 46, 1319, 3, 0.64)
    intensity = smooth(0.58, 0.92, 0.8 - 0.4 * x + 0.27 * z + 0.63 * winds)
    # Both bands fade out before the perennial cap. Avoid a graphic stripe.
    veil = np.exp(-(((ribbon - 0.58) * 13) ** 2))
    edge = np.exp(-(((ribbon - 0.647) * 29) ** 2))
    light = (0.36 * veil + 0.56 * edge) * intensity * (0.88 + 0.31 * rays)
    return mix(rgb, (94, 255, 205), light)


def aurora(p: Point) -> Terrain:
    """Shelf ice fragments along narrow leads grading into glacial blue shallows."""
    x, y, z = p
    air = fbm(p, 3.6, 921, 6, 0.53)
    currents = fbm(p, 2.4, 831, 6, 0.56)
    grain = noise(p, 96, 765)
    q = x + 0.13 * air, y + 0.155 * currents, z - 0.084 * (air + currents)
    pressure = fbm(q, 4.4, 691, 6, 0.55)
    rubble = fbm(q, 23, 247, 4, 0.54)
    # A warped, fast-flowing boundary splits the two main continental shelves.
    latitude = np.abs(y + 0.18 * x - 0.14 * z)
    shelf = latitude - 0.49 + 0.41 * currents + 0.25 * pressure + 0.056 * rubble
    ridge = (1 - np.minimum(1, 1.75 * np.abs(pressure + 0.18 * rubble))) ** 3
    faults = np.abs(fbm(q, 8.3, 479, 5, 0.49))
    leads = (1 - smooth(0.003, 0.049, faults)) * (1 - smooth(-0.02, 0.30, shelf))
    snow = smooth(0.01, 0.25, shelf + 0.094 * air + 0.081 * rubble)
    rafting = smooth(-0.13, 0.064, shelf + 0.09 * rubble + 0.031 * grain)
    floes = np.maximum(rafting, smooth(-0.009, 0.018, shelf)) * (1 - 0.88 * leads)
    basin = mix((12, 27, 64), (35, 101, 156), smooth(-0.53, 0.11, shelf + 0.31 * pressure))
    shoal = mix((30, 122, 183), (87, 220, 248), smooth(-0.26, 0.027, shelf + 0.20 * rubble))
    surf = mix(basin, shoal, smooth(-0.30, 0.05, shelf + 0.089 * rubble))
    bergs = mix((53, 124, 170), (183, 226, 249), 0.6 + 0.4 * pressure + 0.41 * rubble + 0.12 * grain)
    plateau = mix((115, 156, 207), (248, 252, 255), 0.62 + 0.31 * ridge + 0.30 * rubble + 0.07 * grain)
    fractures = smooth(0.21, 0.56, 0.9 * air - 0.34 * currents - 0.16 * ridge + 0.16 * rubble)
    crevasses = np.exp(-((faults * 31) ** 2)) * smooth(-0.2, 0.52, air + ridge * 0.52)
    plateau = mix(plateau, (54, 88, 130), fractures * 0.77 + 0.52 * crevasses)
    ground = mix(surf, mix(bergs, plateau, snow), floes)
    # High cirrus sheared along latitude, leaving open leads visible below.
    wind = (x + 0.32 * np.sin(y * 6 + air), y * 2.9 + 0.62 * air, z - 0.23 * currents)
    vapor = fbm(wind, 4.3, 1298, 6, 0.56)
    haze = smooth(0.13, 0.61, vapor + 0.48 * air + 0.05 * grain)
    cloudy = mix(ground, (228, 245, 255), 0.56 * haze)
    rgb = _borealis(p, cloudy, vapor)
    relief = snow * (0.012 + 0.047 * ridge + 0.014 * rubble)
    height = floes * (0.009 + relief + 0.002 * grain) + 0.00035 * grain
    gloss = (0.91 - 0.55 * floes - 0.13 * snow) * (1 - 0.78 * haze)
    return Terrain(rgb, height, gloss)
