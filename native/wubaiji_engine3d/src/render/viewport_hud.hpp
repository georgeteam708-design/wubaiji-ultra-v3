#pragma once

#include "rhi/dx12_device.hpp"
#include "core/math_types.hpp"
#include "interaction/camera_navigator.hpp"

#include <glm/mat4x4.hpp>
#include <glm/vec2.hpp>
#include <array>
#include <span>
#include <string>
#include <string_view>
#include <unordered_set>
#include <vector>

struct ImDrawList;
struct ImFont;
struct ImFontAtlas;
struct ImGuiContext;
struct ImPlotContext;

namespace e3d::dx12 {

struct RigState;
struct AxisGizmoView;
struct ViewCubeFrame;
struct VisualSceneData;
struct VirtualFillPoint;
struct OverlayLineVertex;
class DeviceModelLibrary;
class SceneAssetManager;
class ViewportViewCube;
class TransformGizmoController;

struct CircleSelectOverlay {
    bool active = false;
    float cx = 0.0f;
    float cy = 0.0f;
    float radius = 36.0f;
};

struct LassoSelectOverlay {
    bool active = false;
    std::vector<glm::vec2> points;
};

struct VisualObjectRef {
    std::string role;
    std::string id;
    bool empty() const { return role.empty() || id.empty(); }
    bool operator==(const VisualObjectRef& o) const { return role == o.role && id == o.id; }
};

struct SpatialPointMarker {
    glm::vec3 position;
    float diameter_px = 4.0f;
};

// View-space centres and radii, projected without the temporal jitter.
void append_orbit_focus(std::span<const glm::vec4> spheres, glm::vec2 viewport, float focal_px,
                        float dpi, bool linear, std::vector<OverlayLineVertex>& lines);

struct ViewportHudFrame {
    const RigState& rig;
    const std::unordered_set<std::string>* selected_ids;
    glm::mat4 view_projection;
    uint32_t width;
    uint32_t height;
    float dpi_scale;
    float delta_seconds;
    bool avoid_view_axes;
    bool show_names;
    bool show_frame_timing;
    const AxisGizmoView* axis_view;
    const TransformGizmoController* gizmo;
    const ViewCubeFrame* view_cube_frame;
    ViewportViewCube* view_cube;
    // Round 5 Commercial Selection Grammar & Volumetric 3D Gizmos
    bool show_volumetric_overlay = false;
    bool show_selection_outline = true;
    bool show_gizmos = true;
    bool show_frustums = true;
    bool cat_lights = true;
    bool cat_lasers = true;
    bool cat_drones = true;
    bool cat_fireworks = true;
    bool cat_projectors = true;
    bool ortho = false;
    const CameraState* camera = nullptr;
    const DeviceModelLibrary* models = nullptr;
    const SceneAssetManager* scene_assets = nullptr;
    const VisualSceneData* visual_scene = nullptr;
    const std::vector<VirtualFillPoint>* virtual_fill_points = nullptr;
    const std::unordered_set<std::string>* isolated_ids = nullptr;
    const std::unordered_set<std::string>* preview_selected_ids = nullptr;
    const std::vector<VisualObjectRef>* preview_selected_visuals = nullptr;
    const std::string* hovered_fixture_id = nullptr;
    const VisualObjectRef* hovered_visual_object = nullptr;
    const VisualObjectRef* selected_visual_object = nullptr;
    int preview_modifier_mode = 0;
    glm::vec2 cursor_xy{0.0f};
    MarqueeBox marquee{};
    const CircleSelectOverlay* circle_select = nullptr;
    const LassoSelectOverlay* lasso_select = nullptr;
    bool selection_handle_visible = false;
    glm::vec2 selection_handle_xy{0.0f};
    bool selection_handle_over_curve = false;
    const std::string* measure_text = nullptr;
    std::string_view modal_operation{};
    int modal_axis = -1;
    float modal_value = 0.0f;
    const std::array<glm::vec3, 3>* modal_axes = nullptr;
    std::span<const SpatialPointMarker> spatial_point_markers;
};

class ViewportHud {
public:
    void shutdown();
    bool prepare(Dx12Device& device, DXGI_FORMAT format, const ViewportHudFrame& frame);
    void draw(ID3D12GraphicsCommandList* command);
    bool names_recorded() const { return names_recorded_; }
    bool names_failed() const { return names_failed_; }
    uint64_t resource_generation() const { return resource_generation_; }
    bool view_cube_prepared() const { return view_cube_prepared_; }
    bool view_cube_recorded() const { return view_cube_recorded_; }
    void record_frame_time(float milliseconds);
    void clear_frame_timing();
    void reset_names_atlas() {
        names_atlas_failed_ = false;
        names_atlas_needs_rebuild_ = true;
        names_atlas_retries_ = 0;
    }
    uint64_t frames_drawn() const { return names_frames_drawn_; }
    uint64_t timing_frames_drawn() const { return timing_frames_drawn_; }
    int frame_time_count() const { return frame_time_count_; }
    bool uses_windows_font() const { return uses_windows_font_; }

private:
    bool initialize(Dx12Device& device, DXGI_FORMAT format);
    bool draw_frame_timing(const ViewportHudFrame& frame, bool linear);
    static constexpr int kFrameTimeSamples = 120;
    DescriptorHeapAllocator descriptors_;
    ImGuiContext* context_ = nullptr;
    ImPlotContext* timing_context_ = nullptr;
    DXGI_FORMAT format_ = DXGI_FORMAT_UNKNOWN;
    uint32_t descriptors_in_use_ = 0;
    std::array<float, kFrameTimeSamples> frame_times_{};
    int frame_time_count_ = 0;
    int frame_time_next_ = 0;
    uint64_t names_frames_drawn_ = 0;
    uint64_t timing_frames_drawn_ = 0;
    bool view_cube_prepared_ = false;
    bool view_cube_recorded_ = false;
    ImFontAtlas* names_atlas_ = nullptr;
    ImFont* names_font_ = nullptr;
    bool names_atlas_failed_ = false;
    bool names_atlas_needs_rebuild_ = false;
    uint32_t names_atlas_retries_ = 0;
    ImDrawList* names_draw_list_ = nullptr;
    unsigned names_first_index_ = 0;
    unsigned names_end_index_ = 0;
    uint64_t resource_generation_ = 0;
    bool names_prepared_ = false;
    bool names_recorded_ = false;
    bool names_failed_ = false;
    bool timing_prepared_ = false;
    bool uses_windows_font_ = false;
};

} // namespace e3d::dx12
