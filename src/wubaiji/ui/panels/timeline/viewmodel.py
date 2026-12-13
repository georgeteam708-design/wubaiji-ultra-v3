"""Pure headless ViewModel for the multi-track Timeline panel (STRICTLY ZERO Qt imports).

Handles:
- Viewport time <-> pixel transform, cursor-anchored zoom, pan, and fit-to-view
- Grid snap (`off` | `sec` | `frame` | `bar`) + magnetic snap to BeatGrid beats/downbeats,
  MusicStructureEvent section boundaries, TimelineMarkers, LoopRegion bounds, playhead,
  and sibling clip edges (with Alt bypass and snap guide metadata)
- Polymorphic track lanes across ALL 8 canonical TrackKinds (`dmx`, `audio`, `drone`,
  `firework`, `video`, `laser_preview`, `camera`, `camera_switcher`) plus folder/audio_mod
  with ZERO string-prefix fake objects
- Selection, marquee hit-test, drag-move, left/right trim, razor split, duplicate, nudge,
  copy/paste, track add/remove/reorder/mute/solo/arm/lock/move-in-dry, loop & markers
- Transport command bindings delegated strictly through injected L1 service protocols
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Mapping
from typing import Any

import msgspec

from wubaiji.application.commands import find_clip_in_tracks, get_document_tracks, with_document_tracks
from wubaiji.domain.enums import HoldMode, PlaybackState, RecordState, TrackKind
from wubaiji.domain.timeline import (
    PROJECT_END_US,
    Clip,
    ClipTiming,
    ClipVisualMediaRef,
    LoopRegion,
    TimelineMarker,
    Track,
)
from wubaiji.ui.theme.tokens import RHINE_PALETTE

from ._phrase import PhrasePlan
from ._vm_base import _TimelineViewModelBase
from ._vm_types import (
    ALL_CANONICAL_TRACK_KINDS,
    DEFAULT_BPM,
    DEFAULT_FPS,
    DEFAULT_MAGNETIC_TARGETS,
    DEFAULT_PX_PER_SEC,
    DEFAULT_TRIM_MIN_S,
    DISPATCH_SCENE_MIME,
    MAGNET_PX,
    MAGNETIC_TARGET_LABELS,
    MAX_PX_PER_SEC,
    MIN_CLIP_DURATION_S,
    MIN_PX_PER_SEC,
    SCENE_VAULT_MIME,
    SECOND_INTERVALS,
    SNAP_BAR,
    SNAP_FRAME,
    SNAP_HIT_EPS_PX,
    SNAP_LABELS,
    SNAP_MODES,
    SNAP_OFF,
    SNAP_SEC,
    TRACK_KIND_META,
    DocumentMutationCommand,
    DragSession,
    SnapResult,
    SubLaneDescriptor,
    TimelineViewport,
    TrackLaneRow,
    build_clip_from_scene_payload,
    format_mmss_ff,
    format_ruler_tick,
    grid_snap_time,
    parse_mmss_ff,
    pick_ruler_interval,
    snap_step_seconds,
)


class TimelineViewModel(_TimelineViewModelBase):
    """Headless ViewModel for Classic Timeline panel, 100% decoupled from Qt."""

    # ── Clip Drag-Move & Left/Right Trim ─────────────────────────────────────

    @property
    def drag_session(self) -> DragSession | None:
        return self._drag

    def begin_drag(self, clip_id: str, *, mode: str = "move", origin_time_s: float = 0.0) -> bool:
        document = self.document
        tracks = get_document_tracks(document)
        track, clip = find_clip_in_tracks(tracks, clip_id)
        if track is None or clip is None or self.is_track_locked(track.id):
            return False
        if clip_id not in self._selected_clip_ids:
            self.select_clip(clip_id)
        target_ids = tuple(self._selected_clip_ids) if mode == "move" else (clip_id,)
        initial: dict[str, tuple[str, float, float]] = {}
        for cid in target_ids:
            tr, cl = find_clip_in_tracks(tracks, cid)
            if tr is not None and cl is not None and not self.is_track_locked(tr.id):
                initial[cid] = (tr.id, cl.start_time, cl.duration)
        if not initial or document is not self.document:
            return False
        self._drag_document = document
        self._drag = DragSession(
            mode=mode,
            anchor_clip_id=clip_id,
            origin_track_id=track.id,
            origin_time_s=float(origin_time_s),
            initial_clips=initial,
            preview_clips=dict(initial),
        )
        self._notify()
        return True

    def update_drag(
        self,
        current_time_s: float,
        *,
        target_track_id: str | None = None,
        alt_bypass: bool = False,
        min_duration_s: float = DEFAULT_TRIM_MIN_S,
    ) -> DragSession | None:
        drag = self._drag
        if drag is None:
            return None
        anchor_track_id, anchor_start, anchor_dur = drag.initial_clips[drag.anchor_clip_id]
        exclude = frozenset(drag.initial_clips.keys())
        delta = float(current_time_s) - drag.origin_time_s
        new_preview: dict[str, tuple[str, float, float]] = {}
        guide_s: float | None = None
        guide_src = ""

        if drag.mode == "move":
            raw_anchor_start = max(0.0, anchor_start + delta)
            snapped = self.snap_time(raw_anchor_start, bypass=alt_bypass, exclude_clip_ids=exclude)
            eff_delta = snapped.snapped_s - anchor_start
            # Clamp group shift so no selected clip goes negative
            min_start = min(s for _, s, _ in drag.initial_clips.values())
            if min_start + eff_delta < 0.0:
                eff_delta = -min_start
            if snapped.did_snap:
                guide_s, guide_src = snapped.snapped_s, snapped.source

            # Allow cross-track move only when single clip and compatible TrackKind
            dest_track = anchor_track_id
            if target_track_id and len(drag.initial_clips) == 1 and not self.is_track_locked(target_track_id):
                src_tr = next((t for t in self.tracks if t.id == anchor_track_id), None)
                dst_tr = next((t for t in self.tracks if t.id == target_track_id), None)
                if src_tr is not None and dst_tr is not None and src_tr.kind == dst_tr.kind:
                    dest_track = dst_tr.id

            for cid, (tid, st, dur) in drag.initial_clips.items():
                assigned_tid = dest_track if (cid == drag.anchor_clip_id and len(drag.initial_clips) == 1) else tid
                new_preview[cid] = (assigned_tid, max(0.0, st + eff_delta), dur)

        elif drag.mode == "trim_right":
            raw_end = max(anchor_start + min_duration_s, anchor_start + anchor_dur + delta)
            snapped = self.snap_time(raw_end, bypass=alt_bypass, exclude_clip_ids=exclude)
            final_end = max(anchor_start + min_duration_s, snapped.snapped_s)
            if snapped.did_snap:
                guide_s, guide_src = final_end, snapped.source
            new_preview[drag.anchor_clip_id] = (anchor_track_id, anchor_start, final_end - anchor_start)

        elif drag.mode == "trim_left":
            anchor_end = anchor_start + anchor_dur
            raw_start = min(anchor_end - min_duration_s, max(0.0, anchor_start + delta))
            snapped = self.snap_time(raw_start, bypass=alt_bypass, exclude_clip_ids=exclude)
            final_start = min(anchor_end - min_duration_s, max(0.0, snapped.snapped_s))
            if snapped.did_snap:
                guide_s, guide_src = final_start, snapped.source
            new_preview[drag.anchor_clip_id] = (anchor_track_id, final_start, anchor_end - final_start)

        self._drag = DragSession(
            mode=drag.mode,
            anchor_clip_id=drag.anchor_clip_id,
            origin_track_id=drag.origin_track_id,
            origin_time_s=drag.origin_time_s,
            initial_clips=drag.initial_clips,
            preview_clips=new_preview,
            snap_guide_s=guide_s,
            snap_source=guide_src,
        )
        self._notify()
        return self._drag

    def cancel_drag(self) -> None:
        if self._drag is not None:
            self._clear_drag()
            self._notify()

    def commit_drag(self) -> bool:
        drag = self._drag
        document = self._drag_document
        self._clear_drag()
        if (
            drag is None
            or document is None
            or document is not self.document
            or drag.preview_clips == drag.initial_clips
        ):
            self._notify()
            return False

        # Enforce non-overlapping video clip invariant before committing
        tracks = get_document_tracks(document)
        tracks_by_id = {t.id: t for t in tracks}
        moved_clips: dict[str, Clip] = {}
        for cid, (dest_tid, new_start, new_dur) in drag.preview_clips.items():
            source, original = find_clip_in_tracks(tracks, cid)
            target = tracks_by_id.get(dest_tid)
            if source is None or original is None or target is None or target.kind != source.kind:
                self._notify()
                return False
            new_timing = msgspec.structs.replace(original.timing, start_time=new_start, duration=new_dur)
            new_vm = original.visual_media
            if new_vm is not None:
                start_us = max(0, min(PROJECT_END_US - 1, round(new_start * 1_000_000.0)))
                dur_us = max(1, min(PROJECT_END_US - start_us, round(new_dur * 1_000_000.0)))
                new_vm = msgspec.structs.replace(new_vm, start_us=start_us, duration_us=dur_us)
            moved_clips[cid] = msgspec.structs.replace(
                original,
                track_id=dest_tid,
                timing=new_timing,
                visual_media=new_vm,
            )

        for clip in moved_clips.values():
            dest_track = tracks_by_id.get(clip.track_id)
            if (
                dest_track is not None
                and dest_track.kind == TrackKind.VIDEO
                and drag.overlaps_video(clip.id, dest_track.clips)
            ):
                self._notify()
                return False

        updated_tracks: list[Track] = []
        for track in tracks:
            kept = [c for c in track.clips if c.id not in moved_clips]
            added = [c for c in moved_clips.values() if c.track_id == track.id]
            ordered = tuple(sorted([*kept, *added], key=lambda c: (c.start_time, c.id)))
            updated_tracks.append(msgspec.structs.replace(track, clips=ordered))

        label_map = {"move": "移动片段", "trim_left": "左边缘裁剪", "trim_right": "右边缘裁剪"}
        self._commit_document(
            with_document_tracks(document, updated_tracks),
            label=label_map.get(drag.mode, "编辑片段"),
        )
        return True

    def effective_clip_geometry(self, clip: Clip) -> tuple[str, float, float]:
        """Return `(track_id, start_time, duration)` honoring any live drag preview."""
        if self._drag is not None and clip.id in self._drag.preview_clips:
            return self._drag.preview_clips[clip.id]
        return (clip.track_id, clip.start_time, clip.duration)

    # ── Clip Editing Commands (Split, Duplicate, Nudge, Delete, Copy/Paste) ──

    def split_clip(self, clip_id: str, split_time_s: float) -> tuple[Clip, Clip] | None:
        """Razor-split a clip at `split_time_s`, slicing frames and timing cleanly."""
        track, clip = find_clip_in_tracks(self.tracks, clip_id)
        if track is None or clip is None or self.is_track_locked(track.id):
            return None
        cut_s = float(split_time_s)
        if not (clip.start_time + MIN_CLIP_DURATION_S <= cut_s <= clip.end_time - MIN_CLIP_DURATION_S):
            return None

        left_dur = cut_s - clip.start_time
        right_dur = clip.end_time - cut_s
        left_frames = tuple(f for f in clip.frames if f.timestamp < left_dur)
        right_frames = tuple(
            msgspec.structs.replace(f, timestamp=max(0.0, f.timestamp - left_dur))
            for f in clip.frames
            if f.timestamp >= left_dur
        )

        left_clip = msgspec.structs.replace(
            clip,
            frames=left_frames,
            timing=msgspec.structs.replace(clip.timing, duration=left_dur),
            fade=msgspec.structs.replace(clip.fade, fade_out=min(clip.fade.fade_out, left_dur)),
        )
        right_id = f"clip_{uuid.uuid4().hex[:10]}"
        right_vm: ClipVisualMediaRef | None = None
        if clip.visual_media is not None:
            right_vm = msgspec.structs.replace(
                clip.visual_media,
                start_us=round(cut_s * 1_000_000.0),
                duration_us=max(1, round(right_dur * 1_000_000.0)),
            )
        right_clip = msgspec.structs.replace(
            clip,
            id=right_id,
            frames=right_frames,
            timing=msgspec.structs.replace(
                clip.timing,
                start_time=cut_s,
                duration=right_dur,
                hold_mode=clip.timing.hold_mode,
            ),
            fade=msgspec.structs.replace(clip.fade, fade_in=min(clip.fade.fade_in, right_dur)),
            visual_media=right_vm,
        )

        updated_tracks: list[Track] = []
        for tr in self.tracks:
            if tr.id == track.id:
                new_clips = []
                for item in tr.clips:
                    if item.id == clip.id:
                        new_clips.extend((left_clip, right_clip))
                    else:
                        new_clips.append(item)
                updated_tracks.append(msgspec.structs.replace(tr, clips=tuple(new_clips)))
            else:
                updated_tracks.append(tr)

        self._commit_document(with_document_tracks(self.document, updated_tracks), label="切分片段")
        self.select_clip(right_clip.id)
        return (left_clip, right_clip)

    def can_place_phrase(self, plan: PhrasePlan) -> bool:
        return (
            self.document is plan.document
            and not self.is_playing
            and not self.is_recording
            and self.drag_session is None
            and self.ctx.music_guide.index is plan.index
            and not self.ctx.music_guide.busy
            and self.selected_clip_ids == plan.selected
            and not any(self.is_track_locked(tid) for tid in plan.additions)
        )

    def place_phrase(self, plan: PhrasePlan) -> int:
        if not plan.starts or not self.can_place_phrase(plan):
            return 0
        self._commit_document(plan.updated_document(), label="按起音复用片段")
        self._selected_clip_ids = [c.id for clips in plan.additions.values() for c in clips]
        self._push_selection_to_store()
        self._notify()
        return len(self._selected_clip_ids)

    def duplicate_selected(self, *, gap_s: float = 0.0) -> tuple[Clip, ...]:
        """Duplicate selected clips immediately after each clip's end time."""
        if not self._selected_clip_ids:
            return ()
        selected_set = set(self._selected_clip_ids)
        created: list[Clip] = []
        updated_tracks: list[Track] = []
        for tr in self.tracks:
            if self.is_track_locked(tr.id):
                updated_tracks.append(tr)
                continue
            additions: list[Clip] = []
            for cl in tr.clips:
                if cl.id in selected_set:
                    new_start = cl.end_time + max(0.0, float(gap_s))
                    dup = msgspec.structs.replace(
                        cl,
                        id=f"clip_{uuid.uuid4().hex[:10]}",
                        timing=msgspec.structs.replace(cl.timing, start_time=new_start),
                    )
                    additions.append(dup)
                    created.append(dup)
            if additions:
                merged = tuple(sorted([*tr.clips, *additions], key=lambda c: (c.start_time, c.id)))
                updated_tracks.append(msgspec.structs.replace(tr, clips=merged))
            else:
                updated_tracks.append(tr)
        if not created:
            return ()
        self._commit_document(with_document_tracks(self.document, updated_tracks), label="复制片段")
        self._selected_clip_ids = [c.id for c in created]
        self._push_selection_to_store()
        self._notify()
        return tuple(created)

    def nudge_selected(self, delta_s: float) -> bool:
        """Shift all selected clips by `delta_s` seconds (clamped >= 0)."""
        if not self._selected_clip_ids or delta_s == 0.0:
            return False
        selected_set = set(self._selected_clip_ids)
        changed = False
        updated_tracks: list[Track] = []
        for tr in self.tracks:
            if self.is_track_locked(tr.id):
                updated_tracks.append(tr)
                continue
            new_clips: list[Clip] = []
            for cl in tr.clips:
                updated_cl = cl
                if cl.id in selected_set:
                    new_start = max(0.0, cl.start_time + float(delta_s))
                    if new_start != cl.start_time:
                        changed = True
                        updated_cl = msgspec.structs.replace(
                            cl,
                            timing=msgspec.structs.replace(cl.timing, start_time=new_start),
                        )
                new_clips.append(updated_cl)
            updated_tracks.append(
                msgspec.structs.replace(tr, clips=tuple(sorted(new_clips, key=lambda c: (c.start_time, c.id))))
            )
        if not changed:
            return False
        self._commit_document(with_document_tracks(self.document, updated_tracks), label="微移片段")
        return True

    def delete_selected(self) -> int:
        if not self._selected_clip_ids:
            return 0
        selected_set = set(self._selected_clip_ids)
        removed = 0
        updated_tracks: list[Track] = []
        for tr in self.tracks:
            if self.is_track_locked(tr.id):
                updated_tracks.append(tr)
                continue
            kept = [c for c in tr.clips if c.id not in selected_set]
            removed += len(tr.clips) - len(kept)
            updated_tracks.append(msgspec.structs.replace(tr, clips=tuple(kept)))
        if removed == 0:
            return 0
        self._selected_clip_ids.clear()
        self._commit_document(with_document_tracks(self.document, updated_tracks), label=f"删除 {removed} 个片段")
        self._push_selection_to_store()
        return removed

    def copy_selected(self) -> int:
        copied: list[Clip] = []
        selected_set = set(self._selected_clip_ids)
        for tr in self.tracks:
            for cl in tr.clips:
                if cl.id in selected_set:
                    copied.append(cl)
        self._clipboard = tuple(copied)
        return len(self._clipboard)

    def cut_selected(self) -> int:
        """Copy selected clips into clipboard and delete them cleanly."""
        count = self.copy_selected()
        if count > 0:
            self.delete_selected()
        return count

    def split_selected_or_playhead(self) -> tuple[Clip, Clip] | None:
        """Split the first selected clip intersecting playhead (or clip under playhead)."""
        cut_s = self._playhead_s
        selected_set = set(self._selected_clip_ids)
        candidates: list[Clip] = []
        for tr in self.tracks:
            for cl in tr.clips:
                if cl.start_time + MIN_CLIP_DURATION_S <= cut_s <= cl.end_time - MIN_CLIP_DURATION_S:
                    if cl.id in selected_set:
                        candidates.insert(0, cl)
                    elif not selected_set:
                        candidates.append(cl)
        for clip in candidates:
            res = self.split_clip(clip.id, cut_s)
            if res is not None:
                return res
        return None

    def paste_at_playhead(self, track_id: str = "") -> tuple[Clip, ...]:
        """Paste clipboard clips at the current playhead onto `track_id` or active track."""
        target = track_id.strip()
        if not target and self._selected_track_ids:
            target = next((tid for tid in self._selected_track_ids if not self.is_track_locked(tid)), "")
        if not target and self._selected_clip_ids:
            selected_set = set(self._selected_clip_ids)
            for tr in self.tracks:
                if not self.is_track_locked(tr.id) and any(c.id in selected_set for c in tr.clips):
                    target = tr.id
                    break
        if not target:
            target = next((tr.id for tr in self.tracks if not self.is_track_locked(tr.id)), "")
        if not target:
            return ()
        return self.paste_at(target, self._playhead_s)

    def paste_at(self, track_id: str, start_time_s: float) -> tuple[Clip, ...]:
        if not self._clipboard or self.is_track_locked(track_id):
            return ()
        target_track = next((t for t in self.tracks if t.id == track_id), None)
        if target_track is None:
            return ()
        anchor_start = min(c.start_time for c in self._clipboard)
        base_t = max(0.0, float(start_time_s))
        pasted: list[Clip] = []
        for src in self._clipboard:
            offset = src.start_time - anchor_start
            pasted.append(
                msgspec.structs.replace(
                    src,
                    id=f"clip_{uuid.uuid4().hex[:10]}",
                    track_id=track_id,
                    timing=msgspec.structs.replace(src.timing, start_time=base_t + offset),
                )
            )
        updated_tracks = [
            msgspec.structs.replace(
                tr,
                clips=tuple(sorted([*tr.clips, *pasted], key=lambda c: (c.start_time, c.id))),
            )
            if tr.id == track_id
            else tr
            for tr in self.tracks
        ]
        self._commit_document(with_document_tracks(self.document, updated_tracks), label="粘贴片段")
        self._selected_clip_ids = [c.id for c in pasted]
        self._push_selection_to_store()
        return tuple(pasted)

    def add_clip(self, track_id: str, clip: Clip) -> Clip | None:
        track = next((t for t in self.tracks if t.id == track_id), None)
        if track is None or self.is_track_locked(track_id):
            return None
        bound = msgspec.structs.replace(clip, track_id=track_id)
        updated_tracks = [
            msgspec.structs.replace(
                tr,
                clips=tuple(sorted([*tr.clips, bound], key=lambda c: (c.start_time, c.id))),
            )
            if tr.id == track_id
            else tr
            for tr in self.tracks
        ]
        self._commit_document(
            with_document_tracks(self.document, updated_tracks),
            label=f"添加片段: {bound.metadata.label or bound.id}",
        )
        return bound

    def drop_scene_payload(
        self,
        payload: Mapping[str, Any],
        *,
        track_id: str | None = None,
        start_time_s: float = 0.0,
    ) -> Clip | None:
        """Insert a Dispatch / SceneVault card dropped onto Classic Timeline as a real DMX clip."""
        target: Track | None = None
        if track_id:
            cand = next((t for t in self.tracks if t.id == track_id), None)
            if cand is None or cand.kind != TrackKind.DMX or self.is_track_locked(cand.id):
                return None
            target = cand
        else:
            target = next((t for t in self.tracks if t.kind == TrackKind.DMX and not self.is_track_locked(t.id)), None)
            if target is None:
                target = self.add_track(TrackKind.DMX, "DMX 轨道")

        clip = build_clip_from_scene_payload(
            self.document,
            payload,
            track_id=target.id,
            start_time_s=start_time_s,
            default_universes=target.universes or (1,),
        )
        if clip is None:
            return None
        placed = self.add_clip(target.id, clip)
        if placed is not None:
            self.select_clip(placed.id)
        return placed

    def cycle_clip_hold_mode(self, clip_id: str) -> HoldMode | None:
        track, clip = find_clip_in_tracks(self.tracks, clip_id)
        if track is None or clip is None or self.is_track_locked(track.id):
            return None
        order = (HoldMode.NONE, HoldMode.LAST_FRAME, HoldMode.LAST_CYCLE)
        next_mode = order[(order.index(clip.timing.hold_mode) + 1) % len(order)]
        new_clip = msgspec.structs.replace(
            clip,
            timing=msgspec.structs.replace(
                clip.timing,
                hold_mode=next_mode,
                hold_last_frame=next_mode != HoldMode.NONE,
            ),
        )
        updated_tracks = [
            msgspec.structs.replace(tr, clips=tuple(new_clip if c.id == clip_id else c for c in tr.clips))
            if tr.id == track.id
            else tr
            for tr in self.tracks
        ]
        self._commit_document(with_document_tracks(self.document, updated_tracks), label="切换保持模式")
        return next_mode

    # ── Loop Region & Markers ────────────────────────────────────────────────

    def set_loop_region(self, start_s: float, end_s: float, *, enabled: bool = True) -> LoopRegion | None:
        s = max(0.0, float(start_s))
        e = max(s + 0.05, float(end_s))
        loop = LoopRegion(start=s, end=e, enabled=bool(enabled))
        self._commit_document(msgspec.structs.replace(self.document, loop=loop), label="设置循环区间")
        return loop

    def set_loop_in(self, time_s: float | None = None) -> LoopRegion:
        t = max(0.0, self._playhead_s if time_s is None else float(time_s))
        current = self.loop_region
        end = current.end if (current is not None and current.end > t + 0.05) else t + 4.0
        loop = LoopRegion(start=t, end=end, enabled=True if current is None else current.enabled)
        self._commit_document(msgspec.structs.replace(self.document, loop=loop), label="设置循环入点")
        return loop

    def set_loop_out(self, time_s: float | None = None) -> LoopRegion:
        t = max(0.05, self._playhead_s if time_s is None else float(time_s))
        current = self.loop_region
        start = current.start if (current is not None and current.start < t - 0.05) else max(0.0, t - 4.0)
        loop = LoopRegion(start=start, end=t, enabled=True if current is None else current.enabled)
        self._commit_document(msgspec.structs.replace(self.document, loop=loop), label="设置循环出点")
        return loop

    def toggle_loop(self) -> bool:
        current = self.loop_region
        if current is None:
            loop = LoopRegion(start=self._playhead_s, end=self._playhead_s + 4.0, enabled=True)
            self._commit_document(msgspec.structs.replace(self.document, loop=loop), label="启用循环")
            return True
        toggled = msgspec.structs.replace(current, enabled=not current.enabled)
        self._commit_document(msgspec.structs.replace(self.document, loop=toggled), label="切换循环开关")
        return toggled.enabled

    def clear_loop(self) -> None:
        if self.loop_region is not None:
            self._commit_document(msgspec.structs.replace(self.document, loop=None), label="清除循环区间")

    def add_marker(self, time_s: float, text: str = "", color: str = RHINE_PALETTE["rhine_amber"]) -> TimelineMarker:
        marker = TimelineMarker(t=max(0.0, float(time_s)), text=str(text).strip() or "Marker", color=color)
        markers = tuple(sorted((*self.markers, marker), key=lambda m: m.t))
        self._commit_document(
            msgspec.structs.replace(self.document, markers=markers),
            label=f"添加标记: {marker.text}",
        )
        return marker

    def move_marker(self, index: int, new_time_s: float) -> bool:
        markers = list(self.markers)
        if not (0 <= index < len(markers)):
            return False
        moved = msgspec.structs.replace(markers[index], t=max(0.0, float(new_time_s)))
        markers[index] = moved
        markers.sort(key=lambda m: m.t)
        self._commit_document(msgspec.structs.replace(self.document, markers=tuple(markers)), label="移动标记")
        return True

    def remove_marker(self, index: int) -> bool:
        markers = list(self.markers)
        if not (0 <= index < len(markers)):
            return False
        markers.pop(index)
        self._commit_document(msgspec.structs.replace(self.document, markers=tuple(markers)), label="删除标记")
        return True

    # ── Playhead Scrub & Transport Bindings ──────────────────────────────────

    @property
    def playhead_s(self) -> float:
        return self._playhead_s

    @property
    def playback_state(self) -> PlaybackState:
        return self._playback_state

    @property
    def is_playing(self) -> bool:
        return self._playback_state == PlaybackState.PLAYING

    @property
    def is_recording(self) -> bool:
        recorder = getattr(self.ctx, "recorder", None)
        if recorder is not None and hasattr(recorder, "state"):
            return bool(recorder.state != RecordState.IDLE)
        return self._recording

    def formatted_playhead(self) -> str:
        return format_mmss_ff(self._playhead_s, self.timecode_fps)

    def scrub_to(self, time_s: float) -> float:
        pos = max(0.0, float(time_s)) if math.isfinite(time_s) else 0.0
        self._playhead_s = pos
        playback = getattr(self.ctx, "playback", None)
        if playback is not None and hasattr(playback, "seek"):
            playback.seek(pos)
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish("timeline.scrubbed", {"position_s": pos})
        self._notify()
        return pos

    def jump_timecode(self, text: str) -> float | None:
        parsed = parse_mmss_ff(text, self.timecode_fps)
        if parsed is None:
            return None
        return self.scrub_to(parsed)

    def play(self) -> None:
        playback = getattr(self.ctx, "playback", None)
        if playback is not None and hasattr(playback, "play"):
            playback.play(start_time_s=self._playhead_s)
        self._playback_state = PlaybackState.PLAYING
        self._notify()

    def pause(self) -> None:
        playback = getattr(self.ctx, "playback", None)
        if playback is not None and hasattr(playback, "pause"):
            playback.pause()
        self._playback_state = PlaybackState.PAUSED
        self._notify()

    def toggle_play_pause(self) -> PlaybackState:
        if self.is_playing:
            self.pause()
        else:
            self.play()
        return self._playback_state

    def _resolve_record_target(self) -> tuple[str, tuple[int, ...]]:
        tracks = self.tracks
        target = next(
            (
                t
                for t in tracks
                if t.id in self._armed_track_ids and t.kind == TrackKind.DMX and not self.is_track_locked(t.id)
            ),
            None,
        )
        if target is None:
            target = next(
                (
                    t
                    for t in tracks
                    if t.id in self._selected_track_ids and t.kind == TrackKind.DMX and not self.is_track_locked(t.id)
                ),
                None,
            )
        if target is None:
            target = next((t for t in tracks if t.kind == TrackKind.DMX and not self.is_track_locked(t.id)), None)
        if target is not None and target.universes:
            return (target.id, target.universes)
        doc_unis = tuple(sorted({fx.universe for fx in self.document.fixtures if fx.universe >= 1})) or (1,)
        return (target.id if target is not None else "", doc_unis)

    def _commit_recorded_clip(self, clip: Clip) -> Clip:
        target_id = clip.track_id or self._record_track_id
        target = next(
            (
                t
                for t in self.tracks
                if t.id == target_id and t.kind == TrackKind.DMX and not self.is_track_locked(t.id)
            ),
            None,
        )
        if target is None:
            target = next((t for t in self.tracks if t.kind == TrackKind.DMX and not self.is_track_locked(t.id)), None)
        if target is None:
            target = self.add_track(TrackKind.DMX, "录制 DMX")
        dur = max(MIN_CLIP_DURATION_S, float(clip.timing.duration))
        normalized = msgspec.structs.replace(
            clip,
            track_id=target.id,
            timing=msgspec.structs.replace(
                clip.timing, duration=dur, source_duration=max(dur, clip.timing.source_duration)
            ),
        )
        placed = self.add_clip(target.id, normalized)
        result = placed if placed is not None else normalized
        self.select_clip(result.id)
        return result

    def _finish_recording(self) -> Clip | None:
        recorder = getattr(self.ctx, "recorder", None)
        self._recording = False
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
        clip = recorder.stop(start_time_s=self._record_start_s)
        return self._commit_recorded_clip(clip) if isinstance(clip, Clip) else None

    def stop(self) -> None:
        if self.is_recording:
            self._finish_recording()
        playback = getattr(self.ctx, "playback", None)
        if playback is not None and hasattr(playback, "stop"):
            playback.stop()
        self._playback_state = PlaybackState.IDLE
        self._playhead_s = 0.0
        self._recording = False
        self._notify()

    def toggle_record(self) -> bool:
        recorder = getattr(self.ctx, "recorder", None)
        if recorder is None:
            self._recording = not self._recording
        elif self.is_recording:
            self._finish_recording()
        else:
            tid, universes = self._resolve_record_target()
            self._record_start_s = self._playhead_s
            self._record_track_id = tid
            recorder.start(universes=universes, track_id=tid, label=f"录制 {self.formatted_playhead()}")
            if hasattr(recorder, "capture_sample"):
                recorder.capture_sample(timestamp_s=0.0, force=True)
            self._recording = True
        recording_now = self.is_recording
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish(
                "timeline.record_toggled",
                {"recording": recording_now, "armed_tracks": tuple(sorted(self._armed_track_ids))},
            )
        self._notify()
        return recording_now


