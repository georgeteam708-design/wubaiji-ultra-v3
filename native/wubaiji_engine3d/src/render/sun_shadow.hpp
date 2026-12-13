#pragma once

#include <glm/ext/matrix_clip_space.hpp>
#include <glm/ext/matrix_transform.hpp>
#include <glm/glm.hpp>

namespace e3d::dx12 {

inline constexpr unsigned kSunTileSize = 1024;

struct SunShadow {
    glm::mat4 local;
    glm::mat4 landscape;
    float scale;
};

// Concentric orthographic projections share a depth range and origin. The
// receiver can recover landscape NDC by scaling only the two lateral axes.
inline SunShadow fit_sun_shadow(glm::vec3 center, glm::vec3 direction, float extent, bool wide) {
    const glm::vec3 up = glm::abs(direction.y) > 0.99f ? glm::vec3(0, 0, 1) : glm::vec3(0, 1, 0);
    glm::mat4 view = glm::lookAtRH(glm::vec3(0), -direction, up);
    // Round in a world-anchored light basis. A view already looking at
    // 'center' maps it to (0, 0) and cannot stabilize sub-texel movement.
    const float outer = wide ? 176.0f : extent;
    const float texel = 2.0f * extent / kSunTileSize;
    const glm::vec3 origin = glm::round(glm::mat3(view) * center / texel) * texel;
    view[3] = glm::vec4(-origin - glm::vec3(0, 0, 1.85f * outer), 1.0f);
    const auto project = [&](float r) {
        return glm::orthoRH_ZO(-r, r, -r, r, 1.0f, outer * 4.2f) * view;
    };
    const glm::mat4 local = project(extent);
    return {local, wide ? project(outer) : local, extent / outer};
}

} // namespace e3d::dx12
