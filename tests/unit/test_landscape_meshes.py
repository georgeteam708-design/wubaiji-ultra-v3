"""Offline brush dimensions and seams, checked against shipped glTF geometry."""

from __future__ import annotations

import json
import math
import struct
from collections import Counter
from collections.abc import Callable, Iterator
from itertools import batched, pairwise

import av
import numpy as np
import pytest
from tests.unit.test_landscape import items, stroke
from tests.unit.test_world_meshes import Document, Row, read_glb, read_mesh, verify_face
from tools.generate_landscape import BASE, BRUSHES
from tools.landscape_materials import Brush

from wubaiji.application.landscape import MODELS
from wubaiji.domain.project import ProjectDocument

pytestmark = pytest.mark.unit

# Keep decorative surfaces out of the native water and auto-light passes
# (scene_assets.cpp, classify_surface_semantic).
_WATER_TAGS = ("water", "pond", "river", "lake", "basin", "水面", "水池", "湖面", "泳池")
_LIGHT_TAGS = ("lamp", "lantern", "lightcore", "light_core", "groundlight", "streetlight", "street_light", "bulb")
_EFFECT_TAGS = _WATER_TAGS + _LIGHT_TAGS + ("路灯", "灯笼", "灯芯", "灯球")


def vertices(key: str) -> list[Row]:
    return [v for _, rows, _ in read_mesh(*read_glb(f"brush/{key}")) for v in rows]


def section(key: str, axis: int, at: float) -> Iterator[Row]:
    """Intersect triangle edges with a plane even between authored stations."""
    for _, rows, ids in read_mesh(*read_glb(f"brush/{key}")):
        for i, j, k in batched(ids, 3, strict=True):
            for a, b in pairwise((rows[i], rows[j], rows[k], rows[i])):
                if a[axis] == at:
                    yield a[:3]
                elif (a[axis] - at) * (b[axis] - at) < 0:
                    t = (at - a[axis]) / (b[axis] - a[axis])
                    yield tuple(a[n] + t * (b[n] - a[n]) for n in range(3))


def test_generator_covers_all_saved_brush_keys() -> None:
    assert {make.__name__ for make in BRUSHES} == MODELS


@pytest.mark.parametrize("make", BRUSHES)
def test_brush_is_reproducible_with_bounded_local_geometry(make: Callable[[], Brush]) -> None:
    key = make.__name__
    brush = make()
    geometry = brush.geometry_binary()
    assert len(geometry) < 120_000
    meta_size = struct.unpack_from("<I", geometry, 12)[0]
    raw = json.loads(geometry[20 : 20 + meta_size])
    assert not {"images", "textures"}.intersection(raw)
    shipped = (BASE / f"{key}.glb").read_bytes()
    assert len(shipped) <= 1_200_000
    assert shipped == brush.binary()
    doc, data = read_glb(f"brush/{key}")
    assert not {"animations", "extensions", "extensionsRequired", "extensionsUsed", "cameras"}.intersection(doc)
    assert doc["nodes"] == raw["nodes"]
    assert doc["bufferViews"][: len(raw["bufferViews"])] == raw["bufferViews"]
    assert len(doc["materials"]) <= 4
    for material in doc["materials"]:
        assert not any(tag in material["name"].lower() for tag in _EFFECT_TAGS)
        assert min(material["emissiveFactor"]) >= 0
        assert max(material["emissiveFactor"]) <= 1
    count = 0
    for _, rows, ids in read_mesh(doc, data):
        assert all(all(map(math.isfinite, v)) and math.isclose(math.hypot(*v[3:6]), 1, abs_tol=1e-5) for v in rows)
        for i, j, k in batched(ids, 3, strict=True):
            verify_face(rows[i], rows[j], rows[k])
            # Smooth shading may assign a different normal to each corner.
            verify_face(rows[j], rows[k], rows[i])
            verify_face(rows[k], rows[i], rows[j])
            count += 1
    assert 0 < count <= (50 if key in ("water", "land") else 1500)


def _slices(doc: Document, data: bytes) -> list[memoryview]:
    """The GLB packs geometry, UVs and compressed PNGs into disjoint aligned slices."""
    views = []
    ranges = []
    for view in doc["bufferViews"]:
        start = view.get("byteOffset", 0)
        end = start + view["byteLength"]
        assert view["buffer"] == 0
        assert start % 4 == 0
        assert 0 <= start < end <= len(data)
        ranges.append((start, end))
        views.append(memoryview(data)[start:end])
    assert all(end <= start for (_, end), (start, _) in pairwise(sorted(ranges)))
    return views


