"""Bake a seamless optical-density field into the sky's own glTF material."""

from __future__ import annotations

import json
import struct
import zlib
from math import hypot, tanh
from random import Random

import numpy as np
from numpy.typing import NDArray

from tools.generate_worlds import World, aligned

type Field = NDArray[np.float64]


def _noise(rng: Random, u: Field, v: Field, cells: int) -> Field:
    """Interpolate a periodic grid with vanishing derivatives along each edge."""
    grid = np.frombuffer(rng.randbytes(cells * cells), dtype=np.uint8).reshape((cells, cells))
    values = np.pad(grid.astype(np.float64) / 127.5 - 1, (0, 1), mode="wrap")
    x, y = (u * cells) % cells, (v * cells) % cells
    i, j = x.astype(np.int32), y.astype(np.int32)
    tx, ty = x - i, y - j
    sx = tx * tx * tx * (tx * (tx * 6 - 15) + 10)
    sy = ty * ty * ty * (ty * (ty * 6 - 15) + 10)
    a = values[j, i] * (1 - sx) + values[j, i + 1] * sx
    b = values[j + 1, i] * (1 - sx) + values[j + 1, i + 1] * sx
    return a * (1 - sy) + b * sy


def _dust() -> bytes:
    """Warp the density on two scales before resolving fine wisps and scatter."""
    rng = Random(8593)
    size = 864
    t = np.arange(size, dtype=np.float64) / size
    u, v = t[None, :], t[:, None]
    x = u + 0.079 * _noise(rng, u, v, 4) + 0.009 * _noise(rng, u, v, 23)
    y = v + 0.052 * _noise(rng, u, v, 6) + 0.008 * _noise(rng, u, v, 28)
    clouds = _noise(rng, x, y, 9)
    for cells, strength in ((18, 0.68), (36, 0.46), (72, 0.28), (144, 0.17), (288, 0.10)):
        clouds += strength * _noise(rng, x, y, cells)
    threads = 1 / (1 + 33 * (clouds - 0.38) ** 2)
    scatter = np.frombuffer(rng.randbytes(size * size), dtype=np.uint8).reshape(size, size)
    density = 148 + 49 * clouds + 42 * threads + (scatter / 255 - 0.5) * 12 + 67 * (scatter == 255)
    samples = np.clip(density, 52, 255).astype(np.uint8)
    # PNG greyscale, one unfiltered scanline per row.
    rows = np.pad(samples, ((0, 0), (1, 0))).tobytes()

    def chunk(name: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + name + payload + struct.pack(">I", zlib.crc32(name + payload))

    header = struct.pack(">IIBBBBB", size, size, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b"")


class StarAtlas(World):
    """Extend the atlas writer with a single UV stream and an embedded base-colour map."""

    def binary(self) -> bytes:
        source = super().binary()
        size = struct.unpack_from("<I", source, 12)[0]
        doc = json.loads(source[20 : 20 + size])
        body = bytearray(source[28 + size :])
        views = doc["bufferViews"]
        accessors = doc["accessors"]
        dome = next(mesh for mesh in doc["meshes"] if mesh["name"] == "Firmament")
        prim = dome["primitives"][0]
        attrs = prim["attributes"]
        position = accessors[attrs["POSITION"]]
        offset = views[position["bufferView"]]["byteOffset"]
        count = position["count"]
        uv = bytearray()
        # A smooth radial warp concentrates texels across the horizon.
        # Unit directions avoid longitude cuts and remain continuous across
        # the two half ellipsoids even where their curvatures differ.
        for x, y, z in struct.iter_unpack("<3f20x", body[offset : offset + 32 * count]):
            length = hypot(x, y, z)
            scale = (1.45 + 0.85 * tanh(2.5 * y / length)) / length
            uv.extend(struct.pack("<2f", -x * scale, -z * scale))
        attrs["TEXCOORD_0"] = len(accessors)
        accessors.append({"bufferView": len(views), "componentType": 5126, "type": "VEC2", "count": count})
        views.append({"buffer": 0, "byteOffset": len(body), "byteLength": len(uv), "target": 34962})
        body.extend(uv)
        png = _dust()
        material = doc["materials"][prim["material"]]
        # WB3D excludes BLEND from the shadow map. Keep alpha at 1 on this
        # depth-tested inner shell so the sky cannot cast a rectangular shadow.
        material["alphaMode"] = "BLEND"
        material["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
        doc["textures"] = [{"source": 0}]
        doc["images"] = [{"bufferView": len(views), "mimeType": "image/png"}]
        views.append({"buffer": 0, "byteOffset": len(body), "byteLength": len(png)})
        body.extend(aligned(png))
        doc["buffers"][0]["byteLength"] = len(body)
        meta = aligned(json.dumps(doc, separators=(",", ":"), allow_nan=False).encode(), b" ")
        head = struct.pack("<4sIII4s", b"glTF", 2, 28 + len(meta) + len(body), len(meta), b"JSON")
        return head + meta + struct.pack("<I4s", len(body), b"BIN\0") + body
