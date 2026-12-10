#pragma once

#include "scene/scene_assets.hpp"

#include <glm/glm.hpp>
#include <array>
#include <cstdint>
#include <string>
#include <vector>

namespace e3d::dx12 {

struct PerforatedWallVertex {
    glm::vec3 position;
    glm::vec3 normal;
    glm::vec2 uv;
};

struct PerforatedWallMesh {
    std::vector<PerforatedWallVertex> vertices;
    std::vector<uint32_t> indices;
    uint32_t cell_columns = 0;
    uint32_t cell_rows = 0;
    float open_area_ratio = 0.0f;
};

// Builds a physical perforated LED/mesh video wall grid with true geometric apertures so
// light, water, and depth-caster occlusion pass physically through the holes (never a solid fake plane).
PerforatedWallMesh build_perforated_video_wall_mesh(
    float width_m,
    float height_m,
    float pixel_pitch_mm,
    float hole_ratio,
    uint32_t max_cells_per_axis = 64
);

struct VideoClipRef {
    std::string clip_id;
    std::string asset_id;
    int64_t start_us = 0;
    int64_t duration_us = 0;
    std::string sha256;
    std::string project_key;
    std::string local_path;
};

struct ProjectorGpuParams {
    glm::mat4 world_to_clip{1.0f};
    float edge_width_uv = 0.02f;
    float depth_bias = 0.0003f;
    float brightness = 1.0f;
    bool ready = false;
    bool allow_waterscreen = true;
    bool allow_models = true;
    bool allow_ground = true;
    bool alpha_key = false;
    glm::vec3 chroma_key_linear{0.0f};
    float chroma_tolerance = 0.0f;
    bool water_reflection = false;
    bool waterscreen_mask = false;
    float mask_edge = 0.08f;
    float keystone_h = 0.0f;
    float keystone_v = 0.0f;
    float soft_edge_l = 0.02f;
    float soft_edge_r = 0.02f;
    float soft_edge_t = 0.02f;
    float soft_edge_b = 0.02f;
    float throw_ratio = 0.0f;
    float lumens = 25000.0f;
    float lens_shift_h = 0.0f;
    float lens_shift_v = 0.0f;
    float focus_distance = 12.0f;
    float defocus_blur = 0.0f;
    float beam_haze = 0.0f;
    float soft_edge_gamma = 2.2f;
    std::array<float, 8> warp_corners{0.0f, 0.0f, 1.0f, 0.0f, 1.0f, 1.0f, 0.0f, 1.0f};
};

struct VideoTexturePayload {
    uint32_t width = 0;
    uint32_t height = 0;
    std::vector<uint8_t> rgba8;
    uint32_t gpu_tex_id = 0;
    bool dirty = false;
    std::string video_path;
    std::vector<VideoClipRef> clips;
    bool loop = true;
    double clip_start_sec = 0.0;
    double playback_rate = 1.0;
};

struct VideoWallRenderable {
    std::string id;
    glm::vec3 position{0.0f};
    glm::vec3 rotation_deg{0.0f};
    float scale = 1.0f;
    glm::mat4 world_matrix{1.0f};
    float width_m = 8.0f;
    float height_m = 4.5f;
    float pixel_pitch_mm = 20.0f;
    float hole_ratio = 0.45f;
    float brightness = 1.5f;
    bool alpha_mask = true;
    glm::vec3 chroma_key_linear{0.0f};
    float chroma_tolerance = 0.0f;
    bool water_reflection = false;
    std::vector<PbrVertex> vertices;
    std::vector<uint32_t> indices;
    uint32_t gpu_mesh_id = 0;
    VideoTexturePayload texture;
};

struct VideoProjectorRenderable {
    std::string id;
    glm::vec3 position{0.0f};
    glm::vec3 rotation_deg{0.0f};
    float fov_deg = 45.0f;
    float aspect = 16.0f / 9.0f;
    float throw_distance = 40.0f;
    bool show_frustum = true;
    ProjectorGpuParams params{};
    VideoTexturePayload texture;
};

struct LaserLocatorRenderable {
    std::string id;
    glm::vec3 position{0.0f};
    glm::vec3 rotation_deg{0.0f};
    float scan_angle_deg = 45.0f;
    float range_m = 28.0f;
    glm::vec3 color{0.15f, 1.0f, 0.48f};
    bool test_pattern = false;
};

struct FireworkLocatorRenderable {
    std::string id;
    glm::vec3 position{0.0f};
    glm::vec3 rotation_deg{0.0f};
    float apex_height_m = 24.0f;
    float elevation_deg = 85.0f;
    float spread_deg = 35.0f;
    glm::vec3 color{1.0f, 0.72f, 0.22f};
};

struct DroneLocatorRenderable {
    std::string id;
    glm::vec3 position{0.0f};
    glm::vec3 rotation_deg{0.0f};
    glm::vec3 box_size{16.0f, 18.0f, 16.0f};
    uint32_t count = 64u;
};

struct LaserFanInstance {
    glm::vec3 origin{0.0f};
    glm::vec3 p0{0.0f};
    glm::vec3 p1{0.0f};
    glm::vec3 color{0.0f, 1.0f, 0.25f};
    float beam_haze = 0.28f;
    float alpha = 0.85f;
    bool water_reflection = false;
    glm::vec3 color_end{0.0f, 1.0f, 0.25f};
    bool has_color_end = false;
    bool surface_project = false;
    float beam_divergence_mrad = 1.5f;
    float aperture_flare = 0.75f;
};

struct VisualSceneData {
    std::vector<VideoProjectorRenderable> projectors;
    std::vector<VideoWallRenderable> walls;
    std::vector<LaserFanInstance> laser_fans;
    std::vector<LaserLocatorRenderable> laser_locators;
    std::vector<FireworkLocatorRenderable> firework_locators;
    std::vector<DroneLocatorRenderable> drone_locators;
};

// Resolves active local video path and local playback seconds at show_seconds across scheduled clips.
std::string resolve_video_path_for_time(
    const VideoTexturePayload& payload,
    double show_seconds,
    double* out_media_seconds = nullptr
);

// Converts perforated wall vertices into shared PBR vertex layout for zero-overhead GPU batching.
void build_perforated_video_wall_pbr(
    float width_m,
    float height_m,
    float pixel_pitch_mm,
    float hole_ratio,
    std::vector<PbrVertex>& out_vertices,
    std::vector<uint32_t>& out_indices,
    uint32_t max_cells_per_axis = 48
);

// Builds a commercial fine-pitch LED mesh wall (double-sided micro-LED lattice panel + slim dark metallic bezel frame).
void build_commercial_led_wall_pbr(
    float width_m,
    float height_m,
    std::vector<PbrVertex>& out_vertices,
    std::vector<uint32_t>& out_indices
);

// Computes the right-handed D3D [0,1] projection matrix matching Three.js ProjectorLightNode rules (+ lens shift).
glm::mat4 compute_projector_world_to_clip(
    const glm::vec3& position,
    const glm::vec3& rotation_deg,
    float fov_deg,
    float aspect,
    float near_m,
    float far_m,
    float lens_shift_h = 0.0f,
    float lens_shift_v = 0.0f
);

} // namespace e3d::dx12
