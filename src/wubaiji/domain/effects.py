"""L0 Pure Domain effect programs, curves, macros, clip post-programs, presets, and envelopes.

Zero Qt imports, zero IO, zero NumPy runtime requirement.
Preserves 100% parity with `qascade.effect_program/v3`, `ClipPostProgram`,
`CurveMapping` (including cubic Bezier monotonic handles), and declarative presets.
"""

from __future__ import annotations

import ast
import io
import math
import re
import tokenize
from collections.abc import Collection
from math import isfinite
from typing import Any, Final, cast

import msgspec

from .enums import PROGRAM_CHANNEL_CODES

EFFECT_PROGRAM_KIND: Final[str] = "qascade.effect_program"
EFFECT_PROGRAM_VERSION: Final[int] = 3
VALID_MACRO_KEYS: Final[tuple[str, ...]] = ("macro_1", "macro_2", "macro_3", "macro_4", "macro_5")
VALID_POST_PARAM_KEYS: Final[tuple[str, ...]] = ("param_1", "param_2", "param_3", "param_4", "param_5")
MAX_POST_WORK_UNITS: Final[int] = 262_144
_BEZIER_SUBDIV: Final[int] = 32


class CurvePoint(msgspec.Struct, frozen=True):
    """Single 2D curve control point with optional monotonic cubic Bezier handles."""

    x: float
    y: float
    c1x: float | None = None
    c1y: float | None = None
    c2x: float | None = None
    c2y: float | None = None

    def to_legacy_dict(self) -> dict[str, float]:
        out: dict[str, float] = {"x": float(self.x), "y": float(self.y)}
        if self.c1x is not None:
            out["c1x"] = float(self.c1x)
        if self.c1y is not None:
            out["c1y"] = float(self.c1y)
        if self.c2x is not None:
            out["c2x"] = float(self.c2x)
        if self.c2y is not None:
            out["c2y"] = float(self.c2y)
        return out

    @classmethod
    def from_legacy_dict(cls, raw: dict[str, Any]) -> CurvePoint:
        def _opt(key: str) -> float | None:
            val = raw.get(key)
            if val is None:
                return None
            return float(val)

        return cls(
            x=float(raw.get("x", 0.0)),
            y=float(raw.get("y", 0.0)),
            c1x=_opt("c1x"),
            c1y=_opt("c1y"),
            c2x=_opt("c2x"),
            c2y=_opt("c2y"),
        )


def _bezier_coord(t: float, p0: float, p1: float, p2: float, p3: float) -> float:
    u = 1.0 - t
    return u * u * u * p0 + 3.0 * u * u * t * p1 + 3.0 * u * t * t * p2 + t * t * t * p3


def _mono_ctrl_x(x0: float, c2x: float, c1x: float, x1: float) -> tuple[float, float]:
    lo, hi = (x0, x1) if x0 <= x1 else (x1, x0)
    a = min(max(c2x, lo), hi)
    b = min(max(c1x, a), hi)
    return a, b


def _eval_curve_segment(p0: CurvePoint, p1: CurvePoint, x: float) -> float:
    """Pure scalar segment evaluation matching legacy `models._eval_segment` bit-for-bit."""
    x0, y0 = float(p0.x), float(p0.y)
    x1, y1 = float(p1.x), float(p1.y)
    has_out = p0.c2x is not None or p0.c2y is not None
    has_in = p1.c1x is not None or p1.c1y is not None
    if not has_out and not has_in:
        t = (x - x0) / (x1 - x0) if x1 != x0 else 0.0
        return y0 + t * (y1 - y0)
    c2x = float(p0.c2x) if p0.c2x is not None else x0
    c2y = float(p0.c2y) if p0.c2y is not None else y0
    c1x = float(p1.c1x) if p1.c1x is not None else x1
    c1y = float(p1.c1y) if p1.c1y is not None else y1
    c2x, c1x = _mono_ctrl_x(x0, c2x, c1x, x1)
    seg_x: list[float] = []
    seg_y: list[float] = []
    for k in range(_BEZIER_SUBDIV + 1):
        tk = k / _BEZIER_SUBDIV
        seg_x.append(_bezier_coord(tk, x0, c2x, c1x, x1))
        seg_y.append(_bezier_coord(tk, y0, c2y, c1y, y1))
    for k in range(_BEZIER_SUBDIV):
        if seg_x[k] <= x <= seg_x[k + 1]:
            xk, xk1 = seg_x[k], seg_x[k + 1]
            frac = (x - xk) / (xk1 - xk) if xk1 != xk else 0.0
            return seg_y[k] + frac * (seg_y[k + 1] - seg_y[k])
    return seg_y[-1]


