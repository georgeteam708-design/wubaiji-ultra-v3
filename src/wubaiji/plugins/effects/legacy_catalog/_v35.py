"""Legacy v35 advanced motor choreography preset implementations (42 live presets, zero Qt)."""

from __future__ import annotations

import math
from typing import Any

from wubaiji.plugins.effects.legacy_catalog._base import EffectFrame, EffectPreset, LegacyComputeFn
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    clamp_r as _clamp_r,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    pulse_raw as _pulse_raw,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    sine_raw as _sine_raw,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    wave_bipolar as _wave,
)
from wubaiji.plugins.effects.legacy_catalog._v22_v35_meta import LEGACY_218_PRESETS


def _deg2dmx(deg: float, center: float = 128.0) -> int:
    return _clamp_r(center + deg * 255.0 / 360.0)


def _make_cross_group(
    fixed_group: int | None,
    *,
    def_gphase: float = 0.0,
    per_fixture_drift: bool = False,
    global_drift: bool = False,
) -> LegacyComputeFn:
    def _fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        del fdefs, fps
        speed = float(params.get("speed", 1.0))
        amp = float(params.get("amplitude", 60.0))
        center = float(params.get("center", 128.0))
        gphase = float(params.get("group_phase_diff", def_gphase))
        group_sz = max(1, int(params.get("group_size", 2))) if fixed_group is None else fixed_group
        wtype = str(params.get("wave", "正弦"))
        ch = str(params.get("ch", "motor_x"))
        drift_s = float(params.get("drift_speed", 0.2 if global_drift else 0.0))
        drift_amp = float(params.get("drift_amp", 40.0 if global_drift else 0.0))
        drift_dir = float(params.get("drift_dir", 1.0))
        n = len(sorted_fx)
        drift = _sine_raw(t * drift_s * drift_dir) * drift_amp
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            group_idx = seq_i // group_sz
            direction = 1.0 if group_idx % 2 == 0 else -1.0
            raw = _wave(wtype, t * speed + group_idx * gphase) * direction
            d_off = drift * (seq_i / max(1, n - 1) - 0.5) if per_fixture_drift else (drift if global_drift else 0.0)
            ef.values[orig_i][ch] = _clamp_r(center + amp * raw + d_off)

    return _fn


