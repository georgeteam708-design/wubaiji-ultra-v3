"""Procedural ocean basin and cloud tops, sampled in 3D to avoid UV seams.

The Bahamas' tidal channels and the Jovian jets are references for the physical
forms only. No sampled maps, baked illustrations, or external assets are used.
"""

from __future__ import annotations

from math import cos, radians, sin

import numpy as np

from tools.orbit_mesh import Field, Point, Terrain, fbm, mix, smooth


def _vortex(p: Point, lon: float, lat: float, radius: float, turns: float, stretch: float = 1.0) -> tuple[Point, Field]:
    """Rotate a footprint in its own tangent frame. The opposite hemisphere stays fixed."""
    x, y, z = p
    a, b = radians(lon), radians(lat)
    sa, ca, sb, cb = sin(a), cos(a), sin(b), cos(b)
    meridian = x * sa + z * ca
    east = x * ca - z * sa
    north = (y * cb - meridian * sb) * stretch
    depth = 1 - (y * sb + meridian * cb)
    r2 = (east * east + north * north + depth * depth) / (radius * radius)
    theta = turns * (1 - smooth(0, 1, r2)) / (1 + 4 * r2)
    c, s = np.cos(theta) - 1, np.sin(theta)
    dx, dy = east * c - north * s, (east * s + north * c) / stretch
    return (x + ca * dx - sa * sb * dy, y + cb * dy, z - sa * dx - ca * sb * dy), r2


def _basins(p: Point) -> tuple[Point, Field, Field, Field]:
    """Warp the low-frequency plates before adding eroded ridges and skerries."""
    x, y, z = p
    a = fbm(p, 3.6, 710, 5, 0.49)
    b = fbm(p, 3.9, 712, 5, 0.49)
    q = x + 0.17 * a, y + 0.13 * b, z + 0.10 * (b - a)
    plates = fbm(q, 2.15, 713, 7, 0.50)
    shelves = fbm(q, 6.8, 715, 6, 0.52)
    rock = fbm(q, 22, 716, 4, 0.52)
    crags = 1 - np.minimum(1, np.abs(fbm(q, 8.6, 717, 5, 0.51)) * 1.95)
    floor = plates + 0.39 * shelves + 0.079 * rock - 0.327
    # Fracture the shelf into shoals and narrow inlets without roughening the deep water.
    inlets = fbm(p, 46, 720, 3, 0.55)
    floor += 0.069 * inlets * (1 - smooth(0, 0.19, np.abs(floor)))
    return q, floor, crags, rock


def _lagoon(q: Point, floor: Field, rock: Field) -> Field:
    """Pale shelf, fluted shoals and steep reef drop-offs over a darker abyss."""
    x, y, z = q
    currents = fbm((x, y * 1.4, z), 4.8, 718, 4)
    shoal = floor + 0.029 * rock + 0.061 * currents
    trench = mix((6, 35, 83), (7, 102, 167), smooth(-0.90, -0.13, floor + currents * 0.19))
    shelf = mix(trench, (4, 148, 172), smooth(-0.25, -0.055, shoal))
    sand = mix((5, 146, 160), (94, 220, 195), smooth(-0.084, 0.016, shoal + 0.043 * rock))
    return mix(shelf, sand, smooth(-0.112, -0.035, shoal))


def _uplands(p: Point, floor: Field, crags: Field, rock: Field) -> tuple[Field, Field]:
    _, y, _ = p
    ridge = crags**2.5
    inland = smooth(0.002, 0.38, floor)
    elevation = inland * (0.024 + 0.044 * ridge + 0.012 * rock) + 0.009 * smooth(0, 0.15, floor)
    climate = fbm(p, 4.1, 719, 5, 0.46)
    dryness = 0.31 + 0.41 * np.cos((np.abs(y) - 0.40) * 9.0) + climate + 0.23 * rock
    grass = mix((54, 113, 65), (169, 165, 84), smooth(-0.22, 0.67, dryness))
    desert = mix((177, 112, 60), (248, 218, 154), 0.43 + 0.39 * climate + 0.65 * rock + 0.17 * crags)
    hills = mix(grass, desert, smooth(0.41, 0.82, dryness))
    stone = mix((98, 80, 67), (207, 182, 145), 0.24 + 0.54 * crags + 0.72 * rock)
    hills = mix(hills, stone, smooth(0.025, 0.063, elevation))
    snow = smooth(0.062, 0.081, elevation + 0.041 * np.abs(y) ** 5)
    hills = mix(hills, (238, 239, 228), snow)
    return mix((236, 207, 143), hills, smooth(0, 0.038, floor)), elevation


def _cirrus(p: Point) -> tuple[Field, Field]:
    x, y, z = p
    drift = fbm(p, 9, 724, 4)
    wind, _ = _vortex((x + 0.06 * drift, y - 0.045 * drift, z), -5, 53, 0.30, 3.1)
    wind, _ = _vortex(wind, -112, -24, 0.46, -3.3)
    x, y, z = wind
    shear = fbm(wind, 5.1, 723, 4, 0.49)
    flow = x * 0.70 + 0.14 * shear, y * 2.7 + 0.30 * shear, z * 0.73 - 0.13 * shear
    vapour = fbm(flow, 5.2, 725, 5, 0.54)
    billows = fbm(p, 33, 726, 4, 0.53)
    thin = smooth(0.13, 0.55, vapour + 0.20 * billows)
    cover = smooth(0.36, 0.58, vapour + 0.36 * billows)
    cumulus = smooth(0.18, 0.55, billows) * smooth(-0.12, 0.19, vapour)
    # A broad falloff under the convective cores keeps the shadow softer than the cloud.
    shadow = fbm((flow[0] - 0.013, flow[1] + 0.021, flow[2]), 5.2, 725, 3, 0.48)
    return 0.37 * thin + 0.39 * cover + 0.20 * cumulus, smooth(0.19, 0.54, shadow)