class CurveMapping(msgspec.Struct, frozen=True):
    """XY transfer / easing curve supporting manual, preset, and expression sources."""

    points: tuple[CurvePoint, ...] = (CurvePoint(0.0, 0.0), CurvePoint(255.0, 255.0))
    source: str = "manual"  # manual | preset | expression
    expression: str = ""
    expression_parameters: dict[str, float] = msgspec.field(default_factory=dict[str, float])

    def evaluate(self, x: float) -> float:
        """Pure Python scalar curve evaluation with exact legacy parity."""
        if not self.points:
            return 0.0
        if x <= self.points[0].x:
            return self.points[0].y
        if x >= self.points[-1].x:
            return self.points[-1].y
        for idx in range(len(self.points) - 1):
            p0, p1 = self.points[idx], self.points[idx + 1]
            if p0.x <= x <= p1.x:
                return _eval_curve_segment(p0, p1, x)
        return 0.0

    def to_legacy_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "points": [p.to_legacy_dict() for p in self.points],
            "source": self.source,
            "expression": self.expression,
        }
        if self.expression_parameters:
            out["expression_parameters"] = dict(self.expression_parameters)
        return out

    @classmethod
    def from_legacy_dict(cls, raw: dict[str, Any] | None) -> CurveMapping:
        if not isinstance(raw, dict):
            return cls()
        pts: list[CurvePoint] = []
        for item in raw.get("points") or ():
            if isinstance(item, dict):
                try:
                    pts.append(CurvePoint.from_legacy_dict(cast("dict[str, Any]", item)))
                except (TypeError, ValueError):
                    continue
        if not pts:
            pts = [CurvePoint(0.0, 0.0), CurvePoint(255.0, 255.0)]
        raw_params = raw.get("expression_parameters")
        params = (
            {str(k): float(v) for k, v in cast("dict[str, Any]", raw_params).items() if isinstance(v, (int, float))}
            if isinstance(raw_params, dict)
            else {}
        )
        return cls(
            points=tuple(pts),
            source=str(raw.get("source", "manual") or "manual"),
            expression=str(raw.get("expression", "") or ""),
            expression_parameters=params,
        )


class EffectMacroSpec(msgspec.Struct, frozen=True):
    """Macro parameter definition inside an EffectProgramV3 (`macro_1`..`macro_5`)."""

    key: str
    label: str = ""
    min_value: float = 0.0
    max_value: float = 1.0
    default_value: float = 0.5
    unit: str = ""
    curve: CurveMapping | None = None

    def __post_init__(self) -> None:
        if self.key not in VALID_MACRO_KEYS:
            raise ValueError(f"Invalid effect macro key: {self.key!r}")
        if self.max_value < self.min_value:
            raise ValueError(f"EffectMacroSpec max_value < min_value for {self.key!r}")

    def to_legacy_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "key": self.key,
            "label": self.label or self.key,
            "min": self.min_value,
            "max": self.max_value,
            "default": self.default_value,
        }
        if self.unit:
            out["unit"] = self.unit
        if self.curve is not None:
            out["curve"] = self.curve.to_legacy_dict()
        return out

    @classmethod
    def from_legacy_dict(cls, raw: dict[str, Any]) -> EffectMacroSpec:
        raw_min = raw.get("min", raw.get("min_value"))
        raw_max = raw.get("max", raw.get("max_value"))
        raw_def = raw.get("default", raw.get("default_value"))
        raw_curve = raw.get("curve")
        curve = (
            CurveMapping.from_legacy_dict(cast("dict[str, Any]", raw_curve)) if isinstance(raw_curve, dict) else None
        )
        return cls(
            key=str(raw["key"]),
            label=str(raw.get("label", raw["key"])),
            min_value=float(raw_min) if raw_min is not None else 0.0,
            max_value=float(raw_max) if raw_max is not None else 1.0,
            default_value=float(raw_def) if raw_def is not None else 0.5,
            unit=str(raw.get("unit", "") or ""),
            curve=curve,
        )


