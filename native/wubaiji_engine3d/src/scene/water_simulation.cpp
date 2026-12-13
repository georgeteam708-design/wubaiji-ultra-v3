#include "scene/water_simulation.hpp"
#include "scene/ocean_level.hpp"

#ifndef WIN32_LEAN_AND_MEAN
#  define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#  define NOMINMAX
#endif
#include <windows.h>

#include <algorithm>
#include <cmath>
#include <cstring>
#include <limits>

namespace e3d::dx12 {
namespace {

struct RoleParams {
    float spread;
    float particles_per_sqrt_m;
    float width;
};

RoleParams role_params(const std::string& role) {
    if (role == "airburst") return {0.03f, 220.0f, 0.14f};
    if (role == "fan") return {std::tan(kPi / 8.0f), 210.0f, 0.14f};
    if (role == "waterscreen" || role == "mist_curtain") return {0.42f, 280.0f, 0.42f};
    if (role == "vario") return {0.10f, 180.0f, 0.12f};
    if (role == "mist") return {0.60f, 90.0f, 0.30f};
    if (role == "curtain") return {0.20f, 160.0f, 0.13f};
    if (role == "film") return {0.28f, 200.0f, 0.14f};
    if (role == "water_flame") return {0.04f, 180.0f, 0.12f};
    if (role == "swirl") return {0.25f, 180.0f, 0.13f};
    if (role == "pump") return {0.04f, 160.0f, 0.11f};
    return {0.03f, 220.0f, 0.10f};
}

float fractional_part(double value) {
    return static_cast<float>(value - std::floor(value));
}

float slot_drop_size(uint32_t index, float variance) {
    const float cohort = fractional_part((index + 0.5) * 0.7548776662466927);
    if (cohort < 0.55f) return 0.26f + 0.10f * variance;
    if (cohort < 0.90f) return 0.42f + 0.14f * variance;
    return 0.62f + 0.16f * variance;
}

constexpr float kFanDrag = 0.12f;

float fan_drift(float age) {
    const float x = kFanDrag * age;
    return x < 0.05f ? age * (1.0f - x * 0.5f + x * x / 6.0f - x * x * x / 24.0f)
                     : -std::expm1(-x) / kFanDrag;
}

float fan_gravity_integral(float age, float drift) {
    const float x = kFanDrag * age;
    return x < 0.05f ? age * age * (0.5f - x / 6.0f + x * x / 24.0f - x * x * x / 120.0f)
                     : (age - drift) / kFanDrag;
}

const ModelInstanceRuntime* installed_outlet(const FixtureRuntime& f, const DeviceModelLibrary& models) {
    if (f.model_instance_index < 0 || static_cast<size_t>(f.model_instance_index) >= models.instances().size()) return nullptr;
    const auto& model = models.instances()[static_cast<size_t>(f.model_instance_index)];
    return model.asset && model.asset->outlet.valid ? &model : nullptr;
}

inline float smoothstep_clamped(float a, float b, float x) {
    const float t = std::clamp((x - a) / std::max(1e-6f, b - a), 0.0f, 1.0f);
    return t * t * (3.0f - 2.0f * t);
}

inline double authored_phase_at(const AirburstState& b, const AuthoredBurstSegment& s, double time) {
    const double elapsed = std::max(0.0, time - s.begin);
    if (s.high) return std::min(1.0, s.phase + elapsed / b.shot_duration);
    return b.refill_duration > 0.0f ? std::max(0.0, 1.0 - elapsed / b.refill_duration) : 0.0;
}

const AuthoredBurstSegment& authored_segment_at(const AirburstState& burst, double time) {
    if (time >= burst.current.begin) return burst.current;
    if (time >= burst.previous.begin) return burst.previous;
    for (auto it = burst.replayed_segments.rbegin(); it != burst.replayed_segments.rend(); ++it) {
        if (time >= it->begin) return *it;
    }
    return burst.previous;
}

inline float authored_level_at(const AirburstState& b, double time, bool air) {
    if (!b.authored_profile) return 0.0f;
    const auto& p = *b.authored_profile;
    const auto& s = authored_segment_at(b, time);
    if (time < s.begin || !s.high) return 0.0f;
    const double ph = authored_phase_at(b, s, time);
    if (air) return AuthoredAirShooterProfile::sample_lut(p.air_lut, p.air_sample_rate, static_cast<float>(ph));
    if (ph > 0.99 || !p.water_enabled) return 0.0f;
    const float spd = static_cast<float>(s.flow) * AuthoredAirShooterProfile::sample_lut(p.pressure_lut, p.pressure_sample_rate, static_cast<float>(ph)) * p.water_velocity_factor;
    return spd * spd;
}

bool has_authored_airburst(const AirburstState& burst) {
    const auto& profile = burst.authored_profile;
    return profile && profile->schema == 1 && (!profile->pressure_lut.empty() || !profile->air_lut.empty());
}

bool authored_air_during(const AirburstState& burst, double from, double to) {
    const auto& profile = *burst.authored_profile;
    if (profile.air_sample_rate <= 0 || profile.air_lut.empty()) return false;
    const int last = std::min(profile.air_sample_rate, static_cast<int>(profile.air_lut.size()) - 1);
    if (!burst.replayed_segments.empty() && from < burst.previous.begin) return true;
    for (const auto* segment : {&burst.current, &burst.previous}) {
        const double start = std::max(from, segment->begin);
        const double end = segment == &burst.previous ? std::min(to, burst.current.begin) : to;
        if (!segment->high || start > end) continue;
        const auto lo = static_cast<int>(std::floor(authored_phase_at(burst, *segment, start) * profile.air_sample_rate));
        const auto hi = static_cast<int>(std::ceil(authored_phase_at(burst, *segment, end) * profile.air_sample_rate));
        for (int i = lo; i <= std::min(last, hi); ++i) {
            if (profile.air_lut[static_cast<size_t>(i)] > 0.0f) return true;
        }
    }
    return false;
}

float legacy_burst_level_at(const AirburstState& burst, double time) {
    for (const auto* window : {&burst.window, &burst.previous_window}) {
        if (time >= window->begin && time < window->end) return window->flow;
    }
    return 0.0f;
}

} // namespace

FountainSimulation::FountainSimulation() = default;

FountainSimulation::~FountainSimulation() {
    stop_workers();
}

void FountainSimulation::ensure_workers() {
    if (!workers_.empty()) return;
    const uint32_t hw = std::max(1u, std::thread::hardware_concurrency());
    const uint32_t n = std::clamp(hw / 2u, 2u, 4u);
    worker_ctx_.resize(n);
    pool_stop_ = false;
    for (uint32_t wi = 0; wi < n; ++wi) {
        workers_.emplace_back([this, wi, n]() {
            /* Keep below-normal priority so water workers NEVER preempt Main Audio / DMX / Qt UI threads! */
            SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL);
            uint64_t seen_gen = 0;
            while (true) {
                std::unique_lock<std::mutex> lk(pool_mu_);
                pool_cv_.wait(lk, [&]() { return pool_stop_ || pool_gen_ != seen_gen; });
                if (pool_stop_) break;
                seen_gen = pool_gen_;
                const size_t total = seeds_.size();
                const size_t chunk = (total + n - 1u) / n;
                const size_t b = std::min(total, static_cast<size_t>(wi) * chunk);
                const size_t e = std::min(total, b + chunk);
                const float t_norm = job_t_norm_;
                const glm::vec2 wind = job_wind_;
                const EnvironmentState* env = job_env_;
                const SampledLook* look = job_look_;
                lk.unlock();

                auto& ctx = worker_ctx_[wi];
                ctx.billboards.clear();
                if (b < e && env && look) {
                    evaluate_seed_range(b, e, t_norm, wind, *env, *look, ctx.billboards);
                }

                lk.lock();
                if (--pool_pending_ == 0u) {
                    pool_done_cv_.notify_one();
                }
            }
        });
    }
}

void FountainSimulation::stop_workers() {
    if (workers_.empty()) return;
    {
        std::lock_guard<std::mutex> lk(pool_mu_);
        pool_stop_ = true;
    }
    pool_cv_.notify_all();
    for (auto& t : workers_) {
        if (t.joinable()) t.join();
    }
    workers_.clear();
    worker_ctx_.clear();
}

float FountainSimulation::next_rand() {
    uint32_t x = rng_;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    rng_ = x ? x : 1u;
    return static_cast<float>(rng_ & 0x00FFFFFFu) * (1.0f / 16777216.0f);
}

void FountainSimulation::clear() {
    jets_.clear();
    fixture_to_jet_.clear();
    seeds_.clear();
    mist_emitters_.clear();
    flame_emitters_.clear();
    water_billboards_.clear();
    water_particles_.records.clear();
    water_particles_.draws.clear();
    water_particles_.allocated = 0;
    water_particles_.submitted = 0;
    fx_particles_.clear();
    gas_puffs_.clear();
    gas_epoch_ = last_gas_update_ = -1e18;
    gas_fx_count_ = 0;
    lamps_.clear();
    fixture_lamp_links_.clear();
    modeled_lamp_heads_.clear();
    fixture_light_drafts_.clear();
    fixture_light_draft_ranges_.clear();
    fixture_light_source_links_.clear();
    fixture_light_identities_.clear();
    fixture_light_sources_.clear();
    fixture_light_water_rows_.clear();
    ++fixture_light_layout_revision_;
    hist_head_ = 0;
    hist_rows_ = 0;
    hist_sampled_seconds_ = 0.0;
    hist_accum_ = 0.0;
    sim_time_ = 0.0;
    jet_floor_y_ = -0.02f;
    automatic_ocean_y_ = kLegacyOceanLevel;
    refine_ocean_at_ = 0.0;
    ocean_level_heights_.clear();
    water_contacts_.clear();
    visible_jet_count_ = 0;
    culled_jet_count_ = 0;
    any_cap_moving_ = false;
}

