"""Attach metre-scale surface maps to the standard World mesh without changing the scene loader."""

from __future__ import annotations

import json
import struct
from typing import Any

import numpy as np
from numpy.typing import NDArray

from tools.generate_worlds import World, aligned
from tools.landscape_maps import Grain, Image, finish, png
from tools.landscape_tree import leaf_texture

type Record = dict[str, Any]
type Field = NDArray[np.float64]


class Brush(World):
    """Keep the original geometry stream intact. UVs and PNGs have separate buffer views."""

    def geometry_binary(self) -> bytes:
        return super().binary()

    def binary(self) -> bytes:
        source = self.geometry_binary()
        size = struct.unpack_from("<I", source, 12)[0]
        doc = json.loads(source[20 : 20 + size])
        body = bytearray(source[28 + size :])
        _bake(doc, body)
        doc["buffers"][0]["byteLength"] = len(body)
        meta = aligned(json.dumps(doc, separators=(",", ":"), allow_nan=False).encode(), b" ")
        head = struct.pack("<4sIII4s", b"glTF", 2, 28 + len(meta) + len(body), len(meta), b"JSON")
        return head + meta + struct.pack("<I4s", len(body), b"BIN\0") + body


def _append(doc: Record, body: bytearray, data: bytes, *, vertex: bool = False) -> int:
    view = {"buffer": 0, "byteOffset": len(body), "byteLength": len(data)}
    if vertex:
        view["target"] = 34962
    doc["bufferViews"].append(view)
    body.extend(aligned(data))
    return len(doc["bufferViews"]) - 1


def _texture(doc: Record, body: bytearray, data: bytes, name: str) -> int:
    index = len(doc["images"])
    doc["images"].append({"bufferView": _append(doc, body, data), "mimeType": "image/png", "name": name})
    doc["textures"].append({"source": index, "sampler": 0})
    return index


def _recipe(first: str, material: str, land: bool) -> str:
    if material == "Maple foliage":
        return "leaves"
    if material == "Maple bark":
        return "bark"
    if material == "Meadow":
        return "meadow"
    if material == "Lagoon enamel":
        return "ripples"
    if material == "Frosted panes":
        return "frost"
    if material == "Weathered ceramic":
        return "roof" if first.startswith("Pavilion") else "copper"
    if material != "Mineral":
        return ""
    if first == "Shore":
        return "bank" if land else "stone"
    return {"Moonwalk": "bridge", "Pavilion": "house", "Tide bell": "stone", "Maple": "scree"}.get(
        first.split(" / ")[0], ""
    )


def _maps(recipe: str) -> tuple[Image, Image | None]:
    if recipe == "leaves":
        return leaf_texture(), None
    size = {
        "bank": 384,
        "meadow": 384,
        "bridge": 384,
        "house": 256,
        "bark": 192,
        "scree": 128,
        "copper": 128,
        "frost": 64,
    }.get(recipe, 224)
    g = Grain(size, 1237 + sum(map(ord, recipe)))
    if recipe == "house":
        # A single source material covers four independent projections. Preserve batching.
        panels = [g.masonry(), g.ceramic(roof=False), g.wood(bark=False), g.wood(bark=False)]
        surfaces = [finish(panel) for panel in panels]

        def sheet(i: int) -> Image:
            a, b, c, d = (pair[i] for pair in surfaces)
            return np.vstack((np.hstack((a, b)), np.hstack((c, d))))

        return sheet(0), sheet(1)
    if recipe == "bridge":
        stone, grain = finish(g.masonry()), finish(g.wood(bark=False))
        return np.vstack((stone[0], grain[0])), np.vstack((stone[1], grain[1]))
    painter = {
        "bank": g.bank,
        "meadow": g.meadow,
        "stone": g.masonry,
        "scree": g.scree,
        "copper": g.copper,
        "frost": g.frost,
        "ripples": g.ripples,
        "roof": lambda: g.ceramic(roof=True),
        "bark": lambda: g.wood(bark=True),
    }[recipe]
    return finish(painter())


