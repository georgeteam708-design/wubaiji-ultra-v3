#pragma once

#include "core/math_types.hpp"
#include "scene/model_loader.hpp"
#include "scene/scene_asset_mips.hpp"
#include <glm/gtc/quaternion.hpp>
#include <nlohmann/json.hpp>

#include <cstdint>
#include <functional>
#include <memory>
#include <string>
#include <unordered_map>
#include <vector>

namespace e3d::dx12 {

enum class ImportedLightKind : uint8_t { Point = 0, Spot = 1, Directional = 2 };

struct ImportedLightSource {
    glm::vec3 local_pos{0.0f};
    glm::vec3 local_dir{0.0f, -1.0f, 0.0f};
    glm::vec3 color{1.0f};
    float intensity = 1.0f;
    float range = 20.0f;
    bool directional = false;
    ImportedLightKind kind = ImportedLightKind::Point;
    float spot_inner_cos = -2.0f;
    float spot_outer_cos = -2.0f;
};

bool decode_image_wic_rgba8(const uint8_t* encoded, size_t encoded_size,
                            uint32_t max_dim, DecodedSceneTexture& out_tex);

enum class SceneAlphaMode : uint8_t { Opaque = 0, Mask = 1, Blend = 2 };

enum class SurfaceSemantic : uint8_t {
    Standard = 0,
    Water = 1,
    Lamp = 2,
    Window = 3,
    Glass = 4,
    Metal = 5,
    Snow = 6,
};

struct SurfaceOverride {
    bool has_visible = false;
    bool visible = true;
    bool has_semantic = false;
    SurfaceSemantic semantic = SurfaceSemantic::Standard;
    bool has_emissive_gain = false;
    float emissive_gain = 1.0f;
    bool has_emissive_color = false;
    glm::vec3 emissive_color{1.0f};
    bool has_auto_light = false;
    bool auto_light = true;
    bool has_water_wave_scale = false;
    float water_wave_scale = 1.0f;
    bool has_roughness = false;
    float roughness = -1.0f;
    bool has_metallic = false;
    float metallic = -1.0f;
    bool has_opacity = false;
    float opacity = 1.0f;
};

SurfaceSemantic classify_surface_semantic(const std::string& material_name, const glm::vec3& emissive,
                                          float metallic, float base_alpha, SceneAlphaMode alpha_mode);
SurfaceSemantic parse_surface_semantic(const std::string& label);
void extract_submesh_light_centroids(struct ImportedSceneSubMesh& sm, float cell_m = 8.0f, size_t max_lights = 18);

struct ImportedSceneSubMesh {
    std::vector<PbrVertex> vertices;
    std::vector<uint32_t> indices;
    int material_index = -1;
    std::string material_name;
    SurfaceSemantic semantic = SurfaceSemantic::Standard;
    glm::vec3 base_color_hint{1.0f};
    std::vector<glm::vec3> auto_light_centroids;
    int texture_index = -1; /* index into SceneAssetGeometry::textures (-1 = untextured) */
    int normal_texture_index = -1; /* tangent-space normal map index (-1 = geometric normal) */
    int orm_texture_index = -1; /* linear: occlusion (R), roughness (G), metallic (B) */
    float occlusion_strength = 0.0f;
    bool has_metallic_roughness_map = false;
    glm::vec3 emissive_radiance{0.0f}; /* Linear, including the material's emissive strength. */
    bool double_sided = false;
    SceneAlphaMode alpha_mode = SceneAlphaMode::Opaque;
    float alpha_cutoff = 0.5f;
    float base_alpha = 1.0f;
    uint32_t gpu_mesh_id = 0;
    AABB lod_bounds;
    std::vector<ModelLodLevel> lod_levels; /* Optional indices sharing the full source vertex buffer. */
};

struct SceneAnimNode {
    int parent = -1;
    int light_index = -1;
    glm::vec3 light_local_dir{0.0f, 0.0f, -1.0f};
    glm::vec3 t{0.0f};
    glm::quat r{1.0f, 0.0f, 0.0f, 0.0f};
    glm::vec3 s{1.0f};
    glm::mat4 static_local{1.0f};
    bool has_trs = true;
    std::vector<float> weights;
};

enum class SceneAnimPath : uint8_t { Translation, Rotation, Scale, Weights };
enum class SceneAnimInterp : uint8_t { Linear, Step, CubicSpline };

struct SceneAnimChannel {
    int node = -1;
    SceneAnimPath path = SceneAnimPath::Translation;
    SceneAnimInterp interp = SceneAnimInterp::Linear;
    uint32_t components = 3;
    std::vector<float> times;
    std::vector<float> values;
};

struct SceneAnimClip {
    std::string name;
    float duration = 0.0f;
    std::vector<SceneAnimChannel> channels;
};

struct SceneAnimSkin {
    std::vector<int> joints;
    std::vector<glm::mat4> inverse_bind;
};

struct SceneAnimPrim {
    size_t submesh_index = 0;
    uint32_t vertex_offset = 0;
    uint32_t vertex_count = 0;
    int node_index = -1;
    int skin_index = -1;
    std::vector<glm::vec3> rest_pos;
    std::vector<glm::vec3> rest_nrm;
    std::vector<glm::u16vec4> joints4;
    std::vector<glm::vec4> weights4;
    std::vector<std::vector<glm::vec3>> morph_pos;
    std::vector<std::vector<glm::vec3>> morph_nrm;
    std::vector<float> default_weights;
};

struct SceneAssetAnimationData {
    std::vector<SceneAnimNode> nodes;
    std::vector<SceneAnimSkin> skins;
    std::vector<SceneAnimClip> clips;
    std::vector<SceneAnimPrim> primitives;
    std::vector<ImportedLightSource> base_lights;
};

void build_scene_asset_lod(ImportedSceneSubMesh& mesh, const std::function<bool()>& cancelled = {});

struct SceneAssetGeometry {
    std::vector<ImportedSceneSubMesh> submeshes;
    std::vector<DecodedSceneTexture> textures;
    std::vector<ImportedLightSource> lights;
    std::shared_ptr<SceneAssetAnimationData> anim_data;
    AABB local_bounds;
    size_t total_triangles = 0;
    bool loaded = false;
    std::string error;
};

struct ImportedSceneAsset {
    std::string id;
    std::string name;
    std::string format; /* glb, gltf, obj, fbx */
    std::string url;
    std::string local_path;
    bool visible = true;
    bool locked = false;
    glm::vec3 position{0.0f};
    glm::vec3 rotation_deg{0.0f};
    float scale = 1.0f;
    float light_intensity_scale = 1.0f;
    bool lights_enabled = true;
    uint64_t palette_serial = 0;
    std::unordered_map<std::string, SurfaceOverride> surface_overrides;

