#include "render/precipitation_pass.hpp"

#include "render/precipitation_shaders.hpp"
#include "rhi/dx12_shaders.hpp"

#include <algorithm>
#include <cmath>
#include <utility>

namespace e3d::dx12 {
namespace {

constexpr uint32_t kReducedCapacity = 40000;
constexpr uint32_t kFullCapacity = 60000;
constexpr double kVisibleAmount = 0.01;

struct PrecipitationAmounts {
    double rain = 0.0;
    double snow = 0.0;
};

PrecipitationAmounts precipitation_amounts(const EnvironmentState& env) {
    if (!env.show_weather_particles()) return {};
    const double rain = env.rain_enabled
        ? std::min(1.0, std::sqrt(std::max(0.0, static_cast<double>(env.rain_mm_h)) / 40.0)) : 0.0;
    return {rain, std::clamp(static_cast<double>(env.snow_density), 0.0, 1.0)};
}

struct PrecipitationConstants {
    glm::mat4 view;
    glm::mat4 projection;
    glm::vec4 center_time;
    glm::vec4 tint_pixel;
    glm::vec4 wind_water;
    glm::uvec4 type;
};
static_assert(sizeof(PrecipitationConstants) == 48 * sizeof(float));
constexpr uint32_t kConstantCount = sizeof(PrecipitationConstants) / sizeof(float);

bool create_root(Dx12Device& device, ComPtr<ID3D12RootSignature>& output, std::string& error) {
    D3D12_ROOT_PARAMETER constants{};
    constants.ParameterType = D3D12_ROOT_PARAMETER_TYPE_32BIT_CONSTANTS;
    constants.Constants = {0, 0, kConstantCount};
    constants.ShaderVisibility = D3D12_SHADER_VISIBILITY_ALL;
    const D3D12_ROOT_SIGNATURE_DESC desc{
        1, &constants, 0, nullptr, D3D12_ROOT_SIGNATURE_FLAG_NONE,
    };
    ComPtr<ID3DBlob> bytes, diagnostic;
    HRESULT status = D3D12SerializeRootSignature(&desc, D3D_ROOT_SIGNATURE_VERSION_1, &bytes, &diagnostic);
    if (SUCCEEDED(status)) {
        status = device.device()->CreateRootSignature(0, bytes->GetBufferPointer(), bytes->GetBufferSize(),
                                                       IID_PPV_ARGS(&output));
    }
    if (SUCCEEDED(status)) return true;
    error = diagnostic ? static_cast<const char*>(diagnostic->GetBufferPointer())
                       : hr_to_string(status, "Precipitation root");
    return false;
}

bool create_pipeline(Dx12Device& device, ID3D12RootSignature* root, ID3DBlob* vertex, const char* entry,
                     PrecipitationTargets targets, ComPtr<ID3D12PipelineState>& output, std::string& error) {
    ComPtr<ID3DBlob> pixel;
    if (!compile_dx12_hlsl(kPrecipitationHlsl, entry, "ps_5_1", pixel, error)) return false;

    D3D12_GRAPHICS_PIPELINE_STATE_DESC desc{};
    desc.pRootSignature = root;
    desc.VS = {vertex->GetBufferPointer(), vertex->GetBufferSize()};
    desc.PS = {pixel->GetBufferPointer(), pixel->GetBufferSize()};
    desc.RasterizerState.FillMode = D3D12_FILL_MODE_SOLID;
    desc.RasterizerState.CullMode = D3D12_CULL_MODE_NONE;
    desc.RasterizerState.DepthClipEnable = TRUE;
    desc.SampleMask = UINT_MAX;
    desc.PrimitiveTopologyType = D3D12_PRIMITIVE_TOPOLOGY_TYPE_TRIANGLE;
    desc.SampleDesc.Count = 1;
    desc.NumRenderTargets = 1;
    desc.RTVFormats[0] = DXGI_FORMAT_R16G16B16A16_FLOAT;
    desc.DSVFormat = DXGI_FORMAT_D32_FLOAT;
    desc.DepthStencilState.DepthEnable = TRUE;
    desc.DepthStencilState.DepthWriteMask = D3D12_DEPTH_WRITE_MASK_ZERO;
    desc.DepthStencilState.DepthFunc = D3D12_COMPARISON_FUNC_LESS_EQUAL;

    auto& color = desc.BlendState.RenderTarget[0];
    color.BlendEnable = TRUE;
    color.SrcBlend = D3D12_BLEND_SRC_ALPHA;
    color.DestBlend = D3D12_BLEND_INV_SRC_ALPHA;
    color.BlendOp = D3D12_BLEND_OP_ADD;
    color.SrcBlendAlpha = D3D12_BLEND_ONE;
    color.DestBlendAlpha = D3D12_BLEND_INV_SRC_ALPHA;
    color.BlendOpAlpha = D3D12_BLEND_OP_ADD;
    color.LogicOp = D3D12_LOGIC_OP_NOOP;
    color.RenderTargetWriteMask = D3D12_COLOR_WRITE_ENABLE_ALL;

    if (targets == PrecipitationTargets::ColorAndMotion) {
        desc.NumRenderTargets = 3;
        desc.RTVFormats[1] = DXGI_FORMAT_R16G16_FLOAT;
        desc.RTVFormats[2] = DXGI_FORMAT_R8_UNORM;
        desc.BlendState.IndependentBlendEnable = TRUE;
        // Preserve the original native reactive mask and underlying motion.
        auto& motion = desc.BlendState.RenderTarget[1];
        motion = color;
        motion.BlendEnable = FALSE;
        motion.RenderTargetWriteMask = 0;
        auto& reactive = desc.BlendState.RenderTarget[2];
        reactive = color;
        reactive.SrcBlend = reactive.DestBlend = D3D12_BLEND_ONE;
        reactive.SrcBlendAlpha = reactive.DestBlendAlpha = D3D12_BLEND_ONE;
        reactive.BlendOp = reactive.BlendOpAlpha = D3D12_BLEND_OP_MAX;
    }

    const HRESULT status = device.device()->CreateGraphicsPipelineState(&desc, IID_PPV_ARGS(&output));
    if (SUCCEEDED(status)) return true;
    error = hr_to_string(status, entry);
    return false;
}

} // namespace

PrecipitationFrame sample_precipitation(const EnvironmentState& env,
                                        const SampledLook& look, double authored_seconds) {
    PrecipitationFrame out;
    const uint32_t capacity = env.rain_quality == 0 ? kReducedCapacity : kFullCapacity;
    const auto [rain, snow] = precipitation_amounts(env);
    out.rain = rain > kVisibleAmount ? static_cast<uint32_t>(std::round(capacity * rain)) : 0;
    out.snow = snow > kVisibleAmount ? static_cast<uint32_t>(std::round(capacity * snow)) : 0;
    out.splashes = (3 * out.rain + 24) / 25;
    if (!out.visible()) return out;

    out.rain_amount = static_cast<float>(rain);
    out.snow_amount = static_cast<float>(snow);
    out.time = static_cast<float>(authored_seconds);
    out.wind = glm::vec2(sample_environment_wind(env, authored_seconds));
    if (!(env.lighting_policy.enabled && env.lighting_policy.night_lamp_only)) {
        const float base = 0.42f * (1.0f - std::clamp(look.night, 0.0f, 1.0f));
        out.tint = glm::max(glm::vec3(0.0f), glm::vec3(base) + 0.75f * look.sky_lower + 0.06f * look.key_radiance);
    }
    return out;
}

bool has_visible_precipitation(const EnvironmentState& env) {
    const auto [rain, snow] = precipitation_amounts(env);
    return rain > kVisibleAmount || snow > kVisibleAmount;
}

bool PrecipitationPass::initialize(Dx12Device& device, std::string& error) {
    ComPtr<ID3DBlob> vertex;
    if (!compile_dx12_hlsl(kPrecipitationHlsl, "vs_precipitation", "vs_5_1", vertex, error)) return false;
    ComPtr<ID3D12RootSignature> root;
    if (!create_root(device, root, error) ||
        !create_pipeline(device, root.Get(), vertex.Get(), "ps_precipitation_main",
                         PrecipitationTargets::ColorAndMotion, main_, error) ||
        !create_pipeline(device, root.Get(), vertex.Get(), "ps_precipitation_capture",
                         PrecipitationTargets::ColorOnly, capture_, error)) {
        return false;
    }
    root_ = std::move(root);
    return true;
}

uint32_t PrecipitationPass::draw(ID3D12GraphicsCommandList* cmd, const PrecipitationFrame& frame,
                                const glm::mat4& view, const glm::mat4& projection, const glm::vec3& center,
                                float water_y, uint32_t target_height, PrecipitationTargets targets) const {
    if (!frame.visible()) return 0;

    const float pixel = 2.0f / (std::abs(projection[1][1]) * std::max(1u, target_height));
    PrecipitationConstants constants{
        view, projection, glm::vec4(center, frame.time), glm::vec4(frame.tint, pixel),
        glm::vec4(frame.wind, water_y, frame.rain_amount), glm::uvec4(0u),
    };
    cmd->SetGraphicsRootSignature(root_.Get());
    cmd->SetPipelineState(targets == PrecipitationTargets::ColorAndMotion ? main_.Get() : capture_.Get());
    cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLESTRIP);
    cmd->IASetVertexBuffers(0, 0, nullptr);
    cmd->IASetIndexBuffer(nullptr);

    uint32_t draws = 0;
    const auto draw_type = [&](uint32_t type, uint32_t count, float intensity) {
        if (count == 0) return;
        constants.type.x = type;
        constants.wind_water.w = intensity;
        cmd->SetGraphicsRoot32BitConstants(0, kConstantCount, &constants, 0);
        cmd->DrawInstanced(4, count, 0, 0);
        ++draws;
    };
    draw_type(0, frame.rain, frame.rain_amount);
    draw_type(1, frame.splashes, frame.rain_amount);
    draw_type(2, frame.snow, frame.snow_amount);
    cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    return draws;
}

} // namespace e3d::dx12
