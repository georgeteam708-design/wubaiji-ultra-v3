//! Bounded vectorized evaluator VM for `StrictExpression`, `CompiledEffectV3`,
//! `CompiledEffectV2`, and `CompiledClipPost`.

use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

use serde::{Deserialize, Deserializer, de};

use crate::error::ExprError;
use crate::parser::{
    BinaryOp, BoolOp, BuiltinFn, CompareOp, Expr, StrictExpression, UnaryOp,
    compile_strict_expression, is_strict_constant, is_strict_function, is_valid_public_ident,
};
use crate::signal_chain::{
    RawSignalChainStep, SignalChainStep, context_fields, prepare_chain, run_chain,
};

/// Program schema kind string for effect programs.
pub const EFFECT_PROGRAM_KIND: &str = "qascade.effect_program";
/// Schema version for v2 effect programs (with optional bounded iteration).
pub const EFFECT_PROGRAM_VERSION_V2: u32 = 2;
/// Schema version for v3 live effect programs.
pub const EFFECT_PROGRAM_VERSION_V3: u32 = 3;
/// Maximum fixture count per evaluation batch.
pub const MAX_FIXTURE_COUNT: usize = 8192;
/// Maximum `fixture_count * work_units` budget per evaluation call.
pub const MAX_POST_WORK_UNITS: usize = 262_144;
/// Maximum intermediate variable bindings in an effect program.
pub const MAX_VARIABLES: usize = 16;
/// Maximum serialized JSON payload byte length for `EffectProgramV3`.
pub const MAX_PROGRAM_JSON_BYTES: usize = 15_000;
/// Domain cap for deterministic `noise(v)` so `floor(v * 1e5)` fits cleanly in `i64`.
pub const STRICT_NOISE_MAX_ABS: f64 = 1.0e13;

/// Valid DMX program output channel codes (`domain/enums.py::PROGRAM_CHANNEL_CODES`).
pub const PROGRAM_CHANNEL_CODES: &[&str] = &[
    "dimmer", "R", "G", "B", "W", "motor_x", "motor_y", "motor_z", "pump", "valve", "fog", "laser",
];

const VALID_MACRO_KEYS: [&str; 5] = ["macro_1", "macro_2", "macro_3", "macro_4", "macro_5"];
const VALID_POST_PARAM_KEYS: [&str; 5] = ["param_1", "param_2", "param_3", "param_4", "param_5"];

const V3_BASE_NAMES: &[&str] = &[
    "n",
    "i",
    "u",
    "x",
    "y",
    "z",
    "nx",
    "ny",
    "nz",
    "t",
    "fps",
    "energy",
    "bass",
    "mid",
    "treble",
    "onset",
    "beat",
    "bpm",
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
    "pixel_solid",
    "pixel_checker",
    "pixel_disc",
    "pixel_ring",
    "pixel_diamond",
    "pixel_cross",
];

const POST_CONTEXT_NAMES: &[&str] = &[
    "t",
    "duration",
    "i",
    "n",
    "u",
    "x",
    "y",
    "z",
    "low",
    "mid",
    "high",
    "onset",
    "bpm",
    "beat_phase",
];

const AUDIO_CONTEXT_KEYS: [&str; 7] = ["bpm", "beat", "energy", "bass", "mid", "treble", "onset"];

const V2_RESERVED_NAMES: [&str; 8] = [
    "k",
    "sim_t",
    "frame_t",
    "dt",
    "ch_type",
    "ch",
    "channel",
    "target_channel",
];

const MAX_STATE_MAGNITUDE: f64 = 1.0e30;

/// 5x7 bitmap glyph table matching `src/core/effect_v3_glyphs.py::_ROWS`.
const GLYPH_ROWS: &[(&str, [u8; 7])] = &[
    ("glyph_a", [14, 17, 17, 31, 17, 17, 17]),
    ("glyph_b", [30, 17, 17, 30, 17, 17, 30]),
    ("glyph_c", [14, 17, 16, 16, 16, 17, 14]),
    ("glyph_d", [30, 17, 17, 17, 17, 17, 30]),
    ("glyph_e", [31, 16, 16, 30, 16, 16, 31]),
    ("glyph_f", [31, 16, 16, 30, 16, 16, 16]),
    ("glyph_g", [14, 17, 16, 23, 17, 17, 15]),
    ("glyph_h", [17, 17, 17, 31, 17, 17, 17]),
    ("glyph_i", [14, 4, 4, 4, 4, 4, 14]),
    ("glyph_j", [7, 2, 2, 2, 18, 18, 12]),
    ("glyph_k", [17, 18, 20, 24, 20, 18, 17]),
    ("glyph_l", [16, 16, 16, 16, 16, 16, 31]),
    ("glyph_m", [17, 27, 21, 21, 17, 17, 17]),
    ("glyph_n", [17, 25, 21, 19, 17, 17, 17]),
    ("glyph_o", [14, 17, 17, 17, 17, 17, 14]),
    ("glyph_p", [30, 17, 17, 30, 16, 16, 16]),
    ("glyph_q", [14, 17, 17, 17, 21, 18, 13]),
    ("glyph_r", [30, 17, 17, 30, 20, 18, 17]),
    ("glyph_s", [15, 16, 16, 14, 1, 1, 30]),
    ("glyph_t", [31, 4, 4, 4, 4, 4, 4]),
    ("glyph_u", [17, 17, 17, 17, 17, 17, 14]),
    ("glyph_v", [17, 17, 17, 17, 17, 10, 4]),
    ("glyph_w", [17, 17, 17, 21, 21, 27, 17]),
    ("glyph_x", [17, 17, 10, 4, 10, 17, 17]),
    ("glyph_y", [17, 17, 10, 4, 4, 4, 4]),
    ("glyph_z", [31, 1, 2, 4, 8, 16, 31]),
    ("glyph_0", [14, 17, 19, 21, 25, 17, 14]),
    ("glyph_1", [4, 12, 4, 4, 4, 4, 14]),
    ("glyph_2", [14, 17, 1, 2, 4, 8, 31]),
    ("glyph_3", [30, 1, 1, 14, 1, 1, 30]),
    ("glyph_4", [2, 6, 10, 18, 31, 2, 2]),
    ("glyph_5", [31, 16, 16, 30, 1, 1, 30]),
    ("glyph_6", [14, 16, 16, 30, 17, 17, 14]),
    ("glyph_7", [31, 1, 2, 4, 8, 8, 8]),
    ("glyph_8", [14, 17, 17, 14, 17, 17, 14]),
    ("glyph_9", [14, 17, 17, 15, 1, 1, 14]),
    ("glyph_dash", [0, 0, 0, 14, 0, 0, 0]),
    ("glyph_question", [14, 17, 1, 2, 4, 0, 4]),
];

/// Sample a 5x7 glyph mask at normalized coordinates `(u, v)` (`v = 0` at top pixel row).
#[must_use]
pub fn sample_glyph(name: &str, u: &[f64], v: &[f64]) -> Option<Vec<f64>> {
    let rows = GLYPH_ROWS
        .iter()
        .find_map(|(k, r)| if *k == name { Some(r) } else { None })?;
    let n = u.len().min(v.len());
    let mut out = Vec::with_capacity(n);
    for idx in 0..n {
        let col = ((u[idx] * 5.0) as isize).clamp(0, 4) as u8;
        let row = ((v[idx] * 7.0) as isize).clamp(0, 6) as usize;
        let mask = 1u8 << (4 - col);
        out.push(if (rows[row] & mask) != 0 { 1.0 } else { 0.0 });
    }
    Some(out)
}

/// Caller-supplied input context binding (scalar `f64` or per-fixture `f64` vector).
#[derive(Debug, Clone, PartialEq)]
pub enum ContextValue {
    Scalar(f64),
    Vector(Vec<f64>),
}

impl ContextValue {
    /// Decode a little-endian contiguous `f64` byte slice into a [`ContextValue::Vector`].
    pub fn from_f64_le_bytes(bytes: &[u8]) -> Result<Self, ExprError> {
        if bytes.len() % 8 != 0 {
            return Err(ExprError::EvalContract(format!(
                "float64 byte buffer length {} is not a multiple of 8",
                bytes.len()
            )));
        }
        let mut out = Vec::with_capacity(bytes.len() / 8);
        for chunk in bytes.chunks_exact(8) {
            let arr: [u8; 8] = [
                chunk[0], chunk[1], chunk[2], chunk[3], chunk[4], chunk[5], chunk[6], chunk[7],
            ];
            let v = f64::from_le_bytes(arr);
            if !v.is_finite() {
                return Err(ExprError::NonFinite(
                    "non-finite context vector value".to_owned(),
                ));
            }
            out.push(v);
        }
        Ok(Self::Vector(out))
    }

