#pragma once

#include "core/math_types.hpp"
#include <nlohmann/json.hpp>

#include <array>
#include <cstdint>
#include <memory>
#include <string>
#include <unordered_map>
#include <vector>

namespace e3d::dx12 {

struct ChannelSlot {
    int slot = -1;
    int fine_slot = -1;
    std::string kind;
};

struct GateRange {
    int dmx_min = 0;
    int dmx_max = 255;
};

struct FluidControlSpec {
    std::string kind; /* valve, pump_enabled, gas, ignition */
    std::string channel;
    std::vector<GateRange> on_ranges;
    std::vector<GateRange> off_ranges;
    int pump_threshold = -1;
};

struct EffectEmitterSpec {
    bool valid = false;
    glm::vec3 position{0.0f};
    glm::vec3 direction{0.0f, 1.0f, 0.0f};
    glm::vec3 spread_axis{1.0f, 0.0f, 0.0f};
    float velocity = 2.0f;
    float random_velocity = 0.25f;
    float spray_x = 15.0f;
    float spray_z = 15.0f;
    float air_res = 0.45f;
    float drift = 40.0f;
    float radius = 0.25f;
    float radius_add = 0.6f;
    float lifetime = 6.0f;
    float fade_in = 15.0f;
    float fade_out = 40.0f;
    float alpha = 40.0f;
    float intensity = 1.0f;
};

struct AuthoredAirShooterProfile {
    int schema = 1;
    float shot = 0.12f;
    float refill = 0.30f;
    bool water_enabled = true;
    float water_velocity_factor = 1.0f;
    int pressure_sample_rate = 0;
    std::vector<float> pressure_lut;
    int air_sample_rate = 0;
    std::vector<float> air_lut;
    bool fx_enabled = true;
    float fx_velocity_m_s = 12.0f;
    float fx_radius_m = 0.04f;
    float fx_radius_add = 200.0f;
    float fx_alpha = 2.0f;
    float fx_fade_in = 8.0f;
    float fx_fade_out = 55.0f;
    float fx_air_drift = 25.0f;
    glm::vec3 fx_pos_variance{0.02f, 0.02f, 0.02f};
    glm::mat4 fx_rel_matrix{1.0f};

