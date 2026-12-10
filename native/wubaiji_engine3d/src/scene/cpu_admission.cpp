#include "scene/cpu_admission.hpp"

#include "core/math_types.hpp"
#include "dmx/rig_decoder.hpp"

#include <algorithm>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <unordered_set>

namespace fs = std::filesystem;

namespace e3d::dx12 {
namespace {

bool is_finite(double v) {
    return std::isfinite(v);
}

bool is_finite_vec3(const glm::vec3& v) {
    return std::isfinite(v.x) && std::isfinite(v.y) && std::isfinite(v.z);
}

bool read_json_bounded(const fs::path& path, size_t max_bytes, nlohmann::json& out) {
    std::ifstream in(path, std::ios::binary | std::ios::ate);
    if (!in.is_open()) return false;
    const auto sz = in.tellg();
    if (sz <= 0 || static_cast<size_t>(sz) > max_bytes) return false;
    std::string buf(static_cast<size_t>(sz), '\0');
    in.seekg(0, std::ios::beg);
    if (!in.read(buf.data(), sz)) return false;
    try {
        out = nlohmann::json::parse(buf);
        return true;
    } catch (...) {
        return false;
    }
}

} // namespace

nlohmann::json native_workspace_defaults_json() {
    EnvironmentState env;
    return {
        {"version", 1},
        {"environment", {
            {"water_enabled", env.water_enabled ? 1 : 0},
            {"jet_wind_enabled", env.wind_enabled ? 1 : 0},
            {"native_reflection", env.reflection_enabled ? 1 : 0},
            {"rain_enabled", env.rain_enabled ? 1 : 0},
            {"atmosphere_enabled", env.atmosphere_enabled ? 1 : 0},
            {"clouds_enabled", env.clouds_enabled},
            {"water_y", env.water_y},
            {"rain_quality", env.rain_quality},
            {"fog_color_source", 1},
            {"constant_weather", {
                {"wind_m_s", {env.wind_xz.x, 0.0, env.wind_xz.y}},
                {"rain_mm_h", env.rain_mm_h},
                {"wetness", env.wetness},
                {"fog_extinction_per_m", env.fog_extinction},
                {"cloud_cover", 0.45},
                {"gust_amplitude_m_s", env.gust_amplitude},
                {"gust_period_seconds", env.gust_period_seconds},
            }},
        }},
        {"look", {
            {"enabled", 1},
            {"solar_hour", env.solar_hour},
            {"day_length_seconds", env.day_length_seconds},
            {"azimuth_radians", env.azimuth_radians},
            {"sunlight_scale", env.sunlight_scale},
            {"water_body_color", {env.water_body_color.r, env.water_body_color.g, env.water_body_color.b}},
        }},
        {"weather_keys", nlohmann::json::array()},
        {"contact_splash", {
            {"enabled", env.contact_splash ? 1 : 0},
            {"surface_enabled", 1},
            {"water_y", env.water_y},
        }},
        {"snow_visual", {
            {"density", env.snow_density},
        }},
        {"device_overlay", env.device_overlay},
        {"hdr_preview", env.hdr_preview},
        {"visual_mode", env.render_mode},
        {"soft_kuwahara", env.soft_kuwahara},
        {"water_presentation", {
            {"enabled", 0},
            {"gain", 0.0},
        }},
        {"environment_art", {
            {"version", 1},
            {"sky", env.art.sky},
            {"ocean", env.art.ocean},
            {"aerial", env.art.aerial},
            {"weather", env.art.weather},
            {"stars", env.art.stars},
            {"aurora", env.art.aurora},
            {"moon", env.art.moon},
            {"cloud_coverage_bias", env.art.cloud_coverage_bias},
            {"cloud_altitude_km", env.art.cloud_altitude_km},
            {"wave_scale", env.art.wave_scale},
            {"aerial_distance_m", env.art.aerial_distance_m},
        }},
        {"water_source_policy", {
            {"version", 1},
            {"policy_id", "authored-water-source-candidate-1"},
            {"enabled", env.lighting_policy.enabled},
            {"integrated_lamps", env.lighting_policy.integrated_lamps},
            {"night_lamp_only", env.lighting_policy.night_lamp_only},
            {"game_sprites", false},
            {"surface_softening", false},
            {"source_response", env.lighting_policy.source_response},
            {"volume_response", env.lighting_policy.volume_response},
            {"lamp_intensity", env.lighting_policy.lamp_intensity},
            {"range_m", 15.0},
            {"inner_degrees", env.lighting_policy.inner_degrees},
            {"outer_degrees", env.lighting_policy.outer_degrees},
            {"source_radius_m", env.lighting_policy.source_radius_m},
        }},
        {"simulation_settings", {
            {"version", 1},
            {"packet_capacity", 262144},
            {"fixed_step_seconds", 1.0 / 120.0},
            {"maximum_ports", 65536},
        }},
    };
}

bool validate_environment_art(const EnvironmentArt& art, std::string& out_error) {
    if (!is_finite(art.cloud_coverage_bias) || art.cloud_coverage_bias < -0.3f || art.cloud_coverage_bias > 0.3f) {
        out_error = "cloud_coverage_bias must be finite in [-0.3, 0.3]";
        return false;
    }
    if (!is_finite(art.cloud_altitude_km) || art.cloud_altitude_km < 0.6f || art.cloud_altitude_km > 4.0f) {
        out_error = "cloud_altitude_km must be finite in [0.6, 4.0]";
        return false;
    }
    if (!is_finite(art.wave_scale) || art.wave_scale < 0.25f || art.wave_scale > 3.0f) {
        out_error = "wave_scale must be finite in [0.25, 3.0]";
        return false;
    }
    if (!is_finite(art.aerial_distance_m) || art.aerial_distance_m < 300.0f || art.aerial_distance_m > 20000.0f) {
        out_error = "aerial_distance_m must be finite in [300.0, 20000.0]";
        return false;
    }
    return true;
}

bool validate_lighting_policy(const LightingPolicy& p, std::string& out_error) {
    if (!is_finite(p.source_response) || p.source_response < 0.0f || p.source_response > 1.0f) {
        out_error = "source_response must be finite in [0, 1]";
        return false;
    }
    if (!is_finite(p.volume_response) || p.volume_response < 0.0f || p.volume_response > 1.0f) {
        out_error = "volume_response must be finite in [0, 1]";
        return false;
    }
    if (!is_finite(p.lamp_intensity) || p.lamp_intensity < 0.0f || p.lamp_intensity > 100.0f) {
        out_error = "lamp_intensity must be finite in [0, 100]";
        return false;
    }
    if (!is_finite(p.range_m) || p.range_m <= 0.0f || p.range_m > 50.0f) {
        out_error = "range_m must be finite in (0, 50]";
        return false;
    }
    if (!is_finite(p.inner_degrees) || !is_finite(p.outer_degrees) ||
        p.inner_degrees < 0.0f || p.inner_degrees >= p.outer_degrees || p.outer_degrees >= 80.0f) {
        out_error = "Invalid source-light cone: require 0 <= inner_degrees < outer_degrees < 80";
        return false;
    }
    if (!is_finite(p.source_radius_m) || p.source_radius_m < 0.001f || p.source_radius_m > 2.0f) {
        out_error = "source_radius_m must be finite in [0.001, 2.0]";
        return false;
    }
    return true;
}

bool validate_water_source_policy_json(const nlohmann::json& j, std::string& out_error) {
    if (!j.is_object()) {
        out_error = "water_source_policy payload must be a JSON object";
        return false;
    }
    if (j.contains("version") && (!j["version"].is_number_integer() || j["version"].get<int>() != 1)) {
        out_error = "Unsupported water_source_policy version";
        return false;
    }
    if (j.contains("policy_id") && (!j["policy_id"].is_string() ||
        j["policy_id"].get<std::string>() != "authored-water-source-candidate-1")) {
        out_error = "Unknown source-light policy_id";
        return false;
    }
    if (j.value("game_sprites", false) || j.value("surface_softening", false)) {
        out_error = "Experimental water appearance flags (game_sprites/surface_softening) are not admitted";
        return false;
    }
    LightingPolicy p;
    try {
        if (j.contains("enabled")) p.enabled = j.at("enabled").get<bool>();
        if (j.contains("integrated_lamps")) p.integrated_lamps = j.at("integrated_lamps").get<bool>();
        if (j.contains("night_lamp_only")) p.night_lamp_only = j.at("night_lamp_only").get<bool>();
        if (j.contains("source_response")) p.source_response = j.at("source_response").get<float>();
        if (j.contains("volume_response")) p.volume_response = j.at("volume_response").get<float>();
        if (j.contains("lamp_intensity")) p.lamp_intensity = j.at("lamp_intensity").get<float>();
        if (j.contains("range_m")) p.range_m = j.at("range_m").get<float>();
        if (j.contains("inner_degrees")) p.inner_degrees = j.at("inner_degrees").get<float>();
        if (j.contains("outer_degrees")) p.outer_degrees = j.at("outer_degrees").get<float>();
        if (j.contains("source_radius_m")) p.source_radius_m = j.at("source_radius_m").get<float>();
    } catch (const std::exception& ex) {
        out_error = std::string("Malformed water_source_policy field: ") + ex.what();
        return false;
    }
    return validate_lighting_policy(p, out_error);
}

bool validate_simulation_settings(const SimulationAdmissionSettings& s, std::string& out_error) {
    if (s.packet_capacity == 0 || s.packet_capacity > 10000000ull) {
        out_error = "packet_capacity must be in [1, 10000000]";
        return false;
    }
    if (!is_finite(s.fixed_step_seconds) || s.fixed_step_seconds < 0.001 || s.fixed_step_seconds > 0.1) {
        out_error = "fixed_step_seconds must be finite in [0.001, 0.1]";
        return false;
    }
    if (s.maximum_ports == 0 || s.maximum_ports > 65536u) {
        out_error = "maximum_ports must be in [1, 65536]";
        return false;
    }
    return true;
}

bool validate_workspace_environment(const EnvironmentState& env, std::string& out_error) {
    if (env.render_mode < 0 || env.render_mode > 2) {
        out_error = "render_mode must be 0, 1, or 2";
        return false;
    }
    if (!is_finite(env.solar_hour) || !is_finite(env.day_length_seconds) || env.day_length_seconds < 0.0f ||
        !is_finite(env.azimuth_radians) || !is_finite(env.sunlight_scale) || env.sunlight_scale < 0.0f) {
        out_error = "Solar/lighting parameters must be finite and nonnegative";
        return false;
    }
    if (!is_finite_vec3(env.water_body_color) ||
        env.water_body_color.r < 0.0f || env.water_body_color.g < 0.0f || env.water_body_color.b < 0.0f) {
        out_error = "water_body_color must be finite and nonnegative";
        return false;
    }
    if (!is_finite(env.cloud_cover) || env.cloud_cover < 0.0f || env.cloud_cover > 1.0f ||
        !is_finite(env.fog_extinction) || env.fog_extinction < 0.0f ||
        !is_finite(env.rain_mm_h) || env.rain_mm_h < 0.0f ||
        !is_finite(env.snow_density) || env.snow_density < 0.0f ||
        !is_finite(env.wetness) || env.wetness < 0.0f || env.wetness > 1.0f ||
        !is_finite(env.water_y) ||
        !is_finite(env.wind_xz.x) || !is_finite(env.wind_xz.y) ||
        !is_finite(env.gust_amplitude) || env.gust_amplitude < 0.0f ||
        !is_finite(env.gust_period_seconds) || env.gust_period_seconds <= 0.0f) {
        out_error = "Weather or water parameters out of valid finite range";
        return false;
    }
    if (env.weather_keys.size() > 65536u) {
        out_error = "weather_keys exceeds 65536 limit";
        return false;
    }
    for (const auto& wk : env.weather_keys) {
        if (!is_finite(wk.time_seconds) || wk.time_seconds < 0.0 ||
            !is_finite_vec3(wk.state.wind_m_s) || !is_finite(wk.state.rain_mm_h) ||
            !is_finite(wk.state.wetness) || !is_finite(wk.state.fog_extinction_per_m) ||
            !is_finite(wk.state.cloud_cover) || !is_finite(wk.state.gust_amplitude_m_s)) {
            out_error = "weather_keys contains non-finite values";
            return false;
        }
    }
    if (!validate_environment_art(env.art, out_error)) return false;
    if (!validate_lighting_policy(env.lighting_policy, out_error)) return false;
    return true;
}

CpuAdmissionResult admit_cpu_section(
    const std::string& section,
    const EnvironmentState* env,
    const nlohmann::json& rig_fixtures,
    const std::vector<uint32_t>& domain_universes,
    const SimulationAdmissionSettings& sim_settings,
    const nlohmann::json& payload_json) {
    CpuAdmissionResult res;

    if (section == "environment_art") {
        EnvironmentArt art;
        if (env) {
            art = env->art;
        } else if (payload_json.is_object()) {
            EnvironmentState tmp;
            tmp.apply_json({{"art", payload_json}});
            art = tmp.art;
        }
        if (!validate_environment_art(art, res.error)) return res;
        res.ok = true;
        res.summary = {
            {"scope", "native-cpu-environment-art"},
            {"sky", art.sky}, {"ocean", art.ocean}, {"aerial", art.aerial}, {"weather", art.weather},
            {"stars", art.stars}, {"aurora", art.aurora}, {"moon", art.moon},
            {"cloud_coverage_bias", art.cloud_coverage_bias},
            {"cloud_altitude_km", art.cloud_altitude_km},
            {"wave_scale", art.wave_scale},
            {"aerial_distance_m", art.aerial_distance_m},
            {"gpu_atomic", false},
        };
        return res;
    }

    if (section == "water_source_policy") {
        if (payload_json.is_object() && !payload_json.empty()) {
            if (!validate_water_source_policy_json(payload_json, res.error)) return res;
        } else if (env) {
            if (!validate_lighting_policy(env->lighting_policy, res.error)) return res;
        } else {
            res.error = "Missing water_source_policy input";
            return res;
        }
        res.ok = true;
        res.summary = {{"scope", "native-cpu-water-source-policy"}, {"admitted", true}, {"gpu_atomic", false}};
        return res;
    }

    if (section == "workspace") {
        EnvironmentState candidate = env ? *env : EnvironmentState{};
        if (!env && payload_json.is_object()) candidate.apply_json(payload_json);
        if (!validate_workspace_environment(candidate, res.error)) return res;
        res.ok = true;
        res.summary = {
            {"scope", "native-cpu-workspace"},
            {"admitted", true},
            {"render_mode", candidate.render_mode},
            {"soft_kuwahara", candidate.soft_kuwahara},
            {"gpu_atomic", false},
        };
        return res;
    }

    if (section == "simulation_settings") {
        if (!validate_simulation_settings(sim_settings, res.error)) return res;
        res.ok = true;
        res.summary = {
            {"scope", "native-cpu-simulation-settings"},
            {"packet_capacity", sim_settings.packet_capacity},
            {"fixed_step_seconds", sim_settings.fixed_step_seconds},
            {"maximum_ports", sim_settings.maximum_ports},
            {"gpu_atomic", false},
        };
        return res;
    }

    if (section == "curve_layout" || section == "device_placement") {
        if (!validate_simulation_settings(sim_settings, res.error)) return res;
        if (domain_universes.size() > 96u) {
            res.error = "Domain exceeds 96 universes limit";
            return res;
        }
        std::unordered_set<uint32_t> seen_u;
        for (uint32_t u : domain_universes) {
            if (u == 0 || u > 63999u) {
                res.error = "Invalid 1-based DMX universe in domain";
                return res;
            }
            if (!seen_u.insert(u).second) {
                res.error = "Duplicate DMX universe in domain";
                return res;
            }
        }
        if (rig_fixtures.is_array() && rig_fixtures.size() > 65536u) {
            res.error = "Fixture count exceeds 65536 limit";
            return res;
        }
        std::unordered_set<std::string> seen_ids;
        if (rig_fixtures.is_array()) {
            for (const auto& f : rig_fixtures) {
                if (!f.is_object()) {
                    res.error = "Fixture rig entry must be an object";
                    return res;
                }
                const std::string id = f.value("id", "");
                if (id.empty() || !seen_ids.insert(id).second) {
                    res.error = "Fixture ID must be nonempty and unique";
                    return res;
                }
            }
        }
        RigState temp_rig;
        std::vector<int> dom_ints;
        dom_ints.reserve(domain_universes.size());
        for (uint32_t u : domain_universes) dom_ints.push_back(static_cast<int>(u));
        nlohmann::json rig_doc = {
            {"fixtures", rig_fixtures.is_array() ? rig_fixtures : nlohmann::json::array()},
        };
        if (!temp_rig.load_from_json(rig_doc, dom_ints)) {
            res.error = "Invalid fixture rig specification";
            return res;
        }
        res.ok = true;
        res.summary = {
            {"scope", section == "curve_layout" ? "native-cpu-profile-pose-final512"
                                                : "native-cpu-metadata-profile-asset-only"},
            {"fixture_count", temp_rig.fixtures.size()},
            {"domain_count", domain_universes.size()},
            {"diagnostic_count", 0},
            {"final512_submitted", section == "curve_layout" && !domain_universes.empty()},
            {"gpu_atomic", false},
        };
        return res;
    }

    res.error = "Unknown CPU admission section: " + section;
    return res;
}

bool load_device_library_catalog(
    const std::string& resource_root,
    const std::string& family_filter,
    nlohmann::json& out_catalog,
    std::string& out_error) {
    out_catalog = {
        {"format", "wubaiji.device-library-catalog-v1"},
        {"families", nlohmann::json::array()},
        {"models", nlohmann::json::array()},
        {"profiles_count", 0},
        {"whole_installation_present", false},
    };
    if (resource_root.empty()) {
        return true;
    }
    const fs::path root = path_from_utf8(resource_root);
    const fs::path engine_res = root / "resources" / "engine3d";

    nlohmann::json registry;
    if (read_json_bounded(engine_res / "verified_visual_registry.json", 4 * 1024 * 1024, registry)) {
        if (registry.contains("families") && registry["families"].is_array()) {
            for (const auto& fam : registry["families"]) {
                if (!family_filter.empty() && fam.value("id", "") != family_filter) continue;
                out_catalog["families"].push_back(fam);
            }
        }
        if (registry.contains("models") && registry["models"].is_array()) {
            for (const auto& mod : registry["models"]) {
                if (!family_filter.empty() && mod.value("physical_family", "") != family_filter) continue;
                out_catalog["models"].push_back(mod);
            }
        }
        if (registry.contains("format")) out_catalog["registry_format"] = registry["format"];
    }

    nlohmann::json profiles;
    if (read_json_bounded(engine_res / "real-device-display-bindings.json", 16 * 1024 * 1024, profiles) &&
        profiles.contains("profiles") && profiles["profiles"].is_array()) {
        size_t count = 0;
        nlohmann::json filtered_profiles = nlohmann::json::array();
        for (const auto& p : profiles["profiles"]) {
            if (!family_filter.empty() && p.value("physical_family", "") != family_filter) continue;
            ++count;
            filtered_profiles.push_back({
                {"physical_family", p.value("physical_family", "")},
                {"source_signature", p.value("source_signature", "")},
                {"source_names_for_binding", p.value("source_names_for_binding", nlohmann::json::array())},
            });
        }
        out_catalog["profiles_count"] = count;
        out_catalog["profiles"] = std::move(filtered_profiles);
    }

    std::error_code ec;
    out_catalog["whole_installation_present"] = fs::is_regular_file(engine_res / "whole-rig-installation.json", ec);
    out_error.clear();
    return true;
}

} // namespace e3d::dx12
