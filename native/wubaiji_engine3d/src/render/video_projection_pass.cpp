#include "render/video_projection_pass.hpp"

#include <glm/gtc/matrix_transform.hpp>

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace e3d::dx12 {

namespace {
void append_quad(
    PerforatedWallMesh& mesh,
    const glm::vec3& p0, const glm::vec3& p1,
    const glm::vec3& p2, const glm::vec3& p3,
    const glm::vec2& uv0, const glm::vec2& uv1,
    const glm::vec2& uv2, const glm::vec2& uv3
) {
    const uint32_t base = static_cast<uint32_t>(mesh.vertices.size());
    const glm::vec3 normal(0.0f, 0.0f, 1.0f);
    mesh.vertices.push_back({p0, normal, uv0});
    mesh.vertices.push_back({p1, normal, uv1});
    mesh.vertices.push_back({p2, normal, uv2});
    mesh.vertices.push_back({p3, normal, uv3});
    mesh.indices.push_back(base + 0);
    mesh.indices.push_back(base + 1);
    mesh.indices.push_back(base + 2);
    mesh.indices.push_back(base + 0);
    mesh.indices.push_back(base + 2);
    mesh.indices.push_back(base + 3);
}
} // namespace

PerforatedWallMesh build_perforated_video_wall_mesh(
    float width_m,
    float height_m,
    float pixel_pitch_mm,
    float hole_ratio,
    uint32_t max_cells_per_axis
) {
    if (!std::isfinite(width_m) || !std::isfinite(height_m) || width_m <= 0.0f || height_m <= 0.0f) {
        throw std::invalid_argument("Video wall dimensions must be positive finite values");
    }
    if (!std::isfinite(pixel_pitch_mm) || pixel_pitch_mm <= 0.0f) {
        throw std::invalid_argument("Video wall pixel pitch must be positive");
    }
    const float clamped_hole = std::clamp(hole_ratio, 0.05f, 0.90f);
    const float pitch_m = std::max(0.001f, pixel_pitch_mm * 0.001f);
    const uint32_t cols = std::clamp(static_cast<uint32_t>(std::round(width_m / (pitch_m * 8.0f))), 4u, max_cells_per_axis);
    const uint32_t rows = std::clamp(static_cast<uint32_t>(std::round(height_m / (pitch_m * 8.0f))), 4u, max_cells_per_axis);

    // For a square aperture inside each unit cell, open area = s^2 => aperture side s = sqrt(hole_ratio).
    const float open_side = std::sqrt(clamped_hole);
    const float border = 0.5f * (1.0f - open_side);
    const float half_w = 0.5f * width_m;
    const float half_h = 0.5f * height_m;

    PerforatedWallMesh out;
    out.cell_columns = cols;
    out.cell_rows = rows;
    out.open_area_ratio = open_side * open_side;
    out.vertices.reserve(static_cast<size_t>(cols) * rows * 16u);
    out.indices.reserve(static_cast<size_t>(cols) * rows * 24u);

    for (uint32_t r = 0; r < rows; ++r) {
        const float v0 = static_cast<float>(r) / rows;
        const float v3 = static_cast<float>(r + 1) / rows;
        const float v1 = v0 + border * (v3 - v0);
        const float v2 = v3 - border * (v3 - v0);
        const float y0 = half_h - v0 * height_m;
        const float y1 = half_h - v1 * height_m;
        const float y2 = half_h - v2 * height_m;
        const float y3 = half_h - v3 * height_m;

        for (uint32_t c = 0; c < cols; ++c) {
            const float u0 = static_cast<float>(c) / cols;
            const float u3 = static_cast<float>(c + 1) / cols;
            const float u1 = u0 + border * (u3 - u0);
            const float u2 = u3 - border * (u3 - u0);
            const float x0 = -half_w + u0 * width_m;
            const float x1 = -half_w + u1 * width_m;
            const float x2 = -half_w + u2 * width_m;
            const float x3 = -half_w + u3 * width_m;

            // Top bar, bottom bar, left strut, right strut around physical open hole [x1..x2] x [y2..y1]
            append_quad(out, {x0, y0, 0}, {x3, y0, 0}, {x3, y1, 0}, {x0, y1, 0}, {u0, v0}, {u3, v0}, {u3, v1}, {u0, v1});
            append_quad(out, {x0, y2, 0}, {x3, y2, 0}, {x3, y3, 0}, {x0, y3, 0}, {u0, v2}, {u3, v2}, {u3, v3}, {u0, v3});
            append_quad(out, {x0, y1, 0}, {x1, y1, 0}, {x1, y2, 0}, {x0, y2, 0}, {u0, v1}, {u1, v1}, {u1, v2}, {u0, v2});
            append_quad(out, {x2, y1, 0}, {x3, y1, 0}, {x3, y2, 0}, {x2, y2, 0}, {u2, v1}, {u3, v1}, {u3, v2}, {u2, v2});
        }
    }
    return out;
}

glm::mat4 compute_projector_world_to_clip(
    const glm::vec3& position,
    const glm::vec3& rotation_deg,
    float fov_deg,
    float aspect,
    float near_m,
    float far_m,
    float lens_shift_h,
    float lens_shift_v
) {
    glm::mat4 world_from_proj = glm::translate(glm::mat4(1.0f), position);
    world_from_proj = glm::rotate(world_from_proj, glm::radians(rotation_deg.y), glm::vec3(0.0f, 1.0f, 0.0f));
    world_from_proj = glm::rotate(world_from_proj, glm::radians(rotation_deg.x), glm::vec3(1.0f, 0.0f, 0.0f));
    world_from_proj = glm::rotate(world_from_proj, glm::radians(rotation_deg.z), glm::vec3(0.0f, 0.0f, 1.0f));
    const glm::mat4 view = glm::inverse(world_from_proj);
    glm::mat4 proj = glm::perspectiveRH_ZO(glm::radians(fov_deg), aspect, near_m, far_m);
    proj[2][0] += std::clamp(lens_shift_h, -1.0f, 1.0f) * 2.0f;
    proj[2][1] += std::clamp(lens_shift_v, -1.0f, 1.0f) * 2.0f;
    return proj * view;
}

void build_commercial_led_wall_pbr(
    float width_m,
    float height_m,
    std::vector<PbrVertex>& out_vertices,
    std::vector<uint32_t>& out_indices
) {
    if (!std::isfinite(width_m) || !std::isfinite(height_m) || width_m <= 0.0f || height_m <= 0.0f) {
        throw std::invalid_argument("Video wall dimensions must be positive finite values");
    }
    out_vertices.clear();
    out_indices.clear();
    const float hw = 0.5f * width_m;
    const float hh = 0.5f * height_m;
    auto push_v = [&](glm::vec3 p, glm::vec3 n, glm::vec2 uv) {
        PbrVertex pv{};
        pv.pos[0] = p.x; pv.pos[1] = p.y; pv.pos[2] = p.z;
        pv.normal[0] = n.x; pv.normal[1] = n.y; pv.normal[2] = n.z;
        pv.color[0] = 1.0f; pv.color[1] = 1.0f; pv.color[2] = 1.0f;
        pv.metallic = 0.0f;
        pv.roughness = 0.55f;
        pv.uv[0] = uv.x; pv.uv[1] = uv.y;
        out_vertices.push_back(pv);
    };
    push_v({-hw,  hh, 0.0f}, {0.0f, 0.0f, 1.0f}, {0.0f, 0.0f});
    push_v({ hw,  hh, 0.0f}, {0.0f, 0.0f, 1.0f}, {1.0f, 0.0f});
    push_v({ hw, -hh, 0.0f}, {0.0f, 0.0f, 1.0f}, {1.0f, 1.0f});
    push_v({-hw, -hh, 0.0f}, {0.0f, 0.0f, 1.0f}, {0.0f, 1.0f});
    out_indices = {0u, 1u, 2u, 0u, 2u, 3u};
}

void build_perforated_video_wall_pbr(
    float width_m,
    float height_m,
    float pixel_pitch_mm,
    float hole_ratio,
    std::vector<PbrVertex>& out_vertices,
    std::vector<uint32_t>& out_indices,
    uint32_t max_cells_per_axis
) {
    const auto wall = build_perforated_video_wall_mesh(
        width_m, height_m, pixel_pitch_mm, hole_ratio, max_cells_per_axis);
    out_vertices.clear();
    out_vertices.reserve(wall.vertices.size());
    for (const auto& v : wall.vertices) {
        PbrVertex pv{};
        pv.pos[0] = v.position.x; pv.pos[1] = v.position.y; pv.pos[2] = v.position.z;
        pv.normal[0] = v.normal.x; pv.normal[1] = v.normal.y; pv.normal[2] = v.normal.z;
        pv.color[0] = 1.0f; pv.color[1] = 1.0f; pv.color[2] = 1.0f;
        pv.metallic = 0.0f;
        pv.roughness = 0.6f;
        pv.uv[0] = v.uv.x; pv.uv[1] = v.uv.y;
        out_vertices.push_back(pv);
    }
    out_indices = wall.indices;
}

std::string resolve_video_path_for_time(
    const VideoTexturePayload& payload,
    double show_seconds,
    double* out_media_seconds
) {
    const double rate = (std::isfinite(payload.playback_rate) && payload.playback_rate > 0.0)
        ? payload.playback_rate
        : 1.0;
    const double safe_t = std::max(0.0, show_seconds);
    if (!payload.clips.empty()) {
        const int64_t show_us = static_cast<int64_t>(std::llround(safe_t * 1000000.0));
        for (const auto& clip : payload.clips) {
            if (clip.local_path.empty() || clip.duration_us <= 0) {
                continue;
            }
            if (show_us >= clip.start_us && show_us < (clip.start_us + clip.duration_us)) {
                if (out_media_seconds) {
                    const double rel = (show_seconds - static_cast<double>(clip.start_us) * 1e-6);
                    *out_media_seconds = std::max(0.0, payload.clip_start_sec + rel * rate);
                }
                return clip.local_path;
            }
        }
        if (out_media_seconds) {
            *out_media_seconds = 0.0;
        }
        return {};
    }
    if (!payload.video_path.empty()) {
        if (out_media_seconds) {
            *out_media_seconds = std::max(0.0, safe_t - payload.clip_start_sec) * rate;
        }
        return payload.video_path;
    }
    if (out_media_seconds) {
        *out_media_seconds = 0.0;
    }
    return {};
}

} // namespace e3d::dx12
