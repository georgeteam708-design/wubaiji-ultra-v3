"""Headless 15-layer LiveMixerService, 6-state SafetyInterlock, Grand Master & 40Hz RecordEngine.

100% Qt-free, zero global singletons, zero private attribute pokes.
Enforces the exact single hardware output boundary (`IDmxTransport`) and exact
Golden Twin parity invariants from #44 (`crates/wubaiji_dmx`).
"""

from __future__ import annotations

import logging
import math
import threading
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final, Protocol, runtime_checkable

from wubaiji.domain.dmx import (
    DEFAULT_GRAND_MASTER_GAIN,
    DMX_CHANNELS_PER_UNIVERSE,
    ZERO_UNIVERSE_BYTES,
    ChannelFilterRule,
    DmxFrame,
    DmxMixRequest,
    DmxUniverseFrame,
    SafetyInterlockRule,
)
from wubaiji.domain.enums import (
    ALL_LAYER_ORDER,
    BASE_LAYER_ORDER,
    DMX_LAYER_SPECS,
    MOTOR_CENTER_HOME,
    SHAPE_LAYER_ORDER,
    DmxLayerCategory,
    DmxLayerId,
    InterlockState,
    RecordState,
)
from wubaiji.domain.timeline import Clip, ClipMetadata, ClipTiming
from wubaiji.ports.registries import IDmxTransport
from wubaiji.ports.services import IClock, IEventBus, UnsubscribeFn

logger = logging.getLogger(__name__)

# Deterministic runtime override order matching NetworkManager & crates/wubaiji_dmx:
# clip_preview overrides clip_playback, which overrides timeline.
CLIP_OVERRIDE_ORDER: Final[tuple[DmxLayerId, ...]] = (
    DmxLayerId.TIMELINE,
    DmxLayerId.CLIP_PLAYBACK,
    DmxLayerId.CLIP_PREVIEW,
)

TOPIC_MIXER_GRAND_MASTER: Final[str] = "mixer.grand_master_changed"
TOPIC_MIXER_INTERLOCK: Final[str] = "mixer.interlock_state_changed"
TOPIC_MIXER_BLACKOUT: Final[str] = "mixer.blackout"
TOPIC_MIXER_LIVE_SOURCES_STOPPED: Final[str] = "mixer.live_sources_stopped"
TOPIC_RECORDER_STATE: Final[str] = "recorder.state_changed"
TOPIC_RECORDER_CLIP_RECORDED: Final[str] = "recorder.clip_recorded"


def build_grand_master_lut(gain: float) -> bytes | None:
    """Return a 256-byte `bytes.translate` LUT matching `apply_grand_master_bytes`, or `None` when no-op."""
    if not math.isfinite(gain) or gain < 0.0 or gain >= 1.0:
        return None
    if gain == 0.0:
        return bytes(256)
    return bytes(max(0, min(255, math.floor(val * gain + 0.5))) for val in range(256))


def apply_grand_master_bytes(frame: bytes, gain: float) -> bytes:
    """Apply QLC+ Reduce Grand Master scaling: `floor(v * gain + 0.5)` clamped to `0..255`.

    Exact #44 parity: uses half-up rounding (e.g. `77 * 0.5 -> 39`), NOT banker's rounding.
    Non-finite, negative, or `>= 1.0` gains return `frame` unchanged.
    """
    if len(frame) != DMX_CHANNELS_PER_UNIVERSE:
        raise ValueError(f"Expected {DMX_CHANNELS_PER_UNIVERSE} DMX bytes, got {len(frame)}")
    lut = build_grand_master_lut(gain)
    if lut is None:
        return frame
    if gain == 0.0:
        return ZERO_UNIVERSE_BYTES
    return frame.translate(lut)


def _round_clamp_u8(val: float) -> int:
    rounded = round(val)
    if rounded <= 0:
        return 0
    if rounded >= 255:
        return 255
    return int(rounded)


@dataclass(slots=True)
class _RuleSlot:
    rule: SafetyInterlockRule
    state: InterlockState
    violations: int = 0
    last_values: list[float] = field(default_factory=list[float])
    has_last: bool = False
    warning_threshold: int = 1
    soft_limit_threshold: int = 3
    hard_stop_threshold: int = 6

    def __post_init__(self) -> None:
        if not self.last_values:
            self.last_values = [0.0] * self.rule.num_channels
        self.warning_threshold = max(1, int(self.rule.warning_threshold))
        self.soft_limit_threshold = max(self.warning_threshold, int(self.rule.soft_limit_threshold))
        self.hard_stop_threshold = max(self.soft_limit_threshold, int(self.rule.hard_stop_threshold))

    def reset(self, *, armed: bool) -> None:
        self.state = InterlockState.ARMED if armed else InterlockState.DISARMED
        self.violations = 0
        self.has_last = False


