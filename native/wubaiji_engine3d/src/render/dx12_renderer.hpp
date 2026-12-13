#pragma once

#include "core/math_types.hpp"
#include "dmx/rig_decoder.hpp"
#include "interaction/cad_blueprint.hpp"
#include "interaction/camera_navigator.hpp"
#include "interaction/gizmo_controller.hpp"
#include "render/capture_export.hpp"
#include "render/control_presentation_receipts.hpp"
#include "render/drone_airframe_mesh.hpp"
#include "render/night_star_catalog.hpp"
#include "render/ocean_refraction.hpp"
#include "render/ocean_spectrum_renderer.hpp"
#include "render/precipitation_pass.hpp"
#include "render/sky_reflection_atlas.hpp"
#include "render/takram_cloud_cube.hpp"
#include "render/takram_cloud_view.hpp"
#include "render/takram_sky_aurora.hpp"
#include "render/smaa_pass.hpp"
#include "render/video_player_dx12.hpp"
#include "render/video_projection_pass.hpp"
#include "render/viewport_hud.hpp"
#include "render/viewport_view_cube.hpp"
#include "render/water_impact_field.hpp"
#include "scene/programme_visual_sources_v2.hpp"
#include "rhi/atmosphere_luts.hpp"
#include "rhi/dx12_device.hpp"
#include "rhi/dx12_memory.hpp"
#include "rhi/dx12_shaders.hpp"
#include "rhi/dx12_swapchain.hpp"
#include "rhi/fsr3_frame_generation.hpp"
#include "rhi/upscaler_xess.hpp"
#include "rhi/xess_fg_pipeline.hpp"
#include "scene/environment_look.hpp"
#include "scene/model_loader.hpp"
#include "scene/scene_assets.hpp"
#include "scene/virtual_fill_points.hpp"
#include "scene/water_simulation.hpp"

#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <mutex>
#include <optional>
#include <span>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace e3d::dx12 {

struct QualitySettings {
    bool bloom = true;
    bool beams = false;
    float density = 1.0f;
    bool names = false;
    float render_scale = 1.0f;
    bool real_lights = true;
    bool fixture_spot_shadow = true;
    bool ssr_enabled = true;
    bool live_performance_mode = false;
    uint32_t limit_width = 4096;
    uint32_t limit_height = 4096;
    uint32_t limit_fps = 120;
    UpscaleMode upscale_mode = UpscaleMode::Native;
    float rcas_sharpness = 0.25f;
};

enum class OfflineFrameGeneration { None, Prepare, Interpolate };

struct ViewportOverlaysState {
    bool show_overlays = true;
    bool show_grid = true;
    bool show_axis_gizmo = true;
    bool show_guides = true;
    bool show_selection_outline = true;
    bool show_gizmos = true;
    bool show_frame_timing = false;
    bool show_frustums = true;
};

struct CategoryVisibilityState {
    bool lights = true;
    bool lasers = true;
    bool drones = true;
    bool fireworks = true;
    bool projectors = true;
    bool models = true;
};

struct ModalTransformOverlay {
    bool active = false;
    int axis = -1; /* -1=free, 0=X, 1=Y, 2=Z */
    bool plane_exclude = false;
    std::string_view operation{};
    float value = 0.0f;
    std::array<glm::vec3, 3> axes{{{1, 0, 0}, {0, 1, 0}, {0, 0, 1}}};
    glm::vec3 pivot{0.0f};
    glm::vec3 axis_dir{1.0f, 0.0f, 0.0f};
};

enum class RenderStage : size_t {
    FrameSlot, BeforeRender, PreviewPolicy, Targets, WaterContact, ResetCommands,
    IntelSetMultiplier, IntelSetEnabled, FrameGenPolicy, XeLL,
    LightingAndAtmosphere,
    UploadAndBatches, ShadowsAndMirror, MainScene, PostAndFrameGen, Submit,
    BeforePresent, Present, AfterPresent, Count
};

struct RenderStageTiming {
    using Clock = std::chrono::steady_clock;
    using Durations = std::array<float, static_cast<size_t>(RenderStage::Count)>;
    Clock::time_point started_at = Clock::now();
    Clock::time_point previous = started_at;
    Durations milliseconds{};
    int64_t control_drain_started_qpc = 0;
    int64_t control_drain_returned_qpc = 0;