class EffectVariableDef(msgspec.Struct, frozen=True):
    """Named intermediate expression variable in an EffectProgramV3."""

    name: str
    expr: str

    def __post_init__(self) -> None:
        if not self.name.isidentifier() or self.name.startswith("_"):
            raise ValueError(f"Invalid EffectVariableDef name: {self.name!r}")


class EffectProgramV3(msgspec.Struct, frozen=True):
    """Bounded pure-expression effect program (`qascade.effect_program/v3` contract)."""

    kind: str = EFFECT_PROGRAM_KIND
    version: int = EFFECT_PROGRAM_VERSION
    name: str = ""
    macros: tuple[EffectMacroSpec, ...] = ()
    variables: tuple[EffectVariableDef, ...] = ()
    outputs: dict[str, str] = msgspec.field(default_factory=dict[str, str])
    intent: str = ""
    tags: tuple[str, ...] = ()
    extra: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])

    def __post_init__(self) -> None:
        if self.kind != EFFECT_PROGRAM_KIND or self.version != EFFECT_PROGRAM_VERSION:
            raise ValueError(f"Expected {EFFECT_PROGRAM_KIND}/v{EFFECT_PROGRAM_VERSION}")
        if self.macros:
            keys = tuple(m.key for m in self.macros)
            if not 3 <= len(keys) <= 5 or keys != VALID_MACRO_KEYS[: len(keys)]:
                raise ValueError(f"EffectProgramV3 macros must be contiguous macro_1..macro_k (3..5), got {keys}")
        if len(self.variables) > 16:
            raise ValueError("EffectProgramV3 supports at most 16 intermediate variables")
        invalid_ch = set(self.outputs) - set(PROGRAM_CHANNEL_CODES)
        if invalid_ch:
            raise ValueError(f"Unsupported EffectProgramV3 output channels: {sorted(invalid_ch)}")

    def to_legacy_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = dict(self.extra)
        out.update(
            {
                "kind": self.kind,
                "version": self.version,
                "name": self.name,
                "macros": [m.to_legacy_dict() for m in self.macros],
                "variables": [{"name": v.name, "expr": v.expr} for v in self.variables],
                "outputs": dict(self.outputs),
            }
        )
        if self.intent:
            out["intent"] = self.intent
        if self.tags:
            out["tags"] = list(self.tags)
        return out

    @classmethod
    def from_legacy_dict(cls, raw: dict[str, Any]) -> EffectProgramV3:
        known = {"kind", "version", "name", "macros", "variables", "outputs", "intent", "tags"}
        macros = tuple(
            EffectMacroSpec.from_legacy_dict(cast("dict[str, Any]", row))
            for row in (raw.get("macros") or ())
            if isinstance(row, dict)
        )
        variables = tuple(
            EffectVariableDef(
                name=str(cast("dict[str, Any]", row)["name"]),
                expr=str(cast("dict[str, Any]", row)["expr"]),
            )
            for row in (raw.get("variables") or ())
            if isinstance(row, dict) and "name" in row and "expr" in row
        )
        raw_outputs = raw.get("outputs")
        outputs = (
            {str(k): str(v) for k, v in cast("dict[str, Any]", raw_outputs).items()}
            if isinstance(raw_outputs, dict)
            else {}
        )
        extra = {str(k): v for k, v in raw.items() if k not in known}
        return cls(
            kind=str(raw.get("kind", EFFECT_PROGRAM_KIND)),
            version=int(raw.get("version", EFFECT_PROGRAM_VERSION)),
            name=str(raw.get("name", "")),
            macros=macros,
            variables=variables,
            outputs=outputs,
            intent=str(raw.get("intent", "") or ""),
            tags=tuple(str(t) for t in (raw.get("tags") or ())),
            extra=extra,
        )