    static float sample_lut(const std::vector<float>& lut, int sample_rate, float phase) {
        if (lut.empty() || sample_rate <= 0) return 0.0f;
        const float p = std::clamp(phase, 0.0f, 1.0f);
        const float at = p * static_cast<float>(sample_rate);
        const int max_i = std::min(sample_rate, static_cast<int>(lut.size()) - 1);
        const int lo = std::clamp(static_cast<int>(std::floor(at)), 0, max_i);
        const int hi = std::min(max_i, lo + 1);
        const float t = at - static_cast<float>(lo);
        return std::clamp(lut[static_cast<size_t>(lo)] + (lut[static_cast<size_t>(hi)] - lut[static_cast<size_t>(lo)]) * t, 0.0f, 1.0f);
    }
};

struct WaterSpec {
    bool valid = false;
    std::string role = "jet"; /* jet, airburst, vario, fan, film, curtain, swirl, mist, water_flame, pump */
    float height = 3.0f;
    std::string pump = "pump";
    std::string valve = "valve";
    std::string gate;
    std::vector<GateRange> open_ranges;
    float shot = 0.12f;
    float refill = 0.30f;
    float ramp_up = -1.0f;
    float ramp_down = -1.0f;
    std::string open_channel;
    float open_vel_factor = 1.0f;
    float open_count_factor = 0.0f; /* Zero when the rig has no authored Vario opening. */
    float open_radius_factor = 1.0f;
    float nozzle_radius = -1.0f;
    std::string air_shooter_id;
    std::shared_ptr<AuthoredAirShooterProfile> air_shooter_profile;
    EffectEmitterSpec mist_fx;
};

struct JointSpec {
    std::string kind;    /* motor_x, motor_y, motor_z */
    std::string role;    /* rotate, lift */
    bool depence_axis = false;
    glm::vec3 axis{0.0f, 1.0f, 0.0f};
    float min_val = -90.0f;
    float max_val = 90.0f;
    bool invert = false;
    float speed = 90.0f; /* deg/s or m/s */
};

struct MotorEnableControl {
    std::string channel;
    std::vector<std::string> kinds;
    float threshold = 0.5f;
    bool enabled_above = true;
};

struct MotorHomeControl {
    std::string channel;
    std::vector<std::string> kinds;
    float value = 0.0f;
    float tolerance = 0.02f;
    float angle = 0.0f;
};

struct TurnRange {
    bool valid = false;
    float lo = 0.0f;
    float hi = 0.0f;
};

struct MotorTurnControl {
    std::string kind;
    std::string channel;
    TurnRange cw;
    TurnRange ccw;
    std::array<float, 2> cw_speed{1.0f, 0.0f};
    std::array<float, 2> ccw_speed{0.0f, 1.0f};
    std::vector<TurnRange> stop_ranges;
};

struct TurnState {
    int dir = 0;     /* -1=CCW, 0=stop, +1=CW */
    float speed = 0.0f;
    bool enabled = true;
};

struct FixtureRuntime {
    std::string id;
    std::string name;
    std::string label;
    int universe = 0;
    int base_offset = -1; /* universe offset in domain payload (-1 if absent) */
    std::string water_input_id;
    int water_input_index = -1;
    std::vector<std::string> water_input_ids; /* Multi-hop hydraulic inputs (manifolds / valves / pumps) */
    std::vector<int> water_input_indices;
    float pipe_loss = 0.0f;                   /* [0..0.9] frictional head loss along incoming pipe */
    float check_valve_decay = 0.0f;           /* Check-valve pressure bleed rate (0 = instant) */
    float hydraulic_pressure = 0.0f;          /* Solved multi-hop pressure [0..1] */
    float check_valve_pressure = 0.0f;        /* Lagged check-valve state [0..1] */
    std::string family = "generic";
    std::string light_mode = "scene"; /* "scene" or "emissive_only" */

    /* Live ALC 2.0 runtime tracking (lamp follows linked jet water apex) & Move-in-Dry */
    bool alc_enabled = false;
    std::string alc_target_id;
    int alc_target_index = -1;
    float alc_gain = 1.0f;
    float alc_smooth_pitch_rad = 0.0f;
    bool move_in_dry = false;

    /* Non-invasive Boat Oarsmen spatial choreography override (never mutates anchor / rotation_deg / DMX) */
    bool has_spatial_override = false;
    glm::vec3 spatial_anchor{0.0f};
    float spatial_yaw_rad = 0.0f;

    glm::vec3 anchor{0.0f};
    glm::vec3 rotation_deg{0.0f};
    glm::mat4 mount{1.0f};
    glm::vec3 outlet_dir{0.0f, 1.0f, 0.0f};

    inline glm::vec3 effective_anchor() const {
        return has_spatial_override ? spatial_anchor : anchor;
    }
    inline glm::vec3 effective_rotation_deg() const {
        if (!has_spatial_override) return rotation_deg;
        return glm::vec3(rotation_deg.x, rotation_deg.y + spatial_yaw_rad * kRadToDeg, rotation_deg.z);
    }
    inline glm::mat4 effective_mount() const {
        if (!has_spatial_override) return mount;
        return glm::rotate(glm::mat4(1.0f), spatial_yaw_rad, glm::vec3(0.0f, 1.0f, 0.0f)) * mount;
    }

    std::vector<ChannelSlot> channels;
    std::vector<std::vector<ChannelSlot>> group_slots;
    std::vector<bool> group_has_rgb;
    std::vector<bool> group_has_dimmer;

