//! Typed error definitions for `wubaiji_io` (zero panics on untrusted input).

use thiserror::Error;

/// Unified error type returned by all `wubaiji_io` operations.
#[derive(Debug, Error)]
pub enum WubaijiIoError {
    /// Invalid argument or out-of-range parameter.
    #[error("invalid argument: {0}")]
    InvalidInput(String),

    /// Compression or decompression failure.
    #[error("codec error: {0}")]
    Codec(String),

    /// Malformed, truncated, or tampered binary/msgpack data.
    #[error("corrupt data: {0}")]
    CorruptData(String),

    /// Snapshot or archive entry not found.
    #[error("not found: {0}")]
    NotFound(String),

    /// XML parsing or safety validation error.
    #[error("xml error: {0}")]
    Xml(String),

    /// ZIP archive / ZipCrypto error.
    #[error("zip error: {0}")]
    Zip(String),

    /// Windows WASAPI / audio device error.
    #[error("audio error: {0}")]
    Audio(String),

    /// Underlying filesystem I/O error.
    #[error("io error: {0}")]
    Io(#[from] std::io::Error),
}
