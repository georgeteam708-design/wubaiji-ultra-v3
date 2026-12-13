"""The stage returns an atomic, bounded draft. Nothing is sent to a device."""

from __future__ import annotations

from typing import Any

import msgspec
import pytest
from msgspec.structs import replace
from tests.harness import ScenarioHarness

from wubaiji.domain.effects import EffectProgramV3
from wubaiji.domain.enums import TrackKind, UiMode
from wubaiji.domain.fixtures import FixtureInstance, FixtureProfile
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.substores import DispatchDoc, EffectCacheDoc, ProjectSubstores
from wubaiji.domain.timeline import Clip, ClipTiming, TimelineProgram, Track
from wubaiji.infrastructure._godot_vault import vault
from wubaiji.infrastructure.codecs.dmxt_codec import DmxtCodec
from wubaiji.infrastructure.godot_cues import edit_command, revision

pytestmark = pytest.mark.unit


def _document() -> ProjectDocument:
    scene = {
        "scene_id": "rain",
        "name": "雨",
        "mode": "FLASH",
        "duration_s": 0,
        "fixture_ids": ["A"],
        "channel_values": {"pump": 64},
        "params": {"macro_values": {"macro_1": 0}, "opaque": "retain"},
        "effect_program_v3": EffectProgramV3(name="细雨", outputs={"pump": "macro_1"}).to_legacy_dict(),
    }
    cache = EffectCacheDoc(entries=(scene, {"id": "unused"}), extra={"opaque": True})
    dispatch = DispatchDoc(effect_cache=cache, trigger_keys={"F1": "rain"}, extra={"keep": 0})
    tracks = (
        Track("dmx", universes=(2,), clips=(Clip("old", "dmx", timing=ClipTiming(0.5, 2.0)),)),
        Track("audio", kind=TrackKind.AUDIO),
    )
    return ProjectDocument(
        metadata=ProjectMetadata(current_program_id="live", bpm=98.5),
        substores=ProjectSubstores(dispatch_state=dispatch),
        tracks=tracks,
        programs=(TimelineProgram("other", tracks=tracks), TimelineProgram("live", tracks=tracks)),
        fixture_profiles=(FixtureProfile("jet", channels=("pump",)),),
        fixtures=(FixtureInstance("A", def_id="jet", universe=2, preview_physical={"water": {"height_m": 5}}),),
    )


def _payload(doc: ProjectDocument, **fields: Any) -> bytes:
    return msgspec.json.encode({"revision": revision(doc), "markers": doc.markers, "loop": doc.loop, **fields})


def _drop(**changes: Any) -> dict[str, Any]:
    payload = {"id": "rain", "kind": "vault", "duration": 1.0, "live": False, "fade_in": 0}
    return {"track": "dmx", "start": 3.0, "payload": payload, **changes}