    // World geometry surrounds the build area. Its AABB must never become a tool target.
    bool is_world_backdrop() const {
        return locked && (id == "wbj.world/tide" || id == "wbj.world/cloud" || id == "wbj.world/aurora" ||
                          id == "wbj.world/forest" || id == "wbj.world/ember");
    }
    bool interactive() const { return visible && !is_world_backdrop(); }

    const SurfaceOverride* find_surface_override(const ImportedSceneSubMesh& sm) const {
        if (surface_overrides.empty()) return nullptr;
        if (!sm.material_name.empty()) {
            if (auto it = surface_overrides.find(sm.material_name); it != surface_overrides.end()) return &it->second;
        }
        if (sm.material_index >= 0) {
            if (auto it = surface_overrides.find("mat:" + std::to_string(sm.material_index)); it != surface_overrides.end()) {
                return &it->second;
            }
        }
        return nullptr;
    }

    std::shared_ptr<SceneAssetGeometry> geometry;
    std::vector<ImportedSceneSubMesh> animated_submeshes;
    double animated_seconds_ = -1.0;
    uint64_t dynamic_revision_ = 0;
    std::vector<ImportedLightSource> lights;
    AABB local_bounds;
    AABB world_bounds;
    glm::mat4 world_matrix{1.0f};
    glm::mat4 prev_world_matrix{1.0f};
    bool loaded = false;
    bool awaiting_geometry = false;
    std::string error;

