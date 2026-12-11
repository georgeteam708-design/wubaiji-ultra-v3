//! Safe `libloading`-backed dynamic bridge over `native/include/wubaiji_abi.h` (ABI v3).
//!
//! Safety guarantees:
//! - Enforces `wubaiji_dx12_abi_version() == 3` before constructing any session or issuing queries.
//! - Serializes native handle access via a `Mutex<Option<NonNull<WubaijiDx12Session>>>` so
//!   concurrent calls and idempotent `close()` / `Drop` cannot race or double-free.
//! - Guarantees `wubaiji_dx12_destroy` finishes strictly before the `libloading::Library` handle
//!   is unloaded.
//! - Caps two-phase output allocations and retry counts so malformed native replies cannot abort
//!   or loop indefinitely.

#![allow(unsafe_code)]

use core::ffi::c_char;
use core::mem::size_of;
use core::ptr::{self, NonNull};
use std::ffi::{CStr, CString};
use std::path::Path;
use std::sync::{Mutex, MutexGuard};

use libloading::Library;
use thiserror::Error;

use crate::abi::{
    FnDx12AbiVersion, FnDx12ConfigureViewport, FnDx12Create, FnDx12Destroy, FnDx12LastError,
    FnDx12PollEventsFb, FnDx12PublishProgrammeClock, FnDx12PushDmxUniverses, FnDx12PushInput,
    FnDx12PushSpatialPoses, FnDx12QueryFb, FnDx12RenderOfflineFrame, FnDx12SubmitCommandFb,
    RawDx12Status, WUBAIJI_DX12_ABI_VERSION, WUBAIJI_ENGINE3D_FILE_IDENTIFIER, WubaijiDmxFrameMeta,
    WubaijiDmxUniverseFrame, WubaijiDx12CreateParams, WubaijiDx12Session, WubaijiDx12Status,
    WubaijiInputKind, WubaijiOfflineFrameDesc, WubaijiOfflineFrameResult, WubaijiPixelFormat,
    WubaijiSpatialPose, WubaijiViewportInput, create_flags, offline_flags,
};

const CREATE_ERROR_BUF_LEN: usize = 2048;
const LAST_ERROR_BUF_LEN: usize = 2048;
const INITIAL_FB_BUF_CAP: usize = 4096;
const MAX_FB_REPLY_BYTES: usize = 64 * 1024 * 1024;
const MAX_OFFLINE_FRAME_BYTES: usize = 512 * 1024 * 1024;
const MAX_RESIZE_ATTEMPTS: usize = 4;

/// Errors returned by [`Dx12SessionBridge`] and stateless ABI helper entry points.
#[derive(Debug, Error)]
pub enum Dx12Error {
    /// Failed to dynamically open the native engine DLL.
    #[error("failed to load DX12 engine library '{path}': {detail}")]
    LoadLibrary { path: String, detail: String },

    /// Required ABI v3 symbol was not exported by the DLL.
    #[error("missing required symbol '{symbol}' in DX12 engine library: {detail}")]
    MissingSymbol {
        symbol: &'static str,
        detail: String,
    },

    /// DLL exported an ABI version other than [`WUBAIJI_DX12_ABI_VERSION`].
    #[error("DX12 ABI version mismatch: expected {expected}, library reported {actual}")]
    AbiMismatch { expected: u32, actual: u32 },

    /// Caller supplied invalid numeric, slice, or protocol arguments.
    #[error("invalid argument: {0}")]
    InvalidArgument(String),

