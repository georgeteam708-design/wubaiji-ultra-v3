//! Exact `#[repr(C)]` bindings and compile-time layout assertions mirroring
//! `native/include/wubaiji_abi.h` (ABI v3).

use core::ffi::{c_char, c_int};
use core::marker::{PhantomData, PhantomPinned};
use core::mem::{align_of, offset_of, size_of};

/// Semantic ABI major version checked at dynamic DLL load time (`WUBAIJI_DX12_ABI_VERSION`).
pub const WUBAIJI_DX12_ABI_VERSION: u32 = 3;

/// Default Win32 `WM_APP` wakeup message posted when outgoing events are queued.
pub const WUBAIJI_WM_DX12_EVENT: u32 = 0x8000 + 0x3D12;

/// Fixed DMX512 universe slot count (`WUBAIJI_DMX_UNIVERSE_SLOTS`).
pub const WUBAIJI_DMX_UNIVERSE_SLOTS: usize = 512;

/// FlatBuffers `file_identifier` declared in `native/schemas/engine3d.fbs`.
pub const WUBAIJI_ENGINE3D_FILE_IDENTIFIER: [u8; 4] = *b"WB3D";

/// Opaque handle to a native DX12 engine session (`struct WubaijiDx12Session`).
#[repr(C)]
pub struct WubaijiDx12Session {
    _private: [u8; 0],
    _marker: PhantomData<(*mut u8, PhantomPinned)>,
}

/// Raw C enum status integer returned across the ABI boundary.
///
/// Using `c_int` at the `extern "C"` boundary ensures an untrusted or mismatched DLL
/// returning an unknown status discriminant never triggers Rust enum validity UB.
pub type RawDx12Status = c_int;

/// Status codes mirroring `enum WubaijiDx12Status`.
#[repr(i32)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum WubaijiDx12Status {
    Ok = 0,
    ErrInvalidArg = 1,
    ErrAbiMismatch = 2,
    ErrDevice = 3,
    ErrShader = 4,
    ErrState = 5,
    ErrBufferTooSmall = 6,
    ErrControlBusy = 7,
    ErrInvalidFlatbuffer = 8,
    ErrNotSupported = 9,
    ErrInternal = 10,
}

impl WubaijiDx12Status {
    /// Convert a raw C status code to a known [`WubaijiDx12Status`], returning `None` if unknown.
    #[must_use]
    pub const fn from_raw(raw: RawDx12Status) -> Option<Self> {
        match raw {
            0 => Some(Self::Ok),
            1 => Some(Self::ErrInvalidArg),
            2 => Some(Self::ErrAbiMismatch),
            3 => Some(Self::ErrDevice),
            4 => Some(Self::ErrShader),
            5 => Some(Self::ErrState),
            6 => Some(Self::ErrBufferTooSmall),
            7 => Some(Self::ErrControlBusy),
            8 => Some(Self::ErrInvalidFlatbuffer),
            9 => Some(Self::ErrNotSupported),
            10 => Some(Self::ErrInternal),
            _ => None,
        }
    }
}

/// Session creation flag bits mirroring `enum WubaijiCreateFlags`.
pub mod create_flags {
    pub const WUBAIJI_CREATE_NONE: u32 = 0;
    pub const WUBAIJI_CREATE_PREFER_WARP: u32 = 1 << 0;
    pub const WUBAIJI_CREATE_DEBUG_LAYER: u32 = 1 << 1;
    pub const WUBAIJI_CREATE_HEADLESS: u32 = 1 << 2;
    pub const WUBAIJI_CREATE_HDR_SWAPCHAIN: u32 = 1 << 3;
}

/// DMX frame flag bits mirroring `enum WubaijiDmxFrameFlags`.
pub mod dmx_flags {
    pub const WUBAIJI_DMX_FLAG_NONE: u32 = 0;
    pub const WUBAIJI_DMX_FLAG_PLAYING: u32 = 1 << 0;
    pub const WUBAIJI_DMX_FLAG_HAS_AUTHORED_SECONDS: u32 = 1 << 1;
    pub const WUBAIJI_DMX_FLAG_IS_CUT: u32 = 1 << 2;
    pub const WUBAIJI_DMX_FLAG_HOLD_WATERMARK: u32 = 1 << 3;
}

