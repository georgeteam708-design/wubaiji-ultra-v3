"""Headless `AudioParamModulator` and `MusicToEffectBridge` (zero `QObject`, zero singletons).

Replaces Qt signals and process-global singletons from legacy `audio_param_modulator.py`
and `music_to_effect_bridge.py` with clean dependency-injected headless classes that emit
immutable commands to callback subscribers and optional `IEventBus` topics.
"""

from __future__ import annotations

import math
import random
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

import msgspec

from wubaiji.domain.audio import AudioModulationRule, MusicStructureEvent
from wubaiji.ports.services import IEventBus, UnsubscribeFn

TRACK_TYPES: Final[dict[str, dict[str, Any]]] = {
    "light": {"ch_types": ("dimmer", "R", "G", "B", "W"), "label": "灯光", "icon": "L"},
    "pump": {"ch_types": ("pump",), "label": "水泵/变频", "icon": "P"},
    "motor": {"ch_types": ("motor_x", "motor_y"), "label": "数控电机", "icon": "M"},
    "valve": {"ch_types": ("valve",), "label": "电磁阀", "icon": "V"},
    "color": {"ch_types": ("R", "G", "B"), "label": "颜色", "icon": "C"},
}

AUDIO_SOURCES: Final[dict[str, str]] = {
    "rms": "整体力度（RMS）",
    "peak": "峰值电平",
    "bpm": "节拍速度（BPM）",
    "beat_phase": "节拍相位（0~1）",
    "band_sub": "超低频（0~80Hz）",
    "band_bass": "低频（80~250Hz）",
    "band_mid": "中频（250~2kHz）",
    "band_high": "高频（2k~8kHz）",
    "band_air": "超高频（8k+）",
    "kick": "踢鼓在场度",
    "snare": "军鼓在场度",
    "hihat": "踩镲在场度",
    "bass": "贝斯在场度",
    "melody": "旋律在场度",
    "pad": "铺底在场度",
    "flux": "频谱变化率",
    "onset_density": "节奏密度",
    "bar_energy": "小节平均能量",
}

MODULATABLE_PARAMS: Final[tuple[str, ...]] = (
    "speed",
    "phase_step",
    "min",
    "max",
    "brightness",
    "on_val",
    "off_val",
    "width",
    "rate",
    "density",
    "size",
    "phase",
    "attack",
    "decay",
    "spread",
    "complexity",
)

_COMMON_RANGE_KEYS: Final[tuple[str, ...]] = (
    "min",
    "max",
    "brightness",
    "on_val",
    "off_val",
    "low",
    "high",
    "level",
    "value",
    "base",
    "amplitude",
)


@dataclass
class ModRule:
    """Single audio-source to effect-parameter modulation mapping rule."""

    source: str
    param_key: str
    out_min: float
    out_max: float
    in_min: float = 0.0
    in_max: float = 1.0
    smooth: float = 0.15
    enabled: bool = True
    curve: str = "linear"  # linear | exp | log | step
    smooth_mode: str = "ema"  # ema | fir5

    def map_value(self, raw: float) -> float:
        out_min = float(self.out_min) if math.isfinite(self.out_min) else 0.0
        out_max = float(self.out_max) if math.isfinite(self.out_max) else out_min
        if not isinstance(raw, (int, float)) or not math.isfinite(raw):
            return out_min
        in_min = float(self.in_min) if math.isfinite(self.in_min) else 0.0
        in_max = float(self.in_max) if math.isfinite(self.in_max) else 1.0
        span = in_max - in_min
        t = 0.5 if (not math.isfinite(span) or abs(span) < 1e-9) else (float(raw) - in_min) / span
        t = max(0.0, min(1.0, t))
        if self.curve == "exp":
            t = t * t
        elif self.curve == "log":
            t = math.sqrt(t)
        elif self.curve == "step":
            t = 1.0 if t >= 0.5 else 0.0
        return out_min + t * (out_max - out_min)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "param_key": self.param_key,
            "out_min": self.out_min,
            "out_max": self.out_max,
            "in_min": self.in_min,
            "in_max": self.in_max,
            "smooth": self.smooth,
            "enabled": self.enabled,
            "curve": self.curve,
            "smooth_mode": self.smooth_mode,
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ModRule:
        return cls(
            source=str(raw.get("source", "rms")),
            param_key=str(raw.get("param_key", "speed")),
            out_min=float(raw.get("out_min", 0.5)),
            out_max=float(raw.get("out_max", 4.0)),
            in_min=float(raw.get("in_min", 0.0)),
            in_max=float(raw.get("in_max", 1.0)),
            smooth=float(raw.get("smooth", 0.15)),
            enabled=bool(raw.get("enabled", True)),
            curve=str(raw.get("curve", "linear")),
            smooth_mode=str(raw.get("smooth_mode", "ema")),
        )


