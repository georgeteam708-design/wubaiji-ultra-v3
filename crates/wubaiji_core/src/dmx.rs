//! PyO3 bindings for `_wubaiji_core.dmx` (`wubaiji_dmx`).

use std::str::FromStr;
use std::sync::{Arc, Mutex};

use pyo3::exceptions::{PyOSError, PyRuntimeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict};

use wubaiji_dmx::{
    DMX_CHANNELS, DmxError, DmxLayerId, DmxMixerEngine as RustDmxMixerEngine,
    OutputPacer as RustOutputPacer, SACN_DEFAULT_PRIORITY, SACN_DEFAULT_SOURCE_NAME,
    SNTC_DEFAULT_SENDER_ID, SafetyInterlockEngine as RustSafetyInterlockEngine, SntcClockState,
    apply_grand_master as rust_apply_grand_master, encode_artnet_dmx as rust_encode_artnet_dmx,
    encode_artnet_dmx_padded as rust_encode_artnet_dmx_padded,
    encode_artnet_poll_with as rust_encode_artnet_poll_with,
    encode_beyond_sntc_with as rust_encode_beyond_sntc_with,
    encode_sacn_dmx as rust_encode_sacn_dmx, encode_sacn_dmx_slice as rust_encode_sacn_dmx_slice,
    encode_sntc_clock_frame as rust_encode_sntc_clock_frame,
    motor_8bit_to_16bit_pair as rust_motor_8bit_to_16bit_pair,
    parse_artnet_dmx as rust_parse_artnet_dmx, parse_beyond_sntc as rust_parse_beyond_sntc,
    parse_sacn_dmx as rust_parse_sacn_dmx,
};

use crate::util::{
    extract_bytes_or_str, extract_bytes_vec, extract_fixed_bytes, lock_unpoison, register_submodule,
};

fn map_dmx_err(err: DmxError) -> PyErr {
    match err {
        DmxError::InvalidLayer(_)
        | DmxError::InvalidLength { .. }
        | DmxError::InvalidArgument(_)
        | DmxError::InvalidJson(_) => PyValueError::new_err(err.to_string()),
        DmxError::Io(_) => PyOSError::new_err(err.to_string()),
        DmxError::PacerAlreadyRunning | DmxError::Timer(_) => {
            PyRuntimeError::new_err(err.to_string())
        }
    }
}

/// Apply QLC+ `Reduce` Grand Master scaling: `floor(v * gain + 0.5)` clamped to `0..=255`.
#[pyfunction]
fn apply_grand_master<'py>(
    py: Python<'py>,
    frame: &Bound<'py, PyAny>,
    gain: f64,
) -> PyResult<Bound<'py, PyBytes>> {
    let raw = extract_bytes_vec(frame, "frame")?;
    let scaled = py.detach(|| rust_apply_grand_master(&raw, gain));
    Ok(PyBytes::new(py, &scaled))
}

/// Map a logical `0.0..=255.0` motor position into a `(coarse, fine)` 16-bit byte pair.
#[pyfunction]
#[must_use]
fn motor_8bit_to_16bit_pair(logical_value: f64) -> (u8, u8) {
    rust_motor_8bit_to_16bit_pair(logical_value)
}

/// Encode a strict 530-byte Art-Net 4 OpDmx (`0x5000`) packet for a 1-based universe (`1..=32768`).
#[pyfunction]
#[pyo3(signature = (universe_1based, data_512, sequence = 0))]
fn encode_artnet_dmx<'py>(
    py: Python<'py>,
    universe_1based: u16,
    data_512: &Bound<'py, PyAny>,
    sequence: u8,
) -> PyResult<Bound<'py, PyBytes>> {
    let data = extract_fixed_bytes::<DMX_CHANNELS>(data_512, "data_512")?;
    let pkt = rust_encode_artnet_dmx(universe_1based, &data, sequence).map_err(map_dmx_err)?;
    Ok(PyBytes::new(py, &pkt))
}