def _texture_source(doc: Document, binding: Document) -> int:
    assert binding.get("texCoord", 0) == 0
    assert 0 <= binding["index"] < len(doc["textures"])
    texture = doc["textures"][binding["index"]]
    assert 0 <= texture["source"] < len(doc["images"])
    return texture["source"]


def _check_uv(doc: Document, views: list[memoryview], prim: Document) -> None:
    attrs = prim["attributes"]
    accessors = doc["accessors"]
    pos = accessors[attrs["POSITION"]]
    indices = accessors[prim["indices"]]
    assert 0 <= attrs["TEXCOORD_0"] < len(accessors)
    uv = accessors[attrs["TEXCOORD_0"]]
    assert (uv["type"], uv["componentType"], uv["count"]) == ("VEC2", 5126, pos["count"])
    assert not uv.get("normalized")
    assert uv.get("byteOffset", 0) == 0
    slot = uv["bufferView"]
    assert 0 <= slot < len(views)
    assert slot not in (pos["bufferView"], indices["bufferView"])
    assert doc["bufferViews"][slot].get("byteStride", 8) == 8
    assert len(views[slot]) == 8 * uv["count"]
    coords = np.frombuffer(views[slot], dtype="<f4").reshape(-1, 2)
    assert np.isfinite(coords).all()
    # Wrap is intentional. A constant or collinear map cannot show surface detail.
    ids = np.frombuffer(views[indices["bufferView"]], dtype="<u2")
    assert len(ids) == indices["count"]
    assert ids.max() < len(coords)
    a, b, c = coords[ids].reshape(-1, 3, 2).transpose(1, 0, 2)
    u, v = b - a, c - a
    assert np.any(np.abs(u[:, 0] * v[:, 1] - u[:, 1] * v[:, 0]) > 1e-10)


def _png(doc: Document, views: list[memoryview], image: Document) -> np.ndarray:
    assert "uri" not in image
    assert image["mimeType"] == "image/png"
    slot = image["bufferView"]
    assert 0 <= slot < len(views)
    assert "target" not in doc["bufferViews"][slot]
    raw = views[slot]
    assert raw[:8] == b"\x89PNG\r\n\x1a\n"
    tag, width, height, depth, mode = struct.unpack_from(">4sIIBB", raw, 12)
    assert tag == b"IHDR"
    assert depth == 8
    assert mode in (2, 6)
    assert 0 < width <= 1024
    assert 0 < height <= 1024
    (frame,) = av.CodecContext.create("png", "r").decode(av.Packet(bytes(raw)))
    pixels = frame.to_ndarray()
    assert pixels.shape == (height, width, 4 if mode == 6 else 3)
    assert np.ptp(pixels[:, :, :3], axis=(0, 1)).max() > 0
    return pixels


@pytest.mark.parametrize("key", sorted(MODELS))
def test_brush_textures_have_live_uvs_and_bounded_decoded_size(key: str) -> None:
    doc, data = read_glb(f"brush/{key}")
    views = _slices(doc, data)
    colour, normal = set(), set()
    masks: dict[int, float] = {}
    for mesh in doc["meshes"]:
        for prim in mesh["primitives"]:
            mat = doc["materials"][prim["material"]]
            pbr = mat["pbrMetallicRoughness"]
            if "baseColorTexture" not in pbr:
                assert "normalTexture" not in mat
                continue
            _check_uv(doc, views, prim)
            base = _texture_source(doc, pbr["baseColorTexture"])
            colour.add(base)
            if "normalTexture" in mat:
                normal.add(_texture_source(doc, mat["normalTexture"]))
            if mat["name"] == "Maple foliage":
                assert mat["alphaMode"] == "MASK"
                assert mat["doubleSided"] is True
                assert pbr["baseColorFactor"][3] == 1
                masks[base] = mat.get("alphaCutoff", 0.5)
    assert bool(masks) == (key == "tree")
    assert colour
    assert colour.isdisjoint(normal)
    assert colour | normal == set(range(len(doc["images"])))
    decoded = 0
    for index, image in enumerate(doc["images"]):
        pixels = _png(doc, views, image)
        decoded += pixels.shape[0] * pixels.shape[1] * 4  # WIC always uploads RGBA8.
        if index in masks:
            assert pixels.shape[2] == 4
            alpha = pixels[:, :, 3]
            assert alpha.min() < masks[index] * 255 <= alpha.max()
        if index in normal:
            vectors = pixels[:, :, :3].astype(np.float32) / 127.5 - 1.0
            assert vectors[:, :, 2].min() >= 0
            np.testing.assert_allclose(np.linalg.norm(vectors, axis=2), 1, atol=0.015)
    assert decoded <= 2560 * 1024


