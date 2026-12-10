"""Headless MatrixGrid and MatrixPixelEngine (zero Qt, zero audio threads, registry-dispatched)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, Final

import numpy as np

from wubaiji.plugins.effects.ordering import (
    WING_DIRECTION_LOW_TO_HIGH,
    build_wing_block_units,
    normalize_wing_direction,
)
from wubaiji.plugins.matrix.pixel_modes import (
    MODE_EFFECT_WAVE,
    PIXEL_EFFECT_REGISTRY,
    PixelModeInput,
)
from wubaiji.plugins.matrix.shaper_lut import (
    GRAY_MAX,
    ZONE_MAX,
    apply_zone_gamma_values,
    build_zone_luts,
    normalize_zone_gamma_dict,
    zone_assignment,
)


def _fx_id(fx: Any, idx: int) -> str:
    if isinstance(fx, Mapping):
        return str(fx.get("id", f"fx_{idx}") or f"fx_{idx}")
    return str(getattr(fx, "id", f"fx_{idx}") or f"fx_{idx}")


def _fx_pos(fx: Any) -> tuple[float, float]:
    if isinstance(fx, Mapping):
        return float(fx.get("pos_x", 0.0) or 0.0), float(fx.get("pos_y", 0.0) or 0.0)
    return float(getattr(fx, "pos_x", 0.0) or 0.0), float(getattr(fx, "pos_y", 0.0) or 0.0)


class MatrixGrid:
    """Normalized logical 2D matrix coordinate mapping over any fixture layout."""

    def __init__(self, fixtures: Sequence[Any], wings: int = 1, block_size: int = 1) -> None:
        self.fixtures = list(fixtures)
        self.n = len(self.fixtures)
        if self.n == 0:
            self.norm_x: list[float] = []
            self.norm_y: list[float] = []
            self.norm_x_np = np.zeros(0, dtype=np.float32)
            self.norm_y_np = np.zeros(0, dtype=np.float32)
            self.col_np = np.zeros(0, dtype=np.int32)
            self.row_np = np.zeros(0, dtype=np.int32)
            self.unit_np = np.zeros(0, dtype=np.int32)
            self.unit_count = 0
            self.cols = 0
            self.rows = 0
            return

        pts = [_fx_pos(fx) for fx in self.fixtures]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        mn_x, mx_x = min(xs), max(xs)
        mn_y, mx_y = min(ys), max(ys)
        rx = max(1e-6, mx_x - mn_x)
        ry = max(1e-6, mx_y - mn_y)
        raw_x = np.asarray([(x - mn_x) / rx for x in xs], dtype=np.float32)
        raw_y = np.asarray([(y - mn_y) / ry for y in ys], dtype=np.float32)

        w = max(1, min(round(wings or 1), self.n))
        bs = max(1, round(block_size or 1))
        wing_size = max(1, math.ceil(self.n / w))
        unit_ids = np.zeros(self.n, dtype=np.int32)
        unit_ranges: list[tuple[int, int]] = []
        unit = 0
        for wing_idx in range(w):
            wing_start = wing_idx * wing_size
            wing_end = min(self.n, wing_start + wing_size)
            for start in range(wing_start, wing_end, bs):
                end = min(wing_end, start + bs)
                unit_ids[start:end] = unit
                unit_ranges.append((start, end))
                unit += 1
        if not unit_ranges:
            unit_ranges = [(0, self.n)]
            unit = 1
        self.unit_np = unit_ids
        self.unit_count = max(1, unit)

        unit_x = np.zeros(self.unit_count, dtype=np.float32)
        unit_y = np.zeros(self.unit_count, dtype=np.float32)
        for u_idx, (start, end) in enumerate(unit_ranges):
            unit_x[u_idx] = float(np.mean(raw_x[start:end]))
            unit_y[u_idx] = float(np.mean(raw_y[start:end]))

        self.norm_x_np = unit_x[unit_ids].astype(np.float32)
        self.norm_y_np = unit_y[unit_ids].astype(np.float32)
        self.norm_x = [float(v) for v in self.norm_x_np]
        self.norm_y = [float(v) for v in self.norm_y_np]

        unit_x_keys = [round(float(v), 5) for v in unit_x]
        unit_y_keys = [round(float(v), 5) for v in unit_y]
        unique_x = sorted(set(unit_x_keys))
        unique_y = sorted(set(unit_y_keys))
        if len(unique_x) * len(unique_y) > max(self.unit_count * 4, 4096):
            self.cols = self.unit_count
            self.rows = 1
            self.col_np = unit_ids.astype(np.int32, copy=True)
            self.row_np = np.zeros(self.n, dtype=np.int32)
        else:
            x_map = {k: i for i, k in enumerate(unique_x)}
            y_map = {k: i for i, k in enumerate(unique_y)}
            self.cols = max(1, len(unique_x))
            self.rows = max(1, len(unique_y))
            unit_col = np.asarray([x_map[k] for k in unit_x_keys], dtype=np.int32)
            unit_row = np.asarray([y_map[k] for k in unit_y_keys], dtype=np.int32)
            self.col_np = unit_col[unit_ids]
            self.row_np = unit_row[unit_ids]

    def get_norm_pos(self, idx: int) -> tuple[float, float]:
        if 0 <= idx < self.n:
            return self.norm_x[idx], self.norm_y[idx]
        return 0.5, 0.5

    def get_col_row(self, idx: int) -> tuple[int, int]:
        if 0 <= idx < self.n:
            return int(self.col_np[idx]), int(self.row_np[idx])
        return 0, 0

    def distance_to_center(self, idx: int) -> float:
        nx, ny = self.get_norm_pos(idx)
        return math.hypot(nx - 0.5, ny - 0.5)


def _resize_luma_grid(frame: np.ndarray, rows: int, cols: int, channel: str = "luminance") -> np.ndarray:
    """Convert HxW or HxWx3 numpy image to normalized `[0, 1]` `(rows, cols)` float32 grid."""
    arr = np.asarray(frame, dtype=np.float32)
    if arr.size == 0 or rows <= 0 or cols <= 0:
        return np.zeros((max(1, rows), max(1, cols)), dtype=np.float32)
    if float(np.max(arr)) > 1.0:
        arr = arr / 255.0
    if arr.ndim == 3 and arr.shape[2] >= 3:
        r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]
        if channel == "red":
            luma = r
        elif channel == "green":
            luma = g
        elif channel == "blue":
            luma = b
        else:
            luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
    elif arr.ndim == 2:
        luma = arr
    else:
        return np.zeros((rows, cols), dtype=np.float32)
    src_h, src_w = luma.shape
    r_idx = np.clip(np.round(np.linspace(0, src_h - 1, rows)).astype(np.int32), 0, src_h - 1)
    c_idx = np.clip(np.round(np.linspace(0, src_w - 1, cols)).astype(np.int32), 0, src_w - 1)
    return np.clip(luma[np.ix_(r_idx, c_idx)], 0.0, 1.0).astype(np.float32)


class MatrixPixelEngine:
    """Headless procedural, audio-reactive, and media-sampled matrix pixel engine."""

    def __init__(self, *, mode: str = MODE_EFFECT_WAVE) -> None:
        self._mode: str = mode
        self._running: bool = False
        self._t: float = 0.0
        self._fixtures: list[Any] = []
        self._sorted_ids: list[str] = []
        self._grid: MatrixGrid | None = None
        self._effect_state: dict[str, Any] = {}

        # Core parameters
        self.speed: float = 1.0
        self.scale: float = 1.0
        self.density: float = 0.5
        self.threshold: float = 0.35
        self.invert: bool = False

        # Wings / block flags
        self.wings: int = 1
        self.block_size: int = 1
        self.wing_mirror: bool = False
        self.wing_reverse: bool = False
        self.wing_direction: str = WING_DIRECTION_LOW_TO_HIGH

        # Audio controls & reactive state
        self.pixel_audio_reactive: bool = True
        self.audio_amplitude: float = 1.0
        self.audio_bar_direction: str = "bottom"
        self.audio_bar_style: str = "solid"
        self.audio_bar_gamma: float = 0.85
        self.audio_bar_softness: float = 0.15
        self.audio_bar_smoothing: float = 0.3
        self.audio_bar_motion: float = 0.5
        self.matrix_audio_mod_target: str = "none"  # none | amplitude | threshold
        self.matrix_audio_mod_amount: float = 0.0
        self.matrix_audio_mod_floor: float = 0.0
        self.matrix_audio_mod_attack_ms: float = 40.0
        self.matrix_audio_mod_release_ms: float = 180.0

        self._audio_bands: np.ndarray = np.zeros(8, dtype=np.float32)
        self._audio_rms: float = 0.0
        self._is_beat: bool = False

        # Media sample grids & channel
        self.screen_channel: str = "luminance"
        self._screen_grid: np.ndarray | None = None
        self._video_grid: np.ndarray | None = None
        self._sample_mask: np.ndarray | None = None

        # Output Zone Gamma LUT
        self.output_gamma: dict[str, Any] = {"enabled": False, "zone_count": 2, "gammas": [1.0, 1.0]}

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def grid(self) -> MatrixGrid | None:
        return self._grid

    @property
    def sorted_ids(self) -> tuple[str, ...]:
        return tuple(self._sorted_ids)

    @property
    def is_running(self) -> bool:
        return self._running

    def start(self) -> None:
        self._running = True

    def stop(self) -> None:
        self._running = False

    def reset_time(self) -> None:
        self._t = 0.0
        self._effect_state.clear()

    def set_mode(self, mode: str) -> None:
        if mode not in PIXEL_EFFECT_REGISTRY:
            raise KeyError(f"Unknown matrix pixel mode: {mode!r}")
        if mode != self._mode:
            self._mode = mode
            self._effect_state.clear()

    def is_audio_mode(self, mode: str | None = None) -> bool:
        m = self._mode if mode is None else mode
        spec = PIXEL_EFFECT_REGISTRY.get(m)
        return bool(spec and spec.is_audio)

    def set_fixtures(self, fixtures: Sequence[Any], *, sort_by_xy: bool = False) -> None:
        items = list(fixtures)
        if sort_by_xy:
            items.sort(key=lambda fx: (_fx_pos(fx)[0], _fx_pos(fx)[1]))
        self._fixtures = items
        self._sorted_ids = [_fx_id(fx, idx) for idx, fx in enumerate(items)]
        self._rebuild_grid()

    def _rebuild_grid(self) -> None:
        self._grid = MatrixGrid(self._fixtures, wings=self.wings, block_size=self.block_size)

    def set_wing_options(
        self,
        *,
        wings: int = 1,
        block_size: int = 1,
        wing_mirror: bool = False,
        wing_reverse: bool = False,
        wing_direction: str = WING_DIRECTION_LOW_TO_HIGH,
    ) -> None:
        self.wings = max(1, wings)
        self.block_size = max(1, block_size)
        self.wing_mirror = bool(wing_mirror)
        self.wing_reverse = bool(wing_reverse)
        self.wing_direction = normalize_wing_direction(wing_direction)
        self._rebuild_grid()

    def set_audio_frame(
        self,
        *,
        bands: Sequence[float] | np.ndarray = (),
        rms: float = 0.0,
        is_beat: bool = False,
    ) -> None:
        arr = np.asarray(list(bands) if not isinstance(bands, np.ndarray) else bands, dtype=np.float32)
        if arr.size == 0:
            self._audio_bands = np.zeros(8, dtype=np.float32)
        else:
            self._audio_bands = arr
        self._audio_rms = max(0.0, float(rms))
        self._is_beat = bool(is_beat)

    def submit_screen_frame(self, frame: np.ndarray, *, channel: str | None = None) -> None:
        ch = channel or self.screen_channel
        rows = max(1, self._grid.rows) if self._grid is not None else 4
        cols = max(1, self._grid.cols) if self._grid is not None else 4
        grid = _resize_luma_grid(frame, rows, cols, channel=ch)
        if self._sample_mask is not None and self._sample_mask.shape == grid.shape:
            grid = np.clip(grid * self._sample_mask, 0.0, 1.0).astype(np.float32)
        self._screen_grid = grid

    def submit_video_frame(self, frame: np.ndarray, *, channel: str | None = None) -> None:
        ch = channel or self.screen_channel
        rows = max(1, self._grid.rows) if self._grid is not None else 4
        cols = max(1, self._grid.cols) if self._grid is not None else 4
        grid = _resize_luma_grid(frame, rows, cols, channel=ch)
        if self._sample_mask is not None and self._sample_mask.shape == grid.shape:
            grid = np.clip(grid * self._sample_mask, 0.0, 1.0).astype(np.float32)
        self._video_grid = grid

    def set_sample_mask(self, mask: np.ndarray | None) -> None:
        self._sample_mask = np.clip(np.asarray(mask, dtype=np.float32), 0.0, 1.0) if mask is not None else None

    def _effective_audio(self) -> tuple[np.ndarray, float, bool]:
        if not self.pixel_audio_reactive:
            t = self._t
            bands = np.asarray(
                [0.5 + 0.45 * math.sin(t * (1.1 + i * 0.17) * math.tau + i * 0.73) for i in range(8)],
                dtype=np.float32,
            )
            rms = 0.45 + 0.35 * math.sin(t * math.tau)
            beat = (t % 1.0) < 0.08
            return np.clip(bands, 0.0, 1.0), max(0.0, rms), beat
        return self._audio_bands, self._audio_rms, self._is_beat

    def _apply_wings_blocks(self, weights: np.ndarray) -> np.ndarray:
        n = weights.size
        if n == 0 or (
            self.wings <= 1
            and self.block_size <= 1
            and not self.wing_mirror
            and not self.wing_reverse
            and self.wing_direction == WING_DIRECTION_LOW_TO_HIGH
        ):
            return weights
        units = build_wing_block_units(
            list(range(n)),
            wings=self.wings,
            block_size=self.block_size,
            direction=self.wing_direction,
            mirror=self.wing_mirror,
            reverse=self.wing_reverse,
        )
        if not units:
            return weights
        out = weights.copy()
        span = max(1, len(units))
        for u_idx, members in enumerate(units):
            src_idx = min(n - 1, round((u_idx / span) * n))
            val = float(weights[src_idx])
            for fx_idx in members:
                if 0 <= fx_idx < n:
                    out[fx_idx] = val
        return out

    def _apply_audio_modulation(self, weights: np.ndarray, dt: float) -> np.ndarray:
        if self.matrix_audio_mod_target == "none" or self.matrix_audio_mod_amount <= 1e-6:
            return weights
        _bands, rms, _beat = self._effective_audio()
        prev = float(self._effect_state.get("_audio_mod_env", 0.0))
        tc = (
            max(1e-3, self.matrix_audio_mod_attack_ms / 1000.0)
            if rms >= prev
            else max(1e-3, self.matrix_audio_mod_release_ms / 1000.0)
        )
        alpha = min(1.0, max(1e-4, dt) / tc)
        env = prev + (rms - prev) * alpha
        self._effect_state["_audio_mod_env"] = env
        amt = max(0.0, min(1.0, self.matrix_audio_mod_amount))
        floor = max(0.0, min(1.0, self.matrix_audio_mod_floor))
        gain = floor + (1.0 - floor) * min(1.0, env * (1.0 + amt))
        return np.clip(weights * np.float32(gain), 0.0, 1.0).astype(np.float32)

    def _apply_zone_gamma(self, values: np.ndarray) -> np.ndarray:
        cfg = self.output_gamma
        if not isinstance(cfg, Mapping) or not bool(cfg.get("enabled", False)) or values.size == 0:
            return values
        zcnt = max(1, min(ZONE_MAX, round(float(cfg.get("zone_count", 2) or 2))))
        raw_g = cfg.get("gammas", (1.0,) * zcnt)
        g_dict = normalize_zone_gamma_dict(dict(enumerate(raw_g)) if isinstance(raw_g, Sequence) else raw_g, zones=zcnt)
        luts = build_zone_luts(g_dict, zones=zcnt)
        zones = zone_assignment(values.size, zones=zcnt)
        return apply_zone_gamma_values(values, luts, zones)

    def tick_weights(self, dt: float = 0.04) -> np.ndarray:
        """Advance engine clock by `dt` seconds and return continuous `[0.0, 1.0]` weights."""
        dt_f = max(0.0, float(dt))
        self._t += dt_f
        grid = self._grid
        if grid is None or grid.n == 0:
            return np.zeros(0, dtype=np.float32)

        spec = PIXEL_EFFECT_REGISTRY.get(self._mode)
        if spec is None:
            return np.zeros(grid.n, dtype=np.float32)

        bands, rms, beat = self._effective_audio()
        inp = PixelModeInput(
            t=self._t,
            dt=max(1e-4, dt_f),
            n=grid.n,
            cols=max(1, grid.cols),
            rows=max(1, grid.rows),
            norm_x=grid.norm_x_np,
            norm_y=grid.norm_y_np,
            col_np=grid.col_np,
            row_np=grid.row_np,
            speed=self.speed,
            scale=self.scale,
            density=self.density,
            audio_bands=bands,
            audio_rms=rms,
            is_beat=beat,
            audio_amplitude=self.audio_amplitude,
            audio_bar_direction=self.audio_bar_direction,
            audio_bar_style=self.audio_bar_style,
            audio_bar_gamma=self.audio_bar_gamma,
            audio_bar_softness=self.audio_bar_softness,
            audio_bar_smoothing=self.audio_bar_smoothing,
            audio_bar_motion=self.audio_bar_motion,
            state=self._effect_state,
            screen_grid=self._screen_grid,
            video_grid=self._video_grid,
        )
        raw = spec.handler(inp, self._mode)
        w = self._apply_wings_blocks(np.clip(raw, 0.0, 1.0).astype(np.float32))
        return self._apply_audio_modulation(w, max(1e-3, dt_f))

    def tick_values(self, dt: float = 0.04) -> np.ndarray:
        """Advance clock and return thresholded & zone-gamma-LUT uint8 output array (`0` or `255` LUT)."""
        weights = self.tick_weights(dt)
        if weights.size == 0:
            return np.zeros(0, dtype=np.uint8)
        on = weights >= float(self.threshold)
        if self.invert:
            on = np.logical_not(on)
        vals = on.astype(np.uint8) * np.uint8(GRAY_MAX)
        return self._apply_zone_gamma(vals)

    def tick(self, dt: float = 0.04) -> dict[str, bool]:
        """Advance clock and return legacy `{fixture_id: bool}` state map."""
        vals = self.tick_values(dt)
        return {fid: bool(vals[i] > 0) for i, fid in enumerate(self._sorted_ids)}


__all__: Final[list[str]] = [
    "MatrixGrid",
    "MatrixPixelEngine",
]
