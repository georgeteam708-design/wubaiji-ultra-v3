#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include "core/platform_intel.hpp"
#include "dmx/nozzle_screensaver.hpp"
#include "dmx/rig_decoder.hpp"
#include "formats/show_package.hpp"
#include "interaction/cad_blueprint.hpp"
#include "interaction/camera_navigator.hpp"
#include "render/capture_export.hpp"
#include "render/drone_airframe_mesh.hpp"
#include "render/precipitation_pass.hpp"
#include "render/fixture_light_bounds.hpp"
#include "render/sun_shadow.hpp"
#include "render/video_gpu_transfer.hpp"
#include "render/video_projection_pass.hpp"
#include "rhi/dx12_device.hpp"
#include "rhi/dx12_shaders.hpp"
#include "rhi/video_projector_shaders.hpp"
#include "rhi/xess_fg_pipeline.hpp"
#include "scene/environment_look.hpp"
#include "scene/model_loader.hpp"
#include "scene/programme_visual_sources_v2.hpp"
#include "scene/water_simulation.hpp"

#include <glm/gtc/type_ptr.hpp>
#include <mfapi.h>
#include <mferror.h>

#include <algorithm>
#include <bit>
#include <cmath>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <thread>
#include <unordered_map>
#include <vector>

using namespace e3d::dx12;

#define REQUIRE(cond)                                                                              \
    do {                                                                                           \
        if (!(cond)) {                                                                             \
            std::fprintf(stderr, "FAIL [%s:%d]: %s\n", __FILE__, __LINE__, #cond);                 \
            std::exit(1);                                                                          \
        }                                                                                          \
    } while (0)

#define REQUIRE_NEAR(a, b, eps) REQUIRE(std::abs((a) - (b)) <= (eps))

static void test_sun_shadow() {
    const glm::vec3 key(0, 0, 1);
    const auto local = fit_sun_shadow({}, key, 32, false);
    REQUIRE(local.scale == 1 && local.local == local.landscape);
    const auto atlas = fit_sun_shadow({}, key, 32, true);
    const glm::vec4 bank(123, 23, -25, 1);
    const auto near_ndc = atlas.local * bank;
    const auto far_ndc = atlas.landscape * bank;
    REQUIRE(near_ndc.x > 1 && far_ndc.x < 1 && far_ndc.z > 0 && far_ndc.z < 1);
    REQUIRE_NEAR(near_ndc.x * atlas.scale, far_ndc.x, 1e-6f);
    REQUIRE_NEAR(near_ndc.y * atlas.scale, far_ndc.y, 1e-6f);
    REQUIRE_NEAR(near_ndc.z, far_ndc.z, 1e-6f);
    const float texel = 64.0f / kSunTileSize;
    const auto drift = fit_sun_shadow({0.4f * texel, 0, 0}, key, 32, true);
    REQUIRE(drift.local == atlas.local && drift.landscape == atlas.landscape);
    const auto moved = fit_sun_shadow({0.7f * texel, 0, 0}, key, 32, true);
    REQUIRE_NEAR(near_ndc.x - (moved.local * bank).x, 2.0f / kSunTileSize, 1e-6f);
    const auto noon = fit_sun_shadow({10, 5, 20}, {0, 1, 0}, 22, true);
    REQUIRE(glm::abs((noon.local * glm::vec4(10, 5, 20, 1)).x) < 1.0f / kSunTileSize);
}

static void test_imported_light_bulk_order() {
    SceneAssetManager assets;
    assets.sync_rows(nlohmann::json::array({{{"id", "mixed"}, {"format", "box"}}}));
    auto* asset = assets.find("mixed");
    REQUIRE(asset && asset->loaded);
    ImportedLightSource sun;
    sun.kind = ImportedLightKind::Directional;
    sun.directional = true;
    auto black = sun;
    black.color = glm::vec3(0.0f);
    ImportedLightSource point;
    point.intensity = 25.0f;
    auto spot = point;
    spot.kind = ImportedLightKind::Spot;
    spot.directional = true;
    asset->lights = {sun, point, black, spot};

    RigState rig;
    DeviceModelLibrary models;
    NozzleScreensaver screensaver;
    EnvironmentState env;
    FountainSimulation simulation;
    simulation.configure(rig, models, 1.0f, env.water_y);
    simulation.step(0.0, 1.0f / 60.0f, rig, models, assets, screensaver, env,
                    sample_workspace_look(env, 0.0f, 0.0f), CameraState{}, false);
    const auto& lamps = simulation.lamps();
    const auto& pool = simulation.fixture_light_sources();
    REQUIRE(lamps.size() == 3 && pool.size() == 2);
    REQUIRE(lamps[0].dir_flags.w == 2.0f);
    REQUIRE(pool[0].bulk_index == 1);
    REQUIRE(pool[1].bulk_index == 2);
    REQUIRE(lamps[1].dir_flags.w == 0.0f && lamps[2].dir_flags.w == 1.0f);
}

static void test_first_fixture_spot_pool() {
    const glm::dvec3 center(0.0, 0.0, 0.5), up(0.0, 1.0, 0.0), white(0.4);
    const FixtureLightPoolView view{};
    const std::array<FixtureLightPoolSource, 6> sources{{
        {center, {}, white, false, false},
        {center, up, white, true, true},
        {center, up, {}, true, true},
        {center, up, white, true, true},
        {center, {}, white, false, false},
        {center, up, white, true, true},
    }};
    FixtureLightPool pool;
    pool.refresh(sources, {}, view, 0.0, 22.0, 1, 1, 1);
    REQUIRE(pool.ranked().size() == 4);
    REQUIRE(pool.ranked()[0] == 0 && pool.ranked()[1] == 1 &&
            pool.ranked()[2] == 3 && pool.ranked()[3] == 4);
    REQUIRE(pool.first_directional(sources) == 1);

    const std::array<size_t, 2> ids{2, 3}; // Keep the dark physical lamp in Spot0.
    const std::array<FixtureLightPoolWaterRow, 1> water{{{center, ids}}};
    pool.refresh(sources, water, view, 0.05, 22.0, 1, 1, 1);
    REQUIRE(pool.ranked().size() == 4);
    pool.refresh(sources, water, view, 0.08, 22.0, 1, 2, 1);
    REQUIRE(pool.ranked().size() == 2 && pool.ranked()[0] == 2 && pool.ranked()[1] == 3);
    REQUIRE(pool.first_directional(sources) == 2);
    pool.refresh(sources, {}, view, 0.24, 22.0, 1, 2, 1);
    REQUIRE(pool.ranked().size() == 4 && pool.first_directional(sources) == 1);

    const std::array<FixtureLightPoolSource, 1> point{{sources[0]}};
    pool.refresh(point, {}, view, 0.25, 22.0, 2, 2, 1);
    REQUIRE(pool.ranked().size() == 1 && pool.first_directional(point) == kNoFixtureLight);
    pool.refresh({}, {}, view, 0.26, 22.0, 3, 2, 1);
    REQUIRE(pool.ranked().empty());

    const FixtureLightPoolSource fan_lamp{
        {1.2140661786286913, 1.46203192203776, 56.51409911922187},
        {-0.004529261270752925, 0.999977045758776, 0.0050392209608531545},
        {0.9231064975009612, 0.271280276816609, 0.09042675893886967}, true, true,
    };
    const auto spot_vp = fixture_shadow_view_projection(fan_lamp, std::acos(-1.0) / 3.0, 22.0);
    const auto near_clip = spot_vp * glm::dvec4(fan_lamp.position + fan_lamp.direction * 0.2, 1.0);
    const auto far_clip = spot_vp * glm::dvec4(fan_lamp.position + fan_lamp.direction * 22.0, 1.0);
    REQUIRE_NEAR(near_clip.x / near_clip.w, 0.0, 1e-12);
    REQUIRE_NEAR(near_clip.y / near_clip.w, 0.0, 1e-12);
    REQUIRE_NEAR(near_clip.z / near_clip.w, 0.0, 1e-12);
    REQUIRE_NEAR(far_clip.z / far_clip.w, 1.0, 1e-12);
}

static void test_look_parity() {
    EnvironmentState env;
    env.solar_hour = 12.0f;
    env.sunlight_scale = 1.0f;
    auto noon = sample_workspace_look(env, 0.0f, 0.0);
    REQUIRE_NEAR(noon.sun.y, 1.0f, 1e-4f);
    REQUIRE_NEAR(noon.sky_upper.r, 0.040f, 1e-4f);
    REQUIRE_NEAR(noon.sky_upper.g, 0.185f, 1e-4f);
    REQUIRE_NEAR(noon.sky_upper.b, 0.700f, 1e-4f);
    REQUIRE_NEAR(noon.key_radiance.r, 3.00f, 1e-3f);
    REQUIRE_NEAR(noon.key_radiance.g, 2.88f, 1e-3f);
    REQUIRE_NEAR(noon.key_radiance.b, 2.58f, 1e-3f);
    REQUIRE(noon.sun_key);
    REQUIRE_NEAR(noon.night, 0.0f, 1e-4f);

    auto overcast = sample_workspace_look(env, 1.0f, 0.0);
    REQUIRE_NEAR(overcast.key_radiance.r, noon.key_radiance.r * 0.16f, 1e-3f);
    REQUIRE_NEAR(overcast.ambient.r, noon.ambient.r * 0.75f, 1e-3f);

    env.solar_hour = 0.0f;
    auto midnight = sample_workspace_look(env, 0.0f, 0.0);
    REQUIRE_NEAR(midnight.sun.y, -1.0f, 1e-4f);
    REQUIRE_NEAR(midnight.sky_lower.b, 0.042f, 1e-4f);
    REQUIRE_NEAR(midnight.night, 1.0f, 1e-4f);
    REQUIRE(!midnight.sun_key);

    /* Weather keyframe interpolation */
    std::vector<WeatherKey> keys{
        {10.0, {{0, 0, 0}, 0.0f, 0.0f, 0.0f, 0.0f, 0.0f}},
        {20.0, {{4, 0, 2}, 10.0f, 1.0f, 0.02f, 1.0f, 2.0f}},
    };
    WeatherPoint c{};
    auto w0 = sample_weather(keys, c, 0.0);
    auto wmid = sample_weather(keys, c, 15.0);
    auto w1 = sample_weather(keys, c, 99.0);
    REQUIRE_NEAR(w0.rain_mm_h, 0.0f, 1e-4f);
    REQUIRE_NEAR(wmid.rain_mm_h, 5.0f, 1e-4f);
    REQUIRE_NEAR(wmid.wind_m_s.x, 2.0f, 1e-4f);
    REQUIRE_NEAR(w1.cloud_cover, 1.0f, 1e-4f);
}

static void test_environment_art_controls() {
    EnvironmentState wind_env;
    const auto breeze = sample_environment_wind(wind_env, 6.0, true);
    REQUIRE(glm::length(breeze) > 0.9);
    REQUIRE(breeze == sample_environment_wind(wind_env, 6.0));
    wind_env.wind_xz = glm::vec2(3.0f, 4.0f);
    REQUIRE(sample_environment_wind(wind_env, 6.0, true) == glm::dvec2(0.0));
    wind_env.wind_enabled = true;
    REQUIRE(sample_environment_wind(wind_env, 6.0, true) == glm::dvec2(3.0, 4.0));

    EnvironmentState env;
    env.apply_json({{"art", {{"sky", true}, {"weather", false},
        {"cloud_coverage_bias", 0.22f}, {"cloud_altitude_km", 2.25f}}},
        {"lighting_policy", {{"enabled", false}, {"night_lamp_only", true}}}});
    const auto biased = sample_workspace_look(env, 0.35f, 0.0);
    REQUIRE_NEAR(biased.cloud, 0.57f, 1e-5f);
    REQUIRE_NEAR(sample_visible_cloud_coverage(env, biased), biased.cloud, 1e-5f);
    auto fully_night = biased;
    fully_night.night = 0.8f;
    REQUIRE(sample_visible_cloud_coverage(env, fully_night) == 0.0f);
    REQUIRE(biased.key_radiance.r > 0.0f);
    REQUIRE(!env.show_weather_particles());
    REQUIRE_NEAR(env.to_json()["art"]["cloud_altitude_km"].get<float>(), 2.25f, 1e-5f);

    env.apply_json({{"art", {{"sky", false}}},
        {"lighting_policy", {{"enabled", true}, {"night_lamp_only", true}}}});
    const auto lamp_only = sample_workspace_look(env, 0.35f, 0.0);
    REQUIRE_NEAR(lamp_only.cloud, 0.35f, 1e-5f);
    REQUIRE(sample_visible_cloud_coverage(env, lamp_only) == 0.0f);
    REQUIRE(lamp_only.key_radiance == glm::vec3(0.0f));
    REQUIRE(lamp_only.ambient == glm::vec3(0.0f));
    REQUIRE(lamp_only.water_body == glm::vec3(0.0f));
    REQUIRE(lamp_only.water_emit_scale == 0.0f);
}

static void test_imported_gltf_default_scene() {
    const auto serial = std::chrono::steady_clock::now().time_since_epoch().count();
    const std::filesystem::path path = std::filesystem::temp_directory_path() /
        ("qascade-gltf-default-scene-" + std::to_string(serial) + ".gltf");
    {
        std::ofstream file(path, std::ios::binary);
        file << R"({
          "asset":{"version":"2.0"},
          "scene":1,
          "scenes":[{"nodes":[0]},{"nodes":[1]}],
          "nodes":[{"mesh":0,"translation":[40,0,0]},{"children":[2]},{"mesh":0}],
          "meshes":[{"primitives":[{"attributes":{"POSITION":0}}]}],
          "accessors":[{"bufferView":0,"componentType":5126,"count":3,"type":"VEC3",
                        "min":[0,0,0],"max":[1,1,0]}],
          "bufferViews":[{"buffer":0,"byteLength":36}],
          "buffers":[{"byteLength":36,"uri":"data:application/octet-stream;base64,AAAAAAAAAAAAAAAAAACAPwAAAAAAAAAAAAAAAAAAgD8AAAAA"}]
        })";
        REQUIRE(file.good());
    }
    const auto path_utf8 = path.u8string();
    const std::string url(path_utf8.begin(), path_utf8.end());
    SceneAssetManager assets;
    assets.sync_rows(nlohmann::json::array({{{"id", "active"}, {"format", "gltf"}, {"url", url}}}));
    const nlohmann::json deferred_rows = nlohmann::json::array({
        {{"id", "deferred-first"}, {"format", "gltf"}, {"url", url}},
        {{"id", "deferred-second"}, {"format", "gltf"}, {"url", url}},
    });
    SceneAssetManager deferred;
    deferred.sync_rows(deferred_rows, true);
    REQUIRE(deferred.inspect()["loading"] == 2);
    deferred.set_asset_pose("deferred-first", glm::vec3(4.0f, 2.0f, 0.0f), glm::vec3(0.0f));
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(3);
    while (!deferred.poll_pending() && std::chrono::steady_clock::now() < deadline) {
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    const auto* first = deferred.find("deferred-first");
    const auto* second = deferred.find("deferred-second");
    REQUIRE(deferred.inspect()["loading"] == 0);
    REQUIRE(first && second && first->loaded && second->loaded && first->geometry == second->geometry);
    REQUIRE(first->geometry->total_triangles == 1);
    REQUIRE_NEAR(first->world_bounds.max_pt.x, 5.0f, 1e-5f);
    REQUIRE_NEAR(second->world_bounds.max_pt.x, 1.0f, 1e-5f);
    std::error_code remove_error;
    std::filesystem::remove(path, remove_error);
    const ImportedSceneAsset* model = assets.find("active");
    REQUIRE(model && model->loaded && model->geometry);
    REQUIRE(model->geometry->total_triangles == 1);
    REQUIRE_NEAR(model->local_bounds.max_pt.x, 1.0f, 1e-5f);
    const PbrVertex& vertex = model->geometry->submeshes.front().vertices.front();
    REQUIRE_NEAR(vertex.color[0], 1.0f, 1e-5f);
    REQUIRE_NEAR(vertex.roughness, 1.0f, 1e-5f);
    REQUIRE_NEAR(vertex.metallic, 1.0f, 1e-5f);
    REQUIRE_NEAR(vertex.normal[2], 1.0f, 1e-5f);
}

static void test_imported_scene_lod_keeps_surface() {
    ImportedSceneSubMesh mesh;
    constexpr uint32_t grid = 65;
    for (uint32_t z = 0; z < grid; ++z) {
        for (uint32_t x = 0; x < grid; ++x) {
            PbrVertex vertex{};
            vertex.pos[0] = vertex.uv[0] = static_cast<float>(x) / (grid - 1);
            vertex.pos[2] = vertex.uv[1] = static_cast<float>(z) / (grid - 1);
            vertex.normal[1] = 1.0f;
            mesh.vertices.push_back(vertex);
            if (x + 1 < grid && z + 1 < grid) {
                const uint32_t a = z * grid + x;
                mesh.indices.insert(mesh.indices.end(), {a, a + 1, a + grid, a + 1, a + grid + 1, a + grid});
            }
        }
    }
    const auto original = mesh.indices;
    const auto* const vertices = mesh.vertices.data();
    build_scene_asset_lod(mesh);
    REQUIRE(!mesh.lod_levels.empty());
    REQUIRE(mesh.lod_bounds.valid() && mesh.lod_bounds.max_pt == glm::vec3(1.0f, 0.0f, 1.0f));
    REQUIRE(mesh.indices == original && mesh.vertices.data() == vertices);

    auto boundary_and_area = [&](const std::vector<uint32_t>& indices) {
        std::unordered_map<uint64_t, int> edges;
        double area = 0.0;
        for (size_t i = 0; i < indices.size(); i += 3) {
            const uint32_t triangle[] = {indices[i], indices[i + 1], indices[i + 2]};
            REQUIRE(*std::max_element(triangle, triangle + 3) < mesh.vertices.size());
            for (size_t j = 0; j < 3; ++j) {
                const auto a = triangle[j], b = triangle[(j + 1) % 3];
                ++edges[(uint64_t{std::min(a, b)} << 32) | std::max(a, b)];
            }
            const glm::vec3 a = glm::make_vec3(vertices[triangle[0]].pos);
            const glm::vec3 b = glm::make_vec3(vertices[triangle[1]].pos);
            const glm::vec3 c = glm::make_vec3(vertices[triangle[2]].pos);
            const auto twice_area = -glm::cross(b - a, c - a).y;
            REQUIRE(twice_area > 0.0f);
            area += twice_area * 0.5;
        }
        std::erase_if(edges, [](const auto& pair) { return pair.second == 2; });
        REQUIRE_NEAR(area, 1.0, 1e-6);
        return edges;
    };
    const auto boundary = boundary_and_area(original);
    for (const auto& level : mesh.lod_levels) {
        REQUIRE(level.indices.size() < original.size());
        REQUIRE(level.error >= 0.0 && level.error <= 0.01);
        REQUIRE(boundary_and_area(level.indices) == boundary);
    }
}

