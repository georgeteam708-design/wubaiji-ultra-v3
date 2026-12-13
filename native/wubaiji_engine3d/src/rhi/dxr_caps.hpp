// SPDX-License-Identifier: MIT
#pragma once

#include <d3d12.h>
#include <wrl/client.h>

namespace e3d::dx12 {

// Device-level admission check for a cs_6_5 RayQuery path. Query once per device.
struct DxrCaps {
    bool software = true;
    D3D12_RAYTRACING_TIER tier = D3D12_RAYTRACING_TIER_NOT_SUPPORTED;
    D3D_SHADER_MODEL shader_model{};
    HRESULT options5_hr = E_POINTER;
    HRESULT shader_model_hr = E_POINTER;
    HRESULT device5_hr = E_POINTER;

    [[nodiscard]] constexpr bool hardware_rayquery() const noexcept {
        return !software && SUCCEEDED(options5_hr) && tier >= D3D12_RAYTRACING_TIER_1_1 &&
               SUCCEEDED(shader_model_hr) && shader_model >= D3D_SHADER_MODEL_6_5 &&
               SUCCEEDED(device5_hr);
    }
};

// Use the selected adapter's DXGI_ADAPTER_FLAG_SOFTWARE or the engine's is_warp.
// WARP can expose both DXR 1.1 and SM 6.5+, so feature tiers alone are insufficient.
[[nodiscard]] inline DxrCaps query_dxr_caps(ID3D12Device* device, bool software) noexcept {
    DxrCaps caps;
    caps.software = software;
    if (!device) return caps;

    D3D12_FEATURE_DATA_D3D12_OPTIONS5 options{};
    caps.options5_hr = device->CheckFeatureSupport(D3D12_FEATURE_D3D12_OPTIONS5, &options, sizeof(options));
    if (SUCCEEDED(caps.options5_hr)) caps.tier = options.RaytracingTier;

    // Older runtimes reject unknown model numbers instead of clamping them.
    for (int sm = D3D_HIGHEST_SHADER_MODEL; sm >= D3D_SHADER_MODEL_6_0; --sm) {
        D3D12_FEATURE_DATA_SHADER_MODEL request{static_cast<D3D_SHADER_MODEL>(sm)};
        caps.shader_model_hr = device->CheckFeatureSupport(D3D12_FEATURE_SHADER_MODEL, &request, sizeof(request));
        if (caps.shader_model_hr == E_INVALIDARG) continue;
        if (SUCCEEDED(caps.shader_model_hr)) caps.shader_model = request.HighestShaderModel;
        break;
    }

    Microsoft::WRL::ComPtr<ID3D12Device5> device5;
    caps.device5_hr = device->QueryInterface(IID_PPV_ARGS(&device5));
    return caps;
}

} // namespace e3d::dx12
