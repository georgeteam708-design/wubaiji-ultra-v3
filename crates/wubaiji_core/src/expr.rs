//! PyO3 bindings for `_wubaiji_core.expr` (`wubaiji_expr`).

use std::collections::HashMap;
use std::sync::Arc;

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBool, PyByteArray, PyBytes, PyDict, PyMemoryView};

use wubaiji_expr::{
    CompiledClipPost as RustCompiledClipPost, CompiledEffectV2 as RustCompiledEffectV2,
    CompiledEffectV3 as RustCompiledEffectV3, ContextValue, ExprError,
};

use crate::util::{extract_bytes_or_str, extract_bytes_vec, register_submodule};

fn map_expr_err(err: ExprError) -> PyErr {
    PyValueError::new_err(err.to_string())
}

fn parse_context_f64(context_f64: &Bound<'_, PyDict>) -> PyResult<HashMap<String, ContextValue>> {
    let mut ctx = HashMap::with_capacity(context_f64.len());
    for (k, v) in context_f64.iter() {
        let key: String = k
            .extract()
            .map_err(|_| PyValueError::new_err("context_f64 keys must be strings"))?;
        let val = if v.is_instance_of::<PyBytes>()
            || v.is_instance_of::<PyByteArray>()
            || v.is_instance_of::<PyMemoryView>()
        {
            let raw = extract_bytes_vec(&v, &key)?;
            ContextValue::from_f64_le_bytes(&raw).map_err(map_expr_err)?
        } else if v.is_instance_of::<PyBool>() {
            let b: bool = v.extract()?;
            ContextValue::Scalar(if b { 1.0 } else { 0.0 })
        } else if let Ok(scalar) = v.extract::<f64>() {
            ContextValue::Scalar(scalar)
        } else if let Ok(raw) = extract_bytes_vec(&v, &key) {
            ContextValue::from_f64_le_bytes(&raw).map_err(map_expr_err)?
        } else if let Ok(vec_f64) = v.extract::<Vec<f64>>() {
            ContextValue::Vector(vec_f64)
        } else {
            return Err(PyValueError::new_err(format!(
                "context_f64['{key}'] must be float, contiguous float64 bytes/buffer, or list[float]"
            )));
        };
        ctx.insert(key, val);
    }
    Ok(ctx)
}

fn map_u8_outputs<'py>(
    py: Python<'py>,
    outputs: HashMap<String, Vec<u8>>,
) -> PyResult<Bound<'py, PyDict>> {
    let out = PyDict::new(py);
    for (ch, bytes) in outputs {
        out.set_item(ch, PyBytes::new(py, &bytes))?;
    }
    Ok(out)
}

/// Compiled `qascade.effect_program/v3` sandboxed live effect program.
#[pyclass(name = "CompiledEffectV3")]
pub struct PyCompiledEffectV3 {
    inner: Arc<RustCompiledEffectV3>,
}

#[pymethods]
impl PyCompiledEffectV3 {
    #[staticmethod]
    fn compile(py: Python<'_>, program_json: &Bound<'_, PyAny>) -> PyResult<Self> {
        let raw = extract_bytes_or_str(program_json, "program_json")?;
        let compiled = py
            .detach(|| RustCompiledEffectV3::compile(&raw))
            .map_err(map_expr_err)?;
        Ok(Self {
            inner: Arc::new(compiled),
        })
    }

    #[getter]
    fn referenced_fields(&self) -> Vec<String> {
        self.inner.referenced_fields().to_vec()
    }

    #[getter]
    fn output_channels(&self) -> Vec<String> {
        self.inner.output_channels().to_vec()
    }

    #[getter]
    fn work_units(&self) -> usize {
        self.inner.work_units()
    }

    fn evaluate<'py>(
        &self,
        py: Python<'py>,
        fixture_count: usize,
        context_f64: &Bound<'py, PyDict>,
    ) -> PyResult<Bound<'py, PyDict>> {
        let ctx = parse_context_f64(context_f64)?;
        let inner = Arc::clone(&self.inner);
        let outputs = py
            .detach(|| inner.evaluate(fixture_count, &ctx))
            .map_err(map_expr_err)?;
        map_u8_outputs(py, outputs)
    }
}

