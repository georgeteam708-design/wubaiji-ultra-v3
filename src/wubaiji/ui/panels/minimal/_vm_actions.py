"""Pure headless clip-edit, post-compile, and recorder helpers for MinimalTimeline (zero Qt)."""

from __future__ import annotations

import uuid
from typing import Any

import msgspec

from wubaiji.application.commands import (
    find_clip_in_tracks,
    get_document_tracks,
    with_document_tracks,
)
from wubaiji.domain.effects import ClipPostProgram
from wubaiji.domain.enums import RecordState, TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, Track
from wubaiji.plugins.effects.ast_evaluator import (
    ProgramEvalError,
    StrictExpressionError,
    evaluate_clip_post_program,
)
from wubaiji.plugins.tracks.builtin_tracks import BuiltinTrackPlugin

from ._vm_types import MIN_PLACEHOLDER_DURATION_S, _commit_doc


def resolve_minimal_split_time(clip: Clip, playhead_s: float, requested_s: float | None) -> float | None:
    lo = clip.start_time + MIN_PLACEHOLDER_DURATION_S
    hi = clip.end_time - MIN_PLACEHOLDER_DURATION_S
    if lo > hi:
        return None
    if requested_s is not None:
        val = float(requested_s)
        return val if lo <= val <= hi else None
    if lo <= playhead_s <= hi:
        return playhead_s
    return clip.start_time + clip.duration * 0.5


def split_minimal_clip(
    ctx: Any,
    doc: ProjectDocument,
    clip_id: str,
    playhead_s: float,
    requested_s: float | None = None,
) -> tuple[Clip, Clip] | None:
    """Split `clip_id` cleanly in `doc`, committing a single atomic Undo entry."""
    tracks = get_document_tracks(doc)
    track, clip = find_clip_in_tracks(tracks, clip_id)
    if track is None or clip is None:
        return None
    cut_s = resolve_minimal_split_time(clip, playhead_s, requested_s)
    if cut_s is None:
        return None
    left_dur = cut_s - clip.start_time
    right_dur = clip.end_time - cut_s
    left_clip = msgspec.structs.replace(
        clip,
        frames=tuple(f for f in clip.frames if f.timestamp < left_dur),
        timing=msgspec.structs.replace(clip.timing, duration=left_dur),
        fade=msgspec.structs.replace(clip.fade, fade_out=min(clip.fade.fade_out, left_dur)),
    )
    right_clip = msgspec.structs.replace(
        clip,
        id=f"clip_{uuid.uuid4().hex[:10]}",
        frames=tuple(
            msgspec.structs.replace(f, timestamp=max(0.0, f.timestamp - left_dur))
            for f in clip.frames
            if f.timestamp >= left_dur
        ),
        timing=msgspec.structs.replace(clip.timing, start_time=cut_s, duration=right_dur),
        fade=msgspec.structs.replace(clip.fade, fade_in=min(clip.fade.fade_in, right_dur)),
    )
    updated = [
        msgspec.structs.replace(
            tr,
            clips=tuple(c for item in tr.clips for c in ((left_clip, right_clip) if item.id == clip.id else (item,))),
        )
        if tr.id == track.id
        else tr
        for tr in tracks
    ]
    _commit_doc(ctx, with_document_tracks(doc, updated), label="切分片段")
    return (left_clip, right_clip)


def duplicate_minimal_clip(ctx: Any, doc: ProjectDocument, clip_id: str) -> Clip | None:
    tracks = get_document_tracks(doc)
    track, clip = find_clip_in_tracks(tracks, clip_id)
    if track is None or clip is None:
        return None
    dup = msgspec.structs.replace(
        clip,
        id=f"clip_{uuid.uuid4().hex[:10]}",
        timing=msgspec.structs.replace(clip.timing, start_time=clip.end_time),
    )
    updated = [
        msgspec.structs.replace(tr, clips=tuple(sorted([*tr.clips, dup], key=lambda c: (c.start_time, c.id))))
        if tr.id == track.id
        else tr
        for tr in tracks
    ]
    _commit_doc(ctx, with_document_tracks(doc, updated), label="复制片段")
    return dup


