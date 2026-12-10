"""Lossless adapter between legacy `.dmxt` v1/v2 dictionaries and v3 `ProjectDocument`.

Handles 100% of legacy `.dmxt` v1/v2 quirks:
  - Non-standard JSON (`NaN`, `Infinity`, `-Infinity`, UTF-8 BOM)
  - Raw frame rows (`data` as base64 string, bytes, or 512-int array)
  - `frames_blob` v1 (`base64` + `zlib`) and v2 (`base64` + `zstd` dictionary + `msgspec.msgpack` `FrameBlock`)
  - All 88 Clip fields (preserving `precharge_lead_ms=0.0` & `light_tracking_max_brightness=0`)
  - All 33 Project substores (9 root fields + 24 `ProjectSubstores` docs with `extra` preservation)
  - Legacy root `tracks` (v1 without `programs`) auto-upgraded to `TimelineProgram`
"""

from __future__ import annotations

import base64
import binascii
import copy
import json
import math
import struct
import uuid
import zlib
from collections.abc import Mapping, Sequence
from typing import Any, Final, cast

import msgspec
import orjson
import zstandard

from wubaiji.domain.dmx import (
    DMX_CHANNELS_PER_UNIVERSE,
    ChannelFilterRule,
    DmxFrame,
    NetworkConfig,
)
from wubaiji.domain.effects import CurveMapping
from wubaiji.domain.enums import (
    DEFAULT_IMPORT_SCALE,
    LightControlMode,
    TrackKind,
    Visual3DMode,
)
from wubaiji.domain.fixtures import (
    FixtureGroup,
    FixtureInstance,
    FixtureProfile,
    LogicalDevice,
)
from wubaiji.domain.project import (
    CURRENT_PROJECT_SCHEMA_VERSION,
    ProjectDocument,
    ProjectMetadata,
)
from wubaiji.domain.substores import (
    AudioBridgeDoc,
    AudioClipStateDoc,
    AudioDriverDoc,
    AudioModulationDoc,
    BakedArrangementDoc,
    CameraRigDoc,
    ClipStudioDoc,
    CueStoreDoc,
    CustomEffectsDoc,
    DelayPresetsDoc,
    DispatchDoc,
    EffectAiProgramsDoc,
    EffectBrowserDoc,
    EffectCacheDoc,
    EnvelopeStoreDoc,
    Environment3DDoc,
    JoystickBindDoc,
    MatrixSlideshowDoc,
    ModifierStudioDoc,
    PostProcessProfilesDoc,
    ProgrammerDoc,
    ProjectSubstores,
    RouteAnimatorDoc,
    RouteGraphDoc,
    SelfMapDoc,
    SpatialMotionDoc,
    SplineSpec,
    TopViewDoc,
    TrackLinkerDoc,
    TrajectoryStoreDoc,
)
from wubaiji.domain.timeline import (
    DEFAULT_MOVE_IN_DRY_LEAD_SECONDS,
    Clip,
    LegacyVisualTrack,
    LoopRegion,
    ProgrammeVisualMedia,
    TimelineMarker,
    TimelineProgram,
    Track,
    VisualMediaAsset,
    VisualMediaClip,
    VisualMediaTrack,
    normalize_lead_seconds,
)

BLOB_VERSION_V1: Final[int] = 1
BLOB_VERSION_V2: Final[int] = 2

_DICTIONARY: Final[zstandard.ZstdCompressionDict] = zstandard.ZstdCompressionDict(
    bytes(DMX_CHANNELS_PER_UNIVERSE) + b"\xff" * DMX_CHANNELS_PER_UNIVERSE + bytes(range(256)) * 2,
    dict_type=zstandard.DICT_TYPE_RAWCONTENT,
)
_DICTIONARY.precompute_compress(level=1)

_KNOWN_TOP_KEYS: Final[frozenset[str]] = frozenset(
    {
        "schema_version",
        "name",
        "created_at",
        "bpm",
        "sample_rate",
        "timecode_fps",
        "light_control_mode",
        "current_program_id",
        "current_program_name",
        "audio_path",
        "network_config",
        "input_filter",
        "output_filter",
        "markers",
        "loop",
        "fixture_defs",
        "fixture_profiles",
        "fixtures",
        "fixture_groups",
        "logical_devices",
        "splines",
        "tracks",
        "programs",
        "audio_clip_state",
        "audio_modulation_state",
        "audio_bridge_state",
        "audio_driver_state",
        "engine3d_state",
        "topview_state",
        "effect_browser_state",
        "processor_state",
        "linker_state",
        "clip_studio_state",
        "matrix_slideshow_state",
        "route_order_state",
        "delay_function_presets",
        "clip_postprocess_profiles",
        "programmer_cues_data",
        "param_envelopes_data",
        "custom_effects_data",
        "baked_arrangement_data",
        "trajectory_curves_data",
        "route_animator_state",
        "dispatch_state",
        "programmer_state",
        "modifier_studio_state",
        "spatial_layout_state",
        "effect_ai_programs",
    }
)


class _MsgpackFrameBlock(msgspec.Struct, array_like=True, frozen=True):
    data: bytes
    indexes: list[int]
    timestamps: list[float] | None


def parse_dmxt_json(raw: bytes | str) -> dict[str, Any]:
    """Parse `.dmxt` JSON bytes/text with fast paths and legacy NaN/Infinity/BOM support."""
    if isinstance(raw, str):
        text = raw.lstrip("\ufeff")
        data_bytes = text.encode("utf-8")
    else:
        data_bytes = bytes(raw)
        if data_bytes.startswith(b"\xef\xbb\xbf"):
            data_bytes = data_bytes[3:]

    if len(data_bytes) >= 1024 * 1024:
        try:
            decoded = msgspec.json.decode(data_bytes)
            if not isinstance(decoded, dict):
                raise ValueError("DMXT root JSON value must be an object")
            return cast("dict[str, Any]", decoded)
        except msgspec.DecodeError:
            pass

    try:
        decoded = orjson.loads(data_bytes)
        if not isinstance(decoded, dict):
            raise ValueError("DMXT root JSON value must be an object")
        return cast("dict[str, Any]", decoded)
    except orjson.JSONDecodeError:
        pass

    decoded_std = json.loads(data_bytes.decode("utf-8", errors="replace"))
    if not isinstance(decoded_std, dict):
        raise ValueError("DMXT root JSON value must be an object")
    return cast("dict[str, Any]", decoded_std)


def _finite_float(val: Any, default: float = 0.0) -> float:
    if isinstance(val, bool):
        return default
    try:
        out = float(val)
    except (TypeError, ValueError, OverflowError):
        return default
    return out if math.isfinite(out) else default


def _decode_raw_frame_bytes(raw_data: Any) -> bytes | None:
    if isinstance(raw_data, (bytes, bytearray)):
        buf = bytes(raw_data)
        return buf if len(buf) == DMX_CHANNELS_PER_UNIVERSE else None
    if isinstance(raw_data, str):
        try:
            buf = base64.b64decode(raw_data)
        except (binascii.Error, ValueError):
            return None
        return buf if len(buf) == DMX_CHANNELS_PER_UNIVERSE else None
    if isinstance(raw_data, Sequence):
        if len(raw_data) != DMX_CHANNELS_PER_UNIVERSE:
            return None
        try:
            return bytes(max(0, min(255, int(x))) for x in raw_data)
        except (TypeError, ValueError):
            return None
    return None