void FountainSimulation::configure(
    const RigState& rig,
    const DeviceModelLibrary& models,
    float density,
    float water_floor_y,
    bool gpu_particles) {
    clear();
    gpu_particles_ = gpu_particles;
    density_ = std::clamp(density, gpu_particles_ ? 0.0f : 0.1f, 2.0f);
    ocean_level_heights_.reserve(rig.fixtures.size());
    fixture_to_jet_.assign(rig.fixtures.size(), -1);
    any_cap_moving_ = false;

    float max_height = 1.0f;
    uint32_t gas_ordinal = 0;
    for (size_t i = 0; i < rig.fixtures.size(); ++i) {
        const auto& f = rig.fixtures[i];
        jet_floor_y_ = std::min(jet_floor_y_, f.anchor.y - 0.02f);
        if (f.flame_spec.valid) {
            FxPuffEmitter em;
            em.fixture_index = i;
            em.spec = f.flame_spec;
            em.born.fill(-1e9f);
            for (float& g : em.grow) g = 0.7f + 0.6f * next_rand();
            flame_emitters_.push_back(std::move(em));
        }
        if (!f.water_spec.valid) continue;
        if (f.water_spec.mist_fx.valid) {
            FxPuffEmitter em;
            em.fixture_index = i;
            em.spec = f.water_spec.mist_fx;
            em.born.fill(-1e9f);
            for (float& g : em.grow) g = 0.7f + 0.6f * next_rand();
            mist_emitters_.push_back(std::move(em));
            continue;
        }

        JetRuntime j;
        j.fixture_index = i;
        j.role = f.water_spec.role;
        const float height_gain = (j.role == "vario") ? 1.15f : 1.0f;
        j.height = std::max(0.2f, f.water_spec.height * height_gain);
        max_height = std::max(max_height, f.water_spec.height);

        const RoleParams rp = role_params(j.role);
        j.spread = rp.spread;
        j.width = (f.water_spec.nozzle_radius >= 0.0f) ? (f.water_spec.nozzle_radius * 2.0f) : rp.width;
        j.contact_width = f.water_spec.nozzle_radius >= 0.0f ? f.water_spec.nozzle_radius * 2.0f : 0.10f;
        j.contact_height = f.water_spec.height;
        j.is_waterscreen = (j.role == "waterscreen" || j.role == "mist_curtain");
        j.is_slot = (j.role == "fan" || j.role == "film" || j.is_waterscreen);
        j.is_vario = (j.role == "vario");
        j.is_airburst = (j.role == "airburst");
        j.is_numeric = (j.role == "jet" && f.family == "two_axis_jet");
        j.ramp_up = f.water_spec.ramp_up;
        j.ramp_down = f.water_spec.ramp_down;
        j.open_vel_factor = f.water_spec.open_vel_factor > 0.0f ? f.water_spec.open_vel_factor : 1.0f;
        j.open_spread_max = std::min(0.6f, rp.spread * std::max(1.0f, std::sqrt(std::max(1.0f, f.water_spec.open_count_factor))));
        j.burst.shot_duration = std::max(1e-5f, f.water_spec.shot);
        j.burst.refill_duration = std::max(0.0f, f.water_spec.refill);
        j.burst.authored_profile = f.water_spec.air_shooter_profile;
        if (j.is_airburst && has_authored_airburst(j.burst)) j.air_fx.ordinal = gas_ordinal++;

        if (const auto* mi = installed_outlet(f, models)) {
            j.origin = mi->world_outlet_pos;
            j.dir = mi->world_outlet_dir;
            j.slot_axis = mi->world_slot_axis;
            if (mi->asset->outlet.is_duckbill) j.is_slot = true;
            if (mi->asset->outlet.is_phoenix && mi->world_outlets.size() > 1) {
                j.is_phoenix = true;
                j.is_slot = false;
                j.multi_outlets = mi->world_outlets;
            }
            if (mi->asset->outlet.radius_m > 0.0f) j.width = mi->asset->outlet.radius_m * 2.0f;
        } else {
            j.origin = f.anchor + glm::vec3(0.0f, 0.26f, 0.0f);
            j.dir = f.dir;
        }
        if (j.is_slot) j.origin.y -= 0.12f;
        fixture_to_jet_[i] = static_cast<int32_t>(jets_.size());
        jets_.push_back(std::move(j));
        ocean_level_heights_.push_back(f.anchor.y);
    }
    automatic_ocean_y_ = ocean_pool_level(ocean_level_heights_, 0.15f);
    water_floor_y_ = has_authored_ocean_level(water_floor_y) ? water_floor_y : automatic_ocean_y_;

    const double particle_period = 2.0 * std::sqrt(2.0 * max_height / 9.81) + 0.6;
    period_ = static_cast<float>(particle_period);
    hist_len_ = static_cast<uint32_t>(std::ceil(particle_period * kHistoryRate)) + 2u;

    /* Allocate bounded per-jet particle budget (scales cleanly from 10 jets to 12,000 jets on iGPU). */
    const uint32_t max_total_particles = static_cast<uint32_t>(180000.0f * density_);
    const float jet_scale = jets_.size() > 800
                                ? std::clamp(800.0f / static_cast<float>(jets_.size()), 0.08f, 1.0f)
                                : 1.0f;

    seeds_.clear();
    for (size_t idx = 0; idx < jets_.size(); ++idx) {
        auto& j = jets_[idx];
        j.vel_speed_hist.assign(hist_len_, glm::vec4(0.0f, 1.0f, 0.0f, 0.0f));
        j.origin_spread_hist.assign(hist_len_, glm::vec4(j.origin, j.is_slot ? -j.spread : j.spread));
        j.slot_hist.assign(hist_len_, j.slot_axis);

        const RoleParams rp = role_params(j.role);
        if (gpu_particles_) {
            const auto& fixture = rig.fixtures[j.fixture_index];
            if (j.is_waterscreen) j.particle_kind = WaterParticleKind::waterscreen;
            else if (j.is_slot) j.particle_kind = WaterParticleKind::slot;
            else if (j.is_airburst) j.particle_kind = WaterParticleKind::airburst;
            else if (j.is_vario) j.particle_kind = WaterParticleKind::vario;
            else if (j.is_numeric) j.particle_kind = WaterParticleKind::numeric;
            else if (j.role == "curtain") j.particle_kind = WaterParticleKind::curtain;
            const WaterParticleEmitter source{j.particle_kind, fixture.water_spec.height, rp.particles_per_sqrt_m,
                static_cast<double>(fixture.anchor.y) + 0.26, j.burst.shot_duration};
            j.particle_count = water_particle_count(source, jets_.size(), density_, particle_period, jet_floor_y_);
            water_particles_.allocated += j.particle_count;
            continue;
        }
        uint32_t count = static_cast<uint32_t>(std::round(rp.particles_per_sqrt_m * std::sqrt(j.height) * density_ * jet_scale * 0.45f));
        count = std::clamp(count, 16u, 360u);
        if (seeds_.size() + count > max_total_particles) {
            count = (seeds_.size() < max_total_particles) ? static_cast<uint32_t>(max_total_particles - seeds_.size()) : 0u;
        }
        j.particle_count = count;
        const bool compact = j.is_numeric || j.is_airburst;
        const bool grain = compact || j.is_vario;
        const float style = j.is_waterscreen ? 4.0f : (j.is_slot || j.is_vario ? 2.0f : compact ? 1.0f : 0.0f);
        const float diameter = j.is_airburst ? 1.68f : j.is_numeric ? 1.12f : 1.0f;
        const uint16_t n_outlets = static_cast<uint16_t>(std::max<size_t>(1u, j.multi_outlets.size()));
        for (uint32_t k = 0; k < count; ++k) {
            ParticleSeed ps;
            ps.jet_idx = static_cast<uint32_t>(idx);
            ps.local_idx = static_cast<uint16_t>(k);
            ps.outlet_idx = static_cast<uint16_t>(k % n_outlets);
            ps.phase = (static_cast<float>(k) + next_rand() * 0.5f) / static_cast<float>(std::max(1u, count));
            const float variance = next_rand();
            ps.size = j.width * diameter * (j.is_slot ? slot_drop_size(k, variance)
                                        : grain ? 0.63f + 0.40f * variance : 0.70f + 0.60f * variance);
            ps.seed_x = (j.is_slot || j.is_vario) ? fractional_part((k + 0.5) * 0.6180339887498949) : next_rand();
            ps.seed_y = next_rand();
            ps.seed_z = next_rand();
            ps.style = style;
            seeds_.push_back(ps);
        }
    }

    wind_hist_.assign(hist_len_, glm::vec2(0.0f));
    gpu_wind_history_.reset(gpu_particles_ ? hist_len_ : 0u);
    wind_integral_ = glm::vec2(0.0f);
    alpha_fx_count_ = 0;
    additive_fx_count_ = 0;
}

void FountainSimulation::observe_timed_controls(const RigState& rig, double seconds) {
    if (!std::isfinite(seconds)) return;
    for (auto& jet : jets_) {
        if (!(jet.is_airburst || jet.is_vario) || jet.fixture_index >= rig.fixtures.size()) continue;
        const auto& fixture = rig.fixtures[jet.fixture_index];
        const double value = jet.is_airburst
            ? (fixture.authored_air_pressure >= 0.0 ? fixture.authored_air_pressure : std::clamp(fixture.water, 0.0f, 1.0f))
            : (fixture.water_spec.open_count_factor > 0.0f ? std::clamp(fixture.open, 0.0f, 1.0f) : 0.0f);
        auto& samples = jet.water_controls;
        if (value == (samples.empty() ? jet.water_control_value : samples.back().value)) continue;
        // A hidden or stalled viewport can retain its most recent short input span.
        if (!samples.empty() && (samples.size() == 16 || seconds - samples.front().seconds > 0.4)) {
            const auto keep = std::lower_bound(samples.begin() + (samples.size() == 16), samples.end(), seconds - 0.4,
                [](const WaterControlSample& sample, double cutoff) { return sample.seconds < cutoff; });
            samples.erase(samples.begin(), keep);
        }
        samples.push_back({seconds, value});
    }
}

void FountainSimulation::discard_timed_controls() {
    for (auto& jet : jets_) {
        jet.water_controls.clear();
        jet.next_water_control = 0;
        jet.water_control_value = std::numeric_limits<double>::quiet_NaN();
        jet.burst.replayed_segments.clear();
    }
}

void FountainSimulation::reset_airburst_history() {
    gas_puffs_.clear();
    gas_epoch_ = last_gas_update_ = -1e18;
    if (gas_fx_count_) {
        const auto first = fx_particles_.begin() + alpha_fx_count_;
        fx_particles_.erase(first, first + gas_fx_count_);
        gas_fx_count_ = 0;
    }
    for (auto& jet : jets_) {
        if (!jet.is_airburst) continue;
        auto& burst = jet.burst;
        burst.current = burst.previous = {};
        burst.window = burst.previous_window = {};
        burst.replayed_segments.clear();
        burst.phase = burst.timer = burst.prev_demand = burst.flow = burst.air_level = 0.0f;
        burst.ready_at = burst.authored_last_t = -1e18;
        jet.air_fx = AirShooterGasEmitter{jet.air_fx.ordinal};
        jet.level = 0.0f;
        jet.last_birth_seconds = -1e18;
        for (auto& row : jet.vel_speed_hist) row.w = 0.0f;
    }
}

void FountainSimulation::reset_timed_playback() {
    discard_timed_controls();
    reset_airburst_history();
    // The first 30 Hz launch belongs to the new clock origin, including a valve already open at a cut.
    hist_sampled_seconds_ = 0.0;
    hist_rows_ = 0;
}

