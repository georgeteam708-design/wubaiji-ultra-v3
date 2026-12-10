#include "dmx/rig_decoder.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <unordered_set>

namespace e3d::dx12 {
namespace {

constexpr float kMotorTau = 0.09f;
constexpr size_t kDmxUniverseSlots = 512u;

float read_channel_norm(const uint8_t* universe, int slot, int fine) {
    if (slot < 0 || slot >= 512) return 0.0f;
    if (fine < 0 || fine >= 512) {
        return static_cast<float>(universe[slot]) * (1.0f / 255.0f);
    }
    const uint32_t v = (static_cast<uint32_t>(universe[slot]) << 8) |
                       static_cast<uint32_t>(universe[fine]);
    return static_cast<float>(v) * (1.0f / 65535.0f);
}

bool in_open_gate(int raw, const std::vector<GateRange>& ranges) {
    for (const auto& r : ranges) {
        if (raw >= r.dmx_min && raw <= r.dmx_max) return true;
    }
    return false;
}

bool in_stop_ranges(float v, const std::vector<TurnRange>& ranges, float eps) {
    for (const auto& r : ranges) {
        if (r.valid && v >= r.lo - eps && v <= r.hi + eps) return true;
    }
    return false;
}

float turn_speed(float value, const TurnRange& span, const std::array<float, 2>& endpoints) {
    const float frac = (span.hi > span.lo)
                           ? std::clamp((value - span.lo) / (span.hi - span.lo), 0.0f, 1.0f)
                           : 0.0f;
    return std::clamp(endpoints[0] + (endpoints[1] - endpoints[0]) * frac, 0.0f, 1.0f);
}

glm::vec3 json_vec3(const nlohmann::json& j, const glm::vec3& fallback) {
    if (!j.is_array() || j.size() < 3) return fallback;
    return glm::vec3(
        j[0].is_number() ? j[0].get<float>() : fallback.x,
        j[1].is_number() ? j[1].get<float>() : fallback.y,
        j[2].is_number() ? j[2].get<float>() : fallback.z);
}

EffectEmitterSpec parse_fx_spec(const nlohmann::json& j) {
    EffectEmitterSpec spec;
    if (!j.is_object()) return spec;
    spec.valid = true;
    spec.position = json_vec3(j.value("position", nlohmann::json::array()), glm::vec3(0.0f));
    spec.direction = json_vec3(j.value("direction", nlohmann::json::array()), glm::vec3(0.0f, 1.0f, 0.0f));
    if (glm::length(spec.direction) > 1e-5f) spec.direction = glm::normalize(spec.direction);
    spec.spread_axis = json_vec3(j.value("spread_axis", nlohmann::json::array()), glm::vec3(1.0f, 0.0f, 0.0f));
    if (glm::length(spec.spread_axis) > 1e-5f) spec.spread_axis = glm::normalize(spec.spread_axis);
    spec.velocity = j.value("velocity", 2.0f);
    spec.random_velocity = j.value("random_velocity", 0.25f);
    spec.spray_x = j.value("spray_x", 15.0f);
    spec.spray_z = j.value("spray_z", 15.0f);
    spec.air_res = j.value("air_res", 0.45f);
    spec.drift = j.value("drift", 40.0f);
    spec.radius = j.value("radius", 0.25f);
    spec.radius_add = j.value("radius_add", 0.6f);
    spec.lifetime = j.value("lifetime", 6.0f);
    spec.fade_in = j.value("fade_in", 15.0f);
    spec.fade_out = j.value("fade_out", 40.0f);
    spec.alpha = j.value("alpha", 40.0f);
    spec.intensity = j.value("intensity", 1.0f);
    return spec;
}

bool is_light_kind(const std::string& kind) {
    return kind == "R" || kind == "G" || kind == "B" || kind == "W" || kind == "dimmer";
}

std::shared_ptr<AuthoredAirShooterProfile> parse_air_shooter_profile(const nlohmann::json& j) {
    if (!j.is_object()) return nullptr;
    auto prof = std::make_shared<AuthoredAirShooterProfile>();
    prof->schema = j.value("schema", 1);
    prof->shot = std::max(1e-4f, j.value("shot", 0.12f));
    prof->refill = std::max(0.0f, j.value("refill", 0.30f));
    prof->water_enabled = j.value("water_enabled", true);
    prof->water_velocity_factor = j.value("water_velocity_factor", 1.0f);
    if (j.contains("pressure") && j["pressure"].is_object()) {
        const auto& pj = j["pressure"];
        prof->pressure_sample_rate = pj.value("sample_rate", 0);
        if (pj.contains("lut") && pj["lut"].is_array()) {
            prof->pressure_lut.reserve(pj["lut"].size());
            for (const auto& v : pj["lut"]) prof->pressure_lut.push_back(v.is_number() ? v.get<float>() : 0.0f);
            if (prof->pressure_sample_rate <= 0 && prof->pressure_lut.size() > 1) {
                prof->pressure_sample_rate = static_cast<int>(prof->pressure_lut.size()) - 1;
            }
        }
    }
    if (j.contains("air") && j["air"].is_object()) {
        const auto& aj = j["air"];
        prof->air_sample_rate = aj.value("sample_rate", 0);
        if (aj.contains("lut") && aj["lut"].is_array()) {
            prof->air_lut.reserve(aj["lut"].size());
            for (const auto& v : aj["lut"]) prof->air_lut.push_back(v.is_number() ? v.get<float>() : 0.0f);
            if (prof->air_sample_rate <= 0 && prof->air_lut.size() > 1) {
                prof->air_sample_rate = static_cast<int>(prof->air_lut.size()) - 1;
            }
        }
    }
    if (j.contains("fx") && j["fx"].is_object()) {
        const auto& fxj = j["fx"];
        prof->fx_enabled = fxj.value("enabled", true);
        prof->fx_velocity_m_s = fxj.value("velocity_m_s", 12.0f);
        prof->fx_radius_m = fxj.value("radius_m", 0.04f);
        if (fxj.contains("position_variance") && fxj["position_variance"].is_array() && fxj["position_variance"].size() >= 3) {
            prof->fx_pos_variance = json_vec3(fxj["position_variance"], prof->fx_pos_variance);
        }
        if (fxj.contains("relative_to_water_outlet") && fxj["relative_to_water_outlet"].is_array() &&
            fxj["relative_to_water_outlet"].size() == 16) {
            float m[16];
            for (int k = 0; k < 16; ++k) m[k] = fxj["relative_to_water_outlet"][k].is_number() ? fxj["relative_to_water_outlet"][k].get<float>() : (k % 5 == 0 ? 1.0f : 0.0f);
            prof->fx_rel_matrix = glm::make_mat4(m);
        }
        if (fxj.contains("raw") && fxj["raw"].is_object()) {
            const auto& rj = fxj["raw"];
            prof->fx_radius_add = rj.value("RadiusAdd", 200.0f);
            prof->fx_alpha = rj.value("Alpha", 2.0f);
            prof->fx_fade_in = rj.value("FadeIn", 8.0f);
            prof->fx_fade_out = rj.value("FadeOut", 55.0f);
            prof->fx_air_drift = rj.value("AirResistanceDrift", 25.0f);
        }
    }
    return prof;
}

bool parse_single_fixture(
    const nlohmann::json& fj,
    size_t fallback_index,
    const std::unordered_map<std::string, std::shared_ptr<AuthoredAirShooterProfile>>& air_shooters,
    FixtureRuntime& f
) {
    if (!fj.is_object()) return false;
    f = FixtureRuntime{};
    f.id = fj.value("id", std::to_string(fallback_index));
    f.name = fj.value("name", f.id);
    f.label = fj.value("label", f.name);
    f.universe = fj.value("universe", 0);
    if (fj.contains("water_input") && fj["water_input"].is_string()) {
        f.water_input_id = fj["water_input"].get<std::string>();
    }
    if (fj.contains("water_inputs") && fj["water_inputs"].is_array()) {
        for (const auto& wi : fj["water_inputs"]) {
            if (wi.is_string()) {
                const auto s = wi.get<std::string>();
                if (!s.empty()) f.water_input_ids.push_back(s);
            }
        }
    }
    if (fj.contains("pipe_loss") && fj["pipe_loss"].is_number()) {
        f.pipe_loss = std::clamp(fj["pipe_loss"].get<float>(), 0.0f, 0.9f);
    }
    if (fj.contains("check_valve_decay") && fj["check_valve_decay"].is_number()) {
        f.check_valve_decay = std::clamp(fj["check_valve_decay"].get<float>(), 0.0f, 1.0f);
    }
    if (fj.contains("move_in_dry") && fj["move_in_dry"].is_boolean()) {
        f.move_in_dry = fj["move_in_dry"].get<bool>();
    }
    if (fj.contains("alc") && fj["alc"].is_object()) {
        const auto& alc = fj["alc"];
        f.alc_enabled = alc.value("enabled", true);
        f.alc_target_id = alc.value("target", alc.value("jet_id", std::string{}));
        f.alc_gain = std::clamp(alc.value("gain", 1.0f), 0.05f, 3.0f);
    } else if (fj.contains("alc_target") && fj["alc_target"].is_string()) {
        f.alc_target_id = fj["alc_target"].get<std::string>();
        f.alc_enabled = !f.alc_target_id.empty();
    }
    f.family = fj.value("family", "generic");
    f.light_mode = fj.value("light_mode", "scene");
    f.anchor = json_vec3(fj.value("anchor", nlohmann::json::array()), glm::vec3(0.0f));
    f.rotation_deg = json_vec3(fj.value("rotation", nlohmann::json::array()), glm::vec3(0.0f));
    f.mount = mount_matrix_deg(f.rotation_deg);
    if (fj.contains("outlet") && fj["outlet"].is_array() && fj["outlet"].size() >= 3) {
        const glm::vec3 o = json_vec3(fj["outlet"], glm::vec3(0.0f, 1.0f, 0.0f));
        f.outlet_dir = glm::length(o) > 1e-5f ? glm::normalize(o) : glm::vec3(0.0f, 1.0f, 0.0f);
    }
    f.has_light = fj.value("light", false);

    std::unordered_map<std::string, int> seen_kind;
    if (fj.contains("channels") && fj["channels"].is_array()) {
        for (const auto& cj : fj["channels"]) {
            if (!cj.is_array() || cj.size() < 3) continue;
            ChannelSlot cs;
            cs.slot = cj[0].get<int>();
            cs.fine_slot = cj[1].get<int>();
            cs.kind = cj[2].get<std::string>();
            f.channels.push_back(cs);
            if (is_light_kind(cs.kind)) {
                f.has_light = true;
                const int k = seen_kind[cs.kind]++;
                if (static_cast<size_t>(k) >= f.group_slots.size()) {
                    f.group_slots.resize(static_cast<size_t>(k) + 1);
                }
                f.group_slots[static_cast<size_t>(k)].push_back(cs);
            }
        }
    }
    f.groups.assign(f.group_slots.size(), glm::vec4(0.0f));
    f.group_has_rgb.resize(f.group_slots.size(), false);
    f.group_has_dimmer.resize(f.group_slots.size(), false);
    for (size_t g = 0; g < f.group_slots.size(); ++g) {
        for (const auto& cs : f.group_slots[g]) {
            if (cs.kind == "R" || cs.kind == "G" || cs.kind == "B" || cs.kind == "W") f.group_has_rgb[g] = true;
            if (cs.kind == "dimmer") f.group_has_dimmer[g] = true;
        }
    }

    if (fj.contains("water") && fj["water"].is_object()) {
        const auto& wj = fj["water"];
        f.water_spec.valid = true;
        f.water_spec.role = wj.value("role", "jet");
        f.water_spec.height = std::max(0.2f, wj.value("height", 3.0f));
        f.water_spec.pump = wj.value("pump", "pump");
        f.water_spec.valve = wj.value("valve", "valve");
        f.water_spec.gate = wj.value("gate", "");
        if (wj.contains("open") && wj["open"].is_array()) {
            for (const auto& rj : wj["open"]) {
                if (rj.is_array() && rj.size() >= 2) {
                    f.water_spec.open_ranges.push_back({rj[0].get<int>(), rj[1].get<int>()});
                }
            }
        }
        f.water_spec.shot = std::max(1e-5f, wj.value("shot", 0.12f));
        f.water_spec.refill = std::max(0.0f, wj.value("refill", 0.30f));
        f.water_spec.ramp_up = wj.value("ramp_up", -1.0f);
        f.water_spec.ramp_down = wj.value("ramp_down", -1.0f);
        f.water_spec.open_channel = wj.value("open_channel", "");
        if (wj.contains("open_factors") && wj["open_factors"].is_object()) {
            const auto& of = wj["open_factors"];
            f.water_spec.open_vel_factor = of.value("velocity", 1.0f);
            f.water_spec.open_count_factor = std::max(1.0f, of.value("count", 1.0f));
            f.water_spec.open_radius_factor = of.value("radius", 1.0f);
        }
        if (wj.contains("nozzle_radius_m") && wj["nozzle_radius_m"].is_number()) {
            f.water_spec.nozzle_radius = wj["nozzle_radius_m"].get<float>();
        } else if (wj.contains("nozzle_radius") && wj["nozzle_radius"].is_number()) {
            f.water_spec.nozzle_radius = wj["nozzle_radius"].get<float>();
        }
        const auto reference = wj.find("air_shooter_ref");
        const auto legacy_shooter = wj.find("air_shooter");
        const auto shooter = reference != wj.end() && reference->is_string() ? reference : legacy_shooter;
        if (shooter != wj.end() && shooter->is_string()) {
            f.water_spec.air_shooter_id = shooter->get<std::string>();
            const auto authored = air_shooters.find(f.water_spec.air_shooter_id);
            if (authored != air_shooters.end()) f.water_spec.air_shooter_profile = authored->second;
        } else if (shooter != wj.end() && shooter->is_object()) {
            f.water_spec.air_shooter_profile = parse_air_shooter_profile(*shooter);
        }
        if (const auto& profile = f.water_spec.air_shooter_profile) {
            if (!wj.contains("shot")) f.water_spec.shot = profile->shot;
            if (!wj.contains("refill")) f.water_spec.refill = profile->refill;
        }
        if (wj.contains("fx") && wj["fx"].is_object()) {
            f.water_spec.mist_fx = parse_fx_spec(wj["fx"]);
        }
    }

    if (fj.contains("flame") && fj["flame"].is_object()) {
        const auto& flj = fj["flame"];
        f.flame_spec = (flj.contains("fx") && flj["fx"].is_object())
            ? parse_fx_spec(flj["fx"])
            : parse_fx_spec(flj);
        f.flame_channel = flj.value("channel", "valve");
    }

    if (fj.contains("fluid_controls") && fj["fluid_controls"].is_array()) {
        bool has_gas = false, has_ign = false;
        for (const auto& fcj : fj["fluid_controls"]) {
            if (!fcj.is_object()) continue;
            FluidControlSpec fc;
            fc.kind = fcj.value("kind", "");
            const std::string src_kind = fcj.value("source_kind", fc.kind);
            fc.channel = fcj.value("channel", "");
            int min_on = 256;
            if (fcj.contains("on") && fcj["on"].is_array()) {
                for (const auto& rj : fcj["on"]) {
                    if (rj.is_array() && rj.size() >= 2) {
                        const int lo = rj[0].get<int>(), hi = rj[1].get<int>();
                        fc.on_ranges.push_back({lo, hi});
                        min_on = std::min(min_on, lo);
                    }
                }
            }
            if (fcj.contains("off") && fcj["off"].is_array()) {
                for (const auto& rj : fcj["off"]) {
                    if (rj.is_array() && rj.size() >= 2) {
                        fc.off_ranges.push_back({rj[0].get<int>(), rj[1].get<int>()});
                    }
                }
            }
            if ((fc.kind == "pump_enabled" || src_kind == "pump_enabled") &&
                min_on <= 255 && !fc.off_ranges.empty()) {
                bool all_below = true;
                for (const auto& off_r : fc.off_ranges) {
                    if (off_r.dmx_max >= min_on) { all_below = false; break; }
                }
                if (all_below) fc.pump_threshold = min_on;
            }
            if (fc.kind == "gas") has_gas = true;
            if (fc.kind == "ignition") has_ign = true;
            f.fluid_controls.push_back(std::move(fc));
        }
        f.has_gas_ignition_controls = has_gas && has_ign;
    }

    if (fj.contains("joints") && fj["joints"].is_array()) {
        for (const auto& jj : fj["joints"]) {
            if (!jj.is_object()) continue;
            JointSpec js;
            js.kind = jj.value("kind", "");
            js.role = jj.value("role", "rotate");
            js.depence_axis = jj.value("source", "") == "depence";
            js.axis = json_vec3(jj.value("axis", nlohmann::json::array()), glm::vec3(0.0f, 1.0f, 0.0f));
            if (glm::length(js.axis) > 1e-5f) js.axis = glm::normalize(js.axis);
            js.min_val = jj.value("min", -90.0f);
            js.max_val = jj.value("max", 90.0f);
            js.invert = jj.value("invert", false);
            js.speed = std::max(1.0f, jj.value("speed", 90.0f));
            f.joints.push_back(std::move(js));
        }
    }

    if (fj.contains("motor_controls") && fj["motor_controls"].is_array()) {
        for (const auto& mc : fj["motor_controls"]) {
            if (!mc.is_object()) continue;
            MotorEnableControl c;
            c.channel = mc.value("channel", "");
            c.threshold = mc.value("threshold", 0.5f);
            c.enabled_above = mc.value("enabled_above", true);
            if (mc.contains("kinds") && mc["kinds"].is_array()) {
                for (const auto& k : mc["kinds"]) if (k.is_string()) c.kinds.push_back(k.get<std::string>());
            }
            f.motor_controls.push_back(std::move(c));
        }
    }
    if (fj.contains("home_controls") && fj["home_controls"].is_array()) {
        for (const auto& hc : fj["home_controls"]) {
            if (!hc.is_object()) continue;
            MotorHomeControl c;
            c.channel = hc.value("channel", "");
            c.value = hc.value("value", 0.0f);
            c.tolerance = hc.value("tolerance", 0.02f);
            c.angle = hc.value("angle", 0.0f);
            if (hc.contains("kinds") && hc["kinds"].is_array()) {
                for (const auto& k : hc["kinds"]) if (k.is_string()) c.kinds.push_back(k.get<std::string>());
            }
            f.home_controls.push_back(std::move(c));
        }
    }
    if (fj.contains("turn") && fj["turn"].is_array()) {
        for (const auto& tj : fj["turn"]) {
            if (!tj.is_object()) continue;
            MotorTurnControl tc;
            tc.kind = tj.value("kind", "");
            tc.channel = tj.value("channel", "");
            if (tj.contains("cw") && tj["cw"].is_array() && tj["cw"].size() >= 2) {
                tc.cw = {true, tj["cw"][0].get<float>(), tj["cw"][1].get<float>()};
            }
            if (tj.contains("ccw") && tj["ccw"].is_array() && tj["ccw"].size() >= 2) {
                tc.ccw = {true, tj["ccw"][0].get<float>(), tj["ccw"][1].get<float>()};
            }
            if (tj.contains("cw_speed") && tj["cw_speed"].is_array() && tj["cw_speed"].size() >= 2) {
                tc.cw_speed = {tj["cw_speed"][0].get<float>(), tj["cw_speed"][1].get<float>()};
            }
            if (tj.contains("ccw_speed") && tj["ccw_speed"].is_array() && tj["ccw_speed"].size() >= 2) {
                tc.ccw_speed = {tj["ccw_speed"][0].get<float>(), tj["ccw_speed"][1].get<float>()};
            }
            if (tj.contains("stop") && tj["stop"].is_array()) {
                for (const auto& sj : tj["stop"]) {
                    if (sj.is_array() && sj.size() >= 2) tc.stop_ranges.push_back({true, sj[0].get<float>(), sj[1].get<float>()});
                }
            }
            f.turn_controls.push_back(std::move(tc));
        }
    }

    for (const char* tkey : {"tint", "lamps"}) {
        if (fj.contains(tkey) && fj[tkey].is_array()) {
            for (const auto& lj : fj[tkey]) {
                if (lj.is_number_integer()) f.tint_lamp_indices.push_back(lj.get<int>());
            }
            break;
        }
    }

    for (const auto& cs : f.channels) {
        if (cs.slot >= 0 && cs.slot < 512) f.unique_slots.push_back(static_cast<uint16_t>(cs.slot));
        if (cs.fine_slot >= 0 && cs.fine_slot < 512) f.unique_slots.push_back(static_cast<uint16_t>(cs.fine_slot));
    }
    std::sort(f.unique_slots.begin(), f.unique_slots.end());
    f.unique_slots.erase(std::unique(f.unique_slots.begin(), f.unique_slots.end()), f.unique_slots.end());
    f.cached_slot_bytes.assign(f.unique_slots.size(), 0xFFFFu);
    f.cached_base_offset = -2;
    f.decode_cache_ready = false;
    return true;
}

} // namespace

float motor_step(
    float current_rad,
    float target_rad,
    float dt_seconds,
    float speed_deg_per_sec,
    const TurnState* turn,
    bool snap) {
    if (turn && !turn->enabled) return current_rad;
    if (snap) return target_rad;
    const float dt = std::max(0.0f, dt_seconds);
    const float limit = std::max(1.0f, speed_deg_per_sec > 0.0f ? speed_deg_per_sec : 90.0f) * kDegToRad * dt;
    if (turn && turn->dir != 0) {
        return current_rad + static_cast<float>(turn->dir) * limit * std::clamp(turn->speed, 0.0f, 1.0f);
    }
    if (std::abs(target_rad - current_rad) < 1e-6f) return target_rad;
    const float decay = 1.0f - std::exp(-dt / kMotorTau);
    const float follow = (target_rad - current_rad) * decay;
    return current_rad + std::clamp(follow, -limit, limit);
}

void RigState::clear() {
    universes.clear();
    domain.clear();
    fixtures.clear();
    configured_bounds = {};
    id_to_index.clear();
    air_shooters.clear();
    changed_fixtures.clear();
    dmx_universe_cache.clear();
    hydraulic_topo_order.clear();
    hydraulic_out_degree.clear();
    has_multi_hop_hydraulics = false;
    color_revision = 0;
    pose_revision = 0;
    decode_frames = 0;
    decoded_fixtures_total = 0;
    skipped_fixtures_total = 0;
}

bool RigState::load_from_json(const nlohmann::json& rig_json, const std::vector<int>& domain_universes) {
    clear();
    if (!rig_json.is_object()) return false;

    if (rig_json.contains("universes") && rig_json["universes"].is_array()) {
        for (const auto& u : rig_json["universes"]) {
            if (u.is_number_integer()) universes.push_back(u.get<int>());
        }
    }

    if (rig_json.contains("air_shooters") && rig_json["air_shooters"].is_object()) {
        for (auto it = rig_json["air_shooters"].begin(); it != rig_json["air_shooters"].end(); ++it) {
            auto prof = parse_air_shooter_profile(it.value());
            if (prof) air_shooters[it.key()] = std::move(prof);
        }
    }

    const auto& fix_arr = rig_json.contains("fixtures") && rig_json["fixtures"].is_array()
                              ? rig_json["fixtures"]
                              : nlohmann::json::array();
    fixtures.reserve(fix_arr.size());

    for (size_t i = 0; i < fix_arr.size(); ++i) {
        FixtureRuntime f;
        if (!parse_single_fixture(fix_arr[i], i, air_shooters, f)) continue;
        id_to_index[f.id] = fixtures.size();
        fixtures.push_back(std::move(f));
    }

    /* Build multi-hop hydraulic DAG & Live ALC 2.0 links */
    rebuild_hydraulic_graph();

    set_domain(domain_universes.empty() ? universes : domain_universes);
    if (!fixtures.empty()) configured_bounds = compute_bounds();
    return true;
}

void RigState::rebuild_hydraulic_graph() {
    const size_t n = fixtures.size();
    hydraulic_topo_order.clear();
    hydraulic_out_degree.assign(n, 0u);
    has_multi_hop_hydraulics = false;
    if (n == 0) return;

    std::vector<uint32_t> in_degree(n, 0u);
    std::vector<std::vector<size_t>> adj(n);

    for (size_t i = 0; i < n; ++i) {
        auto& f = fixtures[i];
        f.water_input_index = -1;
        f.water_input_indices.clear();
        auto add_upstream = [&](const std::string& uid) {
            if (uid.empty()) return;
            auto it = id_to_index.find(uid);
            if (it == id_to_index.end() || it->second == i) return;
            const int u = static_cast<int>(it->second);
            if (f.water_input_index < 0) f.water_input_index = u;
            if (std::find(f.water_input_indices.begin(), f.water_input_indices.end(), u) == f.water_input_indices.end()) {
                f.water_input_indices.push_back(u);
                adj[static_cast<size_t>(u)].push_back(i);
                ++hydraulic_out_degree[static_cast<size_t>(u)];
                ++in_degree[i];
            }
        };
        add_upstream(f.water_input_id);
        for (const auto& uid : f.water_input_ids) add_upstream(uid);
        if (f.water_input_indices.size() > 1 || f.pipe_loss > 0.0f || f.check_valve_decay > 0.0f) {
            has_multi_hop_hydraulics = true;
        }
        /* Resolve Live ALC 2.0 target jet */
        f.alc_target_index = -1;
        if (f.alc_enabled && !f.alc_target_id.empty()) {
            auto ait = id_to_index.find(f.alc_target_id);
            if (ait != id_to_index.end() && ait->second != i) {
                f.alc_target_index = static_cast<int>(ait->second);
            }
        }
    }

    /* Kahn topological sort (O(V+E)) with depth tracking to detect multi-hop chains */
    std::vector<size_t> queue;
    queue.reserve(n);
    std::vector<uint32_t> depth(n, 0u);
    for (size_t i = 0; i < n; ++i) {
        if (in_degree[i] == 0u) queue.push_back(i);
    }
    size_t head = 0;
    while (head < queue.size()) {
        const size_t u = queue[head++];
        hydraulic_topo_order.push_back(u);
        for (const size_t v : adj[u]) {
            depth[v] = std::max(depth[v], depth[u] + 1u);
            if (depth[v] >= 2u) has_multi_hop_hydraulics = true;
            if (--in_degree[v] == 0u) queue.push_back(v);
        }
    }
    /* Cycle safety guard: append any cyclic residual nodes deterministically */
    if (hydraulic_topo_order.size() < n) {
        std::vector<uint8_t> seen(n, 0u);
        for (size_t u : hydraulic_topo_order) seen[u] = 1u;
        for (size_t i = 0; i < n; ++i) {
            if (!seen[i]) hydraulic_topo_order.push_back(i);
        }
    }
}

bool RigState::upsert_fixture(const nlohmann::json& fj, size_t& out_index) {
    FixtureRuntime f;
    if (!parse_single_fixture(fj, fixtures.size(), air_shooters, f)) return false;
    std::unordered_map<int, int> offsets;
    for (size_t i = 0; i < domain.size(); ++i) {
        offsets[domain[i]] = static_cast<int>(i * kDmxUniverseSlots);
    }
    auto off_it = offsets.find(f.universe);
    f.base_offset = (off_it != offsets.end()) ? off_it->second : -1;
    if (!f.water_input_id.empty()) {
        auto wit = id_to_index.find(f.water_input_id);
        if (wit != id_to_index.end()) f.water_input_index = static_cast<int>(wit->second);
    }
    auto existing = id_to_index.find(f.id);
    if (existing != id_to_index.end() && existing->second < fixtures.size()) {
        out_index = existing->second;
        f.model_instance_index = fixtures[out_index].model_instance_index;
        fixtures[out_index] = std::move(f);
    } else {
        out_index = fixtures.size();
        id_to_index[f.id] = out_index;
        fixtures.push_back(std::move(f));
    }
    rebuild_hydraulic_graph();
    configured_bounds = compute_bounds();
    ++pose_revision;
    ++color_revision;
    return true;
}

void RigState::set_domain(const std::vector<int>& domain_universes) {
    domain = domain_universes;
    dmx_universe_cache.clear();
    std::unordered_map<int, int> offsets;
    for (size_t i = 0; i < domain.size(); ++i) {
        offsets[domain[i]] = static_cast<int>(i * kDmxUniverseSlots);
    }
    for (auto& f : fixtures) {
        auto it = offsets.find(f.universe);
        f.base_offset = (it != offsets.end()) ? it->second : -1;
    }
}

void RigState::move_fixtures(const nlohmann::json& rows_json) {
    if (!rows_json.is_array()) return;
    for (const auto& row : rows_json) {
        if (!row.is_object()) continue;
        size_t target_idx = fixtures.size();
        if (row.contains("index") && row["index"].is_number_integer()) {
            const int idx = row["index"].get<int>();
            if (idx >= 0 && static_cast<size_t>(idx) < fixtures.size()) {
                target_idx = static_cast<size_t>(idx);
            }
        }
        if (target_idx >= fixtures.size()) {
            const std::string id = row.value("id", "");
            auto it = id_to_index.find(id);
            if (it == id_to_index.end()) continue;
            target_idx = it->second;
        }
        auto& f = fixtures[target_idx];
        if (row.contains("anchor") && row["anchor"].is_array() && row["anchor"].size() >= 3) {
            f.anchor = json_vec3(row["anchor"], f.anchor);
            f.pose_dirty = true;
            ++pose_revision;
        }
        if (row.contains("rotation") && row["rotation"].is_array() && row["rotation"].size() >= 3) {
            f.rotation_deg = json_vec3(row["rotation"], f.rotation_deg);
            f.mount = mount_matrix_deg(f.rotation_deg);
            f.pose_dirty = true;
            f.decode_cache_ready = false;
            ++pose_revision;
        }
        for (const char* tkey : {"tint", "lamps"}) {
            if (row.contains(tkey) && row[tkey].is_array()) {
                f.tint_lamp_indices.clear();
                for (const auto& lj : row[tkey]) {
                    if (lj.is_number_integer()) f.tint_lamp_indices.push_back(lj.get<int>());
                }
                break;
            }
        }
    }
}

void RigState::decode_targets(const uint8_t* payload, size_t payload_len) {
    changed_fixtures.clear();
    if (!payload) return;
    ++decode_frames;

    const size_t previous_universes = dmx_universe_cache.size();
    const size_t available_universes = std::min(domain.size(), payload_len / kDmxUniverseSlots);
    dmx_universe_cache.resize(available_universes);
    for (size_t i = 0; i < available_universes; ++i) {
        auto& universe = dmx_universe_cache[i];
        const uint8_t* bytes = payload + i * kDmxUniverseSlots;
        universe.unchanged = i < previous_universes &&
            std::memcmp(universe.previous.data(), bytes, kDmxUniverseSlots) == 0;
        if (!universe.unchanged) {
            std::memcpy(universe.previous.data(), bytes, kDmxUniverseSlots);
        }
    }

    auto& levels = levels_scratch;
    auto& raw = raw_scratch;
    auto& homed = homed_scratch;
    if (levels.bucket_count() < 16) levels.reserve(16);
    if (raw.bucket_count() < 16) raw.reserve(16);

    for (size_t idx = 0; idx < fixtures.size(); ++idx) {
        auto& f = fixtures[idx];
        if (f.base_offset < 0 || static_cast<size_t>(f.base_offset) + kDmxUniverseSlots > payload_len) {
            if (f.light != 0.0f) {
                ++f.color_revision;
                ++color_revision;
            }
            f.light = 0.0f;
            f.luma = 0.0f;
            f.water = 0.0f;
            f.authored_air_pressure = -1.0;
            f.pump_power = 0.0f;
            f.local_valve_demand = 0.0f;
            f.flame = 0.0f;
            f.decode_cache_ready = false;
            continue;
        }

        const size_t base = static_cast<size_t>(f.base_offset);
        const uint8_t* const universe_bytes = payload + base;
        const size_t universe_index = base / kDmxUniverseSlots;
        const bool cache_matches = f.decode_cache_ready && f.cached_base_offset == f.base_offset;
        if (cache_matches && base % kDmxUniverseSlots == 0 &&
            universe_index < available_universes && dmx_universe_cache[universe_index].unchanged) {
            ++skipped_fixtures_total;
            continue;
        }

        /* A changed universe still decodes only fixtures whose mapped slots changed. */
        {
            bool slot_changed = !cache_matches;
            const size_t nslots = f.unique_slots.size();
            for (size_t s = 0; s < nslots; ++s) {
                const uint16_t bv = static_cast<uint16_t>(universe_bytes[f.unique_slots[s]]);
                if (f.cached_slot_bytes[s] != bv) {
                    f.cached_slot_bytes[s] = bv;
                    slot_changed = true;
                }
            }
            f.cached_base_offset = f.base_offset;
            f.decode_cache_ready = true;
            if (!slot_changed) {
                ++skipped_fixtures_total;
                continue;
            }
        }

        levels.clear();
        raw.clear();
        const bool authored_air = f.water_spec.air_shooter_profile != nullptr;
        double air_pump = -1.0, air_valve = -1.0;
        for (const auto& cs : f.channels) {
            if (cs.slot < 0 || cs.slot >= 512) continue;
            const float v = read_channel_norm(universe_bytes, cs.slot, cs.fine_slot);
            auto it = levels.find(cs.kind);
            if (it == levels.end() || v > it->second) levels[cs.kind] = v;
            raw[cs.kind] = universe_bytes[cs.slot];
            if (authored_air && (cs.kind == f.water_spec.pump || cs.kind == f.water_spec.valve)) {
                const uint32_t coarse = universe_bytes[cs.slot];
                const double precise = cs.fine_slot < 0 || cs.fine_slot >= 512 ? coarse / 255.0
                    : ((coarse << 8) | universe_bytes[cs.fine_slot]) / 65535.0;
                if (cs.kind == f.water_spec.pump) air_pump = std::max(air_pump, precise);
                if (cs.kind == f.water_spec.valve) air_valve = std::max(air_valve, precise);
            }
        }

        /* Multi-head lamp groups + primary RGB/dimmer (matches decode.js) */
        glm::vec3 prev_rgb = f.rgb;
        float prev_light = f.light;
        glm::vec3 max_rgb(0.0f);
        float max_light = 0.0f;
        for (size_t g = 0; g < f.group_slots.size(); ++g) {
            float r = 0.0f, gr = 0.0f, b = 0.0f, w = 0.0f, dim = 1.0f;
            for (const auto& cs : f.group_slots[g]) {
                const float v = read_channel_norm(universe_bytes, cs.slot, cs.fine_slot);
                if (cs.kind == "R") r = std::max(r, v);
                else if (cs.kind == "G") gr = std::max(gr, v);
                else if (cs.kind == "B") b = std::max(b, v);
                else if (cs.kind == "W") w = std::max(w, v);
                else if (cs.kind == "dimmer") dim = v;
            }
            if (!f.group_has_rgb[g] && f.group_has_dimmer[g]) {
                r = gr = b = dim;
            } else {
                const float scale = f.group_has_dimmer[g] ? dim : 1.0f;
                r = std::min(1.0f, (r + w) * scale);
                gr = std::min(1.0f, (gr + w) * scale);
                b = std::min(1.0f, (b + w) * scale);
            }
            const float l = std::max({r, gr, b});
            f.groups[g] = glm::vec4(r, gr, b, l);
            max_rgb = glm::max(max_rgb, glm::vec3(r, gr, b));
            max_light = std::max(max_light, l);
        }
        if (!f.group_slots.empty()) {
            f.rgb = max_rgb;
            f.light = max_light;
            f.luma = f.light * (0.2126f * f.rgb.r + 0.7152f * f.rgb.g + 0.0722f * f.rgb.b);
        } else {
            f.rgb = glm::vec3(0.0f);
            f.light = 0.0f;
            f.luma = 0.0f;
        }
        if (glm::length(f.rgb - prev_rgb) > 1e-4f || std::abs(f.light - prev_light) > 1e-4f) {
            ++f.color_revision;
            ++color_revision;
        }

        /* Fixture fluid_controls evaluation (valve / pump_enabled / gas / ignition gates) */
        float pump_enabled = 1.0f;
        bool gas_on = false;
        bool ignition_on = false;
        for (const auto& fc : f.fluid_controls) {
            const auto it_raw = raw.find(fc.channel);
            const int byte_val = (it_raw != raw.end()) ? it_raw->second : 0;
            const bool on = (fc.pump_threshold >= 0) ? (byte_val >= fc.pump_threshold) : in_open_gate(byte_val, fc.on_ranges);
            if (fc.kind == "valve") {
                levels[fc.channel] = on ? 1.0f : 0.0f;
                if (authored_air && fc.channel == f.water_spec.pump) air_pump = on ? 1.0 : 0.0;
                if (authored_air && fc.channel == f.water_spec.valve) air_valve = on ? 1.0 : 0.0;
            } else if (fc.kind == "pump_enabled") {
                pump_enabled *= (on ? 1.0f : 0.0f);
            } else if (fc.kind == "gas") {
                gas_on = on;
            } else if (fc.kind == "ignition") {
                ignition_on = on;
            }
        }

        const auto it_bare_pump = levels.find("pump");
        f.pump_power = ((it_bare_pump != levels.end()) ? it_bare_pump->second : 0.0f) * pump_enabled;

        /* Water demand: pump * valve * openGate * pumpEnabled */
        if (f.water_spec.valid) {
            const auto it_pump = levels.find(f.water_spec.pump);
            const auto it_valve = levels.find(f.water_spec.valve);
            float lvl = (it_pump != levels.end()) ? it_pump->second : (it_valve != levels.end() ? 1.0f : 0.0f);
            if (it_valve != levels.end()) lvl *= it_valve->second;
            bool open = true;
            if (!f.water_spec.gate.empty()) {
                const auto it_gate = raw.find(f.water_spec.gate);
                open = in_open_gate(it_gate != raw.end() ? it_gate->second : 0, f.water_spec.open_ranges);
                if (!open) lvl = 0.0f;
            }
            lvl *= pump_enabled;
            f.local_valve_demand = (it_valve != levels.end()) ? (it_valve->second * pump_enabled) : lvl;
            f.water = std::clamp(lvl, 0.0f, 1.0f);
            if (authored_air) {
                const double pump = air_pump >= 0.0 ? air_pump : (air_valve >= 0.0 ? 1.0 : 0.0);
                f.authored_air_pressure = open ? pump * (air_valve >= 0.0 ? air_valve : 1.0) * pump_enabled : 0.0;
            }
            f.pump_power = std::max(f.pump_power, f.water);
            if (!f.water_spec.open_channel.empty()) {
                const auto it_open = levels.find(f.water_spec.open_channel);
                f.open = (it_open != levels.end()) ? it_open->second : 0.0f;
            }
        } else {
            f.water = 0.0f;
        }

        /* Flame demand */
        if (f.flame_spec.valid) {
            if (f.has_gas_ignition_controls) {
                f.flame = (gas_on && ignition_on) ? 1.0f : 0.0f;
            } else {
                const auto it_fl = levels.find(f.flame_channel);
                f.flame = (it_fl != levels.end()) ? it_fl->second : 0.0f;
            }
        } else {
            f.flame = 0.0f;
        }

        /* Motor enable & home controls */
        f.motor_enabled.clear();
        for (const auto& mc : f.motor_controls) {
            for (const auto& k : mc.kinds) f.motor_enabled[k] = true;
        }
        for (const auto& mc : f.motor_controls) {
            const auto it = levels.find(mc.channel);
            const float v = (it != levels.end()) ? it->second : 0.0f;
            const bool on = mc.enabled_above ? (v >= mc.threshold) : (v <= mc.threshold);
            if (!on) {
                for (const auto& k : mc.kinds) f.motor_enabled[k] = false;
            }
        }
        homed.clear();
        for (const auto& hc : f.home_controls) {
            const auto it = levels.find(hc.channel);
            const float v = (it != levels.end()) ? it->second : 0.0f;
            if (std::abs(v - hc.value) <= hc.tolerance) {
                for (const auto& k : hc.kinds) homed[k] = hc.angle;
            }
        }

        /* Turn state (continuous CW/CCW rotation) */
        f.turn_state.clear();
        constexpr float kEps = 1e-6f;
        for (const auto& tc : f.turn_controls) {
            const auto it = raw.find(tc.channel);
            const float v = (it != raw.end() ? static_cast<float>(it->second) : 0.0f) * (1.0f / 255.0f);
            int dir = 0;
            float spd = 0.0f;
            if (!in_stop_ranges(v, tc.stop_ranges, kEps)) {
                if (tc.cw.valid && v >= tc.cw.lo - kEps && v <= tc.cw.hi + kEps) {
                    dir = 1;
                    spd = turn_speed(v, tc.cw, tc.cw_speed);
                } else if (tc.ccw.valid && v >= tc.ccw.lo - kEps && v <= tc.ccw.hi + kEps) {
                    dir = -1;
                    spd = turn_speed(v, tc.ccw, tc.ccw_speed);
                }
            }
            auto [state, first] = f.turn_state.try_emplace(tc.kind);
            if (first || (dir != 0 && (spd > 0.0f || state->second.speed == 0.0f))) {
                state->second.dir = dir;
                state->second.speed = spd;
            }
        }
        for (const auto& [k, en] : f.motor_enabled) {
            if (!en) {
                f.turn_state[k] = TurnState{0, 0.0f, false};
            }
        }

        /* Decode target geometry for fixtures without articulated models. */
        glm::mat4 chain = f.mount;
        float lift_m = 0.0f;
        for (const auto& j : f.joints) {
            const auto it_lvl = levels.find(j.kind);
            const float raw_v = (it_lvl != levels.end()) ? it_lvl->second : 0.0f;
            const float u = j.invert ? (1.0f - raw_v) : raw_v;
            const float lo = std::min(j.min_val, j.max_val);
            const float hi = std::max(j.min_val, j.max_val);
            const auto home = homed.find(j.kind);
            const float target = home != homed.end() ? std::clamp(home->second, lo, hi) : lo + (hi - lo) * u;
            const auto enabled = f.motor_enabled.find(j.kind);
            const float units = j.role == "lift" ? 1.0f : kDegToRad;
            auto [position, first_target] = f.target_angles_rad.try_emplace(j.kind, std::clamp(0.0f, lo, hi) * units);
            const float before = position->second;
            if (enabled == f.motor_enabled.end() || enabled->second) position->second = target * units;
            if (home != homed.end()) {
                if (auto turn = f.turn_state.find(j.kind); turn != f.turn_state.end()) {
                    turn->second.dir = 0;
                    turn->second.speed = 0.0f;
                }
            }
            f.has_active_motor_transition = true;
            if (first_target || before != position->second) f.pose_dirty = true;
            if (j.role == "lift") {
                lift_m = position->second;
            } else {
                chain = chain * glm::rotate(glm::mat4(1.0f), position->second, j.axis);
            }
        }
        if (std::abs(lift_m - f.lift) > 1e-5f) ++pose_revision;
        f.lift = lift_m;
        const glm::vec3 world_dir = glm::mat3(chain) * f.outlet_dir;
        f.dir = glm::length(world_dir) > 1e-5f ? glm::normalize(world_dir) : glm::vec3(0.0f, 1.0f, 0.0f);
        changed_fixtures.push_back(idx);
        ++decoded_fixtures_total;
    }

    /* Multi-hop topological hydraulic pressure solver (pumps -> manifolds -> valves -> nozzles, O(V+E)).
       Preserves exact 1-hop parity (upstream * local_valve_demand) when pipe_loss==0 & check_valve_decay==0. */
    if (hydraulic_topo_order.size() != fixtures.size()) {
        rebuild_hydraulic_graph();
    }
    for (const size_t idx : hydraulic_topo_order) {
        auto& f = fixtures[idx];
        if (f.water_input_indices.empty()) {
            f.hydraulic_pressure = f.water_spec.valid ? f.water : f.pump_power;
            f.check_valve_pressure = f.hydraulic_pressure;
            continue;
        }
        float upstream = 0.0f;
        if (f.water_input_indices.size() == 1u) {
            const int uidx = f.water_input_indices[0];
            if (uidx >= 0 && static_cast<size_t>(uidx) < fixtures.size()) {
                upstream = fixtures[static_cast<size_t>(uidx)].hydraulic_pressure;
            }
        } else {
            /* Parallel manifold inputs combine pressure smoothly without exceeding 1.0 */
            float rem = 1.0f;
            for (const int uidx : f.water_input_indices) {
                if (uidx < 0 || static_cast<size_t>(uidx) >= fixtures.size()) continue;
                const float p = std::clamp(fixtures[static_cast<size_t>(uidx)].hydraulic_pressure, 0.0f, 1.0f);
                rem *= (1.0f - p);
            }
            upstream = 1.0f - rem;
        }
        const float raw_p = std::clamp(upstream * (1.0f - f.pipe_loss) * f.local_valve_demand, 0.0f, 1.0f);
        if (f.check_valve_decay > 0.0f) {
            f.check_valve_pressure = std::max(raw_p, f.check_valve_pressure * (1.0f - f.check_valve_decay));
        } else {
            f.check_valve_pressure = raw_p;
        }
        f.hydraulic_pressure = f.check_valve_pressure;
        f.water = f.hydraulic_pressure;
        f.authored_air_pressure = -1.0;
    }
}

bool RigState::advance_motion(float dt_seconds, bool snap_motors) {
    const float dt = std::max(0.0f, dt_seconds);
    const float decay = 1.0f - std::exp(-dt / kMotorTau);
    const float alc_alpha = 1.0f - std::exp(-dt / 0.08f);
    bool needs_frame = false;
    for (auto& f : fixtures) {
        if (snap_motors || f.has_active_motor_transition) {
            f.has_active_motor_transition = false;
            /* Move-in-Dry pre-positioning: dry motorized fixtures slew cleanly at 1.5x speed before water opens. */
            const float dry_speed_mult = (f.move_in_dry && f.water <= 0.01f) ? 1.5f : 1.0f;
            for (const auto& j : f.joints) {
                const auto target_it = f.target_angles_rad.find(j.kind);
                if (target_it == f.target_angles_rad.end()) continue;
                const float target = target_it->second;
                auto [current, first] = f.current_angles_rad.try_emplace(j.kind, target);
                const float previous = current->second;
                const auto turn_it = f.turn_state.find(j.kind);
                const TurnState* turn = turn_it == f.turn_state.end() ? nullptr : &turn_it->second;
                const bool enabled = !turn || turn->enabled;
                float next = enabled ? target : previous;
                if (!snap_motors && j.role == "lift") {
                    const float step = std::max(0.01f, j.speed == 0.0f ? 1.0f : j.speed) * dry_speed_mult * dt;
                    next = enabled ? previous + std::clamp((target - previous) * decay, -step, step) : previous;
                } else if (!snap_motors) {
                    next = motor_step(previous, target, dt, j.speed * dry_speed_mult, turn, false);
                }
                const bool spinning = j.role != "lift" && turn && enabled && turn->dir != 0 && turn->speed > 0.0f;
                const bool following = j.role == "lift" || !turn || turn->dir == 0;
                if (following && enabled && std::abs(target - next) < 1e-6f) next = target;
                f.has_active_motor_transition |= !snap_motors && (spinning || (following && enabled && target != next));
                if (first || next != previous) {
                    current->second = next;
                    f.pose_dirty = true;
                    ++pose_revision;
                    needs_frame = true;
                }
            }
            needs_frame |= f.has_active_motor_transition;
        }
        /* Live ALC 2.0 runtime tracking: steer linked lamp tilt toward active water jet apex (DMX runtime only). */
        if (f.alc_enabled && f.alc_target_index >= 0 && static_cast<size_t>(f.alc_target_index) < fixtures.size()) {
            const auto& jet = fixtures[static_cast<size_t>(f.alc_target_index)];
            if (jet.water > 0.02f) {
                const glm::vec3 lamp_pos = f.effective_anchor();
                const glm::vec3 jet_pos = jet.effective_anchor();
                const float apex_y = jet_pos.y + jet.water * std::max(0.5f, jet.water_spec.height) * 0.72f;
                const float horiz = std::max(0.35f, std::hypot(jet_pos.x - lamp_pos.x, jet_pos.z - lamp_pos.z));
                const float desired_pitch = std::clamp(std::atan2(apex_y - lamp_pos.y, horiz) * f.alc_gain, -1.2f, 1.35f);
                f.alc_smooth_pitch_rad = snap_motors ? desired_pitch : (f.alc_smooth_pitch_rad + (desired_pitch - f.alc_smooth_pitch_rad) * alc_alpha);
                for (const auto& j : f.joints) {
                    if (j.role != "lift" && (j.kind == "motor_x" || j.kind == "motor_y")) {
                        const float lo = std::min(j.min_val, j.max_val) * kDegToRad;
                        const float hi = std::max(j.min_val, j.max_val) * kDegToRad;
                        const float clamped_pitch = std::clamp(f.alc_smooth_pitch_rad, lo, hi);
                        auto& cur = f.current_angles_rad[j.kind];
                        if (std::abs(cur - clamped_pitch) > 1e-4f) {
                            cur = clamped_pitch;
                            f.pose_dirty = true;
                            ++pose_revision;
                            needs_frame = true;
                        }
                        break;
                    }
                }
            }
        }
    }
    return needs_frame;
}

void RigState::decode_frame(const uint8_t* payload, size_t payload_len, float dt_seconds, bool snap_motors) {
    decode_targets(payload, payload_len);
    advance_motion(dt_seconds, snap_motors);
}

AABB RigState::compute_bounds() const {
    AABB box;
    for (const auto& f : fixtures) {
        box.expand(f.anchor);
    }
    if (!box.valid()) {
        box.expand(glm::vec3(-5.0f, 0.0f, -5.0f));
        box.expand(glm::vec3(5.0f, 2.0f, 5.0f));
    }
    return box;
}

} // namespace e3d::dx12
