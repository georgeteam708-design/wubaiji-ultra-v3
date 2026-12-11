"""Advanced, audio-reaction, and R172 (randrun/varyspeed/foldcascade) curated kernels."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from wubaiji.plugins.effects.legacy_catalog._base import (
    LegacyComputeFn,
    clamp01,
    hsv_to_rgb,
    kelvin_rgb,
    smooth01,
    vnoise,
)
from wubaiji.plugins.effects.legacy_catalog._curated_kernels_base import (
    BASE_KERNELS,
    _pump_height,
    _waveshape,
    euclid,
)
from wubaiji.plugins.effects.legacy_catalog._curated_kernels_foldcascade import _foldcascade_kernel
from wubaiji.plugins.effects.legacy_catalog._math_helpers import TWO_PI as _TWO
from wubaiji.plugins.effects.registry import EffectFrame


def _snoise(x: float, seed: int) -> float:
    i = math.floor(x)
    a, b = vnoise(i, seed), vnoise(i + 1, seed)
    return a + (b - a) * smooth01(x - i)


def _fbm(x: float, seed: int, octaves: int = 4) -> float:
    amp, freq, total, norm = 0.5, 1.0, 0.0, 0.0
    for o in range(octaves):
        total += amp * _snoise(x * freq, seed + o * 101)
        norm += amp
        amp *= 0.5
        freq *= 2.0
    return total / max(1e-6, norm)


def _ca_rows(rule: int, n: int, seed: int) -> list[list[int]]:
    row = [1 if vnoise(i, seed) < 0.5 else 0 for i in range(n)]
    rows = [row[:]]
    for _ in range(max(8, n * 2)):
        nr = [(rule >> ((row[(i - 1) % n] << 2) | (row[i] << 1) | row[(i + 1) % n])) & 1 for i in range(n)]
        row = nr
        rows.append(row[:])
    return rows


def _logistic_orbit(seed: int, length: int = 512) -> list[float]:
    x = 0.1 + 0.8 * vnoise(seed, 7)
    orbit: list[float] = []
    for _ in range(length):
        x = 3.92 * x * (1.0 - x)
        orbit.append(x)
    return orbit


def _lorenz_orbit(seed: int, length: int = 1024) -> list[float]:
    x, y, z = 0.1 + 0.2 * vnoise(seed, 3), 0.0, 0.0
    xs: list[float] = []
    for _ in range(length + 200):
        dx = 10.0 * (y - x)
        dy = x * (28.0 - z) - y
        dz = x * y - (8.0 / 3.0) * z
        x += dx * 0.008
        y += dy * 0.008
        z += dz * 0.008
        xs.append(x)
    xs = xs[200:]
    lo, hi = min(xs), max(xs)
    rng = max(1e-6, hi - lo)
    return [(v - lo) / rng for v in xs]


def _langton_rows(n: int, seed: int) -> list[list[int]]:
    cells, ant, d = [0] * n, seed % n, 1
    rows: list[list[int]] = []
    for _ in range(max(16, n * 2)):
        d *= 1 if cells[ant] == 0 else -1
        cells[ant] ^= 1
        ant = (ant + d) % n
        rows.append(cells[:])
    return rows


_AdvCfg = tuple[float, float, float, float, int, float]


def _adv_prepare_cache(kind: str, n: int, seed: int, params: dict[str, Any]) -> Any:
    ca_rules = {"ca90": 90, "ca110": 110, "ca30": 30, "ca184": 184}
    if kind in ca_rules:
        return _ca_rows(ca_rules[kind], n, seed)
    if kind == "langton":
        return _langton_rows(n, seed)
    if kind == "chaos":
        return _logistic_orbit(seed)
    if kind == "lorenz":
        return _lorenz_orbit(seed)
    if kind == "particle":
        steps = max(2, int(params.get("steps", 10)))
        return [(vnoise(k, seed), 0.3 + 0.7 * vnoise(k, seed + 31)) for k in range(steps)]
    return None


def _adv_wave_sample(kind: str, pos: float, cfg: _AdvCfg, params: dict[str, Any]) -> float:
    t, speed, _scale, freq, seed, _density = cfg
    if kind == "fbm":
        return _fbm(pos * freq + t * speed * 0.5, seed, 4)
    if kind == "standing":
        return abs(math.sin(pos * math.pi * freq)) * (0.5 - 0.5 * math.cos(t * speed * _TWO))
    if kind == "interference":
        return 0.5 + 0.25 * (
            math.cos(abs(pos - 0.2) * freq * 6 - t * speed * 4) + math.cos(abs(pos - 0.8) * freq * 6 - t * speed * 4)
        )
    if kind == "turing":
        return smooth01(
            0.5
            + 0.18
            * (
                math.sin(pos * freq * 6.3 + t * speed)
                + math.sin(pos * freq * 9.7 - t * speed * 0.7)
                + math.sin(pos * freq * 14.1 + t * speed * 0.3)
            )
        )
    if kind == "moire":
        return 0.5 + 0.5 * math.sin(pos * freq * 6 + t * speed) * math.sin(pos * freq * 6.6 - t * speed * 0.8)
    if kind == "ripplefield":
        return 0.5 + 0.5 * math.sin(abs(pos - 0.5) * 2.0 * freq * 4 - t * speed * 4)
    if kind == "lzwave":
        return 0.5 + 0.25 * (math.sin((pos * freq - t * speed) * _TWO) + math.sin((pos * freq + t * speed) * _TWO))
    if kind == "resonant":
        return 0.5 + 0.5 * math.sin(t * speed * _TWO) * (0.7 + 0.3 * math.sin(pos * freq * 3))
    if kind == "harmonic":
        hn = max(1, int(params.get("steps", 4)))
        acc = sum((1.0 / h) * math.sin((pos * freq - t * speed) * _TWO * h) for h in range(1, hn + 1))
        return 0.5 + 0.5 * acc / max(1e-6, sum(1.0 / h for h in range(1, hn + 1)))
    if kind == "drift":
        return 0.5 + 0.5 * math.sin(pos * freq * 6 + math.sin(t * speed + pos * 3) * 2)
    if kind == "tidemodel":
        return (
            0.5
            + 0.2 * math.sin(t * speed * 0.9 + pos * 2)
            + 0.15 * math.sin(t * speed * 1.93 + pos)
            + 0.1 * math.sin(t * speed * 0.5)
        )
    modes = max(1, int(params.get("steps", 3)))
    acc = sum((1.0 / m) * math.sin(m * pos * math.pi) * math.cos(t * speed * m * 1.5) for m in range(1, modes + 1))
    return 0.5 + 0.5 * acc / max(1e-6, sum(1.0 / m for m in range(1, modes + 1)))


def _adv_field_sample(kind: str, pos: float, seq_i: int, cfg: _AdvCfg, params: dict[str, Any]) -> float:
    t, speed, scale, freq, seed, density = cfg
    if kind == "voronoi":
        best = min(
            min(
                abs(pos - ((vnoise(k, seed) + 0.1 * math.sin(t * speed + k)) % 1.0)),
                1.0 - abs(pos - ((vnoise(k, seed) + 0.1 * math.sin(t * speed + k)) % 1.0)),
            )
            for k in range(max(2, int(params.get("steps", 6))))
        )
        return 1.0 - min(1.0, best * freq * 2.0)
    if kind == "swarm":
        acc = sum(
            math.exp(
                -(
                    min(
                        abs(pos - (0.5 + 0.4 * math.sin(t * speed * (0.6 + 0.2 * k) + k * 2.1))),
                        1.0 - abs(pos - (0.5 + 0.4 * math.sin(t * speed * (0.6 + 0.2 * k) + k * 2.1))),
                    )
                    ** 2
                )
                / 0.18
            )
            for k in range(3)
        )
        return min(1.0, acc * density * 2.0)
    if kind == "avalanche":
        acc = (pos + t * speed * 0.15) % 1.0
        return acc if vnoise(int(t * speed * 0.5) + seq_i, seed) > 0.12 else (1.0 - acc) * 0.3
    if kind == "capillary":
        lvl = 0.5 - 0.5 * math.cos(t * speed * _TWO)
        return smooth01(1.0 - abs(pos - lvl) * 3.0) if pos < lvl + 0.1 else 0.0
    if kind == "geyser":
        cyc = (t * speed * 0.3 + pos * 0.2) % 1.0
        return (0.1 + 0.15 * cyc / 0.6) if cyc < 0.6 else (1.0 if cyc < 0.75 else (1.0 - (cyc - 0.75) / 0.25) * 0.4)
    if kind == "firewall":
        return clamp01(
            (1.0 - pos) * (0.6 + 0.4 * _fbm(pos * 8 + t * speed * 2, seed, 3))
            + 0.2 * math.sin(t * speed * 6 + pos * 10)
        )
    if kind == "raindrops":
        acc = sum(
            math.cos(abs(pos - vnoise(k, seed)) * freq * 8 - ((t * speed + vnoise(k, seed + 9) * 3.0) % 3.0) * 6)
            * math.exp(-((t * speed + vnoise(k, seed + 9) * 3.0) % 3.0) * 0.6)
            * math.exp(-abs(pos - vnoise(k, seed)) * 3)
            for k in range(4)
        )
        return 0.5 + 0.5 * clamp01(0.5 + acc)
    if kind == "vortex":
        d = abs(pos - 0.5) * 2.0
        return 0.5 + 0.5 * math.sin(d * freq * 5 - t * speed * 5 + d * 8)
    if kind == "gravity":
        return min(
            1.0,
            sum(
                1.0 / (1.0 + (abs(pos - (0.5 + 0.4 * math.sin(t * speed * 0.5 + k * 2.1))) * freq * 4) ** 2)
                for k in range(3)
            ),
        )
    if kind == "magnet":
        return clamp01(
            0.5
            + 0.5 / (1 + ((pos - (0.3 + 0.2 * math.sin(t * speed))) * freq * 5) ** 2)
            - 0.5 / (1 + ((pos - (0.7 - 0.2 * math.sin(t * speed))) * freq * 5) ** 2)
        )
    if kind == "metaball":
        acc = sum(
            (0.04 * scale)
            / max(
                1e-4,
                min(
                    abs(pos - (0.5 + 0.4 * math.sin(t * speed * (0.5 + 0.2 * k) + k * 2.1))),
                    1.0 - abs(pos - (0.5 + 0.4 * math.sin(t * speed * (0.5 + 0.2 * k) + k * 2.1))),
                )
                ** 2
                + 0.002,
            )
            for k in range(3)
        )
        return clamp01((acc - 1.0) * 0.6)
    sig = 0.03 + ((t * speed * 0.3) % 1.0) * 0.4 * scale
    return math.exp(-((pos - 0.5) ** 2) / (2 * sig * sig))


def _adv_motion_sample(kind: str, pos: float, seq_i: int, cfg: _AdvCfg) -> float:
    t, speed, scale, freq, seed, _density = cfg
    if kind == "warp":
        q = _fbm(pos * freq + t * speed * 0.3, seed, 3)
        return _fbm(pos * freq + 4.0 * q + t * speed * 0.2, seed + 51, 3)
    if kind == "doppler":
        src = 0.5 + 0.45 * math.sin(t * speed * 0.6)
        d = pos - src
        return 0.5 + 0.5 * math.sin(
            d * (freq * 6.0 / (1.0 + 0.6 * (1 if d >= 0 else -1) * math.sin(t * speed * 0.6))) - t * speed * 5
        )
    if kind == "fracband":
        c, z, escape_it = -0.8 + 1.6 * pos + 0.3 * math.sin(t * speed * 0.5), 0.0, 0
        for idx_it in range(24):
            escape_it = idx_it
            z = z * z + c
            if abs(z) > 2.0:
                break
        return escape_it / 24.0
    if kind == "vortexstreet":
        return clamp01(
            (0.5 + 0.5 * math.sin((pos * freq * 5 - t * speed * 4) * math.pi + (seq_i % 2) * math.pi))
            * (math.exp(-abs(pos - 0.5) * 1.5) + 0.3)
        )
    if kind == "lightningfork":
        ph = (t * speed) % 1.0
        main, branch, flash = pos < ph * 1.2, vnoise(seq_i, seed + int(t * speed)) < 0.3, ph < 0.12
        return clamp01(
            (1.0 if (main and flash) else (0.5 if (branch and flash) else 0.0))
            + 0.25 * math.exp(-ph * 4) * (1.0 if main else 0.0)
        )
    if kind == "ecg":
        lp = (pos - t * speed * 0.5) % 1.0
        return clamp01(
            0.15
            + 0.1 * math.exp(-((lp - 0.2) ** 2) / 0.001)
            - 0.15 * math.exp(-((lp - 0.46) ** 2) / 0.0002)
            + 1.0 * math.exp(-((lp - 0.5) ** 2) / 0.0002)
            - 0.2 * math.exp(-((lp - 0.54) ** 2) / 0.0003)
            + 0.25 * math.exp(-((lp - 0.72) ** 2) / 0.002)
        )
    if kind == "contour":
        return 1.0 - abs(((_fbm(pos * freq + t * speed * 0.3, seed, 4) * 6.0) % 1.0) - 0.5) * 2.0
    if kind == "damped":
        cyc = t * speed * 0.5 + pos * 0.3
        return 0.5 + 0.5 * math.cos(cyc * _TWO * 3) * math.exp(-(cyc % 1.0) * 3)
    if kind == "overshoot":
        p = (t * speed + pos * 0.4) % 1.0
        return clamp01(1.0 - math.cos(p * math.pi * 1.5) * math.exp(-p * 4)) if p < 0.6 else 1.0
    if kind == "inertia":
        return smooth01(smooth01(0.5 - 0.5 * math.cos((t * speed + pos * 0.3) * _TWO)))
    return 0.5 - 0.5 * math.cos(t * speed * _TWO / (1.0 + pos * 0.6 / max(0.2, scale)))


def _adv_bio_sample(kind: str, pos: float, seq_i: int, cfg: _AdvCfg) -> float:
    t, speed, _scale, freq, seed, _density = cfg
    if kind == "phyllotaxis":
        return 0.5 - 0.5 * math.cos(((seq_i * 0.61803398875) % 1.0 + t * speed) * _TWO)
    if kind == "fibonacci":
        return 1.0 if (int(t * speed * 4) % [1, 2, 3, 5, 8, 13, 21][seq_i % 7]) == 0 else 0.0
    if kind == "dpend":
        o = _logistic_orbit(seed + seq_i % 7)
        return o[int(t * speed * 6) % len(o)]
    if kind == "firefly":
        nat = 0.7 + 0.3 * vnoise(seq_i, seed)
        ph = (t * speed * nat + 0.15 * math.sin(t * speed * _TWO) + vnoise(seq_i, seed + 3)) % 1.0
        return 1.0 if ph < 0.12 else math.exp(-ph * 3) * 0.2
    if kind == "forestfire":
        d = pos - ((t * speed * 0.4) % 1.4 - 0.2)
        return 1.0 if 0 <= d < 0.15 else (max(0.0, 0.4 + 0.4 * vnoise(seq_i, seed)) if d < 0 else 0.05)
    if kind == "pheromone":
        return clamp01(
            (0.5 + 0.5 * math.sin(pos * freq * 4 - t * speed * 3)) * 0.3
            + math.exp(-((pos - (t * speed * 0.3) % 1.0) ** 2) / 0.05)
        )
    if kind == "startle":
        return 1.0 if abs(abs(pos - 0.5) * 2.0 - (t * speed * 0.5) % 1.0) < 0.12 else 0.05
    if kind == "shepard":
        return (
            sum(
                ((pos * (k + 1) + t * speed + k * 0.25) % 1.0) * (0.5 - 0.5 * math.cos((k + 1) * 0.5)) for k in range(4)
            )
            / 4.0
        ) % 1.0
    if kind == "physio":
        return clamp01(
            (0.5 - 0.5 * math.cos(t * speed * 0.3 * _TWO)) * 0.7
            + 0.3 * math.exp(-(((t * speed % 1.0) - 0.1) ** 2) / 0.004)
            + 0.1 * math.sin(t * speed * 0.07)
        )
    if kind == "soliton":
        c1, c2 = (t * speed * 0.3) % 1.4 - 0.2, 1.2 - (t * speed * 0.22) % 1.4
        z1, z2 = (pos - c1) * freq * 3.0, (pos - c2) * freq * 3.0
        s1 = 0.0 if abs(z1) > 300.0 else 1.0 / (math.cosh(z1) ** 2)
        s2 = 0.0 if abs(z2) > 300.0 else 1.0 / (math.cosh(z2) ** 2)
        return clamp01(s1 + s2)
    if kind == "wavepacket":
        d = pos - (t * speed * 0.3) % 1.0
        return 0.5 + 0.5 * math.exp(-(d * d) * freq * 4.0) * math.cos((pos * freq * 6 - t * speed * 5) * math.pi)
    return _fbm(pos * freq + t * speed, seed, 3)


def _adv_cached_sample(kind: str, cache: Any, pos: float, seq_i: int, t: float, speed: float, scale: float) -> float:
    if kind == "chaos":
        return float(cache[(int(t * speed * 8) + seq_i * 3) % len(cache)])
    if kind == "lorenz":
        return float(cache[(int(t * speed * 24) + seq_i * 5) % len(cache)])
    if kind == "langton":
        return float(cache[int(t * speed * 6) % len(cache)][seq_i])
    if kind in ("ca90", "ca110", "ca30", "ca184"):
        return float(cache[int(t * speed * 4) % len(cache)][seq_i])
    safe_scale = max(1e-6, float(scale))
    acc = 0.0
    for p0, v in cache:
        d = min(abs(pos - (p0 + v * t * speed * 0.3) % 1.0), 1.0 - abs(pos - (p0 + v * t * speed * 0.3) % 1.0))
        acc += math.exp(-(d * d) / (2.0 * (0.04 * safe_scale) ** 2))
    return min(1.0, acc)


_ADV_WAVE_KINDS: frozenset[str] = frozenset(
    {
        "fbm",
        "standing",
        "interference",
        "turing",
        "moire",
        "ripplefield",
        "lzwave",
        "resonant",
        "harmonic",
        "drift",
        "tidemodel",
        "string",
    }
)
_ADV_FIELD_KINDS: frozenset[str] = frozenset(
    {
        "voronoi",
        "swarm",
        "avalanche",
        "capillary",
        "geyser",
        "firewall",
        "raindrops",
        "vortex",
        "gravity",
        "magnet",
        "metaball",
        "diffusion",
    }
)
_ADV_MOTION_KINDS: frozenset[str] = frozenset(
    {
        "warp",
        "doppler",
        "fracband",
        "vortexstreet",
        "lightningfork",
        "ecg",
        "contour",
        "damped",
        "overshoot",
        "inertia",
        "pendwave",
    }
)
_ADV_CACHED_KINDS: frozenset[str] = frozenset(
    {"chaos", "lorenz", "langton", "ca90", "ca110", "ca30", "ca184", "particle"}
)


def _adv_sample(kind: str, cache: Any, pos: float, seq_i: int, cfg: _AdvCfg, params: dict[str, Any]) -> float:
    t, speed, scale, _freq, _seed, _density = cfg
    if kind in _ADV_CACHED_KINDS:
        return _adv_cached_sample(kind, cache, pos, seq_i, t, speed, scale)
    if kind in _ADV_WAVE_KINDS:
        return _adv_wave_sample(kind, pos, cfg, params)
    if kind in _ADV_FIELD_KINDS:
        return _adv_field_sample(kind, pos, seq_i, cfg, params)
    if kind in _ADV_MOTION_KINDS:
        return _adv_motion_sample(kind, pos, seq_i, cfg)
    return _adv_bio_sample(kind, pos, seq_i, cfg)


def _advanced_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "dimmer")), int(params.get("lo", 0)), int(params.get("hi", 255))
        cfg = (
            t,
            float(params.get("speed", 1.0)),
            float(params.get("scale", 1.0)),
            float(params.get("spatial_freq", 3.0)),
            int(params.get("seed", 0)),
            float(params.get("density", 0.5)),
        )
        n = max(1, len(sorted_fx))
        cache = _adv_prepare_cache(kind, n, cfg[4], params)
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = seq_i / max(1, n - 1)
            w = _adv_sample(kind, cache, pos, seq_i, cfg, params)
            ef.values[orig_i][ch] = int(lo + clamp01(w) * (hi - lo))

    return fn


_AUDIO_BEAT_KINDS: frozenset[str] = frozenset(
    {
        "beat_sync",
        "beat_chase",
        "beat_euclid",
        "beat_pulsetrain",
        "beat_burst",
        "beat_heartbeat",
        "beat_groove",
        "structure_onset_chase",
        "audio_strobe",
    }
)


def _audio_beat_sample(
    kind: str,
    seq_i: int,
    n: int,
    t_eff: float,
    bp: float,
    beat_period: float,
    a_is_beat: bool,
    a_onset: float,
    decay: float,
    sensitivity: float,
    params: dict[str, Any],
) -> float:
    if kind == "beat_sync":
        return max(0.9, math.exp(-bp / max(0.01, decay))) if a_is_beat else math.exp(-bp / max(0.01, decay))
    if kind == "beat_chase":
        active = int(t_eff / beat_period) % n if beat_period > 0 else 0
        return math.exp(-abs(seq_i - active) / 2.0) * math.exp(-bp / max(0.01, decay))
    if kind in {"beat_euclid", "beat_pulsetrain"}:
        pat = euclid(max(1, int(params.get("pulses", 5))), max(2, int(params.get("steps", 16))))
        half = beat_period / 2.0
        on = pat[(int(t_eff / half) + seq_i) % len(pat)] if half > 0 else 0
        sp = ((t_eff / half) % 1.0) if half > 0 else 0.0
        return (math.exp(-sp / max(0.01, decay)) if kind == "beat_euclid" else (1.0 - sp)) if on else 0.0
    if kind == "beat_burst":
        return 1.0 if a_is_beat else math.exp(-bp / max(0.01, decay)) * 0.5
    if kind == "beat_heartbeat":
        bar_phase = (t_eff / (beat_period * 4)) % 1.0 if beat_period > 0 else 0.0
        if bar_phase < 0.125:
            return math.exp(-bp / max(0.01, decay * 0.5))
        return 0.4 * math.exp(-bp / max(0.01, decay)) if 0.25 <= bar_phase < 0.375 else 0.0
    if kind == "beat_groove":
        beat_in_pair = int(t_eff / beat_period) % 2 if beat_period > 0 else 0
        phase = ((t_eff / beat_period + (0.25 if beat_in_pair == 1 else 0.0)) % 1.0) if beat_period > 0 else 0.0
        return math.exp(-phase / max(0.01, decay))
    if kind == "structure_onset_chase":
        if a_onset > sensitivity * 1.5 and beat_period > 0:
            return 1.0 if seq_i == ((int(a_onset * n) + int(t_eff / beat_period)) % n) else 0.0
        return 0.0
    return 1.0 if a_is_beat else math.exp(-bp / max(0.01, decay * 0.3)) * 0.3


def _audio_energy_sample(
    kind: str,
    seq_i: int,
    pos: float,
    n: int,
    t_eff: float,
    bp: float,
    bands: tuple[float, float, float, float],
    a_onset: float,
    a_bpm: float,
    a_beat_phase: float,
    cfg: tuple[float, float, float, float],
    params: dict[str, Any],
) -> float:
    a_rms, a_low, a_mid, a_high = bands
    rate, decay, sensitivity, spread = cfg
    if kind == "energy_follow":
        return max(a_rms * rate, a_onset if a_onset > sensitivity else 0.0)
    if kind == "energy_pump":
        return 1.0 if a_low > sensitivity else math.exp(-bp / max(0.01, float(params.get("pump_decay", 0.15)))) * 0.4
    if kind == "energy_range":
        return max(float(params.get("floor", 0.2)), a_rms) * rate
    if kind == "energy_geyser":
        thr = sensitivity * 1.2
        return 1.0 if a_rms > thr else a_rms / max(0.01, thr)
    if kind == "audio_chase_energy":
        return math.exp(-abs(seq_i - (int(t_eff * (0.5 + a_rms * 3.0)) % n)) / 1.5) * clamp01(a_rms * rate)
    if kind == "audio_onset_spark":
        return a_onset if a_onset > sensitivity else math.exp(-a_beat_phase / max(0.01, decay * 0.3)) * a_rms * 0.3
    if kind == "audio_wave_sine":
        return 0.5 + 0.5 * math.sin(t_eff * a_bpm / 60.0 * _TWO + pos * spread * _TWO) * (0.3 + 0.7 * a_rms)
    if kind == "audio_wave_triangle":
        return 2.0 * abs(((t_eff * a_bpm / 60.0 + pos * spread) % 1.0) - 0.5)
    if kind == "audio_fade_breath":
        breath_period = 2.0 / max(0.1, a_rms * rate)
        return 0.5 - 0.5 * math.cos(((t_eff % breath_period) / breath_period) * _TWO)
    if kind == "audio_band_scroll":
        return [a_low, a_mid, a_high][min(2, int(((t_eff * 0.5 + pos * spread) % 1.0) * 3))] * rate
    return a_rms


def _audio_light_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "dimmer")), int(params.get("lo", 0)), int(params.get("hi", 255))
        audio = params.get("_audio_data") or params.get("_audio_frame") or {}
        if not bool(audio.get("has_audio")):
            for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
                ef.values[orig_i][ch] = lo
            return
        n = max(1, len(sorted_fx))
        bands = (
            float(audio.get("rms", 0.0)),
            float(audio.get("low", 0.0)),
            float(audio.get("mid", 0.0)),
            float(audio.get("high", 0.0)),
        )
        a_is_beat, a_onset, a_bpm, a_beat_phase = (
            bool(audio.get("is_beat", False)),
            float(audio.get("onset_strength", 0.0)),
            float(audio.get("bpm", 120.0)),
            float(audio.get("beat_phase", 0.0)),
        )
        beat_period = 60.0 / max(1.0, a_bpm)
        cfg = (
            float(params.get("rate", 1.0)),
            float(params.get("decay", 0.3)),
            float(params.get("sensitivity", 0.3)),
            float(params.get("spread", 0.0)),
        )
        t_eff = t * cfg[0]
        is_beat_kind = kind in _AUDIO_BEAT_KINDS
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = seq_i / max(1, n - 1)
            bp = (t_eff % beat_period) / beat_period if beat_period > 0 else 0.0
            if is_beat_kind:
                w = _audio_beat_sample(
                    kind, seq_i, n, t_eff, bp, beat_period, a_is_beat, a_onset, cfg[1], cfg[2], params
                )
            else:
                w = _audio_energy_sample(
                    kind, seq_i, pos, n, t_eff, bp, bands, a_onset, a_bpm, a_beat_phase, cfg, params
                )
            ef.values[orig_i][ch] = int(lo + clamp01(w) * (hi - lo))

    return fn


def _audio_color_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        audio = params.get("_audio_data") or params.get("_audio_frame") or {}
        lo, hi = int(params.get("lo", 0)), int(params.get("hi", 255))
        if not bool(audio.get("has_audio")):
            for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
                ef.values[orig_i]["R"] = ef.values[orig_i]["G"] = ef.values[orig_i]["B"] = lo
            return
        n = max(1, len(sorted_fx))
        a_rms, a_low, a_mid, a_high = (
            float(audio.get("rms", 0.0)),
            float(audio.get("low", 0.0)),
            float(audio.get("mid", 0.0)),
            float(audio.get("high", 0.0)),
        )
        a_centroid, a_bpm = float(audio.get("centroid", 0.5)), float(audio.get("bpm", 120.0))
        t_eff = t * float(params.get("rate", 1.0))
        sat, bright, spread = (
            float(params.get("saturation", 1.0)),
            float(params.get("brightness", 1.0)),
            float(params.get("spread", 0.0)),
        )
        beat_period = 60.0 / max(1.0, a_bpm)
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = seq_i / max(1, n - 1)
            if kind == "spectrum_rainbow":
                r, g, b = hsv_to_rgb((a_centroid + pos * spread) % 1.0, sat, bright * clamp01(0.3 + a_rms))
            elif kind == "spectrum_bands":
                r, g, b = int(lo + a_low * (hi - lo)), int(lo + a_mid * (hi - lo)), int(lo + a_high * (hi - lo))
            elif kind == "spectrum_warmcool":
                rk, gk, bk = kelvin_rgb(2000 + (1.0 - a_centroid) * 6000)
                v = clamp01(0.3 + a_rms)
                r, g, b = int(rk * v * bright), int(gk * v * bright), int(bk * v * bright)
            elif kind == "spectrum_hsv_cycle":
                r, g, b = hsv_to_rgb(
                    (a_centroid * 2.0 + t_eff * 0.1 + pos * spread) % 1.0, sat, bright * clamp01(0.3 + a_rms)
                )
            elif kind in {"beat_color_pop", "audio_bicolor_beat"}:
                beat_idx = int(t_eff / beat_period) if beat_period > 0 else 0
                bp = (t_eff % beat_period) / beat_period if beat_period > 0 else 0.0
                h = (
                    ((vnoise(beat_idx, 42) + pos * spread) % 1.0)
                    if kind == "beat_color_pop"
                    else (0.0 if beat_idx % 2 == 0 else 0.55)
                )
                r, g, b = hsv_to_rgb(h, sat, bright * math.exp(-bp / 0.25))
            elif kind == "audio_centroid_fire":
                rk, gk, bk = kelvin_rgb(1800 + (1.0 - a_centroid) * 7000)
                v = clamp01(0.3 + a_rms + a_low * 0.3)
                r, g, b = int(rk * v * bright), int(gk * v * bright), int(bk * v * bright)
            else:
                r = g = b = int(lo + a_rms * (hi - lo))
            ef.values[orig_i]["R"], ef.values[orig_i]["G"], ef.values[orig_i]["B"] = (
                max(0, min(255, r)),
                max(0, min(255, g)),
                max(0, min(255, b)),
            )

    return fn


def _audio_motor_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        audio = params.get("_audio_data") or params.get("_audio_frame") or {}
        center = int(params.get("center", 128))
        if not bool(audio.get("has_audio")):
            for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
                ef.values[orig_i]["motor_x"] = ef.values[orig_i]["motor_y"] = center
            return
        n = max(1, len(sorted_fx))
        a_rms, a_bpm, a_is_beat, a_bp = (
            float(audio.get("rms", 0.0)),
            float(audio.get("bpm", 120.0)),
            bool(audio.get("is_beat", False)),
            float(audio.get("beat_phase", 0.0)),
        )
        t_eff = t * float(params.get("rate", 1.0))
        amp, spread = float(params.get("amplitude", 1.0)), float(params.get("spread", 0.0))
        rad = 127.0 * max(0.0, min(1.0, amp))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            ph = t_eff * a_bpm / 60.0 * _TWO + (seq_i / max(1, n - 1)) * spread * _TWO
            if kind == "motor_audio_circle":
                rf = 0.3 + 0.7 * a_rms
                x, y = rf * math.cos(ph), rf * math.sin(ph)
            elif kind == "motor_audio_spiral":
                rr = (t_eff * a_rms * 0.5) % 1.0
                x, y = rr * math.cos(ph * 3), rr * math.sin(ph * 3)
            elif kind == "motor_audio_shake":
                df = 1.0 if a_is_beat else math.exp(-a_bp / 0.15)
                x = math.cos(ph) * 0.3 + (vnoise(int(t_eff * 10), seq_i) - 0.5) * 2.0 * a_rms * df
                y = math.sin(ph) * 0.3 + (vnoise(int(t_eff * 10) + 99, seq_i) - 0.5) * 2.0 * a_rms * df
            else:
                x, y = math.sin(ph) * (0.3 + 0.7 * a_rms), math.cos(ph * 0.5) * 0.2
            ef.values[orig_i]["motor_x"] = int(max(0, min(255, center + x * rad)))
            ef.values[orig_i]["motor_y"] = int(max(0, min(255, center + y * rad)))

    return fn


def _audio_valve_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "valve")), int(params.get("lo", 0)), int(params.get("hi", 255))
        audio = params.get("_audio_data") or params.get("_audio_frame") or {}
        if not bool(audio.get("has_audio")):
            for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
                ef.values[orig_i][ch] = lo
            return
        n = max(1, len(sorted_fx))
        a_is_beat, a_bpm, a_rms = (
            bool(audio.get("is_beat", False)),
            float(audio.get("bpm", 120.0)),
            float(audio.get("rms", 0.0)),
        )
        beat_period = 60.0 / max(1.0, a_bpm)
        t_eff, decay = t * float(params.get("rate", 1.0)), float(params.get("decay", 0.3))
        bp = (t_eff % beat_period) / beat_period if beat_period > 0 else 0.0
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            if kind == "valve_beat_gate":
                w = 1.0 if a_is_beat else math.exp(-bp / max(0.01, decay))
            elif kind == "valve_beat_chase":
                active = int(t_eff / beat_period) % n if beat_period > 0 else 0
                w = math.exp(-bp / max(0.01, decay)) if seq_i == active else 0.0
            elif kind == "valve_onset_burst":
                w = 1.0 if float(audio.get("onset_strength", 0.0)) > 0.3 else math.exp(-bp / max(0.01, decay)) * 0.5
            else:
                w = a_rms
            ef.values[orig_i][ch] = int(lo + clamp01(w) * (hi - lo))

    return fn


def _audio_pump_kernel(kind: str) -> LegacyComputeFn:
    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "pump")), int(params.get("lo", 0)), int(params.get("hi", 255))
        audio = params.get("_audio_data") or params.get("_audio_frame") or {}
        if not bool(audio.get("has_audio")):
            for _seq_i, (orig_i, _fi) in enumerate(sorted_fx):
                ef.values[orig_i][ch] = lo
            return
        n = max(1, len(sorted_fx))
        a_rms, a_low, a_mid, a_high = (
            float(audio.get("rms", 0.0)),
            float(audio.get("low", 0.0)),
            float(audio.get("mid", 0.0)),
            float(audio.get("high", 0.0)),
        )
        a_is_beat, a_onset, a_bpm = (
            bool(audio.get("is_beat", False)),
            float(audio.get("onset_strength", 0.0)),
            float(audio.get("bpm", 120.0)),
        )
        beat_period = 60.0 / max(1.0, a_bpm)
        rate, sensitivity, spread = (
            float(params.get("rate", 1.0)),
            float(params.get("sensitivity", 0.3)),
            float(params.get("spread", 0.0)),
        )
        t_eff = t * rate
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            pos = seq_i / max(1, n - 1)
            if kind == "pump_energy_surge":
                w = min(1.0, a_rms * 0.7 + (a_onset * 0.3 if a_onset > sensitivity else 0.0) + pos * spread * a_rms)
            elif kind == "pump_band_react":
                w = [a_low, a_mid, a_high][min(2, int(pos * 3))]
            elif kind == "pump_beat_wave":
                bp = (t_eff % beat_period) / beat_period if beat_period > 0 else 0.0
                w = math.exp(-abs(pos - bp) / 0.15) if a_is_beat else a_rms * 0.3
            else:
                w = min(1.0, a_rms * 0.7 * rate + pos * spread * a_rms)
            ef.values[orig_i][ch] = int(lo + clamp01(w) * (hi - lo))

    return fn


# ── R172 randrun ──────────────────────────────────────────────────────────────

_RANDRUN_CAP = 4096
_RANDRUN_KINDS: dict[str, dict[str, Any]] = {
    "sparkwalk": {"rs": 2, "prox": 0.85, "gap": 0.55, "decay": 0.5, "dmode": "跟随"},
    "dualrace": {"rs": 3, "prox": 0.5, "gap": 0.7, "decay": 0.45, "dmode": "交替", "mirror": True},
    "runjetrand": {"rs": 5, "prox": 0.55, "gap": 0.75, "decay": 0.6, "dmode": "跟随"},
    "flamespark": {"rs": 2, "prox": 0.65, "gap": 0.5, "decay": 0.45, "dmode": "随机", "flick": True},
    "twinklerand": {"rs": 3, "prox": 0.75, "gap": 0.6, "decay": 0.6, "dmode": "跟随", "soft": True},
    "fallstar": {"rs": 3, "prox": 0.6, "gap": 0.6, "decay": 0.55, "dmode": "跟随", "slide": True},
    "dualzone": {"rs": 3, "prox": 0.60, "gap": 0.50, "decay": 0.45, "dmode": "跟随"},
    "shufwalk": {"rs": 2, "prox": 0.90, "gap": 0.00, "decay": 0.45, "dmode": "随机"},
    "siteripple": {"rs": 2, "prox": 0.70, "gap": 0.00, "decay": 0.75, "dmode": "随机"},
    "burst": {"rs": 2, "prox": 0.60, "gap": 0.30, "decay": 0.45, "dmode": "随机"},
    "converge": {"rs": 3, "prox": 0.50, "gap": 0.00, "decay": 0.50, "dmode": "随机"},
    "parit": {"rs": 4, "prox": 0.50, "gap": 0.30, "decay": 0.50, "dmode": "随机"},
    "denswave": {"rs": 2, "prox": 0.60, "gap": 0.40, "decay": 0.50, "dmode": "随机"},
    "wavewalk": {"rs": 3, "prox": 0.80, "gap": 0.00, "decay": 0.60, "dmode": "跟随"},
}


def _randrun_chain(n: int, proximity: float, seed: int, kmax: int) -> tuple[list[float], list[float]]:
    sites, steps = [vnoise(101, seed) * n], [0.0]
    span = max(1.0, (1.0 - float(proximity)) * n)
    while len(sites) <= kmax:
        k = len(sites)
        step = (vnoise(k * 7 + 3, seed) - 0.5) * 2.0 * span
        sites.append((sites[-1] + step) % n)
        steps.append(step)
    return sites, steps


def _rr_pack_dir(dmode: str, k: int, step: float, seed: int) -> float:
    if dmode == "跟随":
        return 1.0 if step >= 0 else -1.0
    if dmode == "交替":
        return 1.0 if k % 2 == 0 else -1.0
    return 1.0 if vnoise(k * 3 + 1, seed) < 0.5 else -1.0


def _rr_env(st: dict[str, Any], tau: float) -> float:
    if tau < 0.0:
        return 0.0
    if tau < st["attack"]:
        return smooth01(tau / st["attack"]) if st["soft"] else tau / st["attack"]
    return math.exp(-(tau - st["attack"]) / st["dscale"])


def _rr2_dualzone(st: dict[str, Any], seq_i: int) -> float:
    n = st["n"]
    half = (n + 1) // 2
    prox = clamp01(float(st.get("proximity", 0.6)))
    acc = 0.0
    for back in range(st["lookback"] + 1):
        k = st["k0"] - back
        if k < 0:
            continue
        tau0 = st["t"] * st["rate"] - k
        for z0, z1, sd in ((0, half, st["seed"]), (half, n, st["seed"] + 991)):
            zn = z1 - z0
            if zn <= 0 or not (z0 <= seq_i < z1):
                continue
            sites, steps = _randrun_chain(zn, prox, sd, k)
            d1 = _rr_pack_dir(st["dmode"], k, steps[k], st["seed"])
            start = z0 + float(int(sites[k]) % zn)
            span = max(1.0, min(float(st["span"]), zn))
            rel = ((seq_i - start) * d1) % zn
            if rel < span:
                acc = max(acc, _rr_env(st, tau0 - st["gap"] * (rel / span)))
    return acc


def _rr2_shufwalk(st: dict[str, Any], seq_i: int) -> float:
    n, rate, t = st["n"], st["rate"], st["t"]
    perm = list(range(n))
    for i in range(n - 1, 0, -1):
        j = int(vnoise(i * 31 + 7, st["seed"] + 13) * (i + 1)) % (i + 1)
        perm[i], perm[j] = perm[j], perm[i]
    acc = 0.0
    for back in range(st["lookback"] + 1):
        k = st["k0"] - back
        if k < 0:
            continue
        tau0 = t * rate - k
        cur, nxt = perm[k % n], perm[(k + 1) % n]
        c = cur + (nxt - cur) * st["gap"] * smooth01(min(1.0, tau0))
        acc = max(acc, _rr_env(st, tau0) * math.exp(-((seq_i - c) ** 2) / (2.0 * max(1.0, st["span"] * 0.6) ** 2)))
    return acc


def _rr2_siteripple(st: dict[str, Any], seq_i: int) -> float:
    n, rate, t = st["n"], st["rate"], st["t"]
    prox = clamp01(float(st.get("proximity", 0.6)))
    sites, _steps = _randrun_chain(n, prox, st["seed"], max(0, st["k0"]))
    acc = 0.0
    for back in range(8):
        k = st["k0"] - back
        if k < 0:
            continue
        tau = t * rate - k
        c = sites[k]
        d = min(abs(seq_i - c), n - abs(seq_i - c))
        r, th = tau * (1.2 + 0.5 * st["span"]), 0.6 + 0.3 * st["span"]
        if abs(d - r) < th:
            acc = max(acc, _rr_env(st, tau * 0.45) * (1.0 - abs(d - r) / th))
    return acc


def _rr2_burst(st: dict[str, Any], seq_i: int) -> float:
    n, rate, t = st["n"], st["rate"], st["t"]
    gap_step, sup = 0.42 - 0.30 * clamp01(float(st.get("density", 0.6))), 2.4
    cyc = max(0, int(t * rate / sup))
    fr = t * rate - cyc * sup
    hits = 2 + int(vnoise(cyc * 13 + 1, st["seed"] + 5) * 2.999)
    sites, steps = _randrun_chain(n, clamp01(float(st.get("proximity", 0.6))), st["seed"], cyc)
    site0 = float(int(sites[cyc]) % n)
    d1 = _rr_pack_dir(st["dmode"], cyc, steps[cyc], st["seed"])
    span = max(1.0, min(float(st["span"]), n))
    acc = 0.0
    for j in range(hits):
        off = j * gap_step
        if fr < off:
            continue
        rel = abs(seq_i - (site0 + j * d1) % n)
        if rel < span:
            acc = max(acc, _rr_env(st, fr - off - st["gap"] * 0.4 * (rel / span)))
    return acc


def _rr2_converge(st: dict[str, Any], seq_i: int) -> float:
    n, rate, t = st["n"], st["rate"], st["t"]
    sup = 5.0
    cyc = max(0, int(t * rate / sup))
    fr = t * rate / sup - cyc
    prox = clamp01(float(st.get("proximity", 0.5)))
    s1 = 0.04 + (1.0 - prox) * 0.30 * vnoise(cyc * 7 + 3, st["seed"] + 9)
    p1 = (s1 + (0.5 - s1) * smooth01(min(1.0, fr / 0.86))) * (n - 1)
    wdt = max(0.7, st["span"] * 0.45)
    acc = max(math.exp(-((seq_i - p1) ** 2) / (2 * wdt**2)), math.exp(-((seq_i - (n - 1 - p1)) ** 2) / (2 * wdt**2)))
    flash = math.exp(-((fr - 0.92) ** 2) / 0.0016)
    if flash > 0.02:
        acc = max(acc, flash * math.exp(-((seq_i - (n - 1) * 0.5) ** 2) / (2 * (n * 0.12) ** 2)))
    return acc


def _rr2_parit(st: dict[str, Any], seq_i: int) -> float:
    n, rate, t = st["n"], st["rate"], st["t"]
    acc = 0.0
    for back in range(st["lookback"] + 1):
        k = st["k0"] - back
        if k < 0 or seq_i % 2 != (k % 2):
            continue
        par = k % 2
        sites, _ = _randrun_chain(n, clamp01(float(st.get("proximity", 0.5))), st["seed"] + par * 577, k // 2)
        site = int(sites[k // 2]) % n
        if site % 2 != par:
            site = (site + 1) % n
        span_p, relp = max(1.0, st["span"] * 0.5), abs(seq_i - site) * 0.5
        if relp < span_p:
            acc = max(acc, _rr_env(st, t * rate - k - st["gap"] * 0.5 * (relp / span_p)))
    return acc


def _rr2_denswave(st: dict[str, Any], seq_i: int) -> float:
    n, rate, t = st["n"], st["rate"], st["t"]
    depth = clamp01(float(st.get("mod_depth", 0.75)))
    sites, steps = _randrun_chain(n, clamp01(float(st.get("proximity", 0.6))), st["seed"], max(0, st["k0"]))
    acc = 0.0
    for back in range(st["lookback"] + 1):
        k = st["k0"] - back
        if k < 0:
            continue
        tide = 0.5 + 0.5 * depth * math.cos(k * _TWO / 14.0)
        if vnoise(k * 23 + 9, st["seed"] + 31) > tide:
            continue
        rel = ((seq_i - float(int(sites[k]) % n)) * _rr_pack_dir(st["dmode"], k, steps[k], st["seed"])) % n
        if rel < st["span"]:
            acc = max(acc, _rr_env(st, t * rate - k - st["gap"] * (rel / st["span"])))
    return acc


def _rr2_wavewalk(st: dict[str, Any], seq_i: int) -> float:
    n, rate, t = st["n"], st["rate"], st["t"]
    k = min(st["k0"], _RANDRUN_CAP - 2)
    sites, _ = _randrun_chain(n, clamp01(float(st.get("proximity", 0.8))), st["seed"], k + 1)
    s0, s1 = sites[k], sites[k + 1]
    c = (s0 + (((s1 - s0 + n * 0.5) % n) - n * 0.5) * smooth01(min(1.0, t * rate - k))) % n
    d = min(abs(seq_i - c), n - abs(seq_i - c))
    return 0.25 + 0.75 * max(0.0, math.cos(math.pi * d / (2.0 + 2.0 * st["span"])))


_RR2_FNS: dict[str, Callable[[dict[str, Any], int], float]] = {
    "dualzone": _rr2_dualzone,
    "shufwalk": _rr2_shufwalk,
    "siteripple": _rr2_siteripple,
    "burst": _rr2_burst,
    "converge": _rr2_converge,
    "parit": _rr2_parit,
    "denswave": _rr2_denswave,
    "wavewalk": _rr2_wavewalk,
}


def _rr_pkgs(st: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    n = st["n"]
    for back in range(st["lookback"]):
        k = st["k0"] - back
        if k < 0:
            continue
        idx = k % _RANDRUN_CAP
        tau0 = st["t"] * st["rate"] - k
        if tau0 > 1.0 + st["gap"] + st["dscale"] * 4.0:
            continue
        d1 = _rr_pack_dir(st["dmode"], k, st["steps"][idx], st["seed"])
        start = float(math.floor(st["sites"][idx]) % n)
        if st["mirror"]:
            out.append({"k": k, "start": n - 1.0 - start, "dir": -d1, "tau0": tau0})
        if st["heads"] > 1:
            for h in range(st["heads"]):
                out.append(
                    {"k": k, "start": (start + h * n / st["heads"]) % n, "dir": d1, "tau0": tau0 - h / st["heads"]}
                )
        else:
            out.append({"k": k, "start": start, "dir": d1, "tau0": tau0})
    return out


def _rr_weight(st: dict[str, Any], seq_i: int) -> float:
    acc = 0.0
    for pk in st["pkgs"]:
        start = pk["start"]
        if st["slide"]:
            tgt = float(math.floor(st["sites"][(pk["k"] + 1) % _RANDRUN_CAP]) % st["n"])
            start = start + (tgt - start) * min(1.0, max(0.0, pk["tau0"]))
        rel = ((seq_i - start) * pk["dir"]) % st["n"]
        if rel >= st["span"]:
            continue
        w = _rr_env(st, pk["tau0"] - st["gap"] * (rel / st["span"]))
        if st["flick"]:
            w *= 0.55 + 0.45 * vnoise(pk["k"] * 13 + seq_i * 5, st["seed"] + 3)
        acc = max(acc, w)
    return acc


def _randrun_kernel(kind: str) -> LegacyComputeFn:
    cfg = _RANDRUN_KINDS.get(kind) or {}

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
        speed = max(0.01, float(params.get("speed", 2.0)))
        rate = speed * int(cfg.get("tick", 1))
        k0, seed = int(t * rate), int(params.get("seed", 0))
        prox = clamp01(float(params.get("proximity", float(cfg.get("prox", 0.6)))))
        sites, steps = _randrun_chain(n, prox, seed, min(k0 + 2, _RANDRUN_CAP - 1))
        decay = clamp01(float(params.get("decay", float(cfg.get("decay", 0.4)))))
        st: dict[str, Any] = {
            "n": n,
            "t": t,
            "rate": rate,
            "k0": k0,
            "seed": seed,
            "sites": sites,
            "steps": steps,
            "span": max(1, min(n, int(params.get("run_size", int(cfg.get("rs", 2)))))),
            "gap": clamp01(float(params.get("phase_gap", float(cfg.get("gap", 0.5))))),
            "dmode": str(params.get("direction_mode", cfg.get("dmode", "随机"))),
            "dscale": max(0.06, decay * 0.6),
            "attack": 0.3 if cfg.get("soft") else (0.05 if cfg.get("punch") else 0.15),
            "soft": bool(cfg.get("soft")),
            "flick": bool(cfg.get("flick")),
            "slide": bool(cfg.get("slide")),
            "mirror": bool(cfg.get("mirror")),
            "heads": int(cfg.get("heads", 1)),
            "bias": cfg.get("bias"),
            "lookback": 3 if decay > 0.45 else 2,
        }
        st.update(params)
        st["pkgs"] = _rr_pkgs(st)
        fn_eval = _RR2_FNS.get(kind) or _rr_weight
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            ef.values[orig_i][ch] = int(lo + clamp01(fn_eval(st, seq_i)) * (hi - lo))

    return fn


# ── R172 varyspeed ────────────────────────────────────────────────────────────


def _vs_hump_int(y: float, c: float, w: float, h: float) -> float:
    a = c - w
    if y <= a:
        return 0.0
    d = min(y, c + w) - a
    return h * 0.5 * (d + (w / math.pi) * math.sin(math.pi * d / w))


def _vs_shape_s(shape: str, y: float, uni: float) -> float:
    if shape == "三角":
        pk = 0.5 + 0.35 * uni
        if y < pk:
            return y * y / (2.0 * pk) - 0.5 * y
        return (pk / 2.0 + ((y - y * y / 2.0) - (pk - pk * pk / 2.0)) / (1.0 - pk)) - 0.5 * y
    if shape == "阶梯":
        f = 0.5 - 0.35 * uni
        return (1.0 - f) * y / f if y < f else 1.0 - y
    if shape == "顿挫":
        f = 0.28 - 0.13 * uni
        return (1.0 - f) * y / f if y < f else 1.0 - y
    if shape == "呼吸":
        w1, w2 = 0.40 * (1.0 - 0.4 * uni), 0.16 * (1.0 - 0.4 * uni)
        return (_vs_hump_int(y, 0.5, w1, 1.0) + 0.55 * _vs_hump_int(y, 0.5, w2, 1.0)) - (w1 + 0.55 * w2) * y
    if shape == "心跳":
        w1, w2 = 0.11 * (1.0 - 0.4 * uni), 0.06 * (1.0 - 0.4 * uni)
        return (_vs_hump_int(y, 0.22, w1, 1.0) + 0.5 * _vs_hump_int(y, 0.52, w2, 1.0)) - (w1 + 0.5 * w2) * y
    if shape == "单循环":
        return (1.0 - math.cos(y * math.pi)) * 0.5 - y
    w = 0.5 - 0.3 * uni
    return _vs_hump_int(y, 0.5, w, 1.0) - w * y


def _vs_wander_teff(t: float, center: float, swing: float, cycle: float, seed: int) -> float:
    step, period = max(0.2, cycle * 0.25), 1024
    vs = [vnoise(j * 5 + 13, seed) for j in range(period + 1)]
    cum = [0.0]
    for j in range(period):
        cum.append(cum[-1] + 1.0 + swing * (vs[j] + vs[j + 1] - 1.0))
    x = t / step
    idx = int(x)
    f, i = x - idx, idx % period
    base = (idx // period) * cum[period] + cum[i]
    within = f * (1.0 + swing * (2.0 * vs[i] - 1.0)) + swing * 2.0 * (vs[i + 1] - vs[i]) * (f**3 - 0.5 * f**4)
    return center * step * (base + within)


def _varyspeed_teff(t: float, params: dict[str, Any]) -> float:
    center = max(1e-6, float(params.get("speed", 1.0)))
    swing = clamp01(float(params.get("swing", 0.5)))
    floor = min(0.85, max(0.0, float(params.get("floor", 0.0))))
    if swing <= 1e-9 and floor <= 1e-9:
        return t * center
    cycle, uni, shape = (
        max(0.2, float(params.get("cycle", 4.0))),
        clamp01(float(params.get("uniformity", 0.3))),
        str(params.get("vs_shape", "正弦")),
    )
    if shape == "游走":
        return _vs_wander_teff(t, center, swing, max(0.5, cycle), int(params.get("seed", 0)))
    x = t / cycle
    cyc = math.floor(x)
    s, active = x - cyc, 1.0 - floor
    psi = active if (s >= active or active <= 1e-6) else (s + swing * active * _vs_shape_s(shape, s / active, uni))
    return center * cycle * (cyc * active + psi)


def _vs_eval_chase(st: dict[str, Any], pos: float, var: str, teff: float) -> float:
    width = max(0.01, float(st.get("width", 0.18)))
    if var == "kitt":
        return math.exp(-abs(pos - (1.0 - abs((teff % 2.0) - 1.0))) / width)
    dist = (pos - (teff % 1.0)) % 1.0
    if var == "dot":
        return 1.0 if dist < width else 0.0
    return math.exp(-dist / width) if dist < float(st.get("tail", 0.5)) else 0.0


def _vs_eval_breathe(st: dict[str, Any], pos: float, var: str, teff: float) -> float:
    ph = teff + pos * float(st.get("spread", 0.0))
    if var == "heartbeat":
        q = ph % 1.0
        return math.exp(-((q - 0.1) ** 2) / 0.004) + 0.6 * math.exp(-((q - 0.3) ** 2) / 0.004)
    if var == "tide":
        return 0.5 - 0.5 * math.cos(ph * _TWO) + 0.15 * math.sin(ph * 6 * math.pi)
    return smooth01(0.5 - 0.5 * math.cos(ph * _TWO))


def _vs_eval_pulse_look(st: dict[str, Any], look: str, pos: float, seq_i: int, n: int, teff: float) -> float:
    if look == "levelbar":
        return 1.0 if pos <= (0.5 - 0.5 * math.cos(teff * _TWO)) else 0.06
    if look == "buildup":
        h = teff % 1.0
        step = math.floor(h * 4.0)
        return 1.0 if pos <= ((step + min(1.0, (h * 4.0 - step) / 0.35)) / 4.0) else 0.04
    if look == "pluck":
        q = teff % 1.0
        return q / 0.04 if q < 0.04 else math.exp(-q / 0.30)
    if look == "swell":
        q = (teff - pos * float(st.get("spread", 0.35))) % 1.0
        return smooth01(min(1.0, q / 0.45)) * smooth01(min(1.0, (1.0 - q) / 0.30))
    if look == "stair":
        return math.floor((teff % 1.0) * 5.0) / 4.0
    return _pump_height(
        "runjet", pos, pos * 2.0 - 1.0, seq_i, n, teff, {"speed": 1.0, "width": float(st.get("width", 0.18))}
    )


def _vs_eval_look(st: dict[str, Any], pos: float, seq_i: int, n: int) -> float:
    look, var, teff = st["_look"], st["_lookvar"], st["_teff"]
    if look == "wave":
        return _waveshape(
            str(st.get("vs_wave", var)), pos * float(st.get("spatial_freq", 1.0)) - teff, float(st.get("duty", 0.5))
        )
    if look == "chase":
        return _vs_eval_chase(st, pos, var, teff)
    if look == "breathe":
        return _vs_eval_breathe(st, pos, var, teff)
    if look == "twinkle":
        base = vnoise(seq_i, int(st.get("seed", 0)))
        return (
            smooth01(0.5 + 0.5 * math.sin(teff * 2 + base * 6.28))
            if base < float(st.get("density", 0.3)) + 0.4
            else 0.1
        )
    if look == "pumpwave":
        ph = teff % 1.0
        w = 0.5 - 0.5 * math.cos((pos * 2 - ph) * _TWO)
        return w + (0.12 * math.sin(ph * 6 * math.pi + pos * 3) if var == "tide" else 0.0)
    if look == "arch":
        return math.exp(-(((teff % 1.0) - abs(pos - 0.5) * 2.0) % 1.0) / max(0.01, float(st.get("width", 0.18))))
    if look == "pendulum":
        w = 0.5 + 0.5 * math.sin(teff * math.pi + pos * math.pi)
        return smooth01(w) if var == "soft" else w
    if look == "windmill":
        return _waveshape(
            "twin" if var == "dual" else "fold",
            pos * float(st.get("spatial_freq", 2.0)) - teff,
            float(st.get("duty", 0.5)),
        )
    if look == "wavepkt":
        d = pos - (teff % 1.0)
        return 0.5 + 0.5 * math.exp(-(d * d) / 0.016) * math.cos(
            d * max(0.5, float(st.get("spatial_freq", 1.0))) * 18.85
        )
    if look == "string":
        return 0.5 + 0.45 * math.cos(pos * max(0.5, float(st.get("spatial_freq", 1.5))) * 6.283) * math.cos(
            teff * 6.283
        )
    if look == "marquee":
        grp = max(2, round(1.0 / max(0.02, float(st.get("width", 0.12)))))
        return 1.0 if (int(seq_i + teff * grp) % grp) == 0 else 0.0
    return _vs_eval_pulse_look(st, look, pos, seq_i, n, teff)


_VS_KINDS: dict[str, tuple[str, str]] = {
    "wave_sine": ("wave", "sine"),
    "wave_tri": ("wave", "tri"),
    "wave_saw": ("wave", "saw_up"),
    "chase_comet": ("chase", "comet"),
    "chase_dot": ("chase", "dot"),
    "chase_kitt": ("chase", "kitt"),
    "breathe_soft": ("breathe", "breathe"),
    "breathe_heart": ("breathe", "heartbeat"),
    "breathe_tide": ("breathe", "tide"),
    "twinkle_drift": ("twinkle", "drift"),
    "twinkle_grid": ("twinkle", "grid"),
    "pumpwave": ("pumpwave", "wave"),
    "pumpwave_tide": ("pumpwave", "tide"),
    "arch": ("arch", "arch"),
    "arch_wide": ("arch", "arch"),
    "pendulum": ("pendulum", "std"),
    "pendulum_soft": ("pendulum", "soft"),
    "windmill": ("windmill", "std"),
    "windmill_dual": ("windmill", "dual"),
    "wavepkt": ("wavepkt", "std"),
    "string": ("string", "std"),
    "marquee": ("marquee", "std"),
    "levelbar": ("levelbar", "std"),
    "buildup": ("buildup", "std"),
    "pluck": ("pluck", "std"),
    "swell": ("swell", "std"),
    "stair": ("stair", "std"),
    "fountain": ("fountain", "std"),
}


def _varyspeed_kernel(kind: str) -> LegacyComputeFn:
    look, lookvar = _VS_KINDS.get(kind, ("wave", "sine"))

    def fn(
        ef: EffectFrame,
        t: float,
        sorted_fx: list[tuple[int, Any]],
        fdefs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
    ) -> None:
        ch, lo, hi = str(params.get("ch_type", "dimmer")), int(params.get("lo", 0)), int(params.get("hi", 255))
        st = dict(params, _look=look, _lookvar=lookvar, _teff=_varyspeed_teff(t, params))
        n = max(1, len(sorted_fx))
        for seq_i, (orig_i, _fi) in enumerate(sorted_fx):
            ef.values[orig_i][ch] = int(lo + clamp01(_vs_eval_look(st, seq_i / max(1, n - 1), seq_i, n)) * (hi - lo))

    return fn


CURATED_KERNELS: dict[str, Callable[[str], LegacyComputeFn]] = {
    **BASE_KERNELS,
    "adv": _advanced_kernel,
    "audio": _audio_light_kernel,
    "audio_light": _audio_light_kernel,
    "audio_color": _audio_color_kernel,
    "audio_motor": _audio_motor_kernel,
    "audio_valve": _audio_valve_kernel,
    "audio_pump": _audio_pump_kernel,
    "randrun": _randrun_kernel,
    "varyspeed": _varyspeed_kernel,
    "foldcascade": _foldcascade_kernel,
}

__all__ = ["CURATED_KERNELS"]
