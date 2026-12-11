"""Headless SelfMapEngine with all 12 builtin selfmap presets (zero Qt, zero singleton, AST-safe).

Uses `compile_strict_expression` / `eval_strict_expression` for custom expressions.
"""

from __future__ import annotations

import math
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

import numpy as np

from wubaiji.plugins.effects.ast_evaluator import (
    StrictExpressionError,
    compile_strict_expression,
    eval_strict_expression,
)
from wubaiji.plugins.engines.track_linker import LinkParamSpec

SelfMapParamSpec = LinkParamSpec


SelfMapEvalFn = Callable[[np.ndarray, np.ndarray, Mapping[str, Any]], np.ndarray]


@dataclass(frozen=True, slots=True)
class SelfMapPresetSpec:
    """Descriptor and pure vectorized evaluator for a SelfMap preset."""

    id: str
    name: str
    category: str
    desc: str
    params_def: tuple[SelfMapParamSpec, ...]
    evaluator: SelfMapEvalFn

    def default_params(self) -> dict[str, Any]:
        return {p.key: p.default for p in self.params_def}


def _sp(
    key: str,
    label: str,
    minimum: float,
    maximum: float,
    default: Any,
    scale: float = 1.0,
    unit: str = "",
) -> SelfMapParamSpec:
    return SelfMapParamSpec(
        key=key,
        label=label,
        minimum=float(minimum),
        maximum=float(maximum),
        default=default,
        scale=float(scale),
        unit=unit,
    )


def _sm_joystick_mapping(values: np.ndarray, indices: np.ndarray, params: Mapping[str, Any]) -> np.ndarray:
    n = values.size
    if n <= 0:
        return values.copy()
    mode = str(params.get("mapping_mode", "normal") or "normal")
    slot = float(params.get("slot_value", params.get("value", 128.0)))
    strength = float(np.clip(slot / 255.0, 0.0, 1.0))
    center = float(params.get("center", 127.5))
    delta = values.astype(np.float64) - center
    deadband = float(params.get("deadband", 1.0))
    delta[np.abs(delta) <= deadband] = 0.0
    rel = np.zeros(n, dtype=np.float64) if n <= 1 else np.linspace(-1.0, 1.0, n)
    gains = np.ones(n, dtype=np.float64)
    signs = np.ones(n, dtype=np.float64)
    if mode == "invert":
        signs *= -1.0
    elif mode == "fan":
        gains = 1.0 + rel * strength
    elif mode == "cross":
        signs = np.where((indices.astype(np.int64) % 2) == 0, 1.0, -1.0)
        gains = 1.0 + np.abs(rel) * strength * 0.5
    elif mode == "mirror":
        signs = np.where(rel < 0.0, -1.0, 1.0)
        gains = 1.0 + np.abs(rel) * strength * 0.5
    return np.clip(center + delta * signs * gains, 0.0, 255.0)


def _sm_invert(values: np.ndarray, _indices: np.ndarray, _params: Mapping[str, Any]) -> np.ndarray:
    return np.clip(255.0 - values, 0.0, 255.0)


def _sm_fan_spread(values: np.ndarray, _indices: np.ndarray, params: Mapping[str, Any]) -> np.ndarray:
    n = values.size
    if n == 0:
        return values.copy()
    center = float(params.get("center_value", 128.0))
    spread = float(params.get("spread", 128.0))
    if n == 1:
        return np.full(1, max(0.0, min(255.0, center)), dtype=np.float64)
    offsets = np.linspace(-0.5 * spread, 0.5 * spread, n)
    return np.clip(center + offsets, 0.0, 255.0)


def _sm_set_value(values: np.ndarray, _indices: np.ndarray, params: Mapping[str, Any]) -> np.ndarray:
    val = max(0.0, min(255.0, float(params.get("value", 128.0))))
    return np.full(values.size, val, dtype=np.float64)


def _sm_scale_offset(values: np.ndarray, _indices: np.ndarray, params: Mapping[str, Any]) -> np.ndarray:
    scale = float(params.get("scale", 100.0)) * 0.01
    offset = float(params.get("offset", 0.0))
    return np.clip(values * scale + offset, 0.0, 255.0)


def _sm_sine_modulate(values: np.ndarray, indices: np.ndarray, params: Mapping[str, Any]) -> np.ndarray:
    n = values.size
    if n == 0:
        return values.copy()
    freq = float(params.get("freq", 100.0)) * 0.01
    depth = float(params.get("depth", 64.0))
    spread_deg = float(params.get("phase_spread", 360.0))
    t = float(params.get("_time", 0.0))
    rel = indices / float(max(1, n - 1)) if n > 1 else np.zeros(n, dtype=np.float64)
    phase = math.tau * freq * t + np.radians(spread_deg) * rel
    return np.clip(values + depth * np.sin(phase), 0.0, 255.0)


