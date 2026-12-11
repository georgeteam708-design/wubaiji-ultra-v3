"""Headless OpenTimelineIO (`.otio`) interchange codec implementing `IFormatCodec`.

Zero Qt imports, zero UI dialogs. Enforces strict security validation on import:
  - Rejects duplicate JSON keys, non-finite constants (`NaN`/`Infinity`), and 64-bit overflow
  - Caps recursion nesting at depth 96 and file size at 16 MiB
  - Rejects `OTIO_REF` indirections and any schema outside the editorial allowlist
  - Rejects control chars, `data:`/`javascript:`/`vbscript:`, and hostless `http`/`https` URIs
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable, Mapping, Sequence
from math import isfinite
from typing import Any, Final
from urllib.parse import urlsplit

import opentimelineio as otio

from wubaiji.domain.enums import TrackKind
from wubaiji.domain.project import ProjectDocument, ProjectMetadata
from wubaiji.domain.timeline import (
    Clip,
    ClipMetadata,
    ClipTiming,
    TimelineMarker,
    TimelineProgram,
    Track,
)
from wubaiji.ports.registries import CodecDescriptor, CodecExportResult, CodecImportResult

NAMESPACE: Final[str] = "wubaiji.timeline"
MAX_OTIO_BYTES: Final[int] = 16 * 1024 * 1024
MAX_JSON_DEPTH: Final[int] = 96

ALLOWED_OTIO_SCHEMAS: Final[frozenset[str]] = frozenset(
    {
        "Timeline.1",
        "Stack.1",
        "Track.1",
        "Clip.1",
        "Clip.2",
        "Gap.1",
        "Marker.1",
        "Marker.2",
        "RationalTime.1",
        "TimeRange.1",
        "TimeTransform.1",
        "Box2d.1",
        "V2d.1",
        "Color.1",
        "ExternalReference.1",
        "MissingReference.1",
        "ImageSequenceReference.1",
        "GeneratorReference.1",
        "Effect.1",
        "TimeEffect.1",
        "LinearTimeWarp.1",
        "FreezeFrame.1",
        "Transition.1",
    }
)

MARKER_COLORS: Final[dict[str, str]] = {
    "RED": "#E86565",
    "PINK": "#E473A7",
    "ORANGE": "#EF994B",
    "YELLOW": "#E4C15F",
    "GREEN": "#65C58E",
    "CYAN": "#55B9C3",
    "BLUE": "#6E98D3",
    "PURPLE": "#A482C9",
    "MAGENTA": "#C878C3",
    "WHITE": "#FFFFFF",
    "BLACK": "#000000",
}


class OtioInterchangeError(ValueError):
    """Raised when an OTIO document fails editorial or security validation."""


def _unique_members(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, item in pairs:
        if key in out:
            raise OtioInterchangeError(f"Duplicate JSON member: {key!r}")
        out[key] = item
    return out


def _reject_constant(token: str) -> Any:
    raise OtioInterchangeError(f"Non-finite JSON constant: {token}")


def _validate_number(value: Any) -> None:
    if type(value) is float and not isfinite(value):
        raise OtioInterchangeError("Non-finite OTIO number")
    if type(value) is int and not (-(1 << 63) <= value < (1 << 63)):
        raise OtioInterchangeError("OTIO integer exceeds 64-bit signed range")


def _validate_rational_time(obj: Mapping[str, Any]) -> None:
    rate, position = obj.get("rate"), obj.get("value")
    if (
        type(rate) not in (int, float)
        or type(position) not in (int, float)
        or not isinstance(rate, (int, float))
        or isinstance(rate, bool)
        or rate <= 0
    ):
        raise OtioInterchangeError("Invalid RationalTime rate or value")
    _validate_number(rate)
    _validate_number(position)


def _validate_reference(reference: Any) -> None:
    if type(reference) is not str or any(ord(ch) < 32 or ord(ch) == 127 for ch in reference):
        raise OtioInterchangeError("Invalid media reference string")
    try:
        parts = urlsplit(reference)
    except ValueError as exc:
        raise OtioInterchangeError("Malformed media reference URI") from exc
    scheme = parts.scheme.lower()
    if scheme in {"data", "javascript", "vbscript"}:
        raise OtioInterchangeError(f"Disallowed media reference scheme: {scheme}")
    if scheme in {"http", "https"} and not parts.netloc:
        raise OtioInterchangeError(f"Remote URI missing host: {reference!r}")


def _validate_serialized_object(obj: Mapping[str, Any]) -> None:
    if "OTIO_REF" in obj:
        raise OtioInterchangeError("Serialized OTIO_REF references are disallowed")
    if "OTIO_SCHEMA" in obj:
        schema = obj["OTIO_SCHEMA"]
        if type(schema) is not str or schema not in ALLOWED_OTIO_SCHEMAS:
            raise OtioInterchangeError(f"Unsupported OTIO schema: {schema!r}")
        if schema == "RationalTime.1":
            _validate_rational_time(obj)
        elif schema == "ExternalReference.1":
            _validate_reference(obj.get("target_url", ""))
        elif schema == "ImageSequenceReference.1":
            _validate_reference(obj.get("target_url_base", ""))

    metadata = obj.get("metadata")
    if type(metadata) is dict and NAMESPACE in metadata and type(metadata[NAMESPACE]) is not dict:
        raise OtioInterchangeError(f"Invalid metadata namespace {NAMESPACE!r}: expected dict")


def _validate_tree(value: Any, depth: int = 0) -> None:
    if depth > MAX_JSON_DEPTH:
        raise OtioInterchangeError(f"OTIO JSON nesting exceeds limit ({MAX_JSON_DEPTH})")
    children: Iterable[Any]
    if type(value) is dict:
        _validate_serialized_object(value)
        children = value.values()
    elif type(value) is list:
        children = value
    else:
        _validate_number(value)
        return
    for item in children:
        _validate_tree(item, depth + 1)


def validate_and_load_otio_text(text: str) -> otio.schema.Timeline:
    """Strictly validate raw OTIO JSON text and deserialize into `otio.schema.Timeline`."""
    try:
        document = json.loads(text, object_pairs_hook=_unique_members, parse_constant=_reject_constant)
    except (ValueError, RecursionError) as exc:
        raise OtioInterchangeError(f"Invalid OTIO JSON: {exc}") from exc
    if type(document) is not dict or document.get("OTIO_SCHEMA") != "Timeline.1":
        raise OtioInterchangeError("Expected an OTIO Timeline.1 root object")
    _validate_tree(document)
    try:
        timeline = otio.core.deserialize_json_from_string(text)
    except (ValueError, RuntimeError, otio.exceptions.OTIOError) as exc:
        raise OtioInterchangeError(f"OTIO deserialization failed: {exc}") from exc
    if not isinstance(timeline, otio.schema.Timeline):
        raise OtioInterchangeError("Deserialized root is not an OTIO Timeline")
    return timeline


def _finite_number(value: Any, *, positive: bool = False) -> float:
    if type(value) not in (int, float) or not isfinite(value) or value < 0 or (positive and value == 0):
        raise OtioInterchangeError(f"Invalid timeline number: {value!r}")
    return float(value)


def _is_hex_rgb(value: str) -> bool:
    return len(value) == 7 and value.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in value[1:])


def _normalize_marker_color(raw: str) -> tuple[str, str]:
    """Normalize a marker color (hex `#RRGGBB`, `#RGB`, or OTIO named color) to `(otio_name, #RRGGBB)`."""
    text = str(raw or "").strip()
    if not text:
        return "WHITE", "#FFFFFF"
    upper = text.upper()
    if upper in MARKER_COLORS:
        return upper, MARKER_COLORS[upper]
    if _is_hex_rgb(text):
        return "WHITE", text
    if len(text) == 4 and text.startswith("#") and all(c in "0123456789abcdefABCDEF" for c in text[1:]):
        return "WHITE", "#" + "".join(ch * 2 for ch in text[1:])
    return "WHITE", "#FFFFFF"


def _extract_marker(source: Any) -> TimelineMarker:
    ns = source.metadata.get(NAMESPACE, {})
    raw_color = str(ns.get("rgb", MARKER_COLORS.get(str(source.color), "#FFFFFF"))).strip()
    color = MARKER_COLORS.get(raw_color.upper(), raw_color)
    if not _is_hex_rgb(color):
        raise OtioInterchangeError(f"Invalid marker RGB metadata: {raw_color!r}")
    t_sec = _finite_number(source.marked_range.start_time.to_seconds())
    return TimelineMarker(t=t_sec, text=str(source.name or ""), color=color)


def _ordered_lanes(clips: Sequence[Clip]) -> list[list[Clip]]:
    lanes: list[tuple[float, list[Clip]]] = []
    for clip in sorted(clips, key=lambda c: (c.timing.start_time, c.id)):
        start = _finite_number(clip.timing.start_time)
        duration = _finite_number(clip.timing.duration)
        placed = False
        for idx, (end_t, lane_clips) in enumerate(lanes):
            if end_t <= start + 1e-9:
                lane_clips.append(clip)
                lanes[idx] = (start + duration, lane_clips)
                placed = True
                break
        if not placed:
            lanes.append((start + duration, [clip]))
    return [items for _, items in lanes] or [[]]


def _rational(seconds: float, rate: float) -> otio.opentime.RationalTime:
    r = _finite_number(rate, positive=True)
    return otio.opentime.RationalTime(_finite_number(_finite_number(seconds) * r), r)


def _time_range(start: float, duration: float, rate: float) -> otio.opentime.TimeRange:
    return otio.opentime.TimeRange(_rational(start, rate), _rational(duration, rate))


class OtioCodec:
    """OpenTimelineIO (`.otio`) editorial timeline codec implementing `IFormatCodec`."""

    _DESCRIPTOR: Final[CodecDescriptor] = CodecDescriptor(
        codec_id="otio",
        display_name="OpenTimelineIO (.otio)",
        extensions=(".otio",),
        can_import=True,
        can_export=True,
        media_type="application/vnd.opentimelineio+json",
    )

    @property
    def descriptor(self) -> CodecDescriptor:
        return self._DESCRIPTOR

    def sniff(self, header_bytes: bytes, filename: str = "") -> bool:
        if filename.lower().endswith(".otio"):
            return True
        return b'"OTIO_SCHEMA"' in header_bytes[:512] and b'"Timeline.1"' in header_bytes[:512]

    def decode(
        self,
        source: bytes,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecImportResult:
        opts = options or {}
        fallback_rate = float(opts.get("fallback_rate", 25.0))
        if len(source) > MAX_OTIO_BYTES:
            raise OtioInterchangeError(f"OTIO payload exceeds budget ({len(source)} > {MAX_OTIO_BYTES})")
        try:
            text = source.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise OtioInterchangeError("OTIO payload must be valid UTF-8") from exc

        timeline = validate_and_load_otio_text(text)

        ns_root = timeline.metadata.get(NAMESPACE, {})
        if "timebase" in ns_root:
            rate = _finite_number(ns_root["timebase"], positive=True)
        elif timeline.global_start_time is not None:
            rate = _finite_number(timeline.global_start_time.rate, positive=True)
        else:
            dur = timeline.duration()
            rate = _finite_number(dur.rate if dur.value else fallback_rate, positive=True)

        if timeline.tracks.source_range is not None:
            raise OtioInterchangeError("Trimmed root stacks are unsupported")

        tracks: list[Track] = []
        missing_media = 0
        unresolved_media = 0

        for tr_idx, otio_track in enumerate(timeline.tracks):
            if not isinstance(otio_track, otio.schema.Track) or otio_track.source_range is not None:
                raise OtioInterchangeError("Nested or trimmed tracks are unsupported")
            track_id = f"otio_tr_{tr_idx}_{uuid.uuid5(uuid.NAMESPACE_OID, otio_track.name or str(tr_idx)).hex[:8]}"
            clips: list[Clip] = []
            for cl_idx, item in enumerate(otio_track):
                if isinstance(item, otio.schema.Gap):
                    continue
                if not isinstance(item, otio.schema.Clip):
                    raise OtioInterchangeError(f"Unsupported OTIO track item: {type(item).__name__}")
                span = otio_track.range_of_child(item)
                start_s = _finite_number(span.start_time.to_seconds())
                dur_s = _finite_number(span.duration.to_seconds())
                media = item.media_reference
                absent = media is None or isinstance(media, otio.schema.MissingReference)
                if media is not None and isinstance(media, otio.schema.ExternalReference) and not media.target_url:
                    absent = True
                if absent:
                    missing_media += 1
                else:
                    unresolved_media += 1
                clips.append(
                    Clip(
                        id=f"otio_cl_{tr_idx}_{cl_idx}",
                        track_id=track_id,
                        timing=ClipTiming(start_time=start_s, duration=max(0.01, dur_s)),
                        metadata=ClipMetadata(label=str(item.name or f"Clip {cl_idx + 1}")),
                    )
                )
            tracks.append(
                Track(
                    id=track_id,
                    name=str(otio_track.name or f"Track {tr_idx + 1}"),
                    kind=TrackKind.DMX,
                    universes=(),
                    clips=tuple(clips),
                    muted=True,
                )
            )

        markers = tuple(sorted((_extract_marker(m) for m in timeline.tracks.markers), key=lambda mk: mk.t))
        prog_id = str(ns_root.get("programme_id") or f"otio_prog_{uuid.uuid4().hex[:8]}")
        audio_ref = ns_root.get("audio_reference") if isinstance(ns_root.get("audio_reference"), Mapping) else {}

        audio_clip_raw = audio_ref.get("clip_state")
        audio_clip_state = dict(audio_clip_raw) if isinstance(audio_clip_raw, Mapping) else {}
        program = TimelineProgram(
            id=prog_id,
            name=str(timeline.name or "OTIO Timeline"),
            light_enabled=False,
            audio_path=str(audio_ref.get("target_url") or ""),
            audio_clip_state=audio_clip_state,
            tracks=tuple(tracks),
            otio_source={
                "raw_text": text,
                "timebase": rate,
                "missing_media": missing_media,
                "unresolved_media": unresolved_media,
            },
        )
        doc = ProjectDocument(
            metadata=ProjectMetadata(name=program.name, current_program_id=prog_id),
            markers=markers,
            tracks=tuple(tracks),
            programs=(program,),
        )
        return CodecImportResult(
            document=doc,
            imported_tracks=len(tracks),
            metadata={
                "diagnostics": [
                    f"Imported OTIO timeline {program.name!r} ({len(tracks)} track(s), {len(markers)} marker(s))"
                ],
                "format": "otio",
                "timebase": rate,
                "missing_media": missing_media,
                "unresolved_media": unresolved_media,
            },
        )

    def encode(
        self,
        document: ProjectDocument,
        *,
        options: Mapping[str, Any] | None = None,
    ) -> CodecExportResult:
        opts = options or {}
        rate = float(opts.get("rate", 25.0))
        program = document.active_program()
        tracks = program.tracks if program is not None else document.tracks
        prog_name = program.name if program is not None else (document.metadata.name or "Wubaiji Timeline")
        prog_id = program.id if program is not None else "prog_main"

        ns_meta: dict[str, Any] = {"timebase": rate, "programme_id": prog_id}
        if program is not None and program.audio_path:
            ns_meta["audio_reference"] = {
                "target_url": program.audio_path,
                "clip_state": dict(program.audio_clip_state),
            }

        timeline = otio.schema.Timeline(
            name=prog_name,
            global_start_time=_rational(0.0, rate),
            metadata={NAMESPACE: ns_meta},
        )

        for track in tracks:
            for lane_idx, lane_clips in enumerate(_ordered_lanes(track.clips)):
                lane = otio.schema.Track(
                    name=track.name,
                    kind="Video",
                    metadata={NAMESPACE: {"track_id": track.id, "lane": lane_idx}},
                )
                pos = 0.0
                for clip in lane_clips:
                    start = clip.timing.start_time
                    dur = clip.timing.duration
                    if start > pos + 1e-9:
                        lane.append(otio.schema.Gap(duration=_rational(start - pos, rate)))
                    lane.append(
                        otio.schema.Clip(
                            name=clip.metadata.label or clip.id,
                            source_range=_time_range(0.0, dur, rate),
                            media_reference=otio.schema.MissingReference(),
                            metadata={NAMESPACE: {"clip_id": clip.id}},
                        )
                    )
                    pos = start + dur
                timeline.tracks.append(lane)

        for marker in document.markers:
            otio_color, rgb_hex = _normalize_marker_color(marker.color)
            timeline.tracks.markers.append(
                otio.schema.Marker(
                    name=marker.text,
                    marked_range=_time_range(marker.t, 0.0, rate),
                    color=otio_color,
                    metadata={NAMESPACE: {"rgb": rgb_hex}},
                )
            )

        serialized = otio.core.serialize_json_to_string(timeline)
        payload = serialized.encode("utf-8")
        return CodecExportResult(
            payload=payload,
            byte_count=len(payload),
            sha256_hex=hashlib.sha256(payload).hexdigest(),
        )


__all__ = [
    "ALLOWED_OTIO_SCHEMAS",
    "MARKER_COLORS",
    "NAMESPACE",
    "OtioCodec",
    "OtioInterchangeError",
    "validate_and_load_otio_text",
]
