#pragma once

#ifndef WIN32_LEAN_AND_MEAN
#  define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#  define NOMINMAX
#endif
#include <windows.h>
#include <d3d12.h>
#include <dxgi1_6.h>
#include <wrl/client.h>
#include <cstdint>

#ifndef WUBAIJI_HAS_XESS3_SDK
#  if __has_include("xess/xess.h") || __has_include("../../third_party/xess3/inc/xess/xess.h")
#    define WUBAIJI_HAS_XESS3_SDK 1
#  else
#    define WUBAIJI_HAS_XESS3_SDK 0
#  endif
#endif

/* Official Intel XeSS 3.0.2 SDK headers (XeSS-SR + XeSS-FG / MFG + XeLL) */
#if WUBAIJI_HAS_XESS3_SDK
#  if __has_include("xess/xess.h")
#    include "xess/xess.h"
#    include "xess/xess_d3d12.h"
#    include "xess/xess_debug.h"
#    include "xess/xess_d3d12_debug.h"
#    include "xess_fg/xefg_swapchain.h"
#    include "xess_fg/xefg_swapchain_d3d12.h"
#    include "xess_fg/xefg_swapchain_debug.h"
#    include "xell/xell.h"
#    include "xell/xell_d3d12.h"
#  else
#    include "../../third_party/xess3/inc/xess/xess.h"
#    include "../../third_party/xess3/inc/xess/xess_d3d12.h"
#    include "../../third_party/xess3/inc/xess/xess_debug.h"
#    include "../../third_party/xess3/inc/xess/xess_d3d12_debug.h"
#    include "../../third_party/xess3/inc/xess_fg/xefg_swapchain.h"
#    include "../../third_party/xess3/inc/xess_fg/xefg_swapchain_d3d12.h"
#    include "../../third_party/xess3/inc/xess_fg/xefg_swapchain_debug.h"
#    include "../../third_party/xess3/inc/xell/xell.h"
#    include "../../third_party/xess3/inc/xell/xell_d3d12.h"
#  endif
#else
enum xefg_swapchain_resource_validity_t : uint32_t {
    XEFG_SWAPCHAIN_RV_UNTIL_NEXT_PRESENT = 0,
    XEFG_SWAPCHAIN_RV_ONLY_NOW = 1,
};
enum xefg_swapchain_ui_mode_t : uint32_t {
    XEFG_SWAPCHAIN_UI_MODE_AUTO = 0,
};
#endif

#include "core/math_types.hpp"
#include "core/platform_intel.hpp"
#include "rhi/dx12_device.hpp"
#include "rhi/dx12_memory.hpp"
#include "rhi/fsr3_frame_generation.hpp"
#include "rhi/upscaler_xess.hpp"

#include <nlohmann/json.hpp>

#include <array>
#include <chrono>
#include <cstdint>
#include <mutex>
#include <string>
#include <vector>

namespace e3d::dx12 {

class Dx12SwapChain;

struct FrameGenPolicyTiming {
    float intel_multiplier_ms = 0.0f;
    float intel_enable_ms = 0.0f;
};

/* Frame Generation mode for Intel Core Ultra 9 + Arc B390 (Xe3 / Panther Lake, 2.8K 120Hz OLED)
   with AMD FidelityFX FSR 3.1 FG dynamic fallback. */
enum class FrameGenMode : uint32_t {
    Off = 0,          /* 100% zero-overhead native pass-through */
    XeSS_FG_2x = 1,   /* 1 interpolated frame per real frame (2x output FPS) */
    XeSS_MFG_3x = 2,  /* XeSS 3 Multi-Frame Generation: 2 interpolated frames (3x output FPS) */
    XeSS_MFG_4x = 3,  /* XeSS 3 Multi-Frame Generation: 3 interpolated frames (4x output FPS) */
    Auto120Hz = 4,    /* Automatically selects off/2x/3x/4x to target 120Hz OLED panel refresh */
    FSR3_FG_2x = 5    /* AMD FidelityFX FSR 3.1 Frame Generation 2x fallback */
};

const char* frame_gen_mode_to_string(FrameGenMode mode);
FrameGenMode frame_gen_mode_from_string(const std::string& s);

/* Per-frame DX12 resource inputs for XeSS-FG / MFG and XeSS-SR Reactive Mask linkage. */
struct FrameGenResourceInputs {
    ID3D12Resource* hudless_color = nullptr;
    D3D12_RESOURCE_STATES hudless_color_state = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;
    uint32_t hudless_width = 0;
    uint32_t hudless_height = 0;