void FountainSimulation::sample_timed_control(JetRuntime& jet, double seconds, bool water_allowed) {
    while (jet.next_water_control < jet.water_controls.size()) {
        const auto& sample = jet.water_controls[jet.next_water_control];
        if (sample.seconds > seconds) break;
        jet.water_control_value = sample.value;
        if (jet.is_airburst) step_airburst(jet, water_allowed ? sample.value : 0.0, sample.seconds, true);
        ++jet.next_water_control;
    }
    if (!std::isfinite(jet.water_control_value)) return;
    if (!jet.is_airburst) jet.open = static_cast<float>(jet.water_control_value);
}

void FountainSimulation::step_airburst(JetRuntime& j, double demand, double now_seconds, bool ordered_sample) {
    auto& b = j.burst;

    /* Authored air_shooter burst LUT path */
    if (has_authored_airburst(b)) {
        const bool high = demand > 0.0f;
        if (!ordered_sample && now_seconds < b.authored_last_t) {
            b.current = AuthoredBurstSegment{};
            b.previous = AuthoredBurstSegment{};
            b.replayed_segments.clear();
            b.air_level = 0.0f;
        }
        if (b.current.begin < -1e17) {
            b.current.begin = now_seconds;
            b.current.phase = high ? 0.0f : 1.0f;
            b.current.high = high;
            b.current.flow = demand;
        } else if (b.current.flow != demand) {
            const double ph = authored_phase_at(b, b.current, now_seconds);
            if (ordered_sample && b.previous.begin > -1e17) b.replayed_segments.push_back(b.previous);
            b.previous = b.current;
            b.current.begin = now_seconds;
            b.current.phase = high ? ph : 1.0f;
            b.current.high = high;
            b.current.flow = demand;
        }
        b.authored_last_t = ordered_sample ? std::max(b.authored_last_t, now_seconds) : now_seconds;
        b.prev_demand = static_cast<float>(demand);
        b.flow = authored_level_at(b, now_seconds, false);
        b.air_level = authored_level_at(b, now_seconds, true);
        b.timer = static_cast<float>(authored_phase_at(b, b.current, now_seconds) * b.shot_duration);
        b.phase = high ? 1.0f : (b.timer > 0.0f ? 2.0f : 0.0f);
        return;
    }

    /* Unprofiled fixtures commit the rising-edge flow for an absolute shot window. */
    const bool high = demand > 0.003f;
    const bool triggered = high && b.prev_demand <= 0.003f;
    if (b.phase == 1.0f && now_seconds >= b.window.end) b.phase = 2.0f;
    if (b.phase == 2.0f && now_seconds >= b.ready_at) b.phase = 0.0f;
    if (b.phase == 0.0f && triggered) {
        b.previous_window = b.window;
        b.window = {now_seconds, now_seconds + b.shot_duration, static_cast<float>(demand)};
        b.ready_at = b.window.end + b.refill_duration;
        b.phase = 1.0f;
    }
    b.prev_demand = high ? static_cast<float>(demand) : 0.0f;
    b.timer = 0.0f;
    if (b.phase == 1.0f) {
        b.timer = static_cast<float>(now_seconds - b.window.begin);
    } else if (b.phase == 2.0f) {
        b.timer = static_cast<float>(now_seconds - b.window.end);
    }
    b.flow = b.phase == 1.0f ? b.window.flow : 0.0f;
    b.air_level = b.phase == 1.0f ? std::clamp(1.0f - b.timer / b.shot_duration, 0.0f, 1.0f) : 0.0f;
}

void FountainSimulation::spawn_air_shooter_gas(const JetRuntime& jet, double birth, double air, uint32_t droplet) {
    const auto& profile = *jet.burst.authored_profile;
    const double steps = std::max(0.0, (hist_sampled_seconds_ - birth) * kHistoryRate);
    const auto whole = static_cast<uint64_t>(std::floor(steps));
    const auto col = (hist_head_ + hist_len_ - whole % hist_len_) % hist_len_;
    const auto older = (col + hist_len_ - 1) % hist_len_;
    glm::dvec3 origin(jet.origin_spread_hist[col]);
    glm::dvec3 direction(jet.vel_speed_hist[col]);
    glm::dvec3 side(jet.slot_hist[col]);
    const glm::dvec3 older_dir(jet.vel_speed_hist[older]);
    // Web initializes unfilled direction rows to zero. The native water
    // consumer initializes placeholders instead, so count actual writes.
    if (hist_sampled_seconds_ > 0.0 && whole + 1 < hist_rows_ && glm::dot(older_dir, older_dir) > 1e-10) {
        const double blend = steps - static_cast<double>(whole);
        origin += (glm::dvec3(jet.origin_spread_hist[older]) - origin) * blend;
        direction += (older_dir - direction) * blend;
        side += (glm::dvec3(jet.slot_hist[older]) - side) * blend;
    }
    if (!(hist_sampled_seconds_ > 0.0 && whole < hist_rows_
        && glm::dot(direction, direction) > 1e-10 && std::isfinite(glm::dot(origin, origin)))) {
        origin = glm::dvec3(jet.origin);
        direction = glm::dvec3(jet.dir);
        side = glm::dvec3(jet.slot_axis);
    }
    direction = glm::normalize(direction);
    const auto normalize = [](const glm::dvec3& v) {
        const double length = glm::length(v);
        return length == 0.0 ? v : v / length;
    };
    side = normalize(side - direction * glm::dot(side, direction));
    if (glm::dot(side, side) < 0.01) {
        side = std::abs(direction.x) < 0.95 ? glm::dvec3(1.0, 0.0, 0.0) : glm::dvec3(0.0, 0.0, 1.0);
        side = normalize(side - direction * glm::dot(side, direction));
    }
    const auto cross = normalize(glm::cross(side, direction));
    const auto matrix = glm::dmat4(glm::dvec4(side, 0.0), glm::dvec4(direction, 0.0), glm::dvec4(cross, 0.0),
                                  glm::dvec4(0.0, 0.0, 0.0, 1.0)) * glm::dmat4(profile.fx_rel_matrix);
    origin += glm::dvec3(matrix[3]);
    direction = normalize(glm::dvec3(matrix[1]));
    side = normalize(glm::dvec3(matrix[0]));
    const auto lateral = normalize(glm::dvec3(matrix[2]));

    // The source uses JS Math.imul with unsigned wrapping on every birth salt.
    const uint32_t seed = static_cast<uint32_t>(static_cast<int64_t>(std::floor(birth * 600.0)) * 3 + droplet)
        ^ ((jet.air_fx.ordinal + 1u) * 0x9e3779b1u);
    const auto sample = [seed](uint32_t salt) {
        uint32_t bits = (seed ^ salt) * 0x45d9f3bu;
        bits = (bits ^ (bits >> 16u)) * 0x45d9f3bu;
        return static_cast<double>(bits ^ (bits >> 16u)) / 4294967296.0 - 0.5;
    };
    const auto variance = glm::min(glm::dvec3(0.03), glm::abs(glm::dvec3(profile.fx_pos_variance)) * 0.01) * 2.0;
    origin += side * (sample(11) * variance.x);
    origin += direction * (sample(17) * variance.y);
    origin += lateral * (sample(23) * variance.z);
    const double speed = profile.fx_velocity_m_s * air * 2.0 * (1.0 + 0.6 * sample(31));
    const double sway = speed * 0.04;
    const auto diffusion = direction * (speed * 0.12 * (sample(37) * 2.0) * 0.6)
        + side * (speed * 0.12 * (sample(41) * 2.0)) + lateral * (speed * 0.12 * (sample(47) * 2.0));
    const auto velocity = direction * (speed * (1.0 + 0.3 * sample(43)))
        + side * (sway * sample(61)) + lateral * (sway * sample(67));
    const float clock = static_cast<float>(std::fmod(std::fmod(birth, 16.0) + 16.0, 16.0));
    gas_puffs_.push_back({
        birth, glm::vec3(origin), glm::vec3(velocity), glm::vec3(diffusion), clock,
        static_cast<float>(profile.fx_air_drift / 100.0),
        static_cast<float>(profile.fx_radius_m * 0.7 * (1.0 + 0.3 * sample(53))),
        static_cast<float>(1.0 + std::max(0.0f, profile.fx_radius_add) / 100.0 * 2.0),
        static_cast<float>(std::max(0.08, profile.fx_fade_in / 100.0)),
        static_cast<float>(profile.fx_fade_out / 100.0),
        static_cast<float>(profile.fx_alpha / 100.0 * 12.0 * (0.85 + 0.3 * sample(59))),
    });
}