class SafetyInterlockProcessor:
    """Pure-Python 6-state hardware safety interlock with exact Golden Twin (#44) parity.

    Parity invariants verified against `safety_interlock.py:258` and `crates/wubaiji_dmx`:
    - Stepping `ARMED -> WARNING (1) -> SOFT_LIMIT (3)` escalates to `HARD_STOP` at
      `count >= hard_stop_threshold + 3` (`9` with default `hard_stop_threshold=6`).
    - Global `state` stays `ARMED` until `hard_stop_count / len(rules) >= blackout_device_ratio`
      (`0.5`), then latches directly to `BLACKOUT (5)` (all zeros) until explicit `reset()`.
    """

    def __init__(self) -> None:
        self._slots: list[_RuleSlot] = []
        self._by_universe: dict[int, list[int]] = {}
        self._global_state: InterlockState = InterlockState.DISARMED
        self._blackout_device_ratio: float = 0.5

    @property
    def state(self) -> InterlockState:
        return self._global_state

    def rule_count(self) -> int:
        return len(self._slots)

    def device_state(self, index: int) -> InterlockState | None:
        if 0 <= index < len(self._slots):
            return self._slots[index].state
        return None

    def max_device_state(self) -> InterlockState:
        highest = self._global_state
        for slot in self._slots:
            if slot.state > highest:
                highest = slot.state
        return highest

    def set_rules(self, rules: Sequence[SafetyInterlockRule]) -> None:
        armed = self._global_state >= InterlockState.ARMED
        slots: list[_RuleSlot] = []
        by_uni: dict[int, list[int]] = {}
        effective_ratio = 0.5
        saw_custom = False
        for idx, rule in enumerate(rules):
            if abs(rule.blackout_device_ratio - 0.5) > 1e-6:
                effective_ratio = (
                    min(effective_ratio, rule.blackout_device_ratio) if saw_custom else rule.blackout_device_ratio
                )
                saw_custom = True
            by_uni.setdefault(rule.universe, []).append(idx)
            slots.append(
                _RuleSlot(
                    rule=rule,
                    state=InterlockState.ARMED if armed else InterlockState.DISARMED,
                )
            )
        self._slots = slots
        self._by_universe = by_uni
        self._blackout_device_ratio = max(0.1, min(1.0, float(effective_ratio)))
        if self._global_state not in (InterlockState.DISARMED, InterlockState.BLACKOUT):
            self._global_state = InterlockState.ARMED

    def arm(self) -> None:
        if self._global_state == InterlockState.BLACKOUT:
            return
        self._global_state = InterlockState.ARMED
        for slot in self._slots:
            if slot.state == InterlockState.DISARMED:
                slot.state = InterlockState.ARMED

    def disarm(self) -> None:
        if self._global_state == InterlockState.BLACKOUT:
            return
        self._global_state = InterlockState.DISARMED
        for slot in self._slots:
            slot.reset(armed=False)

    def trigger_blackout(self) -> None:
        self._global_state = InterlockState.BLACKOUT

    def reset(self) -> None:
        if self._global_state == InterlockState.DISARMED:
            return
        self._global_state = InterlockState.ARMED
        for slot in self._slots:
            slot.reset(armed=True)

    @staticmethod
    def _slot_has_violation(slot: _RuleSlot, out: bytearray) -> bool:
        rule = slot.rule
        start = rule.start_channel
        for i in range(rule.num_channels):
            v = float(out[start + i])
            if v < rule.min_values[i] or v > rule.max_values[i]:
                return True
            if slot.has_last and abs(v - slot.last_values[i]) > rule.max_change_rate[i]:
                return True
        return False

    @staticmethod
    def _advance_slot_state(slot: _RuleSlot, has_violation: bool) -> None:
        if not has_violation:
            if slot.violations > 0:
                slot.violations -= 1
            elif slot.state in (InterlockState.WARNING, InterlockState.SOFT_LIMIT):
                slot.state = InterlockState.ARMED
            return
        slot.violations += 1
        cnt = slot.violations
        if slot.state in (InterlockState.ARMED, InterlockState.WARNING):
            if cnt >= slot.hard_stop_threshold:
                slot.state = InterlockState.HARD_STOP
            elif cnt >= slot.soft_limit_threshold:
                slot.state = InterlockState.SOFT_LIMIT
            elif slot.state == InterlockState.ARMED and cnt >= slot.warning_threshold:
                slot.state = InterlockState.WARNING
        elif slot.state == InterlockState.SOFT_LIMIT and cnt >= slot.hard_stop_threshold + 3:
            slot.state = InterlockState.HARD_STOP

    @staticmethod
    def _apply_slot_interlock(slot: _RuleSlot, out: bytearray) -> bool:
        rule = slot.rule
        start = rule.start_channel
        count_ch = rule.num_channels
        any_hard_stop = False
        if slot.state in (InterlockState.HARD_STOP, InterlockState.BLACKOUT):
            for i in range(count_ch):
                safe_v = rule.safe_default[i]
                slot.last_values[i] = safe_v
                out[start + i] = _round_clamp_u8(safe_v)
            any_hard_stop = True
        elif slot.state in (InterlockState.WARNING, InterlockState.SOFT_LIMIT):
            for i in range(count_ch):
                clamped = max(rule.min_values[i], min(rule.max_values[i], float(out[start + i])))
                slot.last_values[i] = clamped
                out[start + i] = _round_clamp_u8(clamped)
        else:
            for i in range(count_ch):
                slot.last_values[i] = float(out[start + i])
        slot.has_last = True
        return any_hard_stop

    def process(self, universe: int, frame: bytes) -> bytes:
        if len(frame) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError(f"Expected {DMX_CHANNELS_PER_UNIVERSE} bytes, got {len(frame)}")
        if self._global_state == InterlockState.DISARMED:
            return frame
        if self._global_state == InterlockState.BLACKOUT:
            return ZERO_UNIVERSE_BYTES

        indices = self._by_universe.get(universe)
        if not indices:
            return frame

        out = bytearray(frame)
        any_hard_stop = False

        for idx in indices:
            slot = self._slots[idx]
            if slot.state == InterlockState.DISARMED:
                continue
            has_violation = self._slot_has_violation(slot, out)
            self._advance_slot_state(slot, has_violation)
            if self._apply_slot_interlock(slot, out):
                any_hard_stop = True

        if any_hard_stop and self._slots:
            hs_count = sum(1 for slot in self._slots if slot.state >= InterlockState.HARD_STOP)
            if (hs_count / len(self._slots)) >= self._blackout_device_ratio:
                self._global_state = InterlockState.BLACKOUT
                return ZERO_UNIVERSE_BYTES

        return bytes(out)

    @classmethod
    def _preview_slot(cls, slot: _RuleSlot, out: bytearray) -> None:
        rule = slot.rule
        start = rule.start_channel
        if slot.state in (InterlockState.HARD_STOP, InterlockState.BLACKOUT):
            for i in range(rule.num_channels):
                out[start + i] = _round_clamp_u8(rule.safe_default[i])
            return
        should_clamp = slot.state in (InterlockState.WARNING, InterlockState.SOFT_LIMIT) or (
            slot.state == InterlockState.ARMED and slot.warning_threshold <= 1 and cls._slot_has_violation(slot, out)
        )
        if should_clamp:
            for i in range(rule.num_channels):
                clamped = max(rule.min_values[i], min(rule.max_values[i], float(out[start + i])))
                out[start + i] = _round_clamp_u8(clamped)

    def preview(self, universe: int, frame: bytes) -> bytes:
        """Read-only interlock preview without mutating violation counters, states, or `last_values`."""
        if len(frame) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError(f"Expected {DMX_CHANNELS_PER_UNIVERSE} bytes, got {len(frame)}")
        if self._global_state == InterlockState.DISARMED:
            return frame
        if self._global_state == InterlockState.BLACKOUT:
            return ZERO_UNIVERSE_BYTES
        indices = self._by_universe.get(universe)
        if not indices:
            return frame
        out = bytearray(frame)
        for idx in indices:
            slot = self._slots[idx]
            if slot.state != InterlockState.DISARMED:
                self._preview_slot(slot, out)
        return bytes(out)


