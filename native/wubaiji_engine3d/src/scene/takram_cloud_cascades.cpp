#include "scene/takram_cloud_cascades.hpp"

#include <algorithm>
#include <cmath>

// CascadedShadowMaps / FrustumCorners from Takram three-clouds 0.7.6.
// Copyright (c) Shota Matsuda. MIT; see the bundled Takram-MIT-LICENSE.txt.
//
// Copyright (c) 2019 vtHawk
//
// Permission is hereby granted, free of charge, to any person obtaining a copy
// of this software and associated documentation files (the "Software"), to deal
// in the Software without restriction, including without limitation the rights
// to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
// copies of the Software, and to permit persons to whom the Software is
// furnished to do so, subject to the following conditions:
//
// The above copyright notice and this permission notice shall be included in
// all copies or substantial portions of the Software.
//
// THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
// IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
// FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
// AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
// LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
// OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
// THE SOFTWARE.

namespace e3d::dx12 {
namespace {

using FrustumCorners = std::array<glm::dvec3, 4>;

glm::dvec3 project(const glm::dmat4& matrix, const glm::dvec3& point) {
    const glm::dvec4 transformed = matrix * glm::dvec4(point, 1.0);
    return glm::dvec3(transformed) / transformed.w;
}

glm::dmat4 look_at_orientation(const glm::dvec3& eye, const glm::dvec3& target) {
    const glm::dvec3 up(0.0, 1.0, 0.0);
    glm::dvec3 z = eye - target;
    if (glm::dot(z, z) == 0.0) z.z = 1.0;
    z = glm::normalize(z);
    auto x = glm::cross(up, z);
    if (glm::dot(x, x) == 0.0) {
        z.z += 0.0001;
        z = glm::normalize(z);
        x = glm::cross(up, z);
    }
    x = glm::normalize(x);
    const auto y = glm::cross(z, x);
    return glm::dmat4(glm::dvec4(x, 0.0), glm::dvec4(y, 0.0), glm::dvec4(z, 0.0), glm::dvec4(0, 0, 0, 1));
}

double sun_view_distance(const glm::dmat4& camera_world, const glm::dvec3& sun_world) {
    const glm::dvec3 camera_ecef(camera_world[3].x, -camera_world[3].z, camera_world[3].y + 6360050.0);
    const glm::dvec3 sun_ecef(sun_world.x, -sun_world.z, sun_world.y);
    const glm::dvec3 radii(6378137.0, 6378137.0, 6356752.3142451793);
    const glm::dvec3 normal = glm::normalize(camera_ecef / (radii * radii));
    return glm::mix(1.0e6, 1.0e3, glm::dot(sun_ecef, normal));
}

}  // namespace

// Geodetic height uses the same WGS84 surface-projection iteration as Takram's
// projectOnEllipsoidSurface.ts (MIT, bundled Takram license).
float takram_cloud_camera_height(const glm::dvec3& world) {
    const glm::dvec3 position(world.x, -world.z, world.y + 6360050.0);
    const glm::dvec3 radii(6378137.0, 6378137.0, 6356752.3142451793);
    const auto reciprocal = 1.0 / (radii * radii);
    const auto square = position * position * reciprocal;
    const double norm_squared = square.x + square.y + square.z;
    const double ratio = std::sqrt(1.0 / norm_squared);
    if (!std::isfinite(ratio)) return 0.0f;
    const auto intersection = position * ratio;
    auto projected = intersection;
    if (norm_squared >= 0.1) {
        const auto gradient = intersection * reciprocal * 2.0;
        double lambda = ((1.0 - ratio) * glm::length(position)) / (glm::length(gradient) * 0.5);
        double correction = 0.0, residual;
        glm::dvec3 scale;
        do {
            lambda -= correction;
            scale = 1.0 / (1.0 + lambda * reciprocal);
            const auto scale_squared = scale * scale;
            residual = glm::dot(square, scale_squared) - 1.0;
            correction = residual / (-2.0 * glm::dot(square, scale_squared * scale * reciprocal));
        } while (std::abs(residual) > 1e-12);
        projected = position * scale;
    }
    const auto delta = position - projected;
    return static_cast<float>(glm::sign(glm::dot(delta, position)) * glm::length(delta));
}

std::array<CloudShadowCascade, kCloudShadowCascades> takram_cloud_cascades(
    const glm::dmat4& camera_world, const glm::dmat4& inverse_webgl_projection,
    double near_plane, double far_plane, const glm::dvec3& sun_world) {
    const std::array<glm::dvec2, 4> clip{{{1, 1}, {1, -1}, {-1, -1}, {-1, 1}}};
    FrustumCorners near_corners, far_corners;
    for (size_t i = 0; i < clip.size(); ++i) {
        near_corners[i] = project(inverse_webgl_projection, glm::dvec3(clip[i], -1.0));
        const auto far = project(inverse_webgl_projection, glm::dvec3(clip[i], 1.0));
        far_corners[i] = far * std::min(far_plane / std::abs(far.z), 1.0);
    }

    const auto light_orientation = look_at_orientation(glm::dvec3(0.0), -sun_world);
    const auto camera_to_light = glm::inverse(light_orientation) * camera_world;
    const double distance = sun_view_distance(camera_world, sun_world);
    std::array<CloudShadowCascade, kCloudShadowCascades> result;
    double start = 0.0;
    for (size_t layer = 0; layer < result.size(); ++layer) {
        const double p = static_cast<double>(layer + 1) / result.size();
        const double uniform = (near_plane + (far_plane - near_plane) * p) / far_plane;
        const double logarithmic = near_plane * std::pow(far_plane / near_plane, p) / far_plane;
        // CloudsEffect overrides the general CascadedShadowMaps default of 0.5.
        const double end = glm::mix(uniform, logarithmic, 0.6);
        FrustumCorners cascade_near, cascade_far;
        for (size_t i = 0; i < clip.size(); ++i) {
            cascade_near[i] = near_corners[i] + (far_corners[i] - near_corners[i]) * start;
            cascade_far[i] = near_corners[i] + (far_corners[i] - near_corners[i]) * end;
        }

        double diagonal = std::max(glm::distance(cascade_far[0], cascade_far[2]), glm::distance(cascade_far[0], cascade_near[2]));
        const double depth = cascade_far[0].z / (far_plane - near_plane);
        diagonal += 0.25 * depth * depth * (far_plane - near_plane);
        const double radius = diagonal * 0.5;
        auto lowest = project(camera_to_light, cascade_near[0]);
        auto highest = lowest;
        for (size_t i = 0; i < clip.size(); ++i) {
            const auto from = project(camera_to_light, cascade_near[i]);
            const auto to = project(camera_to_light, cascade_far[i]);
            lowest = glm::min(lowest, glm::min(from, to));
            highest = glm::max(highest, glm::max(from, to));
        }
        auto center = (lowest + highest) * 0.5;
        center.z = highest.z;
        const double texel = 2.0 * radius / kCloudShadowSize;
        center.x = std::floor(center.x / texel + 0.5) * texel;
        center.y = std::floor(center.y / texel + 0.5) * texel;
        center = project(light_orientation, center);

        const auto position = center + sun_world * distance;
        auto inverse_view = look_at_orientation(center, position);
        inverse_view[3] = glm::dvec4(position, 1.0);
        const auto projection = glm::orthoRH_NO(-radius, radius, -radius, radius, 0.0, radius * 2.0);
        result[layer] = {{start, end}, projection * glm::inverse(inverse_view), inverse_view * glm::inverse(projection)};
        start = end;
    }
    return result;
}

}  // namespace e3d::dx12