/// Encode a variable-length Art-Net 4 OpDmx packet padded to an even length in `2..=512`.
#[pyfunction]
#[pyo3(signature = (universe_1based, data, sequence = 0))]
fn encode_artnet_dmx_padded<'py>(
    py: Python<'py>,
    universe_1based: u16,
    data: &Bound<'py, PyAny>,
    sequence: u8,
) -> PyResult<Bound<'py, PyBytes>> {
    let raw = extract_bytes_vec(data, "data")?;
    let pkt =
        rust_encode_artnet_dmx_padded(universe_1based, &raw, sequence).map_err(map_dmx_err)?;
    Ok(PyBytes::new(py, &pkt))
}

/// Parse an Art-Net 4 OpDmx packet returning `(universe_1based, sequence, channels_512)` or `None`.
#[pyfunction]
fn parse_artnet_dmx<'py>(
    py: Python<'py>,
    packet: &Bound<'py, PyAny>,
) -> PyResult<Option<(u16, u8, Bound<'py, PyBytes>)>> {
    let raw = extract_bytes_vec(packet, "packet")?;
    Ok(rust_parse_artnet_dmx(&raw).map(|(u, seq, ch)| (u, seq, PyBytes::new(py, &ch))))
}

/// Encode a 14-byte Art-Net 4 OpPoll (`0x2000`) discovery packet.
#[pyfunction]
#[pyo3(signature = (talk_to_me = 0, priority = 0))]
fn encode_artnet_poll<'py>(py: Python<'py>, talk_to_me: u8, priority: u8) -> Bound<'py, PyBytes> {
    let pkt = rust_encode_artnet_poll_with(talk_to_me, priority);
    PyBytes::new(py, &pkt)
}

/// Encode a strict 638-byte ANSI E1.31 sACN DMX packet (1-based universe `1..=63999`).
#[pyfunction]
#[pyo3(signature = (universe_1based, data_512, sequence, cid_16, source_name = SACN_DEFAULT_SOURCE_NAME, priority = SACN_DEFAULT_PRIORITY))]
fn encode_sacn_dmx<'py>(
    py: Python<'py>,
    universe_1based: u16,
    data_512: &Bound<'py, PyAny>,
    sequence: u8,
    cid_16: &Bound<'py, PyAny>,
    source_name: &str,
    priority: u8,
) -> PyResult<Bound<'py, PyBytes>> {
    let data = extract_fixed_bytes::<DMX_CHANNELS>(data_512, "data_512")?;
    let cid = extract_fixed_bytes::<16>(cid_16, "cid_16")?;
    let pkt = rust_encode_sacn_dmx(
        universe_1based,
        &data,
        sequence,
        &cid,
        source_name,
        priority,
    )
    .map_err(map_dmx_err)?;
    Ok(PyBytes::new(py, &pkt))
}

/// Encode an ANSI E1.31 sACN DMX packet for a variable-length slice (`0..=512` bytes).
#[pyfunction]
#[pyo3(signature = (universe_1based, data, sequence, cid_16, source_name = SACN_DEFAULT_SOURCE_NAME, priority = SACN_DEFAULT_PRIORITY))]
fn encode_sacn_dmx_slice<'py>(
    py: Python<'py>,
    universe_1based: u16,
    data: &Bound<'py, PyAny>,
    sequence: u8,
    cid_16: &Bound<'py, PyAny>,
    source_name: &str,
    priority: u8,
) -> PyResult<Bound<'py, PyBytes>> {
    let raw = extract_bytes_vec(data, "data")?;
    let cid = extract_fixed_bytes::<16>(cid_16, "cid_16")?;
    let pkt =
        rust_encode_sacn_dmx_slice(universe_1based, &raw, sequence, &cid, source_name, priority)
            .map_err(map_dmx_err)?;
    Ok(PyBytes::new(py, &pkt))
}

