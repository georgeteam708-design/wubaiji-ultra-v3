#pragma once

#define GLM_FORCE_RADIANS
#define GLM_FORCE_DEPTH_ZERO_TO_ONE
#include <glm/glm.hpp>
#include <glm/gtc/constants.hpp>
#include <glm/gtc/matrix_transform.hpp>
#include <glm/gtc/quaternion.hpp>
#include <glm/gtc/type_ptr.hpp>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdint>
#include <filesystem>
#include <limits>
#include <string>
#include <string_view>

namespace e3d::dx12 {

constexpr float kPi = 3.14159265358979323846f;
constexpr float kDegToRad = kPi / 180.0f;
constexpr float kRadToDeg = 180.0f / kPi;
constexpr float kPitchLimit = 1.45f;
constexpr float kMinDistance = 0.1f;
constexpr float kMaxDistance = 100000.0f;

struct CameraState {
    glm::vec3 target{0.0f, 0.0f, 0.0f};
    float distance = 24.0f;
    float yaw_radians = 0.0f;
    float pitch_radians = 0.12f;
    float roll_radians = 0.0f;
    float vertical_fov_radians = 45.0f * kDegToRad;
    float near_plane = 0.05f;
    float far_plane = 4000.0f;

    glm::vec3 direction() const {
        const float cp = std::cos(pitch_radians);
        return glm::vec3(std::sin(yaw_radians) * cp, std::sin(pitch_radians), std::cos(yaw_radians) * cp);
    }

    glm::vec3 eye() const {
        return target + direction() * distance;
    }

    glm::vec3 right() const {
        const glm::vec3 base_r(std::cos(yaw_radians), 0.0f, -std::sin(yaw_radians));
        if (std::abs(roll_radians) <= 1e-6f) return base_r;
        const glm::vec3 base_u = glm::cross(base_r, -direction());
        return base_r * std::cos(roll_radians) + base_u * std::sin(roll_radians);
    }

    glm::vec3 upward() const {
        const glm::vec3 base_r(std::cos(yaw_radians), 0.0f, -std::sin(yaw_radians));
        const glm::vec3 base_u = glm::cross(base_r, -direction());
        if (std::abs(roll_radians) <= 1e-6f) return base_u;
        return base_u * std::cos(roll_radians) - base_r * std::sin(roll_radians);
    }

    float effective_far() const {
        return std::max(far_plane, distance * 5.0f);
    }

    glm::mat4 view_matrix() const {
        const glm::vec3 up_vec = std::abs(roll_radians) <= 1e-6f ? glm::vec3(0.0f, 1.0f, 0.0f) : glm::normalize(upward());
        return glm::lookAtRH(eye(), target, up_vec);
    }

    glm::mat4 projection_matrix(float aspect, bool ortho = false, float jitter_x_ndc = 0.0f, float jitter_y_ndc = 0.0f) const {
        const float safe_aspect = std::max(0.05f, aspect);
        glm::mat4 proj;
        if (ortho) {
            const float half_h = std::max(0.35f, distance * std::tan(vertical_fov_radians * 0.5f));
            const float half_w = half_h * safe_aspect;
            proj = glm::orthoRH_ZO(-half_w, half_w, -half_h, half_h, -500.0f, effective_far());
        } else {
            proj = glm::perspectiveRH_ZO(vertical_fov_radians, safe_aspect, near_plane, effective_far());
        }
        if (jitter_x_ndc != 0.0f || jitter_y_ndc != 0.0f) {
            proj[2][0] += jitter_x_ndc;
            proj[2][1] += jitter_y_ndc;
        }
        return proj;
    }
};

/* Preserve 100% of preview horizontal and vertical bounds when export aspect differs from preview aspect.
   When export_aspect < preview_aspect (e.g., wide dock-hidden preview exported to 16:9), widens vertical FOV
   so horizontal FOV matches preview_aspect with zero left/right truncation. When export_aspect >= preview_aspect,
   keeps vertical FOV unchanged so vertical bounds never clip. */
inline float fit_preview_vertical_fov(
    float preview_vfov_radians,
    float preview_aspect,
    float export_aspect) {
    constexpr float kMinFov = 5.0f * kDegToRad;
    constexpr float kMaxFov = 165.0f * kDegToRad;
    const float safe_vfov = std::clamp(preview_vfov_radians, kMinFov, kMaxFov);
    if (!(preview_aspect > 0.05f) || !(export_aspect > 0.05f)) {
        return safe_vfov;
    }
    const float ratio = std::max(1.0f, preview_aspect / export_aspect);
    const float adjusted = 2.0f * std::atan(std::tan(safe_vfov * 0.5f) * ratio);
    return std::clamp(adjusted, kMinFov, kMaxFov);
}

struct SafeFrameOverlay {
    bool enabled = false;
    float target_aspect = 16.0f / 9.0f;
    float passepartout_alpha = 0.55f;
};

struct Ray {
    glm::vec3 origin{0.0f};
    glm::vec3 direction{0.0f, 0.0f, -1.0f};

