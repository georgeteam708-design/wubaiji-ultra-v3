"""Packaged library -> immutable project -> WB3D model descriptors. No live outputs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import msgspec
import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import Environment3DDoc, ProjectSubstores
from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.scene_rig import build_scene_fixtures, build_scene_rig
from wubaiji.ui.panels.scene3d.catalog import FAMILY_DEFAULT_MODEL, load_builtin_device_cards
from wubaiji.ui.panels.scene3d.world_builder import WorldBuilder

pytestmark = pytest.mark.unit
_FAN = "lib:fan_jet:f4b5e08f7b:0"


def _models(doc: ProjectDocument) -> dict[str, Any]:
    rows, raw = build_scene_rig(doc)
    assert rows == build_scene_fixtures(doc)
    packet = Wb3dWireCodec.encode_cmd_configure_scene(token="main", fixtures=rows, rig_models_json=raw)
    command = Wb3dWireCodec.decode_envelope(packet).data
    assert len(command["fixtures"]) == len(rows)
    return dict(json.loads(command["rig_models_json"]))


def _old_card(card_id: str) -> FixtureProfile:
    card = next(c for c in load_builtin_device_cards() if c.card_id == card_id)
    return FixtureProfile(
        id=card.card_id,
        name=card.name,
        family=card.family_id,
        channel_count=card.channel_count,
        channels=card.channels,
    )


def test_placed_and_reopened_library_routes_real_assets_and_common_fallbacks() -> None:
    cards = load_builtin_device_cards()
    with ScenarioHarness(load_builtins=False) as h:
        builder = WorldBuilder(h.ctx)
        for i, card in enumerate(cards):
            builder.place(f"fixture:{card.card_id}", ((i * 4.0, 0.0, 0.0),))
        doc = h.ctx.session.document
        data = _models(doc)
        codec = DmxtCodec()
        reopened = codec.decode(codec.encode(doc).payload).document
        assert _models(reopened) == data
        assert not h.dmx.sent_frames

    mapping = {row["fixture"]: row["asset"] for row in data["instances"]}
    assert mapping == {i: card.model_id for i, card in enumerate(cards) if card.model_id}
    assert len(mapping) >= 22
    assert len(data["assets"]) == len(set(mapping.values()))
    coverage = data["coverage"]
    assert coverage["matched"] + coverage["substitutes"] == len(mapping)
    assert coverage["unmatched"] == len(cards) - len(mapping)
    assert coverage["substitutes"] == sum(c.status_badge in ("示意", "演示") for c in cards)
    assert coverage["vertices"] * 96 <= 160 * 1024 * 1024
    for key, desc in data["assets"].items():
        assert desc["url"].startswith("file:///")
        assert desc["url"].endswith(f"/{key}/")
        assert desc["lod"] in ("high", "medium")
        assert set(desc["optical"].values()) == set(desc["lamps"])


def test_older_cards_restore_virtual_joints_water_and_light_groups_without_changing_controls() -> None:
    ids = (_FAN, "lib:airburst:b80572bbef:0", "lib:airburst:823e9b4979:0", "lib:axial_vario:1445a816e0:0")
    profiles = tuple(_old_card(key) for key in ids)
    before = [p.to_legacy_dict() for p in profiles]
    doc = ProjectDocument(
        fixture_profiles=profiles,
        fixtures=tuple(
            FixtureInstance(id=str(i), def_id=p.id, start_channel=i * 32 + 1) for i, p in enumerate(profiles)
        ),
    )
    rows, _ = build_scene_rig(doc)
    data = _models(doc)
    specs = [json.loads(row["spec_json"]) for row in rows]
    assert [spec["water"]["role"] for spec in specs] == ["fan", "airburst", "airburst", "vario"]
    assert [j["kind"] for j in specs[0]["joints"]] == ["motor_x", "motor_y", "motor_z"]
    assert [p.to_legacy_dict() for p in profiles] == before
    assert len(data["assets"]) == 3
    fan, multi, common, _ = data["instances"]
    assert [j["source"] for j in fan["joints"]] == ["motor_x", "motor_y", "motor_z"]
    assert multi["groups"] == [0, 1, 2, 3]
    assert common["groups"] == [0, 0, 0, 0]
    assert len(data["assets"][fan["asset"]]["optical"]) == 24


def test_filtered_patch_indices_and_explicit_legacy_whole_rig_head_sources() -> None:
    p = FixtureProfile(id="legacy", channels=("dimmer",))
    fixtures = tuple(FixtureInstance(id=ident, def_id=p.id) for ident in ("box", "lamp"))
    skipped = FixtureInstance(id="missing", def_id="not-installed")
    model = FAMILY_DEFAULT_MODEL["two_axis_jet"]
    binding = {
        "fixture_id": "box",
        "asset_id": model,
        "authored_display_scale": 0.75,
        "joints": [{"rig_semantic": "motor_x_rad", "source_semantic": "motor_x", "sign": -1}],
        "package_lamps": {"head_sources": [{"lamp_id": "lamp_1", "source_fixture_id": "lamp"}]},
        "url": "file:///not-a-packaged-model",
    }
    env = Environment3DDoc(extra={"whole_rigs": {"bindings": [binding]}})
    doc = ProjectDocument(
        fixture_profiles=(p,), fixtures=(skipped, *fixtures), substores=ProjectSubstores(engine3d_state=env)
    )
    data = _models(doc)
    (model_instance,) = data["instances"]
    assert model_instance["fixture"] == 0
    assert model_instance["heads"] == [1, -1, -1, -1]
    assert data["coverage"]["packaged_heads"] == 1
    assert model_instance["scale"] == 0.75
    assert model_instance["joints"][0]["sign"] == -1
    assert "not-a-packaged-model" not in data["assets"][model]["url"]


def test_unmapped_generic_and_unknown_url_cannot_supply_mesh_paths() -> None:
    profile = FixtureProfile(
        id="generic",
        name="Nozzle Fan  - 7m #7",
        channels=("pump",),
        device_library_id="../../untrusted-device",
    )
    physical = {"device_library": {"integrated_reference": {"model_id": "../../outside", "url": "untrusted"}}}
    fx = FixtureInstance(id="g", def_id="generic", preview_physical=physical)
    data = _models(ProjectDocument(fixture_profiles=(profile,), fixtures=(fx,)))
    assert not data["assets"]
    assert not data["instances"]
    assert data["coverage"]["unmatched"] == 1
    assert build_scene_rig(ProjectDocument()) == ((), "")


@pytest.mark.parametrize(("count", "level"), [(1, "high"), (30, "medium"), (512, "far")])
def test_detail_budget_keeps_one_asset_per_model_across_sizes(count: int, level: str) -> None:
    fan = _old_card(_FAN)
    fixtures = tuple(FixtureInstance(id=f"f{i}", def_id=fan.id, universe=i + 1) for i in range(count))
    data = _models(ProjectDocument(fixture_profiles=(fan,), fixtures=fixtures))
    assert len(data["instances"]) == count
    assert set(data["assets"]) == {FAMILY_DEFAULT_MODEL["fan_jet"]}
    assert data["coverage"]["lods"] == {level: 1}
    assert data["coverage"]["matched"] == count


def test_standalone_rgbw_and_winch_lenses_have_light_nodes() -> None:
    p = (_old_card("lib:luminaire:b66595d7c6:0"), _old_card("lib:lift_luminaire:9848e63d20:0"))
    fixtures = tuple(FixtureInstance(id=f"f{i}", def_id=row.id) for i, row in enumerate(p))
    assets = _models(ProjectDocument(fixture_profiles=p, fixtures=fixtures))["assets"]
    for family, node_id in (("luminaire", 0), ("lift_luminaire", 1)):
        desc = assets[FAMILY_DEFAULT_MODEL[family]]
        assert desc["lights"][0]["node_id"] == node_id
        assert len(desc["optical"]) == len(desc["lamps"]) == 1


def test_missing_assets_preserve_the_whole_control_rig(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("WUBAIJI_ENGINE3D_RESOURCE_ROOT", str(tmp_path))
    profile = msgspec.structs.replace(_old_card(_FAN), device_library_id=FAMILY_DEFAULT_MODEL["fan_jet"])
    doc = ProjectDocument(fixture_profiles=(profile,), fixtures=(FixtureInstance(id="a", def_id=profile.id),))
    rows, models = build_scene_rig(doc)
    assert len(rows) == 1
    assert json.loads(models)["coverage"]["unmatched"] == 1
