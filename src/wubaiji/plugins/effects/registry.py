"""Effect registry, core data models, waveforms, and built-in patterns (zero Qt, zero singleton)."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

from wubaiji.domain.effects import EffectPresetMeta
from wubaiji.domain.fixtures import FixtureInstance
from wubaiji.ports.registries import EffectEvalContext, IEffectPlugin, IFixtureProfileProvider


def _det_rand(x: float) -> float:
    """Deterministic pseudo-random [0, 1) via splitmix64 avalanche."""
    k = round(float(x) * 100000.0) & 0xFFFFFFFFFFFFFFFF
    k = (k ^ (k >> 30)) * 0xBF58476D1CE4E5B9 & 0xFFFFFFFFFFFFFFFF
    k = (k ^ (k >> 27)) * 0x94D049BB133111EB & 0xFFFFFFFFFFFFFFFF
    k = (k ^ (k >> 31)) & 0xFFFFFFFFFFFFFFFF
    return (k & 0xFFFFFFFF) / 4294967296.0


def _smoothstep_interp(a: float, b: float, u: float) -> float:
    u_clamped = max(0.0, min(1.0, float(u)))
    s = u_clamped * u_clamped * (3.0 - 2.0 * u_clamped)
    return float(a) + (float(b) - float(a)) * s


import math  # noqa: E402

WAVE_FUNCS: Final[dict[str, Callable[[float], float]]] = {
    "Sine": lambda t: (math.sin(t * 2 * math.pi) + 1.0) / 2.0,
    "Square": lambda t: 1.0 if (t % 1.0) < 0.5 else 0.0,
    "Sawtooth": lambda t: t % 1.0,
    "Triangle": lambda t: 1.0 - abs(2.0 * (t % 1.0) - 1.0),
    "Random": _det_rand,
    "Cosine": lambda t: (math.cos(t * 2 * math.pi) + 1.0) / 2.0,
    "Bounce": lambda t: abs(math.sin(t * math.pi)),
    "Expo": lambda t: (math.exp(t % 1.0) - 1.0) / (math.e - 1.0),
    "Shark Tooth": lambda t: (1.0 - math.exp(-5.0 * (t % 1.0))) / (1.0 - math.exp(-5.0)),
    "S&H": lambda t: _det_rand(math.floor(t)),
    "Wander": lambda t: _smoothstep_interp(_det_rand(math.floor(t)), _det_rand(math.floor(t) + 1.0), t % 1.0),
}

CH_TYPES: Final[list[str]] = [
    "dimmer",
    "R",
    "G",
    "B",
    "W",
    "motor_x",
    "motor_y",
    "motor_z",
    "valve",
    "pump",
]

CATEGORY_ORDER: Final[tuple[str, ...]] = (
    "通用/波形",
    "通用/跑灯",
    "通用/渐变",
    "通用/随机",
    "通用/变速",
    "通用/级联",
    "通用/编排",
    "通用/高级",
    "通用/音频",
    "灯光/颜色",
    "灯光/明暗",
    "灯光/跑灯",
    "电机/编组",
    "电机/序列",
    "电机/单体",
    "水景/泵",
    "水景/阀",
    "水景/编程秀",
    "音频反应",
    "自定义/我的效果",
)


@dataclass
class PatternDef:
    """Custom 2D binary matrix pattern (`rows x cols`)."""

    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    name: str = "Pattern"
    rows: int = 4
    cols: int = 4
    cells: list[list[int]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.cells:
            self.cells = [[0] * self.cols for _ in range(self.rows)]

    def get(self, row: int, col: int) -> int:
        if 0 <= row < self.rows and 0 <= col < self.cols:
            return int(self.cells[row][col])
        return 0

    def set(self, row: int, col: int, val: int) -> None:
        if 0 <= row < self.rows and 0 <= col < self.cols:
            self.cells[row][col] = int(val)

    def as_flat_mask(self, n_fixtures: int) -> list[float]:
        flat = [cell for row in self.cells for cell in row]
        if not flat:
            return [0.0] * n_fixtures
        return [float(flat[i % len(flat)]) for i in range(n_fixtures)]

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "rows": self.rows, "cols": self.cols, "cells": self.cells}

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> PatternDef:
        rows = int(raw.get("rows", 4) or 4)
        cols = int(raw.get("cols", 4) or 4)
        cells = raw.get("cells") or [[0] * cols for _ in range(rows)]
        return cls(
            id=str(raw.get("id") or uuid.uuid4()),
            name=str(raw.get("name", "Pattern")),
            rows=rows,
            cols=cols,
            cells=[[int(c) for c in row] for row in cells],
        )


def _make_builtin_patterns() -> dict[str, PatternDef]:
    specs: dict[str, list[list[int]]] = {
        "全亮": [[1, 1, 1, 1]] * 4,
        "棋盘格": [[1, 0, 1, 0], [0, 1, 0, 1], [1, 0, 1, 0], [0, 1, 0, 1]],
        "对角线↘": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]],
        "对角线↗": [[0, 0, 0, 1], [0, 0, 1, 0], [0, 1, 0, 0], [1, 0, 0, 0]],
        "十字": [[0, 1, 1, 0], [1, 1, 1, 1], [1, 1, 1, 1], [0, 1, 1, 0]],
        "X形": [[1, 0, 0, 1], [0, 1, 1, 0], [0, 1, 1, 0], [1, 0, 0, 1]],
        "边框": [[1, 1, 1, 1], [1, 0, 0, 1], [1, 0, 0, 1], [1, 1, 1, 1]],
        "中心点": [[0, 0, 0, 0], [0, 1, 1, 0], [0, 1, 1, 0], [0, 0, 0, 0]],
        "水平条纹": [[1, 1, 1, 1], [0, 0, 0, 0], [1, 1, 1, 1], [0, 0, 0, 0]],
        "垂直条纹": [[1, 0, 1, 0], [1, 0, 1, 0], [1, 0, 1, 0], [1, 0, 1, 0]],
        "三角形↑": [[0, 0, 0, 0], [0, 1, 1, 0], [1, 1, 1, 1], [0, 0, 0, 0]],
        "Z形": [[1, 1, 0, 0], [0, 1, 0, 0], [0, 1, 0, 0], [0, 0, 1, 1]],
        "随机稀疏": [[1, 0, 0, 1], [0, 0, 1, 0], [0, 1, 0, 0], [1, 0, 0, 1]],
        "密集3/4": [[1, 1, 1, 0], [1, 1, 0, 1], [1, 0, 1, 1], [0, 1, 1, 1]],
        "第1行": [[1, 1, 1, 1], [0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0]],
        "第2行": [[0, 0, 0, 0], [1, 1, 1, 1], [0, 0, 0, 0], [0, 0, 0, 0]],
        "第3行": [[0, 0, 0, 0], [0, 0, 0, 0], [1, 1, 1, 1], [0, 0, 0, 0]],
        "第4行": [[0, 0, 0, 0], [0, 0, 0, 0], [0, 0, 0, 0], [1, 1, 1, 1]],
    }
    return {
        f"builtin_{name}": PatternDef(id=f"builtin_{name}", name=name, rows=4, cols=4, cells=cells)
        for name, cells in specs.items()
    }


BUILTIN_PATTERNS: Final[dict[str, PatternDef]] = _make_builtin_patterns()


@dataclass
class ParamSpec:
    """Single effect parameter descriptor."""

    key: str
    label: str
    type: str  # "float" | "int" | "bool" | "choice" | "pattern"
    default: Any
    min_val: float = 0.0
    max_val: float = 1.0
    step: float = 0.01
    choices: list[str] = field(default_factory=list)
    unit: str = ""
    tooltip: str = ""

    def to_meta_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "type": self.type,
            "default": self.default,
            "min_val": float(self.min_val),
            "max_val": float(self.max_val),
            "step": float(self.step),
        }
        if self.choices:
            out["choices"] = list(self.choices)
        if self.unit:
            out["unit"] = self.unit
        if self.tooltip:
            out["tooltip"] = self.tooltip
        return out


def normalize_effect_category(category: str) -> str:
    """Normalize legacy or UI category strings into a canonical category name."""
    raw = str(category or "").strip()
    return raw if raw else "通用/渐变"


@dataclass
class EffectPreset:
    """Legacy-compatible effect preset metadata descriptor."""

    id: str
    name: str
    category: str
    description: str
    target_channels: list[str]
    params: list[ParamSpec]
    icon: str = "⚡"
    tags: list[str] = field(default_factory=list)
    is_custom: bool = False

    def default_params(self) -> dict[str, Any]:
        return {p.key: p.default for p in self.params}

    def to_meta(self, *, kind: str = "builtin") -> EffectPresetMeta:
        return EffectPresetMeta(
            preset_id=self.id,
            name=self.name,
            category=self.category,
            description=self.description,
            kind=kind,
            channels=tuple(self.target_channels),
            params=tuple(p.to_meta_dict() for p in self.params),
            tags=tuple(self.tags),
        )


@dataclass
class EffectFrame:
    """Single evaluated frame: `values[fixture_idx][channel_code] = 0..255`."""

    values: list[dict[str, int]] = field(default_factory=list)
    t: float = 0.0


class EffectRegistry:
    """Instance-owned IEffectRegistry aggregating effect plugins and fixture profile providers."""

    def __init__(self) -> None:
        self._effect_plugins: dict[str, IEffectPlugin] = {}
        self._presets: dict[str, EffectPresetMeta] = {}
        self._preset_owner: dict[str, IEffectPlugin] = {}
        self._fixture_providers: dict[str, IFixtureProfileProvider] = {}
        self._profiles: dict[str, Any] = {}

    def register_effect_plugin(self, plugin: IEffectPlugin) -> None:
        self._effect_plugins[plugin.plugin_id] = plugin
        for meta in plugin.list_presets():
            self._presets[meta.preset_id] = meta
            self._preset_owner[meta.preset_id] = plugin

    def register_fixture_provider(self, provider: IFixtureProfileProvider) -> None:
        self._fixture_providers[provider.provider_id] = provider
        for prof in provider.list_profiles():
            self._profiles[prof.id] = prof

    def get_preset(self, preset_id: str) -> EffectPresetMeta | None:
        return self._presets.get(preset_id)

    def get_plugin_for_preset(self, preset_id: str) -> IEffectPlugin | None:
        return self._preset_owner.get(preset_id)

    def list_plugins(self) -> tuple[IEffectPlugin, ...]:
        return tuple(self._effect_plugins.values())

    def search_presets(
        self,
        query: str = "",
        *,
        kind: str | None = None,
        category: str | None = None,
        tag: str | None = None,
    ) -> tuple[EffectPresetMeta, ...]:
        q = query.strip().lower()
        out: list[EffectPresetMeta] = []
        for meta in self._presets.values():
            if kind is not None and meta.kind != kind:
                continue
            if category is not None and meta.category != category:
                continue
            if tag is not None and tag not in meta.tags:
                continue
            if q and (
                q not in meta.preset_id.lower()
                and q not in meta.name.lower()
                and q not in meta.description.lower()
                and q not in meta.category.lower()
            ):
                continue
            out.append(meta)
        return tuple(sorted(out, key=lambda m: m.preset_id))

    def evaluate_preset(
        self,
        preset_id: str,
        ctx: EffectEvalContext,
        fixtures: Sequence[FixtureInstance],
    ) -> Mapping[str, Mapping[str, int]]:
        plugin = self._preset_owner.get(preset_id)
        if plugin is None:
            raise KeyError(f"Unknown effect preset: {preset_id!r}")
        return plugin.evaluate(preset_id, ctx, fixtures)

    def get_fixture_profile(self, profile_id: str) -> Any:
        return self._profiles.get(profile_id)

    def list_fixture_profiles(self) -> tuple[Any, ...]:
        return tuple(self._profiles.values())

    def categories(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for meta in self._presets.values():
            counts[meta.category] = counts.get(meta.category, 0) + 1
        return counts


def load_effect_plugins_into_registry(registry: EffectRegistry, plugins: Iterable[IEffectPlugin]) -> None:
    """Register an iterable of IEffectPlugin objects into `registry`."""
    for plugin in plugins:
        registry.register_effect_plugin(plugin)


__all__ = [
    "BUILTIN_PATTERNS",
    "CATEGORY_ORDER",
    "CH_TYPES",
    "WAVE_FUNCS",
    "EffectFrame",
    "EffectPreset",
    "EffectRegistry",
    "ParamSpec",
    "PatternDef",
    "load_effect_plugins_into_registry",
    "normalize_effect_category",
]
