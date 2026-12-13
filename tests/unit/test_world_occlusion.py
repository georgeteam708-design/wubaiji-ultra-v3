"""Exercise the offline atlas bake with miniature, untextured source worlds."""

from __future__ import annotations

import json
import struct
from typing import Any

import pytest
from tools.generate_worlds import HONEY, PEARL, ROCK, World
from tools.world_occlusion import bake_occlusion
from tools.world_surface import bake_surface

pytestmark = pytest.mark.unit


def _decode(world: World) -> tuple[dict[str, Any], bytearray]:
    # A world without a landscape yields the exact streams before any bake.
    blob = world.binary()
    size = struct.unpack_from("<I", blob, 12)[0]
    return json.loads(blob[20 : 20 + size]), bytearray(blob[28 + size :])


def _corner(gap: float = 0.0) -> World:
    world = World(2)
    world.part("Bank")
    world.face(((0, 0, -3), (0, 0, 3), (6, 0, 3), (6, 0, -3)), (ROCK, (180, 140, 110)))
    world.part("Wall")
    world.face(((-gap, 0, -5), (-gap, 5, -5), (-gap, 5, 5), (-gap, 0, 5)), PEARL)
    return world


def test_corner_shadow_fades_with_distance_and_preserves_the_exposed_edge() -> None:
    levels = []
    for gap in (0.0, 1.2, 6.0):
        doc, body = _decode(_corner(gap))
        original = bytes(body)
        bake_occlusion(doc, body)
        # The last two vertices are on the open side of the six metre bank.
        assert body[64:128] == original[64:128]
        levels.append(struct.unpack_from("<H", body, 24)[0])
    assert 0 < levels[0] < levels[1] < levels[2]
    assert levels[2] == struct.unpack_from("<H", original, 24)[0]


def test_only_diffuse_colour_changes_after_texture_projection() -> None:
    world = _corner()
    for name, paint in (
        ("Window", HONEY),
        ("Lava", (("Molten", 0.1, 0.7, (1.0, 0.1, 0.0)), (255, 90, 20))),
        ("Far range / watershed", (ROCK, (128, 128, 128))),
        ("Mist / ridgeline", PEARL),
    ):
        world.part(name)
        world.face(((0, 0, -3), (0, 0, 3), (0.5, 0, 0)), paint)
    doc, source = _decode(world)
    bake_surface(doc, source, "tide")
    first = source.copy()
    second = source.copy()
    metadata = json.dumps(doc)
    bake_occlusion(doc, first)
    bake_occlusion(doc, second)
    assert first == second
    assert json.dumps(doc) == metadata
    assert first != source
    # Restore only the RGB channels on the first two meshes. Everything else
    # (including the lamp, molten strip, UVs and texture bytes) must match.
    for mesh in doc["meshes"][:2]:
        attrs = mesh["primitives"][0]["attributes"]
        colour = doc["accessors"][attrs["COLOR_0"]]
        view = doc["bufferViews"][colour["bufferView"]]
        for index in range(colour["count"]):
            start = view["byteOffset"] + colour["byteOffset"] + index * view["byteStride"]
            first[start : start + 6] = source[start : start + 6]
    assert first == source


def test_empty_or_isolated_planar_world_does_not_shadow_itself() -> None:
    world = World(1)
    doc, body = _decode(world)
    bake_occlusion(doc, body)
    assert not body
    world.part("Slope")
    for x in range(6):
        left, right = x / 6, (x + 1) / 6
        world.face(((x, left, -3), (x, left, 3), (x + 1, right, 3), (x + 1, right, -3)), PEARL)
    doc, body = _decode(world)
    before = bytes(body)
    bake_occlusion(doc, body)
    assert body == before


def test_grid_budget_rejects_oversize_world_before_mutating_colours() -> None:
    world = _corner()
    world.face(((500, 500, 500), (501, 500, 500), (501, 500, 501)), PEARL)
    doc, body = _decode(world)
    before = bytes(body)
    with pytest.raises(ValueError, match="bounds"):
        bake_occlusion(doc, body)
    assert body == before
