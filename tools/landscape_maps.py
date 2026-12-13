"""Original, periodic relief fields for the harbour brushes, generated entirely offline.

The native shader reads albedo and tangent normals. Bake short-range ambient occlusion
into albedo so that recessed grout, rock fractures and timber grain also read at dusk.
"""

from __future__ import annotations

import struct
import zlib
from math import tau

import numpy as np
from numpy.typing import NDArray
from scipy.ndimage import gaussian_filter
from scipy.spatial import KDTree

type Field = NDArray[np.float64]
type Image = NDArray[np.uint8]
type Maps = tuple[Field, Field]


def png(pixels: Image) -> bytes:
    """RGB or straight-alpha RGBA, with a horizontal delta filter on each row."""
    h, w, channels = pixels.shape
    header = struct.pack(">IIBBBBB", w, h, 8, {3: 2, 4: 6}[channels], 0, 0, 0)
    scan = np.ones((h, 1 + w * channels), dtype=np.uint8)
    scan[:, 1 : 1 + channels] = pixels[:, 0]
    scan[:, 1 + channels :] = np.diff(pixels, axis=1).reshape(h, -1)
    out = bytearray(b"\x89PNG\r\n\x1a\n")
    for tag, block in ((b"IHDR", header), (b"IDAT", zlib.compress(scan.tobytes(), 6)), (b"IEND", b"")):
        out.extend(struct.pack(">I", len(block)) + tag + block + struct.pack(">I", zlib.crc32(tag + block)))
    return bytes(out)


def _mix(a: Field, b: Field, t: Field) -> Field:
    return a + (b - a) * np.clip(t, 0, 1)[..., None]


def _grey(a: Field) -> Field:
    return np.repeat(a[..., None], 3, axis=2)


