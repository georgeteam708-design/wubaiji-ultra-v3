#pragma once

#include "core/math_types.hpp"
#include "dmx/nozzle_screensaver.hpp"
#include "dmx/rig_decoder.hpp"
#include <nlohmann/json.hpp>

#include <cstdint>
#include <memory>
#include <string>
#include <unordered_map>
#include <vector>

namespace e3d::dx12 {

struct PbrVertex {
    float pos[3];
    float normal[3];
    float color[3]; /* linear RGB */
    float metallic;
    float roughness;
    float uv[2];
};

struct ModelNodeDef {
    int id = 0;
    int parent_id = -1;
    std::string kind = "fixed"; /* fixed, revolute, prismatic, follow */
    glm::vec3 axis{0.0f, 1.0f, 0.0f};
    glm::vec3 pivot{0.0f};
    std::string semantic;
    int driver_id = -1;
    glm::vec3 rest_offset{0.0f};
};

struct ModelLodLevel {
    std::vector<uint32_t> indices;
    double error = 0.0;
    uint32_t gpu_mesh_id = 0;
};

struct ModelPartGroup {
    int node_id = 0;
    int lamp_index = -1; /* >=0 if optical lens part driven by lamp head index */
    std::vector<PbrVertex> vertices;
    std::vector<uint32_t> indices;
    float avg_metallic = 0.5f;
    float avg_roughness = 0.5f;
    AABB local_bounds;
    uint32_t gpu_mesh_id = 0; /* assigned by DX12 renderer when uploaded */
    glm::vec3 lod_center{0.0f};
    float lod_radius = 0.0f;
    std::vector<ModelLodLevel> lod_levels;
};

struct ModelOutletDef {
    bool valid = false;
    int node_id = 0;
    glm::vec3 position_bind{0.0f};
    glm::vec3 direction_bind{0.0f, 1.0f, 0.0f};
    glm::vec3 slot_axis_bind{1.0f, 0.0f, 0.0f};
    bool is_duckbill = false;
    bool is_phoenix = false;
    float radius_m = -1.0f;
};

struct AirburstCapPart {
    std::vector<PbrVertex> vertices;
    std::vector<uint32_t> indices;
    uint32_t gpu_mesh_id = 0;
    bool moving = false;
    bool unlit = false;
    bool clip_below_split = false;
};

struct AirburstCapSpec {
    bool valid = false;
    float split_y = 0.0f;
    float top_y = 0.0f;
    float cut_radius = 0.0f;
    float clip_reach = 0.0f;
    glm::vec3 pin_bind{0.0f};
    glm::vec3 axis_bind{0.0f, 0.0f, 1.0f};
    AABB stub;
    std::vector<int> cut_groups;
    std::vector<AirburstCapPart> parts;
};

struct ModelLampDef {
    int node_id = -1;
    size_t lamp_index = 0;
    glm::vec3 position_bind{0.0f};
    glm::vec3 direction_bind{0.0f};
    float radius = 0.0f;
    bool directional = false;
};

struct AuthoredModelAsset {
    std::string asset_id;
    std::string kind;
    std::string directory_path;
    std::string lod = "far";
    glm::vec3 anchor_bind{0.0f};
    std::vector<std::string> lamps;
    std::vector<ModelLampDef> lamp_poses;
    std::vector<ModelNodeDef> nodes_topo;
    std::unordered_map<int, size_t> node_id_to_topo;
    std::vector<ModelPartGroup> groups;
    ModelOutletDef outlet;
    std::vector<ModelOutletDef> outlets; /* All outlets (e.g. phoenix multi-hole fan bores) */
    AirburstCapSpec airburst_cap;
    bool airburst_cap_prepared = false;
    AABB bounds;
    bool casts_shadow = true;
    bool loaded = false;
};

AirburstCapSpec prepare_airburst_cap(const AuthoredModelAsset& asset);

struct WorldOutlet {
    glm::vec3 pos{0.0f};
    glm::vec3 dir{0.0f, 1.0f, 0.0f};
    glm::vec3 slot_axis{1.0f, 0.0f, 0.0f};
};

struct WorldLampPose {
    glm::vec3 position{0.0f};
    glm::vec3 direction{0.0f};
    size_t lamp_index = 0;
    float radius = 0.0f;
    bool directional = false;
};

struct ModelJointBinding {
    std::string rig_semantic;
    std::string source_semantic;
    float sign = 1.0f;
};

struct ModelInstanceRuntime {
    size_t fixture_index = 0;
    std::string asset_id;
    std::shared_ptr<AuthoredModelAsset> asset;
    float scale = 1.0f;
    bool display_leds_only = false;
    bool previous_pose_needs_sync = false;
    std::vector<ModelJointBinding> joints;
    std::vector<int> groups;
    std::vector<int> head_fixture_indices;

