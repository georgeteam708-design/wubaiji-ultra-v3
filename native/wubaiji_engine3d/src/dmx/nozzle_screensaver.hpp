#pragma once

#include "dmx/rig_decoder.hpp"

#include <cstdint>
#include <string>
#include <vector>

namespace e3d::dx12 {

class DeviceModelLibrary;

struct ScreensaverJoint {
    int node_id = -1;
    std::string source;
    float sign = 1.0f;
    float command = 0.0f;
};

/* Bind the idle presentation to the installed model nodes. */
struct ScreensaverEntry {
    size_t fixture_index = 0;
    size_t model_index = 0;
    bool is_airburst = false;
    bool pose_bound = false;
    double progress = 1.0; /* 1.0 = parked under water, 0.0 = home upright */
    double phase_begin = -1.0;
    double phase_start_progress = 1.0;
    float delay_seconds = 0.0f;
    bool parked = true;
    bool ready = false;
    ScreensaverJoint primary;
    ScreensaverJoint secondary;
    std::vector<ScreensaverJoint> other_joints;
    glm::vec3 pivot_bind{0.0f};
    float upright_outlet_y = 0.26f;
};

class NozzleScreensaver {
public:
    static constexpr float kIdleSeconds = 10.0f;
    static constexpr float kParkDeg = 120.0f;
    static constexpr float kHeadClearM = 0.20f;
    static constexpr float kHeroDuration = 3.2f;
    static constexpr float kCapDuration = 1.8f;
    static constexpr float kOpenGraceSeconds = 5.0f;
    static constexpr float kFirstFrameGraceSeconds = 3.0f;
    static constexpr float kWakeSpreadSeconds = 2.4f;
    static constexpr float kParkSpreadSeconds = 3.0f;

    void reset(const RigState& rig, const DeviceModelLibrary& models);
    void poke(double now_seconds, const char* source = "input");
    void set_show_idle(bool idle, double now_seconds);
    void update(double now_seconds, RigState& rig);
    double next_update_seconds() const;

    /* Compute hero half-circle overridden joint angle (radians) for a fixture joint. */
    float override_joint_rad(size_t fixture_index, int node_id, float followed_rad, float decoded_rad) const;

    /* Returns true only if the fixture is fully home and allowed to emit water. */
    bool water_allowed(size_t fixture_index) const;
    float cap_open(size_t fixture_index) const;

    /* Compute auto water level clearing folded heads (matches nozzle_screensaver.js waterLevel). */
    float water_level(float base_level, const DeviceModelLibrary& models) const;

    bool is_parked() const { return parked_; }
    bool any_animating() const;
    size_t head_count() const { return head_count_; }
    size_t heads_home_count() const;
    size_t shooter_count() const { return shooter_count_; }
    size_t cap_count() const { return entries_.size() - head_count_; }
    size_t caps_seated_count() const;
    double last_activity() const { return last_activity_; }

private:
    std::vector<ScreensaverEntry> entries_;
    std::vector<int> fixture_to_entry_;
    size_t head_count_ = 0;
    size_t shooter_count_ = 0;
    double created_at_ = -1.0;
    double first_frame_at_ = -1.0;
    double last_activity_ = -1e9;
    double switched_at_ = -1e9;
    bool parked_ = true;
    bool show_active_ = false;
    bool changed_ = false;
    uint32_t rng_state_ = 0x9E3779B9u;

    float next_random_01();
};

} // namespace e3d::dx12
