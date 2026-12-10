//! PyO3 bindings for `_wubaiji_core.dx12` (`wubaiji_dx12_ffi`, ABI v3).

use std::sync::Arc;

use pyo3::exceptions::{PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PySequence};

use wubaiji_dx12_ffi::{
    Dx12CreateConfig, Dx12Error, Dx12SessionBridge as RustDx12SessionBridge, ViewportInputEvent,
    WUBAIJI_DMX_UNIVERSE_SLOTS, WubaijiDmxFrameMeta, WubaijiDmxUniverseFrame,
    WubaijiDx12CreateParams, WubaijiOfflineFrameDesc, WubaijiOfflineFrameResult,
    WubaijiSpatialPose, WubaijiViewportInput,
    probe_dx12_abi_version as rust_probe_dx12_abi_version,
    query_dx12_stateless_fb as rust_query_dx12_stateless_fb,
};

use crate::util::{extract_bytes_vec, extract_fixed_bytes, register_submodule};

// Compile-time ABI v3 layout verification matching `RUST_CORE_SPEC.md` §2.6.
const _: () = {
    assert!(core::mem::size_of::<WubaijiDmxFrameMeta>() == 64);
    assert!(core::mem::size_of::<WubaijiDmxUniverseFrame>() == 528);
    assert!(core::mem::size_of::<WubaijiSpatialPose>() == 20);
    assert!(core::mem::size_of::<WubaijiOfflineFrameDesc>() == 56);
    assert!(core::mem::size_of::<WubaijiOfflineFrameResult>() == 56);
    #[cfg(target_pointer_width = "64")]
    {
        assert!(core::mem::size_of::<WubaijiDx12CreateParams>() == 72);
        assert!(core::mem::size_of::<WubaijiViewportInput>() == 40);
    }
};

fn map_dx12_err(err: Dx12Error) -> PyErr {
    match err {
        Dx12Error::InvalidArgument(_) | Dx12Error::InteriorNul { .. } => {
            PyValueError::new_err(err.to_string())
        }
        Dx12Error::LoadLibrary { .. }
        | Dx12Error::MissingSymbol { .. }
        | Dx12Error::AbiMismatch { .. }
        | Dx12Error::SessionClosed
        | Dx12Error::NullSessionReturned
        | Dx12Error::NativeStatus { .. }
        | Dx12Error::ResponseTooLarge { .. }
        | Dx12Error::BufferRetryExhausted { .. } => PyRuntimeError::new_err(err.to_string()),
    }
}

fn parse_universe_frames(universes: &Bound<'_, PyAny>) -> PyResult<Vec<WubaijiDmxUniverseFrame>> {
    let seq = universes.cast::<PySequence>().map_err(|_| {
        PyValueError::new_err("universes must be a sequence of (universe_id, revision, bytes_512)")
    })?;
    let len = seq.len()?;
    let mut out = Vec::with_capacity(len);
    for idx in 0..len {
        let item = seq.get_item(idx)?;
        let (universe_id, revision, raw_obj): (u32, u64, Bound<'_, PyAny>) =
            item.extract().map_err(|_| {
                PyValueError::new_err(format!(
                    "universes[{idx}] must be a 3-tuple (universe_id: int, revision: int, channels: bytes[512])"
                ))
            })?;
        let channels = extract_fixed_bytes::<WUBAIJI_DMX_UNIVERSE_SLOTS>(&raw_obj, "channels")?;
        out.push(WubaijiDmxUniverseFrame {
            universe_id,
            reserved0: 0,
            revision,
            channels,
        });
    }
    Ok(out)
}

/// Invoke stateless CPU-only `wubaiji_dx12_query_fb(NULL, ...)` on `dll_path` (releases GIL).
#[pyfunction]
fn query_dx12_stateless_fb<'py>(
    py: Python<'py>,
    dll_path: &str,
    req_fb_bytes: &Bound<'py, PyAny>,
) -> PyResult<Bound<'py, PyBytes>> {
    let path_owned = dll_path.to_owned();
    let req = extract_bytes_vec(req_fb_bytes, "req_fb_bytes")?;
    let reply = py
        .detach(|| rust_query_dx12_stateless_fb(&path_owned, &req))
        .map_err(map_dx12_err)?;
    Ok(PyBytes::new(py, &reply))
}

