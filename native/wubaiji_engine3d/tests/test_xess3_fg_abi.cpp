#include "rhi/xess_fg_pipeline.hpp"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <string>

namespace fs = std::filesystem;
using namespace e3d::dx12;

namespace {

int g_failures = 0;

void check_cond(bool cond, const char* expr, const char* file, int line, const std::string& detail = {}) {
    if (!cond) {
        std::fprintf(stderr, "[FAIL] %s:%d: %s", file, line, expr);
        if (!detail.empty()) {
            std::fprintf(stderr, " (%s)", detail.c_str());
        }
        std::fprintf(stderr, "\n");
        ++g_failures;
    }
}

#define CHECK(expr) check_cond((expr), #expr, __FILE__, __LINE__)
#define CHECK_MSG(expr, msg) check_cond((expr), #expr, __FILE__, __LINE__, (msg))

std::string locate_xess3_dll_dir() {
    std::error_code ec;
    const fs::path cwd = fs::current_path(ec);
    const fs::path candidates[] = {
        cwd / "resources" / "engine3d" / "xess3",
        cwd / ".." / "resources" / "engine3d" / "xess3",
        cwd / ".." / ".." / "resources" / "engine3d" / "xess3",
    };
    for (const auto& c : candidates) {
        if (fs::is_regular_file(c / "libxess.dll", ec) &&
            fs::is_regular_file(c / "libxess_fg.dll", ec) &&
            fs::is_regular_file(c / "libxell.dll", ec)) {
            const auto utf8 = c.u8string();
            return {reinterpret_cast<const char*>(utf8.data()), utf8.size()};
        }
    }
    return {};
}

} // namespace