class SignalChainStep(msgspec.Struct, frozen=True):
    """Single bounded DSP/modifier workshop node inside a ClipPostProgram."""

    kind: str
    params: dict[str, Any] = msgspec.field(default_factory=dict[str, Any])


class ClipPostProgram(msgspec.Struct, frozen=True):
    """Per-clip strict post-processing expression & optional signal chain."""

    name: str
    outputs: dict[str, str]
    reference_track: str = ""
    enabled: bool = True
    parameters: dict[str, float] = msgspec.field(default_factory=dict[str, float])
    precharge_ms: int | None = None
    intent: str = ""
    signal_chain: tuple[SignalChainStep, ...] = ()

    def __post_init__(self) -> None:
        if not 0 < len(self.name.strip()) <= 64:
            raise ValueError("ClipPostProgram.name must be 1..64 non-whitespace chars")
        if not self.outputs or (set(self.outputs) - set(PROGRAM_CHANNEL_CODES)):
            raise ValueError("ClipPostProgram.outputs must map valid PROGRAM_CHANNEL_CODES")
        if len(self.reference_track) > 128:
            raise ValueError("ClipPostProgram.reference_track exceeds 128 chars")
        if set(self.parameters) - set(VALID_POST_PARAM_KEYS):
            raise ValueError("ClipPostProgram.parameters keys must be param_1..param_5")
        for val in self.parameters.values():
            if not isfinite(val) or not -10000.0 <= val <= 10000.0:
                raise ValueError("ClipPostProgram parameter must be finite within [-10000, 10000]")
        if self.precharge_ms is not None and not 1 <= self.precharge_ms <= 5000:
            raise ValueError("ClipPostProgram.precharge_ms must be 1..5000")
        if len(self.intent) > 1024:
            raise ValueError("ClipPostProgram.intent exceeds 1024 chars")
        if self.signal_chain and len(self.outputs) != 1:
            raise ValueError("ClipPostProgram with signal_chain must bind exactly one output channel")

    def to_legacy_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "name": self.name.strip(),
            "outputs": dict(self.outputs),
            "reference_track": self.reference_track,
            "enabled": self.enabled,
            "parameters": dict(self.parameters),
        }
        if self.precharge_ms is not None:
            out["precharge_ms"] = self.precharge_ms
        if self.intent:
            out["intent"] = self.intent
        if self.signal_chain:
            out["signal_chain"] = [{"kind": s.kind, "params": dict(s.params)} for s in self.signal_chain]
        return out

    @classmethod
    def from_legacy_dict(cls, raw: dict[str, Any]) -> ClipPostProgram:
        steps = tuple(
            SignalChainStep(
                kind=str(cast("dict[str, Any]", row)["kind"]),
                params=dict(cast("dict[str, Any]", row).get("params") or {}),
            )
            for row in (raw.get("signal_chain") or ())
            if isinstance(row, dict) and "kind" in row
        )
        raw_lead = raw.get("precharge_ms")
        raw_outputs = raw.get("outputs")
        raw_params = raw.get("parameters")
        return cls(
            name=str(raw.get("name", "")),
            outputs=(
                {str(k): str(v) for k, v in cast("dict[str, Any]", raw_outputs).items()}
                if isinstance(raw_outputs, dict)
                else {}
            ),
            reference_track=str(raw.get("reference_track", "") or ""),
            enabled=bool(raw.get("enabled", True)),
            parameters=(
                {str(k): float(v) for k, v in cast("dict[str, Any]", raw_params).items()}
                if isinstance(raw_params, dict)
                else {}
            ),
            precharge_ms=int(raw_lead) if raw_lead is not None else None,
            intent=str(raw.get("intent", "") or ""),
            signal_chain=steps,
        )


