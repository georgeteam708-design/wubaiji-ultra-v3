"""Verify the shipped grove meshes, tree LOD pairing and baked harbour light."""

from __future__ import annotations

import numpy as np
import pytest
from tests.unit.test_blender_worlds import WORLDS_DIR, _accessor, _clearance, _closed_shells, _read_model

pytestmark = pytest.mark.unit


def _outward_shells(vertices: np.ndarray, faces: np.ndarray) -> int:
    labels = _closed_shells(vertices, faces)
    a, b, c = vertices[faces].transpose(1, 0, 2)
    volumes = np.bincount(labels, weights=np.einsum("ij,ij->i", a, np.cross(b - a, c - a))) / 6
    assert np.all(volumes > 0), "flat or inward-facing canopy shell"
    return len(volumes)


@pytest.mark.parametrize(
    ("world", "surface", "alpha_mode"),
    [
        ("tide", "Sea pines / crowns", "OPAQUE"),
        ("forest", "Sea pines / crowns", "OPAQUE"),
        ("quay", "Terraces / wisteria and cypresses", "OPAQUE"),
        ("aether", "Terraces / wisteria and cypresses", "OPAQUE"),
        ("aether", "Maple foliage", "MASK"),
        ("aether", "Maple / orchard limbs", "OPAQUE"),
        ("aether", "Terraces / wisteria blossoms", "OPAQUE"),
    ],
)
def test_world_canopies_have_closed_outward_facing_geometry(world: str, surface: str, alpha_mode: str) -> None:
    doc, data = _read_model(WORLDS_DIR / f"{world}.glb")
    shells = 0
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            material = doc["materials"][primitive["material"]]
            if material["name"] != surface:
                continue
            assert material.get("alphaMode", "OPAQUE") == alpha_mode
            vertices = _accessor(doc, data, primitive["attributes"]["POSITION"]).astype(np.float64)
            faces = _accessor(doc, data, primitive["indices"]).reshape(-1, 3)
            shells += _outward_shells(vertices, faces)
    assert shells > 1, (world, surface)


def test_brush_tree_lod_node_names_match_by_material() -> None:
    """TreeDetail._match rejects renamed nodes even if both meshes fit the same box."""
    bindings = []
    for filename in ("tree.glb", "tree_lod.glb"):
        doc, _ = _read_model(WORLDS_DIR.parent / "brush" / filename)
        names = {}
        for node in doc["nodes"]:
            (primitive,) = doc["meshes"][node["mesh"]]["primitives"]
            names[doc["materials"][primitive["material"]]["name"]] = node["name"]
        assert len(set(names.values())) == 2
        bindings.append(names)
    assert bindings[0] == bindings[1]


def _tree_envelope() -> float:
    """Conservative horizontal footprint for any yaw, including the wind margin."""
    radius = 0.0
    for filename in ("tree.glb", "tree_lod.glb"):
        doc, data = _read_model(WORLDS_DIR.parent / "brush" / filename)
        for mesh in doc["meshes"]:
            (primitive,) = mesh["primitives"]
            points = _accessor(doc, data, primitive["attributes"]["POSITION"])
            radius = max(radius, float(np.linalg.norm(points[:, (0, 2)], axis=1).max()))
    # Largest size chosen in avenue.gd and the per-tree displacement in TreeDetail.
    return (radius + 0.14) * (1.38 + 0.17)


def test_quay_avenue_has_independent_soil_anchors_and_keeps_fountain_clearance() -> None:
    doc, data = _read_model(WORLDS_DIR / "quay.glb")
    wells = [node for node in doc["nodes"] if node["name"].startswith("Tree well ")]
    assert sorted(node["name"] for node in wells) == [f"Tree well {i:02d}" for i in range(21)]
    centres = []
    for node in wells:
        (primitive,) = doc["meshes"][node["mesh"]]["primitives"]
        points = _accessor(doc, data, primitive["attributes"]["POSITION"]).astype(np.float64)
        faces = _accessor(doc, data, primitive["indices"]).reshape(-1, 3)
        lo, hi = points.min(0), points.max(0)
        centre = (hi + lo) / 2
        # Godot plants at the AABB centre just below its top. A hollow trim or
        # a disconnected marker at that height would leave the trunk floating.
        top = faces[np.all(np.isclose(points[faces, 1], hi[1]), axis=1)]
        assert len(top) > 0, node["name"]
        assert hi[1] > 0.008
        assert _clearance(points[top] - centre) < 1e-4, node["name"]
        centres.append(centre[[0, 2]])
    positions = np.asarray(centres)
    envelope = _tree_envelope()
    assert np.linalg.norm(positions, axis=1).min() - envelope >= 75
    gaps = np.linalg.norm(positions[:, None] - positions, axis=2)
    np.fill_diagonal(gaps, np.inf)
    assert gaps.min() > 2 * envelope


def test_quay_sky_visibility_is_baked_into_opaque_receivers() -> None:
    doc, data = _read_model(WORLDS_DIR / "quay.glb")
    receivers = {
        "Promenade limestone",
        "Blackened mullions",
        "Basalt ceramic",
        "Bronze gallery",
        "Harbour curtain walls",
    }
    found = set()
    for mesh in doc["meshes"]:
        for primitive in mesh["primitives"]:
            material = doc["materials"][primitive["material"]]
            name = material["name"]
            if name not in receivers:
                continue
            assert material.get("alphaMode", "OPAQUE") == "OPAQUE", name
            attrs = primitive["attributes"]
            rgba = _accessor(doc, data, attrs["COLOR_0"])
            assert rgba.shape == (doc["accessors"][attrs["POSITION"]]["count"], 4), name
            visibility = rgba[:, 3]
            # The 0.19 ambient floor can be rounded down in normalized 8-bit colour.
            assert 0.19 - 1 / 255 <= visibility.min() < visibility.max() <= 1, name
            assert np.unique(visibility).size > 2, name
            found.add(name)
    assert found == receivers
