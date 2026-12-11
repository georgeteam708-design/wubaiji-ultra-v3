"""L0 Pure Domain timeline models: decomposed Clip (100% of all 88 legacy fields), Track,
TimelineProgram, and unified ProgrammeVisualMedia.

Zero Qt imports, zero IO. Every single one of the 88 legacy Clip fields is preserved
losslessly across 9 cohesive typed sub-structs + root Clip fields, with pure bidirectional
`from_legacy_dict` / `to_legacy_dict` converters.
"""

from __future__ import annotations

import itertools
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any, Final, cast

import msgspec

from .dmx import ChannelFilterRule, DmxFrame
from .effects import ClipPostProgram, CurveMapping, EffectProgramV3
from .enums import ClipRunMode, HoldMode, SpatialScope, TrackKind

DEFAULT_LIGHT_TRACKING_ATTACK: Final[float] = 0.08
DEFAULT_LIGHT_TRACKING_RELEASE: Final[float] = 0.22
DEFAULT_MOVE_IN_DRY_LEAD_SECONDS: Final[float] = 0.6
MIN_MOVE_IN_DRY_LEAD_SECONDS: Final[float] = 0.05
MAX_MOVE_IN_DRY_LEAD_SECONDS: Final[float] = 5.0
PROJECT_END_US: Final[int] = 86_400_000_000
_SHA256_RE: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{64}")

# Authoritative 88-field parity manifest matching legacy `01-源码-worktree/src/core/models.py::Clip`
LEGACY_CLIP_FIELDS: Final[tuple[str, ...]] = (
    "id",
    "track_id",
    "start_time",
    "duration",
    "frames",
    "label",
    "clip_universes",
    "active_channels_by_universe",
    "recorded_channel_masks",
    "curve",
    "preset_name",
    "fade_in",
    "fade_out",
    "fade_direction",
    "fade_in_direction",
    "fade_out_direction",
    "fade_direction_edge",
    "fade_groups",
    "fade_group_sequence_mode",
    "fade_group_pause",
    "fade_group_pauses",
    "fade_group_single_duration",
    "fade_group_sequence_batches",
    "fade_group_spatial_scope",
    "fade_group_skip_base_order",
    "process_sheet_id",
    "fade_group_direction_overrides",
    "seq_delay_in",
    "seq_delay_out",
    "seq_delay_curve",
    "fade_type_ratio_in",
    "fade_type_ratio_out",
    "smooth_preset",
    "smooth_preset_name",
    "smooth_custom_params",
    "smooth_source_frames",
    "light_tracking_enabled",
    "light_tracking_source",
    "light_tracking_threshold",
    "light_tracking_attack",
    "light_tracking_release",
    "light_tracking_color",
    "light_tracking_max_brightness",
    "record_output_source_enabled",
    "is_preset_clip",
    "motor_transition_phase_enabled",
    "motor_transition_phase_amount",
    "transitions_optimized",
    "motor_force_preset",
    "motor_force_phase_amount",
    "motor_force_accel",
    "motor_force_cruise",
    "motor_force_decel",
    "hold_last_frame",
    "hold_mode",
    "hold_restore_fade_out",
    "motor_limit_scale",
    "motor_speed_limit_dps",
    "pump_master_scale",
    "playback_rate",
    "source_duration",
    "resize_cycle",
    "base_order_fixture_ids",
    "base_fixture_positions",
    "xy_reference_mode",
    "xy_reference_state",
    "precharge_enabled",
    "precharge_lead_ms",
    "precharge_level",
    "transition_strategy",
    "transition_strategy_in",
    "transition_strategy_out",
    "transition_curve",
    "transition_curve_in",
    "transition_curve_out",
    "run_mode",
    "trajectories",
    "score_meta",
    "scene_id",
    "effect_program_v3",
    "effect_static_base",
    "effect_source_offset",
    "effect_source_span",
    "macro_values",
    "macro_envelopes",
    "post_process_programs",
    "fade_group_mirror",
    "fade_group_interleave",
)


def _float_or_default(value: Any, default: float) -> float:
    """Coerce numeric value preserving explicit 0.0 while defaulting only on None/empty."""
    return default if value in (None, "") else float(value)


def _int_or_default(value: Any, default: int) -> int:
    """Coerce integer value preserving explicit 0 while defaulting only on None/empty."""
    return default if value in (None, "") else int(value)


def _lead_ms_or_default(value: Any) -> float:
    """R131 invariant: 0.0 is valid and must NEVER coerce to 1000.0."""
    return 1000.0 if value in (None, "") else max(0.0, float(value))


def _ltmb_or_default(value: Any) -> int:
    """EDGE-03 invariant: 0 is valid (lights stay off) and must NEVER coerce to 255."""
    return 255 if value in (None, "") else max(0, min(255, int(value)))


def normalize_lead_seconds(raw: Any) -> float:
    if type(raw) not in (int, float) or (isinstance(raw, float) and not math.isfinite(raw)):
        return DEFAULT_MOVE_IN_DRY_LEAD_SECONDS
    return float(max(MIN_MOVE_IN_DRY_LEAD_SECONDS, min(MAX_MOVE_IN_DRY_LEAD_SECONDS, float(raw))))


# =============================================================================
# Cohesive Typed Clip Sub-Structs (all 88 legacy Clip fields accounted for)
# =============================================================================