static void test_imported_gltf_primitive_materials() {
    const auto serial = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto path = std::filesystem::temp_directory_path() /
        ("qascade-gltf-primitive-materials-" + std::to_string(serial) + ".gltf");
    {
        std::ofstream file(path, std::ios::binary);
        file << R"({
          "asset":{"version":"2.0"},
          "extensionsUsed":["KHR_texture_transform","KHR_materials_emissive_strength"],
          "scene":0,"scenes":[{"nodes":[0]}],"nodes":[{"mesh":0}],
          "meshes":[{"primitives":[
            {"attributes":{"POSITION":0,"TEXCOORD_0":1,"TEXCOORD_1":2},"indices":3,"material":0},
            {"attributes":{"POSITION":0,"TEXCOORD_0":1,"TEXCOORD_1":2,"NORMAL":4},"indices":3,"material":1},
            {"attributes":{"POSITION":0,"TEXCOORD_0":1,"TEXCOORD_1":2,"NORMAL":4},"indices":3,"material":2},
            {"attributes":{"POSITION":0,"TEXCOORD_0":1,"TEXCOORD_1":2,"NORMAL":4},"indices":3,"material":3}
          ]}],
          "materials":[
            {"pbrMetallicRoughness":{"baseColorTexture":{"index":0,"texCoord":0,"extensions":{
              "KHR_texture_transform":{"texCoord":1,"offset":[0.1,0.8],"rotation":1.5707963267948966,"scale":[0.5,2]}
            }}}},
            {"pbrMetallicRoughness":{"baseColorTexture":{"index":0,"texCoord":1}}},
            {"pbrMetallicRoughness":{"baseColorTexture":{"index":0,"texCoord":1}},
              "emissiveFactor":[0.25,0.125,0.5],
              "extensions":{"KHR_materials_emissive_strength":{"emissiveStrength":3}}},
            {"pbrMetallicRoughness":{"baseColorTexture":{"index":0,"texCoord":1}},
              "emissiveFactor":[0.25,0.125,0.5],"emissiveTexture":{"index":0,"texCoord":1}}
          ],
          "textures":[{"source":0}],
          "images":[{"uri":"data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAYAAABytg0kAAAAFElEQVR4nGP4z8DwHwRZGME0AwMAPv8GAPpcE7AAAAAASUVORK5CYII="}],
          "accessors":[
            {"bufferView":0,"componentType":5126,"count":4,"type":"VEC3","min":[0,0,0],"max":[1,1,1]},
            {"bufferView":1,"componentType":5126,"count":4,"type":"VEC2"},
            {"bufferView":2,"componentType":5126,"count":4,"type":"VEC2"},
            {"bufferView":3,"componentType":5123,"count":6,"type":"SCALAR"},
            {"bufferView":4,"componentType":5126,"count":4,"type":"VEC3"}
          ],
          "bufferViews":[
            {"buffer":0,"byteLength":48},{"buffer":0,"byteOffset":48,"byteLength":32},
            {"buffer":0,"byteOffset":80,"byteLength":32},{"buffer":0,"byteOffset":112,"byteLength":12},
            {"buffer":0,"byteOffset":124,"byteLength":48}
          ],
          "buffers":[{"byteLength":172,"uri":"data:application/octet-stream;base64,AAAAAAAAAAAAAAAAAACAPwAAAAAAAAAAAAAAAAAAgD8AAAAAAAAAAAAAAAAAAIA/ZmZmP83MzD1mZmY/zczMPWZmZj/NzMw9ZmZmP83MzD3NzEw+mpkZP83MzD6amRk/zcxMPs3MTD+amRk/mpkZPwAAAQACAAAAAwABAAAAAAAAAIC/AAAAAAAAAAAAAIC/AAAAAAAAAAAAAIC/AAAAAAAAAAAAAIC/AAAAAA=="}]
        })";
        REQUIRE(file.good());
    }
    const auto path_utf8 = path.u8string();
    const std::string url(path_utf8.begin(), path_utf8.end());
    SceneAssetManager assets;
    assets.sync_rows(nlohmann::json::array({{{"id", "materials"}, {"format", "gltf"}, {"url", url}}}));
    std::error_code remove_error;
    std::filesystem::remove(path, remove_error);
    const auto* model = assets.find("materials");
    REQUIRE(model && model->loaded && model->geometry);
    const auto& geometry = *model->geometry;
    REQUIRE(geometry.total_triangles == 8);
    REQUIRE(geometry.textures.size() == 1);
    REQUIRE(geometry.submeshes.size() == 2);
    const auto& mesh = geometry.submeshes.front();
    REQUIRE(mesh.texture_index == 0);
    REQUIRE(mesh.emissive_radiance == glm::vec3(0.0f));
    REQUIRE(mesh.vertices.size() == 14);
    REQUIRE(mesh.indices == std::vector<uint32_t>({0, 1, 2, 3, 4, 5, 6, 7, 8, 6, 9, 7, 10, 11, 12, 10, 13, 11}));
    REQUIRE_NEAR(mesh.vertices[0].uv[0], 0.4f, 1e-5f);
    REQUIRE_NEAR(mesh.vertices[0].uv[1], 0.4f, 1e-5f);
    REQUIRE_NEAR(mesh.vertices[1].uv[0], 0.4f, 1e-5f);
    REQUIRE_NEAR(mesh.vertices[1].uv[1], 0.0f, 1e-5f);
    for (size_t i = 0; i < 3; ++i) {
        REQUIRE_NEAR(mesh.vertices[i].normal[2], 1.0f, 1e-5f);
        REQUIRE_NEAR(mesh.vertices[3 + i].normal[1], 1.0f, 1e-5f);
    }
    REQUIRE_NEAR(mesh.vertices[6].uv[0], 0.2f, 1e-5f);
    REQUIRE_NEAR(mesh.vertices[6].uv[1], 0.6f, 1e-5f);
    REQUIRE_NEAR(mesh.vertices[6].normal[1], -1.0f, 1e-5f);
    const auto& emitter = geometry.submeshes[1];
    REQUIRE(emitter.texture_index == 0);
    REQUIRE(emitter.indices.size() == 6);
    REQUIRE(emitter.emissive_radiance == glm::vec3(0.75f, 0.375f, 1.5f));
}

static void test_imported_gltf_mirrored_winding_and_material_modes() {
    const auto serial = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto path = std::filesystem::temp_directory_path() /
        ("qascade-gltf-mirrored-" + std::to_string(serial) + ".gltf");
    {
        std::ofstream file(path, std::ios::binary);
        /* Two triangles:
           node 0 (+scale, doubleSided=false, alphaMode=MASK alphaCutoff=0.4)
           node 1 (scale=[-1,1,1] mirrored, NORMAL present, doubleSided=true, alphaMode=BLEND, baseColorFactor=[1,1,1,0.5]) */
        file << R"({
          "asset":{"version":"2.0"},
          "scene":0,"scenes":[{"nodes":[0,1]}],
          "nodes":[
            {"mesh":0},
            {"mesh":1,"scale":[-1,1,1]}
          ],
          "meshes":[
            {"primitives":[{"attributes":{"POSITION":0,"NORMAL":1},"indices":2,"material":0}]},
            {"primitives":[{"attributes":{"POSITION":0,"NORMAL":1},"indices":2,"material":1}]}
          ],
          "materials":[
            {"doubleSided":false,"alphaMode":"MASK","alphaCutoff":0.4,"pbrMetallicRoughness":{"baseColorFactor":[1,1,1,0.8]}},
            {"doubleSided":true,"alphaMode":"BLEND","pbrMetallicRoughness":{"baseColorFactor":[1,1,1,0.5]}}
          ],
          "accessors":[
            {"bufferView":0,"componentType":5126,"count":3,"type":"VEC3","min":[0,0,0],"max":[1,1,0]},
            {"bufferView":1,"componentType":5126,"count":3,"type":"VEC3"},
            {"bufferView":2,"componentType":5123,"count":3,"type":"SCALAR"}
          ],
          "bufferViews":[
            {"buffer":0,"byteLength":36},
            {"buffer":0,"byteOffset":36,"byteLength":36},
            {"buffer":0,"byteOffset":72,"byteLength":6}
          ],
          "buffers":[{"byteLength":78,"uri":"data:application/octet-stream;base64,AAAAAAAAAAAAAAAAAACAPwAAAAAAAAAAAAAAAAAAgD8AAAAAAAAAAAAAAAAAAIA/AAAAAAAAAAAAAIA/AAAAAAAAAAAAAIA/AAABAAIA"}]
        })";
        REQUIRE(file.good());
    }
    const auto path_utf8 = path.u8string();
    const std::string url(path_utf8.begin(), path_utf8.end());
    SceneAssetManager assets;
    assets.sync_rows(nlohmann::json::array({{{"id", "mirrored"}, {"format", "gltf"}, {"url", url}}}));
    std::error_code remove_error;
    std::filesystem::remove(path, remove_error);
    const auto* model = assets.find("mirrored");
    REQUIRE(model && model->loaded && model->geometry);
    const auto& geometry = *model->geometry;
    REQUIRE(geometry.submeshes.size() == 2);
    const auto& front = geometry.submeshes[0];
    REQUIRE(!front.double_sided);
    REQUIRE(front.alpha_mode == SceneAlphaMode::Mask);
    REQUIRE_NEAR(front.alpha_cutoff, 0.4f, 1e-5f);
    REQUIRE_NEAR(front.base_alpha, 0.8f, 1e-5f);
    REQUIRE(front.indices == std::vector<uint32_t>({0, 1, 2}));
    const auto& back = geometry.submeshes[1];
    REQUIRE(back.double_sided);
    REQUIRE(back.alpha_mode == SceneAlphaMode::Blend);
    REQUIRE_NEAR(back.base_alpha, 0.5f, 1e-5f);
    REQUIRE(back.indices == std::vector<uint32_t>({0, 2, 1}));
}

static void test_authored_lamp_pose_and_head_color(bool string_nodes) {
    const auto serial = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto path = std::filesystem::temp_directory_path() / ("qascade-lamp-pose-" + std::to_string(serial));
    REQUIRE(std::filesystem::create_directory(path));
    {
        using Json = nlohmann::json;
        const Json root_id = string_nodes ? Json("root") : Json(0);
        const Json motor_id = string_nodes ? Json("db8c1e16-c040-4060-89cd-8ac1926072f0") : Json(1);
        std::ofstream model(path / "model.json", std::ios::binary);
        model << Json{
            {"nodes", {{{"node_id", root_id}}, {{"node_id", motor_id}, {"parent_id", root_id},
                {"kind", "revolute"}, {"axis_bind", {1, 0, 0}}, {"control_semantic", "tilt"}}}},
            {"lamps", {{{"lamp_id", "authored"}, {"mount_node_id", motor_id}, {"lens_center_bind", {0, 2, 0}},
                {"front_normal_bind", {0, 1, 0}}, {"source_radius_reference", 0.2}}}},
            {"outlets", {{{"node_id", motor_id}, {"position_bind", {0, 2, 0}},
                {"direction_bind", {0, 1, 0}}}}}
        };
        std::ofstream parts(path / "far.parts.json", std::ios::binary);
        parts << Json{{"part_ranges", {
            {{"first_vertex", 0}, {"vertex_count", 3}, {"node_id", motor_id}, {"part_id", "lens"}},
            {{"first_vertex", 3}, {"vertex_count", 3}, {"node_id", motor_id}, {"part_id", "mount"}}
        }}};
        std::ofstream vertices(path / "far.bin", std::ios::binary);
        const float triangles[72] = {
            0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1, 0,
            1, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1, 0,
            0, 0, 1, 0, 1, 0, 1, 1, 1, 0, 1, 0,
            0, 0, 0, 0, 1, 0, 1, 1, 1, 0.0f, 0.3f, 0,
            1, 0, 0, 0, 1, 0, 1, 1, 1, 0.6f, 0.9f, 0,
            0, 0, 1, 0, 1, 0, 1, 1, 1, 0.9f, 0.6f, 0
        };
        vertices.write(reinterpret_cast<const char*>(triangles), sizeof(triangles));
        REQUIRE(model.good() && parts.good() && vertices.good());
    }

    RigState rig;
    rig.fixtures.resize(2);
    rig.fixtures[0].anchor = glm::vec3(2, 3, 4);
    rig.fixtures[0].current_angles_rad["motor_x"] = kPi * 0.5f;
    rig.fixtures[1].has_light = true;
    rig.fixtures[1].rgb = glm::vec3(0.2f, 0.3f, 0.4f);
    rig.fixtures[1].light = 0.5f;
    const auto path_utf8 = path.u8string();
    const std::string url(path_utf8.begin(), path_utf8.end());
    const nlohmann::json descriptor = {{"url", url}, {"lod", "far"}, {"lamps", {"authored"}}, {"shadow", false},
        {"optical", {{"lens", "authored"}}}, {"lights", {{{"position_bind", {0, 0, 0}}}}}};
    const nlohmann::json model_section = {{"assets", {{"fixture", descriptor}}},
        {"instances", {{{"fixture", 0}, {"asset", "fixture"}, {"scale", 2.0f}, {"heads", {1}},
                        {"joints", {{{"semantic", "tilt"}, {"source", "motor_x"}, {"sign", 1.0f}}}}}}}};
    DeviceModelLibrary models;
    REQUIRE(models.load_from_rig_json(model_section, rig));
    std::error_code remove_error;
    for (const char* filename : {"model.json", "far.parts.json", "far.bin"}) {
        REQUIRE(std::filesystem::remove(path / filename, remove_error) && !remove_error);
    }
    REQUIRE(std::filesystem::remove(path, remove_error) && !remove_error);
    REQUIRE(models.instances().size() == 1);
    NozzleScreensaver screensaver;
    screensaver.reset(rig, models);
    models.update_poses(rig, screensaver, true);
    const auto& model = models.instances().front();
    REQUIRE(!model.asset->casts_shadow && !model.display_leds_only);
    REQUIRE(model.asset->nodes_topo.size() == 2);
    REQUIRE(model.asset->nodes_topo[1].parent_id == model.asset->nodes_topo[0].id);
    REQUIRE(model.asset->groups.size() == 2);
    for (const auto& group : model.asset->groups) {
        REQUIRE(group.node_id == model.asset->nodes_topo[1].id);
        const bool lens = group.lamp_index >= 0;
        for (const auto& vertex : group.vertices) {
            REQUIRE_NEAR(vertex.metallic, lens ? 0.0f : 0.5f, 1e-5f);
            REQUIRE_NEAR(vertex.roughness, lens ? 0.4f : 0.6f, 1e-5f);
            REQUIRE_NEAR(vertex.color[0], lens ? (5.0f / 255.0f / 12.92f) : 1.0f, 1e-5f);
        }
    }
    REQUIRE(model.world_lamps.size() == 1);
    const auto& lamp = model.world_lamps.front();
    REQUIRE(lamp.directional && lamp.lamp_index == 0);
    REQUIRE_NEAR(glm::length(lamp.position - glm::vec3(2, 3, 8)), 0.0f, 1e-5f);
    REQUIRE_NEAR(glm::length(lamp.direction - glm::vec3(0, 0, 1)), 0.0f, 1e-5f);
    REQUIRE_NEAR(lamp.radius, 0.4f, 1e-5f);
    REQUIRE_NEAR(glm::length(model.world_outlet_pos - lamp.position), 0.0f, 1e-5f);
    REQUIRE_NEAR(glm::length(model.world_outlet_dir - lamp.direction), 0.0f, 1e-5f);
    REQUIRE_NEAR(glm::length(model.lamp_color(rig, 0) - glm::vec3(0.1f, 0.15f, 0.2f)), 0.0f, 1e-5f);

    EnvironmentState env;
    FountainSimulation simulation;
    SceneAssetManager scene_assets;
    CameraState camera;
    simulation.configure(rig, models, 1.0f, env.water_y);
    simulation.step(0.0, 1.0f / 60, rig, models, scene_assets, screensaver, env,
                    sample_workspace_look(env, 0.0f, 0.0f), camera, false, nullptr, 1080.0f);
    REQUIRE(simulation.lamps().size() == 1);
    REQUIRE_NEAR(simulation.lamps().front().color_intensity.w, 800.0f, 1e-5f);
    const auto first_pose = model.curr_node_worlds;
    REQUIRE(model.prev_node_worlds == first_pose);
    rig.fixtures[0].current_angles_rad["motor_x"] = 0.0f;
    rig.fixtures[0].pose_dirty = true;
    models.update_poses(rig, screensaver, false);
    const auto moved_pose = model.curr_node_worlds;
    REQUIRE(moved_pose != first_pose && model.prev_node_worlds == first_pose);
    const auto moved_revision = models.pose_revision();
    models.update_poses(rig, screensaver, false);
    REQUIRE(model.curr_node_worlds == moved_pose && model.prev_node_worlds == moved_pose);
    models.update_poses(rig, screensaver, false);
    REQUIRE(models.pose_revision() == moved_revision && model.prev_node_worlds == moved_pose);
    rig.fixtures[0].pose_dirty = true;
    models.update_poses(rig, screensaver, true);
    REQUIRE(models.pose_revision() == moved_revision && !rig.fixtures[0].pose_dirty);
    REQUIRE(model.curr_node_worlds == moved_pose && model.prev_node_worlds == moved_pose);
    rig.fixtures[0].current_angles_rad["motor_x"] = kPi * 0.5f;
    models.update_poses(rig, screensaver, true);
    REQUIRE(models.pose_revision() > moved_revision);
    REQUIRE(model.curr_node_worlds == first_pose && model.prev_node_worlds == moved_pose);
    rig.fixtures[0].light_mode = "emissive_only";
    REQUIRE(models.load_from_rig_json(model_section, rig));
    REQUIRE(models.instances().front().display_leds_only);
}

