//! Error types for strict math expression compilation and bounded evaluation.

use thiserror::Error;

/// Unified error returned when compiling or evaluating untrusted effect/post programs.
///
/// Maps directly to `PyValueError` at the Python FFI boundary; never panics on untrusted input.
#[derive(Debug, Error, Clone, PartialEq)]
pub enum ExprError {
    /// Source exceeded length limit or contained forbidden syntax / tokens.
    #[error("syntax error: {0}")]
    Syntax(String),

    /// Expression violated a sandbox AST allowlist rule (attribute, subscript, lambda, string, etc.).
    #[error("forbidden expression construct: {0}")]
    Forbidden(String),

    /// Expression violated a structural budget (node count, nesting depth, literal count, call count, exponent).
    #[error("expression budget exceeded: {0}")]
    BudgetExceeded(String),

    /// Referenced identifier is undeclared, private (`_*`), or shadows a builtin function/constant.
    #[error("invalid identifier: {0}")]
    InvalidName(String),

    /// Program JSON schema or field constraint is invalid.
    #[error("invalid program schema: {0}")]
    InvalidProgram(String),

    /// Fixture count or `fixture_count * work_units` budget exceeded, or vector shape mismatch.
    #[error("evaluation contract violated: {0}")]
    EvalContract(String),

    /// Computation or input yielded `NaN`, `+inf`, `-inf`, or division/modulo by zero.
    #[error("non-finite evaluation value: {0}")]
    NonFinite(String),
}
