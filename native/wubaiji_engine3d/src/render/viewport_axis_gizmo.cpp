#include "render/viewport_axis_gizmo.hpp"

#include "imgui.h"
#include "ImGuizmo.h"
#include <glm/gtc/type_ptr.hpp>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <mutex>
#include <numbers>

namespace ImGuizmo {
struct Context;
Context* CreatePrivateContext();
void DestroyPrivateContext(Context*);
Context* SetPrivateContext(Context*);
void CancelPrivateGesture();
bool DrawPrivateAxis(const float*, const float*, const float*, int, bool);
bool DrawPrivateRotation(const float*, const float*, const float*, int, bool);
}

namespace e3d::dx12 {
namespace {

class ContextScope {
public:
    ContextScope(ImGuiContext* gui, ImGuizmo::Context* gizmo)
        : gui_(ImGui::GetCurrentContext()), gizmo_(ImGuizmo::SetPrivateContext(gizmo)) {
        ImGui::SetCurrentContext(gui);
    }
    ~ContextScope() {
        ImGuizmo::SetPrivateContext(gizmo_);
        ImGui::SetCurrentContext(gui_);
    }

private:
    ImGuiContext* gui_;
    ImGuizmo::Context* gizmo_;
};

glm::mat4 translation(const glm::vec3& pivot) {
    glm::mat4 model(1.0f);
    model[3] = glm::vec4(pivot, 1.0f);
    return model;
}

bool inside(const AxisGizmoView& view, float x, float y) {
    return std::isfinite(x) && std::isfinite(y) && x >= 0 && x < view.width && y >= 0 && y < view.height;
}

void configure(const AxisGizmoView& view) {
    ImGuizmo::BeginFrame();
    ImGuizmo::SetRect(0, 0, view.width, view.height);
    ImGuizmo::SetOrthographic(false);
    ImGuizmo::AllowAxisFlip(false);
    ImGuizmo::SetGizmoSizeClipSpace(0.12f);
}

ImVec4 axis_color(float r, float g, float b, bool linear) {
    const auto transfer = [linear](float v) {
        if (!linear) return v;
        return v <= 0.04045f ? v / 12.92f : std::pow((v + 0.055f) / 1.055f, 2.4f);
    };
    return {transfer(r), transfer(g), transfer(b), 1.0f};
}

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

} // namespace

struct ViewportAxisGizmo::State {
    ImGuiContext* gui = input_context();
    ImGuizmo::Context* input = ImGuizmo::CreatePrivateContext();
    ImGuizmo::Context* paint = ImGuizmo::CreatePrivateContext();
    AxisGizmoView gesture{};
    glm::mat4 current{1.0f};
    float previous_angle = 0.0f;
    float total_angle = 0.0f;
    uint64_t hits = 0;
    uint64_t moves = 0;
    std::chrono::steady_clock::time_point last_sample_time_{};

    ~State() {
        ImGuizmo::DestroyPrivateContext(input);
        ImGuizmo::DestroyPrivateContext(paint);
        ImGui::DestroyContext(gui);
    }

    struct Result { bool using_axis; bool changed; };

    Result sample(float x, float y, bool pressed) {
        ContextScope scope(gui, input);
        auto& io = ImGui::GetIO();
        io.DisplaySize = {gesture.width, gesture.height};
        const auto now = std::chrono::steady_clock::now();
        float dt = 1.0f / 60.0f;
        if (last_sample_time_.time_since_epoch().count() != 0) {
            dt = std::clamp(std::chrono::duration<float>(now - last_sample_time_).count(), 0.001f, 0.1f);
        }
        last_sample_time_ = now;
        io.DeltaTime = dt;
        io.AddMousePosEvent(x, y);
        io.AddMouseButtonEvent(0, pressed);
        ImGui::NewFrame();
        configure(gesture);
        const auto operation = gesture.rotate ? ImGuizmo::ROTATE_X : ImGuizmo::TRANSLATE_X;
        const auto op = static_cast<ImGuizmo::OPERATION>(operation << gesture.axis);
        ImGuizmo::PushID(gesture.axis + 1);
        const bool changed = ImGuizmo::Manipulate(glm::value_ptr(gesture.view), glm::value_ptr(gesture.projection),
                                                 op, ImGuizmo::WORLD, glm::value_ptr(current));
        const bool active = ImGuizmo::IsUsing();
        ImGuizmo::PopID();
        ImGui::EndFrame();
        return {active, changed};
    }