    bool has_light = false;
    WaterSpec water_spec;
    EffectEmitterSpec flame_spec;
    std::string flame_channel;
    std::vector<FluidControlSpec> fluid_controls;
    bool has_gas_ignition_controls = false;
    std::vector<JointSpec> joints;
    std::vector<MotorEnableControl> motor_controls;
    std::vector<MotorHomeControl> home_controls;
    std::vector<MotorTurnControl> turn_controls;

    /* Decoded live state (mirrors decode.js) */
    glm::vec3 rgb{0.0f};
    float light = 0.0f;
    float luma = 0.0f;
    float water = 0.0f;
    double authored_air_pressure = -1.0; /* exact DMX pressure for the gas discharge clock */
    float pump_power = 0.0f;
    float local_valve_demand = 1.0f;
    float flame = 0.0f;
    float open = 0.0f;
    float lift = 0.0f;
    glm::vec3 dir{0.0f, 1.0f, 0.0f};
    std::vector<glm::vec4> groups; /* RGBA per multi-head group */
    std::unordered_map<std::string, float> target_angles_rad;
    std::unordered_map<std::string, float> current_angles_rad;
    std::unordered_map<std::string, TurnState> turn_state;
    std::unordered_map<std::string, bool> motor_enabled;
    uint32_t color_revision = 0;
    bool pose_dirty = true;

    /* Attached authored model instance index (-1 if none) */
    int model_instance_index = -1;
    int jet_index = -1;
    std::vector<int> tint_lamp_indices;

    /* DMX dirty-frame skip cache (matches decode_cache.js) */
    std::vector<uint16_t> unique_slots;
    std::vector<uint16_t> cached_slot_bytes;
    int cached_base_offset = -2;
    bool decode_cache_ready = false;
    bool has_active_motor_transition = false;
};

struct RigState {
    std::vector<int> universes;
    std::vector<int> domain;
    std::vector<FixtureRuntime> fixtures;
    AABB configured_bounds;
    std::unordered_map<std::string, size_t> id_to_index;
    std::unordered_map<std::string, std::shared_ptr<AuthoredAirShooterProfile>> air_shooters;
    std::vector<size_t> changed_fixtures;
    uint64_t color_revision = 0;
    uint64_t pose_revision = 0;
    uint64_t decode_frames = 0;
    uint64_t decoded_fixtures_total = 0;
    uint64_t skipped_fixtures_total = 0;

    struct DmxUniverseCache {
        std::array<uint8_t, 512> previous{};
        bool unchanged = false;
    };
    std::vector<DmxUniverseCache> dmx_universe_cache;

    /* Persistent scratch buffers to eliminate per-frame heap allocations */
    std::unordered_map<std::string, float> levels_scratch;
    std::unordered_map<std::string, int> raw_scratch;
    std::unordered_map<std::string, float> homed_scratch;

    /* Multi-hop hydraulic DAG topological order (O(V+E), <0.05ms per frame) */
    std::vector<size_t> hydraulic_topo_order;
    std::vector<uint32_t> hydraulic_out_degree;
    bool has_multi_hop_hydraulics = false;

    void clear();
    bool load_from_json(const nlohmann::json& rig_json, const std::vector<int>& domain_universes);
    bool upsert_fixture(const nlohmann::json& fj, size_t& out_index);
    void rebuild_hydraulic_graph();
    void set_domain(const std::vector<int>& domain_universes);
    void move_fixtures(const nlohmann::json& rows_json);
    void decode_targets(const uint8_t* payload, size_t payload_len);
    bool advance_motion(float dt_seconds, bool snap_motors = false);
    void decode_frame(const uint8_t* payload, size_t payload_len, float dt_seconds, bool snap_motors = false);
    AABB compute_bounds() const;
};

/* Exact parity with assets/fountain_lite/models.js motorStep(). */
float motor_step(
    float current_rad,
    float target_rad,
    float dt_seconds,
    float speed_deg_per_sec,
    const TurnState* turn,
    bool snap);

} // namespace e3d::dx12