static void test_dmx_decode_and_motors() {
    nlohmann::json rig_j = {
        {"universes", {1, 2}},
        {"fixtures", {
            {
                {"id", "pump1"},
                {"name", "MainPump"},
                {"universe", 1},
                {"anchor", {0.0, 0.0, 0.0}},
                {"rotation", {0.0, 0.0, 0.0}},
                {"channels", {{0, -1, "pump"}, {1, -1, "R"}, {2, -1, "G"}, {3, -1, "B"}, {4, -1, "dimmer"}}},
                {"water", {{"role", "jet"}, {"height", 6.0}, {"pump", "pump"}, {"valve", "valve"}}},
                {"joints", {{{"kind", "motor_x"}, {"role", "rotate"}, {"axis", {1, 0, 0}}, {"min", -45}, {"max", 45}, {"speed", 180}}}},
                {"light", true}
            },
            {
                {"id", "valve2"},
                {"name", "DownstreamJet"},
                {"universe", 1},
                {"water_input", "pump1"},
                {"anchor", {2.0, 0.0, 0.0}},
                {"rotation", {0.0, 0.0, 0.0}},
                {"channels", {{10, -1, "valve"}}},
                {"water", {{"role", "airburst"}, {"height", 8.0}, {"pump", "pump"}, {"valve", "valve"}, {"shot", 0.12}, {"refill", 0.30}}}
            }
        }}
    };

    RigState rig;
    REQUIRE(rig.load_from_json(rig_j, {1, 2}));
    REQUIRE(rig.fixtures.size() == 2);

    std::vector<uint8_t> dmx(1024, 0);
    dmx[0] = 255; /* pump = 1.0 */
    dmx[1] = 255; /* R = 1.0 */
    dmx[2] = 128; /* G ~ 0.5 */
    dmx[4] = 255; /* dimmer = 1.0 */
    dmx[10] = 128; /* valve ~ 0.502 */

    rig.decode_frame(dmx.data(), dmx.size(), 1.0f / 60.0f, true);
    REQUIRE_NEAR(rig.fixtures[0].water, 1.0f, 1e-3f);
    REQUIRE_NEAR(rig.fixtures[0].rgb.r, 1.0f, 1e-3f);
    REQUIRE_NEAR(rig.fixtures[0].rgb.g, 128.0f / 255.0f, 1e-3f);
    REQUIRE_NEAR(rig.fixtures[1].water, 128.0f / 255.0f, 1e-3f);

    /* Out-of-domain universe resets outputs cleanly */
    rig.set_domain({99});
    rig.decode_frame(dmx.data(), 512, 1.0f / 60.0f, true);
    REQUIRE_NEAR(rig.fixtures[0].water, 0.0f, 1e-4f);
    REQUIRE_NEAR(rig.fixtures[0].light, 0.0f, 1e-4f);

    /* Motor inertia & endless CW turn */
    TurnState cw{1, 1.0f, true};
    const float moved = motor_step(0.0f, 0.0f, 0.5f, 180.0f, &cw, false);
    REQUIRE_NEAR(moved, 90.0f * kDegToRad, 1e-4f);
    TurnState disabled{1, 1.0f, false};
    REQUIRE_NEAR(motor_step(0.25f, 1.0f, 0.5f, 180.0f, &disabled, false), 0.25f, 1e-6f);
    REQUIRE_NEAR(motor_step(0.25f, 1.0f, 0.5f, 180.0f, &disabled, true), 0.25f, 1e-6f);

    /* Bare pump (no water spec) + fixture fluid_controls + direct flame spec + tint + moveFixtures by index */
    nlohmann::json dep_rig_j = {
        {"universes", {1}},
        {"fixtures", {
            {
                {"id", "bare_pump"}, {"name", "BarePump"}, {"universe", 1}, {"anchor", {0, 0, 0}}, {"rotation", {0, 0, 0}},
                {"channels", {{0, -1, "pump"}, {1, -1, "pump_on"}}},
                {"fluid_controls", {{{"kind", "pump_enabled"}, {"channel", "pump_on"}, {"on", {{128, 255}}}, {"off", {{0, 127}}}}}}
            },
            {
                {"id", "down_jet"}, {"name", "DownJet"}, {"universe", 1}, {"water_input", "bare_pump"},
                {"anchor", {1, 0, 0}}, {"rotation", {0, 0, 0}},
                {"channels", {{2, -1, "valve"}, {3, -1, "gas"}, {4, -1, "ign"}}},
                {"water", {{"role", "jet"}, {"height", 5.0}, {"valve", "valve"}, {"nozzle_radius_m", 0.04}}},
                {"flame", {{"velocity", 3.0}, {"lifetime", 0.6}}},
                {"fluid_controls", {
                    {{"kind", "gas"}, {"channel", "gas"}, {"on", {{128, 255}}}, {"off", {{0, 127}}}},
                    {{"kind", "ignition"}, {"channel", "ign"}, {"on", {{128, 255}}}, {"off", {{0, 127}}}}
                }},
                {"tint", {0}}
            }
        }}
    };
    RigState dep_rig;
    REQUIRE(dep_rig.load_from_json(dep_rig_j, {1}));
    REQUIRE(dep_rig.fixtures[1].flame_spec.valid);
    REQUIRE(dep_rig.fixtures[1].tint_lamp_indices.size() == 1 && dep_rig.fixtures[1].tint_lamp_indices[0] == 0);
    REQUIRE_NEAR(dep_rig.fixtures[1].water_spec.nozzle_radius, 0.04f, 1e-5f);

    std::vector<uint8_t> dep_dmx(512, 0);
    dep_dmx[0] = 255; dep_dmx[1] = 200; dep_dmx[2] = 255; dep_dmx[3] = 200; dep_dmx[4] = 200;
    dep_rig.decode_frame(dep_dmx.data(), dep_dmx.size(), 1.0f / 60.0f, true);
    REQUIRE_NEAR(dep_rig.fixtures[1].water, 1.0f, 1e-3f);
    REQUIRE_NEAR(dep_rig.fixtures[1].flame, 1.0f, 1e-3f);

    dep_dmx[1] = 50; dep_dmx[4] = 50; /* pump_enabled OFF, ignition OFF */
    dep_rig.decode_frame(dep_dmx.data(), dep_dmx.size(), 1.0f / 60.0f, true);
    REQUIRE_NEAR(dep_rig.fixtures[1].water, 0.0f, 1e-3f);
    REQUIRE_NEAR(dep_rig.fixtures[1].flame, 0.0f, 1e-3f);

    /* move_fixtures by integer index + tint update */
    dep_rig.move_fixtures(nlohmann::json::array({
        {{"index", 1}, {"anchor", {4.5, 0.0, -2.0}}, {"rotation", {0.0, 45.0, 0.0}}, {"tint", {0, 1}}}
    }));
    REQUIRE_NEAR(dep_rig.fixtures[1].anchor.x, 4.5f, 1e-4f);
    REQUIRE(dep_rig.fixtures[1].tint_lamp_indices.size() == 2);
}

static void test_dmx_decode_universe_cache() {
    const nlohmann::json fixture_rows = {
        {{"id", "valve"}, {"universe", 2}, {"water_input", "pump"},
         {"channels", {{0, 1, "valve"}, {2, 3, "R"}}},
         {"water", {{"role", "jet"}, {"height", 4}, {"valve", "valve"}}}},
        {{"id", "pump"}, {"universe", 1}, {"channels", {{0, -1, "pump"}}}},
        {{"id", "lamp"}, {"universe", 1}, {"channels", {{2, -1, "dimmer"}}}},
    };
    const nlohmann::json rig_json = {{"universes", {1, 2}}, {"fixtures", fixture_rows}};
    RigState rig;
    REQUIRE(rig.load_from_json(rig_json, {1, 2}));

    std::array<uint8_t, 1024> dmx{};
    dmx[0] = 255;
    dmx[2] = 96;
    dmx[512] = 127;
    dmx[513] = 128;
    dmx[514] = 255;
    const auto decode = [&] { rig.decode_targets(dmx.data(), dmx.size()); };
    const std::vector<size_t> all{0, 1, 2};
    float valve = static_cast<float>(0x7F80) * (1.0f / 65535.0f);
    decode();
    REQUIRE(rig.changed_fixtures == all);
    REQUIRE(rig.decode_frames == 1 && rig.decoded_fixtures_total == 3 && rig.skipped_fixtures_total == 0);
    REQUIRE(rig.fixtures[0].water == valve);
    const float initial_light = rig.fixtures[0].light;

    decode();
    dmx[100] = 123;  // This universe changed outside any mapped fixture.
    decode();
    REQUIRE(rig.changed_fixtures.empty());
    REQUIRE(rig.decoded_fixtures_total == 3 && rig.skipped_fixtures_total == 6);

    dmx[0] = 128;
    decode();
    REQUIRE(rig.changed_fixtures == std::vector<size_t>{1});
    const float pump = 128.0f * (1.0f / 255.0f);
    REQUIRE(rig.fixtures[0].water == pump * valve);
    REQUIRE(rig.decoded_fixtures_total == 4 && rig.skipped_fixtures_total == 8);
    dmx[513] = 129;
    valve = static_cast<float>(0x7F81) * (1.0f / 65535.0f);
    decode();
    REQUIRE(rig.changed_fixtures == std::vector<size_t>{0});
    REQUIRE(rig.fixtures[0].water == pump * valve);

    rig.move_fixtures(nlohmann::json::array({{{"id", "valve"}, {"rotation", {0, 45, 0}}}}));
    decode();
    REQUIRE(rig.changed_fixtures == std::vector<size_t>{0});
    const auto frame_count = rig.decode_frames;
    rig.decode_targets(nullptr, dmx.size());
    REQUIRE(rig.changed_fixtures.empty() && rig.decode_frames == frame_count);

    const auto revision = rig.color_revision;
    rig.decode_targets(dmx.data(), dmx.size() - 1);
    REQUIRE(rig.changed_fixtures.empty());
    REQUIRE(rig.color_revision == revision + 1 && rig.fixtures[0].light == 0.0f && rig.fixtures[0].water == 0.0f);
    decode();
    REQUIRE(rig.changed_fixtures == std::vector<size_t>{0});
    REQUIRE(rig.fixtures[0].light == initial_light && rig.fixtures[0].water == pump * valve);

    rig.set_domain({2, 1});
    std::rotate(dmx.begin(), dmx.begin() + 512, dmx.end());
    decode();
    REQUIRE(rig.changed_fixtures == all);
    REQUIRE(rig.fixtures[0].light == initial_light && rig.fixtures[0].water == pump * valve);
    REQUIRE(rig.load_from_json(rig_json, {2, 1}));
    decode();
    REQUIRE(rig.changed_fixtures == all && rig.decoded_fixtures_total == 3 && rig.skipped_fixtures_total == 0);
}

static void test_render_clock_advances_rotation_and_lift_between_dmx_samples() {
    const nlohmann::json fixture = {
        {"id", "motion"}, {"universe", 1}, {"anchor", {1, 2, 3}},
        {"channels", {{0, -1, "motor_x"}, {1, -1, "motor_z"}, {2, -1, "motor_enable"}}},
        {"joints", {
            {{"kind", "motor_x"}, {"role", "rotate"}, {"axis", {1, 0, 0}}, {"min", 0}, {"max", 90}, {"speed", 1800}},
            {{"kind", "motor_z"}, {"role", "lift"}, {"axis", {0, 1, 0}}, {"min", 0}, {"max", 1}, {"speed", 100}}}},
        {"motor_controls", {{{"channel", "motor_enable"}, {"kinds", {"motor_x", "motor_z"}}, {"threshold", 0.5f}}}},
    };
    RigState rig;
    REQUIRE(rig.load_from_json({{"universes", {1}}, {"fixtures", {fixture}}}, {1}));
    auto& sample = rig.fixtures.front();
    std::vector<uint8_t> dmx(512);
    dmx[2] = 255;
    rig.decode_frame(dmx.data(), dmx.size(), 0.0f, true);
    dmx[0] = dmx[1] = 255;
    rig.decode_targets(dmx.data(), dmx.size());
    REQUIRE_NEAR(sample.current_angles_rad.at("motor_x"), 0.0f, 1e-6f);
    REQUIRE_NEAR(sample.current_angles_rad.at("motor_z"), 0.0f, 1e-6f);
    REQUIRE_NEAR(sample.lift, 1.0f, 1e-6f);
    const auto decode_count = rig.decode_frames;

    REQUIRE(rig.advance_motion(0.02f));
    REQUIRE(rig.advance_motion(0.04f));
    const float decay = 1.0f - std::exp(-0.06f / 0.09f);
    REQUIRE_NEAR(sample.current_angles_rad.at("motor_x"), 90.0f * kDegToRad * decay, 1e-5f);
    REQUIRE_NEAR(sample.current_angles_rad.at("motor_z"), decay, 1e-5f);
    REQUIRE(rig.decode_frames == decode_count);

    dmx[2] = 0;
    rig.decode_targets(dmx.data(), dmx.size());
    REQUIRE(!rig.advance_motion(0.10f));
    REQUIRE_NEAR(sample.current_angles_rad.at("motor_z"), decay, 1e-5f);

    const auto serial = std::chrono::steady_clock::now().time_since_epoch().count();
    const auto directory = std::filesystem::temp_directory_path() / ("qascade-lift-model-" + std::to_string(serial));
    REQUIRE(std::filesystem::create_directory(directory));
    std::ofstream(directory / "model.json") << R"({"nodes":[
        {"node_id":0,"kind":"fixed"},
        {"node_id":1,"kind":"prismatic","parent_id":0,"axis_bind":[0,1,0],"control_semantic":"lift"}],
        "outlets":[{"node_id":1,"position_bind":[0,0,0]}]})";
    std::ofstream(directory / "far.parts.json") << R"({"part_ranges":[{"node_id":1,"first_vertex":0,"vertex_count":3}]})";
    const float triangle[36] = {0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 0.5f, 0,
                                1, 0, 0, 0, 1, 0, 1, 1, 1, 0, 0.5f, 0,
                                0, 0, 1, 0, 1, 0, 1, 1, 1, 0, 0.5f, 0};
    std::ofstream(directory / "far.bin", std::ios::binary).write(reinterpret_cast<const char*>(triangle), sizeof(triangle));
    const auto encoded = directory.u8string();
    const std::string url(reinterpret_cast<const char*>(encoded.data()), encoded.size());
    DeviceModelLibrary models;
    REQUIRE(models.load_from_rig_json({
        {"assets", {{"lift", {{"url", url}, {"lod", "far"}}}}},
        {"instances", {{{"fixture", 0}, {"asset", "lift"},
                       {"joints", {{{"semantic", "lift"}, {"source", "motor_z"}}}}}}},
    }, rig));
    REQUIRE(models.instances().size() == 1);
    NozzleScreensaver screensaver;
    models.update_poses(rig, screensaver, true);
    const auto& model = models.instances().front();
    REQUIRE_NEAR(model.base_matrix[3].y, 2.0f, 1e-6f);
    REQUIRE_NEAR(model.world_outlet_pos.y, 2.0f + decay, 1e-5f);
    std::filesystem::remove(directory / "model.json");
    std::filesystem::remove(directory / "far.parts.json");
    std::filesystem::remove(directory / "far.bin");
    std::filesystem::remove(directory);
}

static void test_water_controls_commit_births_at_the_sample_time() {
    const auto payload = nlohmann::json::parse(R"({"universes":[1],"fixtures":[
        {"id":"vario", "universe":1, "channels":[[0,-1,"pump"],[1,-1,"zoom"]],
         "water":{"role":"vario", "height":8, "open_channel":"zoom", "open_factors":{"count":6}}},
        {"id":"airburst", "universe":1, "channels":[[2,-1,"pump"]],
         "water":{"role":"airburst", "height":8, "shot":0.12, "refill":0.3}},
        {"id":"slow_valve", "universe":1, "channels":[[3,-1,"pump"]],
         "water":{"role":"fan", "height":7, "ramp_up":0.1, "ramp_down":0.3}}]})");
    RigState rig;
    REQUIRE(rig.load_from_json(payload, {1}));
    DeviceModelLibrary models;
    SceneAssetManager scene;
    NozzleScreensaver screensaver;
    EnvironmentState env;
    env.water_y = 50.0f;
    CameraState camera;
    const SampledLook look = sample_workspace_look(env, 0.0f, 0.0f);
    FountainSimulation simulation;
    simulation.configure(rig, models, 0.08f, env.water_y);
    std::vector<uint8_t> dmx(512);
    dmx[0] = 192;
    dmx[2] = 128;
    dmx[3] = 255;
    rig.decode_targets(dmx.data(), dmx.size());
    simulation.step(1.0, 1.0f / 60.0f, rig, models, scene, screensaver, env, look, camera, false);
    const auto& jets = simulation.jets();
    const float first_vario_birth = jets[0].vel_speed_hist[1].w;
    REQUIRE(first_vario_birth > 0.05f);
    REQUIRE(jets[2].slot_hist[1] == glm::vec3(0.0f));
    const float committed_flow = 128.0f / 255.0f;
    REQUIRE_NEAR(jets[1].level, committed_flow, 1e-6f);

    dmx[0] = dmx[2] = dmx[3] = 0;
    dmx[1] = 230;
    rig.decode_targets(dmx.data(), dmx.size());
    simulation.step(1.01, 0.01f, rig, models, scene, screensaver, env, look, camera, false);
    REQUIRE_NEAR(jets[0].level, 0.0f, 1e-6f);
    REQUIRE_NEAR(jets[0].open, 230.0f / 255.0f, 1e-6f);
    REQUIRE_NEAR(jets[0].vel_speed_hist[1].w, first_vario_birth, 1e-6f);
    REQUIRE_NEAR(jets[0].vel_speed_hist[2].w, 0.0f, 1e-6f);
    REQUIRE_NEAR(jets[1].level, committed_flow, 1e-6f);
    REQUIRE(jets[2].level > 0.0f);

    /* A stall can cross a shot's end without losing births from inside the window. */
    simulation.step(1.3, 0.1f, rig, models, scene, screensaver, env, look, camera, false);
    REQUIRE_NEAR(jets[0].vel_speed_hist[1].w, first_vario_birth, 1e-6f);
    REQUIRE_NEAR(jets[1].level, 0.0f, 1e-6f);
    REQUIRE_NEAR(jets[1].vel_speed_hist[3].w,
                 std::sqrt(2.0f * FountainSimulation::kGravity * 8.0f * committed_flow), 1e-5f);
    REQUIRE_NEAR(jets[1].vel_speed_hist[5].w, 0.0f, 1e-6f);
    REQUIRE_NEAR(simulation.effective_water_y(), 50.0f, 1e-6f);
    REQUIRE(!simulation.water_billboards().empty());
    for (const auto& particle : simulation.water_billboards()) {
        REQUIRE(particle.head_size.y >= -0.02f && particle.head_size.y < simulation.effective_water_y());
    }

    simulation.configure(rig, models, 0.08f, env.water_y);
    dmx[0] = 192;
    dmx[1] = 255;
    rig.decode_targets(dmx.data(), dmx.size());
    for (int frame = 0; frame < 36; ++frame) {
        simulation.step(2.0 + frame / 60.0, 1.0f / 60.0f, rig, models, scene, screensaver, env, look, camera, false);
    }
    dmx[0] = dmx[1] = 0;
    rig.decode_targets(dmx.data(), dmx.size());
    simulation.step(2.65, 0.067f, rig, models, scene, screensaver, env, look, camera, false);
    REQUIRE_NEAR(jets[0].level, 0.0f, 1e-6f);
    REQUIRE_NEAR(jets[0].open, 0.0f, 1e-6f);
    REQUIRE(std::any_of(simulation.water_billboards().begin(), simulation.water_billboards().end(), [](const auto& p) {
        return p.color_style.w == 3.0f && std::hypot(p.head_size.x, p.head_size.z) > 0.1f;
    }));
}