void FountainSimulation::step_air_shooter_fx(double now_seconds, const glm::vec2& wind, const SampledLook& look) {
    constexpr double rate = 600.0;
    constexpr double lifetime = 0.7;
    constexpr double show_seconds = 0.18;
    constexpr double discharge_seconds = 0.8;
    if (gas_epoch_ < -1e17) gas_epoch_ = now_seconds;
    last_gas_update_ = now_seconds;

    // Retain the dense, swap-removed ordering used for alpha-blended puffs.
    for (size_t i = 0; i < gas_puffs_.size();) {
        const double age = now_seconds - gas_puffs_[i].born;
        if (age >= 0.0 && age <= show_seconds) {
            ++i;
        } else {
            gas_puffs_[i] = gas_puffs_.back();
            gas_puffs_.pop_back();
        }
    }

    const auto last = static_cast<int64_t>(std::floor((now_seconds - gas_epoch_) * rate + 1e-8));
    const auto recent = static_cast<int64_t>(std::ceil((now_seconds - lifetime - gas_epoch_) * rate));
    for (auto& jet : jets_) {
        auto& emitter = jet.air_fx;
        const auto& burst = jet.burst;
        if (!jet.is_airburst || !has_authored_airburst(burst)) continue;
        const auto first = std::max(emitter.next_tick, recent);
        emitter.next_tick = last + 1;
        if (first > last || !burst.authored_profile->fx_enabled) continue;
        const double from = gas_epoch_ + static_cast<double>(first) / rate;
        if (from >= emitter.discharge_from + discharge_seconds && !authored_air_during(burst, from, now_seconds)) continue;

        for (int64_t tick = first; tick <= last; ++tick) {
            const double birth = gas_epoch_ + static_cast<double>(tick) / rate;
            const double authored = authored_level_at(burst, birth, true);
            if (authored > 0.0) {
                if (birth - emitter.last_air > 0.3) {
                    emitter.discharge_from = birth;
                    // The Web emitter latches the displayed shot pressure, including a concurrent pressure edit.
                    // Only events older than both Web segments need the additional ordered-DMX history.
                    const auto& segment = birth < burst.previous.begin ? authored_segment_at(burst, birth)
                        : (burst.current.high ? burst.current : burst.previous);
                    emitter.pressure = std::clamp(segment.flow, 0.0, 1.0);
                }
                emitter.last_air = birth;
            }
            const double pressure = emitter.pressure;
            const double elapsed = (birth - emitter.discharge_from) / (0.4 + 0.6 * pressure);
            const double discharge = elapsed >= 0.0 && elapsed < discharge_seconds
                ? std::pow(1.0 - elapsed / discharge_seconds, 0.7) : 0.0;
            const double air = std::max(authored, discharge) * pressure;
            const auto drops = static_cast<uint32_t>(std::floor(3.0 * pressure + 0.5));
            if (air <= 0.0f) continue;
            for (uint32_t drop = 0; drop < drops; ++drop) spawn_air_shooter_gas(jet, birth, air, drop);
        }
    }

    const auto mist_color = glm::clamp(look.ambient * 1.6f + look.key_radiance * 0.12f + look.sky_lower * 0.25f, 0.0f, 1.0f);
    const auto clock = static_cast<float>(std::fmod(std::fmod(now_seconds, 16.0) + 16.0, 16.0));
    for (const auto& puff : gas_puffs_) {
        // The source evaluates short ages on a wrapping Float32 shader clock.
        const float age = std::fmod(clock - puff.birth_clock + 16.0f, 16.0f);
        if (age > static_cast<float>(show_seconds)) continue;
        const float u = age / static_cast<float>(show_seconds);
        const float growth = glm::mix(1.0f, puff.growth, std::pow(u, 0.8f));
        const float fade = std::min(1.0f, std::min(u / std::max(0.001f, puff.fade_in),
                                                 (1.0f - u) / std::max(0.001f, puff.fade_out)));
        const float alpha = puff.opacity / std::sqrt(growth) * fade;
        if (alpha <= 0.00001f) continue;
        const float slow = (1.0f - std::exp(-6.0f * age)) / 6.0f;
        const float spread = (1.0f - std::exp(-4.0f * std::max(0.0f, age - 0.12f))) / 4.0f;
        auto pos = puff.origin + puff.velocity * slow + puff.diffusion * spread
            + glm::vec3(wind.x * puff.drift, 0.06f, wind.y * puff.drift) * age;
        pos.y = std::max(puff.origin.y, pos.y);
        const float seed = glm::fract(puff.birth_clock * 31.17f + glm::dot(puff.origin, glm::vec3(0.13f, 0.17f, 0.19f)));
        fx_particles_.push_back({glm::vec4(pos, 2.0f * puff.radius * growth),
                                glm::vec4(seed, 0.0f, 0.0f, alpha), glm::vec4(mist_color, 4.0f)});
    }
}

void FountainSimulation::update_lamps(
    const RigState& rig,
    const DeviceModelLibrary& models,
    const SceneAssetManager& assets,
    const EnvironmentState& env) {
    lamps_.clear();
    for (auto& jet : jets_) jet.lamp_links.clear();
    fixture_light_water_rows_.clear();
    const auto policy = env.lighting_policy.enabled ? env.lighting_policy : LightingPolicy{};
    lamp_cone_cosines_ = glm::vec2(std::cos(policy.outer_degrees * kDegToRad), std::cos(policy.inner_degrees * kDegToRad));
    lamp_source_radius_ = policy.source_radius_m;
    water_lamp_response_ = 0.25f * policy.source_response;
    water_lamp_only_ = policy.night_lamp_only;
    const float base_power = policy.lamp_power();
    if (base_power <= 1e-4f) {
        if (!fixture_light_identities_.empty()) ++fixture_light_layout_revision_;
        fixture_light_sources_.clear();
        fixture_light_identities_.clear();
        return;
    }

    fixture_lamp_links_.resize(rig.fixtures.size());
    for (auto& row : fixture_lamp_links_) row.clear();
    modeled_lamp_heads_.assign(rig.fixtures.size(), false);
    fixture_light_drafts_.clear();
    fixture_light_draft_ranges_.assign(rig.fixtures.size(), {});
    const auto add = [&](const glm::vec3& position, const glm::vec3& direction, float radius,
                         bool directional, const glm::vec3& color, float power,
                         float dir_flag_override = -1.0f,
                         const glm::vec4& cone_range = glm::vec4(-2.0f, -2.0f, 0.0f, 0.0f)) {
        if (glm::dot(color, color) < 1e-8f) return false;
        const float flag = dir_flag_override >= 0.0f ? dir_flag_override : (directional ? 1.0f : 0.0f);
        lamps_.push_back({glm::vec4(position, radius), glm::vec4(direction, flag),
                          glm::vec4(color, power), cone_range});
        return true;
    };
    // A head bound to an authored lamp supplies that lamp's color without adding a duplicate source.
    for (const auto& model : models.instances()) {
        if (model.world_lamps.empty()) continue;
        for (int head : model.head_fixture_indices) {
            if (head >= 0 && static_cast<size_t>(head) < modeled_lamp_heads_.size() &&
                static_cast<size_t>(head) != model.fixture_index) modeled_lamp_heads_[static_cast<size_t>(head)] = true;
        }
    }
    for (size_t i = 0; i < rig.fixtures.size(); ++i) {
        const auto& f = rig.fixtures[i];
        if (f.light_mode == "emissive_only") continue;
        auto& [start, end] = fixture_light_draft_ranges_[i];
        start = fixture_light_drafts_.size();
        end = start;
        if (f.model_instance_index >= 0 && static_cast<size_t>(f.model_instance_index) < models.instances().size()) {
            const auto& model = models.instances()[static_cast<size_t>(f.model_instance_index)];
            if (!model.world_lamps.empty()) {
                for (const auto& lamp : model.world_lamps) {
                    const int head = lamp.lamp_index < model.head_fixture_indices.size()
                        ? model.head_fixture_indices[lamp.lamp_index] : -1;
                    const auto color = model.lamp_color(rig, lamp.lamp_index);
                    const bool active = add(lamp.position, lamp.direction, lamp.radius, lamp.directional,
                                            color, base_power);
                    const auto index = active ? static_cast<int32_t>(lamps_.size() - 1) : -1;
                    fixture_light_drafts_.push_back({{lamp.position, lamp.direction, color, lamp.directional, true, index}, head});
                    if (!active) continue;
                    fixture_lamp_links_[i].push_back(static_cast<uint32_t>(index));
                    if (head >= 0 && static_cast<size_t>(head) < fixture_lamp_links_.size() && static_cast<size_t>(head) != i) {
                        fixture_lamp_links_[static_cast<size_t>(head)].push_back(static_cast<uint32_t>(index));
                    }
                }
                end = fixture_light_drafts_.size();
                continue;
            }
        }
        if (!modeled_lamp_heads_[i] && f.has_light) {
            const glm::vec3 position = f.effective_anchor() + glm::vec3(0.0f, f.lift + 0.12f, 0.0f);
            const glm::vec3 color = f.rgb * f.light;
            const bool active = add(position, glm::vec3(0.0f), lamp_source_radius_, false, color, base_power);
            const auto index = active ? static_cast<int32_t>(lamps_.size() - 1) : -1;
            if (active) fixture_lamp_links_[i].push_back(static_cast<uint32_t>(index));
            fixture_light_drafts_.push_back({{position, glm::dvec3(0.0), color, false, false, index}, -1});
            end = fixture_light_drafts_.size();
        }
    }

    // Water uses only its fixture and authored tint neighbours, deduplicating shared lamp heads.
    for (auto& jet : jets_) {
        const auto add_links = [&](size_t fixture) {
            for (const uint32_t source : fixture_lamp_links_[fixture]) {
                if (std::find(jet.lamp_links.begin(), jet.lamp_links.end(), source) == jet.lamp_links.end()) {
                    jet.lamp_links.push_back(source);
                }
            }
        };
        add_links(jet.fixture_index);
        for (int fixture : rig.fixtures[jet.fixture_index].tint_lamp_indices) {
            if (fixture >= 0 && static_cast<size_t>(fixture) < fixture_lamp_links_.size()) {
                add_links(static_cast<size_t>(fixture));
            }
        }
    }

    // Web visits light fixtures first, then appends model owners outside the light list.
    // Keep authored dark slots so compact GPU indexes cannot change the shadow owner.
    fixture_light_source_links_.resize(rig.fixtures.size());
    for (auto& links : fixture_light_source_links_) links.clear();
    size_t source_count = 0;
    bool layout_changed = false, colors_changed = false;
    const auto append_source = [&](const FixtureLightPoolSource& source, FixtureLightIdentity identity) {
        if (source_count == fixture_light_sources_.size()) {
            fixture_light_sources_.push_back(source);
            fixture_light_identities_.push_back(identity);
            layout_changed = true;
        } else {
            layout_changed |= fixture_light_identities_[source_count] != identity;
            if (!identity.imported) colors_changed |= fixture_light_sources_[source_count].color != source.color;
            fixture_light_sources_[source_count] = source;
            fixture_light_identities_[source_count] = identity;
        }
        return source_count++;
    };
    const auto append_fixture_sources = [&](size_t i) {
        const auto [start, end] = fixture_light_draft_ranges_[i];
        if (start == end) return;
        auto& own = fixture_light_source_links_[i];
        own.clear();
        for (size_t index = start; index < end; ++index) {
            const auto& [source, head] = fixture_light_drafts_[index];
            const auto slot = append_source(source, {i, static_cast<uint32_t>(index - start), false});
            own.push_back(slot);
            if (head >= 0 && static_cast<size_t>(head) < rig.fixtures.size() && static_cast<size_t>(head) != i) {
                fixture_light_source_links_[static_cast<size_t>(head)].push_back(slot);
            }
        }
    };
    for (size_t i = 0; i < rig.fixtures.size(); ++i) {
        if (rig.fixtures[i].has_light && !modeled_lamp_heads_[i]) append_fixture_sources(i);
    }
    for (const auto& model : models.instances()) {
        const size_t i = model.fixture_index;
        if (i < rig.fixtures.size() && !model.world_lamps.empty() &&
            (!rig.fixtures[i].has_light || modeled_lamp_heads_[i])) append_fixture_sources(i);
    }

    // Keep the bulk light ordering used by water and transparent passes. The original
    // real-light allocator ranks imported extras by scene insertion order instead.
    std::unordered_map<uint64_t, size_t> imported_bulk_starts;
    for (const auto& [_, asset] : assets.entries()) {
        if (!asset.visible || !asset.loaded || !asset.lights_enabled || asset.lights.empty()) continue;
        imported_bulk_starts.emplace(asset.palette_serial, lamps_.size());
        for (const auto& l : asset.lights) {
            const glm::vec3 wp = glm::vec3(asset.world_matrix * glm::vec4(l.local_pos, 1.0f));
            glm::vec3 wd = glm::mat3(asset.world_matrix) * l.local_dir;
            if (glm::length(wd) > 1e-5f) wd = glm::normalize(wd);
            if (l.kind == ImportedLightKind::Directional) {
                add(wp, wd, lamp_source_radius_, true, l.color,
                    l.intensity * asset.light_intensity_scale, 2.0f, glm::vec4(-2.0f, -2.0f, 0.0f, 0.0f));
            } else {
                const float flag = (l.kind == ImportedLightKind::Spot || l.directional) ? 1.0f : 0.0f;
                const glm::vec4 cr(l.spot_outer_cos, l.spot_inner_cos, l.range, 0.0f);
                add(wp, wd, lamp_source_radius_, flag > 0.5f, l.color,
                    base_power * l.intensity * asset.light_intensity_scale, flag, cr);
            }
        }
    }
    for (const auto& id : assets.palette_order()) {
        const auto* asset = assets.find(id);
        const auto first = asset ? imported_bulk_starts.find(asset->palette_serial) : imported_bulk_starts.end();
        if (first == imported_bulk_starts.end()) continue;
        auto bulk_index = static_cast<int32_t>(first->second);
        for (size_t ordinal = 0; ordinal < asset->lights.size() && source_count < 4096; ++ordinal) {
            const auto& l = asset->lights[ordinal];
            // Every non-black light occupies a bulk slot, even when omitted from the fixture pool.
            const auto index = glm::dot(l.color, l.color) >= 1e-8f ? bulk_index++ : -1;
            if (l.kind == ImportedLightKind::Directional) continue;
            const glm::vec3 position = glm::vec3(asset->world_matrix * glm::vec4(l.local_pos, 1.0f));
            glm::vec3 direction = glm::mat3(asset->world_matrix) * l.local_dir;
            if (l.directional && glm::length(direction) > 1e-5f) direction = glm::normalize(direction);
            else if (!l.directional) direction = glm::vec3(0.0f, -1.0f, 0.0f);
            const glm::vec3 color = l.color * (l.intensity * asset->light_intensity_scale * 0.05f /
                                                (base_power * (l.directional ? 1.0f : 0.25f)));
            append_source({position, direction, color, l.directional, true, index},
                          {asset->palette_serial, static_cast<uint32_t>(ordinal), true});
        }
    }
    layout_changed |= fixture_light_sources_.size() != source_count;
    fixture_light_sources_.resize(source_count);
    fixture_light_identities_.resize(source_count);
    if (colors_changed) ++fixture_light_color_revision_;
    if (layout_changed) ++fixture_light_layout_revision_;

    for (const auto& jet : jets_) {
        const size_t i = jet.fixture_index;
        const auto& links = fixture_light_source_links_[i];
        if (links.empty()) continue;
        const auto& f = rig.fixtures[i];
        const auto* model = f.model_instance_index >= 0 &&
            static_cast<size_t>(f.model_instance_index) < models.instances().size()
            ? &models.instances()[static_cast<size_t>(f.model_instance_index)] : nullptr;
        fixture_light_water_rows_.push_back({model ? model->world_outlet_pos : f.effective_anchor(), links});
    }
}