    /// Caller supplied a UTF-8 string containing an interior NUL byte.
    #[error("string argument '{field}' contains an interior NUL byte")]
    InteriorNul { field: &'static str },

    /// Operation attempted after [`Dx12SessionBridge::close`] was called.
    #[error("DX12 session bridge has already been closed")]
    SessionClosed,

    /// Native `wubaiji_dx12_create` returned `OK` yet left `out_session` null.
    #[error("wubaiji_dx12_create succeeded without returning a valid session handle")]
    NullSessionReturned,

    /// Native DLL returned a non-`OK` status code (including `wubaiji_dx12_last_error` context).
    #[error("DX12 call '{operation}' failed with status {code} ({status:?}): {detail}")]
    NativeStatus {
        operation: &'static str,
        code: RawDx12Status,
        status: Option<WubaijiDx12Status>,
        detail: String,
    },

    /// Native DLL requested an allocation exceeding safety limits.
    #[error("DX12 call '{operation}' requested {bytes} bytes, exceeding safety limit {limit}")]
    ResponseTooLarge {
        operation: &'static str,
        bytes: usize,
        limit: usize,
    },

    /// Native DLL kept returning `ERR_BUFFER_TOO_SMALL` beyond the bounded retry limit.
    #[error("DX12 call '{operation}' did not converge within {MAX_RESIZE_ATTEMPTS} buffer resizes")]
    BufferRetryExhausted { operation: &'static str },
}

/// Safe Rust builder config matching `Dx12SessionBridge.__init__` in `RUST_CORE_SPEC.md` §2.6.
#[derive(Debug, Clone, PartialEq)]
pub struct Dx12CreateConfig {
    pub hwnd: u64,
    pub notify_hwnd: u64,
    pub notify_msg_id: u32,
    pub width: u32,
    pub height: u32,
    pub dpi_scale: f32,
    pub prefer_warp: bool,
    pub enable_debug_layer: bool,
    pub headless: bool,
    pub hdr_swapchain: bool,
    pub resource_root: String,
    pub xess_dll_dir: String,
    pub fsr_dll_dir: String,
}

impl Default for Dx12CreateConfig {
    fn default() -> Self {
        Self {
            hwnd: 0,
            notify_hwnd: 0,
            notify_msg_id: 0,
            width: 1280,
            height: 720,
            dpi_scale: 1.0,
            prefer_warp: false,
            enable_debug_layer: false,
            headless: false,
            hdr_swapchain: false,
            resource_root: String::new(),
            xess_dll_dir: String::new(),
            fsr_dll_dir: String::new(),
        }
    }
}

impl Dx12CreateConfig {
    /// Compute the `WubaijiCreateFlags` bitmask corresponding to the boolean options.
    #[must_use]
    pub const fn flags(&self) -> u32 {
        let mut flags = create_flags::WUBAIJI_CREATE_NONE;
        if self.prefer_warp {
            flags |= create_flags::WUBAIJI_CREATE_PREFER_WARP;
        }
        if self.enable_debug_layer {
            flags |= create_flags::WUBAIJI_CREATE_DEBUG_LAYER;
        }
        if self.headless {
            flags |= create_flags::WUBAIJI_CREATE_HEADLESS;
        }
        if self.hdr_swapchain {
            flags |= create_flags::WUBAIJI_CREATE_HDR_SWAPCHAIN;
        }
        flags
    }
}

/// Safe viewport input descriptor mirroring [`WubaijiViewportInput`].
#[derive(Debug, Clone, PartialEq)]
pub struct ViewportInputEvent<'a> {
    pub kind: u32,
    pub modifiers: u32,
    pub button_or_pressed: i32,
    pub buttons_or_repeat: u32,
    pub x: f32,
    pub y: f32,
    pub delta_x: f32,
    pub delta_y: f32,
    pub text_or_key: &'a str,
}

/// Safe offline render output returned by [`Dx12SessionBridge::render_offline_frame`].
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OfflineFrameOutput {
    pub width: u32,
    pub height: u32,
    pub stride_bytes: u32,
    pub pixel_format: u32,
    pub pixels: Vec<u8>,
    pub sha256: [u8; 32],
}

/// Return `true` if `bytes` begins with a FlatBuffers root offset followed by the `"WB3D"` identifier.
#[must_use]
pub fn has_wb3d_file_identifier(bytes: &[u8]) -> bool {
    bytes.len() >= 8 && bytes[4..8] == WUBAIJI_ENGINE3D_FILE_IDENTIFIER
}

struct SessionVTable {
    abi_version: FnDx12AbiVersion,
    create: FnDx12Create,
    destroy: FnDx12Destroy,
    configure_viewport: FnDx12ConfigureViewport,
    push_dmx_universes: FnDx12PushDmxUniverses,
    publish_programme_clock: FnDx12PublishProgrammeClock,
    push_spatial_poses: FnDx12PushSpatialPoses,
    push_input: FnDx12PushInput,
    submit_command_fb: FnDx12SubmitCommandFb,
    query_fb: FnDx12QueryFb,
    poll_events_fb: FnDx12PollEventsFb,
    render_offline_frame: FnDx12RenderOfflineFrame,
    last_error: FnDx12LastError,
    // Keep the loaded OS module alive for the entire lifetime of all raw function pointers above.
    _library: Library,
}

impl SessionVTable {
    fn load(dll_path: &Path) -> Result<Self, Dx12Error> {
        let library = open_library(dll_path)?;
        let abi_version = load_symbol::<FnDx12AbiVersion>(&library, b"wubaiji_dx12_abi_version\0")?;
        verify_abi_version(abi_version)?;

        let create = load_symbol::<FnDx12Create>(&library, b"wubaiji_dx12_create\0")?;
        let destroy = load_symbol::<FnDx12Destroy>(&library, b"wubaiji_dx12_destroy\0")?;
        let configure_viewport =
            load_symbol::<FnDx12ConfigureViewport>(&library, b"wubaiji_dx12_configure_viewport\0")?;
        let push_dmx_universes =
            load_symbol::<FnDx12PushDmxUniverses>(&library, b"wubaiji_dx12_push_dmx_universes\0")?;
        let publish_programme_clock = load_symbol::<FnDx12PublishProgrammeClock>(
            &library,
            b"wubaiji_dx12_publish_programme_clock\0",
        )?;
        let push_spatial_poses =
            load_symbol::<FnDx12PushSpatialPoses>(&library, b"wubaiji_dx12_push_spatial_poses\0")?;
        let push_input = load_symbol::<FnDx12PushInput>(&library, b"wubaiji_dx12_push_input\0")?;
        let submit_command_fb =
            load_symbol::<FnDx12SubmitCommandFb>(&library, b"wubaiji_dx12_submit_command_fb\0")?;
        let query_fb = load_symbol::<FnDx12QueryFb>(&library, b"wubaiji_dx12_query_fb\0")?;
        let poll_events_fb =
            load_symbol::<FnDx12PollEventsFb>(&library, b"wubaiji_dx12_poll_events_fb\0")?;
        let render_offline_frame = load_symbol::<FnDx12RenderOfflineFrame>(
            &library,
            b"wubaiji_dx12_render_offline_frame\0",
        )?;
        let last_error = load_symbol::<FnDx12LastError>(&library, b"wubaiji_dx12_last_error\0")?;

        Ok(Self {
            abi_version,
            create,
            destroy,
            configure_viewport,
            push_dmx_universes,
            publish_programme_clock,
            push_spatial_poses,
            push_input,
            submit_command_fb,
            query_fb,
            poll_events_fb,
            render_offline_frame,
            last_error,
            _library: library,
        })
    }