class EffectPresetMeta(msgspec.Struct, frozen=True):
    """Uniform preset catalog descriptor across builtin, data, WGSL, ISF, and spatial presets."""

    preset_id: str
    name: str
    category: str = "通用/渐变"
    description: str = ""
    kind: str = "data"  # builtin | data | wgsl | isf | spatial
    channels: tuple[str, ...] = ("dimmer",)
    params: tuple[dict[str, Any], ...] = ()
    shader_source: str = ""
    waveform: str = "sine"
    tags: tuple[str, ...] = ()
    editions: tuple[str, ...] = ("std", "lab")

    def __post_init__(self) -> None:
        if not self.preset_id or self.preset_id.strip() != self.preset_id:
            raise ValueError("EffectPresetMeta.preset_id must be a trimmed non-empty string")


class ParameterEnvelope(msgspec.Struct, frozen=True):
    """Named reusable time-varying parameter automation envelope."""

    id: str
    name: str
    target_path: str = ""
    curve: CurveMapping = msgspec.field(default_factory=CurveMapping)
    min_value: float = 0.0
    max_value: float = 1.0
    enabled: bool = True
    loop: bool = False


# =============================================================================
# Strict Bounded AST Expression Sandbox Spec (Single Source of Truth)
# =============================================================================

STRICT_MAX_LEN: Final[int] = 4096
STRICT_MAX_EXPR_LEN: Final[int] = STRICT_MAX_LEN
STRICT_MAX_NODES: Final[int] = 256
STRICT_MAX_DEPTH: Final[int] = 16
STRICT_MAX_LITERALS: Final[int] = 32
STRICT_MAX_LITERAL_ABS: Final[float] = 1e6
STRICT_MAX_CALLS: Final[int] = 64
STRICT_MAX_POW_EXP: Final[int] = 8
STRICT_NOISE_MAX_ABS: Final[float] = 1e13

IDENT_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_]*$")
SCALAR_CONTEXT_NAMES: Final[frozenset[str]] = frozenset({"t", "n", "fps", "pi", "tau", "e"})
VECTOR_CONTEXT_NAMES: Final[frozenset[str]] = frozenset({"i", "u", "x", "y", "z", "nx", "ny", "nz"})
AUDIO_DEFAULTS: Final[dict[str, float]] = {
    "bpm": 120.0,
    "beat": 0.0,
    "energy": 0.0,
    "bass": 0.0,
    "mid": 0.0,
    "treble": 0.0,
    "onset": 0.0,
}
AUDIO_CONTEXT_NAMES: Final[frozenset[str]] = frozenset(AUDIO_DEFAULTS)
UNIVERSAL_PARAM_KEYS: Final[frozenset[str]] = frozenset(
    {
        "wings",
        "block_size",
        "wing_mirror",
        "wing_reverse",
        "effect_width",
        "phase_spread",
        "subset_delay_phase",
        "xy_envelope_source",
        "xy_envelope_gain",
        "route_mask_enabled",
    }
)
NATIVE_CHANNEL_PARAM_KEYS: Final[frozenset[str]] = frozenset({"ch_type", "ch", "channel", "target_channel"})
STRICT_CONSTANT_NAMES: Final[frozenset[str]] = frozenset({"pi", "tau", "e"})
STRICT_FUNCTION_NAMES: Final[frozenset[str]] = frozenset(
    {
        "sin",
        "cos",
        "tan",
        "atan2",
        "sqrt",
        "exp",
        "log",
        "abs",
        "floor",
        "ceil",
        "sign",
        "where",
        "minimum",
        "maximum",
        "clip",
        "noise",
        "roll",
        "gather",
        "vsum",
        "vmean",
        "vmin",
        "vmax",
    }
)
STRICT_FUNCTION_ARITY: Final[dict[str, int]] = {
    "sin": 1,
    "cos": 1,
    "tan": 1,
    "sqrt": 1,
    "exp": 1,
    "log": 1,
    "abs": 1,
    "floor": 1,
    "ceil": 1,
    "sign": 1,
    "noise": 1,
    "vsum": 1,
    "vmean": 1,
    "vmin": 1,
    "vmax": 1,
    "atan2": 2,
    "minimum": 2,
    "maximum": 2,
    "roll": 2,
    "gather": 2,
    "where": 3,
    "clip": 3,
}
GLYPH_NAMES: Final[frozenset[str]] = frozenset(
    {
        *(f"glyph_{chr(c)}" for c in range(ord("a"), ord("z") + 1)),
        *(f"glyph_{d}" for d in range(10)),
        "glyph_dash",
        "glyph_question",
    }
)
PATH_FIELDS: Final[frozenset[str]] = frozenset({"path_dist", "path_u", "trail_decay"})
PIXEL_FIELDS: Final[frozenset[str]] = frozenset(
    {
        "pixel_solid",
        "pixel_checker",
        "pixel_disc",
        "pixel_ring",
        "pixel_diamond",
        "pixel_cross",
    }
)
V3_CONTEXT: Final[frozenset[str]] = (
    frozenset(
        {
            "row",
            "col",
            "rows",
            "cols",
            "u2d",
            "v2d",
            "path_u",
            "order_u",
            "path_dist",
            "trail_decay",
            "beat_phase",
            *PIXEL_FIELDS,
        }
    )
    | GLYPH_NAMES
)
STRICT_ALLOWED_NODES: Final[tuple[type[ast.AST], ...]] = (
    ast.Expression,
    ast.BinOp,
    ast.UnaryOp,
    ast.BoolOp,
    ast.Compare,
    ast.IfExp,
    ast.Call,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.UAdd,
    ast.USub,
    ast.Not,
    ast.And,
    ast.Or,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
)


