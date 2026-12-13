"""Reconcile one explicit timeline edit with the current editor session."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Annotated, Any, Final

import msgspec

from wubaiji.application.commands import (
    CompositeCommand,
    SetLoopRegionCommand,
    SetMarkersCommand,
    TransformDocumentCommand,
    get_document_tracks,
    with_document_tracks,
)
from wubaiji.domain.fixtures import FixtureInstance
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, LoopRegion, TimelineMarker

from ._godot_arrangement import _MAX_CLIPS, END_SECONDS, ClipEdit, Identifier, retime, timing_identity
from ._godot_layout import LayoutEdit, move_layout
from ._godot_vault import _project, _scene_id, build_vault_clip, update_vault
from .godot_inbox import _inbox

_MAX_BYTES: Final = 2 * 1024 * 1024
_MAX_STROKES: Final = 256
_MAX_ADDED_FRAMES: Final = 8192
_MAX_ADDED_CHANNELS: Final = 262_144
_PLACEMENT_FIELDS: Final = frozenset(_project({})) | {"kind", "duration", "fade_in", "fade_out", "hold_mode", "live"}


class FixtureEdit(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    id: Identifier
    height_m: float | msgspec.UnsetType = msgspec.UNSET
    nozzle_radius_m: float | msgspec.UnsetType = msgspec.UNSET

    def __post_init__(self) -> None:
        if not self.id.strip() or (self.height_m is msgspec.UNSET and self.nozzle_radius_m is msgspec.UNSET):
            raise ValueError("喷口高度或半径无效")
        for value, limit in ((self.height_m, 250), (self.nozzle_radius_m, 0.5)):
            if not isinstance(value, msgspec.UnsetType) and not (type(value) in (int, float) and 0 <= value <= limit):
                raise ValueError("喷口高度或半径无效")


class Stroke(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    """One VaultModel.stroke result. Only the workbench chooses new clip IDs."""

    track: Identifier
    start: float
    payload: dict[str, Any]

    def __post_init__(self) -> None:
        if not self.track.strip() or not 0 <= self.start < END_SECONDS:
            raise ValueError("画笔轨道或起点无效")
        if not self.payload.keys() <= _PLACEMENT_FIELDS or "duration" not in self.payload:
            raise ValueError("画笔片段字段无效")
        if self.payload.get("kind") == "brush" and not self.payload.keys() <= {
            "kind",
            "name",
            "duration",
            "fixture_ids",
        }:
            raise ValueError("空白画笔只能指定设备与时长")


class CueEdit(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    revision: str
    markers: tuple[TimelineMarker, ...]
    loop: LoopRegion | None
    edits: Annotated[tuple[ClipEdit, ...], msgspec.Meta(max_length=4096)] = ()
    fixture_edits: Annotated[tuple[FixtureEdit, ...], msgspec.Meta(max_length=8192)] = ()
    layout_edits: Annotated[tuple[LayoutEdit, ...], msgspec.Meta(max_length=8192)] = ()
    vault: dict[str, Any] | msgspec.UnsetType = msgspec.UNSET
    strokes: Annotated[tuple[Stroke, ...], msgspec.Meta(max_length=_MAX_STROKES)] = ()


def revision(doc: ProjectDocument) -> str:
    """Reject conflicting timeline changes without depending on a local absolute path."""
    imported = doc.substores.engine3d_state.extra.get("depence_kinematics")
    source_water = (
        {key: data["water"] for key, data in imported.items() if isinstance(data, dict) and "water" in data}
        if isinstance(imported, dict)
        else {}
    )
    identity = (
        doc.metadata.name,
        doc.metadata.created_at,
        doc.metadata.current_program_id,
        doc.revision,
        doc.fixture_profiles,
        source_water,
        tuple((f.id, f.def_id, f.universe, f.start_channel, f.preview_physical) for f in doc.fixtures),
        tuple((f.pos_x, f.pos_y, f.pos_z, f.world_x, f.world_z) for f in doc.fixtures),
        doc.substores.engine3d_state.owned_positions,
        doc.markers,
        doc.loop,
        timing_identity(doc),
        # The stage sees a projection, but a drop can reuse the original program
        # and a deletion can invalidate triggers. Fingerprint the opaque source too.
        doc.metadata.bpm,
        doc.substores.dispatch_state,
        tuple((tr.universes, tr.is_folder, tr.is_audio_mod) for tr in get_document_tracks(doc)),
    )
    return hashlib.sha256(msgspec.json.encode(identity, order="deterministic")).hexdigest()


def _with_display(fixture: FixtureInstance, change: FixtureEdit) -> FixtureInstance:
    physical = fixture.preview_physical
    override = physical.get("real_display_override", {})
    if not isinstance(override, dict) or not isinstance(values := override.get("values", {}), dict):
        raise ValueError("设备已有显示覆盖格式无效，无法保留原参数")
    # An inferred radius must stay inferred when only the height was edited.
    merged = dict(values)
    if change.height_m is not msgspec.UNSET:
        merged["height_m"] = change.height_m
    if change.nozzle_radius_m is not msgspec.UNSET:
        merged["nozzle_radius_m"] = change.nozzle_radius_m
    return msgspec.structs.replace(
        fixture, preview_physical={**physical, "real_display_override": {**override, "values": merged}}
    )


def _stroke_sources(doc: ProjectDocument, strokes: tuple[Stroke, ...]) -> ProjectDocument:
    """Limit the clip builder's lookup to referenced scenes without copying source rows."""
    wanted = {_scene_id(s.payload) for s in strokes if s.payload.get("kind") != "brush"}
    if not wanted:
        return doc
    dispatch = doc.substores.dispatch_state
    cache = dispatch.effect_cache
    rows = {}
    for entry in cache.entries:
        if (key := _scene_id(entry)) in wanted:
            if key in rows:
                raise ValueError("投放的效果编号重复")
            rows[key] = entry
    if rows.keys() != wanted:
        raise ValueError("投放的效果不存在")
    # This temporary lookup view must never replace the authoritative dispatch state.
    lookup = msgspec.structs.replace(cache, entries=tuple(rows.values()))
    source = msgspec.structs.replace(dispatch, effect_cache=lookup)
    return msgspec.structs.replace(doc, substores=msgspec.structs.replace(doc.substores, dispatch_state=source))


