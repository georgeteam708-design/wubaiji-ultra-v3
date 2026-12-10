#pragma once

#include "core/math_types.hpp"
#include "dmx/rig_decoder.hpp"
#include "interaction/cad_blueprint.hpp"
#include "render/viewport_axis_gizmo.hpp"
#include "scene/scene_assets.hpp"
#include <nlohmann/json.hpp>

#include <functional>
#include <optional>
#include <string>
#include <vector>

namespace e3d::dx12 {

enum class GizmoHandle {
    None = -1,
    AxisX = 0,
    AxisY = 1,
    AxisZ = 2,
    PlaneXY = 3,
    PlaneYZ = 4,
    PlaneXZ = 5
};

struct GizmoEvent {
    enum class Kind { Axis, Plane, SceneAssetPose, VisualObjectPose };
    Kind kind = Kind::Axis;
    std::string phase;     /* begin, preview, commit, cancel */
    std::string operation; /* move, rotate */
    int axis = 0;          /* 0=X, 1=Y, 2=Z */
    float delta = 0.0f;
    glm::vec3 plane_delta{0.0f};
    std::string asset_id;
    glm::vec3 asset_pos{0.0f};
    glm::vec3 asset_rot_deg{0.0f};
    std::string visual_role;
    std::string visual_id;
};

class TransformGizmoController {
public:
    void set_tool_from_json(const nlohmann::json& j);
    void set_selected_asset(const std::string& id) {
        selected_asset_id_ = id;
        if (!id.empty()) clear_selected_visual();
    }
    const std::string& selected_asset() const { return selected_asset_id_; }
    void set_selected_visual(const std::string& role, const std::string& id,
                             const glm::vec3& pos, const glm::vec3& rot_deg) {
        selected_visual_role_ = role;
        selected_visual_id_ = id;
        selected_visual_pos_ = pos;
        selected_visual_rot_deg_ = rot_deg;
        if (!id.empty()) selected_asset_id_.clear();
    }
    void clear_selected_visual() {
        selected_visual_role_.clear();
        selected_visual_id_.clear();
    }
    void update_selected_visual_pose(const glm::vec3& pos, const glm::vec3& rot_deg) {
        selected_visual_pos_ = pos;
        selected_visual_rot_deg_ = rot_deg;
    }
    bool has_selected_visual() const { return !selected_visual_role_.empty() && !selected_visual_id_.empty(); }
    const std::string& selected_visual_role() const { return selected_visual_role_; }
    const std::string& selected_visual_id() const { return selected_visual_id_; }
    const glm::vec3& selected_visual_pos() const { return selected_visual_pos_; }
    const glm::vec3& selected_visual_rot_deg() const { return selected_visual_rot_deg_; }
    void set_hover_handle(GizmoHandle h) { hover_handle_ = h; }
    GizmoHandle hover_handle() const { return hover_handle_; }
    GizmoHandle active_handle() const { return active_handle_; }
    float last_scalar_delta() const { return last_scalar_delta_; }
    const glm::vec3& last_plane_delta() const { return last_plane_delta_; }
    const glm::vec3& drag_pivot() const { return drag_pivot_; }
    const glm::vec3& drag_start_hit() const { return drag_start_hit_; }
    void cancel(SceneAssetManager& assets, std::vector<GizmoEvent>& out_events);

    bool enabled() const;
    bool active() const { return dragging_; }
    const std::string& mode() const { return mode_; }
    int allowed_axis() const { return allowed_axis_; }
    const std::string& target_id() const { return target_id_; }
    glm::vec3 anchor(const RigState& rig, const SceneAssetManager& assets) const;
    float handle_scale(const CameraState& cam, const glm::vec3& pivot) const;
    void enable_imguizmo(bool enabled) { imguizmo_enabled_ = enabled; }
    bool imguizmo_opted_in() const { return imguizmo_enabled_; }
    bool imguizmo_requested() const;
    glm::vec3 imguizmo_anchor(const RigState& rig, const SceneAssetManager& assets) const;
    bool imguizmo_drew_axis() const { return imguizmo_drew_axis_; }
    bool imguizmo_dragging() const { return imguizmo_dragging_; }
    void clear_imguizmo_draw() const { imguizmo_drew_axis_ = false; }
    void publish_imguizmo_draw(const AxisGizmoView* view, float dpi) const;
    bool draw_imguizmo(const AxisGizmoView& view, float dpi, bool linear) const;