def tide(p: Point) -> Terrain:
    # Frame the equatorial strait from +Z, leaving the dry continental shelf to the east.
    x, y, z = p
    angle = radians(30)
    p = x * cos(angle) - z * sin(angle), y, x * sin(angle) + z * cos(angle)
    q, floor, crags, rock = _basins(p)
    shore = smooth(-0.011, 0.012, floor)
    uplands, elevation = _uplands(p, floor, crags, rock)
    surface = mix(_lagoon(q, floor, rock), uplands, shore)
    cover, shadow = _cirrus(p)
    cover *= 1 - 0.39 * smooth(-0.1, 0.2, floor)
    surface *= (1 - 0.20 * shadow)[..., None]
    rgb = mix(surface, (250, 251, 248), cover)
    height = elevation + 0.00036 * rock * (1 - shore) + 0.008 * cover
    gloss = (0.91 - 0.83 * shore) * (1 - cover)
    return Terrain(rgb, height, gloss)


# Centres in degrees, zonal and meridional shear expressed in the local frame.
_STORMS = (
    (-17, 17, 0.53, 6.5, 1.25),
    (34, -23, 0.31, -2.5, 1.35),
    (40, 43, 0.29, 3.1, 1.26),
    (-52, 48, 0.32, 2.7, 1.38),
    (-75, -28, 0.42, -3.9, 1.54),
    (101, 17, 0.35, 4.5, 1.6),
    (157, -11, 0.48, -4.8, 1.51),
    (-143, 32, 0.39, 3.2, 1.31),
    (-166, -45, 0.32, -3.5, 1.47),
)


def _jets(p: Point) -> tuple[Point, Field, Field]:
    """Deform the zonal flow around a train of oppositely rotating storms."""
    x, y, z = p
    a = fbm(p, 5.9, 750, 5, 0.515)
    b = fbm(p, 5.2, 751, 5, 0.515)
    wind = x + 0.052 * a, y + 0.049 * b, z + 0.041 * (a - b)
    eye = np.zeros_like(x)
    wall = np.zeros_like(x)
    for lon, lat, radius, turns, stretch in _STORMS:
        wind, r2 = _vortex(wind, lon, lat, radius, turns, stretch)
        eye += (1 - smooth(0.008, 0.080, r2)) * (1.0 if turns > 0 else -1.0)
        wall += smooth(0.035, 0.092, r2) * (1 - smooth(0.092, 0.18, r2))
    x, y, z = wind
    jet = 0.10 * np.sin(20 * y) + 0.061 * np.sin(39 * y + 0.7) + 0.18 * a
    c, s = np.cos(jet), np.sin(jet)
    return (c * x - s * z, y + 0.019 * a, s * x + c * z), eye, wall


def cloud(p: Point) -> Terrain:
    """A high albedo world with several decks of wind-sheared, convective clouds."""
    wind, eye, wall = _jets(p)
    x, y, z = wind
    flow = x, y * 3.2, z
    fronts = fbm(flow, 3.6, 754, 6, 0.50)
    wisps = fbm(flow, 10.4, 755, 4, 0.51)
    cells = fbm(p, 42, 756, 3, 0.54)
    eddies = fbm(p, 13.5, 757, 5, 0.52)
    # Thin advection filaments wind around the eyes in the sheared frame.
    ribbons = fbm((x, y * 7.1, z), 5.6, 758, 4, 0.46)
    bands = 0.27 * np.cos(17 * y - 0.54) + 0.14 * np.cos(35 * y + 1.77) + 0.65 * fronts + 0.24 * eddies
    low = mix((20, 57, 114), (102, 176, 208), smooth(-0.69, 0.18, bands + 0.39 * wisps))
    ashes = mix((98, 93, 121), (244, 190, 139), smooth(-0.51, 0.41, bands + 0.52 * wisps))
    haze = smooth(0.23, 1.55, np.sin(y * 11.4) + fronts * 0.98 + 0.86 * eye + 0.54 * eddies)
    deep = mix(low, ashes, haze)
    vapour = bands + 0.44 * wisps + 0.19 * cells + 0.39 * wall - 0.39 * eye + 0.28 * eddies + 0.28 * ribbons
    deck = smooth(-0.29, 0.46, vapour)
    high = mix((174, 190, 216), (255, 250, 240), smooth(-0.27, 0.63, vapour + 0.35 * cells + 0.22 * ribbons))
    surface = mix(deep, high, deck)
    height = 0.034 * deck + 0.006 * wisps + 0.003 * cells + 0.007 * wall
    gloss = 0.17 - 0.13 * deck
    return Terrain(surface, height, gloss)
