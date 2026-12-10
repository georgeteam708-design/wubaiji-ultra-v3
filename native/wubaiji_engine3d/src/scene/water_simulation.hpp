#pragma once

#include "core/math_types.hpp"
#include "dmx/nozzle_screensaver.hpp"
#include "dmx/rig_decoder.hpp"
#include "scene/environment_look.hpp"
#include "scene/fixture_spot_pool.hpp"
#include "scene/model_loader.hpp"
#include "scene/scene_assets.hpp"
#include "scene/water_contact.hpp"
#include "scene/water_particle_field.hpp"

#include <array>
#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <limits>
#include <memory>
#include <mutex>
#include <thread>
#include <utility>
#include <vector>

namespace e3d::dx12 {

/* GPU-aligned structures uploaded directly into Intel UMA L0 zero-copy dynamic buffers! */
struct alignas(16) GpuLampSource {
    glm::vec4 pos_radius{0.0f, 0.0f, 0.0f, 0.15f};     /* xyz = world pos, w = radius */
    glm::vec4 dir_flags{0.0f, 1.0f, 0.0f, 1.0f};       /* xyz = direction, w = 0:point, 1:spot, 2:directional */
    glm::vec4 color_intensity{0.0f, 0.0f, 0.0f, 0.0f}; /* rgb = linear color, w = power */
    glm::vec4 cone_range{-2.0f, -2.0f, 0.0f, 0.0f};    /* x=cosOuter, y=cosInner (<-1.5=policy), z=range (>0=finite), w=0 */
};

/* GPU stretched-billboard water droplet / stream segment instance */
struct alignas(16) GpuWaterBillboard {
    glm::vec4 head_size{0.0f};      /* xyz = head world pos, w = width (m) */
    glm::vec4 tail_alpha{0.0f};     /* xyz = tail world pos, w = alpha */
    glm::vec4 color_style{0.0f};    /* rgb = lit linear color, w = style flags (0=streak, 1=round, 2=film, 3=core) */
    glm::vec4 velocity_and_crown{0.0f, 0.0f, 0.0f, 1.0f}; /* xyz = velocity, w = compact droplet crown width */
};

/* Three WaterContact quads, with per-corner lamp color and opacity. */
struct alignas(16) GpuWaterContactVertex {
    glm::vec4 position_alpha{0.0f};
    glm::vec4 color{0.0f};
};

struct alignas(16) GpuWaterContact {
    std::array<GpuWaterContactVertex, 12> vertices;
};

/* GPU soft particle instance (0=mist, 1=flame, 4=air_shooter_vapour) */
struct alignas(16) GpuFxParticle {
    glm::vec4 pos_size{0.0f};       /* xyz = world pos, w = size (m) */
    glm::vec4 vel_alpha{0.0f};      /* xyz = velocity, or x = vapor seed, w = alpha */
    glm::vec4 color_kind{0.0f};     /* rgb = linear color, w = kind (0..4) */
};

struct AuthoredBurstSegment {
    double begin = -1e18;
    double phase = 0.0;
    double flow = 0.0;
    bool high = false;
};

struct AirburstWindow {
    double begin = -1e18;
    double end = -1e18;
    float flow = 0.0f;
};

struct AirburstState {
    float phase = 0.0f; /* 0=idle, 1=shot, 2=refill */
    float timer = 0.0f;
    float prev_demand = 0.0f;
    float shot_duration = 0.12f;
    float refill_duration = 0.30f;
    float flow = 0.0f;
    float air_level = 0.0f;
    float cap_open = 0.0f; /* 0=seated on nozzle, 1=flipped 180 deg aside during screensaver */
    AirburstWindow window;
    AirburstWindow previous_window;
    double ready_at = -1e18;

