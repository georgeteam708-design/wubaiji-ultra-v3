#include "render/takram_cloud_view.hpp"

#include "render/takram_cloud_view_hlsl.hpp"
#include "render/takram_cloud_view_uniforms.hpp"
#include "rhi/dx12_shaders.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <span>

namespace e3d::dx12 {
namespace {

constexpr auto kFormat = DXGI_FORMAT_R16G16B16A16_FLOAT;
constexpr auto kRead = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;
constexpr auto kWrite = D3D12_RESOURCE_STATE_RENDER_TARGET;
constexpr auto kArray = D3D12_SRV_DIMENSION_TEXTURE2DARRAY;
constexpr auto kVolume = D3D12_SRV_DIMENSION_TEXTURE3D;
constexpr float kBlack[4]{};
constexpr float kFar[4]{1.0f, 0.0f, 0.0f, 0.0f};

constexpr uint32_t kCloudTraceStride = 3;
constexpr double kCloudViewScale = 0.88;
constexpr double kCloudViewPixelBudget = 1920.0 * 1080.0;
// Cover the full 3x3 footprint while spacing consecutive tracing offsets apart.
constexpr std::array<uint32_t, 9> kCloudResolvePhases{4, 0, 8, 2, 6, 1, 7, 3, 5};

uint32_t cloud_ray_extent(uint32_t resolved_extent) {
    return (resolved_extent + kCloudTraceStride - 1) / kCloudTraceStride;
}

struct TextureBinding {
    ID3D12Resource* resource = nullptr;
    D3D12_SRV_DIMENSION dimension = D3D12_SRV_DIMENSION_TEXTURE2D;
};

DescriptorHandle reserve_table(Dx12Device& device, uint32_t count) {
    auto& heap = device.srv_heap();
    if (heap.capacity() - heap.used() < count) return {};
    const auto table = heap.allocate();
    for (uint32_t i = 1; i < count; ++i) heap.allocate();
    return table;
}

void set_table(Dx12Device& device, const DescriptorHandle& table, std::initializer_list<TextureBinding> textures) {
    uint32_t index = table.index;
    for (const auto& binding : textures) {
        const auto desc = binding.resource ? binding.resource->GetDesc() : D3D12_RESOURCE_DESC{};
        D3D12_SHADER_RESOURCE_VIEW_DESC srv{};
        srv.Format = binding.resource ? desc.Format : kFormat;
        srv.ViewDimension = binding.dimension;
        srv.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
        const auto mips = binding.resource ? desc.MipLevels : 1;
        if (binding.dimension == kVolume) {
            srv.Texture3D.MipLevels = mips;
        } else if (binding.dimension == kArray) {
            srv.Texture2DArray.MipLevels = mips;
            srv.Texture2DArray.ArraySize = desc.DepthOrArraySize;
        } else {
            srv.Texture2D.MipLevels = mips;
        }
        device.device()->CreateShaderResourceView(binding.resource, &srv, device.srv_heap().at(index++).cpu);
    }
}

bool create_target(ID3D12Device* device, uint32_t width, uint32_t height, uint32_t layers,
                   DXGI_FORMAT format, const float clear[4], std::span<const D3D12_CPU_DESCRIPTOR_HANDLE> views,
                   ComPtr<ID3D12Resource>& texture) {
    D3D12_HEAP_PROPERTIES heap{};
    heap.Type = D3D12_HEAP_TYPE_DEFAULT;
    heap.CreationNodeMask = heap.VisibleNodeMask = 1;
    D3D12_RESOURCE_DESC desc{};
    desc.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D;
    desc.Width = width;
    desc.Height = height;
    desc.DepthOrArraySize = static_cast<UINT16>(layers);
    desc.MipLevels = 1;
    desc.Format = format;
    desc.SampleDesc.Count = 1;
    desc.Flags = D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET;
    D3D12_CLEAR_VALUE default_clear{format};
    std::copy_n(clear, 4, default_clear.Color);
    if (FAILED(device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &desc, kRead,
                                              &default_clear, IID_PPV_ARGS(&texture)))) return false;
    for (uint32_t i = 0; i < layers; ++i) {
        D3D12_RENDER_TARGET_VIEW_DESC rtv{};
        rtv.Format = format;
        rtv.ViewDimension = layers == 1 ? D3D12_RTV_DIMENSION_TEXTURE2D : D3D12_RTV_DIMENSION_TEXTURE2DARRAY;
        if (layers > 1) {
            rtv.Texture2DArray.FirstArraySlice = i;
            rtv.Texture2DArray.ArraySize = 1;
        }
        device->CreateRenderTargetView(texture.Get(), &rtv, views[i]);
    }
    return true;
}

D3D12_STATIC_SAMPLER_DESC make_sampler(uint32_t slot, uint32_t first_wrap, uint32_t last_wrap) {
    D3D12_STATIC_SAMPLER_DESC sampler{};
    sampler.Filter = first_wrap && slot == first_wrap ? D3D12_FILTER_MIN_MAG_MIP_POINT : D3D12_FILTER_MIN_MAG_MIP_LINEAR;
    sampler.AddressU = sampler.AddressV = sampler.AddressW = first_wrap && slot >= first_wrap && slot <= last_wrap
        ? D3D12_TEXTURE_ADDRESS_MODE_WRAP : D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
    sampler.MaxAnisotropy = 1;
    sampler.ComparisonFunc = D3D12_COMPARISON_FUNC_NEVER;
    sampler.MaxLOD = D3D12_FLOAT32_MAX;
    sampler.ShaderRegister = slot;
    return sampler;
}

template<typename T>
D3D12_GPU_VIRTUAL_ADDRESS upload(DynamicUploadArena& arena, const T& data) {
    const auto entry = arena.allocate(sizeof(data));
    if (entry.cpu_ptr) std::memcpy(entry.cpu_ptr, &data, sizeof(data));
    return entry.gpu_addr;
}

void viewport(ID3D12GraphicsCommandList* command, uint32_t width, uint32_t height) {
    const D3D12_VIEWPORT view{0.0f, 0.0f, static_cast<float>(width), static_cast<float>(height), 0.0f, 1.0f};
    const D3D12_RECT scissor{0, 0, static_cast<LONG>(width), static_cast<LONG>(height)};
    command->RSSetViewports(1, &view);
    command->RSSetScissorRects(1, &scissor);
}

}  // namespace

