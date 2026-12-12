"""Offline brush dimensions and seams, checked against shipped glTF geometry."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable
from itertools import batched

import pytest
from tests.unit.test_world_meshes import Row, read_glb, read_mesh, verify_face
from tools.generate_landscape import BASE, BRUSHES
from tools.generate_worlds import World

pytestmark = pytest.mark.unit


def vertices(key: str) -> list[Row]:
    return [v for _, rows, _ in read_mesh(*read_glb(f"brush/{key}")) for v in rows]


@pytest.mark.parametrize("make", BRUSHES)
def test_brush_is_reproducible_with_bounded_local_geometry(make: Callable[[], World]) -> None:
    key = make.__name__
    shipped = (BASE / f"{key}.glb").read_bytes()
    assert len(shipped) < 120_000
    assert shipped == make().binary()
    doc, data = read_glb(f"brush/{key}")
    assert not {"animations", "textures", "images", "extensions", "cameras"}.intersection(doc)
    assert len(doc["materials"]) <= 4
    for material in doc["materials"]:
        # Prevent native recognition as physical pools or auto-generated point lights.
        assert not any(
            tag in material["name"].lower() for tag in ("water", "pond", "river", "lake", "basin", "lamp", "lantern")
        )
        assert max(material["emissiveFactor"]) <= 1
    count = 0
    for _, rows, ids in read_mesh(doc, data):
        assert all(all(map(math.isfinite, v)) and math.isclose(math.hypot(*v[3:6]), 1, abs_tol=1e-5) for v in rows)
        for i, j, k in batched(ids, 3, strict=True):
            verify_face(rows[i], rows[j], rows[k])
            count += 1
    assert 0 < count <= (50 if key in ("water", "land") else 1500)


@pytest.mark.parametrize(("key", "height"), [("water", 0.08), ("land", 0.45)])
def test_brush_honeycomb_is_closed_and_level(key: str, height: float) -> None:
    edges: Counter[tuple[Row, Row]] = Counter()
    top = set()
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
                area += abs((b[0] - a[0]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[0] - a[0])) / 2
    assert all(n == edges[b, a] == 1 for (a, b), n in edges.items())
    assert top == {(round(math.cos(i * math.tau / 6), 6), round(math.sin(i * math.tau / 6), 6)) for i in range(6)}
    assert area == pytest.approx(1.5 * math.sqrt(3))
    assert min(v[1] for v in vertices(key)) < -0.02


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
