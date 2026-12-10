//! Error types returned by `wubaiji_dmx`.

use thiserror::Error;

/// Unified error type for DMX mixing, safety interlock validation, packet
/// encoding, and paced hardware output.
#[derive(Debug, Error)]
pub enum DmxError {
    /// Caller supplied an unknown mixing layer identifier string.
    #[error("unknown DMX layer id: '{0}'")]
    InvalidLayer(String),

    /// A fixed-size DMX buffer did not match the expected byte length.
    #[error("invalid length for {field}: expected {expected} bytes, got {actual}")]
    InvalidLength {
        field: &'static str,
        expected: usize,
        actual: usize,
    },

    /// Numeric range, domain invariant, or address validation failed.
    #[error("invalid argument: {0}")]
    InvalidArgument(String),

    /// JSON configuration payload could not be parsed.
    #[error("invalid JSON payload: {0}")]
    InvalidJson(#[from] serde_json::Error),

    /// Underlying socket or OS I/O error.
    #[error("I/O error: {0}")]
    Io(#[from] std::io::Error),

    /// Attempted to start an [`crate::OutputPacer`] that is already active.
    #[error("output pacer is already running")]
    PacerAlreadyRunning,

    /// Win32 high-resolution waitable timer creation or arming failed.
    #[error("high-resolution timer error: {0}")]
    Timer(String),
}
