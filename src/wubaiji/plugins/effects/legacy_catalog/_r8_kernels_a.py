"""R8 legacy effect compute kernels (part A: math helpers and sub-families 1-3)."""

from __future__ import annotations

import math
from typing import Any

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
from wubaiji.plugins.effects.registry import EffectFrame


def _snoise01(x: float, seed: int) -> float:
    i = math.floor(x)
    f = x - i
    a = _hash01(i, seed)
    b = _hash01(i + 1, seed)
    return a + (b - a) * _smooth01(f)


def _fbm01_core(x: float, seed: int, octaves: int = 4) -> float:
    amp, freq, total, norm = 0.5, 1.0, 0.0, 0.0
    for o in range(octaves):
        total += amp * _snoise01(x * freq, seed + o * 101)
        norm += amp
        amp *= 0.5
        freq *= 2.0
    return total / max(1e-6, norm)


def _fbm01(x: float, seed: int, octaves: int = 4) -> float:
    total, amp, norm, freq = 0.0, 1.0, 0.0, 1.0
    for _ in range(max(1, octaves)):
        total += amp * _snoise01(x * freq, seed)
        norm += amp
        amp *= 0.5
        freq *= 2.0
    return total / max(1e-9, norm)


def _gauss(x: float, sigma: float) -> float:
    return math.exp(-(x * x) / max(1e-9, 2.0 * sigma * sigma))


def _motor_write(ef: EffectFrame, orig_i: int, x: float, y: float, center: int, rad: float) -> None:
    ef.values[orig_i]["motor_x"] = int(max(0, min(255, center + x * rad)))
    ef.values[orig_i]["motor_y"] = int(max(0, min(255, center + y * rad)))


# ── Core R8 (8) ───────────────────────────────────────────────────────────────