    void mark(RenderStage stage, Clock::time_point now) {
        milliseconds[static_cast<size_t>(stage)] =
            std::chrono::duration<float, std::milli>(now - previous).count();
        previous = now;
    }
};

inline int64_t read_frame_timing_qpc() noexcept {
    LARGE_INTEGER sample{};
    return QueryPerformanceCounter(&sample) ? sample.QuadPart : 0;
}

inline void mark_render_stage(RenderStageTiming* timing, RenderStage stage) {
    if (timing) timing->mark(stage, RenderStageTiming::Clock::now());
}

enum class GpuPassPoint : uint32_t {
    Begin, Environment, MirrorsAndShadows, Sky, MainModels, RefractionAndOcean, WaterAndFx,
    Atmosphere, BloomAndUpscale, FinalCompositing, Count
};

enum class WaterFxPoint : uint32_t {
    Begin, AfterJets, AfterDroplets, AfterContact, AfterFxAdditive, AfterFxAlpha, AfterFxGas,
    AfterDroneLed, AfterPrecipitation, AfterBarriers, Count
};

class GpuPassCapture {
public:
    static constexpr uint32_t kPoints = static_cast<uint32_t>(GpuPassPoint::Count);
    static constexpr uint32_t kWaterFxPoints = static_cast<uint32_t>(WaterFxPoint::Count);
    static constexpr uint32_t kTotalPoints = kPoints + kWaterFxPoints;
    static constexpr uint32_t kWaterFxCountFields = 16;
    using Durations = std::array<double, kPoints - 1>;
    using WaterFxDurations = std::array<double, kWaterFxPoints - 1>;
    using WaterFxCounts = std::array<uint32_t, kWaterFxCountFields>;
    bool initialize(const Dx12Device& device);
    void clear();
    void calibrate(const Dx12Device& device);
    void mark(ID3D12GraphicsCommandList* command, uint32_t slot, GpuPassPoint point) const;
    void mark_water_fx(ID3D12GraphicsCommandList* command, uint32_t slot, WaterFxPoint point) const;
    void resolve(ID3D12GraphicsCommandList* command, uint32_t slot) const;
    void submitted(uint32_t slot, uint32_t render_id, const WaterFxCounts& counts = {});
    void collect(const Dx12Device& device, uint32_t slot);
    bool ready() const { return frequency_ != 0; }
    const auto& samples() const { return samples_; }
    const auto& water_fx_samples() const { return water_fx_samples_; }
    const auto& water_fx_counts() const { return water_fx_counts_; }
    const auto& bounds() const { return bounds_; }
    const auto& calibration() const { return calibration_; }
    uint64_t timestamp_frequency() const { return frequency_; }

private:
    static constexpr auto kSlotBytes = kTotalPoints * sizeof(uint64_t);
    uint64_t frequency_ = 0;
    ComPtr<ID3D12QueryHeap> heap_;
    ComPtr<ID3D12Resource> readback_;
    std::array<uint32_t, kFrameCount> pending_render_ids_{};
    std::array<WaterFxCounts, kFrameCount> pending_water_fx_counts_{};
    std::vector<std::pair<uint32_t, Durations>> samples_;
    std::vector<std::pair<uint32_t, WaterFxDurations>> water_fx_samples_;
    std::vector<std::pair<uint32_t, WaterFxCounts>> water_fx_counts_;
    std::vector<std::array<uint64_t, 3>> bounds_;
    std::vector<std::array<uint64_t, 2>> calibration_;
};

struct RenderFrameSlotTicket {
    FrameSlotWaitTicket fence;
    uint64_t swapchain_generation;
};

struct PointLayoutModelPreview {
    uint64_t revision = 0;
    size_t uploaded_models = 0;
    RigState rig;
    DeviceModelLibrary models;
    std::unordered_set<std::string> replaced_fixture_ids;
};

