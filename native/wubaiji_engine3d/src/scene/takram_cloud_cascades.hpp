#pragma once

#include "core/math_types.hpp"

#include <array>

namespace e3d::dx12 {

inline constexpr uint32_t kCloudShadowCascades = 2;
inline constexpr uint32_t kCloudShadowSize = 256;

struct CloudShadowCascade {
    glm::dvec2 interval;
    glm::dmat4 matrix;
    glm::dmat4 inverse_matrix;
};

float takram_cloud_camera_height(const glm::dvec3& position);

// The pinned cloud shaders use WebGL clip depth [-1, 1], including for the shadow inverse.
std::array<CloudShadowCascade, kCloudShadowCascades> takram_cloud_cascades(
    const glm::dmat4& camera_world, const glm::dmat4& inverse_webgl_projection,
    double near_plane, double far_plane, const glm::dvec3& sun_world);

}  // namespace e3d::dx12
