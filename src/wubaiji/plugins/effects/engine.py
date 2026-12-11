"""Headless EffectEngine (zero Qt, zero global singletons, single-source ordering/AST integration)."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import Any

from wubaiji.domain.effects import EffectPresetMeta
from wubaiji.domain.fixtures import FixtureInstance
from wubaiji.plugins.effects.ast_evaluator import (
    CompiledEffectProgram,
    compile_effect_program,
    evaluate_effect_program,
)
from wubaiji.plugins.effects.legacy_catalog import (
    LIVE_CATEGORY_COUNTS,
    LIVE_PRESET_COUNT,
    RETIRED_PRESET_IDS,
    AudioEffectRuntime,
    MatrixV29StateStore,
    MusicHistoryState,
    create_legacy_preset_plugins,
)
from wubaiji.plugins.effects.legacy_catalog._base import LegacyFamilyEffectPlugin
from wubaiji.plugins.effects.ordering import (
    apply_effect_direction,
    build_wing_block_units,
    effective_params,
    narrowed_params,
    normalize_spatial_scope,
    prepare_phase_params,
    sort_fixtures,
    width_factor,
)
from wubaiji.plugins.effects.r141_rules import NORMALIZED_ANGLE_PARAMS, WIDTH_PARAM_PATH_PRESETS
from wubaiji.plugins.effects.registry import (
    BUILTIN_PATTERNS,
    CATEGORY_ORDER,
    WAVE_FUNCS,
    EffectFrame,
    EffectPreset,
    EffectRegistry,
    ParamSpec,
    PatternDef,
    normalize_effect_category,
)
from wubaiji.plugins.fixtures.capabilities import (
    ChannelCapabilityRegistry,
    create_default_capability_registry,
)
from wubaiji.ports.registries import EffectEvalContext, IEffectPlugin

ComputeFn = Callable[
    [EffectFrame, float, list[tuple[int, Any]], dict[str, Any], dict[str, Any], float],
    None,
]

_JOY_AXIS_INDEX: dict[str, int] = {
    "motor_x": 0,
    "pan": 0,
    "motor_y": 1,
    "tilt": 1,
    "motor_z": 2,
}
_JOY_AXIS_FALLBACK: dict[int, tuple[int, ...]] = {0: (1,), 1: (0,), 2: (1, 0)}


def _angle_decl_widens(preset_id: str, spec: ParamSpec) -> bool:
    key_l = spec.key.lower()
    is_angle = key_l in {"angle", "angle_range"} or ("角度" in spec.label) or ("angle" in key_l)
    if not is_angle:
        return False
    return (preset_id, spec.key) not in NORMALIZED_ANGLE_PARAMS


def _clone_param_spec(spec: ParamSpec) -> ParamSpec:
    return ParamSpec(
        key=spec.key,
        label=spec.label,
        type=spec.type,
        default=spec.default,
        min_val=spec.min_val,
        max_val=spec.max_val,
        step=spec.step,
        choices=list(spec.choices),
        unit=spec.unit,
        tooltip=spec.tooltip,
    )


def _append_universal_params(preset: EffectPreset) -> None:
    """Append wing/block/width/phase/subset/xy-envelope/route-mask ParamSpecs cleanly."""
    existing = {p.key for p in preset.params}
    universal: tuple[ParamSpec, ...] = (
        ParamSpec("wings", "翼数 (Wings)", "int", 1, 1, 32, 1, unit="个"),
        ParamSpec("block_size", "块大小 (Block)", "int", 1, 1, 64, 1, unit="台"),
        ParamSpec("wing_mirror", "翼镜像", "bool", False),
        ParamSpec("wing_reverse", "翼反向", "bool", False),
        ParamSpec("effect_width", "效果宽窄", "float", 1.0, 0.001, 1.0, 0.001),
        ParamSpec("phase_spread", "相位铺开/波浪错相", "float", 0.0, 0.0, 1.0, 0.01),
        ParamSpec("subset_delay_phase", "子集 delay 相位", "float", 0.0, 0.0, 360.0, 1.0, unit="°"),
        ParamSpec("xy_envelope_source", "XY 包络源", "choice", "", choices=["", "dimmer", "pump"]),
        ParamSpec("xy_envelope_gain", "XY 包络强度", "float", 0.0, 0.0, 1.0, 0.01),
        ParamSpec("route_mask_enabled", "接收跑动编排", "bool", False),
    )
    for spec in universal:
        if spec.key not in existing:
            preset.params.append(_clone_param_spec(spec))
            existing.add(spec.key)


def _normalize_preset_copy(preset: EffectPreset, *, is_program: bool = False) -> EffectPreset:
    copied = EffectPreset(
        id=preset.id,
        name=preset.name,
        category=normalize_effect_category(preset.category),
        description=preset.description,
        target_channels=list(preset.target_channels),
        params=[_clone_param_spec(p) for p in preset.params],
        icon=preset.icon,
        tags=list(preset.tags),
        is_custom=preset.is_custom,
    )
    if not is_program:
        for p in copied.params:
            if p.key == "speed" or "速度" in p.label or "speed" in p.key.lower():
                p.min_val = 0.0
            if _angle_decl_widens(copied.id, p):
                p.max_val = max(float(p.max_val), 360.0)
            if p.key == "radius" or "半径" in p.label:
                p.max_val = max(float(p.max_val), 180.0)
            if p.key == "amplitude" or "幅度" in p.label:
                p.max_val = max(float(p.max_val), 2.0)
    _append_universal_params(copied)
    return copied


def _joy_amp_for_channel(ch: str, amps: tuple[float | None, float | None, float | None]) -> float | None:
    idx = _JOY_AXIS_INDEX.get(ch)
    if idx is None:
        return amps[0] if amps[0] is not None else amps[1]
    if amps[idx] is not None:
        return amps[idx]
    for fb in _JOY_AXIS_FALLBACK[idx]:
        if amps[fb] is not None:
            return amps[fb]
    return None


def _width_profile_map(n: int, w: float) -> list[int] | None:
    if n < 4:
        return None
    w_eff = max(float(w), 2.0 / n)
    if w_eff >= 0.999:
        return None
    center = (n - 1) / 2.0
    src = [round(center + (k - center) / w_eff) % n for k in range(n)]
    if all(s == k for k, s in enumerate(src)):
        return None
    return src


def _apply_width_profile(
    ef: EffectFrame,
    sorted_fixtures: list[tuple[int, Any]],
    params: Mapping[str, Any],
    preset_id: str | None,
    per_shape_units: bool,
) -> None:
    if per_shape_units:
        return
    w = width_factor(params)
    if w >= 0.999:
        return
    if str(preset_id or "") in WIDTH_PARAM_PATH_PRESETS:
        return
    src = _width_profile_map(len(sorted_fixtures), w)
    if src is None:
        return
    idx = [oi for oi, _fi in sorted_fixtures]
    rows: list[dict[str, int]] = []
    for oi in idx:
        if not (0 <= oi < len(ef.values)):
            return
        rows.append(ef.values[oi])
    if not rows:
        return
    first_keys = frozenset(rows[0].keys())
    if any(frozenset(r.keys()) != first_keys for r in rows):
        return
    snap = [dict(r) for r in rows]
    for k, oi in enumerate(idx):
        ef.values[oi].update(snap[src[k]])


def _subset_marked_ids(params: Mapping[str, Any]) -> set[str]:
    raw = params.get("_subset_ids")
    if not raw:
        return set()
    return {str(x) for x in raw if str(x)}


def _subset_phase_deg(params: Mapping[str, Any]) -> float:
    try:
        return float(params.get("subset_delay_phase", 0.0) or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _subset_dt_base(params: Mapping[str, Any]) -> float:
    deg = _subset_phase_deg(params)
    if abs(deg) <= 1e-12:
        return 0.0
    try:
        speed = abs(float(params.get("speed", params.get("rate", 1.0)) or 1.0))
    except (TypeError, ValueError):
        speed = 1.0
    speed = max(0.05, speed)
    return (deg / 360.0) / speed


def _merge_channel_dicts(prev: dict[str, int], vals: dict[str, int]) -> dict[str, int]:
    merged = dict(prev)
    merge_max_ch = {"dimmer", "R", "G", "B", "W", "valve", "pump", "level"}
    motor_ch = {"motor_x", "motor_y", "motor_z", "pan", "tilt"}
    for ch, val in vals.items():
        if ch in motor_ch:
            merged[ch] = val
        elif ch in merge_max_ch:
            merged[ch] = max(int(merged.get(ch, 0)), int(val))
        else:
            merged[ch] = val
    return merged


class _AdHocComputePlugin:
    """Internal plugin wrapping standalone presets registered directly onto an EffectEngine."""

    def __init__(self, plugin_id: str, preset: EffectPreset, fn: ComputeFn) -> None:
        self._plugin_id = plugin_id
        self._preset = preset
        self._fn = fn

    @property
    def plugin_id(self) -> str:
        return self._plugin_id

    @property
    def editions(self) -> tuple[str, ...]:
        return ("std", "lab")

    def list_presets(self) -> tuple[EffectPresetMeta, ...]:
        return (self._preset.to_meta(),)

    def evaluate(
        self,
        preset_id: str,
        ctx: EffectEvalContext,
        fixtures: Sequence[FixtureInstance],
    ) -> dict[str, dict[str, int]]:
        if preset_id != self._preset.id:
            return {}
        ef = EffectFrame(t=ctx.time_seconds)
        ef.values = [{} for _ in fixtures]
        sorted_fx = [(idx, fi) for idx, fi in enumerate(fixtures)]
        params = dict(ctx.params)
        if ctx.audio_bands:
            bands = tuple(float(b) for b in ctx.audio_bands)
            params["_audio_frame"] = {
                "bands": bands,
                "energy": sum(bands) / max(1, len(bands)),
                "beat": False,
                "onset": False,
            }
            params["_audio_data"] = bands
        self._fn(ef, ctx.time_seconds, sorted_fx, {}, params, 40.0)
        out: dict[str, dict[str, int]] = {}
        for idx, fi in enumerate(fixtures):
            if idx < len(ef.values) and ef.values[idx]:
                out[fi.id] = dict(ef.values[idx])
        return out


class EffectEngine:
    """Pure headless DMX/water/motor effect evaluator (zero Qt, zero singletons)."""

    def __init__(
        self,
        *,
        registry: EffectRegistry | None = None,
        plugins: Sequence[IEffectPlugin] | None = None,
        load_legacy: bool = True,
        capabilities: ChannelCapabilityRegistry | None = None,
    ) -> None:
        self.registry: EffectRegistry = registry if registry is not None else EffectRegistry()
        self.capabilities: ChannelCapabilityRegistry = (
            capabilities if capabilities is not None else create_default_capability_registry()
        )
        self.matrix_store = MatrixV29StateStore()
        self.audio_runtime = AudioEffectRuntime()
        self.music_state = MusicHistoryState()

        self._presets: dict[str, EffectPreset] = {}
        self._compute_fns: dict[str, ComputeFn] = {}
        self._user_patterns: dict[str, PatternDef] = {}
        self._fill_slot_cache: dict[str, float] = {}

        if plugins is not None:
            for plugin in plugins:
                self.register_plugin(plugin)
        elif load_legacy:
            for plugin in create_legacy_preset_plugins(
                matrix_store=self.matrix_store,
                audio_runtime=self.audio_runtime,
                music_state=self.music_state,
            ):
                self.register_plugin(plugin)

    def register_plugin(self, plugin: IEffectPlugin) -> None:
        """Register an `IEffectPlugin` into both the underlying registry and headless compute table."""
        self.registry.register_effect_plugin(plugin)
        if isinstance(plugin, LegacyFamilyEffectPlugin):
            for pid in plugin.preset_ids():
                if pid in RETIRED_PRESET_IDS:
                    continue
                preset_obj = plugin.get_preset_definition(pid)
                compute_fn = plugin.get_compute_fn(pid)
                if preset_obj is not None and compute_fn is not None:
                    norm = _normalize_preset_copy(preset_obj)
                    self._presets[pid] = norm
                    self._compute_fns[pid] = compute_fn
            return

        for meta in plugin.list_presets():
            if meta.preset_id in RETIRED_PRESET_IDS:
                continue
            preset_obj = EffectPreset(
                id=meta.preset_id,
                name=meta.name,
                category=meta.category,
                description=meta.description,
                target_channels=list(meta.channels),
                params=[
                    ParamSpec(
                        key=str(p.get("key", "")),
                        label=str(p.get("label", p.get("key", ""))),
                        type=str(p.get("type", "float")),
                        default=p.get("default", 0.0),
                        min_val=float(p["min_val"]) if p.get("min_val") is not None else 0.0,
                        max_val=float(p["max_val"]) if p.get("max_val") is not None else 1.0,
                        step=float(p["step"]) if p.get("step") is not None else 0.1,
                        choices=list(p.get("choices") or []),
                        unit=str(p.get("unit", "")),
                        tooltip=str(p.get("tooltip", "")),
                    )
                    for p in meta.params
                ],
                icon="⚡",
                tags=list(meta.tags),
                is_custom=meta.kind == "custom",
            )
            self._presets[meta.preset_id] = _normalize_preset_copy(preset_obj)

            def _plugin_fn(
                ef: EffectFrame,
                t: float,
                sorted_fx: list[tuple[int, Any]],
                fdefs: dict[str, Any],
                params: dict[str, Any],
                fps: float,
                _pl: IEffectPlugin = plugin,
                _pid: str = meta.preset_id,
            ) -> None:
                del fdefs, fps
                fx_list = [fi for _oi, fi in sorted_fx]
                bpm = float(params.get("bpm", 120.0) or 120.0)
                ctx = EffectEvalContext(phase=t, time_seconds=t, bpm=bpm, params=params)
                res = _pl.evaluate(_pid, ctx, fx_list)
                for oi, fi in sorted_fx:
                    fid = str(getattr(fi, "id", "") or "")
                    if fid in res:
                        ef.values[oi].update(res[fid])

            self._compute_fns[meta.preset_id] = _plugin_fn

    def register_preset(
        self,
        preset: EffectPreset,
        compute_fn: ComputeFn,
        *,
        is_program: bool = False,
    ) -> None:
        """Register a custom/runtime `EffectPreset` and compute callback."""
        norm = _normalize_preset_copy(preset, is_program=is_program)
        self._presets[norm.id] = norm
        self._compute_fns[norm.id] = compute_fn
        ad_hoc = _AdHocComputePlugin(f"adhoc_{norm.id}", norm, compute_fn)
        self.registry.register_effect_plugin(ad_hoc)

    def register_ast_program(
        self,
        preset_id: str,
        name: str,
        program_doc: Mapping[str, Any],
        *,
        category: str = "自定义/我的效果",
        description: str = "",
        target_channels: Sequence[str] = ("dimmer",),
        params: Sequence[ParamSpec] = (),
        tags: Sequence[str] = ("custom", "ast"),
    ) -> EffectPreset:
        """Compile an `EffectProgramV3` or `v1`/`v2` mapping into a live registered preset."""
        compiled: CompiledEffectProgram = compile_effect_program(program_doc)

        def _ast_fn(
            ef: EffectFrame,
            t: float,
            sorted_fx: list[tuple[int, Any]],
            fdefs: dict[str, Any],
            eval_params: dict[str, Any],
            fps: float,
        ) -> None:
            del fdefs
            fixtures = [fi for _oi, fi in sorted_fx]
            pos = eval_params.get("_prog_positions")
            positions = pos if isinstance(pos, Mapping) else {}
            fids = [str(getattr(fi, "id", "") or f"fx_{i}") for i, fi in enumerate(fixtures)]
            ch_vecs = evaluate_effect_program(
                compiled,
                t=t,
                params=eval_params,
                fps=fps,
                fixture_ids=fids,
                positions=positions,
            )
            for idx, (oi, _fi) in enumerate(sorted_fx):
                if 0 <= oi < len(ef.values):
                    for ch, arr in ch_vecs.items():
                        if idx < len(arr):
                            ef.values[oi][ch] = arr[idx]

        _ast_fn.__qascade_program__ = True  # type: ignore[attr-defined]
        preset = EffectPreset(
            id=preset_id,
            name=name,
            category=category,
            description=description,
            target_channels=list(target_channels),
            params=list(params),
            tags=list(tags),
            is_custom=True,
        )
        self.register_preset(preset, _ast_fn, is_program=True)
        return self._presets[preset_id]

    @property
    def presets(self) -> dict[str, EffectPreset]:
        return dict(self._presets)

    def all_presets(self) -> list[EffectPreset]:
        """Return all registered live presets sorted by ID."""
        return sorted(self._presets.values(), key=lambda p: p.id)

    def get_preset(self, preset_id: str) -> EffectPreset | None:
        return self._presets.get(preset_id)

    def get_by_category(self, category: str) -> list[EffectPreset]:
        norm = normalize_effect_category(category)
        return [p for p in self._presets.values() if p.category == norm]

    def category_order(self) -> tuple[str, ...]:
        return CATEGORY_ORDER

    def all_patterns(self) -> dict[str, PatternDef]:
        out = dict(BUILTIN_PATTERNS)
        out.update(self._user_patterns)
        return out

    def add_user_pattern(self, pattern: PatternDef) -> None:
        self._user_patterns[pattern.id] = pattern

    def remove_user_pattern(self, pattern_id: str) -> None:
        self._user_patterns.pop(pattern_id, None)

    def _ordered_fixtures(
        self,
        fixtures: Sequence[Any],
        positions: Mapping[str, Any] | None,
        *,
        sort_mode: str = "index",
        base_order_ids: Sequence[str] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> list[tuple[int, Any]]:
        pos_map = positions if isinstance(positions, Mapping) else {}
        ordered = sort_fixtures(fixtures, pos_map, mode=sort_mode, base_order_ids=base_order_ids)
        direction = (params or {}).get("direction") if isinstance(params, Mapping) else None
        if direction:
            ordered = apply_effect_direction(ordered, pos_map, str(direction))
        return ordered

    def _prepare_params(
        self,
        preset_id: str,
        params: Mapping[str, Any] | None,
        positions: Mapping[str, Any] | None,
        ordered: list[tuple[int, Any]],
    ) -> dict[str, Any]:
        eff = effective_params(preset_id, dict(params or {}))
        pos_map = positions if isinstance(positions, Mapping) else {}
        prepared = prepare_phase_params(eff, pos_map, ordered)
        narrowed = narrowed_params(prepared)
        if "_prog_positions" in eff:
            narrowed["_prog_positions"] = eff["_prog_positions"]
        return narrowed

    def _run_compute_fn(
        self,
        fn: ComputeFn,
        ef: EffectFrame,
        t: float,
        sorted_fixtures: list[tuple[int, Any]],
        fixture_defs: dict[str, Any],
        params: dict[str, Any],
        fps: float,
        preset_id: str | None = None,
    ) -> None:
        try:
            wings = max(1, int(params.get("wings", 1) or 1))
        except (TypeError, ValueError):
            wings = 1
        try:
            block_size = max(1, int(params.get("block_size", 1) or 1))
        except (TypeError, ValueError):
            block_size = 1
        wing_mirror = bool(params.get("wing_mirror", False))
        wing_reverse = bool(params.get("wing_reverse", False))

        try:
            phase_spread = max(0.0, min(1.0, float(params.get("phase_spread", 0.0) or 0.0)))
        except (TypeError, ValueError):
            phase_spread = 0.0
        spread_on = phase_spread > 1e-9

        marked = _subset_marked_ids(params)
        subset_dt = _subset_dt_base(params) if marked else 0.0
        n_fx = len(sorted_fixtures)
        subs = [1 if str(getattr(fi, "id", "") or "") in marked else 0 for _oi, fi in sorted_fixtures]
        has_subset_gap = bool(marked) and (0 in subs) and (1 in subs) and abs(subset_dt) > 1e-12

        if wings <= 1 and block_size <= 1 and not wing_mirror and not wing_reverse:
            if spread_on or has_subset_gap:
                denom = max(1, n_fx - 1)
                for k, (oi, _fi) in enumerate(sorted_fixtures):
                    tk = (
                        t
                        + (phase_spread * (k / denom) if spread_on else 0.0)
                        + (subs[k] * subset_dt if has_subset_gap else 0.0)
                    )
                    tmp = EffectFrame(t=tk)
                    tmp.values = [{} for _ in ef.values]
                    fn(tmp, tk, sorted_fixtures, fixture_defs, params, fps)
                    if 0 <= oi < len(ef.values) and 0 <= oi < len(tmp.values):
                        ef.values[oi].update(tmp.values[oi])
            else:
                fn(ef, t, sorted_fixtures, fixture_defs, params, fps)
        else:
            units = build_wing_block_units(
                sorted_fixtures,
                wings=wings,
                block_size=block_size,
                mirror=wing_mirror,
                reverse=wing_reverse,
            )
            virtual_sorted = [(u_idx, members[0][1]) for u_idx, members in enumerate(units)]
            tmp = EffectFrame(t=t)
            tmp.values = [{} for _ in range(len(units))]
            if spread_on:
                denom = max(1, len(units) - 1)
                for u_idx in range(len(units)):
                    tk = t + phase_spread * (u_idx / denom)
                    sub_tmp = EffectFrame(t=tk)
                    sub_tmp.values = [{} for _ in range(len(units))]
                    fn(sub_tmp, tk, virtual_sorted, fixture_defs, params, fps)
                    tmp.values[u_idx].update(sub_tmp.values[u_idx])
            else:
                fn(tmp, t, virtual_sorted, fixture_defs, params, fps)
            for u_idx, members in enumerate(units):
                unit_vals = tmp.values[u_idx]
                for oi, _fi in members:
                    if 0 <= oi < len(ef.values):
                        ef.values[oi] = _merge_channel_dicts(ef.values[oi], unit_vals)

        per_shape = normalize_spatial_scope(params.get("spatial_scope")) == "per_shape" and bool(
            params.get("_unit_groups")
        )
        _apply_width_profile(ef, sorted_fixtures, params, preset_id, per_shape)
        self._apply_xy_envelope(ef, params)
        self._apply_control_groups(ef, sorted_fixtures, params)
        self._apply_fill_lights(ef, sorted_fixtures, params)
        if bool(params.get("route_mask_enabled", False)):
            self._apply_route_mask(ef, sorted_fixtures, preset_id, params)

    def _apply_xy_envelope(self, ef: EffectFrame, params: Mapping[str, Any]) -> None:
        source = str(params.get("xy_envelope_source", "") or "").strip()
        try:
            gain = float(params.get("xy_envelope_gain", 0.0) or 0.0)
        except (TypeError, ValueError):
            gain = 0.0
        if not source or gain <= 1e-9:
            return
        gain = max(0.0, min(1.0, gain))
        for vals in ef.values:
            if not vals or source not in vals:
                continue
            env = max(0.0, min(1.0, int(vals[source]) / 255.0))
            scale = (1.0 - gain) + gain * env
            for ch in ("motor_x", "motor_y", "motor_z"):
                if ch in vals:
                    vals[ch] = max(0, min(255, round(128.0 + (int(vals[ch]) - 128) * scale)))

    def _apply_control_groups(
        self,
        ef: EffectFrame,
        sorted_fixtures: list[tuple[int, Any]],
        params: Mapping[str, Any],
    ) -> None:
        mode = str(params.get("_control_mode", "whole") or "whole").strip().lower()
        groups = params.get("_control_groups")
        if mode == "single":
            caps = params.get("_light_caps")
            groups = caps.get("fixed_whole_groups") if isinstance(caps, Mapping) else None
        if not isinstance(groups, (list, tuple)) or not groups:
            return
        group_of: dict[str, tuple[int, list[str]]] = {}
        for gid, grp in enumerate(groups):
            fids = [str(f) for f in (grp or []) if str(f)]
            if len(fids) >= 2:
                for f in fids:
                    group_of[f] = (gid, fids)
        if not group_of:
            return
        entries: dict[int, list[int]] = {}
        for orig_i, fi in sorted_fixtures:
            hit = group_of.get(str(getattr(fi, "id", "") or ""))
            if hit is not None:
                entries.setdefault(hit[0], []).append(orig_i)
        for origs in entries.values():
            if len(origs) < 2 or not (0 <= origs[0] < len(ef.values)):
                continue
            base = dict(ef.values[origs[0]])
            for oi in origs[1:]:
                if 0 <= oi < len(ef.values):
                    ef.values[oi].clear()
                    ef.values[oi].update(base)

    def _apply_fill_lights(
        self,
        ef: EffectFrame,
        sorted_fixtures: list[tuple[int, Any]],
        params: Mapping[str, Any],
    ) -> None:
        caps = params.get("_light_caps")
        fill_map = caps.get("fill_map") if isinstance(caps, Mapping) else None
        if not isinstance(fill_map, Mapping) or not fill_map:
            return
        idx_of = {str(getattr(fi, "id", "") or ""): int(oi) for oi, fi in sorted_fixtures}
        vals = ef.values
        any_nonzero = any(any(int(v) != 0 for v in fv.values()) for fv in vals if fv)
        for fid, effs in fill_map.items():
            fill_oi = idx_of.get(str(fid))
            eff_ois = [idx_of[str(e)] for e in (effs or []) if str(e) in idx_of]
            if fill_oi is None or not eff_ois or not (0 <= fill_oi < len(vals)):
                continue
            any_light = False
            total = 0.0
            for oi in eff_ois:
                if 0 <= oi < len(vals):
                    fv = vals[oi]
                    mx = 0
                    for ck in ("R", "G", "B", "W"):
                        if ck in fv:
                            any_light = True
                            mx = max(mx, int(fv[ck]))
                    total += mx / 255.0
            if not any_light:
                continue
            if total <= 0.0:
                ratio = self._fill_slot_cache.get(str(fid), 1.0 / len(eff_ois)) if any_nonzero else 0.0
            else:
                ratio = total / len(eff_ois)
                self._fill_slot_cache[str(fid)] = ratio
            fill_dmx = max(0, min(255, round(ratio * 255.0)))
            out = dict(vals[fill_oi])
            for ck in ("R", "G", "B", "W"):
                out[ck] = fill_dmx
            vals[fill_oi] = out

    def _apply_route_mask(
        self,
        ef: EffectFrame,
        sorted_fixtures: list[tuple[int, Any]],
        preset_id: str | None,
        params: Mapping[str, Any],
    ) -> None:
        mask = params.get("_route_mask")
        mask_map = params.get("_route_mask_map")
        if mask is None and mask_map is None:
            return
        active_ch: set[str] | None = None
        ch_type = params.get("ch_type")
        if ch_type:
            active_ch = (
                {str(c) for c in ch_type} if isinstance(ch_type, (list, tuple, set, frozenset)) else {str(ch_type)}
            )
        elif preset_id and (preset := self.get_preset(preset_id)) is not None and preset.target_channels:
            active_ch = {str(c) for c in preset.target_channels}
        motor_ch = {"motor_x", "motor_y", "motor_z", "pan", "tilt"}
        for oi, fi in sorted_fixtures:
            if not (0 <= oi < len(ef.values)):
                continue
            if isinstance(mask_map, Mapping):
                m = int(mask_map.get(str(getattr(fi, "id", "") or ""), 0))
            elif isinstance(mask, Sequence):
                m = int(mask[oi]) if 0 <= oi < len(mask) else 255
            else:
                m = 255
            m = max(0, min(255, int(m)))
            if m >= 255:
                continue
            row = ef.values[oi]
            for ch, val in list(row.items()):
                if active_ch is not None and ch not in active_ch:
                    continue
                if ch in motor_ch:
                    row[ch] = 128 if m == 0 else round(128.0 + (float(val) - 128.0) * m / 255.0)
                else:
                    row[ch] = 0 if m == 0 else round(float(val) * m / 255.0)

    def _scale_joystick_amplitude(
        self,
        values: list[dict[str, int]],
        amps: tuple[float | None, float | None, float | None],
    ) -> None:
        for row in values:
            for ch, val in list(row.items()):
                amp = _joy_amp_for_channel(ch, amps)
                if amp is not None:
                    center = self.capabilities.neutral_value(ch)
                    row[ch] = max(0, min(255, int(center + (val - center) * amp)))

    def compute(
        self,
        preset_id: str,
        params: dict[str, Any],
        fixtures: list[Any],
        fixture_defs: dict[str, Any],
        positions: dict[str, Any],
        duration: float = 4.0,
        fps: float = 40.0,
        sort_mode: str = "index",
        base_order_ids: list[str] | None = None,
    ) -> list[EffectFrame]:
        """Compute the full sequence of frames for `[0, duration)` at `fps`."""
        return list(
            self.compute_steps(
                preset_id,
                params,
                fixtures,
                fixture_defs,
                positions,
                duration=duration,
                fps=fps,
                sort_mode=sort_mode,
                base_order_ids=base_order_ids,
            )
        )

    def compute_steps(
        self,
        preset_id: str,
        params: dict[str, Any],
        fixtures: list[Any],
        fixture_defs: dict[str, Any],
        positions: dict[str, Any],
        duration: float = 4.0,
        fps: float = 40.0,
        sort_mode: str = "index",
        base_order_ids: list[str] | None = None,
    ) -> Iterator[EffectFrame]:
        """Lazily yield one `EffectFrame` per frame step."""
        fn = self._compute_fns.get(preset_id)
        if fn is None:
            return
        raw_params = dict(params or {})
        phase, rate = raw_params.get("_offline_scene_clock", (0.0, 1.0))
        sorted_fixtures = self._ordered_fixtures(
            fixtures, positions, sort_mode=sort_mode, base_order_ids=base_order_ids, params=raw_params
        )
        if not sorted_fixtures:
            return
        prepared = self._prepare_params(preset_id, raw_params, positions, sorted_fixtures)
        if getattr(fn, "__qascade_program__", False):
            prepared["_prog_positions"] = dict(positions) if isinstance(positions, Mapping) else {}
        fps = max(1e-3, float(fps))
        n_frames = max(1, int(duration * fps))
        for frame_idx in range(n_frames):
            elapsed = frame_idx / fps
            t = float(phase) + elapsed * float(rate)
            ef = EffectFrame(t=elapsed)
            ef.values = [{} for _ in fixtures]
            self._run_compute_fn(fn, ef, t, sorted_fixtures, fixture_defs, prepared, fps, preset_id)
            yield ef

    def compute_at(
        self,
        preset_id: str,
        t: float,
        params: dict[str, Any],
        fixtures: list[Any],
        fixture_defs: dict[str, Any],
        positions: dict[str, Any],
        fps: float = 40.0,
        sort_mode: str = "index",
        base_order_ids: list[str] | None = None,
    ) -> EffectFrame | None:
        """Compute a single real-time frame at `t` seconds (supports joystick X/Y/Z amplitude scaling)."""
        fn = self._compute_fns.get(preset_id)
        if fn is None:
            return None
        raw_params = dict(params or {})
        fps = max(1e-3, float(fps))
        sorted_fixtures = self._ordered_fixtures(
            fixtures, positions, sort_mode=sort_mode, base_order_ids=base_order_ids, params=raw_params
        )
        if not sorted_fixtures:
            return None
        prepared = self._prepare_params(preset_id, raw_params, positions, sorted_fixtures)
        if getattr(fn, "__qascade_program__", False):
            prepared["_prog_positions"] = dict(positions) if isinstance(positions, Mapping) else {}

        jx = prepared.get("joy_amplitude_x")
        jy = prepared.get("joy_amplitude_y")
        jz = prepared.get("joy_amplitude_z")
        if jx is not None or jy is not None or jz is not None:
            amps = (
                max(-1.0, min(1.0, float(jx))) if jx is not None else None,
                max(-1.0, min(1.0, float(jy))) if jy is not None else None,
                max(-1.0, min(1.0, float(jz))) if jz is not None else None,
            )
            speed = float(prepared.get("speed", 0.0))
            actual_params = dict(prepared)
            actual_params.pop("joy_amplitude_x", None)
            actual_params.pop("joy_amplitude_y", None)
            actual_params.pop("joy_amplitude_z", None)
            if math.isclose(speed, 0.0, abs_tol=1e-3):
                actual_params["speed"] = 1.0
                eval_t = 0.25
            else:
                eval_t = t
            ef = EffectFrame(t=eval_t)
            ef.values = [{} for _ in fixtures]
            self._run_compute_fn(fn, ef, eval_t, sorted_fixtures, fixture_defs, actual_params, fps, preset_id)
            self._scale_joystick_amplitude(ef.values, amps)
            if bool(raw_params.get("route_mask_enabled", False)):
                self._apply_route_mask(ef, sorted_fixtures, preset_id, raw_params)
            return ef

        ef = EffectFrame(t=t)
        ef.values = [{} for _ in fixtures]
        self._run_compute_fn(fn, ef, t, sorted_fixtures, fixture_defs, prepared, fps, preset_id)
        return ef


def build_default_effect_plugins() -> tuple[LegacyFamilyEffectPlugin, ...]:
    """Create the default IEffectPlugin family suite covering all 1,060 live presets."""
    return create_legacy_preset_plugins()


__all__ = [
    "LIVE_CATEGORY_COUNTS",
    "LIVE_PRESET_COUNT",
    "NORMALIZED_ANGLE_PARAMS",
    "WAVE_FUNCS",
    "WIDTH_PARAM_PATH_PRESETS",
    "ComputeFn",
    "EffectEngine",
    "build_default_effect_plugins",
]