    glm::mat4 base_matrix{1.0f};
    std::vector<glm::mat4> node_deltas;
    std::vector<glm::mat4> prev_node_worlds;
    std::vector<glm::mat4> curr_node_worlds;
    glm::vec3 world_outlet_pos{0.0f};
    glm::vec3 world_outlet_dir{0.0f, 1.0f, 0.0f};
    glm::vec3 world_slot_axis{1.0f, 0.0f, 0.0f};
    std::vector<WorldOutlet> world_outlets;
    std::vector<WorldLampPose> world_lamps;
    AABB world_bounds;
    uint64_t pose_revision = 0;

    glm::vec3 lamp_color(const RigState& rig, size_t lamp_index) const;
};

/* Per-draw GPU instance record pushed to DX12 instanced PBR shader */
struct GpuPbrInstance {
    glm::mat4 world{1.0f};
    glm::mat4 prev_world{1.0f};
    glm::vec4 emissive_rgba{0.0f}; /* rgb = emissive linear color, a = signed intensity (negative for main view only) */
    glm::vec4 tint_flags{1.0f, 1.0f, 1.0f, 0.0f}; /* rgb = tint, a = selection highlight (0..1) */
    glm::vec4 airburst_stub_min_split{0.0f};
    glm::vec4 airburst_stub_max_radius{0.0f}; /* body radius, or -1 bore / -2 hinge / -3 pipe */
};

class ModelLodLibrary;

class DeviceModelLibrary {
public:
    void clear();
    void reuse_asset_cache(const DeviceModelLibrary& source, bool needs_airburst_cap);
    void reuse_requested_assets(const DeviceModelLibrary& source, const nlohmann::json& descriptions,
                                const std::string& resource_root, bool needs_airburst_cap);
    void reset_gpu_mesh_ids();
    bool load_from_rig_json(const nlohmann::json& models_json, RigState& rig,
                            const std::string& resource_root = {});
    bool attach_single_instance(const nlohmann::json& assets_json, const nlohmann::json& inst_json,
                                RigState& rig, size_t fixture_index, const std::string& resource_root = {});
    void update_poses(RigState& rig, const NozzleScreensaver& screensaver, bool force_all = false);

    const std::unordered_map<std::string, std::shared_ptr<AuthoredModelAsset>>& assets() const { return assets_; }
    const std::vector<ModelInstanceRuntime>& instances() const { return instances_; }
    std::vector<ModelInstanceRuntime>& instances() { return instances_; }
    uint64_t pose_revision() const { return pose_revision_; }
    uint64_t asset_revision() const { return asset_revision_; }

    /* Helper: convert file:///D:/... URL to native Windows path. */
    static std::string url_to_local_path(const std::string& url);

private:
    std::shared_ptr<AuthoredModelAsset> load_asset_cached(const std::string& asset_id, const nlohmann::json& desc,
                                                         const ModelLodLibrary& lod_library);
    static void compute_base_matrix(ModelInstanceRuntime& inst, const FixtureRuntime& f);

    std::unordered_map<std::string, std::shared_ptr<AuthoredModelAsset>> asset_cache_;
    std::unordered_map<std::string, std::shared_ptr<AuthoredModelAsset>> assets_;
    std::vector<ModelInstanceRuntime> instances_;
    std::string resource_root_;
    uint64_t pose_revision_ = 0;
    uint64_t asset_revision_ = 0;
};

/* Procedural fallback primitives (cylinder/nozzle/lamp/sphere/cube) when authored meshes aren't bound. */
void build_procedural_cylinder(std::vector<PbrVertex>& verts, std::vector<uint32_t>& indices, float radius, float height, int segments, const glm::vec3& color, float metallic, float roughness);
void build_procedural_box(std::vector<PbrVertex>& verts, std::vector<uint32_t>& indices, const glm::vec3& half_extents, const glm::vec3& color, float metallic, float roughness);

} // namespace e3d::dx12