struct FrameRenderInput {
    double now_seconds = 0.0;
    double authored_seconds = 0.0;
    float dt_seconds = 0.016f;
    float dpi_scale = 1.0f;
    glm::uvec2 viewport_pixels{0, 0};
    bool live_mode = false;
    bool orbit_preview = false;
    bool ortho_override = false;
    bool allow_view_cube = false;
    bool timeline_playing = false;
    bool water_live = false;
    bool is_offline_export = false;
    bool pack_offline_hdr = false;
    bool advance_offline_history = false;
    const RenderFrameSlotTicket* frame_slot_ticket = nullptr;
    FrameSlotWaitResult frame_slot_wait;
    RenderStageTiming* stage_timing = nullptr;
    bool preview_cut = false;
    OfflineFrameGeneration offline_frame_generation = OfflineFrameGeneration::None;
    float hdr_white_nits = 203.0f;
    float hdr_peak_nits = 1000.0f;
    bool selection_handle_visible = false;
    glm::vec2 selection_handle_xy{0.0f};
    bool selection_handle_over_curve = false;
    const RigState* rig = nullptr;
    const DeviceModelLibrary* models = nullptr;
    const DeviceModelLibrary* library_ghost = nullptr;
    const PointLayoutModelPreview* point_layout_models = nullptr;
    const SceneAssetManager* scene_asset_drag = nullptr;
    const SceneAssetManager* scene_assets = nullptr;
    const std::vector<VirtualFillPoint>* virtual_fill_points = nullptr;
    const FountainSimulation* simulation = nullptr;
    std::span<const GpuFxParticle> drone_led_points;
    std::span<const VisualDroneAirframe> drone_airframes;
    std::span<const VisualFxParticle> firework_points;
    std::span<const VisualFireworkSmoke> firework_smoke;
    std::span<const VisualFlashLight> firework_flash_lights;
    std::span<const VisualFxParticle> laser_segments;
    std::span<const VisualLaserAperture> laser_apertures;
    std::span<const VisualLaserSurfaceRay> laser_surface_rays;
    double video_show_seconds = -1.0;
    const VisualSceneData* visual_scene = nullptr;
    const NozzleScreensaver* screensaver = nullptr;
    const EnvironmentState* env = nullptr;
    const SampledLook* look = nullptr;
    const CameraState* camera = nullptr;
    const CadBlueprintController* cad = nullptr;
    const TransformGizmoController* gizmo = nullptr;
    const std::unordered_set<std::string>* selected_ids = nullptr;
    const std::unordered_set<std::string>* preview_selected_ids = nullptr;
    const std::vector<VisualObjectRef>* preview_selected_visuals = nullptr;
    std::string hovered_fixture_id;
    VisualObjectRef hovered_visual_object{};
    VisualObjectRef selected_visual_object{};
    int preview_modifier_mode = 0; /* 0=normal Cyan-Gold, 1=Ctrl Add Mint, 2=Shift Toggle Amber */
    glm::vec2 cursor_xy{0.0f};
    glm::vec4 graphic_brush{0.0f};
    const std::unordered_set<std::string>* isolated_ids = nullptr;
    const std::vector<OverlayLineVertex>* topview_lines = nullptr;
    const std::vector<OverlayLineVertex>* curve_guide_lines = nullptr;
    const std::vector<OverlayLineVertex>* drag_ghost_lines = nullptr;
    std::span<const GpuWaterBillboard> spatial_flow_ribbons;
    std::span<const SpatialPointMarker> spatial_point_markers;
    std::span<const GpuPbrInstance> spatial_ghost_instances;
    const CameraState* live_imag_camera = nullptr;
    MarqueeBox marquee{};
    SafeFrameOverlay safe_frame{};
    ViewportOverlaysState overlays{};
    CategoryVisibilityState categories{};
    CircleSelectOverlay circle_select{};
    const LassoSelectOverlay* lasso_select = nullptr;
    ModalTransformOverlay modal_transform{};
    int hovered_axis_orb = -1;
    const QualitySettings* quality = nullptr;
};

class Dx12Renderer {
public:
    bool initialize(
        HWND hwnd,
        uint32_t width,
        uint32_t height,
        bool prefer_warp,
        bool enable_debug_layer,
        const std::string& xess_dll_dir,
        std::string& out_error,
        const std::string& resource_root = {},
        bool prefer_hdr = true,
        const std::string& fsr_dll_dir = {});
    void shutdown();