@runtime_checkable
class IMixerBackend(Protocol):
    """Pluggable 15-layer mixer + interlock engine backend (pure Python or Rust `_wubaiji_core.dmx`)."""

    def set_idle_defaults(self, universe: int, values: bytes, mask: bytes) -> None: ...

    def set_xy_reference(self, universe: int, offsets: bytes, mask: bytes) -> None: ...

    def set_output_filter(self, universe: int, allow_mask: bytes | None) -> None: ...

    def set_grand_master(self, gain: float) -> None: ...

    def grand_master(self) -> float: ...

    def submit_layer(
        self,
        layer: DmxLayerId,
        universe: int,
        channels: bytes,
        active_mask: bytes,
        *,
        gain: float = 1.0,
        anchor: bytes | None = None,
    ) -> None: ...

    def notify_clip_takeover(self, universe: int, active_mask: bytes) -> None: ...

    def clear_layer(self, layer: DmxLayerId, universe: int | None = None) -> None: ...

    def release_all(self) -> None: ...

    def set_interlock_rules(self, rules: Sequence[SafetyInterlockRule]) -> None: ...

    def arm_interlock(self) -> None: ...

    def disarm_interlock(self) -> None: ...

    def trigger_blackout(self) -> None: ...

    def reset_interlock(self) -> None: ...

    def interlock_state(self) -> InterlockState: ...

    def mix_universe(self, universe: int) -> tuple[bytes, bytes]: ...

    def mix_dirty_batch(self, universes: Sequence[int] | None = None) -> list[tuple[int, bytes, bool]]: ...

    def virtual_snapshot(self, universe: int) -> bytes | None: ...

    def physical_snapshot(self, universe: int) -> bytes | None: ...

    def channel_owners(self, universe: int) -> list[list[DmxLayerId]]: ...

    def known_universes(self) -> tuple[int, ...]: ...


@dataclass(slots=True)
class _LayerEntry:
    channels: bytes
    active: tuple[bool, ...]
    any_active: bool
    gain: float
    anchor: bytes | None = None


