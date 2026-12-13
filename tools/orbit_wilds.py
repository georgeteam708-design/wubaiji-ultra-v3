"""Procedural biomes for a humid supercontinent and an active silicate world.

All fields are evaluated on the unit sphere. No texture-space neighbours, random
state or per-batch statistics are needed, even for advection and cloud shadows.
"""

from __future__ import annotations

from math import cos, radians, sin

import numpy as np

from tools.orbit_mesh import Field, Point, Terrain, fbm, mix, noise, smooth


def _folds(p: Point, freq: float, seed: int) -> Field:
    """Multifractal ridges. Later ridges erode into the flanks of older ranges."""
    ridge = np.zeros_like(p[0])
    exposure = np.ones_like(p[0])
    for level, weight in enumerate((0.47, 0.27, 0.15, 0.075, 0.035)):
        crest = np.maximum(0, 1 - 1.45 * np.abs(noise(p, freq, seed + level)))
        signal = crest * crest * exposure
        ridge += weight * signal
        exposure = np.minimum(1, 0.14 + 2.1 * signal)
        freq *= 2.09
    return ridge


def _clouds(p: Point, grain: Field) -> tuple[Field, Field]:
    """Shear a storm belt with a cyclone and offset its shadow on the surface."""
    x, y, z = p
    # Rotate in the local plane at the centre of the pressure system.
    a, b = 0.84 * x - 0.5426 * z, y + 0.15
    turn = 3.4 * np.exp(-14 * (a * a + b * b)) * smooth(0.15, 0.75, z)
    lateral = a * np.cos(turn) - b * np.sin(turn) - a
    meridian = b * np.cos(turn) + a * np.sin(turn) - b
    wind = fbm(p, 4.1, 702, 4)
    shear = 0.26 * np.sin(9 * y + wind) + 0.13 * wind
    q = x + shear + lateral * 0.84, 1.75 * (y + meridian) + 0.25 * wind, z - lateral * 0.5426
    storm = fbm(q, 5.5, 777, 6, 0.57)
    cells = fbm(p, 38, 307, 3, 0.48)
    vapor = 0.072 * np.cos(y * 9.0 + 2.6 * wind) + 0.05 * grain + 0.22 * cells
    opacity = smooth(0.13, 0.54, storm + vapor)
    shadow = smooth(0.15, 0.50, fbm((q[0] - 0.013, q[1] + 0.024, q[2]), 5.5, 777, 4, 0.57) + vapor)
    return opacity, shadow


def _coast(level: Field, wet: Field, grain: Field) -> Field:
    depth = level + wet * 0.05 + grain * 0.015
    sea = mix((9, 41, 87), (15, 82, 137), smooth(-0.44, -0.065, depth))
    sea = mix(sea, (29, 157, 178), smooth(-0.135, 0.012, depth))
    return mix(sea, (111, 202, 185), smooth(-0.042, 0.017, depth))


