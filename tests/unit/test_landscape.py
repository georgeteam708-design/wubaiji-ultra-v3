"""Headless landscape strokes and DMXT / WB3D round trips."""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

import pytest

from wubaiji.application.landscape import LandscapeStroke, cell_at, center, fixture_cells
from wubaiji.domain.fixtures import FixtureInstance
from wubaiji.domain.project import ProjectDocument
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.scene_snapshot import SceneSnapshotSync, import_model
from wubaiji.infrastructure.world_maps import piece_uri

pytestmark = pytest.mark.unit


def stroke(doc: ProjectDocument, kind: str, *cells: tuple[int, int], **kw: Any) -> ProjectDocument:
    pen = LandscapeStroke(doc, kind, 0.0, **kw)
    for cell in cells:
        pen.sample(center(cell, 0))
    return pen.plan().result


def items(doc: ProjectDocument) -> tuple[dict[str, Any], ...]:
    return doc.substores.engine3d_state.scene_assets


def test_draw_over_sparse_events_and_repeat_is_idempotent() -> None:
    original = ProjectDocument()
    for q in range(-5, 6):
        for r in range(-5, 6):
            assert cell_at(center((q, r), -0.02)) == (q, r)
    result = stroke(original, "land", (-5, 0), (5, 0))
    assert len(items(result)) == 11
    assert stroke(result, "land", (5, 0), (-5, 0)) is result
    assert not items(original)
    assert result.patch_rev == original.patch_rev
    assert len(items(stroke(original, "land", (0, 0), radius=2))) == 19
    with pytest.raises(ValueError, match="笔迹过长"):
        stroke(original, "land", (0, 0), (12000, 2))
    with pytest.raises(ValueError, match="坐标超出"):
        cell_at((math.inf, 0, 0))


def test_village_ignores_imports_and_eraser_has_no_access_to_them(tmp_path: Any) -> None:
    model = tmp_path / "plant.glb"
    model.touch()
    doc = import_model(ProjectDocument(), source=str(model), project_file=None, identity="mine", position=(0, 0, 0))
    result = stroke(doc, "village", (0, 0))
    assert Counter(a.get("piece") for a in items(result)) == {None: 1, "land": 7, "tree": 2, "house": 4, "tower": 1}
    assert stroke(result, "village", (0, 0)) is result
    assert items(stroke(result, "erase", (0, 0), radius=1)) == items(doc)
    assert items(stroke(result, "water", (0, 0), radius=1))[0] == items(doc)[0]
    assert len(items(stroke(result, "water", (0, 0), radius=1))) == 8


def test_terraces_raise_roofs_and_water_does_not_change_the_native_plane() -> None:
    doc = stroke(ProjectDocument(), "house", (0, 0), yaw=60)
    raised = stroke(doc, "land", (0, 0), level=2)
    assert items(raised)[1]["position"][1] == pytest.approx(2.55)
    assert items(raised)[1]["rotation_deg"][1] == 60
    water = stroke(raised, "water", (0, 0))
    assert len(items(water)) == 1
    assert water.substores.engine3d_state.water_y == doc.substores.engine3d_state.water_y


def test_bridge_direction_scale_bank_connection_and_midspan_erasure() -> None:
    a, b = (0, 0), (0, 3)
    doc = stroke(ProjectDocument(), "bridge", a, b)
    span = items(doc)[-1]
    assert span["rotation_deg"][1] == -90
    assert span["position"][1] + 0.45 * span["scale"] == pytest.approx(1.35)
    assert span["scale"] == pytest.approx(9 * math.sqrt(3) / 10)
    assert stroke(doc, "bridge", b, a) is doc
    assert stroke(doc, "land", a) is doc
    assert len(items(stroke(doc, "erase", (0, 1)))) == 2
    assert len(items(stroke(doc, "water", b))) == 2
    with pytest.raises(ValueError, match="跨度"):
        stroke(doc, "bridge", a, (0, 1))
    with pytest.raises(ValueError, match="跨度"):
        stroke(doc, "bridge", a, (0, 9))
    with pytest.raises(ValueError, match="同一高度"):
        stroke(stroke(doc, "land", a, level=2), "bridge", a, b)


def test_fountain_footprint_can_be_left_open_and_equipment_is_protected() -> None:
    doc = ProjectDocument(fixtures=(FixtureInstance(id="f", name="F", def_id="p"),))
    occupied = fixture_cells(doc)
    assert (0, 0) in occupied
    assert stroke(doc, "village", (0, 0), occupied=occupied) is doc
    assert stroke(doc, "village", (0, 0), reserve=12) is doc
    around = stroke(doc, "land", (-4, 0), (4, 0), reserve=12)
    assert len(items(around)) == 4
    assert around.fixtures is doc.fixtures
    with pytest.raises(ValueError, match="留白区"):
        stroke(doc, "bridge", (0, -2), (0, 2), occupied=occupied)


def test_bundled_assets_are_resolved_on_submit_and_not_saved_as_installation_paths() -> None:
    doc = stroke(ProjectDocument(), "village", (5, 5))
    codec = DmxtCodec()
    loaded = codec.decode(codec.encode(doc, options={"binary": True}).payload).document
    assert loaded is not None
    assert items(loaded) == items(doc)
    assert all("asset_path" not in a for a in items(loaded))
    with pytest.raises(ValueError, match="unknown-landscape"):
        piece_uri("../tide")
    packets: list[bytes] = []
    sync = SceneSnapshotSync()

    def send() -> int:
        return sync.push(loaded, project_file=None, token="main", command_id=1, submit=packets.append)

    assert send() == 2
    assert not sync.issues
    assert piece_uri("tower").encode() in packets[0]
    assert send() == 0