glm::vec3 FountainSimulation::evaluate_water_light(
    const JetRuntime& j,
    const glm::vec3& pos,
    const SampledLook& look) const {
    const glm::vec3 ambient = water_lamp_only_ ? glm::vec3(0.0f) :
        glm::mix(glm::vec3(0.09f, 0.10f, 0.13f), glm::vec3(0.012f, 0.016f, 0.026f), look.night);
    glm::vec3 light(0.0f);
    for (const uint32_t source : j.lamp_links) {
        const auto& lamp = lamps_[source];
        if (lamp.dir_flags.w > 1.5f) {
            light += glm::vec3(lamp.color_intensity) * (lamp.color_intensity.w * water_lamp_response_);
            continue;
        }
        const glm::vec3 delta = pos - glm::vec3(lamp.pos_radius);
        const float distance2 = dot(delta, delta);
        const float radius = std::max(lamp.pos_radius.w, lamp_source_radius_);
        const float irradiance = lamp.color_intensity.w * water_lamp_response_ / (1.0f + distance2 + radius * radius);
        float intensity = irradiance * 0.25f;
        if (lamp.dir_flags.w > 0.5f) {
            const float cos_outer = lamp.cone_range.x >= -1.5f ? lamp.cone_range.x : lamp_cone_cosines_.x;
            const float cos_inner = lamp.cone_range.x >= -1.5f ? lamp.cone_range.y : lamp_cone_cosines_.y;
            const float distance = std::sqrt(distance2);
            const float projection = glm::dot(delta, glm::vec3(lamp.dir_flags));
            const float far_radius = radius * 2.0f + 0.001f;
            if (distance >= far_radius && projection <= cos_outer * distance) continue;
            const float cone = smoothstep_clamped(cos_outer, cos_inner,
                                                 projection / std::max(1e-6f, std::max(distance, radius)));
            intensity = irradiance * glm::mix(1.0f, cone, smoothstep_clamped(radius, far_radius, distance));
        }
        light += glm::vec3(lamp.color_intensity) * intensity;
    }
    return ambient + light / (1.0f + 0.90f * std::max({light.r, light.g, light.b}));
}

void FountainSimulation::prepare_water_particle_frame(double now_seconds, const glm::vec2& wind) {
    auto& frame = water_particles_;
    auto& records = frame.records;
    records.clear();
    frame.draws.clear();
    frame.submitted = 0;
    const float lag = static_cast<float>(hist_accum_);
    const float time = static_cast<float>(now_seconds);
    constexpr uint32_t header_rows = 4;
    for (const auto& jet : jets_) {
        if (now_seconds - jet.last_birth_seconds > period_ + 1.0 / kHistoryRate) continue;
        const auto ranges = water_particle_phase_ranges(jet.particle_count, jet.vel_speed_hist,
                                                         hist_head_, lag, period_, time);
        if (ranges[0].count == 0) continue;
        if (records.empty()) records.resize(header_rows);
        const auto emitter = static_cast<uint32_t>(records.size());
        for (const auto& range : ranges) {
            if (range.count == 0) continue;
            frame.draws.push_back({emitter, range.first, range.count});
        }
        records.resize(records.size() + 3);
        const auto history = static_cast<uint32_t>(records.size());
        for (uint32_t sample = 0; sample < hist_len_; ++sample) {
            records.push_back(jet.vel_speed_hist[sample]);
            records.push_back(jet.origin_spread_hist[sample]);
            records.emplace_back(jet.slot_hist[sample], 0.0f);
        }
        const auto links = static_cast<uint32_t>(records.size());
        for (size_t i = 0; i < jet.lamp_links.size(); i += 4) {
            glm::vec4 packed(0.0f);
            for (int lane = 0; lane < 4 && i + lane < jet.lamp_links.size(); ++lane) {
                packed[lane] = static_cast<float>(jet.lamp_links[i + lane]);
            }
            records.push_back(packed);
        }
        const auto outlets = static_cast<uint32_t>(records.size());
        for (const auto& bore : jet.multi_outlets) {
            records.emplace_back(bore.pos, 0.0f);
            records.emplace_back(bore.dir, 0.0f);
        }
        records[emitter] = glm::vec4(static_cast<float>(jet.particle_count), static_cast<float>(jet.particle_kind),
                                     jet.width, static_cast<float>(jet.fixture_index));
        records[emitter + 1] = glm::vec4(static_cast<float>(history), static_cast<float>(links),
                                         static_cast<float>(jet.lamp_links.size()), static_cast<float>(outlets));
        records[emitter + 2] = glm::vec4(static_cast<float>(jet.multi_outlets.size()), 0.0f, 0.0f, 0.0f);
    }
    if (records.empty()) return;
    const auto wind_base = static_cast<uint32_t>(records.size());
    for (const auto& row : gpu_wind_history_.rows()) {
        records.push_back(row[0]);
        records.push_back(row[1]);
    }
    records[0] = glm::vec4(period_, static_cast<float>(hist_head_), static_cast<float>(hist_len_), lag);
    records[1] = glm::vec4(jet_floor_y_, wind.x, wind.y, water_lamp_response_);
    records[2] = glm::vec4(static_cast<float>(wind_base), lamp_cone_cosines_.x, lamp_cone_cosines_.y, lamp_source_radius_);
    records[3] = glm::vec4(time, 0.0f, 0.0f, 0.0f);
    frame.pack_draws();
}

void FountainSimulation::prepare_water_contact_geometry(const SampledLook& look, std::vector<GpuWaterContact>& output) const {
    constexpr glm::vec2 corners[4] = {{-1, -1}, {1, -1}, {-1, 1}, {1, 1}};
    const auto& landings = water_contacts();
    output.resize(landings.size());
    for (size_t index = 0; index < landings.size(); ++index) {
        const auto& landing = landings[index];
        const auto& jet = jets_[landing.jet_index];
        auto& geometry = output[index];
        for (size_t piece = 0; piece < 3; ++piece) {
            const float alpha = landing.energy * (piece == 0 ? 0.22f : 0.32f) * std::sqrt(landing.weight);
            for (size_t vertex = 0; vertex < 4; ++vertex) {
                const auto corner = corners[vertex];
                glm::vec3 position(landing.position.x, water_floor_y_ + 0.025f, landing.position.z);
                if (piece == 0) {
                    position.x += corner.x * landing.radius * 1.5f;
                    position.z += corner.y * landing.radius * 1.5f;
                } else {
                    const float width = corner.x * landing.radius * (1.0f + corner.y * 0.25f);
                    if (piece == 1) position.x += width;
                    else position.z += width;
                    position.y += (corner.y + 1.0f) * 0.5f * landing.energy * 0.42f;
                }
                auto& point = geometry.vertices[piece * 4 + vertex];
                point.position_alpha = glm::vec4(position, alpha);
                point.color = glm::vec4(evaluate_water_light(jet, position + glm::vec3(0.2f), look), 0.0f);
            }
        }
    }
}