/// Unified viewport input kinds mirroring `enum WubaijiInputKind`.
#[repr(u32)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum WubaijiInputKind {
    PointerMove = 0,
    PointerDown = 1,
    PointerUp = 2,
    PointerCancel = 3,
    Wheel = 4,
    Key = 5,
    Drop = 6,
    Focus = 7,
}

impl WubaijiInputKind {
    /// Validate a raw numeric input kind discriminant (`0..=7`).
    #[must_use]
    pub const fn from_raw(raw: u32) -> Option<Self> {
        match raw {
            0 => Some(Self::PointerMove),
            1 => Some(Self::PointerDown),
            2 => Some(Self::PointerUp),
            3 => Some(Self::PointerCancel),
            4 => Some(Self::Wheel),
            5 => Some(Self::Key),
            6 => Some(Self::Drop),
            7 => Some(Self::Focus),
            _ => None,
        }
    }
}

/// Offline readback pixel formats mirroring `enum WubaijiPixelFormat`.
#[repr(u32)]
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum WubaijiPixelFormat {
    /// 4 bytes/pixel sRGB Rec.709.
    Rgba8Unorm = 0,
    /// 8 bytes/pixel linear scRGB HDR.
    Rgba16Float = 1,
    /// 4 bytes/pixel packed HDR10 ST.2084 PQ.
    Rgb10A2Pq = 2,
}

impl WubaijiPixelFormat {
    /// Validate a raw numeric pixel format discriminant (`0..=2`).
    #[must_use]
    pub const fn from_raw(raw: u32) -> Option<Self> {
        match raw {
            0 => Some(Self::Rgba8Unorm),
            1 => Some(Self::Rgba16Float),
            2 => Some(Self::Rgb10A2Pq),
            _ => None,
        }
    }

    /// Bytes per pixel for tightly packed rows of this pixel format.
    #[must_use]
    pub const fn bytes_per_pixel(self) -> usize {
        match self {
            Self::Rgba8Unorm | Self::Rgb10A2Pq => 4,
            Self::Rgba16Float => 8,
        }
    }
}

/// Deterministic offline render flags mirroring `enum WubaijiOfflineFlags`.
pub mod offline_flags {
    pub const WUBAIJI_OFFLINE_NONE: u32 = 0;
    pub const WUBAIJI_OFFLINE_ADVANCE_HISTORY: u32 = 1 << 0;
    pub const WUBAIJI_OFFLINE_PACK_HDR: u32 = 1 << 1;
    pub const WUBAIJI_OFFLINE_FREEZE_XESS_FG: u32 = 1 << 2;
    pub const WUBAIJI_OFFLINE_RETURN_GENERATED: u32 = 1 << 3;
    pub const WUBAIJI_OFFLINE_SYNC_RENDER_ONLY: u32 = 1 << 4;
}

/// Session creation parameters (`72` bytes on 64-bit targets).
#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct WubaijiDx12CreateParams {
    pub struct_size: u32,
    pub abi_version: u32,
    pub hwnd: u64,
    pub notify_hwnd: u64,
    pub notify_msg_id: u32,
    pub width: u32,
    pub height: u32,
    pub dpi_scale: f32,
    pub flags: u32,
    pub reserved0: u32,
    pub resource_root_utf8: *const c_char,
    pub xess_dll_dir_utf8: *const c_char,
    pub fsr_dll_dir_utf8: *const c_char,
}

/// Per-frame DMX delivery metadata (`64` bytes).
#[repr(C)]
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct WubaijiDmxFrameMeta {
    pub tick: i64,
    pub sequence: i64,
    pub generation: u64,
    pub document_revision: u64,
    pub epoch: u64,
    pub seconds: f64,
    pub authored_seconds: f64,
    pub flags: u32,
    pub reserved0: u32,
}

/// Single 512-channel DMX universe frame (`528` bytes, 8-byte aligned).
#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct WubaijiDmxUniverseFrame {
    pub universe_id: u32,
    pub reserved0: u32,
    pub revision: u64,
    pub channels: [u8; WUBAIJI_DMX_UNIVERSE_SLOTS],
}

