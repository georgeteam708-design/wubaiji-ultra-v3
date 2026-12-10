#include "programme_visual_sources.hpp"

#include "../render/capture_export.hpp"

#include <nlohmann/json.hpp>
#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <unordered_map>
#include <unordered_set>

namespace e3d::dx12 {
namespace {
using Json = nlohmann::json;
constexpr int64_t kDayUs = 86'400'000'000LL;
constexpr size_t kMaxPoints = 100'000;
constexpr size_t kMaxPayloadBytes = 64u * 1024 * 1024;

const std::string& bounded_string(const Json& value, size_t maximum, bool allow_empty = false) {
    const auto& text = value.get_ref<const std::string&>();
    if ((!allow_empty && text.empty()) || text.size() > maximum || text.find('\0') != std::string::npos) {
        throw std::invalid_argument("Invalid programme visual identity or payload length");
    }
    return text;
}

int64_t integer(const Json& value, int64_t minimum, int64_t maximum) {
    if (!value.is_number_integer() ||
        (value.is_number_unsigned() && value.get<uint64_t>() > static_cast<uint64_t>(maximum))) {
        throw std::invalid_argument("Invalid programme visual integer");
    }
    const auto number = value.get<int64_t>();
    if (number < minimum || number > maximum) throw std::invalid_argument("Programme visual integer out of range");
    return number;
}

double number_in_range(const Json& value, double minimum, double maximum) {
    if (!value.is_number()) throw std::invalid_argument("Programme visual placement expects numbers");
    const auto number = value.get<double>();
    if (!std::isfinite(number) || number < minimum || number > maximum) {
        throw std::invalid_argument("Programme visual placement is out of range");
    }
    return number;
}

glm::vec3 vector3(const Json& row, double limit) {
    if (!row.is_array() || row.size() != 3) throw std::invalid_argument("Programme visual placement expects XYZ");
    return {number_in_range(row[0], -limit, limit), number_in_range(row[1], -limit, limit),
            number_in_range(row[2], -limit, limit)};
}

const Json& array(const Json& parent, const char* key, size_t max) {
    const auto& values = parent.at(key);
    if (!values.is_array() || values.size() > max) throw std::invalid_argument("Invalid programme visual array");
    return values;
}

void require_drone(const Json& value) {
    if (value.at("kind") != "drone") throw std::invalid_argument("Unsupported programme visual type");
}

using DronePackage = std::shared_ptr<const formats::Package>;

auto parse_packages(const Json& rows, std::stop_token stop) {
    std::unordered_map<std::string, DronePackage> packages;
    std::unordered_map<std::string, DronePackage> content;
    size_t bytes = 0;
    formats::Limits limits;
    limits.drones_only = true;
    limits.cancellation_context = &stop;
    limits.cancelled = [](const void* context) {
        return static_cast<const std::stop_token*>(context)->stop_requested();
    };
    for (const auto& row : rows) {
        if (stop.stop_requested()) throw std::invalid_argument("Programme visual publication cancelled");
        require_drone(row);
        if (row.at("format") != "e3d.visual") throw std::invalid_argument("Unsupported programme visual asset format");
        const auto& id = bounded_string(row.at("id"), 128);
        const auto& hash = bounded_string(row.at("sha256"), 64);
        const auto& payload = bounded_string(row.at("package"), limits.json_bytes);
        bytes += payload.size();
        if (bytes > kMaxPayloadBytes || hash.size() != 64 ||
            sha256_hex(reinterpret_cast<const uint8_t*>(payload.data()), payload.size()) != hash) {
            throw std::invalid_argument("Programme visual asset does not match its declared content");
        }
        auto [entry, new_content] = content.try_emplace(hash);
        if (new_content) entry->second = formats::parse(payload, {}, limits);
        if (!packages.try_emplace(id, entry->second).second) {
            throw std::invalid_argument("Repeated programme visual asset identity");
        }
    }
    return packages;
}
} // namespace

std::unique_ptr<ProgrammeVisualSources> ProgrammeVisualSources::parse(const Json& document, std::stop_token stop) {
    (void)integer(document.at("version"), 1, 1);
    auto result = std::make_unique<ProgrammeVisualSources>();
    result->token_ = bounded_string(document.at("token"), 128);
    result->programme_ = bounded_string(document.at("programmeId"), 128, true);
    result->revision_ = integer(document.at("revision"), 1, 9'007'199'254'740'991LL);
    const auto& asset_rows = array(document, "assets", 512);
    const auto& track_rows = array(document, "tracks", 128);
    const auto& binding_rows = array(document, "bindings", 512);
    if (result->programme_.empty() && !(asset_rows.empty() && track_rows.empty() && binding_rows.empty())) {
        throw std::invalid_argument("Programme visual sources require a programme identity");
    }
    const auto packages = parse_packages(asset_rows, stop);
    std::unordered_map<std::string, size_t> index;
    std::unordered_set<std::string> placed, clip_ids;
    for (const auto& row : track_rows) {
        require_drone(row);
        const auto& id = bounded_string(row.at("id"), 128);
        if (!index.try_emplace(id, result->tracks_.size()).second) {
            throw std::invalid_argument("Repeated programme visual track identity");
        }
        auto& track = result->tracks_.emplace_back();
        for (const auto& item : array(row, "clips", 16'384)) {
            if (!clip_ids.insert(bounded_string(item.at("id"), 128)).second || clip_ids.size() > 16'384) {
                throw std::invalid_argument("Repeated or excessive programme visual clips");
            }
            const auto asset = packages.find(bounded_string(item.at("assetId"), 128));
            if (asset == packages.end()) throw std::invalid_argument("Missing programme visual clip asset");
            const auto start = integer(item.at("startUs"), 0, kDayUs - 1);
            const auto duration = integer(item.at("durationUs"), 1, kDayUs - start);
            const auto& package = asset->second;
            const auto rate = package->tick_rate();
            const auto tail_us = ((package->duration_ticks() % rate) * 1'000'000 + rate / 2) / rate;
            const auto source_us = (package->duration_ticks() / rate) * 1'000'000 + tail_us;
            if (duration > source_us) throw std::invalid_argument("Programme visual clip is longer than its source");
            track.clips.push_back({start, start + duration, package});
        }
        std::stable_sort(track.clips.begin(), track.clips.end(),
                         [](const Clip& a, const Clip& b) { return a.start_us < b.start_us; });
    }
    for (const auto& row : binding_rows) {
        require_drone(row);
        if (!placed.insert(bounded_string(row.at("objectId"), 128)).second) {
            throw std::invalid_argument("Repeated programme visual object identity");
        }
        const auto slot = index.find(bounded_string(row.at("trackId"), 128));
        if (slot == index.end()) throw std::invalid_argument("Missing programme visual binding track");
        const auto& pose = row.at("pose");
        const auto position = vector3(pose.at("position"), 100'000.0);
        const auto rotation = vector3(pose.at("rotationDeg"), 1'000'000.0);
        const auto scale = static_cast<float>(number_in_range(pose.at("scale"), 0.001, 1000.0));
        const auto matrix = glm::translate(glm::mat4(1.0f), position) * mount_matrix_deg(rotation) *
                            glm::scale(glm::mat4(1.0f), glm::vec3(scale));
        result->tracks_[slot->second].placements.push_back({matrix, scale});
    }
    std::erase_if(result->tracks_, [](const Track& track) {
        return track.placements.empty() || track.clips.empty();
    });
    result->reserve_frame();
    return result;
}

void ProgrammeVisualSources::reserve_frame() {
    std::vector<std::pair<int64_t, int64_t>> deltas;
    for (const auto& track : tracks_) {
        for (const auto& clip : track.clips) {
            const auto count = static_cast<int64_t>(track.placements.size() * clip.asset->drone_count());
            deltas.emplace_back(clip.start_us, count);
            deltas.emplace_back(clip.end_us, -count);
        }
    }
    // End boundaries sort before starts, following the same half-open rule as the renderer.
    std::sort(deltas.begin(), deltas.end());
    int64_t limit = 0;
    int64_t active = 0;
    for (const auto& [_, delta] : deltas) {
        active += delta;
        limit = std::max(limit, active);
    }
    if (limit > kMaxPoints) throw std::invalid_argument("Programme visual points exceed renderer capacity");
    frame_.reserve(static_cast<size_t>(limit));
}

void ProgrammeVisualSources::render_clip(const Clip& clip, const Placement& placement, int64_t time_us) {
    struct Output {
        std::vector<GpuFxParticle>& frame;
        const Placement& pose;
    } output{frame_, placement};
    clip.asset->visit_drone_points({time_us - clip.start_us, 1'000'000}, &output,
        [](void* user, const formats::DronePoint& point) {
            if (point.emission == formats::Vec3{}) return;
            auto& target = *static_cast<Output*>(user);
            const auto world = target.pose.matrix * glm::vec4(point.position[0], point.position[1], point.position[2], 1.0f);
            const glm::vec3 rgb(point.emission[0], point.emission[1], point.emission[2]);
            const auto diameter = static_cast<float>(2.0 * point.radius) * target.pose.scale;
            target.frame.push_back({glm::vec4(glm::vec3(world), diameter), glm::vec4(0, 0, 0, 1),
                                    glm::vec4(rgb, 0)});
        });
}

std::span<const GpuFxParticle> ProgrammeVisualSources::sample(double show_seconds) {
    if (tracks_.empty() || !std::isfinite(show_seconds) || show_seconds < 0.0 || show_seconds >= 86'400.0) {
        frame_.clear();
        sampled_time_us_ = -1;
        return {};
    }
    const auto us = std::llround(show_seconds * 1'000'000.0);
    if (us == sampled_time_us_) return frame_;
    sampled_time_us_ = us;
    frame_.clear();
    for (const auto& track : tracks_) {
        for (const auto& clip : track.clips) {
            if (clip.start_us > us) break;
            if (clip.end_us <= us) continue;
            for (const auto& placement : track.placements) render_clip(clip, placement, us);
        }
    }
    return frame_;
}

} // namespace e3d::dx12
