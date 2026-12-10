//! PyO3 bindings for `_wubaiji_core.timeline` (`wubaiji_timeline`).

use std::sync::{Arc, Mutex};

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PySequence};

use wubaiji_timeline::{
    CurvePoint, TimelineError, TimelineEvaluator as RustTimelineEvaluator,
    catmull_rom_2d as rust_catmull_rom_2d,
    evaluate_curve_batch_bytes as rust_evaluate_curve_batch_bytes,
    evaluate_curve_scalar as rust_evaluate_curve_scalar, motor_slew_clamp as rust_motor_slew_clamp,
    rdp_simplify as rust_rdp_simplify, zipcrypto_decrypt as rust_zipcrypto_decrypt,
    zipcrypto_encrypt as rust_zipcrypto_encrypt,
    zipcrypto_keys_from_password as rust_zipcrypto_keys_from_password,
    zipcrypto_keystream as rust_zipcrypto_keystream,
};

use crate::util::{extract_bytes_or_str, extract_bytes_vec, lock_unpoison, register_submodule};

fn map_timeline_err(err: TimelineError) -> PyErr {
    PyValueError::new_err(err.to_string())
}

fn parse_curve_points(points: &Bound<'_, PyAny>) -> PyResult<Vec<CurvePoint>> {
    let seq = points.cast::<PySequence>().map_err(|_| {
        PyValueError::new_err("points must be a sequence of (x, y, c1x, c1y, c2x, c2y) tuples")
    })?;
    let len = seq.len()?;
    let mut out = Vec::with_capacity(len);
    for idx in 0..len {
        let item = seq.get_item(idx)?;
        if let Ok((x, y, c1x, c1y, c2x, c2y)) =
            item.extract::<(f64, f64, Option<f64>, Option<f64>, Option<f64>, Option<f64>)>()
        {
            out.push(CurvePoint {
                x,
                y,
                c1x,
                c1y,
                c2x,
                c2y,
            });
        } else if let Ok((x, y)) = item.extract::<(f64, f64)>() {
            out.push(CurvePoint::linear(x, y));
        } else {
            return Err(PyValueError::new_err(format!(
                "curve point at index {idx} must be a 6-tuple (x, y, c1x, c1y, c2x, c2y) or 2-tuple (x, y)"
            )));
        }
    }
    Ok(out)
}

/// Bit-exact monotonic cubic Bezier (32-subdiv) / linear curve evaluation.
#[pyfunction]
fn evaluate_curve_scalar(points: &Bound<'_, PyAny>, x: f64) -> PyResult<f64> {
    let pts = parse_curve_points(points)?;
    Ok(rust_evaluate_curve_scalar(&pts, x))
}

/// Vectorized little-endian float64 array curve evaluation (releases GIL).
#[pyfunction]
fn evaluate_curve_batch<'py>(
    py: Python<'py>,
    points: &Bound<'py, PyAny>,
    xs: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyBytes>> {
    let pts = parse_curve_points(points)?;
    let raw_xs = extract_bytes_vec(xs, "xs")?;
    let out = py
        .detach(|| rust_evaluate_curve_batch_bytes(&pts, &raw_xs))
        .map_err(map_timeline_err)?;
    Ok(PyBytes::new(py, &out))
}

/// Open-chain Euclidean Ramer-Douglas-Peucker simplification (releases GIL).
#[pyfunction]
fn rdp_simplify(py: Python<'_>, pts: Vec<(f64, f64)>, eps: f64) -> Vec<(f64, f64)> {
    py.detach(|| {
        let arr: Vec<[f64; 2]> = pts.into_iter().map(|(x, y)| [x, y]).collect();
        rust_rdp_simplify(&arr, eps)
            .into_iter()
            .map(|[x, y]| (x, y))
            .collect()
    })
}