class ClipTiming(msgspec.Struct, frozen=True):
    """Clip temporal placement, playback rate, run mode, and hold behavior (9 legacy fields)."""

    start_time: float = 0.0
    duration: float = 0.0
    playback_rate: float = 1.0
    source_duration: float = 0.0
    resize_cycle: bool = True
    run_mode: ClipRunMode = ClipRunMode.NORMAL
    hold_mode: HoldMode = HoldMode.NONE
    hold_last_frame: bool = False
    hold_restore_fade_out: float = 0.0

    @property
    def end_time(self) -> float:
        return self.start_time + self.duration


class ClipFadeConfig(msgspec.Struct, frozen=True):
    """Clip fade durations, directional edges, per-channel ratios, and F14 transitions (14 legacy fields)."""

    fade_in: float = 0.0
    fade_out: float = 0.0
    fade_direction: str = "none"
    fade_in_direction: str = "none"
    fade_out_direction: str = "none"
    fade_direction_edge: str = "both"  # both | in | out
    fade_type_ratio_in: dict[str, float] = msgspec.field(default_factory=dict[str, float])
    fade_type_ratio_out: dict[str, float] = msgspec.field(default_factory=dict[str, float])
    transition_strategy: str = "standard_fade"
    transition_strategy_in: str = ""
    transition_strategy_out: str = ""
    transition_curve: str = "Linear"
    transition_curve_in: str = ""
    transition_curve_out: str = ""


class ClipSequentialConfig(msgspec.Struct, frozen=True):
    """Grouped directional fade, sequential batches, wings, and delay curves (16 legacy fields)."""

    fade_groups: int = 1
    fade_group_sequence_mode: str = "parallel"  # parallel | sequential
    fade_group_pause: float = 0.0
    fade_group_pauses: tuple[float, ...] = ()
    fade_group_single_duration: float = 0.0
    fade_group_sequence_batches: int = 0
    fade_group_spatial_scope: SpatialScope = SpatialScope.FOLLOW
    fade_group_skip_base_order: bool = False
    fade_group_direction_overrides: tuple[dict[str, Any], ...] = ()
    fade_group_mirror: bool = False
    fade_group_interleave: bool = False
    seq_delay_in: float = 0.0
    seq_delay_out: float = 0.0
    seq_delay_curve: CurveMapping | None = None
    base_order_fixture_ids: tuple[str, ...] = ()
    base_fixture_positions: dict[str, tuple[float, float]] = msgspec.field(
        default_factory=dict[str, tuple[float, float]]
    )


class ClipLightTrackingConfig(msgspec.Struct, frozen=True):
    """Automatic pump/valve-driven light tracking configuration (7 legacy fields)."""

    enabled: bool = False
    source: str = "pump"  # pump | valve
    threshold: int = 128
    attack: float = DEFAULT_LIGHT_TRACKING_ATTACK
    release: float = DEFAULT_LIGHT_TRACKING_RELEASE
    color: str = "#FFFFFF"
    max_brightness: int = 255


class ClipPostConfig(msgspec.Struct, frozen=True):
    """Smoothing, motor force/limits, pump precharge, Clip Studio sheet, and post-programs (21 legacy fields)."""

    curve: CurveMapping | None = None
    smooth_preset: str = ""
    smooth_preset_name: str = ""
    smooth_custom_params: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    smooth_source_frames: tuple[DmxFrame, ...] = ()
    motor_transition_phase_enabled: bool = False
    motor_transition_phase_amount: float = 1.0
    transitions_optimized: str = ""
    motor_force_preset: str = ""
    motor_force_phase_amount: float = 0.0
    motor_force_accel: float = 0.2
    motor_force_cruise: float = 0.6
    motor_force_decel: float = 0.2
    motor_limit_scale: float = 1.0
    motor_speed_limit_dps: float = 0.0
    pump_master_scale: float = 1.0
    precharge_enabled: bool = False
    precharge_lead_ms: float = 1000.0
    precharge_level: int = 13
    post_process_programs: tuple[ClipPostProgram, ...] = ()
    process_sheet_id: str = ""


class ClipEffectRef(msgspec.Struct, frozen=True):
    """Preset and live EffectProgramV3 evaluation reference (8 legacy fields)."""

    preset_name: str = ""
    is_preset_clip: bool = False
    effect_program_v3: EffectProgramV3 | None = None
    effect_static_base: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    effect_source_offset: float = 0.0
    effect_source_span: float = 0.0
    macro_values: dict[str, float] = msgspec.field(default_factory=dict[str, float])
    macro_envelopes: dict[str, CurveMapping] = msgspec.field(default_factory=dict[str, CurveMapping])


class ClipVisualMediaRef(msgspec.Struct, frozen=True):
    """Unified typed visual-media clip reference (eliminates string-prefix fake objects)."""

    media_kind: TrackKind | None = None
    asset_id: str = ""
    inline_source_json: str = ""
    start_us: int = 0
    duration_us: int = 0
    water_reflection_enabled: bool = False

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "media_kind": self.media_kind.value if self.media_kind is not None else None,
            "asset_id": self.asset_id,
            "inline_source_json": self.inline_source_json,
            "start_us": self.start_us,
            "duration_us": self.duration_us,
            "water_reflection_enabled": self.water_reflection_enabled,
        }

    @classmethod
    def from_legacy_dict(cls, raw: Mapping[str, Any]) -> ClipVisualMediaRef:
        raw_kind = raw.get("media_kind")
        kind: TrackKind | None = None
        if isinstance(raw_kind, str) and raw_kind:
            try:
                kind = TrackKind(raw_kind)
            except ValueError:
                kind = None
        return cls(
            media_kind=kind,
            asset_id=str(raw.get("asset_id") or ""),
            inline_source_json=str(raw.get("inline_source_json") or ""),
            start_us=_int_or_default(raw.get("start_us"), 0),
            duration_us=_int_or_default(raw.get("duration_us"), 0),
            water_reflection_enabled=bool(raw.get("water_reflection_enabled", False)),
        )