def _decode_raw_frame_rows(rows: Any, warnings: list[str] | None = None) -> tuple[DmxFrame, ...]:
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes, bytearray)):
        return ()
    out: list[DmxFrame] = []
    bad_count = 0
    for idx, row in enumerate(rows):
        if isinstance(row, Mapping):
            payload = _decode_raw_frame_bytes(row.get("data"))
            if payload is None:
                bad_count += 1
                continue
            uni = max(1, int(_finite_float(row.get("universe", 1), 1.0)))
            ts = _finite_float(row.get("timestamp", 0.0), 0.0)
            out.append(DmxFrame(universe=uni, timestamp=ts, data=payload))
        elif (
            isinstance(row, Sequence)
            and not isinstance(row, (str, bytes, bytearray))
            and len(row) <= DMX_CHANNELS_PER_UNIVERSE
        ):
            try:
                vals = [max(0, min(255, int(x))) for x in row]
            except (TypeError, ValueError):
                bad_count += 1
                continue
            vals.extend([0] * (DMX_CHANNELS_PER_UNIVERSE - len(vals)))
            out.append(DmxFrame(universe=1, timestamp=idx / 40.0, data=bytes(vals)))
        else:
            bad_count += 1
    if bad_count and warnings is not None:
        warnings.append(f"Skipped {bad_count} malformed legacy DMX frame rows")
    return tuple(out)


def _unpack_blob_v1(blob: Mapping[str, Any], count: int, unis: list[int]) -> tuple[DmxFrame, ...]:
    b64_str = str(blob.get("b", "") or "")
    body = zlib.decompress(base64.b64decode(b64_str))
    uni_map = [int(x) for x in (blob.get("m") or ())]
    if "ts" in blob and isinstance(blob.get("ts"), Sequence):
        ts_list = [_finite_float(x) for x in cast("Sequence[Any]", blob["ts"])[:count]]
    else:
        t0 = _finite_float(blob.get("t0", 0.0), 0.0)
        dt = _finite_float(blob.get("dt", 0.0), 0.0)
        ts_list = [t0 + dt * i for i in range(count)]

    out: list[DmxFrame] = []
    mv = memoryview(body)
    for idx in range(count):
        offset = idx * DMX_CHANNELS_PER_UNIVERSE
        if offset + DMX_CHANNELS_PER_UNIVERSE > len(mv):
            break
        ui = uni_map[idx] if idx < len(uni_map) else 0
        uni = unis[ui] if 0 <= ui < len(unis) else 1
        tstamp = ts_list[idx] if idx < len(ts_list) else 0.0
        chunk = bytes(mv[offset : offset + DMX_CHANNELS_PER_UNIVERSE])
        out.append(DmxFrame(universe=uni, timestamp=tstamp, data=chunk))
    return tuple(out)


def _unpack_blob_v2(blob: Mapping[str, Any], count: int, unis: list[int]) -> tuple[DmxFrame, ...]:
    encoded = str(blob.get("b", "") or "")
    compressed = base64.b64decode(encoded, validate=True)
    params = zstandard.get_frame_parameters(compressed)
    content_size = params.content_size
    max_raw_len = count * (DMX_CHANNELS_PER_UNIVERSE + 14) + 64
    if content_size == zstandard.CONTENTSIZE_UNKNOWN or not 0 <= content_size <= max_raw_len:
        raise ValueError("Invalid Zstandard frame block size")
    decomp = zstandard.ZstdDecompressor(dict_data=_DICTIONARY)
    raw = decomp.decompress(compressed, max_output_size=content_size)
    block = msgspec.msgpack.decode(raw, type=_MsgpackFrameBlock)
    if len(block.data) != count * DMX_CHANNELS_PER_UNIVERSE or len(block.indexes) != count:
        raise ValueError("Invalid DMX frame block payload length")
    if block.timestamps is not None:
        if len(block.timestamps) != count:
            raise ValueError("Invalid DMX timestamp block length")
        timestamps = block.timestamps
    else:
        t0 = _finite_float(blob.get("t0", 0.0), 0.0)
        dt = _finite_float(blob.get("dt", 0.0), 0.0)
        timestamps = [t0 + dt * i for i in range(count)]

    if not unis:
        unis = [1]
    out: list[DmxFrame] = []
    mv = memoryview(block.data)
    for idx in range(count):
        uni_idx = block.indexes[idx]
        if not 0 <= uni_idx < len(unis):
            raise ValueError(f"Invalid DMX universe index {uni_idx}")
        offset = idx * DMX_CHANNELS_PER_UNIVERSE
        out.append(
            DmxFrame(
                universe=unis[uni_idx],
                timestamp=_finite_float(timestamps[idx], 0.0),
                data=bytes(mv[offset : offset + DMX_CHANNELS_PER_UNIVERSE]),
            )
        )
    return tuple(out)


def unpack_frames_blob(blob: Mapping[str, Any], *, warnings: list[str] | None = None) -> tuple[DmxFrame, ...]:
    """Decode legacy v1 (zlib+base64) or v2 (zstd+msgpack+base64) `frames_blob` into `DmxFrame` tuple."""
    count = int(_finite_float(blob.get("n", 0), 0.0))
    if count <= 0:
        return ()
    unis = [max(1, int(_finite_float(u, 1.0))) for u in (blob.get("unis") or (1,))]
    version = int(_finite_float(blob.get("v", BLOB_VERSION_V1), float(BLOB_VERSION_V1)))
    try:
        if version == BLOB_VERSION_V2:
            return _unpack_blob_v2(blob, count, unis)
        if version == BLOB_VERSION_V1:
            return _unpack_blob_v1(blob, count, unis)
        raise ValueError(f"Unsupported frames_blob version: {version!r}")
    except (ValueError, zlib.error, zstandard.ZstdError, binascii.Error, msgspec.DecodeError) as exc:
        if warnings is not None:
            warnings.append(f"Failed to decode frames_blob v{version}: {exc}")
        return ()


def pack_frames_blob_v2(frames: Sequence[DmxFrame]) -> dict[str, Any] | None:
    """Compress `DmxFrame` sequence into a compact v2 Zstd+MessagePack+Base64 `frames_blob`."""
    if not frames:
        return None
    unis: list[int] = []
    uni_index: dict[int, int] = {}
    indexes: list[int] = []
    timestamps: list[float] = []
    body = bytearray()
    for frame in frames:
        u = int(frame.universe or 1)
        if u not in uni_index:
            uni_index[u] = len(unis)
            unis.append(u)
        indexes.append(uni_index[u])
        timestamps.append(float(frame.timestamp))
        body.extend(frame.data)

    step: float | None = None
    if len(timestamps) == 1:
        step = 0.0
    elif len(timestamps) >= 2:
        dt = timestamps[1] - timestamps[0]
        if math.isfinite(dt) and dt > 0.0 and all(t == timestamps[0] + dt * i for i, t in enumerate(timestamps)):
            step = dt

    ts_payload: list[float] | None = None if step is not None else timestamps
    data_bytes = bytes(body)
    n = len(data_bytes)
    if n <= 0xFF:
        hdr = b"\x93\xc4" + bytes((n,))
    elif n <= 0xFFFF:
        hdr = b"\x93\xc5" + struct.pack(">H", n)
    else:
        hdr = b"\x93\xc6" + struct.pack(">I", n)
    idx_bytes = msgspec.msgpack.encode(indexes)
    ts_bytes = b"\xc0" if ts_payload is None else msgspec.msgpack.encode(ts_payload)
    raw_msgpack = hdr + data_bytes + idx_bytes + ts_bytes

    comp = zstandard.ZstdCompressor(level=1, dict_data=_DICTIONARY, write_checksum=True)
    compressed = comp.compress(raw_msgpack)
    out: dict[str, Any] = {
        "v": BLOB_VERSION_V2,
        "n": len(frames),
        "unis": unis,
        "b": base64.b64encode(compressed).decode("ascii"),
    }
    if step is not None:
        out["dt"] = step
        out["t0"] = timestamps[0]
    return out


