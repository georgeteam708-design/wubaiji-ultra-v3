#include "interaction/gizmo_controller.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <limits>

namespace e3d::dx12 {
namespace {

float dist_point_to_segment_2d(glm::vec2 p, glm::vec2 a, glm::vec2 b) {
    const glm::vec2 ab = b - a;
    const float len2 = glm::dot(ab, ab);
    if (len2 < 1e-6f) return glm::length(p - a);
    const float t = std::clamp(glm::dot(p - a, ab) / len2, 0.0f, 1.0f);
    return glm::length(p - (a + ab * t));
}

bool project_point(const glm::vec3& world, const glm::mat4& vp, float w, float h, glm::vec2& out) {
    const glm::vec4 clip = vp * glm::vec4(world, 1.0f);
    if (clip.w <= 1e-5f) return false;
    const glm::vec3 ndc = glm::vec3(clip) / clip.w;
    out = glm::vec2((ndc.x + 1.0f) * 0.5f * w, (1.0f - ndc.y) * 0.5f * h);
    return true;
}

bool intersect_plane(const Ray& ray, const glm::vec3& plane_point, const glm::vec3& plane_normal, glm::vec3& out) {
    const float denom = glm::dot(ray.direction, plane_normal);
    if (std::abs(denom) < 1e-6f) return false;
    const float t = glm::dot(plane_point - ray.origin, plane_normal) / denom;
    if (t < 0.0f) return false;
    out = ray.at(t);
    return true;
}

glm::vec3 axis_unit(int axis) {
    if (axis == 0) return glm::vec3(1.0f, 0.0f, 0.0f);
    if (axis == 1) return glm::vec3(0.0f, 1.0f, 0.0f);
    return glm::vec3(0.0f, 0.0f, 1.0f);
}

glm::vec3 plane_normal(GizmoHandle h) {
    if (h == GizmoHandle::PlaneXY) return glm::vec3(0.0f, 0.0f, 1.0f);
    if (h == GizmoHandle::PlaneYZ) return glm::vec3(1.0f, 0.0f, 0.0f);
    return glm::vec3(0.0f, 1.0f, 0.0f);
}

bool same_axis_view(const AxisGizmoView& painted, float w, float h, const CameraState& cam, uint64_t generation) {
    if (generation != painted.swapchain_generation || std::abs(painted.width - w) >= 0.5f ||
        std::abs(painted.height - h) >= 0.5f || h <= 0.0f || painted.view != cam.view_matrix()) return false;
    const auto projection = cam.projection_matrix(w / h);
    // The renderer uses physical pixels while the input path divides by fractional DPR.
    for (int column = 0; column < 4; ++column) {
        if (glm::any(glm::greaterThan(glm::abs(painted.projection[column] - projection[column]),
                                     glm::vec4(1e-6f)))) return false;
    }
    return true;
}

} // namespace

void TransformGizmoController::set_tool_from_json(const nlohmann::json& j) {
    if (!j.is_object()) return;
    mode_ = (j.contains("mode") && j["mode"].is_string()) ? j["mode"].get<std::string>() : "select";
    tool_name_ = (j.contains("tool") && j["tool"].is_string()) ? j["tool"].get<std::string>() : mode_;
    allowed_axis_ = -1;
    if (j.contains("axis")) {
        const auto& ax = j["axis"];
        if (ax.is_number_integer()) {
            allowed_axis_ = ax.get<int>();
        } else if (ax.is_string()) {
            const std::string s = ax.get<std::string>();
            if (s == "x" || s == "X") allowed_axis_ = 0;
            else if (s == "y" || s == "Y") allowed_axis_ = 1;
            else if (s == "z" || s == "Z") allowed_axis_ = 2;
        }
    }
    target_id_ = (j.contains("target") && j["target"].is_string()) ? j["target"].get<std::string>() : "";
    targets_.clear();
    if (j.contains("targets") && j["targets"].is_array()) {
        for (const auto& t : j["targets"]) {
            if (t.is_string()) targets_.push_back(t.get<std::string>());
        }
    }
    if (targets_.empty() && !target_id_.empty()) targets_.push_back(target_id_);
}

void TransformGizmoController::cancel(SceneAssetManager& assets, std::vector<GizmoEvent>& out_events) {
    if (!dragging_) return;
    const bool rotate = imguizmo_gesture_view_ ? imguizmo_gesture_view_->rotate : mode_ == "rotate";
    if (imguizmo_dragging_) imguizmo_.cancel();
    imguizmo_dragging_ = false;
    imguizmo_gesture_view_.reset();
    if (dragging_visual_) {
        GizmoEvent ev;
        ev.kind = GizmoEvent::Kind::VisualObjectPose;
        ev.phase = "cancel";
        ev.visual_role = selected_visual_role_;
        ev.visual_id = selected_visual_id_;
        ev.asset_pos = drag_start_visual_pos_;
        ev.asset_rot_deg = drag_start_visual_rot_;
        selected_visual_pos_ = drag_start_visual_pos_;
        selected_visual_rot_deg_ = drag_start_visual_rot_;
        out_events.push_back(ev);
    } else if (dragging_asset_) {
        assets.set_asset_pose(selected_asset_id_, drag_start_asset_pos_, drag_start_asset_rot_);
    } else {
        GizmoEvent ev;
        ev.phase = "cancel";
        if (active_handle_ == GizmoHandle::PlaneXY || active_handle_ == GizmoHandle::PlaneYZ || active_handle_ == GizmoHandle::PlaneXZ) {
            ev.kind = GizmoEvent::Kind::Plane;
        } else {
            ev.kind = GizmoEvent::Kind::Axis;
            ev.operation = rotate ? "rotate" : "move";
            ev.axis = std::max(0, static_cast<int>(active_handle_));
        }
        out_events.push_back(ev);
    }
    dragging_ = false;
    dragging_asset_ = false;
    dragging_visual_ = false;
    active_handle_ = GizmoHandle::None;
    last_scalar_delta_ = 0.0f;
    last_plane_delta_ = glm::vec3(0.0f);
}

bool TransformGizmoController::enabled() const {
    if (!selected_asset_id_.empty() || has_selected_visual()) return true;
    return !target_id_.empty() && (mode_ == "move" || mode_ == "rotate");
}

bool TransformGizmoController::imguizmo_requested() const {
    const bool rotate = mode_ == "rotate";
    return imguizmo_enabled_ && (imguizmo_dragging_ || !dragging_) && enabled() &&
        (rotate || mode_ == "move") && selected_asset_id_.empty() && !has_selected_visual() &&
        allowed_axis_ >= 0 && allowed_axis_ <= 2 &&
        (!imguizmo_gesture_view_ || imguizmo_gesture_view_->rotate == rotate);
}

glm::vec3 TransformGizmoController::imguizmo_anchor(const RigState& rig, const SceneAssetManager& assets) const {
    if (mode_ != "rotate" || targets_.size() < 2) return anchor(rig, assets);
    // The existing Qt rotation transaction uses the midpoint of the selected world bounds.
    glm::vec3 lower{std::numeric_limits<float>::max()};
    glm::vec3 upper{-std::numeric_limits<float>::max()};
    for (const auto& id : targets_) {
        const auto it = rig.id_to_index.find(id);
        if (it == rig.id_to_index.end()) return anchor(rig, assets);
        lower = glm::min(lower, rig.fixtures[it->second].anchor);
        upper = glm::max(upper, rig.fixtures[it->second].anchor);
    }
    return (lower + upper) * 0.5f;
}

bool TransformGizmoController::draw_imguizmo(const AxisGizmoView& view, float dpi, bool linear) const {
    auto paint = view;
    if (imguizmo_dragging_) {
        paint.pivot = drag_pivot_;
        if (!paint.rotate) paint.pivot[paint.axis] += last_scalar_delta_;
    }
    imguizmo_drew_axis_ = imguizmo_.draw(paint, dpi, linear, imguizmo_dragging_);
    return imguizmo_drew_axis_;
}

void TransformGizmoController::publish_imguizmo_draw(const AxisGizmoView* view, float dpi) const {
    if (!view || !imguizmo_drew_axis_) {
        imguizmo_painted_view_.reset();
        return;
    }
    imguizmo_painted_view_ = *view;
    imguizmo_painted_view_->width /= dpi;
    imguizmo_painted_view_->height /= dpi;
}

glm::vec3 TransformGizmoController::anchor(const RigState& rig, const SceneAssetManager& assets) const {
    if (has_selected_visual()) {
        return selected_visual_pos_;
    }
    if (!selected_asset_id_.empty()) {
        if (const auto* a = assets.find(selected_asset_id_)) return a->position;
    }
    if (!targets_.empty()) {
        glm::vec3 sum(0.0f);
        int count = 0;
        for (const auto& id : targets_) {
            auto it = rig.id_to_index.find(id);
            if (it != rig.id_to_index.end()) {
                sum += rig.fixtures[it->second].anchor;
                ++count;
            }
        }
        if (count > 0) return sum / static_cast<float>(count);
    }
    return glm::vec3(0.0f);
}

float TransformGizmoController::handle_scale(const CameraState& cam, const glm::vec3& pivot) const {
    const float dist = glm::length(pivot - cam.eye());
    return std::max(0.35f, dist * std::min(1.9f * std::tan(cam.vertical_fov_radians * 0.5f), 7.0f) * 0.14f);
}

GizmoHandle TransformGizmoController::hit_test(
    float client_x,
    float client_y,
    float client_w,
    float client_h,
    const CameraState& cam,
    bool ortho,
    const RigState& rig,
    const SceneAssetManager& assets) const {
    if (!enabled()) return GizmoHandle::None;
    const glm::vec3 pivot = anchor(rig, assets);
    const float scale = handle_scale(cam, pivot);
    const float aspect = std::max(1.0f, client_w) / std::max(1.0f, client_h);
    const glm::mat4 vp = cam.projection_matrix(aspect, ortho) * cam.view_matrix();
    const glm::vec2 cursor(client_x, client_y);

    glm::vec2 p0{};
    if (!project_point(pivot, vp, client_w, client_h, p0)) return GizmoHandle::None;

    float best_dist = 14.0f;
    GizmoHandle best = GizmoHandle::None;

    /* Check plane handles first when in move mode & all axes allowed using exact 2D projected quad containment! */
    if (mode_ != "rotate" && allowed_axis_ < 0) {
        auto point_in_quad_2d = [](const glm::vec2& pt, const glm::vec2 q[4]) -> bool {
            bool pos = false, neg = false;
            for (int k = 0; k < 4; ++k) {
                const glm::vec2 e = q[(k + 1) & 3] - q[k];
                const glm::vec2 v = pt - q[k];
                const float c = e.x * v.y - e.y * v.x;
                if (c > 1e-4f) pos = true;
                else if (c < -1e-4f) neg = true;
            }
            return !(pos && neg);
        };
        const std::array<std::tuple<GizmoHandle, glm::vec3, glm::vec3>, 3> planes{{
            {GizmoHandle::PlaneXY, {1, 0, 0}, {0, 1, 0}},
            {GizmoHandle::PlaneYZ, {0, 1, 0}, {0, 0, 1}},
            {GizmoHandle::PlaneXZ, {1, 0, 0}, {0, 0, 1}},
        }};
        const float tab_lo = scale * 0.14f;
        const float tab_hi = scale * 0.44f;
        for (const auto& [h, u, v] : planes) {
            glm::vec2 quad[4]{};
            const bool ok =
                project_point(pivot + u * tab_lo + v * tab_lo, vp, client_w, client_h, quad[0]) &&
                project_point(pivot + u * tab_hi + v * tab_lo, vp, client_w, client_h, quad[1]) &&
                project_point(pivot + u * tab_hi + v * tab_hi, vp, client_w, client_h, quad[2]) &&
                project_point(pivot + u * tab_lo + v * tab_hi, vp, client_w, client_h, quad[3]);
            if (ok) {
                const glm::vec2 center = (quad[0] + quad[1] + quad[2] + quad[3]) * 0.25f;
                const float d = glm::length(cursor - center);
                if (point_in_quad_2d(cursor, quad) || d < 10.0f) {
                    const float eff_d = point_in_quad_2d(cursor, quad) ? std::min(d, 4.0f) : d;
                    if (eff_d < best_dist) {
                        best_dist = eff_d;
                        best = h;
                    }
                }
            }
        }
    }

    for (int a = 0; a < 3; ++a) {
        if (allowed_axis_ >= 0 && allowed_axis_ != a) continue;
        if (mode_ == "rotate") {
            const glm::vec3 ax = axis_unit(a);
            const glm::vec3 u = glm::normalize(std::abs(ax.y) < 0.9f ? glm::cross(ax, glm::vec3(0, 1, 0)) : glm::cross(ax, glm::vec3(1, 0, 0)));
            const glm::vec3 v = glm::cross(ax, u);
            const int segs = 24;
            for (int s = 0; s < segs; ++s) {
                const float t0 = 2.0f * kPi * static_cast<float>(s) / static_cast<float>(segs);
                const float t1 = 2.0f * kPi * static_cast<float>(s + 1) / static_cast<float>(segs);
                glm::vec2 q0{}, q1{};
                if (project_point(pivot + (u * std::cos(t0) + v * std::sin(t0)) * scale, vp, client_w, client_h, q0) &&
                    project_point(pivot + (u * std::cos(t1) + v * std::sin(t1)) * scale, vp, client_w, client_h, q1)) {
                    const float d = dist_point_to_segment_2d(cursor, q0, q1);
                    if (d < best_dist) {
                        best_dist = d;
                        best = static_cast<GizmoHandle>(a);
                    }
                }
            }
        } else {
            glm::vec2 p1{};
            if (project_point(pivot + axis_unit(a) * scale, vp, client_w, client_h, p1)) {
                const float d = dist_point_to_segment_2d(cursor, p0, p1);
                if (d < best_dist) {
                    best_dist = d;
                    best = static_cast<GizmoHandle>(a);
                }
            }
        }
    }
    return best;
}

bool TransformGizmoController::pointer_down(
    float client_x,
    float client_y,
    float client_w,
    float client_h,
    const CameraState& cam,
    bool ortho,
    const RigState& rig,
    const SceneAssetManager& assets,
    uint64_t swapchain_generation,
    std::vector<GizmoEvent>& out_events) {
    if (imguizmo_dragging_) return true;
    GizmoHandle h;
    if (const auto& painted = imguizmo_painted_view_; painted) {
        if (!imguizmo_requested() || ortho || allowed_axis_ != painted->axis ||
            painted->rotate != (mode_ == "rotate") ||
            !rig.id_to_index.contains(target_id_) || painted->pivot != imguizmo_anchor(rig, assets) ||
            !same_axis_view(*painted, client_w, client_h, cam, swapchain_generation)) return false;
        imguizmo_dragging_ = imguizmo_.begin(*painted, client_x, client_y);
        if (imguizmo_dragging_) imguizmo_gesture_view_ = painted;
        h = imguizmo_dragging_ ? static_cast<GizmoHandle>(allowed_axis_) : GizmoHandle::None;
    } else {
        h = hit_test(client_x, client_y, client_w, client_h, cam, ortho, rig, assets);
    }
    if (h == GizmoHandle::None) return false;
    const bool visual = has_selected_visual();
    const auto* scene_asset = !visual && !selected_asset_id_.empty() ? assets.find(selected_asset_id_) : nullptr;
    if (!visual && !selected_asset_id_.empty() && !scene_asset) return false;

    active_handle_ = h;
    dragging_ = true;
    dragging_visual_ = visual;
    dragging_asset_ = scene_asset != nullptr;
    drag_pivot_ = imguizmo_gesture_view_ ? imguizmo_gesture_view_->pivot : anchor(rig, assets);
    last_scalar_delta_ = 0.0f;
    last_plane_delta_ = glm::vec3(0.0f);

    if (dragging_visual_) {
        drag_start_visual_pos_ = selected_visual_pos_;
        drag_start_visual_rot_ = selected_visual_rot_deg_;
    } else if (scene_asset) {
        drag_start_asset_pos_ = scene_asset->position;
        drag_start_asset_rot_ = scene_asset->rotation_deg;
    }

    if (!imguizmo_dragging_) capture_drag_origin(client_x, client_y, client_w, client_h, cam, ortho);

    if (dragging_visual_) {
        GizmoEvent ev;
        ev.kind = GizmoEvent::Kind::VisualObjectPose;
        ev.phase = "begin";
        ev.operation = (mode_ == "rotate") ? "rotate" : "move";
        ev.visual_role = selected_visual_role_;
        ev.visual_id = selected_visual_id_;
        ev.asset_pos = selected_visual_pos_;
        ev.asset_rot_deg = selected_visual_rot_deg_;
        out_events.push_back(ev);
    } else if (!dragging_asset_) {
        GizmoEvent ev;
        ev.phase = "begin";
        if (h == GizmoHandle::PlaneXY || h == GizmoHandle::PlaneYZ || h == GizmoHandle::PlaneXZ) {
            ev.kind = GizmoEvent::Kind::Plane;
        } else {
            ev.kind = GizmoEvent::Kind::Axis;
            ev.operation = (mode_ == "rotate") ? "rotate" : "move";
            ev.axis = static_cast<int>(h);
        }
        out_events.push_back(ev);
    }
    return true;
}

void TransformGizmoController::capture_drag_origin(float x, float y, float w, float h, const CameraState& cam, bool ortho) {
    const float aspect = std::max(1.0f, w) / std::max(1.0f, h);
    const Ray ray = unproject_cursor_ray(x, y, w, h, cam.view_matrix(), cam.projection_matrix(aspect, ortho));
    glm::vec3 n(0.0f, 1.0f, 0.0f);
    const auto handle = active_handle_;
    if (handle == GizmoHandle::PlaneXY || handle == GizmoHandle::PlaneYZ || handle == GizmoHandle::PlaneXZ) {
        n = plane_normal(handle);
    } else if (mode_ == "rotate") {
        n = axis_unit(static_cast<int>(handle));
    } else {
        const auto axis = axis_unit(static_cast<int>(handle));
        const auto view = -cam.direction();
        const auto perpendicular = glm::cross(axis, view);
        n = glm::length(perpendicular) > 1e-4f ? glm::normalize(glm::cross(axis, perpendicular)) : view;
    }
    if (!intersect_plane(ray, drag_pivot_, n, drag_start_hit_)) drag_start_hit_ = drag_pivot_;
}

bool TransformGizmoController::move_imguizmo(float x, float y, bool snapped, const CadBlueprintController& cad,
                                            SceneAssetManager& assets,
                                            std::vector<GizmoEvent>& events, std::string& measure) {
    float delta = 0.0f;
    if (!imguizmo_.move(x, y, delta)) {
        cancel(assets, events);
        return true;
    }
    const int axis = static_cast<int>(active_handle_);
    const bool rotate = imguizmo_gesture_view_->rotate;
    char text[64];
    if (rotate) {
        float degrees = delta * kRadToDeg;
        if (snapped || (cad.is_cad() && cad.precision().snap_enabled)) {
            degrees = CadBlueprintController::snap_angle_deg(degrees, cad.precision().angle_step_deg, true);
        }
        // The Qt fixture transform transaction consumes degree deltas.
        delta = degrees;
        std::snprintf(text, sizeof(text), "∠ %c %.1f°", "XYZ"[axis], degrees);
    } else {
        if (snapped) delta = CadBlueprintController::snap_value(delta, cad.precision().grid_step, true);
        std::snprintf(text, sizeof(text), "Δ%c %.2f m", "XYZ"[axis], delta);
    }
    last_scalar_delta_ = delta;
    measure = text;
    GizmoEvent event;
    event.phase = "preview";
    event.operation = rotate ? "rotate" : "move";
    event.axis = axis;
    event.delta = delta;
    events.push_back(std::move(event));
    return true;
}

bool TransformGizmoController::pointer_move(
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
    std::string& out_measure) {
    if (!dragging_) return false;
    if (imguizmo_dragging_) {
        if (ortho || !imguizmo_gesture_view_ ||
            !same_axis_view(*imguizmo_gesture_view_, client_w, client_h, cam, swapchain_generation)) {
            cancel(assets, out_events);
            return true;
        }
        return move_imguizmo(client_x, client_y, shift_snap, cad, assets, out_events, out_measure);
    }
    const float aspect = std::max(1.0f, client_w) / std::max(1.0f, client_h);
    const Ray ray = unproject_cursor_ray(client_x, client_y, client_w, client_h, cam.view_matrix(), cam.projection_matrix(aspect, ortho));
    const bool do_snap = shift_snap || (cad.is_cad() && cad.precision().snap_enabled);

    if (active_handle_ == GizmoHandle::PlaneXY || active_handle_ == GizmoHandle::PlaneYZ || active_handle_ == GizmoHandle::PlaneXZ) {
        glm::vec3 hit{};
        if (!intersect_plane(ray, drag_pivot_, plane_normal(active_handle_), hit)) return true;
        glm::vec3 delta = hit - drag_start_hit_;
        if (active_handle_ == GizmoHandle::PlaneXY) delta.z = 0.0f;
        else if (active_handle_ == GizmoHandle::PlaneYZ) delta.x = 0.0f;
        else delta.y = 0.0f;
        if (do_snap) {
            const float step = cad.precision().grid_step;
            delta.x = CadBlueprintController::snap_value(delta.x, step, true);
            delta.y = CadBlueprintController::snap_value(delta.y, step, true);
            delta.z = CadBlueprintController::snap_value(delta.z, step, true);
        }
        last_plane_delta_ = delta;
        char buf[96];
        std::snprintf(buf, sizeof(buf), "Δ (%.2f, %.2f, %.2f) m", delta.x, delta.y, delta.z);
        out_measure = buf;

        if (dragging_visual_) {
            selected_visual_pos_ = drag_start_visual_pos_ + delta;
            GizmoEvent ev;
            ev.kind = GizmoEvent::Kind::VisualObjectPose;
            ev.phase = "preview";
            ev.operation = "move";
            ev.visual_role = selected_visual_role_;
            ev.visual_id = selected_visual_id_;
            ev.asset_pos = selected_visual_pos_;
            ev.asset_rot_deg = selected_visual_rot_deg_;
            out_events.push_back(ev);
        } else if (dragging_asset_) {
            assets.set_asset_pose(selected_asset_id_, drag_start_asset_pos_ + delta, drag_start_asset_rot_);
        } else {
            GizmoEvent ev;
            ev.kind = GizmoEvent::Kind::Plane;
            ev.phase = "preview";
            ev.plane_delta = delta;
            out_events.push_back(ev);
        }
        return true;
    }

    const int ax_idx = static_cast<int>(active_handle_);
    const glm::vec3 ax = axis_unit(ax_idx);
    if (mode_ == "rotate") {
        glm::vec3 hit{};
        if (!intersect_plane(ray, drag_pivot_, ax, hit)) return true;
        const glm::vec3 v0 = drag_start_hit_ - drag_pivot_;
        const glm::vec3 v1 = hit - drag_pivot_;
        if (glm::length(v0) < 1e-4f || glm::length(v1) < 1e-4f) return true;
        const glm::vec3 u0 = glm::normalize(v0);
        const glm::vec3 u1 = glm::normalize(v1);
        float angle_rad = std::atan2(glm::dot(ax, glm::cross(u0, u1)), glm::clamp(glm::dot(u0, u1), -1.0f, 1.0f));
        float deg = angle_rad * kRadToDeg;
        if (do_snap) deg = CadBlueprintController::snap_angle_deg(deg, cad.precision().angle_step_deg, true);
        angle_rad = deg * kDegToRad;
        last_scalar_delta_ = angle_rad;
        char buf[64];
        std::snprintf(buf, sizeof(buf), "∠ %c %.1f°", "XYZ"[ax_idx], deg);
        out_measure = buf;
        if (dragging_visual_) {
            glm::vec3 rot = drag_start_visual_rot_;
            rot[ax_idx] += deg;
            selected_visual_rot_deg_ = rot;
            GizmoEvent ev;
            ev.kind = GizmoEvent::Kind::VisualObjectPose;
            ev.phase = "preview";
            ev.operation = "rotate";
            ev.axis = ax_idx;
            ev.delta = angle_rad;
            ev.visual_role = selected_visual_role_;
            ev.visual_id = selected_visual_id_;
            ev.asset_pos = selected_visual_pos_;
            ev.asset_rot_deg = selected_visual_rot_deg_;
            out_events.push_back(ev);
        } else if (dragging_asset_) {
            glm::vec3 rot = drag_start_asset_rot_;
            rot[ax_idx] += deg;
            assets.set_asset_pose(selected_asset_id_, drag_start_asset_pos_, rot);
        } else {
            GizmoEvent ev;
            ev.kind = GizmoEvent::Kind::Axis;
            ev.phase = "preview";
            ev.operation = "rotate";
            ev.axis = ax_idx;
            ev.delta = angle_rad;
            out_events.push_back(ev);
        }
    } else {
        const glm::vec3 view_dir = -cam.direction();
        const glm::vec3 perp = glm::cross(ax, view_dir);
        const glm::vec3 n = glm::length(perp) > 1e-4f ? glm::normalize(glm::cross(ax, perp)) : view_dir;
        glm::vec3 hit{};
        if (!intersect_plane(ray, drag_pivot_, n, hit)) return true;
        float delta = glm::dot(hit - drag_start_hit_, ax);
        if (do_snap) delta = CadBlueprintController::snap_value(delta, cad.precision().grid_step, true);
        last_scalar_delta_ = delta;
        char buf[64];
        std::snprintf(buf, sizeof(buf), "Δ%c %.2f m", "XYZ"[ax_idx], delta);
        out_measure = buf;
        if (dragging_visual_) {
            selected_visual_pos_ = drag_start_visual_pos_ + ax * delta;
            GizmoEvent ev;
            ev.kind = GizmoEvent::Kind::VisualObjectPose;
            ev.phase = "preview";
            ev.operation = "move";
            ev.axis = ax_idx;
            ev.delta = delta;
            ev.visual_role = selected_visual_role_;
            ev.visual_id = selected_visual_id_;
            ev.asset_pos = selected_visual_pos_;
            ev.asset_rot_deg = selected_visual_rot_deg_;
            out_events.push_back(ev);
        } else if (dragging_asset_) {
            assets.set_asset_pose(selected_asset_id_, drag_start_asset_pos_ + ax * delta, drag_start_asset_rot_);
        } else {
            GizmoEvent ev;
            ev.kind = GizmoEvent::Kind::Axis;
            ev.phase = "preview";
            ev.operation = "move";
            ev.axis = ax_idx;
            ev.delta = delta;
            out_events.push_back(ev);
        }
    }
    return true;
}

bool TransformGizmoController::pointer_up(
    SceneAssetManager& assets,
    std::vector<GizmoEvent>& out_events,
    std::string& out_measure) {
    if (!dragging_) return false;
    out_measure.clear();
    if (dragging_visual_) {
        GizmoEvent ev;
        ev.kind = GizmoEvent::Kind::VisualObjectPose;
        ev.phase = "commit";
        ev.operation = (mode_ == "rotate") ? "rotate" : "move";
        ev.visual_role = selected_visual_role_;
        ev.visual_id = selected_visual_id_;
        ev.asset_pos = selected_visual_pos_;
        ev.asset_rot_deg = selected_visual_rot_deg_;
        out_events.push_back(ev);
    } else if (dragging_asset_) {
        if (const auto* a = assets.find(selected_asset_id_)) {
            GizmoEvent ev;
            ev.kind = GizmoEvent::Kind::SceneAssetPose;
            ev.asset_id = selected_asset_id_;
            ev.asset_pos = a->position;
            ev.asset_rot_deg = a->rotation_deg;
            out_events.push_back(ev);
        }
    } else if (active_handle_ == GizmoHandle::PlaneXY || active_handle_ == GizmoHandle::PlaneYZ || active_handle_ == GizmoHandle::PlaneXZ) {
        GizmoEvent ev;
        ev.kind = GizmoEvent::Kind::Plane;
        ev.phase = "commit";
        ev.plane_delta = last_plane_delta_;
        out_events.push_back(ev);
    } else {
        GizmoEvent ev;
        ev.kind = GizmoEvent::Kind::Axis;
        ev.phase = "commit";
        ev.operation = (mode_ == "rotate") ? "rotate" : "move";
        ev.axis = static_cast<int>(active_handle_);
        ev.delta = last_scalar_delta_;
        out_events.push_back(ev);
    }
    dragging_ = false;
    dragging_asset_ = false;
    dragging_visual_ = false;
    active_handle_ = GizmoHandle::None;
    return true;
}

bool TransformGizmoController::release_imguizmo(float x, float y, float w, float h, const CameraState& cam,
                                                  uint64_t swapchain_generation) {
    if (!imguizmo_dragging_) return true;
    if (!imguizmo_gesture_view_ || !same_axis_view(*imguizmo_gesture_view_, w, h, cam, swapchain_generation)) return false;
    imguizmo_.end(x, y);
    imguizmo_dragging_ = false;
    imguizmo_gesture_view_.reset();
    return true;
}

void TransformGizmoController::append_3d_lines(
    const CameraState& cam,
    const RigState& rig,
    const SceneAssetManager& assets,
    std::vector<OverlayLineVertex>& out) const {
    if (!enabled()) return;
    const glm::vec3 pivot = anchor(rig, assets);
    const float s = handle_scale(cam, pivot);
    auto push_seg = [&](const glm::vec3& a, const glm::vec3& b, const glm::vec4& c) {
        out.push_back({{a.x, a.y, a.z}, {c.r, c.g, c.b, c.a}});
        out.push_back({{b.x, b.y, b.z}, {c.r, c.g, c.b, c.a}});
    };
    const glm::vec4 colors[3] = {
        {0.96f, 0.28f, 0.32f, 1.0f},
        {0.24f, 0.85f, 0.45f, 1.0f},
        {0.25f, 0.58f, 0.98f, 1.0f},
    };
    const glm::vec4 highlight(1.0f, 0.92f, 0.25f, 1.0f);

    for (int a = 0; a < 3; ++a) {
        if (allowed_axis_ >= 0 && allowed_axis_ != a) continue;
        const bool hot = (active_handle_ == static_cast<GizmoHandle>(a)) || (hover_handle_ == static_cast<GizmoHandle>(a));
        const glm::vec4 c = hot ? highlight : colors[a];
        const glm::vec3 ax = axis_unit(a);
        if (mode_ == "rotate") {
            const glm::vec3 u = glm::normalize(std::abs(ax.y) < 0.9f ? glm::cross(ax, glm::vec3(0, 1, 0)) : glm::cross(ax, glm::vec3(1, 0, 0)));
            const glm::vec3 v = glm::cross(ax, u);
            const int segs = 32;
            for (int i = 0; i < segs; ++i) {
                const float t0 = 2.0f * kPi * static_cast<float>(i) / static_cast<float>(segs);
                const float t1 = 2.0f * kPi * static_cast<float>(i + 1) / static_cast<float>(segs);
                push_seg(pivot + (u * std::cos(t0) + v * std::sin(t0)) * s,
                         pivot + (u * std::cos(t1) + v * std::sin(t1)) * s, c);
            }
        } else {
            const glm::vec3 tip = pivot + ax * s;
            push_seg(pivot, tip, c);
            const glm::vec3 u = glm::normalize(std::abs(ax.y) < 0.9f ? glm::cross(ax, glm::vec3(0, 1, 0)) : glm::cross(ax, glm::vec3(1, 0, 0)));
            const glm::vec3 v = glm::cross(ax, u);
            const float head = s * 0.16f;
            const float r = s * 0.06f;
            push_seg(tip, tip - ax * head + u * r, c);
            push_seg(tip, tip - ax * head - u * r, c);
            push_seg(tip, tip - ax * head + v * r, c);
            push_seg(tip, tip - ax * head - v * r, c);
        }
    }

    if (mode_ != "rotate" && allowed_axis_ < 0) {
        const float p0 = s * 0.22f;
        const float p1 = s * 0.40f;
        const std::array<std::tuple<GizmoHandle, glm::vec3, glm::vec3, glm::vec4>, 3> planes{{
            {GizmoHandle::PlaneXY, {1, 0, 0}, {0, 1, 0}, {0.35f, 0.72f, 0.98f, 0.9f}},
            {GizmoHandle::PlaneYZ, {0, 1, 0}, {0, 0, 1}, {0.96f, 0.45f, 0.35f, 0.9f}},
            {GizmoHandle::PlaneXZ, {1, 0, 0}, {0, 0, 1}, {0.35f, 0.90f, 0.50f, 0.9f}},
        }};
        for (const auto& [h, u, v, col] : planes) {
            const glm::vec4 c = (active_handle_ == h) ? highlight : col;
            const glm::vec3 a = pivot + u * p0 + v * p0;
            const glm::vec3 b = pivot + u * p1 + v * p0;
            const glm::vec3 d = pivot + u * p1 + v * p1;
            const glm::vec3 e = pivot + u * p0 + v * p1;
            push_seg(a, b, c);
            push_seg(b, d, c);
            push_seg(d, e, c);
            push_seg(e, a, c);
        }
    }
}

nlohmann::json TransformGizmoController::inspect(const RigState& rig, const SceneAssetManager& assets) const {
    const glm::vec3 a = anchor(rig, assets);
    return nlohmann::json{
        {"mode", mode_},
        {"axis", allowed_axis_},
        {"target", target_id_.empty() ? nlohmann::json(nullptr) : nlohmann::json(target_id_)},
        {"tool", tool_name_},
        {"enabled", enabled()},
        {"helperVisible", enabled()},
        {"dragging", dragging_},
        {"pivot", {a.x, a.y, a.z}},
        {"anchor", {a.x, a.y, a.z}},
        {"active", dragging_},
        {"imguizmoVisible", imguizmo_painted_view_.has_value()},
        {"imguizmoPaintedAxis", imguizmo_painted_view_ ? imguizmo_painted_view_->axis : -1},
        {"imguizmoPaintedGeneration", imguizmo_painted_view_ ? imguizmo_painted_view_->swapchain_generation : 0},
        {"imguizmoPaintedOperation", imguizmo_painted_view_ ? (imguizmo_painted_view_->rotate ? "rotate" : "move") : ""},
        {"imguizmoHits", imguizmo_.hits()},
        {"imguizmoMoved", imguizmo_.moves()},
    };
}

} // namespace e3d::dx12