    bool rotation_delta(float& out) {
        // In a world-axis rotation each cyclic basis pair carries cosine and signed sine.
        const int reference = (gesture.axis + 1) % 3;
        const int perpendicular = (gesture.axis + 2) % 3;
        const float sine = current[reference][perpendicular];
        const float cosine = current[reference][reference];
        if (!std::isfinite(sine) || !std::isfinite(cosine) ||
            sine * sine + cosine * cosine < 0.5f) return false;
        const float angle = std::atan2(sine, cosine);
        total_angle += std::remainder(angle - previous_angle, 2.0f * std::numbers::pi_v<float>);
        previous_angle = angle;
        out = total_angle;
        return std::isfinite(out);
    }
};

ViewportAxisGizmo::ViewportAxisGizmo() = default;
ViewportAxisGizmo::~ViewportAxisGizmo() = default;

bool ViewportAxisGizmo::begin(const AxisGizmoView& view, float x, float y) {
    if (!inside(view, x, y)) return false;
    if (!state_) state_ = std::make_unique<State>();
    state_->gesture = view;
    state_->current = translation(view.pivot);
    state_->previous_angle = 0.0f;
    state_->total_angle = 0.0f;
    state_->sample(x, y, false); // Prime the actual ImGui window for synchronous hit.
    if (state_->sample(x, y, true).using_axis) {
        ++state_->hits;
        return true;
    }
    state_->sample(x, y, false);
    return false;
}

bool ViewportAxisGizmo::move(float x, float y, float& delta) {
    if (!state_ || !std::isfinite(x) || !std::isfinite(y)) return false;
    const auto result = state_->sample(x, y, true);
    if (!result.using_axis) return false;
    if (state_->gesture.rotate) {
        if (!state_->rotation_delta(delta)) return false;
    } else {
        const glm::vec3 displacement = glm::vec3(state_->current[3]) - state_->gesture.pivot;
        if (!std::isfinite(displacement.x) || !std::isfinite(displacement.y) ||
            !std::isfinite(displacement.z)) return false;
        delta = displacement[state_->gesture.axis];
    }
    if (result.changed) ++state_->moves;
    return true;
}

void ViewportAxisGizmo::end(float x, float y) {
    if (state_ && std::isfinite(x) && std::isfinite(y)) state_->sample(x, y, false);
    cancel();
}

void ViewportAxisGizmo::cancel() {
    if (!state_) return;
    ContextScope scope(state_->gui, state_->input);
    ImGuizmo::CancelPrivateGesture();
    ImGui::GetIO().ClearInputMouse();
}

bool ViewportAxisGizmo::draw(const AxisGizmoView& view, float dpi, bool linear, bool selected) {
    if (!state_) state_ = std::make_unique<State>();
    ContextScope scope(ImGui::GetCurrentContext(), state_->paint);
    configure(view);
    auto& style = ImGuizmo::GetStyle();
    style.CenterCircleSize = 0;
    const float stroke_dpi = std::clamp(dpi, 0.8f, 2.0f);
    const auto model = translation(view.pivot);
    const auto draw = view.rotate ? ImGuizmo::DrawPrivateRotation : ImGuizmo::DrawPrivateAxis;
    const auto paint = [&] {
        return draw(glm::value_ptr(view.view), glm::value_ptr(view.projection), glm::value_ptr(model),
                    view.axis, selected);
    };
    const glm::vec3 colors[3] = {{0.98f, 0.32f, 0.36f}, {0.31f, 0.88f, 0.48f}, {0.30f, 0.65f, 1.0f}};
    const ImVec4 outline = axis_color(0.055f, 0.067f, 0.09f, linear);
    for (int slot : {ImGuizmo::DIRECTION_X, ImGuizmo::DIRECTION_Y, ImGuizmo::DIRECTION_Z, ImGuizmo::SELECTION})
        style.Colors[slot] = outline;
    style.TranslationLineThickness = (selected ? 3.2f : 2.75f) * stroke_dpi;
    style.RotationLineThickness = (selected ? 3.35f : 2.85f) * stroke_dpi;
    style.TranslationLineArrowSize = (selected ? 6.0f : 5.5f) * stroke_dpi;
    if (!paint()) return false;
    for (int axis = 0; axis < 3; ++axis) {
        const auto c = colors[axis];
        style.Colors[ImGuizmo::DIRECTION_X + axis] = axis_color(c.r, c.g, c.b, linear);
    }
    const auto active = glm::mix(colors[std::clamp(view.axis, 0, 2)], glm::vec3(1.0f), 0.36f);
    style.Colors[ImGuizmo::SELECTION] = axis_color(active.r, active.g, active.b, linear);
    style.TranslationLineThickness = (selected ? 1.95f : 1.55f) * stroke_dpi;
    style.RotationLineThickness = (selected ? 2.05f : 1.65f) * stroke_dpi;
    style.TranslationLineArrowSize = (selected ? 4.6f : 4.2f) * stroke_dpi;
    return paint();
}

uint64_t ViewportAxisGizmo::hits() const { return state_ ? state_->hits : 0; }
uint64_t ViewportAxisGizmo::moves() const { return state_ ? state_->moves : 0; }

} // namespace e3d::dx12