    fn to_checked_value(&self, name: &str, fixture_count: usize) -> Result<Value, ExprError> {
        match self {
            Self::Scalar(v) => {
                if !v.is_finite() {
                    return Err(ExprError::NonFinite(format!("{name}: non-finite value")));
                }
                Ok(Value::Scalar(*v))
            }
            Self::Vector(vec) => {
                if vec.len() != fixture_count {
                    return Err(ExprError::EvalContract(format!(
                        "{name}: expected length {fixture_count}, got {}",
                        vec.len()
                    )));
                }
                if !vec.iter().all(|v| v.is_finite()) {
                    return Err(ExprError::NonFinite(format!("{name}: non-finite values")));
                }
                Ok(Value::Vec(vec.clone()))
            }
        }
    }
}

impl From<f64> for ContextValue {
    fn from(value: f64) -> Self {
        Self::Scalar(value)
    }
}

impl From<Vec<f64>> for ContextValue {
    fn from(value: Vec<f64>) -> Self {
        Self::Vector(value)
    }
}

/// Runtime scalar or 1-D vector value produced by the VM.
#[derive(Debug, Clone, PartialEq)]
pub enum Value {
    Scalar(f64),
    Vec(Vec<f64>),
}

impl Value {
    /// Broadcast scalar or validate matching length into a `Vec<f64>` of length `len`.
    pub fn broadcast(&self, len: usize) -> Result<Vec<f64>, ExprError> {
        match self {
            Self::Scalar(v) => {
                if !v.is_finite() {
                    return Err(ExprError::NonFinite("non-finite scalar result".to_owned()));
                }
                Ok(vec![*v; len])
            }
            Self::Vec(vec) => {
                if vec.len() != len {
                    return Err(ExprError::EvalContract(format!(
                        "expected vector length {len}, got {}",
                        vec.len()
                    )));
                }
                if !vec.iter().all(|v| v.is_finite()) {
                    return Err(ExprError::NonFinite("non-finite vector result".to_owned()));
                }
                Ok(vec.clone())
            }
        }
    }

    fn as_truthy_scalar(&self) -> Result<bool, ExprError> {
        match self {
            Self::Scalar(v) => {
                if !v.is_finite() {
                    return Err(ExprError::NonFinite(
                        "truth value of non-finite scalar is not allowed".to_owned(),
                    ));
                }
                Ok(*v != 0.0)
            }
            Self::Vec(_) => Err(ExprError::EvalContract(
                "truth value of a vector is ambiguous; use where()".to_owned(),
            )),
        }
    }

    fn ensure_all_finite(&self) -> Result<(), ExprError> {
        match self {
            Self::Scalar(v) => {
                if !v.is_finite() {
                    return Err(ExprError::NonFinite("non-finite scalar result".to_owned()));
                }
            }
            Self::Vec(vec) => {
                if !vec.iter().all(|v| v.is_finite()) {
                    return Err(ExprError::NonFinite("non-finite vector result".to_owned()));
                }
            }
        }
        Ok(())
    }
}

