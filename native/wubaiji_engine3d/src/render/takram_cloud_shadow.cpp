#include "render/takram_cloud_shadow.hpp"

#include "render/takram_cloud_media_hlsl.hpp"
#include "rhi/dx12_shaders.hpp"

namespace e3d::dx12 {
namespace {

constexpr auto kShadowFormat = DXGI_FORMAT_R16G16B16A16_FLOAT;

// Takram three-clouds 0.7.6 shadow.frag. Copyright (c) Shota Matsuda, MIT.
// The commercial reflection camera disables temporal shadow resolve and jitter.
constexpr const char* kShadowHlsl = R"HLSL(
cbuffer CloudShadowCB : register(b0) {
    float4x4 uShadowToWorld[2];
    float4 uWeatherCoverageAltitude;
    float4 uShapeOffset;
    float4 uSunEcef;
    uint4 uNoiseFrame;
}

float4 vs_cloud_shadow(uint id : SV_VertexID) : SV_Position {
    const float2 uv = float2((id << 1) & 2u, id & 2u);
    return float4(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0, 0.0, 1.0);
}

float4 march_cloud_shadow(float3 origin, float3 direction, float ray_length, float jitter, float mip) {
    const float3 strata = cloud_structure_normal(direction, jitter);
    float depth, step_size;
    cloud_intersect_strata(strata, origin, direction, clamp(ray_length / 50.0, 100.0, 1000.0), depth, step_size);
    float extinction_sum = 0.0;
    float optical_depth = 0.0;
    float tail = 0.0;
    float transmission = 1.0;
    float weighted_depth = 0.0;
    float transmission_sum = 0.0;
    int samples = 0;
    const float altitude = uWeatherCoverageAltitude.w;
    const float2 weather_offset = uWeatherCoverageAltitude.xy;
    [loop] for (int i = 0; i < 50; ++i) {
        if (depth > ray_length) break;
        const float3 position = depth * direction + origin;
        const float height = length(position) - kCloudBottomRadius;
        // In the authored layer layout, only one nonzero gap separates the low pair and high layer.
        if (height > altitude + 1450.0 && height < altitude + 6100.0) {
            depth += step_size;
            continue;
        }

        const float2 uv = cloud_globe_uv(position);
        const CloudWeather weather = cloud_sample_weather(uv, height, mip, weather_offset,
            uWeatherCoverageAltitude.z, altitude, true);
        if (any(weather.density > 1e-4)) {
            const CloudMedia media = cloud_sample_media(weather, position, mip, jitter, weather_offset, uShapeOffset.xyz);
            if (media.extinction > 1e-4) {
                extinction_sum += media.extinction;
                optical_depth += media.extinction * step_size;
                transmission *= exp(-media.extinction * step_size);
                weighted_depth += depth * transmission;
                transmission_sum += transmission;
                ++samples;
            }
        }
        if (transmission <= 1e-4) {
            tail = min(2.0 * step_size * exp(float(1 - samples)), step_size * 0.5);
            break;
        }
        depth += step_size;
    }
    float4 result = float4(ray_length, 0.0, 0.0, 0.0);
    if (samples > 0) {
        result = float4(min(weighted_depth / transmission_sum, ray_length), extinction_sum / samples, optical_depth, tail);
    }
    return result;
}

float4 cloud_shadow_cascade(float2 pixel, uint cascade, float mip) {
    const float2 clip = (pixel / 256.0) * 2.0 - 1.0;
    float4 world = mul(uShadowToWorld[cascade], float4(clip, -1.0, 1.0));
    world /= world.w;
    const float3 sun_position = float3(world.x, -world.z, world.y + 6360050.0);
    const float3 direction = normalize(-uSunEcef.xyz);
    const float2 radii = kCloudBottomRadius + uWeatherCoverageAltitude.w + float2(1450.0, 0.0);
    const float2 intersections = cloud_sphere_entry(sun_position, direction, float4(radii, 0.0, 0.0)).xy;
    const float near_depth = max(0.0, intersections.x);
    const float far_depth = intersections.y >= 0.0 ? intersections.y : 1e6;
    const float3 origin = near_depth * direction + sun_position;
    return march_cloud_shadow(origin, direction, far_depth - near_depth, cloud_stbn(pixel, uNoiseFrame.x), mip);
}

struct ShadowOutputs {
    float4 cascade0 : SV_Target0;
    float4 cascade1 : SV_Target1;
};

ShadowOutputs ps_cloud_shadow(float4 position : SV_Position) {
    ShadowOutputs result;
    result.cascade0 = cloud_shadow_cascade(position.xy, 0u, 0.0);
    result.cascade1 = cloud_shadow_cascade(position.xy, 1u, 0.5);
    return result;
}
)HLSL";

struct ShadowConstants {
    std::array<glm::mat4, kCloudShadowCascades> shadow_to_world;
    glm::vec4 weather_coverage_altitude;
    glm::vec4 shape_offset;
    glm::vec4 sun_ecef;
    glm::uvec4 noise_frame;
};
static_assert(sizeof(ShadowConstants) == 192);

bool create_root(Dx12Device& device, ComPtr<ID3D12RootSignature>& root, std::string& error) {
    const D3D12_DESCRIPTOR_RANGE range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, TakramCloudResources::kDescriptorCount, 0, 0, 0};
    D3D12_ROOT_PARAMETER params[2]{};
    params[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_CBV;
    params[0].Descriptor = {0, 0};
    params[0].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    params[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
    params[1].DescriptorTable = {1, &range};
    params[1].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    D3D12_STATIC_SAMPLER_DESC repeat{};
    repeat.Filter = D3D12_FILTER_MIN_MAG_MIP_LINEAR;
    repeat.AddressU = repeat.AddressV = repeat.AddressW = D3D12_TEXTURE_ADDRESS_MODE_WRAP;
    repeat.MaxAnisotropy = 1;
    repeat.ComparisonFunc = D3D12_COMPARISON_FUNC_NEVER;
    repeat.MaxLOD = D3D12_FLOAT32_MAX;
    repeat.ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    const D3D12_ROOT_SIGNATURE_DESC desc{_countof(params), params, 1, &repeat, D3D12_ROOT_SIGNATURE_FLAG_NONE};
    ComPtr<ID3DBlob> serialized;
    HRESULT status = D3D12SerializeRootSignature(&desc, D3D_ROOT_SIGNATURE_VERSION_1, &serialized, nullptr);
    if (SUCCEEDED(status)) {
        status = device.device()->CreateRootSignature(0, serialized->GetBufferPointer(), serialized->GetBufferSize(), IID_PPV_ARGS(&root));
    }
    if (SUCCEEDED(status)) return true;
    error = hr_to_string(status, "Takram cloud shadow root");
    return false;
}

bool create_pipeline(Dx12Device& device, ID3D12RootSignature* root,
                     ComPtr<ID3D12PipelineState>& pipeline, std::string& error) {
    const auto source = std::string(kTakramCloudMediaHlsl) + kShadowHlsl;
    ComPtr<ID3DBlob> vertex, pixel;
    if (!compile_dx12_hlsl(source.c_str(), "vs_cloud_shadow", "vs_5_1", vertex, error)
        || !compile_dx12_hlsl(source.c_str(), "ps_cloud_shadow", "ps_5_1", pixel, error)) return false;
    D3D12_GRAPHICS_PIPELINE_STATE_DESC desc{};
    desc.pRootSignature = root;
    desc.VS = {vertex->GetBufferPointer(), vertex->GetBufferSize()};
    desc.PS = {pixel->GetBufferPointer(), pixel->GetBufferSize()};
    desc.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
    desc.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
    desc.RasterizerState.DepthClipEnable = TRUE;
    for (uint32_t i = 0; i < kCloudShadowCascades; ++i) {
        auto& blend = desc.BlendState.RenderTarget[i];
        blend.SrcBlend = blend.SrcBlendAlpha = D3D12_BLEND_ONE;
        blend.DestBlend = blend.DestBlendAlpha = D3D12_BLEND_ZERO;
        blend.BlendOp = blend.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        blend.LogicOp = D3D12_LOGIC_OP_NOOP;
        blend.RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
        desc.RTVFormats[i] = kShadowFormat;
    }
    desc.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_ALWAYS;
    desc.SampleMask = UINT_MAX;
    desc.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
    desc.NumRenderTargets = kCloudShadowCascades;
    desc.SampleDesc.Count = 1;
    const HRESULT status = device.device()->CreateGraphicsPipelineState(&desc, IID_PPV_ARGS(&pipeline));
    if (SUCCEEDED(status)) return true;
    error = hr_to_string(status, "Takram cloud shadow pipeline");
    return false;
}

}  // namespace

bool TakramCloudShadow::initialize(Dx12Device& device, std::string& error) {
    if (!create_root(device, root_, error) || !create_pipeline(device, root_.Get(), pipeline_, error)) return false;
    D3D12_HEAP_PROPERTIES heap{};
    heap.Type = D3D12_HEAP_TYPE_DEFAULT;
    D3D12_RESOURCE_DESC desc{};
    desc.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D;
    desc.Width = desc.Height = kCloudShadowSize;
    desc.DepthOrArraySize = kCloudShadowCascades;
    desc.MipLevels = 1;
    desc.Format = kShadowFormat;
    desc.SampleDesc.Count = 1;
    desc.Flags = D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET;
    if (FAILED(device.device()->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc,
            state_, nullptr, IID_PPV_ARGS(&texture_)))) {
        error = "Failed to create the Takram cloud shadow array";
        return false;
    }

