#include "scene/programme_visual_sources_v2.hpp"
#include "render/capture_export.hpp"

#include <glm/gtc/matrix_transform.hpp>

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <unordered_set>

namespace e3d::dx12 {
namespace {

using Json = nlohmann::json;
constexpr int64_t kDayUs = 86'400'000'000LL;
constexpr size_t kMaxParticles = 100'000;
constexpr double kTwoPi = 6.28318530717958647692;
constexpr double kGoldenAngle = 2.39996322972865332;

uint32_t hash_u32(uint32_t x) noexcept {
    x ^= x >> 16;
    x *= 0x7feb352du;
    x ^= x >> 15;
    x *= 0x846ca68bu;
    x ^= x >> 16;
    return x;
}

double hash_01(uint32_t seed, uint32_t index, uint32_t channel) noexcept {
    const uint32_t h = hash_u32(seed ^ (index * 0x9e3779b9u) ^ (channel * 0x85ebca6bu));
    return static_cast<double>(h) / 4294967296.0;
}

glm::vec3 drag_ballistic(
    const glm::vec3& origin,
    const glm::vec3& v0,
    const glm::vec3& acc,
    double dt,
    double drag_k
) noexcept {
    if (dt <= 0.0) return origin;
    if (drag_k <= 1e-4) {
        const float fdt = static_cast<float>(dt);
        return origin + v0 * fdt + acc * (0.5f * fdt * fdt);
    }
    const double e = std::exp(-drag_k * dt);
    const double inv_k = 1.0 / drag_k;
    const float vel_coeff = static_cast<float>((1.0 - e) * inv_k);
    const float acc_coeff = static_cast<float>((dt - (1.0 - e) * inv_k) * inv_k);
    return origin + v0 * vel_coeff + acc * acc_coeff;
}

glm::vec3 to_vec3(const formats::Vec3& v) noexcept {
    return {static_cast<float>(v[0]), static_cast<float>(v[1]), static_cast<float>(v[2])};
}

glm::mat4 mount_deg(const glm::vec3& deg) {
    glm::mat4 m(1.0f);
    m = glm::rotate(m, glm::radians(deg.y), glm::vec3(0.0f, 1.0f, 0.0f));
    m = glm::rotate(m, glm::radians(deg.x), glm::vec3(1.0f, 0.0f, 0.0f));
    m = glm::rotate(m, glm::radians(deg.z), glm::vec3(0.0f, 0.0f, 1.0f));
    return m;
}

const std::string& bounded_str(const Json& value, size_t maximum, bool allow_empty = false) {
    const auto& text = value.get_ref<const std::string&>();
    if ((!allow_empty && text.empty()) || text.size() > maximum || text.find('\0') != std::string::npos) {
        throw std::invalid_argument("Invalid programme visual string");
    }
    return text;
}

int64_t int_range(const Json& value, int64_t lo, int64_t hi) {
    if (!value.is_number_integer()) throw std::invalid_argument("Expected integer");
    const auto n = value.get<int64_t>();
    if (n < lo || n > hi) throw std::invalid_argument("Integer out of range");
    return n;
}

double num_range(const Json& value, double lo, double hi) {
    if (!value.is_number()) throw std::invalid_argument("Expected number");
    const auto n = value.get<double>();
    if (!std::isfinite(n) || n < lo || n > hi) throw std::invalid_argument("Number out of range");
    return n;
}

glm::vec3 vec3_range(const Json& row, double limit) {
    if (!row.is_array() || row.size() != 3) throw std::invalid_argument("Expected vec3");
    return {num_range(row[0], -limit, limit), num_range(row[1], -limit, limit), num_range(row[2], -limit, limit)};
}

struct ParsedAsset {
    std::string kind;
    std::shared_ptr<const formats::Package> package;
    std::string project_key;
    std::string sha256;
    std::string local_path;
    int64_t duration_us = 0;
};

} // namespace

std::unique_ptr<ProgrammeVisualSourcesV2> ProgrammeVisualSourcesV2::parse(const Json& doc, std::stop_token stop) {
    (void)int_range(doc.at("version"), 1, 1);
    auto out = std::make_unique<ProgrammeVisualSourcesV2>();
    out->token_ = bounded_str(doc.at("token"), 128);
    out->programme_ = bounded_str(doc.at("programmeId"), 128, true);
    out->revision_ = static_cast<uint64_t>(int_range(doc.at("revision"), 1, 9'007'199'254'740'991LL));

    formats::Limits limits;
    limits.drones_only = false;
    limits.cancellation_context = &stop;
    limits.cancelled = [](const void* ctx) { return static_cast<const std::stop_token*>(ctx)->stop_requested(); };

    std::unordered_map<std::string, ParsedAsset> assets;
    for (const auto& row : doc.at("assets")) {
        if (stop.stop_requested()) throw std::invalid_argument("Cancelled");
        const auto& id = bounded_str(row.at("id"), 128);
        const auto& kind = bounded_str(row.at("kind"), 32);
        const auto& fmt = bounded_str(row.at("format"), 64);
        const auto& hash = bounded_str(row.at("sha256"), 64);
        ParsedAsset entry;
        entry.kind = kind;
        entry.sha256 = hash;
        if ((kind == "drone" || kind == "firework" || kind == "laser") && fmt == "e3d.visual") {
            const auto& pkg = bounded_str(row.at("package"), limits.json_bytes);
            if (hash.size() == 64 &&
                sha256_hex(reinterpret_cast<const uint8_t*>(pkg.data()), pkg.size()) != hash) {
                throw std::invalid_argument("Programme visual asset does not match its declared sha256");
            }
            entry.package = formats::parse(pkg, {}, limits);
            const auto rate = entry.package->tick_rate();
            const auto tail_us = ((entry.package->duration_ticks() % rate) * 1'000'000 + rate / 2) / rate;
            entry.duration_us = (entry.package->duration_ticks() / rate) * 1'000'000 + tail_us;
        } else if (kind == "video" && fmt == "video-file") {
            entry.project_key = bounded_str(row.at("projectKey"), 256);
            entry.duration_us = int_range(row.at("durationUs"), 1, kDayUs);
            if (auto lp = row.find("localPath"); lp != row.end() && lp->is_string()) {
                entry.local_path = bounded_str(*lp, 2048, true);
            }
        } else {
            throw std::invalid_argument("Unsupported visual asset kind or format");
        }
        if (!assets.try_emplace(id, std::move(entry)).second) throw std::invalid_argument("Duplicate asset id");
    }

    for (const auto& row : doc.at("tracks")) {
        const auto& tid = bounded_str(row.at("id"), 128);
        const auto& kind = bounded_str(row.at("kind"), 32);
        if (!out->track_index_.try_emplace(tid, out->tracks_.size()).second) {
            throw std::invalid_argument("Duplicate track id");
        }
        auto& track = out->tracks_.emplace_back();
        track.id = tid;
        track.kind = kind;
        for (const auto& item : row.at("clips")) {
            const auto& aid = bounded_str(item.at("assetId"), 128);
            const auto it = assets.find(aid);
            if (it == assets.end()) throw std::invalid_argument("Missing clip asset");
            const auto start_us = int_range(item.at("startUs"), 0, kDayUs - 1);
            const auto dur_us = int_range(item.at("durationUs"), 1, kDayUs - start_us);
            if (dur_us > it->second.duration_us) throw std::invalid_argument("Clip exceeds asset duration");
            track.clips.push_back({start_us, start_us + dur_us, aid, it->second.package,
                                   it->second.project_key, it->second.sha256, it->second.local_path});
        }
        std::stable_sort(track.clips.begin(), track.clips.end(),
                         [](const Clip& a, const Clip& b) { return a.start_us < b.start_us; });
    }

    for (const auto& row : doc.at("bindings")) {
        const auto slot = out->track_index_.find(bounded_str(row.at("trackId"), 128));
        if (slot == out->track_index_.end()) throw std::invalid_argument("Missing binding track");
        const auto& pose = row.at("pose");
        const auto pos = vec3_range(pose.at("position"), 100'000.0);
        const auto rot = vec3_range(pose.at("rotationDeg"), 1'000'000.0);
        const auto scale = static_cast<float>(num_range(pose.at("scale"), 0.0001, 10'000.0));
        const auto matrix = glm::translate(glm::mat4(1.0f), pos) * mount_deg(rot) *
                            glm::scale(glm::mat4(1.0f), glm::vec3(scale));
        const bool default_refl = (out->tracks_[slot->second].kind == "drone");
        Placement placed{matrix, scale, 1.0f, default_refl};
        if (auto extras = row.find("extras"); extras != row.end() && extras->is_object()) {
            if (auto b = extras->find("brightness"); b != extras->end()) {
                placed.brightness = static_cast<float>(num_range(*b, 0.0, 100.0));
            }
            if (auto wr = extras->find("water_reflection"); wr != extras->end() && wr->is_boolean()) {
                placed.water_reflection = wr->get<bool>();
            }
            if (auto orig = extras->find("origin"); orig != extras->end() && orig->is_array()) {
                placed.laser_origin = vec3_range(*orig, 100'000.0);
                placed.has_laser_origin = true;
            }
            if (auto hz = extras->find("beam_haze"); hz != extras->end()) {
                placed.laser_beam_haze = static_cast<float>(num_range(*hz, 0.0, 5.0));
            }
            if (auto dg = extras->find("drag"); dg != extras->end()) {
                placed.firework_drag = static_cast<float>(num_range(*dg, 0.0, 10.0));
            }
            if (auto gl = extras->find("glitter"); gl != extras->end() && gl->is_boolean()) {
                placed.has_glitter = gl->get<bool>();
            }
            if (auto dv = extras->find("beam_divergence_mrad"); dv != extras->end()) {
                placed.laser_divergence_mrad = static_cast<float>(num_range(*dv, 0.05, 50.0));
            }
            if (auto af = extras->find("aperture_flare"); af != extras->end()) {
                placed.laser_aperture_flare = static_cast<float>(num_range(*af, 0.0, 10.0));
            }
            if (auto sp = extras->find("surface_project"); sp != extras->end() && sp->is_boolean()) {
                placed.laser_surface_project = sp->get<bool>();
            }
            if (auto ce = extras->find("color_end"); ce != extras->end() && ce->is_array()) {
                placed.laser_color_end = vec3_range(*ce, 100.0);
                placed.has_laser_color_end = true;
            }
            if (auto ss = extras->find("smoke_scale"); ss != extras->end()) {
                placed.smoke_scale = static_cast<float>(num_range(*ss, 0.0, 10.0));
            }
            if (auto fs = extras->find("flash_scale"); fs != extras->end()) {
                placed.flash_scale = static_cast<float>(num_range(*fs, 0.0, 10.0));
            }
            if (auto dt = extras->find("drone_trail"); dt != extras->end()) {
                placed.drone_trail = static_cast<float>(num_range(*dt, 0.0, 5.0));
            }
        }
        out->tracks_[slot->second].placements.push_back(placed);
    }
    std::erase_if(out->tracks_, [](const Track& t) { return t.clips.empty() || t.placements.empty(); });
    out->track_index_.clear();
    for (size_t i = 0; i < out->tracks_.size(); ++i) out->track_index_[out->tracks_[i].id] = i;
    return out;
}

void ProgrammeVisualSourcesV2::eval_drone(const Clip& clip, const Placement& pose, int64_t time_us) {
    if (!clip.package) return;
    struct Ctx {
        std::vector<VisualFxParticle>& out;
        std::vector<VisualDroneAirframe>& frames;
        std::vector<VisualFxParticle>& trails;
        const Placement& pose;
    } ctx{drone_frame_, drone_airframes_, firework_frame_, pose};
    clip.package->visit_drone_points({time_us - clip.start_us, 1'000'000}, &ctx,
        [](void* user, const formats::DronePoint& pt) {
            if (pt.emission == formats::Vec3{}) return;
            auto& target = *static_cast<Ctx*>(user);
            if (target.out.size() >= kMaxParticles) return;
            const auto world_pos = glm::vec3(target.pose.matrix * glm::vec4(
                static_cast<float>(pt.position[0]), static_cast<float>(pt.position[1]), static_cast<float>(pt.position[2]), 1.0f));
            const auto d = static_cast<float>(2.0 * pt.radius) * target.pose.scale;
            const glm::vec3 rgb(
                static_cast<float>(pt.emission[0]),
                static_cast<float>(pt.emission[1]),
                static_cast<float>(pt.emission[2]));
            const float refl_flag = target.pose.water_reflection ? 1.0f : 0.0f;
            target.out.push_back({glm::vec4(world_pos, d), glm::vec4(0, 0, 0, 1),
                                  glm::vec4(rgb * target.pose.brightness, refl_flag), glm::vec4(0)});

            if (target.frames.size() < 16'384u) {
                const glm::vec3 v_world = glm::mat3(target.pose.matrix) * to_vec3(pt.velocity);
                const float horiz_spd = std::hypot(v_world.x, v_world.z);
                const float yaw = pt.has_yaw
                    ? static_cast<float>(pt.yaw)
                    : (horiz_spd > 0.25f ? std::atan2(v_world.x, v_world.z) : 0.0f);
                const glm::vec3 fwd(std::sin(yaw), 0.0f, std::cos(yaw));
                const glm::vec3 right(std::cos(yaw), 0.0f, -std::sin(yaw));
                const float pitch = std::clamp(glm::dot(v_world, fwd) * 0.065f, -0.48f, 0.48f);
                const float roll = std::clamp(-glm::dot(v_world, right) * 0.065f, -0.48f, 0.48f);
                const float air_scale = std::clamp(static_cast<float>(pt.radius) * 1.15f * target.pose.scale, 0.24f, 2.4f);
                glm::mat4 m = glm::translate(glm::mat4(1.0f), world_pos);
                m = glm::rotate(m, yaw, glm::vec3(0.0f, 1.0f, 0.0f));
                m = glm::rotate(m, roll, glm::vec3(0.0f, 0.0f, 1.0f));
                m = glm::rotate(m, pitch, glm::vec3(1.0f, 0.0f, 0.0f));
                m = glm::scale(m, glm::vec3(air_scale));
                const glm::mat4 prev_m = glm::translate(glm::mat4(1.0f), -v_world * (1.0f / 60.0f)) * m;
                const float lum = std::max(0.85f, target.pose.brightness * 1.5f);
                target.frames.push_back({m, prev_m, glm::vec4(rgb * lum, lum), air_scale, target.pose.water_reflection});

                if (target.pose.drone_trail > 0.01f && horiz_spd > 0.4f && target.trails.size() < kMaxParticles) {
                    const glm::vec3 tail_pos = world_pos - v_world * (0.28f * target.pose.drone_trail);
                    target.trails.push_back({
                        glm::vec4(world_pos, d * 0.085f),
                        glm::vec4(tail_pos, 0.62f),
                        glm::vec4(rgb * (target.pose.brightness * 0.72f), refl_flag),
                        glm::vec4(1.0f, 0.12f, 0.0f, 0.0f)});
                }
            }
        });
}

void ProgrammeVisualSourcesV2::eval_firework(const Clip& clip, const Placement& pose, int64_t time_us) {
    if (!clip.package) return;
    const auto& bursts = clip.package->bursts();
    const float refl_flag = pose.water_reflection ? 1.0f : 0.0f;
    if (bursts.empty()) {
        const auto frame = clip.package->evaluate({time_us - clip.start_us, 1'000'000});
        for (const auto& p : frame.fireworks) {
            if (firework_frame_.size() >= kMaxParticles) break;
            const auto head = glm::vec3(pose.matrix * glm::vec4(p.position[0], p.position[1], p.position[2], 1.0f));
            const auto tail = glm::vec3(pose.matrix * glm::vec4(p.previous[0], p.previous[1], p.previous[2], 1.0f));
            const auto d = static_cast<float>(2.0 * p.radius) * pose.scale;
            const glm::vec3 rgb = to_vec3(p.emission) * pose.brightness;
            firework_frame_.push_back({
                glm::vec4(head, d), glm::vec4(tail, 1.0f), glm::vec4(rgb, refl_flag), glm::vec4(1.0f, 1.15f, 0.0f, 0.0f)});
        }
        return;
    }

    const double rate = static_cast<double>(std::max<uint32_t>(1u, clip.package->tick_rate()));
    const double local_sec = static_cast<double>(time_us - clip.start_us) * 1e-6;
    const glm::vec3 ember_cool(1.0f, 0.28f, 0.04f);
    const glm::vec3 white_hot(1.0f, 0.96f, 0.86f);

    auto push_star_trail = [&](const glm::vec3& origin_l, const glm::vec3& v0, const glm::vec3& acc,
                               double drag_k, double age_s, double t_span, float d,
                               const glm::vec3& col_start, const glm::vec3& col_end,
                               double norm_life, float star_fade, float bloom, float glitter_gain) {
        if (firework_frame_.size() + 2 >= kMaxParticles || star_fade <= 0.01f) return;
        const double t_tail = std::max(0.0, age_s - t_span);
        const double t_mid = 0.5 * (t_tail + age_s);
        const glm::vec3 p_tail = glm::vec3(pose.matrix * glm::vec4(drag_ballistic(origin_l, v0, acc, t_tail, drag_k), 1.0f));
        const glm::vec3 p_mid  = glm::vec3(pose.matrix * glm::vec4(drag_ballistic(origin_l, v0, acc, t_mid,  drag_k), 1.0f));
        const glm::vec3 p_head = glm::vec3(pose.matrix * glm::vec4(drag_ballistic(origin_l, v0, acc, age_s,  drag_k), 1.0f));

        const float cool_t = static_cast<float>(std::pow(std::clamp(norm_life, 0.0, 1.0), 1.25));
        glm::vec3 col = glm::mix(col_start, col_end, cool_t);
        if (norm_life < 0.14) {
            col = glm::mix(white_hot * pose.brightness, col, static_cast<float>(norm_life / 0.14));
        }
        const float head_alpha = star_fade * glitter_gain;
        firework_frame_.push_back({
            glm::vec4(p_mid, d * 0.72f), glm::vec4(p_tail, std::clamp(star_fade * 0.52f, 0.0f, 1.0f)),
            glm::vec4(col * 0.58f, refl_flag), glm::vec4(1.0f, bloom * 0.28f, 0.0f, 0.0f)});
        firework_frame_.push_back({
            glm::vec4(p_head, d * 1.15f), glm::vec4(p_mid, std::clamp(head_alpha, 0.0f, 1.45f)),
            glm::vec4(col * glitter_gain, refl_flag), glm::vec4(1.0f, bloom, 0.0f, 0.0f)});
    };

    for (size_t bi = 0; bi < bursts.size(); ++bi) {
        const auto& b = bursts[bi];
        if (b.duration <= 0 || b.count == 0) continue;
        const double b_start = static_cast<double>(b.start) / rate;
        const double b_dur = static_cast<double>(b.duration) / rate;
        const double dt = local_sec - b_start;
        if (dt < 0.0) continue;

        const double smoke_dur = b_dur * 1.45;
        if (dt > smoke_dur) continue;

        const glm::vec3 origin = to_vec3(b.origin);
        const glm::vec3 vel = to_vec3(b.velocity);
        const glm::vec3 base_rgb = to_vec3(b.emission) * pose.brightness;
        const glm::vec3 end_rgb = b.has_color_end
            ? (to_vec3(b.color_end) * pose.brightness)
            : glm::mix(base_rgb, ember_cool * pose.brightness, 0.65f);
        const float base_d = static_cast<float>(2.0 * std::max(0.05, b.radius)) * pose.scale;
        const uint32_t seed = b.seed ^ static_cast<uint32_t>(bi * 2654435761u);
        const std::string& pat = b.pattern;

        // Dynamic smoke plume illuminated during flash & cooling into twilight smoke
        if (b.smoke_density > 0.01 && pose.smoke_scale > 0.01f && smoke_frame_.size() + 4 < 8192u) {
            const float smoke_life = static_cast<float>(std::clamp(dt / smoke_dur, 0.0, 1.0));
            const float smoke_fade = (smoke_life < 0.12f ? smoke_life / 0.12f : std::pow(1.0f - smoke_life, 0.85f));
            const float flash_lit = smoke_life < 0.35f ? (1.0f - smoke_life / 0.35f) : 0.0f;
            const glm::vec3 plume_col = glm::mix(glm::vec3(0.20f, 0.23f, 0.28f),
                glm::normalize(glm::max(base_rgb, glm::vec3(0.1f))) * 1.25f, flash_lit * 0.72f);
            for (uint32_t p = 0; p < 4u; ++p) {
                const glm::vec3 off(
                    static_cast<float>((hash_01(seed, p, 10u) - 0.5) * 2.2),
                    static_cast<float>(dt * 0.85 + hash_01(seed, p, 11u) * 1.1),
                    static_cast<float>((hash_01(seed, p, 12u) - 0.5) * 2.2));
                const glm::vec3 sw = glm::vec3(pose.matrix * glm::vec4(origin + vel * static_cast<float>(std::min(dt, 0.25)) + off, 1.0f));
                const float sz = (2.6f + static_cast<float>(dt) * 1.45f) * pose.scale * static_cast<float>(b.smoke_density);
                const float sa = std::clamp(0.24f * smoke_fade * static_cast<float>(b.smoke_density) * pose.smoke_scale, 0.0f, 0.65f);
                smoke_frame_.push_back({glm::vec4(sw, sz), glm::vec4(0.0f, 0.0f, 0.0f, sa), glm::vec4(plume_col, 2.0f)});
            }
        }

        if (dt > b_dur) continue;
        const double life = std::clamp(dt / b_dur, 0.0, 1.0);
        const float fade = static_cast<float>(life < 0.08 ? (life / 0.08) : std::pow(1.0 - life, 0.68));
        if (fade <= 0.01f) continue;

        // Dynamic peak-flash point light illuminating 3D castles, water & fountains
        if (b.flash_intensity > 0.01 && pose.flash_scale > 0.01f && life < 0.30 && flash_lamps_frame_.size() < 64u) {
            const float fl = static_cast<float>(1.0 - life / 0.30);
            const float power = static_cast<float>(b.flash_intensity) * pose.flash_scale * (fl * fl) * 380.0f;
            const glm::vec3 burst_w = glm::vec3(pose.matrix * glm::vec4(origin, 1.0f));
            const glm::vec3 fcol = glm::mix(base_rgb, white_hot, 0.45f);
            flash_lamps_frame_.push_back({
                glm::vec4(burst_w, 2.5f),
                glm::vec4(0.0f, -1.0f, 0.0f, 0.0f),
                glm::vec4(fcol, power),
                glm::vec4(-2.0f, -2.0f, 110.0f, 0.0f)});
        }

        const bool is_heavy_droop = (pat == "willow" || pat == "kamuro" || pat == "brocade_crown" ||
                                     pat == "horsetail" || pat == "waterfall" || pat == "palm");
        const glm::vec3 acc = (std::abs(b.acceleration[0]) + std::abs(b.acceleration[1]) + std::abs(b.acceleration[2])) > 1e-4
            ? to_vec3(b.acceleration)
            : glm::vec3(0.0f, is_heavy_droop ? -8.4f : -6.5f, 0.0f);
        const double star_k = std::max(0.20, b.drag > 0.0 ? b.drag : static_cast<double>(pose.firework_drag)) *
                              (is_heavy_droop ? 0.72 : 1.0);
        const double trail_span = std::clamp(
            std::max(is_heavy_droop ? 0.58 : 0.16, b.trail_seconds), 0.10, is_heavy_droop ? 1.15 : 0.75);
        const bool want_glitter = (b.glitter >= 0.0) ? (b.glitter > 0.5) : pose.has_glitter;
        const bool is_strobe = (pat == "strobe" || pat == "strobe_pot");

        if (pat == "flame_jet" || pat == "fireball") {
            // Seamless roaring flame tongue: continuous overlapping HDR core ribbons + dense soft heat plumes (ZERO bead-string dots!)
            const uint32_t segs = std::clamp(b.count, 10u, 28u);
            const double max_age = std::min(dt, 0.48);
            glm::vec3 prev_w = glm::vec3(pose.matrix * glm::vec4(origin, 1.0f));
            for (uint32_t s = 1; s <= segs; ++s) {
                const float u = static_cast<float>(s) / static_cast<float>(segs);
                const double age_s = max_age * static_cast<double>(u);
                const float sway = std::sin(static_cast<float>(dt * 12.0 + u * 6.0 + static_cast<double>(seed & 31u))) * 0.14f * u;
                const glm::vec3 p_loc = origin + vel * static_cast<float>(age_s) + glm::vec3(sway, age_s * 1.45, sway * 0.6f);
                const glm::vec3 cur_w = glm::vec3(pose.matrix * glm::vec4(p_loc, 1.0f));
                const float sf = (1.0f - u * 0.78f) * fade;
                const glm::vec3 flame_col = glm::mix(white_hot * pose.brightness, glm::mix(base_rgb, ember_cool * pose.brightness, u), std::pow(u, 0.55f));
                if (firework_frame_.size() < kMaxParticles) {
                    firework_frame_.push_back({
                        glm::vec4(cur_w, base_d * (1.85f + u * 1.65f)),
                        glm::vec4(prev_w, std::clamp(sf * 1.15f, 0.0f, 1.25f)),
                        glm::vec4(flame_col * sf, refl_flag),
                        glm::vec4(0.0f, 0.85f * (1.0f - u * 0.5f), 0.0f, 0.0f)});
                }
                if (smoke_frame_.size() < 8192u && (s % 2u == 0u)) {
                    smoke_frame_.push_back({
                        glm::vec4(cur_w, base_d * (4.6f + u * 3.8f)),
                        glm::vec4(0.0f, 0.0f, 0.0f, sf * 0.42f),
                        glm::vec4(glm::mix(base_rgb, ember_cool, u), 1.0f)});
                }
                prev_w = cur_w;
            }
            continue;
        }

        const bool is_comet_lift = (pat == "comet" || (pat == "salute" && b.count <= 4u)) ||
                                   (pat.empty() && b.spread <= 0.12 && b.count <= 4u);
        if (is_comet_lift) {
            // Smooth 6-segment continuous curved parabolic mortar ascent ribbon + fine glittering micro-sparks (ZERO dotted beads!)
            const double lift_k = std::max(0.10, star_k * 0.32);
            const double span = std::min(dt, std::max(0.24, b.trail_seconds * 1.35));
            constexpr uint32_t kCurveSegs = 6u;
            for (uint32_t c = 0; c < kCurveSegs && firework_frame_.size() < kMaxParticles; ++c) {
                const double f0 = static_cast<double>(c) / static_cast<double>(kCurveSegs);
                const double f1 = static_cast<double>(c + 1u) / static_cast<double>(kCurveSegs);
                const double t0 = std::max(0.0, dt - span * (1.0 - f0));
                const double t1 = std::max(0.0, dt - span * (1.0 - f1));
                const glm::vec3 p0 = glm::vec3(pose.matrix * glm::vec4(drag_ballistic(origin, vel, acc, t0, lift_k), 1.0f));
                const glm::vec3 p1 = glm::vec3(pose.matrix * glm::vec4(drag_ballistic(origin, vel, acc, t1, lift_k), 1.0f));
                const float u = static_cast<float>(f1);
                const glm::vec3 seg_col = glm::mix(ember_cool * pose.brightness, glm::mix(base_rgb, white_hot * pose.brightness, 0.55f), u) * (fade * (0.28f + 0.72f * u));
                firework_frame_.push_back({
                    glm::vec4(p1, base_d * (0.55f + 0.95f * u)),
                    glm::vec4(p0, std::clamp(0.35f + 0.65f * u, 0.0f, 1.0f)),
                    glm::vec4(seg_col, refl_flag),
                    glm::vec4(1.0f, c + 1u == kCurveSegs ? 1.85f : 0.35f * u, 0.0f, 0.0f)});
            }
            constexpr uint32_t kLiftSparks = 24u;
            for (uint32_t s = 0; s < kLiftSparks && firework_frame_.size() < kMaxParticles; ++s) {
                const double age_s = 0.012 * static_cast<double>(s + 1u);
                if (dt <= age_s) break;
                const glm::vec3 spawn = drag_ballistic(origin, vel, acc, dt - age_s, lift_k);
                const float r_ang = static_cast<float>(hash_01(seed, s, 0u) * kTwoPi);
                const float r_spd = 0.45f + static_cast<float>(hash_01(seed, s, 1u)) * 1.45f;
                const glm::vec3 s_vel(std::cos(r_ang) * r_spd, -1.6f + static_cast<float>(hash_01(seed, s, 2u)) * 1.0f, std::sin(r_ang) * r_spd);
                const float sf = static_cast<float>(1.0 - static_cast<double>(s) / kLiftSparks) * fade;
                const glm::vec3 sp_end = spawn + s_vel * static_cast<float>(age_s * 0.42);
                const glm::vec3 hw = glm::vec3(pose.matrix * glm::vec4(sp_end, 1.0f));
                const glm::vec3 tw = glm::vec3(pose.matrix * glm::vec4(spawn, 1.0f));
                const glm::vec3 spark_col = glm::mix(base_rgb, ember_cool * pose.brightness, static_cast<float>(s) / kLiftSparks) * sf * 0.72f;
                firework_frame_.push_back({
                    glm::vec4(hw, base_d * 0.42f), glm::vec4(tw, 0.78f),
                    glm::vec4(spark_col, refl_flag), glm::vec4(1.0f, 0.45f, 0.0f, 0.0f)});
            }
            continue;
        }

        const float shell_speed = (b.spread > 0.15) ? static_cast<float>(b.spread) : std::max(4.0f, glm::length(vel));
        const uint32_t emit_count = std::min<uint32_t>(b.count, pat == "dahlia" ? 64u : 2500u);
        const float star_d = pat == "dahlia" ? (base_d * 1.75f) : (pat == "salute" ? base_d * 1.5f : base_d);
        const bool is_planar = (pat == "ring" || pat == "double_ring" || pat == "saturn" || pat == "wheel" ||
                                pat == "pattern_heart" || pat == "pattern_star" || pat == "pattern_smiley" || pat == "pattern_custom");
        const bool is_cone = (pat == "mine" || pat == "roman_candle" || pat == "cake" || pat == "fan_cake" ||
                              pat == "z_cake" || pat == "w_cake" || pat == "gerb" || pat == "cold_spark" || pat == "strobe_pot");
        const bool is_split = (pat == "crossette" || pat == "crackle" || pat == "time_rain");

        // Orthonormal basis for planar / ring bursts
        glm::vec3 axis = to_vec3(b.ring_axis);
        if (glm::dot(axis, axis) < 1e-4f) axis = {0.0f, 0.0f, 1.0f};
        axis = glm::normalize(axis);
        const glm::vec3 helper = std::abs(axis.y) < 0.9f ? glm::vec3(0.0f, 1.0f, 0.0f) : glm::vec3(1.0f, 0.0f, 0.0f);
        const glm::vec3 right_b = glm::normalize(glm::cross(helper, axis));
        const glm::vec3 up_b = glm::normalize(glm::cross(axis, right_b));

        for (uint32_t i = 0; i < emit_count; ++i) {
            if (firework_frame_.size() + 2 >= kMaxParticles) break;
            glm::vec3 dir_local(0.0f, 1.0f, 0.0f);
            float spd_mul = 0.68f + 0.44f * static_cast<float>(hash_01(seed, i, 2u));

            if (is_planar) {
                const double t = (kTwoPi * static_cast<double>(i)) / static_cast<double>(emit_count);
                if (pat == "pattern_heart") {
                    const float st = static_cast<float>(std::sin(t));
                    const float hx = 16.0f * st * st * st;
                    const float hy = static_cast<float>(13.0 * std::cos(t) - 5.0 * std::cos(2 * t) - 2.0 * std::cos(3 * t) - std::cos(4 * t));
                    dir_local = glm::normalize((right_b * (hx / 17.0f) + up_b * (hy / 17.0f) +
                        axis * static_cast<float>((hash_01(seed, i, 3u) - 0.5) * 0.08)));
                    spd_mul = 0.96f;
                } else if (pat == "pattern_star") {
                    const float star_r = 0.62f + 0.38f * static_cast<float>(std::cos(5.0 * t));
                    dir_local = glm::normalize(right_b * static_cast<float>(std::cos(t)) + up_b * static_cast<float>(std::sin(t)));
                    spd_mul = star_r;
                } else if (pat == "pattern_smiley") {
                    if (i < emit_count / 10u) {
                        dir_local = glm::normalize(right_b * -0.35f + up_b * 0.25f + axis * 0.02f);
                        spd_mul = 0.42f;
                    } else if (i < (emit_count * 2u) / 10u) {
                        dir_local = glm::normalize(right_b * 0.35f + up_b * 0.25f + axis * 0.02f);
                        spd_mul = 0.42f;
                    } else if (i < (emit_count * 4u) / 10u) {
                        const float arc = -0.75f * 3.14159f + 0.5f * 3.14159f * static_cast<float>(i - (emit_count * 2u) / 10u) /
                                          std::max(1.0f, static_cast<float>(emit_count / 5u));
                        dir_local = glm::normalize(right_b * static_cast<float>(std::cos(arc)) + up_b * static_cast<float>(std::sin(arc)));
                        spd_mul = 0.56f;
                    } else {
                        dir_local = right_b * static_cast<float>(std::cos(t)) + up_b * static_cast<float>(std::sin(t));
                        spd_mul = 0.98f;
                    }
                } else if (pat == "pattern_custom") {
                    const float r_mod = 0.72f + 0.28f * static_cast<float>(std::cos(6.0 * t));
                    dir_local = glm::normalize(right_b * static_cast<float>(std::cos(t)) + up_b * static_cast<float>(std::sin(t)));
                    spd_mul = r_mod;
                } else {
                    // ring / double_ring / saturn / wheel
                    dir_local = right_b * static_cast<float>(std::cos(t)) + up_b * static_cast<float>(std::sin(t));
                    spd_mul = (pat == "double_ring" && (i & 1u)) ? 0.55f : 0.98f;
                    if (pat == "saturn" && (i % 3u == 0u)) {
                        const double u = (static_cast<double>(i) + 0.5) / static_cast<double>(emit_count);
                        const double cz = std::clamp(-1.0 + 2.0 * u, -1.0, 1.0);
                        const double sz = std::sqrt(std::max(0.0, 1.0 - cz * cz));
                        const double phi = kGoldenAngle * static_cast<double>(i);
                        dir_local = glm::vec3(static_cast<float>(sz * std::cos(phi)), static_cast<float>(cz), static_cast<float>(sz * std::sin(phi)));
                        spd_mul = 0.52f;
                    }
                }
            } else if (is_cone) {
                const float cone_ang = static_cast<float>(hash_01(seed, i, 0u) * kTwoPi);
                const float spread_r = (pat == "gerb" || pat == "cold_spark" || pat == "strobe_pot") ? 0.22f : 0.42f;
                const float r = spread_r * static_cast<float>(std::sqrt(hash_01(seed, i, 1u)));
                dir_local = glm::normalize(glm::vec3(r * std::cos(cone_ang), 1.0f, r * std::sin(cone_ang)));
                spd_mul = 0.72f + 0.55f * static_cast<float>(hash_01(seed, i, 2u));
            } else {
                const double u = (static_cast<double>(i) + 0.5) / static_cast<double>(emit_count);
                const double j_z = (hash_01(seed, i, 0u) - 0.5) * (1.2 / static_cast<double>(emit_count));
                const double cos_theta = std::clamp(-1.0 + 2.0 * (u + j_z), -1.0, 1.0);
                const double sin_theta = std::sqrt(std::max(0.0, 1.0 - cos_theta * cos_theta));
                const double phi = kGoldenAngle * static_cast<double>(i) + (hash_01(seed, i, 1u) - 0.5) * 0.65;
                dir_local = glm::vec3(static_cast<float>(sin_theta * std::cos(phi)), static_cast<float>(cos_theta),
                                      static_cast<float>(sin_theta * std::sin(phi)));
                if ((pat == "pistil" || pat == "double_pistil") && (i % 4u == 0u)) {
                    spd_mul *= (pat == "double_pistil" && (i % 8u == 0u)) ? 0.32f : 0.48f;
                }
                if (pat == "tourbillon" || pat == "fish") {
                    const float wig = static_cast<float>(std::sin(dt * 14.0 + i * 1.7)) * 0.35f;
                    dir_local = glm::normalize(dir_local + glm::vec3(wig, 0.0f, -wig));
                }
            }

            if (pat == "ghost" && dt < b_dur * (0.15 + 0.45 * hash_01(seed, i, 5u))) continue;

            if (pat == "cold_spark" || pat == "gerb" || pat == "strobe_pot") {
                // Continuous upward stage cold-spark fountain plume (staggered spark life, clamped above emitter so zero downward water artifacts!)
                const double spark_life = 0.68;
                const double phase = hash_01(seed, i, 6u) * spark_life;
                const double p_dt = std::fmod(dt + phase, spark_life);
                if (dt < 0.02 || (dt + phase) < spark_life * 0.15) continue;
                const double p_norm = p_dt / spark_life;
                const float p_fade = static_cast<float>(std::sin(p_norm * 3.14159265)) * fade;
                if (p_fade <= 0.02f) continue;
                const glm::vec3 up_v = glm::vec3(dir_local.x * (shell_speed * 0.42f), std::max(5.5f, shell_speed * spd_mul), dir_local.z * (shell_speed * 0.42f));
                const glm::vec3 up_acc(0.0f, -4.8f, 0.0f);
                const double t0 = std::max(0.0, p_dt - 0.12);
                glm::vec3 p_tail_l = drag_ballistic(origin, up_v, up_acc, t0, star_k * 0.65);
                glm::vec3 p_head_l = drag_ballistic(origin, up_v, up_acc, p_dt, star_k * 0.65);
                p_tail_l.y = std::max(origin.y + 0.05f, p_tail_l.y);
                p_head_l.y = std::max(origin.y + 0.12f, p_head_l.y);
                const glm::vec3 pw_tail = glm::vec3(pose.matrix * glm::vec4(p_tail_l, 1.0f));
                const glm::vec3 pw_head = glm::vec3(pose.matrix * glm::vec4(p_head_l, 1.0f));
                const float sp_glitter = 0.72f + 0.55f * static_cast<float>(0.5 + 0.5 * std::sin(p_dt * 34.0 + i * 2.3));
                const glm::vec3 sp_col = glm::mix(white_hot * pose.brightness, base_rgb, static_cast<float>(p_norm)) * (p_fade * sp_glitter);
                firework_frame_.push_back({
                    glm::vec4(pw_head, star_d * 0.85f), glm::vec4(pw_tail, std::clamp(p_fade * 1.1f, 0.0f, 1.0f)),
                    glm::vec4(sp_col, 0.0f), glm::vec4(1.0f, 1.15f, 0.0f, 0.0f)});
                continue;
            }
            const glm::vec3 star_v0 = vel + dir_local * (shell_speed * spd_mul);
            float glitter = 1.0f;
            if (is_strobe) {
                const double hz = std::max(2.0, b.strobe_hz);
                const double ph = dt * hz * kTwoPi + hash_01(seed, i, 4u) * kTwoPi;
                glitter = std::sin(ph) > 0.0 ? 1.55f : 0.08f;
            } else if (want_glitter && life > 0.25 && ((hash_u32(seed + i) & 3u) == 0u)) {
                const double phase = dt * (18.0 + hash_01(seed, i, 3u) * 16.0) + hash_01(seed, i, 4u) * kTwoPi;
                glitter = 0.55f + 0.85f * static_cast<float>(std::pow(0.5 + 0.5 * std::sin(phase), 3.0));
            }

            const double split_at = std::clamp(b.sub_burst_delay > 0.0 ? b.sub_burst_delay : (b_dur * 0.42), 0.12, b_dur * 0.78);
            if (is_split && dt > split_at) {
                const glm::vec3 split_origin = drag_ballistic(origin, star_v0, acc, split_at, star_k);
                const double dt_sub = dt - split_at;
                const uint32_t sub_n = pat == "crossette" ? 4u : 3u;
                const double sub_life = std::clamp(dt_sub / std::max(0.1, b_dur - split_at), 0.0, 1.0);
                const float sub_fade = static_cast<float>(std::pow(1.0 - sub_life, 0.72));
                const glm::vec3 s_right = glm::normalize(glm::cross(std::abs(dir_local.y) < 0.9f ? glm::vec3(0, 1, 0) : glm::vec3(1, 0, 0), dir_local));
                const glm::vec3 s_up = glm::normalize(glm::cross(dir_local, s_right));
                for (uint32_t k = 0; k < sub_n; ++k) {
                    const float ang = static_cast<float>(k) * (6.2831853f / static_cast<float>(sub_n)) + static_cast<float>(i);
                    const glm::vec3 sv = (s_right * std::cos(ang) + s_up * std::sin(ang)) * (shell_speed * 0.42f);
                    push_star_trail(split_origin, sv, acc, star_k * 1.2, dt_sub, trail_span * 0.65,
                                    star_d * 0.82f, end_rgb, ember_cool * pose.brightness, sub_life, sub_fade, 1.25f, glitter);
                }
            } else {
                const glm::vec3 c_start = (pat == "pistil" && (i % 4u == 0u)) ? end_rgb : base_rgb;
                push_star_trail(origin, star_v0, acc, star_k, dt, trail_span, star_d,
                                c_start, end_rgb, life, fade, 1.35f, glitter);
            }
        }
    }
}

void ProgrammeVisualSourcesV2::eval_laser(const Clip& clip, const Placement& pose, int64_t time_us) {
    if (!clip.package) return;
    const auto frame = clip.package->evaluate({time_us - clip.start_us, 1'000'000});
    const float refl_flag = pose.water_reflection ? 1.0f : 0.0f;
    const glm::vec3 fan_origin = pose.has_laser_origin
        ? glm::vec3(pose.matrix * glm::vec4(pose.laser_origin, 1.0f))
        : glm::vec3(pose.matrix * glm::vec4(0.0f, 0.0f, 0.0f, 1.0f));
    const float div_rad = pose.laser_divergence_mrad * 0.001f;
    if (!frame.lasers.empty() && pose.laser_aperture_flare > 0.01f && laser_apertures_frame_.size() < 256u) {
        const auto& s0 = frame.lasers.front();
        const glm::vec3 ap_rgb = glm::vec3(
            static_cast<float>(s0.emission[0]),
            static_cast<float>(s0.emission[1]),
            static_cast<float>(s0.emission[2])) * pose.brightness * pose.laser_aperture_flare;
        laser_apertures_frame_.push_back({fan_origin, ap_rgb, 0.24f * pose.scale, 0.90f, pose.water_reflection});
    }
    for (const auto& s : frame.lasers) {
        if (laser_frame_.size() >= kMaxParticles) break;
        const auto p0 = glm::vec3(pose.matrix * glm::vec4(static_cast<float>(s.from[0]), static_cast<float>(s.from[1]), static_cast<float>(s.from[2]), 1.0f));
        const auto p1 = glm::vec3(pose.matrix * glm::vec4(static_cast<float>(s.to[0]), static_cast<float>(s.to[1]), static_cast<float>(s.to[2]), 1.0f));
        const auto d = static_cast<float>(2.0 * s.radius) * pose.scale;
        const glm::vec3 rgb1 = glm::vec3(static_cast<float>(s.emission[0]), static_cast<float>(s.emission[1]), static_cast<float>(s.emission[2])) * pose.brightness;
        const bool has_c0 = s.has_emission_from || pose.has_laser_color_end;
        const glm::vec3 rgb0 = s.has_emission_from
            ? glm::vec3(static_cast<float>(s.emission_from[0]), static_cast<float>(s.emission_from[1]), static_cast<float>(s.emission_from[2])) * pose.brightness
            : (pose.has_laser_color_end ? pose.laser_color_end * pose.brightness : rgb1);
        laser_frame_.push_back({
            glm::vec4(p1, d), glm::vec4(p0, 1.0f),
            glm::vec4(rgb0, refl_flag), glm::vec4(rgb1, has_c0 ? 1.0f : 0.0f)});
        if (pose.laser_beam_haze > 0.001f && laser_fans_frame_.size() < 4096u) {
            const float area2 = glm::length(glm::cross(p0 - fan_origin, p1 - fan_origin));
            if (area2 > 1e-4f) {
                LaserFanInstance lf{};
                lf.origin = fan_origin;
                lf.p0 = p0;
                lf.p1 = p1;
                lf.color = rgb0;
                lf.color_end = rgb1;
                lf.has_color_end = has_c0;
                lf.beam_haze = pose.laser_beam_haze;
                lf.alpha = 0.85f;
                lf.water_reflection = pose.water_reflection;
                lf.surface_project = pose.laser_surface_project;
                lf.beam_divergence_mrad = pose.laser_divergence_mrad;
                lf.aperture_flare = pose.laser_aperture_flare;
                laser_fans_frame_.push_back(lf);
                if (pose.laser_surface_project && laser_surface_frame_.size() < 2048u) {
                    laser_surface_frame_.push_back({fan_origin, p0, p1, rgb0, rgb1, has_c0, d, div_rad, 0.85f});
                }
            }
        }
    }
}

void ProgrammeVisualSourcesV2::sample(double show_seconds) {
    drone_frame_.clear();
    drone_airframes_.clear();
    firework_frame_.clear();
    smoke_frame_.clear();
    flash_lamps_frame_.clear();
    laser_frame_.clear();
    laser_fans_frame_.clear();
    laser_apertures_frame_.clear();
    laser_surface_frame_.clear();
    if (tracks_.empty() || !std::isfinite(show_seconds) || show_seconds < 0.0 || show_seconds >= 86'400.0) {
        sampled_time_us_ = -1;
        return;
    }
    const auto us = std::llround(show_seconds * 1'000'000.0);
    sampled_time_us_ = us;
    for (const auto& track : tracks_) {
        for (const auto& clip : track.clips) {
            if (clip.start_us > us) break;
            if (clip.end_us <= us) continue;
            for (const auto& placement : track.placements) {
                if (track.kind == "drone") eval_drone(clip, placement, us);
                else if (track.kind == "firework") eval_firework(clip, placement, us);
                else if (track.kind == "laser") eval_laser(clip, placement, us);
            }
        }
    }
}

std::optional<ActiveVideoSample> ProgrammeVisualSourcesV2::sample_video_track(
    const std::string& track_id, double show_seconds) const {
    if (!std::isfinite(show_seconds) || show_seconds < 0.0 || show_seconds >= 86'400.0) return {};
    const auto it = track_index_.find(track_id);
    if (it == track_index_.end()) return {};
    const auto& track = tracks_[it->second];
    if (track.kind != "video") return {};
    const auto us = std::llround(show_seconds * 1'000'000.0);
    for (const auto& clip : track.clips) {
        if (clip.start_us > us) break;
        if (clip.end_us <= us) continue;
        return ActiveVideoSample{track.id, clip.asset_id, clip.project_key, clip.sha256, clip.local_path, us - clip.start_us};
    }
    return {};
}

} // namespace e3d::dx12
