#pragma once

#include "render/takram_cloud_shadow.hpp"
#include "rhi/atmosphere_luts.hpp"

#include <functional>

namespace e3d::dx12 {

struct TakramSkySnapshot {
    glm::dvec3 camera_position{0.0};
    glm::dvec3 sun_world{0.0, 1.0, 0.0};
    glm::dvec2 wind{0.0};
    double clock = 0.0; /* presentation clock in seconds */
    double time = 0.0; /* scene animation time in seconds */
    double altitude_m = 1400.0;
    double exposure = 10.0;
    double night = 0.0;
    float coverage = 0.0f;
    bool visible = true;
    bool aurora = false;
    bool painter = false;
    bool cloud_alpha = true;
    bool view_moved = false;
    bool view_resized = false;
    bool view_lighting_changed = false;
};

bool takram_sky_lighting_key_matches(const TakramSkySnapshot& lhs, const TakramSkySnapshot& rhs);

struct TakramSkyFace {
    const TakramSkySnapshot& snapshot;
    const glm::dmat4& camera_world;
    const glm::dmat4& inverse_projection;
    D3D12_GPU_DESCRIPTOR_HANDLE aerial_and_cloud;
    D3D12_CPU_DESCRIPTOR_HANDLE target;
    uint32_t index;
    float cloud_fade;
};

// Return true after recording a full-face custom composition. Return false
// before recording any draws to use the original linear exposure copy.
using TakramSkyFacePass = std::function<bool(ID3D12GraphicsCommandList*, const TakramSkyFace&)>;

struct TakramSkyAerialFrame {
    const TakramSkySnapshot& snapshot;
    const glm::dmat4& camera_world;
    const glm::dmat4& webgl_projection;
    D3D12_GPU_DESCRIPTOR_HANDLE cloud;
    D3D12_CPU_DESCRIPTOR_HANDLE target;
    uint32_t width;
    uint32_t height;
};

// The target is a writable raw RGBA16F sky. The callback runs before exposure.
using TakramSkyAerialPass = std::function<bool(ID3D12GraphicsCommandList*, DynamicUploadArena&, const TakramSkyAerialFrame&)>;

struct TakramSkyCubeTiming {
    uint32_t rendered_faces;
    uint32_t pending_faces;
    double published_scene_seconds;
    double pending_scene_seconds;
    double publication_ms;
    double cycle_ms;
};

class TakramCloudCube {
public:
    static constexpr uint32_t kFaceSize = 384;
    static constexpr uint32_t kFaceCount = 6;

    bool initialize(Dx12Device& device, const std::string& application_root, const AtmosphereLuts& atmosphere, std::string& error);
    bool update(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena,
                const TakramSkySnapshot& snapshot, std::string& error, const TakramSkyFacePass& compose = {},
                const TakramSkyAerialPass& overlay = {});
    bool ready() const { return generation_ != 0; }
    uint64_t generation() const { return generation_; }
    uint64_t lighting_revision() const { return lighting_revision_; }
    D3D12_GPU_DESCRIPTOR_HANDLE table() const { return pairs_[generation_ < 2 ? 3 : front_].gpu; }
    float mix() const { return mix_; }
    TakramSkyCubeTiming timing() const {
        return {frame_, next_face_, published_.time, pending_.time, publication_ms_, cycle_ms_};
    }
    const TakramCloudResources& resources() const { return resources_; }
    bool can_bypass_night(const TakramSkySnapshot& snapshot) const;
    void reset() { *this = {}; }

private:
    struct Cube {
        ComPtr<ID3D12Resource> texture;
        std::array<D3D12_CPU_DESCRIPTOR_HANDLE, kFaceCount> targets{};
    };
    struct Stage {
        ComPtr<ID3D12RootSignature> root;
        ComPtr<ID3D12PipelineState> pipeline;
        D3D12_GPU_DESCRIPTOR_HANDLE vertex_srv{}, pixel_srv{};
    };

    bool render_face(ID3D12GraphicsCommandList* command, DynamicUploadArena& arena,
                     const TakramSkySnapshot& snapshot, uint32_t face, const TakramSkyFacePass& compose,
                     const TakramSkyAerialPass& overlay);

    TakramCloudResources resources_;
    TakramCloudShadow shadows_;
    std::array<Cube, 3> cubes_;
    std::array<DescriptorHandle, 4> pairs_;
    RenderTarget2D cloud_, velocity_, aerial_, black_, far_depth_;
    Stage ray_stage_, aerial_stage_;
    ComPtr<ID3D12RootSignature> copy_root_;
    ComPtr<ID3D12PipelineState> copy_pipeline_;
    D3D12_GPU_DESCRIPTOR_HANDLE copy_inputs_{};
    D3D12_GPU_DESCRIPTOR_HANDLE cloud_srv_{};
    GpuMesh fullscreen_;
    TakramSkySnapshot pending_{}, published_{};
    glm::dmat4 previous_view_{1.0};
    double last_face_ms_ = -1e18;
    double publication_ms_ = -1e18;
    double cycle_ms_ = 200.0;
    float mix_ = 1.0f;
    uint64_t generation_ = 0;
    uint64_t lighting_revision_ = 0;
    uint32_t frame_ = 0;
    uint32_t front_ = 0;
    uint32_t next_face_ = 0;
};

}  // namespace e3d::dx12
