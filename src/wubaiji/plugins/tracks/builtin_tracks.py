"""Polymorphic ITrackTypePlugin implementations for all 8 track kinds + lossless legacy conversion.

Eliminates legacy string-prefix fake objects (`vis:{kind}:{id}`, `vclip:{kind}:{tid}:{cid}`,
`kf:camera:{id}`, `kf:camera_switcher:{id}`) while supporting 100% lossless roundtrip mapping.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

import msgspec

from wubaiji.domain.enums import TrackKind
from wubaiji.domain.timeline import PROJECT_END_US, Clip, ClipMetadata, ClipVisualMediaRef, Track
from wubaiji.ports.registries import ITrackTypePlugin, hookimpl

BUILTIN_TRACK_KINDS: Final[tuple[TrackKind, ...]] = (
    TrackKind.DMX,
    TrackKind.AUDIO,
    TrackKind.DRONE,
    TrackKind.FIREWORK,
    TrackKind.VIDEO,
    TrackKind.LASER_PREVIEW,
    TrackKind.CAMERA,
    TrackKind.CAMERA_SWITCHER,
)

_LEGACY_KIND_TO_TRACK_KIND: Final[dict[str, TrackKind]] = {
    "dmx": TrackKind.DMX,
    "audio": TrackKind.AUDIO,
    "audio_mod": TrackKind.AUDIO_MOD,
    "folder": TrackKind.FOLDER,
    "drone": TrackKind.DRONE,
    "firework": TrackKind.FIREWORK,
    "video": TrackKind.VIDEO,
    "laser": TrackKind.LASER_PREVIEW,
    "laser_preview": TrackKind.LASER_PREVIEW,
    "camera": TrackKind.CAMERA,
    "camera_switcher": TrackKind.CAMERA_SWITCHER,
}

_TRACK_KIND_TO_LEGACY_KIND: Final[dict[TrackKind, str]] = {
    TrackKind.DMX: "dmx",
    TrackKind.AUDIO: "audio",
    TrackKind.AUDIO_MOD: "audio_mod",
    TrackKind.FOLDER: "folder",
    TrackKind.DRONE: "drone",
    TrackKind.FIREWORK: "firework",
    TrackKind.VIDEO: "video",
    TrackKind.LASER_PREVIEW: "laser",
    TrackKind.CAMERA: "camera",
    TrackKind.CAMERA_SWITCHER: "camera_switcher",
}

_TRACK_DEFAULTS: Final[dict[TrackKind, tuple[str, str, bool, bool]]] = {
    # kind: (display_name, default_color, supports_dmx_output, supports_move_in_dry)
    TrackKind.DMX: ("DMX 灯光喷泉轨", "#4A90D9", True, True),
    TrackKind.AUDIO: ("音频参考轨", "#36B37E", False, False),
    TrackKind.DRONE: ("无人机编队轨", "#7C5CFF", False, False),
    TrackKind.FIREWORK: ("烟火燃放轨", "#FF6B35", False, False),
    TrackKind.VIDEO: ("视频媒体轨", "#2F7CF6", False, False),
    TrackKind.LASER_PREVIEW: ("激光预览轨", "#00C896", False, False),
    TrackKind.CAMERA: ("3D 摄像头轨", "#0E86D4", False, False),
    TrackKind.CAMERA_SWITCHER: ("切机位轨", "#9B51E0", False, False),
}

_AUXILIARY_TRACK_DEFAULTS: Final[dict[TrackKind, tuple[str, str]]] = {
    TrackKind.AUDIO_MOD: ("音频调制轨", "#00BFA5"),
    TrackKind.FOLDER: ("文件夹轨", "#64748B"),
}

_VISUAL_MEDIA_KINDS: Final[frozenset[TrackKind]] = frozenset(
    {TrackKind.DRONE, TrackKind.FIREWORK, TrackKind.VIDEO, TrackKind.LASER_PREVIEW}
)


class LegacyTrackIdRef(msgspec.Struct, frozen=True):
    """Structured parse result for legacy `vis:{kind}:{id}` or `kf:{kind}:{id}` track IDs."""

    kind: TrackKind
    raw_id: str
    prefix: str  # "" | "vis" | "kf"


class LegacyClipIdRef(msgspec.Struct, frozen=True):
    """Structured parse result for legacy `vclip:{kind}:{track_id}:{clip_id}` IDs."""

    kind: TrackKind
    track_id: str
    clip_id: str


def parse_legacy_track_id(track_id: str) -> LegacyTrackIdRef:
    """Parse any legacy fake-object track ID (`vis:...` / `kf:...`) or plain DMX track ID."""
    raw = str(track_id or "").strip()
    if raw.startswith("vis:"):
        parts = raw.split(":", 2)
        if len(parts) == 3 and parts[1] in _LEGACY_KIND_TO_TRACK_KIND and parts[2]:
            return LegacyTrackIdRef(kind=_LEGACY_KIND_TO_TRACK_KIND[parts[1]], raw_id=parts[2], prefix="vis")
    if raw.startswith("kf:"):
        parts = raw.split(":", 2)
        if len(parts) == 3 and parts[1] in ("camera", "camera_switcher") and parts[2]:
            return LegacyTrackIdRef(kind=_LEGACY_KIND_TO_TRACK_KIND[parts[1]], raw_id=parts[2], prefix="kf")
    return LegacyTrackIdRef(kind=TrackKind.DMX, raw_id=raw, prefix="")


def parse_legacy_clip_id(clip_id: str) -> LegacyClipIdRef | None:
    """Parse `vclip:{kind}:{track_id}:{clip_id}` into structured fields, or return None for DMX clips."""
    raw = str(clip_id or "").strip()
    if not raw.startswith("vclip:"):
        return None
    parts = raw.split(":", 3)
    if len(parts) != 4 or parts[1] not in _LEGACY_KIND_TO_TRACK_KIND:
        return None
    return LegacyClipIdRef(kind=_LEGACY_KIND_TO_TRACK_KIND[parts[1]], track_id=parts[2], clip_id=parts[3])


def to_legacy_track_id(track: Track) -> str:
    """Convert a structured Track back into its legacy prefix ID (or plain ID for DMX)."""
    if track.kind == TrackKind.DMX:
        return track.id
    if track.kind in (TrackKind.CAMERA, TrackKind.CAMERA_SWITCHER):
        legacy_kind = _TRACK_KIND_TO_LEGACY_KIND[track.kind]
        prefix = f"kf:{legacy_kind}:"
        return track.id if track.id.startswith(prefix) else f"{prefix}{track.id}"
    if track.kind in _TRACK_KIND_TO_LEGACY_KIND:
        legacy_kind = _TRACK_KIND_TO_LEGACY_KIND[track.kind]
        prefix = f"vis:{legacy_kind}:"
        return track.id if track.id.startswith(prefix) else f"{prefix}{track.id}"
    return track.id


def from_legacy_track_id(
    legacy_track_id: str,
    *,
    name: str = "",
    muted: bool = False,
    clips: Sequence[Clip] = (),
) -> Track:
    """Construct a structured Track from a legacy prefix ID (`vis:...`, `kf:...`, or plain DMX)."""
    ref = parse_legacy_track_id(legacy_track_id)
    aux = _AUXILIARY_TRACK_DEFAULTS.get(ref.kind)
    if aux is not None:
        default_name, default_color = aux
        return Track(
            id=ref.raw_id,
            name=name or default_name,
            kind=ref.kind,
            universes=(),
            color=default_color,
            muted=bool(muted),
            clips=tuple(clips),
        )
    plugin = BuiltinTrackPlugin(ref.kind)
    base = plugin.create_default_track(ref.raw_id, name or plugin.display_name)
    return msgspec.structs.replace(base, muted=bool(muted), clips=tuple(clips))


def to_legacy_clip_id(clip: Clip, track: Track | None = None) -> str:
    """Convert a structured Clip (with optional ClipVisualMediaRef) into legacy `vclip:...` or plain ID."""
    kind = clip.visual_media.media_kind if clip.visual_media is not None else None
    if kind is None and track is not None and track.kind != TrackKind.DMX:
        kind = track.kind
    if kind is None or kind == TrackKind.DMX:
        return clip.id
    legacy_kind = _TRACK_KIND_TO_LEGACY_KIND.get(kind, kind.value)
    track_ref = clip.track_id or (track.id if track is not None else "main")
    if clip.id.startswith("vclip:"):
        return clip.id
    return f"vclip:{legacy_kind}:{track_ref}:{clip.id}"


def from_legacy_clip_id(
    legacy_clip_id: str,
    *,
    start_time: float = 0.0,
    duration: float = 1.0,
    label: str = "",
    asset_id: str = "",
) -> Clip:
    """Construct a structured Clip from a legacy `vclip:{kind}:{track_id}:{clip_id}` or plain ID."""
    ref = parse_legacy_clip_id(legacy_clip_id)
    if ref is None:
        return Clip(id=str(legacy_clip_id))
    start_us = max(0, round(float(start_time) * 1_000_000.0))
    dur_us = max(1, round(float(duration) * 1_000_000.0))
    return Clip(
        id=ref.clip_id,
        track_id=ref.track_id,
        visual_media=ClipVisualMediaRef(
            media_kind=ref.kind,
            asset_id=asset_id or ref.clip_id,
            start_us=start_us,
            duration_us=dur_us,
        ),
        metadata=ClipMetadata(label=label),
    )


class BuiltinTrackPlugin:
    """Uniform polymorphic ITrackTypePlugin for one of the 8 canonical TrackKinds."""

    def __init__(self, kind: TrackKind) -> None:
        if kind not in _TRACK_DEFAULTS:
            raise ValueError(f"Unsupported builtin track kind: {kind!r}")
        self._kind = kind
        name, color, dmx_out, move_in_dry = _TRACK_DEFAULTS[kind]
        self._display_name = name
        self._default_color = color
        self._supports_dmx_output = dmx_out
        self._supports_move_in_dry = move_in_dry

    @property
    def track_kind(self) -> TrackKind:
        return self._kind

    @property
    def custom_kind_id(self) -> str:
        return ""

    @property
    def display_name(self) -> str:
        return self._display_name

    @property
    def supports_dmx_output(self) -> bool:
        return self._supports_dmx_output

    @property
    def supports_move_in_dry(self) -> bool:
        return self._supports_move_in_dry

    def create_default_track(self, track_id: str, name: str) -> Track:
        universes = (1,) if self._supports_dmx_output else ()
        return Track(
            id=track_id,
            name=name or self._display_name,
            kind=self._kind,
            universes=universes,
            color=self._default_color,
        )

    def validate_clip(self, track: Track, clip: Clip) -> tuple[str, ...]:
        errors: list[str] = []
        if track.kind != self._kind:
            errors.append(f"Track {track.id!r} kind {track.kind} does not match plugin kind {self._kind}")
        if clip.start_time < 0.0:
            errors.append(f"Clip {clip.id!r} start_time must be >= 0")
        if clip.duration < 0.0:
            errors.append(f"Clip {clip.id!r} duration must be >= 0")

        if self._kind == TrackKind.DMX:
            if clip.visual_media is not None and clip.visual_media.media_kind not in (None, TrackKind.DMX):
                errors.append(f"DMX track cannot host visual media clip kind {clip.visual_media.media_kind}")
            for uni in clip.clip_universes:
                if uni < 1:
                    errors.append(f"Clip {clip.id!r} universe must be >= 1, got {uni}")
        elif self._kind in _VISUAL_MEDIA_KINDS:
            if clip.duration <= 0.0 and (clip.visual_media is None or clip.visual_media.duration_us <= 0):
                errors.append(f"Visual clip {clip.id!r} duration must be > 0")
            if clip.visual_media is not None:
                if clip.visual_media.media_kind not in (None, self._kind):
                    errors.append(
                        f"Clip {clip.id!r} visual_media.media_kind={clip.visual_media.media_kind} "
                        f"mismatches track kind {self._kind}"
                    )
                if clip.visual_media.start_us < 0 or clip.visual_media.start_us >= PROJECT_END_US:
                    errors.append(f"Clip {clip.id!r} visual_media.start_us out of bounds")
                if clip.visual_media.duration_us <= 0:
                    errors.append(f"Clip {clip.id!r} visual_media.duration_us must be > 0")
            if self._kind == TrackKind.VIDEO:
                for other in track.clips:
                    if other.id == clip.id:
                        continue
                    if clip.start_time < other.end_time and other.start_time < clip.end_time:
                        errors.append(
                            f"Video clip {clip.id!r} overlaps with existing clip {other.id!r} on track {track.id!r}"
                        )
        elif self._kind == TrackKind.AUDIO and clip.duration <= 0.0:
            errors.append(f"Audio clip {clip.id!r} duration must be > 0")
        return tuple(errors)


class TrackTypeRegistry:
    """In-memory ITrackTypeRegistry implementation (no global mutable singleton)."""

    def __init__(self) -> None:
        self._plugins: dict[tuple[TrackKind, str], ITrackTypePlugin] = {}

    def register(self, plugin: ITrackTypePlugin) -> None:
        key = (plugin.track_kind, plugin.custom_kind_id if plugin.track_kind == TrackKind.CUSTOM else "")
        self._plugins[key] = plugin

    def get(self, kind: TrackKind, custom_kind_id: str = "") -> ITrackTypePlugin | None:
        key = (kind, custom_kind_id if kind == TrackKind.CUSTOM else "")
        return self._plugins.get(key)

    def list_all(self) -> tuple[ITrackTypePlugin, ...]:
        return tuple(self._plugins.values())


class BuiltinTrackTypesPlugin:
    """Pluggy plugin contributing all 8 built-in timeline track types."""

    @hookimpl
    def wubaiji_register_track_types(self) -> tuple[ITrackTypePlugin, ...]:
        return tuple(BuiltinTrackPlugin(kind) for kind in BUILTIN_TRACK_KINDS)


def create_default_track_registry() -> TrackTypeRegistry:
    """Instantiate a TrackTypeRegistry pre-loaded with all 8 built-in track type plugins."""
    registry = TrackTypeRegistry()
    for plugin in BuiltinTrackTypesPlugin().wubaiji_register_track_types():
        registry.register(plugin)
    return registry


__all__ = [
    "BUILTIN_TRACK_KINDS",
    "BuiltinTrackPlugin",
    "BuiltinTrackTypesPlugin",
    "LegacyClipIdRef",
    "LegacyTrackIdRef",
    "TrackTypeRegistry",
    "create_default_track_registry",
    "from_legacy_clip_id",
    "from_legacy_track_id",
    "parse_legacy_clip_id",
    "parse_legacy_track_id",
    "to_legacy_clip_id",
    "to_legacy_track_id",
]