@pytest.mark.parametrize("mode", [UiMode.CLASSIC, UiMode.MINIMAL])
def test_scene_drop_brush_and_other_stage_edits_are_one_history_entry(mode: UiMode) -> None:
    with ScenarioHarness(initial_document=_document(), initial_ui_mode=mode, load_builtins=False) as harness:
        ctx = harness.ctx
        doc = ctx.session.document
        patch = {"upsert": [{"id": "rain", "name": "新雨", "channel_values": {"pump": 0}}], "remove": ["unused"]}
        brush = _drop(start=1.0, payload={"kind": "brush", "name": "制作效果", "duration": 0.024, "fixture_ids": ["A"]})
        payload = _payload(
            doc,
            vault=patch,
            strokes=[_drop(), brush],
            edits=[{"track": "dmx", "clip": "old", "start": 6.5, "duration": 2, "rate": 1}],
            fixture_edits=[{"id": "A", "height_m": 0, "nozzle_radius_m": 0}],
            markers=[{"text": "副歌", "t": 2}],
            loop={"start": 1, "end": 8, "enabled": False},
        )
        result = ctx.commands.execute(edit_command(doc, payload))
        assert result.programs[0] is doc.programs[0]
        assert result.tracks is result.programs[1].tracks
        assert result.tracks[1] is doc.tracks[1]
        blank, rain, old = result.tracks[0].clips
        assert (blank.start_time, rain.start_time, old.start_time) == (1, 3, 6.5)
        assert blank.sequential.base_order_fixture_ids == ("A",)
        assert not blank.frames
        assert blank.duration == 0.024
        assert (rain.metadata.scene_id, rain.metadata.label) == ("rain", "新雨")
        assert rain.frames[0].data[0] == 0
        assert rain.active_channels_by_universe == {2: (1,)}
        assert rain.fade.fade_in == 0
        assert not rain.effect.is_preset_clip
        assert rain.effect.effect_program_v3
        assert rain.effect.effect_program_v3.name == "细雨"
        assert result.markers[0].text == "副歌"
        assert result.loop
        assert not result.loop.enabled
        values = result.fixtures[0].preview_physical["real_display_override"]["values"]
        assert values == {"height_m": 0, "nozzle_radius_m": 0}
        cache = result.substores.dispatch_state.effect_cache
        (scene,) = cache.entries
        assert scene["mode"] == "FLASH"
        assert scene["params"]["opaque"] == "retain"
        assert scene["duration_s"] == 0
        assert "trigger_mode" not in scene
        assert "id" not in scene
        assert cache.extra == {"opaque": True}
        restored = ctx.commands.undo()
        assert restored
        assert restored.tracks == doc.tracks
        assert restored.substores == doc.substores
        assert restored.fixtures == doc.fixtures
        assert restored.markers == ()
        assert restored.loop is None
        assert not ctx.commands.can_undo()
        redone = ctx.commands.redo()
        assert redone
        assert redone.tracks == result.tracks
        assert redone.substores == result.substores
        assert not harness.sent_dmx_frames()


def test_complete_vault_and_noop_preserve_legacy_fields_and_default_absence() -> None:
    doc = _document()
    full = vault(doc)
    for fields in ({}, {"vault": full}, {"vault": {"upsert": [], "remove": []}, "strokes": []}):
        same = edit_command(doc, _payload(doc, **fields)).apply(doc)
        assert same.substores is doc.substores
        assert same.tracks is doc.tracks
    full["entries"][0]["name"] = "新雨"
    after = edit_command(doc, _payload(doc, vault=full)).apply(doc)
    original, unused = doc.substores.dispatch_state.effect_cache.entries
    changed, still_unused = after.substores.dispatch_state.effect_cache.entries
    assert changed == {**original, "name": "新雨"}
    assert unused is still_unused
    assert after.metadata.bpm == doc.metadata.bpm


def test_new_scene_is_available_to_same_batch_and_root_track_roundtrips() -> None:
    doc = replace(_document(), programs=(), metadata=ProjectMetadata())
    entry = {"id": "new", "name": "落幕", "channels": [[1, 512, 77]]}
    drop = _drop(payload={**entry, "kind": "vault", "duration": 1.0})
    data = _payload(doc, vault={"upsert": [entry], "remove": []}, strokes=[drop, drop])
    result = edit_command(doc, data).apply(doc)
    old, first, second = result.tracks[0].clips
    assert old is doc.tracks[0].clips[0]
    assert first.id != second.id
    assert first.start_time == second.start_time
    assert first.frames[0].data[-1] == 77
    codec = DmxtCodec()
    restored = codec.decode(codec.encode(result).payload).document
    assert [c.id for c in restored.tracks[0].clips] == [old.id, first.id, second.id]
    assert restored.tracks[0].clips[-1].metadata.scene_id == "new"
    assert vault(restored)["entries"][-1]["name"] == "落幕"