int main() {
    std::printf("=== Intel XeSS 3.0.2 SDK (XeSS-SR + XeSS-FG/MFG + XeLL) ABI & B390 Suite Verification ===\n");

    /* 1. Compile-time official v3.0.2 ABI struct layout assertions */
    static_assert(sizeof(xess_version_t) == 8, "xess_version_t must be 8 bytes");
    static_assert(sizeof(xefg_swapchain_version_t) == 8, "xefg_swapchain_version_t must be 8 bytes");
    static_assert(sizeof(xell_version_t) == 8, "xell_version_t must be 8 bytes");
    static_assert(sizeof(xell_sleep_params_t) == 8, "xell_sleep_params_t must be 8 bytes");
    static_assert(sizeof(xefg_swapchain_present_status_t) == 12, "xefg_swapchain_present_status_t must be 12 bytes");
    static_assert(sizeof(xefg_swapchain_properties_t) == 40, "xefg_swapchain_properties_t must be 40 bytes");
    static_assert(XEFG_SWAPCHAIN_USE_MAX_SUPPORTED_INTERPOLATED_FRAMES == UINT32_MAX, "MAX_SUPPORTED macro mismatch");

    const std::string dll_dir = locate_xess3_dll_dir();
    std::printf("[INFO] Located XeSS 3.0.2 DLL directory: %s\n", dll_dir.c_str());
    CHECK_MSG(!dll_dir.empty(), "XeSS 3.0.2 DLL directory must exist with libxess.dll, libxess_fg.dll, libxell.dll");

    /* 2. Dynamic LoadLibraryW + GetProcAddress 100% symbol hit verification */
    B390FrameGenSuite suite;
    std::string err;
    const bool init_ok = suite.initialize(nullptr, dll_dir, err);
    CHECK_MSG(init_ok, err);

    const SymbolVerificationReport& rep = suite.symbol_report();
    std::printf("[INFO] DLL Load Status: libxess=%d, libxess_fg=%d, libxell=%d, fsr3_fg=%d\n",
                rep.xess_loaded ? 1 : 0,
                rep.xess_fg_loaded ? 1 : 0,
                rep.xell_loaded ? 1 : 0,
                rep.fsr3_fg_loaded ? 1 : 0);
    std::printf("[INFO] Live SDK Versions:\n");
    std::printf("       - XeSS-SR (libxess.dll)    : %s\n", rep.xess_sr_version.c_str());
    std::printf("       - XeSS-FG (libxess_fg.dll) : %s\n", rep.xess_fg_version.c_str());
    std::printf("       - XeLL    (libxell.dll)    : %s\n", rep.xell_version.c_str());
    std::printf("[INFO] Symbol Resolution: %u / %u (%.1f%%)\n",
                rep.resolved_intel_symbols,
                rep.total_required_intel_symbols,
                rep.total_required_intel_symbols > 0
                    ? (100.0 * static_cast<double>(rep.resolved_intel_symbols) /
                       static_cast<double>(rep.total_required_intel_symbols))
                    : 0.0);

    for (size_t i = 0; i < rep.hit_symbols.size(); ++i) {
        std::printf("       [HIT %02zu/%02u] %s\n", i + 1, rep.total_required_intel_symbols, rep.hit_symbols[i].c_str());
    }
    for (const auto& miss : rep.missing_symbols) {
        std::fprintf(stderr, "       [MISS] %s\n", miss.c_str());
    }

    CHECK(rep.xess_loaded);
    CHECK(rep.xess_fg_loaded);
    CHECK(rep.xell_loaded);
    CHECK(rep.total_required_intel_symbols == 56u);
    CHECK(rep.resolved_intel_symbols == rep.total_required_intel_symbols);
    CHECK(rep.missing_symbols.empty());
    CHECK(!rep.xess_sr_version.empty());
    CHECK(!rep.xess_fg_version.empty());
    CHECK(!rep.xell_version.empty());

    /* 3. Performance Iron Law: FG=OFF + XeLL=OFF must be 100% zero-overhead pass-through */
    CHECK(suite.is_fast_passthrough());
    CHECK(!suite.is_fg_active());
    CHECK(!suite.is_xell_active());
    CHECK(suite.effective_fg_mode() == FrameGenMode::Off);
    CHECK(suite.active_interpolated_frames() == 0u);

    /* Loading the vendor DLL and requesting a mode cannot produce frames without a proxy. */
    for (const char* mode : {"xess_fg_2x", "xess_mfg_3x", "xess_mfg_4x", "fsr3_fg_2x"}) {
        CHECK(suite.apply_config_json({{"fg_mode", mode}, {"xell_enabled", true}}, err));
        suite.evaluate_frame_policy(15.0f, false, false);
        CHECK(suite.to_json().at("requested_fg_mode") == mode);
        CHECK(suite.effective_fg_mode() == FrameGenMode::Off);
        CHECK(!suite.is_fg_active());
        CHECK(suite.active_interpolated_frames() == 0u);
        CHECK(suite.presented_fps() == 0.0f);
        CHECK(suite.to_json().at("observed_presents") == 0u);
    }

    CHECK(suite.apply_config_json_str(R"({"fg_mode":"auto_120hz","target_refresh_hz":120,"reactive_mask_enabled":true})", err));
    for (int i = 0; i < 40; ++i) {
        suite.evaluate_frame_policy(11.0f, false, false);
    }
    CHECK(suite.base_fps() >= 60.0f);
    CHECK(suite.to_json().at("auto_paused") == false);
    CHECK(suite.effective_fg_mode() == FrameGenMode::Off);
    CHECK(suite.presented_fps() == 0.0f);
    /* R2.5: With Reactive Mask enabled, live preview with fountain particles stays ACTIVE (does not pause). */
    suite.evaluate_frame_policy(11.0f, false, false, true);
    CHECK(suite.to_json().at("auto_paused") == false);
    CHECK(suite.permits_preview_proxy());

    /* When Reactive Mask is disabled, exact transparency fallback pauses Auto120Hz cleanly. */
    CHECK(suite.apply_config_json_str(R"({"fg_mode":"auto_120hz","reactive_mask_enabled":false})", err));
    suite.evaluate_frame_policy(11.0f, false, false, true);
    CHECK(suite.to_json().at("auto_pause_reason") == "transparent_effects_exact");
    CHECK(!suite.permits_preview_proxy());

    /* Re-enable Reactive Mask; verify 52 FPS stays active (> 35 FPS threshold) and < 35 FPS pauses anti-ghosting. */
    CHECK(suite.apply_config_json_str(R"({"fg_mode":"auto_120hz","reactive_mask_enabled":true,"min_base_fps_threshold":35.0})", err));
    for (int i = 0; i < 40; ++i) {
        suite.evaluate_frame_policy(19.0f, false, false);
    }
    CHECK(suite.base_fps() > 35.0f && suite.base_fps() < 60.0f);
    CHECK(suite.to_json().at("auto_paused") == false);
    for (int i = 0; i < 40; ++i) {
        suite.evaluate_frame_policy(33.0f, false, false);
    }
    CHECK(suite.base_fps() < 35.0f);
    CHECK(suite.to_json().at("auto_pause_reason") == "low_base_fps_anti_ghosting");

    suite.evaluate_frame_policy(15.0f, true, false);
    CHECK(suite.to_json().at("auto_pause_reason") == "cad_blueprint_precision_mode");
    suite.evaluate_frame_policy(15.0f, false, true);
    CHECK(suite.to_json().at("auto_pause_reason") == "offline_export_deterministic");

    CHECK(suite.apply_config_json_str(R"({"fg_mode":"xess_fg_2x","force_enable_fg":true})", err));
    suite.evaluate_frame_policy(45.0f, false, false);
    CHECK(suite.to_json().at("force_enable_fg") == true);
    CHECK(suite.effective_fg_mode() == FrameGenMode::Off);
    CHECK(suite.presented_fps() == 0.0f);
    CHECK(suite.to_json().at("present_measurement") == "unavailable");

    /* 6. Verify JSON telemetry contract required by Python UI */
    const nlohmann::json j = suite.to_json();
    std::printf("[INFO] Telemetry JSON: %s\n", j.dump().c_str());
    CHECK(j.contains("xess_sr_version"));
    CHECK(j.contains("xess_fg_version"));
    CHECK(j.contains("xell_version"));
    CHECK(j.contains("fg_mode"));
    CHECK(j.contains("fg_active"));
    CHECK(j.contains("xell_active"));
    CHECK(j.contains("base_fps"));
    CHECK(j.contains("presented_fps"));
    CHECK(j.contains("latency_ms"));
    CHECK(j.contains("dll_status"));
    CHECK(j.contains("b390_xmx_detected"));
    CHECK(j.contains("uma_l0_active"));
    CHECK(j.contains("reactive_mask_enabled"));
    CHECK(j["dll_status"]["all_intel_loaded"].get<bool>() == true);
    CHECK(j["dll_status"]["symbol_hits"].get<uint32_t>() == 56u);

    Dx12Device dev;
    {
        IntelUpscalerManager fallback;
        fallback.set_mode(UpscaleMode::AutoDrs);
        for (int i = 0; i < 480; ++i) fallback.update_resolution(dev, 1920, 1080, 25.0f, 120.0f);
        CHECK(fallback.status().backend == ActiveUpscalerBackend::BuiltInFsr1);
        CHECK(fallback.status().render_width == 1478u);
        CHECK(fallback.status().render_height == 832u);
        fallback.set_mode(UpscaleMode::Performance);
        fallback.update_resolution(dev, 1920, 1080, 25.0f, 120.0f);
        CHECK(fallback.status().render_width == 960u);
        fallback.set_mode(UpscaleMode::Native);
        fallback.update_resolution(dev, 1920, 1080, 25.0f, 120.0f);
        CHECK(fallback.status().backend == ActiveUpscalerBackend::NoneNative);
        CHECK(fallback.status().render_width == 1920u);
        CHECK(fallback.status().render_height == 1080u);
    }

    /* 7. Live D3D12 Device probe (verifies graceful execution on local DX12 GPU / WARP) */
    std::string dev_err;
    if (dev.initialize(false, false, dev_err)) {
        std::printf("[INFO] Live DX12 Adapter: %s (Intel=%d, B390_Xe3=%d, UMA=%d, UMA_L0=%d)\n",
                    dev.gpu_profile().adapter_name.c_str(),
                    dev.gpu_profile().is_intel ? 1 : 0,
                    dev.gpu_profile().is_arc_xe3_b390 ? 1 : 0,
                    dev.gpu_profile().is_uma ? 1 : 0,
                    dev.gpu_profile().prefer_zero_copy_l0_upload ? 1 : 0);
        if (dev.gpu_profile().is_uma && !dev.gpu_profile().is_warp) {
            CHECK_MSG(dev.gpu_profile().prefer_zero_copy_l0_upload,
                      "UMA hardware GPU should activate L0 zero-copy upload heap");
        }
        B390FrameGenSuite gpu_suite;
        CHECK(gpu_suite.initialize(&dev, dll_dir, dev_err));
        if (dev.gpu_profile().prefer_xess_when_available && !dev.gpu_profile().is_warp) {
            CHECK(gpu_suite.config().upscale_mode == UpscaleMode::UltraQuality);
            CHECK(gpu_suite.config().xell_enabled);

            IntelUpscalerManager upscaler;
            upscaler.initialize(dev, dll_dir);
            upscaler.update_resolution(dev, 1920, 1080, 25.0f, 120.0f);
            const auto ultra = upscaler.status();
            CHECK(ultra.mode == UpscaleMode::UltraQuality);
            CHECK(ultra.backend == ActiveUpscalerBackend::IntelXeSS);
            CHECK(ultra.render_scale > 0.76f && ultra.render_scale < 0.78f);
            upscaler.set_mode(UpscaleMode::AutoDrs);
            for (int i = 0; i < 480; ++i) upscaler.update_resolution(dev, 1920, 1080, 25.0f, 120.0f);
            CHECK(upscaler.status().render_width == ultra.render_width);
            CHECK(upscaler.status().render_height == ultra.render_height);
            upscaler.set_responsive_mask_enabled(false);
            upscaler.update_resolution(dev, 1920, 1080, 25.0f, 120.0f);
            CHECK(upscaler.status().backend == ActiveUpscalerBackend::IntelXeSS);
            CHECK(upscaler.status().render_width == ultra.render_width);
            upscaler.set_mode(UpscaleMode::Quality);
            upscaler.update_resolution(dev, 1920, 1080, 25.0f, 120.0f);
            CHECK(upscaler.status().backend == ActiveUpscalerBackend::IntelXeSS);
            CHECK(upscaler.status().render_scale > 0.58f && upscaler.status().render_scale < 0.60f);
        }
        gpu_suite.shutdown();
        dev.shutdown();
    }

    suite.shutdown();

    if (g_failures == 0) {
        std::printf("=== ALL XeSS 3.0.2 ABI & B390 FRAMEGEN CHECKS PASSED (0 errors) ===\n");
        return 0;
    }
    std::fprintf(stderr, "=== FAILED with %d error(s) ===\n", g_failures);
    return 1;
}
