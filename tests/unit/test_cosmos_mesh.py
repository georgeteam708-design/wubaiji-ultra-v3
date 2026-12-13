"""Check the sky asset, embedded dust and clear sight lines around the selected world."""

from __future__ import annotations

import math
import struct
from collections import Counter
from collections.abc import Iterator
from itertools import batched, product

import av
import numpy as np
import pytest
from tests.unit.test_scene_snapshot import payload, send
from tests.unit.test_world_meshes import Document, Row, read_glb, read_mesh, verify_face
from tools.generate_cosmos import BASE, CEILING, NADIR, RADIUS, build_cosmos
from tools.generate_worlds import cross, unit

from wubaiji.application.orbit_view import orbit_centers, orbit_pose
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.scene_snapshot import SceneSnapshotSync, import_model, local_model_path

pytestmark = pytest.mark.unit
_SKY = BASE / "sky.glb"
_CENTER = (0.0, 150.0, 0.0)
type Meshes = tuple[tuple[str, list[Row], list[int]], ...]


@pytest.fixture(scope="module")
def glb() -> tuple[Document, bytes]:
    return read_glb("orbit/sky")


@pytest.fixture(scope="module")
def meshes(glb: tuple[Document, bytes]) -> Meshes:
    doc, data = glb
    assert not {"animations", "extensions", "cameras"}.intersection(doc)
    return tuple(read_mesh(doc, data))


def test_only_shell_and_distant_stars_are_shipped(glb: tuple[Document, bytes], meshes: Meshes) -> None:
    doc, _ = glb
    (scene,) = doc["scenes"]
    assert sorted(scene["nodes"]) == [0, 1, 2]
    assert sorted(node["mesh"] for node in doc["nodes"]) == [0, 1, 2]
    assert len(doc["meshes"]) == 3
    assert Counter(name for name, _, _ in meshes) == {"Firmament": 1, "Stars / field": 1, "Stars / beacons": 2}
    assert len(doc["materials"]) == 4
    assert sorted(p["material"] for mesh in doc["meshes"] for p in mesh["primitives"]) == [0, 1, 2, 3]


@pytest.fixture(scope="module")
def firmament(glb: tuple[Document, bytes]) -> Document:
    doc, _ = glb
    (node,) = (n for n in doc["nodes"] if n["name"] == "Firmament")
    (prim,) = doc["meshes"][node["mesh"]]["primitives"]
    return prim


def test_only_sky_uses_blend_to_avoid_casting_shadows(
    glb: tuple[Document, bytes], firmament: Document, meshes: Meshes
) -> None:
    doc, _ = glb
    # DX12 excludes BLEND batches from the shadow pass. The sky itself stays fully opaque.
    for index, material in enumerate(doc["materials"]):
        assert all(0 <= channel <= 1 for channel in material["emissiveFactor"])
        assert not material.get("doubleSided", False)
        pbr = material["pbrMetallicRoughness"]
        if index == firmament["material"]:
            assert material["alphaMode"] == "BLEND"
            assert pbr["baseColorFactor"][3] == 1
        else:
            assert material.get("alphaMode", "OPAQUE") == "OPAQUE"
            assert max(material["emissiveFactor"]) > 0
            assert "baseColorTexture" not in pbr
    for node in doc["nodes"]:
        for prim in doc["meshes"][node["mesh"]]["primitives"]:
            assert (prim["material"] == firmament["material"]) == (node["name"] == "Firmament")
    assert {v[9] for name, rows, _ in meshes if name == "Firmament" for v in rows} == {65535}


def _view_bytes(doc: Document, data: bytes, index: int) -> bytes:
    assert 0 <= index < len(doc["bufferViews"])
    view = doc["bufferViews"][index]
    start, length = view.get("byteOffset", 0), view["byteLength"]
    assert view["buffer"] == 0
    assert 0 <= start < start + length <= len(data)
    return data[start : start + length]


