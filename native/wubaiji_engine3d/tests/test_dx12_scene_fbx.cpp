#include "scene/scene_assets.hpp"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <iostream>
#include <string>

using namespace e3d::dx12;

namespace {

bool close(float one, float two) {
    return std::abs(one - two) < 0.001f;
}

bool close(const glm::vec3& a, const glm::vec3& b) {
    return close(a.x, b.x) && close(a.y, b.y) && close(a.z, b.z);
}

bool requirements(const ImportedSceneAsset* asset) {
    if (!asset || !asset->loaded || !asset->geometry || asset->geometry->total_triangles != 12 ||
        asset->geometry->submeshes.size() != 1 || asset->lights.size() != 1)
        return false;
    const auto& geometry = *asset->geometry;
    const auto& mesh = geometry.submeshes.front();
    if (mesh.indices.size() != 36 || mesh.vertices.empty()) return false;
    if (!close(geometry.local_bounds.min_pt, {-0.5f, 0.0f, -0.5f}) ||
        !close(geometry.local_bounds.max_pt, {0.5f, 1.0f, 0.5f}) ||
        !close(asset->world_bounds.min_pt, {2.5f, 0.0f, -0.5f}))
        return false;
    const auto& vertex = mesh.vertices.front();
    const auto& light = asset->lights.front();
    return close(glm::vec3(vertex.color[0], vertex.color[1], vertex.color[2]), {0.8f, 0.45f, 0.2f}) &&
           close(light.local_pos, {0.0f, 2.0f, 0.0f}) &&
           close(light.color, {1.0f, 0.8f, 0.5f}) &&
           close(light.intensity, 1.0f) && !light.directional;
}

std::string source_path(const wchar_t* path) {
    const auto encoded = std::filesystem::path(path).u8string();
    return {reinterpret_cast<const char*>(encoded.data()), encoded.size()};
}

bool texture_requirements(const ImportedSceneAsset* asset) {
    if (!asset || !asset->loaded || !asset->geometry || !asset->geometry->total_triangles) return false;
    const auto& geometry = *asset->geometry;
    return std::any_of(geometry.submeshes.begin(), geometry.submeshes.end(), [&](const auto& submesh) {
        if (submesh.indices.empty() || submesh.texture_index < 0 ||
            static_cast<size_t>(submesh.texture_index) >= geometry.textures.size()) return false;
        const auto& texture = geometry.textures[static_cast<size_t>(submesh.texture_index)];
        return texture.width != 0 && texture.height != 0 &&
               texture.rgba8.size() == static_cast<size_t>(texture.width) * texture.height * 4;
    });
}

} // namespace

int wmain(int argc, wchar_t** argv) {
    if (argc != 2 && argc != 3) return 2;
    const auto source = source_path(argv[1]);
    auto rows = nlohmann::json::array({
        {{"id", "crate"}, {"format", "fbx"}, {"url", source}, {"position", {3.0f, 0.0f, 0.0f}}},
        {{"id", "missing"}, {"format", "fbx"}, {"url", source + ".missing"}},
    });
    if (argc == 3) {
        rows.push_back({{"id", "embedded"}, {"format", "fbx"}, {"url", source_path(argv[2])}});
    }
    SceneAssetManager imported;
    imported.sync_rows(rows);
    if (!requirements(imported.find("crate"))) {
        std::cerr << imported.inspect().dump(2) << '\n';
        return 1;
    }
    const auto* missing = imported.find("missing");
    if (!missing || missing->loaded || !missing->geometry ||
        missing->geometry->total_triangles || missing->error.empty()) return 1;
    if (argc == 3 && !texture_requirements(imported.find("embedded"))) {
        std::cerr << imported.inspect().dump(2) << '\n';
        return 1;
    }
    std::cout << "FBX scene owner loaded source transform, material and light. Missing FBX emitted an error.\n";
    return 0;
}
