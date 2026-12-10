#pragma once

#include "render/takram_cloud_cube.hpp"

namespace e3d::dx12 {

struct TakramSkyViewFrame {
    TakramSkySnapshot sky;
    glm::dmat4 camera_world{1.0};
    glm::dmat4 webgl_projection{1.0};
    double near_plane = 0.1;
    double far_plane = 200000.0;
    uint32_t drawing_width = 0;
    uint32_t drawing_height = 0;
    bool live = false;
    bool draw_screen_clouds = true;
};

class TakramCloudView {
public:
    bool initialize(Dx12Device& device, const TakramCloudResources& resources,
                    const AtmosphereLuts& atmosphere, std::string& error);
    bool update(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena,
                const TakramSkyViewFrame& view, const TakramCloudCube& cube, std::string& error,
                const TakramSkyAerialPass& overlay = {});
    bool ready() const { return frame_ != 0 && width_ != 0; }
    uint32_t rendered_frames() const { return frame_; }
    std::array<uint32_t, 2> resolved_extent() const { return extent(aerial_); }
    std::array<uint32_t, 2> ray_extent() const { return extent(low_color_); }
    // The main and reflection passes share CommercialSky's 15/30 Hz gate.
    const TakramSkySnapshot* polled_sky() const { return polled_ ? &rendered_sky_ : nullptr; }
    // Raw HDR aerial color followed by the resolved cloud RGBA overlay.
    // Samples use WebGL screen UV, (x, 1-y) from DX screen coordinates.
    D3D12_GPU_DESCRIPTOR_HANDLE table() const { return output_tables_[cloud_front_].gpu; }
    void reset() { *this = {}; }

private:
    struct Target {
        ComPtr<ID3D12Resource> texture;
        std::array<D3D12_CPU_DESCRIPTOR_HANDLE, 4> rtv{};
        D3D12_RESOURCE_STATES state = D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE;
    };
    static std::array<uint32_t, 2> extent(const Target& target) {
        const auto desc = target.texture ? target.texture->GetDesc() : D3D12_RESOURCE_DESC{};
        return {static_cast<uint32_t>(desc.Width), desc.Height};
    }
    struct Program {
        ComPtr<ID3D12RootSignature> root;
        ComPtr<ID3D12PipelineState> pipeline;
        uint32_t pixel_views = 0;
        bool vertex_constants = false;
        bool vertex_textures = false;
    };
    struct TextureBindings {
        DescriptorHandle shadow_raycast, ray_vertex;
        std::array<DescriptorHandle, 2> shadow_resolve, ray_pixel, cloud_resolve, aerial;
    };

    bool resize(uint32_t width, uint32_t height, std::string& error);
    bool render(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena,
                const TakramSkyViewFrame& view, bool resized, const TakramSkyAerialPass& overlay);

    Dx12Device* device_ = nullptr;
    const TakramCloudResources* resources_ = nullptr;
    const AtmosphereLuts* atmosphere_ = nullptr;
    DescriptorHeapAllocator target_views_;
    Program shadow_program_, shadow_resolve_program_, ray_program_, resolve_program_, aerial_program_;
    TextureBindings bindings_;
    std::array<DescriptorHandle, 2> output_tables_;
    Target shadow_current_, low_color_, low_depth_velocity_, aerial_, black_, far_depth_;
    std::array<Target, 2> shadow_history_, cloud_history_;
    GpuMesh fullscreen_;
    TakramSkySnapshot rendered_sky_;
    glm::dmat4 rendered_camera_{1.0}, rendered_projection_{1.0};
    std::array<CloudShadowCascade, kCloudShadowCascades> previous_cascades_{};
    double last_draw_ms_ = -1e18;
    uint32_t width_ = 0, height_ = 0;
    uint32_t frame_ = 0;
    uint32_t shadow_front_ = 0, cloud_front_ = 0;
    bool polled_ = false;
    bool history_needs_clear_ = false;
};

}  // namespace e3d::dx12
