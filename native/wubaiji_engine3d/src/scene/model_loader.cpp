#include "scene/model_loader.hpp"
#include "scene/model_lod_sidecars.hpp"

#define STB_IMAGE_IMPLEMENTATION
#define STBI_NO_STDIO
#define STBI_ONLY_PNG
#include <stb_image.h>

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <unordered_set>

namespace fs = std::filesystem;

namespace e3d::dx12 {
namespace {

int hex_digit(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return 10 + (c - 'a');
    if (c >= 'A' && c <= 'F') return 10 + (c - 'A');
    return -1;
}

std::string percent_decode(const std::string& s) {
    std::string out;
    out.reserve(s.size());
    for (size_t i = 0; i < s.size(); ++i) {
        if (s[i] == '%' && i + 2 < s.size()) {
            const int hi = hex_digit(s[i + 1]);
            const int lo = hex_digit(s[i + 2]);
            if (hi >= 0 && lo >= 0) {
                out.push_back(static_cast<char>((hi << 4) | lo));
                i += 2;
                continue;
            }
        }
        out.push_back(s[i]);
    }
    return out;
}

bool read_json_file(const fs::path& path, nlohmann::json& out) {
    std::ifstream in(path, std::ios::binary);
    if (!in.is_open()) return false;
    try {
        in >> out;
        return true;
    } catch (...) {
        return false;
    }
}

bool read_binary_floats(const fs::path& path, std::vector<float>& out) {
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    if (!in.is_open()) return false;
    const auto sz = in.tellg();
    if (sz <= 0 || (static_cast<uint64_t>(sz) % sizeof(float)) != 0) return false;
    out.resize(static_cast<size_t>(sz) / sizeof(float));
    in.seekg(0, std::ios::beg);
    return static_cast<bool>(in.read(reinterpret_cast<char*>(out.data()), sz));
}

bool read_zlib_binary_floats(const fs::path& path, std::vector<float>& out) {
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    if (!in.is_open()) return false;
    const auto sz = in.tellg();
    constexpr std::streamoff kMaxCompressedBytes = 256ll * 1024ll * 1024ll;
    if (sz <= 2 || sz > kMaxCompressedBytes) return false;
    std::vector<char> compressed(static_cast<size_t>(sz));
    in.seekg(0, std::ios::beg);
    if (!in.read(compressed.data(), sz)) return false;
    int decoded_len = 0;
    char* decoded = stbi_zlib_decode_malloc(compressed.data(), static_cast<int>(compressed.size()), &decoded_len);
    if (!decoded) return false;
    bool ok = false;
    if (decoded_len > 0 && (static_cast<size_t>(decoded_len) % sizeof(float)) == 0) {
        out.resize(static_cast<size_t>(decoded_len) / sizeof(float));
        std::memcpy(out.data(), decoded, static_cast<size_t>(decoded_len));
        ok = true;
    }
    std::free(decoded);
    return ok;
}

bool read_model_floats(const fs::path& dir, const std::string& lod, const nlohmann::json& parts_j,
                       std::vector<float>& out) {
    if (const auto ref = parts_j.find("bin_ref"); ref != parts_j.end() && ref->is_string()) {
        const fs::path rel = path_from_utf8(ref->get<std::string>());
        if (!rel.empty() && !rel.is_absolute()) {
            const fs::path target = (dir / rel).lexically_normal();
            if (target.extension() == ".zlib") {
                if (read_zlib_binary_floats(target, out)) return true;
            } else if (read_binary_floats(target, out)) {
                return true;
            }
        }
    }
    if (read_zlib_binary_floats(dir / (lod + ".bin.zlib"), out)) return true;
    return read_binary_floats(dir / (lod + ".bin"), out);
}

glm::vec3 read_vec3(const nlohmann::json& j, const glm::vec3& fallback) {
    if (!j.is_array() || j.size() < 3) return fallback;
    return glm::vec3(
        j[0].is_number() ? j[0].get<float>() : fallback.x,
        j[1].is_number() ? j[1].get<float>() : fallback.y,
        j[2].is_number() ? j[2].get<float>() : fallback.z);
}

std::optional<glm::vec3> finite_lamp_vector(const nlohmann::json& row, const char* field) {
    const auto value = row.find(field);
    if (value == row.end() || !value->is_array() || value->size() != 3 ||
        !std::all_of(value->begin(), value->end(), [](const auto& component) { return component.is_number(); })) {
        return std::nullopt;
    }
    const glm::vec3 result = read_vec3(*value, glm::vec3(0.0f));
    if (!std::isfinite(result.x) || !std::isfinite(result.y) || !std::isfinite(result.z)) return std::nullopt;
    return result;
}

float lamp_reference_radius(const nlohmann::json& row) {
    const auto value = row.find("source_radius_reference");
    if (value == row.end() || !value->is_number()) return 0.0f;
    const float radius = value->get<float>();
    return std::isfinite(radius) ? std::max(0.0f, radius) : 0.0f;
}

class ModelNodeIds {
public:
    explicit ModelNodeIds(const nlohmann::json& nodes) {
        std::unordered_set<int> numeric_ids;
        for (const auto& node : nodes) {
            const auto id = node.find("node_id");
            if (id != node.end() && id->is_number_integer()) numeric_ids.insert(id->get<int>());
        }

        // Interop XML rigs may emit string keys. Reserve numeric keys first so mixed assets retain both identities.
        int next_id = 0;
        for (const auto& node : nodes) {
            const auto id = node.find("node_id");
            if (id == node.end() || !id->is_string()) continue;
            while (numeric_ids.contains(next_id)) ++next_id;
            if (string_ids_.try_emplace(id->get_ref<const std::string&>(), next_id).second) ++next_id;
        }
    }

