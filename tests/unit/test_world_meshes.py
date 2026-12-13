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
WORLD_ASSETS = ROOT / "assets" / "worlds"
AURORA_CLOCK = "Sidereal clock"
LANDMARKS = (
    ("tide", "Heliostat"),
    ("cloud", "Sanctuary"),
    ("aurora", AURORA_CLOCK),
    ("forest", "Orchard"),
    ("ember", "Furnace / heart"),
)
# Fixed 16:9 show camera with a 45-degree vertical field of view.
SHOW_PITCH = 0.095
SHOW_EYE_Y = 6 + 64 * math.sin(SHOW_PITCH)
SHOW_EYE_Z = -4 + 64 * math.cos(SHOW_PITCH)
SHOW_HALF_WIDTH = 16 / 9 * math.tan(math.radians(45 / 2))
pytestmark = pytest.mark.unit

type Row = tuple[float, ...]
type Document = dict[str, Any]


def read_glb(key: str) -> tuple[Document, bytes]:
    source = (WORLD_ASSETS / f"{key}.glb").read_bytes()
    magic, version, length, size, kind = struct.unpack_from("<4sIII4s", source)
    assert (magic, version, length, kind) == (b"glTF", 2, len(source), b"JSON")
    assert size % 4 == 0
    # The coastal trees share a scene with the new eroded banks. The complete
    # atlas is also bounded independently of this per-map allocation.
    assert length <= 7_000_000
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
            assert max(ids) < len(rows) <= 65535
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
    for corner in (a, b, c):
        assert nx * corner[3] + ny * corner[4] + nz * corner[5] > 0.95 * area


@pytest.mark.parametrize("make", [tide, cloud, aurora, forest, ember])
def test_matches_offline_generator(make: Callable[[], World]) -> None:
    shipped = (WORLD_ASSETS / f"{make.__name__}.glb").read_bytes()
    assert shipped == make().binary()


