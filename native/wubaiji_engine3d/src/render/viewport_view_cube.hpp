#pragma once

#include "core/math_types.hpp"
#include <cstdint>
#include <memory>
#include <optional>

namespace e3d::dx12 {

struct ViewCubeFrame {
    CameraState camera;
    float width;
    float height;
    uint64_t swapchain_generation;
};

struct ViewCubeUpdate {
    std::optional<CameraState> camera;
    int released_panel = -1;
};

bool same_view_cube_camera(const CameraState& left, const CameraState& right);
bool view_cube_contains(const ViewCubeFrame& logical, float x, float y);
const char* view_cube_face_name(int upstream_panel);

class ViewportViewCube {
public:
    ViewportViewCube();
    ~ViewportViewCube();

    bool paint(const ViewCubeFrame& physical, float dpi, bool linear);
    bool begin(const ViewCubeFrame& logical, float x, float y);
    ViewCubeUpdate move(const ViewCubeFrame& logical, float x, float y);
    ViewCubeUpdate end(const ViewCubeFrame& logical, float x, float y);
    void cancel();
    bool active() const;

private:
    struct State;
    std::unique_ptr<State> state_;
};

} // namespace e3d::dx12
