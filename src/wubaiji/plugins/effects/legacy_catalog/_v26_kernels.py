"""Legacy v26 effect compute kernels and shared waveform helpers."""

from __future__ import annotations

import math
from typing import Any

from wubaiji.plugins.effects.legacy_catalog._base import EffectFrame, LegacyComputeFn
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    clamp_i as _clamp_i,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    dist_2d as _dist,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    elastic_wrap as _elastic,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    sawtooth_01 as _sawtooth,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    sine_01 as _sine,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    triangle_01 as _triangle,
)


def _square(t: float, duty: float = 0.5) -> float:
    return 1.0 if (t % 1.0) < duty else 0.0


def _hsv_float(h: float, s: float, v: float) -> tuple[float, float, float]:
    hf = h % 1.0
    h6 = hf * 6.0
    i = int(h6)
    f = h6 - i
    p = v * (1.0 - s)
    q = v * (1.0 - s * f)
    tv = v * (1.0 - s * (1.0 - f))
    idx = i % 6
    if idx == 0:
        return (v, tv, p)
    if idx == 1:
        return (q, v, p)
    if idx == 2:
        return (p, v, tv)
    if idx == 3:
        return (p, q, v)
    if idx == 4:
        return (tv, p, v)
    return (v, p, q)


# ── v26 (37 live presets) ────────────────────────────────────────────────────


