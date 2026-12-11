//! PyO3 bindings for `_wubaiji_core.io` (`wubaiji_io`).

use std::sync::{Arc, Mutex};

use pyo3::exceptions::{PyOSError, PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyList};

use wubaiji_io::WubaijiIoError;
use wubaiji_io::frame_blob::{
    pack_frames_blob_named as rust_pack_frames_blob_named,
    unpack_frames_blob as rust_unpack_frames_blob,
};
use wubaiji_io::journal::{
    apply_operations_msgpack_bytes as rust_apply_operations_msgpack_bytes,
    tree_delta_msgpack_bytes as rust_tree_delta_msgpack_bytes,
    tree_same_msgpack as rust_tree_same_msgpack,
};
use wubaiji_io::undo_store::{
    DEFAULT_UNDO_MAX_DEPTH, PersistentUndoStore as RustPersistentUndoStore,
};
use wubaiji_io::wasapi::{
    WasapiCaptureSession as RustWasapiCaptureSession, enumerate_devices as rust_enumerate_devices,
    start_capture as rust_start_capture,
};

use crate::util::{extract_bytes_vec, lock_unpoison, register_submodule};

fn map_io_err(err: WubaijiIoError) -> PyErr {
    match err {
        WubaijiIoError::InvalidInput(_)
        | WubaijiIoError::CorruptData(_)
        | WubaijiIoError::NotFound(_)
        | WubaijiIoError::Xml(_)
        | WubaijiIoError::Zip(_) => PyValueError::new_err(err.to_string()),
        WubaijiIoError::Codec(_) | WubaijiIoError::Audio(_) => {
            PyRuntimeError::new_err(err.to_string())
        }
        WubaijiIoError::Io(_) => PyOSError::new_err(err.to_string()),
    }
}

/// Pack `(universes, timestamps_f64, frames_concat_512b)` into a CRC32-verified binary blob (releases GIL).
#[pyfunction]
#[pyo3(signature = (universes, timestamps_f64, frames_concat_512b, codec = "zstd", level = 3))]
fn pack_frames_blob<'py>(
    py: Python<'py>,
    universes: Vec<u32>,
    timestamps_f64: &Bound<'py, PyAny>,
    frames_concat_512b: &Bound<'py, PyAny>,
    codec: &str,
    level: i32,
) -> PyResult<Bound<'py, PyBytes>> {
    let ts = extract_bytes_vec(timestamps_f64, "timestamps_f64")?;
    let frames = extract_bytes_vec(frames_concat_512b, "frames_concat_512b")?;
    let codec_owned = codec.to_owned();
    let blob = py
        .detach(|| rust_pack_frames_blob_named(&universes, &ts, &frames, &codec_owned, level))
        .map_err(map_io_err)?;
    Ok(PyBytes::new(py, &blob))
}

/// Unpack and integrity-verify a blob produced by `pack_frames_blob` (releases GIL).
#[pyfunction]
fn unpack_frames_blob<'py>(
    py: Python<'py>,
    blob: &Bound<'py, PyAny>,
) -> PyResult<(Vec<u32>, Bound<'py, PyBytes>, Bound<'py, PyBytes>)> {
    let raw = extract_bytes_vec(blob, "blob")?;
    let unpacked = py
        .detach(|| rust_unpack_frames_blob(&raw))
        .map_err(map_io_err)?;
    Ok((
        unpacked.universes,
        PyBytes::new(py, &unpacked.timestamps_f64),
        PyBytes::new(py, &unpacked.frames_concat_512b),
    ))
}

/// Bit-exact structural comparison of two raw MessagePack documents (releases GIL).
#[pyfunction]
fn tree_same_msgpack(
    py: Python<'_>,
    first_msgpack: &Bound<'_, PyAny>,
    second_msgpack: &Bound<'_, PyAny>,
) -> PyResult<bool> {
    let a = extract_bytes_vec(first_msgpack, "first_msgpack")?;
    let b = extract_bytes_vec(second_msgpack, "second_msgpack")?;
    py.detach(|| rust_tree_same_msgpack(&a, &b))
        .map_err(map_io_err)
}

/// Compute prefix-free delta operations between two MessagePack documents as MessagePack bytes (releases GIL).
#[pyfunction]
fn tree_delta_msgpack<'py>(
    py: Python<'py>,
    previous_msgpack: &Bound<'py, PyAny>,
    current_msgpack: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyBytes>> {
    let prev = extract_bytes_vec(previous_msgpack, "previous_msgpack")?;
    let cur = extract_bytes_vec(current_msgpack, "current_msgpack")?;
    let delta = py
        .detach(|| rust_tree_delta_msgpack_bytes(&prev, &cur))
        .map_err(map_io_err)?;
    Ok(PyBytes::new(py, &delta))
}

