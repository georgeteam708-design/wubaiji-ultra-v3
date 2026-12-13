"""Offline TopView edits share the exact DeviceIndex order and workbench pose conventions."""

from __future__ import annotations

from struct import pack, unpack
from typing import Any

import msgspec
import pytest
from msgspec.structs import replace
from tests.harness import ScenarioHarness

from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile, resolve_fixture_position_m
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.substores import Environment3DDoc, ProjectSubstores
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.godot_cues import edit_command, revision
from wubaiji.infrastructure.godot_stage import _rig

pytestmark = pytest.mark.unit


def _document() -> ProjectDocument:
    profiles = (FixtureProfile("RGB", channels=("R", "G", "B")), FixtureProfile("supply", channels=("pump",)))
    fixtures = (
        FixtureInstance(
            "light",
            def_id="RGB",
            universe=2,
            start_channel=10,
            pos_x=340,
            pos_y=980,
            pos_z=59,
            preview_physical={"world_position_m": [2.1, 1.25, -2.5], "anchor_m": [-0.6, 0.25, 0.5]},
        ),
        FixtureInstance("pump", def_id="supply", start_channel=3, preview_physical={"water": {"emitter": False}}),
        FixtureInstance(
            "jet",
            def_id="supply",
            start_channel=4,
            pos_x=110,
            pos_y=220,
            pos_z=35,
            world_x=815,
            world_z=90,
            rot_x=17,
            installation_quaternion=(0.0, 0.0, 0.0, 1.0),
            preview_physical={"water": {"height_m": 5}, "anchor_m": [0.125, 0.375, -0.5]},
        ),
        FixtureInstance(
            "other",
            def_id="supply",
            start_channel=5,
            pos_x=215,
            pos_y=280,
            pos_z=79,
            preview_physical={"water": {"height_m": 3}},
        ),
    )
    env = Environment3DDoc(
        owned_positions={"jet": (16.123456789, 7.625, 34.5)}, owned_orientations={"jet": (81, 37, 12)}
    )
    return ProjectDocument(fixtures=fixtures, fixture_profiles=profiles, substores=ProjectSubstores(engine3d_state=env))


def _payload(doc: ProjectDocument, changes: list[dict[str, Any]], **extra: Any) -> bytes:
    return msgspec.json.encode(
        {
            "revision": revision(doc),
            "markers": doc.markers,
            "loop": doc.loop,
            "layout_edits": changes,
            **extra,
        }
    )


def _jet(**overrides: Any) -> dict[str, Any]:
    # Godot Vector2 is single precision. Y comes from a PackedFloat64Array.
    x = unpack("<f", pack("<f", 16.248456789))[0]
    return {"id": "jet", "row": 0, "position": [x, 8.0, -0.5], **overrides}


@pytest.mark.parametrize("fields", [{"height_m": 0}, {"nozzle_radius_m": 0}, {"height_m": 0, "nozzle_radius_m": 0}])
def test_only_edited_display_fields_are_authored(fields: dict[str, int]) -> None:
    with ScenarioHarness(initial_document=_document(), load_builtins=False) as harness:
        ctx = harness.ctx
        doc = ctx.session.document
        original = _rig(doc).fixtures[0]
        payload = _payload(doc, [_jet()], fixture_edits=[{"id": "jet", **fields}])
        result = ctx.commands.execute(edit_command(doc, payload))
        archive = DmxtCodec()
        reopened = archive.decode(archive.encode(result, options={"binary": True}).payload).document
        for current in (result, reopened):
            override = current.fixtures[2].preview_physical["real_display_override"]
            assert override["values"] == fields
            jet = _rig(current).fixtures[0]
            assert jet["max_height_m"] == fields.get("height_m", original["max_height_m"])
            assert jet["nozzle_radius_m"] == fields.get("nozzle_radius_m", original["nozzle_radius_m"])
            assert jet["nozzle_radius_authored"] is ("nozzle_radius_m" in fields)
        restored = ctx.commands.undo()
        assert restored is not None
        assert restored.fixtures == doc.fixtures
        assert restored.substores == doc.substores
        assert not ctx.commands.can_undo()
        reapplied = ctx.commands.redo()
        assert reapplied is not None
        assert reapplied.fixtures == result.fixtures
        assert reapplied.substores == result.substores
        assert not harness.sent_dmx_frames()


@pytest.mark.parametrize("fields", [{}, {"height_m": None}, {"nozzle_radius_m": None}, {"height": 1}])
def test_display_rejects_empty_null_and_misspelled_changes(fields: dict[str, Any]) -> None:
    doc = _document()
    with pytest.raises(msgspec.ValidationError):
        edit_command(doc, _payload(doc, [], fixture_edits=[{"id": "jet", **fields}]))


def test_height_only_edit_cannot_replace_an_intervening_radius_override() -> None:
    doc = _document()
    payload = _payload(doc, [], fixture_edits=[{"id": "jet", "height_m": 0}])
    command = edit_command(doc, payload)
    values = {"nozzle_radius_m": 0.04, "lamp_mount": "fixed"}
    doc.fixtures[2].preview_physical["real_display_override"] = {"values": values}
    with pytest.raises(ValueError, match="合并"):
        command.apply(doc)
    refreshed = _payload(doc, [], fixture_edits=[{"id": "jet", "height_m": 0}])
    result = edit_command(doc, refreshed).apply(doc)
    assert result.fixtures[2].preview_physical["real_display_override"]["values"] == {
        "nozzle_radius_m": 0.04,
        "lamp_mount": "fixed",
        "height_m": 0,
    }
    assert "height_m" not in values