/// Centripetal Catmull-Rom 2D polyline densification (releases GIL).
#[pyfunction]
#[pyo3(signature = (ctrl, per_seg, closed = false))]
fn catmull_rom_2d(
    py: Python<'_>,
    ctrl: Vec<(f64, f64)>,
    per_seg: usize,
    closed: bool,
) -> Vec<(f64, f64)> {
    py.detach(|| {
        let arr: Vec<[f64; 2]> = ctrl.into_iter().map(|(x, y)| [x, y]).collect();
        rust_catmull_rom_2d(&arr, per_seg, closed)
            .into_iter()
            .map(|[x, y]| (x, y))
            .collect()
    })
}

/// Frame-to-frame Euclidean slew-rate clamp on `(x, y)` motor paths (releases GIL).
#[pyfunction]
fn motor_slew_clamp(
    py: Python<'_>,
    x: Vec<f64>,
    y: Vec<f64>,
    max_step: f64,
) -> PyResult<(Vec<f64>, Vec<f64>)> {
    py.detach(|| rust_motor_slew_clamp(&x, &y, max_step))
        .map_err(map_timeline_err)
}

/// Decrypt a PKWARE Info-ZIP ZipCrypto stream using internal keys `(k0, k1, k2)` (releases GIL).
#[pyfunction]
fn zipcrypto_decrypt<'py>(
    py: Python<'py>,
    cipher: &Bound<'py, PyAny>,
    k0: u32,
    k1: u32,
    k2: u32,
) -> PyResult<Bound<'py, PyBytes>> {
    let raw = extract_bytes_vec(cipher, "cipher")?;
    let plain = py.detach(|| rust_zipcrypto_decrypt(&raw, k0, k1, k2));
    Ok(PyBytes::new(py, &plain))
}

/// Encrypt bytes with PKWARE Info-ZIP ZipCrypto using internal keys `(k0, k1, k2)` (releases GIL).
#[pyfunction]
fn zipcrypto_encrypt<'py>(
    py: Python<'py>,
    plain: &Bound<'py, PyAny>,
    k0: u32,
    k1: u32,
    k2: u32,
) -> PyResult<Bound<'py, PyBytes>> {
    let raw = extract_bytes_vec(plain, "plain")?;
    let cipher = py.detach(|| rust_zipcrypto_encrypt(&raw, k0, k1, k2));
    Ok(PyBytes::new(py, &cipher))
}

/// Derive Info-ZIP ZipCrypto internal keys `(k0, k1, k2)` from raw password bytes.
#[pyfunction]
fn zipcrypto_keys_from_password(password: &Bound<'_, PyAny>) -> PyResult<(u32, u32, u32)> {
    let raw = extract_bytes_vec(password, "password")?;
    Ok(rust_zipcrypto_keys_from_password(&raw))
}

/// Generate `length` bytes of Info-ZIP ZipCrypto keystream from internal keys `(k0, k1, k2)`.
#[pyfunction]
fn zipcrypto_keystream<'py>(
    py: Python<'py>,
    length: usize,
    k0: u32,
    k1: u32,
    k2: u32,
) -> Bound<'py, PyBytes> {
    let ks = py.detach(|| rust_zipcrypto_keystream(length, k0, k1, k2));
    PyBytes::new(py, &ks)
}

/// Deterministic multi-track timeline evaluator with parallel `rayon` baking.
#[pyclass(name = "TimelineEvaluator")]
pub struct PyTimelineEvaluator {
    inner: Arc<Mutex<RustTimelineEvaluator>>,
}

#[pymethods]
impl PyTimelineEvaluator {
    #[new]
    fn new() -> Self {
        Self {
            inner: Arc::new(Mutex::new(RustTimelineEvaluator::new())),
        }
    }

    fn load_document_msgpack(&self, py: Python<'_>, payload: &Bound<'_, PyAny>) -> PyResult<()> {
        let raw = extract_bytes_vec(payload, "payload")?;
        let inner = Arc::clone(&self.inner);
        py.detach(|| lock_unpoison(&inner).load_document_msgpack(&raw))
            .map_err(map_timeline_err)
    }

    fn load_document_json(&self, py: Python<'_>, payload: &Bound<'_, PyAny>) -> PyResult<()> {
        let raw = extract_bytes_or_str(payload, "payload")?;
        let inner = Arc::clone(&self.inner);
        py.detach(|| lock_unpoison(&inner).load_document_json(&raw))
            .map_err(map_timeline_err)
    }

