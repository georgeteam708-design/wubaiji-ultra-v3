"""Shared waveform, clamping, easing, and hash math helpers for legacy effect families."""

from __future__ import annotations

import math
from typing import Any, Final

TWO_PI: Final[float] = 2.0 * math.pi


def clamp_u8(v: float) -> int:
    return max(0, min(255, round(float(v))))


def clamp_i(v: float, lo: int = 0, hi: int = 255) -> int:
    return max(lo, min(hi, int(v)))


def clamp_r(v: float, lo: int = 0, hi: int = 255) -> int:
    return max(lo, min(hi, round(v)))


def clamp01(v: float) -> float:
    return 0.0 if v < 0.0 else (1.0 if v > 1.0 else float(v))


def clamp_range(v: Any, lo: float, hi: float) -> float:
    try:
        return max(lo, min(hi, float(v)))
    except (TypeError, ValueError):
        return lo


def smooth01(x: float) -> float:
    t = clamp01(x)
    return t * t * (3.0 - 2.0 * t)


def smoothstep(a: float, b: float, x: float) -> float:
    if b <= a:
        return 0.0 if x < a else 1.0
    t = clamp01((x - a) / (b - a))
    return t * t * (3.0 - 2.0 * t)


def ease_out(t: float) -> float:
    tc = clamp01(t)
    return 1.0 - (1.0 - tc) ** 2


def ease_in_out(t: float) -> float:
    return smooth01(t)


def ease_in_out_raw(t: float) -> float:
    return t * t * (3.0 - 2.0 * t)


def sine_01(t: float) -> float:
    return (math.sin(TWO_PI * t) + 1.0) / 2.0


def sine_raw(x: float) -> float:
    return math.sin(TWO_PI * x)


def triangle_01(t: float) -> float:
    return 1.0 - abs(2.0 * (t % 1.0) - 1.0)


def tri_raw(x: float) -> float:
    return 2.0 * abs(2.0 * (x % 1.0) - 1.0) - 1.0


def sawtooth_01(t: float) -> float:
    return t % 1.0


def saw_raw(x: float) -> float:
    return 2.0 * (x % 1.0) - 1.0


def pulse_raw(x: float, w: float = 0.5) -> float:
    return 1.0 if (x % 1.0) < max(0.01, min(0.99, clamp01(w))) else -1.0


def bounce_raw(x: float) -> float:
    v = 1.0 - abs(2.0 * (x % 1.0) - 1.0)
    return 2.0 * v * v * (3.0 - 2.0 * v) - 1.0


def smooth_raw(x: float) -> float:
    tri = tri_raw(x)
    u = (tri + 1.0) * 0.5
    return (u * u * (3.0 - 2.0 * u)) * 2.0 - 1.0


def wave_bipolar(wtype: str, x: float) -> float:
    if wtype == "三角":
        return tri_raw(x)
    if wtype == "锯齿上":
        return saw_raw(x)
    if wtype == "锯齿下":
        return -saw_raw(x)
    if wtype == "弹跳":
        return bounce_raw(x)
    if wtype == "脉冲":
        return pulse_raw(x, 0.5)
    if wtype == "平滑":
        return smooth_raw(x)
    return sine_raw(x)


def elastic(t: float, bounces: int = 3, decay: float = 4.0) -> float:
    return math.exp(-decay * t) * abs(math.sin(bounces * math.pi * t))


def elastic_wrap(t: float, bounces: int = 3, decay: float = 4.0) -> float:
    xm = t % 1.0
    return math.exp(-decay * xm) * abs(math.sin(bounces * math.pi * xm))


def dist_2d(x1: float, y1: float, x2: float, y2: float) -> float:
    return math.hypot(x1 - x2, y1 - y2)


def gaussian_wave(p: float, duty: float) -> float:
    sig = max(0.02, duty * 0.25)
    return math.exp(-((p - 0.5) ** 2) / (2.0 * sig * sig))


def hash01_lcg(seed: int) -> float:
    h = (int(seed) * 1103515245 + 12345) & 0x7FFFFFFF
    h ^= h >> 11
    h = (h * 2654435761) & 0xFFFFFFFF
    return (h & 0xFFFF) / 65535.0


def hash01_pair(i: int, seed: int) -> float:
    x = (i * 2654435761 + seed * 2246822519) & 0xFFFFFFFF
    x ^= x >> 15
    x = (x * 2246822519) & 0xFFFFFFFF
    x ^= x >> 13
    return (x & 0xFFFFFF) / float(0x1000000)


def hash_f(seed: int) -> float:
    h = (int(seed) * 1619 + 31337) & 0xFFFFFF
    h = ((h >> 8) ^ h) * 0x6C62272E & 0xFFFFFF
    return (h & 0xFFFF) / 65535.0


__all__ = [
    "TWO_PI",
    "bounce_raw",
    "clamp01",
    "clamp_i",
    "clamp_r",
    "clamp_range",
    "clamp_u8",
    "dist_2d",
    "ease_in_out",
    "ease_in_out_raw",
    "ease_out",
    "elastic",
    "elastic_wrap",
    "gaussian_wave",
    "hash01_lcg",
    "hash01_pair",
    "hash_f",
    "pulse_raw",
    "saw_raw",
    "sawtooth_01",
    "sine_01",
    "sine_raw",
    "smooth01",
    "smooth_raw",
    "smoothstep",
    "tri_raw",
    "triangle_01",
    "wave_bipolar",
]