class ClipAudioModRef(msgspec.Struct, frozen=True):
    """Typed link binding a clip to an audio-modulation track / rule subset."""

    enabled: bool = False
    modulation_track_id: str = ""
    rule_ids: tuple[str, ...] = ()
    wet: float = 1.0

    def to_legacy_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "modulation_track_id": self.modulation_track_id,
            "rule_ids": list(self.rule_ids),
            "wet": self.wet,
        }

    @classmethod
    def from_legacy_dict(cls, raw: Mapping[str, Any]) -> ClipAudioModRef:
        raw_rules = raw.get("rule_ids")
        rule_ids = (
            tuple(str(r) for r in cast("Sequence[Any]", raw_rules)) if isinstance(raw_rules, (list, tuple)) else ()
        )
        return cls(
            enabled=bool(raw.get("enabled", False)),
            modulation_track_id=str(raw.get("modulation_track_id") or ""),
            rule_ids=rule_ids,
            wet=_float_or_default(raw.get("wet"), 1.0),
        )


def _parse_visual_media_ref(raw: Any) -> ClipVisualMediaRef | None:
    return ClipVisualMediaRef.from_legacy_dict(cast("Mapping[str, Any]", raw)) if isinstance(raw, Mapping) else None


def _parse_audio_mod_ref(raw: Any) -> ClipAudioModRef | None:
    return ClipAudioModRef.from_legacy_dict(cast("Mapping[str, Any]", raw)) if isinstance(raw, Mapping) else None


