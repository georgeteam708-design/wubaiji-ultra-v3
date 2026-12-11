#include "scene/environment_look.hpp"

#include <algorithm>
#include <cmath>

namespace e3d::dx12 {
namespace {

float smoothstep_f(float a, float b, float x) {
    const float t = std::clamp((x - a) / (b - a), 0.0f, 1.0f);
    return t * t * (3.0f - 2.0f * t);
}

struct Palette {
    glm::vec3 day;
    glm::vec3 golden;
    glm::vec3 twilight;
    glm::vec3 night;
};

constexpr Palette kZenith{
    {0.040f, 0.185f, 0.70f},
    {0.085f, 0.14f, 0.40f},
    {0.020f, 0.030f, 0.105f},
    {0.0035f, 0.0065f, 0.022f},
};
constexpr Palette kHorizon{
    {0.46f, 0.72f, 0.96f},
    {1.05f, 0.56f, 0.30f},
    {0.30f, 0.13f, 0.20f},
    {0.010f, 0.017f, 0.042f},
};
constexpr Palette kAmbient{
    {0.27f, 0.33f, 0.42f},
    {0.30f, 0.24f, 0.25f},
    {0.070f, 0.060f, 0.100f},
    {0.026f, 0.036f, 0.072f},
};
constexpr Palette kSun{
    {1.0f, 0.96f, 0.86f},
    {1.0f, 0.58f, 0.30f},
    {1.0f, 0.45f, 0.25f},
    {1.0f, 0.45f, 0.25f},
};

glm::vec3 pick_palette(const Palette& p, float elevation) {
    if (elevation >= 0.05f) {
        return glm::mix(p.golden, p.day, smoothstep_f(0.05f, 0.36f, elevation));
    }
    if (elevation >= -0.03f) {
        return glm::mix(p.twilight, p.golden, smoothstep_f(-0.03f, 0.05f, elevation));
    }
    return glm::mix(p.night, p.twilight, smoothstep_f(-0.22f, -0.03f, elevation));
}

bool read_normal_surface(const nlohmann::json& row, ImportedWaterNormal& material) {
    if (!row.is_object()) return false;
    const auto matrix = row.find("world_matrix"), scale = row.find("scale_xy");
    const auto tile = row.find("tile_size"), bump = row.find("bump_scale");
    const auto finite = [](const auto& v) { return v.is_number() && std::isfinite(v.template get<float>()); };
    if (matrix == row.end() || !matrix->is_array() || matrix->size() != 16 ||
        scale == row.end() || !scale->is_array() || scale->size() != 2 ||
        tile == row.end() || bump == row.end() || !finite(*tile) || !finite(*bump) ||
        !std::all_of(matrix->begin(), matrix->end(), finite) || !std::all_of(scale->begin(), scale->end(), finite)) return false;
    const auto& m = *matrix;
    const glm::vec2 u{m[0].get<float>(), m[8].get<float>()}, v{m[2].get<float>(), m[10].get<float>()};
    const glm::vec2 period = glm::abs(tile->get<float>() * glm::vec2((*scale)[0].get<float>(), (*scale)[1].get<float>()));
    if (glm::dot(u, u) <= 1.0e-12f || glm::dot(v, v) <= 1.0e-12f ||
        !std::isfinite(period.x) || !std::isfinite(period.y) || glm::any(glm::lessThanEqual(period, glm::vec2(1.0e-6f)))) return false;
    material.origin = glm::vec2(m[3].get<float>(), m[11].get<float>());
    material.tangent_u = glm::normalize(u);
    const glm::vec2 perpendicular = v - glm::dot(v, material.tangent_u) * material.tangent_u;
    if (glm::dot(perpendicular, perpendicular) <= 1.0e-12f) return false;
    material.tangent_v = glm::normalize(perpendicular);
    material.inverse_period = 1.0f / period;
    material.bump_scale = bump->get<float>();
    return true;
}

std::shared_ptr<const ImportedWaterNormal> read_imported_water_normal(const nlohmann::json& record) {
    if (!record.is_object()) return {};
    const auto file = record.find("file"), surfaces = record.find("surfaces");
    if (file == record.end() || !file->is_string() || surfaces == record.end() || !surfaces->is_array()) return {};
    auto material = std::make_shared<ImportedWaterNormal>();
    material->path = file->get<std::string>();
    if (!path_from_utf8(material->path).is_absolute()) return {};
    for (const auto& row : *surfaces) {
        if (read_normal_surface(row, *material)) return material;
    }
    return {};
}

} // namespace

void EnvironmentState::apply_json(const nlohmann::json& j) {
    if (!j.is_object()) return;
    if (const auto normal = j.find("imported_water_normal"); normal != j.end()) {
        imported_water_normal = read_imported_water_normal(*normal);
    }
    if (j.contains("hdr_preview") && j["hdr_preview"].is_boolean()) hdr_preview = j["hdr_preview"].get<bool>();
    if (j.contains("hour") && j["hour"].is_number()) solar_hour = j["hour"].get<float>();
    if (j.contains("day_length") && j["day_length"].is_number()) day_length_seconds = j["day_length"].get<float>();
    if (j.contains("azimuth") && j["azimuth"].is_number()) azimuth_radians = j["azimuth"].get<float>();
    if (j.contains("sunlight") && j["sunlight"].is_number()) sunlight_scale = j["sunlight"].get<float>();
    if (j.contains("water_color") && j["water_color"].is_array() && j["water_color"].size() >= 3) {
        water_body_color = glm::vec3(j["water_color"][0].get<float>(), j["water_color"][1].get<float>(), j["water_color"][2].get<float>());
    }
    if (j.contains("cloud") && j["cloud"].is_number()) cloud_cover = j["cloud"].get<float>();
    if (j.contains("fog") && j["fog"].is_number()) fog_extinction = j["fog"].get<float>();
    if (j.contains("rain") && j["rain"].is_number()) rain_mm_h = j["rain"].get<float>();
    if (j.contains("wind") && j["wind"].is_array() && j["wind"].size() >= 2) {
        wind_xz = glm::vec2(j["wind"][0].get<float>(), j["wind"][1].get<float>());
    }
    if (j.contains("snow") && j["snow"].is_number()) snow_density = j["snow"].get<float>();
    if (j.contains("wetness") && j["wetness"].is_number()) wetness = j["wetness"].get<float>();
    if (j.contains("gust") && j["gust"].is_number()) gust_amplitude = j["gust"].get<float>();
    if (j.contains("gust_period") && j["gust_period"].is_number()) gust_period_seconds = std::max(0.5f, j["gust_period"].get<float>());
    if (j.contains("atmosphere") && j["atmosphere"].is_boolean()) atmosphere_enabled = j["atmosphere"].get<bool>();
    if (j.contains("rain_enabled") && j["rain_enabled"].is_boolean()) rain_enabled = j["rain_enabled"].get<bool>();
    if (j.contains("water_y") && j["water_y"].is_number()) water_y = j["water_y"].get<float>();
    if (j.contains("contact_splash") && j["contact_splash"].is_boolean()) contact_splash = j["contact_splash"].get<bool>();
    if (j.contains("wind_enabled") && j["wind_enabled"].is_boolean()) wind_enabled = j["wind_enabled"].get<bool>();
    if (j.contains("water") && j["water"].is_boolean()) water_enabled = j["water"].get<bool>();
    if (j.contains("reflection") && j["reflection"].is_boolean()) reflection_enabled = j["reflection"].get<bool>();
    if (j.contains("rain_quality") && j["rain_quality"].is_number_integer()) rain_quality = std::clamp(j["rain_quality"].get<int>(), 0, 2);
    if (j.contains("clouds") && j["clouds"].is_boolean()) clouds_enabled = j["clouds"].get<bool>();
    if (j.contains("overlay") && j["overlay"].is_boolean()) device_overlay = j["overlay"].get<bool>();
    if (j.contains("soft_kuwahara") && j["soft_kuwahara"].is_boolean())
        soft_kuwahara = j["soft_kuwahara"].get<bool>();
    for (const char* rkey : {"render_mode", "renderMode", "mode"}) {
        if (j.contains(rkey)) {
            if (j[rkey].is_string()) {
                const auto s = j[rkey].get<std::string>();
                if (s == "stylized_2d_graphic" || s == "2d" || s == "arknights") render_mode = 1;
                else if (s == "anime_genshin" || s == "genshin" || s == "anime") render_mode = 2;
                else if (s == "fantasy_aaa" || s == "3a" || s == "aaa") render_mode = 0;
            } else if (j[rkey].is_number_integer()) {
                render_mode = std::clamp(j[rkey].get<int>(), 0, 2);
            }
            break;
        }
    }

    if (j.contains("art") && j["art"].is_object()) {
        const auto& a = j["art"];
        if (a.contains("sky") && a["sky"].is_boolean()) art.sky = a["sky"].get<bool>();
        if (a.contains("weather") && a["weather"].is_boolean()) art.weather = a["weather"].get<bool>();
        if (a.contains("cloud_coverage_bias") && a["cloud_coverage_bias"].is_number())
            art.cloud_coverage_bias = std::clamp(a["cloud_coverage_bias"].get<float>(), -0.3f, 0.3f);
        if (a.contains("cloud_altitude_km") && a["cloud_altitude_km"].is_number())
            art.cloud_altitude_km = std::clamp(a["cloud_altitude_km"].get<float>(), 0.6f, 4.0f);
        if (a.contains("ocean") && a["ocean"].is_boolean()) art.ocean = a["ocean"].get<bool>();
        if (a.contains("wave_scale") && a["wave_scale"].is_number()) art.wave_scale = a["wave_scale"].get<float>();
        if (a.contains("aerial") && a["aerial"].is_boolean()) art.aerial = a["aerial"].get<bool>();
        if (a.contains("aerial_distance_m") && a["aerial_distance_m"].is_number()) art.aerial_distance_m = a["aerial_distance_m"].get<float>();
        if (a.contains("stars") && a["stars"].is_boolean()) art.stars = a["stars"].get<bool>();
        if (a.contains("aurora") && a["aurora"].is_boolean()) art.aurora = a["aurora"].get<bool>();
        if (a.contains("moon") && a["moon"].is_boolean()) art.moon = a["moon"].get<bool>();
    }

    if (j.contains("lighting_policy") && j["lighting_policy"].is_object()) {
        const auto& lp = j["lighting_policy"];
        lighting_policy.enabled = lp.value("enabled", false);
        lighting_policy.integrated_lamps = lp.value("integrated_lamps", true);
        lighting_policy.lamp_intensity = lp.value("lamp_intensity", 10.0f);
        lighting_policy.range_m = lp.value("range_m", 22.0f);
        lighting_policy.inner_degrees = lp.value("inner_degrees", 25.0f);
        lighting_policy.outer_degrees = lp.value("outer_degrees", 60.0f);
        lighting_policy.source_radius_m = lp.value("source_radius_m", 0.15f);
        lighting_policy.source_response = lp.value("source_response", 0.18f);
        lighting_policy.volume_response = lp.value("volume_response", 1.0f);
        lighting_policy.night_lamp_only = lighting_policy.enabled && lp.value("night_lamp_only", false);
    }

    if (j.contains("weather_keys") && j["weather_keys"].is_array()) {
        weather_keys.clear();
        for (const auto& kj : j["weather_keys"]) {
            if (!kj.is_object() || !kj.contains("state") || !kj["state"].is_object()) continue;
            WeatherKey key;
            key.time_seconds = kj.value("time_seconds", 0.0);
            const auto& st = kj["state"];
            if (st.contains("wind_m_s") && st["wind_m_s"].is_array() && st["wind_m_s"].size() >= 3) {
                key.state.wind_m_s = glm::vec3(st["wind_m_s"][0].get<float>(), st["wind_m_s"][1].get<float>(), st["wind_m_s"][2].get<float>());
            }
            key.state.rain_mm_h = st.value("rain_mm_h", 0.0f);
            key.state.wetness = st.value("wetness", 0.0f);
            key.state.fog_extinction_per_m = st.value("fog_extinction_per_m", 0.0f);
            key.state.cloud_cover = st.value("cloud_cover", 0.0f);
            key.state.gust_amplitude_m_s = st.value("gust_amplitude_m_s", 0.0f);
            weather_keys.push_back(key);
        }
        std::sort(weather_keys.begin(), weather_keys.end(), [](const WeatherKey& a, const WeatherKey& b) {
            return a.time_seconds < b.time_seconds;
        });
    }
}

nlohmann::json EnvironmentState::to_json() const {
    nlohmann::json wk_arr = nlohmann::json::array();
    for (const auto& k : weather_keys) {
        wk_arr.push_back({
            {"time_seconds", k.time_seconds},
            {"state", {
                {"wind_m_s", {k.state.wind_m_s.x, k.state.wind_m_s.y, k.state.wind_m_s.z}},
                {"rain_mm_h", k.state.rain_mm_h},
                {"wetness", k.state.wetness},
                {"fog_extinction_per_m", k.state.fog_extinction_per_m},
                {"cloud_cover", k.state.cloud_cover},
                {"gust_amplitude_m_s", k.state.gust_amplitude_m_s},
            }},
        });
    }
    nlohmann::json j{
        {"hdr_preview", hdr_preview},
        {"hour", solar_hour},
        {"day_length", day_length_seconds},
        {"azimuth", azimuth_radians},
        {"sunlight", sunlight_scale},
        {"water_color", {water_body_color.r, water_body_color.g, water_body_color.b}},
        {"cloud", cloud_cover},
        {"fog", fog_extinction},
        {"rain", rain_mm_h},
        {"wind", {wind_xz.x, wind_xz.y}},
        {"snow", snow_density},
        {"wetness", wetness},
        {"gust", gust_amplitude},
        {"gust_period", gust_period_seconds},
        {"atmosphere", atmosphere_enabled},
        {"rain_enabled", rain_enabled},
        {"water_y", water_y},
        {"contact_splash", contact_splash},
        {"wind_enabled", wind_enabled},
        {"water", water_enabled},
        {"reflection", reflection_enabled},
        {"rain_quality", rain_quality},
        {"clouds", clouds_enabled},
        {"overlay", device_overlay},
        {"render_mode", render_mode == 1 ? "stylized_2d_graphic" : (render_mode == 2 ? "anime_genshin" : "fantasy_aaa")},
        {"soft_kuwahara", soft_kuwahara},
        {"art", {
            {"sky", art.sky}, {"weather", art.weather}, {"ocean", art.ocean},
            {"cloud_coverage_bias", art.cloud_coverage_bias}, {"cloud_altitude_km", art.cloud_altitude_km},
            {"wave_scale", art.wave_scale}, {"aerial", art.aerial}, {"aerial_distance_m", art.aerial_distance_m},
            {"stars", art.stars}, {"aurora", art.aurora}, {"moon", art.moon},
        }},
        {"lighting_policy", {
            {"enabled", lighting_policy.enabled},
            {"integrated_lamps", lighting_policy.integrated_lamps},
            {"lamp_intensity", lighting_policy.lamp_intensity},
            {"range_m", lighting_policy.range_m},
            {"inner_degrees", lighting_policy.inner_degrees},
            {"outer_degrees", lighting_policy.outer_degrees},
            {"source_radius_m", lighting_policy.source_radius_m},
            {"source_response", lighting_policy.source_response},
            {"volume_response", lighting_policy.volume_response},
            {"night_lamp_only", lighting_policy.night_lamp_only},
        }},
        {"weather_keys", std::move(wk_arr)},
    };
    if (imported_water_normal && !imported_water_normal->path.empty() &&
        imported_water_normal->inverse_period.x > 1.0e-6f &&
        imported_water_normal->inverse_period.y > 1.0e-6f) {
        const auto& wn = *imported_water_normal;
        j["imported_water_normal"] = {
            {"file", wn.path},
            {"surfaces", nlohmann::json::array({{
                {"world_matrix", {
                    wn.tangent_u.x, 0.0f, wn.tangent_v.x, wn.origin.x,
                    0.0f, 1.0f, 0.0f, 0.0f,
                    wn.tangent_u.y, 0.0f, wn.tangent_v.y, wn.origin.y,
                    0.0f, 0.0f, 0.0f, 1.0f
                }},
                {"scale_xy", {1.0f / wn.inverse_period.x, 1.0f / wn.inverse_period.y}},
                {"tile_size", 1.0f},
                {"bump_scale", wn.bump_scale},
            }})},
        };
    }
    return j;
}

std::optional<glm::vec3> compute_moon_vector(const glm::vec3& sun, float hour, float peak_deg) {
    const float sign = std::cos((hour - 6.0f) * kPi / 12.0f) < 0.0f ? -1.0f : 1.0f;
    const float l = std::hypot(sun.x, sun.z);
    const float ex = l > 1e-4f ? sun.x * sign / l : 1.0f;
    const float ez = l > 1e-4f ? sun.z * sign / l : 0.0f;
    const float t = std::fmod(hour - 19.0f + 24.0f, 24.0f) / 10.0f;
    if (t > 1.0f) return std::nullopt;
    const float arc = std::sin(kPi * t);
    const float along = std::cos(kPi * t);
    const float peak = peak_deg * kDegToRad;
    const glm::vec3 v(ex * along - ez * arc * std::cos(peak), arc * std::sin(peak), ez * along + ex * arc * std::cos(peak));
    const float n = glm::length(v);
    return n > 1e-6f ? std::optional<glm::vec3>(v / n) : std::nullopt;
}

WeatherPoint sample_weather(const std::vector<WeatherKey>& keys, const WeatherPoint& constant, double time_seconds) {
    if (keys.empty()) return constant;
    if (time_seconds <= keys.front().time_seconds) return keys.front().state;
    if (time_seconds >= keys.back().time_seconds) return keys.back().state;
    size_t hi = 1;
    while (hi < keys.size() && keys[hi].time_seconds <= time_seconds) ++hi;
    if (hi >= keys.size()) return keys.back().state;
    const auto& lo = keys[hi - 1];
    const auto& up = keys[hi];
    const double span = std::max(1e-9, up.time_seconds - lo.time_seconds);
    const float f = static_cast<float>((time_seconds - lo.time_seconds) / span);
    WeatherPoint out;
    out.wind_m_s = glm::mix(lo.state.wind_m_s, up.state.wind_m_s, f);
    out.rain_mm_h = lo.state.rain_mm_h + (up.state.rain_mm_h - lo.state.rain_mm_h) * f;
    out.wetness = lo.state.wetness + (up.state.wetness - lo.state.wetness) * f;
    out.fog_extinction_per_m = lo.state.fog_extinction_per_m + (up.state.fog_extinction_per_m - lo.state.fog_extinction_per_m) * f;
    out.cloud_cover = lo.state.cloud_cover + (up.state.cloud_cover - lo.state.cloud_cover) * f;
    out.gust_amplitude_m_s = lo.state.gust_amplitude_m_s + (up.state.gust_amplitude_m_s - lo.state.gust_amplitude_m_s) * f;
    return out;
}

SampledLook sample_workspace_look(const EnvironmentState& env, float cloud_cover, double time_seconds) {
    SampledLook out;
    const double cycle = env.day_length_seconds > 0.0f
                             ? std::fmod(time_seconds, static_cast<double>(env.day_length_seconds)) * 24.0 / env.day_length_seconds
                             : 0.0;
    float hour = static_cast<float>(std::fmod(static_cast<double>(env.solar_hour) + cycle, 24.0));
    if (hour < 0.0f) hour += 24.0f;
    out.hour = hour;

    const float angle = (hour - 6.0f) * kPi / 12.0f;
    const float az = env.azimuth_radians;
    const glm::vec3 solar(std::cos(angle) * std::cos(az), std::sin(angle), std::cos(angle) * std::sin(az));
    out.sun = glm::normalize(solar);
    const float visual_bias = env.art.sky ? env.art.cloud_coverage_bias : 0.0f;
    const float cloud = std::clamp(cloud_cover + visual_bias, 0.0f, 1.0f);
    out.cloud = cloud;
    const float e = out.sun.y;

    out.sun_key = e > -0.04f;
    const float sun_strength = smoothstep_f(-0.04f, 0.10f, e);
    const float moon_strength = smoothstep_f(-0.04f, -0.16f, e);
    const glm::vec3 base_key = out.sun_key
                                   ? (pick_palette(kSun, e) * (3.0f * (1.0f - 0.84f * cloud) * sun_strength))
                                   : (glm::vec3(0.15f, 0.20f, 0.34f) * (moon_strength * (1.0f - 0.6f * cloud)));
    out.key_radiance = base_key * env.sunlight_scale;

    out.daylight = smoothstep_f(-0.10f, 0.18f, e);
    const glm::vec3 overcast = glm::mix(glm::vec3(0.02f, 0.027f, 0.045f), glm::vec3(0.40f, 0.50f, 0.62f), out.daylight);
    const float overcast_amount = smoothstep_f(0.65f, 0.98f, cloud);
    out.sky_upper = glm::mix(pick_palette(kZenith, e), overcast, overcast_amount * 0.8f);
    out.sky_lower = glm::mix(pick_palette(kHorizon, e), overcast, overcast_amount * 0.65f);
    out.ambient = pick_palette(kAmbient, e) * (1.0f - 0.25f * cloud);

    const auto moon_opt = compute_moon_vector(out.sun, hour);
    out.has_moon = moon_opt.has_value();
    if (moon_opt.has_value()) out.moon = *moon_opt;
    out.key_direction = out.sun_key ? out.sun : (moon_opt.value_or(-out.sun));

    out.golden = smoothstep_f(-0.04f, 0.04f, e) * (1.0f - smoothstep_f(0.10f, 0.32f, e));
    out.twilight = smoothstep_f(-0.20f, -0.06f, e) * (1.0f - smoothstep_f(-0.01f, 0.05f, e));
    out.night = 1.0f - smoothstep_f(-0.20f, -0.04f, e);
    out.water_emit_scale = 1.0f - 0.92f * out.night;

    const float lift = 0.10f * std::max(0.0f, out.key_direction.y / std::max(1e-6f, glm::length(out.key_direction)));
    out.water_body = env.water_body_color * (out.ambient + out.key_radiance * lift);
    out.water_albedo = env.water_body_color * (0.12f + 0.30f * (1.0f - out.night));
    if (env.lighting_policy.night_lamp_only) {
        out.key_radiance = out.ambient = out.water_body = glm::vec3(0.0f);
        out.water_emit_scale = 0.0f;
    }
    return out;
}

float sample_visible_cloud_coverage(const EnvironmentState& env, const SampledLook& look) {
    if (!env.show_sky_art() || !env.clouds_enabled || env.lighting_policy.night_lamp_only) return 0.0f;
    return look.cloud * (1.0f - glm::smoothstep(0.1f, 0.8f, look.night));
}

glm::dvec2 sample_environment_wind(const EnvironmentState& env, double time_seconds, bool for_jets) {
    constexpr double tau = 6.2831853071795864769;
    const auto wind = glm::dvec2(env.wind_xz);
    const double length = glm::length(wind);
    const double period = env.gust_period_seconds != 0.0f ? env.gust_period_seconds : 8.0;
    const double gust = std::max(0.0f, env.gust_amplitude) * std::sin(time_seconds * tau / std::max(0.1, period));
    if (length > 0.01 || std::abs(gust) > 0.01) {
        if (for_jets && !env.wind_enabled) return glm::dvec2(0.0);
        return wind + gust * (length > 0.0 ? wind / length : glm::dvec2(1.0, 0.0));
    }
    const double speed = 2.0 + 1.1 * (0.65 * std::sin(time_seconds * tau / 6.3) +
                                      0.35 * std::sin(time_seconds * tau / 2.7 + 1.1));
    const double heading = 0.6 + 0.25 * std::sin(time_seconds * tau / 47.0);
    return {std::cos(heading) * speed, std::sin(heading) * speed};
}

} // namespace e3d::dx12
