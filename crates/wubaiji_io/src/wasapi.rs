//! Safe Windows `IAudioClient3` low-latency shared-mode WASAPI capture & loopback.
//!
//! Replaces raw `ctypes` COM vtable indexing (`src/audio/wasapi_low_latency.py`) with
//! Microsoft's official `windows` crate, RAII COM/Win32 guards, and a lock-free SPSC
//! atomic ring buffer for `read_samples()`.

use std::sync::Arc;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, AtomicUsize, Ordering};
use std::thread::JoinHandle;

use crate::error::WubaijiIoError;

/// Metadata describing an active Windows WASAPI audio endpoint.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AudioDeviceInfo {
    /// Windows MMDevice endpoint ID string.
    pub id: String,
    /// Human-readable friendly device name.
    pub name: String,
    /// Whether this device is the default console capture endpoint.
    pub is_default_capture: bool,
    /// Whether this device is the default console render endpoint (loopback source).
    pub is_default_render: bool,
    /// Whether loopback capture is supported (render endpoints).
    pub is_loopback_capable: bool,
    /// Native shared-mode mix sample rate in Hz.
    pub default_sample_rate: u32,
    /// Native shared-mode channel count.
    pub channels: u16,
}

/// Live telemetry for an active [`WasapiCaptureSession`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct CaptureStats {
    pub sample_rate: u32,
    pub channels: u16,
    pub period_frames: u32,
    pub frames_captured: u64,
    pub samples_dropped: u64,
    pub active: bool,
}

/// Lock-free single-producer single-consumer (SPSC) `f32` audio ring buffer.
///
/// Implemented in 100% safe Rust using `Acquire`/`Release` atomic cursor ordering.
pub struct SpscAudioRing {
    slots: Box<[AtomicU32]>,
    mask: usize,
    write_pos: AtomicUsize,
    read_pos: AtomicUsize,
    dropped_samples: AtomicU64,
}

impl SpscAudioRing {
    /// Create a lock-free SPSC ring buffer with capacity rounded up to a power of two.
    pub fn new(min_capacity: usize) -> Self {
        let cap = min_capacity.max(64).next_power_of_two();
        let slots = (0..cap)
            .map(|_| AtomicU32::new(0))
            .collect::<Vec<_>>()
            .into_boxed_slice();
        Self {
            slots,
            mask: cap - 1,
            write_pos: AtomicUsize::new(0),
            read_pos: AtomicUsize::new(0),
            dropped_samples: AtomicU64::new(0),
        }
    }

    /// Ring capacity in mono `f32` samples.
    pub fn capacity(&self) -> usize {
        self.slots.len()
    }

    /// Number of samples currently queued for reading.
    pub fn available(&self) -> usize {
        let w = self.write_pos.load(Ordering::Acquire);
        let r = self.read_pos.load(Ordering::Acquire);
        w.saturating_sub(r)
    }

    /// Cumulative samples dropped due to consumer backpressure.
    pub fn dropped(&self) -> u64 {
        self.dropped_samples.load(Ordering::Relaxed)
    }

    /// Producer side: push mono `f32` samples without locking.
    pub fn push_slice(&self, samples: &[f32]) -> usize {
        let cap = self.slots.len();
        let r = self.read_pos.load(Ordering::Acquire);
        let w = self.write_pos.load(Ordering::Relaxed);
        let used = w.saturating_sub(r);
        let free = cap.saturating_sub(used);
        let to_write = samples.len().min(free);

        if samples.len() > to_write {
            self.dropped_samples
                .fetch_add((samples.len() - to_write) as u64, Ordering::Relaxed);
        }

        for (i, &sample) in samples[..to_write].iter().enumerate() {
            let slot = (w + i) & self.mask;
            self.slots[slot].store(sample.to_bits(), Ordering::Relaxed);
        }
        self.write_pos.store(w + to_write, Ordering::Release);
        to_write
    }

    /// Consumer side: drain up to `max_samples` into `out` without locking.
    pub fn pop_into(&self, out: &mut Vec<f32>, max_samples: usize) -> usize {
        let w = self.write_pos.load(Ordering::Acquire);
        let r = self.read_pos.load(Ordering::Relaxed);
        let avail = w.saturating_sub(r);
        let to_read = avail.min(max_samples);
        out.reserve(to_read);
        for i in 0..to_read {
            let slot = (r + i) & self.mask;
            out.push(f32::from_bits(self.slots[slot].load(Ordering::Relaxed)));
        }
        self.read_pos.store(r + to_read, Ordering::Release);
        to_read
    }

    /// Consumer side: drain available samples into a new `Vec<f32>`.
    pub fn pop_all(&self, max_samples: Option<usize>) -> Vec<f32> {
        let limit = max_samples.unwrap_or(self.slots.len());
        let mut out = Vec::new();
        self.pop_into(&mut out, limit);
        out
    }
}

