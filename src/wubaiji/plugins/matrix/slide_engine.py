"""Headless MatrixSlideEngine (zero Qt, zero QTimer, 11 transition handlers, LUT + OutputShaper)."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

import numpy as np

from wubaiji.plugins.matrix.shaper_lut import (
    GRAY_MAX,
    ZONE_MAX,
    OutputShaper,
    apply_zone_gamma_values,
    build_zone_luts,
    normalize_zone_gamma_dict,
    state_level,
    zone_assignment,
)
from wubaiji.plugins.matrix.slide_models import (
    PLAY_ONCE,
    PLAY_PINGPONG,
    PLAY_RANDOM,
    TRANS_CUT,
    TRANS_FADE,
    TRANS_SEQ_BOTH,
    TRANS_SEQ_OFF,
    TRANS_SEQ_ON,
    TRANS_WIPE_BT,
    TRANS_WIPE_IN,
    TRANS_WIPE_LR,
    TRANS_WIPE_OUT,
    TRANS_WIPE_RL,
    TRANS_WIPE_TB,
    MatrixSlide,
    MatrixSlideshowConfig,
)
from wubaiji.plugins.matrix.slide_presets import BuiltinSequenceGenerator

TransitionFn = Callable[
    [Sequence[str], MatrixSlide, MatrixSlide, float, np.ndarray, np.ndarray],
    np.ndarray,
]


def _frame_levels(ids: Sequence[str], frame: MatrixSlide) -> np.ndarray:
    """Return float32 [0.0, 1.0] normalized target levels per fixture."""
    return np.asarray([float(state_level(frame.states.get(fid, 0))) / float(GRAY_MAX) for fid in ids], dtype=np.float32)


def _norm_coords(fixtures: Sequence[Any], ids: Sequence[str]) -> tuple[np.ndarray, np.ndarray]:
    n = len(ids)
    if n == 0:
        return np.zeros(0, dtype=np.float32), np.zeros(0, dtype=np.float32)
    by_id: dict[str, Any] = {}
    for fx in fixtures:
        fid = str(getattr(fx, "id", "") or (fx.get("id", "") if isinstance(fx, Mapping) else ""))
        if fid:
            by_id[fid] = fx
    xs: list[float] = []
    ys: list[float] = []
    for idx, fid in enumerate(ids):
        fx = by_id.get(fid)
        if isinstance(fx, Mapping):
            px = float(fx.get("pos_x", idx) or 0.0)
            py = float(fx.get("pos_y", 0.0) or 0.0)
        elif fx is not None:
            px = float(getattr(fx, "pos_x", idx) or 0.0)
            py = float(getattr(fx, "pos_y", 0.0) or 0.0)
        else:
            px, py = float(idx), 0.0
        xs.append(px)
        ys.append(py)
    mn_x, mx_x = min(xs), max(xs)
    mn_y, mx_y = min(ys), max(ys)
    rx = mx_x - mn_x
    ry = mx_y - mn_y
    nx = np.asarray([(x - mn_x) / rx if rx > 1e-6 else (i / max(1, n - 1)) for i, x in enumerate(xs)], dtype=np.float32)
    ny = np.asarray([(y - mn_y) / ry if ry > 1e-6 else 0.5 for y in ys], dtype=np.float32)
    return nx, ny


def _trans_cut(
    ids: Sequence[str],
    _from_f: MatrixSlide,
    to_f: MatrixSlide,
    alpha: float,
    _nx: np.ndarray,
    _ny: np.ndarray,
) -> np.ndarray:
    if alpha <= 0.0:
        return _frame_levels(ids, _from_f)
    return _frame_levels(ids, to_f)


def _trans_fade(
    ids: Sequence[str],
    from_f: MatrixSlide,
    to_f: MatrixSlide,
    alpha: float,
    _nx: np.ndarray,
    _ny: np.ndarray,
) -> np.ndarray:
    a = _frame_levels(ids, from_f)
    b = _frame_levels(ids, to_f)
    t = max(0.0, min(1.0, float(alpha)))
    s = t * t * (3.0 - 2.0 * t)
    return (a + (b - a) * np.float32(s)).astype(np.float32)


def _trans_seq_on(
    ids: Sequence[str],
    from_f: MatrixSlide,
    to_f: MatrixSlide,
    alpha: float,
    _nx: np.ndarray,
    _ny: np.ndarray,
) -> np.ndarray:
    a = _frame_levels(ids, from_f)
    b = _frame_levels(ids, to_f)
    n = len(ids)
    if n == 0:
        return a
    threshold = max(0.0, min(1.0, float(alpha))) * n
    idx = np.arange(n, dtype=np.float32)
    return np.where(idx < threshold, b, a).astype(np.float32)


def _trans_seq_off(
    ids: Sequence[str],
    from_f: MatrixSlide,
    to_f: MatrixSlide,
    alpha: float,
    _nx: np.ndarray,
    _ny: np.ndarray,
) -> np.ndarray:
    a = _frame_levels(ids, from_f)
    b = _frame_levels(ids, to_f)
    n = len(ids)
    if n == 0:
        return a
    threshold = max(0.0, min(1.0, float(alpha))) * n
    idx = np.arange(n, dtype=np.float32)
    off_mask = (a > 0.0) & (b <= 0.0)
    stepped = np.where(off_mask & (idx < threshold), b, a)
    return np.where(alpha >= 1.0, b, stepped).astype(np.float32)


def _trans_seq_both(
    ids: Sequence[str],
    from_f: MatrixSlide,
    to_f: MatrixSlide,
    alpha: float,
    nx: np.ndarray,
    ny: np.ndarray,
) -> np.ndarray:
    if alpha < 0.5:
        mid = MatrixSlide(states=dict.fromkeys(ids, 0))
        return _trans_seq_off(ids, from_f, mid, alpha * 2.0, nx, ny)
    mid = MatrixSlide(states=dict.fromkeys(ids, 0))
    return _trans_seq_on(ids, mid, to_f, (alpha - 0.5) * 2.0, nx, ny)


def _wipe_metric(mode: str, nx: np.ndarray, ny: np.ndarray) -> np.ndarray:
    if mode == TRANS_WIPE_LR:
        return nx
    if mode == TRANS_WIPE_RL:
        return 1.0 - nx
    if mode == TRANS_WIPE_TB:
        return ny
    if mode == TRANS_WIPE_BT:
        return 1.0 - ny
    dist = np.hypot(nx - 0.5, ny - 0.5) / math.sqrt(0.5)
    if mode == TRANS_WIPE_OUT:
        return np.clip(dist, 0.0, 1.0)
    return np.clip(1.0 - dist, 0.0, 1.0)


def _make_wipe_handler(mode: str) -> TransitionFn:
    def _wipe(
        ids: Sequence[str],
        from_f: MatrixSlide,
        to_f: MatrixSlide,
        alpha: float,
        nx: np.ndarray,
        ny: np.ndarray,
    ) -> np.ndarray:
        a = _frame_levels(ids, from_f)
        b = _frame_levels(ids, to_f)
        metric = _wipe_metric(mode, nx, ny)
        t = max(0.0, min(1.0, float(alpha)))
        return np.where(metric <= t, b, a).astype(np.float32)

    return _wipe


TRANSITION_HANDLERS: Final[dict[str, TransitionFn]] = {
    TRANS_CUT: _trans_cut,
    TRANS_FADE: _trans_fade,
    TRANS_SEQ_ON: _trans_seq_on,
    TRANS_SEQ_OFF: _trans_seq_off,
    TRANS_SEQ_BOTH: _trans_seq_both,
    TRANS_WIPE_LR: _make_wipe_handler(TRANS_WIPE_LR),
    TRANS_WIPE_RL: _make_wipe_handler(TRANS_WIPE_RL),
    TRANS_WIPE_TB: _make_wipe_handler(TRANS_WIPE_TB),
    TRANS_WIPE_BT: _make_wipe_handler(TRANS_WIPE_BT),
    TRANS_WIPE_OUT: _make_wipe_handler(TRANS_WIPE_OUT),
    TRANS_WIPE_IN: _make_wipe_handler(TRANS_WIPE_IN),
}


class MatrixSlideEngine:
    """Headless slideshow sequencer (11 transitions, 4 play modes, BPM hold, LUT & shaper)."""

    def __init__(
        self,
        *,
        config: MatrixSlideshowConfig | None = None,
        seed: int = 189,
    ) -> None:
        self.config: MatrixSlideshowConfig = config if config is not None else MatrixSlideshowConfig()
        self.slides: list[MatrixSlide] = []
        self._fixtures: list[Any] = []
        self._sorted_ids: list[str] = []
        self._nx: np.ndarray = np.zeros(0, dtype=np.float32)
        self._ny: np.ndarray = np.zeros(0, dtype=np.float32)
        self._shaper = OutputShaper()
        self._rng = np.random.default_rng(seed)

        self._playing: bool = False
        self._paused: bool = False
        self._current_idx: int = 0
        self._prev_idx: int = 0
        self._direction: int = 1
        self._frame_elapsed: float = 0.0
        self._in_transition: bool = False
        self._trans_elapsed: float = 0.0
        self._last_values: np.ndarray = np.zeros(0, dtype=np.uint8)

    @property
    def is_playing(self) -> bool:
        return self._playing

    @property
    def is_paused(self) -> bool:
        return self._paused

    @property
    def current_index(self) -> int:
        return self._current_idx

    @property
    def sorted_ids(self) -> tuple[str, ...]:
        return tuple(self._sorted_ids)

    def set_fixtures(self, fixtures: Sequence[Any]) -> None:
        self._fixtures = list(fixtures)
        ids: list[str] = []
        for idx, fx in enumerate(self._fixtures):
            fid = str(getattr(fx, "id", "") or (fx.get("id", f"fx_{idx}") if isinstance(fx, Mapping) else f"fx_{idx}"))
            ids.append(fid)
        self._sorted_ids = ids
        self._nx, self._ny = _norm_coords(self._fixtures, ids)
        self._shaper.reset()
        self._last_values = np.zeros(len(ids), dtype=np.uint8)

    def load_config(self, config: MatrixSlideshowConfig) -> None:
        self.config = config
        self._shaper.configure(config.output_shape)

    def load_slides(self, slides: Sequence[MatrixSlide]) -> None:
        self.slides = [s.clone() for s in slides]
        self._current_idx = 0
        self._prev_idx = 0
        self._direction = 1
        self._frame_elapsed = 0.0
        self._in_transition = False
        self._trans_elapsed = 0.0

    def load_preset(
        self,
        preset_name: str,
        *,
        hold: float = 0.5,
        trans: float = 0.2,
        wings: int = 1,
        block_size: int = 1,
        wing_direction: str = "low_to_high",
        density: float = 0.35,
        sequence_options: Mapping[str, Any] | None = None,
        wing_mirror: bool = False,
        wing_reverse: bool = False,
    ) -> list[MatrixSlide]:
        slides = BuiltinSequenceGenerator.generate(
            preset_name,
            self._sorted_ids,
            hold=hold,
            trans=trans,
            wings=wings,
            block_size=block_size,
            wing_direction=wing_direction,
            density=density,
            sequence_options=sequence_options,
            wing_mirror=wing_mirror,
            wing_reverse=wing_reverse,
        )
        self.load_slides(slides)
        return self.slides

    def play(self) -> None:
        if not self.slides:
            return
        self._playing = True
        self._paused = False

    def pause(self) -> None:
        self._paused = True

    def resume(self) -> None:
        if self._playing:
            self._paused = False

    def stop(self) -> None:
        self._playing = False
        self._paused = False
        self._frame_elapsed = 0.0
        self._in_transition = False
        self._trans_elapsed = 0.0
        self._shaper.reset()
        self._last_values = np.zeros(len(self._sorted_ids), dtype=np.uint8)

    def goto(self, idx: int, *, trigger_transition: bool = False) -> None:
        if not self.slides:
            return
        clamped = max(0, min(len(self.slides) - 1, idx))
        if trigger_transition and clamped != self._current_idx:
            self._prev_idx = self._current_idx
            self._current_idx = clamped
            self._frame_elapsed = 0.0
            self._trans_elapsed = 0.0
            self._in_transition = self.slides[clamped].transition_time > 1e-4 and (
                self.slides[clamped].transition_mode != TRANS_CUT
            )
        else:
            self._prev_idx = clamped
            self._current_idx = clamped
            self._frame_elapsed = 0.0
            self._trans_elapsed = 0.0
            self._in_transition = False

    def _pick_next_index(self) -> int | None:
        n = len(self.slides)
        if n <= 0:
            return None
        if n == 1:
            return None if self.config.play_mode == PLAY_ONCE else 0
        mode = self.config.play_mode
        if mode == PLAY_ONCE:
            return self._current_idx + 1 if self._current_idx + 1 < n else None
        if mode == PLAY_PINGPONG:
            nxt = self._current_idx + self._direction
            if nxt >= n or nxt < 0:
                self._direction *= -1
                nxt = max(0, min(n - 1, self._current_idx + self._direction))
            return nxt
        if mode == PLAY_RANDOM:
            cand = int(self._rng.integers(0, n))
            return (cand + 1) % n if cand == self._current_idx else cand
        return (self._current_idx + 1) % n

    def step_next(self) -> bool:
        nxt = self._pick_next_index()
        if nxt is None:
            self._playing = False
            return False
        self.goto(nxt, trigger_transition=True)
        return True

    def step_prev(self) -> bool:
        if not self.slides:
            return False
        nxt = (self._current_idx - 1) % len(self.slides)
        self.goto(nxt, trigger_transition=True)
        return True

    def _compute_raw_weights(self) -> np.ndarray:
        n_fx = len(self._sorted_ids)
        if n_fx == 0 or not self.slides:
            return np.zeros(n_fx, dtype=np.float32)
        cur = self.slides[self._current_idx]
        if not self._in_transition or self.config.play_mode == "":
            return _frame_levels(self._sorted_ids, cur)
        prev = self.slides[self._prev_idx]
        dur = max(1e-4, float(cur.transition_time))
        alpha = max(0.0, min(1.0, self._trans_elapsed / dur))
        handler = TRANSITION_HANDLERS.get(cur.transition_mode, _trans_cut)
        return handler(self._sorted_ids, prev, cur, alpha, self._nx, self._ny)

    def _apply_levels_and_shaping(self, weights: np.ndarray, dt: float) -> np.ndarray:
        if weights.size == 0 or not self.slides:
            return np.zeros(len(self._sorted_ids), dtype=np.uint8)
        cur = self.slides[self._current_idx]
        on_val = self.config.global_on_value if self.config.global_on_value >= 0 else cur.on_value
        off_val = self.config.global_off_value if self.config.global_off_value >= 0 else cur.off_value
        on_v = max(0, min(GRAY_MAX, round(on_val)))
        off_v = max(0, min(GRAY_MAX, round(off_val)))
        scaled = np.float32(off_v) + weights * np.float32(on_v - off_v)
        self._shaper.configure(self.config.output_shape)
        shaped = self._shaper.process_array(scaled, dt)
        vals = np.clip(np.round(shaped), 0, GRAY_MAX).astype(np.uint8)
        gamma_cfg = self.config.output_gamma
        if isinstance(gamma_cfg, Mapping) and bool(gamma_cfg.get("enabled", False)):
            zcnt = max(1, min(ZONE_MAX, round(float(gamma_cfg.get("zone_count", 2) or 2))))
            raw_g = gamma_cfg.get("gammas", (1.0,) * zcnt)
            g_dict = normalize_zone_gamma_dict(
                dict(enumerate(raw_g)) if isinstance(raw_g, Sequence) else raw_g,
                zones=zcnt,
            )
            luts = build_zone_luts(g_dict, zones=zcnt)
            zones = zone_assignment(len(vals), zones=zcnt)
            vals = apply_zone_gamma_values(vals, luts, zones)
        return vals

    def tick_values(self, dt: float) -> np.ndarray:
        """Advance clock by `dt` seconds and return uint8 array aligned with `sorted_ids`."""
        dt_f = max(0.0, float(dt))
        if not self.slides or not self._sorted_ids:
            return np.zeros(len(self._sorted_ids), dtype=np.uint8)

        if self._playing and not self._paused:
            cur = self.slides[self._current_idx]
            if self._in_transition:
                self._trans_elapsed += dt_f
                if self._trans_elapsed >= max(1e-4, float(cur.transition_time)):
                    self._in_transition = False
                    self._trans_elapsed = 0.0
            else:
                hold_dur = self.config.effective_hold_time(cur)
                self._frame_elapsed += dt_f
                if hold_dur > 0.0 and self._frame_elapsed >= hold_dur:
                    self.step_next()

        weights = self._compute_raw_weights()
        vals = self._apply_levels_and_shaping(weights, max(1e-3, dt_f))
        self._last_values = vals
        return vals

    def tick(self, dt: float) -> dict[str, int]:
        """Advance clock by `dt` seconds and return `{fixture_id: 0..255}`."""
        vals = self.tick_values(dt)
        return {fid: int(vals[i]) for i, fid in enumerate(self._sorted_ids)}

    def get_fixture_outputs(self) -> dict[str, int]:
        return {fid: int(self._last_values[i]) for i, fid in enumerate(self._sorted_ids)}


__all__: Final[list[str]] = [
    "TRANSITION_HANDLERS",
    "MatrixSlideEngine",
]