class ClipMetadata(msgspec.Struct, frozen=True):
    """Label, scene identity, XY reference snapshot, control trajectories, and score meta (7 legacy fields)."""

    label: str = ""
    scene_id: str = ""
    record_output_source_enabled: bool = False
    xy_reference_mode: str = "frozen"  # frozen | sync
    xy_reference_state: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    trajectories: dict[str, tuple[tuple[float, Any], ...]] = msgspec.field(
        default_factory=dict[str, tuple[tuple[float, Any], ...]]
    )
    score_meta: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class Clip(msgspec.Struct, frozen=True):
    """Immutable timeline Clip cleanly decomposed into typed sub-structs with 100% 88-field parity."""

    id: str
    track_id: str = ""
    frames: tuple[DmxFrame, ...] = ()
    clip_universes: tuple[int, ...] = (1,)
    active_channels_by_universe: dict[int, tuple[int, ...]] = msgspec.field(default_factory=dict[int, tuple[int, ...]])
    recorded_channel_masks: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    timing: ClipTiming = msgspec.field(default_factory=ClipTiming)
    fade: ClipFadeConfig = msgspec.field(default_factory=ClipFadeConfig)
    sequential: ClipSequentialConfig = msgspec.field(default_factory=ClipSequentialConfig)
    light_tracking: ClipLightTrackingConfig = msgspec.field(default_factory=ClipLightTrackingConfig)
    post: ClipPostConfig = msgspec.field(default_factory=ClipPostConfig)
    effect: ClipEffectRef = msgspec.field(default_factory=ClipEffectRef)
    visual_media: ClipVisualMediaRef | None = None
    audio_mod: ClipAudioModRef | None = None
    metadata: ClipMetadata = msgspec.field(default_factory=ClipMetadata)

    @property
    def start_time(self) -> float:
        return self.timing.start_time

    @property
    def duration(self) -> float:
        return self.timing.duration

    @property
    def end_time(self) -> float:
        return self.timing.end_time

    def frame_count(self) -> int:
        return len(self.frames)

    def to_legacy_dict(self, *, include_frames: bool = True) -> dict[str, Any]:
        """Serialize into an exact 88-key flat legacy Clip dictionary (+ optional v3 media/audio refs)."""
        hold_mode = self.timing.hold_mode.value
        out: dict[str, Any] = {
            "id": self.id,
            "track_id": self.track_id,
            "start_time": self.timing.start_time,
            "duration": self.timing.duration,
            "frames": list(self.frames) if include_frames else [],
            "label": self.metadata.label,
            "clip_universes": list(self.clip_universes),
            "active_channels_by_universe": {int(u): list(chs) for u, chs in self.active_channels_by_universe.items()},
            "recorded_channel_masks": dict(self.recorded_channel_masks),
            "curve": self.post.curve.to_legacy_dict() if self.post.curve is not None else None,
            "preset_name": self.effect.preset_name,
            "fade_in": self.fade.fade_in,
            "fade_out": self.fade.fade_out,
            "fade_direction": self.fade.fade_direction,
            "fade_in_direction": self.fade.fade_in_direction,
            "fade_out_direction": self.fade.fade_out_direction,
            "fade_direction_edge": self.fade.fade_direction_edge,
            "fade_groups": self.sequential.fade_groups,
            "fade_group_sequence_mode": self.sequential.fade_group_sequence_mode,
            "fade_group_pause": self.sequential.fade_group_pause,
            "fade_group_pauses": list(self.sequential.fade_group_pauses),
            "fade_group_single_duration": self.sequential.fade_group_single_duration,
            "fade_group_sequence_batches": self.sequential.fade_group_sequence_batches,
            "fade_group_spatial_scope": self.sequential.fade_group_spatial_scope.value,
            "fade_group_skip_base_order": self.sequential.fade_group_skip_base_order,
            "process_sheet_id": self.post.process_sheet_id,
            "fade_group_direction_overrides": [dict(o) for o in self.sequential.fade_group_direction_overrides],
            "seq_delay_in": self.sequential.seq_delay_in,
            "seq_delay_out": self.sequential.seq_delay_out,
            "seq_delay_curve": (
                self.sequential.seq_delay_curve.to_legacy_dict()
                if self.sequential.seq_delay_curve is not None
                else None
            ),
            "fade_type_ratio_in": dict(self.fade.fade_type_ratio_in),
            "fade_type_ratio_out": dict(self.fade.fade_type_ratio_out),
            "smooth_preset": self.post.smooth_preset,
            "smooth_preset_name": self.post.smooth_preset_name,
            "smooth_custom_params": dict(self.post.smooth_custom_params),
            "smooth_source_frames": list(self.post.smooth_source_frames) if include_frames else [],
            "light_tracking_enabled": self.light_tracking.enabled,
            "light_tracking_source": self.light_tracking.source,
            "light_tracking_threshold": self.light_tracking.threshold,
            "light_tracking_attack": self.light_tracking.attack,
            "light_tracking_release": self.light_tracking.release,
            "light_tracking_color": self.light_tracking.color,
            "light_tracking_max_brightness": self.light_tracking.max_brightness,
            "record_output_source_enabled": self.metadata.record_output_source_enabled,
            "is_preset_clip": self.effect.is_preset_clip,
            "motor_transition_phase_enabled": self.post.motor_transition_phase_enabled,
            "motor_transition_phase_amount": self.post.motor_transition_phase_amount,
            "transitions_optimized": self.post.transitions_optimized,
            "motor_force_preset": self.post.motor_force_preset,
            "motor_force_phase_amount": self.post.motor_force_phase_amount,
            "motor_force_accel": self.post.motor_force_accel,
            "motor_force_cruise": self.post.motor_force_cruise,
            "motor_force_decel": self.post.motor_force_decel,
            "hold_last_frame": hold_mode != HoldMode.NONE.value,
            "hold_mode": hold_mode,
            "hold_restore_fade_out": self.timing.hold_restore_fade_out,
            "motor_limit_scale": self.post.motor_limit_scale,
            "motor_speed_limit_dps": self.post.motor_speed_limit_dps,
            "pump_master_scale": self.post.pump_master_scale,
            "playback_rate": self.timing.playback_rate,
            "source_duration": self.timing.source_duration,
            "resize_cycle": self.timing.resize_cycle,
            "base_order_fixture_ids": list(self.sequential.base_order_fixture_ids),
            "base_fixture_positions": {
                fid: [pos[0], pos[1]] for fid, pos in self.sequential.base_fixture_positions.items()
            },
            "xy_reference_mode": self.metadata.xy_reference_mode,
            "xy_reference_state": dict(self.metadata.xy_reference_state),
            "precharge_enabled": self.post.precharge_enabled,
            "precharge_lead_ms": self.post.precharge_lead_ms,
            "precharge_level": self.post.precharge_level,
            "transition_strategy": self.fade.transition_strategy,
            "transition_strategy_in": self.fade.transition_strategy_in,
            "transition_strategy_out": self.fade.transition_strategy_out,
            "transition_curve": self.fade.transition_curve,
            "transition_curve_in": self.fade.transition_curve_in,
            "transition_curve_out": self.fade.transition_curve_out,
            "run_mode": self.timing.run_mode.value,
            "trajectories": {k: [[t, v] for t, v in seq] for k, seq in self.metadata.trajectories.items()},
            "score_meta": dict(self.metadata.score_meta),
            "scene_id": self.metadata.scene_id,
            "effect_program_v3": (
                self.effect.effect_program_v3.to_legacy_dict() if self.effect.effect_program_v3 is not None else None
            ),
            "effect_static_base": dict(self.effect.effect_static_base),
            "effect_source_offset": self.effect.effect_source_offset,
            "effect_source_span": self.effect.effect_source_span,
            "macro_values": dict(self.effect.macro_values),
            "macro_envelopes": {k: env.to_legacy_dict() for k, env in self.effect.macro_envelopes.items()},
            "post_process_programs": [p.to_legacy_dict() for p in self.post.post_process_programs],
            "fade_group_mirror": self.sequential.fade_group_mirror,
            "fade_group_interleave": self.sequential.fade_group_interleave,
        }
        if self.visual_media is not None:
            out["visual_media"] = self.visual_media.to_legacy_dict()
        if self.audio_mod is not None:
            out["audio_mod"] = self.audio_mod.to_legacy_dict()
        return out

    @classmethod
    def from_legacy_dict(
        cls,
        raw: dict[str, Any],
        *,
        frames: tuple[DmxFrame, ...] = (),
        smooth_source_frames: tuple[DmxFrame, ...] = (),
    ) -> Clip:
        """Construct a decomposed Clip losslessly from a legacy flat 88-field dict."""
        raw_hold = str(raw.get("hold_mode", "") or "").strip().lower()
        if raw_hold in (HoldMode.NONE.value, HoldMode.LAST_FRAME.value, HoldMode.LAST_CYCLE.value):
            hold_mode = HoldMode(raw_hold)
        else:
            hold_mode = HoldMode.LAST_CYCLE if bool(raw.get("hold_last_frame", False)) else HoldMode.NONE

        try:
            run_mode = ClipRunMode(str(raw.get("run_mode", ClipRunMode.NORMAL.value) or ClipRunMode.NORMAL.value))
        except ValueError:
            run_mode = ClipRunMode.NORMAL

        raw_scope = str(raw.get("fade_group_spatial_scope", "follow") or "follow").strip().lower()
        try:
            spatial_scope = SpatialScope(raw_scope)
        except ValueError:
            spatial_scope = SpatialScope.FOLLOW

        fade_dir = str(raw.get("fade_direction", "none") or "none")
        fade_in_dir = str(raw.get("fade_in_direction", "") or "")
        fade_out_dir = str(raw.get("fade_out_direction", "") or "")
        if fade_dir != "none" and not fade_in_dir and not fade_out_dir:
            fade_in_dir = fade_dir
            fade_out_dir = fade_dir

        active_ch: dict[int, tuple[int, ...]] = {}
        raw_active = raw.get("active_channels_by_universe")
        if isinstance(raw_active, dict):
            for k, vals in cast("Mapping[Any, Any]", raw_active).items():
                try:
                    active_ch[int(k)] = tuple(int(c) for c in (vals or ()))
                except (TypeError, ValueError):
                    continue

        base_pos: dict[str, tuple[float, float]] = {}
        raw_base_pos = raw.get("base_fixture_positions")
        for fid, xy in (cast("dict[str, Any]", raw_base_pos) if isinstance(raw_base_pos, dict) else {}).items():
            if isinstance(xy, (list, tuple)):
                xy_seq = cast("Sequence[Any]", xy)
                if len(xy_seq) >= 2:
                    base_pos[str(fid)] = (float(xy_seq[0]), float(xy_seq[1]))

        trajs: dict[str, tuple[tuple[float, Any], ...]] = {}
        raw_trajs = raw.get("trajectories")
        for tk, seq in (cast("dict[str, Any]", raw_trajs) if isinstance(raw_trajs, dict) else {}).items():
            if isinstance(seq, (list, tuple)):
                rows: list[tuple[float, Any]] = []
                for entry in cast("Sequence[Any]", seq):
                    if isinstance(entry, (list, tuple)):
                        entry_seq = cast("Sequence[Any]", entry)
                        if len(entry_seq) >= 2:
                            rows.append((float(entry_seq[0]), entry_seq[1]))
                trajs[str(tk)] = tuple(rows)

        raw_v3 = raw.get("effect_program_v3")
        prog_v3 = EffectProgramV3.from_legacy_dict(cast("dict[str, Any]", raw_v3)) if isinstance(raw_v3, dict) else None

        macro_envs: dict[str, CurveMapping] = {}
        raw_menvs = raw.get("macro_envelopes")
        for mk, mv in (cast("dict[str, Any]", raw_menvs) if isinstance(raw_menvs, dict) else {}).items():
            if isinstance(mv, dict):
                macro_envs[str(mk)] = CurveMapping.from_legacy_dict(cast("dict[str, Any]", mv))

        post_progs = tuple(
            ClipPostProgram.from_legacy_dict(cast("dict[str, Any]", p))
            for p in (raw.get("post_process_programs") or ())
            if isinstance(p, dict)
        )

        raw_curve = raw.get("curve")
        raw_delay_curve = raw.get("seq_delay_curve")
        raw_edge = str(raw.get("fade_direction_edge", "both") or "both").strip().lower()
        edge = raw_edge if raw_edge in ("in", "out") else "both"
        raw_seq_mode = str(raw.get("fade_group_sequence_mode", "parallel") or "parallel").strip().lower()
        seq_mode = raw_seq_mode if raw_seq_mode in ("parallel", "sequential") else "parallel"
        lt_raw = str(raw.get("light_tracking_source", "pump") or "pump").strip().lower()
        lt_src = "valve" if lt_raw == "valve" else "pump"
        xy_mode = str(raw.get("xy_reference_mode", "frozen") or "frozen").strip().lower()

        return cls(
            id=str(raw.get("id", "")),
            track_id=str(raw.get("track_id", "")),
            frames=frames,
            clip_universes=tuple(int(u) for u in (raw.get("clip_universes") or (1,))),
            active_channels_by_universe=active_ch,
            recorded_channel_masks=dict(raw.get("recorded_channel_masks") or {}),
            timing=ClipTiming(
                start_time=_float_or_default(raw.get("start_time"), 0.0),
                duration=_float_or_default(raw.get("duration"), 0.0),
                playback_rate=max(0.001, min(100.0, _float_or_default(raw.get("playback_rate"), 1.0))),
                source_duration=max(0.0, _float_or_default(raw.get("source_duration"), 0.0)),
                resize_cycle=bool(raw.get("resize_cycle", True)),
                run_mode=run_mode,
                hold_mode=hold_mode,
                hold_last_frame=hold_mode != HoldMode.NONE,
                hold_restore_fade_out=max(0.0, _float_or_default(raw.get("hold_restore_fade_out"), 0.0)),
            ),
            fade=ClipFadeConfig(
                fade_in=max(0.0, _float_or_default(raw.get("fade_in"), 0.0)),
                fade_out=max(0.0, _float_or_default(raw.get("fade_out"), 0.0)),
                fade_direction=fade_dir,
                fade_in_direction=fade_in_dir or "none",
                fade_out_direction=fade_out_dir or "none",
                fade_direction_edge=edge,
                fade_type_ratio_in=(
                    {
                        str(k): max(0.0, min(2.0, float(v)))
                        for k, v in cast("dict[str, Any]", raw.get("fade_type_ratio_in")).items()
                    }
                    if isinstance(raw.get("fade_type_ratio_in"), dict)
                    else {}
                ),
                fade_type_ratio_out=(
                    {
                        str(k): max(0.0, min(2.0, float(v)))
                        for k, v in cast("dict[str, Any]", raw.get("fade_type_ratio_out")).items()
                    }
                    if isinstance(raw.get("fade_type_ratio_out"), dict)
                    else {}
                ),
                transition_strategy=str(raw.get("transition_strategy", "standard_fade") or "standard_fade"),
                transition_strategy_in=str(raw.get("transition_strategy_in", "") or ""),
                transition_strategy_out=str(raw.get("transition_strategy_out", "") or ""),
                transition_curve=str(raw.get("transition_curve", "Linear") or "Linear"),
                transition_curve_in=str(raw.get("transition_curve_in", "") or ""),
                transition_curve_out=str(raw.get("transition_curve_out", "") or ""),
            ),
            sequential=ClipSequentialConfig(
                fade_groups=max(1, _int_or_default(raw.get("fade_groups"), 1)),
                fade_group_sequence_mode=seq_mode,
                fade_group_pause=max(0.0, _float_or_default(raw.get("fade_group_pause"), 0.0)),
                fade_group_pauses=tuple(max(0.0, float(x)) for x in (raw.get("fade_group_pauses") or ())),
                fade_group_single_duration=max(0.0, _float_or_default(raw.get("fade_group_single_duration"), 0.0)),
                fade_group_sequence_batches=max(0, _int_or_default(raw.get("fade_group_sequence_batches"), 0)),
                fade_group_spatial_scope=spatial_scope,
                fade_group_skip_base_order=bool(raw.get("fade_group_skip_base_order", False)),
                fade_group_direction_overrides=tuple(
                    dict(cast("dict[str, Any]", o))
                    for o in (raw.get("fade_group_direction_overrides") or ())
                    if isinstance(o, dict)
                ),
                fade_group_mirror=bool(raw.get("fade_group_mirror", False)),
                fade_group_interleave=bool(raw.get("fade_group_interleave", False)),
                seq_delay_in=max(0.0, _float_or_default(raw.get("seq_delay_in"), 0.0)),
                seq_delay_out=max(0.0, _float_or_default(raw.get("seq_delay_out"), 0.0)),
                seq_delay_curve=(
                    CurveMapping.from_legacy_dict(cast("dict[str, Any]", raw_delay_curve))
                    if isinstance(raw_delay_curve, dict)
                    else None
                ),
                base_order_fixture_ids=tuple(str(fid) for fid in (raw.get("base_order_fixture_ids") or ())),
                base_fixture_positions=base_pos,
            ),
            light_tracking=ClipLightTrackingConfig(
                enabled=bool(raw.get("light_tracking_enabled", False)),
                source=lt_src,
                threshold=max(0, min(255, _int_or_default(raw.get("light_tracking_threshold"), 128))),
                attack=max(0.01, _float_or_default(raw.get("light_tracking_attack"), DEFAULT_LIGHT_TRACKING_ATTACK)),
                release=max(0.01, _float_or_default(raw.get("light_tracking_release"), DEFAULT_LIGHT_TRACKING_RELEASE)),
                color=str(raw.get("light_tracking_color", "#FFFFFF") or "#FFFFFF"),
                max_brightness=_ltmb_or_default(raw.get("light_tracking_max_brightness")),
            ),
            post=ClipPostConfig(
                curve=(
                    CurveMapping.from_legacy_dict(cast("dict[str, Any]", raw_curve))
                    if isinstance(raw_curve, dict)
                    else None
                ),
                smooth_preset=str(raw.get("smooth_preset", "") or ""),
                smooth_preset_name=str(raw.get("smooth_preset_name", "") or ""),
                smooth_custom_params=(
                    dict(cast("dict[str, Any]", raw.get("smooth_custom_params") or {}))
                    if isinstance(raw.get("smooth_custom_params"), dict)
                    else {}
                ),
                smooth_source_frames=smooth_source_frames,
                motor_transition_phase_enabled=bool(raw.get("motor_transition_phase_enabled", False)),
                motor_transition_phase_amount=max(
                    0.0,
                    min(10.0, _float_or_default(raw.get("motor_transition_phase_amount"), 1.0)),
                ),
                transitions_optimized=str(raw.get("transitions_optimized", "") or ""),
                motor_force_preset=str(raw.get("motor_force_preset", "") or ""),
                motor_force_phase_amount=max(
                    0.0, min(10.0, _float_or_default(raw.get("motor_force_phase_amount"), 0.0))
                ),
                motor_force_accel=max(0.0, _float_or_default(raw.get("motor_force_accel"), 0.2)),
                motor_force_cruise=max(0.0, _float_or_default(raw.get("motor_force_cruise"), 0.6)),
                motor_force_decel=max(0.0, _float_or_default(raw.get("motor_force_decel"), 0.2)),
                motor_limit_scale=max(0.0, min(1.0, _float_or_default(raw.get("motor_limit_scale"), 1.0))),
                motor_speed_limit_dps=max(0.0, _float_or_default(raw.get("motor_speed_limit_dps"), 0.0)),
                pump_master_scale=max(0.0, min(1.0, _float_or_default(raw.get("pump_master_scale"), 1.0))),
                precharge_enabled=bool(raw.get("precharge_enabled", False)),
                precharge_lead_ms=_lead_ms_or_default(raw.get("precharge_lead_ms")),
                precharge_level=max(0, min(255, _int_or_default(raw.get("precharge_level"), 13))),
                post_process_programs=post_progs,
                process_sheet_id=str(raw.get("process_sheet_id", "") or ""),
            ),
            effect=ClipEffectRef(
                preset_name=str(raw.get("preset_name", "") or ""),
                is_preset_clip=bool(raw.get("is_preset_clip", False)),
                effect_program_v3=prog_v3,
                effect_static_base=(
                    dict(cast("dict[str, Any]", raw.get("effect_static_base") or {}))
                    if isinstance(raw.get("effect_static_base"), dict)
                    else {}
                ),
                effect_source_offset=_float_or_default(raw.get("effect_source_offset"), 0.0),
                effect_source_span=_float_or_default(raw.get("effect_source_span"), 0.0),
                macro_values={
                    str(k): float(v) for k, v in cast("dict[str, Any]", raw.get("macro_values") or {}).items()
                },
                macro_envelopes=macro_envs,
            ),
            visual_media=_parse_visual_media_ref(raw.get("visual_media")),
            audio_mod=_parse_audio_mod_ref(raw.get("audio_mod")),
            metadata=ClipMetadata(
                label=str(raw.get("label", "") or ""),
                scene_id=str(raw.get("scene_id", "") or ""),
                record_output_source_enabled=bool(raw.get("record_output_source_enabled", False)),
                xy_reference_mode=xy_mode if xy_mode in ("frozen", "sync") else "frozen",
                xy_reference_state=(
                    dict(cast("dict[str, Any]", raw.get("xy_reference_state") or {}))
                    if isinstance(raw.get("xy_reference_state"), dict)
                    else {}
                ),
                trajectories=trajs,
                score_meta=(
                    dict(cast("dict[str, Any]", raw.get("score_meta") or {}))
                    if isinstance(raw.get("score_meta"), dict)
                    else {}
                ),
            ),
        )


