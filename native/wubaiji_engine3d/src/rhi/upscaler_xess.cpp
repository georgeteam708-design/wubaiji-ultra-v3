#include "rhi/upscaler_xess.hpp"

#ifndef WUBAIJI_HAS_XESS3_SDK
#  if __has_include("xess/xess.h") || __has_include("../../third_party/xess3/inc/xess/xess.h")
#    define WUBAIJI_HAS_XESS3_SDK 1
#  else
#    define WUBAIJI_HAS_XESS3_SDK 0
#  endif
#endif

#if WUBAIJI_HAS_XESS3_SDK
#  if __has_include("xess/xess.h")
#    include "xess/xess.h"
#    include "xess/xess_d3d12.h"
#  else
#    include "../../third_party/xess3/inc/xess/xess.h"
#    include "../../third_party/xess3/inc/xess/xess_d3d12.h"
#  endif
#endif

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <filesystem>

namespace fs = std::filesystem;

namespace e3d::dx12 {
namespace {

#if WUBAIJI_HAS_XESS3_SDK
constexpr xess_result_t kXessResultSuccess = XESS_RESULT_SUCCESS;
#endif
constexpr float kUltraQualityPlusFallbackScale = 0.77f;
constexpr uint32_t kNativeDrsTier = 0;
constexpr uint32_t kHighDrsTier = 1;
constexpr uint32_t kFloorDrsTier = 2;
constexpr float kHighDrsScale = 0.85f;

#if WUBAIJI_HAS_XESS3_SDK
using FnGetVersion = decltype(&xessGetVersion);
using FnCreateContext = decltype(&xessD3D12CreateContext);
using FnDestroyContext = decltype(&xessDestroyContext);
using FnInit = decltype(&xessD3D12Init);
using FnExecute = decltype(&xessD3D12Execute);
using FnGetInputRes = decltype(&xessGetInputResolution);
using FnGetOptimalInputRes = decltype(&xessGetOptimalInputResolution);
using FnSetVelocityScale = decltype(&xessSetVelocityScale);
using FnSetResponsiveMaskLimit = decltype(&xessSetMaxResponsiveMaskValue);

xess_quality_settings_t to_xess_quality(UpscaleMode mode) {
    switch (mode) {
        case UpscaleMode::Native: return XESS_QUALITY_SETTING_AA;
        case UpscaleMode::UltraQuality: return XESS_QUALITY_SETTING_ULTRA_QUALITY_PLUS;
        case UpscaleMode::Quality: return XESS_QUALITY_SETTING_QUALITY;
        case UpscaleMode::Balanced: return XESS_QUALITY_SETTING_BALANCED;
        case UpscaleMode::Performance: return XESS_QUALITY_SETTING_PERFORMANCE;
        case UpscaleMode::AutoDrs: return XESS_QUALITY_SETTING_ULTRA_QUALITY_PLUS;
        case UpscaleMode::Fsr1: return XESS_QUALITY_SETTING_ULTRA_QUALITY;
    }
    return XESS_QUALITY_SETTING_QUALITY;
}
#endif

float mode_scale_factor(UpscaleMode mode) {
    switch (mode) {
        case UpscaleMode::Native: return 1.0f;
        case UpscaleMode::UltraQuality: return kUltraQualityPlusFallbackScale;
        case UpscaleMode::Quality: return 0.67f;
        case UpscaleMode::Balanced: return 0.59f;
        case UpscaleMode::Performance: return 0.50f;
        case UpscaleMode::AutoDrs: return kUltraQualityPlusFallbackScale;
        case UpscaleMode::Fsr1: return 0.77f;
    }
    return 1.0f;
}

HMODULE try_load_dll(const std::string& dir, const wchar_t* filename) {
    const std::array<std::string, 2> candidates = {
        dir,
        "resources/engine3d/xess3",
    };
    for (const auto& d : candidates) {
        if (d.empty()) continue;
        std::error_code ec;
        const fs::path full = fs::u8path(d) / filename;
        if (fs::is_regular_file(full, ec)) {
            if (HMODULE mod = LoadLibraryW(full.c_str())) return mod;
        }
    }
    return LoadLibraryW(filename);
}

} // namespace

IntelUpscalerManager::~IntelUpscalerManager() {
    shutdown();
}

bool IntelUpscalerManager::try_load_xess_dlls(const std::string& optional_dll_dir) {
#if WUBAIJI_HAS_XESS3_SDK
    xess_module_ = try_load_dll(optional_dll_dir, L"libxess.dll");
    xess_fg_module_ = try_load_dll(optional_dll_dir, L"libxess_fg.dll");
    xell_module_ = try_load_dll(optional_dll_dir, L"libxell.dll");
    status_.xess_dll_found = (xess_module_ != nullptr);
    status_.xess_fg_dll_found = (xess_fg_module_ != nullptr);
    status_.xell_dll_found = (xell_module_ != nullptr);

    if (!xess_module_) return false;
    fn_get_version_ = reinterpret_cast<void*>(GetProcAddress(xess_module_, "xessGetVersion"));
    fn_d3d12_create_context_ = reinterpret_cast<void*>(GetProcAddress(xess_module_, "xessD3D12CreateContext"));
    fn_d3d12_init_ = reinterpret_cast<void*>(GetProcAddress(xess_module_, "xessD3D12Init"));
    fn_d3d12_execute_ = reinterpret_cast<void*>(GetProcAddress(xess_module_, "xessD3D12Execute"));
    fn_destroy_context_ = reinterpret_cast<void*>(GetProcAddress(xess_module_, "xessDestroyContext"));
    fn_get_input_res_ = reinterpret_cast<void*>(GetProcAddress(xess_module_, "xessGetInputResolution"));
    fn_get_optimal_input_res_ = reinterpret_cast<void*>(GetProcAddress(xess_module_, "xessGetOptimalInputResolution"));
    fn_set_velocity_scale_ = reinterpret_cast<void*>(GetProcAddress(xess_module_, "xessSetVelocityScale"));
    fn_set_responsive_mask_limit_ = reinterpret_cast<void*>(GetProcAddress(xess_module_, "xessSetMaxResponsiveMaskValue"));

    if (fn_get_version_) {
        xess_version_t ver{};
        if (reinterpret_cast<FnGetVersion>(fn_get_version_)(&ver) == kXessResultSuccess) {
            char buf[32];
            std::snprintf(buf, sizeof(buf), "%u.%u.%u", ver.major, ver.minor, ver.patch);
            status_.xess_version = buf;
        }
    }
    return fn_d3d12_create_context_ && fn_d3d12_init_ && fn_d3d12_execute_ && fn_destroy_context_ &&
        fn_set_velocity_scale_;
#else
    (void)optional_dll_dir;
    (void)&try_load_dll;
    return false;
#endif
}

void IntelUpscalerManager::initialize(Dx12Device& dev, const std::string& optional_dll_dir) {
    shutdown();
#if WUBAIJI_HAS_XESS3_SDK
    if (!dev.gpu_profile().is_warp && try_load_xess_dlls(optional_dll_dir)) {
        auto create_fn = reinterpret_cast<FnCreateContext>(fn_d3d12_create_context_);
        if (create_fn(dev.device(), reinterpret_cast<xess_context_handle_t*>(&xess_context_)) != kXessResultSuccess) {
            xess_context_ = nullptr;
        }
    }
    if (dev.gpu_profile().prefer_xess_when_available && xess_context_) {
        status_.mode = UpscaleMode::UltraQuality;
        drs_tier_index_ = kFloorDrsTier;
    } else {
        drs_tier_index_ = kNativeDrsTier;
    }
#else
    (void)dev;
    (void)optional_dll_dir;
    drs_tier_index_ = kNativeDrsTier;
#endif
}

void IntelUpscalerManager::shutdown() {
#if WUBAIJI_HAS_XESS3_SDK
    if (xess_context_ && fn_destroy_context_) {
        reinterpret_cast<FnDestroyContext>(fn_destroy_context_)(static_cast<xess_context_handle_t>(xess_context_));
    }
#endif
    xess_context_ = nullptr;
    fn_set_responsive_mask_limit_ = nullptr;
    status_ = {};
    last_xess_w_ = last_xess_h_ = 0;
    last_xess_quality_ = -1;
    xess_optimal_input_ = {};
    xess_high_drs_input_ = {};
    applied_responsive_mask_limit_.reset();
    xess_history_invalid_ = true;
    drs_over_budget_streak_ = drs_under_budget_streak_ = drs_cooldown_frames_ = 0;
    if (xess_module_) { FreeLibrary(xess_module_); xess_module_ = nullptr; }
    if (xess_fg_module_) { FreeLibrary(xess_fg_module_); xess_fg_module_ = nullptr; }
    if (xell_module_) { FreeLibrary(xell_module_); xell_module_ = nullptr; }
}

void IntelUpscalerManager::set_mode(UpscaleMode mode) {
    if (status_.mode == mode) return;
    status_.mode = mode;
    drs_over_budget_streak_ = drs_under_budget_streak_ = drs_cooldown_frames_ = 0;
}

void IntelUpscalerManager::set_manual_scale(float scale) {
    manual_scale_ = std::clamp(scale, 0.50f, 1.0f);
}

void IntelUpscalerManager::set_sharpness(float sharpness) {
    status_.rcas_sharpness = std::clamp(sharpness, 0.0f, 2.0f);
}

void IntelUpscalerManager::apply_responsive_mask_limit(float limit) {
#if WUBAIJI_HAS_XESS3_SDK
    if (status_.backend != ActiveUpscalerBackend::IntelXeSS || !status_.xess_initialized ||
        !last_xess_responsive_mask_enabled_ || !fn_set_responsive_mask_limit_) return;
    const float clamped = std::clamp(limit, 0.0f, 1.0f);
    if (applied_responsive_mask_limit_ == clamped) return;
    const auto set_limit = reinterpret_cast<FnSetResponsiveMaskLimit>(fn_set_responsive_mask_limit_);
    if (set_limit(static_cast<xess_context_handle_t>(xess_context_), clamped) == kXessResultSuccess) {
        applied_responsive_mask_limit_ = clamped;
    }
#else
    (void)limit;
#endif
}

bool IntelUpscalerManager::configure_xess_context(Dx12Device& dev, uint32_t out_w, uint32_t out_h, int xess_quality) {
#if WUBAIJI_HAS_XESS3_SDK
    const bool resolution_changed = last_xess_w_ != out_w || last_xess_h_ != out_h || last_xess_quality_ != xess_quality;
    if (!resolution_changed && last_xess_responsive_mask_enabled_ == responsive_mask_enabled_) {
        return status_.xess_initialized;
    }
    if (resolution_changed) {
        last_xess_w_ = out_w;
        last_xess_h_ = out_h;
        last_xess_quality_ = xess_quality;
        query_xess_input_sizes(out_w, out_h, xess_quality);
    }
    last_xess_responsive_mask_enabled_ = responsive_mask_enabled_;
    status_.xess_initialized = false;
    // The SDK can reinitialize the same context handle with new output parameters.
    applied_responsive_mask_limit_.reset();
    xess_history_invalid_ = true;
    if (!xess_optimal_input_.width) return false;

    dev.wait_idle();
    xess_d3d12_init_params_t params{};
    params.outputResolution = {out_w, out_h};
    params.qualitySetting = static_cast<xess_quality_settings_t>(xess_quality);
    params.initFlags = XESS_INIT_FLAG_USE_NDC_VELOCITY | XESS_INIT_FLAG_ENABLE_AUTOEXPOSURE;
    if (responsive_mask_enabled_) params.initFlags |= XESS_INIT_FLAG_RESPONSIVE_PIXEL_MASK;
    const auto res = reinterpret_cast<FnInit>(fn_d3d12_init_)(static_cast<xess_context_handle_t>(xess_context_), &params);
    status_.xess_initialized = (res == kXessResultSuccess);
    if (status_.xess_initialized) {
        const auto set_velocity = reinterpret_cast<FnSetVelocityScale>(fn_set_velocity_scale_);
        status_.xess_initialized = set_velocity(static_cast<xess_context_handle_t>(xess_context_), -2.0f, -2.0f) ==
            kXessResultSuccess;
    }
    return status_.xess_initialized;
#else
    (void)dev;
    (void)out_w;
    (void)out_h;
    (void)xess_quality;
    return false;
#endif
}

void IntelUpscalerManager::query_xess_input_sizes(uint32_t out_w, uint32_t out_h, int xess_quality) {
    xess_optimal_input_ = {};
    xess_high_drs_input_ = {};
#if WUBAIJI_HAS_XESS3_SDK
    const xess_2d_t output{out_w, out_h};
    const auto context = static_cast<xess_context_handle_t>(xess_context_);
    const auto quality = static_cast<xess_quality_settings_t>(xess_quality);
    xess_2d_t optimal{}, minimum{}, maximum{};
    const auto get_optimal = reinterpret_cast<FnGetOptimalInputRes>(fn_get_optimal_input_res_);
    if (get_optimal &&
        get_optimal(context, &output, quality, &optimal, &minimum, &maximum) == kXessResultSuccess &&
        optimal.x && optimal.y && optimal.x >= minimum.x && optimal.y >= minimum.y &&
        optimal.x <= maximum.x && optimal.y <= maximum.y) {
        xess_optimal_input_ = {optimal.x, optimal.y};
        const double scale = std::min({static_cast<double>(kHighDrsScale),
                                       static_cast<double>(maximum.x) / out_w,
                                       static_cast<double>(maximum.y) / out_h});
        const auto high_width = static_cast<uint32_t>(std::round(out_w * scale));
        const auto high_height = static_cast<uint32_t>(std::round(out_h * scale));
        // Keep the SDK's exact optimum if there is no larger same-aspect input within its range.
        xess_high_drs_input_ = high_width >= optimal.x && high_height >= optimal.y
            ? InputSize{high_width, high_height} : xess_optimal_input_;
        return;
    }

    const auto get_legacy = reinterpret_cast<FnGetInputRes>(fn_get_input_res_);
    if (get_legacy && get_legacy(context, &output, quality, &optimal) == kXessResultSuccess &&
        optimal.x && optimal.y) {
        xess_optimal_input_ = {optimal.x, optimal.y};
        xess_high_drs_input_ = xess_optimal_input_;
    }
#else
    (void)out_w;
    (void)out_h;
    (void)xess_quality;
#endif
}

void IntelUpscalerManager::update_drs(float recent_frame_ms, float target_fps) {
    if (drs_cooldown_frames_) {
        --drs_cooldown_frames_;
        return;
    }
    const float budget_ms = 1000.0f / std::max(24.0f, target_fps);
    if (recent_frame_ms > budget_ms * 1.12f && drs_tier_index_ < kFloorDrsTier) {
        drs_under_budget_streak_ = 0;
        if (++drs_over_budget_streak_ >= 30u) {
            ++drs_tier_index_;
            drs_over_budget_streak_ = 0;
            drs_cooldown_frames_ = 90u;
        }
    } else if (recent_frame_ms > 0.1f && recent_frame_ms < budget_ms * 0.72f &&
               drs_tier_index_ > kNativeDrsTier) {
        drs_over_budget_streak_ = 0;
        if (++drs_under_budget_streak_ >= 90u) {
            --drs_tier_index_;
            drs_under_budget_streak_ = 0;
            drs_cooldown_frames_ = 90u;
        }
    } else {
        drs_over_budget_streak_ = drs_under_budget_streak_ = 0;
    }
}

void IntelUpscalerManager::update_resolution(
    Dx12Device& dev,
    uint32_t output_width,
    uint32_t output_height,
    float recent_frame_ms,
    float target_fps) {
    status_.output_width = std::max(1u, output_width);
    status_.output_height = std::max(1u, output_height);

    const bool auto_drs = status_.mode == UpscaleMode::AutoDrs;
    float scale = mode_scale_factor(status_.mode);
    if (auto_drs) {
        update_drs(recent_frame_ms, target_fps);
        if (drs_tier_index_ == kNativeDrsTier) scale = 1.0f;
        if (drs_tier_index_ == kHighDrsTier) scale = kHighDrsScale;
    } else if (status_.mode == UpscaleMode::Native) {
        scale = manual_scale_;
    }

#if WUBAIJI_HAS_XESS3_SDK
    const bool force_fsr1 = (status_.mode == UpscaleMode::Fsr1);
    const bool bypass_xess = status_.mode == UpscaleMode::Native ||
                             (auto_drs && drs_tier_index_ == kNativeDrsTier);
    const bool use_xess = !force_fsr1 && !bypass_xess && xess_context_ &&
                          status_.output_width >= 64 && status_.output_height >= 64 &&
                          configure_xess_context(dev, status_.output_width, status_.output_height,
                                                 static_cast<int>(to_xess_quality(status_.mode)));
    if (use_xess) {
        const auto input = auto_drs && drs_tier_index_ == kHighDrsTier ? xess_high_drs_input_ : xess_optimal_input_;
        status_.render_width = input.width;
        status_.render_height = input.height;
        status_.render_scale = static_cast<float>(input.width) / static_cast<float>(status_.output_width);
        status_.backend = ActiveUpscalerBackend::IntelXeSS;
        return;
    }
#else
    (void)dev;
#endif

    xess_history_invalid_ = true;
    status_.render_scale = std::clamp(scale, 0.50f, 1.0f);
    status_.render_width = std::max(1u, static_cast<uint32_t>(std::round(static_cast<float>(status_.output_width) * status_.render_scale)));
    status_.render_height = std::max(1u, static_cast<uint32_t>(std::round(static_cast<float>(status_.output_height) * status_.render_scale)));
    status_.backend = (status_.render_width != status_.output_width || status_.render_height != status_.output_height)
                          ? ActiveUpscalerBackend::BuiltInFsr1
                          : ActiveUpscalerBackend::NoneNative;
}

bool IntelUpscalerManager::execute_xess_sr(
    ID3D12GraphicsCommandList* cmd,
    ID3D12Resource* color_input,
    ID3D12Resource* velocity_input,
    ID3D12Resource* depth_input,
    ID3D12Resource* reactive_mask_input,
    ID3D12Resource* color_output,
    float jitter_x,
    float jitter_y,
    bool reset_history) {
#if WUBAIJI_HAS_XESS3_SDK
    if (status_.backend != ActiveUpscalerBackend::IntelXeSS || !status_.xess_initialized || !xess_context_ || !fn_d3d12_execute_) {
        return false;
    }
    if (last_xess_responsive_mask_enabled_ && !reactive_mask_input) {
        xess_history_invalid_ = true;
        return false;
    }
    xess_d3d12_execute_params_t exec{};
    exec.pColorTexture = color_input;
    exec.pVelocityTexture = velocity_input;
    exec.pDepthTexture = depth_input;
    exec.pResponsivePixelMaskTexture = last_xess_responsive_mask_enabled_ ? reactive_mask_input : nullptr;
    exec.pOutputTexture = color_output;
    exec.jitterOffsetX = jitter_x;
    exec.jitterOffsetY = jitter_y;
    exec.exposureScale = 1.0f;
    exec.resetHistory = reset_history || xess_history_invalid_ ? 1u : 0u;
    exec.inputWidth = status_.render_width;
    exec.inputHeight = status_.render_height;
    const bool rendered = reinterpret_cast<FnExecute>(fn_d3d12_execute_)(
        static_cast<xess_context_handle_t>(xess_context_), cmd, &exec) == kXessResultSuccess;
    xess_history_invalid_ = !rendered;
    return rendered;
#else
    (void)cmd;
    (void)color_input;
    (void)velocity_input;
    (void)depth_input;
    (void)reactive_mask_input;
    (void)color_output;
    (void)jitter_x;
    (void)jitter_y;
    (void)reset_history;
    return false;
#endif
}

} // namespace e3d::dx12