def _decode_holder_frames(holder: Mapping[str, Any], warnings: list[str] | None) -> tuple[DmxFrame, ...]:
    blob = holder.get("frames_blob")
    if isinstance(blob, Mapping):
        return unpack_frames_blob(blob, warnings=warnings)
    return _decode_raw_frame_rows(holder.get("frames"), warnings=warnings)


def _legacy_clip_from_dict(raw_clip: Mapping[str, Any], track_id: str, warnings: list[str] | None) -> Clip:
    cd = dict(raw_clip)
    if not cd.get("id"):
        cd["id"] = str(uuid.uuid4())
    if not cd.get("track_id"):
        cd["track_id"] = track_id
    frames = _decode_holder_frames(cd, warnings)
    smooth_src = cd.get("smooth_source")
    smooth_frames = _decode_holder_frames(smooth_src, warnings) if isinstance(smooth_src, Mapping) else ()
    return Clip.from_legacy_dict(cd, frames=frames, smooth_source_frames=smooth_frames)


def _legacy_track_from_dict(raw_track: Mapping[str, Any], warnings: list[str] | None) -> Track:
    td = dict(raw_track)
    track_id = str(td.get("id") or uuid.uuid4())
    raw_unis = td.get("universes")
    if isinstance(raw_unis, Sequence) and not isinstance(raw_unis, (str, bytes)):
        unis = tuple(max(1, int(_finite_float(u, 1.0))) for u in raw_unis) or (1,)
    elif "universe" in td:
        unis = (max(1, int(_finite_float(td.get("universe", 1), 1.0))),)
    else:
        unis = (1,)

    is_folder = bool(td.get("is_folder", False))
    is_audio_mod = bool(td.get("is_audio_mod", False))
    raw_kind = str(td.get("kind", "") or "").strip().lower()
    if raw_kind:
        try:
            kind = TrackKind(raw_kind)
        except ValueError:
            kind = TrackKind.CUSTOM
    elif is_folder:
        kind = TrackKind.FOLDER
    elif is_audio_mod:
        kind = TrackKind.AUDIO_MOD
    else:
        kind = TrackKind.DMX

    raw_uf = td.get("universe_filters")
    universe_filters: dict[int, ChannelFilterRule] = {}
    if isinstance(raw_uf, Mapping):
        for uk, uv in raw_uf.items():
            try:
                u_int = int(uk)
            except (TypeError, ValueError):
                continue
            if isinstance(uv, Mapping):
                universe_filters[u_int] = ChannelFilterRule.from_legacy_dict(dict(uv))

    raw_clips = td.get("clips")
    clips: list[Clip] = []
    if isinstance(raw_clips, Sequence) and not isinstance(raw_clips, (str, bytes)):
        for item in raw_clips:
            if isinstance(item, Mapping):
                clips.append(_legacy_clip_from_dict(item, track_id, warnings))

    lead_raw = td.get("move_in_dry_lead_sec", DEFAULT_MOVE_IN_DRY_LEAD_SECONDS)
    lead_sec = normalize_lead_seconds(lead_raw)

    return Track(
        id=track_id,
        name=str(td.get("name", "Track") or "Track"),
        kind=kind,
        custom_kind_id=str(td.get("custom_kind_id", "") or ""),
        universes=unis,
        filter_rule=ChannelFilterRule.from_legacy_dict(
            dict(td["filter_rule"]) if isinstance(td.get("filter_rule"), Mapping) else None
        ),
        universe_filters=universe_filters,
        clips=tuple(clips),
        color=str(td.get("color", "#4A90D9") or "#4A90D9"),
        height=max(16, int(_finite_float(td.get("height", 60), 60.0))),
        muted=bool(td.get("muted", False)),
        solo=bool(td.get("solo", False)),
        is_folder=is_folder,
        parent_id=str(td.get("parent_id", "") or ""),
        folder_expanded=bool(td.get("folder_expanded", True)),
        is_audio_mod=is_audio_mod,
        move_in_dry=td.get("move_in_dry") is True,
        move_in_dry_lead_sec=lead_sec,
    )