@dataclass
class TypeModConfig:
    """Per-track-type modulation rule set."""

    track_type: str
    enabled: bool = False
    rules: list[ModRule] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "track_type": self.track_type,
            "enabled": self.enabled,
            "rules": [r.to_dict() for r in self.rules],
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> TypeModConfig:
        return cls(
            track_type=str(raw.get("track_type", "light")),
            enabled=bool(raw.get("enabled", False)),
            rules=[ModRule.from_dict(item) for item in (raw.get("rules") or ())],
        )


def get_default_mod_config(track_type: str) -> TypeModConfig:
    if track_type == "light":
        return TypeModConfig(
            track_type="light",
            enabled=False,
            rules=[
                ModRule("rms", "max", 80.0, 255.0, smooth=0.12, curve="log"),
                ModRule("bpm", "speed", 0.5, 6.0, in_min=60.0, in_max=180.0, smooth=0.05),
                ModRule("beat_phase", "phase_step", 0.0, 0.3, smooth=0.0),
                ModRule("kick", "min", 0.0, 60.0, smooth=0.25, curve="exp"),
            ],
        )
    if track_type == "pump":
        return TypeModConfig(
            track_type="pump",
            enabled=False,
            rules=[
                ModRule("rms", "max", 100.0, 255.0, smooth=0.10, curve="log"),
                ModRule("bpm", "speed", 0.3, 4.0, in_min=60.0, in_max=180.0, smooth=0.08),
                ModRule("bass", "min", 0.0, 80.0, smooth=0.20, curve="exp"),
            ],
        )
    if track_type == "motor":
        return TypeModConfig(
            track_type="motor",
            enabled=False,
            rules=[
                ModRule("rms", "speed", 0.2, 3.0, smooth=0.15),
                ModRule("bpm", "speed", 0.5, 4.0, in_min=60.0, in_max=180.0, smooth=0.06),
                ModRule("melody", "phase_step", 0.0, 0.25, smooth=0.20),
            ],
        )
    if track_type == "valve":
        return TypeModConfig(
            track_type="valve",
            enabled=False,
            rules=[
                ModRule("kick", "rate", 0.5, 8.0, smooth=0.10, curve="exp"),
                ModRule("snare", "max", 100.0, 255.0, smooth=0.15),
                ModRule("bpm", "speed", 0.5, 6.0, in_min=60.0, in_max=180.0, smooth=0.05),
            ],
        )
    return TypeModConfig(track_type=track_type, enabled=False, rules=[])