impl WubaijiDmxUniverseFrame {
    /// Construct a frame with explicit `reserved0 = 0`.
    #[must_use]
    pub const fn new(
        universe_id: u32,
        revision: u64,
        channels: [u8; WUBAIJI_DMX_UNIVERSE_SLOTS],
    ) -> Self {
        Self {
            universe_id,
            reserved0: 0,
            revision,
            channels,
        }
    }
}

impl Default for WubaijiDmxUniverseFrame {
    fn default() -> Self {
        Self::new(0, 0, [0u8; WUBAIJI_DMX_UNIVERSE_SLOTS])
    }
}

/// Zero-copy 120 Hz spatial pose override entry (`20` bytes).
#[repr(C)]
#[derive(Debug, Clone, Copy, Default, PartialEq)]
pub struct WubaijiSpatialPose {
    pub fixture_index: u32,
    pub x: f32,
    pub y: f32,
    pub z: f32,
    pub yaw_rad: f32,
}

/// Unified viewport input event (`40` bytes on 64-bit targets).
#[repr(C)]
#[derive(Debug, Clone, Copy)]
pub struct WubaijiViewportInput {
    pub kind: u32,
    pub modifiers: u32,
    pub button_or_pressed: i32,
    pub buttons_or_repeat: u32,
    pub x: f32,
    pub y: f32,
    pub delta_x: f32,
    pub delta_y: f32,
    pub text_or_key_utf8: *const c_char,
}

/// Deterministic offline video frame render request (`56` bytes).
#[repr(C)]
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct WubaijiOfflineFrameDesc {
    pub struct_size: u32,
    pub width: u32,
    pub height: u32,
    pub pixel_format: u32,
    pub flags: u32,
    pub reserved0: u32,
    pub frame_index: i64,
    pub show_seconds: f64,
    pub authored_seconds: f64,
    pub hdr_white_nits: f32,
    pub hdr_peak_nits: f32,
}

impl Default for WubaijiOfflineFrameDesc {
    fn default() -> Self {
        Self {
            struct_size: size_of::<Self>() as u32,
            width: 1920,
            height: 1080,
            pixel_format: WubaijiPixelFormat::Rgba8Unorm as u32,
            flags: offline_flags::WUBAIJI_OFFLINE_NONE,
            reserved0: 0,
            frame_index: 0,
            show_seconds: 0.0,
            authored_seconds: 0.0,
            hdr_white_nits: 203.0,
            hdr_peak_nits: 1000.0,
        }
    }
}

/// Deterministic offline frame output metadata (`56` bytes).
#[repr(C)]
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct WubaijiOfflineFrameResult {
    pub width: u32,
    pub height: u32,
    pub stride_bytes: u32,
    pub pixel_format: u32,
    pub byte_size: u64,
    pub sha256: [u8; 32],
}

// =========================================================================
// Core Engine Lifecycle & Hot-Path C Function Pointer Signatures (13)
// =========================================================================

pub type FnDx12AbiVersion = unsafe extern "C" fn() -> u32;

pub type FnDx12Create = unsafe extern "C" fn(
    params: *const WubaijiDx12CreateParams,
    out_session: *mut *mut WubaijiDx12Session,
    error_buf: *mut c_char,
    error_buf_size: usize,
) -> RawDx12Status;

pub type FnDx12Destroy = unsafe extern "C" fn(session: *mut WubaijiDx12Session);

pub type FnDx12ConfigureViewport = unsafe extern "C" fn(
    session: *mut WubaijiDx12Session,
    physical_width: u32,
    physical_height: u32,
    dpi_scale: f32,
    visible: u32,
) -> RawDx12Status;

pub type FnDx12PushDmxUniverses = unsafe extern "C" fn(
    session: *mut WubaijiDx12Session,
    scene_token_utf8: *const c_char,
    meta: *const WubaijiDmxFrameMeta,
    universes: *const WubaijiDmxUniverseFrame,
    universe_count: u32,
) -> RawDx12Status;

pub type FnDx12PublishProgrammeClock = unsafe extern "C" fn(
    session: *mut WubaijiDx12Session,
    scene_token_utf8: *const c_char,
    programme_id_utf8: *const c_char,
    revision: u64,
    position_us: i64,
    playing: u32,
) -> RawDx12Status;

