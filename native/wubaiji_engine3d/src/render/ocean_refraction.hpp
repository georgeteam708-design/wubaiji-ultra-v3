#pragma once

#include "core/math_types.hpp"
#include "rhi/dx12_memory.hpp"

#include <limits>

namespace e3d::dx12 {

glm::mat4 mirror_projection(const glm::mat4& projection, const glm::mat4& mirror_view, float water_y, double far_plane);

struct WaterCaptureDue {
    bool refraction = false;
    bool reflection = false;
};

class WaterCaptureCadence {
public:
    WaterCaptureDue due(double now, bool mirror, bool force, bool live) const;
    void captured(double now, WaterCaptureDue passes);
    void reset() { *this = {}; }

private:
    double refraction_at_ = -std::numeric_limits<double>::infinity();
    double reflection_at_ = -std::numeric_limits<double>::infinity();
};

class OceanRefraction {
public:
    bool initialize(Dx12Device& device);
    bool resize(Dx12Device& device, uint32_t width, uint32_t height);
    void begin_capture(ID3D12GraphicsCommandList* command);
    void end_capture(ID3D12GraphicsCommandList* command);
    uint32_t width() const { return color_.width; }
    uint32_t height() const { return color_.height; }
    bool initialized() const { return refraction_.cpu.ptr != 0; }
    D3D12_GPU_DESCRIPTOR_HANDLE scene_table() const { return refraction_.gpu; }
    bool matches_size(uint32_t width, uint32_t height) const {
        return color_.resource && width == color_.width && height == color_.height;
    }

private:
    RenderTarget2D color_;
    RenderTarget2D depth_;
    DescriptorHandle refraction_{};
};

struct WaterCaptureTargets {
    RenderTarget2D reflection;
    RenderTarget2D reflection_depth;
    OceanRefraction refraction;

    bool matches_size(uint32_t width, uint32_t height) const;
    bool resize(Dx12Device& device, uint32_t width, uint32_t height);
};

}  // namespace e3d::dx12