/// Apply MessagePack-encoded delta operations to a MessagePack document (releases GIL).
#[pyfunction]
fn apply_operations_msgpack<'py>(
    py: Python<'py>,
    previous_msgpack: &Bound<'py, PyAny>,
    operations_msgpack: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyBytes>> {
    let prev = extract_bytes_vec(previous_msgpack, "previous_msgpack")?;
    let ops = extract_bytes_vec(operations_msgpack, "operations_msgpack")?;
    let next = py
        .detach(|| rust_apply_operations_msgpack_bytes(&prev, &ops))
        .map_err(map_io_err)?;
    Ok(PyBytes::new(py, &next))
}

/// Enumerate active Windows WASAPI audio capture and render/loopback endpoints (releases GIL).
#[pyfunction]
fn enumerate_wasapi_devices<'py>(py: Python<'py>) -> PyResult<Bound<'py, PyList>> {
    let devices = py.detach(rust_enumerate_devices).map_err(map_io_err)?;
    let list = PyList::empty(py);
    for dev in devices {
        let d = PyDict::new(py);
        d.set_item("id", dev.id)?;
        d.set_item("name", dev.name)?;
        d.set_item("is_default_capture", dev.is_default_capture)?;
        d.set_item("is_default_render", dev.is_default_render)?;
        d.set_item("is_loopback_capable", dev.is_loopback_capable)?;
        d.set_item("default_sample_rate", dev.default_sample_rate)?;
        d.set_item("channels", dev.channels)?;
        list.append(d)?;
    }
    Ok(list)
}

/// Structural-sharing O(changed) persistent snapshot store over MessagePack documents.
#[pyclass(name = "PersistentUndoStore")]
pub struct PyPersistentUndoStore {
    inner: Arc<Mutex<RustPersistentUndoStore>>,
}

#[pymethods]
impl PyPersistentUndoStore {
    #[new]
    #[pyo3(signature = (max_depth = DEFAULT_UNDO_MAX_DEPTH))]
    fn new(max_depth: usize) -> Self {
        Self {
            inner: Arc::new(Mutex::new(RustPersistentUndoStore::new(max_depth))),
        }
    }

    #[pyo3(signature = (document_msgpack, label = ""))]
    fn capture_msgpack(
        &self,
        py: Python<'_>,
        document_msgpack: &Bound<'_, PyAny>,
        label: &str,
    ) -> PyResult<String> {
        let raw = extract_bytes_vec(document_msgpack, "document_msgpack")?;
        let label_owned = label.to_owned();
        let inner = Arc::clone(&self.inner);
        py.detach(|| lock_unpoison(&inner).capture_msgpack(&raw, &label_owned))
            .map_err(map_io_err)
    }

    fn restore_msgpack<'py>(
        &self,
        py: Python<'py>,
        snapshot_id: &str,
    ) -> PyResult<Bound<'py, PyBytes>> {
        let id_owned = snapshot_id.to_owned();
        let inner = Arc::clone(&self.inner);
        let bytes = py
            .detach(|| lock_unpoison(&inner).restore_msgpack(&id_owned))
            .map_err(map_io_err)?;
        Ok(PyBytes::new(py, &bytes))
    }

    fn undo<'py>(&self, py: Python<'py>) -> PyResult<Option<(String, Bound<'py, PyBytes>)>> {
        let inner = Arc::clone(&self.inner);
        let step = py
            .detach(|| lock_unpoison(&inner).undo())
            .map_err(map_io_err)?;
        Ok(step.map(|(id, bytes)| (id, PyBytes::new(py, &bytes))))
    }

    fn redo<'py>(&self, py: Python<'py>) -> PyResult<Option<(String, Bound<'py, PyBytes>)>> {
        let inner = Arc::clone(&self.inner);
        let step = py
            .detach(|| lock_unpoison(&inner).redo())
            .map_err(map_io_err)?;
        Ok(step.map(|(id, bytes)| (id, PyBytes::new(py, &bytes))))
    }

    fn clear(&self) {
        lock_unpoison(&self.inner).clear();
    }

    fn can_undo(&self) -> bool {
        lock_unpoison(&self.inner).can_undo()
    }

    fn can_redo(&self) -> bool {
        lock_unpoison(&self.inner).can_redo()
    }

    fn __len__(&self) -> usize {
        lock_unpoison(&self.inner).len()
    }

    fn current_snapshot_id(&self) -> Option<String> {
        lock_unpoison(&self.inner)
            .current_snapshot_id()
            .map(str::to_owned)
    }

    fn snapshot_label(&self, snapshot_id: &str) -> Option<String> {
        lock_unpoison(&self.inner)
            .snapshot_label(snapshot_id)
            .map(str::to_owned)
    }

    fn live_chunk_count(&self) -> usize {
        lock_unpoison(&self.inner).live_chunk_count()
    }

    fn diff_snapshots<'py>(
        &self,
        py: Python<'py>,
        from_id: &str,
        to_id: &str,
    ) -> PyResult<Bound<'py, PyDict>> {
        let from_owned = from_id.to_owned();
        let to_owned = to_id.to_owned();
        let inner = Arc::clone(&self.inner);
        let diff = py
            .detach(|| lock_unpoison(&inner).diff_snapshots(&from_owned, &to_owned))
            .map_err(map_io_err)?;
        let out = PyDict::new(py);
        out.set_item("added", diff.added)?;
        out.set_item("removed", diff.removed)?;
        out.set_item("modified", diff.modified)?;
        out.set_item("unchanged_leaves", diff.unchanged_leaves)?;
        let entries = PyList::empty(py);
        for (path, payload) in diff.changed_entries {
            let py_payload = payload.map(|b| PyBytes::new(py, &b));
            entries.append((path, py_payload))?;
        }
        out.set_item("changed_entries", entries)?;
        Ok(out)
    }
}