/// Active WASAPI capture/loopback stream handle.
pub struct WasapiCaptureSession {
    ring: Arc<SpscAudioRing>,
    stop_flag: Arc<AtomicBool>,
    frames_captured: Arc<AtomicU64>,
    sample_rate: Arc<AtomicU32>,
    channels: Arc<AtomicU32>,
    period_frames: Arc<AtomicU32>,
    active: Arc<AtomicBool>,
    #[cfg(windows)]
    stop_event: Option<Arc<win_impl::SendEventHandle>>,
    thread: Option<JoinHandle<()>>,
}

impl WasapiCaptureSession {
    /// Lock-free read of available mono `f32` samples from the capture ring buffer.
    pub fn read_samples(&self) -> Vec<f32> {
        self.ring.pop_all(None)
    }

    /// Lock-free read of up to `max_samples` (or all available when `None`) mono `f32` samples.
    pub fn read_samples_max(&self, max_samples: Option<usize>) -> Vec<f32> {
        self.ring.pop_all(max_samples)
    }

    /// Lock-free read of up to `max_samples` into caller-supplied buffer.
    pub fn read_samples_into(&self, out: &mut Vec<f32>, max_samples: usize) -> usize {
        self.ring.pop_into(out, max_samples)
    }

    /// Current stream telemetry.
    pub fn stats(&self) -> CaptureStats {
        CaptureStats {
            sample_rate: self.sample_rate.load(Ordering::Relaxed),
            channels: self.channels.load(Ordering::Relaxed) as u16,
            period_frames: self.period_frames.load(Ordering::Relaxed),
            frames_captured: self.frames_captured.load(Ordering::Relaxed),
            samples_dropped: self.ring.dropped(),
            active: self.active.load(Ordering::Acquire),
        }
    }

    /// Stop the capture thread and release all WASAPI/COM resources cleanly.
    pub fn stop(&mut self) {
        self.stop_flag.store(true, Ordering::Release);
        #[cfg(windows)]
        if let Some(ref ev) = self.stop_event {
            ev.signal();
        }
        if let Some(handle) = self.thread.take() {
            let _ = handle.join();
        }
        #[cfg(windows)]
        {
            self.stop_event = None;
        }
        self.active.store(false, Ordering::Release);
    }
}

impl Drop for WasapiCaptureSession {
    fn drop(&mut self) {
        self.stop();
    }
}

/// Choose an engine period aligned to `fundamental` within `[min_p, max_p]`.
pub fn choose_shared_period(requested: u32, min_p: u32, fundamental: u32, max_p: u32) -> u32 {
    if min_p >= max_p {
        return min_p;
    }
    let target = requested.clamp(min_p, max_p);
    if fundamental <= 1 {
        return target;
    }
    let steps = (target - min_p) / fundamental;
    (min_p + steps * fundamental).min(max_p)
}

/// Enumerate active Windows WASAPI capture and render devices.
///
/// Returns `Ok(vec![])` cleanly if no audio endpoints are attached.
pub fn enumerate_devices() -> Result<Vec<AudioDeviceInfo>, WubaijiIoError> {
    #[cfg(windows)]
    {
        win_impl::enumerate_devices()
    }
    #[cfg(not(windows))]
    {
        Ok(Vec::new())
    }
}

/// Start a low-latency WASAPI shared-mode capture or loopback session.
///
/// - `device_id`: `None` selects the default console capture (or render if `loopback == true`) endpoint.
/// - `loopback`: `true` captures system render output via `AUDCLNT_STREAMFLAGS_LOOPBACK`.
/// - `sample_rate`: desired output rate in Hz (`0` uses device native rate).
/// - `ring_capacity`: lock-free ring buffer capacity in mono `f32` samples.
pub fn start_capture(
    device_id: Option<&str>,
    loopback: bool,
    sample_rate: u32,
    ring_capacity: usize,
) -> Result<WasapiCaptureSession, WubaijiIoError> {
    #[cfg(windows)]
    {
        win_impl::start_capture(device_id, loopback, sample_rate, ring_capacity)
    }
    #[cfg(not(windows))]
    {
        let _ = (device_id, loopback, sample_rate, ring_capacity);
        Err(WubaijiIoError::Audio(
            "WASAPI capture is only supported on Windows".into(),
        ))
    }
}

#[cfg(windows)]
#[allow(unsafe_code)]
mod win_impl {
    use std::ffi::OsString;
    use std::os::windows::ffi::{OsStrExt, OsStringExt};
    use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
    use std::sync::{Arc, mpsc};
    use std::time::Duration;

