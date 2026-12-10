#pragma once

#include "rhi/dx12_device.hpp"
#include "scene/environment_look.hpp"

namespace e3d::dx12 {

struct PrecipitationFrame {
    glm::vec2 wind{0.0f};
    glm::vec3 tint{0.0f};
    float time = 0.0f;
    float rain_amount = 0.0f;
    float snow_amount = 0.0f;
    uint32_t rain = 0;
    uint32_t splashes = 0;
    uint32_t snow = 0;

    bool visible() const { return rain != 0 || snow != 0; }
};

PrecipitationFrame sample_precipitation(const EnvironmentState& environment,
                                        const SampledLook& look, double authored_seconds);
bool has_visible_precipitation(const EnvironmentState& environment);

enum class PrecipitationTargets { ColorAndMotion, ColorOnly };

class PrecipitationPass {
public:
    bool initialize(Dx12Device& device, std::string& error);
    void reset() { *this = {}; }
    bool initialized() const { return root_.Get() != nullptr; }

    // The caller binds the appropriate color and depth attachments and viewport.
    uint32_t draw(ID3D12GraphicsCommandList* cmd, const PrecipitationFrame& frame,
                  const glm::mat4& view, const glm::mat4& projection, const glm::vec3& center,
                  float water_y, uint32_t target_height, PrecipitationTargets targets) const;

private:
    ComPtr<ID3D12RootSignature> root_;
    ComPtr<ID3D12PipelineState> main_, capture_;
};

} // namespace e3d::dx12
