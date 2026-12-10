"""Unified polymorphic timeline track types and lossless legacy prefix converters."""

from __future__ import annotations

from .builtin_tracks import (
    BUILTIN_TRACK_KINDS,
    BuiltinTrackPlugin,
    BuiltinTrackTypesPlugin,
    LegacyClipIdRef,
    LegacyTrackIdRef,
    TrackTypeRegistry,
    create_default_track_registry,
    from_legacy_clip_id,
    from_legacy_track_id,
    parse_legacy_clip_id,
    parse_legacy_track_id,
    to_legacy_clip_id,
    to_legacy_track_id,
)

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