    bool resize(uint32_t width, uint32_t height, bool prefer_hdr, std::string& out_error);
    void sync_meshes(DeviceModelLibrary& models, SceneAssetManager* assets = nullptr,
                     VisualSceneData* visual_scene = nullptr, bool transient_assets = false);
    void retire_scene_asset_drag(const SceneAssetManager& assets);

    /* The session holds state_mutex_ at both ticket boundaries. Only the ticket crosses the wait. */
    std::optional<RenderFrameSlotTicket> borrow_next_frame_slot() const;
    bool accept_frame_slot(const RenderFrameSlotTicket& ticket, FrameSlotWaitResult result);

    /* Render one full frame through the DX12 multi-pass graph (and present if present_to_screen is true). */
    bool render_frame(const FrameRenderInput& in, bool present_to_screen, std::string& out_error,
                      WindowPresentAttempt* synchronous_names_attempt = nullptr);

    /* Present the rendered backbuffer outside state_mutex_ so VSync never blocks Qt main thread input/DMX. */
    WindowPresentAttempt present_frame(uint32_t limit_fps, int64_t control_sequence = -1, int64_t control_tick = -1,
                                       RenderStageTiming* timing = nullptr, bool capture_attempt = false);
    nlohmann::json frame_timing(const std::string& action);
    bool render_stage_sampling() const {
        return sample_presents_.load(std::memory_order_relaxed) &&
               sample_render_stages_.load(std::memory_order_relaxed);
    }

    /* Readback tightly packed pixels (rgba8 or float16). Live targets must be read before Present. */
    bool capture_raw_pixels(std::vector<uint8_t>& out_bytes, std::string& out_encoding, uint32_t& out_w, uint32_t& out_h,
                            bool packed_hdr = false);
    bool begin_offline_frame_generation(const std::filesystem::path& runtime, float white_nits, float peak_nits,
                                        std::string& error);
    void end_offline_frame_generation();
    bool begin_offline_hdr_packing(bool include_generated);
    void end_offline_hdr_packing();
    bool capture_generated_pixels(std::vector<uint8_t>& out_bytes, bool packed_hdr);
    const std::string& offline_frame_generation_version() const { return offline_frame_gen_.version(); }

    const Dx12Device& device() const { return dev_; }
    Dx12Device& device() { return dev_; }
    const Dx12SwapChain& swapchain() const { return swapchain_; }
    Dx12SwapChain& swapchain() { return swapchain_; }
    IntelUpscalerManager& upscaler() { return upscaler_; }
    const IntelUpscalerManager& upscaler() const { return upscaler_; }
    B390FrameGenSuite& frame_gen() { return frame_gen_; }
    const B390FrameGenSuite& frame_gen() const { return frame_gen_; }
    float last_frame_ms() const { return last_frame_ms_; }
    uint64_t total_frames() const { return frame_counter_; }
    uint32_t last_draw_calls() const { return last_draw_calls_; }
    uint32_t last_visible_instances() const { return last_visible_instances_; }
    uint32_t last_culled_instances() const { return last_culled_instances_; }
    uint32_t last_reduced_fixture_groups() const { return last_reduced_fixture_groups_; }
    uint64_t last_saved_fixture_triangles() const { return last_saved_fixture_triangles_; }
    bool last_shadow_skipped() const { return last_shadow_skipped_; }
    bool last_fixture_shadow_active() const { return last_fixture_shadow_source_ != kNoFixtureLight; }
    size_t last_fixture_shadow_source() const { return last_fixture_shadow_source_; }
    uint32_t last_fixture_shadow_draws() const { return last_fixture_shadow_draws_; }
    uint32_t last_fixture_pool_size() const { return last_fixture_pool_size_; }
    uint32_t last_active_pbr_lamps() const { return last_active_pbr_lamps_; }
    bool atmosphere_luts_ready() const { return atmosphere_luts_.ready(); }
    bool environment_atlas_ready() const { return environment_atlas_.ready(); }
    bool published_cloud_sky_ready() const { return cloud_sky_.ready(); }
    bool temporal_cloud_view_ready() const { return cloud_view_.ready(); }
    bool native_names_enabled() const { return native_names_enabled_; }
    bool native_names_presented() const;
    uint32_t native_names_render_id() const { return presented_native_names_->render_id; }
    bool has_native_names_candidate() const { return pending_native_names_.has_value(); }
    void invalidate_native_names();
    void confirm_native_names_present(const WindowPresentAttempt& attempt, bool exposed);
    const ViewportHud& viewport_hud() const { return viewport_hud_; }
    ViewportHud& viewport_hud() { return viewport_hud_; }
    ViewportViewCube& view_cube() { return view_cube_; }
    const std::optional<ViewCubeFrame>& presented_view_cube() const { return presented_view_cube_; }
    bool has_view_cube_present_receipt() const { return pending_view_cube_ || presented_view_cube_; }
    void confirm_view_cube_present(int32_t result, uint64_t generation);
    nlohmann::json cloud_timing() const;
    nlohmann::json render_pass_extents() const;
    ActiveUpscalerBackend submitted_upscaler() const { return passes_.upscaler; }
    bool submitted_smaa() const { return passes_.smaa; }

private:
    enum class PreviewProvider { Native, Intel, Amd };
    struct ModeWipeScene {
        glm::vec3 eye{0.0f};
        float bloom = 0.0f;
        int mode = -1;
        bool brush = false;
        bool sunrays = false;
    };