    glm::vec3 at(float t) const { return origin + direction * t; }
};

struct AABB {
    glm::vec3 min_pt{std::numeric_limits<float>::infinity()};
    glm::vec3 max_pt{-std::numeric_limits<float>::infinity()};

    bool valid() const {
        return std::isfinite(min_pt.x) && std::isfinite(max_pt.x) && min_pt.x <= max_pt.x;
    }

    void expand(const glm::vec3& p) {
        min_pt = glm::min(min_pt, p);
        max_pt = glm::max(max_pt, p);
    }

    void expand(const AABB& other) {
        if (!other.valid()) return;
        expand(other.min_pt);
        expand(other.max_pt);
    }

    glm::vec3 center() const { return (min_pt + max_pt) * 0.5f; }
    glm::vec3 extents() const { return (max_pt - min_pt) * 0.5f; }
    float radius() const { return valid() ? glm::length(extents()) : 0.0f; }
};

inline bool ray_intersects_aabb(const Ray& ray, const glm::vec3& low, const glm::vec3& high, float& out_t) {
    float t_min = 0.0f;
    float t_max = std::numeric_limits<float>::max();
    for (int axis = 0; axis < 3; ++axis) {
        const float d = ray.direction[axis];
        const float o = ray.origin[axis];
        if (std::abs(d) < 1e-7f) {
            if (o < low[axis] || o > high[axis]) return false;
            continue;
        }
        float t1 = (low[axis] - o) / d;
        float t2 = (high[axis] - o) / d;
        if (t1 > t2) std::swap(t1, t2);
        t_min = std::max(t_min, t1);
        t_max = std::min(t_max, t2);
        if (t_max < t_min) return false;
    }
    out_t = t_min;
    return true;
}

inline bool ray_intersects_sphere(const Ray& ray, const glm::vec3& center, float radius, float& out_t) {
    const glm::vec3 oc = ray.origin - center;
    const float b = glm::dot(oc, ray.direction);
    const float c = glm::dot(oc, oc) - radius * radius;
    const float disc = b * b - c;
    if (disc < 0.0f) return false;
    const float sq = std::sqrt(disc);
    float t = -b - sq;
    if (t < 0.0f) t = -b + sq;
    if (t < 0.0f) return false;
    out_t = t;
    return true;
}

/* Exact match to assets/fountain_lite/decode.js mountMatrix: Ry * Rx * Rz (degrees). */
inline glm::mat4 mount_matrix_deg(const glm::vec3& euler_deg) {
    const glm::mat4 ry = glm::rotate(glm::mat4(1.0f), euler_deg.y * kDegToRad, glm::vec3(0.0f, 1.0f, 0.0f));
    const glm::mat4 rx = glm::rotate(glm::mat4(1.0f), euler_deg.x * kDegToRad, glm::vec3(1.0f, 0.0f, 0.0f));
    const glm::mat4 rz = glm::rotate(glm::mat4(1.0f), euler_deg.z * kDegToRad, glm::vec3(0.0f, 0.0f, 1.0f));
    return ry * rx * rz;
}

inline float srgb_to_linear(float c) {
    if (c <= 0.04045f) return c / 12.92f;
    return std::pow((c + 0.055f) / 1.055f, 2.4f);
}

inline float halton(uint32_t index, uint32_t base) {
    float f = 1.0f;
    float r = 0.0f;
    while (index > 0) {
        f /= static_cast<float>(base);
        r += f * static_cast<float>(index % base);
        index /= base;
    }
    return r;
}

inline glm::vec2 halton_jitter_pixels(uint32_t frame_index, uint32_t sequence_length = 16) {
    const uint32_t idx = (frame_index % sequence_length) + 1;
    return glm::vec2(halton(idx, 2) - 0.5f, halton(idx, 3) - 0.5f);
}

inline Ray unproject_cursor_ray(
    float client_x,
    float client_y,
    float client_w,
    float client_h,
    const glm::mat4& view,
    const glm::mat4& proj) {
    const float w = std::max(1.0f, client_w);
    const float h = std::max(1.0f, client_h);
    const float ndc_x = (client_x / w) * 2.0f - 1.0f;
    const float ndc_y = 1.0f - (client_y / h) * 2.0f;
    const glm::mat4 inv_vp = glm::inverse(proj * view);
    glm::vec4 near_p = inv_vp * glm::vec4(ndc_x, ndc_y, 0.0f, 1.0f);
    glm::vec4 far_p = inv_vp * glm::vec4(ndc_x, ndc_y, 1.0f, 1.0f);
    if (std::abs(near_p.w) > 1e-8f) near_p /= near_p.w;
    if (std::abs(far_p.w) > 1e-8f) far_p /= far_p.w;
    Ray ray;
    ray.origin = glm::vec3(near_p);
    const glm::vec3 delta = glm::vec3(far_p - near_p);
    const float len = glm::length(delta);
    ray.direction = len > 1e-8f ? (delta / len) : glm::vec3(0.0f, 0.0f, -1.0f);
    return ray;
}

/* 6-plane Gribb-Hartmann frustum for D3D12 clip space (x,y in [-w,w], z in [0,w]). */
struct Frustum {
    std::array<glm::vec4, 6> planes{};

