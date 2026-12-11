"""Decorator-registered dispatch table covering all 51 Matrix Pixel modes (zero Qt, NumPy vectorized)."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Final

import numpy as np

# 51 exact MODE_* constants
MODE_AUDIO_FFT: Final[str] = "audio_fft"
MODE_AUDIO_WAVEFORM: Final[str] = "audio_waveform"
MODE_AUDIO_ENERGY: Final[str] = "audio_energy"
MODE_AUDIO_BEAT_PULSE: Final[str] = "audio_beat_pulse"
MODE_AUDIO_BAND_MATRIX: Final[str] = "audio_band_matrix"
MODE_AUDIO_BAND_REVERSE: Final[str] = "audio_band_reverse"
MODE_AUDIO_BAND_CENTER: Final[str] = "audio_band_center"
MODE_AUDIO_BAND_DOTS: Final[str] = "audio_band_dots"
MODE_AUDIO_BASS_WAVE: Final[str] = "audio_bass_wave"
MODE_AUDIO_REACTIVE: Final[str] = "audio_reactive"
MODE_AUDIO_SPECTRUM_RING: Final[str] = "audio_spectrum_ring"
MODE_AUDIO_WAVE_FIRE: Final[str] = "audio_wave_fire"
MODE_AUDIO_RAIN_DROPS: Final[str] = "audio_rain_drops"
MODE_AUDIO_RIPPLE_POND: Final[str] = "audio_ripple_pond"
MODE_AUDIO_FLAME_WALL: Final[str] = "audio_flame_wall"
MODE_AUDIO_WATERFALL: Final[str] = "audio_waterfall"
MODE_AUDIO_HEARTBEAT_SYNC: Final[str] = "audio_heartbeat_sync"
MODE_AUDIO_STROBE_MULTI: Final[str] = "audio_strobe_multi"
MODE_AUDIO_SPIRAL_PULSE: Final[str] = "audio_spiral_pulse"
MODE_AUDIO_DIAMOND_WAVE: Final[str] = "audio_diamond_wave"
MODE_AUDIO_VU_METER: Final[str] = "audio_vu_meter"
MODE_AUDIO_EQ_BARS: Final[str] = "audio_eq_bars"
MODE_AUDIO_EQ_SOFT: Final[str] = "audio_eq_soft"
MODE_AUDIO_EQ_DOTS: Final[str] = "audio_eq_dots"
MODE_AUDIO_EQ_CENTER: Final[str] = "audio_eq_center"
MODE_AUDIO_EQ_SCAN: Final[str] = "audio_eq_scan"
MODE_AUDIO_WAVEFORM_MIRROR: Final[str] = "audio_waveform_mirror"
MODE_AUDIO_PARTICLE_BURST: Final[str] = "audio_particle_burst"
MODE_AUDIO_GRAVITY_DROPS: Final[str] = "audio_gravity_drops"
MODE_AUDIO_CROSS_WAVE: Final[str] = "audio_cross_wave"
MODE_AUDIO_CONSTELLATION: Final[str] = "audio_constellation"
MODE_AUDIO_DNA_HELIX: Final[str] = "audio_dna_helix"

MODE_EFFECT_WAVE: Final[str] = "effect_wave"
MODE_EFFECT_RIPPLE: Final[str] = "effect_ripple"
MODE_EFFECT_RAIN: Final[str] = "effect_rain"
MODE_EFFECT_FIRE: Final[str] = "effect_fire"
MODE_EFFECT_PLASMA: Final[str] = "effect_plasma"
MODE_EFFECT_SCAN: Final[str] = "effect_scan"
MODE_EFFECT_CHASE: Final[str] = "effect_chase"
MODE_EFFECT_BREATHE: Final[str] = "effect_breathe"
MODE_EFFECT_RANDOM: Final[str] = "effect_random"
MODE_EFFECT_SPIRAL: Final[str] = "effect_spiral"
MODE_EFFECT_EXPLODE: Final[str] = "effect_explode"
MODE_EFFECT_HEARTBEAT: Final[str] = "effect_heartbeat"
MODE_EFFECT_METEOR: Final[str] = "effect_meteor"
MODE_EFFECT_FIREWORK: Final[str] = "effect_firework"
MODE_EFFECT_CONWAY: Final[str] = "effect_conway"
MODE_EFFECT_TETRIS: Final[str] = "effect_tetris"
MODE_EFFECT_SNAKE: Final[str] = "effect_snake"

MODE_SCREEN_SAMPLE: Final[str] = "screen_sample"
MODE_VIDEO_SAMPLE: Final[str] = "video_sample"

AUDIO_PIXEL_MODE_IDS: Final[tuple[str, ...]] = (
    MODE_AUDIO_BAND_CENTER,
    MODE_AUDIO_BAND_DOTS,
    MODE_AUDIO_BAND_MATRIX,
    MODE_AUDIO_BAND_REVERSE,
    MODE_AUDIO_BASS_WAVE,
    MODE_AUDIO_BEAT_PULSE,
    MODE_AUDIO_CONSTELLATION,
    MODE_AUDIO_CROSS_WAVE,
    MODE_AUDIO_DIAMOND_WAVE,
    MODE_AUDIO_DNA_HELIX,
    MODE_AUDIO_ENERGY,
    MODE_AUDIO_EQ_BARS,
    MODE_AUDIO_EQ_CENTER,
    MODE_AUDIO_EQ_DOTS,
    MODE_AUDIO_EQ_SCAN,
    MODE_AUDIO_EQ_SOFT,
    MODE_AUDIO_FFT,
    MODE_AUDIO_FLAME_WALL,
    MODE_AUDIO_GRAVITY_DROPS,
    MODE_AUDIO_HEARTBEAT_SYNC,
    MODE_AUDIO_PARTICLE_BURST,
    MODE_AUDIO_RAIN_DROPS,
    MODE_AUDIO_REACTIVE,
    MODE_AUDIO_RIPPLE_POND,
    MODE_AUDIO_SPECTRUM_RING,
    MODE_AUDIO_SPIRAL_PULSE,
    MODE_AUDIO_STROBE_MULTI,
    MODE_AUDIO_VU_METER,
    MODE_AUDIO_WATERFALL,
    MODE_AUDIO_WAVE_FIRE,
    MODE_AUDIO_WAVEFORM,
    MODE_AUDIO_WAVEFORM_MIRROR,
)

EFFECT_PIXEL_MODE_IDS: Final[tuple[str, ...]] = (
    MODE_EFFECT_BREATHE,
    MODE_EFFECT_CHASE,
    MODE_EFFECT_CONWAY,
    MODE_EFFECT_EXPLODE,
    MODE_EFFECT_FIRE,
    MODE_EFFECT_FIREWORK,
    MODE_EFFECT_HEARTBEAT,
    MODE_EFFECT_METEOR,
    MODE_EFFECT_PLASMA,
    MODE_EFFECT_RAIN,
    MODE_EFFECT_RANDOM,
    MODE_EFFECT_RIPPLE,
    MODE_EFFECT_SCAN,
    MODE_EFFECT_SNAKE,
    MODE_EFFECT_SPIRAL,
    MODE_EFFECT_TETRIS,
    MODE_EFFECT_WAVE,
)

MEDIA_PIXEL_MODE_IDS: Final[tuple[str, ...]] = (MODE_SCREEN_SAMPLE, MODE_VIDEO_SAMPLE)

PIXEL_MODE_IDS: Final[tuple[str, ...]] = AUDIO_PIXEL_MODE_IDS + EFFECT_PIXEL_MODE_IDS + MEDIA_PIXEL_MODE_IDS

_AUDIO_MODE_SET: Final[frozenset[str]] = frozenset(AUDIO_PIXEL_MODE_IDS)
PIXEL_MODES: Final[tuple[dict[str, object], ...]] = tuple(
    {"const": f"MODE_{mode_id.upper()}", "id": mode_id, "is_audio": mode_id in _AUDIO_MODE_SET}
    for mode_id in PIXEL_MODE_IDS
)


@dataclass
class PixelModeInput:
    """Headless evaluation inputs passed into each registered pixel effect handler."""

    t: float
    dt: float
    n: int
    cols: int
    rows: int
    norm_x: np.ndarray
    norm_y: np.ndarray
    col_np: np.ndarray
    row_np: np.ndarray
    speed: float = 1.0
    scale: float = 1.0
    density: float = 0.5
    audio_bands: np.ndarray = field(default_factory=lambda: np.zeros(8, dtype=np.float32))
    audio_rms: float = 0.0
    is_beat: bool = False
    audio_amplitude: float = 1.0
    audio_bar_direction: str = "bottom"
    audio_bar_style: str = "solid"
    audio_bar_gamma: float = 0.85
    audio_bar_softness: float = 0.15
    audio_bar_smoothing: float = 0.3
    audio_bar_motion: float = 0.5
    state: dict[str, Any] = field(default_factory=dict)
    screen_grid: np.ndarray | None = None
    video_grid: np.ndarray | None = None


PixelEffectFn = Callable[[PixelModeInput, str], np.ndarray]


@dataclass(frozen=True)
class PixelModeSpec:
    """Metadata + handler binding for one Matrix Pixel mode."""

    mode_id: str
    handler: PixelEffectFn
    is_audio: bool = False
    category: str = "procedural"
    label: str = ""


PIXEL_EFFECT_REGISTRY: dict[str, PixelModeSpec] = {}


def register_pixel_effect(
    *mode_ids: str,
    is_audio: bool = False,
    category: str = "procedural",
    label: str = "",
) -> Callable[[PixelEffectFn], PixelEffectFn]:
    """Decorator registering one or more Matrix Pixel mode IDs into `PIXEL_EFFECT_REGISTRY`."""

    def _decorator(fn: PixelEffectFn) -> PixelEffectFn:
        for mid in mode_ids:
            PIXEL_EFFECT_REGISTRY[mid] = PixelModeSpec(
                mode_id=mid,
                handler=fn,
                is_audio=is_audio,
                category=category,
                label=label or mid,
            )
        return fn

    return _decorator


def _clip01(arr: np.ndarray) -> np.ndarray:
    return np.clip(arr, 0.0, 1.0).astype(np.float32, copy=False)


def _resample_bands(bands: np.ndarray, count: int) -> np.ndarray:
    c = max(1, count)
    if bands.size == 0:
        return np.zeros(c, dtype=np.float32)
    if bands.size == c:
        return bands.astype(np.float32, copy=False)
    xs = np.linspace(0.0, float(bands.size - 1), c, dtype=np.float32)
    src = np.arange(bands.size, dtype=np.float32)
    return np.interp(xs, src, bands).astype(np.float32)


def _bar_axes(inp: PixelModeInput) -> tuple[int, np.ndarray, np.ndarray, float]:
    d = inp.audio_bar_direction
    if d in {"left", "right"}:
        count = max(1, inp.rows)
        indices = np.clip(inp.row_np, 0, count - 1)
        coord = 1.0 - inp.norm_x if d == "right" else inp.norm_x
        tol = 1.0 / max(2, inp.cols)
    else:
        count = max(1, inp.cols)
        indices = np.clip(inp.col_np, 0, count - 1)
        coord = 1.0 - inp.norm_y if d == "bottom" else inp.norm_y
        tol = 1.0 / max(2, inp.rows)
    return count, indices, coord, max(0.05, tol)


def _bar_style_fill(
    energy: np.ndarray,
    coord: np.ndarray,
    tol: float,
    inp: PixelModeInput,
) -> np.ndarray:
    style = inp.audio_bar_style
    soft = max(0.005, float(inp.audio_bar_softness))
    mask = np.clip((energy - coord) / soft + 0.5, 0.0, 1.0)
    if style == "dots":
        dots = (np.sin((coord - inp.t * inp.speed * inp.audio_bar_motion) * math.tau * 4.0) > 0.0).astype(np.float32)
        return _clip01(mask * (0.35 + 0.65 * dots))
    if style == "scan":
        scan = 0.5 + 0.5 * np.sin((coord - inp.t * inp.speed) * math.tau * 3.0)
        return _clip01(mask * scan)
    if style == "soft":
        return _clip01((energy > 1e-6) * np.maximum(0.0, 1.0 - np.maximum(0.0, coord - energy) / max(tol, soft)))
    return _clip01(mask)


# ---------------------------------------------------------------------------
# 17 Procedural Effect Modes
# ---------------------------------------------------------------------------


@register_pixel_effect(MODE_EFFECT_WAVE, category="procedural", label="波浪")
def _px_wave(inp: PixelModeInput, _mid: str) -> np.ndarray:
    val = 0.5 + 0.5 * np.sin(inp.norm_x * math.tau * max(0.5, inp.scale) - inp.t * inp.speed * 3.0)
    return _clip01(val)


@register_pixel_effect(MODE_EFFECT_RIPPLE, category="procedural", label="涟漪")
def _px_ripple(inp: PixelModeInput, _mid: str) -> np.ndarray:
    dist = np.hypot(inp.norm_x - 0.5, inp.norm_y - 0.5)
    return _clip01(0.5 + 0.5 * np.sin(dist * math.tau * 2.0 * max(0.5, inp.scale) - inp.t * inp.speed * 4.0))


@register_pixel_effect(MODE_EFFECT_RAIN, category="procedural", label="雨滴")
def _px_rain(inp: PixelModeInput, _mid: str) -> np.ndarray:
    col_seed = (np.sin(inp.col_np * 12.9898) * 43758.5453) % 1.0
    drop_y = (col_seed + inp.t * inp.speed * 0.85) % 1.0
    dist = np.abs(inp.norm_y - drop_y)
    return _clip01(np.maximum(0.0, 1.0 - dist * (4.0 / max(0.25, inp.density))))


@register_pixel_effect(MODE_EFFECT_FIRE, category="procedural", label="火焰")
def _px_fire(inp: PixelModeInput, _mid: str) -> np.ndarray:
    noise = 0.5 + 0.5 * np.sin(inp.norm_x * 9.3 + inp.t * inp.speed * 6.0) * np.cos(inp.norm_y * 7.1 - inp.t * 4.2)
    height = 1.0 - inp.norm_y
    return _clip01((height * 1.15 - 0.15) * (0.55 + 0.45 * noise))


@register_pixel_effect(MODE_EFFECT_PLASMA, category="procedural", label="等离子")
def _px_plasma(inp: PixelModeInput, _mid: str) -> np.ndarray:
    t = inp.t * inp.speed * 2.0
    v1 = np.sin(inp.norm_x * 6.0 + t)
    v2 = np.sin(inp.norm_y * 6.0 - t * 0.8)
    v3 = np.sin((inp.norm_x + inp.norm_y) * 5.0 + t * 0.6)
    return _clip01((v1 + v2 + v3) / 6.0 + 0.5)


@register_pixel_effect(MODE_EFFECT_SCAN, category="procedural", label="扫描")
def _px_scan(inp: PixelModeInput, _mid: str) -> np.ndarray:
    pos = 0.5 + 0.5 * math.sin(inp.t * inp.speed * 2.2)
    w = max(0.08, 0.25 * max(0.3, inp.density))
    return _clip01(1.0 - np.abs(inp.norm_x - pos) / w)


@register_pixel_effect(MODE_EFFECT_CHASE, category="procedural", label="追逐")
def _px_chase(inp: PixelModeInput, _mid: str) -> np.ndarray:
    idx = np.arange(inp.n, dtype=np.float32) / max(1, inp.n)
    head = (inp.t * inp.speed * 0.7) % 1.0
    d = np.minimum(np.abs(idx - head), 1.0 - np.abs(idx - head))
    return _clip01(1.0 - d * (6.0 / max(0.25, inp.density)))


@register_pixel_effect(MODE_EFFECT_BREATHE, category="procedural", label="呼吸")
def _px_breathe(inp: PixelModeInput, _mid: str) -> np.ndarray:
    lvl = 0.5 + 0.5 * math.sin(inp.t * inp.speed * 2.0 - math.pi / 2.0)
    return np.full(inp.n, float(lvl), dtype=np.float32)


@register_pixel_effect(MODE_EFFECT_RANDOM, category="procedural", label="随机闪")
def _px_random(inp: PixelModeInput, _mid: str) -> np.ndarray:
    step = math.floor(inp.t * inp.speed * 6.0)
    idx = np.arange(inp.n, dtype=np.float32)
    h = np.abs(np.sin(idx * 12.9898 + step * 78.233) * 43758.5453) % 1.0
    return (h >= (1.0 - max(0.1, min(0.9, inp.density)))).astype(np.float32)


@register_pixel_effect(MODE_EFFECT_SPIRAL, category="procedural", label="螺旋")
def _px_spiral(inp: PixelModeInput, _mid: str) -> np.ndarray:
    dx, dy = inp.norm_x - 0.5, inp.norm_y - 0.5
    ang = np.arctan2(dy, dx) / math.tau
    rad = np.hypot(dx, dy)
    return _clip01(0.5 + 0.5 * np.sin((ang * 2.0 + rad * 2.5 - inp.t * inp.speed) * math.tau))


@register_pixel_effect(MODE_EFFECT_EXPLODE, category="procedural", label="爆炸")
def _px_explode(inp: PixelModeInput, _mid: str) -> np.ndarray:
    rad = np.hypot(inp.norm_x - 0.5, inp.norm_y - 0.5) / 0.71
    ring = (inp.t * inp.speed * 0.9) % 1.0
    return _clip01(1.0 - np.abs(rad - ring) * 4.0) * np.float32(1.0 - ring * 0.6)


@register_pixel_effect(MODE_EFFECT_HEARTBEAT, category="procedural", label="心跳")
def _px_heartbeat(inp: PixelModeInput, _mid: str) -> np.ndarray:
    ph = (inp.t * inp.speed * 1.1) % 1.0
    p1 = math.exp(-((ph - 0.15) ** 2) / 0.005)
    p2 = 0.75 * math.exp(-((ph - 0.35) ** 2) / 0.006)
    return np.full(inp.n, min(1.0, p1 + p2), dtype=np.float32)


@register_pixel_effect(MODE_EFFECT_METEOR, category="procedural", label="流星")
def _px_meteor(inp: PixelModeInput, _mid: str) -> np.ndarray:
    u = (inp.norm_x + inp.norm_y) * 0.5
    head = (inp.t * inp.speed * 0.8) % 1.2
    tail = head - u
    return np.where((tail >= 0.0) & (tail <= 0.45), np.clip(1.0 - tail / 0.45, 0.0, 1.0), 0.0).astype(np.float32)


@register_pixel_effect(MODE_EFFECT_FIREWORK, category="procedural", label="烟花")
def _px_firework(inp: PixelModeInput, _mid: str) -> np.ndarray:
    cycle = math.floor(inp.t * inp.speed * 0.7)
    ph = (inp.t * inp.speed * 0.7) % 1.0
    cx = 0.25 + 0.5 * ((math.sin(cycle * 9.1) * 437.5) % 1.0)
    cy = 0.25 + 0.5 * ((math.cos(cycle * 5.7) * 291.3) % 1.0)
    rad = np.hypot(inp.norm_x - cx, inp.norm_y - cy) / 0.55
    rays = 0.5 + 0.5 * np.cos(8.0 * np.arctan2(inp.norm_y - cy, inp.norm_x - cx))
    return _clip01((1.0 - np.abs(rad - ph) * 5.0) * (0.4 + 0.6 * rays) * (1.0 - ph * 0.5))


@register_pixel_effect(MODE_EFFECT_CONWAY, category="procedural", label="生命游戏")
def _px_conway(inp: PixelModeInput, _mid: str) -> np.ndarray:
    rows, cols = max(1, inp.rows), max(1, inp.cols)
    key = "_conway_grid"
    grid = inp.state.get(key)
    if not isinstance(grid, np.ndarray) or grid.shape != (rows, cols):
        seed_idx = np.arange(rows * cols, dtype=np.int32).reshape((rows, cols))
        grid = ((seed_idx * 7 + 3) % 5 < 2).astype(np.uint8)
        inp.state[key] = grid
        inp.state["_conway_acc"] = 0.0
    acc = float(inp.state.get("_conway_acc", 0.0)) + inp.dt * max(0.2, inp.speed)
    if acc >= 0.15:
        acc = 0.0
        if rows >= 3 and cols >= 3:
            nbrs = sum(
                np.roll(np.roll(grid, dr, axis=0), dc, axis=1)
                for dr in (-1, 0, 1)
                for dc in (-1, 0, 1)
                if not (dr == 0 and dc == 0)
            )
            nxt = ((nbrs == 3) | ((grid == 1) & (nbrs == 2))).astype(np.uint8)
            if not np.any(nxt):
                nxt = 1 - grid
            grid = nxt
        else:
            grid = 1 - grid
        inp.state[key] = grid
    inp.state["_conway_acc"] = acc
    return grid[np.clip(inp.row_np, 0, rows - 1), np.clip(inp.col_np, 0, cols - 1)].astype(np.float32)


@register_pixel_effect(MODE_EFFECT_TETRIS, category="procedural", label="俄罗斯方块")
def _px_tetris(inp: PixelModeInput, _mid: str) -> np.ndarray:
    block_y = (inp.t * inp.speed * 0.7) % 1.0
    block_x = 0.15 + 0.7 * ((math.floor(inp.t * inp.speed * 0.7) * 0.37) % 1.0)
    in_blk = (np.abs(inp.norm_x - block_x) <= 0.14) & (np.abs(inp.norm_y - block_y) <= 0.14)
    floor_bar = inp.norm_y >= 0.85
    return np.where(in_blk | floor_bar, 1.0, 0.0).astype(np.float32)


@register_pixel_effect(MODE_EFFECT_SNAKE, category="procedural", label="贪吃蛇")
def _px_snake(inp: PixelModeInput, _mid: str) -> np.ndarray:
    n = inp.n
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    head = math.floor(inp.t * inp.speed * max(4, n // 2)) % n
    seg_len = max(2, min(n, round(n * max(0.15, inp.density * 0.5))))
    idx = np.arange(n, dtype=np.int32)
    dist = (head - idx) % n
    return np.where(dist < seg_len, 1.0 - dist / float(seg_len), 0.0).astype(np.float32)


# ---------------------------------------------------------------------------
# 32 Audio Reactive Pixel Modes
# ---------------------------------------------------------------------------


@register_pixel_effect(
    MODE_AUDIO_FFT,
    MODE_AUDIO_BAND_MATRIX,
    MODE_AUDIO_BAND_REVERSE,
    MODE_AUDIO_BAND_CENTER,
    MODE_AUDIO_BAND_DOTS,
    MODE_AUDIO_VU_METER,
    MODE_AUDIO_EQ_BARS,
    MODE_AUDIO_EQ_SOFT,
    MODE_AUDIO_EQ_DOTS,
    MODE_AUDIO_EQ_CENTER,
    MODE_AUDIO_EQ_SCAN,
    is_audio=True,
    category="audio_bar",
)
def _px_audio_bars(inp: PixelModeInput, mid: str) -> np.ndarray:
    count, indices, coord, tol = _bar_axes(inp)
    raw_bands = np.clip(inp.audio_bands * float(inp.audio_amplitude), 0.0, 1.0)
    levels = _resample_bands(raw_bands, count)
    gamma = max(0.05, float(inp.audio_bar_gamma))
    levels = np.power(np.clip(levels, 0.0, 1.0), gamma).astype(np.float32)

    if mid == MODE_AUDIO_BAND_REVERSE:
        levels = levels[::-1]
    elif mid in {MODE_AUDIO_BAND_CENTER, MODE_AUDIO_EQ_CENTER}:
        coord = 1.0 - np.abs(inp.norm_y - 0.5) * 2.0
    elif mid == MODE_AUDIO_VU_METER:
        rms_lvl = min(1.0, float(inp.audio_rms) * float(inp.audio_amplitude))
        levels = np.full(count, rms_lvl, dtype=np.float32)

    energy = levels[indices]
    if mid in {MODE_AUDIO_BAND_DOTS, MODE_AUDIO_EQ_DOTS}:
        sub = PixelModeInput(**{**inp.__dict__, "audio_bar_style": "dots"})
        return _bar_style_fill(energy, coord, tol, sub)
    if mid == MODE_AUDIO_EQ_SOFT:
        sub = PixelModeInput(**{**inp.__dict__, "audio_bar_style": "soft"})
        return _bar_style_fill(energy, coord, tol, sub)
    if mid == MODE_AUDIO_EQ_SCAN:
        sub = PixelModeInput(**{**inp.__dict__, "audio_bar_style": "scan"})
        return _bar_style_fill(energy, coord, tol, sub)
    return _bar_style_fill(energy, coord, tol, inp)


@register_pixel_effect(MODE_AUDIO_WAVEFORM, MODE_AUDIO_WAVEFORM_MIRROR, is_audio=True, category="audio_wave")
def _px_audio_waveform(inp: PixelModeInput, mid: str) -> np.ndarray:
    amp = min(1.0, max(0.05, float(inp.audio_rms) * float(inp.audio_amplitude)))
    wave = 0.5 + 0.45 * amp * np.sin(inp.norm_x * math.tau * 2.0 + inp.t * inp.speed * 8.0)
    if mid == MODE_AUDIO_WAVEFORM_MIRROR:
        dist = np.abs(np.abs(inp.norm_y - 0.5) - np.abs(wave - 0.5))
    else:
        dist = np.abs(inp.norm_y - wave)
    return _clip01(1.0 - dist * 5.0)


@register_pixel_effect(
    MODE_AUDIO_ENERGY,
    MODE_AUDIO_BEAT_PULSE,
    MODE_AUDIO_REACTIVE,
    MODE_AUDIO_HEARTBEAT_SYNC,
    MODE_AUDIO_STROBE_MULTI,
    is_audio=True,
    category="audio_energy",
)
def _px_audio_energy(inp: PixelModeInput, mid: str) -> np.ndarray:
    rms = min(1.0, float(inp.audio_rms) * float(inp.audio_amplitude))
    if mid == MODE_AUDIO_BEAT_PULSE:
        prev = float(inp.state.get("_beat_env", 0.0))
        env = 1.0 if inp.is_beat else max(0.0, prev - inp.dt * 3.0)
        inp.state["_beat_env"] = env
        return np.full(inp.n, max(env, rms * 0.5), dtype=np.float32)
    if mid == MODE_AUDIO_STROBE_MULTI:
        flash = 1.0 if (inp.is_beat or rms > 0.55) and (math.floor(inp.t * 16.0) % 2 == 0) else rms * 0.25
        return np.full(inp.n, min(1.0, flash), dtype=np.float32)
    if mid == MODE_AUDIO_HEARTBEAT_SYNC:
        rad = np.hypot(inp.norm_x - 0.5, inp.norm_y - 0.5)
        pulse = 1.0 if inp.is_beat else rms
        return _clip01((1.0 - rad) * max(0.15, pulse))
    return np.full(inp.n, rms, dtype=np.float32)


@register_pixel_effect(
    MODE_AUDIO_BASS_WAVE,
    MODE_AUDIO_SPECTRUM_RING,
    MODE_AUDIO_SPIRAL_PULSE,
    MODE_AUDIO_DIAMOND_WAVE,
    MODE_AUDIO_CROSS_WAVE,
    MODE_AUDIO_DNA_HELIX,
    is_audio=True,
    category="audio_spatial",
)
def _px_audio_spatial(inp: PixelModeInput, mid: str) -> np.ndarray:
    bands = np.clip(inp.audio_bands * float(inp.audio_amplitude), 0.0, 1.0)
    if bands.size == 0:
        bands = np.zeros(1, dtype=np.float32)
    bass = float(np.mean(bands[:2])) if bands.size >= 2 else float(inp.audio_rms)
    high = float(np.mean(bands[-2:])) if bands.size >= 2 else float(inp.audio_rms)
    dx, dy = inp.norm_x - 0.5, inp.norm_y - 0.5
    rad = np.hypot(dx, dy)
    if mid == MODE_AUDIO_BASS_WAVE:
        return _clip01(bass * (0.5 + 0.5 * np.sin(inp.norm_x * math.tau * 2.0 - inp.t * inp.speed * 5.0)))
    if mid == MODE_AUDIO_SPECTRUM_RING:
        ang = ((np.arctan2(dy, dx) / math.tau) % 1.0 * max(1, bands.size)).astype(np.int32)
        ang = np.clip(ang, 0, max(0, bands.size - 1))
        ring_r = 0.15 + 0.4 * bands[ang]
        return _clip01(1.0 - np.abs(rad - ring_r) * 5.0)
    if mid == MODE_AUDIO_SPIRAL_PULSE:
        ang = np.arctan2(dy, dx) / math.tau
        return _clip01((0.35 + 0.65 * bass) * (0.5 + 0.5 * np.sin((ang + rad * 2.0 - inp.t * inp.speed) * math.tau)))
    if mid == MODE_AUDIO_DIAMOND_WAVE:
        manh = np.abs(dx) + np.abs(dy)
        return _clip01(bass * (0.5 + 0.5 * np.cos(manh * math.tau * 2.5 - inp.t * 4.0)))
    if mid == MODE_AUDIO_CROSS_WAVE:
        c1 = np.sin((inp.norm_x + inp.norm_y) * math.tau - inp.t * 4.0)
        c2 = np.cos((inp.norm_x - inp.norm_y) * math.tau + inp.t * 4.0)
        return _clip01((0.4 + 0.6 * max(bass, high)) * (0.5 + 0.25 * (c1 + c2)))
    # MODE_AUDIO_DNA_HELIX
    h1 = 0.5 + 0.35 * np.sin(inp.norm_x * math.tau * 1.5 + inp.t * 4.0) * max(0.3, bass)
    h2 = 0.5 - 0.35 * np.sin(inp.norm_x * math.tau * 1.5 + inp.t * 4.0) * max(0.3, high)
    return _clip01(np.maximum(1.0 - np.abs(inp.norm_y - h1) * 5.0, 1.0 - np.abs(inp.norm_y - h2) * 5.0))


@register_pixel_effect(
    MODE_AUDIO_WAVE_FIRE,
    MODE_AUDIO_RAIN_DROPS,
    MODE_AUDIO_RIPPLE_POND,
    MODE_AUDIO_FLAME_WALL,
    MODE_AUDIO_WATERFALL,
    MODE_AUDIO_PARTICLE_BURST,
    MODE_AUDIO_GRAVITY_DROPS,
    MODE_AUDIO_CONSTELLATION,
    is_audio=True,
    category="audio_organic",
)
def _px_audio_organic(inp: PixelModeInput, mid: str) -> np.ndarray:
    bands = np.clip(inp.audio_bands * float(inp.audio_amplitude), 0.0, 1.0)
    rms = min(1.0, float(inp.audio_rms) * float(inp.audio_amplitude))
    if mid in {MODE_AUDIO_WAVE_FIRE, MODE_AUDIO_FLAME_WALL}:
        col_b = _resample_bands(bands, max(1, inp.cols))[np.clip(inp.col_np, 0, max(0, inp.cols - 1))]
        return _clip01((1.0 - inp.norm_y) * (0.3 + 0.9 * col_b))
    if mid in {MODE_AUDIO_RAIN_DROPS, MODE_AUDIO_GRAVITY_DROPS}:
        base = _px_rain(inp, mid)
        return _clip01(base * (0.25 + 0.95 * rms))
    if mid == MODE_AUDIO_RIPPLE_POND:
        dist = np.hypot(inp.norm_x - 0.5, inp.norm_y - 0.5)
        return _clip01(rms * (0.5 + 0.5 * np.sin(dist * 16.0 - inp.t * 6.0)))
    if mid == MODE_AUDIO_WATERFALL:
        col_b = _resample_bands(bands, max(1, inp.cols))[np.clip(inp.col_np, 0, max(0, inp.cols - 1))]
        return _clip01(col_b * (0.4 + 0.6 * (0.5 + 0.5 * np.sin((inp.norm_y - inp.t * inp.speed) * math.tau * 2.0))))
    if mid == MODE_AUDIO_PARTICLE_BURST:
        rad = np.hypot(inp.norm_x - 0.5, inp.norm_y - 0.5)
        tgt = 0.5 * rms + (0.25 if inp.is_beat else 0.0)
        return _clip01(1.0 - np.abs(rad - tgt) * 4.0)
    # MODE_AUDIO_CONSTELLATION
    idx = np.arange(inp.n, dtype=np.float32)
    twinkle = 0.5 + 0.5 * np.sin(idx * 3.7 + inp.t * 5.0)
    return _clip01(twinkle * (0.2 + 0.9 * rms))


# ---------------------------------------------------------------------------
# 2 Media Samplers (Screen & Video injected frame buffers, zero cv2/mss deps)
# ---------------------------------------------------------------------------


@register_pixel_effect(MODE_SCREEN_SAMPLE, category="media", label="屏幕像素采样")
def _px_screen_sample(inp: PixelModeInput, _mid: str) -> np.ndarray:
    grid = inp.screen_grid
    if grid is None or grid.ndim != 2 or grid.size == 0:
        return np.zeros(inp.n, dtype=np.float32)
    rows, cols = grid.shape
    c = np.clip(inp.col_np, 0, cols - 1)
    r = np.clip(inp.row_np, 0, rows - 1)
    return _clip01(np.asarray(grid[r, c], dtype=np.float32))


@register_pixel_effect(MODE_VIDEO_SAMPLE, category="media", label="视频像素采样")
def _px_video_sample(inp: PixelModeInput, _mid: str) -> np.ndarray:
    grid = inp.video_grid
    if grid is None or grid.ndim != 2 or grid.size == 0:
        return np.zeros(inp.n, dtype=np.float32)
    rows, cols = grid.shape
    c = np.clip(inp.col_np, 0, cols - 1)
    r = np.clip(inp.row_np, 0, rows - 1)
    return _clip01(np.asarray(grid[r, c], dtype=np.float32))


__all__: Final[list[str]] = [
    "AUDIO_PIXEL_MODE_IDS",
    "EFFECT_PIXEL_MODE_IDS",
    "MEDIA_PIXEL_MODE_IDS",
    "MODE_AUDIO_BAND_CENTER",
    "MODE_AUDIO_BAND_DOTS",
    "MODE_AUDIO_BAND_MATRIX",
    "MODE_AUDIO_BAND_REVERSE",
    "MODE_AUDIO_BASS_WAVE",
    "MODE_AUDIO_BEAT_PULSE",
    "MODE_AUDIO_CONSTELLATION",
    "MODE_AUDIO_CROSS_WAVE",
    "MODE_AUDIO_DIAMOND_WAVE",
    "MODE_AUDIO_DNA_HELIX",
    "MODE_AUDIO_ENERGY",
    "MODE_AUDIO_EQ_BARS",
    "MODE_AUDIO_EQ_CENTER",
    "MODE_AUDIO_EQ_DOTS",
    "MODE_AUDIO_EQ_SCAN",
    "MODE_AUDIO_EQ_SOFT",
    "MODE_AUDIO_FFT",
    "MODE_AUDIO_FLAME_WALL",
    "MODE_AUDIO_GRAVITY_DROPS",
    "MODE_AUDIO_HEARTBEAT_SYNC",
    "MODE_AUDIO_PARTICLE_BURST",
    "MODE_AUDIO_RAIN_DROPS",
    "MODE_AUDIO_REACTIVE",
    "MODE_AUDIO_RIPPLE_POND",
    "MODE_AUDIO_SPECTRUM_RING",
    "MODE_AUDIO_SPIRAL_PULSE",
    "MODE_AUDIO_STROBE_MULTI",
    "MODE_AUDIO_VU_METER",
    "MODE_AUDIO_WATERFALL",
    "MODE_AUDIO_WAVEFORM",
    "MODE_AUDIO_WAVEFORM_MIRROR",
    "MODE_AUDIO_WAVE_FIRE",
    "MODE_EFFECT_BREATHE",
    "MODE_EFFECT_CHASE",
    "MODE_EFFECT_CONWAY",
    "MODE_EFFECT_EXPLODE",
    "MODE_EFFECT_FIRE",
    "MODE_EFFECT_FIREWORK",
    "MODE_EFFECT_HEARTBEAT",
    "MODE_EFFECT_METEOR",
    "MODE_EFFECT_PLASMA",
    "MODE_EFFECT_RAIN",
    "MODE_EFFECT_RANDOM",
    "MODE_EFFECT_RIPPLE",
    "MODE_EFFECT_SCAN",
    "MODE_EFFECT_SNAKE",
    "MODE_EFFECT_SPIRAL",
    "MODE_EFFECT_TETRIS",
    "MODE_EFFECT_WAVE",
    "MODE_SCREEN_SAMPLE",
    "MODE_VIDEO_SAMPLE",
    "PIXEL_EFFECT_REGISTRY",
    "PIXEL_MODES",
    "PIXEL_MODE_IDS",
    "PixelEffectFn",
    "PixelModeInput",
    "PixelModeSpec",
    "register_pixel_effect",
]
