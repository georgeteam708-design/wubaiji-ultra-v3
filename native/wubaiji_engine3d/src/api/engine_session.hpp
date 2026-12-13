#pragma once

#include "wubaiji_abi.h"
#include "api/ordered_dmx_delivery.hpp"
#include "core/math_types.hpp"
#include "core/platform_intel.hpp"
#include "dmx/nozzle_screensaver.hpp"
#include "dmx/rig_decoder.hpp"
#include "interaction/cad_blueprint.hpp"
#include "interaction/camera_navigator.hpp"
#include "interaction/gizmo_controller.hpp"
#include "render/dx12_renderer.hpp"
#include "scene/environment_look.hpp"
#include "scene/model_loader.hpp"
#include "scene/programme_visual_sources_v2.hpp"
#include "scene/scene_assets.hpp"
#include "scene/water_simulation.hpp"

#include <nlohmann/json.hpp>

#include <atomic>
#include <array>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <deque>
#include <future>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <thread>
#include <tuple>
#include <unordered_set>
#include <vector>

namespace e3d::dx12 {

class EngineSession {
public:
    EngineSession() = default;
    ~EngineSession();

    bool initialize(const WubaijiDx12CreateParams& params, std::string& out_error);
    void shutdown();

    bool resize(uint32_t physical_w, uint32_t physical_h, float dpi_scale);
    void set_visible(bool visible);

    WubaijiDx12Status push_dmx_frame(
        const std::string& token,
        int64_t tick,
        int64_t sequence,
        double seconds,
        double authored_seconds,
        bool has_authored,
        bool playing,
        const uint8_t* bytes,
        size_t len);

    WubaijiDx12Status push_dmx_universes(
        const std::string& token,
        const WubaijiDmxFrameMeta& meta,
        const WubaijiDmxUniverseFrame* universes,
        uint32_t universe_count);

    bool invoke_json(const std::string& method, std::string args_json, std::string& out_error);
    WubaijiDx12Status publish_programme_clock(std::string_view token, std::string_view programme,
                                              uint64_t revision, int64_t position_us, bool playing);
    WubaijiDx12Status push_spatial_poses(const WubaijiSpatialPose* poses, uint32_t count);
    WubaijiDx12Status push_input(const WubaijiViewportInput& input);
    bool query_json(const std::string& method, const std::string& args_json, std::string& out_result_json, std::string& out_error);
    bool snapshot_png(std::vector<uint8_t>& png, uint32_t& width, uint32_t& height, std::string& out_error);
    WubaijiDx12Status copy_offline_pixels(
        bool generated, char* out_buffer, size_t capacity, size_t* written, bool allow_fallback = false);
    WubaijiDx12Status render_offline_frame(
        const WubaijiOfflineFrameDesc& desc,
        const WubaijiDmxUniverseFrame* universes,
        uint32_t universe_count,
        uint8_t* out_pixels,
        size_t out_pixels_cap,
        WubaijiOfflineFrameResult* out_result);

    void on_pointer(int32_t action, float x, float y, int32_t button, uint32_t buttons, uint32_t modifiers);
    void on_wheel(float x, float y, float angle_delta_y, uint32_t modifiers);
    void on_key(bool pressed, const std::string& code, uint32_t modifiers, bool is_repeat);
    void on_drop(float x, float y, const std::string& text);
    void on_focus(bool focused);

    bool render_synchronous(std::string& out_error, OfflineFrameGeneration generation = OfflineFrameGeneration::None,
                            bool pack_offline_hdr = false, bool advance_offline_history = false);
    WubaijiDx12Status poll_event(char* out_buf, size_t out_buf_size, size_t* out_written);
    std::vector<std::string> drain_events();
    const std::string& resource_root() const noexcept { return resource_root_; }
    std::string last_error() const;
    void set_last_error(std::string err);

private:
    struct ProgrammeClock {
        std::array<char, 129> token{};
        std::array<char, 129> programme{};
        uint64_t revision = 0;
        int64_t position_us = 0;
        bool playing = false;

        bool matches(std::string_view scene, std::string_view id, uint64_t version) const {
            return revision != 0 && revision == version && token.data() == scene && programme.data() == id;
        }
    };

