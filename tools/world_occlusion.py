"""Bake short-range diffuse occlusion into the authored atlas vertex colours.

Use a world-space, one-bit surface grid and integer hemisphere integration so
regeneration is independent of the camera, frame rate and renderer. Only the
offline generator's interleaved geometry is accepted. Run once after UV splits.
"""

from __future__ import annotations

import itertools
from typing import Any, NamedTuple

import numpy as np
from numpy.typing import NDArray

type I32 = NDArray[np.int32]
type U16 = NDArray[np.uint16]
type Grid = NDArray[np.uint8]

_CELL = 400  # integer millimetres
_REACH = 4400
_BATCH_SAMPLES = 65536
_STRENGTH = 160  # retain at least 37.5 percent of the original linear colour
_MAX_CELLS = 200_000_000
_RAY_LENGTH = (0, 1000, 1414, 1732)


class _Surface(NamedTuple):
    points: I32
    normals: I32
    colours: U16
    indices: I32


def _geometry(doc: dict[str, Any], body: bytearray) -> list[_Surface]:
    """Views into the author's fixed 32-byte vertex and 16-bit index streams."""
    rows: list[_Surface] = []
    for mesh in doc["meshes"]:
        if mesh["name"].endswith((" / watershed", " / ridgeline", " / heart")):
            continue
        for prim in mesh["primitives"]:
            mat = doc["materials"][prim["material"]]
            if max(mat["emissiveFactor"]) >= 0.1 or mat["name"] in ("Tufa spray", "Volcanic ash"):
                continue
            pos = doc["accessors"][prim["attributes"]["POSITION"]]
            if not pos["count"]:
                continue
            idx = doc["accessors"][prim["indices"]]
            view = doc["bufferViews"][pos["bufferView"]]
            index = doc["bufferViews"][idx["bufferView"]]
            start = view["byteOffset"]
            if view["byteStride"] != 32 or idx["componentType"] != 5123:
                raise ValueError("Expected the world generator vertex layout")
            geometry = np.ndarray((pos["count"], 6), "<f4", body, start, strides=(32, 4))
            rgb = np.ndarray((pos["count"], 3), "<u2", body, start + 24, strides=(32, 2))
            ids = np.frombuffer(body, dtype="<u2", count=idx["count"], offset=index["byteOffset"])
            mm = np.rint(geometry[:, :3].astype(np.float64) * 1000).astype(np.int32)
            normal = np.rint(geometry[:, 3:].astype(np.float64) * 1024).astype(np.int32)
            rows.append(_Surface(mm, normal, rgb, ids.reshape(-1, 3).astype(np.int32)))
    return rows


def _address(p: I32, strides: I32) -> I32:
    return p[..., 0] * strides[0] + p[..., 1] * strides[1] + p[..., 2]


def _raster(grid: Grid, tri: I32, strides: I32) -> None:
    # A regular barycentric lattice over each triangle, binned by longest
    # coordinate span so tiny facets need only a handful of samples.
    span = np.ptp(tri, axis=1).max(axis=1)
    levels = np.clip((span * 3 + 2 * _CELL - 1) // (2 * _CELL), 1, 64)
    for size in np.unique(levels):
        batch = tri[levels == size]
        i, j = np.triu_indices(int(size) + 1)
        weights = np.stack((size - j, j - i, i), axis=1).astype(np.int32)
        count = max(1, _BATCH_SAMPLES // len(i))
        for row in range(0, len(batch), count):
            ids = (weights @ batch[row : row + count]) // (size * _CELL)
            cells = _address(ids, strides)
            # Several triangles can occupy different bits of one byte.
            np.bitwise_or.at(grid, cells >> 3, (1 << (cells & 7)).astype(np.uint8))


def _access(grid: Grid, p: I32, n: I32, strides: I32) -> I32:
    # Move the origin 0.72 of a cell toward the exposed side to avoid
    # collecting the receiving triangle itself at grazing incidence.
    base = _address((p + (n * (_CELL * 72 // 100)) // 1024) // _CELL, strides)
    weight = np.zeros(len(p), np.int32)
    total = np.zeros(len(p), np.int32)
    for dx, dy, dz in itertools.product((-1, 0, 1), repeat=3):
        extent = _RAY_LENGTH[dx * dx + dy * dy + dz * dz]
        if not extent:
            continue
        cosine = (n[:, 0] * dx + n[:, 1] * dy + n[:, 2] * dz) * 1000 // extent
        active = np.flatnonzero(cosine > 85)
        w = cosine[active] * (4 + dy)
        delta = dx * strides[0] + dy * strides[1] + dz
        count = (_REACH * 1000) // (_CELL * extent)
        distance = np.arange(1, count + 1, dtype=np.int32)
        cells = base[active, None] + delta * distance
        hits = (grid[cells >> 3] & (1 << (cells & 7))) != 0
        # An empty ray ends at the last shell, where the falloff reaches zero.
        hits[:, -1] = True
        nearest = hits.argmax(axis=1).astype(np.int32)
        visibility = 256 * nearest * (2 * (count - 1) - nearest) // ((count - 1) ** 2)
        total[active] += w
        weight[active] += w * (256 - visibility)
    return (weight + total // 2) // np.maximum(1, total)


def bake_occlusion(doc: dict[str, Any], body: bytearray) -> None:
    """Darken crevices in linear RGB without touching UVs, alpha or luminous surfaces."""
    rows = _geometry(doc, body)
    if not rows or sum(len(row.indices) for row in rows) < 2:
        return
    p = np.concatenate([row.points for row in rows])
    # A lone tilted sheet can occupy a staircase of voxels. Skip it when
    # the whole scene fits in half a cell along its surface normal.
    if np.ptp((p - p[0]) @ rows[0].normals[0]) < 1024 * _CELL // 2:
        return
    pad = _REACH // _CELL + 3
    offset = pad * _CELL - p.min(axis=0)
    shape = (p.max(axis=0) + offset) // _CELL + pad
    cells = int(np.prod(shape, dtype=np.int64))
    if cells > _MAX_CELLS:
        raise ValueError("World detail exceeds supported bounds")
    strides = np.array([shape[1] * shape[2], shape[2], 1], dtype=np.int32)
    grid = np.zeros((cells + 7) // 8, dtype=np.uint8)
    tri = np.concatenate([(mm + offset)[indices] for mm, _, _, indices in rows])
    _raster(grid, tri, strides)
    for mm, normals, rgb, _ in rows:
        occlusion = _access(grid, mm + offset, normals, strides)
        gain = 256 - (_STRENGTH * occlusion + 128) // 256
        rgb[:] = ((rgb.astype(np.int32) * gain[:, None] + 128) // 256).astype(np.uint16)
