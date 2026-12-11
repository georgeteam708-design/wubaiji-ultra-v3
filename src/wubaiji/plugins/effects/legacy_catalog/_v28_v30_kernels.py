"""Legacy v28 and v30 effect compute kernels."""

from __future__ import annotations

import math
from typing import Any

from wubaiji.plugins.effects.legacy_catalog._base import EffectFrame, clamp01, det_rand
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
    ease_out as _ease_out,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    hash_f as _hash_f,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    sine_01 as _sine,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    sine_raw as _sine_raw,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    triangle_01 as _triangle,
)
from wubaiji.plugins.effects.legacy_catalog._v26_kernels import (
    _hsv_float,
    _square,
)


def _pump_matrix_zigzag(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    freq = float(params.get("freq", 3.0))
    ch = str(params.get("ch_type", "pump"))
    lo, hi = int(params.get("lo", 30)), int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        x = (col / max(1, cols - 1)) if row % 2 == 0 else (1.0 - col / max(1, cols - 1))
        ef.values[orig_i][ch] = _clamp_i(lo + _triangle(x * freq - t * speed) * (hi - lo))


def _pump_matrix_concentric_sq(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    ch = str(params.get("ch_type", "pump"))
    lo, hi = int(params.get("lo", 30)), int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = max(abs((seq_i % cols) - cx), abs((seq_i // cols) - cy))
        ef.values[orig_i][ch] = _clamp_i(lo + _sine((dist - t * speed) * 0.5) * (hi - lo))


def _pump_matrix_diagonal(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    freq = float(params.get("freq", 2.0))
    ch = str(params.get("ch_type", "pump"))
    lo, hi = int(params.get("lo", 30)), int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        d = ((seq_i % cols) / max(1, cols - 1) + (seq_i // cols) / max(1, rows - 1)) * 0.5
        ef.values[orig_i][ch] = _clamp_i(lo + _sine(d * freq - t * speed) * (hi - lo))


def _pump_matrix_plaid(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.3))
    h_freq, v_freq = float(params.get("h_freq", 2.0)), float(params.get("v_freq", 2.0))
    ch = str(params.get("ch_type", "pump"))
    lo, hi = int(params.get("lo", 30)), int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        h = _sine_raw((seq_i % cols) / max(1, cols - 1) * h_freq - t * speed)
        v = _sine_raw((seq_i // cols) / max(1, rows - 1) * v_freq - t * speed * 0.7)
        ef.values[orig_i][ch] = _clamp_i(lo + ((h * v) * 0.5 + 0.5) * (hi - lo))


def _pump_matrix_plasma_v28(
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
    ch = str(params.get("ch_type", "pump"))
    lo, hi = int(params.get("lo", 30)), int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        x = (seq_i % cols) / max(1, cols - 1) * scale
        y = (seq_i // cols) / max(1, rows - 1) * scale
        p1 = _sine_raw(x + t * speed)
        p2 = _sine_raw(y + t * speed * 0.8)
        p3 = _sine_raw((x + y) * 0.7 + t * speed * 1.2)
        cx = x + 0.5 * _sine_raw(t * speed * 0.3)
        cy = y + 0.5 * _sine_raw(t * speed * 0.4)
        p4 = _sine_raw(math.sqrt(cx * cx + cy * cy + 0.001) * 2.0 - t * speed)
        ef.values[orig_i][ch] = _clamp_i(lo + (((p1 + p2 + p3 + p4) / 4.0) * 0.5 + 0.5) * (hi - lo))


def _pump_matrix_beat_explosion(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 2.0))
    ch = str(params.get("ch_type", "pump"))
    lo, hi = int(params.get("lo", 30)), int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
    beat_phase = (t * speed) % 1.0
    wave_r = beat_phase * (_dist(0, 0, cx, cy) + 1.0) * 1.5
    decay = math.exp(-beat_phase * 3.0)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ring = max(0.0, 1.0 - abs(_dist(seq_i % cols, seq_i // cols, cx, cy) - wave_r) / 1.5)
        ef.values[orig_i][ch] = _clamp_i(lo + ring * decay * (hi - lo))


def _pump_matrix_fan_scan(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    beam_width = float(params.get("beam_width", 0.4))
    ch = str(params.get("ch_type", "pump"))
    lo, hi = int(params.get("lo", 30)), int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
    scan_angle = (t * speed * 2.0 * math.pi) % (2.0 * math.pi)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        angle = math.atan2((seq_i // cols) - cy, (seq_i % cols) - cx) % (2.0 * math.pi)
        diff = abs(angle - scan_angle)
        diff = min(diff, 2.0 * math.pi - diff)
        ef.values[orig_i][ch] = _clamp_i(lo + max(0.0, 1.0 - diff / (beam_width * math.pi)) * (hi - lo))


def _pump_matrix_water_spread(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.2))
    num_sources = max(1, int(params.get("num_sources", 2)))
    ch = str(params.get("ch_type", "pump"))
    lo, hi = int(params.get("lo", 30)), int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    sources = [
        (
            (0.5 + 0.4 * math.cos(2.0 * math.pi * i / num_sources + t * 0.1)) * (cols - 1),
            (0.5 + 0.4 * math.sin(2.0 * math.pi * i / num_sources + t * 0.13)) * (rows - 1),
        )
        for i in range(num_sources)
    ]
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        total = 0.0
        for sx, sy in sources:
            d = _dist(col, row, sx, sy)
            total += _sine(d * 0.8 - t * speed) * max(0.0, 1.0 - d / (cols + rows) * 2.0)
        ef.values[orig_i][ch] = _clamp_i(lo + clamp01(total / num_sources) * (hi - lo))


def _pump_matrix_double_spiral(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.4))
    arms = max(2, int(params.get("arms", 2)))
    ch = str(params.get("ch_type", "pump"))
    lo, hi = int(params.get("lo", 30)), int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    cx, cy = (cols - 1) / 2.0, (rows - 1) / 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, seq_i % cols
        angle = math.atan2(row - cy, col - cx)
        r = _dist(col, row, cx, cy)
        best = max(
            _sine((angle - r * 0.8 - t * speed * 2.0 * math.pi + arm * 2.0 * math.pi / arms) / (2.0 * math.pi))
            for arm in range(arms)
        )
        ef.values[orig_i][ch] = _clamp_i(lo + best * (hi - lo))


def _pump_matrix_wave_stack(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    layers = max(1, int(params.get("layers", 3)))
    ch = str(params.get("ch_type", "pump"))
    lo, hi = int(params.get("lo", 30)), int(params.get("hi", 255))
    cols = max(1, int(params.get("cols", 4)))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        x = (seq_i % cols) / max(1, cols - 1)
        y = (seq_i // cols) / max(1, rows - 1)
        total = sum(
            _sine(
                (x * math.cos(math.pi * i / layers) + y * math.sin(math.pi * i / layers)) * (1.0 + i * 1.5)
                - t * speed * (1.0 + i * 0.3)
            )
            / layers
            for i in range(layers)
        )
        ef.values[orig_i][ch] = _clamp_i(lo + total * (hi - lo))


def _light_bidirectional_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    groups = max(2, int(params.get("groups", 4)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    if n == 0:
        return
    phase = (t * speed) % 1.0
    half = n // 2
    grp_size = 1.0 / groups
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        idx = seq_i if seq_i < half else (n - 1 - seq_i)
        local = (idx / max(1, half) - phase) % 1.0
        ef.values[orig_i][ch] = _clamp_i(hi if local < grp_size else lo)


def _light_center_expand(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    groups = max(2, int(params.get("groups", 4)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    if n == 0:
        return
    phase = (t * speed) % 1.0
    center = n / 2.0
    grp_size = 1.0 / groups
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        local = (abs(seq_i - center) / center - phase) % 1.0
        ef.values[orig_i][ch] = _clamp_i(hi if local < grp_size else lo)


def _light_random_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 2.0))
    density = float(params.get("density", 0.3))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    if n == 0:
        return
    seed = int(t * speed * 10)
    k = max(1, int(n * density))
    # Deterministic Fisher-Yates subset using det_rand (zero global RNG mutation, Ruff S311 compliant)
    indices = list(range(n))
    for i in range(min(k, n)):
        j = i + int(det_rand(seed * 97.0 + i * 13.0) * (n - i)) % (n - i)
        indices[i], indices[j] = indices[j], indices[i]
    active = set(indices[:k])
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = _clamp_i(hi if seq_i in active else lo)


def _light_pulse_strobe(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 4.0))
    duty = float(params.get("duty", 0.3))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    val = _clamp_i(hi if ((t * speed) % 1.0) < duty else lo)
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _light_alternate_strobe(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 3.0))
    groups = max(2, int(params.get("groups", 2)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    phase = int(t * speed) % groups
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = _clamp_i(hi if (seq_i % groups) == phase else lo)


def _light_rainbow_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    cycles = float(params.get("cycles", 1.0))
    n = len(sorted_fx)
    if n == 0:
        return
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        r, g, b = _hsv_float((seq_i / n * cycles + t * speed) % 1.0, 1.0, 1.0)
        ef.values[orig_i]["R"] = _clamp_i(r * 255.0)
        ef.values[orig_i]["G"] = _clamp_i(g * 255.0)
        ef.values[orig_i]["B"] = _clamp_i(b * 255.0)


def _motor_delay_array(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    delay = float(params.get("delay", 0.2))
    amplitude = float(params.get("amplitude", 80.0))
    center = float(params.get("center", 128.0))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i]["motor_x"] = _clamp_i(center + amplitude * _sine_raw(t * speed - seq_i * delay))


def _motor_mirror_dragon(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    amplitude = float(params.get("amplitude", 80.0))
    center = float(params.get("center", 128.0))
    n = len(sorted_fx)
    half = n // 2
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        idx = seq_i if seq_i < half else (n - 1 - seq_i)
        phase = idx / max(1, half) - t * speed
        ef.values[orig_i]["motor_x"] = _clamp_i(center + amplitude * _sine_raw(phase * 2.0 * math.pi))


def _motor_segment_dragon(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    segments = max(2, int(params.get("segments", 3)))
    amplitude = float(params.get("amplitude", 80.0))
    center = float(params.get("center", 128.0))
    n = len(sorted_fx)
    if n == 0:
        return
    seg_size = max(1, n // segments)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        seg = seq_i // seg_size
        local = (seq_i % seg_size) / seg_size
        ef.values[orig_i]["motor_x"] = _clamp_i(
            center + amplitude * _sine_raw((local - t * speed + seg / segments) * 2.0 * math.pi)
        )


def _motor_dual_axis_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    x_amp = float(params.get("x_amplitude", 60.0))
    y_amp = float(params.get("y_amplitude", 60.0))
    phase_diff = float(params.get("phase_diff", 0.25))
    center = float(params.get("center", 128.0))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        px = seq_i / n - t * speed
        ef.values[orig_i]["motor_x"] = _clamp_i(center + x_amp * math.sin(2.0 * math.pi * px))
        ef.values[orig_i]["motor_y"] = _clamp_i(center + y_amp * math.sin(2.0 * math.pi * (px + phase_diff)))


def _motor_elastic_bounce_v28(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    amplitude = float(params.get("amplitude", 80.0))
    elasticity = float(params.get("elasticity", 3.0))
    center = float(params.get("center", 128.0))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        phase = (t * speed + seq_i / max(1, n)) % 1.0
        if phase < 0.5:
            raw = 1.0 - 2.0 * phase
        else:
            raw = abs(math.sin((phase - 0.5) * elasticity * math.pi)) * (1.0 - phase) * 2.0
        ef.values[orig_i]["motor_x"] = _clamp_i(center + amplitude * (raw * 2.0 - 1.0))


# ── v30 (27 live presets) ────────────────────────────────────────────────────


def _light_sawtooth_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 2.0))
    width = float(params.get("width", 0.3))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        phase = (seq_i / n - t * speed) % 1.0
        v = (phase / width) if phase < width else (1.0 - (phase - width) / (1.0 - width))
        ef.values[orig_i][ch] = _clamp_i(lo + v * (hi - lo))


def _light_bounce_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.5))
    width = max(1e-6, float(params.get("width", 0.15)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    pos = (t * speed) % 2.0
    if pos > 1.0:
        pos = 2.0 - pos
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = abs(seq_i / n - pos)
        dist = min(dist, 1.0 - dist)
        ef.values[orig_i][ch] = _clamp_i(lo + max(0.0, 1.0 - dist / width) * (hi - lo))


def _light_accel_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    accel = max(1e-6, float(params.get("accel", 2.0)))
    width = max(1e-6, float(params.get("width", 0.12)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    pos = ((t * speed) % 1.0) ** (1.0 / accel)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = abs(seq_i / n - pos)
        dist = min(dist, 1.0 - dist)
        ef.values[orig_i][ch] = _clamp_i(lo + max(0.0, 1.0 - dist / width) * (hi - lo))


def _light_dual_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 2.0))
    width = max(1e-6, float(params.get("width", 0.12)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    pos1 = (t * speed) % 1.0
    pos2 = 1.0 - pos1
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / n
        d1 = min(abs(p - pos1), 1.0 - abs(p - pos1))
        d2 = min(abs(p - pos2), 1.0 - abs(p - pos2))
        v = max(0.0, 1.0 - d1 / width, 0.0, 1.0 - d2 / width)
        ef.values[orig_i][ch] = _clamp_i(lo + v * (hi - lo))


def _light_triple_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 2.0))
    width = max(1e-6, float(params.get("width", 0.1)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / n
        v = 0.0
        for k in range(3):
            pos = (t * speed + k / 3.0) % 1.0
            d = min(abs(p - pos), 1.0 - abs(p - pos))
            v = max(v, 0.0, 1.0 - d / width)
        ef.values[orig_i][ch] = _clamp_i(lo + v * (hi - lo))


def _light_staircase_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    steps = max(2, int(params.get("steps", 4)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    active = int((t * speed * steps) % steps) % steps
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        v = 1.0 if int(seq_i / n * steps) <= active else 0.1
        ef.values[orig_i][ch] = _clamp_i(lo + v * (hi - lo))


def _light_comet_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 2.0))
    tail = max(1e-6, float(params.get("tail", 0.3)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    pos = (t * speed) % 1.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        diff = (pos - seq_i / n) % 1.0
        v = (1.0 - diff / tail) if diff < tail else 0.0
        ef.values[orig_i][ch] = _clamp_i(lo + v * (hi - lo))


def _light_dual_comet(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 2.0))
    tail = max(1e-6, float(params.get("tail", 0.25)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    pos1 = (t * speed) % 1.0
    pos2 = (1.0 - t * speed) % 1.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / n
        d1, d2 = (pos1 - p) % 1.0, (pos2 - p) % 1.0
        v1 = max(0.0, 1.0 - d1 / tail) if d1 < tail else 0.0
        v2 = max(0.0, 1.0 - d2 / tail) if d2 < tail else 0.0
        ef.values[orig_i][ch] = _clamp_i(lo + max(v1, v2) * (hi - lo))


def _light_dual_freq_breath(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    f1, f2 = float(params.get("freq1", 0.5)), float(params.get("freq2", 1.3))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    val = _clamp_i(lo + ((_sine(t * f1) + _sine(t * f2)) / 2.0) * (hi - lo))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _light_triple_freq_breath(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    f1, f2, f3 = float(params.get("freq1", 0.5)), float(params.get("freq2", 1.3)), float(params.get("freq3", 2.1))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    val = _clamp_i(lo + ((_sine(t * f1) + _sine(t * f2) + _sine(t * f3)) / 3.0) * (hi - lo))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _light_asymm_breath(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    rise_ratio = max(1e-6, min(1.0 - 1e-6, float(params.get("rise_ratio", 0.2))))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    phase = (t * speed) % 1.0
    v = (
        _ease_out(phase / rise_ratio)
        if phase < rise_ratio
        else (1.0 - _ease_in_out((phase - rise_ratio) / (1.0 - rise_ratio)))
    )
    val = _clamp_i(lo + v * (hi - lo))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _light_pulse_burst_breath(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    pulses = max(1, int(params.get("pulses", 3)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    phase = (t * speed) % 1.0
    v = _sine(((phase / 0.6 * pulses) % 1.0) * 0.5) if phase < 0.6 else 0.0
    val = _clamp_i(lo + v * (hi - lo))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _light_group_breath(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    groups = max(2, int(params.get("groups", 2)))
    offset = float(params.get("offset", 0.5))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        v = _sine(t * speed + (seq_i % groups) / groups * offset)
        ef.values[orig_i][ch] = _clamp_i(lo + v * (hi - lo))


def _light_random_phase_breath(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        v = _sine(t * speed + _hash_f(seq_i * 1234))
        ef.values[orig_i][ch] = _clamp_i(lo + v * (hi - lo))


def _light_random_strobe(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    freq = float(params.get("freq", 5.0))
    density = float(params.get("density", 0.3))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        seed = int(t * freq + seq_i * 0.7) + seq_i * 1000
        ef.values[orig_i][ch] = _clamp_i(hi if _hash_f(seed) < density else lo)


def _light_group_strobe(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    freq = float(params.get("freq", 4.0))
    groups = max(2, int(params.get("groups", 2)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    active_group = int(((t * freq) % 1.0) * groups)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = _clamp_i(hi if (seq_i % groups) == active_group else lo)


def _light_rhythm_strobe(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    bpm = float(params.get("bpm", 120.0))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    bp = (t * bpm / 60.0) % 1.0
    v = 1.0 if bp < 0.1 else ((1.0 - (bp - 0.1) / 0.1) if bp < 0.2 else 0.0)
    val = _clamp_i(lo + v * (hi - lo))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _light_strobe_sequence(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    f_lo, f_hi = float(params.get("freq_lo", 2.0)), float(params.get("freq_hi", 10.0))
    cycle = max(1e-6, float(params.get("cycle", 4.0)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    freq = f_lo + (f_hi - f_lo) * ((t / cycle) % 1.0)
    val = _clamp_i(lo + _square(t * freq) * (hi - lo))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _light_sine_level(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    freq = float(params.get("freq", 2.0))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = _clamp_i(lo + _sine(seq_i / n * freq - t * speed) * (hi - lo))


def _light_multi_gradient(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    segments = max(2, int(params.get("segments", 4)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = _clamp_i(lo + _triangle((seq_i / n * segments - t * speed) % 1.0) * (hi - lo))


def _light_brightness_stair(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    steps = max(2, int(params.get("steps", 8)))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        v = int(seq_i / n * steps) / (steps - 1)
        ef.values[orig_i][ch] = _clamp_i(lo + ((v - t * speed) % 1.0) * (hi - lo))


def _light_center_gradient(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = len(sorted_fx)
    pulse = _sine(t * speed)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        v = (1.0 - abs(seq_i / n - 0.5) * 2.0) * pulse
        ef.values[orig_i][ch] = _clamp_i(lo + v * (hi - lo))


def _light_color_sequence_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    n = len(sorted_fx)
    if n == 0:
        return
    colors = (
        (255, 0, 0),
        (255, 128, 0),
        (255, 255, 0),
        (0, 255, 0),
        (0, 255, 255),
        (0, 0, 255),
        (128, 0, 255),
        (255, 0, 255),
    )
    nc = len(colors)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        phase = (seq_i / n - t * speed) % 1.0
        ci = int(phase * nc) % nc
        ci2 = (ci + 1) % nc
        frac = (phase * nc) % 1.0
        ef.values[orig_i]["R"] = _clamp_i(int(colors[ci][0] * (1.0 - frac) + colors[ci2][0] * frac))
        ef.values[orig_i]["G"] = _clamp_i(int(colors[ci][1] * (1.0 - frac) + colors[ci2][1] * frac))
        ef.values[orig_i]["B"] = _clamp_i(int(colors[ci][2] * (1.0 - frac) + colors[ci2][2] * frac))


def _light_color_breath_cycle(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.3))
    if not sorted_fx:
        return
    colors = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (0, 255, 255), (255, 0, 255))
    nc = len(colors)
    phase = (t * speed) % 1.0
    ci = int(phase * nc) % nc
    ci2 = (ci + 1) % nc
    frac = (phase * nc) % 1.0
    breath = _sine(t * speed * nc)
    r = _clamp_i(int((colors[ci][0] * (1.0 - frac) + colors[ci2][0] * frac) * breath))
    g = _clamp_i(int((colors[ci][1] * (1.0 - frac) + colors[ci2][1] * frac) * breath))
    b = _clamp_i(int((colors[ci][2] * (1.0 - frac) + colors[ci2][2] * frac) * breath))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i]["R"], ef.values[orig_i]["G"], ef.values[orig_i]["B"] = r, g, b


def _light_color_group_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    group_size = max(1, int(params.get("group_size", 3)))
    colors = ((255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (0, 255, 255), (255, 0, 255))
    nc = len(colors)
    offset = int(t * speed * group_size) % (nc * group_size)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        r, g, b = colors[((seq_i + offset) // group_size) % nc]
        ef.values[orig_i]["R"], ef.values[orig_i]["G"], ef.values[orig_i]["B"] = r, g, b


def _light_dual_color_strobe(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    freq = float(params.get("freq", 4.0))
    if ((t * freq) % 1.0) < 0.5:
        r, g, b = int(params.get("r1", 255)), int(params.get("g1", 0)), int(params.get("b1", 0))
    else:
        r, g, b = int(params.get("r2", 0)), int(params.get("g2", 0)), int(params.get("b2", 255))
    rc, gc, bc = _clamp_i(r), _clamp_i(g), _clamp_i(b)
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i]["R"], ef.values[orig_i]["G"], ef.values[orig_i]["B"] = rc, gc, bc


def _light_color_random_jump(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    freq = float(params.get("freq", 2.0))
    colors = (
        (255, 0, 0),
        (255, 128, 0),
        (255, 255, 0),
        (0, 255, 0),
        (0, 255, 128),
        (0, 255, 255),
        (0, 128, 255),
        (0, 0, 255),
        (128, 0, 255),
        (255, 0, 255),
        (255, 255, 255),
    )
    nc = len(colors)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        seed = int(t * freq) + seq_i * 100
        r, g, b = colors[int(_hash_f(seed) * nc) % nc]
        ef.values[orig_i]["R"], ef.values[orig_i]["G"], ef.values[orig_i]["B"] = r, g, b