/// Parse an ANSI E1.31 sACN DMX packet into a dict or `None` if invalid.
#[pyfunction]
fn parse_sacn_dmx<'py>(
    py: Python<'py>,
    packet: &Bound<'py, PyAny>,
) -> PyResult<Option<Bound<'py, PyDict>>> {
    let raw = extract_bytes_vec(packet, "packet")?;
    let Some(parsed) = rust_parse_sacn_dmx(&raw) else {
        return Ok(None);
    };
    let d = PyDict::new(py);
    d.set_item("universe", parsed.universe)?;
    d.set_item("sequence", parsed.sequence)?;
    d.set_item("priority", parsed.priority)?;
    d.set_item("terminated", parsed.terminated)?;
    d.set_item("cid", PyBytes::new(py, &parsed.cid))?;
    d.set_item("channels", PyBytes::new(py, &parsed.channels))?;
    Ok(Some(d))
}

/// Encode a 16-byte Pangolin BEYOND SNTC UDP 8405 timecode packet.
#[pyfunction]
#[pyo3(signature = (seconds, fps = 25.0, state = 1, sender_id = None))]
fn encode_beyond_sntc<'py>(
    py: Python<'py>,
    seconds: f64,
    fps: f64,
    state: u8,
    sender_id: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyBytes>> {
    let parsed_state = SntcClockState::try_from(state).map_err(map_dmx_err)?;
    let sid = match sender_id {
        Some(obj) => extract_fixed_bytes::<4>(obj, "sender_id")?,
        None => SNTC_DEFAULT_SENDER_ID,
    };
    let pkt = rust_encode_beyond_sntc_with(seconds, fps, parsed_state, sid).map_err(map_dmx_err)?;
    Ok(PyBytes::new(py, &pkt))
}

/// Encode a 16-byte SNTC UDP 8405 packet directly from an integer frame counter.
#[pyfunction]
#[pyo3(signature = (frame_number, fps = 25, state = 1, sender_id = None))]
fn encode_sntc_clock_frame<'py>(
    py: Python<'py>,
    frame_number: u32,
    fps: u8,
    state: u8,
    sender_id: Option<&Bound<'py, PyAny>>,
) -> PyResult<Bound<'py, PyBytes>> {
    let parsed_state = SntcClockState::try_from(state).map_err(map_dmx_err)?;
    let sid = match sender_id {
        Some(obj) => extract_fixed_bytes::<4>(obj, "sender_id")?,
        None => SNTC_DEFAULT_SENDER_ID,
    };
    let pkt =
        rust_encode_sntc_clock_frame(frame_number, fps, parsed_state, sid).map_err(map_dmx_err)?;
    Ok(PyBytes::new(py, &pkt))
}

/// Decode and validate a 16-byte BEYOND SNTC UDP 8405 packet, returning a dict or `None`.
#[pyfunction]
fn parse_beyond_sntc<'py>(
    py: Python<'py>,
    packet: &Bound<'py, PyAny>,
) -> PyResult<Option<Bound<'py, PyDict>>> {
    let raw = extract_bytes_vec(packet, "packet")?;
    let Some(parsed) = rust_parse_beyond_sntc(&raw) else {
        return Ok(None);
    };
    let d = PyDict::new(py);
    d.set_item("fps", parsed.fps)?;
    d.set_item("hour", parsed.hour)?;
    d.set_item("minute", parsed.minute)?;
    d.set_item("second", parsed.second)?;
    d.set_item("frame", parsed.frame)?;
    d.set_item("state", parsed.state as u8)?;
    d.set_item("sender_id", PyBytes::new(py, &parsed.sender_id))?;
    d.set_item("position_seconds", parsed.position_seconds)?;
    Ok(Some(d))
}

/// Thread-safe 15-layer sparse DMX512 mixer engine.
#[pyclass(name = "DmxMixerEngine")]
pub struct PyDmxMixerEngine {
    inner: Arc<Mutex<RustDmxMixerEngine>>,
}

impl PyDmxMixerEngine {
    pub(crate) fn shared_arc(&self) -> Arc<Mutex<RustDmxMixerEngine>> {
        Arc::clone(&self.inner)
    }
}