    fn read_last_error(&self, session: *mut WubaijiDx12Session) -> String {
        read_last_error_with(self.last_error, session)
    }

    fn check_status(
        &self,
        operation: &'static str,
        session: *mut WubaijiDx12Session,
        code: RawDx12Status,
    ) -> Result<(), Dx12Error> {
        if code == WubaijiDx12Status::Ok as RawDx12Status {
            return Ok(());
        }
        Err(Dx12Error::NativeStatus {
            operation,
            code,
            status: WubaijiDx12Status::from_raw(code),
            detail: self.read_last_error(session),
        })
    }
}

/// Safe RAII handle owning one dynamically loaded native DX12 engine session.
pub struct Dx12SessionBridge {
    session: Mutex<Option<NonNull<WubaijiDx12Session>>>,
    vtable: SessionVTable,
}

// SAFETY: All access to the underlying `WubaijiDx12Session*` pointer is serialized behind `Mutex`,
// and `SessionVTable` holds immutable function pointers backed by `Library` until `Drop`.
unsafe impl Send for Dx12SessionBridge {}
// SAFETY: Shared references exclusively enter through the internal `Mutex`.
unsafe impl Sync for Dx12SessionBridge {}

impl Dx12SessionBridge {
    /// Load `dll_path`, verify ABI version `== 3`, and create a native DX12 session.
    pub fn open(dll_path: impl AsRef<Path>, config: &Dx12CreateConfig) -> Result<Self, Dx12Error> {
        validate_viewport_args(config.width, config.height, config.dpi_scale, true)?;
        let vtable = SessionVTable::load(dll_path.as_ref())?;

        let resource_root = to_optional_cstring(&config.resource_root, "resource_root")?;
        let xess_dir = to_optional_cstring(&config.xess_dll_dir, "xess_dll_dir")?;
        let fsr_dir = to_optional_cstring(&config.fsr_dll_dir, "fsr_dll_dir")?;

        let params = WubaijiDx12CreateParams {
            struct_size: size_of::<WubaijiDx12CreateParams>() as u32,
            abi_version: WUBAIJI_DX12_ABI_VERSION,
            hwnd: config.hwnd,
            notify_hwnd: config.notify_hwnd,
            notify_msg_id: config.notify_msg_id,
            width: config.width,
            height: config.height,
            dpi_scale: config.dpi_scale,
            flags: config.flags(),
            reserved0: 0,
            resource_root_utf8: optional_cstr_ptr(resource_root.as_ref()),
            xess_dll_dir_utf8: optional_cstr_ptr(xess_dir.as_ref()),
            fsr_dll_dir_utf8: optional_cstr_ptr(fsr_dir.as_ref()),
        };

        let mut raw_session: *mut WubaijiDx12Session = ptr::null_mut();
        let mut error_buf = [0u8; CREATE_ERROR_BUF_LEN];
        // SAFETY: `params` pointers outlive this synchronous call; `raw_session` and `error_buf`
        // are valid writable destinations.
        let code = unsafe {
            (vtable.create)(
                &params,
                &mut raw_session,
                error_buf.as_mut_ptr().cast::<c_char>(),
                error_buf.len(),
            )
        };
        if code != WubaijiDx12Status::Ok as RawDx12Status {
            let detail = decode_c_buf(&error_buf);
            return Err(Dx12Error::NativeStatus {
                operation: "wubaiji_dx12_create",
                code,
                status: WubaijiDx12Status::from_raw(code),
                detail,
            });
        }
        let session = NonNull::new(raw_session).ok_or(Dx12Error::NullSessionReturned)?;
        Ok(Self {
            session: Mutex::new(Some(session)),
            vtable,
        })
    }