    ID3D12Resource* motion_vectors = nullptr; /* R16G16_FLOAT */
    D3D12_RESOURCE_STATES motion_vectors_state = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;
    uint32_t mv_width = 0;
    uint32_t mv_height = 0;

    ID3D12Resource* depth = nullptr; /* D32_FLOAT / R32_TYPELESS */
    D3D12_RESOURCE_STATES depth_state = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;
    uint32_t depth_width = 0;
    uint32_t depth_height = 0;

    ID3D12Resource* ui_overlay = nullptr; /* Optional separate UI/HUD RGBA texture */
    D3D12_RESOURCE_STATES ui_overlay_state = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;
    uint32_t ui_width = 0;
    uint32_t ui_height = 0;

    ID3D12Resource* backbuffer = nullptr; /* Optional backbuffer region descriptor */
    uint32_t backbuffer_width = 0;
    uint32_t backbuffer_height = 0;

    /* Fountain water spray anti-ghosting reactive mask (R8_UNORM, spray=1.0, rain=0.85, foam=0.25..0.85) */
    ID3D12Resource* reactive_mask = nullptr;
    D3D12_RESOURCE_STATES reactive_mask_state = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;
    uint32_t reactive_width = 0;
    uint32_t reactive_height = 0;

    xefg_swapchain_resource_validity_t validity = XEFG_SWAPCHAIN_RV_UNTIL_NEXT_PRESENT;
};

/* Per-frame camera & motion constants for XeSS-FG / MFG and FSR 3.1 FG. */
struct FrameGenConstantInputs {
    glm::mat4 view_matrix{1.0f};
    glm::mat4 projection_matrix{1.0f};
    float jitter_offset_x = 0.0f;       /* [-0.5, 0.5] pixels */
    float jitter_offset_y = 0.0f;       /* [-0.5, 0.5] pixels */
    float motion_vector_scale_x = 1.0f; /* NDC or pixel scale X */
    float motion_vector_scale_y = 1.0f; /* NDC or pixel scale Y */
    float camera_near = 0.05f;
    float camera_far = 4000.0f;
    float camera_fov_vertical_rad = 45.0f * kDegToRad;
    float frame_render_time_ms = 8.33f;
    bool reset_history = false;
};

/* Symbol resolution audit report for ABI verification & diagnostics. */
struct SymbolVerificationReport {
    bool xess_loaded = false;
    bool xess_fg_loaded = false;
    bool xell_loaded = false;
    bool fsr3_fg_loaded = false;
    std::string xess_sr_version;
    std::string xess_fg_version;
    std::string xell_version;
    std::string fsr3_fg_version;
    std::string resolved_dll_dir;
    uint32_t total_required_intel_symbols = 0;
    uint32_t resolved_intel_symbols = 0;
    std::vector<std::string> hit_symbols;
    std::vector<std::string> missing_symbols;
};

/* User-configurable B390 performance & frame-generation policy. */
struct B390FrameGenConfig {
    FrameGenMode fg_mode = FrameGenMode::Auto120Hz;
    UpscaleMode upscale_mode = UpscaleMode::Native;
    float rcas_sharpness = 0.25f;

    bool xell_enabled = false;
    bool xell_boost = false;
    uint32_t xell_max_fps = 0; /* 0 => uncapped */

    /* Fountain spray anti-ghosting & safety thresholds */
    bool reactive_mask_enabled = true;
    float responsive_mask_max = 0.95f;
    float scene_change_threshold = 0.72f;
    float min_base_fps_threshold = 35.0f;
    bool auto_pause_in_cad_mode = true;
    bool auto_pause_in_offline_export = true;
    bool force_enable_fg = false; /* User override to keep FG active even below threshold */

    /* B390 bandwidth optimization toggles (2880x1800 120Hz OLED) */
    bool half_res_reflection = true;
    bool half_res_froxel = true;
    bool half_res_bloom = true;
    uint32_t target_refresh_hz = 120;