def _motor_cross_pair(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    amplitude = float(params.get("amplitude", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        direction = 1.0 if seq_i % 2 == 0 else -1.0
        phase = t * speed + (seq_i // 2) * 0.3
        ef.values[orig_i][ch] = _clamp_i(128.0 + direction * amplitude * 127.0 * math.sin(2.0 * math.pi * phase))


def _motor_cross_n(group_size: int, step_phase: float = 0.2) -> LegacyComputeFn:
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
        amplitude = float(params.get("amplitude", 1.0))
        groups = max(2, int(params.get("groups", group_size))) if group_size == 0 else group_size
        ch = str(params.get("ch_type", "motor_x"))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            group_idx = seq_i // groups
            pos = seq_i % groups
            phase_off = pos * (2.0 * math.pi / groups)
            phase = t * speed + group_idx * step_phase
            ef.values[orig_i][ch] = _clamp_i(128.0 + amplitude * 127.0 * math.sin(2.0 * math.pi * phase + phase_off))

    return _fn


def _motor_cross_progressive(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    amplitude = float(params.get("amplitude", 1.0))
    spread = float(params.get("spread", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        ef.values[orig_i][ch] = _clamp_i(
            128.0 + amplitude * 127.0 * math.sin(2.0 * math.pi * (t * speed) + progress * math.pi * spread)
        )


def _motor_cross_symmetric(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    amplitude = float(params.get("amplitude", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    mid = n / 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = (seq_i - mid) / max(1.0, mid)
        direction = 1.0 if seq_i < n // 2 else -1.0
        phase = t * speed + abs(dist) * 0.5
        ef.values[orig_i][ch] = _clamp_i(128.0 + direction * amplitude * 127.0 * math.sin(2.0 * math.pi * phase))


def _motor_cross_interleave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    amplitude = float(params.get("amplitude", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    wave_funcs = {"sine": _sine, "triangle": _triangle, "sawtooth": _sawtooth}
    fn_a = wave_funcs.get(str(params.get("wave_a", "sine")), _sine)
    fn_b = wave_funcs.get(str(params.get("wave_b", "triangle")), _triangle)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        raw = (fn_a if seq_i % 2 == 0 else fn_b)(t * speed + seq_i * 0.1)
        ef.values[orig_i][ch] = _clamp_i(128.0 + amplitude * (raw - 0.5) * 254.0)


def _motor_cross_half_split(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    amplitude = float(params.get("amplitude", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    delay = float(params.get("delay", 0.1))
    half = len(sorted_fx) // 2
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        direction = 1.0 if seq_i < half else -1.0
        local_delay = (seq_i if seq_i < half else (seq_i - half)) * delay
        ef.values[orig_i][ch] = _clamp_i(
            128.0 + direction * amplitude * 127.0 * math.sin(2.0 * math.pi * (t * speed + local_delay))
        )


def _motor_triple_dragon(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    amplitude = float(params.get("amplitude", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    seg_size = max(1, n // 3)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        segment = min(2, seq_i // seg_size)
        progress = (seq_i - segment * seg_size) / max(1, seg_size - 1)
        direction = 1.0 if segment % 2 == 0 else -1.0
        ef.values[orig_i][ch] = _clamp_i(
            128.0 + direction * amplitude * 127.0 * math.sin(2.0 * math.pi * (t * speed + progress * 0.8))
        )


def _motor_reverse_dragon(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    amplitude = float(params.get("amplitude", 1.0))
    spread = float(params.get("phase_spread", 0.5))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = 1.0 - seq_i / max(1, n - 1)
        ef.values[orig_i][ch] = _clamp_i(
            128.0 + amplitude * 127.0 * math.sin(2.0 * math.pi * (t * speed + progress * spread))
        )


def _motor_gradient_dragon(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    ch = str(params.get("ch_type", "motor_x"))
    spread = float(params.get("phase_spread", 0.5))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        amp = 0.3 + 0.7 * progress
        ef.values[orig_i][ch] = _clamp_i(
            128.0 + amp * 127.0 * math.sin(2.0 * math.pi * (t * speed + progress * spread))
        )


def _motor_dragon_rotate(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.6))
    rotate_speed = float(params.get("rotate_speed", 0.3))
    amplitude = float(params.get("amplitude", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    rotate_offset = math.sin(2.0 * math.pi * t * rotate_speed) * 0.3
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dragon = math.sin(2.0 * math.pi * (t * speed + (seq_i / max(1, n - 1)) * 0.5))
        ef.values[orig_i][ch] = _clamp_i(128.0 + amplitude * 127.0 * (dragon * 0.7 + rotate_offset))


def _motor_accel_dragon(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    base_speed = float(params.get("speed", 0.5))
    accel = float(params.get("accel", 0.3))
    amplitude = float(params.get("amplitude", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    current_speed = base_speed + accel * ((t % 8.0) / 8.0)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        ef.values[orig_i][ch] = _clamp_i(
            128.0 + amplitude * 127.0 * math.sin(2.0 * math.pi * (t * current_speed + progress * 0.5))
        )


def _motor_center_dragon(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    amplitude = float(params.get("amplitude", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    mid = (len(sorted_fx) - 1) / 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = abs(seq_i - mid) / max(1.0, mid)
        ef.values[orig_i][ch] = _clamp_i(128.0 + amplitude * 127.0 * math.sin(2.0 * math.pi * (t * speed + dist * 0.8)))


def _motor_elastic_dragon(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.6))
    amplitude = float(params.get("amplitude", 1.0))
    bounces = int(params.get("bounces", 3))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        local_t = (t * speed + progress * 0.4) % 2.0
        raw = _elastic(local_t if local_t < 1.0 else local_t - 1.0, bounces=bounces, decay=3.0)
        ef.values[orig_i][ch] = _clamp_i(128.0 + amplitude * 127.0 * (raw * 2.0 - 1.0))


def _motor_dual_axis_dragon(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.7))
    amplitude = float(params.get("amplitude", 1.0))
    phase_diff = float(params.get("phase_diff", 0.25))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        px = t * speed + (seq_i / max(1, n - 1)) * 0.5
        ef.values[orig_i]["motor_x"] = _clamp_i(128.0 + amplitude * 127.0 * math.sin(2.0 * math.pi * px))
        ef.values[orig_i]["motor_y"] = _clamp_i(128.0 + amplitude * 127.0 * math.sin(2.0 * math.pi * (px + phase_diff)))


def _motor_multi_fan(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.6))
    fans = max(2, int(params.get("fans", 2)))
    amplitude = float(params.get("amplitude", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    fan_size = max(1, len(sorted_fx) // fans)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        fan_idx = min(fans - 1, seq_i // fan_size)
        local_p = (seq_i - fan_idx * fan_size) / max(1, fan_size - 1)
        center_dist = abs(local_p - 0.5) * 2.0
        open_amt = (_sine(t * speed + fan_idx * 0.3) * 2.0 - 1.0) * amplitude
        ef.values[orig_i][ch] = _clamp_i(128.0 + open_amt * center_dist * 127.0)


def _motor_spiral_decay(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    decay = float(params.get("decay", 0.3))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        amp = 1.0 - decay * progress
        px = t * speed + progress * 2.0
        ef.values[orig_i]["motor_x"] = _clamp_i(128.0 + amp * 127.0 * math.sin(2.0 * math.pi * px))
        ef.values[orig_i]["motor_y"] = _clamp_i(128.0 + amp * 127.0 * math.sin(2.0 * math.pi * (px + 0.25)))


def _motor_pendulum_array(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.7))
    amplitude = float(params.get("amplitude", 1.0))
    length_var = float(params.get("length_var", 0.5))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        freq_mult = 1.0 + length_var * (seq_i / max(1, n - 1))
        ef.values[orig_i][ch] = _clamp_i(128.0 + amplitude * 127.0 * math.sin(2.0 * math.pi * (t * speed * freq_mult)))


def _motor_breath_open_close(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.4))
    ch = str(params.get("ch_type", "motor_x"))
    mid = (len(sorted_fx) - 1) / 2.0
    breath = _sine(t * speed)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = (seq_i - mid) / max(1.0, mid)
        ef.values[orig_i][ch] = _clamp_i(128.0 + dist * breath * 127.0)


def _motor_wave_chase_v26(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    wave_len = float(params.get("wave_len", 0.5))
    amplitude = float(params.get("amplitude", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        phase = t * speed - (seq_i / max(1, n - 1)) / wave_len
        ef.values[orig_i][ch] = _clamp_i(128.0 + amplitude * 127.0 * math.sin(2.0 * math.pi * phase))


def _light_fade_modes(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    mode = str(params.get("mode", "all_sync"))
    ch = str(params.get("ch_type", "dimmer"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        if mode == "cascade_fwd":
            val = _sine(t * speed - progress * 0.5) * 255.0
        elif mode == "cascade_rev":
            val = _sine(t * speed - (1.0 - progress) * 0.5) * 255.0
        elif mode == "center_out":
            val = _sine(t * speed - abs(progress - 0.5)) * 255.0
        elif mode == "random_phase":
            val = _sine(t * speed + ((seq_i * 7 + 3) % 10) / 10.0) * 255.0
        else:
            val = _sine(t * speed) * 255.0
        ef.values[orig_i][ch] = _clamp_i(val)


def _light_strobe_variants(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 4.0))
    pattern = str(params.get("pattern", "sync"))
    duty = float(params.get("duty", 0.3))
    ch = str(params.get("ch_type", "dimmer"))
    on_val = int(params.get("on_val", 255))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        if pattern == "alternate":
            phase = t * speed + (0.5 if seq_i % 2 else 0.0)
        elif pattern == "cascade":
            phase = t * speed + seq_i * 0.1
        elif pattern == "random":
            phase = t * speed + ((seq_i * 7.3) % 1.0)
        elif pattern == "group4":
            phase = t * speed + (seq_i // 4) * 0.25
        else:
            phase = t * speed
        ef.values[orig_i][ch] = _clamp_i(on_val if (phase % 1.0) < duty else 0)


def _light_chase_variants(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 2.0))
    mode = str(params.get("mode", "single"))
    tail = int(params.get("tail", 3))
    ch = str(params.get("ch_type", "dimmer"))
    n = len(sorted_fx)
    if n == 0:
        return
    if mode == "dual":
        h1, h2 = (t * speed) % n, (t * speed + n / 2.0) % n
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            d1, d2 = (h1 - seq_i) % n, (h2 - seq_i) % n
            v1 = (1.0 - d1 / tail) * 255.0 if d1 < tail else 0.0
            v2 = (1.0 - d2 / tail) * 255.0 if d2 < tail else 0.0
            ef.values[orig_i][ch] = _clamp_i(max(v1, v2))
    elif mode == "bounce":
        cyc = (t * speed) % (2 * n)
        head = cyc if cyc < n else 2 * n - cyc
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            d = abs(head - seq_i)
            ef.values[orig_i][ch] = _clamp_i((1.0 - d / tail) * 255.0 if d < tail else 0.0)
    elif mode == "scatter":
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            d = abs(((t * speed + seq_i * 3.7) % n) - seq_i) % n
            ef.values[orig_i][ch] = _clamp_i((1.0 - d / tail) * 255.0 if d < tail else 0.0)
    else:
        head = (t * speed) % n
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            d = (head - seq_i) % n
            ef.values[orig_i][ch] = _clamp_i((1.0 - d / tail) * 255.0 if d < tail else 0.0)


def _light_color_gradient_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    palette = str(params.get("palette", "rainbow"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        hue = (t * speed + seq_i / max(1, n - 1)) % 1.0
        if palette == "warm":
            r, g, b = _hsv_float(hue * 0.15, 1.0, 1.0)
        elif palette == "cool":
            r, g, b = _hsv_float(0.5 + hue * 0.2, 1.0, 1.0)
        elif palette == "fire":
            r, g, b = 1.0, (max(0.0, hue * 2.0 - 0.5) if hue < 0.5 else 1.0 - (hue - 0.5) * 2.0), 0.0
        else:
            r, g, b = _hsv_float(hue, 1.0, 1.0)
        ef.values[orig_i]["R"] = _clamp_i(r * 255.0)
        ef.values[orig_i]["G"] = _clamp_i(g * 255.0)
        ef.values[orig_i]["B"] = _clamp_i(b * 255.0)


def _light_color_matrix_gradient(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.3))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        hue = (t * speed + (seq_i % cols) / max(1, cols) * 0.5 + (seq_i // cols) / max(1, rows) * 0.5) % 1.0
        r, g, b = _hsv_float(hue, 1.0, 1.0)
        ef.values[orig_i]["R"] = _clamp_i(r * 255.0)
        ef.values[orig_i]["G"] = _clamp_i(g * 255.0)
        ef.values[orig_i]["B"] = _clamp_i(b * 255.0)


def _light_color_lightning(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 3.0))
    cr = int(params.get("color_r", 200))
    cg = int(params.get("color_g", 200))
    cb = int(params.get("color_b", 255))
    frame_idx = int(t * speed * 10)
    is_flash = (frame_idx % 37 < 3) or (frame_idx % 53 < 2)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        if is_flash and ((frame_idx + seq_i * 13) % 7) < 4:
            ef.values[orig_i]["R"], ef.values[orig_i]["G"], ef.values[orig_i]["B"] = cr, cg, cb
        else:
            ef.values[orig_i]["R"], ef.values[orig_i]["G"], ef.values[orig_i]["B"] = 0, 0, 0


def _pump_matrix_wave_v26(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    direction = str(params.get("direction", "horizontal"))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        if direction == "vertical":
            progress = row / max(1, rows - 1)
        elif direction == "diagonal":
            progress = (row + col) / max(1, rows + cols - 2)
        else:
            progress = col / max(1, cols - 1)
        ef.values[orig_i]["pump"] = _clamp_i(_sine(t * speed - progress) * 255.0)


def _pump_matrix_concentric(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
    max_d = max(1.0, math.hypot(cx, cy))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        dist = _dist(col, row, cx, cy) / max_d
        ef.values[orig_i]["pump"] = _clamp_i(_sine(t * speed - dist * 2.0) * 255.0)


def _pump_matrix_pattern(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 2.0))
    pattern = str(params.get("pattern", "checkerboard"))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    flip = int(t * speed) % 2
    cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
    mid_r, mid_c = rows // 2, cols // 2
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        if pattern == "checkerboard":
            on = (row + col + flip) % 2 == 0
        elif pattern == "stripes_h":
            on = (row + flip) % 2 == 0
        elif pattern == "stripes_v":
            on = (col + flip) % 2 == 0
        elif pattern == "cross":
            on = (row == mid_r or col == mid_c) if flip == 0 else (row != mid_r and col != mid_c)
        elif pattern == "diamond":
            on = (abs(col - cx) + abs(row - cy)) < ((t * speed) % (cx + cy + 1.0))
        else:
            on = True
        ef.values[orig_i]["pump"] = 255 if on else 0


def _pump_matrix_spiral(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dx, dy = (seq_i % cols) - cx, (seq_i // cols) - cy
        angle = math.atan2(dy, dx) / (2.0 * math.pi) + 0.5
        ef.values[orig_i]["pump"] = _clamp_i(_sine(t * speed - angle - math.hypot(dx, dy) * 0.2) * 255.0)


def _pump_matrix_symmetric(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    axis = str(params.get("axis", "vertical"))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        mx = abs(col - (cols - 1) / 2.0) / max(1.0, (cols - 1) / 2.0)
        my = abs(row - (rows - 1) / 2.0) / max(1.0, (rows - 1) / 2.0)
        if axis == "vertical":
            mp = mx
        elif axis == "horizontal":
            mp = my
        elif axis == "both":
            mp = (mx + my) / 2.0
        else:
            mp = 0.0
        ef.values[orig_i]["pump"] = _clamp_i(_sine(t * speed - mp) * 255.0)


def _pump_matrix_rain(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 2.0))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        drop = (t * speed + ((col * 7 + 3) % 13) * 0.7) % (rows + 2)
        dist = abs(row - drop)
        ef.values[orig_i]["pump"] = _clamp_i((1.0 - dist / 1.5) * 255.0 if dist < 1.5 else 0.0)


def _pump_matrix_heartbeat(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
    max_d = max(1.0, math.hypot(cx, cy))
    cycle = (t * speed) % 1.0
    if cycle < 0.15:
        beat = cycle / 0.15
    elif cycle < 0.25:
        beat = 1.0 - (cycle - 0.15) / 0.10
    elif cycle < 0.35:
        beat = (cycle - 0.25) / 0.10 * 0.7
    elif cycle < 0.50:
        beat = 0.7 * (1.0 - (cycle - 0.35) / 0.15)
    else:
        beat = 0.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = _dist(seq_i % cols, seq_i // cols, cx, cy) / max_d
        ef.values[orig_i]["pump"] = _clamp_i(beat * (1.0 - dist * 0.5) * 255.0)


def _pump_matrix_meteor(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 3.0))
    tail_len = int(params.get("tail_len", 3))
    cols = max(1, int(params.get("cols", 4)))
    direction = str(params.get("direction", "up"))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        col_seed = (col * 11 + 5) % 7
        if direction == "up":
            head = (rows - 1) - ((t * speed + col_seed) % (rows + tail_len + 2))
            dist = row - head
        else:
            head = (t * speed + col_seed) % (rows + tail_len + 2)
            dist = head - row
        ef.values[orig_i]["pump"] = _clamp_i((1.0 - dist / tail_len) * 255.0 if 0 <= dist <= tail_len else 0.0)


def _pump_matrix_snake(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 2.0))
    tail = int(params.get("tail", 4))
    cols = max(1, int(params.get("cols", 4)))
    n = len(sorted_fx)
    rows = max(1, (n + cols - 1) // cols)
    snake_pos_map: dict[int, int] = {}
    pos = 0
    for r in range(rows):
        rng = range(cols) if r % 2 == 0 else range(cols - 1, -1, -1)
        for c in rng:
            idx = r * cols + c
            if idx < n:
                snake_pos_map[idx] = pos
                pos += 1
    head_pos = (t * speed) % (max(1, pos) + tail)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = head_pos - snake_pos_map.get(seq_i, seq_i)
        ef.values[orig_i]["pump"] = _clamp_i((1.0 - dist / tail) * 255.0 if 0 <= dist <= tail else 0.0)


def _pump_matrix_cross(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.5))
    width = float(params.get("width", 1.0))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    h_pos = (t * speed) % cols
    v_pos = (t * speed * 0.7) % rows
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        min_d = min(abs((seq_i % cols) - h_pos), abs((seq_i // cols) - v_pos))
        ef.values[orig_i]["pump"] = _clamp_i((1.0 - min_d / width) * 255.0 if min_d < width else 0.0)