@pytest.mark.parametrize("key", [world.key for world in WORLDS])
def test_world_preview_matches_capture_dimensions(key: str) -> None:
    with (WORLD_ASSETS / f"{key}.png").open("rb") as preview:
        header = preview.read(24)
    assert header[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack_from(">4sII", header, 12) == (b"IHDR", 1280, 720)


def test_all_worlds_fit_the_combined_mesh_and_texture_budget() -> None:
    # Five original textured maps, plus at most 10 MiB for all relief and vegetation.
    total = sum((WORLD_ASSETS / f"{world.key}.glb").stat().st_size for world in WORLDS)
    assert total <= 21_580_904 + 10 * 1024**2


@pytest.mark.parametrize("key", [world.key for world in WORLDS])
def test_front_slopes_have_depth_and_leave_the_outer_layer_clear(key: str) -> None:
    """A cylindrical curtain with a tinted middle row has no gullies or lateral faces."""
    bands = []
    for name, rows, _ in read_mesh(*read_glb(key)):
        if not name.endswith(" / ridgeline"):
            continue
        radii = [math.hypot(x, z) for x, _, z, *_ in rows]
        bands.append((min(radii), max(radii)))
        assert max(radii) - min(radii) > 5
        oblique = 0
        for x, _, z, nx, _, nz, *_ in rows:
            oblique += abs(nx * z - nz * x) > 0.16 * math.hypot(x, z)
        assert oblique > len(rows) // 12
        bearings: dict[float, set[float]] = {}
        for x, y, z, *_ in rows:
            bearings.setdefault(round(math.atan2(x, -z), 4), set()).add(y)
        assert sum(len(levels) >= 9 for levels in bearings.values()) > 200
    bands.sort()
    assert len(bands) == (1 if key == "aurora" else 2)
    if len(bands) == 2:
        assert bands[0][1] + 1.0 < bands[1][0]


@pytest.mark.parametrize("key", [world.key for world in WORLDS])
def test_fountain_clearance_and_materials(key: str) -> None:
    doc, data = read_glb(key)
    assert not {"animations", "extensions", "cameras"}.intersection(doc)
    assert len(doc["images"]) == len(doc["textures"]) == 3
    assert [img["name"].split("_")[-2] for img in doc["images"]] == ["diff", "gl", "arm"]
    textured = [m for m in doc["materials"] if "normalTexture" in m]
    assert textured
    for mat in textured:
        pbr = mat["pbrMetallicRoughness"]
        assert pbr["baseColorTexture"]["index"] == 0
        assert mat["normalTexture"]["index"] == 1
        assert pbr["metallicRoughnessTexture"]["index"] == mat["occlusionTexture"]["index"] == 2
        assert 0 < mat["occlusionTexture"]["strength"] <= 1
    if key == "ember":
        name = "KHR_materials_emissive_strength"
        assert doc["extensionsUsed"] == [name]
        core = next(m for m in doc["materials"] if m["name"] == "Fire opal")
        assert max(core["emissiveFactor"]) == 1
        assert core["extensions"][name]["emissiveStrength"] > 1
    assert sum(doc["bufferViews"][img["bufferView"]]["byteLength"] for img in doc["images"]) <= 1_900_000
    assert all(img["mimeType"] == "image/jpeg" and "uri" not in img for img in doc["images"])
    assert len(doc["materials"]) <= 5
    assert any(max(mat["emissiveFactor"]) > 0 for mat in doc["materials"])
    count = relief = slopes = rock = waterfront_bytes = 0
    rear_high = rear_low = False
    for name, rows, ids in read_mesh(doc, data):
        outer = name == "Outer range / watershed"
        if outer:
            relief += len(ids) // 3
            rear_high |= any(v[1] > 15 and math.hypot(v[0], v[2]) > 325 for v in rows)
            rear_low |= any(v[1] < 0 and math.hypot(v[0], v[2]) > 600 for v in rows)
        elif name.endswith(" / ridgeline"):
            slopes += len(ids) // 3
        elif name.endswith((" / tidal arch", " / fault scarps", " / sea cliffs", " / travertine", " / jointed capes")):
            rock += len(ids) // 3
        else:
            count += len(ids) // 3
            waterfront_bytes += 32 * len(rows) + 2 * len(ids)
        for v in rows:
            assert all(map(math.isfinite, v))
            assert abs(math.hypot(*v[3:6]) - 1) < 1e-5
            assert math.hypot(v[0], v[2]) <= (720 if outer else 170)
            assert v[2] <= 0 or abs(v[0]) > 65
        for i, j, k in batched(ids, 3, strict=True):
            a, b, c = rows[i], rows[j], rows[k]
            verify_face(a, b, c)
            assert clearance(a, b, c) >= 75, name
    canopy = key in ("cloud", "forest")
    assert 0 < count <= 32000 + (10000 if canopy else 0)
    assert waterfront_bytes <= 2_500_000 + (1_020_000 if canopy else 0)
    assert 0 < slopes <= 16000
    assert rock <= 41000
    assert count + rock + slopes + relief <= 78000
    assert 0 < relief <= 12500
    assert rear_low
    assert rear_high


@pytest.mark.parametrize("offset", [-0.5, 0.5])
def test_aurora_far_ridge_covers_horizon(offset: float) -> None:
    """Keep the sky/water seam hidden across the 16:9 show camera, even between peaks."""
    eye_y = SHOW_EYE_Y + offset
    half_width = SHOW_HALF_WIDTH * math.cos(SHOW_PITCH)
    spans: list[tuple[float, float]] = []
    for name, rows, ids in read_mesh(*read_glb("aurora")):
        if not name.startswith("Boreal / divide"):
            continue
        for i, j, k in batched(ids, 3, strict=True):
            a, b, c = rows[i], rows[j], rows[k]
            left, right = math.inf, -math.inf
            for p, q in ((a, b), (b, c), (c, a)):
                if (p[1] > eye_y) == (q[1] > eye_y):
                    continue
                t = (eye_y - p[1]) / (q[1] - p[1])
                x = p[0] + t * (q[0] - p[0])
                z = p[2] + t * (q[2] - p[2])
                assert z < SHOW_EYE_Z
                # With glTF's counterclockwise winding the rising edge is on the right.
                if q[1] > p[1]:
                    right = x / (SHOW_EYE_Z - z)
                else:
                    left = x / (SHOW_EYE_Z - z)
            if left < right:
                spans.append((left, right))

    covered = -half_width
    for left, right in sorted(spans):
        assert left <= covered + 1e-6, f"Gap in the ridge at y={eye_y:.2f} m, x/depth={covered:.4f}..{left:.4f}"
        covered = max(covered, right)
        if covered >= half_width:
            break
    assert covered >= half_width, f"Insufficient front-facing ridge coverage at y={eye_y:.2f} m"


def test_aurora_clock_leaves_central_quarter_for_fountain() -> None:
    """Keep the meridian observatory on one side of the central jet corridor."""
    positions: list[float] = []
    for name, rows, _ in read_mesh(*read_glb("aurora")):
        if not name.startswith(AURORA_CLOCK):
            continue
        for x, y, z, *_ in rows:
            depth = (SHOW_EYE_Z - z) * math.cos(SHOW_PITCH) - (y - SHOW_EYE_Y) * math.sin(SHOW_PITCH)
            assert depth > 0
            positions.append(x / (2 * SHOW_HALF_WIDTH * depth))
    assert positions
    assert max(map(abs, positions)) < 0.5
    assert min(positions) > 1 / 8 or max(positions) < -1 / 8


@pytest.mark.parametrize(("key", "prefix"), LANDMARKS)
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


def test_tide_drum_has_recessed_windows_and_a_roof_lantern() -> None:
    """All sixteen masonry bays connect a raised arch to a deep inner jamb."""
    radius = 6.94
    bays = set()
    peak = 0.0
    for name, rows, ids in read_mesh(*read_glb("tide")):
        if name != "Estuary / meridian dome":
            continue
        local = [((x - 77) / radius, (y - 27) / radius, (z + 93) / radius) for x, y, z, *_ in rows]
        peak = max((y for x, y, z in local if math.hypot(x, z) < 0.1 and y > peak), default=peak)
        for face in batched(ids, 3, strict=True):
            corners = [local[i] for i in face]
            if not all(0.50 < y < 1.10 for _, y, _ in corners):
                continue
            radii = [math.hypot(x, z) for x, _, z in corners]
            if 0.88 < min(radii) < 0.91 and 1.01 < max(radii) < 1.03:
                x, _, z = corners[0]
                bays.add(int(math.atan2(-z, x) % math.tau * 16 / math.tau))
    assert bays == set(range(16))
    assert 2.36 < peak < 2.52


def test_tide_span_supports_a_full_width_walk_and_below_deck_bracing() -> None:
    length = math.hypot(88, 28)
    timber = braces = 0
    for name, rows, ids in read_mesh(*read_glb("tide")):
        if name != "Estuary / suspension bridge":
            continue
        local = []
        for x, y, z, *_ in rows:
            t = (88 * (x + 14) + 28 * (z + 117)) / length**2
            across = (88 * (z + 117) - 28 * (x + 14)) / length
            deck = 16.8 + 11.2 * t - 24.8 * t * (1 - t)
            local.append((t, across, y - deck))
        for face in batched(ids, 3, strict=True):
            along, across, height = zip(*(local[i] for i in face), strict=True)
            if max(across) - min(across) > 1.95 and max(map(abs, height)) < 0.01:
                timber += 1
            if max(along) - min(along) > 0.04 and min(height) < -0.6 and max(height) > -0.1:
                braces += 1
    assert timber >= 180
    assert braces >= 36
