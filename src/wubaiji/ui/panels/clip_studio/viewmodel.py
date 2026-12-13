"""Pure headless ViewModel for ClipStudioPanel (STRICTLY ZERO PySide6 imports).

Exposes typed editors for ALL cohesive `Clip` sub-structs:
- `ClipTiming` (timing, playback_rate, run_mode, hold_mode, hold_restore_fade_out)
- `ClipFadeConfig` & `ClipSequentialConfig` (fade in/out, directional edges, group sequence matrix,
  mirror, interleave, spatial scope, sequential delays, transition strategy/curve)
- `ClipLightTrackingConfig` (Live ALC 2.0 — strictly honoring EDGE-03 `max_brightness == 0`!)
- `ClipPostConfig` (smoothing, motor limit/speed/force profiles, pump scale, precharge —
  strictly honoring R131 `precharge_lead_ms == 0.0`!, post-process programs)
- `ClipEffectRef` (preset, source offset/span, macro values, EffectProgramV3 summary)
- `ClipVisualMediaRef` (media_kind, asset_id, start_us, duration_us, water_reflection_enabled)

All mutations dispatch through `ctx.commands` (CommandBus) with immutable `ProjectDocument` commits.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

import msgspec

from wubaiji.application.commands import (
    find_clip_in_tracks,
    get_document_tracks,
    with_document_tracks,
)
from wubaiji.domain.enums import (
    MOTOR_FORCE_PROFILES,
    ClipRunMode,
    HoldMode,
    MotorForcePreset,
    SpatialScope,
    TrackKind,
)
from wubaiji.domain.project import ProjectDocument
from wubaiji.domain.timeline import (
    PROJECT_END_US,
    Clip,
    ClipVisualMediaRef,
)
from wubaiji.ui.theme.tokens import RHINE_PALETTE

FADE_DIRECTIONS: Final[tuple[str, ...]] = ("none", "ltr", "rtl", "ftb", "btf", "cw", "ccw", "ctr", "rtc")
FADE_EDGES: Final[tuple[str, ...]] = ("both", "in", "out")
SEQUENCE_MODES: Final[tuple[str, ...]] = ("parallel", "sequential")
TRANSITION_STRATEGIES: Final[tuple[str, ...]] = (
    "standard_fade",
    "cross_dissolve",
    "dip_to_black",
    "snap_cut",
    "step_wipe",
)
TRANSITION_CURVES: Final[tuple[str, ...]] = ("Linear", "EaseIn", "EaseOut", "EaseInOut", "Exponential", "SCurve")
LIGHT_TRACKING_SOURCES: Final[tuple[str, ...]] = ("pump", "valve")
VISUAL_MEDIA_KINDS: Final[tuple[TrackKind, ...]] = (
    TrackKind.DRONE,
    TrackKind.FIREWORK,
    TrackKind.VIDEO,
    TrackKind.LASER_PREVIEW,
)


@dataclass(frozen=True)
class UpdateClipSubstructCommand:
    """Typed CommandBus payload for atomic `Clip` sub-struct updates."""

    clip_id: str
    section: str
    label: str
    document: ProjectDocument
    bump_patch_rev: bool = False

    def apply(self, document: ProjectDocument) -> ProjectDocument:
        """Return the updated immutable `ProjectDocument` for `CommandBus` execution."""
        _ = document
        return self.document


class ClipStudioViewModel:
    """Pure headless ViewModel driving all 7 cohesive `Clip` sub-struct editors via CommandBus."""

    def __init__(self, ctx: Any) -> None:
        self.ctx = ctx
        self._explicit_clip_id: str = ""
        self._listeners: list[Callable[[], None]] = []
        self._unsubscribers: list[Callable[[], Any]] = []
        self._bind()

    def _bind(self) -> None:
        session = getattr(self.ctx, "session", None)
        if session is not None and hasattr(session, "subscribe_changes"):
            unsub = session.subscribe_changes(lambda _doc: self._notify())
            if callable(unsub):
                self._unsubscribers.append(unsub)
        sel = getattr(self.ctx, "selection", None)
        if sel is not None and hasattr(sel, "subscribe"):
            unsub = sel.subscribe(lambda _snap: self._notify())
            if callable(unsub):
                self._unsubscribers.append(unsub)
        events = getattr(self.ctx, "events", None)
        if events is not None and hasattr(events, "subscribe"):
            for topic in ("selection.changed", "timeline.selection_changed"):
                unsub = events.subscribe(topic, lambda _p: self._notify())
                if callable(unsub):
                    self._unsubscribers.append(unsub)

    def dispose(self) -> None:
        for unsub in self._unsubscribers:
            unsub()
        self._unsubscribers.clear()
        self._listeners.clear()

    def subscribe(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _notify(self) -> None:
        for listener in list(self._listeners):
            listener()

    # ── Active Clip Resolution ───────────────────────────────────────────────

    @property
    def document(self) -> ProjectDocument:
        session = getattr(self.ctx, "session", None)
        if session is not None and getattr(session, "document", None) is not None:
            return session.document
        return ProjectDocument()

    def set_clip_id(self, clip_id: str) -> None:
        self._explicit_clip_id = str(clip_id or "")
        self._notify()

    @property
    def active_clip_id(self) -> str:
        if self._explicit_clip_id:
            return self._explicit_clip_id
        sel = getattr(self.ctx, "selection", None)
        raw = getattr(sel, "clip_ids", None) if sel is not None else None
        if raw is None and sel is not None:
            raw = getattr(sel, "selected_clip_ids", ())
        ids = raw or ()
        return str(ids[0]) if ids else ""

    @property
    def active_clip(self) -> Clip | None:
        cid = self.active_clip_id
        if not cid:
            return None
        _, clip = find_clip_in_tracks(get_document_tracks(self.document), cid)
        return clip

    def _commit_clip_change(self, section: str, label: str, updater: Callable[[Clip], Clip]) -> Clip | None:
        doc = self.document
        tracks = get_document_tracks(doc)
        cid = self.active_clip_id
        track, clip = find_clip_in_tracks(tracks, cid)
        if track is None or clip is None:
            return None
        new_clip = updater(clip)
        if new_clip == clip:
            return clip
        updated_tracks = [
            msgspec.structs.replace(tr, clips=tuple(new_clip if c.id == cid else c for c in tr.clips))
            if tr.id == track.id
            else tr
            for tr in tracks
        ]
        new_doc = with_document_tracks(doc, updated_tracks)

        commands = getattr(self.ctx, "commands", None)
        committed_doc: ProjectDocument | None = None
        if commands is not None and hasattr(commands, "execute"):
            cmd = UpdateClipSubstructCommand(clip_id=cid, section=section, label=label, document=new_doc)
            res = commands.execute(cmd)
            if isinstance(res, ProjectDocument):
                committed_doc = res

        if committed_doc is None:
            session = getattr(self.ctx, "session", None)
            if session is not None and hasattr(session, "replace_document"):
                session.replace_document(new_doc, label=label, record_undo=True)

        self._notify()
        return new_clip

    # ── 1. Timing & Hold Mode Editor ─────────────────────────────────────────

    def update_timing(
        self,
        *,
        start_time: float | None = None,
        duration: float | None = None,
        playback_rate: float | None = None,
        source_duration: float | None = None,
        resize_cycle: bool | None = None,
        run_mode: ClipRunMode | str | None = None,
        hold_mode: HoldMode | str | None = None,
        hold_restore_fade_out: float | None = None,
    ) -> Clip | None:
        def _apply(clip: Clip) -> Clip:
            t = clip.timing
            new_hold = t.hold_mode if hold_mode is None else HoldMode(hold_mode)
            new_run = t.run_mode if run_mode is None else ClipRunMode(run_mode)
            new_timing = msgspec.structs.replace(
                t,
                start_time=t.start_time if start_time is None else max(0.0, float(start_time)),
                duration=t.duration if duration is None else max(0.024, float(duration)),
                playback_rate=(
                    t.playback_rate if playback_rate is None else max(0.001, min(100.0, float(playback_rate)))
                ),
                source_duration=t.source_duration if source_duration is None else max(0.0, float(source_duration)),
                resize_cycle=t.resize_cycle if resize_cycle is None else bool(resize_cycle),
                run_mode=new_run,
                hold_mode=new_hold,
                hold_last_frame=new_hold != HoldMode.NONE,
                hold_restore_fade_out=(
                    t.hold_restore_fade_out if hold_restore_fade_out is None else max(0.0, float(hold_restore_fade_out))
                ),
            )
            return msgspec.structs.replace(clip, timing=new_timing)

        return self._commit_clip_change("timing", "编辑片段时序与保持", _apply)

    # ── 2. Fade & Sequential Group Matrix Editor ─────────────────────────────

    def update_fade(
        self,
        *,
        fade_in: float | None = None,
        fade_out: float | None = None,
        fade_direction: str | None = None,
        fade_in_direction: str | None = None,
        fade_out_direction: str | None = None,
        fade_direction_edge: str | None = None,
        transition_strategy: str | None = None,
        transition_curve: str | None = None,
    ) -> Clip | None:
        def _apply(clip: Clip) -> Clip:
            f = clip.fade
            new_fade = msgspec.structs.replace(
                f,
                fade_in=f.fade_in if fade_in is None else max(0.0, float(fade_in)),
                fade_out=f.fade_out if fade_out is None else max(0.0, float(fade_out)),
                fade_direction=f.fade_direction if fade_direction is None else str(fade_direction),
                fade_in_direction=f.fade_in_direction if fade_in_direction is None else str(fade_in_direction),
                fade_out_direction=f.fade_out_direction if fade_out_direction is None else str(fade_out_direction),
                fade_direction_edge=(
                    f.fade_direction_edge
                    if fade_direction_edge is None
                    else (fade_direction_edge if fade_direction_edge in FADE_EDGES else "both")
                ),
                transition_strategy=f.transition_strategy if transition_strategy is None else str(transition_strategy),
                transition_curve=f.transition_curve if transition_curve is None else str(transition_curve),
            )
            return msgspec.structs.replace(clip, fade=new_fade)

        return self._commit_clip_change("fade", "编辑片段淡入淡出与方向", _apply)

    def update_sequential(
        self,
        *,
        fade_groups: int | None = None,
        fade_group_sequence_mode: str | None = None,
        fade_group_pause: float | None = None,
        fade_group_single_duration: float | None = None,
        fade_group_sequence_batches: int | None = None,
        fade_group_spatial_scope: SpatialScope | str | None = None,
        fade_group_skip_base_order: bool | None = None,
        fade_group_mirror: bool | None = None,
        fade_group_interleave: bool | None = None,
        seq_delay_in: float | None = None,
        seq_delay_out: float | None = None,
    ) -> Clip | None:
        def _apply(clip: Clip) -> Clip:
            s = clip.sequential
            new_scope = (
                s.fade_group_spatial_scope
                if fade_group_spatial_scope is None
                else SpatialScope(fade_group_spatial_scope)
            )
            new_mode = (
                s.fade_group_sequence_mode
                if fade_group_sequence_mode is None
                else (fade_group_sequence_mode if fade_group_sequence_mode in SEQUENCE_MODES else "parallel")
            )
            new_seq = msgspec.structs.replace(
                s,
                fade_groups=s.fade_groups if fade_groups is None else max(1, int(fade_groups)),
                fade_group_sequence_mode=new_mode,
                fade_group_pause=s.fade_group_pause if fade_group_pause is None else max(0.0, float(fade_group_pause)),
                fade_group_single_duration=(
                    s.fade_group_single_duration
                    if fade_group_single_duration is None
                    else max(0.0, float(fade_group_single_duration))
                ),
                fade_group_sequence_batches=(
                    s.fade_group_sequence_batches
                    if fade_group_sequence_batches is None
                    else max(0, int(fade_group_sequence_batches))
                ),
                fade_group_spatial_scope=new_scope,
                fade_group_skip_base_order=(
                    s.fade_group_skip_base_order
                    if fade_group_skip_base_order is None
                    else bool(fade_group_skip_base_order)
                ),
                fade_group_mirror=s.fade_group_mirror if fade_group_mirror is None else bool(fade_group_mirror),
                fade_group_interleave=(
                    s.fade_group_interleave if fade_group_interleave is None else bool(fade_group_interleave)
                ),
                seq_delay_in=s.seq_delay_in if seq_delay_in is None else max(0.0, float(seq_delay_in)),
                seq_delay_out=s.seq_delay_out if seq_delay_out is None else max(0.0, float(seq_delay_out)),
            )
            return msgspec.structs.replace(clip, sequential=new_seq)

        return self._commit_clip_change("sequential", "编辑顺序分组矩阵", _apply)

    # ── 3. Light-Tracking Live ALC 2.0 (STRICT EDGE-03 max_brightness=0!) ───

    def update_light_tracking(
        self,
        *,
        enabled: bool | None = None,
        source: str | None = None,
        threshold: int | None = None,
        attack: float | None = None,
        release: float | None = None,
        color: str | None = None,
        max_brightness: int | None = None,
    ) -> Clip | None:
        """Update Live ALC 2.0 config. Strictly honors explicit `max_brightness == 0` (EDGE-03)."""

        def _apply(clip: Clip) -> Clip:
            lt = clip.light_tracking
            # Explicit None check: NEVER `max_brightness or 255`!
            resolved_max = lt.max_brightness if max_brightness is None else max(0, min(255, int(max_brightness)))
            resolved_thr = lt.threshold if threshold is None else max(0, min(255, int(threshold)))
            resolved_src = lt.source if source is None else ("valve" if source == "valve" else "pump")
            new_lt = msgspec.structs.replace(
                lt,
                enabled=lt.enabled if enabled is None else bool(enabled),
                source=resolved_src,
                threshold=resolved_thr,
                attack=lt.attack if attack is None else max(0.01, float(attack)),
                release=lt.release if release is None else max(0.01, float(release)),
                color=lt.color if color is None else (str(color).strip() or RHINE_PALETTE["glass_top"]),
                max_brightness=resolved_max,
            )
            return msgspec.structs.replace(clip, light_tracking=new_lt)

        return self._commit_clip_change("light_tracking", "编辑灯跟踪 Live ALC 2.0", _apply)

    # ── 4. Motor Limit/Speed/Force & Pump Precharge (STRICT R131 lead=0.0!) ─

    def update_motor_and_precharge(
        self,
        *,
        smooth_preset: str | None = None,
        motor_transition_phase_enabled: bool | None = None,
        motor_transition_phase_amount: float | None = None,
        motor_force_preset: MotorForcePreset | str | None = None,
        motor_force_phase_amount: float | None = None,
        motor_force_accel: float | None = None,
        motor_force_cruise: float | None = None,
        motor_force_decel: float | None = None,
        motor_limit_scale: float | None = None,
        motor_speed_limit_dps: float | None = None,
        pump_master_scale: float | None = None,
        precharge_enabled: bool | None = None,
        precharge_lead_ms: float | None = None,
        precharge_level: int | None = None,
        process_sheet_id: str | None = None,
    ) -> Clip | None:
        """Update motor/precharge post config. Strictly honors explicit `precharge_lead_ms == 0.0` (R131)."""

        def _apply(clip: Clip) -> Clip:
            p = clip.post
            preset_str = (
                p.motor_force_preset
                if motor_force_preset is None
                else str(
                    motor_force_preset.value if isinstance(motor_force_preset, MotorForcePreset) else motor_force_preset
                )
            )
            profile = MOTOR_FORCE_PROFILES.get(preset_str) if motor_force_preset is not None else None
            phase_amt = (
                profile["phase_amt"]
                if (profile is not None and motor_force_phase_amount is None)
                else (
                    p.motor_force_phase_amount
                    if motor_force_phase_amount is None
                    else max(0.0, min(10.0, float(motor_force_phase_amount)))
                )
            )
            accel = (
                profile["accel"]
                if (profile is not None and motor_force_accel is None)
                else (p.motor_force_accel if motor_force_accel is None else max(0.0, float(motor_force_accel)))
            )
            cruise = (
                profile["cruise"]
                if (profile is not None and motor_force_cruise is None)
                else (p.motor_force_cruise if motor_force_cruise is None else max(0.0, float(motor_force_cruise)))
            )
            decel = (
                profile["decel"]
                if (profile is not None and motor_force_decel is None)
                else (p.motor_force_decel if motor_force_decel is None else max(0.0, float(motor_force_decel)))
            )
            # Explicit None check: NEVER `precharge_lead_ms or 1000.0`!
            resolved_lead = p.precharge_lead_ms if precharge_lead_ms is None else max(0.0, float(precharge_lead_ms))
            resolved_level = p.precharge_level if precharge_level is None else max(0, min(255, int(precharge_level)))
            new_post = msgspec.structs.replace(
                p,
                smooth_preset=p.smooth_preset if smooth_preset is None else str(smooth_preset),
                motor_transition_phase_enabled=(
                    p.motor_transition_phase_enabled
                    if motor_transition_phase_enabled is None
                    else bool(motor_transition_phase_enabled)
                ),
                motor_transition_phase_amount=(
                    p.motor_transition_phase_amount
                    if motor_transition_phase_amount is None
                    else max(0.0, min(10.0, float(motor_transition_phase_amount)))
                ),
                motor_force_preset=preset_str,
                motor_force_phase_amount=phase_amt,
                motor_force_accel=accel,
                motor_force_cruise=cruise,
                motor_force_decel=decel,
                motor_limit_scale=(
                    p.motor_limit_scale if motor_limit_scale is None else max(0.0, min(1.0, float(motor_limit_scale)))
                ),
                motor_speed_limit_dps=(
                    p.motor_speed_limit_dps if motor_speed_limit_dps is None else max(0.0, float(motor_speed_limit_dps))
                ),
                pump_master_scale=(
                    p.pump_master_scale if pump_master_scale is None else max(0.0, min(1.0, float(pump_master_scale)))
                ),
                precharge_enabled=p.precharge_enabled if precharge_enabled is None else bool(precharge_enabled),
                precharge_lead_ms=resolved_lead,
                precharge_level=resolved_level,
                process_sheet_id=p.process_sheet_id if process_sheet_id is None else str(process_sheet_id),
            )
            return msgspec.structs.replace(clip, post=new_post)

        return self._commit_clip_change("post", "编辑电机限幅/力度与泵预充", _apply)

    def toggle_post_program(self, index: int) -> Clip | None:
        def _apply(clip: Clip) -> Clip:
            progs = list(clip.post.post_process_programs)
            if not (0 <= index < len(progs)):
                return clip
            progs[index] = msgspec.structs.replace(progs[index], enabled=not progs[index].enabled)
            new_post = msgspec.structs.replace(clip.post, post_process_programs=tuple(progs))
            return msgspec.structs.replace(clip, post=new_post)

        return self._commit_clip_change("post", "切换后处理程序启用状态", _apply)

    def remove_post_program(self, index: int) -> Clip | None:
        def _apply(clip: Clip) -> Clip:
            progs = [p for i, p in enumerate(clip.post.post_process_programs) if i != index]
            if len(progs) == len(clip.post.post_process_programs):
                return clip
            new_post = msgspec.structs.replace(clip.post, post_process_programs=tuple(progs))
            return msgspec.structs.replace(clip, post=new_post)

        return self._commit_clip_change("post", "移除后处理程序", _apply)

    # ── 5. Effect Ref Editor ─────────────────────────────────────────────────

    def update_effect_ref(
        self,
        *,
        preset_name: str | None = None,
        is_preset_clip: bool | None = None,
        effect_source_offset: float | None = None,
        effect_source_span: float | None = None,
        macro_values: Mapping[str, float] | None = None,
    ) -> Clip | None:
        def _apply(clip: Clip) -> Clip:
            e = clip.effect
            merged_macros = dict(e.macro_values)
            if macro_values is not None:
                for k, v in macro_values.items():
                    merged_macros[str(k)] = float(v)
            new_eff = msgspec.structs.replace(
                e,
                preset_name=e.preset_name if preset_name is None else str(preset_name),
                is_preset_clip=e.is_preset_clip if is_preset_clip is None else bool(is_preset_clip),
                effect_source_offset=(
                    e.effect_source_offset if effect_source_offset is None else float(effect_source_offset)
                ),
                effect_source_span=(
                    e.effect_source_span if effect_source_span is None else max(0.0, float(effect_source_span))
                ),
                macro_values=merged_macros,
            )
            return msgspec.structs.replace(clip, effect=new_eff)

        return self._commit_clip_change("effect", "编辑效果引用参数", _apply)

    # ── 6. Visual Media Ref Editor ───────────────────────────────────────────

    def clear_visual_media(self) -> Clip | None:
        """Detach the entire media reference in one undoable edit."""

        def _clear(clip: Clip) -> Clip:
            return clip if clip.visual_media is None else msgspec.structs.replace(clip, visual_media=None)

        return self._commit_clip_change("visual_media", "清除视觉媒体引用", _clear)

    def update_visual_media(
        self,
        *,
        media_kind: TrackKind | str | None = None,
        asset_id: str | None = None,
        start_us: int | None = None,
        duration_us: int | None = None,
        water_reflection_enabled: bool | None = None,
    ) -> Clip | None:
        def _apply(clip: Clip) -> Clip:
            base = clip.visual_media or ClipVisualMediaRef()
            resolved_kind = base.media_kind if media_kind is None else TrackKind(media_kind)
            new_start_us = base.start_us if start_us is None else max(0, min(PROJECT_END_US - 1, int(start_us)))
            new_dur_us = (
                base.duration_us
                if duration_us is None
                else max(0, min(PROJECT_END_US - new_start_us, int(duration_us)))
            )
            new_vm = msgspec.structs.replace(
                base,
                media_kind=resolved_kind,
                asset_id=base.asset_id if asset_id is None else str(asset_id),
                start_us=new_start_us,
                duration_us=new_dur_us,
                water_reflection_enabled=(
                    base.water_reflection_enabled
                    if water_reflection_enabled is None
                    else bool(water_reflection_enabled)
                ),
            )
            return msgspec.structs.replace(clip, visual_media=new_vm)

        return self._commit_clip_change("visual_media", "编辑视觉媒体引用", _apply)


__all__ = [
    "FADE_DIRECTIONS",
    "FADE_EDGES",
    "LIGHT_TRACKING_SOURCES",
    "SEQUENCE_MODES",
    "TRANSITION_CURVES",
    "TRANSITION_STRATEGIES",
    "VISUAL_MEDIA_KINDS",
    "ClipStudioViewModel",
    "UpdateClipSubstructCommand",
]