#[pymethods]
impl PyDmxMixerEngine {
    #[new]
    fn new() -> Self {
        Self {
            inner: Arc::new(Mutex::new(RustDmxMixerEngine::new())),
        }
    }

    fn set_idle_defaults(
        &self,
        universe: u32,
        values: &Bound<'_, PyAny>,
        mask: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let vals = extract_fixed_bytes::<DMX_CHANNELS>(values, "values")?;
        let msk = extract_fixed_bytes::<DMX_CHANNELS>(mask, "mask")?;
        lock_unpoison(&self.inner).set_idle_defaults(universe, &vals, &msk);
        Ok(())
    }

    fn set_xy_reference(
        &self,
        universe: u32,
        offsets: &Bound<'_, PyAny>,
        mask: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let offs = extract_fixed_bytes::<DMX_CHANNELS>(offsets, "offsets")?;
        let msk = extract_fixed_bytes::<DMX_CHANNELS>(mask, "mask")?;
        lock_unpoison(&self.inner).set_xy_reference(universe, &offs, &msk);
        Ok(())
    }

    fn set_xy_reference_from_project_json(
        &self,
        py: Python<'_>,
        project_json: &Bound<'_, PyAny>,
    ) -> PyResult<usize> {
        let raw = extract_bytes_or_str(project_json, "project_json")?;
        let inner = Arc::clone(&self.inner);
        py.detach(move || {
            let mut guard = lock_unpoison(&inner);
            guard.set_xy_reference_from_project_json(&raw)
        })
        .map_err(map_dmx_err)
    }

    fn set_xy_reference_clip_freeze(&self, clip_freeze: bool) {
        lock_unpoison(&self.inner).set_xy_reference_clip_freeze(clip_freeze);
    }

    fn set_direct_anchor(&self, universe: u32, anchor: &Bound<'_, PyAny>) -> PyResult<()> {
        let anc = extract_fixed_bytes::<DMX_CHANNELS>(anchor, "anchor")?;
        lock_unpoison(&self.inner).set_direct_anchor(universe, &anc);
        Ok(())
    }

