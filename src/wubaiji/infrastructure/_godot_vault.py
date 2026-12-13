"""Bounded SceneVault projection and pure document edits for the Godot composer.

Project sparse levels plus a compact read-only map for capturing visible controls.
Resolve the full patch only when placing or editing a clip.
"""

from __future__ import annotations

import math
import re
from collections.abc import Collection, Iterator, Mapping
from typing import Any, Final

import msgspec
from msgspec.structs import replace

from wubaiji.application.commands import get_document_tracks
from wubaiji.domain.dmx import DMX_CHANNELS_PER_UNIVERSE, DmxFrame
from wubaiji.domain.effects import VALID_MACRO_KEYS, CurveMapping, EffectProgramV3
from wubaiji.domain.enums import HoldMode, TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipEffectRef, ClipFadeConfig, ClipMetadata, ClipSequentialConfig, ClipTiming

from ._godot_arrangement import END_SECONDS

type _Row = dict[str, Any]
type _Address = tuple[int, int]
_MAX_ROWS: Final = 8192
_MAX_ITEMS: Final = 262_144
_CAPTURE_BYTES: Final = 512 * 1024
_CAPTURE_CODES: Final = frozenset(("dimmer", "pump", "R", "G", "B"))
_PATH: Final = re.compile(r"(?:[A-Za-z]:[\\/]|\\\\|file:/{2}|^/)", re.IGNORECASE)


def _text(value: Any, *, required: bool = False, limit: int = 256) -> str:
    if not isinstance(value, str) or len(value) > limit or _PATH.search(value) or not value.isprintable():
        raise ValueError("效果文本格式无效")
    if required and not value.strip():
        raise ValueError("效果编号不能为空")
    return value


def _number(value: Any, high: float = 1.0, low: float = 0.0) -> float:
    if type(value) not in (int, float) or not low <= value <= high:
        raise ValueError("效果数值超出范围")
    return float(value)


def _integer(value: Any, high: int, low: int = 0) -> int:
    value = _number(value, high, low)
    if not value.is_integer():
        raise ValueError("通道数据应为整数")
    return int(value)


def _rows(values: Any, limit: int) -> list[Any] | tuple[Any, ...]:
    if not isinstance(values, (list, tuple)) or len(values) > limit:
        raise ValueError("效果数据格式或数量无效")
    return values


def _mapping(values: Any, limit: int) -> Mapping[str, Any]:
    if not isinstance(values, Mapping) or len(values) > limit:
        raise ValueError("效果参数格式或数量无效")
    return values


def _envelope(raw: Any, editing: bool) -> _Row:
    curve = _mapping(raw, 8)
    if editing and (
        not curve.keys() <= {"points", "source", "expression", "expression_parameters"}
        or curve.get("source", "manual") != "manual"
        or curve.get("expression", "") != ""
        or curve.get("expression_parameters", {}) != {}
    ):
        raise ValueError("宏包络只支持手动控制点")
    points: list[_Row] = []
    keys = ("x", "y", "c1x", "c1y", "c2x", "c2y")
    for point in _rows(curve.get("points"), 1024):
        row = _mapping(point, 8)
        if editing and any(key not in keys for key in row):
            raise ValueError("宏包络控制点字段无效")
        coordinates = {k: _number(row[k]) for k in keys if row.get(k) is not None}
        if "x" not in coordinates or "y" not in coordinates or (points and coordinates["x"] <= points[-1]["x"]):
            raise ValueError("宏包络控制点无效")
        points.append(coordinates)
    if len(points) < 2:
        raise ValueError("宏包络至少需要两个控制点")
    return {"points": points, "source": "manual", "expression": ""}


def _channels(raw: Any) -> list[list[int]]:
    levels: dict[_Address, int] = {}
    for triple in _rows(raw, _MAX_ITEMS):
        if len(_rows(triple, 3)) != 3:
            raise ValueError("需要通道三元组")
        key = (_integer(triple[0], 65535, 1), _integer(triple[1], DMX_CHANNELS_PER_UNIVERSE, 1))
        levels[key] = max(levels.get(key, 0), _integer(triple[2], 255))
    return [[u, ch, levels[u, ch]] for u, ch in sorted(levels)]


