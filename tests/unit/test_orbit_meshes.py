"""Headless checks for the smooth, textured selection planets shipped in the atlas."""

from __future__ import annotations

import hashlib
import json
import struct
import zlib

import numpy as np
import pytest
from tests.unit.test_world_meshes import Document
from tools.generate_orbits import BASE, KEYS, build

from wubaiji.infrastructure.world_environments import WORLDS

pytestmark = pytest.mark.unit


def _unpack(blob: bytes) -> tuple[Document, bytes]:
    magic, version, length, size, kind = struct.unpack_from("<4sIII4s", blob)
    assert (magic, version, length, kind) == (b"glTF", 2, len(blob), b"JSON")
    doc = json.loads(blob[20 : 20 + size])
    payload = blob[28 + size :]
    assert size % 4 == len(payload) % 4 == 0
    assert struct.unpack_from("<I4s", blob, 20 + size) == (len(payload), b"BIN\0")
    assert doc["buffers"] == [{"byteLength": len(payload)}]
    assert not {"animations", "extensions", "cameras", "skins"}.intersection(doc)
    assert doc["scenes"][doc["scene"]]["nodes"] == [0]
    assert len(doc["nodes"]) == len(doc["meshes"]) == 1
    assert doc["nodes"][0]["mesh"] == 0
    assert set(doc["nodes"][0]) <= {"name", "mesh"}
    return doc, payload


def _view(doc: Document, data: bytes, index: int) -> memoryview:
    view = doc["bufferViews"][index]
    assert view["buffer"] == 0
    start = view.get("byteOffset", 0)
    end = start + view["byteLength"]
    assert start % 4 == 0
    assert 0 <= start < end <= len(data)
    return memoryview(data)[start:end]


def _mesh(doc: Document, data: bytes) -> tuple[np.ndarray, np.ndarray]:
    vertices, triangles = [], []
    offset = 0
    for part in doc["meshes"][0]["primitives"]:
        assert part.get("mode", 4) == 4
        assert 0 <= part["material"] < len(doc["materials"])
        attrs = part["attributes"]
        pos, normal, uv = [doc["accessors"][attrs[k]] for k in ("POSITION", "NORMAL", "TEXCOORD_0")]
        assert pos["bufferView"] == normal["bufferView"] == uv["bufferView"]
        assert pos["count"] == normal["count"] == uv["count"]
        assert pos["componentType"] == normal["componentType"] == uv["componentType"] == 5126
        assert (pos["type"], normal["type"], uv["type"]) == ("VEC3", "VEC3", "VEC2")
        assert (pos.get("byteOffset", 0), normal["byteOffset"], uv["byteOffset"]) == (0, 12, 24)
        assert doc["bufferViews"][pos["bufferView"]]["byteStride"] == 32
        rows = np.frombuffer(_view(doc, data, pos["bufferView"]), "<f4").reshape(pos["count"], 8)
        np.testing.assert_allclose(rows[:, :3].min(axis=0), pos["min"], atol=1e-6)
        np.testing.assert_allclose(rows[:, :3].max(axis=0), pos["max"], atol=1e-6)
        indices = doc["accessors"][part["indices"]]
        assert (indices["type"], indices["componentType"], indices.get("byteOffset", 0)) == ("SCALAR", 5123, 0)
        ids = np.frombuffer(_view(doc, data, indices["bufferView"]), "<u2")
        assert ids.size == indices["count"]
        assert ids.max() < min(len(rows), 65535)  # Reserved restart index.
        vertices.append(rows)
        triangles.append(ids.astype(np.int64).reshape(-1, 3) + offset)
        offset += len(rows)
    return np.concatenate(vertices), np.concatenate(triangles)


