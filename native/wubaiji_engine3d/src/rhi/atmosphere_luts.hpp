#pragma once

#include "rhi/dx12_device.hpp"

#include <string>

namespace e3d::dx12 {

/* Uses the same offline RGBA16F tables as the WebView2 sky. */
class AtmosphereLuts {
public:
    void initialize(Dx12Device& device, const std::string& application_root);
    void reset();
    bool ready() const { return transmittance_ && scattering_; }
    D3D12_GPU_DESCRIPTOR_HANDLE table() const { return table_.gpu; }
    ID3D12Resource* transmittance() const { return transmittance_.Get(); }
    ID3D12Resource* scattering() const { return scattering_.Get(); }

private:
    DescriptorHandle table_{};
    ComPtr<ID3D12Resource> transmittance_;
    ComPtr<ID3D12Resource> scattering_;
};

} // namespace e3d::dx12