def test_sky_texture_is_embedded_and_decodable(glb: tuple[Document, bytes], firmament: Document) -> None:
    doc, data = glb
    pbr = doc["materials"][firmament["material"]]["pbrMetallicRoughness"]
    binding = pbr["baseColorTexture"]
    (texture,) = doc["textures"]
    sampler = doc["samplers"][texture["sampler"]] if "sampler" in texture else {}
    assert sampler.get("wrapS", 10497) == sampler.get("wrapT", 10497) == 10497  # glTF REPEAT
    (image,) = doc["images"]
    assert binding["index"] == texture["source"] == binding.get("texCoord", 0) == 0
    assert "uri" not in image
    assert image["mimeType"] == "image/png"
    png = _view_bytes(doc, data, image["bufferView"])
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    (frame,) = av.CodecContext.create("png", "r").decode(av.Packet(png))
    assert frame.format.name == "gray"
    pixels = frame.to_ndarray().astype(np.int16)
    assert pixels.min() < pixels.max()
    # Opposite borders are neighbours when tiled. Their mean contrast must stay
    # within the range of ordinary neighbouring rows and columns in the dust.
    for axis in (pixels, pixels.T):
        assert np.abs(axis[0] - axis[-1]).mean() <= np.abs(np.diff(axis, axis=0)).mean(axis=1).max()


def test_dust_uvs_are_continuous_across_meridians_and_poles(
    glb: tuple[Document, bytes], firmament: Document, meshes: Meshes
) -> None:
    doc, data = glb
    attrs = firmament["attributes"]
    uv = doc["accessors"][attrs["TEXCOORD_0"]]
    assert uv["count"] == doc["accessors"][attrs["POSITION"]]["count"]
    assert uv["type"] == "VEC2"
    assert uv["componentType"] == 5126  # Signed, unwrapped UVs need floats.
    pair = struct.Struct("<2f")
    raw = _view_bytes(doc, data, uv["bufferView"])
    stride = doc["bufferViews"][uv["bufferView"]].get("byteStride", pair.size)
    offset = uv.get("byteOffset", 0)
    assert stride >= pair.size
    assert 0 <= offset <= len(raw) - (uv["count"] - 1) * stride - pair.size
    coords = [pair.unpack_from(raw, offset + i * stride) for i in range(uv["count"])]
    for axis in zip(*coords, strict=True):
        assert all(map(math.isfinite, axis))
        assert min(axis) < 0 < max(axis)
    ((shell, ids),) = ((rows, ids) for name, rows, ids in meshes if name == "Firmament")
    # Every longitude joins through shared positions and UVs, including the poles.
    assert len({tuple(round(c, 5) for c in v[:3]) for v in shell}) == len(shell)
    assert set(ids) == set(range(len(coords)))
    for i, j, k in batched(ids, 3, strict=True):
        for a, b in ((i, j), (j, k), (k, i)):
            # A jump over half a tile interpolates through the wrong side of the texture.
            assert math.dist(coords[a], coords[b]) < 0.5


def test_shipped_sky_matches_generator_and_wb3d_placement() -> None:
    assert _SKY.read_bytes() == build_cosmos().binary()
    doc = import_model(ProjectDocument(), source=_SKY.as_uri(), project_file=None, identity="sky", position=_CENTER)
    sync = SceneSnapshotSync()
    models, _ = send(sync, doc)
    assert not sync.issues
    (sky,) = payload(models).table_vec(0)
    assert local_model_path(sky.string(2), None) == _SKY
    assert sky.vec3f(3) == _CENTER
    assert sky.vec3f(5) == (1, 1, 1)
    assert send(sync, doc) == []


