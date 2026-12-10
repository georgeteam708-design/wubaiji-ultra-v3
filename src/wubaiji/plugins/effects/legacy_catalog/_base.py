"""Shared base types, math helpers, and IEffectPlugin adapter for legacy effect preset families."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final

from wubaiji.domain.effects import EffectPresetMeta
from wubaiji.domain.fixtures import FixtureInstance
from wubaiji.plugins.effects.legacy_catalog._math_helpers import clamp01, clamp_u8, smooth01
from wubaiji.plugins.effects.registry import CH_TYPES, EffectFrame, EffectPreset, ParamSpec
from wubaiji.ports.registries import EffectEvalContext

LegacyComputeFn = Callable[
    [EffectFrame, float, list[tuple[int, Any]], dict[str, Any], dict[str, Any], float],
    None,
]

ALL_CH: Final[list[str]] = list(CH_TYPES)
RGB: Final[list[str]] = ["R", "G", "B"]
RGBW: Final[list[str]] = ["R", "G", "B", "W"]
MOTOR_CH: Final[list[str]] = ["motor_x", "motor_y"]


def det_rand(x: float) -> float:
    """Deterministic splitmix64 pseudo-random [0, 1)."""
    k = round(float(x) * 100000.0) & 0xFFFFFFFFFFFFFFFF
    k = (k ^ (k >> 30)) * 0xBF58476D1CE4E5B9 & 0xFFFFFFFFFFFFFFFF
    k = (k ^ (k >> 27)) * 0x94D049BB133111EB & 0xFFFFFFFFFFFFFFFF
    k = (k ^ (k >> 31)) & 0xFFFFFFFFFFFFFFFF
    return (k & 0xFFFFFFFF) / 4294967296.0


def vnoise(i: float, seed: int = 0) -> float:
    n = math.floor(i) * 374761393 + int(seed) * 668265263
    n = (n ^ (n >> 13)) * 1274126177
    n = (n ^ (n >> 16)) & 0x7FFFFFFF
    return n / 0x7FFFFFFF


def hsv_to_rgb(h: float, s: float, v: float) -> tuple[int, int, int]:
    """HSV [0..1] -> RGB uint8 tuple matching legacy `hsv_to_rgb_u8_norm`."""
    hf = float(h) % 1.0
    sf = clamp01(s)
    vf = clamp01(v)
    if sf == 0.0:
        c = int(vf * 255)
        return (c, c, c)
    i = int(hf * 6.0)
    f = hf * 6.0 - i
    p = vf * (1.0 - sf)
    q = vf * (1.0 - sf * f)
    t = vf * (1.0 - sf * (1.0 - f))
    i_mod = i % 6
    if i_mod == 0:
        r, g, b = vf, t, p
    elif i_mod == 1:
        r, g, b = q, vf, p
    elif i_mod == 2:
        r, g, b = p, vf, t
    elif i_mod == 3:
        r, g, b = p, q, vf
    elif i_mod == 4:
        r, g, b = t, p, vf
    else:
        r, g, b = vf, p, q
    return (int(r * 255), int(g * 255), int(b * 255))


def kelvin_rgb(k: float) -> tuple[int, int, int]:
    """Approximate color temperature (1000..12000 K) -> RGB tuple."""
    kf = max(1000.0, min(12000.0, float(k))) / 100.0
    if kf <= 66.0:
        r = 255.0
        g = 99.47 * math.log(kf) - 161.12 if kf > 0 else 0.0
    else:
        r = 329.7 * ((kf - 60.0) ** -0.1332)
        g = 288.12 * ((kf - 60.0) ** -0.0755)
    if kf >= 66.0:
        b = 255.0
    elif kf <= 19.0:
        b = 0.0
    else:
        b = 138.52 * math.log(kf - 10.0) - 305.04
    return (max(0, min(255, int(r))), max(0, min(255, int(g))), max(0, min(255, int(b))))


class LegacyFamilyEffectPlugin:
    """IEffectPlugin wrapping a cohesive family of legacy presets."""

    def __init__(
        self,
        plugin_id: str,
        presets: Sequence[tuple[EffectPreset, LegacyComputeFn]],
        *,
        editions: tuple[str, ...] = ("std", "lab"),
    ) -> None:
        self._plugin_id = plugin_id
        self._editions = editions
        self._presets: dict[str, EffectPreset] = {}
        self._fns: dict[str, LegacyComputeFn] = {}
        self._metas: list[EffectPresetMeta] = []
        for preset, fn in presets:
            self._presets[preset.id] = preset
            self._fns[preset.id] = fn
            self._metas.append(preset.to_meta(kind="builtin"))

    @property
    def plugin_id(self) -> str:
        return self._plugin_id

    @property
    def editions(self) -> tuple[str, ...]:
        return self._editions

    def list_presets(self) -> tuple[EffectPresetMeta, ...]:
        return tuple(self._metas)

    def preset_ids(self) -> tuple[str, ...]:
        return tuple(self._presets.keys())

    def get_preset_definition(self, preset_id: str) -> EffectPreset | None:
        return self._presets.get(preset_id)

    def get_legacy_preset(self, preset_id: str) -> EffectPreset | None:
        return self._presets.get(preset_id)

    def get_compute_fn(self, preset_id: str) -> LegacyComputeFn | None:
        return self._fns.get(preset_id)

    def evaluate(
        self,
        preset_id: str,
        ctx: EffectEvalContext,
        fixtures: Sequence[FixtureInstance],
    ) -> Mapping[str, Mapping[str, int]]:
        fn = self._fns.get(preset_id)
        preset = self._presets.get(preset_id)
        if fn is None or preset is None:
            raise KeyError(f"Unknown preset {preset_id!r} in plugin {self._plugin_id!r}")
        params: dict[str, Any] = {**preset.default_params(), **ctx.params}
        if "bpm" not in params:
            params["bpm"] = ctx.bpm
        if ctx.audio_bands and "_audio_data" not in params:
            bands = list(ctx.audio_bands)
            rms = sum(bands) / len(bands)
            audio_dict = {
                "has_audio": True,
                "bpm": ctx.bpm,
                "bands": bands,
                "rms": rms,
                "peak": max(bands, default=rms),
                "low": bands[0] if bands else rms,
                "mid": bands[min(3, len(bands) - 1)] if bands else rms,
                "high": bands[-1] if bands else rms,
                "beat_phase": ctx.beat_phase,
            }
            params["_audio_data"] = audio_dict
            params.setdefault("_audio_frame", audio_dict)
            if "_audio_provider" not in params:
                params["_audio_provider"] = lambda _t=0.0, _d=audio_dict: _d
        elif "_audio_frame" not in params and "_audio_data" in params:
            params["_audio_frame"] = params["_audio_data"]
        ef = EffectFrame(t=ctx.time_seconds, values=[{} for _ in fixtures])
        sorted_fx = list(enumerate(fixtures))
        fn(ef, ctx.time_seconds, sorted_fx, {}, params, 40.0)
        return {fixtures[idx].id: dict(ef.values[idx]) for idx in range(len(fixtures)) if ef.values[idx]}


__all__ = [
    "ALL_CH",
    "CH_TYPES",
    "MOTOR_CH",
    "RGB",
    "RGBW",
    "EffectFrame",
    "EffectPreset",
    "LegacyComputeFn",
    "LegacyFamilyEffectPlugin",
    "ParamSpec",
    "clamp01",
    "clamp_u8",
    "det_rand",
    "hsv_to_rgb",
    "kelvin_rgb",
    "smooth01",
    "vnoise",
]