    /// Query the ABI major version reported by the loaded DLL (guaranteed `== 3`).
    #[must_use]
    pub fn abi_version(&self) -> u32 {
        // SAFETY: Pure version accessor verified during `SessionVTable::load`.
        unsafe { (self.vtable.abi_version)() }
    }

    /// Return `true` while the native session handle has not yet been closed.
    #[must_use]
    pub fn is_open(&self) -> bool {
        self.lock_session().is_some()
    }

    /// Update physical viewport dimensions, DPI scale factor, and visibility.
    pub fn configure_viewport(
        &self,
        physical_width: u32,
        physical_height: u32,
        dpi_scale: f32,
        visible: bool,
    ) -> Result<(), Dx12Error> {
        validate_viewport_args(physical_width, physical_height, dpi_scale, true)?;
        let guard = self.lock_session();
        let ptr = require_session(&guard)?;
        // SAFETY: `ptr` is live while `guard` is held.
        let code = unsafe {
            (self.vtable.configure_viewport)(
                ptr,
                physical_width,
                physical_height,
                dpi_scale,
                u32::from(visible),
            )
        };
        self.vtable
            .check_status("wubaiji_dx12_configure_viewport", ptr, code)
    }

    /// Zero-copy push of a contiguous slice of 528-byte [`WubaijiDmxUniverseFrame`] entries.
    pub fn push_dmx_universes(
        &self,
        scene_token: &str,
        meta: &WubaijiDmxFrameMeta,
        universes: &[WubaijiDmxUniverseFrame],
    ) -> Result<(), Dx12Error> {
        if !meta.seconds.is_finite() || !meta.authored_seconds.is_finite() {
            return Err(Dx12Error::InvalidArgument(
                "DMX frame metadata timestamps must be finite".to_owned(),
            ));
        }
        let count = u32::try_from(universes.len()).map_err(|_| {
            Dx12Error::InvalidArgument(format!("universe batch too large: {}", universes.len()))
        })?;
        let token = to_cstring(scene_token, "scene_token")?;
        let clean_meta = WubaijiDmxFrameMeta {
            reserved0: 0,
            ..*meta
        };
        let uni_ptr = if universes.is_empty() {
            ptr::null()
        } else {
            universes.as_ptr()
        };
        let guard = self.lock_session();
        let ptr = require_session(&guard)?;
        // SAFETY: Borrowed slice and CString stay valid for the full synchronous FFI call.
        let code = unsafe {
            (self.vtable.push_dmx_universes)(ptr, token.as_ptr(), &clean_meta, uni_ptr, count)
        };
        self.vtable
            .check_status("wubaiji_dx12_push_dmx_universes", ptr, code)
    }

    /// Zero-alloc programme clock update for non-DMX visual media tracks.
    pub fn publish_programme_clock(
        &self,
        scene_token: &str,
        programme_id: &str,
        revision: u64,
        position_us: i64,
        playing: bool,
    ) -> Result<(), Dx12Error> {
        let token = to_cstring(scene_token, "scene_token")?;
        let prog_id = to_cstring(programme_id, "programme_id")?;
        let guard = self.lock_session();
        let ptr = require_session(&guard)?;
        // SAFETY: `token` and `prog_id` remain alive for the full synchronous FFI call.
        let code = unsafe {
            (self.vtable.publish_programme_clock)(
                ptr,
                token.as_ptr(),
                prog_id.as_ptr(),
                revision,
                position_us,
                u32::from(playing),
            )
        };
        self.vtable
            .check_status("wubaiji_dx12_publish_programme_clock", ptr, code)
    }

    /// Zero-copy 120 Hz spatial pose override push. Pass an empty slice to clear overrides.
    pub fn push_spatial_poses(&self, poses: &[WubaijiSpatialPose]) -> Result<(), Dx12Error> {
        for (idx, pose) in poses.iter().enumerate() {
            if !pose.x.is_finite()
                || !pose.y.is_finite()
                || !pose.z.is_finite()
                || !pose.yaw_rad.is_finite()
            {
                return Err(Dx12Error::InvalidArgument(format!(
                    "spatial pose at index {idx} contains non-finite float"
                )));
            }
        }
        let count = u32::try_from(poses.len()).map_err(|_| {
            Dx12Error::InvalidArgument(format!("spatial pose batch too large: {}", poses.len()))
        })?;
        let poses_ptr = if poses.is_empty() {
            ptr::null()
        } else {
            poses.as_ptr()
        };
        let guard = self.lock_session();
        let ptr = require_session(&guard)?;
        // SAFETY: `poses_ptr` is null when `count == 0`, otherwise points to `count` valid structs.
        let code = unsafe { (self.vtable.push_spatial_poses)(ptr, poses_ptr, count) };
        self.vtable
            .check_status("wubaiji_dx12_push_spatial_poses", ptr, code)
    }