def _pixels(png: memoryview, size: int) -> np.ndarray:
    """Decode the author's RGB8 PNG subset (None/Sub) independently of the exporter."""
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack_from(">4sIIBBBBB", png, 12) == (b"IHDR", size, size, 8, 2, 0, 0, 0)
    cursor = 8
    compressed = bytearray()
    while cursor < len(png):
        length, tag = struct.unpack_from(">I4s", png, cursor)
        end = cursor + 8 + length
        assert zlib.crc32(png[cursor + 4 : end]) == struct.unpack_from(">I", png, end)[0]
        if tag == b"IDAT":
            compressed.extend(png[cursor + 8 : end])
        cursor = end + 4
    assert png[-8:] == b"IEND\xaeB\x60\x82"
    scan = np.frombuffer(zlib.decompress(compressed), np.uint8).reshape(size, 1 + 3 * size)
    assert scan[:, 0].max() <= 1
    rgb = scan[:, 1:].reshape(size, size, 3).copy()
    sub = scan[:, 0] == 1
    rgb[sub] = np.cumsum(rgb[sub], axis=1, dtype=np.uint8)
    return rgb


@pytest.mark.parametrize("key", KEYS)
def test_orbit_generator_is_deterministic_at_preview_resolution(key: str) -> None:
    preview = build(key, size=64).binary()
    assert preview == build(key, size=64).binary()
    doc, data = _unpack(preview)
    assert _mesh(doc, data)[1].size > 0
    for image in doc["images"]:
        _pixels(_view(doc, data, image["bufferView"]), 64)


def test_five_distinct_planets_fit_packaging_budget() -> None:
    assert tuple(world.key for world in WORLDS) == KEYS
    paths = [BASE / f"{key}.glb" for key in KEYS]
    assert sum(path.stat().st_size for path in paths) <= 60 * 1024**2
    assert len({hashlib.sha256(_unpack(p.read_bytes())[1]).digest() for p in paths}) == len(KEYS)


@pytest.mark.parametrize("key", KEYS)
def test_orbit_is_one_closed_smooth_shell_with_relief(key: str) -> None:
    rows, faces = _mesh(*_unpack((BASE / f"{key}.glb").read_bytes()))
    assert np.isfinite(rows).all()
    # DX12 uses a wrap sampler. Keep the footprint inside the end texels.
    uv = rows[:, 6:]
    assert uv.min() >= 0.5 / 1024
    assert uv.max() <= 1 - 0.5 / 1024
    assert np.ptp(uv[faces], axis=1).max() < 0.05
    points, normals = rows[:, :3], rows[:, 3:6]
    np.testing.assert_allclose(np.linalg.norm(normals, axis=1), 1, atol=1e-5)
    assert (np.sum(points * normals, axis=1) > 0).all()
    a, b, c = (points[idx] for idx in faces.T)
    assert (np.sum(a * np.cross(b - a, c - a), axis=1) > 0).all()

    # UV seams and material boundaries may duplicate a point but must not split its normal.
    welded, first, inverse = np.unique(points, axis=0, return_index=True, return_inverse=True)
    np.testing.assert_allclose(normals[first[inverse]], normals, atol=1e-5)
    radius = np.linalg.norm(welded, axis=1)
    assert 5.0 < radius.min() < radius.max() <= 7.8
    assert np.linalg.norm(welded.mean(axis=0)) < 0.05
    assert radius.mean() == pytest.approx(5.5, abs=0.1)
    assert np.ptp(radius) > 0.01
    assert (welded.min(axis=0) < -5.1).all()
    assert (welded.max(axis=0) > 5.1).all()

    # Every directed edge appears once and has a reverse. A spherical shell has V - E + F == 2.
    count = len(welded)
    edges = inverse[faces][:, [0, 1, 1, 2, 2, 0]].reshape(-1, 2)
    forward = np.sort(edges[:, 0] * count + edges[:, 1])
    assert (np.diff(forward) > 0).all()
    np.testing.assert_array_equal(forward, np.sort(edges[:, 1] * count + edges[:, 0]))
    assert count - len(edges) // 2 + len(faces) == 2


