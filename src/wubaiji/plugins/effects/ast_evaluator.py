"""Bounded pure-AST validator and evaluator for EffectProgramV3, v2 iteration, and ClipPostProgram.

Zero eval()/compile(), zero Qt imports, zero IO, 100% sandbox parity with
`golden_baselines/contracts/effect_v3_and_clip_post_ast_vectors.json`.
"""

from __future__ import annotations

import ast
import functools
import importlib
import math
import operator
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Final, cast

import msgspec
import numpy as np

from wubaiji.domain.effects import (
    AUDIO_CONTEXT_NAMES,
    AUDIO_DEFAULTS,
    EFFECT_PROGRAM_KIND,
    EFFECT_PROGRAM_VERSION,
    GLYPH_NAMES,
    IDENT_RE,
    NATIVE_CHANNEL_PARAM_KEYS,
    PATH_FIELDS,
    PIXEL_FIELDS,
    SCALAR_CONTEXT_NAMES,
    STRICT_ALLOWED_NODES,
    STRICT_CONSTANT_NAMES,
    STRICT_FUNCTION_ARITY,
    STRICT_FUNCTION_NAMES,
    STRICT_MAX_CALLS,
    STRICT_MAX_DEPTH,
    STRICT_MAX_EXPR_LEN,
    STRICT_MAX_LEN,
    STRICT_MAX_LITERAL_ABS,
    STRICT_MAX_LITERALS,
    STRICT_MAX_NODES,
    STRICT_MAX_POW_EXP,
    STRICT_NOISE_MAX_ABS,
    UNIVERSAL_PARAM_KEYS,
    V3_CONTEXT,
    VALID_MACRO_KEYS,
    VECTOR_CONTEXT_NAMES,
    ClipPostProgram,
    EffectProgramV3,
    StrictEvalError,
    StrictExpressionError,
    UnsafeExpressionError,
    validate_strict_ast,
)
from wubaiji.domain.enums import PROGRAM_CHANNEL_CODES

# -----------------------------------------------------------------------------
# Program Budget Constants & Glyph Bitmaps
# -----------------------------------------------------------------------------

MAX_PROGRAM_PARAMS: Final[int] = 16
MAX_PROGRAM_VARIABLES: Final[int] = 16
MAX_PROGRAM_N: Final[int] = 4096
MAX_PROGRAM_V3_N: Final[int] = 8192
MAX_PROGRAM_WORK_NODE_UNITS: Final[int] = 32_000_000
MAX_ITERATION_STATES: Final[int] = 8
MAX_ITERATION_STEPS: Final[int] = 256
MAX_ITERATION_VARIABLES: Final[int] = 32
MIN_ITERATION_DT: Final[float] = 0.001
MAX_ITERATION_DT: Final[float] = 10.0
MAX_STATE_MAGNITUDE: Final[float] = 1e30

_IDENT_RE = IDENT_RE
_VALID_CHANNELS: Final[frozenset[str]] = frozenset(PROGRAM_CHANNEL_CODES)
_AUDIO_FRAME_SOURCES: Final[dict[str, str]] = {
    "energy": "rms",
    "bass": "low",
    "mid": "mid",
    "treble": "high",
    "beat": "beat_phase",
    "onset": "onset_strength",
    "bpm": "bpm",
}
_UNIVERSAL_PARAM_KEYS = UNIVERSAL_PARAM_KEYS
_V2_RESERVED_NAMES: Final[frozenset[str]] = frozenset({"k", "sim_t", "frame_t", "dt"})
_NATIVE_CHANNEL_PARAM_KEYS = NATIVE_CHANNEL_PARAM_KEYS

# 5x7 pixel glyphs
_GLYPH_ROWS: Final[dict[str, tuple[int, ...]]] = {
    "a": (14, 17, 17, 31, 17, 17, 17),
    "b": (30, 17, 17, 30, 17, 17, 30),
    "c": (14, 17, 16, 16, 16, 17, 14),
    "d": (30, 17, 17, 17, 17, 17, 30),
    "e": (31, 16, 16, 30, 16, 16, 31),
    "f": (31, 16, 16, 30, 16, 16, 16),
    "g": (14, 17, 16, 23, 17, 17, 15),
    "h": (17, 17, 17, 31, 17, 17, 17),
    "i": (14, 4, 4, 4, 4, 4, 14),
    "j": (7, 2, 2, 2, 18, 18, 12),
    "k": (17, 18, 20, 24, 20, 18, 17),
    "l": (16, 16, 16, 16, 16, 16, 31),
    "m": (17, 27, 21, 21, 17, 17, 17),
    "n": (17, 25, 21, 19, 17, 17, 17),
    "o": (14, 17, 17, 17, 17, 17, 14),
    "p": (30, 17, 17, 30, 16, 16, 16),
    "q": (14, 17, 17, 17, 21, 18, 13),
    "r": (30, 17, 17, 30, 20, 18, 17),
    "s": (15, 16, 16, 14, 1, 1, 30),
    "t": (31, 4, 4, 4, 4, 4, 4),
    "u": (17, 17, 17, 17, 17, 17, 14),
    "v": (17, 17, 17, 17, 17, 10, 4),
    "w": (17, 17, 17, 21, 21, 27, 17),
    "x": (17, 17, 10, 4, 10, 17, 17),
    "y": (17, 17, 10, 4, 4, 4, 4),
    "z": (31, 1, 2, 4, 8, 16, 31),
    "0": (14, 17, 19, 21, 25, 17, 14),
    "1": (4, 12, 4, 4, 4, 4, 14),
    "2": (14, 17, 1, 2, 4, 8, 31),
    "3": (30, 1, 1, 14, 1, 1, 30),
    "4": (2, 6, 10, 18, 31, 2, 2),
    "5": (31, 16, 16, 30, 1, 1, 30),
    "6": (14, 16, 16, 30, 17, 17, 14),
    "7": (31, 1, 2, 4, 8, 8, 8),
    "8": (14, 17, 17, 14, 17, 17, 14),
    "9": (14, 17, 17, 15, 1, 1, 14),
    "dash": (0, 0, 0, 14, 0, 0, 0),
    "question": (14, 17, 1, 2, 4, 0, 4),
}
_GLYPHS: Final[dict[str, np.ndarray]] = {
    f"glyph_{key}": np.asarray(rows, dtype=np.uint8) for key, rows in _GLYPH_ROWS.items()
}
_SHAPE_FIELDS: Final[frozenset[str]] = PIXEL_FIELDS - {"pixel_solid", "pixel_checker"}
_X_FIELDS: Final[frozenset[str]] = (
    frozenset({"nx", "col", "cols", "u2d", "pixel_checker"}) | _SHAPE_FIELDS | GLYPH_NAMES
)
_Y_FIELDS: Final[frozenset[str]] = (
    frozenset({"ny", "row", "rows", "v2d", "pixel_checker"}) | _SHAPE_FIELDS | GLYPH_NAMES
)


class ProgramInvalidError(ValueError):
    """Schema or semantic program validation failure."""


class ProgramEvalError(RuntimeError):
    """Program evaluation failure (budget, shape, non-finite, domain)."""


def _strict_vec(v: Any, what: str) -> np.ndarray:
    arr = np.asarray(v, dtype=np.float64)
    if arr.ndim != 1 or arr.size == 0:
        raise StrictEvalError(f"{what}: expects a non-empty 1-D vector, got shape {arr.shape}")
    if not bool(np.all(np.isfinite(arr))):
        raise StrictEvalError(f"{what}: non-finite values")
    return arr