def forest(p: Point) -> Terrain:
    """Ocean trenches, rain shadows, glaciated divides and humid lowlands."""
    x, y, z = p
    warp = fbm(p, 4.1, 41, 4, 0.49)
    wet = fbm(p, 5.5, 980, 5, 0.45)
    grain = noise(p, 121, 257)
    gullies = fbm(p, 25.1, 811, 4, 0.58)
    q = x + 0.17 * warp, y - 0.13 * wet, z + 0.11 * (warp - wet)
    latitude = np.abs(y) + 0.078 * wet + 0.006 * grain
    ice = smooth(0.937, 0.993, latitude)
    level = fbm(q, 2.32, 119, 6, 0.48) + 0.092 + 0.12 * warp + ice * 0.18
    level += 0.052 * gullies + 0.008 * grain
    land = smooth(-0.010, 0.012, level)
    hill = smooth(0.005, 0.37, level)
    fold = _folds(q, 6.8, 510)
    massif = smooth(0.0, 0.65, 0.42 + warp + 0.2 * wet) * smooth(0, 0.16, level)
    # Break the uplands into narrow watersheds with snow confined to divides.
    crest = 1 - smooth(0, 0.13, np.abs(warp + 0.2 * wet + 0.14 * gullies))
    uplift = crest * smooth(0.04, 0.28, level)
    elevation = 0.010 * hill + (0.032 * hill + 0.049 * massif) * fold
    elevation += 0.032 * uplift + 0.008 * gullies * hill
    forest_floor = 0.76 * wet + 0.09 * grain + 0.26 * fold - 0.19 * warp + 0.26 * gullies
    jungle = mix((19, 92, 53), (113, 177, 63), smooth(-0.39, 0.48, forest_floor))
    grass = mix((128, 158, 63), (211, 174, 95), smooth(0.11, 0.51, warp - wet))
    arid = 0.24 * np.cos(13 * (latitude - 0.4)) - wet - 0.17 * warp
    plain = mix(jungle, grass, smooth(0.13, 0.55, arid))
    sand = mix((175, 151, 83), (235, 218, 161), 0.57 + warp + 0.056 * grain)
    plain = mix(sand, plain, smooth(-0.008, 0.052, level + 0.02 * wet))
    basalt = mix((58, 71, 68), (186, 173, 145), fold + 0.17 * grain + 0.41 * gullies)
    stone = smooth(0.033, 0.056, elevation + 0.009 * latitude + 0.002 * grain)
    rock = mix(plain, basalt, stone)
    snow = smooth(0.056, 0.073, elevation + 0.024 * latitude + 0.003 * grain)
    cover = mix(_coast(level, wet, grain), rock, land)
    frost = mix((135, 186, 209), (248, 251, 255), 0.59 + 0.42 * fold + grain * 0.05)
    cover = mix(cover, frost, np.maximum(ice, snow))
    cloud, shade = _clouds(p, grain)
    rgb = mix(cover * (1 - 0.31 * shade[..., None]), (246, 250, 255), 0.93 * cloud)
    height = elevation + 0.012 * ice + grain * (0.00022 + 0.0011 * land)
    gloss = (0.83 - 0.76 * land) * (1 - 0.93 * cloud) * (1 - 0.78 * ice)
    return Terrain(rgb, height, gloss)


# Vent centres in degrees, with angular radii in radians. Overlapping calderas
# produce the irregular margins of collapsed volcanic shield complexes.
_VENTS = (
    (-24, 32, 0.142),
    (-17, 34, 0.072),
    (-8, 25, 0.036),
    (-45, 21, 0.048),
    (47, 3, 0.109),
    (39, -10, 0.055),
    (28, 61, 0.067),
    (-63, -43, 0.110),
    (-91, -49, 0.069),
    (148, 25, 0.164),
    (136, 18, 0.074),
    (118, 9, 0.050),
    (98, -30, 0.073),
    (-151, -12, 0.113),
    (-163, -42, 0.068),
    (-134, 53, 0.088),
    (-129, 49, 0.049),
    (18, -64, 0.103),
)


def _vents(p: Point, relief: Field, dust: Field) -> tuple[Field, Field]:
    """Broken scarp distance and ash trails carried by eastward winds."""
    x, y, z = p
    d = np.full_like(x, 16)
    plume = np.zeros_like(x)
    for lon, lat, radius in _VENTS:
        a, b = radians(lon), radians(lat)
        radial = x * (sin(a) * cos(b)) + y * sin(b) + z * (cos(a) * cos(b))
        east = x * cos(a) - z * sin(a)
        north = y * cos(b) - (x * sin(a) + z * cos(a)) * sin(b)
        across = east * cos(3 * a) + north * sin(3 * a)
        ellipse = 2 - 2 * radial + (0.24 + 0.54 * sin(3 * b)) * across * across
        d = np.minimum(d, ellipse / (radius * radius))
        if radius < 0.1:
            continue
        drift = north - east * (0.32 * cos(a) + 0.31 * relief) + 0.041 * dust
        spread = radius * 0.40 + 0.22 * np.maximum(0, east)
        streak = (1 - smooth(0.22, 1.0, np.abs(drift / spread))) * smooth(0, radius, east)
        plume = np.maximum(plume, streak * smooth(0.83, 0.99, radial))
    rim = np.sqrt(np.maximum(0, d)) + 0.38 * relief + 0.22 * dust
    return rim, plume * smooth(-0.42, 0.41, dust + 0.32 * relief)


