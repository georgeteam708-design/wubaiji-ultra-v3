#pragma once

#include <cstddef>
#include <cstdint>
#include <functional>
#include <span>
#include <vector>

namespace e3d::dx12 {

struct DecodedSceneTexture {
    uint32_t width = 0;
    uint32_t height = 0;
    std::vector<uint8_t> rgba8; // Original tight rows, including for non-scene WIC callers.
    bool is_srgb = true; // false for both tangent-space normals and scalar data
    uint32_t gpu_tex_id = 0;
    std::vector<uint8_t> mip_rgba8; // Tight rows of levels 1..N in D3D subresource order.
    uint16_t mip_count = 1;
    bool is_linear_data = false; // independent channels, never renormalise as vectors
};

// Called once by the geometry decoder. Oversized or invalid inputs retain
// level zero. A cancelled decode must not publish the partially built asset.
bool build_scene_texture_mips(std::span<DecodedSceneTexture> textures,
                              const std::function<bool()>& cancelled = {},
                              size_t extra_byte_budget = 32u * 1024u * 1024u);

} // namespace e3d::dx12