def _scene_id(row: Mapping[str, Any]) -> str:
    return _text(row.get("id") or row.get("scene_id") or "")


def _macros(row: Mapping[str, Any]) -> Mapping[str, Any]:
    params = row.get("params")
    inherited = params.get("macro_values") if isinstance(params, Mapping) else None
    return _mapping(row.get("macro_values", inherited) or {}, len(VALID_MACRO_KEYS))


def _macro_ranges(row: Mapping[str, Any]) -> dict[str, tuple[float, float]]:
    """Effect presets can use physical units. The minimal editor always uses 0..1."""
    program = row.get("effect_program_v3")
    if not isinstance(program, Mapping):
        return {}
    ranges: dict[str, tuple[float, float]] = {}
    for spec in _rows(program.get("macros") or (), len(VALID_MACRO_KEYS)):
        if isinstance(spec, Mapping) and spec.get("key") in VALID_MACRO_KEYS:
            lo = float(spec.get("min", spec.get("min_value", 0)))
            hi = float(spec.get("max", spec.get("max_value", 1)))
            if not math.isfinite(hi - lo) or hi < lo:
                raise ValueError("效果宏范围无效")
            ranges[spec["key"]] = lo, hi
    return ranges


def _normalized_macros(row: Mapping[str, Any], editing: bool) -> dict[str, float]:
    ranges = {} if editing else _macro_ranges(row)
    values: dict[str, float] = {}
    for key, value in _macros(row).items():
        if key not in VALID_MACRO_KEYS:
            raise ValueError("效果宏编号无效")
        lo, hi = ranges.get(key, (0.0, 1.0))
        level = _number(value, hi, lo)
        values[key] = (level - lo) / (hi - lo) if hi > lo else 0.0
    return values


def _validate_fields(row: Mapping[str, Any]) -> None:
    # Reject mistyped empty values before applying legacy defaults. In particular,
    # an invalid fixture selection must never silently become "all fixtures".
    for field in ("name", "category", "trigger_mode", "solo_group", "color", "preset_id"):
        if field in row and not isinstance(row[field], str):
            raise ValueError("效果文本无效")
    for field in ("channel_values", "macro_values", "macro_envelopes"):
        if field in row and not isinstance(row[field], Mapping):
            raise ValueError("效果参数无效")
    for field in ("fixture_ids", "channels"):
        if field in row and not isinstance(row[field], (list, tuple)):
            raise ValueError("效果设备或通道无效")


def _project(row: Mapping[str, Any], *, editing: bool = False) -> _Row:
    if editing:
        _validate_fields(row)
    sid = _scene_id(row)
    mode = _text(row.get("trigger_mode") or row.get("mode") or "latch").strip().lower()
    if mode not in ("flash", "solo", "latch"):
        if editing:
            raise ValueError("效果触发方式无效")
        mode = "latch"
    color = row.get("color") or ""
    if not isinstance(color, str) or not re.fullmatch(r"(?:#?[a-fA-F0-9]{6}(?:[a-fA-F0-9]{2})?)?", color):
        if editing:
            raise ValueError("效果颜色无效")
        color = ""
    targets = _rows(row.get("fixture_ids") or (), _MAX_ROWS)
    levels = _mapping(row.get("channel_values") or {}, DMX_CHANNELS_PER_UNIVERSE)
    curves = _mapping(row.get("macro_envelopes") or {}, len(VALID_MACRO_KEYS))
    if any(k not in VALID_MACRO_KEYS for k in curves):
        raise ValueError("效果宏编号无效")
    return {
        "id": sid,
        "name": _text(row.get("name") or sid),
        "category": _text(row.get("category") or "场景"),
        "trigger_mode": mode,
        "solo_group": _text(row.get("solo_group") or "default"),
        "color": "#" + color.removeprefix("#") if color else "",
        "preset_id": _text(row.get("preset_id") or ""),
        "fixture_ids": list(dict.fromkeys(_text(fid, required=True) for fid in targets)),
        "channel_values": {_text(key, required=True, limit=64): _integer(value, 255) for key, value in levels.items()},
        "channels": _channels(row.get("channels") or ()),
        "duration_s": _number(row.get("duration_s", 4.0), END_SECONDS),
        "macro_values": _normalized_macros(row, editing),
        "macro_envelopes": {key: _envelope(value, editing) for key, value in curves.items()},
    }


