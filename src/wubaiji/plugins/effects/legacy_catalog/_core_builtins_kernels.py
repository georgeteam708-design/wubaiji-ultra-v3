"""Compute kernels for core built-in legacy effect presets."""

from __future__ import annotations

import math
import random
from typing import Any

from wubaiji.plugins.effects.legacy_catalog._base import LegacyComputeFn, hsv_to_rgb
from wubaiji.plugins.effects.ordering import spatial_phase_index
from wubaiji.plugins.effects.registry import BUILTIN_PATTERNS, WAVE_FUNCS, EffectFrame
from wubaiji.plugins.effects.width_support import generic_sampler


def _spiral_indices(rows: int, cols: int) -> list[int]:
    result: list[int] = []
    top, bottom, left, right = 0, rows - 1, 0, cols - 1
    while top <= bottom and left <= right:
        for c in range(left, right + 1):
            result.append(top * cols + c)
        top += 1
        for r in range(top, bottom + 1):
            result.append(r * cols + right)
        right -= 1
        if top <= bottom:
            for c in range(right, left - 1, -1):
                result.append(bottom * cols + c)
            bottom -= 1
        if left <= right:
            for r in range(bottom, top - 1, -1):
                result.append(r * cols + left)
            left += 1
    return result


def _resolve_pattern(pattern_id: str, params: dict[str, Any]) -> Any:
    extra = params.get("_patterns")
    if isinstance(extra, dict) and pattern_id in extra:
        return extra[pattern_id]
    return BUILTIN_PATTERNS.get(pattern_id)


