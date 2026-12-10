"""Structured `%llguidance` grammar constants, AST sandbox validator, and JSON helpers."""

from __future__ import annotations

import ast
import json
import math
import re
from collections.abc import Collection, Mapping, Sequence
from functools import lru_cache
from itertools import permutations
from typing import Any, Final

from wubaiji.domain.effects import (
    EFFECT_PROGRAM_KIND,
    EFFECT_PROGRAM_VERSION,
    VALID_POST_PARAM_KEYS,
    validate_strict_ast,
)
from wubaiji.domain.enums import PROGRAM_CHANNEL_CODES
from wubaiji.infrastructure.codecs.visual_media_codec import (
    QFPYRO_PATTERNS,
)
from wubaiji.infrastructure.codecs.visual_media_codec import (
    SALVO_MODES as QFPYRO_SALVO_MODES,
)

# =============================================================================
# Explicitly Vetoed Auto Full-Song Modes (Product Owner Invariant)
# =============================================================================

VETOED_AI_MODES: Final[frozenset[str]] = frozenset(
    {
        "auto_full_song",
        "one_click_full_song",
        "full_song_choreography",
        "choreography",
        "command_arrange",
    }
)


class GrammarValidationError(ValueError):
    """Raised when structured AI output violates schema, grammar, AST sandbox, or product scope."""


def ensure_vertical_mode_allowed(mode_id: str) -> None:
    """Reject explicitly vetoed one-click full-song choreography modes."""
    norm = str(mode_id or "").strip().lower()
    if norm in VETOED_AI_MODES:
        raise GrammarValidationError(
            f"AI mode {mode_id!r} is permanently vetoed; only vertical-precision AI workflows are supported"
        )


# =============================================================================
# Strict Bounded AST Sandbox (Exact Parity with Golden Twin Contract #44)
# =============================================================================

MAX_CLIP_POST_FIXTURES: Final[int] = 8192
MAX_EFFECT_VARIABLES: Final[int] = 16
CLIP_POST_AUDIO_CONTEXT: Final[frozenset[str]] = frozenset({"low", "mid", "high", "onset", "bpm", "beat_phase"})

_EXECUTION_DOMAINS: Final[dict[str, tuple[int, int] | None]] = {
    "wings": (1, 32),
    "block_size": (1, 64),
    "wing_mirror": None,
    "wing_reverse": None,
}
_PARAM_TYPES: Final[tuple[str, ...]] = ("float", "int", "bool")
_V3_TOP_KEYS: Final[frozenset[str]] = frozenset(
    {"kind", "version", "name", "description", "macros", "execution", "variables", "outputs", "intent", "tags"}
)
_MACRO_FIELDS: Final[frozenset[str]] = frozenset(
    {"key", "label", "type", "default", "min_val", "max_val", "min", "max", "step", "unit"}
)


def validate_strict_expression(expr: str, allowed_names: Collection[str]) -> ast.Expression:
    """Parse and sandbox-verify a pure numeric expression without `eval()` or `compile()`."""
    _, tree, _ = validate_strict_ast(expr, allowed_names, error_cls=GrammarValidationError)
    return tree


# =============================================================================
# `%llguidance` Structured Grammars & JSON Schemas
# =============================================================================

_GRAMMAR_PREFIX: Final[str] = "%llguidance {}\nstart: %json "
_AUTHORING_EXPR_RE: Final[str] = r"^(?:[A-Za-z0-9_ (),+*/<>=!-]|\.[0-9]|% *[A-Za-z0-9_(])+$"
_BARE_EXPR_RE: Final[str] = r"(?:[A-Za-z0-9_ (),+*/<>-]|==|!=|<=|>=|\.[0-9]|% *[A-Za-z0-9_(])+"


def _schema_object(properties: Mapping[str, Any], required: Sequence[str] | None = None) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": dict(properties),
        "additionalProperties": False,
        "required": list(properties) if required is None else list(required),
    }


def _schema_text(maximum: int) -> dict[str, Any]:
    return {"type": "string", "minLength": 1, "maxLength": maximum}


