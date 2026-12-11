"""Legacy v25, v27, and v31 effect preset implementations (43 live presets, zero Qt)."""

from __future__ import annotations

import math
from typing import Any

from wubaiji.plugins.effects.legacy_catalog._base import EffectFrame, EffectPreset, LegacyComputeFn
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    clamp_i as _clamp_i,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    dist_2d as _dist,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    ease_in_out as _ease_in_out,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    elastic as _elastic,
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
from wubaiji.plugins.effects.legacy_catalog._v22_v35_meta import LEGACY_218_PRESETS


def _bezier_ease(t: float, p1: float = 0.42, p2: float = 0.58) -> float:
    t2 = t * t
    t3 = t2 * t
    return 3.0 * (1.0 - t) ** 2 * t * p1 + 3.0 * (1.0 - t) * t2 * p2 + t3


# ── v25 (20 live presets) ────────────────────────────────────────────────────


def _motor_cross_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    wavelength = float(params.get("wavelength", 3.0))
    layers = max(1, int(params.get("layers", 2)))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        val = 0.0
        for layer in range(layers):
            freq = (layer + 1) * wavelength
            direction = 1.0 if layer % 2 == 0 else -1.0
            val += math.sin(2.0 * math.pi * (t * speed * direction + seq_i / max(1, n) * freq))
        ef.values[orig_i][ch] = _clamp_i(((val / layers + 1.0) / 2.0) * 255.0)


