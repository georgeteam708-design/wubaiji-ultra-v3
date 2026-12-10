#include "scene/scene_asset_fbx.hpp"
#include "scene/scene_assets.hpp"

#include <ufbx.h>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <limits>
#include <string_view>

namespace e3d::dx12 {
namespace {

using CancelDecode = std::function<bool()>;
using FbxScene = std::unique_ptr<ufbx_scene, decltype(&ufbx_free_scene)>;
constexpr uint32_t NoVertex = std::numeric_limits<uint32_t>::max();

glm::vec3 vec3(ufbx_vec3 v) {
    return {static_cast<float>(v.x), static_cast<float>(v.y), static_cast<float>(v.z)};
}

glm::mat4 mat4_from_ufbx(const ufbx_matrix& m) {
    return glm::mat4(
        glm::vec4(vec3(m.cols[0]), 0.0f),
        glm::vec4(vec3(m.cols[1]), 0.0f),
        glm::vec4(vec3(m.cols[2]), 0.0f),
        glm::vec4(vec3(m.cols[3]), 1.0f));
}

bool finite(const glm::vec3& v) {
    return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z);
}

ufbx_progress_result decode_progress(void* user, const ufbx_progress*) {
    const auto& cancelled = *static_cast<const CancelDecode*>(user);
    return cancelled && cancelled() ? UFBX_PROGRESS_CANCEL : UFBX_PROGRESS_CONTINUE;
}

FbxScene read_fbx(const std::string& local_path, const CancelDecode& cancelled, std::string& error) {
    const auto path = path_from_utf8(local_path);
    const std::unique_ptr<FILE, decltype(&fclose)> input(_wfopen(path.c_str(), L"rb"), &fclose);
    if (!input) {
        error = "Cannot open FBX file";
        return {nullptr, &ufbx_free_scene};
    }
    ufbx_load_opts opts{};
    opts.filename = {local_path.data(), local_path.size()};
    opts.file_format = UFBX_FILE_FORMAT_FBX;
    opts.target_axes = ufbx_axes_right_handed_y_up;
    opts.target_unit_meters = 1.0;
    opts.generate_missing_normals = true;
    opts.use_blender_pbr_material = true;
    opts.load_external_files = false;
    opts.progress_cb.fn = &decode_progress;
    auto progress_cancelled = cancelled;
    opts.progress_cb.user = &progress_cancelled;
    opts.progress_interval_hint = 64 * 1024;
    ufbx_error failure{};
    FbxScene scene(ufbx_load_stdio(input.get(), &opts, &failure), &ufbx_free_scene);
    if (!scene) {
        char detail[512]{};
        ufbx_format_error(detail, sizeof(detail), &failure);
        error = std::string("Cannot decode FBX: ") + detail;
    }
    return scene;
}

bool visible_in_tree(const ufbx_node& node) {
    for (const auto* current = &node; current; current = current->parent) {
        if (!current->visible) return false;
    }
    return true;
}

const ufbx_material* face_material(const ufbx_node& node, size_t face_index) {
    const auto& mesh = *node.mesh;
    const auto slot = mesh.face_material.count ? mesh.face_material[face_index] : 0;
    if (slot < node.materials.count) return node.materials[slot];
    return slot < mesh.materials.count ? mesh.materials[slot] : nullptr;
}

const ufbx_texture* material_texture(const ufbx_material* source) {
    if (!source) return nullptr;
    const auto& base = source->pbr.base_color;
    return base.texture_enabled && !base.feature_disabled ? base.texture : nullptr;
}

const ufbx_vertex_vec2& texture_uvs(const ufbx_mesh& mesh, const ufbx_texture* texture) {
    if (texture && texture->uv_set.length) {
        const std::string_view name(texture->uv_set.data, texture->uv_set.length);
        for (const auto& uv_set : mesh.uv_sets) {
            if (name == std::string_view(uv_set.name.data, uv_set.name.length))
                return uv_set.vertex_uv;
        }
    }
    return mesh.vertex_uv;
}

int resolve_base_color_texture(SceneAssetGeometry& out, const ufbx_texture* texture,
                               const std::filesystem::path& base_dir,
                               std::unordered_map<const ufbx_texture*, int>& textures,
                               bool is_srgb = true) {
    if (!texture || texture->type != UFBX_TEXTURE_FILE) return -1;
    const auto [it, inserted] = textures.try_emplace(texture, -1);
    if (!inserted) return it->second;
    DecodedSceneTexture pixels;
    pixels.is_srgb = is_srgb;
    if (texture->content.data && texture->content.size) {
        if (decode_image_wic_rgba8(static_cast<const uint8_t*>(texture->content.data),
                                   texture->content.size, 1024u, pixels)) {
            it->second = static_cast<int>(out.textures.size());
            out.textures.push_back(std::move(pixels));
        }
        return it->second;
    }
    auto try_external_file = [&](const std::filesystem::path& candidate) {
        std::error_code ec;
        if (!std::filesystem::is_regular_file(candidate, ec)) return false;
        std::ifstream fin(candidate, std::ios::binary | std::ios::ate);
        if (!fin.is_open()) return false;
        const auto sz = fin.tellg();
        if (sz <= 0 || sz > 64LL * 1024LL * 1024LL) return false;
        std::vector<uint8_t> raw(static_cast<size_t>(sz));
        fin.seekg(0, std::ios::beg);
        if (!fin.read(reinterpret_cast<char*>(raw.data()), sz)) return false;
        return decode_image_wic_rgba8(raw.data(), raw.size(), 1024u, pixels);
    };
    const std::string_view raw_rel(texture->relative_filename.data, texture->relative_filename.length);
    const std::string_view raw_abs(texture->filename.data, texture->filename.length);
    bool decoded = false;
    if (!raw_rel.empty()) {
        const auto rel_path = path_from_utf8(std::string(raw_rel));
        if (rel_path.is_relative()) {
            decoded = try_external_file(base_dir / rel_path);
        }
        if (!decoded && rel_path.has_filename()) {
            decoded = try_external_file(base_dir / rel_path.filename());
        }
    }
    if (!decoded && !raw_abs.empty()) {
        const auto abs_path = path_from_utf8(std::string(raw_abs));
        if (abs_path.has_filename()) {
            decoded = try_external_file(base_dir / abs_path.filename());
        }
    }
    if (decoded && !pixels.rgba8.empty()) {
        it->second = static_cast<int>(out.textures.size());
        out.textures.push_back(std::move(pixels));
    }
    return it->second;
}

struct Material {
    glm::vec3 base_color{1.0f};
    float base_alpha = 1.0f;
    float metalness = 0.0f;
    float roughness = 1.0f;
    bool double_sided = false;
    SceneAlphaMode alpha_mode = SceneAlphaMode::Opaque;
    const ufbx_texture* texture = nullptr;
    const ufbx_texture* normal_texture = nullptr;
    glm::vec3 emission{0.0f};
    size_t submesh = 0;
};

Material material_values(const ufbx_material* source) {
    Material result;
    if (!source) return result;
    const auto& pbr = source->pbr;
    result.base_color = vec3(pbr.base_color.value_vec3) * static_cast<float>(pbr.base_factor.value_real);
    result.metalness = std::clamp(static_cast<float>(pbr.metalness.value_real), 0.0f, 1.0f);
    result.roughness = std::clamp(static_cast<float>(pbr.roughness.value_real), 0.04f, 1.0f);
    result.emission = vec3(pbr.emission_color.value_vec3) * static_cast<float>(pbr.emission_factor.value_real);
    result.double_sided = source->features.double_sided.enabled;
    if (source->features.opacity.enabled) {
        result.base_alpha = std::clamp(static_cast<float>(pbr.opacity.value_real), 0.0f, 1.0f);
        if (result.base_alpha < 0.999f || pbr.opacity.texture_enabled) {
            result.alpha_mode = SceneAlphaMode::Blend;
        }
    }
    result.texture = material_texture(source);
    if (pbr.normal_map.texture_enabled && !pbr.normal_map.feature_disabled) {
        result.normal_texture = pbr.normal_map.texture;
    }
    return result;
}

struct DecodeState {
    SceneAssetGeometry& geometry;
    std::filesystem::path base_dir;
    const CancelDecode& cancelled;
    std::unordered_map<const ufbx_material*, Material> materials;
    std::unordered_map<const ufbx_texture*, int> textures;
    std::shared_ptr<SceneAssetAnimationData> anim_data;
    std::unordered_map<const ufbx_node*, int> node_to_idx;

