#pragma once

#include "rhi/dx12_memory.hpp"

#include <string>

namespace e3d::dx12 {

// Three r185 PMREMGenerator.fromScene with its 256 pixel faces and 0.02 radian
// source blur. The caller captures the six source faces into the atlas.
class SkyReflectionAtlas {
public:
    static constexpr uint32_t kCubeSize = 256;
    static constexpr uint32_t kWidth = kCubeSize * 3;
    static constexpr uint32_t kHeight = kCubeSize * 4;
    static constexpr uint32_t kMipMax = 8;
    static constexpr DXGI_FORMAT kFormat = DXGI_FORMAT_R16G16B16A16_FLOAT;

    bool initialize(Dx12Device& device, std::string& error);
    RenderTarget2D& source_target() { return atlas_; }
    bool filter(ID3D12GraphicsCommandList* command);
    void reset() { *this = {}; }
    D3D12_GPU_DESCRIPTOR_HANDLE srv() const { return atlas_.srv.gpu; }
    bool ready() const { return ready_; }

private:
    RenderTarget2D atlas_, scratch_;
    ComPtr<ID3D12RootSignature> root_;
    ComPtr<ID3D12PipelineState> blur_, ggx_;
    bool ready_ = false;
};

}  // namespace e3d::dx12
