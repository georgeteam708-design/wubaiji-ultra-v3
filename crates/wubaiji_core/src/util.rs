//! Shared safe PyO3 extraction, locking, and submodule registration helpers.

use std::sync::{Mutex, MutexGuard};

use pyo3::buffer::PyBuffer;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyByteArray, PyBytes, PyMemoryView, PyString};

/// Acquire a `Mutex` guard without panicking if a prior holder panicked.
#[inline]
pub(crate) fn lock_unpoison<T>(mutex: &Mutex<T>) -> MutexGuard<'_, T> {
    mutex
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
}

/// Extract an owned byte vector from `bytes`, `bytearray`, `memoryview`, or any C-contiguous
/// Python buffer-protocol object (including typed `memoryview` / NumPy arrays).
pub(crate) fn extract_bytes_vec(obj: &Bound<'_, PyAny>, field: &str) -> PyResult<Vec<u8>> {
    if let Ok(b) = obj.cast::<PyBytes>() {
        return Ok(b.as_bytes().to_vec());
    }
    if let Ok(ba) = obj.cast::<PyByteArray>() {
        return Ok(ba.to_vec());
    }
    let py = obj.py();
    if let Ok(buf) = PyBuffer::<u8>::get(obj) {
        return buf.to_vec(py).map_err(|err| {
            PyValueError::new_err(format!("failed to read byte buffer for '{field}': {err}"))
        });
    }
    if let Ok(mv) = PyMemoryView::from(obj) {
        let byte_view = mv.call_method1("cast", ("B",)).map_err(|err| {
            PyValueError::new_err(format!("failed to view '{field}' as bytes: {err}"))
        })?;
        let buf = PyBuffer::<u8>::get(&byte_view).map_err(|err| {
            PyValueError::new_err(format!("failed to borrow byte buffer for '{field}': {err}"))
        })?;
        return buf.to_vec(py).map_err(|err| {
            PyValueError::new_err(format!("failed to copy byte buffer for '{field}': {err}"))
        });
    }
    Err(PyValueError::new_err(format!(
        "'{field}' must be bytes, bytearray, or a readable buffer object"
    )))
}

/// Extract UTF-8 bytes from either a bytes-like buffer or a Python `str`.
pub(crate) fn extract_bytes_or_str(obj: &Bound<'_, PyAny>, field: &str) -> PyResult<Vec<u8>> {
    if let Ok(s) = obj.cast::<PyString>() {
        return Ok(s.to_str()?.as_bytes().to_vec());
    }
    extract_bytes_vec(obj, field)
}

/// Extract an exact fixed-size byte array `[u8; N]`, raising `PyValueError` on length mismatch.
pub(crate) fn extract_fixed_bytes<const N: usize>(
    obj: &Bound<'_, PyAny>,
    field: &str,
) -> PyResult<[u8; N]> {
    let raw = extract_bytes_vec(obj, field)?;
    let actual = raw.len();
    raw.try_into().map_err(|_| {
        PyValueError::new_err(format!(
            "invalid length for '{field}': expected {N} bytes, got {actual}"
        ))
    })
}

/// Attach `sub` to `parent` and register `_wubaiji_core.<name>` in `sys.modules` so both
/// `import _wubaiji_core.<name>` and `from _wubaiji_core.<name> import ...` work seamlessly.
pub(crate) fn register_submodule(
    py: Python<'_>,
    parent: &Bound<'_, PyModule>,
    name: &str,
    sub: &Bound<'_, PyModule>,
) -> PyResult<()> {
    let full_name = format!("_wubaiji_core.{name}");
    sub.setattr("__name__", &full_name)?;
    sub.setattr("__package__", "_wubaiji_core")?;
    parent.add_submodule(sub)?;
    let sys_modules = py.import("sys")?.getattr("modules")?;
    sys_modules.set_item(&full_name, sub)?;
    Ok(())
}
