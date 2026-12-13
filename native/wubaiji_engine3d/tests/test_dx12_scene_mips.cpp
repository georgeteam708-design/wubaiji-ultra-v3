#include "scene/scene_asset_mips.hpp"

#include <algorithm>
#include <array>
#include <cstdio>
#include <utility>

using namespace e3d::dx12;

namespace {

DecodedSceneTexture image(uint32_t w, uint32_t h, uint8_t fill = 0) {
    DecodedSceneTexture texture;
    texture.width = w;
    texture.height = h;
    texture.rgba8.assign(w * h * 4, fill);
    return texture;
}

// Keep checks enabled for the release CTest configuration.
#define CHECK(expr) do { if (!(expr)) { \
    std::fprintf(stderr, "line %d: %s\n", __LINE__, #expr); return 1; \
} } while (false)

} // namespace

int main() {
    std::array colours{image(2, 2), image(5, 1), image(1, 3), image(1, 1)};
    colours[0].rgba8 = {0,0,0,0, 255,255,255,255, 255,255,255,255, 0,0,0,0};
    std::fill_n(colours[1].rgba8.begin() + 8, 4, 255);
    std::fill_n(colours[2].rgba8.begin() + 8, 4, 255);
    const auto original = colours[0].rgba8;
    CHECK(build_scene_texture_mips(colours));
    CHECK(colours[0].rgba8 == original && colours[0].mip_count == 2);
    CHECK(colours[0].mip_rgba8 == std::vector<uint8_t>({188,188,188,128}));
    // A 5-wide image must share its middle texel equally between both halves.
    CHECK(colours[1].mip_count == 3 && colours[1].mip_rgba8.size() == 12);
    for (size_t i = 0; i < 12; i += 4) {
        CHECK(colours[1].mip_rgba8[i] == 124 && colours[1].mip_rgba8[i+3] == 51);
    }
    CHECK(colours[2].mip_rgba8 == std::vector<uint8_t>({156,156,156,85}));
    CHECK(colours[3].mip_count == 1 && colours[3].mip_rgba8.empty());

    std::array normals{image(2, 1), image(2, 1)};
    normals[0].is_srgb = normals[1].is_srgb = false;
    normals[0].rgba8 = {255,128,128,0, 128,255,128,255};
    normals[1].rgba8 = {255,128,128,255, 0,127,127,255};
    CHECK(build_scene_texture_mips(normals));
    CHECK(normals[0].mip_rgba8 == std::vector<uint8_t>({218,218,128,128}));
    CHECK(normals[1].mip_rgba8 == std::vector<uint8_t>({128,128,255,255}));

    std::array bounded{image(2, 2), image(2, 2), image(2, 2), image(2, 2)};
    bounded[0].width = UINT32_MAX;
    bounded[1].rgba8.pop_back();
    for (int run = 0; run < 2; ++run) {
        CHECK(build_scene_texture_mips(bounded, {}, 4));
        CHECK(bounded[0].mip_count == 1 && bounded[1].mip_count == 1);
        CHECK(bounded[2].mip_count == 2 && bounded[3].mip_count == 1);
    }
    std::array large{image(1024, 1024, 73)};
    int checks = 0;
    CHECK(!build_scene_texture_mips(large, [&] { return ++checks >= 3; }));
    CHECK(large[0].mip_count == 1 && large[0].mip_rgba8.empty());
    CHECK(build_scene_texture_mips(large));
    CHECK(large[0].mip_count == 11 && large[0].mip_rgba8.size() == 1398100);
    CHECK(std::all_of(large[0].mip_rgba8.begin(), large[0].mip_rgba8.end(),
                      [](uint8_t byte) { return byte == 73; }));
    return 0;
}