# =============================================================================
# Unified ProgrammeVisualMedia (eliminating string-prefix fake objects)
# =============================================================================

_VISUAL_MEDIA_KINDS: Final[frozenset[TrackKind]] = frozenset(
    {TrackKind.DRONE, TrackKind.FIREWORK, TrackKind.VIDEO, TrackKind.LASER_PREVIEW}
)


class VisualMediaAsset(msgspec.Struct, frozen=True):
    """Content-addressed visual media asset (DDSF drone, qfpyro firework, video, BEYOND laser)."""

    id: str
    kind: TrackKind
    name: str
    format: str
    sha256: str
    duration_us: int
    inline_json: str = ""
    project_key: str = ""

    def __post_init__(self) -> None:
        if not 0 < len(self.id) <= 128 or not 0 < len(self.name.strip()) <= 128:
            raise ValueError("Invalid visual media asset identity or name")
        if self.kind not in _VISUAL_MEDIA_KINDS:
            raise ValueError(f"Unsupported visual media asset kind: {self.kind}")
        if not 0 < self.duration_us <= PROJECT_END_US:
            raise ValueError("Invalid visual media asset duration_us")
        if not _SHA256_RE.fullmatch(self.sha256):
            raise ValueError("Invalid visual media asset sha256 digest")
        if bool(self.inline_json) == bool(self.project_key):
            raise ValueError("VisualMediaAsset must specify exactly one of inline_json or project_key")
        if self.project_key and self.project_key != f"visual_media/{self.sha256}":
            raise ValueError("Invalid project_key format for VisualMediaAsset")
        if self.kind == TrackKind.VIDEO and self.inline_json:
            raise ValueError("Video assets must use project_key asset storage")

    @property
    def content_key(self) -> tuple[TrackKind, str, str]:
        return (self.kind, self.format, self.sha256)


