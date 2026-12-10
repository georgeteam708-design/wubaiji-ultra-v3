#include "render/viewport_view_cube.hpp"

#include "imgui.h"
#include "ImGuizmo.h"
#include <glm/gtc/type_ptr.hpp>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <mutex>

namespace ImGuizmo {
struct Context;
Context* CreatePrivateContext();
void DestroyPrivateContext(Context*);
Context* SetPrivateContext(Context*);
void CancelPrivateViewCube();
void SetPrivateViewCubeMode(bool passive, const ImU32* negative_colors);
int TakePrivateViewCubePanel();
}

namespace e3d::dx12 {
namespace {

class ContextScope {
public:
    ContextScope(ImGuiContext* gui, ImGuizmo::Context* cube)
        : gui_(ImGui::GetCurrentContext()), cube_(ImGuizmo::SetPrivateContext(cube)) {
        ImGui::SetCurrentContext(gui);
    }
    ~ContextScope() {
        ImGuizmo::SetPrivateContext(cube_);
        ImGui::SetCurrentContext(gui_);
    }
private:
    ImGuiContext* gui_;
    ImGuizmo::Context* cube_;
};

ImGuiContext* input_context() {
    static std::mutex font_lock;
    const std::lock_guard lock(font_lock);
    auto* previous = ImGui::GetCurrentContext();
    auto* context = ImGui::CreateContext();
    ImGui::SetCurrentContext(context);
    auto& io = ImGui::GetIO();
    io.IniFilename = nullptr;
    io.LogFilename = nullptr;
    io.ConfigInputTrickleEventQueue = false;
    unsigned char* pixels = nullptr;
    int width = 0, height = 0;
    io.Fonts->GetTexDataAsRGBA32(&pixels, &width, &height);
    io.Fonts->SetTexID(ImTextureID(1));
    ImGui::SetCurrentContext(previous);
    return context;
}

constexpr float kHalfSize = 38.0f;
constexpr float kCenterMargin = 56.0f;

ImVec2 cube_position(const ViewCubeFrame& frame, float dpi) {
    return {frame.width - (kCenterMargin + kHalfSize) * dpi, (kCenterMargin - kHalfSize) * dpi};
}

bool valid(const ViewCubeFrame& frame, float dpi) {
    return std::isfinite(dpi) && dpi > 0.0f &&
        frame.width >= 140.0f * dpi && frame.height >= 140.0f * dpi &&
        frame.swapchain_generation > 0 &&
        std::isfinite(frame.camera.yaw_radians) && std::isfinite(frame.camera.pitch_radians) &&
        std::isfinite(frame.camera.distance) && frame.camera.distance > 0.0f;
}

bool inside(const ViewCubeFrame& frame, float x, float y) {
    const auto position = cube_position(frame, 1.0f);
    return x >= position.x && x < position.x + 2.0f * kHalfSize &&
        y >= position.y && y < position.y + 2.0f * kHalfSize;
}

ImVec4 color(float r, float g, float b, bool linear, float alpha = 1.0f) {
    const auto transfer = [linear](float value) {
        return linear ? std::pow((value + 0.055f) / 1.055f, 2.4f) : value;
    };
    return {transfer(r), transfer(g), transfer(b), alpha};
}

glm::mat4 draw_cube(const ViewCubeFrame& frame, float dpi, bool passive, bool linear) {
    ImGuizmo::BeginFrame();
    ImGuizmo::SetRect(0, 0, frame.width, frame.height);
    ImGuizmo::SetOrthographic(false);
    auto& style = ImGuizmo::GetStyle();
    style.Colors[ImGuizmo::DIRECTION_X] = color(.96f, .28f, .30f, linear, .98f);
    style.Colors[ImGuizmo::DIRECTION_Y] = color(.34f, .90f, .38f, linear, .98f);
    style.Colors[ImGuizmo::DIRECTION_Z] = color(.30f, .62f, .98f, linear, .98f);
    style.Colors[ImGuizmo::SELECTION] = color(1.f, .95f, .65f, linear);
    const ImU32 negative_colors[] = {
        ImGui::ColorConvertFloat4ToU32(color(.62f, .22f, .24f, linear, .80f)),
        ImGui::ColorConvertFloat4ToU32(color(.22f, .56f, .26f, linear, .80f)),
        ImGui::ColorConvertFloat4ToU32(color(.20f, .38f, .64f, linear, .80f)),
    };
    ImGuizmo::SetPrivateViewCubeMode(passive, negative_colors);
    auto view = frame.camera.view_matrix();
    const auto projection = frame.camera.projection_matrix(frame.width / frame.height);
    glm::mat4 origin(1.0f);
    origin[3] = glm::vec4(frame.camera.target, 1.0f);
    ImGuizmo::ViewManipulate(glm::value_ptr(view), glm::value_ptr(projection),
                            ImGuizmo::ROTATE, ImGuizmo::WORLD, glm::value_ptr(origin), frame.camera.distance,
                            cube_position(frame, dpi), ImVec2(2.0f * kHalfSize * dpi, 2.0f * kHalfSize * dpi),
                            ImGui::ColorConvertFloat4ToU32(color(.055f, .071f, .102f, linear, .16f)));
    return view;
}

std::optional<CameraState> camera_from_view(const CameraState& camera, const glm::mat4& view) {
    if (view == camera.view_matrix()) return std::nullopt;
    const glm::vec3 direction = glm::vec3(glm::inverse(view)[2]);
    const float horizontal = std::hypot(direction.x, direction.z);
    const float length = std::hypot(horizontal, direction.y);
    if (!std::isfinite(length) || length < 1e-6f) return std::nullopt;
    if (glm::length(direction / length - camera.direction()) < 1e-6f) return std::nullopt;
    auto output = camera;
    output.yaw_radians = horizontal > 1e-6f ? std::atan2(direction.x, direction.z) : 0.0f;
    output.pitch_radians = std::atan2(direction.y, horizontal);
    return output;
}

} // namespace

bool same_view_cube_camera(const CameraState& left, const CameraState& right) {
    return left.target == right.target && left.distance == right.distance &&
        left.yaw_radians == right.yaw_radians && left.pitch_radians == right.pitch_radians &&
        left.vertical_fov_radians == right.vertical_fov_radians &&
        left.near_plane == right.near_plane && left.far_plane == right.far_plane;
}

bool view_cube_contains(const ViewCubeFrame& logical, float x, float y) {
    return inside(logical, x, y);
}

const char* view_cube_face_name(int upstream_panel) {
    switch (upstream_panel) {
    case 4: return "+X";
    case 22: return "-X";
    case 10: return "+Y";
    case 16: return "-Y";
    case 12: return "+Z";
    case 14: return "-Z";
    default: return nullptr;
    }
}

struct ViewportViewCube::State {
    ImGuiContext* gui = input_context();
    ImGuizmo::Context* input = ImGuizmo::CreatePrivateContext();
    ImGuizmo::Context* paint = ImGuizmo::CreatePrivateContext();
    float width = 0.0f;
    float height = 0.0f;
    uint64_t generation = 0;
    float last_x = 0.0f;
    float last_y = 0.0f;
    bool active = false;
    std::chrono::steady_clock::time_point last_sample_time_{};