def _sm_gradient(values: np.ndarray, _indices: np.ndarray, params: Mapping[str, Any]) -> np.ndarray:
    n = values.size
    if n == 0:
        return values.copy()
    start_v = float(params.get("start_value", 0.0))
    end_v = float(params.get("end_value", 255.0))
    if n == 1:
        return np.full(1, max(0.0, min(255.0, 0.5 * (start_v + end_v))), dtype=np.float64)
    return np.clip(np.linspace(start_v, end_v, n), 0.0, 255.0)


def _sm_random_scatter(values: np.ndarray, _indices: np.ndarray, params: Mapping[str, Any]) -> np.ndarray:
    lo = float(params.get("lo", 0.0))
    hi = float(params.get("hi", 255.0))
    if lo > hi:
        lo, hi = hi, lo
    seed = round(float(params.get("_seed", 42)))
    rng = np.random.default_rng(seed)
    return np.clip(rng.uniform(lo, hi, values.size), 0.0, 255.0)


def _sm_clamp_range(values: np.ndarray, _indices: np.ndarray, params: Mapping[str, Any]) -> np.ndarray:
    lo = float(params.get("lo", 0.0))
    hi = float(params.get("hi", 255.0))
    if lo > hi:
        lo, hi = hi, lo
    return np.clip(values, max(0.0, lo), min(255.0, hi))


def _sm_custom_function(values: np.ndarray, indices: np.ndarray, params: Mapping[str, Any]) -> np.ndarray:
    expr = str(params.get("expression", "v") or "v")
    n = values.size
    t = float(params.get("_time", 0.0))
    env: dict[str, Any] = {
        "v": values.astype(np.float64, copy=True),
        "i": indices.astype(np.float64, copy=True),
        "n": float(n),
        "t": t,
    }
    try:
        compiled = compile_strict_expression(expr, frozenset(env))
        result = eval_strict_expression(compiled, env)
        arr = np.asarray(result, dtype=np.float64)
    except (StrictExpressionError, ArithmeticError, TypeError, ValueError):
        return values.copy()
    if arr.ndim == 0:
        scalar = float(arr)
        if not math.isfinite(scalar):
            return values.copy()
        arr = np.full(n, scalar, dtype=np.float64)
    if arr.ndim != 1 or arr.shape[0] != n or not bool(np.all(np.isfinite(arr))):
        return values.copy()
    return np.clip(arr, 0.0, 255.0)


def _sm_phase_offset(values: np.ndarray, _indices: np.ndarray, params: Mapping[str, Any]) -> np.ndarray:
    n = values.size
    if n <= 1:
        return values.copy()
    total_offset = float(params.get("total_offset", 128.0))
    return np.clip(values + np.linspace(0.0, total_offset, n), 0.0, 255.0)


