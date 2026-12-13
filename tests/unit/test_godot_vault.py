"""Document-backed scene transfers and paint strokes, entirely in memory."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import msgspec
import pytest
from msgspec.structs import replace
from tests.harness import ScenarioHarness

from wubaiji.application.commands import TransformDocumentCommand, get_document_tracks
from wubaiji.domain.effects import EffectMacroSpec, EffectProgramV3
from wubaiji.domain.enums import HoldMode, TrackKind
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.substores import DispatchDoc, EffectCacheDoc, ProjectSubstores
from wubaiji.domain.timeline import Clip, ClipMetadata, TimelineProgram, Track
from wubaiji.infrastructure._godot_vault import build_vault_clip, update_vault, vault
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.godot_cues import edit_command
from wubaiji.infrastructure.godot_stage import export_preview

pytestmark = pytest.mark.unit


def _document(*more: dict[str, Any]) -> ProjectDocument:
    entry = {
        "id": "a",
        "name": "水幕",
        "category": "春",
        "trigger_mode": "SOLO",
        "solo_group": "one",
        "fixture_ids": ["left", "right"],
        "channel_values": {"pump": 200, "R": 33, "G": 0},
        "channels": [[2, 10, 12], [2, 10, 15], [3, 10, 200], [2, 11, 0], [2, 512, 0]],
        "params": {"macro_values": {"macro_1": 0}, "private": "retain"},
        "macro_envelopes": {"macro_1": {"points": [{"x": 0, "y": 0, "c2x": 0.3, "c2y": 0.8}, {"x": 1, "y": 1}]}},
        "effect_program_v3": EffectProgramV3(name="浪", outputs={"pump": "macro_1"}).to_legacy_dict(),
        "extra": {"media": "not-exported"},
    }
    cache = EffectCacheDoc(entries=(entry, *more), extra={"revision": 7})
    dispatch = DispatchDoc(effect_cache=cache, trigger_keys={"F1": "a"}, extra={"keep": True})
    return ProjectDocument(
        metadata=ProjectMetadata(current_program_id="show", bpm=96),
        programs=(
            TimelineProgram("old", tracks=(Track("water", kind=TrackKind.AUDIO),)),
            TimelineProgram("show", tracks=(Track("water", universes=(2, 3)), Track("music", kind=TrackKind.AUDIO))),
        ),
        substores=ProjectSubstores(dispatch_state=dispatch),
        fixture_profiles=(FixtureProfile("jet", channels=("pump", "R", "G")),),
        fixtures=(
            FixtureInstance("left", def_id="jet", universe=2, start_channel=10),
            FixtureInstance("right", def_id="jet", universe=3, start_channel=10),
        ),
    )


def _clip(doc: ProjectDocument, payload: dict[str, Any], track: str = "water") -> Clip:
    return build_vault_clip(doc, payload, track_id=track, clip_id="stroke", start_time_s=1.5)


def test_projection_matches_the_cache_without_exporting_private_state() -> None:
    doc = _document({"scene_id": "legacy", "mode": "flash", "duration_s": 0}, {"id": "a"}, {})
    result = vault(doc)
    assert result["bpm"] == 96
    a, b = result["entries"]
    assert (a["trigger_mode"], a["solo_group"], a["channel_values"]["G"]) == ("solo", "one", 0)
    assert a["macro_values"] == {"macro_1": 0.0}
    assert a["channels"] == [[2, 10, 15], [2, 11, 0], [2, 512, 0], [3, 10, 200]]
    assert (b["id"], b["trigger_mode"], b["duration_s"]) == ("legacy", "flash", 0)
    assert b"private" not in msgspec.json.encode(result)
    assert "effect_program_v3" not in a
    assert "extra" not in a
    a["channel_values"]["pump"] = 0
    assert vault(doc)["entries"][0]["channel_values"]["pump"] == 200
    assert vault(ProjectDocument(metadata=ProjectMetadata(bpm=float("nan")))) == {"entries": [], "bpm": 120}


def test_capture_reuses_visible_offsets_and_filters_unsupported_patches() -> None:
    channels = ("motor_x", "pump", "R", "G", "B", "strobe", "dimmer")
    doc = ProjectDocument(
        fixture_profiles=(
            FixtureProfile("jet", channels=channels),
            FixtureProfile("other", channels=channels),
            FixtureProfile("motor", channels=("motor_x",)),
            FixtureProfile("lamp", channels=("dimmer",)),
        ),
        fixtures=(
            FixtureInstance("left", def_id="jet", universe=1, start_channel=10),
            FixtureInstance("right", def_id="other", universe=3, start_channel=506),
            FixtureInstance("outside", def_id="jet", universe=3, start_channel=507),
            FixtureInstance("motor", def_id="motor"),
            FixtureInstance("lamp", def_id="lamp", universe=4, start_channel=512),
            FixtureInstance("missing", def_id="unknown"),
        ),
    )
    capture = vault(doc)["capture"]
    assert capture == {
        "profiles": [{"pump": 1, "R": 2, "G": 3, "B": 4, "dimmer": 6}, {"dimmer": 0}],
        "fixtures": [["left", 1, 10, 0], ["right", 3, 506, 0], ["lamp", 4, 512, 1]],
    }
    assert update_vault(doc, {"entries": [], "capture": capture}) is doc
    with pytest.raises(ValueError, match="只读"):
        update_vault(doc, {"upsert": [], "remove": [], "capture": capture})
    capture["profiles"][0]["pump"] = True
    with pytest.raises(ValueError, match="只读"):
        update_vault(doc, {"entries": [], "capture": capture})
    capture["profiles"][0]["pump"] = 1.0
    assert update_vault(doc, {"entries": [], "capture": capture}) is doc
    capture["fixtures"][0][2] = 11
    with pytest.raises(ValueError, match="只读"):
        update_vault(doc, {"entries": [], "capture": capture})
    assert vault(doc)["capture"]["fixtures"][0][2] == 10


def test_optional_capture_budget_never_blocks_loading(monkeypatch: pytest.MonkeyPatch) -> None:
    doc = _document()
    original = vault(doc)
    assert original.pop("capture")["profiles"] == [{"pump": 0, "R": 1, "G": 2}]
    assert vault(replace(doc, fixtures=doc.fixtures * 4097)) == original
    monkeypatch.setattr("wubaiji.infrastructure._godot_vault._CAPTURE_BYTES", 1)
    assert vault(doc) == original
    assert update_vault(doc, original) is doc


def test_capture_retains_two_fixtures_when_one_is_dark() -> None:
    doc = _document()
    patch = vault(doc)["capture"]
    triples = []
    for fid, universe, start, index in patch["fixtures"]:
        for offset in patch["profiles"][index].values():
            triples.append([universe, start + offset, 0 if fid == "left" else 170])
    row = {
        "id": "captured",
        "fixture_ids": ["left", "right"],
        "channel_values": {"pump": 170, "R": 170, "G": 170},
        "channels": triples,
    }
    updated = update_vault(doc, {"upsert": [row], "remove": []})
    clip = _clip(updated, {"id": "captured", "duration": 2})
    assert clip.frames[0].data[9:12] == bytes(3)
    assert clip.frames[1].data[9:12] == bytes([170, 170, 170])
    assert clip.active_channels_by_universe[2] == (10, 11, 12)


def test_update_is_atomic_and_preserves_opaque_data_and_sparse_zeros() -> None:
    with ScenarioHarness(initial_document=_document({"id": "remove"}), load_builtins=False) as harness:
        doc = harness.ctx.session.document
        assert update_vault(doc, msgspec.json.decode(msgspec.json.encode(vault(doc)))) is doc
        original = doc.substores.dispatch_state
        rows = vault(doc)["entries"]
        rows[0]["name"] = "新水幕"
        rows[0]["channel_values"]["R"] = 61.0
        rows[0]["macro_values"]["macro_1"] = 0.45
        rows[1] = {"id": "new", "name": "落幕", "channel_values": {"pump": 0}}
        bus = harness.ctx.commands
        changed = bus.execute(TransformDocumentCommand(lambda d: update_vault(d, {"entries": rows})))
        dispatch = changed.substores.dispatch_state
        first, second = dispatch.effect_cache.entries
        assert first["name"] == "新水幕"
        assert second["id"] == "new"
        assert first["params"] == {"macro_values": {"macro_1": 0.45}, "private": "retain"}
        assert first["extra"] is original.effect_cache.entries[0]["extra"]
        assert dispatch.trigger_keys == original.trigger_keys
        assert dispatch.extra == original.extra
        assert dispatch.effect_cache.extra == original.effect_cache.extra
        assert [2, 10, 15] in first["channels"]
        assert [2, 11, 61] in first["channels"]
        assert [2, 512, 0] in first["channels"]
        rows[0]["channel_values"]["R"] = 4
        assert first["channel_values"]["R"] == 61
        restored = bus.undo()
        assert restored is not None
        assert restored.substores.dispatch_state == original
        assert not bus.can_undo()
        redone = bus.redo()
        assert redone is not None
        assert redone.substores.dispatch_state == dispatch
        assert not harness.sent_dmx_frames()


def test_drop_respects_per_fixture_values_envelopes_and_placement() -> None:
    doc = _document()
    row = vault(doc)["entries"][0]
    stroke = {**row, "kind": "vault", "duration": 0.5, "hold_mode": "last_cycle", "live": False}
    clip = _clip(doc, stroke)
    assert clip.metadata == ClipMetadata(label="水幕", scene_id="a")
    assert (clip.start_time, clip.duration, clip.timing.source_duration) == (1.5, 0.5, 0.5)
    assert clip.timing.hold_mode == HoldMode.LAST_CYCLE
    assert clip.timing.hold_last_frame
    assert clip.fade.fade_in == 0.25
    assert clip.fade.fade_out == 0
    assert not clip.effect.is_preset_clip
    assert clip.effect.macro_values == {"macro_1": 0}
    assert clip.effect.effect_program_v3
    assert clip.effect.effect_program_v3.name == "浪"
    assert clip.effect.macro_envelopes["macro_1"].points[0].c2y == 0.8
    assert clip.sequential.base_order_fixture_ids == ("left", "right")
    assert clip.active_channels_by_universe == {2: (10, 11, 12, 512), 3: (10, 11, 12)}
    assert clip.frames[0].data[9:12] == bytes([15, 0, 0])
    assert clip.frames[1].data[9:12] == bytes([200, 33, 0])
    row["channel_values"]["pump"] = 0.0
    updated = _clip(doc, {**row, "duration": 4, "fade_in": 0, "fade_out": 0})
    assert updated.frames[0].data[9:12] == bytes([0, 0, 0])
    assert updated.frames[1].data[9:12] == bytes([0, 33, 0])
    assert updated.fade.fade_in == updated.fade.fade_out == 0


def test_brush_placeholder_uses_active_program_and_preserves_selection() -> None:
    doc = _document()
    brush = {"kind": "brush", "name": "制作效果", "duration": 0.024, "fixture_ids": ["left"]}
    clip = _clip(doc, brush)
    assert clip.effect.preset_name == clip.metadata.label == "制作效果"
    assert not clip.frames
    assert not clip.effect.is_preset_clip
    assert not clip.metadata.scene_id
    assert clip.clip_universes == (2, 3)
    assert clip.sequential.base_order_fixture_ids == ("left",)
    assert clip.fade.fade_in == clip.fade.fade_out == 0
    assert clip.duration == 0.024
    with pytest.raises(ValueError, match="轨道"):
        _clip(doc, brush, "music")


def test_effect_preset_macros_keep_physical_units_and_project_program() -> None:
    program = EffectProgramV3(
        name="追光",
        macros=(
            EffectMacroSpec("macro_1", min_value=-2, max_value=6),
            EffectMacroSpec("macro_2"),
            EffectMacroSpec("macro_3"),
        ),
    )
    doc = _document(
        {
            "id": "preset",
            "params": {"macro_values": {"macro_1": 2.0}},
            "effect_program_v3": program.to_legacy_dict(),
        }
    )
    data = vault(doc)
    row = data["entries"][1]
    assert row["macro_values"] == {"macro_1": 0.5}
    row["macro_values"]["macro_1"] = 0.25
    clip = _clip(doc, {**row, "effect_program_v3": {"name": "discard"}})
    assert clip.effect.macro_values == {"macro_1": 0.0}
    assert clip.effect.effect_program_v3 is not None
    assert clip.effect.effect_program_v3.name == "追光"
    updated = update_vault(doc, data)
    stored = updated.substores.dispatch_state.effect_cache.entries[1]
    assert stored["params"]["macro_values"] == {"macro_1": 0.0}
    assert vault(updated)["entries"][1]["macro_values"] == {"macro_1": 0.25}


def test_creation_limits_payload_to_editable_keys_and_honors_stale_selection() -> None:
    doc = _document()
    rows = vault(doc)["entries"]
    rows.append(
        {
            "id": "new",
            "name": "新建",
            "fixture_ids": ["missing"],
            "channel_values": {"pump": 180},
        }
    )
    with pytest.raises(ValueError, match="效果"):
        update_vault(doc, {"entries": [{**rows[-1], "effect_program_v3": {"name": "discard"}}]})
    after = update_vault(doc, {"entries": rows})
    stored = after.substores.dispatch_state.effect_cache.entries[-1]
    assert "effect_program_v3" not in stored
    assert "extra" not in stored
    assert not _clip(after, stored).frames
    all_fixtures = _clip(after, {**stored, "fixture_ids": []})
    assert all_fixtures.active_channels_by_universe == {2: (10,), 3: (10,)}


@pytest.mark.parametrize("duration", [0, float("inf"), -0.1, 0.023, 86400])
def test_invalid_paint_duration_is_rejected(duration: float) -> None:
    with pytest.raises(ValueError, match="片段"):
        _clip(_document(), {"kind": "brush", "duration": duration})


def test_dangling_references_and_duplicates_never_delete_originals() -> None:
    doc = _document({"id": "linked"})
    clip = Clip("old", metadata=ClipMetadata(scene_id="linked"))
    doc = replace(doc, programs=(*doc.programs, TimelineProgram("saved", tracks=(Track("fx", clips=(clip,)),))))
    projection = vault(doc)
    assert projection["protected_ids"] == ["a", "linked"]
    assert update_vault(doc, projection) is doc
    with pytest.raises(ValueError, match="只读"):
        update_vault(doc, {**projection, "protected_ids": []})
    rows = projection["entries"]
    for bad in [rows[:1], rows[1:], [*rows, rows[0]]]:
        with pytest.raises(ValueError, match=r"引用|重复"):
            update_vault(doc, {"entries": bad})
    assert vault(doc)["entries"] == rows


@pytest.mark.parametrize(
    "bad",
    [
        {"channel_values": {"R": True}},
        {"fixture_ids": False},
        {"channel_values": []},
        {"channels": [[1, 513, 45]]},
        {"fixture_ids": ["x"] * 8193},
        {"macro_values": {"macro_3": float("nan")}},
        {"macro_envelopes": {"macro_3": {"points": [{"x": 1, "y": 0}, {"x": 0, "y": 0}]}}},
        {"macro_envelopes": {"macro_1": {"source": "expression", "points": [{"x": 0, "y": 0}, {"x": 1, "y": 1}]}}},
    ],
)
def test_invalid_entry_fields_are_rejected(bad: dict[str, Any]) -> None:
    doc = _document()
    row = vault(doc)["entries"][0]
    with pytest.raises(ValueError, match=r"效果|包络|通道|设备|宏"):
        update_vault(doc, {"entries": [{**row, **bad}]})


def test_incremental_updates_keep_order_and_share_untouched_rows() -> None:
    doc = _document({"id": "remove"}, {"id": "keep", "extra": [1, 2]}, {"id": "last"})
    upsert = [
        {"id": "new1", "name": "蓝", "color": "123abc"},
        {"id": "last", "name": "末"},
        {"id": "a", "name": "首"},
        {"id": "new2", "name": "橙"},
    ]
    payload = msgspec.json.decode(msgspec.json.encode({"upsert": upsert, "remove": ["remove"]}))
    assert len(msgspec.json.encode(payload)) < len(msgspec.json.encode(vault(doc)))
    result = update_vault(doc, payload)
    entries = result.substores.dispatch_state.effect_cache.entries
    assert [row["id"] for row in entries] == ["a", "keep", "last", "new1", "new2"]
    assert entries[1] is doc.substores.dispatch_state.effect_cache.entries[2]
    assert entries[0]["channels"] is doc.substores.dispatch_state.effect_cache.entries[0]["channels"]
    assert entries[3]["color"] == "#" + upsert[0]["color"]
    assert update_vault(doc, {"upsert": [], "remove": []}) is doc
    assert update_vault(result, {"upsert": upsert, "remove": []}) is result
    assert update_vault(doc, vault(result)) == result


def test_stage_projection_stroke_and_delta_survive_binary_show_round_trip(tmp_path: Path) -> None:
    with ScenarioHarness(initial_document=_document(), load_builtins=False) as harness:
        doc = harness.ctx.session.document
        stage = msgspec.json.decode(export_preview(doc, tmp_path / "show.json").read_bytes())
        assert stage["vault"] == vault(doc)
        row = stage["vault"]["entries"][0]
        row["name"] = "新场景"
        row["channel_values"]["pump"] = 0
        drop = {**row, "kind": "vault", "duration": 1.25, "hold_mode": "last_frame"}
        request = {
            "revision": stage["revision"],
            "markers": [],
            "loop": None,
            "vault": {"upsert": [row], "remove": []},
            "strokes": [{"track": "water", "start": 1.5, "payload": drop}],
        }
        bus = harness.ctx.commands
        edited = bus.execute(edit_command(doc, msgspec.json.encode(request)))
        clip = get_document_tracks(edited)[0].clips[0]
        assert [frame.data[9] for frame in clip.frames] == [0, 0]
        assert [frame.data[10] for frame in clip.frames] == [0, 33]
        codec = DmxtCodec()
        restored = codec.decode(codec.encode(edited, options={"binary": True}).payload).document
        assert vault(restored) == vault(edited)
        assert get_document_tracks(restored)[0].clips == (clip,)
        before = bus.undo()
        assert before is not None
        assert vault(before) == vault(doc)
        assert get_document_tracks(before) == get_document_tracks(doc)
        assert not bus.can_undo()
        assert not harness.sent_dmx_frames()


@pytest.mark.parametrize(
    "malformed",
    [
        {},
        {"upsert": []},
        {"remove": []},
        {"upsert": [], "remove": [], "entries": []},
        {"upsert": [], "remove": [], "unknown": 1},
        {"entries": [], "unknown": 1},
        {"upsert": [{"id": "a", "extra": {}}], "remove": []},
        {"upsert": [{"id": "b"}], "remove": ["b"]},
        {"upsert": [{"id": "a"}, {"id": "a"}], "remove": []},
        {"upsert": [{"name": "缺少编号"}], "remove": []},
        {"upsert": [], "remove": ["missing"]},
        {"upsert": [], "remove": ["b", "b"]},
        {"upsert": [], "remove": ["a"]},
        {"upsert": [], "remove": "b"},
    ],
)
def test_invalid_changes_are_rejected_atomically(malformed: dict[str, Any]) -> None:
    doc = _document({"id": "b"})
    prior = vault(doc)
    with pytest.raises(ValueError, match="效果"):
        update_vault(doc, malformed)
    assert vault(doc) == prior


def test_total_capacity_includes_existing_entries() -> None:
    doc = _document()
    updates = [{"id": str(i)} for i in range(8192)]
    with pytest.raises(ValueError, match="8192"):
        update_vault(doc, {"upsert": updates, "remove": []})
    with pytest.raises(ValueError, match="数量"):
        update_vault(doc, {"upsert": [*updates, {"id": "tail"}], "remove": []})