    /* Authored DEPENCE LUT air_shooter state (water_burst.js + air_shooter_fx.js) */
    std::shared_ptr<AuthoredAirShooterProfile> authored_profile;
    AuthoredBurstSegment current;
    AuthoredBurstSegment previous;
    std::vector<AuthoredBurstSegment> replayed_segments;
    double authored_last_t = -1e18;
};

struct WaterControlSample {
    double seconds;
    double value;
};

struct AirShooterGasEmitter {
    uint32_t ordinal = 0;
    int64_t next_tick = 0;
    double discharge_from = -1e18;
    double last_air = -1e18;
    double pressure = 1.0;
};

struct AirShooterGasPuff {
    double born;
    glm::vec3 origin, velocity, diffusion;
    float birth_clock, drift, radius, growth, fade_in, fade_out, opacity;
};

struct JetRuntime {
    size_t fixture_index = 0;
    std::string role = "jet";
    float height = 3.0f;
    float spread = 0.03f;
    float width = 0.10f;
    float contact_height = 3.0f;
    float contact_width = 0.10f;
    bool is_slot = false;
    bool is_waterscreen = false;
    bool is_vario = false;
    bool is_airburst = false;
    bool is_numeric = false;
    bool is_phoenix = false;
    float ramp_up = -1.0f;
    float ramp_down = -1.0f;
    float open_vel_factor = 1.0f;
    float open_spread_max = 0.35f;

    float level = 0.0f;
    float open = 0.0f;
    double water_control_value = std::numeric_limits<double>::quiet_NaN();
    std::vector<WaterControlSample> water_controls;
    size_t next_water_control = 0;
    double last_birth_seconds = -1e18;
    glm::vec3 origin{0.0f};
    glm::vec3 dir{0.0f, 1.0f, 0.0f};
    glm::vec3 slot_axis{0.0f};
    std::vector<WorldOutlet> multi_outlets; /* Phoenix multi-hole bores */
    std::vector<uint32_t> lamp_links;
    AirburstState burst;
    AirShooterGasEmitter air_fx;

    /* Visibility & sub-pixel-only LOD state (zero perceptible quality loss!) */
    bool frustum_visible = true;
    uint32_t lod_stride = 1;

    /* Per-jet ring history sampled at 30 Hz */
    std::vector<glm::vec4> vel_speed_hist;     /* xyz = dir, w = speed */
    std::vector<glm::vec4> origin_spread_hist; /* xyz = origin, w = signed spread */
    std::vector<glm::vec3> slot_hist;
    uint32_t particle_count = 0;
    WaterParticleKind particle_kind = WaterParticleKind::plain;
};

struct FxPuffEmitter {
    size_t fixture_index = 0;
    EffectEmitterSpec spec;
    static constexpr uint32_t kPuffs = 400;
    std::array<float, kPuffs> born{};
    std::array<glm::vec3, kPuffs> origin{};
    std::array<glm::vec3, kPuffs> velocity{};
    std::array<float, kPuffs> grow{};
    uint32_t next_slot = 0;
    double debt = 0.0;
    double last_update = std::numeric_limits<double>::quiet_NaN();
    double active_until = -std::numeric_limits<double>::infinity();
};

class FountainSimulation {
public:
    static constexpr float kGravity = 9.81f;
    static constexpr float kHistoryRate = 30.0f;

    FountainSimulation();
    ~FountainSimulation();
    FountainSimulation(const FountainSimulation&) = delete;
    FountainSimulation& operator=(const FountainSimulation&) = delete;

    void clear();
    void configure(const RigState& rig, const DeviceModelLibrary& models, float density = 1.0f,
                   float water_floor_y = -0.02f, bool gpu_particles = false);
    void observe_timed_controls(const RigState& rig, double seconds);
    void discard_timed_controls();
    void reset_timed_playback();

    void step(
        double now_seconds,
        float dt_seconds,
        const RigState& rig,
        const DeviceModelLibrary& models,
        const SceneAssetManager& scene_assets,
        const NozzleScreensaver& screensaver,
        const EnvironmentState& env,
        const SampledLook& look,
        const CameraState& camera,
        bool allow_screensaver = true,
        const Frustum* frustum = nullptr,
        float viewport_h = 1080.0f,
        double authored_seconds = std::numeric_limits<double>::quiet_NaN());