class Grain:
    """Correlated, multi-scale noise in a repeatable texture space."""

    def __init__(self, size: int, seed: int) -> None:
        self.rng = np.random.default_rng(seed)
        self.size = size
        t = (np.arange(size) + 0.5) / size
        self.u, self.v = np.meshgrid(t, t)
        self.fine = self.noise(0.56)
        self.mid = self.noise(2.7)
        self.wide = self.noise(12)

    def noise(self, radius: float, horizontal: float | None = None) -> Field:
        sample = self.rng.standard_normal((self.size, self.size))
        field = gaussian_filter(sample, (radius, horizontal or radius), mode="wrap")
        return (field - field.mean()) / field.std()

    def rock(self, count: int, stretch: float) -> tuple[Field, Field]:
        """Fracture distance and per-stone tone from a warped periodic Voronoi diagram."""
        warp = 0.008 * self.mid + 0.022 * self.wide + 0.0025 * self.fine
        sample = np.stack((self.u + warp, (self.v + 0.43 * np.roll(warp, 29, axis=0)) * stretch), axis=-1)
        seeds = self.rng.random((count, 2)) * (1, stretch)
        distances, ids = KDTree(seeds, boxsize=(1, stretch)).query(sample, k=2)
        gap = (distances[..., 1] - distances[..., 0]) * np.sqrt(count / stretch)
        return gap, self.rng.uniform(-1, 1, count)[np.asarray(ids)[..., 0]]

    def bank(self) -> Maps:
        """Wet strata below the turf, broken by recessed joints and hanging moss."""
        gap, variation = self.rock(105, 2.7)
        joint = np.clip(gap * 4.8, 0, 1) ** 0.6
        grit = self.fine * 6 + 6 * self.mid + 7 * self.wide
        roots = self.noise(12, 1.7)
        slope = self.v + 0.045 * self.wide + 0.014 * self.mid + 0.011 * roots
        lichen = np.clip((0.143 - slope) * 17 + 0.38 * roots, 0, 1)
        bed = np.array((152, 140, 116)) + (grit + 28 * variation + 51 * (joint - 0.85))[..., None]
        moss = np.array((113, 137, 72)) + (1.12 * grit + 9 * roots)[..., None]
        rgb = _mix(bed, moss, lichen)
        # The standard stage plane falls at v=0.46. Water wicks higher
        # through fissures, leaving mineral deposits below the drier shelf.
        tide = self.v + 0.024 * self.wide + 0.012 * self.mid + 0.035 * (1 - joint)
        wash = np.clip((tide - 0.295) * 12, 0, 1)
        salt = np.exp(-(((tide - 0.292) / 0.013) ** 2)) * np.clip(0.58 + self.mid * 0.43, 0, 1)
        rgb *= 1 - wash[..., None] * np.array((0.53, 0.36, 0.30))
        rgb += (salt * 52)[..., None]
        relief = 3.2 * joint + 1.18 * variation + 0.24 * self.mid + 0.07 * self.fine
        return rgb, relief + (1.5 + 0.27 * roots) * lichen + 0.38 * salt

    def meadow(self) -> Maps:
        """Dry grass, bare earth and clusters of gravel on a continuous lattice."""
        gap, gravel = self.rock(2100, 1.15)
        soil = np.clip(0.02 + 0.32 * self.wide + 0.16 * self.mid + 0.12 * self.fine, 0, 1)
        blade = self.noise(1.7, 0.45)
        green = np.array((97, 133, 66)) + (11 * self.wide + 8 * self.mid + 11 * blade + 6 * self.fine)[..., None]
        grit = np.array((153, 132, 100)) + (10 * self.mid + 13 * self.fine + 17 * gravel)[..., None]
        height = 0.13 * blade + 0.07 * self.fine + 0.28 * self.mid + soil * (0.43 * np.minimum(1, gap * 4) - 0.5)
        # Stone clusters follow the lattice across plot boundaries. A broad,
        # winding tread leaves broken runs of paving visible through the turf.
        joint, slab = self.rock(83, 1.25)
        bedding = np.clip(joint * 6, 0, 1) ** 0.58
        track = np.cos(tau * (self.u + self.v + 0.092 * np.sin(tau * self.u)))
        wear = track + 0.56 * self.noise(32) + 0.42 * slab + 0.14 * self.mid
        worn = np.clip((wear - 0.28) * 1.38, 0, 1)
        path = np.array((181, 168, 140)) + (25 * slab + 7 * self.fine + 6 * self.mid)[..., None]
        soil = np.maximum(soil, worn * 0.75)
        rgb = _mix(_mix(green, grit, soil), path, worn * bedding)
        return rgb, height * (1 - 0.6 * worn) + 1.25 * worn * bedding

    def scree(self) -> Maps:
        """Feldspar flecks in the small stones at the base of a maple."""
        gap, grain = self.rock(113, 1.3)
        crack = np.clip(1 - gap * 8, 0, 1)
        base = 209 + 17 * self.fine + 12 * self.mid + 15 * grain - 26 * crack
        return _grey(base), 0.17 * self.mid + 0.11 * self.fine - 0.53 * crack

    def copper(self) -> Maps:
        """Irregular pale verdigris with fine streaks down the seam metal."""
        streak = self.noise(16, 0.8)
        stain = np.clip(0.38 * self.wide + 0.18 * self.mid + 0.11 * streak, 0, 1)
        patina = np.array((185, 233, 222)) + (9 * self.fine + 5 * self.mid)[..., None]
        metal = _grey(202 + 11 * streak + 8 * self.mid)
        return _mix(metal, patina, stain), 0.14 * stain + 0.056 * streak + 0.04 * self.fine

    def frost(self) -> Maps:
        """Backlit, fluted glass set into the metal rebate of each bridge post."""
        edge = np.minimum(0.5 - np.abs(self.u - 0.5), 0.5 - np.abs(self.v - 0.5))
        shade = np.clip(1 - 8 * edge, 0, 1)
        core = np.exp(-12 * (self.u - 0.5) ** 2 - 6 * (self.v - 0.42) ** 2)
        flute = np.cos(self.u * 11 * tau)
        value = 159 + 92 * core + 13 * flute + 6 * self.fine - 79 * shade
        return _grey(value), 0.19 * flute - 0.8 * shade + 0.07 * self.fine

    def masonry(self) -> Maps:
        """Coursed stone with shallow, eroded mortar lines."""
        y = self.v * 14 + 0.014 * self.fine + 0.023 * self.mid
        x = self.u * 8 + 0.5 * (np.floor(y) % 2) + 0.009 * self.mid
        seam = np.minimum(np.abs(y - np.rint(y)), 2 * np.abs(x - np.rint(x)))
        bed = np.clip(seam * 14, 0, 1)
        block = np.sin(27 * np.floor(y) + 58 * np.floor(x))
        albedo = 204 + 12 * block + 8 * self.wide + 9 * self.mid + 12 * self.fine - 48 * (1 - bed)
        return _grey(albedo), 1.6 * bed + 0.14 * self.mid + 0.08 * self.fine

    def wood(self, *, bark: bool) -> Maps:
        """Follow the fibres around knot whorls, splitting deeper towards bark furrows."""
        x, y = self.u, self.v
        bend = self.noise(22, 4)
        knot = np.exp(-((x - 0.43) ** 2 * 180 + (y - 0.61) ** 2 * 48))
        phase = x * 24 + 0.21 * bend + 0.45 * self.noise(36, 13) + 2.8 * knot
        fibre = self.noise(7, 0.57)
        line = np.clip(0.5 + 0.5 * np.sin(tau * phase), 0, 1) ** 4
        split = np.clip(fibre + 0.6 * bend - 1.2, 0, 1)
        grain = 0.53 * fibre + 0.36 * bend - line - 1.3 * split
        return _grey(212 + grain * (37 if bark else 26) + 6 * self.fine - 27 * knot), grain * (0.83 if bark else 0.31)

    def ripples(self) -> Maps:
        # Two wind directions on the same periodic lattice. Avoid long, parallel ridges.
        drift = self.noise(2.4, 11)
        cross = self.noise(5.8, 2.1)
        swell = self.noise(6.3, 13)
        height = 0.10 * drift + 0.12 * cross + 0.20 * swell + 0.04 * self.mid
        return _grey(214 + 6 * drift + 5 * cross + 4 * swell + 3 * self.mid), height

    def ceramic(self, *, roof: bool) -> Maps:
        fleck = 6 * self.fine + 5 * self.mid + 8 * self.wide
        if roof:
            flutes = np.cos(self.u * tau * 16)
            run = self.noise(8, 1)
            return _grey(215 + fleck + 15 * flutes + 9 * run), 1.03 * flutes + 0.10 * run + 0.06 * self.fine
        cracks = np.maximum(0, self.noise(1.5) - 1.48)
        return _grey(222 + fleck - 23 * cracks), 0.08 * self.fine + 0.04 * self.mid - 0.24 * cracks


def finish(maps: Maps) -> tuple[Image, Image]:
    """Occlusion at two radii and a linear tangent-space normal from the same height field."""
    rgb, height = maps
    relief = gaussian_filter(height, 0.66, mode="wrap")
    ao = np.zeros_like(height)
    for radius, weight in ((2.2, 0.19), (8.0, 0.11)):
        ao += weight * np.maximum(gaussian_filter(relief, radius, mode="wrap") - relief, 0)
    colour = rgb * np.maximum(0.52, 1 - ao[..., None])
    colour = gaussian_filter(colour, (0.46, 0.46, 0), mode="wrap")
    dx, dy = [(np.roll(relief, 1, axis=i) - np.roll(relief, -1, axis=i)) * 0.5 for i in (1, 0)]
    normal = np.stack((dx, dy, np.ones_like(dx)), axis=-1)
    normal /= np.sqrt(np.sum(normal**2, axis=2, keepdims=True))
    return np.rint(np.clip(colour, 0, 255)).astype(np.uint8), np.rint((normal + 1) * 127.5).astype(np.uint8)
