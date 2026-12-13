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

// Retain NightAurora's 128-triangle shell. The two luminous sheets share a draw.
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
    float elevation = 0.026 + o.uv.y * 0.47;
    o.ray = float3(sin(theta) * cos(elevation), sin(elevation), -cos(theta) * cos(elevation));
    float4 clip = mul(uProjection, float4(mul((float3x3)uView, o.ray), 1.0));
    // Row zero of the shared raw HDR/opacity targets is WebGL's y=0.
    o.position = float4(clip.x, -clip.y, clip.w, clip.w);
    return o;
}

float auroraHash(float n) {
    return frac(sin(n) * 43758.5453);
}
float auroraNoise(float angle, float count) {
    float x = frac(angle * 0.159154943) * count;
    float i = floor(x), f = frac(x);
    f = f * f * (3.0 - 2.0 * f);
    return lerp(auroraHash(i), auroraHash(i + 1.0 >= count ? 0.0 : i + 1.0), f);
}

float3 auroraCurtain(float azimuth, float height, float time, float layer) {
    // Angle harmonics and wrapped noise close the seam without evaluating a second sky.
    float phase = time * 0.024 + layer * 1.63;
    float lean = 0.36 + 0.26 * sin(azimuth * 5.0 + phase);
    float x = azimuth + (height - 0.14) * lean
            + 0.015 * sin(38.0 * height + 6.0 * azimuth - phase);
    float arc = sin(x * 4.0 + 0.45 + phase * 0.36);
    float curl = x * 24.0 + sin(x * 13.0 - phase) * 1.25 + phase;
    float fold = sin(curl + 0.85 * sin(curl - 0.73));
    float foot = 0.187 - layer * 0.057 - (0.072 - layer * 0.028) * arc
               + 0.017 * fold + 0.006 * sin(49.0 * x - phase);
    float y = height - foot;
    float u = x + 0.021 * fold + layer * 1.5 - time * 0.002;
    float group = auroraNoise(u + 0.12, 142.0);
    float filament = auroraNoise(u + time * 0.0009, 778.0);
    float envelope = smoothstep(-0.38, 0.95, cos(8.0 * x + phase + 0.23));
    float body = (0.06 + 0.94 * envelope) * (0.065 + 0.935 * group);
    float rays = lerp(0.59, 1.21, filament) * body;
    float density = smoothstep(-0.013, 0.009, y) * exp2(-max(y, 0.0) * (43.0 - 21.0 * group));
    float3 mint = lerp(float3(0.066, 0.90, 0.39), float3(0.042, 0.76, 0.61), group);
    float3 violet = float3(0.32, 0.105, 0.71);
    float purple = smoothstep(0.012, 0.10, y + 0.026 * fold);
    return lerp(mint, violet, purple) * (rays * density);
}

float4 ps_aurora(AuroraVertex input) : SV_Target0 {
    float time = uTimeWeightResolution.x;
    float azimuth = (input.uv.x - 0.5) * 6.28318531;
    float height = normalize(input.ray).y;
    float3 color = auroraCurtain(azimuth, height, time, 0.0)
                 + auroraCurtain(azimuth, height, time * 0.72, 1.0) * 0.52;
    float peak = max(color.r, max(color.g, color.b));
    color *= 0.32 / (0.67 + peak);
    float ends = 1.0 - smoothstep(0.33, 0.46, height);
    float clear = 1.0 - saturate(gCloud.SampleLevel(gLinear, input.position.xy / uTimeWeightResolution.zw, 0).a);
    float horizon = smoothstep(0.033, 0.093, height);
    return float4(color * ends * clear * horizon * uTimeWeightResolution.y, 0.0);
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