def _sm_mirror(values: np.ndarray, _indices: np.ndarray, params: Mapping[str, Any]) -> np.ndarray:
    n = values.size
    if n <= 1:
        return values.copy()
    center = float(params.get("center_value", 128.0))
    spread = float(params.get("spread", 128.0))
    half = max(1, n // 2)
    out = np.zeros(n, dtype=np.float64)
    for idx in range(n):
        pos = min(idx, n - 1 - idx) / float(half)
        out[idx] = center + (pos * spread - 0.5 * spread)
    return np.clip(out, 0.0, 255.0)


BUILTIN_SELFMAP_PRESETS: Final[tuple[SelfMapPresetSpec, ...]] = (
    SelfMapPresetSpec(
        "selfmap_joystick_map",
        "摇杆映射关系",
        "实时映射",
        "保存摇杆到设备的方向、相位和倍率关系。",
        (_sp("slot_value", "数值槽", 0, 255, 128),),
        _sm_joystick_mapping,
    ),
    SelfMapPresetSpec(
        "selfmap_invert", "反转（255 - 原值）", "基础变换", "将选中通道的值反转：output = 255 - input", (), _sm_invert
    ),
    SelfMapPresetSpec(
        "selfmap_fan_spread",
        "扇形展开（Fan）",
        "空间分配",
        "按设备顺序线性展开，中心值固定，两端对称展开。",
        (_sp("center_value", "中心值", 0, 255, 128), _sp("spread", "展开范围", 0, 510, 128)),
        _sm_fan_spread,
    ),
    SelfMapPresetSpec(
        "selfmap_set_value",
        "定值赋值",
        "基础变换",
        "将选中通道统一设为指定值",
        (_sp("value", "目标值", 0, 255, 128),),
        _sm_set_value,
    ),
    SelfMapPresetSpec(
        "selfmap_scale_offset",
        "缩放+偏移",
        "基础变换",
        "线性变换：output = input × scale + offset",
        (_sp("scale", "缩放系数", -500, 500, 100, 0.01), _sp("offset", "偏移量", -255, 255, 0)),
        _sm_scale_offset,
    ),
    SelfMapPresetSpec(
        "selfmap_sine_modulate",
        "正弦调制",
        "动态效果",
        "在原值基础上叠加正弦波，设备间可设相位展开",
        (
            _sp("freq", "频率", 1, 1000, 100, 0.01, "Hz"),
            _sp("depth", "振幅", 0, 255, 64),
            _sp("phase_spread", "相位展开", 0, 720, 360, 1.0, "°"),
        ),
        _sm_sine_modulate,
    ),
    SelfMapPresetSpec(
        "selfmap_gradient",
        "渐变分配",
        "空间分配",
        "按设备顺序从起始值线性渐变到结束值",
        (_sp("start_value", "起始值", 0, 255, 0), _sp("end_value", "结束值", 0, 255, 255)),
        _sm_gradient,
    ),
    SelfMapPresetSpec(
        "selfmap_random_scatter",
        "随机散布",
        "空间分配",
        "在指定范围内为每台设备随机分配值",
        (_sp("lo", "下限", 0, 255, 0), _sp("hi", "上限", 0, 255, 255)),
        _sm_random_scatter,
    ),
    SelfMapPresetSpec(
        "selfmap_clamp",
        "限幅",
        "基础变换",
        "将值限制在指定范围内",
        (_sp("lo", "下限", 0, 255, 0), _sp("hi", "上限", 0, 255, 255)),
        _sm_clamp_range,
    ),
    SelfMapPresetSpec(
        "selfmap_custom_function",
        "自定义函数",
        "高级",
        "输入安全表达式（v=值数组, i=索引, n=设备数, t=时间）",
        (_sp("expression", "表达式", 0, 0, "v"),),
        _sm_custom_function,
    ),
    SelfMapPresetSpec(
        "selfmap_phase_offset",
        "相位偏移",
        "空间分配",
        "给每台设备添加基于索引的固定偏移量",
        (_sp("total_offset", "总偏移量", -510, 510, 128),),
        _sm_phase_offset,
    ),
    SelfMapPresetSpec(
        "selfmap_mirror",
        "镜像对称",
        "空间分配",
        "从中间向两侧对称分配值",
        (_sp("center_value", "中心值", 0, 255, 128), _sp("spread", "展开范围", 0, 510, 128)),
        _sm_mirror,
    ),
)

SELFMAP_PRESET_REGISTRY: dict[str, SelfMapPresetSpec] = {p.id: p for p in BUILTIN_SELFMAP_PRESETS}
SELFMAP_PRESETS: Final[tuple[SelfMapPresetSpec, ...]] = BUILTIN_SELFMAP_PRESETS
SELFMAP_PRESET_BY_ID: Final[dict[str, SelfMapPresetSpec]] = SELFMAP_PRESET_REGISTRY


@dataclass
class SelfMapRule:
    """Headless per-channel intra-fixture distribution / modulation rule."""

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    name: str = "自映射"
    enabled: bool = True
    fixture_ids: list[str] = field(default_factory=list)
    ch_type: str = "dimmer"
    preset_id: str = "selfmap_fan_spread"
    params: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "enabled": bool(self.enabled),
            "fixture_ids": list(self.fixture_ids),
            "ch_type": self.ch_type,
            "preset_id": self.preset_id,
            "params": dict(self.params),
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> SelfMapRule:
        return cls(
            id=str(raw.get("id") or uuid.uuid4().hex[:8]),
            name=str(raw.get("name") or "自映射"),
            enabled=bool(raw.get("enabled", True)),
            fixture_ids=[str(f) for f in (raw.get("fixture_ids") or ())],
            ch_type=str(raw.get("ch_type") or "dimmer"),
            preset_id=str(raw.get("preset_id") or "selfmap_fan_spread"),
            params=dict(raw.get("params") or {}),
        )


@dataclass
class GeneralizedCue:
    """Named snapshot of SelfMap rules that can be recalled across fixture selections."""

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    name: str = "Cue"
    description: str = ""
    rules: list[SelfMapRule] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "rules": [r.to_dict() for r in self.rules],
        }

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> GeneralizedCue:
        return cls(
            id=str(raw.get("id") or uuid.uuid4().hex[:8]),
            name=str(raw.get("name") or "Cue"),
            description=str(raw.get("description") or ""),
            rules=[SelfMapRule.from_dict(r) for r in (raw.get("rules") or ()) if isinstance(r, Mapping)],
        )


