"""Attach native motion IDs to the three four-lamp assemblies for playback only.

TEXCOORD_0.x is the exact authored node ID (not its topological index).
TEXCOORD_0.y stores the flexible inlet ring parameter for the node 3 hose.
Follow model_loader.cpp: the lamp carriers share the nozzle's two drivers but
rotate about their own bearings. One assembled mesh preserves the existing batching.
See https://registry.khronos.org/glTF/specs/2.0/glTF-2.0.html#meshes-attributes.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any, Final

import numpy as np
from numpy.typing import NDArray

from tools.generate_worlds import aligned
from tools.stage_equipment import _ENGINE, _MODELS, _optical_faces, _reference, _vertices
from wubaiji.infrastructure._scene_models import _meshes

_KEYS: Final = ("jet_dual_rig", "jet_duckbill", "jet_phoenix")


def _bindings(directory: Path) -> dict[str, Any]:
    meta = json.loads((directory / "model.json").read_bytes())
    result = {name: meta[name] for name in ("nodes", "lamps", "outlets")}
    result["schema"] = 1
    result["hose_weights"] = any(node["node_id"] == 3 for node in meta["nodes"])
    followers = meta["authored_supports"]["frame_follow"]
    result["frame_follow"] = followers
    nodes = {entry["node_id"]: entry for entry in meta["nodes"]}
    if len(nodes) != len(meta["nodes"]) or any(not 0 <= node <= 255 for node in nodes):
        raise ValueError(f"Invalid native node IDs in {directory.name}")
    driven = {item["node_id"]: item["driver_node_id"] for item in followers}
    mounts = {lamp["mount_node_id"] for lamp in meta["lamps"]}
    if len(mounts) != 4 or len(driven) != 8 or not mounts <= driven.keys():
        raise ValueError(f"Missing four-lamp frame bindings in {directory.name}")
    for item in followers:
        source = nodes[item["driver_node_id"]]
        follower = nodes[item["node_id"]]
        if (
            item["target_pivot_bind"] != follower["pivot_bind"]
            or item["driver_pivot_bind"] != source["pivot_bind"]
            or source["axis_bind"] != follower["axis_bind"]
        ):
            raise ValueError(f"Frame and driver bindings disagree in {directory.name}")
    return result


def _hose_weights(points: NDArray[np.float32], lod: str) -> NDArray[np.float32]:
    """The two source LODs sweep 41 pairs of rings with 16 or 6 samples each."""
    sides = 16 if lod == "high" else 6
    strips = points.reshape(-1, sides, 6, 3)
    if not np.array_equal(strips[:-1, :, 5], strips[1:, :, 0]):
        raise ValueError("Discontinuous native hose strip")
    # Each quad is (a,b,c), (a,c,d) with c,d on the next ring.
    start = np.arange(len(strips), dtype=np.float32)[:, None, None]
    corners = np.array([0, 0, 1, 0, 1, 1], dtype=np.float32)
    values = start + corners
    values /= len(strips)
    return np.repeat(values, sides, axis=1).reshape(-1, 3)


def _assignments(directory: Path, lod: str, doc: dict[str, Any], nodes: set[int]):
    """Recover the indexed face order from the static bake's material buckets."""
    faces = _vertices(directory, lod)
    optical = _optical_faces(directory, lod, len(faces))
    ranges = json.loads((directory / f"{lod}.parts.json").read_bytes())["part_ranges"]
    groups = np.empty(len(faces), np.uint8)
    weights = np.zeros((len(faces), 3), np.float32)
    for part in ranges:
        node = part["node_id"]
        if node not in nodes:
            raise ValueError(f"Unknown {directory.name} node {node}")
        start = part["first_vertex"] // 3
        section = slice(start, start + part["vertex_count"] // 3)
        groups[section] = node
        if node == 3:
            if part["part_id"].startswith("water_supply_hose."):
                weights[section] = _hose_weights(faces[section, :, :3], lod)
            elif part["part_id"].startswith("hose_band."):
                weights[section] = 1.0
            else:
                raise ValueError("Unknown flexible rig component")
    if set(np.unique(groups).tolist()) != nodes:
        raise ValueError(f"Missing motion groups in {directory.name}, {lod}")
    points = faces[:, :, :3]
    cross = np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0])
    keep = np.linalg.norm(cross, axis=1) > 1e-13
    reverse = np.sum(cross * faces[:, :, 3:6].mean(axis=1), axis=1) < 0
    positions = points.copy()
    positions[reverse] = points[reverse, ::-1]
    weights[reverse] = weights[reverse, ::-1]
    if points[keep, :, 1].min() != 0:
        raise ValueError("Motion rig requires a zero authored floor")
    for primitive in doc["meshes"][0]["primitives"]:
        mat = doc["materials"][primitive["material"]]
        pbr = mat["pbrMetallicRoughness"]
        select = (
            keep
            & (faces[:, 0, 9] == pbr["metallicFactor"])
            & (faces[:, 0, 10] == pbr["roughnessFactor"])
            & (optical == (mat["name"] == "Reflective lens preview"))
        )
        keep[select] = False
        yield primitive, groups[select], positions[select], weights[select]
    if keep.any():
        raise ValueError("Unmatched native faces")


