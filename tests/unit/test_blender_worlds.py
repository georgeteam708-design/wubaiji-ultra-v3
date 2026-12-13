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


def _accessor(doc: dict[str, Any], data: memoryview, index: int) -> np.ndarray:
    attribute = doc["accessors"][index]
    view = doc["bufferViews"][attribute["bufferView"]]
    assert "byteStride" not in view
    offset = attribute.get("byteOffset", 0)
    dtype = np.dtype({5121: "u1", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[attribute["componentType"]])
    columns = {"VEC2": 2, "VEC3": 3, "VEC4": 4, "SCALAR": 1}[attribute["type"]]
    count = attribute["count"] * columns
    assert offset + count * dtype.itemsize <= view["byteLength"]
    values = np.frombuffer(data, dtype, count, view.get("byteOffset", 0) + offset).reshape(-1, columns)
    return values / np.iinfo(dtype).max if attribute.get("normalized") else values


def _geometry(doc: dict[str, Any], data: memoryview, *, scenery: bool = True) -> int:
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
                assert np.isfinite(_accessor(doc, data, attrs["TANGENT"])).all()
            normals = _accessor(doc, data, attrs["NORMAL"])
            assert np.allclose(np.linalg.norm(normals, axis=1), 1, atol=1e-4)
            vertices = _accessor(doc, data, attrs["POSITION"]).astype(np.float64)
            faces = _accessor(doc, data, primitive["indices"]).reshape(-1, 3)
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


@pytest.mark.parametrize("key", ["land", "house"])
def test_brush_keeps_placement_contract(key: str) -> None:
    doc, data = _read_model(WORLDS_DIR.parent / "brush" / f"{key}.glb")
    assert all("uri" not in image for image in doc["images"])
    assert 0 < _geometry(doc, data, scenery=False) <= 4096
    if key == "land":
        assert {"Surface", "Shore", "Littoral / rubble and reeds"} <= {mesh["name"] for mesh in doc["meshes"]}


def _closed_shells(vertices: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """Weld glTF normal/colour seams and group triangles by their shared edges."""
    from scipy.sparse import csr_matrix
    from scipy.sparse.csgraph import connected_components

    positions, inverse = np.unique(vertices, axis=0, return_inverse=True)
    welded = inverse[faces]
    edges = welded[:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2).astype(np.int64)
    count = len(positions)
    forward = edges[:, 0] * count + edges[:, 1]
    reverse = edges[:, 1] * count + edges[:, 0]
    order = forward.argsort()
    pairs = reverse.argsort()
    assert np.all(np.diff(forward[order]) > 0), "duplicate directed edge"
    assert np.array_equal(forward[order], reverse[pairs]), "open edge or inconsistent winding"
    links = csr_matrix((np.ones(len(edges), dtype=bool), (order // 3, pairs // 3)), shape=(len(faces), len(faces)))
    _, labels = connected_components(links, directed=False)
    # Count shared positions separately for two capped branches that touch at a point.
    shell_vertices = np.unique(labels[:, None].astype(np.int64) * count + welded)
    vertex_counts = np.bincount(shell_vertices // count)
    face_counts = np.bincount(labels)
    assert np.all(vertex_counts - face_counts // 2 == 2), "each shell must have Euler characteristic two"
    return labels


def _solid_part(name: str, vertices: np.ndarray, faces: np.ndarray, *, reduced: bool = False) -> None:
    labels = _closed_shells(vertices, faces)
    triangles = vertices[faces]
    a, b, c = triangles.transpose(1, 0, 2)
    cross = np.cross(b - a, c - a)
    volume = np.bincount(labels, weights=np.einsum("ij,ij->i", a, cross)) / 6
    assert np.all(volume > 1e-12), f"{name}: flat or inward-facing shell"
    area = np.bincount(labels, weights=np.linalg.norm(cross, axis=1)) / 2
    # 2V/A is the mean thickness of a thin slab, lower than the peak at a raised vein.
    thickness = 2 * volume / area
    lo = np.full((len(volume), 3), np.inf)
    hi = np.full_like(lo, -np.inf)
    np.minimum.at(lo, labels, triangles.min(axis=1))
    np.maximum.at(hi, labels, triangles.max(axis=1))
    centres = (lo + hi) / 2
    if name == "Maple foliage":
        if reduced:
            assert 200 <= len(volume) <= 600, "far canopy must retain distinct leaf clusters"
            assert np.min(np.bincount(labels)) >= 16
            assert np.all((hi - lo).max(axis=1) < 0.75)
            assert np.all(thickness > 0.01), "far cluster collapsed to a sheet"
            return
        assert 1500 <= len(volume) <= 3000, "individual leaves, not a single canopy"
        assert np.min(np.bincount(labels)) >= 12, "leaf outline too simple"
        assert np.all((hi - lo).max(axis=1) >= 0.06)
        assert np.all((hi - lo).max(axis=1) <= 0.45)
        assert thickness.min() > 0.0003
        thin, median, thick = np.quantile(thickness, [0.05, 0.5, 0.95])
        assert 0.0006 < thin < median < thick < 0.009, (thin, median, thick)
        assert thick > thin * 1.15, "uniform leaf thickness"
    else:
        assert len(volume) >= 20, "missing roots or branch network"
        assert thickness.min() > 0.0002
        assert np.linalg.eigvalsh(np.cov(centres.T))[0] > 0.03, "branches confined to one plane"
        foot = triangles[triangles[:, :, 1].max(axis=1) <= 0.025]
        assert len(foot) > 0, "trunk base missing"
        assert _clearance(foot) <= 0.02, "trunk must sit at the placement origin"


def _assert_solid_tree(path: Path, *, reduced: bool = False) -> np.ndarray:
    doc, data = _read_model(path)
    assert not doc.get("images"), "tree brush must not use texture cutouts"
    assert not doc.get("textures")
    assert len(doc["nodes"]) == len(doc["meshes"]) == len(doc["materials"]) == 2
    assert sorted(doc["scenes"][doc.get("scene", 0)]["nodes"]) == [0, 1]
    total = _geometry(doc, data, scenery=False)
    low, high = (3_000, 10_000) if reduced else (30_000, 80_000)
    assert low <= total <= high, total
    parts = {}
    for mesh in doc["meshes"]:
        (primitive,) = mesh["primitives"]
        mat = doc["materials"][primitive["material"]]
        assert mat.get("alphaMode", "OPAQUE") == "OPAQUE"
        assert not mat.get("doubleSided", False)
        assert "alphaCutoff" not in mat
        attrs = primitive["attributes"]
        points = _accessor(doc, data, attrs["POSITION"]).astype(np.float64)
        if mat["name"] == "Maple foliage":
            uv = _accessor(doc, data, attrs["TEXCOORD_0"])
            assert np.isfinite(uv).all()
            assert np.all(np.ptp(uv, axis=0) >= 0.9)
        colours = _accessor(doc, data, attrs["COLOR_0"])
        assert len(colours) == len(points)
        assert colours.shape[1] in (3, 4)
        assert np.all((colours >= 0) & (colours <= 1))
        assert np.ptp(colours[:, :3], axis=0).max() > 0.01, "missing vertex colour variation"
        if colours.shape[1] == 4:
            assert np.all(colours[:, 3] == 1)
        faces = _accessor(doc, data, primitive["indices"]).reshape(-1, 3)
        assert len(np.unique(faces)) == len(points), "unused vertices can distort bounds"
        parts[mat["name"]] = points, faces
    assert set(parts) == {"Maple bark", "Maple foliage"}
    all_points = np.concatenate([points for points, _ in parts.values()])
    width, height, depth = np.ptp(all_points, axis=0)
    assert abs(all_points[:, 1].min()) <= 0.01
    assert 3.9 <= height <= 4.7, height
    assert 3.0 <= min(width, depth) <= max(width, depth) <= 5.3, (width, depth)
    for name, (points, faces) in parts.items():
        _solid_part(name, points, faces, reduced=reduced)
    return np.stack((all_points.min(axis=0), all_points.max(axis=0)))


def test_tree_brush_is_solid_geometry() -> None:
    folder = WORLDS_DIR.parent / "brush"
    near = _assert_solid_tree(folder / "tree.glb")
    far = _assert_solid_tree(folder / "tree_lod.glb", reduced=True)
    assert np.linalg.norm(near.mean(axis=0) - far.mean(axis=0)) <= 0.2
    assert np.linalg.norm(np.ptp(near, axis=0) - np.ptp(far, axis=0)) <= 0.2


@pytest.mark.parametrize("key", sorted({world.key for world in WORLDS} | {"aether", "quay"}))
def test_runtime_world_preserves_fountain_clearance_and_textures(key: str) -> None:
    doc, data = _read_model(WORLDS_DIR / f"{key}.glb")
    _materials(doc, data, key)
    assert _geometry(doc, data) > 0