    const Material& material(const ufbx_material* source) {
        const auto [entry, added] = materials.try_emplace(source);
        if (!added) return entry->second;
        auto& value = entry->second;
        value = material_values(source);
        value.submesh = geometry.submeshes.size();
        auto& submesh = geometry.submeshes.emplace_back();
        submesh.material_index = static_cast<int>(value.submesh);
        submesh.material_name = (source && source->name.length > 0) ? std::string(source->name.data, source->name.length) : ("mat:" + std::to_string(value.submesh));
        submesh.base_color_hint = value.base_color;
        submesh.texture_index = resolve_base_color_texture(geometry, value.texture, base_dir, textures, true);
        submesh.normal_texture_index = resolve_base_color_texture(geometry, value.normal_texture, base_dir, textures, false);
        submesh.emissive_radiance = value.emission;
        submesh.double_sided = value.double_sided;
        submesh.alpha_mode = value.alpha_mode;
        submesh.base_alpha = value.base_alpha;
        submesh.semantic = classify_surface_semantic(submesh.material_name, value.emission, value.metalness, value.base_alpha, value.alpha_mode);
        return value;
    }
};

void append_light(const ufbx_node& node, SceneAssetGeometry& out, DecodeState* state = nullptr) {
    const auto* light = node.light;
    if (!light || !light->cast_light ||
        (light->type != UFBX_LIGHT_POINT && light->type != UFBX_LIGHT_SPOT &&
         light->type != UFBX_LIGHT_DIRECTIONAL)) return;
    ImportedLightSource result;
    result.local_pos = vec3(node.node_to_world.cols[3]);
    const auto direction = vec3(ufbx_transform_direction(&node.node_to_world, light->local_direction));
    if (glm::length(direction) > 1e-5f) result.local_dir = glm::normalize(direction);
    result.color = vec3(light->color);
    result.intensity = static_cast<float>(light->intensity);
    result.range = 0.0f;
    if (light->type == UFBX_LIGHT_DIRECTIONAL) {
        result.kind = ImportedLightKind::Directional;
        result.directional = true;
    } else if (light->type == UFBX_LIGHT_SPOT) {
        result.kind = ImportedLightKind::Spot;
        result.directional = true;
        if (light->outer_angle > 0.0) {
            const float inner_rad = glm::radians(static_cast<float>(std::clamp(light->inner_angle, 0.0, 179.0)) * 0.5f);
            const float outer_rad = glm::radians(static_cast<float>(std::clamp(std::max(light->outer_angle, light->inner_angle + 0.05), 0.1, 179.5)) * 0.5f);
            result.spot_inner_cos = std::cos(inner_rad);
            result.spot_outer_cos = std::cos(outer_rad);
        }
    } else {
        result.kind = ImportedLightKind::Point;
        result.directional = false;
    }
    if (finite(result.local_pos) && finite(result.color) && std::isfinite(result.intensity)) {
        if (state && state->anim_data) {
            auto nit = state->node_to_idx.find(&node);
            if (nit != state->node_to_idx.end()) {
                auto& an = state->anim_data->nodes[static_cast<size_t>(nit->second)];
                an.light_index = static_cast<int>(out.lights.size());
                const auto ld = vec3(light->local_direction);
                if (glm::length(ld) > 1e-5f) an.light_local_dir = glm::normalize(ld);
            }
        }
        out.lights.push_back(result);
    }
}

struct NodeMesh {
    const ufbx_node& node;
    DecodeState& state;
    glm::mat3 normal_to_world;
    bool mirrored;
    int skin_index = -1;
    std::vector<uint32_t> corners;
    std::vector<uint32_t> triangulated;
    std::unordered_map<size_t, SceneAnimPrim> anim_prims;