/// Deterministic splitmix64 pseudo-random scalar in `[0.0, 1.0)` matching `safe_expression._strict_noise`.
pub fn strict_noise_scalar(v: f64) -> Result<f64, ExprError> {
    if !v.is_finite() {
        return Err(ExprError::NonFinite(
            "noise input must be finite".to_owned(),
        ));
    }
    let k = (v * 100_000.0).floor();
    if k.abs() > STRICT_NOISE_MAX_ABS * 100_000.0 {
        return Err(ExprError::EvalContract(format!(
            "noise input out of supported range (|v| <= {STRICT_NOISE_MAX_ABS:e})"
        )));
    }
    let mut u = (k as i64) as u64;
    u = (u ^ (u >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    u = (u ^ (u >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    u ^= u >> 31;
    Ok(((u & 0xFFFF_FFFF) as f64) / 4_294_967_296.0)
}

fn ensure_finite(v: f64, ctx: &str) -> Result<f64, ExprError> {
    if v.is_finite() {
        Ok(v)
    } else {
        Err(ExprError::NonFinite(format!(
            "{ctx} yielded non-finite value"
        )))
    }
}

fn python_div(a: f64, b: f64) -> Result<f64, ExprError> {
    if b == 0.0 {
        return Err(ExprError::NonFinite("division by zero".to_owned()));
    }
    ensure_finite(a / b, "division")
}

fn python_floor_div(a: f64, b: f64) -> Result<f64, ExprError> {
    if b == 0.0 {
        return Err(ExprError::NonFinite("floor division by zero".to_owned()));
    }
    ensure_finite((a / b).floor(), "floor division")
}

fn python_mod(a: f64, b: f64) -> Result<f64, ExprError> {
    if b == 0.0 {
        return Err(ExprError::NonFinite("modulo by zero".to_owned()));
    }
    let r = a % b;
    let adjusted = if r != 0.0 && (r < 0.0) != (b < 0.0) {
        r + b
    } else {
        r
    };
    ensure_finite(adjusted, "modulo")
}

fn map_unary(val: Value, f: impl Fn(f64) -> Result<f64, ExprError>) -> Result<Value, ExprError> {
    match val {
        Value::Scalar(s) => Ok(Value::Scalar(f(s)?)),
        Value::Vec(vs) => {
            let mut out = Vec::with_capacity(vs.len());
            for v in vs {
                out.push(f(v)?);
            }
            Ok(Value::Vec(out))
        }
    }
}

fn map_binary(
    lhs: Value,
    rhs: Value,
    f: impl Fn(f64, f64) -> Result<f64, ExprError>,
) -> Result<Value, ExprError> {
    match (lhs, rhs) {
        (Value::Scalar(a), Value::Scalar(b)) => Ok(Value::Scalar(f(a, b)?)),
        (Value::Vec(va), Value::Scalar(b)) => {
            let mut out = Vec::with_capacity(va.len());
            for a in va {
                out.push(f(a, b)?);
            }
            Ok(Value::Vec(out))
        }
        (Value::Scalar(a), Value::Vec(vb)) => {
            let mut out = Vec::with_capacity(vb.len());
            for b in vb {
                out.push(f(a, b)?);
            }
            Ok(Value::Vec(out))
        }
        (Value::Vec(va), Value::Vec(vb)) => {
            if va.len() != vb.len() {
                return Err(ExprError::EvalContract(format!(
                    "mismatched vector lengths: {} vs {}",
                    va.len(),
                    vb.len()
                )));
            }
            let mut out = Vec::with_capacity(va.len());
            for (a, b) in va.into_iter().zip(vb) {
                out.push(f(a, b)?);
            }
            Ok(Value::Vec(out))
        }
    }
}

fn map_ternary(
    a: Value,
    b: Value,
    c: Value,
    f: impl Fn(f64, f64, f64) -> Result<f64, ExprError>,
) -> Result<Value, ExprError> {
    let mut len: Option<usize> = None;
    for item in [&a, &b, &c] {
        if let Value::Vec(v) = item {
            match len {
                None => len = Some(v.len()),
                Some(prev) if prev == v.len() => {}
                Some(prev) => {
                    return Err(ExprError::EvalContract(format!(
                        "mismatched vector lengths: {prev} vs {}",
                        v.len()
                    )));
                }
            }
        }
    }
    let Some(n) = len else {
        let (Value::Scalar(sa), Value::Scalar(sb), Value::Scalar(sc)) = (a, b, c) else {
            unreachable!()
        };
        return Ok(Value::Scalar(f(sa, sb, sc)?));
    };
    let get = |val: &Value, i: usize| match val {
        Value::Scalar(s) => *s,
        Value::Vec(v) => v[i],
    };
    let mut out = Vec::with_capacity(n);
    for i in 0..n {
        out.push(f(get(&a, i), get(&b, i), get(&c, i))?);
    }
    Ok(Value::Vec(out))
}

fn cmp_scalar(op: CompareOp, a: f64, b: f64) -> f64 {
    let ok = match op {
        CompareOp::Eq => a == b,
        CompareOp::NotEq => a != b,
        CompareOp::Lt => a < b,
        CompareOp::LtE => a <= b,
        CompareOp::Gt => a > b,
        CompareOp::GtE => a >= b,
    };
    if ok { 1.0 } else { 0.0 }
}

fn require_nonempty_vec<'a>(val: &'a Value, what: &str) -> Result<&'a [f64], ExprError> {
    match val {
        Value::Vec(v) if !v.is_empty() => {
            if !v.iter().all(|x| x.is_finite()) {
                return Err(ExprError::NonFinite(format!("{what}: non-finite values")));
            }
            Ok(v.as_slice())
        }
        _ => Err(ExprError::EvalContract(format!(
            "{what}: expects a non-empty 1-D vector"
        ))),
    }
}

fn eval_builtin(func: BuiltinFn, mut args: Vec<Value>) -> Result<Value, ExprError> {
    match func {
        BuiltinFn::Sin => map_unary(args.remove(0), |x| Ok(x.sin())),
        BuiltinFn::Cos => map_unary(args.remove(0), |x| Ok(x.cos())),
        BuiltinFn::Tan => map_unary(args.remove(0), |x| Ok(x.tan())),
        BuiltinFn::Sqrt => map_unary(args.remove(0), |x| Ok(x.sqrt())),
        BuiltinFn::Exp => map_unary(args.remove(0), |x| Ok(x.exp())),
        BuiltinFn::Log => map_unary(args.remove(0), |x| Ok(x.ln())),
        BuiltinFn::Abs => map_unary(args.remove(0), |x| Ok(x.abs())),
        BuiltinFn::Floor => map_unary(args.remove(0), |x| Ok(x.floor())),
        BuiltinFn::Ceil => map_unary(args.remove(0), |x| Ok(x.ceil())),
        BuiltinFn::Sign => map_unary(args.remove(0), |x| {
            if x.is_nan() {
                Ok(f64::NAN)
            } else if x > 0.0 {
                Ok(1.0)
            } else if x < 0.0 {
                Ok(-1.0)
            } else {
                Ok(0.0)
            }
        }),
        BuiltinFn::Noise => map_unary(args.remove(0), strict_noise_scalar),
        BuiltinFn::Atan2 => {
            let rhs = args.remove(1);
            let lhs = args.remove(0);
            map_binary(lhs, rhs, |y, x| Ok(y.atan2(x)))
        }
        BuiltinFn::Minimum => {
            let rhs = args.remove(1);
            let lhs = args.remove(0);
            map_binary(lhs, rhs, |a, b| {
                Ok(if a.is_nan() || b.is_nan() {
                    f64::NAN
                } else {
                    a.min(b)
                })
            })
        }
        BuiltinFn::Maximum => {
            let rhs = args.remove(1);
            let lhs = args.remove(0);
            map_binary(lhs, rhs, |a, b| {
                Ok(if a.is_nan() || b.is_nan() {
                    f64::NAN
                } else {
                    a.max(b)
                })
            })
        }
        BuiltinFn::Where => {
            let c = args.remove(2);
            let b = args.remove(1);
            let cond = args.remove(0);
            map_ternary(cond, b, c, |flag, t_val, f_val| {
                if !flag.is_finite() {
                    return Err(ExprError::NonFinite(
                        "where condition must be finite".to_owned(),
                    ));
                }
                Ok(if flag != 0.0 { t_val } else { f_val })
            })
        }
        BuiltinFn::Clip => {
            let hi = args.remove(2);
            let lo = args.remove(1);
            let val = args.remove(0);
            map_ternary(val, lo, hi, |v, l, h| {
                Ok(if v.is_nan() || l.is_nan() || h.is_nan() {
                    f64::NAN
                } else {
                    v.max(l).min(h)
                })
            })
        }
        BuiltinFn::Roll => {
            let shift_val = args.remove(1);
            let vec_val = args.remove(0);
            let slice = require_nonempty_vec(&vec_val, "roll")?;
            let Value::Scalar(s) = shift_val else {
                return Err(ExprError::EvalContract(
                    "roll shift must be an integer scalar".to_owned(),
                ));
            };
            if !s.is_finite() || s.fract() != 0.0 || s.abs() > 1.0e15 {
                return Err(ExprError::EvalContract(
                    "roll shift must be a finite integer".to_owned(),
                ));
            }
            let m = slice.len() as i64;
            let shift = (s as i64).rem_euclid(m) as usize;
            let mut out = vec![0.0; slice.len()];
            for (i, dst) in out.iter_mut().enumerate() {
                let src = (i + slice.len() - shift) % slice.len();
                *dst = slice[src];
            }
            Ok(Value::Vec(out))
        }
        BuiltinFn::Gather => {
            let idx_val = args.remove(1);
            let vec_val = args.remove(0);
            let slice = require_nonempty_vec(&vec_val, "gather")?;
            let indices = require_nonempty_vec(&idx_val, "gather index")?;
            if indices.len() != slice.len() {
                return Err(ExprError::EvalContract(format!(
                    "gather index length {} != vector length {}",
                    indices.len(),
                    slice.len()
                )));
            }
            let m = slice.len() as i64;
            let mut out = Vec::with_capacity(slice.len());
            for &raw_idx in indices {
                if raw_idx.abs() > 1.0e15 {
                    return Err(ExprError::EvalContract(
                        "gather index magnitude out of supported range".to_owned(),
                    ));
                }
                let mapped = (raw_idx as i64).rem_euclid(m) as usize;
                out.push(slice[mapped]);
            }
            Ok(Value::Vec(out))
        }
        BuiltinFn::VSum => {
            let slice = require_nonempty_vec(&args[0], "vsum")?;
            ensure_finite(slice.iter().copied().sum(), "vsum").map(Value::Scalar)
        }
        BuiltinFn::VMean => {
            let slice = require_nonempty_vec(&args[0], "vmean")?;
            let sum: f64 = slice.iter().copied().sum();
            ensure_finite(sum / (slice.len() as f64), "vmean").map(Value::Scalar)
        }
        BuiltinFn::VMin => {
            let slice = require_nonempty_vec(&args[0], "vmin")?;
            let m = slice.iter().copied().fold(f64::INFINITY, f64::min);
            ensure_finite(m, "vmin").map(Value::Scalar)
        }
        BuiltinFn::VMax => {
            let slice = require_nonempty_vec(&args[0], "vmax")?;
            let m = slice.iter().copied().fold(f64::NEG_INFINITY, f64::max);
            ensure_finite(m, "vmax").map(Value::Scalar)
        }
    }
}

fn eval_node(expr: &Expr, env: &HashMap<String, Value>) -> Result<Value, ExprError> {
    match expr {
        Expr::Number(v) | Expr::Const(v) => Ok(Value::Scalar(*v)),
        Expr::Ident(name) => env
            .get(name)
            .cloned()
            .ok_or_else(|| ExprError::InvalidName(format!("name is not allowed: {name}"))),
        Expr::Unary { op, operand } => {
            let val = eval_node(operand, env)?;
            match op {
                UnaryOp::Pos => Ok(val),
                UnaryOp::Neg => map_unary(val, |x| Ok(-x)),
                UnaryOp::Not => Ok(Value::Scalar(if val.as_truthy_scalar()? {
                    0.0
                } else {
                    1.0
                })),
            }
        }
        Expr::Binary { op, left, right } => {
            let l = eval_node(left, env)?;
            let r = eval_node(right, env)?;
            let both_scalar = matches!((&l, &r), (Value::Scalar(_), Value::Scalar(_)));
            match op {
                BinaryOp::Add => map_binary(l, r, |a, b| Ok(a + b)),
                BinaryOp::Sub => map_binary(l, r, |a, b| Ok(a - b)),
                BinaryOp::Mul => map_binary(l, r, |a, b| Ok(a * b)),
                BinaryOp::Div => {
                    if both_scalar {
                        map_binary(l, r, python_div)
                    } else {
                        map_binary(l, r, |a, b| Ok(a / b))
                    }
                }
                BinaryOp::FloorDiv => {
                    if both_scalar {
                        map_binary(l, r, python_floor_div)
                    } else {
                        map_binary(l, r, |a, b| Ok((a / b).floor()))
                    }
                }
                BinaryOp::Mod => {
                    if both_scalar {
                        map_binary(l, r, python_mod)
                    } else {
                        map_binary(l, r, |a, b| {
                            if b == 0.0 {
                                Ok(f64::NAN)
                            } else {
                                let rem = a % b;
                                Ok(if rem != 0.0 && (rem < 0.0) != (b < 0.0) {
                                    rem + b
                                } else {
                                    rem
                                })
                            }
                        })
                    }
                }
            }
        }
        Expr::Pow { base, exp } => {
            let b = eval_node(base, env)?;
            let e = *exp;
            if matches!(&b, Value::Scalar(_)) {
                map_unary(b, |x| {
                    if x == 0.0 && e < 0 {
                        return Err(ExprError::NonFinite(
                            "0.0 raised to a negative power".to_owned(),
                        ));
                    }
                    ensure_finite(x.powi(e), "power")
                })
            } else {
                map_unary(b, |x| Ok(x.powi(e)))
            }
        }
        Expr::BoolOp { op, values } => {
            let is_and = *op == BoolOp::And;
            let mut last = Value::Scalar(if is_and { 1.0 } else { 0.0 });
            for item in values {
                last = eval_node(item, env)?;
                let truthy = last.as_truthy_scalar()?;
                if (is_and && !truthy) || (!is_and && truthy) {
                    return Ok(last);
                }
            }
            Ok(last)
        }
        Expr::Compare {
            left,
            ops,
            comparators,
        } => {
            let mut cur = eval_node(left, env)?;
            if ops.len() == 1 {
                let rhs = eval_node(&comparators[0], env)?;
                let op = ops[0];
                return map_binary(cur, rhs, |a, b| Ok(cmp_scalar(op, a, b)));
            }
            for (&op, comp_expr) in ops.iter().zip(comparators) {
                let rhs = eval_node(comp_expr, env)?;
                let res = map_binary(cur, rhs.clone(), |a, b| Ok(cmp_scalar(op, a, b)))?;
                if !res.as_truthy_scalar()? {
                    return Ok(Value::Scalar(0.0));
                }
                cur = rhs;
            }
            Ok(Value::Scalar(1.0))
        }
        Expr::IfExp { test, body, orelse } => {
            let cond = eval_node(test, env)?.as_truthy_scalar()?;
            if cond {
                eval_node(body, env)
            } else {
                eval_node(orelse, env)
            }
        }
        Expr::Call { func, args } => {
            let mut evaluated = Vec::with_capacity(args.len());
            for arg in args {
                evaluated.push(eval_node(arg, env)?);
            }
            eval_builtin(*func, evaluated)
        }
    }
}

/// Evaluate a precompiled [`StrictExpression`] against an explicit variable map.
///
/// Rejects variables that shadow builtin functions/constants or begin with `_`.
pub fn eval_strict_expression(
    expr: &StrictExpression,
    env: &HashMap<String, Value>,
) -> Result<Value, ExprError> {
    for key in env.keys() {
        if key.starts_with('_') || is_strict_function(key) || is_strict_constant(key) {
            return Err(ExprError::InvalidName(format!(
                "variable shadows builtin or is private: {key}"
            )));
        }
    }
    let out = eval_node(expr.root(), env)?;
    out.ensure_all_finite()?;
    Ok(out)
}

fn check_context_keys(context: &HashMap<String, ContextValue>) -> Result<(), ExprError> {
    for key in context.keys() {
        if key.starts_with('_') || is_strict_function(key) || is_strict_constant(key) {
            return Err(ExprError::InvalidName(format!(
                "variable shadows builtin or is private: {key}"
            )));
        }
    }
    Ok(())
}

fn check_work_budget(fixture_count: usize, work_units: usize) -> Result<(), ExprError> {
    if fixture_count > MAX_FIXTURE_COUNT {
        return Err(ExprError::EvalContract(format!(
            "fixture_count {fixture_count} exceeds maximum {MAX_FIXTURE_COUNT}"
        )));
    }
    if fixture_count.saturating_mul(work_units) > MAX_POST_WORK_UNITS {
        return Err(ExprError::EvalContract(format!(
            "fixture_count ({fixture_count}) * work_units ({work_units}) exceeds {MAX_POST_WORK_UNITS}"
        )));
    }
    Ok(())
}

fn quantize_dmx_u8(values: &[f64]) -> Result<Vec<u8>, ExprError> {
    let mut out = Vec::with_capacity(values.len());
    for &v in values {
        if !v.is_finite() {
            return Err(ExprError::NonFinite(
                "output value is not finite".to_owned(),
            ));
        }
        out.push(v.round_ties_even().clamp(0.0, 255.0) as u8);
    }
    Ok(out)
}

fn v3_base_name_set() -> HashSet<String> {
    let mut set: HashSet<String> = V3_BASE_NAMES.iter().map(|s| (*s).to_owned()).collect();
    for (glyph, _) in GLYPH_ROWS {
        set.insert((*glyph).to_owned());
    }
    set
}

#[derive(Debug, Clone, Deserialize)]
struct RawMacroSpec {
    key: String,
    #[serde(rename = "type", default)]
    param_type: Option<String>,
    #[serde(alias = "min", alias = "min_value", default = "default_zero")]
    min_val: f64,
    #[serde(alias = "max", alias = "max_value", default = "default_one")]
    max_val: f64,
    #[serde(
        alias = "default_value",
        default,
        deserialize_with = "deserialize_opt_f64_or_bool"
    )]
    default: Option<f64>,
}

