#pragma once

#include "rhi/dx12_memory.hpp"
#include "scene/scene_assets.hpp"

#include <string>

namespace e3d::dx12 {

struct SmaaLookupTextures {
    DecodedSceneTexture area;
    DecodedSceneTexture search;
};

bool decode_smaa_lookup_textures(SmaaLookupTextures& textures);

// Three SMAAPass is enabled according to the effective canvas pixel ratio.
bool use_smaa_for_preview(float dpi, uint32_t output_width, uint32_t output_height,
                          uint32_t canvas_width, uint32_t canvas_height) noexcept;

class SmaaPass {
public:
    static constexpr DXGI_FORMAT kWorkingFormat = DXGI_FORMAT_R16G16B16A16_FLOAT;

    bool initialize(Dx12Device& dev, std::string& error);
    bool initialized() const { return root_ != nullptr; }
    bool ensure_targets(Dx12Device& dev, uint32_t width, uint32_t height, bool spatial_upscale,
                        uint32_t output_width, uint32_t output_height, bool hdr);
    void reset() { *this = {}; }

    RenderTarget2D& input() { return input_; }
    RenderTarget2D& filtered() { return filtered_; }
    RenderTarget2D& upscale_target() { return upscale_target_; }

    void draw(ID3D12GraphicsCommandList* cmd, D3D12_GPU_DESCRIPTOR_HANDLE area,
              D3D12_GPU_DESCRIPTOR_HANDLE search, D3D12_CPU_DESCRIPTOR_HANDLE output,
              uint32_t output_width, uint32_t output_height, bool hdr, float sc_rgb_white,
              bool spatial_upscale);

private:
    ComPtr<ID3D12RootSignature> root_;
    ComPtr<ID3D12PipelineState> edge_pso_, weight_pso_, blend_sdr_pso_, blend_fp16_pso_;
    RenderTarget2D input_, edges_, weights_, filtered_, upscale_target_;
};

} // namespace e3d::dx12
