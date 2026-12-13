"""Directional survey marks for the user's unbuilt world, derived from its bathymetry."""

from __future__ import annotations

import numpy as np

from tools.orbit_mesh import Field, mix, smooth
from tools.orbit_surface import blur_globe


def _contours(height: Field, cos_lat: Field) -> Field:
    """Trace level sets, widening every fifth one and thinning crowded slopes."""
    density = (len(height) - 1) / 1023
    level = blur_globe(height, max(0.55, density * 4.6)) / 0.0085
    major = np.rint(level) % 5 == 0
    east = (np.roll(level, -1, axis=1) - np.roll(level, 1, axis=1)) * 0.5
    slope = np.hypot(east / np.maximum(cos_lat, 0.18), np.gradient(level, axis=0))
    distance = np.abs(level - np.rint(level)) / np.maximum(slope, 0.0001)
    width = np.maximum(0.55, density * (0.79 + 0.63 * major))
    line = np.exp(-((distance / width) ** 2))
    clearance = 1 - 0.86 * smooth(0.061, 0.24, slope * density)
    return line * (0.53 + 0.43 * major) * np.where(major, np.sqrt(clearance), clearance)


def _graticule(lat: Field, lon: Field, cos_lat: Field) -> Field:
    """Keep the engraved meridians thin as their ground spacing contracts."""
    parallel = np.abs((lat + 7.5) % 15 - 7.5)
    meridian = np.abs((lon + 15) % 30 - 15) * cos_lat
    grid = np.minimum(meridian, parallel)
    line = np.exp(-((grid / 0.245) ** 2))
    cross = (1 - smooth(0.15, 0.52, grid)) * (1 - smooth(0.92, 1.31, np.maximum(meridian, parallel)))
    equator = np.exp(-((lat / 0.26) ** 2))
    return np.maximum(line * 0.61 + 0.11 * equator, 0.96 * cross)


def _ports(height: Field) -> Field:
    """Groups of white lights along the raised shores, with a much fainter halo."""
    h, w = height.shape
    scale = h / 1024
    rng = np.random.default_rng(92172)
    x = rng.integers(0, w, 960)
    y = (np.arccos(rng.uniform(-0.94, 0.94, len(x))) * (h - 1) / np.pi).astype(int)
    use = (height[y, x] >= 0.008) & (height[y, x] < 0.030)
    x, y = x[use], y[use]
    light = np.zeros_like(height)
    np.maximum.at(light, (y, x), rng.uniform(0.63, 1.0, len(x)))
    for i in range(1, 4):
        dx, dy = np.rint(rng.normal(0, 4 * scale, (2, len(x)))).astype(int)
        np.maximum.at(light, (np.clip(y + dy, 0, h - 1), (x + dx) % w), 0.63 / i)
    core = blur_globe(light, max(0.33, scale * 1.22)) * 15
    bloom = blur_globe(light, max(0.45, scale * 4.5)) * 22
    return np.minimum(1, (core + bloom) * scale**2)


def survey(height: Field, rgb: Field) -> Field:
    """Apply the markings to one periodic surface before splitting its two UV charts."""
    h, w = height.shape
    lat = np.linspace(90, -90, h, dtype=np.float32)[:, None]
    lon = np.linspace(-90, 270, w, dtype=np.float32, endpoint=False)[None, :]
    cos_lat = np.cos(np.deg2rad(lat))
    fade = smooth(0.04, 0.20, cos_lat)
    engraved = mix(rgb, (255, 202, 106), _contours(height, cos_lat) * fade)
    gridded = mix(engraved, (92, 223, 255), _graticule(lat, lon, cos_lat) * fade)
    return mix(gridded, (246, 254, 255), _ports(height) * fade)
