"""Bounded ClipPostProgram & Modifier Studio signal chain evaluation helpers."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final, cast

import msgspec
import numpy as np

from wubaiji.domain.effects import ClipPostProgram

_SIGNAL_BANDS: Final[tuple[str, str, str]] = ("low", "mid", "high")
_CLIP_POST_EXTRA_CONTEXT: Final[tuple[str, ...]] = (
    "x",
    "y",
    "z",
    "low",
    "mid",
    "high",
    "onset",
    "bpm",
    "beat_phase",
)
_CLIP_POST_BUILTIN_CONTEXT: Final[frozenset[str]] = frozenset(
    {"t", "duration", "n", "i", "u", *_CLIP_POST_EXTRA_CONTEXT}
)
_CANONICAL_SIGNAL_STEPS: Final[frozenset[str]] = frozenset(
    {
        "clip_smooth",
        "clip_pump_precharge",
        "clip_motor_force",
        "audio_envelope",
        "audio_band_split",
        "linker_map",
        "modular_curve",
        "signal_invert",
        "signal_gain",
        "signal_limit",
        "signal_quantize",
        "wire_gain",
    }
)
_NON_MIX_SIGNAL_STEPS: Final[frozenset[str]] = frozenset(
    {
        "clip_pump_precharge",
        "clip_motor_force",
        "modular_curve",
        "signal_gain",
        "signal_limit",
        "wire_gain",
    }
)
_FIXED_WET_STEPS: Final[frozenset[str]] = frozenset({"wire_gain", "clip_pump_precharge", "modular_curve"})


def _read_signal_num(
    params: Mapping[str, Any],
    key: str,
    lo: float,
    hi: float,
    default: float,
    *,
    integer: bool = False,
    required: bool = False,
) -> float:
    if key not in params:
        if required:
            raise ValueError(f"signal param '{key}' is required")
        return default
    raw = params[key]
    if isinstance(raw, bool) or not isinstance(raw, (int, float, np.integer, np.floating)):
        raise ValueError(f"signal param '{key}' must be numeric")
    val = float(raw)
    if not math.isfinite(val) or val < lo or val > hi:
        raise ValueError(f"signal param '{key}' out of range [{lo}, {hi}]")
    if integer and not val.is_integer():
        raise ValueError(f"signal param '{key}' must be an integer")
    return val


def _signal_ctx_array(env: Mapping[str, Any] | None, key: str, shape: tuple[int, ...]) -> np.ndarray:
    raw = env.get(key, 0.0) if env is not None else 0.0
    arr = np.asarray(raw, dtype=np.float64)
    if arr.shape == ():
        val = float(arr)
        if not math.isfinite(val):
            raise ValueError(f"signal context '{key}' must be finite")
        return np.full(shape, val, dtype=np.float64)
    if arr.shape != shape or not bool(np.all(np.isfinite(arr))):
        raise ValueError(f"signal context '{key}' shape/finite mismatch")
    return arr


def _step_gain_and_curve(
    norm: np.ndarray,
    kind: str,
    params: Mapping[str, Any],
) -> np.ndarray | None:
    if kind == "wire_gain":
        return norm * _read_signal_num(params, "gain", 0.0, 2.0, 1.0, required=True)
    if kind in {"signal_gain", "clip_motor_force"}:
        gain = _read_signal_num(params, "gain", 0.1, 2.0, 1.0)
        offset = _read_signal_num(params, "offset", -1.0, 1.0, 0.0)
        return norm * gain + offset
    if kind == "clip_smooth":
        return norm * norm * (3.0 - 2.0 * norm)
    if kind == "clip_pump_precharge":
        _read_signal_num(params, "lead_ms", 1.0, 5000.0, 200.0, integer=True)
        return norm
    if kind == "modular_curve":
        gain = _read_signal_num(params, "gain", 0.1, 2.0, 1.0)
        return np.power(norm, 1.0 / gain)
    if kind == "signal_invert":
        return 1.0 - norm
    return None


def _step_context_and_shaper(
    norm: np.ndarray,
    kind: str,
    params: Mapping[str, Any],
    env: Mapping[str, Any] | None,
    channel: str,
) -> np.ndarray | None:
    if kind == "audio_envelope":
        band = int(_read_signal_num(params, "band", 0.0, 2.0, 0.0, integer=True))
        gain = _read_signal_num(params, "gain", 0.1, 2.0, 1.0)
        return _signal_ctx_array(env, _SIGNAL_BANDS[band], norm.shape) * gain
    if kind == "audio_band_split":
        band = int(_read_signal_num(params, "band", 0.0, 2.0, 0.0, integer=True))
        thresh = _read_signal_num(params, "threshold", 0.0, 1.0, 0.5)
        return np.where(_signal_ctx_array(env, _SIGNAL_BANDS[band], norm.shape) >= thresh, norm, 0.0)
    if kind == "linker_map":
        gain = _read_signal_num(params, "gain", 0.1, 2.0, 1.0)
        return _signal_ctx_array(env, f"ref_{channel}", norm.shape) * gain / 255.0
    if kind == "signal_limit":
        lo = _read_signal_num(params, "lower", 0.0, 1.0, 0.0)
        hi = _read_signal_num(params, "upper", 0.0, 1.0, 1.0)
        if lo > hi:
            raise ValueError("signal_limit upper must be >= lower")
        return np.clip(norm, lo, hi)
    if kind == "signal_quantize":
        raw_lv = params["levels"] if "levels" in params else params.get("steps", 8)
        levels = int(_read_signal_num({"lv": raw_lv}, "lv", 2.0, 256.0, 8.0, integer=True)) - 1
        return np.rint(norm * levels) / levels
    if kind == "signal_gamma":
        gamma = _read_signal_num(params, "gamma", 0.05, 20.0, 1.0)
        return np.power(norm, gamma)
    if kind == "signal_threshold":
        thresh = _read_signal_num(params, "threshold", 0.0, 1.0, 0.5)
        return np.where(norm >= thresh, 1.0, 0.0)
    return None


def _apply_signal_step(
    arr: np.ndarray,
    kind: str,
    params: Mapping[str, Any],
    *,
    env: Mapping[str, Any] | None = None,
    channel: str = "",
) -> np.ndarray:
    """Evaluate a bounded Modifier Studio DSP step matching `signal_chain.rs` parity."""
    if not bool(np.all(np.isfinite(arr))):
        raise ValueError("signal_chain input contains non-finite values")
    norm = np.clip(arr / 255.0, 0.0, 1.0)
    mix_val = _read_signal_num(params, "mix", 0.0, 1.0, 1.0) if "mix" in params else 1.0
    wet = 1.0 if kind in _FIXED_WET_STEPS else mix_val
    if not wet:
        return arr
    mapped = _step_gain_and_curve(norm, kind, params)
    if mapped is None:
        mapped = _step_context_and_shaper(norm, kind, params, env, channel)
    if mapped is None:
        raise ValueError(f"Unsupported signal_chain step kind: {kind!r}")
    if not bool(np.all(np.isfinite(mapped))):
        raise ValueError(f"signal_chain step {kind!r} produced non-finite output")
    clipped = np.clip(mapped, 0.0, 1.0)
    blended = clipped if wet == 1.0 else norm + (clipped - norm) * wet
    return blended * 255.0


def _clip_post_chain_compatible(program: ClipPostProgram) -> bool:
    for step in program.signal_chain:
        if step.kind not in _CANONICAL_SIGNAL_STEPS:
            return False
        if "steps" in step.params:
            return False
        if step.kind == "wire_gain" and ("offset" in step.params or "mix" in step.params):
            return False
        if "mix" in step.params and step.kind in _NON_MIX_SIGNAL_STEPS:
            return False
    return True


def _coerce_post_ctx_value(raw: Any, n: int, key: str, *, for_rust: bool, scalar_only: bool = False) -> Any:
    if isinstance(raw, bool):
        raise ValueError(f"后处理上下文 {key!r} 不可为布尔值")
    arr = np.asarray(raw, dtype=np.float64)
    if arr.shape == ():
        val = float(arr)
        if not math.isfinite(val):
            raise ValueError(f"后处理上下文 {key!r} 非有限数值")
        return val
    if scalar_only or arr.ndim != 1 or arr.shape[0] != n or not bool(np.all(np.isfinite(arr))):
        raise ValueError(f"后处理上下文 {key!r} 长度或数值无效")
    if for_rust:
        return memoryview(arr if arr.flags.c_contiguous else np.ascontiguousarray(arr, dtype=np.float64))
    return arr


def _populate_native_post_fields(
    rust_ctx: dict[str, Any],
    referenced_fields: Sequence[str],
    n: int,
    channel_arrays: Mapping[str, Sequence[float]],
    ref_channel_arrays: Mapping[str, Sequence[float]] | None,
) -> bool:
    zeros: np.ndarray | None = None
    for field in referenced_fields:
        if field in _CLIP_POST_BUILTIN_CONTEXT or field.startswith("param_"):
            continue
        if field.startswith("ref_"):
            src = ref_channel_arrays.get(field[4:]) if ref_channel_arrays is not None else None
        else:
            src = channel_arrays.get(field)
        if src is None:
            if zeros is None:
                zeros = np.zeros(n, dtype=np.float64)
            rust_ctx[field] = memoryview(zeros)
            continue
        arr = np.asarray(src, dtype=np.float64)
        if arr.ndim != 1 or arr.shape[0] != n or not bool(np.all(np.isfinite(arr))):
            return False
        rust_ctx[field] = memoryview(arr if arr.flags.c_contiguous else np.ascontiguousarray(arr, dtype=np.float64))
    return True


def _try_eval_native_clip_post(
    program: ClipPostProgram,
    *,
    n: int,
    t: float,
    duration: float,
    channel_arrays: Mapping[str, Sequence[float]],
    ref_channel_arrays: Mapping[str, Sequence[float]] | None,
    context: Mapping[str, Any] | None,
    compile_native_fn: Callable[[bytes], Any | None],
) -> dict[str, list[float]] | None:
    if n <= 0 or not _clip_post_chain_compatible(program):
        return None
    try:
        payload = msgspec.json.encode(program.to_legacy_dict())
    except (TypeError, msgspec.EncodeError):
        return None
    native = compile_native_fn(payload)
    if native is None or n * int(native.work_units) > 262_144:
        return None
    idx = np.arange(n, dtype=np.float64)
    rust_ctx: dict[str, Any] = {
        "t": float(t),
        "duration": float(duration),
        "n": float(n),
        "i": memoryview(idx),
        "u": memoryview(idx / float(max(n - 1, 1))),
    }
    if context is not None:
        for key in _CLIP_POST_EXTRA_CONTEXT:
            if key in context:
                rust_ctx[key] = _coerce_post_ctx_value(context[key], n, key, for_rust=True)
    if not _populate_native_post_fields(rust_ctx, native.referenced_fields, n, channel_arrays, ref_channel_arrays):
        return None
    try:
        return cast("dict[str, list[float]]", native.evaluate_f64(n, rust_ctx))
    except ValueError:
        return None
