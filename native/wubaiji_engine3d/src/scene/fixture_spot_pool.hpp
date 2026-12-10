#pragma once

// Native port of the bundled Web FixtureLighting.rank / syncPool camera selection.
// Adaptation and numerical references: assets/fountain_lite/fixture_lighting.js,
// assets/fountain_lite/water_lighting.js, and the bundled Three.js r185 (MIT).
#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <span>

#include <glm/ext/matrix_clip_space.hpp>
#include <glm/glm.hpp>

namespace e3d::dx12 {

constexpr size_t kFixtureLightPoolSize = 4;
constexpr size_t kNoFixtureLight = std::numeric_limits<size_t>::max();
constexpr uint32_t kFixtureShadowSize = 512;
constexpr double kFixtureShadowNear = 0.2;

struct FixtureLightPoolSource {
    glm::dvec3 position{0.0};
    glm::dvec3 direction{0.0};
    glm::dvec3 color{0.0};
    bool directional = false;
    bool authored_pose = false;
    int32_t bulk_index = -1;
};

// The bundle is byFixture[row.fixture], excludes tint neighbors, and retains
// zero-color authored lamps so a dark slot cannot accidentally move shadow slot 0.
struct FixtureLightPoolWaterRow {
    glm::dvec3 outlet_or_anchor{0.0};
    std::span<const size_t> sources;
};

struct FixtureLightPoolView {
    glm::dvec3 eye{0.0};
    glm::dmat4 view_projection{1.0}; // native right handed, D3D [0, 1] depth
};

inline bool fixture_light_in_view(const FixtureLightPoolView& view, const glm::dvec3& point) {
    const glm::dvec4 q = view.view_projection * glm::dvec4(point, 1.0);
    return std::abs(q.x) <= q.w && std::abs(q.y) <= q.w && q.z >= 0.0 && q.z <= q.w;
}

inline double fixture_light_luma(const glm::dvec3& rgb) {
    return 0.2126 * rgb.r + 0.7152 * rgb.g + 0.0722 * rgb.b;
}

class FixtureLightPool {
public:
    // Source and layout revisions are independent. A camera move alone must not
    // invalidate the 150ms ranking hold. Source indexes are stable within a layout.
    void refresh(std::span<const FixtureLightPoolSource> sources,
                 std::span<const FixtureLightPoolWaterRow> water_rows,
                 const FixtureLightPoolView& view, double now_seconds, double range,
                 uint64_t layout_revision, uint64_t color_revision, uint64_t policy_revision) {
        if (now_seconds >= ranked_at_ && now_seconds - ranked_at_ < 0.150 &&
            layout_revision == layout_revision_ && color_revision == color_revision_ &&
            policy_revision == policy_revision_) return;
        ranked_at_ = now_seconds;
        layout_revision_ = layout_revision;
        color_revision_ = color_revision;
        policy_revision_ = policy_revision;
        ranked_.fill(kNoFixtureLight);
        ranked_count_ = 0;

        double focused_score = 0.0;
        for (const auto& row : water_rows) {
            if (row.sources.empty() || row.sources.size() > kFixtureLightPoolSize) continue;
            if (std::any_of(row.sources.begin(), row.sources.end(),
                    [&](size_t i) { return !sources[i].authored_pose; })) continue;
            double brightness = 0.0;
            for (size_t i : row.sources) brightness += fixture_light_luma(sources[i].color);
            if (brightness <= 0.004) continue;
            const glm::dvec3 delta = row.outlet_or_anchor - view.eye;
            const glm::dvec4 q = view.view_projection * glm::dvec4(row.outlet_or_anchor, 1.0);
            const glm::dvec3 ndc = glm::dvec3(q) / q.w;
            if (std::abs(ndc.x) > 1.2 || std::abs(ndc.y) > 1.2 || ndc.z < 0.0 || ndc.z > 1.0) continue;
            const double score = brightness /
                ((0.1 + ndc.x * ndc.x + ndc.y * ndc.y) * (1.0 + glm::dot(delta, delta) * 0.001));
            if (score > focused_score) {
                focused_score = score;
                ranked_.fill(kNoFixtureLight);
                std::copy(row.sources.begin(), row.sources.end(), ranked_.begin());
                ranked_count_ = row.sources.size();
            }
        }
        if (ranked_count_ != 0) return;

        std::array<double, kFixtureLightPoolSize> scores{};
        for (size_t i = 0; i < sources.size(); ++i) {
            const auto& source = sources[i];
            const double brightness = fixture_light_luma(source.color);
            if (brightness <= 0.001) continue;
            const auto probe = source.position + source.direction * (source.directional ? range * 0.3 : 2.0);
            const bool visible = fixture_light_in_view(view, source.position) || fixture_light_in_view(view, probe);
            const glm::dvec3 offset = source.position - view.eye;
            const double score = brightness * (visible ? 1.0 : 0.02) / (1.0 + 0.02 * glm::dot(offset, offset));
            size_t at = std::min(ranked_count_, kFixtureLightPoolSize - 1);
            if (ranked_count_ == kFixtureLightPoolSize && score <= scores[at]) continue;
            if (ranked_count_ < kFixtureLightPoolSize) ++ranked_count_;
            while (at > 0 && score > scores[at - 1]) {
                ranked_[at] = ranked_[at - 1];
                scores[at] = scores[at - 1];
                --at;
            }
            ranked_[at] = i;
            scores[at] = score;
        }
    }

    std::span<const size_t> ranked() const { return {ranked_.data(), ranked_count_}; }

    size_t first_directional(std::span<const FixtureLightPoolSource> sources) const {
        for (size_t i : ranked()) {
            if (sources[i].directional) return i;
        }
        return kNoFixtureLight;
    }

private:
    std::array<size_t, kFixtureLightPoolSize> ranked_{};
    size_t ranked_count_ = 0;
    double ranked_at_ = -std::numeric_limits<double>::infinity();
    uint64_t layout_revision_ = 0, color_revision_ = 0, policy_revision_ = 0;
};

inline glm::dmat4 fixture_shadow_view_projection(const FixtureLightPoolSource& source,
                                                  double outer_angle, double range) {
    // Three Matrix4.lookAt applies this exact perpendicular fallback for a
    // perfectly vertical lamp. It cannot be substituted with the scene key light's view.
    glm::dvec3 z = source.position - (source.position + source.direction);
    if (glm::dot(z, z) == 0.0) z.z = 1.0;
    z = glm::normalize(z);
    const glm::dvec3 world_up(0.0, 1.0, 0.0);
    glm::dvec3 x = glm::cross(world_up, z);
    if (glm::dot(x, x) == 0.0) {
        z.z += 0.0001;
        z = glm::normalize(z);
        x = glm::cross(world_up, z);
    }
    x = glm::normalize(x);
    const glm::dvec3 y = glm::cross(z, x);
    const glm::dmat4 view(
        glm::dvec4(x.x, y.x, z.x, 0.0),
        glm::dvec4(x.y, y.y, z.y, 0.0),
        glm::dvec4(x.z, y.z, z.z, 0.0),
        glm::dvec4(-glm::dot(x, source.position), -glm::dot(y, source.position),
                   -glm::dot(z, source.position), 1.0));
    return glm::perspectiveRH_ZO(2.0 * outer_angle, 1.0, kFixtureShadowNear, range) * view;
}

} // namespace e3d::dx12