    struct GpuTexture2D {
        ComPtr<ID3D12Resource> resource;
        DescriptorHandle srv{};
        uint32_t width = 0;
        uint32_t height = 0;
    };

    struct DrawBatch {
        const GpuMesh* mesh = nullptr;
        D3D12_GPU_DESCRIPTOR_HANDLE albedo_srv{};
        D3D12_GPU_VIRTUAL_ADDRESS instances_gpu = 0;
        uint32_t instance_count = 0;
        float min_dist_sq = 0.0f; /* For front-to-back Early-Z opaque sorting */
        bool is_scene_asset = false;
        bool double_sided = false;
        SceneAlphaMode alpha_mode = SceneAlphaMode::Opaque;
        D3D12_GPU_DESCRIPTOR_HANDLE normal_srv{};
        D3D12_GPU_VIRTUAL_ADDRESS dynamic_vb_gpu = 0;
        uint32_t dynamic_vertex_count = 0;
        D3D12_GPU_DESCRIPTOR_HANDLE orm_srv{};
        glm::vec2 orm_factors{}; // AO strength, has metallic/roughness
    };

    bool ensure_targets(
        uint32_t render_w,
        uint32_t render_h,
        uint32_t out_w,
        uint32_t out_h,
        bool half_res_refl,
        bool half_res_froxel,
        bool half_res_bloom,
        bool update_water_targets = true);
    bool sync_preview_frame_generation(bool requires_exact_transparency, std::string& error);
    bool restore_native_preview(std::string& error);
    bool build_static_geometry();
    bool create_static_texture(GpuTexture2D& texture, uint32_t width, uint32_t height,
                               DXGI_FORMAT format, const void* texels,
                               uint16_t mip_count = 1, size_t source_bytes = 0);
    bool sync_imported_water_normal(const ImportedWaterNormal* material);
    bool upload_imported_water_normal(const std::string& path);
    void build_overlay_geometry(
        const FrameRenderInput& in,
        uint32_t out_w,
        uint32_t out_h,
        std::vector<OverlayLineVertex>& out_3d,
        std::vector<OverlayLineVertex>& out_2d,
        bool replace_axis_orb) const;

