#pragma once

#include "rhi/dx12_device.hpp"

#include <array>
#include <string>

namespace e3d::dx12 {

enum class TakramCloudTexture : size_t {
    Weather,
    Shape,
    Detail,
    Stbn,
    Irradiance,
    HigherOrderScattering,
};

class TakramCloudResources {
public:
    // The contiguous bindings are weather, coarse shape, detail, STBN and irradiance.
    static constexpr uint32_t kDescriptorCount = 5;

    bool initialize(Dx12Device& device, const std::string& application_root, std::string& error);
    D3D12_GPU_DESCRIPTOR_HANDLE table() const { return table_.gpu; }
    ID3D12Resource* texture(TakramCloudTexture texture) const { return resources_[static_cast<size_t>(texture)].Get(); }
    bool ready() const { return texture(TakramCloudTexture::HigherOrderScattering) != nullptr; }
    void reset() { *this = {}; }

private:
    std::array<ComPtr<ID3D12Resource>, kDescriptorCount + 1> resources_;
    DescriptorHandle table_{};
};

}  // namespace e3d::dx12
