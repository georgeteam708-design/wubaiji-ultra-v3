#include "render/takram_cloud_cube.hpp"

#include "render/takram_cloud_cube_hlsl.hpp"
#include "render/takram_cloud_cube_uniforms.hpp"
#include "rhi/dx12_shaders.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <numbers>
#include <span>

namespace e3d::dx12 {
namespace {

constexpr auto kFormat = DXGI_FORMAT_R16G16B16A16_FLOAT;
constexpr auto kSize = TakramCloudCube::kFaceSize;
constexpr float kBlack[4]{};
constexpr float kDepth[4]{1.0f, 0.0f, 0.0f, 0.0f};

// The projection, face order and up vectors are those of Three r185
// CubeCamera's WebGL branch. Atlas and cube images preserve Web row order.
const glm::dmat4 kProjection = glm::perspectiveRH_NO(-std::numbers::pi * 0.5, 1.0, 0.1, 200000.0);
const glm::dmat4 kInverseProjection = glm::inverse(kProjection);
const std::array<glm::dvec3, 6> kFaceDirections{{
    {1, 0, 0}, {-1, 0, 0}, {0, 1, 0}, {0, -1, 0}, {0, 0, 1}, {0, 0, -1},
}};
const std::array<glm::dvec3, 6> kFaceUp{{
    {0, 1, 0}, {0, 1, 0}, {0, 0, -1}, {0, 0, 1}, {0, 1, 0}, {0, 1, 0},
}};

// CommercialSky's linear HDR face copy. The physical aerial pass is rendered
// at its original half-float precision before the exposure multiplication.
constexpr const char* kCopyShaders = R"HLSL(
cbuffer CloudCopyCB : register(b0) {float4 uExposure;}
Texture2D<float4> gAerial : register(t0);
Texture2D<float4> gCloud : register(t1);
SamplerState gLinear : register(s0);
struct CopyVarying {float4 position : SV_Position; float2 uv : TEXCOORD0;};
CopyVarying vs_cloud_copy(uint vertex : SV_VertexID) {
    CopyVarying o;
    o.uv = float2((vertex << 1) & 2u, vertex & 2u);
    o.position = float4(o.uv.x * 2.0 - 1.0, 1.0 - o.uv.y * 2.0, 0.0, 1.0);
    return o;
}
float4 ps_cloud_copy(CopyVarying input) : SV_Target0 {
    const float3 sky = gAerial.SampleLevel(gLinear, input.uv, 0).rgb;
    const float clear = 1.0 - saturate(gCloud.SampleLevel(gLinear, input.uv, 0).a * uExposure.y);
    return float4(sky * uExposure.x, uExposure.z > 0.0 ? clear : 1.0);
}
)HLSL";

D3D12_STATIC_SAMPLER_DESC cloud_sampler(uint32_t slot, bool ray) {
    D3D12_STATIC_SAMPLER_DESC sampler{};
    sampler.Filter = ray && slot == 5 ? D3D12_FILTER_MIN_MAG_MIP_POINT : D3D12_FILTER_MIN_MAG_MIP_LINEAR;
    sampler.AddressU = sampler.AddressV = sampler.AddressW =
        ray && slot >= 5 && slot <= 8 ? D3D12_TEXTURE_ADDRESS_MODE_WRAP : D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
    sampler.MaxAnisotropy = 1;
    sampler.ComparisonFunc = D3D12_COMPARISON_FUNC_NEVER;
    sampler.MaxLOD = D3D12_FLOAT32_MAX;
    sampler.ShaderRegister = slot;
    return sampler;
}

bool create_root(ID3D12Device* device, std::span<D3D12_ROOT_PARAMETER> parameters,
                 std::span<D3D12_STATIC_SAMPLER_DESC> samplers, bool input_layout,
                 ComPtr<ID3D12RootSignature>& root, std::string& error) {
    const D3D12_ROOT_SIGNATURE_DESC signature{static_cast<UINT>(parameters.size()), parameters.data(),
        static_cast<UINT>(samplers.size()), samplers.data(),
        input_layout ? D3D12_ROOT_SIGNATURE_FLAG_ALLOW_INPUT_ASSEMBLER_INPUT_LAYOUT : D3D12_ROOT_SIGNATURE_FLAG_NONE};
    ComPtr<ID3DBlob> bytecode, diagnostics;
    HRESULT status = D3D12SerializeRootSignature(&signature, D3D_ROOT_SIGNATURE_VERSION_1, &bytecode, &diagnostics);
    if (SUCCEEDED(status)) {
        status = device->CreateRootSignature(0, bytecode->GetBufferPointer(), bytecode->GetBufferSize(), IID_PPV_ARGS(&root));
    }
    if (SUCCEEDED(status)) return true;
    error = diagnostics ? static_cast<const char*>(diagnostics->GetBufferPointer()) : hr_to_string(status, "Takram cube root");
    return false;
}

bool create_pipeline(ID3D12Device* device, ID3D12RootSignature* root,
                     const char* vs, const char* ps, const char* vs_entry, const char* ps_entry,
                     uint32_t targets, uint32_t inputs, ComPtr<ID3D12PipelineState>& pipeline, std::string& error) {
    ComPtr<ID3DBlob> vertex, pixel;
    if (!compile_dx12_hlsl(vs, vs_entry, "vs_5_1", vertex, error)
        || !compile_dx12_hlsl(ps, ps_entry, "ps_5_1", pixel, error)) return false;
    constexpr D3D12_INPUT_ELEMENT_DESC layout[]{
        {"TEXCOORD", 0, DXGI_FORMAT_R32G32B32_FLOAT, 0, 0, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 1, DXGI_FORMAT_R32G32B32_FLOAT, 0, 12, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
        {"TEXCOORD", 2, DXGI_FORMAT_R32G32_FLOAT, 0, 24, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
    };
    D3D12_GRAPHICS_PIPELINE_STATE_DESC d{};
    d.pRootSignature = root;
    d.VS = {vertex->GetBufferPointer(), vertex->GetBufferSize()};
    d.PS = {pixel->GetBufferPointer(), pixel->GetBufferSize()};
    if (inputs) d.InputLayout = {layout, inputs};
    d.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
    d.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
    d.RasterizerState.DepthClipEnable = TRUE;
    for (uint32_t layer = 0; layer < targets; ++layer) {
        auto& blend = d.BlendState.RenderTarget[layer];
        blend.SrcBlend = blend.SrcBlendAlpha = D3D12_BLEND_ONE;
        blend.DestBlend = blend.DestBlendAlpha = D3D12_BLEND_ZERO;
        blend.BlendOp = blend.BlendOpAlpha = D3D12_BLEND_OP_ADD;
        blend.LogicOp = D3D12_LOGIC_OP_NOOP;
        blend.RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
        d.RTVFormats[layer] = kFormat;
    }
    d.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_ALWAYS;
    d.SampleMask = UINT_MAX;
    d.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
    d.NumRenderTargets = targets;
    d.SampleDesc.Count = 1;
    const HRESULT status = device->CreateGraphicsPipelineState(&d, IID_PPV_ARGS(&pipeline));
    if (SUCCEEDED(status)) return true;
    error = hr_to_string(status, "Takram cube graphics pipeline");
    return false;
}

bool create_cloud_program(ID3D12Device* device, bool ray, ComPtr<ID3D12RootSignature>& root,
                          ComPtr<ID3D12PipelineState>& pipeline, std::string& error) {
    D3D12_DESCRIPTOR_RANGE ranges[2]{{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 3, 0, 0, 0},
        {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 11, 0, 0, 0}};
    D3D12_ROOT_PARAMETER parameters[4]{};
    for (uint32_t i = 0; i < 2; ++i) {
        const auto visibility = i == 0 ? D3D12_SHADER_VISIBILITY_VERTEX : D3D12_SHADER_VISIBILITY_PIXEL;
        parameters[i].ParameterType = D3D12_ROOT_PARAMETER_TYPE_CBV;
        parameters[i].Descriptor = {0, 0};
        parameters[i].ShaderVisibility = visibility;
        parameters[i + 2].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        parameters[i + 2].DescriptorTable = {1, &ranges[i]};
        parameters[i + 2].ShaderVisibility = visibility;
    }
    std::array<D3D12_STATIC_SAMPLER_DESC, 11> samplers;
    for (uint32_t slot = 0; slot < samplers.size(); ++slot) samplers[slot] = cloud_sampler(slot, ray);
    return create_root(device, parameters, samplers, true, root, error)
        && create_pipeline(device, root.Get(), ray ? kTakramCloudRayVertexHlsl : kTakramCloudAerialVertexHlsl,
            ray ? kTakramCloudRayPixelHlsl : kTakramCloudAerialPixelHlsl, "main", "main",
            ray ? 2u : 1u, ray ? 1u : 3u, pipeline, error);
}

bool create_copy_program(ID3D12Device* device, ComPtr<ID3D12RootSignature>& root,
                         ComPtr<ID3D12PipelineState>& pipeline, std::string& error) {
    D3D12_DESCRIPTOR_RANGE range{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 2, 0, 0, 0};
    D3D12_ROOT_PARAMETER params[2]{};
    params[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
    params[0].Constants = {0, 0, 4};
    params[0].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    params[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
    params[1].DescriptorTable = {1, &range};
    params[1].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    auto sampler = cloud_sampler(0, false);
    return create_root(device, params, std::span(&sampler, 1), false, root, error)
        && create_pipeline(device, root.Get(), kCopyShaders, kCopyShaders, "vs_cloud_copy", "ps_cloud_copy", 1, 0, pipeline, error);
}

struct TextureBinding {
    ID3D12Resource* resource{};
    D3D12_SRV_DIMENSION dimension = D3D12_SRV_DIMENSION_TEXTURE2D;
};

DescriptorHandle texture_table(Dx12Device& device, std::initializer_list<TextureBinding> textures) {
    DescriptorHandle head{};
    for (const auto& item : textures) {
        const auto slot = device.srv_heap().allocate();
        if (!slot.cpu.ptr) return {};
        if (!head.cpu.ptr) head = slot;
        D3D12_SHADER_RESOURCE_VIEW_DESC d{};
        d.ViewDimension = item.dimension;
        d.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
        const auto description = item.resource ? item.resource->GetDesc() : D3D12_RESOURCE_DESC{};
        const auto mips = item.resource ? description.MipLevels : 1;
        d.Format = item.resource ? description.Format : kFormat;
        if (item.dimension == D3D12_SRV_DIMENSION_TEXTURE3D) d.Texture3D.MipLevels = mips;
        else if (item.dimension == D3D12_SRV_DIMENSION_TEXTURECUBE) d.TextureCube.MipLevels = mips;
        else if (item.dimension == D3D12_SRV_DIMENSION_TEXTURE2DARRAY) {
            d.Texture2DArray.MipLevels = mips;
            d.Texture2DArray.ArraySize = description.DepthOrArraySize;
        } else d.Texture2D.MipLevels = mips;
        device.device()->CreateShaderResourceView(item.resource, &d, slot.cpu);
    }
    return head;
}

template<typename T>
D3D12_GPU_VIRTUAL_ADDRESS write_uniforms(DynamicUploadArena& arena, const T& value) {
    const auto slot = arena.allocate(sizeof(T));
    if (slot.cpu_ptr) std::memcpy(slot.cpu_ptr, &value, sizeof(T));
    return slot.gpu_addr;
}


}  // namespace

bool takram_sky_lighting_key_matches(const TakramSkySnapshot& lhs, const TakramSkySnapshot& rhs) {
    const auto a = glm::round(lhs.sun_world * 1000.0), b = glm::round(rhs.sun_world * 1000.0);
    return a == b && std::round(lhs.coverage * 100.0) == std::round(rhs.coverage * 100.0)
        && lhs.altitude_m == rhs.altitude_m && lhs.exposure == rhs.exposure
        && std::round(lhs.night * 1000.0) == std::round(rhs.night * 1000.0)
        && lhs.visible == rhs.visible && lhs.aurora == rhs.aurora && lhs.painter == rhs.painter;
}

bool TakramCloudCube::initialize(Dx12Device& device, const std::string& application_root,
                                 const AtmosphereLuts& atmosphere, std::string& error) {
    if (!atmosphere.ready()) {
        error = "The original atmosphere lookup textures are required for the Takram cloud cube";
        return false;
    }
    if (!resources_.initialize(device, application_root, error) || !shadows_.initialize(device, error)
        || !create_cloud_program(device.device(), true, ray_stage_.root, ray_stage_.pipeline, error)
        || !create_cloud_program(device.device(), false, aerial_stage_.root, aerial_stage_.pipeline, error)
        || !create_copy_program(device.device(), copy_root_, copy_pipeline_, error)) return false;

    if (!create_render_target_2d(device, kSize, kSize, kFormat, false, cloud_)
        || !create_render_target_2d(device, kSize, kSize, kFormat, false, velocity_)
        || !create_render_target_2d(device, kSize, kSize, kFormat, false, aerial_)
        || !create_render_target_2d(device, 1, 1, kFormat, false, black_, kBlack)
        || !create_render_target_2d(device, 1, 1, DXGI_FORMAT_R32_FLOAT, false, far_depth_, kDepth)) {
        error = "Failed to allocate the Takram cloud capture surfaces";
        return false;
    }
    const float vertices[]{-1, -1, 0, 0, 0, 0, 0, 0, 3, -1, 0, 0, 0, 0, 2, 0, -1, 3, 0, 0, 0, 0, 0, 2};
    if (!upload_static_mesh(device, vertices, 3, 8 * sizeof(float), nullptr, 0, fullscreen_)
        || !device.execute_immediate([&](ID3D12GraphicsCommandList* command) {
            for (auto* target : {&black_, &far_depth_}) {
                transition_resource(command, target->resource.Get(), target->state, D3D12_RESOURCE_STATE_RENDER_TARGET);
                command->ClearRenderTargetView(target->rtv.cpu, target == &black_ ? kBlack : kDepth, 0, nullptr);
                transition_resource(command, target->resource.Get(), target->state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
            }
        })) {
        error = "Failed to initialize the Takram full-screen sky passes";
        return false;
    }

    D3D12_HEAP_PROPERTIES heap{};
    heap.Type = D3D12_HEAP_TYPE_DEFAULT;
    D3D12_RESOURCE_DESC description{};
    description.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D;
    description.Width = description.Height = kSize;
    description.DepthOrArraySize = kFaceCount;
    description.MipLevels = 1;
    description.Format = kFormat;
    description.SampleDesc.Count = 1;
    description.Flags = D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET;
    for (auto& cube : cubes_) {
        if (FAILED(device.device()->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &description,
            D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE, nullptr, IID_PPV_ARGS(&cube.texture)))) {
            error = "Failed to allocate the published Takram cube";
            return false;
        }
        for (uint32_t face = 0; face < kFaceCount; ++face) {
            const auto target = device.rtv_heap().allocate();
            if (!target.cpu.ptr) {
                error = "Failed to allocate the Takram cube face descriptors";
                return false;
            }
            cube.targets[face] = target.cpu;
            D3D12_RENDER_TARGET_VIEW_DESC view{};
            view.Format = kFormat;
            view.ViewDimension = D3D12_RTV_DIMENSION_TEXTURE2DARRAY;
            view.Texture2DArray.FirstArraySlice = face;
            view.Texture2DArray.ArraySize = 1;
            device.device()->CreateRenderTargetView(cube.texture.Get(), &view, target.cpu);
        }
    }

    constexpr auto cube = D3D12_SRV_DIMENSION_TEXTURECUBE;
    for (uint32_t i = 0; i < cubes_.size(); ++i) {
        pairs_[i] = texture_table(device, {{cubes_[i].texture.Get(), cube}, {cubes_[(i + 2) % 3].texture.Get(), cube}});
    }
    pairs_[3] = texture_table(device, {{cubes_[1].texture.Get(), cube}, {cubes_[1].texture.Get(), cube}});

    constexpr auto volume = D3D12_SRV_DIMENSION_TEXTURE3D;
    const TextureBinding empty_volume{nullptr, volume}, empty_plane{};
    const TextureBinding transmittance{atmosphere.transmittance()}, scattering{atmosphere.scattering(), volume};
    const TextureBinding irradiance{resources_.texture(TakramCloudTexture::Irradiance)};
    const TextureBinding higher{resources_.texture(TakramCloudTexture::HigherOrderScattering), volume};
    const TextureBinding stbn{resources_.texture(TakramCloudTexture::Stbn), volume};
    const TextureBinding weather{resources_.texture(TakramCloudTexture::Weather)};
    const TextureBinding shape{resources_.texture(TakramCloudTexture::Shape), volume};
    const TextureBinding detail{resources_.texture(TakramCloudTexture::Detail), volume};
    const TextureBinding shadow{shadows_.texture(), D3D12_SRV_DIMENSION_TEXTURE2DARRAY};
    const TextureBinding depth{far_depth_.resource.Get()}, black{black_.resource.Get()}, overlay{cloud_.resource.Get()};
    ray_stage_.vertex_srv = texture_table(device, {empty_volume, transmittance, irradiance}).gpu;
    ray_stage_.pixel_srv = texture_table(device, {irradiance, transmittance, scattering, empty_volume,
        higher, stbn, weather, shape, detail, depth, shadow}).gpu;
    aerial_stage_.vertex_srv = texture_table(device, {empty_plane, empty_plane, empty_plane}).gpu;
    aerial_stage_.pixel_srv = texture_table(device, {overlay, black, depth, transmittance, scattering,
        empty_volume, higher, overlay, empty_plane, empty_plane, empty_plane}).gpu;
    copy_inputs_ = texture_table(device, {{aerial_.resource.Get()}, overlay}).gpu;
    if (!ray_stage_.vertex_srv.ptr || !ray_stage_.pixel_srv.ptr || !aerial_stage_.vertex_srv.ptr
        || !aerial_stage_.pixel_srv.ptr || !copy_inputs_.ptr
        || std::any_of(pairs_.begin(), pairs_.end(), [](const auto& pair) {return !pair.gpu.ptr;})) {
        error = "Failed to allocate the Takram cube texture bindings";
        return false;
    }
    cloud_srv_ = {copy_inputs_.ptr + device.srv_heap().descriptor_size()};
    return true;
}

bool TakramCloudCube::render_face(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena,
                                  const TakramSkySnapshot& snapshot, uint32_t face, const TakramSkyFacePass& compose,
                                  const TakramSkyAerialPass& overlay) {
    const auto view = glm::lookAtRH(snapshot.camera_position, snapshot.camera_position + kFaceDirections[face], kFaceUp[face]);
    const auto world = glm::inverse(view);
    TakramCloudFrame frame;
    frame.camera_world = world;
    frame.inverse_webgl_projection = kInverseProjection;
    frame.sun_world = snapshot.sun_world;
    frame.wind = snapshot.wind;
    frame.time = snapshot.time;
    frame.altitude_m = snapshot.altitude_m;
    frame.coverage = snapshot.coverage;
    frame.frame = ++frame_;
    if (!shadows_.render(command, arena, resources_, frame)) return false;

    const glm::vec3 sun(snapshot.sun_world.x, -snapshot.sun_world.z, snapshot.sun_world.y);
    const auto base = static_cast<float>(50.0 + snapshot.altitude_m);
    TakramCloudRayVertexUniforms ray_vertex;
    ray_vertex.inverseProjectionMatrix = glm::mat4(kInverseProjection);
    ray_vertex.inverseViewMatrix = glm::mat4(world);
    ray_vertex.cameraPosition = glm::vec3(snapshot.camera_position);
    ray_vertex.sunDirection = sun;
    ray_vertex.minHeight = base;
    ray_vertex.maxHeight = base + 6600.0f;

    TakramCloudRayPixelUniforms ray_pixel;
    ray_pixel.frame = static_cast<int32_t>(frame.frame);
    ray_pixel.sunDirection = sun;
    ray_pixel.localWeatherOffset = glm::vec2(glm::dvec2(frame.wind.x, -frame.wind.y) * frame.time / 24000.0);
    ray_pixel.coverage = snapshot.coverage;
    ray_pixel.shapeOffset = glm::vec3(glm::vec2(frame.wind * (-frame.time * 0.0003)), 0.0f);
    ray_pixel.minLayerHeights = base + glm::vec4(0.0f, 250.0f, 6100.0f, 0.0f);
    ray_pixel.maxLayerHeights = ray_pixel.minLayerHeights + glm::vec4(650.0f, 1200.0f, 500.0f, 0.0f);
    ray_pixel.minIntervalHeights = glm::vec3(base + 1450.0f, 0.0f, 0.0f);
    ray_pixel.maxIntervalHeights = glm::vec3(base + 6100.0f, 0.0f, 0.0f);
    ray_pixel.minHeight = ray_vertex.minHeight;
    ray_pixel.maxHeight = ray_vertex.maxHeight;
    ray_pixel.shadowTopHeight = base + 1450.0f;
    ray_pixel.viewMatrix = glm::mat4(view);
    const auto reprojection = kProjection * (frame_ > 1 ? previous_view_ : view);
    ray_pixel.reprojectionMatrix = glm::mat4(reprojection);
    ray_pixel.viewReprojectionMatrix = glm::mat4(reprojection * world);
    ray_pixel.cameraHeight = takram_cloud_camera_height(snapshot.camera_position);
    for (uint32_t i = 0; i < kCloudShadowCascades; ++i) {
        const auto& cascade = shadows_.cascades()[i];
        ray_pixel.shadowIntervals[i] = glm::vec4(glm::vec2(cascade.interval), 0.0f, 0.0f);
        ray_pixel.shadowMatrices[i] = glm::mat4(cascade.matrix);
    }

    TakramCloudAerialVertexUniforms aerial_vertex;
    aerial_vertex.e1InverseViewMatrix = ray_vertex.inverseViewMatrix;
    aerial_vertex.e1InverseProjectionMatrix = ray_vertex.inverseProjectionMatrix;
    aerial_vertex.e1CameraPosition = ray_vertex.cameraPosition;
    TakramCloudAerialPixelUniforms aerial_pixel;
    aerial_pixel.e1ProjectionMatrix = glm::mat4(kProjection);
    aerial_pixel.e1InverseProjectionMatrix = ray_vertex.inverseProjectionMatrix;
    aerial_pixel.e1InverseViewMatrix = ray_vertex.inverseViewMatrix;
    aerial_pixel.e1SunDirection = sun;
    aerial_pixel.e1MoonDirection = -sun;

    const auto ray_vs = write_uniforms(arena, ray_vertex), ray_ps = write_uniforms(arena, ray_pixel);
    const auto aerial_vs = write_uniforms(arena, aerial_vertex), aerial_ps = write_uniforms(arena, aerial_pixel);
    if (!ray_vs || !ray_ps || !aerial_vs || !aerial_ps) return false;
    const D3D12_VIEWPORT viewport{0.0f, 0.0f, kSize, kSize, 0.0f, 1.0f};
    const D3D12_RECT scissor{0, 0, kSize, kSize};
    command->RSSetViewports(1, &viewport);
    command->RSSetScissorRects(1, &scissor);
    command->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    command->IASetVertexBuffers(0, 1, &fullscreen_.vbv);
    auto draw = [&](const Stage& stage, D3D12_GPU_VIRTUAL_ADDRESS vs, D3D12_GPU_VIRTUAL_ADDRESS ps) {
        command->SetGraphicsRootSignature(stage.root.Get());
        command->SetPipelineState(stage.pipeline.Get());
        command->SetGraphicsRootConstantBufferView(0, vs);
        command->SetGraphicsRootConstantBufferView(1, ps);
        command->SetGraphicsRootDescriptorTable(2, stage.vertex_srv);
        command->SetGraphicsRootDescriptorTable(3, stage.pixel_srv);
        command->DrawInstanced(3, 1, 0, 0);
    };
    transition_resource(command, cloud_.resource.Get(), cloud_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
    transition_resource(command, velocity_.resource.Get(), velocity_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
    const D3D12_CPU_DESCRIPTOR_HANDLE ray_targets[]{cloud_.rtv.cpu, velocity_.rtv.cpu};
    command->OMSetRenderTargets(_countof(ray_targets), ray_targets, FALSE, nullptr);
    draw(ray_stage_, ray_vs, ray_ps);
    transition_resource(command, cloud_.resource.Get(), cloud_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);

    transition_resource(command, aerial_.resource.Get(), aerial_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
    command->OMSetRenderTargets(1, &aerial_.rtv.cpu, FALSE, nullptr);
    draw(aerial_stage_, aerial_vs, aerial_ps);
    const TakramSkyAerialFrame aerial_frame{snapshot, world, kProjection, cloud_srv_, aerial_.rtv.cpu, kSize, kSize};
    const bool overlay_ok = !overlay || overlay(command, arena, aerial_frame);
    transition_resource(command, aerial_.resource.Get(), aerial_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    if (!overlay_ok) return false;

    const auto& back = cubes_[(front_ + 1) % 3];
    D3D12_RESOURCE_BARRIER barrier{};
    barrier.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
    barrier.Transition = {back.texture.Get(), face, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE, D3D12_RESOURCE_STATE_RENDER_TARGET};
    command->ResourceBarrier(1, &barrier);
    const auto night_fade = static_cast<float>(1.0 - glm::smoothstep(0.1, 0.8, snapshot.night));
    command->OMSetRenderTargets(1, &back.targets[face], FALSE, nullptr);
    const TakramSkyFace capture{snapshot, world, kInverseProjection, copy_inputs_, back.targets[face], face, night_fade};
    if (!compose || !compose(command, capture)) {
        const glm::vec4 exposure(static_cast<float>(snapshot.exposure), night_fade, snapshot.cloud_alpha ? 1.0f : 0.0f, 0.0f);
        command->SetGraphicsRootSignature(copy_root_.Get());
        command->SetPipelineState(copy_pipeline_.Get());
        command->SetGraphicsRoot32BitConstants(0, 4, &exposure, 0);
        command->SetGraphicsRootDescriptorTable(1, copy_inputs_);
        command->DrawInstanced(3, 1, 0, 0);
    }
    std::swap(barrier.Transition.StateBefore, barrier.Transition.StateAfter);
    command->ResourceBarrier(1, &barrier);
    previous_view_ = view;
    return true;
}

bool TakramCloudCube::update(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena,
                             const TakramSkySnapshot& snapshot, std::string& error, const TakramSkyFacePass& compose,
                             const TakramSkyAerialPass& overlay) {
    if (!snapshot.visible) {
        next_face_ = 0;
        return true;
    }
    if (!copy_pipeline_) {
        error = "The Takram cloud cube is unavailable";
        return false;
    }
    const double now_ms = snapshot.clock * 1000.0;
    const double interval_ms = snapshot.coverage > 0.03f ? 66.0 : 250.0;
    const bool face_due = now_ms - last_face_ms_ >= interval_ms || now_ms < last_face_ms_;
    if (!can_bypass_night(snapshot) && (!ready() || face_due)) {
        if (next_face_ == 0) pending_ = snapshot;
        last_face_ms_ = now_ms;
        const uint32_t count = ready() ? 1 : kFaceCount - next_face_;
        const auto previous_view = previous_view_;
        const auto previous_frame = frame_;
        for (uint32_t i = 0; i < count; ++i) {
            if (!render_face(command, arena, pending_, next_face_, compose, overlay)) {
                // A failed recording may be discarded with the entire command list.
                // Start the next capture with a fresh six-face transaction.
                next_face_ = 0;
                previous_view_ = previous_view;
                frame_ = previous_frame;
                error = "Failed to record a Takram cloud cube face";
                return false;
            }
            ++next_face_;
        }
        if (next_face_ == kFaceCount) {
            if (ready()) cycle_ms_ = std::clamp(now_ms - publication_ms_, 33.0, 2000.0);
            if (!ready() || !takram_sky_lighting_key_matches(published_, pending_)) ++lighting_revision_;
            front_ = (front_ + 1) % 3;
            publication_ms_ = now_ms;
            published_ = pending_;
            ++generation_;
            next_face_ = 0;
        }
    }
    mix_ = ready() ? static_cast<float>(std::clamp((now_ms - publication_ms_) / cycle_ms_, 0.0, 1.0)) : 1.0f;
    return true;
}

bool TakramCloudCube::can_bypass_night(const TakramSkySnapshot& snapshot) const {
    const double cloud_fade = 1.0 - glm::smoothstep(0.1, 0.8, snapshot.night);
    return cloud_fade <= 0.001 && !snapshot.aurora && !snapshot.view_moved && !snapshot.view_resized
        && !snapshot.view_lighting_changed
        && next_face_ == 0 && ready() && takram_sky_lighting_key_matches(snapshot, published_);
}

}  // namespace e3d::dx12