    use windows::Win32::Foundation::{
        CloseHandle, ERROR_NOT_FOUND, HANDLE, RPC_E_CHANGED_MODE, S_FALSE, S_OK, WAIT_OBJECT_0,
    };
    use windows::Win32::Media::Audio::{
        AUDCLNT_BUFFERFLAGS_SILENT, AUDCLNT_SHAREMODE_SHARED, AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
        AUDCLNT_STREAMFLAGS_LOOPBACK, DEVICE_STATE_ACTIVE, EDataFlow, IAudioCaptureClient,
        IAudioClient, IAudioClient3, IMMDevice, IMMDeviceEnumerator, MMDeviceEnumerator,
        WAVEFORMATEX, WAVEFORMATEXTENSIBLE, eCapture, eConsole, eRender,
    };
    use windows::Win32::System::Com::{
        CLSCTX_ALL, COINIT_MULTITHREADED, CoCreateInstance, CoInitializeEx, CoTaskMemFree,
        CoUninitialize, STGM_READ,
    };
    use windows::Win32::System::Threading::{CreateEventW, SetEvent, WaitForMultipleObjects};
    use windows::Win32::UI::Shell::PropertiesSystem::PROPERTYKEY;
    use windows::core::{GUID, HRESULT, Interface, PCWSTR, PWSTR};

    use super::{AudioDeviceInfo, SpscAudioRing, WasapiCaptureSession, choose_shared_period};
    use crate::error::WubaijiIoError;

    const WAVE_FORMAT_PCM_TAG: u16 = 0x0001;
    const WAVE_FORMAT_IEEE_FLOAT_TAG: u16 = 0x0003;
    const WAVE_FORMAT_EXTENSIBLE_TAG: u16 = 0xFFFE;
    const SUBTYPE_IEEE_FLOAT_GUID: GUID =
        GUID::from_u128(0x0000_0003_0000_0010_8000_00aa_0038_9b71);
    const PKEY_DEVICE_FRIENDLY_NAME: PROPERTYKEY = PROPERTYKEY {
        fmtid: GUID::from_u128(0xa45c_254e_df1c_4efd_8020_67d1_46a8_50e0),
        pid: 14,
    };
    const WAIT_TIMEOUT_MS: u32 = 200;

    struct ComGuard {
        should_uninit: bool,
    }

    impl ComGuard {
        fn init_mta() -> Result<Self, WubaijiIoError> {
            // SAFETY: Standard thread-local COM MTA initialization.
            let hr = unsafe { CoInitializeEx(None, COINIT_MULTITHREADED) };
            if hr == S_OK || hr == S_FALSE {
                Ok(Self {
                    should_uninit: true,
                })
            } else if hr == RPC_E_CHANGED_MODE {
                Ok(Self {
                    should_uninit: false,
                })
            } else {
                Err(WubaijiIoError::Audio(format!(
                    "CoInitializeEx failed: 0x{:08x}",
                    hr.0 as u32
                )))
            }
        }
    }

    impl Drop for ComGuard {
        fn drop(&mut self) {
            if self.should_uninit {
                // SAFETY: Matches CoInitializeEx S_OK/S_FALSE on this thread.
                unsafe { CoUninitialize() };
            }
        }
    }

    struct CoTaskMemPtr<T>(*mut T);

    impl<T> Drop for CoTaskMemPtr<T> {
        fn drop(&mut self) {
            if !self.0.is_null() {
                // SAFETY: Pointer allocated by COM (GetId / GetMixFormat).
                unsafe { CoTaskMemFree(Some(self.0.cast())) };
            }
        }
    }

    pub(super) struct SendEventHandle(HANDLE);

    // SAFETY: Win32 event HANDLEs are thread-safe kernel objects usable across threads.
    unsafe impl Send for SendEventHandle {}
    // SAFETY: SetEvent / CloseHandle on Win32 event HANDLEs are thread-safe.
    unsafe impl Sync for SendEventHandle {}

    impl SendEventHandle {
        fn new(manual_reset: bool) -> Result<Self, WubaijiIoError> {
            // SAFETY: CreateEventW with unnamed event and valid flags.
            let handle = unsafe { CreateEventW(None, manual_reset, false, None) }
                .map_err(|e| WubaijiIoError::Audio(format!("CreateEventW failed: {e}")))?;
            Ok(Self(handle))
        }

        fn raw(&self) -> HANDLE {
            self.0
        }

        pub(super) fn signal(&self) {
            // SAFETY: Valid Win32 event HANDLE owned by self.
            unsafe {
                let _ = SetEvent(self.0);
            }
        }
    }

    impl Drop for SendEventHandle {
        fn drop(&mut self) {
            if !self.0.is_invalid() {
                // SAFETY: Owned event HANDLE closed once on drop.
                unsafe {
                    let _ = CloseHandle(self.0);
                }
            }
        }
    }