def test_all_surfaces_are_closed_solids_with_valid_normals(meshes: Meshes) -> None:
    assert 0 < sum(len(ids) // 3 for _, _, ids in meshes) <= 32_000
    for name, rows, ids in meshes:
        edges: Counter[tuple[Row, Row]] = Counter()
        # Faceted normals split vertices at creases. Match shared positions at seams.
        points = [tuple(round(x, 5) for x in v[:3]) for v in rows]
        for v in rows:
            assert all(map(math.isfinite, v))
            assert math.isclose(math.hypot(*v[3:6]), 1, abs_tol=1e-5)
        for i, j, k in batched(ids, 3, strict=True):
            verify_face(rows[i], rows[j], rows[k])
            a, b, c = points[i], points[j], points[k]
            edges.update(((a, b), (b, c), (c, a)))
        assert all(n == edges[b, a] == 1 for (a, b), n in edges.items()), name
        if name.startswith("Stars"):
            # Only compact octahedra belong here. No long ribbons or hidden dials.
            assert set(Counter(a for a, _ in edges).values()) == {4}
            assert max(math.dist(a, b) for a, b in edges) < 1


def _viewpoints(zoom: float) -> Iterator[tuple[float, Document]]:
    # Sample each world, the transitions between them and both bounds of the low camera arc.
    yaws = [i * math.tau / 12 for i in range(12)]
    for yaw, aspect, pitch, hud in product(yaws, (360 / 800, 0.5, 16 / 9, 2.4), (0.1, 0.21, 0.32), (0.15, 0.36)):
        pose = orbit_pose(yaw, aspect, zoom, pitch, hud_fraction=hud)
        yield aspect, pose
        if pose["pitch"] != pitch:
            # Also exercise the requested low angle if a particular viewport clamps it.
            yield aspect, {**pose, "pitch": pitch}


def _eye_radius(pose: Document) -> float:
    x, y, z = pose["target"]
    yaw, pitch, distance = pose["yaw"], pose["pitch"], pose["distance"]
    horizontal = distance * math.cos(pitch)
    eye = x + horizontal * math.sin(yaw), y + distance * math.sin(pitch), z + horizontal * math.cos(yaw)
    return math.dist(eye, _CENTER)


def test_ellipsoidal_sky_has_inward_normals_and_colours_both_hemispheres(meshes: Meshes) -> None:
    (shell,) = (rows for name, rows, _ in meshes if name == "Firmament")
    assert min(v[1] for v in shell) + _CENTER[1] > 0
    for v in shell:
        x, y, z = v[:3]
        scale = (CEILING if y > 0 else NADIR) / RADIUS
        assert math.isclose(math.hypot(x, y / scale, z), RADIUS, abs_tol=1e-4)
        # The ellipsoid gradient is proportional to (x, y / scale², z).
        assert math.dist(v[3:6], unit((-x, -y / scale**2, -z))) < 1e-5
    for pole, radius in ((-1, NADIR), (1, CEILING)):
        hemisphere = [v for v in shell if v[1] * pole > 0]
        assert max(v[1] * pole for v in hemisphere) == pytest.approx(radius)
        assert len({v[6:9] for v in hemisphere}) > 32
        assert sum(v[8] for v in hemisphere) > sum(max(v[6:8]) for v in hemisphere)


def test_all_sky_triangles_face_camera_through_full_yaw(meshes: Meshes) -> None:
    ((shell, ids),) = ((rows, ids) for name, rows, ids in meshes if name == "Firmament")
    camera_extent = max(_eye_radius(pose) for _, pose in _viewpoints(zoom=1))
    for i, j, k in batched(ids, 3, strict=True):
        # Test the actual face plane: smooth vertex normals alone cannot guarantee visibility.
        a, b, c = shell[i], shell[j], shell[k]
        normal = cross(
            (b[0] - a[0], b[1] - a[1], b[2] - a[2]),
            (c[0] - a[0], c[1] - a[1], c[2] - a[2]),
        )
        plane = math.sumprod(a[:3], normal)
        # Every point in the camera sphere, including a continuous 360° yaw, must be inside.
        assert plane < -camera_extent * math.hypot(*normal)


def test_stars_span_multiple_depths_inside_local_sky_radius(meshes: Meshes) -> None:
    fractions: list[float] = []
    for name, rows, ids in meshes:
        if not name.startswith("Stars"):
            continue
        # A crystal has eight faces. Each of its six corners occurs four times.
        stars = np.asarray(rows)[:, :3][np.asarray(ids).reshape(-1, 24)]
        for x, y, z in stars.mean(axis=1):
            height = CEILING if y > 0 else NADIR
            fractions.append(math.hypot(x / RADIUS, y / height, z / RADIUS))
        assert np.linalg.norm(stars, axis=2).min() > 100
        assert stars[:, :, 1].min() < 0 < stars[:, :, 1].max()
    assert 105 / NADIR <= min(fractions) < max(fractions) <= 139 / NADIR
    assert (max(fractions) - min(fractions)) * NADIR > 10


@pytest.mark.parametrize("zoom", [0.0, 0.5])
def test_portrait_camera_clears_wall_and_stars_through_full_yaw(meshes: Meshes, zoom: float) -> None:
    rings = []
    for pitch, hud in product(np.linspace(0.58, 1.38, 81), (0.15, 0.36)):
        pose = orbit_pose(0, 360 / 800, zoom, float(pitch), hud_fraction=hud)
        x, y, z = pose["target"]
        radius = math.hypot(x, z + pose["distance"] * math.cos(pose["pitch"]))
        height = y + pose["distance"] * math.sin(pose["pitch"]) - _CENTER[1]
        rings.append((radius, height))

    for name, rows, ids in meshes:
        triangles = np.asarray(rows)[:, :3][np.asarray(ids).reshape(-1, 3)]
        if name == "Firmament":
            # Minimise the signed distance to every face over the entire circle of eye positions.
            a, b, c = triangles.transpose(1, 0, 2)
            normals = np.cross(b - a, c - a)
            normals /= np.linalg.norm(normals, axis=1)[:, None]
            horizontal = np.hypot(normals[:, 0], normals[:, 2])
            planes = (normals * a).sum(axis=1)
            for radius, height in rings:
                assert (height * normals[:, 1] - radius * horizontal - planes).min() > 0.05
        else:
            # Bound the whole triangle by a rectangle in (horizontal radius, height).
            # A nearby latitude at a different height cannot touch the camera.
            low, high = triangles.min(axis=1), triangles.max(axis=1)
            near = np.maximum(0, np.maximum(low, -high))
            far = np.maximum(np.abs(low), np.abs(high))
            inner = np.hypot(near[:, 0], near[:, 2])
            outer = np.hypot(far[:, 0], far[:, 2])
            for radius, height in rings:
                dr = np.maximum(inner - radius, radius - outer)
                dy = np.maximum(low[:, 1] - height, height - high[:, 1])
                assert np.maximum(dr, dy).min() > 0.05, name


def test_visible_stars_are_beyond_the_selected_world(meshes: Meshes) -> None:
    # A star behind the eye or outside the frustum cannot obscure the selected world.
    vertices = {v[:3] for name, rows, _ in meshes if name.startswith("Stars") for v in rows}
    x, y, z = (np.asarray(list(vertices)) + _CENTER).T
    for aspect, pose in _viewpoints(zoom=1):
        tx, ty, tz = pose["target"]
        yaw, pitch = pose["yaw"], pose["pitch"]
        radial = (x - tx) * math.sin(yaw) + (z - tz) * math.cos(yaw)
        side = (x - tx) * math.cos(yaw) - (z - tz) * math.sin(yaw)
        up = (y - ty) * math.cos(pitch) - radial * math.sin(pitch)
        depth = pose["distance"] - (y - ty) * math.sin(pitch) - radial * math.cos(pitch)
        half = depth * math.tan(math.radians(pose["fov_deg"]) / 2)
        visible = depth[(depth > 0) & (np.abs(up) <= half) & (np.abs(side) <= half * aspect)]
        assert visible.size > 0, pose
        assert visible.min() > pose["distance"] + 7.8, pose


def test_entire_asset_clears_foreground_and_all_planet_envelopes(meshes: Meshes) -> None:
    centers = orbit_centers()
    assert len(centers) == 6
    # All triangles, even ones hidden in a star primitive, must stay outside the
    # foreground. Bounding boxes include face interiors and give a lower bound.
    for name, rows, ids in meshes:
        triangles = np.asarray(rows)[:, :3][np.asarray(ids).reshape(-1, 3)]
        low, high = triangles.min(axis=1), triangles.max(axis=1)
        for point in (_CENTER, *centers):
            local = np.subtract(point, _CENTER)
            gap = np.maximum(0, np.maximum(low - local, local - high))
            clearance = np.linalg.norm(gap, axis=1).min()
            assert clearance > (100 if point == _CENTER else 7.8), (name, point)