fn deserialize_opt_f64_or_bool<'de, D>(deserializer: D) -> Result<Option<f64>, D::Error>
where
    D: Deserializer<'de>,
{
    struct OptNumOrBoolVisitor;

    impl<'de> de::Visitor<'de> for OptNumOrBoolVisitor {
        type Value = Option<f64>;

        fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            formatter.write_str("a number, boolean, or null")
        }

        fn visit_none<E: de::Error>(self) -> Result<Self::Value, E> {
            Ok(None)
        }

        fn visit_unit<E: de::Error>(self) -> Result<Self::Value, E> {
            Ok(None)
        }

        fn visit_bool<E: de::Error>(self, v: bool) -> Result<Self::Value, E> {
            Ok(Some(if v { 1.0 } else { 0.0 }))
        }

        fn visit_i64<E: de::Error>(self, v: i64) -> Result<Self::Value, E> {
            Ok(Some(v as f64))
        }

        fn visit_u64<E: de::Error>(self, v: u64) -> Result<Self::Value, E> {
            Ok(Some(v as f64))
        }

        fn visit_f64<E: de::Error>(self, v: f64) -> Result<Self::Value, E> {
            Ok(Some(v))
        }
    }

    deserializer.deserialize_any(OptNumOrBoolVisitor)
}

fn validate_compiled_macro(m: RawMacroSpec, kind_label: &str) -> Result<CompiledMacro, ExprError> {
    let default_val = m.default.unwrap_or(m.min_val);
    if !m.min_val.is_finite()
        || !m.max_val.is_finite()
        || !default_val.is_finite()
        || m.max_val < m.min_val
        || default_val < m.min_val
        || default_val > m.max_val
    {
        return Err(ExprError::InvalidProgram(format!(
            "invalid {kind_label} range/default for '{}'",
            m.key
        )));
    }
    if let Some(ref ptype) = m.param_type {
        match ptype.as_str() {
            "float" => {}
            "int" => {
                if default_val.fract() != 0.0 {
                    return Err(ExprError::InvalidProgram(format!(
                        "{kind_label} '{}' int default must be integral",
                        m.key
                    )));
                }
            }
            "bool" => {
                if default_val != 0.0 && default_val != 1.0 {
                    return Err(ExprError::InvalidProgram(format!(
                        "{kind_label} '{}' bool default must be 0 or 1",
                        m.key
                    )));
                }
            }
            other => {
                return Err(ExprError::InvalidProgram(format!(
                    "unsupported param type: {other}"
                )));
            }
        }
    }
    Ok(CompiledMacro {
        key: m.key,
        min_val: m.min_val,
        max_val: m.max_val,
        default: default_val,
    })
}

const fn default_zero() -> f64 {
    0.0
}
const fn default_one() -> f64 {
    1.0
}
const fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, Deserialize)]
struct RawVarDef {
    name: String,
    expr: String,
}