    fn pwstr_to_string(ptr: PWSTR) -> String {
        if ptr.is_null() {
            return String::new();
        }
        // SAFETY: COM returns null-terminated UTF-16 string.
        unsafe {
            let mut len = 0usize;
            while *ptr.0.add(len) != 0 {
                len += 1;
            }
            let slice = std::slice::from_raw_parts(ptr.0, len);
            OsString::from_wide(slice).to_string_lossy().into_owned()
        }
    }

    fn default_endpoint_id(
        enumerator: &IMMDeviceEnumerator,
        flow: EDataFlow,
    ) -> Result<Option<String>, WubaijiIoError> {
        // SAFETY: Valid COM enumerator pointer.
        let res = unsafe { enumerator.GetDefaultAudioEndpoint(flow, eConsole) };
        match res {
            Ok(dev) => {
                // SAFETY: Valid IMMDevice pointer; freed via CoTaskMemPtr.
                let id_ptr = unsafe { dev.GetId() }
                    .map_err(|e| WubaijiIoError::Audio(format!("IMMDevice::GetId failed: {e}")))?;
                let _guard = CoTaskMemPtr(id_ptr.0);
                Ok(Some(pwstr_to_string(id_ptr)))
            }
            Err(e) if e.code() == HRESULT::from_win32(ERROR_NOT_FOUND.0) => Ok(None),
            Err(_) => Ok(None),
        }
    }

    fn read_device_info(
        dev: &IMMDevice,
        default_cap_id: Option<&str>,
        default_ren_id: Option<&str>,
        is_render: bool,
    ) -> Option<AudioDeviceInfo> {
        // SAFETY: Valid IMMDevice pointer.
        let id_ptr = unsafe { dev.GetId() }.ok()?;
        let _id_guard = CoTaskMemPtr(id_ptr.0);
        let id = pwstr_to_string(id_ptr);

        // SAFETY: Valid IMMDevice pointer; read-only property store.
        let name = match unsafe { dev.OpenPropertyStore(STGM_READ) } {
            Ok(store) => {
                // SAFETY: Valid IPropertyStore pointer; PROPVARIANT drops via PropVariantClear.
                match unsafe { store.GetValue(&PKEY_DEVICE_FRIENDLY_NAME) } {
                    Ok(pv) => {
                        let s = pv.to_string();
                        if s.is_empty() { id.clone() } else { s }
                    }
                    Err(_) => id.clone(),
                }
            }
            Err(_) => id.clone(),
        };

        let (default_sample_rate, channels) =
            // SAFETY: Valid IMMDevice::Activate for IAudioClient3.
            match unsafe { dev.Activate::<IAudioClient3>(CLSCTX_ALL, None) } {
                Ok(ac3) => {
                    // SAFETY: Valid IAudioClient3 pointer; mix_fmt freed via CoTaskMemPtr.
                    match unsafe { ac3.GetMixFormat() } {
                        Ok(fmt_ptr) => {
                            let _fmt_guard = CoTaskMemPtr(fmt_ptr);
                            // SAFETY: GetMixFormat returns non-null packed WAVEFORMATEX.
                            let fmt = unsafe { fmt_ptr.read_unaligned() };
                            (fmt.nSamplesPerSec, fmt.nChannels)
                        }
                        Err(_) => (48_000, 2),
                    }
                }
                Err(_) => (48_000, 2),
            };

        Some(AudioDeviceInfo {
            is_default_capture: !is_render && default_cap_id == Some(id.as_str()),
            is_default_render: is_render && default_ren_id == Some(id.as_str()),
            is_loopback_capable: is_render,
            id,
            name,
            default_sample_rate,
            channels,
        })
    }

    pub(super) fn enumerate_devices() -> Result<Vec<AudioDeviceInfo>, WubaijiIoError> {
        let _com = ComGuard::init_mta()?;
        // SAFETY: Standard MMDeviceEnumerator CoCreateInstance in MTA.
        let enumerator: IMMDeviceEnumerator =
            unsafe { CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL) }.map_err(|e| {
                WubaijiIoError::Audio(format!("CoCreateInstance(MMDeviceEnumerator) failed: {e}"))
            })?;

        let default_cap_id = default_endpoint_id(&enumerator, eCapture)?;
        let default_ren_id = default_endpoint_id(&enumerator, eRender)?;