def _llguidance_json_grammar(schema: Mapping[str, Any]) -> str:
    return _GRAMMAR_PREFIX + json.dumps(schema, separators=(",", ":")) + "\n"


def field_expression_pattern(fields: Sequence[Collection[str]], *, names: Sequence[str] = ()) -> str:
    """Build regex constraining a bare formula to reference all required authoring inputs."""
    allowed = sorted(set(names).union(*fields))
    atom = r"(?:[0-9 (),+*/%<>-]|\.[0-9]|==|!=|<=|>=|" + "|".join(map(re.escape, allowed)) + ")"
    if not fields:
        return "^" + atom + "+$"
    atoms = atom + "*"
    terms = ["(?:" + "|".join(map(re.escape, sorted(choices))) + ")" for choices in fields]
    ordered = (atoms.join(order) for order in permutations(terms))
    return "^" + atoms + "(?:" + "|".join(ordered) + ")" + atoms + "$"


_NUMBER_SCHEMA: Final[dict[str, Any]] = {"type": "number", "minimum": -10000, "maximum": 10000}
_OUTPUTS_SCHEMA: Final[dict[str, Any]] = {
    **_schema_object(dict.fromkeys(PROGRAM_CHANNEL_CODES, _schema_text(256)), ()),
    "minProperties": 1,
}
_VARIABLE_SCHEMA: Final[dict[str, Any]] = _schema_object(
    {
        "name": {"type": "string", "pattern": "^[a-z][a-z0-9_]*$", "maxLength": 24},
        "expr": _schema_text(256),
    }
)


def _macro_schema(index: int) -> dict[str, Any]:
    return _schema_object(
        {
            "key": {"const": f"macro_{index}"},
            "label": _schema_text(32),
            "default": _NUMBER_SCHEMA,
            "min_val": _NUMBER_SCHEMA,
            "max_val": _NUMBER_SCHEMA,
            "step": {"type": "number", "exclusiveMinimum": 0, "maximum": 10000},
        }
    )


_MACROS_SCHEMA: Final[dict[str, Any]] = {
    "type": "array",
    "prefixItems": [_macro_schema(i) for i in range(1, 6)],
    "items": False,
    "minItems": 3,
    "maxItems": 5,
}
_REMOVE_OUTPUTS_SCHEMA: Final[dict[str, Any]] = {
    "type": "array",
    "items": {"enum": list(PROGRAM_CHANNEL_CODES)},
    "maxItems": len(PROGRAM_CHANNEL_CODES),
}

EFFECT_V3_SCHEMA: Final[dict[str, Any]] = _schema_object(
    {
        "kind": {"const": EFFECT_PROGRAM_KIND},
        "version": {"const": EFFECT_PROGRAM_VERSION},
        "name": _schema_text(64),
        "description": {"type": "string", "maxLength": 500},
        "macros": _MACROS_SCHEMA,
        "variables": {"type": "array", "items": _VARIABLE_SCHEMA, "maxItems": MAX_EFFECT_VARIABLES},
        "outputs": _OUTPUTS_SCHEMA,
    }
)
EFFECT_V3_GRAMMAR: Final[str] = _llguidance_json_grammar(EFFECT_V3_SCHEMA)

EFFECT_REFINE_SCHEMA: Final[dict[str, Any]] = _schema_object(
    {
        "name": _schema_text(64),
        "description": {"type": "string", "maxLength": 500},
        "variables": {"type": "array", "items": _VARIABLE_SCHEMA, "maxItems": MAX_EFFECT_VARIABLES},
        "remove_variables": {
            "type": "array",
            "items": _VARIABLE_SCHEMA["properties"]["name"],
            "maxItems": MAX_EFFECT_VARIABLES,
        },
        "outputs": _OUTPUTS_SCHEMA,
        "remove_outputs": _REMOVE_OUTPUTS_SCHEMA,
    },
    (),
)
EFFECT_REFINE_GRAMMAR: Final[str] = _llguidance_json_grammar(EFFECT_REFINE_SCHEMA)