def test_mixed_edits_update_only_moved_axes_with_one_undo_and_round_trip() -> None:
    with ScenarioHarness(initial_document=_document(), load_builtins=False) as harness:
        ctx = harness.ctx
        doc = ctx.session.document
        env = doc.substores.engine3d_state
        moves = [{"id": "light", "row": 2, "position": [0, 1.5, -2]}, _jet()]
        data = _payload(
            doc,
            moves,
            fixture_edits=[{"id": "jet", "height_m": 9, "nozzle_radius_m": 0.03}],
            markers=[{"t": 2, "text": "起"}],
            vault={"upsert": [{"id": "rain", "name": "小雨"}], "remove": []},
        )
        result = ctx.commands.execute(edit_command(doc, data))
        light, pump, jet, other = result.fixtures
        assert pump is doc.fixtures[1]
        assert other is doc.fixtures[3]
        assert (jet.pos_x, jet.pos_y, jet.pos_z) == (110, 0, 35)
        assert (jet.world_x, jet.world_z) == (815, 90)
        assert jet.installation_quaternion == doc.fixtures[2].installation_quaternion
        assert jet.preview_physical["anchor_m"] == [0.125, 0.375, -0.5]
        assert jet.preview_physical["real_display_override"]["values"]["height_m"] == 9
        assert light == replace(doc.fixtures[0], pos_x=60.0)
        assert result.substores.engine3d_state.owned_orientations is env.owned_orientations
        assert result.substores.dispatch_state.effect_cache.entries[0]["name"] == "小雨"
        assert result.markers[0].text == "起"
        assert env.owned_positions["jet"] == (16.123456789, 7.625, 34.5)
        archive = DmxtCodec()
        reopened = archive.decode(archive.encode(result, options={"binary": True}).payload).document
        for restored in (result, reopened):
            positions = restored.substores.engine3d_state.owned_positions
            assert positions["jet"] == (16.123456789, 7.625, 0.0)
            assert positions["light"] == (0.6, 1.25, -2.5)
            rig = _rig(restored)
            assert rig.fixtures[0]["position"] == (16.248456789, 8.0, -0.5)
            assert rig.devices[0]["position"] == (0.0, 1.5, -2.0)
            assert rig.fixtures[0]["max_height_m"] == 9
        original = ctx.commands.undo()
        assert original is not None
        assert original.fixtures == doc.fixtures
        assert original.substores == doc.substores
        assert original.markers == doc.markers
        assert not ctx.commands.can_undo()
        replayed = ctx.commands.redo()
        assert replayed is not None
        assert replayed.fixtures == result.fixtures
        assert replayed.substores == result.substores
        assert not harness.sent_dmx_frames()


def test_legacy_centimetres_can_move_to_explicit_origin_without_touching_height() -> None:
    doc = _document()
    fx = replace(doc.fixtures[-1], world_x=-550, world_z=370)
    doc = replace(doc, fixtures=(*doc.fixtures[:-1], fx))
    data = _payload(doc, [{"id": "other", "row": 1, "position": [0, 0.79, 0]}])
    changed = edit_command(doc, data).apply(doc)
    placed = changed.fixtures[-1]
    assert placed == replace(fx, pos_x=0, pos_y=0)
    assert resolve_fixture_position_m(placed, changed.substores.engine3d_state.owned_positions) == (0, 0.79, 0)


def test_tiny_roundoff_cannot_claim_a_location_or_consume_undo() -> None:
    with ScenarioHarness(initial_document=_document(), load_builtins=False) as harness:
        doc = harness.ctx.session.document
        point = _jet()
        point["position"][2] = 34
        data = _payload(doc, [point])
        assert harness.ctx.commands.execute(edit_command(doc, data)) is doc
        assert not harness.ctx.commands.can_undo()


@pytest.mark.parametrize(
    "changes",
    [
        [_jet(), _jet()],
        [_jet(row=1)],
        [_jet(row=-1)],
        [_jet(row=999)],
        [_jet(id="pump", row=3)],
        [_jet(id="", row=3)],
        [_jet(id="missing")],
        [_jet(position=[0, 7.625, 0])],
        [_jet(position=[0, 8])],
        [_jet(position=[True, 8, 0])],
        [_jet(position=[1_000_001, 8, 0])],
        [_jet(position=[-1_000_000, 8, 0])],
        [_jet(rotation=[0, 0, 0])],
        [_jet()] * 8193,
    ],
)
def test_invalid_rows_and_unpatched_drafts_are_atomic(changes: list[dict[str, Any]]) -> None:
    doc = _document()
    data = _payload(doc, changes, markers=[{"t": 2, "text": "无效"}])
    with pytest.raises(ValueError, match=r"平面|\$\.layout_edits"):
        edit_command(doc, data)
    assert not doc.markers
    assert doc.substores.engine3d_state.owned_positions["jet"][2] == 34.5


def test_stale_layout_and_same_identity_in_place_mutation_are_rejected() -> None:
    doc = _document()
    data = _payload(doc, [_jet()])
    command = edit_command(doc, data)
    other = replace(doc, fixtures=(*doc.fixtures[:-1], replace(doc.fixtures[-1], pos_x=15)))
    with pytest.raises(ValueError, match="合并"):
        command.apply(other)
    doc.substores.engine3d_state.owned_positions["jet"] = (1, 2, 3)
    with pytest.raises(ValueError, match="合并"):
        command.apply(doc)