    /* UI composition policy */
    xefg_swapchain_ui_mode_t ui_mode = XEFG_SWAPCHAIN_UI_MODE_AUTO;
    bool ui_composition_enabled = false;
    bool inverted_depth = false;
    bool ndc_velocity = true;
    bool jittered_mv = false;
};

/* Complete Intel Core Ultra 9 + Arc B390 (Xe3) Frame Generation, Multi-Frame Generation (2x/3x/4x),
   XeLL Low Latency, and AMD FSR 3.1 FG dynamic fallback coordinator.
   Strictly adheres to Zero-Overhead Pass-Through when FG=Off and XeLL=Off. */
class B390FrameGenSuite {
public:
    B390FrameGenSuite();
    ~B390FrameGenSuite();

    B390FrameGenSuite(const B390FrameGenSuite&) = delete;
    B390FrameGenSuite& operator=(const B390FrameGenSuite&) = delete;

    /* Load DLLs from optional_dll_dir (or resources/engine3d/xess3 / third_party/xess3/bin)
       and initialize XeLL + XeSS-FG contexts on the DX12 device if supported.
       If dev == nullptr, performs DLL + symbol verification and CPU/telemetry initialization only. */
    bool initialize(Dx12Device* dev, const std::string& optional_dll_dir, std::string& out_error);
    void shutdown();

    /* Initialize XeSS-FG proxy swapchain directly from DXGI_SWAP_CHAIN_DESC1 (recommended v3.0.2 path).
       Order: CreateContext -> SetLatencyReduction -> BuildPipelines -> GetProperties -> InitFromSwapChainDesc -> GetSwapChainPtr. */
    bool init_proxy_swapchain_from_desc(
        Dx12Device& dev,
        HWND hwnd,
        const DXGI_SWAP_CHAIN_DESC1& desc,
        ComPtr<IDXGISwapChain4>& out_proxy_swapchain,
        std::string& out_error);

    /* Alternative v3.0.2 path: wrap an existing application IDXGISwapChain4.
       Transfers ownership of inout_swapchain to XeSS-FG and replaces it with the proxy IDXGISwapChain4. */
    bool init_proxy_swapchain_from_existing(
        Dx12Device& dev,
        ComPtr<IDXGISwapChain4>& inout_swapchain,
        std::string& out_error);

    /* Resize external temporary heaps (if used) and the proxy swapchain buffers cleanly. */
    bool resize_proxy_swapchain(
        Dx12Device& dev,
        IDXGISwapChain4* proxy_swapchain,
        uint32_t buffer_count,
        uint32_t width,
        uint32_t height,
        DXGI_FORMAT format,
        UINT swapchain_flags,
        std::string& out_error);

    /* Destroy only the proxy swapchain context while keeping DLL modules loaded. */
    void destroy_proxy_swapchain();

    bool load_fsr3_preview_runtime(const std::filesystem::path& dll, std::string& out_error);
    bool wants_fsr3_preview(const Dx12SwapChain& swapchain) const;
    bool permits_preview_proxy() const noexcept;
    bool has_fsr3_preview_proxy() const noexcept { return fsr3_preview_proxy_; }
    bool init_fsr3_preview(Dx12Device& dev, Dx12SwapChain& swapchain, std::string& out_error);
    bool release_fsr3_preview(Dx12Device& dev, Dx12SwapChain& swapchain, bool restore_native,
                              std::string& out_error);
    bool prepare_fsr3_preview(ID3D12GraphicsCommandList* cmd, uint32_t present_id,
                              const FrameGenResourceInputs& resources, const FrameGenConstantInputs& constants,
                              std::string& out_error);
    void observe_preview_present(const Dx12SwapChain& swapchain, bool submitted);

    /* Fast inline check: true when both Frame Generation and XeLL are disabled (100% zero overhead path). */
    bool is_fast_passthrough() const noexcept {
        return !fg_runtime_enabled_ && !xell_runtime_active_ && !fsr3_runtime_active_;
    }

    /* Update runtime scene mode & base frame timing; applies fountain anti-ghosting auto-pause rules
       and Auto120Hz dynamic MFG multiplier selection (1x/2x/3x/4x). */
    void evaluate_frame_policy(
        float recent_base_frame_ms,
        bool is_cad_mode,
        bool is_offline_export,
        bool requires_exact_transparency = false,
        FrameGenPolicyTiming* timing = nullptr);

