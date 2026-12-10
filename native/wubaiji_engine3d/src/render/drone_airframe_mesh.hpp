#pragma once

#include "scene/scene_assets.hpp"

#include <cstdint>
#include <vector>

namespace e3d::dx12 {

// Builds a procedural commercial-grade quadcopter mesh (~180 tris) in unit local meters:
// - Carbon hull + top battery pack + 4 X-arms + 4 motor bells (uv in [0,1])
// - 4 spinning rotor discs (uv = {0, 2} + radial dir in normal/uv)
// - Glowing underbody RGBW LED diffuser dome (uv.x >= 1.5)
void build_quadcopter_airframe_mesh(
    std::vector<PbrVertex>& out_vertices,
    std::vector<uint32_t>& out_indices
);

} // namespace e3d::dx12