CLIP_POST_SCHEMA: Final[dict[str, Any]] = _schema_object(
    {
        "name": _schema_text(64),
        "outputs": _OUTPUTS_SCHEMA,
        "reference_track": {"type": "string", "maxLength": 128},
        "parameters": _schema_object(dict.fromkeys(VALID_POST_PARAM_KEYS, _NUMBER_SCHEMA), ()),
        "precharge_ms": {"type": "integer", "minimum": 1, "maximum": 5000},
    },
    ("name", "outputs"),
)
CLIP_POST_GRAMMAR: Final[str] = _llguidance_json_grammar(CLIP_POST_SCHEMA)

CLIP_POST_REFINE_SCHEMA: Final[dict[str, Any]] = _schema_object(
    {
        "name": _schema_text(64),
        "outputs": _OUTPUTS_SCHEMA,
        "remove_outputs": _REMOVE_OUTPUTS_SCHEMA,
        "reference_track": {"type": "string", "maxLength": 128},
        "parameters": _schema_object(dict.fromkeys(VALID_POST_PARAM_KEYS, _NUMBER_SCHEMA), ()),
        "precharge_ms": {"type": "integer", "minimum": 0, "maximum": 5000},
    },
    (),
)
CLIP_POST_REFINE_GRAMMAR: Final[str] = _llguidance_json_grammar(CLIP_POST_REFINE_SCHEMA)

EXPRESSION_GRAMMAR: Final[str] = "%llguidance {}\nstart: /" + _BARE_EXPR_RE.replace("/", r"\/") + "/\n"
NAMED_TRIM_GRAMMAR: Final[str] = (
    "%llguidance {}\n"
    'start: "X" ("+" | "-") trim\n'
    'trim: "Y*" gain | gain "*Y" | "Y*abs(Y)*" curve | curve "*Y*abs(Y)"\n'
    "gain: /[89]|1[0-9]|20/\n"
    "curve: /1[6-9]|20/\n"
)


@lru_cache(maxsize=64)
def scoped_output_grammar(
    grammar: str,
    channels: tuple[str, ...],
    existing_variables: tuple[str, ...] | None = None,
    required_outputs: tuple[str, ...] = (),
    *,
    reference_aliases: tuple[str, ...] | None = None,
    reference_required: bool = False,
) -> str:
    """Restrict an `%llguidance` JSON grammar to verified patched channels and safe variable names."""
    schema = json.loads(grammar.removeprefix(_GRAMMAR_PREFIX))
    slots = schema["properties"]
    properties = slots["outputs"]["properties"]
    scope = {k: v for k, v in properties.items() if k in channels} or properties
    slots["outputs"]["properties"] = {k: {**v, "pattern": _AUTHORING_EXPR_RE} for k, v in scope.items()}
    if required_outputs:
        slots["outputs"]["required"] = list(required_outputs)
        if "outputs" not in schema["required"]:
            schema["required"].append("outputs")
    if existing_variables is not None and "variables" in slots:
        pattern = "|".join(("v_[a-z0-9_]+", *existing_variables))
        variables = slots["variables"]["items"]["properties"]
        variables["name"]["pattern"] = f"^({pattern})$"
        variables["expr"]["pattern"] = _AUTHORING_EXPR_RE
    if reference_aliases is not None and "reference_track" in slots:
        if reference_aliases:
            slots["reference_track"]["enum"] = list(reference_aliases)
            if reference_required and "reference_track" not in schema["required"]:
                schema["required"].append("reference_track")
        else:
            slots.pop("reference_track", None)
    return _llguidance_json_grammar(schema)


# ── Vertical Precision Grammars (`<1.5s` micro-sculpt, shift, timeline, batch, cleaning) ──
VERTICAL_TOKEN_BUDGET: Final[int] = 80
MICRO_SCULPT_LATENCY_BUDGET_MS: Final[float] = 1500.0
SCULPT_CHANNELS: Final[frozenset[str]] = frozenset(
    {"dimmer", "pan", "tilt", "red", "green", "blue", "strobe", "speed", "phase"}
)
SCULPT_OPS: Final[frozenset[str]] = frozenset({"add", "set", "scale"})
BATCH_ACTIONS: Final[frozenset[str]] = frozenset({"renumber", "symmetric_wings", "airburst_delay", "reject"})

