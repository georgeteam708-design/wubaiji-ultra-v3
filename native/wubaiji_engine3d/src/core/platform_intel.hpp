#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace e3d::dx12 {

struct CpuCapabilities {
    std::string vendor;
    std::string brand;
    bool is_intel = false;
    bool has_avx2 = false;
    bool has_fma3 = false;
    bool has_avx_vnni = false;
    bool is_hybrid = false;
    uint32_t logical_cores = 1;
    uint32_t p_core_count = 0;
    uint32_t e_core_count = 0;
    std::vector<uint32_t> p_core_cpu_set_ids;
    std::vector<uint32_t> e_core_cpu_set_ids;
};

struct IntelGpuProfile {
    std::string adapter_name;
    uint32_t vendor_id = 0;
    uint32_t device_id = 0;
    bool is_intel = false;
    bool is_intel_arc = false;
    bool is_arc_xe3_b390 = false;
    bool has_xmx_expected = false;
    bool is_uma = false;
    bool is_cache_coherent_uma = false;
    bool has_native_fp16 = false;
    bool has_wave_ops = false;
    bool has_mesh_shaders = false;
    bool has_raytracing = false;
    bool is_warp = false;
    uint64_t dedicated_vram_bytes = 0;
    uint64_t shared_system_bytes = 0;

    /* Derived target-platform optimization policy (tuned for U9 B390 XiaoXin Pro 16 GT 2.8K 120Hz OLED). */
    bool prefer_zero_copy_l0_upload = false;
    bool prefer_fp16_post = true;
    bool prefer_xess_when_available = false;
    float default_reflection_scale = 0.5f;
    float default_volumetric_scale = 0.5f;
    float default_bloom_scale = 0.5f;
    uint32_t target_refresh_hz = 120;
};

CpuCapabilities detect_cpu_capabilities();

/* Pin calling thread to Performance Cores (render thread) or Efficiency Cores (asset loader) on Intel hybrid CPUs. */
bool pin_current_thread_p_cores(const CpuCapabilities& cpu, const wchar_t* thread_name);
bool pin_current_thread_e_cores(const CpuCapabilities& cpu, const wchar_t* thread_name);

/* Classify adapter and compute optimal memory/shader/upscaler policy. */
IntelGpuProfile classify_gpu_profile(
    const std::string& adapter_name,
    uint32_t vendor_id,
    uint32_t device_id,
    bool is_uma,
    bool is_cache_coherent_uma,
    bool has_native_fp16,
    bool has_wave_ops,
    bool has_mesh_shaders,
    bool has_raytracing,
    bool is_warp,
    uint64_t dedicated_vram_bytes,
    uint64_t shared_system_bytes);

/* AVX2-accelerated fast path for clearing/accumulating DMX byte spans and computing float buffers. */
void dmx_bytes_to_norm_float(const uint8_t* src, float* dst, size_t count, bool use_avx2);

} // namespace e3d::dx12
