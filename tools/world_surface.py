"""Bake coherent metre-scale terrain detail into the existing panorama primitives.

The scanned maps remain verbatim. Projection uses the local face orientation, so
changes to a camera or a construction origin cannot cause drift.
"""

from __future__ import annotations

import math
import struct
from pathlib import Path
from typing import Any

type Record = dict[str, Any]
type Point = tuple[float, float, float]

_SOURCE = Path(__file__).parent / "asset_pipeline" / "terrain"
_ROCK = frozenset(("Mineral", "Ice bounce", "Vitreous basalt", "Golden mist", "Marine haze", "Volcanic ash"))
# The larger ridges use a broader bedding period than individual foreground blocks.
_PROFILES = {
    "tide": ("rock_face_03", 10.0, 1.68),
    "cloud": ("cliff_side", 12.5, 1.62),
    "aurora": ("rock_face", 15.5, 1.59),
    "forest": ("cliff_side", 9.5, 1.6),
    "ember": ("rock_face_03", 11.0, 1.71),
}


def _period_for(name: str, period: float) -> float:
    # Broad beds in the distance, finer breaks at the surf line. Use one scale
    # per outcrop to keep shared edges in the same UV island.
    if name.endswith(" / watershed"):
        return 2.7 * period
    if name.endswith(" / ridgeline"):
        return 1.37 * period
    if name.endswith((" / tidal arch", " / fault scarps", " / sea cliffs", " / hanging gardens", " / travertine")):
        return 0.56 * period
    return period


def _append(doc: Record, body: bytearray, payload: bytes, *, vertex: bool = False) -> int:
    view = {"buffer": 0, "byteOffset": len(body), "byteLength": len(payload)}
    if vertex:
        view["target"] = 34962
    doc["bufferViews"].append(view)
    body.extend(payload)
    body.extend(bytes(-len(payload) % 4))
    return len(doc["bufferViews"]) - 1


def _face_axis(a: Point, b: Point, c: Point) -> int:
    """Choose a signed cube face. Dropping the largest normal component bounds stretch by sqrt(3)."""
    x, y, z = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    u, v, w = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    normal = (y * w - z * v, z * u - x * w, x * v - y * u)
    axis = max(range(3), key=lambda i: abs(normal[i]))
    if not normal[axis]:
        raise ValueError("Degenerate terrain face")
    return axis + 1 if normal[axis] > 0 else -(axis + 1)


def _project(point: Point, axis: int) -> tuple[float, float]:
    # The side projections share a vertical datum so the beds stay level across
    # turns in the cliff. Opposite faces retain the same texture handedness.
    x, y, z = point
    if abs(axis) == 1:
        return (-z if axis > 0 else z), -y
    if abs(axis) == 2:
        return x, (z if axis > 0 else -z)
    return (x if axis > 0 else -x), -y


def _tint_bank(vertices: bytearray, compensation: float) -> list[Point]:
    points: list[Point] = []
    for offset in range(0, len(vertices), 32):
        x, y, z, r, g, b = struct.unpack_from("<3f12x3H", vertices, offset)
        points.append((x, y, z))
        # Preserve the palette in linear light. Darken deposits in the splash zone,
        # following a broken contour rather than painting a level band on the bank.
        edge = 0.47 + 0.18 * math.sin(x * 1.53 + z * 0.4)
        wet = min(1.0, max(0.0, 1.0 - max(0.0, y) / edge))
        gain = compensation * (1 - 0.38 * wet * wet)
        rgb = tuple(min(65535, round(c * gain)) for c in (r, g, b))
        struct.pack_into("<3H", vertices, offset + 24, *rgb)
    return points


def _strata(point: Point, axis: int) -> tuple[float, float]:
    # A shared height field offsets the beds on every projection face.
    # Keep gradients shallow so joins stay continuous along narrow spurs.
    x, y, z = point
    u, v = _project(point, axis)
    fold = 2.4 * math.sin(0.086 * x + 0.058 * z) + 1.2 * math.cos(0.118 * z - 0.064 * y)
    return u + 0.13 * y, v + 0.12 * x - 0.09 * z + fold