    fn reset_consumption(&self) {
        lock_unpoison(&self.inner).reset_consumption();
    }

    fn set_light_suppressed(&self, suppressed: bool) {
        lock_unpoison(&self.inner).set_light_suppressed(suppressed);
    }

    fn universes(&self) -> Vec<u16> {
        lock_unpoison(&self.inner).universes().to_vec()
    }

    fn evaluate_at<'py>(&self, py: Python<'py>, position_s: f64) -> PyResult<Bound<'py, PyDict>> {
        let inner = Arc::clone(&self.inner);
        let frames = py
            .detach(|| lock_unpoison(&inner).evaluate_at(position_s))
            .map_err(map_timeline_err)?;
        let out = PyDict::new(py);
        for (u, buf) in frames {
            out.set_item(u, PyBytes::new(py, &buf))?;
        }
        Ok(out)
    }

    fn render_at<'py>(&self, py: Python<'py>, position_s: f64) -> PyResult<Bound<'py, PyDict>> {
        let inner = Arc::clone(&self.inner);
        let frames = py
            .detach(|| lock_unpoison(&inner).render_at(position_s))
            .map_err(map_timeline_err)?;
        let out = PyDict::new(py);
        for (u, buf) in frames {
            out.set_item(u, PyBytes::new(py, &buf))?;
        }
        Ok(out)
    }

    fn render_playback_at<'py>(
        &self,
        py: Python<'py>,
        position_s: f64,
    ) -> PyResult<Bound<'py, PyDict>> {
        let inner = Arc::clone(&self.inner);
        let frames = py
            .detach(|| lock_unpoison(&inner).render_playback_at(position_s))
            .map_err(map_timeline_err)?;
        let out = PyDict::new(py);
        for (u, buf) in frames {
            out.set_item(u, PyBytes::new(py, &buf))?;
        }
        Ok(out)
    }

    #[pyo3(signature = (start_s, end_s, sample_rate_hz, universes = None))]
    fn bake_range<'py>(
        &self,
        py: Python<'py>,
        start_s: f64,
        end_s: f64,
        sample_rate_hz: f64,
        universes: Option<Vec<u16>>,
    ) -> PyResult<(Bound<'py, PyDict>, String)> {
        let inner = Arc::clone(&self.inner);
        let (concat_map, sha256_hex) = py
            .detach(|| {
                lock_unpoison(&inner).bake_range(
                    start_s,
                    end_s,
                    sample_rate_hz,
                    universes.as_deref(),
                )
            })
            .map_err(map_timeline_err)?;
        let out = PyDict::new(py);
        for (u, buf) in concat_map {
            out.set_item(u, PyBytes::new(py, &buf))?;
        }
        Ok((out, sha256_hex))
    }
}

pub(crate) fn register(py: Python<'_>, parent: &Bound<'_, PyModule>) -> PyResult<()> {
    let sub = PyModule::new(py, "timeline")?;
    sub.add_function(wrap_pyfunction!(evaluate_curve_scalar, &sub)?)?;
    sub.add_function(wrap_pyfunction!(evaluate_curve_batch, &sub)?)?;
    sub.add_function(wrap_pyfunction!(rdp_simplify, &sub)?)?;
    sub.add_function(wrap_pyfunction!(catmull_rom_2d, &sub)?)?;
    sub.add_function(wrap_pyfunction!(motor_slew_clamp, &sub)?)?;
    sub.add_function(wrap_pyfunction!(zipcrypto_decrypt, &sub)?)?;
    sub.add_function(wrap_pyfunction!(zipcrypto_encrypt, &sub)?)?;
    sub.add_function(wrap_pyfunction!(zipcrypto_keys_from_password, &sub)?)?;
    sub.add_function(wrap_pyfunction!(zipcrypto_keystream, &sub)?)?;
    sub.add_class::<PyTimelineEvaluator>()?;
    register_submodule(py, parent, "timeline", &sub)
}