static void test_gpu_water_population_and_phase_ranges() {
    using Kind = WaterParticleKind;
    const double period = 2.0 * std::sqrt(30.0 / 9.81) + 0.6;
    const auto count = [&](Kind kind, double height, double rate, double shot) {
        return water_particle_count({kind, height, rate, 0.4, shot}, 562, 1.0, period, -5.013111);
    };
    const uint32_t slots = 102 * count(Kind::numeric, 15, 220, 0.12) +
                           54 * count(Kind::slot, 7, 210, 0.12) +
                           162 * count(Kind::vario, 8, 180, 0.12) +
                           230 * count(Kind::airburst, 8, 220, 1.5) +
                           12 * count(Kind::plain, 3, 90, 0.12) +
                           2 * count(Kind::plain, 3, 160, 0.12);
    REQUIRE(slots == 11919190);
    REQUIRE(water_particle_count({Kind::curtain, 9, 160, 0.4, 0.12}, 1000, 1.0, period, 0) == 24);

    WaterParticleFrame frame;
    frame.records.resize(4);
    frame.draws = {{43, 112, 11}, {75, 0, 319}, {75, 407, 104}, {918, 79, 640}};
    frame.pack_draws();
    uint32_t id = 0;
    for (const auto& expected : frame.draws) {
        for (uint32_t local = 0; local < expected.count; ++local, ++id) {
            const uint32_t tile = id / 128;
            auto range = std::bit_cast<uint32_t>(frame.records[frame.tile_offset + tile / 4][tile % 4]);
            glm::vec4 record = frame.records[frame.range_offset + range];
            while (id >= std::bit_cast<uint32_t>(record.w)) record = frame.records[frame.range_offset + ++range];
            REQUIRE(std::bit_cast<uint32_t>(record.x) == expected.emitter);
            REQUIRE(std::bit_cast<uint32_t>(record.y) + id - std::bit_cast<uint32_t>(record.z) == expected.first + local);
        }
    }
    REQUIRE(id == frame.submitted);

    std::vector<glm::vec4> births(125, glm::vec4(0.0f));
    REQUIRE(water_particle_phase_ranges(5760, births, 1, 0.0f, static_cast<float>(period), 2.0f)[0].count == 0);
    births[124].w = 11.0f;
    births[8].w = 6.0f;
    births[19].w = 7.0f;
    constexpr uint32_t head = 32;
    constexpr uint32_t population = 31469;
    constexpr float lag = 0.71f;
    for (const float time : {0.25f, 12.327f, 1372.125f, 36001.5f}) {
        const float span = static_cast<float>(period);
        const auto ranges = water_particle_phase_ranges(population, births, head, lag, span, time);
        REQUIRE(ranges[0].count > 0 && ranges[0].count < population);
        for (uint32_t i = 0; i < population; ++i) {
            for (const float jitter : {0.0f, 0.499f}) {
                const float elapsed = time / span + (static_cast<float>(i) + jitter) / population;
                const float age = (elapsed - std::floor(elapsed)) * span;
                const auto coordinate = static_cast<int>(std::floor(std::min(static_cast<float>(head), head - age * 30.0f + lag)));
                const size_t row = (coordinate + 125 * 8) % 125;
                if (births[row].w < 0.05f) continue;
                REQUIRE(std::any_of(ranges.begin(), ranges.end(), [&](const auto& r) {
                    return i >= r.first && i - r.first < r.count;
                }));
            }
        }
    }
}

static void test_navigation_and_cad() {
    CameraNavigator nav;
    nav.state.target = glm::vec3(0.0f);
    nav.state.distance = 20.0f;
    nav.state.yaw_radians = 0.0f;
    nav.state.pitch_radians = 0.2f;

    /* Orbit about pivot preserves pivot screen depth/distance */
    const glm::vec3 pivot(3.0f, 0.0f, 2.0f);
    const float d_before = glm::length(nav.state.eye() - pivot);
    CameraNavigator::orbit_about(nav.state, pivot, 0.4f, 0.1f);
    const float d_after = glm::length(nav.state.eye() - pivot);
    REQUIRE_NEAR(d_before, d_after, 1e-3f);

    /* Pitch clamp */
    CameraNavigator::orbit_about(nav.state, std::nullopt, 0.0f, 10.0f);
    REQUIRE_NEAR(nav.state.pitch_radians, kPitchLimit, 1e-5f);

    /* Dolly min distance clamp */
    CameraNavigator::dolly_about(nav.state, nav.state.target, 1e-6f);
    REQUIRE(nav.state.distance >= kMinDistance - 1e-5f);

    /* CAD snapping & projection poses */
    REQUIRE_NEAR(CadBlueprintController::snap_value(1.37f, 0.25f, true), 1.25f, 1e-5f);
    REQUIRE_NEAR(CadBlueprintController::snap_angle_deg(23.0f, 15.0f, true), 30.0f, 1e-5f);
    auto top_pose = CadBlueprintController::projection_pose("top", {1, 2, 3}, 18.0f);
    REQUIRE_NEAR(top_pose.pitch, kPitchLimit, 1e-5f);
    auto left_pose = CadBlueprintController::projection_pose("left", {0, 0, 0}, 10.0f);
    REQUIRE_NEAR(left_pose.yaw, kPi * 0.5f, 1e-5f);
}

constexpr DxrCaps kMinInlineDxr{false, D3D12_RAYTRACING_TIER_1_1, D3D_SHADER_MODEL_6_5, S_OK, S_OK, S_OK};
static_assert(kMinInlineDxr.hardware_rayquery());
static_assert(!DxrCaps{}.hardware_rayquery());
static_assert([] { auto c = kMinInlineDxr; c.software = true; return !c.hardware_rayquery(); }());
static_assert([] { auto c = kMinInlineDxr; c.tier = D3D12_RAYTRACING_TIER_1_0; return !c.hardware_rayquery(); }());
static_assert([] { auto c = kMinInlineDxr; c.shader_model = D3D_SHADER_MODEL_6_4; return !c.hardware_rayquery(); }());
static_assert([] { auto c = kMinInlineDxr; c.options5_hr = E_FAIL; return !c.hardware_rayquery(); }());
static_assert([] { auto c = kMinInlineDxr; c.shader_model_hr = E_FAIL; return !c.hardware_rayquery(); }());
static_assert([] { auto c = kMinInlineDxr; c.device5_hr = E_NOINTERFACE; return !c.hardware_rayquery(); }());

