"""Compact timing and fade projection shared by both desktop timelines."""

from __future__ import annotations

import math
from typing import Annotated, Any, Final

import msgspec
from msgspec.structs import replace

from wubaiji.application.commands import get_document_tracks, with_document_tracks
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import PROJECT_END_US, Clip, ClipFadeConfig, Track

END_SECONDS: Final = PROJECT_END_US / 1_000_000
_MAX_TRACKS: Final = 8192
_MAX_CLIPS: Final = 65536
_MIN_DURATION: Final = 0.024  # Same minimum as the classic and minimal clip editors.
_CURVES: Final = ("linear", "exp")
Identifier = Annotated[str, msgspec.Meta(min_length=1, max_length=256)]


class ClipEdit(msgspec.Struct, frozen=True, forbid_unknown_fields=True):
    track: Identifier
    clip: Identifier
    start: float
    duration: float
    rate: float
    fade_in: float | msgspec.UnsetType = msgspec.UNSET
    fade_out: float | msgspec.UnsetType = msgspec.UNSET
    curve: str | msgspec.UnsetType = msgspec.UNSET

    def __post_init__(self) -> None:
        if not (
            self.track.strip()
            and self.clip.strip()
            and self.start >= 0
            and self.duration >= _MIN_DURATION
            and self.start + self.duration <= END_SECONDS
            and 0.001 <= self.rate <= 100.0
        ):
            raise ValueError("时间线片段参数无效")
        for edge in (self.fade_in, self.fade_out):
            if not isinstance(edge, msgspec.UnsetType) and not (
                type(edge) in (int, float) and 0 <= edge <= self.duration * 0.5
            ):
                raise ValueError("时间线片段淡入淡出时长无效")
        if not isinstance(self.curve, msgspec.UnsetType) and self.curve not in _CURVES:
            raise ValueError("时间线片段淡出曲线无效")

    def apply_fade(self, fade: ClipFadeConfig) -> ClipFadeConfig:
        """Retain unedited edge directions, legacy curves and channel ratios."""
        changes: dict[str, Any] = {}
        if not isinstance(self.fade_in, msgspec.UnsetType):
            changes["fade_in"] = self.fade_in
        if not isinstance(self.fade_out, msgspec.UnsetType):
            changes["fade_out"] = self.fade_out
        if not isinstance(self.curve, msgspec.UnsetType):
            changes["transition_curve_out"] = self.curve
        return replace(fade, **changes) if changes else fade


def _tracks(document: ProjectDocument) -> tuple[Track, ...]:
    tracks = get_document_tracks(document)
    if len(tracks) > _MAX_TRACKS or sum(len(t.clips) for t in tracks) > _MAX_CLIPS:
        raise ValueError("舞台编排超过 8192 条轨道或 65536 个片段，请拆分节目")
    return tracks


def _project_clip(clip: Clip) -> dict[str, Any]:
    timing = clip.timing
    if not all(math.isfinite(v) for v in (timing.start_time, timing.duration, timing.playback_rate)):
        raise ValueError("时间线片段时间或速率无效")
    row: dict[str, Any] = {
        "id": clip.id,
        "name": clip.metadata.label or clip.id,
        "start": timing.start_time,
        "duration": timing.duration,
        "rate": timing.playback_rate,
    }
    for key, seconds in (("fade_in", clip.fade.fade_in), ("fade_out", clip.fade.fade_out)):
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("时间线片段淡入淡出时长无效")
        if seconds:
            row[key] = seconds
    if clip.fade.transition_curve_out in _CURVES:
        row["curve"] = clip.fade.transition_curve_out
    return row


def _project_track(track: Track) -> dict[str, Any]:
    # Omit default flags to keep ordinary tracks compatible with old snapshots.
    row: dict[str, Any] = {"id": track.id, "name": track.name, "kind": track.kind.value}
    if track.is_folder:
        row["is_folder"] = True
    if track.is_audio_mod:
        row["is_audio_mod"] = True
    row["clips"] = [_project_clip(c) for c in track.clips]
    return row


def arrangement(document: ProjectDocument) -> dict[str, Any]:
    """Project absolute timeline seconds only. Never export frames, channels or media paths."""
    return {"tracks": [_project_track(tr) for tr in _tracks(document)]}


def timing_identity(document: ProjectDocument) -> tuple[Any, ...]:
    """Fingerprint the active programme without traversing dense frame or trajectory buffers."""
    program = document.active_program()
    return (
        program.id if program is not None else None,
        tuple(
            (
                tr.id,
                tr.name,
                tr.kind,
                tr.parent_id,
                tr.muted,
                tr.solo,
                tr.is_folder,
                tr.is_audio_mod,
                tuple(
                    (
                        c.id,
                        c.track_id,
                        c.metadata.label,
                        c.timing,
                        c.fade.fade_in,
                        c.fade.fade_out,
                        c.fade.transition_curve_out,
                    )
                    for c in tr.clips
                ),
            )
            for tr in _tracks(document)
        ),
    )


def _retime_track(track: Track, changes: dict[str, ClipEdit]) -> Track:
    clips: list[Clip] = []
    seen: set[str] = set()
    changed = False
    moved = False
    for clip in track.clips:
        if edit := changes.get(clip.id):
            if clip.id in seen or (clip.track_id and clip.track_id != track.id):
                raise ValueError("时间线片段重复或所属轨道不一致")
            seen.add(clip.id)
            timing = replace(clip.timing, start_time=edit.start, duration=edit.duration, playback_rate=edit.rate)
            fade = edit.apply_fade(clip.fade)
            if timing != clip.timing or fade != clip.fade:
                clips.append(replace(clip, timing=timing, fade=fade))
                changed = True
                moved |= timing.start_time != clip.timing.start_time
                continue
        clips.append(clip)
    if len(seen) != len(changes):
        raise ValueError("找不到指定的时间线片段")
    if not changed:
        return track
    if moved:
        clips.sort(key=lambda c: (c.start_time, c.id))
    return replace(track, clips=tuple(clips))


def retime(document: ProjectDocument, edits: tuple[ClipEdit, ...]) -> ProjectDocument:
    """Apply an entire drag/resize batch with one scan and one sort per touched track."""
    if not edits:
        return document
    active = document.active_program()
    if document.programs and (active is None or sum(p.id == active.id for p in document.programs) != 1):
        raise ValueError("当前节目编号无效或重复")
    grouped: dict[str, dict[str, ClipEdit]] = {}
    for edit in edits:
        target = grouped.setdefault(edit.track, {})
        if edit.clip in target:
            raise ValueError("时间线片段改动重复")
        target[edit.clip] = edit
    tracks = _tracks(document)
    if len({track.id for track in tracks}) != len(tracks):
        raise ValueError("时间线轨道编号重复")
    updated: list[Track] = []
    for track in tracks:
        changes = grouped.pop(track.id, None)
        updated.append(_retime_track(track, changes) if changes else track)
    if grouped:
        raise ValueError("找不到指定的时间线轨道")
    return with_document_tracks(document, updated)