        let mut out = Vec::new();
        for (flow, is_render) in [(eCapture, false), (eRender, true)] {
            // SAFETY: Valid IMMDeviceEnumerator pointer.
            let Ok(collection) =
                (unsafe { enumerator.EnumAudioEndpoints(flow, DEVICE_STATE_ACTIVE) })
            else {
                continue;
            };
            // SAFETY: Valid IMMDeviceCollection pointer.
            let count = unsafe { collection.GetCount() }.unwrap_or(0);
            for idx in 0..count {
                // SAFETY: idx < count.
                if let Ok(dev) = unsafe { collection.Item(idx) }
                    && let Some(info) = read_device_info(
                        &dev,
                        default_cap_id.as_deref(),
                        default_ren_id.as_deref(),
                        is_render,
                    )
                {
                    out.push(info);
                }
            }
        }
        Ok(out)
    }

    #[derive(Clone, Copy)]
    struct FormatMeta {
        sample_rate: u32,
        channels: u16,
        bits_per_sample: u16,
        is_float: bool,
    }

    fn inspect_format(fmt_ptr: *const WAVEFORMATEX) -> Result<FormatMeta, WubaijiIoError> {
        if fmt_ptr.is_null() {
            return Err(WubaijiIoError::Audio(
                "null WAVEFORMATEX from GetMixFormat".into(),
            ));
        }
        // SAFETY: Non-null packed WAVEFORMATEX returned by WASAPI.
        let fmt = unsafe { fmt_ptr.read_unaligned() };
        let format_tag = fmt.wFormatTag;
        let is_float = if format_tag == WAVE_FORMAT_IEEE_FLOAT_TAG {
            true
        } else if format_tag == WAVE_FORMAT_EXTENSIBLE_TAG && fmt.cbSize >= 22 {
            // SAFETY: cbSize >= 22 guarantees packed WAVEFORMATEXTENSIBLE layout.
            let ext = unsafe { fmt_ptr.cast::<WAVEFORMATEXTENSIBLE>().read_unaligned() };
            let sub_format = ext.SubFormat;
            sub_format == SUBTYPE_IEEE_FLOAT_GUID
        } else {
            false
        };
        if !is_float
            && format_tag != WAVE_FORMAT_PCM_TAG
            && format_tag != WAVE_FORMAT_EXTENSIBLE_TAG
        {
            return Err(WubaijiIoError::Audio(format!(
                "unsupported WASAPI format tag: 0x{format_tag:04x}"
            )));
        }
        Ok(FormatMeta {
            sample_rate: fmt.nSamplesPerSec.max(1),
            channels: fmt.nChannels.max(1),
            bits_per_sample: fmt.wBitsPerSample,
            is_float,
        })
    }

    fn decode_mono_f32(
        data_ptr: *const u8,
        n_frames: usize,
        meta: FormatMeta,
        scratch: &mut Vec<f32>,
    ) {
        scratch.clear();
        if n_frames == 0 {
            return;
        }
        let ch = usize::from(meta.channels);
        let bytes_per_sample = usize::from(meta.bits_per_sample / 8);
        if bytes_per_sample == 0 || data_ptr.is_null() {
            scratch.resize(n_frames, 0.0);
            return;
        }
        let total_samples = n_frames.saturating_mul(ch);
        let total_bytes = total_samples.saturating_mul(bytes_per_sample);
        // SAFETY: WASAPI GetBuffer guarantees `n_frames * nBlockAlign` readable bytes until ReleaseBuffer.
        let raw = unsafe { std::slice::from_raw_parts(data_ptr, total_bytes) };

        scratch.reserve(n_frames);
        let inv_ch = 1.0f32 / (ch as f32);
        if meta.is_float && meta.bits_per_sample == 32 {
            for frame in raw.chunks_exact(ch * 4) {
                let mut sum = 0.0f32;
                for s in frame.chunks_exact(4) {
                    sum += f32::from_le_bytes([s[0], s[1], s[2], s[3]]);
                }
                scratch.push(sum * inv_ch);
            }
        } else if meta.bits_per_sample == 32 {
            for frame in raw.chunks_exact(ch * 4) {
                let mut sum = 0.0f32;
                for s in frame.chunks_exact(4) {
                    let v = i32::from_le_bytes([s[0], s[1], s[2], s[3]]);
                    sum += (v as f32) / 2_147_483_648.0;
                }
                scratch.push(sum * inv_ch);
            }
        } else if meta.bits_per_sample == 16 {
            for frame in raw.chunks_exact(ch * 2) {
                let mut sum = 0.0f32;
                for s in frame.chunks_exact(2) {
                    let v = i16::from_le_bytes([s[0], s[1]]);
                    sum += f32::from(v) / 32_768.0;
                }
                scratch.push(sum * inv_ch);
            }
        } else {
            scratch.resize(n_frames, 0.0);
        }
    }

    fn resample_linear(input: &[f32], src_rate: u32, dst_rate: u32, out: &mut Vec<f32>) {
        out.clear();
        if input.is_empty() || src_rate == 0 || dst_rate == 0 || src_rate == dst_rate {
            out.extend_from_slice(input);
            return;
        }
        let ratio = (dst_rate as f64) / (src_rate as f64);
        let out_len = ((input.len() as f64) * ratio).round().max(1.0) as usize;
        out.reserve(out_len);
        for i in 0..out_len {
            let pos = (i as f64) / ratio;
            let idx = (pos.floor() as usize).min(input.len() - 1);
            let frac = (pos - (idx as f64)) as f32;
            let a = input[idx];
            let b = input[(idx + 1).min(input.len() - 1)];
            out.push(a + (b - a) * frac);
        }
    }

    fn resolve_endpoint(
        enumerator: &IMMDeviceEnumerator,
        device_id: Option<&str>,
        loopback: bool,
    ) -> Result<IMMDevice, WubaijiIoError> {
        if let Some(id) = device_id {
            let wide: Vec<u16> = OsString::from(id)
                .encode_wide()
                .chain(std::iter::once(0))
                .collect();
            // SAFETY: Null-terminated UTF-16 device ID passed to GetDevice.
            unsafe { enumerator.GetDevice(PCWSTR(wide.as_ptr())) }.map_err(|e| {
                WubaijiIoError::Audio(format!("IMMDeviceEnumerator::GetDevice({id}) failed: {e}"))
            })
        } else {
            let flow = if loopback { eRender } else { eCapture };
            // SAFETY: Valid enumerator querying default console endpoint.
            unsafe { enumerator.GetDefaultAudioEndpoint(flow, eConsole) }.map_err(|e| {
                WubaijiIoError::Audio(format!(
                    "no default WASAPI {} endpoint available: {e}",
                    if loopback { "render" } else { "capture" }
                ))
            })
        }
    }

    pub(super) fn start_capture(
        device_id: Option<&str>,
        loopback: bool,
        requested_sample_rate: u32,
        ring_capacity: usize,
    ) -> Result<WasapiCaptureSession, WubaijiIoError> {
        let stop_ev = Arc::new(SendEventHandle::new(true)?);
        let stop_ev_clone = Arc::clone(&stop_ev);
        let stop_flag = Arc::new(AtomicBool::new(false));
        let stop_flag_thread = Arc::clone(&stop_flag);
        let ring = Arc::new(SpscAudioRing::new(ring_capacity));
        let ring_thread = Arc::clone(&ring);

        let frames_captured = Arc::new(AtomicU64::new(0));
        let sample_rate_atomic = Arc::new(AtomicU32::new(requested_sample_rate));
        let channels_atomic = Arc::new(AtomicU32::new(1));
        let period_atomic = Arc::new(AtomicU32::new(0));
        let active_atomic = Arc::new(AtomicBool::new(false));

        let fc_t = Arc::clone(&frames_captured);
        let sr_t = Arc::clone(&sample_rate_atomic);
        let ch_t = Arc::clone(&channels_atomic);
        let per_t = Arc::clone(&period_atomic);
        let act_t = Arc::clone(&active_atomic);
        let dev_id_owned = device_id.map(str::to_owned);

        let (ready_tx, ready_rx) = mpsc::channel::<Result<(), WubaijiIoError>>();

        let handle = std::thread::Builder::new()
            .name("wubaiji-wasapi".into())
            .spawn(move || {
                run_capture_thread(
                    dev_id_owned.as_deref(),
                    loopback,
                    requested_sample_rate,
                    stop_ev_clone,
                    stop_flag_thread,
                    ring_thread,
                    fc_t,
                    sr_t,
                    ch_t,
                    per_t,
                    act_t,
                    ready_tx,
                );
            })
            .map_err(|e| WubaijiIoError::Audio(format!("failed spawning WASAPI thread: {e}")))?;

        match ready_rx.recv_timeout(Duration::from_secs(3)) {
            Ok(Ok(())) => Ok(WasapiCaptureSession {
                ring,
                stop_flag,
                frames_captured,
                sample_rate: sample_rate_atomic,
                channels: channels_atomic,
                period_frames: period_atomic,
                active: active_atomic,
                stop_event: Some(stop_ev),
                thread: Some(handle),
            }),
            Ok(Err(err)) => {
                stop_flag.store(true, Ordering::Release);
                let _ = handle.join();
                Err(err)
            }
            Err(_) => {
                stop_flag.store(true, Ordering::Release);
                let _ = handle.join();
                Err(WubaijiIoError::Audio(
                    "timed out initializing WASAPI capture stream".into(),
                ))
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn run_capture_thread(
        device_id: Option<&str>,
        loopback: bool,
        requested_sample_rate: u32,
        stop_ev: Arc<SendEventHandle>,
        stop_flag: Arc<AtomicBool>,
        ring: Arc<SpscAudioRing>,
        frames_captured: Arc<AtomicU64>,
        sample_rate_atomic: Arc<AtomicU32>,
        channels_atomic: Arc<AtomicU32>,
        period_atomic: Arc<AtomicU32>,
        active_atomic: Arc<AtomicBool>,
        ready_tx: mpsc::Sender<Result<(), WubaijiIoError>>,
    ) {
        let _com = match ComGuard::init_mta() {
            Ok(guard) => guard,
            Err(err) => {
                let _ = ready_tx.send(Err(err));
                return;
            }
        };

        let init_res = (|| -> Result<(IAudioClient, IAudioCaptureClient, FormatMeta, Option<SendEventHandle>, bool), WubaijiIoError> {
            // SAFETY: Create MMDeviceEnumerator inside MTA capture thread.
            let enumerator: IMMDeviceEnumerator =
                unsafe { CoCreateInstance(&MMDeviceEnumerator, None, CLSCTX_ALL) }.map_err(|e| {
                    WubaijiIoError::Audio(format!("MMDeviceEnumerator failed: {e}"))
                })?;
            let device = resolve_endpoint(&enumerator, device_id, loopback)?;

            if !loopback {
                // SAFETY: Activate IAudioClient3 on capture endpoint.
                let ac3: IAudioClient3 = unsafe { device.Activate(CLSCTX_ALL, None) }
                    .map_err(|e| WubaijiIoError::Audio(format!("Activate(IAudioClient3) failed: {e}")))?;
                // SAFETY: GetMixFormat returns CoTaskMemAlloc'd WAVEFORMATEX.
                let fmt_ptr = unsafe { ac3.GetMixFormat() }
                    .map_err(|e| WubaijiIoError::Audio(format!("GetMixFormat failed: {e}")))?;
                let _fmt_guard = CoTaskMemPtr(fmt_ptr);
                let meta = inspect_format(fmt_ptr)?;

                let (mut def_p, mut fund_p, mut min_p, mut max_p) = (0u32, 0u32, 0u32, 0u32);
                // SAFETY: Valid IAudioClient3 and WAVEFORMATEX pointers.
                unsafe {
                    ac3.GetSharedModeEnginePeriod(fmt_ptr, &mut def_p, &mut fund_p, &mut min_p, &mut max_p)
                }
                .map_err(|e| WubaijiIoError::Audio(format!("GetSharedModeEnginePeriod failed: {e}")))?;

                // Target ~4ms low-latency shared period aligned to fundamental period.
                let target_frames = (meta.sample_rate / 250).max(64);
                let period = choose_shared_period(target_frames, min_p, fund_p, max_p);

                // SAFETY: Valid IAudioClient3 low-latency event-callback shared stream init.
                unsafe {
                    ac3.InitializeSharedAudioStream(
                        AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
                        period,
                        fmt_ptr,
                        None,
                    )
                }
                .map_err(|e| WubaijiIoError::Audio(format!("InitializeSharedAudioStream failed: {e}")))?;

                let sample_ev = SendEventHandle::new(false)?;
                // SAFETY: Valid Win32 event HANDLE registered on IAudioClient3.
                unsafe { ac3.SetEventHandle(sample_ev.raw()) }
                    .map_err(|e| WubaijiIoError::Audio(format!("SetEventHandle failed: {e}")))?;

                // SAFETY: Get IAudioCaptureClient service from initialized client.
                let cap: IAudioCaptureClient = unsafe { ac3.GetService() }
                    .map_err(|e| WubaijiIoError::Audio(format!("GetService(IAudioCaptureClient) failed: {e}")))?;

                let client: IAudioClient = ac3.cast()
                    .map_err(|e| WubaijiIoError::Audio(format!("IAudioClient cast failed: {e}")))?;
                period_atomic.store(period, Ordering::Relaxed);
                Ok((client, cap, meta, Some(sample_ev), true))
            } else {
                // SAFETY: Activate IAudioClient on render endpoint for WASAPI loopback.
                let client: IAudioClient = unsafe { device.Activate(CLSCTX_ALL, None) }
                    .map_err(|e| WubaijiIoError::Audio(format!("Activate(IAudioClient) failed: {e}")))?;
                // SAFETY: GetMixFormat returns CoTaskMemAlloc'd WAVEFORMATEX.
                let fmt_ptr = unsafe { client.GetMixFormat() }
                    .map_err(|e| WubaijiIoError::Audio(format!("GetMixFormat failed: {e}")))?;
                let _fmt_guard = CoTaskMemPtr(fmt_ptr);
                let meta = inspect_format(fmt_ptr)?;

                let ev_res = unsafe {
                    client.Initialize(
                        AUDCLNT_SHAREMODE_SHARED,
                        AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK,
                        0,
                        0,
                        fmt_ptr,
                        None,
                    )
                };
                let (sample_ev, event_driven) = if ev_res.is_ok() {
                    let ev = SendEventHandle::new(false)?;
                    // SAFETY: Event-driven loopback supported on this endpoint.
                    unsafe { client.SetEventHandle(ev.raw()) }
                        .map_err(|e| WubaijiIoError::Audio(format!("SetEventHandle(loopback) failed: {e}")))?;
                    (Some(ev), true)
                } else {
                    // Fallback to timer-polled shared loopback (20ms buffer).
                    // SAFETY: Standard shared-mode loopback initialization.
                    unsafe {
                        client.Initialize(
                            AUDCLNT_SHAREMODE_SHARED,
                            AUDCLNT_STREAMFLAGS_LOOPBACK,
                            200_000,
                            0,
                            fmt_ptr,
                            None,
                        )
                    }
                    .map_err(|e| WubaijiIoError::Audio(format!("Initialize(loopback) failed: {e}")))?;
                    (None, false)
                };

                // SAFETY: Get IAudioCaptureClient service from initialized client.
                let cap: IAudioCaptureClient = unsafe { client.GetService() }
                    .map_err(|e| WubaijiIoError::Audio(format!("GetService(IAudioCaptureClient) failed: {e}")))?;
                period_atomic.store((meta.sample_rate / 100).max(64), Ordering::Relaxed);
                Ok((client, cap, meta, sample_ev, event_driven))
            }
        })();

        let (client, cap, meta, sample_ev, event_driven) = match init_res {
            Ok(parts) => parts,
            Err(err) => {
                let _ = ready_tx.send(Err(err));
                return;
            }
        };

        let effective_sr = if requested_sample_rate == 0 {
            meta.sample_rate
        } else {
            requested_sample_rate
        };
        sample_rate_atomic.store(effective_sr, Ordering::Relaxed);
        channels_atomic.store(u32::from(meta.channels), Ordering::Relaxed);

        // SAFETY: Valid initialized IAudioClient.
        if let Err(e) = unsafe { client.Start() } {
            let _ = ready_tx.send(Err(WubaijiIoError::Audio(format!(
                "IAudioClient::Start failed: {e}"
            ))));
            return;
        }
        active_atomic.store(true, Ordering::Release);
        let _ = ready_tx.send(Ok(()));

        let mut mono_scratch = Vec::with_capacity(4096);
        let mut resampled_scratch = Vec::with_capacity(4096);

        while !stop_flag.load(Ordering::Acquire) {
            if event_driven && let Some(ref ev) = sample_ev {
                let handles = [stop_ev.raw(), ev.raw()];
                // SAFETY: Valid Win32 event handles for the lifetime of this thread.
                let rc = unsafe { WaitForMultipleObjects(&handles, false, WAIT_TIMEOUT_MS) };
                if rc == WAIT_OBJECT_0 || stop_flag.load(Ordering::Acquire) {
                    break;
                }
            } else {
                std::thread::sleep(Duration::from_millis(5));
            }

            loop {
                if stop_flag.load(Ordering::Acquire) {
                    break;
                }
                // SAFETY: Valid IAudioCaptureClient pointer.
                let pkt = match unsafe { cap.GetNextPacketSize() } {
                    Ok(n) if n > 0 => n,
                    _ => break,
                };
                let _ = pkt;
                let mut data_ptr: *mut u8 = std::ptr::null_mut();
                let mut num_frames = 0u32;
                let mut flags = 0u32;
                // SAFETY: Valid out pointers for GetBuffer.
                if unsafe { cap.GetBuffer(&mut data_ptr, &mut num_frames, &mut flags, None, None) }
                    .is_err()
                {
                    break;
                }
                let n = num_frames as usize;
                if n > 0 {
                    let silent =
                        (flags & (AUDCLNT_BUFFERFLAGS_SILENT.0 as u32)) != 0 || data_ptr.is_null();
                    if silent {
                        mono_scratch.clear();
                        mono_scratch.resize(n, 0.0);
                    } else {
                        decode_mono_f32(data_ptr, n, meta, &mut mono_scratch);
                    }
                    resample_linear(
                        &mono_scratch,
                        meta.sample_rate,
                        effective_sr,
                        &mut resampled_scratch,
                    );
                    ring.push_slice(&resampled_scratch);
                    frames_captured.fetch_add(u64::from(num_frames), Ordering::Relaxed);
                }
                // SAFETY: Matches successful GetBuffer above.
                let _ = unsafe { cap.ReleaseBuffer(num_frames) };
            }
        }

        // SAFETY: Valid started IAudioClient.
        unsafe {
            let _ = client.Stop();
        }
        active_atomic.store(false, Ordering::Release);
    }
}
