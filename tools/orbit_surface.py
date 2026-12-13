"""Bake continuous radial relief and two native-resolution PBR hemispheres.

The DX12 importer downsizes each image to 1024 texels, reads roughness per
material and reconstructs its tangent frame from position and UV derivatives.
No outside images, runtime terrain builder or shader changes are required.
"""

from __future__ import annotations

import json
import struct
import zlib
from collections.abc import Callable
from math import pi

import numpy as np
from numpy.typing import NDArray
from scipy.ndimage import gaussian_filter1d, map_coordinates

from tools.generate_worlds import Coat, Surface, World, aligned
from tools.orbit_mesh import Field, Point, Terrain

type Indices = NDArray[np.int32]
type Painter = Callable[[Point], Terrain]

RADIUS = 5.5


def _png(rgb: Field) -> bytes:
    """8-bit RGB with horizontal Sub filtering, no colour transform on data maps."""

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    h, w, _ = rgb.shape
    samples = np.rint(np.clip(rgb, 0, 255)).astype(np.uint8)
    rows = np.ones((h, w * 3 + 1), dtype=np.uint8)
    rows[:, 1:4] = samples[:, 0]
    rows[:, 4:] = np.diff(samples, axis=1).reshape(h, -1)
    header = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows.tobytes(), 5))
        + chunk(b"IEND", b"")
    )


class Planet(World):
    """Reuse the atlas' 32-byte Surface stride, index buffers and GLB writer.

    The final 8 bytes of each vertex store two float UVs instead of four
    UNORM16 colours. Adjust only that accessor and attach the baked PNGs.
    """

    def __init__(self, key: str) -> None:
        super().__init__(0)
        self.part(key)
        self.images: list[bytes] = []
        self.maps: dict[str, int] = {}

    def binary(self) -> bytes:
        base = super().binary()
        (json_size,) = struct.unpack_from("<I", base, 12)
        doc = json.loads(base[20 : 20 + json_size])
        data = bytearray(base[28 + json_size :])
        doc["asset"]["generator"] = "Wubaiji Planet Atlas 1"
        for prim in doc["meshes"][0]["primitives"]:
            attributes = prim["attributes"]
            uv = attributes.pop("COLOR_0")
            attributes["TEXCOORD_0"] = uv
            record = doc["accessors"][uv]
            del record["normalized"]
            record.update(componentType=5126, type="VEC2")
        doc["images"], doc["textures"] = [], []
        doc["samplers"] = [{"magFilter": 9729, "minFilter": 9987, "wrapS": 33071, "wrapT": 33071}]
        for i, image in enumerate(self.images):
            view = len(doc["bufferViews"])
            doc["images"].append({"bufferView": view, "mimeType": "image/png"})
            doc["textures"].append({"source": i, "sampler": 0})
            doc["bufferViews"].append({"buffer": 0, "byteOffset": len(data), "byteLength": len(image)})
            data.extend(aligned(image))
        for material in doc["materials"]:
            idx = self.maps.get(material["name"])
            if idx is None:  # Ordinary vertex-colour geometry, e.g. the survey instrument.
                continue
            material["pbrMetallicRoughness"]["baseColorTexture"] = {"index": idx}
            material["normalTexture"] = {"index": idx + 1}
        doc["buffers"][0]["byteLength"] = len(data)
        meta = aligned(json.dumps(doc, separators=(",", ":"), allow_nan=False).encode(), b" ")
        header = struct.pack("<4sIII4s", b"glTF", 2, 28 + len(meta) + len(data), len(meta), b"JSON")
        return header + meta + struct.pack("<I4s", len(data), b"BIN\0") + data


def _directions(resolution: int, side: int = 0) -> Point:
    """Inclusive endpoints so both meridians and both poles weld exactly."""
    t = np.linspace(-pi / 2, pi / 2, resolution + 1, dtype=np.float64)
    dx, dz = np.sin(t), np.cos(t)
    dz[[0, -1]] = 0
    meridian = 1 - 2 * side
    x = dz[:, None] * dx * meridian
    z = dz[:, None] * dz * meridian
    y = np.broadcast_to(-dx[:, None], x.shape)
    return x.astype(np.float32), y.astype(np.float32), z.astype(np.float32)


