"""Core headless TimelineViewModel state, viewport, snap, track ops, and selection (zero Qt)."""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Sequence
from typing import Any

import msgspec

from wubaiji.application.commands import get_document_tracks, with_document_tracks
from wubaiji.application.project_session import TOPIC_PROJECT_CREATED, TOPIC_PROJECT_OPENED
from wubaiji.domain.audio import AudioFeatures, BeatGrid, MusicStructureEvent
from wubaiji.domain.enums import PlaybackState, RecordState, TrackKind
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import Clip, LoopRegion, TimelineMarker, Track, normalize_lead_seconds

from ._landmarks import AudioGrid, ClipEdges, GridLines, MarkerIndex, nearest
from ._vm_types import (
    DEFAULT_BPM,
    DEFAULT_FPS,
    DEFAULT_MAGNETIC_TARGETS,
    MAGNET_PX,
    MAX_PX_PER_SEC,
    MIN_PX_PER_SEC,
    SNAP_HIT_EPS_PX,
    SNAP_MODES,
    SNAP_OFF,
    TRACK_KIND_META,
    DocumentMutationCommand,
    DragSession,
    SnapResult,
    SubLaneDescriptor,
    TimelineViewport,
    TrackLaneRow,
    _default_sublanes_for_track,
    _positive_or,
    grid_snap_time,
)


