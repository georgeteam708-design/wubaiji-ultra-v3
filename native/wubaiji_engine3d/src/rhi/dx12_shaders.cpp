#include "rhi/dx12_shaders.hpp"
#include "render/display_hdr_hlsl.hpp"
#include "render/sky_reflection_cubeuv.hpp"
#include "rhi/night_sky_shader.hpp"
#include "rhi/video_projector_shaders.hpp"
#include "rhi/water_particle_shader.hpp"

#ifdef E3D_DX12_OFFLINE_VOLUME
#include "volume_dxil.generated.hpp"
#endif

#ifdef E3D_DX12_EMBED_DXBC
#include "embedded_dxbc.generated.hpp"
#include <algorithm>
#endif

#include <d3dcompiler.h>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <unordered_map>
#include <vector>

namespace fs = std::filesystem;

namespace e3d::dx12 {
namespace {

using FnD3DCreateBlob = HRESULT(WINAPI*)(SIZE_T, ID3DBlob**);

struct ShaderStartupProbe;
thread_local ShaderStartupProbe* active_shader_probe = nullptr;

struct ShaderStartupProbe {
    using Clock = std::chrono::steady_clock;

    ShaderStartupProbe() : previous(active_shader_probe) {
        wchar_t mode[8]{};
        const DWORD size = GetEnvironmentVariableW(L"QASCADE_DX12_SHADER_PROBE", mode, _countof(mode));
        force_legacy = size == 6 && std::wcscmp(mode, L"legacy") == 0;
        baseline_volume = size == 4 && std::wcscmp(mode, L"auto") == 0;
        const bool trace_gather = size == 6 && std::wcscmp(mode, L"gather") == 0;
        if (force_legacy || baseline_volume || trace_gather) {
            started = Clock::now();
            active_shader_probe = this;
        }
    }

    ~ShaderStartupProbe() {
        if (active_shader_probe != this) return;
        active_shader_probe = previous;
        const double wall_ms = std::chrono::duration<double, std::milli>(Clock::now() - started).count();
        std::fprintf(stderr,
            "[e3d-shaders] ok=%d volume=%s dxil_hr=0x%08lx fxc_calls=%u volume_fxc_calls=%u fxc_ms=%.3f wall_ms=%.3f\n",
            completed, volume_mode, static_cast<unsigned long>(dxil_hr),
            fxc_calls, volume_fxc_calls, fxc_ms, wall_ms);
    }

    ShaderStartupProbe* previous;
    Clock::time_point started{};
    const char* volume_mode = "none";
    HRESULT dxil_hr = E_NOTIMPL;
    double fxc_ms = 0.0;
    unsigned fxc_calls = 0;
    unsigned volume_fxc_calls = 0;
    bool force_legacy = false;
    bool baseline_volume = false;
    bool completed = false;
};

HMODULE system_d3dcompiler_module() {
    static HMODULE mod = []() -> HMODULE {
        /* A basename lookup can reuse the older compiler already loaded by Qt,
           even with LOAD_LIBRARY_SEARCH_SYSTEM32. Load the OS copy by absolute path. */
        wchar_t system_dir[MAX_PATH] = {};
        const UINT length = GetSystemDirectoryW(system_dir, MAX_PATH);
        if (length == 0 || length >= MAX_PATH) return nullptr;
        const fs::path compiler_path = fs::path(system_dir) / L"d3dcompiler_47.dll";
        return LoadLibraryExW(compiler_path.c_str(), nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    }();
    return mod;
}

pD3DCompile resolve_system_d3dcompile() {
    static pD3DCompile fn = []() -> pD3DCompile {
        if (HMODULE sys_mod = system_d3dcompiler_module()) {
            if (auto proc = reinterpret_cast<pD3DCompile>(GetProcAddress(sys_mod, "D3DCompile"))) {
                return proc;
            }
        }
        return &D3DCompile;
    }();
    return fn;
}

FnD3DCreateBlob resolve_system_d3dcreateblob() {
    static FnD3DCreateBlob fn = []() -> FnD3DCreateBlob {
        if (HMODULE sys_mod = system_d3dcompiler_module()) {
            if (auto proc = reinterpret_cast<FnD3DCreateBlob>(GetProcAddress(sys_mod, "D3DCreateBlob"))) {
                return proc;
            }
        }
        return &D3DCreateBlob;
    }();
    return fn;
}

uint64_t fnv1a_64(const void* data, size_t len, uint64_t seed = 14695981039346656037ull) {
    const auto* p = static_cast<const uint8_t*>(data);
    uint64_t h = seed;
    for (size_t i = 0; i < len; ++i) {
        h ^= static_cast<uint64_t>(p[i]);
        h *= 1099511628211ull;
    }
    return h;
}

fs::path shader_disk_cache_dir() {
    wchar_t local_app[MAX_PATH] = {};
    const DWORD n = GetEnvironmentVariableW(L"LOCALAPPDATA", local_app, MAX_PATH);
    if (n > 0 && n < MAX_PATH) {
        return fs::path(local_app) / L"Qascade" / L"dx12_shader_cache";
    }
    wchar_t temp_dir[MAX_PATH] = {};
    if (GetTempPathW(MAX_PATH, temp_dir) > 0) {
        return fs::path(temp_dir) / L"Qascade" / L"dx12_shader_cache";
    }
    return {};
}

#ifdef E3D_DX12_EMBED_DXBC
bool try_load_embedded_dxbc(uint64_t key, const char* entry, const char* target, UINT flags,
                            ComPtr<ID3DBlob>& out_blob) {
    const auto* begin = embedded_dxbc::shaders;
    const auto* end = begin + _countof(embedded_dxbc::shaders);
    auto it = std::lower_bound(begin, end, key, [](const auto& shader, uint64_t requested) {
        return shader.cache_key < requested;
    });
    for (; it != end && it->cache_key == key; ++it) {
        if (it->flags != flags || std::strcmp(it->entry, entry) != 0 || std::strcmp(it->target, target) != 0) continue;
        ComPtr<ID3DBlob> blob;
        if (FAILED(resolve_system_d3dcreateblob()(it->size, &blob)) || !blob) return false;
        std::memcpy(blob->GetBufferPointer(), it->data, it->size);
        out_blob = std::move(blob);
        return true;
    }
    return false;
}
#endif

bool try_load_cached_dxbc(const fs::path& file_path, ComPtr<ID3DBlob>& out_blob) {
    if (file_path.empty()) return false;
    std::ifstream in(file_path, std::ios::binary | std::ios::ate);
    if (!in.is_open()) return false;
    const auto sz = in.tellg();
    if (sz <= 32 || sz > 16 * 1024 * 1024) return false;
    const size_t n = static_cast<size_t>(sz);
    ComPtr<ID3DBlob> blob;
    if (FAILED(resolve_system_d3dcreateblob()(n, &blob)) || !blob) return false;
    in.seekg(0, std::ios::beg);
    if (!in.read(static_cast<char*>(blob->GetBufferPointer()), static_cast<std::streamsize>(n))) {
        return false;
    }
    /* Verify standard DXBC magic header "DXBC" */
    if (std::memcmp(blob->GetBufferPointer(), "DXBC", 4) != 0) return false;
    out_blob = std::move(blob);
    return true;
}

void save_cached_dxbc(const fs::path& file_path, ID3DBlob* blob) {
    if (file_path.empty() || !blob || blob->GetBufferSize() < 32) return;
    std::error_code ec;
    fs::create_directories(file_path.parent_path(), ec);
    const fs::path tmp = file_path.wstring() + L".tmp." + std::to_wstring(GetCurrentProcessId());
    {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        if (!out.is_open()) return;
        out.write(static_cast<const char*>(blob->GetBufferPointer()), static_cast<std::streamsize>(blob->GetBufferSize()));
        if (!out.good()) {
            out.close();
            fs::remove(tmp, ec);
            return;
        }
    }
    if (!MoveFileExW(tmp.c_str(), file_path.c_str(), MOVEFILE_REPLACE_EXISTING)) {
        fs::remove(tmp, ec);
    }
}

bool compile_hlsl(const char* src, const char* entry, const char* target, ComPtr<ID3DBlob>& out_blob, std::string& out_error) {
    static std::mutex cache_mu;
    static std::unordered_map<std::string, ComPtr<ID3DBlob>> blob_cache;
    const size_t src_len = std::strlen(src);
    uint64_t h = fnv1a_64(src, src_len);
    h = fnv1a_64(entry, std::strlen(entry), h);
    h = fnv1a_64(target, std::strlen(target), h);
    h = fnv1a_64("v2_w2", 5, h);

    char hash_hex[24] = {};
    std::snprintf(hash_hex, sizeof(hash_hex), "%016llx", static_cast<unsigned long long>(h));
    const std::string key = std::string(entry) + "|" + target + "|" + hash_hex;
    {
        std::lock_guard<std::mutex> lk(cache_mu);
        auto it = blob_cache.find(key);
        if (it != blob_cache.end() && it->second) {
            out_blob = it->second;
            return true;
        }
    }

    const UINT flags = D3DCOMPILE_OPTIMIZATION_LEVEL3 | D3DCOMPILE_ENABLE_STRICTNESS;
#ifdef E3D_DX12_EMBED_DXBC
    if (try_load_embedded_dxbc(h, entry, target, flags, out_blob)) {
        std::lock_guard<std::mutex> lk(cache_mu);
        blob_cache[key] = out_blob;
        return true;
    }
#endif
    const fs::path cache_dir = shader_disk_cache_dir();
    const fs::path cache_file = cache_dir.empty()
                                    ? fs::path()
                                    : (cache_dir / (std::string(entry) + "_" + target + "_" + hash_hex + ".dxbc"));
    if (try_load_cached_dxbc(cache_file, out_blob)) {
        std::lock_guard<std::mutex> lk(cache_mu);
        blob_cache[key] = out_blob;
        return true;
    }

    pD3DCompile compile_fn = resolve_system_d3dcompile();
    ComPtr<ID3DBlob> err;
    auto invoke_fxc = [&](const char* profile, ID3DBlob** errors) {
        auto* probe = active_shader_probe;
        if (!probe) {
            return compile_fn(src, src_len, "e3d_dx12", nullptr, nullptr, entry, profile, flags, 0, &out_blob, errors);
        }
        const auto start = ShaderStartupProbe::Clock::now();
        const HRESULT result = compile_fn(src, src_len, "e3d_dx12", nullptr, nullptr, entry, profile, flags, 0, &out_blob, errors);
        probe->fxc_ms += std::chrono::duration<double, std::milli>(ShaderStartupProbe::Clock::now() - start).count();
        ++probe->fxc_calls;
        if (std::strcmp(entry, "vs_volumetric") == 0 || std::strcmp(entry, "ps_volumetric") == 0) {
            ++probe->volume_fxc_calls;
        }
        return result;
    };
    HRESULT hr = invoke_fxc(target, &err);
    if (FAILED(hr) && std::strstr(target, "_5_1") != nullptr) {
        std::string sm50(target);
        sm50.replace(sm50.find("_5_1"), 4, "_5_0");
        ComPtr<ID3DBlob> err50;
        if (SUCCEEDED(invoke_fxc(sm50.c_str(), &err50))) {
            hr = S_OK;
        }
    }
    if (FAILED(hr)) {
        if (err && err->GetBufferSize() > 0) {
            out_error = std::string(static_cast<const char*>(err->GetBufferPointer()), err->GetBufferSize());
        } else {
            out_error = hr_to_string(hr, entry);
        }
        return false;
    }
    save_cached_dxbc(cache_file, out_blob.Get());
    {
        std::lock_guard<std::mutex> lk(cache_mu);
        blob_cache[key] = out_blob;
    }
    return true;
}

/* Shared HLSL source for Scene, Ocean, Water Jets, FX, Volumetric Lamps, Bloom, FSR1 (EASU+RCAS), ACES/HDR Tonemap, Overlay. */
constexpr const char* kSceneHlsl = R"HLSL(
cbuffer FrameCB : register(b0) {
    float4x4 uView;
    float4x4 uProj;
    float4x4 uViewProj;
    float4x4 uPrevViewProj;
    float4x4 uInvViewProj;
    float4x4 uLightViewProj;
    float4 uCamPosTime;      // xyz=eye, w=time
    float4 uCamForwardNear;  // xyz=forward, w=near
    float4 uCamRightFar;     // xyz=right, w=far
    float4 uCamUpFov;        // xyz=up, w=fov
    float4 uSkyUpperDay;     // rgb=skyUpper, w=daylight
    float4 uSkyLowerNight;   // rgb=skyLower, w=night
    float4 uAmbientCloud;    // rgb=ambient, w=cloud
    float4 uSunDirGolden;    // xyz=sunDir, w=golden
    float4 uKeyDirShadow;    // xyz=keyDir, w=local/landscape extent (0=off, 1=single)
    float4 uKeyRadTwilight;  // rgb=keyRadiance, w=twilight
    float4 uMoonDirFlags;    // xyz=moonDir, w=hasMoon (bits: stars/aurora/clouds)
    float4 uWaterColorEmit;  // rgb=waterBodyColor, w=waterEmitScale
    float4 uWaterParams;     // x=waterY, y=waveScale, z=rainRipple, w=fogDensity
    float4 uImpactBounds;    // xy=originXZ, zw=sizeXZ
    float4 uLampPolicy;      // x=cosOuter, y=cosInner, z=minimum source radius, w=active source count
    float4 uScreenParams;    // xy=renderSize, zw=invRenderSize
    float4 uMiscFlags;       // x=isCad, y=nightOnly, z=hasImpact, w=cloudsOn
    float4 uClipReflParams;  // x=mirror pass, y=waterY, z=planarReflStrength, w=water pixel scale
    float4 uSkyParams;       // x=sunlight, y=Bruneton LUTs ready, z=cloudAltitudeKm, w=water aerial haze density
    float4 uOceanOptics;     // rgb=authored water color, w=spectral wind speed
    float4 uOceanLayout;     // xy=water center in world xz, z=water clock, w=sky contribution
    float4 uSceneFogColor;   // rgb=fog color, w=rain dim of directional and hemisphere lights
    float4 uSceneFogParams;  // xy=near/far dry haze, z=FogExp2 density
    float4 uEnvironmentView; // x=PMREM ready, y=CubeUV face, z=sky enabled, w=published sky blend (-1 until ready)
    float4 uStarBasisX;
    float4 uStarBasisY;
    float4 uStarBasisZ;
    float4 uNightSky; // x=Milky Way ready, y=sky enabled, z=star clock, w=fog opacity
    float4 uSkyView; // x=temporal view ready, y=sky exposure, z=night cloud fade
    float4 uFxViewport; // x=puff height reference in pixels, yz=motion jitter delta in NDC
    float4 uImportedWaterOriginPeriod;
    float4 uImportedWaterTangents;
    float4 uImportedWaterStrength; // x=normalStrength, y=envWetness, z=ssrEnabled, w=spotShadowMask
    float4x4 uFixtureShadowViewProj;
    float4 uFixturePoolSettings; // count, shadowed slot (-1 when disabled), power, policyRange
    float4 uFixturePoolPositions[4]; // position and directional flag
    float4 uFixturePoolDirections[4];
    float4 uFixturePoolColors[4];
    uint4 uVirtualFillInfo; // surface-only count
    float4 uVirtualFillPositionRange[24];
    float4 uVirtualFillColorIntensity[24];
    float4x4 uFixtureShadowViewProjs[4];
    float4 uOpticalParams; // x=dtSeconds, y=activeWaterY, z=livePerfMode, w=hasCustomPool
    float4 uGraphicBrush; // normalized viewport position and decaying pointer velocity
};

struct GpuLamp {
    float4 posRadius;
    float4 dirFlags;
    float4 colorIntensity;
    float4 coneRange;
};

struct GpuPbrInstance {
    float4x4 world;
    float4x4 prevWorld;
    float4 emissiveRgba;
    float4 tintFlags;
    float4 airburstStubMinSplit;
    float4 airburstStubMaxRadius;
};

struct GpuWaterBillboard {
    float4 headSize;
    float4 tailAlpha;
    float4 colorStyle;
    float4 velocityAndCrown;
};

struct CompactWaterBillboard {
    float3 head;
    uint sizeStyle;
    uint4 packed;
};

struct GpuFxParticle {
    float4 posSize;
    float4 velAlpha;
    float4 colorKind;
};

StructuredBuffer<GpuLamp> gLamps : register(t0);
StructuredBuffer<GpuPbrInstance> gInstances : register(t1);
StructuredBuffer<GpuWaterBillboard> gWater : register(t2);
StructuredBuffer<GpuFxParticle> gFx : register(t3);
Texture2D<float> gShadowMap : register(t4);
Texture2D<float4> gImpactTex : register(t5);
Texture2D<float4> gAlbedoTex : register(t6);
Texture2D<float4> gReflTex : register(t7);
Texture2DArray<float4> gOceanDisplacement : register(t8);
Texture2DArray<float4> gOceanNormal : register(t9);
Texture2D<float4> gSkyTransmittance : register(t10);
Texture3D<float4> gSkyScattering : register(t11);
Texture2D<float4> gOceanScene : register(t12);
Texture2D<float> gOceanDepth : register(t13);
Texture2D<float4> gEnvironmentPmrem : register(t15);
StructuredBuffer<float4> gNightStarCatalog : register(t17);
Texture2D<float4> gMilkyWay : register(t18);
TextureCube<float4> gPublishedSky : register(t19);
TextureCube<float4> gPreviousSky : register(t20);
Texture2D<float4> gSkyFaceColor : register(t21);
Texture2D<float4> gSkyFaceCloud : register(t22);
Texture2D<float4> gSkyViewColor : register(t23);
Texture2D<float4> gSkyViewCloud : register(t24);
Texture2D<float4> gImportedWaterNormal : register(t25);
Texture2D<float> gFixtureShadowMap : register(t26);
Texture2D<float2> gEnvironmentBrdf : register(t16);
Texture2DArray<float4> gOceanFoam : register(t14);
Texture2D<float4> gNormalTex : register(t30);
Texture2D<float4> gSurfaceTex : register(t39);
cbuffer SurfaceMaps : register(b9) {
    float uOcclusionStrength;
    float uMetalRoughMap;
};

SamplerState gLinearClamp : register(s0);
SamplerComparisonState gShadowCmp : register(s1);
SamplerState gLinearWrap : register(s2);
SamplerState gMaterialWrap : register(s3);

struct MrtOut {
    float4 color : SV_Target0;
    float2 motion : SV_Target1;
    float reactive : SV_Target2;
};

// ---------------- Fullscreen Triangle ----------------
struct FsOut {
    float4 pos : SV_Position;
    float2 uv : TEXCOORD0;
};

FsOut vs_fullscreen(uint id : SV_VertexID) {
    FsOut o;
    float2 uv = float2((id << 1) & 2, id & 2);
    o.pos = float4(uv * float2(2.0, -2.0) + float2(-1.0, 1.0), 0.9999, 1.0);
    o.uv = uv;
    return o;
}

float hash21(float2 p) {
    p = frac(p * float2(123.34, 456.21));
    p += dot(p, p + 45.32);
    return frac(p.x * p.y);
}

float valueNoise(float2 p) {
    float2 i = floor(p);
    float2 f = frac(p);
    f = f * f * (3.0 - 2.0 * f);
    float a = hash21(i);
    float b = hash21(i + float2(1.0, 0.0));
    float c = hash21(i + float2(0.0, 1.0));
    float d = hash21(i + float2(1.0, 1.0));
    return lerp(lerp(a, b, f.x), lerp(c, d, f.x), f.y);
}

float fbmClouds(float2 p) {
    float v = 0.0;
    float a = 0.5;
    for (int i = 0; i < 4; ++i) {
        v += a * valueNoise(p);
        p = p * 2.03 + float2(13.1, 7.7);
        a *= 0.5;
    }
    return v;
}

/*
 * HLSL adaptation of the Bruneton table lookup used by the bundled
 * @takram/three-atmosphere 0.19.1 SkyMaterial. The original notice is in
 * sky-atmosphere.js and is also retained here.
 *
 * Copyright (c) 2017 Eric Bruneton. All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are met:
 * 1. Redistributions of source code must retain the above copyright notice,
 *    this list of conditions and the following disclaimer.
 * 2. Redistributions in binary form must reproduce the above copyright
 *    notice, this list of conditions and the following disclaimer in the
 *    documentation and/or other materials provided with the distribution.
 * 3. Neither the name of the copyright holders nor the names of its
 *    contributors may be used to endorse or promote products derived from
 *    this software without specific prior written permission.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
 * AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
 * IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
 * ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT OWNER OR CONTRIBUTORS BE
 * LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
 * CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
 * SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
 * INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
 * CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
 * ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
 * POSSIBILITY OF SUCH DAMAGE.
 */
static const float SKY_BOTTOM_KM = 6360.0;
static const float SKY_TOP_KM = 6420.0;
static const float SKY_HORIZON_KM = 875.67117;
static const float SKY_SUN_RADIUS = 0.004675;
static const float SKY_PI = 3.141592653589793;

float atmosphereTexel(float value, float size) {
    return (0.5 + value * (size - 1.0)) / size;
}

float atmosphereDistanceToTop(float radius, float zenith) {
    return max(0.0, -radius * zenith +
        sqrt(max(radius * radius * (zenith * zenith - 1.0) + SKY_TOP_KM * SKY_TOP_KM, 0.0)));
}

float3 atmosphereTransmittance(float radius, float zenith, float rho) {
    float dMin = SKY_TOP_KM - radius;
    float dMax = rho + SKY_HORIZON_KM;
    float u = (atmosphereDistanceToTop(radius, zenith) - dMin) / max(0.001, dMax - dMin);
    return gSkyTransmittance.SampleLevel(gLinearClamp,
        float2(atmosphereTexel(u, 256.0), atmosphereTexel(rho / SKY_HORIZON_KM, 64.0)), 0.0).rgb;
}

float4 atmosphereScattering(float radius, float zenith, float solarZenith, float cosPhase, float rho) {
    float dMin = SKY_TOP_KM - radius;
    float dMax = rho + SKY_HORIZON_KM;
    float uMu = 0.5 + 0.5 * atmosphereTexel(
        (atmosphereDistanceToTop(radius, zenith) - dMin) / max(0.001, dMax - dMin), 64.0);
    float a = (atmosphereDistanceToTop(SKY_BOTTOM_KM, solarZenith) - 60.0) / (SKY_HORIZON_KM - 60.0);
    float A = (atmosphereDistanceToTop(SKY_BOTTOM_KM, -0.5) - 60.0) / (SKY_HORIZON_KM - 60.0);
    float uSun = atmosphereTexel(max(1.0 - a / A, 0.0) / (1.0 + a), 32.0);
    float uRadius = atmosphereTexel(rho / SKY_HORIZON_KM, 32.0);
    float phaseCell = (cosPhase + 1.0) * 3.5;
    float lo = floor(phaseCell);
    float4 low = gSkyScattering.SampleLevel(gLinearClamp, float3((lo + uSun) / 8.0, uMu, uRadius), 0.0);
    float4 high = gSkyScattering.SampleLevel(gLinearClamp, float3((lo + 1.0 + uSun) / 8.0, uMu, uRadius), 0.0);
    return lerp(low, high, frac(phaseCell));
}

float3 atmosphereSkyRadiance(float3 origin, float3 ray, float3 sun, float fragmentAngle, bool showSun) {
    // The workspace's commercial sky places its local plane 50 m above the reference radius.
    float3 camera = float3(origin.x, -origin.z, origin.y + 6360050.0) * 0.001;
    float3 direction = float3(ray.x, -ray.z, ray.y);
    float3 sunDirection = float3(sun.x, -sun.z, sun.y);
    float radius = length(camera);
    float rMu = dot(camera, direction);
    float distanceToBoundary = -rMu - sqrt(max(rMu * rMu - radius * radius + SKY_TOP_KM * SKY_TOP_KM, 0.0));
    if (distanceToBoundary > 0.0) {
        camera += direction * distanceToBoundary;
        radius = SKY_TOP_KM;
        rMu += distanceToBoundary;
    } else if (radius > SKY_TOP_KM) return 0.0;
    float cosPhase = clamp(dot(direction, sunDirection), -1.0, 1.0);
    float rho = sqrt(max(radius * radius - SKY_BOTTOM_KM * SKY_BOTTOM_KM, 0.0));
    float zenith = clamp(rMu / radius, -1.0, 1.0);
    float4 scattering = atmosphereScattering(radius, zenith, dot(camera, sunDirection) / radius, cosPhase, rho);
    float3 singleMie = 0.0;
    if (scattering.r >= 0.00001)
        singleMie = scattering.rgb * (scattering.a / scattering.r) *
            (0.005802 / float3(0.005802, 0.013558, 0.0331));
    float g = 0.8;
    float rayleighPhase = (3.0 / (16.0 * SKY_PI)) * (1.0 + cosPhase * cosPhase);
    float miePhase = (3.0 / (8.0 * SKY_PI)) * (1.0 - g * g) / (2.0 + g * g) *
        (1.0 + cosPhase * cosPhase) / pow(1.0 + g * g - 2.0 * g * cosPhase, 1.5);
    const float3 sunToLum = float3(98242.786222, 69954.398112, 66475.012354);
    const float3 skyToLum = float3(114974.916437, 71305.954816, 65310.548555);
    float scale = dot(float3(0.2126, 0.7152, 0.0722), sunToLum);
    float3 radiance = (scattering.rgb * rayleighPhase + singleMie * miePhase) * skyToLum / scale;
    if (showSun && cosPhase > cos(SKY_SUN_RADIUS)) {
        float disk = 1.0 - smoothstep(SKY_SUN_RADIUS - fragmentAngle, SKY_SUN_RADIUS, acos(cosPhase));
        float3 solar = float3(1.474, 1.8504, 1.91198) * sunToLum /
            (scale * SKY_PI * SKY_SUN_RADIUS * SKY_SUN_RADIUS);
        radiance += atmosphereTransmittance(radius, zenith, rho) * solar * disk;
    }
    return radiance;
}

float commercialSkyExposure() {
    return 10.0 * max(uSkyParams.x, 0.0) * pow(400.0, saturate(uSkyLowerNight.w));
}

)HLSL" R"HLSL(
float3 nightSkyOverlay(float3 ray, float cloud, bool faint, float pixelAngle);

float4 publishedSky(float3 ray, bool newest) {
    float4 current = gPublishedSky.SampleLevel(gLinearClamp, ray, 0.0);
    if (newest || uEnvironmentView.w >= 0.999) return current;
    return lerp(gPreviousSky.SampleLevel(gLinearClamp, ray, 0.0), current, uEnvironmentView.w);
}

float3 workspaceSkyFog(float3 color, float3 ray) {
    return lerp(color, uSceneFogColor.rgb, uNightSky.w * exp(-max(0.0, ray.y) * uSceneFogParams.w));
}

float auroraNight() {
    bool enabled = (((uint)(uMoonDirFlags.w + 0.5)) & 4u) != 0u;
    bool shaded = uFxViewport.w < 0.5 || uFxViewport.w >= 1.5;
    return (enabled && shaded && uMiscFlags.y < 0.5 && uProj[3][3] < 0.5)
        ? saturate(uSkyLowerNight.w) * saturate(uSkyParams.x) : 0.0;
}

float workspaceCloudMask(float3 dir) {
    if (uMiscFlags.w <= 0.5 || dir.y <= 0.03) return 0.0;
    float2 uv = dir.xz / (dir.y + 0.25) * uSkyParams.z
        + float2(uCamPosTime.w * 0.015, uCamPosTime.w * 0.008);
    float cover = saturate(uAmbientCloud.w) * (1.0 - smoothstep(0.1, 0.8, uSkyLowerNight.w));
    return smoothstep(1.0 - cover, 1.0 - cover + 0.32, fbmClouds(uv)) *
        smoothstep(0.03, 0.22, dir.y) * 0.72;
}

float3 painterClearSky(float3 dir, float sunFacing, float night) {
    float height = saturate(dir.y);
    float3 horizon = float3(0.68, 0.87, 1.08);
    float3 blue = float3(0.15, 0.47, 0.83);
    float3 zenith = float3(0.068, 0.25, 0.58);
    float3 daySky = lerp(horizon, blue, smoothstep(0.0, 0.26, height));
    daySky = lerp(daySky, zenith, pow(saturate((height - 0.26) / 0.74), 0.64));
    float3 nightSky = lerp(float3(0.040, 0.057, 0.106), float3(0.010, 0.017, 0.052), pow(height, 0.52));
    float glow = pow(sunFacing, 7.0) * 0.11 + pow(sunFacing, 40.0) * 0.20;
    daySky += float3(1.0, 0.91, 0.79) * glow;
    return lerp(daySky, nightSky, night);
}

struct CloudViewFootprint {
    float2 lo;
    float2 hi;
    float2 highWeight;
};

CloudViewFootprint cloudViewFootprint(float2 uv, float2 size) {
    float2 texel = uv * size - 0.5;
    float2 base = floor(texel);
    float2 f = texel - base;
    float2 rest = 1.0 - f;
    float2 outerLo = rest * rest * rest * (1.0 / 6.0);
    float2 outerHi = f * f * f * (1.0 / 6.0);
    float2 innerLo = (4.0 + f * f * (3.0 * f - 6.0)) * (1.0 / 6.0);
    float2 lowWeight = outerLo + innerLo;
    float2 highWeight = 1.0 - lowWeight;
    CloudViewFootprint footprint;
    footprint.lo = (base - 0.5 + innerLo / lowWeight) / size;
    footprint.hi = (base + 1.5 + outerHi / highWeight) / size;
    footprint.highWeight = highWeight;
    return footprint;
}

float4 filterCloudView(Texture2D<float4> sourceTexture, CloudViewFootprint footprint) {
    // Four bilinear reads reconstruct the positive bicubic footprint without ringing at silhouettes.
    float4 lo = lerp(sourceTexture.SampleLevel(gLinearClamp, footprint.lo, 0.0),
        sourceTexture.SampleLevel(gLinearClamp, float2(footprint.hi.x, footprint.lo.y), 0.0), footprint.highWeight.x);
    float4 hi = lerp(sourceTexture.SampleLevel(gLinearClamp, float2(footprint.lo.x, footprint.hi.y), 0.0),
        sourceTexture.SampleLevel(gLinearClamp, footprint.hi, 0.0), footprint.highWeight.x);
    return lerp(lo, hi, footprint.highWeight.y);
}

void samplePainterCloudView(float2 uv, out float3 aerial, out float4 volume) {
    [branch] if (uSkyView.z <= 0.001 || uAmbientCloud.w <= 0.001) {
        aerial = gSkyViewColor.SampleLevel(gLinearClamp, uv, 0.0).rgb;
        volume = gSkyViewCloud.SampleLevel(gLinearClamp, uv, 0.0);
        return;
    }
    uint width, height;
    gSkyViewCloud.GetDimensions(width, height);
    CloudViewFootprint footprint = cloudViewFootprint(uv, float2(width, height));
    // Filter both with identical weights so the composed-minus-cloud aerial term stays aligned.
    aerial = filterCloudView(gSkyViewColor, footprint).rgb;
    volume = filterCloudView(gSkyViewCloud, footprint);
}

// Grade Takram's premultiplied radiance in place. Its integrated transmittance owns coverage and occlusion.
float3 painterVolumeSky(float3 ray, float3 aerial, float4 volume, float exposure, float night, out float opacity) {
    float alpha = saturate(volume.a);
    float overhead = smoothstep(0.01, 0.20, ray.y);
    opacity = alpha;
    float3 cloud = max(volume.rgb * exposure, 0.0);
    float3 behindCloud = max(aerial * exposure - cloud, 0.0);
    float sunFacing = saturate(dot(ray, normalize(uSunDirGolden.xyz)));
    float3 clearSky = painterClearSky(ray, sunFacing, night);
    float3 sky = lerp(behindCloud, clearSky * (1.0 - opacity), lerp(0.58, 0.62, overhead));

    float intensity = dot(cloud, float3(0.2126, 0.7152, 0.0722)) / max(0.015, alpha);
    float light = intensity / (intensity + 0.72);
    float direct = smoothstep(0.29, 0.77, light);
    float3 underside = float3(0.66, 0.79, 0.97);
    float3 silver = lerp(float3(0.92, 0.95, 1.01), float3(1.04, 0.94, 0.80), sunFacing * sunFacing);
    float3 grade = lerp(underside, silver, direct);
    float3 dayCloud = cloud * grade / (1.0 + intensity * 0.27);
    float3 nightCloud = cloud * float3(0.63, 0.78, 1.02) / (1.0 + intensity * 0.22);
    return sky + lerp(dayCloud, nightCloud, night);
}

// Shared scene-linear sky radiance used for the display and environment capture.
float3 workspaceSky(float3 dir, bool showSun, bool faintStars) {
    float h = saturate(dir.y);
    float3 sky = lerp(uSkyLowerNight.rgb, uSkyUpperDay.rgb, pow(h, 0.52));

    // Sun disc + Mie glow
    float sunDot = dot(dir, normalize(uSunDirGolden.xyz));
    if (uSkyParams.y > 0.5) {
        float fragmentAngle = max(0.00001, length(ddx(dir) - ddy(dir)));
        float3 physical = atmosphereSkyRadiance(
            uCamPosTime.xyz, dir, uSunDirGolden.xyz, fragmentAngle, showSun);
        sky = max(physical * commercialSkyExposure(), 0.0);
    } else if (showSun) {
        float sunHalo = pow(saturate(sunDot), 18.0) * 0.45 + pow(saturate(sunDot), 320.0) * 4.5;
        sky += uKeyRadTwilight.rgb * sunHalo * saturate(uSunDirGolden.y * 5.0 + 0.35);
    }

    uint skyFlags = (uint)(uMoonDirFlags.w + 0.5);
    bool showStars = (skyFlags & 2u) != 0u;

    float cloud = workspaceCloudMask(dir);
    if (cloud > 0.0) {
        float3 cloudLit = uAmbientCloud.rgb * 1.45 + uKeyRadTwilight.rgb * (0.35 + 0.55 * saturate(sunDot * 0.5 + 0.5));
        sky = lerp(sky, cloudLit, cloud);
    }
    float pixelAngle = 2.0 * uScreenParams.w / abs(uProj[1][1]);
    sky += nightSkyOverlay(dir, cloud, faintStars && showStars, pixelAngle);
    return max(workspaceSkyFog(sky, dir), 0.0);
}

// Screen-space disturbance is local to the interactive preview. It never changes fixture data.
float2 graphicBrushOffset(float2 uv) {
    float aspect = uScreenParams.x * uScreenParams.w;
    float2 toPoint = (uv - uGraphicBrush.xy) * float2(aspect, 1.0);
    float radius2 = dot(toPoint, toPoint);
    float local = saturate(1.0 - radius2 * 37.0);
    float strength = length(uGraphicBrush.zw);
    float2 velocity = uGraphicBrush.zw + (toPoint + float2(-toPoint.y, toPoint.x) * 0.5) * (strength * 4.0);
    return velocity * local * local * float2(1.0 / max(aspect, 0.1), 1.0) * 0.024;
}

float3 graphicHorizon() {
    return lerp(float3(0.026, 0.029, 0.046), float3(0.355, 0.342, 0.326), saturate(uSkyUpperDay.w));
}

float graphicSkyHash(float2 cell, float salt) {
    float3 h = frac(float3(cell.xyx) * float3(0.1031, 0.1137, 0.0973) + salt);
    h += dot(h, h.yzx + 19.19);
    return frac((h.x + h.z) * h.y);
}

)HLSL" R"HLSL(
float graphicCloudLobe(float2 p, float2 center, float2 radius) {
    return (length((p - center) / radius) - 1.0) * min(radius.x, radius.y);
}

float graphicCloudJoin(float a, float b) {
    float join = saturate(1.0 - abs(a - b) * 6.0);
    return min(a, b) - join * join * (1.0 / 24.0);
}

float graphicCloudParticles(float2 p, float2 footprint, float seed, float density) {
    float2 coord = p * float2(21.0, 18.0);
    float2 id = floor(coord);
    float2 mark = float2(graphicSkyHash(id, seed), graphicSkyHash(id, seed + 0.37));
    float rank = graphicSkyHash(id, seed + 0.61);
    float2 q = frac(coord) - 0.5 - (mark - 0.5) * 0.52;
    float width = clamp(max(footprint.x * 21.0, footprint.y * 18.0), 0.025, 0.72);
    float radius = lerp(0.045, 0.19, rank);
    float dotMask = 1.0 - smoothstep(max(0.0, radius - width * 0.42), radius + width * 0.62, length(q));
    return dotMask * saturate(radius / width) * smoothstep(0.48, 0.76, mark.x + density * 0.27);
}

// Longitude wraps at an integral cell count. Each silhouette closes inside its own cell,
// so neither the wrap nor the animated cell boundaries can split a cloud.
float4 graphicCloudBank(float2 world, float2 pixel, float cover, float horizonLight, float4 bank, bool detailed) {
    float cell = world.x * bank.x + bank.w - uCamPosTime.w * bank.z;
    float index = floor(cell);
    index -= floor(index / bank.x) * bank.x;
    float2 identity = float2(index, bank.w);
    float seed = graphicSkyHash(identity, 0.23);
    float shape = graphicSkyHash(identity, 0.59);
    float occupied = smoothstep(0.10 + seed * 0.62, 0.28 + seed * 0.62, cover);
    [branch] if (occupied <= 0.001) return 0.0;

    float width = lerp(0.205, 0.297, shape);
    float height = lerp(0.062, 0.102, seed) * lerp(1.0, 0.76, step(0.22, bank.y));
    float bottom = bank.y + 0.027 * sin(index * (2.0 * SKY_PI / bank.x) * 3.0 + bank.w);
    float2 p = float2((frac(cell) - 0.5 - (seed - 0.5) * 0.104) / width,
                      (world.y - bottom) / height);
    [branch] if (abs(p.x) > 1.40 || p.y < -0.63 || p.y > 1.51) return 0.0;

    float shell = graphicCloudLobe(p, float2(-0.57, 0.00), float2(0.56, 0.43));
    shell = graphicCloudJoin(shell, graphicCloudLobe(p, float2(-0.23, 0.28 + shape * 0.14), float2(0.48, 0.63)));
    shell = graphicCloudJoin(shell, graphicCloudLobe(p, float2(0.21, 0.48 + seed * 0.22), float2(0.49, 0.68)));
    shell = graphicCloudJoin(shell, graphicCloudLobe(p, float2(0.66, 0.22), float2(0.51, 0.51)));
    float belly = -0.29 + p.x * 0.075 + sin(p.x * 3.8 + shape * 5.0) * 0.081;
    shell = max(shell, belly - p.y);
    float2 footprint = pixel * float2(bank.x / width, 1.0 / height);
    float aa = clamp(max(footprint.x, footprint.y) * 0.68, 0.012, 0.14);
    float interior = 1.0 - smoothstep(-aa, aa, shell);
    float amount = occupied * interior * smoothstep(0.019, 0.057, world.y);
    float lift = smoothstep(-0.30, 1.23, p.y - p.x * (horizonLight - 0.50) * 0.23);
    float rim = exp2(-abs(shell) * 22.0) * smoothstep(0.03, 0.71, p.y);
    float wash = saturate(0.15 + lift * 0.65 + rim * 0.12);
    float accents = 0.0;
    [branch] if (detailed && amount > 0.001) {
        float grain = graphicCloudParticles(p, footprint, seed, lift);
        float2 arc = (p - float2(0.19, 0.48 + seed * 0.22)) / float2(0.48, 0.65);
        float breaks = smoothstep(0.33, 0.77, 0.5 + 0.5 * sin(arc.x * 10.0 + shape * 7.0));
        float stroke = 1.0 - smoothstep(0.014, 0.026 + aa, abs(length(arc) - 0.83));
        accents = grain * (0.45 + 0.35 * lift) + stroke * breaks * smoothstep(0.44, 0.81, arc.y) * 0.36;
    }
    float day = saturate(uSkyUpperDay.w);
    float3 blue = lerp(float3(0.103, 0.120, 0.188), float3(0.212, 0.237, 0.316), horizonLight);
    float3 pearl = lerp(float3(0.622, 0.650, 0.730), float3(0.935, 0.880, 0.775), horizonLight * 0.52);
    float3 lit = lerp(blue, pearl, wash) + float3(0.85, 0.84, 0.88) * accents * 0.16;
    float3 night = lerp(float3(0.016, 0.019, 0.036), float3(0.110, 0.119, 0.180), wash);
    night += float3(0.55, 0.57, 0.72) * accents * 0.10;
    float opacity = amount * lerp(0.79, 0.91, lift);
    return float4(lerp(night, lit, day) * opacity, opacity);
}

float4 graphicCloudField(float3 dir, float az, bool detailed) {
    float cover = saturate(uAmbientCloud.w);
    [branch] if (uMiscFlags.w <= 0.5 || cover <= 0.001) return 0.0;
    // World angular distances use direction derivatives, which stay continuous at atan2's wrap.
    float delta = length(ddx(dir.xz)) + length(ddy(dir.xz));
    float2 pixel = max(float2(delta / max(length(dir.xz), 0.25) / (2.0 * SKY_PI), fwidth(dir.y)), 0.0001);
    float2 world = float2(az / (2.0 * SKY_PI) + 0.5, dir.y);
    [branch] if (world.y <= 0.019 || world.y >= 0.51) return 0.0;
    float facing = saturate(0.5 + 0.5 * dot(dir, normalize(uSunDirGolden.xyz)));
    float4 farBank = graphicCloudBank(world, pixel, cover, facing, float4(15.0, 0.255, 0.015, 3.37), detailed);
    float4 nearBank = graphicCloudBank(world, pixel, cover, facing, float4(11.0, 0.101, 0.012, 0.83), detailed);
    return nearBank + farBank * (1.0 - nearBank.a);
}

float3 graphicSkyField(float3 dir, float2 uv, bool mainView, out float cloud) {
    float day = saturate(uSkyUpperDay.w);
    float h = max(dir.y, 0.0);
    float az = atan2(dir.x, dir.z);
    float t = uCamPosTime.w;
    float3 mid = lerp(float3(0.019, 0.021, 0.045), float3(0.132, 0.152, 0.208), day);
    float3 high = lerp(float3(0.009, 0.009, 0.024), float3(0.058, 0.068, 0.122), day);
    float3 sky = lerp(graphicHorizon(), mid, smoothstep(0.0, 0.14, h));
    sky = lerp(sky, high, smoothstep(0.10, 0.47, h));
    float4 clouds = graphicCloudField(dir, az, mainView);
    cloud = clouds.a;
    sky = sky * (1.0 - cloud) + clouds.rgb;
    if (!mainView) return sky;
    float2 brush = graphicBrushOffset(uv);
    az -= brush.x * 1.4;
    h += brush.y * 0.78;
    // Two gently curving stellar streams. Nodes cluster around them, with quiet intervals between.
    float lane = 0.135 + 0.076 * sin(az * 3.0 + 0.18 * sin(t * 0.052)) + 0.025 * sin(az * 9.0);
    float crossing = 0.26 + 0.10 * sin(az * 2.0 + 1.9 + 0.12 * sin(t * 0.067));
    // A thin divided stream crosses the main path, with the two strands exchanging sides.
    float braid = 0.011 * sin(az * 16.0 + sin(az * 3.0) + t * 0.038);
    float alongLane = h - lane;
    float dist = min(abs(abs(alongLane) - abs(braid)), abs(h - crossing));
    float belt = exp2(-dist * dist * 280.0);
    float2 coord = float2((az / (2.0 * SKY_PI) + 0.5) * 110.0, (h - lane * 0.55) * 30.0);
    float2 id = floor(coord);
    id.x -= floor(id.x / 110.0) * 110.0;
    float sx = graphicSkyHash(id, 0.12), sy = graphicSkyHash(id, 0.45);
    float2 q = frac(coord) - 0.5 - (float2(sx, sy) - 0.5) * 0.57;
    float2 pixel = max(fwidth(coord), 0.001);
    // A stable identity per node supports camera parallax and continuous pulse, without letter-cell swaps.
    float rank = graphicSkyHash(id, 0.73);
    float pulse = 0.74 + 0.26 * sin(t * 0.42 + sy * 23.0);
    float radius = lerp(0.015, 0.095, rank * rank);
    float d = length(q);
    float aa = clamp(max(pixel.x, pixel.y) * 0.6, 0.003, 0.14);
    float dotMask = 1.0 - smoothstep(max(0.0, radius - aa), radius + aa, d);
    float symbol = dotMask;
    if (rank > 0.88 && belt > 0.18) {
        float2 tri = float2(q.x, q.y * (sy < 0.5 ? -1.0 : 1.0));
        float triDist = max(abs(tri.x) * 0.866025 + tri.y * 0.5, -tri.y) - radius * 0.90;
        float stroke = 1.0 - smoothstep(0.005, 0.005 + aa, abs(triDist));
        symbol = lerp(dotMask * 0.55, stroke + dotMask * 0.18, smoothstep(0.18, 0.55, belt));
    }
    float density = smoothstep(0.36, 0.75, sx + belt * 0.35);
    float envelope = smoothstep(0.008, 0.055, h);
    float3 pearl = lerp(float3(0.66,0.70,0.85), float3(1.00,0.66,0.32), smoothstep(0.73,0.96,sy));
    // Fine points share the stream but keep independent, stable positions as the camera turns.
    float2 dustCoord = float2((az / (2.0 * SKY_PI) + 0.5) * 488.0, (h - lane) * 80.0);
    float2 dustId = floor(dustCoord);
    dustId.x -= floor(dustId.x / 488.0) * 488.0;
    float2 dustSeed = float2(graphicSkyHash(dustId, 0.26), graphicSkyHash(dustId, 0.61));
    float2 dustDelta = frac(dustCoord) - 0.5 - (dustSeed - 0.5) * 0.74;
    float dustAA = clamp(max(fwidth(dustCoord.x), fwidth(dustCoord.y)), 0.018, 0.31);
    float dustRadius = 0.035 + 0.082 * dustSeed.x * dustSeed.x;
    float dust = (1.0 - smoothstep(max(0.0, dustRadius - dustAA * 0.5), dustRadius + dustAA * 0.5, length(dustDelta)))
        * saturate(dustRadius / dustAA) * exp2(-dist * dist * 3400.0);
    float strand = exp2(-dist * dist * 570000.0)
                 * smoothstep(0.22, 0.88, 0.5 + 0.5 * sin(az * 11.0 + 0.2 * sin(t * 0.065)));
    float3 stardust = lerp(float3(0.42,0.48,0.69), float3(0.75,0.62,0.49), smoothstep(-0.006, 0.006, alongLane));
    sky += envelope * (1.0 - cloud) *
        (pearl * symbol * pulse * density * (0.25 + 0.80 * belt) + stardust * (dust * 0.66 + strand * 0.15));
    return sky;
}

MrtOut ps_sky(FsOut i) {
    MrtOut o;
    o.motion = 0.0;
    o.reactive = 0.0;
    if (uMiscFlags.x > 0.5) {
        o.color = float4(0.004, 0.008, 0.018, 1.0);
    } else if (uMiscFlags.y > 0.5 || uEnvironmentView.z <= 0.5) {
        o.color = float4(0.0, 0.0, 0.0, 1.0);
    } else {
        float2 ndc = float2(i.uv.x * 2.0 - 1.0, 1.0 - i.uv.y * 2.0);
        float4 wFar = mul(uInvViewProj, float4(ndc, 1.0, 1.0));
        float3 dir = normalize(wFar.xyz / max(abs(wFar.w), 1e-5) - uCamPosTime.xyz);
        bool is_main = uClipReflParams.x < 0.5;
        float rmode = uFxViewport.w;
        float3 color;
        if (rmode > 0.5 && rmode < 1.5) {
            float cloud;
            color = graphicSkyField(dir, i.uv, is_main, cloud);
            if (is_main) {
                float pixelAngle = 2.0 * uScreenParams.w / abs(uProj[1][1]);
                color += nightSkyOverlay(dir, cloud, true, pixelAngle) * (1.0 - saturate(uSkyUpperDay.w)) * 0.24;
            }
        } else if (rmode >= 1.5) {
            float night = saturate(uSkyLowerNight.w);
            float cloud = 0.0;
            if (is_main && uSkyView.x > 0.5) {
                float2 uv = float2(i.uv.x, 1.0 - i.uv.y);
                float3 aerial;
                float4 volume;
                samplePainterCloudView(uv, aerial, volume);
                color = painterVolumeSky(dir, aerial, volume, uSkyView.y, night, cloud);
            } else if (!is_main && uEnvironmentView.w >= 0.0) {
                color = publishedSky(dir, false).rgb;
            } else {
                color = painterClearSky(dir, saturate(dot(dir, normalize(uSunDirGolden.xyz))), night);
            }
            if (is_main) {
                float pixelAngle = 2.0 * uScreenParams.w / abs(uProj[1][1]);
                bool faintStars = ((uint)(uMoonDirFlags.w + 0.5) & 2u) != 0u;
                color += nightSkyOverlay(dir, cloud, faintStars, pixelAngle) * 1.15;
            }
            color = workspaceSkyFog(color, dir);
        } else if (is_main && uSkyView.x > 0.5) {
            float2 uv = float2(i.uv.x, 1.0 - i.uv.y);
            float cloud = saturate(gSkyViewCloud.SampleLevel(gLinearClamp, uv, 0.0).a * uSkyView.z);
            color = gSkyViewColor.SampleLevel(gLinearClamp, uv, 0.0).rgb * uSkyView.y;
            // #404 SEAL-HANDOFF §7: Cool silver-blue moonlight ambient/scattering floor on night clouds so cloud volume reads dimensionally (never black cutouts!)
            float nightF = saturate(uSkyLowerNight.w);
            if (nightF > 0.05 && cloud > 0.01) {
                float moonDot = saturate(dot(dir, normalize(uMoonDirFlags.xyz)));
                float3 moonCloud = lerp(float3(0.012, 0.024, 0.052), float3(0.068, 0.108, 0.185),
                                        pow(moonDot, 3.0) * 0.62 + smoothstep(0.15, 0.85, cloud) * 0.38);
                color += moonCloud * (cloud * nightF * 0.85);
            }
            float pixelAngle = 2.0 * uScreenParams.w / abs(uProj[1][1]);
            bool faintStars = ((uint)(uMoonDirFlags.w + 0.5) & 2u) != 0u;
            color += nightSkyOverlay(dir, cloud, faintStars, pixelAngle);
            // Horizon Forbidden West cerulean-sapphire zenith & warm amber-peach alpine golden-hour horizon
            float dayF = saturate(uSkyUpperDay.w);
            float sunDot0 = saturate(dot(dir, normalize(uSunDirGolden.xyz)));
            float3 aaaTint = lerp(float3(1.26, 0.94, 0.72), float3(0.56, 0.84, 1.48), pow(saturate(dir.y), 0.42));
            color *= lerp(float3(1.0, 1.0, 1.0), aaaTint, dayF * 0.82);
            color += float3(1.0, 0.58, 0.24) * (pow(sunDot0, 5.0) * (1.0 - saturate(dir.y * 2.0)) * dayF * 0.48);
            color = workspaceSkyFog(color, dir);
        } else if (!is_main && uEnvironmentView.w >= 0.0) {
            float sunElMirror = smoothstep(0.02, 0.22, uSunDirGolden.y);
            float3 nightMirrorSky = lerp(float3(0.005, 0.012, 0.036), float3(0.014, 0.032, 0.082), pow(saturate(dir.y), 0.55));
            // The reflection pass already has the cloud cube with the animated curtain.
            color = lerp(nightMirrorSky, workspaceSkyFog(publishedSky(dir, false).rgb, dir),
                         max(sunElMirror, 0.8 * auroraNight()));
        } else {
            color = workspaceSky(dir, is_main, is_main);
        }
        // Keep a little twilight below the curtain. Between the horizon and the
        // far clip of the sea there is only sky, even when looking down at water.
        [branch] if (auroraNight() > 0.0) {
            float haze = exp2(-max(dir.y, 0.0) * 6.0) * smoothstep(-0.035, 0.0, dir.y);
            color += float3(0.033, 0.076, 0.172) * (haze * auroraNight());
        }
        o.color = float4(color, 1.0);
    }
    return o;
}

// Base faces use the 90-degree capture in Three r185 PMREMGenerator.fromScene.
float4 ps_sky_cube_uv(FsOut i) : SV_Target0 {
    uint face = (uint)uEnvironmentView.y;
    float3 ray = normalize(sky_cube_uv_direction(i.uv, face));
    float3 color = uEnvironmentView.w >= 0.0
        ? workspaceSkyFog(publishedSky(ray, true).rgb, ray) : workspaceSky(ray, false, false);
    return float4(color, 1.0);
}

float4 ps_sky_publish_face(FsOut i) : SV_Target0 {
    float2 ndc = i.uv * float2(2.0, -2.0) + float2(-1.0, 1.0);
    float4 world = mul(uInvViewProj, float4(ndc, 1.0, 1.0));
    float3 ray = normalize(world.xyz / max(abs(world.w), 0.00001) - uCamPosTime.xyz);
    int3 pixel = int3(int2(i.pos.xy), 0);
    float4 volume = gSkyFaceCloud.Load(pixel);
    float3 aerial = gSkyFaceColor.Load(pixel).rgb;
    float cloud = saturate(volume.a * uClipReflParams.x);
    float3 color = aerial * uClipReflParams.y;
    if (uFxViewport.w >= 1.5) {
        color = painterVolumeSky(ray, aerial, volume, uClipReflParams.y, uSkyLowerNight.w, cloud);
    }
    color += nightSkyOverlay(ray, cloud, false, 0.0);
    return float4(color, 1.0 - cloud);
}

)HLSL" R"HLSL(
// ---------------- Pass 1: Shadow Depth ----------------
struct PbrIn {
    float3 pos : POSITION;
    float3 normal : NORMAL;
    float3 color : COLOR;
    float metallic : TEXCOORD0;
    float roughness : TEXCOORD1;
    float2 uv : TEXCOORD2;
    uint instId : SV_InstanceID;
};

float4 vs_shadow(PbrIn v) : SV_Position {
    GpuPbrInstance inst = gInstances[v.instId];
    float4 wp = mul(inst.world, float4(v.pos, 1.0));
    return mul(uLightViewProj, wp);
}

// ---------------- Pass 3: Instanced PBR + Optical Emissive ----------------
struct PbrVsOut {
    float4 pos : SV_Position;
    float3 worldPos : TEXCOORD0;
    float3 worldNormal : TEXCOORD1;
    float3 color : TEXCOORD2;
    float2 matMR : TEXCOORD3;
    float4 emissive : TEXCOORD4;
    float4 tintFlags : TEXCOORD5;
    float4 currClip : TEXCOORD6;
    float4 prevClip : TEXCOORD7;
    float2 uv : TEXCOORD8;
    float3 bindPos : TEXCOORD9;
    nointerpolation float4 airburstStubMinSplit : TEXCOORD10;
    nointerpolation float4 airburstStubMaxRadius : TEXCOORD11;
};

// Both shaders must produce exactly the same depth for the EQUAL shading pass.
precise float4 pbrClipPosition(float4x4 world, float3 position, out float4 worldPosition) {
    worldPosition = mul(world, float4(position, 1.0));
    return mul(uViewProj, worldPosition);
}

// Depth and cutout use only these varyings. The full PBR shader also emits
// motion, world normals and material outputs that this pass never reads.
// See Microsoft DirectX-Graphics-Samples MiniEngine/Model/Shaders/DepthOnlyVS.hlsl.
struct PbrDepthOut {
    float4 pos : SV_Position;
    float2 uv : TEXCOORD0;
    float3 bindPos : TEXCOORD1;
    nointerpolation float4 airburstStubMinSplit : TEXCOORD2;
    nointerpolation float4 airburstStubMaxRadius : TEXCOORD3;
};

PbrDepthOut vs_pbr_depth(PbrIn v) {
    PbrDepthOut o;
    const GpuPbrInstance inst = gInstances[v.instId];
    float4 wp;
    o.pos = pbrClipPosition(inst.world, v.pos, wp);
    o.uv = v.uv;
    o.bindPos = v.pos;
    o.airburstStubMinSplit = inst.airburstStubMinSplit;
    o.airburstStubMaxRadius = inst.airburstStubMaxRadius;
    return o;
}

PbrVsOut vs_pbr(PbrIn v) {
    PbrVsOut o;
    GpuPbrInstance inst = gInstances[v.instId];
    float4 wp;
    o.pos = pbrClipPosition(inst.world, v.pos, wp);
    float4 prevWp = mul(inst.prevWorld, float4(v.pos, 1.0));
    o.currClip = o.pos;
    o.prevClip = mul(uPrevViewProj, prevWp);
    o.worldPos = wp.xyz;
    float3x3 basis = (float3x3)inst.world;
    float3 normal = mul(basis, v.normal);
    if (inst.airburstStubMaxRadius.w == -4.0) {
        // Inverse transpose up to a positive scalar for a non-uniformly
        // scaled scene asset. Respect negative determinant transforms too.
        float3 cofactor = cross(basis[1], basis[2]);
        float det = dot(basis[0], cofactor);
        if (abs(det) > 1e-12) {
            float3x3 adjT = float3x3(cofactor, cross(basis[2], basis[0]), cross(basis[0], basis[1]));
            normal = mul(adjT, v.normal) * sign(det);
        }
    }
    o.worldNormal = normalize(normal);
    o.color = v.color;
    o.matMR = float2(v.metallic, v.roughness);
    o.emissive = inst.emissiveRgba;
    o.tintFlags = inst.tintFlags;
    o.uv = v.uv;
    o.bindPos = v.pos;
    o.airburstStubMinSplit = inst.airburstStubMinSplit;
    o.airburstStubMaxRadius = inst.airburstStubMaxRadius;
    return o;
}

float interleavedGradientNoiseScene(float2 px) {
    return frac(52.9829189 * frac(dot(px, float2(0.06711056, 0.00583715))));
}

float shadowTent(float3 ndc, float tile, float bias) {
    float2 uv = float2(ndc.x * 0.5 + 0.5, 0.5 - ndc.y * 0.5);
    // A separable 1:2:1 tent reconstructed with four hardware comparisons.
    // The sampling footprint is fixed in shadow texels as the camera moves.
    uint width, height;
    gShadowMap.GetDimensions(width, height);
    const float2 size = max(float2(width * 0.5, height), 1.0);
    const float2 texel = uv * size - 0.5;
    const float2 w = frac(texel);
    const float2 centre = floor(texel) + 0.5;
    const float2 a = 3.0 - 2.0 * w;
    const float2 b = 4.0 - a;
    float2 lo = (centre - (1.0 - w) / a) / size;
    float2 hi = (centre + 1.0 + w / b) / size;
    lo.x = (lo.x + tile) * 0.5;
    hi.x = (hi.x + tile) * 0.5;
    const float refDepth = ndc.z - bias;
    const float lit00 = gShadowMap.SampleCmpLevelZero(gShadowCmp, lo, refDepth);
    const float lit01 = gShadowMap.SampleCmpLevelZero(gShadowCmp, float2(lo.x, hi.y), refDepth);
    const float lit10 = gShadowMap.SampleCmpLevelZero(gShadowCmp, float2(hi.x, lo.y), refDepth);
    const float lit11 = gShadowMap.SampleCmpLevelZero(gShadowCmp, hi, refDepth);
    return ((lit00 * a.x + lit10 * b.x) * a.y + (lit01 * a.x + lit11 * b.x) * b.y) * 0.0625;
}

float sampleShadow(float3 worldPos, float3 normal) {
    float scale = uKeyDirShadow.w;
    if (scale <= 0.0) return 1.0;
    float grazing = 1.0 - saturate(dot(normal, uKeyDirShadow.xyz));
    float3 ndc = mul(uLightViewProj, float4(worldPos + normal * (0.02 + 0.045 * grazing), 1.0)).xyz;
    if (ndc.z <= 0.0 || ndc.z >= 1.0) return 1.0;
    float edge = max(abs(ndc.x), abs(ndc.y));
    float bias = 0.00022 + 0.00045 * grazing * grazing;
    // Avoid sampling across the atlas seam, including the outer tent taps.
    float local = 1.0;
    [branch] if (edge < 0.985) local = shadowTent(ndc, 0.0, bias * scale);
    [branch] if (edge <= 0.86) return local;
    float farVis = 1.0;
    [branch] if (scale < 1.0 && edge * scale < 0.985) {
        float outer = shadowTent(float3(ndc.xy * scale, ndc.z), 1.0, bias);
        farVis = lerp(outer, 1.0, smoothstep(0.93, 0.985, edge * scale));
    }
    return lerp(local, farVis, smoothstep(0.86, 0.985, edge));
}

float2 sampleDfg(float roughness, float normalDotDirection) {
    return gEnvironmentBrdf.SampleLevel(gLinearClamp, float2(roughness, normalDotDirection), 0);
}

float3 sourcePbr(float3 N, float3 V, float3 L, float3 albedo, float roughness, float metallic, float2 dfgV) {
    const float pi = 3.14159265359;
    float3 H = normalize(L + V);
    float nl = saturate(dot(N, L)), nv = saturate(dot(N, V));
    float nh = saturate(dot(N, H)), vh = saturate(dot(V, H));
    float3 f0 = lerp(float3(0.04, 0.04, 0.04), albedo, metallic);
    float fresnel = exp2((-5.55473 * vh - 6.98316) * vh);
    float3 f = f0 + (1.0 - f0) * fresnel;
    float alpha = roughness * roughness;
    float a2 = alpha * alpha;
    float ggx = nh * nh * (a2 - 1.0) + 1.0;
    float distribution = a2 / max(pi * ggx * ggx, 1e-10);
    float gv = nl * sqrt(a2 + (1.0 - a2) * nv * nv);
    float gl = nv * sqrt(a2 + (1.0 - a2) * nl * nl);
    float visibility = 0.5 / max(gv + gl, 1e-6);
    const float2 dfgL = sampleDfg(roughness, nl);
    const float3 singleV = f0 * dfgV.x + dfgV.y;
    const float3 singleL = f0 * dfgL.x + dfgL.y;
    const float3 energyComp = 1.0 + f0 * (1.0 / max(dfgV.x + dfgV.y, 1e-4) - 1.0);
    const float missingV = 1.0 - dfgV.x - dfgV.y;
    const float missingL = 1.0 - dfgL.x - dfgL.y;
    const float3 averageFresnel = f0 + (1.0 - f0) * 0.047619;
    const float missing = missingV * missingL;
    const float3 multiScatter = singleV * singleL * averageFresnel * missing / (1.0 - missing * averageFresnel + 1e-6);
    return nl * (albedo * ((1.0 - metallic) / pi) + f * (visibility * distribution) * energyComp + multiScatter);
}
)HLSL";

const char kScenePart2Hlsl[] = R"HLSL(
struct PbrLightBounds {
    float4 centerEdge;
    float4 halfSize;
    float4 axisOffset;
    float4 axisHalfSize;
};
StructuredBuffer<PbrLightBounds> gPbrLightBounds : register(t27);

// Must match fixture_light_bounds.hpp. The block bounds and optional world grid follow the leaves.
static const uint kPbrLightsPerGroup = 16u;
static const uint kPbrGroupsPerBlock = 4u;
static const float kPbrUnboundedEdge = -2.0;
static const uint kPbrLightGridSize = 16u;
static const uint kPbrLightGridMinGroups = 32u;
static const uint kPbrLightGridMaxGroups = 512u;

uint pbrLightGridRow(uint groups, float3 worldPos) {
    [branch] if (groups < kPbrLightGridMinGroups || groups > kPbrLightGridMaxGroups) return 0u;
    const uint header = groups + (groups + kPbrGroupsPerBlock - 1u) / kPbrGroupsPerBlock;
    const float4 gridTransform = gPbrLightBounds[header].centerEdge;
    if (gridTransform.z <= 0.0 || gridTransform.w <= 0.0) return 0u;
    const float2 location = (worldPos.xz - gridTransform.xy) * gridTransform.zw;
    if (!all(isfinite(location))) return 0u;
    const uint2 cell = uint2(clamp(location, 0.0, float(kPbrLightGridSize - 1u)));
    return header + 1u + cell.y * kPbrLightGridSize + cell.x;
}

uint pbrLightGridWord(uint row, uint word) {
    if (word < 4u) return asuint(gPbrLightBounds[row].centerEdge[word]);
    if (word < 8u) return asuint(gPbrLightBounds[row].halfSize[word - 4u]);
    if (word < 12u) return asuint(gPbrLightBounds[row].axisOffset[word - 8u]);
    return asuint(gPbrLightBounds[row].axisHalfSize[word - 12u]);
}

bool outsidePbrLightGroup(uint group, float3 worldPosition, float3 normal, float3 absNormal) {
    const float4 centerEdge = gPbrLightBounds[group].centerEdge;
    [branch] if (centerEdge.w == kPbrUnboundedEdge) return false;
    const float4 halfSize = gPbrLightBounds[group].halfSize;
    const float3 delta = worldPosition - centerEdge.xyz;
    const float slack = 0.0001 + 0.00001 * dot(abs(worldPosition) + abs(centerEdge.xyz) + halfSize.xyz, 1.0);
    const float3 paddedHalfSize = halfSize.xyz + slack;
    // Support of the lamp AABB along N bounds the existing dot(N, toL) test.
    [branch] if (dot(absNormal, paddedHalfSize) < dot(normal, delta)) return true;

    const bool testCone = centerEdge.w >= 0.0 && uLampPolicy.x >= 0.0;
    [branch] if (halfSize.w <= 0.0 && !testCone) return false;
    const float3 closest = max(abs(delta) - paddedHalfSize, 0.0);
    const float minDistanceSq = dot(closest, closest);
    const float range = halfSize.w + slack;
    [branch] if (halfSize.w > 0.0 && minDistanceSq > range * range) return true;
    const float edge = centerEdge.w + slack;
    [branch] if (!testCone || minDistanceSq <= edge * edge) return false;
    const float4 axisOffset = gPbrLightBounds[group].axisOffset;
    const float3 axisHalfSize = gPbrLightBounds[group].axisHalfSize.xyz;
    const float maxProjection = dot(delta, axisOffset.xyz) + dot(abs(delta), axisHalfSize) + axisOffset.w;
    return maxProjection + slack < uLampPolicy.x * sqrt(minDistanceSq);
}

float3 evalFixtureLamps(float3 wp, float3 N, float3 V, float3 albedo, float roughness, float metallic, float2 dfgV) {
    uint count = (uint)uLampPolicy.w;
    float policyRange = uFixturePoolSettings.w;
    bool useRange = policyRange > 0.5;
    float capRange = useRange ? max(4.0, policyRange) : 32.0;
    float3 acc = float3(0.0, 0.0, 0.0);
    const uint groupCount = (count + kPbrLightsPerGroup - 1u) / kPbrLightsPerGroup;
    const float3 absNormal = abs(N);
    const uint gridRow = pbrLightGridRow(groupCount, wp);
    uint cachedWord = 0xffffffffu;
    uint available = 0u;
    uint lastBlock = 0xffffffffu;
    [loop] for (uint group = 0; group < groupCount;) {
        [branch] if (gridRow != 0u) {
            const uint word = group >> 5u;
            if (word != cachedWord) {
                available = pbrLightGridWord(gridRow, word);
                cachedWord = word;
            }
            const uint remaining = available & (0xffffffffu << (group & 31u));
            if (remaining == 0u) {
                group = (word + 1u) << 5u;
                continue;
            }
            group = (word << 5u) + uint(firstbitlow(remaining));
        }
        const uint block = group / kPbrGroupsPerBlock;
        [branch] if (groupCount >= kPbrGroupsPerBlock && block != lastBlock) {
            lastBlock = block;
            [branch] if (outsidePbrLightGroup(groupCount + block, wp, N, absNormal)) {
                group = (block + 1u) * kPbrGroupsPerBlock;
                continue;
            }
        }
        const uint current = group++;
        [branch] if (count >= kPbrLightsPerGroup && outsidePbrLightGroup(current, wp, N, absNormal)) continue;
        const uint first = current * kPbrLightsPerGroup;
        const uint stop = min(first + kPbrLightsPerGroup, count);
        [loop] for (uint i = first; i < stop; ++i) {
            GpuLamp L = gLamps[i];
            if (L.dirFlags.w > 1.5) {
                float3 toL = normalize(-L.dirFlags.xyz);
                if (dot(N, toL) > 0.0) {
                    acc += L.colorIntensity.rgb * L.colorIntensity.w * sourcePbr(N, V, toL, albedo, roughness, metallic, dfgV);
                }
                continue;
            }
            float3 toL = L.posRadius.xyz - wp;
            if (dot(N, toL) <= 0.0) continue;
            float d2 = dot(toL, toL);
            float rangeLimit = 0.0;
            if (L.coneRange.z > 0.0) {
                rangeLimit = L.coneRange.z;
                if (d2 >= rangeLimit * rangeLimit) continue;
            } else if (useRange) {
                float peakRgb = max(L.colorIntensity.r, max(L.colorIntensity.g, L.colorIntensity.b));
                float coneGain = L.dirFlags.w > 0.5 ? 1.0 : 0.25;
                float power = max(0.0, peakRgb * L.colorIntensity.w * coneGain);
                rangeLimit = clamp(power > 0.002 ? sqrt(power / 0.002) : 0.0, 1.5, capRange);
                if (d2 >= rangeLimit * rangeLimit) continue;
            }
            float invDist = rsqrt(max(d2, 1e-12));
            float dist = d2 * invDist;
            float windowAtten = 1.0;
            if (L.coneRange.z > 0.0) {
                float r2 = d2 / (rangeLimit * rangeLimit);
                float win = saturate(1.0 - r2 * r2);
                windowAtten = win * win;
            } else if (useRange) {
                float r2 = d2 / (rangeLimit * rangeLimit);
                float win = 1.0 - r2 * r2;
                windowAtten = win * win;
            }
            float radius = max(L.posRadius.w, uLampPolicy.z);
            float cone = 0.25;
            if (L.dirFlags.w > 0.5) {
                float cosOuter = L.coneRange.x >= -1.5 ? L.coneRange.x : uLampPolicy.x;
                float cosInner = L.coneRange.x >= -1.5 ? L.coneRange.y : uLampPolicy.y;
                float axial = dot(-toL, L.dirFlags.xyz);
                float edge = radius * 2.0 + 0.001;
                if (dist >= edge && axial <= cosOuter * dist) continue;
                cone = smoothstep(cosOuter, cosInner, axial / max(dist, radius));
                cone = lerp(1.0, cone, smoothstep(radius, edge, dist));
            }
            float3 radiance = L.colorIntensity.rgb * (L.colorIntensity.w * cone * windowAtten / (1.0 + d2 + radius * radius));
            if (dot(radiance, radiance) >= 1e-9) {
                acc += radiance * sourcePbr(N, V, toL * invDist, albedo, roughness, metallic, dfgV);
            }
        }
    }
    return acc;
}
)HLSL" R"HLSL(
float sampleFixtureSpotShadow(int slot, float3 worldPos, float3 worldVertexNormal, float2 screenPx, bool atlasMode) {
    // Bias the interpolated vertex normals before projection, like Three r185.
    float4x4 shadowVp = atlasMode ? uFixtureShadowViewProjs[slot] : uFixtureShadowViewProj;
    float4 shadowCoord = mul(shadowVp, float4(worldPos + worldVertexNormal * 0.03, 1.0));
    if (abs(shadowCoord.w) < 1e-5) return 1.0;
    float3 ndc = shadowCoord.xyz / shadowCoord.w;
    float2 uv = float2(ndc.x * 0.5 + 0.5, 0.5 - ndc.y * 0.5);
    float depth = ndc.z - 0.00032;
    if (any(uv < 0.0) || any(uv > 1.0) || depth > 1.0 || depth < 0.0) return 1.0;
    static const float2 kSpotPoisson4[4] = {
        float2(-0.613, 0.548), float2(0.752, 0.246),
        float2(-0.318, -0.822), float2(0.454, -0.684)
    };
    float ang = interleavedGradientNoiseScene(screenPx + float2(slot * 17.3, slot * 9.1)) * 6.2831853;
    float s, c;
    sincos(ang, s, c);
    float2x2 rot = float2x2(c, -s, s, c);
    float2 tileMin = atlasMode ? float2((slot & 1) * 0.5, (slot >> 1) * 0.5) : float2(0.0, 0.0);
    float2 tileScale = atlasMode ? float2(0.5, 0.5) : float2(1.0, 1.0);
    float2 tileMax = tileMin + tileScale - float2(1.5 / 1024.0, 1.5 / 1024.0);
    float2 tileLo = tileMin + float2(1.5 / 1024.0, 1.5 / 1024.0);
    float2 baseUv = tileMin + uv * tileScale;
    float radius = 1.45 / 1024.0;
    float sum = 0.0;
    [unroll] for (uint k = 0u; k < 4u; ++k) {
        float2 tapUv = clamp(baseUv + mul(rot, kSpotPoisson4[k]) * radius, tileLo, tileMax);
        sum += gFixtureShadowMap.SampleCmpLevelZero(gShadowCmp, tapUv, depth);
    }
    // Procedural gobo iris breakup near the outer penumbra for authentic theatre-spot optic texture.
    float2 centered = (uv - 0.5) * 2.0;
    float r2 = dot(centered, centered);
    float goboIris = lerp(1.0, 0.88 + 0.12 * smoothstep(0.15, 0.85, 0.5 + 0.5 * cos(r2 * 14.0)), smoothstep(0.35, 0.92, r2));
    return (sum * 0.25) * goboIris;
}

float3 evalFixturePool(PbrVsOut i, float3 N, float3 V, float3 albedo, float roughness, float metallic, float2 dfgV) {
    float3 sum = 0.0;
    const bool atlasMode = uImportedWaterStrength.w > 0.5;
    const uint atlasMask = atlasMode ? (uint)(uImportedWaterStrength.w + 0.5) : 0u;
    [loop] for (int slot = 0; slot < (int)uFixturePoolSettings.x; ++slot) {
        const float3 delta = uFixturePoolPositions[slot].xyz - i.worldPos;
        if (dot(N, delta) <= 0.0) continue;
        const float distanceSq = dot(delta, delta);
        const float3 L = delta * rsqrt(distanceSq);
        float attenuation = 1.0 / max(distanceSq, 0.01);
        if (uFixturePoolPositions[slot].w > 0.5) {
            const float angle = dot(-L, uFixturePoolDirections[slot].xyz);
            if (angle <= uLampPolicy.x) continue;
            attenuation *= smoothstep(uLampPolicy.x, uLampPolicy.y, angle);
            const bool shadowed = atlasMode
                ? ((atlasMask & (1u << (uint)slot)) != 0u)
                : (slot == (int)uFixturePoolSettings.y);
            [branch] if (shadowed) {
                attenuation *= sampleFixtureSpotShadow(slot, i.worldPos, i.worldNormal, i.pos.xy, atlasMode);
            }
        } else {
            attenuation *= 0.25;
        }
        const float3 radiance = uFixturePoolColors[slot].rgb * (uFixturePoolSettings.z * attenuation);
        sum += radiance * sourcePbr(N, V, L, albedo, roughness, metallic, dfgV);
    }
    return sum;
}

// Three.js r185.1 PointLightNode and LightUtils finite-distance response (MIT).
float3 evalVirtualFillSurface(float3 worldPos, float3 N, float3 V, float3 albedo,
                              float roughness, float metallic, float2 dfgV) {
    float3 total = float3(0.0, 0.0, 0.0);
    [loop] for (uint index = 0; index < uVirtualFillInfo.x; ++index) {
        const float4 source = uVirtualFillPositionRange[index];
        const float3 toLight = source.xyz - worldPos;
        const float distanceSq = dot(toLight, toLight);
        const float rangeSq = source.w * source.w;
        if (dot(N, toLight) <= 0.0 || distanceSq >= rangeSq) continue;
        const float dOverRangeSq = distanceSq / rangeSq;
        const float falloff = 1.0 - dOverRangeSq * dOverRangeSq;
        const float attenuation = falloff * falloff / max(distanceSq, 0.01);
        const float4 colorPower = uVirtualFillColorIntensity[index];
        const float3 radiance = colorPower.rgb * (colorPower.a * attenuation);
        total += radiance * sourcePbr(N, V, toLight * rsqrt(distanceSq), albedo, roughness, metallic, dfgV);
    }
    return total;
}

// Three r185 indirect GGX evaluates dielectric and metallic scattering separately.
void indirectScatter(float3 f0, float2 dfg, out float3 singleScatter, out float3 multiScatter) {
    const float missing = 1.0 - dfg.x - dfg.y;
    const float3 averageFresnel = f0 + (1.0 - f0) * 0.047619;
    singleScatter = f0 * dfg.x + dfg.y;
    multiScatter = (singleScatter * averageFresnel / (1.0 - averageFresnel * missing)) * missing;
}

float3 environmentPbr(float3 N, float3 V, float3 albedo, float roughness, float metallic, float2 dfg) {
    const float alpha = roughness * roughness;
    const float3 direction = normalize(lerp(reflect(-V, N), N, alpha * alpha));
    const float3 irradianceOverPi = 0.6 * sky_atlas_radiance(gEnvironmentPmrem, gLinearClamp, N, 1.0);
    const float3 radiance = 0.6 * sky_atlas_radiance(gEnvironmentPmrem, gLinearClamp, direction, roughness);
    float3 singleDielectric, multiDielectric, singleMetal, multiMetal;
    indirectScatter(float3(0.04, 0.04, 0.04), dfg, singleDielectric, multiDielectric);
    indirectScatter(albedo, dfg, singleMetal, multiMetal);
    const float3 diffuse = albedo * (1.0 - metallic) * (1.0 - singleDielectric - multiDielectric);
    return radiance * lerp(singleDielectric, singleMetal, metallic)
        + irradianceOverPi * (diffuse + lerp(multiDielectric, multiMetal, metallic));
}

// Petalwake src/shaders/common.js, 25443ce (MIT): channelwise extinction and height-thinned haze.
float3 painterAerial(float3 col, float viewDepth, float elevation) {
    float thinning = exp(-max(elevation, 0.0) / 140.0);
    float opticalDepth = max(viewDepth - 55.0, 0.0) * thinning * 0.00085;
    float3 haze = 1.0 - exp(-opticalDepth * float3(0.52, 0.86, 1.32));
    float3 air = lerp(float3(0.32, 0.62, 0.96), uSkyLowerNight.rgb * 0.70, 0.35);
    return lerp(col, air, haze * saturate(uSkyUpperDay.w));
}

// Petalwake src/world/water.js, 25443ce, and Painted Valley src/valley/water.js, e523a37 (MIT).
// Convert view-Z separation to distance along the viewing ray before applying Beer–Lambert.
float painterWaterRayLength(float viewSeparation, float3 towardCamera) {
    return max(viewSeparation, 0.0) / max(dot(-towardCamera, uCamForwardNear.xyz), 0.25);
}

float3 painterWaterTransmission(float3 refracted, float3 caustic, float depth, float pathLength, float daylight) {
    float3 transmission = exp(-min(pathLength, 48.0) * float3(0.46, 0.105, 0.072));
    float deep = smoothstep(1.0, 14.0, depth);
    float3 daylightBed = lerp(float3(0.037, 0.247, 0.244), float3(0.015, 0.085, 0.112), deep);
    float3 nightBed = lerp(float3(0.010, 0.036, 0.049), float3(0.005, 0.014, 0.027), deep);
    float3 scatter = lerp(nightBed, daylightBed, saturate(daylight));
    return (refracted + caustic) * transmission + scatter * (1.0 - transmission);
}

float painterCaustic(float signedA, float signedB, float depth) {
    // Match the upstream [0, 1] ripple textures using the native signed procedural layers.
    float difference = abs(signedA - signedB) * 0.5;
    return pow(saturate(1.0 - difference * 2.2), 5.0) * 1.6 * exp(-depth * 0.22);
}

float painterWaterFresnel(float facing, float planarCoverage) {
    float graze = 1.0 - facing;
    float softFresnel = (0.02 + 0.98 * pow(graze, 5.0)) * (1.0 - 0.35 * graze * graze);
    // Keep the reflected scene legible from an elevated editor camera. The floor
    // fades out with the planar sample and leaves the sky-only response unchanged.
    return max(softFresnel, planarCoverage * (0.17 + 0.50 * graze * graze));
}

float3 painterWaterReflection(float3 radiance, float daylight) {
    // Compress the broad sky image on water while retaining ripples and the reflected hue.
    float luminance = dot(radiance, float3(0.2126, 0.7152, 0.0722));
    return radiance * lerp(0.86, 0.74, daylight) / (1.0 + luminance * lerp(0.35, 0.72, daylight));
}

float painterWaterGlint(float nh, float nl, float facing, float reflectedSun) {
    float roughness = lerp(0.035, 0.16, 1.0 - facing);
    float a2 = roughness * roughness;
    float denom = max(nh * nh * (a2 - 1.0) + 1.0, 1e-6);
    float distribution = min(a2 / (SKY_PI * denom * denom), 900.0);
    return distribution * (0.006 * nl) + pow(saturate(reflectedSun), 420.0) * 2.5;
}

float painterBackscatter(float3 viewDir, float3 keyDir) {
    return pow(saturate(dot(viewDir, -keyDir) * 0.5 + 0.5), 3.0);
}

float graphicWaterDots(float2 grid, float radius, float crest) {
    float2 footprint = fwidth(grid);
    float pixel = max(footprint.x, footprint.y);
    float stagger = frac(floor(grid.y) * 0.5);
    float2 offsetGrid = grid + float2(stagger, 0.0);
    float2 cellId = floor(offsetGrid);
    float2 seed = frac(cellId * float2(0.1031, 0.11369));
    seed += dot(seed, seed.yx + 19.19);
    float2 drift = frac(float2(seed.x * seed.y, (seed.x + seed.y) * seed.x)) - 0.5;
    float2 cell = frac(offsetGrid) - 0.5 - drift * 0.59;
    // Rounded flecks catch the swell. Varying their position avoids a mechanical dotted grid.
    float2 ellipse = float2(lerp(1.0, 0.69, crest), lerp(1.0, 1.20, crest));
    float form = length(cell * ellipse);
    float edge = clamp(pixel * 0.60, 0.018, 0.18);
    float localRadius = radius * (0.78 + 0.43 * (drift.x + 0.5));
    float coverage = 1.0 - smoothstep(max(localRadius - edge, 0.0), localRadius + edge, form);
    return coverage * (0.77 + 0.37 * drift.y) * (1.0 - smoothstep(0.22, 0.52, pixel));
}

)HLSL" R"HLSL(
struct GraphicWaterBrush {
    float2 displacement;
    float gather;
    float sheen;
    float response;
};

GraphicWaterBrush graphicWaterBrush(float2 worldXZ, float2 screenUv, float eyeDistance, float angle, float time) {
    GraphicWaterBrush brush = (GraphicWaterBrush)0;
    float speed = length(uGraphicBrush.zw);
    [branch] if (uClipReflParams.x >= 0.5 || speed <= 0.0) return brush;

    // The actual surface tangents in one raster pixel, including camera rotation and perspective.
    float2 worldDx = ddx(worldXZ);
    float2 worldDy = ddy(worldXZ);
    float2 delta = (screenUv - uGraphicBrush.xy) * float2(uScreenParams.x * uScreenParams.w, 1.0);
    float2 forward = uGraphicBrush.zw / max(speed, 0.0001);
    float2 flank = float2(-forward.y, forward.x);
    float along = dot(delta, forward);
    float side = dot(delta, flank);
    float2 extent = float2((along + 0.018) / 0.174, side / 0.110);
    float support = saturate(1.0 - dot(extent, extent));
    [branch] if (support <= 0.0) return brush;

    float reach = smoothstep(0.032, 0.14, angle) * (1.0 - smoothstep(510.0, 1420.0, eyeDistance));
    float strength = (1.0 - exp2(-4.6 * speed)) * support * support * reach;
    // Keep the sweep forward; a weaker curl turns its flanks back into the trailing wake.
    float2 curl = float2(-delta.y, delta.x) * (0.28 + 0.18 * sin(along * 15.0));
    float2 travelPx = (forward * 0.102 + curl) * (strength * uScreenParams.y);
    float2 travel = worldDx * travelPx.x + worldDy * travelPx.y;
    float worldLimit = clamp(eyeDistance * 0.095, 1.25, 33.0);
    brush.displacement = travel * min(1.0, worldLimit / max(length(travel), 0.0001));

    // Short curved waves appear on both sides of the sweep, softer toward the leading tip.
    float wing = (abs(side) - 0.040 - 0.14 * along * along) / 0.031;
    float flanks = exp2(-wing * wing * 1.8);
    float trailing = 1.0 - smoothstep(-0.012, 0.105, along);
    float cycle = frac((along + side * side * 3.4) * 26.0 - 0.15 * sin(time * 1.7));
    float phaseAA = max(0.017, 26.0 * uScreenParams.w);
    float crest = 1.0 - smoothstep(0.026, 0.026 + phaseAA, abs(cycle - 0.5));
    float trough = 1.0 - smoothstep(0.030, 0.030 + phaseAA, abs(cycle - 0.397));
    float wake = strength * trailing * lerp(0.58, 1.0, flanks);
    brush.gather = strength * (0.48 + 0.52 * flanks) * (0.30 + 0.70 * crest);
    brush.sheen = wake * (crest - 0.72 * trough);
    brush.response = saturate(wake * max(crest, trough) * 1.6);
    return brush;
}

float3 graphicWater(float2 worldXZ, float2 screenUv, float time, float eyeDistance, float viewElevation,
                    float3 reflection, float contact, float day, out float brushResponse) {
    // Retain graphic cells around the show at both pool and full-field camera distances.
    float fine = 1.0 - smoothstep(35.0, 125.0, eyeDistance);
    float mid = 1.0 - smoothstep(220.0, 560.0, eyeDistance);
    float angle = saturate(abs(viewElevation));
    GraphicWaterBrush brush = graphicWaterBrush(worldXZ, screenUv, eyeDistance, angle, time);
    // Backtrace the field so visible flecks move with the pointer instead of against it.
    worldXZ -= brush.displacement;
    brushResponse = brush.response;
    float primary = sin(dot(worldXZ, float2(0.31, 0.17)) - time * 1.20
        + 1.35 * sin(worldXZ.y * 0.19 + time * 0.83));
    float secondary = cos(dot(worldXZ, float2(-0.14, 0.26)) + time * 0.95);
    float farSwell = sin(dot(worldXZ, float2(0.078, 0.057)) - time * 0.86
        + 0.94 * sin(worldXZ.y * 0.046 + time * 0.63));
    float crest = smoothstep(0.42, 0.88, lerp(farSwell, primary * 0.72 + secondary * 0.28, mid));
    float radius = lerp(0.095, 0.21, crest) * (1.0 + brush.gather * 0.42);
    // Advect the field continuously in world space so the flecks follow the water under a moving camera.
    worldXZ += float2(sin(worldXZ.y * 0.062 + time * 0.49), cos(worldXZ.x * 0.071 - time * 0.36))
             * (0.46 + 0.36 * crest);
    float nearDots = graphicWaterDots(worldXZ * float2(0.47, 0.37), radius, crest);
    float midDots = graphicWaterDots(worldXZ * float2(0.235, 0.185), radius * 0.88, crest);
    float farDots = graphicWaterDots(worldXZ * float2(0.061, 0.043), radius * 0.72, crest);
    float dots = lerp(farDots * 0.53, lerp(midDots * 0.82, nearDots, fine), mid);
    dots *= smoothstep(0.018, 0.11, angle) * (1.0 - smoothstep(2100.0, 3600.0, eyeDistance));

    float3 ink = lerp(float3(0.010, 0.013, 0.029), float3(0.047, 0.060, 0.094), day);
    float3 rippleTint = lerp(float3(0.075, 0.093, 0.156), float3(0.232, 0.265, 0.365), day);
    float3 crestTint = lerp(float3(0.285, 0.313, 0.438), float3(0.605, 0.620, 0.668), day);

    // Soft-compress HDR uniformly so the reflected fountain keeps its hue.
    float reflectedPeak = max(reflection.r, max(reflection.g, reflection.b));
    reflection /= 1.0 + 1.45 * max(reflectedPeak, 0.0);
    float grazing = pow(1.0 - angle, 3.0);
    float3 color = lerp(ink, reflection, 0.11 + 0.18 * grazing);
    float lamina = smoothstep(-0.3, 0.88, farSwell) * (0.45 + 0.55 * crest);
    color += lerp(float3(0.009,0.010,0.019), float3(0.031,0.033,0.048), day) * lamina;
    float haze = smoothstep(170.0, 950.0, eyeDistance) * (1.0 - smoothstep(0.025, 0.27, angle));
    float reflectionHeadroom = 1.0 - smoothstep(0.10, 0.52, reflectedPeak) * 0.58;
    color += lerp(rippleTint, crestTint, crest) * dots * (0.28 + 0.86 * crest + brush.gather * 0.74) * reflectionHeadroom;
    // A bright lip and its shaded reverse remain legible amid the advected flecks.
    color *= 1.0 - 0.90 * max(-brush.sheen, 0.0);
    color += lerp(rippleTint, crestTint, 0.78) * (max(brush.sheen, 0.0) * 1.10) * reflectionHeadroom;
    float impact = smoothstep(0.10, 0.84, contact);
    color += crestTint * impact * (0.10 + dots * 0.70);
    return lerp(color, graphicHorizon(), haze);
}

float graphicAerialWeight(float viewDepth) {
    return smoothstep(165.0, 610.0, viewDepth) * 0.94;
}

// Integrate sun visibility over the low fog. All taps are in the wide
// shadow tile, with no frame-varying dither or extra render target.
float basinSunVisibility(float3 origin, float3 ray, float depth) {
    const float scale = uKeyDirShadow.w;
    float3 a = mul(uLightViewProj, float4(origin, 1.0)).xyz;
    float3 d = mul((float3x3)uLightViewProj, ray);
    a.xy *= scale;
    d.xy *= scale;
    float begin = 75.0 / depth;
    float visibility = 0.0;
    [unroll] for (int k = 0; k < 6; ++k) {
        float3 p = a + d * lerp(begin, 1.0, (k + 0.5) / 6.0);
        float radius = max(abs(p.x), abs(p.y));
        float2 uv = float2(0.75, 0.5) + clamp(p.xy, -0.99, 0.99) * float2(0.25, -0.5);
        float lit = gShadowMap.SampleCmpLevelZero(gShadowCmp, uv, saturate(p.z - 0.00025));
        float valid = (p.z > 0.0 && p.z < 1.0) ? 1.0 - smoothstep(0.90, 0.99, radius) : 0.0;
        visibility += lerp(1.0, lit, valid);
    }
    return visibility / 6.0;
}

// Exponential height fog above the reservoir. Integrate once over the distant part
// of the ray, preserving the contrast of the foreground fixtures and the waterline.
float3 basinAerial(float3 col, float3 hit, float depth) {
    const float sigma = uSceneFogParams.z;
    if (sigma <= 0.0)
        return lerp(col, uSceneFogColor.rgb, smoothstep(uSceneFogParams.x, uSceneFogParams.y, depth) * 0.52);
    const float reach = max(0.0, depth - 75.0);
    const float optical = reach * sigma;
    float3 scatter = uSceneFogColor.rgb;
    float extinction = optical * optical;
    [branch] if (optical > 0.0 && uWaterParams.w > 0.0 && uSkyParams.w > 0.0 &&
                 uMiscFlags.x < 0.5 && uMiscFlags.y < 0.5 && uProj[3][3] < 0.5 && uFxViewport.w < 0.5) {
        float3 origin = uCamPosTime.xyz;
        float3 ray = hit - origin;
        float entryY = lerp(origin.y, hit.y, 75.0 / depth);
        float2 heights = max(float2(entryY, hit.y) - uWaterParams.x, 0.0) * 0.125;
        float span = abs(heights.y - heights.x);
        float mean = exp(-min(heights.x, heights.y)) *
                     (span > 0.001 ? (1.0 - exp(-span)) / span : 1.0 - span * 0.5);
        // Evaluate drifting wisps in world space. Reflections use the same field as the bank.
        float2 field = hit.xz * float2(0.029, 0.046) + uCamPosTime.w * float2(0.007, -0.004);
        float drift = valueNoise(field) + 0.35 * valueNoise(field.yx * 2.71 + 11.3);
        float forward = saturate(dot(normalize(ray), uKeyDirShadow.xyz));
        float lobe = forward * forward;
        lobe *= lobe;
        lobe *= lobe;
        // Low haze collects in valleys. Keep the crest above this layer so a
        // ridge doesn't disappear into a constant-colour silhouette.
        float heightWeight = saturate(mean * (0.80 + 0.52 * drift));
        float layer = (0.12 + heightWeight * (0.59 + 1.04 * drift)) * smoothstep(0.0, 87.0, reach);
        float tau = min(0.44, optical * layer * 0.94);
        // Blend back to the existing authored horizon as optical depth grows.
        float veil = 1.0 - smoothstep(0.50, 1.75, optical);
        extinction *= lerp(1.0, 0.56 + 0.44 * heightWeight, veil);
        extinction += tau * veil;
        // The sky illuminates the side facing away from the key. Tone the
        // high-altitude veil toward that sky instead of whitening dark rock.
        float3 air = lerp(uSkyUpperDay.rgb, uSceneFogColor.rgb, 0.46 + 0.36 * heightWeight);
        scatter = lerp(scatter, air, veil * (1.0 - lobe));
        float3 light = min(uKeyRadTwilight.rgb * 0.055, float3(0.55, 0.42, 0.29));
        float sun = 1.0;
        [branch] if (uKeyDirShadow.w > 0.0 && uKeyDirShadow.w < 1.0 && uSunDirGolden.y > 0.0 &&
                     uOpticalParams.z < 0.5 && veil > 0.0) {
            sun = basinSunVisibility(origin, ray, depth);
            scatter *= 1.0 - (1.0 - sun) * veil * (0.22 + 0.39 * heightWeight);
        }
        scatter += light * (0.05 + lobe * 0.85) * sun * veil * uSceneFogColor.w;
    }
    return lerp(col, scatter, 1.0 - exp(-extinction));
}

MrtOut outputPbr(PbrVsOut i, float3 col, float reactive, float outAlpha) {
    MrtOut o;
    const float viewDepth = -mul(uView, float4(i.worldPos, 1.0)).z;
    [branch] if (uFxViewport.w >= 1.5 && uMiscFlags.y <= 0.5 && uSkyUpperDay.w > 0.1) {
        if (viewDepth > 55.0) col = painterAerial(col, viewDepth, i.worldPos.y);
    } else if (uFxViewport.w > 0.5 && uFxViewport.w < 1.5 && uMiscFlags.y <= 0.5) {
        col = lerp(col, graphicHorizon(), 0.74 * graphicAerialWeight(viewDepth));
    } else if (uSceneFogParams.z > 0.0 || uSceneFogParams.y > uSceneFogParams.x) {
        col = basinAerial(col, i.worldPos, viewDepth);
    }
    float2 currNdc = i.currClip.xy / max(abs(i.currClip.w), 1e-5);
    float2 prevNdc = i.prevClip.xy / max(abs(i.prevClip.w), 1e-5);
    o.color = float4(max(col, 0.0), outAlpha);
    o.motion = (currNdc - prevNdc - uFxViewport.yz) * 0.5;
    o.reactive = reactive;
    return o;
}

MrtOut markPainterCoverage(MrtOut shaded, PbrVsOut i) {
    // Only opaque passes encode exclusion in alpha. Blended draws add their own coverage.
    bool blended = i.airburstStubMaxRadius.w == -4.0 && i.airburstStubMinSplit.y >= 1.5;
    bool emissive = i.emissive.w != 0.0 && any(i.emissive.rgb > 0.0);
    if (uFxViewport.w >= 1.5 && !blended && (i.tintFlags.w > 0.5 || emissive || shaded.reactive > 0.035))
        shaded.color.a = 2.0;
    return shaded;
}

void clipPbrFixture(float3 bindPos, float4 stubMinSplit, float4 stubMaxRadius, bool frontFacing) {
    const float capRadius = stubMaxRadius.w;
    if (capRadius > 0.0) {
        const bool pipe = bindPos.y > stubMinSplit.w && length(bindPos.xz) < capRadius;
        const bool stub = all(bindPos > stubMinSplit.xyz) && all(bindPos < stubMaxRadius.xyz);
        if (pipe || stub) discard;
    }
    if (capRadius < 0.0 && capRadius > -3.5) {
        // Reflection reverses winding. The double-sided pipe liner has both oriented faces.
        if (frontFacing == (uClipReflParams.x > 0.5)) discard;
        if (capRadius == -3.0 && bindPos.y < stubMinSplit.w) discard;
    }
}

void ps_pbr_depth(PbrDepthOut i, bool frontFacing : SV_IsFrontFace) {
    clipPbrFixture(i.bindPos, i.airburstStubMinSplit, i.airburstStubMaxRadius, frontFacing);
    if (i.airburstStubMaxRadius.w == -4.0 && i.airburstStubMinSplit.y > 0.5 && i.airburstStubMinSplit.y < 1.5) {
        float alpha = gAlbedoTex.Sample(gMaterialWrap, i.uv).a * i.airburstStubMinSplit.w;
        if (alpha < i.airburstStubMinSplit.z) discard;
    }
}

)HLSL" R"HLSL(
float ocean_scene_depth(float2 uv) {
    uint width, height;
    gOceanDepth.GetDimensions(width, height);
    if (width < 2u || height < 2u) return 1.0;
    const int2 texel = min(int2(saturate(uv) * float2(width, height)), int2(width, height) - 1);
    return gOceanDepth.Load(int3(texel, 0));
}

float waterProjectionW(float viewZ) {
    return uProj[3][3] > 0.5 ? 1.0 : -viewZ;
}

float3 waterViewDir(float3 worldPos) {
    return uProj[3][3] > 0.5 ? -uCamForwardNear.xyz : normalize(uCamPosTime.xyz - worldPos);
}

float ocean_view_depth(float hardware_depth) {
    // The orthographic near plane differs from the perspective near uniform.
    if (uProj[3][3] > 0.5) return (uProj[2][3] - hardware_depth) / uProj[2][2];
    const float n = uCamForwardNear.w;
    const float f = uCamRightFar.w;
    return n * f / max(f - hardware_depth * (f - n), 0.00001);
}

// Fast 8-step half-res/linear SSR fallback for non-planar pools and elevated water basins (<0.28ms on B390, gated by uImportedWaterStrength.z).
bool traceWaterSsr(float3 worldPos, float3 reflDir, float2 screenPx, out float3 outColor, out float outFade) {
    outColor = float3(0.0, 0.0, 0.0);
    outFade = 0.0;
    if (uImportedWaterStrength.z < 0.5 || uClipReflParams.x > 0.5) return false;
    float jitter = interleavedGradientNoiseScene(screenPx);
    float maxDist = 28.0;
    float prevT = 0.15;
    [unroll] for (uint stepIdx = 0u; stepIdx < 8u; ++stepIdx) {
        float fracStep = (float(stepIdx) + 0.35 + 0.65 * jitter) / 8.0;
        float t = 0.25 + maxDist * fracStep * fracStep;
        float3 sampleWp = worldPos + reflDir * t;
        float4 clip = mul(uViewProj, float4(sampleWp, 1.0));
        if (clip.w <= 0.05) continue;
        float3 ndc = clip.xyz / clip.w;
        float2 suv = float2(ndc.x * 0.5 + 0.5, 0.5 - ndc.y * 0.5);
        if (any(suv < 0.01) || any(suv > 0.99) || ndc.z <= 0.0 || ndc.z >= 1.0) continue;
        float rayZ = -mul(uView, float4(sampleWp, 1.0)).z;
        float sceneZ = ocean_view_depth(ocean_scene_depth(suv));
        float thickness = rayZ - sceneZ;
        if (thickness > 0.02 && thickness < max(0.85, (t - prevT) * 1.45)) {
            float2 edge = min(suv, 1.0 - suv);
            float edgeFade = smoothstep(0.01, 0.10, min(edge.x, edge.y));
            float distFade = 1.0 - smoothstep(14.0, maxDist, t);
            outColor = gOceanScene.SampleLevel(gLinearClamp, suv, 0).rgb;
            outFade = saturate(edgeFade * distFade * 0.88);
            return outFade > 0.01;
        }
        prevT = t;
    }
    return false;
}

// Lightweight fixture-lit caustic irradiance for night underwater pools/basins.
float3 evalLocalCausticLight(float3 worldPos) {
    float3 acc = float3(0.0, 0.0, 0.0);
    int poolCount = min((int)uFixturePoolSettings.x, 4);
    [unroll] for (int k = 0; k < 4; ++k) {
        if (k >= poolCount) break;
        float3 d = uFixturePoolPositions[k].xyz - worldPos;
        float d2 = dot(d, d);
        float atten = 1.0 / (1.0 + d2 * 0.14);
        acc += uFixturePoolColors[k].rgb * (atten * min(uFixturePoolSettings.z * 0.06, 2.2));
    }
    uint lampCount = min((uint)uLampPolicy.w, 12u);
    [loop] for (uint li = 0u; li < lampCount; ++li) {
        GpuLamp L = gLamps[li];
        if (L.dirFlags.w > 1.5) continue;
        float3 d = L.posRadius.xyz - worldPos;
        float d2 = dot(d, d);
        if (d2 > 225.0) continue;
        acc += L.colorIntensity.rgb * (L.colorIntensity.w / (1.0 + d2 * 0.28) * 0.045);
    }
    return min(acc, float3(2.8, 2.8, 2.8));
}


)HLSL" R"HLSL(
// The six orbit atlas bodies carry center/profile in tintFlags, a local star
// direction in emissive.xyz and inverse sea-level radius in stubMaxRadius.z.
// Work in linear radiance. Terrain normals affect the ground, never the limb.
float3 orbitScatterColor(float profile) {
    if (profile < 1.5) return float3(0.095, 0.42, 1.00); // tide
    if (profile < 2.5) return float3(0.36, 0.56, 1.00);  // cloud
    if (profile < 3.5) return float3(0.09, 0.82, 0.96);  // aurora
    if (profile < 4.5) return float3(0.17, 0.60, 0.84);  // forest
    if (profile < 5.5) return float3(1.00, 0.29, 0.07);  // ember
    return float3(0.12, 0.50, 0.94);                     // survey
}

float3 orbitInscatter(float3 air, float sunHeight, float phaseCos) {
    // Rayleigh phase plus a wider aerosol lobe towards the light source.
    float rayleigh = 0.80 + 0.38 * phaseCos * phaseCos;
    float aerosol = 0.045 * pow(max(0.12, 1.36 - 1.2 * phaseCos), -1.5);
    float twilight = smoothstep(-0.20, 0.21, sunHeight);
    float3 dusk = float3(1.0, 0.34, 0.10) * (1.0 - smoothstep(-0.07, 0.24, sunHeight));
    return (air * rayleigh + aerosol + dusk * 0.48) * twilight * (0.42 + 0.93 * saturate(sunHeight));
}

MrtOut orbitLimb(PbrVsOut i) {
    // Ray's closest approach, independent of the proxy face hit and camera yaw.
    float3 V = normalize(uCamPosTime.xyz - i.worldPos);
    float3 p = (i.worldPos - i.tintFlags.xyz) * i.airburstStubMaxRadius.z;
    float3 tangent = p - V * dot(p, V);
    float b = length(tangent);
    clip(0.08 - abs(b - 1.0));
    float3 L = i.emissive.xyz;
    float3 air = orbitScatterColor(-i.tintFlags.w);
    float sunHeight = dot(tangent, L) / b;
    float3 scatter = orbitInscatter(air, sunHeight, -dot(L, V));
    // Exponential density outside the silhouette, fading out inside the proxy.
    float h = max(0.0, b - 1.002);
    float density = 0.77 * exp2(-144.0 * h) + 0.11 * exp2(-50.0 * h);
    float opacity = density * (1.0 - smoothstep(0.05, 0.08, h)) * smoothstep(-0.28, 0.05, sunHeight);
    return outputPbr(i, scatter, opacity * 0.45, opacity);
}

float3 orbitSurface(PbrVsOut i, float3 N, float3 V, float3 albedo) {
    float3 G = normalize(i.worldPos - i.tintFlags.xyz);
    float3 L = i.emissive.xyz;
    float mu = saturate(dot(G, V));
    float sunHeight = dot(G, L);
    float profile = -i.tintFlags.w;
    float3 air = orbitScatterColor(profile);
    // Suppress grazing-angle detail where the hemisphere projection becomes singular.
    float3 terrain = normalize(lerp(G, N, 0.54 * smoothstep(0.04, 0.60, mu)));
    float day = smoothstep(-0.09, 0.12, sunHeight);
    float nl = saturate(dot(terrain, L) + 0.04) * day;
    float3 sunlight = lerp(float3(1.22, 0.57, 0.32), float3(1.05, 1.0, 0.95),
                           smoothstep(-0.01, 0.33, sunHeight));
    float3 diffuse = albedo * (float3(0.015, 0.024, 0.050) + sunlight * (1.43 * nl + 0.07 * day));
    float3 halfVector = (V + L) * rsqrt(max(1e-5, dot(V + L, V + L)));
    // Atlas roughness is quantized per triangle. Resolve coastlines from the
    // continuous albedo instead so the moving sun glint cannot outline facets.
    float sea = smoothstep(0.014, 0.16, albedo.b - albedo.r) * (1.0 - smoothstep(0.075, 0.40, albedo.r));
    float gloss = profile > 1.5 && profile < 2.5 ? 0.0 : sea;
    float nh = saturate(dot(terrain, halfVector));
    float glint = 0.036 * pow(nh, 18.0) + gloss * 0.36 * pow(nh, 110.0);
    float3 surface = diffuse + sunlight * glint * nl;
    // Sample the continuous thermal pattern even across material boundaries.
    // Isolated triangle groups alone miss the narrow fissures on the night side.
    if (profile > 4.5 && profile < 5.5) {
        float heat = smoothstep(0.19, 0.85, albedo.r - albedo.b) * smoothstep(0.24, 0.94, albedo.r);
        float3 lava = float3(1.08, 0.07 + 0.48 * albedo.g, 0.012 + 0.27 * albedo.b);
        surface += lava * heat * (1.0 + 0.42 * saturate(i.emissive.w));
    }

    // Normalized chord through a thin spherical layer, rationalized near zenith.
    float column = 0.135 / (sqrt(mu * mu + 0.018225) + mu);
    float3 scatter = orbitInscatter(air, sunHeight, -dot(L, V));
    float opticalDepth = column * column * 0.81 + column * 0.26;
    float3 transmission = exp2(-(air + 0.10) * opticalDepth * 1.5);
    float3 night = float3(0.005, 0.006, 0.009) * (1.0 - day) * (0.62 + 0.38 * mu);
    return surface * transmission + scatter * opticalDepth + air * (0.003 + 0.013 * column) + night;
}

)HLSL" R"HLSL(
MrtOut ps_pbr(PbrVsOut i, bool frontFacing : SV_IsFrontFace) {
    [branch] if (i.airburstStubMaxRadius.w == -5.0 && i.tintFlags.w < -0.5)
        return orbitLimb(i);
    clipPbrFixture(i.bindPos, i.airburstStubMinSplit, i.airburstStubMaxRadius, frontFacing);
    if (i.airburstStubMaxRadius.w == -1.0) return markPainterCoverage(outputPbr(i, i.color, 0.0, 1.0), i);
    // Each orbit hemisphere is its own texture. Wrapping at the limb bleeds the
    // opposite pole into the silhouette, particularly on the smaller mip levels.
    const bool hemisphere = i.airburstStubMaxRadius.w == -4.0 && i.tintFlags.w < -0.5;
    const float2 uvDx = ddx(i.uv), uvDy = ddy(i.uv);
    float4 texSample;
    [branch] if (hemisphere)
        texSample = gAlbedoTex.SampleGrad(gLinearClamp, i.uv, uvDx, uvDy);
    else
        texSample = gAlbedoTex.SampleGrad(gMaterialWrap, i.uv, uvDx, uvDy);
    float outAlpha = 1.0;
    bool flipBackNormal = false;
    if (i.airburstStubMaxRadius.w == -4.0) {
        flipBackNormal = i.airburstStubMinSplit.x > 0.5;
        float surfaceAlpha = texSample.a * i.airburstStubMinSplit.w;
        if (i.airburstStubMinSplit.y > 0.5 && i.airburstStubMinSplit.y < 1.5) {
            if (surfaceAlpha < i.airburstStubMinSplit.z) discard;
        } else if (i.airburstStubMinSplit.y >= 1.5) {
            outAlpha = saturate(surfaceAlpha);
        }
    }
    float3 N = normalize(i.worldNormal);
    if (flipBackNormal && !frontFacing) N = -N;
    [branch] if (i.airburstStubMaxRadius.w == -4.0 && i.airburstStubMaxRadius.y > 0.05) {
        // Architectural Reflecting-Pool Water: rotated irrational capillary ripples + gImpactTex fountain ripples + night caustics + planar/SSR reflection.
        if (uClipReflParams.x > 0.5) discard;
        float wt = uOceanLayout.z;
        float wScale = saturate(i.airburstStubMaxRadius.y);
        float2 wp = i.worldPos.xz;
        float wDist = length(i.worldPos - uCamPosTime.xyz);
        float2 r1 = float2(wp.x *  0.9455 + wp.y * 0.3256, -wp.x * 0.3256 + wp.y * 0.9455);
        float2 r2 = float2(wp.x *  0.3256 + wp.y * 0.9455, -wp.x * 0.9455 + wp.y * 0.3256);
        float2 r3 = float2(wp.x * -0.7314 + wp.y * 0.6820, -wp.x * 0.6820 - wp.y * 0.7314);
        float2 r4 = float2(wp.x * -0.8572 - wp.y * 0.5150,  wp.x * 0.5150 - wp.y * 0.8572);
        float2 cap1 = float2(cos(r1.x * 0.43 + wt * 0.95), sin(r1.y * 0.39 - wt * 0.88));
        float2 cap2 = float2(cos(r2.x * 1.17 - wt * 1.42), sin(r2.y * 1.09 + wt * 1.31));
        float2 cap3 = float2(cos(r3.x * 2.63 + wt * 1.95), sin(r3.y * 2.41 - wt * 1.78));
        float2 cap4 = float2(cos(r4.x * 5.19 - wt * 2.55), sin(r4.y * 4.87 + wt * 2.35));
        float2 slope = (cap1 * 0.011
                      + cap2 * (0.0085 * exp(-wDist * 0.0028))
                      + cap3 * (0.0060 * exp(-wDist * 0.0065))
                      + cap4 * (0.0035 * exp(-wDist * 0.0140))) * wScale;
        float poolImpactFoam = 0.0;
        if (uMiscFlags.z > 0.5) {
            const float2 iBounds = max(uImpactBounds.zw, 1.0);
            const float2 iuv = (wp - uImpactBounds.xy) / iBounds;
            if (all(iuv >= 0.002) && all(iuv <= 0.998)) {
                uint iw, ih;
                gImpactTex.GetDimensions(iw, ih);
                const float2 e = rcp(max(float2(iw, ih), 1.0));
                const float hL = gImpactTex.SampleLevel(gLinearClamp, iuv - float2(e.x, 0.0), 0).r;
                const float hR = gImpactTex.SampleLevel(gLinearClamp, iuv + float2(e.x, 0.0), 0).r;
                const float hD = gImpactTex.SampleLevel(gLinearClamp, iuv - float2(0.0, e.y), 0).r;
                const float hU = gImpactTex.SampleLevel(gLinearClamp, iuv + float2(0.0, e.y), 0).r;
                slope += float2(hL - hR, hD - hU) * 2.6 / (iBounds * e);
                poolImpactFoam = saturate(gImpactTex.SampleLevel(gLinearClamp, iuv, 0).b * 1.35);
            }
        }
        float3 wN = normalize(float3(slope.x, 1.0, slope.y));
        float3 wV = waterViewDir(i.worldPos);
        float wFacing = saturate(dot(wN, wV));
        float wFresnel = 0.035 + 0.965 * pow(1.0 - wFacing, 4.8);
        float3 wL = normalize(uKeyDirShadow.xyz);
        float3 wKey = uKeyRadTwilight.rgb * uSceneFogColor.w;
        float3 wH = normalize(wL + wV);
        float wNh = saturate(dot(wN, wH));
        float sunEl = smoothstep(0.02, 0.22, uSunDirGolden.y);
        float3 reflDir = reflect(-wV, wN);
        float rmodeW = uFxViewport.w;
        float3 skyDir = rmodeW >= 1.5 ? normalize(reflDir + float3(0.0, 0.25, 0.0)) : reflDir;
        float3 nightSkyRefl = lerp(float3(0.003, 0.008, 0.024), float3(0.011, 0.025, 0.068), pow(saturate(skyDir.y), 0.55));
        float3 daySkyRefl = uEnvironmentView.x > 0.5
            ? (0.72 * sky_atlas_radiance(gEnvironmentPmrem, gLinearClamp, skyDir, 0.03))
            : lerp(uSkyLowerNight.rgb, uSkyUpperDay.rgb, pow(saturate(skyDir.y), 0.55));
        float3 reflCol = lerp(nightSkyRefl, daySkyRefl, sunEl);
        float planarCoverage = 0.0;
        bool planarNear = abs(i.worldPos.y - uWaterParams.x) < 0.35;
        if (planarNear && (((uint)(uMoonDirFlags.w + 0.5)) & 8u) != 0u) {
            float3 mv = mul(uView, float4(i.worldPos, 1.0)).xyz;
            const float projectionW = waterProjectionW(mv.z);
            if (projectionW > 0.0) {
                float2 mNdc = mv.xy * float2(uProj[0][0], uProj[1][1]) / projectionW;
                float3 pert = mul((float3x3)uView, wN - float3(0.0, 1.0, 0.0));
                float2 mUv = float2(mNdc.x * 0.5 + 0.5, 0.5 - mNdc.y * 0.5) - pert.xy * (0.006 + 0.028 / max(wDist, 12.0));
                if (all(mUv >= 0.0) && all(mUv <= 1.0)) {
                    float2 ed = min(mUv, 1.0 - mUv);
                    planarCoverage = smoothstep(0.0, 0.035, min(ed.x, ed.y));
                    float3 rTex = gReflTex.SampleLevel(gLinearClamp, mUv, 0).rgb;
                    reflCol = lerp(reflCol, rTex, planarCoverage);
                }
            }
        } else {
            float3 ssrCol;
            float ssrFade;
            if (traceWaterSsr(i.worldPos, reflDir, i.pos.xy, ssrCol, ssrFade)) {
                reflCol = lerp(reflCol, ssrCol, ssrFade);
            }
        }
        // Dual-layer underwater caustics driven by max(daylight, fixture-lit night irradiance)
        float2 cUvP = (wp + slope * 8.0) * 0.85;
        float caP0 = sin(cUvP.x * 2.3 + wt * 1.4 + sin(cUvP.y * 1.9 - wt * 1.1));
        float caP1 = cos(cUvP.y * 2.5 - wt * 1.3 + cos(cUvP.x * 2.1 + wt * 0.9));
        float causticNet = pow(saturate(0.5 + 0.5 * caP0 * caP1), 3.6);
        float3 nightCausticCol = evalLocalCausticLight(i.worldPos);
        float3 causticLight = wKey * (0.28 * sunEl) + nightCausticCol * (0.45 * (1.0 - sunEl * 0.6));
        float2 poolScreenUv = i.pos.xy * uScreenParams.zw;
        float poolStageDepth = -mul(uView, float4(i.worldPos, 1.0)).z;
        bool hasRefraction = uImportedWaterStrength.z > 0.5;
        float poolBedViewZ = hasRefraction
            ? ocean_view_depth(ocean_scene_depth(poolScreenUv)) : poolStageDepth + 1.5;
        float poolThickness = max(poolBedViewZ - poolStageDepth, 0.0);
        float2 poolRefractUv = clamp(poolScreenUv + slope * 0.015, 0.002, 0.998);
        if (rmodeW >= 1.5 && hasRefraction) {
            float refractViewZ = ocean_view_depth(ocean_scene_depth(poolRefractUv));
            if (refractViewZ < poolStageDepth) poolRefractUv = poolScreenUv;
            else poolBedViewZ = refractViewZ;
        }
        float3 poolRefracted = hasRefraction
            ? gOceanScene.SampleLevel(gLinearClamp, poolRefractUv, 0).rgb
            : float3(0.0, 0.0, 0.0);
        float3 poolThrough = poolRefracted * exp(-float3(0.28, 0.07, 0.045) * poolThickness);
        float rippleEnergy = saturate(length(cap1 + cap2 * 0.6) * 0.35);
        float3 deepObsidian = lerp(float3(0.0025, 0.008, 0.024), float3(0.009, 0.14, 0.25), sunEl);
        float3 jewelAqua = lerp(float3(0.006, 0.022, 0.056), float3(0.032, 0.36, 0.48), sunEl);
        float3 bodyCol = lerp(deepObsidian, jewelAqua, saturate(0.24 + rippleEnergy * 0.42)) + causticLight * (causticNet * exp(-0.18 * poolThickness));
        if (hasRefraction) {
            bodyCol = lerp(bodyCol, poolThrough + causticLight * causticNet * 0.65, saturate(exp(-0.35 * poolThickness) * 0.55));
        }
        float3 sunGlint = wKey * (pow(wNh, 220.0) * 3.6 + pow(wNh, 36.0) * 0.22) * sunEl;
        float starSparkle = pow(saturate(dot(wN, normalize(float3(0.25, 0.85, -0.45) + wV))), 140.0) * (1.0 - sunEl) * 0.72;
        float3 wCol = lerp(bodyCol, reflCol, saturate(wFresnel * 0.92 + 0.06)) + sunGlint + float3(0.72, 0.86, 1.0) * starSparkle;
        float2 wDfg = sampleDfg(0.05, wFacing);
        float3 fixtureLight = evalFixtureLamps(i.worldPos, wN, wV, float3(0.14, 0.26, 0.38), 0.07, 0.0, wDfg) * 1.25;
        [branch] if (uVirtualFillInfo.x != 0) {
            fixtureLight += evalVirtualFillSurface(i.worldPos, wN, wV, float3(0.18, 0.32, 0.44), 0.06, 0.0, wDfg) * 1.55;
        }
        wCol += fixtureLight;
        wCol = lerp(wCol, float3(0.84, 0.93, 0.97) * (0.16 + 0.84 * sunEl) + nightCausticCol * 0.25, poolImpactFoam * 0.72);
        float brushResponse = 0.0;
        if (rmodeW > 0.5 && rmodeW < 1.5) {
            if (uMiscFlags.y > 0.5) wCol = fixtureLight;
            else wCol = graphicWater(wp, poolScreenUv, wt, wDist, wV.y, reflCol, poolImpactFoam,
                                     saturate(uSkyUpperDay.w), brushResponse) + fixtureLight * 0.64;
        } else if (rmodeW >= 1.5) {
            float pathLength = hasRefraction ? painterWaterRayLength(poolBedViewZ - poolStageDepth, wV) : 1.5;
            float depth = hasRefraction ? pathLength * abs(wV.y) : 1.5;
            float lightDay = uMiscFlags.y > 0.5 ? 0.0 : sunEl;
            float3 caustic = causticLight * painterCaustic(caP0, caP1, depth);
            float3 through = painterWaterTransmission(poolRefracted, caustic, depth, pathLength, lightDay);
            float glint = painterWaterGlint(wNh, saturate(dot(wN, wL)), wFacing, dot(reflDir, wL));
            float backscatter = painterBackscatter(wV, wL) * rippleEnergy * lightDay;
            float3 reflection = painterWaterReflection(reflCol, lightDay);
            wCol = lerp(through, reflection, painterWaterFresnel(wFacing, planarCoverage)) + wKey * (glint * lightDay);
            wCol += float3(0.10, 0.46, 0.42) * (0.24 * backscatter) + fixtureLight;
            wCol = lerp(wCol, float3(0.80, 0.94, 0.96) * (0.16 + lightDay), poolImpactFoam * 0.28);
        }
        return markPainterCoverage(outputPbr(i, wCol, max(0.14, brushResponse), outAlpha), i);
    }
)HLSL"
R"HLSL(
    float rmode = uFxViewport.w;
    [branch] if (i.airburstStubMaxRadius.w == -4.0 && i.airburstStubMaxRadius.x > 0.5) {
        float3 nTex;
        [branch] if (hemisphere)
            nTex = gNormalTex.SampleGrad(gLinearClamp, i.uv, uvDx, uvDy).xyz;
        else
            nTex = gNormalTex.SampleGrad(gMaterialWrap, i.uv, uvDx, uvDy).xyz;
        nTex = nTex * 2.0 - 1.0;
        // Style normal gating: Mode 0 = 100% micro-detail, Mode 1 = 15% clean architectural planes, Mode 2 = 25% smooth anime cel!
        float nStrength = (rmode > 0.5 && rmode < 1.5) ? 0.15 : (rmode >= 1.5 ? 0.25 : 1.0);
        nTex.xy *= nStrength;
        float3 dpdx = ddx(i.worldPos);
        float3 dpdy = ddy(i.worldPos);
        // Solve the texture Jacobian in the surface plane. A screen-space
        // cross product alone reverses the relief on one triangle winding.
        float3 t = dpdx * uvDy.y - dpdy * uvDx.y;
        float3 b = dpdy * uvDx.x - dpdx * uvDy.x;
        t -= N * dot(N, t);
        float det = uvDx.x * uvDy.y - uvDx.y * uvDy.x;
        float t2 = dot(t, t);
        if (abs(det) > 1e-14 && t2 > 1e-20) {
            float3 T = t * (sign(det) * rsqrt(t2));
            float3 B = cross(N, T);
            B *= sign(dot(B, b) * det);
            float3 mapped = N * max(nTex.z, 0.01) + T * nTex.x + B * nTex.y;
            N = normalize(mapped);
        }
    }
    float3 V = normalize(uCamPosTime.xyz - i.worldPos);
    [branch] if (hemisphere) {
        float3 radiance = orbitSurface(i, N, V, i.color * texSample.rgb);
        return markPainterCoverage(outputPbr(i, radiance, 0.0, outAlpha), i);
    }
    float3 texLinear = texSample.rgb;
    float3 albedo = i.color * texLinear * i.tintFlags.rgb;
    float metallic = i.matMR.x;
    float baseRough = i.matMR.y;
    float cavity = 1.0;
    [branch] if (i.airburstStubMaxRadius.w == -4.0 && (uOcclusionStrength > 0.0 || uMetalRoughMap > 0.0)) {
        float3 orm = gSurfaceTex.SampleGrad(gMaterialWrap, i.uv, uvDx, uvDy).rgb;
        cavity = lerp(1.0, orm.r, uOcclusionStrength);
        baseRough *= lerp(1.0, orm.g, uMetalRoughMap);
        metallic *= lerp(1.0, orm.b, uMetalRoughMap);
    }
    if (i.airburstStubMaxRadius.w == -4.0 && i.airburstStubMaxRadius.z >= 0.0)
        baseRough = i.airburstStubMaxRadius.z;
    baseRough = max(0.0525, baseRough);
    float3 viewNormal = mul((float3x3)uView, N);
    float3 normalGradient = max(abs(ddx(viewNormal)), abs(ddy(viewNormal)));
    // 0.15m wet stone curb darkening & rain/wetness specular micro-contrast near active water level
    float envWet = saturate(uImportedWaterStrength.y);
    float waterPlaneY = uOpticalParams.y;
    float hWater = i.worldPos.y - waterPlaneY;
    float curbWet = 0.0;
    if (uOpticalParams.w > 0.5 || uWaterParams.y > 0.0 || uMiscFlags.z > 0.5) {
        curbWet = smoothstep(0.16, -0.02, hWater) * smoothstep(-0.75, -0.05, hWater) * (1.0 - metallic);
        // Fade the wet strip when its 18 cm transition falls below a pixel.
        [branch] if (auroraNight() > 0.0) {
            curbWet *= 1.0 - auroraNight() * smoothstep(0.09, 0.28, fwidth(hWater));
        }
    }
    float totalWet = saturate(max(curbWet, envWet * saturate(N.y * 0.75 + 0.25)));
    albedo *= lerp(1.0, 0.55, curbWet * 0.85 + envWet * 0.22);
    baseRough = lerp(baseRough, 0.08, totalWet * 0.88);
    float roughness = min(1.0, sqrt(baseRough * baseRough + min(dot(normalGradient, normalGradient) * 0.55, 0.18)));
    const float2 dfgV = sampleDfg(roughness, saturate(dot(N, V)));
    float3 direct = float3(0.0, 0.0, 0.0);
    float3 ibl = float3(0.0, 0.0, 0.0);
    [branch] if (uMiscFlags.y <= 0.5) {
        float3 L = normalize(uKeyDirShadow.xyz);
        float3 keyCol = uKeyRadTwilight.rgb * uSceneFogColor.w;
        float shadow = 1.0;
        float nl = dot(N, L);
        [branch] if ((uClipReflParams.x <= 0.5 || uKeyDirShadow.w < 1.0) && nl > -0.25 && any(keyCol != 0.0)) {
            shadow = nl > 0.0 ? sampleShadow(i.worldPos, N) : 0.0;
        }
        [branch] if (rmode > 0.5 && rmode < 1.5) {
            // Slate midtones separate the architecture from brightly lit water and fixtures.
            float nls = saturate(nl) * shadow;
            float litPlane = smoothstep(0.26, 0.36, nls);
            float midPlane = smoothstep(0.05, 0.14, nls);
            float dayS = saturate(uSkyUpperDay.w);
            float alLuma = dot(albedo, float3(0.2126, 0.7152, 0.0722));
            float paperVal = lerp(0.33, 0.87, smoothstep(0.02, 0.65, alLuma));
            float3 paper = lerp(float3(0.196, 0.205, 0.275), float3(0.890, 0.869, 0.825), dayS);
            float3 slate = lerp(float3(0.061, 0.070, 0.108), float3(0.290, 0.317, 0.367), dayS);
            float3 indigo = lerp(float3(0.018, 0.020, 0.038), float3(0.074, 0.083, 0.117), dayS);
            float3 plane = lerp(indigo, lerp(slate, paper, litPlane), midPlane);
            float flatReceiver = i.airburstStubMaxRadius.w == -4.0 ? smoothstep(0.65, 0.97, N.y) : 0.0;
            direct = paperVal * plane * (1.0 - 0.23 * flatReceiver);
            ibl = indigo * (paperVal * 0.21 * (1.0 - 0.65 * litPlane));
            float rim2d = smoothstep(0.76, 0.94, 1.0 - saturate(dot(N, V))) * (1.0 - litPlane * 0.7);
            direct = lerp(direct, indigo * 0.67, rim2d * 0.45);
            // Use the face in bind space so rotating a fixture keeps its printed marks in place.
            float3 bindDx = ddx(i.bindPos), bindDy = ddy(i.bindPos);
            float3 face = abs(cross(bindDx, bindDy));
            float3 spread = abs(bindDx) + abs(bindDy);
            float2 planeUv = i.bindPos.xy, uvSpread = spread.xy;
            if (face.y >= max(face.x, face.z)) { planeUv = i.bindPos.xz; uvSpread = spread.xz; }
            else if (face.x > face.z) { planeUv = i.bindPos.zy; uvSpread = spread.zy; }
            float motes = graphicWaterDots(planeUv * 5.6, 0.11, 0.2);
            direct += paper * (0.07 * rim2d + motes * (0.045 + 0.29 * rim2d));

            // A coarser staggered lattice makes open triangles readable among the finer dots.
            float2 grid = planeUv * 1.75;
            grid.x += frac(floor(grid.y) * 0.5);
            float2 p = frac(grid) - 0.5;
            float side = max(-p.y, abs(p.x) * 0.8660254 + p.y * 0.5) - 0.145;
            float pixel = 1.75 * max(uvSpread.x, uvSpread.y);
            float aa = clamp(pixel * 0.5, 0.001, 0.035);
            float triangleMark = 1.0 - smoothstep(0.027 - aa, 0.027 + aa, abs(side));
            triangleMark *= 1.0 - smoothstep(0.045, 0.105, pixel);
            float3 ink = lerp(paper * 0.78, indigo * 0.76, litPlane);
            direct = lerp(direct, ink, triangleMark * 0.54);
        } else [branch] if (rmode >= 1.5) {
            // Petalwake (25443ce): wrapped sun and warm ground reflection.
            // Painted Valley (e523a37): separate light and shadow pigments with a soft edge.
            bool architectural = i.airburstStubMaxRadius.w == -4.0;
            float softWeight = architectural ? 1.0 : 0.68;
            float wrapNdl = saturate((nl + 0.32 * softWeight) / (1.0 + 0.32 * softWeight));
            float terminator = architectural ? smoothstep(0.02, 0.12, nl) : smoothstep(0.0, 0.035, nl + 0.06);
            float lit = terminator * shadow;
            float day = saturate(uSkyUpperDay.w);
            float hemi = saturate(N.y * 0.5 + 0.5);
            float keyPeak = max(keyCol.r, max(keyCol.g, keyCol.b));
            float3 softKey = keyCol / (1.0 + keyPeak * 0.24);

            // The half-tone is resolved on the lit side of the shadow mask.
            float plane = smoothstep(0.18, 0.62, wrapNdl);
            float3 sunPigment = albedo * lerp(float3(1.0, 1.0, 1.0), float3(1.04, 1.0, 0.93), day);
            float3 halfVector = L + V;
            float ndh = saturate(dot(N, halfVector) * rsqrt(max(dot(halfVector, halfVector), 1e-6)));
            float sheenEdge = lerp(0.93, 0.77, roughness);
            float sheen = smoothstep(sheenEdge, sheenEdge + 0.055, ndh) * (1.0 - roughness);
            float3 sheenColor = lerp(float3(0.052, 0.052, 0.052), albedo * 0.55, saturate(metallic));
            direct = softKey * lit * (sunPigment * (0.25 + 0.92 * plane) + sheenColor * sheen);

            // A normal-based hemisphere works at the authored elevation of any platform.
            float3 sky = max(uSkyUpperDay.rgb, float3(0.0, 0.0, 0.0));
            float skyPeak = max(sky.r, max(sky.g, sky.b));
            float3 skyTint = sky / max(skyPeak, 0.01);
            float3 shadowFoot = lerp(float3(0.60, 0.60, 0.87), float3(0.76, 0.68, 0.86), day);
            float3 shadowSky = lerp(float3(0.68, 0.81, 1.0), float3(0.74, 0.90, 1.0), day);
            shadowSky = lerp(shadowSky, skyTint, 0.18 * saturate(skyPeak * 4.0));
            float3 ambientTint = lerp(shadowFoot, shadowSky, hemi);
            float3 toCamera = uCamPosTime.xyz - i.worldPos;
            float distant = smoothstep(24.0 * 24.0, 160.0 * 160.0, dot(toCamera, toCamera)) * day;
            ambientTint = lerp(ambientTint, float3(0.73, 0.90, 0.98), 0.24 * distant);
            float ambient = lerp(0.042, 0.29, day) * lerp(0.52, 1.0, hemi) * (1.0 - 0.25 * lit);
            ibl = albedo * ambientTint * ambient;
            float3 groundBounce = softKey * float3(0.30, 0.36, 0.16);
            ibl += albedo * groundBounce * (0.10 * saturate(1.0 - N.y) * (1.0 - lit));
        } else {
            // Mode 0: Physically Neutral AAA PBR + Sky-Bounce + Wetness Specular Micro-Contrast (hardcoded Fontaine gold lift removed!)
            float sunEl0 = smoothstep(0.02, 0.22, uSunDirGolden.y);
            float effMetal = min(metallic, 0.85);
            float3 goldenKey = keyCol * lerp(float3(1.0, 1.0, 1.0), float3(1.18, 0.97, 0.80), saturate(uSunDirGolden.w));
            if (nl > 0.0 && any(goldenKey != 0.0)) {
                direct = sourcePbr(N, V, L, albedo, roughness, effMetal, dfgV) * (goldenKey * 1.82) * shadow;
            }
            float snowWrap = saturate((nl + 0.24) / 1.24) * saturate(dot(albedo, float3(0.3, 0.5, 0.2)) - 0.45);
            direct += albedo * goldenKey * (0.12 * snowWrap * (0.14 + 0.86 * shadow));
            // Diffuse sky irradiance is continuous across the solar terminator.
            // Only the key light is occluded by its directional shadow map.
            float weight = saturate(N.y * 0.5 + 0.5);
            float3 upper = uAmbientCloud.rgb * 0.40 + uSkyUpperDay.rgb * 0.068;
            float3 lower = uAmbientCloud.rgb * 0.076 + uSkyLowerNight.rgb * 0.019;
            float3 horizon = uSkyLowerNight.rgb * (0.044 * (1.0 - abs(N.y)));
            float3 irradiance = lerp(lower, upper, weight) + horizon;
            // A soft contact band follows the water line, including offset stages.
            float contact = lerp(0.68, 1.0, smoothstep(0.0, 0.56, abs(hWater)));
            ibl = irradiance * albedo * (1.0 - effMetal) * (contact * uSceneFogColor.w);
            if (uEnvironmentView.z > 0.5) {
                float horizonOcc = saturate(1.0 + dot(reflect(-V, N), normalize(i.worldNormal)));
                horizonOcc *= horizonOcc;
                if (uEnvironmentView.x > 0.5) {
                    // PMREM already includes diffuse sky. Retain only a ground
                    // bounce from the analytic fallback when the atlas is live.
                    ibl *= lerp(0.89, 0.35, weight * sunEl0);
                    ibl += environmentPbr(N, V, albedo, roughness, effMetal, dfgV) *
                           (lerp(0.24, 0.92, horizonOcc) * lerp(0.24, 1.0, sunEl0) * contact);
                } else {
                    const float3 F0 = lerp(float3(0.04, 0.04, 0.04), albedo, effMetal);
                    const float3 H = normalize(L + V);
                    const float3 F = F0 + (1.0 - F0) * pow(1.0 - max(0.0, dot(H, V)), 5.0);
                    ibl += F * lerp(uSkyLowerNight.rgb * 0.30, uSkyUpperDay.rgb * 0.85, weight) * (1.0 - roughness) * 0.58 * horizonOcc;
                }
            }
            float wetMicroSpec = pow(1.0 - saturate(dot(N, V)), 4.0) * totalWet * (0.14 + 0.22 * sunEl0);
            ibl += lerp(uSkyLowerNight.rgb + float3(0.05, 0.08, 0.14), uSkyUpperDay.rgb, sunEl0) * wetMicroSpec;
            float skyRim = pow(1.0 - saturate(dot(N, V)), 3.8) * saturate(N.y * 0.6 + 0.4);
            ibl += lerp(float3(0.04, 0.11, 0.26), uSkyUpperDay.rgb * 0.38, sunEl0) * (skyRim * 0.10);
        }
    }

    // glTF occlusion applies to indirect lighting only, never to projectors,
    // the sun, authored emissive surfaces or actual fixture output.
    ibl *= cavity;
    float3 lampLit = evalFixtureLamps(i.worldPos, N, V, albedo, roughness, metallic, dfgV);
    )HLSL" R"HLSL(
    [branch] if (uFixturePoolSettings.x > 0.5) {
        lampLit += evalFixturePool(i, N, V, albedo, roughness, metallic, dfgV);
    }
    [branch] if (uVirtualFillInfo.x != 0) {
        lampLit += evalVirtualFillSurface(i.worldPos, N, V, albedo, roughness, metallic, dfgV);
    }
    // Subtle underwater basin caustics on submerged geometry (driven by daylight OR stage fixtures at night!)
    if (hWater < -0.02 && hWater > -12.0 && (uOpticalParams.w > 0.5 || uWaterParams.y > 0.0)) {
        float wtSub = uOceanLayout.z;
        float2 cSubUv = i.worldPos.xz * 0.85;
        float caS0 = sin(cSubUv.x * 2.3 + wtSub * 1.4 + sin(cSubUv.y * 1.9 - wtSub * 1.1));
        float caS1 = cos(cSubUv.y * 2.5 - wtSub * 1.3 + cos(cSubUv.x * 2.1 + wtSub * 0.9));
        float subCaustic = rmode >= 1.5 ? painterCaustic(caS0, caS1, -hWater)
            : pow(saturate(0.5 + 0.5 * caS0 * caS1), 3.8) * exp(0.24 * hWater);
        subCaustic *= saturate(N.y * 0.7 + 0.3);
        float3 subEnergy = uKeyRadTwilight.rgb * (0.16 * saturate(uSkyUpperDay.w)) + lampLit * 0.55;
        lampLit += subEnergy * (subCaustic * 0.42);
    }
    // Style-distinct night/fixture lighting response (prevents Mode 1 & Mode 2 from collapsing into Mode 0 PBR at night!)
    if (rmode > 0.5 && rmode < 1.5) {
        // Mode 1: Quantize fixture lighting into 3 crisp paper-slate graphic bands even at night!
        float lPeak = max(lampLit.r, max(lampLit.g, lampLit.b));
        if (lPeak > 1e-4) {
            float3 lHue = lampLit / lPeak;
            float qBand = smoothstep(0.04, 0.09, lPeak) * 0.28
                        + smoothstep(0.24, 0.34, lPeak) * 0.42
                        + smoothstep(0.68, 0.82, lPeak) * 0.55;
            float3 graphicTint = lerp(float3(0.84, 0.90, 0.96), lHue, 0.62);
            float flatReceiver = i.airburstStubMaxRadius.w == -4.0 ? smoothstep(0.65, 0.97, N.y) : 0.0;
            lampLit = graphicTint * (qBand * min(lPeak * 0.45 + 0.65, 1.85)) * (1.0 - flatReceiver * 0.38);
        }
    } else if (rmode >= 1.5) {
        // Preserve the actual lamp hue and local projection. The continuous toe keeps dim cues visible.
        float night = 1.0 - saturate(uSkyUpperDay.w);
        float lPeak = max(lampLit.r, max(lampLit.g, lampLit.b));
        float toe = 1.0 + (0.18 + 0.30 * night) / (1.0 + 8.0 * lPeak);
        lampLit *= toe;
        // Lamp evaluators already shaded the receiver with its material. Reuse that color for bounce.
        float nightBounce = night * (0.035 + 0.085 * saturate(1.0 - abs(N.y)));
        ibl += lampLit * nightBounce;
    }
    float emissionGain = i.emissive.a < 0.0 && uClipReflParams.x > 0.5 ? 0.0 : abs(i.emissive.a);
    float3 emissive = i.emissive.rgb * emissionGain;
    float3 col = direct + ibl + lampLit + emissive;

    [branch] if (uProjHeader.x > 0u && (uProjHeader.z & 2u) != 0u) {
        const float3 projRad = eval_video_projector_radiance_normal(i.worldPos, N, true, 1u, uClipReflParams.x > 0.5);
        col += projRad * max(albedo, float3(0.05, 0.05, 0.05));
    }

    // Fallback selection rim highlight (when blueprint pass is off)
    if (i.tintFlags.a > 0.5) {
        float rim = pow(1.0 - saturate(dot(N, V)), 2.2);
        col += float3(0.0, 0.85, 1.0) * (0.35 + 0.85 * rim);
    }

    float reactive = max(emissive.r, max(emissive.g, emissive.b)) > 0.5 ? 0.35 : 0.0;
    return markPainterCoverage(outputPbr(i, col, reactive, outAlpha), i);
}

[earlydepthstencil]
MrtOut ps_pbr_visible(PbrVsOut i, bool frontFacing : SV_IsFrontFace) {
    return ps_pbr(i, frontFacing);
}

// #403 Translucent Blueprint Hologram Shader (Selected = #00D8FF Cyan, Pre-Select = #FFB020 Amber, Ctrl-Add = #34E89E Mint, Hover = #7CEEFF Ice Cyan)
float3 blueprintTintColor(float mode) {
    if (mode > 3.5) return float3(0.48, 0.93, 1.00); // Hover Ice Cyan
    if (mode > 2.5) return float3(0.20, 0.91, 0.62); // Ctrl-Add PRTS Mint
    if (mode > 1.5) return float3(1.00, 0.69, 0.12); // Marquee Pre-Select Warm Amber
    return float3(0.00, 0.85, 1.00);                 // Active Selection Blueprint Cyan
}

MrtOut ps_blueprint(PbrVsOut i, bool frontFacing : SV_IsFrontFace) {
    clipPbrFixture(i.bindPos, i.airburstStubMinSplit, i.airburstStubMaxRadius, frontFacing);
    float3 N = normalize(i.worldNormal);
    if (!frontFacing) N = -N;
    float3 V = normalize(uCamPosTime.xyz - i.worldPos);
    float ndv = saturate(abs(dot(N, V)));
    float fresnel = pow(1.0 - ndv, 2.0);
    float3 tint = blueprintTintColor(i.tintFlags.a);
    // Subtle procedural architectural drafting wireframe grid + rising blueprint scanline
    float3 g = abs(frac(i.worldPos * 6.0) - 0.5);
    float gridLine = 1.0 - smoothstep(0.03, 0.08, min(g.x, min(g.y, g.z)));
    float scan = 0.5 + 0.5 * sin(i.worldPos.y * 28.0 - uCamPosTime.w * 4.5);
    float scanBand = smoothstep(0.72, 0.98, scan) * 0.25;
    float3 bodyCol = tint * (0.48 + 1.45 * fresnel + gridLine * 0.65 + scanBand) + float3(0.85, 0.96, 1.0) * (pow(fresnel, 3.0) * 0.85);
    float alpha = saturate((frontFacing ? 0.34 : 0.18) + fresnel * 0.52 + gridLine * 0.22);
    MrtOut o;
    o.color = float4(bodyCol, alpha);
    o.motion = 0.0;
    o.reactive = 0.5;
    return o;
}

MrtOut ps_blueprint_xray(PbrVsOut i, bool frontFacing : SV_IsFrontFace) {
    clipPbrFixture(i.bindPos, i.airburstStubMinSplit, i.airburstStubMaxRadius, frontFacing);
    if (!frontFacing) discard;
    float3 N = normalize(i.worldNormal);
    float3 V = normalize(uCamPosTime.xyz - i.worldPos);
    float fresnel = pow(1.0 - saturate(abs(dot(N, V))), 1.8);
    float3 tint = blueprintTintColor(i.tintFlags.a);
    float hatch = step(0.65, frac((i.pos.x - i.pos.y) * 0.22));
    float alpha = saturate(0.09 + fresnel * 0.24 + hatch * 0.05);
    MrtOut o;
    o.color = float4(tint * (0.75 + 0.85 * fresnel), alpha);
    o.motion = 0.0;
    o.reactive = 0.2;
    return o;
}

)HLSL" R"HLSL(
// ---------------- Pass 4: Ocean / Lake Water Surface ----------------
struct OceanIn {
    float3 pos : POSITION;
};

struct OceanVsOut {
    float4 pos : SV_Position;
    float3 worldPos : TEXCOORD0;
    float4 currClip : TEXCOORD1;
    float4 prevClip : TEXCOORD2;
    float2 oceanUv : TEXCOORD3;
};

static const float kOceanHalfTexel = 0.5 / 128.0;

float3 ocean_sky(float3 origin, float3 direction) {
    const float3 night = lerp(uSkyLowerNight.rgb, uSkyUpperDay.rgb, pow(saturate(direction.y), 0.55));
    if (uOceanLayout.w <= 0.0) return float3(0.0, 0.0, 0.0);
    if (uEnvironmentView.w >= 0.0) return publishedSky(direction, false).rgb;
    if (uSkyParams.y <= 0.5) return night;
    const float3 physical = atmosphereSkyRadiance(origin, direction, uSunDirGolden.xyz, 0.0, false);
    return max(physical * commercialSkyExposure(), 0.0);
}

OceanVsOut vs_ocean(OceanIn v) {
    OceanVsOut o;
    float3 wp = float3(v.pos.x + uOceanLayout.x, uWaterParams.x, v.pos.z + uOceanLayout.y);
    o.oceanUv = wp.xz;
    if (uWaterParams.y > 0.0) {
        const float3 displacement =
              gOceanDisplacement.SampleLevel(gLinearWrap, float3(o.oceanUv / 256.0 + kOceanHalfTexel, 0), 0).xyz
            + gOceanDisplacement.SampleLevel(gLinearWrap, float3(o.oceanUv / 32.0 + kOceanHalfTexel, 1), 0).xyz
            + gOceanDisplacement.SampleLevel(gLinearWrap, float3(o.oceanUv / 4.0 + kOceanHalfTexel, 2), 0).xyz;
        wp += displacement * uWaterParams.y;
    }
    o.worldPos = wp;
    o.pos = mul(uViewProj, float4(wp, 1.0));
    o.currClip = o.pos;
    o.prevClip = mul(uPrevViewProj, float4(wp, 1.0));
    return o;
}

float2 rainRipples(float2 p, float t) {
    float2 slope = float2(0.0, 0.0);
    [unroll] for (int layer = 0; layer < 2; ++layer) {
        float sc = (layer == 0) ? 0.42 : 0.67;
        float2 q = p / sc + float(layer) * 17.31;
        float2 cell = floor(q);
        [unroll] for (int j = -1; j <= 1; ++j) {
            [unroll] for (int i = -1; i <= 1; ++i) {
                float2 c = cell + float2(float(i), float(j));
                float h = hash21(c + float(layer) * 3.7);
                float ph = frac(t * (0.7 + 0.6 * h) + h * 7.31);
                float2 d = q - (c + float2(hash21(c + 3.1), hash21(c + 7.7)));
                float r = length(d);
                float w = r - ph * 1.15;
                float ring = exp(-w * w * 55.0) * (1.0 - ph) * (1.0 - ph);
                if (r > 1e-4) slope += (d / r) * cos(w * 30.0) * ring;
            }
        }
    }
    return slope * 0.30;
}

// Periodic foam coverage from vue3-threejs-water/foam.ts.
float ocean_foam_coverage(float2 surface_position, float breaking, float shore, float impact) {
    const float2 wind_dir = float2(0.94, 0.342);
    const float2 foam_position = surface_position - wind_dir * uOceanOptics.w * 0.035 * uOceanLayout.z;
    const float2 foam_uv = float2(dot(foam_position, wind_dir), dot(foam_position, float2(-0.342, 0.94)));
    const float filaments = gOceanFoam.Sample(gLinearWrap, float3(foam_uv * float2(0.055, 0.038), 0)).r;
    const float2 detail_uv = float2(dot(foam_uv, float2(0.8, 0.6)), dot(foam_uv, float2(-0.6, 0.8)));
    const float detail = gOceanFoam.Sample(gLinearWrap, float3(detail_uv * float2(0.17, 0.13) + 0.37, 0)).r;
    const float pattern = filaments * lerp(0.85, 1.0, detail);
    const float crest = (smoothstep(0.5, 0.95, breaking) * 0.24 + sqrt(saturate(breaking)) * 0.5) * pattern;
    const float textured = clamp(crest + (shore + impact * 1.6) * 0.5 * pattern, 0.0, 0.78);
    return max(textured, impact * 0.35);
}

MrtOut ps_ocean(OceanVsOut i) {
    MrtOut o;
    float t = uOceanLayout.z;
    float2 p = i.worldPos.xz;
    float dist = length(i.worldPos - uCamPosTime.xyz);
    float2 slope = float2(0.0, 0.0);
    float impact_foam = 0.0;
    const float2 uv0 = i.oceanUv / 256.0 + kOceanHalfTexel;
    const float2 uv1 = i.oceanUv / 32.0 + kOceanHalfTexel;
    const float2 uv2 = i.oceanUv / 4.0 + kOceanHalfTexel;
    const float footprint = max(length(ddx(uv2) * 128.0), length(ddy(uv2) * 128.0));
    const float fine_resolved = 1.0 - smoothstep(1.0, 4.0, footprint);
    const float4 n0 = gOceanNormal.Sample(gLinearWrap, float3(uv0, 0));
    const float4 n1 = gOceanNormal.Sample(gLinearWrap, float3(uv1, 1));
    const float4 n2 = gOceanNormal.SampleBias(gLinearWrap, float3(uv2, 2), 1.0 - fine_resolved);
    const float2 fine = n2.xz / max(n2.y, 0.25);
    float2 extra = fine * (1.5 * fine_resolved);
    extra *= 0.08 / max(0.08, length(extra));
    const bool lamp_only = uMiscFlags.y > 0.5;
    const bool underwater = uCamPosTime.y < i.worldPos.y - 0.12;
    const bool open_surface = !lamp_only && !underwater && uProj[3][3] < 0.5 && uWaterParams.y > 0.0;
    const bool planar_enabled = (((uint)(uMoonDirFlags.w + 0.5)) & 8u) != 0u;
    const bool sky_only = open_surface && !planar_enabled;
    const float wave_weight = open_surface ? saturate(uWaterParams.y * 2.0) : 0.0;
    // The short FFT tile repeats every four metres. Bend a second train around
    // the long waves and shelter its lee side. Sample its existing mip chain
    // with the undisturbed footprint so camera motion cannot move the pattern.
    const float windward = saturate(0.5 + dot(n1.xz, float2(0.94, 0.342)) * 3.2);
    const float near_wave = 1.0 - smoothstep(5.0, 18.0, footprint);
    [branch] if (open_surface && planar_enabled && near_wave > 0.0) {
        const float2 along = float2(0.51, 0.86017);
        const float2 across = float2(-along.y, along.x);
        float2 cross_uv = float2(dot(i.oceanUv, along), dot(i.oceanUv, across)) * float2(0.307, 0.159);
        cross_uv += n0.xz * 0.38 + n1.zx * 0.16 + float2(0.37, 0.61);
        const float mip = log2(max(1.0, footprint * 0.90));
        const float3 wave = gOceanNormal.SampleLevel(gLinearWrap, float3(cross_uv, 2), mip).xyz;
        const float2 secondary = (along * wave.x + across * (wave.z * 0.52)) / max(0.35, wave.y);
        extra *= lerp(0.56, 1.18, windward);
        extra += secondary * (near_wave * lerp(0.28, 0.68, windward)) * rsqrt(1.0 + 12.0 * dot(secondary, secondary));
    }
    slope = (n0.xz / max(n0.y, 0.25) + n1.xz / max(n1.y, 0.25) * exp(-dist * 0.0004)
             + (fine + extra) * exp(-dist * 0.0015)) * uWaterParams.y;
    // Without a planar mirror the sky lookup doubles each change in normal
    // angle. Retain the long swell but filter the shorter wind waves before
    // adding authored normals, rain and local jet impacts at full strength.
    [branch] if (sky_only) {
        const float2 swell = n0.xz / max(n0.y, 0.25) * uWaterParams.y;
        slope = slope * lerp(0.38, 0.52, near_wave) + swell * 0.32;
    }
    [branch] if (uImportedWaterStrength.x != 0.0) {
        const float2 local = p - uImportedWaterOriginPeriod.xy;
        const float2 u = uImportedWaterTangents.xy, v = uImportedWaterTangents.zw;
        const float2 uv = float2(dot(local, u), dot(local, v)) * uImportedWaterOriginPeriod.zw;
        const float2 rg = gImportedWaterNormal.Sample(gLinearWrap, uv).rg * 2.0 - 1.0;
        slope += (u * rg.x + v * rg.y) * uImportedWaterStrength.x;
    }
    const float breaking = saturate(n0.a + n1.a * 0.22);

    if (uWaterParams.z > 0.001) {
        slope += rainRipples(p, t) * uWaterParams.z * exp(-dist * 0.025);
    }

    if (uMiscFlags.z > 0.5) {
        const float2 bounds = max(uImpactBounds.zw, 1.0);
        const float2 iuv = (p - uImpactBounds.xy) / bounds;
        if (all(iuv >= 0.002) && all(iuv <= 0.998)) {
            uint impact_width, impact_height;
            gImpactTex.GetDimensions(impact_width, impact_height);
            const float2 e = rcp(float2(impact_width, impact_height));
            const float hL = gImpactTex.SampleLevel(gLinearClamp, iuv - float2(e.x, 0.0), 0).r;
            const float hR = gImpactTex.SampleLevel(gLinearClamp, iuv + float2(e.x, 0.0), 0).r;
            const float hD = gImpactTex.SampleLevel(gLinearClamp, iuv - float2(0.0, e.y), 0).r;
            const float hU = gImpactTex.SampleLevel(gLinearClamp, iuv + float2(0.0, e.y), 0).r;
            slope += float2(hL - hR, hD - hU) * 3.0 / (bounds * e);
            impact_foam = saturate(gImpactTex.SampleLevel(gLinearClamp, iuv, 0).b * 1.3);
        }
    }

    const float3 normal = normalize(float3(slope.x, 1.0, slope.y)) * (underwater ? -1.0 : 1.0);
    const float3 view_dir = waterViewDir(i.worldPos);
    const float incidence = dot(view_dir, normal);
    const float facing = saturate(incidence);
    const float daylight = lamp_only ? 0.0 : uSkyUpperDay.w;
    const float3 water_color = lamp_only ? float3(0.0, 0.0, 0.0) : uOceanOptics.rgb;
    const float3 sun = normalize(uSunDirGolden.xyz);
    const float3 sun_color = lamp_only ? float3(0.0, 0.0, 0.0) : uKeyRadTwilight.rgb / 3.0;
    const float2 pixel_uv = i.pos.xy * uScreenParams.zw;
    const float stage_depth = -mul(uView, float4(i.worldPos, 1.0)).z;
    const float thickness = max(ocean_view_depth(ocean_scene_depth(pixel_uv)) - stage_depth, 0.0);
    const float2 distortion = float2(normal.x, -normal.z) * min(thickness * 0.0015, 0.025);
    float2 refracted_uv = clamp(pixel_uv + distortion, 0.002, 0.998);
    const float distorted_depth = ocean_view_depth(ocean_scene_depth(refracted_uv));
    if (distorted_depth < stage_depth) refracted_uv = pixel_uv;
    const float3 refraction = gOceanScene.SampleLevel(gLinearClamp, refracted_uv, 0).rgb;
)HLSL" R"HLSL(
    const bool painter_water = uFxViewport.w >= 1.5 && !lamp_only;
    const float sampledDepth = distorted_depth >= stage_depth ? distorted_depth - stage_depth : thickness;
    const float painterPath = painter_water ? painterWaterRayLength(sampledDepth, view_dir) : 0.0;
    const float painterDepth = painterPath * abs(view_dir.y);
    const float3 absorption = exp(-float3(0.29, 0.065, 0.045) * thickness);
    const float3 shallow = water_color * (0.12 + daylight * 0.7);
    const float3 deep = water_color * float3(0.25, 0.32, 0.5) * (0.1 + 0.9 * daylight);
    const float3 scatter = lerp(shallow, deep, smoothstep(10.0, 65.0, thickness));
    // Shallow animated dual-layer basin caustics (daylight + fixture-lit night underwater caustics!)
    float3 causticRgb = float3(0.0, 0.0, 0.0);
    float causticDepth = painter_water ? painterDepth : thickness;
    if (causticDepth > 0.05 && causticDepth < 14.0) {
        float3 nightCaustics = evalLocalCausticLight(i.worldPos);
        float nightEnergy = max(nightCaustics.r, max(nightCaustics.g, nightCaustics.b));
        if (max(daylight, nightEnergy) > 0.02) {
            float2 cUv = (p + distortion * 40.0) * 0.85;
            float ca0 = sin(cUv.x * 2.3 + t * 1.4 + sin(cUv.y * 1.9 - t * 1.1));
            float ca1 = cos(cUv.y * 2.5 - t * 1.3 + cos(cUv.x * 2.1 + t * 0.9));
            float cPat = pow(saturate(0.5 + 0.5 * ca0 * ca1), 3.8) * exp(-0.22 * thickness);
            if (painter_water) cPat = painterCaustic(ca0, ca1, painterDepth);
            causticRgb = (sun_color * (daylight * 0.28) + nightCaustics * 0.45) * cPat;
        }
    }
    const float3 through = painter_water
        ? painterWaterTransmission(refraction, causticRgb, painterDepth, painterPath, daylight)
        : (refraction + causticRgb) * absorption + scatter * (1.0 - absorption);

    const float3 sky_direction = reflect(-view_dir, normal);
    const float3 sky_sample_dir = painter_water
        ? normalize(sky_direction + float3(0.0, 0.04, 0.0)) : sky_direction;
    float3 reflection = lerp(water_color * (0.08 + 0.2 * daylight),
        ocean_sky(i.worldPos, sky_sample_dir), smoothstep(-0.12, 0.12, sky_sample_dir.y));
    float planarCoverage = 0.0;
    if (!underwater && planar_enabled) {
        const float3 mirror_point = float3(i.worldPos.x, 2.0 * uWaterParams.x - i.worldPos.y, i.worldPos.z);
        const float3 mirror_view = mul(uView, float4(mirror_point, 1.0)).xyz;
        const float projectionW = waterProjectionW(mirror_view.z);
        if (projectionW > 0.0) {
            // Only the projection scales enter the unjittered mirror sample.
            const float2 ndc = mirror_view.xy * float2(uProj[0][0], uProj[1][1]) / projectionW;
            const float3 perturbation = mul((float3x3)uView, normal - float3(0.0, 1.0, 0.0));
            // view * mirror_y reverses Reflector's camera X, and DX texture rows reverse WebGL Y.
            float2 mirror_uv = float2(ndc.x * 0.5 + 0.5, 0.5 - ndc.y * 0.5)
                - perturbation.xy * (0.035 + 0.18 / max(dist, 8.0));
            // Looking across the basin, most of the vertical reflection shift
            // lives in view Z. A soft limit keeps crests from forming flat
            // plateaus, while the waterline stays pinned to the reflected bank.
            [branch] if (open_surface) {
                const float glancing = 1.0 - smoothstep(0.20, 0.86, abs(view_dir.y));
                const float room = smoothstep(0.05, 1.25, thickness);
                const float ripple = perturbation.z * lerp(0.19, 0.43, auroraNight());
                const float tilt = ripple * rsqrt(1.0 + 1650.0 * ripple * ripple);
                mirror_uv.y += tilt * glancing * room;
                // A displaced projection can leave the mirror near the frame
                // boundary. Compress only that axis towards its undistorted
                // sample instead of exposing a bright strip of unrelated sky.
                const float2 margin = max(min(pixel_uv, 1.0 - pixel_uv), 0.00001);
                const float2 shift = mirror_uv - pixel_uv;
                mirror_uv = pixel_uv + shift * margin * rsqrt(margin * margin + shift * shift);
            }
            if (all(mirror_uv >= 0.0) && all(mirror_uv <= 1.0)) {
                const float2 edge = min(mirror_uv, 1.0 - mirror_uv);
                planarCoverage = open_surface ? 1.0 : smoothstep(0.0, 0.04, min(edge.x, edge.y));
                reflection = lerp(reflection, gReflTex.SampleLevel(gLinearClamp, mirror_uv, 0).rgb, planarCoverage);
            }
        }
    }
    const float fresnel_base = 0.0204 + 0.9796 * pow(1.0 - facing, 5.0);
    float fresnel = fresnel_base * smoothstep(0.0, 0.18, incidence);
    fresnel = lerp(fresnel, fresnel_base * 0.84, planarCoverage * auroraNight());
    // When a pixel spans several crests, use the mean plane to estimate
    // masking. Do not let back-facing microfacets erase the distant mirror.
    const float plane_facing = saturate(abs(view_dir.y));
    const float grazing = 1.0 - smoothstep(0.055, 0.32, plane_facing);
    const float resolved_facing = lerp(facing, plane_facing, 0.35 + 0.42 * (1.0 - near_wave));
    const float mirror_fresnel = 0.0204 + 0.9796 * pow(1.0 - resolved_facing, 5.0);
    const float resolved_weight = sky_only ? 0.42 : planarCoverage;
    fresnel = lerp(fresnel, mirror_fresnel * 0.86, wave_weight * resolved_weight * grazing * 0.78);
    float3 col = lerp(through, reflection, fresnel);
    const float3 half_dir = normalize(view_dir + sun);
    const float nh = max(dot(normal, half_dir), 0.0);
    const float nl = max(dot(normal, sun), 0.0);
    const float vh = max(dot(view_dir, half_dir), 0.001);
    const float roughness = 0.18 + min(uOceanOptics.w / 30.0, 1.0) * 0.05
        + wave_weight * (0.024 * (windward - 0.5) + 0.018 * (1.0 - near_wave));
    const float alpha2 = pow(roughness, 4.0);
    const float denominator = nh * nh * (alpha2 - 1.0) + 1.0;
    const float distribution = alpha2 / (3.14159265 * denominator * denominator);
    const float sun_fresnel = 0.0204 + 0.9796 * pow(1.0 - vh, 5.0);
    const float geometry = min(1.0, min(2.0 * nh * facing / vh, 2.0 * nh * nl / vh));
    col += sun_color * min(distribution * sun_fresnel * geometry / (4.0 * max(facing, 0.08)), 6.0) * daylight * 0.55;
    // Limit transmission to the actual height above the local water plane.
    // A constant cyan backlight turns the entire horizon into a glowing line
    // at sunset, even on a warm lake. Keep the crest tint tied to the basin.
    const float wave_height = open_surface ? i.worldPos.y - uWaterParams.x : i.worldPos.y;
    const float3 tint = float3(0.04, 0.09, 0.12) + water_color * float3(0.20, 0.52, 0.69);
    const float3 crest_tint = tint * (0.165 / (0.14 + max(tint.r, max(tint.g, tint.b))));
    const float3 transmitted_tint = open_surface ? crest_tint : float3(0.025, 0.30, 0.28);
    const float3 back_tint = open_surface ? crest_tint * 0.65 : float3(0.008, 0.16, 0.13);
    const float backlight = pow(max(dot(view_dir, -sun), 0.0), 4.0);
    const float crestSss = pow(saturate(dot(view_dir, normalize(-sun + normal * 0.6))), 3.0) *
        saturate(0.35 + max(wave_height, 0.0) * 1.8) * (1.0 - facing) * (0.12 + 0.88 * daylight);
    col += back_tint * backlight * max(wave_height + 0.15, 0.0) * daylight * (1.0 - facing);
    col += transmitted_tint * crestSss;
    // Depth is measured along the camera ray. Shorten the apparent foam
    // band near eye level, with small breaks on the sheltered side of swells.
    const float shore_width = lerp(1.15, 0.46 + 0.60 * plane_facing + 0.26 * windward, wave_weight);
    const float shore = (1.0 - smoothstep(0.0, shore_width, thickness)) * smoothstep(0.04, 0.25, thickness)
        * lerp(1.0, 0.48 + windward, wave_weight);
    const float foam = ocean_foam_coverage(i.oceanUv, breaking, shore, impact_foam);
    const float3 foam_color = float3(0.84, 0.93, 0.96) * (0.14 + daylight * 0.86);
    col = lerp(col, foam_color, foam);
    float brushResponse = 0.0;
    if (uFxViewport.w > 0.5 && uFxViewport.w < 1.5 && !lamp_only && !underwater) {
        col = graphicWater(i.oceanUv, pixel_uv, t, dist, view_dir.y, reflection,
                           max(foam * 0.62, impact_foam), daylight, brushResponse);
    } else if (painter_water) {
        float glint = painterWaterGlint(nh, nl, facing, dot(sky_direction, sun));
        float backscatter = painterBackscatter(view_dir, sun) * breaking * daylight;
        col = lerp(through, painterWaterReflection(reflection, daylight),
                   painterWaterFresnel(facing, planarCoverage));
        col += sun_color * (glint * daylight) + float3(0.10, 0.46, 0.42) * (0.24 * backscatter);
        col = lerp(col, foam_color, max(foam * 0.20, impact_foam * 0.29));
    }
    if (underwater) {
        const float total_reflection = smoothstep(0.96, 1.02, 1.333 * 1.333 * (1.0 - facing * facing));
        const float3 direction = normalize(refract(-view_dir, normal, 1.333) + float3(0.0, 0.0001, 0.0));
        const float3 through_sky = ocean_sky(i.worldPos, direction);
        const float far_plane = uCamRightFar.w;
        const float geometryDepth = painter_water ? stage_depth + sampledDepth : distorted_depth;
        const float has_geometry = 1.0 - smoothstep(far_plane * 0.94, far_plane * 0.99, geometryDepth);
        float3 transmitted = lerp(through_sky, refraction, has_geometry);
        if (painter_water) {
            float eyeDepth = i.worldPos.y - uCamPosTime.y;
            float eyePath = length(i.worldPos - uCamPosTime.xyz);
            transmitted = painterWaterTransmission(transmitted, 0.0, eyeDepth, eyePath, daylight);
        }
        const float3 internal = float3(0.008, 0.105, 0.135) * (0.035 + 0.965 * daylight)
            * (0.72 + 0.28 * normal.y * normal.y);
        col = lerp(transmitted, internal, max(total_reflection, fresnel_base));
        const float3 refracted_sun = -refract(-sun, float3(0.0, 1.0, 0.0), 1.0 / 1.333);
        col += sun_color * pow(max(dot(-view_dir, refracted_sun), 0.0), 96.0) * 0.75 * (1.0 - total_reflection);
    }
    [branch] if (uProjHeader.x > 0u && (uProjHeader.z & 4u) != 0u) {
        col += eval_video_projector_radiance(i.worldPos, 2u, uClipReflParams.x > 0.5) * 0.65;
    }

    // Unified fog equation matching outputPbr across Mode 0 / Mode 1 / Mode 2 (eliminating horizon seam!)
    if (uFxViewport.w >= 1.5 && !lamp_only && uSkyUpperDay.w > 0.1) {
        col = painterAerial(col, stage_depth, i.worldPos.y);
    } else if (!(uFxViewport.w > 0.5 && uFxViewport.w < 1.5) && !lamp_only
               && (uSceneFogParams.z > 0.0 || uSceneFogParams.y > uSceneFogParams.x)) {
        col = basinAerial(col, i.worldPos, stage_depth);
    } else if (!(uFxViewport.w > 0.5 && uFxViewport.w < 1.5) && uSkyParams.w > 0.0 && !lamp_only) {
        const float haze = 1.0 - exp(-pow(dist * max(uSkyParams.w, 0.0), 1.3));
        col = lerp(col, uSkyLowerNight.rgb, haze);
    }

    float2 currNdc = i.currClip.xy / max(abs(i.currClip.w), 1e-5);
    float2 prevNdc = i.prevClip.xy / max(abs(i.prevClip.w), 1e-5);
    o.color = float4(max(col, 0.0), uFxViewport.w >= 1.5 ? 2.0 : 1.0);
    o.motion = (currNdc - prevNdc - uFxViewport.yz) * 0.5;
    o.reactive = max(saturate(0.25 + foam * 0.6), brushResponse);
    return o;
}

)HLSL";

const char kScenePart3Hlsl[] = R"HLSL(
// ---------------- Pass 5: Fountain Water Jets (Stretched Billboards + Reactive Mask = 1.0) ----------------
struct WaterVsOut {
    float4 pos : SV_Position;
    float2 uv : TEXCOORD0;
    float3 color : TEXCOORD1;
    float alpha : TEXCOORD2;
    float style : TEXCOORD3;
    float2 motion : TEXCOORD4;
    float3 worldPos : TEXCOORD5;
    float4 shadeParams : TEXCOORD6; // key directions, Mie boost, core end falloff or graphic density
};

WaterVsOut water_billboard_vertex(uint vertexId, GpuWaterBillboard wb, bool writeMotion) {
    static const float2 kCorners[6] = {
        float2(-1.0, 0.0), float2( 1.0, 0.0), float2(-1.0, 1.0),
        float2(-1.0, 1.0), float2( 1.0, 0.0), float2( 1.0, 1.0)
    };
    float2 corner = kCorners[vertexId];

    float3 head = wb.headSize.xyz;
    float3 tail = wb.tailAlpha.xyz;
    float width = wb.headSize.w;
    float4 hv = mul(uView, float4(head, 1.0));
    float4 tv = mul(uView, float4(tail, 1.0));
    float3 axis = hv.xyz - tv.xyz;
    float axisLen = length(axis.xy);
    float2 across = axisLen > 1e-5 ? normalize(float2(-axis.y, axis.x)) : float2(1.0, 0.0);
    bool core = wb.colorStyle.w > 2.5 && wb.colorStyle.w < 3.5;
    bool compact = wb.colorStyle.w > 0.5 && wb.colorStyle.w < 1.5;
    const float pixel = uClipReflParams.w;
    const bool graphic = uFxViewport.w > 0.5 && uFxViewport.w < 1.5;
    float floorFactor = core ? (graphic ? 2.2 : 2.8) : (wb.colorStyle.w > 0.5 ? 1.9 : 1.6);
    float effW = max(width, pixel * floorFactor * max(0.2, -hv.z));
    float coverage = core ? 1.0 : width / max(1e-6, effW);
    if (compact) effW *= wb.velocityAndCrown.w;

    float4 pv = lerp(tv, hv, corner.y);
    const bool waterMark = graphic && !core;
    const float minLength = effW * (waterMark ? 0.90 : 0.70);
    float coreProfile = 0.0;
    if (core) {
        coreProfile = max(0.0, -wb.velocityAndCrown.w);
        if (!graphic) {
            // Extend only the projected footprint. The two halves of a shared joint
            // each contribute 50% there, and exposed ends fade instead of cutting off.
            float aspect = axisLen / max(effW, 1e-5);
            float overlap = min(0.45, 0.90 / max(aspect, 0.01));
            pv.xy += axis.xy * ((2.0 * corner.y - 1.0) * overlap);
            coreProfile = 1.0 + 0.5 / max(overlap, 1e-5);
            // As the projected stream slows at the crest, let the droplets take over.
            coverage *= lerp(0.38, 1.0, smoothstep(0.15, 1.65, aspect));
        }
    }
    // A foreshortened streak at the apex still has a finite projected diameter.
    if (!core && axisLen < minLength) {
        float2 along = axisLen > 1e-5 ? normalize(axis.xy) : float2(0.0, 1.0);
        pv.xy += along * (corner.y - 0.5) * (minLength - axisLen);
    }
    pv.xy += across * corner.x * effW * 0.5;

    WaterVsOut o = (WaterVsOut)0;
    o.pos = mul(uProj, pv);
    if (waterMark && !writeMotion && uClipReflParams.x < 0.5) {
        float2 clipUv = o.pos.xy / max(abs(o.pos.w), 0.001) * float2(0.5, -0.5) + 0.5;
        o.pos.xy += graphicBrushOffset(clipUv) * float2(2.0, -2.0) * o.pos.w * 0.54;
    }
    o.uv = corner;
    o.color = wb.colorStyle.rgb * coverage;
    o.alpha = wb.tailAlpha.w;
    o.style = wb.colorStyle.w;
    o.worldPos = lerp(tail, head, corner.y);
    float3 wAxis = head - tail;
    float wAxisLen = length(wAxis);
    float3 jetAxis = wAxisLen > 1e-4 ? (wAxis / wAxisLen) : float3(0.0, 1.0, 0.0);
    // Cylindrical shading basis + Henyey-Greenstein Mie forward scatter (g = 0.68) hoisted to VS for minimal PS VGPRs.
    float3 V = normalize(uCamPosTime.xyz - o.worldPos);
    float3 L = normalize(uKeyDirShadow.xyz);
    float3 cylRight = normalize(cross(V, jetAxis) + float3(1e-4, 0.0, 0.0));
    float cosTheta = dot(-V, L);
    float hgBase = max(0.08, 1.4624 - 1.36 * cosTheta);
    float miePhase = 0.042781 / (hgBase * sqrt(hgBase));
    float mieBoost = saturate(miePhase * 0.85) * (0.25 + 0.75 * saturate(uSkyUpperDay.w));
    o.shadeParams = float4(dot(cylRight, L), dot(V, L), mieBoost, coreProfile);
    if (writeMotion) {
        // Jet ribbons write real XeSS motion. Droplet PSOs mask off RT1.
        float dt = clamp(uOpticalParams.x, 0.004, 0.05);
        float3 vel = wb.velocityAndCrown.xyz;
        float3 prevWorld = (dot(vel, vel) > 1e-4) ? (o.worldPos - vel * dt) : lerp(tail, head, max(0.0, corner.y - 0.35));
        float4 currClip = mul(uViewProj, float4(o.worldPos, 1.0));
        float4 prevClip = mul(uPrevViewProj, float4(prevWorld, 1.0));
        float2 currNdc = currClip.xy / max(abs(currClip.w), 1e-5);
        float2 prevNdc = prevClip.xy / max(abs(prevClip.w), 1e-5);
        o.motion = (currNdc - prevNdc - uFxViewport.yz) * 0.5;
    }
    return o;
}

WaterVsOut vs_water_jets(uint vertexId : SV_VertexID, uint instId : SV_InstanceID) {
    return water_billboard_vertex(vertexId, gWater[instId], true);
}

// All jet/droplet PSOs have depth writes and stencil disabled. Rejected
// fragments can skip the water shading without committing depth before discard.
[earlydepthstencil]
MrtOut ps_water_jets(WaterVsOut i) {
    const bool mist_screen = i.style > 3.5;
    const bool core = !mist_screen && i.style > 2.5;
    const bool film = !mist_screen && !core && i.style > 1.5;
    float a = 0.0;
    if (mist_screen) {
        // Dedicated waterscreen atomized mist state: overlapping Gaussian spray sheets + curl feathering
        float2 mp = float2(i.uv.x, i.uv.y * 2.0 - 1.0);
        float mr2 = dot(mp, mp);
        float feather = exp(-2.35 * mr2) * pow(saturate(1.0 - mr2), 1.35);
        float turb = 0.80 + 0.20 * sin(i.worldPos.x * 2.7 + uCamPosTime.w * 1.35 + i.worldPos.z * 1.9) *
                     cos(i.worldPos.y * 2.3 - uCamPosTime.w * 1.05);
        a = feather * turb * i.alpha;
    } else if (core) {
        // Match the projected overlap without darkening seams on continuous streams.
        float chord = saturate(1.0 - i.uv.x * i.uv.x);
        a = chord * (0.68 + 0.32 * chord) * i.alpha;
        if (uFxViewport.w < 0.5 || uFxViewport.w > 1.5) {
            float edge = min(i.uv.y, 1.0 - i.uv.y) * i.shadeParams.w;
            a *= smoothstep(0.0, 1.0, edge);
        }
    } else if (i.style > 0.5) {
        // Round droplet / film bead
        float2 drop = float2(i.uv.x, i.uv.y * 2.0 - 1.0);
        a = (1.0 - smoothstep(0.12, 1.0, dot(drop, drop))) * i.alpha;
    } else {
        // The billboard already follows the velocity. Round both ends in its own frame.
        float2 drop = float2(i.uv.x, i.uv.y * 2.0 - 1.0);
        float bead = saturate(1.0 - dot(drop, drop));
        a = bead * (0.76 + 0.24 * bead) * i.alpha;
    }
    if (a <= (core ? 0.006 : 0.010)) discard;
    // Cylindrical normal lighting + Henyey-Greenstein Mie forward scatter (basis & phase precomputed per-vertex).
    float xCyl = clamp(i.uv.x, -0.98, 0.98);
    float zCyl = sqrt(max(0.04, 1.0 - xCyl * xCyl));
    float nDotL = xCyl * i.shadeParams.x + zCyl * i.shadeParams.y;
    float mieBoost = i.shadeParams.z;
    float rimInv = 1.0 - zCyl;
    float cylShade = 0.72 + 0.28 * saturate(nDotL * 0.5 + 0.5) + 0.22 * (rimInv * rimInv);
    float3 litColor = i.color * (cylShade + mieBoost * 0.42);
    float rmode = uFxViewport.w;
    [branch] if (rmode > 0.5) {
        [branch] if (rmode < 1.5) {
            // Three.js point sprites use a soft footprint on a moving particle. Here each mark
            // follows the native pressure, gravity, flight history and real fixture lighting.
            float day = saturate(uSkyUpperDay.w);
            float2 q = float2(i.uv.x, i.uv.y * 2.0 - 1.0);
            float radial = dot(q, q);
            float pearl = exp2(-5.8 * radial);
            float peak = max(i.color.r, max(i.color.g, i.color.b));
            float3 lamp = i.color / (0.38 + peak);
            float3 sky = lerp(float3(0.197, 0.221, 0.318), float3(0.795, 0.779, 0.740), day);
            float sunSide = saturate(0.5 + 0.5 * nDotL);
            sky += lerp(float3(0.11,0.12,0.17), float3(0.67,0.51,0.34), day) * sunSide * pearl;
            float3 light = uMiscFlags.y < 0.5 ? sky * (1.0 - 0.47 * saturate(peak)) : 0.0;
            litColor = light * (0.68 + 0.44 * pearl) + lamp * (1.04 + 0.76 * pearl);
            if (mist_screen) {
                a *= 0.66;
            } else if (core) {
                // A faint body connects the droplets; overlapping motion never draws two hard edges.
                float across = saturate(1.0 - q.x * q.x);
                a = i.alpha * across * across * (i.shadeParams.w > 0.0 ? 0.36 * i.shadeParams.w : 0.21);
            } else {
                float softDisc = saturate(1.0 - radial);
                a = i.alpha * softDisc * softDisc * (0.72 + 0.28 * pearl);
            }
        } else {
            // The narrow lit side separates water from the lake, leaving the actual device hue in the stream.
            float peak = max(litColor.r, max(litColor.g, litColor.b));
            float3 lamp = litColor / (1.0 + 0.45 * peak);
            float day = saturate(uSkyUpperDay.w);
            float across = abs(i.uv.x);
            float rim = smoothstep(0.37, 0.63, across) * (1.0 - smoothstep(0.79, 0.97, across));
            float litSide = saturate(0.50 + 0.60 * i.uv.x * i.shadeParams.x);
            float glint = rim * (0.28 + 0.72 * litSide);
            float backscatter = saturate(0.5 - 0.5 * i.shadeParams.y);
            float3 sky = lerp(float3(0.045, 0.092, 0.158), float3(0.24, 0.35, 0.49), day);
            float3 water = sky * ((core ? 0.36 : 0.23) + 0.27 * zCyl + (0.72 + 0.48 * backscatter) * glint);
            water += uKeyRadTwilight.rgb * (day * (0.14 * glint + 0.05 * mieBoost));
            float3 baseCel = lamp * (0.88 + 0.37 * zCyl + 0.60 * glint);
            // The sky contribution accumulates on each overlapping additive sprite.
            // Keep the painted sky translucent without attenuating the actual lamps.
            if (uMiscFlags.y < 0.5) baseCel += water * (mist_screen || film ? 1.0 : (core ? 0.46 : 0.32));
            // Keep the painted highlight attached to the lit side, even as the stream moves.
            if (core) baseCel *= 1.0 + 0.26 * glint;
            litColor = baseCel;
        }
    } else {
        // Use the stream normal instead of world-space cells. The highlight inherits the
        // incident light, including its hue and exact zero under a dark lamp-only rig.
        if (!mist_screen && !film) {
            float ridge = saturate(1.0 - 3.4 * abs(xCyl - 0.44 * i.shadeParams.x));
            float peak = max(litColor.r, max(litColor.g, litColor.b));
            float sky = core ? lerp(3.10, 5.80, saturate(uSkyLowerNight.w)) : 2.60;
            float scatter = ((core ? 0.55 : 0.0) + (uMiscFlags.y > 0.5 ? 0.0 : sky)) / (1.0 + 22.0 * peak);
            litColor *= (1.0 + scatter) * (1.0 + (core ? 0.42 : 0.18) * ridge * ridge);
        }
        float peakL = max(litColor.r, max(litColor.g, litColor.b));
        float softKnee = peakL / (1.0 + 0.28 * peakL);
        litColor *= softKnee / max(peakL, 1e-4);
    }
    const bool mirrorPass = uClipReflParams.x > 0.5;
    [branch] if ((mist_screen || (film && !mirrorPass && a > 0.65)) && waterscreen_projector_slots(mirrorPass) != 0u) {
        float3 projRad = eval_video_projector_radiance(i.worldPos, 0u, mirrorPass);
        // Backlit/forward-scattered waterscreen mist: dark ambient mist lets cinema projection pop crisply without clipping
        litColor = litColor * 0.08 + projRad * 0.45;
    }
    float3 premulRgb = litColor * a * (mist_screen || film || core || (rmode > 0.5 && rmode < 1.5) ? 1.0 : a);
    if (max(premulRgb.r, max(premulRgb.g, premulRgb.b)) <= 1e-5) discard;
    MrtOut o;
    o.color = float4(premulRgb, a);
    o.motion = i.motion;
    // Calibrated XeSS reactive mask paired with real velocity vectors eliminates water ghosting and blur!
    o.reactive = saturate(mist_screen ? 0.65 : (0.45 + a * 0.55));
    return o;
}

struct ContactVertex {
    float4 positionAlpha;
    float4 color;
};

struct ContactLanding {
    ContactVertex vertices[12];
};

// This pass binds its landing vertices to the same root SRV as water droplets.
StructuredBuffer<ContactLanding> gContact : register(t2);

struct ContactOut {
    float4 position : SV_Position;
    float2 uv : TEXCOORD0;
    float4 colorAlpha : TEXCOORD1;
    nointerpolation bool foam : TEXCOORD2;
};

ContactOut vs_water_contact(uint vertexID : SV_VertexID, uint instanceID : SV_InstanceID) {
    static const float2 corners[4] = {float2(-1, -1), float2(1, -1), float2(-1, 1), float2(1, 1)};
    static const uint indices[6] = {0, 1, 2, 2, 1, 3};
    uint piece = vertexID / 6;
    uint corner = indices[vertexID % 6];
    ContactVertex v = gContact[instanceID].vertices[piece * 4 + corner];
    ContactOut o;
    o.position = mul(uViewProj, float4(v.positionAlpha.xyz, 1.0));
    o.uv = corners[corner];
    o.colorAlpha = float4(v.color.rgb, v.positionAlpha.w);
    o.foam = piece == 0;
    return o;
}

MrtOut ps_water_contact(ContactOut i) {
    float rmode = uFxViewport.w;
    float rLen = length(i.uv);
    float2 pattern = (i.uv + 1.0) * float2(8.0, 6.0);
    float grain = frac(sin(dot(floor(pattern), float2(127.1, 311.7))) * 43758.5453);
    float alpha = 0.0;
    float3 outCol = i.colorAlpha.rgb;
    if (rmode > 0.5 && rmode < 1.5) {
        // A landing stays attached to the simulated contact. Its attenuated arcs dissolve into the lake.
        float wave = 0.5 + 0.5 * cos(rLen * 15.0 - uCamPosTime.w * 3.0);
        float edge = 1.0 - smoothstep(0.16, 0.98, rLen);
        float fleck = exp2(-8.0 * rLen * rLen);
        alpha = i.colorAlpha.a * edge * (i.foam ? 0.32 * wave * wave + 0.18 * fleck : 0.31 * fleck);
        outCol = lerp(float3(0.405, 0.425, 0.505), outCol, 0.68);
    } else if (rmode >= 1.5) {
        // Mode 2: Lacy anime cel splash ring with crisp bright highlight
        float ang = atan2(i.uv.y, i.uv.x);
        float lace = 0.72 + 0.28 * sin(ang * 7.0 + uCamPosTime.w * 3.0);
        float ringMask = smoothstep(0.25, 0.55, exp(-rLen * rLen * 2.1) * lace);
        alpha = (i.foam ? ringMask : ringMask * (1.0 - abs(i.uv.x)) * 0.6) * i.colorAlpha.a;
        outCol = lerp(outCol, float3(0.96, 0.995, 1.0), 0.65);
    } else {
        float foam = exp(-dot(i.uv, i.uv) * 2.3) * (0.25 + 0.75 * grain);
        float spray = (1.0 - smoothstep(0.12, 0.45, length(frac(pattern) - 0.5))) * step(0.55, grain) *
            (1.0 - abs(i.uv.x)) * (1.0 - i.uv.y) * 0.5;
        alpha = (i.foam ? foam : spray) * i.colorAlpha.a;
    }
    if (alpha < 0.003) discard;
    MrtOut o;
    o.color = float4(outCol, alpha);
    o.motion = float2(0.0, 0.0);
    o.reactive = alpha;
    return o;
}
)HLSL" R"HLSL(
// ---------------- Pass 6: Mist, Flame and AirShooter Vapour ----------------
struct FxVsOut {
    float4 pos : SV_Position;
    float2 uv : TEXCOORD0;
    float3 color : TEXCOORD1;
    float alpha : TEXCOORD2;
    float kind : TEXCOORD3;
    nointerpolation float gas_seed : TEXCOORD4;
    float viewDepth : TEXCOORD5;
};

FxVsOut vs_fx(uint vertexId : SV_VertexID, uint instId : SV_InstanceID) {
    static const float2 kQuad[6] = {
        float2(-1.0, -1.0), float2( 1.0, -1.0), float2(-1.0,  1.0),
        float2(-1.0,  1.0), float2( 1.0, -1.0), float2( 1.0,  1.0)
    };
    GpuFxParticle p = gFx[instId];
    float2 q = kQuad[vertexId];
    float kind = p.colorKind.w;
    float3 wp = p.posSize.xyz;
    float sz = p.posSize.w;

    FxVsOut o = (FxVsOut)0;
    if (kind == 4.0) {
        // Authored AirShooter puffs are built in the active capture camera's view plane.
        float4 mv = mul(uView, float4(wp, 1.0));
        mv.xy += q * (sz * 0.5);
        o.pos = mul(uProj, mv);
        o.viewDepth = -mv.z;
    } else {
        // The Web point size uses the full canvas height, even in a smaller capture viewport.
        const float4 mv = mul(uView, float4(wp, 1.0));
        const float4 center = mul(uProj, mv);
        const float raw_size_px = sz * uFxViewport.x * abs(uProj[1][1]) * 0.5 / max(0.5, -mv.z);
        const float size_px = abs(kind - 5.0) < 0.5 ? clamp(raw_size_px * 0.92, 2.6, 36.0) : raw_size_px;
        o.pos = center;
        o.pos.xy += q * size_px * uScreenParams.zw * center.w;
        o.viewDepth = -mv.z;
        if (center.w <= 0.0 || any(abs(center.xy) > center.w * 1.15)) o.pos = float4(2.0, 2.0, 0.5, 1.0);
    }
    o.uv = q;
    o.color = p.colorKind.rgb;
    o.alpha = p.velAlpha.w;
    o.kind = kind;
    o.gas_seed = p.velAlpha.x;
    return o;
}

MrtOut ps_fx(FxVsOut i) {
    float r2 = dot(i.uv, i.uv);
    if (r2 >= 1.0 || i.alpha <= 0.001) discard;
    float g = (exp(-3.0 * r2) - 0.0498) / 0.9502;
    // 1-tap gOceanDepth soft particle intersection fade (0.45m) so mist/flame never hard-clips into pools or curbs!
    float softDepth = 1.0;
    if (abs(i.kind - 5.0) >= 0.5 && uImportedWaterStrength.z > 0.5 && uClipReflParams.x <= 0.5) {
        float2 suv = i.pos.xy * uScreenParams.zw;
        float sceneZ = ocean_view_depth(ocean_scene_depth(suv));
        softDepth = smoothstep(0.0, 0.45, max(0.0, sceneZ - i.viewDepth));
        if (softDepth <= 0.005) discard;
    }
    // 2-octave procedural curl mist modulation for soft mist/smoke puffs
    float t = uCamPosTime.w;
    float2 cu = i.uv * 2.4 + float2(i.gas_seed * 6.283, t * 0.35);
    float c1 = sin(cu.x * 2.1 + cos(cu.y * 1.9 - t * 0.8));
    float c2 = cos(cu.y * 3.7 - sin(cu.x * 3.3 + t * 1.1));
    float curlMist = 0.72 + 0.28 * (0.65 * c1 + 0.35 * c2);
    MrtOut o;
    o.motion = float2(0.0, 0.0);
    o.reactive = 0.85;
    float rmode = uFxViewport.w;
    if (abs(i.kind - 1.0) < 0.5) {
        // Additive flame heat gradient
        float3 heat = lerp(float3(1.0, 0.12, 0.015), float3(1.0, 0.82, 0.32), exp(-6.0 * r2));
        float a = i.alpha * g * softDepth * lerp(1.0, curlMist, 0.35);
        o.color = float4(heat * a * 2.0, a);
    } else if (abs(i.kind - 5.0) < 0.5) {
        // Pin-sharp incandescent HDR Drone LED core + tight optical Mie glow + subtle star glint
        float edgeMask = pow(saturate(1.0 - r2), 2.6);
        float core = exp(-48.0 * r2);
        float mie = exp(-9.5 * r2) * edgeMask;
        float diagA = (i.uv.x + i.uv.y) * 0.70710678;
        float diagB = (i.uv.x - i.uv.y) * 0.70710678;
        float glint = (exp(-72.0 * diagA * diagA - 14.0 * diagB * diagB)
                     + exp(-72.0 * diagB * diagB - 14.0 * diagA * diagA)) * 0.16 * edgeMask;
        float a = saturate(i.alpha * (core + mie * 0.36 + glint));
        float3 hdr = lerp(i.color, max(i.color, float3(1.0, 1.0, 1.0)), core * 0.72) * (core * 4.4 + mie * 0.42 + glint * 0.75);
        o.color = float4(hdr, a);
    } else if (rmode > 0.5 && rmode < 1.5) {
        float veil = g * (1.0 - smoothstep(0.48, 1.0, r2)) * lerp(0.70, 1.0, curlMist);
        o.color = float4(lerp(i.color, float3(0.578, 0.587, 0.653), 0.22), i.alpha * veil * softDepth * 0.64);
    } else if (rmode >= 1.5) {
        // Mode 2: Soft luminous anime mist puff with crisp cel falloff
        float celPuff = smoothstep(0.08, 0.52, g * curlMist);
        o.color = float4(lerp(i.color, float3(0.92, 0.98, 1.0), 0.25), i.alpha * celPuff * softDepth * 0.82);
    } else {
        o.color = float4(i.color, i.alpha * g * curlMist * softDepth);
    }
    return o;
}

// air_shooter_fx_shader.js: premultiplied radiance and independent veil alpha.
float4 gasFxColor(FxVsOut i) {
    const float angle = i.gas_seed * 6.2831853;
    const float c = cos(angle), s = sin(angle);
    const float2 q = float2(c * i.uv.x + s * i.uv.y, -s * i.uv.x + c * i.uv.y)
        * float2(0.88 + 0.24 * i.gas_seed, 1.12 - 0.24 * i.gas_seed);
    const float r = dot(q, q);
    if (r >= 1.0 || i.alpha <= 0.00001) discard;
    const float density = exp(-3.0 * r) * (1.0 - smoothstep(0.15, 1.0, r));
    const float a = i.alpha * density;
    const float3 vapor = max(saturate(i.color), float3(0.55, 0.58, 0.62)) * 1.15;
    return float4(vapor * a, a * 0.45);
}

MrtOut ps_fx_gas(FxVsOut i) {
    MrtOut o;
    o.color = gasFxColor(i);
    o.motion = 0.0;
    o.reactive = 0.85;
    return o;
}

// ---------------- #36 Transparent Perforated Video Wall, HDR Firework/Laser Segments & Volumetric Laser Fans ----------------
void ps_video_wall_depth(PbrVsOut i) {
    bool discarded = false;
    eval_transparent_video_wall(i.uv, 1.0, uWallParams.y, uWallChroma, discarded);
    if (discarded) discard;
}

MrtOut ps_video_wall(PbrVsOut i) {
    if ((uClipReflParams.x > 0.5) && (uWallParams.z < 0.5)) discard;
    bool discarded = false;
    float4 wallCol = eval_transparent_video_wall(i.uv, uWallParams.x, uWallParams.y, uWallChroma, discarded);
    if (discarded) discard;
    return outputPbr(i, wallCol.rgb, 0.45, wallCol.a);
}

WaterVsOut vs_visual_segment(uint vertexId : SV_VertexID, uint instId : SV_InstanceID) {
    static const float2 kSegCorners[6] = {
        float2(-1.0, 0.0), float2( 1.0, 0.0), float2(-1.0, 1.0),
        float2(-1.0, 1.0), float2( 1.0, 0.0), float2( 1.0, 1.0)
    };
    GpuWaterBillboard seg = gWater[instId];
    if ((uClipReflParams.x > 0.5) && (seg.colorStyle.w < 0.5)) {
        WaterVsOut skip = (WaterVsOut)0;
        skip.pos = float4(2.0, 2.0, 2.0, 1.0);
        return skip;
    }
    float2 q = kSegCorners[vertexId];
    float3 p1 = seg.headSize.xyz;
    float3 p0 = seg.tailAlpha.xyz;
    float width = max(seg.headSize.w, 0.005);
    float4 hv = mul(uView, float4(p1, 1.0));
    float4 tv = mul(uView, float4(p0, 1.0));
    float2 deltaXy = hv.xy - tv.xy;
    float segLen = length(deltaXy);
    float2 along = segLen > 1e-5 ? (deltaXy / segLen) : float2(0.0, 1.0);
    float2 across = float2(-along.y, along.x);
    float minDepth = max(0.2, min(-hv.z, -tv.z));
    float effW = max(width, uClipReflParams.w * (seg.velocityAndCrown.y > 0.01 ? 2.6 : 2.2) * minDepth);
    float coverage = width / max(1e-6, effW);

    float4 pv = lerp(tv, hv, q.y);
    float wTaper = (seg.velocityAndCrown.y > 0.01 && seg.velocityAndCrown.x > 0.5) ? lerp(0.15, 1.0, saturate(q.y)) : 1.0;
    pv.xy += along * ((q.y - 0.5) * effW * (seg.velocityAndCrown.x > 0.5 ? 0.35 : 1.0)) + across * (q.x * effW * 0.5 * wTaper);

    WaterVsOut o = (WaterVsOut)0;
    o.pos = mul(uProj, pv);
    o.uv = q;
    float3 segRgb = seg.velocityAndCrown.w > 0.5
        ? lerp(seg.colorStyle.rgb, seg.velocityAndCrown.rgb, saturate(q.y))
        : seg.colorStyle.rgb;
    o.color = segRgb * coverage;
    o.alpha = seg.tailAlpha.w;
    o.style = seg.colorStyle.w;
    o.motion = seg.velocityAndCrown.xy;
    o.worldPos = lerp(p0, p1, q.y);
    return o;
}

MrtOut ps_visual_segment(WaterVsOut i) {
    if (i.alpha <= 0.001) discard;
    MrtOut o;
    o.motion = float2(0.0, 0.0);
    o.reactive = 1.0;
    if (i.motion.y < -0.5) {
        // AA Flow-Ribbon Guide Shader (Boat Oarsmen rails & TopView curves): crisp edge AA + animated direction chevrons & phase ticks!
        float edgeDist = abs(i.uv.x);
        float fw = max(fwidth(edgeDist), 0.04);
        float ribbonAlpha = 1.0 - smoothstep(0.84 - fw, 0.98, edgeDist);
        if (ribbonAlpha <= 0.01) discard;
        float flowPos = i.uv.y * max(i.motion.x, 1.0) - uCamPosTime.w * 1.65;
        float fPhase = frac(flowPos);
        // Animated forward-pointing chevron > > > along the ribbon
        float chevDist = abs(fPhase - 0.5 + edgeDist * 0.34);
        float chevron = (1.0 - smoothstep(0.06, 0.14, chevDist)) * (1.0 - smoothstep(0.65, 0.85, edgeDist));
        float borderRim = smoothstep(0.66, 0.86, edgeDist);
        float3 col = lerp(i.color * 0.85, float3(1.18, 1.14, 0.96), chevron * 0.72);
        col = lerp(col, i.color * 0.25, borderRim * 0.55);
        float a = saturate(ribbonAlpha * i.alpha);
        o.color = float4(col * a, a);
    } else if (i.motion.y > 0.01) {
        // Multi-stage Firework streak & sleek fine tapered drone comet tail (zero brick edges or bullet spikes)
        float edgeMask = smoothstep(1.0, 0.72, abs(i.uv.x));
        float across = exp(-8.5 * i.uv.x * i.uv.x) * edgeMask;
        float alongTaper = i.motion.x > 0.5
            ? (pow(saturate(i.uv.y), 2.3) * smoothstep(0.0, 0.14, i.uv.y) * smoothstep(1.0, 0.92, i.uv.y))
            : (smoothstep(0.0, 0.08, i.uv.y) * smoothstep(1.0, 0.92, i.uv.y));
        float2 headOff = float2(i.uv.x, (i.uv.y - 1.0) * 1.55);
        float headBloom = i.motion.y * (exp(-7.5 * dot(headOff, headOff)) + 1.5 * exp(-22.0 * dot(headOff, headOff))) * edgeMask;
        float glow = across * alongTaper * 0.92 + headBloom;
        if (glow <= 0.006) discard;
        float3 col = i.color * glow * i.alpha;
        col += float3(1.0, 0.96, 0.88) * (headBloom * 0.28 * i.alpha);
        o.color = float4(col, saturate(glow * i.alpha));
    } else {
        // Crisp Laser scan line & silky drone trail with smooth tapered end-caps (zero quad cutoff)
        float2 p = float2(i.uv.x, (i.uv.y - 0.5) * 2.0);
        float endFade = smoothstep(1.0, 0.72, abs(p.y));
        float d2 = p.x * p.x;
        float glow = (exp(-4.5 * d2) + 1.5 * exp(-18.0 * d2)) * endFade;
        if (glow <= 0.01) discard;
        o.color = float4(i.color * (glow * i.alpha), saturate(glow * i.alpha));
    }
    return o;
}

)HLSL";

const char kScenePart4Hlsl[] = R"HLSL(
WaterVsOut vs_laser_fan(uint vertexId : SV_VertexID, uint instId : SV_InstanceID) {
    GpuWaterBillboard fan = gWater[instId * 2u];
    GpuWaterBillboard fan2 = gWater[instId * 2u + 1u];
    if ((uClipReflParams.x > 0.5) && (fan.colorStyle.w < 0.5)) {
        WaterVsOut skip = (WaterVsOut)0;
        skip.pos = float4(2.0, 2.0, 2.0, 1.0);
        return skip;
    }
    float3 c0 = fan.colorStyle.rgb;
    float3 c1 = fan2.headSize.w > 0.5 ? fan2.headSize.rgb : c0;
    float3 worldPos = fan.velocityAndCrown.xyz;
    float2 uv = float2(0.0, 0.5);
    float3 vcol = 0.5 * (c0 + c1);
    if (vertexId == 1u) {
        worldPos = fan.tailAlpha.xyz;
        uv = float2(1.0, 0.0);
        vcol = c0;
    } else if (vertexId == 2u) {
        worldPos = fan.headSize.xyz;
        uv = float2(1.0, 1.0);
        vcol = c1;
    }
    WaterVsOut o = (WaterVsOut)0;
    o.pos = mul(uViewProj, float4(worldPos, 1.0));
    o.uv = uv;
    o.color = vcol * fan.headSize.w; // rgb * beam_haze
    o.alpha = fan.tailAlpha.w;
    o.style = fan.colorStyle.w;
    o.motion = float2(0.0, 0.0);
    o.worldPos = worldPos;
    return o;
}

MrtOut ps_laser_fan(WaterVsOut i) {
    float u = saturate(i.uv.x);
    float s = (u > 0.01) ? ((i.uv.y - 0.5) / u + 0.5) : 0.5;
    float edgeDist = abs(s - 0.5) * 2.0; // 0 at center, 1 at p0/p1 beam edges
    float body = (0.14 + 0.86 * pow(edgeDist, 2.8)) * (1.0 - smoothstep(0.94, 1.04, edgeDist));
    float rays = 0.65 + 0.35 * pow(abs(sin(s * 18.849556)), 4.0);
    float axial = exp(-1.15 * u) * smoothstep(0.0, 0.025, u);
    float3 V = normalize(i.worldPos - uCamPosTime.xyz);
    float mie = 0.60 + 0.50 * pow(saturate(dot(V, normalize(float3(V.x, 0.0, V.z) + 1e-4))), 2.0);
    float glow = body * rays * axial * mie * i.alpha * 0.42;
    if (glow <= 0.002) discard;
    MrtOut o;
    o.color = float4(i.color * glow, saturate(glow));
    o.motion = float2(0.0, 0.0);
    o.reactive = 0.9;
    return o;
}

struct ProjectorBeamVsOut {
    float4 pos : SV_POSITION;
    float3 worldPos : TEXCOORD0;
    nointerpolation float3 normal : TEXCOORD1;
    nointerpolation float2 coneTangent : TEXCOORD2;
    nointerpolation float2 distanceRange : TEXCOORD3;
    nointerpolation float2 hazeAndSlot : TEXCOORD4;
    nointerpolation float3 planeBottom : TEXCOORD5;
    nointerpolation float3 planeRight : TEXCOORD6;
    nointerpolation float3 planeTop : TEXCOORD7;
    nointerpolation float3 planeLeft : TEXCOORD8;
};

ProjectorBeamVsOut vs_projector_beam(uint vertexId : SV_VertexID, uint instId : SV_InstanceID) {
    // Closed bounding frustum pyramid (5 faces = 6 triangles = 18 verts) for smooth raymarched volumetric shafts.
    uint slot = instId;
    GpuWaterBillboard pb = gWater[slot];
    if ((uClipReflParams.x > 0.5) && (pb.colorStyle.w < 0.5)) {
        ProjectorBeamVsOut skip = (ProjectorBeamVsOut)0;
        skip.pos = float4(2.0, 2.0, 2.0, 1.0);
        return skip;
    }
    float3 apex = uProjectors[slot].opticsD.xyz;
    float3 fwd = pb.headSize.xyz;
    float3 right = pb.tailAlpha.xyz;
    float3 up = pb.colorStyle.xyz;
    float farDist = max(1.5, pb.headSize.w);
    float tanX = pb.tailAlpha.w * (1.02 + 2.0 * abs(pb.velocityAndCrown.z));
    float tanY = pb.velocityAndCrown.y * (1.02 + 2.0 * abs(pb.velocityAndCrown.w));
    float hw = farDist * tanX;
    float hh = farDist * tanY;
    float3 farC = apex + fwd * farDist;
    float3 c0 = farC - right * hw - up * hh;
    float3 c1 = farC + right * hw - up * hh;
    float3 c2 = farC - right * hw + up * hh;
    float3 c3 = farC + right * hw + up * hh;

    // These ray-intersection planes are uniform across a projector instance.
    float3 bottom = normalize(-up - fwd * tanY);
    float3 rightPlane = normalize(right - fwd * tanX);
    float3 top = normalize(up - fwd * tanY);
    float3 left = normalize(-right - fwd * tanX);
    uint tri = vertexId / 3u;
    uint corner = vertexId % 3u;
    float3 wp = apex;
    float3 outN = fwd;
    if (tri == 0u) { wp = (corner == 0u ? apex : (corner == 1u ? c0 : c1)); outN = bottom; }
    else if (tri == 1u) { wp = (corner == 0u ? apex : (corner == 1u ? c1 : c3)); outN = rightPlane; }
    else if (tri == 2u) { wp = (corner == 0u ? apex : (corner == 1u ? c3 : c2)); outN = top; }
    else if (tri == 3u) { wp = (corner == 0u ? apex : (corner == 1u ? c2 : c0)); outN = left; }
    else if (tri == 4u) { wp = (corner == 0u ? c0 : (corner == 1u ? c2 : c1)); outN = fwd; }
    else { wp = (corner == 0u ? c1 : (corner == 1u ? c2 : c3)); outN = fwd; }

    ProjectorBeamVsOut o = (ProjectorBeamVsOut)0;
    o.pos = mul(uViewProj, float4(wp, 1.0));
    o.worldPos = wp;
    o.normal = outN;
    o.coneTangent = float2(tanX, tanY);
    o.distanceRange = float2(farDist, pb.velocityAndCrown.x);
    o.hazeAndSlot = float2(uProjectors[slot].opticsD.w, float(slot));
    o.planeBottom = bottom;
    o.planeRight = rightPlane;
    o.planeTop = top;
    o.planeLeft = left;
    return o;
}

// Both beam PSOs test depth, disable stencil and use a zero depth-write mask.
// Run the unchanged depth test before evaluating a fully occluded light shaft.
[earlydepthstencil]
MrtOut ps_projector_beam(ProjectorBeamVsOut i) {
    float3 rayVec = i.worldPos - uCamPosTime.xyz;
    float tExit = length(rayVec);
    float3 rayDir = rayVec / max(tExit, 1e-4);
    if (dot(rayDir, i.normal) <= 0.0001) discard; // Only shade back faces of the convex frustum volume

    uint slot = uint(i.hazeAndSlot.y + 0.5);
    GpuWaterBillboard pb = gWater[slot];
    float3 apex = uProjectors[slot].opticsD.xyz;
    float3 fwd = pb.headSize.xyz;
    float3 right = pb.tailAlpha.xyz;
    float3 up = pb.colorStyle.xyz;
    float tanX = i.coneTangent.x;
    float tanY = i.coneTangent.y;
    float nearDist = max(0.35, i.distanceRange.y);
    float farDist = max(nearDist + 1.0, i.distanceRange.x);

    float3 ro = uCamPosTime.xyz - apex;
    float tEnter = 0.0;
    float tMax = tExit;
    float3 planes[5] = {
        i.planeBottom,
        i.planeRight,
        i.planeTop,
        i.planeLeft,
        -fwd
    };
    float offsets[5] = { 0.0, 0.0, 0.0, 0.0, -nearDist };
    [unroll] for (uint k = 0u; k < 5u; ++k) {
        float denom = dot(rayDir, planes[k]);
        float num = -(dot(ro, planes[k]) - offsets[k]);
        if (abs(denom) > 1e-5) {
            float th = num / denom;
            if (denom < 0.0) tEnter = max(tEnter, th);
            else tMax = min(tMax, th);
        } else if (dot(ro, planes[k]) > offsets[k]) {
            discard;
        }
    }
    if (tMax <= tEnter + 0.02) discard;

    float span = min(tMax - tEnter, farDist * 1.05);
    float3 accum = float3(0.0, 0.0, 0.0);
    float cosTheta = dot(rayDir, fwd);
    float g = 0.42;
    float phase = 0.45 + 0.65 * ((1.0 - g * g) / pow(max(0.20, 1.0 + g * g - 2.0 * g * cosTheta), 1.5));
    // Deterministic 2-point Gauss-Legendre integral + smooth radial edge falloff (airy volumetric haze shafts, ZERO opaque sheet!)
    static const float kBeamU[2] = { 0.28, 0.72 };
    [unroll] for (uint s = 0u; s < 2u; ++s) {
        float3 p = uCamPosTime.xyz + rayDir * (tEnter + span * kBeamU[s]);
        float zAlong = dot(p - apex, fwd);
        float rx = abs(dot(p - apex, right)) / max(0.1, zAlong * tanX);
        float ry = abs(dot(p - apex, up)) / max(0.1, zAlong * tanY);
        float radialFade = exp(-2.4 * (rx * rx + ry * ry)) * smoothstep(1.02, 0.45, max(rx, ry));
        float distFade = exp(-1.35 * saturate(zAlong / farDist)) * smoothstep(nearDist, nearDist + 2.2, zAlong);
        accum += eval_projector_beam_radiance(slot, p) * (distFade * radialFade);
    }
    float thicknessFade = pow(saturate(span / max(2.0, farDist * 0.45)), 1.45);
    float3 rawRgb = accum * (phase * thicknessFade * (span * 0.5) * i.hazeAndSlot.x * 0.00044);
    float peakIn = max(rawRgb.r, max(rawRgb.g, rawRgb.b));
    float3 outRgb = rawRgb / (1.0 + 3.2 * peakIn);
    float peak = max(outRgb.r, max(outRgb.g, outRgb.b));
    if (peak <= 1e-5) discard;
    MrtOut o;
    o.color = float4(outRgb, saturate(peak * 0.65));
    o.motion = float2(0.0, 0.0);
    o.reactive = 0.75;
    return o;
}

MrtOut ps_drone_mesh(PbrVsOut i, bool frontFacing : SV_IsFrontFace) {
    float3 N = normalize(i.worldNormal);
    if (!frontFacing) N = -N;
    float3 V = normalize(uCamPosTime.xyz - i.worldPos);
    if (i.uv.x >= 1.5) {
        // Underbody RGBW LED diffuser dome
        float ndv = saturate(abs(dot(N, V)));
        float3 ledBase = i.emissive.rgb * max(i.emissive.a, 1.0);
        float3 core = lerp(ledBase, max(ledBase, float3(1.0, 1.0, 1.0) * max(i.emissive.a, 1.0)), pow(ndv, 2.2) * 0.48);
        return outputPbr(i, core * (0.95 + 1.35 * ndv), 0.95, 1.0);
    }
    if (i.uv.y >= 1.5) {
        // Spinning quadcopter translucent rotor disc (radial blurred blades)
        float radEdge = saturate(i.uv.y - 2.0);
        float angle = i.uv.x + uCamPosTime.w * 28.0;
        float blades = 0.35 + 0.65 * pow(abs(cos(angle * 2.0)), 4.0);
        float disc = smoothstep(1.0, 0.65, radEdge) * blades;
        if (disc < 0.22) discard;
        float3 rotorCol = i.color * (0.28 + 0.45 * saturate(N.y * 0.5 + 0.5)) + i.emissive.rgb * (0.12 * i.emissive.a);
        return outputPbr(i, rotorCol, 0.45, 1.0);
    }
    // Carbon fiber hull & anodized motor bells
    float3 albedo = i.color;
    float2 dfgV = sampleDfg(max(0.08, i.matMR.y), saturate(dot(N, V)));
    float3 L = normalize(uKeyDirShadow.xyz);
    float3 direct = sourcePbr(N, V, L, albedo, i.matMR.y, i.matMR.x, dfgV) * uKeyRadTwilight.rgb * uSceneFogColor.w;
    float3 lamps = evalFixtureLamps(i.worldPos, N, V, albedo, i.matMR.y, i.matMR.x, dfgV);
    float rim = pow(1.0 - saturate(dot(N, V)), 2.5);
    float3 skyAmb = lerp(uSkyLowerNight.rgb, uSkyUpperDay.rgb, N.y * 0.5 + 0.5) * albedo * 0.42;
    float3 glowFill = i.emissive.rgb * (0.06 * i.emissive.a * (0.4 + 0.6 * rim));
    float3 col = direct + lamps + skyAmb + glowFill + float3(0.08, 0.11, 0.16) * rim;
    if (i.tintFlags.a > 0.5) {
        col += float3(1.0, 0.72, 0.18) * (0.35 + 0.85 * rim);
    }
    return outputPbr(i, col, 0.2, 1.0);
}

WaterVsOut vs_laser_aperture(uint vertexId : SV_VertexID, uint instId : SV_InstanceID) {
    static const float2 kQuad[6] = {
        float2(-1.0, -1.0), float2( 1.0, -1.0), float2(-1.0,  1.0),
        float2(-1.0,  1.0), float2( 1.0, -1.0), float2( 1.0,  1.0)
    };
    GpuWaterBillboard ap = gWater[instId];
    if ((uClipReflParams.x > 0.5) && (ap.colorStyle.w < 0.5)) {
        WaterVsOut skip = (WaterVsOut)0;
        skip.pos = float4(2.0, 2.0, 2.0, 1.0);
        return skip;
    }
    float2 q = kQuad[vertexId];
    float4 mv = mul(uView, float4(ap.headSize.xyz, 1.0));
    float sz = max(0.08, ap.headSize.w);
    mv.xy += q * sz;
    WaterVsOut o = (WaterVsOut)0;
    o.pos = mul(uProj, mv);
    o.uv = q;
    o.color = ap.colorStyle.rgb;
    o.alpha = ap.tailAlpha.w;
    o.style = ap.colorStyle.w;
    o.motion = float2(0.0, 0.0);
    o.worldPos = ap.headSize.xyz;
    return o;
}

MrtOut ps_laser_aperture(WaterVsOut i) {
    float r2 = dot(i.uv, i.uv);
    if (r2 >= 1.0) discard;
    float core = exp(-14.0 * r2);
    float halo = exp(-3.5 * r2);
    float spikeX = exp(-36.0 * i.uv.y * i.uv.y - 4.0 * i.uv.x * i.uv.x);
    float spikeY = exp(-36.0 * i.uv.x * i.uv.x - 4.0 * i.uv.y * i.uv.y);
    float glow = (core * 2.2 + halo * 0.45 + (spikeX + spikeY) * 0.55) * i.alpha;
    if (glow <= 0.005) discard;
    MrtOut o;
    o.color = float4(lerp(i.color, float3(1.0, 1.0, 1.0), core * 0.65) * glow, saturate(glow));
    o.motion = float2(0.0, 0.0);
    o.reactive = 0.9;
    return o;
}

)HLSL";

constexpr const char* kPostHlsl = R"HLSL(
cbuffer PostCB : register(b0) {
    float4 uInputSize;     // xy=inW,inH, zw=1/inW,1/inH
    float4 uOutputSize;    // xy=outW,outH, zw=1/outW,1/outH
    float4 uParams0;       // x=exposure, y=bloomStrength, z=rcasSharpness, w=hdrScale(white/80)
    float4 uParams1;       // CoD:AW bloom mode/radius, bloom threshold, or HDR headroom
    float4 uCamPosMode;    // xyz=camPos, w=isHdr
    float4x4 uInvViewProj;
    float4 uLampInfo;      // volume: x=cone angle, y=response; tonemap: x=brush, y=sun rays, z=AO, w=render mode
    float4x4 uVolumeViewProj;
    float4 uRimLightDirAndFlags; // tonemap: snapshot UV scale and bias; volume: z=shadow enabled, w=day factor
    float4x4 uShadowViewProj;
};

struct GpuLamp {
    float4 posRadius;
    float4 dirFlags;
    float4 colorIntensity;
    float4 coneRange;
};

Texture2D<float4> gTex0 : register(t0);
Texture2D<float4> gTex1 : register(t1);
Texture2D<float4> gTex2 : register(t2);
Texture2D<float>  gDepth : register(t3);
StructuredBuffer<GpuLamp> gLamps : register(t4);
Texture2D<float4> gBloomMip2 : register(t5);
Texture2D<float4> gBloomMip3 : register(t6);
Texture2D<float4> gBloomMip4 : register(t7);
Texture2D<float4> gSceneBeforeUpscale : register(t8);
SamplerState gLinearClamp : register(s0);

struct FsOut {
    float4 pos : SV_Position;
    float2 uv : TEXCOORD0;
};

FsOut vs_post(uint id : SV_VertexID) {
    FsOut o;
    float2 uv = float2((id << 1) & 2, id & 2);
    o.pos = float4(uv * float2(2.0, -2.0) + float2(-1.0, 1.0), 0.0, 1.0);
    o.uv = uv;
    return o;
}

float luma3(float3 c) { return dot(c, float3(0.2126, 0.7152, 0.0722)); }

// LampAtmospherePass. The 16-sided back faces delimit integration only.
static const float kBeamRange = 20.0;
static const float kBeamSpread = 0.42;
static const uint kBeamSides = 16;
static const uint kProxyCorners[12] = {0, 1, 3, 1, 2, 3, 0, 3, 4, 2, 1, 5};

struct LampVolumeVertex {
    float4 position : SV_Position;
    float3 world : TEXCOORD0;
    nointerpolation float4 eyeOffsetRadius : TEXCOORD1;
    nointerpolation float3 axis : TEXCOORD2;
    nointerpolation float3 radiance : TEXCOORD3;
    nointerpolation float4 sideTanAngle : TEXCOORD4;
    nointerpolation float3 across : TEXCOORD5;
};

LampVolumeVertex vs_volumetric(uint vertex : SV_VertexID, uint instance : SV_InstanceID) {
    GpuLamp lamp = gLamps[instance];
    LampVolumeVertex o = (LampVolumeVertex)0;
    o.position = float4(2.0, 2.0, 2.0, 1.0);
    if (lamp.dirFlags.w < 0.5 || lamp.dirFlags.w > 1.5 ||
        dot(lamp.colorIntensity.rgb, lamp.colorIntensity.rgb) < 1e-8 ||
        dot(lamp.dirFlags.xyz, lamp.dirFlags.xyz) < 0.5) return o;

    o.eyeOffsetRadius = float4(uCamPosMode.xyz - lamp.posRadius.xyz, max(0.03, lamp.posRadius.w));
    o.axis = normalize(lamp.dirFlags.xyz);
    o.radiance = lamp.colorIntensity.rgb * lamp.colorIntensity.w * (0.00032 * uLampInfo.y);
    float3 helper = abs(o.axis.y) > 0.9 ? float3(1, 0, 0) : float3(0, 1, 0);
    float3 side = normalize(cross(helper, o.axis)), across = cross(side, o.axis);
    o.sideTanAngle = float4(side, tan(uLampInfo.x));
    o.across = across;
    uint corner = kProxyCorners[vertex % 12];
    float height = (corner == 0 || corner == 3 || corner == 4) ? kBeamRange : 0.0;
    float angle = (vertex / 12 + (corner == 2 || corner == 3 ? 1 : 0)) * (6.28318530718 / kBeamSides);
    float radius = (o.eyeOffsetRadius.w + height * o.sideTanAngle.w +
        smoothstep(0.6, 3.0, height) * max(0.0, height - 0.7) * kBeamSpread) / 0.980785;
    o.world = lamp.posRadius.xyz + o.axis * height;
    if (corner < 4) o.world += radius * (side * sin(angle) + across * cos(angle));
    o.position = mul(uVolumeViewProj, float4(o.world, 1.0));
    return o;
}

float lampShaft(float3 ray, float3 q, float3 axis, float radius, float tanAngle, float lo, float hi) {
    float b = dot(ray, axis), d = dot(ray, q), e = dot(axis, q);
    float denominator = max(1.0 - b * b, 0.0004);
    float3 delta = q + ray * clamp((b * e - d) / denominator, lo, hi);
    float y = dot(delta, axis);
    if (y <= 0.0) return 0.0;
    float w = max(0.03, radius + y * tanAngle + max(0.0, y - 0.7) * kBeamSpread * 0.5);
    float3 perpendicular = delta - axis * y;
    float across = exp(-2.0 * dot(perpendicular, perpendicular) / (w * w)) / (w * sqrt(max(denominator, 0.04)));
    float along = smoothstep(0.0, 0.25, y) * exp(-y * 0.11) * (1.0 - smoothstep(kBeamRange * 0.7, kBeamRange, y));
    float phase = (1.0 - 0.45 * 0.45) / pow(1.0 + 0.45 * 0.45 - 0.90 * dot(-ray, axis), 1.5);
    return across * along * phase;
}

float4 ps_volumetric(LampVolumeVertex i) : SV_Target {
    if (max(i.radiance.r, max(i.radiance.g, i.radiance.b)) < 0.00001) discard;
    float2 uv = i.position.xy * uOutputSize.zw;
    int2 depthPixel = min(int2(uv * uInputSize.xy), int2(uInputSize.xy) - 1);
    float depth = gDepth.Load(int3(depthPixel, 0));
    float2 ndc = float2(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0);
    float4 opaque = mul(uInvViewProj, float4(ndc, depth, 1.0));
    float3 eye = uCamPosMode.xyz;
    float3 ray = normalize(i.world - eye), q = i.eyeOffsetRadius.xyz;
    float3 side = i.sideTanAngle.xyz, across = i.across;
    float tanAngle = i.sideTanAngle.w;
    float sourceRadius = i.eyeOffsetRadius.w;
    float radius = sourceRadius + kBeamRange * tanAngle + (kBeamRange - 0.7) * kBeamSpread;
    float3 ro = float3(dot(q, side), dot(q, i.axis) - kBeamRange * 0.5, dot(q, across));
    float3 rd = float3(dot(ray, side), dot(ray, i.axis), dot(ray, across));
    rd = lerp(-1.0, 1.0, step(0.0, rd)) * max(abs(rd), 0.00001);
    float3 halfSize = float3(radius, kBeamRange * 0.5, radius);
    float3 a = (-halfSize - ro) / rd, b = (halfSize - ro) / rd;
    float3 entry = min(a, b), leave = max(a, b);
    float lo = max(0.0, max(entry.x, max(entry.y, entry.z)));
    float hi = min(length(opaque.xyz / opaque.w - eye), min(leave.x, min(leave.y, leave.z)));
    if (hi <= lo) discard;

    float along = dot(q, ray), perpendicular2 = max(0.0, dot(q, q) - along * along);
    float scale = sqrt(1.0 / 0.45 + perpendicular2);
    float angleLo = atan((lo + along) / scale), angleHi = atan((hi + along) / scale);
    if (angleHi <= angleLo + 1e-6) discard;
    float2 webPixel = float2(i.position.x, uOutputSize.y - i.position.y);
    float jitter = frac(sin(dot(webPixel, float2(12.9898, 78.233))) * 43758.5453);
    float integral = (angleHi - angleLo) / (0.45 * scale * 24.0);
    bool useShadow = uRimLightDirAndFlags.z > 0.5;
    uint sw = 0u, sh = 0u;
    if (useShadow) gBloomMip2.GetDimensions(sw, sh);
    sw /= 2u; // Volumetric fixture march uses the local (left) sun tile.
    useShadow = useShadow && sw >= 4u && sh >= 4u;
    float rmode = uLampInfo.w;
    float shadowVis = 1.0;
    float scatter = 0.0;
    [loop] for (uint sampleIndex = 0; sampleIndex < 24; ++sampleIndex) {
        float distance = scale * tan(lerp(angleLo, angleHi, (sampleIndex + jitter) / 24.0)) - along;
        float3 delta = q + ray * distance;
        float y = dot(delta, i.axis);
        // These are the exact zero-support boundaries of the existing tap weights.
        [branch] if (y <= 0.02) continue;
        float diffusion = smoothstep(0.6, 3.0, y);
        float narrow = max(0.03, sourceRadius + max(0.0, y) * tanAngle);
        float wide = narrow + diffusion * max(0.0, y - 0.7) * kBeamSpread;
        float r = length(delta - i.axis * y) / wide;
        [branch] if (r >= 1.0) continue;
        // 8-tap shadow march across the 24 steps (sampled every 3rd step against bound directional shadow map t5)
        if (useShadow && (sampleIndex % 3u) == 0u) {
            float3 wp = eye + ray * distance;
            float4 sc = mul(uShadowViewProj, float4(wp, 1.0));
            if (abs(sc.w) > 1e-5) {
                float3 sndc = sc.xyz / sc.w;
                float2 suv = float2(sndc.x * 0.5 + 0.5, 0.5 - sndc.y * 0.5);
                if (all(suv >= 0.0) && all(suv <= 1.0) && sndc.z > 0.0 && sndc.z < 1.0) {
                    int2 spx = clamp(int2(suv * float2(sw, sh)), int2(0, 0), int2(sw - 1u, sh - 1u));
                    float sd = gBloomMip2.Load(int3(spx, 0)).r;
                    shadowVis = (sndc.z - 0.0012 <= sd) ? 1.0 : 0.32;
                } else {
                    shadowVis = 1.0;
                }
            }
        }
        float core = 0.0;
        if (rmode > 0.5 && rmode < 1.5) {
            // Mode 1: Flat geometric crisp architectural light cones with subtle drafting scanlines!
            core = (1.0 - smoothstep(0.82, 0.98, r)) * (0.65 + 0.35 * step(0.55, frac(y * 2.2)));
            core *= (narrow / wide);
        } else {
            core = exp(-lerp(3.0, 1.8, diffusion) * r * r) * (1.0 - smoothstep(0.65, 1.0, r));
            core *= (narrow / wide) * (narrow / wide);
        }
        float ends = smoothstep(0.02, 0.16, y) * exp(-max(0.0, y) * 0.28);
        float distance2 = dot(delta, delta);
        float cosine = dot(delta * rsqrt(max(0.0001, distance2)), -ray);
        float phase = 0.8775 / pow(max(0.1, 1.1225 - 0.7 * cosine), 1.5);
        float3 wpH = eye + ray * distance;
        float turbidity = (rmode > 0.5 && rmode < 1.5) ? 1.0 : (0.86 + 0.14 * sin(wpH.x * 0.35 + wpH.z * 0.27));
        scatter += core * ends * phase * integral * shadowVis * turbidity;
    }
    scatter += (rmode > 0.5 && rmode < 1.5 ? 0.08 : 0.18) * lampShaft(ray, q, i.axis, sourceRadius, tanAngle, lo, hi);
    float3 radiance = i.radiance * scatter;
    if (rmode >= 1.5) {
        // Mode 2: Saturated luminous pastel anime shafts
        float peakV = max(radiance.r, max(radiance.g, radiance.b));
        radiance = lerp(float3(peakV, peakV, peakV), radiance, 1.24) * 1.15;
    }
    if (max(radiance.r, max(radiance.g, radiance.b)) < 0.00001) discard;
    return float4(radiance, 1.0);
}

float3 capLampVolume(float3 c) {
    // Soft-knee 0.65 rolloff (lifted from hard 0.22 ceiling) preserves luminous concert shafts without whiteout!
    float peak = max(c.r, max(c.g, c.b));
    float knee = 0.65 * peak / (peak + 0.65);
    return c * (knee / max(0.00001, peak));
}

struct LaserSurfVsOut {
    float4 pos : SV_Position;
    nointerpolation uint instId : TEXCOORD0;
};

LaserSurfVsOut vs_laser_surface(uint vertexId : SV_VertexID, uint instId : SV_InstanceID) {
    static const float2 kCorners[6] = {
        float2(0.0, 0.0), float2(1.0, 0.0), float2(0.0, 1.0),
        float2(0.0, 1.0), float2(1.0, 0.0), float2(1.0, 1.0)
    };
    GpuLamp l0 = gLamps[instId * 2u];
    float3 pts[3] = { l0.posRadius.xyz, l0.dirFlags.xyz, l0.coneRange.xyz };
    float2 mn = float2(1.0, 1.0);
    float2 mx = float2(-1.0, -1.0);
    bool anyFront = false;
    [unroll] for (uint k = 0; k < 3u; ++k) {
        float4 c = mul(uVolumeViewProj, float4(pts[k], 1.0));
        if (c.w > 0.05) {
            anyFront = true;
            float2 ndc = clamp(c.xy / c.w, float2(-1.2, -1.2), float2(1.2, 1.2));
            mn = min(mn, ndc);
            mx = max(mx, ndc);
        } else {
            mn = float2(-1.0, -1.0);
            mx = float2(1.0, 1.0);
            anyFront = true;
        }
    }
    LaserSurfVsOut o;
    o.instId = instId;
    if (!anyFront) {
        o.pos = float4(2.0, 2.0, 2.0, 1.0);
        return o;
    }
    mn = clamp(mn - float2(0.05, 0.05), float2(-1.0, -1.0), float2(1.0, 1.0));
    mx = clamp(mx + float2(0.05, 0.05), float2(-1.0, -1.0), float2(1.0, 1.0));
    float2 c = lerp(mn, mx, kCorners[vertexId]);
    o.pos = float4(c, 0.0, 1.0);
    return o;
}

float4 ps_laser_surface(LaserSurfVsOut i) : SV_Target {
    int2 px = int2(i.pos.xy);
    float depth = gDepth.Load(int3(px, 0));
    if (depth >= 0.99999) discard;
    float2 uv = i.pos.xy * uOutputSize.zw;
    float4 clip = float4(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0, depth, 1.0);
    float4 wpH = mul(uInvViewProj, clip);
    if (abs(wpH.w) < 1e-6) discard;
    float3 worldPos = wpH.xyz / wpH.w;

    GpuLamp l0 = gLamps[i.instId * 2u];
    GpuLamp l1 = gLamps[i.instId * 2u + 1u];
    float3 origin = l0.posRadius.xyz;
    float3 d0 = l0.dirFlags.xyz - origin;
    float3 d1 = l0.coneRange.xyz - origin;
    float len0 = length(d0);
    float len1 = length(d1);
    if (len0 < 1e-4 || len1 < 1e-4) discard;
    float3 planeN = normalize(cross(d0, d1));
    float3 rel = worldPos - origin;
    float distAlong = length(rel);
    if (distAlong < 0.25) discard;
    float beamWidth = max(l0.posRadius.w, distAlong * l0.coneRange.w);
    float planeDist = abs(dot(rel, planeN));
    if (planeDist > beamWidth * 2.5) discard;

    // Barycentric sector test inside spanned beam fan [d0, d1]
    float3 inPlane = rel - planeN * dot(rel, planeN);
    float d00 = dot(d0, d0), d01 = dot(d0, d1), d11 = dot(d1, d1);
    float r0 = dot(inPlane, d0), r1 = dot(inPlane, d1);
    float denom = max(1e-6, d00 * d11 - d01 * d01);
    float u0 = (d11 * r0 - d01 * r1) / denom;
    float u1 = (d00 * r1 - d01 * r0) / denom;
    if (u0 < -0.02 || u1 < -0.02 || (u0 + u1) < 0.01) discard;
    float sectorSum = max(1e-5, u0 + u1);
    if (sectorSum > 1.35) discard;
    float s = saturate(u1 / sectorSum);
    float3 surfCol = l1.posRadius.w > 0.5 ? lerp(l0.colorIntensity.rgb, l1.posRadius.rgb, s) : l0.colorIntensity.rgb;
    float core = exp(-4.2 * (planeDist / beamWidth) * (planeDist / beamWidth));
    float sectorEdge = smoothstep(-0.02, 0.04, min(u0, u1)) * (1.0 - smoothstep(1.05, 1.35, sectorSum));
    float glow = core * sectorEdge * l0.dirFlags.w;
    if (glow <= 0.005) discard;
    return float4(surfCol * (glow * 1.4), saturate(glow));
}
)HLSL"
R"HLSL(

// ---------------- Half-Res Karis-Weighted Soft-Knee Bloom Prefilter ----------------
float3 karisSample(float2 uv) {
    float3 c = gTex0.SampleLevel(gLinearClamp, uv, 0).rgb + capLampVolume(gTex1.SampleLevel(gLinearClamp, uv, 0).rgb);
    // Soft-knee firefly suppression at 6.0 (relaxed from hard 2.2 clamp so HDR glints/lasers bloom naturally!)
    float l = luma3(c);
    float knee = l / (1.0 + l / 6.0);
    return c * (knee / max(l, 1e-4));
}

float4 ps_bloom_prefilter(FsOut i) : SV_Target {
    float2 texel = uOutputSize.zw * 0.25;
    float3 c0 = karisSample(i.uv);
    float3 c1 = karisSample(i.uv + float2(-texel.x, -texel.y));
    float3 c2 = karisSample(i.uv + float2( texel.x, -texel.y));
    float3 c3 = karisSample(i.uv + float2(-texel.x,  texel.y));
    float3 c4 = karisSample(i.uv + float2( texel.x,  texel.y));
    float w0 = 1.0 / (1.0 + luma3(c0));
    float w1 = 1.0 / (1.0 + luma3(c1));
    float w2 = 1.0 / (1.0 + luma3(c2));
    float w3 = 1.0 / (1.0 + luma3(c3));
    float w4 = 1.0 / (1.0 + luma3(c4));
    float3 c = (c0 * (w0 * 2.0) + c1 * w1 + c2 * w2 + c3 * w3 + c4 * w4) / max(w0 * 2.0 + w1 + w2 + w3 + w4, 1e-5);
    float threshold = uParams1.x;
    float soft = max(uParams1.y, 0.08);
    float l = luma3(c);
    float contrib = smoothstep(threshold, threshold + soft, l);
    // A hard switch makes small moving highlights flicker. A quadratic
    // shoulder extracts excess radiance continuously for photographic bloom.
    if (uParams1.w > 0.5) {
        float width = 0.55 * threshold;
        float excess = clamp(l - threshold + width, 0.0, 2.0 * width);
        contrib = max(l - threshold, excess * excess / (4.0 * width)) / max(l, 1e-5);
    }
    return float4(c * contrib, log2(max(l, 0.00025)));
}

// ---------------- CoD:AW (Jimenez 2014) 13-Tap Downsample + 9-Tap 3x3 Tent Upsample ----------------
float3 karisBox4(float3 a, float3 b, float3 c, float3 d) {
    float3 avg = (a + b + c + d) * 0.25;
    return avg / (1.0 + luma3(avg));
}

float4 ps_bloom_blur(FsOut i) : SV_Target {
    float2 tx = uInputSize.zw;
    if (uParams1.z < -0.5) {
        // 13-tap CoD:AW Energy-Preserving Downsample (uParams1.z < -1.5 enables Karis firefly weighting on mip 0)
        float3 a = gTex0.SampleLevel(gLinearClamp, i.uv + float2(-2.0, -2.0) * tx, 0).rgb;
        float3 b = gTex0.SampleLevel(gLinearClamp, i.uv + float2( 0.0, -2.0) * tx, 0).rgb;
        float3 c = gTex0.SampleLevel(gLinearClamp, i.uv + float2( 2.0, -2.0) * tx, 0).rgb;
        float3 d = gTex0.SampleLevel(gLinearClamp, i.uv + float2(-2.0,  0.0) * tx, 0).rgb;
        float3 e = gTex0.SampleLevel(gLinearClamp, i.uv, 0).rgb;
        float3 f = gTex0.SampleLevel(gLinearClamp, i.uv + float2( 2.0,  0.0) * tx, 0).rgb;
        float3 g = gTex0.SampleLevel(gLinearClamp, i.uv + float2(-2.0,  2.0) * tx, 0).rgb;
        float3 h = gTex0.SampleLevel(gLinearClamp, i.uv + float2( 0.0,  2.0) * tx, 0).rgb;
        float3 ii = gTex0.SampleLevel(gLinearClamp, i.uv + float2( 2.0,  2.0) * tx, 0).rgb;
        float4 j = gTex0.SampleLevel(gLinearClamp, i.uv + float2(-1.0, -1.0) * tx, 0);
        float4 k = gTex0.SampleLevel(gLinearClamp, i.uv + float2( 1.0, -1.0) * tx, 0);
        float4 l = gTex0.SampleLevel(gLinearClamp, i.uv + float2(-1.0,  1.0) * tx, 0);
        float4 m = gTex0.SampleLevel(gLinearClamp, i.uv + float2( 1.0,  1.0) * tx, 0);
        // The unused FP16 alpha carries log scene luminance, filtered
        // independently of the highlight threshold and Karis weights.
        float meter = (j.a + k.a + l.a + m.a) * 0.25;
        if (uParams1.z < -1.5) {
            float3 g0 = karisBox4(j.rgb, k.rgb, l.rgb, m.rgb) * 0.5;
            float3 g1 = karisBox4(a, b, d, e) * 0.125;
            float3 g2 = karisBox4(b, c, e, f) * 0.125;
            float3 g3 = karisBox4(d, e, g, h) * 0.125;
            float3 g4 = karisBox4(e, f, h, ii) * 0.125;
            return float4(max(g0 + g1 + g2 + g3 + g4, 0.0), meter);
        }
        float3 down = e * 0.125
                    + (a + c + g + ii) * 0.03125
                    + (b + d + f + h) * 0.0625
                    + (j.rgb + k.rgb + l.rgb + m.rgb) * 0.125;
        return float4(max(down, 0.0), meter);
    }
    // 9-tap 3x3 Tent Upsample combining coarser mip (gTex0) with finer mip (gTex1)
    float radius = max(uParams1.x, 1.0);
    float2 r = tx * radius;
    float4 tent = gTex0.SampleLevel(gLinearClamp, i.uv + float2(-r.x, -r.y), 0) * (1.0 / 16.0)
                + gTex0.SampleLevel(gLinearClamp, i.uv + float2( 0.0, -r.y), 0) * (2.0 / 16.0)
                + gTex0.SampleLevel(gLinearClamp, i.uv + float2( r.x, -r.y), 0) * (1.0 / 16.0)
                + gTex0.SampleLevel(gLinearClamp, i.uv + float2(-r.x,  0.0), 0) * (2.0 / 16.0)
                + gTex0.SampleLevel(gLinearClamp, i.uv, 0)                        * (4.0 / 16.0)
                + gTex0.SampleLevel(gLinearClamp, i.uv + float2( r.x,  0.0), 0) * (2.0 / 16.0)
                + gTex0.SampleLevel(gLinearClamp, i.uv + float2(-r.x,  r.y), 0) * (1.0 / 16.0)
                + gTex0.SampleLevel(gLinearClamp, i.uv + float2( 0.0,  r.y), 0) * (2.0 / 16.0)
                + gTex0.SampleLevel(gLinearClamp, i.uv + float2( r.x,  r.y), 0) * (1.0 / 16.0);
    float4 fine = gTex1.SampleLevel(gLinearClamp, i.uv, 0);
    float3 glow = fine.rgb * uParams1.y + tent.rgb * max(uParams1.z, 0.0);
    return float4(max(glow, 0.0), lerp(tent.a, fine.a, 0.18));
}

float4 ps_bloom_composite(FsOut i) : SV_Target {
    if (uParams1.z > 0.5) {
        float4 wide = gTex0.SampleLevel(gLinearClamp, i.uv, 0);
        float3 glow = wide.rgb * max(uParams1.x, 0.01);
        if (uParams1.w < 0.5) return float4(glow, 1.0);
        // Reuse the finest level for the adapting field. Fade the high-pass
        // term across large exposure jumps to avoid halos against open sky.
        float4 nearField = gTex1.SampleLevel(gLinearClamp, i.uv, 0);
        float detail = nearField.a - wide.a;
        float micro = detail * (1.0 - smoothstep(0.75, 2.8, abs(detail)));
        float compensation = clamp((-2.9 - wide.a) * 0.11, -0.26, 0.35);
        float gain = exp2(compensation + 0.33 * micro);
        // A tighter highlight kernel overlays the broad diffusion lobe.
        return float4(glow + nearField.rgb * 0.65, gain);
    }
    float3 bloom = 0.8 * gTex0.SampleLevel(gLinearClamp, i.uv, 0).rgb +
                   0.7 * gTex1.SampleLevel(gLinearClamp, i.uv, 0).rgb +
                   0.6 * gBloomMip2.SampleLevel(gLinearClamp, i.uv, 0).rgb +
                   0.5 * gBloomMip3.SampleLevel(gLinearClamp, i.uv, 0).rgb +
                   0.4 * gBloomMip4.SampleLevel(gLinearClamp, i.uv, 0).rgb;
    return float4(3.0 * bloom, 1.0);
}

// ---------------- AMD FSR 1.0 EASU (MIT) - Native DX12 HLSL ----------------
float4 tapIn(int2 p, int2 sz) {
    int2 q = clamp(p, int2(0, 0), sz - int2(1, 1));
    if (uParams1.y > 0.5) q.y = sz.y - 1 - q.y;
    return gTex0.Load(int3(q, 0));
}
float2 fsrUv(float2 uv) { return uParams1.y > 0.5 ? float2(uv.x, 1.0 - uv.y) : uv; }
float fsrLuma(float4 c) { return c.g + 0.5 * (c.r + c.b); }

void easuEdge(inout float2 dir, inout float len, float w, float a, float b, float c, float d, float e) {
    float dx = d - b;
    float dy = e - a;
    float lx = saturate(abs(dx) / max(max(abs(d - c), abs(c - b)), 1.0 / 65536.0));
    float ly = saturate(abs(dy) / max(max(abs(e - c), abs(c - a)), 1.0 / 65536.0));
    dir += float2(dx, dy) * w;
    len += (lx * lx + ly * ly) * w;
}

void easuAccum(inout float4 col, inout float wt, float2 off, float2 dir, float2 len2, float lob, float clip, float4 c) {
    float2 v = float2(dot(off, dir), dot(off, float2(-dir.y, dir.x))) * len2;
    float d2 = min(dot(v, v), clip);
    float b = d2 * (2.0 / 5.0) - 1.0;
    float a = d2 * lob - 1.0;
    float w = (b * b * (25.0 / 16.0) - (25.0 / 16.0 - 1.0)) * a * a;
    col += c * w;
    wt += w;
}

float4 ps_fsr_easu(FsOut i) : SV_Target {
    int2 sz = max(int2(uInputSize.xy), int2(1, 1));
    float2 pp = fsrUv(i.uv) * float2(sz) - 0.5;
    float2 fp = floor(pp);
    float2 f = frac(pp);
    int2 p = int2(fp);

    float4 b = tapIn(p + int2(0, -1), sz), c = tapIn(p + int2(1, -1), sz);
    float4 e = tapIn(p + int2(-1, 0), sz), ff = tapIn(p, sz), g = tapIn(p + int2(1, 0), sz), h = tapIn(p + int2(2, 0), sz);
    float4 ii = tapIn(p + int2(-1, 1), sz), j = tapIn(p + int2(0, 1), sz), k = tapIn(p + int2(1, 1), sz), l = tapIn(p + int2(2, 1), sz);
    float4 n = tapIn(p + int2(0, 2), sz), o = tapIn(p + int2(1, 2), sz);

    float2 dir = float2(0.0, 0.0);
    float len = 0.0;
    easuEdge(dir, len, (1.0 - f.x) * (1.0 - f.y), fsrLuma(b), fsrLuma(e), fsrLuma(ff), fsrLuma(g), fsrLuma(j));
    easuEdge(dir, len, f.x * (1.0 - f.y), fsrLuma(c), fsrLuma(ff), fsrLuma(g), fsrLuma(h), fsrLuma(k));
    easuEdge(dir, len, (1.0 - f.x) * f.y, fsrLuma(ff), fsrLuma(ii), fsrLuma(j), fsrLuma(k), fsrLuma(n));
    easuEdge(dir, len, f.x * f.y, fsrLuma(g), fsrLuma(j), fsrLuma(k), fsrLuma(l), fsrLuma(o));

    float d2 = dot(dir, dir);
    dir = (d2 < 1.0 / 32768.0) ? float2(1.0, 0.0) : (dir * rsqrt(d2));
    len = pow(len * 0.5, 2.0);
    float stretch = dot(dir, dir) / max(abs(dir.x), abs(dir.y));
    float2 len2 = float2(1.0 + (stretch - 1.0) * len, 1.0 - len * 0.5);
    float lob = 0.5 + (0.25 - 0.04 - 0.5) * len;
    float clip = 1.0 / lob;
    float wt = 0.0;
    float4 col = float4(0.0, 0.0, 0.0, 0.0);

    easuAccum(col, wt, float2(0, -1) - f, dir, len2, lob, clip, b);
    easuAccum(col, wt, float2(1, -1) - f, dir, len2, lob, clip, c);
    easuAccum(col, wt, float2(-1, 0) - f, dir, len2, lob, clip, e);
    easuAccum(col, wt, float2(0, 0) - f, dir, len2, lob, clip, ff);
    easuAccum(col, wt, float2(1, 0) - f, dir, len2, lob, clip, g);
    easuAccum(col, wt, float2(2, 0) - f, dir, len2, lob, clip, h);
    easuAccum(col, wt, float2(-1, 1) - f, dir, len2, lob, clip, ii);
    easuAccum(col, wt, float2(0, 1) - f, dir, len2, lob, clip, j);
    easuAccum(col, wt, float2(1, 1) - f, dir, len2, lob, clip, k);
    easuAccum(col, wt, float2(2, 1) - f, dir, len2, lob, clip, l);
    easuAccum(col, wt, float2(0, 2) - f, dir, len2, lob, clip, n);
    easuAccum(col, wt, float2(1, 2) - f, dir, len2, lob, clip, o);

    float4 mn = min(min(ff, g), min(j, k));
    float4 mx = max(max(ff, g), max(j, k));
    return clamp(col / max(wt, uParams1.y > 0.5 ? 1e-8 : 1e-6), mn, mx);
}
)HLSL" R"HLSL(
// ---------------- AMD FSR 1.0 RCAS (MIT) ----------------
float4 ps_fsr_rcas(FsOut i) : SV_Target {
    int2 sz = max(int2(uInputSize.xy), int2(1, 1));
    int2 p = int2(floor(fsrUv(i.uv) * float2(sz)));
    float4 e = tapIn(p, sz);
    float4 b = tapIn(p + int2(0, -1), sz);
    float4 d = tapIn(p + int2(-1, 0), sz);
    float4 f = tapIn(p + int2(1, 0), sz);
    float4 h = tapIn(p + int2(0, 1), sz);
    float3 mn = min(min(b.rgb, d.rgb), min(f.rgb, h.rgb));
    float3 mx = max(max(b.rgb, d.rgb), max(f.rgb, h.rgb));
    float epsilon = uParams1.y > 0.5 ? 1e-8 : 1e-6;
    float3 hitMin = min(mn, e.rgb) / max(mx * 4.0, epsilon);
    float3 hitMax = (1.0 - max(mx, e.rgb)) / min(mn * 4.0 - 4.0, -epsilon);
    float3 lobes = max(-hitMin, hitMax);
    float lobe = max(-0.1875, min(max(lobes.r, max(lobes.g, lobes.b)), 0.0)) * exp2(-uParams0.z);
    float bl = fsrLuma(b), dl = fsrLuma(d), el = fsrLuma(e), fl = fsrLuma(f), hl = fsrLuma(h);
    float noise = (bl + dl + fl + hl) * 0.25 - el;
    float span = max(max(bl, dl), max(el, max(fl, hl))) - min(min(bl, dl), min(el, min(fl, hl)));
    lobe *= 1.0 - saturate(abs(noise) / max(span, 1.0 / 65536.0)) * 0.5;
    float3 outRgb = ((b.rgb + d.rgb + f.rgb + h.rgb) * lobe + e.rgb) / (4.0 * lobe + 1.0);
    if (uParams1.y > 0.5) {
        outRgb = saturate(outRgb);
        if (uCamPosMode.w > 0.5) outRgb = displayRestoreHdr(outRgb) * uParams0.w;
        return float4(outRgb, 1.0);
    }
    return float4(max(outRgb, 0.0), e.a);
}

// ---------------- Blender 4.x AgX Filmic (Troy Sobotka, MIT) + IGN Crevice AO & Dithering ----------------
float interleavedGradientNoise(float2 px) {
    return frac(52.9829189 * frac(dot(px, float2(0.06711056, 0.00583715))));
}

// Petalwake src/core/pipeline.js, 25443ce (MIT): 28 IGN-jittered radial samples at half resolution.
float ps_painter_sunrays(FsOut i) : SV_Target {
    float2 delta = uParams0.xy - i.uv;
    float dist = length(delta * float2(uOutputSize.x / uOutputSize.y, 1.0));
    [branch] if (dist > 0.90) return 0.0;
    const int taps = 28;
    bool photographic = uParams0.w > 0.5;
    float2 stride = delta * (0.85 / taps);
    float jitter = interleavedGradientNoise(i.pos.xy);
    float2 uv = i.uv + stride * jitter;
    float accumulated = 0.0;
    float decay = 1.0;
    [loop] for (int tap = 0; tap < taps; ++tap) {
        if (photographic && any(abs(uv - 0.5) > 0.5)) break;
        float2 sampleUv = saturate(uv);
        int2 px = min(int2(sampleUv * uInputSize.xy), int2(uInputSize.xy) - 1);
        [branch] if (gDepth.Load(int3(px, 0)) == 1.0) {
            float4 sky = gTex0.Load(int3(px, 0));
            if (photographic) {
                // Only a visible patch of sky near the key can scatter.
                float brightness = min(luma3(sky.rgb), 5.0);
                accumulated += brightness * smoothstep(0.38, 1.9, brightness) * decay;
            } else if (sky.a == 1.0)
                accumulated += min(luma3(sky.rgb), 6.0) * decay;
        }
        decay *= photographic ? 0.978 : 0.955;
        uv += stride;
    }
    return accumulated * (0.16 / taps) * exp(-1.6 * dist) * (1.0 - smoothstep(0.60, 0.90, dist)) * uParams0.z;
}

float3 agxDefaultContrastApprox(float3 x) {
    float3 x2 = x * x;
    float3 x4 = x2 * x2;
    return + 15.5     * x4 * x2
           - 40.14    * x4 * x
           + 31.96    * x4
           - 6.868    * x2 * x
           + 0.4298   * x2
           + 0.1191   * x
           - 0.00232;
}

float3 acesFilmic(float3 color) {
    // AgX (Troy Sobotka, MIT) with a neutral display transform.
    static const float3x3 agxMat = float3x3(
        0.842479062253094, 0.0784335999999992, 0.0792237451477643,
        0.0423282422610123, 0.878468636469772,  0.0791661274605434,
        0.0423756549057051, 0.0784336,          0.879142973793104);
    static const float3x3 agxMatInv = float3x3(
         1.19687900512017,  -0.0980208811401368, -0.0990297440797205,
        -0.0528968517574562,  1.15190312990417,  -0.0989611768448433,
        -0.0529716355144438, -0.0980434501171241,  1.15107367264116);
    const float minEv = -12.47393;
    const float maxEv = 4.026069;
    float3 v = mul(agxMat, max(color, 1e-6));
    v = clamp(log2(v), minEv, maxEv);
    v = (v - minEv) / (maxEv - minEv);
    v = agxDefaultContrastApprox(v);
    float l = luma3(v);
    v = max(l + 1.045 * (v - l), 0.0);
    float3 linOut = pow(saturate(mul(agxMatInv, v)), 2.2);
    // Keep the AgX toe continuous. A constant RGB subtraction erased low
    // radiance channels individually, leaving black bands on twilight rock.
    // Work on luminance so a neutral projector remains neutral under the
    // same view transform as the landscape. Roll contrast off at both ends.
    float lum = luma3(linOut);
    float contrast = smoothstep(0.002, 0.055, lum) * (1.0 - smoothstep(0.45, 1.0, lum));
    float gain = pow(max(1e-5, lum), 0.055 + 0.088 * contrast);
    return saturate(linOut * (gain * 1.025));
}

float3 reconstructWorldPosAt(int2 px, uint dw, uint dh, out float outDepth) {
    int2 maxPx = int2(dw - 1u, dh - 1u);
    int2 sp = clamp(px, int2(0, 0), maxPx);
    outDepth = gDepth.Load(int3(sp, 0));
    float2 uv = (float2(sp) + 0.5) / float2(dw, dh);
    float4 h = mul(uInvViewProj, float4(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0, outDepth, 1.0));
    return h.xyz / max(abs(h.w), 1e-5);
}

// 5-tap depth-aware GTAO-lite (replaces noisy 3-tap IGN evalCreviceAo with smooth horizon-cosine occlusion).
float evalCreviceAo(float2 uv, float2 screenPx, float hdrLuma) {
    if (uLampInfo.z < 0.5 || hdrLuma > 2.4 || (uLampInfo.w > 0.5 && uLampInfo.w < 1.5)) return 1.0;
    uint dw, dh;
    gDepth.GetDimensions(dw, dh);
    if (dw < 4u || dh < 4u) return 1.0;
    int2 maxPx = int2(dw - 1u, dh - 1u);
    int2 cPx = clamp(int2(uv * float2(dw, dh)), int2(0, 0), maxPx);
    float dc;
    float3 cPos = reconstructWorldPosAt(cPx, dw, dh, dc);
    if (dc >= 0.9999) return 1.0;
    float3 toEye = uCamPosMode.xyz - cPos;
    float eyeDist = length(toEye);
    if (eyeDist > 260.0 || eyeDist < 1e-4) return 1.0;
    float3 V = toEye / eyeDist;
    // One-sided derivatives across the sky or an unrelated building create
    // a dark ink edge. Use the nearest surface on each axis, including at
    // the viewport boundary. Both candidate differences keep the same sign.
    float dR, dU, dL, dD;
    float3 right = reconstructWorldPosAt(cPx + int2(1, 0), dw, dh, dR) - cPos;
    float3 up = reconstructWorldPosAt(cPx + int2(0, -1), dw, dh, dU) - cPos;
    float3 left = cPos - reconstructWorldPosAt(cPx - int2(1, 0), dw, dh, dL);
    float3 down = cPos - reconstructWorldPosAt(cPx - int2(0, -1), dw, dh, dD);
    float3 dx = cPx.x == maxPx.x || (cPx.x > 0 && abs(dL - dc) < abs(dR - dc)) ? left : right;
    float3 dy = cPx.y == 0 || (cPx.y < maxPx.y && abs(dD - dc) < abs(dU - dc)) ? down : up;
    float3 axis = cross(dx, dy);
    float3 N = axis * rsqrt(max(1e-18, dot(axis, axis)));
    if (dot(N, V) < 0.0) N = -N;

    static const float2 kGtaoDirs[5] = {
        float2(1.0, 0.0), float2(0.309017, 0.951057), float2(-0.809017, 0.587785),
        float2(-0.809017, -0.587785), float2(0.309017, -0.951057)
    };
    static const float kGtaoRadii[5] = { 0.72, 1.00, 0.86, 1.12, 0.62 };
    float phi = interleavedGradientNoise(screenPx) * 1.256637; // 2*pi/5 golden-sector jitter
    float s, c;
    sincos(phi, s, c);
    float2x2 rot = float2x2(c, -s, s, c);
    // Circular pixel footprint on wide and portrait render targets alike.
    float baseStep = max(2.0, float(dh) * (0.017 / max(1.0, eyeDist * 0.05)));
    float occ = 0.0;
    float wSum = 0.0;
    [unroll] for (uint k = 0u; k < 5u; ++k) {
        float2 off = mul(rot, kGtaoDirs[k]) * (baseStep * kGtaoRadii[k]);
        int2 sPx = clamp(cPx + int2(round(off)), int2(0, 0), maxPx);
        float ds;
        float3 sPos = reconstructWorldPosAt(sPx, dw, dh, ds);
        float3 diff = sPos - cPos;
        float dist2 = dot(diff, diff);
        float invLen = rsqrt(max(dist2, 1e-5));
        float3 hDir = diff * invLen;
        float nDotH = max(0.0, dot(N, hDir) - 0.06);
        // Smooth bilateral distance falloff kills dark silhouette halos around foreground objects!
        float falloff = saturate(1.0 - dist2 * 0.12) * (1.0 / (1.0 + dist2 * 0.28));
        occ += nDotH * falloff;
        wSum += 1.0;
    }
    float strength = 1.35 * (1.0 - smoothstep(95.0, 260.0, eyeDist));
    float ao = saturate(1.0 - (occ / max(wSum, 1.0)) * strength);
    return lerp(ao, 1.0, saturate(hdrLuma * 0.35));
}

float3 applyStyleAo(float3 hdr, float ao, float mode) {
    if (mode >= 1.5) {
        // Mode 2 (Anime/Genshin): tint crevice AO cobalt-indigo instead of muddy black!
        float3 tintAo = lerp(float3(0.26, 0.40, 0.78), float3(1.0, 1.0, 1.0), ao);
        return hdr * tintAo;
    }
    return hdr * ao;
}

// 4-tap depth-bilateral upsample of low-res volumetric_rt_ (gTex2) eliminating hard-edge halo bleed!
float3 sampleVolumetricBilateral(float2 uv) {
    uint vw, vh, dw, dh;
    gTex2.GetDimensions(vw, vh);
    gDepth.GetDimensions(dw, dh);
    if (vw < 2u || vh < 2u || dw < 2u || dh < 2u) {
        return capLampVolume(gTex2.SampleLevel(gLinearClamp, uv, 0).rgb);
    }
    int2 maxD = int2(dw - 1u, dh - 1u);
    int2 cD = clamp(int2(uv * float2(dw, dh)), int2(0, 0), maxD);
    float dCenter = gDepth.Load(int3(cD, 0));
    float linCenter = 1.0 / max(1.0 - dCenter, 1e-4);

    float2 vSize = float2(vw, vh);
    float2 vCoord = uv * vSize - 0.5;
    int2 vBase = int2(floor(vCoord));
    float2 vFrac = frac(vCoord);
    int2 maxV = int2(vw - 1u, vh - 1u);

    float3 acc = float3(0.0, 0.0, 0.0);
    float wTotal = 0.0;
    [unroll] for (int oy = 0; oy <= 1; ++oy) {
        [unroll] for (int ox = 0; ox <= 1; ++ox) {
            int2 vp = clamp(vBase + int2(ox, oy), int2(0, 0), maxV);
            float2 tapUv = (float2(vp) + 0.5) / vSize;
            int2 dp = clamp(int2(tapUv * float2(dw, dh)), int2(0, 0), maxD);
            float dTap = gDepth.Load(int3(dp, 0));
            float linTap = 1.0 / max(1.0 - dTap, 1e-4);
            float relDiff = abs(linCenter - linTap) / max(linCenter, 1.0);
            float bilat = exp(-relDiff * 14.0);
            float bilin = (ox == 0 ? (1.0 - vFrac.x) : vFrac.x) * (oy == 0 ? (1.0 - vFrac.y) : vFrac.y);
            float w = max(bilin * bilat, 1e-5);
            acc += gTex2.Load(int3(vp, 0)).rgb * w;
            wTotal += w;
        }
    }
    return capLampVolume(acc / max(wTotal, 1e-5));
}

float evalDepthContourEdge(float2 uv, out float outEyeDist, out float outNormalCrease) {
    outEyeDist = 9999.0;
    outNormalCrease = 0.0;
    uint dw, dh;
    gDepth.GetDimensions(dw, dh);
    if (dw < 4u || dh < 4u) return 0.0;
    int2 maxPx = int2(dw - 1u, dh - 1u);
    int2 c = clamp(int2(uv * float2(dw, dh)), int2(0, 0), maxPx);
    float d00;
    float3 p00 = reconstructWorldPosAt(c, dw, dh, d00);
    if (d00 >= 0.9999) return 0.0;
    outEyeDist = length(p00 - uCamPosMode.xyz);
    if (outEyeDist > 265.0) return 0.0;
    float d10, d01, d11;
    float3 p10 = reconstructWorldPosAt(c + int2(1, 0), dw, dh, d10);
    float3 p01 = reconstructWorldPosAt(c + int2(0, 1), dw, dh, d01);
    float3 p11 = reconstructWorldPosAt(c + int2(1, 1), dw, dh, d11);
    float lin00 = 1.0 / max(1.0 - d00, 1e-4);
    float lin10 = 1.0 / max(1.0 - d10, 1e-4);
    float lin01 = 1.0 / max(1.0 - d01, 1e-4);
    float lin11 = 1.0 / max(1.0 - d11, 1e-4);
    float roberts = (abs(lin00 - lin11) + abs(lin10 - lin01)) / max(lin00, 1.0);
    // 3D normal-crease detection for crisp SketchUp architectural corners, spires, curbs & stairs!
    float dL, dD;
    float3 pL = reconstructWorldPosAt(c + int2(-1, 0), dw, dh, dL);
    float3 pD = reconstructWorldPosAt(c + int2(0, -1), dw, dh, dD);
    float3 n0 = normalize(cross(p10 - p00, p01 - p00) + 1e-6);
    float3 n1 = normalize(cross(p00 - pL, p00 - pD) + 1e-6);
    float nDiff = 1.0 - abs(dot(n0, n1));
    outNormalCrease = smoothstep(0.18, 0.48, nDiff) * (1.0 - smoothstep(145.0, 225.0, outEyeDist));
    return smoothstep(0.052, 0.19, roberts);
}

bool painterGeometry(int2 px) {
    return gSceneBeforeUpscale.Load(int3(px, 0)).a == 1.0;
}

// Painted Valley src/lib/frame.js, e523a37 (MIT): the 0.62 shoulder and 1.06 saturation.
// Petalwake src/core/pipeline.js, 25443ce (MIT): the subtle cool-to-warm split.
float3 painterToneCurve(float3 color) {
    float3 c = max(color, 0.0);
    float3 highlight = max(c - 0.62, 0.0);
    float3 mapped = min(c, 0.62) + 0.38 * (1.0 - exp(-highlight / 0.38));
    float luma = luma3(mapped);
    return max(lerp(luma.xxx, mapped, 1.06) + (luma - 0.5) * float3(0.012, 0.004, -0.016), 0.0);
}

// Painted Valley src/lib/frame.js, e523a37 (MIT): soft variance weights in compressed HDR.
float3 painterBrush(float2 uv, float3 unfiltered) {
    uint width, height;
    gDepth.GetDimensions(width, height);
    int2 lastPx = int2(width, height) - 1;
    int2 center = clamp(int2(uv * float2(width, height)), 0, lastPx);
    if (!painterGeometry(center)) return unfiltered;
    float depth;
    float3 world = reconstructWorldPosAt(center, width, height, depth);
    if (depth >= 0.999999) return unfiltered;
    float meters = length(world - uCamPosMode.xyz);
    float outerWeight = smoothstep(14.0, 18.0, meters) * (1.0 - smoothstep(132.0, 148.0, meters));
    int radius = outerWeight > 0.0 ? 2 : 1;
    float normalization = 1.0 / (4.0 + 5.0 * outerWeight);
    float relativeDepthTolerance = max(0.000003, (1.0 - depth) * 0.06);
    float3 compressedCenter = max(unfiltered, 0.0) / (1.0 + max(unfiltered, 0.0));
    float3 weighted = 0.0;
    float totalWeight = 0.0;
    // Four overlapping quadrants. Replacement with the center avoids sampling across silhouettes.
    [unroll] for (int quadrant = 0; quadrant < 4; ++quadrant) {
        int2 direction = int2((quadrant & 1) ? 1 : -1, (quadrant & 2) ? 1 : -1);
        float3 sum = compressedCenter;
        float3 sumSquares = compressedCenter * compressedCenter;
        [loop] for (int y = 0; y <= radius; ++y) {
            [loop] for (int x = 0; x <= radius; ++x) {
                if (x == 0 && y == 0) continue;
                int2 px = clamp(center + int2(x, y) * direction, 0, lastPx);
                float3 compressed = compressedCenter;
                float sampleDepth = gDepth.Load(int3(px, 0));
                if (sampleDepth < 1.0 && abs(sampleDepth - depth) <= relativeDepthTolerance && painterGeometry(px)) {
                    float2 sampleUv = (float2(px) + 0.5) / float2(width, height);
                    float3 sampleColor = max(gTex0.SampleLevel(gLinearClamp, sampleUv, 0).rgb, 0.0);
                    compressed = sampleColor / (1.0 + sampleColor);
                }
                float sampleWeight = max(x, y) == 2 ? outerWeight : 1.0;
                sum += compressed * sampleWeight;
                sumSquares += compressed * compressed * sampleWeight;
            }
        }
        float3 mean = sum * normalization;
        float3 variance = abs(sumSquares * normalization - mean * mean);
        float v = variance.r + variance.g + variance.b;
        float v2 = v * v;
        float weight = 1.0 / (1e-7 + v2 * v2 * 1e12);
        weighted += mean * weight;
        totalWeight += weight;
    }
    float3 filtered = weighted / max(totalWeight, 1e-20);
    return filtered / (1.0 - min(filtered, 0.985));
}

// Painted Valley src/lib/frame.js, e523a37 (MIT): attenuate the surface's own color at inked edges.
float3 painterInk(float3 color, float2 uv) {
    uint width, height;
    gDepth.GetDimensions(width, height);
    int2 px = clamp(int2(uv * float2(width, height)), 0, int2(width, height) - 1);
    if (!painterGeometry(px)) return color;
    float eyeDist, crease;
    float depthEdge = evalDepthContourEdge(uv, eyeDist, crease);
    float edge = max(depthEdge, crease * 0.60) * (1.0 - smoothstep(75.0, 155.0, eyeDist));
    return lerp(color, min(color, 1.2) * float3(0.20, 0.14, 0.15), edge * 0.46);
}

float3 applyPostRenderMode(float3 lin, float mode) {
    return mode < 0.5 ? acesFilmic(lin) : painterToneCurve(lin);
}
)HLSL" R"HLSL(
float3 linearToOutSrgb(float3 mapped) {
    if (uParams1.y > 0.5) return displayOetf(mapped);
    float3 lo = mapped * 12.92;
    float3 hi = 1.055 * pow(max(mapped, 1e-6), 1.0 / 2.4) - 0.055;
    return lerp(hi, lo, step(mapped, 0.0031308));
}

float3 compositeSceneColor(float2 uv, float2 screenPx, float targetMode) {
    float3 hdr = gTex0.SampleLevel(gLinearClamp, uv, 0).rgb;
    float ao = evalCreviceAo(uv, screenPx, luma3(hdr));
    float3 vol = sampleVolumetricBilateral(uv);
    float4 film = uParams0.y > 0.0 ? gTex1.SampleLevel(gLinearClamp, uv, 0) : float4(0, 0, 0, 1);
    float3 bloom = film.rgb;
    [branch] if (targetMode < 0.5) {
        // Apply local exposure before diffraction and fog. Leave bright
        // jets, luminaires and true black alone, including HDR export.
        float lum = luma3(hdr);
        float weight = smoothstep(0.001, 0.013, lum) * (1.0 - smoothstep(0.85, 3.5, lum));
        hdr *= lerp(1.0, film.a, weight);
        if (uLampInfo.y > 0.5) {
            float shafts = gBloomMip4.SampleLevel(gLinearClamp, uv, 0).r;
            vol += shafts * float3(1.0, 0.74, 0.46) * (1.0 - smoothstep(0.28, 1.35, lum));
        }
    }
    [branch] if (targetMode >= 1.5) {
        if (max(vol.r, max(vol.g, vol.b)) < 0.002) {
            if (uLampInfo.x > 0.5) hdr = painterBrush(uv, hdr);
            hdr = painterInk(hdr, uv);
        }
        if (uLampInfo.y > 0.5)
            vol += float3(1.0, 0.90, 0.73) * gBloomMip4.SampleLevel(gLinearClamp, uv, 0).r;
    }
    return (applyStyleAo(hdr, ao, targetMode) + vol + bloom * uParams0.y) * uParams0.x;
}

)HLSL" R"HLSL(

// The projected scene already contains the graphic sky, water particles and inked models.
float3 graphicSceneRadiance(float2 uv) {
    return (gTex0.SampleLevel(gLinearClamp, uv, 0).rgb + sampleVolumetricBilateral(uv)) * uParams0.x;
}

float3 evalNewModeSrgbAt(float2 uv, float2 screenPx, float targetMode) {
    return linearToOutSrgb(applyPostRenderMode(compositeSceneColor(uv, screenPx, targetMode), targetMode));
}
)HLSL"
R"HLSL(
float3 hdrDisplay(float3 color, float headroom, bool painter) {
    // Original workspace HDR output shoulder above AgX reference white.
    float3 c = max(color, 0.0);
    float p = max(c.r, max(c.g, c.b));
    if (p <= 1.0 || headroom <= 1.05) return painter ? painterToneCurve(c) : acesFilmic(c);
    float3 base = painter ? painterToneCurve(c / p) : acesFilmic(c / p);
    float white = max(base.r, max(base.g, base.b));
    float excess = p - 1.0;
    float span = headroom - white;
    float peak = white + span * excess / (excess + span / 0.2365966);
    return base * (peak / max(white, 1e-8));
}

float2 wipeHistoryUv(float2 displayUv) {
    // History only occupies the top-left of its borrowed target. Stay within its texel centers.
    return saturate(displayUv) * uRimLightDirAndFlags.xy + uRimLightDirAndFlags.zw;
}

float4 ps_tonemap(FsOut i) : SV_Target {
    float2 sampleUv = i.uv;
    float wipeT = uParams1.w;
    bool hasPrevSnap = (wipeT < 0.999) && (uParams1.z > 0.5);
    float targetMode = uLampInfo.w;
    bool symbolMode = targetMode > 0.5 && targetMode < 1.5;
    float3 printed = 0.0;
    [branch] if (symbolMode) printed = graphicSceneRadiance(sampleUv);

    [branch] if (hasPrevSnap && uCamPosMode.w <= 0.5) {
        // 3D Depth-Aware Prismatic Shockwave / Silk-Ink Morph expanding from stage center!
        float2 radial = (i.uv - float2(0.50, 0.55)) * float2(1.22, 0.90);
        float r = length(radial);
        float ang = atan2(radial.y, radial.x);
        float2 radDir = radial / max(r, 1e-4);

        // Read scene depth so foreground pool/jets, castle spires, and distant mountains morph in 3D depth order
        float depthNorm = 0.85;
        uint dw, dh;
        gDepth.GetDimensions(dw, dh);
        if (dw >= 4u && dh >= 4u) {
            int2 cPx = clamp(int2(i.uv * float2(dw, dh)), int2(0, 0), int2(dw - 1u, dh - 1u));
            float dc = gDepth.Load(int3(cPx, 0));
            if (dc < 0.9998) {
                float linZ = 1.0 / max(1.0 - dc, 1e-4);
                depthNorm = saturate((log2(max(linZ, 1.0)) - 2.0) / 8.5);
            } else {
                depthNorm = 1.0;
            }
        }
        // Subtle organic silk-ink curl ripple damped smoothly near origin so center opens as a clean pearl ripple
        float curlEnv = smoothstep(0.02, 0.22, r);
        float silkCurl = (0.018 * sin(ang * 5.0 + wipeT * 6.2)
                        + 0.010 * cos(ang * 11.0 - wipeT * 4.4 + r * 8.0)
                        + 0.005 * sin(ang * 17.0 + r * 14.0)) * curlEnv;
        float waveCoord = r * 0.78 + depthNorm * 0.20 + silkCurl;
        float front = lerp(-0.04, 1.04, wipeT);
        float dist = waveCoord - front; // <0: morphed new mode; ~0: prismatic wavefront; >0: previous mode

        // Smooth morph blend + razor-thin ~4% leading prism wavefront
        float reveal = smoothstep(0.024, -0.024, dist);
        float prismBand = exp(-pow(dist / 0.018, 2.0));
        float razorCore = exp(-pow(dist / 0.006, 2.0));

        // Crisp 2px RGB chromatic dispersion + subtle silk-glass refraction across active wavefront
        float2 silkShift = radDir * (prismBand * 2.8 * uOutputSize.zw) * sin(dist * 75.0 + ang * 3.0);
        float2 disp = radDir * (prismBand * 2.4 * uOutputSize.zw);

        float3 prevCol = float3(
            gBloomMip2.SampleLevel(gLinearClamp, wipeHistoryUv(i.uv + silkShift + disp), 0).r,
            gBloomMip2.SampleLevel(gLinearClamp, wipeHistoryUv(i.uv + silkShift), 0).g,
            gBloomMip2.SampleLevel(gLinearClamp, wipeHistoryUv(i.uv + silkShift - disp), 0).b);
        // Keep the target glyphs registered during the prismatic reveal.
        float3 newCol;
        [branch] if (symbolMode) newCol = linearToOutSrgb(painterToneCurve(printed));
        else newCol = evalNewModeSrgbAt(saturate(i.uv - silkShift * 0.65), i.pos.xy, targetMode);
        if (!symbolMode && prismBand > 0.04) {
            float3 newR = evalNewModeSrgbAt(saturate(i.uv - silkShift * 0.65 + disp), i.pos.xy, targetMode);
            float3 newB = evalNewModeSrgbAt(saturate(i.uv - silkShift * 0.65 - disp), i.pos.xy, targetMode);
            newCol = float3(newR.r, newCol.g, newB.b);
        }

        float3 outSrgb = lerp(prevCol, newCol, reveal);
        // Champagne-gold (#FFE49E) -> Electric-cyan (#22E8FF) gossamer prism edge + silk-glass sheen (crisp, never overblown!)
        float3 champagne = float3(1.00, 0.89, 0.62);
        float3 electricCyan = float3(0.13, 0.91, 1.00);
        float3 prismCol = lerp(electricCyan, champagne, smoothstep(-0.018, 0.018, dist));
        float silkSheen = 0.72 + 0.28 * sin(ang * 9.0 + r * 32.0 - wipeT * 10.0);
        outSrgb += prismCol * (prismBand * 0.18 * silkSheen + razorCore * 0.36);

        // Delicate pinpoint trailing light motes strictly in the fresh trailing wake (-0.14 < dist < 0.005)
        float wakeMask = smoothstep(-0.15, -0.025, dist) * smoothstep(0.012, -0.008, dist);
        if (wakeMask > 0.02) {
            float2 mGrid = i.pos.xy * 0.085 + float2(wipeT * 14.0, -wipeT * 9.0);
            float2 mId = floor(mGrid);
            float mH = frac(sin(dot(mId, float2(127.1, 311.7))) * 43758.5453);
            float2 mOff = (float2(mH, frac(mH * 19.7)) - 0.5) * 0.64;
            float mDot = smoothstep(0.11, 0.02, length(frac(mGrid) - 0.5 - mOff)) * step(0.76, mH);
            float3 moteCol = lerp(electricCyan, champagne, frac(mH * 7.3));
            outSrgb += moteCol * (mDot * wakeMask * 0.92);
        }

        if (uParams1.y > 0.5) return float4(saturate(outSrgb), 1.0);
        outSrgb += (interleavedGradientNoise(i.pos.xy) - 0.5) * (1.0 / 255.0);
        return float4(saturate(outSrgb), 1.0);
    }

    float3 color = printed;
    [branch] if (!symbolMode) color = compositeSceneColor(sampleUv, i.pos.xy, targetMode);

    [branch] if (uCamPosMode.w > 1.5) {
        // Offline HDR10 linear IEEE FP16 output (1.0 == white_nits, soft highlight roll-off to peak/white = uParams0.w)
        float maxHeadroom = max(uParams0.w, 1.5);
        float3 c = max(color, 0.0);
        float3 peak = (c * maxHeadroom) / (c + maxHeadroom * 0.75);
        float3 outHdr = lerp(c, min(c, peak + max(0.0, c - 0.85) * 0.35), step(0.85, c));
        return float4(clamp(outHdr, 0.0, maxHeadroom), 1.0);
    }
    [branch] if (uCamPosMode.w > 0.5) {
        float3 mapped = hdrDisplay(color, uParams1.x, targetMode >= 1.5);
        if (uParams1.y > 0.5) return float4(displayOetf(displayWorkingHdr(mapped)), 1.0);
        return float4(mapped * uParams0.w, 1.0);
    }
    float3 mappedFinal = applyPostRenderMode(color, targetMode);
    float3 srgb = linearToOutSrgb(mappedFinal);
    if (uParams1.y > 0.5) return float4(saturate(srgb), 1.0);
    srgb += (interleavedGradientNoise(i.pos.xy) - 0.5) * (1.0 / 255.0);
    return float4(saturate(srgb), 1.0);
}

float3 hdr_pixel_to_pq(float3 rgb) {
    rgb = clamp(float3(isnan(rgb.r) ? 0.0 : rgb.r, isnan(rgb.g) ? 0.0 : rgb.g,
                       isnan(rgb.b) ? 0.0 : rgb.b), 0.0, 125.0);
    // These coefficients and the ST 2084 constants match the CPU export path.
    const float3 bt2020 = float3(dot(rgb, float3(0.6274039, 0.3292830, 0.0433131)),
                                dot(rgb, float3(0.0690973, 0.9195404, 0.0113623)),
                                dot(rgb, float3(0.0163914, 0.0880133, 0.8955953)));
    const float peak_nits = min(10000.0, max(uParams0.x, uParams0.y));
    const float3 ym = pow(clamp(bt2020 * uParams0.x, 0.0, peak_nits) / 10000.0, 2610.0 / 16384.0);
    return pow((3424.0 / 4096.0 + (2413.0 / 128.0) * ym) /
               (1.0 + (2392.0 / 128.0) * ym), 2523.0 / 32.0);
}

float4 ps_export_hdr_pq(FsOut i) : SV_Target {
    return float4(hdr_pixel_to_pq(gTex0.Load(int3(uint2(i.pos.xy), 0)).rgb), 1.0);
}

float4 ps_preview_hdr_pq(FsOut i) : SV_Target {
    return float4(hdr_pixel_to_pq(gTex0.Load(int3(uint2(i.pos.xy), 0)).rgb), 1.0);
}

// ---------------- Crisp Native-Resolution 3D & 2D Overlays (CAD / Gizmo / Guides / Rulers) ----------------
cbuffer OverlayCB : register(b0) {
    float4x4 uViewProj;
    float4 uScreen; // xy=width, height
};

struct OvIn {
    float3 pos : POSITION;
    float4 color : COLOR;
};

struct OvOut {
    float4 pos : SV_Position;
    float4 color : COLOR;
};

OvOut vs_overlay_3d(OvIn v) {
    OvOut o;
    o.pos = mul(uViewProj, float4(v.pos, 1.0));
    o.color = v.color;
    return o;
}

OvOut vs_overlay_2d(OvIn v) {
    OvOut o;
    float2 ndc = float2((v.pos.x / max(uScreen.x, 1.0)) * 2.0 - 1.0,
                        1.0 - (v.pos.y / max(uScreen.y, 1.0)) * 2.0);
    o.pos = float4(ndc, 0.0, 1.0);
    o.color = v.color;
    return o;
}

float4 ps_overlay(OvOut i) : SV_Target {
    return i.color;
}
)HLSL";

} // namespace

bool compile_dx12_hlsl(const char* source, const char* entry, const char* target,
                       ComPtr<ID3DBlob>& bytecode, std::string& error) {
    return compile_hlsl(source, entry, target, bytecode, error);
}

bool ShaderPipelineSet::initialize(Dx12Device& dev, std::string& out_error) {
    shutdown();
    ShaderStartupProbe probe;

    const std::string post_src = std::string(kDisplayHdrHlsl) + kPostHlsl;
    const std::string scene_src = std::string(kSkyCubeUvHlsl) + kVideoProjectorHlsl + kSceneHlsl + kScenePart2Hlsl + kScenePart3Hlsl + kScenePart4Hlsl + kNightSkyHlsl;
    const std::string water_src = scene_src + kWaterParticleHlsl;
    const std::string night_src = scene_src + kStarPointsHlsl + kMilkyWayBakeHlsl;

    /* Main Root Signature: draw inputs + planar reflection, ocean and sky textures */
    {
        D3D12_DESCRIPTOR_RANGE tex_range{};
        tex_range.RangeType = D3D12_DESCRIPTOR_RANGE_TYPE_SRV;
        tex_range.NumDescriptors = 2; /* t4=shadowMap, t5=impactTex */
        tex_range.BaseShaderRegister = 4;

        D3D12_DESCRIPTOR_RANGE albedo_range{};
        albedo_range.RangeType = D3D12_DESCRIPTOR_RANGE_TYPE_SRV;
        albedo_range.NumDescriptors = 1; /* t6=albedoTex */
        albedo_range.BaseShaderRegister = 6;

        D3D12_DESCRIPTOR_RANGE refl_range{};
        refl_range.RangeType = D3D12_DESCRIPTOR_RANGE_TYPE_SRV;
        refl_range.NumDescriptors = 1; /* t7=reflTex */
        refl_range.BaseShaderRegister = 7;

        D3D12_DESCRIPTOR_RANGE ocean_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 2, 8, 0, 0};
        D3D12_DESCRIPTOR_RANGE sky_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 2, 10, 0, 0};
        D3D12_DESCRIPTOR_RANGE ocean_refraction_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 2, 12, 0, 0};
        D3D12_DESCRIPTOR_RANGE ocean_foam_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 14, 0, 0};
        D3D12_DESCRIPTOR_RANGE environment_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 15, 0, 0};
        D3D12_DESCRIPTOR_RANGE dfg_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 16, 0, 0};
        D3D12_DESCRIPTOR_RANGE milky_way_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 18, 0, 0};
        D3D12_DESCRIPTOR_RANGE published_sky_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 2, 19, 0, 0};
        D3D12_DESCRIPTOR_RANGE publish_face_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 2, 21, 0, 0};
        D3D12_DESCRIPTOR_RANGE sky_view_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 2, 23, 0, 0};
        D3D12_DESCRIPTOR_RANGE imported_normal_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 25, 0, 0};
        D3D12_DESCRIPTOR_RANGE fixture_shadow_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 26, 0, 0};
        D3D12_DESCRIPTOR_RANGE proj_video_ranges[4]{
            {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 31, 0, 0},
            {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 32, 0, 0},
            {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 33, 0, 0},
            {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 34, 0, 0},
        };
        D3D12_DESCRIPTOR_RANGE proj_depth_ranges[4]{
            {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 35, 0, 0},
            {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 36, 0, 0},
            {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 37, 0, 0},
            {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 38, 0, 0},
        };
        D3D12_DESCRIPTOR_RANGE pbr_normal_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 30, 0, 0};
        D3D12_DESCRIPTOR_RANGE surface_range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 39, 0, 0};
        D3D12_ROOT_PARAMETER params[35]{};
        params[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_CBV;
        params[0].Descriptor = {0, 0};
        params[0].ShaderVisibility = D3D12_SHADER_VISIBILITY_ALL;

        for (UINT s = 0; s < 4; ++s) {
            params[1 + s].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
            params[1 + s].Descriptor = {s, 0};
            params[1 + s].ShaderVisibility = D3D12_SHADER_VISIBILITY_ALL;
        }
        params[5].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[5].DescriptorTable = {1, &tex_range};
        params[5].ShaderVisibility = D3D12_SHADER_VISIBILITY_ALL;

        params[6].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[6].DescriptorTable = {1, &albedo_range};
        params[6].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;

        params[7].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[7].DescriptorTable = {1, &refl_range};
        params[7].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[8].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[8].DescriptorTable = {1, &ocean_range};
        params[8].ShaderVisibility = D3D12_SHADER_VISIBILITY_ALL;
        params[9].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[9].DescriptorTable = {1, &sky_range};
        params[9].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[10].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[10].DescriptorTable = {1, &ocean_refraction_range};
        params[10].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[11].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[11].DescriptorTable = {1, &ocean_foam_range};
        params[11].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[12].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[12].DescriptorTable = {1, &environment_range};
        params[12].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[13].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[13].DescriptorTable = {1, &dfg_range};
        params[13].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[14].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
        params[14].Constants = {1, 0, 4}; // b1: phase ranges, range lookup tiles, mirror keep, lamp count.
        params[14].ShaderVisibility = D3D12_SHADER_VISIBILITY_VERTEX;
        params[15].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
        params[15].Descriptor = {17, 0};
        params[15].ShaderVisibility = D3D12_SHADER_VISIBILITY_VERTEX;
        params[16].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[16].DescriptorTable = {1, &milky_way_range};
        params[16].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[17].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[17].DescriptorTable = {1, &published_sky_range};
        params[17].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[18].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[18].DescriptorTable = {1, &publish_face_range};
        params[18].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[19].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[19].DescriptorTable = {1, &sky_view_range};
        params[19].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[20].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[20].DescriptorTable = {1, &imported_normal_range};
        params[20].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[21].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[21].DescriptorTable = {1, &fixture_shadow_range};
        params[21].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[22].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
        params[22].Descriptor = {27, 0};
        params[22].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[23].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[23].DescriptorTable = {1, &pbr_normal_range};
        params[23].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[24].ParameterType = D3D12_ROOT_PARAMETER_TYPE_CBV;
        params[24].Descriptor = {8, 0}; /* VideoProjectorCB (b8) */
        params[24].ShaderVisibility = D3D12_SHADER_VISIBILITY_ALL;
        for (UINT k = 0; k < 4; ++k) {
            params[25 + k].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
            params[25 + k].DescriptorTable = {1, &proj_video_ranges[k]}; /* gProjectorVideoTex0..3 (t31..t34) */
            params[25 + k].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;

            params[29 + k].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
            params[29 + k].DescriptorTable = {1, &proj_depth_ranges[k]}; /* gProjectorDepthTex0..3 (t35..t38) */
            params[29 + k].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        }

        params[33].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[33].DescriptorTable = {1, &surface_range};
        params[33].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        params[34].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
        params[34].Constants = {9, 0, 2};
        params[34].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;

        D3D12_STATIC_SAMPLER_DESC samplers[6]{};
        samplers[0].Filter = D3D12_FILTER_MIN_MAG_MIP_LINEAR;
        samplers[0].AddressU = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
        samplers[0].AddressV = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
        samplers[0].AddressW = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
        samplers[0].MaxLOD = D3D12_FLOAT32_MAX;
        samplers[0].ShaderRegister = 0;
        samplers[0].ShaderVisibility = D3D12_SHADER_VISIBILITY_ALL;

        samplers[1].Filter = D3D12_FILTER_COMPARISON_MIN_MAG_LINEAR_MIP_POINT;
        samplers[1].AddressU = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
        samplers[1].AddressV = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
        samplers[1].AddressW = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
        samplers[1].ComparisonFunc = D3D12_COMPARISON_FUNC_LESS_EQUAL;
        samplers[1].ShaderRegister = 1;
        samplers[1].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;

        samplers[2].Filter = D3D12_FILTER_MIN_MAG_MIP_LINEAR;
        samplers[2].AddressU = D3D12_TEXTURE_ADDRESS_MODE_WRAP;
        samplers[2].AddressV = D3D12_TEXTURE_ADDRESS_MODE_WRAP;
        samplers[2].AddressW = D3D12_TEXTURE_ADDRESS_MODE_WRAP;
        // WebGL samples the generated trilinear normal and foam mips.
        samplers[2].MaxLOD = D3D12_FLOAT32_MAX;
        samplers[2].ShaderRegister = 2;
        samplers[2].ShaderVisibility = D3D12_SHADER_VISIBILITY_ALL;

        samplers[3] = samplers[0];
        samplers[3].ShaderRegister = 6; /* gProjectorClamp (s6) */
        samplers[4] = samplers[1];
        samplers[4].ShaderRegister = 7; /* gProjectorDepthCmp (s7) */
        // Keep displacement and foam trilinear. Only glancing material
        // footprints need anisotropy, including alpha-tested depth.
        samplers[5] = samplers[2];
        samplers[5].ShaderRegister = 3;
        samplers[5].Filter = D3D12_FILTER_ANISOTROPIC;
        samplers[5].MaxAnisotropy = 4;
        samplers[5].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;

        D3D12_ROOT_SIGNATURE_DESC rs{};
        rs.NumParameters = _countof(params);
        rs.pParameters = params;
        rs.NumStaticSamplers = _countof(samplers);
        rs.pStaticSamplers = samplers;
        rs.Flags = D3D12_ROOT_SIGNATURE_FLAG_ALLOW_INPUT_ASSEMBLER_INPUT_LAYOUT;

        ComPtr<ID3DBlob> sig, err;
        HRESULT hr = D3D12SerializeRootSignature(&rs, D3D_ROOT_SIGNATURE_VERSION_1, &sig, &err);
        if (FAILED(hr)) {
            out_error = err ? std::string(static_cast<const char*>(err->GetBufferPointer()), err->GetBufferSize())
                            : hr_to_string(hr, "SerializeMainRootSig");
            return false;
        }
        hr = dev.device()->CreateRootSignature(0, sig->GetBufferPointer(), sig->GetBufferSize(), IID_PPV_ARGS(&main_root_sig));
        if (FAILED(hr)) {
            out_error = hr_to_string(hr, "CreateMainRootSig");
            return false;
        }
    }

    /* Post / Overlay Root Signature: b0, t0..t3 inputs, t4 lamps, t5..t8 pass-specific inputs */
    {
        D3D12_DESCRIPTOR_RANGE ranges[9]{};
        D3D12_ROOT_PARAMETER params[10]{};
        params[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_CBV;
        params[0].Descriptor = {0, 0};
        params[0].ShaderVisibility = D3D12_SHADER_VISIBILITY_ALL;
        for (UINT k = 0; k < 9; ++k) {
            if (k == 4) continue; // t4 is the root SRV for structured lamp data.
            ranges[k].RangeType = D3D12_DESCRIPTOR_RANGE_TYPE_SRV;
            ranges[k].NumDescriptors = 1;
            ranges[k].BaseShaderRegister = k;
            params[1 + k].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
            params[1 + k].DescriptorTable = {1, &ranges[k]};
            params[1 + k].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
        }
        params[5].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
        params[5].Descriptor = {4, 0};
        params[5].ShaderVisibility = D3D12_SHADER_VISIBILITY_ALL;

        D3D12_STATIC_SAMPLER_DESC samp{};
        samp.Filter = D3D12_FILTER_MIN_MAG_MIP_LINEAR;
        samp.AddressU = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
        samp.AddressV = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
        samp.AddressW = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
        samp.ShaderRegister = 0;
        samp.ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;

        D3D12_ROOT_SIGNATURE_DESC rs{};
        rs.NumParameters = _countof(params);
        rs.pParameters = params;
        rs.NumStaticSamplers = 1;
        rs.pStaticSamplers = &samp;
        rs.Flags = D3D12_ROOT_SIGNATURE_FLAG_ALLOW_INPUT_ASSEMBLER_INPUT_LAYOUT;

        ComPtr<ID3DBlob> sig, err;
        HRESULT hr = D3D12SerializeRootSignature(&rs, D3D_ROOT_SIGNATURE_VERSION_1, &sig, &err);
        if (FAILED(hr)) {
            out_error = err ? std::string(static_cast<const char*>(err->GetBufferPointer()), err->GetBufferSize())
                            : hr_to_string(hr, "SerializePostRootSig");
            return false;
        }
        hr = dev.device()->CreateRootSignature(0, sig->GetBufferPointer(), sig->GetBufferSize(), IID_PPV_ARGS(&post_root_sig));
        if (FAILED(hr)) {
            out_error = hr_to_string(hr, "CreatePostRootSig");
            return false;
        }
    }

    /* Compute Water Particle Culling Root Signature: b0 (FrameCB), b1 (DrawCB), b2 (CullCB), t0, t2, u0, u1 */
    {
        D3D12_ROOT_PARAMETER params[7]{};
        params[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_CBV;
        params[0].Descriptor = {0, 0};
        params[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
        params[1].Constants = {1, 0, 4};
        params[2].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
        params[2].Constants = {2, 0, 16}; // Cull flags, projector bounds and six clip-plane normal lengths.
        params[3].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
        params[3].Descriptor = {0, 0};
        params[4].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
        params[4].Descriptor = {2, 0};
        params[5].ParameterType = D3D12_ROOT_PARAMETER_TYPE_UAV;
        params[5].Descriptor = {0, 0};
        params[6].ParameterType = D3D12_ROOT_PARAMETER_TYPE_UAV;
        params[6].Descriptor = {1, 0};

        D3D12_ROOT_SIGNATURE_DESC rs{};
        rs.NumParameters = _countof(params);
        rs.pParameters = params;
        ComPtr<ID3DBlob> sig, err;
        HRESULT hr = D3D12SerializeRootSignature(&rs, D3D_ROOT_SIGNATURE_VERSION_1, &sig, &err);
        if (FAILED(hr)) {
            out_error = err ? std::string(static_cast<const char*>(err->GetBufferPointer()), err->GetBufferSize())
                            : hr_to_string(hr, "SerializeWaterCullRootSig");
            return false;
        }
        hr = dev.device()->CreateRootSignature(0, sig->GetBufferPointer(), sig->GetBufferSize(), IID_PPV_ARGS(&water_cull_root_sig));
        if (FAILED(hr)) {
            out_error = hr_to_string(hr, "CreateWaterCullRootSig");
            return false;
        }
    }

    /* Compile all shaders */
    ComPtr<ID3DBlob> vs_fs, ps_sky_b, ps_sky_cube_uv_b, vs_sh, vs_pbr_b, ps_pbr_b, vs_oc, ps_oc, vs_wj, ps_wj, vs_wc, ps_wc, vs_fx_b, ps_fx_b;
    ComPtr<ID3DBlob> vs_pbr_depth_b, ps_pbr_depth_b, ps_pbr_visible_b;
    ComPtr<ID3DBlob> ps_fx_gas_b;
    ComPtr<ID3DBlob> vs_stars, ps_stars, ps_milky_way, ps_sky_publish;
    ComPtr<ID3DBlob> vs_water_particles, vs_water_particles_compact, cs_water_reset, cs_water_cull;
    ComPtr<ID3DBlob> ps_video_wall_b, ps_video_wall_depth_b, vs_visual_segment_b, ps_visual_segment_b;
    ComPtr<ID3DBlob> vs_projector_beam_b, ps_projector_beam_b, ps_drone_mesh_b;
    ComPtr<ID3DBlob> vs_laser_fan_b, ps_laser_fan_b, vs_laser_aperture_b, ps_laser_aperture_b;
    ComPtr<ID3DBlob> vs_laser_surface_b, ps_laser_surface_b;
    ComPtr<ID3DBlob> vs_post_b, ps_bp, ps_bb, ps_bc, ps_easu, ps_rcas, ps_tm, vs_o3, vs_o2, ps_ov;
    ComPtr<ID3DBlob> ps_painter_rays;
    ComPtr<ID3DBlob> ps_blueprint_b, ps_blueprint_xray_b;

    if (!compile_hlsl(scene_src.c_str(), "vs_fullscreen", "vs_5_1", vs_fs, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_sky", "ps_5_1", ps_sky_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_sky_cube_uv", "ps_5_1", ps_sky_cube_uv_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_sky_publish_face", "ps_5_1", ps_sky_publish, out_error) ||
        !compile_hlsl(night_src.c_str(), "ps_milky_way", "ps_5_1", ps_milky_way, out_error) ||
        !compile_hlsl(night_src.c_str(), "vs_star_points", "vs_5_1", vs_stars, out_error) ||
        !compile_hlsl(night_src.c_str(), "ps_star_points", "ps_5_1", ps_stars, out_error) ||
        !compile_hlsl(scene_src.c_str(), "vs_shadow", "vs_5_1", vs_sh, out_error) ||
        !compile_hlsl(scene_src.c_str(), "vs_pbr", "vs_5_1", vs_pbr_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_pbr", "ps_5_1", ps_pbr_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "vs_pbr_depth", "vs_5_1", vs_pbr_depth_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_pbr_depth", "ps_5_1", ps_pbr_depth_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_pbr_visible", "ps_5_1", ps_pbr_visible_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_blueprint", "ps_5_1", ps_blueprint_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_blueprint_xray", "ps_5_1", ps_blueprint_xray_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "vs_ocean", "vs_5_1", vs_oc, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_ocean", "ps_5_1", ps_oc, out_error) ||
        !compile_hlsl(scene_src.c_str(), "vs_water_jets", "vs_5_1", vs_wj, out_error) ||
        !compile_hlsl(water_src.c_str(), "vs_water_particles", "vs_5_1", vs_water_particles, out_error) ||
        !compile_hlsl(water_src.c_str(), "vs_water_particles_compact", "vs_5_1", vs_water_particles_compact, out_error) ||
        !compile_hlsl(water_src.c_str(), "cs_water_particles_reset_args", "cs_5_1", cs_water_reset, out_error) ||
        !compile_hlsl(water_src.c_str(), "cs_water_particles_cull", "cs_5_1", cs_water_cull, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_water_jets", "ps_5_1", ps_wj, out_error) ||
        !compile_hlsl(scene_src.c_str(), "vs_water_contact", "vs_5_1", vs_wc, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_water_contact", "ps_5_1", ps_wc, out_error) ||
        !compile_hlsl(scene_src.c_str(), "vs_fx", "vs_5_1", vs_fx_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_fx", "ps_5_1", ps_fx_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_fx_gas", "ps_5_1", ps_fx_gas_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_video_wall", "ps_5_1", ps_video_wall_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_video_wall_depth", "ps_5_1", ps_video_wall_depth_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "vs_projector_beam", "vs_5_1", vs_projector_beam_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_projector_beam", "ps_5_1", ps_projector_beam_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_drone_mesh", "ps_5_1", ps_drone_mesh_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "vs_visual_segment", "vs_5_1", vs_visual_segment_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_visual_segment", "ps_5_1", ps_visual_segment_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "vs_laser_fan", "vs_5_1", vs_laser_fan_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_laser_fan", "ps_5_1", ps_laser_fan_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "vs_laser_aperture", "vs_5_1", vs_laser_aperture_b, out_error) ||
        !compile_hlsl(scene_src.c_str(), "ps_laser_aperture", "ps_5_1", ps_laser_aperture_b, out_error) ||
        !compile_hlsl(post_src.c_str(), "vs_laser_surface", "vs_5_1", vs_laser_surface_b, out_error) ||
        !compile_hlsl(post_src.c_str(), "ps_laser_surface", "ps_5_1", ps_laser_surface_b, out_error) ||
        !compile_hlsl(post_src.c_str(), "vs_post", "vs_5_1", vs_post_b, out_error) ||
        !compile_hlsl(post_src.c_str(), "ps_painter_sunrays", "ps_5_1", ps_painter_rays, out_error) ||
        !compile_hlsl(post_src.c_str(), "ps_bloom_prefilter", "ps_5_1", ps_bp, out_error) ||
        !compile_hlsl(post_src.c_str(), "ps_bloom_blur", "ps_5_1", ps_bb, out_error) ||
        !compile_hlsl(post_src.c_str(), "ps_bloom_composite", "ps_5_1", ps_bc, out_error) ||
        !compile_hlsl(post_src.c_str(), "ps_fsr_easu", "ps_5_1", ps_easu, out_error) ||
        !compile_hlsl(post_src.c_str(), "ps_fsr_rcas", "ps_5_1", ps_rcas, out_error) ||
        !compile_hlsl(post_src.c_str(), "ps_tonemap", "ps_5_1", ps_tm, out_error) ||
        !compile_hlsl(post_src.c_str(), "vs_overlay_3d", "vs_5_1", vs_o3, out_error) ||
        !compile_hlsl(post_src.c_str(), "vs_overlay_2d", "vs_5_1", vs_o2, out_error) ||
        !compile_hlsl(post_src.c_str(), "ps_overlay", "ps_5_1", ps_ov, out_error)) {
        return false;
    }

    auto base_mrt_desc = [&]() {
        D3D12_GRAPHICS_PIPELINE_STATE_DESC d{};
        d.pRootSignature = main_root_sig.Get();
        d.BlendState.AlphaToCoverageEnable = FALSE;
        d.BlendState.IndependentBlendEnable = TRUE;
        for (int k = 0; k < 3; ++k) {
            d.BlendState.RenderTarget[k].RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
        }
        d.SampleMask = UINT_MAX;
        d.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
        d.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
        d.RasterizerState.DepthClipEnable = TRUE;
        d.DepthStencilState.DepthEnable = TRUE;
        d.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ALL;
        d.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_LESS_EQUAL;
        d.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
        d.NumRenderTargets = 3;
        d.RTVFormats[0] = DXGI_FORMAT_R16G16B16A16_FLOAT;
        d.RTVFormats[1] = DXGI_FORMAT_R16G16_FLOAT;
        d.RTVFormats[2] = DXGI_FORMAT_R8_UNORM;
        d.DSVFormat = DXGI_FORMAT_D32_FLOAT;
        d.SampleDesc.Count = 1;
        return d;
    };

    auto make_pso = [&](const D3D12_GRAPHICS_PIPELINE_STATE_DESC& desc, ComPtr<ID3D12PipelineState>& dst, const char* name) {
        HRESULT hr = dev.device()->CreateGraphicsPipelineState(&desc, IID_PPV_ARGS(&dst));
        if (FAILED(hr)) {
            out_error = hr_to_string(hr, name);
            return false;
        }
        return true;
    };

    const D3D12_INPUT_ELEMENT_DESC pbr_layout[] = {
        {"POSITION", 0, DXGI_FORMAT_R32G32B32_FLOAT, 0, 0, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
        {"NORMAL",   0, DXGI_FORMAT_R32G32B32_FLOAT, 0, 12, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
        {"COLOR",    0, DXGI_FORMAT_R32G32B32_FLOAT, 0, 24, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 0, DXGI_FORMAT_R32_FLOAT,       0, 36, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 1, DXGI_FORMAT_R32_FLOAT,       0, 40, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 2, DXGI_FORMAT_R32G32_FLOAT,    0, 44, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
    };
    const D3D12_INPUT_ELEMENT_DESC pos_only_layout[] = {
        {"POSITION", 0, DXGI_FORMAT_R32G32B32_FLOAT, 0, 0, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
    };
    const D3D12_INPUT_ELEMENT_DESC overlay_layout[] = {
        {"POSITION", 0, DXGI_FORMAT_R32G32B32_FLOAT,    0, 0,  D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
        {"COLOR",    0, DXGI_FORMAT_R32G32B32A32_FLOAT, 0, 12, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
    };

    /* Sky (Main 3-RT MRT + 1-RT Planar Water Reflection variant [FINAL-BUG-03]) */
    {
        auto d = base_mrt_desc();
        d.VS = {vs_fs->GetBufferPointer(), vs_fs->GetBufferSize()};
        d.PS = {ps_sky_b->GetBufferPointer(), ps_sky_b->GetBufferSize()};
        d.DepthStencilState.DepthEnable = FALSE;
        d.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
        if (!make_pso(d, pso_sky, "PSO_Sky")) return false;
        d.NumRenderTargets = 1;
        d.RTVFormats[1] = DXGI_FORMAT_UNKNOWN;
        d.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        if (!make_pso(d, pso_sky_refl, "PSO_SkyRefl")) return false;
        d.PS = {ps_sky_cube_uv_b->GetBufferPointer(), ps_sky_cube_uv_b->GetBufferSize()};
        d.DSVFormat = DXGI_FORMAT_UNKNOWN;
        if (!make_pso(d, pso_sky_cube_uv, "PSO_SkyCubeUV")) return false;
        d.PS = {ps_sky_publish->GetBufferPointer(), ps_sky_publish->GetBufferSize()};
        if (!make_pso(d, pso_sky_publish_face, "PSO_SkyPublishFace")) return false;
        d.PS = {ps_milky_way->GetBufferPointer(), ps_milky_way->GetBufferSize()};
        if (!make_pso(d, pso_milky_way, "PSO_MilkyWay")) return false;
    }
    {
        auto d = base_mrt_desc();
        d.VS = {vs_stars->GetBufferPointer(), vs_stars->GetBufferSize()};
        d.PS = {ps_stars->GetBufferPointer(), ps_stars->GetBufferSize()};
        d.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
        auto& blend = d.BlendState.RenderTarget[0];
        blend.BlendEnable = TRUE;
        blend.SrcBlend = blend.DestBlend = D3D12_BLEND_ONE;
        blend.BlendOp = D3D12_BLEND_OP_ADD;
        blend.SrcBlendAlpha = D3D12_BLEND_ZERO;
        blend.DestBlendAlpha = D3D12_BLEND_ONE;
        blend.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        d.BlendState.RenderTarget[1].RenderTargetWriteMask = 0;
        d.BlendState.RenderTarget[2].RenderTargetWriteMask = 0;
        if (!make_pso(d, pso_star_catalog, "PSO_StarCatalog")) return false;
        d.NumRenderTargets = 1;
        d.RTVFormats[1] = d.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        if (!make_pso(d, pso_star_catalog_refl, "PSO_StarCatalogReflection")) return false;
    }
    /* Shadow Depth */
    {
        auto d = base_mrt_desc();
        d.VS = {vs_sh->GetBufferPointer(), vs_sh->GetBufferSize()};
        d.InputLayout = {pbr_layout, _countof(pbr_layout)};
        d.NumRenderTargets = 0;
        d.RTVFormats[0] = d.RTVFormats[1] = d.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        // WebView's BasicShadowMap renders casters' back faces for front-sided materials.
        d.RasterizerState.CullMode = D3D12_CULL_MODE_FRONT;
        if (!make_pso(d, pso_shadow, "PSO_Shadow")) return false;
    }
    /* PBR Instanced (Main 3-RT MRT + 1-RT Planar Water Reflection variant [FINAL-BUG-03]) */
    {
        auto d = base_mrt_desc();
        d.VS = {vs_pbr_b->GetBufferPointer(), vs_pbr_b->GetBufferSize()};
        d.PS = {ps_pbr_b->GetBufferPointer(), ps_pbr_b->GetBufferSize()};
        d.InputLayout = {pbr_layout, _countof(pbr_layout)};
        if (!make_pso(d, pso_pbr, "PSO_PBR")) return false;
        auto visible = d;
        visible.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_EQUAL;
        visible.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
        visible.PS = {ps_pbr_visible_b->GetBufferPointer(), ps_pbr_visible_b->GetBufferSize()};
        if (!make_pso(visible, pso_pbr_visible, "PSO_PBRVisible")) return false;
        visible.NumRenderTargets = 1;
        visible.RTVFormats[1] = visible.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        if (!make_pso(visible, pso_pbr_visible_color, "PSO_PBRVisibleColor")) return false;

        d.NumRenderTargets = 1;
        d.RTVFormats[1] = DXGI_FORMAT_UNKNOWN;
        d.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        if (!make_pso(d, pso_pbr_refl, "PSO_PBRRefl")) return false;
        d.NumRenderTargets = 0;
        d.RTVFormats[0] = DXGI_FORMAT_UNKNOWN;
        d.VS = {vs_pbr_depth_b->GetBufferPointer(), vs_pbr_depth_b->GetBufferSize()};
        d.PS = {ps_pbr_depth_b->GetBufferPointer(), ps_pbr_depth_b->GetBufferSize()};
        if (!make_pso(d, pso_pbr_depth, "PSO_PBRDepth")) return false;

        /* #403 Translucent Blueprint Hologram PSOs (Front translucent + X-Ray occluded silhouette) */
        {
            auto bp = base_mrt_desc();
            bp.VS = {vs_pbr_b->GetBufferPointer(), vs_pbr_b->GetBufferSize()};
            bp.PS = {ps_blueprint_b->GetBufferPointer(), ps_blueprint_b->GetBufferSize()};
            bp.InputLayout = {pbr_layout, _countof(pbr_layout)};
            bp.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
            bp.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
            bp.BlendState.RenderTarget[1].RenderTargetWriteMask = 0;
            auto& rt0 = bp.BlendState.RenderTarget[0];
            rt0.BlendEnable = TRUE;
            rt0.SrcBlend = D3D12_BLEND_SRC_ALPHA;
            rt0.DestBlend = D3D12_BLEND_INV_SRC_ALPHA;
            rt0.BlendOp = D3D12_BLEND_OP_ADD;
            rt0.SrcBlendAlpha = D3D12_BLEND_ONE;
            // Scene alpha accumulates non-paintable coverage independently of RGB opacity.
            rt0.DestBlendAlpha = D3D12_BLEND_ONE;
            rt0.BlendOpAlpha = D3D12_BLEND_OP_ADD;
            auto& rt2 = bp.BlendState.RenderTarget[2];
            rt2.BlendEnable = TRUE;
            rt2.SrcBlend = rt2.DestBlend = D3D12_BLEND_ONE;
            rt2.SrcBlendAlpha = rt2.DestBlendAlpha = D3D12_BLEND_ONE;
            rt2.BlendOp = rt2.BlendOpAlpha = D3D12_BLEND_OP_MAX;
            if (!make_pso(bp, pso_pbr_blueprint, "PSO_PBRBlueprint")) return false;

            auto bpc = bp;
            bpc.NumRenderTargets = 1;
            bpc.RTVFormats[1] = bpc.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
            bpc.BlendState.IndependentBlendEnable = FALSE;
            if (!make_pso(bpc, pso_pbr_blueprint_color, "PSO_PBRBlueprintColor")) return false;

            auto bpx = bp;
            bpx.PS = {ps_blueprint_xray_b->GetBufferPointer(), ps_blueprint_xray_b->GetBufferSize()};
            bpx.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_GREATER;
            if (!make_pso(bpx, pso_pbr_blueprint_xray, "PSO_PBRBlueprintXRay")) return false;

            auto bpxc = bpx;
            bpxc.NumRenderTargets = 1;
            bpxc.RTVFormats[1] = bpxc.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
            bpxc.BlendState.IndependentBlendEnable = FALSE;
            if (!make_pso(bpxc, pso_pbr_blueprint_xray_color, "PSO_PBRBlueprintXRayColor")) return false;
        }

        auto make_scene_pbr_variants = [&](bool double_sided,
                                           ComPtr<ID3D12PipelineState>& main_pso,
                                           ComPtr<ID3D12PipelineState>& color_pso,
                                           ComPtr<ID3D12PipelineState>& refl_pso,
                                           ComPtr<ID3D12PipelineState>& depth_pso,
                                           ComPtr<ID3D12PipelineState>& vis_pso,
                                           ComPtr<ID3D12PipelineState>& vis_color_pso,
                                           ComPtr<ID3D12PipelineState>& blend_pso,
                                           ComPtr<ID3D12PipelineState>& blend_color_pso,
                                           ComPtr<ID3D12PipelineState>& blend_refl_pso,
                                           const char* tag) -> bool {
            const auto cull = double_sided ? D3D12_CULL_MODE_NONE : D3D12_CULL_MODE_BACK;
            auto s = base_mrt_desc();
            s.VS = {vs_pbr_b->GetBufferPointer(), vs_pbr_b->GetBufferSize()};
            s.PS = {ps_pbr_b->GetBufferPointer(), ps_pbr_b->GetBufferSize()};
            s.InputLayout = {pbr_layout, _countof(pbr_layout)};
            s.RasterizerState.FrontCounterClockwise = TRUE;
            s.RasterizerState.CullMode = cull;
            if (!make_pso(s, main_pso, tag)) return false;

            auto col = s;
            col.NumRenderTargets = 1;
            col.RTVFormats[1] = col.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
            if (!make_pso(col, color_pso, tag)) return false;

            auto v = s;
            v.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_EQUAL;
            v.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
            v.PS = {ps_pbr_visible_b->GetBufferPointer(), ps_pbr_visible_b->GetBufferSize()};
            if (!make_pso(v, vis_pso, tag)) return false;
            v.NumRenderTargets = 1;
            v.RTVFormats[1] = v.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
            if (!make_pso(v, vis_color_pso, tag)) return false;

            auto dp = s;
            dp.NumRenderTargets = 0;
            dp.RTVFormats[0] = dp.RTVFormats[1] = dp.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
            dp.VS = {vs_pbr_depth_b->GetBufferPointer(), vs_pbr_depth_b->GetBufferSize()};
            dp.PS = {ps_pbr_depth_b->GetBufferPointer(), ps_pbr_depth_b->GetBufferSize()};
            if (!make_pso(dp, depth_pso, tag)) return false;

            auto b = s;
            b.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
            b.BlendState.RenderTarget[1].RenderTargetWriteMask = 0;
            auto& rt0 = b.BlendState.RenderTarget[0];
            rt0.BlendEnable = TRUE;
            rt0.SrcBlend = D3D12_BLEND_SRC_ALPHA;
            rt0.DestBlend = D3D12_BLEND_INV_SRC_ALPHA;
            rt0.BlendOp = D3D12_BLEND_OP_ADD;
            rt0.SrcBlendAlpha = D3D12_BLEND_ONE;
            rt0.DestBlendAlpha = D3D12_BLEND_ONE;
            rt0.BlendOpAlpha = D3D12_BLEND_OP_ADD;
            auto& rt2 = b.BlendState.RenderTarget[2];
            rt2.BlendEnable = TRUE;
            rt2.SrcBlend = rt2.DestBlend = D3D12_BLEND_ONE;
            rt2.SrcBlendAlpha = rt2.DestBlendAlpha = D3D12_BLEND_ONE;
            rt2.BlendOp = rt2.BlendOpAlpha = D3D12_BLEND_OP_MAX;
            if (!make_pso(b, blend_pso, tag)) return false;

            auto bc = b;
            bc.NumRenderTargets = 1;
            bc.RTVFormats[1] = bc.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
            bc.BlendState.IndependentBlendEnable = FALSE;
            if (!make_pso(bc, blend_color_pso, tag)) return false;

            /* Mirror reflection reverses triangle winding, so flip FrontCounterClockwise to keep frontFacing consistent. */
            auto r = s;
            r.NumRenderTargets = 1;
            r.RTVFormats[1] = r.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
            r.RasterizerState.FrontCounterClockwise = FALSE;
            if (!make_pso(r, refl_pso, tag)) return false;

            auto br = bc;
            br.RasterizerState.FrontCounterClockwise = FALSE;
            return make_pso(br, blend_refl_pso, tag);
        };
        if (!make_scene_pbr_variants(
                false, pso_scene_pbr_cull, pso_scene_pbr_cull_color, pso_scene_pbr_cull_refl, pso_scene_pbr_cull_depth,
                pso_scene_pbr_cull_visible, pso_scene_pbr_cull_visible_color,
                pso_scene_pbr_blend_cull, pso_scene_pbr_blend_cull_color, pso_scene_pbr_blend_cull_refl, "PSO_ScenePBRCull") ||
            !make_scene_pbr_variants(
                true, pso_scene_pbr_double, pso_scene_pbr_double_color, pso_scene_pbr_double_refl, pso_scene_pbr_double_depth,
                pso_scene_pbr_double_visible, pso_scene_pbr_double_visible_color,
                pso_scene_pbr_blend_double, pso_scene_pbr_blend_double_color, pso_scene_pbr_blend_double_refl, "PSO_ScenePBRDouble")) {
            return false;
        }
    }
    /* Ocean Water Surface */
    {
        auto d = base_mrt_desc();
        d.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
        d.VS = {vs_oc->GetBufferPointer(), vs_oc->GetBufferSize()};
        d.PS = {ps_oc->GetBufferPointer(), ps_oc->GetBufferSize()};
        d.InputLayout = {pos_only_layout, _countof(pos_only_layout)};
        if (!make_pso(d, pso_ocean, "PSO_Ocean")) return false;
        d.NumRenderTargets = 1;
        d.RTVFormats[1] = d.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        if (!make_pso(d, pso_ocean_color, "PSO_OceanColor")) return false;
    }
    /* Water Jets (Additive HDR color + Premultiplied Alpha variant for Mode 1 vector-ink / mist screens; writes real RT1 motion vectors + calibrated RT2 Reactive Mask) */
    {
        auto d = base_mrt_desc();
        d.VS = {vs_wj->GetBufferPointer(), vs_wj->GetBufferSize()};
        d.PS = {ps_wj->GetBufferPointer(), ps_wj->GetBufferSize()};
        d.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
        d.BlendState.RenderTarget[1].RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL; /* Write real curr_clip-prev_clip water jet velocity vectors for XeSS! */
        auto& rt0 = d.BlendState.RenderTarget[0];
        rt0.BlendEnable = TRUE;
        rt0.SrcBlend = D3D12_BLEND_ONE;
        rt0.DestBlend = D3D12_BLEND_ONE;
        rt0.BlendOp = D3D12_BLEND_OP_ADD;
        rt0.SrcBlendAlpha = D3D12_BLEND_ONE;
        rt0.DestBlendAlpha = D3D12_BLEND_ONE;
        rt0.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        auto& rt2 = d.BlendState.RenderTarget[2];
        rt2.BlendEnable = TRUE;
        rt2.SrcBlend = D3D12_BLEND_ONE;
        rt2.DestBlend = D3D12_BLEND_ONE;
        rt2.BlendOp = D3D12_BLEND_OP_MAX;
        rt2.SrcBlendAlpha = D3D12_BLEND_ONE;
        rt2.DestBlendAlpha = D3D12_BLEND_ONE;
        rt2.BlendOpAlpha = D3D12_BLEND_OP_MAX;
        if (!make_pso(d, pso_water_jets, "PSO_WaterJets")) return false;
        const auto billboard_vs = d.VS;
        /* Tiny overlapping additive droplet particles rely on calibrated RT2 reactive mask without thrashing RT1 motion bandwidth. */
        d.BlendState.RenderTarget[1].RenderTargetWriteMask = 0;
        d.VS = {vs_water_particles->GetBufferPointer(), vs_water_particles->GetBufferSize()};
        if (!make_pso(d, pso_water_particles, "PSO_WaterParticles")) return false;
        d.VS = {vs_water_particles_compact->GetBufferPointer(), vs_water_particles_compact->GetBufferSize()};
        if (!make_pso(d, pso_water_particles_compact, "PSO_WaterParticlesCompact")) return false;

        /* Premultiplied alpha variant (SRC=ONE, DEST=INV_SRC_ALPHA) for Mode 1 vector-ink jets & atomized mist screens */
        auto dp = d;
        dp.BlendState.RenderTarget[1].RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
        dp.BlendState.RenderTarget[0].SrcBlend = D3D12_BLEND_ONE;
        dp.BlendState.RenderTarget[0].DestBlend = D3D12_BLEND_INV_SRC_ALPHA;
        dp.BlendState.RenderTarget[0].SrcBlendAlpha = D3D12_BLEND_ONE;
        dp.BlendState.RenderTarget[0].DestBlendAlpha = D3D12_BLEND_ONE;
        dp.VS = billboard_vs;
        if (!make_pso(dp, pso_water_jets_premul, "PSO_WaterJetsPremul")) return false;
        dp.BlendState.RenderTarget[1].RenderTargetWriteMask = 0;
        dp.VS = {vs_water_particles->GetBufferPointer(), vs_water_particles->GetBufferSize()};
        if (!make_pso(dp, pso_water_particles_premul, "PSO_WaterParticlesPremul")) return false;
        dp.VS = {vs_water_particles_compact->GetBufferPointer(), vs_water_particles_compact->GetBufferSize()};
        if (!make_pso(dp, pso_water_particles_compact_premul, "PSO_WaterParticlesCompactPremul")) return false;
        dp.NumRenderTargets = 1;
        dp.RTVFormats[1] = DXGI_FORMAT_UNKNOWN;
        dp.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        dp.BlendState.IndependentBlendEnable = FALSE;
        if (!make_pso(dp, pso_water_particles_compact_premul_refl, "PSO_WaterParticlesCompactPremulRefl")) return false;
        dp.VS = {vs_water_particles->GetBufferPointer(), vs_water_particles->GetBufferSize()};
        if (!make_pso(dp, pso_water_particles_premul_refl, "PSO_WaterParticlesPremulRefl")) return false;
        dp.VS = billboard_vs;
        if (!make_pso(dp, pso_water_jets_premul_refl, "PSO_WaterJetsPremulRefl")) return false;

        d.NumRenderTargets = 1;
        d.RTVFormats[1] = DXGI_FORMAT_UNKNOWN;
        d.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        d.BlendState.IndependentBlendEnable = FALSE;
        if (!make_pso(d, pso_water_particles_compact_refl, "PSO_WaterParticlesCompactRefl")) return false;
        d.VS = {vs_water_particles->GetBufferPointer(), vs_water_particles->GetBufferSize()};
        if (!make_pso(d, pso_water_particles_refl, "PSO_WaterParticlesRefl")) return false;
        d.VS = billboard_vs;
        if (!make_pso(d, pso_water_jets_refl, "PSO_WaterJetsRefl")) return false;

        auto make_cs_pso = [&](ComPtr<ID3DBlob>& blob, ComPtr<ID3D12PipelineState>& out_pso, const char* tag) {
            D3D12_COMPUTE_PIPELINE_STATE_DESC cd{};
            cd.pRootSignature = water_cull_root_sig.Get();
            cd.CS = {blob->GetBufferPointer(), blob->GetBufferSize()};
            HRESULT hr = dev.device()->CreateComputePipelineState(&cd, IID_PPV_ARGS(&out_pso));
            if (FAILED(hr)) {
                out_error = hr_to_string(hr, tag);
                return false;
            }
            return true;
        };
        if (!make_cs_pso(cs_water_reset, pso_water_particles_reset, "PSO_WaterParticlesReset") ||
            !make_cs_pso(cs_water_cull, pso_water_particles_cull, "PSO_WaterParticlesCull")) {
            return false;
        }
    }
    /* Landing foam and spray use the original normal alpha blend. */
    {
        auto d = base_mrt_desc();
        d.VS = {vs_wc->GetBufferPointer(), vs_wc->GetBufferSize()};
        d.PS = {ps_wc->GetBufferPointer(), ps_wc->GetBufferSize()};
        d.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
        d.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
        d.BlendState.RenderTarget[1].RenderTargetWriteMask = 0;
        auto& color = d.BlendState.RenderTarget[0];
        color.BlendEnable = TRUE;
        color.SrcBlend = D3D12_BLEND_SRC_ALPHA;
        color.DestBlend = D3D12_BLEND_INV_SRC_ALPHA;
        color.BlendOp = D3D12_BLEND_OP_ADD;
        color.SrcBlendAlpha = D3D12_BLEND_ONE;
        color.DestBlendAlpha = D3D12_BLEND_ONE;
        color.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        auto& reactive = d.BlendState.RenderTarget[2];
        reactive.BlendEnable = TRUE;
        reactive.SrcBlend = reactive.DestBlend = D3D12_BLEND_ONE;
        reactive.SrcBlendAlpha = reactive.DestBlendAlpha = D3D12_BLEND_ONE;
        reactive.BlendOp = reactive.BlendOpAlpha = D3D12_BLEND_OP_MAX;
        if (!make_pso(d, pso_water_contact, "PSO_WaterContact")) return false;
        d.NumRenderTargets = 1;
        d.RTVFormats[1] = DXGI_FORMAT_UNKNOWN;
        d.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        d.BlendState.IndependentBlendEnable = FALSE;
        if (!make_pso(d, pso_water_contact_refl, "PSO_WaterContactRefl")) return false;
    }
    /* FX Alpha (Mist / AirShooter vapour) and additive flame preserve RT1 motion vectors. */
    {
        auto d = base_mrt_desc();
        d.VS = {vs_fx_b->GetBufferPointer(), vs_fx_b->GetBufferSize()};
        d.PS = {ps_fx_b->GetBufferPointer(), ps_fx_b->GetBufferSize()};
        d.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
        d.BlendState.RenderTarget[1].RenderTargetWriteMask = 0; /* Preserve opaque/water motion vectors */
        auto& rt0 = d.BlendState.RenderTarget[0];
        rt0.BlendEnable = TRUE;
        rt0.SrcBlend = D3D12_BLEND_SRC_ALPHA;
        rt0.DestBlend = D3D12_BLEND_INV_SRC_ALPHA;
        rt0.BlendOp = D3D12_BLEND_OP_ADD;
        rt0.SrcBlendAlpha = D3D12_BLEND_ONE;
        rt0.DestBlendAlpha = D3D12_BLEND_ONE;
        rt0.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        auto& rt2 = d.BlendState.RenderTarget[2];
        rt2.BlendEnable = TRUE;
        rt2.SrcBlend = D3D12_BLEND_ONE;
        rt2.DestBlend = D3D12_BLEND_ONE;
        rt2.BlendOp = D3D12_BLEND_OP_MAX;
        rt2.SrcBlendAlpha = D3D12_BLEND_ONE;
        rt2.DestBlendAlpha = D3D12_BLEND_ONE;
        rt2.BlendOpAlpha = D3D12_BLEND_OP_MAX;
        if (!make_pso(d, pso_fx_alpha, "PSO_FxAlpha")) return false;
        auto capture = d;
        capture.NumRenderTargets = 1;
        capture.RTVFormats[1] = capture.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        capture.BlendState.IndependentBlendEnable = FALSE;
        if (!make_pso(capture, pso_fx_alpha_refl, "PSO_FxAlphaRefl")) return false;

        // Three AdditiveBlending uses SRC_ALPHA, ONE for RGB even though the fragment already applies alpha.
        rt0.DestBlend = D3D12_BLEND_ONE;
        rt0.DestBlendAlpha = D3D12_BLEND_ONE;
        if (!make_pso(d, pso_fx_additive, "PSO_FxAdditive")) return false;
        capture.BlendState.RenderTarget[0] = rt0;
        if (!make_pso(capture, pso_fx_additive_refl, "PSO_FxAdditiveRefl")) return false;

        rt0.SrcBlend = D3D12_BLEND_ONE;
        rt0.DestBlend = D3D12_BLEND_INV_SRC_ALPHA;
        rt0.SrcBlendAlpha = D3D12_BLEND_ZERO;
        rt0.DestBlendAlpha = D3D12_BLEND_ONE;
        d.PS = {ps_fx_gas_b->GetBufferPointer(), ps_fx_gas_b->GetBufferSize()};
        if (!make_pso(d, pso_fx_gas, "PSO_FxGas")) return false;

        capture.PS = d.PS;
        capture.BlendState.RenderTarget[0] = rt0;
        if (!make_pso(capture, pso_fx_gas_refl, "PSO_FxGasRefl")) return false;
    }
    /* Transparent Perforated Video Wall (Double-sided, alpha/chroma cutout + smooth mesh blend) */
    {
        auto d = base_mrt_desc();
        d.VS = {vs_pbr_b->GetBufferPointer(), vs_pbr_b->GetBufferSize()};
        d.PS = {ps_video_wall_b->GetBufferPointer(), ps_video_wall_b->GetBufferSize()};
        d.InputLayout = {pbr_layout, _countof(pbr_layout)};
        d.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
        auto& rt0 = d.BlendState.RenderTarget[0];
        rt0.BlendEnable = TRUE;
        rt0.SrcBlend = D3D12_BLEND_SRC_ALPHA;
        rt0.DestBlend = D3D12_BLEND_INV_SRC_ALPHA;
        rt0.BlendOp = D3D12_BLEND_OP_ADD;
        rt0.SrcBlendAlpha = D3D12_BLEND_ONE;
        rt0.DestBlendAlpha = D3D12_BLEND_ONE;
        rt0.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        if (!make_pso(d, pso_video_wall, "PSO_VideoWall")) return false;
        d.NumRenderTargets = 1;
        d.RTVFormats[1] = d.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        if (!make_pso(d, pso_video_wall_refl, "PSO_VideoWallRefl")) return false;
        d.NumRenderTargets = 0;
        d.RTVFormats[0] = DXGI_FORMAT_UNKNOWN;
        d.PS = {ps_video_wall_depth_b->GetBufferPointer(), ps_video_wall_depth_b->GetBufferSize()};
        if (!make_pso(d, pso_video_wall_depth, "PSO_VideoWallDepth")) return false;
    }
    /* Firework HDR Trails & Laser Virtual Segments (Additive HDR, preserve RT1 motion, RT2 reactive max) */
    {
        auto d = base_mrt_desc();
        d.VS = {vs_visual_segment_b->GetBufferPointer(), vs_visual_segment_b->GetBufferSize()};
        d.PS = {ps_visual_segment_b->GetBufferPointer(), ps_visual_segment_b->GetBufferSize()};
        d.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
        d.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
        d.BlendState.RenderTarget[1].RenderTargetWriteMask = 0;
        auto& rt0 = d.BlendState.RenderTarget[0];
        rt0.BlendEnable = TRUE;
        rt0.SrcBlend = D3D12_BLEND_ONE;
        rt0.DestBlend = D3D12_BLEND_ONE;
        rt0.BlendOp = D3D12_BLEND_OP_ADD;
        rt0.SrcBlendAlpha = D3D12_BLEND_ONE;
        rt0.DestBlendAlpha = D3D12_BLEND_ONE;
        rt0.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        auto& rt2 = d.BlendState.RenderTarget[2];
        rt2.BlendEnable = TRUE;
        rt2.SrcBlend = rt2.DestBlend = D3D12_BLEND_ONE;
        rt2.SrcBlendAlpha = rt2.DestBlendAlpha = D3D12_BLEND_ONE;
        rt2.BlendOp = rt2.BlendOpAlpha = D3D12_BLEND_OP_MAX;
        if (!make_pso(d, pso_visual_segment, "PSO_VisualSegment")) return false;
        d.NumRenderTargets = 1;
        d.RTVFormats[1] = d.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        d.BlendState.IndependentBlendEnable = FALSE;
        if (!make_pso(d, pso_visual_segment_refl, "PSO_VisualSegmentRefl")) return false;
    }
    /* Volumetric Laser Fan/Cone Haze Beams (Depth-tested against 3D models/walls, additive HDR) */
    {
        auto d = base_mrt_desc();
        d.VS = {vs_laser_fan_b->GetBufferPointer(), vs_laser_fan_b->GetBufferSize()};
        d.PS = {ps_laser_fan_b->GetBufferPointer(), ps_laser_fan_b->GetBufferSize()};
        d.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
        d.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
        d.BlendState.RenderTarget[1].RenderTargetWriteMask = 0;
        auto& rt0 = d.BlendState.RenderTarget[0];
        rt0.BlendEnable = TRUE;
        rt0.SrcBlend = D3D12_BLEND_ONE;
        rt0.DestBlend = D3D12_BLEND_ONE;
        rt0.BlendOp = D3D12_BLEND_OP_ADD;
        rt0.SrcBlendAlpha = D3D12_BLEND_ONE;
        rt0.DestBlendAlpha = D3D12_BLEND_ONE;
        rt0.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        auto& rt2 = d.BlendState.RenderTarget[2];
        rt2.BlendEnable = TRUE;
        rt2.SrcBlend = rt2.DestBlend = D3D12_BLEND_ONE;
        rt2.SrcBlendAlpha = rt2.DestBlendAlpha = D3D12_BLEND_ONE;
        rt2.BlendOp = rt2.BlendOpAlpha = D3D12_BLEND_OP_MAX;
        if (!make_pso(d, pso_laser_fan, "PSO_LaserFan")) return false;
        d.NumRenderTargets = 1;
        d.RTVFormats[1] = d.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        d.BlendState.IndependentBlendEnable = FALSE;
        if (!make_pso(d, pso_laser_fan_refl, "PSO_LaserFanRefl")) return false;
    }
    /* Volumetric Video Projector Haze Beams */
    {
        auto d = base_mrt_desc();
        d.VS = {vs_projector_beam_b->GetBufferPointer(), vs_projector_beam_b->GetBufferSize()};
        d.PS = {ps_projector_beam_b->GetBufferPointer(), ps_projector_beam_b->GetBufferSize()};
        d.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
        d.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
        d.BlendState.RenderTarget[1].RenderTargetWriteMask = 0;
        auto& rt0 = d.BlendState.RenderTarget[0];
        rt0.BlendEnable = TRUE;
        rt0.SrcBlend = rt0.DestBlend = D3D12_BLEND_ONE;
        rt0.BlendOp = rt0.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        rt0.SrcBlendAlpha = rt0.DestBlendAlpha = D3D12_BLEND_ONE;
        auto& rt2 = d.BlendState.RenderTarget[2];
        rt2.BlendEnable = TRUE;
        rt2.SrcBlend = rt2.DestBlend = D3D12_BLEND_ONE;
        rt2.SrcBlendAlpha = rt2.DestBlendAlpha = D3D12_BLEND_ONE;
        rt2.BlendOp = rt2.BlendOpAlpha = D3D12_BLEND_OP_MAX;
        if (!make_pso(d, pso_projector_beam, "PSO_ProjectorBeam")) return false;
        d.NumRenderTargets = 1;
        d.RTVFormats[1] = d.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        d.BlendState.IndependentBlendEnable = FALSE;
        if (!make_pso(d, pso_projector_beam_refl, "PSO_ProjectorBeamRefl")) return false;
    }
    /* 3D Quadcopter Drone Mesh + Underbody RGBW LED Dome */
    {
        auto d = base_mrt_desc();
        d.VS = {vs_pbr_b->GetBufferPointer(), vs_pbr_b->GetBufferSize()};
        d.PS = {ps_drone_mesh_b->GetBufferPointer(), ps_drone_mesh_b->GetBufferSize()};
        d.InputLayout = {pbr_layout, _countof(pbr_layout)};
        d.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
        if (!make_pso(d, pso_drone_mesh, "PSO_DroneMesh")) return false;
        d.NumRenderTargets = 1;
        d.RTVFormats[1] = d.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        if (!make_pso(d, pso_drone_mesh_refl, "PSO_DroneMeshRefl")) return false;
    }
    /* Laser Projector Aperture Star Glare */
    {
        auto d = base_mrt_desc();
        d.VS = {vs_laser_aperture_b->GetBufferPointer(), vs_laser_aperture_b->GetBufferSize()};
        d.PS = {ps_laser_aperture_b->GetBufferPointer(), ps_laser_aperture_b->GetBufferSize()};
        d.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
        d.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
        d.BlendState.RenderTarget[1].RenderTargetWriteMask = 0;
        auto& rt0 = d.BlendState.RenderTarget[0];
        rt0.BlendEnable = TRUE;
        rt0.SrcBlend = rt0.DestBlend = D3D12_BLEND_ONE;
        rt0.BlendOp = rt0.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        rt0.SrcBlendAlpha = rt0.DestBlendAlpha = D3D12_BLEND_ONE;
        auto& rt2 = d.BlendState.RenderTarget[2];
        rt2.BlendEnable = TRUE;
        rt2.SrcBlend = rt2.DestBlend = D3D12_BLEND_ONE;
        rt2.SrcBlendAlpha = rt2.DestBlendAlpha = D3D12_BLEND_ONE;
        rt2.BlendOp = rt2.BlendOpAlpha = D3D12_BLEND_OP_MAX;
        if (!make_pso(d, pso_laser_aperture, "PSO_LaserAperture")) return false;
        d.NumRenderTargets = 1;
        d.RTVFormats[1] = d.RTVFormats[2] = DXGI_FORMAT_UNKNOWN;
        d.BlendState.IndependentBlendEnable = FALSE;
        if (!make_pso(d, pso_laser_aperture_refl, "PSO_LaserApertureRefl")) return false;
    }

    auto post_desc = [&](const ComPtr<ID3DBlob>& ps, DXGI_FORMAT fmt) {
        D3D12_GRAPHICS_PIPELINE_STATE_DESC d{};
        d.pRootSignature = post_root_sig.Get();
        d.VS = {vs_post_b->GetBufferPointer(), vs_post_b->GetBufferSize()};
        if (ps) d.PS = {ps->GetBufferPointer(), ps->GetBufferSize()};
        d.BlendState.RenderTarget[0].RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
        d.SampleMask = UINT_MAX;
        d.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
        d.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
        d.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
        d.NumRenderTargets = 1;
        d.RTVFormats[0] = fmt;
        d.SampleDesc.Count = 1;
        return d;
    };

    auto volume_desc = post_desc({}, DXGI_FORMAT_R16G16B16A16_FLOAT);
    volume_desc.RasterizerState.CullMode = D3D12_CULL_MODE_FRONT;
    auto& volume_blend = volume_desc.BlendState.RenderTarget[0];
    volume_blend.BlendEnable = TRUE;
    volume_blend.SrcBlend = D3D12_BLEND_ONE;
    volume_blend.DestBlend = D3D12_BLEND_ONE;
    volume_blend.BlendOp = D3D12_BLEND_OP_ADD;
    volume_blend.SrcBlendAlpha = D3D12_BLEND_ONE;
    volume_blend.DestBlendAlpha = D3D12_BLEND_ONE;
    volume_blend.BlendOpAlpha = D3D12_BLEND_OP_ADD;
#ifdef E3D_DX12_OFFLINE_VOLUME
    if (!probe.force_legacy) {
        D3D12_FEATURE_DATA_SHADER_MODEL model{D3D_SHADER_MODEL_6_0};
        probe.dxil_hr = dev.device()->CheckFeatureSupport(D3D12_FEATURE_SHADER_MODEL, &model, sizeof(model));
        if (SUCCEEDED(probe.dxil_hr) && model.HighestShaderModel >= D3D_SHADER_MODEL_6_0) {
            volume_desc.VS = {offline_volume::vs_volumetric, sizeof(offline_volume::vs_volumetric)};
            auto create_volume_dxil = [&](const D3D12_SHADER_BYTECODE& ps, const char* mode) {
                volume_desc.PS = ps;
                probe.dxil_hr = dev.device()->CreateGraphicsPipelineState(&volume_desc, IID_PPV_ARGS(&pso_volumetric));
                if (SUCCEEDED(probe.dxil_hr)) probe.volume_mode = mode;
                else pso_volumetric.Reset();
            };
            if (!probe.baseline_volume) {
                D3D12_FEATURE_DATA_FORMAT_SUPPORT format{DXGI_FORMAT_R32_FLOAT};
                if (SUCCEEDED(dev.device()->CheckFeatureSupport(D3D12_FEATURE_FORMAT_SUPPORT, &format, sizeof(format))) &&
                    (format.Support1 & D3D12_FORMAT_SUPPORT1_SHADER_GATHER)) {
                    create_volume_dxil({offline_volume::ps_volumetric_gather, sizeof(offline_volume::ps_volumetric_gather)},
                                       "dxil_gather");
                }
            }
            if (!pso_volumetric) {
                create_volume_dxil({offline_volume::ps_volumetric, sizeof(offline_volume::ps_volumetric)}, "dxil");
            }
        }
    }
#endif
    if (!pso_volumetric) {
        ComPtr<ID3DBlob> vs, ps;
        if (!compile_hlsl(post_src.c_str(), "vs_volumetric", "vs_5_1", vs, out_error) ||
            !compile_hlsl(post_src.c_str(), "ps_volumetric", "ps_5_1", ps, out_error)) {
            return false;
        }
        volume_desc.VS = {vs->GetBufferPointer(), vs->GetBufferSize()};
        volume_desc.PS = {ps->GetBufferPointer(), ps->GetBufferSize()};
        if (!make_pso(volume_desc, pso_volumetric, "PSO_Volumetric")) return false;
        probe.volume_mode = "dxbc";
    }
    if (!make_pso(post_desc(ps_painter_rays, DXGI_FORMAT_R16_FLOAT), pso_painter_sunrays, "PSO_PainterSunrays") ||
        !make_pso(post_desc(ps_bp, DXGI_FORMAT_R16G16B16A16_FLOAT), pso_bloom_prefilter, "PSO_BloomPrefilter") ||
        !make_pso(post_desc(ps_bb, DXGI_FORMAT_R16G16B16A16_FLOAT), pso_bloom_blur, "PSO_BloomBlur") ||
        !make_pso(post_desc(ps_bc, DXGI_FORMAT_R16G16B16A16_FLOAT), pso_bloom_composite, "PSO_BloomComposite") ||
        !make_pso(post_desc(ps_easu, DXGI_FORMAT_R16G16B16A16_FLOAT), pso_fsr_easu, "PSO_FsrEasu") ||
        !make_pso(post_desc(ps_rcas, DXGI_FORMAT_R16G16B16A16_FLOAT), pso_fsr_rcas, "PSO_FsrRcas") ||
        !make_pso(post_desc(ps_easu, DXGI_FORMAT_R8G8B8A8_UNORM), pso_fsr_easu_sdr, "PSO_FsrEasuSdr") ||
        !make_pso(post_desc(ps_rcas, DXGI_FORMAT_R8G8B8A8_UNORM), pso_fsr_rcas_sdr, "PSO_FsrRcasSdr") ||
        !make_pso(post_desc(ps_tm, DXGI_FORMAT_R8G8B8A8_UNORM), pso_tonemap_sdr, "PSO_TonemapSdr") ||
        !make_pso(post_desc(ps_tm, DXGI_FORMAT_R16G16B16A16_FLOAT), pso_tonemap_hdr, "PSO_TonemapHdr")) {
        return false;
    }
    {
        auto ls = post_desc(ps_laser_surface_b, DXGI_FORMAT_R16G16B16A16_FLOAT);
        ls.VS = {vs_laser_surface_b->GetBufferPointer(), vs_laser_surface_b->GetBufferSize()};
        auto& lsb = ls.BlendState.RenderTarget[0];
        lsb.BlendEnable = TRUE;
        lsb.SrcBlend = lsb.DestBlend = D3D12_BLEND_ONE;
        lsb.BlendOp = lsb.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        lsb.SrcBlendAlpha = lsb.DestBlendAlpha = D3D12_BLEND_ONE;
        if (!make_pso(ls, pso_laser_surface, "PSO_LaserSurface")) return false;
    }

    ComPtr<ID3DBlob> ps_hdr_pq;
    std::string optional_shader_error;
    if (compile_hlsl(post_src.c_str(), "ps_export_hdr_pq", "ps_5_1", ps_hdr_pq, optional_shader_error)) {
        const auto desc = post_desc(ps_hdr_pq, DXGI_FORMAT_R10G10B10A2_UNORM);
        dev.device()->CreateGraphicsPipelineState(&desc, IID_PPV_ARGS(&pso_export_hdr_pq));
    }
    if (compile_hlsl(post_src.c_str(), "ps_preview_hdr_pq", "ps_5_1", ps_hdr_pq, optional_shader_error)) {
        const auto desc = post_desc(ps_hdr_pq, DXGI_FORMAT_R10G10B10A2_UNORM);
        dev.device()->CreateGraphicsPipelineState(&desc, IID_PPV_ARGS(&pso_preview_hdr_pq));
    }

    auto overlay_desc = [&](ComPtr<ID3DBlob>& vs, DXGI_FORMAT fmt, D3D12_PRIMITIVE_TOPOLOGY_TYPE topo) {
        D3D12_GRAPHICS_PIPELINE_STATE_DESC d{};
        d.pRootSignature = post_root_sig.Get();
        d.VS = {vs->GetBufferPointer(), vs->GetBufferSize()};
        d.PS = {ps_ov->GetBufferPointer(), ps_ov->GetBufferSize()};
        d.InputLayout = {overlay_layout, _countof(overlay_layout)};
        auto& rt0 = d.BlendState.RenderTarget[0];
        rt0.BlendEnable = TRUE;
        rt0.SrcBlend = D3D12_BLEND_SRC_ALPHA;
        rt0.DestBlend = D3D12_BLEND_INV_SRC_ALPHA;
        rt0.BlendOp = D3D12_BLEND_OP_ADD;
        rt0.SrcBlendAlpha = D3D12_BLEND_ONE;
        rt0.DestBlendAlpha = D3D12_BLEND_INV_SRC_ALPHA;
        rt0.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        rt0.RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
        d.SampleMask = UINT_MAX;
        d.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
        d.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
        d.PrimitiveTopologyType = topo;
        d.NumRenderTargets = 1;
        d.RTVFormats[0] = fmt;
        d.SampleDesc.Count = 1;
        return d;
    };

    if (!make_pso(overlay_desc(vs_o3, DXGI_FORMAT_R8G8B8A8_UNORM, D3D12_PRIMITIVE_TOPOLOGY_TYPE_LINE), pso_overlay_3d_sdr, "PSO_Overlay3dSdr") ||
        !make_pso(overlay_desc(vs_o3, DXGI_FORMAT_R16G16B16A16_FLOAT, D3D12_PRIMITIVE_TOPOLOGY_TYPE_LINE), pso_overlay_3d_hdr, "PSO_Overlay3dHdr") ||
        !make_pso(overlay_desc(vs_o2, DXGI_FORMAT_R8G8B8A8_UNORM, D3D12_PRIMITIVE_TOPOLOGY_TYPE_LINE), pso_overlay_2d_sdr, "PSO_Overlay2dSdr") ||
        !make_pso(overlay_desc(vs_o2, DXGI_FORMAT_R16G16B16A16_FLOAT, D3D12_PRIMITIVE_TOPOLOGY_TYPE_LINE), pso_overlay_2d_hdr, "PSO_Overlay2dHdr")) {
        return false;
    }

    probe.completed = true;
    return true;
}

void ShaderPipelineSet::shutdown() {
    pso_overlay_2d_hdr.Reset();
    pso_overlay_2d_sdr.Reset();
    pso_overlay_3d_hdr.Reset();
    pso_overlay_3d_sdr.Reset();
    pso_export_hdr_pq.Reset();
    pso_preview_hdr_pq.Reset();
    pso_tonemap_hdr.Reset();
    pso_tonemap_sdr.Reset();
    pso_fsr_rcas.Reset();
    pso_fsr_easu.Reset();
    pso_fsr_rcas_sdr.Reset();
    pso_fsr_easu_sdr.Reset();
    pso_bloom_composite.Reset();
    pso_bloom_blur.Reset();
    pso_bloom_prefilter.Reset();
    pso_volumetric.Reset();
    pso_painter_sunrays.Reset();
    pso_fx_additive.Reset();
    pso_fx_additive_refl.Reset();
    pso_video_wall.Reset();
    pso_video_wall_refl.Reset();
    pso_video_wall_depth.Reset();
    pso_projector_beam.Reset();
    pso_projector_beam_refl.Reset();
    pso_drone_mesh.Reset();
    pso_drone_mesh_refl.Reset();
    pso_visual_segment.Reset();
    pso_visual_segment_refl.Reset();
    pso_laser_fan.Reset();
    pso_laser_fan_refl.Reset();
    pso_laser_aperture.Reset();
    pso_laser_aperture_refl.Reset();
    pso_laser_surface.Reset();
    pso_fx_alpha.Reset();
    pso_fx_gas.Reset();
    pso_fx_gas_refl.Reset();
    pso_water_jets_premul_refl.Reset();
    pso_water_jets_premul.Reset();
    pso_water_jets_refl.Reset();
    pso_water_jets.Reset();
    pso_water_particles_cull.Reset();
    pso_water_particles_reset.Reset();
    pso_water_particles_compact_premul_refl.Reset();
    pso_water_particles_compact_premul.Reset();
    pso_water_particles_compact_refl.Reset();
    pso_water_particles_compact.Reset();
    pso_water_particles_premul_refl.Reset();
    pso_water_particles_premul.Reset();
    pso_water_particles_refl.Reset();
    pso_water_particles.Reset();
    water_cull_root_sig.Reset();
    pso_water_contact_refl.Reset();
    pso_water_contact.Reset();
    pso_ocean_color.Reset();
    pso_ocean.Reset();
    pso_scene_pbr_blend_double_refl.Reset();
    pso_scene_pbr_blend_double_color.Reset();
    pso_scene_pbr_blend_double.Reset();
    pso_scene_pbr_blend_cull_refl.Reset();
    pso_scene_pbr_blend_cull_color.Reset();
    pso_scene_pbr_blend_cull.Reset();
    pso_scene_pbr_double_visible_color.Reset();
    pso_scene_pbr_double_visible.Reset();
    pso_scene_pbr_double_depth.Reset();
    pso_scene_pbr_double_color.Reset();
    pso_scene_pbr_double_refl.Reset();
    pso_scene_pbr_double.Reset();
    pso_scene_pbr_cull_visible_color.Reset();
    pso_scene_pbr_cull_visible.Reset();
    pso_scene_pbr_cull_depth.Reset();
    pso_scene_pbr_cull_color.Reset();
    pso_scene_pbr_cull_refl.Reset();
    pso_scene_pbr_cull.Reset();
    pso_pbr_blueprint_xray_color.Reset();
    pso_pbr_blueprint_xray.Reset();
    pso_pbr_blueprint_color.Reset();
    pso_pbr_blueprint.Reset();
    pso_pbr_visible.Reset();
    pso_pbr_visible_color.Reset();
    pso_pbr_depth.Reset();
    pso_pbr_refl.Reset();
    pso_pbr.Reset();
    pso_shadow.Reset();
    pso_sky_refl.Reset();
    pso_sky_cube_uv.Reset();
    pso_sky_publish_face.Reset();
    pso_milky_way.Reset();
    pso_star_catalog.Reset();
    pso_star_catalog_refl.Reset();
    pso_sky.Reset();
    post_root_sig.Reset();
    main_root_sig.Reset();
}

} // namespace e3d::dx12