MICRO_SCULPT_GRAMMAR: Final[str] = r"""%llguidance {}
start: "{\"e\":[]}" | "{\"e\":[" edit ("," edit){0,5} "]}"
edit: "{\"c\":" ch "," op ":" val "}"
ch: "\"dimmer\"" | "\"pan\"" | "\"tilt\"" | "\"red\"" | "\"green\"" | "\"blue\""
  | "\"strobe\"" | "\"speed\"" | "\"phase\""
op: "\"add\"" | "\"set\"" | "\"scale\""
val: "0" | "-"? pos
pos: /[1-9][0-9]{0,2}|1000/
"""

TIMELINE_SCULPT_GRAMMAR: Final[str] = r"""%llguidance {}
start: "{" timing "," envelope "}"
timing: "\"shift_ms\":" integer ",\"stagger_ms\":" integer ",\"alternate\":" boolean
envelope: "\"fade_in_ms\":" optional ",\"fade_out_ms\":" optional ",\"rate_cent\":" optional ",\"curve\":" curve
integer: /0|-?[1-9][0-9]{0,6}/
optional: "null" | /0|[1-9][0-9]{0,5}/
boolean: "true" | "false"
curve: "null" | "\"linear\"" | "\"exp\""
"""

SHIFT_GRAMMAR: Final[str] = r"""%llguidance {}
start: "{\"ms\":" shift "}"
shift: "0" | "-"? pos
pos: /[1-9][0-9]{0,7}/
"""

BATCH_GRAMMAR: Final[str] = r"""%llguidance {}
start: "{\"a\":\"reject\"}" | "{\"a\":\"renumber\",\"u\":" u ",\"ch\":" ch "}"
     | "{\"a\":\"wings\",\"w\":" w "}" | "{\"a\":\"airburst\",\"ms\":" ms "}"
u: /[1-9][0-9]?/
ch: /[1-9][0-9]{0,2}/
w: /[1-8]/
ms: /[0-9]{1,4}/
"""

CLEANING_GRAMMAR: Final[str] = r"""%llguidance {}
start: "{\"xy\":" b ",\"joy\":" b ",\"kin\":" b "}"
b: "0" | "1"
"""

MICRO_SCULPT_SCHEMA: Final[dict[str, Any]] = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["review", "reject"]},
        "edits": {
            "type": "array",
            "maxItems": 6,
            "items": {
                "type": "object",
                "required": ["ch", "op", "v"],
                "additionalProperties": False,
                "properties": {
                    "ch": {"type": "string", "enum": sorted(SCULPT_CHANNELS)},
                    "op": {"type": "string", "enum": sorted(SCULPT_OPS)},
                    "v": {"type": "integer", "minimum": -1000, "maximum": 1000},
                },
            },
        },
    },
    "required": ["decision", "edits"],
    "additionalProperties": False,
}