class _TimelineViewModelBase:
    """Headless ViewModel for Classic Timeline panel, 100% decoupled from Qt."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self._viewport = TimelineViewport()
        self._snap_mode: str = SNAP_OFF
        self._magnetic_enabled: bool = True
        self._magnetic_targets: set[str] = set(DEFAULT_MAGNETIC_TARGETS)
        self._show_grid: bool = True
        self._recording: bool = False
        self._record_start_s: float = 0.0
        self._record_track_id: str = ""
        self._precharge_global: bool = False
        self._playhead_s: float = 0.0
        self._playback_state: PlaybackState = PlaybackState.IDLE

        self._selected_clip_ids: list[str] = []
        self._selected_track_ids: list[str] = []
        self._armed_track_ids: set[str] = set()
        self._locked_track_ids: set[str] = set()
        self._expanded_track_ids: set[str] = set()
        self._row_source: tuple[Track, ...] | None = None
        self._rows: tuple[TrackLaneRow, ...] = ()
        self._sublane_cache: dict[str, tuple[TrackKind, tuple[Clip, ...], tuple[SubLaneDescriptor, ...]]] = {}

        self._beat_grid: BeatGrid | None = None
        self._structure_events: tuple[MusicStructureEvent, ...] = ()
        self._audio_duration_s = 0.0
        self._audio_start_s: float | None = None
        self._section_boundaries: tuple[float, ...] = ()
        self._audio_grid = AudioGrid()
        self._marker_index = MarkerIndex(())
        self._clip_edges = ClipEdges(())
        self._waveform_peaks: dict[str, tuple[float, ...]] = {}

        self._drag: DragSession | None = None
        self._drag_document: ProjectDocument | None = None
        self._clipboard: tuple[Clip, ...] = ()
        self._track_height_resolver: Callable[[Track, int], int] | None = None
        self._listeners: list[Callable[[], None]] = []
        self._unsubscribers: list[Callable[[], Any]] = []

        self._bind_services()

    # ── Lifecycle & Subscriptions ────────────────────────────────────────────

    def _bind_services(self) -> None:
        session = getattr(self.ctx, "session", None)
        if session is not None and hasattr(session, "subscribe_changes"):
            unsub = session.subscribe_changes(self._on_document_changed)
            if callable(unsub):
                self._unsubscribers.append(unsub)

        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "subscribe"):
            for topic, handler in (
                ("playback.telemetry", self._on_playback_telemetry),
                ("recorder.state_changed", self._on_recorder_state_changed),
                ("audio.features_ready", self._on_features_ready),
                ("audio.features_cleared", self._reset_audio_grid),
                ("audio.beat_grid", self._on_beat_grid_event),
                ("audio.structure_events", self._on_structure_events),
                (TOPIC_PROJECT_CREATED, self._reset_audio_grid),
                (TOPIC_PROJECT_OPENED, self._reset_audio_grid),
                ("selection.changed", self._on_selection_event),
            ):
                unsub = events.subscribe(topic, handler)
                if callable(unsub):
                    self._unsubscribers.append(unsub)

        audio = getattr(self.ctx, "audio", None)
        if audio is not None and hasattr(audio, "beat_grid"):
            grid = audio.beat_grid()
            if grid is not None:
                self.set_beat_grid(grid)

        sel = getattr(self.ctx, "selection", None)
        if sel is not None and hasattr(sel, "subscribe"):
            unsub = sel.subscribe(self._on_selection_event)
            if callable(unsub):
                self._unsubscribers.append(unsub)

        self._pull_selection_from_store()
        self._sync_playback_telemetry()
        recorder = getattr(self.ctx, "recorder", None)
        if recorder is not None and hasattr(recorder, "state"):
            self._recording = bool(recorder.state != RecordState.IDLE)

    def dispose(self) -> None:
        for unsub in self._unsubscribers:
            unsub()
        self._unsubscribers.clear()
        self._listeners.clear()
        self._sublane_cache.clear()
        self._row_source, self._rows = None, ()

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    def set_track_height_resolver(self, resolver: Callable[[Track, int], int] | None) -> None:
        """Register an optional height resolver (e.g. Atmosphere Mode track morphing)."""
        self._track_height_resolver = resolver
        self.notify_layout_changed()

    def notify_layout_changed(self) -> None:
        """Drop shared row geometry when heights, expansion or button state change."""
        self._row_source, self._rows = None, ()
        self._notify()

    def _clear_drag(self) -> None:
        self._drag = None
        self._drag_document = None

    def _on_document_changed(self, _doc: ProjectDocument) -> None:
        # A preview belongs to the original document, even when the new IDs match.
        self._clear_drag()
        self._audio_start_s = None
        tracks = get_document_tracks(_doc)
        if self._row_source is not tracks:
            self._row_source, self._rows = None, ()
        if self._clip_edges.tracks is not tracks:
            self._clip_edges = ClipEdges(())
        if self._sublane_cache:
            self._sublane_cache = {
                track.id: entry
                for track in tracks
                if (entry := self._sublane_cache.get(track.id)) is not None
                and entry[0] == track.kind
                and entry[1] is track.clips
            }
        self._notify()

    def _on_playback_telemetry(self, payload: Any) -> None:
        if payload is not None:
            pos = getattr(payload, "position_s", None)
            state = getattr(payload, "state", None)
            if isinstance(pos, (int, float)) and math.isfinite(pos):
                self._playhead_s = max(0.0, float(pos))
            if isinstance(state, PlaybackState):
                self._playback_state = state
            self._notify()

    def _on_recorder_state_changed(self, state: Any) -> None:
        if isinstance(state, RecordState):
            self._recording = state != RecordState.IDLE
        else:
            self._recording = bool(state)
        self._notify()

    def _on_features_ready(self, payload: object) -> None:
        if isinstance(payload, AudioFeatures):
            self.set_audio_features(payload)

    def _reset_audio_grid(self, _payload: object) -> None:
        self._structure_events = ()
        self.set_audio_features(None)

    def _on_beat_grid_event(self, payload: Any) -> None:
        if isinstance(payload, BeatGrid):
            self.set_beat_grid(payload)

    def _on_structure_events(self, payload: Any) -> None:
        if isinstance(payload, Sequence):
            self.set_structure_events(tuple(e for e in payload if isinstance(e, MusicStructureEvent)))

    def _on_selection_event(self, _payload: Any) -> None:
        self._pull_selection_from_store()
        self._notify()

    def _sync_playback_telemetry(self) -> None:
        playback = getattr(self.ctx, "playback", None)
        if playback is not None and hasattr(playback, "telemetry"):
            telem = playback.telemetry()
            if telem is not None:
                self._playhead_s = max(0.0, float(getattr(telem, "position_s", 0.0)))
                state = getattr(telem, "state", PlaybackState.IDLE)
                if isinstance(state, PlaybackState):
                    self._playback_state = state

    # ── Document Access & Commit Boundary ────────────────────────────────────

    @property
    def document(self) -> ProjectDocument:
        session = getattr(self.ctx, "session", None)
        if session is not None and getattr(session, "document", None) is not None:
            return session.document
        return ProjectDocument()

    @property
    def tracks(self) -> tuple[Track, ...]:
        return get_document_tracks(self.document)

    @property
    def audio_start_s(self) -> float:
        """Place source-relative notes once per document, preserving an explicit zero."""
        if self._audio_start_s is None:
            doc = self.document
            program = doc.active_program()
            start = doc.substores.audio_clip_state.start_time
            # MCP can replace the root audio before the programme has adopted its new path.
            if program is not None and (
                not program.audio_path or not doc.metadata.audio_path or program.audio_path == doc.metadata.audio_path
            ):
                start = program.audio_clip_state.get("start_time", start)
            try:
                self._audio_start_s = 0.0 if isinstance(start, bool) else _positive_or(start, 0.0)
            except OverflowError:
                self._audio_start_s = 0.0
        return self._audio_start_s

    @property
    def bpm(self) -> float:
        return _positive_or(self.document.metadata.bpm, DEFAULT_BPM)

    @property
    def timecode_fps(self) -> float:
        return _positive_or(self.document.metadata.timecode_fps, DEFAULT_FPS)

    @property
    def markers(self) -> tuple[TimelineMarker, ...]:
        return self.document.markers

    @property
    def _indexed_markers(self) -> MarkerIndex:
        markers = self.markers
        if self._marker_index.markers is not markers:
            self._marker_index = MarkerIndex(markers)
        return self._marker_index

    def visible_marker_indices(self, left_margin_px: float = 0.0) -> tuple[int, ...]:
        return self._indexed_markers.between(
            self.px_to_time(-left_margin_px), self.px_to_time(self.viewport.viewport_width_px)
        )

    def marker_at(self, x_px: float, radius_px: float) -> int | None:
        return self._indexed_markers.hit(self.px_to_time(x_px), radius_px / self.viewport.px_per_sec)

    @property
    def _indexed_edges(self) -> ClipEdges:
        tracks = self.tracks
        if self._clip_edges.tracks is not tracks:
            self._clip_edges = ClipEdges(tracks)
        return self._clip_edges

    @property
    def loop_region(self) -> LoopRegion | None:
        return self.document.loop

    def _commit_document(
        self,
        new_doc: ProjectDocument,
        *,
        label: str,
        bump_patch_rev: bool = False,
    ) -> ProjectDocument:
        commands = getattr(self.ctx, "commands", None)
        if commands is not None and hasattr(commands, "execute"):
            cmd = DocumentMutationCommand(label=label, document=new_doc, bump_patch_rev=bump_patch_rev)
            result = commands.execute(cmd)
            if isinstance(result, ProjectDocument):
                self._notify()
                return result
        session = getattr(self.ctx, "session", None)
        if session is not None and hasattr(session, "replace_document"):
            committed = session.replace_document(
                new_doc,
                label=label,
                record_undo=True,
                bump_patch_rev=bump_patch_rev,
            )
            self._notify()
            return committed
        self._notify()
        return new_doc

    # ── Viewport & Zoom/Pan Controls ─────────────────────────────────────────

    @property
    def viewport(self) -> TimelineViewport:
        return self._viewport

    def set_viewport_size(self, width_px: float, height_px: float) -> None:
        self._viewport = TimelineViewport(
            px_per_sec=self._viewport.px_per_sec,
            scroll_x_px=self._viewport.scroll_x_px,
            scroll_y_px=self._viewport.scroll_y_px,
            viewport_width_px=max(1.0, float(width_px)),
            viewport_height_px=max(1.0, float(height_px)),
        )
        self._notify()

    def time_to_px(self, time_s: float) -> float:
        return self._viewport.time_to_px(time_s)

    def px_to_time(self, x_px: float) -> float:
        return self._viewport.px_to_time(x_px)

    def zoom_at(self, factor: float, *, anchor_x_px: float | None = None) -> float:
        self._viewport = self._viewport.zoomed(factor, anchor_x_px=anchor_x_px)
        self._notify()
        return self._viewport.px_per_sec

    def zoom_in(self, *, anchor_x_px: float | None = None) -> float:
        return self.zoom_at(1.25, anchor_x_px=anchor_x_px)

    def zoom_out(self, *, anchor_x_px: float | None = None) -> float:
        return self.zoom_at(0.8, anchor_x_px=anchor_x_px)

    def pan_by_px(self, dx_px: float, dy_px: float = 0.0) -> None:
        self._viewport = self._viewport.panned(dx_px, dy_px)
        self._notify()

    def set_scroll(self, *, scroll_x_px: float | None = None, scroll_y_px: float | None = None) -> None:
        self._viewport = TimelineViewport(
            px_per_sec=self._viewport.px_per_sec,
            scroll_x_px=self._viewport.scroll_x_px if scroll_x_px is None else max(0.0, float(scroll_x_px)),
            scroll_y_px=self._viewport.scroll_y_px if scroll_y_px is None else max(0.0, float(scroll_y_px)),
            viewport_width_px=self._viewport.viewport_width_px,
            viewport_height_px=self._viewport.viewport_height_px,
        )
        self._notify()

    def content_duration_s(self) -> float:
        end_s = max(10.0, self._indexed_edges.end)
        marker_times = self._indexed_markers.times
        if marker_times:
            end_s = max(end_s, marker_times[-1])
        if self.loop_region is not None:
            end_s = max(end_s, self.loop_region.end)
        guide = getattr(self.ctx, "music_guide", None)
        index = guide.index if guide is not None else None
        audio_duration = max(self._audio_duration_s, index.duration_s if index is not None else 0.0)
        return max(end_s, self.audio_start_s + audio_duration) if audio_duration > 0.0 else end_s

    def zoom_fit(self, *, padding_ratio: float = 1.06) -> float:
        duration = max(1.0, self.content_duration_s()) * max(1.0, float(padding_ratio))
        width = max(64.0, self._viewport.viewport_width_px)
        target_scale = max(MIN_PX_PER_SEC, min(MAX_PX_PER_SEC, width / duration))
        self._viewport = TimelineViewport(
            px_per_sec=target_scale,
            scroll_x_px=0.0,
            scroll_y_px=self._viewport.scroll_y_px,
            viewport_width_px=self._viewport.viewport_width_px,
            viewport_height_px=self._viewport.viewport_height_px,
        )
        self._notify()
        return self._viewport.px_per_sec

    # ── Audio Landmarks, BeatGrid & MusicStructureEvents ─────────────────────

    @property
    def beat_grid(self) -> BeatGrid | None:
        return self._beat_grid

    @property
    def structure_events(self) -> tuple[MusicStructureEvent, ...]:
        return self._structure_events

    def set_beat_grid(self, grid: BeatGrid | None) -> None:
        self._beat_grid = grid
        self._audio_grid.set_beats(grid)
        self._notify()

    def set_structure_events(self, events: Sequence[MusicStructureEvent]) -> None:
        self._structure_events = tuple(events)
        self._audio_grid.set_sections(self._section_boundaries, self._structure_events)
        self._notify()

    def set_audio_features(self, features: AudioFeatures | None) -> None:
        self._audio_duration_s = features.duration if features else 0.0
        self._section_boundaries = features.section_boundaries if features else ()
        self._audio_grid.set_sections(self._section_boundaries, self._structure_events)
        self.set_beat_grid(features.beat_grid() if features else None)

    def visible_grid(self) -> GridLines:
        return self._audio_grid.project(self._viewport, self.bpm)

    def set_waveform_peaks(self, track_id: str, peaks: Sequence[float]) -> None:
        self._waveform_peaks[str(track_id)] = tuple(max(0.0, min(1.0, float(v))) for v in peaks)
        self._notify()

    def waveform_peaks(self, track_id: str) -> tuple[float, ...]:
        return self._waveform_peaks.get(str(track_id), ())

    # ── Snap & Magnetic Target Calculation ───────────────────────────────────

    @property
    def snap_mode(self) -> str:
        return self._snap_mode

    def set_snap_mode(self, mode: str) -> str:
        norm = str(mode or "").strip().lower()
        self._snap_mode = norm if norm in SNAP_MODES else SNAP_OFF
        self._notify()
        return self._snap_mode

    def cycle_snap_mode(self) -> str:
        idx = SNAP_MODES.index(self._snap_mode)
        return self.set_snap_mode(SNAP_MODES[(idx + 1) % len(SNAP_MODES)])

    @property
    def magnetic_enabled(self) -> bool:
        return self._magnetic_enabled

    def set_magnetic_enabled(self, enabled: bool) -> None:
        self._magnetic_enabled = bool(enabled)
        self._notify()

    @property
    def magnetic_targets(self) -> frozenset[str]:
        return frozenset(self._magnetic_targets)

    def set_magnetic_target(self, target: str, enabled: bool) -> None:
        if target not in DEFAULT_MAGNETIC_TARGETS:
            return
        if enabled:
            self._magnetic_targets.add(target)
        else:
            self._magnetic_targets.discard(target)
        self._notify()

    @property
    def show_grid(self) -> bool:
        return self._show_grid

    def set_show_grid(self, show: bool) -> None:
        self._show_grid = bool(show)
        self._notify()

    def _magnetic_candidates(
        self,
        raw_time_s: float,
        *,
        exclude_clip_ids: frozenset[str] = frozenset(),
    ) -> list[tuple[float, str]]:
        candidates: list[tuple[float, str]] = []
        if "playhead" in self._magnetic_targets:
            candidates.append((self._playhead_s, "playhead"))

        if "loop" in self._magnetic_targets and self.loop_region is not None:
            candidates.append((self.loop_region.start, "loop"))
            candidates.append((self.loop_region.end, "loop"))

        if "marker" in self._magnetic_targets:
            marker_t = nearest(self._indexed_markers.times, raw_time_s)
            if marker_t is not None:
                candidates.append((max(0.0, marker_t), "marker"))

        if "clip_edge" in self._magnetic_targets:
            edge = self._indexed_edges.closest(raw_time_s, MAGNET_PX / self.viewport.px_per_sec, exclude_clip_ids)
            if edge is not None:
                candidates.append((edge, "clip_edge"))

        if "beat" in self._magnetic_targets:
            if self._audio_grid.beats or self._audio_grid.bars:
                for times in (self._audio_grid.beats, self._audio_grid.bars):
                    if (beat := nearest(times, raw_time_s)) is not None:
                        candidates.append((beat, "beat"))
            else:
                beat_step = 60.0 / self.bpm
                k = max(0, round(max(0.0, raw_time_s) / beat_step))
                for offset in (-1, 0, 1):
                    candidates.append((max(0.0, (k + offset) * beat_step), "beat"))

        if (
            "section" in self._magnetic_targets
            and (section := nearest(self._audio_grid.sections, raw_time_s)) is not None
        ):
            candidates.append((section, "section"))

        return candidates

    def snap_time(
        self,
        raw_time_s: float,
        *,
        bypass: bool = False,
        exclude_clip_ids: frozenset[str] = frozenset(),
    ) -> SnapResult:
        """Compute magnetic-first then grid-fallback snapped timestamp."""
        clamped = max(0.0, float(raw_time_s)) if math.isfinite(raw_time_s) else 0.0
        if bypass:
            return SnapResult(snapped_s=clamped, did_snap=False, source="")

        px = max(MIN_PX_PER_SEC, self._viewport.px_per_sec)
        if self._magnetic_enabled:
            cands = self._magnetic_candidates(clamped, exclude_clip_ids=exclude_clip_ids)
            if cands:
                best_t, best_src = min(cands, key=lambda item: abs(item[0] - clamped))
                if abs(best_t - clamped) * px <= MAGNET_PX:
                    return SnapResult(snapped_s=max(0.0, best_t), did_snap=True, source=best_src)

        if self._snap_mode != SNAP_OFF:
            snapped = grid_snap_time(clamped, self._snap_mode, bpm=self.bpm, fps=self.timecode_fps)
            hit = abs(snapped - clamped) * px >= SNAP_HIT_EPS_PX
            return SnapResult(snapped_s=snapped, did_snap=hit, source="grid" if hit else "")

        return SnapResult(snapped_s=clamped, did_snap=False, source="")

    # ── Polymorphic Track Lane Rows (ALL 8 TrackKinds) ───────────────────────

    def _expanded_sublanes(self, track: Track) -> tuple[SubLaneDescriptor, ...]:
        entry = self._sublane_cache.get(track.id)
        if entry is None or entry[0] != track.kind or entry[1] is not track.clips:
            entry = (track.kind, track.clips, _default_sublanes_for_track(track))
            self._sublane_cache[track.id] = entry
        return entry[2]

    def track_rows(self) -> tuple[TrackLaneRow, ...]:
        """Reuse the immutable projection across playback, scrolling and selection changes."""
        tracks = self.tracks
        if self._row_source is tracks:
            return self._rows
        rows: list[TrackLaneRow] = []
        y_cursor = 0
        registry = getattr(self.ctx, "track_types", None)
        for idx, track in enumerate(tracks):
            default_name, default_color, default_h, default_dmx, default_mid = TRACK_KIND_META.get(
                track.kind, ("轨道", TRACK_KIND_META[TrackKind.DMX][1], 48, False, False)
            )
            plugin = registry.get(track.kind, track.custom_kind_id) if registry is not None else None
            display_name = plugin.display_name if plugin is not None else default_name
            supports_dmx = plugin.supports_dmx_output if plugin is not None else default_dmx
            supports_mid = plugin.supports_move_in_dry if plugin is not None else default_mid
            base_h = max(28, int(track.height or default_h))
            if self._track_height_resolver is not None:
                base_h = max(28, int(self._track_height_resolver(track, base_h)))
            expanded = track.id in self._expanded_track_ids
            sublanes = self._expanded_sublanes(track) if expanded else ()
            sub_h = sum(s.height_px for s in sublanes)
            total_h = base_h + sub_h
            rows.append(
                TrackLaneRow(
                    index=idx,
                    track=track,
                    kind=track.kind,
                    display_name=display_name,
                    accent_color=track.color or default_color,
                    y_top=y_cursor,
                    base_height=base_h,
                    total_height=total_h,
                    supports_dmx=supports_dmx,
                    supports_move_in_dry=supports_mid,
                    armed=track.id in self._armed_track_ids,
                    locked=track.id in self._locked_track_ids,
                    expanded=expanded,
                    sublanes=sublanes,
                )
            )
            y_cursor += total_h
        self._row_source, self._rows = tracks, tuple(rows)
        return self._rows

    def total_content_height_px(self) -> int:
        rows = self.track_rows()
        return rows[-1].y_bottom if rows else 0

    def row_at_y(self, y_px: float) -> TrackLaneRow | None:
        content_y = float(y_px) + self._viewport.scroll_y_px
        for row in self.track_rows():
            if row.y_top <= content_y < row.y_bottom:
                return row
        return None

    # ── Track Operations (Polymorphic via ITrackTypeRegistry) ────────────────

    def add_track(self, kind: TrackKind = TrackKind.DMX, name: str = "") -> Track:
        track_id = f"trk_{uuid.uuid4().hex[:10]}"
        registry = getattr(self.ctx, "track_types", None)
        plugin = registry.get(kind) if registry is not None else None
        if plugin is not None:
            new_track = plugin.create_default_track(track_id, name or plugin.display_name)
        else:
            disp, color, height, supports_dmx, _ = TRACK_KIND_META.get(
                kind, ("轨道", TRACK_KIND_META[TrackKind.DMX][1], 54, kind == TrackKind.DMX, False)
            )
            new_track = Track(
                id=track_id,
                name=name or disp,
                kind=kind,
                universes=(1,) if supports_dmx else (),
                color=color,
                height=height,
            )
        updated = with_document_tracks(self.document, (*self.tracks, new_track))
        self._commit_document(updated, label=f"添加轨道: {new_track.name}")
        return new_track

    def remove_track(self, track_id: str) -> bool:
        tracks = self.tracks
        remaining = tuple(t for t in tracks if t.id != track_id)
        if len(remaining) == len(tracks):
            return False
        self._armed_track_ids.discard(track_id)
        self._locked_track_ids.discard(track_id)
        self._expanded_track_ids.discard(track_id)
        self._selected_track_ids = [tid for tid in self._selected_track_ids if tid != track_id]
        self._commit_document(with_document_tracks(self.document, remaining), label="删除轨道")
        self._push_selection_to_store()
        return True

    def reorder_track(self, track_id: str, target_index: int) -> bool:
        tracks = list(self.tracks)
        current_idx = next((i for i, t in enumerate(tracks) if t.id == track_id), None)
        if current_idx is None:
            return False
        clamped_target = max(0, min(len(tracks) - 1, int(target_index)))
        if clamped_target == current_idx:
            return False
        moved = tracks.pop(current_idx)
        tracks.insert(clamped_target, moved)
        self._commit_document(with_document_tracks(self.document, tracks), label=f"重排轨道: {moved.name}")
        return True

    def _update_track(self, track_id: str, *, label: str, **changes: Any) -> bool:
        tracks = self.tracks
        found = False
        updated_tracks: list[Track] = []
        for track in tracks:
            if track.id == track_id:
                updated_tracks.append(msgspec.structs.replace(track, **changes))
                found = True
            else:
                updated_tracks.append(track)
        if not found:
            return False
        self._commit_document(with_document_tracks(self.document, updated_tracks), label=label)
        return True

    def toggle_mute(self, track_id: str) -> bool:
        track = next((t for t in self.tracks if t.id == track_id), None)
        if track is None:
            return False
        return self._update_track(track_id, label="切换静音", muted=not track.muted)

    def toggle_solo(self, track_id: str) -> bool:
        track = next((t for t in self.tracks if t.id == track_id), None)
        if track is None:
            return False
        return self._update_track(track_id, label="切换独奏", solo=not track.solo)

    def toggle_arm(self, track_id: str) -> bool:
        if not any(t.id == track_id for t in self.tracks):
            return False
        if track_id in self._armed_track_ids:
            self._armed_track_ids.remove(track_id)
        else:
            self._armed_track_ids.add(track_id)
        self.notify_layout_changed()
        return True

    def toggle_lock(self, track_id: str) -> bool:
        if not any(t.id == track_id for t in self.tracks):
            return False
        if track_id in self._locked_track_ids:
            self._locked_track_ids.remove(track_id)
        else:
            self._locked_track_ids.add(track_id)
            drag = self._drag
            if drag is not None and any(
                tid == track_id
                for positions in (drag.initial_clips, drag.preview_clips)
                for tid, _, _ in positions.values()
            ):
                self._clear_drag()
        self.notify_layout_changed()
        return True

    def toggle_move_in_dry(self, track_id: str) -> bool:
        track = next((t for t in self.tracks if t.id == track_id), None)
        if track is None or not track.supports_move_in_dry():
            return False
        return self._update_track(track_id, label="切换干态预移 (Move-in-Dry)", move_in_dry=not track.move_in_dry)

    def set_move_in_dry_lead(self, track_id: str, lead_seconds: float) -> bool:
        track = next((t for t in self.tracks if t.id == track_id), None)
        if track is None or not track.supports_move_in_dry():
            return False
        lead = normalize_lead_seconds(lead_seconds)
        return self._update_track(track_id, label="调整预移提前量", move_in_dry_lead_sec=lead)

    def toggle_sublane_expand(self, track_id: str) -> bool:
        if not any(t.id == track_id for t in self.tracks):
            return False
        if track_id in self._expanded_track_ids:
            self._expanded_track_ids.remove(track_id)
            self._sublane_cache.pop(track_id, None)
        else:
            self._expanded_track_ids.add(track_id)
        self.notify_layout_changed()
        return True

    def is_track_locked(self, track_id: str) -> bool:
        return track_id in self._locked_track_ids

    @property
    def precharge_global(self) -> bool:
        return self._precharge_global

    def toggle_precharge_global(self) -> bool:
        self._precharge_global = not self._precharge_global
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish("timeline.precharge_toggled", {"enabled": self._precharge_global})
        self._notify()
        return self._precharge_global

    # ── Selection & Marquee Hit-Test ─────────────────────────────────────────

    @property
    def selected_clip_ids(self) -> tuple[str, ...]:
        return tuple(self._selected_clip_ids)

    @property
    def selected_track_ids(self) -> tuple[str, ...]:
        return tuple(self._selected_track_ids)

    def _push_selection_to_store(self) -> None:
        sel = getattr(self.ctx, "selection", None)
        if sel is not None:
            if hasattr(sel, "set_clips"):
                sel.set_clips(tuple(self._selected_clip_ids))
            elif hasattr(sel, "selected_clip_ids"):
                sel.selected_clip_ids = tuple(self._selected_clip_ids)
            if hasattr(sel, "set_tracks"):
                sel.set_tracks(tuple(self._selected_track_ids))
            elif hasattr(sel, "selected_track_ids"):
                sel.selected_track_ids = tuple(self._selected_track_ids)
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "publish"):
            events.publish(
                "timeline.selection_changed",
                {
                    "clip_ids": tuple(self._selected_clip_ids),
                    "track_ids": tuple(self._selected_track_ids),
                },
            )

    def _pull_selection_from_store(self) -> None:
        sel = getattr(self.ctx, "selection", None)
        if sel is None:
            return
        clip_ids = getattr(sel, "clip_ids", None)
        if clip_ids is None:
            clip_ids = getattr(sel, "selected_clip_ids", None)
        if clip_ids is not None:
            self._selected_clip_ids = [str(cid) for cid in clip_ids]
        track_ids = getattr(sel, "track_ids", None)
        if track_ids is None:
            track_ids = getattr(sel, "selected_track_ids", None)
        if track_ids is not None:
            self._selected_track_ids = [str(tid) for tid in track_ids]

    def select_clip(self, clip_id: str, *, additive: bool = False, toggle: bool = False) -> tuple[str, ...]:
        cid = str(clip_id)
        if toggle:
            if cid in self._selected_clip_ids:
                self._selected_clip_ids.remove(cid)
            else:
                self._selected_clip_ids.append(cid)
        elif additive:
            if cid not in self._selected_clip_ids:
                self._selected_clip_ids.append(cid)
        else:
            self._selected_clip_ids = [cid]
        self._push_selection_to_store()
        self._notify()
        return self.selected_clip_ids

    def select_track(self, track_id: str, *, additive: bool = False) -> tuple[str, ...]:
        tid = str(track_id)
        if additive:
            if tid not in self._selected_track_ids:
                self._selected_track_ids.append(tid)
        else:
            self._selected_track_ids = [tid]
        self._push_selection_to_store()
        self._notify()
        return self.selected_track_ids

    def clear_selection(self) -> None:
        self._selected_clip_ids.clear()
        self._push_selection_to_store()
        self._notify()

    def select_all_clips(self) -> tuple[str, ...]:
        self._selected_clip_ids = [clip.id for track in self.tracks for clip in track.clips]
        self._push_selection_to_store()
        self._notify()
        return self.selected_clip_ids

    def marquee_select(
        self,
        t_start: float,
        t_end: float,
        y_top_px: float,
        y_bottom_px: float,
        *,
        additive: bool = False,
    ) -> tuple[str, ...]:
        """Select all clips overlapping `[min(t), max(t)]` and vertical pixel band."""
        left, right = sorted((float(t_start), float(t_end)))
        top, bottom = sorted(
            (
                float(y_top_px) + self._viewport.scroll_y_px,
                float(y_bottom_px) + self._viewport.scroll_y_px,
            )
        )
        hits: list[str] = list(self._selected_clip_ids) if additive else []
        for row in self.track_rows():
            clip_bottom = row.y_top + row.base_height
            if clip_bottom < top or row.y_top > bottom:
                continue
            for clip in row.track.clips:
                if clip.end_time >= left and clip.start_time <= right and clip.id not in hits:
                    hits.append(clip.id)
        self._selected_clip_ids = hits
        self._push_selection_to_store()
        self._notify()
        return self.selected_clip_ids

    def hit_test_clip(self, x_px: float, y_px: float, *, edge_px: float = 7.0) -> tuple[Track, Clip, str] | None:
        """Return `(track, clip, zone)` where `zone` is `'left'` | `'right'` | `'body'`."""
        row = self.row_at_y(y_px)
        if row is None:
            return None
        content_y = float(y_px) + self._viewport.scroll_y_px
        if content_y >= row.y_top + row.base_height:
            return None
        for clip in reversed(row.track.clips):
            x0 = self.time_to_px(clip.start_time)
            x1 = self.time_to_px(clip.end_time)
            if x0 - 2.0 <= x_px <= x1 + 2.0:
                width = max(1.0, x1 - x0)
                margin = min(edge_px, width * 0.28)
                if x_px <= x0 + margin:
                    return (row.track, clip, "left")
                if x_px >= x1 - margin:
                    return (row.track, clip, "right")
                return (row.track, clip, "body")
        return None