    /* XeLL low-latency frame markers & pacing (no-op when XeLL is off). */
    void on_input_sample(uint32_t present_id);
    void begin_simulation(uint32_t present_id);
    void end_simulation(uint32_t present_id);
    void begin_render_submit(uint32_t present_id);
    void end_render_submit(uint32_t present_id);
    void begin_present(uint32_t present_id);
    void end_present(uint32_t present_id);

    /* Per-frame resource & constant tagging for XeSS-FG / MFG (no-op when FG is off or paused). */
    bool tag_frame_resources(
        ID3D12GraphicsCommandList* cmd,
        uint32_t present_id,
        const FrameGenResourceInputs& resources);

    bool tag_frame_constants(
        uint32_t present_id,
        const FrameGenConstantInputs& constants);

    /* Bind present ID before calling IDXGISwapChain::Present on the proxy swapchain. */
    bool prepare_present(uint32_t present_id);

    /* Configuration & JSON serialization for Python / UI bridge. */
    void set_config(const B390FrameGenConfig& cfg);
    const B390FrameGenConfig& config() const noexcept { return config_; }
    bool apply_config_json(const nlohmann::json& j, std::string& out_error);
    bool apply_config_json_str(const std::string& json_utf8, std::string& out_error);

    nlohmann::json to_json() const;
    std::string to_json_string() const;

    const SymbolVerificationReport& symbol_report() const noexcept { return sym_report_; }
    FrameGenMode effective_fg_mode() const noexcept { return effective_fg_mode_; }
    bool is_fg_active() const noexcept { return fg_runtime_enabled_ || fsr3_runtime_active_; }
    bool is_xell_active() const noexcept { return xell_runtime_active_; }
#if WUBAIJI_HAS_XESS3_SDK
    bool has_xess_fg_dll() const noexcept { return mod_xess_fg_ != nullptr && fn_xefg_.D3D12CreateContext != nullptr; }
#else
    bool has_xess_fg_dll() const noexcept { return false; }
#endif
    bool has_proxy_swapchain() const noexcept { return proxy_swapchain_initialized_; }
    uint32_t active_interpolated_frames() const noexcept { return active_interpolated_frames_; }
    uint32_t max_supported_interpolations() const noexcept { return max_supported_interpolations_; }
    float base_fps() const noexcept { return base_fps_; }
    float presented_fps() const;
    float latency_ms() const;
    uint32_t next_present_id() noexcept { return ++present_id_counter_; }
    uint32_t current_present_id() const noexcept { return present_id_counter_; }

private:
    bool load_all_dlls(const std::string& optional_dll_dir);
    void unload_all_dlls();
    bool init_xell_context(ID3D12Device* device);
    bool sync_xell_sleep_mode();
    bool sync_xefg_enable_and_multiplier(FrameGenPolicyTiming* timing = nullptr);
    void poll_xell_latency_report();
    uint32_t compute_desired_interpolated_frames(FrameGenMode& out_effective_mode) const;
    uint32_t build_xefg_init_flags() const;
    bool ensure_external_heaps(ID3D12Device* device, uint64_t buf_bytes, uint64_t tex_bytes);

    /* Dynamic DLL module handles */
    HMODULE mod_xess_ = nullptr;
    HMODULE mod_xess_fg_ = nullptr;
    HMODULE mod_xell_ = nullptr;

