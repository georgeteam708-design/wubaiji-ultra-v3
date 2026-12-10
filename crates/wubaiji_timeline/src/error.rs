//! Error types returned by `wubaiji_timeline` (zero panics on untrusted input).

use thiserror::Error;

/// Unified error type mapped cleanly to `PyValueError` / `PyRuntimeError` at the PyO3 layer.
#[derive(Debug, Error, Clone, PartialEq)]
pub enum TimelineError {
    /// Deserialization of msgpack or JSON `ProjectDocument` failed.
    #[error("invalid project document: {0}")]
    InvalidDocument(String),

    /// Caller passed invalid dimensions, sample rates, byte buffer lengths, or ranges.
    #[error("invalid argument: {0}")]
    InvalidArgument(String),

    /// Embedded expression or post-process program failed validation or runtime constraints.
    #[error("expression error: {0}")]
    Expression(String),
}

impl From<wubaiji_expr::ExprError> for TimelineError {
    fn from(value: wubaiji_expr::ExprError) -> Self {
        Self::Expression(value.to_string())
    }
}