def _paint(doc: ProjectDocument, edit: CueEdit) -> ProjectDocument:
    active = doc.active_program()
    if doc.programs and (active is None or sum(p.id == active.id for p in doc.programs) != 1):
        raise ValueError("当前节目编号无效或重复")
    tracks = get_document_tracks(doc)
    if len({tr.id for tr in tracks}) != len(tracks):
        raise ValueError("时间线轨道编号重复")
    if sum(len(tr.clips) for tr in tracks) + len(edit.strokes) > _MAX_CLIPS:
        raise ValueError("画笔投放后片段过多，请拆分节目")
    existing = {clip.id for tr in tracks for clip in tr.clips}
    sources = _stroke_sources(doc, edit.strokes)
    additions: dict[str, list[Clip]] = {}
    remaining_frames, remaining_channels = _MAX_ADDED_FRAMES, _MAX_ADDED_CHANNELS
    for index, stroke in enumerate(edit.strokes):
        # Stable across the command bus recheck, distinct even for identical simultaneous drops.
        clip_id = f"stage_{edit.revision[:32]}_{index}"
        if clip_id in existing:
            raise ValueError("新增片段编号与工程重复")
        clip = build_vault_clip(
            sources, stroke.payload, track_id=stroke.track, clip_id=clip_id, start_time_s=stroke.start
        )
        # A tiny placement can reference a large saved scene. Limit the expanded batch too.
        remaining_frames -= len(clip.frames)
        remaining_channels -= sum(map(len, clip.active_channels_by_universe.values()))
        if remaining_frames < 0 or remaining_channels < 0:
            raise ValueError("画笔片段展开后超过容量，请分批投放")
        additions.setdefault(stroke.track, []).append(clip)
    updated = []
    for track in tracks:
        if extra := additions.get(track.id):
            clips = sorted((*track.clips, *extra), key=lambda clip: (clip.start_time, clip.id))
            updated.append(msgspec.structs.replace(track, clips=tuple(clips)))
        else:
            updated.append(track)
    return with_document_tracks(doc, updated)


