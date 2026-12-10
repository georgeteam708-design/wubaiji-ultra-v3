#include "render/smaa_pass.hpp"

#include "render/capture_export.hpp"
#include "render/display_hdr_hlsl.hpp"
#include "render/smaa_lookup.hpp"
#include "render/smaa_shaders.hpp"
#include "rhi/dx12_shaders.hpp"

#include <algorithm>
#include <array>
#include <iterator>
#include <string_view>

namespace e3d::dx12 {
namespace {

constexpr DXGI_FORMAT kSdrFormat = DXGI_FORMAT_R8G8B8A8_UNORM;
constexpr float kSmaaCutoffDpr = 1.75f;
constexpr uint32_t kConstantCount = 4;
constexpr uint32_t kTextureCount = 4;

bool decode_lookup(const std::string_view* begin, const std::string_view* end,
                   uint32_t width, uint32_t height, DecodedSceneTexture& texture) {
    std::string encoded;
    for (auto p = begin; p != end; ++p) encoded.append(*p);
    const auto bytes = base64_decode(encoded);
    return decode_image_wic_rgba8(bytes.data(), bytes.size(), std::max(width, height), texture) &&
           texture.width == width && texture.height == height;
}

bool create_root(Dx12Device& dev, ComPtr<ID3D12RootSignature>& root, std::string& error) {
    std::array<D3D12_DESCRIPTOR_RANGE, kTextureCount> ranges{};
    std::array<D3D12_ROOT_PARAMETER, kTextureCount + 1> params{};
    params[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
    params[0].Constants = {0, 0, kConstantCount};
    params[0].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    for (uint32_t i = 0; i < ranges.size(); ++i) {
        ranges[i] = {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, i, 0, 0};
        params[i + 1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[i + 1].DescriptorTable = {1, &ranges[i]};
        params[i + 1].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    }
    D3D12_STATIC_SAMPLER_DESC linear{};
    linear.Filter = D3D12_FILTER_MIN_MAG_LINEAR_MIP_POINT;
    linear.AddressU = linear.AddressV = linear.AddressW = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
    linear.MaxAnisotropy = 1;
    linear.ComparisonFunc = D3D12_COMPARISON_FUNC_NEVER;
    linear.MaxLOD = D3D12_FLOAT32_MAX;
    linear.ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    auto point = linear;
    point.Filter = D3D12_FILTER_MIN_MAG_MIP_POINT;
    point.ShaderRegister = 1;
    const std::array samplers{linear, point};
    const D3D12_ROOT_SIGNATURE_DESC desc{
        static_cast<uint32_t>(params.size()), params.data(),
        static_cast<uint32_t>(samplers.size()), samplers.data(), D3D12_ROOT_SIGNATURE_FLAG_NONE,
    };
    ComPtr<ID3DBlob> binary, diagnostic;
    HRESULT status = D3D12SerializeRootSignature(&desc, D3D_ROOT_SIGNATURE_VERSION_1, &binary, &diagnostic);
    if (SUCCEEDED(status)) {
        status = dev.device()->CreateRootSignature(
            0, binary->GetBufferPointer(), binary->GetBufferSize(), IID_PPV_ARGS(&root));
    }
    if (SUCCEEDED(status)) return true;
    error = diagnostic ? static_cast<const char*>(diagnostic->GetBufferPointer()) : hr_to_string(status, "SMAA root");
    return false;
}

bool create_pipeline(Dx12Device& dev, D3D12_GRAPHICS_PIPELINE_STATE_DESC& desc, ID3DBlob* pixel,
                     DXGI_FORMAT format, ComPtr<ID3D12PipelineState>& pipeline,
                     const char* name, std::string& error) {
    desc.PS = {pixel->GetBufferPointer(), pixel->GetBufferSize()};
    desc.RTVFormats[0] = format;
    const HRESULT status = dev.device()->CreateGraphicsPipelineState(&desc, IID_PPV_ARGS(&pipeline));
    if (SUCCEEDED(status)) return true;
    error = hr_to_string(status, name);
    return false;
}

bool matches(const RenderTarget2D& rt, uint32_t width, uint32_t height, DXGI_FORMAT format) {
    return rt.resource && rt.width == width && rt.height == height && rt.format == format;
}

bool ensure_target(Dx12Device& dev, uint32_t width, uint32_t height, DXGI_FORMAT format, RenderTarget2D& rt) {
    return matches(rt, width, height, format) || create_render_target_2d(dev, width, height, format, false, rt);
}

void set_viewport(ID3D12GraphicsCommandList* cmd, uint32_t width, uint32_t height) {
    const D3D12_VIEWPORT viewport{0, 0, static_cast<float>(width), static_cast<float>(height), 0, 1};
    const D3D12_RECT scissor{0, 0, static_cast<LONG>(width), static_cast<LONG>(height)};
    cmd->RSSetViewports(1, &viewport);
    cmd->RSSetScissorRects(1, &scissor);
}

void draw_pass(ID3D12GraphicsCommandList* cmd, RenderTarget2D& target, ID3D12PipelineState* pipeline) {
    transition_resource(cmd, target.resource.Get(), target.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
    cmd->OMSetRenderTargets(1, &target.rtv.cpu, FALSE, nullptr);
    cmd->SetPipelineState(pipeline);
    cmd->DrawInstanced(3, 1, 0, 0);
    transition_resource(cmd, target.resource.Get(), target.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
}

} // namespace

bool decode_smaa_lookup_textures(SmaaLookupTextures& textures) {
    return decode_lookup(std::begin(kSmaaAreaPng), std::end(kSmaaAreaPng), 160, 560, textures.area) &&
           decode_lookup(std::begin(kSmaaSearchPng), std::end(kSmaaSearchPng), 66, 33, textures.search);
}

bool use_smaa_for_preview(float /*dpi*/, uint32_t output_width, uint32_t output_height,
                          uint32_t canvas_width, uint32_t canvas_height) noexcept {
    // Removed silent kSmaaCutoffDpr kill switch so HiDPI (2880x1800 DPR>=1.5) keeps crisp SMAA anti-aliasing!
    return output_width > 0u && output_height > 0u && canvas_width > 0u && canvas_height > 0u;
}

bool SmaaPass::initialize(Dx12Device& dev, std::string& error) {
    ComPtr<ID3DBlob> vertex, edges, weights, blend;
    const std::string source = std::string(kDisplayHdrHlsl) + kSmaaHlsl;
    if (!compile_dx12_hlsl(source.c_str(), "vs_smaa", "vs_5_1", vertex, error) ||
        !compile_dx12_hlsl(source.c_str(), "ps_smaa_edges", "ps_5_1", edges, error) ||
        !compile_dx12_hlsl(source.c_str(), "ps_smaa_weights", "ps_5_1", weights, error) ||
        !compile_dx12_hlsl(source.c_str(), "ps_smaa_blend", "ps_5_1", blend, error)) {
        return false;
    }

    ComPtr<ID3D12RootSignature> root;
    if (!create_root(dev, root, error)) return false;
    D3D12_GRAPHICS_PIPELINE_STATE_DESC desc{};
    desc.pRootSignature = root.Get();
    desc.VS = {vertex->GetBufferPointer(), vertex->GetBufferSize()};
    desc.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
    desc.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
    desc.RasterizerState.DepthClipEnable = TRUE;
    auto& blend0 = desc.BlendState.RenderTarget[0];
    blend0.SrcBlend = blend0.SrcBlendAlpha = D3D12_BLEND_ONE;
    blend0.DestBlend = blend0.DestBlendAlpha = D3D12_BLEND_ZERO;
    blend0.BlendOp = blend0.BlendOpAlpha = D3D12_BLEND_OP_ADD;
    blend0.LogicOp = D3D12_LOGIC_OP_NOOP;
    blend0.RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
    desc.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_ALWAYS;
    desc.SampleMask = UINT_MAX;
    desc.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
    desc.NumRenderTargets = 1;
    desc.SampleDesc.Count = 1;
    if (!create_pipeline(dev, desc, edges.Get(), kWorkingFormat, edge_pso_, "SMAA edges", error) ||
        !create_pipeline(dev, desc, weights.Get(), kWorkingFormat, weight_pso_, "SMAA weights", error) ||
        !create_pipeline(dev, desc, blend.Get(), kSdrFormat, blend_sdr_pso_, "SMAA SDR blend", error) ||
        !create_pipeline(dev, desc, blend.Get(), kWorkingFormat, blend_fp16_pso_, "SMAA FP16 blend", error)) {
        return false;
    }
    root_ = std::move(root);
    return true;
}

bool SmaaPass::ensure_targets(Dx12Device& dev, uint32_t width, uint32_t height, bool spatial_upscale,
                              uint32_t output_width, uint32_t output_height, bool hdr) {
    const DXGI_FORMAT upscale_format = hdr ? kWorkingFormat : kSdrFormat;
    if (matches(input_, width, height, kWorkingFormat) &&
        matches(edges_, width, height, kWorkingFormat) &&
        matches(weights_, width, height, kWorkingFormat) &&
        (!spatial_upscale || (matches(filtered_, width, height, kWorkingFormat) &&
                             matches(upscale_target_, output_width, output_height, upscale_format)))) {
        return true;
    }
    // Only stall GPU idle if replacing previously allocated in-flight targets (avoids hitch on first-time init).
    if (input_.resource || edges_.resource || weights_.resource || filtered_.resource || upscale_target_.resource) {
        dev.wait_idle();
    }
    return ensure_target(dev, width, height, kWorkingFormat, input_) &&
           ensure_target(dev, width, height, kWorkingFormat, edges_) &&
           ensure_target(dev, width, height, kWorkingFormat, weights_) &&
           (!spatial_upscale || (ensure_target(dev, width, height, kWorkingFormat, filtered_) &&
                                ensure_target(dev, output_width, output_height, upscale_format, upscale_target_)));
}

void SmaaPass::draw(ID3D12GraphicsCommandList* cmd, D3D12_GPU_DESCRIPTOR_HANDLE area,
                    D3D12_GPU_DESCRIPTOR_HANDLE search, D3D12_CPU_DESCRIPTOR_HANDLE output,
                    uint32_t output_width, uint32_t output_height, bool hdr, float sc_rgb_white,
                    bool spatial_upscale) {
    const float constants[kConstantCount]{
        1.0f / input_.width, 1.0f / input_.height,
        hdr && !spatial_upscale ? 1.0f : 0.0f, sc_rgb_white,
    };
    cmd->SetGraphicsRootSignature(root_.Get());
    cmd->SetGraphicsRoot32BitConstants(0, kConstantCount, constants, 0);
    cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    set_viewport(cmd, input_.width, input_.height);
    transition_resource(cmd, input_.resource.Get(), input_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    cmd->SetGraphicsRootDescriptorTable(1, input_.srv.gpu);
    draw_pass(cmd, edges_, edge_pso_.Get());

    cmd->SetGraphicsRootDescriptorTable(1, edges_.srv.gpu);
    cmd->SetGraphicsRootDescriptorTable(3, area);
    cmd->SetGraphicsRootDescriptorTable(4, search);
    draw_pass(cmd, weights_, weight_pso_.Get());

    cmd->SetGraphicsRootDescriptorTable(1, input_.srv.gpu);
    cmd->SetGraphicsRootDescriptorTable(2, weights_.srv.gpu);
    if (spatial_upscale) {
        draw_pass(cmd, filtered_, blend_fp16_pso_.Get());
    } else {
        set_viewport(cmd, output_width, output_height);
        cmd->OMSetRenderTargets(1, &output, FALSE, nullptr);
        cmd->SetPipelineState(hdr ? blend_fp16_pso_.Get() : blend_sdr_pso_.Get());
        cmd->DrawInstanced(3, 1, 0, 0);
    }
}

} // namespace e3d::dx12
