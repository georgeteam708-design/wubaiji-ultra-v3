#include "scene/ocean_level.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <map>

namespace e3d::dx12 {
namespace {

double water_bin(float height) {
    return std::floor(static_cast<double>(height) * 10.0 + 0.5);
}

}  // namespace

bool has_authored_ocean_level(float level) {
    return std::isfinite(level) && std::abs(level) >= 1.0e-6f
        && std::abs(level - kLegacyOceanLevel) >= 1.0e-6f;
}

float ocean_pool_level(std::span<const float> heights, float margin) {
    float lowest = std::numeric_limits<float>::infinity();
    for (const float height : heights) {
        if (std::isfinite(height)) lowest = std::min(lowest, height);
    }
    if (!std::isfinite(lowest)) return kLegacyOceanLevel;

    /* The lowest three metres define the pool; tall stage structures do not vote. */
    std::map<double, std::size_t> bands;
    for (const float height : heights) {
        if (std::isfinite(height) && static_cast<double>(height) <= static_cast<double>(lowest) + 3.0) {
            ++bands[water_bin(height)];
        }
    }
    const auto largest = std::max_element(bands.begin(), bands.end(),
        [](const auto& a, const auto& b) { return a.second < b.second; });
    double total = 0.0;
    for (const float height : heights) {
        if (std::isfinite(height) && water_bin(height) == largest->first) total += height;
    }
    const float level = static_cast<float>(total / static_cast<double>(largest->second) - margin);
    return std::max(kLegacyOceanLevel, level);
}

}  // namespace e3d::dx12