#[derive(Debug, Clone, Deserialize)]
struct RawEffectProgramV3 {
    kind: String,
    version: u32,
    #[serde(default)]
    macros: Vec<RawMacroSpec>,
    #[serde(default)]
    variables: Vec<RawVarDef>,
    outputs: BTreeMap<String, String>,
}

/// Validated macro descriptor stored inside [`CompiledEffectV3`].
#[derive(Debug, Clone, PartialEq)]
pub struct CompiledMacro {
    pub key: String,
    pub min_val: f64,
    pub max_val: f64,
    pub default: f64,
}

/// Compiled `qascade.effect_program/v3` live effect program.
#[derive(Debug, Clone)]
pub struct CompiledEffectV3 {
    macros: Vec<CompiledMacro>,
    variables: Vec<(String, StrictExpression)>,
    outputs: Vec<(String, StrictExpression)>,
    referenced_fields: Vec<String>,
    output_channels: Vec<String>,
    work_units: usize,
}

impl CompiledEffectV3 {
    /// Parse, validate, and compile a serialized JSON `qascade.effect_program/v3` payload.
    pub fn compile(program_json: &[u8]) -> Result<Self, ExprError> {
        if program_json.len() > MAX_PROGRAM_JSON_BYTES {
            return Err(ExprError::BudgetExceeded(format!(
                "program JSON exceeds {MAX_PROGRAM_JSON_BYTES} bytes"
            )));
        }
        let raw: RawEffectProgramV3 = serde_json::from_slice(program_json)
            .map_err(|e| ExprError::InvalidProgram(format!("invalid JSON: {e}")))?;
        if raw.kind != EFFECT_PROGRAM_KIND || raw.version != EFFECT_PROGRAM_VERSION_V3 {
            return Err(ExprError::InvalidProgram(format!(
                "expected {EFFECT_PROGRAM_KIND}/v{EFFECT_PROGRAM_VERSION_V3}"
            )));
        }
        if !(3..=5).contains(&raw.macros.len()) {
            return Err(ExprError::InvalidProgram(
                "v3 macros must be ordered macro_1 through macro_3, macro_4 or macro_5".to_owned(),
            ));
        }
        let mut allowed = v3_base_name_set();
        let mut macros = Vec::with_capacity(raw.macros.len());
        for (idx, m) in raw.macros.into_iter().enumerate() {
            if m.key != VALID_MACRO_KEYS[idx] {
                return Err(ExprError::InvalidProgram(
                    "v3 macros must be ordered macro_1 through macro_3, macro_4 or macro_5"
                        .to_owned(),
                ));
            }
            let compiled_macro = validate_compiled_macro(m, "macro")?;
            allowed.insert(compiled_macro.key.clone());
            macros.push(compiled_macro);
        }
        if raw.variables.len() > MAX_VARIABLES {
            return Err(ExprError::InvalidProgram(format!(
                "effect program supports at most {MAX_VARIABLES} variables"
            )));
        }
        if raw.outputs.is_empty() {
            return Err(ExprError::InvalidProgram(
                "effect program outputs must not be empty".to_owned(),
            ));
        }
        for ch in raw.outputs.keys() {
            if !PROGRAM_CHANNEL_CODES.contains(&ch.as_str()) {
                return Err(ExprError::InvalidProgram(format!(
                    "unsupported output channel: {ch}"
                )));
            }
        }

        let mut variables = Vec::with_capacity(raw.variables.len());
        let mut referenced = BTreeSet::new();
        let mut work_units = 0usize;
        for row in raw.variables {
            if !is_valid_public_ident(&row.name)
                || allowed.contains(&row.name)
                || is_strict_function(&row.name)
                || is_strict_constant(&row.name)
            {
                return Err(ExprError::InvalidName(format!(
                    "invalid live effect variable: {}",
                    row.name
                )));
            }
            let compiled = compile_strict_expression(&row.expr, &allowed)?;
            work_units = work_units.saturating_add(compiled.node_count());
            for name in compiled.referenced_names() {
                referenced.insert(name.clone());
            }
            allowed.insert(row.name.clone());
            variables.push((row.name, compiled));
        }

        let mut outputs = Vec::with_capacity(raw.outputs.len());
        let mut output_channels = Vec::with_capacity(raw.outputs.len());
        for (ch, expr_src) in raw.outputs {
            let compiled = compile_strict_expression(&expr_src, &allowed)?;
            work_units = work_units.saturating_add(compiled.node_count());
            for name in compiled.referenced_names() {
                referenced.insert(name.clone());
            }
            output_channels.push(ch.clone());
            outputs.push((ch, compiled));
        }

        Ok(Self {
            macros,
            variables,
            outputs,
            referenced_fields: referenced.into_iter().collect(),
            output_channels,
            work_units,
        })
    }

    /// Sorted distinct variable/field names referenced across all variables and outputs.
    #[must_use]
    pub fn referenced_fields(&self) -> &[String] {
        &self.referenced_fields
    }

    /// Declared DMX output channel names.
    #[must_use]
    pub fn output_channels(&self) -> &[String] {
        &self.output_channels
    }

    /// Total compiled AST node work units per fixture.
    #[must_use]
    pub const fn work_units(&self) -> usize {
        self.work_units
    }

    /// Validated macro parameter definitions (`macro_1..macro_k`).
    #[must_use]
    pub fn macros(&self) -> &[CompiledMacro] {
        &self.macros
    }

    /// Evaluate the compiled program across `fixture_count` fixtures, returning rounded & clamped
    /// `0..=255` DMX byte vectors per declared output channel.
    pub fn evaluate(
        &self,
        fixture_count: usize,
        context: &HashMap<String, ContextValue>,
    ) -> Result<HashMap<String, Vec<u8>>, ExprError> {
        check_work_budget(fixture_count, self.work_units)?;
        check_context_keys(context)?;

        let mut env = HashMap::with_capacity(self.referenced_fields.len() + self.macros.len() + 4);
        for field in &self.referenced_fields {
            let default_val = if field == "bpm" { 120.0 } else { 0.0 };
            env.insert(field.clone(), Value::Scalar(default_val));
        }
        env.insert("n".to_owned(), Value::Scalar(fixture_count as f64));
        env.insert("fps".to_owned(), Value::Scalar(40.0));
        for m in &self.macros {
            env.insert(m.key.clone(), Value::Scalar(m.default));
        }
        for (k, v) in context {
            env.insert(k.clone(), v.to_checked_value(k, fixture_count)?);
        }
        for (name, expr) in &self.variables {
            let val = eval_node(expr.root(), &env)?;
            let _ = val.broadcast(fixture_count)?;
            env.insert(name.clone(), val);
        }

        let mut result = HashMap::with_capacity(self.outputs.len());
        for (ch, expr) in &self.outputs {
            let val = eval_node(expr.root(), &env)?;
            let vec_f64 = val.broadcast(fixture_count)?;
            result.insert(ch.clone(), quantize_dmx_u8(&vec_f64)?);
        }
        Ok(result)
    }
}

#[derive(Debug, Clone, Deserialize)]
struct RawIterState {
    name: String,
    #[serde(default)]
    shape: String,
    init: String,
}

#[derive(Debug, Clone, Deserialize)]
struct RawIteration {
    dt: f64,
    steps: String,
    max_steps: usize,
    #[serde(default = "default_hold")]
    overflow: String,
    states: Vec<RawIterState>,
    #[serde(default)]
    variables: Vec<RawVarDef>,
    update: BTreeMap<String, String>,
}

fn default_hold() -> String {
    "hold".to_owned()
}