/// Probe `wubaiji_dx12_abi_version()` exported by a native engine DLL without opening a session.
#[pyfunction]
fn probe_dx12_abi_version(py: Python<'_>, dll_path: &str) -> PyResult<u32> {
    let path_owned = dll_path.to_owned();
    py.detach(|| rust_probe_dx12_abi_version(&path_owned))
        .map_err(map_dx12_err)
}

/// Safe dynamic-loading bridge to a live native DX12 3D engine session (ABI v3).
#[pyclass(name = "Dx12SessionBridge")]
pub struct PyDx12SessionBridge {
    inner: Arc<RustDx12SessionBridge>,
}

#[pymethods]
impl PyDx12SessionBridge {
    #[new]
    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (
        dll_path,
        *,
        hwnd = 0,
        notify_hwnd = 0,
        notify_msg_id = 0,
        width = 1280,
        height = 720,
        dpi_scale = 1.0,
        prefer_warp = false,
        enable_debug_layer = false,
        headless = false,
        hdr_swapchain = false,
        resource_root = "",
        xess_dll_dir = "",
        fsr_dll_dir = ""
    ))]
    fn new(
        py: Python<'_>,
        dll_path: &str,
        hwnd: u64,
        notify_hwnd: u64,
        notify_msg_id: u32,
        width: u32,
        height: u32,
        dpi_scale: f32,
        prefer_warp: bool,
        enable_debug_layer: bool,
        headless: bool,
        hdr_swapchain: bool,
        resource_root: &str,
        xess_dll_dir: &str,
        fsr_dll_dir: &str,
    ) -> PyResult<Self> {
        let path_owned = dll_path.to_owned();
        let cfg = Dx12CreateConfig {
            hwnd,
            notify_hwnd,
            notify_msg_id,
            width,
            height,
            dpi_scale,
            prefer_warp,
            enable_debug_layer,
            headless,
            hdr_swapchain,
            resource_root: resource_root.to_owned(),
            xess_dll_dir: xess_dll_dir.to_owned(),
            fsr_dll_dir: fsr_dll_dir.to_owned(),
        };
        let bridge = py
            .detach(|| RustDx12SessionBridge::open(&path_owned, &cfg))
            .map_err(map_dx12_err)?;
        Ok(Self {
            inner: Arc::new(bridge),
        })
    }

    fn abi_version(&self) -> u32 {
        self.inner.abi_version()
    }

    fn is_open(&self) -> bool {
        self.inner.is_open()
    }

    fn configure_viewport(
        &self,
        py: Python<'_>,
        width: u32,
        height: u32,
        dpi_scale: f32,
        visible: bool,
    ) -> PyResult<()> {
        let inner = Arc::clone(&self.inner);
        py.detach(|| inner.configure_viewport(width, height, dpi_scale, visible))
            .map_err(map_dx12_err)
    }

    #[allow(clippy::too_many_arguments)]
    fn push_dmx_universes(
        &self,
        py: Python<'_>,
        scene_token: &str,
        tick: i64,
        sequence: i64,
        generation: u64,
        document_revision: u64,
        epoch: u64,
        seconds: f64,
        authored_seconds: f64,
        flags: u32,
        universes: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let token_owned = scene_token.to_owned();
        let frames = parse_universe_frames(universes)?;
        let meta = WubaijiDmxFrameMeta {
            tick,
            sequence,
            generation,
            document_revision,
            epoch,
            seconds,
            authored_seconds,
            flags,
            reserved0: 0,
        };
        let inner = Arc::clone(&self.inner);
        py.detach(|| inner.push_dmx_universes(&token_owned, &meta, &frames))
            .map_err(map_dx12_err)
    }

    fn publish_programme_clock(
        &self,
        py: Python<'_>,
        scene_token: &str,
        programme_id: &str,
        revision: u64,
        position_us: i64,
        playing: bool,
    ) -> PyResult<()> {
        let token_owned = scene_token.to_owned();
        let prog_owned = programme_id.to_owned();
        let inner = Arc::clone(&self.inner);
        py.detach(|| {
            inner.publish_programme_clock(&token_owned, &prog_owned, revision, position_us, playing)
        })
        .map_err(map_dx12_err)
    }

    fn push_spatial_poses(
        &self,
        py: Python<'_>,
        poses: Vec<(u32, f32, f32, f32, f32)>,
    ) -> PyResult<()> {
        let raw_poses: Vec<WubaijiSpatialPose> = poses
            .into_iter()
            .map(|(fixture_index, x, y, z, yaw_rad)| WubaijiSpatialPose {
                fixture_index,
                x,
                y,
                z,
                yaw_rad,
            })
            .collect();
        let inner = Arc::clone(&self.inner);
        py.detach(|| inner.push_spatial_poses(&raw_poses))
            .map_err(map_dx12_err)
    }

    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (kind, modifiers, button_or_pressed, buttons_or_repeat, x, y, delta_x, delta_y, text_or_key = ""))]
    fn push_input(
        &self,
        py: Python<'_>,
        kind: u32,
        modifiers: u32,
        button_or_pressed: i32,
        buttons_or_repeat: u32,
        x: f32,
        y: f32,
        delta_x: f32,
        delta_y: f32,
        text_or_key: &str,
    ) -> PyResult<()> {
        let text_owned = text_or_key.to_owned();
        let inner = Arc::clone(&self.inner);
        py.detach(|| {
            let ev = ViewportInputEvent {
                kind,
                modifiers,
                button_or_pressed,
                buttons_or_repeat,
                x,
                y,
                delta_x,
                delta_y,
                text_or_key: &text_owned,
            };
            inner.push_input(&ev)
        })
        .map_err(map_dx12_err)
    }

    fn submit_command_fb(&self, py: Python<'_>, fb_bytes: &Bound<'_, PyAny>) -> PyResult<()> {
        let raw = extract_bytes_vec(fb_bytes, "fb_bytes")?;
        let inner = Arc::clone(&self.inner);
        py.detach(|| inner.submit_command_fb(&raw))
            .map_err(map_dx12_err)
    }

    fn query_fb<'py>(
        &self,
        py: Python<'py>,
        req_fb_bytes: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyBytes>> {
        let raw = extract_bytes_vec(req_fb_bytes, "req_fb_bytes")?;
        let inner = Arc::clone(&self.inner);
        let reply = py.detach(|| inner.query_fb(&raw)).map_err(map_dx12_err)?;
        Ok(PyBytes::new(py, &reply))
    }

    fn poll_events_fb<'py>(&self, py: Python<'py>) -> PyResult<Option<Bound<'py, PyBytes>>> {
        let inner = Arc::clone(&self.inner);
        let events = py.detach(|| inner.poll_events_fb()).map_err(map_dx12_err)?;
        Ok(events.map(|buf| PyBytes::new(py, &buf)))
    }

    #[allow(clippy::too_many_arguments)]
    #[pyo3(signature = (width, height, pixel_format, flags, frame_index, show_seconds, authored_seconds, hdr_white_nits, hdr_peak_nits, universes = None))]
    fn render_offline_frame<'py>(
        &self,
        py: Python<'py>,
        width: u32,
        height: u32,
        pixel_format: u32,
        flags: u32,
        frame_index: i64,
        show_seconds: f64,
        authored_seconds: f64,
        hdr_white_nits: f32,
        hdr_peak_nits: f32,
        universes: Option<&Bound<'py, PyAny>>,
    ) -> PyResult<(Bound<'py, PyBytes>, u32, Bound<'py, PyBytes>)> {
        let frames = match universes {
            Some(obj) => parse_universe_frames(obj)?,
            None => Vec::new(),
        };
        let desc = WubaijiOfflineFrameDesc {
            struct_size: core::mem::size_of::<WubaijiOfflineFrameDesc>() as u32,
            width,
            height,
            pixel_format,
            flags,
            reserved0: 0,
            frame_index,
            show_seconds,
            authored_seconds,
            hdr_white_nits,
            hdr_peak_nits,
        };
        let inner = Arc::clone(&self.inner);
        let out = py
            .detach(|| inner.render_offline_frame(&desc, &frames))
            .map_err(map_dx12_err)?;
        Ok((
            PyBytes::new(py, &out.pixels),
            out.stride_bytes,
            PyBytes::new(py, &out.sha256),
        ))
    }

    fn close(&self, py: Python<'_>) {
        let inner = Arc::clone(&self.inner);
        py.detach(|| inner.close());
    }
}

pub(crate) fn register(py: Python<'_>, parent: &Bound<'_, PyModule>) -> PyResult<()> {
    let sub = PyModule::new(py, "dx12")?;
    sub.add_class::<PyDx12SessionBridge>()?;
    sub.add_function(wrap_pyfunction!(query_dx12_stateless_fb, &sub)?)?;
    sub.add_function(wrap_pyfunction!(probe_dx12_abi_version, &sub)?)?;
    register_submodule(py, parent, "dx12", &sub)
}
