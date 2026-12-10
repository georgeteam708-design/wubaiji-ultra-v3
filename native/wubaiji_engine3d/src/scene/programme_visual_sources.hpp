#pragma once

#include "show_package.hpp"
#include "water_simulation.hpp"

#include <nlohmann/json.hpp>
#include <memory>
#include <span>
#include <stop_token>
#include <vector>

namespace e3d::dx12 {

class ProgrammeVisualSources {
public:
    static constexpr size_t max_wire_bytes = 72u * 1024 * 1024;
    static std::unique_ptr<ProgrammeVisualSources> parse(const nlohmann::json& document, std::stop_token stop);

    const std::string& token() const { return token_; }
    const std::string& programme() const { return programme_; }
    uint64_t revision() const { return revision_; }
    size_t point_count() const { return frame_.size(); }
    int64_t sampled_position_us() const { return sampled_time_us_; }
    bool has_renderables() const { return !tracks_.empty(); }
    std::span<const GpuFxParticle> sample(double show_seconds);

private:
    struct Placement {
        glm::mat4 matrix;
        float scale;
    };
    struct Clip {
        int64_t start_us;
        int64_t end_us;
        std::shared_ptr<const formats::Package> asset;
    };
    struct Track {
        std::vector<Clip> clips;
        std::vector<Placement> placements;
    };

    void reserve_frame();
    void render_clip(const Clip& clip, const Placement& pose, int64_t time_us);

    std::string token_;
    std::string programme_;
    uint64_t revision_ = 0;
    int64_t sampled_time_us_ = -1;
    std::vector<Track> tracks_;
    std::vector<GpuFxParticle> frame_;
};

} // namespace e3d::dx12