def _bake(paint: Painter, size: int, side: int) -> Terrain:
    x, y, z = _directions(size - 1, side)
    rgb = np.empty((size, size, 3), dtype=np.float32)
    height, gloss, glow = (np.zeros_like(x) for _ in range(3))
    for start in range(0, size, 96):
        band = slice(start, start + 96)
        terrain = paint((x[band], y[band], z[band]))
        rgb[band], height[band], gloss[band] = terrain.rgb, terrain.height, terrain.gloss
        if terrain.glow is not None:
            glow[band] = terrain.glow
    return Terrain(rgb, height, gloss, glow)


def blur_globe(height: Field, sigma: float) -> Field:
    """Clamp at the poles and filter across both map boundaries."""
    meridians = gaussian_filter1d(height, sigma, axis=0, mode="nearest")
    return gaussian_filter1d(meridians, sigma, axis=1, mode="wrap")


def _prefilter(rgb: Field, width: float) -> Field:
    """Reduce sub-pixel contrast in linear light for DX12's single-level sampler.

    Near a pole, more texels cover the same distance along a parallel.
    Blend to a wider longitudinal kernel there, keeping the latitude sharp.
    """
    size = len(rgb)
    circumference = np.sin(np.linspace(0, pi, size, dtype=np.float32))[:, None, None]
    light = np.clip(rgb / 255, 0, 1)
    light = np.where(light < 0.04045, light / 12.92, ((light + 0.055) / 1.055) ** 2.4)
    base = blur_globe(light, width)
    # Recover structure at the scale of cloud filaments and coastlines rather
    # than amplifying the last octave. Limit contrast in the deep ocean.
    medium = blur_globe(base, 4.6 * width)
    base += np.clip(0.39 * (base - medium), -0.24 * base, 0.19 * base)
    polar = gaussian_filter1d(base, width * 2.4, axis=1, mode="wrap")
    base += (polar - base) * np.clip(1 - circumference * 1.5, 0, 1)
    base[[0, -1]] = base[[0, -1]].mean(axis=1, keepdims=True)
    return 255 * np.where(base < 0.0031308, 12.92 * base, 1.055 * base ** (1 / 2.4) - 0.055)


def _details(height: Field, steps: int) -> Field:
    """Keep long slopes on the mesh and fine displacements in tangent space."""
    size = len(height)
    spacing = RADIUS * pi / (size - 1)
    micro = blur_globe(height, 0.119 * size / steps) - blur_globe(height, 0.75 * size / steps)
    dv = np.gradient(micro, spacing, axis=0)
    du = (np.roll(micro, -1, axis=1) - np.roll(micro, 1, axis=1)) / (2 * spacing)
    circumference = np.sin(np.linspace(0, pi, size, dtype=np.float32))[:, None]
    slope = np.stack((-du / np.maximum(circumference, 0.25), -dv), axis=-1)
    slope *= np.clip(circumference / 0.25, 0, 1)[..., None]
    tangent = np.dstack((0.54 * np.tanh(slope), np.ones_like(height)))
    return 127.5 * (1 + tangent / np.linalg.norm(tangent, axis=-1, keepdims=True))


def _grid(steps: int) -> Indices:
    """Two outward triangles per cell, one per cap. Pole UVs follow longitude."""
    j, i = np.indices((steps, steps), dtype=np.int32)
    a = j * (steps + 1) + i
    b = a + steps + 1
    south = np.stack((a, b, b + 1), axis=-1)[:-1]
    north = np.stack((a, b + 1, a + 1), axis=-1)[1:]
    return np.concatenate((south, north)).reshape(-1, 3)


