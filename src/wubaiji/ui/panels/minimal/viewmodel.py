"""Pure headless ViewModels for Minimal Mode (STRICTLY ZERO PySide6 imports).

Implements 100% parity with `golden_baselines/feature_ui_parity_manifest.json`:
- `SceneVaultViewModel`: exact drop defaults (`duration=4.0s`, `unit="seconds"`, `hold_mode="none"`,
  `fade_in=0.3s`, `fade_out=0.3s`, `live=True`), `6.0px` click-vs-drag threshold, `70ms` flash release,
  `(156, 33)` drag ghost geometry, `application/x-wubaiji-dispatch-scene` MIME type, and 1..15 numbered slots
- `RadialMenuGeometry` & `RadialMenuStateMachine`: exact 8-sector Liquid Glass wheel (`diameter=394px`,
  `cushion=8px`, `orbit=126px`, tile `121x34`, `18px` dead zone, `120ms` press-hold, `110ms` edge-center
  adopt, `70px` direction sub-ring trigger, 8 primary + 8 direction sectors with exact angles/labels/icons)
- `ParameterLanesViewModel`: BEYOND-style expandable Bezier curve math & ARM take recording
- `MinimalTimelineViewModel`: interactive transport, playhead, polymorphic tracks, pen-draw placeholder
  (`"制作效果"`, min `0.024s`), radial command execution, post-capsule actions, SceneVault drop placement
- `UnifiedStudioViewModel`: live fixture parameter sculpt, macro knobs, offline starters, dynamic
  `IAIRegistry` provider discovery, and `<1.5s` inline AI micro-sculpt (`Enter` Undo / `Esc` revert)
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable
from typing import Any

import msgspec

from wubaiji.application.commands import (
    find_clip_in_tracks,
    get_document_tracks,
    with_document_tracks,
)
from wubaiji.domain.enums import PlaybackState, RecordState, TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, ClipEffectRef, ClipMetadata, ClipTiming, Track
from wubaiji.plugins.tracks.builtin_tracks import BUILTIN_TRACK_KINDS, BuiltinTrackPlugin
from wubaiji.ui.theme.tokens import clamp01

from ..timeline.viewmodel import format_mmss_ff
from ._vm_actions import (
    build_default_post_program,
    compile_clip_post_program,
    delete_minimal_clip,
    duplicate_minimal_clip,
    split_minimal_clip,
    start_minimal_recorder,
    stop_and_commit_minimal_recorder,
)
from ._vm_curves import (
    ParameterLaneRow,
    ParameterLanesViewModel,
    add_curve_point,
    delete_curve_point,
    fit_recorded_take,
    move_bezier_handle,
    move_curve_point,
    shape_curve_segment,
)
from ._vm_radial import (
    RadialHitResult,
    RadialMenuGeometry,
    RadialMenuStateMachine,
    Rect2D,
    angular_distance_deg,
    radial_group_from_distance,
    radial_rate_from_distance,
)
from ._vm_scene_vault import (
    SLOTS_PER_PAGE,
    SceneGestureOutcome,
    ScenePlacementOptions,
    SceneVaultItem,
    SceneVaultViewModel,
)
from ._vm_studio import (
    STUDIO_MACRO_SPECS,
    STUDIO_STARTERS,
    AIProviderChoice,
    MicroSculptPreview,
    StudioStarterPreset,
    UnifiedStudioViewModel,
    validate_micro_sculpt_payload,
)
from ._vm_types import (
    CLICK_VS_DRAG_THRESHOLD_PX,
    DEAD_ZONE_PX,
    DIRECTION_SECTORS,
    DIRECTION_SUBRING_TRIGGER_RADIUS_PX,
    DRAG_GHOST_SIZE_PX,
    EDGE_CENTER_ADOPT_MS,
    FLASH_RELEASE_MS,
    GROUP_COUNT_CHOICES,
    HOLD_MODES,
    MIN_PLACEHOLDER_DURATION_S,
    OBJECT_NAME_DIRECTION,
    OBJECT_NAME_PRIMARY,
    PLACEHOLDER_LABEL,
    POST_CAPSULE_ACTIONS,
    PRESS_HOLD_OPEN_MS,
    PRIMARY_SECTORS,
    RATE_CHOICES,
    SCENE_MIME,
    SCENE_SETTINGS_PREFIX,
    SPRING_INITIAL,
    SPRING_RATE,
    SPRING_TARGET,
    SPRING_ZETA,
    TILE_HEIGHT_PX,
    TILE_ORBIT_PX,
    TILE_WIDTH_PX,
    UNIFIED_STUDIO_INITIAL_SIZES,
    UNIFIED_STUDIO_SPLITTER_OBJECT_NAME,
    UNIFIED_STUDIO_STRETCH_FACTORS,
    WHEEL_ANGLES_DEG,
    WHEEL_CUSHION_PX,
    WHEEL_DIAMETER_PX,
    RadialSector,
    _active_doc,
    _commit_doc,
)


class MinimalTimelineViewModel:
    """Headless ViewModel for `极简时间线` sharing exact `ctx.session`/`ctx.playback`/`ctx.selection` truth."""

    def __init__(
        self,
        ctx: Any,
        *,
        scene_vault: SceneVaultViewModel | None = None,
        parameter_lanes: ParameterLanesViewModel | None = None,
    ) -> None:
        self.ctx = ctx
        self._owns_scene_vault = scene_vault is None
        self._owns_parameter_lanes = parameter_lanes is None
        self.scene_vault = scene_vault if scene_vault is not None else SceneVaultViewModel(ctx)
        self.parameter_lanes = parameter_lanes if parameter_lanes is not None else ParameterLanesViewModel(ctx)
        self.radial = RadialMenuStateMachine()
        self.pen_mode: bool = False
        self.edit_tool: str = "select"  # select | scissors | pen | magnet
        self.magnetic_enabled: bool = True
        self.px_per_sec: float = 52.0
        self.scroll_x_px: float = 0.0
        self.scroll_y_px = 0
        self._duration_source: tuple[Track, ...] | None = None
        self._duration_s = 45.0
        self._playhead_s: float = 0.0
        self._playback_state: PlaybackState = PlaybackState.IDLE
        self._recording: bool = False
        self._record_start_s: float = 0.0
        self._record_track_id: str = ""
        self._armed_track_ids: set[str] = set()
        self._drop_preview: tuple[str, float, float, str] | None = None
        self._status_message: str = ""
        self._last_post_compile_result: tuple[str, int, bool, str] | None = None
        self._listeners: list[Callable[[], None]] = []
        self._unsubs: list[Callable[[], Any]] = []
        self._bind_services()

    def _bind_services(self) -> None:
        session = getattr(self.ctx, "session", None)
        if session is not None and hasattr(session, "subscribe_changes"):
            unsub = session.subscribe_changes(self._on_document_changed)
            if callable(unsub):
                self._unsubs.append(unsub)
        selection = getattr(self.ctx, "selection", None)
        if selection is not None and hasattr(selection, "subscribe"):
            unsub = selection.subscribe(lambda _event: self._notify())
            if callable(unsub):
                self._unsubs.append(unsub)
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "subscribe"):
            for topic, handler in (
                ("playback.telemetry", self._on_playback_telemetry),
                ("recorder.state_changed", self._on_recorder_state_changed),
            ):
                unsub = events.subscribe(topic, handler)
                if callable(unsub):
                    self._unsubs.append(unsub)
        playback = getattr(self.ctx, "playback", None)
        if playback is not None and hasattr(playback, "telemetry"):
            telem = playback.telemetry()
            if telem is not None:
                self._playhead_s = max(0.0, float(getattr(telem, "position_s", 0.0)))
                state = getattr(telem, "state", PlaybackState.IDLE)
                if isinstance(state, PlaybackState):
                    self._playback_state = state
        recorder = getattr(self.ctx, "recorder", None)
        if recorder is not None and hasattr(recorder, "state"):
            self._recording = bool(recorder.state != RecordState.IDLE)

    def dispose(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        if self._owns_scene_vault:
            self.scene_vault.dispose()
        if self._owns_parameter_lanes and hasattr(self.parameter_lanes, "dispose"):
            self.parameter_lanes.dispose()
        self._listeners.clear()
        self._duration_source = None

    def _on_document_changed(self, doc: ProjectDocument) -> None:
        tracks = get_document_tracks(doc)
        if self._duration_source is not tracks:
            self._duration_source = None
        self._notify()

    def _on_playback_telemetry(self, payload: Any) -> None:
        if payload is None:
            return
        pos = getattr(payload, "position_s", None)
        state = getattr(payload, "state", None)
        if isinstance(pos, (int, float)) and math.isfinite(pos):
            self._playhead_s = max(0.0, float(pos))
        if isinstance(state, PlaybackState):
            self._playback_state = state
        self._notify()

    def _on_recorder_state_changed(self, state: Any) -> None:
        self._recording = bool(state != RecordState.IDLE) if isinstance(state, RecordState) else bool(state)
        self._notify()

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    @property
    def document(self) -> ProjectDocument:
        return _active_doc(self.ctx)

    @property
    def tracks(self) -> tuple[Track, ...]:
        return get_document_tracks(self.document)

    @property
    def bpm(self) -> float:
        raw = float(self.document.metadata.bpm or 120.0)
        return raw if math.isfinite(raw) and raw > 0.0 else 120.0

    @property
    def timecode_fps(self) -> float:
        raw = float(self.document.metadata.timecode_fps or 25.0)
        return raw if math.isfinite(raw) and raw > 0.0 else 25.0

    @property
    def playhead_s(self) -> float:
        return self._playhead_s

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
        self._notify()
        return pos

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

    def toggle_play_pause(self) -> None:
        if self.is_playing:
            self.pause()
        else:
            self.play()

    def _finish_recording(self) -> Clip | None:
        self._recording = False
        if self.parameter_lanes.is_recording_take:
            self.parameter_lanes.finish_take()
        clip = stop_and_commit_minimal_recorder(
            self.ctx,
            self.document,
            start_time_s=self._record_start_s,
            preferred_track_id=self._record_track_id,
        )
        if clip is not None:
            self._select_clip(clip.id)
            self._status_message = f"已停止录制并写入片段「{clip.metadata.label or clip.id}」"
        return clip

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
            self._record_start_s = self._playhead_s
            tid, started = start_minimal_recorder(
                self.ctx,
                self.document,
                self._armed_track_ids,
                # Existing minimal recordings use MM:SS.ff even when the readout shows hours.
                "录制 " + ":".join(self.formatted_playhead().split(":")[-2:]),
            )
            self._record_track_id = tid
            self._recording = started
            if started:
                self.parameter_lanes.begin_take()
                self._status_message = "正在录制实时 DMX 片段…"
        recording_now = self.is_recording
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish("minimal.record_toggled", {"recording": recording_now})
        self._notify()
        return recording_now

    def set_edit_tool(self, tool: str) -> None:
        self.edit_tool = str(tool or "select")
        self.pen_mode = self.edit_tool == "pen"
        self._notify()

    def scroll_to(self, x: float, y: int) -> None:
        x, y = max(0.0, x), max(0, y)
        if (x, y) != (self.scroll_x_px, self.scroll_y_px):
            self.scroll_x_px, self.scroll_y_px = x, y
            self._notify()

    def zoom_at(self, factor: float, anchor_px: float = 0.0) -> float:
        at_s = (self.scroll_x_px + anchor_px) / self.px_per_sec
        self.px_per_sec = max(8.0, min(600.0, self.px_per_sec * factor))
        self.scroll_x_px = max(0.0, at_s * self.px_per_sec - anchor_px)
        self._notify()
        return self.px_per_sec

    def zoom_in(self) -> float:
        return self.zoom_at(1.25)

    def zoom_out(self) -> float:
        return self.zoom_at(0.8)

    def zoom_fit(self, viewport_w: float = 800.0) -> float:
        dur = max(12.0, self.content_duration_s()) * 1.08
        self.px_per_sec = max(8.0, min(600.0, max(120.0, float(viewport_w)) / dur))
        self.scroll_x_px = 0.0
        self._notify()
        return self.px_per_sec

    def content_duration_s(self) -> float:
        tracks = self.tracks
        if self._duration_source is not tracks:
            self._duration_s = max(45.0, max((c.end_time for t in tracks for c in t.clips), default=0.0))
            self._duration_source = tracks
        return self._duration_s

    def add_track(self, kind: TrackKind = TrackKind.DMX, name: str = "") -> Track:
        tid = f"trk_{uuid.uuid4().hex[:10]}"
        plugin = BuiltinTrackPlugin(kind) if kind in BUILTIN_TRACK_KINDS else BuiltinTrackPlugin(TrackKind.DMX)
        new_track = plugin.create_default_track(tid, name or plugin.display_name)
        doc = self.document
        _commit_doc(
            self.ctx,
            with_document_tracks(doc, (*get_document_tracks(doc), new_track)),
            label=f"添加轨道: {new_track.name}",
        )
        self._status_message = f"已添加轨道「{new_track.name}」"
        self._notify()
        return new_track

    def toggle_track_flag(self, track_id: str, flag: str) -> bool:
        if flag == "arm":
            if track_id in self._armed_track_ids:
                self._armed_track_ids.remove(track_id)
            else:
                self._armed_track_ids.add(track_id)
            self._notify()
            return True
        doc = self.document
        tracks = get_document_tracks(doc)
        updated: list[Track] = []
        changed = False
        for tr in tracks:
            if tr.id == track_id and flag in ("muted", "solo"):
                updated.append(msgspec.structs.replace(tr, **{flag: not getattr(tr, flag)}))
                changed = True
            else:
                updated.append(tr)
        if not changed:
            return False
        _commit_doc(self.ctx, with_document_tracks(doc, updated), label=f"切换轨道状态: {flag}")
        self._notify()
        return True

    def is_track_armed(self, track_id: str) -> bool:
        return track_id in self._armed_track_ids

    @property
    def status_message(self) -> str:
        return self._status_message

    @property
    def last_post_compile_result(self) -> tuple[str, int, bool, str] | None:
        return self._last_post_compile_result

    @property
    def drop_preview(self) -> tuple[str, float, float, str] | None:
        return self._drop_preview

    @staticmethod
    def is_placeholder(clip: Clip) -> bool:
        return (
            clip.effect.preset_name == PLACEHOLDER_LABEL and not clip.frames and clip.effect.effect_program_v3 is None
        )

    def can_pen_draw(self, *, alt_modifier: bool = False) -> bool:
        return self.pen_mode or bool(alt_modifier)

    def create_placeholder(self, track_id: str, start_s: float, end_s: float) -> Clip | None:
        """Create a Minimal Mode `"制作效果"` placeholder clip (`duration >= 0.024s`)."""
        left, right = sorted((max(0.0, float(start_s)), max(0.0, float(end_s))))
        dur = right - left
        if dur < MIN_PLACEHOLDER_DURATION_S:
            return None
        doc = self.document
        tracks = get_document_tracks(doc)
        target = next((t for t in tracks if t.id == track_id and t.kind == TrackKind.DMX), None)
        if target is None:
            return None
        sel = getattr(self.ctx, "selection", None)
        raw_fids = getattr(sel, "fixture_ids", None) if sel is not None else None
        if raw_fids is None and sel is not None:
            raw_fids = getattr(sel, "selected_fixture_ids", ())
        fixture_ids = tuple(str(f) for f in (raw_fids or ()))
        clip = Clip(
            id=f"clip_{uuid.uuid4().hex[:10]}",
            track_id=target.id,
            clip_universes=target.universes or (1,),
            timing=ClipTiming(start_time=left, duration=dur, source_duration=dur),
            effect=ClipEffectRef(preset_name=PLACEHOLDER_LABEL),
            metadata=ClipMetadata(label=PLACEHOLDER_LABEL),
        )
        if fixture_ids:
            clip = msgspec.structs.replace(
                clip,
                sequential=msgspec.structs.replace(clip.sequential, base_order_fixture_ids=fixture_ids),
            )
        updated = [
            msgspec.structs.replace(tr, clips=tuple(sorted([*tr.clips, clip], key=lambda c: (c.start_time, c.id))))
            if tr.id == target.id
            else tr
            for tr in tracks
        ]
        _commit_doc(self.ctx, with_document_tracks(doc, updated), label=f"绘制占位片段: {PLACEHOLDER_LABEL}")
        self._select_clip(clip.id)
        self._notify()
        return clip

    def preview_scene_drop(self, scene_id: str, track_id: str, start_s: float) -> tuple[str, float, float, str] | None:
        scene = self.scene_vault.get_scene(scene_id)
        if scene is None:
            self._drop_preview = None
            return None
        opts = self.scene_vault.options
        dur = opts.duration_seconds(self.bpm)
        hold_map: dict[str, str] = {v: k for k, v in HOLD_MODES}
        hold_label = hold_map.get(opts.hold_mode, "不保持")
        self._drop_preview = (track_id, max(0.0, float(start_s)), dur, f"{dur:.2f}s · {hold_label} · {scene.name}")
        self._notify()
        return self._drop_preview

    def clear_drop_preview(self) -> None:
        if self._drop_preview is not None:
            self._drop_preview = None
            self._notify()

    def drop_scene(self, scene_id: str, track_id: str, start_s: float) -> Clip | None:
        scene = self.scene_vault.get_scene(scene_id)
        self._drop_preview = None
        if scene is None:
            return None
        doc = self.document
        tracks = get_document_tracks(doc)
        target = next((t for t in tracks if t.id == track_id and t.kind == TrackKind.DMX), None)
        if target is None:
            return None
        clip = self.scene_vault.build_drop_clip(
            scene,
            track_id=target.id,
            start_time_s=start_s,
            bpm=self.bpm,
            universes=target.universes or (1,),
        )
        updated = [
            msgspec.structs.replace(tr, clips=tuple(sorted([*tr.clips, clip], key=lambda c: (c.start_time, c.id))))
            if tr.id == target.id
            else tr
            for tr in tracks
        ]
        _commit_doc(self.ctx, with_document_tracks(doc, updated), label=f"投递场景: {scene.name}")
        self._status_message = f"已将「{scene.name}」投递到时间线"
        self._select_clip(clip.id)
        self._notify()
        return clip

    def _select_clip(self, clip_id: str) -> None:
        sel = getattr(self.ctx, "selection", None)
        if sel is not None:
            if hasattr(sel, "set_clips"):
                sel.set_clips((clip_id,))
            elif hasattr(sel, "selected_clip_ids"):
                sel.selected_clip_ids = (clip_id,)

    def _mutate_clip(self, clip_id: str, *, label: str, transform: Callable[[Clip], Clip]) -> Clip | None:
        doc = self.document
        tracks = get_document_tracks(doc)
        track, clip = find_clip_in_tracks(tracks, clip_id)
        if track is None or clip is None:
            return None
        new_clip = transform(clip)
        updated = [
            msgspec.structs.replace(tr, clips=tuple(new_clip if c.id == clip.id else c for c in tr.clips))
            if tr.id == track.id
            else tr
            for tr in tracks
        ]
        _commit_doc(self.ctx, with_document_tracks(doc, updated), label=label)
        self._notify()
        return new_clip

    def split_clip(self, clip_id: str, split_time_s: float | None = None) -> tuple[Clip, Clip] | None:
        """Split `clip_id` at `split_time_s` (default playhead inside clip, else midpoint)."""
        res = split_minimal_clip(self.ctx, self.document, clip_id, self._playhead_s, split_time_s)
        if res is None:
            return None
        left_clip, right_clip = res
        self._status_message = f"已切分片段「{left_clip.metadata.label or left_clip.id}」"
        self._select_clip(right_clip.id)
        self._notify()
        return res

    def duplicate_clip(self, clip_id: str) -> Clip | None:
        """Duplicate `clip_id` immediately after its end time."""
        dup = duplicate_minimal_clip(self.ctx, self.document, clip_id)
        if dup is None:
            return None
        self._status_message = f"已复制片段「{dup.metadata.label or dup.id}」"
        self._select_clip(dup.id)
        self._notify()
        return dup

    def delete_clip(self, clip_id: str) -> bool:
        """Delete `clip_id` cleanly via CommandBus."""
        removed = delete_minimal_clip(self.ctx, self.document, clip_id)
        if removed is None:
            return False
        self._status_message = f"已删除片段「{removed.metadata.label or removed.id}」"
        self._notify()
        return True

    def _execute_radial_studio_or_post(self, clip_id: str, action_id: str) -> bool:
        _, clip = find_clip_in_tracks(self.tracks, clip_id)
        if clip is None:
            return False
        self._select_clip(clip_id)
        label = clip.metadata.label or clip.id
        if action_id == "post":
            if not clip.post.post_process_programs:
                default_prog = build_default_post_program()
                self._mutate_clip(
                    clip_id,
                    label="添加 AI 后处理",
                    transform=lambda c: msgspec.structs.replace(
                        c,
                        post=msgspec.structs.replace(
                            c.post,
                            post_process_programs=(*c.post.post_process_programs, default_prog),
                        ),
                    ),
                )
            self.parameter_lanes.open_for_clip(clip_id)
            self._status_message = f"已为片段「{label}」开启 AI 后处理与参数轨"
        else:
            self._status_message = f"已在统一效果创作台载入片段「{label}」"
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish(f"minimal.radial.{action_id}", {"clip_id": clip_id})
        self._notify()
        return True

    def _execute_radial_edit(self, clip_id: str) -> bool:
        _, clip = find_clip_in_tracks(self.tracks, clip_id)
        if clip is None:
            return False
        split_res = self.split_clip(clip_id)
        if split_res is None and self.duplicate_clip(clip_id) is None:
            return False
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish("minimal.radial.edit", {"clip_id": clip_id, "op": "split" if split_res else "duplicate"})
        return True

    def execute_radial_action(
        self,
        clip_id: str,
        action_id: str,
        *,
        is_direction: bool = False,
        measured_rate: float | None = None,
        measured_group_count: int | None = None,
    ) -> bool:
        """Apply an 8-sector primary or 8-direction sub-ring radial menu action."""
        if is_direction:
            return (
                self._mutate_clip(
                    clip_id,
                    label=f"设置过渡方向: {action_id}",
                    transform=lambda c: msgspec.structs.replace(
                        c,
                        fade=msgspec.structs.replace(
                            c.fade,
                            fade_direction=action_id,
                            fade_in_direction=action_id,
                            fade_out_direction=action_id,
                        ),
                    ),
                )
                is not None
            )

        if action_id == "tracking":
            return (
                self._mutate_clip(
                    clip_id,
                    label="切换灯跟踪",
                    transform=lambda c: msgspec.structs.replace(
                        c,
                        light_tracking=msgspec.structs.replace(c.light_tracking, enabled=not c.light_tracking.enabled),
                    ),
                )
                is not None
            )

        if action_id == "groups":
            count = measured_group_count or 2
            return (
                self._mutate_clip(
                    clip_id,
                    label=f"设置分组: {count} 组",
                    transform=lambda c: msgspec.structs.replace(
                        c, sequential=msgspec.structs.replace(c.sequential, fade_groups=max(1, int(count)))
                    ),
                )
                is not None
            )

        if action_id == "rate":
            rate = measured_rate if measured_rate is not None else 1.0
            return (
                self._mutate_clip(
                    clip_id,
                    label=f"调整速率: {rate:g}×",
                    transform=lambda c: msgspec.structs.replace(
                        c, timing=msgspec.structs.replace(c.timing, playback_rate=max(0.05, min(16.0, float(rate))))
                    ),
                )
                is not None
            )

        if action_id == "lanes":
            return self.parameter_lanes.toggle_for_clip(clip_id)

        if action_id in ("studio", "post"):
            return self._execute_radial_studio_or_post(clip_id, action_id)

        if action_id == "edit":
            return self._execute_radial_edit(clip_id)

        return False

    def handle_post_capsule_action(self, clip_id: str, action: str, *, program_index: int = 0) -> bool:
        """Execute post-capsule actions: `menu` | `toggle` | `compile` | `remove`."""
        if action not in POST_CAPSULE_ACTIONS:
            return False
        if action == "toggle":

            def _toggle(c: Clip) -> Clip:
                progs = list(c.post.post_process_programs)
                if 0 <= program_index < len(progs):
                    progs[program_index] = msgspec.structs.replace(
                        progs[program_index], enabled=not progs[program_index].enabled
                    )
                return msgspec.structs.replace(
                    c,
                    post=msgspec.structs.replace(c.post, post_process_programs=tuple(progs)),
                )

            return self._mutate_clip(clip_id, label="切换后处理状态", transform=_toggle) is not None
        if action == "remove":

            def _remove(c: Clip) -> Clip:
                progs = [p for i, p in enumerate(c.post.post_process_programs) if i != program_index]
                return msgspec.structs.replace(
                    c,
                    post=msgspec.structs.replace(c.post, post_process_programs=tuple(progs)),
                )

            return self._mutate_clip(clip_id, label="移除后处理", transform=_remove) is not None
        if action == "compile":
            return self._compile_post_program(clip_id, program_index)
        return self._open_post_capsule_menu(clip_id, program_index)

    def _compile_post_program(self, clip_id: str, program_index: int) -> bool:
        _, clip = find_clip_in_tracks(self.tracks, clip_id)
        if clip is None:
            return False
        ok, name, detail = compile_clip_post_program(clip, program_index)
        if not name and detail == "索引越界":
            return False
        self._last_post_compile_result = (clip_id, program_index, ok, detail)
        self._status_message = f"后处理「{name}」编译校验通过" if ok else f"后处理「{name}」编译失败: {detail}"
        if ok:
            events = getattr(self.ctx, "events", None)
            if events is not None and hasattr(events, "publish"):
                events.publish("minimal.post_capsule.compile", {"clip_id": clip_id, "index": program_index, "ok": True})
        self._notify()
        return ok

    def _open_post_capsule_menu(self, clip_id: str, program_index: int) -> bool:
        _, clip = find_clip_in_tracks(self.tracks, clip_id)
        if clip is None:
            return False
        self._select_clip(clip_id)
        self.parameter_lanes.open_for_clip(clip_id)
        self._status_message = f"已展开片段「{clip.metadata.label or clip.id}」后处理菜单与参数轨"
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish("minimal.post_capsule.menu", {"clip_id": clip_id, "index": program_index})
        self._notify()
        return True


__all__ = [
    "CLICK_VS_DRAG_THRESHOLD_PX",
    "DEAD_ZONE_PX",
    "DIRECTION_SECTORS",
    "DIRECTION_SUBRING_TRIGGER_RADIUS_PX",
    "DRAG_GHOST_SIZE_PX",
    "EDGE_CENTER_ADOPT_MS",
    "FLASH_RELEASE_MS",
    "GROUP_COUNT_CHOICES",
    "HOLD_MODES",
    "MIN_PLACEHOLDER_DURATION_S",
    "OBJECT_NAME_DIRECTION",
    "OBJECT_NAME_PRIMARY",
    "PLACEHOLDER_LABEL",
    "POST_CAPSULE_ACTIONS",
    "PRESS_HOLD_OPEN_MS",
    "PRIMARY_SECTORS",
    "RATE_CHOICES",
    "SCENE_MIME",
    "SCENE_SETTINGS_PREFIX",
    "SLOTS_PER_PAGE",
    "SPRING_INITIAL",
    "SPRING_RATE",
    "SPRING_TARGET",
    "SPRING_ZETA",
    "STUDIO_MACRO_SPECS",
    "STUDIO_STARTERS",
    "TILE_HEIGHT_PX",
    "TILE_ORBIT_PX",
    "TILE_WIDTH_PX",
    "UNIFIED_STUDIO_INITIAL_SIZES",
    "UNIFIED_STUDIO_SPLITTER_OBJECT_NAME",
    "UNIFIED_STUDIO_STRETCH_FACTORS",
    "WHEEL_ANGLES_DEG",
    "WHEEL_CUSHION_PX",
    "WHEEL_DIAMETER_PX",
    "AIProviderChoice",
    "MicroSculptPreview",
    "MinimalTimelineViewModel",
    "ParameterLaneRow",
    "ParameterLanesViewModel",
    "RadialHitResult",
    "RadialMenuGeometry",
    "RadialMenuStateMachine",
    "RadialSector",
    "Rect2D",
    "SceneGestureOutcome",
    "ScenePlacementOptions",
    "SceneVaultItem",
    "SceneVaultViewModel",
    "StudioStarterPreset",
    "UnifiedStudioViewModel",
    "add_curve_point",
    "angular_distance_deg",
    "clamp01",
    "delete_curve_point",
    "fit_recorded_take",
    "move_bezier_handle",
    "move_curve_point",
    "radial_group_from_distance",
    "radial_rate_from_distance",
    "shape_curve_segment",
    "validate_micro_sculpt_payload",
]
