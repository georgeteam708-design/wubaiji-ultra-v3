#include "render/ocean_refraction.hpp"

#include <algorithm>
#include <cmath>
#include <utility>

namespace e3d::dx12 {
namespace {

bool allocate_pair(Dx12Device& device, DescriptorHandle& base) {
    base = device.srv_heap().allocate();
    return device.srv_heap().allocate().cpu.ptr != 0;
}

void write_pair(Dx12Device& device, DescriptorHandle target,
                const RenderTarget2D& color, const RenderTarget2D& depth) {
    D3D12_SHADER_RESOURCE_VIEW_DESC view{};
    view.Format = color.format;
    view.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
    view.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
    view.Texture2D.MipLevels = 1;
    device.device()->CreateShaderResourceView(color.resource.Get(), &view, target.cpu);
    view.Format = DXGI_FORMAT_R32_FLOAT;
    device.device()->CreateShaderResourceView(depth.resource.Get(), &view, device.srv_heap().at(target.index + 1).cpu);
}

}  // namespace

glm::mat4 mirror_projection(const glm::mat4& projection, const glm::mat4& mirror_view, float water_y, double far_plane) {
    auto plane = glm::transpose(glm::inverse(glm::dmat4(mirror_view)))
        * glm::dvec4(0.0, 1.0, 0.0, -water_y);
    const auto p = glm::dmat4(projection);
    const bool ortho = p[3][3] > 0.5;
    if (ortho) {
        // Parallel or receding rays cannot enter the reflected scene through the surface.
        if (plane.z >= -1e-8) return projection;
        plane.w += 0.001;  // 1 mm in world space, independent of the orthographic far distance.
    }
    // Orthographic captures have clip.w == 1. Keep the existing perspective far corner
    // and Three r185 Reflector bias in D3D's [0,1] depth range.
    const glm::dvec4 q = ortho
        ? glm::inverse(p) * glm::dvec4(glm::sign(plane.x), glm::sign(plane.y), 1.0, 1.0)
        : glm::dvec4((glm::sign(plane.x) + p[2][0]) / p[0][0],
                      (glm::sign(plane.y) + p[2][1]) / p[1][1],
                      -1.0, 1.0 / far_plane);
    const double plane_dot_q = glm::dot(plane, q);
    if (!std::isfinite(plane_dot_q) || (ortho ? plane_dot_q : std::abs(plane_dot_q)) < 1e-8) return projection;

    const auto row = glm::vec4(plane / plane_dot_q - glm::dvec4(0.0, 0.0, ortho ? 0.0 : 0.001, 0.0));
    auto result = projection;
    for (int column = 0; column < 4; ++column) result[column][2] = row[column];
    return result;
}

WaterCaptureDue WaterCaptureCadence::due(double now, bool mirror, bool force, bool live) const {
    if (force || !std::isfinite(refraction_at_) || now < refraction_at_ ||
        (mirror && (!std::isfinite(reflection_at_) || now < reflection_at_))) {
        return {true, mirror};
    }
    if (live && mirror) return {now - refraction_at_ >= 1.0 / 8.0, true};
    constexpr double period = 1.0 / 12.0;
    const bool refraction_due = now - refraction_at_ >= period;
    const bool reflection_due = mirror && now - reflection_at_ >= period;
    if (refraction_due && reflection_due) {
        return {refraction_at_ <= reflection_at_, reflection_at_ < refraction_at_};
    }
    return {refraction_due, reflection_due};
}

void WaterCaptureCadence::captured(double now, WaterCaptureDue passes) {
    if (passes.refraction) refraction_at_ = now;
    if (passes.reflection) reflection_at_ = now;
}

bool OceanRefraction::initialize(Dx12Device& device) {
    return allocate_pair(device, refraction_);
}

bool OceanRefraction::resize(Dx12Device& device, uint32_t width, uint32_t height) {
    if (!refraction_.cpu.ptr) return false;
    if (!matches_size(width, height)) {
        RenderTarget2D color, depth;
        color.rtv = color_.rtv;
        color.srv = color_.srv;
        depth.dsv = depth_.dsv;
        depth.srv = depth_.srv;
        if (!create_render_target_2d(device, width, height, DXGI_FORMAT_R16G16B16A16_FLOAT, false, color)
            || !create_depth_target_2d(device, width, height, depth)) {
            if (color_.resource) device.device()->CreateRenderTargetView(color_.resource.Get(), nullptr, color_.rtv.cpu);
            return false;
        }
        color_ = std::move(color);
        depth_ = std::move(depth);
        write_pair(device, refraction_, color_, depth_);
    }
    return true;
}

void OceanRefraction::begin_capture(ID3D12GraphicsCommandList* command) {
    transition_resource(command, color_.resource.Get(), color_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
    transition_resource(command, depth_.resource.Get(), depth_.state, D3D12_RESOURCE_STATE_DEPTH_WRITE);
    const D3D12_VIEWPORT viewport{0.0f, 0.0f, static_cast<float>(color_.width), static_cast<float>(color_.height), 0.0f, 1.0f};
    const D3D12_RECT scissor{0, 0, static_cast<LONG>(color_.width), static_cast<LONG>(color_.height)};
    command->RSSetViewports(1, &viewport);
    command->RSSetScissorRects(1, &scissor);
    command->OMSetRenderTargets(1, &color_.rtv.cpu, FALSE, &depth_.dsv.cpu);
    const float clear[4]{};
    command->ClearRenderTargetView(color_.rtv.cpu, clear, 0, nullptr);
    command->ClearDepthStencilView(depth_.dsv.cpu, D3D12_CLEAR_FLAG_DEPTH, 1.0f, 0, 0, nullptr);
}

void OceanRefraction::end_capture(ID3D12GraphicsCommandList* command) {
    transition_resource(command, color_.resource.Get(), color_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    transition_resource(command, depth_.resource.Get(), depth_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
}

bool WaterCaptureTargets::matches_size(uint32_t width, uint32_t height) const {
    return reflection.resource && reflection_depth.resource &&
        reflection.width == width && reflection.height == height &&
        reflection_depth.width == width && reflection_depth.height == height &&
        refraction.matches_size(width, height);
}

bool WaterCaptureTargets::resize(Dx12Device& device, uint32_t width, uint32_t height) {
    if (matches_size(width, height)) return true;
    const float zero[4]{};
    return (refraction.initialized() || refraction.initialize(device)) &&
        create_render_target_2d(device, width, height, DXGI_FORMAT_R16G16B16A16_FLOAT, false, reflection, zero) &&
        create_depth_target_2d(device, width, height, reflection_depth) &&
        refraction.resize(device, width, height);
}

}  // namespace e3d::dx12