def _cost(row: _Row) -> int:
    curves = row.get("macro_envelopes") or {}
    points = sum(len(curve["points"]) for curve in curves.values())
    return points + sum(len(row.get(k) or ()) for k in ("fixture_ids", "channel_values", "channels"))


def _offsets(channels: tuple[str, ...], wanted: Collection[str]) -> dict[str, int]:
    """ChannelDef.offset is the zero-based position in the profile's channel tuple."""
    return {code: offset for offset, code in enumerate(channels) if code in wanted}


def _capture_patch(document: ProjectDocument) -> _Row:
    """Share only the five visible controls. A missing or oversized map never blocks stage export."""
    if not document.fixtures or max(len(document.fixtures), len(document.fixture_profiles)) > _MAX_ROWS:
        return {}
    profiles = {p.id: p for p in document.fixture_profiles}
    layouts: list[dict[str, int]] = []
    indices: dict[tuple[tuple[str, int], ...], int] = {}
    by_profile: dict[str, int] = {}
    fixtures: list[list[Any]] = []
    for fixture in document.fixtures:
        profile = profiles.get(fixture.def_id)
        if profile is None or not 1 <= fixture.universe <= 63999:
            continue
        if not 0 <= fixture.start_channel - 1 <= DMX_CHANNELS_PER_UNIVERSE - profile.effective_channel_count():
            continue
        if profile.id not in by_profile:
            offsets = _offsets(profile.channels, _CAPTURE_CODES)
            key = tuple(offsets.items())
            if offsets and key not in indices:
                indices[key] = len(layouts)
                layouts.append(offsets)
            by_profile[profile.id] = indices.get(key, -1)
        index = by_profile[profile.id]
        if index >= 0:
            try:
                fid = _text(fixture.id, required=True)
            except ValueError:
                return {}
            fixtures.append([fid, fixture.universe, fixture.start_channel, index])
    patch = {"profiles": layouts, "fixtures": fixtures}
    return patch if fixtures and len(msgspec.json.encode(patch)) <= _CAPTURE_BYTES else {}


def _matches_capture(document: ProjectDocument, echo: Any) -> bool:
    expected = _capture_patch(document)
    if not expected or echo != expected:
        return False
    # Godot can serialize integral offsets as floats. Python equality also accepts
    # true/false for 1/0, which do not represent valid addresses on the wire.
    return all(type(v) in (int, float) for offsets in echo["profiles"] for v in offsets.values()) and all(
        type(v) in (int, float) for fixture in echo["fixtures"] for v in fixture[1:]
    )


def vault(document: ProjectDocument) -> _Row:
    """Project the same ordered scene identities and BPM as the minimal desktop timeline."""
    entries: list[_Row] = []
    seen: set[str] = set()
    budget = _MAX_ITEMS
    for raw in _rows(document.substores.dispatch_state.effect_cache.entries, _MAX_ROWS):
        if not isinstance(raw, Mapping) or not (sid := _scene_id(raw)) or sid in seen:
            continue
        seen.add(sid)
        row = _project(raw)
        budget -= _cost(row)
        if budget < 0:
            raise ValueError("效果存储台超出容量，请拆分工程")
        entries.append(row)
    bpm = document.metadata.bpm
    result: _Row = {"entries": entries, "bpm": float(bpm) if math.isfinite(bpm) and bpm > 0 else 120.0}
    if seen and (protected := _referenced_ids(document, seen, document.substores.dispatch_state.effect_cache.entries)):
        result["protected_ids"] = sorted(protected)
    if capture := _capture_patch(document):
        result["capture"] = capture
    return result