void FountainSimulation::step_fx_emitters(
    double now,
    float dt,
    const RigState& rig,
    const glm::vec2& wind,
    const glm::vec3& color,
    bool flame) {
    auto& emitters = flame ? flame_emitters_ : mist_emitters_;
    if (emitters.empty()) return;

    // Both Web fields use the first emitter's authored opacity for the entire field.
    const auto& first = emitters.front().spec;
    const float opacity = (160.0f / static_cast<float>(FxPuffEmitter::kPuffs)) *
                          std::clamp(first.alpha * 0.01f * first.intensity, 0.03f, 0.5f);
    const glm::vec4 color_kind(color, flame ? 1.0f : 0.0f);
    const auto normalized = [](const glm::vec3& v) {
        const float length = glm::length(v);
        return length > 0.0f ? v / length : v;
    };
    for (auto& em : emitters) {
        if (em.fixture_index >= rig.fixtures.size()) continue;
        const auto& f = rig.fixtures[em.fixture_index];
        const auto& spec = em.spec;
        const float life = std::max(flame ? 0.05f : 0.5f, spec.lifetime);
        const float level = std::clamp(flame ? f.flame : f.water, 0.0f, 1.0f);
        const bool continuous = std::isfinite(em.last_update) && std::abs((now - em.last_update) - dt) <= 0.05;
        em.last_update = now;
        if (level > 0.02f) {
            em.debt += static_cast<double>(level) * FxPuffEmitter::kPuffs / life * std::min(dt, 0.1f);
        }
        while (em.debt >= 1.0) {
            const uint32_t slot = em.next_slot;
            em.next_slot = (em.next_slot + 1) % FxPuffEmitter::kPuffs;
            em.debt -= 1.0;
            const glm::mat4 eff_mount = f.effective_mount();
            const glm::vec3 origin = glm::vec3(eff_mount * glm::vec4(spec.position, 1.0f)) + f.effective_anchor();
            const float across = (next_rand() - 0.5f) * spec.spray_x * kDegToRad;
            const float out = (next_rand() - 0.5f) * spec.spray_z * kDegToRad;
            const glm::vec3 normal = normalized(glm::cross(spec.direction, spec.spread_axis));
            const glm::vec3 local_dir = spec.direction * (std::cos(across) * std::cos(out)) +
                                        spec.spread_axis * std::sin(across) +
                                        normal * (std::sin(out) * std::cos(across));
            const float speed = spec.velocity * (1.0f + spec.random_velocity * (next_rand() - 0.5f));
            em.origin[slot] = origin;
            em.velocity[slot] = normalized(glm::mat3(eff_mount) * local_dir) * speed;
            em.born[slot] = static_cast<float>(now);
            em.active_until = std::max(em.active_until, static_cast<double>(em.born[slot]) + life);
        }
        if (!continuous) {
            em.active_until = static_cast<double>(*std::max_element(em.born.begin(), em.born.end())) + life;
        }
        if (now > em.active_until) continue;

        const float drag = std::max(0.05f, spec.air_res);
        const float drift = spec.drift * 0.01f;
        const float fade_in = std::max(1e-3f, spec.fade_in * 0.01f);
        const float fade_out = std::max(1e-3f, spec.fade_out * 0.01f);
        for (uint32_t i = 0; i < FxPuffEmitter::kPuffs; ++i) {
            const double elapsed = now - em.born[i];
            if (elapsed < 0.0 || elapsed > life) continue;
            const float age = static_cast<float>(elapsed);
            const float progress = age / life;
            const float alpha = opacity * std::min({1.0f, progress / fade_in, (1.0f - progress) / fade_out});
            if (alpha <= 0.001f) continue;

            const float slow = (1.0f - std::exp(-drag * age)) / drag;
            const glm::vec3& velocity = em.velocity[i];
            glm::vec3 p = em.origin[i] + velocity * slow;
            p.x += wind.x * drift * age;
            p.y = std::max(em.origin[i].y, p.y + 0.06f * age);
            p.z += wind.y * drift * age;
            const float size = 2.0f * (spec.radius + spec.radius_add * progress) * em.grow[i];
            // A 2 m/s mist jet retains its authored opacity. Keep flame and particle admission unchanged.
            const float puff_alpha = flame ? alpha :
                alpha * std::min(1.25f, 0.875f + 0.03125f * glm::dot(velocity, velocity));
            fx_particles_.push_back({glm::vec4(p, size), glm::vec4(0.0f, 0.0f, 0.0f, puff_alpha), color_kind});
        }
    }
}

void FountainSimulation::evaluate_seed_range(
    size_t begin_idx,
    size_t end_idx,
    float t_norm,
    const glm::vec2& wind,
    const EnvironmentState& env,
    const SampledLook& look,
    std::vector<GpuWaterBillboard>& out_wb) const {
    constexpr float drag_k = 0.12f;

    for (size_t si = begin_idx; si < end_idx; ++si) {
        const auto& ps = seeds_[si];
        const auto& j = jets_[ps.jet_idx];
        if (!j.frustum_visible) continue;
        if (j.lod_stride > 1u && (ps.local_idx % j.lod_stride) != 0u) continue;

        const float age = std::fmod(t_norm + ps.phase, 1.0f) * period_;
        const uint32_t lag = static_cast<uint32_t>(age * kHistoryRate);
        if (lag >= hist_len_) continue;
        const uint32_t col = (hist_head_ + hist_len_ - (lag % hist_len_)) % hist_len_;
        const glm::vec4 vh = j.vel_speed_hist[col];
        if (vh.w < 0.05f) continue;

        const glm::vec4 oh = j.origin_spread_hist[col];
        glm::vec3 launch_origin = glm::vec3(oh);
        glm::vec3 d = glm::vec3(vh);
        if (j.is_phoenix && !j.multi_outlets.empty()) {
            const auto& bore = j.multi_outlets[ps.outlet_idx % j.multi_outlets.size()];
            launch_origin = bore.pos;
            d = bore.dir;
        }
        const float spread = oh.w;
        const bool fan = spread < 0.0f;
        const bool compact = !fan && (j.is_numeric || j.is_airburst);
        const float axial = compact ? 0.995f + 0.010f * ps.seed_z : 0.97f + 0.06f * ps.seed_z;
        glm::vec3 v = d * vh.w * axial;
        glm::vec3 side(0.0f);

        if (fan) {
            const glm::vec3 born_slot = j.slot_hist[col];
            glm::vec3 slot = born_slot - glm::dot(born_slot, d) * d;
            if (glm::dot(slot, slot) < 1.0e-6f) {
                slot = glm::cross(d, std::abs(d.z) < 0.95f ? glm::vec3(0, 0, 1) : glm::vec3(1, 0, 0));
            }
            slot = glm::normalize(slot);
            const glm::vec3 thin = glm::cross(d, slot);
            side = slot * (ps.seed_x * 2.0f - 1.0f) + thin * ((ps.seed_y - 0.5f) * 0.05f);
            const glm::vec3 launch = d + side * std::abs(spread);
            v = glm::normalize(launch) * vh.w * axial;
        } else {
            const glm::vec3 t1 = glm::normalize(std::abs(d.y) < 0.95f ? glm::cross(d, glm::vec3(0, 1, 0)) : glm::cross(d, glm::vec3(1, 0, 0)));
            const glm::vec3 t2 = glm::cross(d, t1);
            const float ang = ps.seed_x * 2.0f * kPi;
            side = std::cos(ang) * t1 + std::sin(ang) * t2;
            float radial = ps.seed_y * (compact ? 0.18f : 1.0f);
            if (j.is_vario) {
                const float opening = smoothstep_clamped(0.14f, 0.32f, std::abs(spread));
                side *= 0.97f + 0.06f * ps.seed_y;
                radial = 1.0f + 0.5f * opening;
            }
            v += side * (radial * spread * vh.w);
        }

        const glm::vec2 wind_disp = !wind_hist_.empty()
                                        ? (wind_hist_[hist_head_] - wind_hist_[col])
                                        : (wind * age);
        const float upward_speed = std::max(0.0f, v.y);
        const float apex = fan ? std::log1p(kFanDrag * upward_speed / kGravity) / kFanDrag
                               : upward_speed / kGravity;
        const float breakup = compact ? 0.0f : (0.4f * std::abs(spread) + 0.02f) * (0.5f + ps.seed_z);
        auto flight_at = [&](float t) {
            const float drift = fan ? fan_drift(t) : (1.0f - std::exp(-drag_k * t)) / drag_k;
            const float w_scale = (age > 1e-4f) ? (t / age) : 1.0f;
            const float height = fan ? v.y * drift - kGravity * fan_gravity_integral(t, drift)
                                     : v.y * t - 0.5f * kGravity * t * t;
            const float over = std::max(0.0f, t - apex * 0.85f);
            return launch_origin + glm::vec3(v.x * drift + wind_disp.x * w_scale * 0.45f,
                                             height, v.z * drift + wind_disp.y * w_scale * 0.45f) +
                   side * (over * over * breakup);
        };

        const glm::vec3 head = flight_at(age);
        if (head.y < jet_floor_y_) continue;
        float lifetime = 2.0f * apex + 0.35f;
        if (fan) {
            const float height = std::max(0.0f, oh.y - jet_floor_y_);
            const float landing = (v.y + std::sqrt(v.y * v.y + 2.0f * kGravity * height)) / kGravity;
            lifetime = std::max(0.25f, landing + 0.15f);
        }
        const float life = std::clamp(age / lifetime, 0.0f, 1.0f);
        if (life >= 1.0f) continue;

        const bool film = fan || j.is_vario;
        const bool waterscreen = j.is_waterscreen;
        const float streak = waterscreen ? 0.010f : (film ? 0.018f : (ps.style >= 0.5f ? 0.0225f : 0.045f));
        const glm::vec3 tail = flight_at(std::max(0.0f, age - streak));
        const glm::vec3 lit = evaluate_water_light(j, head, look);
        const float left = 1.0f - life;
        const float falling = smoothstep_clamped(0.0f, 0.5f, age - apex);
        const float alpha = smoothstep_clamped(0.0f, 0.03f, age) * (1.0f - smoothstep_clamped(0.82f, 1.0f, life)) *
                            (0.75f + 0.25f * ps.seed_y) * (1.0f - 0.3f * falling) *
                            (waterscreen ? 0.42f : 1.0f);
        if (alpha <= 0.0035f) continue;

        glm::vec3 col_rgb = lit * 0.34f * (0.55f + 0.45f * std::min(1.0f, left * 1.4f)) * (0.4f + 0.6f * left);
        if (compact) col_rgb *= 1.35f * (0.4f + 0.6f * (0.25f + 1.5f * fractional_part(ps.seed_y * 7.13)));
        if (film) {
            col_rgb = (lit + glm::vec3(0.32f, 0.35f, 0.38f) * (1.0f - look.night) * (env.lighting_policy.night_lamp_only ? 0.0f : 1.0f)) *
                      0.58f * (0.7f + 0.3f * left);
        }

        GpuWaterBillboard wb;
        float crown = 1.0f;
        if (compact) {
            const float crown_phase = age / std::max(0.05f, apex);
            crown = 1.25f * (1.0f + 0.25f * smoothstep_clamped(0.72f, 1.0f, crown_phase)
                    * (1.0f - smoothstep_clamped(1.05f, 1.35f, crown_phase)));
        }
        const float nozzle_fill = waterscreen ? (2.35f * (0.85f + 0.85f * life))
                                  : (film ? 1.25f - 0.25f * smoothstep_clamped(0.04f, 0.32f, age) : 1.0f);
        wb.head_size = glm::vec4(head, ps.size * nozzle_fill * (1.0f + 0.6f * life));
        wb.tail_alpha = glm::vec4(tail, alpha);
        wb.color_style = glm::vec4(col_rgb, waterscreen ? 4.0f : ps.style);
        wb.velocity_and_crown = glm::vec4(v.x * std::exp(-drag_k * age), v.y - kGravity * age,
                                          v.z * std::exp(-drag_k * age), crown);
        out_wb.push_back(wb);
    }
}