    const std::vector<GpuWaterBillboard>& water_billboards() const { return water_billboards_; }
    const WaterParticleFrame& water_particles() const { return water_particles_; }
    void prepare_water_contact_geometry(const SampledLook& look, std::vector<GpuWaterContact>& output) const;
    const std::vector<GpuFxParticle>& fx_particles() const { return fx_particles_; }
    uint32_t alpha_fx_count() const { return alpha_fx_count_; }
    uint32_t gas_fx_offset() const { return alpha_fx_count_; }
    uint32_t gas_fx_count() const { return gas_fx_count_; }
    uint32_t additive_fx_count() const { return additive_fx_count_; }
    const std::vector<GpuLampSource>& lamps() const { return lamps_; }
    const std::vector<FixtureLightPoolSource>& fixture_light_sources() const { return fixture_light_sources_; }
    const std::vector<FixtureLightPoolWaterRow>& fixture_light_water_rows() const { return fixture_light_water_rows_; }
    uint64_t fixture_light_color_revision() const { return fixture_light_color_revision_; }
    uint64_t fixture_light_layout_revision() const { return fixture_light_layout_revision_; }
    const std::vector<JetRuntime>& jets() const { return jets_; }
    const std::vector<WaterContactLanding>& water_contacts() const { return water_contacts_; }
    bool is_animating() const;

    size_t jet_count() const { return jets_.size(); }
    size_t visible_jet_count() const { return visible_jet_count_; }
    size_t culled_jet_count() const { return culled_jet_count_; }
    /* The released scene keeps jet-to-jet collisions disabled. */
    size_t active_collision_count() const { return 0; }
    size_t mist_emitter_count() const { return mist_emitters_.size(); }
    size_t flame_emitter_count() const { return flame_emitters_.size(); }
    size_t active_water_particles() const { return water_billboards_.size() + static_cast<size_t>(water_particles_.submitted); }
    float effective_water_y() const { return water_floor_y_; }
    float airburst_cap_open_for_fixture(size_t fixture_idx) const noexcept {
        if (fixture_idx < fixture_to_jet_.size()) {
            const int32_t jidx = fixture_to_jet_[fixture_idx];
            if (jidx >= 0 && static_cast<size_t>(jidx) < jets_.size()) {
                return jets_[static_cast<size_t>(jidx)].burst.cap_open;
            }
        }
        return 0.0f;
    }
    bool has_moving_airburst_caps() const noexcept { return any_cap_moving_; }

private:
    struct ParticleSeed {
        uint32_t jet_idx = 0;
        uint16_t local_idx = 0;
        uint16_t outlet_idx = 0;
        float phase = 0.0f;
        float size = 0.1f;
        float seed_x = 0.5f;
        float seed_y = 0.5f;
        float seed_z = 0.5f;
        float style = 0.0f;
    };

    struct WorkerContext {
        std::vector<GpuWaterBillboard> billboards;
    };

    void ensure_workers();
    void stop_workers();
    void step_airburst(JetRuntime& j, double demand, double now_seconds, bool ordered_sample = false);
    void reset_airburst_history();
    void sample_timed_control(JetRuntime& jet, double seconds, bool water_allowed);
    void step_air_shooter_fx(double now_seconds, const glm::vec2& wind, const SampledLook& look);
    void spawn_air_shooter_gas(const JetRuntime& jet, double birth, double air, uint32_t droplet);
    void update_lamps(const RigState& rig, const DeviceModelLibrary& models, const SceneAssetManager& assets,
                      const EnvironmentState& env);
    void prepare_water_particle_frame(double now_seconds, const glm::vec2& wind);
    void refine_ocean_level(const RigState& rig, const DeviceModelLibrary& models, const NozzleScreensaver& screensaver);
    void step_fx_emitters(double now, float dt, const RigState& rig, const glm::vec2& wind, const glm::vec3& color, bool flame);
    void evaluate_seed_range(
        size_t begin_idx,
        size_t end_idx,
        float t_norm,
        const glm::vec2& wind,
        const EnvironmentState& env,
        const SampledLook& look,
        std::vector<GpuWaterBillboard>& out_wb) const;
    glm::vec3 evaluate_water_light(const JetRuntime& j, const glm::vec3& pos, const SampledLook& look) const;
    float next_rand();

