#pragma once

#include "render/video_projection_pass.hpp"
#include "show_package.hpp"

#include <glm/glm.hpp>
#include <nlohmann/json.hpp>

#include <cstdint>
#include <memory>
#include <optional>
#include <span>
#include <stop_token>
#include <string>
#include <unordered_map>
#include <vector>

namespace e3d::dx12 {

struct VisualFxParticle {
    glm::vec4 head_size;
    glm::vec4 tail_alpha;
    glm::vec4 color_style;
    glm::vec4 velocity_crown;
};

struct VisualDroneAirframe {
    glm::mat4 world{1.0f};
    glm::mat4 prev_world{1.0f};
    glm::vec4 emissive_rgba{0.0f};
    float scale = 1.0f;
    bool water_reflection = false;
};

struct alignas(16) VisualFireworkSmoke {
    glm::vec4 pos_size{0.0f};
    glm::vec4 vel_alpha{0.0f};
    glm::vec4 color_kind{0.0f};
};

struct alignas(16) VisualFlashLight {
    glm::vec4 pos_radius{0.0f};
    glm::vec4 dir_flags{0.0f};
    glm::vec4 color_intensity{0.0f};
    glm::vec4 cone_range{-2.0f, -2.0f, 90.0f, 0.0f};
};

struct VisualLaserAperture {
    glm::vec3 origin{0.0f};
    glm::vec3 color{0.0f, 1.0f, 0.25f};
    float size = 0.22f;
    float alpha = 0.85f;
    bool water_reflection = false;
};

struct VisualLaserSurfaceRay {
    glm::vec3 origin{0.0f};
    glm::vec3 p0{0.0f};
    glm::vec3 p1{0.0f};
    glm::vec3 color0{0.0f, 1.0f, 0.25f};
    glm::vec3 color1{0.0f, 1.0f, 0.25f};
    bool has_color_end = false;
    float beam_width = 0.06f;
    float divergence_rad = 0.0015f;
    float alpha = 0.85f;
};

struct ActiveVideoSample {
    std::string track_id;
    std::string asset_id;
    std::string project_key;
    std::string sha256;
    std::string local_path;
    int64_t source_time_us = -1;
};

class ProgrammeVisualSourcesV2 {
public:
    static constexpr size_t max_wire_bytes = 72u * 1024 * 1024;
    static std::unique_ptr<ProgrammeVisualSourcesV2> parse(const nlohmann::json& document, std::stop_token stop);

    const std::string& token() const { return token_; }
    const std::string& programme() const { return programme_; }
    uint64_t revision() const { return revision_; }
    int64_t sampled_position_us() const { return sampled_time_us_; }
    bool has_renderables() const { return !tracks_.empty(); }

    void sample(double show_seconds);
    std::span<const VisualFxParticle> drone_points() const { return drone_frame_; }
    std::span<const VisualDroneAirframe> drone_airframes() const { return drone_airframes_; }
    std::span<const VisualFxParticle> firework_points() const { return firework_frame_; }
    std::span<const VisualFireworkSmoke> firework_smoke() const { return smoke_frame_; }
    std::span<const VisualFlashLight> firework_flash_lights() const { return flash_lamps_frame_; }
    std::span<const VisualFxParticle> laser_segments() const { return laser_frame_; }
    std::span<const LaserFanInstance> laser_fans() const { return laser_fans_frame_; }
    std::span<const VisualLaserAperture> laser_apertures() const { return laser_apertures_frame_; }
    std::span<const VisualLaserSurfaceRay> laser_surface_rays() const { return laser_surface_frame_; }
    std::optional<ActiveVideoSample> sample_video_track(const std::string& track_id, double show_seconds) const;

private:
    struct Placement {
        glm::mat4 matrix;
        float scale;
        float brightness = 1.0f;
        bool water_reflection = false;
        glm::vec3 laser_origin{0.0f};
        bool has_laser_origin = false;
        float laser_beam_haze = 0.28f;
        float laser_divergence_mrad = 1.5f;
        float laser_aperture_flare = 0.75f;
        bool laser_surface_project = false;
        glm::vec3 laser_color_end{0.0f};
        bool has_laser_color_end = false;
        float firework_drag = 1.35f;
        bool has_glitter = true;
        float smoke_scale = 1.0f;
        float flash_scale = 1.0f;
        float drone_trail = 0.0f;
    };
    struct Clip {
        int64_t start_us;
        int64_t end_us;
        std::string asset_id;
        std::shared_ptr<const formats::Package> package;
        std::string project_key;
        std::string sha256;
        std::string local_path;
    };
    struct Track {
        std::string id;
        std::string kind;
        std::vector<Clip> clips;
        std::vector<Placement> placements;
    };

    void eval_drone(const Clip& clip, const Placement& pose, int64_t time_us);
    void eval_firework(const Clip& clip, const Placement& pose, int64_t time_us);
    void eval_laser(const Clip& clip, const Placement& pose, int64_t time_us);

    std::string token_;
    std::string programme_;
    uint64_t revision_ = 0;
    int64_t sampled_time_us_ = -1;
    std::vector<Track> tracks_;
    std::unordered_map<std::string, size_t> track_index_;
    std::vector<VisualFxParticle> drone_frame_;
    std::vector<VisualDroneAirframe> drone_airframes_;
    std::vector<VisualFxParticle> firework_frame_;
    std::vector<VisualFireworkSmoke> smoke_frame_;
    std::vector<VisualFlashLight> flash_lamps_frame_;
    std::vector<VisualFxParticle> laser_frame_;
    std::vector<LaserFanInstance> laser_fans_frame_;
    std::vector<VisualLaserAperture> laser_apertures_frame_;
    std::vector<VisualLaserSurfaceRay> laser_surface_frame_;
};

} // namespace e3d::dx12