# ── QFPYRO Firework Show Grammar & Expander ──────────────────────────────────
_QFPYRO_GROUND_PATTERNS: Final[frozenset[str]] = frozenset(
    {"gerb", "cold_spark", "strobe_pot", "flame_jet", "fireball", "wheel", "waterfall", "mine"}
)
_QFPYRO_HEX_RE: Final[re.Pattern[str]] = re.compile(r"^#[0-9a-fA-F]{6}$")
_QFPYRO_TITLE_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9 _\-\u4e00-\u9fff]{1,48}$")
_QFPYRO_MOODS: Final[frozenset[str]] = frozenset({"calm", "dramatic", "finale"})
_QFPYRO_PROFILES: Final[dict[str, tuple[float, float, float, float, float, int, float, float]]] = {
    "peony": (75.0, 0.72, 0.15, 0.25, 0.70, 0, 0.0, 0.0),
    "chrysanthemum": (90.0, 0.85, 0.35, 0.30, 0.80, 0, 0.0, 0.0),
    "willow": (95.0, 1.15, 0.25, 0.35, 0.65, 0, 0.0, 0.0),
    "kamuro": (105.0, 1.25, 0.45, 0.40, 0.75, 0, 0.0, 0.0),
    "brocade_crown": (100.0, 1.05, 0.55, 0.35, 0.85, 0, 0.0, 0.0),
    "palm": (85.0, 0.90, 0.20, 0.30, 0.70, 0, 0.0, 0.0),
    "crossette": (80.0, 0.75, 0.20, 0.25, 0.75, 4, 0.45, 0.0),
    "ring": (75.0, 0.70, 0.15, 0.20, 0.65, 0, 0.0, 0.0),
    "double_ring": (85.0, 0.72, 0.20, 0.25, 0.75, 0, 0.0, 0.0),
    "saturn": (85.0, 0.74, 0.22, 0.25, 0.75, 0, 0.0, 0.0),
    "pistil": (80.0, 0.76, 0.20, 0.25, 0.75, 0, 0.0, 0.0),
    "double_pistil": (90.0, 0.78, 0.25, 0.28, 0.80, 0, 0.0, 0.0),
    "dahlia": (85.0, 0.70, 0.15, 0.22, 0.75, 0, 0.0, 0.0),
    "crackle": (75.0, 0.82, 0.75, 0.35, 0.85, 6, 0.35, 0.0),
    "strobe": (80.0, 0.85, 0.40, 0.25, 0.70, 0, 0.0, 12.0),
    "horsetail": (70.0, 1.20, 0.25, 0.35, 0.60, 0, 0.0, 0.0),
    "waterfall": (18.0, 1.35, 0.35, 0.45, 0.50, 0, 0.0, 0.0),
    "pattern_heart": (80.0, 0.68, 0.12, 0.20, 0.70, 0, 0.0, 0.0),
    "pattern_star": (80.0, 0.68, 0.15, 0.20, 0.70, 0, 0.0, 0.0),
    "pattern_smiley": (85.0, 0.68, 0.12, 0.20, 0.70, 0, 0.0, 0.0),
    "pattern_custom": (80.0, 0.70, 0.18, 0.22, 0.70, 0, 0.0, 0.0),
    "tourbillon": (65.0, 0.78, 0.30, 0.25, 0.65, 0, 0.0, 0.0),
    "fish": (70.0, 0.80, 0.25, 0.25, 0.60, 0, 0.0, 0.0),
    "ghost": (80.0, 0.72, 0.18, 0.20, 0.55, 0, 0.0, 6.0),
    "time_rain": (90.0, 1.00, 0.80, 0.35, 0.75, 5, 0.55, 0.0),
    "salute": (110.0, 0.60, 0.10, 0.50, 1.00, 0, 0.0, 0.0),
    "mine": (22.0, 0.85, 0.30, 0.30, 0.75, 0, 0.0, 0.0),
    "comet": (45.0, 0.70, 0.35, 0.25, 0.60, 0, 0.0, 0.0),
    "roman_candle": (35.0, 0.72, 0.25, 0.22, 0.55, 0, 0.0, 0.0),
    "cake": (40.0, 0.78, 0.25, 0.28, 0.65, 0, 0.0, 0.0),
    "fan_cake": (42.0, 0.78, 0.30, 0.30, 0.70, 0, 0.0, 0.0),
    "z_cake": (42.0, 0.78, 0.28, 0.28, 0.68, 0, 0.0, 0.0),
    "w_cake": (44.0, 0.78, 0.30, 0.30, 0.72, 0, 0.0, 0.0),
    "gerb": (8.0, 0.90, 0.65, 0.20, 0.50, 0, 0.0, 0.0),
    "cold_spark": (6.0, 0.95, 0.85, 0.05, 0.40, 0, 0.0, 0.0),
    "strobe_pot": (5.0, 0.80, 0.45, 0.15, 0.95, 0, 0.0, 16.0),
    "flame_jet": (10.0, 0.55, 0.05, 0.25, 0.90, 0, 0.0, 0.0),
    "fireball": (14.0, 0.50, 0.05, 0.45, 1.00, 0, 0.0, 0.0),
    "wheel": (7.0, 0.85, 0.55, 0.25, 0.55, 0, 0.0, 0.0),
}


