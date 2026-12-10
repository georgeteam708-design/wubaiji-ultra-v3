"""Structured `%llguidance` grammars, AST sandbox validators, and vertical-precision AI decoders.

Strictly preserves vertical-precision AI only (NO auto full-song choreography!):
1. `qascade.effect_program/v3`: 3..5 ordered contiguous macros (`macro_1..macro_3/4/5`),
   <=16 variables, whitelisted 22-function bounded AST sandbox matching Golden Twin contracts.
2. `ClipPostProgram`: per-clip bounded DMX post-processing AST + optional Modifier Studio `signal_chain`.
3. `qfpyro`: compact LLGuidance grammar & canonical `.qfpyro.json` v1.0 blueprint expander.
4. `<1.5s` in-place selection micro-sculpt (`MicroSculptSession`: `Enter` atomic Undo commit /
   `Esc` instant revert) plus vertical precision grammars (`timeline_sculpt`, `shift`, `batch`, `cleaning`).

Zero Qt imports, zero IO, zero global mutable state.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any

from wubaiji.domain.effects import (
    AUDIO_CONTEXT_NAMES as EFFECT_AUDIO_CONTEXT,
)
from wubaiji.domain.effects import (
    EFFECT_PROGRAM_KIND,
    EFFECT_PROGRAM_VERSION,
    GLYPH_NAMES,
    NATIVE_CHANNEL_PARAM_KEYS,
    STRICT_FUNCTION_NAMES,
    STRICT_MAX_CALLS,
    STRICT_MAX_DEPTH,
    STRICT_MAX_EXPR_LEN,
    STRICT_MAX_LITERAL_ABS,
    STRICT_MAX_LITERALS,
    STRICT_MAX_NODES,
    STRICT_MAX_POW_EXP,
    UNIVERSAL_PARAM_KEYS,
    VALID_MACRO_KEYS,
    VALID_POST_PARAM_KEYS,
    ClipPostProgram,
    EffectMacroSpec,
    EffectProgramV3,
    EffectVariableDef,
    SignalChainStep,
)
from wubaiji.domain.effects import (
    IDENT_RE as _IDENT_RE,
)
from wubaiji.domain.effects import (
    SCALAR_CONTEXT_NAMES as EFFECT_SCALAR_CONTEXT,
)
from wubaiji.domain.effects import (
    STRICT_CONSTANT_NAMES as STRICT_CONSTANTS,
)
from wubaiji.domain.effects import (
    V3_CONTEXT as EFFECT_V3_SPATIAL_CONTEXT,
)
from wubaiji.domain.effects import (
    VECTOR_CONTEXT_NAMES as EFFECT_VECTOR_CONTEXT,
)
from wubaiji.domain.enums import PROGRAM_CHANNEL_CODES

from ._grammar_micro_sculpt import (
    MicroSculptPreview,
    MicroSculptSession,
    SculptCellDiff,
    decode_vertical_proposal,
    estimate_diff_tokens,
    preview_micro_sculpt,
)
from ._grammar_specs import (
    _EXECUTION_DOMAINS,
    _MACRO_FIELDS,
    _PARAM_TYPES,
    _QFPYRO_GROUND_PATTERNS,
    _QFPYRO_HEX_RE,
    _QFPYRO_MOODS,
    _QFPYRO_PROFILES,
    _QFPYRO_TITLE_RE,
    _V3_TOP_KEYS,
    BATCH_ACTIONS,
    BATCH_GRAMMAR,
    CLEANING_GRAMMAR,
    CLIP_POST_AUDIO_CONTEXT,
    CLIP_POST_GRAMMAR,
    CLIP_POST_REFINE_GRAMMAR,
    CLIP_POST_REFINE_SCHEMA,
    CLIP_POST_SCHEMA,
    EFFECT_REFINE_GRAMMAR,
    EFFECT_REFINE_SCHEMA,
    EFFECT_V3_GRAMMAR,
    EFFECT_V3_SCHEMA,
    EXPRESSION_GRAMMAR,
    GRAMMAR_REGISTRY,
    MAX_CLIP_POST_FIXTURES,
    MAX_EFFECT_VARIABLES,
    MICRO_SCULPT_GRAMMAR,
    MICRO_SCULPT_LATENCY_BUDGET_MS,
    MICRO_SCULPT_SCHEMA,
    NAMED_TRIM_GRAMMAR,
    QFPYRO_GRAMMAR,
    QFPYRO_PATTERNS,
    QFPYRO_SALVO_MODES,
    SCULPT_CHANNELS,
    SCULPT_OPS,
    SHIFT_GRAMMAR,
    TIMELINE_SCULPT_GRAMMAR,
    VERTICAL_TOKEN_BUDGET,
    VETOED_AI_MODES,
    GrammarValidationError,
    _finite_number,
    _parse_json_object,
    ensure_vertical_mode_allowed,
    field_expression_pattern,
    grammar_for_id,
    scoped_output_grammar,
    validate_strict_expression,
)


def _validate_execution_block(raw: object) -> dict[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise GrammarValidationError("execution must be an object")
    unknown = sorted(set(raw) - set(_EXECUTION_DOMAINS))
    if unknown:
        raise GrammarValidationError(f"unknown execution fields: {unknown}")
    out: dict[str, Any] = {}
    for key, domain in _EXECUTION_DOMAINS.items():
        if key not in raw:
            continue
        val = raw[key]
        if domain is None:
            if type(val) is not bool:
                raise GrammarValidationError(f"execution.{key} must be a boolean")
            out[key] = val
        else:
            lo, hi = domain
            if type(val) is not int or not lo <= val <= hi:
                raise GrammarValidationError(f"execution.{key} must be integer in {lo}..{hi}")
            out[key] = val
    return out


_EFFECT_V3_RESERVED_NAMES: frozenset[str] = frozenset(
    EFFECT_SCALAR_CONTEXT
    | EFFECT_VECTOR_CONTEXT
    | EFFECT_AUDIO_CONTEXT
    | EFFECT_V3_SPATIAL_CONTEXT
    | STRICT_FUNCTION_NAMES
    | UNIVERSAL_PARAM_KEYS
    | NATIVE_CHANNEL_PARAM_KEYS
)


def _validate_single_v3_macro(
    item: object,
    seen_keys: list[str],
) -> tuple[str, EffectMacroSpec]:
    if not isinstance(item, dict):
        raise GrammarValidationError("each macro must be an object")
    extra_m = sorted(set(item) - _MACRO_FIELDS)
    if extra_m:
        raise GrammarValidationError(f"unknown macro fields: {extra_m}")
    key = str(item.get("key") or "")
    if not _IDENT_RE.match(key) or key in _EFFECT_V3_RESERVED_NAMES or key in seen_keys:
        raise GrammarValidationError(f"invalid or duplicate macro key: {key!r}")
    ptype = str(item.get("type", "float") or "float")
    if ptype not in _PARAM_TYPES:
        raise GrammarValidationError(f"macro {key}: unsupported type {ptype!r}")
    lo = _finite_number(item.get("min_val", item.get("min", 0.0)), f"macro {key} min_val")
    hi = _finite_number(item.get("max_val", item.get("max", 1.0)), f"macro {key} max_val")
    if lo > hi:
        raise GrammarValidationError(f"macro {key}: min_val > max_val")
    step = _finite_number(item.get("step", 0.01 if ptype == "float" else 1.0), f"macro {key} step")
    if step <= 0.0:
        raise GrammarValidationError(f"macro {key}: step must be > 0")
    default_val = _validate_macro_default(key, ptype, item.get("default", lo), lo, hi)
    return key, EffectMacroSpec(
        key=key,
        label=str(item.get("label") or key),
        min_value=lo,
        max_value=hi,
        default_value=default_val,
        unit=str(item.get("unit") or ""),
    )


def _validate_macro_default(key: str, ptype: str, default_raw: object, lo: float, hi: float) -> float:
    if ptype == "bool":
        if isinstance(default_raw, bool):
            return 1.0 if default_raw else 0.0
        default_val = _finite_number(default_raw, f"macro {key} default")
        if default_val not in (0.0, 1.0):
            raise GrammarValidationError(f"macro {key}: bool default must be 0 or 1")
        return default_val
    default_val = _finite_number(default_raw, f"macro {key} default")
    if ptype == "int" and not default_val.is_integer():
        raise GrammarValidationError(f"macro {key}: int default must be integral")
    if not lo <= default_val <= hi:
        raise GrammarValidationError(f"macro {key}: default {default_val} outside [{lo}, {hi}]")
    return default_val


def _validate_v3_macros(raw_macros: object) -> tuple[list[EffectMacroSpec], list[str]]:
    if not isinstance(raw_macros, list) or not 3 <= len(raw_macros) <= 5:
        raise GrammarValidationError("v3 requires 3 to 5 macros")
    macros: list[EffectMacroSpec] = []
    macro_keys: list[str] = []
    for item in raw_macros:
        key, spec = _validate_single_v3_macro(item, macro_keys)
        macro_keys.append(key)
        macros.append(spec)
    if macro_keys != list(VALID_MACRO_KEYS[: len(macros)]):
        raise GrammarValidationError("v3 macros must be ordered macro_1 through macro_3, macro_4 or macro_5")
    return macros, macro_keys


def _validate_v3_variables(
    raw_vars: object,
    macro_keys: list[str],
    base_names: set[str],
) -> tuple[list[EffectVariableDef], set[str]]:
    if not isinstance(raw_vars, list) or len(raw_vars) > MAX_EFFECT_VARIABLES:
        raise GrammarValidationError(f"variables must be a list of at most {MAX_EFFECT_VARIABLES} items")
    variables: list[EffectVariableDef] = []
    declared_vars: set[str] = set()
    for row in raw_vars:
        if not isinstance(row, dict) or set(row) != {"name", "expr"}:
            raise GrammarValidationError("each variable must have exactly keys {'name', 'expr'}")
        vname = str(row["name"] or "")
        vexpr = str(row["expr"] or "").strip()
        if (
            not _IDENT_RE.match(vname)
            or vname in _EFFECT_V3_RESERVED_NAMES
            or vname in macro_keys
            or vname in declared_vars
        ):
            raise GrammarValidationError(f"invalid or conflicting variable name: {vname!r}")
        validate_strict_expression(vexpr, base_names | declared_vars)
        declared_vars.add(vname)
        variables.append(EffectVariableDef(name=vname, expr=vexpr))
    return variables, declared_vars


def _validate_output_expressions(
    raw_outputs: object,
    allowed_names: set[str],
    *,
    empty_err: str,
    bad_ch_fmt: str,
    bad_expr_fmt: str,
    require_single: bool = False,
    single_err: str = "",
) -> dict[str, str]:
    if not isinstance(raw_outputs, dict) or not raw_outputs:
        raise GrammarValidationError(empty_err)
    if require_single and len(raw_outputs) != 1:
        raise GrammarValidationError(single_err)
    outputs: dict[str, str] = {}
    for ch, expr in raw_outputs.items():
        ch_str = str(ch)
        if ch_str not in PROGRAM_CHANNEL_CODES:
            raise GrammarValidationError(bad_ch_fmt.format(ch=ch_str))
        if not isinstance(expr, str) or not expr.strip():
            raise GrammarValidationError(bad_expr_fmt.format(ch=ch_str))
        cleaned_expr = expr.strip()
        validate_strict_expression(cleaned_expr, allowed_names)
        outputs[ch_str] = cleaned_expr
    return outputs


def validate_effect_program_v3(raw: str | Mapping[str, Any]) -> EffectProgramV3:
    """Validate and decode a `qascade.effect_program/v3` payload into an immutable L0 `EffectProgramV3`."""
    data = _parse_json_object(raw)
    if data.get("kind") != EFFECT_PROGRAM_KIND:
        raise GrammarValidationError(f"expected kind={EFFECT_PROGRAM_KIND!r}")
    if data.get("version") != EFFECT_PROGRAM_VERSION:
        raise GrammarValidationError(f"expected version={EFFECT_PROGRAM_VERSION}")
    unknown = sorted(set(data) - _V3_TOP_KEYS)
    if unknown:
        raise GrammarValidationError(f"unknown top-level fields in EffectProgramV3: {unknown}")

    name = str(data.get("name") or "").strip()
    if not 1 <= len(name) <= 64:
        raise GrammarValidationError("EffectProgramV3.name must be 1..64 chars")
    description = str(data.get("description") or "").strip()
    if len(description) > 500:
        raise GrammarValidationError("EffectProgramV3.description exceeds 500 chars")
    execution = _validate_execution_block(data.get("execution"))

    macros, macro_keys = _validate_v3_macros(data.get("macros"))
    base_names: set[str] = (
        set(EFFECT_SCALAR_CONTEXT)
        | set(EFFECT_VECTOR_CONTEXT)
        | set(EFFECT_AUDIO_CONTEXT)
        | set(EFFECT_V3_SPATIAL_CONTEXT)
        | set(macro_keys)
    )
    variables, declared_vars = _validate_v3_variables(data.get("variables", []), macro_keys, base_names)
    outputs = _validate_output_expressions(
        data.get("outputs"),
        base_names | declared_vars,
        empty_err="outputs must be a non-empty channel -> expression object",
        bad_ch_fmt="unknown output channel: {ch!r}",
        bad_expr_fmt="output {ch}: expression must be a non-empty string",
    )

    extra: dict[str, Any] = {}
    if description:
        extra["description"] = description
    if execution:
        extra["execution"] = execution

    return EffectProgramV3(
        kind=EFFECT_PROGRAM_KIND,
        version=EFFECT_PROGRAM_VERSION,
        name=name,
        macros=tuple(macros),
        variables=tuple(variables),
        outputs=outputs,
        intent=str(data.get("intent") or ""),
        tags=tuple(str(t) for t in (data.get("tags") or ())),
        extra=extra,
    )


def _validate_clip_post_params(raw_params: object) -> dict[str, float]:
    if not isinstance(raw_params, dict):
        raise GrammarValidationError("ClipPostProgram.parameters must be an object")
    params: dict[str, float] = {}
    for pk, pv in raw_params.items():
        pks = str(pk)
        if pks not in VALID_POST_PARAM_KEYS:
            raise GrammarValidationError(f"invalid ClipPostProgram parameter key: {pks!r}")
        num = _finite_number(pv, f"parameters.{pks}")
        if not -10000.0 <= num <= 10000.0:
            raise GrammarValidationError(f"parameters.{pks} out of [-10000, 10000]")
        params[pks] = num
    return params


def _validate_signal_chain(raw_chain: object) -> list[SignalChainStep]:
    if not isinstance(raw_chain, (list, tuple)):
        raise GrammarValidationError("ClipPostProgram.signal_chain must be a list")
    chain_steps: list[SignalChainStep] = []
    for step in raw_chain:
        if not isinstance(step, dict) or not isinstance(step.get("kind"), str) or not step["kind"].strip():
            raise GrammarValidationError("each signal_chain step must have a non-empty string 'kind'")
        step_params = step.get("params") or {}
        if not isinstance(step_params, dict):
            raise GrammarValidationError("signal_chain step params must be an object")
        for sk, sv in step_params.items():
            if isinstance(sv, (int, float)) and not isinstance(sv, bool) and not math.isfinite(float(sv)):
                raise GrammarValidationError(f"signal_chain param {sk!r} must be finite")
        chain_steps.append(SignalChainStep(kind=step["kind"].strip(), params=dict(step_params)))
    return chain_steps


def validate_clip_post_program(
    raw: str | Mapping[str, Any],
    *,
    max_fixtures: int | None = None,
    require_reference_track: bool = False,
) -> ClipPostProgram:
    """Validate and decode a `ClipPostProgram` payload with strict AST & budget enforcement."""
    if max_fixtures is not None and max_fixtures > MAX_CLIP_POST_FIXTURES:
        raise GrammarValidationError(
            f"ClipPostProgram fixture count {max_fixtures} exceeds limit {MAX_CLIP_POST_FIXTURES}"
        )
    data = _parse_json_object(raw)
    name = str(data.get("name") or "").strip()
    if not 1 <= len(name) <= 64:
        raise GrammarValidationError("ClipPostProgram.name must be 1..64 non-whitespace chars")

    ref_track = str(data.get("reference_track") or "")
    if len(ref_track) > 128:
        raise GrammarValidationError("ClipPostProgram.reference_track exceeds 128 chars")

    params = _validate_clip_post_params(data.get("parameters") or {})
    raw_precharge = data.get("precharge_ms")
    precharge_ms: int | None = None
    if raw_precharge is not None:
        if type(raw_precharge) is not int or not 1 <= raw_precharge <= 5000:
            raise GrammarValidationError("ClipPostProgram.precharge_ms must be integer 1..5000")
        precharge_ms = raw_precharge

    intent = str(data.get("intent") or "")
    if len(intent) > 1024:
        raise GrammarValidationError("ClipPostProgram.intent exceeds 1024 chars")

    chain_steps = _validate_signal_chain(data.get("signal_chain") or ())
    allowed_names: set[str] = (
        set(EFFECT_SCALAR_CONTEXT)
        | set(EFFECT_VECTOR_CONTEXT)
        | set(CLIP_POST_AUDIO_CONTEXT)
        | set(PROGRAM_CHANNEL_CODES)
        | set(VALID_POST_PARAM_KEYS)
    )
    if not require_reference_track or ref_track:
        allowed_names.update(f"ref_{ch}" for ch in PROGRAM_CHANNEL_CODES)

    outputs = _validate_output_expressions(
        data.get("outputs"),
        allowed_names,
        empty_err="ClipPostProgram.outputs must be a non-empty object",
        bad_ch_fmt="unsupported ClipPostProgram channel: {ch!r}",
        bad_expr_fmt="ClipPostProgram output {ch}: expression must be non-empty",
        require_single=bool(chain_steps),
        single_err="ClipPostProgram with signal_chain must bind exactly one output channel",
    )

    return ClipPostProgram(
        name=name,
        outputs=outputs,
        reference_track=ref_track,
        enabled=bool(data.get("enabled", True)),
        parameters=params,
        precharge_ms=precharge_ms,
        intent=intent,
        signal_chain=tuple(chain_steps),
    )


# ── QFPYRO Decoder & Expander ────────────────────────────────────────────────


def decode_compact_qfpyro(raw_json: str) -> dict[str, Any]:
    """Strictly parse and validate a compact model-generated QFPYRO blueprint."""
    if not isinstance(raw_json, str) or not raw_json.strip() or len(raw_json) > 16384:
        raise GrammarValidationError("Compact QFPYRO payload is empty or oversized")
    parsed = _parse_json_object(raw_json, max_bytes=16384)
    if set(parsed) != {"title", "dur", "bpm", "mood", "items"}:
        raise GrammarValidationError("Compact QFPYRO root keys invalid")
    title, dur, bpm, mood, items = (
        parsed["title"],
        parsed["dur"],
        parsed["bpm"],
        parsed["mood"],
        parsed["items"],
    )
    if not isinstance(title, str) or not _QFPYRO_TITLE_RE.fullmatch(title):
        raise GrammarValidationError("Invalid QFPYRO show title")
    if not (type(dur) is int and 1 <= dur <= 3600):
        raise GrammarValidationError("QFPYRO dur must be integer 1..3600")
    if not (type(bpm) is int and 40 <= bpm <= 240):
        raise GrammarValidationError("QFPYRO bpm must be integer 40..240")
    if mood not in _QFPYRO_MOODS:
        raise GrammarValidationError(f"Unsupported QFPYRO mood: {mood!r}")
    if not isinstance(items, list) or not 1 <= len(items) <= 16:
        raise GrammarValidationError("Compact QFPYRO must contain 1..16 salvo items")

    validated_items: list[dict[str, Any]] = []
    for row in items:
        if not isinstance(row, dict) or set(row) != {"t", "p", "m", "n", "c", "c2", "h"}:
            raise GrammarValidationError("Invalid QFPYRO salvo item keys")
        t_val = row["t"]
        if type(t_val) not in (int, float) or not (0.0 <= float(t_val) < float(dur)):
            raise GrammarValidationError("QFPYRO salvo time out of range [0, dur)")
        if row["p"] not in QFPYRO_PATTERNS or row["m"] not in QFPYRO_SALVO_MODES:
            raise GrammarValidationError("Unsupported QFPYRO pattern or salvo mode")
        if not (type(row["n"]) is int and 1 <= row["n"] <= 16):
            raise GrammarValidationError("QFPYRO salvo count out of range 1..16")
        if not (type(row["h"]) is int and 1 <= row["h"] <= 160):
            raise GrammarValidationError("QFPYRO salvo height out of range 1..160")
        if not (
            isinstance(row["c"], str)
            and _QFPYRO_HEX_RE.fullmatch(row["c"])
            and isinstance(row["c2"], str)
            and _QFPYRO_HEX_RE.fullmatch(row["c2"])
        ):
            raise GrammarValidationError("QFPYRO colors must be #RRGGBB")
        validated_items.append(
            {
                "t": round(float(t_val), 2),
                "p": row["p"],
                "m": row["m"],
                "n": row["n"],
                "c": row["c"].lower(),
                "c2": row["c2"].lower(),
                "h": row["h"],
            }
        )
    return {"title": title, "dur": dur, "bpm": bpm, "mood": mood, "items": validated_items}


def expand_compact_qfpyro(blueprint: Mapping[str, Any]) -> dict[str, Any]:
    """Expand a validated compact QFPYRO blueprint into canonical `.qfpyro.json` v1.0."""
    dur = float(blueprint["dur"])
    mood = str(blueprint["mood"])
    effects: dict[str, Any] = {}
    salvos: list[dict[str, Any]] = []
    for idx, item in enumerate(blueprint["items"]):
        pat = str(item["p"])
        def_h, drag, glitter, smoke, flash, sub_n, sub_delay, strobe_hz = _QFPYRO_PROFILES[pat]
        eff_id = f"fx_{idx + 1}_{pat}"
        is_ground = pat in _QFPYRO_GROUND_PATTERNS
        effects[eff_id] = {
            "pattern": pat,
            "color": item["c"],
            "color_end": item["c2"],
            "height_m": float(item["h"] if not is_ground else min(item["h"], round(def_h * 2.0))),
            "duration_s": 1.6 if is_ground else 2.4,
            "count": 320 if is_ground else 450,
            "spread": 5.5 if is_ground else 10.5,
            "radius": 0.036,
            "trail_seconds": 0.18,
            "drag": drag,
            "glitter": glitter,
            "smoke_density": smoke,
            "flash_intensity": flash,
            "sub_burst_count": sub_n,
            "sub_burst_delay": sub_delay,
            "ring_axis": [0.0, 0.0, 1.0],
            "strobe_hz": strobe_hz,
        }
        salvos.append(
            {
                "time": item["t"],
                "mode": item["m"],
                "effect_id": eff_id,
                "rack_id": "front_stage" if is_ground else "barge_center",
                "count": item["n"],
                "interval_s": 0.0 if item["m"] == "simultaneous" else (0.18 if mood == "finale" else 0.28),
                "angle_spread_deg": 35.0 if item["m"] in ("fan", "w_sweep", "z_sweep") else 18.0,
            }
        )
    return {
        "format": "qfpyro",
        "version": "1.0",
        "name": blueprint["title"],
        "duration_s": dur,
        "coordinates": "RH_Y_UP_METERS",
        "meta": {
            "title": blueprint["title"],
            "author": "Wubaiji ULTRA Local AI",
            "bpm": blueprint["bpm"],
            "duration_s": dur,
            "audio_offset_s": 0.0,
        },
        "atmosphere": {
            "wind": [0.8, 0.0, 0.2],
            "smoke_scale": 1.15 if mood == "finale" else 0.85,
            "flash_scale": 1.2 if mood == "finale" else 1.0,
        },
        "racks": [
            {
                "id": "front_stage",
                "name": "Front Stage Low Pyro",
                "origin": [0.0, 0.0, 12.0],
                "count": 12,
                "span_m": 28.0,
                "default_tilt_deg": [0.0, 0.0, 0.0],
            },
            {
                "id": "barge_center",
                "name": "Waterfront Main Barge",
                "origin": [0.0, 0.0, -18.0],
                "count": 16,
                "span_m": 44.0,
                "arc_deg": 60.0,
                "radius_m": 24.0,
                "default_tilt_deg": [0.0, 0.0, 0.0],
            },
        ],
        "effects": effects,
        "cues": [],
        "salvos": salvos,
    }


__all__ = [
    "BATCH_ACTIONS",
    "BATCH_GRAMMAR",
    "CLEANING_GRAMMAR",
    "CLIP_POST_AUDIO_CONTEXT",
    "CLIP_POST_GRAMMAR",
    "CLIP_POST_REFINE_GRAMMAR",
    "CLIP_POST_REFINE_SCHEMA",
    "CLIP_POST_SCHEMA",
    "EFFECT_AUDIO_CONTEXT",
    "EFFECT_REFINE_GRAMMAR",
    "EFFECT_REFINE_SCHEMA",
    "EFFECT_SCALAR_CONTEXT",
    "EFFECT_V3_GRAMMAR",
    "EFFECT_V3_SCHEMA",
    "EFFECT_V3_SPATIAL_CONTEXT",
    "EFFECT_VECTOR_CONTEXT",
    "EXPRESSION_GRAMMAR",
    "GLYPH_NAMES",
    "GRAMMAR_REGISTRY",
    "MAX_CLIP_POST_FIXTURES",
    "MAX_EFFECT_VARIABLES",
    "MICRO_SCULPT_GRAMMAR",
    "MICRO_SCULPT_LATENCY_BUDGET_MS",
    "MICRO_SCULPT_SCHEMA",
    "NAMED_TRIM_GRAMMAR",
    "NATIVE_CHANNEL_PARAM_KEYS",
    "QFPYRO_GRAMMAR",
    "QFPYRO_PATTERNS",
    "QFPYRO_SALVO_MODES",
    "SCULPT_CHANNELS",
    "SCULPT_OPS",
    "SHIFT_GRAMMAR",
    "STRICT_CONSTANTS",
    "STRICT_FUNCTION_NAMES",
    "STRICT_MAX_CALLS",
    "STRICT_MAX_DEPTH",
    "STRICT_MAX_EXPR_LEN",
    "STRICT_MAX_LITERALS",
    "STRICT_MAX_LITERAL_ABS",
    "STRICT_MAX_NODES",
    "STRICT_MAX_POW_EXP",
    "TIMELINE_SCULPT_GRAMMAR",
    "UNIVERSAL_PARAM_KEYS",
    "VERTICAL_TOKEN_BUDGET",
    "VETOED_AI_MODES",
    "GrammarValidationError",
    "MicroSculptPreview",
    "MicroSculptSession",
    "SculptCellDiff",
    "decode_compact_qfpyro",
    "decode_vertical_proposal",
    "ensure_vertical_mode_allowed",
    "estimate_diff_tokens",
    "expand_compact_qfpyro",
    "field_expression_pattern",
    "grammar_for_id",
    "preview_micro_sculpt",
    "scoped_output_grammar",
    "validate_clip_post_program",
    "validate_effect_program_v3",
    "validate_strict_expression",
]