def _strict_shift(s: Any, m: int) -> int:
    if isinstance(s, bool) or not isinstance(s, (int, float, np.integer, np.floating)):
        raise StrictEvalError(f"roll shift must be an integer, got {type(s).__name__}")
    f = float(s)
    if not math.isfinite(f) or not float(f).is_integer():
        raise StrictEvalError(f"roll shift must be an integer, got {s!r}")
    return int(f) % m


def _strict_roll(v: Any, s: Any) -> np.ndarray:
    a = _strict_vec(v, "roll")
    return np.roll(a, _strict_shift(s, int(a.size)))


def _strict_gather(v: Any, idx: Any) -> np.ndarray:
    a = _strict_vec(v, "gather")
    j = _strict_vec(idx, "gather index")
    if j.size != a.size:
        raise StrictEvalError(f"gather index length {j.size} != vector length {a.size}")
    if not bool(np.all(np.abs(j) <= 1e15)):
        raise StrictEvalError("gather index magnitude out of supported range")
    return a[j.astype(np.int64) % int(a.size)]


def _make_reduction(name: str, fn: Callable[[np.ndarray], Any]) -> Callable[[Any], float]:
    def _red(v: Any) -> float:
        return float(fn(_strict_vec(v, name)))

    return _red


def strict_noise(v: Any) -> np.ndarray:
    """Deterministic splitmix64 pseudo-random [0, 1) matching legacy `strict_noise` bit-for-bit."""
    a = np.asarray(v, dtype=np.float64)
    if not bool(np.all(np.isfinite(a))):
        raise StrictEvalError(f"noise input must be finite, got {v!r}")
    k = np.floor(a * 100000.0)
    if not bool(np.all(np.abs(k) <= STRICT_NOISE_MAX_ABS * 100000.0)):
        raise StrictEvalError(f"noise input out of supported range (|v| <= {STRICT_NOISE_MAX_ABS:g})")
    u = k.astype(np.int64).view(np.uint64)
    with np.errstate(over="ignore"):
        u = (u ^ (u >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        u = (u ^ (u >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
        u = u ^ (u >> np.uint64(31))
    return (u & np.uint64(0xFFFFFFFF)).astype(np.float64) / 4294967296.0


_STRICT_CONSTANTS: Final[dict[str, float]] = {"pi": math.pi, "tau": math.tau, "e": math.e}

_STRICT_FUNCTION_TABLE: Final[dict[str, Callable[..., Any]]] = {
    "sin": np.sin,
    "cos": np.cos,
    "tan": np.tan,
    "atan2": np.arctan2,
    "sqrt": np.sqrt,
    "exp": np.exp,
    "log": np.log,
    "abs": np.abs,
    "floor": np.floor,
    "ceil": np.ceil,
    "sign": np.sign,
    "where": np.where,
    "minimum": np.minimum,
    "maximum": np.maximum,
    "clip": np.clip,
    "noise": strict_noise,
    "roll": _strict_roll,
    "gather": _strict_gather,
    "vsum": _make_reduction("vsum", np.sum),
    "vmean": _make_reduction("vmean", np.mean),
    "vmin": _make_reduction("vmin", np.min),
    "vmax": _make_reduction("vmax", np.max),
}

_BINARY_OPS: Final[dict[type[ast.operator], Callable[[Any, Any], Any]]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}

_COMPARE_OPS: Final[dict[type[ast.cmpop], Callable[[Any, Any], Any]]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}


def _floatize_strict_constants(tree: ast.Expression) -> None:
    parent: dict[int, ast.AST] = {}
    for p in ast.walk(tree):
        for c in ast.iter_child_nodes(p):
            parent[id(c)] = p
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, int) and not isinstance(node.value, bool):
            p = parent.get(id(node))
            if isinstance(p, ast.BinOp) and isinstance(p.op, ast.Pow) and p.right is node:
                continue
            node.value = float(node.value)


class StrictExpression:
    """Validated bounded pure-AST expression (zero eval/compile)."""

    def __init__(self, source: str, tree: ast.Expression, node_count: int) -> None:
        self.source = source
        self.tree = tree
        self.node_count = node_count


def compile_strict_expression(expr: str, names: frozenset[str] | set[str] | Sequence[str]) -> StrictExpression:
    """Parse and validate a strict expression without Python eval/compile."""
    src, tree, node_count = validate_strict_ast(expr, names, error_cls=StrictExpressionError)
    _floatize_strict_constants(tree)
    return StrictExpression(src, tree, node_count)


def _eval_strict_expression(node: ast.Expression, env: Mapping[str, Any]) -> Any:
    return _eval_strict_node(node.body, env)


def _eval_strict_constant(node: ast.Constant, _env: Mapping[str, Any]) -> Any:
    return node.value


def _eval_strict_name(node: ast.Name, env: Mapping[str, Any]) -> Any:
    if node.id.startswith("_") or node.id in STRICT_FUNCTION_NAMES or node.id not in env:
        raise StrictExpressionError(f"Name is not allowed: {node.id}")
    return env[node.id]


def _eval_strict_unary(node: ast.UnaryOp, env: Mapping[str, Any]) -> Any:
    val = _eval_strict_node(node.operand, env)
    if isinstance(node.op, ast.USub):
        return -val
    if isinstance(node.op, ast.UAdd):
        return +val
    if isinstance(node.op, ast.Not):
        return not val
    raise StrictExpressionError(f"Unsupported unary operator: {type(node.op).__name__}")


def _eval_strict_binop(node: ast.BinOp, env: Mapping[str, Any]) -> Any:
    left = _eval_strict_node(node.left, env)
    right = _eval_strict_node(node.right, env)
    if isinstance(node.op, ast.Pow):
        base = float(left) if isinstance(left, int) and not isinstance(left, bool) else left
        if not (isinstance(right, int) and not isinstance(right, bool) and abs(right) <= STRICT_MAX_POW_EXP):
            raise StrictExpressionError("power exponent out of strict bounds")
        return base**right
    fn = _BINARY_OPS.get(type(node.op))
    if fn is None:
        raise StrictExpressionError(f"Unsupported binary operator: {type(node.op).__name__}")
    return fn(left, right)


def _eval_strict_boolop(node: ast.BoolOp, env: Mapping[str, Any]) -> Any:
    is_and = isinstance(node.op, ast.And)
    val: Any = bool(is_and)
    for item in node.values:
        val = _eval_strict_node(item, env)
        if (not val) if is_and else bool(val):
            return val
    return val


def _eval_strict_compare(node: ast.Compare, env: Mapping[str, Any]) -> Any:
    left = _eval_strict_node(node.left, env)
    for op, comp in zip(node.ops, node.comparators, strict=True):
        right = _eval_strict_node(comp, env)
        fn = _COMPARE_OPS.get(type(op))
        if fn is None:
            raise StrictExpressionError(f"Unsupported comparator: {type(op).__name__}")
        res = fn(left, right)
        if len(node.ops) == 1:
            return res
        if not res:
            return False
        left = right
    return True


def _eval_strict_ifexp(node: ast.IfExp, env: Mapping[str, Any]) -> Any:
    branch = node.body if _eval_strict_node(node.test, env) else node.orelse
    return _eval_strict_node(branch, env)


def _eval_strict_call(node: ast.Call, env: Mapping[str, Any]) -> Any:
    if node.keywords or not isinstance(node.func, ast.Name):
        raise StrictExpressionError("only whitelisted vector functions are callable")
    fn_name = node.func.id
    expected_arity = STRICT_FUNCTION_ARITY.get(fn_name)
    fn = _STRICT_FUNCTION_TABLE.get(fn_name)
    if expected_arity is None or not callable(fn):
        raise StrictExpressionError(f"Function is not allowed: {fn_name}")
    if len(node.args) != expected_arity:
        raise StrictExpressionError(f"function '{fn_name}' expects {expected_arity} argument(s), got {len(node.args)}")
    args = [_eval_strict_node(arg, env) for arg in node.args]
    return fn(*args)


_STRICT_NODE_EVALUATORS: Final[dict[type[ast.AST], Callable[[Any, Mapping[str, Any]], Any]]] = {
    ast.Expression: _eval_strict_expression,
    ast.Constant: _eval_strict_constant,
    ast.Name: _eval_strict_name,
    ast.UnaryOp: _eval_strict_unary,
    ast.BinOp: _eval_strict_binop,
    ast.BoolOp: _eval_strict_boolop,
    ast.Compare: _eval_strict_compare,
    ast.IfExp: _eval_strict_ifexp,
    ast.Call: _eval_strict_call,
}


def _eval_strict_node(node: ast.AST, env: Mapping[str, Any]) -> Any:
    evaluator = _STRICT_NODE_EVALUATORS.get(type(node))
    if evaluator is None:
        raise StrictExpressionError(f"Unsupported expression element: {type(node).__name__}")
    return evaluator(node, env)


def eval_strict_expression(sexpr: StrictExpression, variables: Mapping[str, Any]) -> Any:
    """Evaluate a compiled StrictExpression against explicit safe variables."""
    for key in variables:
        if key in STRICT_FUNCTION_NAMES or key in _STRICT_CONSTANTS or str(key).startswith("_"):
            raise StrictExpressionError(f"variable shadows builtin: {key}")
    env: dict[str, Any] = dict(_STRICT_CONSTANTS)
    env.update(variables)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        return _eval_strict_node(sexpr.tree, env)


# -----------------------------------------------------------------------------
# Spatial & Context Builders (v1/v2/v3)
# -----------------------------------------------------------------------------


def _norm_axis(vals: list[float], have: list[bool]) -> list[float]:
    present = [v for v, h in zip(vals, have, strict=True) if h]
    if not present:
        return [0.5] * len(vals)
    lo, hi = min(present), max(present)
    if hi - lo < 1e-9:
        return [0.5 for _ in have]
    return [((v - lo) / (hi - lo)) if h else 0.5 for v, h in zip(vals, have, strict=True)]


def _fixture_position(row: Mapping[str, Any], key: str) -> tuple[float, bool]:
    raw = row.get(key)
    try:
        value = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0.0, False
    return (value, True) if math.isfinite(value) else (0.0, False)


def _checked_vector(name: str, val: Any, n: int) -> float | np.ndarray:
    arr = np.asarray(val, dtype=np.float64)
    if arr.shape == ():
        v = float(arr)
        if not math.isfinite(v):
            raise ProgramEvalError(f"{name}: non-finite value")
        return v
    if arr.ndim != 1 or arr.shape[0] != n:
        raise ProgramEvalError(f"{name}: expected scalar or length-{n} vector, got shape {arr.shape}")
    if not bool(np.all(np.isfinite(arr))):
        raise ProgramEvalError(f"{name}: non-finite values (strict contract)")
    return arr


def _sample_glyphs(u: np.ndarray, v: np.ndarray, names: set[str]) -> dict[str, np.ndarray]:
    if not names:
        return {}
    cols = np.clip(np.asarray(u * 5, dtype=np.intp), 0, 4)
    rows = np.clip(np.asarray(v * 7, dtype=np.intp), 0, 6)
    mask = 1 << (4 - cols)
    return {name: ((_GLYPHS[name][rows] & mask) != 0).astype(float) for name in names}


def _build_v3_geom(
    fields: frozenset[str],
    ids: list[str],
    positions: Mapping[str, Any],
) -> dict[str, Any]:
    normalized = {axis for axis, fset in (("x", _X_FIELDS), ("y", _Y_FIELDS), ("z", {"nz"})) if fields & fset}
    raw_axes = set("xyz") if fields & PATH_FIELDS else set("xyz") & fields
    axes = raw_axes | normalized
    rows = [positions.get(fid, {}) if isinstance(positions.get(fid), Mapping) else {} for fid in ids] if axes else []
    geom: dict[str, Any] = {}
    for axis in axes:
        pairs = [_fixture_position(row, f"pos_{axis}") for row in rows]
        vals = [p[0] for p in pairs]
        present = [p[1] for p in pairs]
        geom[axis] = np.asarray(vals, dtype=float)
        if axis in normalized:
            geom[f"n{axis}"] = np.asarray(_norm_axis(vals, present), dtype=float)
    if fields & ({"i", "u", "order_u"} | PATH_FIELDS):
        idx_arr = np.arange(len(ids), dtype=float)
        geom["i"] = idx_arr
        geom["u"] = idx_arr / max(1, len(ids) - 1)
    return geom


def _populate_v3_grid_fields(
    fields: frozenset[str],
    ids: list[str],
    geom: dict[str, Any],
    spatial: dict[str, Any],
) -> None:
    if fields & {"row", "rows", "pixel_checker"}:
        _, row_inv = np.unique(np.round(geom["ny"], decimals=5), return_inverse=True)
        spatial["row"] = row_inv.astype(float)
        spatial["rows"] = float(max(1, int(row_inv.max()) + 1 if row_inv.size else 1))
    if fields & {"col", "cols", "pixel_checker"}:
        _, col_inv = np.unique(np.round(geom["nx"], decimals=5), return_inverse=True)
        spatial["col"] = col_inv.astype(float)
        spatial["cols"] = float(max(1, int(col_inv.max()) + 1 if col_inv.size else 1))
    if "pixel_checker" in fields:
        spatial["pixel_checker"] = (spatial["row"] + spatial["col"]) % 2
    if "pixel_solid" in fields:
        spatial["pixel_solid"] = np.ones(len(ids))


def _populate_v3_shape_fields(fields: frozenset[str], geom: dict[str, Any], spatial: dict[str, Any]) -> None:
    if fields & _SHAPE_FIELDS:
        dx = np.abs(geom["nx"] - 0.5)
        dy = np.abs(geom["ny"] - 0.5)
        rad = dx**2 + dy**2
        if "pixel_disc" in fields:
            spatial["pixel_disc"] = (rad <= 0.25).astype(float)
        if "pixel_ring" in fields:
            spatial["pixel_ring"] = ((rad >= 0.1) & (rad <= 0.25)).astype(float)
        if "pixel_diamond" in fields:
            spatial["pixel_diamond"] = ((dx + dy) <= 0.5).astype(float)
        if "pixel_cross" in fields:
            spatial["pixel_cross"] = ((dx <= 0.1) | (dy <= 0.1)).astype(float)
    if fields & GLYPH_NAMES:
        spatial.update(_sample_glyphs(geom["nx"], geom["ny"], set(fields & GLYPH_NAMES)))


def _build_v3_spatial_context(
    fields: frozenset[str],
    ids: list[str],
    positions: Mapping[str, Any],
    params: Mapping[str, Any],
    t: float,
    beat: float,
) -> dict[str, Any]:
    geom = _build_v3_geom(fields, ids, positions)
    spatial: dict[str, Any] = {}
    _populate_v3_grid_fields(fields, ids, geom, spatial)
    if fields & PATH_FIELDS:
        coords = np.column_stack((geom["x"], geom["y"], geom["z"]))
        dist = np.concatenate((np.zeros(1), np.linalg.norm(np.diff(coords, axis=0), axis=1)))[: len(ids)]
        dist = np.cumsum(dist)
        path = dist / dist[-1] if len(dist) and dist[-1] > 0 else geom["u"]
        phases = params.get("_matrix_coords")
        if isinstance(phases, Mapping):
            path = np.asarray([phases.get(fid, ph) for fid, ph in zip(ids, path, strict=True)], dtype=float)
        spatial["path_dist"] = dist
        spatial["path_u"] = path
    if "order_u" in fields:
        spatial["order_u"] = geom["u"]
    if "u2d" in fields:
        spatial["u2d"] = geom["nx"]
    if "v2d" in fields:
        spatial["v2d"] = geom["ny"]
    _populate_v3_shape_fields(fields, geom, spatial)
    if "beat_phase" in fields:
        spatial["beat_phase"] = beat
    if "trail_decay" in fields:
        spatial["trail_decay"] = np.exp(-4.0 * ((t - spatial["path_u"]) % 1.0))
    return {**geom, **spatial}


# -----------------------------------------------------------------------------
# Compiled Program & Evaluator (v1 / v2 / v3)
# -----------------------------------------------------------------------------


class _ParamSpecNormalized(msgspec.Struct, frozen=True):
    key: str
    ptype: str
    default: float
    min_val: float
    max_val: float


class CompiledEffectProgram(msgspec.Struct, frozen=True):
    """Compiled bounded effect program ready for zero-parse per-frame evaluation."""

    version: int
    name: str
    params: tuple[_ParamSpecNormalized, ...]
    var_exprs: tuple[tuple[str, StrictExpression], ...]
    out_exprs: tuple[tuple[str, StrictExpression], ...]
    fields: frozenset[str]
    uses_implicit_speed: bool
    iteration: dict[str, Any] | None = None
    iter_steps_expr: StrictExpression | None = None
    iter_init_exprs: tuple[tuple[str, StrictExpression], ...] = ()
    iter_var_exprs: tuple[tuple[str, StrictExpression], ...] = ()
    iter_update_exprs: tuple[tuple[str, StrictExpression], ...] = ()
    frozen_lets: frozenset[str] = frozenset()
    native_program: Any | None = None
    native_version: int = 0


def _load_native_expr_module() -> Any | None:
    try:
        core = importlib.import_module("_wubaiji_core")
    except ImportError:
        return None
    return getattr(core, "expr", None)


def _compile_native_effect(
    raw_dict: Mapping[str, Any],
    version: int,
    iteration: Mapping[str, Any] | None,
) -> tuple[Any | None, int]:
    if version not in (2, 3):
        return None, 0
    if version == 2 and iteration is not None and str(iteration.get("overflow", "error")) == "loop":
        return None, 0
    expr_mod = _load_native_expr_module()
    if expr_mod is None:
        return None, 0
    try:
        payload = msgspec.json.encode(dict(raw_dict))
        cls = expr_mod.CompiledEffectV3 if version == 3 else expr_mod.CompiledEffectV2
        return cls.compile(payload), version
    except (TypeError, ValueError, msgspec.EncodeError):
        return None, 0


@functools.lru_cache(maxsize=256)
def _compile_native_clip_post(payload: bytes) -> Any | None:
    expr_mod = _load_native_expr_module()
    if expr_mod is None:
        return None
    try:
        return expr_mod.CompiledClipPost.compile(payload)
    except (TypeError, ValueError):
        return None


def _as_num(v: Any, msg: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ProgramInvalidError(f"{msg}: expected number, got {type(v).__name__}")
    f = float(v)
    if not math.isfinite(f):
        raise ProgramInvalidError(f"{msg}: non-finite value {v!r}")
    return f


def _coerce_param_value(ptype: str, lo: float, hi: float, raw: Any, what: str) -> float:
    if ptype == "bool":
        if isinstance(raw, bool):
            return 1.0 if raw else 0.0
        if isinstance(raw, (int, float)) and float(raw) in (0.0, 1.0):
            return float(raw)
        raise ProgramInvalidError(f"{what}: bool param expects true/false/0/1, got {raw!r}")
    f = _as_num(raw, what)
    if ptype == "int" and not float(f).is_integer():
        raise ProgramInvalidError(f"{what}: int param expects an integer, got {raw!r}")
    if not (lo <= f <= hi):
        raise ProgramInvalidError(f"{what}: value {f:g} outside declared range [{lo:g}, {hi:g}]")
    return f


def _reserved_names(v2: bool) -> frozenset[str]:
    base = (
        SCALAR_CONTEXT_NAMES
        | VECTOR_CONTEXT_NAMES
        | frozenset(AUDIO_DEFAULTS)
        | STRICT_FUNCTION_NAMES
        | _UNIVERSAL_PARAM_KEYS
    )
    return base | _V2_RESERVED_NAMES | _NATIVE_CHANNEL_PARAM_KEYS if v2 else base


def _referenced_names(expressions: Sequence[tuple[str, StrictExpression]]) -> frozenset[str]:
    return frozenset(node.id for _, sexpr in expressions for node in ast.walk(sexpr.tree) if isinstance(node, ast.Name))


def _validate_and_normalize_params(
    raw_params: Any,
    *,
    is_v3: bool,
    reserved: frozenset[str],
) -> tuple[_ParamSpecNormalized, ...]:
    if not isinstance(raw_params, list):
        raise ProgramInvalidError("program params/macros must be a list")
    if is_v3:
        if not 3 <= len(raw_params) <= 5:
            raise ProgramInvalidError("v3 macros must be ordered macro_1 through macro_3, macro_4 or macro_5")
    elif len(raw_params) > MAX_PROGRAM_PARAMS:
        raise ProgramInvalidError(f"program exceeds {MAX_PROGRAM_PARAMS} parameters")
    out: list[_ParamSpecNormalized] = []
    seen: set[str] = set()
    for idx, item in enumerate(raw_params):
        if not isinstance(item, Mapping):
            raise ProgramInvalidError("parameter entry must be an object")
        key = str(item.get("key", ""))
        if is_v3 and key != VALID_MACRO_KEYS[idx]:
            raise ProgramInvalidError("v3 macros must be ordered macro_1 through macro_3, macro_4 or macro_5")
        if not _IDENT_RE.fullmatch(key) or key in reserved or key in seen:
            raise ProgramInvalidError(f"invalid or reserved parameter key: {key!r}")
        seen.add(key)
        ptype = str(item.get("type", "float"))
        if ptype not in ("float", "int", "bool"):
            raise ProgramInvalidError(f"unsupported param type: {ptype!r}")
        lo = _as_num(item.get("min_val", item.get("min", 0.0)), f"param {key} min_val")
        hi = _as_num(item.get("max_val", item.get("max", 1.0)), f"param {key} max_val")
        if hi < lo:
            raise ProgramInvalidError(f"param {key}: max_val < min_val")
        default_raw = item.get("default", item.get("default_value", lo))
        default = _coerce_param_value(ptype, lo, hi, default_raw, f"param {key} default")
        out.append(_ParamSpecNormalized(key=key, ptype=ptype, default=default, min_val=lo, max_val=hi))
    return tuple(out)


def _parse_program_header(raw: EffectProgramV3 | Mapping[str, Any]) -> tuple[dict[str, Any], int, str]:
    if isinstance(raw, EffectProgramV3):
        raw_dict = raw.to_legacy_dict()
    elif isinstance(raw, Mapping):
        raw_dict = dict(raw)
    else:
        raise ProgramInvalidError("program must be an EffectProgramV3 or mapping")

    kind = raw_dict.get("kind", EFFECT_PROGRAM_KIND)
    if kind != EFFECT_PROGRAM_KIND:
        raise ProgramInvalidError(f"unsupported kind: {kind!r}")
    version = raw_dict.get("version", EFFECT_PROGRAM_VERSION)
    if type(version) is not int or version not in (1, 2, 3):
        raise ProgramInvalidError(f"unsupported version: {version!r}")
    name = str(raw_dict.get("name", "")).strip()
    if not name or len(name) > 64:
        raise ProgramInvalidError("program name must be 1..64 chars")
    return raw_dict, version, name


def _compile_var_exprs(
    raw_vars: Any,
    names: frozenset[str],
) -> tuple[list[tuple[str, StrictExpression]], frozenset[str]]:
    if not isinstance(raw_vars, list) or len(raw_vars) > MAX_PROGRAM_VARIABLES:
        raise ProgramInvalidError(f"program supports at most {MAX_PROGRAM_VARIABLES} variables")
    var_exprs: list[tuple[str, StrictExpression]] = []
    for v_item in raw_vars:
        if not isinstance(v_item, Mapping):
            raise ProgramInvalidError("variable must be an object")
        vname = str(v_item.get("name", ""))
        if not _IDENT_RE.fullmatch(vname) or vname in names:
            raise ProgramInvalidError(f"invalid or duplicate variable name: {vname!r}")
        try:
            sexpr = compile_strict_expression(str(v_item.get("expr", "")), names)
        except StrictExpressionError as exc:
            raise ProgramInvalidError(f"variable {vname}: {exc}") from None
        var_exprs.append((vname, sexpr))
        names = names | {vname}
    return var_exprs, names


def _compute_frozen_lets(
    var_exprs: Sequence[tuple[str, StrictExpression]],
    audio_keys: frozenset[str],
) -> frozenset[str]:
    tainted = set(audio_keys) | {"t"}
    frozen: set[str] = set()
    for vn, sexpr in var_exprs:
        refs = {n.id for n in ast.walk(sexpr.tree) if isinstance(n, ast.Name)}
        if refs & tainted:
            tainted.add(vn)
        else:
            frozen.add(vn)
    return frozenset(frozen)


def _parse_iteration_states(states_raw: Any, forbidden_names: frozenset[str]) -> list[tuple[str, str]]:
    if not isinstance(states_raw, list) or not 1 <= len(states_raw) <= MAX_ITERATION_STATES:
        raise ProgramInvalidError("invalid iteration states")
    seen: set[str] = set()
    parsed: list[tuple[str, str]] = []
    for st in states_raw:
        if not isinstance(st, Mapping):
            raise ProgramInvalidError("iteration state must be an object")
        sname = str(st.get("name", ""))
        if not _IDENT_RE.fullmatch(sname) or sname in forbidden_names or sname in seen:
            raise ProgramInvalidError(f"invalid or duplicate iteration state name: {sname!r}")
        shape = str(st.get("shape", ""))
        if shape not in {"scalar", "fixture"}:
            raise ProgramInvalidError(f"unsupported iteration state shape: {shape!r}")
        if "init" not in st or st["init"] is None:
            raise ProgramInvalidError(f"iteration state {sname!r} missing init expression")
        seen.add(sname)
        parsed.append((sname, str(st["init"])))
    return parsed


def _compile_iteration_updates(
    raw_update: Any,
    state_names: frozenset[str],
    running: frozenset[str],
) -> list[tuple[str, StrictExpression]]:
    if not isinstance(raw_update, Mapping):
        raise ProgramInvalidError("iteration update must be an object")
    update_keys = {str(k) for k in raw_update}
    if update_keys != state_names:
        raise ProgramInvalidError("iteration update keys must exactly match declared states")
    upd_exprs: list[tuple[str, StrictExpression]] = []
    for sn, expr_s in raw_update.items():
        if expr_s is None:
            raise ProgramInvalidError(f"iteration update for {sn!r} must be a string expression")
        upd_exprs.append((str(sn), compile_strict_expression(str(expr_s), running)))
    return upd_exprs


def _compile_iteration_spec(
    iteration: Any,
    names: frozenset[str],
    var_exprs: Sequence[tuple[str, StrictExpression]],
) -> tuple[
    StrictExpression | None,
    list[tuple[str, StrictExpression]],
    list[tuple[str, StrictExpression]],
    list[tuple[str, StrictExpression]],
    frozenset[str],
    frozenset[str],
]:
    if not isinstance(iteration, Mapping):
        raise ProgramInvalidError("iteration must be an object")
    audio_keys = frozenset(AUDIO_DEFAULTS)
    let_names = {vn for vn, _ in var_exprs}
    frozen_lets = _compute_frozen_lets(var_exprs, audio_keys)
    frozen_ctx = frozenset((names - let_names) | frozen_lets)
    parsed_states = _parse_iteration_states(iteration.get("states"), names)
    state_names = frozenset(sname for sname, _ in parsed_states)
    max_steps = int(iteration.get("max_steps", 0))
    if not 1 <= max_steps <= MAX_ITERATION_STEPS:
        raise ProgramInvalidError("iteration max_steps out of bounds")
    overflow = str(iteration.get("overflow", "error"))
    if overflow not in ("error", "hold", "loop"):
        raise ProgramInvalidError(f"unsupported iteration overflow: {overflow!r}")
    dt = _as_num(iteration.get("dt", 0.05), "iteration dt")
    if not MIN_ITERATION_DT <= dt <= MAX_ITERATION_DT:
        raise ProgramInvalidError("iteration dt out of bounds")
    if "steps" not in iteration or iteration["steps"] is None:
        raise ProgramInvalidError("iteration missing steps expression")
    init_exprs: list[tuple[str, StrictExpression]] = []
    ivar_exprs: list[tuple[str, StrictExpression]] = []
    try:
        steps_expr = compile_strict_expression(str(iteration["steps"]), (frozen_ctx | {"t"}) - audio_keys)
        init_names = frozenset(frozen_ctx - audio_keys - {"t"})
        for sname, init_src in parsed_states:
            init_exprs.append((sname, compile_strict_expression(init_src, init_names)))
        running = frozenset((frozen_ctx - audio_keys - {"t"}) | state_names | {"k", "sim_t"})
        raw_ivars = iteration.get("variables")
        if raw_ivars is not None and (
            not isinstance(raw_ivars, (list, tuple)) or len(raw_ivars) > MAX_ITERATION_VARIABLES
        ):
            raise ProgramInvalidError("invalid iteration variables")
        for iv in raw_ivars or ():
            if not isinstance(iv, Mapping) or "name" not in iv or "expr" not in iv:
                raise ProgramInvalidError("iteration variable must be an object with name and expr")
            ivname = str(iv["name"])
            if not _IDENT_RE.fullmatch(ivname) or ivname in running:
                raise ProgramInvalidError(f"invalid or duplicate iteration variable name: {ivname!r}")
            ivar_exprs.append((ivname, compile_strict_expression(str(iv["expr"]), running)))
            running = running | {ivname}
        upd_exprs = _compile_iteration_updates(iteration.get("update"), state_names, running)
    except StrictExpressionError as exc:
        raise ProgramInvalidError(f"iteration: {exc}") from None
    return steps_expr, init_exprs, ivar_exprs, upd_exprs, frozen_lets, names | state_names


def compile_effect_program(raw: EffectProgramV3 | Mapping[str, Any]) -> CompiledEffectProgram:
    """Validate and compile an EffectProgramV3 (or v1/v2 dict) into a zero-parse CompiledEffectProgram."""
    raw_dict, version, name = _parse_program_header(raw)
    is_v2 = version == 2
    is_v3 = version == 3
    reserved = _reserved_names(is_v2)
    params = _validate_and_normalize_params(
        raw_dict.get("macros" if is_v3 else "params", []), is_v3=is_v3, reserved=reserved
    )
    param_keys = frozenset(p.key for p in params)

    raw_outputs = raw_dict.get("outputs")
    if not isinstance(raw_outputs, Mapping) or not raw_outputs:
        raise ProgramInvalidError("program outputs must be a non-empty mapping")
    for ch in raw_outputs:
        if str(ch) not in _VALID_CHANNELS:
            raise ProgramInvalidError(f"unsupported output channel: {ch!r}")

    names = reserved | (V3_CONTEXT if is_v3 else frozenset()) | param_keys
    var_exprs, names = _compile_var_exprs(raw_dict.get("variables", []), names)

    iteration = raw_dict.get("iteration") if is_v2 else None
    steps_expr: StrictExpression | None = None
    init_exprs: list[tuple[str, StrictExpression]] = []
    ivar_exprs: list[tuple[str, StrictExpression]] = []
    upd_exprs: list[tuple[str, StrictExpression]] = []
    frozen_lets: frozenset[str] = frozenset()
    if iteration is not None:
        steps_expr, init_exprs, ivar_exprs, upd_exprs, frozen_lets, names = _compile_iteration_spec(
            iteration, names, var_exprs
        )

    out_exprs: list[tuple[str, StrictExpression]] = []
    for ch, expr_s in raw_outputs.items():
        try:
            out_exprs.append((str(ch), compile_strict_expression(str(expr_s), names)))
        except StrictExpressionError as exc:
            raise ProgramInvalidError(f"output {ch}: {exc}") from None

    fields = _referenced_names((*var_exprs, *out_exprs)) if is_v3 else frozenset()
    uses_implicit_speed = is_v2 and all(p.key != "speed" for p in params)
    native_program, native_version = _compile_native_effect(raw_dict, version, iteration)
    return CompiledEffectProgram(
        version=version,
        name=name,
        params=params,
        var_exprs=tuple(var_exprs),
        out_exprs=tuple(out_exprs),
        fields=fields,
        uses_implicit_speed=uses_implicit_speed,
        iteration=dict(iteration) if iteration is not None else None,
        iter_steps_expr=steps_expr,
        iter_init_exprs=tuple(init_exprs),
        iter_var_exprs=tuple(ivar_exprs),
        iter_update_exprs=tuple(upd_exprs),
        frozen_lets=frozen_lets,
        native_program=native_program,
        native_version=native_version,
    )


def _checked_state(name: str, shape: str, val: Any, n: int) -> float | np.ndarray:
    arr = np.asarray(val, dtype=np.float64)
    if shape == "scalar":
        if arr.shape != ():
            raise ProgramEvalError(f"state {name}: scalar state must remain scalar, got shape {arr.shape}")
        v = float(arr)
        if not math.isfinite(v) or abs(v) > MAX_STATE_MAGNITUDE:
            raise ProgramEvalError(f"state {name}: value out of supported domain: {v!r}")
        return v
    if arr.shape == ():
        v = float(arr)
        if not math.isfinite(v) or abs(v) > MAX_STATE_MAGNITUDE:
            raise ProgramEvalError(f"state {name}: value out of supported domain: {v!r}")
        return np.full(int(n), v)
    if arr.ndim != 1 or arr.shape[0] != int(n):
        raise ProgramEvalError(f"state {name}: expected scalar or length-{n} vector, got shape {arr.shape}")
    if not bool(np.all(np.isfinite(arr))) or bool(np.any(np.abs(arr) > MAX_STATE_MAGNITUDE)):
        raise ProgramEvalError(f"state {name}: values out of supported domain")
    return arr


def _apply_audio_to_ctx(
    pr: Mapping[str, Any],
    ctx: dict[str, Any],
    keys: Sequence[str] | frozenset[str],
) -> None:
    frame: Mapping[str, Any] | None = None
    for fk in ("_audio_data", "_audio_frame"):
        cand = pr.get(fk)
        if isinstance(cand, Mapping):
            frame = cand
            break
    for key in keys:
        if key in pr:
            try:
                fv = float(pr[key])
            except (TypeError, ValueError):
                raise ProgramEvalError(f"audio context {key}: expected number, got {pr[key]!r}") from None
            if not math.isfinite(fv):
                raise ProgramEvalError(f"audio context {key}: non-finite value")
            ctx[key] = fv
        elif frame is not None:
            src = _AUDIO_FRAME_SOURCES.get(key)
            raw = frame.get(src) if src is not None else None
            if raw is not None:
                try:
                    fv = float(raw)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(fv):
                    ctx[key] = fv


def _check_program_budget(cp: CompiledEffectProgram, n: int) -> None:
    limit = MAX_PROGRAM_V3_N if cp.version == 3 else MAX_PROGRAM_N
    if n > limit:
        raise ProgramEvalError(f"fixture count {n} exceeds budget {limit}")

    work = (sum(se.node_count for _, se in cp.var_exprs) + sum(se.node_count for _, se in cp.out_exprs) + 1) * max(n, 1)
    if cp.iteration is not None:
        iter_nodes = (
            (cp.iter_steps_expr.node_count if cp.iter_steps_expr is not None else 0)
            + sum(se.node_count for _, se in cp.iter_init_exprs)
            + sum(se.node_count for _, se in cp.iter_var_exprs)
            + sum(se.node_count for _, se in cp.iter_update_exprs)
        )
        work += max(n, 1) * int(cp.iteration["max_steps"]) * iter_nodes
    if work > MAX_PROGRAM_WORK_NODE_UNITS:
        raise ProgramEvalError(f"program work {work} exceeds budget {MAX_PROGRAM_WORK_NODE_UNITS}")


def _apply_params_to_ctx(
    params: Sequence[_ParamSpecNormalized],
    pr: Mapping[str, Any],
    ctx: dict[str, Any],
) -> None:
    for spec in params:
        if spec.key in pr:
            try:
                ctx[spec.key] = _coerce_param_value(
                    spec.ptype, spec.min_val, spec.max_val, pr[spec.key], f"param {spec.key}"
                )
            except ProgramInvalidError as exc:
                raise ProgramEvalError(str(exc)) from None
        else:
            ctx[spec.key] = spec.default


def _build_eval_context(
    cp: CompiledEffectProgram,
    *,
    t: float,
    n: int,
    fps: float,
    ids: list[str],
    pos: Mapping[str, Any],
    pr: Mapping[str, Any],
) -> dict[str, Any]:
    if cp.version == 3:
        audio_keys = AUDIO_DEFAULTS.keys() & (cp.fields | ({"beat"} if "beat_phase" in cp.fields else set()))
        ctx: dict[str, Any] = {
            "t": float(t),
            "n": float(n),
            "fps": float(fps) if fps else 40.0,
            **{name: AUDIO_DEFAULTS[name] for name in audio_keys},
        }
        _apply_params_to_ctx(cp.params, pr, ctx)
        _apply_audio_to_ctx(pr, ctx, frozenset(audio_keys))
        ctx.update(_build_v3_spatial_context(cp.fields, ids, pos, pr, float(t), float(ctx.get("beat", 0.0))))
        return ctx

    pairs_x = [_fixture_position(pos.get(fid, {}) if isinstance(pos.get(fid), Mapping) else {}, "pos_x") for fid in ids]
    pairs_y = [_fixture_position(pos.get(fid, {}) if isinstance(pos.get(fid), Mapping) else {}, "pos_y") for fid in ids]
    pairs_z = [_fixture_position(pos.get(fid, {}) if isinstance(pos.get(fid), Mapping) else {}, "pos_z") for fid in ids]
    idx_arr = np.arange(n, dtype=np.float64)
    ctx = {
        "t": float(t),
        "n": float(n),
        "fps": float(fps) if fps else 40.0,
        "i": idx_arr,
        "u": idx_arr / float(max(n - 1, 1)),
        "x": np.asarray([p[0] for p in pairs_x], dtype=np.float64),
        "y": np.asarray([p[0] for p in pairs_y], dtype=np.float64),
        "z": np.asarray([p[0] for p in pairs_z], dtype=np.float64),
        "nx": np.asarray(_norm_axis([p[0] for p in pairs_x], [p[1] for p in pairs_x]), dtype=np.float64),
        "ny": np.asarray(_norm_axis([p[0] for p in pairs_y], [p[1] for p in pairs_y]), dtype=np.float64),
        "nz": np.asarray(_norm_axis([p[0] for p in pairs_z], [p[1] for p in pairs_z]), dtype=np.float64),
        "frame_t": float(t),
        **AUDIO_DEFAULTS,
    }
    _apply_params_to_ctx(cp.params, pr, ctx)
    _apply_audio_to_ctx(pr, ctx, frozenset(AUDIO_DEFAULTS.keys()))
    return ctx


def _run_iteration_loop(
    cp: CompiledEffectProgram,
    ctx: dict[str, Any],
    t: float,
    n: int,
) -> None:
    if cp.iteration is None or cp.iter_steps_expr is None:
        return
    it = cp.iteration
    audio_set = frozenset(AUDIO_DEFAULTS)
    base = {k: v for k, v in ctx.items() if k not in audio_set and k != "t"}
    base["frame_t"] = float(t)
    dt = float(it["dt"])
    base["dt"] = dt
    raw_steps = eval_strict_expression(cp.iter_steps_expr, {**base, "t": float(t)})
    steps_arr = np.asarray(raw_steps, dtype=np.float64)
    if steps_arr.shape != () or not math.isfinite(float(steps_arr)):
        raise ProgramEvalError("iteration steps must be a finite scalar")
    steps = math.floor(float(steps_arr))
    if steps < 0:
        raise ProgramEvalError(f"iteration steps must be >= 0, got {steps}")
    max_steps = int(it["max_steps"])
    overflow = str(it["overflow"])
    if overflow == "error":
        if steps > max_steps:
            raise ProgramEvalError(f"iteration steps {steps} exceeds max_steps {max_steps} (overflow=error)")
        eff = steps
    elif overflow == "hold":
        eff = min(steps, max_steps)
    else:
        eff = steps % max_steps

    env = dict(base)
    states: dict[str, Any] = {}
    state_shapes = {str(s["name"]): str(s["shape"]) for s in it["states"]}
    for sname, sexpr in cp.iter_init_exprs:
        states[sname] = _checked_state(sname, state_shapes[sname], eval_strict_expression(sexpr, env), n)
    for k in range(eff):
        env["k"] = float(k)
        env["sim_t"] = float(k) * dt
        env.update(states)
        for ivname, sexpr in cp.iter_var_exprs:
            env[ivname] = _checked_vector(f"iteration variable {ivname}", eval_strict_expression(sexpr, env), n)
        new_vals = {sn: eval_strict_expression(sexpr, env) for sn, sexpr in cp.iter_update_exprs}
        for sname, shape in state_shapes.items():
            states[sname] = _checked_state(sname, shape, new_vals[sname], n)
    ctx.update(states)


def _eval_program_outputs(
    cp: CompiledEffectProgram,
    ctx: dict[str, Any],
    n: int,
) -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for ch, sexpr in cp.out_exprs:
        try:
            val = eval_strict_expression(sexpr, ctx)
        except (StrictEvalError, ProgramInvalidError, ProgramEvalError, ArithmeticError, TypeError, ValueError) as exc:
            raise ProgramEvalError(f"output {ch}: {exc}") from None
        checked = _checked_vector(f"output {ch}", val, n)
        arr = np.full(n, float(checked)) if np.isscalar(checked) else np.asarray(checked, dtype=np.float64)
        clamped = np.clip(np.round(arr), 0.0, 255.0).astype(np.int64)
        out[ch] = [int(v) for v in clamped.tolist()]
    return out


def _to_native_context(ctx: Mapping[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, val in ctx.items():
        if isinstance(val, np.ndarray):
            arr = (
                val
                if (val.dtype == np.float64 and val.flags.c_contiguous)
                else np.ascontiguousarray(val, dtype=np.float64)
            )
            out[key] = memoryview(arr)
        else:
            out[key] = float(val)
    return out


def _try_eval_native_effect(
    cp: CompiledEffectProgram,
    n: int,
    ctx: Mapping[str, Any],
) -> dict[str, list[int]] | None:
    if cp.native_program is None or n <= 0:
        return None
    if cp.native_version == 3 and n * int(cp.native_program.work_units) > 262_144:
        return None
    try:
        native_out = cp.native_program.evaluate(n, _to_native_context(ctx))
    except ValueError:
        return None
    return {str(ch): list(blob) for ch, blob in cast("dict[str, bytes]", native_out).items()}


def evaluate_effect_program(
    cp: CompiledEffectProgram,
    *,
    t: float,
    params: Mapping[str, Any] | None = None,
    fps: float = 40.0,
    fixture_ids: Sequence[str] = (),
    positions: Mapping[str, Any] | None = None,
) -> dict[str, list[int]]:
    """Evaluate a CompiledEffectProgram at time `t`, returning `{channel: [0..255, ...]}`."""
    n = len(fixture_ids)
    _check_program_budget(cp, n)

    pr = dict(params or {})
    if cp.uses_implicit_speed and "speed" in pr:
        try:
            speed = _coerce_param_value("float", 0.0, 16.0, pr["speed"], "speed")
        except ProgramInvalidError as exc:
            raise ProgramEvalError(str(exc)) from exc
        t = float(t) * speed

    ids = [str(fid) for fid in fixture_ids]
    pos = positions if positions is not None else {}
    ctx = _build_eval_context(cp, t=t, n=n, fps=fps, ids=ids, pos=pos, pr=pr)

    native_res = _try_eval_native_effect(cp, n, ctx)
    if native_res is not None:
        return native_res

    for vname, sexpr in cp.var_exprs:
        try:
            val = eval_strict_expression(sexpr, ctx)
        except (StrictEvalError, ProgramInvalidError, ProgramEvalError, ArithmeticError, TypeError, ValueError) as exc:
            raise ProgramEvalError(f"variable {vname}: {exc}") from None
        ctx[vname] = _checked_vector(f"variable {vname}", val, n)

    _run_iteration_loop(cp, ctx, t, n)
    return _eval_program_outputs(cp, ctx, n)


# -----------------------------------------------------------------------------
# ClipPostProgram & Modifier Studio Signal Chain Evaluator
# -----------------------------------------------------------------------------


def _apply_signal_step(arr: np.ndarray, kind: str, params: Mapping[str, Any]) -> np.ndarray:
    """Evaluate a bounded Modifier Studio DSP step matching `modifier_graph_signal.py` parity."""
    norm = np.clip(arr / 255.0, 0.0, 1.0)
    wet = float(params.get("mix", 1.0))
    if not wet:
        return arr
    if kind in {"signal_gain", "clip_motor_force", "wire_gain"}:
        gain = float(params.get("gain", 1.0))
        offset = float(params.get("offset", 0.0))
        mapped = norm * gain + offset
    elif kind == "signal_limit":
        lo = float(params.get("lower", 0.0))
        hi = float(params.get("upper", 1.0))
        mapped = np.clip(norm, lo, hi)
    elif kind == "signal_quantize":
        levels = max(2, int(params.get("levels", params.get("steps", 8)))) - 1
        mapped = np.rint(norm * levels) / levels
    elif kind == "signal_invert":
        mapped = 1.0 - norm
    elif kind == "signal_gamma":
        gamma = max(0.05, float(params.get("gamma", 1.0)))
        mapped = np.power(norm, gamma)
    elif kind == "signal_threshold":
        thresh = float(params.get("threshold", 0.5))
        mapped = np.where(norm >= thresh, 1.0, 0.0)
    else:
        raise ValueError(f"Unsupported signal_chain step kind: {kind!r}")
    clipped = np.clip(mapped, 0.0, 1.0)
    blended = clipped if wet == 1.0 else norm + (clipped - norm) * wet
    return blended * 255.0


def _clip_post_chain_compatible(program: ClipPostProgram) -> bool:
    for step in program.signal_chain:
        if "steps" in step.params:
            return False
        if "mix" in step.params and step.kind in {"signal_gain", "clip_motor_force", "wire_gain", "signal_limit"}:
            return False
    return True


def _try_eval_native_clip_post(
    program: ClipPostProgram,
    *,
    n: int,
    t: float,
    channel_arrays: Mapping[str, Sequence[float]],
    ref_channel_arrays: Mapping[str, Sequence[float]] | None,
) -> dict[str, list[float]] | None:
    if n <= 0 or not _clip_post_chain_compatible(program):
        return None
    try:
        payload = msgspec.json.encode(program.to_legacy_dict())
    except (TypeError, msgspec.EncodeError):
        return None
    native = _compile_native_clip_post(payload)
    if native is None or n * int(native.work_units) > 262_144:
        return None
    idx = np.arange(n, dtype=np.float64)
    rust_ctx: dict[str, Any] = {
        "t": float(t),
        "n": float(n),
        "i": memoryview(idx),
        "u": memoryview(idx / float(max(n - 1, 1))),
    }
    zeros: np.ndarray | None = None
    for field in native.referenced_fields:
        if field in ("t", "n", "i", "u") or field.startswith("param_"):
            continue
        if field.startswith("ref_"):
            src = ref_channel_arrays.get(field[4:]) if ref_channel_arrays is not None else None
        else:
            src = channel_arrays.get(field)
        if src is None:
            if zeros is None:
                zeros = np.zeros(n, dtype=np.float64)
            rust_ctx[field] = memoryview(zeros)
        else:
            arr = np.asarray(src, dtype=np.float64)
            if arr.ndim != 1 or arr.shape[0] != n or not bool(np.all(np.isfinite(arr))):
                return None
            if not arr.flags.c_contiguous:
                arr = np.ascontiguousarray(arr, dtype=np.float64)
            rust_ctx[field] = memoryview(arr)
    try:
        return cast("dict[str, list[float]]", native.evaluate_f64(n, rust_ctx))
    except ValueError:
        return None


def evaluate_clip_post_program(
    program: ClipPostProgram,
    *,
    channel_arrays: Mapping[str, Sequence[float]],
    ref_channel_arrays: Mapping[str, Sequence[float]] | None = None,
    t: float = 0.0,
    duration: float = 1.0,
) -> dict[str, list[float]]:
    """Evaluate a ClipPostProgram (strict AST + optional signal_chain) over per-fixture arrays."""
    if not program.enabled:
        return {}
    first_arr = next(iter(channel_arrays.values()), ())
    n = len(first_arr)
    if n > MAX_PROGRAM_V3_N:
        raise ValueError("后处理设备数量超出上限")
    if n == 0:
        return {ch: [] for ch in program.outputs}

    native_res = _try_eval_native_clip_post(
        program,
        n=n,
        t=t,
        channel_arrays=channel_arrays,
        ref_channel_arrays=ref_channel_arrays,
    )
    if native_res is not None:
        return native_res

    idx = np.arange(n, dtype=np.float64)
    env: dict[str, Any] = {
        "t": float(t),
        "duration": float(duration),
        "n": float(n),
        "i": idx,
        "u": idx / float(max(n - 1, 1)),
    }
    for key in ("param_1", "param_2", "param_3", "param_4", "param_5"):
        env[key] = float(program.parameters.get(key, 0.0))
    for ch in PROGRAM_CHANNEL_CODES:
        vals = channel_arrays.get(ch)
        env[ch] = np.array(vals, dtype=np.float64, copy=True) if vals is not None else np.zeros(n, dtype=np.float64)
        ref_vals = ref_channel_arrays.get(ch) if ref_channel_arrays is not None else None
        env[f"ref_{ch}"] = (
            np.array(ref_vals, dtype=np.float64, copy=True) if ref_vals is not None else np.zeros(n, dtype=np.float64)
        )

    allowed = frozenset(env)
    results: dict[str, list[float]] = {}
    for ch, expr_s in program.outputs.items():
        sexpr = compile_strict_expression(expr_s, allowed)
        raw = eval_strict_expression(sexpr, env)
        arr = np.asarray(raw, dtype=np.float64)
        if arr.shape == ():
            arr = np.full(n, float(arr), dtype=np.float64)
        if arr.ndim != 1 or arr.shape[0] != n or not bool(np.all(np.isfinite(arr))):
            raise ValueError("后处理表达式结果无效")
        for step in program.signal_chain:
            arr = _apply_signal_step(arr, step.kind, step.params)
        arr = np.clip(arr, 0.0, 255.0)
        results[ch] = [float(v) for v in arr.tolist()]
    return results


__all__ = [
    "AUDIO_CONTEXT_NAMES",
    "AUDIO_DEFAULTS",
    "GLYPH_NAMES",
    "IDENT_RE",
    "MAX_PROGRAM_N",
    "MAX_PROGRAM_V3_N",
    "MAX_PROGRAM_WORK_NODE_UNITS",
    "NATIVE_CHANNEL_PARAM_KEYS",
    "SCALAR_CONTEXT_NAMES",
    "STRICT_ALLOWED_NODES",
    "STRICT_CONSTANT_NAMES",
    "STRICT_FUNCTION_NAMES",
    "STRICT_MAX_CALLS",
    "STRICT_MAX_DEPTH",
    "STRICT_MAX_EXPR_LEN",
    "STRICT_MAX_LEN",
    "STRICT_MAX_LITERALS",
    "STRICT_MAX_LITERAL_ABS",
    "STRICT_MAX_NODES",
    "STRICT_MAX_POW_EXP",
    "UNIVERSAL_PARAM_KEYS",
    "V3_CONTEXT",
    "VECTOR_CONTEXT_NAMES",
    "CompiledEffectProgram",
    "ProgramEvalError",
    "ProgramInvalidError",
    "StrictEvalError",
    "StrictExpression",
    "StrictExpressionError",
    "UnsafeExpressionError",
    "compile_effect_program",
    "compile_strict_expression",
    "eval_strict_expression",
    "evaluate_clip_post_program",
    "evaluate_effect_program",
    "strict_noise",
    "validate_strict_ast",
]