void FountainSimulation::refine_ocean_level(
    const RigState& rig, const DeviceModelLibrary& models, const NozzleScreensaver& screensaver) {
    if (sim_time_ >= 20.0 || sim_time_ < refine_ocean_at_) return;
    refine_ocean_at_ = sim_time_ + 1.0;
    ocean_level_heights_.clear();
    bool found_pose = false;
    for (const auto& jet : jets_) {
        const auto& fixture = rig.fixtures[jet.fixture_index];
        float lowest_lamp = std::numeric_limits<float>::infinity();
        const int index = fixture.model_instance_index;
        if (index >= 0 && static_cast<size_t>(index) < models.instances().size()) {
            for (const auto& lamp : models.instances()[index].world_lamps) {
                if (std::isfinite(lamp.position.y)) lowest_lamp = std::min(lowest_lamp, lamp.position.y);
            }
        }
        const bool posed = std::isfinite(lowest_lamp);
        found_pose |= posed;
        ocean_level_heights_.push_back(posed ? lowest_lamp : fixture.anchor.y + 0.26f);
    }
    if (found_pose) automatic_ocean_y_ = ocean_pool_level(ocean_level_heights_, 0.10f);
    automatic_ocean_y_ = screensaver.water_level(automatic_ocean_y_, models);
}