__all__ = [
    "ALL_CANONICAL_TRACK_KINDS",
    "DEFAULT_BPM",
    "DEFAULT_FPS",
    "DEFAULT_MAGNETIC_TARGETS",
    "DEFAULT_PX_PER_SEC",
    "DEFAULT_TRIM_MIN_S",
    "DISPATCH_SCENE_MIME",
    "MAGNETIC_TARGET_LABELS",
    "MAGNET_PX",
    "MAX_PX_PER_SEC",
    "MIN_CLIP_DURATION_S",
    "MIN_PX_PER_SEC",
    "SCENE_VAULT_MIME",
    "SECOND_INTERVALS",
    "SNAP_BAR",
    "SNAP_FRAME",
    "SNAP_HIT_EPS_PX",
    "SNAP_LABELS",
    "SNAP_MODES",
    "SNAP_OFF",
    "SNAP_SEC",
    "TRACK_KIND_META",
    "ClipTiming",
    "DocumentMutationCommand",
    "DragSession",
    "SnapResult",
    "SubLaneDescriptor",
    "TimelineViewModel",
    "TimelineViewport",
    "TrackLaneRow",
    "format_mmss_ff",
    "format_ruler_tick",
    "grid_snap_time",
    "parse_mmss_ff",
    "pick_ruler_interval",
    "snap_step_seconds",
]