    /// Forward a native pointer, wheel, keyboard, drop, or focus input event.
    pub fn push_input(&self, event: &ViewportInputEvent<'_>) -> Result<(), Dx12Error> {
        if WubaijiInputKind::from_raw(event.kind).is_none() {
            return Err(Dx12Error::InvalidArgument(format!(
                "invalid viewport input kind: {} (expected 0..=7)",
                event.kind
            )));
        }
        if !event.x.is_finite()
            || !event.y.is_finite()
            || !event.delta_x.is_finite()
            || !event.delta_y.is_finite()
        {
            return Err(Dx12Error::InvalidArgument(
                "viewport input coordinates/deltas must be finite".to_owned(),
            ));
        }
        let text = to_optional_cstring(event.text_or_key, "text_or_key")?;
        let raw = WubaijiViewportInput {
            kind: event.kind,
            modifiers: event.modifiers,
            button_or_pressed: event.button_or_pressed,
            buttons_or_repeat: event.buttons_or_repeat,
            x: event.x,
            y: event.y,
            delta_x: event.delta_x,
            delta_y: event.delta_y,
            text_or_key_utf8: optional_cstr_ptr(text.as_ref()),
        };
        let guard = self.lock_session();
        let ptr = require_session(&guard)?;
        // SAFETY: `raw` and optional `text` buffer stay live across the call.
        let code = unsafe { (self.vtable.push_input)(ptr, &raw) };
        self.vtable
            .check_status("wubaiji_dx12_push_input", ptr, code)
    }

    /// Submit an asynchronous FlatBuffers `WireEnvelope` (`EngineCommand`) payload.
    pub fn submit_command_fb(&self, fb_bytes: &[u8]) -> Result<(), Dx12Error> {
        if fb_bytes.is_empty() {
            return Err(Dx12Error::InvalidArgument(
                "FlatBuffer command payload must not be empty".to_owned(),
            ));
        }
        let guard = self.lock_session();
        let ptr = require_session(&guard)?;
        // SAFETY: `fb_bytes` is non-empty and valid for `fb_bytes.len()` bytes.
        let code =
            unsafe { (self.vtable.submit_command_fb)(ptr, fb_bytes.as_ptr(), fb_bytes.len()) };
        self.vtable
            .check_status("wubaiji_dx12_submit_command_fb", ptr, code)
    }

    /// Execute a synchronous FlatBuffers `WireEnvelope` (`EngineQuery`) request and return reply bytes.
    pub fn query_fb(&self, req_fb_bytes: &[u8]) -> Result<Vec<u8>, Dx12Error> {
        let guard = self.lock_session();
        let ptr = require_session(&guard)?;
        run_query_fb(
            self.vtable.query_fb,
            self.vtable.last_error,
            ptr,
            req_fb_bytes,
        )
    }

    /// Drain queued asynchronous outgoing engine events (`EventBatch`), returning `None` if empty.
    pub fn poll_events_fb(&self) -> Result<Option<Vec<u8>>, Dx12Error> {
        let guard = self.lock_session();
        let ptr = require_session(&guard)?;
        let bytes = read_growing_buffer("wubaiji_dx12_poll_events_fb", |buf_ptr, cap, written| {
            // SAFETY: Caller guarantees `buf_ptr` holds `cap` writable bytes and `written` is valid.
            let code = unsafe { (self.vtable.poll_events_fb)(ptr, buf_ptr, cap, written) };
            (code, || self.vtable.read_last_error(ptr))
        })?;
        if bytes.is_empty() {
            Ok(None)
        } else {
            Ok(Some(bytes))
        }
    }

