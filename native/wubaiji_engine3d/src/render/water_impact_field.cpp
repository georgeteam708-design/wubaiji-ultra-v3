#include "render/water_impact_field.hpp"

#include "rhi/dx12_shaders.hpp"

#include <algorithm>
#include <cmath>

namespace e3d::dx12 {
namespace {

constexpr double kStep = 1.0 / 30.0;
constexpr double kMaxStep = 0.1;
constexpr uint32_t kMaxSubsteps = 4;
constexpr float kWindowSnap = 8.0f;
constexpr float kClear[4]{};

// Direct translations of the CONTACT_STAMP and state-update shaders in
// water_contact.js and water_wave_field.js. The four-neighbour wave stencil
// was adapted there from jeantimex/threejs-water (MIT, Evan Wallace/Yong Su).
constexpr auto kImpactHlsl = R"HLSL(
cbuffer ImpactCB : register(b0) {
    float4 uBounds;
    float2 uShift;
    float uDt;
    float uTime;
    float uRain;
}
StructuredBuffer<float4> gLandings : register(t0);
Texture2D<float4> gState : register(t1);
Texture2D<float4> gImpulse : register(t2);
SamplerState gClamp : register(s0);

struct StampOut {
    float4 position : SV_Position;
    float2 corner : TEXCOORD0;
    float energy : TEXCOORD1;
};

StampOut vs_stamp(uint vertex : SV_VertexID, uint index : SV_InstanceID) {
    static const float2 corners[6] = {
        float2(-1, -1), float2(1, -1), float2(-1, 1),
        float2(-1, 1), float2(1, -1), float2(1, 1)
    };
    StampOut output;
    const float4 landing = gLandings[index];
    output.corner = corners[vertex];
    output.energy = landing.w;
    const float2 world = landing.xy + output.corner * max(landing.z, uBounds.z / 256.0 * 1.5);
    const float2 uv = (world - uBounds.xy) / uBounds.zw;
    output.position = float4(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0, 0.0, 1.0);
    return output;
}

float4 ps_stamp(StampOut input) : SV_Target0 {
    const float force = exp(-dot(input.corner, input.corner) * 4.0) * input.energy;
    return force.xxxx;
}

float4 vs_stencil(uint vertex : SV_VertexID) : SV_Position {
    const float2 uv = float2((vertex << 1) & 2, vertex & 2);
    return float4(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0, 0.0, 1.0);
}

float4 state_at(float2 uv) {
    float4 state = 0.0;
    if (all(uv >= 0.0) && all(uv <= 1.0)) state = gState.SampleLevel(gClamp, uv, 0);
    return state;
}

float4 ps_stencil(float4 position : SV_Position) : SV_Target0 {
    const float2 uv = position.xy / 256.0;
    const float2 from = uv + uShift;
    const float2 dx = float2(1.0 / 256.0, 0.0);
    const float2 dy = dx.yx;
    const float4 state = state_at(from);
    const float cell = uBounds.z / 256.0;
    const float lap = (state_at(from + dx).r + state_at(from - dx).r
                     + state_at(from + dy).r + state_at(from - dy).r - 4.0 * state.r) / (cell * cell);
    const float force = gImpulse.SampleLevel(gClamp, uv, 0).r;
    const float2 rain_cell = floor(uv * 256.0) + floor(uTime * 30.0) * float2(17.0, 31.0);
    const float rain_hash = frac(sin(dot(rain_cell, float2(127.1, 311.7))) * 43758.5453);
    const float rain = step(0.9975, rain_hash) * uRain;
    const float velocity = (state.g + (2.25 * lap + 1.8 * force - 0.35 * rain) * uDt) * exp(-0.65 * uDt);
    const float height = clamp(state.r + velocity * uDt, -0.06, 0.06);
    const float foam = max(state.b * exp(-0.8 * uDt), clamp(force * 1.4 + abs(lap) * 0.08, 0.0, 0.65));
    const float2 edge_uv = abs(uv * 2.0 - 1.0);
    const float edge = 1.0 - smoothstep(0.88, 1.0, max(edge_uv.x, edge_uv.y));
    return float4(height * edge, clamp(velocity, -0.3, 0.3) * edge, foam * edge, 1.0);
}
)HLSL";

struct Constants {
    glm::vec4 bounds;
    glm::vec2 shift;
    float dt;
    float time;
    float rain;
};
static_assert(sizeof(Constants) == sizeof(float) * 9);

bool create_root(Dx12Device& device, ComPtr<ID3D12RootSignature>& root, std::string& error) {
    D3D12_ROOT_PARAMETER params[4]{};
    params[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
    params[0].Constants = {0, 0, sizeof(Constants) / sizeof(float)};
    params[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_SRV;
    params[1].Descriptor = {0, 0};
    params[1].ShaderVisibility = D3D12_SHADER_VISIBILITY_VERTEX;
    D3D12_DESCRIPTOR_RANGE ranges[2]{
        {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 1, 0, 0},
        {D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 2, 0, 0},
    };
    for (uint32_t i = 0; i < 2; ++i) {
        params[2 + i].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
        params[2 + i].DescriptorTable = {1, &ranges[i]};
        params[2 + i].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    }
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
    error = diagnostics ? static_cast<const char*>(diagnostics->GetBufferPointer()) : hr_to_string(status, "Water impact root");
    return false;
}

bool create_pipeline(Dx12Device& device, ID3D12RootSignature* root, const char* vertex, const char* pixel,
                     DXGI_FORMAT format, bool additive, ComPtr<ID3D12PipelineState>& result, std::string& error) {
    ComPtr<ID3DBlob> vs, ps;
    if (!compile_dx12_hlsl(kImpactHlsl, vertex, "vs_5_1", vs, error)
        || !compile_dx12_hlsl(kImpactHlsl, pixel, "ps_5_1", ps, error)) return false;
    D3D12_GRAPHICS_PIPELINE_STATE_DESC desc{};
    desc.pRootSignature = root;
    desc.VS = {vs->GetBufferPointer(), vs->GetBufferSize()};
    desc.PS = {ps->GetBufferPointer(), ps->GetBufferSize()};
    desc.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
    desc.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
    desc.RasterizerState.DepthClipEnable = TRUE;
    auto& blend = desc.BlendState.RenderTarget[0];
    blend.BlendEnable = additive;
    blend.SrcBlend = additive ? D3D12_BLEND_SRC_ALPHA : D3D12_BLEND_ONE;
    blend.DestBlend = additive ? D3D12_BLEND_ONE : D3D12_BLEND_ZERO;
    blend.BlendOp = blend.BlendOpAlpha = D3D12_BLEND_OP_ADD;
    blend.SrcBlendAlpha = D3D12_BLEND_ONE;
    blend.DestBlendAlpha = blend.DestBlend;
    blend.LogicOp = D3D12_LOGIC_OP_NOOP;
    blend.RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
    desc.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_ALWAYS;
    desc.SampleMask = UINT_MAX;
    desc.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
    desc.NumRenderTargets = 1;
    desc.RTVFormats[0] = format;
    desc.SampleDesc.Count = 1;
    const HRESULT status = device.device()->CreateGraphicsPipelineState(&desc, IID_PPV_ARGS(&result));
    if (SUCCEEDED(status)) return true;
    error = hr_to_string(status, pixel);
    return false;
}

void write_scene_srv(ID3D12Device* device, ID3D12Resource* texture, DXGI_FORMAT format, DescriptorHandle slot) {
    D3D12_SHADER_RESOURCE_VIEW_DESC view{};
    view.Format = format;
    view.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
    view.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
    view.Texture2D.MipLevels = 1;
    device->CreateShaderResourceView(texture, &view, slot.cpu);
}

void bind_target(ID3D12GraphicsCommandList* command, RenderTarget2D& target) {
    transition_resource(command, target.resource.Get(), target.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
    command->OMSetRenderTargets(1, &target.rtv.cpu, FALSE, nullptr);
}

void finish_target(ID3D12GraphicsCommandList* command, RenderTarget2D& target) {
    transition_resource(command, target.resource.Get(), target.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
}

}  // namespace

bool WaterImpactField::initialize(Dx12Device& device, ID3D12Resource* shadow, std::string& error) {
    if (!create_root(device, root_, error)
        || !create_pipeline(device, root_.Get(), "vs_stamp", "ps_stamp", DXGI_FORMAT_R8G8B8A8_UNORM, true, stamp_, error)
        || !create_pipeline(device, root_.Get(), "vs_stencil", "ps_stencil", DXGI_FORMAT_R16G16B16A16_FLOAT, false, stencil_, error)) {
        return false;
    }
    if (!create_render_target_2d(device, kSize, kSize, DXGI_FORMAT_R8G8B8A8_UNORM, false, impulse_, kClear)) {
        error = "Failed to create water impact impulses";
        return false;
    }
    for (uint32_t i = 0; i < surfaces_.size(); ++i) {
        auto& target = surfaces_[i];
        if (!create_render_target_2d(device, kSize, kSize, DXGI_FORMAT_R16G16B16A16_FLOAT, false, target, kClear)) {
            error = "Failed to create water impact field";
            return false;
        }
        scene_tables_[i] = device.srv_heap().allocate();
        const auto impact_slot = device.srv_heap().allocate();
        if (!impact_slot.cpu.ptr) {
            error = "Failed to allocate water impact scene descriptors";
            return false;
        }
        write_scene_srv(device.device(), shadow, DXGI_FORMAT_R32_FLOAT, scene_tables_[i]);
        write_scene_srv(device.device(), target.resource.Get(), target.format, impact_slot);
    }
    return true;
}

bool WaterImpactField::advance(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena, double time, bool enabled,
                               const glm::vec2& focus, float rain, const std::vector<WaterContactLanding>& contacts) {
    enabled_ = enabled;
    const double elapsed = last_time_ < 0.0 ? 0.0 : std::max(0.0, time - last_time_);
    last_time_ = time;
    if (!enabled) return true;

    accumulator_ += elapsed;
    if (!cleared_) {
        for (auto& target : surfaces_) {
            bind_target(command, target);
            command->ClearRenderTargetView(target.rtv.cpu, kClear, 0, nullptr);
            finish_target(command, target);
        }
        cleared_ = true;
    }
    if (accumulator_ < kStep) return true;

    DynamicUploadArena::Allocation positions{};
    if (!contacts.empty()) {
        positions = arena.allocate(static_cast<uint32_t>(contacts.size() * sizeof(glm::vec4)), 16);
        if (!positions.cpu_ptr) return false;
        auto* data = static_cast<glm::vec4*>(positions.cpu_ptr);
        for (const auto& contact : contacts) {
            *data++ = glm::vec4(contact.position.x, contact.position.z, contact.radius, contact.energy * contact.weight);
        }
    }

    const uint32_t steps = static_cast<uint32_t>(std::min(std::ceil(accumulator_ / kMaxStep), static_cast<double>(kMaxSubsteps)));
    const double dt = std::min(kMaxStep, accumulator_ / steps);
    // Math.round, including negative half ties, as in the Web window.
    const glm::vec2 origin = glm::floor(focus / kWindowSnap + 0.5f) * kWindowSnap - kSpan * 0.5f;
    const glm::vec2 shift = (origin - glm::vec2(bounds_)) / kSpan;
    bounds_ = glm::vec4(origin, kSpan, kSpan);
    Constants constants{bounds_, shift, static_cast<float>(dt), static_cast<float>(time), rain};

    const D3D12_VIEWPORT viewport{0.0f, 0.0f, kSize, kSize, 0.0f, 1.0f};
    const D3D12_RECT scissor{0, 0, kSize, kSize};
    command->SetGraphicsRootSignature(root_.Get());
    command->SetGraphicsRoot32BitConstants(0, sizeof(Constants) / sizeof(float), &constants, 0);
    command->RSSetViewports(1, &viewport);
    command->RSSetScissorRects(1, &scissor);
    command->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    bind_target(command, impulse_);
    command->ClearRenderTargetView(impulse_.rtv.cpu, kClear, 0, nullptr);
    if (positions.cpu_ptr) {
        command->SetPipelineState(stamp_.Get());
        command->SetGraphicsRootShaderResourceView(1, positions.gpu_addr);
        command->DrawInstanced(6, static_cast<uint32_t>(contacts.size()), 0, 0);
    }
    finish_target(command, impulse_);

    command->SetPipelineState(stencil_.Get());
    command->SetGraphicsRootDescriptorTable(3, impulse_.srv.gpu);
    for (uint32_t step = 0; step < steps; ++step) {
        auto& next = surfaces_[1 - front_];
        command->SetGraphicsRootDescriptorTable(2, surfaces_[front_].srv.gpu);
        bind_target(command, next);
        command->DrawInstanced(3, 1, 0, 0);
        finish_target(command, next);
        front_ = 1 - front_;
        constants.shift = glm::vec2(0.0f);
        command->SetGraphicsRoot32BitConstants(0, sizeof(Constants) / sizeof(float), &constants, 0);
    }
    accumulator_ = std::min(kStep, std::max(0.0, accumulator_ - steps * dt));
    return true;
}

}  // namespace e3d::dx12