pub type FnDx12PushSpatialPoses = unsafe extern "C" fn(
    session: *mut WubaijiDx12Session,
    poses: *const WubaijiSpatialPose,
    count: u32,
) -> RawDx12Status;

pub type FnDx12PushInput = unsafe extern "C" fn(
    session: *mut WubaijiDx12Session,
    input: *const WubaijiViewportInput,
) -> RawDx12Status;

pub type FnDx12SubmitCommandFb = unsafe extern "C" fn(
    session: *mut WubaijiDx12Session,
    fb_bytes: *const u8,
    fb_len: usize,
) -> RawDx12Status;

pub type FnDx12QueryFb = unsafe extern "C" fn(
    session: *mut WubaijiDx12Session,
    req_fb_bytes: *const u8,
    req_fb_len: usize,
    out_fb_buf: *mut u8,
    out_fb_cap: usize,
    out_fb_written: *mut usize,
) -> RawDx12Status;

pub type FnDx12PollEventsFb = unsafe extern "C" fn(
    session: *mut WubaijiDx12Session,
    out_fb_buf: *mut u8,
    out_fb_cap: usize,
    out_fb_written: *mut usize,
) -> RawDx12Status;

pub type FnDx12RenderOfflineFrame = unsafe extern "C" fn(
    session: *mut WubaijiDx12Session,
    desc: *const WubaijiOfflineFrameDesc,
    universes: *const WubaijiDmxUniverseFrame,
    universe_count: u32,
    out_pixels: *mut u8,
    out_pixels_cap: usize,
    out_result: *mut WubaijiOfflineFrameResult,
) -> RawDx12Status;

pub type FnDx12LastError = unsafe extern "C" fn(
    session: *mut WubaijiDx12Session,
    out_buf: *mut c_char,
    out_buf_size: usize,
) -> usize;

// =========================================================================
// Compile-Time ABI Layout Assertions (matching wubaiji_abi.h & RUST_CORE_SPEC)
// =========================================================================