def _fx_mirror_ripple(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    speed, freq = float(params.get("speed", 0.8)), float(params.get("spatial_freq", 4.0))
    seed, src = int(params.get("seed", 0)), max(1, int(params.get("sources", 2)))
    n = max(1, len(sorted_fx))
    k, om = freq * math.pi, 2.0 * math.pi * speed
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        pos = seq_i / max(1, n - 1)
        acc = 0.0
        for s in range(src):
            cx = 0.18 + 0.64 * _hash01(s + 1, seed)
            for mx in (cx, -cx, 2.0 - cx):
                d = abs(pos - mx)
                acc += math.cos(k * d - om * t) * (0.5 / (1.0 + d * 1.8))
        w = 0.5 + 0.5 * _clamp01(0.5 + acc)
        ef.values[orig_i]["pump"] = int(lo + w * (hi - lo))


def _fx_wind_streaks(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    speed, seed, gusts = (
        float(params.get("speed", 0.5)),
        int(params.get("seed", 0)),
        max(1, int(params.get("sources", 3))),
    )
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        pos = seq_i / max(1, n - 1)
        acc = 0.0
        for g in range(gusts):
            c = (_hash01(g, seed) + t * speed * (0.10 + 0.08 * _hash01(g, seed + 5))) % 1.0
            sig = 0.06 + 0.10 * _hash01(g, seed + 9)
            d = pos - c
            if d > 0.5:
                d -= 1.0
            if d < -0.5:
                d += 1.0
            acc += math.exp(-(d * d) / (2.0 * sig * sig))
        w = 0.25 + 0.55 * min(1.0, acc)
        ef.values[orig_i]["pump"] = int(lo + w * (hi - lo))


def _fx_surge_breaker(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    speed, freq = float(params.get("speed", 0.5)), float(params.get("spatial_freq", 2.0))
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        pos = seq_i / max(1, n - 1)
        cyc = (t * speed * 0.3 + pos * freq) % 1.0
        if cyc < 0.62:
            w = 0.12 + 0.78 * _smooth01(cyc / 0.62)
        elif cyc < 0.82:
            col = (cyc - 0.62) / 0.20
            w = 0.9 * math.exp(-col * 3.2) + 0.18 * (1.0 - col)
        else:
            w = 0.18 * (1.0 - (cyc - 0.82) / 0.18) + 0.08
        ef.values[orig_i]["pump"] = int(lo + _clamp01(w) * (hi - lo))


def _fx_plasma(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    speed, freq, seed = (
        float(params.get("speed", 0.6)),
        float(params.get("spatial_freq", 3.0)),
        int(params.get("seed", 0)),
    )
    n = max(1, len(sorted_fx))
    p0 = _hash01(seed + 3, seed) * 6.28318
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        x = (seq_i / max(1, n - 1)) * freq * 6.28318
        acc = (
            math.sin(x * 1.0 + t * speed * 1.7 + p0)
            + math.sin(x * 2.7 - t * speed * 1.1 + p0 * 0.6)
            + math.sin(x * 4.1 + t * speed * 0.7 + p0 * 1.3)
            + math.sin(x * 7.3 - t * speed * 2.3 + p0 * 1.9)
        )
        w = 0.5 + acc * 0.125
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_noise_flow(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    speed, freq, seed = (
        float(params.get("speed", 0.8)),
        float(params.get("spatial_freq", 3.0)),
        int(params.get("seed", 0)),
    )
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        pos = seq_i / max(1, n - 1)
        w = _fbm01_core(pos * freq + t * speed * 0.6, seed)
        ef.values[orig_i][ch] = int(lo + w * (hi - lo))


def _fx_candle(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch = str(params.get("ch_type", "dimmer"))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    speed, seed = float(params.get("speed", 1.0)), int(params.get("seed", 0))
    f = int(t * speed * 13.0)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        flick = _hash01(f * 3 + seq_i * 7, seed)
        gust_ph = (t * speed * 0.07 + _hash01(seq_i, seed + 11)) % 1.0
        gust = 0.5 - 0.5 * math.cos(gust_ph * 6.28318)
        w = 0.80 + 0.16 * (flick - 0.5) + 0.10 * (0.5 - gust) * math.sin(flick * 6.28318)
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_firefly_field(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    center = int(params.get("center", 128))
    rad = 127.0 * _clamp01(float(params.get("angle", 1.0)))
    speed, seed = float(params.get("speed", 1.0)), int(params.get("seed", 0))
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        pos = seq_i / max(1, n - 1)
        u = pos * 2.0 - 1.0
        burst = (t * speed * 0.085 + pos * 0.6 + _hash01(seq_i % 7, seed)) % 1.0
        env = math.exp(-(((burst - 0.5) * 2.0) ** 2) * 2.2)
        ph = _hash01(seq_i, seed + 3)
        blink = max(0.0, math.sin((t * speed * 2.0 + ph) * 6.28318)) ** 3
        sway = math.sin(burst * 6.28318 * 2.0)
        x = 0.42 * env * sway * (0.55 + 0.45 * u)
        y = 0.55 * env * (0.28 + 0.72 * blink) - 0.1
        _motor_write(ef, orig_i, x, y, center, rad)


def _fx_focus_beam(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    center = int(params.get("center", 128))
    rad = 127.0 * _clamp01(float(params.get("angle", 1.0)))
    speed = float(params.get("speed", 0.5))
    n = max(1, len(sorted_fx))
    fcx = 0.72 * math.sin(t * speed * 0.23 * 6.28318)
    fcy = 0.55 * math.sin(t * speed * 0.17 * 6.28318 + 2.1)
    fd = 0.35 + 0.85 * (0.5 - 0.5 * math.cos(t * speed * 0.14 * 6.28318))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        u = (seq_i / max(1, n - 1)) * 2.0 - 1.0
        ax = math.atan((u - fcx) / fd) / (math.pi * 0.5)
        ay = math.atan(-fcy / fd) / (math.pi * 0.5)
        _motor_write(ef, orig_i, ax, ay, center, rad)


# ── R8 Water (8) ──────────────────────────────────────────────────────────────


def _fx_polka(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, width = float(params.get("speed", 0.8)), float(params.get("width", 0.15))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    head, accent = (t * speed * 3.0) % 1.0, (t * speed * 3.0 + 0.5) % 1.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        w = 0.0
        d1 = abs(p - head)
        if d1 < width:
            w = max(w, 1.0 - ((d1 / width) * 2.0 - 1.0) ** 2)
        d2 = abs(p - accent)
        if d2 < width * 0.6:
            w = max(w, 0.5 * (1.0 - ((d2 / (width * 0.6)) * 2.0 - 1.0) ** 2))
        ef.values[orig_i]["pump"] = int(lo + _clamp01(w) * (hi - lo))


def _fx_tulip(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, width = float(params.get("speed", 0.4)), float(params.get("width", 0.45))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    ph = (t * speed) % 1.0
    stem = _smooth01(ph / 0.40) if ph < 0.45 else 1.0
    bloom = _smooth01((ph - 0.35) / 0.30) if ph < 0.75 else 1.0
    hold = 1.0 - (_smooth01((ph - 0.80) / 0.20) if ph >= 0.80 else 1.0)
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        col = _gauss(p - 0.5, 0.06) * stem
        rim = _gauss(p - (0.5 - width * bloom), 0.05) + _gauss(p - (0.5 + width * bloom), 0.05)
        w = (col + 0.85 * rim * bloom) * hold
        ef.values[orig_i]["pump"] = int(lo + _clamp01(w) * (hi - lo))


def _fx_fanlayers(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, lo, hi = float(params.get("speed", 0.5)), int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    layers = ((1.0, 0.14, 1.0), (2.0, 0.09, 0.7), (3.0, 0.05, 0.5))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        w = sum(amp * _gauss(p - ((t * speed * mult) % 1.0), sigma) for mult, sigma, amp in layers)
        ef.values[orig_i]["pump"] = int(lo + _clamp01(w) * (hi - lo))


def _fx_curtain(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, count, width = float(params.get("speed", 0.3)), int(params.get("count", 6)), float(params.get("width", 0.06))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    drift = (t * speed) % 1.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        gap = 1.0 if ((p * count + drift) % 1.0) < width else 0.0
        sway = 1.0 - 0.08 * math.sin(p * math.pi * 2.0 + t * speed * 2.0)
        ef.values[orig_i]["pump"] = int(lo + _clamp01(gap * sway) * (hi - lo))


def _fx_gallop(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, freq = float(params.get("speed", 0.6)), float(params.get("spatial_freq", 3.0))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        squeezed = p + 0.12 * math.sin(p * math.pi * 4.0 - t * speed * 2.0)
        u = (squeezed * freq + t * speed) % 1.0
        w = u / 0.30 if u < 0.30 else 1.0 - (u - 0.30) / 0.70
        ef.values[orig_i]["pump"] = int(lo + _clamp01(w) * (hi - lo))


def _fx_chop(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, freq, seed = (
        float(params.get("speed", 1.2)),
        float(params.get("spatial_freq", 6.0)),
        int(params.get("seed", 0)),
    )
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        v = _fbm01(p * freq + t * speed, seed, 5)
        w = v * v * (1.5 - 0.5 * v)
        ef.values[orig_i]["pump"] = int(lo + _clamp01(w) * (hi - lo))


def _fx_rings(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, count = float(params.get("speed", 0.7)), int(params.get("count", 3))
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        w = 0.0
        for k in range(max(1, count)):
            src = 0.5 if count == 1 else k / (count - 1)
            r = ((t * speed + k / max(1, count)) % 1.0) * 0.55
            w += _gauss(abs(p - src) - r, 0.06)
        ef.values[orig_i]["pump"] = int(lo + _clamp01(w) * (hi - lo))


def _fx_crown(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    speed, count, width = (
        float(params.get("speed", 0.5)),
        max(1, int(params.get("count", 7))),
        float(params.get("width", 0.3)),
    )
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        col = _gauss(p - 0.5, 0.05) * 0.9
        tooth = 0.0
        for k in range(max(1, count)):
            tp = 0.5 - width / 2.0 + (((k + t * speed) % 1.0) / count) * width
            tooth = max(tooth, _gauss(p - tp, 0.015))
        ef.values[orig_i]["pump"] = int(lo + _clamp01(col + 0.75 * tooth) * (hi - lo))


# ── R8 Scan (8) ───────────────────────────────────────────────────────────────


def _fx_comet(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, decay = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.6)),
        max(1e-6, float(params.get("decay", 0.15))),
    )
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    head = (t * speed) % 1.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        d = head - p
        w = max(math.exp(-d / decay) if 0.0 <= d <= 0.5 else 0.0, _gauss(d, 0.03))
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_dualsweep(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, width = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.5)),
        float(params.get("width", 0.08)),
    )
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    h1 = (t * speed) % 1.0
    h2 = 1.0 - h1
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        w = _gauss(p - h1, width) + 0.8 * _gauss(p - h2, width)
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_cross(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, width = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.5)),
        float(params.get("width", 0.05)),
    )
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    h1, h2 = (t * speed) % 1.0, (t * speed * 1.618) % 1.0
    cross_flash = 1.0 if abs(h1 - h2) < width * 3.0 else 0.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        w = _gauss(p - h1, width) + _gauss(p - h2, width) + cross_flash * 0.5 * _gauss(p - (h1 + h2) * 0.5, width * 2.0)
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_boomerang(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, width = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.4)),
        float(params.get("width", 0.05)),
    )
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    pos = 0.05 + 0.9 * _smooth01(_tri01(t * speed))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        ef.values[orig_i][ch] = int(lo + _clamp01(_gauss(p - pos, width)) * (hi - lo))


def _fx_meteor(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, count, seed = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 1.0)),
        int(params.get("count", 4)),
        int(params.get("seed", 0)),
    )
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        w = 0.0
        for k in range(max(1, count)):
            sk = seed + k * 101
            start = _hash01(k, sk)
            vk = 0.4 + 0.8 * _hash01(k, sk + 1)
            period = 2.0 + 3.0 * _hash01(k, sk + 2)
            phase = ((t * speed * vk / period) + _hash01(k, sk + 3)) % 1.0
            if phase < 0.22:
                length = 0.2 + 0.4 * _hash01(k, sk + 4)
                u = phase / 0.22
                d = start + u * length - p
                if 0.0 <= d <= 0.12:
                    w = max(w, math.sin(u * math.pi) * math.exp(-d / 0.05))
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_snake(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, decay = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.5)),
        max(1e-6, float(params.get("decay", 0.25))),
    )
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    phase = t * speed * math.pi
    head = 0.5 - 0.5 * math.cos(phase)
    d_sign = 1.0 if math.sin(phase) > 0.0 else -1.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        d = (head - p) * d_sign
        w = max(math.exp(-d / decay) if 0.0 <= d <= 0.5 else 0.0, _gauss((p - head) * d_sign * -1.0, 0.03))
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_relay(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, count = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.6)),
        max(1, int(params.get("count", 4))),
    )
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    u = (t * speed) % 1.0
    seg = min(count - 1, int(u * count))
    local = u * count - seg
    handoff = 1.0 if local < 0.06 else 0.0
    baton = seg / count + (local * local) / count
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        w = _gauss(p - baton, 0.04)
        if handoff:
            w = max(w, 0.6 * _gauss(p - seg / count, 0.02))
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))


def _fx_pingpong(
    ef: EffectFrame,
    t: float,
    sorted_fx: list[tuple[int, Any]],
    fdefs: dict[str, Any],
    params: dict[str, Any],
    fps: float,
) -> None:
    ch, speed, width = (
        str(params.get("ch_type", "dimmer")),
        float(params.get("speed", 0.7)),
        float(params.get("width", 0.05)),
    )
    lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
    n = max(1, len(sorted_fx))
    p1, p2 = _tri01(t * speed), _tri01(t * speed * 1.4 + 0.5)
    clash = 0.6 if abs(p1 - p2) < 0.04 else 0.0
    for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
        p = seq_i / max(1, n - 1)
        w = (
            0.75 * _gauss(p - p1, width)
            + 0.5 * _gauss(p - p2, width)
            + clash * _gauss(p - (p1 + p2) * 0.5, width * 2.0)
        )
        ef.values[orig_i][ch] = int(lo + _clamp01(w) * (hi - lo))
