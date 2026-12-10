"""R8 legacy effect compute kernels (part B: sub-families 4-6)."""

from __future__ import annotations

import math
from typing import Any

from wubaiji.plugins.effects.legacy_catalog._base import hsv_to_rgb, kelvin_rgb
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    clamp01 as _clamp01,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    hash01_pair as _hash01,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    smooth01 as _smooth01,
)
from wubaiji.plugins.effects.legacy_catalog._math_helpers import (
    triangle_01 as _tri01,
)
from wubaiji.plugins.effects.legacy_catalog._r8_kernels_a import (
    _fbm01,
    _gauss,
    _motor_write,
    _snoise01,
)
from wubaiji.plugins.effects.registry import EffectFrame


def _write_rgb(ef: EffectFrame, orig_i: int, r: float, g: float, b: float, bright: float) -> None:
    k = _clamp01(bright)
    ef.values[orig_i]["R"] = int(max(0, min(255, r * k)))
    ef.values[orig_i]["G"] = int(max(0, min(255, g * k)))
    ef.values[orig_i]["B"] = int(max(0, min(255, b * k)))


def _fx_huetour(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, freq = float(params.get("speed", 0.25)), float(params.get("spatial_freq", 0.6))
    sat, bright = float(params.get("saturation", 1.0)), float(params.get("brightness", 1.0))
    n = max(1, len(sorted_fx))
    seg, tour = 6.0, (t * speed) % 1.0
    seg_i = int(tour * seg)
    h_base = (seg_i + _smooth01(tour * seg - seg_i)) / seg
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        h = (h_base + p * freq / seg * 0.5) % 1.0
        v = 0.78 + 0.22 * math.sin(p * math.pi * 2.0 + t * speed * 4.0)
        _write_rgb(ef, orig_i, *hsv_to_rgb(h, sat, v), bright)


def _fx_collision(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, hue_a, hue_b = (
        float(params.get("speed", 0.4)),
        float(params.get("hue_a", 0.0)),
        float(params.get("hue_b", 0.55)),
    )
    sat, bright = float(params.get("saturation", 1.0)), float(params.get("brightness", 1.0))
    n = max(1, len(sorted_fx))
    ph = (t * speed) % 1.0
    advance = _smooth01(ph / 0.45) if ph < 0.5 else _smooth01((1.0 - ph) / 0.5)
    fa, fb = 0.5 - 0.46 * advance, 0.5 + 0.46 * advance
    clash = _gauss(ph - 0.5, 0.06)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        if p <= fa:
            h = hue_a
        elif p >= fb:
            h = hue_b
        else:
            m = (p - fa) / max(1e-6, fb - fa)
            h = (hue_a * (1.0 - m) + hue_b * m) % 1.0
        _write_rgb(ef, orig_i, *hsv_to_rgb(h, sat, 0.75 + 0.25 * clash), bright)


def _fx_tempband(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, width, bright = (
        float(params.get("speed", 0.5)),
        float(params.get("width", 0.12)),
        float(params.get("brightness", 1.0)),
    )
    n = max(1, len(sorted_fx))
    band = (t * speed) % 1.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        k = 9000.0 - 5800.0 * _gauss(p - band, width)
        _write_rgb(ef, orig_i, *kelvin_rgb(k), bright)


def _fx_spectral(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, sat, bright = (
        float(params.get("speed", 0.5)),
        float(params.get("saturation", 0.9)),
        float(params.get("brightness", 1.0)),
    )
    n = max(1, len(sorted_fx))
    audio = params.get("_audio_data") or params.get("_audio_frame") or {}
    has_audio = bool(audio.get("has_audio")) if audio else False
    low = float(audio.get("low", 0.0)) if has_audio else 0.0
    mid = float(audio.get("mid", 0.0)) if has_audio else 0.0
    high = float(audio.get("high", 0.0)) if has_audio else 0.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        hue = 0.0 if p < 1.0 / 3.0 else (0.33 if p < 2.0 / 3.0 else 0.66)
        if has_audio:
            v = _clamp01(low if p < 1.0 / 3.0 else (mid if p < 2.0 / 3.0 else high))
        else:
            v = 0.25 + 0.45 * (0.5 + 0.5 * math.sin((t * speed + p * 2.0) * math.pi * 2.0))
        _write_rgb(ef, orig_i, *hsv_to_rgb(hue, sat, v), bright)


def _fx_aurora(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, seed, bright = (
        float(params.get("speed", 0.3)),
        int(params.get("seed", 0)),
        float(params.get("brightness", 1.0)),
    )
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        sway = _fbm01(p * 2.0 + t * speed * 0.7, seed, 3)
        band = 0.0
        for k in range(3):
            bp = (p - ((t * speed + k * 0.33) % 1.0) + (sway - 0.5) * 0.5 + 0.5) % 1.0 - 0.5
            band = max(band, _gauss(bp, 0.09))
        hue = (0.33 + 0.28 * sway) % 1.0
        _write_rgb(ef, orig_i, *hsv_to_rgb(hue, 0.85, _clamp01(0.2 + band)), bright)


def _fx_oilfilm(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, freq, seed, bright = (
        float(params.get("speed", 0.5)),
        float(params.get("spatial_freq", 3.0)),
        int(params.get("seed", 0)),
        float(params.get("brightness", 1.0)),
    )
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        hue = _fbm01(p * freq + t * speed * 0.4, seed, 6)
        v = 0.6 + 0.4 * _fbm01(p * freq * 2.0 - t * speed * 0.3, seed + 7, 4)
        _write_rgb(ef, orig_i, *hsv_to_rgb(hue, 0.9, v), bright)


def _fx_moire(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, freq, bright = (
        float(params.get("speed", 0.6)),
        float(params.get("spatial_freq", 2.0)),
        float(params.get("brightness", 1.0)),
    )
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        h1, h2 = (p * freq + t * speed) % 1.0, (p * freq * 1.4142 + t * speed * 1.4142) % 1.0
        beat = 0.5 - 0.5 * math.cos((h1 - h2) * math.pi * 2.0)
        _write_rgb(ef, orig_i, *hsv_to_rgb((h1 + h2) % 1.0, 0.85, 0.35 + 0.65 * beat), bright)


def _fx_tempbreathe(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, k_lo, k_hi, bright = (
        float(params.get("speed", 0.5)),
        float(params.get("k_lo", 2200.0)),
        float(params.get("k_hi", 8200.0)),
        float(params.get("brightness", 1.0)),
    )
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        ph = (t * speed + p * 0.6) % 1.0
        if ph < 0.4:
            w = _smooth01(ph / 0.4)
        else:
            w = (1.0 - _smooth01((ph - 0.4) / 0.55)) * (1.0 + 0.04 * math.sin((ph - 0.4) * math.pi * 8.0))
        _write_rgb(ef, orig_i, *kelvin_rgb(k_lo + (k_hi - k_lo) * w), bright)


# ── R8 Space (8) ──────────────────────────────────────────────────────────────


def _grid_uv(seq_i: int, n: int) -> tuple[float, float]:
    g = max(1, math.ceil(math.sqrt(n)))
    row, col = seq_i // g, seq_i % g
    return (col / max(1, g - 1)) * 2.0 - 1.0, (row / max(1, g - 1)) * 2.0 - 1.0


def _ang(rx: float, ry: float) -> float:
    return math.atan2(ry, rx) / (2.0 * math.pi)


def _fx_quadrant(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, lo, hi = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.7)),
        int(params.get("lo", 0)),
        int(params.get("hi", 255)),
    )
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        u, v = _grid_uv(seq_i, n)
        qx, qy = (0.5 if u >= 0.0 else -0.5), (0.5 if v >= 0.0 else -0.5)
        parity = 1.0 if ((u >= 0.0) == (v >= 0.0)) else -1.0
        ph = _ang(u - qx, v - qy) + t * speed * parity
        w = (0.5 + 0.5 * math.cos(ph * math.pi * 2.0)) * _gauss(max(abs(u) - 0.5, abs(v) - 0.5), 0.5)
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_ioflow(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, lo, hi = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.6)),
        int(params.get("lo", 0)),
        int(params.get("hi", 255)),
    )
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        u, v = _grid_uv(seq_i, n)
        r = math.hypot(u, v) / 1.4142
        ph = _ang(u, v) + (1.0 if r > 0.5 else -1.0) * t * speed
        w = (0.5 + 0.5 * math.cos(ph * math.pi * 2.0)) * (0.35 + 0.65 * (1.0 - _gauss(r - 0.5, 0.22)))
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_diag(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, freq, lo, hi = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.4)),
        float(params.get("spatial_freq", 3.0)),
        int(params.get("lo", 0)),
        int(params.get("hi", 255)),
    )
    n = max(1, len(sorted_fx))
    cyc = t * speed / 2.0
    blend, axis_swap = _tri01(cyc), (1.0 if int(cyc) % 2 == 0 else -1.0)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        u, v = _grid_uv(seq_i, n)
        field = ((u - v) * (1.0 - blend) + (u + v) * blend) * axis_swap
        ef.values[orig_i][ch] = int(lo + _clamp01(0.5 + 0.5 * math.sin(field * math.pi * freq)) * (hi - lo))


def _fx_chess(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, lo, hi = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.5)),
        int(params.get("lo", 0)),
        int(params.get("hi", 255)),
    )
    n = max(1, len(sorted_fx))
    g = max(1, math.ceil(math.sqrt(n)))
    flip = t * speed
    cyc, front = int(flip), (flip % 1.0) * (g + 2)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        row, col = seq_i // g, seq_i % g
        on = ((row + col + cyc) % 2 + (1 if row < front else 0)) % 2
        edge = 1.0 - _smooth01(max(0.0, row - front + 1.0) / 1.5)
        ef.values[orig_i][ch] = int(lo + _clamp01(0.25 + 0.75 * on * (0.4 + 0.6 * edge)) * (hi - lo))


