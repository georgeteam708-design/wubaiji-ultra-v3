#include "render/sky_reflection_atlas.hpp"

#include "render/sky_reflection_cubeuv.hpp"
#include "rhi/dx12_shaders.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <numbers>

namespace e3d::dx12 {
namespace {

constexpr uint32_t kMinMip = 4;
constexpr uint32_t kMipLevels = SkyReflectionAtlas::kMipMax - kMinMip;
constexpr uint32_t kExtraLods = 6;
constexpr uint32_t kLastLod = kMipLevels + kExtraLods;
constexpr double kInitialSigma = 0.02;
constexpr uint32_t kMaximumBlurSamples = 20;

// PMREMGenerator.js, Three.js r185. Copyright (c) 2010-2026 three.js authors.
// MIT; see assets/output_preview/vendor/three/LICENSE.
constexpr const char* kFilterHlsl = R"HLSL(
cbuffer FilterCB : register(b0) {
    float4 uWindow; // x, y, face width, source integer mip
    float4 uFilter; // roughness, latitudinal, dTheta, sample count
    float4 uWeights[5];
}
Texture2D<float4> gSource : register(t0);
SamplerState gClamp : register(s0);

float4 vs_pmrem(uint id : SV_VertexID) : SV_Position {
    const float2 uv = float2((id << 1) & 2u, id & 2u);
    return float4(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0, 0.0, 1.0);
}

float3 pmrem_direction(float2 pixel) {
    const float2 local = pixel - uWindow.xy;
    const uint2 tile = uint2(local / uWindow.z);
    const float2 center = local - float2(tile) * uWindow.z;
    // The Web geometry pads each face by one texel before interpolation.
    const float2 uv = (center - 1.0) / (uWindow.z - 2.0);
    return sky_cube_uv_direction(uv, tile.x + tile.y * 3u);
}

float3 pmrem_blur_sample(float theta, float3 axis, float3 direction) {
    const float cosine = cos(theta);
    const float3 ray = direction * cosine + cross(axis, direction) * sin(theta)
                    + axis * dot(axis, direction) * (1.0 - cosine);
    return sky_atlas_bilinear(gSource, gClamp, ray, uWindow.w);
}

float4 ps_pmrem_blur(float4 pixel : SV_Position) : SV_Target0 {
    const float3 direction = pmrem_direction(pixel.xy);
    const float3 pole = float3(0.0, 1.0, 0.0);
    float3 axis = uFilter.y != 0.0 ? pole : cross(pole, direction);
    if (all(axis == 0.0)) axis = float3(direction.z, 0.0, -direction.x);
    axis = normalize(axis);
    float3 result = uWeights[0].x * pmrem_blur_sample(0.0, axis, direction);
    [loop] for (uint i = 1u; i < uint(uFilter.w); ++i) {
        const float theta = uFilter.z * float(i);
        const float weight = uWeights[i >> 2u][i & 3u];
        result += weight * pmrem_blur_sample(-theta, axis, direction);
        result += weight * pmrem_blur_sample(theta, axis, direction);
    }
    return float4(result, 1.0);
}

// Heitz 2018 GGX VNDF, evaluated with the normal-incidence view used by PMREM.
float3 pmrem_sample_ggx(float2 xi, float roughness) {
    const float alpha = roughness * roughness;
    const float radius = sqrt(xi.x);
    const float phi = 2.0 * 3.14159265359 * xi.y;
    const float x = radius * cos(phi);
    const float y = radius * sin(phi);
    const float z = sqrt(max(0.0, 1.0 - x * x - y * y));
    return normalize(float3(alpha * x, alpha * y, max(0.0, z)));
}

float4 ps_pmrem_ggx(float4 pixel : SV_Position) : SV_Target0 {
    const float3 normal = normalize(pmrem_direction(pixel.xy));
    if (uFilter.x < 0.001) return float4(sky_atlas_bilinear(gSource, gClamp, normal, uWindow.w), 1.0);

    const float3 up = abs(normal.z) < 0.999 ? float3(0.0, 0.0, 1.0) : float3(1.0, 0.0, 0.0);
    const float3 tangent = normalize(cross(up, normal));
    const float3 bitangent = cross(normal, tangent);
    float3 result = 0.0;
    float denominator = 0.0;
    [loop] for (uint i = 0u; i < 256u; ++i) {
        const float2 xi = float2(float(i) / 256.0, float(reversebits(i)) * 2.3283064365386963e-10);
        const float3 local_half = pmrem_sample_ggx(xi, uFilter.x);
        const float3 half_dir = normalize(tangent * local_half.x + bitangent * local_half.y + normal * local_half.z);
        const float3 light = normalize(2.0 * dot(normal, half_dir) * half_dir - normal);
        const float weight = max(dot(normal, light), 0.0);
        if (weight > 0.0) {
            result += sky_atlas_bilinear(gSource, gClamp, light, uWindow.w) * weight;
            denominator += weight;
        }
    }
    if (denominator > 0.0) result /= denominator;
    return float4(result, 1.0);
}
)HLSL";

struct FilterConstants {
    std::array<float, 4> window{};
    std::array<float, 4> filter{};
    std::array<float, kMaximumBlurSamples> weights{};
};
static_assert(sizeof(FilterConstants) == sizeof(float) * 28);
constexpr uint32_t kConstantCount = sizeof(FilterConstants) / sizeof(float);

FilterConstants filter_constants(uint32_t lod_out, uint32_t lod_in) {
    FilterConstants constants{};
    const auto mip_level = std::min(lod_out, kMipLevels);
    const auto face_size = SkyReflectionAtlas::kCubeSize >> mip_level;
    const auto extra = lod_out - mip_level;
    const auto mip = static_cast<int32_t>(SkyReflectionAtlas::kMipMax) - static_cast<int32_t>(lod_in);
    constants.window = {
        static_cast<float>(3 * face_size * extra),
        static_cast<float>(4 * (SkyReflectionAtlas::kCubeSize - face_size)),
        static_cast<float>(face_size),
        static_cast<float>(mip),
    };
    return constants;
}

FilterConstants blur_constants() {
    FilterConstants constants = filter_constants(0, 0);
    const double theta = std::numbers::pi / (2 * (SkyReflectionAtlas::kCubeSize - 1));
    const double sigma = kInitialSigma / theta;
    const uint32_t samples = 1 + static_cast<uint32_t>(std::floor(3 * sigma));
    std::array<double, kMaximumBlurSamples> weights{};
    double sum = 0.0;
    for (uint32_t i = 0; i < weights.size(); ++i) {
        const double x = i / sigma;
        weights[i] = std::exp(-x * x / 2);
        if (i < samples) sum += i == 0 ? weights[i] : 2 * weights[i];
    }
    for (uint32_t i = 0; i < weights.size(); ++i) constants.weights[i] = static_cast<float>(weights[i] / sum);
    constants.filter = {0.0f, 1.0f, static_cast<float>(theta), static_cast<float>(samples)};
    return constants;
}

bool create_root(Dx12Device& device, ComPtr<ID3D12RootSignature>& root, std::string& error) {
    const D3D12_DESCRIPTOR_RANGE range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 0, 0, 0};
    D3D12_ROOT_PARAMETER params[2]{};
    params[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
    params[0].Constants = {0, 0, kConstantCount};
    params[0].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    params[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
    params[1].DescriptorTable = {1, &range};
    params[1].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;

    D3D12_STATIC_SAMPLER_DESC sampler{};
    sampler.Filter = D3D12_FILTER_MIN_MAG_LINEAR_MIP_POINT;
    sampler.AddressU = sampler.AddressV = sampler.AddressW = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
    sampler.MaxAnisotropy = 1;
    sampler.ComparisonFunc = D3D12_COMPARISON_FUNC_NEVER;
    sampler.MaxLOD = D3D12_FLOAT32_MAX;
    sampler.ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    const D3D12_ROOT_SIGNATURE_DESC desc{_countof(params), params, 1, &sampler, D3D12_ROOT_SIGNATURE_FLAG_NONE};
    ComPtr<ID3DBlob> code, diagnostics;
    HRESULT status = D3D12SerializeRootSignature(&desc, D3D_ROOT_SIGNATURE_VERSION_1, &code, &diagnostics);
    if (SUCCEEDED(status)) {
        status = device.device()->CreateRootSignature(0, code->GetBufferPointer(), code->GetBufferSize(), IID_PPV_ARGS(&root));
    }
    if (SUCCEEDED(status)) return true;
    error = diagnostics ? static_cast<const char*>(diagnostics->GetBufferPointer()) : hr_to_string(status, "Sky reflection atlas root");
    return false;
}

bool create_pipeline(Dx12Device& device, ID3D12RootSignature* root, const std::string& source,
                     const char* entry, ID3DBlob* vertex, ComPtr<ID3D12PipelineState>& output, std::string& error) {
    ComPtr<ID3DBlob> pixel;
    if (!compile_dx12_hlsl(source.c_str(), entry, "ps_5_1", pixel, error)) return false;
    D3D12_GRAPHICS_PIPELINE_STATE_DESC desc{};
    desc.pRootSignature = root;
    desc.VS = {vertex->GetBufferPointer(), vertex->GetBufferSize()};
    desc.PS = {pixel->GetBufferPointer(), pixel->GetBufferSize()};
    desc.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
    desc.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
    desc.RasterizerState.DepthClipEnable = TRUE;
    auto& blend = desc.BlendState.RenderTarget[0];
    blend.SrcBlend = blend.SrcBlendAlpha = D3D12_BLEND_ONE;
    blend.DestBlend = blend.DestBlendAlpha = D3D12_BLEND_ZERO;
    blend.BlendOp = blend.BlendOpAlpha = D3D12_BLEND_OP_ADD;
    blend.LogicOp = D3D12_LOGIC_OP_NOOP;
    blend.RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
    desc.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_ALWAYS;
    desc.SampleMask = UINT_MAX;
    desc.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
    desc.NumRenderTargets = 1;
    desc.RTVFormats[0] = SkyReflectionAtlas::kFormat;
    desc.SampleDesc.Count = 1;
    const HRESULT status = device.device()->CreateGraphicsPipelineState(&desc, IID_PPV_ARGS(&output));
    if (SUCCEEDED(status)) return true;
    error = hr_to_string(status, entry);
    return false;
}

void draw_region(ID3D12GraphicsCommandList* command, RenderTarget2D& input, RenderTarget2D& output,
                 const FilterConstants& constants) {
    transition_resource(command, input.resource.Get(), input.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    transition_resource(command, output.resource.Get(), output.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
    const float x = constants.window[0], y = constants.window[1], size = constants.window[2];
    const D3D12_VIEWPORT viewport{x, y, 3 * size, 2 * size, 0.0f, 1.0f};
    const D3D12_RECT scissor{static_cast<LONG>(x), static_cast<LONG>(y),
        static_cast<LONG>(x + 3 * size), static_cast<LONG>(y + 2 * size)};
    command->RSSetViewports(1, &viewport);
    command->RSSetScissorRects(1, &scissor);
    command->OMSetRenderTargets(1, &output.rtv.cpu, FALSE, nullptr);
    command->SetGraphicsRoot32BitConstants(0, kConstantCount, &constants, 0);
    command->SetGraphicsRootDescriptorTable(1, input.srv.gpu);
    command->DrawInstanced(3, 1, 0, 0);
}

}  // namespace

bool SkyReflectionAtlas::initialize(Dx12Device& device, std::string& error) {
    if (!create_root(device, root_, error)) return false;
    const std::string source = std::string(kSkyCubeUvHlsl) + kFilterHlsl;
    ComPtr<ID3DBlob> vertex;
    if (!compile_dx12_hlsl(source.c_str(), "vs_pmrem", "vs_5_1", vertex, error)
        || !create_pipeline(device, root_.Get(), source, "ps_pmrem_blur", vertex.Get(), blur_, error)
        || !create_pipeline(device, root_.Get(), source, "ps_pmrem_ggx", vertex.Get(), ggx_, error)) {
        return false;
    }
    if (!create_render_target_2d(device, kWidth, kHeight, kFormat, false, atlas_)
        || !create_render_target_2d(device, kWidth, kHeight, kFormat, false, scratch_)) {
        error = "Failed to allocate the sky reflection atlas";
        return false;
    }
    return true;
}

bool SkyReflectionAtlas::filter(ID3D12GraphicsCommandList* command) {
    if (!root_ || !atlas_.resource || !scratch_.resource || !blur_ || !ggx_) return false;
    command->SetGraphicsRootSignature(root_.Get());
    command->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    command->SetPipelineState(blur_.Get());
    auto constants = blur_constants();
    draw_region(command, atlas_, scratch_, constants);
    constants.filter[1] = 0.0f;
    draw_region(command, scratch_, atlas_, constants);

    command->SetPipelineState(ggx_.Get());
    for (uint32_t lod = 1; lod <= kLastLod; ++lod) {
        auto layer = filter_constants(lod, lod - 1);
        const double target = static_cast<double>(lod) / kLastLod;
        const double source = static_cast<double>(lod - 1) / kLastLod;
        layer.filter[0] = static_cast<float>(std::sqrt(target * target - source * source) * (target * 1.25));
        draw_region(command, atlas_, scratch_, layer);

        // The original copy is a direction-space sample, including across padded face edges.
        const auto copy = filter_constants(lod, lod);
        draw_region(command, scratch_, atlas_, copy);
    }
    transition_resource(command, atlas_.resource.Get(), atlas_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    ready_ = true;
    return true;
}

}  // namespace e3d::dx12
