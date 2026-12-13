"""Test the actual Godot runtime files without requiring a Blender installation."""

from __future__ import annotations

import json
import struct
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from wubaiji.infrastructure._godot_models import validate_model
from wubaiji.infrastructure.world_environments import WORLDS

pytestmark = pytest.mark.unit
ROOT = Path(__file__).resolve().parents[2]
WORLDS_DIR = ROOT / "assets" / "stage" / "worlds"
TERRAIN = ROOT / "tools" / "asset_pipeline" / "terrain"


def _clearance(triangles: np.ndarray) -> float:
    """Drop perpendiculars to edges and reject any projected face enclosing the origin."""
    xz = triangles[:, :, (0, 2)]
    dxz = np.roll(xz, -1, axis=1) - xz
    signs = xz[:, :, 0] * dxz[:, :, 1] - xz[:, :, 1] * dxz[:, :, 0]
    if np.any((signs.max(axis=1) < 0) | (signs.min(axis=1) > 0)):
        return 0.0
    length_squared = np.maximum(1e-12, (dxz * dxz).sum(axis=2))
    projection = -(dxz * xz).sum(axis=2) / length_squared
    nearest = xz + dxz * np.clip(projection, 0, 1)[:, :, None]
    return float(np.sqrt((nearest * nearest).sum(axis=2).min()))


def _geometry(doc: dict[str, Any], data: memoryview, *, scenery: bool = True) -> int:
    def read(index: int) -> np.ndarray:
        attribute = doc["accessors"][index]
        view = doc["bufferViews"][attribute["bufferView"]]
        assert "byteStride" not in view
        offset = attribute.get("byteOffset", 0)
        dtype = np.dtype({5123: "<u2", 5125: "<u4", 5126: "<f4"}[attribute["componentType"]])
        columns = {"VEC3": 3, "VEC4": 4, "SCALAR": 1}[attribute["type"]]
        count = attribute["count"] * columns
        assert offset + count * dtype.itemsize <= view["byteLength"]
        return np.frombuffer(data, dtype, count, view.get("byteOffset", 0) + offset).reshape(-1, columns)

    # The baked world is already in glTF Y-up metres. No hidden object offsets.
    assert all(node.keys() <= {"name", "mesh"} for node in doc["nodes"])
    assert sorted(node["mesh"] for node in doc["nodes"]) == list(range(len(doc["meshes"])))
    total = 0
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            assert primitive.get("mode", 4) == 4
            attrs = primitive["attributes"]
            assert {"POSITION", "NORMAL", "COLOR_0"} <= attrs.keys()
            if "normalTexture" in doc["materials"][primitive["material"]]:
                assert {"TEXCOORD_0", "TANGENT"} <= attrs.keys()
                assert np.isfinite(read(attrs["TANGENT"])).all()
            normals = read(attrs["NORMAL"])
            assert np.allclose(np.linalg.norm(normals, axis=1), 1, atol=1e-4)
            vertices = read(attrs["POSITION"]).astype(np.float64)
            faces = read(primitive["indices"]).reshape(-1, 3)
            triangles = vertices[faces]
            a, b, c = triangles.transpose(1, 0, 2)
            assert np.all(np.linalg.norm(np.cross(b - a, c - a), axis=1) > 1e-9)
            if scenery:
                assert _clearance(triangles) >= 75, mesh["name"]
            elif mesh["name"] == "Surface":
                assert np.allclose(vertices[:, 1], 0.45)
                assert np.linalg.norm(vertices[:, (0, 2)], axis=1).max() == pytest.approx(1)
            elif mesh["name"].startswith("Littoral /"):
                assert vertices[:, 1].max() < 0.45
            total += len(faces)
    return total


def _materials(doc: dict[str, Any], data: memoryview, key: str) -> None:
    scans = 0
    for image in doc["images"]:
        assert "uri" not in image
        view = doc["bufferViews"][image["bufferView"]]
        start = view.get("byteOffset", 0)
        payload = data[start : start + view["byteLength"]]
        if image["mimeType"] == "image/jpeg":
            assert payload == (TERRAIN / (image["name"] + ".jpg")).read_bytes()
            scans += 1
        else:
            assert image["mimeType"] == "image/png"
            assert payload[:8] == b"\x89PNG\r\n\x1a\n"
    assert scans == 3
    if key in ("tide", "aether"):
        by_name = {material["name"]: material for material in doc["materials"]}
        if key == "aether":
            assert by_name["Maple foliage"]["alphaMode"] == "MASK"
            assert by_name["Armillary / blue crystal"]["emissiveFactor"][2] > 0.1
            assert by_name["Armillary / engraved brass"]["pbrMetallicRoughness"]["metallicFactor"] > 0.5
            surface_names = ("Ivory arcade",)
        else:
            surface_names = ("Weathered copper", "Porcelain")
        used = set()
        for name in surface_names:
            material = by_name[name]
            pbr = material["pbrMetallicRoughness"]
            for slot in (material["normalTexture"], pbr["baseColorTexture"], pbr["metallicRoughnessTexture"]):
                used.add(doc["textures"][slot["index"]]["source"])
        assert len(used) == 3 * len(surface_names)
        assert all(doc["images"][index]["mimeType"] == "image/png" for index in used)


def _read_model(path: Path) -> tuple[dict[str, Any], memoryview]:
    validate_model(path)
    raw = path.read_bytes()
    size = struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20 : 20 + size])
    length, kind = struct.unpack_from("<I4s", raw, 20 + size)
    data = memoryview(raw)[28 + size :]
    assert kind == b"BIN\x00"
    assert len(data) == length
    assert doc["buffers"] == [{"byteLength": length}]
    assert not {"animations", "cameras", "skins"}.intersection(doc)
    assert len(raw) <= 60 * 1024**2
    return doc, data


@pytest.mark.parametrize("key", ["land", "tree", "house"])
def test_brush_keeps_placement_and_cutout_contract(key: str) -> None:
    doc, data = _read_model(WORLDS_DIR.parent / "brush" / f"{key}.glb")
    assert all("uri" not in image for image in doc["images"])
    assert 0 < _geometry(doc, data, scenery=False) <= 4096
    if key == "land":
        assert {"Surface", "Shore", "Littoral / rubble and reeds"} <= {mesh["name"] for mesh in doc["meshes"]}
    if key == "tree":
        leaves = next(m for m in doc["materials"] if m["name"] == "Maple foliage")
        assert leaves["alphaMode"] == "MASK"
        assert leaves["alphaCutoff"] == pytest.approx(0.36)
        assert leaves["doubleSided"]


@pytest.mark.parametrize("key", sorted({world.key for world in WORLDS} | {"aether", "quay"}))
def test_runtime_world_preserves_fountain_clearance_and_textures(key: str) -> None:
    doc, data = _read_model(WORLDS_DIR / f"{key}.glb")
    _materials(doc, data, key)
    assert _geometry(doc, data) > 0