def test_combined_brush_delivery_and_texture_budget() -> None:
    """All six brushes loaded once, including both diffuse and relief maps."""
    assert sum((BASE / f"{key}.glb").stat().st_size for key in MODELS) <= 4 * 1024**2
    decoded = 0
    for key in MODELS:
        doc, data = read_glb(f"brush/{key}")
        for image in doc["images"]:
            offset = doc["bufferViews"][image["bufferView"]]["byteOffset"]
            w, h = struct.unpack_from(">II", data, offset + 16)
            decoded += w * h * 4
    assert decoded <= 9 * 1024**2


@pytest.mark.parametrize("key", ["land", "water"])
def test_surface_uv_continues_across_all_six_neighbours(key: str) -> None:
    doc, data = read_glb(f"brush/{key}")
    views = _slices(doc, data)
    surface = next(mesh for mesh in doc["meshes"] if mesh["name"] == "Surface")
    (prim,) = surface["primitives"]
    vertices = doc["accessors"][prim["attributes"]["POSITION"]]
    coords = doc["accessors"][prim["attributes"]["TEXCOORD_0"]]
    points = np.frombuffer(views[vertices["bufferView"]], dtype="<f4").reshape(-1, 8)[:, [0, 2]]
    uv = np.frombuffer(views[coords["bufferView"]], dtype="<f4").reshape(-1, 2)
    for i in range(6):
        angle = math.tau * (i + 0.5) / 6
        offset = np.array((math.cos(angle), math.sin(angle))) * math.sqrt(3)
        distances = np.linalg.norm(points[:, None] - points[None, :] - offset, axis=-1)
        a, b = np.where(distances < 1e-6)
        # Normals can split one end into multiple vertices. Verify every copy.
        assert len(np.unique(points[a], axis=0)) == len(np.unique(points[b], axis=0)) == 2
        delta = uv[a] - uv[b]
        np.testing.assert_allclose(delta, np.tile(np.rint(delta[0]), (len(a), 1)), atol=1e-6)


@pytest.mark.parametrize(("key", "height"), [("water", 0.08), ("land", 0.45)])
def test_brush_honeycomb_is_closed_and_level(key: str, height: float) -> None:
    edges: Counter[tuple[Row, Row]] = Counter()
    top = set()
    rim_colors = set()
    area = 0.0
    for name, rows, ids in read_mesh(*read_glb(f"brush/{key}")):
        for i, j, k in batched(ids, 3, strict=True):
            for u, v in ((i, j), (j, k), (k, i)):
                edges[(rows[u][:3], rows[v][:3])] += 1
            if name == "Surface":
                a, b, c = rows[i], rows[j], rows[k]
                for v in (a, b, c):
                    assert v[1] == pytest.approx(height)
                    assert v[3:6] == pytest.approx((0.0, 1.0, 0.0))
                    if math.hypot(v[0], v[2]) > 0.99:
                        top.add((round(v[0], 6), round(v[2], 6)))
                        rim_colors.add(v[6:9])
                area += abs((b[0] - a[0]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[0] - a[0])) / 2
    assert all(n == edges[b, a] == 1 for (a, b), n in edges.items())
    assert top == {(round(math.cos(i * math.tau / 6), 6), round(math.sin(i * math.tau / 6), 6)) for i in range(6)}
    assert len(rim_colors) == 1
    assert area == pytest.approx(1.5 * math.sqrt(3))
    assert min(v[1] for v in vertices(key)) < -0.02


def test_shore_has_relief_without_overlapping_neighbours() -> None:
    def extent(v: Row) -> float:
        return max(2 * abs(v[2]) / math.sqrt(3), abs(v[0]) + abs(v[2]) / math.sqrt(3))

    # One level down, a neighbouring plot meets this wall at y=0.25.
    # Only the exposed band above that contact may recede from the rim.
    join = 0.45 - 0.6 / 3
    for key in ("land", "water"):
        assert max(map(extent, vertices(key))) <= 1 + 1e-6
    for y in (join, 0.45 - 1.2 / 3, 0.08, 0.08 - 0.6 / 3, 0.08 - 1.2 / 3):
        assert min(map(extent, section("land", 1, y))) >= 1 - 1e-6
    assert any(join < v[1] < 0.45 - 1e-6 and extent(v) < 1 - 1e-6 for v in vertices("land"))


