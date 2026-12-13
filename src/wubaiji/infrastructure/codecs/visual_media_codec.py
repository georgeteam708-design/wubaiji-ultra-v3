"""Headless visual media codecs: DroneForge `.ddsf` and QFPYRO v1.0 `.qfpyro`.

Zero Qt imports, zero UI dialogs. Both compile strictly validated visual scenes
into `e3d.visual` `VisualMediaAsset` / `VisualMediaTrack` entries on `TimelineProgram`.

Third-Party Format & Trademark Notice (`.ddsf`):
    `.ddsf` is a third-party drone show interchange format associated with
    Depence / DroneForge. Wubaiji ULTRA is an independent open-source project
    and is not affiliated with, endorsed by, or sponsored by Syncronorm GmbH or
    DroneForge. This module implements a clean-room parser and serializer for
    unencrypted JSON trajectory files only, contains zero bundled third-party
    showfiles, vendor specifications, or proprietary keys, and requires users to
    hold valid rights/licenses for any third-party files they import.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from bisect import bisect_right
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from wubaiji.domain.enums import TrackKind
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.timeline import (
    PROJECT_END_US,
    ProgrammeVisualMedia,
    TimelineProgram,
    VisualMediaAsset,
    VisualMediaClip,
    VisualMediaTrack,
)
from wubaiji.ports.registries import CodecDescriptor, CodecExportResult, CodecImportResult

MAX_VISUAL_BYTES: Final[int] = 64 * 1024 * 1024
MAX_DDSF_SECONDS: Final[int] = 86_400
MAX_DDSF_DRONES: Final[int] = 4096
MAX_DDSF_KEYS: Final[int] = 1_000_000
_DDSF_TICKS: Final[int] = 1_000_000_000
_DDSF_MAX_RECORDS: Final[int] = 100_000
_MAX_E3D_JSON_BYTES: Final[int] = 16 * 1024 * 1024


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    values: dict[str, Any] = {}
    for key, value in pairs:
        if key in values:
            raise ValueError(f"Duplicate JSON property: {key!r}")
        values[key] = value
    return values


def _nonfinite_json(value: str) -> Any:
    raise ValueError(f"Non-finite JSON constant: {value}")


def _finite_number(value: Any, *, msg: str = "Expected finite number") -> float:
    if type(value) not in (float, int) or not math.isfinite(value):
        raise ValueError(msg)
    return float(value)


def _bounded(value: Any, limit: float) -> float:
    num = _finite_number(value, msg="Visual value must be finite")
    if abs(num) > limit:
        raise ValueError(f"Visual coordinate {num} exceeds limit {limit}")
    return num


# ──────────────────────────────────────────────────────────────────────────────
#  1. DroneForge DDSF Codec (.ddsf)
# ──────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True, slots=True)
class _Keyframes:
    times: tuple[float, ...]
    values: tuple[tuple[float, ...], ...]

    def sample(self, seconds: float) -> tuple[float, ...]:
        right = bisect_right(self.times, seconds)
        if right >= len(self.times):
            return self.values[-1]
        if right == 0:
            return self.values[0]
        left = right - 1
        span = self.times[right] - self.times[left]
        fraction = (seconds - self.times[left]) / span if span > 0 else 0.0
        return tuple(a + (b - a) * fraction for a, b in zip(self.values[left], self.values[right], strict=True))


def _ddsf_channels(values: Any, kind: str) -> tuple[float, ...]:
    if not isinstance(values, list) or len(values) != 3:
        raise ValueError(f"DDSF {kind} requires 3 elements")
    if kind == "position":
        a, b, c = (_bounded(v, 100_000.0) for v in values)
        # DDSF swaps Y and Z relative to right-handed Y-up stage meters
        return (a, c, b, 0.0)
    rgb = tuple(_finite_number(v) for v in values)
    if not all(0.0 <= comp <= 1.0 for comp in rgb):
        raise ValueError("DDSF RGB components must be in [0, 1]")
    return rgb


def compile_ddsf_to_e3d_visual(source: bytes) -> tuple[bytes, int, int]:
    """Decode & validate `.ddsf` bytes into `(e3d_visual_bytes, duration_us, drone_count)`."""
    if len(source) > MAX_VISUAL_BYTES:
        raise ValueError("DDSF payload exceeds 64 MiB limit")
    data = json.loads(source.decode("utf-8-sig"), object_pairs_hook=_unique_object, parse_constant=_nonfinite_json)
    if not isinstance(data, dict):
        raise ValueError("DDSF root must be a JSON object")
    version = data.get("version", 1)
    if type(version) is not int or version != 1:
        raise ValueError(f"Unsupported DDSF version: {version!r}")

    duration_s = _finite_number(data["duration"], msg="DDSF duration invalid")
    rows = data["drones"]
    if not 0 < duration_s <= MAX_DDSF_SECONDS or not isinstance(rows, list) or not 0 < len(rows) <= MAX_DDSF_DRONES:
        raise ValueError("DDSF duration or drone list count out of range")
    declared_count = data.get("drone_count", len(rows))
    if type(declared_count) is not int or declared_count != len(rows):
        raise ValueError("DDSF drone_count mismatch")

    runs: dict[int, dict[str, list[tuple[float, tuple[float, ...]]]]] = {}
    for row in rows:
        did = row["id"]
        if type(did) is not int or not (-(2**31) <= did < 2**31):
            raise ValueError(f"Invalid DDSF drone ID: {did!r}")
        if did in runs:
            raise ValueError(f"Duplicate DDSF drone ID: {did}")
        runs[did] = {"position": [], "color": []}

    seen: set[tuple[int, str, float]] = set()
    for entry in data.get("keyframes") or ():
        sec = _finite_number(entry["time"], msg="DDSF keyframe time invalid")
        if not 0.0 <= sec <= duration_s:
            raise ValueError(f"DDSF keyframe time {sec} outside [0, {duration_s}]")
        for item in entry.get("items") or ():
            did = item["drone_id"]
            if did not in runs:
                raise ValueError(f"DDSF keyframe references unknown drone {did}")
            kind = str(item.get("type") or "")
            if kind not in ("position", "color"):
                continue
            marker = (did, kind, sec)
            if marker in seen:
                raise ValueError(f"Duplicate DDSF keyframe at t={sec} for drone={did} kind={kind}")
            seen.add(marker)
            if len(seen) > MAX_DDSF_KEYS:
                raise ValueError("DDSF exceeds keyframe limit")
            runs[did][kind].append((sec, _ddsf_channels(item["value"], kind)))

    remaining = _DDSF_MAX_RECORDS - len(runs)
    tracks: list[dict[str, Any]] = []
    for did, run in runs.items():
        pos_list = sorted(run["position"], key=lambda p: p[0]) or [(0.0, (0.0, 0.0, 0.0, 0.0))]
        col_list = sorted(run["color"], key=lambda p: p[0]) or [(0.0, (0.0, 0.0, 0.0))]
        loc_kf = _Keyframes(tuple(t for t, _ in pos_list), tuple(v for _, v in pos_list))
        col_kf = _Keyframes(tuple(t for t, _ in col_list), tuple(v for _, v in col_list))

        times = sorted({0.0, *loc_kf.times, *col_kf.times})
        ticks = [round(t * _DDSF_TICKS) for t in times]
        if len(set(ticks)) != len(ticks):
            raise ValueError("DDSF keyframe timestamps collide at nanosecond resolution")
        keys = [
            {
                "tick": tick,
                "position": list(loc_kf.sample(t)[:3]),
                "emission": list(col_kf.sample(t)),
            }
            for t, tick in zip(times, ticks, strict=True)
        ]
        remaining -= len(keys)
        if remaining < 0:
            raise ValueError("DDSF key count exceeds native visual packet budget")
        tracks.append(
            {
                "id": f"drone.{did}",
                "kind": "drone",
                "interpolation": "LINEAR",
                "radius": 0.08,
                "keys": keys,
            }
        )

    terminal = max(tr["keys"][-1]["tick"] for tr in tracks)
    pkg_duration = max(round(duration_s * _DDSF_TICKS), terminal + 1)
    package = {
        "format": "e3d.visual",
        "version": "1.0",
        "timebase": _DDSF_TICKS,
        "duration": pkg_duration,
        "coordinates": "RH_Y_UP_METERS",
        "color": "LINEAR_BT709",
        "tracks": tracks,
        "textures": [],
        "surfaces": [],
    }
    encoded = json.dumps(package, allow_nan=False, separators=(",", ":")).encode("utf-8")
    if len(encoded) > _MAX_E3D_JSON_BYTES:
        raise ValueError("Compiled DDSF e3d.visual exceeds 16 MiB budget")
    duration_us = min(PROJECT_END_US, max(1, round(duration_s * 1_000_000)))
    return encoded, duration_us, len(runs)


class DdsfCodec:
    """Headless DroneForge `.ddsf` drone visual show codec implementing `IFormatCodec`."""

    _DESCRIPTOR: Final[CodecDescriptor] = CodecDescriptor(
        codec_id="ddsf",
        display_name="DroneForge Drone Show (.ddsf)",
        extensions=(".ddsf",),
        can_import=True,
        can_export=True,
        media_type="application/json",
    )

    @property
    def descriptor(self) -> CodecDescriptor:
        return self._DESCRIPTOR

    def sniff(self, header_bytes: bytes, filename: str = "") -> bool:
        if filename.lower().endswith(".ddsf"):
            return True
        return b'"drone_count"' in header_bytes[:512] and b'"drones"' in header_bytes[:512]

    def decode(
        self,
        source: bytes,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        opts = options or {}
        name = str(opts.get("name") or "DDSF Drone Show")[:128]
        e3d_bytes, duration_us, drone_count = compile_ddsf_to_e3d_visual(source)
        digest = hashlib.sha256(e3d_bytes).hexdigest()
        asset_id = f"ddsf-{digest[:16]}"
        asset = VisualMediaAsset(
            id=asset_id,
            kind=TrackKind.DRONE,
            name=name,
            format="e3d.visual",
            sha256=digest,
            duration_us=duration_us,
            inline_json=e3d_bytes.decode("utf-8"),
        )
        clip = VisualMediaClip(
            id=f"clip-{digest[:12]}",
            asset_id=asset_id,
            start_us=0,
            duration_us=duration_us,
        )
        vtrack = VisualMediaTrack(
            id="visual.drone",
            kind=TrackKind.DRONE,
            name="Drone Visual",
            clips=(clip,),
        )
        vmedia = ProgrammeVisualMedia(version=1, assets=(asset,), tracks=(vtrack,))
        vmedia.validate()

        prog = TimelineProgram(id="prog_ddsf", name=name, visual_media=vmedia)
        doc = ProjectDocument(
            metadata=ProjectMetadata(name=name, current_program_id=prog.id),
            programs=(prog,),
        )
        return CodecImportResult(
            document=doc,
            imported_tracks=1,
            metadata={
                "diagnostics": [f"Compiled DDSF show ({drone_count} drones, {duration_us / 1e6:.2f}s)"],
                "format": "ddsf",
                "drone_count": drone_count,
                "duration_us": duration_us,
            },
        )

    def encode(
        self,
        document: ProjectDocument,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult:
        drone_asset: VisualMediaAsset | None = None
        for prog in document.programs:
            for asset in prog.visual_media.assets:
                if asset.kind == TrackKind.DRONE and asset.inline_json:
                    drone_asset = asset
                    break
            if drone_asset is not None:
                break

        if drone_asset is None:
            raise ValueError("ProjectDocument contains no inline DRONE visual asset to export as DDSF")

        pkg = json.loads(drone_asset.inline_json)
        timebase = float(pkg.get("timebase") or _DDSF_TICKS)
        duration_s = round(drone_asset.duration_us / 1_000_000.0, 6)
        tracks = pkg.get("tracks") or []

        drones_list: list[dict[str, Any]] = []
        kf_by_time: dict[float, list[dict[str, Any]]] = {}
        for idx, tr in enumerate(tracks):
            tr_id = str(tr.get("id") or f"drone.{idx}")
            did = int(tr_id.split(".")[-1]) if tr_id.split(".")[-1].lstrip("-").isdigit() else idx
            drones_list.append({"id": did})
            for k in tr.get("keys") or ():
                t_s = round(float(k["tick"]) / timebase, 6)
                t_s = min(duration_s, max(0.0, t_s))
                pos = k.get("position") or [0.0, 0.0, 0.0]
                col = k.get("emission") or [0.0, 0.0, 0.0]
                items = kf_by_time.setdefault(t_s, [])
                # Reverse the Y/Z swap performed on import
                items.append(
                    {"drone_id": did, "type": "position", "value": [float(pos[0]), float(pos[2]), float(pos[1])]}
                )
                items.append({"drone_id": did, "type": "color", "value": [float(col[0]), float(col[1]), float(col[2])]})

        keyframes = [{"time": t_s, "items": items} for t_s, items in sorted(kf_by_time.items())]
        ddsf_obj = {
            "version": 1,
            "duration": duration_s,
            "drone_count": len(drones_list),
            "drones": drones_list,
            "keyframes": keyframes,
        }
        payload = json.dumps(ddsf_obj, allow_nan=False, separators=(",", ":")).encode("utf-8")
        return CodecExportResult(
            payload=payload,
            byte_count=len(payload),
            sha256_hex=hashlib.sha256(payload).hexdigest(),
        )


# ──────────────────────────────────────────────────────────────────────────────
#  2. QFPYRO Firework Choreography Codec (.qfpyro / .qfpyro.json)
# ──────────────────────────────────────────────────────────────────────────────

QFPYRO_PATTERNS: Final[tuple[str, ...]] = (
    "peony",
    "chrysanthemum",
    "willow",
    "kamuro",
    "brocade_crown",
    "palm",
    "crossette",
    "ring",
    "double_ring",
    "saturn",
    "pistil",
    "double_pistil",
    "dahlia",
    "crackle",
    "strobe",
    "horsetail",
    "waterfall",
    "pattern_heart",
    "pattern_star",
    "pattern_smiley",
    "pattern_custom",
    "tourbillon",
    "fish",
    "ghost",
    "time_rain",
    "salute",
    "mine",
    "comet",
    "roman_candle",
    "cake",
    "fan_cake",
    "z_cake",
    "w_cake",
    "gerb",
    "cold_spark",
    "strobe_pot",
    "flame_jet",
    "fireball",
    "wheel",
)
QFPYRO_PATTERN_SET: Final[frozenset[str]] = frozenset(QFPYRO_PATTERNS)
SALVO_MODES: Final[tuple[str, ...]] = (
    "simultaneous",
    "fan",
    "chase_lr",
    "chase_rl",
    "center_out",
    "outside_in",
    "z_sweep",
    "w_sweep",
    "mirror_pair",
)

QFPYRO_V1_SCHEMA: Final[dict[str, Any]] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://wubaiji.ultra/schemas/qfpyro.v1.schema.json",
    "title": "QFPYRO Show Format v1.0",
    "type": "object",
    "additionalProperties": False,
    "required": ["format", "version"],
    "properties": {
        "format": {"const": "qfpyro"},
        "version": {"const": "1.0"},
        "name": {"type": "string", "minLength": 1, "maxLength": 128},
        "duration_s": {"type": "number", "exclusiveMinimum": 0, "maximum": 86400},
        "coordinates": {"const": "RH_Y_UP_METERS"},
        "meta": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "author": {"type": "string"},
                "bpm": {"type": "number", "exclusiveMinimum": 0},
                "duration_s": {"type": "number", "exclusiveMinimum": 0, "maximum": 86400},
                "audio_offset_s": {"type": "number", "minimum": -60, "maximum": 60},
            },
        },
        "atmosphere": {
            "type": "object",
            "properties": {
                "wind": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                "smoke_scale": {"type": "number", "minimum": 0, "maximum": 3},
                "flash_scale": {"type": "number", "minimum": 0, "maximum": 3},
            },
        },
        "racks": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["id"],
                "properties": {
                    "id": {"type": "string", "minLength": 1},
                    "name": {"type": "string"},
                    "positions": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    },
                    "origin": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "span_m": {"type": "number", "minimum": 0},
                    "count": {"type": "integer", "minimum": 1, "maximum": 256},
                    "radius_m": {"type": "number", "minimum": 0.5},
                    "arc_deg": {"type": "number", "minimum": 0, "maximum": 360},
                    "default_tilt_deg": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                },
            },
        },
        "effects": {
            "type": "object",
            "additionalProperties": {"$ref": "#/$defs/effectOrCue"},
        },
        "cues": {"type": "array", "items": {"$ref": "#/$defs/effectOrCue"}},
        "salvos": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["time", "mode"],
                "properties": {
                    "time": {"type": "number", "minimum": 0, "maximum": 86400},
                    "mode": {"type": "string", "enum": list(SALVO_MODES)},
                    "effect_id": {"type": "string"},
                    "rack_id": {"type": "string"},
                    "count": {"type": "integer", "minimum": 1, "maximum": 256},
                    "interval_s": {"type": "number", "minimum": 0, "maximum": 10},
                    "angle_spread_deg": {"type": "number", "minimum": 0, "maximum": 180},
                    "pattern": {"$ref": "#/$defs/patternEnum"},
                    "color": {"type": "string", "pattern": "^#[0-9A-Fa-f]{6}$"},
                    "vdl": {"type": "string"},
                },
            },
        },
        "events": {"type": "array", "minItems": 1, "maxItems": 10000, "items": {"$ref": "#/$defs/effectOrCue"}},
    },
    "$defs": {
        "patternEnum": {"type": "string", "enum": list(QFPYRO_PATTERNS)},
        "effectOrCue": {
            "type": "object",
            "properties": {
                "id": {"type": "string", "minLength": 1, "maxLength": 64},
                "time": {"type": "number", "minimum": 0, "maximum": 86400},
                "effect_id": {"type": "string"},
                "rack_id": {"type": "string"},
                "slot": {"type": "integer", "minimum": 0},
                "vdl": {"type": "string"},
                "pattern": {"$ref": "#/$defs/patternEnum"},
                "color": {"type": "string", "pattern": "^#[0-9A-Fa-f]{6}$"},
                "color_end": {"type": "string", "pattern": "^#[0-9A-Fa-f]{6}$"},
                "position": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                "angle_deg": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                "height_m": {"type": "number", "minimum": 0, "maximum": 500},
                "duration_s": {"type": "number", "minimum": 0.05, "maximum": 60},
                "count": {"type": "integer", "minimum": 1, "maximum": 5000},
                "spread": {"type": "number", "minimum": 0, "maximum": 100},
                "radius": {"type": "number", "minimum": 0.005, "maximum": 2.0},
                "trail_seconds": {"type": "number", "minimum": 0, "maximum": 5},
                "drag": {"type": "number", "minimum": 0, "maximum": 10},
                "glitter": {"type": "number", "minimum": 0, "maximum": 2},
                "smoke_density": {"type": "number", "minimum": 0, "maximum": 2},
                "flash_intensity": {"type": "number", "minimum": 0, "maximum": 10},
                "sub_burst_count": {"type": "integer", "minimum": 0, "maximum": 16},
                "sub_burst_delay": {"type": "number", "minimum": 0, "maximum": 5},
                "ring_axis": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                "strobe_hz": {"type": "number", "minimum": 0, "maximum": 60},
                "custom_points": {"type": "array", "maxItems": 512},
                "seed": {"type": "integer", "minimum": 1, "maximum": 2147483647},
            },
        },
    },
}

_STAGE_GROUND: Final[frozenset[str]] = frozenset(
    {"mine", "gerb", "cold_spark", "strobe_pot", "flame_jet", "fireball", "wheel", "waterfall"}
)
_QFPYRO_TIMEBASE: Final[int] = 1_000_000
_RISE_US: Final[int] = 450_000
_HEX_RE: Final[re.Pattern[str]] = re.compile(r"#[0-9A-Fa-f]{6}")
_COLOR_WORDS: Final[dict[str, str]] = {
    "red": "#ff2222",
    "crimson": "#dc143c",
    "ruby": "#e0115f",
    "green": "#22ff55",
    "emerald": "#10ff66",
    "lime": "#88ff11",
    "blue": "#2288ff",
    "aqua": "#22ddff",
    "cyan": "#11eeff",
    "gold": "#ffcc33",
    "brocade": "#ffbb44",
    "kamuro": "#ffaa22",
    "silver": "#eef4ff",
    "white": "#ffffff",
    "titanium": "#ffffff",
    "purple": "#aa33ff",
    "violet": "#9944ff",
    "magenta": "#ff33cc",
    "pink": "#ff66aa",
    "yellow": "#ffee22",
    "orange": "#ff7711",
}
_VDL_ALIASES: Final[tuple[tuple[str, str], ...]] = (
    ("double ring", "double_ring"),
    ("double pistil", "double_pistil"),
    ("brocade crown", "brocade_crown"),
    ("time rain", "time_rain"),
    ("cold spark", "cold_spark"),
    ("flame jet", "flame_jet"),
    ("strobe pot", "strobe_pot"),
    ("roman candle", "roman_candle"),
    ("fan cake", "fan_cake"),
    ("z cake", "z_cake"),
    ("w cake", "w_cake"),
    ("heart", "pattern_heart"),
    ("star", "pattern_star"),
    ("smiley", "pattern_smiley"),
    ("crackl", "crackle"),
    ("chrysanthem", "chrysanthemum"),
    ("horsetail", "horsetail"),
    ("waterfall", "waterfall"),
    ("crossette", "crossette"),
    ("tourbillon", "tourbillon"),
    ("fireball", "fireball"),
    ("kamuro", "kamuro"),
    ("willow", "willow"),
    ("saturn", "saturn"),
    ("pistil", "pistil"),
    ("dahlia", "dahlia"),
    ("strobe", "strobe"),
    ("salute", "salute"),
    ("comet", "comet"),
    ("peony", "peony"),
    ("palm", "palm"),
    ("ring", "ring"),
    ("mine", "mine"),
    ("gerb", "gerb"),
    ("cake", "cake"),
    ("fish", "fish"),
    ("ghost", "ghost"),
    ("wheel", "wheel"),
)
_INCHES_RE: Final[re.Pattern[str]] = re.compile(r'(\d+(?:\.\d+)?)\s*(?:"|in|mm)')


@dataclass(frozen=True, slots=True)
class _PatternStyle:
    count: int
    life_s: float
    spread: float
    radius: float
    trail_s: float
    drag: float
    glitter: float
    smoke_density: float
    flash_intensity: float
    sub_burst_count: int = 0
    sub_burst_delay: float = 0.0
    strobe_hz: float = 0.0


def _p(
    count: int,
    life: float,
    spread: float,
    rad: float,
    *,
    trail: float,
    drag: float,
    glit: float,
    smoke: float = 0.45,
    flash: float = 1.2,
    sub: int = 0,
    sub_delay: float = 0.0,
    strobe: float = 0.0,
) -> _PatternStyle:
    return _PatternStyle(count, life, spread, rad, trail, drag, glit, smoke, flash, sub, sub_delay, strobe)


_PATTERN_STYLES: Final[dict[str, _PatternStyle]] = {
    "peony": _p(500, 2.2, 10.5, 0.042, trail=0.08, drag=0.72, glit=0.10),
    "chrysanthemum": _p(650, 2.6, 13.0, 0.032, trail=0.22, drag=0.85, glit=0.25),
    "willow": _p(450, 3.4, 6.4, 0.032, trail=0.35, drag=1.10, glit=0.20, smoke=0.55),
    "kamuro": _p(700, 3.8, 7.2, 0.036, trail=0.45, drag=1.20, glit=0.40, smoke=0.65),
    "brocade_crown": _p(550, 3.2, 8.8, 0.035, trail=0.32, drag=1.05, glit=0.45),
    "palm": _p(180, 2.5, 9.5, 0.055, trail=0.40, drag=0.90, glit=0.15),
    "crossette": _p(180, 2.4, 9.2, 0.045, trail=0.18, drag=0.80, glit=0.20, sub=4, sub_delay=0.65),
    "ring": _p(220, 2.0, 9.5, 0.042, trail=0.08, drag=0.70, glit=0.10),
    "double_ring": _p(360, 2.2, 10.0, 0.040, trail=0.08, drag=0.72, glit=0.10),
    "saturn": _p(340, 2.3, 9.8, 0.040, trail=0.10, drag=0.75, glit=0.15),
    "pistil": _p(540, 2.3, 10.8, 0.040, trail=0.12, drag=0.78, glit=0.15),
    "double_pistil": _p(640, 2.5, 11.5, 0.038, trail=0.14, drag=0.80, glit=0.20),
    "dahlia": _p(260, 2.4, 12.2, 0.058, trail=0.10, drag=0.68, glit=0.12, flash=1.6),
    "crackle": _p(600, 2.2, 10.5, 0.034, trail=0.10, drag=0.85, glit=0.90, sub=6, sub_delay=0.75, strobe=18.0),
    "strobe": _p(420, 2.8, 9.0, 0.045, trail=0.06, drag=0.75, glit=0.95, strobe=12.0),
    "horsetail": _p(320, 3.0, 4.2, 0.035, trail=0.38, drag=1.15, glit=0.15),
    "waterfall": _p(500, 4.0, 2.2, 0.036, trail=0.45, drag=1.30, glit=0.35, smoke=0.75),
    "pattern_heart": _p(160, 2.1, 8.0, 0.048, trail=0.06, drag=0.70, glit=0.10),
    "pattern_star": _p(180, 2.1, 8.5, 0.048, trail=0.06, drag=0.70, glit=0.10),
    "pattern_smiley": _p(220, 2.2, 8.5, 0.046, trail=0.06, drag=0.70, glit=0.10),
    "pattern_custom": _p(240, 2.2, 8.5, 0.046, trail=0.06, drag=0.70, glit=0.10),
    "tourbillon": _p(280, 2.3, 7.5, 0.042, trail=0.28, drag=0.80, glit=0.55),
    "fish": _p(260, 2.0, 9.0, 0.040, trail=0.24, drag=0.72, glit=0.30),
    "ghost": _p(400, 2.4, 9.6, 0.044, trail=0.10, drag=0.75, glit=0.40, strobe=6.0),
    "time_rain": _p(520, 2.8, 8.8, 0.032, trail=0.18, drag=0.95, glit=0.85, sub=4, sub_delay=0.80, strobe=15.0),
    "salute": _p(180, 0.9, 14.0, 0.075, trail=0.05, drag=0.90, glit=0.25, smoke=1.20, flash=4.5),
    "mine": _p(320, 1.8, 7.5, 0.038, trail=0.20, drag=0.85, glit=0.30, smoke=0.65),
    "comet": _p(48, 2.0, 1.2, 0.065, trail=0.35, drag=0.35, glit=0.30),
    "roman_candle": _p(64, 1.8, 1.5, 0.055, trail=0.28, drag=0.40, glit=0.20),
    "cake": _p(240, 2.0, 8.5, 0.038, trail=0.16, drag=0.78, glit=0.25),
    "fan_cake": _p(300, 2.0, 9.0, 0.038, trail=0.18, drag=0.78, glit=0.25),
    "z_cake": _p(280, 2.0, 8.5, 0.038, trail=0.18, drag=0.78, glit=0.25),
    "w_cake": _p(320, 2.0, 9.2, 0.038, trail=0.18, drag=0.78, glit=0.25),
    "gerb": _p(240, 3.0, 1.8, 0.025, trail=0.18, drag=1.00, glit=0.65, smoke=0.55),
    "cold_spark": _p(260, 2.5, 1.4, 0.022, trail=0.14, drag=1.20, glit=0.85, smoke=0.05, flash=0.6),
    "strobe_pot": _p(140, 2.2, 2.5, 0.050, trail=0.04, drag=0.80, glit=1.00, strobe=16.0, flash=3.0),
    "flame_jet": _p(220, 1.2, 1.5, 0.095, trail=0.12, drag=1.10, glit=0.05, smoke=0.35, flash=2.5),
    "fireball": _p(320, 1.6, 3.2, 0.120, trail=0.15, drag=0.90, glit=0.10, smoke=1.40, flash=4.0),
    "wheel": _p(260, 4.0, 4.5, 0.030, trail=0.28, drag=1.00, glit=0.45),
}


def parse_vdl_description(vdl: str) -> tuple[str, str, float]:
    """Parse a Finale 3D VDL description into `(pattern, hex_color, height_m)`."""
    low = vdl.casefold()
    pattern = "peony"
    for key, pat in _VDL_ALIASES:
        if key in low:
            pattern = pat
            break
    color = next((hx for word, hx in _COLOR_WORDS.items() if word in low), "#ffbb33")
    height = 18.0
    m = _INCHES_RE.search(low)
    if m is not None:
        val = float(m.group(1))
        height = max(6.0, min(220.0, val * (0.28 if "mm" in m.group(0) else 8.5)))
    return pattern, color, height


def validate_qfpyro_schema(data: Mapping[str, Any], *, schema_path: Path | str | None = None) -> None:
    """Validate a QFPYRO v1.0 JSON object against `qfpyro.v1.schema.json`."""
    import jsonschema

    schema = QFPYRO_V1_SCHEMA
    if schema_path is not None:
        p = Path(schema_path)
        if p.is_file():
            schema = json.loads(p.read_text(encoding="utf-8"))
    try:
        jsonschema.validate(instance=dict(data), schema=schema)
    except jsonschema.ValidationError as exc:
        raise ValueError(f"QFPYRO schema validation failed: {exc.message}") from exc


def _resolve_rack_slots(rack: Mapping[str, Any]) -> list[tuple[list[float], list[float]]]:
    tilt = [float(v) for v in (rack.get("default_tilt_deg") or [0.0, 0.0, 0.0])[:3]]
    explicit = rack.get("positions")
    if isinstance(explicit, list) and explicit:
        return [([float(v) for v in p[:3]], list(tilt)) for p in explicit]
    count = max(1, min(256, int(rack.get("count", 8))))
    ox, oy, oz = (float(v) for v in (rack.get("origin") or [0.0, 0.0, 0.0])[:3])
    raw_span = rack.get("span_m")
    span = float(raw_span) if raw_span is not None else 24.0
    if float(rack.get("arc_deg") or 0.0) > 1.0:
        raw_rad = rack.get("radius_m")
        rad = float(raw_rad) if raw_rad is not None else max(4.0, span * 0.5)
        arc_deg = float(rack.get("arc_deg") or 0.0)
        a0 = math.radians(-arc_deg * 0.5)
        da = math.radians(arc_deg) / max(1, count - 1)
        return [
            ([ox + rad * math.sin(a0 + i * da), oy, oz + rad * (1.0 - math.cos(a0 + i * da))], list(tilt))
            for i in range(count)
        ]
    step = span / max(1, count - 1)
    start_x = ox - (span * 0.5 if count > 1 else 0.0)
    return [([start_x + i * step, oy, oz], list(tilt)) for i in range(count)]


def _effect_blueprint(eff: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(eff)
    vdl = out.get("vdl")
    if isinstance(vdl, str) and vdl.strip():
        pat, color, height = parse_vdl_description(vdl)
        out.setdefault("pattern", pat)
        out.setdefault("color", color)
        out.setdefault("height_m", height)
    return out


def _salvo_timing_steps(count: int, mode: str, interval_s: float) -> list[tuple[int, float]]:
    if mode in ("simultaneous", "fan"):
        return [(i, 0.0) for i in range(count)]
    if mode == "mirror_pair":
        return [(i, min(i, count - 1 - i) * interval_s) for i in range(count)]
    if mode == "chase_rl":
        order = list(range(count - 1, -1, -1))
    elif mode in ("center_out", "outside_in"):
        mid = (count - 1) * 0.5
        ordered = sorted(range(count), key=lambda i: abs(i - mid))
        order = ordered if mode == "center_out" else list(reversed(ordered))
    elif mode == "z_sweep":
        order = list(range(count)) + list(range(count - 2, -1, -1))
    elif mode == "w_sweep":
        half = max(1, count // 2)
        order = list(range(half)) + list(range(half - 1, -1, -1)) + list(range(half, count))
    else:
        order = list(range(count))
    return [(slot, step * interval_s) for step, slot in enumerate(order)]


def flatten_qfpyro_doc(doc: Mapping[str, Any]) -> dict[str, Any]:
    meta_raw = doc.get("meta")
    meta: Mapping[str, Any] = meta_raw if isinstance(meta_raw, Mapping) else {}
    atmo_raw = doc.get("atmosphere")
    atmo: Mapping[str, Any] = atmo_raw if isinstance(atmo_raw, Mapping) else {}
    offset_s = float(meta.get("audio_offset_s") or 0.0)
    duration_s = doc.get("duration_s") if doc.get("duration_s") is not None else meta.get("duration_s")
    raw_racks: Any = doc.get("racks") or ()
    racks = {str(r["id"]): _resolve_rack_slots(r) for r in raw_racks if isinstance(r, Mapping) and r.get("id")}
    raw_effects: Any = doc.get("effects") or {}
    effects = {str(k): v for k, v in raw_effects.items() if isinstance(v, Mapping)}

    raw_events_in: Any = doc.get("events") or ()
    events: list[dict[str, Any]] = [dict(e) for e in raw_events_in if isinstance(e, Mapping)]
    raw_cues: Any = doc.get("cues") or ()
    for i, raw in enumerate(raw_cues):
        if not isinstance(raw, Mapping):
            continue
        eff_key = str(raw["effect_id"]) if raw.get("effect_id") in effects else ""
        eff = _effect_blueprint(effects[eff_key]) if eff_key else _effect_blueprint(raw)
        ev = {**eff, **{k: v for k, v in raw.items() if k not in ("effect_id", "rack_id", "slot", "vdl")}}
        ev["time"] = float(ev.get("time", 0.0)) + offset_s
        rack_key = str(raw.get("rack_id") or "")
        if rack_key in racks and "position" not in raw:
            slots = racks[rack_key]
            pos, tilt = slots[int(raw.get("slot", 0)) % len(slots)]
            ev["position"] = pos
            ev.setdefault("angle_deg", tilt)
        ev.setdefault("id", f"cue.{i + 1}")
        events.append(ev)

    raw_salvos: Any = doc.get("salvos") or ()
    for idx, salvo in enumerate(raw_salvos):
        if not isinstance(salvo, Mapping):
            continue
        mode = str(salvo.get("mode") or "simultaneous")
        if mode not in SALVO_MODES:
            raise ValueError(f"Unsupported salvo mode: {mode!r}")
        s_eff_key = str(salvo["effect_id"]) if salvo.get("effect_id") in effects else ""
        base_eff = _effect_blueprint(effects[s_eff_key]) if s_eff_key else _effect_blueprint(salvo)
        s_rack_key = str(salvo.get("rack_id") or "")
        slots = racks.get(s_rack_key, [([0.0, 0.0, 0.0], [0.0, 0.0, 0.0])])
        raw_cnt = salvo.get("count")
        count = int(raw_cnt) if raw_cnt is not None else len(slots)
        raw_interval = salvo.get("interval_s")
        interval = max(0.0, float(raw_interval) if raw_interval is not None else 0.08)
        raw_spread = salvo.get("angle_spread_deg")
        spread_deg = float(raw_spread) if raw_spread is not None else (35.0 if mode == "fan" else 0.0)
        t0 = float(salvo.get("time", 0.0)) + offset_s
        for step, (slot_idx, dt) in enumerate(_salvo_timing_steps(count, mode, interval)):
            pos, tilt = slots[slot_idx % len(slots)]
            frac = (slot_idx / max(1, count - 1) - 0.5) if count > 1 else 0.0
            ang = [tilt[0], tilt[1], tilt[2] + frac * spread_deg]
            ev = {
                **base_eff,
                **{k: v for k, v in salvo.items() if k in ("pattern", "color", "color_end", "height_m")},
                "id": f"salvo.{idx + 1}.{step + 1}",
                "time": t0 + dt,
                "position": list(pos),
                "angle_deg": ang,
            }
            events.append(ev)

    raw_smoke_scale = atmo.get("smoke_scale")
    raw_flash_scale = atmo.get("flash_scale")
    smoke_scale = float(raw_smoke_scale) if raw_smoke_scale is not None else 1.0
    flash_scale = float(raw_flash_scale) if raw_flash_scale is not None else 1.0
    if smoke_scale != 1.0 or flash_scale != 1.0:
        for ev in events:
            if "smoke_density" in ev:
                ev["smoke_density"] = max(0.0, min(2.0, float(ev["smoke_density"]) * smoke_scale))
            if "flash_intensity" in ev:
                ev["flash_intensity"] = max(0.0, min(10.0, float(ev["flash_intensity"]) * flash_scale))

    return {
        "format": "qfpyro",
        "version": "1.0",
        "name": str(doc.get("name") or meta.get("title") or "QFPYRO Show"),
        "duration_s": duration_s,
        "coordinates": doc.get("coordinates", "RH_Y_UP_METERS"),
        "events": events,
    }


def _srgb_lin(hex_color: str) -> list[float]:
    if not _HEX_RE.fullmatch(hex_color):
        raise ValueError(f"Invalid QFPYRO hex color: {hex_color!r}")
    out: list[float] = []
    for i in (1, 3, 5):
        c = int(hex_color[i : i + 2], 16) / 255.0
        out.append(round(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4, 5))
    return out


def _clamp_num(val: Any, lo: float, hi: float, name: str) -> float:
    f = _finite_number(val, msg=f"QFPYRO {name} must be finite")
    if not lo <= f <= hi:
        raise ValueError(f"QFPYRO {name}={f} outside [{lo}, {hi}]")
    return f


def compile_qfpyro_to_e3d_visual(
    doc: Mapping[str, Any],
    *,
    schema_path: Path | str | None = None,
    extended_events: bool = True,
) -> tuple[bytes, int, str, int]:
    """Validate QFPYRO JSON and compile into `(e3d_visual_bytes, duration_us, title, event_count)`."""
    validate_qfpyro_schema(doc, schema_path=schema_path)
    flat = flatten_qfpyro_doc(doc)
    raw_events = flat.get("events")
    if not isinstance(raw_events, list) or not raw_events:
        raise ValueError("QFPYRO show produced zero fireworks events")

    inferred_dur = max(float(ev.get("time", 0.0)) + float(ev.get("duration_s", 3.6)) + 1.0 for ev in raw_events)
    raw_dur_s = flat.get("duration_s")
    dur_s = _clamp_num(raw_dur_s if raw_dur_s is not None else inferred_dur, 0.01, 86_400.0, "duration_s")
    end_us = min(PROJECT_END_US, max(1, round(dur_s * _QFPYRO_TIMEBASE)))

    compiled: list[dict[str, Any]] = []
    for idx, raw_ev in enumerate(raw_events):
        pat = str(raw_ev.get("pattern") or "peony")
        if pat not in QFPYRO_PATTERN_SET:
            raise ValueError(f"Unknown QFPYRO pattern: {pat!r}")
        style = _PATTERN_STYLES[pat]
        ev_id = str(raw_ev.get("id") or f"ev.{idx + 1}")
        t_s = _clamp_num(raw_ev.get("time", 0.0), 0.0, dur_s, "time")
        color = str(raw_ev.get("color") or "#ffbb33")
        color_end = str(raw_ev.get("color_end") or color)
        pos_raw = raw_ev.get("position") or [0.0, 0.0, 0.0]
        ang_raw = raw_ev.get("angle_deg") or [0.0, 0.0, 0.0]
        pos = [_clamp_num(pos_raw[k], -5000.0, 5000.0, "position") for k in range(3)]
        ang = [_clamp_num(ang_raw[k], -180.0, 180.0, "angle_deg") for k in range(3)]
        height_m = _clamp_num(raw_ev.get("height_m", 0.0 if pat in _STAGE_GROUND else 18.0), 0.0, 500.0, "height_m")
        ev_dur_s = _clamp_num(raw_ev.get("duration_s", style.life_s), 0.05, 60.0, "duration_s")
        count = int(_clamp_num(raw_ev.get("count", style.count), 1, 5000, "count"))
        spread = _clamp_num(raw_ev.get("spread", style.spread), 0.0, 100.0, "spread")
        radius = _clamp_num(raw_ev.get("radius", style.radius), 0.005, 2.0, "radius")
        trail_s = _clamp_num(raw_ev.get("trail_seconds", style.trail_s), 0.0, 5.0, "trail_seconds")
        drag = _clamp_num(raw_ev.get("drag", style.drag), 0.0, 10.0, "drag")
        glitter = _clamp_num(raw_ev.get("glitter", style.glitter), 0.0, 2.0, "glitter")
        smoke = _clamp_num(raw_ev.get("smoke_density", style.smoke_density), 0.0, 2.0, "smoke_density")
        flash = _clamp_num(raw_ev.get("flash_intensity", style.flash_intensity), 0.0, 10.0, "flash_intensity")
        sub_cnt = int(_clamp_num(raw_ev.get("sub_burst_count", style.sub_burst_count), 0, 16, "sub_burst_count"))
        sub_del = _clamp_num(raw_ev.get("sub_burst_delay", style.sub_burst_delay), 0.0, 5.0, "sub_burst_delay")
        strobe_hz = _clamp_num(raw_ev.get("strobe_hz", style.strobe_hz), 0.0, 60.0, "strobe_hz")
        ring_axis = [float(v) for v in (raw_ev.get("ring_axis") or [0.0, 0.0, 1.0])[:3]]
        seed = int(_clamp_num(raw_ev.get("seed", idx + 1), 1, 2_147_483_647, "seed"))

        start = min(end_us - 1, round(t_s * _QFPYRO_TIMEBASE))
        dur = max(1, min(round(ev_dur_s * _QFPYRO_TIMEBASE), end_us - start))
        px, py, pz = pos
        is_ground = pat in _STAGE_GROUND or height_m <= 0.5
        rise_us = 0 if is_ground else min(_RISE_US, end_us - start)
        if rise_us > 0 and start + rise_us < end_us:
            vy = (height_m * _QFPYRO_TIMEBASE) / rise_us
            compiled.append(
                {
                    "id": f"{ev_id}.rise",
                    "start": start,
                    "duration": rise_us,
                    "origin": [px, py, pz],
                    "velocity": [0.0, vy, 0.0],
                    "acceleration": [0.0, -3.0, 0.0],
                    "emission": [3.2, 2.0, 0.45],
                    "radius": 0.045,
                    "spread": 0.35,
                    "trail_seconds": 0.14,
                    "seed": seed,
                    "count": 4,
                }
            )
            start += rise_us
            py += height_m
            dur = max(1, min(dur, end_us - start))

        vx = math.sin(math.radians(ang[2])) * 14.0
        vz = math.sin(math.radians(ang[0])) * 14.0
        burst: dict[str, Any] = {
            "id": ev_id,
            "start": start,
            "duration": dur,
            "origin": [px, py, pz],
            "velocity": [vx, 22.0, vz] if is_ground else [0.0, 0.0, 0.0],
            "acceleration": [0.0, -6.0, 0.0],
            "emission": _srgb_lin(color),
            "radius": radius,
            "spread": spread,
            "trail_seconds": trail_s,
            "seed": seed,
            "count": count,
        }
        if extended_events:
            burst.update(
                {
                    "pattern": pat,
                    "color_end": _srgb_lin(color_end),
                    "drag": drag,
                    "glitter": glitter,
                    "smoke_density": smoke,
                    "flash_intensity": flash,
                    "sub_burst_count": sub_cnt,
                    "sub_burst_delay": sub_del,
                    "ring_axis": ring_axis,
                    "strobe_hz": strobe_hz,
                }
            )
        compiled.append(burst)

    pkg = {
        "format": "e3d.visual",
        "version": "1.0",
        "timebase": _QFPYRO_TIMEBASE,
        "duration": end_us,
        "coordinates": "RH_Y_UP_METERS",
        "color": "LINEAR_BT709",
        "tracks": [
            {
                "id": "fireworks.qfpyro",
                "kind": "firework_visual",
                "events": sorted(compiled, key=lambda e: int(e["start"])),
            }
        ],
        "textures": [],
        "surfaces": [],
    }
    encoded = json.dumps(pkg, allow_nan=False, separators=(",", ":")).encode("utf-8")
    return encoded, end_us, str(flat["name"]), len(raw_events)


class QfpyroCodec:
    """Headless QFPYRO v1.0 firework choreography codec implementing `IFormatCodec`."""

    _DESCRIPTOR: Final[CodecDescriptor] = CodecDescriptor(
        codec_id="qfpyro",
        display_name="QFPYRO Firework Choreography (.qfpyro.json)",
        extensions=(".qfpyro", ".qfpyro.json", ".json"),
        can_import=True,
        can_export=True,
        media_type="application/json",
    )

    @property
    def descriptor(self) -> CodecDescriptor:
        return self._DESCRIPTOR

    def sniff(self, header_bytes: bytes, filename: str = "") -> bool:
        low = filename.lower()
        if low.endswith((".qfpyro", ".qfpyro.json")):
            return True
        return b'"format"' in header_bytes[:512] and b'"qfpyro"' in header_bytes[:512]

    def decode(
        self,
        source: bytes,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        opts = options or {}
        if len(source) > MAX_VISUAL_BYTES:
            raise ValueError("QFPYRO payload exceeds 64 MiB limit")
        raw_doc = json.loads(
            source.decode("utf-8-sig"),
            object_pairs_hook=_unique_object,
            parse_constant=_nonfinite_json,
        )
        if not isinstance(raw_doc, dict):
            raise ValueError("QFPYRO root must be a JSON object")

        e3d_bytes, duration_us, title, event_count = compile_qfpyro_to_e3d_visual(
            raw_doc,
            schema_path=opts.get("schema_path"),
            extended_events=bool(opts.get("extended_events", True)),
        )
        digest = hashlib.sha256(e3d_bytes).hexdigest()
        asset_id = f"qfpyro-{digest[:16]}"
        asset = VisualMediaAsset(
            id=asset_id,
            kind=TrackKind.FIREWORK,
            name=title[:128],
            format="e3d.visual",
            sha256=digest,
            duration_us=duration_us,
            inline_json=e3d_bytes.decode("utf-8"),
        )
        clip = VisualMediaClip(
            id=f"clip-{digest[:12]}",
            asset_id=asset_id,
            start_us=0,
            duration_us=duration_us,
        )
        vtrack = VisualMediaTrack(
            id="visual.firework",
            kind=TrackKind.FIREWORK,
            name="Firework Visual",
            clips=(clip,),
        )
        vmedia = ProgrammeVisualMedia(version=1, assets=(asset,), tracks=(vtrack,))
        vmedia.validate()

        prog = TimelineProgram(id="prog_qfpyro", name=title, visual_media=vmedia)
        doc = ProjectDocument(
            metadata=ProjectMetadata(name=title, current_program_id=prog.id),
            programs=(prog,),
        )
        return CodecImportResult(
            document=doc,
            imported_tracks=1,
            metadata={
                "diagnostics": [f"Validated & compiled QFPYRO show {title!r} ({event_count} events)"],
                "format": "qfpyro",
                "version": "1.0",
                "event_count": event_count,
                "duration_us": duration_us,
            },
        )

    def encode(
        self,
        document: ProjectDocument,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult:
        fw_asset: VisualMediaAsset | None = None
        for prog in document.programs:
            for asset in prog.visual_media.assets:
                if asset.kind == TrackKind.FIREWORK and asset.inline_json:
                    fw_asset = asset
                    break
            if fw_asset is not None:
                break

        if fw_asset is None:
            raise ValueError("ProjectDocument contains no inline FIREWORK visual asset to export as QFPYRO")

        pkg = json.loads(fw_asset.inline_json)
        timebase = float(pkg.get("timebase") or _QFPYRO_TIMEBASE)
        duration_s = max(0.1, round(fw_asset.duration_us / 1_000_000.0, 4))
        tracks = pkg.get("tracks") or []
        raw_events = tracks[0].get("events") if tracks else []
        rise_by_id: dict[str, Mapping[str, Any]] = {}
        for ev in raw_events:
            ev_id = str(ev.get("id") or "")
            if ev_id.endswith(".rise"):
                rise_by_id[ev_id[:-5]] = ev

        events_out: list[dict[str, Any]] = []
        for idx, ev in enumerate(raw_events):
            ev_id = str(ev.get("id") or f"ev.{idx + 1}")
            if ev_id.endswith(".rise"):
                continue
            events_out.append(_export_qfpyro_event(ev, ev_id, rise_by_id.get(ev_id), timebase, duration_s))
        if not events_out:
            events_out.append(
                {"id": "ev.1", "time": 0.0, "pattern": "peony", "color": "#ffcc33", "position": [0.0, 18.0, 0.0]}
            )

        qfpyro_doc = {
            "format": "qfpyro",
            "version": "1.0",
            "name": (fw_asset.name or document.metadata.name or "QFPYRO Show")[:128],
            "duration_s": duration_s,
            "coordinates": "RH_Y_UP_METERS",
            "events": events_out,
        }
        validate_qfpyro_schema(qfpyro_doc)
        payload = json.dumps(qfpyro_doc, allow_nan=False, indent=2, ensure_ascii=False).encode("utf-8")
        return CodecExportResult(
            payload=payload,
            byte_count=len(payload),
            sha256_hex=hashlib.sha256(payload).hexdigest(),
        )


_QFPYRO_FLOAT_CLAMPS: Final[tuple[tuple[str, float, float], ...]] = (
    ("spread", 0.0, 100.0),
    ("radius", 0.005, 2.0),
    ("trail_seconds", 0.0, 5.0),
    ("drag", 0.0, 10.0),
    ("glitter", 0.0, 2.0),
    ("smoke_density", 0.0, 2.0),
    ("flash_intensity", 0.0, 10.0),
    ("sub_burst_delay", 0.0, 5.0),
    ("strobe_hz", 0.0, 60.0),
)


def _export_qfpyro_event(
    ev: Mapping[str, Any],
    ev_id: str,
    rise_ev: Mapping[str, Any] | None,
    timebase: float,
    duration_s: float,
) -> dict[str, Any]:
    em = ev.get("emission") or [1.0, 0.8, 0.2]
    burst_origin = [float(v) for v in (ev.get("origin") or [0.0, 0.0, 0.0])[:3]]
    if rise_ev is not None:
        launch_start = float(rise_ev.get("start", ev.get("start", 0)))
        launch_pos = [float(v) for v in (rise_ev.get("origin") or burst_origin)[:3]]
        height_m = max(0.0, min(500.0, round(burst_origin[1] - launch_pos[1], 4)))
    else:
        launch_start = float(ev.get("start", 0))
        launch_pos = burst_origin
        height_m = 0.0

    launch_time = max(0.0, min(duration_s, round(launch_start / timebase, 4)))
    out: dict[str, Any] = {
        "id": ev_id[:64],
        "time": launch_time,
        "pattern": str(ev.get("pattern") or "peony"),
        "color": _linear_to_srgb_hex(em),
        "position": launch_pos,
        "height_m": height_m,
        "duration_s": max(0.05, min(60.0, round(float(ev.get("duration", 2_000_000)) / timebase, 4))),
        "count": max(1, min(5000, int(ev.get("count", 240)))),
    }
    if "color_end" in ev and isinstance(ev["color_end"], (list, tuple)):
        out["color_end"] = _linear_to_srgb_hex(ev["color_end"])
    for key, lo, hi in _QFPYRO_FLOAT_CLAMPS:
        if key in ev and ev[key] is not None:
            out[key] = max(lo, min(hi, float(ev[key])))
    if "sub_burst_count" in ev and ev["sub_burst_count"] is not None:
        out["sub_burst_count"] = max(0, min(16, int(ev["sub_burst_count"])))
    if "ring_axis" in ev and isinstance(ev["ring_axis"], (list, tuple)) and len(ev["ring_axis"]) >= 3:
        out["ring_axis"] = [float(v) for v in ev["ring_axis"][:3]]
    if "seed" in ev and ev["seed"] is not None:
        out["seed"] = max(1, min(2_147_483_647, int(ev["seed"])))
    return out


def _linear_to_srgb_hex(rgb: Sequence[float]) -> str:
    comps: list[int] = []
    for c in list(rgb)[:3]:
        v = max(0.0, float(c))
        srgb = v * 12.92 if v <= 0.0031308 else 1.055 * (v ** (1.0 / 2.4)) - 0.055
        comps.append(max(0, min(255, round(srgb * 255.0))))
    return f"#{comps[0]:02x}{comps[1]:02x}{comps[2]:02x}"


__all__ = [
    "QFPYRO_PATTERNS",
    "QFPYRO_PATTERN_SET",
    "QFPYRO_V1_SCHEMA",
    "SALVO_MODES",
    "DdsfCodec",
    "QfpyroCodec",
    "compile_ddsf_to_e3d_visual",
    "compile_qfpyro_to_e3d_visual",
    "flatten_qfpyro_doc",
    "parse_vdl_description",
    "validate_qfpyro_schema",
]
