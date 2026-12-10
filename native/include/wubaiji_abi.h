#pragma once

/**
 * @file wubaiji_abi.h
 * @brief Razor-thin, zero-copy C11/C++20/Rust #[repr(C)] ABI boundary for the
 *        Wubaiji ULTRA DirectX 12 3D Engine (wubaiji_engine3d).
 *
 * Design invariants:
 *  - ZERO JS-string / window.lite.* marshaling and ZERO JSON on hot paths.
 *  - All structs have explicit padding and fixed-width types verified by
 *    static_assert so Rust #[repr(C)] FFI bindings match bit-for-bit on x86_64.
 *  - Structured commands, queries, and batched events travel as verified
 *    FlatBuffers payloads defined in `native/schemas/engine3d.fbs` (file id "WB3D").
 *  - Standalone `--fountain3d` NNG Named Pipe IPC shares the exact same
 *    `engine3d.fbs` schema (`WireEnvelope`).
 */

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#if defined(_WIN32)
#  if defined(WUBAIJI_DX12_BUILD)
#    define WUBAIJI_DX12_API __declspec(dllexport)
#  else
#    define WUBAIJI_DX12_API __declspec(dllimport)
#  endif
#else
#  define WUBAIJI_DX12_API __attribute__((visibility("default")))
#endif

/** Semantic ABI major version checked at dynamic load time. */
#define WUBAIJI_DX12_ABI_VERSION 3u

/** Default Win32 WM_APP notification message posted when events are queued. */
#define WUBAIJI_WM_DX12_EVENT (0x8000u + 0x3D12u)

/** Fixed DMX512 universe slot count. */
#define WUBAIJI_DMX_UNIVERSE_SLOTS 512u

/** Opaque handle to a native DX12 engine session. */
typedef struct WubaijiDx12Session WubaijiDx12Session;

/* =========================================================================
 * Status & Flag Enums
 * ========================================================================= */

typedef enum WubaijiDx12Status {
    WUBAIJI_DX12_OK = 0,
    WUBAIJI_DX12_ERR_INVALID_ARG = 1,
    WUBAIJI_DX12_ERR_ABI_MISMATCH = 2,
    WUBAIJI_DX12_ERR_DEVICE = 3,
    WUBAIJI_DX12_ERR_SHADER = 4,
    WUBAIJI_DX12_ERR_STATE = 5,
    WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL = 6,
    WUBAIJI_DX12_ERR_CONTROL_BUSY = 7,
    WUBAIJI_DX12_ERR_INVALID_FLATBUFFER = 8,
    WUBAIJI_DX12_ERR_NOT_SUPPORTED = 9,
    WUBAIJI_DX12_ERR_INTERNAL = 10
} WubaijiDx12Status;

typedef enum WubaijiCreateFlags {
    WUBAIJI_CREATE_NONE = 0u,
    WUBAIJI_CREATE_PREFER_WARP = 1u << 0,        /**< Software DX12 WARP adapter (CI / fallback) */
    WUBAIJI_CREATE_DEBUG_LAYER = 1u << 1,        /**< Enable D3D12 validation layer */
    WUBAIJI_CREATE_HEADLESS = 1u << 2,           /**< Offscreen-only device (no swapchain) */
    WUBAIJI_CREATE_HDR_SWAPCHAIN = 1u << 3       /**< Prefer scRGB/HDR10 swapchain if supported */
} WubaijiCreateFlags;

typedef enum WubaijiDmxFrameFlags {
    WUBAIJI_DMX_FLAG_NONE = 0u,
    WUBAIJI_DMX_FLAG_PLAYING = 1u << 0,
    WUBAIJI_DMX_FLAG_HAS_AUTHORED_SECONDS = 1u << 1,
    WUBAIJI_DMX_FLAG_IS_CUT = 1u << 2,           /**< Hard seek/cut: reset water/physics lag */
    WUBAIJI_DMX_FLAG_HOLD_WATERMARK = 1u << 3    /**< Confirmed-hold watermark (0 universes) */
} WubaijiDmxFrameFlags;

typedef enum WubaijiInputKind {
    WUBAIJI_INPUT_POINTER_MOVE = 0u,
    WUBAIJI_INPUT_POINTER_DOWN = 1u,
    WUBAIJI_INPUT_POINTER_UP = 2u,
    WUBAIJI_INPUT_POINTER_CANCEL = 3u,
    WUBAIJI_INPUT_WHEEL = 4u,
    WUBAIJI_INPUT_KEY = 5u,
    WUBAIJI_INPUT_DROP = 6u,
    WUBAIJI_INPUT_FOCUS = 7u
} WubaijiInputKind;

