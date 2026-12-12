"""Headless document -> WB3D tests, with no device or native session."""

from __future__ import annotations

import json

import msgspec
import pytest
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile, HydraulicNetworkSpec
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import Environment3DDoc, ProjectSubstores
from wubaiji.infrastructure._wb3d_wire import Wb3dWireCodec
from wubaiji.infrastructure.scene_rig import build_scene_fixtures

pytestmark = pytest.mark.unit


def test_scene_roundtrips_universe_slots_position_and_hydraulics() -> None:
    profile = FixtureProfile(id="p", channels=("motor_x", "motor_x_fine", "valve"), motor_ranges={"motor_x": (0, 45)})
    fx = FixtureInstance(
        id="fixture",
        def_id="p",
        universe=3,
        start_channel=510,
        pos_x=45,
        rot_y=91,
        hydraulic=HydraulicNetworkSpec(("pump", "supply"), 0, 0, True, "target", 0.5),
    )
    env = Environment3DDoc(owned_positions={fx.id: (0, 0, 0)}, owned_orientations={fx.id: (0, 0, 0)})
    doc = ProjectDocument(fixture_profiles=(profile,), fixtures=(fx,), substores=ProjectSubstores(engine3d_state=env))
    with ScenarioHarness(initial_document=doc) as harness:
        rows = build_scene_fixtures(harness.ctx.session.document)
    frame = Wb3dWireCodec.encode_cmd_configure_scene(token="main", fixtures=rows)
    (entry,) = Wb3dWireCodec.decode_envelope(frame).data["fixtures"]
    assert entry["universe"] == 3
    assert entry["base_offset"] == 509
    assert entry["anchor"] == entry["rotation_deg"] == (0, 0, 0)
    assert entry["water_input_ids"] == ["pump", "supply"]
    assert entry["pipe_loss"] == entry["check_valve_decay"] == 0
    assert entry["alc_enabled"]
    assert entry["alc_gain"] == 0.5
    assert entry["alc_target_id"] == "target"
    spec = json.loads(entry["spec_json"])
    assert spec["channels"][0] == [509, 510, "motor_x"]
    assert spec["channels"][-1] == [511, -1, "valve"]
    assert spec["joints"][0]["min"] == 0


def test_catalogue_requires_exact_definition_and_name() -> None:
    profile = FixtureProfile(id="arbitrary", name="水帘泵", channels=("pump",))
    profiles = (
        profile,
        msgspec.structs.replace(profile, id="other", name="水帘泵 #1"),
        msgspec.structs.replace(profile, id="changed", channels=("pump", "R")),
    )
    fixtures = tuple(FixtureInstance(id=f"fx{i}", def_id=p.id, start_channel=1 + i) for i, p in enumerate(profiles))
    exact, renamed, changed = build_scene_fixtures(ProjectDocument(fixture_profiles=profiles, fixtures=fixtures))
    assert exact["family"] == "water_curtain"
    assert json.loads(exact["spec_json"])["water"]["role"] == "curtain"
    assert renamed["family"] == changed["family"] == "generic"
    assert json.loads(renamed["spec_json"])["channels"] == [[1, -1, "pump"]]


def test_instance_overrides_are_whitelisted_and_do_not_pollute_shared_profile() -> None:
    profile = FixtureProfile(id="p", channels=("pump", "function_1"))
    fx = FixtureInstance(
        id="one",
        def_id="p",
        world_x=700,
        pos_z=50,
        world_z=-400,
        preview_physical={
            "source_water_pump": "supply",
            "anchor_m": [0, 0.5, 0],
            "water": {
                "role": "fan",
                "max_height_m": 8,
                "gate_channel": "function_1",
                "open_ranges": [{"dmx_min": 0, "dmx_max": 0}],
                "fx": {"injected": True},
            },
            "real_display_override": {"values": {"height_m": 0, "refill_seconds": 0, "extra": "injected"}},
            "channels": [[-1, -1, "injected"]],
            "spec_json": "injected",
        },
    )
    other = msgspec.structs.replace(fx, id="two", universe=2, preview_physical={"world_position_m": [1, 2, 3]})
    first, second = build_scene_fixtures(ProjectDocument(fixture_profiles=(profile,), fixtures=(fx, other)))
    assert first["anchor"] == (7, 1, -4)
    assert second["anchor"] == (1, 2, 3)
    assert first["water_input_ids"] == ("supply",)
    assert "injected" not in first["spec_json"]
    water = json.loads(first["spec_json"])["water"]
    assert water["role"] == "fan"
    assert water["gate"] == "function_1"
    assert water["open"] == [[0, 0]]
    assert water["height"] == water["refill"] == 0
    assert json.loads(second["spec_json"])["water"]["height"] == 3


def test_bad_patch_does_not_wrap_into_other_fixtures() -> None:
    profile = FixtureProfile(id="p", channels=("motor_z", "motor_z_fine"))
    fx = FixtureInstance(id="ok", def_id="p")
    fixtures = (
        msgspec.structs.replace(fx, id="cross", start_channel=512),
        msgspec.structs.replace(fx, id="missing", def_id="absent"),
        msgspec.structs.replace(fx, id="zero", universe=0),
        msgspec.structs.replace(fx, id="negative", start_channel=-1),
        fx,
    )
    (entry,) = build_scene_fixtures(ProjectDocument(fixture_profiles=(profile,), fixtures=fixtures))
    assert entry["id"] == "ok"
    assert json.loads(entry["spec_json"])["channels"][0] == [0, 1, "motor_z"]
    assert build_scene_fixtures(ProjectDocument()) == ()