    const std::vector<ImportedSceneSubMesh>& render_submeshes() const {
        return !animated_submeshes.empty() ? animated_submeshes : geometry->submeshes;
    }
    void update_transform();
};

class SceneAssetManager {
public:
    SceneAssetManager();
    ~SceneAssetManager();
    void clear();
    void sync_rows(const nlohmann::json& rows_json, bool defer_geometry = false);
    bool poll_pending();
    bool update_animations(double show_seconds);
    void set_asset_pose(const std::string& id, const glm::vec3& position, const glm::vec3& rotation_deg);
    bool set_asset_scale(const std::string& id, float scale) {
        auto* a = find(id);
        if (!a || a->is_world_backdrop()) return false;
        a->scale = std::clamp(scale, 0.01f, 100.0f);
        a->update_transform();
        ++revision_;
        return true;
    }
    bool has_water_surface(float* out_mean_y = nullptr) const {
        bool found = false;
        double sum_y = 0.0;
        size_t cnt_y = 0;
        for (const auto& [_, asset] : entries_) {
            if (!asset.visible || !asset.loaded || !asset.geometry) continue;
            for (const auto& sm : asset.render_submeshes()) {
                const auto* sov = asset.find_surface_override(sm);
                if (sov && sov->has_visible && !sov->visible) continue;
                const SurfaceSemantic sem = (sov && sov->has_semantic) ? sov->semantic : sm.semantic;
                if (sem == SurfaceSemantic::Water) {
                    found = true;
                    if (sm.lod_bounds.valid()) {
                        const glm::vec3 wc = glm::vec3(asset.world_matrix * glm::vec4(sm.lod_bounds.center(), 1.0f));
                        sum_y += static_cast<double>(wc.y);
                        ++cnt_y;
                    }
                }
            }
        }
        if (found && out_mean_y && cnt_y > 0) *out_mean_y = static_cast<float>(sum_y / static_cast<double>(cnt_y));
        return found;
    }
    std::string pick(const Ray& ray, float max_distance = 5000.0f) const;
    const ImportedSceneAsset* find(const std::string& id) const;
    ImportedSceneAsset* find(const std::string& id);
    const ImportedSceneAsset* find_interactive(const std::string& id) const {
        const auto* asset = find(id);
        return asset && asset->interactive() ? asset : nullptr;
    }
    const std::unordered_map<std::string, ImportedSceneAsset>& entries() const { return entries_; }
    std::unordered_map<std::string, ImportedSceneAsset>& entries() { return entries_; }
    const std::vector<std::string>& palette_order() const { return palette_order_; }
    uint64_t revision() const { return revision_; }
    nlohmann::json inspect() const;

private:
    struct DecodeWorker;
    using CancelDecode = std::function<bool()>;
    std::shared_ptr<SceneAssetGeometry> load_geometry_cached(const std::string& format, const std::string& local_path);
    static std::shared_ptr<SceneAssetGeometry> decode_geometry(
        const std::string& format, const std::string& local_path, const CancelDecode& cancelled = {});
    static bool load_gltf(const std::string& local_path, SceneAssetGeometry& out, const CancelDecode& cancelled);
    static bool load_obj(const std::string& local_path, SceneAssetGeometry& out, const CancelDecode& cancelled);

    std::unordered_map<std::string, std::shared_ptr<SceneAssetGeometry>> geometry_cache_;
    std::unordered_map<std::string, ImportedSceneAsset> entries_;
    std::vector<std::string> palette_order_;
    uint64_t palette_serial_ = 0;
    uint64_t revision_ = 0;
    std::unique_ptr<DecodeWorker> decode_worker_;
};

} // namespace e3d::dx12
