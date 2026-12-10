#include "scene/model_lod_sidecars.hpp"

#include "render/capture_export.hpp"
#include "scene/model_loader.hpp"
#include <meshoptimizer.h>

#include <algorithm>
#include <array>
#include <bit>
#include <cmath>
#include <cstring>
#include <fstream>
#include <limits>
#include <map>
#include <string_view>
#include <vector>

namespace e3d::dx12 {
namespace {

using Json = nlohmann::json;
using Bytes = std::vector<uint8_t>;

constexpr std::array<std::string_view, 3> kAssetIds{
    "numeric2d_short_neck_upright_lamps_v9c_rigid_display_no_hose_candidate",
    "airburst_four_fixed_lamps_visual_freeze_v3_candidate",
    "duckbill3d_direct_mount_upright_lamps_v9c_fullrange_follow_candidate",
};
constexpr std::array<double, 5> kBaselineErrors{.003, .01, .03, .1, .3};
constexpr std::array<double, 3> kIntermediateErrors{.015, .02, .025};
constexpr std::array<double, 8> kAllErrors{.003, .01, .015, .02, .025, .03, .1, .3};

Bytes read_bounded(const std::filesystem::path& path, std::streamoff limit) {
    std::ifstream file(path, std::ios::binary | std::ios::ate);
    if (!file) return {};
    const std::streamoff size = file.tellg();
    if (size <= 0 || size > limit) return {};
    Bytes bytes(static_cast<size_t>(size));
    file.seekg(0);
    if (!file.read(reinterpret_cast<char*>(bytes.data()), size)) return {};
    return bytes;
}

bool valid_manifest(const Json& manifest) {
    if (manifest.at("schema") != "qascade-precomputed-lod-v1" ||
        manifest.at("algorithm") != "meshoptimizer-v1.0" ||
        manifest.at("commit") != "73583c335e541c139821d0de2bf5f12960a04941" ||
        manifest.at("vendorSha256") != "b8fb6180d6ec894aa2a1a2b3c4415274f47e43d3f1fd5dc1c38177939f382db2" ||
        manifest.at("lockPolicy") != "screen_lod.protectedOutlet-v1" ||
        manifest.at("baselineErrors") != Json(kBaselineErrors) ||
        manifest.at("intermediateErrors") != Json(kIntermediateErrors)) return false;
    const auto& groups = manifest.at("groups");
    if (!groups.is_array() || groups.size() != kAssetIds.size()) return false;
    return std::all_of(kAssetIds.begin(), kAssetIds.end(), [&](const auto id) {
        return std::count_if(groups.begin(), groups.end(), [&](const auto& group) {
            return group.at("asset").template get_ref<const std::string&>() == id;
        }) == 1;
    });
}

template<class T>
bool matches_input(const Json& expected, const std::vector<T>& values, const char* type) {
    return expected.at("type") == type && expected.at("length") == values.size() &&
           expected.at("bytes") == values.size() * sizeof(T) &&
           expected.at("sha256") == sha256_hex(reinterpret_cast<const uint8_t*>(values.data()),
                                               values.size() * sizeof(T));
}

Json outlet_data(const Json& model, const Json& node) {
    const auto outlets = model.find("outlets");
    if (outlets == model.end() || !outlets->is_array() || outlets->empty()) return nullptr;
    const auto& outlet = outlets->front();
    if (outlet.at("node_id") != node) return nullptr;
    return {{"position", outlet.at("position_bind")},
            {"slotWidth", outlet.value("slot_width_reference", 0.0)}};
}

bool matches_ranges(const Json& rows, std::span<const std::pair<size_t, size_t>> ranges) {
    if (!rows.is_array() || rows.size() != ranges.size()) return false;
    return std::equal(ranges.begin(), ranges.end(), rows.begin(), [](const auto& range, const auto& row) {
        return row.is_array() && row.size() == 2 && row[0] == range.first && row[1] == range.second;
    });
}

using VertexKey = std::array<uint32_t, 9>;

struct IndexedGeometry {
    std::vector<PbrVertex> vertices;
    std::vector<uint32_t> indices;
    std::array<std::vector<float>, 3> attributes;
};

IndexedGeometry index_geometry(std::span<const std::pair<size_t, size_t>> ranges,
                               std::span<const float> raw, const ModelPartGroup& group) {
    IndexedGeometry indexed;
    indexed.vertices.reserve(group.vertices.size());
    indexed.indices.reserve(group.vertices.size());
    std::map<VertexKey, uint32_t> seen;
    size_t expanded = 0;
    for (const auto& [first, count] : ranges) {
        for (size_t v = first; v < first + count; ++v) {
            auto vertex = group.vertices[expanded++];
            VertexKey key{};
            for (size_t axis = 0; axis < 3; ++axis) {
                const double c = raw[v * 12 + 6 + axis];
                vertex.color[axis] = static_cast<float>(c <= .04045 ? c / 12.92
                                                                  : std::pow((c + .055) / 1.055, 2.4));
                key[axis] = std::bit_cast<uint32_t>(vertex.pos[axis]);
                key[axis + 3] = std::bit_cast<uint32_t>(vertex.normal[axis]);
                key[axis + 6] = std::bit_cast<uint32_t>(vertex.color[axis]);
            }
            const auto [entry, inserted] = seen.try_emplace(key, static_cast<uint32_t>(indexed.vertices.size()));
            indexed.indices.push_back(entry->second);
            if (!inserted) continue;
            indexed.vertices.push_back(vertex);
            const std::array<const float*, 3> streams{vertex.pos, vertex.normal, vertex.color};
            for (size_t stream = 0; stream < streams.size(); ++stream) {
                indexed.attributes[stream].insert(indexed.attributes[stream].end(), streams[stream],
                                                  streams[stream] + 3);
            }
        }
    }
    return indexed;
}

bool valid_input(const IndexedGeometry& indexed, const Json& record, const Bytes& locks) {
    constexpr std::array names{"position", "normal", "color"};
    const auto& inputs = record.at("inputs");
    for (size_t i = 0; i < names.size(); ++i) {
        const auto& layout = record.at("layout").at(names[i]);
        if (layout.at("itemSize") != 3 || layout.at("normalized") != false ||
            !matches_input(inputs.at(names[i]), indexed.attributes[i], "Float32Array")) return false;
    }
    if (indexed.vertices.size() <= 65536) {
        std::vector<uint16_t> indices;
        indices.reserve(indexed.indices.size());
        for (const auto index : indexed.indices) indices.push_back(static_cast<uint16_t>(index));
        if (!matches_input(inputs.at("indices"), indices, "Uint16Array")) return false;
    } else if (!matches_input(inputs.at("indices"), indexed.indices, "Uint32Array")) {
        return false;
    }
    if (locks.empty()) return inputs.at("locks").is_null();
    return matches_input(inputs.at("locks"), locks, "Uint8Array");
}

Bytes protected_outlet(const IndexedGeometry& indexed, const Json& outlet) {
    if (outlet.is_null()) return {};
    const auto position = outlet.at("position").get<std::array<double, 3>>();
    const glm::dvec3 center(position[0], position[1], position[2]);
    const double radius = std::max(.03, outlet.at("slotWidth").get<double>() * .5);
    Bytes locks;
    locks.reserve(indexed.vertices.size());
    for (const auto& vertex : indexed.vertices) {
        const glm::dvec3 delta = glm::dvec3(vertex.pos[0], vertex.pos[1], vertex.pos[2]) - center;
        locks.push_back(glm::dot(delta, delta) <= radius * radius);
    }
    return locks;
}

std::vector<ModelLodLevel> read_levels(const Json& record, std::span<const uint8_t> payload,
                                      size_t vertex_count, size_t index_count) {
    const auto& rows = record.at("levels");
    if (!rows.is_array() || rows.size() != kAllErrors.size() ||
        record.at("bytes") != payload.size() ||
        record.at("sha256") != sha256_hex(payload.data(), payload.size())) return {};
    std::vector<ModelLodLevel> levels;
    size_t offset = 0;
    for (size_t i = 0; i < kAllErrors.size(); ++i) {
        const auto& row = rows.at(i);
        const double target = kAllErrors[i];
        const bool baseline = std::find(kBaselineErrors.begin(), kBaselineErrors.end(), target) != kBaselineErrors.end();
        if (row.at("targetError") != target || row.at("baseline") != baseline ||
            row.at("endianness") != "LE" || row.at("offset") != offset) return {};
        const auto& type = row.at("type");
        if (type != "Uint16Array" && type != "Uint32Array") return {};
        const size_t stride = type == "Uint16Array" ? sizeof(uint16_t) : sizeof(uint32_t);
        const auto& length = row.at("length");
        if (!length.is_number_unsigned() || offset % stride != 0) return {};
        const auto count = length.get<size_t>();
        if (count == 0 || count % 3 != 0 || count >= static_cast<double>(index_count) * .9 ||
            count > (payload.size() - offset) / stride) return {};
        const size_t size = count * stride;
        const auto bytes = payload.subspan(offset, size);
        if (row.at("bytes") != size || row.at("sha256") != sha256_hex(bytes.data(), bytes.size())) return {};
        offset += size;

        const double relative = row.at("relativeError").get<double>();
        const double scale = row.at("scale").get<double>();
        const double error = row.at("lodError").get<double>();
        if (!std::isfinite(relative) || relative < 0 || !std::isfinite(scale) || scale <= 0 ||
            !std::isfinite(error) || error != relative * scale) return {};
        ModelLodLevel level;
        level.error = error;
        if (baseline) level.indices.reserve(count);
        for (size_t v = 0; v < count; ++v) {
            uint32_t index = 0;
            std::memcpy(&index, bytes.data() + v * stride, stride);
            if (index >= vertex_count) return {};
            if (baseline) level.indices.push_back(index);
        }
        if (baseline) levels.push_back(std::move(level));
    }
    if (offset != payload.size()) return {};
    return levels;
}

std::vector<ModelLodLevel> read_sidecar(const Json& manifest, const std::filesystem::path& directory,
                                       const std::string& asset, const std::string& lod, const Json& node,
                                       std::span<const std::pair<size_t, size_t>> ranges,
                                       const Json& outlet, const IndexedGeometry& indexed, const Bytes& locks) {
    if (manifest.is_null() || lod != "far" || node != 0 ||
        std::find(kAssetIds.begin(), kAssetIds.end(), asset) == kAssetIds.end()) return {};
    try {
        const auto& groups = manifest.at("groups");
        const auto record = std::find_if(groups.begin(), groups.end(), [&](const auto& candidate) {
            return candidate.at("asset") == asset;
        });
        if (record == groups.end()) return {};
        const auto filename = asset + ".bin";
        if (record->at("lod") != lod || record->at("node") != node ||
            !record->at("lamp").is_null() || record->at("file") != filename ||
            !matches_ranges(record->at("ranges"), ranges) || record->at("outlet") != outlet ||
            !valid_input(indexed, *record, locks)) return {};
        const auto payload = read_bounded(directory / filename, 262144);
        if (payload.empty()) return {};
        return read_levels(*record, payload, indexed.vertices.size(), indexed.indices.size());
    } catch (const Json::exception&) {
        return {};
    }
}

std::vector<ModelLodLevel> simplify_levels(const IndexedGeometry& indexed, const Bytes& locks) {
    constexpr size_t position_components = 3;
    constexpr std::array weights{1.0f, 1.0f, 1.0f, 1.0f, 1.0f, 1.0f};
    constexpr size_t position_stride = position_components * sizeof(float);
    constexpr size_t attribute_stride = weights.size() * sizeof(float);
    constexpr unsigned flags = meshopt_SimplifyLockBorder | meshopt_SimplifyPermissive;
    const size_t count = indexed.vertices.size();
    const size_t index_count = indexed.indices.size();
    const auto& [positions, normals, colors] = indexed.attributes;
    for (const auto& stream : indexed.attributes) {
        if (!std::all_of(stream.begin(), stream.end(), [](float value) { return std::isfinite(value); })) return {};
    }
    const double scale = meshopt_simplifyScale(positions.data(), count, position_stride);
    if (!std::isfinite(scale) || scale <= 0.0) return {};
    std::vector<float> attributes(count * weights.size());
    for (size_t i = 0; i < count; ++i) {
        auto* const attribute = attributes.data() + i * weights.size();
        std::copy_n(normals.data() + i * position_components, position_components, attribute);
        std::copy_n(colors.data() + i * position_components, position_components, attribute + position_components);
    }

    std::vector<ModelLodLevel> levels;
    std::vector<uint32_t> result(index_count);
    for (const double target : kBaselineErrors) {
        float relative_error = 0.0f;
        const size_t reduced = meshopt_simplifyWithAttributes(
            result.data(), indexed.indices.data(), index_count, positions.data(), count, position_stride,
            attributes.data(), attribute_stride, weights.data(), weights.size(),
            locks.empty() ? nullptr : locks.data(), 0, static_cast<float>(target), flags, &relative_error);
        if (reduced == 0 || reduced >= static_cast<double>(index_count) * .9) continue;
        if (reduced % 3 != 0 || !std::isfinite(relative_error) || relative_error < 0.0f) return {};
        const auto end = result.begin() + reduced;
        if (std::any_of(result.begin(), end, [count](uint32_t index) { return index >= count; })) return {};
        levels.push_back({std::vector<uint32_t>(result.begin(), end), relative_error * scale});
    }
    return levels;
}

} // namespace

ModelLodLibrary::ModelLodLibrary(const std::string& resource_root) {
    if (resource_root.empty() || std::endian::native != std::endian::little) return;
    directory_ = path_from_utf8(resource_root) / "resources" / "engine3d" / "lod-cache" / "v1";
    try {
        const auto input = read_bounded(directory_ / "manifest.json", 131072);
        if (input.empty()) return;
        auto manifest = Json::parse(input);
        if (valid_manifest(manifest)) manifest_ = std::move(manifest);
    } catch (const Json::exception&) {
        // Optional sidecars do not control availability of the authored mesh.
    }
}

void ModelLodLibrary::attach(const std::string& asset, const std::string& lod, const Json& model,
                             const Json& authored_node,
                             std::span<const std::pair<size_t, size_t>> ranges, std::span<const float> raw,
                             ModelPartGroup& group) const {
    if (group.lamp_index >= 0 || group.vertices.size() < 192 ||
        group.vertices.size() > std::numeric_limits<uint32_t>::max()) return;
    try {
        const auto outlet = outlet_data(model, authored_node);
        auto indexed = index_geometry(ranges, raw, group);
        if (indexed.vertices.size() < 192) return;
        const auto locks = protected_outlet(indexed, outlet);
        auto levels = read_sidecar(manifest_, directory_, asset, lod, authored_node, ranges, outlet, indexed, locks);
        if (levels.empty()) levels = simplify_levels(indexed, locks);
        if (levels.empty()) return;

        const glm::dvec3 center = (glm::dvec3(group.local_bounds.min_pt) + glm::dvec3(group.local_bounds.max_pt)) * .5;
        double radius_squared = 0.0;
        for (const auto& vertex : indexed.vertices) {
            const glm::dvec3 delta = glm::dvec3(vertex.pos[0], vertex.pos[1], vertex.pos[2]) - center;
            radius_squared = std::max(radius_squared, glm::dot(delta, delta));
        }
        group.lod_center = glm::vec3(center);
        group.lod_radius = static_cast<float>(std::sqrt(radius_squared));
        group.vertices = std::move(indexed.vertices);
        group.indices = std::move(indexed.indices);
        group.lod_levels = std::move(levels);
    } catch (const Json::exception&) {
        // A malformed or unmatched sidecar leaves the existing full mesh intact.
    }
}

} // namespace e3d::dx12
