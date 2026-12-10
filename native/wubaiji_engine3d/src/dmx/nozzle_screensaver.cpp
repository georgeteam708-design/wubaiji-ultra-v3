#include "dmx/nozzle_screensaver.hpp"
#include "scene/model_loader.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <string_view>

namespace e3d::dx12 {
namespace {

float smootherstep(float t) {
    t = std::clamp(t, 0.0f, 1.0f);
    return t * t * t * (t * (t * 6.0f - 15.0f) + 10.0f);
}

ScreensaverJoint bind_joint(const ModelInstanceRuntime& instance, const FixtureRuntime& fixture,
                            const ModelNodeDef& node) {
    ScreensaverJoint result;
    result.node_id = node.id;
    const auto binding = std::find_if(instance.joints.begin(), instance.joints.end(), [&](const ModelJointBinding& row) {
        return row.rig_semantic == node.semantic;
    });
    if (binding == instance.joints.end()) return result;
    result.source = binding->source_semantic;
    const auto joint = std::find_if(fixture.joints.begin(), fixture.joints.end(), [&](const JointSpec& row) {
        return row.kind == result.source;
    });
    result.sign = joint != fixture.joints.end() && joint->depence_axis ? 1.0f : binding->sign;
    return result;
}

float read_command(const FixtureRuntime& fixture, const ScreensaverJoint& joint) {
    if (joint.source.empty()) return 0.0f;
    const auto angle = fixture.target_angles_rad.find(joint.source);
    return angle == fixture.target_angles_rad.end() ? 0.0f : angle->second * joint.sign;
}

double progress_at(const ScreensaverEntry& entry, double now) {
    if (entry.phase_begin < 0.0) return entry.progress;
    const double duration = entry.is_airburst ? NozzleScreensaver::kCapDuration : NozzleScreensaver::kHeroDuration;
    const double fraction = std::max(0.0, now - entry.phase_begin) / duration;
    return std::clamp(entry.phase_start_progress + (entry.parked ? fraction : -fraction), 0.0, 1.0);
}

void update_commands(ScreensaverEntry& entry, const FixtureRuntime& fixture) {
    entry.primary.command = read_command(fixture, entry.primary);
    entry.secondary.command = read_command(fixture, entry.secondary);
    for (auto& joint : entry.other_joints) joint.command = read_command(fixture, joint);
}

void resume_motor_follow(FixtureRuntime& fixture, const ScreensaverEntry& entry) {
    const auto resume = [&](const ScreensaverJoint& joint) {
        if (joint.source.empty()) return;
        // At the end of the arc, the last sampled command is its presented
        // endpoint. Feed that visual angle to the normal motor integrator.
        fixture.current_angles_rad[joint.source] = joint.command * joint.sign;
        fixture.has_active_motor_transition = true;
    };
    resume(entry.primary);
    resume(entry.secondary);
    for (const auto& joint : entry.other_joints) resume(joint);
}

} // namespace

float NozzleScreensaver::next_random_01() {
    uint32_t x = rng_state_;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    rng_state_ = x ? x : 1u;
    return static_cast<float>(rng_state_ & 0x00FFFFFFu) * (1.0f / 16777216.0f);
}

void NozzleScreensaver::reset(const RigState& rig, const DeviceModelLibrary& models) {
    entries_.clear();
    fixture_to_entry_.assign(rig.fixtures.size(), -1);
    head_count_ = 0;
    shooter_count_ = 0;
    created_at_ = -1.0;
    first_frame_at_ = -1.0;
    last_activity_ = -1e9;
    switched_at_ = -1e9;
    parked_ = true;
    changed_ = false;

    const auto& instances = models.instances();
    for (size_t model_index = 0; model_index < instances.size(); ++model_index) {
        const auto& instance = instances[model_index];
        if (!instance.asset || instance.fixture_index >= rig.fixtures.size()) continue;
        const size_t fixture_index = instance.fixture_index;
        const auto& f = rig.fixtures[fixture_index];
        if (!f.water_spec.valid || (f.water_spec.role == "mist" && f.water_spec.mist_fx.valid)) continue;
        if (f.water_spec.role == "airburst") {
            ++shooter_count_;
            if (!instance.asset->airburst_cap.valid) continue;
            ScreensaverEntry e;
            e.fixture_index = fixture_index;
            e.is_airburst = true;
            fixture_to_entry_[fixture_index] = static_cast<int>(entries_.size());
            entries_.push_back(std::move(e));
            continue;
        }

        /* Select the loaded revolute nodes in asset order, as in headJoints(). */
        const auto& nodes = instance.asset->nodes_topo;
        const auto primary = std::find_if(nodes.begin(), nodes.end(), [](const ModelNodeDef& node) {
            return node.kind == "revolute" && std::abs(node.axis.y) < 0.5f;
        });
        if (primary == nodes.end()) continue;
        auto secondary = std::find_if(nodes.begin(), nodes.end(), [&](const ModelNodeDef& node) {
            return node.id != primary->id && node.kind == "revolute" && std::abs(node.axis.y) < 0.5f;
        });
        if (secondary == nodes.end()) {
            secondary = std::find_if(nodes.begin(), nodes.end(), [&](const ModelNodeDef& node) {
                return node.id != primary->id && node.kind == "revolute";
            });
        }

        ScreensaverEntry e;
        e.fixture_index = fixture_index;
        e.model_index = model_index;
        e.pose_bound = !instance.joints.empty();
        e.primary = bind_joint(instance, f, *primary);
        if (secondary != nodes.end()) {
            e.secondary = bind_joint(instance, f, *secondary);
        }
        for (const auto& node : nodes) {
            if (node.kind == "revolute" && node.id != e.primary.node_id && node.id != e.secondary.node_id) {
                auto joint = bind_joint(instance, f, node);
                if (!joint.source.empty()) e.other_joints.push_back(std::move(joint));
            }
        }
        update_commands(e, f);
        e.pivot_bind = primary->pivot;
        const auto& outlet = instance.asset->outlet;
        e.upright_outlet_y = outlet.valid ? (instance.base_matrix * glm::vec4(outlet.position_bind, 1.0f)).y
                                         : f.anchor.y + 0.26f;
        fixture_to_entry_[fixture_index] = static_cast<int>(entries_.size());
        entries_.push_back(std::move(e));
        ++head_count_;
    }
}

void NozzleScreensaver::poke(double now_seconds, const char* source) {
    if (created_at_ < 0.0) created_at_ = now_seconds;
    const std::string_view trigger = source ? source : "";
    if (trigger == "camera" && (now_seconds - created_at_) < kOpenGraceSeconds) {
        return;
    }
    if (trigger == "frame") {
        if (first_frame_at_ < 0.0) first_frame_at_ = now_seconds;
        if ((now_seconds - first_frame_at_) < kFirstFrameGraceSeconds) return;
    }
    last_activity_ = now_seconds;
}

void NozzleScreensaver::set_show_idle(bool idle, double now_seconds) {
    show_active_ = !idle;
    if (show_active_) {
        poke(now_seconds, "frame");
    }
}

void NozzleScreensaver::update(double now_seconds, RigState& rig) {
    if (created_at_ < 0.0) created_at_ = now_seconds;
    if (show_active_) poke(now_seconds, "frame");
    changed_ = false;
    for (auto& e : entries_) {
        const double delay_end = switched_at_ + e.delay_seconds;
        const bool was_ready = e.ready;
        const double before = e.progress;
        if (e.parked != parked_ && now_seconds >= delay_end) {
            e.phase_start_progress = progress_at(e, delay_end);
            e.phase_begin = delay_end;
            e.parked = parked_;
            e.ready = false;
        }
        e.progress = progress_at(e, now_seconds);
        e.ready = !e.parked && e.progress == 0.0;
        const bool row_changed = e.progress != before || e.ready != was_ready;
        changed_ |= row_changed;
        if (!e.is_airburst && e.fixture_index < rig.fixtures.size()) {
            auto& f = rig.fixtures[e.fixture_index];
            if (e.ready && !was_ready) resume_motor_follow(f, e);
            if (e.progress > 0.0) update_commands(e, f);
            if (row_changed && e.pose_bound) f.pose_dirty = true;
        }
    }

    const bool want_parked = (now_seconds - last_activity_) > kIdleSeconds;
    if (want_parked == parked_) return;
    parked_ = want_parked;
    switched_at_ = now_seconds;
    const float spread = parked_ ? kParkSpreadSeconds : kWakeSpreadSeconds;
    for (auto& e : entries_) e.delay_seconds = next_random_01() * spread;
}

double NozzleScreensaver::next_update_seconds() const {
    double next = std::numeric_limits<double>::infinity();
    if (!parked_ && !show_active_) next = std::nextafter(last_activity_ + kIdleSeconds, next);
    if (parked_ && show_active_ && first_frame_at_ >= 0.0) {
        next = first_frame_at_ + kFirstFrameGraceSeconds;
    }
    for (const auto& e : entries_) {
        if (parked_ != e.parked) next = std::min(next, switched_at_ + e.delay_seconds);
    }
    return next;
}

float NozzleScreensaver::override_joint_rad(size_t fixture_index, int node_id, float followed_rad, float decoded_rad) const {
    if (fixture_index >= fixture_to_entry_.size()) return followed_rad;
    const int idx = fixture_to_entry_[fixture_index];
    if (idx < 0) return followed_rad;
    const auto& e = entries_[static_cast<size_t>(idx)];
    if (e.is_airburst || e.progress <= 0.0f) return followed_rad;
    const float s = smootherstep(static_cast<float>(e.progress));
    const float arc = std::sin(kPi * s);
    const float along = 0.5f * (1.0f - std::cos(kPi * s));
    const float d0 = kParkDeg * kDegToRad - e.primary.command;
    const float d1 = -e.secondary.command;
    if (node_id == e.primary.node_id) {
        return e.primary.command + d0 * along - 0.5f * d1 * arc;
    }
    if (node_id == e.secondary.node_id) {
        return e.secondary.command + d1 * along + 0.5f * d0 * arc;
    }
    return decoded_rad * (1.0f - s);
}

bool NozzleScreensaver::water_allowed(size_t fixture_index) const {
    if (fixture_index >= fixture_to_entry_.size()) return true;
    const int idx = fixture_to_entry_[fixture_index];
    if (idx < 0) return true;
    return entries_[static_cast<size_t>(idx)].ready;
}

float NozzleScreensaver::cap_open(size_t fixture_index) const {
    if (fixture_index >= fixture_to_entry_.size()) return 0.0f;
    const int index = fixture_to_entry_[fixture_index];
    if (index < 0) return 0.0f;
    const auto& entry = entries_[static_cast<size_t>(index)];
    return entry.is_airburst ? static_cast<float>(entry.progress) : 0.0f;
}

float NozzleScreensaver::water_level(float base_level, const DeviceModelLibrary& models) const {
    std::vector<float> pivots;
    std::vector<float> outlets;
    pivots.reserve(head_count_);
    outlets.reserve(head_count_);
    for (const auto& e : entries_) {
        if (!e.is_airburst && e.model_index < models.instances().size()) {
            const auto& instance = models.instances()[e.model_index];
            pivots.push_back((instance.base_matrix * glm::vec4(e.pivot_bind, 1.0f)).y);
            outlets.push_back(e.upright_outlet_y);
        }
    }
    if (pivots.empty()) return base_level;
    std::sort(pivots.begin(), pivots.end());
    std::sort(outlets.begin(), outlets.end());
    const float med_pivot = pivots[pivots.size() / 2];
    const float med_outlet = outlets[outlets.size() / 2];
    return std::min(med_outlet - 0.15f, std::max(base_level, med_pivot + kHeadClearM));
}

bool NozzleScreensaver::any_animating() const {
    if (changed_) return true;
    for (const auto& e : entries_) {
        if (e.parked ? e.progress < 1.0 : e.progress > 0.0) return true;
    }
    return false;
}

size_t NozzleScreensaver::heads_home_count() const {
    size_t n = 0;
    for (const auto& e : entries_) if (!e.is_airburst && e.ready) ++n;
    return n;
}

size_t NozzleScreensaver::caps_seated_count() const {
    size_t n = 0;
    for (const auto& e : entries_) if (e.is_airburst && e.ready) ++n;
    return n;
}

} // namespace e3d::dx12