def _alt_json_literals(values: Sequence[str]) -> str:
    return " | ".join(f'"\\"{v}\\""' for v in values)


QFPYRO_GRAMMAR: Final[str] = (
    "%llguidance {}\n"
    'start: "{\\"title\\":" s ",\\"dur\\":" dur ",\\"bpm\\":" bpm ",\\"mood\\":" mood '
    '",\\"items\\":[" item ("," item){0,7} "]}"\n'
    'item: "{\\"t\\":" sec ",\\"p\\":" pat ",\\"m\\":" mode ",\\"n\\":" cnt '
    '",\\"c\\":" col ",\\"c2\\":" col ",\\"h\\":" h "}"\n'
    's: /"[A-Za-z0-9 _\\-]{1,32}"/\n'
    "dur: /[1-9][0-9]{0,3}/\n"
    "bpm: /[6-9][0-9]|1[0-9]{2}|200/\n"
    'mood: "\\"calm\\"" | "\\"dramatic\\"" | "\\"finale\\""\n'
    "sec: /[0-9]{1,4}(\\.[0-9])?/\n"
    f"pat: {_alt_json_literals(QFPYRO_PATTERNS)}\n"
    f"mode: {_alt_json_literals(QFPYRO_SALVO_MODES)}\n"
    "cnt: /[1-9]|1[0-6]/\n"
    'col: /"#[0-9a-fA-F]{6}"/\n'
    "h: /[1-9][0-9]?|1[0-5][0-9]/\n"
)

GRAMMAR_REGISTRY: Final[dict[str, str]] = {
    "effect_program_v3": EFFECT_V3_GRAMMAR,
    "effect_program_v3_refine": EFFECT_REFINE_GRAMMAR,
    "clip_post": CLIP_POST_GRAMMAR,
    "clip_post_refine": CLIP_POST_REFINE_GRAMMAR,
    "clip_post_expr": EXPRESSION_GRAMMAR,
    "clip_post_trim": NAMED_TRIM_GRAMMAR,
    "qfpyro": QFPYRO_GRAMMAR,
    "micro_sculpt": MICRO_SCULPT_GRAMMAR,
    "timeline_sculpt": TIMELINE_SCULPT_GRAMMAR,
    "shift": SHIFT_GRAMMAR,
    "batch": BATCH_GRAMMAR,
    "cleaning": CLEANING_GRAMMAR,
}


def grammar_for_id(grammar_id: str) -> str:
    """Return the `%llguidance` grammar string for a supported vertical AI mode."""
    ensure_vertical_mode_allowed(grammar_id)
    if grammar_id not in GRAMMAR_REGISTRY:
        raise GrammarValidationError(f"Unsupported grammar_id: {grammar_id!r}")
    return GRAMMAR_REGISTRY[grammar_id]


# =============================================================================
# Strict Decoders & Validators (`EffectProgramV3`, `ClipPostProgram`, `qfpyro`)
# =============================================================================


def _reject_duplicate_keys(entries: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in entries:
        if key in out:
            raise GrammarValidationError(f"Duplicate JSON key rejected: {key!r}")
        out[key] = val
    return out


def _parse_json_object(raw: str | Mapping[str, Any], *, max_bytes: int = 65536) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        return dict(raw)
    if not isinstance(raw, str) or not raw.strip():
        raise GrammarValidationError("JSON payload is empty")
    if len(raw.encode("utf-8")) > max_bytes:
        raise GrammarValidationError(f"JSON payload exceeds {max_bytes} bytes")
    try:
        parsed = json.loads(raw, object_pairs_hook=_reject_duplicate_keys)
    except ValueError as exc:
        raise GrammarValidationError(f"Invalid JSON payload: {exc}") from exc
    if not isinstance(parsed, dict):
        raise GrammarValidationError("Payload must be a JSON object")
    return parsed


def _finite_number(val: object, label: str) -> float:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise GrammarValidationError(f"{label}: expected number, got {type(val).__name__}")
    fval = float(val)
    if not math.isfinite(fval):
        raise GrammarValidationError(f"{label}: non-finite number {val!r}")
    return fval