    fn set_output_filter(
        &self,
        universe: u32,
        allow_mask: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<()> {
        let parsed = match allow_mask {
            Some(obj) => Some(extract_fixed_bytes::<DMX_CHANNELS>(obj, "allow_mask")?),
            None => None,
        };
        lock_unpoison(&self.inner).set_output_filter(universe, parsed.as_ref());
        Ok(())
    }

    fn set_grand_master(&self, gain: f64) {
        lock_unpoison(&self.inner).set_grand_master(gain);
    }

    fn grand_master(&self) -> f64 {
        lock_unpoison(&self.inner).grand_master()
    }

    fn set_shape_gain(&self, gain: f32) {
        lock_unpoison(&self.inner).set_shape_gain(gain);
    }

    fn shape_gain(&self) -> f32 {
        lock_unpoison(&self.inner).shape_gain()
    }

    fn set_layer_gain(&self, layer_id: &str, gain: f32) -> PyResult<()> {
        let layer = DmxLayerId::from_str(layer_id).map_err(map_dmx_err)?;
        lock_unpoison(&self.inner).set_layer_gain(layer, gain);
        Ok(())
    }

    #[pyo3(signature = (layer_id, universe, channels, active_mask, gain = 1.0, anchor = None))]
    fn submit_layer(
        &self,
        layer_id: &str,
        universe: u32,
        channels: &Bound<'_, PyAny>,
        active_mask: &Bound<'_, PyAny>,
        gain: f32,
        anchor: Option<&Bound<'_, PyAny>>,
    ) -> PyResult<()> {
        let layer = DmxLayerId::from_str(layer_id).map_err(map_dmx_err)?;
        let ch = extract_fixed_bytes::<DMX_CHANNELS>(channels, "channels")?;
        let mask = extract_fixed_bytes::<DMX_CHANNELS>(active_mask, "active_mask")?;
        let anc = match anchor {
            Some(obj) => Some(extract_fixed_bytes::<DMX_CHANNELS>(obj, "anchor")?),
            None => None,
        };
        lock_unpoison(&self.inner)
            .submit_layer(layer, universe, &ch, &mask, gain, anc.as_ref())
            .map_err(map_dmx_err)
    }

    fn notify_clip_takeover(&self, universe: u32, active_mask: &Bound<'_, PyAny>) -> PyResult<()> {
        let mask = extract_fixed_bytes::<DMX_CHANNELS>(active_mask, "active_mask")?;
        lock_unpoison(&self.inner).notify_clip_takeover(universe, &mask);
        Ok(())
    }

    #[pyo3(signature = (layer_id, universe = None))]
    fn clear_layer(&self, layer_id: &str, universe: Option<u32>) -> PyResult<()> {
        let layer = DmxLayerId::from_str(layer_id).map_err(map_dmx_err)?;
        lock_unpoison(&self.inner).clear_layer(layer, universe);
        Ok(())
    }

    fn release_all(&self) {
        lock_unpoison(&self.inner).release_all();
    }

    fn reset_sent_baseline(&self) {
        lock_unpoison(&self.inner).reset_sent_baseline();
    }

    fn known_universes(&self) -> Vec<u32> {
        lock_unpoison(&self.inner).known_universes()
    }

    fn mark_dirty(&self, universe: u32) {
        lock_unpoison(&self.inner).mark_dirty(universe);
    }

    fn mark_all_known_dirty(&self) {
        lock_unpoison(&self.inner).mark_all_known_dirty();
    }

    fn virtual_snapshot<'py>(&self, py: Python<'py>, universe: u32) -> Option<Bound<'py, PyBytes>> {
        lock_unpoison(&self.inner)
            .virtual_snapshot(universe)
            .map(|buf| PyBytes::new(py, &buf))
    }

    fn physical_snapshot<'py>(
        &self,
        py: Python<'py>,
        universe: u32,
    ) -> Option<Bound<'py, PyBytes>> {
        lock_unpoison(&self.inner)
            .physical_snapshot(universe)
            .map(|buf| PyBytes::new(py, &buf))
    }

    fn mix_universe<'py>(
        &self,
        py: Python<'py>,
        universe: u32,
    ) -> (Bound<'py, PyBytes>, Bound<'py, PyBytes>) {
        let inner = Arc::clone(&self.inner);
        let (virt, phys) = py.detach(|| lock_unpoison(&inner).mix_universe(universe));
        (PyBytes::new(py, &virt), PyBytes::new(py, &phys))
    }

    #[pyo3(signature = (universe, safety, mutate_interlock = true))]
    fn mix_universe_with_interlock<'py>(
        &self,
        py: Python<'py>,
        universe: u32,
        safety: &PySafetyInterlockEngine,
        mutate_interlock: bool,
    ) -> (Bound<'py, PyBytes>, Bound<'py, PyBytes>) {
        let mixer_arc = Arc::clone(&self.inner);
        let safety_arc = safety.shared_arc();
        // Lock ordering matches OutputPacer: mixer FIRST, safety SECOND.
        let (virt, phys) = py.detach(|| {
            let mut mixer = lock_unpoison(&mixer_arc);
            let mut interlock = lock_unpoison(&safety_arc);
            if mutate_interlock {
                mixer.mix_universe_with_interlock(universe, &mut interlock)
            } else {
                mixer.preview_universe_with_interlock(universe, &interlock)
            }
        });
        (PyBytes::new(py, &virt), PyBytes::new(py, &phys))
    }

    fn mix_dirty_batch<'py>(&self, py: Python<'py>) -> Vec<(u32, Bound<'py, PyBytes>, bool)> {
        let inner = Arc::clone(&self.inner);
        let batch = py.detach(|| lock_unpoison(&inner).mix_dirty_batch());
        batch
            .into_iter()
            .map(|(u, phys, changed)| (u, PyBytes::new(py, &phys), changed))
            .collect()
    }

    #[pyo3(signature = (safety, universes = None))]
    fn mix_dirty_batch_with_interlock<'py>(
        &self,
        py: Python<'py>,
        safety: &PySafetyInterlockEngine,
        universes: Option<Vec<u32>>,
    ) -> Vec<(u32, Bound<'py, PyBytes>, bool)> {
        let mixer_arc = Arc::clone(&self.inner);
        let safety_arc = safety.shared_arc();
        // Lock ordering matches OutputPacer: mixer FIRST, safety SECOND.
        let batch = py.detach(|| {
            let mut mixer = lock_unpoison(&mixer_arc);
            let mut interlock = lock_unpoison(&safety_arc);
            match universes {
                Some(unis) => mixer.mix_universes_with_interlock(&unis, &mut interlock),
                None => mixer.mix_dirty_batch_with_interlock(&mut interlock),
            }
        });
        batch
            .into_iter()
            .map(|(u, phys, changed)| (u, PyBytes::new(py, &phys), changed))
            .collect()
    }

    fn channel_owners(&self, py: Python<'_>, universe: u32) -> Vec<Vec<String>> {
        let inner = Arc::clone(&self.inner);
        py.detach(|| {
            lock_unpoison(&inner)
                .channel_owners(universe)
                .into_iter()
                .map(|owners| {
                    owners
                        .into_iter()
                        .map(|id| id.as_str().to_owned())
                        .collect()
                })
                .collect()
        })
    }
}