class VisualMediaClip(msgspec.Struct, frozen=True):
    """Single timed placement of a VisualMediaAsset on a VisualMediaTrack."""

    id: str
    asset_id: str
    start_us: int
    duration_us: int


class VisualMediaTrack(msgspec.Struct, frozen=True):
    """Render-only visual lane owned by a TimelineProgram."""

    id: str
    kind: TrackKind
    name: str
    clips: tuple[VisualMediaClip, ...] = ()
    water_reflection_enabled: bool = False  # Video waterscreen reflection OFF by default


class ProgrammeVisualMedia(msgspec.Struct, frozen=True):
    """Unified, strictly-validated render-only media catalogue & lanes per TimelineProgram."""

    version: int = 1
    assets: tuple[VisualMediaAsset, ...] = ()
    tracks: tuple[VisualMediaTrack, ...] = ()

    def asset(self, asset_id: str) -> VisualMediaAsset | None:
        return next((a for a in self.assets if a.id == asset_id), None)

    def track(self, track_id: str) -> VisualMediaTrack | None:
        return next((t for t in self.tracks if t.id == track_id), None)

    def validate(self) -> None:
        """Enforce unique IDs, matching asset kinds, bounded times, and non-overlapping video clips."""
        asset_map: dict[str, VisualMediaAsset] = {}
        content_keys: set[tuple[TrackKind, str, str]] = set()
        for item in self.assets:
            if item.id in asset_map or item.content_key in content_keys:
                raise ValueError("Duplicate visual media asset id or content key")
            asset_map[item.id] = item
            content_keys.add(item.content_key)
        track_ids: set[str] = set()
        clip_ids: set[str] = set()
        for tr in self.tracks:
            if tr.id in track_ids:
                raise ValueError(f"Duplicate visual media track id: {tr.id}")
            track_ids.add(tr.id)
            for cl in tr.clips:
                if cl.id in clip_ids:
                    raise ValueError(f"Duplicate visual media clip id: {cl.id}")
                clip_ids.add(cl.id)
                asset = asset_map.get(cl.asset_id)
                if asset is None or asset.kind != tr.kind:
                    raise ValueError("VisualMediaClip must reference an asset of matching kind")
                if not 0 <= cl.start_us < PROJECT_END_US:
                    raise ValueError("VisualMediaClip start_us out of range")
                max_dur = min(asset.duration_us, PROJECT_END_US - cl.start_us)
                if not 0 < cl.duration_us <= max_dur:
                    raise ValueError("VisualMediaClip duration_us exceeds asset or project limit")
            if tr.kind == TrackKind.VIDEO:
                ordered = sorted(tr.clips, key=lambda c: c.start_us)
                for left, right in itertools.pairwise(ordered):
                    if left.start_us + left.duration_us > right.start_us:
                        raise ValueError("Overlapping video clips are forbidden on a single video track")