def _wave_generic(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    wave_name = str(params.get("wave", "Sine"))
    wave_fn = generic_sampler(wave_name, params, t, sorted_fx, WAVE_FUNCS)
    speed = float(params.get("speed", 1.0))
    phase_step = float(params.get("phase_step", 0.1))
    lo = int(params.get("min", 0))
    hi = int(params.get("max", 255))
    ch = str(params.get("ch_type", "dimmer"))
    n = len(sorted_fx)
    for seq_i, (orig_i, fi) in enumerate(sorted_fx):
        phase = spatial_phase_index(params, str(getattr(fi, "id", "")), seq_i, n) * phase_step
        v = wave_fn(t * speed + phase)
        ef.values[orig_i][ch] = max(0, min(255, int(lo + v * (hi - lo))))


def _make_wave_fn(wave_name: str) -> LegacyComputeFn:
    def _fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        p2 = dict(params)
        p2["wave"] = wave_name
        _wave_generic(ef, t, sorted_fx, fdefs, p2, fps)

    return _fn


def _rainbow_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed = float(params.get("speed", 0.5))
    phase_step = float(params.get("phase_step", 0.08))
    brightness = float(params.get("brightness", 1.0))
    n = len(sorted_fx)
    for seq_i, (orig_i, fi) in enumerate(sorted_fx):
        hue = (t * speed + spatial_phase_index(params, str(getattr(fi, "id", "")), seq_i, n) * phase_step) % 1.0
        r, g, b = hsv_to_rgb(hue, 1.0, brightness)
        ef.values[orig_i]["R"] = r
        ef.values[orig_i]["G"] = g
        ef.values[orig_i]["B"] = b


def _dual_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, phase_step = float(params.get("speed", 1.0)), float(params.get("phase_step", 0.15))
    lo, hi, ch = int(params.get("min", 0)), int(params.get("max", 255)), str(params.get("ch_type", "dimmer"))
    n = len(sorted_fx)
    for seq_i, (orig_i, fi) in enumerate(sorted_fx):
        sp = spatial_phase_index(params, str(getattr(fi, "id", "")), seq_i, n)
        v1 = (math.sin((t * speed + sp * phase_step) * 2 * math.pi) + 1) / 2
        v2 = (math.sin((t * speed - sp * phase_step) * 2 * math.pi) + 1) / 2
        ef.values[orig_i][ch] = max(0, min(255, int(lo + ((v1 + v2) / 2) * (hi - lo))))


def _single_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed = float(params.get("speed", 2.0))
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    n = len(sorted_fx)
    if n == 0:
        return
    idx = int(t * speed * n) % n
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = hi if seq_i == idx else lo


def _triple_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, width = float(params.get("speed", 2.0)), max(1, int(params.get("width", 3)))
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    n = len(sorted_fx)
    if n == 0:
        return
    head = int(t * speed * n) % n
    on_set = {(head + i) % n for i in range(width)}
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = hi if seq_i in on_set else lo


def _dual_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, width = float(params.get("speed", 2.0)), max(1, int(params.get("width", 2)))
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    n = len(sorted_fx)
    if n == 0:
        return
    head1, head2 = int(t * speed * n) % n, int(n - t * speed * n) % n
    on_set = set()
    for i in range(width):
        on_set.add((head1 + i) % n)
        on_set.add((head2 + i) % n)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = hi if seq_i in on_set else lo


def _color_chase(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed = float(params.get("speed", 1.5))
    n = len(sorted_fx)
    if n == 0:
        return
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (0, 255, 255), (255, 0, 255)]
    n_colors = max(1, min(int(params.get("n_colors", 3)), len(colors)))
    seg, head = max(1, n // n_colors), int(t * speed * n) % n
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        r, g, b = colors[((seq_i - head) % n) // seg % n_colors]
        ef.values[orig_i]["R"], ef.values[orig_i]["G"], ef.values[orig_i]["B"] = r, g, b


def _random_strobe(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    rate, density = float(params.get("rate", 5.0)), float(params.get("density", 0.3))
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    rng = random.Random(int(t * rate * 1000))
    for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = hi if rng.random() < density else lo


def _global_strobe(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    rate, duty = float(params.get("rate", 8.0)), float(params.get("duty", 0.5))
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    val = hi if (t * rate) % 1.0 < duty else lo
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _alternate_flash(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    rate = float(params.get("rate", 4.0))
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    phase = int(t * rate) % 2
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = hi if (seq_i % 2) == phase else lo


def _chase_fade(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, tail = float(params.get("speed", 1.5)), int(params.get("tail", 4))
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    n = len(sorted_fx)
    if n == 0:
        return
    head = (t * speed * n) % n
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = (head - seq_i) % n
        ef.values[orig_i][ch] = max(lo, int(hi * (1.0 - dist / tail))) if dist < tail else lo


def _static_pattern(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    pat = _resolve_pattern(str(params.get("pattern_id", "builtin_棋盘格")), params)
    if pat is None:
        return
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    mask = pat.as_flat_mask(len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = hi if mask[seq_i] > 0.5 else lo


def _pattern_scroll_h(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    pat = _resolve_pattern(str(params.get("pattern_id", "builtin_垂直条纹")), params)
    if pat is None:
        return
    speed, cols = float(params.get("speed", 1.0)), max(1, int(params.get("cols", 4)))
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    offset = int(t * speed * cols) % cols
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // cols, (seq_i % cols + offset) % cols
        ef.values[orig_i][ch] = hi if pat.get(row % pat.rows, col % pat.cols) else lo


def _pattern_scroll_v(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    pat = _resolve_pattern(str(params.get("pattern_id", "builtin_水平条纹")), params)
    if pat is None:
        return
    speed, cols = float(params.get("speed", 1.0)), max(1, int(params.get("cols", 4)))
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    offset = int(t * speed * rows) % rows
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = (seq_i // cols + offset) % rows, seq_i % cols
        ef.values[orig_i][ch] = hi if pat.get(row % pat.rows, col % pat.cols) else lo


def _pattern_blink(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    pat = _resolve_pattern(str(params.get("pattern_id", "builtin_棋盘格")), params)
    if pat is None:
        return
    rate, lo, hi, ch = (
        float(params.get("rate", 2.0)),
        int(params.get("off_val", 0)),
        int(params.get("on_val", 255)),
        str(params.get("ch_type", "dimmer")),
    )
    mask, blink_on = pat.as_flat_mask(len(sorted_fx)), (int(t * rate) % 2) == 0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = (hi if blink_on else lo) if mask[seq_i] > 0.5 else lo


def _pattern_gradient(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    pat = _resolve_pattern(str(params.get("pattern_id", "builtin_对角线↘")), params)
    if pat is None:
        return
    speed, lo, hi, ch = (
        float(params.get("speed", 0.5)),
        int(params.get("min", 0)),
        int(params.get("max", 255)),
        str(params.get("ch_type", "dimmer")),
    )
    mask, phase = pat.as_flat_mask(len(sorted_fx)), (t * speed) % 1.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        if mask[seq_i] > 0.5:
            v = (math.sin((phase + seq_i * 0.05) * 2 * math.pi) + 1) / 2
            ef.values[orig_i][ch] = int(lo + v * (hi - lo))
        else:
            ef.values[orig_i][ch] = lo


def _pattern_alternate(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    rate = float(params.get("rate", 1.0))
    pid = (
        str(params.get("pattern_id", "builtin_棋盘格"))
        if (int(t * rate) % 2 == 0)
        else str(params.get("pattern2_id", "builtin_全亮"))
    )
    pat = _resolve_pattern(pid, params)
    if pat is None:
        return
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    mask = pat.as_flat_mask(len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = hi if mask[seq_i] > 0.5 else lo


def _matrix_scan_row(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, cols = float(params.get("speed", 2.0)), max(1, int(params.get("cols", 4)))
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    cur_row = int(t * speed) % rows
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = hi if (seq_i // cols) == cur_row else lo


def _matrix_scan_col(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, cols = float(params.get("speed", 2.0)), max(1, int(params.get("cols", 4)))
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    cur_col = int(t * speed) % cols
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = hi if (seq_i % cols) == cur_col else lo


def _matrix_spiral(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, cols = float(params.get("speed", 1.0)), max(1, int(params.get("cols", 4)))
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    n = len(sorted_fx)
    if n == 0:
        return
    rows = max(1, (n + cols - 1) // cols)
    spiral_order = _spiral_indices(rows, cols)
    cur = int(t * speed * n) % n
    on_idx = spiral_order[cur] if cur < len(spiral_order) else cur
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i][ch] = hi if seq_i == on_idx else lo


def _matrix_explode(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, cols = float(params.get("speed", 1.5)), max(1, int(params.get("cols", 4)))
    lo, hi, ch = int(params.get("off_val", 0)), int(params.get("on_val", 255)), str(params.get("ch_type", "dimmer"))
    rows = max(1, (len(sorted_fx) + cols - 1) // cols)
    cx, cy = (cols - 1) / 2, (rows - 1) / 2
    radius = (t * speed) % (max(rows, cols) / 2 + 1)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        dist = math.sqrt((seq_i % cols - cx) ** 2 + (seq_i // cols - cy) ** 2)
        ef.values[orig_i][ch] = hi if abs(dist - radius) < 0.8 else lo


def _fader_linear(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    duration, val_a, val_b, ch = (
        float(params.get("duration", 4.0)),
        int(params.get("val_a", 0)),
        int(params.get("val_b", 255)),
        str(params.get("ch_type", "dimmer")),
    )
    val = max(0, min(255, int(val_a + (val_b - val_a) * min(1.0, t / max(0.001, duration)))))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _fader_sequential(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    delay_per, fade_time = float(params.get("delay_per", 0.2)), float(params.get("fade_time", 0.5))
    val_a, val_b, ch = int(params.get("val_a", 0)), int(params.get("val_b", 255)), str(params.get("ch_type", "dimmer"))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        progress = max(0.0, min(1.0, (t - seq_i * delay_per) / max(0.001, fade_time)))
        ef.values[orig_i][ch] = max(0, min(255, int(val_a + (val_b - val_a) * progress)))


def _fader_breath(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, lo, hi, ch = (
        float(params.get("speed", 0.5)),
        int(params.get("min", 10)),
        int(params.get("max", 255)),
        str(params.get("ch_type", "dimmer")),
    )
    val = max(0, min(255, int(lo + ((math.sin(t * speed * 2 * math.pi) + 1) / 2) * (hi - lo))))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _fader_curve(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    duration, val_a, val_b, ch = (
        float(params.get("duration", 4.0)),
        int(params.get("val_a", 0)),
        int(params.get("val_b", 255)),
        str(params.get("ch_type", "dimmer")),
    )
    curve, progress = str(params.get("curve", "EaseInOut")), min(1.0, t / max(0.001, duration))
    if curve == "EaseIn":
        p = progress**2
    elif curve == "EaseOut":
        p = 1 - (1 - progress) ** 2
    elif curve == "EaseInOut":
        p = progress**2 * (3 - 2 * progress)
    elif curve == "Bounce":
        p = abs(math.sin(progress * math.pi * 3)) * (1 - progress)
    elif curve == "Elastic":
        p = math.sin(progress * math.pi * 5) * (1 - progress) + progress
    else:
        p = progress
    val = max(0, min(255, int(val_a + (val_b - val_a) * p)))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _joystick_circle(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed = float(params.get("speed", 0.5))
    rx, ry = float(params.get("radius_x", 0.5)), float(params.get("radius_y", 0.5))
    cx, cy = float(params.get("center_x", 0.5)), float(params.get("center_y", 0.5))
    x_ch, y_ch, step = (
        str(params.get("x_ch", "motor_x")),
        str(params.get("y_ch", "motor_y")),
        float(params.get("phase_step", 0.0)),
    )
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ang = t * speed * 2 * math.pi + seq_i * step
        ef.values[orig_i][x_ch] = max(0, min(255, int((cx + rx * math.cos(ang)) * 255)))
        ef.values[orig_i][y_ch] = max(0, min(255, int((cy + ry * math.sin(ang)) * 255)))


def _joystick_figure8(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, scale = float(params.get("speed", 0.5)), float(params.get("scale", 0.4))
    cx, cy = float(params.get("center_x", 0.5)), float(params.get("center_y", 0.5))
    x_ch, y_ch, step = (
        str(params.get("x_ch", "motor_x")),
        str(params.get("y_ch", "motor_y")),
        float(params.get("phase_step", 0.0)),
    )
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ang = t * speed * 2 * math.pi + seq_i * step
        ef.values[orig_i][x_ch] = max(0, min(255, int((cx + scale * math.sin(ang)) * 255)))
        ef.values[orig_i][y_ch] = max(0, min(255, int((cy + scale * math.sin(2 * ang) / 2) * 255)))


def _joystick_scan(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, lo, hi, y_fixed = (
        float(params.get("speed", 0.5)),
        float(params.get("lo", 0.1)),
        float(params.get("hi", 0.9)),
        float(params.get("y_fixed", 0.5)),
    )
    x_ch, y_ch, step = (
        str(params.get("x_ch", "motor_x")),
        str(params.get("y_ch", "motor_y")),
        float(params.get("phase_step", 0.0)),
    )
    y_val = max(0, min(255, int(y_fixed * 255)))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        x = lo + (hi - lo) * (math.sin(t * speed * 2 * math.pi + seq_i * step) + 1) / 2
        ef.values[orig_i][x_ch] = max(0, min(255, int(x * 255)))
        ef.values[orig_i][y_ch] = y_val


def _joystick_wave_scan(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, step = float(params.get("speed", 0.5)), float(params.get("phase_step", 0.15))
    lo_x, hi_x, lo_y, hi_y = (
        float(params.get("lo_x", 0.1)),
        float(params.get("hi_x", 0.9)),
        float(params.get("lo_y", 0.1)),
        float(params.get("hi_y", 0.9)),
    )
    x_ch, y_ch = str(params.get("x_ch", "motor_x")), str(params.get("y_ch", "motor_y"))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ph = seq_i * step
        x = lo_x + (hi_x - lo_x) * (math.sin(t * speed * 2 * math.pi + ph) + 1) / 2
        y = lo_y + (hi_y - lo_y) * (math.cos(t * speed * 2 * math.pi + ph) + 1) / 2
        ef.values[orig_i][x_ch] = max(0, min(255, int(x * 255)))
        ef.values[orig_i][y_ch] = max(0, min(255, int(y * 255)))


def _dimmer_pulse(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    rate, width, peak, base = (
        float(params.get("rate", 2.0)),
        float(params.get("width", 0.1)),
        int(params.get("peak", 255)),
        int(params.get("base", 0)),
    )
    phase = (t * rate) % 1.0
    v = max(0, min(255, int(peak * (1.0 - phase / width)) if phase < width else base))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i]["dimmer"] = v


def _dimmer_random_jump(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    rate, raw_lo, raw_hi = float(params.get("rate", 3.0)), int(params.get("lo", 0)), int(params.get("hi", 255))
    lo = max(0, min(255, raw_lo, raw_hi))
    hi = max(0, min(255, max(raw_lo, raw_hi)))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ef.values[orig_i]["dimmer"] = random.Random(int(t * rate + seq_i * 1000)).randint(lo, hi)


def _dimmer_keyframe(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    duration = max(1e-6, float(params.get("duration", 8.0)))
    v0, v1, v2, v3 = (
        int(params.get("v0", 0)),
        int(params.get("v1", 255)),
        int(params.get("v2", 128)),
        int(params.get("v3", 0)),
    )
    tt = (t % duration) if bool(params.get("loop", True)) else min(t, duration)
    p = tt / duration
    if p < 0.33:
        val = int(v0 + (v1 - v0) * (p / 0.33))
    elif p < 0.66:
        val = int(v1 + (v2 - v1) * ((p - 0.33) / 0.33))
    else:
        val = int(v2 + (v3 - v2) * ((p - 0.66) / 0.34))
    val = max(0, min(255, val))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i]["dimmer"] = val


def _dimmer_group_alt(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    rate, group_size, lo, hi, fade = (
        float(params.get("rate", 1.0)),
        max(1, int(params.get("group_size", 2))),
        int(params.get("lo", 0)),
        int(params.get("hi", 255)),
        float(params.get("fade", 0.3)),
    )
    phase = (t * rate) % 1.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = (phase + ((seq_i // group_size) * 0.5) % 1.0) % 1.0
        if p < 0.5:
            v = hi if fade == 0 else int(hi * min(1.0, p / max(1e-9, fade)))
        else:
            v = lo if fade == 0 else int(hi * max(0.0, 1.0 - (p - 0.5) / max(1e-9, fade)))
        ef.values[orig_i]["dimmer"] = max(0, min(255, v))


def _color_rainbow_v21(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, step, sat, bri = (
        float(params.get("speed", 0.2)),
        float(params.get("phase_step", 0.05)),
        float(params.get("saturation", 1.0)),
        float(params.get("brightness", 1.0)),
    )
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        r, g, b = hsv_to_rgb((t * speed + seq_i * step) % 1.0, sat, bri)
        ef.values[orig_i]["R"], ef.values[orig_i]["G"], ef.values[orig_i]["B"] = r, g, b


def _color_temperature(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed = float(params.get("speed", 0.1))
    warm = [int(params.get(k, d)) for k, d in [("warm_r", 255), ("warm_g", 180), ("warm_b", 80), ("warm_w", 0)]]
    cool = [int(params.get(k, d)) for k, d in [("cool_r", 180), ("cool_g", 210), ("cool_b", 255), ("cool_w", 255)]]
    p = (math.sin(t * speed * 2 * math.pi) + 1) / 2
    vals = [int(w + (c - w) * p) for w, c in zip(warm, cool, strict=True)]
    for orig_i, _fi in sorted_fx:
        for ch, v in zip(["R", "G", "B", "W"], vals, strict=True):
            ef.values[orig_i][ch] = v


def _color_complementary(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    bpm, hue_a, sat, bri = (
        float(params.get("bpm", 120.0)),
        float(params.get("hue_a", 0.0)),
        float(params.get("saturation", 1.0)),
        float(params.get("brightness", 1.0)),
    )
    beat_period = 60.0 / max(1.0, bpm)
    beat_idx, beat_phase = int(t / beat_period), (t % beat_period) / beat_period
    hue = hue_a if beat_idx % 2 == 0 else (hue_a + 0.5) % 1.0
    r, g, b = hsv_to_rgb(hue, sat, bri * (1.0 - beat_phase * 0.3))
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i]["R"], ef.values[orig_i]["G"], ef.values[orig_i]["B"] = r, g, b


def _color_hsv_scan(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    hs, ss, vs = float(params.get("h_speed", 0.1)), float(params.get("s_speed", 0.0)), float(params.get("v_speed", 0.0))
    hb, sb, vb, step = (
        float(params.get("h_base", 0.0)),
        float(params.get("s_base", 1.0)),
        float(params.get("v_base", 1.0)),
        float(params.get("phase_step", 0.03)),
    )
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        off = seq_i * step
        h = (hb + t * hs + off) % 1.0
        s = max(0.0, min(1.0, sb + math.sin(t * ss * 2 * math.pi + off) * 0.3))
        v = max(0.0, min(1.0, vb + math.sin(t * vs * 2 * math.pi + off) * 0.3))
        r, g, b = hsv_to_rgb(h, s, v)
        ef.values[orig_i]["R"], ef.values[orig_i]["G"], ef.values[orig_i]["B"] = r, g, b


def _motor_random_jump(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    rate, smooth = float(params.get("rate", 1.0)), float(params.get("smooth", 0.0))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        rng = random.Random(int(t * rate + seq_i * 777))
        tx, ty = rng.randint(0, 255), rng.randint(0, 255)
        if smooth > 0:
            px, py = ef.values[orig_i].get("motor_x", 128), ef.values[orig_i].get("motor_y", 128)
            tx, ty = int(px + (tx - px) * smooth), int(py + (ty - py) * smooth)
        ef.values[orig_i]["motor_x"], ef.values[orig_i]["motor_y"] = max(0, min(255, tx)), max(0, min(255, ty))


def _motor_scan_wall(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, rows, row_phase, y_spread = (
        float(params.get("speed", 0.3)),
        max(1, int(params.get("rows", 3))),
        float(params.get("row_phase", 0.2)),
        float(params.get("y_spread", 0.8)),
    )
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row = seq_i % rows
        x = (math.sin((t * speed + row * row_phase) * 2 * math.pi) + 1) / 2
        y = 0.1 + (row / max(1, rows - 1)) * y_spread
        ef.values[orig_i]["motor_x"] = max(0, min(255, int(x * 255)))
        ef.values[orig_i]["motor_y"] = max(0, min(255, int(y * 255)))


def _motor_chase_target(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, delay = float(params.get("speed", 0.5)), float(params.get("delay", 0.1))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        td = max(0.0, t - seq_i * delay)
        ef.values[orig_i]["motor_x"] = int((0.5 + 0.4 * math.cos(td * speed * 2 * math.pi)) * 255)
        ef.values[orig_i]["motor_y"] = int((0.5 + 0.4 * math.sin(td * speed * 2 * math.pi)) * 255)


def _valve_pulse(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    rate, open_v, close_v, duty, ch = (
        float(params.get("rate", 2.0)),
        int(params.get("open_val", 255)),
        int(params.get("close_val", 0)),
        float(params.get("duty", 0.5)),
        str(params.get("ch_type", "valve")),
    )
    val = open_v if (t * rate) % 1.0 < duty else close_v
    for orig_i, _fi in sorted_fx:
        ef.values[orig_i][ch] = val


def _valve_sequential(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    rate, open_v, close_v, overlap, ch = (
        float(params.get("rate", 1.0)),
        int(params.get("open_val", 255)),
        int(params.get("close_val", 0)),
        bool(params.get("overlap", False)),
        str(params.get("ch_type", "valve")),
    )
    n = len(sorted_fx)
    if n == 0:
        return
    period = 1.0 / max(1e-6, rate)
    active = int((t % period) / period * n)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        is_on = seq_i == active or (overlap and seq_i == (active + 1) % n)
        ef.values[orig_i][ch] = open_v if is_on else close_v


def _pump_pressure_wave(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, base_p, amp, step = (
        float(params.get("speed", 0.5)),
        int(params.get("base_pressure", 128)),
        int(params.get("amplitude", 80)),
        float(params.get("phase_step", 0.15)),
    )
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        v = base_p + int(amp * math.sin((t * speed + seq_i * step) * 2 * math.pi))
        ef.values[orig_i]["pump"] = max(0, min(255, v))