/// Low-latency Windows WASAPI shared-mode capture & loopback session.
#[pyclass(name = "WasapiCaptureSession")]
pub struct PyWasapiCaptureSession {
    inner: Arc<Mutex<Option<RustWasapiCaptureSession>>>,
}

#[pymethods]
impl PyWasapiCaptureSession {
    #[new]
    #[pyo3(signature = (device_id = None, loopback = false, sample_rate = 0, ring_capacity = 65536))]
    fn new(
        py: Python<'_>,
        device_id: Option<String>,
        loopback: bool,
        sample_rate: u32,
        ring_capacity: usize,
    ) -> PyResult<Self> {
        let session = py
            .detach(|| {
                rust_start_capture(device_id.as_deref(), loopback, sample_rate, ring_capacity)
            })
            .map_err(map_io_err)?;
        Ok(Self {
            inner: Arc::new(Mutex::new(Some(session))),
        })
    }

    #[pyo3(signature = (max_samples = None))]
    fn read_samples(&self, py: Python<'_>, max_samples: Option<usize>) -> Vec<f32> {
        let inner = Arc::clone(&self.inner);
        py.detach(|| {
            lock_unpoison(&inner)
                .as_ref()
                .map_or_else(Vec::new, |s| s.read_samples_max(max_samples))
        })
    }

    #[pyo3(signature = (max_samples = None))]
    fn read_samples_bytes<'py>(
        &self,
        py: Python<'py>,
        max_samples: Option<usize>,
    ) -> Bound<'py, PyBytes> {
        let inner = Arc::clone(&self.inner);
        let raw = py.detach(|| {
            let samples = lock_unpoison(&inner)
                .as_ref()
                .map_or_else(Vec::new, |s| s.read_samples_max(max_samples));
            let mut bytes = Vec::with_capacity(samples.len() * 4);
            for s in samples {
                bytes.extend_from_slice(&s.to_le_bytes());
            }
            bytes
        });
        PyBytes::new(py, &raw)
    }

    fn stats<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let d = PyDict::new(py);
        if let Some(session) = lock_unpoison(&self.inner).as_ref() {
            let st = session.stats();
            d.set_item("sample_rate", st.sample_rate)?;
            d.set_item("channels", st.channels)?;
            d.set_item("period_frames", st.period_frames)?;
            d.set_item("frames_captured", st.frames_captured)?;
            d.set_item("samples_dropped", st.samples_dropped)?;
            d.set_item("active", st.active)?;
        } else {
            d.set_item("sample_rate", 0u32)?;
            d.set_item("channels", 0u16)?;
            d.set_item("period_frames", 0u32)?;
            d.set_item("frames_captured", 0u64)?;
            d.set_item("samples_dropped", 0u64)?;
            d.set_item("active", false)?;
        }
        Ok(d)
    }

    fn stop(&self, py: Python<'_>) {
        let inner = Arc::clone(&self.inner);
        py.detach(|| {
            if let Some(mut session) = lock_unpoison(&inner).take() {
                session.stop();
            }
        });
    }
}

pub(crate) fn register(py: Python<'_>, parent: &Bound<'_, PyModule>) -> PyResult<()> {
    let sub = PyModule::new(py, "io")?;
    sub.add_function(wrap_pyfunction!(pack_frames_blob, &sub)?)?;
    sub.add_function(wrap_pyfunction!(unpack_frames_blob, &sub)?)?;
    sub.add_function(wrap_pyfunction!(tree_same_msgpack, &sub)?)?;
    sub.add_function(wrap_pyfunction!(tree_delta_msgpack, &sub)?)?;
    sub.add_function(wrap_pyfunction!(apply_operations_msgpack, &sub)?)?;
    sub.add_function(wrap_pyfunction!(enumerate_wasapi_devices, &sub)?)?;
    sub.add_class::<PyPersistentUndoStore>()?;
    sub.add_class::<PyWasapiCaptureSession>()?;
    register_submodule(py, parent, "io", &sub)
}