class UnsafeExpressionError(ValueError):
    """Expression validation or evaluation security error."""


class StrictExpressionError(UnsafeExpressionError):
    """Compile-time strict AST sandbox violation."""


class StrictEvalError(UnsafeExpressionError):
    """Runtime strict vector evaluation violation."""


def _check_delimiter_depth(src: str, max_depth: int, err_cls: type[Exception]) -> None:
    depth = 0
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type != tokenize.OP:
                continue
            if tok.string in ("(", "[", "{"):
                depth += 1
                if depth > max_depth:
                    raise err_cls(f"expression exceeds nesting depth {max_depth}")
            elif tok.string in (")", "]", "}"):
                depth = max(0, depth - 1)
    except (tokenize.TokenError, IndentationError):
        return


class _StrictAstValidator(ast.NodeVisitor):
    def __init__(self, allowed_names: frozenset[str], *, error_cls: type[Exception] = StrictExpressionError) -> None:
        self._names = allowed_names
        self._err = error_cls
        self._call_func_nodes: set[int] = set()
        self.nodes = 0
        self.literals = 0
        self.calls = 0
        self.depth = 0

    def generic_visit(self, node: ast.AST) -> None:
        self.nodes += 1
        if self.nodes > STRICT_MAX_NODES:
            raise self._err(f"expression exceeds {STRICT_MAX_NODES} nodes")
        self.depth += 1
        if self.depth > STRICT_MAX_DEPTH:
            raise self._err(f"expression exceeds depth {STRICT_MAX_DEPTH}")
        try:
            if not isinstance(node, STRICT_ALLOWED_NODES):
                raise self._err(f"strict mode forbids: {type(node).__name__}")
            super().generic_visit(node)
        finally:
            self.depth -= 1

    def visit_Constant(self, node: ast.Constant) -> None:
        self.generic_visit(node)
        v = node.value
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise self._err(f"only numeric literals allowed, got: {type(v).__name__}")
        self.literals += 1
        if self.literals > STRICT_MAX_LITERALS:
            raise self._err(f"expression exceeds {STRICT_MAX_LITERALS} numeric literals")
        if not math.isfinite(float(v)) or abs(float(v)) > STRICT_MAX_LITERAL_ABS:
            raise self._err(f"numeric literal out of range: {v!r}")

    def visit_Name(self, node: ast.Name) -> None:
        self.generic_visit(node)
        if id(node) in self._call_func_nodes:
            return
        if node.id.startswith("_") or node.id in STRICT_FUNCTION_NAMES or node.id not in self._names:
            raise self._err(f"Name is not allowed: {node.id}")

    def visit_Call(self, node: ast.Call) -> None:
        self.calls += 1
        if self.calls > STRICT_MAX_CALLS:
            raise self._err(f"expression exceeds {STRICT_MAX_CALLS} function calls")
        if node.keywords:
            raise self._err("keyword arguments are not allowed")
        if not isinstance(node.func, ast.Name) or node.func.id not in STRICT_FUNCTION_NAMES:
            raise self._err("only whitelisted vector functions are callable")
        expected_arity = STRICT_FUNCTION_ARITY[node.func.id]
        if len(node.args) != expected_arity:
            raise self._err(f"function '{node.func.id}' expects {expected_arity} argument(s), got {len(node.args)}")
        self._call_func_nodes.add(id(node.func))
        try:
            self.generic_visit(node)
        finally:
            self._call_func_nodes.discard(id(node.func))

    def visit_BinOp(self, node: ast.BinOp) -> None:
        if isinstance(node.op, ast.Pow) and not (
            isinstance(node.right, ast.Constant)
            and isinstance(node.right.value, int)
            and not isinstance(node.right.value, bool)
            and abs(node.right.value) <= STRICT_MAX_POW_EXP
        ):
            raise self._err(f"power exponent must be an integer constant with |e| <= {STRICT_MAX_POW_EXP}")
        self.generic_visit(node)


