"""Headless matrix grayscale frames, output shaper, zone gamma LUT, and wing remapping.

Zero Qt imports, zero global mutable state, NumPy-vectorized hot paths.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final

import numpy as np

from wubaiji.plugins.effects.ordering import (
    WING_DIRECTION_LOW_TO_HIGH,
    build_wing_block_units,
    normalize_wing_direction,
)

GRAY_MAX: Final[int] = 255
GRAY_LEVELS: Final[int] = 256

OUTPUT_SHAPE_DEFAULTS: Final[dict[str, float | str]] = {
    "attack_ms": 0.0,
    "release_ms": 0.0,
    "curve": "linear",
    "inertia": 0.0,
}

ZONE_MIN: Final[int] = 1
ZONE_MAX: Final[int] = 8
GAMMA_MIN: Final[float] = 0.05
GAMMA_MAX: Final[float] = 4.0

_EASE_FUNCS_SCALAR: Final[dict[str, Callable[[float], float]]] = {
    "linear": lambda t: t,
    "ease_in": lambda t: t * t,
    "ease_out": lambda t: 1.0 - (1.0 - t) ** 2,
    "ease_in_out": lambda t: t * t * (3.0 - 2.0 * t),
    "exponential": lambda t: (math.exp(t) - 1.0) / (math.e - 1.0),
}

EASE_FUNCS_V: Final[dict[str, Callable[[np.ndarray], np.ndarray]]] = {
    "linear": lambda t: t,
    "ease_in": lambda t: t * t,
    "ease_out": lambda t: 1.0 - np.square(1.0 - t),
    "ease_in_out": lambda t: t * t * (3.0 - 2.0 * t),
    "exponential": lambda t: (np.exp(t) - 1.0) / (math.e - 1.0),
}


# ---------------------------------------------------------------------------
# Grayscale Frame Helpers (matrix_gray_frames parity)
# ---------------------------------------------------------------------------


def state_level(value: Any) -> int:
    """Convert bool/numeric/None cell state into a quantized integer in [0, 255]."""
    if isinstance(value, bool):
        return GRAY_MAX if value else 0
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        num = float(value)
        if not math.isfinite(num):
            return 0
        if 0.0 < num < 1.0:
            num *= GRAY_MAX
        return max(0, min(GRAY_MAX, round(num)))
    return GRAY_MAX if bool(value) else 0


def normalize_state_value(value: Any, *, grayscale: bool) -> bool | int:
    """Normalize a cell state to `bool` (binary) or `int` 0..255 (grayscale)."""
    lvl = state_level(value)
    if grayscale:
        return lvl
    return lvl >= 128


def normalize_states(
    states: Sequence[Sequence[Any]],
    rows: int,
    cols: int,
    *,
    grayscale: bool | None = None,
) -> list[list[bool | int]]:
    """Resize/pad a 2D state matrix into `rows x cols`."""
    use_gray = has_grayscale(states) if grayscale is None else bool(grayscale)
    out: list[list[bool | int]] = []
    for r in range(rows):
        src_row = states[r] if r < len(states) else ()
        row_out: list[bool | int] = []
        for c in range(cols):
            raw = src_row[c] if c < len(src_row) else 0
            row_out.append(normalize_state_value(raw, grayscale=use_gray))
        out.append(row_out)
    return out


def has_grayscale(states: Sequence[Sequence[Any]]) -> bool:
    """Return True if any non-binary integer level (1..254) or fractional float is present."""
    for row in states:
        for cell in row:
            if isinstance(cell, bool) or cell is None:
                continue
            if isinstance(cell, float):
                if 0.0 < cell < 1.0 or (1 <= round(cell) < GRAY_MAX):
                    return True
            elif isinstance(cell, int) and 0 < cell < GRAY_MAX:
                return True
    return False


def sample_gray_to_fixtures(
    states: Sequence[Sequence[Any]],
    rows: int,
    cols: int,
    fixtures: Sequence[Any],
    positions: Mapping[str, Mapping[str, Any]] | None = None,
    *,
    fallback_col: int = 0,
    fallback_row: int = 0,
) -> dict[str, int]:
    """Nearest/bilinear sample a `rows x cols` gray state grid onto fixtures -> `{fid: 0..255}`."""
    n = len(fixtures)
    if n == 0 or rows <= 0 or cols <= 0:
        return {}
    grid = np.zeros((rows, cols), dtype=np.float32)
    for r in range(min(rows, len(states))):
        row_s = states[r]
        for c in range(min(cols, len(row_s))):
            grid[r, c] = float(state_level(row_s[c]))

    xs: list[float] = []
    ys: list[float] = []
    for idx, fx in enumerate(fixtures):
        fid = str(getattr(fx, "id", "") or (fx.get("id", "") if isinstance(fx, Mapping) else ""))
        p = positions.get(fid, {}) if positions is not None else {}
        if isinstance(fx, Mapping):
            px = float(p.get("pos_x", fx.get("pos_x", idx)) or 0.0)
            py = float(p.get("pos_y", fx.get("pos_y", 0.0)) or 0.0)
        else:
            px = float(p.get("pos_x", getattr(fx, "pos_x", idx)) or 0.0)
            py = float(p.get("pos_y", getattr(fx, "pos_y", 0.0)) or 0.0)
        xs.append(px)
        ys.append(py)

    mn_x, mx_x = min(xs), max(xs)
    mn_y, mx_y = min(ys), max(ys)
    rx = mx_x - mn_x
    ry = mx_y - mn_y
    out: dict[str, int] = {}
    for idx, fx in enumerate(fixtures):
        fid = str(getattr(fx, "id", "") or (fx.get("id", f"fx_{idx}") if isinstance(fx, Mapping) else f"fx_{idx}"))
        if rx > 1e-6:
            gx = ((xs[idx] - mn_x) / rx) * (cols - 1)
        else:
            gx = float(min(cols - 1, max(0, fallback_col if cols == 1 else idx % cols)))
        gy = (ys[idx] - mn_y) / ry * (rows - 1) if ry > 1e-06 else float(min(rows - 1, max(0, fallback_row)))
        ci = max(0, min(cols - 1, round(gx)))
        ri = max(0, min(rows - 1, round(gy)))
        out[fid] = max(0, min(GRAY_MAX, round(float(grid[ri, ci]))))
    return out


# ---------------------------------------------------------------------------
# Output Shaper (output_shaper.py parity)
# ---------------------------------------------------------------------------


@dataclass
class OutputShapeParams:
    """Attack / release / easing curve / inertia shaping configuration."""

    attack_ms: float = 0.0
    release_ms: float = 0.0
    curve: str = "linear"
    inertia: float = 0.0

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any] | None) -> OutputShapeParams:
        if not raw:
            return cls()
        curve = str(raw.get("curve", "linear") or "linear")
        if curve not in _EASE_FUNCS_SCALAR:
            curve = "linear"
        return cls(
            attack_ms=max(0.0, float(raw.get("attack_ms", 0.0) or 0.0)),
            release_ms=max(0.0, float(raw.get("release_ms", 0.0) or 0.0)),
            curve=curve,
            inertia=max(0.0, min(0.95, float(raw.get("inertia", 0.0) or 0.0))),
        )

    def to_dict(self) -> dict[str, float | str]:
        return {
            "attack_ms": float(self.attack_ms),
            "release_ms": float(self.release_ms),
            "curve": self.curve,
            "inertia": float(self.inertia),
        }


def normalize_output_shape_dict(raw: Mapping[str, Any] | None) -> dict[str, float | str]:
    return OutputShapeParams.from_dict(raw).to_dict()


def curve_value(curve: str, frac: float) -> float:
    x = max(0.0, min(1.0, float(frac)))
    fn = _EASE_FUNCS_SCALAR.get(curve)
    return float(fn(x)) if fn is not None else x


class OutputShaper:
    """Vectorized attack/release envelope + easing curve + optional inertia over float [0, 255]."""

    def __init__(self, params: OutputShapeParams | None = None) -> None:
        self.params: OutputShapeParams = params if params is not None else OutputShapeParams()
        self._current: np.ndarray = np.zeros(0, dtype=np.float32)
        self._velocity: np.ndarray = np.zeros(0, dtype=np.float32)

    def reset(self) -> None:
        self._current = np.zeros(0, dtype=np.float32)
        self._velocity = np.zeros(0, dtype=np.float32)

    def configure(self, params: OutputShapeParams | Mapping[str, Any]) -> None:
        self.params = params if isinstance(params, OutputShapeParams) else OutputShapeParams.from_dict(params)

    def process_array(self, target: np.ndarray, dt: float) -> np.ndarray:
        arr = np.asarray(target, dtype=np.float32)
        n = int(arr.size)
        if n == 0:
            return arr
        p = self.params
        if p.attack_ms <= 0.0 and p.release_ms <= 0.0 and p.inertia <= 0.0:
            self._current = arr.copy()
            self._velocity = np.zeros(n, dtype=np.float32)
            return self._current
        if self._current.shape != arr.shape:
            self._current = arr.copy()
            self._velocity = np.zeros(n, dtype=np.float32)
            return self._current
        dt_eff = max(1e-4, float(dt))
        diff = arr - self._current
        tc = np.where(diff >= 0.0, max(1e-4, p.attack_ms / 1000.0), max(1e-4, p.release_ms / 1000.0))
        instant = (diff >= 0.0) & (p.attack_ms <= 0.0) | (diff < 0.0) & (p.release_ms <= 0.0)
        frac = np.clip(dt_eff / tc, 0.0, 1.0).astype(np.float64)
        ease_fn = EASE_FUNCS_V.get(p.curve)
        if ease_fn is not None and p.curve != "linear":
            frac = np.clip(ease_fn(frac), 0.0, 1.0)
        base_next = np.where(instant, arr, self._current + diff * frac.astype(np.float32))
        if p.inertia > 0.0:
            desired_vel = np.where(instant, np.float32(0.0), diff / tc.astype(np.float32))
            new_vel = self._velocity + (desired_vel - self._velocity) * np.float32(1.0 - p.inertia)
            self._velocity = np.where(instant, np.float32(0.0), new_vel).astype(np.float32)
            cand = self._current + self._velocity * np.float32(dt_eff)
            crossed = (cand - arr) * diff > 0.0
            base_next = np.where(instant, arr, np.where(crossed, base_next, cand))
        else:
            self._velocity = np.zeros(n, dtype=np.float32)
        self._current = np.clip(base_next, 0.0, 255.0).astype(np.float32)
        return self._current


# ---------------------------------------------------------------------------
# Zone Gamma LUT (matrix_output_lut.py parity)
# ---------------------------------------------------------------------------


def normalize_zone_gamma_dict(raw: Mapping[Any, Any] | None, zones: int = ZONE_MAX) -> dict[int, float]:
    """Normalize per-zone gamma exponents in `[GAMMA_MIN, GAMMA_MAX]`."""
    n_zones = max(ZONE_MIN, min(ZONE_MAX, zones))
    out: dict[int, float] = dict.fromkeys(range(n_zones), 1.0)
    if not raw:
        return out
    for key, val in raw.items():
        try:
            zi = int(key)
        except (TypeError, ValueError):
            continue
        if 0 <= zi < n_zones:
            try:
                gf = float(val)
            except (TypeError, ValueError):
                continue
            if math.isfinite(gf):
                out[zi] = max(GAMMA_MIN, min(GAMMA_MAX, gf))
    return out


def build_gamma_lut(gamma: float) -> np.ndarray:
    """Build 256-entry uint8 gamma LUT mapping 0..255 -> 0..255."""
    g = max(GAMMA_MIN, min(GAMMA_MAX, float(gamma)))
    if abs(g - 1.0) < 1e-6:
        return np.arange(GRAY_LEVELS, dtype=np.uint8)
    x = np.arange(GRAY_LEVELS, dtype=np.float64) / float(GRAY_MAX)
    return np.clip(np.round(np.power(x, g) * float(GRAY_MAX)), 0.0, float(GRAY_MAX)).astype(np.uint8)


def build_zone_luts(zone_gamma: Mapping[int, float], zones: int = ZONE_MAX) -> np.ndarray:
    """Return `(zones, 256)` uint8 LUT table."""
    norm = normalize_zone_gamma_dict(zone_gamma, zones=zones)
    table = np.zeros((len(norm), GRAY_LEVELS), dtype=np.uint8)
    for zi, g in norm.items():
        table[zi] = build_gamma_lut(g)
    return table


def zone_assignment(n_fixtures: int, zones: int = 1) -> np.ndarray:
    """Assign each fixture index `[0..n)` evenly into `[0..zones)`."""
    n = max(0, n_fixtures)
    z = max(ZONE_MIN, min(ZONE_MAX, zones))
    if n == 0:
        return np.zeros(0, dtype=np.int32)
    if z == 1:
        return np.zeros(n, dtype=np.int32)
    idx = np.arange(n, dtype=np.int32)
    return np.minimum(z - 1, (idx * z) // n).astype(np.int32)


def apply_zone_gamma_values(
    values: np.ndarray,
    zone_luts: np.ndarray,
    zones_of_fx: np.ndarray,
) -> np.ndarray:
    """Apply quantized uint8 LUT per fixture zone."""
    vals = np.clip(np.asarray(values, dtype=np.int32), 0, GRAY_MAX)
    if vals.size == 0 or zone_luts.size == 0:
        return vals.astype(np.uint8)
    z_idx = np.clip(zones_of_fx, 0, zone_luts.shape[0] - 1)
    return zone_luts[z_idx, vals].astype(np.uint8)


def apply_zone_gamma_weights(
    weights: np.ndarray,
    zone_luts: np.ndarray,
    zones_of_fx: np.ndarray,
) -> np.ndarray:
    """Apply zone LUT to `[0, 1]` float32 weights -> `[0, 1]` float32."""
    w = np.clip(np.asarray(weights, dtype=np.float32), 0.0, 1.0)
    if w.size == 0 or zone_luts.size == 0:
        return w
    u8 = np.clip(np.round(w * float(GRAY_MAX)), 0, GRAY_MAX).astype(np.int32)
    out_u8 = apply_zone_gamma_values(u8, zone_luts, zones_of_fx)
    return (out_u8.astype(np.float32) / float(GRAY_MAX)).astype(np.float32)


# ---------------------------------------------------------------------------
# Wing / Block / Mirror / Reverse Slide Remapping (matrix_wing_flags parity)
# ---------------------------------------------------------------------------


def _wing_layout_params(
    *,
    wings: int = 1,
    block_size: int = 1,
    wing_mirror: bool = False,
    wing_reverse: bool = False,
    wing_direction: str = WING_DIRECTION_LOW_TO_HIGH,
) -> tuple[int, int, bool, bool, str]:
    return (
        max(1, wings),
        max(1, block_size),
        bool(wing_mirror),
        bool(wing_reverse),
        normalize_wing_direction(wing_direction),
    )


def remap_slides(
    slides: Sequence[Any],
    n_fixtures: int,
    *,
    wings: int = 1,
    block_size: int = 1,
    wing_mirror: bool = False,
    wing_reverse: bool = False,
    wing_direction: str = WING_DIRECTION_LOW_TO_HIGH,
    factory: Callable[[Any, list[list[bool | int]]], Any] | None = None,
) -> list[Any]:
    """Remap virtual sequence units onto `n_fixtures` columns across wings/blocks."""
    w, bs, mirror, rev, wdir = _wing_layout_params(
        wings=wings,
        block_size=block_size,
        wing_mirror=wing_mirror,
        wing_reverse=wing_reverse,
        wing_direction=wing_direction,
    )
    if n_fixtures <= 0 or (w <= 1 and bs <= 1 and not mirror and not rev and wdir == WING_DIRECTION_LOW_TO_HIGH):
        return list(slides)

    units = build_wing_block_units(
        list(range(n_fixtures)),
        wings=w,
        block_size=bs,
        direction=wdir,
        mirror=mirror,
        reverse=rev,
    )
    if not units:
        return list(slides)

    remapped: list[Any] = []
    for slide in slides:
        rows = getattr(slide, "rows", 1)
        cols_in = max(1, getattr(slide, "cols", len(units)))
        src_states = getattr(slide, "states", ())
        use_gray = bool(getattr(slide, "grayscale", False)) or has_grayscale(src_states)
        new_states: list[list[bool | int]] = []
        for r in range(rows):
            src_row = src_states[r] if r < len(src_states) else ()
            dst_row: list[bool | int] = [0 if use_gray else False] * n_fixtures
            for u_idx, members in enumerate(units):
                src_col = u_idx % cols_in
                raw = src_row[src_col] if src_col < len(src_row) else 0
                val = normalize_state_value(raw, grayscale=use_gray)
                for fx_idx in members:
                    if 0 <= fx_idx < n_fixtures:
                        dst_row[fx_idx] = val
            new_states.append(dst_row)
        if factory is not None:
            remapped.append(factory(slide, new_states))
        else:
            remapped.append(new_states)
    return remapped


__all__ = [
    "EASE_FUNCS_V",
    "GAMMA_MAX",
    "GAMMA_MIN",
    "GRAY_LEVELS",
    "GRAY_MAX",
    "OUTPUT_SHAPE_DEFAULTS",
    "ZONE_MAX",
    "ZONE_MIN",
    "OutputShapeParams",
    "OutputShaper",
    "apply_zone_gamma_values",
    "apply_zone_gamma_weights",
    "build_gamma_lut",
    "build_zone_luts",
    "curve_value",
    "has_grayscale",
    "normalize_output_shape_dict",
    "normalize_state_value",
    "normalize_states",
    "normalize_zone_gamma_dict",
    "remap_slides",
    "sample_gray_to_fixtures",
    "state_level",
    "zone_assignment",
]