class PurePythonMixerBackend:
    """Pure-Python 15-layer sparse DMX512 mixer matching `crates/wubaiji_dmx/src/mixer.rs`."""

    def __init__(self) -> None:
        self._layers: dict[DmxLayerId, dict[int, _LayerEntry]] = {lid: {} for lid in ALL_LAYER_ORDER}
        self._layer_gains: dict[DmxLayerId, float] = dict.fromkeys(ALL_LAYER_ORDER, 1.0)
        self._idle_defaults: dict[int, tuple[bytes, tuple[bool, ...]]] = {}
        self._xy_reference: dict[int, tuple[bytes, tuple[bool, ...]]] = {}
        self._output_filters: dict[int, tuple[bool, ...]] = {}
        self._ltp_clock: int = 0
        self._ltp_layer_time: dict[DmxLayerId, dict[int, list[int]]] = {lid: {} for lid in ALL_LAYER_ORDER}
        self._ltp_editor_time: dict[int, list[int]] = {}
        self._ltp_clip_time: dict[int, list[int]] = {}
        self._grand_master: float = DEFAULT_GRAND_MASTER_GAIN
        self._shape_gain: float = 1.0
        self._dirty_universes: set[int] = set()
        self._virtual_snapshots: dict[int, bytes] = {}
        self._physical_snapshots: dict[int, bytes] = {}
        self._last_sent_snapshots: dict[int, bytes] = {}
        self._interlock = SafetyInterlockProcessor()

    @property
    def interlock(self) -> SafetyInterlockProcessor:
        return self._interlock

    def known_universes(self) -> tuple[int, ...]:
        unis: set[int] = set()
        for layer_map in self._layers.values():
            unis.update(layer_map.keys())
        unis.update(self._idle_defaults.keys())
        unis.update(self._xy_reference.keys())
        unis.update(self._output_filters.keys())
        unis.update(self._virtual_snapshots.keys())
        unis.update(self._physical_snapshots.keys())
        return tuple(sorted(unis))

    def set_idle_defaults(self, universe: int, values: bytes, mask: bytes) -> None:
        if len(values) != DMX_CHANNELS_PER_UNIVERSE or len(mask) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError("Idle defaults values and mask must be 512 bytes each")
        flags = tuple(b != 0 for b in mask)
        if any(flags):
            self._idle_defaults[universe] = (values, flags)
        else:
            self._idle_defaults.pop(universe, None)
        self._dirty_universes.add(universe)

    def set_xy_reference(self, universe: int, offsets: bytes, mask: bytes) -> None:
        if len(offsets) != DMX_CHANNELS_PER_UNIVERSE or len(mask) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError("XY reference offsets and mask must be 512 bytes each")
        flags = tuple(b != 0 for b in mask)
        if any(flags):
            self._xy_reference[universe] = (offsets, flags)
        else:
            self._xy_reference.pop(universe, None)
        self._dirty_universes.add(universe)

    def set_output_filter(self, universe: int, allow_mask: bytes | None) -> None:
        if allow_mask is None:
            self._output_filters.pop(universe, None)
        else:
            if len(allow_mask) != DMX_CHANNELS_PER_UNIVERSE:
                raise ValueError("Output filter allow_mask must be 512 bytes")
            self._output_filters[universe] = tuple(b != 0 for b in allow_mask)
        self._dirty_universes.add(universe)

    def set_grand_master(self, gain: float) -> None:
        if not math.isfinite(gain):
            return
        clamped = max(0.0, min(1.0, float(gain)))
        if clamped == self._grand_master:
            return
        self._grand_master = clamped
        self._dirty_universes.update(self.known_universes())

    def grand_master(self) -> float:
        return self._grand_master

    def submit_layer(
        self,
        layer: DmxLayerId,
        universe: int,
        channels: bytes,
        active_mask: bytes,
        *,
        gain: float = 1.0,
        anchor: bytes | None = None,
    ) -> None:
        if len(channels) != DMX_CHANNELS_PER_UNIVERSE or len(active_mask) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError("channels and active_mask must be exactly 512 bytes")
        if anchor is not None and len(anchor) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError("anchor must be exactly 512 bytes")
        if not math.isfinite(gain) or gain < 0.0:
            raise ValueError(f"Layer gain must be finite and non-negative, got {gain}")

        spec = DMX_LAYER_SPECS[layer]
        max_gain = 4.0 if (spec.category == DmxLayerCategory.SHAPE and not spec.is_absolute_direct) else 1.0
        clamped_gain = min(max_gain, float(gain))
        flags = tuple(b != 0 for b in active_mask)
        any_active = any(flags)
        entry = _LayerEntry(
            channels=channels,
            active=flags,
            any_active=any_active,
            gain=clamped_gain,
            anchor=anchor,
        )

        if spec.category != DmxLayerCategory.CLIP and any_active:
            self._ltp_clock += 1
            tick = self._ltp_clock
            layer_t = self._ltp_layer_time[layer].setdefault(universe, [0] * DMX_CHANNELS_PER_UNIVERSE)
            editor_t = self._ltp_editor_time.setdefault(universe, [0] * DMX_CHANNELS_PER_UNIVERSE)
            for i, is_on in enumerate(flags):
                if is_on:
                    layer_t[i] = tick
                    editor_t[i] = tick

        self._layers[layer][universe] = entry
        self._dirty_universes.add(universe)

    def notify_clip_takeover(self, universe: int, active_mask: bytes) -> None:
        if len(active_mask) != DMX_CHANNELS_PER_UNIVERSE:
            raise ValueError("active_mask must be exactly 512 bytes")
        self._ltp_clock += 1
        tick = self._ltp_clock
        clip_t = self._ltp_clip_time.setdefault(universe, [0] * DMX_CHANNELS_PER_UNIVERSE)
        touched = False
        for i, flag in enumerate(active_mask):
            if flag:
                clip_t[i] = tick
                touched = True
        if touched:
            self._dirty_universes.add(universe)

    def clear_layer(self, layer: DmxLayerId, universe: int | None = None) -> None:
        if universe is None:
            affected = list(self._layers[layer].keys())
            self._layers[layer].clear()
        else:
            self._layers[layer].pop(universe, None)
            affected = [universe]

        spec = DMX_LAYER_SPECS[layer]
        for uni in affected:
            if spec.category != DmxLayerCategory.CLIP:
                self._ltp_layer_time[layer].pop(uni, None)
                self._rebuild_editor_ltp(uni)
            else:
                self._prune_clip_ltp(uni)
            self._dirty_universes.add(uni)

    def release_all(self) -> None:
        known = self.known_universes()
        for layer_map in self._layers.values():
            layer_map.clear()
        for t_map in self._ltp_layer_time.values():
            t_map.clear()
        self._ltp_editor_time.clear()
        self._ltp_clip_time.clear()
        self._dirty_universes.update(known)

    def set_interlock_rules(self, rules: Sequence[SafetyInterlockRule]) -> None:
        self._interlock.set_rules(rules)
        self._dirty_universes.update(self.known_universes())

    def arm_interlock(self) -> None:
        self._interlock.arm()
        self._dirty_universes.update(self.known_universes())

    def disarm_interlock(self) -> None:
        self._interlock.disarm()
        self._dirty_universes.update(self.known_universes())

    def trigger_blackout(self) -> None:
        self._interlock.trigger_blackout()
        self._dirty_universes.update(self.known_universes())

    def reset_interlock(self) -> None:
        self._interlock.reset()
        self._dirty_universes.update(self.known_universes())

    def interlock_state(self) -> InterlockState:
        return self._interlock.state

    def virtual_snapshot(self, universe: int) -> bytes | None:
        return self._virtual_snapshots.get(universe)

    def physical_snapshot(self, universe: int) -> bytes | None:
        return self._physical_snapshots.get(universe)

    def channel_owners(self, universe: int) -> list[list[DmxLayerId]]:
        owners: list[list[DmxLayerId]] = [[] for _ in range(DMX_CHANNELS_PER_UNIVERSE)]
        for lid in ALL_LAYER_ORDER:
            entry = self._layers[lid].get(universe)
            if entry is None or not entry.any_active:
                continue
            for i, is_on in enumerate(entry.active):
                if is_on:
                    owners[i].append(lid)
        return owners

    def _compute_base_stage(self, universe: int, n: int) -> tuple[list[float], list[bool], list[int]]:
        base_val = [0.0] * n
        base_active = [False] * n
        default_mask = [False] * n
        has_defaults = False

        idle = self._idle_defaults.get(universe)
        if idle is not None:
            idle_vals, idle_flags = idle
            has_defaults = True
            for i, is_on in enumerate(idle_flags):
                if is_on:
                    base_val[i] = float(idle_vals[i])
                    base_active[i] = True
                    default_mask[i] = True

        base_time = [-1] * n
        base_layer_active = [False] * n
        for lid in BASE_LAYER_ORDER:
            entry = self._layers[lid].get(universe)
            if entry is None or not entry.any_active:
                continue
            eff_gain = min(1.0, entry.gain * self._layer_gains[lid])
            lt = self._ltp_layer_time[lid].get(universe)
            for i, is_on in enumerate(entry.active):
                if not is_on:
                    continue
                val = float(entry.channels[i])
                base_val[i] = val if eff_gain >= 1.0 else val * eff_gain
                base_active[i] = True
                base_layer_active[i] = True
                t = lt[i] if lt is not None else 0
                if t > base_time[i]:
                    base_time[i] = t

        if has_defaults:
            self._suppress_overridden_defaults(universe, n, default_mask, base_layer_active, base_active)
        return base_val, base_active, base_time

    def _suppress_overridden_defaults(
        self,
        universe: int,
        n: int,
        default_mask: list[bool],
        base_layer_active: list[bool],
        base_active: list[bool],
    ) -> None:
        non_default = list(base_layer_active)
        for lid in (*SHAPE_LAYER_ORDER, *CLIP_OVERRIDE_ORDER):
            entry = self._layers[lid].get(universe)
            if entry is None or not entry.any_active:
                continue
            for i, is_on in enumerate(entry.active):
                if is_on:
                    non_default[i] = True
        for i in range(n):
            if default_mask[i] and non_default[i] and not base_layer_active[i]:
                base_active[i] = False

    def _compute_shape_stage(
        self,
        universe: int,
        n: int,
    ) -> tuple[list[float], list[float], list[bool], list[bool], list[float], list[int]]:
        shape_offset = [0.0] * n
        shape_raw = [0.0] * n
        shape_active = [False] * n
        n_layers_per_ch = [0] * n
        direct_absolute = [False] * n
        direct_abs_value = [0.0] * n
        direct_abs_time = [-1] * n
        audio_htp_active = [False] * n
        audio_htp_value = [0.0] * n
        audio_htp_time = [-1] * n
        any_audio_htp = False

        for lid in SHAPE_LAYER_ORDER:
            entry = self._layers[lid].get(universe)
            if entry is None or not entry.any_active:
                continue
            spec = DMX_LAYER_SPECS[lid]
            atten_gain = min(1.0, entry.gain * self._layer_gains[lid])
            rel_gain = entry.gain * self._layer_gains[lid] * self._shape_gain
            lt = self._ltp_layer_time[lid].get(universe)
            for i, is_on in enumerate(entry.active):
                if not is_on:
                    continue
                raw_v = float(entry.channels[i])
                shape_f = (raw_v if atten_gain >= 1.0 else raw_v * atten_gain) if spec.is_absolute_direct else raw_v
                if spec.is_absolute_direct:
                    t = lt[i] if lt is not None else 0
                    if spec.is_audio_htp:
                        any_audio_htp = True
                        audio_htp_active[i] = True
                        if shape_f >= audio_htp_value[i]:
                            audio_htp_value[i] = shape_f
                            if t > audio_htp_time[i]:
                                audio_htp_time[i] = t
                    else:
                        direct_absolute[i] = True
                        if t >= direct_abs_time[i]:
                            direct_abs_time[i] = t
                            direct_abs_value[i] = shape_f
                else:
                    anchor_v = float(entry.anchor[i]) if entry.anchor is not None else float(MOTOR_CENTER_HOME)
                    shape_offset[i] += (shape_f - anchor_v) * rel_gain
                n_layers_per_ch[i] += 1
                shape_active[i] = True
                if shape_f > shape_raw[i]:
                    shape_raw[i] = shape_f

        if any_audio_htp:
            for i in range(n):
                if not audio_htp_active[i]:
                    continue
                direct_absolute[i] = True
                if audio_htp_time[i] >= direct_abs_time[i]:
                    direct_abs_time[i] = audio_htp_time[i]
                    direct_abs_value[i] = audio_htp_value[i]
                if audio_htp_value[i] > shape_raw[i]:
                    shape_raw[i] = audio_htp_value[i]

        for i in range(n):
            if n_layers_per_ch[i] > 1:
                shape_offset[i] /= float(n_layers_per_ch[i])

        return shape_offset, shape_raw, shape_active, direct_absolute, direct_abs_value, direct_abs_time

    def _apply_clip_overrides(
        self,
        universe: int,
        n: int,
        out: list[float],
        linker_active: tuple[bool, ...] | None,
    ) -> list[bool]:
        editor_t = self._ltp_editor_time.get(universe)
        clip_t = self._ltp_clip_time.get(universe)
        clip_win = [False] * n
        for lid in CLIP_OVERRIDE_ORDER:
            entry = self._layers[lid].get(universe)
            if entry is None or not entry.any_active:
                continue
            for i, is_on in enumerate(entry.active):
                if not is_on or (linker_active is not None and linker_active[i]):
                    continue
                allowed = True if (editor_t is None or clip_t is None) else (clip_t[i] >= editor_t[i])
                if allowed:
                    out[i] = float(entry.channels[i])
                    clip_win[i] = True
        return clip_win

    def _compute_virtual(self, universe: int) -> tuple[bytes, list[bool]]:
        n = DMX_CHANNELS_PER_UNIVERSE
        base_val, base_active, base_time = self._compute_base_stage(universe, n)

        linker_entry = self._layers[DmxLayerId.LINKER].get(universe)
        linker_active = linker_entry.active if (linker_entry is not None and linker_entry.any_active) else None

        shape_offset, shape_raw, shape_active, direct_absolute, direct_abs_value, direct_abs_time = (
            self._compute_shape_stage(universe, n)
        )

        # Stage 3: Combine BASE + SHAPE
        out = [0.0] * n
        for i in range(n):
            ba = base_active[i]
            sa = shape_active[i]
            if ba and not sa:
                out[i] = base_val[i]
            elif not ba and sa:
                out[i] = direct_abs_value[i] + shape_offset[i] if direct_absolute[i] else shape_raw[i]
            elif ba and sa:
                if linker_active is not None and linker_active[i]:
                    out[i] = base_val[i]
                elif direct_absolute[i] and direct_abs_time[i] >= base_time[i]:
                    out[i] = direct_abs_value[i] + shape_offset[i]
                else:
                    out[i] = base_val[i] + shape_offset[i]

        clip_win = self._apply_clip_overrides(universe, n, out, linker_active)

        quantized = bytearray(n)
        for i, val in enumerate(out):
            iv = int(val)
            quantized[i] = 0 if iv < 0 else (255 if iv > 255 else iv)
        return bytes(quantized), clip_win

    def _apply_physical_pipeline(
        self,
        universe: int,
        virtual_frame: bytes,
        clip_win: list[bool],
        *,
        mutate_interlock: bool = True,
    ) -> bytes:
        frame = virtual_frame
        xy = self._xy_reference.get(universe)
        if xy is not None:
            offsets, mask = xy
            buf = bytearray(frame)
            for i, is_on in enumerate(mask):
                if is_on and not clip_win[i]:
                    signed_delta = offsets[i] - 256 if offsets[i] >= 128 else offsets[i]
                    v = buf[i] + signed_delta
                    buf[i] = 0 if v < 0 else (255 if v > 255 else v)
            frame = bytes(buf)

        # Strict pipeline order: Grand Master -> SafetyInterlock -> Output Channel Filter
        frame = apply_grand_master_bytes(frame, self._grand_master)
        frame = (
            self._interlock.process(universe, frame) if mutate_interlock else self._interlock.preview(universe, frame)
        )
        allow = self._output_filters.get(universe)
        if allow is not None:
            buf = bytearray(frame)
            for i, allowed in enumerate(allow):
                if not allowed:
                    buf[i] = 0
            frame = bytes(buf)
        return frame

    def _mix_one(self, universe: int, *, mutate_interlock: bool) -> tuple[bytes, bytes]:
        virtual_frame, clip_win = self._compute_virtual(universe)
        physical = self._apply_physical_pipeline(
            universe,
            virtual_frame,
            clip_win,
            mutate_interlock=mutate_interlock,
        )
        self._virtual_snapshots[universe] = virtual_frame
        self._physical_snapshots[universe] = physical
        return virtual_frame, physical

    def mix_universe(self, universe: int) -> tuple[bytes, bytes]:
        return self._mix_one(universe, mutate_interlock=False)

    def mix_dirty_batch(self, universes: Sequence[int] | None = None) -> list[tuple[int, bytes, bool]]:
        prev_state = self._interlock.state
        targets = sorted({int(u) for u in universes}) if universes is not None else sorted(self._dirty_universes)
        self._dirty_universes.difference_update(targets)

        results: list[tuple[int, bytes, bool]] = []
        idx_by_uni: dict[int, int] = {}
        for uni in targets:
            _virtual, physical = self._mix_one(uni, mutate_interlock=True)
            changed = self._last_sent_snapshots.get(uni) != physical
            if changed:
                self._last_sent_snapshots[uni] = physical
            idx_by_uni[uni] = len(results)
            results.append((uni, physical, changed))

        if self._interlock.state == InterlockState.BLACKOUT and prev_state != InterlockState.BLACKOUT:
            for uni in self.known_universes():
                self._dirty_universes.discard(uni)
                _virtual, physical = self._mix_one(uni, mutate_interlock=True)
                changed = self._last_sent_snapshots.get(uni) != physical
                if changed:
                    self._last_sent_snapshots[uni] = physical
                existing_idx = idx_by_uni.get(uni)
                if existing_idx is not None:
                    prev_changed = results[existing_idx][2]
                    results[existing_idx] = (uni, physical, prev_changed or changed)
                else:
                    idx_by_uni[uni] = len(results)
                    results.append((uni, physical, changed))
            results.sort(key=lambda item: item[0])
        return results

    def _rebuild_editor_ltp(self, universe: int) -> None:
        combined = [0] * DMX_CHANNELS_PER_UNIVERSE
        any_ts = False
        for lid in (*BASE_LAYER_ORDER, *SHAPE_LAYER_ORDER):
            lt = self._ltp_layer_time[lid].get(universe)
            if lt is None:
                continue
            for i, ts in enumerate(lt):
                if ts > combined[i]:
                    combined[i] = ts
                    any_ts = True
        if any_ts:
            self._ltp_editor_time[universe] = combined
        else:
            self._ltp_editor_time.pop(universe, None)

    def _prune_clip_ltp(self, universe: int) -> None:
        clip_t = self._ltp_clip_time.get(universe)
        if clip_t is None:
            return
        remaining = [False] * DMX_CHANNELS_PER_UNIVERSE
        for lid in CLIP_OVERRIDE_ORDER:
            entry = self._layers[lid].get(universe)
            if entry is not None and entry.any_active:
                for i, is_on in enumerate(entry.active):
                    if is_on:
                        remaining[i] = True
        any_kept = False
        for i, keep in enumerate(remaining):
            if not keep:
                clip_t[i] = 0
            elif clip_t[i] > 0:
                any_kept = True
        if not any_kept:
            self._ltp_clip_time.pop(universe, None)


