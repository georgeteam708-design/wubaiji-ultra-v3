#pragma once

#include "core/math_types.hpp"

#include <cstddef>
#include <cstdint>
#include <vector>

namespace e3d::dx12 {

struct JetRuntime;

struct WaterContactLanding {
    glm::vec3 position;
    float radius;
    float energy;
    float weight;
    float launch_speed;
    size_t jet_index;
};

void evaluate_water_contacts(const std::vector<JetRuntime>& jets, uint32_t history_head, float history_lag,
                             float water_y, const glm::vec2& wind, std::vector<WaterContactLanding>& result);

}  // namespace e3d::dx12