def _cross44_xy(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    amp_x, amp_y = float(params.get("amp_x", 60.0)), float(params.get("amp_y", 30.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    gphase = float(params.get("group_phase_diff", 0.0))
    xy_phase = float(params.get("xy_phase_diff", 0.25))
    wtype = str(params.get("wave", "正弦"))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        group_idx = seq_i // 4
        direction = 1.0 if group_idx % 2 == 0 else -1.0
        phase = t * speed + group_idx * gphase
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp_r(cx + amp_x * _wave(wtype, phase) * direction)
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp_r(cy + amp_y * _wave(wtype, phase + xy_phase) * direction)


def _cross22_xy_open(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    amp_x, amp_y = float(params.get("amp_x", 60.0)), float(params.get("amp_y", 30.0))
    cx = float(params.get("center_x", 128.0))
    gphase = float(params.get("group_phase_diff", 0.0))
    xy_phase = float(params.get("xy_phase_diff", 0.25))
    wtype = str(params.get("wave", "正弦"))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    mid = (len(sorted_fx) - 1) / 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        group_idx = seq_i // 2
        direction = 1.0 if group_idx % 2 == 0 else -1.0
        if en_x:
            raw_x = _wave(wtype, t * speed + group_idx * gphase) * direction
            ef.values[orig_i]["motor_x"] = _clamp_r(cx + amp_x * raw_x * 127.0 / 90.0)
        if en_y:
            dist = (seq_i - mid) / max(1.0, mid)
            open_y = _wave(wtype, t * speed + xy_phase)
            ef.values[orig_i]["motor_y"] = _deg2dmx(dist * amp_y * 0.5 * open_y)


def _fan_position(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    fans = max(1, int(params.get("fans", 3)))
    fan_angle = float(params.get("fan_angle", 60.0))
    phase_diff = float(params.get("phase_diff", 0.33))
    global_off = float(params.get("global_offset", 0.0))
    drift_s = float(params.get("drift_speed", 0.0))
    drift_dir = float(params.get("drift_dir", 1.0))
    drift_amp = float(params.get("drift_amp", 0.0))
    ch = str(params.get("ch", "motor_x"))
    n = len(sorted_fx)
    if n == 0:
        return
    drift = _sine_raw(t * drift_s * drift_dir) * drift_amp + global_off
    fan_size = max(1, n // fans)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        fan_idx = min(fans - 1, seq_i // fan_size)
        local_i = seq_i - fan_idx * fan_size
        local_n = min(fan_size, n - fan_idx * fan_size)
        local_ratio = (local_i / max(1, local_n - 1)) * 2.0 - 1.0
        fan_center = fan_idx * phase_diff * fan_angle - (fans - 1) * phase_diff * fan_angle * 0.5
        ef.values[orig_i][ch] = _deg2dmx(local_ratio * fan_angle * 0.5 + fan_center + drift)


def _fan_wave_open(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    fans = max(2, int(params.get("fans", 4)))
    speed = float(params.get("speed", 0.5))
    fan_angle = float(params.get("fan_angle", 60.0))
    wtype = str(params.get("wave", "正弦"))
    ch = str(params.get("ch", "motor_x"))
    drift = _sine_raw(t * float(params.get("drift_speed", 0.0))) * float(params.get("drift_amp", 0.0))
    n = len(sorted_fx)
    if n == 0:
        return
    fan_size = max(1, n // fans)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        fan_idx = min(fans - 1, seq_i // fan_size)
        local_n = min(fan_size, n - fan_idx * fan_size)
        local_ratio = ((seq_i - fan_idx * fan_size) / max(1, local_n - 1)) * 2.0 - 1.0
        open_amt = _wave(wtype, t * speed + fan_idx / fans)
        ef.values[orig_i][ch] = _deg2dmx(local_ratio * fan_angle * 0.5 * open_amt + drift)


def _fan_global_swing(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    fans = max(1, int(params.get("fans", 2)))
    swing_speed = float(params.get("swing_speed", 0.3))
    swing_amp = float(params.get("swing_amp", 30.0))
    fan_angle = float(params.get("fan_angle", 60.0))
    fan_phase = float(params.get("fan_phase_diff", 0.0))
    wtype = str(params.get("wave", "正弦"))
    ch = str(params.get("ch", "motor_x"))
    n = len(sorted_fx)
    if n == 0:
        return
    fan_size = max(1, n // fans)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        fan_idx = min(fans - 1, seq_i // fan_size)
        local_n = min(fan_size, n - fan_idx * fan_size)
        local_ratio = ((seq_i - fan_idx * fan_size) / max(1, local_n - 1)) * 2.0 - 1.0
        swing = _wave(wtype, t * swing_speed + fan_idx * fan_phase) * swing_amp
        ef.values[orig_i][ch] = _deg2dmx(local_ratio * fan_angle * 0.5 + swing)


def _fan_drift(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    fans = max(1, int(params.get("fans", 2)))
    open_speed = float(params.get("open_speed", 0.5))
    fan_angle = float(params.get("fan_angle", 60.0))
    fan_phase = float(params.get("fan_phase_diff", 0.0))
    drift = _sine_raw(t * float(params.get("drift_speed", 0.2)) * float(params.get("drift_dir", 1.0))) * float(
        params.get("drift_amp", 40.0)
    )
    wtype = str(params.get("wave", "正弦"))
    ch = str(params.get("ch", "motor_x"))
    n = len(sorted_fx)
    if n == 0:
        return
    fan_size = max(1, n // fans)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        fan_idx = min(fans - 1, seq_i // fan_size)
        local_n = min(fan_size, n - fan_idx * fan_size)
        local_ratio = ((seq_i - fan_idx * fan_size) / max(1, local_n - 1)) * 2.0 - 1.0
        open_amt = _wave(wtype, t * open_speed + fan_idx * fan_phase)
        ef.values[orig_i][ch] = _deg2dmx(local_ratio * fan_angle * 0.5 * open_amt + drift)


def _fan_breath(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    fans = max(1, int(params.get("fans", 3)))
    speed = float(params.get("speed", 0.4))
    fan_angle = float(params.get("fan_angle", 80.0))
    fan_phase = float(params.get("fan_phase_diff", 0.33))
    center_off = float(params.get("center_offset", 0.0))
    wtype = str(params.get("wave", "正弦"))
    ch = str(params.get("ch", "motor_x"))
    drift = _sine_raw(t * float(params.get("drift_speed", 0.0))) * float(params.get("drift_amp", 0.0))
    n = len(sorted_fx)
    if n == 0:
        return
    fan_size = max(1, n // fans)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        fan_idx = min(fans - 1, seq_i // fan_size)
        local_n = min(fan_size, n - fan_idx * fan_size)
        local_ratio = ((seq_i - fan_idx * fan_size) / max(1, local_n - 1)) * 2.0 - 1.0
        open_amt = (_wave(wtype, t * speed + fan_idx * fan_phase) + 1.0) * 0.5
        ef.values[orig_i][ch] = _deg2dmx(local_ratio * fan_angle * 0.5 * open_amt + center_off + drift)


def _fan_pulse_open(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    fans = max(1, int(params.get("fans", 3)))
    speed = float(params.get("speed", 2.0))
    fan_angle = float(params.get("fan_angle", 60.0))
    pulse_width = float(params.get("pulse_width", 0.3))
    fan_phase = float(params.get("fan_phase_diff", 0.33))
    ch = str(params.get("ch", "motor_x"))
    n = len(sorted_fx)
    if n == 0:
        return
    fan_size = max(1, n // fans)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        fan_idx = min(fans - 1, seq_i // fan_size)
        local_n = min(fan_size, n - fan_idx * fan_size)
        local_ratio = ((seq_i - fan_idx * fan_size) / max(1, local_n - 1)) * 2.0 - 1.0
        open_amt = _pulse_raw(t * speed + fan_idx * fan_phase, pulse_width)
        ef.values[orig_i][ch] = _deg2dmx(local_ratio * fan_angle * 0.5 * open_amt)


def _fan_spread_gather(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.4))
    fan_angle = float(params.get("fan_angle", 90.0))
    mode = str(params.get("mode", "展开"))
    ch = str(params.get("ch", "motor_x"))
    drift = _sine_raw(t * float(params.get("drift_speed", 0.0))) * float(params.get("drift_amp", 0.0))
    n = len(sorted_fx)
    if n == 0:
        return
    open_amt = (_sine_raw(t * speed) + 1.0) * 0.5
    if mode == "收拢":
        open_amt = 1.0 - open_amt
    mid = (n - 1) / 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = (seq_i - mid) / max(1.0, mid)
        ef.values[orig_i][ch] = _deg2dmx(dist * fan_angle * 0.5 * open_amt + drift)


def _fan_rotate_offset(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    fans = max(1, int(params.get("fans", 2)))
    fan_angle = float(params.get("fan_angle", 60.0))
    global_angle = _sine_raw(t * float(params.get("rotate_speed", 0.1))) * float(params.get("rotate_amp", 45.0))
    open_speed = float(params.get("open_speed", 0.5))
    fan_phase = float(params.get("fan_phase_diff", 0.0))
    wtype = str(params.get("wave", "正弦"))
    ch = str(params.get("ch", "motor_x"))
    n = len(sorted_fx)
    if n == 0:
        return
    fan_size = max(1, n // fans)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        fan_idx = min(fans - 1, seq_i // fan_size)
        local_n = min(fan_size, n - fan_idx * fan_size)
        local_ratio = ((seq_i - fan_idx * fan_size) / max(1, local_n - 1)) * 2.0 - 1.0
        open_amt = _wave(wtype, t * open_speed + fan_idx * fan_phase)
        ef.values[orig_i][ch] = _deg2dmx(local_ratio * fan_angle * 0.5 * open_amt + global_angle)


def _fan_drift_alt(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    fans = max(2, int(params.get("fans", 3)))
    open_speed = float(params.get("open_speed", 0.5))
    fan_angle = float(params.get("fan_angle", 70.0))
    drift = _sine_raw(t * float(params.get("drift_speed", 0.15)) * float(params.get("drift_dir", 1.0))) * float(
        params.get("drift_amp", 50.0)
    )
    wtype = str(params.get("wave", "正弦"))
    ch = str(params.get("ch", "motor_x"))
    n = len(sorted_fx)
    if n == 0:
        return
    fan_size = max(1, n // fans)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        fan_idx = min(fans - 1, seq_i // fan_size)
        local_n = min(fan_size, n - fan_idx * fan_size)
        local_ratio = ((seq_i - fan_idx * fan_size) / max(1, local_n - 1)) * 2.0 - 1.0
        open_amt = _wave(wtype, t * open_speed + (0.5 if fan_idx % 2 == 1 else 0.0))
        ef.values[orig_i][ch] = _deg2dmx(local_ratio * fan_angle * 0.5 * open_amt + drift)


def _fan_center_drift(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    fans = max(1, int(params.get("fans", 2)))
    fan_angle = float(params.get("fan_angle", 60.0))
    open_speed = float(params.get("open_speed", 0.5))
    fan_phase = float(params.get("fan_phase_diff", 0.0))
    drift_speed = float(params.get("drift_speed", 0.3))
    drift_amp = float(params.get("drift_amp", 60.0))
    drift_steps = max(1, int(params.get("drift_steps", 4)))
    wtype = str(params.get("wave", "正弦"))
    ch = str(params.get("ch", "motor_x"))
    n = len(sorted_fx)
    if n == 0:
        return
    step = int(((t * drift_speed) % 1.0) * drift_steps) / max(1, drift_steps - 1)
    drift = (step * 2.0 - 1.0) * drift_amp
    fan_size = max(1, n // fans)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        fan_idx = min(fans - 1, seq_i // fan_size)
        local_n = min(fan_size, n - fan_idx * fan_size)
        local_ratio = ((seq_i - fan_idx * fan_size) / max(1, local_n - 1)) * 2.0 - 1.0
        open_amt = _wave(wtype, t * open_speed + fan_idx * fan_phase)
        ef.values[orig_i][ch] = _deg2dmx(local_ratio * fan_angle * 0.5 * open_amt + drift)


def _fan_gradient_open(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    fans = max(2, int(params.get("fans", 4)))
    speed = float(params.get("speed", 0.5))
    fan_angle = float(params.get("fan_angle", 60.0))
    min_amp = float(params.get("min_amp", 0.1))
    max_amp = float(params.get("max_amp", 1.0))
    fan_phase = float(params.get("fan_phase_diff", 0.0))
    wtype = str(params.get("wave", "正弦"))
    ch = str(params.get("ch", "motor_x"))
    n = len(sorted_fx)
    if n == 0:
        return
    fan_size = max(1, n // fans)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        fan_idx = min(fans - 1, seq_i // fan_size)
        local_n = min(fan_size, n - fan_idx * fan_size)
        local_ratio = ((seq_i - fan_idx * fan_size) / max(1, local_n - 1)) * 2.0 - 1.0
        amp_ratio = min_amp + (max_amp - min_amp) * fan_idx / max(1, fans - 1)
        open_amt = _wave(wtype, t * speed + fan_idx * fan_phase)
        ef.values[orig_i][ch] = _deg2dmx(local_ratio * fan_angle * 0.5 * open_amt * amp_ratio)


def _fan_reverse_open(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    fans = max(2, int(params.get("fans", 4)))
    speed = float(params.get("speed", 0.5))
    fan_angle = float(params.get("fan_angle", 60.0))
    fan_phase = float(params.get("fan_phase_diff", 0.0))
    wtype = str(params.get("wave", "正弦"))
    ch = str(params.get("ch", "motor_x"))
    n = len(sorted_fx)
    if n == 0:
        return
    fan_size = max(1, n // fans)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        fan_idx = min(fans - 1, seq_i // fan_size)
        local_n = min(fan_size, n - fan_idx * fan_size)
        local_ratio = ((seq_i - fan_idx * fan_size) / max(1, local_n - 1)) * 2.0 - 1.0
        if fan_idx % 2 == 1:
            local_ratio = -local_ratio
        open_amt = _wave(wtype, t * speed + fan_idx * fan_phase)
        ef.values[orig_i][ch] = _deg2dmx(local_ratio * fan_angle * 0.5 * open_amt)


def _make_fan_cross(group_size: int) -> LegacyComputeFn:
    def _fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        del fdefs, fps
        fans = max(1, int(params.get("fans", 2)))
        speed = float(params.get("speed", 1.0))
        fan_angle = float(params.get("fan_angle", 60.0))
        cross_amp = float(params.get("cross_amp", 30.0 if group_size == 2 else 20.0))
        fan_phase = float(params.get("fan_phase_diff", 0.0))
        cross_phase = float(params.get("cross_phase_diff", 0.0))
        wtype = str(params.get("wave", "正弦"))
        ch = str(params.get("ch", "motor_x"))
        n = len(sorted_fx)
        if n == 0:
            return
        fan_size = max(1, n // fans)
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            fan_idx = min(fans - 1, seq_i // fan_size)
            local_i = seq_i - fan_idx * fan_size
            local_n = min(fan_size, n - fan_idx * fan_size)
            base_angle = ((local_i / max(1, local_n - 1)) * 2.0 - 1.0) * fan_angle * 0.5
            sub_idx = local_i // group_size
            direction = 1.0 if sub_idx % 2 == 0 else -1.0
            cross_t = t * speed + fan_idx * fan_phase + (sub_idx * cross_phase if group_size == 2 else 0.0)
            ef.values[orig_i][ch] = _deg2dmx(base_angle + _wave(wtype, cross_t) * direction * cross_amp)

    return _fn


def _make_cross_fan(group_size: int) -> LegacyComputeFn:
    def _fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        del fdefs, fps
        speed = float(params.get("speed", 1.0))
        cross_amp = float(params.get("cross_amp", 40.0))
        fan_angle = float(params.get("fan_angle", 60.0))
        open_speed = float(params.get("open_speed", 0.3))
        gphase = float(params.get("group_phase_diff", 0.0))
        wtype = str(params.get("wave", "正弦"))
        ch = str(params.get("ch", "motor_x"))
        n = len(sorted_fx)
        if n == 0:
            return
        mid = (n - 1) / 2.0
        open_amt = (_wave(wtype, t * open_speed) + 1.0) * 0.5
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            group_idx = seq_i // group_size
            direction = 1.0 if group_idx % 2 == 0 else -1.0
            cross = _wave(wtype, t * speed + group_idx * gphase) * direction * cross_amp
            fan = ((seq_i - mid) / max(1.0, mid)) * fan_angle * 0.5 * open_amt
            ef.values[orig_i][ch] = _deg2dmx(cross + fan)

    return _fn


def _circle_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    rx, ry = float(params.get("radius_x", 40.0)), float(params.get("radius_y", 40.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    phase_diff = float(params.get("phase_diff", 0.1))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    drift = _sine_raw(t * float(params.get("drift_speed", 0.0))) * float(params.get("drift_amp", 0.0))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        phase = t * speed + seq_i * phase_diff
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp_r(cx + rx * math.cos(2.0 * math.pi * phase) * 255.0 / 360.0 + drift)
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp_r(cy + ry * math.sin(2.0 * math.pi * phase) * 255.0 / 360.0)


def _ellipse_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    rx_p, ry_p = float(params.get("radius_x", 60.0)), float(params.get("radius_y", 20.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    phase_diff = float(params.get("phase_diff", 0.1))
    tilt_r = math.radians(float(params.get("tilt_angle", 0.0)))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        phase = t * speed + seq_i * phase_diff
        cos_p, sin_p = math.cos(2.0 * math.pi * phase), math.sin(2.0 * math.pi * phase)
        rx = rx_p * cos_p * math.cos(tilt_r) - ry_p * sin_p * math.sin(tilt_r)
        ry = rx_p * cos_p * math.sin(tilt_r) + ry_p * sin_p * math.cos(tilt_r)
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp_r(cx + rx * 255.0 / 360.0)
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp_r(cy + ry * 255.0 / 360.0)


def _figure8_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    ax, ay = float(params.get("amp_x", 50.0)), float(params.get("amp_y", 25.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    phase_diff = float(params.get("phase_diff", 0.1))
    freq_ratio = float(params.get("freq_ratio", 2.0))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        phase = t * speed + seq_i * phase_diff
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp_r(
                cx + ax * math.sin(2.0 * math.pi * phase * freq_ratio) * 255.0 / 360.0
            )
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp_r(cy + ay * math.sin(2.0 * math.pi * phase) * 255.0 / 360.0)


def _spiral_spread(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    max_r = float(params.get("max_radius", 60.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    phase_diff = float(params.get("phase_diff", 0.15))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        r = max_r * (seq_i / max(1, n - 1))
        phase = t * speed + seq_i * phase_diff
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp_r(cx + r * math.cos(2.0 * math.pi * phase) * 255.0 / 360.0)
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp_r(cy + r * math.sin(2.0 * math.pi * phase) * 255.0 / 360.0)


def _circle_sync(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    rx, ry = float(params.get("radius_x", 40.0)), float(params.get("radius_y", 40.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    phase = t * speed
    vx = _clamp_r(cx + rx * math.cos(2.0 * math.pi * phase) * 255.0 / 360.0)
    vy = _clamp_r(cy + ry * math.sin(2.0 * math.pi * phase) * 255.0 / 360.0)
    for orig_i, _fi in sorted_fx:
        if en_x:
            ef.values[orig_i]["motor_x"] = vx
        if en_y:
            ef.values[orig_i]["motor_y"] = vy


def _circle_reverse(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    rx, ry = float(params.get("radius_x", 40.0)), float(params.get("radius_y", 40.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    phase_diff = float(params.get("phase_diff", 0.0))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        direction = 1.0 if seq_i % 2 == 0 else -1.0
        phase = t * speed * direction + seq_i * phase_diff
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp_r(cx + rx * math.cos(2.0 * math.pi * phase) * 255.0 / 360.0)
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp_r(cy + ry * math.sin(2.0 * math.pi * phase) * 255.0 / 360.0)


def _xy_sym_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    ax, ay = float(params.get("amp_x", 60.0)), float(params.get("amp_y", 40.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    wtype = str(params.get("wave", "正弦"))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    drift = _sine_raw(t * float(params.get("drift_speed", 0.0))) * float(params.get("drift_amp", 0.0))
    mid = (len(sorted_fx) - 1) / 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = (seq_i - mid) / max(1.0, mid)
        raw = _wave(wtype, t * speed - abs(dist) * 2.0)
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp_r(cx + ax * raw * 127.0 / 90.0 * dist + drift)
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp_r(cy + ay * raw * 127.0 / 90.0)


def _xy_dual_freq_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    s1, s2 = float(params.get("speed1", 1.0)), float(params.get("speed2", 2.3))
    a1, a2 = float(params.get("amp1", 50.0)), float(params.get("amp2", 20.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    pdiff = float(params.get("phase_diff", 0.12))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", False))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        raw = _sine_raw(t * s1 - seq_i * pdiff) * a1 + _sine_raw(t * s2 - seq_i * pdiff * 1.5) * a2
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp_r(cx + raw * 127.0 / 90.0)
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp_r(cy + raw * 0.5 * 127.0 / 90.0)


def _xy_cross_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    ax, ay = float(params.get("amp_x", 60.0)), float(params.get("amp_y", 40.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    pdiff = float(params.get("phase_diff", 0.15))
    wtype = str(params.get("wave", "正弦"))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        phase = t * speed - seq_i * pdiff
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp_r(cx + ax * _wave(wtype, phase) * 127.0 / 90.0)
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp_r(cy + ay * _wave(wtype, -phase) * 127.0 / 90.0)


def _xy_dual_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.5))
    ax, ay = float(params.get("amp_x", 60.0)), float(params.get("amp_y", 40.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    width = max(0.01, float(params.get("width", 0.3)))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    n = len(sorted_fx)
    pos_x = (t * speed) % 1.0
    pos_y = 1.0 - pos_x
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ratio = seq_i / max(1, n - 1)
        dx = min(abs(ratio - pos_x), 1.0 - abs(ratio - pos_x))
        dy = min(abs(ratio - pos_y), 1.0 - abs(ratio - pos_y))
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp_r(cx + (max(0.0, 1.0 - dx / width) * 2.0 - 1.0) * ax * 127.0 / 90.0)
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp_r(cy + (max(0.0, 1.0 - dy / width) * 2.0 - 1.0) * ay * 127.0 / 90.0)


def _xy_center_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    ax, ay = float(params.get("amp_x", 60.0)), float(params.get("amp_y", 0.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    pdiff = float(params.get("phase_diff", 0.15))
    wtype = str(params.get("wave", "正弦"))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", False))
    n = len(sorted_fx)
    mid = (n - 1) / 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = abs(seq_i - mid) / max(1.0, mid)
        phase = t * speed - dist * pdiff * n * 0.5
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp_r(cx + ax * _wave(wtype, phase) * 127.0 / 90.0)
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp_r(cy + ay * _wave(wtype, phase + 0.25) * 127.0 / 90.0)


def _xy_spiral_dragon(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    sx, sy = float(params.get("speed_x", 1.0)), float(params.get("speed_y", 0.2))
    ax, ay = float(params.get("amp_x", 60.0)), float(params.get("amp_y", 30.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    pdiff = float(params.get("phase_diff", 0.15))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp_r(cx + ax * _sine_raw(t * sx - seq_i * pdiff) * 127.0 / 90.0)
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp_r(cy + ay * _sine_raw(t * sy + seq_i * pdiff * 0.5) * 127.0 / 90.0)


def _xy_alt_open(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.4))
    ax, ay = float(params.get("amp_x", 80.0)), float(params.get("amp_y", 60.0))
    wtype = str(params.get("wave", "正弦"))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    mid = (len(sorted_fx) - 1) / 2.0
    open_x, open_y = _wave(wtype, t * speed), _wave(wtype, t * speed + 0.5)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = (seq_i - mid) / max(1.0, mid)
        if en_x:
            ef.values[orig_i]["motor_x"] = _deg2dmx(dist * ax * 0.5 * open_x)
        if en_y:
            ef.values[orig_i]["motor_y"] = _deg2dmx(dist * ay * 0.5 * open_y)


def _xy_peacock(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.3))
    ax, ay = float(params.get("amp_x", 90.0)), float(params.get("amp_y", 45.0))
    wtype = str(params.get("wave", "正弦"))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    drift = _sine_raw(t * float(params.get("drift_speed", 0.0))) * float(params.get("drift_amp", 0.0))
    mid = (len(sorted_fx) - 1) / 2.0
    open_amt = (_wave(wtype, t * speed) + 1.0) * 0.5
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = (seq_i - mid) / max(1.0, mid)
        if en_x:
            ef.values[orig_i]["motor_x"] = _deg2dmx(dist * ax * 0.5 * open_amt + drift)
        if en_y:
            ef.values[orig_i]["motor_y"] = _deg2dmx(abs(dist) * ay * 0.5 * open_amt)


def _xy_butterfly(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    ax, ay = float(params.get("amp_x", 60.0)), float(params.get("amp_y", 30.0))
    cx, cy = float(params.get("center_x", 128.0)), float(params.get("center_y", 128.0))
    pdiff = float(params.get("phase_diff", 0.1))
    en_x, en_y = bool(params.get("enable_x", True)), bool(params.get("enable_y", True))
    n = len(sorted_fx)
    mid = (n - 1) / 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = (seq_i - mid) / max(1.0, mid)
        wing = _sine_raw(t * speed - abs(dist) * pdiff * n * 0.5)
        if en_x:
            ef.values[orig_i]["motor_x"] = _clamp_r(cx + dist * ax * wing * 127.0 / 90.0)
        if en_y:
            ef.values[orig_i]["motor_y"] = _clamp_r(cy + (1.0 - abs(dist)) * ay * wing * 127.0 / 90.0)


_V35_DISPATCH: dict[str, LegacyComputeFn] = {
    "motor_cross33_v35": _make_cross_group(3, per_fixture_drift=True),
    "motor_cross44_v35": _make_cross_group(4, per_fixture_drift=True),
    "motor_cross66_v35": _make_cross_group(6),
    "motor_cross88_v35": _make_cross_group(8),
    "motor_cross_nn_v35": _make_cross_group(None, per_fixture_drift=True),
    "motor_cross22_chase_v35": _make_cross_group(2, def_gphase=0.15),
    "motor_cross44_chase_v35": _make_cross_group(4, def_gphase=0.12),
    "motor_cross22_drift_v35": _make_cross_group(2, global_drift=True),
    "motor_cross44_drift_v35": _make_cross_group(4, global_drift=True),
    "motor_cross44_xy_v35": _cross44_xy,
    "motor_cross22_xy_open_v35": _cross22_xy_open,
    "motor_fan_position_v35": _fan_position,
    "motor_fan_wave_open_v35": _fan_wave_open,
    "motor_fan_global_swing_v35": _fan_global_swing,
    "motor_fan_drift_v35": _fan_drift,
    "motor_fan_breath_v35": _fan_breath,
    "motor_fan_pulse_open_v35": _fan_pulse_open,
    "motor_fan_spread_gather_v35": _fan_spread_gather,
    "motor_fan_rotate_offset_v35": _fan_rotate_offset,
    "motor_fan_drift_alt_v35": _fan_drift_alt,
    "motor_fan_center_drift_v35": _fan_center_drift,
    "motor_fan_gradient_open_v35": _fan_gradient_open,
    "motor_fan_reverse_open_v35": _fan_reverse_open,
    "motor_fan_cross22_v35": _make_fan_cross(2),
    "motor_fan_cross44_v35": _make_fan_cross(4),
    "motor_cross22_fan_v35": _make_cross_fan(2),
    "motor_cross44_fan_v35": _make_cross_fan(4),
    "motor_circle_chase_v35": _circle_chase,
    "motor_ellipse_chase_v35": _ellipse_chase,
    "motor_figure8_chase_v35": _figure8_chase,
    "motor_spiral_spread_v35": _spiral_spread,
    "motor_circle_sync_v35": _circle_sync,
    "motor_circle_reverse_v35": _circle_reverse,
    "motor_xy_sym_wave_v35": _xy_sym_wave,
    "motor_xy_dual_freq_wave_v35": _xy_dual_freq_wave,
    "motor_xy_cross_wave_v35": _xy_cross_wave,
    "motor_xy_dual_chase_v35": _xy_dual_chase,
    "motor_xy_center_chase_v35": _xy_center_chase,
    "motor_xy_spiral_dragon_v35": _xy_spiral_dragon,
    "motor_xy_alt_open_v35": _xy_alt_open,
    "motor_xy_peacock_v35": _xy_peacock,
    "motor_xy_butterfly_v35": _xy_butterfly,
}


def build_v35_presets() -> list[tuple[EffectPreset, LegacyComputeFn]]:
    """Build all 42 live v35 advanced motor choreography preset pairs."""
    return [(LEGACY_218_PRESETS[pid], fn) for pid, fn in _V35_DISPATCH.items()]