/// Six-state hardware safety interlock engine (`0..=5`).
#[pyclass(name = "SafetyInterlockEngine")]
pub struct PySafetyInterlockEngine {
    inner: Arc<Mutex<RustSafetyInterlockEngine>>,
}

impl PySafetyInterlockEngine {
    pub(crate) fn shared_arc(&self) -> Arc<Mutex<RustSafetyInterlockEngine>> {
        Arc::clone(&self.inner)
    }
}

#[pymethods]
impl PySafetyInterlockEngine {
    #[new]
    fn new() -> Self {
        Self {
            inner: Arc::new(Mutex::new(RustSafetyInterlockEngine::new())),
        }
    }

    fn set_rules(&self, rules_json: &Bound<'_, PyAny>) -> PyResult<()> {
        let raw = extract_bytes_or_str(rules_json, "rules_json")?;
        lock_unpoison(&self.inner)
            .set_rules_json(&raw)
            .map_err(map_dmx_err)
    }

    fn arm(&self) {
        lock_unpoison(&self.inner).arm();
    }

    fn disarm(&self) {
        lock_unpoison(&self.inner).disarm();
    }

    fn trigger_blackout(&self) {
        lock_unpoison(&self.inner).trigger_blackout();
    }

    fn reset(&self) {
        lock_unpoison(&self.inner).reset();
    }

    fn state(&self) -> u8 {
        lock_unpoison(&self.inner).state().as_u8()
    }

    fn max_device_state(&self) -> u8 {
        lock_unpoison(&self.inner).max_device_state().as_u8()
    }

    fn device_state(&self, index: usize) -> Option<u8> {
        lock_unpoison(&self.inner)
            .device_state(index)
            .map(|s| s.as_u8())
    }

    fn is_armed(&self) -> bool {
        lock_unpoison(&self.inner).is_armed()
    }

    fn rule_count(&self) -> usize {
        lock_unpoison(&self.inner).rule_count()
    }

    fn process<'py>(
        &self,
        py: Python<'py>,
        universe: u32,
        frame: &Bound<'py, PyAny>,
    ) -> PyResult<Bound<'py, PyBytes>> {
        let arr = extract_fixed_bytes::<DMX_CHANNELS>(frame, "frame")?;
        let inner = Arc::clone(&self.inner);
        let out = py.detach(|| lock_unpoison(&inner).process(universe, &arr));
        Ok(PyBytes::new(py, &out))
    }
}

/// Dedicated OS-thread high-resolution DMX UDP output pacer.
#[pyclass(name = "OutputPacer")]
pub struct PyOutputPacer {
    inner: Arc<Mutex<RustOutputPacer>>,
}

