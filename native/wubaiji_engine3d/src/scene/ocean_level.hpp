#pragma once

#include <span>

namespace e3d::dx12 {

inline constexpr float kLegacyOceanLevel = -0.02f;

bool has_authored_ocean_level(float level);
float ocean_pool_level(std::span<const float> heights, float margin);

}  // namespace e3d::dx12