/// Compiled `qascade.effect_program/v2` sandboxed effect program with bounded iteration.
#[pyclass(name = "CompiledEffectV2")]
pub struct PyCompiledEffectV2 {
    inner: Arc<RustCompiledEffectV2>,
}

#[pymethods]
impl PyCompiledEffectV2 {
    #[staticmethod]
    fn compile(py: Python<'_>, program_json: &Bound<'_, PyAny>) -> PyResult<Self> {
        let raw = extract_bytes_or_str(program_json, "program_json")?;
        let compiled = py
            .detach(|| RustCompiledEffectV2::compile(&raw))
            .map_err(map_expr_err)?;
        Ok(Self {
            inner: Arc::new(compiled),
        })
    }

    #[getter]
    fn referenced_fields(&self) -> Vec<String> {
        self.inner.referenced_fields().to_vec()
    }

    #[getter]
    fn output_channels(&self) -> Vec<String> {
        self.inner.output_channels().to_vec()
    }

    fn evaluate<'py>(
        &self,
        py: Python<'py>,
        fixture_count: usize,
        context_f64: &Bound<'py, PyDict>,
    ) -> PyResult<Bound<'py, PyDict>> {
        let ctx = parse_context_f64(context_f64)?;
        let inner = Arc::clone(&self.inner);
        let outputs = py
            .detach(|| inner.evaluate(fixture_count, &ctx))
            .map_err(map_expr_err)?;
        map_u8_outputs(py, outputs)
    }
}

/// Compiled bounded per-clip DMX post-processing program (`ClipPostProgram` + `signal_chain`).
#[pyclass(name = "CompiledClipPost")]
pub struct PyCompiledClipPost {
    inner: Arc<RustCompiledClipPost>,
}

#[pymethods]
impl PyCompiledClipPost {
    #[staticmethod]
    fn compile(py: Python<'_>, program_json: &Bound<'_, PyAny>) -> PyResult<Self> {
        let raw = extract_bytes_or_str(program_json, "program_json")?;
        let compiled = py
            .detach(|| RustCompiledClipPost::compile(&raw))
            .map_err(map_expr_err)?;
        Ok(Self {
            inner: Arc::new(compiled),
        })
    }

    #[getter]
    fn name(&self) -> String {
        self.inner.name().to_owned()
    }

    #[getter]
    fn enabled(&self) -> bool {
        self.inner.enabled()
    }

    #[getter]
    fn referenced_fields(&self) -> Vec<String> {
        self.inner.referenced_fields().to_vec()
    }

    #[getter]
    fn output_channels(&self) -> Vec<String> {
        self.inner.output_channels().to_vec()
    }

    #[getter]
    fn work_units(&self) -> usize {
        self.inner.work_units()
    }

    fn evaluate<'py>(
        &self,
        py: Python<'py>,
        fixture_count: usize,
        context_f64: &Bound<'py, PyDict>,
    ) -> PyResult<Bound<'py, PyDict>> {
        let ctx = parse_context_f64(context_f64)?;
        let inner = Arc::clone(&self.inner);
        let outputs = py
            .detach(|| inner.evaluate(fixture_count, &ctx))
            .map_err(map_expr_err)?;
        map_u8_outputs(py, outputs)
    }

    fn evaluate_f64<'py>(
        &self,
        py: Python<'py>,
        fixture_count: usize,
        context_f64: &Bound<'py, PyDict>,
    ) -> PyResult<Bound<'py, PyDict>> {
        let ctx = parse_context_f64(context_f64)?;
        let inner = Arc::clone(&self.inner);
        let outputs = py
            .detach(|| inner.evaluate_f64(fixture_count, &ctx))
            .map_err(map_expr_err)?;
        let out = PyDict::new(py);
        for (ch, vals) in outputs {
            out.set_item(ch, vals)?;
        }
        Ok(out)
    }
}

pub(crate) fn register(py: Python<'_>, parent: &Bound<'_, PyModule>) -> PyResult<()> {
    let sub = PyModule::new(py, "expr")?;
    sub.add_class::<PyCompiledEffectV3>()?;
    sub.add_class::<PyCompiledEffectV2>()?;
    sub.add_class::<PyCompiledClipPost>()?;
    register_submodule(py, parent, "expr", &sub)
}