    struct PendingCommand {
        std::string method;
        nlohmann::json arg;
    };
    struct PendingDmx {
        std::string token;
        int64_t tick = 0;
        int64_t sequence = 0;
        double seconds = 0.0;
        double authored_seconds = 0.0;
        bool has_authored = false;
        bool playing = false;
        std::vector<uint8_t> bytes;
        double received_seconds = 0.0;
    };
    struct OfflineJobState {
        std::atomic<bool> active{false}; /* Lock-free atomic across push_dmx_frame / render_thread [FINAL-BUG-05c] */
        std::string job_id;
        uint32_t width = 1280;
        uint32_t height = 720;
        bool hdr = false;
        float hdr_white_nits = 203.0f;
        float hdr_peak_nits = 1000.0f;
        int64_t current_frame = 0;
        bool visual_ready = false;
        double visual_seconds = 0.0;
        double visual_show_seconds = 0.0;
        std::vector<uint8_t> staged_dmx_bytes;
        bool has_staged_dmx = false;
        std::vector<uint8_t> last_frame_bytes;
        std::string last_frame_encoding = "rgba8";
        std::string last_frame_sha256;
        bool native_interpolation = false;
        bool packed_hdr = false;
        std::vector<uint8_t> generated_frame_bytes;

        void reset() {
            active.store(false, std::memory_order_release);
            job_id.clear();
            width = 1280;
            height = 720;
            hdr = false;
            hdr_white_nits = 203.0f;
            hdr_peak_nits = 1000.0f;
            current_frame = 0;
            visual_ready = false;
            staged_dmx_bytes.clear();
            has_staged_dmx = false;
            last_frame_bytes.clear();
            last_frame_encoding = "rgba8";
            last_frame_sha256.clear();
            native_interpolation = false;
            packed_hdr = false;
            generated_frame_bytes.clear();
        }
    };

    void render_thread_main();
    bool render_synchronous_locked(std::string& out_error, OfflineFrameGeneration generation = OfflineFrameGeneration::None,
                                   bool pack_offline_hdr = false, bool advance_offline_history = false);
    void report_render_thread_failure(const char* description) noexcept;
    struct SnapshotPixels {
        std::vector<uint8_t> raw;
        std::string encoding;
        uint32_t width = 0, height = 0;
    };
    using SnapshotRequest = std::weak_ptr<std::promise<SnapshotPixels>>;
    void flush_pending_locked(SnapshotRequest* snapshot = nullptr);
    void reply_operator_read_locked();
    std::optional<nlohmann::json> operator_query_locked(
        const std::string& method, const nlohmann::json& args) const;
    void process_command_locked(const std::string& method, const nlohmann::json& arg);
    bool queue_programme_visual(std::string document, std::string& out_error);
    void prepare_programme_visual(std::stop_token stop);
    nlohmann::json publish_programme_visual(const std::string& document, std::stop_token stop = {});
    bool has_programme_visual_locked() const;
    bool uses_programme_clock_locked() const;
    double programme_show_seconds_locked(double authored_seconds) const;
    void cancel_imguizmo_locked();
    void cancel_transform_gizmo_locked();
    void dispatch_gizmo_events_locked(const std::vector<GizmoEvent>& events);
    bool allow_view_cube_locked() const;
    bool route_owned_view_cube_locked(int32_t action, float x, float y, int32_t button, uint32_t buttons,
                                      const ViewCubeFrame& frame, double now);
    bool begin_view_cube_locked(float x, float y, const ViewCubeFrame& frame);
    void cancel_view_cube_locked();
    void apply_view_cube_locked(const ViewCubeUpdate& update, double now);
    void prepare_library_ghost_locked(const nlohmann::json& arg);
    void move_library_ghost_locked(const nlohmann::json& arg);
    void poll_library_ghost_locked();
    void refresh_library_ghost_pose_locked();
    void clear_scene_asset_drag_locked();
    std::optional<glm::vec3> project_library_placement_locked(float x, float y) const;
    const DeviceModelLibrary* visible_library_ghost_locked() const;
    void set_point_layout_models_locked(const nlohmann::json& arg);
    void clear_point_layout_models_locked();
    void poll_point_layout_models_locked();
    void apply_dmx_locked(const PendingDmx& dmx);
    bool apply_ordered_dmx_for_render(uint64_t& epoch);
    void configure_ordered_dmx(std::string token, size_t bytes);
    bool query_control_present_receipts(const nlohmann::json& args, std::string& out_result_json,
                                        std::string& out_error) const;
    void parse_guide_lines(const nlohmann::json& scene_json, std::vector<OverlayLineVertex>& out_lines, const glm::vec4& default_color);
    bool compute_selection_handle_locked(glm::vec2& out_xy) const;
    int hit_test_axis_gizmo_locked(float x, float y, float cw, float ch) const;
    bool is_ortho_active_locked() const { return cad_.is_cad() || ortho_override_; }
    float active_stage_y_locked() const;
    ModalTransformOverlay modal_transform_overlay_locked() const;
    bool begin_modal_transform_locked(const std::string& operation, float cx, float cy);
    void update_modal_transform_locked(float cx, float cy, uint32_t modifiers);
    void commit_modal_transform_locked();
    void cancel_modal_transform_locked();
    void emit_viewport_ux_state_locked();
    bool recover_device_locked(std::string& out_error);
    nlohmann::json find_topview_shape_at_locked(float x, float y) const;
    nlohmann::json handle_offline_video_locked(const nlohmann::json& arg);
    nlohmann::json build_inspect_json_locked() const;
    nlohmann::json build_capabilities_json_locked() const;
    void publish_native_names_change_locked();
    nlohmann::json build_name_labels_json_locked() const;
    void apply_visual_objects_locked(const nlohmann::json& arg, const VisualSceneData* previous = nullptr);
    void reconcile_scene_selection_locked();
    void populate_visual_inputs_locked(double look_t, bool is_cad, FrameRenderInput& fin);
    VisualObjectRef pick_visual_object_locked(float x, float y, float cw, float ch, bool ortho) const;
    nlohmann::json hit_test_locked(float x, float y, bool include_asset) const;
    void operator_hit_test_locked(const nlohmann::json& arg);
    bool get_visual_object_pose_locked(const std::string& role, const std::string& id,
                                       glm::vec3& out_pos, glm::vec3& out_rot_deg) const;
    bool apply_visual_object_pose_locked(const std::string& role, const std::string& id,
                                         const glm::vec3& pos, const glm::vec3& rot_deg);
    bool get_visual_object_bounds_locked(const std::string& role, const std::string& id, AABB& out_bounds) const;
    void update_live_preselection_locked(float x, float y, float cw, float ch, bool ortho, uint32_t modifiers);
    void clear_live_preselection_locked();
    void clear_hover_preview_locked();
    void emit_event(const std::string& slot, nlohmann::json args);
    void emit_camera_if_due_locked(double now);
    void wake_render_loop();