def test_shore_colour_is_continuous_across_split_normals() -> None:
    # Coincident vertices along the cliff and grass line should not form colour seams.
    colours: dict[Row, Row] = {}
    for v in vertices("land"):
        assert colours.setdefault(v[:3], v[6:9]) == v[6:9]
    assert len(set(colours.values())) > 1


def test_each_corner_keeps_an_eroded_shelf_above_the_join() -> None:
    rows = vertices("land")
    setbacks = []
    for i in range(6):
        x, z = math.cos(i * math.tau / 6), math.sin(i * math.tau / 6)
        corner = [v for v in rows if abs(v[0] * z - v[2] * x) < 1e-6 and v[0] * x + v[2] * z > 0]
        top = [math.hypot(v[0], v[2]) for v in corner if 0.25 < v[1] < 0.45 - 1e-6]
        assert max(top) == pytest.approx(1)
        setbacks.append(1 - min(top))
    assert min(setbacks) > 0.03
    assert max(setbacks) - min(setbacks) > 0.08


def test_bank_texture_has_a_darker_tide_band_below_the_dry_shelf() -> None:
    doc, data = read_glb("brush/land")
    bank = next(image for image in doc["images"] if image["name"] == "bank")
    pixels = _png(doc, _slices(doc, data), bank)
    height = pixels.shape[0]
    # At normal brush scale the wall spans the waterline near V=0.46.
    wet = pixels[round(height * 0.39) : round(height * 0.49)]
    shelf = pixels[round(height * 0.18) : round(height * 0.26)]
    assert wet.mean() < 0.78 * shelf.mean()
    assert wet.std() > 8


def test_village_fits_its_tiles_and_triangle_budget() -> None:
    # This village includes a full-size maple. A bounding circle covers all
    # rotations and matches the margin reserved around the fountain.
    village = items(stroke(ProjectDocument(), "village", (0, -3), level=2))
    counts = Counter(row["piece"] for row in village)
    triangles = 0
    for key, instances in counts.items():
        mesh = list(read_mesh(*read_glb(f"brush/{key}")))
        triangles += instances * sum(len(ids) // 3 for _, _, ids in mesh)
        radius = max(math.hypot(v[0], v[2]) for _, rows, _ in mesh for v in rows)
        scale = max(row["scale"] for row in village if row["piece"] == key)
        assert radius * scale <= 3.0 + 1e-6, key
        if key != "land":
            # Ground contacts must fit even when facing the middle of a hex edge.
            footing = max(math.hypot(v[0], v[2]) for _, rows, _ in mesh for v in rows if v[1] == 0)
            assert footing * scale <= 1.5 * math.sqrt(3) + 1e-6, key
    assert 0 < triangles <= 8_800


@pytest.mark.parametrize("key", ["house", "tower", "tree"])
def test_upright_brush_base_is_at_ground(key: str) -> None:
    rows = vertices(key)
    assert min(v[1] for v in rows) == 0.0
    assert 3.8 <= max(v[1] for v in rows) <= 4.2
    if key == "house":
        assert max(abs(v[0]) for v in rows) == pytest.approx(2.0)
        assert max(abs(v[2]) for v in rows) == pytest.approx(1.75, abs=0.03)
        door = [v for name, vs, _ in read_mesh(*read_glb("brush/house")) if "front door" in name for v in vs]
        assert door
        assert all(v[2] > 0 for v in door)


def test_bridge_station_heights_match_scaled_land() -> None:
    rows = vertices("bridge")
    assert max(abs(v[0]) for v in rows) == 5
    assert max(abs(v[2]) for v in rows) == 1.5
    for x in (-5, 5):
        rim = [v for v in rows if v[0] == x]
        assert max(v[1] for v in rim) == pytest.approx(0.45)
        assert {v[2] for v in rim} == {-1.5, 1.5}
    # The middle of the arch must clear the bank elevation even at the soffit.
    assert min(v[1] for v in section("bridge", 0, 0)) > 0.45
