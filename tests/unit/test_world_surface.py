"""Check the GLB texture seams on a miniature bank without writing production assets."""

from __future__ import annotations

import json
import math
import struct
from itertools import batched
from typing import Any

import pytest
from tools.generate_worlds import PEARL, ROCK, V, World

pytestmark = pytest.mark.unit


def _decode(world: World) -> tuple[dict[str, Any], bytes]:
    data = world.binary()
    size = struct.unpack_from("<I", data, 12)[0]
    doc = json.loads(data[20 : 20 + size])
    body = data[28 + size :]
    end = 0
    for view in doc["bufferViews"]:
        assert view["byteOffset"] == end
        end += view["byteLength"]
        end += -end % 4
    assert end == doc["buffers"][0]["byteLength"] == len(body)
    for image in doc["images"]:
        view = doc["bufferViews"][image["bufferView"]]
        assert body[view["byteOffset"] : view["byteOffset"] + 2] == b"\xff\xd8"
    return doc, body


def _rows(doc: dict[str, Any], body: bytes, accessor: int, fmt: str) -> list[tuple[Any, ...]]:
    attr = doc["accessors"][accessor]
    view = doc["bufferViews"][attr["bufferView"]]
    start = view["byteOffset"]
    rows = list(struct.iter_unpack(fmt, body[start : start + view["byteLength"]]))
    assert len(rows) == attr["count"]
    return rows


def test_smooth_turn_splits_only_the_uv_seam_and_retains_wet_colour_and_normals() -> None:
    world = World(1, landscape="tide")
    world.part("Outer range / watershed")
    surface = world.surface(ROCK)
    # Both vertical walls are smoothed to a shared diagonal normal. The true
    # face normals fall on opposite sides of the X/Z projection boundary.
    normal = (math.sqrt(0.5), 0.0, math.sqrt(0.5))
    a, b = (10.0, 0.0, -20.0), (10.0, 2.0, -20.0)
    left = (a, b, (9.0, 2.0, -19.1), (9.0, 0.0, -19.1))
    right = (a, (11.0, 0.0, -21.1), (11.0, 2.0, -21.1), b)
    for face in (left, right):
        surface.face(face, [(115, 115, 115)] * 4, [normal] * 4)
    assert len(surface.ids) == 6
    world.face(left[:3], PEARL)
    doc, body = _decode(world)
    rock, trim = doc["meshes"][0]["primitives"]
    assert len(doc["materials"]) == 2
    assert "TEXCOORD_0" not in trim["attributes"]
    assert len(_rows(doc, body, trim["attributes"]["POSITION"], "<6f4H")) == 3
    attrs = rock["attributes"]
    assert all(doc["accessors"][i]["count"] == 8 for i in attrs.values())
    assert doc["accessors"][rock["indices"]]["componentType"] == 5123
    vertices = _rows(doc, body, attrs["POSITION"], "<6f4H")
    uv = _rows(doc, body, attrs["TEXCOORD_0"], "<2f")
    ids = [row[0] for row in _rows(doc, body, rock["indices"], "<H")]
    assert len(ids) == 12
    assert len(set(ids[:6])) == len(set(ids[6:])) == 4
    for point in (a, b):
        i, j = [k for k, vertex in enumerate(vertices) if vertex[:3] == point]
        assert vertices[i] == vertices[j]
        assert vertices[i][3:6] == pytest.approx(normal)
        assert uv[i][0] != uv[j][0]
        assert uv[i][1] == uv[j][1]
    assert vertices[ids[0]][6] < vertices[ids[1]][6]


def test_box_projection_limits_stretch_on_vertical_roofs_and_reversed_faces() -> None:
    world = World(1, landscape="ember")
    world.part("Overhang")
    a: V = (0, 0, -110)
    b: V = (0, 2, -110)
    c: V = (2, 0, -110)
    d: V = (0, 0, -108)
    for tri in ((a, b, d), (a, c, d), (a, b, c), (b, c, d)):
        for points in (tri, tri[::-1]):
            world.face(points, (ROCK, (140, 130, 120)))
    doc, body = _decode(world)
    prim = doc["meshes"][0]["primitives"][0]
    attrs = prim["attributes"]
    vertices = _rows(doc, body, attrs["POSITION"], "<6f4H")
    uv = _rows(doc, body, attrs["TEXCOORD_0"], "<2f")
    ids = [row[0] for row in _rows(doc, body, prim["indices"], "<H")]
    assert len(ids) == 24
    for i, j, k in batched(ids, 3, strict=True):
        # Reversed faces keep the same UV handedness with glTF's top-left origin.
        du = uv[j][0] - uv[i][0], uv[j][1] - uv[i][1]
        dv = uv[k][0] - uv[i][0], uv[k][1] - uv[i][1]
        assert du[0] * dv[1] - du[1] * dv[0] < 0
        for p, q in ((i, j), (j, k), (k, i)):
            ratio = 11 * math.dist(uv[p], uv[q]) / math.dist(vertices[p][:3], vertices[q][:3])
            assert 1 / math.sqrt(3) - 1e-5 <= ratio <= 1 + 1e-5