def _addresses(document: ProjectDocument, targets: list[str], values: dict[str, int]) -> Iterator[tuple[_Address, str]]:
    """Yield addresses on the selected fixtures only. A stale selection never expands to all."""
    wanted = set(targets)
    offsets: dict[str, dict[str, int]] = {}
    profiles = {p.id: p for p in document.fixture_profiles}
    for fixture in document.fixtures:
        if (wanted and fixture.id not in wanted) or fixture.def_id not in profiles:
            continue
        if fixture.def_id not in offsets:
            offsets[fixture.def_id] = _offsets(profiles[fixture.def_id].channels, values)
        for code, offset in offsets[fixture.def_id].items():
            addr = fixture.start_channel + offset
            if 1 <= addr <= DMX_CHANNELS_PER_UNIVERSE and 1 <= fixture.universe <= 65535:
                yield (fixture.universe, addr), code


def _edited(
    document: ProjectDocument, old: _Row | None, incoming: Mapping[str, Any], *, placing: bool = False
) -> tuple[_Row, _Row]:
    """Return both the normalized game data and the structurally shared cache entry."""
    before = _project(old) if old is not None else {}
    row = _project({**before, **incoming}, editing=True)
    # A stroke sent with a cache edit still contains the original capture.
    # Use the freshly reconciled per-device levels as the base of that stroke.
    if placing and before.get("channels") and row["channels"] != before["channels"]:
        row["channels"] = [triple.copy() for triple in before["channels"]]
    # A captured control is a maximum across fixtures. Its explicit per-device
    # values are authoritative until that particular control is actually edited.
    if before and row["channels"] and row["channels"] == before["channels"]:
        changed = {k: v for k, v in row["channel_values"].items() if before["channel_values"].get(k) != v}
        if changed:
            sparse = {(triple[0], triple[1]): triple for triple in row["channels"]}
            for address, code in _addresses(document, row["fixture_ids"], changed):
                if address in sparse:
                    sparse[address][2] = changed[code]
    if old is None:
        return row, row
    delta = {k: v for k, v in row.items() if v != before[k]}
    if "macro_values" in delta:
        values = dict(delta["macro_values"])
        for key, (lo, hi) in _macro_ranges(old).items():
            if key in values:
                values[key] = lo + values[key] * (hi - lo)
        delta["macro_values"] = values
        params = old.get("params")
        if isinstance(params, dict) and "macro_values" in params:
            delta["params"] = {**params, "macro_values": values}
            if "macro_values" not in old:
                del delta["macro_values"]
    return row, ({**old, **delta} if delta else old)


def _collect_refs(raw: Any, candidates: set[str], found: set[str]) -> None:
    if isinstance(raw, Mapping):
        found.update(candidates.intersection(raw))
        for value in raw.values():
            _collect_refs(value, candidates, found)
    elif isinstance(raw, (list, tuple)):
        for value in raw:
            _collect_refs(value, candidates, found)
    elif isinstance(raw, str) and raw in candidates:
        found.add(raw)


def _referenced_ids(document: ProjectDocument, candidates: set[str], kept: Collection[_Row]) -> set[str]:
    """Only expose protected identities, without trigger bindings or inactive programmes."""
    dispatch = document.substores.dispatch_state
    found: set[str] = set()
    _collect_refs((dispatch.trigger_keys, dispatch.scene_grid, dispatch.effect_cache.active_ids), candidates, found)
    for row in kept:
        if isinstance(row, Mapping):
            _collect_refs(row.get("source_scene_ids"), candidates, found)
    for group in (document.tracks, *(p.tracks for p in document.programs)):
        if found == candidates:
            break
        for track in group:
            for clip in track.clips:
                if clip.metadata.scene_id in candidates:
                    found.add(clip.metadata.scene_id)
    return found


