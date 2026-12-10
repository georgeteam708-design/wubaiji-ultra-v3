#pragma once

#include "core/math_types.hpp"
#include <nlohmann/json.hpp>

#include <memory>
#include <optional>
#include <vector>

namespace e3d::dx12 {

struct WeatherPoint {
    glm::vec3 wind_m_s{0.0f};
    float rain_mm_h = 0.0f;
    float wetness = 0.0f;
    float fog_extinction_per_m = 0.0f;
    float cloud_cover = 0.0f;
    float gust_amplitude_m_s = 0.0f;
};

struct WeatherKey {
    double time_seconds = 0.0;
    WeatherPoint state;
};

struct LightingPolicy {
    bool enabled = false;
    bool integrated_lamps = true;
    float lamp_intensity = 10.0f;
    float range_m = 22.0f;
    float inner_degrees = 25.0f;
    float outer_degrees = 60.0f;
    float source_radius_m = 0.15f;
    float source_response = 0.18f;
    float volume_response = 1.0f;
    bool night_lamp_only = false;

    float lamp_power() const {
        return (!enabled || integrated_lamps) ? (800.0f * lamp_intensity / 10.0f) : 0.0f;
    }
};

struct EnvironmentArt {
    bool sky = true;
    bool weather = true;
    bool ocean = true;
    float cloud_coverage_bias = 0.0f;
    float cloud_altitude_km = 1.4f;
    float wave_scale = 1.0f;
    bool aerial = false;
    float aerial_distance_m = 4200.0f;
    bool stars = true;
    bool aurora = false;
    bool moon = true;
};

struct ImportedWaterNormal {
    std::string path;
    glm::vec2 origin{0.0f};
    glm::vec2 tangent_u{1.0f, 0.0f};
    glm::vec2 tangent_v{0.0f, 1.0f};
    glm::vec2 inverse_period{0.0f};
    float bump_scale = 0.0f;
};

struct EnvironmentState {
    bool hdr_preview = true;
    float solar_hour = 10.5f;
    float day_length_seconds = 0.0f;
    float azimuth_radians = 0.4f;
    float sunlight_scale = 1.0f;
    glm::vec3 water_body_color{0.025f, 0.24f, 0.30f};
    float cloud_cover = 0.0f;
    float fog_extinction = 0.0f;
    float rain_mm_h = 0.0f;
    glm::vec2 wind_xz{0.0f};
    float snow_density = 0.0f;
    float wetness = 0.0f;
    float gust_amplitude = 0.0f;
    float gust_period_seconds = 8.0f;
    bool atmosphere_enabled = true;
    bool rain_enabled = true;
    float water_y = -0.02f;
    bool contact_splash = true;
    bool wind_enabled = false;
    bool water_enabled = true;
    bool reflection_enabled = true;
    int rain_quality = 1;
    bool clouds_enabled = true;
    bool device_overlay = true;
    int render_mode = 0; // 0=fantasy_aaa, 1=stylized_2d_graphic, 2=anime_genshin
    bool soft_kuwahara = false;
    int prev_render_mode = 0;
    double render_mode_wipe_start_s = -10.0;
    float render_mode_wipe_override = -1.0f;
    EnvironmentArt art;
    LightingPolicy lighting_policy;
    std::vector<WeatherKey> weather_keys;
    std::shared_ptr<const ImportedWaterNormal> imported_water_normal;

    void apply_json(const nlohmann::json& j);
    nlohmann::json to_json() const;
    bool show_sky_art() const { return atmosphere_enabled && art.sky; }
    bool show_weather_particles() const { return atmosphere_enabled && art.weather; }
};

struct SampledLook {
    float hour = 10.5f;
    glm::vec3 sun{0.0f, 1.0f, 0.0f};
    bool has_moon = false;
    glm::vec3 moon{0.0f, 1.0f, 0.0f};
    bool sun_key = true;
    glm::vec3 key_direction{0.0f, 1.0f, 0.0f};
    glm::vec3 key_radiance{3.0f, 2.88f, 2.58f};
    glm::vec3 sky_upper{0.040f, 0.185f, 0.70f};
    glm::vec3 sky_lower{0.46f, 0.72f, 0.96f};
    glm::vec3 ambient{0.27f, 0.33f, 0.42f};
    glm::vec3 water_body{0.02f, 0.15f, 0.19f};
    glm::vec3 water_albedo{0.01f, 0.10f, 0.12f};
    float cloud = 0.0f;
    float golden = 0.0f;
    float twilight = 0.0f;
    float night = 0.0f;
    float daylight = 1.0f;
    float water_emit_scale = 1.0f;
};

/* Line-by-line twins of assets/fountain_lite/look.js. */
std::optional<glm::vec3> compute_moon_vector(const glm::vec3& sun, float hour, float peak_deg = 28.0f);
WeatherPoint sample_weather(const std::vector<WeatherKey>& keys, const WeatherPoint& constant, double time_seconds);
SampledLook sample_workspace_look(const EnvironmentState& env, float cloud_cover, double time_seconds);
glm::dvec2 sample_environment_wind(const EnvironmentState& env, double time_seconds, bool for_jets = false);
float sample_visible_cloud_coverage(const EnvironmentState& env, const SampledLook& look);

} // namespace e3d::dx12
