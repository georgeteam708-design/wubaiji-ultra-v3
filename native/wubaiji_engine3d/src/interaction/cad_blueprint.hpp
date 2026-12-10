#pragma once

#include "core/math_types.hpp"
#include "dmx/rig_decoder.hpp"
#include "interaction/camera_navigator.hpp"
#include <nlohmann/json.hpp>

#include <string>
#include <vector>

namespace e3d::dx12 {

struct OverlayLineVertex {
    float pos[3];
    float color[4];
};

struct CadPrecision {
    bool snap_enabled = true;
    float grid_step = 0.25f;
    float angle_step_deg = 15.0f;
    bool show_rulers = true;
    bool show_crosshair = true;
};

/* Exact parity with assets/fountain_lite/cad_view.js. */
class CadBlueprintController {
public:
    bool is_cad() const { return cad_mode_; }
    const std::string& projection() const { return projection_; }
    const CadPrecision& precision() const { return precision_; }

    void set_view_mode(const std::string& mode, const std::string& projection, CameraNavigator& nav);
    void set_precision(const nlohmann::json& j);
    void set_hover(float x, float y) { has_hover_ = true; hover_x_ = x; hover_y_ = y; }
    void clear_hover() { has_hover_ = false; }
    void set_measure_text(const std::string& text) { measure_text_ = text; }
    const std::string& measure_text() const { return measure_text_; }

    static float compute_grid_step(float world_span);
    static float snap_value(float v, float step, bool enabled);
    static float snap_angle_deg(float deg, float step, bool enabled);
    static CameraGoal projection_pose(const std::string& projection, const glm::vec3& target, float distance);

    glm::vec3 snap_point(const glm::vec3& pt) const;

    /* Build 3D CAD grid, world RGB axes, and fixture blueprint footprints for overlay rendering. */
    void append_3d_lines(const RigState& rig, std::vector<OverlayLineVertex>& out_lines) const;

    bool has_hover() const { return has_hover_; }
    float hover_x() const { return hover_x_; }
    float hover_y() const { return hover_y_; }

private:
    bool cad_mode_ = false;
    std::string projection_ = "top";
    CadPrecision precision_;
    bool has_hover_ = false;
    float hover_x_ = 0.0f;
    float hover_y_ = 0.0f;
    std::string measure_text_;
};

} // namespace e3d::dx12