def _projection(recipe: str, part: str, vertices: Field) -> Field:
    x, y, z, nx, ny, nz = vertices.T
    horizontal = np.abs(ny) > np.maximum(np.abs(nx), np.abs(nz))
    a = np.where((np.abs(nx) > np.abs(nz)) & ~horizontal, z, x)
    b = np.where(horizontal, z, -y)
    if recipe in ("leaves", "frost"):
        if len(vertices) % 4:
            raise ValueError(f"{recipe} requires four separate UV corners per quad")
        return np.tile(((0.0, 1.0), (1.0, 1.0), (1.0, 0.0), (0.0, 0.0)), (len(vertices) // 4, 1))
    if recipe in ("meadow", "ripples"):
        # Both hex-lattice translations become integer UV steps, including the diagonal.
        u, v = x / 1.5, z / np.sqrt(3) - x / 3
    elif recipe == "bank":
        # Use a continuous strip around the six sides, splitting at the +X corner.
        side = np.arctan2(-z, x) * (3 / np.pi)
        side = np.where((side < 0) | ((z == 0) & (x > 0) & (nz > 0)), side + 6, side)
        u = np.where(ny < -0.94, x, side * 0.5)
        v = np.where(ny < -0.94, z, 0.018 + (0.45 - y) * 0.98)
    elif recipe == "roof":
        u, v = z / 3.42 + 0.5, x / 2
    elif recipe == "house":
        panel = {"masonry": 0, "plaster": 1, "timber": 2, "front door": 3}[part.split(" / ")[-1]]
        # Two-pixel gutters isolate adjacent panels with the native wrap sampler.
        u = (0.5 + 0.242 * a + panel % 2) * 0.5
        v = (np.where(horizontal, 0.5 + 0.26 * z, 0.98 - 0.245 * y) + panel // 2) * 0.5
    elif recipe == "bridge":
        if part.endswith("arch"):
            u, v = a * 0.25, np.where(horizontal, 0.25 + z * 0.15, 0.35 - y * 0.17)
        elif part.endswith("deck"):
            u, v = x * 0.53, 0.75 + z * 0.18
        else:
            u, v = np.where(horizontal, z, y) * 1.6, 0.75 + 0.048 * x
    elif recipe == "bark":
        u, v = a * 2.65 + 0.34 * (x + z), -y * 0.72
    elif recipe == "scree":
        u, v = a * 2, b * 2
    elif recipe == "copper":
        u, v = a, b
    else:
        u, v = a / 3.3, b / 3.3
    return np.column_stack((u, v))


def _uv(doc: Record, body: bytearray, prim: Record, recipe: str, part: str) -> None:
    attrs = prim["attributes"]
    position = doc["accessors"][attrs["POSITION"]]
    offset = doc["bufferViews"][position["bufferView"]]["byteOffset"]
    count = position["count"]
    vertices = np.ndarray((count, 6), "<f4", body, offset, strides=(32, 4)).astype(np.float64)
    coords = _projection(recipe, part, vertices).astype("<f4")
    if recipe not in ("meadow", "bank", "leaves"):
        # The base colour stream already contains per-vertex contact occlusion.
        # Compensate for the average reflectance of the overlaid grain in linear light.
        colors = np.ndarray((count, 3), "<u2", body, offset + 24, strides=(32, 2))
        colors[:] = np.minimum(65535, np.rint(colors * 1.46))
        del colors
    view = _append(doc, body, coords.tobytes(), vertex=True)
    attrs["TEXCOORD_0"] = len(doc["accessors"])
    doc["accessors"].append({"bufferView": view, "componentType": 5126, "type": "VEC2", "count": count})


def _bake(doc: Record, body: bytearray) -> None:
    doc["images"], doc["textures"] = [], []
    doc["samplers"] = [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}]
    first = doc["meshes"][0]["name"]
    land = any(m["name"] == "Meadow" for m in doc["materials"])
    for i, material in enumerate(doc["materials"]):
        recipe = _recipe(first, material["name"], land)
        if not recipe:
            continue
        for mesh in doc["meshes"]:
            for prim in mesh["primitives"]:
                if prim["material"] == i:
                    _uv(doc, body, prim, recipe, mesh["name"])
        color, normal = _maps(recipe)
        albedo = _texture(doc, body, png(color), recipe)
        material["pbrMetallicRoughness"]["baseColorTexture"] = {"index": albedo}
        if normal is not None:
            material["normalTexture"] = {"index": _texture(doc, body, png(normal), recipe + " relief")}
        if recipe == "leaves":
            material.update(alphaMode="MASK", alphaCutoff=0.36, doubleSided=True)
