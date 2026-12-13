"""Imported water and lamp settings affect the projected rig only."""

from __future__ import annotations

import json
from typing import Any

import msgspec
import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import Environment3DDoc, ProjectSubstores
from wubaiji.infrastructure.scene_rig import build_scene_fixtures, build_scene_rig

pytestmark = pytest.mark.unit


def _document(
    kinematics: object, *physical: dict[str, Any], channels: tuple[str, ...] = ("pump",), name: str = ""
) -> ProjectDocument:
    profile = FixtureProfile(id="p", channels=channels, name=name)
    fixtures = tuple(
        FixtureInstance(id=f"fx{i}", def_id="p", universe=i + 1, start_channel=1, preview_physical=values)
        for i, values in enumerate(physical)
    )
    env = Environment3DDoc(extra={"depence_kinematics": kinematics})
    return ProjectDocument(
        fixture_profiles=(profile,), fixtures=fixtures, substores=ProjectSubstores(engine3d_state=env)
    )


def test_source_profiles_isolate_same_offset_and_require_an_exact_scoped_match() -> None:
    doc = _document(
        {
            "p": {"water": {"height": 32.00003, "role": "mist", "nozzle_radius_m": 0.01}},
            "p@A": {"water": {"height": "7.25"}},
            "p@AB": {"water": {"height": 18}},
            "other@A": {"water": {"height": 20}},
        },
        {},
        {"source_profile": "p@A"},
        {"source_profile": "p@AB"},
        {"source_profile": "p@missing"},
        {"source_profile": "other@A"},
        {"source_profile": "p@A"},
    )
    snapshot = msgspec.json.encode(doc)
    with ScenarioHarness(initial_document=doc, load_builtins=False) as harness:
        rows = build_scene_fixtures(harness.ctx.session.document)
        assert build_scene_rig(doc)[0] == rows
        assert not harness.dmx.sent_frames
    assert msgspec.json.encode(doc) == snapshot
    assert [json.loads(row["spec_json"])["water"] for row in rows] == [
        {"role": "jet", "height": h} for h in (32.00003, 7.25, 18, 3, 32.00003, 7.25)
    ]


def test_instance_water_and_display_overrides_take_precedence_without_changing_other_parameters() -> None:
    doc = _document(
        {"p": {"water": {"height": 15}}},
        {"water": {"max_height_m": 8}},
        {"water": {"relative_display_height": 7, "max_height_m": 8}},
        {"water": {"height_m": 6, "relative_display_height": 7}},
        {
            "water": {"role": "fan", "height_m": 6, "shot_seconds": 0.2, "gate_channel": "pump"},
            "real_display_override": {"values": {"height_m": 0, "refill_seconds": 0.5}},
        },
        {"water": {"height_m": 1_000_001}, "real_display_override": {"values": {"height_m": True}}},
        {},
    )
    waters = [json.loads(row["spec_json"])["water"] for row in build_scene_fixtures(doc)]
    assert [water["height"] for water in waters] == [8, 7, 6, 0, 15, 15]
    assert waters[3] == {"role": "fan", "height": 0, "gate": "pump", "shot": 0.2, "refill": 0.5}


def test_supply_keeps_channels_and_hydraulics_without_becoming_an_emitter() -> None:
    doc = _document(
        {"p": {"water": {"height": 12}}, "p@supply": {"water": {"emitter": False, "height": 8}}},
        {"source_profile": "p@supply", "source_water_pump": "upstream", "water": {"height_m": 10}},
        {"water": {"emitter": False}},
        {"water": {"role": "none"}},
        {},
    )
    supply, disabled, hidden, jet = build_scene_fixtures(doc)
    assert supply["water_input_ids"] == ("upstream",)
    for row in (supply, disabled, hidden):
        assert json.loads(row["spec_json"]) == {"channels": [[0, -1, "pump"]]}
    assert json.loads(jet["spec_json"])["water"]["height"] == 12