class SelfMapEngine:
    """Zero-Qt, zero-singleton intra-channel mapping engine across all 12 presets."""

    def __init__(self, *, presets: Mapping[str, SelfMapPresetSpec] | None = None) -> None:
        self._presets: dict[str, SelfMapPresetSpec] = dict(SELFMAP_PRESET_REGISTRY)
        if presets is not None:
            self._presets.update(presets)
        self._rules: list[SelfMapRule] = []
        self._cues: list[GeneralizedCue] = []
        self._enabled: bool = True

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)

    def get_preset(self, preset_id: str) -> SelfMapPresetSpec | None:
        return self._presets.get(preset_id)

    def list_presets(self) -> tuple[SelfMapPresetSpec, ...]:
        return tuple(self._presets.values())

    def add_rule(self, rule: SelfMapRule) -> None:
        self._rules.append(rule)

    def remove_rule(self, rule_id: str) -> bool:
        before = len(self._rules)
        self._rules = [r for r in self._rules if r.id != rule_id]
        return len(self._rules) < before

    def update_rule(self, rule: SelfMapRule) -> bool:
        for i, existing in enumerate(self._rules):
            if existing.id == rule.id:
                self._rules[i] = rule
                return True
        return False

    def get_rules(self) -> list[SelfMapRule]:
        return list(self._rules)

    def clear_rules(self) -> None:
        self._rules.clear()

    def save_as_cue(self, name: str = "", description: str = "") -> GeneralizedCue:
        cue = GeneralizedCue(
            name=name or f"Cue {len(self._cues) + 1}",
            description=description,
            rules=[SelfMapRule.from_dict(r.to_dict()) for r in self._rules],
        )
        self._cues.append(cue)
        return cue

    def load_cue(self, cue: GeneralizedCue) -> None:
        self._rules = [SelfMapRule.from_dict(r.to_dict()) for r in cue.rules]

    def get_cue_library(self) -> list[GeneralizedCue]:
        return list(self._cues)

    def add_cue_to_library(self, cue: GeneralizedCue) -> None:
        self._cues.append(cue)

    def remove_cue_from_library(self, cue_id: str) -> bool:
        before = len(self._cues)
        self._cues = [c for c in self._cues if c.id != cue_id]
        return len(self._cues) < before

    def evaluate_values(
        self,
        preset_id: str,
        values: Sequence[float],
        params: Mapping[str, Any] | None = None,
        *,
        t: float = 0.0,
    ) -> list[float]:
        spec = self._presets.get(preset_id)
        if spec is None:
            raise KeyError(f"Unknown SelfMap preset: {preset_id!r}")
        arr = np.asarray(values, dtype=np.float64)
        idx = np.arange(arr.size, dtype=np.float64)
        merged = {**spec.default_params(), **(dict(params) if params else {}), "_time": float(t)}
        out = spec.evaluator(arr, idx, merged)
        return [float(v) for v in np.clip(out, 0.0, 255.0).tolist()]

    def process_tick(
        self,
        snapshot: Mapping[str, Mapping[str, int | float]],
        *,
        t: float = 0.0,
    ) -> dict[str, dict[str, int]]:
        if not self._enabled:
            return {}
        writes: dict[str, dict[str, int]] = {}
        for rule in self._rules:
            if not rule.enabled:
                continue
            spec = self._presets.get(rule.preset_id)
            if spec is None:
                continue
            fids = rule.fixture_ids or list(snapshot.keys())
            if not fids:
                continue
            cur_vals = [float(snapshot.get(fid, {}).get(rule.ch_type, 0.0)) for fid in fids]
            mapped = self.evaluate_values(rule.preset_id, cur_vals, rule.params, t=t)
            for fid, val in zip(fids, mapped, strict=True):
                writes.setdefault(fid, {})[rule.ch_type] = max(0, min(255, round(val)))
        return writes

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": bool(self._enabled),
            "rules": [r.to_dict() for r in self._rules],
            "cues": [c.to_dict() for c in self._cues],
        }

    def from_dict(self, raw: Mapping[str, Any]) -> None:
        self._enabled = bool(raw.get("enabled", True))
        self._rules = [SelfMapRule.from_dict(r) for r in (raw.get("rules") or ()) if isinstance(r, Mapping)]
        self._cues = [GeneralizedCue.from_dict(c) for c in (raw.get("cues") or ()) if isinstance(c, Mapping)]


__all__: Final[list[str]] = [
    "BUILTIN_SELFMAP_PRESETS",
    "SELFMAP_PRESETS",
    "SELFMAP_PRESET_BY_ID",
    "SELFMAP_PRESET_REGISTRY",
    "GeneralizedCue",
    "SelfMapEngine",
    "SelfMapEvalFn",
    "SelfMapParamSpec",
    "SelfMapPresetSpec",
    "SelfMapRule",
]