    uint32_t append_corner(uint32_t corner, const Material& material, const ufbx_vertex_vec2& uv);
    bool append_face(size_t face_index);
};

uint32_t NodeMesh::append_corner(uint32_t corner, const Material& material, const ufbx_vertex_vec2& uv) {
    auto& cached = corners[corner];
    if (cached != NoVertex) return cached;
    const auto& mesh = *node.mesh;
    const auto world_pos = vec3(ufbx_transform_position(&node.geometry_to_world, mesh.vertex_position[corner]));
    if (!finite(world_pos)) return NoVertex;
    glm::vec3 normal = normal_to_world * vec3(mesh.vertex_normal[corner]);
    const auto length = glm::length(normal);
    normal = std::isfinite(length) && length > 1e-5f ? normal / length : glm::vec3(0, 1, 0);
    glm::vec3 color = material.base_color;
    if (mesh.vertex_color.exists) {
        const auto c = mesh.vertex_color[corner];
        color *= glm::vec3(static_cast<float>(c.x), static_cast<float>(c.y), static_cast<float>(c.z));
    }
    PbrVertex vertex{};
    for (int axis = 0; axis < 3; ++axis) {
        vertex.pos[axis] = world_pos[axis];
        vertex.normal[axis] = normal[axis];
        vertex.color[axis] = color[axis];
    }
    vertex.metallic = material.metalness;
    vertex.roughness = material.roughness;
    if (uv.exists) {
        const auto st = uv[corner];
        auto mapped = ufbx_vec3{st.x, st.y, 0};
        if (material.texture && material.texture->has_uv_transform)
            mapped = ufbx_transform_position(&material.texture->uv_to_texture, mapped);
        vertex.uv[0] = static_cast<float>(mapped.x);
        vertex.uv[1] = static_cast<float>(1 - mapped.y);
    }
    auto& out = state.geometry.submeshes[material.submesh].vertices;
    if (out.size() >= NoVertex) return NoVertex;
    cached = static_cast<uint32_t>(out.size());
    if (state.anim_data) {
        auto [pit, inserted] = anim_prims.try_emplace(material.submesh);
        auto& ap = pit->second;
        if (inserted) {
            ap.submesh_index = material.submesh;
            ap.vertex_offset = cached;
            auto nit = state.node_to_idx.find(&node);
            ap.node_index = nit != state.node_to_idx.end() ? nit->second : -1;
            ap.skin_index = skin_index;
        }
        const glm::vec3 rp = (skin_index >= 0)
            ? vec3(mesh.vertex_position[corner])
            : vec3(ufbx_transform_position(&node.geometry_to_node, mesh.vertex_position[corner]));
        const glm::vec3 rn = (skin_index >= 0)
            ? vec3(mesh.vertex_normal[corner])
            : vec3(ufbx_transform_direction(&node.geometry_to_node, mesh.vertex_normal[corner]));
        ap.rest_pos.push_back(rp);
        ap.rest_nrm.push_back(glm::length(rn) > 1e-5f ? glm::normalize(rn) : glm::vec3(0, 1, 0));
        if (skin_index >= 0 && mesh.skin_deformers.count > 0) {
            const auto* skin = mesh.skin_deformers[0];
            const uint32_t v_idx = mesh.vertex_position.indices[corner];
            glm::u16vec4 j4(0);
            glm::vec4 w4(0.0f);
            if (v_idx < skin->vertices.count) {
                const auto sv = skin->vertices[v_idx];
                const uint32_t take = std::min<uint32_t>(4u, sv.num_weights);
                float sum = 0.0f;
                for (uint32_t k = 0; k < take; ++k) {
                    const auto sw = skin->weights[sv.weight_begin + k];
                    j4[k] = static_cast<uint16_t>(sw.cluster_index);
                    w4[k] = static_cast<float>(sw.weight);
                    sum += w4[k];
                }
                if (sum > 1e-6f) w4 /= sum;
                else w4 = glm::vec4(1.0f, 0.0f, 0.0f, 0.0f);
            } else {
                w4 = glm::vec4(1.0f, 0.0f, 0.0f, 0.0f);
            }
            ap.joints4.push_back(j4);
            ap.weights4.push_back(w4);
        }
        ap.vertex_count = static_cast<uint32_t>(ap.rest_pos.size());
    }
    out.push_back(vertex);
    state.geometry.local_bounds.expand(world_pos);
    return cached;
}

bool NodeMesh::append_face(size_t face_index) {
    const auto& mesh = *node.mesh;
    const auto face = mesh.faces[face_index];
    if (face.num_indices < 3) return true;
    const size_t triangles = ufbx_triangulate_face(triangulated.data(), triangulated.size(), &mesh, face);
    if (!triangles) return false;
    const auto& material = state.material(face_material(node, face_index));
    auto& out = state.geometry.submeshes[material.submesh].indices;
    const auto& uv = texture_uvs(mesh, material.texture);
    for (size_t first = 0; first < triangles * 3; first += 3) {
        const auto a = append_corner(triangulated[first], material, uv);
        const auto b = append_corner(triangulated[first + 1], material, uv);
        const auto c = append_corner(triangulated[first + 2], material, uv);
        if (a == NoVertex || b == NoVertex || c == NoVertex) return false;
        out.push_back(a);
        out.push_back(mirrored ? c : b);
        out.push_back(mirrored ? b : c);
    }
    return true;
}

bool append_mesh(const ufbx_node& node, DecodeState& state) {
    const auto& mesh = *node.mesh;
    if (mesh.num_triangles == 0) return true;
    if (!mesh.vertex_position.exists || !mesh.vertex_normal.exists) return false;
    const auto& t = node.geometry_to_world;
    const auto basis = glm::mat3(vec3(t.cols[0]), vec3(t.cols[1]), vec3(t.cols[2]));
    const float determinant = glm::determinant(basis);
    if (!std::isfinite(determinant)) return false;
    const auto normals = determinant != 0 ? glm::transpose(glm::inverse(basis)) : glm::mat3(1);
    int skin_index = -1;
    if (state.anim_data && mesh.skin_deformers.count > 0) {
        const auto* skin = mesh.skin_deformers[0];
        skin_index = static_cast<int>(state.anim_data->skins.size());
        SceneAnimSkin dst;
        dst.joints.reserve(skin->clusters.count);
        dst.inverse_bind.reserve(skin->clusters.count);
        for (const auto* cluster : skin->clusters) {
            auto bit = cluster && cluster->bone_node ? state.node_to_idx.find(cluster->bone_node) : state.node_to_idx.end();
            dst.joints.push_back(bit != state.node_to_idx.end() ? bit->second : -1);
            dst.inverse_bind.push_back(cluster ? mat4_from_ufbx(cluster->geometry_to_bone) : glm::mat4(1.0f));
        }
        state.anim_data->skins.push_back(std::move(dst));
    }
    NodeMesh mesh_writer{node, state, normals, determinant < 0, skin_index,
                        std::vector<uint32_t>(mesh.num_indices, NoVertex),
                        std::vector<uint32_t>(mesh.max_face_triangles * 3)};
    for (size_t face = 0; face < mesh.faces.count; ++face) {
        if ((face & 4095u) == 0 && state.cancelled && state.cancelled()) return false;
        if (!mesh_writer.append_face(face)) return false;
    }
    if (state.anim_data) {
        for (auto& [_, ap] : mesh_writer.anim_prims) {
            if (ap.vertex_count > 0) state.anim_data->primitives.push_back(std::move(ap));
        }
    }
    return true;
}

} // namespace