def test_imported_water_cannot_introduce_a_role() -> None:
    doc = _document(
        {"p": {"water": {"height": 12, "role": "jet"}}},
        {},
        {"water": {"height_m": 10}},
        {"real_display_override": {"values": {"height_m": 9}}},
        channels=("R",),
    )
    assert all("water" not in json.loads(row["spec_json"]) for row in build_scene_fixtures(doc))


@pytest.mark.parametrize("value", [None, True, 0, -1, "bad", "nan", float("inf"), "1e999", 10**400, [], {}])
def test_invalid_imported_height_preserves_default(value: object) -> None:
    (row,) = build_scene_fixtures(_document({"p": {"water": {"height": value}}}, {}))
    assert json.loads(row["spec_json"])["water"]["height"] == 3


def test_imported_height_is_independent_of_the_instance_validation_limit() -> None:
    (row,) = build_scene_fixtures(_document({"p": {"water": {"height": 1_000_001.5}}}, {}))
    assert json.loads(row["spec_json"])["water"]["height"] == 1_000_001.5


def test_radius_provenance_distinguishes_catalogue_default_and_explicit_zero() -> None:
    doc = _document(
        {"p": {"water": {"height": 12, "nozzle_radius_m": 2}}},
        {},
        {"water": {"nozzle_radius_m": 0}},
        {"real_display_override": {"values": {"nozzle_radius_m": 0}}},
        {"water": {"nozzle_radius_m": 0.008}},
        {"water": {"nozzle_radius_m": False}, "real_display_override": {"values": {"nozzle_radius_m": "0.1"}}},
        {"water": {"nozzle_radius_m": -1}, "real_display_override": {"values": {"nozzle_radius_m": 1_000_001}}},
        name="水帘泵",
    )
    rows = build_scene_fixtures(doc)
    assert [row["nozzle_radius_authored"] for row in rows] == [False, True, True, True, False, False]
    assert all("nozzle_radius_authored" not in row["spec_json"] for row in rows)
    radii = [json.loads(row["spec_json"])["water"]["nozzle_radius_m"] for row in rows]
    assert radii == [0.008, 0, 0, 0.008, 0.008, 0.008]


def test_lamp_mount_is_explicit_per_instance_metadata_across_the_legacy_round_trip() -> None:
    doc = _document(
        {},
        {},
        {"lamp_mount": "fixed"},
        {"lamp_mount": "frame"},
        {"lamp_mount": "sleeve"},
        {"lamp_mount": "sleeve", "real_display_override": {"values": {"lamp_mount": "fixed"}}},
        {"real_display_override": {"values": {"lamp_mount": "frame"}}},
        {},
    )
    instances = tuple(FixtureInstance.from_legacy_dict(fx.to_legacy_dict()) for fx in doc.fixtures)
    restored = msgspec.structs.replace(doc, fixtures=instances)
    rows = build_scene_fixtures(restored)
    assert [row.get("lamp_mount") for row in rows] == [None, "fixed", "frame", "sleeve", "fixed", "frame", None]
    assert "lamp_mount" not in rows[0]
    assert "lamp_mount" not in rows[-1]
    assert all(row["spec_json"] == rows[0]["spec_json"] for row in rows)
    assert build_scene_rig(restored)[0] == rows
    assert restored == doc


@pytest.mark.parametrize("invalid", [None, False, 1, [], {}, "FRAME", "fixed ", "unknown"])
def test_invalid_mount_cannot_erase_an_explicit_choice_or_invent_one(invalid: object) -> None:
    override = {"values": {"lamp_mount": invalid}}
    doc = _document(
        {"p": {"lamp_mount": "frame"}},
        {"lamp_mount": invalid},
        {"real_display_override": override},
        {"lamp_mount": "frame", "real_display_override": override},
        {"lamp_mount": "sleeve", "real_display_override": {"values": invalid}},
    )
    invalid_base, invalid_override, frame, sleeve = build_scene_fixtures(doc)
    assert "lamp_mount" not in invalid_base
    assert "lamp_mount" not in invalid_override
    assert frame["lamp_mount"] == "frame"
    assert sleeve["lamp_mount"] == "sleeve"