    /// Render a deterministic offline frame and optionally read back pixel bytes and SHA-256 digest.
    pub fn render_offline_frame(
        &self,
        desc: &WubaijiOfflineFrameDesc,
        universes: &[WubaijiDmxUniverseFrame],
    ) -> Result<OfflineFrameOutput, Dx12Error> {
        if desc.width == 0 || desc.height == 0 {
            return Err(Dx12Error::InvalidArgument(format!(
                "offline render dimensions must be non-zero, got {}x{}",
                desc.width, desc.height
            )));
        }
        let pixel_format = WubaijiPixelFormat::from_raw(desc.pixel_format).ok_or_else(|| {
            Dx12Error::InvalidArgument(format!(
                "invalid offline pixel format: {} (expected 0..=2)",
                desc.pixel_format
            ))
        })?;
        if !desc.show_seconds.is_finite()
            || !desc.authored_seconds.is_finite()
            || !desc.hdr_white_nits.is_finite()
            || !desc.hdr_peak_nits.is_finite()
            || desc.hdr_white_nits <= 0.0
            || desc.hdr_peak_nits <= 0.0
        {
            return Err(Dx12Error::InvalidArgument(
                "offline render clocks must be finite and HDR nit levels must be positive"
                    .to_owned(),
            ));
        }
        let count = u32::try_from(universes.len()).map_err(|_| {
            Dx12Error::InvalidArgument(format!("universe batch too large: {}", universes.len()))
        })?;
        let clean_desc = WubaijiOfflineFrameDesc {
            struct_size: size_of::<WubaijiOfflineFrameDesc>() as u32,
            reserved0: 0,
            ..*desc
        };
        let uni_ptr = if universes.is_empty() {
            ptr::null()
        } else {
            universes.as_ptr()
        };
        let sync_only = (clean_desc.flags & offline_flags::WUBAIJI_OFFLINE_SYNC_RENDER_ONLY) != 0;

        let guard = self.lock_session();
        let ptr = require_session(&guard)?;

        if sync_only {
            let mut result = WubaijiOfflineFrameResult::default();
            // SAFETY: `sync_only` requests no readback (`out_pixels = null`, `cap = 0`).
            let code = unsafe {
                (self.vtable.render_offline_frame)(
                    ptr,
                    &clean_desc,
                    uni_ptr,
                    count,
                    ptr::null_mut(),
                    0,
                    &mut result,
                )
            };
            self.vtable
                .check_status("wubaiji_dx12_render_offline_frame", ptr, code)?;
            return Ok(OfflineFrameOutput {
                width: result.width,
                height: result.height,
                stride_bytes: result.stride_bytes,
                pixel_format: result.pixel_format,
                pixels: Vec::new(),
                sha256: result.sha256,
            });
        }

        let estimated = (clean_desc.width as usize)
            .checked_mul(clean_desc.height as usize)
            .and_then(|px| px.checked_mul(pixel_format.bytes_per_pixel()))
            .ok_or(Dx12Error::ResponseTooLarge {
                operation: "wubaiji_dx12_render_offline_frame",
                bytes: usize::MAX,
                limit: MAX_OFFLINE_FRAME_BYTES,
            })?;
        if estimated > MAX_OFFLINE_FRAME_BYTES {
            return Err(Dx12Error::ResponseTooLarge {
                operation: "wubaiji_dx12_render_offline_frame",
                bytes: estimated,
                limit: MAX_OFFLINE_FRAME_BYTES,
            });
        }

        let mut pixels = vec![0u8; estimated];
        for _ in 0..MAX_RESIZE_ATTEMPTS {
            let mut result = WubaijiOfflineFrameResult::default();
            // SAFETY: `pixels` buffer is uniquely owned with capacity `pixels.len()`.
            let code = unsafe {
                (self.vtable.render_offline_frame)(
                    ptr,
                    &clean_desc,
                    uni_ptr,
                    count,
                    pixels.as_mut_ptr(),
                    pixels.len(),
                    &mut result,
                )
            };
            if code == WubaijiDx12Status::Ok as RawDx12Status {
                let written =
                    usize::try_from(result.byte_size).map_err(|_| Dx12Error::ResponseTooLarge {
                        operation: "wubaiji_dx12_render_offline_frame",
                        bytes: usize::MAX,
                        limit: pixels.len(),
                    })?;
                if written > pixels.len() {
                    return Err(Dx12Error::NativeStatus {
                        operation: "wubaiji_dx12_render_offline_frame",
                        code,
                        status: Some(WubaijiDx12Status::ErrBufferTooSmall),
                        detail: format!(
                            "native byte_size ({written}) exceeded provided buffer ({})",
                            pixels.len()
                        ),
                    });
                }
                pixels.truncate(written);
                return Ok(OfflineFrameOutput {
                    width: result.width,
                    height: result.height,
                    stride_bytes: result.stride_bytes,
                    pixel_format: result.pixel_format,
                    pixels,
                    sha256: result.sha256,
                });
            }
            if code == WubaijiDx12Status::ErrBufferTooSmall as RawDx12Status {
                let needed =
                    usize::try_from(result.byte_size).map_err(|_| Dx12Error::ResponseTooLarge {
                        operation: "wubaiji_dx12_render_offline_frame",
                        bytes: usize::MAX,
                        limit: MAX_OFFLINE_FRAME_BYTES,
                    })?;
                if needed == 0 || needed > MAX_OFFLINE_FRAME_BYTES {
                    return Err(Dx12Error::ResponseTooLarge {
                        operation: "wubaiji_dx12_render_offline_frame",
                        bytes: needed,
                        limit: MAX_OFFLINE_FRAME_BYTES,
                    });
                }
                pixels.resize(needed, 0);
                continue;
            }
            return Err(Dx12Error::NativeStatus {
                operation: "wubaiji_dx12_render_offline_frame",
                code,
                status: WubaijiDx12Status::from_raw(code),
                detail: self.vtable.read_last_error(ptr),
            });
        }
        Err(Dx12Error::BufferRetryExhausted {
            operation: "wubaiji_dx12_render_offline_frame",
        })
    }