def _fx_spiral(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, arms, lo, hi = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.6)),
        float(params.get("spatial_freq", 3.0)),
        int(params.get("lo", 0)),
        int(params.get("hi", 255)),
    )
    n = max(1, len(sorted_fx))
    d_sign = 1.0 if int(t * speed) % 2 == 0 else -1.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        u, v = _grid_uv(seq_i, n)
        ph = _ang(u, v) + (math.hypot(u, v) / 1.4142) * arms + d_sign * t * speed
        ef.values[orig_i][ch] = int(lo + _clamp01(0.5 + 0.5 * math.cos(ph * math.pi * 2.0)) * (hi - lo))


def _fx_poles(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, lo, hi = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.5)),
        int(params.get("lo", 0)),
        int(params.get("hi", 255)),
    )
    n = max(1, len(sorted_fx))
    corners = ((-1.0, -1.0), (1.0, -1.0), (1.0, 1.0), (-1.0, 1.0))
    k = int(t * speed) % 4
    px, py = corners[k]
    mx, my = corners[(k + 2) % 4]
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        u, v = _grid_uv(seq_i, n)
        w = max(
            0.0,
            _gauss(math.hypot(u - px, v - py) / 2.8284, 0.55)
            - 0.35 * _gauss(math.hypot(u - mx, v - my) / 2.8284, 0.55),
        )
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_windmill(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, width, lo, hi = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.4)),
        float(params.get("width", 0.1)),
        int(params.get("lo", 0)),
        int(params.get("hi", 255)),
    )
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        u, v = _grid_uv(seq_i, n)
        a = _ang(u, v)
        w = 0.0
        for k in range(4):
            vane = t * speed + k * 0.25
            flutter = 0.03 * math.sin(t * speed * math.pi * 6.0 + k * 1.7)
            dv = (a - (vane + flutter) + 0.5) % 1.0 - 0.5
            w = max(w, _gauss(dv, width))
        w *= _clamp01(math.hypot(u, v) / 0.9)
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_tide(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, seed, lo, hi = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.4)),
        int(params.get("seed", 0)),
        int(params.get("lo", 0)),
        int(params.get("hi", 255)),
    )
    n = max(1, len(sorted_fx))
    fields = ((1.0, 1.0), (1.0, -1.0), (-1.0, -1.0), (-1.0, 1.0))
    fu, fv = fields[int(t * speed / 4.0) % 4]
    term = _tri01(t * speed / 4.0) * 2.0 - 1.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        u, v = _grid_uv(seq_i, n)
        side = (u * fu + v * fv) / 2.0 - term
        w = _smooth01(side / 0.35 + 0.5) + 0.18 * _gauss(side, 0.25) * (_snoise01(seq_i * 0.5 + t * 3.0, seed) - 0.5)
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