    for (uint32_t i = 0; i < targets_.size(); ++i) {
        const auto target = device.rtv_heap().allocate();
        if (!target.cpu.ptr) {
            error = "Failed to allocate a Takram cloud shadow slice binding";
            return false;
        }
        targets_[i] = target.cpu;
        D3D12_RENDER_TARGET_VIEW_DESC view{};
        view.Format = kShadowFormat;
        view.ViewDimension = D3D12_RTV_DIMENSION_TEXTURE2DARRAY;
        view.Texture2DArray.FirstArraySlice = i;
        view.Texture2DArray.ArraySize = 1;
        device.device()->CreateRenderTargetView(texture_.Get(), &view, target.cpu);
    }
    srv_ = device.srv_heap().allocate();
    if (!srv_.cpu.ptr) {
        error = "Failed to allocate the Takram cloud shadow array binding";
        return false;
    }
    D3D12_SHADER_RESOURCE_VIEW_DESC read{};
    read.Format = kShadowFormat;
    read.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2DARRAY;
    read.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
    read.Texture2DArray.MipLevels = 1;
    read.Texture2DArray.ArraySize = kCloudShadowCascades;
    device.device()->CreateShaderResourceView(texture_.Get(), &read, srv_.cpu);
    return true;
}

bool TakramCloudShadow::render(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena,
                               const TakramCloudResources& resources, const TakramCloudFrame& frame) {
    if (!pipeline_ || !resources.ready()) return false;
    const auto uniform = arena.allocate(sizeof(ShadowConstants));
    if (!uniform.cpu_ptr) return false;
    cascades_ = takram_cloud_cascades(frame.camera_world, frame.inverse_webgl_projection,
        frame.near_plane, frame.far_plane, frame.sun_world);
    auto& data = *static_cast<ShadowConstants*>(uniform.cpu_ptr);
    for (uint32_t i = 0; i < cascades_.size(); ++i) data.shadow_to_world[i] = glm::mat4(cascades_[i].inverse_matrix);
    const glm::dvec2 weather = glm::dvec2(frame.wind.x, -frame.wind.y) * frame.time / 24000.0;
    data.weather_coverage_altitude = glm::vec4(glm::vec2(weather), frame.coverage, static_cast<float>(50.0 + frame.altitude_m));
    const auto shape = frame.wind * (-frame.time * 0.0003);
    data.shape_offset = glm::vec4(glm::vec2(shape), 0.0, 0.0);
    data.sun_ecef = glm::vec4(glm::vec3(frame.sun_world.x, -frame.sun_world.z, frame.sun_world.y), 0.0);
    data.noise_frame = glm::uvec4(frame.frame, 0, 0, 0);

    transition_resource(command, texture_.Get(), state_, D3D12_RESOURCE_STATE_RENDER_TARGET);
    const D3D12_VIEWPORT viewport{0.0f, 0.0f, kCloudShadowSize, kCloudShadowSize, 0.0f, 1.0f};
    const D3D12_RECT scissor{0, 0, kCloudShadowSize, kCloudShadowSize};
    command->SetGraphicsRootSignature(root_.Get());
    command->SetPipelineState(pipeline_.Get());
    command->SetGraphicsRootConstantBufferView(0, uniform.gpu_addr);
    command->SetGraphicsRootDescriptorTable(1, resources.table());
    command->RSSetViewports(1, &viewport);
    command->RSSetScissorRects(1, &scissor);
    command->OMSetRenderTargets(kCloudShadowCascades, targets_.data(), FALSE, nullptr);
    command->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    command->DrawInstanced(3, 1, 0, 0);
    transition_resource(command, texture_.Get(), state_, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    return true;
}

}  // namespace e3d::dx12