def _edit_plan(payload: Mapping[str, Any], original: dict[str, _Row]) -> dict[str, Mapping[str, Any] | None]:
    """None denotes an untouched row. Python dictionaries retain both original and insertion order."""
    keys = _mapping(payload, 3).keys()
    plan: dict[str, Mapping[str, Any] | None] = {}
    removed: set[str] = set()
    if keys == {"upsert", "remove"}:
        for raw in _rows(payload["remove"], _MAX_ROWS):
            sid = _text(raw, required=True)
            if sid not in original or sid in removed:
                raise ValueError("删除的效果编号不存在或重复")
            removed.add(sid)
        plan = dict.fromkeys(original)
        for sid in removed:
            del plan[sid]
        updates = payload["upsert"]
    elif keys == {"entries"} or keys == {"entries", "bpm"}:
        updates = payload["entries"]
    else:
        raise ValueError("效果存储台修改字段无效")
    columns = _project({}).keys()
    for raw in _rows(updates, _MAX_ROWS):
        incoming = _mapping(raw, len(columns))
        if not incoming.keys() <= columns:
            raise ValueError("效果字段无效")
        sid = _text(incoming.get("id"), required=True)
        if sid in removed or plan.get(sid) is not None:
            raise ValueError("效果编号重复或同时被删除")
        plan[sid] = incoming
    if len(plan) > _MAX_ROWS:
        raise ValueError("效果存储台最多支持 8192 个效果")
    return plan


def update_vault(document: ProjectDocument, payload: Mapping[str, Any]) -> ProjectDocument:
    """Merge a full snapshot or an ordered upsert/remove patch into a revision-checked document."""
    _mapping(payload, 4)
    if "protected_ids" in payload:
        rows = document.substores.dispatch_state.effect_cache.entries
        protected = _referenced_ids(document, {_scene_id(row) for row in rows}, rows)
        if "entries" not in payload or payload["protected_ids"] != sorted(protected):
            raise ValueError("效果引用列表为只读")
        payload = {k: v for k, v in payload.items() if k != "protected_ids"}
    if "capture" in payload:
        if "entries" not in payload or not _matches_capture(document, payload["capture"]):
            raise ValueError("效果捕获设备映射为只读，且须与当前工程一致")
        # Ignore this read-only echo entirely. Only the document patch can resolve addresses.
        payload = {k: v for k, v in payload.items() if k != "capture"}
    dispatch = document.substores.dispatch_state
    cache = dispatch.effect_cache
    original = {_scene_id(row): row for row in _rows(cache.entries, _MAX_ROWS)}
    if len(original) != len(cache.entries) or "" in original:
        raise ValueError("工程中的效果编号缺失或重复，无法无损合并")
    entries: list[_Row] = []
    plan = _edit_plan(payload, original)
    budget = _MAX_ITEMS
    for sid, incoming in plan.items():
        if incoming is None:
            edited = original[sid]
        else:
            _, edited = _edited(document, original.get(sid), incoming)
        budget -= _cost(edited)
        if budget < 0:
            raise ValueError("效果存储台超出容量，请拆分工程")
        entries.append(edited)
    removed = original.keys() - plan.keys()
    if removed and _referenced_ids(document, removed, entries):
        raise ValueError("效果仍被调度台或片段引用")
    if tuple(entries) == cache.entries:
        return document
    updated = replace(dispatch, effect_cache=replace(cache, entries=tuple(entries)))
    return replace(document, substores=replace(document.substores, dispatch_state=updated))