#[derive(Debug, Clone, Deserialize)]
struct RawEffectProgramV2 {
    kind: String,
    version: u32,
    #[serde(default)]
    params: Vec<RawMacroSpec>,
    #[serde(default)]
    variables: Vec<RawVarDef>,
    #[serde(default)]
    iteration: Option<RawIteration>,
    outputs: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum OverflowMode {
    Hold,
    Error,
}

#[derive(Debug, Clone)]
struct CompiledIteration {
    dt: f64,
    steps: StrictExpression,
    max_steps: usize,
    overflow: OverflowMode,
    tainted_lets: HashSet<String>,
    states: Vec<(String, bool, StrictExpression)>,
    variables: Vec<(String, StrictExpression)>,
    updates: Vec<(String, StrictExpression)>,
}

fn checked_state_value(
    name: &str,
    is_fixture: bool,
    val: Value,
    fixture_count: usize,
) -> Result<Value, ExprError> {
    if is_fixture {
        let vec = val.broadcast(fixture_count)?;
        if vec
            .iter()
            .any(|&x| !x.is_finite() || x.abs() > MAX_STATE_MAGNITUDE)
        {
            return Err(ExprError::NonFinite(format!(
                "state '{name}': values out of supported domain"
            )));
        }
        Ok(Value::Vec(vec))
    } else {
        let Value::Scalar(v) = val else {
            return Err(ExprError::EvalContract(format!(
                "state '{name}': scalar state must remain scalar"
            )));
        };
        if !v.is_finite() || v.abs() > MAX_STATE_MAGNITUDE {
            return Err(ExprError::NonFinite(format!(
                "state '{name}': value out of supported domain"
            )));
        }
        Ok(Value::Scalar(v))
    }
}

/// Compiled `qascade.effect_program/v2` program supporting optional bounded synchronous iteration.
#[derive(Debug, Clone)]
pub struct CompiledEffectV2 {
    params: Vec<CompiledMacro>,
    variables: Vec<(String, StrictExpression)>,
    iteration: Option<CompiledIteration>,
    outputs: Vec<(String, StrictExpression)>,
    referenced_fields: Vec<String>,
    output_channels: Vec<String>,
    work_units: usize,
}

impl CompiledEffectV2 {
    /// Parse, validate, and compile a serialized JSON `qascade.effect_program/v2` payload.
    pub fn compile(program_json: &[u8]) -> Result<Self, ExprError> {
        if program_json.len() > MAX_PROGRAM_JSON_BYTES {
            return Err(ExprError::BudgetExceeded(format!(
                "program JSON exceeds {MAX_PROGRAM_JSON_BYTES} bytes"
            )));
        }
        let raw: RawEffectProgramV2 = serde_json::from_slice(program_json)
            .map_err(|e| ExprError::InvalidProgram(format!("invalid JSON: {e}")))?;
        if raw.kind != EFFECT_PROGRAM_KIND || raw.version != EFFECT_PROGRAM_VERSION_V2 {
            return Err(ExprError::InvalidProgram(format!(
                "expected {EFFECT_PROGRAM_KIND}/v{EFFECT_PROGRAM_VERSION_V2}"
            )));
        }
        if raw.params.len() > 16 {
            return Err(ExprError::InvalidProgram(
                "v2 program exceeds 16 parameters".to_owned(),
            ));
        }
        let v2_reserved: HashSet<&str> = V2_RESERVED_NAMES.into_iter().collect();
        let mut allowed: HashSet<String> = [
            "n", "i", "u", "x", "y", "z", "nx", "ny", "nz", "t", "fps", "energy", "bass", "mid",
            "treble", "onset", "beat", "bpm", "frame_t",
        ]
        .into_iter()
        .map(str::to_owned)
        .collect();
        let mut params = Vec::with_capacity(raw.params.len());
        for p in raw.params {
            if !is_valid_public_ident(&p.key)
                || v2_reserved.contains(p.key.as_str())
                || allowed.contains(&p.key)
                || is_strict_function(&p.key)
                || is_strict_constant(&p.key)
            {
                return Err(ExprError::InvalidProgram(format!(
                    "invalid or reserved v2 param '{}'",
                    p.key
                )));
            }
            let compiled_param = validate_compiled_macro(p, "v2 param")?;
            allowed.insert(compiled_param.key.clone());
            params.push(compiled_param);
        }
        if raw.variables.len() > MAX_VARIABLES {
            return Err(ExprError::InvalidProgram("too many variables".to_owned()));
        }
        let audio_keys: HashSet<&str> = AUDIO_CONTEXT_KEYS.into_iter().collect();
        let mut tainted: HashSet<String> = AUDIO_CONTEXT_KEYS
            .iter()
            .map(|s| (*s).to_owned())
            .chain(std::iter::once("t".to_owned()))
            .collect();
        let mut frozen_lets = HashSet::new();
        let mut tainted_lets = HashSet::new();
        let mut let_names = HashSet::new();
        let mut variables = Vec::new();
        let mut referenced = BTreeSet::new();
        let mut work_units = 0usize;
        for v in raw.variables {
            if !is_valid_public_ident(&v.name)
                || v2_reserved.contains(v.name.as_str())
                || allowed.contains(&v.name)
                || is_strict_function(&v.name)
                || is_strict_constant(&v.name)
            {
                return Err(ExprError::InvalidName(format!(
                    "invalid variable '{}'",
                    v.name
                )));
            }
            let c = compile_strict_expression(&v.expr, &allowed)?;
            work_units = work_units.saturating_add(c.node_count());
            referenced.extend(c.referenced_names().iter().cloned());
            if c.referenced_names().iter().any(|r| tainted.contains(r)) {
                tainted.insert(v.name.clone());
                tainted_lets.insert(v.name.clone());
            } else {
                frozen_lets.insert(v.name.clone());
            }
            let_names.insert(v.name.clone());
            allowed.insert(v.name.clone());
            variables.push((v.name, c));
        }

        let iteration = if let Some(iter_raw) = raw.iteration {
            if !iter_raw.dt.is_finite()
                || !(0.001..=10.0).contains(&iter_raw.dt)
                || !(1..=256).contains(&iter_raw.max_steps)
            {
                return Err(ExprError::InvalidProgram(
                    "invalid iteration dt or max_steps".to_owned(),
                ));
            }
            if !(1..=8).contains(&iter_raw.states.len()) {
                return Err(ExprError::InvalidProgram(
                    "iteration states must have 1..=8 entries".to_owned(),
                ));
            }
            if iter_raw.variables.len() > 32 {
                return Err(ExprError::InvalidProgram(
                    "iteration variables must have at most 32 entries".to_owned(),
                ));
            }
            let overflow = match iter_raw.overflow.as_str() {
                "hold" => OverflowMode::Hold,
                "error" => OverflowMode::Error,
                other => {
                    return Err(ExprError::InvalidProgram(format!(
                        "unsupported iteration overflow mode: {other}"
                    )));
                }
            };
            let mut frozen_ctx: HashSet<String> = allowed
                .iter()
                .filter(|name| !let_names.contains(name.as_str()))
                .cloned()
                .collect();
            frozen_ctx.extend(frozen_lets.iter().cloned());
            frozen_ctx.insert("dt".to_owned());

            let mut step_allowed: HashSet<String> = frozen_ctx
                .iter()
                .filter(|name| !audio_keys.contains(name.as_str()))
                .cloned()
                .collect();
            step_allowed.insert("t".to_owned());
            let steps = compile_strict_expression(&iter_raw.steps, &step_allowed)?;
            work_units = work_units.saturating_add(steps.node_count());
            referenced.extend(steps.referenced_names().iter().cloned());

            let init_allowed: HashSet<String> = frozen_ctx
                .iter()
                .filter(|name| !audio_keys.contains(name.as_str()) && name.as_str() != "t")
                .cloned()
                .collect();
            let mut states = Vec::with_capacity(iter_raw.states.len());
            let mut state_names = HashSet::with_capacity(iter_raw.states.len());
            for st in iter_raw.states {
                if !is_valid_public_ident(&st.name)
                    || v2_reserved.contains(st.name.as_str())
                    || allowed.contains(&st.name)
                    || state_names.contains(&st.name)
                    || is_strict_function(&st.name)
                    || is_strict_constant(&st.name)
                {
                    return Err(ExprError::InvalidName(format!(
                        "invalid iteration state '{}'",
                        st.name
                    )));
                }
                let is_fixture = match st.shape.as_str() {
                    "scalar" => false,
                    "fixture" => true,
                    other => {
                        return Err(ExprError::InvalidProgram(format!(
                            "unsupported iteration state shape: {other}"
                        )));
                    }
                };
                let init_expr = compile_strict_expression(&st.init, &init_allowed)?;
                work_units = work_units.saturating_add(init_expr.node_count());
                referenced.extend(init_expr.referenced_names().iter().cloned());
                state_names.insert(st.name.clone());
                states.push((st.name, is_fixture, init_expr));
            }
            if iter_raw.update.len() != states.len() {
                return Err(ExprError::InvalidProgram(
                    "iteration update keys must exactly match declared states".to_owned(),
                ));
            }

            let mut loop_allowed = init_allowed;
            loop_allowed.extend(state_names.iter().cloned());
            loop_allowed.insert("k".to_owned());
            loop_allowed.insert("sim_t".to_owned());
            let mut iter_vars = Vec::with_capacity(iter_raw.variables.len());
            for iv in iter_raw.variables {
                if !is_valid_public_ident(&iv.name)
                    || v2_reserved.contains(iv.name.as_str())
                    || allowed.contains(&iv.name)
                    || loop_allowed.contains(&iv.name)
                    || is_strict_function(&iv.name)
                    || is_strict_constant(&iv.name)
                {
                    return Err(ExprError::InvalidName(format!(
                        "invalid iteration variable '{}'",
                        iv.name
                    )));
                }
                let c = compile_strict_expression(&iv.expr, &loop_allowed)?;
                work_units = work_units.saturating_add(c.node_count());
                referenced.extend(c.referenced_names().iter().cloned());
                loop_allowed.insert(iv.name.clone());
                iter_vars.push((iv.name, c));
            }
            let mut updates = Vec::with_capacity(states.len());
            for (sname, _, _) in &states {
                let uexpr_src = iter_raw.update.get(sname).ok_or_else(|| {
                    ExprError::InvalidProgram(format!("missing update expression for '{sname}'"))
                })?;
                let c = compile_strict_expression(uexpr_src, &loop_allowed)?;
                work_units = work_units.saturating_add(c.node_count());
                referenced.extend(c.referenced_names().iter().cloned());
                updates.push((sname.clone(), c));
                allowed.insert(sname.clone());
            }
            Some(CompiledIteration {
                dt: iter_raw.dt,
                steps,
                max_steps: iter_raw.max_steps,
                overflow,
                tainted_lets,
                states,
                variables: iter_vars,
                updates,
            })
        } else {
            None
        };

        if raw.outputs.is_empty() {
            return Err(ExprError::InvalidProgram("empty v2 outputs".to_owned()));
        }
        let mut outputs = Vec::with_capacity(raw.outputs.len());
        let mut output_channels = Vec::with_capacity(raw.outputs.len());
        for (ch, expr_src) in raw.outputs {
            if !PROGRAM_CHANNEL_CODES.contains(&ch.as_str()) {
                return Err(ExprError::InvalidProgram(format!(
                    "unsupported output channel: {ch}"
                )));
            }
            let c = compile_strict_expression(&expr_src, &allowed)?;
            work_units = work_units.saturating_add(c.node_count());
            referenced.extend(c.referenced_names().iter().cloned());
            output_channels.push(ch.clone());
            outputs.push((ch, c));
        }

        Ok(Self {
            params,
            variables,
            iteration,
            outputs,
            referenced_fields: referenced.into_iter().collect(),
            output_channels,
            work_units,
        })
    }