def delete_minimal_clip(ctx: Any, doc: ProjectDocument, clip_id: str) -> Clip | None:
    tracks = get_document_tracks(doc)
    track, clip = find_clip_in_tracks(tracks, clip_id)
    if track is None or clip is None:
        return None
    updated = [
        msgspec.structs.replace(tr, clips=tuple(c for c in tr.clips if c.id != clip.id)) if tr.id == track.id else tr
        for tr in tracks
    ]
    _commit_doc(ctx, with_document_tracks(doc, updated), label="删除片段")
    return clip


def compile_clip_post_program(clip: Clip, program_index: int) -> tuple[bool, str, str]:
    """Compile and dry-run validate `clip.post.post_process_programs[program_index]`."""
    progs = clip.post.post_process_programs
    if not (0 <= program_index < len(progs)):
        return (False, "", "索引越界")
    prog = progs[program_index]
    probe = msgspec.structs.replace(prog, enabled=True)
    try:
        evaluate_clip_post_program(
            probe,
            channel_arrays={ch: [128.0] for ch in probe.outputs},
            duration=max(0.1, float(clip.duration or 1.0)),
        )
    except (StrictExpressionError, ProgramEvalError, ValueError) as exc:
        return (False, prog.name, str(exc))
    return (True, prog.name, "OK")


def build_default_post_program() -> ClipPostProgram:
    return ClipPostProgram(
        name="智能脉冲后处理",
        outputs={"dimmer": "dimmer * param_1"},
        parameters={"param_1": 0.85},
        enabled=True,
    )


def start_minimal_recorder(
    ctx: Any,
    doc: ProjectDocument,
    armed_track_ids: set[str],
    label: str,
) -> tuple[str, bool]:
    """Start `ctx.recorder` targeting armed/first DMX track; returns `(track_id, started)`."""
    recorder = getattr(ctx, "recorder", None)
    if recorder is None or not hasattr(recorder, "start"):
        return ("", False)
    tracks = get_document_tracks(doc)
    target = next((t for t in tracks if t.id in armed_track_ids and t.kind == TrackKind.DMX), None)
    if target is None:
        target = next((t for t in tracks if t.kind == TrackKind.DMX), None)
    tid = target.id if target is not None else ""
    universes = (
        target.universes
        if (target is not None and target.universes)
        else (tuple(sorted({fx.universe for fx in doc.fixtures if fx.universe >= 1})) or (1,))
    )
    recorder.start(universes=universes, track_id=tid, label=label)
    if hasattr(recorder, "capture_sample"):
        recorder.capture_sample(timestamp_s=0.0, force=True)
    return (tid, True)


def stop_and_commit_minimal_recorder(
    ctx: Any,
    doc: ProjectDocument,
    *,
    start_time_s: float,
    preferred_track_id: str,
) -> Clip | None:
    """Stop active `ctx.recorder` and commit the recorded `Clip` into `doc`."""
    recorder = getattr(ctx, "recorder", None)
    if recorder is None:
        return None
    active = (
        bool(recorder.state != RecordState.IDLE)
        if hasattr(recorder, "state")
        else bool(getattr(recorder, "is_recording", False))
    )
    if not active:
        return None
    if getattr(recorder, "recorded_frame_count", 0) <= 1 and hasattr(recorder, "capture_sample"):
        recorder.capture_sample(force=True)
    clip = recorder.stop(start_time_s=start_time_s)
    if not isinstance(clip, Clip):
        return None

    tracks: list[Track] = list(get_document_tracks(doc))
    target_id = clip.track_id or preferred_track_id
    target = next((t for t in tracks if t.id == target_id and t.kind == TrackKind.DMX), None)
    if target is None:
        target = next((t for t in tracks if t.kind == TrackKind.DMX), None)
    if target is None:
        target = BuiltinTrackPlugin(TrackKind.DMX).create_default_track(f"trk_{uuid.uuid4().hex[:10]}", "录制 DMX")
        tracks.append(target)

    dur = max(MIN_PLACEHOLDER_DURATION_S, float(clip.timing.duration))
    placed = msgspec.structs.replace(
        clip,
        track_id=target.id,
        timing=msgspec.structs.replace(
            clip.timing,
            duration=dur,
            source_duration=max(dur, clip.timing.source_duration),
        ),
    )
    updated = [
        msgspec.structs.replace(tr, clips=tuple(sorted([*tr.clips, placed], key=lambda c: (c.start_time, c.id))))
        if tr.id == target.id
        else tr
        for tr in tracks
    ]
    _commit_doc(ctx, with_document_tracks(doc, updated), label=f"录制片段: {placed.metadata.label or placed.id}")
    return placed