def test_invisible_vault_or_tempo_change_invalidates_pending_edit_even_after_review() -> None:
    doc = _document()
    data = _payload(doc, strokes=[_drop()])
    pending = edit_command(doc, data)
    with pytest.raises(ValueError, match="合并"):
        pending.apply(replace(doc, metadata=replace(doc.metadata, bpm=160)))
    before = vault(doc)
    doc.substores.dispatch_state.effect_cache.entries[0]["params"]["opaque"] = "changed"
    assert vault(doc) == before
    with pytest.raises(ValueError, match="合并"):
        pending.apply(doc)
    with pytest.raises(ValueError, match="合并"):
        edit_command(doc, data)


@pytest.mark.parametrize(
    "invalid",
    [
        {"vault": None},
        {"vault": {"entries": [], "bpm": 0}},
        {"vault": {"upsert": [], "remove": ["rain"]}},
        {"vault": {"upsert": [{"id": "rain", "effect_program_v3": {}}], "remove": []}},
        {"strokes": [_drop(start=-1)]},
        {"strokes": [_drop(start=86399.01)]},
        {"strokes": [_drop(track="audio")]},
        {"strokes": [_drop(track="absent")]},
        {"strokes": [_drop(clip="old")]},
        {"strokes": [_drop(payload={"id": "missing", "duration": 1})]},
        {"strokes": [_drop(payload={"kind": "brush", "id": "rain", "duration": 1})]},
        {"strokes": [_drop(payload={"kind": "brush", "duration": 0.023})]},
        {"strokes": [_drop(payload={"id": "rain", "duration": 1, "effect_program_v3": {}})]},
        {"strokes": [_drop()] * 257},
        {"vault": {"upsert": [], "remove": ["unused"]}, "strokes": [_drop(payload={"id": "unused", "duration": 1})]},
    ],
)
def test_invalid_stage_edits_reject_whole_batch(invalid: dict[str, Any]) -> None:
    with ScenarioHarness(initial_document=_document(), load_builtins=False) as harness:
        doc = harness.ctx.session.document
        payload = _payload(doc, markers=[{"text": "不应留下", "t": 3}], **invalid)
        with pytest.raises(ValueError, match=r"效果|画笔|轨道|片段|\$\.(vault|strokes)"):
            harness.ctx.commands.execute(edit_command(doc, payload))
        assert harness.ctx.session.document is doc
        assert not harness.ctx.commands.can_undo()
        assert not harness.sent_dmx_frames()


def test_small_payload_cannot_expand_into_unbounded_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("wubaiji.infrastructure.godot_cues._MAX_ADDED_FRAMES", 1)
    doc = _document()
    with pytest.raises(ValueError, match="分批"):
        edit_command(doc, _payload(doc, strokes=[_drop(), _drop()]))
    assert len(doc.tracks[0].clips) == 1


def test_repeated_placements_keep_the_full_vault_and_reject_ambiguous_sources() -> None:
    doc = _document()
    dispatch = doc.substores.dispatch_state
    raw = dispatch.effect_cache.entries
    filler = tuple({"id": f"other{i}"} for i in range(8192 - len(raw)))
    cache = replace(dispatch.effect_cache, entries=filler + raw)
    full = replace(doc, substores=replace(doc.substores, dispatch_state=replace(dispatch, effect_cache=cache)))
    body = _payload(full, strokes=[_drop(start=i) for i in range(256)])
    result = edit_command(full, body).apply(full)
    assert result.substores is full.substores
    assert len({clip.id for clip in result.tracks[0].clips}) == 257
    duplicate = replace(dispatch.effect_cache, entries=(*raw, {"id": "rain"}))
    ambiguous = replace(doc, substores=replace(doc.substores, dispatch_state=replace(dispatch, effect_cache=duplicate)))
    with pytest.raises(ValueError, match="效果编号重复"):
        edit_command(ambiguous, _payload(ambiguous, strokes=[_drop()]))