    int resolve(const nlohmann::json& row, const char* key, int missing = -1) const {
        const auto id = row.find(key);
        if (id == row.end()) return missing;
        if (id->is_number_integer()) return id->get<int>();
        if (id->is_string()) {
            const auto found = string_ids_.find(id->get_ref<const std::string&>());
            if (found != string_ids_.end()) return found->second;
        }
        return -1;
    }

private:
    std::unordered_map<std::string, int> string_ids_;
};

void load_lamp_definitions(AuthoredModelAsset& asset, const nlohmann::json& model,
                           const nlohmann::json& descriptor, const ModelNodeIds& node_ids) {
    // Authored lens transforms and fallback point sources use the same priority as model_light_pose.js.
    const auto lamps = model.find("lamps");
    if (lamps != model.end() && lamps->is_array()) {
        for (size_t index = 0; index < lamps->size(); ++index) {
            const auto& lamp = (*lamps)[index];
            if (!lamp.is_object()) continue;
            const auto node = lamp.find("mount_node_id");
            const auto p = finite_lamp_vector(lamp, "lens_center_bind");
            const auto d = finite_lamp_vector(lamp, "front_normal_bind");
            if (node == lamp.end() || !(node->is_string() || node->is_number_integer()) ||
                !p || !d || glm::dot(*d, *d) <= 0.0f) continue;
            const auto name = lamp.find("lamp_id");
            const std::string id = name != lamp.end() && name->is_string() ? name->get<std::string>() : "";
            const auto mapped = std::find(asset.lamps.begin(), asset.lamps.end(), id);
            const size_t lamp_index = mapped == asset.lamps.end() ? index : static_cast<size_t>(mapped - asset.lamps.begin());
            asset.lamp_poses.push_back({node_ids.resolve(lamp, "mount_node_id"), lamp_index, *p, glm::normalize(*d),
                                        lamp_reference_radius(lamp), true});
        }
    }
    if (!asset.lamp_poses.empty()) return;
    const auto lights = descriptor.find("lights");
    if (lights == descriptor.end() || !lights->is_array()) return;
    for (const auto& light : *lights) {
        if (!light.is_object()) continue;
        const auto p = finite_lamp_vector(light, "position_bind");
        if (!p) continue;
        const int node_id = node_ids.resolve(light, "node_id");
        asset.lamp_poses.push_back({node_id, asset.lamp_poses.size(), *p, glm::vec3(0.0f),
                                    lamp_reference_radius(light), false});
    }
}

void update_lamp_poses(ModelInstanceRuntime& instance) {
    const auto& bindings = instance.asset->lamp_poses;
    const auto& nodes = instance.asset->node_id_to_topo;
    instance.world_lamps.resize(bindings.size());
    for (size_t index = 0; index < bindings.size(); ++index) {
        const auto& binding = bindings[index];
        const auto node = nodes.find(binding.node_id);
        const auto& world = node == nodes.end() ? instance.base_matrix : instance.curr_node_worlds[node->second];
        const glm::mat3 orientation(world);
        auto& lamp = instance.world_lamps[index];
        lamp.position = glm::vec3(world * glm::vec4(binding.position_bind, 1.0f));
        const glm::vec3 direction = orientation * binding.direction_bind;
        const float length = glm::length(direction);
        lamp.direction = binding.directional && length > 0.0f ? direction / length : glm::vec3(0.0f);
        lamp.lamp_index = binding.lamp_index;
        lamp.radius = binding.radius * std::max({glm::length(orientation[0]), glm::length(orientation[1]),
                                                 glm::length(orientation[2])});
        lamp.directional = binding.directional;
    }
}

} // namespace

glm::vec3 ModelInstanceRuntime::lamp_color(const RigState& rig, size_t lamp_index) const {
    if (lamp_index < head_fixture_indices.size()) {
        const int index = head_fixture_indices[lamp_index];
        if (index >= 0 && static_cast<size_t>(index) < rig.fixtures.size()) {
            const auto& head = rig.fixtures[static_cast<size_t>(index)];
            return head.rgb * head.light;
        }
    }
    const auto& fixture = rig.fixtures[fixture_index];
    const int group = lamp_index < groups.size() ? groups[lamp_index] : 0;
    if (fixture.groups.size() > 1 && group >= 0 && static_cast<size_t>(group) < fixture.groups.size()) {
        const auto& value = fixture.groups[static_cast<size_t>(group)];
        return glm::vec3(value) * value.a;
    }
    return fixture.rgb * fixture.light;
}

std::string DeviceModelLibrary::url_to_local_path(const std::string& url) {
    std::string s = url;
    if (s.rfind("file:///", 0) == 0) {
        s = s.substr(8);
    } else if (s.rfind("file://", 0) == 0) {
        s = s.substr(7);
    }
    s = percent_decode(s);
    if (s.size() >= 3 && s[0] == '/' && std::isalpha(static_cast<unsigned char>(s[1])) && s[2] == ':') {
        s.erase(s.begin());
    }
    for (char& ch : s) {
        if (ch == '/') ch = '\\';
    }
    return s;
}

void DeviceModelLibrary::clear() {
    assets_.clear();
    instances_.clear();
    ++asset_revision_;
}

static std::string authored_asset_key(const std::string& id, const nlohmann::json& desc) {
    return id + "|" + desc.dump();
}

std::shared_ptr<AuthoredModelAsset> DeviceModelLibrary::load_asset_cached(
    const std::string& asset_id,
    const nlohmann::json& desc,
    const ModelLodLibrary& lod_library) {
    const std::string url = desc.value("url", "");
    const std::string lod = desc.value("lod", "far");
    const std::string cache_key = authored_asset_key(asset_id, desc);
    auto it = asset_cache_.find(cache_key);
    if (it != asset_cache_.end()) {
        return it->second;
    }

    const fs::path dir = path_from_utf8(url_to_local_path(url));
    nlohmann::json model_j;
    nlohmann::json parts_j;
    std::vector<float> floats;
    if (!read_json_file(dir / "model.json", model_j) ||
        !read_json_file(dir / (lod + ".parts.json"), parts_j) ||
        !read_model_floats(dir, lod, parts_j, floats)) {
        return nullptr;
    }
    if (!model_j.contains("nodes") || !model_j["nodes"].is_array() ||
        !parts_j.contains("part_ranges") || !parts_j["part_ranges"].is_array() ||
        (floats.size() % 12) != 0) {
        return nullptr;
    }

    auto asset = std::make_shared<AuthoredModelAsset>();
    asset->asset_id = asset_id;
    asset->kind = desc.value("kind", "whole");
    if (const auto shadow = desc.find("shadow"); shadow != desc.end() && shadow->is_boolean()) {
        asset->casts_shadow = shadow->get<bool>();
    }
    const auto u8_dir = dir.u8string();
    asset->directory_path.assign(reinterpret_cast<const char*>(u8_dir.data()), u8_dir.size());
    asset->lod = lod;
    asset->anchor_bind = read_vec3(desc.value("anchor", nlohmann::json::array()), glm::vec3(0.0f));
    if (desc.contains("lamps") && desc["lamps"].is_array()) {
        for (const auto& l : desc["lamps"]) {
            if (l.is_string()) asset->lamps.push_back(l.get<std::string>());
        }
    }
    const ModelNodeIds node_ids(model_j["nodes"]);
    load_lamp_definitions(*asset, model_j, desc, node_ids);

    /* Parse nodes and topological sort (parent + follower driver dependencies) */
    std::unordered_map<int, ModelNodeDef> node_map;
    std::vector<int> authored_node_ids;
    for (const auto& nj : model_j["nodes"]) {
        if (!nj.is_object()) continue;
        ModelNodeDef nd;
        nd.id = node_ids.resolve(nj, "node_id", 0);
        nd.parent_id = node_ids.resolve(nj, "parent_id");
        nd.kind = nj.value("kind", "fixed");
        nd.axis = read_vec3(nj.value("axis_bind", nlohmann::json::array()), glm::vec3(0.0f, 1.0f, 0.0f));
        if (glm::length(nd.axis) > 1e-5f) nd.axis = glm::normalize(nd.axis);
        nd.pivot = read_vec3(nj.value("pivot_bind", nlohmann::json::array()), glm::vec3(0.0f));
        nd.semantic = nj.value("control_semantic", "");
        if (!node_map.contains(nd.id)) authored_node_ids.push_back(nd.id);
        node_map[nd.id] = nd;
    }
    if (model_j.contains("authored_supports") && model_j["authored_supports"].is_object() &&
        model_j["authored_supports"].contains("frame_follow") &&
        model_j["authored_supports"]["frame_follow"].is_array()) {
        for (const auto& row : model_j["authored_supports"]["frame_follow"]) {
            if (!row.is_object()) continue;
            const int nid = node_ids.resolve(row, "node_id");
            auto nit = node_map.find(nid);
            if (nit != node_map.end()) {
                nit->second.kind = "follow";
                nit->second.driver_id = node_ids.resolve(row, "driver_node_id");
                const glm::vec3 tp = read_vec3(row.value("target_pivot_bind", nlohmann::json::array()), glm::vec3(0.0f));
                const glm::vec3 dp = read_vec3(row.value("driver_pivot_bind", nlohmann::json::array()), glm::vec3(0.0f));
                nit->second.rest_offset = tp - dp;
            }
        }
    }

    std::unordered_set<int> done;
    std::unordered_set<int> visiting;
    auto visit = [&](auto&& self, int nid) -> void {
        if (done.count(nid) || visiting.count(nid)) return;
        auto nit = node_map.find(nid);
        if (nit == node_map.end()) return;
        visiting.insert(nid);
        if (nit->second.parent_id >= 0 && node_map.count(nit->second.parent_id)) self(self, nit->second.parent_id);
        if (nit->second.driver_id >= 0 && node_map.count(nit->second.driver_id)) self(self, nit->second.driver_id);
        visiting.erase(nid);
        done.insert(nid);
        asset->node_id_to_topo[nid] = asset->nodes_topo.size();
        asset->nodes_topo.push_back(nit->second);
    };
    for (const int node_id : authored_node_ids) visit(visit, node_id);

    /* Parse optical part -> lamp index mapping */
    std::unordered_map<std::string, int> lamp_name_to_idx;
    for (size_t i = 0; i < asset->lamps.size(); ++i) lamp_name_to_idx[asset->lamps[i]] = static_cast<int>(i);
    std::unordered_map<std::string, int> part_to_lamp;
    if (desc.contains("optical") && desc["optical"].is_object()) {
        for (auto oit = desc["optical"].begin(); oit != desc["optical"].end(); ++oit) {
            if (!oit.value().is_string()) continue;
            const std::string lname = oit.value().get<std::string>();
            auto lit = lamp_name_to_idx.find(lname);
            part_to_lamp[oit.key()] = (lit != lamp_name_to_idx.end()) ? lit->second : 0;
        }
    }

    /* Group vertex ranges by (node_id, lamp_index) exactly like models.js buildAssetEntry */
    struct GroupBucket {
        int node_id = 0;
        int lamp_index = -1;
        nlohmann::json authored_node = 0;
        std::vector<std::pair<size_t, size_t>> ranges;
    };
    std::unordered_map<std::string, GroupBucket> buckets;
    const size_t max_verts = floats.size() / 12;
    for (const auto& part : parts_j["part_ranges"]) {
        if (!part.is_object()) continue;
        const int first_v = part.value("first_vertex", 0);
        const int count_v = part.value("vertex_count", 0);
        if (first_v < 0 || count_v <= 0 || (count_v % 3) != 0 ||
            static_cast<size_t>(first_v + count_v) > max_verts) {
            continue;
        }
        const int nid = node_ids.resolve(part, "node_id", 0);
        const std::string pid = part.value("part_id", "");
        auto pit = part_to_lamp.find(pid);
        const int lamp_idx = (pit != part_to_lamp.end()) ? pit->second : -1;
        const std::string key = std::to_string(nid) + "|" + std::to_string(lamp_idx);
        auto [entry, inserted] = buckets.try_emplace(key);
        auto& b = entry->second;
        if (inserted) {
            b.node_id = nid;
            b.lamp_index = lamp_idx;
            b.authored_node = part.value("node_id", nlohmann::json(0));
        }
        b.ranges.emplace_back(static_cast<size_t>(first_v), static_cast<size_t>(count_v));
    }

    for (const auto& [_, b] : buckets) {
        ModelPartGroup grp;
        grp.node_id = b.node_id;
        grp.lamp_index = b.lamp_index;
        size_t total_v = 0;
        for (const auto& [f, n] : b.ranges) total_v += n;
        grp.vertices.reserve(total_v);
        grp.indices.reserve(total_v);
        double sum_m = 0.0;
        double sum_r = 0.0;
        for (const auto& [first, count] : b.ranges) {
            for (size_t v = first; v < first + count; ++v) {
                const size_t s = v * 12;
                PbrVertex pv{};
                pv.pos[0] = floats[s + 0];
                pv.pos[1] = floats[s + 1];
                pv.pos[2] = floats[s + 2];
                pv.normal[0] = floats[s + 3];
                pv.normal[1] = floats[s + 4];
                pv.normal[2] = floats[s + 5];
                pv.color[0] = srgb_to_linear(floats[s + 6]);
                pv.color[1] = srgb_to_linear(floats[s + 7]);
                pv.color[2] = srgb_to_linear(floats[s + 8]);
                pv.uv[0] = 0.0f;
                pv.uv[1] = 0.0f;
                sum_m += floats[s + 9];
                sum_r += floats[s + 10];
                grp.local_bounds.expand(glm::vec3(pv.pos[0], pv.pos[1], pv.pos[2]));
                grp.indices.push_back(static_cast<uint32_t>(grp.vertices.size()));
                grp.vertices.push_back(pv);
            }
        }
        if (total_v > 0) {
            grp.avg_metallic = static_cast<float>(sum_m / static_cast<double>(total_v));
            grp.avg_roughness = static_cast<float>(sum_r / static_cast<double>(total_v));
            const float lens_base = srgb_to_linear(5.0f / 255.0f);
            for (auto& vertex : grp.vertices) {
                vertex.metallic = grp.lamp_index < 0 ? grp.avg_metallic : 0.0f;
                vertex.roughness = grp.lamp_index < 0 ? grp.avg_roughness : 0.4f;
                if (grp.lamp_index >= 0) vertex.color[0] = vertex.color[1] = vertex.color[2] = lens_base;
            }
            asset->bounds.expand(grp.local_bounds);
            lod_library.attach(asset_id, lod, model_j, b.authored_node, b.ranges, floats, grp);
            asset->groups.push_back(std::move(grp));
        }
    }

    /* Outlet metadata (parse ALL outlets for phoenix multi-hole fans & duckbill film slots) */
    if (model_j.contains("outlets") && model_j["outlets"].is_array() && !model_j["outlets"].empty()) {
        const bool multi_phoenix = model_j["outlets"].size() > 1;
        asset->outlets.reserve(model_j["outlets"].size());
        for (const auto& o : model_j["outlets"]) {
            if (!o.is_object()) continue;
            ModelOutletDef od;
            od.valid = true;
            od.node_id = node_ids.resolve(o, "node_id", 0);
            od.position_bind = read_vec3(o.value("position_bind", nlohmann::json::array()), glm::vec3(0.0f));
            od.direction_bind = read_vec3(o.value("direction_bind", nlohmann::json::array()), glm::vec3(0.0f, 1.0f, 0.0f));
            if (glm::length(od.direction_bind) > 1e-5f) {
                od.direction_bind = glm::normalize(od.direction_bind);
            }
            if (o.contains("slot_axis_bind") && o["slot_axis_bind"].is_array()) {
                od.slot_axis_bind = read_vec3(o["slot_axis_bind"], glm::vec3(1.0f, 0.0f, 0.0f));
                if (glm::length(od.slot_axis_bind) > 1e-5f) {
                    od.slot_axis_bind = glm::normalize(od.slot_axis_bind);
                }
            }
            const std::string oid = o.value("outlet_id", "");
            const std::string shape = o.value("flow_shape", "");
            od.is_duckbill = o.contains("slot_width_reference") ||
                             shape.find("water-film") != std::string::npos ||
                             oid.find("duckbill") != std::string::npos;
            od.is_phoenix = multi_phoenix || oid.rfind("fan_hole", 0) == 0;
            if (o.contains("radius_m") && o["radius_m"].is_number()) {
                od.radius_m = o["radius_m"].get<float>();
            }
            asset->outlets.push_back(od);
        }
        if (!asset->outlets.empty()) {
            asset->outlet = asset->outlets[0];
        }
    }

    asset->loaded = !asset->groups.empty();
    if (asset->loaded) {
        asset_cache_[cache_key] = asset;
    }
    return asset->loaded ? asset : nullptr;
}

void DeviceModelLibrary::compute_base_matrix(ModelInstanceRuntime& inst, const FixtureRuntime& f) {
    const glm::mat4 t_pos = glm::translate(glm::mat4(1.0f), f.effective_anchor());
    const glm::mat4 s = glm::scale(glm::mat4(1.0f), glm::vec3(inst.scale));
    const glm::mat4 t_anchor = glm::translate(glm::mat4(1.0f), -inst.asset->anchor_bind);
    inst.base_matrix = t_pos * f.effective_mount() * s * t_anchor;
}

void DeviceModelLibrary::reuse_asset_cache(const DeviceModelLibrary& source, bool needs_airburst_cap) {
    resource_root_ = source.resource_root_;
    for (const auto& [key, asset] : source.asset_cache_) {
        if (asset && (!needs_airburst_cap || asset->airburst_cap_prepared)) asset_cache_.try_emplace(key, asset);
    }
}

void DeviceModelLibrary::reuse_requested_assets(
    const DeviceModelLibrary& source, const nlohmann::json& descriptions,
    const std::string& resource_root, bool needs_airburst_cap) {
    if (source.resource_root_ != resource_root) return;
    if (resource_root_ != resource_root) {
        asset_cache_.clear();
        resource_root_ = resource_root;
    }
    for (const auto& [id, desc] : descriptions.items()) {
        const auto key = authored_asset_key(id, desc);
        auto it = source.asset_cache_.find(key);
        if (it != source.asset_cache_.end() && it->second &&
            (!needs_airburst_cap || it->second->airburst_cap_prepared)) {
            asset_cache_.try_emplace(key, it->second);
        }
    }
}

void DeviceModelLibrary::reset_gpu_mesh_ids() {
    for (auto& [_, asset] : asset_cache_) {
        for (auto& group : asset->groups) {
            group.gpu_mesh_id = 0;
            for (auto& lod : group.lod_levels) lod.gpu_mesh_id = 0;
        }
        for (auto& part : asset->airburst_cap.parts) part.gpu_mesh_id = 0;
    }
}

bool DeviceModelLibrary::load_from_rig_json(const nlohmann::json& models_json, RigState& rig,
                                            const std::string& resource_root) {
    clear();
    if (!models_json.is_object()) return true;
    if (resource_root_ != resource_root) {
        asset_cache_.clear();
        resource_root_ = resource_root;
    }

    if (models_json.contains("assets") && models_json["assets"].is_object()) {
        const ModelLodLibrary lod_library(resource_root_);
        for (auto it = models_json["assets"].begin(); it != models_json["assets"].end(); ++it) {
            if (!it.value().is_object()) continue;
            auto asset = load_asset_cached(it.key(), it.value(), lod_library);
            if (asset) assets_[it.key()] = std::move(asset);
        }
    }

    std::unordered_map<std::string, bool> leds_only;
    if (models_json.contains("instances") && models_json["instances"].is_array()) {
        for (const auto& ij : models_json["instances"]) {
            if (!ij.is_object()) continue;
            const int fidx = ij.value("fixture", -1);
            const std::string aid = ij.value("asset", "");
            if (fidx < 0 || static_cast<size_t>(fidx) >= rig.fixtures.size()) continue;
            auto ait = assets_.find(aid);
            if (ait == assets_.end()) continue;
            if (rig.fixtures[fidx].water_spec.role == "airburst" && !ait->second->airburst_cap_prepared) {
                ait->second->airburst_cap = prepare_airburst_cap(*ait->second);
                ait->second->airburst_cap_prepared = true;
            }
            auto display = leds_only.try_emplace(aid, true).first;
            display->second &= rig.fixtures[fidx].light_mode == "emissive_only";

            ModelInstanceRuntime inst;
            inst.fixture_index = static_cast<size_t>(fidx);
            inst.asset_id = aid;
            inst.asset = ait->second;
            inst.scale = ij.value("scale", 1.0f);
            if (ij.contains("joints") && ij["joints"].is_array()) {
                for (const auto& jj : ij["joints"]) {
                    if (!jj.is_object()) continue;
                    inst.joints.push_back({jj.value("semantic", ""), jj.value("source", ""), jj.value("sign", 1.0f)});
                }
            }
            if (ij.contains("groups") && ij["groups"].is_array()) {
                for (const auto& gj : ij["groups"]) {
                    if (gj.is_number_integer()) inst.groups.push_back(gj.get<int>());
                }
            }
            if (ij.contains("heads") && ij["heads"].is_array()) {
                for (const auto& hj : ij["heads"]) {
                    inst.head_fixture_indices.push_back(hj.is_number_integer() ? hj.get<int>() : -1);
                }
            }
            const size_t n_nodes = inst.asset->nodes_topo.size();
            inst.node_deltas.assign(n_nodes, glm::mat4(1.0f));
            inst.curr_node_worlds.assign(n_nodes, glm::mat4(1.0f));
            inst.prev_node_worlds.assign(n_nodes, glm::mat4(1.0f));
            compute_base_matrix(inst, rig.fixtures[inst.fixture_index]);
            rig.fixtures[inst.fixture_index].model_instance_index = static_cast<int>(instances_.size());
            instances_.push_back(std::move(inst));
        }
    }
    for (auto& inst : instances_) inst.display_leds_only = leds_only.at(inst.asset_id);
    ++asset_revision_;
    return true;
}

bool DeviceModelLibrary::attach_single_instance(
    const nlohmann::json& assets_json,
    const nlohmann::json& inst_json,
    RigState& rig,
    size_t fixture_index,
    const std::string& resource_root
) {
    if (fixture_index >= rig.fixtures.size() || !inst_json.is_object()) return false;
    if (!resource_root.empty() && resource_root_ != resource_root) {
        asset_cache_.clear();
        resource_root_ = resource_root;
    }
    const ModelLodLibrary lod_library(resource_root_);
    if (assets_json.is_object()) {
        for (auto it = assets_json.begin(); it != assets_json.end(); ++it) {
            if (!it.value().is_object() || assets_.count(it.key())) continue;
            auto asset = load_asset_cached(it.key(), it.value(), lod_library);
            if (asset) assets_[it.key()] = std::move(asset);
        }
    }
    const std::string aid = inst_json.value("asset", "");
    auto ait = assets_.find(aid);
    if (ait == assets_.end()) return false;
    auto& f = rig.fixtures[fixture_index];
    if (f.water_spec.role == "airburst" && !ait->second->airburst_cap_prepared) {
        ait->second->airburst_cap = prepare_airburst_cap(*ait->second);
        ait->second->airburst_cap_prepared = true;
    }
    ModelInstanceRuntime inst;
    inst.fixture_index = fixture_index;
    inst.asset_id = aid;
    inst.asset = ait->second;
    inst.scale = inst_json.value("scale", 1.0f);
    inst.display_leds_only = (f.light_mode == "emissive_only");
    if (inst_json.contains("joints") && inst_json["joints"].is_array()) {
        for (const auto& jj : inst_json["joints"]) {
            if (jj.is_object()) inst.joints.push_back({jj.value("semantic", ""), jj.value("source", ""), jj.value("sign", 1.0f)});
        }
    }
    if (inst_json.contains("groups") && inst_json["groups"].is_array()) {
        for (const auto& gj : inst_json["groups"]) {
            if (gj.is_number_integer()) inst.groups.push_back(gj.get<int>());
        }
    }
    const size_t n_nodes = inst.asset->nodes_topo.size();
    inst.node_deltas.assign(n_nodes, glm::mat4(1.0f));
    inst.curr_node_worlds.assign(n_nodes, glm::mat4(1.0f));
    inst.prev_node_worlds.assign(n_nodes, glm::mat4(1.0f));
    compute_base_matrix(inst, f);
    if (f.model_instance_index >= 0 && static_cast<size_t>(f.model_instance_index) < instances_.size()) {
        instances_[static_cast<size_t>(f.model_instance_index)] = std::move(inst);
    } else {
        f.model_instance_index = static_cast<int>(instances_.size());
        instances_.push_back(std::move(inst));
    }
    ++asset_revision_;
    return true;
}

void DeviceModelLibrary::update_poses(RigState& rig, const NozzleScreensaver& screensaver, bool force_all) {
    bool any_changed = false;
    bool evaluated = false;
    for (auto& inst : instances_) {
        if (inst.fixture_index >= rig.fixtures.size() || !inst.asset) continue;
        const auto& f = rig.fixtures[inst.fixture_index];
        if (!force_all && !f.pose_dirty && inst.pose_revision > 0) {
            if (inst.previous_pose_needs_sync) {
                inst.prev_node_worlds = inst.curr_node_worlds;
                inst.previous_pose_needs_sync = false;
            }
            continue;
        }
        const bool has_previous_pose = inst.pose_revision != 0;
        const auto previous_base = inst.base_matrix;
        if (has_previous_pose) inst.prev_node_worlds.swap(inst.curr_node_worlds);
        compute_base_matrix(inst, f);

        const auto& nodes = inst.asset->nodes_topo;
        const auto& id_map = inst.asset->node_id_to_topo;
        for (size_t i = 0; i < nodes.size(); ++i) {
            const auto& n = nodes[i];
            glm::mat4 parent_delta(1.0f);
            if (n.parent_id >= 0) {
                auto pit = id_map.find(n.parent_id);
                if (pit != id_map.end()) parent_delta = inst.node_deltas[pit->second];
            }
            if (n.kind == "revolute" || n.kind == "prismatic") {
                const auto binding = std::find_if(inst.joints.begin(), inst.joints.end(), [&n](const ModelJointBinding& value) {
                    return value.rig_semantic == n.semantic;
                });
                const bool bound = binding != inst.joints.end();
                const auto current = bound ? f.current_angles_rad.find(binding->source_semantic) : f.current_angles_rad.end();
                const float position = current == f.current_angles_rad.end() ? 0.0f : current->second;
                if (n.kind == "prismatic") {
                    inst.node_deltas[i] = parent_delta * glm::translate(glm::mat4(1.0f), n.axis * position);
                } else {
                    const auto joint = bound ? std::find_if(f.joints.begin(), f.joints.end(), [&binding](const JointSpec& value) {
                            return value.kind == binding->source_semantic;
                        }) : f.joints.end();
                    const bool depence = joint != f.joints.end() && joint->depence_axis;
                    const glm::vec3& axis = depence ? joint->axis : n.axis;
                    const float sign = !bound || depence ? 1.0f : binding->sign;
                    const auto target = bound ? f.target_angles_rad.find(binding->source_semantic) : f.target_angles_rad.end();
                    const float command = target == f.target_angles_rad.end() ? 0.0f : target->second * sign;
                    const float angle = screensaver.override_joint_rad(inst.fixture_index, n.id, position * sign, command);
                    const glm::mat4 local = glm::translate(glm::mat4(1.0f), n.pivot) *
                                            glm::rotate(glm::mat4(1.0f), angle, axis) *
                                            glm::translate(glm::mat4(1.0f), -n.pivot);
                    inst.node_deltas[i] = parent_delta * local;
                }
            } else if (n.kind == "follow" && n.driver_id >= 0) {
                auto dit = id_map.find(n.driver_id);
                const glm::mat4 drv = (dit != id_map.end()) ? inst.node_deltas[dit->second] : glm::mat4(1.0f);
                inst.node_deltas[i] = glm::translate(glm::mat4(1.0f), n.rest_offset) * drv *
                                      glm::translate(glm::mat4(1.0f), -n.rest_offset);
            } else {
                inst.node_deltas[i] = parent_delta;
            }
            inst.curr_node_worlds[i] = inst.base_matrix * inst.node_deltas[i];
        }
        if (!has_previous_pose) {
            inst.prev_node_worlds = inst.curr_node_worlds;
        }
        inst.previous_pose_needs_sync = has_previous_pose;
        update_lamp_poses(inst);

        /* Compute world outlet positions/directions (all outlets for phoenix multi-hole fans) */
        inst.world_outlets.clear();
        if (!inst.asset->outlets.empty()) {
            inst.world_outlets.reserve(inst.asset->outlets.size());
            for (const auto& od : inst.asset->outlets) {
                auto oit = id_map.find(od.node_id);
                const glm::mat4 wmat = (oit != id_map.end()) ? inst.curr_node_worlds[oit->second] : inst.base_matrix;
                WorldOutlet wo;
                wo.pos = glm::vec3(wmat * glm::vec4(od.position_bind, 1.0f));
                const glm::vec3 wd = glm::mat3(wmat) * od.direction_bind;
                wo.dir = glm::length(wd) > 1e-5f ? glm::normalize(wd) : f.dir;
                const glm::vec3 ws = glm::mat3(wmat) * od.slot_axis_bind;
                wo.slot_axis = glm::length(ws) > 1e-5f ? glm::normalize(ws) : glm::vec3(1.0f, 0.0f, 0.0f);
                inst.world_outlets.push_back(wo);
            }
            inst.world_outlet_pos = inst.world_outlets[0].pos;
            inst.world_outlet_dir = inst.world_outlets[0].dir;
            inst.world_slot_axis = inst.world_outlets[0].slot_axis;
        } else {
            inst.world_outlet_pos = f.effective_anchor() + glm::vec3(0.0f, f.lift + 0.12f, 0.0f);
            inst.world_outlet_dir = f.dir;
            inst.world_slot_axis = glm::vec3(1.0f, 0.0f, 0.0f);
        }

        /* World bounds */
        inst.world_bounds = AABB{};
        if (inst.asset->bounds.valid()) {
            const glm::vec3 bmin = inst.asset->bounds.min_pt;
            const glm::vec3 bmax = inst.asset->bounds.max_pt;
            for (int c = 0; c < 8; ++c) {
                const glm::vec3 corner(
                    (c & 1) ? bmax.x : bmin.x,
                    (c & 2) ? bmax.y : bmin.y,
                    (c & 4) ? bmax.z : bmin.z);
                inst.world_bounds.expand(glm::vec3(inst.base_matrix * glm::vec4(corner, 1.0f)));
            }
        } else {
            const glm::vec3 eff_a = f.effective_anchor();
            inst.world_bounds.expand(eff_a - glm::vec3(0.15f));
            inst.world_bounds.expand(eff_a + glm::vec3(0.15f, 0.30f, 0.15f));
        }

        ++inst.pose_revision;
        evaluated = true;
        any_changed = any_changed || !has_previous_pose || previous_base != inst.base_matrix ||
                       inst.curr_node_worlds != inst.prev_node_worlds;
    }
    if (evaluated) {
        for (const auto& inst : instances_) {
            if (inst.asset && inst.fixture_index < rig.fixtures.size()) rig.fixtures[inst.fixture_index].pose_dirty = false;
        }
    }
    if (any_changed) ++pose_revision_;
}

void build_procedural_cylinder(
    std::vector<PbrVertex>& verts,
    std::vector<uint32_t>& indices,
    float radius,
    float height,
    int segments,
    const glm::vec3& color,
    float metallic,
    float roughness) {
    verts.clear();
    indices.clear();
    segments = std::max(6, segments);
    for (int i = 0; i < segments; ++i) {
        const float a0 = 2.0f * kPi * static_cast<float>(i) / static_cast<float>(segments);
        const float a1 = 2.0f * kPi * static_cast<float>(i + 1) / static_cast<float>(segments);
        const glm::vec3 n0(std::cos(a0), 0.0f, std::sin(a0));
        const glm::vec3 n1(std::cos(a1), 0.0f, std::sin(a1));
        const uint32_t base = static_cast<uint32_t>(verts.size());
        auto push = [&](glm::vec3 p, glm::vec3 n) {
            PbrVertex v{};
            v.pos[0] = p.x; v.pos[1] = p.y; v.pos[2] = p.z;
            v.normal[0] = n.x; v.normal[1] = n.y; v.normal[2] = n.z;
            v.color[0] = color.r; v.color[1] = color.g; v.color[2] = color.b;
            v.metallic = metallic; v.roughness = roughness;
            verts.push_back(v);
        };
        push(n0 * radius, n0);
        push(n0 * radius + glm::vec3(0.0f, height, 0.0f), n0);
        push(n1 * radius + glm::vec3(0.0f, height, 0.0f), n1);
        push(n1 * radius, n1);
        indices.insert(indices.end(), {base, base + 1, base + 2, base, base + 2, base + 3});
        /* Top cap */
        const uint32_t top = static_cast<uint32_t>(verts.size());
        push(glm::vec3(0.0f, height, 0.0f), glm::vec3(0.0f, 1.0f, 0.0f));
        push(n0 * radius + glm::vec3(0.0f, height, 0.0f), glm::vec3(0.0f, 1.0f, 0.0f));
        push(n1 * radius + glm::vec3(0.0f, height, 0.0f), glm::vec3(0.0f, 1.0f, 0.0f));
        indices.insert(indices.end(), {top, top + 1, top + 2});
    }
}

void build_procedural_box(
    std::vector<PbrVertex>& verts,
    std::vector<uint32_t>& indices,
    const glm::vec3& he,
    const glm::vec3& color,
    float metallic,
    float roughness) {
    verts.clear();
    indices.clear();
    struct Face { glm::vec3 n; glm::vec3 u; glm::vec3 v; };
    const Face faces[6] = {
        {{ 1, 0, 0}, {0, 0,-1}, {0, 1, 0}},
        {{-1, 0, 0}, {0, 0, 1}, {0, 1, 0}},
        {{ 0, 1, 0}, {1, 0, 0}, {0, 0,-1}},
        {{ 0,-1, 0}, {1, 0, 0}, {0, 0, 1}},
        {{ 0, 0, 1}, {1, 0, 0}, {0, 1, 0}},
        {{ 0, 0,-1}, {-1,0, 0}, {0, 1, 0}},
    };
    for (const auto& f : faces) {
        const uint32_t base = static_cast<uint32_t>(verts.size());
        const glm::vec2 corners[4] = {{-1, -1}, {1, -1}, {1, 1}, {-1, 1}};
        for (const auto& c : corners) {
            const glm::vec3 p = (f.n + f.u * c.x + f.v * c.y) * he;
            PbrVertex v{};
            v.pos[0] = p.x; v.pos[1] = p.y; v.pos[2] = p.z;
            v.normal[0] = f.n.x; v.normal[1] = f.n.y; v.normal[2] = f.n.z;
            v.color[0] = color.r; v.color[1] = color.g; v.color[2] = color.b;
            v.metallic = metallic; v.roughness = roughness;
            verts.push_back(v);
        }
        indices.insert(indices.end(), {base, base + 1, base + 2, base, base + 2, base + 3});
    }
}

} // namespace e3d::dx12