const _: () = {
    assert!(size_of::<WubaijiDmxFrameMeta>() == 64);
    assert!(align_of::<WubaijiDmxFrameMeta>() == 8);
    assert!(offset_of!(WubaijiDmxFrameMeta, tick) == 0);
    assert!(offset_of!(WubaijiDmxFrameMeta, sequence) == 8);
    assert!(offset_of!(WubaijiDmxFrameMeta, generation) == 16);
    assert!(offset_of!(WubaijiDmxFrameMeta, document_revision) == 24);
    assert!(offset_of!(WubaijiDmxFrameMeta, epoch) == 32);
    assert!(offset_of!(WubaijiDmxFrameMeta, seconds) == 40);
    assert!(offset_of!(WubaijiDmxFrameMeta, authored_seconds) == 48);
    assert!(offset_of!(WubaijiDmxFrameMeta, flags) == 56);
    assert!(offset_of!(WubaijiDmxFrameMeta, reserved0) == 60);

    assert!(size_of::<WubaijiDmxUniverseFrame>() == 528);
    assert!(align_of::<WubaijiDmxUniverseFrame>() == 8);
    assert!(offset_of!(WubaijiDmxUniverseFrame, universe_id) == 0);
    assert!(offset_of!(WubaijiDmxUniverseFrame, reserved0) == 4);
    assert!(offset_of!(WubaijiDmxUniverseFrame, revision) == 8);
    assert!(offset_of!(WubaijiDmxUniverseFrame, channels) == 16);

    assert!(size_of::<WubaijiSpatialPose>() == 20);
    assert!(align_of::<WubaijiSpatialPose>() == 4);
    assert!(offset_of!(WubaijiSpatialPose, fixture_index) == 0);
    assert!(offset_of!(WubaijiSpatialPose, x) == 4);
    assert!(offset_of!(WubaijiSpatialPose, y) == 8);
    assert!(offset_of!(WubaijiSpatialPose, z) == 12);
    assert!(offset_of!(WubaijiSpatialPose, yaw_rad) == 16);

    assert!(size_of::<WubaijiOfflineFrameDesc>() == 56);
    assert!(align_of::<WubaijiOfflineFrameDesc>() == 8);
    assert!(offset_of!(WubaijiOfflineFrameDesc, struct_size) == 0);
    assert!(offset_of!(WubaijiOfflineFrameDesc, width) == 4);
    assert!(offset_of!(WubaijiOfflineFrameDesc, height) == 8);
    assert!(offset_of!(WubaijiOfflineFrameDesc, pixel_format) == 12);
    assert!(offset_of!(WubaijiOfflineFrameDesc, flags) == 16);
    assert!(offset_of!(WubaijiOfflineFrameDesc, reserved0) == 20);
    assert!(offset_of!(WubaijiOfflineFrameDesc, frame_index) == 24);
    assert!(offset_of!(WubaijiOfflineFrameDesc, show_seconds) == 32);
    assert!(offset_of!(WubaijiOfflineFrameDesc, authored_seconds) == 40);
    assert!(offset_of!(WubaijiOfflineFrameDesc, hdr_white_nits) == 48);
    assert!(offset_of!(WubaijiOfflineFrameDesc, hdr_peak_nits) == 52);

    assert!(size_of::<WubaijiOfflineFrameResult>() == 56);
    assert!(align_of::<WubaijiOfflineFrameResult>() == 8);
    assert!(offset_of!(WubaijiOfflineFrameResult, width) == 0);
    assert!(offset_of!(WubaijiOfflineFrameResult, height) == 4);
    assert!(offset_of!(WubaijiOfflineFrameResult, stride_bytes) == 8);
    assert!(offset_of!(WubaijiOfflineFrameResult, pixel_format) == 12);
    assert!(offset_of!(WubaijiOfflineFrameResult, byte_size) == 16);
    assert!(offset_of!(WubaijiOfflineFrameResult, sha256) == 24);

    #[cfg(target_pointer_width = "64")]
    {
        assert!(size_of::<WubaijiDx12CreateParams>() == 72);
        assert!(align_of::<WubaijiDx12CreateParams>() == 8);
        assert!(offset_of!(WubaijiDx12CreateParams, struct_size) == 0);
        assert!(offset_of!(WubaijiDx12CreateParams, abi_version) == 4);
        assert!(offset_of!(WubaijiDx12CreateParams, hwnd) == 8);
        assert!(offset_of!(WubaijiDx12CreateParams, notify_hwnd) == 16);
        assert!(offset_of!(WubaijiDx12CreateParams, notify_msg_id) == 24);
        assert!(offset_of!(WubaijiDx12CreateParams, width) == 28);
        assert!(offset_of!(WubaijiDx12CreateParams, height) == 32);
        assert!(offset_of!(WubaijiDx12CreateParams, dpi_scale) == 36);
        assert!(offset_of!(WubaijiDx12CreateParams, flags) == 40);
        assert!(offset_of!(WubaijiDx12CreateParams, reserved0) == 44);
        assert!(offset_of!(WubaijiDx12CreateParams, resource_root_utf8) == 48);
        assert!(offset_of!(WubaijiDx12CreateParams, xess_dll_dir_utf8) == 56);
        assert!(offset_of!(WubaijiDx12CreateParams, fsr_dll_dir_utf8) == 64);

        assert!(size_of::<WubaijiViewportInput>() == 40);
        assert!(align_of::<WubaijiViewportInput>() == 8);
        assert!(offset_of!(WubaijiViewportInput, kind) == 0);
        assert!(offset_of!(WubaijiViewportInput, modifiers) == 4);
        assert!(offset_of!(WubaijiViewportInput, button_or_pressed) == 8);
        assert!(offset_of!(WubaijiViewportInput, buttons_or_repeat) == 12);
        assert!(offset_of!(WubaijiViewportInput, x) == 16);
        assert!(offset_of!(WubaijiViewportInput, y) == 20);
        assert!(offset_of!(WubaijiViewportInput, delta_x) == 24);
        assert!(offset_of!(WubaijiViewportInput, delta_y) == 28);
        assert!(offset_of!(WubaijiViewportInput, text_or_key_utf8) == 32);
    }
};