    bool ensure_water_compact_buffers(uint32_t needed_count);
    void dispatch_water_particles_cull(ID3D12GraphicsCommandList* cmd, D3D12_GPU_VIRTUAL_ADDRESS fcb_gpu,
                                       const glm::mat4& view_proj,
                                       D3D12_GPU_VIRTUAL_ADDRESS lamps_gpu, D3D12_GPU_VIRTUAL_ADDRESS droplets_gpu,
                                       uint32_t range_offset, uint32_t tile_offset, float keep,
                                       uint32_t lamp_count, uint32_t submitted, bool preserve_dark = false,
                                       const glm::vec4& proj_ws_bounds_xz = glm::vec4(-1e6f, -1e6f, 1e6f, 1e6f));
    Dx12Device dev_;
    Dx12SwapChain swapchain_;
    ShaderPipelineSet pipelines_;
    SmaaPass smaa_;
    PrecipitationPass precipitation_;
    WaterCaptureTargets water_targets_;
    WaterCaptureCadence water_capture_;
    glm::mat4 water_capture_view_proj_{1.0f};
    bool water_capture_mirror_ = false;
    bool water_capture_sky_ = false;
    OceanSpectrumRenderer ocean_spectrum_;
    double ocean_live_epoch_ = -1.0;
    AtmosphereLuts atmosphere_luts_;
    NightStarCatalog night_stars_;
    RenderTarget2D milky_way_;
    uint32_t milky_way_strips_ = 0;
    SkyReflectionAtlas environment_atlas_;
    TakramCloudCube cloud_sky_;
    TakramCloudView cloud_view_;
    TakramSkyAurora cloud_aurora_;
    bool cloud_sky_initialized_ = false;
    DescriptorHandle null_sky_cube_table_{};
    DescriptorHandle null_sky_view_table_{};
    DescriptorHandle null_fixture_shadow_{};
    std::array<float, 11> environment_lighting_key_{};
    uint64_t filtered_sky_lighting_revision_ = 0;
    IntelUpscalerManager upscaler_;
    B390FrameGenSuite frame_gen_;

    std::array<DynamicUploadArena, kFrameCount> frame_arenas_;
    std::array<DynamicUploadArena, kFrameCount> water_contact_arenas_;
    uint32_t arena_frame_idx_ = 0;

    /* Persistent readback staging buffer to avoid per-frame CreateCommittedResource during offline export */
    ComPtr<ID3D12Resource> readback_staging_;
    uint64_t readback_capacity_ = 0;

    /* Persistent scratch containers to eliminate per-frame heap allocations on the render hot path */
    std::vector<DrawBatch> pbr_batches_scratch_;
    std::vector<DrawBatch> blueprint_batches_scratch_;
    std::unordered_map<uint64_t, std::vector<GpuPbrInstance>> blueprint_instances_scratch_;
    std::vector<GpuPbrInstance> blueprint_fallback_nozzles_scratch_;
    std::vector<GpuPbrInstance> blueprint_fallback_lamps_scratch_;
    std::unordered_map<uint64_t, std::vector<GpuPbrInstance>> mesh_instances_scratch_;
    std::unordered_map<uint64_t, float> batch_min_dist_scratch_;
    std::array<std::unordered_map<uint64_t, size_t>, 3> fixture_lod_levels_;
    std::vector<GpuPbrInstance> fallback_nozzles_scratch_;
    std::vector<GpuPbrInstance> fallback_lamps_scratch_;
    std::vector<GpuWaterContact> water_contact_scratch_;
    std::vector<DrawBatch> shadow_batches_scratch_;
    std::unordered_map<uint64_t, std::vector<GpuPbrInstance>> shadow_mesh_instances_scratch_;
    std::vector<GpuPbrInstance> shadow_fallback_nozzles_scratch_;
    std::vector<GpuPbrInstance> shadow_fallback_lamps_scratch_;
    std::vector<OverlayLineVertex> ov_3d_scratch_;
    std::vector<OverlayLineVertex> ov_2d_scratch_;
    ViewportHud viewport_hud_;
    ViewportViewCube view_cube_;
    std::optional<ViewCubeFrame> pending_view_cube_;
    std::optional<ViewCubeFrame> presented_view_cube_;
    bool view_cube_upload_failed_ = false;
    struct NativeNamesCandidate {
        uint32_t render_id;
        uint64_t swapchain_generation;
    };
    std::optional<NativeNamesCandidate> pending_native_names_;
    std::optional<NativeNamesCandidate> presented_native_names_;
    bool native_names_enabled_ = false;
    std::vector<GpuLampSource> pbr_lamps_scratch_;
    std::vector<std::pair<uint32_t, uint32_t>> pbr_sort_keys_scratch_;

