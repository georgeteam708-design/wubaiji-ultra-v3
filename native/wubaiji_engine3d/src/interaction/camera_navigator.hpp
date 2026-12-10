#pragma once

#include "core/math_types.hpp"
#include "dmx/rig_decoder.hpp"
#include "scene/model_loader.hpp"
#include "scene/scene_assets.hpp"
#include <nlohmann/json.hpp>

#include <optional>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

namespace e3d::dx12 {

struct CameraGoal {
    glm::vec3 target{0.0f};
    float distance = 24.0f;
    float yaw = 0.0f;
    float pitch = 0.12f;
    float roll = 0.0f;
};

struct MarqueeBox {
    bool active = false;
    float left = 0.0f;
    float top = 0.0f;
    float width = 0.0f;
    float height = 0.0f;
};

/* Exact parity with assets/fountain_lite/navigation.js + input.js + Blender Walk/Fly & AABB picking. */
class CameraNavigator {
public:
    static constexpr float kRotatePerPixel = 0.4f * kDegToRad;
    static constexpr float kWheelStep = 0.16251893f; /* ln(1 / 0.85) */
    static constexpr float kDragDolly = 0.006f;
    static constexpr float kTauDrag = 0.045f;
    static constexpr float kTauWheel = 0.09f;
    static constexpr float kTauGoal = 0.12f;

    static constexpr uint32_t kWalkForward = 1u << 0;
    static constexpr uint32_t kWalkBack    = 1u << 1;
    static constexpr uint32_t kWalkLeft    = 1u << 2;
    static constexpr uint32_t kWalkRight   = 1u << 3;
    static constexpr uint32_t kWalkUp      = 1u << 4;
    static constexpr uint32_t kWalkDown    = 1u << 5;
    static constexpr uint32_t kWalkFast    = 1u << 6;

    CameraState state;
    std::unordered_map<std::string, CameraState> bookmarks;

    void cancel();
    void set_camera(const CameraState& s);
    void set_camera_from_json(const nlohmann::json& j);
    nlohmann::json camera_to_json() const;

    void set_bookmarks_from_json(const nlohmann::json& j);
    bool recall_bookmark(const std::string& key);
    CameraState store_bookmark(const std::string& key);

    void add_orbit(std::optional<glm::vec3> pivot, float d_yaw, float d_pitch);
    void add_pan(const glm::vec3& delta);
    void add_dolly(const glm::vec3& point, float log_scale);
    void move_to(const CameraGoal& goal);

    /* Blender Shift+` Walk/Fly Navigation (WASD + QE + Wheel Speed) */
    void set_walk_fly(bool active);
    bool walk_fly_active() const { return walk_fly_active_; }
    void set_walk_key(uint32_t mask, bool down);
    void adjust_walk_speed(float wheel_steps);
    void apply_walk_look(float dx_px, float dy_px);
    float walk_speed() const { return walk_speed_; }

    /* Water surface clearance guard (keeps eye >= water_y + 0.15m unless underwater inspect enabled) */
    void set_water_clearance(bool enabled, float water_y, bool allow_underwater = false);
    bool allow_underwater() const { return allow_underwater_; }

    void frame_bounds(const AABB& bounds, float aspect, bool authored = true);
    void frame_fixtures(const RigState& rig, const std::unordered_set<std::string>& selected, bool only_selected, float aspect, bool authored = true);

    /* Advance damped camera motion; returns true if camera changed. */
    bool step(float dt_seconds);

    bool is_moving() const;
    bool navigation_authored() const { return authored_; }
    void set_navigation_authored(bool v) { authored_ = v; }

    /* Raycast against models/locators/active stage water plane (matches input.js scenePoint). */
    std::optional<glm::vec3> scene_point(
        float client_x,
        float client_y,
        float client_w,
        float client_h,
        bool ortho,
        const RigState& rig,
        const DeviceModelLibrary& models,
        const SceneAssetManager& assets,
        float stage_y = 0.0f) const;

    /* Pick single fixture or AABB-projected marquee rectangle (matches scene.js pick()). */
    std::vector<std::string> pick_fixtures(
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
        const std::unordered_set<std::string>* isolated_ids = nullptr) const;

    /* Return all single-click ray hits sorted near-to-far for overlapping click-cycling. */
    std::vector<std::string> pick_fixtures_depth_sorted(
        float x,
        float y,
        float client_w,
        float client_h,
        bool ortho,
        const RigState& rig,
        const DeviceModelLibrary& models,
        const std::unordered_set<std::string>* isolated_ids = nullptr) const;

    /* Blender Circle Select: pick all fixtures whose projected AABB intersects circle (cx, cy, r). */
    std::vector<std::string> pick_fixtures_circle(
        float cx,
        float cy,
        float radius_px,
        float client_w,
        float client_h,
        bool ortho,
        const RigState& rig,
        const std::unordered_set<std::string>* isolated_ids = nullptr,
        const DeviceModelLibrary* models = nullptr) const;

    /* Blender Lasso Select: pick all fixtures whose projected AABB intersects 2D screen polygon. */
    std::vector<std::string> pick_fixtures_lasso(
        const std::vector<glm::vec2>& polygon,
        float client_w,
        float client_h,
        bool ortho,
        const RigState& rig,
        const std::unordered_set<std::string>* isolated_ids = nullptr,
        const DeviceModelLibrary* models = nullptr) const;

    static void orbit_about(CameraState& view, const std::optional<glm::vec3>& pivot, float d_yaw, float d_pitch, float* applied_dp = nullptr);
    static void dolly_about(CameraState& view, const glm::vec3& point, float scale);
    static glm::vec3 pan_vector(const CameraState& view, float dx, float dy, float depth, float client_height);
    static float depth_of(const CameraState& view, const glm::vec3& point);

private:
    static void anchor(CameraState& view, const glm::vec3& point);
    static void set_eye(CameraState& view, const glm::vec3& eye_pos);
    void flush_orbit();
    void clamp_water_clearance();

    bool has_orbit_ = false;
    std::optional<glm::vec3> drag_pivot_;
    float orbit_yaw_ = 0.0f;
    float orbit_pitch_ = 0.0f;

    glm::vec3 pan_pending_{0.0f};

    bool has_dolly_ = false;
    glm::vec3 dolly_point_{0.0f};
    float dolly_log_ = 0.0f;

    bool has_goal_ = false;
    CameraGoal goal_;
    bool authored_ = false;

    bool walk_fly_active_ = false;
    uint32_t walk_keys_mask_ = 0u;
    float walk_speed_ = 6.5f;

    bool water_clearance_enabled_ = false;
    float water_clearance_y_ = 0.0f;
    bool allow_underwater_ = false;
};

} // namespace e3d::dx12