def _split_bearings(
    chunk: bytearray,
    views: list[dict[str, int]],
    vertex_view: dict[str, int],
    index_view: dict[str, int],
    ids: NDArray[np.uint16],
    corners: NDArray[np.uint8],
) -> NDArray[np.float32]:
    """Preserve shared vertices unless two rigid parts meet at the very same bearing."""
    pairs, remap = np.unique((ids.astype(np.uint32) << 8) | corners, return_inverse=True)
    if len(pairs) > 65535:
        raise ValueError("Motion groups exceed 16-bit index capacity")
    stride = vertex_view["byteStride"]
    start = vertex_view["byteOffset"]
    end = start + vertex_view["byteLength"]
    original = np.frombuffer(chunk[start:end], np.uint8).reshape(-1, stride)
    chunk[start:end] = original[pairs >> 8].tobytes()
    delta = len(pairs) * stride - vertex_view["byteLength"]
    for view in views:
        if view["byteOffset"] >= end:
            view["byteOffset"] += delta
    vertex_view["byteLength"] += delta
    offset = index_view["byteOffset"]
    chunk[offset : offset + ids.nbytes] = remap.astype("<u2").tobytes()
    uv = np.zeros((len(pairs), 2), np.float32)
    uv[:, 0] = pairs & 255
    return uv


def _tag(
    doc: dict[str, Any],
    chunk: bytearray,
    prim: dict[str, Any],
    groups: NDArray[np.uint8],
    expected: NDArray[np.float32],
    weights: NDArray[np.float32],
):
    attributes = prim["attributes"]
    accessors, views = doc["accessors"], doc["bufferViews"]
    indices = accessors[prim["indices"]]
    position = accessors[attributes["POSITION"]]
    index_view = views[indices["bufferView"]]
    vertex_view = views[position["bufferView"]]
    if indices["componentType"] != 5123 or set(attributes) != {"NORMAL", "COLOR_0", "POSITION"}:
        raise ValueError("Expected the indexed static mesh generated by stage_equipment")
    count = position["count"]
    ids = np.frombuffer(chunk, "<u2", indices["count"], index_view["byteOffset"]).copy()
    xyz = np.ndarray(
        (count, 3), "<f4", buffer=chunk, offset=vertex_view["byteOffset"], strides=(vertex_view["byteStride"], 4)
    )
    if not np.array_equal(xyz[ids[: expected.size // 3]], expected.reshape(-1, 3)):
        raise ValueError("Stage equipment and native motion face order diverged")
    del xyz
    # Static trim appended by dress() is fixed to the unarticulated support.
    corners = np.zeros(len(ids), np.uint8)
    corners[: len(groups) * 3] = np.repeat(groups, 3)
    uv = np.zeros((count, 2), "<f4")
    uv[ids, 0] = corners
    if not np.array_equal(uv[ids, 0], corners):
        uv = _split_bearings(chunk, views, vertex_view, index_view, ids, corners)
        count = len(uv)
        for item in attributes.values():
            accessors[item]["count"] = count
    mapped = np.frombuffer(chunk, "<u2", indices["count"], index_view["byteOffset"])[: weights.size].copy()
    uv[mapped, 1] = weights.ravel()
    if not np.array_equal(uv[mapped, 1], weights.ravel()):
        raise ValueError("Incompatible hose ring weights")
    attributes["TEXCOORD_0"] = len(accessors)
    accessors.append({"bufferView": len(views), "count": count, "componentType": 5126, "type": "VEC2"})
    views.append({"buffer": 0, "byteOffset": len(chunk), "byteLength": uv.nbytes, "target": 34962})
    chunk.extend(uv.tobytes())


def _motion(source: bytes, directory: Path, lod: str, nodes: set[int]) -> bytes:
    magic, version, length, size, kind = struct.unpack_from("<4sIII4s", source)
    if (magic, version, length, kind) != (b"glTF", 2, len(source), b"JSON"):
        raise ValueError(f"Invalid static GLB for {directory.name}")
    doc = json.loads(source[20 : 20 + size])
    if len(doc["meshes"]) != 1 or len(doc["nodes"]) != 1:
        raise ValueError("Stage geometry must be a single assembled mesh")
    chunk = bytearray(source[28 + size :])
    for primitive, groups, positions, weights in _assignments(directory, lod, doc, nodes):
        _tag(doc, chunk, primitive, groups, positions, weights)
    doc["buffers"][0]["byteLength"] = len(chunk)
    meta = aligned(json.dumps(doc, separators=(",", ":"), allow_nan=False).encode(), b" ")
    return (
        struct.pack("<4sIII4s", b"glTF", 2, 28 + len(meta) + len(chunk), len(meta), b"JSON")
        + meta
        + struct.pack("<I4s", len(chunk), b"BIN\0")
        + bytes(chunk)
    )


def build(content: Path) -> None:
    """Run after stage_equipment.build. The construction catalog remains static."""
    root = content / "equipment"
    target = root / "motion"
    (target / "lod").mkdir(parents=True, exist_ok=True)
    meshes = _meshes(_ENGINE)
    for key, _, _, model_id in _MODELS:
        if key not in _KEYS:
            continue
        directory = meshes[model_id].directory
        bindings = _bindings(directory)
        nodes = {node["node_id"] for node in bindings["nodes"]}
        for lod, subdir in (("high", ""), ("far", "lod")):
            name = f"{key}.glb"
            path = root / subdir / name
            source = path.read_bytes() if path.is_file() else _reference(directory, key, detail=lod == "high")
            (target / subdir / name).write_bytes(_motion(source, directory, lod, nodes))
        (target / f"{key}.json").write_text(
            json.dumps(bindings, separators=(",", ":"), allow_nan=False), encoding="utf-8"
        )