typedef enum WubaijiPixelFormat {
    WUBAIJI_PIXEL_RGBA8_UNORM = 0u,              /**< 4 bytes/pixel sRGB Rec.709 */
    WUBAIJI_PIXEL_RGBA16_FLOAT = 1u,             /**< 8 bytes/pixel linear scRGB HDR */
    WUBAIJI_PIXEL_RGB10A2_PQ = 2u                /**< 4 bytes/pixel packed HDR10 ST.2084 PQ */
} WubaijiPixelFormat;

typedef enum WubaijiOfflineFlags {
    WUBAIJI_OFFLINE_NONE = 0u,
    WUBAIJI_OFFLINE_ADVANCE_HISTORY = 1u << 0,   /**< Advance temporal TAA/water/particle state */
    WUBAIJI_OFFLINE_PACK_HDR = 1u << 1,          /**< Pack linear HDR16F into HDR10 PQ */
    WUBAIJI_OFFLINE_FREEZE_XESS_FG = 1u << 2,    /**< Freeze XeSS-FG for deterministic frames */
    WUBAIJI_OFFLINE_RETURN_GENERATED = 1u << 3,  /**< Read back optical-flow interpolated frame */
    WUBAIJI_OFFLINE_SYNC_RENDER_ONLY = 1u << 4   /**< Render one synchronous frame; no readback */
} WubaijiOfflineFlags;

/* =========================================================================
 * #[repr(C)]-Compatible Zero-Copy Value Structs
 * ========================================================================= */

/** Session creation parameters (72 bytes on x86_64). */
typedef struct WubaijiDx12CreateParams {
    uint32_t struct_size;            /**< Must equal sizeof(WubaijiDx12CreateParams) */
    uint32_t abi_version;            /**< Must equal WUBAIJI_DX12_ABI_VERSION */
    uint64_t hwnd;                   /**< Win32 HWND (0 => headless offscreen session) */
    uint64_t notify_hwnd;            /**< Optional Win32 HWND for event wakeup (0 => hwnd) */
    uint32_t notify_msg_id;          /**< Optional WM_APP message id (0 => WUBAIJI_WM_DX12_EVENT) */
    uint32_t width;                  /**< Initial physical viewport width in pixels */
    uint32_t height;                 /**< Initial physical viewport height in pixels */
    float dpi_scale;                 /**< Display DPI scale factor (e.g., 1.0, 1.5, 2.0) */
    uint32_t flags;                  /**< Bitmask of WubaijiCreateFlags */
    uint32_t reserved0;              /**< Explicit alignment padding; must be 0 */
    const char* resource_root_utf8;  /**< Optional UTF-8 path to asset/resource root */
    const char* xess_dll_dir_utf8;   /**< Optional UTF-8 dir for libxess.dll / libxess_fg.dll */
    const char* fsr_dll_dir_utf8;    /**< Optional UTF-8 dir for AMD FSR 3.1 DLLs */
} WubaijiDx12CreateParams;

/** Per-frame DMX delivery metadata (64 bytes). */
typedef struct WubaijiDmxFrameMeta {
    int64_t tick;                    /**< Engine monotonic tick */
    int64_t sequence;                /**< Monotonic control frame sequence */
    uint64_t generation;             /**< Session/document binding generation */
    uint64_t document_revision;      /**< Authoring document revision */
    uint64_t epoch;                  /**< Transport/playback epoch */
    double seconds;                  /**< Presentation clock in seconds */
    double authored_seconds;         /**< Authored timeline position in seconds */
    uint32_t flags;                  /**< Bitmask of WubaijiDmxFrameFlags */
    uint32_t reserved0;              /**< Explicit alignment padding; must be 0 */
} WubaijiDmxFrameMeta;

/** Single 512-channel DMX universe frame (528 bytes, 8-byte aligned). */
typedef struct WubaijiDmxUniverseFrame {
    uint32_t universe_id;            /**< 0-based DMX universe index */
    uint32_t reserved0;              /**< Explicit alignment padding; must be 0 */
    uint64_t revision;               /**< Per-universe monotonic write revision */
    uint8_t channels[WUBAIJI_DMX_UNIVERSE_SLOTS];
} WubaijiDmxUniverseFrame;

/**
 * Zero-copy 120Hz Boat Oarsmen SpatialPoseOverride entry (20 bytes).
 * Non-invasive: never mutates base fixture anchor/rotation_deg or DMX channels.
 */
typedef struct WubaijiSpatialPose {
    uint32_t fixture_index;          /**< 0-based index into configured rig fixture array */
    float x;                         /**< World X in metres */
    float y;                         /**< World Y in metres */
    float z;                         /**< World Z in metres */
    float yaw_rad;                   /**< World yaw in radians */
} WubaijiSpatialPose;