# ── R8 Audio (8) ──────────────────────────────────────────────────────────────


def _audio_read(params: dict[str, Any], t: float) -> dict[str, Any]:
    audio = params.get("_audio_data") or params.get("_audio_frame") or {}
    has = bool(audio.get("has_audio")) if audio else False
    bpm = float(audio.get("bpm", 120.0)) if has else 120.0
    beat_period = 60.0 / max(1.0, bpm)
    if has:
        return {
            "has": True,
            "rms": float(audio.get("rms", 0.0)),
            "low": float(audio.get("low", 0.0)),
            "mid": float(audio.get("mid", 0.0)),
            "high": float(audio.get("high", 0.0)),
            "is_beat": bool(audio.get("is_beat", False)),
            "onset": float(audio.get("onset_strength", 0.0)),
            "beat_period": beat_period,
            "beat_phase": float(audio.get("beat_phase", (t / beat_period) % 1.0)),
            "beat_count": int(t / beat_period),
        }
    return {
        "has": False,
        "rms": 0.0,
        "low": 0.0,
        "mid": 0.0,
        "high": 0.0,
        "is_beat": False,
        "onset": 0.0,
        "beat_period": beat_period,
        "beat_phase": 0.0,
        "beat_count": 0,
    }


def _fx_pulsecluster(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, width, seed, decay = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 1.0)),
        float(params.get("width", 0.12)),
        int(params.get("seed", 0)),
        float(params.get("decay", 0.4)),
    )
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    a = _audio_read(params, t)
    if not a["has"]:
        for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            ef.values[orig_i][ch] = lo
        return
    bp = a["beat_phase"]
    center = 0.5 + 0.4 * math.sin(math.pi * 2.0 * _fbm01(a["beat_count"] * 0.13 + seed * 0.001, seed))
    base = math.exp(-bp / max(0.01, decay))
    amp = 0.55 + 0.45 * a["rms"] * speed
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        w = amp * _gauss(seq_i / max(1, n - 1) - center, width) * base
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_afterglow(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, decay, sens, seed = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 1.0)),
        float(params.get("decay", 0.5)),
        float(params.get("sensitivity", 0.3)),
        int(params.get("seed", 0)),
    )
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    a = _audio_read(params, t)
    if not a["has"]:
        for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            ef.values[orig_i][ch] = lo
        return
    onset = a["onset"]
    flash_band = int(onset / max(0.02, sens)) if onset > sens else -1
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        if flash_band >= 0:
            sparkle = 0.6 + 0.4 * _hash01(seq_i * 31 + flash_band, seed)
            w = onset * sparkle + 0.5 * a["rms"] * math.exp(-a["beat_phase"] / max(0.01, decay))
        else:
            w = 0.22 + 0.16 * _snoise01(p * 3.0 + t * speed * 0.5, seed)
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_bandmap(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, lo, hi = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 1.0)),
        int(params.get("lo", 0)),
        int(params.get("hi", 255)),
    )
    n = max(1, len(sorted_fx))
    a = _audio_read(params, t)
    if not a["has"]:
        for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            ef.values[orig_i][ch] = lo
        return
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        w = (a["low"] if p < 1.0 / 3.0 else (a["mid"] if p < 2.0 / 3.0 else a["high"])) * (0.6 + 0.4 * speed)
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_metronome(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    angle, center, decay = (
        float(params.get("angle", 1.0)),
        int(params.get("center", 128)),
        float(params.get("decay", 0.35)),
    )
    a = _audio_read(params, t)
    if not a["has"]:
        for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            _motor_write(ef, orig_i, 0.0, 0.0, center, 0.0)
        return
    sweep = _tri01(a["beat_phase"]) * 2.0 - 1.0
    rad = 255.0 * angle * (0.7 + 0.3 * math.exp(-a["beat_phase"] / max(0.01, decay)))
    for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        _motor_write(ef, orig_i, sweep, 0.0, center, rad)


def _fx_bassdrive(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, lo, hi = float(params.get("speed", 1.0)), int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    a = _audio_read(params, t)
    if not a["has"]:
        for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            ef.values[orig_i]["pump"] = lo
        return
    v_speed, base = 0.3 + a["low"] * 2.2 * speed, 0.15 + a["low"] * 0.5
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        w = base + 0.7 * (0.5 + 0.5 * math.sin((p * 2.0 + t * v_speed) * math.pi * 2.0))
        ef.values[orig_i]["pump"] = int(lo + _clamp01(w) * (hi - lo))


def _fx_breath(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, lo, hi = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 1.0)),
        int(params.get("lo", 0)),
        int(params.get("hi", 255)),
    )
    n = max(1, len(sorted_fx))
    a = _audio_read(params, t)
    if not a["has"]:
        for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            ef.values[orig_i][ch] = lo
        return
    rms_eff = max(0.25, a["rms"]) * speed
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        ph = (a["beat_phase"] + (seq_i / max(1, n - 1)) * 0.15) % 1.0
        w = (0.5 - 0.5 * math.cos(ph * math.pi * 2.0)) * rms_eff
        if ph < 0.5:
            w += a["low"] * 0.25 * (0.5 - 0.5 * math.cos(ph * math.pi * 2.0))
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_onsetripple(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, decay, lo, hi = (
        float(params.get("speed", 1.0)),
        float(params.get("decay", 0.5)),
        int(params.get("lo", 0)),
        int(params.get("hi", 255)),
    )
    n = max(1, len(sorted_fx))
    a = _audio_read(params, t)
    if not a["has"]:
        for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            ef.values[orig_i]["pump"] = lo
        return
    r = a["beat_phase"]
    amp = (0.35 + 0.65 * a["onset"]) * speed * math.exp(-r / max(0.01, decay))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        w = amp * _gauss(abs(seq_i / max(1, n - 1) - 0.5) - r * 0.55, 0.06)
        ef.values[orig_i]["pump"] = int(lo + _clamp01(w) * (hi - lo))


def _fx_spectilt(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, angle, center = (
        float(params.get("speed", 1.0)),
        float(params.get("angle", 1.0)),
        int(params.get("center", 128)),
    )
    a = _audio_read(params, t)
    if not a["has"]:
        for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            _motor_write(ef, orig_i, 0.0, 0.0, center, 0.0)
        return
    denom = a["low"] + a["mid"] + a["high"]
    centroid = (a["low"] * 0.15 + a["mid"] * 0.5 + a["high"] * 0.85) / denom if denom > 1e-6 else 0.5
    tilt = max(-1.0, min(1.0, (centroid - 0.5) * 2.0))
    rad = 255.0 * angle
    wobble = math.sin(t * speed * math.pi * 0.6) * 0.12
    for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        _motor_write(ef, orig_i, tilt * 0.85, wobble, center, rad)
