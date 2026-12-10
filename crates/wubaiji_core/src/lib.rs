//! Native Rust core extension (`_wubaiji_core`) for Wubaiji ULTRA.
//!
//! Exposes five zero-panic, GIL-releasing submodules matching `docs/architecture/RUST_CORE_SPEC.md`:
//! - `_wubaiji_core.dmx`
//! - `_wubaiji_core.timeline`
//! - `_wubaiji_core.expr`
//! - `_wubaiji_core.io`
//! - `_wubaiji_core.dx12`

mod dmx;
mod dx12;
mod expr;
mod io;
mod timeline;
mod util;

use pyo3::prelude::*;

/// Returns the crate semantic version string.
#[pyfunction]
#[must_use]
pub const fn core_version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

/// Returns the expected native DX12 engine C ABI major version (`== 3`).
#[pyfunction]
#[must_use]
pub const fn dx12_abi_version() -> u32 {
    wubaiji_dx12_ffi::WUBAIJI_DX12_ABI_VERSION
}

#[pymodule]
fn _wubaiji_core(py: Python<'_>, m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(core_version, m)?)?;
    m.add_function(wrap_pyfunction!(dx12_abi_version, m)?)?;
    dmx::register(py, m)?;
    timeline::register(py, m)?;
    expr::register(py, m)?;
    io::register(py, m)?;
    dx12::register(py, m)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::{core_version, dx12_abi_version};

    #[test]
    fn core_version_is_non_empty_semver() {
        let ver = core_version();
        assert!(!ver.is_empty());
        assert_eq!(ver.split('.').count(), 3);
        assert_eq!(ver, "0.1.0");
    }

    #[test]
    fn dx12_abi_version_matches_v3_contract() {
        assert_eq!(dx12_abi_version(), 3);
    }
}