    /* Render targets */
    RenderTarget2D shadow_depth_;
    RenderTarget2D fixture_shadow_depth_;
    std::array<RenderTarget2D, 4> projector_depths_;
    std::array<glm::mat4, 4> last_proj_depth_vp_{};
    std::array<uint8_t, 4> last_proj_casters_{};
    uint64_t last_proj_depth_pose_rev_ = 0;
    uint64_t last_proj_depth_rig_rev_ = 0;
    uint64_t last_proj_depth_assets_rev_ = 0;
    size_t last_proj_depth_wall_count_ = 0;
    DescriptorHandle null_projector_depth_{};
    VideoMediaManager video_media_;
    RenderTarget2D scene_hdr_;
    RenderTarget2D motion_vectors_;
    RenderTarget2D reactive_mask_;
    RenderTarget2D scene_depth_;
    RenderTarget2D volumetric_rt_;
    RenderTarget2D painter_sunrays_;
    RenderTarget2D bloom_a_;
    static constexpr size_t kBloomMipCount = 5;
    std::array<RenderTarget2D, kBloomMipCount> bloom_horizontal_;
    std::array<RenderTarget2D, kBloomMipCount> bloom_vertical_;
    RenderTarget2D upscale_a_;
    RenderTarget2D upscale_b_;
    RenderTarget2D hudless_copy_; /* Tonemapped pre-overlay color for XeSS-FG (closes W2-BUG-05) */
    RenderTarget2D preview_hdr_linear_;
    Fsr3FrameGeneration offline_frame_gen_;
    RenderTarget2D offline_generated_;
    RenderTarget2D offline_pq_frame_;
    RenderTarget2D offline_pq_generated_;
    uint64_t offline_anchor_id_ = 0;
    double offline_anchor_seconds_ = 0.0;
    bool offline_generated_ready_ = false;
    HWND preview_window_ = nullptr;
    PreviewProvider attempted_preview_provider_ = PreviewProvider::Native;
    std::chrono::steady_clock::time_point retry_auto_preview_after_{};
    std::optional<CameraState> previous_fg_camera_;
    std::chrono::steady_clock::time_point last_live_frame_start_{};
    std::atomic<bool> sample_presents_{false};
    std::mutex present_samples_mutex_;
    std::chrono::steady_clock::time_point present_samples_start_{};
    std::vector<double> present_samples_ms_;
    bool sample_present_controls_ = false;
    std::vector<std::array<int64_t, 3>> present_sample_controls_;
    std::atomic<bool> sample_render_stages_{false};
    std::vector<RenderStageTiming::Durations> present_render_stages_;
    std::vector<std::array<int64_t, 6>> present_stage_identities_;
    bool sample_gpu_passes_ = false;
    GpuPassCapture gpu_pass_capture_;
    std::vector<uint32_t> present_render_ids_;

    /* Impact height/foam dynamic 128x128 RGBA32F texture */
    WaterImpactField water_impact_;

    /* Default 1x1 white albedo texture + default flat normal + uploaded GLB albedo/normal textures */
    GpuTexture2D default_white_tex_;
    GpuTexture2D default_black_tex_;
    GpuTexture2D default_normal_tex_;
    GpuTexture2D imported_water_normal_tex_;
    std::string imported_water_normal_path_;
    bool imported_water_normal_loaded_ = false;
    GpuTexture2D environment_dfg_tex_;
    GpuTexture2D smaa_area_tex_;
    GpuTexture2D smaa_search_tex_;
    std::unordered_map<uint32_t, GpuTexture2D> uploaded_textures_;
    uint32_t next_tex_id_ = 1;

    /* Built-in procedural geometry & uploaded authored/imported meshes */
    GpuMesh ocean_mesh_;
    GpuMesh fallback_nozzle_mesh_;
    GpuMesh fallback_lamp_mesh_;
    GpuMesh drone_airframe_mesh_;
    GpuMesh proxy_box_mesh_;
    RenderTarget2D imag_color_;
    RenderTarget2D imag_depth_;
    std::vector<GpuPbrInstance> proxy_instances_scratch_;
    ComPtr<ID3D12CommandSignature> water_draw_cmd_sig_;
    ComPtr<ID3D12Resource> compact_water_buf_;
    D3D12_RESOURCE_STATES compact_water_state_ = D3D12_RESOURCE_STATE_COMMON;
    uint32_t compact_water_capacity_ = 0;
    ComPtr<ID3D12Resource> water_indirect_args_buf_;
    D3D12_RESOURCE_STATES water_indirect_args_state_ = D3D12_RESOURCE_STATE_COMMON;
    std::unordered_map<uint32_t, GpuMesh> uploaded_meshes_;
    uint32_t next_mesh_id_ = 1;
    struct RetiredAssetDrag {
        uint64_t fence = 0;
        std::vector<GpuMesh> meshes;
        std::vector<GpuTexture2D> textures;
    };
    void collect_scene_asset_drags();
    std::vector<RetiredAssetDrag> retired_asset_drags_;
    std::vector<DescriptorHandle> free_asset_drag_srvs_;