    /* Official Intel XeSS 3.0.2 function pointers (type-checked via decltype against official headers) */
#if WUBAIJI_HAS_XESS3_SDK
    struct XeSSFunctions {
        decltype(&xessGetVersion) GetVersion = nullptr;
        decltype(&xessGetIntelXeFXVersion) GetIntelXeFXVersion = nullptr;
        decltype(&xessD3D12CreateContext) D3D12CreateContext = nullptr;
        decltype(&xessD3D12BuildPipelines) D3D12BuildPipelines = nullptr;
        decltype(&xessD3D12Init) D3D12Init = nullptr;
        decltype(&xessD3D12GetInitParams) D3D12GetInitParams = nullptr;
        decltype(&xessD3D12Execute) D3D12Execute = nullptr;
        decltype(&xessGetProperties) GetProperties = nullptr;
        decltype(&xessGetInputResolution) GetInputResolution = nullptr;
        decltype(&xessGetOptimalInputResolution) GetOptimalInputResolution = nullptr;
        decltype(&xessGetJitterScale) GetJitterScale = nullptr;
        decltype(&xessSetJitterScale) SetJitterScale = nullptr;
        decltype(&xessGetVelocityScale) GetVelocityScale = nullptr;
        decltype(&xessSetVelocityScale) SetVelocityScale = nullptr;
        decltype(&xessGetExposureMultiplier) GetExposureMultiplier = nullptr;
        decltype(&xessSetExposureMultiplier) SetExposureMultiplier = nullptr;
        decltype(&xessGetMaxResponsiveMaskValue) GetMaxResponsiveMaskValue = nullptr;
        decltype(&xessSetMaxResponsiveMaskValue) SetMaxResponsiveMaskValue = nullptr;
        decltype(&xessIsOptimalDriver) IsOptimalDriver = nullptr;
        decltype(&xessForceLegacyScaleFactors) ForceLegacyScaleFactors = nullptr;
        decltype(&xessGetPipelineBuildStatus) GetPipelineBuildStatus = nullptr;
        decltype(&xessSetLoggingCallback) SetLoggingCallback = nullptr;
        decltype(&xessDestroyContext) DestroyContext = nullptr;
    } fn_xess_{};

    struct XeLLFunctions {
        decltype(&xellGetVersion) GetVersion = nullptr;
        decltype(&xellD3D12CreateContext) D3D12CreateContext = nullptr;
        decltype(&xellSetSleepMode) SetSleepMode = nullptr;
        decltype(&xellGetSleepMode) GetSleepMode = nullptr;
        decltype(&xellSleep) Sleep = nullptr;
        decltype(&xellAddMarkerData) AddMarkerData = nullptr;
        decltype(&xellGetFramesReports) GetFramesReports = nullptr;
        decltype(&xellSetLoggingCallback) SetLoggingCallback = nullptr;
        decltype(&xellDestroyContext) DestroyContext = nullptr;
    } fn_xell_{};

    struct XeFGFunctions {
        decltype(&xefgSwapChainGetVersion) GetVersion = nullptr;
        decltype(&xefgSwapChainD3D12CreateContext) D3D12CreateContext = nullptr;
        decltype(&xefgSwapChainSetLatencyReduction) SetLatencyReduction = nullptr;
        decltype(&xefgSwapChainD3D12BuildPipelines) D3D12BuildPipelines = nullptr;
        decltype(&xefgSwapChainGetPipelineBuildStatus) GetPipelineBuildStatus = nullptr;
        decltype(&xefgSwapChainGetProperties) GetProperties = nullptr;
        decltype(&xefgSwapChainD3D12GetProperties) D3D12GetProperties = nullptr;
        decltype(&xefgSwapChainD3D12InitFromSwapChain) D3D12InitFromSwapChain = nullptr;
        decltype(&xefgSwapChainD3D12InitFromSwapChainDesc) D3D12InitFromSwapChainDesc = nullptr;
        decltype(&xefgSwapChainD3D12GetSwapChainPtr) D3D12GetSwapChainPtr = nullptr;
        decltype(&xefgSwapChainD3D12GetInitializationParameters) D3D12GetInitializationParameters = nullptr;
        decltype(&xefgSwapChainSetNumInterpolatedFrames) SetNumInterpolatedFrames = nullptr;
        decltype(&xefgSwapChainD3D12TagFrameResource) D3D12TagFrameResource = nullptr;
        decltype(&xefgSwapChainTagFrameConstants) TagFrameConstants = nullptr;
        decltype(&xefgSwapChainD3D12SetDescriptorHeap) D3D12SetDescriptorHeap = nullptr;
        decltype(&xefgSwapChainD3D12UpdateExternalHeapOnResize) D3D12UpdateExternalHeapOnResize = nullptr;
        decltype(&xefgSwapChainSetPresentId) SetPresentId = nullptr;
        decltype(&xefgSwapChainSetEnabled) SetEnabled = nullptr;
        decltype(&xefgSwapChainGetLastPresentStatus) GetLastPresentStatus = nullptr;
        decltype(&xefgSwapChainSetSceneChangeThreshold) SetSceneChangeThreshold = nullptr;
        decltype(&xefgSwapChainSetUiCompositionState) SetUiCompositionState = nullptr;
        decltype(&xefgSwapChainSetLoggingCallback) SetLoggingCallback = nullptr;
        decltype(&xefgSwapChainEnableDebugFeature) EnableDebugFeature = nullptr;
        decltype(&xefgSwapChainDestroy) Destroy = nullptr;
    } fn_xefg_{};
#endif

