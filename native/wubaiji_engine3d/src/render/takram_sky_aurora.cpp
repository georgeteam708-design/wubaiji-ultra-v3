#include "render/takram_sky_aurora.hpp"

#include "rhi/dx12_shaders.hpp"

#include <cmath>
#include <cstring>

namespace e3d::dx12 {
namespace {

constexpr uint32_t kSegments = 64;
constexpr uint32_t kVerticesPerSegment = 6;

struct AuroraUniforms {
    glm::mat4 view;
    glm::mat4 projection;
    glm::vec4 time_weight_resolution;
};
static_assert(sizeof(AuroraUniforms) == 144);

// Port of the authored 128-triangle NightAurora in assets/fountain_lite/night_aurora.js.
constexpr const char* kAuroraHlsl = R"HLSL(
cbuffer AuroraCB : register(b0) {
    column_major float4x4 uView;
    column_major float4x4 uProjection;
    float4 uTimeWeightResolution;
};
Texture2D<float4> gCloud : register(t0);
SamplerState gLinear : register(s0);

struct AuroraVertex {
    float4 position : SV_Position;
    float2 uv : TEXCOORD0;
    float3 ray : TEXCOORD1;
};

AuroraVertex vs_aurora(uint vertex : SV_VertexID) {
    // PlaneGeometry(2,1,64,1), with the original a,b,d and b,c,d faces.
    static const uint cornerX[6] = {0, 0, 1, 0, 1, 1};
    static const uint cornerY[6] = {1, 0, 1, 0, 0, 1};
    uint segment = vertex / 6;
    uint corner = vertex % 6;
    AuroraVertex o;
    o.uv = float2(float(segment + cornerX[corner]) / 64.0, float(cornerY[corner]));
    float theta = (o.uv.x * 2.0 - 1.0) * 3.14159265;
    float time = uTimeWeightResolution.x;
    float fold = sin(theta * 2.0 + time * 0.025) * 0.045
        + sin(theta * 6.0 - time * 0.018) * 0.018;
    float elevation = 0.12 + o.uv.y * 0.36 + fold;
    o.ray = float3(sin(theta) * cos(elevation), sin(elevation), -cos(theta) * cos(elevation));
    float4 clip = mul(uProjection, float4(mul((float3x3)uView, o.ray), 1.0));
    // Row zero of the shared raw HDR/opacity targets is WebGL's y=0.
    o.position = float4(clip.x, -clip.y, clip.w, clip.w);
    return o;
}

float auroraHash(float n) {
    return frac(sin(n) * 43758.5453);
}
float auroraNoise(float x) {
    float i = floor(x), f = frac(x);
    f = f * f * (3.0 - 2.0 * f);
    return lerp(auroraHash(i), auroraHash(i + 1.0), f);
}
float auroraFbm(float x) {
    return 0.55 * auroraNoise(x) + 0.3 * auroraNoise(x * 2.1 + 7.0) + 0.15 * auroraNoise(x * 4.3 + 3.0);
}
float auroraCurtain(float2 p, float time, float seed, float base) {
    float bottom = base + 0.09 * (auroraFbm(p.x * 2.6 + time * 0.04 + seed) - 0.5)
        + 0.03 * sin(p.x * 17.0 + time * 0.07 + seed) + 0.008 * sin(p.x * 61.0 - time * 0.2);
    float y = p.y - bottom;
    if (y < -0.015) return 0.0;
    float fine = auroraNoise(p.x * 340.0 + time * 0.5 + seed * 5.0);
    float mid = auroraFbm(p.x * 70.0 + time * 0.25 + seed * 3.0);
    float rays = 0.25 + 0.75 * pow(fine, 2.5) + 0.9 * pow(mid, 3.0);
    float body = smoothstep(0.22, 0.6, auroraFbm(p.x * 1.7 + time * 0.02 + seed * 1.7));
    float decay = lerp(9.0, 3.2, saturate(rays * 0.7));
    float edge = smoothstep(-0.015, 0.01, y) * (1.0 + 0.8 * exp(-max(0.0, y) * 60.0));
    return edge * exp(-max(0.0, y) * decay) * rays * body;
}

float4 ps_aurora(AuroraVertex input) : SV_Target0 {
    float2 p = input.uv;
    float time = uTimeWeightResolution.x;
    float wrap = smoothstep(0.85, 1.0, p.x);
    float2 q = p - float2(1.0, 0.0);
    float a1 = lerp(auroraCurtain(p, time, 0.0, 0.2), auroraCurtain(q, time, 0.0, 0.2), wrap);
    float a2 = lerp(auroraCurtain(p + float2(0.37, 0.0), time * 0.8, 11.0, 0.3),
                    auroraCurtain(q + float2(0.37, 0.0), time * 0.8, 11.0, 0.3), wrap) * 0.5;
    float height = max(0.0, p.y - 0.22);
    float3 color = lerp(float3(0.08, 0.55, 1.0), float3(0.55, 0.12, 0.6), smoothstep(0.18, 0.6, height));
    color = lerp(color, float3(0.35, 0.12, 0.9), smoothstep(0.0, 0.05, 0.02 - abs(p.y - 0.21)) * 0.5);
    float ends = 1.0 - smoothstep(0.62, 0.98, p.y);
    float clear = 1.0 - saturate(gCloud.SampleLevel(gLinear, input.position.xy / uTimeWeightResolution.zw, 0).a);
    float horizon = smoothstep(0.02, 0.14, normalize(input.ray).y);
    return float4(color * (a1 + a2) * ends * clear * horizon * uTimeWeightResolution.y, 0.0);
}
)HLSL";

}  // namespace

