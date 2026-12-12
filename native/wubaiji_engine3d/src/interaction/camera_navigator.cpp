#include "interaction/camera_navigator.hpp"

#include <algorithm>
#include <cmath>

namespace e3d::dx12 {
namespace {

float ease_exp(float dt, float tau) {
    return 1.0f - std::exp(-std::max(0.0f, dt) / std::max(1e-5f, tau));
}

glm::vec3 rotate_axis(const glm::vec3& v, const glm::vec3& axis, float radians) {
    return glm::vec3(glm::rotate(glm::mat4(1.0f), radians, axis) * glm::vec4(v, 0.0f));
}

} // namespace

void CameraNavigator::cancel() {
    has_orbit_ = false;
    drag_pivot_.reset();
    orbit_yaw_ = 0.0f;
    orbit_pitch_ = 0.0f;
    pan_pending_ = glm::vec3(0.0f);
    has_dolly_ = false;
    dolly_log_ = 0.0f;
    has_goal_ = false;
    walk_keys_mask_ = 0u;
}

void CameraNavigator::set_camera(const CameraState& s) {
    cancel();
    CameraState safe = state;
    if (std::isfinite(s.target.x) && std::isfinite(s.target.y) && std::isfinite(s.target.z)) {
        safe.target = s.target;
    }
    if (std::isfinite(s.distance)) safe.distance = std::clamp(s.distance, kMinDistance, kMaxDistance);
    if (std::isfinite(s.yaw_radians)) safe.yaw_radians = s.yaw_radians;
    if (std::isfinite(s.pitch_radians)) safe.pitch_radians = std::clamp(s.pitch_radians, -kPitchLimit, kPitchLimit);
    if (std::isfinite(s.roll_radians)) safe.roll_radians = std::clamp(s.roll_radians, -kPi, kPi);
    if (std::isfinite(s.vertical_fov_radians)) {
        safe.vertical_fov_radians = std::clamp(s.vertical_fov_radians, 0.05f, kPi - 0.05f);
    }
    if (std::isfinite(s.near_plane)) safe.near_plane = std::clamp(s.near_plane, 1e-4f, 100.0f);
    if (std::isfinite(s.far_plane)) safe.far_plane = std::clamp(s.far_plane, safe.near_plane + 1.0f, 100000.0f);
    state = safe;
}

void CameraNavigator::set_camera_from_json(const nlohmann::json& j) {
    if (!j.is_object()) return;
    CameraState next = state;
    if (j.contains("target") && j["target"].is_array() && j["target"].size() >= 3 &&
        j["target"][0].is_number() && j["target"][1].is_number() && j["target"][2].is_number()) {
        const glm::vec3 t(j["target"][0].get<float>(), j["target"][1].get<float>(), j["target"][2].get<float>());
        if (std::isfinite(t.x) && std::isfinite(t.y) && std::isfinite(t.z)) next.target = t;
    }
    if (j.contains("distance") && j["distance"].is_number()) next.distance = j["distance"].get<float>();
    if (j.contains("yaw_radians") && j["yaw_radians"].is_number()) next.yaw_radians = j["yaw_radians"].get<float>();
    if (j.contains("pitch_radians") && j["pitch_radians"].is_number()) next.pitch_radians = j["pitch_radians"].get<float>();
    if (j.contains("roll_radians") && j["roll_radians"].is_number()) next.roll_radians = j["roll_radians"].get<float>();
    else if (j.contains("roll_deg") && j["roll_deg"].is_number()) next.roll_radians = j["roll_deg"].get<float>() * kDegToRad;
    if (j.contains("vertical_fov_radians") && j["vertical_fov_radians"].is_number()) next.vertical_fov_radians = j["vertical_fov_radians"].get<float>();
    if (j.contains("near_plane") && j["near_plane"].is_number()) next.near_plane = j["near_plane"].get<float>();
    if (j.contains("far_plane") && j["far_plane"].is_number()) next.far_plane = j["far_plane"].get<float>();
    set_camera(next);
}

nlohmann::json CameraNavigator::camera_to_json() const {
    nlohmann::json j{
        {"target", {state.target.x, state.target.y, state.target.z}},
        {"distance", state.distance},
        {"yaw_radians", state.yaw_radians},
        {"pitch_radians", state.pitch_radians},
        {"vertical_fov_radians", state.vertical_fov_radians},
        {"near_plane", state.near_plane},
        {"far_plane", state.far_plane},
    };
    if (std::abs(state.roll_radians) > 1e-6f) {
        j["roll_radians"] = state.roll_radians;
    }
    return j;
}

void CameraNavigator::set_bookmarks_from_json(const nlohmann::json& j) {
    bookmarks.clear();
    if (!j.is_object()) return;
    for (auto it = j.begin(); it != j.end(); ++it) {
        if (!it.value().is_object()) continue;
        CameraNavigator tmp;
        tmp.set_camera_from_json(it.value());
        bookmarks[it.key()] = tmp.state;
    }
}

bool CameraNavigator::recall_bookmark(const std::string& key) {
    auto it = bookmarks.find(key);
    if (it == bookmarks.end()) return false;
    authored_ = true;
    move_to({it->second.target, it->second.distance, it->second.yaw_radians, it->second.pitch_radians, it->second.roll_radians});
    return true;
}

CameraState CameraNavigator::store_bookmark(const std::string& key) {
    bookmarks[key] = state;
    return state;
}

float CameraNavigator::depth_of(const CameraState& view, const glm::vec3& point) {
    return glm::dot(point - view.eye(), -view.direction());
}

void CameraNavigator::set_eye(CameraState& view, const glm::vec3& eye_pos) {
    view.target = eye_pos - view.direction() * view.distance;
}

void CameraNavigator::anchor(CameraState& view, const glm::vec3& point) {
    const float d = depth_of(view, point);
    if (!(d > kMinDistance)) return;
    const glm::vec3 pos = view.eye();
    view.distance = std::min(kMaxDistance, d);
    set_eye(view, pos);
}

void CameraNavigator::orbit_about(
    CameraState& view,
    const std::optional<glm::vec3>& pivot,
    float d_yaw,
    float d_pitch,
    float* applied_dp) {
    if (!std::isfinite(d_yaw) || !std::isfinite(d_pitch)) {
        if (applied_dp) *applied_dp = 0.0f;
        return;
    }
    const float next_pitch = std::clamp(view.pitch_radians + d_pitch, -kPitchLimit, kPitchLimit);
    const float dp = next_pitch - view.pitch_radians;
    glm::vec3 pos = view.eye();
    view.yaw_radians += d_yaw;
    view.pitch_radians = next_pitch;
    if (pivot.has_value()) {
        // Orbit around temporary drag_pivot_ WITHOUT hijacking view.distance via anchor()!
        glm::vec3 off = pos - *pivot;
        off = rotate_axis(off, glm::vec3(0.0f, 1.0f, 0.0f), d_yaw);
        off = rotate_axis(off, view.right(), -dp);
        pos = *pivot + off;
    }
    set_eye(view, pos);
    if (applied_dp) *applied_dp = dp;
}

void CameraNavigator::dolly_about(CameraState& view, const glm::vec3& point, float scale) {
    if (!std::isfinite(scale) || scale <= 0.0f) return;
    const float prev_dist = std::max(kMinDistance, view.distance);
    const float next_dist = std::clamp(prev_dist * scale, kMinDistance, kMaxDistance);
    const float ratio = next_dist / prev_dist;
    // Scale eye offset from temporary cursor point WITHOUT rewriting view.distance onto arbitrary background hit!
    const glm::vec3 eye_pos = point + (view.eye() - point) * ratio;
    view.distance = next_dist;
    set_eye(view, eye_pos);
}

glm::vec3 CameraNavigator::pan_vector(const CameraState& view, float dx, float dy, float depth, float client_height) {
    const float per_px = 2.0f * std::max(depth, kMinDistance) * std::tan(view.vertical_fov_radians * 0.5f) /
                         std::max(1.0f, client_height);
    return view.right() * (-dx * per_px) + view.upward() * (dy * per_px);
}

void CameraNavigator::add_orbit(std::optional<glm::vec3> pivot, float d_yaw, float d_pitch) {
    has_goal_ = false;
    if (has_orbit_ && drag_pivot_ != pivot) flush_orbit();
    has_orbit_ = true;
    drag_pivot_ = pivot;
    orbit_yaw_ += d_yaw;
    orbit_pitch_ += d_pitch;
}

void CameraNavigator::add_pan(const glm::vec3& delta) {
    has_goal_ = false;
    pan_pending_ += delta;
}

void CameraNavigator::add_dolly(const glm::vec3& point, float log_scale) {
    has_goal_ = false;
    has_dolly_ = true;
    dolly_point_ = point;
    dolly_log_ += log_scale;
}

void CameraNavigator::move_to(const CameraGoal& goal) {
    has_orbit_ = false;
    has_dolly_ = false;
    pan_pending_ = glm::vec3(0.0f);
    float yaw = goal.yaw;
    while (yaw - state.yaw_radians > kPi) yaw -= 2.0f * kPi;
    while (yaw - state.yaw_radians < -kPi) yaw += 2.0f * kPi;
    goal_.target = goal.target;
    goal_.distance = std::clamp(goal.distance, kMinDistance, kMaxDistance);
    goal_.yaw = yaw;
    goal_.pitch = std::clamp(goal.pitch, -kPitchLimit, kPitchLimit);
    goal_.roll = std::clamp(goal.roll, -kPi, kPi);
    has_goal_ = true;
}

void CameraNavigator::set_walk_fly(bool active) {
    walk_fly_active_ = active;
    if (!active) walk_keys_mask_ = 0u;
    else cancel();
}

void CameraNavigator::set_walk_key(uint32_t mask, bool down) {
    if (down) walk_keys_mask_ |= mask;
    else walk_keys_mask_ &= ~mask;
}

void CameraNavigator::adjust_walk_speed(float wheel_steps) {
    if (!std::isfinite(wheel_steps)) return;
    walk_speed_ = std::clamp(walk_speed_ * std::pow(1.18f, wheel_steps), 0.5f, 120.0f);
}

void CameraNavigator::apply_walk_look(float dx_px, float dy_px) {
    if (!walk_fly_active_) return;
    const glm::vec3 eye_pos = state.eye();
    state.yaw_radians -= dx_px * kRotatePerPixel * 0.75f;
    state.pitch_radians = std::clamp(state.pitch_radians + dy_px * kRotatePerPixel * 0.75f, -kPitchLimit, kPitchLimit);
    set_eye(state, eye_pos);
    authored_ = true;
}

void CameraNavigator::set_water_clearance(bool enabled, float water_y, bool allow_underwater) {
    water_clearance_enabled_ = enabled;
    water_clearance_y_ = water_y;
    allow_underwater_ = allow_underwater;
}

void CameraNavigator::clamp_water_clearance() {
    if (!water_clearance_enabled_ || allow_underwater_) return;
    const float min_eye_y = water_clearance_y_ + 0.15f;
    glm::vec3 eye_pos = state.eye();
    if (eye_pos.y < min_eye_y) {
        const float lift = min_eye_y - eye_pos.y;
        state.target.y += lift;
    }
}

void CameraNavigator::frame_bounds(const AABB& bounds, float aspect, bool authored) {
    if (!bounds.valid()) return;
    const float r = std::max(bounds.radius(), 1.5f) + 0.5f;
    const float half = std::min(state.vertical_fov_radians * 0.5f,
                                std::atan(std::tan(state.vertical_fov_radians * 0.5f) * std::max(0.1f, aspect)));
    const float dist = std::clamp(r / std::max(1e-4f, std::sin(half)) * 1.05f, kMinDistance, kMaxDistance);
    authored_ = authored;
    move_to({bounds.center(), dist, state.yaw_radians, state.pitch_radians, state.roll_radians});
}

void CameraNavigator::frame_fixtures(
    const RigState& rig,
    const std::unordered_set<std::string>& selected,
    bool only_selected,
    float aspect,
    bool authored) {
    AABB box;
    if (only_selected && !selected.empty()) {
        for (const auto& f : rig.fixtures) {
            if (selected.count(f.id)) box.expand(f.effective_anchor());
        }
    }
    if (!box.valid()) {
        box = rig.compute_bounds();
    }
    frame_bounds(box, aspect, authored);
}

void CameraNavigator::flush_orbit() {
    if (has_orbit_) {
        orbit_about(state, drag_pivot_, orbit_yaw_, orbit_pitch_);
    }
    has_orbit_ = false;
    orbit_yaw_ = 0.0f;
    orbit_pitch_ = 0.0f;
}

bool CameraNavigator::is_moving() const {
    return has_orbit_ || has_dolly_ || has_goal_ || glm::dot(pan_pending_, pan_pending_) > 1e-12f ||
           (walk_fly_active_ && walk_keys_mask_ != 0u);
}

bool CameraNavigator::step(float dt_seconds) {
    const bool changed = is_moving();
    if (walk_fly_active_ && walk_keys_mask_ != 0u) {
        const glm::vec3 fwd = -state.direction();
        const glm::vec3 right_v = state.right();
        const glm::vec3 up_v(0.0f, 1.0f, 0.0f);
        glm::vec3 move(0.0f);
        if (walk_keys_mask_ & kWalkForward) move += fwd;
        if (walk_keys_mask_ & kWalkBack)    move -= fwd;
        if (walk_keys_mask_ & kWalkRight)   move += right_v;
        if (walk_keys_mask_ & kWalkLeft)    move -= right_v;
        if (walk_keys_mask_ & kWalkUp)      move += up_v;
        if (walk_keys_mask_ & kWalkDown)    move -= up_v;
        const float len = glm::length(move);
        if (len > 1e-5f) {
            const float boost = (walk_keys_mask_ & kWalkFast) ? 2.5f : 1.0f;
            const glm::vec3 delta = (move / len) * (walk_speed_ * boost * std::clamp(dt_seconds, 0.001f, 0.1f));
            state.target += delta;
            clamp_water_clearance();
            authored_ = true;
        }
    }
    if (has_goal_) {
        const float k = ease_exp(dt_seconds, kTauGoal);
        state.target = glm::mix(state.target, goal_.target, k);
        state.distance = std::exp(std::log(state.distance) + (std::log(goal_.distance) - std::log(state.distance)) * k);
        state.yaw_radians += (goal_.yaw - state.yaw_radians) * k;
        state.pitch_radians += (goal_.pitch - state.pitch_radians) * k;
        state.roll_radians += (goal_.roll - state.roll_radians) * k;
        const bool close = glm::length(state.target - goal_.target) < 1e-3f * goal_.distance &&
                           std::abs(state.distance / goal_.distance - 1.0f) < 1e-3f &&
                           std::abs(state.yaw_radians - goal_.yaw) + std::abs(state.pitch_radians - goal_.pitch) +
                           std::abs(state.roll_radians - goal_.roll) < 1e-4f;
        if (close) {
            state.target = goal_.target;
            state.distance = goal_.distance;
            state.yaw_radians = goal_.yaw;
            state.pitch_radians = goal_.pitch;
            state.roll_radians = goal_.roll;
            has_goal_ = false;
        }
    }
    if (has_orbit_) {
        const float k = ease_exp(dt_seconds, kTauDrag);
        const float dyaw = orbit_yaw_ * k;
        const float dpitch = orbit_pitch_ * k;
        float applied = 0.0f;
        orbit_about(state, drag_pivot_, dyaw, dpitch, &applied);
        orbit_yaw_ -= dyaw;
        orbit_pitch_ = (std::abs(applied - dpitch) > 1e-7f) ? 0.0f : (orbit_pitch_ - dpitch);
        if (std::abs(orbit_yaw_) + std::abs(orbit_pitch_) < 1e-5f) flush_orbit();
        clamp_water_clearance();
    }
    if (glm::dot(pan_pending_, pan_pending_) > 0.0f) {
        const glm::vec3 share = pan_pending_ * ease_exp(dt_seconds, kTauDrag);
        state.target += share;
        pan_pending_ -= share;
        if (glm::length(pan_pending_) < 1e-5f * state.distance) {
            state.target += pan_pending_;
            pan_pending_ = glm::vec3(0.0f);
        }
        clamp_water_clearance();
    }
    if (has_dolly_) {
        const float part = std::abs(dolly_log_) < 1e-4f ? dolly_log_ : dolly_log_ * ease_exp(dt_seconds, kTauWheel);
        dolly_about(state, dolly_point_, std::exp(part));
        dolly_log_ -= part;
        if (std::abs(dolly_log_) < 1e-6f) {
            dolly_log_ = 0.0f;
            has_dolly_ = false;
        }
        clamp_water_clearance();
    }
    const float prev_pitch = state.pitch_radians;
    const float prev_ty = state.target.y;
    clamp_water_clearance();
    const bool clamped = (state.pitch_radians != prev_pitch) || (state.target.y != prev_ty);
    return changed || clamped;
}

std::optional<glm::vec3> CameraNavigator::scene_point(
    float client_x,
    float client_y,
    float client_w,
    float client_h,
    bool ortho,
    const RigState& rig,
    const DeviceModelLibrary& models,
    const SceneAssetManager& assets,
    float stage_y) const {
    const float aspect = std::max(1.0f, client_w) / std::max(1.0f, client_h);
    const Ray ray = unproject_cursor_ray(client_x, client_y, client_w, client_h,
                                         state.view_matrix(), state.projection_matrix(aspect, ortho));
    const float limit = std::max(4.0f * state.distance, 80.0f);
    float best_t = limit;
    bool hit = false;

    for (const auto& inst : models.instances()) {
        float t = 0.0f;
        if (inst.world_bounds.valid() &&
            ray_intersects_aabb(ray, inst.world_bounds.min_pt, inst.world_bounds.max_pt, t) &&
            t < best_t) {
            best_t = t;
            hit = true;
        }
    }
    for (const auto& f : rig.fixtures) {
        float t = 0.0f;
        if (ray_intersects_sphere(ray, f.effective_anchor() + glm::vec3(0.0f, f.lift + 0.08f, 0.0f), 0.22f, t) && t < best_t) {
            best_t = t;
            hit = true;
        }
    }
    for (const auto& [_, a] : assets.entries()) {
        float t = 0.0f;
        if (a.interactive() && a.loaded && a.world_bounds.valid() &&
            ray_intersects_aabb(ray, a.world_bounds.min_pt, a.world_bounds.max_pt, t) &&
            t < best_t) {
            best_t = t;
            hit = true;
        }
    }
    /* Active water / stage plane y = stage_y */
    if (std::abs(ray.direction.y) > 1e-6f) {
        const float t_plane = (stage_y - ray.origin.y) / ray.direction.y;
        if (t_plane > 0.0f && t_plane < best_t) {
            best_t = t_plane;
            hit = true;
        }
    }
    return hit ? std::optional<glm::vec3>(ray.at(best_t)) : std::nullopt;
}

namespace {
bool project_fixture_screen_aabb(
    const FixtureRuntime& f,
    const DeviceModelLibrary* models,
    const glm::mat4& vp,
    float w,
    float h,
    glm::vec2& out_min,
    glm::vec2& out_max) {
    AABB wb;
    if (models && f.model_instance_index >= 0 &&
        static_cast<size_t>(f.model_instance_index) < models->instances().size()) {
        wb = models->instances()[static_cast<size_t>(f.model_instance_index)].world_bounds;
    }
    if (!wb.valid()) {
        const glm::vec3 p = f.effective_anchor() + glm::vec3(0.0f, f.lift, 0.0f);
        wb.min_pt = p - glm::vec3(0.16f, 0.05f, 0.16f);
        wb.max_pt = p + glm::vec3(0.16f, 0.28f, 0.16f);
    }
    out_min = glm::vec2(1e9f, 1e9f);
    out_max = glm::vec2(-1e9f, -1e9f);
    bool any_visible = false;
    for (int i = 0; i < 8; ++i) {
        const glm::vec3 corner(
            (i & 1) ? wb.max_pt.x : wb.min_pt.x,
            (i & 2) ? wb.max_pt.y : wb.min_pt.y,
            (i & 4) ? wb.max_pt.z : wb.min_pt.z);
        const glm::vec4 clip = vp * glm::vec4(corner, 1.0f);
        if (clip.w <= 1e-5f) continue;
        const glm::vec3 ndc = glm::vec3(clip) / clip.w;
        if (ndc.z < 0.0f || ndc.z > 1.0f) continue;
        const float sx = (ndc.x + 1.0f) * 0.5f * w;
        const float sy = (1.0f - ndc.y) * 0.5f * h;
        out_min.x = std::min(out_min.x, sx);
        out_min.y = std::min(out_min.y, sy);
        out_max.x = std::max(out_max.x, sx);
        out_max.y = std::max(out_max.y, sy);
        any_visible = true;
    }
    return any_visible;
}
} // namespace

std::vector<std::string> CameraNavigator::pick_fixtures_depth_sorted(
    float x,
    float y,
    float client_w,
    float client_h,
    bool ortho,
    const RigState& rig,
    const DeviceModelLibrary& models,
    const std::unordered_set<std::string>* isolated_ids) const {
    const float w = std::max(1.0f, client_w);
    const float h = std::max(1.0f, client_h);
    const glm::mat4 view = state.view_matrix();
    const glm::mat4 proj = state.projection_matrix(w / h, ortho);
    const bool has_isolate = isolated_ids && !isolated_ids->empty();
    const Ray ray = unproject_cursor_ray(x, y, w, h, view, proj);
    std::vector<std::pair<float, std::string>> hits;
    for (const auto& f : rig.fixtures) {
        if (has_isolate && isolated_ids->count(f.id) == 0) continue;
        float t = 0.0f;
        bool ok = false;
        if (f.model_instance_index >= 0 && static_cast<size_t>(f.model_instance_index) < models.instances().size()) {
            const auto& wb = models.instances()[static_cast<size_t>(f.model_instance_index)].world_bounds;
            if (wb.valid()) ok = ray_intersects_aabb(ray, wb.min_pt - glm::vec3(0.08f), wb.max_pt + glm::vec3(0.08f), t);
        }
        if (!ok) {
            const float r = std::max(0.24f, state.distance * 0.015f);
            ok = ray_intersects_sphere(ray, f.effective_anchor() + glm::vec3(0.0f, f.lift + 0.08f, 0.0f), r, t);
        }
        if (ok) hits.emplace_back(t, f.id);
    }
    std::sort(hits.begin(), hits.end(), [](const auto& a, const auto& b) { return a.first < b.first; });
    std::vector<std::string> out;
    out.reserve(hits.size());
    for (auto& [_, id] : hits) out.push_back(std::move(id));
    return out;
}

std::vector<std::string> CameraNavigator::pick_fixtures(
    float x0,
    float y0,
    float x1,
    float y1,
    bool single_click,
    float client_w,
    float client_h,
    bool ortho,
    const RigState& rig,
    const DeviceModelLibrary& models,
    const std::unordered_set<std::string>* isolated_ids) const {
    if (single_click) {
        const auto hits = pick_fixtures_depth_sorted(x0, y0, client_w, client_h, ortho, rig, models, isolated_ids);
        return hits.empty() ? std::vector<std::string>{} : std::vector<std::string>{hits.front()};
    }

    const float w = std::max(1.0f, client_w);
    const float h = std::max(1.0f, client_h);
    const glm::mat4 vp = state.projection_matrix(w / h, ortho) * state.view_matrix();
    const bool has_isolate = isolated_ids && !isolated_ids->empty();
    const float left = std::min(x0, x1);
    const float right_x = std::max(x0, x1);
    const float top = std::min(y0, y1);
    const float bottom = std::max(y0, y1);

    std::vector<std::string> ids;
    for (const auto& f : rig.fixtures) {
        if (has_isolate && isolated_ids->count(f.id) == 0) continue;
        glm::vec2 bmin{}, bmax{};
        if (!project_fixture_screen_aabb(f, &models, vp, w, h, bmin, bmax)) continue;
        if (bmax.x >= left && bmin.x <= right_x && bmax.y >= top && bmin.y <= bottom) {
            ids.push_back(f.id);
        }
    }
    return ids;
}

std::vector<std::string> CameraNavigator::pick_fixtures_circle(
    float cx,
    float cy,
    float radius_px,
    float client_w,
    float client_h,
    bool ortho,
    const RigState& rig,
    const std::unordered_set<std::string>* isolated_ids,
    const DeviceModelLibrary* models) const {
    const float w = std::max(1.0f, client_w);
    const float h = std::max(1.0f, client_h);
    const glm::mat4 vp = state.projection_matrix(w / h, ortho) * state.view_matrix();
    const float r = std::max(4.0f, radius_px);
    const float r2 = r * r;
    const bool has_isolate = isolated_ids && !isolated_ids->empty();
    std::vector<std::string> ids;
    for (const auto& f : rig.fixtures) {
        if (has_isolate && isolated_ids->count(f.id) == 0) continue;
        glm::vec2 bmin{}, bmax{};
        if (!project_fixture_screen_aabb(f, models, vp, w, h, bmin, bmax)) continue;
        const float qx = std::clamp(cx, bmin.x, bmax.x);
        const float qy = std::clamp(cy, bmin.y, bmax.y);
        const float dx = qx - cx;
        const float dy = qy - cy;
        if (dx * dx + dy * dy <= r2) {
            ids.push_back(f.id);
        }
    }
    return ids;
}

std::vector<std::string> CameraNavigator::pick_fixtures_lasso(
    const std::vector<glm::vec2>& polygon,
    float client_w,
    float client_h,
    bool ortho,
    const RigState& rig,
    const std::unordered_set<std::string>* isolated_ids,
    const DeviceModelLibrary* models) const {
    std::vector<std::string> ids;
    if (polygon.size() < 3) return ids;
    const float w = std::max(1.0f, client_w);
    const float h = std::max(1.0f, client_h);
    const glm::mat4 vp = state.projection_matrix(w / h, ortho) * state.view_matrix();
    const bool has_isolate = isolated_ids && !isolated_ids->empty();

    float min_x = polygon[0].x, max_x = polygon[0].x;
    float min_y = polygon[0].y, max_y = polygon[0].y;
    for (const auto& pt : polygon) {
        min_x = std::min(min_x, pt.x);
        max_x = std::max(max_x, pt.x);
        min_y = std::min(min_y, pt.y);
        max_y = std::max(max_y, pt.y);
    }

    auto point_in_poly = [&](float px, float py) -> bool {
        bool inside = false;
        const size_t n = polygon.size();
        for (size_t i = 0, j = n - 1; i < n; j = i++) {
            const float xi = polygon[i].x, yi = polygon[i].y;
            const float xj = polygon[j].x, yj = polygon[j].y;
            const bool intersect = ((yi > py) != (yj > py)) &&
                (px < (xj - xi) * (py - yi) / ((yj - yi) + 1e-9f) + xi);
            if (intersect) inside = !inside;
        }
        return inside;
    };

    for (const auto& f : rig.fixtures) {
        if (has_isolate && isolated_ids->count(f.id) == 0) continue;
        glm::vec2 bmin{}, bmax{};
        if (!project_fixture_screen_aabb(f, models, vp, w, h, bmin, bmax)) continue;
        if (bmax.x < min_x || bmin.x > max_x || bmax.y < min_y || bmin.y > max_y) continue;
        const glm::vec2 ctr = (bmin + bmax) * 0.5f;
        const std::array<glm::vec2, 5> probes{{ctr, bmin, {bmax.x, bmin.y}, bmax, {bmin.x, bmax.y}}};
        bool hit = false;
        for (const auto& pr : probes) {
            if (point_in_poly(pr.x, pr.y)) { hit = true; break; }
        }
        if (!hit) {
            for (const auto& v : polygon) {
                if (v.x >= bmin.x && v.x <= bmax.x && v.y >= bmin.y && v.y <= bmax.y) { hit = true; break; }
            }
        }
        if (hit) ids.push_back(f.id);
    }
    return ids;
}

} // namespace e3d::dx12