    uint32_t cur_render_w_ = 0;
    uint32_t cur_render_h_ = 0;
    uint32_t cur_out_w_ = 0;
    uint32_t cur_out_h_ = 0;
    bool cur_half_refl_ = true;
    bool cur_half_froxel_ = true;
    bool cur_half_bloom_ = true;
    DXGI_FORMAT cur_hudless_fmt_ = DXGI_FORMAT_UNKNOWN;

    glm::mat4 prev_view_proj_{1.0f};
    glm::vec2 previous_jitter_ndc_{0.0f};
    glm::mat4 prev_light_vp_{1.0f};
    uint8_t last_sun_casters_ = 0;
    uint64_t last_shadow_pose_rev_ = 0;
    uint64_t last_shadow_rig_pose_rev_ = 0;
    uint64_t last_shadow_assets_rev_ = 0;
    uint64_t last_shadow_point_layout_ = 0;
    FixtureLightPool fixture_light_pool_;
    glm::mat4 last_fixture_shadow_vp_{1.0f};
    std::array<glm::mat4, kFixtureLightPoolSize> last_fixture_atlas_vp_{};
    std::array<uint8_t, kFixtureLightPoolSize> last_fixture_casters_{};
    std::array<size_t, kFixtureLightPoolSize> last_fixture_atlas_src_{
        kNoFixtureLight, kNoFixtureLight, kNoFixtureLight, kNoFixtureLight};
    uint32_t last_fixture_atlas_mask_ = 0;
    double last_motion_refl_s_ = -1.0;
    uint64_t last_fixture_shadow_layout_ = 0;
    uint64_t last_fixture_shadow_pose_ = 0;
    uint64_t last_fixture_shadow_rig_ = 0;
    uint64_t last_fixture_shadow_assets_ = 0;
    uint64_t last_fixture_shadow_point_layout_ = 0;
    size_t last_fixture_shadow_source_ = kNoFixtureLight;
    uint32_t last_fixture_shadow_draws_ = 0;
    uint32_t last_fixture_pool_size_ = 0;
    uint32_t last_active_pbr_lamps_ = 0;
    float last_fixture_pool_range_ = -1.0f;
    uint64_t fixture_pool_policy_revision_ = 0;
    bool has_prev_vp_ = false;
    bool meshes_synced_dirty_ = true;
    float previous_rain_dim_ = 0.0f;
    uint32_t last_present_id_ = 0;
    uint64_t frame_counter_ = 0;
    struct SubmittedPasses {
        ActiveUpscalerBackend upscaler = ActiveUpscalerBackend::NoneNative;
        bool motion{}, reflection{}, refraction{}, lights{}, bloom{}, sunrays{}, smaa{}, cloud{};
    } passes_;
    uint64_t xess_submissions_ = 0, fsr_submissions_ = 0, xess_failures_ = 0;
    float last_frame_ms_ = 0.0f;
    uint32_t last_draw_calls_ = 0;
    uint32_t last_visible_instances_ = 0;
    uint32_t last_culled_instances_ = 0;
    uint32_t last_reduced_fixture_groups_ = 0;
    uint64_t last_saved_fixture_triangles_ = 0;
    bool last_shadow_skipped_ = false;
    ModeWipeScene mode_wipe_scene_{};
    RenderTarget2D* mode_wipe_snapshot_ = nullptr;
    int mode_wipe_from_ = -1;
    int mode_wipe_to_ = -1;
    bool initialized_ = false;
};

} // namespace e3d::dx12