    static Frustum from_view_proj(const glm::mat4& vp) {
        Frustum f;
        const glm::vec4 r0(vp[0][0], vp[1][0], vp[2][0], vp[3][0]);
        const glm::vec4 r1(vp[0][1], vp[1][1], vp[2][1], vp[3][1]);
        const glm::vec4 r2(vp[0][2], vp[1][2], vp[2][2], vp[3][2]);
        const glm::vec4 r3(vp[0][3], vp[1][3], vp[2][3], vp[3][3]);
        f.planes[0] = r3 + r0; /* Left */
        f.planes[1] = r3 - r0; /* Right */
        f.planes[2] = r3 + r1; /* Bottom */
        f.planes[3] = r3 - r1; /* Top */
        f.planes[4] = r2;      /* Near (z >= 0 in DX12 ZO) */
        f.planes[5] = r3 - r2; /* Far  (z <= w) */
        for (auto& p : f.planes) {
            const float len = glm::length(glm::vec3(p));
            if (len > 1e-7f) p /= len;
        }
        return f;
    }

    bool intersects_sphere(const glm::vec3& center, float radius) const {
        for (const auto& p : planes) {
            if (p.x * center.x + p.y * center.y + p.z * center.z + p.w < -radius) {
                return false;
            }
        }
        return true;
    }

    bool intersects_aabb(const AABB& box) const {
        if (!box.valid()) return true;
        for (const auto& p : planes) {
            const float px = (p.x >= 0.0f) ? box.max_pt.x : box.min_pt.x;
            const float py = (p.y >= 0.0f) ? box.max_pt.y : box.min_pt.y;
            const float pz = (p.z >= 0.0f) ? box.max_pt.z : box.min_pt.z;
            if (p.x * px + p.y * py + p.z * pz + p.w < 0.0f) {
                return false;
            }
        }
        return true;
    }
};

/* Estimated projected screen diameter in pixels for smooth LOD selection. */
inline float projected_screen_pixels(
    const glm::vec3& world_pos,
    float world_radius,
    const glm::vec3& cam_eye,
    float vertical_fov_rad,
    float viewport_h) {
    const float dist = std::max(0.25f, glm::length(world_pos - cam_eye));
    const float tan_half = std::max(0.05f, std::tan(vertical_fov_rad * 0.5f));
    return (world_radius / (dist * tan_half)) * viewport_h;
}

/* Safe UTF-8 -> std::filesystem::path on Windows (supports Chinese/Unicode paths without ANSI fopen bugs). */
inline std::filesystem::path path_from_utf8(const std::string& utf8) {
    return std::filesystem::path(
        std::u8string_view(reinterpret_cast<const char8_t*>(utf8.data()), utf8.size()));
}

} // namespace e3d::dx12
