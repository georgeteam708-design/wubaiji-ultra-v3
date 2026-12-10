//! Sandboxed strict math expression AST compiler and bounded vector VM for Wubaiji ULTRA.
//!
//! Enforces exact parity with the frozen strict contract in `src/utils/safe_expression.py`,
//! `src/engine/effect_v3_playback.py`, `src/engine/clip_post_program.py`, and
//! `golden_baselines/contracts/effect_v3_and_clip_post_ast_vectors.json`.

pub mod error;
pub mod parser;
pub mod signal_chain;
pub mod vm;

pub use error::ExprError;
pub use parser::{
    Expr, ExprLimits, STRICT_FUNCTION_NAMES, STRICT_MAX_CALLS, STRICT_MAX_DEPTH, STRICT_MAX_LEN,
    STRICT_MAX_LITERAL_ABS, STRICT_MAX_LITERALS, STRICT_MAX_NODES, STRICT_MAX_POW_EXP,
    StrictExpression, compile_strict_expression, compile_strict_expression_with_limits,
};
pub use signal_chain::{MAX_SIGNAL_CHAIN_STEPS, SignalChainStep, prepare_chain, run_chain};
pub use vm::{
    CompiledClipPost, CompiledEffectV2, CompiledEffectV3, ContextValue, EFFECT_PROGRAM_KIND,
    EFFECT_PROGRAM_VERSION_V2, EFFECT_PROGRAM_VERSION_V3, MAX_FIXTURE_COUNT, MAX_POST_WORK_UNITS,
    MAX_PROGRAM_JSON_BYTES, MAX_VARIABLES, PROGRAM_CHANNEL_CODES, STRICT_NOISE_MAX_ABS, Value,
    eval_strict_expression, sample_glyph, strict_noise_scalar,
};