    std::vector<JetRuntime> jets_;
    std::vector<int32_t> fixture_to_jet_; /* O(1) fixture index -> jet index mapping [FINAL-BUG-05a] */
    std::vector<ParticleSeed> seeds_;
    std::vector<FxPuffEmitter> mist_emitters_;
    std::vector<FxPuffEmitter> flame_emitters_;
    std::vector<AirShooterGasPuff> gas_puffs_;
    double gas_epoch_ = -1e18;
    double last_gas_update_ = -1e18;
    uint32_t gas_fx_count_ = 0;

    std::vector<GpuWaterBillboard> water_billboards_;
    std::vector<GpuFxParticle> fx_particles_;
    std::vector<GpuLampSource> lamps_;
    std::vector<std::vector<uint32_t>> fixture_lamp_links_;
    std::vector<bool> modeled_lamp_heads_;
    struct FixtureLightDraft {
        FixtureLightPoolSource source;
        int head;
    };
    struct FixtureLightIdentity {
        uint64_t owner;
        uint32_t ordinal;
        bool imported;
        bool operator==(const FixtureLightIdentity&) const = default;
    };
    std::vector<FixtureLightDraft> fixture_light_drafts_;
    std::vector<std::pair<size_t, size_t>> fixture_light_draft_ranges_;
    std::vector<std::vector<size_t>> fixture_light_source_links_;
    std::vector<FixtureLightIdentity> fixture_light_identities_;
    std::vector<FixtureLightPoolSource> fixture_light_sources_;
    std::vector<FixtureLightPoolWaterRow> fixture_light_water_rows_;
    uint64_t fixture_light_color_revision_ = 0;
    uint64_t fixture_light_layout_revision_ = 0;
    glm::vec2 lamp_cone_cosines_{0.0f};
    float lamp_source_radius_ = 0.15f;
    float water_lamp_response_ = 0.18f;
    bool water_lamp_only_ = false;

    /* Persistent low-priority worker pool for 1,500+ nozzle water particle parallelization */
    std::vector<std::thread> workers_;
    std::vector<WorkerContext> worker_ctx_;
    std::mutex pool_mu_;
    std::condition_variable pool_cv_;
    std::condition_variable pool_done_cv_;
    bool pool_stop_ = false;
    uint64_t pool_gen_ = 0;
    uint32_t pool_pending_ = 0;
    float job_t_norm_ = 0.0f;
    glm::vec2 job_wind_{0.0f};
    const EnvironmentState* job_env_ = nullptr;
    const SampledLook* job_look_ = nullptr;

    std::vector<WaterContactLanding> water_contacts_;
    bool gpu_particles_ = false;
    WaterParticleFrame water_particles_;
    WaterParticleWindHistory gpu_wind_history_;
    std::vector<glm::vec2> wind_hist_;
    glm::vec2 wind_integral_{0.0f};
    uint32_t alpha_fx_count_ = 0;
    uint32_t additive_fx_count_ = 0;
    size_t visible_jet_count_ = 0;
    size_t culled_jet_count_ = 0;
    bool any_cap_moving_ = false;

    float period_ = 4.0f;
    uint32_t hist_len_ = 128;
    uint32_t hist_head_ = 0;
    uint32_t hist_rows_ = 0;
    double hist_sampled_seconds_ = 0.0;
    double hist_accum_ = 0.0; /* Fractional step since the latest completed history row. */
    double sim_time_ = 0.0;
    float jet_floor_y_ = -0.02f;
    float water_floor_y_ = -0.02f;
    float automatic_ocean_y_ = -0.02f;
    double refine_ocean_at_ = 0.0;
    std::vector<float> ocean_level_heights_;
    float density_ = 1.0f;
    uint32_t rng_ = 0xA511E9B3u;
};

} // namespace e3d::dx12