def evaluate_domain_rule(rule: AudioModulationRule, event: MusicStructureEvent) -> float:
    """Evaluate an L0 `AudioModulationRule` (`energy`/`beat_strength`/`band_*`/`onset_flux`) to [0, 1]."""
    if not rule.enabled or not event.has_audio:
        return 0.0
    bands = list(event.bands) + [0.0] * max(0, 8 - len(event.bands))
    source_map = {
        "energy": float(event.rms),
        "beat_strength": float(event.peak if event.is_beat else event.rms * (1.0 - event.beat_phase)),
        "band_low": float((bands[0] + bands[1]) * 0.5),
        "band_mid": float((bands[2] + bands[3]) * 0.5),
        "band_high": float((bands[4] + bands[5] + bands[6] + bands[7]) * 0.25),
        "onset_flux": float(event.novelty),
    }
    raw = max(0.0, min(1.0, source_map.get(rule.source, 0.0)))
    return max(0.0, min(1.0, raw * rule.wet))


class AudioParamModulator:
    """Pure headless audio parameter modulator (zero Qt, zero global singleton)."""

    def __init__(self, *, configs: Mapping[str, TypeModConfig] | None = None) -> None:
        self._configs: dict[str, TypeModConfig] = {
            tt: (configs[tt] if configs and tt in configs else get_default_mod_config(tt)) for tt in TRACK_TYPES
        }
        self._smooth_state: dict[str, dict[str, float]] = {tt: {} for tt in TRACK_TYPES}
        self._fir_state: dict[str, dict[str, deque[float]]] = {tt: {} for tt in TRACK_TYPES}
        self._global_enabled: bool = False

    @property
    def global_enabled(self) -> bool:
        return self._global_enabled

    def set_global_enabled(self, enabled: bool) -> None:
        self._global_enabled = bool(enabled)
        if not self._global_enabled:
            self.reset_smoothing()

    def reset_smoothing(self) -> None:
        for bucket in self._smooth_state.values():
            bucket.clear()
        for fbucket in self._fir_state.values():
            fbucket.clear()

    def get_config(self, track_type: str) -> TypeModConfig:
        return self._configs.get(track_type, TypeModConfig(track_type=track_type))

    def set_config(self, config: TypeModConfig) -> None:
        self._configs[config.track_type] = config

    def is_type_enabled(self, track_type: str) -> bool:
        cfg = self._configs.get(track_type)
        return self._global_enabled and cfg is not None and cfg.enabled

    def set_type_enabled(self, track_type: str, enabled: bool) -> None:
        cfg = self._configs.get(track_type)
        if cfg is not None:
            cfg.enabled = bool(enabled)

    def add_rule(self, track_type: str, rule: ModRule) -> None:
        cfg = self._configs.setdefault(track_type, TypeModConfig(track_type=track_type))
        cfg.rules.append(rule)

    def remove_rule(self, track_type: str, index: int) -> None:
        cfg = self._configs.get(track_type)
        if cfg is not None and 0 <= index < len(cfg.rules):
            cfg.rules.pop(index)

    @staticmethod
    def extract_sources(event: MusicStructureEvent) -> dict[str, float]:
        bands = list(event.bands) + [0.0] * max(0, 8 - len(event.bands))
        inst = event.instruments
        extras = event.extras
        return {
            "rms": float(event.rms),
            "peak": float(event.peak),
            "bpm": float(event.bpm),
            "beat_phase": float(event.beat_phase),
            "band_sub": float(bands[0]),
            "band_bass": float(bands[1]),
            "band_mid": float((bands[2] + bands[3]) * 0.5),
            "band_high": float((bands[4] + bands[5]) * 0.5),
            "band_air": float((bands[6] + bands[7]) * 0.5),
            "kick": float(inst.get("kick", 0.0)),
            "snare": float(inst.get("snare", 0.0)),
            "hihat": float(inst.get("hihat", 0.0)),
            "bass": float(inst.get("bass", 0.0)),
            "melody": float(inst.get("melody", 0.0)),
            "pad": float(inst.get("pad", 0.0)),
            "flux": float(extras.get("spectral_flux", extras.get("flux", event.novelty))),
            "onset_density": float(extras.get("onset_density", 0.0)),
            "bar_energy": float(event.bar_energy),
        }

    def _smooth(self, track_type: str, param_key: str, target: float, alpha: float, mode: str) -> float:
        t_val = target if math.isfinite(target) else 0.0
        a_val = max(0.0, min(1.0, alpha if math.isfinite(alpha) else 0.0))
        state = self._smooth_state.setdefault(track_type, {})
        if mode == "fir5":
            fstate = self._fir_state.setdefault(track_type, {})
            hist = fstate.get(param_key)
            if hist is None:
                hist = deque([t_val] * 5, maxlen=5)
                fstate[param_key] = hist
            hist.append(t_val)
            smoothed = (hist[0] + 2.0 * hist[1] + 3.0 * hist[2] + 2.0 * hist[3] + hist[4]) / 9.0
            state[param_key] = smoothed
            return smoothed
        cur = state.get(param_key, t_val)
        if not math.isfinite(cur):
            cur = t_val
        smoothed = cur + (1.0 - a_val) * (t_val - cur)
        state[param_key] = smoothed
        return smoothed

    def compute_modulated_params(
        self,
        track_type: str,
        base_params: Mapping[str, Any],
        event: MusicStructureEvent,
    ) -> dict[str, Any]:
        """Compute modulated effect parameters for `track_type` without mutating `base_params`."""
        if not self.is_type_enabled(track_type):
            return dict(base_params)
        cfg = self._configs.get(track_type)
        if cfg is None or not cfg.rules:
            return dict(base_params)
        sources = self.extract_sources(event)
        out = dict(base_params)
        for rule in cfg.rules:
            if not rule.enabled:
                continue
            target = rule.map_value(sources.get(rule.source, 0.0))
            out[rule.param_key] = self._smooth(track_type, rule.param_key, target, rule.smooth, rule.smooth_mode)
        return out

    def apply_frame_to_dmx(
        self,
        dmx_buffer: bytearray,
        channel_offsets: Mapping[str, int],
        event: MusicStructureEvent,
        *,
        track_type: str = "light",
        base_params: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Modulate from a `MusicStructureEvent` and write clamped bytes into a 512-byte DMX buffer."""
        modulated = self.compute_modulated_params(track_type, base_params or {}, event)
        for param_key, idx in channel_offsets.items():
            if param_key in modulated and 0 <= int(idx) < len(dmx_buffer):
                dmx_buffer[int(idx)] = max(0, min(255, round(float(modulated[param_key]))))
        return modulated

    def to_dict(self) -> dict[str, Any]:
        return {
            "global_enabled": self._global_enabled,
            "configs": {tt: cfg.to_dict() for tt, cfg in self._configs.items()},
        }

    def load_dict(self, raw: Mapping[str, Any]) -> None:
        self._global_enabled = bool(raw.get("global_enabled", False))
        raw_cfgs = raw.get("configs")
        if isinstance(raw_cfgs, Mapping):
            for tt, cfg_data in raw_cfgs.items():
                if isinstance(cfg_data, Mapping):
                    self._configs[str(tt)] = TypeModConfig.from_dict(cfg_data)
        self.reset_smoothing()


# =============================================================================
# Headless `MusicToEffectBridge` (Zero `QObject`, Zero Singletons)
# =============================================================================


class PresetPoolEntry(msgspec.Struct, frozen=True):
    preset_id: str
    weight: float = 1.0
    params_override: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class SectionPresetSet(msgspec.Struct, frozen=True):
    section: str
    track_type: str = "light"
    section_presets: tuple[PresetPoolEntry, ...] = ()
    bar_presets: tuple[PresetPoolEntry, ...] = ()
    ch_types: tuple[str, ...] = ()
    sort_mode: str = "index"
    enabled: bool = True


class EffectApplyCommand(msgspec.Struct, frozen=True):
    """Immutable command emitted by `MusicToEffectBridge` whenever a preset or parameter updates."""

    track_type: str
    preset_id: str
    params: dict[str, Any]
    ch_types: tuple[str, ...]
    sort_mode: str = "index"
    reason: str = "tick"


def _pe(name: str, **params_override: Any) -> PresetPoolEntry:
    return PresetPoolEntry(name, params_override=params_override)


def default_preset_sets(track_type: str) -> tuple[SectionPresetSet, ...]:
    if track_type == "light":
        return (
            SectionPresetSet("intro", "light", (_pe("fader_breath"),), (_pe("wave_sine"),), ("dimmer",), "linear_x"),
            SectionPresetSet("verse", "light", (_pe("atx_energy_floor"),), (_pe("wave_triangle"),), ("dimmer",)),
            SectionPresetSet(
                "build", "light", (_pe("atx_beat_chase_sequential"),), (_pe("staircase"),), ("dimmer",), "linear_x"
            ),
            SectionPresetSet(
                "chorus",
                "light",
                (_pe("wave_rainbow"), _pe("atx_beat_pulse", ch_type="R")),
                (_pe("chase_strobe_global"),),
                ("R", "G", "B"),
            ),
            SectionPresetSet("drop", "light", (_pe("atx_peak_flash"),), (_pe("dimmer_pulse"),), ("dimmer",)),
            SectionPresetSet(
                "breakdown", "light", (_pe("smooth_breathe"),), (_pe("fader_breath"),), ("dimmer",), "linear_y"
            ),
            SectionPresetSet("outro", "light", (_pe("fader_linear"),), (_pe("fader_linear"),), ("dimmer",)),
        )
    if track_type == "pump":
        return (
            SectionPresetSet("intro", "pump", (_pe("pump_pressure_wave"),), (_pe("pump_pressure_wave"),), ("pump",)),
            SectionPresetSet(
                "verse", "pump", (_pe("fountain_height_gradient"),), (_pe("fountain_running"),), ("pump",)
            ),
            SectionPresetSet(
                "chorus",
                "pump",
                (_pe("fountain_burst"), _pe("fountain_tidal")),
                (_pe("fountain_running"),),
                ("pump",),
            ),
            SectionPresetSet(
                "drop",
                "pump",
                (_pe("fountain_burst"),),
                (_pe("atx_beat_strobe", ch_type="pump", duty=0.3),),
                ("pump",),
            ),
            SectionPresetSet(
                "build", "pump", (_pe("fountain_height_gradient"),), (_pe("pump_pressure_wave"),), ("pump",)
            ),
            SectionPresetSet(
                "breakdown", "pump", (_pe("pump_pressure_wave"),), (_pe("pump_pressure_wave"),), ("pump",)
            ),
            SectionPresetSet("outro", "pump", (_pe("pump_pressure_wave"),), (_pe("pump_pressure_wave"),), ("pump",)),
        )
    if track_type == "motor":
        axes = ("motor_x", "motor_y")
        return (
            SectionPresetSet("intro", "motor", (_pe("cur_ms_circles1"),), (_pe("cur_ms_circles1"),), axes),
            SectionPresetSet("verse", "motor", (_pe("cur_ms_spirals1"),), (_pe("cur_ms_circles1"),), axes),
            SectionPresetSet("chorus", "motor", (_pe("cur_audio_motor_audio_shake"),), (_pe("cur_ms_spirals1"),), axes),
            SectionPresetSet("drop", "motor", (_pe("cur_audio_motor_audio_shake"),), (_pe("motor_random_jump"),), axes),
            SectionPresetSet("build", "motor", (_pe("cur_ms_spirals1"),), (_pe("cur_ms_circles1"),), axes),
            SectionPresetSet("breakdown", "motor", (_pe("cur_ms_circles1"),), (_pe("cur_ms_circles1"),), axes),
            SectionPresetSet("outro", "motor", (_pe("cur_ms_circles1"),), (_pe("cur_ms_circles1"),), axes),
        )
    if track_type == "valve":
        strobe = (_pe("atx_beat_strobe", ch_type="valve", duty=0.3),)
        return (
            SectionPresetSet("intro", "valve", (_pe("valve_pulse"),), (_pe("valve_pulse"),), ("valve",)),
            SectionPresetSet("verse", "valve", (_pe("valve_sequential"),), (_pe("valve_pulse"),), ("valve",)),
            SectionPresetSet("chorus", "valve", strobe, (_pe("valve_sequential"),), ("valve",)),
            SectionPresetSet("drop", "valve", strobe, (_pe("valve_pulse", rate=4.0),), ("valve",)),
            SectionPresetSet("build", "valve", (_pe("valve_sequential"),), (_pe("valve_pulse"),), ("valve",)),
            SectionPresetSet("breakdown", "valve", (_pe("valve_pulse"),), (_pe("valve_pulse"),), ("valve",)),
            SectionPresetSet("outro", "valve", (_pe("valve_pulse"),), (_pe("valve_pulse"),), ("valve",)),
        )
    return ()


class MusicToEffectBridge:
    """Headless multi-track-type audio-structure to effect bridge (zero `QObject`, zero singletons)."""

    def __init__(
        self,
        *,
        modulator: AudioParamModulator | None = None,
        event_bus: IEventBus | None = None,
        rng: random.Random | None = None,
        preset_params_provider: Callable[[str], Mapping[str, Any]] | None = None,
    ) -> None:
        self._modulator = modulator if modulator is not None else AudioParamModulator()
        self._event_bus = event_bus
        self._rng = rng if rng is not None else random.Random(42)
        self._preset_params_provider = preset_params_provider
        self._enabled = False
        self._active_types: dict[str, bool] = {
            "light": True,
            "pump": False,
            "motor": False,
            "valve": False,
            "color": False,
        }
        self._preset_sets: dict[str, tuple[SectionPresetSet, ...]] = {tt: default_preset_sets(tt) for tt in TRACK_TYPES}
        self._current_presets: dict[str, str] = dict.fromkeys(TRACK_TYPES, "")
        self._current_section: str = "unknown"
        self._current_bar: int = -1
        self._last_section_change_t: float = float("-inf")
        self._last_bar_change_t: float = float("-inf")
        self._switch_speed: float = 1.0
        self._min_section_interval: float = 1.5
        self._min_bar_interval: float = 1.0
        self._modulate_min_dt: float = 1.0 / 250.0
        self._last_modulate_t: float = float("-inf")
        self._common_range_enabled: bool = False
        self._cap_profiles: dict[str, Any] = {}
        self._listeners: list[Callable[[EffectApplyCommand], None]] = []

    @property
    def modulator(self) -> AudioParamModulator:
        return self._modulator

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        was = self._enabled
        self._enabled = bool(enabled)
        if not self._enabled and was:
            self.clear_current_presets()

    def set_type_active(self, track_type: str, active: bool) -> None:
        if track_type in TRACK_TYPES:
            self._active_types[track_type] = bool(active)
            if not active:
                self._current_presets[track_type] = ""

    def is_type_active(self, track_type: str) -> bool:
        return self._active_types.get(track_type, False)

    def active_types(self) -> tuple[str, ...]:
        return tuple(tt for tt, on in self._active_types.items() if on)

    def get_current_preset(self, track_type: str) -> str:
        return self._current_presets.get(track_type, "")

    def clear_current_presets(self) -> None:
        for tt in TRACK_TYPES:
            self._current_presets[tt] = ""

    def reset_timeline(self) -> None:
        """Reset monotonic cooldown timestamps after backward seek, loop wrap, or stop."""
        self._last_section_change_t = float("-inf")
        self._last_bar_change_t = float("-inf")
        self._last_modulate_t = float("-inf")

    def set_switch_speed(self, speed: float) -> None:
        self._switch_speed = max(0.05, min(16.0, float(speed)))
        self._min_section_interval = 1.5 / self._switch_speed
        self._min_bar_interval = 1.0 / self._switch_speed

    def set_common_range_enabled(self, enabled: bool) -> None:
        self._common_range_enabled = bool(enabled)

    def set_capability_profiles(self, profiles: Mapping[str, Any]) -> None:
        self._cap_profiles = dict(profiles)

    def subscribe(self, listener: Callable[[EffectApplyCommand], None]) -> UnsubscribeFn:
        self._listeners.append(listener)

        def _unsub() -> None:
            if listener in self._listeners:
                self._listeners.remove(listener)

        return _unsub

    def _emit(self, cmd: EffectApplyCommand) -> None:
        for handler in list(self._listeners):
            handler(cmd)
        if self._event_bus is not None:
            self._event_bus.publish("audio.effect.apply", cmd)

    def _find_preset_set(self, section: str, track_type: str) -> SectionPresetSet | None:
        for pset in self._preset_sets.get(track_type, ()):
            if pset.enabled and pset.section == section:
                return pset
        return None

    def _pick_entry(self, pool: Sequence[PresetPoolEntry]) -> PresetPoolEntry | None:
        if not pool:
            return None
        weights = [max(0.01, float(p.weight)) for p in pool]
        return self._rng.choices(list(pool), weights=weights, k=1)[0]

    def _compute_common_range(self, track_type: str) -> tuple[int, int]:
        if not self._common_range_enabled or not self._cap_profiles:
            return (0, 255)
        want = set(TRACK_TYPES.get(track_type, {}).get("ch_types", ()))
        lo, hi, found = 0, 255, False
        for prof in self._cap_profiles.values():
            chans = set(prof.get_active_channels()) if hasattr(prof, "get_active_channels") else set()
            if want and chans and not (chans & want):
                continue
            lo = max(lo, int(getattr(prof, "out_lo", 0)))
            hi = min(hi, int(getattr(prof, "out_hi", 255)))
            found = True
        if not found or lo >= hi:
            return (0, 255)
        return (lo, hi)

    def _apply_common_range(self, track_type: str, params: dict[str, Any]) -> dict[str, Any]:
        lo, hi = self._compute_common_range(track_type)
        if lo <= 0 and hi >= 255:
            return params
        span = hi - lo
        out = dict(params)
        for key in _COMMON_RANGE_KEYS:
            if key not in out:
                continue
            val = out[key]
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                continue
            clamped = max(0.0, min(255.0, float(val)))
            mapped = lo + (clamped / 255.0) * span
            out[key] = round(mapped) if isinstance(val, int) else mapped
        return out

    def _base_params(self, preset_id: str, override: Mapping[str, Any] | None = None) -> dict[str, Any]:
        base = dict(self._preset_params_provider(preset_id)) if self._preset_params_provider is not None else {}
        if override:
            base.update(override)
        return base

    def on_structure_event(self, event: MusicStructureEvent) -> tuple[EffectApplyCommand, ...]:
        """Process a `section_change`, `bar_change`, or dramatic `MusicStructureEvent`."""
        if not self._enabled or not event.has_audio:
            return ()
        emitted: list[EffectApplyCommand] = []
        if event.event_type == "section_change":
            if event.t < self._last_section_change_t:
                self._last_section_change_t = float("-inf")
            if (event.t - self._last_section_change_t) < self._min_section_interval:
                return ()
            self._last_section_change_t = event.t
            self._current_section = event.section_label
            for tt in self.active_types():
                pset = self._find_preset_set(event.section_label, tt)
                if pset is None:
                    continue
                entry = self._pick_entry(pset.section_presets)
                if entry is None:
                    continue
                self._current_presets[tt] = entry.preset_id
                params = self._apply_common_range(tt, self._base_params(entry.preset_id, entry.params_override))
                cmd = EffectApplyCommand(
                    track_type=tt,
                    preset_id=entry.preset_id,
                    params=params,
                    ch_types=pset.ch_types,
                    sort_mode=pset.sort_mode,
                    reason="section_change",
                )
                self._emit(cmd)
                emitted.append(cmd)
        elif event.event_type == "bar_change":
            if event.t < self._last_bar_change_t:
                self._last_bar_change_t = float("-inf")
            if (event.t - self._last_bar_change_t) < self._min_bar_interval:
                return ()
            self._last_bar_change_t = event.t
            self._current_bar = event.bar_number
            section = event.section_label if event.section_label != "unknown" else self._current_section
            for tt in self.active_types():
                pset = self._find_preset_set(section, tt)
                if pset is None:
                    continue
                entry = self._pick_entry(pset.bar_presets or pset.section_presets)
                if entry is None:
                    continue
                self._current_presets[tt] = entry.preset_id
                params = self._apply_common_range(tt, self._base_params(entry.preset_id, entry.params_override))
                cmd = EffectApplyCommand(
                    track_type=tt,
                    preset_id=entry.preset_id,
                    params=params,
                    ch_types=pset.ch_types,
                    sort_mode=pset.sort_mode,
                    reason="bar_change",
                )
                self._emit(cmd)
                emitted.append(cmd)
        return tuple(emitted)

    def on_analysis_tick(self, event: MusicStructureEvent) -> tuple[EffectApplyCommand, ...]:
        """Modulate active presets on a real-time analysis tick (silently skipped when `has_audio=False`)."""
        if not self._enabled or not event.has_audio:
            return ()
        if event.t < self._last_modulate_t:
            self._last_modulate_t = float("-inf")
        if (event.t - self._last_modulate_t) < self._modulate_min_dt:
            return ()
        self._last_modulate_t = event.t
        if not self._modulator.global_enabled:
            return ()
        emitted: list[EffectApplyCommand] = []
        for tt in self.active_types():
            if not self._modulator.is_type_enabled(tt):
                continue
            pid = self._current_presets.get(tt, "")
            if not pid:
                continue
            modulated = self._modulator.compute_modulated_params(tt, self._base_params(pid), event)
            modulated = self._apply_common_range(tt, modulated)
            pset = self._find_preset_set(self._current_section, tt)
            ch_types = pset.ch_types if pset is not None else tuple(TRACK_TYPES[tt]["ch_types"])
            sort_mode = pset.sort_mode if pset is not None else "index"
            cmd = EffectApplyCommand(
                track_type=tt,
                preset_id=pid,
                params=modulated,
                ch_types=ch_types,
                sort_mode=sort_mode,
                reason="analysis_tick",
            )
            self._emit(cmd)
            emitted.append(cmd)
        return tuple(emitted)

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self._enabled,
            "active_types": dict(self._active_types),
            "switch_speed": self._switch_speed,
            "common_range_enabled": self._common_range_enabled,
            "modulator": self._modulator.to_dict(),
        }

    def load_dict(self, raw: Mapping[str, Any]) -> None:
        self._enabled = bool(raw.get("enabled", False))
        active = raw.get("active_types")
        if isinstance(active, Mapping):
            for tt in TRACK_TYPES:
                if tt in active:
                    self._active_types[tt] = bool(active[tt])
        if "switch_speed" in raw:
            self.set_switch_speed(float(raw["switch_speed"]))
        self._common_range_enabled = bool(raw.get("common_range_enabled", False))
        mod_raw = raw.get("modulator")
        if isinstance(mod_raw, Mapping):
            self._modulator.load_dict(mod_raw)


__all__ = [
    "AUDIO_SOURCES",
    "MODULATABLE_PARAMS",
    "TRACK_TYPES",
    "AudioParamModulator",
    "EffectApplyCommand",
    "ModRule",
    "MusicToEffectBridge",
    "PresetPoolEntry",
    "SectionPresetSet",
    "TypeModConfig",
    "default_preset_sets",
    "evaluate_domain_rule",
    "get_default_mod_config",
]
