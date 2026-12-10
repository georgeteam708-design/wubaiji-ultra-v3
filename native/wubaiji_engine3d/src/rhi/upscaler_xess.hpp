#pragma once

#include "rhi/dx12_device.hpp"
#include "rhi/dx12_memory.hpp"

#include <cstdint>
#include <optional>
#include <string>

namespace e3d::dx12 {

enum class UpscaleMode {
    Native = 0,       /* 100% native resolution (R4k high-res preview default) */
    UltraQuality = 1, /* Existing project key for XeSS Ultra Quality Plus */
    Quality = 2,
    Balanced = 3,
    Performance = 4,
    AutoDrs = 5,      /* Dynamic resolution targeting 60/120 Hz on Intel B390 / iGPU */
    Fsr1 = 6          /* Explicit built-in HLSL FSR 1.0 (EASU+RCAS) at 77% scale */
};

enum class ActiveUpscalerBackend {
    NoneNative = 0,
    BuiltInFsr1 = 1,  /* Native DX12 HLSL EASU + RCAS (universal fallback, 0 latency, 0 spray ghosting) */
    IntelXeSS = 2     /* Dynamic runtime libxess.dll XMX-accelerated XeSS 2/3 Super Resolution */
};

struct UpscalerStatus {
    ActiveUpscalerBackend backend = ActiveUpscalerBackend::NoneNative;
    UpscaleMode mode = UpscaleMode::Native;
    bool xess_dll_found = false;
    bool xess_fg_dll_found = false;
    bool xell_dll_found = false;
    bool xess_initialized = false;
    bool xess_fg_enabled = false;
    std::string xess_version;
    uint32_t render_width = 1;
    uint32_t render_height = 1;
    uint32_t output_width = 1;
    uint32_t output_height = 1;
    float render_scale = 1.0f;
    float rcas_sharpness = 0.25f;
};

/* Dynamic Intel XeSS 2/3 SDK runtime loader + built-in FSR 1.0 / DRS coordinator.
   ABI definitions follow Intel's official MIT-licensed intel/xess SDK (xess.h / xess_d3d12.h). */
class IntelUpscalerManager {
public:
    ~IntelUpscalerManager();

    void initialize(Dx12Device& dev, const std::string& optional_dll_dir);
    void shutdown();

    void set_mode(UpscaleMode mode);
    void set_manual_scale(float scale);
    void set_sharpness(float sharpness);
    void set_responsive_mask_enabled(bool enabled) { responsive_mask_enabled_ = enabled; }
    void apply_responsive_mask_limit(float limit);

    /* Compute internal render resolution for the upcoming frame given display size & recent GPU ms. */
    void update_resolution(
        Dx12Device& dev,
        uint32_t output_width,
        uint32_t output_height,
        float recent_frame_ms,
        float target_fps);

    /* Execute Intel XeSS-SR if active; returns true if XeSS rendered output_tex, false => caller runs built-in FSR1/blit. */
    bool execute_xess_sr(
        ID3D12GraphicsCommandList* cmd,
        ID3D12Resource* color_input,
        ID3D12Resource* velocity_input,
        ID3D12Resource* depth_input,
        ID3D12Resource* reactive_mask_input,
        ID3D12Resource* color_output,
        float jitter_x,
        float jitter_y,
        bool reset_history);

    UpscalerStatus status() const { return status_; }
    bool needs_jitter() const { return status_.backend == ActiveUpscalerBackend::IntelXeSS && status_.xess_initialized; }

private:
    struct InputSize {
        uint32_t width = 0;
        uint32_t height = 0;
    };

    bool try_load_xess_dlls(const std::string& optional_dll_dir);
    bool configure_xess_context(Dx12Device& dev, uint32_t out_w, uint32_t out_h, int xess_quality);
    void query_xess_input_sizes(uint32_t out_w, uint32_t out_h, int xess_quality);
    void update_drs(float recent_frame_ms, float target_fps);

    /* Opaque Intel XeSS C ABI pointers */
    HMODULE xess_module_ = nullptr;
    HMODULE xess_fg_module_ = nullptr;
    HMODULE xell_module_ = nullptr;
    void* xess_context_ = nullptr;

    void* fn_get_version_ = nullptr;
    void* fn_d3d12_create_context_ = nullptr;
    void* fn_d3d12_init_ = nullptr;
    void* fn_d3d12_execute_ = nullptr;
    void* fn_destroy_context_ = nullptr;
    void* fn_get_input_res_ = nullptr;
    void* fn_get_optimal_input_res_ = nullptr;
    void* fn_set_velocity_scale_ = nullptr;
    void* fn_set_responsive_mask_limit_ = nullptr;

    UpscalerStatus status_;
    float manual_scale_ = 1.0f;
    uint32_t drs_tier_index_ = 0;
    uint32_t drs_over_budget_streak_ = 0;
    uint32_t drs_under_budget_streak_ = 0;
    uint32_t drs_cooldown_frames_ = 0;
    uint32_t last_xess_w_ = 0;
    uint32_t last_xess_h_ = 0;
    int last_xess_quality_ = -1;
    InputSize xess_optimal_input_;
    InputSize xess_high_drs_input_;
    bool responsive_mask_enabled_ = true;
    bool last_xess_responsive_mask_enabled_ = true;
    std::optional<float> applied_responsive_mask_limit_;
    bool xess_history_invalid_ = true;
};

} // namespace e3d::dx12