static void test_intel_b390_profile_and_avx2() {
    auto b390 = classify_gpu_profile(
        "Intel(R) Arc(TM) B390 Graphics",
        0x8086u, 0xB080u,
        true, true, true, true, true, true, false,
        0, 16ull * 1024 * 1024 * 1024);
    REQUIRE(b390.is_intel);
    REQUIRE(b390.is_intel_arc);
    REQUIRE(b390.is_arc_xe3_b390);
    REQUIRE(b390.has_xmx_expected);
    REQUIRE(b390.prefer_zero_copy_l0_upload);
    REQUIRE(b390.prefer_xess_when_available);
    REQUIRE(b390.target_refresh_hz == 120u);

    auto discrete = classify_gpu_profile(
        "NVIDIA GeForce RTX 4070",
        0x10DEu, 0x2786u,
        false, false, true, true, true, true, false,
        12ull * 1024 * 1024 * 1024, 16ull * 1024 * 1024 * 1024);
    REQUIRE(!discrete.is_intel);
    REQUIRE(!discrete.prefer_zero_copy_l0_upload);

    /* AVX2 DMX conversion exact equivalence */
    std::vector<uint8_t> src(512);
    for (size_t i = 0; i < src.size(); ++i) src[i] = static_cast<uint8_t>(i & 255);
    std::vector<float> a(512), b(512);
    dmx_bytes_to_norm_float(src.data(), a.data(), src.size(), true);
    dmx_bytes_to_norm_float(src.data(), b.data(), src.size(), false);
    for (size_t i = 0; i < src.size(); ++i) REQUIRE_NEAR(a[i], b[i], 1e-6f);

    /* Base64 & SHA-256 */
    const std::string msg = "QascadeDX12IntelArcB390";
    const std::string b64 = base64_encode(reinterpret_cast<const uint8_t*>(msg.data()), msg.size());
    const auto dec = base64_decode(b64);
    REQUIRE(std::string(dec.begin(), dec.end()) == msg);
    const std::string h_empty = sha256_hex(nullptr, 0);
    REQUIRE(h_empty == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855");
}

static void test_screensaver_and_authored_model() {
    RigState rig;
    nlohmann::json rig_j = {
        {"universes", {1}},
        {"fixtures", {{
            {"id", "h1"}, {"name", "Head1"}, {"universe", 1}, {"anchor", {0, 0, 0}}, {"rotation", {0, 0, 0}},
            {"channels", {{0, -1, "pump"}, {1, -1, "motor_x"}}},
            {"water", {{"role", "jet"}, {"height", 5.0}, {"pump", "pump"}}},
            {"joints", {{{"kind", "motor_x"}, {"role", "rotate"}, {"axis", {1, 0, 0}}, {"min", -60}, {"max", 60}, {"speed", 180}}}}
        }}}
    };
    REQUIRE(rig.load_from_json(rig_j, {1}));
    rig.fixtures.resize(5, rig.fixtures.front());
    rig.fixtures[3].water_spec.role = "airburst";
    rig.fixtures[4].water_spec.role = "airburst";
    rig.fixtures[0].target_angles_rad["motor_x"] = 0.31f;
    rig.fixtures[0].target_angles_rad["motor_y"] = -0.68f;

    const auto head = std::make_shared<AuthoredModelAsset>();
    head->nodes_topo.push_back({.id = 1, .kind = "revolute", .axis = {1, 0, 0}, .semantic = "tilt"});
    head->nodes_topo.push_back({.id = 2, .kind = "revolute", .axis = {0, 1, 0}, .semantic = "pan"});
    head->outlet.valid = true;
    head->outlet.position_bind.y = 0.6f;
    const auto shooter = std::make_shared<AuthoredModelAsset>();
    shooter->airburst_cap.valid = true;
    DeviceModelLibrary models;
    models.instances().push_back({.fixture_index = 0, .asset = head,
        .joints = {{"tilt", "motor_x", 1.0f}, {"pan", "motor_y", -1.0f}}});
    models.instances().push_back({.fixture_index = 1, .asset = head});
    models.instances().push_back({.fixture_index = 3, .asset = shooter});
    models.instances().push_back({.fixture_index = 4, .asset = std::make_shared<AuthoredModelAsset>()});
    NozzleScreensaver ss;
    ss.reset(rig, models);
    REQUIRE(ss.is_parked());
    REQUIRE(ss.head_count() == 2 && ss.heads_home_count() == 0);
    REQUIRE(ss.shooter_count() == 2 && ss.cap_count() == 1 && ss.caps_seated_count() == 0);
    REQUIRE(!ss.water_allowed(0) && !ss.water_allowed(1) && ss.water_allowed(2));
    REQUIRE(!ss.water_allowed(3) && ss.water_allowed(4));
    REQUIRE_NEAR(ss.cap_open(3), 1.0f, 1e-6f);
    REQUIRE_NEAR(ss.water_level(-4.0f, models), 0.2f, 1e-6f);
    REQUIRE_NEAR(ss.water_level(5.0f, models), 0.45f, 1e-6f);
    REQUIRE_NEAR(ss.override_joint_rad(0, 1, 0.31f, 0.31f), 120.0f * kDegToRad, 1e-6f);
    REQUIRE_NEAR(ss.override_joint_rad(0, 2, 0.68f, 0.68f), 0.0f, 1e-6f);

    // Initial camera motion and first show output do not cancel the parked presentation.
    rig.fixtures[0].water = 0.76f;
    for (int step = 0; step < 180; ++step) {
        const double now = step / 60.0;
        ss.poke(now, "camera");
        ss.set_show_idle(false, now);
        ss.update(now, rig);
        REQUIRE(ss.is_parked() && ss.heads_home_count() == 0 && ss.caps_seated_count() == 0);
        REQUIRE_NEAR(rig.fixtures[0].water, 0.76f, 1e-6f);
    }
    for (int step = 180; step <= 521; ++step) {
        ss.update(step / 60.0, rig);
    }
    REQUIRE(!ss.is_parked());
    REQUIRE(ss.heads_home_count() == 2 && ss.caps_seated_count() == 1);
    REQUIRE(ss.water_allowed(0) && ss.water_allowed(1) && ss.water_allowed(3));
    REQUIRE_NEAR(ss.cap_open(3), 0.0f, 1e-6f);
    REQUIRE_NEAR(ss.override_joint_rad(0, 1, 0.31f, 0.31f), 0.31f, 1e-6f);
    ss.set_show_idle(true, 521 / 60.0);
    for (int step = 522; step < 1122; ++step) ss.update(step / 60.0, rig);
    REQUIRE(!ss.is_parked());
    for (int step = 1122; step < 1500; ++step) ss.update(step / 60.0, rig);
    REQUIRE(ss.is_parked() && ss.heads_home_count() == 0 && ss.caps_seated_count() == 0);
    REQUIRE_NEAR(ss.cap_open(3), 1.0f, 1e-6f);

    /* Verify deduplicated zlib-compressed (.bin.zlib + bin_ref) whole-rig model loading if present */
    const std::filesystem::path whole_dir =
        std::filesystem::current_path() / "resources" / "engine3d" / "whole-rig-models" /
        "duckbill3d_direct_mount_upright_lamps_v9c_fullrange_follow_candidate";
    if (std::filesystem::exists(whole_dir / "model.json")) {
        const auto u8_dir = whole_dir.u8string();
        std::string url_str(reinterpret_cast<const char*>(u8_dir.data()), u8_dir.size());
        nlohmann::json models_j = {
            {"assets", {
                {"duckbill3d_direct_mount_upright_lamps_v9c_fullrange_follow_candidate", {
                    {"kind", "whole"},
                    {"url", url_str},
                    {"lod", "far"},
                    {"lamps", {"lamp"}},
                    {"anchor", {0, 0, 0}}
                }}
            }},
            {"instances", {{{"fixture", 0}, {"asset", "duckbill3d_direct_mount_upright_lamps_v9c_fullrange_follow_candidate"}, {"scale", 1.0}}}}
        };
        DeviceModelLibrary lib;
        const auto u8_root = std::filesystem::current_path().u8string();
        std::string root_str(reinterpret_cast<const char*>(u8_root.data()), u8_root.size());
        REQUIRE(lib.load_from_rig_json(models_j, rig, root_str));
        REQUIRE(lib.assets().size() == 1);
        REQUIRE(lib.instances().size() == 1);
        REQUIRE(!lib.assets().begin()->second->groups.empty());
    }
}

static void test_screensaver_deadline_and_visual_motor_handoff() {
    RigState rig;
    auto& fixture = rig.fixtures.emplace_back();
    fixture.water_spec.valid = true;
    fixture.water_spec.role = "jet";
    fixture.water = 0.7f;
    fixture.joints.push_back({.kind = "motor_x", .role = "rotate", .axis = {1, 0, 0}});
    fixture.target_angles_rad["motor_x"] = 0.0f;
    fixture.current_angles_rad["motor_x"] = 0.0f;
    const auto head = std::make_shared<AuthoredModelAsset>();
    head->nodes_topo.push_back({.id = 1, .kind = "revolute", .axis = {1, 0, 0}, .semantic = "tilt"});
    DeviceModelLibrary models;
    models.instances().push_back({.fixture_index = 0, .asset = head, .joints = {{"tilt", "motor_x", 1.0f}}});

    NozzleScreensaver screensaver;
    screensaver.reset(rig, models);
    constexpr double wake = 10.0;
    constexpr float frame_step = 1.0f / 60.0f;
    screensaver.poke(wake);
    screensaver.update(wake, rig);
    const double start = screensaver.next_update_seconds();
    REQUIRE(start > wake && start <= wake + NozzleScreensaver::kWakeSpreadSeconds);
    REQUIRE(!screensaver.any_animating());
    screensaver.update(start - 0.001, rig);
    REQUIRE(!screensaver.any_animating() && !screensaver.water_allowed(0));
    screensaver.update(start, rig);
    REQUIRE(screensaver.any_animating() && !screensaver.water_allowed(0));
    // One missed render interval cannot slow the authored visual clock.
    screensaver.update(start + NozzleScreensaver::kHeroDuration * 0.5, rig);
    REQUIRE_NEAR(screensaver.override_joint_rad(0, 1, 0.0f, 0.0f), kPi / 3, 1e-5f);

    constexpr float previous_command = kPi / 2;
    const double end = start + NozzleScreensaver::kHeroDuration;
    fixture.target_angles_rad["motor_x"] = previous_command;
    screensaver.update(end - frame_step, rig);
    REQUIRE_NEAR(screensaver.override_joint_rad(0, 1, 0.0f, previous_command), previous_command, 1e-5f);
    // A changed turn state takes effect only through the original follower.
    auto& turn = fixture.turn_state["motor_x"];
    turn.enabled = false;
    turn.dir = 1;
    turn.speed = 0.5f;
    constexpr float new_command = kPi / 4;
    fixture.target_angles_rad["motor_x"] = new_command;
    REQUIRE(!screensaver.water_allowed(0));
    screensaver.update(end + 0.001, rig);
    REQUIRE(screensaver.water_allowed(0));
    rig.advance_motion(frame_step);
    REQUIRE_NEAR(fixture.current_angles_rad.at("motor_x"), previous_command, 1e-6f);
    REQUIRE_NEAR(fixture.target_angles_rad.at("motor_x"), new_command, 1e-6f);
    REQUIRE_NEAR(fixture.water, 0.7f, 1e-6f);
    REQUIRE(!turn.enabled && turn.dir == 1);
    turn.enabled = true;
    fixture.has_active_motor_transition = true;
    rig.advance_motion(frame_step);
    REQUIRE_NEAR(fixture.current_angles_rad.at("motor_x"), previous_command + 0.75f * kDegToRad, 1e-6f);
}

static void test_authored_airburst_cap_geometry() {
    AuthoredModelAsset asset;
    asset.outlet.valid = true;
    asset.outlet.position_bind.y = 3.0f;
    asset.groups.resize(1);
    auto& source = asset.groups.front();
    source.node_id = 4;
    const glm::vec3 pipe_color(0.3f, 0.4f, 0.5f);
    const auto add_cylinder = [&](float radius, float height, const glm::vec3& offset, const glm::vec3& color) {
        std::vector<PbrVertex> vertices;
        std::vector<uint32_t> indices;
        build_procedural_cylinder(vertices, indices, radius, height, 16, color, 0.54f, 0.37f);
        for (auto& vertex : vertices) {
            for (int k = 0; k < 3; ++k) vertex.pos[k] += offset[k];
            asset.bounds.expand(glm::vec3(vertex.pos[0], vertex.pos[1], vertex.pos[2]));
        }
        const auto base = static_cast<uint32_t>(source.vertices.size());
        for (const uint32_t index : indices) source.indices.push_back(base + index);
        source.vertices.insert(source.vertices.end(), vertices.begin(), vertices.end());
    };
    add_cylinder(0.25f, 2.6f, {0, 0, 0}, {0.7f, 0.8f, 0.9f});
    add_cylinder(0.08f, 0.4f, {0, 2.6f, 0}, pipe_color);
    add_cylinder(0.035f, 0.12f, {0.32f, 2.67f, 0}, {0.1f, 0.1f, 0.1f});

    const auto cap = prepare_airburst_cap(asset);
    REQUIRE(cap.valid && cap.parts.size() == 5 && cap.stub.valid());
    REQUIRE_NEAR(cap.split_y, 2.68f, 1e-5f);
    REQUIRE_NEAR(cap.top_y, 3.0f, 1e-6f);
    REQUIRE_NEAR(cap.cut_radius, 0.08f, 1e-5f);
    REQUIRE_NEAR(cap.clip_reach, 0.108f, 1e-5f);
    REQUIRE_NEAR(cap.stub.min_pt.x, 0.28f, 1e-5f);
    REQUIRE_NEAR(cap.stub.max_pt.y, 2.795f, 1e-5f);
    REQUIRE_NEAR(cap.pin_bind.y, 2.70f, 1e-5f);
    REQUIRE_NEAR(glm::length(cap.axis_bind), 1.0f, 1e-6f);
    REQUIRE((cap.cut_groups == std::vector<int>{4}));
    REQUIRE(cap.parts.front().moving && !cap.parts.front().unlit && !cap.parts.front().indices.empty());
    REQUIRE(cap.parts.front().clip_below_split);
    bool straddles_split = false;
    for (const auto& vertex : cap.parts.front().vertices) {
        straddles_split |= vertex.pos[1] < cap.split_y;
        REQUIRE_NEAR(vertex.color[0], pipe_color.x, 1e-6f);
        REQUIRE_NEAR(vertex.color[1], pipe_color.y, 1e-6f);
        REQUIRE_NEAR(vertex.color[2], pipe_color.z, 1e-6f);
        REQUIRE_NEAR(vertex.metallic, 0.54f, 1e-6f);
    }
    REQUIRE(straddles_split);
    REQUIRE(!cap.parts[1].moving && cap.parts[2].moving);
    REQUIRE(cap.parts[3].unlit && !cap.parts[3].moving);
    REQUIRE(cap.parts[4].unlit && cap.parts[4].moving);
}

static void test_wave2_perf_and_physics_parity() {
    /* 1. UTF-8 Windows path helper (handles Chinese paths cleanly) */
    const auto p_cn = path_from_utf8("测试目录/音乐喷泉_建筑.glb");
    REQUIRE(!p_cn.empty());
    REQUIRE(p_cn.extension() == L".glb");

    /* 2. Conservative 6-plane Frustum culling */
    CameraState cam;
    cam.target = glm::vec3(0.0f, 0.0f, 0.0f);
    cam.distance = 20.0f;
    cam.yaw_radians = 0.0f;
    cam.pitch_radians = 0.2f;
    const glm::mat4 vp = cam.projection_matrix(16.0f / 9.0f, false) * cam.view_matrix();
    const Frustum f = Frustum::from_view_proj(vp);
    REQUIRE(f.intersects_sphere(glm::vec3(0.0f, 0.0f, 0.0f), 1.0f));
    REQUIRE(!f.intersects_sphere(glm::vec3(0.0f, 0.0f, 200.0f), 1.0f)); /* Behind camera */
    REQUIRE(!f.intersects_sphere(glm::vec3(150.0f, 0.0f, 0.0f), 1.0f)); /* Far right */
    REQUIRE(projected_screen_pixels(glm::vec3(0.0f), 1.0f, cam.eye(), cam.vertical_fov_radians, 1080.0f) > 50.0f);

    /* 3. DMX dirty-frame skip, Air Shooter LUT/FX and independent crossing jets. */
    nlohmann::json rig_j = {
        {"universes", {1}},
        {"air_shooters", {
            {"cannon_a", {
                {"schema", 1}, {"shot", 0.14}, {"refill", 0.30},
                {"water", {{"enabled", true}, {"velocity_factor", 1.1}}},
                {"pressure", {{"sample_rate", 3}, {"lut", {0.0, 1.0, 0.7, 0.0}}}},
                {"air", {{"sample_rate", 3}, {"lut", {0.0, 1.0, 0.65, 0.0}}}},
                {"fx", {{"enabled", true}, {"velocity_m_s", 12.0}, {"radius_m", 0.045}}}
            }}
        }},
        {"fixtures", {
            {
                {"id", "as0"}, {"name", "AirShooter0"}, {"universe", 1}, {"anchor", {-2.0, 0.0, 0.0}}, {"rotation", {0.0, 0.0, 0.0}},
                {"channels", {{0, -1, "valve"}, {1, -1, "R"}}},
                {"water", {{"role", "airburst"}, {"height", 10.0}, {"valve", "valve"}, {"air_shooter_ref", "cannon_a"}}}
            },
            {
                {"id", "cj1"}, {"name", "CollideLeft"}, {"universe", 1}, {"anchor", {-1.0, 0.0, 0.0}}, {"rotation", {0.0, 0.0, -30.0}},
                {"channels", {{10, -1, "pump"}}},
                {"water", {{"role", "jet"}, {"height", 7.0}, {"pump", "pump"}}}
            },
            {
                {"id", "cj2"}, {"name", "CollideRight"}, {"universe", 1}, {"anchor", {1.0, 0.0, 0.0}}, {"rotation", {0.0, 0.0, 30.0}},
                {"channels", {{11, -1, "pump"}}},
                {"water", {{"role", "jet"}, {"height", 7.0}, {"pump", "pump"}}}
            }
        }}
    };
    RigState rig;
    REQUIRE(rig.load_from_json(rig_j, {1}));
    REQUIRE(rig.air_shooters.count("cannon_a") == 1);
    REQUIRE(rig.fixtures[0].water_spec.air_shooter_profile == rig.air_shooters.at("cannon_a"));
    auto& shooter = rig_j["fixtures"][0]["water"];
    shooter.erase("air_shooter_ref");
    shooter["air_shooter"] = "cannon_a";
    RigState compatibility_rig;
    REQUIRE(compatibility_rig.load_from_json(rig_j, {1}));
    REQUIRE(compatibility_rig.fixtures[0].water_spec.air_shooter_profile == compatibility_rig.air_shooters.at("cannon_a"));
    std::vector<uint8_t> dmx(512, 0);
    dmx[0] = 255; dmx[1] = 255; dmx[10] = 255; dmx[11] = 255;
    rig.decode_frame(dmx.data(), dmx.size(), 1.0f / 60.0f, true);
    const uint64_t skip0 = rig.skipped_fixtures_total;
    rig.decode_frame(dmx.data(), dmx.size(), 1.0f / 60.0f, true);
    REQUIRE(rig.skipped_fixtures_total > skip0);

    DeviceModelLibrary models;
    SceneAssetManager assets;
    const auto shooter_model = std::make_shared<AuthoredModelAsset>();
    shooter_model->airburst_cap.valid = true;
    models.instances().push_back({.fixture_index = 0, .asset = shooter_model});
    NozzleScreensaver ss;
    ss.reset(rig, models);
    EnvironmentState env;
    SampledLook look = sample_workspace_look(env, 0.0f, 0.0);
    FountainSimulation sim;
    sim.configure(rig, models, 1.0f, env.water_y);
    for (int step = 0; step < 10; ++step) {
        sim.step(step * 0.04, 0.04f, rig, models, assets, ss, env, look, cam, false, nullptr, 1080.0f);
    }
    bool saw_vapour_fx = false;
    for (const auto& p : sim.fx_particles()) {
        if (std::abs(p.color_kind.w - 4.0f) < 0.2f) {
            saw_vapour_fx = true;
            break;
        }
    }
    REQUIRE(saw_vapour_fx);
    REQUIRE(sim.gas_fx_count() > 0);
    REQUIRE(sim.gas_fx_offset() == sim.alpha_fx_count());
    REQUIRE(sim.active_collision_count() == 0);

    // At 600 Hz, 10 ms spans six birth ticks after the initial gate.
    // The newest tick has zero alpha. Full pressure admits three puffs
    // per tick, and 85/255 pressure admits exactly one.
    const auto gas_route = [&](uint8_t pressure, uint32_t expected) {
        RigState gas_rig;
        REQUIRE(gas_rig.load_from_json(rig_j, {1}));
        auto frame = dmx;
        frame[0] = pressure;
        gas_rig.decode_frame(frame.data(), frame.size(), 0.01f, true);
        REQUIRE(gas_rig.fixtures[0].authored_air_pressure == pressure / 255.0);
        FountainSimulation gas;
        gas.configure(gas_rig, models, 0.0f, env.water_y, true);
        gas.step(0.0, 0.0f, gas_rig, models, assets, ss, env, look, cam, false);
        REQUIRE(gas.gas_fx_count() == 0);
        gas.step(0.01, 0.01f, gas_rig, models, assets, ss, env, look, cam, false);
        REQUIRE(gas.gas_fx_count() == expected);
        for (size_t i = gas.gas_fx_offset(); i < gas.gas_fx_offset() + gas.gas_fx_count(); ++i) {
            const auto& puff = gas.fx_particles()[i];
            REQUIRE(puff.color_kind.w == 4.0f);
            REQUIRE(puff.vel_alpha.x >= 0.0f && puff.vel_alpha.x < 1.0f);
            REQUIRE(puff.vel_alpha.w > 0.0f);
        }
    };
    gas_route(255, 15);
    gas_route(85, 5);

    // Live cap animation and the water gate use the same screensaver state.
    REQUIRE(sim.airburst_cap_open_for_fixture(0) <= 0.01f);
    sim.step(1.0, 0.05f, rig, models, assets, ss, env, look, cam, true, nullptr, 1080.0f);
    REQUIRE_NEAR(sim.airburst_cap_open_for_fixture(0), 1.0f, 1e-6f);
    REQUIRE(sim.has_moving_airburst_caps());
    ss.poke(1.0);
    for (int step = 1; step <= 86; ++step) {
        const double now = 1.0 + step * 0.05;
        ss.update(now, rig);
        sim.step(now, 0.05f, rig, models, assets, ss, env, look, cam, true, nullptr, 1080.0f);
        REQUIRE_NEAR(sim.airburst_cap_open_for_fixture(0), ss.cap_open(0), 1e-6f);
        REQUIRE(ss.water_allowed(0) == (ss.cap_open(0) == 0.0f));
    }
    REQUIRE(ss.water_allowed(0));
    REQUIRE_NEAR(sim.airburst_cap_open_for_fixture(0), 0.0f, 1e-6f);

    const auto replay = [&]() {
        sim.reset_timed_playback();
        REQUIRE(sim.gas_fx_count() == 0);
        std::vector<uint32_t> visible;
        for (int sample = 0; sample < 20; ++sample) {
            const double t = 10.0 + sample * 0.025;
            dmx[0] = 255;
            rig.decode_targets(dmx.data(), dmx.size());
            sim.observe_timed_controls(rig, t);
            sim.step(t, .025f, rig, models, assets, ss, env, look, cam, false);
            visible.push_back(sim.gas_fx_count());
        }
        return visible;
    };
    const auto first_pass = replay();
    REQUIRE(*std::max_element(first_pass.begin(), first_pass.end()) > 0);
    REQUIRE(replay() == first_pass);
    sim.reset_timed_playback();
    dmx[0] = 0;
    rig.decode_targets(dmx.data(), dmx.size());
    sim.observe_timed_controls(rig, 10.5);
    sim.step(10.5, .025f, rig, models, assets, ss, env, look, cam, false);
    REQUIRE(sim.gas_fx_count() == 0 && sim.jets()[0].level == 0.0f);
}

static void test_timed_water_controls_between_displays() {
    const nlohmann::json definition = {
        {"universes", {1}},
        {"air_shooters", {{"reference", {
            {"schema", 1}, {"shot", 0.4}, {"refill", 0.1},
            {"water", {{"enabled", true}, {"velocity_factor", 1.0}}},
            {"pressure", {{"sample_rate", 1}, {"lut", {1.0, 1.0}}}},
            {"air", {{"sample_rate", 1}, {"lut", {0.0, 0.0}}}}
        }}}},
        {"fixtures", {
            {{"id", "burst"}, {"universe", 1}, {"channels", {{0, -1, "valve"}}},
             {"water", {{"role", "airburst"}, {"height", 50.0}, {"gate", ""}, {"valve", "valve"},
                         {"air_shooter_ref", "reference"}, {"shot", 0.4}, {"refill", 0.1}}}},
            {{"id", "vario"}, {"universe", 1}, {"channels", {{1, -1, "pump"}, {2, -1, "zoom"}}},
             {"water", {{"role", "vario"}, {"height", 8.0}, {"pump", "pump"}, {"open_channel", "zoom"},
                         {"open_factors", {{"count", 20.0}, {"radius", 0.5}, {"velocity", 0.5}}}}}}
        }}
    };
    RigState rig;
    REQUIRE(rig.load_from_json(definition, {1}));
    DeviceModelLibrary models;
    SceneAssetManager assets;
    NozzleScreensaver screensaver;
    EnvironmentState env;
    const auto look = sample_workspace_look(env, 0.0f, 0.0);
    CameraState camera;
    FountainSimulation simulation;
    simulation.configure(rig, models, 0.0f, env.water_y, true);
    std::array<uint8_t, 512> raw{};
    raw[1] = 255;
    const auto observe = [&](double seconds, uint8_t valve, uint8_t zoom) {
        raw[0] = valve;
        raw[2] = zoom;
        rig.decode_targets(raw.data(), raw.size());
        simulation.observe_timed_controls(rig, seconds);
    };
    const auto draw = [&](double seconds) {
        simulation.step(seconds, 0.075f, rig, models, assets, screensaver, env, look, camera, false);
    };
    observe(0.5, 0, 0);
    draw(0.5);
    draw(1.0);
    // Both commands open and close between consecutive visible frames.
    observe(1.019, 255, 255);
    observe(1.044, 0, 0);
    draw(1.075);

    const auto& burst = simulation.jets()[0];
    const auto& vario = simulation.jets()[1];
    REQUIRE(burst.level == 0.0f && vario.open == 0.0f);
    REQUIRE_NEAR(burst.last_birth_seconds, 1.0 + 1.0 / 30.0, 1e-9);
    REQUIRE(std::any_of(burst.vel_speed_hist.begin(), burst.vel_speed_hist.end(), [](const auto& row) {
        return std::abs(row.w - std::sqrt(2.0f * 9.81f * 50.0f)) < 1e-4f;
    }));
    REQUIRE(std::any_of(vario.origin_spread_hist.begin(), vario.origin_spread_hist.end(), [](const auto& row) {
        return std::abs(row.w - 0.1f * std::sqrt(20.0f)) < 1e-5f;
    }));

    // A different playback context must not inject an older pending pulse.
    observe(1.08, 255, 255);
    simulation.discard_timed_controls();
    observe(1.09, 0, 0);
    draw(1.15);
    REQUIRE_NEAR(burst.last_birth_seconds, 1.0 + 1.0 / 30.0, 1e-9);
    REQUIRE(burst.level == 0.0f && vario.open == 0.0f);
}

static void test_precipitation_parity() {
    EnvironmentState env;
    SampledLook look;
    constexpr double time = 191.5;
    REQUIRE(!sample_precipitation(env, look, time).visible());
    REQUIRE(!has_visible_precipitation(env));

    env.rain_mm_h = 10.0f;
    env.snow_density = 0.5f;
    env.rain_quality = 0;
    const auto reduced = sample_precipitation(env, look, time);
    REQUIRE(reduced.rain == 20000 && reduced.splashes == 2400 && reduced.snow == 20000);
    env.rain_quality = 1;
    const auto balanced = sample_precipitation(env, look, time);
    REQUIRE(balanced.rain == 30000 && balanced.splashes == 3600 && balanced.snow == 30000);
    env.rain_quality = 2;
    const auto full = sample_precipitation(env, look, time);
    REQUIRE(full.rain == balanced.rain && full.snow == balanced.snow);
    REQUIRE_NEAR(full.time, 191.5f, 1e-6f);
    REQUIRE(full.tint.x > 0.0f && glm::length(full.wind) > 0.0f);

    env.wind_xz = {3.0f, 4.0f};
    env.wind_enabled = false;
    REQUIRE(sample_precipitation(env, look, time).wind == env.wind_xz);
    env.lighting_policy.enabled = true;
    env.lighting_policy.night_lamp_only = true;
    REQUIRE(sample_precipitation(env, look, time).tint == glm::vec3(0.0f));
    env.rain_enabled = false;
    const auto snow = sample_precipitation(env, look, time);
    REQUIRE(snow.rain == 0 && snow.splashes == 0 && snow.snow == 30000);
    env.art.weather = false;
    REQUIRE(!sample_precipitation(env, look, time).visible());
    env.art.weather = true;
    env.atmosphere_enabled = false;
    REQUIRE(!sample_precipitation(env, look, time).visible());

    env.atmosphere_enabled = true;
    env.rain_enabled = true;
    env.snow_density = 0.0f;
    env.rain_mm_h = 0.005f;
    REQUIRE(sample_precipitation(env, look, time).rain == 671);
    REQUIRE(has_visible_precipitation(env));
    env.rain_mm_h = 0.003f;
    REQUIRE(!sample_precipitation(env, look, time).visible());
}

static void test_authored_flame_and_mist_puffs() {
    static_assert(FxPuffEmitter::kPuffs == 400);
    RigState rig;
    rig.fixtures.resize(3);
    EffectEmitterSpec mist;
    mist.valid = true;
    mist.lifetime = 1.0f;
    mist.fade_in = 100.0f;
    mist.spray_x = mist.spray_z = 0.0f;
    mist.random_velocity = 0.0f;
    mist.drift = 100.0f;
    for (size_t i = 0; i < 2; ++i) {
        auto& f = rig.fixtures[i];
        f.anchor = glm::vec3(static_cast<float>(i) * 7.0f, 0.0f, 0.0f);
        f.water_spec.valid = true;
        f.water_spec.role = i == 0 ? "mist" : "jet";
        f.water_spec.mist_fx = mist;
        f.water = 1.0f;
    }
    rig.fixtures[1].water_spec.mist_fx.alpha = 1.0f;
    auto& flame = rig.fixtures[2];
    flame.flame_spec = mist;
    flame.flame_spec.lifetime = 0.5f;
    flame.flame_spec.fade_in = 0.0f;
    flame.flame = 1.0f;

    EnvironmentState env;
    env.wind_enabled = false;
    env.wind_xz = glm::vec2(4.0f, 0.0f);
    SampledLook look;
    look.ambient = glm::vec3(0.8f, 0.3f, 0.2f);
    look.key_radiance = glm::vec3(2.0f, 1.0f, 0.5f);
    look.sky_lower = glm::vec3(0.8f, 0.6f, 0.4f);
    DeviceModelLibrary models;
    SceneAssetManager scene_assets;
    const CameraState camera;
    NozzleScreensaver screensaver;
    FountainSimulation simulation;
    simulation.configure(rig, models, 1.0f, env.water_y);
    REQUIRE(simulation.mist_emitter_count() == 2 && simulation.flame_emitter_count() == 1);
    REQUIRE(simulation.jets().empty());
    const auto step = [&](double time, float elapsed) {
        simulation.step(time, elapsed, rig, models, scene_assets, screensaver, env, look, camera, false);
    };
    step(0.0, 0.1f);
    REQUIRE(simulation.fx_particles().empty());
    rig.fixtures[0].water = rig.fixtures[1].water = flame.flame = 0.0f;
    step(0.01, 0.01f);
    REQUIRE(simulation.alpha_fx_count() == 80);
    REQUIRE(simulation.additive_fx_count() == 80);
    const auto& puffs = simulation.fx_particles();
    REQUIRE_NEAR(puffs[0].vel_alpha.w, 0.0016f, 1e-6f);
    REQUIRE_NEAR(puffs[40].vel_alpha.w, puffs[0].vel_alpha.w, 1e-6f);
    REQUIRE_NEAR(puffs[0].pos_size.x, 0.0f, 1e-6f);
    REQUIRE_NEAR(puffs[40].pos_size.x, 7.0f, 1e-6f);
    REQUIRE_NEAR(puffs[80].pos_size.x, 0.04f, 1e-6f);
    REQUIRE_NEAR(puffs[0].color_kind.r, 1.1f, 1e-6f);
    REQUIRE_NEAR(puffs[0].color_kind.g, 0.75f, 1e-6f);
    REQUIRE_NEAR(puffs[80].vel_alpha.w, 0.16f, 1e-6f);
    step(1.2, 0.1f);
    REQUIRE(simulation.fx_particles().empty());
    step(1.25, 0.05f);
    REQUIRE(simulation.fx_particles().empty());
    step(0.2, 0.1f);
    REQUIRE(simulation.alpha_fx_count() == 80);
    REQUIRE(simulation.additive_fx_count() == 80);
}

static void test_pbr_light_bounds() {
    std::array<GpuLampSource, 36> lamps{};
    for (uint32_t i = 0; i < lamps.size(); ++i) {
        lamps[i].pos_radius = glm::vec4(10000.0f + i * 0.75f, float(i % 3), -700.0f + float(i % 5), 0.2f);
        lamps[i].dir_flags = glm::vec4(glm::normalize(glm::vec3(0.01f * float(i % 4), 1.0f, -0.03f)), 1.0f);
    }
    // Include exclusions on both sides of a group boundary and an omitted omni.
    std::array<uint32_t, 3> excluded{0, 16, 35};
    lamps[16].dir_flags.w = 0.0f;
    lamps[34].dir_flags.w = 0.0f;
    std::array<PbrLightBounds, 3> bounds{};
    write_pbr_light_bounds(lamps, excluded, 0.3f, bounds);
    REQUIRE(bounds[0].center_edge.w > 0.6f && bounds[1].center_edge.w > 0.6f);
    REQUIRE(bounds[2].center_edge.w < 0.0f);
    unsigned accepted = 0, rejected = 0;
    for (int x = -20; x <= 40; x += 2) {
        for (int y = -8; y <= 30; y += 2) {
            const glm::vec3 point(10000.0f + x, float(y), -701.0f);
            for (size_t g = 0; g < 2; ++g) {
                const auto& b = bounds[g];
                const glm::vec3 delta = point - glm::vec3(b.center_edge);
                const auto size = glm::vec3(b.half_size);
                const float margin = 0.0001f + 0.00001f * glm::dot(
                    glm::abs(point) + glm::abs(glm::vec3(b.center_edge)) + size, glm::vec3(1.0f));
                const float min_distance = glm::length(glm::max(glm::abs(delta) - size - margin, glm::vec3(0.0f)));
                const float max_axial = glm::dot(delta, glm::vec3(b.axis_offset)) +
                    glm::dot(glm::abs(delta), glm::vec3(b.axis_half_size)) + b.axis_offset.w;
                if (min_distance <= b.center_edge.w + margin || max_axial + margin >= 0.5f * min_distance) {
                    ++accepted;
                    continue;
                }
                ++rejected;
                size_t compact = 0;
                for (uint32_t i = 0; i < lamps.size(); ++i) {
                    if (std::find(excluded.begin(), excluded.end(), i) != excluded.end()) continue;
                    if (compact++ / kPbrLightsPerGroup != g) continue;
                    const glm::vec3 ray = point - glm::vec3(lamps[i].pos_radius);
                    REQUIRE(glm::length(ray) >= 0.601f);
                    REQUIRE(glm::dot(ray, glm::vec3(lamps[i].dir_flags)) <= 0.5f * glm::length(ray));
                }
            }
        }
    }
    REQUIRE(accepted > 0 && rejected > 0);
}

static void test_pbr_light_blocks() {
    std::array<GpuLampSource, 72> lamps{};
    for (size_t i = 0; i < lamps.size(); ++i) {
        lamps[i].pos_radius = {10000.0f + float(i % 8), float(i % 3), float(i / 8), 0.2f};
        lamps[i].color_intensity = {1.0f, 0.5f, 0.25f, 1.0f};
    }
    // An explicit radius is allowed to exceed the policy limit in the shader.
    lamps[5].cone_range.z = 75.0f;
    std::array<PbrLightBounds, 5> groups{};
    std::array<PbrLightBounds, 2> blocks{};
    REQUIRE(pbr_light_block_count(3) == 0);
    REQUIRE(pbr_light_block_count(static_cast<uint32_t>(groups.size())) == blocks.size());
    write_pbr_light_bounds(lamps, {}, 0.3f, groups, 22.0f);
    write_pbr_light_blocks(groups, blocks);
    REQUIRE_NEAR(blocks[0].half_size.w, 75.0f, 1e-5f);
    REQUIRE(blocks[1].half_size.w > 0.0f && blocks[1].half_size.w <= 22.0f);

    unsigned hemisphere_rejects = 0, range_rejects = 0;
    const std::array normals{glm::vec3(0, 1, 0), glm::vec3(0, -1, 0), glm::normalize(glm::vec3(1, 1, -2))};
    for (const auto& block : blocks) {
        const size_t first = static_cast<size_t>(&block - blocks.data()) * kPbrGroupsPerBlock * kPbrLightsPerGroup;
        const size_t stop = std::min(first + kPbrGroupsPerBlock * kPbrLightsPerGroup, lamps.size());
        const glm::vec3 center(block.center_edge), half_size(block.half_size);
        for (int x = -96; x <= 96; x += 12) {
            const glm::vec3 point(10000.0f + x, float(x % 23), -2.0f);
            const glm::vec3 delta = point - center;
            const float slack = 0.0001f + 0.00001f * glm::dot(glm::abs(point) + glm::abs(center) + half_size,
                                                            glm::vec3(1.0f));
            const glm::vec3 padded = half_size + slack;
            const float distance = glm::length(glm::max(glm::abs(delta) - padded, glm::vec3(0.0f)));
            for (const auto& normal : normals) {
                const bool behind = glm::dot(glm::abs(normal), padded) < glm::dot(normal, delta);
                const bool out_of_range = distance > block.half_size.w + slack;
                hemisphere_rejects += behind;
                range_rejects += out_of_range;
                for (size_t i = first; i < stop; ++i) {
                    const glm::vec3 to_light = glm::vec3(lamps[i].pos_radius) - point;
                    if (behind) REQUIRE(glm::dot(normal, to_light) <= 0.0f);
                    if (out_of_range) REQUIRE(glm::length(to_light) > compute_pbr_lamp_max_range(lamps[i], 22.0f));
                }
            }
        }
    }
    REQUIRE(hemisphere_rejects > 0 && range_rejects > 0);

    lamps[66].dir_flags.w = 2.0f;
    write_pbr_light_bounds(lamps, {}, 0.3f, groups);
    write_pbr_light_blocks(groups, blocks);
    REQUIRE_NEAR(blocks[0].half_size.w, 0.0f, 1e-5f);
    REQUIRE_NEAR(groups[4].center_edge.w, kPbrUnboundedEdge, 1e-5f);
    REQUIRE_NEAR(blocks[1].center_edge.w, kPbrUnboundedEdge, 1e-5f);
}

static void test_pbr_light_grid() {
    constexpr uint32_t group_count = 49;
    std::array<PbrLightBounds, group_count> groups{};
    for (uint32_t i = 0; i < group_count; ++i) {
        groups[i].center_edge = {10000.0f + float(i % 7) * 43.0f, 0.0f, -600.0f + float(i / 7) * 31.0f, -1.0f};
        groups[i].half_size = {0.45f, 1.0f, 0.8f, 6.0f};
    }
    groups[0] = unbounded_pbr_light_bounds();
    groups[32].half_size.w = 0.0f;
    groups[45].half_size.w = 75.0f;
    REQUIRE(pbr_light_grid_rows(kPbrLightGridMinGroups - 1u) == 0);
    REQUIRE(pbr_light_grid_rows(kPbrLightGridMaxGroups + 1u) == 0);
    std::array<PbrLightBounds, pbr_light_grid_rows(group_count)> rows{};
    write_pbr_light_grid(groups, rows);
    const auto layout = rows[0].center_edge;
    REQUIRE(layout.z > 0.0f && layout.w > 0.0f);

    const auto mask_at = [&](glm::vec2 point) {
        const glm::vec2 cell = glm::clamp((point - glm::vec2(layout)) * glm::vec2(layout.z, layout.w),
                                         glm::vec2(0.0f), glm::vec2(float(kPbrLightGridSize - 1u)));
        const uint32_t row = 1u + static_cast<uint32_t>(cell.y) * kPbrLightGridSize + static_cast<uint32_t>(cell.x);
        std::array<uint32_t, kPbrLightGridWords> mask{};
        std::memcpy(mask.data(), &rows[row], sizeof(mask));
        return mask;
    };
    size_t culled = 0;
    for (uint32_t i = 1; i < groups.size(); ++i) {
        const glm::vec2 center(groups[i].center_edge.x, groups[i].center_edge.z);
        const glm::vec2 half(groups[i].half_size.x, groups[i].half_size.z);
        const float range = groups[i].half_size.w;
        for (const auto axis : {glm::vec2(-1, 0), glm::vec2(1, 0), glm::vec2(0, -1), glm::vec2(0, 1)}) {
            const auto tangent = mask_at(center + axis * (half + glm::vec2(range - 0.0001f)));
            REQUIRE((tangent[i >> 5u] & (1u << (i & 31u))) != 0u);
            const auto distant_mask = mask_at(center + axis * 150.0f);
            REQUIRE((distant_mask[0] & 1u) != 0u);  // Directional lamp retains its group in every cell.
            REQUIRE((distant_mask[1] & 1u) != 0u);  // A local light without a finite range also stays.
            culled += (distant_mask[i >> 5u] & (1u << (i & 31u))) == 0u;
        }
    }
    REQUIRE(culled > 0);

    groups.fill(groups.back());
    write_pbr_light_grid(groups, rows);
    REQUIRE(rows[0].center_edge.z == 0.0f); // Overlapping groups leave the previous path active.
}

static void test_r11_r12_fov_and_omni_culling() {
    /* R1.1: fit_preview_vertical_fov preserves horizontal FOV when export is narrower than preview */
    const float vfov = 45.0f * kDegToRad;
    const float wide_aspect = 2.4f;
    const float export_16_9 = 16.0f / 9.0f;
    const float adj_wide = fit_preview_vertical_fov(vfov, wide_aspect, export_16_9);
    const float hfov_preview = 2.0f * std::atan(std::tan(vfov * 0.5f) * wide_aspect);
    const float hfov_export = 2.0f * std::atan(std::tan(adj_wide * 0.5f) * export_16_9);
    REQUIRE_NEAR(hfov_export, hfov_preview, 1e-4f);
    REQUIRE(adj_wide > vfov);
    /* When export is wider than preview, vertical FOV stays unchanged so vertical bounds never clip */
    const float adj_narrow = fit_preview_vertical_fov(vfov, 1.25f, export_16_9);
    REQUIRE_NEAR(adj_narrow, vfov, 1e-5f);

    /* R1.2: compact_and_sort_pbr_lamps skips unlit lamps, partitions omni vs spot, and emits tight range bounds */
    std::vector<GpuLampSource> raw;
    for (int i = 0; i < 64; ++i) {
        GpuLampSource l{};
        const bool is_spot = (i % 4 == 0);
        const bool is_unlit = (i % 8 == 7);
        const float x = (i % 2 == 0) ? (-40.0f + float(i % 8) * 0.5f) : (40.0f + float(i % 8) * 0.5f);
        l.pos_radius = glm::vec4(x, 0.0f, float(i / 8), 0.15f);
        l.dir_flags = glm::vec4(0.0f, 1.0f, 0.0f, is_spot ? 1.0f : 0.0f);
        l.color_intensity = is_unlit ? glm::vec4(0.0f, 0.0f, 0.0f, 0.0f) : glm::vec4(0.2f, 0.7f, 1.0f, 2.0f);
        raw.push_back(l);
    }
    std::vector<GpuLampSource> sorted;
    std::vector<std::pair<uint32_t, uint32_t>> keys;
    std::array<uint32_t, 2> excl{0, 1};
    compact_and_sort_pbr_lamps(raw, excl, sorted, keys);
    /* 64 total - 2 excluded - 8 unlit = 54 lit lamps */
    REQUIRE(sorted.size() == 54);
    /* First block is all omni (dir_flags.w == 0), last block is all spots (dir_flags.w == 1) */
    REQUIRE(sorted.front().dir_flags.w < 0.5f);
    REQUIRE(sorted.back().dir_flags.w > 0.5f);
    const size_t groups = (sorted.size() + kPbrLightsPerGroup - 1) / kPbrLightsPerGroup;
    std::vector<PbrLightBounds> bounds(groups);
    write_pbr_light_bounds(sorted, {}, 0.15f, bounds, 22.0f);
    REQUIRE(bounds[0].center_edge.w < 0.0f);     /* omni group keeps negative center_edge.w */
    REQUIRE(bounds[0].half_size.w > 1.5f);       /* omni group now carries conservative max_range! */
    REQUIRE(bounds[0].half_size.w <= 22.01f);
    REQUIRE(bounds[0].half_size.x < 10.0f);      /* Morton sorting clustered x=-40 separately from x=+40! */
}

static void test_milestone2_assets_and_media_visuals() {
    namespace fs = std::filesystem;
    const fs::path refs = fs::path(__FILE__).parent_path().parent_path().parent_path().parent_path() /
        ".research_cache" / "sprint2-native-hud-20261126" / "frame-source-fidelity-01" / "references";
    if (fs::exists(refs)) {
        SceneAssetManager mgr;
        auto rows = nlohmann::json::array();
        const fs::path dir_light = refs / "khronos-directional-light" / "DirectionalLight.glb";
        const fs::path fox = refs / "khronos-samples" / "Fox.glb";
        const fs::path morph = refs / "khronos-samples" / "MorphStressTest.glb";
        const fs::path lamp = refs / "khronos-samples" / "LightsPunctualLamp.glb";
        const fs::path pts = refs / "khronos-samples" / "PointLightIntensityTest.glb";
        const fs::path fbx_skel = refs / "assimp-v5.4.3-tests" / "animation_with_skeleton.fbx";
        const fs::path fbx_light = refs / "ufbx-v0.23.1" / "maya_anim_light_7500_binary.fbx";
        auto u8 = [](const fs::path& p) {
            const auto s = p.u8string();
            return std::string(reinterpret_cast<const char*>(s.data()), s.size());
        };
        if (fs::exists(dir_light)) rows.push_back({{"id","dir"},{"format","glb"},{"url",u8(dir_light)}});
        if (fs::exists(fox)) rows.push_back({{"id","fox"},{"format","glb"},{"url",u8(fox)}});
        if (fs::exists(morph)) rows.push_back({{"id","morph"},{"format","glb"},{"url",u8(morph)}});
        if (fs::exists(lamp)) rows.push_back({{"id","lamp"},{"format","glb"},{"url",u8(lamp)}});
        if (fs::exists(pts)) rows.push_back({{"id","pts"},{"format","glb"},{"url",u8(pts)}});
        if (fs::exists(fbx_skel)) rows.push_back({{"id","fbx_s"},{"format","fbx"},{"url",u8(fbx_skel)}});
        if (fs::exists(fbx_light)) rows.push_back({{"id","fbx_l"},{"format","fbx"},{"url",u8(fbx_light)}});
        mgr.sync_rows(rows, false);

        if (const auto* d = mgr.find("dir")) {
            REQUIRE(d->loaded && d->lights.size() == 1);
            REQUIRE(d->lights[0].kind == ImportedLightKind::Directional);
        }
        if (const auto* l = mgr.find("lamp")) {
            REQUIRE(l->loaded && l->lights.size() == 5);
            bool saw_normal = false;
            for (const auto& t : l->geometry->textures) saw_normal |= !t.is_srgb;
            REQUIRE(saw_normal);
        }
        if (const auto* p = mgr.find("pts")) {
            REQUIRE(p->loaded && p->lights.size() == 8);
            REQUIRE_NEAR(p->lights[0].range, 1.125f, 1e-4f);
        }
        const auto* fox_a = mgr.find("fox");
        const auto* morph_a = mgr.find("morph");
        glm::vec3 fox_p0(0.0f), morph_p0(0.0f);
        if (fox_a) {
            REQUIRE(fox_a->loaded && fox_a->geometry->anim_data && !fox_a->geometry->anim_data->skins.empty());
            fox_p0 = glm::make_vec3(fox_a->render_submeshes()[0].vertices[0].pos);
        }
        if (morph_a) {
            REQUIRE(morph_a->loaded && morph_a->geometry->anim_data && morph_a->geometry->anim_data->clips.size() >= 1);
            morph_p0 = glm::make_vec3(morph_a->render_submeshes()[0].vertices[0].pos);
        }
        REQUIRE(mgr.update_animations(0.35));
        if (fox_a) {
            const glm::vec3 fox_p1 = glm::make_vec3(fox_a->render_submeshes()[0].vertices[0].pos);
            REQUIRE(glm::length(fox_p1 - fox_p0) > 1e-4f);
        }
        if (morph_a) {
            bool any_moved = false;
            for (size_t i = 0; i < morph_a->render_submeshes()[0].vertices.size(); ++i) {
                const glm::vec3 p = glm::make_vec3(morph_a->render_submeshes()[0].vertices[i].pos);
                const glm::vec3 b = glm::make_vec3(morph_a->geometry->submeshes[0].vertices[i].pos);
                if (glm::length(p - b) > 1e-4f) { any_moved = true; break; }
            }
            REQUIRE(any_moved);
        }
        if (const auto* fs = mgr.find("fbx_s")) {
            REQUIRE(fs->loaded);
        }
        if (const auto* fl = mgr.find("fbx_l")) {
            REQUIRE(fl->loaded);
        }
    }

    const auto wall = build_perforated_video_wall_mesh(4.0f, 3.0f, 10.0f, 0.45f, 32);
    REQUIRE(!wall.vertices.empty() && !wall.indices.empty());
    REQUIRE_NEAR(wall.open_area_ratio, 0.45f, 1e-4f);
    const glm::mat4 proj_clip = compute_projector_world_to_clip({0, 2, 10}, {0, 0, 0}, 45.0f, 16.0f / 9.0f, 0.5f, 50.0f);
    const glm::vec4 c = proj_clip * glm::vec4(0, 2, 0, 1);
    REQUIRE(c.w > 0.0f && c.z >= 0.0f && c.z <= c.w);

    /* VideoGpuTransfer NV12 16-aligned coded size vs MF_MT_MINIMUM_DISPLAY_APERTURE parity. */
    REQUIRE(SUCCEEDED(MFStartup(MF_VERSION, MFSTARTUP_LITE)));
    {
        Microsoft::WRL::ComPtr<IMFMediaType> media_type;
        REQUIRE(SUCCEEDED(MFCreateMediaType(media_type.GetAddressOf())));
        REQUIRE(SUCCEEDED(MFSetAttributeSize(media_type.Get(), MF_MT_FRAME_SIZE, 720, 368)));
        VideoSourceGeometry geom_no_ap{};
        REQUIRE(SUCCEEDED(VideoGpuTransfer::read_media_geometry(*media_type.Get(), geom_no_ap)));
        REQUIRE(geom_no_ap.coded_width == 720 && geom_no_ap.coded_height == 368);
        REQUIRE(geom_no_ap.aperture.right == 720 && geom_no_ap.aperture.bottom == 368);

        MFVideoArea area{};
        area.OffsetX.value = 0;
        area.OffsetY.value = 0;
        area.Area.cx = 720;
        area.Area.cy = 358;
        REQUIRE(SUCCEEDED(media_type->SetBlob(MF_MT_MINIMUM_DISPLAY_APERTURE, reinterpret_cast<const UINT8*>(&area), sizeof(area))));
        VideoSourceGeometry geom_ap{};
        REQUIRE(SUCCEEDED(VideoGpuTransfer::read_media_geometry(*media_type.Get(), geom_ap)));
        REQUIRE(geom_ap.coded_width == 720 && geom_ap.coded_height == 368);
        REQUIRE(geom_ap.aperture.left == 0 && geom_ap.aperture.top == 0 &&
                geom_ap.aperture.right == 720 && geom_ap.aperture.bottom == 358);
    }
    REQUIRE(SUCCEEDED(MFShutdown()));

    /* Compile-check kVideoProjectorHlsl (4-projector R4 optics: dome mask, keystone, 4-edge blend) via FXC (ps_5_1). */
    const std::string proj_hlsl = std::string(kVideoProjectorHlsl) + R"HLSL(
float4 ps_proj_verify(float3 worldPos : TEXCOORD0, float2 uv : TEXCOORD1) : SV_TARGET {
    float3 radWater = eval_video_projector_radiance(worldPos, 0u, false);
    float3 radModel = eval_video_projector_radiance(worldPos, 1u, false);
    float3 radMir   = eval_video_projector_radiance(worldPos, 2u, true);
    float dome = eval_waterscreen_dome_mask(uv, 1.0f, 0.08f);
    float edge = eval_edge_feather(uv, float4(0.08f, 0.08f, 0.05f, 0.05f));
    bool disc = false;
    float4 wallCol = eval_transparent_video_wall(uv, 1.0f, 1.0f, float4(0, 0, 0, 0), disc);
    return float4(radWater + radModel + radMir + wallCol.rgb * dome * edge, disc ? 0.0f : wallCol.a);
}
)HLSL";
    ComPtr<ID3DBlob> proj_bc;
    std::string proj_err;
    REQUIRE(compile_dx12_hlsl(proj_hlsl.c_str(), "ps_proj_verify", "ps_5_1", proj_bc, proj_err));
    REQUIRE(proj_bc && proj_bc->GetBufferSize() > 0);

    /* R4 Clip timeline resolution & optics defaults check */
    VideoTexturePayload vtp{};
    vtp.clips = {
        {"c1", "a1", 1'000'000LL, 2'000'000LL, "", "", "clip_a.mp4"},
        {"c2", "a2", 4'000'000LL, 3'000'000LL, "", "", "clip_b.mp4"},
    };
    double media_sec = -1.0;
    REQUIRE(resolve_video_path_for_time(vtp, 0.5, &media_sec).empty());
    REQUIRE(resolve_video_path_for_time(vtp, 1.5, &media_sec) == "clip_a.mp4");
    REQUIRE_NEAR(media_sec, 0.5, 1e-6);
    REQUIRE(resolve_video_path_for_time(vtp, 5.25, &media_sec) == "clip_b.mp4");
    REQUIRE_NEAR(media_sec, 1.25, 1e-6);

    /* Multi-stage Firework (Opening-Burst rise + spherical burst w/ drag & 2-seg curved trails) + Laser origin haze */
    const fs::path opening_burst_path = fs::path(__FILE__).parent_path().parent_path().parent_path().parent_path() /
        ".research_cache" / "firework-visual-import-01" / "opening-burst.e3d.json";
    if (fs::exists(opening_burst_path)) {
        std::ifstream f_in(opening_burst_path, std::ios::binary);
        std::string pkg_text((std::istreambuf_iterator<char>(f_in)), std::istreambuf_iterator<char>());
        const std::string pkg_sha = sha256_hex(reinterpret_cast<const uint8_t*>(pkg_text.data()), pkg_text.size());
        nlohmann::json pvs = {
            {"version", 1}, {"token", "fw-test"}, {"programmeId", "p1"}, {"revision", 1},
            {"assets", {{{"id", "ob"}, {"kind", "firework"}, {"format", "e3d.visual"}, {"sha256", pkg_sha}, {"package", pkg_text}}}},
            {"tracks", {{{"id", "t1"}, {"kind", "firework"}, {"clips", {{{"assetId", "ob"}, {"startUs", 0}, {"durationUs", 15'000'000}}}}}}},
            {"bindings", {{{"trackId", "t1"}, {"pose", {{"position", {0, 0, 0}}, {"rotationDeg", {0, 0, 0}}, {"scale", 1.0}}},
                           {"extras", {{"brightness", 1.5}, {"drag", 1.35}, {"glitter", true}}}}}}
        };
        auto sources = ProgrammeVisualSourcesV2::parse(pvs, std::stop_token{});
        sources->sample(0.78); /* Active comet rise phase */
        REQUIRE(sources->firework_points().size() >= 20);
        sources->sample(1.48); /* Active spherical bursts phase with 2-segment curved HDR trails */
        REQUIRE(sources->firework_points().size() >= 1000);
    }

    /* FBX External Relative Texture loading check (ufbx + WIC relative path resolution) */
    {
        const auto serial = std::chrono::steady_clock::now().time_since_epoch().count();
        const fs::path fbx_dir = fs::temp_directory_path() / ("qascade-fbx-reltex-" + std::to_string(serial));
        fs::create_directories(fbx_dir / "textures");
        /* Minimal valid 2x2 uncompressed 24-bit BMP (file size = 54 + 16 = 70 bytes, row padded to 8 bytes) */
        static const uint8_t kBmp2x2[] = {
            0x42,0x4D, 0x46,0x00,0x00,0x00, 0x00,0x00, 0x00,0x00, 0x36,0x00,0x00,0x00,
            0x28,0x00,0x00,0x00, 0x02,0x00,0x00,0x00, 0x02,0x00,0x00,0x00, 0x01,0x00, 0x18,0x00,
            0x00,0x00,0x00,0x00, 0x10,0x00,0x00,0x00, 0x13,0x0B,0x00,0x00, 0x13,0x0B,0x00,0x00,
            0x00,0x00,0x00,0x00, 0x00,0x00,0x00,0x00,
            0x20,0xD0,0xFF, 0xFF,0x80,0x20, 0x00,0x00,
            0xFF,0x40,0x20, 0x40,0xFF,0x80, 0x00,0x00
        };
        {
            std::ofstream tp(fbx_dir / "textures" / "crate_ext.bmp", std::ios::binary);
            tp.write(reinterpret_cast<const char*>(kBmp2x2), sizeof(kBmp2x2));
        }
        const fs::path fbx_path = fbx_dir / "textured_quad.fbx";
        {
            std::ofstream fp(fbx_path, std::ios::binary);
            fp << "; FBX 7.3.0 project file\n"
               << "FBXHeaderExtension:  {\n\tFBXHeaderVersion: 1003\n\tFBXVersion: 7300\n}\n"
               << "GlobalSettings:  {\n\tVersion: 1000\n\tProperties70:  {\n\t\tP: \"UpAxis\", \"int\", \"Integer\", \"\",1\n\t}\n}\n"
               << "Objects:  {\n"
               << "\tGeometry: 1001, \"Geometry::Quad\", \"Mesh\" {\n"
               << "\t\tVertices: *12 {\n\t\t\ta: -1,0,0,1,0,0,1,2,0,-1,2,0\n\t\t}\n"
               << "\t\tPolygonVertexIndex: *4 {\n\t\t\ta: 0,1,2,-4\n\t\t}\n"
               << "\t\tLayerElementUV: 0 {\n\t\t\tVersion: 101\n\t\t\tMappingInformationType: \"ByVertice\"\n\t\t\tReferenceInformationType: \"Direct\"\n\t\t\tUV: *8 {\n\t\t\t\ta: 0,0,1,0,1,1,0,1\n\t\t\t}\n\t\t}\n"
               << "\t}\n"
               << "\tModel: 2001, \"Model::Quad\", \"Mesh\" {\n\t\tVersion: 232\n\t}\n"
               << "\tMaterial: 3001, \"Material::CrateMat\", \"\" {\n\t\tVersion: 102\n\t\tShadingModel: \"phong\"\n\t}\n"
               << "\tTexture: 6001, \"Texture::CrateTex\", \"\" {\n\t\tType: \"TextureVideoClip\"\n\t\tVersion: 202\n\t\tRelativeFilename: \"textures/crate_ext.bmp\"\n\t}\n"
               << "}\n"
               << "Connections:  {\n"
               << "\tC: \"OO\",2001,0\n\tC: \"OO\",1001,2001\n\tC: \"OO\",3001,2001\n"
               << "\tC: \"OP\",6001,3001,\"DiffuseColor\"\n"
               << "}\n";
        }
        const auto u8s = fbx_path.u8string();
        const std::string fbx_url(reinterpret_cast<const char*>(u8s.data()), u8s.size());
        SceneAssetManager fbx_mgr;
        fbx_mgr.sync_rows(nlohmann::json::array({{{"id", "fbx_ext"}, {"format", "fbx"}, {"url", fbx_url}}}), false);
        std::error_code ec;
        fs::remove_all(fbx_dir, ec);
        const auto* loaded = fbx_mgr.find("fbx_ext");
        REQUIRE(loaded && loaded->loaded && loaded->geometry);
        REQUIRE(!loaded->geometry->textures.empty());
        REQUIRE(loaded->geometry->textures[0].width == 2 && loaded->geometry->textures[0].height == 2);
    }
}