bool load_fbx_scene(const std::string& local_path, SceneAssetGeometry& out, const CancelDecode& cancelled) {
    SceneAssetGeometry geometry;
    const auto scene = read_fbx(local_path, cancelled, out.error);
    if (!scene) return false;
    DecodeState state{geometry, path_from_utf8(local_path).parent_path(), cancelled};
    const bool has_anim = scene->anim_stacks.count > 0 || scene->skin_deformers.count > 0;
    if (has_anim) {
        state.anim_data = std::make_shared<SceneAssetAnimationData>();
        state.anim_data->nodes.reserve(scene->nodes.count);
        for (size_t ni = 0; ni < scene->nodes.count; ++ni) {
            const auto* node = scene->nodes[ni];
            state.node_to_idx[node] = static_cast<int>(ni);
            SceneAnimNode an;
            if (node->parent) {
                auto pit = state.node_to_idx.find(node->parent);
                if (pit != state.node_to_idx.end()) an.parent = pit->second;
            }
            const auto& xf = node->local_transform;
            an.has_trs = true;
            an.t = vec3(xf.translation);
            an.r = glm::quat(static_cast<float>(xf.rotation.w), static_cast<float>(xf.rotation.x),
                             static_cast<float>(xf.rotation.y), static_cast<float>(xf.rotation.z));
            an.s = vec3(xf.scale);
            state.anim_data->nodes.push_back(std::move(an));
        }
        if (scene->anim_stacks.count > 0) {
            const auto* stack = scene->anim_stacks[0];
            const double dur = std::max(0.0, stack->time_end - stack->time_begin);
            if (dur > 1e-4 && stack->anim) {
                const uint32_t samples = static_cast<uint32_t>(std::clamp<int>(static_cast<int>(std::ceil(dur * 30.0)) + 1, 2, 120));
                SceneAnimClip clip;
                clip.name = stack->name.length ? std::string(stack->name.data, stack->name.length) : "Take001";
                clip.duration = static_cast<float>(dur);
                for (size_t ni = 0; ni < scene->nodes.count; ++ni) {
                    const auto* node = scene->nodes[ni];
                    if (node->is_root) continue;
                    SceneAnimChannel ct{static_cast<int>(ni), SceneAnimPath::Translation, SceneAnimInterp::Linear, 3};
                    SceneAnimChannel cr{static_cast<int>(ni), SceneAnimPath::Rotation, SceneAnimInterp::Linear, 4};
                    SceneAnimChannel cs{static_cast<int>(ni), SceneAnimPath::Scale, SceneAnimInterp::Linear, 3};
                    bool t_varies = false, r_varies = false, s_varies = false;
                    ufbx_transform base{};
                    for (uint32_t k = 0; k < samples; ++k) {
                        const float rel = static_cast<float>(dur * static_cast<double>(k) / static_cast<double>(samples - 1));
                        const ufbx_transform xf = ufbx_evaluate_transform(stack->anim, node, stack->time_begin + rel);
                        if (k == 0) base = xf;
                        else {
                            t_varies |= std::abs(xf.translation.x - base.translation.x) + std::abs(xf.translation.y - base.translation.y) + std::abs(xf.translation.z - base.translation.z) > 1e-5;
                            r_varies |= std::abs(xf.rotation.x - base.rotation.x) + std::abs(xf.rotation.y - base.rotation.y) + std::abs(xf.rotation.z - base.rotation.z) + std::abs(xf.rotation.w - base.rotation.w) > 1e-5;
                            s_varies |= std::abs(xf.scale.x - base.scale.x) + std::abs(xf.scale.y - base.scale.y) + std::abs(xf.scale.z - base.scale.z) > 1e-5;
                        }
                        ct.times.push_back(rel);
                        ct.values.insert(ct.values.end(), {static_cast<float>(xf.translation.x), static_cast<float>(xf.translation.y), static_cast<float>(xf.translation.z)});
                        cr.times.push_back(rel);
                        cr.values.insert(cr.values.end(), {static_cast<float>(xf.rotation.x), static_cast<float>(xf.rotation.y), static_cast<float>(xf.rotation.z), static_cast<float>(xf.rotation.w)});
                        cs.times.push_back(rel);
                        cs.values.insert(cs.values.end(), {static_cast<float>(xf.scale.x), static_cast<float>(xf.scale.y), static_cast<float>(xf.scale.z)});
                    }
                    if (t_varies) clip.channels.push_back(std::move(ct));
                    if (r_varies) clip.channels.push_back(std::move(cr));
                    if (s_varies) clip.channels.push_back(std::move(cs));
                }
                if (!clip.channels.empty()) state.anim_data->clips.push_back(std::move(clip));
            }
        }
    }
    for (const auto* node : scene->nodes) {
        if (cancelled && cancelled()) return false;
        if (!visible_in_tree(*node)) continue;
        append_light(*node, geometry, &state);
        if (node->mesh && !append_mesh(*node, state)) {
            if (!cancelled || !cancelled()) out.error = "Cannot convert FBX mesh data";
            return false;
        }
    }
    if (state.anim_data) {
        state.anim_data->base_lights = geometry.lights;
        geometry.anim_data = std::move(state.anim_data);
    }
    for (auto& submesh : geometry.submeshes) {
        if (cancelled && cancelled()) return false;
        geometry.total_triangles += submesh.indices.size() / 3;
        if (!geometry.anim_data) build_scene_asset_lod(submesh, cancelled);
    }
    if (cancelled && cancelled()) return false;
    if (!geometry.total_triangles) {
        out.error = "FBX contains no visible triangle geometry";
        return false;
    }
    geometry.loaded = true;
    out = std::move(geometry);
    return true;
}

} // namespace e3d::dx12