def _frames(document: ProjectDocument, row: _Row) -> tuple[tuple[DmxFrame, ...], dict[int, tuple[int, ...]]]:
    values = row["channel_values"]
    by_universe: dict[int, dict[int, int]] = {}
    remaining = _MAX_ITEMS
    if values:
        for (universe, channel), code in _addresses(document, row["fixture_ids"], values):
            levels = by_universe.setdefault(universe, {})
            if channel not in levels:
                remaining -= 1
                if remaining < 0:
                    raise ValueError("效果通道展开后超出容量，请缩小设备范围")
            levels[channel] = max(levels.get(channel, 0), values[code])
    for universe, channel, level in row["channels"]:
        levels = by_universe.setdefault(universe, {})
        remaining -= channel not in levels
        levels[channel] = level
    if remaining < 0 or len(by_universe) > _MAX_ROWS:
        raise ValueError("效果通道展开后超出容量，请缩小设备范围")
    frames: list[DmxFrame] = []
    active: dict[int, tuple[int, ...]] = {}
    for universe in sorted(by_universe):
        data = bytearray(DMX_CHANNELS_PER_UNIVERSE)
        for channel, level in by_universe[universe].items():
            data[channel - 1] = level
        active[universe] = tuple(sorted(by_universe[universe]))
        frames.append(DmxFrame(universe, 0.0, bytes(data)))
    return tuple(frames), active


def build_vault_clip(
    document: ProjectDocument,
    payload: Mapping[str, Any],
    *,
    track_id: str,
    clip_id: str,
    start_time_s: float,
) -> Clip:
    """Build one immutable clip from a flat vault drop or a freehand stroke, in seconds."""
    track = next((t for t in get_document_tracks(document) if t.id == track_id), None)
    if track is None or track.kind != TrackKind.DMX or track.is_folder or track.is_audio_mod:
        raise ValueError("请将效果放在当前节目的 DMX 轨道")
    _text(clip_id, required=True)
    sid = _scene_id(payload)
    kind = payload.get("kind", "vault")
    if kind not in ("vault", "brush") or (kind == "vault" and not sid):
        raise ValueError("效果投放类型或编号无效")
    blank = kind == "brush" and not sid
    old = (
        next((e for e in document.substores.dispatch_state.effect_cache.entries if _scene_id(e) == sid), None)
        if sid
        else None
    )
    row, source = _edited(document, old, payload, placing=True)
    duration = payload.get("duration", row["duration_s"])
    if type(duration) not in (int, float) or not (
        start_time_s >= 0 and 0.024 <= duration <= END_SECONDS - start_time_s
    ):
        raise ValueError("效果片段开始时间或时长无效")
    timing = ClipTiming(start_time=start_time_s, duration=float(duration), source_duration=float(duration))
    order = ClipSequentialConfig(base_order_fixture_ids=tuple(row["fixture_ids"]))
    if blank:
        return Clip(
            clip_id,
            track.id,
            clip_universes=track.universes or (1,),
            timing=timing,
            sequential=order,
            effect=ClipEffectRef(preset_name="制作效果"),
            metadata=ClipMetadata(label="制作效果"),
        )
    hold = HoldMode(payload.get("hold_mode", "none"))
    live = payload.get("live", True)
    if not isinstance(live, bool):
        raise ValueError("效果实时模式无效")
    fade_in = min(duration / 2, _number(payload.get("fade_in", 0.3), 120))
    fade_out = min(duration / 2, _number(payload.get("fade_out", 0.3), 120)) if hold == HoldMode.NONE else 0.0
    frames, active = _frames(document, row)
    # Rebind a trusted project program by scene identity. Never accept code from a drag payload.
    program = source.get("effect_program_v3")
    return Clip(
        clip_id,
        track.id,
        frames,
        tuple(active) or track.universes or (1,),
        active,
        timing=replace(timing, hold_mode=hold, hold_last_frame=hold != HoldMode.NONE),
        fade=ClipFadeConfig(fade_in=fade_in, fade_out=fade_out),
        sequential=order,
        effect=ClipEffectRef(
            preset_name=row["preset_id"] or row["name"],
            is_preset_clip=live,
            effect_program_v3=EffectProgramV3.from_legacy_dict(program) if isinstance(program, dict) else None,
            macro_values=dict(_macros(source)),
            macro_envelopes={
                key: CurveMapping.from_legacy_dict(value) for key, value in row["macro_envelopes"].items()
            },
        ),
        metadata=ClipMetadata(label=row["name"], scene_id=sid),
    )
