"""Workshop entry points, resolved in memory without a renderer or a full asset bake."""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import pytest
from tools import stage_equipment as equipment
from tools import stage_oase_rig

pytestmark = pytest.mark.unit


def test_workshop_catalog_preserves_offsets_and_retired_meshes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Stub only expensive geometry generation. Keep the installed manifest and catalog writer.
    def stub(*_args: object, **_kwargs: object) -> bytes:
        return b"glTF"

    for factory in ("_reference", "_optics", "_truss", "_wall"):
        monkeypatch.setattr(equipment, factory, stub)
    monkeypatch.setattr(equipment.stage_hydraulics, "build", stub)
    rigs = equipment._ASSEMBLIES
    monkeypatch.setattr(equipment, "_ASSEMBLIES", tuple((k, title, stub, outlet) for k, title, _, outlet in rigs))
    equipment.build(tmp_path)

    root = tmp_path / "equipment"
    catalog = json.loads((root / "catalog.json").read_bytes())
    rows = {row["key"]: row for row in catalog}
    assert len(rows) == len(catalog)
    assert len({row["title"] for row in catalog}) == len(catalog)
    for key, row in rows.items():
        assert row["path"] == f"equipment/{key}.glb"
        assert (tmp_path / row["path"]).is_file()
    for key in ("pump", "light_rgbw", "light_winch", "jet_fan", "jet_axial", "jet_swirl", "jet_air", "jet_air_multi"):
        assert rows[key]["hidden"] is True
        assert (root / "lod" / f"{key}.glb").is_file()
    assert (root / "jet_dual_basic.glb").is_file()
    assert "jet_dual_basic" not in rows
    assert {"jet_huaxin", "jet_oase", "jet_leaper", "jet_vario", "jet_hjc"} <= rows.keys()
    assert len({factory for _, _, factory, _ in rigs}) == len(rigs)
    for key, _, _, outlet in rigs:
        assert rows[key]["category"] == "jet"
        assert not rows[key].get("hidden")
        assert rows[key]["outlet"] == list(outlet)
        assert len(outlet) == 3
        assert all(math.isfinite(v) for v in outlet)
    assert rows["jet_curtain"]["outlet"] == [0.0, 0.0, 0.0]
    assert rows["jet_hjc"]["outlet"][2] != 0.0
    assert rows["jet_oase"]["outlet"][0] != 0.0


def test_oase_lamp_ring_follows_nozzle_about_one_shared_pivot() -> None:
    rig = stage_oase_rig._bindings()
    nodes = {node["node_id"]: node for node in rig["nodes"]}
    assert set(nodes) == {0, 1, 2, 11, 15, 19}
    assert rig["outlets"][0]["node_id"] == 2
    assert rig["outlets"][0]["position_bind"] == (-0.185, 1.404, 0.0)
    pivot = (-0.185, 0.759, 0.0)
    assert nodes[1]["pivot_bind"] == nodes[2]["pivot_bind"] == pivot
    assert nodes[2]["parent_id"] == 1
    assert nodes[1]["axis_bind"] == (1, 0, 0)
    assert nodes[2]["axis_bind"] == (0, 0, 1)
    assert [lamp["mount_node_id"] for lamp in rig["lamps"]] == [11, 15, 19]
    for index, (lamp, link) in enumerate(zip(rig["lamps"], rig["frame_follow"], strict=True)):
        assert lamp["mount_node_id"] == link["node_id"]
        assert link["driver_node_id"] == 2
        assert link["driver_pivot_bind"] == link["target_pivot_bind"] == pivot
        assert nodes[link["node_id"]]["pivot_bind"] == pivot
        theta = index * math.tau / 3
        expected = (-0.185 + 0.149 * math.sin(theta), 0.998, 0.149 * math.cos(theta))
        assert lamp["lens_center_bind"] == pytest.approx(expected)
        assert lamp["front_normal_bind"] == rig["outlets"][0]["direction_bind"]
        assert lamp["source_radius_reference"] == 0.072


@pytest.mark.parametrize("detail", [False, True])
def test_oase_live_mesh_matches_lens_centres_and_keeps_the_bore_open(detail: bool) -> None:
    rig = stage_oase_rig._bindings()
    nodes = {node["node_id"] for node in rig["nodes"]}
    blob = stage_oase_rig._motion(detail=detail, nodes=nodes)
    size = struct.unpack_from("<I", blob, 12)[0]
    doc = json.loads(blob[20 : 20 + size])
    vertices = memoryview(blob)[28 + size :]

    def stream(index: int) -> memoryview:
        accessor = doc["accessors"][index]
        view = doc["bufferViews"][accessor["bufferView"]]
        start = view["byteOffset"]
        return vertices[start : start + view["byteLength"]]

    lenses: dict[int, list[tuple[float, float, float]]] = {}
    for primitive in doc["meshes"][0]["primitives"]:
        finish = doc["materials"][primitive["material"]]["name"]
        tags = primitive["attributes"]
        points = struct.iter_unpack("<3f20x", stream(tags["POSITION"]))
        ids = struct.iter_unpack("<2f", stream(tags["TEXCOORD_0"]))
        for (x, y, z), (node, _) in zip(points, ids, strict=True):
            if y >= 0.9:
                assert math.hypot(x + 0.185, z) >= 0.015 - 1e-6
            if finish == "Reflective lens preview":
                lenses.setdefault(int(node), []).append((x, y, z))
    assert set(lenses) == {11, 15, 19}
    for lamp in rig["lamps"]:
        xs, ys, zs = zip(*lenses[lamp["mount_node_id"]], strict=True)
        centre = ((min(xs) + max(xs)) * 0.5, max(ys), (min(zs) + max(zs)) * 0.5)
        assert centre == pytest.approx(lamp["lens_center_bind"])
        assert (max(xs) - min(xs), max(zs) - min(zs)) == pytest.approx((0.144, 0.144))