@pytest.mark.parametrize("key", KEYS)
def test_orbit_embeds_distinct_albedo_and_linear_normal_maps(key: str) -> None:
    doc, data = _unpack((BASE / f"{key}.glb").read_bytes())
    albedo, normal = set(), set()
    for mat in doc["materials"]:
        pbr = mat["pbrMetallicRoughness"]
        assert 0 <= pbr["roughnessFactor"] <= 1
        assert 0 <= pbr["metallicFactor"] <= 1
        assert mat.get("alphaMode", "OPAQUE") == "OPAQUE"
        assert all(0 <= x <= 1 for x in mat.get("emissiveFactor", (0, 0, 0)))
        albedo.add(doc["textures"][pbr["baseColorTexture"]["index"]]["source"])
        normal.add(doc["textures"][mat["normalTexture"]["index"]]["source"])
    assert len(albedo) == len(normal) == 2
    assert albedo.isdisjoint(normal)
    assert albedo | normal == set(range(len(doc["images"])))
    meridians = {}
    for index, image in enumerate(doc["images"]):
        assert image["mimeType"] == "image/png"
        assert "uri" not in image
        rgb = _pixels(_view(doc, data, image["bufferView"]), 1024)
        meridians[index] = rgb[:, [0, -1]]
        assert np.ptp(rgb[[0, -1]], axis=1).max() == 0
        if index in normal:
            assert rgb[:, :, 2].min() >= 128
            vectors = rgb.astype(np.float32) / 127.5 - 1.0
            np.testing.assert_allclose(np.linalg.norm(vectors, axis=2), 1, atol=0.015)
            assert np.ptp(rgb[:, :, 0]) > 5
        else:
            assert np.ptp(rgb, axis=2).max() > 30
            assert np.ptp(rgb.reshape(-1, 3), axis=0).max() > 50
    # At the two cut meridians the hemispheres share both colour and tangent frame.
    for first, second in (albedo, normal):
        np.testing.assert_array_equal(meridians[first], meridians[second][:, ::-1])


def test_free_orbit_has_a_textured_globe_and_a_separate_graduated_ring() -> None:
    from itertools import batched

    from tests.unit.test_world_meshes import read_mesh, verify_face

    assert "free" not in KEYS
    paths = [BASE / f"{key}.glb" for key in (*KEYS, "free")]
    assert sum(path.stat().st_size for path in paths) < 60 * 1024**2
    preview = build("free", size=64).binary()
    assert preview == build("free", size=64).binary()
    for blob, resolution in ((preview, 64), (paths[-1].read_bytes(), 1024)):
        magic, version, length, size, kind = struct.unpack_from("<4sIII4s", blob)
        assert (magic, version, length, kind) == (b"glTF", 2, len(blob), b"JSON")
        doc = json.loads(blob[20 : 20 + size])
        data = blob[28 + size :]
        assert struct.unpack_from("<I4s", blob, 20 + size) == (len(data), b"BIN\0")
        assert doc["buffers"] == [{"byteLength": len(data)}]
        assert doc["scenes"][doc["scene"]]["nodes"] == [0, 1]
        assert len(doc["nodes"]) == len(doc["meshes"]) == 2
        assert [node["mesh"] for node in doc["nodes"]] == [0, 1]
        assert all(set(node) == {"name", "mesh"} for node in doc["nodes"])
        assert len(doc["images"]) == 4
        for image in doc["images"]:
            assert "uri" not in image
            _pixels(_view(doc, data, image["bufferView"]), resolution)
        for mesh_id, mesh in enumerate(doc["meshes"]):
            for part in mesh["primitives"]:
                material = doc["materials"][part["material"]]
                assert ("baseColorTexture" in material["pbrMetallicRoughness"]) == (mesh_id == 0)
                assert ("normalTexture" in material) == (mesh_id == 0)
        rows, faces = _mesh(doc, data)
        assert np.isfinite(rows).all()
        assert faces.size > 0
        radius = np.linalg.norm(rows[:, :3], axis=1)
        assert radius.mean() == pytest.approx(5.5, abs=0.1)
        assert radius.max() < 6.1
        assert (np.sum(rows[:, :3] * rows[:, 3:6], axis=1) > 0).all()
        ring = {**doc, "scene": 0, "scenes": [{"nodes": [1]}]}
        marks = []
        for _, vertices, ids in read_mesh(ring, data):
            marks.extend(row[:3] for row in vertices)
            for i, j, k in batched(ids, 3, strict=True):
                verify_face(vertices[i], vertices[j], vertices[k])
        assert marks
        distances = np.linalg.norm(marks, axis=1)
        assert radius.max() < distances.min() < distances.max() < 6.1
        assert (np.ptp(marks, axis=0)[[0, 2]] > 10).all()
