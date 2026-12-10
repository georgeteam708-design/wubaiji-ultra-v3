#include "interaction/cad_blueprint.hpp"

#include <algorithm>
#include <cmath>

namespace e3d::dx12 {

float CadBlueprintController::compute_grid_step(float world_span) {
    static constexpr float kSteps[] = {0.1f, 0.25f, 0.5f, 1.0f, 2.0f, 5.0f, 10.0f, 25.0f};
    const float target = std::max(0.1f, world_span) / 14.0f;
    for (float s : kSteps) {
        if (s >= target) return s;
    }
    return 25.0f;
}

float CadBlueprintController::snap_value(float v, float step, bool enabled) {
    if (!enabled || step <= 0.0f) return v;
    return std::round(v / step) * step;
}

float CadBlueprintController::snap_angle_deg(float deg, float step, bool enabled) {
    if (!enabled || step <= 0.0f) return deg;
    return std::round(deg / step) * step;
}

CameraGoal CadBlueprintController::projection_pose(const std::string& proj, const glm::vec3& target, float distance) {
    const float dist = std::max(1.5f, distance);
    if (proj == "front") return {target, dist, 0.0f, 0.0f};
    if (proj == "left") return {target, dist, kPi * 0.5f, 0.0f};
    if (proj == "iso") return {target, dist, kPi * 0.25f, 0.62f};
    return {target, dist, 0.0f, kPitchLimit};
}

void CadBlueprintController::set_view_mode(const std::string& mode, const std::string& projection, CameraNavigator& nav) {
    cad_mode_ = (mode == "cad");
    if (!projection.empty()) projection_ = projection;
    if (cad_mode_) {
        nav.move_to(projection_pose(projection_, nav.state.target, nav.state.distance));
    }
}

void CadBlueprintController::set_precision(const nlohmann::json& j) {
    if (!j.is_object()) return;
    if (j.contains("snapEnabled") && j["snapEnabled"].is_boolean()) precision_.snap_enabled = j["snapEnabled"].get<bool>();
    if (j.contains("gridStep") && j["gridStep"].is_number()) precision_.grid_step = std::max(0.01f, j["gridStep"].get<float>());
    if (j.contains("angleStep") && j["angleStep"].is_number()) precision_.angle_step_deg = std::max(1.0f, j["angleStep"].get<float>());
    if (j.contains("showRulers") && j["showRulers"].is_boolean()) precision_.show_rulers = j["showRulers"].get<bool>();
    if (j.contains("showCrosshair") && j["showCrosshair"].is_boolean()) precision_.show_crosshair = j["showCrosshair"].get<bool>();
}

glm::vec3 CadBlueprintController::snap_point(const glm::vec3& pt) const {
    if (!precision_.snap_enabled) return pt;
    return glm::vec3(
        snap_value(pt.x, precision_.grid_step, true),
        pt.y,
        snap_value(pt.z, precision_.grid_step, true));
}

void CadBlueprintController::append_3d_lines(const RigState& rig, std::vector<OverlayLineVertex>& out) const {
    if (!cad_mode_) return;
    auto push_seg = [&](const glm::vec3& a, const glm::vec3& b, const glm::vec4& c) {
        out.push_back({{a.x, a.y, a.z}, {c.r, c.g, c.b, c.a}});
        out.push_back({{b.x, b.y, b.z}, {c.r, c.g, c.b, c.a}});
    };

    const float half_extent = 120.0f;
    const float major_step = 10.0f;
    const float minor_step = 2.5f;
    const glm::vec4 minor_col(0.141f, 0.204f, 0.286f, 0.55f);
    const glm::vec4 major_col(0.231f, 0.322f, 0.431f, 0.85f);

    for (float v = -half_extent; v <= half_extent + 1e-4f; v += minor_step) {
        const bool is_major = std::abs(v / major_step - std::round(v / major_step)) < 1e-3f;
        const glm::vec4 col = is_major ? major_col : minor_col;
        push_seg(glm::vec3(-half_extent, 0.01f, v), glm::vec3(half_extent, 0.01f, v), col);
        push_seg(glm::vec3(v, 0.01f, -half_extent), glm::vec3(v, 0.01f, half_extent), col);
    }

    /* World RGB axes */
    push_seg(glm::vec3(0, 0.03f, 0), glm::vec3(4, 0.03f, 0), glm::vec4(0.91f, 0.28f, 0.33f, 1.0f));
    push_seg(glm::vec3(0, 0.03f, 0), glm::vec3(0, 4.03f, 0), glm::vec4(0.22f, 0.79f, 0.46f, 1.0f));
    push_seg(glm::vec3(0, 0.03f, 0), glm::vec3(0, 0.03f, 4), glm::vec4(0.23f, 0.56f, 0.95f, 1.0f));

    /* Fixture CAD blueprint footprints (matches cad_view.js syncRig) */
    const glm::vec4 fix_col(0.220f, 0.741f, 0.973f, 0.90f);
    const float r = 0.28f;
    for (const auto& f : rig.fixtures) {
        const float x = f.anchor.x;
        const float y = f.anchor.y + 0.04f;
        const float z = f.anchor.z;
        push_seg({x - r, y, z}, {x + r, y, z}, fix_col);
        push_seg({x, y, z - r}, {x, y, z + r}, fix_col);
        push_seg({x - r, y, z - r}, {x + r, y, z - r}, fix_col);
        push_seg({x + r, y, z - r}, {x + r, y, z + r}, fix_col);
        push_seg({x + r, y, z + r}, {x - r, y, z + r}, fix_col);
        push_seg({x - r, y, z + r}, {x - r, y, z - r}, fix_col);
    }
}

} // namespace e3d::dx12