bool TakramSkyAurora::initialize(Dx12Device& device, std::string& error) {
    ComPtr<ID3DBlob> vertex, pixel;
    if (!compile_dx12_hlsl(kAuroraHlsl, "vs_aurora", "vs_5_1", vertex, error)
        || !compile_dx12_hlsl(kAuroraHlsl, "ps_aurora", "ps_5_1", pixel, error)) return false;

    D3D12_DESCRIPTOR_RANGE cloud{D3D12_DESCRIPTOR_RANGE_TYPE_SRV, 1, 0, 0, 0};
    D3D12_ROOT_PARAMETER parameters[2]{};
    parameters[0].ParameterType = D3D12_ROOT_PARAMETER_TYPE_CBV;
    parameters[0].Descriptor = {0, 0};
    parameters[0].ShaderVisibility = D3D12_SHADER_VISIBILITY_ALL;
    parameters[1].ParameterType = D3D12_ROOT_PARAMETER_TYPE_DESCRIPTOR_TABLE;
    parameters[1].DescriptorTable = {1, &cloud};
    parameters[1].ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    D3D12_STATIC_SAMPLER_DESC linear{};
    linear.Filter = D3D12_FILTER_MIN_MAG_MIP_LINEAR;
    linear.AddressU = linear.AddressV = linear.AddressW = D3D12_TEXTURE_ADDRESS_MODE_CLAMP;
    linear.MaxAnisotropy = 1;
    linear.ComparisonFunc = D3D12_COMPARISON_FUNC_NEVER;
    linear.MaxLOD = D3D12_FLOAT32_MAX;
    linear.ShaderVisibility = D3D12_SHADER_VISIBILITY_PIXEL;
    const D3D12_ROOT_SIGNATURE_DESC signature{_countof(parameters), parameters, 1, &linear, D3D12_ROOT_SIGNATURE_FLAG_NONE};
    ComPtr<ID3DBlob> bytes, diagnostics;
    HRESULT hr = D3D12SerializeRootSignature(&signature, D3D_ROOT_SIGNATURE_VERSION_1, &bytes, &diagnostics);
    if (SUCCEEDED(hr)) {
        hr = device.device()->CreateRootSignature(0, bytes->GetBufferPointer(), bytes->GetBufferSize(), IID_PPV_ARGS(&root_));
    }
    if (FAILED(hr)) {
        error = diagnostics ? static_cast<const char*>(diagnostics->GetBufferPointer()) : hr_to_string(hr, "Takram aurora root");
        return false;
    }

    D3D12_GRAPHICS_PIPELINE_STATE_DESC pipeline{};
    pipeline.pRootSignature = root_.Get();
    pipeline.VS = {vertex->GetBufferPointer(), vertex->GetBufferSize()};
    pipeline.PS = {pixel->GetBufferPointer(), pixel->GetBufferSize()};
    pipeline.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
    pipeline.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
    pipeline.RasterizerState.DepthClipEnable = TRUE;
    auto& blend = pipeline.BlendState.RenderTarget[0];
    blend.BlendEnable = TRUE;
    blend.SrcBlend = blend.DestBlend = D3D12_BLEND_ONE;
    blend.SrcBlendAlpha = D3D12_BLEND_ZERO;
    blend.DestBlendAlpha = D3D12_BLEND_ONE;
    blend.BlendOp = blend.BlendOpAlpha = D3D12_BLEND_OP_ADD;
    blend.LogicOp = D3D12_LOGIC_OP_NOOP;
    blend.RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;
    pipeline.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_ALWAYS;
    pipeline.SampleMask = UINT_MAX;
    pipeline.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
    pipeline.NumRenderTargets = pipeline.SampleDesc.Count = 1;
    pipeline.RTVFormats[0] = DXGI_FORMAT_R16G16B16A16_FLOAT;
    hr = device.device()->CreateGraphicsPipelineState(&pipeline, IID_PPV_ARGS(&pipeline_));
    if (SUCCEEDED(hr)) return true;
    error = hr_to_string(hr, "Takram aurora graphics pipeline");
    return false;
}

bool TakramSkyAurora::draw(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena,
                           const TakramSkyAerialFrame& frame) const {
    const auto& snapshot = frame.snapshot;
    if (!snapshot.aurora || !snapshot.visible || snapshot.night <= 0.0 || !frame.cloud.ptr) return true;
    if (!pipeline_) return false;
    const auto allocation = arena.allocate(sizeof(AuroraUniforms));
    if (!allocation.cpu_ptr) return false;
    const auto weight = static_cast<float>(0.09 * snapshot.night / std::pow(400.0, snapshot.night));
    const auto time = std::isfinite(snapshot.time) ? static_cast<float>(snapshot.time) : 0.0f;
    const AuroraUniforms uniforms{
        glm::mat4(glm::inverse(frame.camera_world)), glm::mat4(frame.webgl_projection),
        {time, weight, static_cast<float>(frame.width), static_cast<float>(frame.height)},
    };
    std::memcpy(allocation.cpu_ptr, &uniforms, sizeof(uniforms));
    command->SetGraphicsRootSignature(root_.Get());
    command->SetGraphicsRootConstantBufferView(0, allocation.gpu_addr);
    command->SetGraphicsRootDescriptorTable(1, frame.cloud);
    command->SetPipelineState(pipeline_.Get());
    command->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    command->OMSetRenderTargets(1, &frame.target, FALSE, nullptr);
    command->DrawInstanced(kSegments * kVerticesPerSegment, 1, 0, 0);
    return true;
}

}  // namespace e3d::dx12