def _patch(w: Planet, terrain: Terrain, side: int, steps: int, heights: Field, normals: Field, details: Field) -> None:
    size = len(terrain.height)
    t = np.linspace(0, 1, steps + 1, dtype=np.float32)
    u, v = np.meshgrid(t, t)
    coords = np.stack((v, u)) * (size - 1)
    uv = (np.stack((u, v), axis=-1) * (size - 1) + 0.5) / size
    # Keep the tip of a polar triangle at the midpoint of its two longitudes.
    uv[0, :-1, 0] += 0.5 * (size - 1) / (steps * size)
    uv[-1, 1:, 0] -= 0.5 * (size - 1) / (steps * size)
    pos = np.stack(_directions(steps, side), axis=-1) * (RADIUS + heights[..., None])
    vertices = np.concatenate((pos, normals, uv), axis=-1).reshape(-1, 8)
    tris = _grid(steps)

    def average(values: Field) -> Field:
        return map_coordinates(values, coords, order=1, mode="nearest").ravel()[tris].mean(axis=1)

    gloss = average(terrain.gloss)
    groups = np.digitize(gloss, [0.38, 0.74])
    if terrain.glow is not None:
        groups[average(terrain.glow) > 0.30] = 3
    for label in np.unique(groups):
        used, ids = np.unique(tris[groups == label].ravel(), return_inverse=True)
        surface = Surface()
        surface.vertices.extend(vertices[used].astype("<f4").tobytes())
        surface.indices.extend(ids.tolist())
        name = f"{w.name} {side} / {('strata', 'satin', 'polished', 'incandescence')[label]}"
        # A low radiance floor keeps the dark side visible without baking a
        # silhouette or a light direction into a map that rotates with the body.
        glow = (0.038, 0.010, 0.013) if label == 3 else (0.005, 0.011, 0.023)
        coat: Coat = name, 0.005, (0.59, 0.555, 0.52, 0.55)[label], glow
        w.parts[w.name][coat] = surface
        w.maps[name] = len(w.images)
    w.images.extend((_png(terrain.rgb), _png(details)))


def make_planet(key: str, paint: Painter, size: int, markings: Callable[[Field, Field], Field] | None = None) -> Planet:
    """Low-pass the two maps together before computing the shared vertex normals."""
    if not 32 <= size <= 1024:
        raise ValueError("Use a texture size of 32 to 1024")
    steps = min(160, size // 2)
    w = Planet(key)
    front, back = (_bake(paint, size, side) for side in range(2))
    full = np.concatenate((front.height[:, :-1], back.height[:, :-1]), axis=1)
    rgb = np.concatenate((front.rgb[:, :-1], back.rgb[:, :-1]), axis=1)
    if markings is not None:
        rgb = markings(full, rgb)
    rgb = _prefilter(rgb, (0.57 if markings else 0.69) * size / 1024)
    front.rgb[:] = rgb[:, :size]
    back.rgb[:, :-1] = rgb[:, size - 1 :]
    back.rgb[:, -1] = rgb[:, 0]
    low = blur_globe(full, 0.67 * size / steps)
    v, u = np.indices((steps + 1, steps * 2), dtype=np.float32) * ((size - 1) / steps)
    h = map_coordinates(low, (v, u), order=1, mode="grid-wrap")
    h[[0, -1]] = h[[0, -1]].mean(axis=1, keepdims=True)
    directions = np.stack(_directions(steps), axis=-1)[:, :-1]
    up = np.concatenate((directions, directions * np.array([-1, 1, -1], dtype=np.float32)), axis=1)
    pos = up * (RADIUS + h[..., None])
    east = np.roll(pos, -1, axis=1) - np.roll(pos, 1, axis=1)
    north = np.roll(pos, 1, axis=0) - np.roll(pos, -1, axis=0)
    normals = np.cross(east, north)
    normals[[0, -1]] = up[[0, -1]]
    normals /= np.linalg.norm(normals, axis=-1, keepdims=True)
    normals = normals * 0.66 + up * 0.34
    normals /= np.linalg.norm(normals, axis=-1, keepdims=True)
    details = _details(full, steps)
    for side, terrain in enumerate((front, back)):
        columns = (side * steps + np.arange(steps + 1)) % (2 * steps)
        texels = (side * (size - 1) + np.arange(size)) % (2 * (size - 1))
        _patch(w, terrain, side, steps, h[:, columns], normals[:, columns], details[:, texels])
    return w