    /// Explicitly destroy the underlying native DX12 session handle. Safe to call multiple times.
    pub fn close(&self) {
        let mut guard = self.lock_session();
        if let Some(handle) = guard.take() {
            // SAFETY: `handle` is uniquely owned and `take()` ensures `destroy` executes once
            // while `self.vtable._library` is still loaded.
            unsafe {
                (self.vtable.destroy)(handle.as_ptr());
            }
        }
    }

    fn lock_session(&self) -> MutexGuard<'_, Option<NonNull<WubaijiDx12Session>>> {
        self.session
            .lock()
            .unwrap_or_else(std::sync::PoisonError::into_inner)
    }
}

impl Drop for Dx12SessionBridge {
    fn drop(&mut self) {
        self.close();
    }
}

/// Inspect `wubaiji_dx12_abi_version()` on a native engine DLL without instantiating a session.
pub fn probe_dx12_abi_version(dll_path: impl AsRef<Path>) -> Result<u32, Dx12Error> {
    let library = open_library(dll_path.as_ref())?;
    let abi_version = load_symbol::<FnDx12AbiVersion>(&library, b"wubaiji_dx12_abi_version\0")?;
    // SAFETY: Export follows the zero-argument ABI version contract.
    Ok(unsafe { abi_version() })
}

/// Execute `wubaiji_dx12_query_fb(NULL, ...)` for stateless pure-CPU defaults, admission,
/// or device-library catalog queries after verifying ABI version `== 3`.
pub fn query_dx12_stateless_fb(
    dll_path: impl AsRef<Path>,
    req_fb_bytes: &[u8],
) -> Result<Vec<u8>, Dx12Error> {
    let library = open_library(dll_path.as_ref())?;
    let abi_version = load_symbol::<FnDx12AbiVersion>(&library, b"wubaiji_dx12_abi_version\0")?;
    verify_abi_version(abi_version)?;
    let query_fb = load_symbol::<FnDx12QueryFb>(&library, b"wubaiji_dx12_query_fb\0")?;
    let last_error = load_symbol::<FnDx12LastError>(&library, b"wubaiji_dx12_last_error\0")?;
    run_query_fb(query_fb, last_error, ptr::null_mut(), req_fb_bytes)
}

fn open_library(dll_path: &Path) -> Result<Library, Dx12Error> {
    if dll_path.as_os_str().is_empty() {
        return Err(Dx12Error::InvalidArgument(
            "DLL path must not be empty".to_owned(),
        ));
    }
    // SAFETY: Caller requests opening the native engine shared library via the OS dynamic loader.
    unsafe { Library::new(dll_path) }.map_err(|err| Dx12Error::LoadLibrary {
        path: dll_path.display().to_string(),
        detail: err.to_string(),
    })
}

fn load_symbol<T: Copy>(library: &Library, name_with_nul: &'static [u8]) -> Result<T, Dx12Error> {
    let display_name = CStr::from_bytes_with_nul(name_with_nul)
        .ok()
        .and_then(|c| c.to_str().ok())
        .unwrap_or("<invalid>");
    // SAFETY: Caller supplies the exact `extern "C"` function pointer type matching `wubaiji_abi.h`,
    // and keeps `library` alive strictly longer than the copied pointer.
    unsafe { library.get::<T>(name_with_nul) }
        .map(|sym| *sym)
        .map_err(|err| Dx12Error::MissingSymbol {
            symbol: display_name,
            detail: err.to_string(),
        })
}

fn verify_abi_version(abi_version: FnDx12AbiVersion) -> Result<(), Dx12Error> {
    // SAFETY: Pure ABI handshake export returning a `uint32_t`.
    let actual = unsafe { abi_version() };
    if actual != WUBAIJI_DX12_ABI_VERSION {
        return Err(Dx12Error::AbiMismatch {
            expected: WUBAIJI_DX12_ABI_VERSION,
            actual,
        });
    }
    Ok(())
}

fn run_query_fb(
    query_fb: FnDx12QueryFb,
    last_error: FnDx12LastError,
    session: *mut WubaijiDx12Session,
    req_fb_bytes: &[u8],
) -> Result<Vec<u8>, Dx12Error> {
    if req_fb_bytes.is_empty() {
        return Err(Dx12Error::InvalidArgument(
            "FlatBuffer query payload must not be empty".to_owned(),
        ));
    }
    read_growing_buffer("wubaiji_dx12_query_fb", |buf_ptr, cap, written| {
        // SAFETY: `req_fb_bytes` is non-empty and live; `buf_ptr` holds `cap` writable bytes.
        let code = unsafe {
            query_fb(
                session,
                req_fb_bytes.as_ptr(),
                req_fb_bytes.len(),
                buf_ptr,
                cap,
                written,
            )
        };
        (code, || read_last_error_with(last_error, session))
    })
}