bool TakramCloudView::initialize(Dx12Device& device, const TakramCloudResources& resources,
                                 const AtmosphereLuts& atmosphere, std::string& error) {
    if (!resources.ready() || !atmosphere.ready()) {
        error = "Takram cloud view requires the original cloud and atmosphere textures";
        return false;
    }
    const auto create_program = [&](Program& output, const char* vs, const char* ps, uint32_t target_count,
                                    uint32_t pixel_count, bool vertex_constants, bool vertex_textures,
                                    uint32_t first_wrap = 0, uint32_t last_wrap = 0) {
        output.pixel_views = pixel_count;
        output.vertex_constants = vertex_constants;
        output.vertex_textures = vertex_textures;
        ComPtr<ID3DBlob> vertex, pixel;
        if (!compile_dx12_hlsl(vs, "main", "vs_5_1", vertex, error)
            || !compile_dx12_hlsl(ps, "main", "ps_5_1", pixel, error)) return false;
        D3D12_DESCRIPTOR_RANGE ranges[]{
            {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 3, 0, 0, 0},
            {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, pixel_count, 0, 0, 0},
        };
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
        std::array<D3D12_STATIC_SAMPLER_DESC, 11> samplers{};
        for (uint32_t i = 0; i < pixel_count; ++i) samplers[i] = make_sampler(i, first_wrap, last_wrap);
        const D3D12_ROOT_SIGNATURE_DESC signature{4, parameters, pixel_count, samplers.data(),
                                                 D3D12_ROOT_SIGNATURE_FLAG_ALLOW_INPUT_ASSEMBLER_INPUT_LAYOUT};
        ComPtr<ID3DBlob> bytes, diagnostic;
        auto status = D3D12SerializeRootSignature(&signature, D3D_ROOT_SIGNATURE_VERSION_1, &bytes, &diagnostic);
        if (SUCCEEDED(status)) {
            status = device.device()->CreateRootSignature(0, bytes->GetBufferPointer(), bytes->GetBufferSize(),
                                                          IID_PPV_ARGS(&output.root));
        }
        if (FAILED(status)) {
            error = diagnostic ? static_cast<const char*>(diagnostic->GetBufferPointer()) : hr_to_string(status, "Takram view root");
            return false;
        }
        constexpr D3D12_INPUT_ELEMENT_DESC layout[]{
            {"TEXCOORD", 0, DXGI_FORMAT_R32G32B32_FLOAT, 0, 0, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
            {"TEXCOORD", 1, DXGI_FORMAT_R32G32B32_FLOAT, 0, 12, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
            {"TEXCOORD", 2, DXGI_FORMAT_R32G32_FLOAT, 0, 24, D3D12_INPUT_CLASSIFICATION_PER_VERTEX_DATA, 0},
        };
        D3D12_GRAPHICS_PIPELINE_STATE_DESC pipeline{};
        pipeline.pRootSignature = output.root.Get();
        pipeline.VS = {vertex->GetBufferPointer(), vertex->GetBufferSize()};
        pipeline.PS = {pixel->GetBufferPointer(), pixel->GetBufferSize()};
        pipeline.InputLayout = {layout, vertex_constants && !vertex_textures ? 3u : 1u};
        pipeline.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
        pipeline.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
        pipeline.RasterizerState.DepthClipEnable = TRUE;
        for (uint32_t i = 0; i < target_count; ++i) {
            auto& blend = pipeline.BlendState.RenderTarget[i];
            blend.SrcBlend = blend.SrcBlendAlpha = D3D12_BLEND_ONE;
            blend.DestBlend = blend.DestBlendAlpha = D3D12_BLEND_ZERO;
            blend.BlendOp = blend.BlendOpAlpha = D3D12_BLEND_OP_ADD;
            blend.LogicOp = D3D12_LOGIC_OP_NOOP;
            blend.RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
            pipeline.RTVFormats[i] = kFormat;
        }
        pipeline.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_ALWAYS;
        pipeline.SampleMask = UINT_MAX;
        pipeline.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
        pipeline.NumRenderTargets = target_count;
        pipeline.SampleDesc.Count = 1;
        status = device.device()->CreateGraphicsPipelineState(&pipeline, IID_PPV_ARGS(&output.pipeline));
        if (SUCCEEDED(status)) return true;
        error = hr_to_string(status, "Takram view graphics pipeline");
        return false;
    };
    if (!create_program(shadow_program_, kTakramViewShadowVertexHlsl, kTakramViewShadowPixelHlsl, 4, 5, false, false, 1, 4)
        || !create_program(shadow_resolve_program_, kTakramViewShadowResolveVertexHlsl, kTakramViewShadowResolvePixelHlsl, 2, 3, false, false)
        || !create_program(ray_program_, kTakramViewRayVertexHlsl, kTakramViewRayPixelHlsl, 2, 11, true, true, 5, 8)
        || !create_program(resolve_program_, kTakramViewResolveVertexHlsl, kTakramViewResolvePixelHlsl, 1, 4, false, false)
        || !create_program(aerial_program_, kTakramViewAerialVertexHlsl, kTakramViewAerialPixelHlsl, 1, 8, true, false)) return false;

    if (!target_views_.init(device.device(), D3D12_DESCRIPTOR_HEAP_TYPE_RTV, 15, false)) {
        error = "Failed to allocate Takram view render-target descriptors";
        return false;
    }
    const auto reserve_targets = [&](Target& target, uint32_t count) {
        for (uint32_t i = 0; i < count; ++i) target.rtv[i] = target_views_.allocate().cpu;
    };
    reserve_targets(shadow_current_, 4);
    for (auto& history : shadow_history_) reserve_targets(history, 2);
    for (auto* target : {&low_color_, &low_depth_velocity_, &cloud_history_[0], &cloud_history_[1], &aerial_, &black_, &far_depth_}) {
        reserve_targets(*target, 1);
    }
    const bool initialized_targets =
        create_target(device.device(), kCloudShadowSize, kCloudShadowSize, 4, kFormat, kBlack, shadow_current_.rtv, shadow_current_.texture)
        && create_target(device.device(), kCloudShadowSize, kCloudShadowSize, 2, kFormat, kBlack, shadow_history_[0].rtv, shadow_history_[0].texture)
        && create_target(device.device(), kCloudShadowSize, kCloudShadowSize, 2, kFormat, kBlack, shadow_history_[1].rtv, shadow_history_[1].texture)
        && create_target(device.device(), 1, 1, 1, kFormat, kBlack, black_.rtv, black_.texture)
        && create_target(device.device(), 1, 1, 1, DXGI_FORMAT_R32_FLOAT, kFar, far_depth_.rtv, far_depth_.texture);
    if (!initialized_targets) {
        error = "Failed to allocate Takram view shadow or input targets";
        return false;
    }
    const auto clear = [&](ID3D12GraphicsCommandList* command, Target& target, const float color[4], uint32_t count) {
        transition_resource(command, target.texture.Get(), target.state, kWrite);
        for (uint32_t i = 0; i < count; ++i) command->ClearRenderTargetView(target.rtv[i], color, 0, nullptr);
        transition_resource(command, target.texture.Get(), target.state, kRead);
    };
    if (!device.execute_immediate([&](ID3D12GraphicsCommandList* command) {
            clear(command, black_, kBlack, 1);
            clear(command, far_depth_, kFar, 1);
            for (auto& history : shadow_history_) clear(command, history, kBlack, 2);
        })) {
        error = "Failed to initialize Takram view history textures";
        return false;
    }

    constexpr float triangle[]{-1, -1, 0, 0, 0, 0, 0, 0, 3, -1, 0, 0, 0, 0, 2, 0, -1, 3, 0, 0, 0, 0, 0, 2};
    if (!upload_static_mesh(device, triangle, 3, 8 * sizeof(float), nullptr, 0, fullscreen_)) {
        error = "Failed to upload the Takram view fullscreen triangle";
        return false;
    }
    bindings_.shadow_raycast = reserve_table(device, shadow_program_.pixel_views);
    bindings_.ray_vertex = reserve_table(device, 3);
    for (uint32_t i = 0; i < 2; ++i) {
        bindings_.shadow_resolve[i] = reserve_table(device, shadow_resolve_program_.pixel_views);
        bindings_.ray_pixel[i] = reserve_table(device, ray_program_.pixel_views);
        bindings_.cloud_resolve[i] = reserve_table(device, resolve_program_.pixel_views);
        bindings_.aerial[i] = reserve_table(device, aerial_program_.pixel_views);
        output_tables_[i] = reserve_table(device, 2);
        if (!bindings_.shadow_raycast.gpu.ptr || !bindings_.ray_vertex.gpu.ptr || !bindings_.shadow_resolve[i].gpu.ptr
            || !bindings_.ray_pixel[i].gpu.ptr || !bindings_.cloud_resolve[i].gpu.ptr || !bindings_.aerial[i].gpu.ptr
            || !output_tables_[i].gpu.ptr) {
            error = "Failed to allocate Takram view texture bindings";
            return false;
        }
    }
    const TextureBinding nil_plane{}, nil_volume{nullptr, kVolume};
    const TextureBinding weather{resources.texture(TakramCloudTexture::Weather)};
    const TextureBinding shape{resources.texture(TakramCloudTexture::Shape), kVolume};
    const TextureBinding detail{resources.texture(TakramCloudTexture::Detail), kVolume};
    const TextureBinding stbn{resources.texture(TakramCloudTexture::Stbn), kVolume};
    const TextureBinding irradiance{resources.texture(TakramCloudTexture::Irradiance)};
    const TextureBinding higher{resources.texture(TakramCloudTexture::HigherOrderScattering), kVolume};
    const TextureBinding transmittance{atmosphere.transmittance()}, scattering{atmosphere.scattering(), kVolume};
    const TextureBinding depth{far_depth_.texture.Get()}, current{shadow_current_.texture.Get(), kArray};
    set_table(device, bindings_.shadow_raycast, {nil_plane, stbn, weather, shape, detail});
    set_table(device, bindings_.ray_vertex, {nil_volume, transmittance, irradiance});
    for (uint32_t i = 0; i < 2; ++i) {
        const TextureBinding history{shadow_history_[i].texture.Get(), kArray};
        set_table(device, bindings_.shadow_resolve[i], {nil_plane, current, history});
        set_table(device, bindings_.ray_pixel[i], {irradiance, transmittance, scattering, nil_volume, higher,
                                                 stbn, weather, shape, detail, depth, history});
    }
    device_ = &device;
    resources_ = &resources;
    atmosphere_ = &atmosphere;
    return true;
}

bool TakramCloudView::resize(uint32_t width, uint32_t height, std::string& error) {
    // Other frames still sample these descriptors. Replace them only after
    // their work has completed, and reuse the same slots for every resize.
    if (width_ != 0) device_->wait_idle();
    std::array<Target*, 5> target_list{&low_color_, &low_depth_velocity_, &cloud_history_[0], &cloud_history_[1], &aerial_};
    std::array<ComPtr<ID3D12Resource>, 5> replacement;
    for (uint32_t i = 0; i < replacement.size(); ++i) {
        const uint32_t w = i < 2 ? cloud_ray_extent(width) : width;
        const uint32_t h = i < 2 ? cloud_ray_extent(height) : height;
        if (!create_target(device_->device(), w, h, 1, kFormat, kBlack, target_list[i]->rtv, replacement[i])) {
            error = "Failed to resize Takram cloud view history";
            width_ = height_ = 0;
            return false;
        }
    }
    for (uint32_t i = 0; i < replacement.size(); ++i) {
        auto& target = *target_list[i];
        target.texture = std::move(replacement[i]);
        target.state = kRead;
    }
    const TextureBinding nil_plane{}, nil_volume{nullptr, kVolume};
    const TextureBinding low{low_color_.texture.Get()}, velocity{low_depth_velocity_.texture.Get()};
    const TextureBinding aerial{aerial_.texture.Get()}, black{black_.texture.Get()}, depth{far_depth_.texture.Get()};
    const TextureBinding transmittance{atmosphere_->transmittance()}, scattering{atmosphere_->scattering(), kVolume};
    const TextureBinding higher{resources_->texture(TakramCloudTexture::HigherOrderScattering), kVolume};
    for (uint32_t i = 0; i < 2; ++i) {
        const TextureBinding history{cloud_history_[i].texture.Get()};
        set_table(*device_, bindings_.cloud_resolve[i], {nil_plane, low, velocity, history});
        set_table(*device_, bindings_.aerial[i], {history, black, depth, transmittance, scattering, nil_volume, higher, history});
        set_table(*device_, output_tables_[i], {aerial, history});
    }
    width_ = width;
    height_ = height;
    history_needs_clear_ = true;
    return true;
}

bool TakramCloudView::render(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena,
                             const TakramSkyViewFrame& frame, bool resized, const TakramSkyAerialPass& overlay) {
    const auto& sky = frame.sky;
    const auto& world = frame.camera_world;
    const auto& projection = frame.webgl_projection;
    const auto inverse_projection = glm::inverse(projection), view = glm::inverse(world);
    const auto cascades = takram_cloud_cascades(world, inverse_projection, frame.near_plane, frame.far_plane, sky.sun_world);
    const auto camera_position = glm::dvec3(world[3]);
    const auto sun = glm::vec3(sky.sun_world.x, -sky.sun_world.z, sky.sun_world.y);
    const int32_t shader_frame = static_cast<int32_t>(frame_ + 1);
    const float base = static_cast<float>(50.0 + sky.altitude_m);

    const auto layer_uniforms = [&](auto& uniforms) {
        uniforms.sunDirection = sun;
        uniforms.localWeatherOffset = glm::vec2(glm::dvec2(sky.wind.x, -sky.wind.y) * sky.time / 24000.0);
        uniforms.coverage = sky.coverage;
        uniforms.shapeOffset = glm::vec3(glm::vec2(sky.wind * (-sky.time * 0.0003)), 0.0f);
        uniforms.minLayerHeights = base + glm::vec4(0.0f, 250.0f, 6100.0f, 0.0f);
        uniforms.maxLayerHeights = uniforms.minLayerHeights + glm::vec4(650.0f, 1200.0f, 500.0f, 0.0f);
        uniforms.minIntervalHeights = glm::vec3(base + 1450.0f, 0.0f, 0.0f);
        uniforms.maxIntervalHeights = glm::vec3(base + 6100.0f, 0.0f, 0.0f);
        uniforms.minHeight = base;
        uniforms.maxHeight = base + 6600.0f;
        uniforms.shadowTopHeight = base + 1450.0f;
        uniforms.shadowBottomHeight = base;
    };
    TakramViewShadowPixelUniforms shadow;
    layer_uniforms(shadow);
    shadow.frame = shader_frame;
    for (uint32_t i = 0; i < cascades.size(); ++i) {
        shadow.inverseShadowMatrices[i] = glm::mat4(cascades[i].inverse_matrix);
        shadow.reprojectionMatrices[i] = frame_ ? glm::mat4(previous_cascades_[i].matrix) : glm::mat4(1.0f);
    }
    const TakramViewShadowResolvePixelUniforms shadow_resolve;

    const uint32_t low_w = cloud_ray_extent(width_), low_h = cloud_ray_extent(height_);
    const auto rounded_resolution = glm::dvec2(low_w * kCloudTraceStride, low_h * kCloudTraceStride);
    const auto index = kCloudResolvePhases[static_cast<uint32_t>(shader_frame) % kCloudResolvePhases.size()];
    const auto offset = glm::dvec2(index % kCloudTraceStride, index / kCloudTraceStride) - 1.0;
    const auto jitter = offset / rounded_resolution;
    auto jittered = projection;
    jittered[2][0] += jitter.x * 2.0;
    jittered[2][1] += jitter.y * 2.0;
    auto previous_projection = !frame_ || resized ? projection : rendered_projection_;
    previous_projection[2][0] += jitter.x * 2.0;
    previous_projection[2][1] += jitter.y * 2.0;
    const auto previous_view = !frame_ || resized ? view : glm::inverse(rendered_camera_);
    const auto reprojection = previous_projection * previous_view;

    TakramViewRayVertexUniforms ray_vertex;
    ray_vertex.inverseProjectionMatrix = glm::mat4(glm::inverse(jittered));
    ray_vertex.inverseViewMatrix = glm::mat4(world);
    ray_vertex.cameraPosition = glm::vec3(camera_position);
    ray_vertex.sunDirection = sun;
    ray_vertex.minHeight = base;
    ray_vertex.maxHeight = base + 6600.0f;
    TakramViewRayPixelUniforms ray;
    layer_uniforms(ray);
    ray.resolution = glm::vec2(rounded_resolution);
    ray.frame = shader_frame;
    ray.viewMatrix = glm::mat4(view);
    ray.reprojectionMatrix = glm::mat4(reprojection);
    ray.viewReprojectionMatrix = glm::mat4(reprojection * world);
    ray.cameraNear = static_cast<float>(frame.near_plane);
    ray.cameraFar = static_cast<float>(frame.far_plane);
    ray.cameraHeight = takram_cloud_camera_height(camera_position);
    ray.temporalJitter = glm::vec2(jitter);
    ray.targetUvScale = glm::vec2(rounded_resolution / glm::dvec2(width_, height_));
    ray.shadowFar = ray.cameraFar;
    for (uint32_t i = 0; i < cascades.size(); ++i) {
        ray.shadowIntervals[i] = glm::vec4(glm::vec2(cascades[i].interval), 0.0f, 0.0f);
        ray.shadowMatrices[i] = glm::mat4(cascades[i].matrix);
    }
    TakramViewResolvePixelUniforms resolve;
    resolve.frame = shader_frame;
    resolve.texelSize = 1.0f / glm::vec2(width_, height_);
    resolve.jitterOffset = glm::vec2(offset);
    TakramViewAerialVertexUniforms aerial_vertex;
    aerial_vertex.e1InverseViewMatrix = ray_vertex.inverseViewMatrix;
    aerial_vertex.e1InverseProjectionMatrix = glm::mat4(inverse_projection);
    aerial_vertex.e1CameraPosition = ray_vertex.cameraPosition;
    TakramViewAerialPixelUniforms aerial;
    aerial.e1ProjectionMatrix = glm::mat4(projection);
    aerial.e1InverseProjectionMatrix = aerial_vertex.e1InverseProjectionMatrix;
    aerial.e1InverseViewMatrix = aerial_vertex.e1InverseViewMatrix;
    aerial.cameraNear = ray.cameraNear;
    aerial.cameraFar = ray.cameraFar;
    aerial.e1SunDirection = sun;
    aerial.e1MoonDirection = -sun;
    const auto shadow_cb = upload(arena, shadow), shadow_resolve_cb = upload(arena, shadow_resolve);
    const auto ray_vs = upload(arena, ray_vertex), ray_ps = upload(arena, ray), resolve_cb = upload(arena, resolve);
    const auto aerial_vs = upload(arena, aerial_vertex), aerial_ps = upload(arena, aerial);
    if (!shadow_cb || !shadow_resolve_cb || !ray_vs || !ray_ps || !resolve_cb || !aerial_vs || !aerial_ps) return false;

    const auto draw = [&](const Program& program, D3D12_GPU_VIRTUAL_ADDRESS vs, D3D12_GPU_VIRTUAL_ADDRESS ps,
                          const DescriptorHandle& ps_views, const DescriptorHandle& vs_views = {}) {
        command->SetGraphicsRootSignature(program.root.Get());
        command->SetPipelineState(program.pipeline.Get());
        if (program.vertex_constants) command->SetGraphicsRootConstantBufferView(0, vs);
        command->SetGraphicsRootConstantBufferView(1, ps);
        if (program.vertex_textures) command->SetGraphicsRootDescriptorTable(2, vs_views.gpu);
        command->SetGraphicsRootDescriptorTable(3, ps_views.gpu);
        command->DrawInstanced(3, 1, 0, 0);
    };
    const auto transition = [&](Target& target, D3D12_RESOURCE_STATES state) {
        transition_resource(command, target.texture.Get(), target.state, state);
    };
    command->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    command->IASetVertexBuffers(0, 1, &fullscreen_.vbv);
    viewport(command, kCloudShadowSize, kCloudShadowSize);
    transition(shadow_current_, kWrite);
    command->OMSetRenderTargets(4, shadow_current_.rtv.data(), FALSE, nullptr);
    draw(shadow_program_, 0, shadow_cb, bindings_.shadow_raycast);
    transition(shadow_current_, kRead);

    const uint32_t next_shadow = 1 - shadow_front_;
    auto& shadow_target = shadow_history_[next_shadow];
    transition(shadow_target, kWrite);
    command->OMSetRenderTargets(2, shadow_target.rtv.data(), FALSE, nullptr);
    draw(shadow_resolve_program_, 0, shadow_resolve_cb, bindings_.shadow_resolve[shadow_front_]);
    transition(shadow_target, kRead);

    viewport(command, low_w, low_h);
    transition(low_color_, kWrite);
    transition(low_depth_velocity_, kWrite);
    const D3D12_CPU_DESCRIPTOR_HANDLE ray_targets[]{low_color_.rtv[0], low_depth_velocity_.rtv[0]};
    command->OMSetRenderTargets(2, ray_targets, FALSE, nullptr);
    draw(ray_program_, ray_vs, ray_ps, bindings_.ray_pixel[next_shadow], bindings_.ray_vertex);
    transition(low_color_, kRead);
    transition(low_depth_velocity_, kRead);

    viewport(command, width_, height_);
    if (history_needs_clear_ || sky.coverage <= 0.001f) {
        for (auto& history : cloud_history_) {
            transition(history, kWrite);
            command->ClearRenderTargetView(history.rtv[0], kBlack, 0, nullptr);
            transition(history, kRead);
        }
    }
    const uint32_t next_cloud = 1 - cloud_front_;
    auto& cloud_target = cloud_history_[next_cloud];
    transition(cloud_target, kWrite);
    command->OMSetRenderTargets(1, cloud_target.rtv.data(), FALSE, nullptr);
    draw(resolve_program_, 0, resolve_cb, bindings_.cloud_resolve[cloud_front_]);
    transition(cloud_target, kRead);

    transition(aerial_, kWrite);
    command->OMSetRenderTargets(1, aerial_.rtv.data(), FALSE, nullptr);
    draw(aerial_program_, aerial_vs, aerial_ps, bindings_.aerial[next_cloud]);
    const auto cloud = device_->srv_heap().at(output_tables_[next_cloud].index + 1).gpu;
    const TakramSkyAerialFrame aerial_frame{sky, world, projection, cloud, aerial_.rtv[0], width_, height_};
    const bool overlay_ok = !overlay || overlay(command, arena, aerial_frame);
    transition(aerial_, kRead);
    if (!overlay_ok) return false;

    shadow_front_ = next_shadow;
    cloud_front_ = next_cloud;
    previous_cascades_ = cascades;
    frame_++;
    history_needs_clear_ = false;
    return true;
}

bool TakramCloudView::update(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena,
                             const TakramSkyViewFrame& view, const TakramCloudCube& cube, std::string& error,
                             const TakramSkyAerialPass& overlay) {
    polled_ = false;
    if (!view.sky.visible || !view.drawing_width || !view.drawing_height) return true;
    if (!device_) {
        error = "The Takram main cloud view is unavailable";
        return false;
    }
    const bool moved = view.camera_world != rendered_camera_ || view.webgl_projection != rendered_projection_;
    // The graphic sky has its own particle field. Keep publishing the shared
    // environment cube on schedule, without raymarching a screen texture it never samples.
    if (!view.draw_screen_clouds) history_needs_clear_ = true;
    const bool dirty = (view.draw_screen_clouds && (!ready() || history_needs_clear_))
                    || !takram_sky_lighting_key_matches(view.sky, rendered_sky_);
    // CommercialSky subtracts millisecond values. This preserves the source's
    // exact 15/30 Hz boundary decisions on fixed-rate export timestamps.
    const double now_ms = view.sky.clock * 1000.0;
    const double interval_ms = view.live && !view.sky.aurora && !moved ? 1000.0 / 15.0 : 1000.0 / 30.0;
    // These are physical scene pixels after super-resolution has selected its input.
    // Playback changes the tracing cadence, while pausing preserves the same history surface.
    const glm::dvec2 requested = glm::dvec2(view.drawing_width, view.drawing_height) * kCloudViewScale;
    const double budget_scale = std::min(1.0, std::sqrt(kCloudViewPixelBudget / (requested.x * requested.y)));
    const uint32_t width = static_cast<uint32_t>(std::max(16.0, std::floor(requested.x * budget_scale)));
    const uint32_t height = static_cast<uint32_t>(std::max(16.0, std::floor(requested.y * budget_scale)));
    const bool resized = view.draw_screen_clouds && (width != width_ || height != height_);
    if (!dirty && !resized && now_ms - last_draw_ms_ < interval_ms && now_ms >= last_draw_ms_) return true;
    TakramSkySnapshot bypass = view.sky;
    bypass.view_moved = moved;
    bypass.view_resized = resized;
    bypass.view_lighting_changed = dirty;
    if (view.draw_screen_clouds && !cube.can_bypass_night(bypass)) {
        if (resized && !resize(width, height, error)) return false;
        if (!render(command, arena, view, history_needs_clear_, overlay)) {
            error = "Failed to record the Takram main cloud view";
            return false;
        }
    }
    rendered_sky_ = bypass;
    rendered_camera_ = view.camera_world;
    rendered_projection_ = view.webgl_projection;
    last_draw_ms_ = now_ms;
    polled_ = true;
    return true;
}

}  // namespace e3d::dx12
