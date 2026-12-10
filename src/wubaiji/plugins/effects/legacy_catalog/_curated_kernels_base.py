"""Core curated effect kernels (scalar/env/chase/rand/breathe/color/motor/fountain/formation/array/seq/water)."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any, Final

from wubaiji.plugins.effects.legacy_catalog._base import (
    LegacyComputeFn,
    clamp01,
    hsv_to_rgb,
    kelvin_rgb,
    smooth01,
    vnoise,
)
from wubaiji.plugins.effects.legacy_catalog._curated_poses import FORMSEQ_LIB, formation_pose
from wubaiji.plugins.effects.legacy_catalog._math_helpers import TWO_PI as _TWO
from wubaiji.plugins.effects.legacy_catalog._math_helpers import gaussian_wave
from wubaiji.plugins.effects.registry import EffectFrame
from wubaiji.plugins.effects.width_support import native_chase_byte, scalar_at, scalar_sampler, temporal_finish


def ease_val(x: float, mode: str) -> float:
    x = clamp01(x)
    if mode == "smooth":
        return x * x * (3.0 - 2.0 * x)
    if mode == "in":
        return x * x
    if mode == "out":
        return 1.0 - (1.0 - x) * (1.0 - x)
    return x


def _trapz_wave(p: float, duty: float) -> float:
    rise = max(1e-4, (1.0 - duty) * 0.5)
    if p < rise:
        return p / rise
    if p < rise + duty:
        return 1.0
    if p < rise + duty + rise:
        return 1.0 - (p - rise - duty) / rise
    return 0.0


def _stairsin_wave(p: float, duty: float) -> float:
    v = 0.5 - 0.5 * math.cos(p * _TWO)
    steps = max(2, round(2 + duty * 8))
    return min(1.0, math.floor(v * steps) / max(1, steps - 1))


_WAVESHAPE_FNS: Final[dict[str, Callable[[float, float], float]]] = {
    "sine": lambda p, _d: 0.5 - 0.5 * math.cos(p * _TWO),
    "tri": lambda p, _d: 1.0 - abs(2.0 * p - 1.0),
    "saw_up": lambda p, _d: p,
    "saw_down": lambda p, _d: 1.0 - p,
    "square": lambda p, duty: 1.0 if p < duty else 0.0,
    "pulse": lambda p, duty: 1.0 if p < duty * 0.5 else 0.0,
    "expo": lambda p, _d: p * p,
    "log": lambda p, _d: 1.0 - (1.0 - p) * (1.0 - p),
    "bounce": lambda p, _d: abs(math.sin(p * math.pi * 2.0)) * (1.0 - p),
    "fold": lambda p, _d: 1.0 - abs((2.0 * p) % 2.0 - 1.0),
    "notch": lambda p, _d: 0.0 if 0.4 < p < 0.6 else 1.0,
    "twin": lambda p, _d: 0.5 - 0.5 * math.cos(p * 4.0 * math.pi),
    "trapz": _trapz_wave,
    "gauss": gaussian_wave,
    "rectsin": lambda p, _d: abs(math.sin(p * _TWO)),
    "skewtri": lambda p, duty: (lambda pk: p / pk if p < pk else (1.0 - p) / (1.0 - pk))(min(0.99, max(0.01, duty))),
    "dpulse": lambda p, duty: 1.0 if (p < duty * 0.5 or (0.5 <= p < 0.5 + duty * 0.5)) else 0.0,
    "flattop": lambda p, _d: min(1.0, (0.5 - 0.5 * math.cos(p * _TWO)) * 1.6),
    "stairsin": _stairsin_wave,
}


def _waveshape(shape: str, phase: float, duty: float = 0.5) -> float:
    p = phase % 1.0
    fn = _WAVESHAPE_FNS.get(shape)
    return fn(p, duty) if fn is not None else (0.5 - 0.5 * math.cos(p * _TWO))


def euclid(k: int, n: int) -> list[int]:
    if n <= 0:
        return []
    pattern: list[int] = []
    bucket = 0
    for _ in range(n):
        bucket += k
        if bucket >= n:
            bucket -= n
            pattern.append(1)
        else:
            pattern.append(0)
    return pattern


def _scalar_kernel(shape: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "dimmer")), int(params.get("lo", 0)), int(params.get("hi", 255))
        speed, freq, duty, ease = (
            float(params.get("speed", 1.0)),
            float(params.get("spatial_freq", 1.0)),
            float(params.get("duty", 0.5)),
            str(params.get("ease", "linear")),
        )
        n = max(1, len(sorted_fx))
        sampler = scalar_sampler(shape, params, t, n, _waveshape)
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            ph = (seq_i / max(1, n - 1)) * freq - t * speed
            w = ease_val(scalar_at(sampler, shape, ph, duty, _waveshape), ease)
            ef.values[orig_i][ch] = int(lo + w * (hi - lo))

    return fn


def _envelope_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "dimmer")), int(params.get("lo", 0)), int(params.get("hi", 255))
        speed = float(params.get("speed", 1.0))
        a, d = float(params.get("attack", 0.1)), float(params.get("decay", 0.3))
        steps, spread, seed = int(params.get("steps", 4)), float(params.get("spread", 0.0)), int(params.get("seed", 0))
        n = max(1, len(sorted_fx))
        period = 1.0 / max(0.01, speed)
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = seq_i / max(1, n - 1)
            ph = ((t + pos * spread * period) % period) / period
            if kind == "adsr":
                if ph < a:
                    w = ph / max(1e-4, a)
                elif ph < a + d:
                    w = 1.0 - 0.4 * (ph - a) / max(1e-4, d)
                elif ph < 0.8:
                    w = 0.6
                else:
                    w = 0.6 * (1.0 - (ph - 0.8) / 0.2)
            elif kind == "sh":
                w = vnoise(int(t * speed) + seq_i * 7, seed)
            elif kind == "step":
                w = math.floor(ph * steps) / max(1, steps - 1)
            elif kind == "ramp_hold":
                w = min(1.0, ph / 0.6) if ph < 0.85 else 0.0
            elif kind == "slew":
                w = smooth01(0.5 - 0.5 * math.cos(ph * _TWO))
            elif kind == "pluck":
                w = math.exp(-ph / max(0.02, d))
            elif kind == "swell":
                w = smooth01(min(1.0, ph / max(0.02, a)))
            elif kind == "multistrike":
                hits = max(2, steps)
                w = math.exp(-((ph * hits) % 1.0) / max(0.02, d))
            else:
                w = ph
            ef.values[orig_i][ch] = int(lo + clamp01(w) * (hi - lo))
        temporal_finish(("time", kind), ef, params, sorted_fx)

    return fn


def _chase_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "dimmer")), int(params.get("lo", 0)), int(params.get("hi", 255))
        speed, width, tail, direction = (
            float(params.get("speed", 1.0)),
            float(params.get("width", 0.18)),
            float(params.get("tail", 0.5)),
            str(params.get("direction", "正向")),
        )
        n = max(1, len(sorted_fx))
        head = (t * speed) % 1.0
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = _apply_dir(seq_i / max(1, n - 1), direction)
            dist = (pos - head) % 1.0
            if kind == "comet":
                w = math.exp(-dist / max(0.01, width)) if dist < tail else 0.0
            elif kind == "dot":
                w = 1.0 if dist < width else 0.0
            elif kind == "scan":
                w = 1.0 if min(dist, (head - pos) % 1.0) < width else 0.0
            elif kind == "wipe":
                w = 1.0 if pos < head else 0.0
            elif kind == "wave-saw-tool":
                w = smooth01(1.0 - abs(dist) / max(0.01, width)) if dist < width * 2 else 0.0
            elif kind == "bounce":
                w = math.exp(-abs(pos - (1.0 - abs(((t * speed) % 2.0) - 1.0))) / max(0.01, width))
            elif kind == "marquee":
                grp = max(2, round(1.0 / max(0.05, width)))
                w = 1.0 if (int(seq_i + t * speed * grp) % grp) == 0 else 0.0
            elif kind == "kitt":
                w = math.exp(-abs(pos - (1.0 - abs(((t * speed) % 2.0) - 1.0))) / max(0.01, width))
            elif kind == "build":
                w = 1.0 if pos <= head else 0.0
            elif kind == "dissolve":
                w = 0.0 if pos <= head else 1.0
            elif kind == "jumpseq":
                w = 1.0 if ((vnoise(seq_i, 17) - head) % 1.0) < width else 0.0
            elif kind == "collide":
                d1, d2 = (pos - head) % 1.0, (1.0 - pos - head) % 1.0
                w = max(
                    math.exp(-d1 / max(0.01, width)) if d1 < tail else 0.0,
                    math.exp(-d2 / max(0.01, width)) if d2 < tail else 0.0,
                )
            elif kind == "multihead":
                heads = max(2, int(params.get("heads", 3)))
                w = 0.0
                for hh in range(heads):
                    d = (pos - (head + hh / heads)) % 1.0
                    w = max(w, math.exp(-d / max(0.01, width)) if d < tail else 0.0)
            elif kind == "levelbar":
                w = 1.0 if pos <= (0.5 - 0.5 * math.cos(t * speed * _TWO)) else 0.0
            elif kind == "mirror":
                d = ((abs(pos - 0.5) * 2.0) - head) % 1.0
                w = math.exp(-d / max(0.01, width)) if d < tail else 0.0
            else:
                w = 1.0 if dist < width else 0.0
            ef.values[orig_i][ch] = native_chase_byte(kind, (pos, head, t, n), params, (w, lo, hi), clamp01)

    return fn


def _random_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "dimmer")), int(params.get("lo", 0)), int(params.get("hi", 255))
        speed, density, seed = (
            float(params.get("speed", 1.0)),
            float(params.get("density", 0.3)),
            int(params.get("seed", 0)),
        )
        n = max(1, len(sorted_fx))
        tick = int(t * speed * 6)
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = seq_i / max(1, n - 1)
            r = vnoise(seq_i * 13 + tick, seed)
            if kind == "sparkle":
                w = 1.0 if r < density else 0.0
            elif kind == "twinkle":
                base = vnoise(seq_i, seed)
                w = smooth01(0.5 + 0.5 * math.sin(t * speed * 2 + base * 6.28)) if base < density + 0.4 else 0.1
            elif kind == "jitter":
                w = 0.5 + (r - 0.5) * density * 2.0
            elif kind == "perlin":
                a, b = vnoise(seq_i, seed), vnoise(seq_i + 1, seed)
                w = a + (b - a) * smooth01((t * speed * 0.3) % 1.0)
            elif kind == "popcorn":
                period = max(1, int(8 / max(0.05, density)))
                t_pop = int(t * speed * 4)
                bin_i = (t_pop + seq_i * 7) % period
                ignite = vnoise(seq_i * 13 + (t_pop - bin_i), seed) < density
                w = math.exp(-bin_i / max(1.0, period * 0.35)) if ignite else 0.0
            elif kind == "glitch":
                rg = vnoise(seq_i * 5 + int(t * speed * 8), seed)
                w = rg if rg > (1.0 - density) else (0.0 if rg < density * 0.5 else 0.15)
            elif kind == "lightning":
                ph = (t * speed * 6) % 1.0
                strike = vnoise(seq_i // 3 + tick, seed) < density * 0.5
                w = (1.0 if ph < 0.1 else 0.4 * math.exp(-(ph - 0.1) * 6)) if strike else 0.0
            elif kind == "ripple":
                acc = 0.0
                for k in range(3):
                    tt = (t * speed + vnoise(k, seed) * 3.0) % 3.0
                    c = vnoise(k + int((t * speed) / 3.0), seed + 1)
                    d = abs(pos - c)
                    acc = max(acc, math.cos(d * 12 - tt * 6) * math.exp(-tt * 0.8) * math.exp(-d * 4))
                w = clamp01(acc)
            else:
                w = r
            ef.values[orig_i][ch] = int(lo + clamp01(w) * (hi - lo))

    return fn


def _breathe_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "dimmer")), int(params.get("lo", 0)), int(params.get("hi", 255))
        speed, spread = float(params.get("speed", 0.5)), float(params.get("spread", 0.0))
        n = max(1, len(sorted_fx))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            ph = t * speed + (seq_i / max(1, n - 1)) * spread
            if kind == "breathe":
                w = smooth01(0.5 - 0.5 * math.cos(ph * _TWO))
            elif kind == "heartbeat":
                p = ph % 1.0
                w = math.exp(-((p - 0.1) ** 2) / 0.004) + 0.6 * math.exp(-((p - 0.3) ** 2) / 0.004)
            elif kind == "tide":
                w = 0.5 - 0.5 * math.cos(ph * _TWO) + 0.15 * math.sin(ph * 6.0 * math.pi)
            else:
                w = 0.5 - 0.5 * math.cos(ph * _TWO)
            ef.values[orig_i][ch] = int(lo + clamp01(w) * (hi - lo))
        temporal_finish(("time", kind), ef, params, sorted_fx)

    return fn


def _color_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        speed, sat, bright = (
            float(params.get("speed", 0.3)),
            float(params.get("saturation", 1.0)),
            float(params.get("brightness", 1.0)),
        )
        freq, spread, seed = (
            float(params.get("spatial_freq", 1.0)),
            float(params.get("spread", 0.0)),
            int(params.get("seed", 0)),
        )
        k_lo, k_hi = float(params.get("k_lo", 2700)), float(params.get("k_hi", 6500))
        n = max(1, len(sorted_fx))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = seq_i / max(1, n - 1)
            if kind == "rainbow":
                r, g, b = hsv_to_rgb((pos * freq + t * speed) % 1.0, sat, bright)
            elif kind == "hue_rot":
                r, g, b = hsv_to_rgb((t * speed + pos * spread) % 1.0, sat, bright)
            elif kind == "colortemp":
                w = 0.5 - 0.5 * math.cos((t * speed + pos * spread) * _TWO)
                rk, gk, bk = kelvin_rgb(k_lo + w * (k_hi - k_lo))
                r, g, b = int(rk * bright), int(gk * bright), int(bk * bright)
            elif kind == "plasma":
                v = math.sin(pos * 6 * freq + t * speed) + math.sin(pos * 9 * freq - t * speed * 1.3)
                r, g, b = hsv_to_rgb((0.5 + 0.5 * v / 2.0) % 1.0, sat, bright)
            elif kind == "perlin_color":
                a, bb = vnoise(seq_i, seed), vnoise(seq_i + 1, seed)
                r, g, b = hsv_to_rgb((a + (bb - a) * smooth01((t * speed) % 1.0)) % 1.0, sat, bright)
            elif kind == "fire":
                fl = 0.5 + 0.5 * math.sin(t * speed * 3 + pos * 8) * vnoise(seq_i, int(t * 4))
                r, g, b = hsv_to_rgb(0.02 + 0.08 * fl, 1.0, clamp01(0.4 + fl) * bright)
            elif kind == "warmcool":
                w = 0.5 - 0.5 * math.cos((t * speed + pos) * _TWO)
                r, g, b = kelvin_rgb(2400 + w * 4000)
            elif kind == "dualtone":
                w = 0.5 + 0.5 * math.cos((t * speed + pos * freq) * _TWO)
                h = (float(params.get("hue_a", 0.0)) * w + float(params.get("hue_b", 0.55)) * (1.0 - w)) % 1.0
                r, g, b = hsv_to_rgb(h, sat, bright)
            elif kind == "tricolor":
                h = [0.0, 0.33, 0.66][int((t * speed + pos) * 3) % 3]
                r, g, b = hsv_to_rgb(h, sat, bright)
            elif kind == "colorpulse":
                pulse = max(0.0, math.sin((t * speed + pos) * math.pi))
                r, g, b = hsv_to_rgb((pos * freq + t * speed * 0.2) % 1.0, sat, bright * pulse)
            elif kind == "colorwave":
                w = 0.5 - 0.5 * math.cos((pos * freq - t * speed) * _TWO)
                r, g, b = hsv_to_rgb((0.55 + 0.25 * w) % 1.0, sat, bright * (0.4 + 0.6 * w))
            elif kind == "starfield":
                lit = vnoise(seq_i, int(t * speed * 2)) < 0.25
                r, g, b = hsv_to_rgb(vnoise(seq_i, 7), sat * 0.6, bright if lit else 0.05)
            elif kind == "sparkles":
                v = math.sin(pos * 3 + t * speed) + 0.5 * math.sin(pos * 7 - t * speed * 0.6)
                r, g, b = hsv_to_rgb((0.4 + 0.18 * v) % 1.0, sat, bright * clamp01(0.4 + 0.4 * v))
            elif kind == "ocean":
                v = 0.5 - 0.5 * math.cos((pos * freq - t * speed) * _TWO)
                r, g, b = hsv_to_rgb((0.5 + 0.08 * v) % 1.0, sat, bright * (0.5 + 0.5 * v))
            else:
                r, g, b = hsv_to_rgb((pos + t * speed) % 1.0, sat, bright)
            ef.values[orig_i]["R"], ef.values[orig_i]["G"], ef.values[orig_i]["B"] = r, g, b

    return fn


def _motor_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        speed, amp, spread = (
            float(params.get("speed", 0.5)),
            float(params.get("amplitude", 1.0)),
            float(params.get("spread", 0.0)),
        )
        fx_ratio, fy_ratio, center = (
            float(params.get("freq_x", 1.0)),
            float(params.get("freq_y", 1.0)),
            int(params.get("center", 128)),
        )
        n = max(1, len(sorted_fx))
        rad = 127.0 * max(0.0, min(1.0, amp))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = seq_i / max(1, n - 1)
            ph = t * speed * _TWO + pos * spread * _TWO
            if kind == "circle":
                x, y = math.cos(ph), math.sin(ph)
            elif kind == "ellipse":
                x, y = math.cos(ph), 0.5 * math.sin(ph)
            elif kind == "fig8":
                x, y = math.sin(ph), math.sin(2.0 * ph)
            elif kind == "lissajous":
                x, y = math.sin(fx_ratio * ph), math.sin(fy_ratio * ph + math.pi / 2.0)
            elif kind == "spiral":
                rr = (t * speed * 0.3) % 1.0
                x, y = rr * math.cos(ph * 3.0), rr * math.sin(ph * 3.0)
            elif kind == "rose":
                r = math.cos(fx_ratio * ph)
                x, y = r * math.cos(ph), r * math.sin(ph)
            elif kind == "sweep":
                x, y = math.sin(ph), 0.0
            elif kind == "ballyhoo":
                x = math.sin(ph) + 0.4 * (vnoise(int(t * 3), seq_i) - 0.5)
                y = math.cos(ph * 1.3) + 0.4 * (vnoise(int(t * 3) + 1, seq_i) - 0.5)
            elif kind == "pingpong":
                x, y = 1.0 - abs(((t * speed) % 2.0) - 1.0) * 2.0, 0.0
            elif kind == "square_path":
                seg = (ph / _TWO) % 1.0
                if seg < 0.25:
                    x, y = -1.0 + 8.0 * seg, -1.0
                elif seg < 0.5:
                    x, y = 1.0, -1.0 + 8.0 * (seg - 0.25)
                elif seg < 0.75:
                    x, y = 1.0 - 8.0 * (seg - 0.5), 1.0
                else:
                    x, y = -1.0, 1.0 - 8.0 * (seg - 0.75)
            elif kind == "star":
                pts = int(max(2, fx_ratio))
                rr = 0.5 + 0.5 * math.cos(pts * ph)
                x, y = rr * math.cos(ph), rr * math.sin(ph)
            elif kind == "precess":
                drift = t * speed * 0.2
                x, y = math.cos(ph) + 0.3 * math.cos(drift), math.sin(ph) + 0.3 * math.sin(drift)
            elif kind == "spiral_up":
                rr = 0.3 + 0.7 * (0.5 - 0.5 * math.cos(t * speed * 0.5))
                x, y = rr * math.cos(ph * 2.0), rr * math.sin(ph * 2.0)
            elif kind == "rwalk":
                gx, gy = vnoise(int(t * speed * 2), seq_i) - 0.5, vnoise(int(t * speed * 2) + 99, seq_i) - 0.5
                x, y = math.sin(ph) * 0.5 + gx, math.cos(ph) * 0.5 + gy
            else:
                x, y = math.cos(ph), math.sin(ph)
            ef.values[orig_i]["motor_x"] = int(max(0, min(255, center + x * rad)))
            ef.values[orig_i]["motor_y"] = int(max(0, min(255, center + y * rad)))

    return fn


def _fountain_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "pump")), int(params.get("lo", 0)), int(params.get("hi", 255))
        speed, width = float(params.get("speed", 1.0)), float(params.get("width", 0.2))
        attack, decay, direction = (
            float(params.get("attack", 0.1)),
            float(params.get("decay", 0.4)),
            str(params.get("direction", "正向")),
        )
        n = max(1, len(sorted_fx))
        ph = (t * speed) % 1.0
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = _apply_dir(seq_i / max(1, n - 1), direction)
            if kind == "burst":
                w = (
                    ph / max(1e-4, attack)
                    if ph < attack
                    else (1.0 - (ph - attack) / max(1e-4, decay) if ph < attack + decay else 0.0)
                )
            elif kind == "supershoot":
                lp = (ph - pos * 0.3) % 1.0
                w = smooth01(min(1.0, lp / 0.5)) if lp < 0.7 else smooth01((1.0 - lp) / 0.3)
            elif kind == "chase":
                w = math.exp(-((pos - ph) % 1.0) / max(0.01, width))
            elif kind == "crown":
                w = 0.5 - 0.5 * math.cos(ph * _TWO)
            elif kind == "willow":
                w = (1.0 - pos) * (0.7 + 0.3 * math.sin(t * speed * 2 + pos * 6))
            elif kind == "bloom":
                w = math.exp(-((ph - abs(pos - 0.5) * 2.0) % 1.0) / max(0.01, width))
            elif kind == "cross":
                w = 0.5 - 0.5 * math.cos((ph + (seq_i % 2) * 0.5) * _TWO)
            elif kind == "wave":
                w = 0.5 - 0.5 * math.cos((pos * 2 - ph) * _TWO)
            elif kind == "spiral_arr":
                w = 0.5 - 0.5 * math.cos((pos * 4 - ph * 2) * _TWO)
            elif kind == "jumping":
                lp = (ph - pos * 0.5) % 1.0
                w = math.sin(lp * math.pi)
            elif kind == "fan":
                w = smooth01(1.0 - abs(pos - clamp01(ph)) * 2.0)
            elif kind == "wall":
                w = 0.5 - 0.5 * math.cos(ph * _TWO) * (0.6 + 0.4 * math.sin(pos * 6))
            elif kind == "tide":
                w = 0.5 - 0.5 * math.cos(ph * _TWO) + 0.12 * math.sin(ph * 6 * math.pi + pos * 3)
            elif kind == "step_water":
                w = math.floor(((ph + pos) % 1.0) * 4) / 3.0
            else:
                w = 0.5 - 0.5 * math.cos(ph * _TWO)
            ef.values[orig_i][ch] = int(lo + clamp01(w) * (hi - lo))
        temporal_finish(("fountain", kind), ef, params, sorted_fx)

    return fn


def _formation_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        angle, center, axis, mirror = (
            float(params.get("angle", 1.0)),
            int(params.get("center", 128)),
            str(params.get("axis", "双轴XY")),
            bool(params.get("mirror", False)),
        )
        n = max(1, len(sorted_fx))
        rad = 127.0 * max(0.0, min(1.0, angle))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = seq_i / max(1, n - 1)
            u = abs(pos * 2.0 - 1.0) if mirror else (pos * 2.0 - 1.0)
            x, y = formation_pose(kind, u, pos, seq_i, n, t, params)
            px, py = int(max(0, min(255, center + x * rad))), int(max(0, min(255, center + y * rad)))
            if axis == "单轴X":
                ef.values[orig_i]["motor_x"] = px
            elif axis == "单轴Y":
                ef.values[orig_i]["motor_y"] = py
            else:
                ef.values[orig_i]["motor_x"], ef.values[orig_i]["motor_y"] = px, py

    return fn


def _formseq_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        speed, hold = float(params.get("speed", 0.3)), float(params.get("hold", 0.6))
        seq = params.get("_seq") or FORMSEQ_LIB.get(kind, ["circle"])
        m, center, axis, angle = (
            len(seq),
            int(params.get("center", 128)),
            str(params.get("axis", "双轴XY")),
            float(params.get("angle", 1.0)),
        )
        n = max(1, len(sorted_fx))
        rad = 127.0 * max(0.0, min(1.0, angle))
        gphase = (t * speed) % m
        idx = int(gphase)
        frac = gphase - idx
        blend = 0.0 if frac < hold else ((tt := (frac - hold) / max(1e-4, 1.0 - hold)) * tt * (3.0 - 2.0 * tt))
        k_cur, k_nxt = seq[idx % m], seq[(idx + 1) % m]
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = seq_i / max(1, n - 1)
            u = pos * 2.0 - 1.0
            x0, y0 = formation_pose(k_cur, u, pos, seq_i, n, t, params)
            x1, y1 = formation_pose(k_nxt, u, pos, seq_i, n, t, params)
            px = int(max(0, min(255, center + (x0 + (x1 - x0) * blend) * rad)))
            py = int(max(0, min(255, center + (y0 + (y1 - y0) * blend) * rad)))
            if axis == "单轴X":
                ef.values[orig_i]["motor_x"] = px
            elif axis == "单轴Y":
                ef.values[orig_i]["motor_y"] = py
            else:
                ef.values[orig_i]["motor_x"], ef.values[orig_i]["motor_y"] = px, py

    return fn


def _array_weight(kind: str, pos: float, seq_i: int, t: float, p: dict[str, Any]) -> float:
    speed, groups = float(p.get("speed", 1.0)), max(1, int(p.get("groups", 4)))
    ph, par, gp = t * speed, (1.0 if seq_i % 2 == 0 else -1.0), pos * groups
    if kind == "cover":
        return 1.0 - abs(((gp - ph) % 1.0) * 2.0 - 1.0)
    if kind == "cascade":
        local_ph = ph - int(gp) * 0.7
        return max(0.0, math.sin(local_ph * math.pi)) if 0.0 <= (local_ph % (groups * 0.7)) < 1.0 else 0.0
    if kind == "relay":
        local = (ph - int(gp) * 0.5) % (groups * 0.5)
        return max(0.0, math.sin(local * math.pi)) if local < 1.0 else 0.0
    if kind == "overlap":
        return clamp01(0.5 + 0.5 * (math.sin((gp - ph) * _TWO) * 0.6 + math.sin((gp - ph * 1.3) * _TWO) * 0.4))
    if kind == "mirror":
        return 1.0 - abs((((abs(pos - 0.5) * 2.0) * groups - ph) % 1.0) * 2.0 - 1.0)
    if kind == "zipperfill":
        return 1.0 if (abs(pos - 0.5) * 2.0) < (ph % 1.0) else 0.0
    if kind == "parity":
        return 0.5 + 0.5 * math.cos(ph * _TWO) * par
    if kind == "breathe_grp":
        return 0.5 - 0.5 * math.cos((ph + int(gp) / groups) * _TWO)
    if kind == "stepcover":
        return 1.0 if int(gp) < int((ph % 1.0) * (groups + 1)) else 0.1
    if kind == "ripplegrp":
        return 0.5 - 0.5 * math.cos((ph - abs(int(gp) - groups / 2.0) * 0.3) * _TWO)
    if kind == "dualflow":
        return max(1.0 - abs(((gp - ph) % 1.0) * 2.0 - 1.0), 1.0 - abs((((1.0 - pos) * groups - ph) % 1.0) * 2.0 - 1.0))
    if kind == "peakdrift":
        d = min(abs(pos - (ph % 1.0)), 1.0 - abs(pos - (ph % 1.0)))
        return math.exp(-(d * d) / (2.0 * (0.5 / groups) ** 2))
    if kind == "rotate":
        return 1.0 if int(gp) == (int(ph * groups) % groups) else 0.1
    if kind == "wavefront":
        return 0.5 - 0.5 * math.cos((pos - ph) * _TWO * groups)
    return 0.5 - 0.5 * math.cos((gp - ph) * _TWO)


def _array_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "dimmer")), int(params.get("lo", 0)), int(params.get("hi", 255))
        n = max(1, len(sorted_fx))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            w = _array_weight(kind, seq_i / max(1, n - 1), seq_i, t, params)
            ef.values[orig_i][ch] = int(lo + clamp01(w) * (hi - lo))

    return fn


_SEQ_LIB: dict[str, list[tuple[str, str]]] = {
    "intro_arc": [("breathe", "breathe"), ("scalar", "sine"), ("chase", "comet"), ("rand", "sparkle")],
    "climax": [("scalar", "sine"), ("chase", "comet"), ("rand", "sparkle"), ("scalar", "square")],
    "calm_storm": [("breathe", "breathe"), ("scalar", "tri"), ("rand", "jitter")],
    "color_journey": [("color", "rainbow"), ("color", "fire"), ("color", "sparkles")],
    "static_dyn": [("breathe", "breathe"), ("chase", "dot"), ("breathe", "breathe")],
    "build_drop": [("scalar", "saw_up"), ("rand", "sparkle"), ("scalar", "square"), ("breathe", "breathe")],
    "pulse_run": [("scalar", "pulse"), ("chase", "comet"), ("scalar", "square")],
    "wave_suite": [("scalar", "sine"), ("scalar", "tri"), ("scalar", "fold"), ("scalar", "twin")],
    "night_day": [("breathe", "breathe"), ("scalar", "saw_up"), ("rand", "sparkle"), ("scalar", "saw_down")],
    "heartbeat_run": [("breathe", "heartbeat"), ("chase", "comet"), ("breathe", "heartbeat")],
    "spark_flow": [("rand", "sparkle"), ("scalar", "sine"), ("chase", "dot")],
    "rise_fall": [("scalar", "saw_up"), ("scalar", "sine"), ("scalar", "saw_down")],
    "groove": [("scalar", "square"), ("scalar", "pulse"), ("chase", "comet")],
    "ambient_drift": [("breathe", "breathe"), ("rand", "perlin"), ("scalar", "sine")],
    "festival": [("chase", "comet"), ("rand", "sparkle"), ("scalar", "square"), ("chase", "dot")],
    "ocean_seq": [("scalar", "sine"), ("breathe", "tide"), ("scalar", "twin")],
    "fire_seq": [("rand", "jitter"), ("scalar", "expo"), ("rand", "sparkle")],
    "march_seq": [("scalar", "square"), ("chase", "dot"), ("scalar", "pulse")],
    "dream_seq": [("breathe", "breathe"), ("color", "rainbow"), ("rand", "perlin")],
    "finale": [
        ("scalar", "sine"),
        ("chase", "comet"),
        ("rand", "sparkle"),
        ("scalar", "square"),
        ("breathe", "breathe"),
    ],
}


def _look_weight(look: tuple[str, str], pos: float, seq_i: int, t: float, p: dict[str, Any]) -> float:
    kind, var = look
    speed = float(p.get("speed", 1.0))
    if kind == "scalar":
        return _waveshape(var, pos * float(p.get("spatial_freq", 1.0)) - t * speed, float(p.get("duty", 0.5)))
    if kind == "chase":
        width = float(p.get("width", 0.15))
        dist = (pos - (t * speed) % 1.0) % 1.0
        if var == "comet":
            return math.exp(-dist / max(0.01, width)) if dist < 0.6 else 0.0
        return 1.0 if dist < width else 0.0
    if kind == "rand":
        return (
            1.0
            if vnoise(seq_i * 13 + int(t * speed * 6), int(p.get("seed", 0))) < float(p.get("density", 0.3))
            else 0.0
        )
    if kind == "breathe":
        return smooth01(0.5 - 0.5 * math.cos(t * speed * _TWO))
    if kind == "color":
        return 0.5 - 0.5 * math.cos((pos + t * speed) * _TWO)
    return 0.5 - 0.5 * math.cos(t * speed * _TWO)


def _seq_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "dimmer")), int(params.get("lo", 0)), int(params.get("hi", 255))
        speed, hold = float(params.get("speed", 0.3)), float(params.get("hold", 0.6))
        looks = params.get("_looks") or _SEQ_LIB.get(kind, [("breathe", "breathe")])
        m, n = len(looks), max(1, len(sorted_fx))
        gphase = (t * speed) % m
        idx = int(gphase)
        frac = gphase - idx
        blend = 0.0 if frac < hold else ((tt := (frac - hold) / max(1e-4, 1.0 - hold)) * tt * (3.0 - 2.0 * tt))
        l0, l1 = looks[idx % m], looks[(idx + 1) % m]
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = seq_i / max(1, n - 1)
            w0, w1 = _look_weight(l0, pos, seq_i, t, params), _look_weight(l1, pos, seq_i, t, params)
            ef.values[orig_i][ch] = int(lo + clamp01(w0 + (w1 - w0) * blend) * (hi - lo))

    return fn


def _wrapdist(a: float, b: float) -> float:
    d = abs(a - b)
    return min(d, 1.0 - d)


def _apply_dir(pos: float, direction: str) -> float:
    if direction == "反向":
        return 1.0 - pos
    if direction == "中心向外":
        return abs(pos - 0.5) * 2.0
    if direction == "两侧向中":
        return 1.0 - abs(pos - 0.5) * 2.0
    return pos


_PUMP_WAVE_KINDS: Final[frozenset[str]] = frozenset(
    {
        "wavewall",
        "arch_static",
        "arch_move",
        "crown",
        "willow",
        "peacock_open",
        "peacock_close",
        "peaks",
        "swell",
        "tide",
    }
)


def _pump_wave_height(
    kind: str,
    pos: float,
    u: float,
    au: float,
    seq_i: int,
    ph: float,
    freq: float,
    groups: int,
    span: float,
    bend: float,
    seed: int,
) -> float:
    if kind == "wavewall":
        return 0.5 - 0.5 * math.cos((pos * freq - ph) * _TWO)
    if kind == "arch_static":
        return clamp01(1.0 - (u * span) ** 2) * (0.6 + 0.4 * math.sin(ph * _TWO))
    if kind == "arch_move":
        return clamp01(1.0 - ((u - math.sin(ph)) * span) ** 2)
    if kind == "crown":
        return 0.5 - 0.5 * math.cos((ph + pos * freq) * _TWO)
    if kind == "willow":
        return clamp01((1.0 - au**bend) * (0.65 + 0.35 * math.sin(ph * 2 + pos * 6)))
    if kind == "peacock_open":
        return (0.15 + 0.85 * au) * (0.5 - 0.5 * math.cos(ph * _TWO))
    if kind == "peacock_close":
        return (0.15 + 0.85 * au) * (0.5 + 0.5 * math.cos(ph * _TWO))
    if kind == "peaks":
        base = 0.4 + 0.6 * vnoise(int(pos * groups * 3) + seq_i, seed)
        return clamp01(base * (0.7 + 0.3 * math.sin(ph + pos * 4)))
    if kind == "swell":
        return smooth01(0.5 - 0.5 * math.cos(ph * _TWO))
    return clamp01(0.5 - 0.4 * math.cos(ph * _TWO) + 0.28 * math.sin(ph * 3 + pos * _TWO * 2))


def _pump_cascade_height(pos: float, ph: float, groups: int, edge_comp: bool) -> float:
    grp = int(pos * groups)
    if edge_comp:
        gmax = max(1, groups - 1)
        local = clamp01(ph * (1.0 + gmax * 0.6) - (min(grp, gmax) / gmax) * (gmax * 0.6))
        return max(0.0, math.sin(local * math.pi))
    local = (ph - grp * 0.6) % max(1.0, groups * 0.6)
    return max(0.0, math.sin(local * math.pi)) if local < 1.0 else 0.0


def _pump_seq_height(
    kind: str,
    pos: float,
    au: float,
    par: float,
    ph: float,
    width: float,
    groups: int,
    steps: int,
    heads: int,
    edge_comp: bool,
) -> float:
    if kind == "runjet":
        d = _wrapdist(pos, ph % 1.0)
        return math.exp(-(d * d) / (2 * max(0.01, width) ** 2))
    if kind == "runjet_multi":
        return max(
            math.exp(-(_wrapdist(pos, (ph + k / heads) % 1.0) ** 2) / (2 * max(0.01, width) ** 2)) for k in range(heads)
        )
    if kind == "cascade":
        return _pump_cascade_height(pos, ph, groups, edge_comp)
    if kind == "opposing":
        return clamp01(0.5 + 0.5 * par * math.cos(ph * _TWO))
    if kind == "spiral":
        return 0.5 - 0.5 * math.cos((pos * groups - ph) * _TWO)
    if kind == "bloom":
        return 0.5 - 0.5 * math.cos((au - ph) * _TWO)
    if kind == "stair_water":
        if edge_comp:
            local = clamp01(ph * 2.0 - pos)
            return math.floor(local * (steps - 1e-9)) / max(1, steps - 1)
        return math.floor(((pos + ph) % 1.0) * steps) / max(1, steps - 1)
    if kind == "supershoot_salvo":
        lp = ph % 1.0
        return smooth01(lp / 0.5) if lp < 0.5 else max(0.0, 1.0 - (lp - 0.5) / 0.2)
    if kind == "supershoot_seq":
        lp = clamp01(ph * 1.5 - pos * 0.5) if edge_comp else ((ph - pos * 0.5) % 1.0)
        return smooth01(lp / 0.5) if lp < 0.5 else max(0.0, 1.0 - (lp - 0.5) / 0.2)
    if kind == "pulse_surge":
        pp = ph % 1.0
        return clamp01(math.exp(-((pp - 0.1) ** 2) / 0.004) + 0.6 * math.exp(-((pp - 0.3) ** 2) / 0.004))
    if kind == "geyser":
        cyc = (ph * 0.5 + pos * 0.1) % 1.0
        return (0.1 + 0.15 * cyc / 0.6) if cyc < 0.6 else (1.0 if cyc < 0.75 else (1.0 - (cyc - 0.75) / 0.25) * 0.4)
    return 0.5 - 0.5 * math.cos(ph * _TWO)


def _pump_height(kind: str, pos: float, u: float, seq_i: int, n: int, t: float, p: dict[str, Any]) -> float:
    speed, freq, width = float(p.get("speed", 1.0)), float(p.get("spatial_freq", 1.0)), float(p.get("width", 0.18))
    groups, span, bend = max(1, int(p.get("groups", 3))), float(p.get("span", 1.0)), float(p.get("bend", 2.0))
    steps, seed, heads = max(2, int(p.get("steps", 4))), int(p.get("seed", 0)), max(1, int(p.get("heads", 3)))
    edge_comp = bool(p.get("edge_compensate", False))
    ph, au, par = t * speed, abs(u), (1.0 if seq_i % 2 == 0 else -1.0)
    if kind in _PUMP_WAVE_KINDS:
        return _pump_wave_height(kind, pos, u, au, seq_i, ph, freq, groups, span, bend, seed)
    return _pump_seq_height(kind, pos, au, par, ph, width, groups, steps, heads, edge_comp)


def _valve_open(kind: str, pos: float, u: float, seq_i: int, t: float, p: dict[str, Any]) -> float:
    speed, duty, width = float(p.get("speed", 1.0)), float(p.get("duty", 0.4)), float(p.get("width", 0.15))
    groups, density, spread = max(1, int(p.get("groups", 3))), float(p.get("density", 0.4)), float(p.get("spread", 0.0))
    steps, pulses, seed = max(1, int(p.get("steps", 8))), max(1, int(p.get("pulses", 4))), int(p.get("seed", 0))
    edge_comp, ph, au = bool(p.get("edge_compensate", False)), t * speed, abs(u)
    if kind == "chop":
        return 1.0 if (ph % 1.0) < duty else 0.0
    if kind == "chop_fast":
        return 1.0 if ((ph % 1.0) < duty and vnoise(seq_i + int(ph * 2), seed) < density) else 0.0
    if kind == "dblclick":
        return 1.0 if ((ph * 2) % 1.0) < duty else 0.0
    if kind == "breach":
        return max(0.0, 1.0 - (ph % 1.0) / max(0.02, duty))
    if kind in {"pulsetrain", "euclid"}:
        pat = euclid(max(1, min(pulses, steps)), max(1, steps))
        idx = int(ph * steps) % len(pat)
        return 1.0 if pat[idx if kind == "pulsetrain" else (idx + seq_i) % len(pat)] else 0.0
    if kind == "flow_breath":
        return smooth01(0.5 - 0.5 * math.cos((ph + pos * spread) * _TWO))
    if kind == "probgate":
        return 1.0 if vnoise(int(ph * steps) + seq_i * 3, seed) < density else 0.0
    if kind == "runner":
        if edge_comp:
            w = max(0.01, width)
            sweep = -w + ph * (1.0 + w)
            return 1.0 if 0.0 <= (pos - sweep) < w else 0.0
        return 1.0 if ((pos - ph % 1.0) % 1.0) < width else 0.0
    if kind == "wavewindow":
        d = _wrapdist(pos, ph % 1.0)
        return smooth01(1.0 - d / max(0.01, width)) if d < width else 0.0
    if kind == "opposing":
        return 1.0 if (seq_i % 2) == (int(ph * 2) % 2) else 0.0
    if kind == "banks":
        return 1.0 if int(pos * groups) == (int(ph * groups) % groups) else 0.0
    if kind == "relay":
        return 1.0 if ((ph - int(pos * groups) / groups) % 1.0) < (1.0 / groups) else 0.0
    if kind == "zipper":
        return 1.0 if au < (ph % 1.0) else 0.0
    if kind == "stair_banks":
        return 1.0 if int(pos * groups) < int((ph % 1.0) * (groups + 1)) else 0.0
    if kind == "headon":
        head = ph % 1.0
        return 1.0 if (((pos - head) % 1.0) < width or (((1.0 - pos) - head) % 1.0) < width) else 0.0
    if kind == "sparkle":
        return 1.0 if vnoise(seq_i * 13 + int(ph * 4), seed) < density else 0.0
    return 1.0 if (ph % 1.0) < duty else 0.0


def _pumpform_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        lo, hi, direction = int(params.get("lo", 0)), int(params.get("hi", 255)), str(params.get("direction", "正向"))
        n = max(1, len(sorted_fx))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = _apply_dir(seq_i / max(1, n - 1), direction)
            w = _pump_height(kind, pos, pos * 2.0 - 1.0, seq_i, n, t, params)
            ef.values[orig_i]["pump"] = int(lo + clamp01(w) * (hi - lo))

    return fn


def _valvegate_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        lo, hi, direction = int(params.get("lo", 0)), int(params.get("hi", 255)), str(params.get("direction", "正向"))
        n = max(1, len(sorted_fx))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = _apply_dir(seq_i / max(1, n - 1), direction)
            w = _valve_open(kind, pos, pos * 2.0 - 1.0, seq_i, t, params)
            ef.values[orig_i]["valve"] = int(lo + clamp01(w) * (hi - lo))

    return fn


def _watercombo_sample(kind: str, pos: float, u: float, t: float, p: dict[str, Any]) -> tuple[float, float]:
    speed, freq, groups = float(p.get("speed", 1.0)), float(p.get("spatial_freq", 1.0)), max(1, int(p.get("groups", 3)))
    gate_thr, width, ph, au = float(p.get("gate_thr", 0.15)), float(p.get("width", 0.15)), t * speed, abs(u)
    if kind == "peacock":
        op = 0.5 - 0.5 * math.cos(ph * _TWO)
        return (0.15 + 0.85 * au) * op, (1.0 if au < op else 0.0)
    if kind == "runner":
        d = (pos - (ph % 1.0)) % 1.0
        return (math.exp(-d / max(0.01, width * 2)) if d < 0.6 else 0.0), (1.0 if d < width else 0.0)
    if kind == "cascade":
        c = 0.5 - 0.5 * math.cos((pos * groups - ph) * _TWO)
        return c, (1.0 if c > 0.5 else 0.0)
    if kind == "arch":
        breath = 0.5 + 0.5 * math.sin(ph * _TWO)
        return clamp01(1.0 - u * u) * breath, (1.0 if au < breath else 0.0)
    if kind == "salvo":
        lp = ph % 1.0
        pw = smooth01(min(1.0, lp / 0.3)) if lp < 0.3 else max(0.0, 1.0 - (lp - 0.3) / 0.3)
        return pw, (1.0 if lp < 0.55 else 0.0)
    if kind == "crown":
        c = 0.5 - 0.5 * math.cos((ph + pos * freq) * _TWO)
        return c, (1.0 if c > 0.3 else 0.0)
    if kind == "wavewall":
        h = 0.5 - 0.5 * math.cos((pos * freq - ph) * _TWO)
        return h, (1.0 if h > gate_thr else 0.0)
    if kind == "geyser":
        cyc = (ph * 0.5 + pos * 0.1) % 1.0
        if cyc < 0.6:
            return 0.1 + 0.1 * cyc / 0.6, (1.0 if cyc > 0.5 else 0.0)
        if cyc < 0.75:
            return 1.0, 1.0
        return (1.0 - (cyc - 0.75) / 0.25) * 0.4, 0.0
    h = 0.5 - 0.5 * math.cos(ph * _TWO)
    return h, (1.0 if h > gate_thr else 0.0)


def _watercombo_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        plo, phi, direction = int(params.get("lo", 0)), int(params.get("hi", 255)), str(params.get("direction", "正向"))
        n = max(1, len(sorted_fx))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = _apply_dir(seq_i / max(1, n - 1), direction)
            pw, vw = _watercombo_sample(kind, pos, pos * 2.0 - 1.0, t, params)
            ef.values[orig_i]["pump"] = int(plo + clamp01(pw) * (phi - plo))
            ef.values[orig_i]["valve"] = int(clamp01(vw) * 255)

    return fn


_VALVE_KINDS = frozenset(
    {
        "chop",
        "chop_fast",
        "dblclick",
        "breach",
        "pulsetrain",
        "flow_breath",
        "euclid",
        "probgate",
        "runner",
        "wavewindow",
        "opposing",
        "banks",
        "relay",
        "zipper",
        "stair_banks",
        "headon",
        "sparkle",
    }
)
_COMBO_KINDS = frozenset({"peacock", "runner", "cascade", "arch", "salvo", "crown", "wavewall", "geyser"})
_WATERSHOW_LIB: dict[str, list[str]] = {
    "overture": ["swell", "wavewall", "crown", "peacock_open"],
    "runner_show": ["runner", "wavewindow", "banks", "runjet"],
    "cascade_show": ["cascade", "opposing", "relay", "cascade"],
    "ode_water": ["salvo", "crown", "peacock_open", "willow"],
    "tide_song": ["tide", "swell", "wavewall", "bloom"],
    "peacock_show": ["peacock_open", "arch_static", "crown", "peacock_close"],
    "geyser_show": ["geyser", "swell", "runjet", "tide"],
    "music_water": ["euclid", "chop", "runner", "banks"],
    "walldance": ["wavewall", "bloom", "spiral", "arch_static"],
    "finale_water": ["supershoot_salvo", "salvo", "crown", "swell"],
    "dawn_water": ["swell", "arch_move", "bloom", "peacock_open"],
    "storm_water": ["chop_fast", "breach", "wavewindow", "headon"],
    "dragon_water": ["spiral", "runjet_multi", "wavewall", "cascade"],
    "lotus_water": ["bloom", "crown", "willow", "peacock_open"],
    "march_water": ["banks", "relay", "stair_banks", "cascade"],
    "celebr_water": ["salvo", "supershoot_salvo", "crown", "peacock_open"],
}


def _watershow_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        speed, hold = float(params.get("speed", 0.25)), float(params.get("hold", 0.6))
        seq = params.get("_water_seq") or _WATERSHOW_LIB.get(kind, ["swell"])
        m, n, plo, phi = len(seq), max(1, len(sorted_fx)), int(params.get("lo", 0)), int(params.get("hi", 255))
        gphase = (t * speed) % m
        idx = int(gphase)
        frac = gphase - idx
        blend = 0.0 if frac < hold else ((tt := (frac - hold) / max(1e-4, 1.0 - hold)) * tt * (3.0 - 2.0 * tt))
        k0, k1 = seq[idx % m], seq[(idx + 1) % m]
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = seq_i / max(1, n - 1)
            u = pos * 2.0 - 1.0

            def _sample(
                sk: str, _pos: float = pos, _u: float = u, _si: int = seq_i
            ) -> tuple[float | None, float | None]:
                if sk in _COMBO_KINDS:
                    return _watercombo_sample(sk, _pos, _u, t, params)
                if sk in _VALVE_KINDS:
                    return None, _valve_open(sk, _pos, _u, _si, t, params)
                return _pump_height(sk, _pos, _u, _si, n, t, params), None

            p0, v0 = _sample(k0)
            p1, v1 = _sample(k1)
            pw = (p0 or 0.0) + ((p1 or 0.0) - (p0 or 0.0)) * blend
            vw = (v0 or 0.0) + ((v1 or 0.0) - (v0 or 0.0)) * blend
            ef.values[orig_i]["pump"] = int(plo + clamp01(pw) * (phi - plo))
            ef.values[orig_i]["valve"] = int(clamp01(vw) * 255)

    return fn


_ICON_GLYPH: dict[str, str] = {
    "activity": "≋",
    "adjustments": "🎛",
    "adjustments-bolt": "⚡",
    "arrow-big-up": "⬆",
    "arrow-bounce": "⤴",
    "arrow-curve-right": "↪",
    "arrow-left-bar": "⇤",
    "arrow-ramp-right": "📈",
    "arrow-right-bar": "⇥",
    "arrow-up-bar": "⤒",
    "arrows-cross": "✕",
    "arrows-right": "⇉",
    "arrows-shuffle": "🔀",
    "arrows-up": "⇈",
    "atom": "⚛",
    "binary": "▦",
    "bolt": "⚡",
    "bulb": "💡",
    "chart-histogram": "📊",
    "circle-dot": "◉",
    "color-swatch": "🎨",
    "comet": "☄",
    "crown": "👑",
    "dice": "🎲",
    "droplet": "💧",
    "eraser": "▭",
    "flame": "🔥",
    "flower": "✿",
    "fold": "⋀",
    "grid-pattern": "▦",
    "grip-horizontal": "⣿",
    "heartbeat": "💓",
    "infinity": "∞",
    "layers-difference": "▤",
    "line-height": "↕",
    "lungs": "🫁",
    "magnet": "🧲",
    "math-symbols": "∑",
    "metronome": "🎼",
    "oval-vertical": "⬭",
    "palette": "🎨",
    "plant-2": "🌿",
    "point": "•",
    "polygon": "⬡",
    "rainbow": "🌈",
    "rectangular-prism": "▥",
    "ripple": "🌊",
    "rotate-clockwise": "🌀",
    "route": "🐜",
    "scan": "⫿",
    "sparkles": "✨",
    "spiral": "🌀",
    "square": "◻",
    "square-rotated": "◆",
    "stairs": "📶",
    "stairs-down": "📉",
    "stairs-up": "📶",
    "star": "★",
    "stars": "✦",
    "sunrise": "🌅",
    "temperature": "🌡",
    "trending-down": "📉",
    "trending-up": "📈",
    "triangle": "△",
    "users-group": "👥",
    "vector-spline": "∿",
    "wall": "▤",
    "wave-saw-tool": "⩘",
    "wave-sine": "〜",
    "wave-square": "⊓",
    "wind": "🌬",
    "windmill": "🌀",
    "bird": "🕊",
    "butterfly": "🦋",
    "dragonfly": "🪰",
    "peacock": "🦚",
    "bridge": "🌉",
    "wheat": "🌾",
    "heart": "❤",
    "crown2": "👑",
    "fan": "🪭",
    "fan-fold": "🪭",
    "spiral2": "🌀",
    "pendulum": "⊙",
    "seesaw": "⚖",
    "mirror": "🪞",
    "funnel": "▽",
    "zipper": "🤐",
    "dna": "🧬",
    "ripple2": "🌊",
    "dragon": "🐉",
    "horn": "📯",
    "mountain": "⛰",
    "checker": "▦",
    "fish": "🐟",
    "satellite": "🛰",
    "weave": "🪢",
    "domino": "🁢",
    "scissors": "✂",
    "cascade": "🌊",
    "school": "🐠",
    "compass": "🧭",
    "galaxy": "🌌",
    "expand": "⤢",
    "bow": "🏹",
    "flutter": "🦋",
    "swing": "🎏",
    "tornado": "🌪",
    "sequence": "🎬",
    "program": "📽",
    "film": "🎞",
    "stage": "🎭",
    "wings": "🪽",
    "phoenix": "🔥",
    "carnival": "🎪",
    "meditation": "🧘",
    "victory": "🏆",
    "kaleidoscope": "🔮",
    "march": "🚶",
    "celestial": "✦",
    "pendwave": "⊙",
    "lorenz": "🦋",
    "soliton": "〰",
    "wavepacket": "📦",
    "metaball": "🔵",
    "diffusion": "🌫",
    "warp": "🌀",
    "doppler": "📡",
    "fractal": "❄",
    "ant": "🐜",
    "vortex2": "🌀",
    "lightning": "⚡",
    "string": "🎻",
    "ecg": "💓",
    "contour": "🗺",
    "popcorn": "🍿",
    "glitch": "📺",
    "pluck": "🎸",
    "strike": "🥁",
    "marquee": "🎰",
    "scanner": "🔦",
    "stack": "🥞",
    "collide": "💥",
    "multihead": "⫶",
    "levelbar": "📊",
    "overlap": "≈",
    "relay": "🏃",
    "cover": "▦",
    "rotate2": "🔄",
    "peak": "⛰",
    "alternate": "⇄",
    "water-wall": "🌊",
    "arch": "⛩",
    "geyser": "♨",
    "peacock-water": "🦚",
    "willow-water": "🌿",
    "crown-water": "👑",
    "runjet": "💨",
    "swell": "🌊",
    "tide-water": "🌊",
    "spiral-water": "🌀",
    "bloom-water": "🌸",
    "stair-water": "📶",
    "watercannon": "🎆",
    "pulse-water": "💓",
    "peaks-water": "⛰",
    "valve-chop": "⏸",
    "valve-burst": "⚡",
    "valve-dbl": "‼",
    "breach": "🌊",
    "valve-train": "▮",
    "flow-breath": "🫁",
    "euclid-water": "◉",
    "dice-water": "🎲",
    "valve-run": "⇥",
    "wavewindow": "〰",
    "cross-water": "✕",
    "banks": "▦",
    "relay-water": "🏃",
    "zipper-water": "🤐",
    "stair-banks": "🥞",
    "headon": "💥",
    "sparkle-water": "✨",
    "water-show": "🎬",
    "water-music": "🎼",
    "water-trophy": "🏆",
    "water-combo": "⛲",
    "fountain": "⛲",
    "snowflake": "❄",
    "yin-yang": "☯",
    "bell": "🔔",
    "feather": "🪶",
    "meteor": "☄",
    "moon": "🌙",
    "hexagon": "⬡",
    "music": "🎵",
    "flare": "✨",
    "droplets": "💧",
    "ripple-up": "🌊",
}


def icon_glyph(name: str) -> str:
    return _ICON_GLYPH.get(name, name if any(ord(c) > 0x2000 for c in (name or "")) else "✨")


BASE_KERNELS: dict[str, Callable[[str], LegacyComputeFn]] = {
    "scalar": _scalar_kernel,
    "env": _envelope_kernel,
    "chase": _chase_kernel,
    "rand": _random_kernel,
    "breathe": _breathe_kernel,
    "color": _color_kernel,
    "motor": _motor_kernel,
    "fountain": _fountain_kernel,
    "formation": _formation_kernel,
    "formseq": _formseq_kernel,
    "array": _array_kernel,
    "seq": _seq_kernel,
    "pumpform": _pumpform_kernel,
    "valvegate": _valvegate_kernel,
    "watercombo": _watercombo_kernel,
    "watershow": _watershow_kernel,
}

__all__ = [
    "BASE_KERNELS",
    "_pump_height",
    "_waveshape",
    "_wrapdist",
    "ease_val",
    "euclid",
    "gaussian_wave",
    "icon_glyph",
]