fn read_growing_buffer<F, E>(operation: &'static str, mut call: F) -> Result<Vec<u8>, Dx12Error>
where
    F: FnMut(*mut u8, usize, *mut usize) -> (RawDx12Status, E),
    E: FnOnce() -> String,
{
    let mut buf = vec![0u8; INITIAL_FB_BUF_CAP];
    for _ in 0..MAX_RESIZE_ATTEMPTS {
        let mut written: usize = 0;
        let (code, get_err) = call(buf.as_mut_ptr(), buf.len(), &mut written);
        if code == WubaijiDx12Status::Ok as RawDx12Status {
            if written > buf.len() {
                return Err(Dx12Error::NativeStatus {
                    operation,
                    code,
                    status: Some(WubaijiDx12Status::ErrBufferTooSmall),
                    detail: format!(
                        "native written size ({written}) exceeded provided buffer ({})",
                        buf.len()
                    ),
                });
            }
            buf.truncate(written);
            return Ok(buf);
        }
        if code == WubaijiDx12Status::ErrBufferTooSmall as RawDx12Status {
            if written == 0 || written > MAX_FB_REPLY_BYTES {
                return Err(Dx12Error::ResponseTooLarge {
                    operation,
                    bytes: written,
                    limit: MAX_FB_REPLY_BYTES,
                });
            }
            buf.resize(written, 0);
            continue;
        }
        return Err(Dx12Error::NativeStatus {
            operation,
            code,
            status: WubaijiDx12Status::from_raw(code),
            detail: get_err(),
        });
    }
    Err(Dx12Error::BufferRetryExhausted { operation })
}

fn read_last_error_with(last_error: FnDx12LastError, session: *mut WubaijiDx12Session) -> String {
    let mut buf = [0u8; LAST_ERROR_BUF_LEN];
    // SAFETY: `buf` is a valid writable scratch array; `session` may be null for stateless calls.
    let len = unsafe { last_error(session, buf.as_mut_ptr().cast::<c_char>(), buf.len()) };
    if len == 0 {
        return decode_c_buf(&buf);
    }
    let clamped = len.min(buf.len() - 1);
    String::from_utf8_lossy(&buf[..clamped]).into_owned()
}

fn decode_c_buf(buf: &[u8]) -> String {
    let end = buf.iter().position(|&b| b == 0).unwrap_or(buf.len());
    String::from_utf8_lossy(&buf[..end]).into_owned()
}

fn require_session(
    guard: &Option<NonNull<WubaijiDx12Session>>,
) -> Result<*mut WubaijiDx12Session, Dx12Error> {
    guard.map(NonNull::as_ptr).ok_or(Dx12Error::SessionClosed)
}

fn to_cstring(value: &str, field: &'static str) -> Result<CString, Dx12Error> {
    CString::new(value).map_err(|_| Dx12Error::InteriorNul { field })
}

fn to_optional_cstring(value: &str, field: &'static str) -> Result<Option<CString>, Dx12Error> {
    if value.is_empty() {
        Ok(None)
    } else {
        to_cstring(value, field).map(Some)
    }
}

fn optional_cstr_ptr(value: Option<&CString>) -> *const c_char {
    value.map_or(ptr::null(), |c| c.as_ptr())
}

fn validate_viewport_args(
    width: u32,
    height: u32,
    dpi_scale: f32,
    allow_zero_size: bool,
) -> Result<(), Dx12Error> {
    if !allow_zero_size && (width == 0 || height == 0) {
        return Err(Dx12Error::InvalidArgument(format!(
            "viewport dimensions must be non-zero, got {width}x{height}"
        )));
    }
    if !dpi_scale.is_finite() || dpi_scale <= 0.0 {
        return Err(Dx12Error::InvalidArgument(format!(
            "dpi_scale must be finite and positive, got {dpi_scale}"
        )));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn validate_viewport_allows_minimized_zero_size_and_rejects_bad_dpi() {
        assert!(validate_viewport_args(0, 0, 1.0, true).is_ok());
        assert!(validate_viewport_args(1280, 0, 1.5, true).is_ok());
        assert!(validate_viewport_args(0, 720, 2.0, true).is_ok());
        assert!(matches!(
            validate_viewport_args(0, 0, 0.0, true),
            Err(Dx12Error::InvalidArgument(_))
        ));
        assert!(matches!(
            validate_viewport_args(0, 0, f32::NAN, true),
            Err(Dx12Error::InvalidArgument(_))
        ));
    }
}