def ember(p: Point) -> Terrain:
    """Torn continental crust with incandescent fissures and lava-filled paterae."""
    x, y, z = p
    heave = fbm(p, 3.8, 619, 4, 0.46)
    slip = fbm(p, 6.2, 81, 4, 0.45)
    dust = fbm(p, 19, 240, 4, 0.55)
    grain = noise(p, 118, 138)
    breccia = fbm(p, 34, 1764, 3, 0.58)
    q = x + 0.17 * slip, y - 0.14 * heave, z + 0.15 * (slip + heave)
    fold = _folds(q, 7, 212)
    rim, ash_cloud = _vents(p, slip, dust)
    lake = 1 - smooth(0.75, 1.04, rim)
    scarp = np.exp(-(((rim - 1.19) * 3.9) ** 2))
    shield = (1 - smooth(1.16, 3.10, rim)) * smooth(0.75, 1.21, rim)
    # Intersect deep rifts with secondary cracks. Only recently exposed rock
    # remains incandescent, with cooler plates forming on the caldera lakes.
    rift = np.abs(fbm(q, 2.37, 809, 5, 0.43) + 0.12 * heave + 0.042 * breccia + 0.009 * grain)
    fault = np.abs(fbm(q, 6.0, 176, 5, 0.44) + 0.018 * grain)
    fresh = smooth(-0.28, 0.21, heave + 0.10 * dust)
    core = (1 - smooth(0.006, 0.055, rift)) * (0.34 + 0.66 * fresh)
    crack = (1 - smooth(0, 0.040, fault)) * smooth(0.17, 0.50, slip + 0.35 * fresh)
    margins = np.exp(-(((rim - 0.78) * 7) ** 2)) * smooth(-0.27, 0.06, dust + 0.40 * heave)
    pool = lake * (0.34 + 0.66 * smooth(-0.18, 0.34, dust + 0.22 * grain + 0.36 * breccia))
    heat = np.maximum.reduce((core, crack * 0.64, pool, margins))
    # Only persistent lava lakes are hot across a whole mesh cell. Narrow
    # fissures use colour so that their emission cannot spill onto basalt.
    glow = smooth(0.63, 0.97, pool) * (1 - 0.58 * ash_cloud)
    # Grey ash, oxidized soil and dark glassy plains share one mineral base.
    mineral = 0.25 + 0.66 * fold + 0.30 * slip - 0.24 * heave + 0.19 * grain + 0.48 * breccia
    basalt = mix((28, 22, 33), (110, 92, 105), mineral)
    ash = mix((93, 47, 43), (192, 132, 84), mineral + 0.39 * dust)
    stone = mix(basalt, ash, smooth(-0.035, 0.53, slip + heave + 0.07 * dust))
    talus = mix((66, 47, 54), (175, 153, 144), mineral)
    stone = mix(stone, talus, 0.63 * scarp + 0.33 * shield)
    aura = (1 - smooth(0.02, 0.122, rift)) * (0.17 + 0.64 * fresh)
    stone = mix(stone, (187, 42, 11), np.maximum(aura, 0.41 * lake + 0.15 * scarp))
    molten = mix((216, 36, 5), (255, 125, 12), smooth(0.17, 0.78, heat))
    molten = mix(molten, (255, 231, 133), smooth(0.70, 1.08, heat + 0.13 * grain))
    surface = mix(stone, molten, smooth(0.05, 0.51, heat))
    smoke = mix((96, 85, 92), (208, 183, 152), 0.44 + 0.53 * dust + 0.03 * grain)
    rgb = mix(surface, smoke, 0.62 * ash_cloud)
    height = (0.014 + 0.047 * fold + 0.005 * dust + 0.003 * grain + 0.008 * breccia) * (1 - 0.86 * lake)
    height += 0.031 * shield + 0.025 * scarp - 0.013 * core
    gloss = (0.09 + 0.15 * (1 - fold)) * (1 - lake) + 0.72 * lake
    return Terrain(rgb, height, gloss, glow)