def _motor_cross_open_close(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    mid = len(sorted_fx) // 2
    phase = (t * speed) % 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        if seq_i < mid:
            val = _sine(phase / 2.0) if phase < 1.0 else _sine(1.0 - (phase - 1.0) / 2.0)
        else:
            val = _sine(1.0 - phase / 2.0) if phase < 1.0 else _sine((phase - 1.0) / 2.0)
        ef.values[orig_i][ch] = _clamp_i(val * 255.0)


def _motor_sine_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    wavelength = max(1e-6, float(params.get("wavelength", 4.0)))
    amplitude = float(params.get("amplitude", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        phase = t * speed - seq_i / max(1, n) * wavelength
        ef.values[orig_i][ch] = _clamp_i(128.0 + amplitude * 127.0 * math.sin(2.0 * math.pi * phase))


def _motor_triangle_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    wavelength = max(1e-6, float(params.get("wavelength", 4.0)))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        phase = t * speed - seq_i / max(1, n) * wavelength
        ef.values[orig_i][ch] = _clamp_i(_triangle(phase) * 255.0)


def _motor_sawtooth_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    wavelength = max(1e-6, float(params.get("wavelength", 4.0)))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        phase = t * speed - seq_i / max(1, n) * wavelength
        ef.values[orig_i][ch] = _clamp_i(_sawtooth(phase) * 255.0)


def _motor_compound_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    harmonics = max(1, int(params.get("harmonics", 3)))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        val = 0.0
        for h in range(1, harmonics + 1):
            phase = t * speed * h - seq_i / max(1, n) * h * 2
            val += math.sin(2.0 * math.pi * phase) / h
        ef.values[orig_i][ch] = _clamp_i(((val / harmonics + 1.0) / 2.0) * 255.0)


def _motor_bird_wings(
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
    mid = len(sorted_fx) // 2
    wing_phase = _ease_in_out(abs(math.sin(math.pi * t * speed)))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = abs(seq_i - mid) / max(1, mid)
        sign = 1.0 if seq_i >= mid else -1.0
        ef.values[orig_i]["motor_x"] = _clamp_i(128.0 + amplitude * 127.0 * wing_phase * dist * sign)
        ef.values[orig_i]["motor_y"] = _clamp_i(128.0 + amplitude * 60.0 * wing_phase * dist)


def _motor_willow_breeze(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.4))
    sway = float(params.get("sway", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        main_swing = math.sin(2.0 * math.pi * (t * speed - progress * 0.8)) * sway * progress
        breeze = 0.15 * math.sin(2.0 * math.pi * (t * speed * 3.7 + seq_i * 0.7))
        ef.values[orig_i][ch] = _clamp_i(128.0 + (main_swing + breeze) * 127.0)


def _motor_peacock_fan(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.3))
    mid = len(sorted_fx) // 2
    open_progress = min(1.0, (t * speed) % 2.0)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = abs(seq_i - mid) / max(1, mid)
        angle = dist * math.pi * 0.8 * open_progress
        tremor = 0.05 * math.sin(t * 8.0 + seq_i * 1.3)
        sign = 1.0 if seq_i >= mid else -1.0
        ef.values[orig_i]["motor_x"] = _clamp_i(128.0 + 127.0 * math.sin(angle + tremor) * sign)
        ef.values[orig_i]["motor_y"] = _clamp_i(128.0 + 80.0 * math.cos(angle) * open_progress)


def _motor_butterfly(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.2))
    mid = len(sorted_fx) // 2
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = abs(seq_i - mid) / max(1, mid)
        side = 1.0 if seq_i >= mid else -1.0
        flap = math.sin(2.0 * math.pi * t * speed * 2.0) * dist
        drift = 0.3 * math.sin(2.0 * math.pi * t * speed * 0.3)
        ef.values[orig_i]["motor_x"] = _clamp_i(128.0 + side * (flap * 100.0 + drift * 40.0))
        ef.values[orig_i]["motor_y"] = _clamp_i(128.0 + 50.0 * math.sin(2.0 * math.pi * t * speed * 0.5 + dist * 2.0))


def _motor_phoenix(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    mid = len(sorted_fx) // 2
    cycle = (t * speed) % 4.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = abs(seq_i - mid) / max(1, mid)
        side = 1.0 if seq_i >= mid else -1.0
        if cycle < 1.0:
            val_x = 128.0 + side * dist * 80.0 * (1.0 - cycle)
            val_y = 128.0 - 60.0 * cycle
        elif cycle < 2.0:
            burst = cycle - 1.0
            val_x = 128.0 + side * dist * 127.0 * burst
            val_y = 128.0 + 100.0 * burst * dist
        elif cycle < 3.5:
            fly_t = (cycle - 2.0) / 1.5
            val_x = 128.0 + side * dist * 127.0 * math.cos(fly_t * math.pi)
            val_y = 128.0 + 80.0 * dist * math.sin(fly_t * math.pi * 2.0)
        else:
            ret = (cycle - 3.5) / 0.5
            val_x = 128.0 + side * dist * 80.0 * (1.0 - ret)
            val_y = 128.0 + 40.0 * (1.0 - ret)
        ef.values[orig_i]["motor_x"] = _clamp_i(val_x)
        ef.values[orig_i]["motor_y"] = _clamp_i(val_y)


def _motor_swan_lake(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.6))
    grace = float(params.get("grace", 1.0))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        neck_curve = math.sin(progress * math.pi * 2.0 + t * speed) * grace
        sign = 1.0 if neck_curve > 0 else -1.0
        ef.values[orig_i]["motor_x"] = _clamp_i(128.0 + 100.0 * _bezier_ease(abs(neck_curve)) * sign)
        ef.values[orig_i]["motor_y"] = _clamp_i(128.0 + 60.0 * math.sin(t * speed * 0.5 + progress * math.pi))


def _motor_ocean_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    intensity = float(params.get("intensity", 1.0))
    ch = str(params.get("ch_type", "motor_y"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        main_wave = math.sin(2.0 * math.pi * (t * speed - progress * 2.0)) * 0.6
        sub_wave = math.sin(2.0 * math.pi * (t * speed * 1.7 - progress * 3.5)) * 0.25
        ripple = math.sin(2.0 * math.pi * (t * speed * 4.3 + progress * 8.0)) * 0.1
        ef.values[orig_i][ch] = _clamp_i(128.0 + (main_wave + sub_wave + ripple) * intensity * 127.0)


def _motor_elastic_bounce_v25(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    bounces = max(1, int(params.get("bounces", 4)))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        delay = seq_i / max(1, n) * 0.5
        local_t = max(0.0, (t * speed - delay) % 2.0)
        val = (_elastic(local_t, bounces) if local_t < 1.0 else _elastic(2.0 - local_t, bounces)) * 255.0
        ef.values[orig_i][ch] = _clamp_i(val)


def _motor_breath_layer(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    layers = max(1, int(params.get("layers", 3)))
    ch = str(params.get("ch_type", "motor_x"))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        val = 0.0
        for layer in range(layers):
            freq = 0.3 * (layer + 1)
            phase_shift = layer * 0.7 + seq_i * 0.2
            val += _ease_in_out(_sine(t * speed * freq + phase_shift))
        ef.values[orig_i][ch] = _clamp_i((val / layers) * 255.0)


def _motor_lissajous(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    ratio_x = float(params.get("ratio_x", 3.0))
    ratio_y = float(params.get("ratio_y", 2.0))
    phase_diff = float(params.get("phase_diff", 0.5))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        offset = seq_i / max(1, n) * math.pi * 2.0
        ef.values[orig_i]["motor_x"] = _clamp_i(128.0 + 127.0 * math.sin(ratio_x * (t * speed + offset)))
        ef.values[orig_i]["motor_y"] = _clamp_i(
            128.0 + 127.0 * math.sin(ratio_y * (t * speed + offset) + phase_diff * math.pi)
        )


def _motor_spiral_rise(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.6))
    turns = float(params.get("turns", 3.0))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        angle = turns * 2.0 * math.pi * progress + t * speed * 2.0 * math.pi
        ef.values[orig_i]["motor_x"] = _clamp_i(128.0 + 127.0 * progress * math.cos(angle))
        ef.values[orig_i]["motor_y"] = _clamp_i(128.0 + 127.0 * progress * math.sin(angle))


def _motor_pendulum_damped(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    damping = float(params.get("damping", 0.3))
    ch = str(params.get("ch_type", "motor_x"))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        local_t = max(0.0, t * speed - seq_i * 0.1)
        cycle_t = local_t % 4.0
        amp = math.exp(-damping * cycle_t)
        ef.values[orig_i][ch] = _clamp_i(128.0 + 127.0 * amp * math.sin(2.0 * math.pi * cycle_t * 1.5))


def _motor_chorus_sync(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    pattern = str(params.get("pattern", "wave"))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        if pattern == "wave":
            val = _sine(t * speed - progress * 2.0) * 255.0
        elif pattern == "mirror":
            val = _sine(t * speed + abs(progress - 0.5) * 2.0) * 255.0
        elif pattern == "alternate":
            direction = 1.0 if seq_i % 2 == 0 else -1.0
            val = 128.0 + direction * 127.0 * math.sin(2.0 * math.pi * t * speed)
        elif pattern == "cascade":
            val = _sine(t * speed - progress * 4.0) * 255.0
        else:
            val = _sine(t * speed) * 255.0
        ef.values[orig_i][ch] = _clamp_i(val)


def _light_breath_curves(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    curve = str(params.get("curve", "sine"))
    ch = str(params.get("ch_type", "dimmer"))
    delay_mode = str(params.get("delay_mode", "none"))
    n = len(sorted_fx)
    mid = n // 2
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        if delay_mode == "cascade":
            local_t = t * speed - seq_i * 0.1
        elif delay_mode == "reverse":
            local_t = t * speed - (n - seq_i) * 0.1
        elif delay_mode == "center":
            local_t = t * speed - abs(seq_i - mid) * 0.1
        else:
            local_t = t * speed
        raw = _sine(local_t)
        if curve == "ease":
            val = _ease_in_out(raw) * 255.0
        elif curve == "exponential":
            val = (math.exp(raw * 3.0) - 1.0) / (math.exp(3.0) - 1.0) * 255.0
        elif curve == "square_breath":
            val = (raw**0.5) * 255.0
        else:
            val = raw * 255.0
        ef.values[orig_i][ch] = _clamp_i(val)


# ── v27 (16 live presets) ────────────────────────────────────────────────────


def _pump_matrix_plasma_v27(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    scale = float(params.get("scale", 2.0))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        cx = col / max(1, cols - 1) * scale
        cy = row / max(1, rows - 1) * scale
        v = (
            math.sin(cx + t * speed) + math.sin(cy + t * speed * 0.7) + math.sin(math.hypot(cx, cy) * 2.0 + t * speed)
        ) / 3.0
        ef.values[orig_i]["pump"] = _clamp_i((v * 0.5 + 0.5) * 255.0)


def _pump_matrix_interference(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    freq1 = float(params.get("freq1", 2.0))
    freq2 = float(params.get("freq2", 2.5))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        cx = col / max(1, cols - 1)
        cy = row / max(1, rows - 1)
        w1 = math.sin(2.0 * math.pi * (cx * freq1 - t * speed))
        w2 = math.sin(2.0 * math.pi * (cy * freq2 - t * speed * 0.9))
        ef.values[orig_i]["pump"] = _clamp_i(((w1 + w2) * 0.25 + 0.5) * 255.0)


def _pump_matrix_vortex(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    tightness = float(params.get("tightness", 3.0))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        cx = col / max(1, cols - 1) * 2.0 - 1.0
        cy = row / max(1, rows - 1) * 2.0 - 1.0
        r = math.hypot(cx, cy)
        theta = math.atan2(cy, cx)
        twisted = theta + r * tightness - t * speed * 2.0 * math.pi
        ef.values[orig_i]["pump"] = _clamp_i(_sine(twisted / (2.0 * math.pi) + r) * 255.0)


def _pump_matrix_checker_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.5))
    size = max(1, int(params.get("size", 2)))
    cols = max(1, int(params.get("cols", 4)))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        checker = ((row // size) + (col // size)) % 2
        ef.values[orig_i]["pump"] = _clamp_i(_sine(t * speed + checker * 0.5) * 255.0)


def _pump_matrix_twill(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    angle = float(params.get("angle", 45.0))
    stripe_w = float(params.get("stripe_width", 2.0))
    cols = max(1, int(params.get("cols", 4)))
    rad = math.radians(angle)
    cos_a, sin_a = math.cos(rad), math.sin(rad)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        proj = col * cos_a + row * sin_a
        ef.values[orig_i]["pump"] = _clamp_i(_triangle((proj / stripe_w - t * speed) % 1.0) * 255.0)


def _pump_matrix_dual_source(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.2))
    freq = float(params.get("freq", 4.0))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        cx = col / max(1, cols - 1)
        cy = row / max(1, rows - 1)
        w1 = math.sin(2.0 * math.pi * (_dist(cx, cy, 0.25, 0.5) * freq - t * speed))
        w2 = math.sin(2.0 * math.pi * (_dist(cx, cy, 0.75, 0.5) * freq - t * speed))
        ef.values[orig_i]["pump"] = _clamp_i(((w1 + w2) * 0.25 + 0.5) * 255.0)


def _pump_matrix_radial_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.5))
    freq = float(params.get("freq", 4.0))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        r = _dist(col / max(1, cols - 1), row / max(1, rows - 1), 0.5, 0.5)
        ef.values[orig_i]["pump"] = _clamp_i(_sine(r * freq - t * speed) * 255.0)


def _pump_matrix_diamond(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    scale = max(1e-6, float(params.get("scale", 3.0)))
    cols = max(1, int(params.get("cols", 4)))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        u = (col + row) / scale
        v = (col - row) / scale
        ef.values[orig_i]["pump"] = _clamp_i((_sine(u - t * speed) * _sine(v - t * speed * 0.8)) * 255.0)


def _motor_caterpillar_dragon(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    segments = max(2, int(params.get("segments", 4)))
    amplitude = float(params.get("amplitude", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    seg_len = max(1, n // segments)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        seg = seq_i // seg_len
        pos_in_seg = (seq_i % seg_len) / seg_len
        bend = math.sin(2.0 * math.pi * (t * speed - seg * 0.4 + pos_in_seg * 0.5))
        ef.values[orig_i][ch] = _clamp_i(128.0 + amplitude * 127.0 * bend)


def _motor_fish_swing(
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
    tail_factor = float(params.get("tail_factor", 2.0))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        local_amp = amplitude * (0.3 + progress * tail_factor * 0.7)
        phase = t * speed - progress * 0.8
        ef.values[orig_i][ch] = _clamp_i(128.0 + local_amp * 127.0 * math.sin(2.0 * math.pi * phase))


def _motor_serpentine(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    wavelength = max(1e-6, float(params.get("wavelength", 4.0)))
    amplitude = float(params.get("amplitude", 1.0))
    ch = str(params.get("ch_type", "motor_x"))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        phase = t * speed - seq_i / wavelength
        ef.values[orig_i][ch] = _clamp_i(128.0 + amplitude * 127.0 * math.sin(2.0 * math.pi * phase))


def _motor_rotation_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    wave_speed = float(params.get("wave_speed", 0.5))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        ef.values[orig_i]["motor_x"] = _clamp_i(128.0 + 127.0 * math.sin(2.0 * math.pi * (t * speed)))
        ef.values[orig_i]["motor_y"] = _clamp_i(
            128.0 + 127.0 * math.cos(2.0 * math.pi * (t * speed - progress * wave_speed * 4.0))
        )


def _motor_bounce_v27(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.5))
    elasticity = float(params.get("elasticity", 3.0))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        delay = seq_i / max(1, n) * 0.5
        phase = (t * speed - delay) % 1.0
        if phase < 0.5:
            val = phase / 0.5
        else:
            bp = (phase - 0.5) / 0.5
            val = abs(math.sin(bp * math.pi * elasticity)) * (1.0 - bp)
        ef.values[orig_i][ch] = _clamp_i(val * 255.0)


def _motor_comb_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    teeth = max(2, int(params.get("teeth", 4)))
    duty = float(params.get("duty", 0.5))
    ch = str(params.get("ch_type", "motor_x"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = seq_i / max(1, n - 1)
        ef.values[orig_i][ch] = 255 if ((progress * teeth - t * speed) % 1.0) < duty else 0


def _motor_dual_dragon_opposite(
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
    half = n // 2
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        if seq_i < half:
            progress = seq_i / max(1, half - 1)
            phase = t * speed - progress * 2.0
        else:
            progress = (n - 1 - seq_i) / max(1, half - 1)
            phase = t * speed - progress * 2.0 + 0.5
        ef.values[orig_i][ch] = _clamp_i(128.0 + amplitude * 127.0 * math.sin(2.0 * math.pi * phase))


def _motor_cross_five(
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
        group = seq_i // 5
        direction = 1.0 if (seq_i % 5) < 3 else -1.0
        phase = t * speed + group * 0.25
        ef.values[orig_i][ch] = _clamp_i(128.0 + direction * amplitude * 127.0 * math.sin(2.0 * math.pi * phase))


# ── v31 (7 live presets) ─────────────────────────────────────────────────────


def _pump_matrix_scan_line(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    width = max(1e-6, float(params.get("width", 1.5)))
    direction = str(params.get("direction", "horizontal"))
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    n = len(sorted_fx)
    if n == 0:
        return
    rows = max(1, (n + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        if direction == "horizontal":
            dist = abs(row - ((t * speed * rows) % rows))
        elif direction == "vertical":
            dist = abs(col - ((t * speed * cols) % cols))
        else:
            dist = abs(row + col - ((t * speed * (rows + cols)) % (rows + cols)))
        v = max(0.0, 1.0 - dist / width)
        ef.values[orig_i]["level"] = _clamp_i(lo + v * (hi - lo))


def _pump_matrix_noise(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    n = len(sorted_fx)
    if n == 0:
        return
    rows = max(1, (n + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        x = col / cols + t * speed * 0.3
        y = row / rows + t * speed * 0.2
        v = (
            math.sin(x * 7.3 + t * speed) * math.cos(y * 5.1 + t * speed * 0.7)
            + math.sin(x * 3.1 + y * 4.7 + t * speed * 1.3) * 0.5
            + math.sin(x * 11.3 - y * 8.9 + t * speed * 0.5) * 0.25
        ) / 1.75
        ef.values[orig_i]["level"] = _clamp_i(lo + (v * 0.5 + 0.5) * (hi - lo))


def _pump_matrix_rotate_scan(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    width = max(1e-6, float(params.get("width", 0.3)))
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    n = len(sorted_fx)
    if n == 0:
        return
    rows = max(1, (n + cols - 1) // cols)
    cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
    angle = t * speed * 2.0 * math.pi
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        diff = (math.atan2(row - cy, col - cx) - angle) % (2.0 * math.pi)
        if diff > math.pi:
            diff = 2.0 * math.pi - diff
        v = max(0.0, 1.0 - diff / (width * math.pi))
        ef.values[orig_i]["level"] = _clamp_i(lo + v * (hi - lo))


def _pump_matrix_surge(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    freq = float(params.get("freq", 3.0))
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    n = len(sorted_fx)
    if n == 0:
        return
    rows = max(1, (n + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        wave = math.sin(col / cols * freq * 2.0 * math.pi - t * speed * 2.0 * math.pi)
        dist = abs(row - ((wave + 1.0) / 2.0 * rows))
        ef.values[orig_i]["level"] = _clamp_i(lo + max(0.0, 1.0 - dist / 1.5) * (hi - lo))


def _pump_matrix_checker_breath(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    if not sorted_fx:
        return
    v1 = _sine(t * speed)
    v2 = 1.0 - v1
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        v = v1 if (row + col) % 2 == 0 else v2
        ef.values[orig_i]["level"] = _clamp_i(lo + v * (hi - lo))


def _pump_matrix_row_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    freq = float(params.get("freq", 2.0))
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    n = len(sorted_fx)
    if n == 0:
        return
    rows = max(1, (n + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        v = _sine((seq_i // cols) / rows * freq - t * speed)
        ef.values[orig_i]["level"] = _clamp_i(lo + v * (hi - lo))


def _pump_matrix_double_helix(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    n = len(sorted_fx)
    if n == 0:
        return
    rows = max(1, (n + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        p1 = (col / cols * 4.0 * math.pi - row / rows * 4.0 * math.pi - t * speed * 2.0 * math.pi) % (2.0 * math.pi)
        v = max(0.0, math.cos(p1), 0.0, math.cos(p1 + math.pi))
        ef.values[orig_i]["level"] = _clamp_i(lo + v * (hi - lo))


_V25_V27_V31_DISPATCH: dict[str, LegacyComputeFn] = {
    "motor_cross_wave_v25": _motor_cross_wave,
    "motor_cross_open_close_v25": _motor_cross_open_close,
    "motor_sine_wave_v25": _motor_sine_wave,
    "motor_triangle_wave_v25": _motor_triangle_wave,
    "motor_sawtooth_wave_v25": _motor_sawtooth_wave,
    "motor_compound_wave_v25": _motor_compound_wave,
    "motor_bird_wings_v25": _motor_bird_wings,
    "motor_willow_breeze_v25": _motor_willow_breeze,
    "motor_peacock_fan_v25": _motor_peacock_fan,
    "motor_butterfly_v25": _motor_butterfly,
    "motor_phoenix_v25": _motor_phoenix,
    "motor_swan_lake_v25": _motor_swan_lake,
    "motor_ocean_wave_v25": _motor_ocean_wave,
    "motor_elastic_bounce_v25": _motor_elastic_bounce_v25,
    "motor_breath_layer_v25": _motor_breath_layer,
    "motor_lissajous_v25": _motor_lissajous,
    "motor_spiral_rise_v25": _motor_spiral_rise,
    "motor_pendulum_damped_v25": _motor_pendulum_damped,
    "motor_chorus_sync_v25": _motor_chorus_sync,
    "light_breath_curves_v25": _light_breath_curves,
    "pump_matrix_plasma_v27": _pump_matrix_plasma_v27,
    "pump_matrix_interference_v27": _pump_matrix_interference,
    "pump_matrix_vortex_v27": _pump_matrix_vortex,
    "pump_matrix_checker_wave_v27": _pump_matrix_checker_wave,
    "pump_matrix_twill_v27": _pump_matrix_twill,
    "pump_matrix_dual_source_v27": _pump_matrix_dual_source,
    "pump_matrix_radial_wave_v27": _pump_matrix_radial_wave,
    "pump_matrix_diamond_v27": _pump_matrix_diamond,
    "motor_caterpillar_dragon_v27": _motor_caterpillar_dragon,
    "motor_fish_swing_v27": _motor_fish_swing,
    "motor_serpentine_v27": _motor_serpentine,
    "motor_rotation_wave_v27": _motor_rotation_wave,
    "motor_bounce_v27": _motor_bounce_v27,
    "motor_comb_wave_v27": _motor_comb_wave,
    "motor_dual_dragon_opposite_v27": _motor_dual_dragon_opposite,
    "motor_cross_five_v27": _motor_cross_five,
    "pump_matrix_scan_line_v31": _pump_matrix_scan_line,
    "pump_matrix_noise_v31": _pump_matrix_noise,
    "pump_matrix_rotate_scan_v31": _pump_matrix_rotate_scan,
    "pump_matrix_surge_v31": _pump_matrix_surge,
    "pump_matrix_checker_breath_v31": _pump_matrix_checker_breath,
    "pump_matrix_row_wave_v31": _pump_matrix_row_wave,
    "pump_matrix_double_helix_v31": _pump_matrix_double_helix,
}


def build_v25_v27_v31_presets() -> list[tuple[EffectPreset, LegacyComputeFn]]:
    """Build all 43 live v25, v27, and v31 effect preset pairs."""
    return [(LEGACY_218_PRESETS[pid], fn) for pid, fn in _V25_V27_V31_DISPATCH.items()]