static void test_sprint4_visuals_and_upsert() {
    // 1. Quadcopter airframe mesh + Commercial LED mesh wall
    std::vector<PbrVertex> qv;
    std::vector<uint32_t> qi;
    build_quadcopter_airframe_mesh(qv, qi);
    REQUIRE(!qv.empty() && !qi.empty());
    bool has_led_dome = false, has_rotor_disc = false;
    for (const auto& v : qv) {
        if (v.uv[0] >= 1.5f) has_led_dome = true;
        if (v.uv[1] >= 1.5f) has_rotor_disc = true;
    }
    REQUIRE(has_led_dome && has_rotor_disc);

    std::vector<PbrVertex> wv;
    std::vector<uint32_t> wi;
    build_commercial_led_wall_pbr(10.0f, 5.0f, wv, wi);
    REQUIRE(wv.size() == 4u && wi.size() == 6u);

    // 2. Lens-shifted projector matrix differs from centered matrix
    const glm::mat4 m_center = compute_projector_world_to_clip({0, 2, 10}, {0, 0, 0}, 45.0f, 16.0f / 9.0f, 0.2f, 40.0f);
    const glm::mat4 m_shift = compute_projector_world_to_clip({0, 2, 10}, {0, 0, 0}, 45.0f, 16.0f / 9.0f, 0.2f, 40.0f, 0.25f, -0.15f);
    REQUIRE(std::abs(m_shift[2][0] - m_center[2][0]) > 0.4f);

    // 3. Waterscreen particle count
    const uint32_t ws_cnt = water_particle_count(
        {WaterParticleKind::waterscreen, 10.0, 280.0, 0.2, 0.12}, 48u, 1.0, 3.0, 0.0);
    REQUIRE(ws_cnt >= 2400u && ws_cnt <= 9600u);

    // 4. ProgrammeVisualSourcesV2: yaw/banking drone airframe + 39-pattern firework (smoke + flash) + multi-color surface laser
    const nlohmann::json pkg_doc{
        {"format", "e3d.visual"}, {"version", "1.0"}, {"timebase", 60}, {"duration", 600},
        {"coordinates", "RH_Y_UP_METERS"}, {"color", "LINEAR_BT709"},
        {"textures", nlohmann::json::array()}, {"surfaces", nlohmann::json::array()},
        {"tracks", {
            {
                {"id", "d1"}, {"kind", "drone"}, {"interpolation", "LINEAR"}, {"radius", 0.35},
                {"keys", {
                    {{"tick", 0}, {"position", {0.0, 10.0, 0.0}}, {"emission", {0.2, 0.8, 1.0}}, {"yaw", 0.5}},
                    {{"tick", 60}, {"position", {6.0, 10.0, 2.0}}, {"emission", {0.2, 0.8, 1.0}}, {"yaw", 0.8}},
                }}
            },
            {
                {"id", "l1"}, {"kind", "laser"}, {"radius", 0.03},
                {"frames", {{
                    {"tick", 0},
                    {"points", {
                        {{"position", {-4.0, 4.0, -5.0}}, {"emission", {1.0, 0.1, 0.1}}, {"blank", false}},
                        {{"position", { 4.0, 4.0, -5.0}}, {"emission", {0.1, 0.4, 1.0}}, {"blank", false}},
                    }}
                }}}
            },
            {
                {"id", "fw_trk"}, {"kind", "firework_visual"},
                {"events", {
                    {{"id", "fw1"}, {"start", 0}, {"duration", 180},
                     {"origin", {0.0, 28.0, 0.0}}, {"velocity", {0.0, 4.0, 0.0}}, {"acceleration", {0.0, -9.81, 0.0}},
                     {"emission", {1.0, 0.8, 0.2}}, {"color_end", {0.2, 0.5, 1.0}},
                     {"pattern", "crossette"}, {"count", 36}, {"spread", 14.0},
                     {"radius", 0.15}, {"trail_seconds", 0.35}, {"seed", 101},
                     {"smoke_density", 0.6}, {"flash_intensity", 1.2}},
                    {{"id", "fw2"}, {"start", 0}, {"duration", 120},
                     {"origin", {8.0, 24.0, 0.0}}, {"velocity", {0.0, 3.0, 0.0}}, {"acceleration", {0.0, -9.81, 0.0}},
                     {"emission", {1.0, 0.2, 0.5}},
                     {"pattern", "pattern_heart"}, {"count", 40}, {"spread", 10.0},
                     {"radius", 0.12}, {"trail_seconds", 0.30}, {"seed", 202}}
                }}
            }
        }}
    };
    const std::string pkg_str = pkg_doc.dump();
    const std::string pkg_sha = sha256_hex(reinterpret_cast<const uint8_t*>(pkg_str.data()), pkg_str.size());
    const nlohmann::json manifest{
        {"version", 1}, {"token", "tok_s4"}, {"programmeId", "p1"}, {"revision", 1},
        {"assets", {
            {{"id", "pkg_d"}, {"kind", "drone"}, {"format", "e3d.visual"}, {"sha256", pkg_sha}, {"package", pkg_str}},
            {{"id", "pkg_l"}, {"kind", "laser"}, {"format", "e3d.visual"}, {"sha256", pkg_sha}, {"package", pkg_str}},
            {{"id", "pkg_f"}, {"kind", "firework"}, {"format", "e3d.visual"}, {"sha256", pkg_sha}, {"package", pkg_str}},
        }},
        {"tracks", {
            {{"id", "td"}, {"kind", "drone"}, {"clips", {{{"assetId", "pkg_d"}, {"startUs", 0}, {"durationUs", 5'000'000}}}}},
            {{"id", "tl"}, {"kind", "laser"}, {"clips", {{{"assetId", "pkg_l"}, {"startUs", 0}, {"durationUs", 5'000'000}}}}},
            {{"id", "tf"}, {"kind", "firework"}, {"clips", {{{"assetId", "pkg_f"}, {"startUs", 0}, {"durationUs", 5'000'000}}}}},
        }},
        {"bindings", {
            {{"trackId", "td"}, {"pose", {{"position", {0,0,0}}, {"rotationDeg", {0,0,0}}, {"scale", 1.0}}}, {"extras", {{"drone_trail", 1.0}}}},
            {{"trackId", "tl"}, {"pose", {{"position", {0,0,0}}, {"rotationDeg", {0,0,0}}, {"scale", 1.0}}},
             {"extras", {{"surface_project", true}, {"aperture_flare", 1.2}, {"beam_haze", 0.5}}}},
            {{"trackId", "tf"}, {"pose", {{"position", {0,0,0}}, {"rotationDeg", {0,0,0}}, {"scale", 1.0}}}},
        }}
    };
    std::stop_source ss;
    auto pvs = ProgrammeVisualSourcesV2::parse(manifest, ss.get_token());
    REQUIRE(pvs != nullptr);
    pvs->sample(0.2);
    REQUIRE(pvs->drone_points().size() == 1u);
    REQUIRE(pvs->drone_airframes().size() == 1u);
    REQUIRE(!pvs->firework_smoke().empty());
    REQUIRE(!pvs->firework_flash_lights().empty());
    REQUIRE(pvs->laser_apertures().size() == 1u);
    REQUIRE(pvs->laser_surface_rays().size() == 1u);
    REQUIRE(pvs->laser_surface_rays()[0].has_color_end);
    pvs->sample(1.5);
    REQUIRE(pvs->firework_points().size() > 80u);

    // 5. Incremental single-fixture upsert
    RigState rig;
    REQUIRE(rig.load_from_json({{"universes", {1}}, {"fixtures", nlohmann::json::array()}}, {1}));
    size_t idx = 999;
    REQUIRE(rig.upsert_fixture({{"id", "ws_1"}, {"universe", 1}, {"anchor", {1.0, 0.0, 2.0}},
                                {"water", {{"role", "waterscreen"}, {"height", 10.0}}}}, idx));
    REQUIRE(idx == 0 && rig.fixtures.size() == 1u);
    REQUIRE(rig.fixtures[0].water_spec.role == "waterscreen");

    // 6. Render mode trifecta serialization & aliases (#286/#289)
    EnvironmentState env_modes;
    REQUIRE(env_modes.render_mode == 0);
    env_modes.apply_json({{"render_mode", "stylized_2d_graphic"}});
    REQUIRE(env_modes.render_mode == 1);
    REQUIRE(env_modes.to_json()["render_mode"] == "stylized_2d_graphic");
    env_modes.apply_json({{"mode", "anime_genshin"}});
    REQUIRE(env_modes.render_mode == 2);
    REQUIRE(env_modes.to_json()["render_mode"] == "anime_genshin");
    env_modes.apply_json({{"renderMode", 0}});
    REQUIRE(env_modes.render_mode == 0);

    // 7. Auto-semantic surface classifier (#302)
    REQUIRE(classify_surface_semantic("water", glm::vec3(0.0f), 0.0f, 1.0f, SceneAlphaMode::Opaque) == SurfaceSemantic::Water);
    REQUIRE(classify_surface_semantic("pool_inlay", glm::vec3(0.0f), 0.0f, 1.0f, SceneAlphaMode::Opaque) == SurfaceSemantic::Standard);
    REQUIRE(classify_surface_semantic("R288_Architectural_PierLamp_Core", glm::vec3(0.0f), 0.0f, 1.0f, SceneAlphaMode::Opaque) == SurfaceSemantic::Lamp);
    REQUIRE(classify_surface_semantic("Glass_Windows_Only_SetEmissive", glm::vec3(0.0f), 0.0f, 1.0f, SceneAlphaMode::Opaque) == SurfaceSemantic::Window);
}

