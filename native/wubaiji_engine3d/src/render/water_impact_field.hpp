#pragma once

#include "rhi/dx12_memory.hpp"
#include "scene/water_contact.hpp"

#include <array>
#include <string>

namespace e3d::dx12 {

class WaterImpactField {
public:
    static constexpr uint32_t kSize = 256;
    static constexpr float kSpan = 128.0f;

    bool initialize(Dx12Device& device, ID3D12Resource* shadow, std::string& error);
    bool advance(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena, double time, bool enabled,
                 const glm::vec2& focus, float rain, const std::vector<WaterContactLanding>& contacts);

    bool enabled() const { return enabled_; }
    const glm::vec4& bounds() const { return bounds_; }
    D3D12_GPU_DESCRIPTOR_HANDLE scene_table() const { return scene_tables_[front_].gpu; }

private:
    std::array<RenderTarget2D, 2> surfaces_;
    RenderTarget2D impulse_;
    std::array<DescriptorHandle, 2> scene_tables_;
    ComPtr<ID3D12RootSignature> root_;
    ComPtr<ID3D12PipelineState> stamp_, stencil_;
    glm::vec4 bounds_{0.0f, 0.0f, kSpan, kSpan};
    double last_time_ = -1.0;
    double accumulator_ = 0.0;
    uint32_t front_ = 0;
    bool cleared_ = false;
    bool enabled_ = false;
};

}  // namespace e3d::dx12
