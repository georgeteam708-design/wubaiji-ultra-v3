"""Legacy v22, v24, and v33 effect preset implementations (47 live presets, zero Qt)."""

from __future__ import annotations

import math
from typing import Any

from wubaiji.plugins.effects.legacy_catalog._base import (
    EffectFrame,
    EffectPreset,
    LegacyComputeFn,
    clamp01,
    det_rand,
    smooth01,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    clamp_i as _clamp_i,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    clamp_r as _clamp_r,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    ease_in_out_raw as _ease_in_out,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    hash01_lcg as _hash01,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    triangle_01 as _triangle,
)
from wubaiji.plugins.effects.legacy_catalog._v22_v35_meta import LEGACY_218_PRESETS
from wubaiji.plugins.effects.registry import WAVE_FUNCS


def _ease_in_out_cubic(t: float) -> float:
    if t < 0.5:
        return 4.0 * t * t * t
    return 1.0 - (-2.0 * t + 2.0) ** 3 / 2.0


# ── v22 (21 live presets) ────────────────────────────────────────────────────


def _dynamic_crescendo(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    period = max(1e-6, float(params.get("period", 8.0)))
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    ch = str(params.get("ch_type", "dimmer"))
    mode = str(params.get("mode", "渐强渐弱"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        delay = seq_i / max(1, n) * 0.1
        local_phase = ((t - delay) % period) / period
        if mode == "渐强":
            local_env = local_phase
        elif mode == "渐弱":
            local_env = 1.0 - local_phase
        else:
            local_env = (math.sin(local_phase * 2.0 * math.pi - math.pi / 2.0) + 1.0) / 2.0
        local_env = _ease_in_out_cubic(max(0.0, min(1.0, local_env)))
        ef.values[orig_i][ch] = _clamp_i(lo + local_env * (hi - lo))


def _dynamic_velocity(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    bpm = max(1e-6, float(params.get("bpm", 120.0)))
    attack = max(1e-6, float(params.get("attack", 0.05)))
    decay = max(1e-6, float(params.get("decay", 0.3)))
    velocity = int(params.get("velocity", 255))
    base = int(params.get("base", 20))
    ch = str(params.get("ch_type", "dimmer"))
    beat_period = 60.0 / bpm
    beat_phase = (t % beat_period) / beat_period
    if beat_phase < attack:
        env = beat_phase / attack
    elif beat_phase < attack + decay:
        env = 1.0 - (beat_phase - attack) / decay * 0.7
    else:
        env = 0.3 * (1.0 - (beat_phase - attack - decay) / max(1e-6, 1.0 - attack - decay))
    env = max(0.0, min(1.0, env))
    val = _clamp_i(base + env * (velocity - base))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _dynamic_bpm_divider(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    bpm = max(1e-6, float(params.get("bpm", 120.0)))
    divider = max(1, int(params.get("divider", 2)))
    hi = int(params.get("hi", 255))
    lo = int(params.get("lo", 0))
    ch = str(params.get("ch_type", "dimmer"))
    n = len(sorted_fx)
    beat_period = 60.0 / bpm * divider
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        phase_offset = seq_i / max(1, n) * beat_period / divider
        local_phase = ((t + phase_offset) % beat_period) / beat_period
        v = (math.sin(local_phase * 2.0 * math.pi) + 1.0) / 2.0
        ef.values[orig_i][ch] = _clamp_i(lo + v * (hi - lo))


def _ma_fan(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del t, fdefs, fps
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    ch = str(params.get("ch_type", "dimmer"))
    curve = str(params.get("curve", "线性"))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ratio = seq_i / max(1, n - 1)
        if curve == "S曲线":
            ratio = _ease_in_out(ratio)
        elif curve == "指数":
            ratio = ratio**2
        elif curve == "对数":
            ratio = math.sqrt(ratio)
        ef.values[orig_i][ch] = _clamp_i(lo + ratio * (hi - lo))


def _delay_chain(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 2.0))
    delay_per = float(params.get("delay", 0.1))
    wave = str(params.get("wave", "Sine"))
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    ch = str(params.get("ch_type", "dimmer"))
    wave_fn = WAVE_FUNCS.get(wave, WAVE_FUNCS["Sine"])
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        local_t = t - seq_i * delay_per
        v = 0.0 if local_t < 0 else wave_fn(local_t * speed)
        ef.values[orig_i][ch] = _clamp_i(lo + v * (hi - lo))


def _random_sparkle(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs
    density = float(params.get("density", 0.2))
    fade = float(params.get("fade", 0.3))
    hi = int(params.get("hi", 255))
    lo = int(params.get("lo", 0))
    ch = str(params.get("ch_type", "dimmer"))
    frame_idx = int(t * fps)
    fade_frames = max(1, int(fade * fps))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        seed_val = int(det_rand((frame_idx // fade_frames) * 131.0 + seq_i * 17.0) * 1000.0)
        if seed_val < density * 1000.0:
            sub_phase = (frame_idx % fade_frames) / max(1.0, fade * fps)
            brightness = 1.0 - sub_phase
        else:
            brightness = 0.0
        ef.values[orig_i][ch] = _clamp_i(lo + brightness * (hi - lo))


def _heartbeat(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    bpm = max(1e-6, float(params.get("bpm", 72.0)))
    hi = int(params.get("hi", 255))
    lo = int(params.get("lo", 0))
    ch = str(params.get("ch_type", "dimmer"))
    beat_period = 60.0 / bpm
    phase = (t % beat_period) / beat_period
    if phase < 0.1:
        env = phase / 0.1
    elif phase < 0.15:
        env = 1.0 - (phase - 0.1) / 0.05 * 0.6
    elif phase < 0.25:
        env = 0.4 + (phase - 0.15) / 0.1 * 0.6
    elif phase < 0.35:
        env = 1.0 - (phase - 0.25) / 0.1
    else:
        env = 0.0
    val = _clamp_i(lo + env * (hi - lo))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _color_fire(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 3.0))
    intensity = float(params.get("intensity", 0.8))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        noise = (
            math.sin(t * speed + seq_i * 1.7) * 0.5
            + math.sin(t * speed * 1.3 + seq_i * 2.3) * 0.3
            + math.sin(t * speed * 0.7 + seq_i * 3.1) * 0.2
        )
        noise = (noise + 1.0) / 2.0 * intensity
        ef.values[orig_i]["R"] = _clamp_i(255 * noise)
        ef.values[orig_i]["G"] = _clamp_i(120 * noise * noise)
        ef.values[orig_i]["B"] = _clamp_i(30 * noise * noise * noise)


def _color_ocean(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.8))
    depth = float(params.get("depth", 0.5))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ratio = seq_i / max(1, n - 1)
        wave = (math.sin(t * speed * 2.0 * math.pi + ratio * 4.0 * math.pi) + 1.0) / 2.0
        ef.values[orig_i]["R"] = _clamp_i(20 * (1.0 - depth))
        ef.values[orig_i]["G"] = _clamp_i(80 + 80 * wave * depth)
        ef.values[orig_i]["B"] = _clamp_i(150 + 105 * wave)


def _color_aurora(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.3))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ratio = seq_i / max(1, n - 1)
        s1 = math.sin(t * speed + ratio * 3.0) * 0.5 + 0.5
        s2 = math.sin(t * speed * 0.7 + ratio * 5.0 + 1.0) * 0.5 + 0.5
        s3 = math.sin(t * speed * 1.3 + ratio * 2.0 + 2.0) * 0.5 + 0.5
        ef.values[orig_i]["R"] = _clamp_i(50 * s1 + 30 * s3)
        ef.values[orig_i]["G"] = _clamp_i(200 * s2 + 55 * s1)
        ef.values[orig_i]["B"] = _clamp_i(100 * s3 + 155 * s2)


def _color_sunrise(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    period = max(1e-6, float(params.get("period", 10.0)))
    phase = (t % period) / period
    p = phase * 2.0 if phase < 0.5 else (1.0 - phase) * 2.0
    p = _ease_in_out(p)
    r = _clamp_i(80 + 175 * p)
    g = _clamp_i(20 + 235 * p * p)
    b = _clamp_i(10 + 245 * p * p * p)
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i]["R"] = r
        ef.values[orig_i]["G"] = g
        ef.values[orig_i]["B"] = b


def _pos_heart(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    size = float(params.get("size", 0.8))
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        offset = seq_i / max(1, n) * 0.3
        angle = (t * speed + offset) * 2.0 * math.pi
        x = 16.0 * math.sin(angle) ** 3
        y = 13.0 * math.cos(angle) - 5.0 * math.cos(2.0 * angle) - 2.0 * math.cos(3.0 * angle) - math.cos(4.0 * angle)
        ef.values[orig_i]["motor_x"] = _clamp_i((x / 32.0 * size + 0.5) * 255.0)
        ef.values[orig_i]["motor_y"] = _clamp_i((y / 32.0 * size + 0.5) * 255.0)


def _pos_random_walk(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        x = (
            math.sin(t * speed * 1.0 + seq_i * 7.3) * 0.3
            + math.sin(t * speed * 2.3 + seq_i * 3.1) * 0.2
            + math.sin(t * speed * 0.7 + seq_i * 11.7) * 0.15
            + 0.5
        )
        y = (
            math.sin(t * speed * 1.3 + seq_i * 5.7) * 0.3
            + math.sin(t * speed * 1.7 + seq_i * 9.3) * 0.2
            + math.sin(t * speed * 0.5 + seq_i * 13.1) * 0.15
            + 0.5
        )
        ef.values[orig_i]["motor_x"] = _clamp_i(x * 255.0)
        ef.values[orig_i]["motor_y"] = _clamp_i(y * 255.0)


def _pos_linear_scan(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    axis = str(params.get("axis", "X轴"))
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    n = len(sorted_fx)
    phase = (t * speed) % 1.0
    ch = "motor_x" if axis == "X轴" else "motor_y"
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        offset = seq_i / max(1, n) * 0.2
        local_val = int(lo + (math.sin((phase + offset) * 2.0 * math.pi) + 1.0) / 2.0 * (hi - lo))
        ef.values[orig_i][ch] = _clamp_i(local_val)


def _combo_breathe_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    breathe_speed = float(params.get("breathe_speed", 0.5))
    chase_speed = float(params.get("chase_speed", 3.0))
    mix = float(params.get("mix", 0.5))
    hi = int(params.get("hi", 255))
    ch = str(params.get("ch_type", "dimmer"))
    breathe = (math.sin(t * breathe_speed * 2.0 * math.pi) + 1.0) / 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        chase_phase = (t * chase_speed + seq_i * 0.2) % 1.0
        chase = max(0.0, 1.0 - chase_phase * 3.0) if chase_phase < 0.33 else 0.0
        combined = breathe * (1.0 - mix) + chase * mix
        ef.values[orig_i][ch] = _clamp_i(combined * hi)


def _strobe_duty(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    freq = float(params.get("freq", 10.0))
    duty = float(params.get("duty", 0.1))
    hi = int(params.get("hi", 255))
    lo = int(params.get("lo", 0))
    ch = str(params.get("ch_type", "dimmer"))
    phase = (t * freq) % 1.0
    val = hi if phase < duty else lo
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _strobe_ramp(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    freq_lo = float(params.get("freq_lo", 2.0))
    freq_hi = float(params.get("freq_hi", 20.0))
    period = max(1e-6, float(params.get("period", 4.0)))
    hi = int(params.get("hi", 255))
    lo = int(params.get("lo", 0))
    ch = str(params.get("ch_type", "dimmer"))
    ramp = (t % period) / period
    freq = freq_lo + ramp * (freq_hi - freq_lo)
    phase = (t * freq) % 1.0
    val = hi if phase < 0.5 else lo
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _staircase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    steps = max(1, int(params.get("steps", 8)))
    speed = float(params.get("speed", 1.0))
    hi = int(params.get("hi", 255))
    lo = int(params.get("lo", 0))
    ch = str(params.get("ch_type", "dimmer"))
    current_step = int(t * speed) % steps
    val = _clamp_i(lo + current_step / max(1, steps - 1) * (hi - lo))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _mirror_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 1.0))
    wave = str(params.get("wave", "Sine"))
    hi = int(params.get("hi", 255))
    lo = int(params.get("lo", 0))
    ch = str(params.get("ch_type", "dimmer"))
    wave_fn = WAVE_FUNCS.get(wave, WAVE_FUNCS["Sine"])
    n = len(sorted_fx)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        mirror_pos = abs(2.0 * seq_i / max(1, n - 1) - 1.0)
        v = wave_fn(t * speed + mirror_pos * 0.5)
        ef.values[orig_i][ch] = _clamp_i(lo + v * (hi - lo))


def _bounce_ball(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 2.0))
    gravity = float(params.get("gravity", 0.8))
    hi = int(params.get("hi", 255))
    ch = str(params.get("ch_type", "dimmer"))
    n = len(sorted_fx)
    if speed <= 1e-6:
        pos = 0.0
    else:
        period = 1.0 / speed
        cycle_t = t % (period * 4.0)
        bounce_num = int(cycle_t / period)
        bounce_phase = (cycle_t % period) / period
        height = (1.0 - bounce_phase) * bounce_phase * 4.0 * (gravity**bounce_num)
        pos = height * n
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = abs(seq_i - pos) / max(1, n)
        brightness = (1.0 - dist / 0.1) if dist < 0.1 else 0.0
        ef.values[orig_i][ch] = _clamp_i(brightness * hi)


def _smooth_breathe(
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
    ch = str(params.get("ch_type", "dimmer"))
    easing = str(params.get("easing", "S曲线"))
    raw = (math.sin(t * speed * 2.0 * math.pi - math.pi / 2.0) + 1.0) / 2.0
    if easing == "S曲线":
        raw = _ease_in_out(raw)
    elif easing == "缓入缓出":
        raw = _ease_in_out_cubic(raw)
    elif easing == "指数":
        raw = raw**2.2
    val = _clamp_i(lo + raw * (hi - lo))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


# ── v24 (13 live presets) ────────────────────────────────────────────────────


def _light_skip_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    skip = max(2, int(params.get("skip", 4)))
    speed = float(params.get("speed", 1.0))
    ch = str(params.get("ch_type", "dimmer"))
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    if not sorted_fx:
        return
    active = int((t * speed * skip) % skip)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        val = hi if (seq_i % skip) == active else lo
        ef.values[orig_i][ch] = _clamp_i(val)


def _light_skip_jump(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    skip = max(2, int(params.get("skip", 4)))
    speed = float(params.get("speed", 2.0))
    ch = str(params.get("ch_type", "dimmer"))
    lo = int(params.get("lo", 0))
    hi = int(params.get("hi", 255))
    if not sorted_fx:
        return
    step = int(t * speed * skip) % (skip * 2)
    active = step % skip
    is_jump = step >= skip
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        val = (hi if seq_i % skip != active else lo) if is_jump else hi if seq_i % skip == active else lo
        ef.values[orig_i][ch] = _clamp_i(val)


def _light_color_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    n = len(sorted_fx)
    if n == 0:
        return
    colors = (
        (255, 0, 0),
        (0, 255, 0),
        (0, 0, 255),
        (255, 255, 0),
        (0, 255, 255),
        (255, 0, 255),
        (255, 255, 255),
    )
    nc = len(colors)
    offset = t * speed
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ci = int(offset + seq_i * nc / max(1, n)) % nc
        r, g, b = colors[ci]
        ef.values[orig_i]["R"] = r
        ef.values[orig_i]["G"] = g
        ef.values[orig_i]["B"] = b


def _light_gradient_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.3))
    hue_range = float(params.get("hue_range", 1.0))
    n = len(sorted_fx)
    if n == 0:
        return
    offset = t * speed
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        hue = (offset + seq_i / max(1, n) * hue_range) % 1.0
        h6 = hue * 6.0
        hi_h = int(h6) % 6
        f = h6 - int(h6)
        if hi_h == 0:
            r, g, b = 1.0, f, 0.0
        elif hi_h == 1:
            r, g, b = 1.0 - f, 1.0, 0.0
        elif hi_h == 2:
            r, g, b = 0.0, 1.0, f
        elif hi_h == 3:
            r, g, b = 0.0, 1.0 - f, 1.0
        elif hi_h == 4:
            r, g, b = f, 0.0, 1.0
        else:
            r, g, b = 1.0, 0.0, 1.0 - f
        ef.values[orig_i]["R"] = _clamp_i(r * 255)
        ef.values[orig_i]["G"] = _clamp_i(g * 255)
        ef.values[orig_i]["B"] = _clamp_i(b * 255)


def _light_group_change(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    groups = max(2, int(params.get("groups", 5)))
    speed = float(params.get("speed", 0.8))
    n = len(sorted_fx)
    if n == 0:
        return
    colors = (
        (255, 0, 0),
        (0, 255, 0),
        (0, 0, 255),
        (255, 255, 0),
        (255, 0, 255),
        (0, 255, 255),
        (255, 128, 0),
    )
    nc = len(colors)
    grp_size = max(1, n // groups)
    step = int(t * speed * groups)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        grp = seq_i // grp_size
        ci = (step + grp) % nc
        r, g, b = colors[ci]
        ef.values[orig_i]["R"] = r
        ef.values[orig_i]["G"] = g
        ef.values[orig_i]["B"] = b


def _light_color_chase_start(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.5))
    direction = str(params.get("direction", "正向"))
    n = len(sorted_fx)
    if n == 0:
        return
    colors = (
        (255, 0, 0),
        (0, 255, 0),
        (0, 0, 255),
        (255, 255, 0),
        (0, 255, 255),
        (255, 0, 255),
        (255, 255, 255),
    )
    nc = len(colors)
    progress = (t * speed) % 1.0
    active_count = max(1, int(progress * n))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        idx = seq_i if direction == "正向" else (n - 1 - seq_i)
        if idx < active_count:
            r, g, b = colors[idx % nc]
        else:
            r, g, b = 0, 0, 0
        ef.values[orig_i]["R"] = r
        ef.values[orig_i]["G"] = g
        ef.values[orig_i]["B"] = b


def _motor_dual_dragon(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.3))
    ch = str(params.get("ch_type", "motor_x"))
    angle_range = float(params.get("angle_range", 80.0))
    n = len(sorted_fx)
    if n == 0:
        return
    half = n // 2
    phase = t * speed
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        delay = seq_i / max(1, half - 1) if seq_i < half else 1.0 - (seq_i - half) / max(1, n - half - 1)
        angle = math.sin(2.0 * math.pi * (phase - delay * 0.5))
        if seq_i >= half:
            angle = -angle
        ef.values[orig_i][ch] = _clamp_i(128.0 + angle * angle_range * 255.0 / 360.0)


def _motor_open_close_screen(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.2))
    ch = str(params.get("ch_type", "motor_x"))
    angle_range = float(params.get("angle_range", 80.0))
    mode = str(params.get("mode", "开屏"))
    n = len(sorted_fx)
    if n == 0:
        return
    phase = _triangle(t * speed)
    mid = n / 2.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ratio = (seq_i - mid) / mid if mid > 0 else 0.0
        if mode == "开屏":
            target = ratio * angle_range * phase
        elif mode == "合屏":
            target = ratio * angle_range * (1.0 - phase)
        elif mode == "开合":
            target = ratio * angle_range * phase
        else:
            target = ratio * angle_range * phase + math.sin(t * 10.0) * 5.0
        ef.values[orig_i][ch] = _clamp_i(128.0 + target * 255.0 / 360.0)


def _motor_seagull_swing(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.3))
    ch = str(params.get("ch_type", "motor_x"))
    angle_range = float(params.get("angle_range", 60.0))
    n = len(sorted_fx)
    if n == 0:
        return
    phase = t * speed
    mid = n // 2
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = abs(seq_i - mid) / max(1, mid)
        wing_angle = dist * angle_range
        swing = math.sin(2.0 * math.pi * (phase - dist * 0.3))
        signed = wing_angle * swing if seq_i < mid else -wing_angle * swing
        ef.values[orig_i][ch] = _clamp_i(128.0 + signed * 255.0 / 360.0)


def _motor_dual_layer(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.3))
    ch = str(params.get("ch_type", "motor_x"))
    angle_outer = float(params.get("angle_outer", 80.0))
    angle_inner = float(params.get("angle_inner", 40.0))
    n = len(sorted_fx)
    if n == 0:
        return
    half = n // 2
    phase = t * speed
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        if seq_i < half:
            ratio = seq_i / max(1, half - 1)
            ar = angle_outer
        else:
            ratio = (seq_i - half) / max(1, n - half - 1)
            ar = angle_inner
        angle = math.sin(2.0 * math.pi * (phase - ratio * 0.5)) * ar
        ef.values[orig_i][ch] = _clamp_i(128.0 + angle * 255.0 / 360.0)


def _motor_odd_even_swing(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.3))
    ch = str(params.get("ch_type", "motor_x"))
    angle_range = float(params.get("angle_range", 60.0))
    mode = str(params.get("mode", "偶定奇摆"))
    n = len(sorted_fx)
    if n == 0:
        return
    phase = t * speed
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        is_odd = seq_i % 2 == 1
        moving = is_odd if mode == "偶定奇摆" else not is_odd
        if moving:
            ratio = seq_i / max(1, n - 1)
            angle = math.sin(2.0 * math.pi * (phase - ratio * 0.5)) * angle_range
        else:
            angle = 0.0
        ef.values[orig_i][ch] = _clamp_i(128.0 + angle * 255.0 / 360.0)


def _motor_split_half(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.2))
    ch = str(params.get("ch_type", "motor_x"))
    angle_range = float(params.get("angle_range", 80.0))
    n = len(sorted_fx)
    if n == 0:
        return
    half = n // 2
    phase = _triangle(t * speed)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        angle = (-angle_range * phase) if seq_i < half else (angle_range * phase)
        ef.values[orig_i][ch] = _clamp_i(128.0 + angle * 255.0 / 360.0)


def _motor_willow_swing(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    del fdefs, fps
    speed = float(params.get("speed", 0.2))
    ch = str(params.get("ch_type", "motor_x"))
    angle_range = float(params.get("angle_range", 50.0))
    n = len(sorted_fx)
    if n == 0:
        return
    phase = t * speed
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ratio = seq_i / max(1, n - 1)
        wave1 = math.sin(2.0 * math.pi * (phase - ratio * 0.3))
        wave2 = math.sin(2.0 * math.pi * (phase * 1.5 - ratio * 0.5)) * 0.3
        angle = (wave1 + wave2) * angle_range * 0.5
        ef.values[orig_i][ch] = _clamp_i(128.0 + angle * 255.0 / 360.0)


# ── v33 (13 live presets) ────────────────────────────────────────────────────


def _v33_wave(mode: str, phase: float, width: float, softness: float, seed: int = 0) -> float:
    x = phase % 1.0
    w = clamp01(width)
    w = max(0.01, min(0.99, w))
    s = clamp01(softness)
    if mode == "sine":
        v = (math.sin(2.0 * math.pi * x) + 1.0) * 0.5
    elif mode == "triangle":
        v = _triangle(x)
    elif mode == "pulse":
        v = 1.0 if x < w else 0.0
    elif mode == "step4":
        v = int(x * 4.0) / 3.0
    elif mode == "step8":
        v = int(x * 8.0) / 7.0
    elif mode == "spark":
        v = 1.0 if _hash01(seed + int(x * 32.0)) > (1.0 - w) else 0.0
    else:
        v = x
    if s > 0.0:
        v = v * (1.0 - s) + smooth01(v) * s
    return clamp01(v)


def _make_v33_intensity(mode: str, default_ch: str, def_speed: float, def_width: float) -> LegacyComputeFn:
    def _fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        del fdefs, fps
        ch = str(params.get("ch_type", default_ch))
        speed = float(params.get("speed", def_speed))
        width = float(params.get("width", def_width))
        lo = int(params.get("lo", 0))
        hi = int(params.get("hi", 255))
        phase_step = float(params.get("phase_step", 0.0))
        groups = int(params.get("groups", 1))
        softness = float(params.get("softness", 0.5))
        n = max(1, len(sorted_fx))
        center_mode = bool(params.get("center_mode", False))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            if center_mode:
                spatial = abs((seq_i / max(1, n - 1)) - 0.5) * 2.0
            elif groups > 1:
                spatial = (seq_i % groups) / float(groups)
            else:
                spatial = seq_i * phase_step
            seed = seq_i * 97 + int(t * abs(speed) * 37)
            v = _v33_wave(mode, t * speed + spatial, width, softness, seed)
            ef.values[orig_i][ch] = _clamp_r(lo + v * (hi - lo))

    return _fn


def _make_v33_color_breath(palette: tuple[tuple[int, int, int], ...]) -> LegacyComputeFn:
    def _interp(x: float) -> tuple[int, int, int]:
        xm = x % 1.0
        scaled = xm * len(palette)
        i0 = int(scaled) % len(palette)
        i1 = (i0 + 1) % len(palette)
        f = scaled - int(scaled)
        return (
            _clamp_r(palette[i0][0] * (1.0 - f) + palette[i1][0] * f),
            _clamp_r(palette[i0][1] * (1.0 - f) + palette[i1][1] * f),
            _clamp_r(palette[i0][2] * (1.0 - f) + palette[i1][2] * f),
        )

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
        phase_step = float(params.get("phase_step", 0.0))
        brightness = float(params.get("brightness", 1.0))
        smooth_mix = bool(params.get("smooth_mix", True))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            phase = t * speed + seq_i * phase_step
            if smooth_mix:
                r, g, b = _interp(phase)
            else:
                r, g, b = palette[int((phase % 1.0) * len(palette)) % len(palette)]
            amp = 0.35 + 0.65 * _v33_wave("sine", phase, 0.45, 0.5, seq_i)
            ef.values[orig_i]["R"] = _clamp_r(r * amp * brightness)
            ef.values[orig_i]["G"] = _clamp_r(g * amp * brightness)
            ef.values[orig_i]["B"] = _clamp_r(b * amp * brightness)

    return _fn


_V33_PALETTES: dict[str, tuple[tuple[int, int, int], ...]] = {
    "warm": ((255, 70, 20), (255, 140, 40), (255, 210, 100), (255, 90, 30)),
    "cool": ((30, 90, 255), (40, 180, 255), (80, 255, 210), (120, 120, 255)),
    "red_blue": ((255, 0, 20), (0, 80, 255), (255, 40, 80), (0, 160, 255)),
    "green_cyan": ((0, 255, 80), (0, 220, 255), (80, 255, 160), (0, 150, 180)),
    "pastel": ((255, 120, 180), (120, 180, 255), (180, 255, 160), (255, 220, 120)),
    "amber_white": ((255, 120, 20), (255, 220, 160), (255, 255, 255), (255, 160, 60)),
    "rgb_basic": ((255, 0, 0), (0, 255, 0), (0, 80, 255), (255, 255, 255)),
    "pink_purple": ((255, 40, 140), (180, 40, 255), (100, 80, 255), (255, 120, 220)),
    "sunset": ((255, 60, 10), (255, 120, 40), (180, 40, 120), (60, 40, 160)),
    "aqua": ((0, 80, 255), (0, 180, 255), (0, 255, 220), (120, 255, 255)),
}


_V22_V24_V33_DISPATCH: dict[str, LegacyComputeFn] = {
    "dynamic_crescendo": _dynamic_crescendo,
    "dynamic_velocity": _dynamic_velocity,
    "dynamic_bpm_divider": _dynamic_bpm_divider,
    "ma_fan": _ma_fan,
    "delay_chain": _delay_chain,
    "random_sparkle": _random_sparkle,
    "heartbeat": _heartbeat,
    "color_fire": _color_fire,
    "color_ocean": _color_ocean,
    "color_aurora": _color_aurora,
    "color_sunrise": _color_sunrise,
    "pos_heart": _pos_heart,
    "pos_random_walk": _pos_random_walk,
    "pos_linear_scan": _pos_linear_scan,
    "combo_breathe_chase": _combo_breathe_chase,
    "strobe_duty": _strobe_duty,
    "strobe_ramp": _strobe_ramp,
    "staircase": _staircase,
    "mirror_wave": _mirror_wave,
    "bounce_ball": _bounce_ball,
    "smooth_breathe": _smooth_breathe,
    "light_skip_chase": _light_skip_chase,
    "light_skip_jump": _light_skip_jump,
    "light_color_chase": _light_color_chase,
    "light_gradient_chase": _light_gradient_chase,
    "light_group_change": _light_group_change,
    "light_color_chase_start": _light_color_chase_start,
    "motor_dual_dragon": _motor_dual_dragon,
    "motor_open_close_screen": _motor_open_close_screen,
    "motor_seagull_swing": _motor_seagull_swing,
    "motor_dual_layer": _motor_dual_layer,
    "motor_odd_even_swing": _motor_odd_even_swing,
    "motor_split_half": _motor_split_half,
    "motor_willow_swing": _motor_willow_swing,
    "light_plain_wide_pulse_v33": _make_v33_intensity("pulse", "dimmer", 1.4, 0.62),
    "light_plain_step4_v33": _make_v33_intensity("step4", "dimmer", 0.9, 0.5),
    "light_plain_step8_v33": _make_v33_intensity("step8", "dimmer", 1.1, 0.5),
    **{f"light_color_{pal_id}_breath_v33": _make_v33_color_breath(pal) for pal_id, pal in _V33_PALETTES.items()},
}


def build_v22_v24_v33_presets() -> list[tuple[EffectPreset, LegacyComputeFn]]:
    """Build all 47 live v22, v24, and v33 effect preset pairs."""
    return [(LEGACY_218_PRESETS[pid], fn) for pid, fn in _V22_V24_V33_DISPATCH.items()]