static void test_v2_hydraulics_camera_and_spatial_overrides() {
    /* 1. Multi-hop hydraulic pressure DAG (pump -> manifold -> valve -> nozzle + pipe_loss + check_valve_decay) */
    const nlohmann::json rig_json = {
        {"universes", {1}},
        {"fixtures", {
            {{"id", "p1"}, {"universe", 1}, {"channels", {{0, -1, "pump"}}}},
            {{"id", "p2"}, {"universe", 1}, {"channels", {{1, -1, "pump"}}}},
            {{"id", "manifold"}, {"universe", 1}, {"water_inputs", {"p1", "p2"}},
             {"channels", {{2, -1, "valve"}}}, {"water", {{"role", "jet"}, {"height", 5.0}, {"valve", "valve"}}}},
            {{"id", "nozzle"}, {"universe", 1}, {"water_input", "manifold"}, {"pipe_loss", 0.1},
             {"check_valve_decay", 0.5}, {"move_in_dry", true},
             {"channels", {{3, -1, "valve"}, {4, -1, "motor_x"}}},
             {"joints", {{{"kind", "motor_x"}, {"role", "rotate"}, {"axis", {1, 0, 0}}, {"min", -45}, {"max", 45}, {"speed", 90}}}},
             {"water", {{"role", "jet"}, {"height", 8.0}, {"valve", "valve"}}}},
            {{"id", "lamp_alc"}, {"universe", 1}, {"anchor", {2.0, 0.0, 0.0}},
             {"alc", {{"enabled", true}, {"target", "nozzle"}, {"gain", 1.0}}},
             {"channels", {{5, -1, "dimmer"}}},
             {"joints", {{{"kind", "motor_x"}, {"role", "rotate"}, {"axis", {1, 0, 0}}, {"min", -60}, {"max", 80}, {"speed", 180}}}}},
        }}
    };
    RigState rig;
    REQUIRE(rig.load_from_json(rig_json, {1}));
    REQUIRE(rig.has_multi_hop_hydraulics);
    std::array<uint8_t, 512> dmx{};
    dmx[0] = 255; dmx[1] = 0; dmx[2] = 255; dmx[3] = 255; dmx[4] = 255;
    rig.decode_targets(dmx.data(), dmx.size());
    REQUIRE_NEAR(rig.fixtures[2].water, 1.0f, 1e-4f);
    REQUIRE_NEAR(rig.fixtures[3].water, 0.9f, 1e-4f);
    /* Check-valve pressure holds partial pressure on sudden pump cutoff */
    dmx[0] = 0;
    rig.decode_targets(dmx.data(), dmx.size());
    REQUIRE_NEAR(rig.fixtures[3].water, 0.45f, 1e-4f);
    /* Live ALC 2.0 tracks active nozzle apex at runtime without ImGuizmo interference */
    REQUIRE(rig.advance_motion(0.25f, false));
    REQUIRE(rig.fixtures[4].current_angles_rad.at("motor_x") > 0.15f);

    /* 2. Camera roll_radians, Walk/Fly navigation, water clearance & AABB depth-sorted click-cycling */
    CameraNavigator nav;
    nav.state.target = glm::vec3(0.0f, 1.0f, 0.0f);
    nav.state.distance = 12.0f;
    nav.state.yaw_radians = 0.0f;
    nav.state.pitch_radians = 0.15f;
    nav.state.roll_radians = 0.25f;
    const auto cam_j = nav.camera_to_json();
    REQUIRE_NEAR(cam_j["roll_radians"].get<float>(), 0.25f, 1e-5f);
    REQUIRE_NEAR(nav.state.right().y, std::sin(0.25f) * std::cos(0.15f), 0.05f);
    nav.set_walk_fly(true);
    nav.set_walk_key(CameraNavigator::kWalkForward, true);
    const glm::vec3 eye_before = nav.state.eye();
    REQUIRE(nav.step(0.1f));
    REQUIRE(nav.state.eye().z < eye_before.z - 0.1f);
    nav.set_walk_fly(false);
    nav.set_water_clearance(true, 1.0f, false);
    nav.state.target = glm::vec3(0.0f, 0.2f, 0.0f);
    nav.state.pitch_radians = -0.3f;
    nav.step(0.05f);
    REQUIRE(nav.state.eye().y >= 1.14f);

    /* Depth-sorted click-cycling returns both overlapping fixtures near-to-far */
    RigState pick_rig;
    REQUIRE(pick_rig.load_from_json({
        {"universes", {1}},
        {"fixtures", {
            {{"id", "far_f"}, {"universe", 1}, {"anchor", {0.0, 0.0, -3.0}}},
            {{"id", "near_f"}, {"universe", 1}, {"anchor", {0.0, 0.0, 3.0}}},
        }}
    }, {1}));
    CameraNavigator pnav;
    pnav.state.target = glm::vec3(0.0f, 0.0f, 0.0f);
    pnav.state.distance = 12.0f;
    pnav.state.yaw_radians = 0.0f;
    pnav.state.pitch_radians = 0.0f;
    DeviceModelLibrary empty_models;
    const auto stack = pnav.pick_fixtures_depth_sorted(320.0f, 180.0f, 640.0f, 360.0f, false, pick_rig, empty_models);
    REQUIRE(stack.size() == 2u && stack[0] == "near_f" && stack[1] == "far_f");
}