def _prepare(doc: ProjectDocument, edit: CueEdit) -> ProjectDocument:
    if edit.revision != revision(doc):
        raise ValueError("工程或时间线已经改变，无法合并舞台修改")
    result = retime(doc, edit.edits)
    if not isinstance(edit.vault, msgspec.UnsetType):
        # BPM is read-only. The compact upsert/remove form never carries it.
        if "bpm" in edit.vault:
            bpm = doc.metadata.bpm
            expected = bpm if math.isfinite(bpm) and bpm > 0 else 120.0
            if type(edit.vault["bpm"]) not in (int, float) or edit.vault["bpm"] != expected:
                raise ValueError("效果存储台节拍与工程不一致")
        result = update_vault(result, edit.vault)
    if edit.strokes:
        result = _paint(result, edit)
    if not edit.fixture_edits and not edit.layout_edits:
        return result
    # Resolve exactly the same nozzle set as export, including disabled emitters,
    # supply-only pumps, profile defaults and imported kinematics.
    from .godot_stage import _rig

    rig = _rig(doc)
    if edit.layout_edits:
        result = move_layout(result, edit.layout_edits, rig)
    if not edit.fixture_edits:
        return result
    updates = {change.id: change for change in edit.fixture_edits}
    if len(updates) != len(edit.fixture_edits) or len({f.id for f in doc.fixtures}) != len(doc.fixtures):
        raise ValueError("喷口修改或设备编号重复")
    if not updates.keys() <= {row["id"] for row in rig.fixtures}:
        raise ValueError("修改目标不是当前舞台喷口")
    fixtures = tuple(_with_display(f, updates[f.id]) if f.id in updates else f for f in result.fixtures)
    return msgspec.structs.replace(result, fixtures=fixtures)


def edit_command(doc: ProjectDocument, payload: bytes) -> CompositeCommand:
    if len(payload) > _MAX_BYTES:
        raise ValueError("舞台修改超过 2 MiB")
    edit = msgspec.json.decode(payload, type=CueEdit)
    if len(edit.markers) > 10000 or any(
        not 0 <= m.t <= END_SECONDS or len(m.text) > 1024 or len(m.color) > 80 for m in edit.markers
    ):
        raise ValueError("时间线标记无效")
    loop = edit.loop
    if loop and not (0 <= loop.start < loop.end <= END_SECONDS):
        raise ValueError("时间线循环区间无效")
    prepared = _prepare(doc, edit)
    extended = edit.vault is not msgspec.UNSET or bool(edit.strokes or edit.layout_edits)

    def apply_stage(current: ProjectDocument) -> ProjectDocument:
        # Recheck under CommandBus.execute's lock if the session changed during validation.
        if current is not doc:
            return _prepare(current, edit)
        # A frozen document may still contain in-place changes to nested
        # override dictionaries between preview validation and execution.
        if (extended or edit.fixture_edits) and revision(current) != edit.revision:
            raise ValueError("工程内容已经改变，无法合并舞台修改")
        return prepared

    return CompositeCommand(
        (TransformDocumentCommand(apply_stage), SetMarkersCommand(edit.markers), SetLoopRegionCommand(loop)),
        label="编辑舞台编排与设备预览" if edit.edits or edit.fixture_edits or extended else "编辑舞台标记与循环",
    )


def receive_cues(ctx: Any, ticket: str) -> None:
    """Apply one local, bounded cue edit to the undo stack. Never save or control outputs."""
    if not re.fullmatch("[a-f0-9]{32}", ticket):
        raise ValueError("时间线改动编号无效")
    path = _inbox() / f"{ticket}.cues"
    if path.is_symlink() or not path.is_file():
        raise ValueError("找不到时间线改动")
    with path.open("rb") as stream:
        payload = stream.read(_MAX_BYTES + 1)
    command = edit_command(ctx.session.document, payload)
    ctx.commands.execute(command)
    path.unlink(missing_ok=True)