def _stone_uv(
    doc: Record, body: bytearray, prim: Record, period: float, compensation: float, *, folded: bool
) -> tuple[int, bytearray]:
    attrs = prim["attributes"]
    accessors = doc["accessors"]
    vertex_view = accessors[attrs["POSITION"]]["bufferView"]
    view = doc["bufferViews"][vertex_view]
    index_view = doc["bufferViews"][accessors[prim["indices"]]["bufferView"]]
    start = view["byteOffset"]
    vertices = body[start : start + view["byteLength"]]
    points = _tint_bank(vertices, compensation)
    remap: dict[tuple[int, int], int] = {}
    rebuilt = bytearray()
    coords = bytearray()
    for offset in range(index_view["byteOffset"], index_view["byteOffset"] + index_view["byteLength"], 6):
        a, b, c = struct.unpack_from("<3H", body, offset)
        axis = _face_axis(points[a], points[b], points[c])
        for corner, source in enumerate((a, b, c)):
            key = (source, axis)
            if key not in remap:
                # 65535 is reserved for primitive restart by glTF.
                if len(remap) >= 65535:
                    raise ValueError("Terrain seam split exceeds the 16-bit index budget")
                remap[key] = len(remap)
                rebuilt.extend(vertices[source * 32 : source * 32 + 32])
                u, v = (_strata if folded else _project)(points[source], axis)
                coords.extend(struct.pack("<2f", u / period, v / period))
            struct.pack_into("<H", body, offset + 2 * corner, remap[key])
    for attribute in attrs.values():
        accessors[attribute]["count"] = len(remap)
    index = _append(doc, body, bytes(coords), vertex=True)
    attrs["TEXCOORD_0"] = len(accessors)
    accessors.append({"bufferView": index, "componentType": 5126, "type": "VEC2", "count": len(remap)})
    return vertex_view, rebuilt


def _repack(views: list[Record], body: bytearray, replacements: dict[int, bytearray]) -> None:
    # Grow split vertex buffers in one linear pass. All original view IDs stay
    # stable, and no superseded copies of the terrain are shipped in the GLB.
    packed = bytearray()
    for index, view in enumerate(views):
        start = view["byteOffset"]
        payload = replacements.get(index)
        if payload is None:
            payload = body[start : start + view["byteLength"]]
        view.update(byteOffset=len(packed), byteLength=len(payload))
        packed.extend(payload)
        packed.extend(bytes(-len(payload) % 4))
    body[:] = packed


def bake_surface(doc: Record, body: bytearray, landscape: str) -> None:
    source, period, compensation = _PROFILES[landscape]
    doc["images"], doc["textures"] = [], []
    doc["samplers"] = [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}]
    for i, kind in enumerate(("diff", "nor_gl", "arm")):
        path = _SOURCE / f"{source}_{kind}_1k.jpg"
        view = _append(doc, body, path.read_bytes())
        doc["images"].append({"bufferView": view, "mimeType": "image/jpeg", "name": path.stem})
        doc["textures"].append({"source": i, "sampler": 0})
    for material in doc["materials"]:
        if material["name"] in _ROCK:
            # Store the pigment in sRGB and sample the two data maps as linear textures.
            pbr = material["pbrMetallicRoughness"]
            pbr["baseColorTexture"] = {"index": 0}
            pbr["metallicRoughnessTexture"] = {"index": 2}
            material["occlusionTexture"] = {"index": 2, "strength": 0.92}
            material["normalTexture"] = {"index": 1}
    replacements = {}
    for mesh in doc["meshes"]:
        for prim in mesh["primitives"]:
            if doc["materials"][prim["material"]]["name"] in _ROCK:
                index, vertices = _stone_uv(
                    doc,
                    body,
                    prim,
                    _period_for(mesh["name"], period),
                    compensation,
                    folded=mesh["name"].endswith(" / ridgeline"),
                )
                replacements[index] = vertices
    _repack(doc["bufferViews"], body, replacements)
    doc["buffers"][0]["byteLength"] = len(body)
    doc["asset"]["copyright"] = f"Surface maps from Poly Haven (CC0), https://polyhaven.com/a/{source}"
