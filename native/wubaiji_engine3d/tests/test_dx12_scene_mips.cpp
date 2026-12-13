#include "scene/scene_assets.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdio>
#include <filesystem>
#include <fstream>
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

int check_gltf_maps() {
    // The first 2x1 image contains (0,32,200) and (255,64,100). A second
    // image is referenced only by AO that cannot share the chosen MR slot.
    auto doc = nlohmann::json::parse(R"({
        "asset":{"version":"2.0"}, "extensionsUsed":["KHR_texture_transform"],
        "scene":0, "scenes":[{"nodes":[0]}], "nodes":[{"mesh":0}],
        "meshes":[{"primitives":[]}],
        "images":[
          {"uri":"data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAIAAAABCAYAAAD0In+KAAAAEUlEQVR4nGNgUDjx/79Dyn8AERcEirnIeLoAAAAASUVORK5CYII="},
          {"uri":"data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAIAAAABCAYAAAD0In+KAAAAEUlEQVR4nGNo0HL6fyJE7D8AEP0EHdUDDAEAAAAASUVORK5CYII="}
        ],
        "textures":[{"source":0},{"source":0},{"source":1}],
        "materials":[
          {"pbrMetallicRoughness":{"metallicRoughnessTexture":{"index":0}},"occlusionTexture":{"index":0,"strength":0.25}},
          {"pbrMetallicRoughness":{"metallicRoughnessTexture":{"index":1}},"occlusionTexture":{"index":0,"strength":0.25}},
          {"pbrMetallicRoughness":{"metallicRoughnessTexture":{"index":0}}},
          {"occlusionTexture":{"index":0}},
          {"pbrMetallicRoughness":{"metallicRoughnessTexture":{"index":0}},"occlusionTexture":{"index":2}},
          {"pbrMetallicRoughness":{"metallicRoughnessTexture":{"index":0}},"occlusionTexture":{"index":0,"texCoord":1}},
          {"pbrMetallicRoughness":{"metallicRoughnessTexture":{"index":0}},"occlusionTexture":{"index":0,
            "extensions":{"KHR_texture_transform":{"offset":[0.5,0]}}}},
          {"pbrMetallicRoughness":{"baseColorTexture":{"index":0},"metallicRoughnessTexture":{"index":0}},
            "normalTexture":{"index":1},"occlusionTexture":{"index":0}},
          {"name":"mapped","pbrMetallicRoughness":{"metallicRoughnessTexture":{"index":0,
            "extensions":{"KHR_texture_transform":{"texCoord":1,"offset":[0.25,0]}}}},
            "occlusionTexture":{"index":0,"texCoord":1,"extensions":{"KHR_texture_transform":{"offset":[0.25,0]}}}},
          {"name":"conflict","pbrMetallicRoughness":{"baseColorTexture":{"index":0},"metallicRoughnessTexture":{"index":0,"texCoord":1}}},
          {"name":"missing","occlusionTexture":{"index":0,"texCoord":2}},
          {"occlusionTexture":{"index":0,"strength":0.25}},
          {"occlusionTexture":{"index":0,"strength":0}}
        ],
        "accessors":[
          {"bufferView":0,"componentType":5126,"count":3,"type":"VEC3","min":[0,0,0],"max":[1,1,0]},
          {"bufferView":1,"componentType":5126,"count":3,"type":"VEC2"},
          {"bufferView":2,"componentType":5126,"count":3,"type":"VEC2"}
        ],
        "bufferViews":[{"buffer":0,"byteLength":36},{"buffer":0,"byteOffset":36,"byteLength":24},
            {"buffer":0,"byteOffset":60,"byteLength":24}],
        "buffers":[{"byteLength":84,"uri":"data:application/octet-stream;base64,AAAAAAAAAAAAAAAAAACAPwAAAAAAAAAAAAAAAAAAgD8AAAAAAAAAAAAAAAAAAIA/AAAAAAAAAAAAAIA/AACAPgAAAD8AAAA/AACAPgAAAAAAAIA/"}]
    })");
    for (size_t i = 0; i < doc["materials"].size(); ++i) {
        doc["meshes"][0]["primitives"].push_back({
            {"attributes", {{"POSITION",0},{"TEXCOORD_0",1},{"TEXCOORD_1",2}}}, {"material",i}});
    }
    const auto id = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto path = std::filesystem::temp_directory_path() / ("wbj-orm-" + std::to_string(id) + ".gltf");
    {
        std::ofstream file(path, std::ios::binary);
        file << doc;
        CHECK(file.good());
    }
    const auto utf8 = path.u8string();
    const std::string url(utf8.begin(), utf8.end());
    SceneAssetManager manager;
    manager.sync_rows(nlohmann::json::array({{{"id","maps"},{"format","gltf"},{"url",url}}}));
    std::error_code ec;
    std::filesystem::remove(path, ec);
    const auto* asset = manager.find("maps");
    CHECK(asset && asset->loaded && asset->geometry);
    const auto& meshes = asset->geometry->submeshes;
    const auto& textures = asset->geometry->textures;
    CHECK(asset->geometry->total_triangles == 13 && meshes.size() == 9 && textures.size() == 3);
    CHECK(meshes[0].indices.size() == 6 && meshes[0].has_metallic_roughness_map && meshes[0].occlusion_strength == 0.25f);
    CHECK(meshes[1].indices.size() == 12 && meshes[1].has_metallic_roughness_map && meshes[1].occlusion_strength == 0.0f);
    CHECK(!meshes[2].has_metallic_roughness_map && meshes[2].occlusion_strength == 1.0f);
    const int orm = meshes[0].orm_texture_index;
    CHECK(orm >= 0 && static_cast<size_t>(orm) < textures.size());
    for (size_t i : {1, 2, 3, 4, 7}) CHECK(meshes[i].orm_texture_index == orm);
    CHECK(!textures[orm].is_srgb && textures[orm].is_linear_data);
    CHECK(textures[orm].mip_rgba8 == std::vector<uint8_t>({128,48,150,255}));
    const int color = meshes[3].texture_index, normal = meshes[3].normal_texture_index;
    CHECK(color >= 0 && normal >= 0 && color < 3 && normal < 3);
    CHECK(textures[color].is_srgb && textures[color].mip_rgba8.size() == 4 && textures[color].mip_rgba8.front() == 188);
    CHECK(!textures[normal].is_srgb && !textures[normal].is_linear_data && textures[normal].mip_rgba8.size() == 4);
    CHECK(textures[normal].mip_rgba8 != textures[orm].mip_rgba8);
    CHECK(meshes[4].has_metallic_roughness_map && meshes[4].occlusion_strength == 1.0f);
    CHECK(!meshes[4].vertices.empty() && meshes[4].vertices[0].uv[0] == 0.5f && meshes[4].vertices[0].uv[1] == 0.5f);
    CHECK(meshes[5].texture_index == color && !meshes[5].has_metallic_roughness_map && meshes[5].orm_texture_index < 0);
    CHECK(meshes[6].orm_texture_index < 0 && meshes[6].occlusion_strength == 0.0f);
    CHECK(!meshes[7].has_metallic_roughness_map && meshes[7].occlusion_strength == 0.25f);
    CHECK(meshes[8].orm_texture_index < 0 && meshes[8].occlusion_strength == 0.0f);
    return 0;
}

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

    std::array packed{image(2, 2), image(3, 1)};
    for (auto& texture : packed) {
        texture.is_srgb = false;
        texture.is_linear_data = true;
        std::fill_n(texture.rgba8.end() - 4, 4, 255);
    }
    CHECK(build_scene_texture_mips(packed));
    CHECK(packed[0].mip_rgba8 == std::vector<uint8_t>({64,64,64,64}));
    CHECK(packed[1].mip_rgba8 == std::vector<uint8_t>({85,85,85,85}));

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
    return check_gltf_maps();
}