class LiveMixerService:
    """Application-layer `ILiveMixerService` orchestrating 15 layers, GM, SafetyInterlock & hardware flush."""

    def __init__(
        self,
        *,
        transport: IDmxTransport | None = None,
        event_bus: IEventBus | None = None,
        clock: IClock | None = None,
        backend: IMixerBackend | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._transport = transport
        self._event_bus = event_bus
        self._clock = clock
        self._backend: IMixerBackend = backend if backend is not None else PurePythonMixerBackend()
        self._revisions: dict[int, int] = {}
        self._live_sources: dict[str, Callable[[], None]] = {}

    def _now_us(self) -> int:
        return self._clock.monotonic_us() if self._clock is not None else 0

    def _bump_rev(self, universe: int) -> int:
        rev = self._revisions.get(universe, 0) + 1
        self._revisions[universe] = rev
        return rev

    def submit_layer(self, request: DmxMixRequest) -> None:
        with self._lock:
            self._backend.submit_layer(
                request.layer,
                request.universe,
                request.channels,
                request.active_mask,
                gain=request.gain,
                anchor=request.anchor,
            )

    def notify_clip_takeover(self, universe: int, active_mask: bytes) -> None:
        """Record one-shot clip LTP takeover timestamp without refreshing every playback tick."""
        with self._lock:
            self._backend.notify_clip_takeover(universe, active_mask)

    def clear_layer(self, layer: DmxLayerId, universe: int | None = None) -> None:
        with self._lock:
            self._backend.clear_layer(layer, universe)

    def release_all(self) -> None:
        with self._lock:
            self._backend.release_all()

    def set_idle_defaults(self, universe: int, values: bytes, mask: bytes) -> None:
        with self._lock:
            self._backend.set_idle_defaults(universe, values, mask)

    def set_xy_reference(self, universe: int, offsets: bytes, mask: bytes) -> None:
        with self._lock:
            self._backend.set_xy_reference(universe, offsets, mask)

    def set_output_filter(self, universe: int, rule: ChannelFilterRule | None) -> None:
        with self._lock:
            if rule is None or rule.is_empty():
                self._backend.set_output_filter(universe, None)
            else:
                mask = bytearray(DMX_CHANNELS_PER_UNIVERSE)
                for ch in rule.channels:
                    mask[ch - 1] = 1
                self._backend.set_output_filter(universe, bytes(mask))

    def set_grand_master(self, gain: float) -> None:
        with self._lock:
            before = self._backend.grand_master()
            self._backend.set_grand_master(gain)
            after = self._backend.grand_master()
        if after != before and self._event_bus is not None:
            self._event_bus.publish(TOPIC_MIXER_GRAND_MASTER, after)

    def grand_master(self) -> float:
        with self._lock:
            return self._backend.grand_master()

    def set_interlock_rules(self, rules: Sequence[SafetyInterlockRule]) -> None:
        with self._lock:
            self._backend.set_interlock_rules(rules)

    def arm_interlock(self) -> None:
        with self._lock:
            prev = self._backend.interlock_state()
            self._backend.arm_interlock()
            now = self._backend.interlock_state()
        if now != prev and self._event_bus is not None:
            self._event_bus.publish(TOPIC_MIXER_INTERLOCK, now)

    def disarm_interlock(self) -> None:
        with self._lock:
            prev = self._backend.interlock_state()
            self._backend.disarm_interlock()
            now = self._backend.interlock_state()
        if now != prev and self._event_bus is not None:
            self._event_bus.publish(TOPIC_MIXER_INTERLOCK, now)

    def trigger_blackout(self, reason: str = "") -> None:
        with self._lock:
            self._backend.trigger_blackout()
            state_now = self._backend.interlock_state()
        self.flush_to_hardware()
        if self._event_bus is not None:
            self._event_bus.publish(TOPIC_MIXER_INTERLOCK, state_now)
            self._event_bus.publish(TOPIC_MIXER_BLACKOUT, {"reason": reason, "state": state_now})

    def reset_interlock(self) -> None:
        with self._lock:
            prev = self._backend.interlock_state()
            self._backend.reset_interlock()
            now = self._backend.interlock_state()
        if now != prev and self._event_bus is not None:
            self._event_bus.publish(TOPIC_MIXER_INTERLOCK, now)

    @property
    def interlock_state(self) -> InterlockState:
        with self._lock:
            return self._backend.interlock_state()

    def mix_universe(self, universe: int) -> DmxUniverseFrame:
        """Compute virtual pre-GM mixed 512B frame without transmitting to hardware."""
        with self._lock:
            virtual_bytes, _physical = self._backend.mix_universe(universe)
            rev = self._revisions.get(universe, 0)
            ts = self._now_us()
        return DmxUniverseFrame(
            universe=universe,
            channels=virtual_bytes,
            revision=rev,
            timestamp_us=ts,
        )

    def flush_to_hardware(self, universes: Sequence[int] | None = None) -> int:
        """Mix dirty (or specified) universes through GM -> SafetyInterlock -> OutputFilter and transmit."""
        with self._lock:
            prev_state = self._backend.interlock_state()
            batch = self._backend.mix_dirty_batch(universes)
            next_state = self._backend.interlock_state()
            ts = self._now_us()
            frames_to_send: list[DmxUniverseFrame] = []
            for uni, physical, changed in batch:
                if changed or universes is not None:
                    rev = self._bump_rev(uni)
                    frames_to_send.append(
                        DmxUniverseFrame(
                            universe=uni,
                            channels=physical,
                            revision=rev,
                            timestamp_us=ts,
                        )
                    )
            transport = self._transport

        if next_state != prev_state and self._event_bus is not None:
            self._event_bus.publish(TOPIC_MIXER_INTERLOCK, next_state)

        if not frames_to_send or transport is None:
            return 0
        return transport.send_batch(frames_to_send)

    def snapshot_universe(self, universe: int) -> DmxUniverseFrame | None:
        """Return latest pre-GM virtual monitoring snapshot for `universe`."""
        with self._lock:
            snap = self._backend.virtual_snapshot(universe)
            if snap is None:
                return None
            return DmxUniverseFrame(
                universe=universe,
                channels=snap,
                revision=self._revisions.get(universe, 0),
                timestamp_us=self._now_us(),
            )

    def physical_snapshot(self, universe: int) -> DmxUniverseFrame | None:
        """Return latest post-GM/post-interlock/post-filter physical output snapshot."""
        with self._lock:
            snap = self._backend.physical_snapshot(universe)
            if snap is None:
                return None
            return DmxUniverseFrame(
                universe=universe,
                channels=snap,
                revision=self._revisions.get(universe, 0),
                timestamp_us=self._now_us(),
            )

    def channel_owners(self, universe: int) -> list[list[DmxLayerId]]:
        with self._lock:
            return self._backend.channel_owners(universe)

    def register_live_source(self, source_id: str, stop_callback: Callable[[], None]) -> UnsubscribeFn:
        """Register a live DMX generator's clean stop hook (replaces MainWindow private pokes)."""
        sid = str(source_id).strip()
        if not sid:
            raise ValueError("Live source_id must be non-empty")
        with self._lock:
            self._live_sources[sid] = stop_callback

        def _unregister() -> None:
            with self._lock:
                if self._live_sources.get(sid) is stop_callback:
                    del self._live_sources[sid]

        return _unregister

    def stop_all_live_sources(
        self,
        *,
        clear_shape_layers: bool = True,
        clear_base_layers: bool = False,
        flush: bool = True,
    ) -> tuple[str, ...]:
        """Unified replacement for legacy `MainWindow._pause_live_effect_outputs()`.

        Cleanly halts every registered live generator (effects, matrix, route animator,
        audio bridge, spatial runner, etc.), clears live layers, and flushes hardware.
        """
        with self._lock:
            callbacks = list(self._live_sources.items())

        stopped: list[str] = []
        for sid, stop_fn in callbacks:
            try:
                stop_fn()
                stopped.append(sid)
            except Exception:
                logger.exception("Error stopping live source %r", sid)

        with self._lock:
            if clear_shape_layers:
                for lid in SHAPE_LAYER_ORDER:
                    self._backend.clear_layer(lid, None)
            if clear_base_layers:
                for lid in BASE_LAYER_ORDER:
                    self._backend.clear_layer(lid, None)

        if flush:
            self.flush_to_hardware()

        result = tuple(stopped)
        if self._event_bus is not None:
            self._event_bus.publish(TOPIC_MIXER_LIVE_SOURCES_STOPPED, result)
        return result


class RecordEngine:
    """Clean headless 40Hz live DMX recorder capturing `LiveMixerService` frames into an immutable `Clip`.

    Zero Qt timers, zero private attribute mutations on mixer or UI widgets.
    """

    def __init__(
        self,
        mixer: LiveMixerService,
        *,
        clock: IClock | None = None,
        event_bus: IEventBus | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._mixer = mixer
        self._clock = clock
        self._event_bus = event_bus
        self._state: RecordState = RecordState.IDLE
        self._universes: tuple[int, ...] = (1,)
        self._sample_rate_hz: float = 40.0
        self._track_id: str = ""
        self._label: str = "Recorded Clip"
        self._source: str = "virtual"  # virtual | physical
        self._start_mono_s: float = 0.0
        self._pause_started_s: float = 0.0
        self._paused_total_s: float = 0.0
        self._last_sample_t: float | None = None
        self._frames: list[DmxFrame] = []
        self._active_channels: dict[int, set[int]] = {}
        self._baseline_by_universe: dict[int, bytes] = {}

    @property
    def state(self) -> RecordState:
        with self._lock:
            return self._state

    @property
    def recorded_frame_count(self) -> int:
        with self._lock:
            return len(self._frames)

    def _now_s(self) -> float:
        return self._clock.monotonic_s() if self._clock is not None else 0.0

    def _publish_state(self, state: RecordState) -> None:
        if self._event_bus is not None:
            self._event_bus.publish(TOPIC_RECORDER_STATE, state)

    def start(
        self,
        universes: Sequence[int] = (1,),
        *,
        sample_rate_hz: float = 40.0,
        track_id: str = "",
        label: str = "Recorded Clip",
        source: str = "virtual",
    ) -> None:
        if sample_rate_hz <= 0.0 or not math.isfinite(sample_rate_hz):
            raise ValueError(f"sample_rate_hz must be positive finite, got {sample_rate_hz}")
        if source not in ("virtual", "physical"):
            raise ValueError(f"source must be 'virtual' or 'physical', got {source!r}")
        uni_tuple = tuple(sorted({int(u) for u in universes if int(u) >= 1})) or (1,)
        with self._lock:
            self._universes = uni_tuple
            self._sample_rate_hz = float(sample_rate_hz)
            self._track_id = str(track_id)
            self._label = str(label or "Recorded Clip")
            self._source = source
            self._start_mono_s = self._now_s()
            self._pause_started_s = 0.0
            self._paused_total_s = 0.0
            self._last_sample_t = None
            self._frames = []
            self._active_channels = {u: set() for u in uni_tuple}
            self._baseline_by_universe = {}
            self._state = RecordState.RECORDING
        self._publish_state(RecordState.RECORDING)

    def pause(self) -> None:
        with self._lock:
            if self._state != RecordState.RECORDING:
                return
            self._pause_started_s = self._now_s()
            self._state = RecordState.PAUSED
        self._publish_state(RecordState.PAUSED)

    def resume(self) -> None:
        with self._lock:
            if self._state != RecordState.PAUSED:
                return
            self._paused_total_s += max(0.0, self._now_s() - self._pause_started_s)
            self._pause_started_s = 0.0
            self._state = RecordState.RECORDING
        self._publish_state(RecordState.RECORDING)

    def capture_sample(self, timestamp_s: float | None = None, *, force: bool = False) -> tuple[DmxFrame, ...]:
        """Capture one 40Hz sample across configured universes from `LiveMixerService`."""
        with self._lock:
            if self._state != RecordState.RECORDING:
                return ()
            if timestamp_s is None:
                rel_t = max(0.0, self._now_s() - self._start_mono_s - self._paused_total_s)
            else:
                rel_t = max(0.0, float(timestamp_s))
            min_step = 1.0 / self._sample_rate_hz
            if not force and self._last_sample_t is not None and (rel_t - self._last_sample_t) < (min_step * 0.5):
                return ()

            captured: list[DmxFrame] = []
            for uni in self._universes:
                self._mixer.mix_universe(uni)
                snap = (
                    self._mixer.physical_snapshot(uni)
                    if self._source == "physical"
                    else self._mixer.snapshot_universe(uni)
                )
                data = snap.channels if snap is not None else ZERO_UNIVERSE_BYTES
                frame = DmxFrame(universe=uni, timestamp=rel_t, data=data)
                self._frames.append(frame)
                captured.append(frame)

                owners = self._mixer.channel_owners(uni)
                active_set = self._active_channels.setdefault(uni, set())
                baseline = self._baseline_by_universe.get(uni)
                if baseline is None:
                    self._baseline_by_universe[uni] = data
                    for ch_idx, ch_owners in enumerate(owners):
                        if ch_owners or data[ch_idx] != 0:
                            active_set.add(ch_idx + 1)
                else:
                    for ch_idx in range(DMX_CHANNELS_PER_UNIVERSE):
                        if owners[ch_idx] or data[ch_idx] != baseline[ch_idx]:
                            active_set.add(ch_idx + 1)

            self._last_sample_t = rel_t
            return tuple(captured)

    def stop(self, *, start_time_s: float = 0.0, clip_id: str = "") -> Clip:
        """Stop recording and materialize an immutable `Clip` with recorded frames & active channel masks."""
        with self._lock:
            if self._state == RecordState.IDLE:
                raise RuntimeError("RecordEngine is not active")
            frames = tuple(self._frames)
            universes = self._universes
            active_by_uni = {uni: tuple(sorted(chs)) for uni, chs in self._active_channels.items() if chs}
            duration = frames[-1].timestamp if frames else 0.0
            track_id = self._track_id
            label = self._label
            rec_physical = self._source == "physical"
            self._frames = []
            self._active_channels = {}
            self._baseline_by_universe = {}
            self._last_sample_t = None
            self._state = RecordState.IDLE

        clip = Clip(
            id=clip_id or f"rec_{uuid.uuid4().hex[:12]}",
            track_id=track_id,
            frames=frames,
            clip_universes=universes,
            active_channels_by_universe=active_by_uni,
            timing=ClipTiming(
                start_time=max(0.0, float(start_time_s)),
                duration=duration,
                source_duration=duration,
            ),
            metadata=ClipMetadata(
                label=label,
                record_output_source_enabled=rec_physical,
            ),
        )
        self._publish_state(RecordState.IDLE)
        if self._event_bus is not None:
            self._event_bus.publish(TOPIC_RECORDER_CLIP_RECORDED, clip)
        return clip

    def cancel(self) -> None:
        with self._lock:
            if self._state == RecordState.IDLE:
                return
            self._frames = []
            self._active_channels = {}
            self._baseline_by_universe = {}
            self._last_sample_t = None
            self._state = RecordState.IDLE
        self._publish_state(RecordState.IDLE)


__all__ = [
    "CLIP_OVERRIDE_ORDER",
    "TOPIC_MIXER_BLACKOUT",
    "TOPIC_MIXER_GRAND_MASTER",
    "TOPIC_MIXER_INTERLOCK",
    "TOPIC_MIXER_LIVE_SOURCES_STOPPED",
    "TOPIC_RECORDER_CLIP_RECORDED",
    "TOPIC_RECORDER_STATE",
    "IMixerBackend",
    "LiveMixerService",
    "PurePythonMixerBackend",
    "RecordEngine",
    "SafetyInterlockProcessor",
    "apply_grand_master_bytes",
    "build_grand_master_lut",
]