    WubaijiDx12CreateParams create_params_{};
    uint64_t notify_hwnd_ = 0;
    uint32_t notify_msg_id_ = WUBAIJI_WM_DX12_EVENT;
    std::string resource_root_;
    std::string xess_dll_dir_;
    std::string fsr_dll_dir_;

    mutable std::mutex state_mutex_;
    mutable std::mutex queue_mutex_;
    std::mutex event_mutex_;
    std::condition_variable wake_cv_;
    std::deque<std::string> outgoing_events_;
    std::deque<PendingCommand> pending_commands_;
    std::optional<nlohmann::json> pending_operator_read_;
    SnapshotRequest pending_snapshot_;
    std::deque<PendingDmx> pending_dmx_;
    std::optional<ProgrammeClock> pending_programme_clock_;
    ProgrammeClock programme_clock_scope_;
    ProgrammeClock programme_clock_;
    OrderedDmxDelivery<PendingDmx> ordered_dmx_;
    std::atomic<uint64_t> skipped_pending_dmx_{0};
    uint64_t applied_dmx_frames_ = 0;
    double last_water_control_seconds_ = -1.0;
    std::atomic<bool> scene_dirty_{true};
    std::string active_record_id_;

    Dx12Renderer renderer_;
    bool native_names_announced_ = false;
    RigState rig_;
    DeviceModelLibrary models_;
    DeviceModelLibrary point_layout_asset_cache_;
    std::unique_ptr<PointLayoutModelPreview> point_layout_models_;
    std::future<std::unique_ptr<PointLayoutModelPreview>> point_layout_job_;
    nlohmann::json pending_point_layout_models_;
    uint64_t point_layout_revision_ = 0;
    struct LibraryGhost {
        uint64_t revision = 0;
        RigState rig;
        DeviceModelLibrary models;
        glm::vec3 base_anchor{0.0f};
    };
    std::unique_ptr<LibraryGhost> library_ghost_;
    SceneAssetManager scene_asset_drag_;
    std::future<std::unique_ptr<LibraryGhost>> library_ghost_job_;
    nlohmann::json pending_library_ghost_;
    std::string library_ghost_token_;
    std::optional<glm::vec3> library_ghost_target_;
    uint64_t library_ghost_revision_ = 0;
    std::string component_ghost_kind_;
    nlohmann::json component_ghost_geometry_;
    std::vector<OverlayLineVertex> drag_ghost_lines_;
    SceneAssetManager scene_assets_;
    std::vector<VirtualFillPoint> virtual_fill_points_;
    std::unique_ptr<ProgrammeVisualSourcesV2> programme_visual_;
    VisualSceneData visual_scene_;
    std::vector<GpuFxParticle> visual_drone_scratch_;
    std::vector<VisualDroneAirframe> visual_drone_airframe_scratch_;
    std::vector<VisualFxParticle> visual_firework_scratch_;
    std::vector<VisualFireworkSmoke> visual_firework_smoke_scratch_;
    std::vector<VisualFlashLight> visual_firework_flash_scratch_;
    std::vector<VisualFxParticle> visual_laser_scratch_;
    std::vector<VisualLaserAperture> visual_laser_ap_scratch_;
    std::vector<VisualLaserSurfaceRay> visual_laser_surf_scratch_;
    std::vector<VisualFxParticle> direct_firework_points_;
    std::vector<VisualFxParticle> direct_laser_segments_;
    std::vector<LaserFanInstance> direct_laser_fans_;
    std::vector<VisualLaserAperture> direct_laser_apertures_;
    std::vector<VisualLaserSurfaceRay> direct_laser_surface_rays_;
    std::mutex programme_visual_mutex_;
    std::condition_variable_any programme_visual_wake_;
    std::optional<std::string> programme_visual_pending_;
    std::jthread programme_visual_worker_;
    NozzleScreensaver screensaver_;
    FountainSimulation simulation_;
    EnvironmentState env_;
    SampledLook last_look_;
    CameraNavigator navigator_;
    CadBlueprintController cad_;
    TransformGizmoController gizmo_;
    QualitySettings quality_;

