#pragma once

#include <glm/glm.hpp>

#include <cstdint>
#include <memory>

namespace e3d::dx12 {

struct AxisGizmoView {
    glm::mat4 view;
    glm::mat4 projection;
    glm::vec3 pivot;
    float width;
    float height;
    int axis;
    uint64_t swapchain_generation;
    bool rotate = false;
};

class ViewportAxisGizmo {
public:
    ViewportAxisGizmo();
    ~ViewportAxisGizmo();
    bool begin(const AxisGizmoView& view, float x, float y);
    bool move(float x, float y, float& delta);
    void end(float x, float y);
    void cancel();
    bool draw(const AxisGizmoView& view, float dpi, bool linear, bool selected);
    uint64_t hits() const;
    uint64_t moves() const;

private:
    struct State;
    std::unique_ptr<State> state_;
};

} // namespace e3d::dx12