    GizmoHandle hit_test(
        float client_x,
        float client_y,
        float client_w,
        float client_h,
        const CameraState& cam,
        bool ortho,
        const RigState& rig,
        const SceneAssetManager& assets) const;

    bool pointer_down(
        float client_x,
        float client_y,
        float client_w,
        float client_h,
        const CameraState& cam,
        bool ortho,
        const RigState& rig,
        const SceneAssetManager& assets,
        uint64_t swapchain_generation,
        std::vector<GizmoEvent>& out_events);

    bool pointer_move(
        float client_x,
        float client_y,
        float client_w,
        float client_h,
        bool shift_snap,
        const CameraState& cam,
        bool ortho,
        const CadBlueprintController& cad,
        SceneAssetManager& assets,
        uint64_t swapchain_generation,
        std::vector<GizmoEvent>& out_events,
        std::string& out_measure);

    bool pointer_up(
        SceneAssetManager& assets,
        std::vector<GizmoEvent>& out_events,
        std::string& out_measure);
    bool release_imguizmo(float x, float y, float w, float h, const CameraState& cam, uint64_t swapchain_generation);
    const auto& targets() const { return targets_; }

    void append_3d_lines(
        const CameraState& cam,
        const RigState& rig,
        const SceneAssetManager& assets,
        std::vector<OverlayLineVertex>& out_lines) const;

    nlohmann::json inspect(const RigState& rig, const SceneAssetManager& assets) const;

private:
    bool move_imguizmo(float x, float y, bool snapped, const CadBlueprintController& cad, SceneAssetManager& assets,
                      std::vector<GizmoEvent>& events, std::string& measure);
    void capture_drag_origin(float x, float y, float w, float h, const CameraState& cam, bool ortho);
    std::string mode_ = "select"; /* select, move, rotate */
    std::string tool_name_ = "select";
    int allowed_axis_ = -1;       /* -1=all, 0=X, 1=Y, 2=Z */
    std::string target_id_;
    std::vector<std::string> targets_;
    std::string selected_asset_id_;
    std::string selected_visual_role_;
    std::string selected_visual_id_;
    glm::vec3 selected_visual_pos_{0.0f};
    glm::vec3 selected_visual_rot_deg_{0.0f};

    bool dragging_ = false;
    bool dragging_asset_ = false;
    bool dragging_visual_ = false;
    GizmoHandle hover_handle_ = GizmoHandle::None;
    GizmoHandle active_handle_ = GizmoHandle::None;
    glm::vec3 drag_pivot_{0.0f};
    glm::vec3 drag_start_hit_{0.0f};
    glm::vec3 drag_start_asset_pos_{0.0f};
    glm::vec3 drag_start_asset_rot_{0.0f};
    glm::vec3 drag_start_visual_pos_{0.0f};
    glm::vec3 drag_start_visual_rot_{0.0f};
    float last_scalar_delta_ = 0.0f;
    glm::vec3 last_plane_delta_{0.0f};
    bool imguizmo_enabled_ = false;
    bool imguizmo_dragging_ = false;
    mutable bool imguizmo_drew_axis_ = false;
    mutable std::optional<AxisGizmoView> imguizmo_painted_view_;
    std::optional<AxisGizmoView> imguizmo_gesture_view_;
    mutable ViewportAxisGizmo imguizmo_;
};

} // namespace e3d::dx12
