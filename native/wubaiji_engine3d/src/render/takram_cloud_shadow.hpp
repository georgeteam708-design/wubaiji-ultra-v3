#pragma once

#include "render/takram_cloud_resources.hpp"
#include "rhi/dx12_memory.hpp"
#include "scene/takram_cloud_cascades.hpp"

namespace e3d::dx12 {

struct TakramCloudFrame {
    glm::dmat4 camera_world{1.0};
    glm::dmat4 inverse_webgl_projection{1.0};
    glm::dvec3 sun_world{0.0, 1.0, 0.0};
    glm::dvec2 wind{0.0};
    double near_plane = 0.1;
    double far_plane = 200000.0;
    double time = 0.0;
    double altitude_m = 1400.0;
    float coverage = 0.0f;
    uint32_t frame = 1;
};

class TakramCloudShadow {
public:
    bool initialize(Dx12Device& device, std::string& error);
    bool render(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena,
                const TakramCloudResources& resources, const TakramCloudFrame& frame);
    D3D12_GPU_DESCRIPTOR_HANDLE srv() const { return srv_.gpu; }
    ID3D12Resource* texture() const { return texture_.Get(); }
    const auto& cascades() const { return cascades_; }
    void reset() { *this = {}; }

private:
    ComPtr<ID3D12RootSignature> root_;
    ComPtr<ID3D12PipelineState> pipeline_;
    ComPtr<ID3D12Resource> texture_;
    DescriptorHandle srv_{};
    std::array<D3D12_CPU_DESCRIPTOR_HANDLE, kCloudShadowCascades> targets_{};
    std::array<CloudShadowCascade, kCloudShadowCascades> cascades_{};
    D3D12_RESOURCE_STATES state_ = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;
};

}  // namespace e3d::dx12