    ~State() {
        ImGuizmo::DestroyPrivateContext(input);
        ImGuizmo::DestroyPrivateContext(paint);
        ImGui::DestroyContext(gui);
    }

    bool matches(const ViewCubeFrame& frame, float x, float y) const {
        return active && frame.swapchain_generation == generation &&
            std::abs(frame.width - width) < 0.5f && std::abs(frame.height - height) < 0.5f &&
            std::isfinite(x) && std::isfinite(y) && valid(frame, 1.0f);
    }

    ViewCubeUpdate sample(const ViewCubeFrame& frame, float x, float y, bool pressed) {
        ContextScope scope(gui, input);
        auto& io = ImGui::GetIO();
        io.DisplaySize = {frame.width, frame.height};
        const auto now = std::chrono::steady_clock::now();
        float dt = 1.0f / 60.0f;
        if (last_sample_time_.time_since_epoch().count() != 0) {
            dt = std::clamp(std::chrono::duration<float>(now - last_sample_time_).count(), 0.001f, 0.1f);
        }
        last_sample_time_ = now;
        io.DeltaTime = dt;
        last_x = x;
        last_y = y;
        io.AddMousePosEvent(x, y);
        io.AddMouseButtonEvent(0, pressed);
        ImGui::NewFrame();
        const auto view = draw_cube(frame, 1.0f, false, false);
        active = ImGuizmo::IsUsingViewManipulate();
        const int panel = ImGuizmo::TakePrivateViewCubePanel();
        ImGui::EndFrame();
        return {camera_from_view(frame.camera, view), panel};
    }
};

ViewportViewCube::ViewportViewCube() = default;
ViewportViewCube::~ViewportViewCube() = default;

bool ViewportViewCube::paint(const ViewCubeFrame& physical, float dpi, bool linear) {
    if (!valid(physical, dpi)) return false;
    if (!state_) state_ = std::make_unique<State>();
    ContextScope scope(ImGui::GetCurrentContext(), state_->paint);
    const auto* list = ImGui::GetForegroundDrawList();
    const int before = list->VtxBuffer.Size;
    draw_cube(physical, dpi, true, linear);
    return list->VtxBuffer.Size > before;
}

bool ViewportViewCube::begin(const ViewCubeFrame& logical, float x, float y) {
    if (!valid(logical, 1.0f) || !inside(logical, x, y)) return false;
    if (!state_) state_ = std::make_unique<State>();
    cancel();
    state_->width = logical.width;
    state_->height = logical.height;
    state_->generation = logical.swapchain_generation;
    state_->sample(logical, x, y, false);
    state_->sample(logical, x, y, true);
    return state_->active;
}

ViewCubeUpdate ViewportViewCube::move(const ViewCubeFrame& logical, float x, float y) {
    if (state_ && state_->matches(logical, x, y)) return state_->sample(logical, x, y, true);
    cancel();
    return {};
}

ViewCubeUpdate ViewportViewCube::end(const ViewCubeFrame& logical, float x, float y) {
    if (!state_ || !state_->matches(logical, x, y) || !inside(logical, x, y)) {
        cancel();
        return {};
    }
    // A release with no corresponding move sample must not activate a different panel.
    if (x != state_->last_x || y != state_->last_y) {
        auto update = state_->sample(logical, x, y, true);
        cancel();
        return update;
    }
    auto result = state_->sample(logical, x, y, false);
    cancel();
    return result;
}

void ViewportViewCube::cancel() {
    if (!state_) return;
    ContextScope scope(state_->gui, state_->input);
    ImGuizmo::CancelPrivateViewCube();
    ImGui::GetIO().ClearInputMouse();
    state_->active = false;
}
bool ViewportViewCube::active() const {
    return state_ && state_->active;
}

} // namespace e3d::dx12
