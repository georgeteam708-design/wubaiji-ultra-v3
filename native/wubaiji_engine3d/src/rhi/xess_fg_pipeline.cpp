#include "rhi/xess_fg_pipeline.hpp"
#include "rhi/dx12_swapchain.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <filesystem>

namespace fs = std::filesystem;

namespace e3d::dx12 {
namespace {

#if WUBAIJI_HAS_XESS3_SDK
std::string format_version(uint16_t major, uint16_t minor, uint16_t patch) {
    char buf[32] = {};
    std::snprintf(buf, sizeof(buf), "%u.%u.%u",
                  static_cast<unsigned>(major),
                  static_cast<unsigned>(minor),
                  static_cast<unsigned>(patch));
    return std::string(buf);
}

/* Convert column-major glm::mat4 to row-major float[16] required by xefg_swapchain_frame_constant_data_t. */
void store_row_major_mat4(const glm::mat4& m, float out16[16]) noexcept {
    for (int row = 0; row < 4; ++row) {
        for (int col = 0; col < 4; ++col) {
            out16[row * 4 + col] = m[col][row];
        }
    }
}
#endif

UpscaleMode upscale_mode_from_string(const std::string& s) {
    if (s == "native" || s == "none") return UpscaleMode::Native;
    if (s == "ultra_quality" || s == "xess_ultra_quality") return UpscaleMode::UltraQuality;
    if (s == "quality" || s == "xess_quality") return UpscaleMode::Quality;
    if (s == "balanced" || s == "xess_balanced") return UpscaleMode::Balanced;
    if (s == "performance" || s == "xess_performance") return UpscaleMode::Performance;
    if (s == "auto_drs" || s == "drs") return UpscaleMode::AutoDrs;
    if (s == "fsr1" || s == "fsr") return UpscaleMode::Fsr1;
    return UpscaleMode::Native;
}

const char* upscale_mode_to_string(UpscaleMode mode) {
    switch (mode) {
        case UpscaleMode::Native: return "native";
        case UpscaleMode::UltraQuality: return "ultra_quality";
        case UpscaleMode::Quality: return "quality";
        case UpscaleMode::Balanced: return "balanced";
        case UpscaleMode::Performance: return "performance";
        case UpscaleMode::AutoDrs: return "auto_drs";
        case UpscaleMode::Fsr1: return "fsr1";
    }
    return "native";
}

#if WUBAIJI_HAS_XESS3_SDK
const char* xefg_result_to_string(xefg_swapchain_result_t r) {
    switch (r) {
        case XEFG_SWAPCHAIN_RESULT_SUCCESS: return "XEFG_SWAPCHAIN_RESULT_SUCCESS";
        case XEFG_SWAPCHAIN_RESULT_WARNING_OLD_DRIVER: return "XEFG_SWAPCHAIN_RESULT_WARNING_OLD_DRIVER";
        case XEFG_SWAPCHAIN_RESULT_WARNING_TOO_FEW_FRAMES: return "XEFG_SWAPCHAIN_RESULT_WARNING_TOO_FEW_FRAMES";
        case XEFG_SWAPCHAIN_RESULT_WARNING_FRAMES_ID_MISMATCH: return "XEFG_SWAPCHAIN_RESULT_WARNING_FRAMES_ID_MISMATCH";
        case XEFG_SWAPCHAIN_RESULT_WARNING_MISSING_PRESENT_STATUS: return "XEFG_SWAPCHAIN_RESULT_WARNING_MISSING_PRESENT_STATUS";
        case XEFG_SWAPCHAIN_RESULT_WARNING_RESOURCE_SIZES_MISMATCH: return "XEFG_SWAPCHAIN_RESULT_WARNING_RESOURCE_SIZES_MISMATCH";
        case XEFG_SWAPCHAIN_RESULT_ERROR_UNSUPPORTED_DEVICE: return "XEFG_SWAPCHAIN_RESULT_ERROR_UNSUPPORTED_DEVICE";
        case XEFG_SWAPCHAIN_RESULT_ERROR_UNSUPPORTED_DRIVER: return "XEFG_SWAPCHAIN_RESULT_ERROR_UNSUPPORTED_DRIVER";
        case XEFG_SWAPCHAIN_RESULT_ERROR_UNINITIALIZED: return "XEFG_SWAPCHAIN_RESULT_ERROR_UNINITIALIZED";
        case XEFG_SWAPCHAIN_RESULT_ERROR_INVALID_ARGUMENT: return "XEFG_SWAPCHAIN_RESULT_ERROR_INVALID_ARGUMENT";
        case XEFG_SWAPCHAIN_RESULT_ERROR_DEVICE_OUT_OF_MEMORY: return "XEFG_SWAPCHAIN_RESULT_ERROR_DEVICE_OUT_OF_MEMORY";
        case XEFG_SWAPCHAIN_RESULT_ERROR_DEVICE: return "XEFG_SWAPCHAIN_RESULT_ERROR_DEVICE";
        case XEFG_SWAPCHAIN_RESULT_ERROR_NOT_IMPLEMENTED: return "XEFG_SWAPCHAIN_RESULT_ERROR_NOT_IMPLEMENTED";
        case XEFG_SWAPCHAIN_RESULT_ERROR_INVALID_CONTEXT: return "XEFG_SWAPCHAIN_RESULT_ERROR_INVALID_CONTEXT";
        case XEFG_SWAPCHAIN_RESULT_ERROR_OPERATION_IN_PROGRESS: return "XEFG_SWAPCHAIN_RESULT_ERROR_OPERATION_IN_PROGRESS";
        case XEFG_SWAPCHAIN_RESULT_ERROR_UNSUPPORTED: return "XEFG_SWAPCHAIN_RESULT_ERROR_UNSUPPORTED";
        case XEFG_SWAPCHAIN_RESULT_ERROR_CANT_LOAD_LIBRARY: return "XEFG_SWAPCHAIN_RESULT_ERROR_CANT_LOAD_LIBRARY";
        case XEFG_SWAPCHAIN_RESULT_ERROR_MISMATCH_INPUT_RESOURCES: return "XEFG_SWAPCHAIN_RESULT_ERROR_MISMATCH_INPUT_RESOURCES";
        case XEFG_SWAPCHAIN_RESULT_ERROR_INCORRECT_OUTPUT_RESOURCES: return "XEFG_SWAPCHAIN_RESULT_ERROR_INCORRECT_OUTPUT_RESOURCES";
        case XEFG_SWAPCHAIN_RESULT_ERROR_INCORRECT_INPUT_RESOURCES: return "XEFG_SWAPCHAIN_RESULT_ERROR_INCORRECT_INPUT_RESOURCES";
        case XEFG_SWAPCHAIN_RESULT_ERROR_LATENCY_REDUCTION_UNSUPPORTED: return "XEFG_SWAPCHAIN_RESULT_ERROR_LATENCY_REDUCTION_UNSUPPORTED";
        case XEFG_SWAPCHAIN_RESULT_ERROR_LATENCY_REDUCTION_FUNCTION_MISSING: return "XEFG_SWAPCHAIN_RESULT_ERROR_LATENCY_REDUCTION_FUNCTION_MISSING";
        case XEFG_SWAPCHAIN_RESULT_ERROR_HRESULT_FAILURE: return "XEFG_SWAPCHAIN_RESULT_ERROR_HRESULT_FAILURE";
        case XEFG_SWAPCHAIN_RESULT_ERROR_DXGI_INVALID_CALL: return "XEFG_SWAPCHAIN_RESULT_ERROR_DXGI_INVALID_CALL";
        case XEFG_SWAPCHAIN_RESULT_ERROR_POINTER_STILL_IN_USE: return "XEFG_SWAPCHAIN_RESULT_ERROR_POINTER_STILL_IN_USE";
        case XEFG_SWAPCHAIN_RESULT_ERROR_INVALID_DESCRIPTOR_HEAP: return "XEFG_SWAPCHAIN_RESULT_ERROR_INVALID_DESCRIPTOR_HEAP";
        case XEFG_SWAPCHAIN_RESULT_ERROR_WRONG_CALL_ORDER: return "XEFG_SWAPCHAIN_RESULT_ERROR_WRONG_CALL_ORDER";
        case XEFG_SWAPCHAIN_RESULT_ERROR_UNKNOWN: return "XEFG_SWAPCHAIN_RESULT_ERROR_UNKNOWN";
    }
    return "XEFG_SWAPCHAIN_RESULT_UNKNOWN";
}

std::vector<fs::path> build_dll_search_dirs(const std::string& optional_dll_dir) {
    std::vector<fs::path> dirs;
    if (!optional_dll_dir.empty()) {
        std::error_code ec;
        const fs::path p = path_from_utf8(optional_dll_dir);
        if (fs::is_directory(p, ec)) dirs.push_back(p);
    }

    std::error_code ec;
    const fs::path cwd = fs::current_path(ec);
    if (!ec) {
        const fs::path candidates[] = {
            cwd / "resources" / "engine3d" / "xess3",
            cwd / ".." / "resources" / "engine3d" / "xess3",
            cwd / ".." / ".." / "resources" / "engine3d" / "xess3",
        };
        for (const auto& c : candidates) {
            if (fs::is_directory(c, ec)) {
                dirs.push_back(fs::weakly_canonical(c, ec));
            }
        }
    }
    return dirs;
}

HMODULE load_dll_from_dirs(const std::vector<fs::path>& dirs, const wchar_t* dll_name, std::string& io_resolved_dir) {
    std::error_code ec;
    for (const auto& d : dirs) {
        const fs::path full = d / dll_name;
        if (fs::is_regular_file(full, ec)) {
            HMODULE mod = LoadLibraryExW(full.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
            if (mod) {
                if (io_resolved_dir.empty()) {
                    const auto utf8 = d.u8string();
                    io_resolved_dir.assign(reinterpret_cast<const char*>(utf8.data()), utf8.size());
                }
                return mod;
            }
        }
    }
    return LoadLibraryW(dll_name);
}

template <typename FnPtr>
bool bind_symbol(
    HMODULE mod,
    const char* symbol_name,
    FnPtr& out_fn,
    SymbolVerificationReport& report,
    bool count_as_intel_required = true) {
    if (count_as_intel_required) {
        ++report.total_required_intel_symbols;
    }
    if (!mod) {
        out_fn = nullptr;
        if (count_as_intel_required) {
            report.missing_symbols.emplace_back(symbol_name);
        }
        return false;
    }
    FARPROC proc = GetProcAddress(mod, symbol_name);
    out_fn = reinterpret_cast<FnPtr>(proc);
    if (out_fn) {
        if (count_as_intel_required) {
            ++report.resolved_intel_symbols;
        }
        report.hit_symbols.emplace_back(symbol_name);
        return true;
    }
    if (count_as_intel_required) {
        report.missing_symbols.emplace_back(symbol_name);
    }
    return false;
}
#endif

} // namespace

const char* frame_gen_mode_to_string(FrameGenMode mode) {
    switch (mode) {
        case FrameGenMode::Off: return "off";
        case FrameGenMode::XeSS_FG_2x: return "xess_fg_2x";
        case FrameGenMode::XeSS_MFG_3x: return "xess_mfg_3x";
        case FrameGenMode::XeSS_MFG_4x: return "xess_mfg_4x";
        case FrameGenMode::Auto120Hz: return "auto_120hz";
        case FrameGenMode::FSR3_FG_2x: return "fsr3_fg_2x";
    }
    return "off";
}

FrameGenMode frame_gen_mode_from_string(const std::string& s) {
    if (s == "off" || s == "disabled" || s == "none" || s == "1x") return FrameGenMode::Off;
    if (s == "xess_fg_2x" || s == "2x" || s == "xess_2x") return FrameGenMode::XeSS_FG_2x;
    if (s == "xess_mfg_3x" || s == "3x" || s == "mfg_3x") return FrameGenMode::XeSS_MFG_3x;
    if (s == "xess_mfg_4x" || s == "4x" || s == "mfg_4x") return FrameGenMode::XeSS_MFG_4x;
    if (s == "auto_120hz" || s == "auto" || s == "oled_120hz") return FrameGenMode::Auto120Hz;
    if (s == "fsr3_fg_2x" || s == "fsr3" || s == "fsr3_1_fg") return FrameGenMode::FSR3_FG_2x;
    return FrameGenMode::Off;
}

B390FrameGenSuite::B390FrameGenSuite() = default;

B390FrameGenSuite::~B390FrameGenSuite() {
    shutdown();
}

bool B390FrameGenSuite::load_all_dlls(const std::string& optional_dll_dir) {
    unload_all_dlls();
    sym_report_ = {};
#if WUBAIJI_HAS_XESS3_SDK
    const auto dirs = build_dll_search_dirs(optional_dll_dir);
    std::string resolved_dir;

    /* Load libxell.dll first because libxess_fg.dll links to XeLL latency reduction entry points. */
    mod_xell_ = load_dll_from_dirs(dirs, L"libxell.dll", resolved_dir);
    mod_xess_ = load_dll_from_dirs(dirs, L"libxess.dll", resolved_dir);
    mod_xess_fg_ = load_dll_from_dirs(dirs, L"libxess_fg.dll", resolved_dir);

    sym_report_.resolved_dll_dir = resolved_dir;
    sym_report_.xell_loaded = (mod_xell_ != nullptr);
    sym_report_.xess_loaded = (mod_xess_ != nullptr);
    sym_report_.xess_fg_loaded = (mod_xess_fg_ != nullptr);

    /* 1. Bind all 23 official Intel XeSS-SR v3.0.2 exports (libxess.dll) */
    bind_symbol(mod_xess_, "xessGetVersion", fn_xess_.GetVersion, sym_report_);
    bind_symbol(mod_xess_, "xessGetIntelXeFXVersion", fn_xess_.GetIntelXeFXVersion, sym_report_);
    bind_symbol(mod_xess_, "xessD3D12CreateContext", fn_xess_.D3D12CreateContext, sym_report_);
    bind_symbol(mod_xess_, "xessD3D12BuildPipelines", fn_xess_.D3D12BuildPipelines, sym_report_);
    bind_symbol(mod_xess_, "xessD3D12Init", fn_xess_.D3D12Init, sym_report_);
    bind_symbol(mod_xess_, "xessD3D12GetInitParams", fn_xess_.D3D12GetInitParams, sym_report_);
    bind_symbol(mod_xess_, "xessD3D12Execute", fn_xess_.D3D12Execute, sym_report_);
    bind_symbol(mod_xess_, "xessGetProperties", fn_xess_.GetProperties, sym_report_);
    bind_symbol(mod_xess_, "xessGetInputResolution", fn_xess_.GetInputResolution, sym_report_);
    bind_symbol(mod_xess_, "xessGetOptimalInputResolution", fn_xess_.GetOptimalInputResolution, sym_report_);
    bind_symbol(mod_xess_, "xessGetJitterScale", fn_xess_.GetJitterScale, sym_report_);
    bind_symbol(mod_xess_, "xessSetJitterScale", fn_xess_.SetJitterScale, sym_report_);
    bind_symbol(mod_xess_, "xessGetVelocityScale", fn_xess_.GetVelocityScale, sym_report_);
    bind_symbol(mod_xess_, "xessSetVelocityScale", fn_xess_.SetVelocityScale, sym_report_);
    bind_symbol(mod_xess_, "xessGetExposureMultiplier", fn_xess_.GetExposureMultiplier, sym_report_);
    bind_symbol(mod_xess_, "xessSetExposureMultiplier", fn_xess_.SetExposureMultiplier, sym_report_);
    bind_symbol(mod_xess_, "xessGetMaxResponsiveMaskValue", fn_xess_.GetMaxResponsiveMaskValue, sym_report_);
    bind_symbol(mod_xess_, "xessSetMaxResponsiveMaskValue", fn_xess_.SetMaxResponsiveMaskValue, sym_report_);
    bind_symbol(mod_xess_, "xessIsOptimalDriver", fn_xess_.IsOptimalDriver, sym_report_);
    bind_symbol(mod_xess_, "xessForceLegacyScaleFactors", fn_xess_.ForceLegacyScaleFactors, sym_report_);
    bind_symbol(mod_xess_, "xessGetPipelineBuildStatus", fn_xess_.GetPipelineBuildStatus, sym_report_);
    bind_symbol(mod_xess_, "xessSetLoggingCallback", fn_xess_.SetLoggingCallback, sym_report_);
    bind_symbol(mod_xess_, "xessDestroyContext", fn_xess_.DestroyContext, sym_report_);

    /* 2. Bind all 9 official Intel XeLL v3.0.2 exports (libxell.dll) */
    bind_symbol(mod_xell_, "xellGetVersion", fn_xell_.GetVersion, sym_report_);
    bind_symbol(mod_xell_, "xellD3D12CreateContext", fn_xell_.D3D12CreateContext, sym_report_);
    bind_symbol(mod_xell_, "xellSetSleepMode", fn_xell_.SetSleepMode, sym_report_);
    bind_symbol(mod_xell_, "xellGetSleepMode", fn_xell_.GetSleepMode, sym_report_);
    bind_symbol(mod_xell_, "xellSleep", fn_xell_.Sleep, sym_report_);
    bind_symbol(mod_xell_, "xellAddMarkerData", fn_xell_.AddMarkerData, sym_report_);
    bind_symbol(mod_xell_, "xellGetFramesReports", fn_xell_.GetFramesReports, sym_report_);
    bind_symbol(mod_xell_, "xellSetLoggingCallback", fn_xell_.SetLoggingCallback, sym_report_);
    bind_symbol(mod_xell_, "xellDestroyContext", fn_xell_.DestroyContext, sym_report_);

    /* 3. Bind all 24 official Intel XeSS-FG / MFG v3.0.2 exports (libxess_fg.dll) */
    bind_symbol(mod_xess_fg_, "xefgSwapChainGetVersion", fn_xefg_.GetVersion, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainD3D12CreateContext", fn_xefg_.D3D12CreateContext, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainSetLatencyReduction", fn_xefg_.SetLatencyReduction, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainD3D12BuildPipelines", fn_xefg_.D3D12BuildPipelines, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainGetPipelineBuildStatus", fn_xefg_.GetPipelineBuildStatus, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainGetProperties", fn_xefg_.GetProperties, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainD3D12GetProperties", fn_xefg_.D3D12GetProperties, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainD3D12InitFromSwapChain", fn_xefg_.D3D12InitFromSwapChain, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainD3D12InitFromSwapChainDesc", fn_xefg_.D3D12InitFromSwapChainDesc, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainD3D12GetSwapChainPtr", fn_xefg_.D3D12GetSwapChainPtr, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainD3D12GetInitializationParameters", fn_xefg_.D3D12GetInitializationParameters, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainSetNumInterpolatedFrames", fn_xefg_.SetNumInterpolatedFrames, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainD3D12TagFrameResource", fn_xefg_.D3D12TagFrameResource, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainTagFrameConstants", fn_xefg_.TagFrameConstants, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainD3D12SetDescriptorHeap", fn_xefg_.D3D12SetDescriptorHeap, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainD3D12UpdateExternalHeapOnResize", fn_xefg_.D3D12UpdateExternalHeapOnResize, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainSetPresentId", fn_xefg_.SetPresentId, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainSetEnabled", fn_xefg_.SetEnabled, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainGetLastPresentStatus", fn_xefg_.GetLastPresentStatus, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainSetSceneChangeThreshold", fn_xefg_.SetSceneChangeThreshold, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainSetUiCompositionState", fn_xefg_.SetUiCompositionState, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainSetLoggingCallback", fn_xefg_.SetLoggingCallback, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainEnableDebugFeature", fn_xefg_.EnableDebugFeature, sym_report_);
    bind_symbol(mod_xess_fg_, "xefgSwapChainDestroy", fn_xefg_.Destroy, sym_report_);

    /* Query live baked SDK versions directly from the loaded Intel DLLs */
    if (fn_xess_.GetVersion) {
        xess_version_t v{};
        if (fn_xess_.GetVersion(&v) == XESS_RESULT_SUCCESS) {
            sym_report_.xess_sr_version = format_version(v.major, v.minor, v.patch);
        }
    }
    if (fn_xefg_.GetVersion) {
        xefg_swapchain_version_t v{};
        if (fn_xefg_.GetVersion(&v) == XEFG_SWAPCHAIN_RESULT_SUCCESS) {
            sym_report_.xess_fg_version = format_version(v.major, v.minor, v.patch);
        }
    }
    if (fn_xell_.GetVersion) {
        xell_version_t v{};
        if (fn_xell_.GetVersion(&v) == XELL_RESULT_SUCCESS) {
            sym_report_.xell_version = format_version(v.major, v.minor, v.patch);
        }
    }

    return sym_report_.xess_loaded && sym_report_.xess_fg_loaded && sym_report_.xell_loaded &&
           (sym_report_.resolved_intel_symbols == sym_report_.total_required_intel_symbols);
#else
    (void)optional_dll_dir;
    return false;
#endif
}

void B390FrameGenSuite::unload_all_dlls() {
#if WUBAIJI_HAS_XESS3_SDK
    fn_xess_ = {};
    fn_xell_ = {};
    fn_xefg_ = {};
#endif
    if (mod_xess_fg_) { FreeLibrary(mod_xess_fg_); mod_xess_fg_ = nullptr; }
    if (mod_xess_) { FreeLibrary(mod_xess_); mod_xess_ = nullptr; }
    if (mod_xell_) { FreeLibrary(mod_xell_); mod_xell_ = nullptr; }
}

bool B390FrameGenSuite::initialize(Dx12Device* dev, const std::string& optional_dll_dir, std::string& out_error) {
    shutdown();
    load_all_dlls(optional_dll_dir);

    if (!dev) {
        gpu_profile_ = {};
        return sym_report_.xess_loaded && sym_report_.xess_fg_loaded && sym_report_.xell_loaded;
    }

    gpu_profile_ = dev->gpu_profile();
    config_.target_refresh_hz = gpu_profile_.target_refresh_hz;
    if (gpu_profile_.prefer_xess_when_available && !gpu_profile_.is_warp) {
        config_.upscale_mode = UpscaleMode::UltraQuality;
        config_.fg_mode = FrameGenMode::Auto120Hz;
        config_.xell_enabled = true;
        config_.reactive_mask_enabled = true;
    }

    if (!gpu_profile_.is_warp && dev->device()) {
#if WUBAIJI_HAS_XESS3_SDK
        init_xell_context(dev->device());

        /* Probe XeSS-FG context & query hardware maxSupportedInterpolations (e.g. 3 => 4x MFG on Xe3 B390) */
        if (fn_xefg_.D3D12CreateContext && fn_xefg_.GetProperties) {
            xefg_swapchain_handle_t probe_ctx = nullptr;
            if (fn_xefg_.D3D12CreateContext(dev->device(), &probe_ctx) == XEFG_SWAPCHAIN_RESULT_SUCCESS && probe_ctx) {
                xefg_swapchain_properties_t props{};
                if (fn_xefg_.GetProperties(probe_ctx, &props) == XEFG_SWAPCHAIN_RESULT_SUCCESS &&
                    props.maxSupportedInterpolations >= 1) {
                    max_supported_interpolations_ = props.maxSupportedInterpolations;
                }
                if (fn_xefg_.Destroy) {
                    fn_xefg_.Destroy(probe_ctx);
                }
            }
        }
#endif
    }

    out_error.clear();
    return true;
}

void B390FrameGenSuite::shutdown() {
    destroy_proxy_swapchain();
    fsr3_preview_.shutdown();
    fsr3_preview_proxy_ = false;
    fsr3_preview_error_.clear();
    fsr3_runtime_path_.clear();
#if WUBAIJI_HAS_XESS3_SDK
    if (xell_ctx_ && fn_xell_.DestroyContext) {
        fn_xell_.DestroyContext(xell_ctx_);
    }
    xell_ctx_ = nullptr;
#endif
    xell_runtime_active_ = false;
    xell_sleep_applied_ = false;
    fsr3_runtime_active_ = false;
#if WUBAIJI_HAS_XESS3_SDK
    max_supported_interpolations_ = 3;
    init_max_interpolations_ = 3;
#else
    max_supported_interpolations_ = 0;
    init_max_interpolations_ = 0;
#endif
    base_fps_ = 0.0f;
    base_frame_ms_ = 0.0f;
    auto_qualified_ms_ = 0.0f;
    auto_low_cadence_ms_ = 0.0f;
    auto_multiplier_candidate_ = 0;
    auto_multiplier_since_ = {};
    {
        std::scoped_lock lock(presentation_stats_mutex_);
#if WUBAIJI_HAS_XESS3_SDK
        last_present_status_ = {};
#endif
        last_intel_status_valid_ = false;
        present_sample_start_ = {};
        present_sample_frames_ = 0;
        total_observed_presents_ = 0;
        last_observed_present_delta_ = 0;
        last_dxgi_present_count_ = 0;
        last_dxgi_present_count_valid_ = false;
        last_observed_chain_ = nullptr;
        last_fsr3_dispatches_ = 0;
        present_measurement_ = "unavailable";
        presented_fps_ = 0.0f;
        latency_ms_ = 0.0f;
    }
    unload_all_dlls();
}

bool B390FrameGenSuite::init_xell_context(ID3D12Device* device) {
#if WUBAIJI_HAS_XESS3_SDK
    if (!device || !fn_xell_.D3D12CreateContext) return false;
    if (xell_ctx_) return true;
    const xell_result_t res = fn_xell_.D3D12CreateContext(device, &xell_ctx_);
    if (res != XELL_RESULT_SUCCESS || !xell_ctx_) {
        xell_ctx_ = nullptr;
        return false;
    }
    sync_xell_sleep_mode();
    return true;
#else
    (void)device;
    return false;
#endif
}

bool B390FrameGenSuite::sync_xell_sleep_mode() {
#if WUBAIJI_HAS_XESS3_SDK
    /* XeLL is active only when user explicitly turns on Low Latency OR when XeSS-FG is actively generating frames. */
    const bool want_xell = config_.xell_enabled || fg_runtime_enabled_;
    if (!xell_ctx_ || !fn_xell_.SetSleepMode) {
        xell_runtime_active_ = false;
        return false;
    }
    xell_sleep_params_t params{};
    params.bLowLatencyMode = want_xell ? 1u : 0u;
    params.bLowLatencyBoost = (want_xell && config_.xell_boost) ? 1u : 0u;
    params.minimumIntervalUs = (config_.xell_max_fps > 0)
                                   ? static_cast<uint32_t>(1000000u / std::clamp(config_.xell_max_fps, 15u, 1000u))
                                   : 0u;
    if (xell_sleep_applied_ && params.bLowLatencyMode == applied_xell_sleep_.bLowLatencyMode &&
        params.bLowLatencyBoost == applied_xell_sleep_.bLowLatencyBoost &&
        params.minimumIntervalUs == applied_xell_sleep_.minimumIntervalUs) {
        return true;
    }
    const xell_result_t r = fn_xell_.SetSleepMode(xell_ctx_, &params);
    xell_sleep_applied_ = r == XELL_RESULT_SUCCESS;
    if (xell_sleep_applied_) applied_xell_sleep_ = params;
    xell_runtime_active_ = xell_sleep_applied_ && want_xell;
    return r == XELL_RESULT_SUCCESS;
#else
    xell_runtime_active_ = false;
    return false;
#endif
}

uint32_t B390FrameGenSuite::build_xefg_init_flags() const {
#if WUBAIJI_HAS_XESS3_SDK
    uint32_t flags = XEFG_SWAPCHAIN_INIT_FLAG_NONE;
    if (config_.inverted_depth) flags |= XEFG_SWAPCHAIN_INIT_FLAG_INVERTED_DEPTH;
    if (config_.ndc_velocity) flags |= XEFG_SWAPCHAIN_INIT_FLAG_USE_NDC_VELOCITY;
    if (config_.jittered_mv) flags |= XEFG_SWAPCHAIN_INIT_FLAG_JITTERED_MV;
    return flags;
#else
    return 0u;
#endif
}

bool B390FrameGenSuite::ensure_external_heaps(ID3D12Device* device, uint64_t buf_bytes, uint64_t tex_bytes) {
    if (!device) return false;
    if (buf_bytes > fg_buffer_heap_size_) {
        fg_buffer_heap_.Reset();
        D3D12_HEAP_DESC hd{};
        hd.SizeInBytes = buf_bytes;
        hd.Alignment = D3D12_DEFAULT_RESOURCE_PLACEMENT_ALIGNMENT;
        hd.Flags = D3D12_HEAP_FLAG_ALLOW_ONLY_BUFFERS;
        hd.Properties.Type = D3D12_HEAP_TYPE_DEFAULT;
        if (FAILED(device->CreateHeap(&hd, IID_PPV_ARGS(&fg_buffer_heap_)))) {
            fg_buffer_heap_size_ = 0;
            return false;
        }
        fg_buffer_heap_size_ = buf_bytes;
    }
    if (tex_bytes > fg_texture_heap_size_) {
        fg_texture_heap_.Reset();
        D3D12_HEAP_DESC hd{};
        hd.SizeInBytes = tex_bytes;
        hd.Alignment = D3D12_DEFAULT_RESOURCE_PLACEMENT_ALIGNMENT;
        hd.Flags = D3D12_HEAP_FLAG_DENY_BUFFERS | D3D12_HEAP_FLAG_DENY_RT_DS_TEXTURES;
        hd.Properties.Type = D3D12_HEAP_TYPE_DEFAULT;
        if (FAILED(device->CreateHeap(&hd, IID_PPV_ARGS(&fg_texture_heap_)))) {
            fg_texture_heap_size_ = 0;
            return false;
        }
        fg_texture_heap_size_ = tex_bytes;
    }
    return true;
}

bool B390FrameGenSuite::init_proxy_swapchain_from_desc(
    Dx12Device& dev,
    HWND hwnd,
    const DXGI_SWAP_CHAIN_DESC1& desc,
    ComPtr<IDXGISwapChain4>& out_proxy_swapchain,
    std::string& out_error) {
    destroy_proxy_swapchain();
#if WUBAIJI_HAS_XESS3_SDK

    if (!fn_xefg_.D3D12CreateContext || !fn_xefg_.D3D12InitFromSwapChainDesc || !fn_xefg_.D3D12GetSwapChainPtr) {
        out_error = "XeSS-FG v3.0.2 DLL functions not loaded";
        return false;
    }
    if ((desc.Format != DXGI_FORMAT_R8G8B8A8_UNORM && desc.Format != DXGI_FORMAT_R10G10B10A2_UNORM) ||
        !fn_xefg_.SetLatencyReduction ||
        (!xell_ctx_ && !init_xell_context(dev.device()))) {
        out_error = "XeSS-FG preview requires an SDR or HDR10 output and a XeLL latency context";
        return false;
    }

    /* Step 1: Create XeSS-FG context */
    xefg_swapchain_result_t r = fn_xefg_.D3D12CreateContext(dev.device(), &xefg_ctx_);
    if (r != XEFG_SWAPCHAIN_RESULT_SUCCESS || !xefg_ctx_) {
        out_error = std::string("xefgSwapChainD3D12CreateContext failed: ") + xefg_result_to_string(r);
        xefg_ctx_ = nullptr;
        return false;
    }

    /* Step 2: Bind XeLL context for latency reduction */
    if (xell_ctx_ && fn_xefg_.SetLatencyReduction) {
        r = fn_xefg_.SetLatencyReduction(xefg_ctx_, xell_ctx_);
        if (r != XEFG_SWAPCHAIN_RESULT_SUCCESS) {
            out_error = std::string("xefgSwapChainSetLatencyReduction failed: ") + xefg_result_to_string(r);
            destroy_proxy_swapchain();
            return false;
        }
    }

    const uint32_t init_flags = build_xefg_init_flags();

    /* Step 3: Build DX12 pipelines BEFORE InitFromSwapChainDesc (mandatory v3.0.2 call order!) */
    if (fn_xefg_.D3D12BuildPipelines) {
        r = fn_xefg_.D3D12BuildPipelines(xefg_ctx_, nullptr, 1u, init_flags);
        if (r < XEFG_SWAPCHAIN_RESULT_SUCCESS) {
            out_error = std::string("xefgSwapChainD3D12BuildPipelines failed: ") + xefg_result_to_string(r);
            destroy_proxy_swapchain();
            return false;
        }
    }

    /* Step 4: Prepare init params with maximum supported interpolated frames (up to 4x MFG) */
    xefg_swapchain_d3d12_init_params_t params{};
    params.pApplicationSwapChain = nullptr;
    params.initFlags = init_flags;
    params.maxInterpolatedFrames = XEFG_SWAPCHAIN_USE_MAX_SUPPORTED_INTERPOLATED_FRAMES;
    params.creationNodeMask = 1;
    params.visibleNodeMask = 1;
    params.uiMode = config_.ui_mode;

    if (fn_xefg_.D3D12GetProperties) {
        if (fn_xefg_.D3D12GetProperties(xefg_ctx_, &params, desc.Width, desc.Height, desc.Format, &xefg_props_) ==
            XEFG_SWAPCHAIN_RESULT_SUCCESS) {
            if (xefg_props_.maxSupportedInterpolations >= 1) {
                max_supported_interpolations_ = xefg_props_.maxSupportedInterpolations;
            }
            if (ensure_external_heaps(dev.device(), xefg_props_.tempBufferHeapSize, xefg_props_.tempTextureHeapSize)) {
                params.pTempBufferHeap = fg_buffer_heap_.Get();
                params.pTempTextureHeap = fg_texture_heap_.Get();
            }
        }
    }

    /* Step 5: Initialize proxy swapchain from DXGI_SWAP_CHAIN_DESC1 */
    r = fn_xefg_.D3D12InitFromSwapChainDesc(
        xefg_ctx_, hwnd, &desc, nullptr, dev.queue(), dev.factory(), &params);
    if (r < XEFG_SWAPCHAIN_RESULT_SUCCESS) {
        out_error = std::string("xefgSwapChainD3D12InitFromSwapChainDesc failed: ") + xefg_result_to_string(r);
        destroy_proxy_swapchain();
        return false;
    }

    /* Step 6: Retrieve proxy IDXGISwapChain4 pointer */
    out_proxy_swapchain.Reset();
    r = fn_xefg_.D3D12GetSwapChainPtr(
        xefg_ctx_, __uuidof(IDXGISwapChain4), reinterpret_cast<void**>(out_proxy_swapchain.GetAddressOf()));
    if (r < XEFG_SWAPCHAIN_RESULT_SUCCESS || !out_proxy_swapchain) {
        out_error = std::string("xefgSwapChainD3D12GetSwapChainPtr failed: ") + xefg_result_to_string(r);
        destroy_proxy_swapchain();
        return false;
    }

    if (fn_xefg_.D3D12GetInitializationParameters) {
        xefg_swapchain_d3d12_init_params_t applied{};
        if (fn_xefg_.D3D12GetInitializationParameters(xefg_ctx_, &applied) == XEFG_SWAPCHAIN_RESULT_SUCCESS &&
            applied.maxInterpolatedFrames >= 1) {
            init_max_interpolations_ = applied.maxInterpolatedFrames;
            max_supported_interpolations_ = std::max(max_supported_interpolations_, applied.maxInterpolatedFrames);
        }
    }

    if (fn_xefg_.SetSceneChangeThreshold) {
        fn_xefg_.SetSceneChangeThreshold(xefg_ctx_, std::clamp(config_.scene_change_threshold, 0.0f, 1.0f));
    }
    if (fn_xefg_.SetUiCompositionState) {
        fn_xefg_.SetUiCompositionState(
            xefg_ctx_,
            config_.ui_composition_enabled
                ? XEFG_SWAPCHAIN_UI_COMPOSITION_STATE_ENABLED
                : XEFG_SWAPCHAIN_UI_COMPOSITION_STATE_DISABLED);
    }

    proxy_swapchain_initialized_ = true;
    force_reset_history_next_frame_ = true;
    sync_xefg_enable_and_multiplier();
    sync_xell_sleep_mode();
    return true;
#else
    (void)dev;
    (void)hwnd;
    (void)desc;
    (void)out_proxy_swapchain;
    out_error = "Intel XeSS 3 SDK not bundled in OSS build";
    return false;
#endif
}

bool B390FrameGenSuite::init_proxy_swapchain_from_existing(
    Dx12Device& dev,
    ComPtr<IDXGISwapChain4>& inout_swapchain,
    std::string& out_error) {
    destroy_proxy_swapchain();
#if WUBAIJI_HAS_XESS3_SDK

    if (!inout_swapchain) {
        out_error = "Application swapchain is null";
        return false;
    }
    if (!fn_xefg_.D3D12CreateContext || !fn_xefg_.D3D12InitFromSwapChain || !fn_xefg_.D3D12GetSwapChainPtr) {
        out_error = "XeSS-FG v3.0.2 DLL functions not loaded";
        return false;
    }
    DXGI_SWAP_CHAIN_DESC1 sc_desc{};
    if (FAILED(inout_swapchain->GetDesc1(&sc_desc)) ||
        (sc_desc.Format != DXGI_FORMAT_R8G8B8A8_UNORM && sc_desc.Format != DXGI_FORMAT_R10G10B10A2_UNORM) ||
        !fn_xefg_.SetLatencyReduction || (!xell_ctx_ && !init_xell_context(dev.device()))) {
        out_error = "XeSS-FG preview requires an SDR or HDR10 output and a XeLL latency context";
        return false;
    }

    xefg_swapchain_result_t r = fn_xefg_.D3D12CreateContext(dev.device(), &xefg_ctx_);
    if (r != XEFG_SWAPCHAIN_RESULT_SUCCESS || !xefg_ctx_) {
        out_error = std::string("xefgSwapChainD3D12CreateContext failed: ") + xefg_result_to_string(r);
        xefg_ctx_ = nullptr;
        return false;
    }

    r = fn_xefg_.SetLatencyReduction(xefg_ctx_, xell_ctx_);
    if (r != XEFG_SWAPCHAIN_RESULT_SUCCESS) {
        out_error = std::string("xefgSwapChainSetLatencyReduction failed: ") + xefg_result_to_string(r);
        destroy_proxy_swapchain();
        return false;
    }

    const uint32_t init_flags = build_xefg_init_flags();
    if (fn_xefg_.D3D12BuildPipelines) {
        r = fn_xefg_.D3D12BuildPipelines(xefg_ctx_, nullptr, 1u, init_flags);
        if (r < XEFG_SWAPCHAIN_RESULT_SUCCESS) {
            out_error = std::string("xefgSwapChainD3D12BuildPipelines failed: ") + xefg_result_to_string(r);
            destroy_proxy_swapchain();
            return false;
        }
    }

    xefg_swapchain_d3d12_init_params_t params{};
    params.initFlags = init_flags;
    params.maxInterpolatedFrames = XEFG_SWAPCHAIN_USE_MAX_SUPPORTED_INTERPOLATED_FRAMES;
    params.creationNodeMask = 1;
    params.visibleNodeMask = 1;
    params.uiMode = config_.ui_mode;

    if (fn_xefg_.D3D12GetProperties) {
        if (fn_xefg_.D3D12GetProperties(xefg_ctx_, &params, sc_desc.Width, sc_desc.Height, sc_desc.Format, &xefg_props_) ==
            XEFG_SWAPCHAIN_RESULT_SUCCESS) {
            if (xefg_props_.maxSupportedInterpolations >= 1) {
                max_supported_interpolations_ = xefg_props_.maxSupportedInterpolations;
            }
            if (ensure_external_heaps(dev.device(), xefg_props_.tempBufferHeapSize, xefg_props_.tempTextureHeapSize)) {
                params.pTempBufferHeap = fg_buffer_heap_.Get();
                params.pTempTextureHeap = fg_texture_heap_.Get();
            }
        }
    }

    /* Detach application swapchain ownership to XeSS-FG as required by v3.0.2 specification */
    params.pApplicationSwapChain = inout_swapchain.Detach();
    r = fn_xefg_.D3D12InitFromSwapChain(xefg_ctx_, dev.queue(), &params);
    if (r < XEFG_SWAPCHAIN_RESULT_SUCCESS) {
        out_error = std::string("xefgSwapChainD3D12InitFromSwapChain failed: ") + xefg_result_to_string(r);
        destroy_proxy_swapchain();
        return false;
    }

    r = fn_xefg_.D3D12GetSwapChainPtr(
        xefg_ctx_, __uuidof(IDXGISwapChain4), reinterpret_cast<void**>(inout_swapchain.GetAddressOf()));
    if (r < XEFG_SWAPCHAIN_RESULT_SUCCESS || !inout_swapchain) {
        out_error = std::string("xefgSwapChainD3D12GetSwapChainPtr failed: ") + xefg_result_to_string(r);
        destroy_proxy_swapchain();
        return false;
    }

    if (fn_xefg_.D3D12GetInitializationParameters) {
        xefg_swapchain_d3d12_init_params_t applied{};
        if (fn_xefg_.D3D12GetInitializationParameters(xefg_ctx_, &applied) == XEFG_SWAPCHAIN_RESULT_SUCCESS &&
            applied.maxInterpolatedFrames >= 1) {
            init_max_interpolations_ = applied.maxInterpolatedFrames;
        }
    }

    if (fn_xefg_.SetSceneChangeThreshold) {
        fn_xefg_.SetSceneChangeThreshold(xefg_ctx_, std::clamp(config_.scene_change_threshold, 0.0f, 1.0f));
    }
    if (fn_xefg_.SetUiCompositionState) {
        fn_xefg_.SetUiCompositionState(xefg_ctx_, config_.ui_composition_enabled
            ? XEFG_SWAPCHAIN_UI_COMPOSITION_STATE_ENABLED : XEFG_SWAPCHAIN_UI_COMPOSITION_STATE_DISABLED);
    }
    proxy_swapchain_initialized_ = true;
    force_reset_history_next_frame_ = true;
    sync_xefg_enable_and_multiplier();
    sync_xell_sleep_mode();
    return true;
#else
    (void)dev;
    (void)inout_swapchain;
    out_error = "Intel XeSS 3 SDK not bundled in OSS build";
    return false;
#endif
}

bool B390FrameGenSuite::resize_proxy_swapchain(
    Dx12Device& dev,
    IDXGISwapChain4* proxy_swapchain,
    uint32_t buffer_count,
    uint32_t width,
    uint32_t height,
    DXGI_FORMAT format,
    UINT swapchain_flags,
    std::string& out_error) {
    if (!proxy_swapchain) {
        out_error = "Proxy swapchain is null";
        return false;
    }
#if WUBAIJI_HAS_XESS3_SDK
    if (proxy_swapchain_initialized_ && xefg_ctx_ && fn_xefg_.D3D12GetProperties && fn_xefg_.D3D12UpdateExternalHeapOnResize) {
        xefg_swapchain_properties_t new_props{};
        if (fn_xefg_.D3D12GetProperties(xefg_ctx_, nullptr, width, height, format, &new_props) ==
            XEFG_SWAPCHAIN_RESULT_SUCCESS) {
            xefg_props_ = new_props;
            if (ensure_external_heaps(dev.device(), new_props.tempBufferHeapSize, new_props.tempTextureHeapSize)) {
                fn_xefg_.D3D12UpdateExternalHeapOnResize(
                    xefg_ctx_, fg_buffer_heap_.Get(), 0u, fg_texture_heap_.Get(), 0u);
            }
        }
    }
#else
    (void)dev;
#endif
    const HRESULT hr = proxy_swapchain->ResizeBuffers(buffer_count, width, height, format, swapchain_flags);
    if (FAILED(hr)) {
        out_error = hr_to_string(hr, "XeSS-FG Proxy SwapChain ResizeBuffers");
        return false;
    }
    force_reset_history_next_frame_ = true;
    return true;
}

void B390FrameGenSuite::destroy_proxy_swapchain() {
    const bool had_proxy = proxy_swapchain_initialized_;
#if WUBAIJI_HAS_XESS3_SDK
    if (xefg_ctx_ && fn_xefg_.Destroy) {
        fn_xefg_.Destroy(xefg_ctx_);
    }
    xefg_ctx_ = nullptr;
#endif
    proxy_swapchain_initialized_ = false;
    fg_runtime_enabled_ = false;
    active_interpolated_frames_ = 0;
    configured_intel_interpolations_ = 0;
    intel_multiplier_changed_at_ = {};
    fg_buffer_heap_.Reset();
    fg_texture_heap_.Reset();
    fg_buffer_heap_size_ = 0;
    fg_texture_heap_size_ = 0;
    if (had_proxy) {
        sync_xell_sleep_mode();
        std::scoped_lock lock(presentation_stats_mutex_);
        last_observed_chain_ = nullptr;
        last_intel_status_valid_ = false;
    }
}

bool B390FrameGenSuite::load_fsr3_preview_runtime(const fs::path& dll, std::string& error) {
    if (fsr3_preview_proxy_) {
        error = "Release the active AMD FidelityFX proxy before loading its runtime";
        return false;
    }
    fsr3_runtime_path_ = dll;
    sym_report_.fsr3_fg_loaded = fsr3_preview_.load(dll, error);
    fsr3_preview_error_ = error;
    if (sym_report_.fsr3_fg_loaded) {
        if (!fsr3_preview_.version().empty()) {
            sym_report_.fsr3_fg_version = fsr3_preview_.version();
        }
        if (max_supported_interpolations_ < 1u) {
            max_supported_interpolations_ = 1u;
        }
        if (init_max_interpolations_ < 1u) {
            init_max_interpolations_ = 1u;
        }
    }
    return sym_report_.fsr3_fg_loaded;
}

bool B390FrameGenSuite::wants_fsr3_preview(const Dx12SwapChain& swapchain) const {
    if (!permits_preview_proxy() || swapchain.is_headless() || gpu_profile_.is_warp ||
        !sym_report_.fsr3_fg_loaded || !fsr3_preview_error_.empty()) {
        return false;
    }
    const auto mode = config_.fg_mode;
    const bool explicit_intel = mode == FrameGenMode::XeSS_FG_2x || mode == FrameGenMode::XeSS_MFG_3x ||
        mode == FrameGenMode::XeSS_MFG_4x;
    if ((explicit_intel || mode == FrameGenMode::Auto120Hz) && has_xess_fg_dll() && gpu_profile_.is_intel) return false;
    return config_.fg_mode == FrameGenMode::FSR3_FG_2x || swapchain.is_hdr_active() ||
           !has_xess_fg_dll() || !gpu_profile_.is_intel;
}

bool B390FrameGenSuite::permits_preview_proxy() const noexcept {
    if (config_.fg_mode == FrameGenMode::Off) return false;
    if (config_.fg_mode != FrameGenMode::Auto120Hz || config_.force_enable_fg) return true;
    if (proxy_swapchain_initialized_) return true;
    const auto target = static_cast<float>(std::max(60u, config_.target_refresh_hz));
    return auto_qualified_ms_ >= 300.0f && !auto_paused_ && base_fps_ < target * 0.94f;
}

bool B390FrameGenSuite::init_fsr3_preview(Dx12Device& dev, Dx12SwapChain& swapchain, std::string& error) {
    error.clear();
    if (fsr3_preview_proxy_) return true;
    if (!wants_fsr3_preview(swapchain) || proxy_swapchain_initialized_ || !swapchain.raw()) {
        error = "AMD FidelityFX preview requires an ordinary window swap chain";
        return false;
    }
    DXGI_SWAP_CHAIN_DESC1 desc{};
    const HRESULT desc_result = swapchain.raw()->GetDesc1(&desc);
    if (FAILED(desc_result)) {
        error = hr_to_string(desc_result, "Get DXGI swap-chain configuration");
        fsr3_preview_error_ = error;
        return false;
    }
    const bool hdr = swapchain.is_hdr_active();
    const auto& monitor = swapchain.hdr_info();
    const float peak = hdr ? std::max(80.0f, monitor.max_nits) : 80.0f;
    const float black = hdr ? std::clamp(monitor.min_nits, 0.0f, peak - 1.0f) : 0.0f;
    if (!fsr3_preview_.load(fsr3_runtime_path_, error) ||
        !fsr3_preview_.initialize(dev.device(), {desc.Width, desc.Height, desc.Width, desc.Height, desc.Format,
                                 hdr ? Fsr3ColorEncoding::ScRgb : Fsr3ColorEncoding::Srgb, black, peak, true}, error)) {
        fsr3_preview_error_ = error;
        fsr3_preview_.shutdown();
        return false;
    }
    dev.wait_idle();
    swapchain.detach_raw().Reset();
    ComPtr<IDXGISwapChain4> proxy;
    if (!fsr3_preview_.create_proxy_for_hwnd(swapchain.window(), dev.factory(), dev.queue(), desc,
                                            nullptr, proxy, error) ||
        !swapchain.adopt_proxy_swapchain(dev, std::move(proxy), error, false)) {
        swapchain.detach_raw().Reset();
        fsr3_preview_.shutdown();
        std::string restore_error;
        if (!swapchain.restore_native(dev, restore_error)) error += "; also failed to restore DXGI: " + restore_error;
        fsr3_preview_error_ = error;
        return false;
    }
    sym_report_.fsr3_fg_version = fsr3_preview_.version();
    fsr3_preview_proxy_ = true;
    {
        std::scoped_lock lock(presentation_stats_mutex_);
        last_observed_chain_ = nullptr;
        last_dxgi_present_count_valid_ = false;
        present_sample_start_ = {};
        last_fsr3_dispatches_ = 0;
    }
    sync_xefg_enable_and_multiplier();
    return true;
}

bool B390FrameGenSuite::release_fsr3_preview(Dx12Device& dev, Dx12SwapChain& swapchain,
                                          bool restore_native, std::string& error) {
    error.clear();
    if (!fsr3_preview_proxy_) return true;
    dev.wait_idle();
    std::string wait_error;
    fsr3_preview_.disable_proxy(wait_error);
    fsr3_preview_.wait_proxy(wait_error);
    swapchain.detach_raw().Reset();
    fsr3_preview_.shutdown();
    fsr3_preview_proxy_ = false;
    fsr3_runtime_active_ = false;
    sync_xefg_enable_and_multiplier();
    {
        std::scoped_lock lock(presentation_stats_mutex_);
        last_observed_chain_ = nullptr;
    }
    return !restore_native || swapchain.restore_native(dev, error);
}

bool B390FrameGenSuite::prepare_fsr3_preview(ID3D12GraphicsCommandList* cmd, uint32_t present_id,
                                          const FrameGenResourceInputs& res, const FrameGenConstantInputs& c,
                                          std::string& error) {
    error.clear();
    if (!fsr3_preview_proxy_) return true;
    if (!fsr3_runtime_active_) return fsr3_preview_.disable_proxy(error);
    Fsr3FrameGenerationFrame frame{};
    frame.color = {res.hudless_color, res.hudless_color_state};
    frame.depth = {res.depth, res.depth_state};
    frame.motion = {res.motion_vectors, res.motion_vectors_state};
    frame.render_width = res.depth_width;
    frame.render_height = res.depth_height;
    frame.frame_id = present_id;
    frame.view_matrix = c.view_matrix;
    frame.jitter_x = c.jitter_offset_x;
    frame.jitter_y = c.jitter_offset_y;
    frame.camera_near = c.camera_near;
    frame.camera_far = c.camera_far;
    frame.camera_fov_vertical_rad = c.camera_fov_vertical_rad;
    frame.frame_time_ms = c.frame_render_time_ms;
    frame.reset = c.reset_history;
    if (fsr3_preview_.prepare_proxy(cmd, frame, error)) return true;
    std::string ignored;
    fsr3_preview_.disable_proxy(ignored);
    fsr3_preview_error_ = error;
    fsr3_runtime_active_ = false;
    active_interpolated_frames_ = 0;
    effective_fg_mode_ = FrameGenMode::Off;
    return false;
}

uint32_t B390FrameGenSuite::compute_desired_interpolated_frames(FrameGenMode& mode) const {
    mode = FrameGenMode::Off;
    const bool may_override_pause = config_.force_enable_fg &&
        (auto_pause_reason_ == "low_base_fps_anti_ghosting" || auto_pause_reason_ == "awaiting_base_cadence");
    if (config_.fg_mode == FrameGenMode::Off || (auto_paused_ && !may_override_pause)) return 0;
    const float target = static_cast<float>(std::max(60u, config_.target_refresh_hz));
    const bool auto_mode = config_.fg_mode == FrameGenMode::Auto120Hz;
    const float auto_min_fps = std::max(15.0f, config_.min_base_fps_threshold);
    if (auto_mode && !config_.force_enable_fg && base_fps_ < auto_min_fps &&
        !fg_runtime_enabled_ && !fsr3_runtime_active_) return 0;
    if (auto_mode && base_fps_ >= target * 0.94f) return 0;
    if (fsr3_preview_proxy_ && fsr3_preview_error_.empty()) {
        mode = FrameGenMode::FSR3_FG_2x;
        return 1;
    }
#if WUBAIJI_HAS_XESS3_SDK
    if (!proxy_swapchain_initialized_ || !xefg_ctx_ || config_.fg_mode == FrameGenMode::FSR3_FG_2x) return 0;

    uint32_t requested = 1;
    // Choose the interpolated cadence closest to the display rate. Excess
    // generated frames consume queue capacity even when the monitor cannot show them.
    if (config_.fg_mode == FrameGenMode::XeSS_MFG_4x ||
        (auto_mode && base_fps_ * 3.5f < target)) {
        requested = 3;
    } else if (config_.fg_mode == FrameGenMode::XeSS_MFG_3x ||
               (auto_mode && base_fps_ * 2.5f < target)) {
        requested = 2;
    }

    const uint32_t supported = std::min(init_max_interpolations_, max_supported_interpolations_);
    const uint32_t interpolations = std::min(requested, std::clamp(supported, 1u, 3u));
    mode = interpolations == 3 ? FrameGenMode::XeSS_MFG_4x :
           interpolations == 2 ? FrameGenMode::XeSS_MFG_3x : FrameGenMode::XeSS_FG_2x;
    return interpolations;
#else
    return 0;
#endif
}

bool B390FrameGenSuite::sync_xefg_enable_and_multiplier(FrameGenPolicyTiming* timing) {
#if WUBAIJI_HAS_XESS3_SDK
    using Clock = std::chrono::steady_clock;
    const auto elapsed_ms = [](Clock::time_point since) {
        return std::chrono::duration<float, std::milli>(Clock::now() - since).count();
    };
    FrameGenMode mode;
    uint32_t desired = compute_desired_interpolated_frames(mode);
    const bool want_intel = desired > 0 && mode != FrameGenMode::FSR3_FG_2x;
    if (want_intel && (!xell_ctx_ || !fn_xefg_.SetNumInterpolatedFrames || !fn_xefg_.SetEnabled)) {
        return false;
    }
    if (want_intel && configured_intel_interpolations_ != 0 && config_.fg_mode == FrameGenMode::Auto120Hz &&
        desired != configured_intel_interpolations_) {
        // The SDK can compile shaders and reallocate resources for a change.
        // Resume with the configured multiplier and require a sustained change.
        const auto now = Clock::now();
        if (auto_multiplier_candidate_ != desired) {
            auto_multiplier_candidate_ = desired;
            auto_multiplier_since_ = now;
        }
        if (now - auto_multiplier_since_ < std::chrono::milliseconds(200) ||
            now - intel_multiplier_changed_at_ < std::chrono::seconds(1)) {
            desired = configured_intel_interpolations_;
            mode = desired == 3 ? FrameGenMode::XeSS_MFG_4x :
                   desired == 2 ? FrameGenMode::XeSS_MFG_3x : FrameGenMode::XeSS_FG_2x;
        }
    } else {
        auto_multiplier_candidate_ = 0;
    }
    if (want_intel && desired != configured_intel_interpolations_) {
        const auto began = timing ? Clock::now() : Clock::time_point{};
        const auto result = fn_xefg_.SetNumInterpolatedFrames(xefg_ctx_, desired);
        if (timing) timing->intel_multiplier_ms = elapsed_ms(began);
        if (result < XEFG_SWAPCHAIN_RESULT_SUCCESS) return false;
        configured_intel_interpolations_ = desired;
        intel_multiplier_changed_at_ = Clock::now();
    }
    const auto enable = [&](uint32_t requested) {
        const auto began = timing ? Clock::now() : Clock::time_point{};
        const auto result = fn_xefg_.SetEnabled(xefg_ctx_, requested);
        if (timing) timing->intel_enable_ms = elapsed_ms(began);
        return result;
    };
    if (fg_runtime_enabled_ != want_intel) {
        if (want_intel) {
            fg_runtime_enabled_ = true;
            if (!sync_xell_sleep_mode() ||
                enable(1u) < XEFG_SWAPCHAIN_RESULT_SUCCESS) {
                fg_runtime_enabled_ = false;
                return false;
            }
            force_reset_history_next_frame_ = true;
        } else {
            if (xefg_ctx_ && fn_xefg_.SetEnabled) enable(0u);
            fg_runtime_enabled_ = false;
        }
    }
#else
    (void)timing;
    FrameGenMode mode;
    const uint32_t desired = compute_desired_interpolated_frames(mode);
    fg_runtime_enabled_ = false;
#endif
    fsr3_runtime_active_ = desired > 0 && mode == FrameGenMode::FSR3_FG_2x;
    if (fsr3_preview_proxy_ && !fsr3_runtime_active_) {
        std::string error;
        if (!fsr3_preview_.disable_proxy(error)) fsr3_preview_error_ = error;
    }
    effective_fg_mode_ = mode;
    active_interpolated_frames_ = desired;
    return true;
}

void B390FrameGenSuite::evaluate_frame_policy(
    float recent_base_frame_ms,
    bool is_cad_mode,
    bool is_offline_export,
    bool requires_exact_transparency,
    FrameGenPolicyTiming* timing) {
    const bool valid_interval = recent_base_frame_ms > 0.05f && std::isfinite(recent_base_frame_ms);
    if (valid_interval) {
        const float frame_ms = std::clamp(recent_base_frame_ms, 1.0f, 1000.0f);
        base_frame_ms_ = base_frame_ms_ > 0.0f ? base_frame_ms_ * 0.85f + frame_ms * 0.15f : frame_ms;
        base_fps_ = 1000.0f / base_frame_ms_;
    }

    const bool automatic = config_.fg_mode == FrameGenMode::Auto120Hz;
    bool pause = false;
    std::string reason;
    if (config_.auto_pause_in_offline_export && is_offline_export) {
        pause = true;
        reason = "offline_export_deterministic";
    } else if (config_.auto_pause_in_cad_mode && is_cad_mode) {
        pause = true;
        reason = "cad_blueprint_precision_mode";
    } else if (automatic && requires_exact_transparency && !config_.reactive_mask_enabled) {
        auto_qualified_ms_ = 0.0f;
        auto_low_cadence_ms_ = 0.0f;
        pause = true;
        reason = "transparent_effects_exact";
    } else {
        const float low_thresh = std::max(15.0f, config_.min_base_fps_threshold);
        const float resume_thresh = low_thresh + 3.0f;
        const bool paused_for_low_fps = auto_paused_ && auto_pause_reason_ == "low_base_fps_anti_ghosting";
        const bool low_fps = base_fps_ < (paused_for_low_fps ? resume_thresh : low_thresh);
        if (automatic && valid_interval) {
            // Qualify persistent low cadence instead of treating one stall as
            // enough to reset and restart the interpolation history.
            auto_low_cadence_ms_ = low_fps
                ? std::min(180.0f, auto_low_cadence_ms_ + std::min(50.0f, recent_base_frame_ms)) : 0.0f;
            if (low_fps && (!is_fg_active() || auto_low_cadence_ms_ >= 180.0f || base_fps_ < 15.0f))
                auto_qualified_ms_ = 0.0f;
            if (!low_fps) auto_qualified_ms_ = std::min(300.0f, auto_qualified_ms_ + recent_base_frame_ms);
        }
        const bool pause_for_low = low_fps && (!automatic || !is_fg_active() ||
            auto_low_cadence_ms_ >= 180.0f || base_fps_ < 15.0f);
        if ((automatic || base_fps_ > 0.0f) && pause_for_low) {
            pause = true;
            reason = base_fps_ > 0.0f ? "low_base_fps_anti_ghosting" : "awaiting_base_cadence";
        } else if (automatic && auto_qualified_ms_ < 300.0f) {
            pause = true;
            reason = "awaiting_base_cadence";
        }
    }

    const bool prev_paused = auto_paused_;
    auto_paused_ = pause;
    auto_pause_reason_ = reason;
    if (prev_paused && !auto_paused_) {
        force_reset_history_next_frame_ = true;
    }

    sync_xefg_enable_and_multiplier(timing);
    sync_xell_sleep_mode();
}

void B390FrameGenSuite::on_input_sample(uint32_t present_id) {
#if WUBAIJI_HAS_XESS3_SDK
    if (!xell_runtime_active_ || !xell_ctx_ || !fn_xell_.AddMarkerData) return;
    fn_xell_.AddMarkerData(xell_ctx_, present_id, XELL_INPUT_SAMPLE);
#else
    (void)present_id;
#endif
}

void B390FrameGenSuite::begin_simulation(uint32_t present_id) {
#if WUBAIJI_HAS_XESS3_SDK
    if (!xell_runtime_active_ || !xell_ctx_) return;
    if (fn_xell_.Sleep) {
        fn_xell_.Sleep(xell_ctx_, present_id);
    }
    if (fn_xell_.AddMarkerData) {
        fn_xell_.AddMarkerData(xell_ctx_, present_id, XELL_SIMULATION_START);
    }
#else
    (void)present_id;
#endif
}

void B390FrameGenSuite::end_simulation(uint32_t present_id) {
#if WUBAIJI_HAS_XESS3_SDK
    if (!xell_runtime_active_ || !xell_ctx_ || !fn_xell_.AddMarkerData) return;
    fn_xell_.AddMarkerData(xell_ctx_, present_id, XELL_SIMULATION_END);
#else
    (void)present_id;
#endif
}

void B390FrameGenSuite::begin_render_submit(uint32_t present_id) {
#if WUBAIJI_HAS_XESS3_SDK
    if (!xell_runtime_active_ || !xell_ctx_ || !fn_xell_.AddMarkerData) return;
    fn_xell_.AddMarkerData(xell_ctx_, present_id, XELL_RENDERSUBMIT_START);
#else
    (void)present_id;
#endif
}

void B390FrameGenSuite::end_render_submit(uint32_t present_id) {
#if WUBAIJI_HAS_XESS3_SDK
    if (!xell_runtime_active_ || !xell_ctx_ || !fn_xell_.AddMarkerData) return;
    fn_xell_.AddMarkerData(xell_ctx_, present_id, XELL_RENDERSUBMIT_END);
#else
    (void)present_id;
#endif
}

void B390FrameGenSuite::begin_present(uint32_t present_id) {
#if WUBAIJI_HAS_XESS3_SDK
    if (!xell_runtime_active_ || !xell_ctx_ || !fn_xell_.AddMarkerData) return;
    fn_xell_.AddMarkerData(xell_ctx_, present_id, XELL_PRESENT_START);
#else
    (void)present_id;
#endif
}

void B390FrameGenSuite::end_present(uint32_t present_id) {
#if WUBAIJI_HAS_XESS3_SDK
    if (xell_runtime_active_ && xell_ctx_ && fn_xell_.AddMarkerData) {
        fn_xell_.AddMarkerData(xell_ctx_, present_id, XELL_PRESENT_END);
        if (present_id % 16u == 0) poll_xell_latency_report();
    }
#else
    (void)present_id;
#endif
}

void B390FrameGenSuite::poll_xell_latency_report() {
#if WUBAIJI_HAS_XESS3_SDK
    if (!xell_ctx_ || !fn_xell_.GetFramesReports) return;
    std::memset(xell_reports_.data(), 0, sizeof(xell_reports_));
    if (fn_xell_.GetFramesReports(xell_ctx_, xell_reports_.data()) != XELL_RESULT_SUCCESS) return;

    double sum_ms = 0.0;
    uint32_t valid_count = 0;
    for (const auto& rep : xell_reports_) {
        if (rep.m_frame_id == 0 || rep.m_present_end_ts <= rep.m_sim_start_ts || rep.m_sim_start_ts == 0) {
            continue;
        }
        const double span_ms = static_cast<double>(rep.m_present_end_ts - rep.m_sim_start_ts) * 1e-6;
        if (span_ms > 0.05 && span_ms < 250.0) {
            sum_ms += span_ms;
            ++valid_count;
        }
    }
    if (valid_count > 0) {
        std::scoped_lock lock(presentation_stats_mutex_);
        latency_ms_ = static_cast<float>(sum_ms / static_cast<double>(valid_count));
    }
#endif
}

void B390FrameGenSuite::observe_preview_present(const Dx12SwapChain& swapchain, bool submitted) {
    auto* chain = swapchain.raw();
    if (!submitted || swapchain.is_headless() || !chain) return;
    constexpr auto interval = std::chrono::milliseconds(250);
    const auto now = std::chrono::steady_clock::now();
    if (fsr3_preview_proxy_) {
        {
            std::scoped_lock lock(presentation_stats_mutex_);
            if (last_observed_chain_ == chain && now - present_sample_start_ < interval) return;
        }
        uint32_t count = 0;
        const bool valid = swapchain.actual_present_count(count);
        const auto sampled_at = std::chrono::steady_clock::now();
        std::scoped_lock lock(presentation_stats_mutex_);
        const bool has_baseline = last_observed_chain_ == chain && last_dxgi_present_count_valid_;
        last_observed_chain_ = chain;
        last_intel_status_valid_ = false;
        last_observed_present_delta_ = 0;
        last_fsr3_dispatches_ = fsr3_preview_.proxy_interpolations();
        present_measurement_ = valid ? "dxgi_last_present_count" : "unavailable";
        presented_fps_ = 0.0f;
        if (valid && has_baseline) {
            const uint32_t frames = count - last_dxgi_present_count_;
            const float seconds = std::chrono::duration<float>(sampled_at - present_sample_start_).count();
            total_observed_presents_ += frames;
            if (seconds > 0.0f) presented_fps_ = static_cast<float>(frames) / seconds;
        }
        last_dxgi_present_count_ = count;
        last_dxgi_present_count_valid_ = valid;
        present_sample_start_ = sampled_at;
        return;
    }

    const bool intel = proxy_swapchain_initialized_;
#if WUBAIJI_HAS_XESS3_SDK
    xefg_swapchain_present_status_t status{};
    const bool intel_valid = intel && xefg_ctx_ && fn_xefg_.GetLastPresentStatus &&
        fn_xefg_.GetLastPresentStatus(xefg_ctx_, &status) == XEFG_SWAPCHAIN_RESULT_SUCCESS;
    std::scoped_lock lock(presentation_stats_mutex_);
    const bool same_chain = last_observed_chain_ == chain;
    last_observed_chain_ = chain;
    last_intel_status_valid_ = intel_valid;
    last_present_status_ = status;
    // Ordinary DXGI has exactly one submitted frame per successful application Present.
    last_observed_present_delta_ = intel ? (intel_valid ? status.framesPresented : 0) : 1;
#else
    const bool intel_valid = false;
    std::scoped_lock lock(presentation_stats_mutex_);
    const bool same_chain = last_observed_chain_ == chain;
    last_observed_chain_ = chain;
    last_intel_status_valid_ = false;
    last_observed_present_delta_ = intel ? 0 : 1;
#endif
    present_measurement_ = intel ? (intel_valid ? "intel_sdk_last_present" : "unavailable") : "dxgi_present_success";
    total_observed_presents_ += last_observed_present_delta_;
    if (present_sample_start_ == std::chrono::steady_clock::time_point{} || !same_chain) {
        present_sample_start_ = now;
        present_sample_frames_ = 0;
        presented_fps_ = 0.0f;
        return;
    }
    present_sample_frames_ += last_observed_present_delta_;
    if (now - present_sample_start_ >= interval) {
        const float seconds = std::chrono::duration<float>(now - present_sample_start_).count();
        presented_fps_ = static_cast<float>(present_sample_frames_) / seconds;
        present_sample_start_ = now;
        present_sample_frames_ = 0;
    }
}

float B390FrameGenSuite::presented_fps() const {
    std::scoped_lock lock(presentation_stats_mutex_);
    return presented_fps_;
}

float B390FrameGenSuite::latency_ms() const {
    std::scoped_lock lock(presentation_stats_mutex_);
    return latency_ms_;
}

bool B390FrameGenSuite::tag_frame_resources(
    ID3D12GraphicsCommandList* cmd,
    uint32_t present_id,
    const FrameGenResourceInputs& res) {
#if WUBAIJI_HAS_XESS3_SDK
    if (!fg_runtime_enabled_ || !proxy_swapchain_initialized_ || !xefg_ctx_ || !fn_xefg_.D3D12TagFrameResource) {
        return false;
    }

    ID3D12CommandList* cmd_for_tag = (res.validity == XEFG_SWAPCHAIN_RV_ONLY_NOW) ? cmd : nullptr;
    bool all_ok = true;

    /* 1. HUD-less Scene Color */
    if (res.hudless_color && res.hudless_width > 0 && res.hudless_height > 0) {
        xefg_swapchain_d3d12_resource_data_t tag{};
        tag.type = XEFG_SWAPCHAIN_RES_HUDLESS_COLOR;
        tag.validity = res.validity;
        tag.resourceBase = {0, 0};
        tag.resourceSize = {res.hudless_width, res.hudless_height};
        tag.pResource = res.hudless_color;
        tag.incomingState = res.hudless_color_state;
        all_ok = (fn_xefg_.D3D12TagFrameResource(xefg_ctx_, cmd_for_tag, present_id, &tag) >= XEFG_SWAPCHAIN_RESULT_SUCCESS) && all_ok;
    }

    /* 2. Motion Vectors (R16G16_FLOAT) */
    if (res.motion_vectors && res.mv_width > 0 && res.mv_height > 0) {
        xefg_swapchain_d3d12_resource_data_t tag{};
        tag.type = XEFG_SWAPCHAIN_RES_MOTION_VECTOR;
        tag.validity = res.validity;
        tag.resourceBase = {0, 0};
        tag.resourceSize = {res.mv_width, res.mv_height};
        tag.pResource = res.motion_vectors;
        tag.incomingState = res.motion_vectors_state;
        all_ok = (fn_xefg_.D3D12TagFrameResource(xefg_ctx_, cmd_for_tag, present_id, &tag) >= XEFG_SWAPCHAIN_RESULT_SUCCESS) && all_ok;
    }

    /* 3. Scene Depth (D32_FLOAT / R32_TYPELESS) */
    if (res.depth && res.depth_width > 0 && res.depth_height > 0) {
        xefg_swapchain_d3d12_resource_data_t tag{};
        tag.type = XEFG_SWAPCHAIN_RES_DEPTH;
        tag.validity = res.validity;
        tag.resourceBase = {0, 0};
        tag.resourceSize = {res.depth_width, res.depth_height};
        tag.pResource = res.depth;
        tag.incomingState = res.depth_state;
        all_ok = (fn_xefg_.D3D12TagFrameResource(xefg_ctx_, cmd_for_tag, present_id, &tag) >= XEFG_SWAPCHAIN_RESULT_SUCCESS) && all_ok;
    }

    /* 4. Optional Crisp UI / HUD Overlay texture */
    if (res.ui_overlay && res.ui_width > 0 && res.ui_height > 0) {
        xefg_swapchain_d3d12_resource_data_t tag{};
        tag.type = XEFG_SWAPCHAIN_RES_UI;
        tag.validity = res.validity;
        tag.resourceBase = {0, 0};
        tag.resourceSize = {res.ui_width, res.ui_height};
        tag.pResource = res.ui_overlay;
        tag.incomingState = res.ui_overlay_state;
        all_ok = (fn_xefg_.D3D12TagFrameResource(xefg_ctx_, cmd_for_tag, present_id, &tag) >= XEFG_SWAPCHAIN_RESULT_SUCCESS) && all_ok;
    }

    /* 5. Optional Backbuffer interpolation sub-rect */
    if (res.backbuffer && res.backbuffer_width > 0 && res.backbuffer_height > 0) {
        xefg_swapchain_d3d12_resource_data_t tag{};
        tag.type = XEFG_SWAPCHAIN_RES_BACKBUFFER;
        tag.validity = res.validity;
        tag.resourceBase = {0, 0};
        tag.resourceSize = {res.backbuffer_width, res.backbuffer_height};
        tag.pResource = res.backbuffer;
        tag.incomingState = D3D12_RESOURCE_STATE_PRESENT;
        all_ok = (fn_xefg_.D3D12TagFrameResource(xefg_ctx_, nullptr, present_id, &tag) >= XEFG_SWAPCHAIN_RESULT_SUCCESS) && all_ok;
    }

    return all_ok;
#else
    (void)cmd;
    (void)present_id;
    (void)res;
    return false;
#endif
}

bool B390FrameGenSuite::tag_frame_constants(
    uint32_t present_id,
    const FrameGenConstantInputs& c) {
    last_camera_near_ = c.camera_near;
    last_camera_far_ = c.camera_far;

#if WUBAIJI_HAS_XESS3_SDK
    if (!fg_runtime_enabled_ || !proxy_swapchain_initialized_ || !xefg_ctx_ || !fn_xefg_.TagFrameConstants) {
        return false;
    }

    xefg_swapchain_frame_constant_data_t fc{};
    store_row_major_mat4(c.view_matrix, fc.viewMatrix);
    store_row_major_mat4(c.projection_matrix, fc.projectionMatrix);
    fc.jitterOffsetX = std::clamp(c.jitter_offset_x, -0.5f, 0.5f);
    fc.jitterOffsetY = std::clamp(c.jitter_offset_y, -0.5f, 0.5f);
    fc.motionVectorScaleX = c.motion_vector_scale_x;
    fc.motionVectorScaleY = c.motion_vector_scale_y;
    fc.resetHistory = (c.reset_history || force_reset_history_next_frame_) ? 1u : 0u;
    fc.frameRenderTime = std::max(0.1f, c.frame_render_time_ms);

    force_reset_history_next_frame_ = false;
    return fn_xefg_.TagFrameConstants(xefg_ctx_, present_id, &fc) >= XEFG_SWAPCHAIN_RESULT_SUCCESS;
#else
    (void)present_id;
    return false;
#endif
}

bool B390FrameGenSuite::prepare_present(uint32_t present_id) {
#if WUBAIJI_HAS_XESS3_SDK
    if (!fg_runtime_enabled_ || !proxy_swapchain_initialized_ || !xefg_ctx_ || !fn_xefg_.SetPresentId) {
        return false;
    }
    return fn_xefg_.SetPresentId(xefg_ctx_, present_id) >= XEFG_SWAPCHAIN_RESULT_SUCCESS;
#else
    (void)present_id;
    return false;
#endif
}

void B390FrameGenSuite::set_config(const B390FrameGenConfig& cfg) {
    const bool mode_changed = (cfg.fg_mode != config_.fg_mode);
#if WUBAIJI_HAS_XESS3_SDK
    const bool thresh_changed = (std::abs(cfg.scene_change_threshold - config_.scene_change_threshold) > 1e-4f);
    const bool ui_changed = (cfg.ui_composition_enabled != config_.ui_composition_enabled);
#endif

    config_ = cfg;
    if (mode_changed) {
        auto_qualified_ms_ = 0.0f;
        auto_low_cadence_ms_ = 0.0f;
        auto_multiplier_candidate_ = 0;
        force_reset_history_next_frame_ = true;
        if (sym_report_.fsr3_fg_loaded) fsr3_preview_error_.clear();
        if (fsr3_preview_proxy_) fsr3_preview_.reset_history();
    }
#if WUBAIJI_HAS_XESS3_SDK
    if (proxy_swapchain_initialized_ && xefg_ctx_) {
        if (thresh_changed && fn_xefg_.SetSceneChangeThreshold) {
            fn_xefg_.SetSceneChangeThreshold(xefg_ctx_, std::clamp(config_.scene_change_threshold, 0.0f, 1.0f));
        }
        if (ui_changed && fn_xefg_.SetUiCompositionState) {
            fn_xefg_.SetUiCompositionState(
                xefg_ctx_,
                config_.ui_composition_enabled
                    ? XEFG_SWAPCHAIN_UI_COMPOSITION_STATE_ENABLED
                    : XEFG_SWAPCHAIN_UI_COMPOSITION_STATE_DISABLED);
        }
    }
#endif
    sync_xefg_enable_and_multiplier();
    sync_xell_sleep_mode();
}

bool B390FrameGenSuite::apply_config_json(const nlohmann::json& j, std::string& out_error) {
    if (!j.is_object()) {
        out_error = "B390 config payload must be a JSON object";
        return false;
    }
    B390FrameGenConfig next = config_;

    if (j.contains("fg_mode") && j["fg_mode"].is_string()) {
        next.fg_mode = frame_gen_mode_from_string(j["fg_mode"].get<std::string>());
    }
    if (j.contains("upscale_mode") && j["upscale_mode"].is_string()) {
        next.upscale_mode = upscale_mode_from_string(j["upscale_mode"].get<std::string>());
    }
    if (j.contains("rcas_sharpness") && j["rcas_sharpness"].is_number()) {
        next.rcas_sharpness = std::clamp(j["rcas_sharpness"].get<float>(), 0.0f, 2.0f);
    }
    if (j.contains("xell_enabled") && j["xell_enabled"].is_boolean()) {
        next.xell_enabled = j["xell_enabled"].get<bool>();
    }
    if (j.contains("xell_boost") && j["xell_boost"].is_boolean()) {
        next.xell_boost = j["xell_boost"].get<bool>();
    }
    if (j.contains("xell_max_fps") && j["xell_max_fps"].is_number_integer()) {
        next.xell_max_fps = static_cast<uint32_t>(std::max(0, j["xell_max_fps"].get<int>()));
    }
    if (j.contains("reactive_mask_enabled") && j["reactive_mask_enabled"].is_boolean()) {
        next.reactive_mask_enabled = j["reactive_mask_enabled"].get<bool>();
    }
    if (j.contains("responsive_mask_max") && j["responsive_mask_max"].is_number()) {
        next.responsive_mask_max = std::clamp(j["responsive_mask_max"].get<float>(), 0.0f, 1.0f);
    }
    if (j.contains("scene_change_threshold") && j["scene_change_threshold"].is_number()) {
        next.scene_change_threshold = std::clamp(j["scene_change_threshold"].get<float>(), 0.0f, 1.0f);
    }
    if (j.contains("min_base_fps_threshold") && j["min_base_fps_threshold"].is_number()) {
        next.min_base_fps_threshold = std::clamp(j["min_base_fps_threshold"].get<float>(), 15.0f, 120.0f);
    }
    if (j.contains("auto_pause_in_cad_mode") && j["auto_pause_in_cad_mode"].is_boolean()) {
        next.auto_pause_in_cad_mode = j["auto_pause_in_cad_mode"].get<bool>();
    }
    if (j.contains("auto_pause_in_offline_export") && j["auto_pause_in_offline_export"].is_boolean()) {
        next.auto_pause_in_offline_export = j["auto_pause_in_offline_export"].get<bool>();
    }
    if (j.contains("force_enable_fg") && j["force_enable_fg"].is_boolean()) {
        next.force_enable_fg = j["force_enable_fg"].get<bool>();
    }
    if (j.contains("half_res_reflection") && j["half_res_reflection"].is_boolean()) {
        next.half_res_reflection = j["half_res_reflection"].get<bool>();
    }
    if (j.contains("half_res_froxel") && j["half_res_froxel"].is_boolean()) {
        next.half_res_froxel = j["half_res_froxel"].get<bool>();
    }
    if (j.contains("half_res_bloom") && j["half_res_bloom"].is_boolean()) {
        next.half_res_bloom = j["half_res_bloom"].get<bool>();
    }
    if (j.contains("target_refresh_hz") && j["target_refresh_hz"].is_number_integer()) {
        next.target_refresh_hz = static_cast<uint32_t>(std::clamp(j["target_refresh_hz"].get<int>(), 30, 360));
    }
    if (j.contains("ui_composition_enabled") && j["ui_composition_enabled"].is_boolean()) {
        next.ui_composition_enabled = j["ui_composition_enabled"].get<bool>();
    }

    set_config(next);
    out_error.clear();
    return true;
}

bool B390FrameGenSuite::apply_config_json_str(const std::string& json_utf8, std::string& out_error) {
    try {
        const auto j = nlohmann::json::parse(json_utf8);
        return apply_config_json(j, out_error);
    } catch (const std::exception& ex) {
        out_error = std::string("Invalid B390 config JSON: ") + ex.what();
        return false;
    }
}

nlohmann::json B390FrameGenSuite::to_json() const {
    std::scoped_lock lock(presentation_stats_mutex_);
    return nlohmann::json{
        {"xess_sr_version", sym_report_.xess_sr_version.empty() ? "unavailable" : sym_report_.xess_sr_version},
        {"xess_fg_version", sym_report_.xess_fg_version.empty() ? "unavailable" : sym_report_.xess_fg_version},
        {"xell_version", sym_report_.xell_version.empty() ? "unavailable" : sym_report_.xell_version},
        {"fsr3_fg_version", sym_report_.fsr3_fg_version.empty() ? "unavailable" : sym_report_.fsr3_fg_version},
        {"fg_mode", frame_gen_mode_to_string(effective_fg_mode_)},
        {"requested_fg_mode", frame_gen_mode_to_string(config_.fg_mode)},
        {"upscale_mode", upscale_mode_to_string(config_.upscale_mode)},
        {"rcas_sharpness", config_.rcas_sharpness},
        {"fg_active", is_fg_active()},
        {"xell_active", xell_runtime_active_},
        {"xell_enabled", config_.xell_enabled},
        {"xell_boost", config_.xell_boost},
        {"xell_max_fps", config_.xell_max_fps},
        {"base_fps", std::round(base_fps_ * 10.0f) / 10.0f},
        {"presented_fps", std::round(presented_fps_ * 10.0f) / 10.0f},
        {"latency_ms", std::round(latency_ms_ * 100.0f) / 100.0f},
        {"present_measurement", present_measurement_},
        {"observed_presents", total_observed_presents_},
        {"fsr3_sdk_interpolation_dispatches", last_fsr3_dispatches_},
        {"fsr3_async_preview", fsr3_preview_proxy_ && fsr3_preview_.proxy_uses_async()},
        {"fsr3_preview_error", fsr3_preview_error_},
        {"dll_status", {
            {"libxess", sym_report_.xess_loaded},
            {"libxess_fg", sym_report_.xess_fg_loaded},
            {"libxell", sym_report_.xell_loaded},
            {"fsr3_fg", sym_report_.fsr3_fg_loaded},
            {"all_intel_loaded", sym_report_.xess_loaded && sym_report_.xess_fg_loaded && sym_report_.xell_loaded},
            {"symbol_hits", sym_report_.resolved_intel_symbols},
            {"symbol_total", sym_report_.total_required_intel_symbols},
            {"dll_dir", sym_report_.resolved_dll_dir}
        }},
        {"b390_xmx_detected", gpu_profile_.is_arc_xe3_b390 || gpu_profile_.has_xmx_expected},
        {"is_arc_xe3_b390", gpu_profile_.is_arc_xe3_b390},
        {"adapter_name", gpu_profile_.adapter_name},
        {"uma_l0_active", gpu_profile_.prefer_zero_copy_l0_upload},
        {"reactive_mask_enabled", config_.reactive_mask_enabled},
        {"responsive_mask_max", config_.responsive_mask_max},
        {"scene_change_threshold", config_.scene_change_threshold},
        {"min_base_fps_threshold", config_.min_base_fps_threshold},
        {"force_enable_fg", config_.force_enable_fg},
        {"auto_paused", auto_paused_},
        {"auto_pause_reason", auto_pause_reason_},
        {"half_res_reflection", config_.half_res_reflection},
        {"half_res_froxel", config_.half_res_froxel},
        {"half_res_bloom", config_.half_res_bloom},
        {"target_refresh_hz", config_.target_refresh_hz},
        {"max_supported_interpolations", max_supported_interpolations_},
        {"active_interpolated_frames", active_interpolated_frames_},
        {"last_present_frames", last_observed_present_delta_},
#if WUBAIJI_HAS_XESS3_SDK
        {"last_present_result", last_intel_status_valid_ ?
                                xefg_result_to_string(last_present_status_.frameGenResult) : "unavailable"}
#else
        {"last_present_result", "unavailable"}
#endif
    };
}

std::string B390FrameGenSuite::to_json_string() const {
    return to_json().dump();
}

} // namespace e3d::dx12