    /// Sorted distinct identifiers referenced by the program.
    #[must_use]
    pub fn referenced_fields(&self) -> &[String] {
        &self.referenced_fields
    }

    /// Output DMX channels emitted by the program.
    #[must_use]
    pub fn output_channels(&self) -> &[String] {
        &self.output_channels
    }

    /// Evaluate the v2 program (including bounded synchronous state iteration if present).
    pub fn evaluate(
        &self,
        fixture_count: usize,
        context: &HashMap<String, ContextValue>,
    ) -> Result<HashMap<String, Vec<u8>>, ExprError> {
        let step_mult = self.iteration.as_ref().map_or(1, |it| it.max_steps.max(1));
        check_work_budget(fixture_count, self.work_units.saturating_mul(step_mult))?;
        check_context_keys(context)?;

        let mut env = HashMap::new();
        for field in &self.referenced_fields {
            let default_val = if field == "bpm" { 120.0 } else { 0.0 };
            env.insert(field.clone(), Value::Scalar(default_val));
        }
        env.insert("n".to_owned(), Value::Scalar(fixture_count as f64));
        env.insert("fps".to_owned(), Value::Scalar(40.0));
        for p in &self.params {
            env.insert(p.key.clone(), Value::Scalar(p.default));
        }
        for (k, v) in context {
            env.insert(k.clone(), v.to_checked_value(k, fixture_count)?);
        }
        let frame_t = match env.get("t") {
            Some(Value::Scalar(v)) => *v,
            _ => 0.0,
        };
        env.insert("frame_t".to_owned(), Value::Scalar(frame_t));

        for (name, expr) in &self.variables {
            let val = eval_node(expr.root(), &env)?;
            let _ = val.broadcast(fixture_count)?;
            env.insert(name.clone(), val);
        }
        if let Some(iter) = &self.iteration {
            let audio_keys: HashSet<&str> = AUDIO_CONTEXT_KEYS.into_iter().collect();
            let mut iter_env: HashMap<String, Value> = env
                .iter()
                .filter(|(k, _)| {
                    k.as_str() != "t"
                        && !audio_keys.contains(k.as_str())
                        && !iter.tainted_lets.contains(k.as_str())
                })
                .map(|(k, v)| (k.clone(), v.clone()))
                .collect();
            iter_env.insert("dt".to_owned(), Value::Scalar(iter.dt));
            iter_env.insert("frame_t".to_owned(), Value::Scalar(frame_t));

            let mut steps_env = iter_env.clone();
            steps_env.insert("t".to_owned(), Value::Scalar(frame_t));
            let Value::Scalar(raw_steps) = eval_node(iter.steps.root(), &steps_env)? else {
                return Err(ExprError::EvalContract(
                    "iteration steps must evaluate to a scalar".to_owned(),
                ));
            };
            if !raw_steps.is_finite() || raw_steps < 0.0 {
                return Err(ExprError::EvalContract(
                    "iteration steps must be finite and non-negative".to_owned(),
                ));
            }
            let floored = raw_steps.floor();
            let count = if floored > (iter.max_steps as f64) {
                match iter.overflow {
                    OverflowMode::Hold => iter.max_steps,
                    OverflowMode::Error => {
                        return Err(ExprError::BudgetExceeded(format!(
                            "iteration steps {} exceeds max_steps {} (overflow=error)",
                            floored as u64, iter.max_steps
                        )));
                    }
                }
            } else {
                floored as usize
            };
            let mut states_map: HashMap<String, Value> = HashMap::with_capacity(iter.states.len());
            for (name, is_fixture, init_expr) in &iter.states {
                let init_val = eval_node(init_expr.root(), &iter_env)?;
                let bound = checked_state_value(name, *is_fixture, init_val, fixture_count)?;
                iter_env.insert(name.clone(), bound.clone());
                states_map.insert(name.clone(), bound);
            }
            for k in 0..count {
                iter_env.insert("k".to_owned(), Value::Scalar(k as f64));
                iter_env.insert("sim_t".to_owned(), Value::Scalar((k as f64) * iter.dt));
                for (vname, vexpr) in &iter.variables {
                    let val = eval_node(vexpr.root(), &iter_env)?;
                    let _ = val.broadcast(fixture_count)?;
                    iter_env.insert(vname.clone(), val);
                }
                let mut next_states = Vec::with_capacity(iter.updates.len());
                for (idx, (sname, uexpr)) in iter.updates.iter().enumerate() {
                    let val = eval_node(uexpr.root(), &iter_env)?;
                    let bound = checked_state_value(sname, iter.states[idx].1, val, fixture_count)?;
                    next_states.push((sname.clone(), bound));
                }
                for (sname, val) in next_states {
                    iter_env.insert(sname.clone(), val.clone());
                    states_map.insert(sname, val);
                }
            }
            for (sname, val) in states_map {
                env.insert(sname, val);
            }
        }

        let mut result = HashMap::with_capacity(self.outputs.len());
        for (ch, expr) in &self.outputs {
            let vec_f64 = eval_node(expr.root(), &env)?.broadcast(fixture_count)?;
            result.insert(ch.clone(), quantize_dmx_u8(&vec_f64)?);
        }
        Ok(result)
    }
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
struct RawClipPostProgram {
    name: String,
    outputs: BTreeMap<String, String>,
    #[serde(default)]
    reference_track: String,
    #[serde(default = "default_true")]
    enabled: bool,
    #[serde(default)]
    parameters: HashMap<String, f64>,
    #[serde(default)]
    precharge_ms: Option<i64>,
    #[serde(default)]
    intent: String,
    #[serde(default)]
    signal_chain: Option<Vec<RawSignalChainStep>>,
}

/// Compiled bounded per-clip DMX post-processing program (`ClipPostProgram`).
#[derive(Debug, Clone)]
pub struct CompiledClipPost {
    name: String,
    enabled: bool,
    reference_track: String,
    parameters: HashMap<String, f64>,
    precharge_ms: Option<u32>,
    outputs: Vec<(String, StrictExpression)>,
    signal_chain: Vec<SignalChainStep>,
    referenced_fields: Vec<String>,
    output_channels: Vec<String>,
    work_units: usize,
}

fn post_allowed_names() -> HashSet<String> {
    let mut set = HashSet::new();
    for name in POST_CONTEXT_NAMES {
        set.insert((*name).to_owned());
    }
    for ch in PROGRAM_CHANNEL_CODES {
        set.insert((*ch).to_owned());
        set.insert(format!("ref_{ch}"));
    }
    for p in VALID_POST_PARAM_KEYS {
        set.insert(p.to_owned());
    }
    set
}

impl CompiledClipPost {
    /// Parse, validate, and compile a serialized JSON `ClipPostProgram`.
    pub fn compile(program_json: &[u8]) -> Result<Self, ExprError> {
        if program_json.len() > MAX_PROGRAM_JSON_BYTES {
            return Err(ExprError::BudgetExceeded(format!(
                "clip post program JSON exceeds {MAX_PROGRAM_JSON_BYTES} bytes"
            )));
        }
        let raw: RawClipPostProgram = serde_json::from_slice(program_json)
            .map_err(|e| ExprError::InvalidProgram(format!("invalid ClipPostProgram JSON: {e}")))?;
        let trimmed_name = raw.name.trim();
        if trimmed_name.is_empty() || trimmed_name.chars().count() > 64 {
            return Err(ExprError::InvalidProgram(
                "ClipPostProgram.name must be 1..64 non-whitespace chars".to_owned(),
            ));
        }
        if raw.outputs.is_empty()
            || raw
                .outputs
                .keys()
                .any(|k| !PROGRAM_CHANNEL_CODES.contains(&k.as_str()))
        {
            return Err(ExprError::InvalidProgram(
                "ClipPostProgram.outputs must map valid PROGRAM_CHANNEL_CODES".to_owned(),
            ));
        }
        if raw.reference_track.chars().count() > 128 {
            return Err(ExprError::InvalidProgram(
                "ClipPostProgram.reference_track exceeds 128 chars".to_owned(),
            ));
        }
        for (k, &v) in &raw.parameters {
            if !VALID_POST_PARAM_KEYS.contains(&k.as_str()) {
                return Err(ExprError::InvalidProgram(format!(
                    "invalid ClipPostProgram parameter key: {k}"
                )));
            }
            if !v.is_finite() || !(-10_000.0..=10_000.0).contains(&v) {
                return Err(ExprError::InvalidProgram(format!(
                    "ClipPostProgram parameter '{k}' must be finite within [-10000, 10000]"
                )));
            }
        }
        let precharge_ms = match raw.precharge_ms {
            None => None,
            Some(ms) if (1..=5000).contains(&ms) => Some(ms as u32),
            Some(_) => {
                return Err(ExprError::InvalidProgram(
                    "ClipPostProgram.precharge_ms must be 1..5000".to_owned(),
                ));
            }
        };
        if raw.intent.chars().count() > 1024 {
            return Err(ExprError::InvalidProgram(
                "ClipPostProgram.intent exceeds 1024 chars".to_owned(),
            ));
        }

        let allowed = post_allowed_names();
        let mut outputs = Vec::with_capacity(raw.outputs.len());
        let mut output_channels = Vec::with_capacity(raw.outputs.len());
        let mut referenced = BTreeSet::new();
        let mut expr_nodes = 0usize;
        for (ch, expr_src) in raw.outputs {
            let compiled = compile_strict_expression(&expr_src, &allowed)?;
            expr_nodes = expr_nodes.saturating_add(compiled.node_count());
            for name in compiled.referenced_names() {
                if allowed.contains(name) {
                    referenced.insert(name.clone());
                }
            }
            output_channels.push(ch.clone());
            outputs.push((ch, compiled));
        }

        let signal_chain = if let Some(rows) = raw.signal_chain {
            if outputs.len() != 1 {
                return Err(ExprError::InvalidProgram(
                    "ClipPostProgram with signal_chain must bind exactly one output channel"
                        .to_owned(),
                ));
            }
            let steps = prepare_chain(&rows)?;
            referenced.extend(context_fields(&steps, &outputs[0].0));
            steps
        } else {
            Vec::new()
        };

        let work_units = expr_nodes.saturating_add(signal_chain.len().saturating_mul(4));
        Ok(Self {
            name: trimmed_name.to_owned(),
            enabled: raw.enabled,
            reference_track: raw.reference_track,
            parameters: raw.parameters,
            precharge_ms,
            outputs,
            signal_chain,
            referenced_fields: referenced.into_iter().collect(),
            output_channels,
            work_units,
        })
    }

