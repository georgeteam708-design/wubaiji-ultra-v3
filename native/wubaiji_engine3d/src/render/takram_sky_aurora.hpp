#pragma once

#include "render/takram_cloud_cube.hpp"

namespace e3d::dx12 {

class TakramSkyAurora {
public:
    bool initialize(Dx12Device& device, std::string& error);
    bool draw(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena, const TakramSkyAerialFrame& frame) const;
    void reset() { *this = {}; }

private:
    ComPtr<ID3D12RootSignature> root_;
    ComPtr<ID3D12PipelineState> pipeline_;
};

}  // namespace e3d::dx12