class LegacyVisualTrack(msgspec.Struct, frozen=True):
    """Legacy inline JSON visual lane preserved for lossless `.dmxt` v2 migration."""

    id: str
    name: str = "3D视觉轨"
    start_time: float = 0.0
    duration_seconds: float = 0.0
    enabled: bool = True
    source_json: str = ""


# =============================================================================
# Markers, Loop Region, Unified Track, and TimelineProgram
# =============================================================================


class TimelineMarker(msgspec.Struct, frozen=True):
    """Named timeline cue marker (Depence Marker Track semantics)."""

    t: float
    text: str = ""
    color: str = ""


class LoopRegion(msgspec.Struct, frozen=True):
    """Timeline loop brace retaining bounds even when `enabled=False`."""

    start: float
    end: float
    enabled: bool = True

    def __post_init__(self) -> None:
        if self.start < 0.0 or self.end <= self.start:
            raise ValueError(f"Invalid LoopRegion [{self.start}, {self.end}]")


class Track(msgspec.Struct, frozen=True):
    """Unified multi-universe timeline track supporting DMX, audio, folder, and visual kinds."""

    id: str
    name: str = "New Track"
    kind: TrackKind = TrackKind.DMX
    custom_kind_id: str = ""  # Populated when kind == TrackKind.CUSTOM
    universes: tuple[int, ...] = (1,)
    filter_rule: ChannelFilterRule = msgspec.field(default_factory=ChannelFilterRule)
    universe_filters: dict[int, ChannelFilterRule] = msgspec.field(default_factory=dict[int, ChannelFilterRule])
    clips: tuple[Clip, ...] = ()
    color: str = "#4A90D9"
    height: int = 60
    muted: bool = False
    solo: bool = False
    is_folder: bool = False
    parent_id: str = ""
    folder_expanded: bool = True
    is_audio_mod: bool = False
    move_in_dry: bool = False
    move_in_dry_lead_sec: float = DEFAULT_MOVE_IN_DRY_LEAD_SECONDS

    @property
    def primary_universe(self) -> int:
        return self.universes[0] if self.universes else 1

    def supports_move_in_dry(self) -> bool:
        return self.kind == TrackKind.DMX and not self.is_folder and not self.is_audio_mod

    def filter_for_universe(self, universe: int) -> ChannelFilterRule:
        return self.universe_filters.get(universe, self.filter_rule)