    std::string active_token_;
    std::unordered_set<std::string> selected_ids_;
    std::vector<OverlayLineVertex> topview_lines_;
    std::vector<OverlayLineVertex> curve_guide_lines_;
    bool live_mode_ = false;
    bool visible_ = true;
    uint32_t physical_w_ = 640;
    uint32_t physical_h_ = 360;
    glm::uvec2 preview_output_{640, 360};
    HMONITOR preview_monitor_ = nullptr;
    RECT preview_desktop_{};
    bool refresh_preview_monitor(HWND viewport);
    bool update_preview_extent();
    struct ViewportResize { uint32_t width, height; float dpi; };
    std::optional<ViewportResize> queued_viewport_resize_;
    float dpi_scale_ = 1.0f;
    std::atomic<bool> pending_resize_{false};
    bool meshes_dirty_ = false;

    /* Pointer drag state (matches input.js & handle.js) */
    struct TopViewGuideShape {
        nlohmann::json shape_meta;
        std::vector<glm::vec3> points;
    };
    std::vector<TopViewGuideShape> topview_shapes_;
    enum class DragMode { None, Select, Orbit, Pan, Dolly, Handle, CircleSelect, LassoSelect };
    DragMode drag_mode_ = DragMode::None;
    float drag_start_x_ = 0.0f, drag_start_y_ = 0.0f;
    float drag_last_x_ = 0.0f, drag_last_y_ = 0.0f;
    float last_pointer_x_ = 0.0f, last_pointer_y_ = 0.0f;
    glm::vec2 graphic_brush_velocity_{0.0f};
    double graphic_brush_at_ = -1.0, last_pointer_event_ = -1.0;
    glm::vec4 last_rendered_graphic_brush_{0.0f};
    uint64_t last_graphic_brush_render_frame_ = 0;
    bool drag_moved_ = false;
    glm::vec3 handle_start_world_{0.0f};
    std::vector<std::pair<size_t, glm::vec3>> handle_orig_anchors_;
    bool handle_over_curve_ = false;
    std::optional<glm::vec3> drag_pivot_;
    float drag_pan_depth_ = 24.0f;
    std::string held_nav_key_; /* Digit1=pan, Digit2=dolly, Digit3=orbit */
    MarqueeBox marquee_{};