    /// Program display name (trimmed).
    #[must_use]
    pub fn name(&self) -> &str {
        &self.name
    }

    /// Whether this post-process program is enabled.
    #[must_use]
    pub const fn enabled(&self) -> bool {
        self.enabled
    }

    /// Optional referenced track name/id.
    #[must_use]
    pub fn reference_track(&self) -> &str {
        &self.reference_track
    }

    /// Optional pump precharge lead override in milliseconds (`1..=5000`).
    #[must_use]
    pub const fn precharge_ms(&self) -> Option<u32> {
        self.precharge_ms
    }

    /// Sorted distinct identifiers referenced by expressions and signal chain steps.
    #[must_use]
    pub fn referenced_fields(&self) -> &[String] {
        &self.referenced_fields
    }

    /// Declared output channel names.
    #[must_use]
    pub fn output_channels(&self) -> &[String] {
        &self.output_channels
    }

    /// Work units charged per fixture (`sum(node_counts) + signal_chain.len() * 4`).
    #[must_use]
    pub const fn work_units(&self) -> usize {
        self.work_units
    }

    /// Evaluate unquantized float64 outputs clamped to `[0.0, 255.0]` (matching `ClipPostProgramEvaluator`).
    pub fn evaluate_f64(
        &self,
        fixture_count: usize,
        context: &HashMap<String, ContextValue>,
    ) -> Result<HashMap<String, Vec<f64>>, ExprError> {
        check_work_budget(fixture_count, self.work_units)?;
        check_context_keys(context)?;

        let mut env =
            HashMap::with_capacity(self.referenced_fields.len() + self.parameters.len() + 2);
        for field in &self.referenced_fields {
            let default_val = if field == "duration" { 1.0 } else { 0.0 };
            env.insert(field.clone(), Value::Scalar(default_val));
        }
        for (k, &v) in &self.parameters {
            env.insert(k.clone(), Value::Scalar(v));
        }
        for (k, v) in context {
            env.insert(k.clone(), v.to_checked_value(k, fixture_count)?);
        }

        let mut result = HashMap::with_capacity(self.outputs.len());
        for (ch, expr) in &self.outputs {
            let val = eval_node(expr.root(), &env)?;
            let mut vec_f64 = val.broadcast(fixture_count)?;
            for x in &mut vec_f64 {
                *x = x.clamp(0.0, 255.0);
            }
            result.insert(ch.clone(), vec_f64);
        }

        if !self.signal_chain.is_empty() {
            let ch = &self.outputs[0].0;
            if let Some(samples) = result.get_mut(ch) {
                let norm: Vec<f64> = samples.iter().map(|&v| v / 255.0).collect();
                let processed = run_chain(&norm, &self.signal_chain, ch, &env);
                for (dst, src) in samples.iter_mut().zip(processed) {
                    *dst = (src * 255.0).clamp(0.0, 255.0);
                }
            }
        }
        Ok(result)
    }

    /// Evaluate and quantize DMX outputs to rounded & clamped `Vec<u8>` (`0..=255`).
    pub fn evaluate(
        &self,
        fixture_count: usize,
        context: &HashMap<String, ContextValue>,
    ) -> Result<HashMap<String, Vec<u8>>, ExprError> {
        let floats = self.evaluate_f64(fixture_count, context)?;
        let mut out = HashMap::with_capacity(floats.len());
        for (ch, vals) in floats {
            out.insert(ch, quantize_dmx_u8(&vals)?);
        }
        Ok(out)
    }
}