#[pymethods]
impl PyOutputPacer {
    #[new]
    #[pyo3(signature = (hz = 40.0))]
    fn new(hz: f64) -> PyResult<Self> {
        let pacer = RustOutputPacer::new(hz).map_err(map_dmx_err)?;
        Ok(Self {
            inner: Arc::new(Mutex::new(pacer)),
        })
    }

    fn start(
        &self,
        py: Python<'_>,
        mixer: &PyDmxMixerEngine,
        safety: &PySafetyInterlockEngine,
        routes_json: &Bound<'_, PyAny>,
    ) -> PyResult<()> {
        let raw_routes = extract_bytes_or_str(routes_json, "routes_json")?;
        let mixer_arc = mixer.shared_arc();
        let safety_arc = safety.shared_arc();
        let inner = Arc::clone(&self.inner);
        py.detach(|| {
            lock_unpoison(&inner).start_with_routes_json(mixer_arc, safety_arc, &raw_routes)
        })
        .map_err(map_dmx_err)
    }

    fn stop(&self, py: Python<'_>) {
        let inner = Arc::clone(&self.inner);
        py.detach(|| lock_unpoison(&inner).stop());
    }

    fn is_running(&self) -> bool {
        lock_unpoison(&self.inner).is_running()
    }

    fn hz(&self) -> f64 {
        lock_unpoison(&self.inner).hz()
    }

    fn stats<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyDict>> {
        let st = lock_unpoison(&self.inner).stats();
        let d = PyDict::new(py);
        d.set_item("ticks", st.ticks)?;
        d.set_item("overruns", st.overruns)?;
        d.set_item("packets_sent", st.packets_sent)?;
        d.set_item("bytes_sent", st.bytes_sent)?;
        d.set_item("keepalives_sent", st.keepalives_sent)?;
        d.set_item("skipped_unchanged", st.skipped_unchanged)?;
        d.set_item("send_errors", st.send_errors)?;
        d.set_item("last_jitter_us", st.last_jitter_us)?;
        d.set_item("max_jitter_us", st.max_jitter_us)?;
        d.set_item("mean_jitter_us", st.mean_jitter_us)?;
        d.set_item("running", st.running)?;
        d.set_item("hz", st.hz)?;
        Ok(d)
    }
}

pub(crate) fn register(py: Python<'_>, parent: &Bound<'_, PyModule>) -> PyResult<()> {
    let sub = PyModule::new(py, "dmx")?;
    sub.add("DMX_CHANNELS", DMX_CHANNELS)?;
    sub.add_function(wrap_pyfunction!(apply_grand_master, &sub)?)?;
    sub.add_function(wrap_pyfunction!(motor_8bit_to_16bit_pair, &sub)?)?;
    sub.add_function(wrap_pyfunction!(encode_artnet_dmx, &sub)?)?;
    sub.add_function(wrap_pyfunction!(encode_artnet_dmx_padded, &sub)?)?;
    sub.add_function(wrap_pyfunction!(parse_artnet_dmx, &sub)?)?;
    sub.add_function(wrap_pyfunction!(encode_artnet_poll, &sub)?)?;
    sub.add_function(wrap_pyfunction!(encode_sacn_dmx, &sub)?)?;
    sub.add_function(wrap_pyfunction!(encode_sacn_dmx_slice, &sub)?)?;
    sub.add_function(wrap_pyfunction!(parse_sacn_dmx, &sub)?)?;
    sub.add_function(wrap_pyfunction!(encode_beyond_sntc, &sub)?)?;
    sub.add_function(wrap_pyfunction!(encode_sntc_clock_frame, &sub)?)?;
    sub.add_function(wrap_pyfunction!(parse_beyond_sntc, &sub)?)?;
    sub.add_class::<PyDmxMixerEngine>()?;
    sub.add_class::<PySafetyInterlockEngine>()?;
    sub.add_class::<PyOutputPacer>()?;
    register_submodule(py, parent, "dmx", &sub)
}
