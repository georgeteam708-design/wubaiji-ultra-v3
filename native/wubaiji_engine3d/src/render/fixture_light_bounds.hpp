#pragma once

#include "scene/water_simulation.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <cstring>
#include <limits>
#include <span>
#include <vector>

namespace e3d::dx12 {

// Match the consecutive PBR light groups traversed by evalFixtureLamps.
constexpr uint32_t kPbrLightsPerGroup = 16;
constexpr uint32_t kPbrBoundsMinimumLights = 16;
constexpr uint32_t kPbrGroupsPerBlock = 4;
constexpr float kPbrUnboundedEdge = -2.0f;
constexpr uint32_t kPbrLightGridSize = 16;
constexpr uint32_t kPbrLightGridMinGroups = 32;
constexpr uint32_t kPbrLightGridWords = 16;
constexpr uint32_t kPbrLightGridMaxGroups = kPbrLightGridWords * 32;

struct PbrLightBounds {
    glm::vec4 center_edge;    // xyz = AABB center, w = spot max edge, -1 for local or -2 for unbounded
    glm::vec4 half_size;      // xyz = AABB half-size, w = conservative max effective range (> 0 when range-culled)
    glm::vec4 axis_offset;    // xyz = cone axis center, w = max dot(center - pos, axis)
    glm::vec4 axis_half_size; // xyz = cone axis half-size
};
static_assert(sizeof(PbrLightBounds) == 4 * sizeof(glm::vec4));

inline PbrLightBounds unbounded_pbr_light_bounds() noexcept {
    return {glm::vec4(0.0f, 0.0f, 0.0f, kPbrUnboundedEdge), glm::vec4(0.0f), glm::vec4(0.0f), glm::vec4(0.0f)};
}

inline constexpr uint32_t pbr_light_block_count(uint32_t groups) noexcept {
    return groups >= kPbrGroupsPerBlock ? (groups + kPbrGroupsPerBlock - 1) / kPbrGroupsPerBlock : 0;
}

inline bool pbr_lamp_is_lit(const GpuLampSource& lamp) noexcept {
    if (!(lamp.color_intensity.w > 1e-4f)) return false;
    return lamp.color_intensity.r > 1e-4f || lamp.color_intensity.g > 1e-4f || lamp.color_intensity.b > 1e-4f;
}

inline float compute_pbr_lamp_max_range(const GpuLampSource& lamp, float policy_range_m) noexcept {
    const float cap = policy_range_m > 0.5f ? std::max(4.0f, policy_range_m) : 32.0f;
    // Explicit radii bypass the policy cap in the per-light shader.
    if (lamp.cone_range.z > 0.0f) return lamp.cone_range.z;
    const float peak_rgb = std::max({lamp.color_intensity.r, lamp.color_intensity.g, lamp.color_intensity.b});
    const float cone_gain = lamp.dir_flags.w > 0.5f ? 1.0f : 0.25f;
    const float power = std::max(0.0f, peak_rgb * lamp.color_intensity.w * cone_gain);
    const float eff = power > 0.002f ? std::sqrt(power / 0.002f) : 0.0f;
    return std::clamp(eff, 1.5f, cap);
}

inline uint32_t expand_bits_10(uint32_t v) noexcept {
    v = (v * 0x00010001u) & 0xFF0000FFu;
    v = (v * 0x00000101u) & 0x0F00F00Fu;
    v = (v * 0x00000011u) & 0xC30C30C3u;
    v = (v * 0x00000005u) & 0x49249249u;
    return v;
}

inline uint32_t morton_3d_10bit(float nx, float ny, float nz) noexcept {
    const uint32_t ix = static_cast<uint32_t>(std::clamp(nx, 0.0f, 1.0f) * 1023.0f);
    const uint32_t iy = static_cast<uint32_t>(std::clamp(ny, 0.0f, 1.0f) * 1023.0f);
    const uint32_t iz = static_cast<uint32_t>(std::clamp(nz, 0.0f, 1.0f) * 1023.0f);
    return (expand_bits_10(ix) << 2) | (expand_bits_10(iy) << 1) | expand_bits_10(iz);
}

// Compact active lit PBR lights (excluding fixture-pool indices and zero-intensity lights)
// and sort them into tight spatial 3D Morton-code clusters, partitioning spots separately from
// omni underwater LEDs so 16-light groups have minimal AABBs for both cone and range culling.
// NOTE: Water particles continue to read uncompacted `lamps_gpu` so water indices never shift.
inline void compact_and_sort_pbr_lamps(
    std::span<const GpuLampSource> lamps,
    std::span<const uint32_t> excluded_indices,
    std::vector<GpuLampSource>& out_sorted,
    std::vector<std::pair<uint32_t, uint32_t>>& scratch_keys) {
    out_sorted.clear();
    scratch_keys.clear();
    if (lamps.empty()) return;

    const glm::vec3 hi_init(std::numeric_limits<float>::max());
    glm::vec3 bmin(hi_init), bmax(-hi_init);
    scratch_keys.reserve(lamps.size());
    size_t excluded = 0;
    for (uint32_t i = 0; i < static_cast<uint32_t>(lamps.size()); ++i) {
        if (excluded < excluded_indices.size() && i == excluded_indices[excluded]) {
            ++excluded;
            continue;
        }
        const auto& light = lamps[i];
        if (!pbr_lamp_is_lit(light)) continue;
        const glm::vec3 p(light.pos_radius);
        bmin = glm::min(bmin, p);
        bmax = glm::max(bmax, p);
        scratch_keys.emplace_back(0u, i);
    }
    if (scratch_keys.empty()) return;

    const glm::vec3 span = glm::max(bmax - bmin, glm::vec3(1e-3f));
    const glm::vec3 inv_span = 1.0f / span;
    for (auto& [key, idx] : scratch_keys) {
        const auto& light = lamps[idx];
        const glm::vec3 norm = (glm::vec3(light.pos_radius) - bmin) * inv_span;
        const uint32_t kind_bits = (light.dir_flags.w > 1.5f) ? 0xC0000000u
            : (light.dir_flags.w > 0.5f) ? 0x80000000u : 0u;
        key = kind_bits | morton_3d_10bit(norm.x, norm.y, norm.z);
    }
    std::sort(scratch_keys.begin(), scratch_keys.end(), [](const auto& a, const auto& b) {
        return a.first < b.first;
    });

    out_sorted.reserve(scratch_keys.size());
    for (const auto& [_, idx] : scratch_keys) {
        out_sorted.push_back(lamps[idx]);
    }
}

// Traverse the same ordered light list as the PBR upload. Lights in the fixture
// pool are shaded separately and occupy no entry in this list.
inline void write_pbr_light_bounds(std::span<const GpuLampSource> lamps,
                                   std::span<const uint32_t> excluded_indices,
                                   float source_radius, std::span<PbrLightBounds> output,
                                   float policy_range_m = 0.0f) {
    size_t source = 0, excluded = 0;
    const bool enable_range_cull = policy_range_m > 0.5f;
    for (auto& bounds : output) {
        const glm::vec3 highest(std::numeric_limits<float>::max());
        glm::vec3 pos_min(highest), pos_max(-highest), axis_min(highest), axis_max(-highest);
        std::array<const GpuLampSource*, kPbrLightsPerGroup> group{};
        uint32_t count = 0;
        float max_edge = 0.0f;
        float max_range = 0.0f;
        bool all_spots = true;
        bool has_directional = false;
        while (source < lamps.size() && count < group.size()) {
            if (excluded < excluded_indices.size() && source == excluded_indices[excluded]) {
                ++excluded;
                ++source;
                continue;
            }
            const auto& light = lamps[source++];
            group[count++] = &light;
            if (light.dir_flags.w > 1.5f) {
                has_directional = true;
                all_spots = false;
                continue;
            }
            const glm::vec3 position(light.pos_radius), axis(light.dir_flags);
            pos_min = glm::min(pos_min, position);
            pos_max = glm::max(pos_max, position);
            axis_min = glm::min(axis_min, axis);
            axis_max = glm::max(axis_max, axis);
            max_edge = std::max(max_edge, 2.0f * std::max(light.pos_radius.w, source_radius) + 0.001f);
            if (enable_range_cull) {
                max_range = std::max(max_range, compute_pbr_lamp_max_range(light, policy_range_m));
            }
            all_spots = all_spots && light.dir_flags.w > 0.5f && light.cone_range.x < -1.5f;
        }
        if (count == 0 || has_directional) {
            bounds = unbounded_pbr_light_bounds();
            continue;
        }
        const glm::vec3 center = pos_min + (pos_max - pos_min) * 0.5f;
        const glm::vec3 axis_center = (axis_min + axis_max) * 0.5f;
        float max_offset = -std::numeric_limits<float>::max();
        for (uint32_t i = 0; i < count; ++i) {
            const glm::vec3 position(group[i]->pos_radius), axis(group[i]->dir_flags);
            max_offset = std::max(max_offset, glm::dot(center - position, axis));
        }
        bounds.center_edge = glm::vec4(center, all_spots ? max_edge : -1.0f);
        bounds.half_size = glm::vec4(glm::max(center - pos_min, pos_max - center), enable_range_cull ? max_range : 0.0f);
        bounds.axis_offset = glm::vec4(axis_center, max_offset);
        bounds.axis_half_size = glm::vec4(glm::max(axis_center - axis_min, axis_max - axis_center), 0.0f);
    }
}

// Aggregate adjacent Morton groups without reordering their lights. A group
// with no range limit prevents a block range reject, just as a directional
// light prevents any position-based reject for the block.
inline PbrLightBounds merge_pbr_light_block(std::span<const PbrLightBounds> groups) noexcept {
    glm::vec3 pos_min(std::numeric_limits<float>::max());
    glm::vec3 pos_max(-std::numeric_limits<float>::max());
    float max_range = 0.0f;
    bool finite_range = true;
    for (const auto& group : groups) {
        if (group.center_edge.w == kPbrUnboundedEdge) return unbounded_pbr_light_bounds();
        const glm::vec3 center(group.center_edge), half_size(group.half_size);
        pos_min = glm::min(pos_min, center - half_size);
        pos_max = glm::max(pos_max, center + half_size);
        finite_range = finite_range && group.half_size.w > 0.0f;
        max_range = std::max(max_range, group.half_size.w);
    }
    const glm::vec3 center = pos_min + (pos_max - pos_min) * 0.5f;
    return {glm::vec4(center, -1.0f),
            glm::vec4(glm::max(center - pos_min, pos_max - center), finite_range ? max_range : 0.0f),
            glm::vec4(0.0f), glm::vec4(0.0f)};
}

inline void write_pbr_light_blocks(std::span<const PbrLightBounds> groups,
                                   std::span<PbrLightBounds> blocks) noexcept {
    for (size_t block = 0; block < blocks.size(); ++block) {
        const size_t first = block * kPbrGroupsPerBlock;
        blocks[block] = merge_pbr_light_block(groups.subspan(first, std::min(groups.size() - first,
                                                                          size_t(kPbrGroupsPerBlock))));
    }
}

inline constexpr uint32_t pbr_light_grid_rows(uint32_t groups) noexcept {
    return groups >= kPbrLightGridMinGroups && groups <= kPbrLightGridMaxGroups
        ? 1 + kPbrLightGridSize * kPbrLightGridSize : 0;
}

// Packed after the leaf/block bounds. A disabled grid has zero scale in row 0.
// Morton order and every existing leaf/light test are retained on the GPU.
// Spatial light assignment follows Olsson, Billeter and Assarsson (HPG 2012,
// doi:10.2312/EGGH/HPG12/087-096), here in a world grid shared by all views.
inline void write_pbr_light_grid(std::span<const PbrLightBounds> groups,
                                 std::span<PbrLightBounds> output) noexcept {
    output.front().center_edge = glm::vec4(0.0f);
    constexpr uint32_t cell_count = kPbrLightGridSize * kPbrLightGridSize;
    using GridBits = std::array<uint32_t, kPbrLightGridWords>;
    static_assert(sizeof(GridBits) == sizeof(PbrLightBounds));
    std::array<GridBits, cell_count> cells{};

    const double infinity = std::numeric_limits<double>::infinity();
    glm::dvec2 minimum(infinity), maximum(-infinity);
    for (const auto& group : groups) {
        if (group.center_edge.w == kPbrUnboundedEdge || group.half_size.w <= 0.0f) continue;
        const glm::dvec2 center(group.center_edge.x, group.center_edge.z);
        const glm::dvec2 half(group.half_size.x, group.half_size.z);
        minimum = glm::min(minimum, center - half);
        maximum = glm::max(maximum, center + half);
    }
    // Degenerate or non-finite authored coordinates fall back to the ordinary bounds.
    const glm::vec2 origin(minimum);
    const glm::vec2 scale(glm::dvec2(kPbrLightGridSize) / glm::max(maximum - minimum, glm::dvec2(1.0)));
    if (!std::isfinite(origin.x) || !std::isfinite(origin.y) ||
        !std::isfinite(scale.x) || !std::isfinite(scale.y) || scale.x <= 0.0f || scale.y <= 0.0f) return;

    const auto grid_index = [](double coordinate, float base, float factor) {
        return static_cast<uint32_t>(std::clamp((coordinate - base) * factor, 0.0, double(kPbrLightGridSize - 1u)));
    };
    size_t retained = 0;
    for (uint32_t group_index = 0; group_index < groups.size(); ++group_index) {
        const auto& group = groups[group_index];
        uint32_t x0 = 0, z0 = 0, x1 = kPbrLightGridSize - 1u, z1 = kPbrLightGridSize - 1u;
        const double range = group.half_size.w;
        if (group.center_edge.w != kPbrUnboundedEdge && range > 0.0 && std::isfinite(range) &&
            std::isfinite(group.center_edge.x) && std::isfinite(group.center_edge.z) &&
            std::isfinite(group.half_size.x) && std::isfinite(group.half_size.z)) {
            const glm::dvec2 center(group.center_edge.x, group.center_edge.z);
            const glm::dvec2 half(group.half_size.x, group.half_size.z);
            // Inflate to include the range bound's slack and the FP32 world-to-cell multiply at both edges.
            const glm::dvec2 pad = 0.002 + 0.00004 * (glm::abs(center) + half + range + glm::abs(glm::dvec2(origin)));
            const glm::dvec2 lo = center - half - range - pad, hi = center + half + range + pad;
            x0 = grid_index(lo.x, origin.x, scale.x);
            z0 = grid_index(lo.y, origin.y, scale.y);
            x1 = grid_index(hi.x, origin.x, scale.x);
            z1 = grid_index(hi.y, origin.y, scale.y);
        }
        const uint32_t mask = 1u << (group_index & 31u);
        const uint32_t word = group_index >> 5u;
        for (uint32_t z = z0; z <= z1; ++z) {
            for (uint32_t x = x0; x <= x1; ++x) cells[z * kPbrLightGridSize + x][word] |= mask;
        }
        retained += static_cast<size_t>(x1 - x0 + 1u) * (z1 - z0 + 1u);
    }
    // A broad/mixed rig can occupy every cell. Keep the original traversal in that case.
    if (retained * 4 >= groups.size() * cell_count * 3) return;
    output.front().center_edge = glm::vec4(origin, scale);
    std::memcpy(output.data() + 1, cells.data(), sizeof(cells));
}

} // namespace e3d::dx12