def validate_strict_ast(
    expr: str,
    allowed_names: Collection[str],
    *,
    error_cls: type[Exception] = StrictExpressionError,
    check_delimiter_depth: bool = True,
) -> tuple[str, ast.Expression, int]:
    """Parse and sandbox-verify a pure numeric expression without `eval()` or `compile()`."""
    src = str(expr or "").strip()
    if not src:
        raise error_cls("expression is empty")
    if len(src) > STRICT_MAX_LEN:
        raise error_cls(f"expression exceeds {STRICT_MAX_LEN} chars")
    if check_delimiter_depth:
        _check_delimiter_depth(src, STRICT_MAX_DEPTH, error_cls)
    try:
        tree = ast.parse(src, mode="eval")
    except SyntaxError as exc:
        raise error_cls(f"invalid expression syntax: {exc.msg}") from None
    except (RecursionError, MemoryError):
        raise error_cls("expression nesting exceeds safe parser depth") from None
    allowed = (frozenset(allowed_names) - STRICT_FUNCTION_NAMES) | STRICT_CONSTANT_NAMES
    validator = _StrictAstValidator(allowed, error_cls=error_cls)
    validator.visit(tree)
    return src, tree, validator.nodes


__all__ = [
    "AUDIO_CONTEXT_NAMES",
    "AUDIO_DEFAULTS",
    "EFFECT_PROGRAM_KIND",
    "EFFECT_PROGRAM_VERSION",
    "GLYPH_NAMES",
    "IDENT_RE",
    "MAX_POST_WORK_UNITS",
    "NATIVE_CHANNEL_PARAM_KEYS",
    "PATH_FIELDS",
    "PIXEL_FIELDS",
    "SCALAR_CONTEXT_NAMES",
    "STRICT_ALLOWED_NODES",
    "STRICT_CONSTANT_NAMES",
    "STRICT_FUNCTION_ARITY",
    "STRICT_FUNCTION_NAMES",
    "STRICT_MAX_CALLS",
    "STRICT_MAX_DEPTH",
    "STRICT_MAX_EXPR_LEN",
    "STRICT_MAX_LEN",
    "STRICT_MAX_LITERALS",
    "STRICT_MAX_LITERAL_ABS",
    "STRICT_MAX_NODES",
    "STRICT_MAX_POW_EXP",
    "STRICT_NOISE_MAX_ABS",
    "UNIVERSAL_PARAM_KEYS",
    "V3_CONTEXT",
    "VALID_MACRO_KEYS",
    "VALID_POST_PARAM_KEYS",
    "VECTOR_CONTEXT_NAMES",
    "ClipPostProgram",
    "CurveMapping",
    "CurvePoint",
    "EffectMacroSpec",
    "EffectPresetMeta",
    "EffectProgramV3",
    "EffectVariableDef",
    "ParameterEnvelope",
    "SignalChainStep",
    "StrictEvalError",
    "StrictExpressionError",
    "UnsafeExpressionError",
    "validate_strict_ast",
]