static void test_descriptor_heap_exhaustion() {
    Dx12Device dev;
    std::string err;
    REQUIRE(dev.initialize(true, false, err));

    // Shader-visible CBV/SRV/UAV heap exhaustion must return empty handle {} instead of aliasing slot capacity-1.
    {
        DescriptorHeapAllocator alloc;
        REQUIRE(alloc.init(dev.device(), D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV, 4, true));
        std::array<DescriptorHandle, 4> handles{};
        for (uint32_t i = 0; i < 4; ++i) {
            handles[i] = alloc.allocate();
            REQUIRE(handles[i].cpu.ptr != 0);
            REQUIRE(handles[i].gpu.ptr != 0);
            REQUIRE(handles[i].index == i);
            if (i > 0) {
                REQUIRE(handles[i].cpu.ptr != handles[i - 1].cpu.ptr);
                REQUIRE(handles[i].gpu.ptr != handles[i - 1].gpu.ptr);
            }
        }
        REQUIRE(alloc.used() == 4);

        const auto over1 = alloc.allocate();
        const auto over2 = alloc.allocate();
        REQUIRE(over1.cpu.ptr == 0 && over1.gpu.ptr == 0 && over1.index == 0);
        REQUIRE(over2.cpu.ptr == 0 && over2.gpu.ptr == 0 && over2.index == 0);
        REQUIRE(over1.cpu.ptr != handles[3].cpu.ptr);
        REQUIRE(alloc.used() == 4);

        const auto oob = alloc.at(4);
        REQUIRE(oob.cpu.ptr == 0 && oob.gpu.ptr == 0);

        alloc.reset();
        REQUIRE(alloc.used() == 0);
        const auto reused = alloc.allocate();
        REQUIRE(reused.cpu.ptr == handles[0].cpu.ptr && reused.gpu.ptr == handles[0].gpu.ptr);

        alloc.shutdown();
        REQUIRE(alloc.capacity() == 0 && alloc.used() == 0 && alloc.heap() == nullptr);
        const auto after_shutdown = alloc.allocate();
        REQUIRE(after_shutdown.cpu.ptr == 0 && after_shutdown.gpu.ptr == 0);
    }

    // Non-shader-visible RTV heap exhaustion must also return empty handle {}.
    {
        DescriptorHeapAllocator rtv_alloc;
        REQUIRE(rtv_alloc.init(dev.device(), D3D12_DESCRIPTOR_HEAP_TYPE_RTV, 2, false));
        const auto r0 = rtv_alloc.allocate();
        const auto r1 = rtv_alloc.allocate();
        const auto r2 = rtv_alloc.allocate();
        REQUIRE(r0.cpu.ptr != 0 && r0.gpu.ptr == 0);
        REQUIRE(r1.cpu.ptr != 0 && r1.cpu.ptr != r0.cpu.ptr);
        REQUIRE(r2.cpu.ptr == 0 && r2.gpu.ptr == 0);
        rtv_alloc.shutdown();
    }

    dev.shutdown();
}

static void test_show_package_utf8_chinese_asset_path() {
    const auto serial = std::chrono::steady_clock::now().time_since_epoch().count();
    const std::filesystem::path root =
        std::filesystem::temp_directory_path() / ("wubaiji-utf8-pkg-" + std::to_string(serial));
    const std::u8string rel_u8 = u8"贴图/雾白纪_纹理.png";
    const std::string rel_utf8(reinterpret_cast<const char*>(rel_u8.data()), rel_u8.size());
    const std::filesystem::path asset_path = root / path_from_utf8(rel_utf8);

    std::error_code ec;
    REQUIRE(std::filesystem::create_directories(asset_path.parent_path(), ec) && !ec);
    const std::vector<uint8_t> expected_bytes = {0x89, 'P', 'N', 'G', 0x0D, 0x0A, 0x1A, 0x0A, 0x42, 0x57};
    {
        std::ofstream out(asset_path, std::ios::binary);
        out.write(reinterpret_cast<const char*>(expected_bytes.data()),
                  static_cast<std::streamsize>(expected_bytes.size()));
        REQUIRE(out.good());
    }

    const nlohmann::json doc = {
        {"format", "e3d.visual"},
        {"version", "1.0"},
        {"timebase", 60},
        {"duration", 120},
        {"coordinates", "RH_Y_UP_METERS"},
        {"color", "LINEAR_BT709"},
        {"tracks", nlohmann::json::array()},
        {"textures", {{
            {"id", "tex_zh"},
            {"path", rel_utf8},
            {"role", "base_color"},
            {"color_space", "SRGB"},
        }}},
        {"surfaces", {{
            {"id", "surf_zh"},
            {"texture", "tex_zh"},
            {"projection", "plane_xz"},
            {"origin", {0.0, 0.0, 0.0}},
            {"extent", {4.0, 1.0, 4.0}},
            {"wetness_response", 0.25},
        }}},
    };
    const auto pkg = e3d::formats::parse(doc.dump(), root);
    REQUIRE(pkg != nullptr);
    REQUIRE(pkg->textures().size() == 1);
    REQUIRE(pkg->textures()[0].path == rel_utf8);
    REQUIRE(pkg->textures()[0].bytes == expected_bytes);

    // Path traversal with UTF-8 Chinese segments must still be rejected.
    nlohmann::json bad_doc = doc;
    bad_doc["textures"][0]["path"] = std::string("../") + rel_utf8;
    bool threw_traversal = false;
    try {
        (void)e3d::formats::parse(bad_doc.dump(), root);
    } catch (const std::runtime_error&) {
        threw_traversal = true;
    }
    REQUIRE(threw_traversal);

    std::filesystem::remove_all(root, ec);
}

static void test_environment_to_json_and_xess_oss_defaults() {
    // BUG-DX12-06: EnvironmentState::to_json() must preserve lighting_policy & weather_keys across apply_json()
    EnvironmentState env;
    env.lighting_policy.enabled = true;
    env.lighting_policy.integrated_lamps = true;
    env.lighting_policy.lamp_intensity = 33.5f;
    env.lighting_policy.range_m = 28.0f;
    env.lighting_policy.inner_degrees = 18.0f;
    env.lighting_policy.outer_degrees = 52.0f;
    env.lighting_policy.night_lamp_only = true;
    WeatherKey wk;
    wk.time_seconds = 9.25;
    wk.state.wind_m_s = glm::vec3(1.5f, 0.0f, -2.5f);
    wk.state.rain_mm_h = 7.5f;
    wk.state.cloud_cover = 0.72f;
    env.weather_keys.push_back(wk);

    const auto dumped = env.to_json();
    REQUIRE(dumped.contains("lighting_policy") && dumped["lighting_policy"].is_object());
    REQUIRE(dumped["lighting_policy"]["enabled"].get<bool>() == true);
    REQUIRE(dumped["lighting_policy"]["night_lamp_only"].get<bool>() == true);
    REQUIRE_NEAR(dumped["lighting_policy"]["lamp_intensity"].get<float>(), 33.5f, 1e-4f);
    REQUIRE(dumped.contains("weather_keys") && dumped["weather_keys"].is_array() && dumped["weather_keys"].size() == 1u);

    EnvironmentState restored;
    restored.apply_json(dumped);
    REQUIRE(restored.lighting_policy.enabled == true);
    REQUIRE(restored.lighting_policy.night_lamp_only == true);
    REQUIRE_NEAR(restored.lighting_policy.lamp_intensity, 33.5f, 1e-4f);
    REQUIRE(restored.weather_keys.size() == 1u);
    REQUIRE_NEAR(restored.weather_keys[0].time_seconds, 9.25, 1e-6);
    REQUIRE_NEAR(restored.weather_keys[0].state.cloud_cover, 0.72f, 1e-4f);

    // BUG-DX12-13: WUBAIJI_HAS_XESS3_SDK=0 must report max_supported_interpolations == 0 by default (1 if FSR3 loaded)
    B390FrameGenSuite suite;
    const auto j0 = suite.to_json();
#if WUBAIJI_HAS_XESS3_SDK
    REQUIRE(j0["max_supported_interpolations"].get<uint32_t>() == 3u);
#else
    REQUIRE(j0["max_supported_interpolations"].get<uint32_t>() == 0u);
    const auto fsr_dll = std::filesystem::current_path() / "resources" / "engine3d" / "fsr3" / "amd_fidelityfx_dx12.dll";
    if (std::filesystem::exists(fsr_dll)) {
        std::string err;
        REQUIRE(suite.load_fsr3_preview_runtime(fsr_dll, err));
        REQUIRE(suite.to_json()["max_supported_interpolations"].get<uint32_t>() == 1u);
        REQUIRE(suite.to_json()["dll_status"]["fsr3_fg"].get<bool>() == true);
    }
#endif
}

int main() {
    test_sun_shadow();
    test_environment_to_json_and_xess_oss_defaults();
    test_descriptor_heap_exhaustion();
    test_show_package_utf8_chinese_asset_path();
    test_sprint4_visuals_and_upsert();
    test_v2_hydraulics_camera_and_spatial_overrides();
    test_imported_light_bulk_order();
    test_first_fixture_spot_pool();
    test_look_parity();
    test_environment_art_controls();
    test_imported_gltf_default_scene();
    test_imported_scene_lod_keeps_surface();
    test_imported_gltf_primitive_materials();
    test_imported_gltf_mirrored_winding_and_material_modes();
    test_milestone2_assets_and_media_visuals();
    test_authored_lamp_pose_and_head_color(false);
    test_authored_lamp_pose_and_head_color(true);
    test_dmx_decode_and_motors();
    test_dmx_decode_universe_cache();
    test_render_clock_advances_rotation_and_lift_between_dmx_samples();
    test_water_controls_commit_births_at_the_sample_time();
    test_pbr_light_bounds();
    test_pbr_light_blocks();
    test_pbr_light_grid();
    test_r11_r12_fov_and_omni_culling();
    test_gpu_water_population_and_phase_ranges();
    test_navigation_and_cad();
    test_intel_b390_profile_and_avx2();
    test_screensaver_and_authored_model();
    test_screensaver_deadline_and_visual_motor_handoff();
    test_authored_airburst_cap_geometry();
    test_authored_flame_and_mist_puffs();
    test_wave2_perf_and_physics_parity();
    test_timed_water_controls_between_displays();
    test_precipitation_parity();
    std::printf("test_dx12_core_cpu: ALL PASSED\n");
    return 0;
}