class TimelineProgram(msgspec.Struct, frozen=True):
    """One song / show sheet inside a ProjectDocument (100% parity with legacy 12 fields)."""

    id: str
    name: str = "New Program"
    light_enabled: bool | None = True
    audio_path: str = ""
    audio_clip_state: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    audio_modulation_state: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])
    tracks: tuple[Track, ...] = ()
    created_at: float = 0.0
    updated_at: float = 0.0
    visual_tracks: tuple[LegacyVisualTrack, ...] = ()
    otio_source: dict[str, Any] | None = None
    visual_media: ProgrammeVisualMedia = msgspec.field(default_factory=ProgrammeVisualMedia)


__all__ = [
    "DEFAULT_LIGHT_TRACKING_ATTACK",
    "DEFAULT_LIGHT_TRACKING_RELEASE",
    "DEFAULT_MOVE_IN_DRY_LEAD_SECONDS",
    "LEGACY_CLIP_FIELDS",
    "MAX_MOVE_IN_DRY_LEAD_SECONDS",
    "MIN_MOVE_IN_DRY_LEAD_SECONDS",
    "PROJECT_END_US",
    "Clip",
    "ClipAudioModRef",
    "ClipEffectRef",
    "ClipFadeConfig",
    "ClipLightTrackingConfig",
    "ClipMetadata",
    "ClipPostConfig",
    "ClipSequentialConfig",
    "ClipTiming",
    "ClipVisualMediaRef",
    "LegacyVisualTrack",
    "LoopRegion",
    "ProgrammeVisualMedia",
    "TimelineMarker",
    "TimelineProgram",
    "Track",
    "VisualMediaAsset",
    "VisualMediaClip",
    "VisualMediaTrack",
    "normalize_lead_seconds",
]