/** Unified viewport input event (40 bytes on x86_64). */
typedef struct WubaijiViewportInput {
    uint32_t kind;                   /**< WubaijiInputKind */
    uint32_t modifiers;              /**< Bitmask: 1=shift, 2=ctrl, 4=alt, 8=meta */
    int32_t button_or_pressed;       /**< Pointer: 0=L,1=M,2=R,-1=none; Key/Focus: 1=down/focused */
    uint32_t buttons_or_repeat;      /**< Pointer bitmask: 1=L,2=R,4=M; Key: 1=auto-repeat */
    float x;                         /**< Logical DIP X relative to viewport top-left */
    float y;                         /**< Logical DIP Y relative to viewport top-left */
    float delta_x;                   /**< Wheel horizontal delta (120 per notch) */
    float delta_y;                   /**< Wheel vertical delta (120 per notch) */
    const char* text_or_key_utf8;    /**< Key code ("KeyE","F1","Escape") or Drop UTF-8 payload */
} WubaijiViewportInput;

/** Deterministic offline video frame render request (56 bytes). */
typedef struct WubaijiOfflineFrameDesc {
    uint32_t struct_size;            /**< Must equal sizeof(WubaijiOfflineFrameDesc) */
    uint32_t width;                  /**< Output width (720p..4K) */
    uint32_t height;                 /**< Output height (720p..4K) */
    uint32_t pixel_format;           /**< WubaijiPixelFormat */
    uint32_t flags;                  /**< Bitmask of WubaijiOfflineFlags */
    uint32_t reserved0;              /**< Explicit alignment padding; must be 0 */
    int64_t frame_index;             /**< Deterministic 0-based frame counter */
    double show_seconds;             /**< Simulation clock in seconds */
    double authored_seconds;         /**< Authored timeline clock in seconds */
    float hdr_white_nits;            /**< SDR reference white level (default 203.0) */
    float hdr_peak_nits;             /**< HDR peak luminance in nits (default 1000.0) */
} WubaijiOfflineFrameDesc;

/** Deterministic offline frame output metadata (56 bytes). */
typedef struct WubaijiOfflineFrameResult {
    uint32_t width;
    uint32_t height;
    uint32_t stride_bytes;
    uint32_t pixel_format;           /**< WubaijiPixelFormat */
    uint64_t byte_size;              /**< Required or written pixel buffer byte length */
    uint8_t sha256[32];              /**< Raw SHA-256 digest of pixel payload */
} WubaijiOfflineFrameResult;

#if defined(__cplusplus)
static_assert(sizeof(WubaijiDmxFrameMeta) == 64, "WubaijiDmxFrameMeta ABI size mismatch");
static_assert(sizeof(WubaijiDmxUniverseFrame) == 528, "WubaijiDmxUniverseFrame ABI size mismatch");
static_assert(sizeof(WubaijiSpatialPose) == 20, "WubaijiSpatialPose ABI size mismatch");
static_assert(sizeof(WubaijiOfflineFrameDesc) == 56, "WubaijiOfflineFrameDesc ABI size mismatch");
static_assert(sizeof(WubaijiOfflineFrameResult) == 56, "WubaijiOfflineFrameResult ABI size mismatch");
#if defined(_WIN64) || defined(__x86_64__) || defined(__aarch64__)
static_assert(sizeof(WubaijiDx12CreateParams) == 72, "WubaijiDx12CreateParams ABI size mismatch");
static_assert(sizeof(WubaijiViewportInput) == 40, "WubaijiViewportInput ABI size mismatch");
#endif
#endif

/* =========================================================================
 * Core Engine Lifecycle & Hot-Path C API (13 Functions)
 * ========================================================================= */

/** Returns WUBAIJI_DX12_ABI_VERSION built into this DLL. */
WUBAIJI_DX12_API uint32_t wubaiji_dx12_abi_version(void);

/** Create a docked or headless DX12 engine session. */
WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_create(
    const WubaijiDx12CreateParams* params,
    WubaijiDx12Session** out_session,
    char* error_buf,
    size_t error_buf_size);

/** Destroy session, join render thread, and release all DX12 resources. */
WUBAIJI_DX12_API void wubaiji_dx12_destroy(WubaijiDx12Session* session);

/** Update physical viewport dimensions, DPI scale, and render visibility. */
WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_configure_viewport(
    WubaijiDx12Session* session,
    uint32_t physical_width,
    uint32_t physical_height,
    float dpi_scale,
    uint32_t visible);

/**
 * Zero-copy 60-120Hz DMX universe batch push.
 * Pass universe_count == 0 with WUBAIJI_DMX_FLAG_HOLD_WATERMARK for confirmed holds.
 */
WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_push_dmx_universes(
    WubaijiDx12Session* session,
    const char* scene_token_utf8,
    const WubaijiDmxFrameMeta* meta,
    const WubaijiDmxUniverseFrame* universes,
    uint32_t universe_count);

/**
 * Zero-alloc programme clock update for visual media tracks (drones/fireworks/laser/video)
 * when the main timeline delivers no DMX control frames.
 */
WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_publish_programme_clock(
    WubaijiDx12Session* session,
    const char* scene_token_utf8,
    const char* programme_id_utf8,
    uint64_t revision,
    int64_t position_us,
    uint32_t playing);

/**
 * Zero-copy 120Hz Boat Oarsmen spatial pose override push.
 * Pass poses == NULL or count == 0 to clear all active spatial overrides cleanly.
 */
WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_push_spatial_poses(
    WubaijiDx12Session* session,
    const WubaijiSpatialPose* poses,
    uint32_t count);

/** Forward native viewport pointer, wheel, keyboard, drop, or focus input. */
WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_push_input(
    WubaijiDx12Session* session,
    const WubaijiViewportInput* input);

/**
 * Submit an asynchronous structured command serialized as a verified FlatBuffer
 * (`wubaiji.engine3d.wire.WireEnvelope` containing `EngineCommand`).
 */
WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_submit_command_fb(
    WubaijiDx12Session* session,
    const uint8_t* fb_bytes,
    size_t fb_len);

/**
 * Execute a synchronous typed query (`WireEnvelope` containing `EngineQuery`)
 * and receive a FlatBuffer reply (`WireEnvelope` containing `EngineQueryReply`).
 *
 * `session` MAY be NULL for stateless pure-CPU queries (`QueryWorkspaceDefaults`,
 * `QueryValidateAdmission`, `QueryDeviceLibraryCatalog`), eliminating any need
 * for legacy `engine3d.dll` CPU helper calls.
 *
 * If out_fb_buf is NULL or out_fb_cap is insufficient, writes the required size
 * into *out_fb_written and returns WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL.
 */
WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_query_fb(
    WubaijiDx12Session* session,
    const uint8_t* req_fb_bytes,
    size_t req_fb_len,
    uint8_t* out_fb_buf,
    size_t out_fb_cap,
    size_t* out_fb_written);

/**
 * Drain all queued outgoing engine events in a single FFI crossing as a
 * FlatBuffer `WireEnvelope` containing `EventBatch`.
 *
 * Returns WUBAIJI_DX12_OK with *out_fb_written == 0 when no events are pending.
 * If out_fb_buf is too small, sets *out_fb_written to required size and returns
 * WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL without popping the queue.
 */
WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_poll_events_fb(
    WubaijiDx12Session* session,
    uint8_t* out_fb_buf,
    size_t out_fb_cap,
    size_t* out_fb_written);

/**
 * Deterministic offline 3D frame render & pixel readback (Depence R4-grade export)
 * as well as synchronous headless test rendering (when WUBAIJI_OFFLINE_SYNC_RENDER_ONLY
 * is set in desc->flags).
 *
 * If out_pixels is NULL or out_pixels_cap < required byte_size (when not sync-render-only),
 * populates out_result->byte_size and returns WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL.
 */
WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_render_offline_frame(
    WubaijiDx12Session* session,
    const WubaijiOfflineFrameDesc* desc,
    const WubaijiDmxUniverseFrame* universes,
    uint32_t universe_count,
    uint8_t* out_pixels,
    size_t out_pixels_cap,
    WubaijiOfflineFrameResult* out_result);

/** Copy the last UTF-8 error message recorded on this session. Returns byte length excluding NUL. */
WUBAIJI_DX12_API size_t wubaiji_dx12_last_error(
    WubaijiDx12Session* session,
    char* out_buf,
    size_t out_buf_size);

/* =========================================================================
 * Native Diagnostics (Sentry Native / MiniDump) & Optional Tracy Profiler
 * ========================================================================= */

WUBAIJI_DX12_API int32_t wubaiji_diag_init_crash_handler(
    const char* crash_dir_utf8,
    const char* release_utf8,
    const char* dsn_utf8);

WUBAIJI_DX12_API void wubaiji_diag_add_breadcrumb(
    const char* category_utf8,
    const char* message_utf8,
    const char* level_utf8);

WUBAIJI_DX12_API void wubaiji_diag_shutdown(void);

WUBAIJI_DX12_API int32_t wubaiji_diag_write_minidump(const char* dump_path_utf8);

WUBAIJI_DX12_API int32_t wubaiji_tracy_is_enabled(void);

WUBAIJI_DX12_API uint64_t wubaiji_tracy_zone_begin(
    const char* name_utf8,
    const char* func_utf8,
    const char* file_utf8,
    uint32_t line,
    uint32_t color);

WUBAIJI_DX12_API void wubaiji_tracy_zone_end(uint64_t zone_ctx);

WUBAIJI_DX12_API void wubaiji_tracy_frame_mark(const char* name_utf8);

WUBAIJI_DX12_API void wubaiji_tracy_plot(const char* name_utf8, double value);

#ifdef __cplusplus
}
#endif