    Fsr3FrameGeneration fsr3_preview_;
    std::filesystem::path fsr3_runtime_path_;
    std::string fsr3_preview_error_;
    bool fsr3_preview_proxy_ = false;

    /* Runtime contexts & pre-allocated DX12 heaps */
#if WUBAIJI_HAS_XESS3_SDK
    xell_context_handle_t xell_ctx_ = nullptr;
    xell_sleep_params_t applied_xell_sleep_{};
    bool xell_sleep_applied_ = false;
    xefg_swapchain_handle_t xefg_ctx_ = nullptr;
    xefg_swapchain_properties_t xefg_props_{};
#else
    bool xell_sleep_applied_ = false;
#endif
    ComPtr<ID3D12Heap> fg_buffer_heap_;
    ComPtr<ID3D12Heap> fg_texture_heap_;
    uint64_t fg_buffer_heap_size_ = 0;
    uint64_t fg_texture_heap_size_ = 0;

    /* Pre-allocated 64-entry buffer for xellGetFramesReports (zero heap allocation on hot path) */
#if WUBAIJI_HAS_XESS3_SDK
    std::array<xell_frame_report_t, 64> xell_reports_{};
#endif

    SymbolVerificationReport sym_report_{};
    IntelGpuProfile gpu_profile_{};
    B390FrameGenConfig config_{};
    FrameGenMode effective_fg_mode_ = FrameGenMode::Off;

    bool proxy_swapchain_initialized_ = false;
    bool fg_runtime_enabled_ = false;
    bool xell_runtime_active_ = false;
    bool fsr3_runtime_active_ = false;
    bool auto_paused_ = false;
    std::string auto_pause_reason_;
    bool force_reset_history_next_frame_ = true;

#if WUBAIJI_HAS_XESS3_SDK
    uint32_t max_supported_interpolations_ = 3; /* XeSS 3.0.2 supports up to 3 interpolated frames (4x MFG) */
    uint32_t init_max_interpolations_ = 3;
#else
    uint32_t max_supported_interpolations_ = 0; /* OSS mode: no XeSS MFG; FSR 3 sets 1 when loaded */
    uint32_t init_max_interpolations_ = 0;
#endif
    uint32_t active_interpolated_frames_ = 0;
    uint32_t configured_intel_interpolations_ = 0;
    uint32_t present_id_counter_ = 0;

    float base_fps_ = 0.0f;
    float base_frame_ms_ = 0.0f;
    float auto_qualified_ms_ = 0.0f;
    float auto_low_cadence_ms_ = 0.0f;
    uint32_t auto_multiplier_candidate_ = 0;
    std::chrono::steady_clock::time_point auto_multiplier_since_{};
    std::chrono::steady_clock::time_point intel_multiplier_changed_at_{};
    mutable std::mutex presentation_stats_mutex_;
#if WUBAIJI_HAS_XESS3_SDK
    xefg_swapchain_present_status_t last_present_status_{};
#endif
    bool last_intel_status_valid_ = false;
    std::chrono::steady_clock::time_point present_sample_start_{};
    uint64_t present_sample_frames_ = 0;
    uint64_t total_observed_presents_ = 0;
    uint32_t last_observed_present_delta_ = 0;
    uint32_t last_dxgi_present_count_ = 0;
    bool last_dxgi_present_count_valid_ = false;
    IDXGISwapChain4* last_observed_chain_ = nullptr;
    uint64_t last_fsr3_dispatches_ = 0;
    const char* present_measurement_ = "unavailable";
    float presented_fps_ = 0.0f;
    float latency_ms_ = 0.0f;
    float last_camera_near_ = 0.05f;
    float last_camera_far_ = 4000.0f;
};

} // namespace e3d::dx12
