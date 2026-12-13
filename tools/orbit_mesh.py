"""Continuous 3D fields for the planet atlas. All coordinates are unit directions."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from tools.generate_worlds import RGB

type Field = NDArray[np.float32 | np.float64]
type Point = tuple[Field, Field, Field]


@dataclass(frozen=True, slots=True)
class Terrain:
    """sRGB 0..255, height above 5.5 m, gloss and optional radiance mask in 0..1."""

    rgb: Field
    height: Field
    gloss: Field
    glow: Field | None = None


def mix(a: RGB | Field, b: RGB | Field, t: Field) -> Field:
    base = np.asarray(a, dtype=np.float32)
    return base + (np.asarray(b, dtype=np.float32) - base) * np.clip(t, 0, 1)[..., None]


def smooth(lo: float, hi: float, a: Field) -> Field:
    t = np.clip((a - lo) / (hi - lo), 0, 1)
    return t * t * (3 - 2 * t)


def noise(p: Point, freq: float, seed: int) -> Field:
    """Tricubic fade of a scrambled lattice. No image-space noise or longitude seam."""
    x, y, z = (np.asarray(v * freq, dtype=np.float32) for v in p)
    ix, iy, iz = np.floor(x), np.floor(y), np.floor(z)
    # Large coprime strides keep neighbouring slices decorrelated. The same
    # table is regenerated for each block, so traversal order cannot change it.
    key = ix.astype(np.int32) + 173 * iy.astype(np.int32) + 3659 * iz.astype(np.int32)
    grid = np.random.default_rng(seed).random(65536, dtype=np.float32) * 2 - 1
    tx, ty, tz = (a * a * (3 - 2 * a) for a in (x - ix, y - iy, z - iz))

    def plane(offset: int) -> Field:
        def line(i: int) -> Field:
            start = grid[(key + i) & 65535]
            return start + tx * (grid[(key + i + 1) & 65535] - start)

        left = line(offset)
        return left + ty * (line(offset + 173) - left)

    front = plane(0)
    return front + tz * (plane(3659) - front)


def fbm(p: Point, freq: float, seed: int, octaves: int = 6, gain: float = 0.52) -> Field:
    """Fractional Brownian motion in object space with a rotated lattice per octave."""
    result = np.zeros_like(p[0], dtype=np.float32)
    amplitude = 0.73
    for i in range(octaves):
        result += amplitude * noise(p, freq, seed + 101 * i)
        x, y, z = p
        d = (x + y + z) * (2 / 3)
        p = d - z, x - d, d - y
        freq *= 2.071
        amplitude *= gain
    return result
