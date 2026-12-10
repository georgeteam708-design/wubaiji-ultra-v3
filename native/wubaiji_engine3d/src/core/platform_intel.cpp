#include "core/platform_intel.hpp"

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <intrin.h>
#include <immintrin.h>

#include <algorithm>
#include <cctype>
#include <cstring>
#include <thread>

namespace e3d::dx12 {
namespace {

std::string to_lower_ascii(std::string s) {
    for (char& ch : s) {
        ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
    }
    return s;
}

void set_thread_label(const wchar_t* name) {
    if (!name || !name[0]) return;
    using SetThreadDescriptionFn = HRESULT(WINAPI*)(HANDLE, PCWSTR);
    if (HMODULE kernel = GetModuleHandleW(L"kernel32.dll")) {
        auto fn = reinterpret_cast<SetThreadDescriptionFn>(GetProcAddress(kernel, "SetThreadDescription"));
        if (fn) {
            fn(GetCurrentThread(), name);
        }
    }
}

void query_cpu_sets(CpuCapabilities& caps) {
    ULONG required = 0;
    GetSystemCpuSetInformation(nullptr, 0, &required, GetCurrentProcess(), 0);
    if (required == 0) return;
    std::vector<uint8_t> buffer(required);
    if (!GetSystemCpuSetInformation(
            reinterpret_cast<PSYSTEM_CPU_SET_INFORMATION>(buffer.data()),
            required,
            &required,
            GetCurrentProcess(),
            0)) {
        return;
    }

    uint8_t max_eff = 0;
    uint8_t min_eff = 255;
    std::vector<std::pair<uint32_t, uint8_t>> entries;
    ULONG offset = 0;
    while (offset < required) {
        const auto* info = reinterpret_cast<const SYSTEM_CPU_SET_INFORMATION*>(buffer.data() + offset);
        if (info->Size == 0) break;
        if (info->Type == CpuSetInformation) {
            const uint8_t eff = info->CpuSet.EfficiencyClass;
            max_eff = std::max(max_eff, eff);
            min_eff = std::min(min_eff, eff);
            entries.emplace_back(info->CpuSet.Id, eff);
        }
        offset += info->Size;
    }

    if (entries.empty()) return;
    caps.is_hybrid = (max_eff > min_eff);
    for (const auto& [id, eff] : entries) {
        if (!caps.is_hybrid || eff == max_eff) {
            caps.p_core_cpu_set_ids.push_back(id);
        } else {
            caps.e_core_cpu_set_ids.push_back(id);
        }
    }
    caps.p_core_count = static_cast<uint32_t>(caps.p_core_cpu_set_ids.size());
    caps.e_core_count = static_cast<uint32_t>(caps.e_core_cpu_set_ids.size());
}

} // namespace

CpuCapabilities detect_cpu_capabilities() {
    CpuCapabilities caps;
    caps.logical_cores = std::max(1u, std::thread::hardware_concurrency());

    int regs[4] = {};
    __cpuid(regs, 0);
    const int max_leaf = regs[0];
    char vendor[13] = {};
    std::memcpy(vendor + 0, &regs[1], 4);
    std::memcpy(vendor + 4, &regs[3], 4);
    std::memcpy(vendor + 8, &regs[2], 4);
    caps.vendor = vendor;
    caps.is_intel = (caps.vendor == "GenuineIntel");

    if (max_leaf >= 1) {
        __cpuid(regs, 1);
        const bool osxsave = (regs[2] & (1 << 27)) != 0;
        const bool avx = (regs[2] & (1 << 28)) != 0;
        caps.has_fma3 = (regs[2] & (1 << 12)) != 0;
        if (osxsave && avx) {
            const unsigned long long xcr0 = _xgetbv(0);
            const bool ymm_enabled = (xcr0 & 0x6) == 0x6;
            if (ymm_enabled && max_leaf >= 7) {
                int ext7[4] = {};
                __cpuidex(ext7, 7, 0);
                caps.has_avx2 = (ext7[1] & (1 << 5)) != 0;
                int ext7_1[4] = {};
                __cpuidex(ext7_1, 7, 1);
                caps.has_avx_vnni = (ext7_1[0] & (1 << 4)) != 0;
            }
        }
    }

    int ext_regs[4] = {};
    __cpuid(ext_regs, static_cast<int>(0x80000000u));
    if (static_cast<uint32_t>(ext_regs[0]) >= 0x80000004u) {
        char brand[49] = {};
        for (int i = 0; i < 3; ++i) {
            __cpuid(ext_regs, static_cast<int>(0x80000002u + i));
            std::memcpy(brand + i * 16, ext_regs, 16);
        }
        caps.brand = brand;
        while (!caps.brand.empty() && caps.brand.front() == ' ') caps.brand.erase(caps.brand.begin());
    }

    query_cpu_sets(caps);
    return caps;
}

bool pin_current_thread_p_cores(const CpuCapabilities& cpu, const wchar_t* thread_name) {
    set_thread_label(thread_name);
    if (!cpu.is_hybrid || cpu.p_core_cpu_set_ids.empty()) return false;
    return SetThreadSelectedCpuSets(
               GetCurrentThread(),
               reinterpret_cast<const ULONG*>(cpu.p_core_cpu_set_ids.data()),
               static_cast<ULONG>(cpu.p_core_cpu_set_ids.size())) != FALSE;
}

bool pin_current_thread_e_cores(const CpuCapabilities& cpu, const wchar_t* thread_name) {
    set_thread_label(thread_name);
    if (!cpu.is_hybrid || cpu.e_core_cpu_set_ids.empty()) return false;
    return SetThreadSelectedCpuSets(
               GetCurrentThread(),
               reinterpret_cast<const ULONG*>(cpu.e_core_cpu_set_ids.data()),
               static_cast<ULONG>(cpu.e_core_cpu_set_ids.size())) != FALSE;
}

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
    uint64_t shared_system_bytes) {
    IntelGpuProfile p;
    p.adapter_name = adapter_name;
    p.vendor_id = vendor_id;
    p.device_id = device_id;
    p.is_uma = is_uma;
    p.is_cache_coherent_uma = is_cache_coherent_uma;
    p.has_native_fp16 = has_native_fp16;
    p.has_wave_ops = has_wave_ops;
    p.has_mesh_shaders = has_mesh_shaders;
    p.has_raytracing = has_raytracing;
    p.is_warp = is_warp;
    p.dedicated_vram_bytes = dedicated_vram_bytes;
    p.shared_system_bytes = shared_system_bytes;

    const std::string lower = to_lower_ascii(adapter_name);
    p.is_intel = (vendor_id == 0x8086u);
    p.is_intel_arc = p.is_intel && (lower.find("arc") != std::string::npos || lower.find("xe") != std::string::npos);
    /* Panther Lake / Xe3 Arc B390 / B370 / B-series iGPU detection (PCI ID range 0xB080-0xB0BF or name match). */
    const bool ptl_id = p.is_intel && ((device_id & 0xFF00u) == 0xB000u || (device_id & 0xFF00u) == 0x6400u);
    const bool b390_name = p.is_intel && (lower.find("b390") != std::string::npos || lower.find("b370") != std::string::npos ||
                                          lower.find("xe3") != std::string::npos || lower.find("panther") != std::string::npos);
    p.is_arc_xe3_b390 = ptl_id || b390_name;
    p.has_xmx_expected = p.is_intel_arc || p.is_arc_xe3_b390;

    /* On UMA GPUs (Intel Arc B390 / Lunar Lake / Panther Lake & AMD Radeon 780M),
       L0 custom write-combine heaps bypass redundant staging copies across shared LPDDR5X
       (CacheCoherentUMA is only needed for write-back CPU reads, not write-combine uploads). */
    p.prefer_zero_copy_l0_upload = is_uma && !is_warp;
    p.prefer_fp16_post = has_native_fp16;
    p.prefer_xess_when_available = p.is_intel_arc || p.is_arc_xe3_b390;

    /* Bandwidth tuning for 2880x1800 120Hz OLED iGPUs: keep half-res reflection, volumetric & bloom. */
    p.default_reflection_scale = is_uma ? 0.5f : 0.65f;
    p.default_volumetric_scale = 0.5f;
    p.default_bloom_scale = 0.5f;
    p.target_refresh_hz = p.is_arc_xe3_b390 ? 120u : 60u;
    return p;
}

void dmx_bytes_to_norm_float(const uint8_t* src, float* dst, size_t count, bool use_avx2) {
    size_t i = 0;
#if defined(__AVX2__) || (defined(_MSC_VER) && defined(_M_X64))
    if (use_avx2 && count >= 8) {
        const __m256 inv255 = _mm256_set1_ps(1.0f / 255.0f);
        for (; i + 8 <= count; i += 8) {
            const __m128i bytes = _mm_loadl_epi64(reinterpret_cast<const __m128i*>(src + i));
            const __m256i ints = _mm256_cvtepu8_epi32(bytes);
            const __m256 flts = _mm256_mul_ps(_mm256_cvtepi32_ps(ints), inv255);
            _mm256_storeu_ps(dst + i, flts);
        }
    }
#else
    (void)use_avx2;
#endif
    for (; i < count; ++i) {
        dst[i] = static_cast<float>(src[i]) * (1.0f / 255.0f);
    }
}

} // namespace e3d::dx12