void FountainSimulation::step(
    double now_seconds,
    float dt_seconds,
    const RigState& rig,
    const DeviceModelLibrary& models,
    const SceneAssetManager& scene_assets,
    const NozzleScreensaver& screensaver,
    const EnvironmentState& env,
    const SampledLook& look,
    const CameraState& camera,
    bool allow_screensaver,
    const Frustum* frustum,
    float viewport_h,
    double authored_seconds) {
    const float dt = std::clamp(dt_seconds, 0.0f, 0.1f);
    if (now_seconds < last_gas_update_) reset_airburst_history();
    if (now_seconds < hist_sampled_seconds_) {
        hist_sampled_seconds_ = 0.0;
        hist_rows_ = 0;
    }
    sim_time_ += static_cast<double>(dt);

    refine_ocean_level(rig, models, screensaver);
    float resolved_water_y = has_authored_ocean_level(env.water_y) ? env.water_y : automatic_ocean_y_;
    if (!env.water_enabled) {
        // Point 5: When 默认水面 is OFF, lock water_floor_y_ & splash-contact rings to the imported model's Water surface (e.g. R294 mat 37 at +0.27m)!
        double sum_y = 0.0;
        size_t cnt_y = 0;
        for (const auto& [_, asset] : scene_assets.entries()) {
            if (!asset.visible || !asset.loaded || !asset.geometry) continue;
            for (const auto& sm : asset.render_submeshes()) {
                const auto* sov = asset.find_surface_override(sm);
                if (sov && sov->has_visible && !sov->visible) continue;
                const SurfaceSemantic sem = (sov && sov->has_semantic) ? sov->semantic : sm.semantic;
                if (sem == SurfaceSemantic::Water && sm.lod_bounds.valid()) {
                    const glm::vec3 wc = glm::vec3(asset.world_matrix * glm::vec4(sm.lod_bounds.center(), 1.0f));
                    sum_y += static_cast<double>(wc.y);
                    ++cnt_y;
                }
            }
        }
        if (cnt_y > 0) resolved_water_y = static_cast<float>(sum_y / static_cast<double>(cnt_y));
    }
    water_floor_y_ = resolved_water_y;

    const double weather_clock = std::isfinite(authored_seconds) ? authored_seconds : now_seconds;
    // The preview retains the original ambient breeze when the show has no authored wind.
    const glm::vec2 wind(sample_environment_wind(env, weather_clock, true));

    update_lamps(rig, models, scene_assets, env);

    /* Update each jet's valve, pump, origin and view admission before sampling births. */
    const glm::vec3 cam_eye = camera.eye();
    const float default_rise = 1.0f - std::pow(1.0f - 0.24f, dt * kHistoryRate);
    const float default_fall = 1.0f - std::pow(1.0f - 0.38f, dt * kHistoryRate);
    visible_jet_count_ = 0;
    culled_jet_count_ = 0;
    any_cap_moving_ = false;
    for (auto& j : jets_) {
        if (j.fixture_index >= rig.fixtures.size()) continue;
        const auto& f = rig.fixtures[j.fixture_index];
        const bool screensaver_open = allow_screensaver && !screensaver.water_allowed(j.fixture_index);
        const float demand = screensaver_open ? 0.0f : std::clamp(f.water, 0.0f, 1.0f);
        if (j.is_airburst) {
            const float cap = allow_screensaver ? screensaver.cap_open(j.fixture_index) : 0.0f;
            any_cap_moving_ |= cap != j.burst.cap_open;
            j.burst.cap_open = cap;
            const double pressure = !screensaver_open && f.authored_air_pressure >= 0.0 ? f.authored_air_pressure : demand;
            if (j.water_controls.empty() && !std::isfinite(j.water_control_value)) {
                step_airburst(j, pressure, now_seconds);
                j.level = j.burst.flow;
            }
        } else if (demand != j.level) {
            const bool authored_ramp = j.ramp_up >= 0.0f && j.ramp_down >= 0.0f;
            const float fall_tau = std::max(0.01f, j.ramp_down) / 3.0f;
            if (demand == 0.0f && (!authored_ramp || fall_tau <= 0.05f)) {
                j.level = 0.0f;
            } else {
                const bool rising = demand > j.level;
                const float tau = rising ? std::max(0.01f, j.ramp_up) / 3.0f : fall_tau;
                const float alpha = authored_ramp ? 1.0f - std::exp(-dt / tau) : (rising ? default_rise : default_fall);
                j.level += (demand - j.level) * alpha;
            }
        }
        if (j.is_vario && j.water_controls.empty() && !std::isfinite(j.water_control_value)) {
            j.open = f.water_spec.open_count_factor > 0.0f ? std::clamp(f.open, 0.0f, 1.0f) : 0.0f;
        }

        if (const auto* mi = installed_outlet(f, models)) {
            j.origin = mi->world_outlet_pos;
            j.dir = mi->world_outlet_dir;
            j.slot_axis = mi->world_slot_axis;
            if (j.is_phoenix && !mi->world_outlets.empty()) j.multi_outlets = mi->world_outlets;
        } else {
            j.origin = f.effective_anchor() + glm::vec3(0.0f, 0.26f, 0.0f);
            j.dir = f.dir;
            j.slot_axis = glm::vec3(0.0f);
        }
        if (j.is_slot) j.origin.y -= 0.12f;

        /* Conservative 6-plane frustum culling (generous safety margin: 0 pop-in, 0 loss inside view)
           + visually lossless sub-pixel-only LOD (< 2px projected diameter)! */
        if (frustum) {
            const glm::vec3 mid = j.origin + j.dir * (j.height * 0.55f);
            const float safe_r = j.height * 0.85f + 2.5f;
            j.frustum_visible = frustum->intersects_sphere(mid, safe_r);
            if (j.frustum_visible) {
                ++visible_jet_count_;
                const float px = projected_screen_pixels(mid, std::max(0.15f, j.width * 1.5f), cam_eye, camera.vertical_fov_radians, viewport_h);
                j.lod_stride = (px < 2.0f) ? 2u : 1u; /* 100% full density for all visible jets >= 2px! */
            } else {
                ++culled_jet_count_;
                j.lod_stride = 1u;
            }
        } else {
            j.frustum_visible = true;
            j.lod_stride = 1u;
            ++visible_jet_count_;
        }

    }

    /* A launch is committed only on its 30 Hz wall-clock boundary. */
    const double history_step = 1.0 / kHistoryRate;
    if (hist_sampled_seconds_ != 0.0 && now_seconds - hist_sampled_seconds_ > period_) {
        hist_sampled_seconds_ = now_seconds - history_step;
    }
    while (now_seconds - hist_sampled_seconds_ >= history_step) {
        hist_sampled_seconds_ = hist_sampled_seconds_ == 0.0 ? now_seconds : hist_sampled_seconds_ + history_step;
        hist_head_ = (hist_head_ + 1u) % hist_len_;
        hist_rows_ = std::min(hist_rows_ + 1u, hist_len_);
        wind_integral_ += wind * static_cast<float>(history_step);
        if (gpu_particles_) gpu_wind_history_.step(hist_head_, wind);
        if (!wind_hist_.empty()) {
            wind_hist_[hist_head_] = wind_integral_;
        }
        for (auto& j : jets_) {
            if (!j.water_controls.empty()) {
                sample_timed_control(j, hist_sampled_seconds_, !allow_screensaver || screensaver.water_allowed(j.fixture_index));
            }
            const bool authored_burst = j.is_airburst && has_authored_airburst(j.burst);
            float level = j.level;
            if (j.is_airburst) {
                level = authored_burst ? authored_level_at(j.burst, hist_sampled_seconds_, false)
                                       : legacy_burst_level_at(j.burst, hist_sampled_seconds_);
            }
            const float open_vel = j.is_vario ? glm::mix(1.0f, j.open_vel_factor, j.open) : 1.0f;
            const float v0 = (authored_burst || level > 0.003f) ? std::sqrt(2.0f * kGravity * j.height * level) * open_vel : 0.0f;
            const float eff_spread = j.is_vario ? glm::mix(j.spread, j.open_spread_max, j.open) : j.spread;
            const float signed_spread = j.is_slot ? -std::abs(eff_spread) : std::abs(eff_spread);
            if (v0 >= 0.05f) j.last_birth_seconds = hist_sampled_seconds_;
            j.vel_speed_hist[hist_head_] = glm::vec4(j.dir, v0);
            j.origin_spread_hist[hist_head_] = glm::vec4(j.origin, signed_spread);
            j.slot_hist[hist_head_] = j.slot_axis;
        }
    }
    hist_accum_ = std::clamp((now_seconds - hist_sampled_seconds_) * kHistoryRate, 0.0, 1.0);
    for (auto& j : jets_) {
        if (!(j.is_airburst || j.is_vario) || (j.water_controls.empty() && !std::isfinite(j.water_control_value))) continue;
        const bool water_allowed = !allow_screensaver || screensaver.water_allowed(j.fixture_index);
        sample_timed_control(j, now_seconds, water_allowed);
        if (j.next_water_control != 0) {
            j.water_controls.erase(j.water_controls.begin(), j.water_controls.begin() + j.next_water_control);
            j.next_water_control = 0;
        }
        if (j.is_airburst && std::isfinite(j.water_control_value)) {
            step_airburst(j, water_allowed ? j.water_control_value : 0.0, now_seconds, true);
            j.level = j.burst.flow;
        }
    }

    /* Build GPU stretched-billboard water particles & continuous core streams */
    water_billboards_.clear();
    water_billboards_.reserve(seeds_.size() + visible_jet_count_ * 18);

    const float t_norm = static_cast<float>(std::fmod(std::max(0.0, now_seconds), static_cast<double>(period_)) / static_cast<double>(period_));
    constexpr float drag_k = 0.12f;
    const bool graphic_water = env.render_mode == 1;
    const float graphic_time = graphic_water ? static_cast<float>(std::remainder(now_seconds * 1.8, 6.28318530718)) : 0.0f;

    /* Continuous streams read the same committed launches as the droplets. */
    for (const auto& j : jets_) {
        if (!j.frustum_visible || j.is_slot || j.is_airburst || j.is_numeric) continue;
        const float flight = 2.0f * std::sqrt(2.0f * j.height / kGravity) + 0.4f;
        if (now_seconds - j.last_birth_seconds > flight + 1.0 / kHistoryRate) continue;
        const int segs = jets_.size() >= 1000 && j.role == "curtain" ? 12 : 40;
        const int rays = j.is_phoenix ? static_cast<int>(std::min<size_t>(j.multi_outlets.size(), 9u))
                                      : (j.is_vario ? 7 : 1);
        for (int r = 0; r < rays; ++r) {
            const bool graphic_branch = j.is_vario && !j.is_phoenix && r > 0;
            const float graphic_phase = static_cast<float>((j.fixture_index * 17u + static_cast<size_t>(r) * 11u) % 37u)
                                        * (6.2831853f / 37.0f);
            for (int s = 0; s < segs; ++s) {
                const float u0 = static_cast<float>(s) / static_cast<float>(segs);
                const float u1 = static_cast<float>(s + 1) / static_cast<float>(segs);
                const float age0 = u0 * flight;
                const float age1 = u1 * flight;
                const float birth_lag = std::max(0.0f, age0 * kHistoryRate - static_cast<float>(hist_accum_));
                const uint32_t lag = static_cast<uint32_t>(std::ceil(birth_lag));
                if (lag >= hist_len_) continue;
                const uint32_t col = (hist_head_ + hist_len_ - (lag % hist_len_)) % hist_len_;
                glm::vec4 vh = j.vel_speed_hist[col];
                if (vh.w < 0.05f) continue;
                glm::vec4 oh = j.origin_spread_hist[col];
                const uint32_t newer = (col + 1) % hist_len_;
                const float blend = static_cast<float>(lag) - birth_lag;
                if (blend > 0.0f && j.vel_speed_hist[newer].w >= 0.05f) {
                    vh = glm::mix(vh, j.vel_speed_hist[newer], blend);
                    oh = glm::mix(oh, j.origin_spread_hist[newer], blend);
                }
                glm::vec3 orig = glm::vec3(oh);
                glm::vec3 d = glm::vec3(vh);
                if (glm::dot(d, d) > 1e-8f) d = glm::normalize(d);
                float ray_alpha = 1.0f;
                if (j.is_phoenix && !j.multi_outlets.empty()) {
                    orig = j.multi_outlets[static_cast<size_t>(r) % j.multi_outlets.size()].pos;
                    d = j.multi_outlets[static_cast<size_t>(r) % j.multi_outlets.size()].dir;
                } else if (r > 0) {
                    ray_alpha = 0.8f * smoothstep_clamped(0.14f, 0.32f, oh.w);
                } else if (oh.w > 0.0f) {
                    ray_alpha = 1.0f - 0.7f * smoothstep_clamped(0.15f, 0.45f, oh.w);
                }
                if (ray_alpha <= 0.004f) continue;
                glm::vec3 v = d * vh.w;
                if (!j.is_phoenix && r > 0) {
                    const glm::vec3 t1 = glm::normalize(std::abs(d.y) < 0.95f ? glm::cross(d, glm::vec3(0, 1, 0)) : glm::cross(d, glm::vec3(1, 0, 0)));
                    const glm::vec3 t2 = glm::cross(d, t1);
                    const float az = static_cast<float>(r) * 1.0471976f;
                    v += (std::cos(az) * t1 + std::sin(az) * t2) * vh.w * std::abs(oh.w) * 1.15f;
                }
                auto eval_pos = [&](float t) {
                    const float drift = (1.0f - std::exp(-drag_k * t)) / drag_k;
                    return orig + glm::vec3(v.x * drift + wind.x * t * 0.35f,
                                            v.y * t - 0.5f * kGravity * t * t,
                                            v.z * drift + wind.y * t * 0.35f);
                };
                glm::vec3 p0 = eval_pos(age0);
                glm::vec3 p1 = eval_pos(age1);
                if (p0.y <= jet_floor_y_ && p1.y <= jet_floor_y_) continue;
                p0.y = std::max(p0.y, jet_floor_y_);
                p1.y = std::max(p1.y, jet_floor_y_);
                const float apex = std::max(0.0f, v.y) / kGravity;
                const float breakup = smoothstep_clamped(0.0f, 0.7f, age0 - apex);
                const float a = smoothstep_clamped(0.0f, 0.03f, age0) * (1.0f - 0.8f * breakup) *
                                (1.0f - smoothstep_clamped(0.85f, 1.0f, u0)) * ray_alpha;
                if (a <= 0.004f) continue;

                GpuWaterBillboard wb;
                const float width = j.width * 1.8f * (r == 0 ? 1.0f : 0.55f) * (1.0f + 0.5f * u0);
                wb.head_size = glm::vec4(p1, width);
                wb.tail_alpha = glm::vec4(p0, a);
                wb.color_style = glm::vec4(evaluate_water_light(j, p0, look) * 0.3f, 3.0f);
                float graphic_density = 1.0f;
                if (graphic_water) {
                    const float cohesion = 1.0f - smoothstep_clamped(0.08f, 0.64f, age0 - apex);
                    const float wave = 0.5f + 0.5f * std::sin(graphic_time + graphic_phase - age0 * 4.1f);
                    const float opacity = graphic_branch ? glm::mix(0.34f, 0.79f, wave) : glm::mix(0.81f, 1.0f, wave);
                    // Only real stream ribbons carry this density in the otherwise unused crown component.
                    graphic_density = -opacity * glm::mix(0.36f, 1.0f, cohesion);
                }
                wb.velocity_and_crown = glm::vec4(v.x * std::exp(-drag_k * age0), v.y - kGravity * age0,
                                                   v.z * std::exp(-drag_k * age0), graphic_density);
                water_billboards_.push_back(wb);
            }
        }
    }

    if (gpu_particles_) {
        prepare_water_particle_frame(now_seconds, wind);
    } else if (visible_jet_count_ >= 128 && seeds_.size() >= 12000) {
        ensure_workers();
        {
            std::lock_guard<std::mutex> lk(pool_mu_);
            job_t_norm_ = t_norm;
            job_wind_ = wind;
            job_env_ = &env;
            job_look_ = &look;
            pool_pending_ = static_cast<uint32_t>(workers_.size());
            ++pool_gen_;
        }
        pool_cv_.notify_all();
        {
            std::unique_lock<std::mutex> lk(pool_mu_);
            pool_done_cv_.wait(lk, [&]() { return pool_pending_ == 0u; });
        }
        size_t add_wb = 0;
        for (const auto& ctx : worker_ctx_) add_wb += ctx.billboards.size();
        const size_t base_sz = water_billboards_.size();
        water_billboards_.resize(base_sz + add_wb);
        size_t dst = base_sz;
        for (const auto& ctx : worker_ctx_) {
            if (!ctx.billboards.empty()) {
                std::memcpy(water_billboards_.data() + dst, ctx.billboards.data(), ctx.billboards.size() * sizeof(GpuWaterBillboard));
                dst += ctx.billboards.size();
            }
        }
    } else {
        evaluate_seed_range(0, seeds_.size(), t_norm, wind, env, look, water_billboards_);
    }

    float custom_pool_y = water_floor_y_;
    const bool has_custom_pool = scene_assets.has_water_surface(&custom_pool_y);
    const float contact_y = env.water_enabled ? water_floor_y_ : custom_pool_y;
    if (env.contact_splash && (env.water_enabled || has_custom_pool)) {
        evaluate_water_contacts(jets_, hist_head_, static_cast<float>(std::clamp(hist_accum_, 0.0, 1.0)),
                                contact_y, wind, water_contacts_);
    } else {
        water_contacts_.clear();
    }

    fx_particles_.clear();
    const glm::vec3 mist_color = glm::min(look.ambient * 1.6f + look.key_radiance * 0.12f + look.sky_lower * 0.25f,
                                         glm::vec3(1.1f));
    step_fx_emitters(now_seconds, dt, rig, wind, mist_color, false);
    alpha_fx_count_ = static_cast<uint32_t>(fx_particles_.size());
    step_air_shooter_fx(now_seconds, wind, look);
    for (auto& jet : jets_) jet.burst.replayed_segments.clear();
    gas_fx_count_ = static_cast<uint32_t>(fx_particles_.size()) - alpha_fx_count_;
    if (!flame_emitters_.empty()) {
        const glm::vec2 environment_wind(sample_environment_wind(env, weather_clock));
        step_fx_emitters(now_seconds, dt, rig, environment_wind, glm::vec3(0.0f), true);
    }
    additive_fx_count_ = static_cast<uint32_t>(fx_particles_.size()) - alpha_fx_count_ - gas_fx_count_;
}

bool FountainSimulation::is_animating() const {
    if (!water_billboards_.empty() || !water_particles_.draws.empty() || !fx_particles_.empty() || !gas_puffs_.empty()) return true;
    for (const auto& j : jets_) {
        if (!j.water_controls.empty()) return true;
        if (j.level > 0.01f) return true;
        if (j.is_airburst && (j.burst.air_level > 0.01f || (j.burst.cap_open > 0.01f && j.burst.cap_open < 0.99f))) return true;
    }
    return !water_contacts_.empty();
}

} // namespace e3d::dx12