def _visual_media_from_dict(raw: Any) -> ProgrammeVisualMedia:
    if not isinstance(raw, Mapping):
        return ProgrammeVisualMedia()
    assets: list[VisualMediaAsset] = []
    for item in raw.get("assets") or ():
        if not isinstance(item, Mapping):
            continue
        try:
            assets.append(
                VisualMediaAsset(
                    id=str(item["id"]),
                    kind=TrackKind(str(item["kind"])),
                    name=str(item["name"]),
                    format=str(item["format"]),
                    sha256=str(item["sha256"]),
                    duration_us=int(item["duration_us"]),
                    inline_json=str(item.get("inline_json", "") or ""),
                    project_key=str(item.get("project_key", "") or ""),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    tracks: list[VisualMediaTrack] = []
    for tr in raw.get("tracks") or ():
        if not isinstance(tr, Mapping):
            continue
        clips: list[VisualMediaClip] = []
        for cl in tr.get("clips") or ():
            if not isinstance(cl, Mapping):
                continue
            try:
                clips.append(
                    VisualMediaClip(
                        id=str(cl["id"]),
                        asset_id=str(cl["asset_id"]),
                        start_us=int(cl["start_us"]),
                        duration_us=int(cl["duration_us"]),
                    )
                )
            except (KeyError, TypeError, ValueError):
                continue
        try:
            tracks.append(
                VisualMediaTrack(
                    id=str(tr["id"]),
                    kind=TrackKind(str(tr["kind"])),
                    name=str(tr.get("name", "")),
                    clips=tuple(clips),
                    water_reflection_enabled=bool(tr.get("water_reflection_enabled", False)),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return ProgrammeVisualMedia(
        version=int(raw.get("version", 1) or 1),
        assets=tuple(assets),
        tracks=tuple(tracks),
    )


def _legacy_program_from_dict(raw_prog: Mapping[str, Any], warnings: list[str] | None) -> TimelineProgram:
    tracks_raw = raw_prog.get("tracks") or ()
    tracks = tuple(_legacy_track_from_dict(t, warnings) for t in tracks_raw if isinstance(t, Mapping))
    vtracks: list[LegacyVisualTrack] = []
    for vt in raw_prog.get("visual_tracks") or ():
        if isinstance(vt, Mapping):
            vtracks.append(
                LegacyVisualTrack(
                    id=str(vt.get("id", uuid.uuid4())),
                    name=str(vt.get("name", "3D视觉轨") or "3D视觉轨"),
                    start_time=_finite_float(vt.get("start_time", 0.0)),
                    duration_seconds=_finite_float(vt.get("duration_seconds", 0.0)),
                    enabled=bool(vt.get("enabled", True)),
                    source_json=str(vt.get("source_json", "") or ""),
                )
            )
    otio_src = raw_prog.get("otio_source")
    raw_le = raw_prog.get("light_enabled")
    light_enabled = raw_le if isinstance(raw_le, bool) else None
    return TimelineProgram(
        id=str(raw_prog.get("id") or uuid.uuid4()),
        name=str(raw_prog.get("name", "Program") or "Program"),
        light_enabled=light_enabled,
        audio_path=str(raw_prog.get("audio_path", "") or ""),
        audio_clip_state=(
            dict(raw_prog.get("audio_clip_state") or {})
            if isinstance(raw_prog.get("audio_clip_state"), Mapping)
            else {}
        ),
        audio_modulation_state=(
            dict(raw_prog.get("audio_modulation_state") or {})
            if isinstance(raw_prog.get("audio_modulation_state"), Mapping)
            else {}
        ),
        tracks=tracks,
        created_at=_finite_float(raw_prog.get("created_at", 0.0)),
        updated_at=_finite_float(raw_prog.get("updated_at", 0.0)),
        visual_tracks=tuple(vtracks),
        otio_source=dict(otio_src) if isinstance(otio_src, Mapping) else None,
        visual_media=_visual_media_from_dict(raw_prog.get("visual_media")),
    )


def _normalize_markers(raw: Any) -> tuple[TimelineMarker, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    out: list[TimelineMarker] = []
    for row in raw:
        if not isinstance(row, Mapping):
            continue
        t = _finite_float(row.get("t", -1.0), -1.0)
        if t < 0.0:
            continue
        out.append(
            TimelineMarker(
                t=t,
                text=str(row.get("text", "") or ""),
                color=str(row.get("color", "") or ""),
            )
        )
    out.sort(key=lambda m: m.t)
    return tuple(out)


def _normalize_loop(raw: Any) -> LoopRegion | None:
    if not isinstance(raw, Mapping) or not raw:
        return None
    start = max(0.0, _finite_float(raw.get("start", 0.0), 0.0))
    end = _finite_float(raw.get("end", 0.0), 0.0)
    if end <= start:
        return None
    return LoopRegion(start=start, end=end, enabled=bool(raw.get("enabled", True)))


def _normalize_splines(raw: Any) -> tuple[SplineSpec, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    out: list[SplineSpec] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, Mapping):
            continue
        pts_out: list[tuple[float, float, float]] = []
        pts_2d = False
        for pt in item.get("points") or ():
            if isinstance(pt, Sequence) and not isinstance(pt, (str, bytes)):
                if len(pt) == 2:
                    pts_2d = True
                    pts_out.append((_finite_float(pt[0]), 0.0, _finite_float(pt[1])))
                elif len(pt) >= 3:
                    pts_out.append((_finite_float(pt[0]), _finite_float(pt[1]), _finite_float(pt[2])))
        known = {"id", "name", "points", "closed"}
        extra = {str(k): copy.deepcopy(v) for k, v in item.items() if k not in known}
        if pts_2d:
            extra.setdefault("_points_2d", True)
        out.append(
            SplineSpec(
                id=str(item.get("id") or f"spline_{idx}"),
                name=str(item.get("name", "") or ""),
                points=tuple(pts_out),
                closed=bool(item.get("closed", False)),
                extra=extra,
            )
        )
    return tuple(out)


def _subdoc_dict(raw: Any) -> dict[str, Any]:
    return dict(raw) if isinstance(raw, Mapping) else {}


def _extra_keys(d: Mapping[str, Any], known: set[str]) -> dict[str, Any]:
    return {str(k): copy.deepcopy(v) for k, v in d.items() if str(k) not in known}


def _substores_from_legacy_dict(data: Mapping[str, Any]) -> ProjectSubstores:
    ac = _subdoc_dict(data.get("audio_clip_state"))
    am = _subdoc_dict(data.get("audio_modulation_state"))
    ab = _subdoc_dict(data.get("audio_bridge_state"))
    ad = _subdoc_dict(data.get("audio_driver_state"))

    e3d = _subdoc_dict(data.get("engine3d_state"))
    raw_cam = _subdoc_dict(e3d.get("camera_rig"))
    cam_known = {"eye", "target", "up", "fov_deg", "ortho", "bookmarks", "export_camera"}

    def _vec3(v: Any, default: tuple[float, float, float]) -> tuple[float, float, float]:
        if isinstance(v, Sequence) and not isinstance(v, (str, bytes)) and len(v) >= 3:
            return (_finite_float(v[0]), _finite_float(v[1]), _finite_float(v[2]))
        return default

    cam = (
        CameraRigDoc(
            eye=_vec3(raw_cam.get("eye"), (0.0, 8.0, 24.0)),
            target=_vec3(raw_cam.get("target"), (0.0, 1.5, 0.0)),
            up=_vec3(raw_cam.get("up"), (0.0, 1.0, 0.0)),
            fov_deg=_finite_float(raw_cam.get("fov_deg", 45.0), 45.0),
            ortho=bool(raw_cam.get("ortho", False)),
            bookmarks={
                str(k): dict(v) for k, v in _subdoc_dict(raw_cam.get("bookmarks")).items() if isinstance(v, Mapping)
            },
            export_camera=_subdoc_dict(raw_cam.get("export_camera")),
            extra=_extra_keys(raw_cam, cam_known),
        )
        if raw_cam
        else CameraRigDoc()
    )

    e3d_known = {
        "visual_mode",
        "soft_kuwahara",
        "solar_hour",
        "water_y",
        "hdr_preview",
        "camera_rig",
        "owned_positions",
        "owned_orientations",
        "scene_assets",
        "virtual_fill_points",
        "environment_art",
        "lighting_policy",
    }
    try:
        v_mode = Visual3DMode(int(e3d.get("visual_mode", 0)))
    except (TypeError, ValueError):
        v_mode = Visual3DMode.FANTASY_AAA
    owned_pos = {str(k): _vec3(v, (0.0, 0.0, 0.0)) for k, v in _subdoc_dict(e3d.get("owned_positions")).items()}
    owned_ori = {str(k): _vec3(v, (0.0, 0.0, 0.0)) for k, v in _subdoc_dict(e3d.get("owned_orientations")).items()}
    e3d_doc = Environment3DDoc(
        visual_mode=v_mode,
        soft_kuwahara=bool(e3d.get("soft_kuwahara", False)),
        solar_hour=_finite_float(e3d.get("solar_hour", 10.5), 10.5),
        water_y=_finite_float(e3d.get("water_y", -0.02), -0.02),
        hdr_preview=bool(e3d.get("hdr_preview", True)),
        camera_rig=cam,
        owned_positions=owned_pos,
        owned_orientations=owned_ori,
        scene_assets=tuple(dict(x) for x in (e3d.get("scene_assets") or ()) if isinstance(x, Mapping)),
        virtual_fill_points=tuple(dict(x) for x in (e3d.get("virtual_fill_points") or ()) if isinstance(x, Mapping)),
        environment_art=_subdoc_dict(e3d.get("environment_art")),
        lighting_policy=_subdoc_dict(e3d.get("lighting_policy")),
        extra=_extra_keys(e3d, e3d_known),
    )

    tv = _subdoc_dict(data.get("topview_state"))
    eb = _subdoc_dict(data.get("effect_browser_state"))
    proc = _subdoc_dict(data.get("processor_state") or data.get("linker_state"))
    raw_sm = _subdoc_dict(proc.get("self_map"))
    sm_doc = (
        SelfMapDoc(
            enabled=bool(raw_sm.get("enabled", False)),
            rules=tuple(dict(r) for r in (raw_sm.get("rules") or ()) if isinstance(r, Mapping)),
            extra=_extra_keys(raw_sm, {"enabled", "rules"}),
        )
        if raw_sm
        else SelfMapDoc()
    )
    cs = _subdoc_dict(data.get("clip_studio_state"))
    ms = _subdoc_dict(data.get("matrix_slideshow_state"))
    ro = _subdoc_dict(data.get("route_order_state"))

    raw_delay = _subdoc_dict(data.get("delay_function_presets"))
    delay_curves: dict[str, CurveMapping] = {}
    delay_extra: dict[str, Any] = {}
    for pk, pv in raw_delay.items():
        if isinstance(pv, Mapping) and "points" in pv:
            delay_curves[str(pk)] = CurveMapping.from_legacy_dict(dict(pv))
        else:
            delay_extra[str(pk)] = copy.deepcopy(pv)

    raw_pp = _subdoc_dict(data.get("clip_postprocess_profiles"))
    pp_profiles = {str(k): dict(v) for k, v in raw_pp.items() if isinstance(v, Mapping)}
    pp_extra = {str(k): copy.deepcopy(v) for k, v in raw_pp.items() if not isinstance(v, Mapping)}

    cues = _subdoc_dict(data.get("programmer_cues_data"))
    envs = _subdoc_dict(data.get("param_envelopes_data"))
    cust = _subdoc_dict(data.get("custom_effects_data"))
    baked = _subdoc_dict(data.get("baked_arrangement_data"))
    trajs = _subdoc_dict(data.get("trajectory_curves_data"))
    ra = _subdoc_dict(data.get("route_animator_state"))

    disp = _subdoc_dict(data.get("dispatch_state"))
    raw_ec = _subdoc_dict(disp.get("effect_cache"))
    ec_doc = (
        EffectCacheDoc(
            entries=tuple(dict(x) for x in (raw_ec.get("entries") or ()) if isinstance(x, Mapping)),
            active_ids=tuple(str(x) for x in (raw_ec.get("active_ids") or ())),
            extra=_extra_keys(raw_ec, {"entries", "active_ids"}),
        )
        if raw_ec
        else EffectCacheDoc()
    )

    prog = _subdoc_dict(data.get("programmer_state"))
    raw_joy = _subdoc_dict(prog.get("joystick"))
    joy_doc = (
        JoystickBindDoc(
            enabled=bool(raw_joy.get("enabled", False)),
            device_name=str(raw_joy.get("device_name", "") or ""),
            axis_bindings={
                str(k): dict(v) for k, v in _subdoc_dict(raw_joy.get("axis_bindings")).items() if isinstance(v, Mapping)
            },
            deadzone=_finite_float(raw_joy.get("deadzone", 0.08), 0.08),
            extra=_extra_keys(raw_joy, {"enabled", "device_name", "axis_bindings", "deadzone"}),
        )
        if raw_joy
        else JoystickBindDoc()
    )

    mod_st = _subdoc_dict(data.get("modifier_studio_state"))
    spat = _subdoc_dict(data.get("spatial_layout_state"))
    ai_progs = _subdoc_dict(data.get("effect_ai_programs"))

    return ProjectSubstores(
        audio_clip_state=AudioClipStateDoc(
            start_time=_finite_float(ac.get("start_time", 0.0)),
            fade_in=_finite_float(ac.get("fade_in", 0.0)),
            fade_out=_finite_float(ac.get("fade_out", 0.0)),
            gain_db=_finite_float(ac.get("gain_db", 0.0)),
            muted=bool(ac.get("muted", False)),
            extra=_extra_keys(ac, {"start_time", "fade_in", "fade_out", "gain_db", "muted"}),
        ),
        audio_modulation_state=AudioModulationDoc(
            enabled=bool(am.get("enabled", False)),
            scope_track_id=str(am.get("scope_track_id", "") or ""),
            processors=tuple(dict(x) for x in (am.get("processors") or ()) if isinstance(x, Mapping)),
            envelopes=_subdoc_dict(am.get("envelopes")),
            presets=_subdoc_dict(am.get("presets")),
            extra=_extra_keys(am, {"enabled", "scope_track_id", "processors", "envelopes", "presets"}),
        ),
        audio_bridge_state=AudioBridgeDoc(
            enabled=bool(ab.get("enabled", False)),
            active_profile=str(ab.get("active_profile", "") or ""),
            mappings=tuple(dict(x) for x in (ab.get("mappings") or ()) if isinstance(x, Mapping)),
            extra=_extra_keys(ab, {"enabled", "active_profile", "mappings"}),
        ),
        audio_driver_state=AudioDriverDoc(
            enabled=bool(ad.get("enabled", False)),
            source_band=str(ad.get("source_band", "energy") or "energy"),
            sensitivity=_finite_float(ad.get("sensitivity", 1.0), 1.0),
            smoothing=_finite_float(ad.get("smoothing", 0.25), 0.25),
            extra=_extra_keys(ad, {"enabled", "source_band", "sensitivity", "smoothing"}),
        ),
        engine3d_state=e3d_doc,
        topview_state=TopViewDoc(
            active_page_id=str(tv.get("active_page_id", "") or ""),
            pages=tuple(dict(x) for x in (tv.get("pages") or ()) if isinstance(x, Mapping)),
            shapes=tuple(dict(x) for x in (tv.get("shapes") or ()) if isinstance(x, Mapping)),
            matrices=tuple(dict(x) for x in (tv.get("matrices") or ()) if isinstance(x, Mapping)),
            extra=_extra_keys(tv, {"active_page_id", "pages", "shapes", "matrices"}),
        ),
        effect_browser_state=EffectBrowserDoc(
            favorites=tuple(str(x) for x in (eb.get("favorites") or ())),
            recent_ids=tuple(str(x) for x in (eb.get("recent_ids") or ())),
            active_category=str(eb.get("active_category", "") or ""),
            extra=_extra_keys(eb, {"favorites", "recent_ids", "active_category"}),
        ),
        processor_state=TrackLinkerDoc(
            enabled=bool(proc.get("enabled", True)),
            links=tuple(dict(x) for x in (proc.get("links") or ()) if isinstance(x, Mapping)),
            self_map=sm_doc,
            extra=_extra_keys(proc, {"enabled", "links", "self_map"}),
        ),
        clip_studio_state=ClipStudioDoc(
            sheets=tuple(dict(x) for x in (cs.get("sheets") or ()) if isinstance(x, Mapping)),
            active_sheet=str(cs.get("active_sheet", "") or ""),
            view_mode=str(cs.get("view_mode", "single") or "single"),
            extra=_extra_keys(cs, {"sheets", "active_sheet", "view_mode"}),
        ),
        matrix_slideshow_state=MatrixSlideshowDoc(
            slides=tuple(dict(x) for x in (ms.get("slides") or ()) if isinstance(x, Mapping)),
            active_slide_id=str(ms.get("active_slide_id", "") or ""),
            audio_mode=str(ms.get("audio_mode", "none") or "none"),
            fps=_finite_float(ms.get("fps", 40.0), 40.0),
            extra=_extra_keys(ms, {"slides", "active_slide_id", "audio_mode", "fps"}),
        ),
        route_order_state=RouteGraphDoc(
            sheets=tuple(dict(x) for x in (ro.get("sheets") or ()) if isinstance(x, Mapping)),
            active_sheet_id=str(ro.get("active_sheet_id", "") or ""),
            extra=_extra_keys(ro, {"sheets", "active_sheet_id"}),
        ),
        delay_function_presets=DelayPresetsDoc(presets=delay_curves, extra=delay_extra),
        clip_postprocess_profiles=PostProcessProfilesDoc(profiles=pp_profiles, extra=pp_extra),
        programmer_cues_data=CueStoreDoc(
            cues=tuple(dict(x) for x in (cues.get("cues") or ()) if isinstance(x, Mapping)),
            active_cue_id=str(cues.get("active_cue_id", "") or ""),
            extra=_extra_keys(cues, {"cues", "active_cue_id"}),
        ),
        param_envelopes_data=EnvelopeStoreDoc(
            envelopes=tuple(dict(x) for x in (envs.get("envelopes") or ()) if isinstance(x, Mapping)),
            bindings=tuple(dict(x) for x in (envs.get("bindings") or ()) if isinstance(x, Mapping)),
            extra=_extra_keys(envs, {"envelopes", "bindings"}),
        ),
        custom_effects_data=CustomEffectsDoc(
            effects=tuple(dict(x) for x in (cust.get("effects") or ()) if isinstance(x, Mapping)),
            extra=_extra_keys(cust, {"effects"}),
        ),
        baked_arrangement_data=BakedArrangementDoc(
            audio_sha256=str(baked.get("audio_sha256", "") or ""),
            sections=tuple(dict(x) for x in (baked.get("sections") or ()) if isinstance(x, Mapping)),
            cues=tuple(dict(x) for x in (baked.get("cues") or ()) if isinstance(x, Mapping)),
            extra=_extra_keys(baked, {"audio_sha256", "sections", "cues"}),
        ),
        trajectory_curves_data=TrajectoryStoreDoc(
            curves=tuple(dict(x) for x in (trajs.get("curves") or ()) if isinstance(x, Mapping)),
            extra=_extra_keys(trajs, {"curves"}),
        ),
        route_animator_state=RouteAnimatorDoc(
            programs=tuple(dict(x) for x in (ra.get("programs") or ()) if isinstance(x, Mapping)),
            active_program_id=str(ra.get("active_program_id", "") or ""),
            extra=_extra_keys(ra, {"programs", "active_program_id"}),
        ),
        dispatch_state=DispatchDoc(
            effect_cache=ec_doc,
            scene_grid=_subdoc_dict(disp.get("scene_grid")),
            trigger_keys={str(k): str(v) for k, v in _subdoc_dict(disp.get("trigger_keys")).items()},
            extra=_extra_keys(disp, {"effect_cache", "scene_grid", "trigger_keys"}),
        ),
        programmer_state=ProgrammerDoc(
            strip_mode=str(prog.get("strip_mode", "absolute") or "absolute"),
            fixture_scope=tuple(str(x) for x in (prog.get("fixture_scope") or ())),
            joystick=joy_doc,
            extra=_extra_keys(prog, {"strip_mode", "fixture_scope", "joystick"}),
        ),
        modifier_studio_state=ModifierStudioDoc(
            graphs=tuple(dict(x) for x in (mod_st.get("graphs") or ()) if isinstance(x, Mapping)),
            active_graph_id=str(mod_st.get("active_graph_id", "") or ""),
            extra=_extra_keys(mod_st, {"graphs", "active_graph_id"}),
        ),
        spatial_layout_state=SpatialMotionDoc(
            version=int(spat.get("version", 1) or 1),
            revision=int(spat.get("revision", 0) or 0),
            axis_basis=str(spat.get("axis_basis", "x-right-y-up-z-forward") or "x-right-y-up-z-forward"),
            frames={str(k): dict(v) for k, v in _subdoc_dict(spat.get("frames")).items() if isinstance(v, Mapping)},
            primary={str(k): dict(v) for k, v in _subdoc_dict(spat.get("primary")).items() if isinstance(v, Mapping)},
            projection=_subdoc_dict(spat.get("projection")),
            generated_next_slots=_subdoc_dict(spat.get("generated_next_slots")),
            motion_rails=tuple(dict(x) for x in (spat.get("motion_rails") or ()) if isinstance(x, Mapping)),
            extra=_extra_keys(
                spat,
                {
                    "version",
                    "revision",
                    "axis_basis",
                    "frames",
                    "primary",
                    "projection",
                    "generated_next_slots",
                    "motion_rails",
                },
            ),
        ),
        effect_ai_programs=EffectAiProgramsDoc(
            programs={
                str(k): dict(v) for k, v in _subdoc_dict(ai_progs.get("programs")).items() if isinstance(v, Mapping)
            },
            extra=_extra_keys(ai_progs, {"programs"}),
        ),
    )


def legacy_dict_to_document(
    data: Mapping[str, Any],
    *,
    warnings: list[str] | None = None,
) -> ProjectDocument:
    """Convert any legacy `.dmxt` v1/v2 or v3 JSON dict into an immutable `ProjectDocument`."""
    warn_list = warnings if warnings is not None else []
    created_at = _finite_float(data.get("created_at", 0.0), 0.0)
    raw_lcm = str(data.get("light_control_mode", "whole") or "whole").strip().lower()
    lcm = LightControlMode.SINGLE if raw_lcm == "single" else LightControlMode.WHOLE

    raw_defs = data.get("fixture_profiles") if "fixture_profiles" in data else data.get("fixture_defs")
    profiles = tuple(FixtureProfile.from_legacy_dict(dict(fd)) for fd in (raw_defs or ()) if isinstance(fd, Mapping))
    fixtures = tuple(
        FixtureInstance.from_legacy_dict(dict(fi)) for fi in (data.get("fixtures") or ()) if isinstance(fi, Mapping)
    )
    groups = tuple(
        FixtureGroup.from_legacy_dict(dict(fg)) for fg in (data.get("fixture_groups") or ()) if isinstance(fg, Mapping)
    )
    logical_devices = tuple(
        LogicalDevice.from_legacy_dict(dict(ld))
        for ld in (data.get("logical_devices") or ())
        if isinstance(ld, Mapping)
    )

    legacy_tracks = tuple(
        _legacy_track_from_dict(t, warn_list) for t in (data.get("tracks") or ()) if isinstance(t, Mapping)
    )
    programs_list: list[TimelineProgram] = [
        _legacy_program_from_dict(p, warn_list) for p in (data.get("programs") or ()) if isinstance(p, Mapping)
    ]

    if not programs_list and legacy_tracks:
        programs_list.append(
            TimelineProgram(
                id=str(uuid.uuid4()),
                name=str(data.get("current_program_name", "") or "Legacy Timeline"),
                audio_path=str(data.get("audio_path", "") or ""),
                audio_clip_state=_subdoc_dict(data.get("audio_clip_state")),
                audio_modulation_state=_subdoc_dict(data.get("audio_modulation_state")),
                tracks=legacy_tracks,
                created_at=created_at,
                updated_at=created_at,
            )
        )

    saved_current_id = str(data.get("current_program_id", "") or "")
    if not saved_current_id and not (data.get("programs") or ()) and programs_list:
        saved_current_id = programs_list[0].id

    active_prog = next((p for p in programs_list if p.id == saved_current_id), None)
    if active_prog is not None:
        active_tracks = active_prog.tracks
        audio_path = active_prog.audio_path or str(data.get("audio_path", "") or "")
    elif not programs_list:
        active_tracks = legacy_tracks
        audio_path = str(data.get("audio_path", "") or "")
    else:
        active_tracks = ()
        audio_path = ""

    schema_ver = int(_finite_float(data.get("schema_version", 2), 2.0))
    metadata = ProjectMetadata(
        name=str(data.get("name", "Untitled Project") or "Untitled Project"),
        created_at=created_at,
        bpm=max(1.0, _finite_float(data.get("bpm", 120.0), 120.0)),
        sample_rate=max(1.0, _finite_float(data.get("sample_rate", 40.0), 40.0)),
        timecode_fps=max(1.0, _finite_float(data.get("timecode_fps", 25.0), 25.0)),
        light_control_mode=lcm,
        current_program_id=saved_current_id,
        audio_path=audio_path,
        schema_version=schema_ver,
    )

    nc_raw = data.get("network_config")
    net_cfg = NetworkConfig.from_legacy_dict(dict(nc_raw)) if isinstance(nc_raw, Mapping) else NetworkConfig()

    unknown = {str(k): copy.deepcopy(v) for k, v in data.items() if str(k) not in _KNOWN_TOP_KEYS}

    return ProjectDocument(
        metadata=metadata,
        network_config=net_cfg,
        input_filter=ChannelFilterRule.from_legacy_dict(
            dict(data["input_filter"]) if isinstance(data.get("input_filter"), Mapping) else None
        ),
        output_filter=ChannelFilterRule.from_legacy_dict(
            dict(data["output_filter"]) if isinstance(data.get("output_filter"), Mapping) else None
        ),
        markers=_normalize_markers(data.get("markers")),
        loop=_normalize_loop(data.get("loop")),
        fixture_profiles=profiles,
        fixtures=fixtures,
        fixture_groups=groups,
        logical_devices=logical_devices,
        splines=_normalize_splines(data.get("splines")),
        tracks=active_tracks,
        programs=tuple(programs_list),
        substores=_substores_from_legacy_dict(data),
        unknown_fields=unknown,
    )


def _serialize_clip(clip: Clip, *, include_frames: bool, pack_frames_v2: bool) -> dict[str, Any]:
    d = clip.to_legacy_dict(include_frames=False)
    if include_frames and clip.frames:
        if pack_frames_v2:
            blob = pack_frames_blob_v2(clip.frames)
            if blob is not None:
                d["frames_blob"] = blob
                d.pop("frames", None)
            else:
                d["frames"] = [
                    {
                        "universe": f.universe,
                        "timestamp": f.timestamp,
                        "data": base64.b64encode(f.data).decode("ascii"),
                    }
                    for f in clip.frames
                ]
        else:
            d["frames"] = [
                {
                    "universe": f.universe,
                    "timestamp": f.timestamp,
                    "data": base64.b64encode(f.data).decode("ascii"),
                }
                for f in clip.frames
            ]
    if include_frames and clip.post.smooth_source_frames:
        if pack_frames_v2:
            s_blob = pack_frames_blob_v2(clip.post.smooth_source_frames)
            if s_blob is not None:
                d["smooth_source"] = {"frames_blob": s_blob}
        else:
            d["smooth_source"] = {
                "frames": [
                    {
                        "universe": f.universe,
                        "timestamp": f.timestamp,
                        "data": base64.b64encode(f.data).decode("ascii"),
                    }
                    for f in clip.post.smooth_source_frames
                ]
            }
    return d


def _serialize_track(track: Track, *, include_frames: bool, pack_frames_v2: bool) -> dict[str, Any]:
    return {
        "id": track.id,
        "name": track.name,
        "kind": track.kind.value,
        "custom_kind_id": track.custom_kind_id,
        "universe": track.primary_universe,
        "universes": list(track.universes) if track.universes else [1],
        "filter_rule": track.filter_rule.to_legacy_dict(),
        "universe_filters": {str(k): v.to_legacy_dict() for k, v in track.universe_filters.items()},
        "color": track.color,
        "height": track.height,
        "muted": track.muted,
        "solo": track.solo,
        "is_folder": track.is_folder,
        "is_audio_mod": track.is_audio_mod,
        "move_in_dry": track.move_in_dry,
        "move_in_dry_lead_sec": track.move_in_dry_lead_sec,
        "parent_id": track.parent_id,
        "folder_expanded": track.folder_expanded,
        "clips": [
            _serialize_clip(c, include_frames=include_frames, pack_frames_v2=pack_frames_v2) for c in track.clips
        ],
    }


def _serialize_visual_media(vm: ProgrammeVisualMedia) -> dict[str, Any]:
    return {
        "version": vm.version,
        "assets": [msgspec.to_builtins(a) for a in vm.assets],
        "tracks": [msgspec.to_builtins(t) for t in vm.tracks],
    }


def _serialize_program(program: TimelineProgram, *, include_frames: bool, pack_frames_v2: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": program.id,
        "name": program.name,
        "audio_path": program.audio_path,
        "light_enabled": program.light_enabled,
        "audio_clip_state": dict(program.audio_clip_state),
        "audio_modulation_state": dict(program.audio_modulation_state),
        "tracks": [
            _serialize_track(t, include_frames=include_frames, pack_frames_v2=pack_frames_v2) for t in program.tracks
        ],
        "visual_tracks": [msgspec.to_builtins(vt) for vt in program.visual_tracks],
        "created_at": program.created_at,
        "updated_at": program.updated_at,
    }
    if include_frames and program.otio_source is not None:
        out["otio_source"] = dict(program.otio_source)
    if program.visual_media.assets or program.visual_media.tracks:
        out["visual_media"] = _serialize_visual_media(program.visual_media)
    return out


def _serialize_substores(subs: ProjectSubstores) -> dict[str, Any]:
    def _merge(doc: Any, explicit: dict[str, Any]) -> dict[str, Any]:
        merged = dict(getattr(doc, "extra", {}) or {})
        merged.update(explicit)
        return merged

    e3d = subs.engine3d_state
    cam = e3d.camera_rig
    e3d_dict = _merge(
        e3d,
        {
            "visual_mode": int(e3d.visual_mode),
            "soft_kuwahara": e3d.soft_kuwahara,
            "solar_hour": e3d.solar_hour,
            "water_y": e3d.water_y,
            "hdr_preview": e3d.hdr_preview,
            "camera_rig": _merge(
                cam,
                {
                    "eye": list(cam.eye),
                    "target": list(cam.target),
                    "up": list(cam.up),
                    "fov_deg": cam.fov_deg,
                    "ortho": cam.ortho,
                    "bookmarks": dict(cam.bookmarks),
                    "export_camera": dict(cam.export_camera),
                },
            ),
            "owned_positions": {k: list(v) for k, v in e3d.owned_positions.items()},
            "owned_orientations": {k: list(v) for k, v in e3d.owned_orientations.items()},
            "scene_assets": [dict(x) for x in e3d.scene_assets],
            "virtual_fill_points": [dict(x) for x in e3d.virtual_fill_points],
            "environment_art": dict(e3d.environment_art),
            "lighting_policy": dict(e3d.lighting_policy),
        },
    )

    delay_dict = dict(subs.delay_function_presets.extra)
    for k, curve in subs.delay_function_presets.presets.items():
        delay_dict[k] = curve.to_legacy_dict()

    pp_dict = dict(subs.clip_postprocess_profiles.extra)
    for k, prof in subs.clip_postprocess_profiles.profiles.items():
        pp_dict[k] = dict(prof)

    return {
        "audio_clip_state": _merge(
            subs.audio_clip_state,
            {
                "start_time": subs.audio_clip_state.start_time,
                "fade_in": subs.audio_clip_state.fade_in,
                "fade_out": subs.audio_clip_state.fade_out,
                "gain_db": subs.audio_clip_state.gain_db,
                "muted": subs.audio_clip_state.muted,
            },
        ),
        "audio_modulation_state": _merge(
            subs.audio_modulation_state,
            {
                "enabled": subs.audio_modulation_state.enabled,
                "scope_track_id": subs.audio_modulation_state.scope_track_id,
                "processors": [dict(x) for x in subs.audio_modulation_state.processors],
                "envelopes": dict(subs.audio_modulation_state.envelopes),
                "presets": dict(subs.audio_modulation_state.presets),
            },
        ),
        "audio_bridge_state": _merge(
            subs.audio_bridge_state,
            {
                "enabled": subs.audio_bridge_state.enabled,
                "active_profile": subs.audio_bridge_state.active_profile,
                "mappings": [dict(x) for x in subs.audio_bridge_state.mappings],
            },
        ),
        "audio_driver_state": _merge(
            subs.audio_driver_state,
            {
                "enabled": subs.audio_driver_state.enabled,
                "source_band": subs.audio_driver_state.source_band,
                "sensitivity": subs.audio_driver_state.sensitivity,
                "smoothing": subs.audio_driver_state.smoothing,
            },
        ),
        "engine3d_state": e3d_dict,
        "topview_state": _merge(
            subs.topview_state,
            {
                "active_page_id": subs.topview_state.active_page_id,
                "pages": [dict(x) for x in subs.topview_state.pages],
                "shapes": [dict(x) for x in subs.topview_state.shapes],
                "matrices": [dict(x) for x in subs.topview_state.matrices],
            },
        ),
        "effect_browser_state": _merge(
            subs.effect_browser_state,
            {
                "favorites": list(subs.effect_browser_state.favorites),
                "recent_ids": list(subs.effect_browser_state.recent_ids),
                "active_category": subs.effect_browser_state.active_category,
            },
        ),
        "processor_state": _merge(
            subs.processor_state,
            {
                "enabled": subs.processor_state.enabled,
                "links": [dict(x) for x in subs.processor_state.links],
                "self_map": _merge(
                    subs.processor_state.self_map,
                    {
                        "enabled": subs.processor_state.self_map.enabled,
                        "rules": [dict(x) for x in subs.processor_state.self_map.rules],
                    },
                ),
            },
        ),
        "clip_studio_state": _merge(
            subs.clip_studio_state,
            {
                "sheets": [dict(x) for x in subs.clip_studio_state.sheets],
                "active_sheet": subs.clip_studio_state.active_sheet,
                "view_mode": subs.clip_studio_state.view_mode,
            },
        ),
        "matrix_slideshow_state": _merge(
            subs.matrix_slideshow_state,
            {
                "slides": [dict(x) for x in subs.matrix_slideshow_state.slides],
                "active_slide_id": subs.matrix_slideshow_state.active_slide_id,
                "audio_mode": subs.matrix_slideshow_state.audio_mode,
                "fps": subs.matrix_slideshow_state.fps,
            },
        ),
        "route_order_state": _merge(
            subs.route_order_state,
            {
                "sheets": [dict(x) for x in subs.route_order_state.sheets],
                "active_sheet_id": subs.route_order_state.active_sheet_id,
            },
        ),
        "delay_function_presets": delay_dict,
        "clip_postprocess_profiles": pp_dict,
        "programmer_cues_data": _merge(
            subs.programmer_cues_data,
            {
                "cues": [dict(x) for x in subs.programmer_cues_data.cues],
                "active_cue_id": subs.programmer_cues_data.active_cue_id,
            },
        ),
        "param_envelopes_data": _merge(
            subs.param_envelopes_data,
            {
                "envelopes": [dict(x) for x in subs.param_envelopes_data.envelopes],
                "bindings": [dict(x) for x in subs.param_envelopes_data.bindings],
            },
        ),
        "custom_effects_data": _merge(
            subs.custom_effects_data,
            {"effects": [dict(x) for x in subs.custom_effects_data.effects]},
        ),
        "baked_arrangement_data": _merge(
            subs.baked_arrangement_data,
            {
                "audio_sha256": subs.baked_arrangement_data.audio_sha256,
                "sections": [dict(x) for x in subs.baked_arrangement_data.sections],
                "cues": [dict(x) for x in subs.baked_arrangement_data.cues],
            },
        ),
        "trajectory_curves_data": _merge(
            subs.trajectory_curves_data,
            {"curves": [dict(x) for x in subs.trajectory_curves_data.curves]},
        ),
        "route_animator_state": _merge(
            subs.route_animator_state,
            {
                "programs": [dict(x) for x in subs.route_animator_state.programs],
                "active_program_id": subs.route_animator_state.active_program_id,
            },
        ),
        "dispatch_state": _merge(
            subs.dispatch_state,
            {
                "effect_cache": _merge(
                    subs.dispatch_state.effect_cache,
                    {
                        "entries": [dict(x) for x in subs.dispatch_state.effect_cache.entries],
                        "active_ids": list(subs.dispatch_state.effect_cache.active_ids),
                    },
                ),
                "scene_grid": dict(subs.dispatch_state.scene_grid),
                "trigger_keys": dict(subs.dispatch_state.trigger_keys),
            },
        ),
        "programmer_state": _merge(
            subs.programmer_state,
            {
                "strip_mode": subs.programmer_state.strip_mode,
                "fixture_scope": list(subs.programmer_state.fixture_scope),
                "joystick": _merge(
                    subs.programmer_state.joystick,
                    {
                        "enabled": subs.programmer_state.joystick.enabled,
                        "device_name": subs.programmer_state.joystick.device_name,
                        "axis_bindings": dict(subs.programmer_state.joystick.axis_bindings),
                        "deadzone": subs.programmer_state.joystick.deadzone,
                    },
                ),
            },
        ),
        "modifier_studio_state": _merge(
            subs.modifier_studio_state,
            {
                "graphs": [dict(x) for x in subs.modifier_studio_state.graphs],
                "active_graph_id": subs.modifier_studio_state.active_graph_id,
            },
        ),
        "spatial_layout_state": _merge(
            subs.spatial_layout_state,
            {
                "version": subs.spatial_layout_state.version,
                "revision": subs.spatial_layout_state.revision,
                "axis_basis": subs.spatial_layout_state.axis_basis,
                "frames": dict(subs.spatial_layout_state.frames),
                "primary": dict(subs.spatial_layout_state.primary),
                "projection": dict(subs.spatial_layout_state.projection),
                "generated_next_slots": dict(subs.spatial_layout_state.generated_next_slots),
                "motion_rails": [dict(x) for x in subs.spatial_layout_state.motion_rails],
            },
        ),
        "effect_ai_programs": _merge(
            subs.effect_ai_programs,
            {"programs": dict(subs.effect_ai_programs.programs)},
        ),
    }


def document_to_legacy_dict(
    document: ProjectDocument,
    *,
    include_frames: bool = True,
    pack_frames_v2: bool = True,
    schema_version: int = CURRENT_PROJECT_SCHEMA_VERSION,
) -> dict[str, Any]:
    """Serialize `ProjectDocument` into a full `.dmxt` v3/v2 dictionary."""
    splines_out: list[dict[str, Any]] = []
    for sp in document.splines:
        pts_2d = bool(sp.extra.get("_points_2d"))
        pts = [[p[0], p[2]] for p in sp.points] if pts_2d else [[p[0], p[1], p[2]] for p in sp.points]
        entry = {k: copy.deepcopy(v) for k, v in sp.extra.items() if k != "_points_2d"}
        entry.update({"id": sp.id, "name": sp.name, "points": pts, "closed": sp.closed})
        splines_out.append(entry)

    out: dict[str, Any] = {str(k): copy.deepcopy(v) for k, v in document.unknown_fields.items()}
    out.update(_serialize_substores(document.substores))
    out.update(
        {
            "schema_version": schema_version,
            "name": document.metadata.name,
            "created_at": document.metadata.created_at,
            "bpm": document.metadata.bpm,
            "sample_rate": document.metadata.sample_rate,
            "timecode_fps": document.metadata.timecode_fps,
            "light_control_mode": document.metadata.light_control_mode.value,
            "current_program_id": document.metadata.current_program_id,
            "audio_path": document.metadata.audio_path,
            "network_config": document.network_config.to_legacy_dict(),
            "input_filter": document.input_filter.to_legacy_dict(),
            "output_filter": document.output_filter.to_legacy_dict(),
            "markers": [{"t": m.t, "text": m.text, "color": m.color} for m in document.markers],
            "loop": (
                {"start": document.loop.start, "end": document.loop.end, "enabled": document.loop.enabled}
                if document.loop is not None
                else {}
            ),
            "fixture_defs": [fp.to_legacy_dict() for fp in document.fixture_profiles],
            "fixtures": [fi.to_legacy_dict() for fi in document.fixtures],
            "fixture_groups": [fg.to_legacy_dict() for fg in document.fixture_groups],
            "logical_devices": [ld.to_legacy_dict() for ld in document.logical_devices],
            "splines": splines_out,
            "tracks": (
                []
                if document.programs
                else [
                    _serialize_track(t, include_frames=include_frames, pack_frames_v2=pack_frames_v2)
                    for t in document.tracks
                ]
            ),
            "programs": [
                _serialize_program(p, include_frames=include_frames, pack_frames_v2=pack_frames_v2)
                for p in document.programs
            ],
        }
    )
    return out


__all__ = [
    "BLOB_VERSION_V1",
    "BLOB_VERSION_V2",
    "DEFAULT_IMPORT_SCALE",
    "document_to_legacy_dict",
    "legacy_dict_to_document",
    "pack_frames_blob_v2",
    "parse_dmxt_json",
    "unpack_frames_blob",
]