    /* R1.1 + R2.6 3D Stage Viewport UX state */
    SafeFrameOverlay safe_frame_{};
    ViewportOverlaysState overlays_{};
    CategoryVisibilityState categories_{};
    std::unordered_set<std::string> preview_selected_ids_;
    std::vector<VisualObjectRef> preview_selected_visuals_;
    std::string hovered_fixture_id_;
    bool move_tool_hover_preview_ = false;
    VisualObjectRef hovered_visual_object_{};
    VisualObjectRef selected_visual_object_{};
    int preview_modifier_mode_ = 0;
    struct LiveFireworkPreview {
        std::string id;
        glm::vec3 origin{0.0f};
        glm::vec3 dir{0.0f, 1.0f, 0.0f};
        glm::vec3 color{1.0f, 0.72f, 0.22f};
        float apex_m = 24.0f;
        double start_s = 0.0;
    };
    std::vector<LiveFireworkPreview> live_firework_previews_;
    bool ortho_override_ = false;
    bool export_camera_view_ = false;
    bool lock_camera_to_view_ = false;
    std::optional<CameraState> saved_preview_camera_;
    std::optional<CameraState> export_camera_pose_;
    std::unordered_set<std::string> isolated_ids_;
    std::string selection_mode_ = "marquee"; /* marquee, circle, lasso */
    CircleSelectOverlay circle_select_{};
    LassoSelectOverlay lasso_select_{};
    int hovered_axis_orb_ = -1;
    bool view_cube_owns_pointer_ = false;
    std::optional<CameraState> view_cube_expected_camera_;
    bool default_local_space_ = false;
    std::string pivot_mode_ = "median"; /* median, individual, active, cursor */
    glm::vec3 cursor_3d_{0.0f};
    bool underwater_inspect_ = false;
    std::unordered_set<std::string> walk_fly_keys_;
    glm::vec2 last_click_xy_{-1000.0f, -1000.0f};
    std::vector<std::string> last_click_stack_;
    size_t last_click_cycle_index_ = 0;

    /* Boat Oarsmen 3D flow-ribbon rails, blueprint ghost formation, and Live IMAG camera */
    std::vector<GpuWaterBillboard> spatial_flow_ribbons_;
    std::vector<SpatialPointMarker> spatial_point_markers_;
    std::vector<GpuPbrInstance> spatial_ghost_instances_;
    bool live_imag_camera_enabled_ = false;
    CameraState live_imag_camera_{};

    struct ModalTransformState {
        bool active = false;
        std::string operation; /* move, rotate, scale */
        int axis = -1;         /* -1=free, 0=X, 1=Y, 2=Z */
        bool plane_exclude = false;
        bool local_space = false;
        bool asset_mode = false;
        bool visual_mode = false;
        std::string asset_id;
        glm::vec3 asset_orig_pos{0.0f};
        glm::vec3 asset_orig_rot{0.0f};
        float asset_orig_scale = 1.0f;
        VisualObjectRef visual_ref{};
        glm::vec3 visual_orig_pos{0.0f};
        glm::vec3 visual_orig_rot{0.0f};
        std::string numeric_buf;
        float start_x = 0.0f;
        float start_y = 0.0f;
        glm::vec3 pivot{0.0f};
        std::array<glm::vec3, 3> local_axes{{{1, 0, 0}, {0, 1, 0}, {0, 0, 1}}};
        std::vector<std::pair<size_t, glm::vec3>> orig_anchors;
        std::vector<std::tuple<size_t, glm::vec3, glm::vec3, glm::mat4>> orig_fixtures;
        glm::vec3 current_delta{0.0f};
        float current_angle_deg = 0.0f;
        float current_scale = 1.0f;
    } modal_transform_;
    uint32_t device_recovery_attempts_ = 0;

    /* Playback & telemetry */
    int64_t info_tick_ = 0;
    int64_t info_control_sequence_ = -1;
    std::optional<ControlInputIdentity> preview_control_input_;
    ControlPresentationReceipts<> control_present_receipts_;
    double info_seconds_ = 0.0;
    double authored_seconds_ = 0.0;
    bool has_authored_seconds_ = false;
    bool info_playing_ = false;
    bool preview_cut_ = false;
    std::vector<uint8_t> preview_previous_dmx_;
    std::vector<uint8_t> last_packed_dmx_;
    double start_monotonic_ = 0.0;
    double last_camera_emit_due_ = 0.0;
    double last_stats_emit_ = 0.0;
    float smoothed_fps_ = 60.0f;
    uint32_t frames_in_window_ = 0;
    double fps_window_start_ = 0.0;
    bool hdr_display_enabled_override_ = false;
    bool has_hdr_display_override_ = false;
    OfflineJobState offline_;

    /* Thread control */
    std::atomic<bool> running_{false};
    std::atomic<bool> stop_requested_{false};
    bool headless_mode_ = false;
    std::thread render_thread_;
    mutable std::mutex error_mutex_;
    std::string last_error_;

    double monotonic_now() const;
};

} // namespace e3d::dx12
