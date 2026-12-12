"""GLB contract tests using only the shipped binary and the authoring module."""

from __future__ import annotations

import json
import math
import struct
from collections.abc import Callable, Iterator
from itertools import batched
from pathlib import Path
from typing import Any

import pytest
from tools.generate_worlds import World, aurora, cloud, ember, forest, tide

from wubaiji.infrastructure.world_environments import WORLDS, world_camera_pose

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.unit

type Row = tuple[float, ...]
type Document = dict[str, Any]


def read_glb(key: str) -> tuple[Document, bytes]:
    source = (ROOT / "assets" / "worlds" / f"{key}.glb").read_bytes()
    magic, version, length, size, kind = struct.unpack_from("<4sIII4s", source)
    assert (magic, version, length, kind) == (b"glTF", 2, len(source), b"JSON")
    assert size % 4 == 0
    assert length <= 2_500_000
    doc = json.loads(source[20 : 20 + size])
    n, kind = struct.unpack_from("<I4s", source, 20 + size)
    data = source[28 + size :]
    assert kind == b"BIN\0"
    assert len(data) == n
    assert doc["buffers"] == [{"byteLength": n}]
    return doc, data


def read_mesh(doc: Document, data: bytes) -> Iterator[tuple[str, list[Row], list[int]]]:
    for i in doc["scenes"][doc["scene"]]["nodes"]:
        node = doc["nodes"][i]
        assert set(node) == {"name", "mesh"}
        for prim in doc["meshes"][node["mesh"]]["primitives"]:
            attrs = prim["attributes"]
            assert prim["mode"] == 4
            assert 0 <= prim["material"] < len(doc["materials"])
            pos, norm, col, idx = [
                doc["accessors"][a] for a in (attrs["POSITION"], attrs["NORMAL"], attrs["COLOR_0"], prim["indices"])
            ]
            assert pos["bufferView"] == norm["bufferView"] == col["bufferView"]
            assert pos["count"] == norm["count"] == col["count"]
            assert pos["componentType"] == norm["componentType"] == 5126
            assert col["componentType"] == idx["componentType"] == 5123
            assert col["normalized"]
            assert norm["byteOffset"] == 12
            assert col["byteOffset"] == 24
            view = doc["bufferViews"][pos["bufferView"]]
            assert view["byteStride"] == 32
            assert view["byteLength"] == 32 * pos["count"]
            rows = list(struct.iter_unpack("<6f4H", data[view["byteOffset"] : view["byteOffset"] + view["byteLength"]]))
            assert len(rows) == pos["count"]
            assert all(r[9] == 65535 for r in rows)
            ib = doc["bufferViews"][idx["bufferView"]]
            ids = list(struct.unpack_from(f"<{idx['count']}H", data, ib["byteOffset"]))
            assert ids
            assert max(ids) < len(rows)
            assert len(ids) % 3 == 0
            yield node["name"], rows, ids


def clearance(a: Row, b: Row, c: Row) -> float:
    """Shortest distance in XZ, accounting for triangles straddling the origin."""
    minimum = math.inf
    signs = []
    for p, q in ((a, b), (b, c), (c, a)):
        x, z = p[0], p[2]
        dx, dz = q[0] - x, q[2] - z
        length = dx * dx + dz * dz
        signs.append(x * dz - z * dx)
        t = min(1, max(0, -(x * dx + z * dz) / length)) if length else 0
        minimum = min(minimum, math.hypot(x + t * dx, z + t * dz))
    if min(signs) > 0 or max(signs) < 0:
        return 0
    return minimum


def verify_face(a: Row, b: Row, c: Row) -> None:
    x, y, z = b[0] - a[0], b[1] - a[1], b[2] - a[2]
    u, v, t = c[0] - a[0], c[1] - a[1], c[2] - a[2]
    nx, ny, nz = y * t - z * v, z * u - x * t, x * v - y * u
    area = math.hypot(nx, ny, nz)
    assert area > 1e-7
    assert nx * a[3] + ny * a[4] + nz * a[5] > 0.95 * area


@pytest.mark.parametrize("make", [tide, cloud, aurora, forest, ember])
def test_matches_offline_generator(make: Callable[[], World]) -> None:
    shipped = (ROOT / "assets" / "worlds" / f"{make.__name__}.glb").read_bytes()
    assert shipped == make().binary()


@pytest.mark.parametrize("key", [world.key for world in WORLDS])
def test_world_preview_matches_capture_dimensions(key: str) -> None:
    with (ROOT / "assets" / "worlds" / f"{key}.png").open("rb") as preview:
        header = preview.read(24)
    assert header[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack_from(">4sII", header, 12) == (b"IHDR", 1280, 720)


@pytest.mark.parametrize("key", [world.key for world in WORLDS])
def test_fountain_clearance_and_materials(key: str) -> None:
    doc, data = read_glb(key)
    assert not {"images", "textures", "animations", "extensions", "cameras"}.intersection(doc)
    assert len(doc["materials"]) <= 5
    assert any(max(mat["emissiveFactor"]) > 0 for mat in doc["materials"])
    count = 0
    for name, rows, ids in read_mesh(doc, data):
        count += len(ids) // 3
        for v in rows:
            assert all(map(math.isfinite, v))
            assert abs(math.hypot(*v[3:6]) - 1) < 1e-5
            assert math.hypot(v[0], v[2]) <= 170
            assert v[2] <= 0 or abs(v[0]) > 65
        for i, j, k in batched(ids, 3, strict=True):
            a, b, c = rows[i], rows[j], rows[k]
            verify_face(a, b, c)
            assert clearance(a, b, c) >= 75, name
    assert 0 < count <= 32000


@pytest.mark.parametrize(
    ("key", "prefix"),
    [
        ("tide", "Heliostat"),
        ("cloud", "Sanctuary"),
        ("aurora", "Sidereal clock"),
        ("forest", "Orchard"),
        ("ember", "Furnace / heart"),
    ],
)
def test_landmark_fits_both_default_cameras_and_world(key: str, prefix: str) -> None:
    rows = [r for name, vertices, _ in read_mesh(*read_glb(key)) if name.startswith(prefix) for r in vertices]
    assert rows
    camera = world_camera_pose()
    # The build view must also include the full skyline above the focal point.
    crown = {"forest": "Verdant canopy", "ember": "Furnace / broken rim"}.get(key)
    skyline = []
    if crown:
        skyline = [r for name, vertices, _ in read_mesh(*read_glb(key)) if name.startswith(crown) for r in vertices]
        assert skyline
    for dist, pitch, target, fov, points in (
        (24, 0.12, 0, 45, rows),
        (math.hypot(6.5, 24), math.atan2(6.5, 24), 1.5, 45, rows),
        (camera["distance"], camera["pitch"], camera["target"][1], camera["fov_deg"], rows + skyline),
    ):
        for x, y, z, *_ in points:
            depth = dist - (y - target) * math.sin(pitch) - z * math.cos(pitch)
            height = (y - target) * math.cos(pitch) - z * math.sin(pitch)
            half = depth * math.tan(math.radians(fov / 2))
            assert abs(height) < half
            assert abs(x) < half * 4 / 3


def test_clearance_handles_crossings_and_vertical_faces() -> None:
    assert clearance((80, 0, 0), (-80, 0, 80), (-80, 0, -80)) == 0
    assert clearance((-80, 0, 60), (80, 0, 60), (80, 0, 90)) == 60
    assert clearance((75, 0, 1), (75, 1, 1), (75, 2, -1)) == 75
