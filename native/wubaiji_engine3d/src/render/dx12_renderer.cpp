#include "render/dx12_renderer.hpp"
#include "render/three_dfg_lut.hpp"
#include "render/fixture_light_bounds.hpp"
#include "render/sun_shadow.hpp"

#ifdef QASCADE_ENABLE_TRACY
#  include <tracy/Tracy.hpp>
#else
#  define ZoneScopedN(name) do {} while (0)
#  define FrameMarkNamed(name) do {} while (0)
#  define TracyPlot(name, val) do {} while (0)
#endif

#include <algorithm>
#include <bit>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <span>
#include <string_view>

namespace e3d::dx12 {
namespace {

constexpr size_t kPresentSampleCapacity = 65536;
constexpr std::array kRenderStageColumns = {
    "slotWaitMs", "beforeRenderMs", "previewPolicyMs", "targetsMs", "waterContactMs",
    "resetCommandsMs", "intelSetMultiplierMs", "intelSetEnabledMs", "frameGenPolicyOtherMs", "xeLLMs",
    "lightingAtmosphereMs", "uploadBatchesMs", "shadowsMirrorMs", "mainSceneMs",
    "postFrameGenMs", "submitMs", "beforePresentMs", "presentMs", "afterPresentMs"
};
static_assert(kRenderStageColumns.size() == static_cast<size_t>(RenderStage::Count));
constexpr std::array kGpuPassColumns = {
    "environmentMs", "mirrorsAndShadowsMs", "skyMs", "mainModelsMs", "refractionAndOceanMs",
    "waterAndFxMs", "atmosphereMs", "bloomAndUpscaleMs", "finalCompositingMs"
};
static_assert(kGpuPassColumns.size() == GpuPassCapture::kPoints - 1);
constexpr std::array kWaterFxSubpassColumns = {
    "jetsMs", "dropletsMs", "waterContactMs", "fxAdditiveMs", "fxAlphaMs",
    "fxGasMs", "droneLedMs", "precipitationMs", "barriersMs"
};
static_assert(kWaterFxSubpassColumns.size() == GpuPassCapture::kWaterFxPoints - 1);
constexpr std::array kWaterFxCountColumns = {
    "waterJets", "dropletsSubmitted", "dropletsRanges", "waterContacts",
    "fxAdditive", "fxAlpha", "fxGas", "droneLeds",
    "precipRain", "precipSplashes", "precipSnow", "lamps",
    "pbrLamps", "didReflection", "didRefraction", "waterFxDraws"
};
static_assert(kWaterFxCountColumns.size() == GpuPassCapture::kWaterFxCountFields);

struct alignas(256) FrameCBData {
    glm::mat4 view;
    glm::mat4 proj;
    glm::mat4 view_proj;
    glm::mat4 prev_view_proj;
    glm::mat4 inv_view_proj;
    glm::mat4 light_view_proj;
    glm::vec4 cam_pos_time;
    glm::vec4 cam_fwd_near;
    glm::vec4 cam_right_far;
    glm::vec4 cam_up_fov;
    glm::vec4 sky_upper_day;
    glm::vec4 sky_lower_night;
    glm::vec4 ambient_cloud;
    glm::vec4 sun_dir_golden;
    glm::vec4 key_dir_shadow;
    glm::vec4 key_rad_twilight;
    glm::vec4 moon_dir_flags;
    glm::vec4 water_color_emit;
    glm::vec4 water_params;
    glm::vec4 impact_bounds;
    glm::vec4 lamp_policy;
    glm::vec4 screen_params;
    glm::vec4 misc_flags;
    glm::vec4 clip_refl_params;
    glm::vec4 sky_params;
    glm::vec4 ocean_optics;
    glm::vec4 ocean_layout;
    glm::vec4 scene_fog_color;
    glm::vec4 scene_fog_params;
    glm::vec4 environment_view;
    glm::vec4 star_basis_x;
    glm::vec4 star_basis_y;
    glm::vec4 star_basis_z;
    glm::vec4 night_sky;
    glm::vec4 sky_view;
    glm::vec4 fx_viewport;
    glm::vec4 imported_water_origin_period;
    glm::vec4 imported_water_tangents;
    glm::vec4 imported_water_strength;
    glm::mat4 fixture_shadow_view_proj;
    glm::vec4 fixture_pool_settings;
    std::array<glm::vec4, kFixtureLightPoolSize> fixture_pool_positions;
    std::array<glm::vec4, kFixtureLightPoolSize> fixture_pool_directions;
    std::array<glm::vec4, kFixtureLightPoolSize> fixture_pool_colors;
    glm::uvec4 virtual_fill_info;
    static constexpr size_t kMaxSceneFillLights = 24;
    std::array<glm::vec4, kMaxSceneFillLights> virtual_fill_position_range;
    std::array<glm::vec4, kMaxSceneFillLights> virtual_fill_color_intensity;
    std::array<glm::mat4, kFixtureLightPoolSize> fixture_shadow_view_projs;
    glm::vec4 optical_params; // x=dtSeconds, y=activeWaterY, z=livePerfMode, w=hasCustomPool
    glm::vec4 graphic_brush;
};

struct alignas(256) PostCBData {
    glm::vec4 input_size;
    glm::vec4 output_size;
    glm::vec4 params0;
    glm::vec4 params1;
    glm::vec4 cam_pos_mode;
    glm::mat4 inv_view_proj;
    glm::vec4 lamp_info;
    glm::mat4 volume_view_proj;
    glm::vec4 rim_light_dir_and_flags;
    glm::mat4 shadow_view_proj;
};

struct alignas(256) OverlayCBData {
    glm::mat4 view_proj;
    glm::vec4 screen;
};

struct GpuProjectorSlotData {
    glm::mat4 world_to_clip{1.0f};
    glm::vec4 params{0.0003f, 1.0f, 0.0f, 0.0f};       // depthBias, brightness, source mode, alphaKey
    glm::vec4 flags{1.0f, 1.0f, 1.0f, 0.0f};           // allowWaterscreen, allowModels, allowGround, allowWaterRefl
    glm::vec4 chroma{0.0f};                             // rgb=chromaLinear, w=tolerance
    glm::vec4 optics_a{0.0f, 0.08f, 0.0f, 0.0f};       // waterscreenMask, maskEdge, keystoneH, keystoneV
    glm::vec4 optics_b{0.02f, 0.02f, 0.02f, 0.02f};    // softEdgeL, softEdgeR, softEdgeT, softEdgeB
    glm::vec4 optics_c{1.0f, 2.2f, 12.0f, 0.0f};       // lumensScale, softEdgeGamma, focusDist, defocusBlur
    glm::vec4 optics_d{0.0f, 0.0f, 0.0f, 0.35f};       // projWorldPos, beamHaze
    glm::vec4 warp0{0.0f, 0.0f, 1.0f, 0.0f};           // TL, TR or linear RGBA of a solid source
    glm::vec4 warp1{1.0f, 1.0f, 0.0f, 1.0f};           // BR, BL
};

struct alignas(256) VideoProjectorCBData {
    glm::uvec4 header{0u, 0u, 0u, 0u};                 // active count, water slot bits, target mask, model slot bits
    glm::vec4  wall_params{1.0f, 1.0f, 0.0f, 0.0f};    // wallBrightness, wallAlphaMask, wallWaterRefl, flat texture
    glm::vec4  wall_chroma{0.0f};
    glm::vec4  wall_dims{8.0f, 4.5f, 0.020f, 0.45f};   // widthM, heightM, pitchM, holeRatio
    std::array<GpuProjectorSlotData, 4> slots{};
};

bool is_flat_video_texture(const VideoTexturePayload& payload) {
    // Solid RGBA is uploaded as a 4x4 sRGB texture. Timed media can replace it.
    const auto& pixels = payload.rgba8;
    return payload.video_path.empty() && payload.clips.empty() &&
           payload.width == 4 && payload.height == 4 && pixels.size() == 4u * 4u * 4u &&
           std::equal(pixels.begin() + 4, pixels.end(), pixels.begin());
}

glm::vec4 linear_solid_projector_color(const std::vector<uint8_t>& pixels) {
    constexpr float byte = 1.0f / 255.0f;
    return {srgb_to_linear(pixels[0] * byte), srgb_to_linear(pixels[1] * byte),
            srgb_to_linear(pixels[2] * byte), pixels[3] * byte};
}

inline uint64_t pack_batch_key(uint32_t mesh_id, uint32_t tex_id) noexcept {
    return (static_cast<uint64_t>(mesh_id) << 32) | static_cast<uint64_t>(tex_id);
}

inline uint32_t align_256(uint32_t v) noexcept {
    return (v + 255u) & ~255u;
}

struct FixtureLodView {
    glm::dvec3 eye;
    glm::dvec3 forward;
    double factor;
    bool orthographic;

    double pixels_per_meter(const glm::dvec3& center, double radius) const {
        if (orthographic) return factor;
        const auto relative = center - eye;
        const double depth = glm::dot(relative, forward);
        if (depth + radius <= 0.0) return 0.0;
        const double nearest = std::max(0.00001, depth - radius);
        const double lateral = std::sqrt(std::max(0.0, glm::dot(relative, relative) - depth * depth)) + radius;
        const double ratio = lateral / nearest;
        return (factor / nearest) * std::sqrt(1.0 + ratio * ratio);
    }
};
enum class FixtureLodPass : size_t { Main, Mirror, Refraction };

size_t choose_fixture_lod(const ModelPartGroup& group, const glm::mat4& transform,
                          std::span<const FixtureLodView> views, size_t previous) {
    const glm::dmat4 world(transform);
    const double scale = std::max({glm::length(glm::dvec3(world[0])), glm::length(glm::dvec3(world[1])),
                                   glm::length(glm::dvec3(world[2]))});
    const double radius = group.lod_radius * scale;
    const auto center = glm::dvec3(world * glm::dvec4(glm::dvec3(group.lod_center), 1.0));
    double pixels = 0.0;
    for (const auto& view : views) pixels = std::max(pixels, view.pixels_per_meter(center, radius));
    const double diameter = radius * 2.0 * pixels;
    if (diameter >= 96.0 || (previous == 0 && diameter > 86.4)) return 0;
    for (size_t level = group.lod_levels.size(); level > 0; --level) {
        const auto& option = group.lod_levels[level - 1];
        if (option.gpu_mesh_id && option.error * scale * pixels <= (previous == level ? 0.6 : 0.5)) return level;
    }
    return 0;
}

// Sea level in tools/orbit_surface.py, before uniform model scale.
constexpr float kOrbitSeaRadius = 5.5f;

// Reserved negative tintFlags.w values match the planet profiles in ps_pbr.
// The loader has already normalized local_path to Windows separators.
constexpr float orbit_planet_tag(std::string_view id, std::string_view path) noexcept {
    constexpr std::string_view prefix = "wbj.orbit/";
    constexpr std::string_view extension = ".glb";
    if (!id.starts_with(prefix) || !path.ends_with(extension)) return 0.0f;
    id.remove_prefix(prefix.size());
    path.remove_suffix(extension.size());
    if (!path.ends_with(id)) return 0.0f;
    path.remove_suffix(id.size());
    if (!path.ends_with(R"(\assets\worlds\orbit\)")) return 0.0f;
    constexpr std::string_view keys[] = {"tide", "cloud", "aurora", "forest", "ember", "free"};
    for (size_t i = 0; i < std::size(keys); ++i) {
        if (id == keys[i]) return -static_cast<float>(i + 1);
    }
    return 0.0f;
}

uint32_t scene_mesh_for_view(const ImportedSceneSubMesh& mesh, const ImportedSceneAsset& asset,
                             std::span<const FixtureLodView> views) {
    if (mesh.lod_levels.empty() || !mesh.lod_bounds.valid()) return mesh.gpu_mesh_id;
    const double scale = std::abs(static_cast<double>(asset.scale));
    const double radius = 0.5 * scale * glm::length(glm::dvec3(mesh.lod_bounds.max_pt - mesh.lod_bounds.min_pt));
    const auto center = glm::dvec3(asset.world_matrix * glm::vec4(mesh.lod_bounds.center(), 1.0f));
    double pixels = 0.0;
    for (const auto& view : views) pixels = std::max(pixels, view.pixels_per_meter(center, radius));
    if (2.0 * radius * pixels >= 512.0) return mesh.gpu_mesh_id;
    for (auto level = mesh.lod_levels.rbegin(); level != mesh.lod_levels.rend(); ++level) {
        if (level->gpu_mesh_id != 0 && level->error * scale * pixels <= 0.5) return level->gpu_mesh_id;
    }
    return mesh.gpu_mesh_id;
}

void append_box_lines(std::vector<OverlayLineVertex>& out, const glm::vec3& lo, const glm::vec3& hi, const glm::vec4& c) {
    const glm::vec3 p[8] = {
        {lo.x, lo.y, lo.z}, {hi.x, lo.y, lo.z}, {hi.x, hi.y, lo.z}, {lo.x, hi.y, lo.z},
        {lo.x, lo.y, hi.z}, {hi.x, lo.y, hi.z}, {hi.x, hi.y, hi.z}, {lo.x, hi.y, hi.z},
    };
    const int e[12][2] = {
        {0, 1}, {1, 2}, {2, 3}, {3, 0},
        {4, 5}, {5, 6}, {6, 7}, {7, 4},
        {0, 4}, {1, 5}, {2, 6}, {3, 7},
    };
    for (const auto& seg : e) {
        out.push_back({{p[seg[0]].x, p[seg[0]].y, p[seg[0]].z}, {c.r, c.g, c.b, c.a}});
        out.push_back({{p[seg[1]].x, p[seg[1]].y, p[seg[1]].z}, {c.r, c.g, c.b, c.a}});
    }
}

} // namespace

bool Dx12Renderer::initialize(
    HWND hwnd,
    uint32_t width,
    uint32_t height,
    bool prefer_warp,
    bool enable_debug_layer,
    const std::string& xess_dll_dir,
    std::string& out_error,
    const std::string& resource_root,
    bool prefer_hdr,
    const std::string& fsr_dll_dir) {
    ZoneScopedN("Dx12Renderer::initialize");
    shutdown();
    if (!dev_.initialize(prefer_warp, enable_debug_layer, out_error)) return false;
    if (!swapchain_.initialize(dev_, hwnd, width, height, prefer_hdr, out_error)) return false;
    native_names_enabled_ = false;
    if (hwnd) {
        wchar_t native_names[2]{};
        SetLastError(ERROR_SUCCESS);
        const DWORD length = GetEnvironmentVariableW(L"QASCADE_DX12_NATIVE_NAMES", native_names, 2);
        const bool unset = length == 0 && GetLastError() == ERROR_ENVVAR_NOT_FOUND;
        native_names_enabled_ = unset || (length == 1 && native_names[0] == L'1');
    }
    if (!pipelines_.initialize(dev_, out_error)) return false;
    atmosphere_luts_.initialize(dev_, resource_root);
    night_stars_.initialize(dev_, resource_root);
    if (night_stars_.count() && !create_render_target_2d(
        dev_, 2048, 1024, DXGI_FORMAT_R16G16B16A16_FLOAT, false, milky_way_)) {
        out_error = "Failed to allocate the Milky Way lookup";
        return false;
    }
    if (!environment_atlas_.initialize(dev_, out_error)) return false;
    auto empty_cube = D3D12_SHADER_RESOURCE_VIEW_DESC{};
    empty_cube.Format = DXGI_FORMAT_R16G16B16A16_FLOAT;
    empty_cube.ViewDimension = D3D12_SRV_DIMENSION_TEXTURECUBE;
    empty_cube.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
    empty_cube.TextureCube.MipLevels = 1;
    null_sky_cube_table_ = dev_.srv_heap().allocate();
    const auto empty_previous_cube = dev_.srv_heap().allocate();
    if (!null_sky_cube_table_.cpu.ptr || !empty_previous_cube.cpu.ptr) {
        out_error = "DX12 SRV descriptor heap exhausted";
        return false;
    }
    dev_.device()->CreateShaderResourceView(nullptr, &empty_cube, null_sky_cube_table_.cpu);
    dev_.device()->CreateShaderResourceView(nullptr, &empty_cube, empty_previous_cube.cpu);
    auto empty_view = empty_cube;
    empty_view.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
    empty_view.Texture2D.MipLevels = 1;
    null_sky_view_table_ = dev_.srv_heap().allocate();
    const auto empty_cloud_mask = dev_.srv_heap().allocate();
    if (!null_sky_view_table_.cpu.ptr || !empty_cloud_mask.cpu.ptr) {
        out_error = "DX12 SRV descriptor heap exhausted";
        return false;
    }
    dev_.device()->CreateShaderResourceView(nullptr, &empty_view, null_sky_view_table_.cpu);
    dev_.device()->CreateShaderResourceView(nullptr, &empty_view, empty_cloud_mask.cpu);
    if (atmosphere_luts_.ready()) {
        if (!cloud_sky_.initialize(dev_, resource_root, atmosphere_luts_, out_error)) return false;
        if (!cloud_view_.initialize(dev_, cloud_sky_.resources(), atmosphere_luts_, out_error)) return false;
        if (!cloud_aurora_.initialize(dev_, out_error)) return false;
        cloud_sky_initialized_ = true;
    }
    upscaler_.initialize(dev_, xess_dll_dir);
    std::string fg_error;
    frame_gen_.initialize(&dev_, xess_dll_dir, fg_error);
    preview_window_ = swapchain_.is_headless() ? nullptr : hwnd;
    if (preview_window_ || !fsr_dll_dir.empty()) {
        std::filesystem::path runtime;
        if (!fsr_dll_dir.empty()) {
            const auto dir_path = path_from_utf8(fsr_dll_dir);
            std::error_code ec;
            runtime = std::filesystem::is_regular_file(dir_path, ec)
                ? dir_path
                : (dir_path / "amd_fidelityfx_dx12.dll");
        } else {
            runtime = path_from_utf8(resource_root) / "resources" / "engine3d" / "fsr3" / "amd_fidelityfx_dx12.dll";
        }
        frame_gen_.load_fsr3_preview_runtime(runtime, fg_error);
    }

    /* 64 MiB per-frame Intel UMA L0 zero-copy dynamic upload ring (with automatic overflow growth) */
    for (auto& arena : frame_arenas_) {
        if (!arena.init(dev_, 64u * 1024u * 1024u)) {
            out_error = "Failed to initialize DX12 dynamic upload arena";
            return false;
        }
    }

    constexpr uint8_t white[4] = {255, 255, 255, 255};
    constexpr uint8_t black[4] = {0, 0, 0, 0};
    constexpr uint8_t flat_nrm[4] = {128, 128, 255, 255};
    if (!build_static_geometry() ||
        !create_static_texture(default_white_tex_, 1, 1, DXGI_FORMAT_R8G8B8A8_UNORM, white) ||
        !create_static_texture(default_black_tex_, 1, 1, DXGI_FORMAT_R8G8B8A8_UNORM, black) ||
        !create_static_texture(default_normal_tex_, 1, 1, DXGI_FORMAT_R8G8B8A8_UNORM, flat_nrm) ||
        !create_static_texture(environment_dfg_tex_, kDfgLutSize, kDfgLutSize, DXGI_FORMAT_R16G16_FLOAT,
                               kDfgLutTexels.data())) {
        out_error = "Failed to build DX12 static geometry or default texture";
        return false;
    }
    if (!ocean_spectrum_.initialize(dev_, out_error, resource_root)) return false;
    if (!create_depth_target_2d(dev_, 2u * kSunTileSize, kSunTileSize, shadow_depth_)) {
        out_error = "Failed to create DX12 shadow depth map";
        return false;
    }
    for (auto& pd : projector_depths_) {
        if (!create_depth_target_2d(dev_, 512, 512, pd)) {
            out_error = "Failed to create DX12 projector depth map";
            return false;
        }
    }
    video_media_.initialize(dev_);
    null_projector_depth_ = dev_.srv_heap().allocate();
    if (!null_projector_depth_.cpu.ptr) {
        out_error = "DX12 SRV descriptor heap exhausted";
        return false;
    }
    D3D12_SHADER_RESOURCE_VIEW_DESC empty_proj_depth{};
    empty_proj_depth.Format = DXGI_FORMAT_R32_FLOAT;
    empty_proj_depth.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
    empty_proj_depth.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
    empty_proj_depth.Texture2D.MipLevels = 1;
    dev_.device()->CreateShaderResourceView(nullptr, &empty_proj_depth, null_projector_depth_.cpu);
    if (!create_depth_target_2d(dev_, kFixtureShadowSize * 2u, kFixtureShadowSize * 2u, fixture_shadow_depth_)) {
        out_error = "Failed to create DX12 4-tile fixture shadow atlas";
        return false;
    }
    null_fixture_shadow_ = dev_.srv_heap().allocate();
    if (!null_fixture_shadow_.cpu.ptr) {
        out_error = "DX12 SRV descriptor heap exhausted";
        return false;
    }
    D3D12_SHADER_RESOURCE_VIEW_DESC empty_fixture_shadow{};
    empty_fixture_shadow.Format = DXGI_FORMAT_R32_FLOAT;
    empty_fixture_shadow.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
    empty_fixture_shadow.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
    empty_fixture_shadow.Texture2D.MipLevels = 1;
    dev_.device()->CreateShaderResourceView(nullptr, &empty_fixture_shadow, null_fixture_shadow_.cpu);
    if (!water_impact_.initialize(dev_, shadow_depth_.resource.Get(), out_error)) return false;

    const auto& fg_cfg = frame_gen_.config();
    if (!ensure_targets(swapchain_.width(), swapchain_.height(), swapchain_.width(), swapchain_.height(),
                        fg_cfg.half_res_reflection, fg_cfg.half_res_froxel, fg_cfg.half_res_bloom)) {
        out_error = "Failed to allocate DX12 render graph targets";
        return false;
    }

    initialized_ = true;
    return true;
}

void Dx12Renderer::shutdown() {
    invalidate_native_names();
    if (!initialized_) return;
    /* Strict teardown order: wait GPU idle -> release GPU resources -> FrameGen -> Upscaler -> Pipelines -> SwapChain -> Device */
    dev_.wait_idle();
    video_media_.shutdown();
    viewport_hud_.shutdown();
    gpu_pass_capture_ = {};
    end_offline_frame_generation();
    end_offline_hdr_packing();
    offline_generated_ = {};
    offline_pq_frame_ = {};
    offline_pq_generated_ = {};
    uploaded_meshes_.clear();
    retired_asset_drags_.clear();
    free_asset_drag_srvs_.clear();
    for (auto& bank : fixture_lod_levels_) bank.clear();
    uploaded_textures_.clear();
    next_tex_id_ = 1;
    next_mesh_id_ = 1;
    default_white_tex_ = {};
    default_black_tex_ = {};
    default_normal_tex_ = {};
    imported_water_normal_tex_ = {};
    imported_water_normal_path_.clear();
    imported_water_normal_loaded_ = false;
    environment_dfg_tex_ = {};
    smaa_.reset();
    precipitation_.reset();
    previous_rain_dim_ = 0.0f;
    smaa_area_tex_ = {};
    smaa_search_tex_ = {};
    atmosphere_luts_.reset();
    cloud_view_.reset();
    cloud_aurora_.reset();
    cloud_sky_.reset();
    cloud_sky_initialized_ = false;
    null_sky_cube_table_ = {};
    null_sky_view_table_ = {};
    null_fixture_shadow_ = {};
    night_stars_.reset();
    milky_way_ = {};
    milky_way_strips_ = 0;
    environment_atlas_.reset();
    filtered_sky_lighting_revision_ = 0;
    water_capture_.reset();
    ocean_mesh_ = {};
    water_targets_ = {};
    passes_ = {};
    xess_submissions_ = fsr_submissions_ = xess_failures_ = 0;
    ocean_spectrum_ = {};
    ocean_live_epoch_ = -1.0;
    fallback_nozzle_mesh_ = {};
    fallback_lamp_mesh_ = {};
    drone_airframe_mesh_ = {};
    proxy_box_mesh_ = {};
    imag_color_ = {};
    imag_depth_ = {};
    last_fixture_atlas_vp_.fill(glm::mat4(1.0f));
    last_fixture_atlas_src_.fill(kNoFixtureLight);
    last_fixture_atlas_mask_ = 0;
    last_motion_refl_s_ = -1.0;
    water_draw_cmd_sig_.Reset();
    compact_water_buf_.Reset();
    compact_water_state_ = D3D12_RESOURCE_STATE_COMMON;
    compact_water_capacity_ = 0;
    water_indirect_args_buf_.Reset();
    water_indirect_args_state_ = D3D12_RESOURCE_STATE_COMMON;
    water_impact_ = {};
    shadow_depth_ = {};
    fixture_shadow_depth_ = {};
    for (auto& pd : projector_depths_) pd = {};
    last_proj_depth_vp_.fill(glm::mat4(0.0f));
    last_proj_depth_pose_rev_ = 0;
    last_proj_depth_rig_rev_ = 0;
    last_proj_depth_assets_rev_ = 0;
    last_proj_depth_wall_count_ = 0;
    null_projector_depth_ = {};
    fixture_light_pool_ = {};
    last_fixture_shadow_source_ = kNoFixtureLight;
    scene_hdr_ = {};
    motion_vectors_ = {};
    reactive_mask_ = {};
    scene_depth_ = {};
    volumetric_rt_ = {};
    painter_sunrays_ = {};
    bloom_a_ = {};
    for (auto& target : bloom_horizontal_) target = {};
    for (auto& target : bloom_vertical_) target = {};
    upscale_a_ = {};
    upscale_b_ = {};
    hudless_copy_ = {};
    mode_wipe_scene_ = {};
    mode_wipe_snapshot_ = nullptr;
    preview_hdr_linear_ = {};
    cur_render_w_ = 0;
    cur_render_h_ = 0;
    cur_out_w_ = 0;
    cur_out_h_ = 0;
    cur_hudless_fmt_ = DXGI_FORMAT_UNKNOWN;
    has_prev_vp_ = false;
    for (auto& a : frame_arenas_) a.shutdown();
    for (auto& a : water_contact_arenas_) a.shutdown();
    readback_staging_.Reset();
    readback_capacity_ = 0;
    std::string preview_error;
    if (frame_gen_.has_fsr3_preview_proxy()) {
        frame_gen_.release_fsr3_preview(dev_, swapchain_, false, preview_error);
    }
    swapchain_.shutdown();
    frame_gen_.shutdown();
    upscaler_.shutdown();
    pipelines_.shutdown();
    dev_.shutdown();
    initialized_ = false;
}

bool Dx12Renderer::create_static_texture(GpuTexture2D& texture, uint32_t width, uint32_t height,
                                          DXGI_FORMAT format, const void* texels,
                                          uint16_t mip_count, size_t source_bytes) {
    std::array<D3D12_PLACED_SUBRESOURCE_FOOTPRINT, D3D12_REQ_MIP_LEVELS> footprints{};
    std::array<uint64_t, D3D12_REQ_MIP_LEVELS> row_bytes{};
    std::array<uint32_t, D3D12_REQ_MIP_LEVELS> row_counts{};
    if (mip_count == 0 || mip_count > footprints.size()) return false;
    D3D12_HEAP_PROPERTIES default_hp{};
    default_hp.Type = D3D12_HEAP_TYPE_DEFAULT;
    D3D12_RESOURCE_DESC td{};
    td.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D;
    td.Width = width;
    td.Height = height;
    td.DepthOrArraySize = 1;
    td.MipLevels = mip_count;
    td.Format = format;
    td.SampleDesc.Count = 1;
    ComPtr<ID3D12Resource> resource;
    if (FAILED(dev_.device()->CreateCommittedResource(&default_hp, D3D12_HEAP_FLAG_NONE, &td,
                                                      D3D12_RESOURCE_STATE_COPY_DEST, nullptr,
                                                      IID_PPV_ARGS(&resource)))) {
        return false;
    }
    uint64_t upload_bytes = 0;
    dev_.device()->GetCopyableFootprints(&td, 0, mip_count, 0, footprints.data(), row_counts.data(),
                                        row_bytes.data(), &upload_bytes);
    uint64_t tight_size = 0;
    for (uint32_t mip = 0; mip < mip_count; ++mip) tight_size += row_counts[mip] * row_bytes[mip];
    if (upload_bytes == UINT64_MAX || (source_bytes && source_bytes != tight_size)) return false;

    D3D12_HEAP_PROPERTIES upload_hp{};
    upload_hp.Type = D3D12_HEAP_TYPE_UPLOAD;
    D3D12_RESOURCE_DESC ub{};
    ub.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    ub.Width = upload_bytes;
    ub.Height = 1;
    ub.DepthOrArraySize = 1;
    ub.MipLevels = 1;
    ub.SampleDesc.Count = 1;
    ub.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    ComPtr<ID3D12Resource> up;
    if (FAILED(dev_.device()->CreateCommittedResource(&upload_hp, D3D12_HEAP_FLAG_NONE, &ub,
                                                      D3D12_RESOURCE_STATE_GENERIC_READ, nullptr, IID_PPV_ARGS(&up)))) {
        return false;
    }
    void* ptr = nullptr;
    D3D12_RANGE none{0, 0};
    if (FAILED(up->Map(0, &none, &ptr))) return false;
    const auto* source = static_cast<const uint8_t*>(texels);
    for (uint32_t mip = 0; mip < mip_count; ++mip) {
        const auto& footprint = footprints[mip];
        auto* destination = static_cast<uint8_t*>(ptr) + footprint.Offset;
        for (uint32_t row = 0; row < row_counts[mip]; ++row) {
            std::memcpy(destination + row * footprint.Footprint.RowPitch, source, static_cast<size_t>(row_bytes[mip]));
            source += row_bytes[mip];
        }
    }
    up->Unmap(0, nullptr);

    const bool ok = dev_.execute_immediate([&](ID3D12GraphicsCommandList* cmd) {
        D3D12_TEXTURE_COPY_LOCATION src{};
        src.pResource = up.Get();
        src.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
        D3D12_TEXTURE_COPY_LOCATION dst{};
        dst.pResource = resource.Get();
        dst.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
        for (uint32_t mip = 0; mip < mip_count; ++mip) {
            src.PlacedFootprint = footprints[mip];
            dst.SubresourceIndex = mip;
            cmd->CopyTextureRegion(&dst, 0, 0, 0, &src, nullptr);
        }
        D3D12_RESOURCE_BARRIER b{};
        b.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
        b.Transition = {resource.Get(), D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                        D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE};
        cmd->ResourceBarrier(1, &b);
    });
    if (!ok) return false;

    if (!texture.srv.cpu.ptr) texture.srv = dev_.srv_heap().allocate();
    if (!texture.srv.cpu.ptr) return false;
    D3D12_SHADER_RESOURCE_VIEW_DESC srvd{};
    srvd.Format = format;
    srvd.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
    srvd.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
    srvd.Texture2D.MipLevels = mip_count;
    dev_.device()->CreateShaderResourceView(resource.Get(), &srvd, texture.srv.cpu);
    texture.resource = std::move(resource);
    texture.width = width;
    texture.height = height;
    return true;
}

bool Dx12Renderer::upload_imported_water_normal(const std::string& path) {
    constexpr std::streamoff max_bytes = 96 * 1024 * 1024;
    constexpr uint32_t dds_magic = 0x20534444u, dx10_fourcc = 0x30315844u;
    std::ifstream file(path_from_utf8(path), std::ios::binary | std::ios::ate);
    const auto size = file.tellg();
    std::array<uint32_t, 37> header{}; // DDS magic, DDS_HEADER and DDS_HEADER_DXT10.
    if (size <= static_cast<std::streamoff>(sizeof(header)) || size > max_bytes) return false;
    file.seekg(0);
    if (!file.read(reinterpret_cast<char*>(header.data()), sizeof(header))) return false;
    if (header[0] != dds_magic || header[1] != 124u || header[19] != 32u ||
        !(header[20] & 4u) || header[21] != dx10_fourcc || header[33] != 3u ||
        (header[34] & 4u) || header[35] != 1u) return false;
    const auto format = static_cast<DXGI_FORMAT>(header[32]);
    const uint32_t height = header[3], width = header[4], mips = std::max(1u, header[7]);
    if ((format != DXGI_FORMAT_BC5_UNORM && format != DXGI_FORMAT_BC7_UNORM) ||
        !width || !height || std::max(width, height) > 8192u || mips > std::bit_width(std::max(width, height))) return false;
    std::vector<uint8_t> blocks(static_cast<size_t>(size) - sizeof(header));
    if (!file.read(reinterpret_cast<char*>(blocks.data()), static_cast<std::streamsize>(blocks.size()))) return false;
    return create_static_texture(imported_water_normal_tex_, width, height, format, blocks.data(),
                                 static_cast<uint16_t>(mips), blocks.size());
}

bool Dx12Renderer::sync_imported_water_normal(const ImportedWaterNormal* material) {
    if (!material || material->bump_scale == 0.0f) return false;
    if (material->path != imported_water_normal_path_) {
        imported_water_normal_path_ = material->path;
        imported_water_normal_loaded_ = upload_imported_water_normal(material->path);
    }
    return imported_water_normal_loaded_;
}

bool Dx12Renderer::ensure_water_compact_buffers(uint32_t needed_count) {
    if (!water_draw_cmd_sig_) {
        D3D12_INDIRECT_ARGUMENT_DESC arg_desc{};
        arg_desc.Type = D3D12_INDIRECT_ARGUMENT_TYPE_DRAW;
        D3D12_COMMAND_SIGNATURE_DESC sig_desc{};
        sig_desc.ByteStride = sizeof(D3D12_DRAW_ARGUMENTS);
        sig_desc.NumArgumentDescs = 1;
        sig_desc.pArgumentDescs = &arg_desc;
        if (FAILED(dev_.device()->CreateCommandSignature(&sig_desc, nullptr, IID_PPV_ARGS(&water_draw_cmd_sig_)))) {
            water_draw_cmd_sig_.Reset();
            return false;
        }
    }
    D3D12_HEAP_PROPERTIES default_heap{};
    default_heap.Type = D3D12_HEAP_TYPE_DEFAULT;
    default_heap.CreationNodeMask = 1;
    default_heap.VisibleNodeMask = 1;
    if (!water_indirect_args_buf_) {
        D3D12_RESOURCE_DESC args_desc{};
        args_desc.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
        args_desc.Width = sizeof(D3D12_DRAW_ARGUMENTS);
        args_desc.Height = 1;
        args_desc.DepthOrArraySize = 1;
        args_desc.MipLevels = 1;
        args_desc.SampleDesc.Count = 1;
        args_desc.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        args_desc.Flags = D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS;
        if (FAILED(dev_.device()->CreateCommittedResource(
                &default_heap, D3D12_HEAP_FLAG_NONE, &args_desc,
                D3D12_RESOURCE_STATE_COMMON, nullptr, IID_PPV_ARGS(&water_indirect_args_buf_)))) {
            water_indirect_args_buf_.Reset();
            return false;
        }
        water_indirect_args_state_ = D3D12_RESOURCE_STATE_COMMON;
    }
    if (needed_count > compact_water_capacity_) {
        if (compact_water_buf_) dev_.wait_idle();
        const uint32_t next_cap = std::max<uint32_t>(
            needed_count > 524288u ? 5500000u : 524288u,
            needed_count + (needed_count >> 2));
        const uint64_t bytes = static_cast<uint64_t>(next_cap) * 32ull;
        D3D12_RESOURCE_DESC buf_desc{};
        buf_desc.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
        buf_desc.Width = bytes;
        buf_desc.Height = 1;
        buf_desc.DepthOrArraySize = 1;
        buf_desc.MipLevels = 1;
        buf_desc.SampleDesc.Count = 1;
        buf_desc.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        buf_desc.Flags = D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS;
        ComPtr<ID3D12Resource> next_buf;
        if (FAILED(dev_.device()->CreateCommittedResource(
                &default_heap, D3D12_HEAP_FLAG_NONE, &buf_desc,
                D3D12_RESOURCE_STATE_COMMON, nullptr, IID_PPV_ARGS(&next_buf)))) {
            return false;
        }
        compact_water_buf_ = std::move(next_buf);
        compact_water_state_ = D3D12_RESOURCE_STATE_COMMON;
        compact_water_capacity_ = next_cap;
    }
    return compact_water_buf_ != nullptr && water_indirect_args_buf_ != nullptr && water_draw_cmd_sig_ != nullptr;
}

void Dx12Renderer::dispatch_water_particles_cull(
    ID3D12GraphicsCommandList* cmd,
    D3D12_GPU_VIRTUAL_ADDRESS fcb_gpu,
    const glm::mat4& view_proj,
    D3D12_GPU_VIRTUAL_ADDRESS lamps_gpu,
    D3D12_GPU_VIRTUAL_ADDRESS droplets_gpu,
    uint32_t range_offset,
    uint32_t tile_offset,
    float keep,
    uint32_t lamp_count,
    uint32_t submitted,
    bool preserve_dark,
    const glm::vec4& proj_ws_bounds_xz) {
    transition_resource(cmd, compact_water_buf_.Get(), compact_water_state_, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
    transition_resource(cmd, water_indirect_args_buf_.Get(), water_indirect_args_state_, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);

    const uint32_t total_groups = (submitted + 255u) / 256u;
    const uint32_t disp_x = std::min<uint32_t>(total_groups, 32768u);
    const uint32_t disp_y = (total_groups + disp_x - 1u) / std::max(1u, disp_x);
    const uint32_t dispatch_stride = disp_x * 256u;

    const uint32_t draw_c[4]{range_offset, tile_offset, std::bit_cast<uint32_t>(keep), lamp_count};
    // Culling uses the unnormalized clip planes for this pass. Compute their
    // normal lengths once on the CPU and round outwards at the frustum boundary.
    const glm::mat4 rows = glm::transpose(view_proj);
    const auto plane_length = [](const glm::vec4& plane) {
        return std::bit_cast<uint32_t>(glm::length(glm::vec3(plane)) * (1.0f + 1e-6f));
    };
    const uint32_t cull_c[16]{
        submitted, compact_water_capacity_, dispatch_stride, preserve_dark ? 1u : 0u,
        std::bit_cast<uint32_t>(proj_ws_bounds_xz.x), std::bit_cast<uint32_t>(proj_ws_bounds_xz.y),
        std::bit_cast<uint32_t>(proj_ws_bounds_xz.z), std::bit_cast<uint32_t>(proj_ws_bounds_xz.w),
        plane_length(rows[3] + rows[0]), plane_length(rows[3] - rows[0]),
        plane_length(rows[3] + rows[1]), plane_length(rows[3] - rows[1]),
        plane_length(rows[2]), plane_length(rows[3] - rows[2]), 0, 0,
    };

    cmd->SetComputeRootSignature(pipelines_.water_cull_root_sig.Get());
    cmd->SetComputeRootConstantBufferView(0, fcb_gpu);
    cmd->SetComputeRoot32BitConstants(1, 4, draw_c, 0);
    cmd->SetComputeRoot32BitConstants(2, _countof(cull_c), cull_c, 0);
    cmd->SetComputeRootShaderResourceView(3, lamps_gpu);
    cmd->SetComputeRootShaderResourceView(4, droplets_gpu);
    cmd->SetComputeRootUnorderedAccessView(5, compact_water_buf_->GetGPUVirtualAddress());
    cmd->SetComputeRootUnorderedAccessView(6, water_indirect_args_buf_->GetGPUVirtualAddress());

    cmd->SetPipelineState(pipelines_.pso_water_particles_reset.Get());
    cmd->Dispatch(1u, 1u, 1u);

    D3D12_RESOURCE_BARRIER uav{};
    uav.Type = D3D12_RESOURCE_BARRIER_TYPE_UAV;
    uav.UAV.pResource = water_indirect_args_buf_.Get();
    cmd->ResourceBarrier(1, &uav);

    cmd->SetPipelineState(pipelines_.pso_water_particles_cull.Get());
    cmd->Dispatch(disp_x, disp_y, 1u);

    transition_resource(cmd, compact_water_buf_.Get(), compact_water_state_, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
    transition_resource(cmd, water_indirect_args_buf_.Get(), water_indirect_args_state_, D3D12_RESOURCE_STATE_INDIRECT_ARGUMENT);
}

bool Dx12Renderer::build_static_geometry() {
    // The original water mesh samples the displacement at a 256-segment grid.
    const int N = 256;
    std::vector<glm::vec3> ocean_v;
    std::vector<uint32_t> ocean_i;
    ocean_v.reserve(static_cast<size_t>(N + 1) * (N + 1));
    ocean_i.reserve(static_cast<size_t>(N) * N * 6);
    for (int iz = 0; iz <= N; ++iz) {
        const float vz = (static_cast<float>(iz) / static_cast<float>(N)) * 2.0f - 1.0f;
        const float z = static_cast<float>(vz * (90.0 + std::pow(std::abs(vz), 4.0) * 6000.0));
        for (int ix = 0; ix <= N; ++ix) {
            const float vx = (static_cast<float>(ix) / static_cast<float>(N)) * 2.0f - 1.0f;
            const float x = static_cast<float>(vx * (90.0 + std::pow(std::abs(vx), 4.0) * 6000.0));
            ocean_v.emplace_back(x, 0.0f, z);
        }
    }
    for (int iz = 0; iz < N; ++iz) {
        for (int ix = 0; ix < N; ++ix) {
            const uint32_t a = static_cast<uint32_t>(iz * (N + 1) + ix);
            const uint32_t b = a + 1;
            const uint32_t c = a + static_cast<uint32_t>(N + 1);
            const uint32_t d = c + 1;
            ocean_i.insert(ocean_i.end(), {a, c, b, b, c, d});
        }
    }
    if (!upload_static_mesh(dev_, ocean_v.data(), static_cast<uint32_t>(ocean_v.size()), sizeof(glm::vec3),
                            ocean_i.data(), static_cast<uint32_t>(ocean_i.size()), ocean_mesh_)) {
        return false;
    }

    std::vector<PbrVertex> v;
    std::vector<uint32_t> idx;
    build_procedural_cylinder(v, idx, 0.065f, 0.24f, 12, glm::vec3(0.58f, 0.62f, 0.68f), 0.78f, 0.30f);
    if (!upload_static_mesh(dev_, v.data(), static_cast<uint32_t>(v.size()), sizeof(PbrVertex),
                            idx.data(), static_cast<uint32_t>(idx.size()), fallback_nozzle_mesh_)) {
        return false;
    }

    build_procedural_cylinder(v, idx, 0.09f, 0.12f, 12, glm::vec3(0.18f, 0.20f, 0.24f), 0.65f, 0.35f);
    if (!upload_static_mesh(dev_, v.data(), static_cast<uint32_t>(v.size()), sizeof(PbrVertex),
                            idx.data(), static_cast<uint32_t>(idx.size()), fallback_lamp_mesh_)) {
        return false;
    }

    build_quadcopter_airframe_mesh(v, idx);
    if (!upload_static_mesh(dev_, v.data(), static_cast<uint32_t>(v.size()), sizeof(PbrVertex),
                            idx.data(), static_cast<uint32_t>(idx.size()), drone_airframe_mesh_)) {
        return false;
    }

    // Unit solid proxy box [-0.5, 0.5]^3 for depth-tested GPU instanced locator & formation proxies
    v.clear();
    idx.clear();
    auto push_face = [&](const glm::vec3& n, const glm::vec3& a, const glm::vec3& b, const glm::vec3& c, const glm::vec3& d) {
        const uint32_t base = static_cast<uint32_t>(v.size());
        auto push_v = [&](const glm::vec3& p, float u, float tv) {
            PbrVertex pv{};
            pv.pos[0] = p.x; pv.pos[1] = p.y; pv.pos[2] = p.z;
            pv.normal[0] = n.x; pv.normal[1] = n.y; pv.normal[2] = n.z;
            pv.color[0] = 0.88f; pv.color[1] = 0.92f; pv.color[2] = 0.96f;
            pv.metallic = 0.25f; pv.roughness = 0.35f;
            pv.uv[0] = u; pv.uv[1] = tv;
            v.push_back(pv);
        };
        push_v(a, 0.0f, 0.0f);
        push_v(b, 1.0f, 0.0f);
        push_v(c, 1.0f, 1.0f);
        push_v(d, 0.0f, 1.0f);
        idx.insert(idx.end(), {base, base + 1, base + 2, base, base + 2, base + 3});
    };
    push_face({0, 0, 1},  {-0.5f,-0.5f, 0.5f}, { 0.5f,-0.5f, 0.5f}, { 0.5f, 0.5f, 0.5f}, {-0.5f, 0.5f, 0.5f});
    push_face({0, 0,-1},  { 0.5f,-0.5f,-0.5f}, {-0.5f,-0.5f,-0.5f}, {-0.5f, 0.5f,-0.5f}, { 0.5f, 0.5f,-0.5f});
    push_face({1, 0, 0},  { 0.5f,-0.5f, 0.5f}, { 0.5f,-0.5f,-0.5f}, { 0.5f, 0.5f,-0.5f}, { 0.5f, 0.5f, 0.5f});
    push_face({-1,0, 0},  {-0.5f,-0.5f,-0.5f}, {-0.5f,-0.5f, 0.5f}, {-0.5f, 0.5f, 0.5f}, {-0.5f, 0.5f,-0.5f});
    push_face({0, 1, 0},  {-0.5f, 0.5f, 0.5f}, { 0.5f, 0.5f, 0.5f}, { 0.5f, 0.5f,-0.5f}, {-0.5f, 0.5f,-0.5f});
    push_face({0,-1, 0},  {-0.5f,-0.5f,-0.5f}, { 0.5f,-0.5f,-0.5f}, { 0.5f,-0.5f, 0.5f}, {-0.5f,-0.5f, 0.5f});
    if (!upload_static_mesh(dev_, v.data(), static_cast<uint32_t>(v.size()), sizeof(PbrVertex),
                            idx.data(), static_cast<uint32_t>(idx.size()), proxy_box_mesh_)) {
        return false;
    }

    return true;
}

bool Dx12Renderer::ensure_targets(
    uint32_t render_w,
    uint32_t render_h,
    uint32_t out_w,
    uint32_t out_h,
    bool half_res_refl,
    bool half_res_froxel,
    bool half_res_bloom,
    bool update_water_targets) {
    render_w = std::clamp(render_w, 1u, 8192u);
    render_h = std::clamp(render_h, 1u, 8192u);
    out_w = std::clamp(out_w, 1u, 8192u);
    out_h = std::clamp(out_h, 1u, 8192u);
    const DXGI_FORMAT bb_fmt = swapchain_.format();
    const uint32_t refl_w = half_res_refl ? (out_w + 1u) / 2u : out_w;
    const uint32_t refl_h = half_res_refl ? (out_h + 1u) / 2u : out_h;
    const bool same_water_size = !update_water_targets || water_targets_.matches_size(refl_w, refl_h);
    const bool same_scene = render_w == cur_render_w_ && render_h == cur_render_h_ && out_w == cur_out_w_ && out_h == cur_out_h_ &&
        half_res_refl == cur_half_refl_ && half_res_froxel == cur_half_froxel_ &&
        half_res_bloom == cur_half_bloom_ && bb_fmt == cur_hudless_fmt_;
    if (same_scene && same_water_size) return true;
    dev_.wait_idle();
    if (!same_water_size && !water_targets_.resize(dev_, refl_w, refl_h)) return false;
    water_capture_.reset();

    const float zero[4] = {0.0f, 0.0f, 0.0f, 0.0f};
    const uint32_t vol_w = half_res_froxel ? (render_w + 1u) / 2u : render_w;
    const uint32_t vol_h = half_res_froxel ? (render_h + 1u) / 2u : render_h;
    const uint32_t bloom_seed_w = half_res_bloom ? (render_w + 1u) / 2u : render_w;
    const uint32_t bloom_seed_h = half_res_bloom ? (render_h + 1u) / 2u : render_h;
    const uint32_t bloom_w = (bloom_seed_w + 1u) / 2u;
    const uint32_t bloom_h = (bloom_seed_h + 1u) / 2u;

    if (!create_render_target_2d(dev_, render_w, render_h, DXGI_FORMAT_R16G16B16A16_FLOAT, true, scene_hdr_, zero) ||
        !create_render_target_2d(dev_, render_w, render_h, DXGI_FORMAT_R16G16_FLOAT, false, motion_vectors_, zero) ||
        !create_render_target_2d(dev_, render_w, render_h, DXGI_FORMAT_R8_UNORM, false, reactive_mask_, zero) ||
        !create_depth_target_2d(dev_, render_w, render_h, scene_depth_) ||
        !create_render_target_2d(dev_, vol_w, vol_h, DXGI_FORMAT_R16G16B16A16_FLOAT, false, volumetric_rt_, zero) ||
        !create_render_target_2d(dev_, (render_w + 1) / 2, (render_h + 1) / 2,
                                 DXGI_FORMAT_R16_FLOAT, false, painter_sunrays_, zero) ||
        !create_render_target_2d(dev_, bloom_w, bloom_h, DXGI_FORMAT_R16G16B16A16_FLOAT, false, bloom_a_, zero) ||
        !create_render_target_2d(dev_, out_w, out_h, DXGI_FORMAT_R16G16B16A16_FLOAT, true, upscale_a_, zero) ||
        !create_render_target_2d(dev_, out_w, out_h, DXGI_FORMAT_R16G16B16A16_FLOAT, true, upscale_b_, zero) ||
        !create_render_target_2d(dev_, out_w, out_h, bb_fmt, false, hudless_copy_, zero)) {
        return false;
    }
    if (swapchain_.uses_pq()) {
        if (!create_render_target_2d(dev_, out_w, out_h, DXGI_FORMAT_R16G16B16A16_FLOAT, false, preview_hdr_linear_, zero)) {
            return false;
        }
    } else {
        preview_hdr_linear_.resource.Reset();
    }
    uint32_t mip_w = bloom_w, mip_h = bloom_h;
    for (size_t mip = 0; mip < kBloomMipCount; ++mip) {
        if (!create_render_target_2d(dev_, mip_w, mip_h, DXGI_FORMAT_R16G16B16A16_FLOAT, false, bloom_horizontal_[mip], zero) ||
            !create_render_target_2d(dev_, mip_w, mip_h, DXGI_FORMAT_R16G16B16A16_FLOAT, false, bloom_vertical_[mip], zero)) {
            return false;
        }
        mip_w = (mip_w + 1u) / 2u;
        mip_h = (mip_h + 1u) / 2u;
    }

    cur_render_w_ = render_w;
    cur_render_h_ = render_h;
    cur_out_w_ = out_w;
    cur_out_h_ = out_h;
    cur_half_refl_ = half_res_refl;
    cur_half_froxel_ = half_res_froxel;
    cur_half_bloom_ = half_res_bloom;
    cur_hudless_fmt_ = bb_fmt;
    has_prev_vp_ = false;
    mode_wipe_scene_ = {};
    mode_wipe_snapshot_ = nullptr;
    return true;
}

bool Dx12Renderer::resize(uint32_t width, uint32_t height, bool prefer_hdr, std::string& out_error) {
    ZoneScopedN("Dx12Renderer::resize");
    if (!initialized_) return false;
    if (width == 0 || height == 0) return true; /* Minimized window guard */

    if (!swapchain_.is_headless() &&
        (frame_gen_.has_fsr3_preview_proxy() || frame_gen_.has_proxy_swapchain())) {
        const uint32_t w = std::clamp(width, 1u, 8192u);
        const uint32_t h = std::clamp(height, 1u, 8192u);
        const bool want_hdr = prefer_hdr && dev_.query_hdr_display(preview_window_).enabled;
        const DXGI_FORMAT want_fmt = want_hdr ? (swapchain_.uses_pq() ? swapchain_.format() :
            DXGI_FORMAT_R16G16B16A16_FLOAT) : DXGI_FORMAT_R8G8B8A8_UNORM;
        if (w != swapchain_.width() || h != swapchain_.height() || want_fmt != swapchain_.format()) {
            if (!restore_native_preview(out_error)) {
                invalidate_native_names();
                return false;
            }
            attempted_preview_provider_ = PreviewProvider::Native;
            last_live_frame_start_ = {};
        }
    }
    const auto old_width = swapchain_.width();
    const auto old_height = swapchain_.height();
    const auto old_format = swapchain_.format();
    if (!swapchain_.resize(dev_, width, height, prefer_hdr, out_error)) {
        invalidate_native_names();
        return false;
    }
    if (old_width != swapchain_.width() || old_height != swapchain_.height() || old_format != swapchain_.format()) {
        attempted_preview_provider_ = PreviewProvider::Native;
        last_live_frame_start_ = {};
    }

    const auto& fg_cfg = frame_gen_.config();
    const float target_hz = static_cast<float>(std::max(30u, fg_cfg.target_refresh_hz));
    upscaler_.set_responsive_mask_enabled(fg_cfg.reactive_mask_enabled);
    upscaler_.update_resolution(dev_, swapchain_.width(), swapchain_.height(), last_frame_ms_, target_hz);
    const auto st = upscaler_.status();
    const bool targets_ready = ensure_targets(st.render_width, st.render_height, swapchain_.width(), swapchain_.height(),
                                              fg_cfg.half_res_reflection, fg_cfg.half_res_froxel, fg_cfg.half_res_bloom);
    if (!targets_ready) invalidate_native_names();
    return targets_ready;
}

bool Dx12Renderer::restore_native_preview(std::string& error) {
    if (frame_gen_.has_fsr3_preview_proxy()) {
        return frame_gen_.release_fsr3_preview(dev_, swapchain_, true, error);
    }
    if (!frame_gen_.has_proxy_swapchain()) return true;
    dev_.wait_idle();
    swapchain_.detach_raw().Reset();
    frame_gen_.destroy_proxy_swapchain();
    return swapchain_.restore_native(dev_, error);
}

bool Dx12Renderer::sync_preview_frame_generation(bool requires_exact_transparency, std::string& error) {
    if (swapchain_.is_headless()) return true;
    const auto mode = frame_gen_.config().fg_mode;
    const auto now = std::chrono::steady_clock::now();
    const bool automatic = mode == FrameGenMode::Auto120Hz;
    const bool observe_cooldown = automatic && !frame_gen_.config().force_enable_fg;
    if (automatic && requires_exact_transparency &&
        (frame_gen_.has_fsr3_preview_proxy() || frame_gen_.has_proxy_swapchain())) {
        return true;
    }
    const bool may_attach = frame_gen_.permits_preview_proxy() && (!observe_cooldown || now >= retry_auto_preview_after_);
    const bool use_proxy = may_attach && !(automatic && requires_exact_transparency);
    const bool use_amd = use_proxy && frame_gen_.wants_fsr3_preview(swapchain_);
    const bool intel_color_supported = !swapchain_.is_hdr_active() || pipelines_.pso_preview_hdr_pq;
    const bool use_intel = use_proxy && !use_amd && intel_color_supported && frame_gen_.has_xess_fg_dll() &&
        dev_.gpu_profile().is_intel && mode != FrameGenMode::FSR3_FG_2x;
    const auto provider = use_amd ? PreviewProvider::Amd : use_intel ? PreviewProvider::Intel : PreviewProvider::Native;
    if (provider == attempted_preview_provider_) return swapchain_.raw() != nullptr;
    if (!restore_native_preview(error)) return false;
    if (automatic && provider == PreviewProvider::Native) {
        retry_auto_preview_after_ = now + std::chrono::seconds(1);
    }
    attempted_preview_provider_ = provider;
    last_live_frame_start_ = {};
    has_prev_vp_ = false;
    if (provider == PreviewProvider::Native) return true;
    if (provider == PreviewProvider::Amd) {
        frame_gen_.init_fsr3_preview(dev_, swapchain_, error);
        return swapchain_.raw() != nullptr;
    }

    dev_.wait_idle();
    const bool hdr = swapchain_.is_hdr_active();
    if (hdr) {
        if (!swapchain_.restore_native(dev_, error, true)) {
            std::fprintf(stderr, "DX12 HDR10 preview fallback: %s\n", error.c_str());
            return swapchain_.restore_native(dev_, error);
        }
    }
    auto raw = swapchain_.detach_raw();
    if (frame_gen_.init_proxy_swapchain_from_existing(dev_, raw, error) &&
        swapchain_.adopt_proxy_swapchain(dev_, std::move(raw), error)) {
        return true;
    }
    std::fprintf(stderr, "DX12 XeSS-FG preview fallback: %s\n", error.c_str());
    if (!hdr && raw && swapchain_.adopt_proxy_swapchain(dev_, std::move(raw), error)) return true;
    raw.Reset();
    swapchain_.detach_raw().Reset();
    frame_gen_.destroy_proxy_swapchain();
    return swapchain_.restore_native(dev_, error);
}

void Dx12Renderer::sync_meshes(DeviceModelLibrary& models, SceneAssetManager* assets,
                               VisualSceneData* visual_scene, bool transient_assets) {
    if (!initialized_) return;

    struct PendingMeshUpload {
        uint32_t* out_id_ptr = nullptr;
        const uint32_t* shared_vertex_id = nullptr;
        uint32_t assigned_id = 0;
        uint64_t vb_bytes = 0;
        uint64_t ib_bytes = 0;
        uint32_t vertex_count = 0;
        uint32_t index_count = 0;
        ComPtr<ID3D12Resource> vb_default;
        ComPtr<ID3D12Resource> vb_upload;
        ComPtr<ID3D12Resource> ib_default;
        ComPtr<ID3D12Resource> ib_upload;
    };

    struct PendingTexUpload {
        uint32_t* out_id_ptr = nullptr;
        bool* clear_dirty_ptr = nullptr;
        uint32_t assigned_id = 0;
        bool reuse_existing = false;
        uint32_t width = 0;
        uint32_t height = 0;
        uint16_t mip_count = 1;
        std::array<D3D12_PLACED_SUBRESOURCE_FOOTPRINT, D3D12_REQ_MIP_LEVELS> footprints{};
        DXGI_FORMAT format = DXGI_FORMAT_R8G8B8A8_UNORM_SRGB;
        ComPtr<ID3D12Resource> tex_default;
        ComPtr<ID3D12Resource> tex_upload;
    };

    std::vector<PendingMeshUpload> batch;
    std::vector<PendingTexUpload> tex_batch;

    D3D12_HEAP_PROPERTIES default_hp{};
    default_hp.Type = D3D12_HEAP_TYPE_DEFAULT;
    D3D12_HEAP_PROPERTIES upload_hp{};
    upload_hp.Type = D3D12_HEAP_TYPE_UPLOAD;
    auto make_buf_desc = [](uint64_t bytes) {
        D3D12_RESOURCE_DESC d{};
        d.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
        d.Width = std::max<uint64_t>(256, bytes);
        d.Height = 1;
        d.DepthOrArraySize = 1;
        d.MipLevels = 1;
        d.Format = DXGI_FORMAT_UNKNOWN;
        d.SampleDesc.Count = 1;
        d.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        return d;
    };

    auto stage_mesh = [&](const std::vector<PbrVertex>& verts, const std::vector<uint32_t>& idxs,
                          uint32_t* id_slot, const uint32_t* shared_vertex_id = nullptr) {
        if (verts.empty()) return false;
        PendingMeshUpload item;
        item.out_id_ptr = id_slot;
        item.shared_vertex_id = shared_vertex_id;
        item.assigned_id = next_mesh_id_++;
        item.vertex_count = static_cast<uint32_t>(verts.size());
        item.index_count = static_cast<uint32_t>(idxs.size());
        item.vb_bytes = static_cast<uint64_t>(item.vertex_count) * sizeof(PbrVertex);
        item.ib_bytes = static_cast<uint64_t>(item.index_count) * sizeof(uint32_t);
        void* mapped = nullptr;
        D3D12_RANGE none{0, 0};
        if (!shared_vertex_id) {
            const auto vb_d = make_buf_desc(item.vb_bytes);
            if (FAILED(dev_.device()->CreateCommittedResource(&default_hp, D3D12_HEAP_FLAG_NONE, &vb_d,
                    D3D12_RESOURCE_STATE_COPY_DEST, nullptr, IID_PPV_ARGS(&item.vb_default))) ||
                FAILED(dev_.device()->CreateCommittedResource(&upload_hp, D3D12_HEAP_FLAG_NONE, &vb_d,
                    D3D12_RESOURCE_STATE_GENERIC_READ, nullptr, IID_PPV_ARGS(&item.vb_upload))) ||
                FAILED(item.vb_upload->Map(0, &none, &mapped))) return false;
            std::memcpy(mapped, verts.data(), static_cast<size_t>(item.vb_bytes));
            item.vb_upload->Unmap(0, nullptr);
        }

        if (item.index_count > 0) {
            const auto ib_d = make_buf_desc(item.ib_bytes);
            if (FAILED(dev_.device()->CreateCommittedResource(&default_hp, D3D12_HEAP_FLAG_NONE, &ib_d,
                    D3D12_RESOURCE_STATE_COPY_DEST, nullptr, IID_PPV_ARGS(&item.ib_default))) ||
                FAILED(dev_.device()->CreateCommittedResource(&upload_hp, D3D12_HEAP_FLAG_NONE, &ib_d,
                    D3D12_RESOURCE_STATE_GENERIC_READ, nullptr, IID_PPV_ARGS(&item.ib_upload))) ||
                FAILED(item.ib_upload->Map(0, &none, &mapped))) return false;
            std::memcpy(mapped, idxs.data(), static_cast<size_t>(item.ib_bytes));
            item.ib_upload->Unmap(0, nullptr);
        }
        batch.push_back(std::move(item));
        return true;
    };

    auto stage_rgba8_tex = [&](uint32_t width, uint32_t height, const std::vector<uint8_t>& rgba8, bool is_srgb,
                               uint32_t* out_id_ptr, bool* clear_dirty_ptr, uint32_t existing_id,
                               const DecodedSceneTexture* mip_source = nullptr) -> bool {
        if (rgba8.empty() || width == 0 || height == 0 ||
            std::max(width, height) > D3D12_REQ_TEXTURE2D_U_OR_V_DIMENSION) return false;
        const uint64_t row_bytes64 = static_cast<uint64_t>(width) * 4ull;
        const uint64_t required_bytes = row_bytes64 * static_cast<uint64_t>(height);
        if (row_bytes64 == 0 || row_bytes64 > UINT32_MAX || rgba8.size() < required_bytes) return false;

        PendingTexUpload item;
        item.out_id_ptr = out_id_ptr;
        item.clear_dirty_ptr = clear_dirty_ptr;
        if (existing_id != 0 && uploaded_textures_.contains(existing_id)) {
            item.assigned_id = existing_id;
            item.reuse_existing = true;
        } else {
            item.assigned_id = next_tex_id_++;
            item.reuse_existing = false;
        }
        item.width = width;
        item.height = height;
        const uint32_t row_bytes = static_cast<uint32_t>(row_bytes64);
        item.format = is_srgb ? DXGI_FORMAT_R8G8B8A8_UNORM_SRGB : DXGI_FORMAT_R8G8B8A8_UNORM;
        item.mip_count = mip_source ? mip_source->mip_count : 1;
        if (!item.mip_count || item.mip_count > std::bit_width(width | height) ||
            item.mip_count > item.footprints.size()) return false;

        D3D12_RESOURCE_DESC td{};
        td.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D;
        td.Width = width;
        td.Height = height;
        td.DepthOrArraySize = 1;
        td.MipLevels = item.mip_count;
        td.Format = item.format;
        td.SampleDesc.Count = 1;
        uint64_t up_bytes = 0;
        if (item.mip_count == 1) {
            // Streaming video and projector textures keep the single-copy path.
            const auto pitch = align_256(row_bytes);
            item.footprints[0].Footprint = {item.format, width, height, 1, pitch};
            up_bytes = static_cast<uint64_t>(pitch) * height;
        } else {
            dev_.device()->GetCopyableFootprints(&td, 0, item.mip_count, 0, item.footprints.data(),
                                                nullptr, nullptr, &up_bytes);
            if (!up_bytes || up_bytes == UINT64_MAX) return false;
            uint64_t tight_bytes = 0;
            for (uint16_t mip = 1; mip < item.mip_count; ++mip) {
                const auto& level = item.footprints[mip].Footprint;
                tight_bytes += 4ull * level.Width * level.Height;
            }
            if (!mip_source || mip_source->mip_rgba8.size() != tight_bytes) return false;
        }
        const auto ub_d = make_buf_desc(up_bytes);
        if (FAILED(dev_.device()->CreateCommittedResource(&default_hp, D3D12_HEAP_FLAG_NONE, &td,
                                                          D3D12_RESOURCE_STATE_COPY_DEST, nullptr, IID_PPV_ARGS(&item.tex_default))) ||
            FAILED(dev_.device()->CreateCommittedResource(&upload_hp, D3D12_HEAP_FLAG_NONE, &ub_d,
                                                          D3D12_RESOURCE_STATE_GENERIC_READ, nullptr, IID_PPV_ARGS(&item.tex_upload)))) {
            return false;
        }
        uint8_t* dst = nullptr;
        D3D12_RANGE none{0, 0};
        if (FAILED(item.tex_upload->Map(0, &none, reinterpret_cast<void**>(&dst))) || !dst) {
            return false;
        }
        const auto* src = rgba8.data();
        for (uint16_t mip = 0; mip < item.mip_count; ++mip) {
            if (mip == 1) src = mip_source->mip_rgba8.data();
            const auto& layout = item.footprints[mip];
            const auto& level = layout.Footprint;
            const size_t bytes = 4ull * level.Width;
            auto* target = dst + layout.Offset;
            if (level.RowPitch == bytes) {
                std::memcpy(target, src, bytes * level.Height);
            } else {
                for (uint32_t y = 0; y < level.Height; ++y)
                    std::memcpy(target + y * level.RowPitch, src + y * bytes, bytes);
            }
            src += bytes * level.Height;
        }
        item.tex_upload->Unmap(0, nullptr);
        tex_batch.push_back(std::move(item));
        return true;
    };

    auto stage_tex = [&](DecodedSceneTexture& dt) {
        if (dt.gpu_tex_id != 0) return;
        if (!stage_rgba8_tex(dt.width, dt.height, dt.rgba8, dt.is_srgb, &dt.gpu_tex_id, nullptr, 0u, &dt) &&
            dt.mip_count > 1) {
            // A tight VRAM budget must not make a previously usable material disappear.
            (void)stage_rgba8_tex(dt.width, dt.height, dt.rgba8, dt.is_srgb, &dt.gpu_tex_id, nullptr, 0u);
        }
    };

    for (const auto& [_, asset] : models.assets()) {
        if (!asset || !asset->loaded) continue;
        for (auto& grp : asset->groups) {
            if (grp.gpu_mesh_id == 0 && !stage_mesh(grp.vertices, grp.indices, &grp.gpu_mesh_id)) continue;
            for (auto& lod : grp.lod_levels) {
                if (lod.gpu_mesh_id == 0) stage_mesh(grp.vertices, lod.indices, &lod.gpu_mesh_id, &grp.gpu_mesh_id);
            }
        }
        for (auto& part : asset->airburst_cap.parts) {
            if (part.gpu_mesh_id != 0 || part.vertices.empty()) continue;
            stage_mesh(part.vertices, part.indices, &part.gpu_mesh_id);
        }
    }

    std::unordered_set<const SceneAssetGeometry*> visited_geoms;
    if (assets) for (auto& [_, asset] : assets->entries()) {
        if (!asset.loaded || !asset.geometry) continue;
        if (!visited_geoms.insert(asset.geometry.get()).second) continue;
        for (auto& tex : asset.geometry->textures) {
            stage_tex(tex);
        }
        for (auto& sm : asset.geometry->submeshes) {
            if (sm.vertices.empty()) continue;
            if (sm.gpu_mesh_id == 0 && !stage_mesh(sm.vertices, sm.indices, &sm.gpu_mesh_id)) continue;
            for (auto& lod : sm.lod_levels) {
                if (lod.gpu_mesh_id == 0) stage_mesh(sm.vertices, lod.indices, &lod.gpu_mesh_id, &sm.gpu_mesh_id);
            }
        }
    }

    if (visual_scene) {
        auto stage_video_tex = [&](VideoTexturePayload& vt) {
            if ((!vt.dirty && vt.gpu_tex_id != 0) || vt.rgba8.empty() || vt.width == 0 || vt.height == 0) return;
            const uint32_t reuse_id =
                (vt.gpu_tex_id != 0 && uploaded_textures_.contains(vt.gpu_tex_id)) ? vt.gpu_tex_id : 0u;
            (void)stage_rgba8_tex(vt.width, vt.height, vt.rgba8, true, &vt.gpu_tex_id, &vt.dirty, reuse_id);
        };
        for (auto& proj : visual_scene->projectors) {
            stage_video_tex(proj.texture);
        }
        for (auto& wall : visual_scene->walls) {
            stage_video_tex(wall.texture);
            if (wall.gpu_mesh_id == 0 && !wall.vertices.empty()) {
                stage_mesh(wall.vertices, wall.indices, &wall.gpu_mesh_id);
            }
        }
    }

    if (batch.empty() && tex_batch.empty()) return;

    /* Submit ALL mesh + WIC texture copies and barriers in ONE SINGLE command list execution (1 fence wait!) */
    const bool ok = dev_.execute_immediate([&](ID3D12GraphicsCommandList* cmd) {
        std::vector<D3D12_RESOURCE_BARRIER> barriers;
        barriers.reserve(batch.size() * 2 + tex_batch.size());
        for (const auto& item : batch) {
            D3D12_RESOURCE_BARRIER b{};
            b.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
            if (item.vb_default) {
                cmd->CopyBufferRegion(item.vb_default.Get(), 0, item.vb_upload.Get(), 0, item.vb_bytes);
                b.Transition = {item.vb_default.Get(), D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                                D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_VERTEX_AND_CONSTANT_BUFFER};
                barriers.push_back(b);
            }
            if (item.ib_default) {
                cmd->CopyBufferRegion(item.ib_default.Get(), 0, item.ib_upload.Get(), 0, item.ib_bytes);
                b.Transition = {item.ib_default.Get(), D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                                D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_INDEX_BUFFER};
                barriers.push_back(b);
            }
        }
        for (const auto& t : tex_batch) {
            D3D12_TEXTURE_COPY_LOCATION src{};
            src.pResource = t.tex_upload.Get();
            src.Type = D3D12_TEXTURE_COPY_TYPE_PLACED_FOOTPRINT;
            D3D12_TEXTURE_COPY_LOCATION dst{};
            dst.pResource = t.tex_default.Get();
            dst.Type = D3D12_TEXTURE_COPY_TYPE_SUBRESOURCE_INDEX;
            for (uint16_t mip = 0; mip < t.mip_count; ++mip) {
                src.PlacedFootprint = t.footprints[mip];
                dst.SubresourceIndex = mip;
                cmd->CopyTextureRegion(&dst, 0, 0, 0, &src, nullptr);
            }
            D3D12_RESOURCE_BARRIER b{};
            b.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
            b.Transition = {t.tex_default.Get(), D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES,
                            D3D12_RESOURCE_STATE_COPY_DEST, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE};
            barriers.push_back(b);
        }
        if (!barriers.empty()) {
            cmd->ResourceBarrier(static_cast<UINT>(barriers.size()), barriers.data());
        }
    });
    if (!ok) return;

    for (auto& item : batch) {
        GpuMesh mesh;
        if (item.shared_vertex_id) {
            const auto original = uploaded_meshes_.find(*item.shared_vertex_id);
            if (original == uploaded_meshes_.end()) continue;
            mesh.vertex_buffer = original->second.vertex_buffer;
        } else {
            mesh.vertex_buffer = item.vb_default;
        }
        mesh.index_buffer = item.ib_default;
        mesh.vertex_count = item.vertex_count;
        mesh.index_count = item.index_count;
        mesh.stride = sizeof(PbrVertex);
        mesh.vbv.BufferLocation = mesh.vertex_buffer->GetGPUVirtualAddress();
        mesh.vbv.SizeInBytes = static_cast<UINT>(item.vb_bytes);
        mesh.vbv.StrideInBytes = sizeof(PbrVertex);
        if (item.ib_default) {
            mesh.ibv.BufferLocation = item.ib_default->GetGPUVirtualAddress();
            mesh.ibv.SizeInBytes = static_cast<UINT>(item.ib_bytes);
            mesh.ibv.Format = DXGI_FORMAT_R32_UINT;
        }
        uploaded_meshes_[item.assigned_id] = std::move(mesh);
        if (item.out_id_ptr) *item.out_id_ptr = item.assigned_id;
    }

    collect_scene_asset_drags();
    for (auto& t : tex_batch) {
        if (t.reuse_existing) {
            auto existing = uploaded_textures_.find(t.assigned_id);
            if (existing != uploaded_textures_.end() && existing->second.srv.cpu.ptr != 0) {
                existing->second.resource = t.tex_default;
                existing->second.width = t.width;
                existing->second.height = t.height;
                D3D12_SHADER_RESOURCE_VIEW_DESC srvd{};
                srvd.Format = t.format;
                srvd.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
                srvd.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
                srvd.Texture2D.MipLevels = t.mip_count;
                dev_.device()->CreateShaderResourceView(existing->second.resource.Get(), &srvd, existing->second.srv.cpu);
                if (t.out_id_ptr) *t.out_id_ptr = t.assigned_id;
                if (t.clear_dirty_ptr) *t.clear_dirty_ptr = false;
                continue;
            }
        }
        GpuTexture2D gt;
        gt.resource = t.tex_default;
        gt.width = t.width;
        gt.height = t.height;
        if (transient_assets && !free_asset_drag_srvs_.empty()) {
            gt.srv = free_asset_drag_srvs_.back();
            free_asset_drag_srvs_.pop_back();
        } else {
            gt.srv = dev_.srv_heap().allocate();
        }
        if (gt.srv.cpu.ptr == 0) {
            continue;
        }
        D3D12_SHADER_RESOURCE_VIEW_DESC srvd{};
        srvd.Format = t.format;
        srvd.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
        srvd.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
        srvd.Texture2D.MipLevels = t.mip_count;
        dev_.device()->CreateShaderResourceView(gt.resource.Get(), &srvd, gt.srv.cpu);
        uploaded_textures_[t.assigned_id] = std::move(gt);
        if (t.out_id_ptr) *t.out_id_ptr = t.assigned_id;
        if (t.clear_dirty_ptr) *t.clear_dirty_ptr = false;
    }
    for (auto& bank : fixture_lod_levels_) bank.clear();
    meshes_synced_dirty_ = true;
}

void Dx12Renderer::retire_scene_asset_drag(const SceneAssetManager& assets) {
    const auto* preview = assets.find("drag-preview");
    if (!preview || !preview->geometry) return;
    RetiredAssetDrag retired;
    for (uint32_t slot = 0; slot < kFrameCount; ++slot) {
        retired.fence = std::max(retired.fence, dev_.frame_context(slot).fence_value);
    }
    auto retire_mesh = [&](uint32_t id) {
        if (auto node = uploaded_meshes_.extract(id); !node.empty()) {
            retired.meshes.push_back(std::move(node.mapped()));
        }
    };
    for (const auto& mesh : preview->geometry->submeshes) {
        retire_mesh(mesh.gpu_mesh_id);
        for (const auto& lod : mesh.lod_levels) retire_mesh(lod.gpu_mesh_id);
    }
    for (const auto& tex : preview->geometry->textures) {
        if (auto node = uploaded_textures_.extract(tex.gpu_tex_id); !node.empty()) {
            retired.textures.push_back(std::move(node.mapped()));
        }
    }
    if (!retired.meshes.empty() || !retired.textures.empty()) {
        retired_asset_drags_.push_back(std::move(retired));
        collect_scene_asset_drags();
    }
}

void Dx12Renderer::collect_scene_asset_drags() {
    if (retired_asset_drags_.empty()) return;
    auto* fence = dev_.frame_fence();
    if (!fence) return;
    const auto completed = fence->GetCompletedValue();
    std::erase_if(retired_asset_drags_, [&](const auto& retired) {
        if (retired.fence > completed) return false;
        for (const auto& tex : retired.textures) free_asset_drag_srvs_.push_back(tex.srv);
        return true;
    });
}

std::optional<RenderFrameSlotTicket> Dx12Renderer::borrow_next_frame_slot() const {
    if (!initialized_) return std::nullopt;
    auto ticket = dev_.borrow_frame_slot(arena_frame_idx_ % kFrameCount);
    if (!ticket) return std::nullopt;
    return RenderFrameSlotTicket{std::move(*ticket), swapchain_.presentation_generation()};
}

bool Dx12Renderer::accept_frame_slot(const RenderFrameSlotTicket& ticket, FrameSlotWaitResult result) {
    if (!initialized_ || ticket.swapchain_generation != swapchain_.presentation_generation()) return false;
    return dev_.accept_frame_slot(ticket.fence, result, arena_frame_idx_ % kFrameCount);
}

bool GpuPassCapture::initialize(const Dx12Device& device) {
    if (ready()) return true;
    uint64_t frequency = 0;
    if (!device.queue() || FAILED(device.queue()->GetTimestampFrequency(&frequency)) || frequency == 0)
        return false;
    const D3D12_QUERY_HEAP_DESC queries{D3D12_QUERY_HEAP_TYPE_TIMESTAMP, kFrameCount * kTotalPoints, 0};
    D3D12_HEAP_PROPERTIES heap{};
    heap.Type = D3D12_HEAP_TYPE_READBACK;
    heap.CreationNodeMask = heap.VisibleNodeMask = 1;
    D3D12_RESOURCE_DESC buffer{};
    buffer.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
    buffer.Width = kFrameCount * kSlotBytes;
    buffer.Height = 1;
    buffer.DepthOrArraySize = 1;
    buffer.MipLevels = 1;
    buffer.SampleDesc.Count = 1;
    buffer.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
    ComPtr<ID3D12QueryHeap> query_heap;
    ComPtr<ID3D12Resource> readback;
    if (FAILED(device.device()->CreateQueryHeap(&queries, IID_PPV_ARGS(&query_heap))) ||
        FAILED(device.device()->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_NONE, &buffer,
            D3D12_RESOURCE_STATE_COPY_DEST, nullptr, IID_PPV_ARGS(&readback)))) return false;
    heap_ = std::move(query_heap);
    readback_ = std::move(readback);
    frequency_ = frequency;
    return true;
}

void GpuPassCapture::clear() {
    pending_render_ids_.fill(0);
    pending_water_fx_counts_.fill({});
    samples_.clear();
    samples_.reserve(8192);
    water_fx_samples_.clear();
    water_fx_samples_.reserve(8192);
    water_fx_counts_.clear();
    water_fx_counts_.reserve(8192);
    bounds_.clear();
    bounds_.reserve(8192);
    calibration_.clear();
    calibration_.reserve(2);
}

void GpuPassCapture::calibrate(const Dx12Device& device) {
    UINT64 gpu_ticks = 0, cpu_qpc = 0;
    const auto queue = device.queue();
    if (calibration_.size() < 2 && queue &&
        SUCCEEDED(queue->GetClockCalibration(&gpu_ticks, &cpu_qpc))) {
        calibration_.push_back({gpu_ticks, cpu_qpc});
    }
}

void GpuPassCapture::mark(ID3D12GraphicsCommandList* command, uint32_t slot, GpuPassPoint point) const {
    command->EndQuery(heap_.Get(), D3D12_QUERY_TYPE_TIMESTAMP, slot * kTotalPoints + static_cast<uint32_t>(point));
}

void GpuPassCapture::mark_water_fx(ID3D12GraphicsCommandList* command, uint32_t slot, WaterFxPoint point) const {
    command->EndQuery(heap_.Get(), D3D12_QUERY_TYPE_TIMESTAMP,
                      slot * kTotalPoints + kPoints + static_cast<uint32_t>(point));
}

void GpuPassCapture::resolve(ID3D12GraphicsCommandList* command, uint32_t slot) const {
    command->ResolveQueryData(heap_.Get(), D3D12_QUERY_TYPE_TIMESTAMP, slot * kTotalPoints, kTotalPoints,
                              readback_.Get(), slot * kSlotBytes);
}

void GpuPassCapture::submitted(uint32_t slot, uint32_t render_id, const WaterFxCounts& counts) {
    pending_render_ids_[slot] = render_id;
    pending_water_fx_counts_[slot] = counts;
}

void GpuPassCapture::collect(const Dx12Device& device, uint32_t slot) {
    const auto render_id = pending_render_ids_[slot];
    if (!render_id || !device.frame_complete(slot)) return;
    pending_render_ids_[slot] = 0;
    const WaterFxCounts counts = pending_water_fx_counts_[slot];
    if (samples_.size() >= kPresentSampleCapacity) return;
    void* mapped = nullptr;
    const D3D12_RANGE range{slot * kSlotBytes, (slot + 1) * kSlotBytes};
    if (FAILED(readback_->Map(0, &range, &mapped))) return;
    std::array<uint64_t, kTotalPoints> ticks{};
    std::memcpy(ticks.data(), static_cast<const char*>(mapped) + range.Begin, kSlotBytes);
    const D3D12_RANGE no_writes{0, 0};
    readback_->Unmap(0, &no_writes);
    const auto main_end = ticks.begin() + kPoints;
    if (!std::is_sorted(ticks.begin(), main_end) || ticks.front() == 0) return;
    Durations elapsed{};
    for (size_t pass = 0; pass < elapsed.size(); ++pass) {
        elapsed[pass] = 1000.0 * static_cast<double>(ticks[pass + 1] - ticks[pass]) / frequency_;
    }
    samples_.emplace_back(render_id, elapsed);
    bounds_.push_back({render_id, ticks.front(), ticks[kPoints - 1]});
    if (std::is_sorted(main_end, ticks.end()) && ticks[kPoints] != 0) {
        WaterFxDurations wfx_elapsed{};
        for (size_t sub = 0; sub < wfx_elapsed.size(); ++sub) {
            wfx_elapsed[sub] = 1000.0 * static_cast<double>(ticks[kPoints + sub + 1] - ticks[kPoints + sub]) / frequency_;
        }
        water_fx_samples_.emplace_back(render_id, wfx_elapsed);
        water_fx_counts_.emplace_back(render_id, counts);
    }
}

nlohmann::json Dx12Renderer::cloud_timing() const {
    const auto timing = cloud_sky_.timing();
    nlohmann::json result{{"viewFrames", cloud_view_.rendered_frames()}, {"cubeFaces", timing.rendered_faces},
        {"generation", cloud_sky_.generation()}, {"mix", cloud_sky_.mix()}, {"pendingFaces", timing.pending_faces}};
    if (cloud_view_.ready()) {
        result["viewTexture"] = cloud_view_.resolved_extent();
        result["rayTexture"] = cloud_view_.ray_extent();
    }
    if (cloud_sky_.ready()) {
        result["cubeFaceExtent"] = TakramCloudCube::kFaceSize;
        result["publishedSeconds"] = timing.published_scene_seconds;
        result["publicationMs"] = timing.publication_ms;
        result["cycleMs"] = timing.cycle_ms;
    }
    if (timing.pending_faces != 0) result["pendingSeconds"] = timing.pending_scene_seconds;
    return result;
}

nlohmann::json Dx12Renderer::render_pass_extents() const {
    // Only collect dimensions on inspection. These are the allocated DX12 target sizes in device pixels.
    auto extent = [](const RenderTarget2D& rt) -> nlohmann::json {
        return rt.resource ? nlohmann::json::array({rt.width, rt.height}) : nlohmann::json(nullptr);
    };
    nlohmann::json bloom_mips = nlohmann::json::array(), projectors = nlohmann::json::array();
    for (const auto& rt : bloom_horizontal_) bloom_mips.push_back(extent(rt));
    for (const auto& rt : projector_depths_) if (rt.resource) projectors.push_back(extent(rt));
    return {{"frame", frame_counter_}, {"sceneColor", extent(scene_hdr_)}, {"depth", extent(scene_depth_)},
        {"waterSurfaceAndParticles", extent(scene_hdr_)}, {"motion", extent(motion_vectors_)},
        {"responsiveMask", extent(reactive_mask_)}, {"waterReflection", extent(water_targets_.reflection)},
        {"waterRefraction", {water_targets_.refraction.width(), water_targets_.refraction.height()}},
        {"lampVolume", extent(volumetric_rt_)}, {"sunRays", extent(painter_sunrays_)},
        {"bloomMips", std::move(bloom_mips)}, {"sunShadow", extent(shadow_depth_)},
        {"fixtureShadow", extent(fixture_shadow_depth_)}, {"projectorShadows", std::move(projectors)},
        {"stageCamera", extent(imag_color_)}, {"superResolution", extent(upscale_a_)},
        {"backbuffer", {swapchain_.width(), swapchain_.height()}},
        {"submitted", {{"motion", passes_.motion}, {"waterReflection", passes_.reflection},
            {"waterRefraction", passes_.refraction}, {"lampVolume", passes_.lights}, {"cloudViewSampled", passes_.cloud},
            {"bloom", passes_.bloom}, {"sunRays", passes_.sunrays}, {"smaa", passes_.smaa}}},
        {"xessFrames", xess_submissions_}, {"spatialFsrFrames", fsr_submissions_}, {"xessFailures", xess_failures_}};
}

void Dx12Renderer::build_overlay_geometry(
    const FrameRenderInput& in,
    uint32_t out_w,
    uint32_t out_h,
    std::vector<OverlayLineVertex>& out_3d,
    std::vector<OverlayLineVertex>& out_2d,
    bool replace_axis_orb) const {
    out_3d.clear();
    out_2d.clear();
    if (in.live_mode || in.is_offline_export || !in.overlays.show_overlays) return;

    if (in.cad && in.rig && in.overlays.show_grid) in.cad->append_3d_lines(*in.rig, out_3d);
    if (in.overlays.show_guides) {
        if (in.topview_lines && !in.topview_lines->empty()) {
            out_3d.insert(out_3d.end(), in.topview_lines->begin(), in.topview_lines->end());
        }
        if (in.curve_guide_lines && !in.curve_guide_lines->empty()) {
            out_3d.insert(out_3d.end(), in.curve_guide_lines->begin(), in.curve_guide_lines->end());
        }
    }
    if (in.drag_ghost_lines && !in.drag_ghost_lines->empty()) {
        out_3d.insert(out_3d.end(), in.drag_ghost_lines->begin(), in.drag_ghost_lines->end());
    }

    /* Persistent 3D Visual Proxies (1px wireframe fallback ONLY when Volumetric Solid 3D HUD is inactive!) */
    const bool volumetric_hud_owns_selection = !in.live_mode && !in.is_offline_export && in.rig && in.overlays.show_overlays;
    if (!volumetric_hud_owns_selection) {
        auto push_seg = [&](const glm::vec3& a, const glm::vec3& b, const glm::vec4& c) {
            out_3d.push_back({{a.x, a.y, a.z}, {c.r, c.g, c.b, c.a}});
            out_3d.push_back({{b.x, b.y, b.z}, {c.r, c.g, c.b, c.a}});
        };
        auto push_ring_xz = [&](const glm::vec3& c, float r, int segs, const glm::vec4& col) {
            for (int i = 0; i < segs; ++i) {
                const float a0 = 2.0f * kPi * static_cast<float>(i) / static_cast<float>(segs);
                const float a1 = 2.0f * kPi * static_cast<float>(i + 1) / static_cast<float>(segs);
                push_seg(c + glm::vec3(std::cos(a0) * r, 0.0f, std::sin(a0) * r),
                         c + glm::vec3(std::cos(a1) * r, 0.0f, std::sin(a1) * r), col);
            }
        };
        auto rot_basis = [](const glm::vec3& rot_deg) {
            glm::mat4 m(1.0f);
            m = glm::rotate(m, glm::radians(rot_deg.y), glm::vec3(0.0f, 1.0f, 0.0f));
            m = glm::rotate(m, glm::radians(rot_deg.x), glm::vec3(1.0f, 0.0f, 0.0f));
            m = glm::rotate(m, glm::radians(rot_deg.z), glm::vec3(0.0f, 0.0f, 1.0f));
            return m;
        };
        const auto focused = [&](const char* role, const std::string& id) {
            if (in.live_mode || in.is_offline_export || !in.overlays.show_overlays) return false;
            const auto matches = [&](const auto& ref) { return ref.role == role && ref.id == id; };
            return matches(in.selected_visual_object) || matches(in.hovered_visual_object);
        };
        if (in.visual_scene) {
            if (in.categories.projectors) {
                for (const auto& pr : in.visual_scene->projectors) {
                    const bool is_sel = (in.selected_visual_object.role == "video-projector" && in.selected_visual_object.id == pr.id);
                    const glm::vec4 body_c = is_sel ? glm::vec4(0.0f, 0.90f, 1.0f, 0.98f) : glm::vec4(0.28f, 0.84f, 1.0f, 0.88f);
                    const glm::vec3 guide_rgb = pr.params.waterscreen_mask ? glm::vec3(.30f, .73f, .96f)
                                                                         : glm::vec3(.98f, .74f, .40f);
                    const glm::vec4 frus_c(guide_rgb, is_sel ? .86f : .48f);
                    const glm::mat4 rm = rot_basis(pr.rotation_deg);
                    const glm::vec3 right = glm::vec3(rm[0]);
                    const glm::vec3 up = glm::vec3(rm[1]);
                    const glm::vec3 fwd = -glm::vec3(rm[2]);
                    auto push_obox = [&](const glm::vec3& c, const glm::vec3& h, const glm::vec4& col) {
                        glm::vec3 pts[8];
                        int idx = 0;
                        for (int sx : {-1, 1}) for (int sy : {-1, 1}) for (int sz : {-1, 1}) {
                            pts[idx++] = c + right * (sx * h.x) + up * (sy * h.y) + fwd * (sz * h.z);
                        }
                        const int e[12][2] = {{0,1},{2,3},{4,5},{6,7},{0,2},{1,3},{4,6},{5,7},{0,4},{1,5},{2,6},{3,7}};
                        for (auto& ed : e) push_seg(pts[ed[0]], pts[ed[1]], col);
                    };
                    push_obox(pr.position, {0.38f, 0.24f, 0.48f}, body_c);
                    push_seg(pr.position + fwd * 0.48f, pr.position + fwd * 0.85f, glm::vec4(1.0f, 0.85f, 0.35f, 0.95f));
                    if (in.overlays.show_frustums && pr.show_frustum && focused("video-projector", pr.id)) {
                        const float td = pr.throw_distance;
                        const float hy = std::tan(0.5f * glm::radians(pr.fov_deg)) * td;
                        const float hx = hy * pr.aspect;
                        const glm::vec3 shift_off = right * (pr.params.lens_shift_h * hx * 2.0f) + up * (pr.params.lens_shift_v * hy * 2.0f);
                        const glm::vec3 fc_c = pr.position + fwd * td + shift_off;
                        const glm::vec3 fc[4] = {
                            fc_c - right * hx + up * hy, fc_c + right * hx + up * hy,
                            fc_c + right * hx - up * hy, fc_c - right * hx - up * hy,
                        };
                        const glm::vec3 nc_c = pr.position + fwd * 0.65f;
                        const float nhy = std::tan(0.5f * glm::radians(pr.fov_deg)) * 0.65f;
                        const float nhx = nhy * pr.aspect;
                        const glm::vec3 nc[4] = {
                            nc_c - right * nhx + up * nhy, nc_c + right * nhx + up * nhy,
                            nc_c + right * nhx - up * nhy, nc_c - right * nhx - up * nhy,
                        };
                        for (int k = 0; k < 4; ++k) {
                            push_seg(nc[k], fc[k], frus_c);
                            if (!pr.params.waterscreen_mask) push_seg(fc[k], fc[(k + 1) & 3], frus_c);
                        }
                        if (pr.params.waterscreen_mask) {
                            // Arc water-screen dome footprint at throw distance
                            const glm::vec3 base_c = fc_c - up * hy;
                            constexpr int kArc = 24;
                            for (int i = 0; i < kArc; ++i) {
                                const float a0 = kPi * static_cast<float>(i) / static_cast<float>(kArc);
                                const float a1 = kPi * static_cast<float>(i + 1) / static_cast<float>(kArc);
                                const glm::vec3 p0 = base_c + right * (std::cos(a0) * hx) + up * (std::sin(a0) * hy * 2.0f);
                                const glm::vec3 p1 = base_c + right * (std::cos(a1) * hx) + up * (std::sin(a1) * hy * 2.0f);
                                push_seg(p0, p1, frus_c);
                            }
                            push_seg(base_c - right * hx, base_c + right * hx, frus_c);
                        }
                    }
                }
                for (const auto& w : in.visual_scene->walls) {
                    const bool is_sel = (in.selected_visual_object.role == "video-wall" && in.selected_visual_object.id == w.id);
                    const glm::vec4 wc = is_sel ? glm::vec4(0.0f, 0.90f, 1.0f, 0.96f) : glm::vec4(0.45f, 0.78f, 0.98f, 0.72f);
                    const float hw = w.width_m * 0.5f;
                    const float hh = w.height_m * 0.5f;
                    auto xf = [&](float lx, float ly, float lz) { return glm::vec3(w.world_matrix * glm::vec4(lx, ly, lz, 1.0f)); };
                    const glm::vec3 c0 = xf(-hw, -hh, 0.0f), c1 = xf(hw, -hh, 0.0f), c2 = xf(hw, hh, 0.0f), c3 = xf(-hw, hh, 0.0f);
                    push_seg(c0, c1, wc); push_seg(c1, c2, wc); push_seg(c2, c3, wc); push_seg(c3, c0, wc);
                    // Slim truss support frame behind LED wall
                    const glm::vec4 tr_c(0.55f, 0.65f, 0.78f, 0.45f);
                    const glm::vec3 b0 = xf(-hw, -hh, -0.35f), b1 = xf(hw, -hh, -0.35f), b2 = xf(hw, hh, -0.35f), b3 = xf(-hw, hh, -0.35f);
                    push_seg(b0, b1, tr_c); push_seg(b1, b2, tr_c); push_seg(b2, b3, tr_c); push_seg(b3, b0, tr_c);
                    push_seg(c0, b0, tr_c); push_seg(c1, b1, tr_c); push_seg(c2, b2, tr_c); push_seg(c3, b3, tr_c);
                }
            }
            if (in.categories.lasers) {
                for (const auto& l : in.visual_scene->laser_locators) {
                    const bool is_sel = (in.selected_visual_object.role == "laser-point" && in.selected_visual_object.id == l.id);
                    const glm::vec4 lc = is_sel ? glm::vec4(0.0f, 0.92f, 1.0f, 0.98f) : glm::vec4(0.18f, 1.0f, 0.52f, 0.88f);
                    const glm::vec4 fan_c(.37f, .89f, .57f, is_sel ? .89f : .49f);
                    append_box_lines(out_3d, l.position - glm::vec3(0.24f, 0.18f, 0.28f), l.position + glm::vec3(0.24f, 0.22f, 0.28f), lc);
                    if (in.overlays.show_frustums && focused("laser-point", l.id)) {
                        const glm::mat4 rm = rot_basis(l.rotation_deg);
                        const glm::vec3 right = glm::vec3(rm[0]);
                        const glm::vec3 fwd = -glm::vec3(rm[2]);
                        const float r = l.range_m;
                        const float span = std::tan(glm::radians(l.scan_angle_deg * .5f)) * r;
                        const glm::vec3 end_c = l.position + fwd * r;
                        const glm::vec3 pL = end_c - right * span;
                        const glm::vec3 pR = end_c + right * span;
                        push_seg(l.position, pL, fan_c);
                        push_seg(l.position, pR, fan_c);
                        push_seg(pL, pR, fan_c);
                        push_seg(l.position, end_c, glm::vec4(.37f, .89f, .57f, .43f));
                    }
                }
            }
            if (in.categories.fireworks) {
                for (const auto& f : in.visual_scene->firework_locators) {
                    const bool is_sel = (in.selected_visual_object.role == "firework-point" && in.selected_visual_object.id == f.id);
                    const glm::vec4 fc = is_sel ? glm::vec4(0.0f, 0.92f, 1.0f, 0.98f) : glm::vec4(1.0f, 0.72f, 0.22f, 0.92f);
                    append_box_lines(out_3d, f.position - glm::vec3(0.45f, 0.05f, 0.35f), f.position + glm::vec3(0.45f, 0.55f, 0.35f), fc);
                    push_ring_xz(f.position + glm::vec3(0.0f, 0.04f, 0.0f), 0.72f, 16, fc);
                    if (in.overlays.show_frustums && focused("firework-point", f.id)) {
                        const glm::mat4 rm = rot_basis(f.rotation_deg);
                        const glm::vec3 up = glm::vec3(rm[1]);
                        const glm::vec3 fwd = -glm::vec3(rm[2]);
                        const float elevation = glm::radians(std::clamp(f.elevation_deg, 10.0f, 89.99f));
                        const glm::vec3 apex = f.position + up * f.apex_height_m
                            + fwd * (f.apex_height_m / std::tan(elevation));
                        const float spread = std::tan(glm::radians(std::min(f.spread_deg * .5f, 76.0f)));
                        const glm::vec4 arc_c(1.0f, .61f, .37f, is_sel ? .86f : .53f);
                        push_seg(f.position + up * .95f, apex, arc_c);
                        push_ring_xz(apex, std::max(.25f, f.apex_height_m * spread * .25f), 20, arc_c);
                    }
                }
            }
            if (in.categories.drones) {
                for (const auto& d : in.visual_scene->drone_locators) {
                    const bool is_sel = (in.selected_visual_object.role == "drone-point" && in.selected_visual_object.id == d.id);
                    const glm::vec4 dc = is_sel ? glm::vec4(0.0f, 0.92f, 1.0f, 0.98f) : glm::vec4(0.32f, 0.85f, 1.0f, 0.78f);
                    push_ring_xz(d.position + glm::vec3(0.0f, 0.06f, 0.0f), 1.25f, 20, dc);
                    push_seg(d.position + glm::vec3(-1.5f, 0.06f, 0.0f), d.position + glm::vec3(1.5f, 0.06f, 0.0f), dc);
                    push_seg(d.position + glm::vec3(0.0f, 0.06f, -1.5f), d.position + glm::vec3(0.0f, 0.06f, 1.5f), dc);
                    if (in.overlays.show_frustums) {
                        const glm::vec3 lo = d.position - glm::vec3(d.box_size.x * 0.5f, 0.0f, d.box_size.z * 0.5f);
                        const glm::vec3 hi = d.position + glm::vec3(d.box_size.x * 0.5f, d.box_size.y, d.box_size.z * 0.5f);
                        append_box_lines(out_3d, lo, hi, glm::vec4(dc.r, dc.g, dc.b, 0.42f));
                    }
                }
            }
        }
        if (in.categories.lights && in.virtual_fill_points && !in.virtual_fill_points->empty()) {
            for (const auto& fp : *in.virtual_fill_points) {
                const bool is_sel = (in.selected_visual_object.role == "fill-light" && in.selected_visual_object.id == fp.id);
                const glm::vec4 fc = is_sel ? glm::vec4(0.0f, 0.92f, 1.0f, 0.98f) : glm::vec4(1.0f, 0.88f, 0.42f, 0.90f);
                const float r = 0.42f;
                const glm::vec3 p = fp.position;
                const glm::vec3 top = p + glm::vec3(0, r, 0), bot = p - glm::vec3(0, r, 0);
                const glm::vec3 px = p + glm::vec3(r, 0, 0), nx = p - glm::vec3(r, 0, 0);
                const glm::vec3 pz = p + glm::vec3(0, 0, r), nz = p - glm::vec3(0, 0, r);
                push_seg(top, px, fc); push_seg(top, nx, fc); push_seg(top, pz, fc); push_seg(top, nz, fc);
                push_seg(bot, px, fc); push_seg(bot, nx, fc); push_seg(bot, pz, fc); push_seg(bot, nz, fc);
                push_seg(px, pz, fc); push_seg(pz, nx, fc); push_seg(nx, nz, fc); push_seg(nz, px, fc);
                if (in.overlays.show_frustums) {
                    push_ring_xz(p, std::clamp(fp.range_m * 0.25f, 1.0f, 12.0f), 20, glm::vec4(fc.r, fc.g, fc.b, 0.36f));
                }
            }
        }
    }

    /* Raw 1px selection boxes & 1px gizmo sticks are superseded by the Volumetric ImGui HUD renderer when active! */
    if (!volumetric_hud_owns_selection) {
        if (in.overlays.show_selection_outline && in.rig && in.selected_ids && !in.selected_ids->empty()) {
            const glm::vec4 sel_col(1.0f, 0.78f, 0.22f, 0.95f);
            const bool has_isolate = in.isolated_ids && !in.isolated_ids->empty();
            for (const auto& f : in.rig->fixtures) {
                if (!in.selected_ids->count(f.id)) continue;
                if (has_isolate && !in.isolated_ids->count(f.id)) continue;
                const glm::vec3 eff_a = f.effective_anchor();
                glm::vec3 lo = eff_a - glm::vec3(0.22f, 0.05f, 0.22f);
                glm::vec3 hi = eff_a + glm::vec3(0.22f, 0.36f, 0.22f);
                if (in.models && f.model_instance_index >= 0 &&
                    static_cast<size_t>(f.model_instance_index) < in.models->instances().size()) {
                    const auto& wb = in.models->instances()[static_cast<size_t>(f.model_instance_index)].world_bounds;
                    if (wb.valid()) {
                        lo = wb.min_pt - glm::vec3(0.04f);
                        hi = wb.max_pt + glm::vec3(0.04f);
                    }
                }
                append_box_lines(out_3d, lo, hi, sel_col);
            }
        }
        if (in.overlays.show_gizmos && in.gizmo && !in.gizmo->imguizmo_drew_axis() && in.camera && in.rig && in.scene_assets) {
            in.gizmo->append_3d_lines(*in.camera, *in.rig, *in.scene_assets, out_3d);
        }
    }

    /* Blender G/R/S Modal Transform infinite constraint axis line in 3D */
    if (in.modal_transform.active && in.modal_transform.axis >= 0 && in.modal_transform.axis <= 2) {
        const glm::vec4 axis_cols[3] = {
            {0.96f, 0.26f, 0.26f, 0.95f},
            {0.30f, 0.92f, 0.36f, 0.95f},
            {0.28f, 0.58f, 0.98f, 0.95f},
        };
        const glm::vec3 dir = glm::length(in.modal_transform.axis_dir) > 1e-4f
                                  ? glm::normalize(in.modal_transform.axis_dir)
                                  : glm::vec3(in.modal_transform.axis == 0 ? 1.0f : 0.0f,
                                              in.modal_transform.axis == 1 ? 1.0f : 0.0f,
                                              in.modal_transform.axis == 2 ? 1.0f : 0.0f);
        const glm::vec3 a = in.modal_transform.pivot - dir * 200.0f;
        const glm::vec3 b = in.modal_transform.pivot + dir * 200.0f;
        const glm::vec4 col = axis_cols[in.modal_transform.axis];
        out_3d.push_back({{a.x, a.y, a.z}, {col.r, col.g, col.b, col.a}});
        out_3d.push_back({{b.x, b.y, b.z}, {col.r, col.g, col.b, col.a}});
    }

    auto push_2d = [&](float x0, float y0, float x1, float y1, const glm::vec4& c) {
        out_2d.push_back({{x0, y0, 0.0f}, {c.r, c.g, c.b, c.a}});
        out_2d.push_back({{x1, y1, 0.0f}, {c.r, c.g, c.b, c.a}});
    };
    auto push_circle_2d = [&](float cx, float cy, float r, int segs, const glm::vec4& c) {
        for (int i = 0; i < segs; ++i) {
            const float a0 = 2.0f * kPi * static_cast<float>(i) / static_cast<float>(segs);
            const float a1 = 2.0f * kPi * static_cast<float>(i + 1) / static_cast<float>(segs);
            push_2d(cx + std::cos(a0) * r, cy + std::sin(a0) * r,
                    cx + std::cos(a1) * r, cy + std::sin(a1) * r, c);
        }
    };
    const float dpr = std::max(1.0f, in.dpi_scale);

    /* Export Safe-Frame / Aspect Gate Overlay (16:9 passepartout frame) */
    if (in.safe_frame.enabled && out_w >= 64 && out_h >= 64) {
        const float fw = static_cast<float>(out_w);
        const float fh = static_cast<float>(out_h);
        const float view_aspect = fw / std::max(1.0f, fh);
        const float target_aspect = std::clamp(in.safe_frame.target_aspect, 0.25f, 4.0f);
        float gw = fw;
        float gh = fh;
        if (view_aspect > target_aspect + 0.01f) {
            gh = fh * 0.94f;
            gw = gh * target_aspect;
            if (gw > fw * 0.96f) {
                gw = fw * 0.96f;
                gh = gw / target_aspect;
            }
        } else if (view_aspect + 0.01f < target_aspect) {
            gw = fw * 0.94f;
            gh = gw / target_aspect;
            if (gh > fh * 0.96f) {
                gh = fh * 0.96f;
                gw = gh * target_aspect;
            }
        } else {
            gw = fw * 0.92f;
            gh = fh * 0.92f;
        }
        const float gl = (fw - gw) * 0.5f;
        const float gt = (fh - gh) * 0.5f;
        const float gr = gl + gw;
        const float gb = gt + gh;

        /* Subtle passepartout hatch in outer margin outside export gate */
        const float hatch_alpha = std::clamp(in.safe_frame.passepartout_alpha * 0.42f, 0.08f, 0.45f);
        const glm::vec4 margin_col(0.05f, 0.07f, 0.11f, hatch_alpha);
        const float step = std::max(10.0f, 14.0f * dpr);
        for (float x = step * 0.5f; x < gl; x += step) {
            push_2d(x, 0.0f, x, fh, margin_col);
        }
        for (float x = gr + step * 0.5f; x < fw; x += step) {
            push_2d(x, 0.0f, x, fh, margin_col);
        }
        for (float y = step * 0.5f; y < gt; y += step) {
            push_2d(gl, y, gr, y, margin_col);
        }
        for (float y = gb + step * 0.5f; y < fh; y += step) {
            push_2d(gl, y, gr, y, margin_col);
        }

        /* Crisp amber outer export frame (2-pixel double stroke) */
        const glm::vec4 gate_col(1.0f, 0.72f, 0.22f, 0.95f);
        for (float off = 0.0f; off <= 1.0f * dpr; off += std::max(1.0f, dpr)) {
            push_2d(gl - off, gt - off, gr + off, gt - off, gate_col);
            push_2d(gr + off, gt - off, gr + off, gb + off, gate_col);
            push_2d(gr + off, gb + off, gl - off, gb + off, gate_col);
            push_2d(gl - off, gb + off, gl - off, gt - off, gate_col);
        }

        /* 90% Action-safe inner corner brackets + subtle center reticle */
        const float il = gl + gw * 0.05f;
        const float it = gt + gh * 0.05f;
        const float ir = gr - gw * 0.05f;
        const float ib = gb - gh * 0.05f;
        const float tick = std::min(gw, gh) * 0.045f;
        const glm::vec4 inner_col(1.0f, 0.86f, 0.45f, 0.58f);
        push_2d(il, it, il + tick, it, inner_col);
        push_2d(il, it, il, it + tick, inner_col);
        push_2d(ir - tick, it, ir, it, inner_col);
        push_2d(ir, it, ir, it + tick, inner_col);
        push_2d(il, ib, il + tick, ib, inner_col);
        push_2d(il, ib - tick, il, ib, inner_col);
        push_2d(ir - tick, ib, ir, ib, inner_col);
        push_2d(ir, ib - tick, ir, ib, inner_col);
        const float mcx = fw * 0.5f;
        const float mcy = fh * 0.5f;
        const float cr = 7.0f * dpr;
        push_2d(mcx - cr, mcy, mcx + cr, mcy, inner_col);
        push_2d(mcx, mcy - cr, mcx, mcy + cr, inner_col);
    }

    /* SelectionHandle, Marquee, Circle & Lasso are rendered with smooth translucent AA in ViewportHud when active */
    if (!volumetric_hud_owns_selection) {
        if (in.overlays.show_gizmos && in.selection_handle_visible) {
            const float cx = in.selection_handle_xy.x * dpr;
            const float cy = in.selection_handle_xy.y * dpr;
            const float r = 13.0f * dpr;
            const glm::vec4 hc = in.selection_handle_over_curve
                                     ? glm::vec4(0.25f, 0.96f, 0.58f, 0.98f)
                                     : glm::vec4(1.0f, 0.68f, 0.16f, 0.96f);
            push_circle_2d(cx, cy, r, 16, hc);
            const float cr = 6.5f * dpr;
            push_2d(cx - cr, cy, cx + cr, cy, hc);
            push_2d(cx, cy - cr, cx, cy + cr, hc);
        }

        if (in.marquee.active) {
            const float l = in.marquee.left * dpr;
            const float t = in.marquee.top * dpr;
            const float r = (in.marquee.left + in.marquee.width) * dpr;
            const float b = (in.marquee.top + in.marquee.height) * dpr;
            const glm::vec4 mc(0.35f, 0.78f, 1.0f, 0.95f);
            push_2d(l, t, r, t, mc);
            push_2d(r, t, r, b, mc);
            push_2d(r, b, l, b, mc);
            push_2d(l, b, l, t, mc);
        }

        if (in.circle_select.active) {
            const glm::vec4 cc(0.38f, 0.86f, 1.0f, 0.95f);
            push_circle_2d(in.circle_select.cx * dpr, in.circle_select.cy * dpr,
                           std::max(6.0f, in.circle_select.radius) * dpr, 32, cc);
        }

        if (in.lasso_select && in.lasso_select->active && in.lasso_select->points.size() >= 2) {
            const glm::vec4 lc(0.45f, 0.92f, 0.72f, 0.95f);
            const auto& pts = in.lasso_select->points;
            for (size_t i = 0; i + 1 < pts.size(); ++i) {
                push_2d(pts[i].x * dpr, pts[i].y * dpr, pts[i + 1].x * dpr, pts[i + 1].y * dpr, lc);
            }
            if (pts.size() >= 3) {
                const glm::vec4 close_col(0.45f, 0.92f, 0.72f, 0.55f);
                push_2d(pts.back().x * dpr, pts.back().y * dpr, pts.front().x * dpr, pts.front().y * dpr, close_col);
            }
        }
    }

    /* 3D Viewport Orientation Axis Gizmo Orb (top-right corner) */
    if (!replace_axis_orb && in.overlays.show_axis_gizmo && in.camera && out_w >= 140 && out_h >= 140) {
        const float orb_cx = static_cast<float>(out_w) - 56.0f * dpr;
        const float orb_cy = 56.0f * dpr;
        const float orb_r = 34.0f * dpr;
        const glm::mat3 rot(in.camera->view_matrix());
        push_circle_2d(orb_cx, orb_cy, orb_r + 8.0f * dpr, 28, glm::vec4(0.62f, 0.70f, 0.82f, 0.28f));

        struct AxisHandleDraw {
            int id;
            glm::vec3 world_dir;
            glm::vec4 color;
            bool positive;
            float depth;
            float sx;
            float sy;
        };
        std::array<AxisHandleDraw, 6> handles{{
            {0, {1.0f, 0.0f, 0.0f},  {0.96f, 0.28f, 0.30f, 0.98f}, true,  0.0f, 0.0f, 0.0f},
            {1, {-1.0f, 0.0f, 0.0f}, {0.62f, 0.22f, 0.24f, 0.80f}, false, 0.0f, 0.0f, 0.0f},
            {2, {0.0f, 1.0f, 0.0f},  {0.34f, 0.90f, 0.38f, 0.98f}, true,  0.0f, 0.0f, 0.0f},
            {3, {0.0f, -1.0f, 0.0f}, {0.22f, 0.56f, 0.26f, 0.80f}, false, 0.0f, 0.0f, 0.0f},
            {4, {0.0f, 0.0f, 1.0f},  {0.30f, 0.62f, 0.98f, 0.98f}, true,  0.0f, 0.0f, 0.0f},
            {5, {0.0f, 0.0f, -1.0f}, {0.20f, 0.38f, 0.64f, 0.80f}, false, 0.0f, 0.0f, 0.0f},
        }};
        for (auto& h : handles) {
            const glm::vec3 v = rot * h.world_dir;
            h.depth = v.z;
            h.sx = orb_cx + v.x * orb_r;
            h.sy = orb_cy - v.y * orb_r;
        }
        std::sort(handles.begin(), handles.end(), [](const AxisHandleDraw& a, const AxisHandleDraw& b) {
            return a.depth < b.depth;
        });

        auto draw_axis_letter = [&](int axis_id, float lx, float ly, float s, const glm::vec4& lc) {
            if (axis_id == 0) { // X
                push_2d(lx - s, ly - s, lx + s, ly + s, lc);
                push_2d(lx - s, ly + s, lx + s, ly - s, lc);
            } else if (axis_id == 2) { // Y
                push_2d(lx - s, ly - s, lx, ly, lc);
                push_2d(lx + s, ly - s, lx, ly, lc);
                push_2d(lx, ly, lx, ly + s * 1.15f, lc);
            } else if (axis_id == 4) { // Z
                push_2d(lx - s, ly - s, lx + s, ly - s, lc);
                push_2d(lx + s, ly - s, lx - s, ly + s, lc);
                push_2d(lx - s, ly + s, lx + s, ly + s, lc);
            }
        };

        for (const auto& h : handles) {
            const bool hovered = (h.id == in.hovered_axis_orb);
            const float hr = (h.positive ? 7.5f : 5.5f) * dpr * (hovered ? 1.25f : 1.0f);
            const glm::vec4 col = hovered ? glm::vec4(1.0f, 0.95f, 0.65f, 1.0f) : h.color;
            if (h.positive) {
                push_2d(orb_cx, orb_cy, h.sx, h.sy, col);
            }
            push_circle_2d(h.sx, h.sy, hr, 14, col);
            if (h.positive) {
                push_circle_2d(h.sx, h.sy, hr - 1.2f * dpr, 14, col);
                draw_axis_letter(h.id, h.sx, h.sy, 3.0f * dpr, glm::vec4(1.0f, 1.0f, 1.0f, 0.98f));
            }
        }
    }

    if (in.cad && in.cad->is_cad()) {
        if (in.cad->precision().show_crosshair && in.cad->has_hover()) {
            const float hx = in.cad->hover_x() * dpr;
            const float hy = in.cad->hover_y() * dpr;
            const glm::vec4 cc(1.0f, 0.58f, 0.18f, 0.50f);
            push_2d(0.0f, hy, static_cast<float>(out_w), hy, cc);
            push_2d(hx, 0.0f, hx, static_cast<float>(out_h), cc);
        }
        if (in.cad->precision().show_rulers) {
            const glm::vec4 rc(0.55f, 0.72f, 0.88f, 0.65f);
            const float tick_step = 48.0f * dpr;
            for (float x = 0.0f; x < static_cast<float>(out_w); x += tick_step) {
                push_2d(x, 0.0f, x, 10.0f * dpr, rc);
            }
            for (float y = 0.0f; y < static_cast<float>(out_h); y += tick_step) {
                push_2d(0.0f, y, 10.0f * dpr, y, rc);
            }
        }
    }
}

bool Dx12Renderer::render_frame(const FrameRenderInput& in, bool present_to_screen, std::string& out_error,
                               WindowPresentAttempt* synchronous_names_attempt) {
    ZoneScopedN("Dx12Renderer::render_frame");
    pending_view_cube_.reset();
    pending_native_names_.reset();
    if (synchronous_names_attempt) *synchronous_names_attempt = {};
    if (!initialized_ || !in.camera || !in.env || !in.look || !in.quality) return false;
    if (FAILED(dev_.frame_signal_error())) {
        invalidate_native_names();
        out_error = hr_to_string(dev_.frame_signal_error(), "DX12 frame queue Signal");
        return false;
    }
    if (dev_.is_device_removed()) {
        invalidate_native_names();
        out_error = hr_to_string(dev_.device_removed_reason(), "DX12 Device Removed");
        return false;
    }
    if (swapchain_.width() == 0 || swapchain_.height() == 0) return true;
    const bool is_cad = in.cad && in.cad->is_cad();
    const bool use_ortho = is_cad || in.ortho_override;
    const bool draw_water = !is_cad && in.env->water_enabled;
    bool model_has_water = false;
    bool has_landscape = false;
    float model_water_y = in.env->water_y;
    if (!is_cad && in.scene_assets) {
        double sum_y = 0.0;
        size_t cnt_y = 0;
        for (const auto& [_, asset] : in.scene_assets->entries()) {
            if (!asset.visible || !asset.loaded || !asset.geometry) continue;
            has_landscape |= asset.world_bounds.valid() && asset.world_bounds.radius() > 32.0f;
            for (const auto& sm : asset.render_submeshes()) {
                const auto* sov = asset.find_surface_override(sm);
                if (sov && sov->has_visible && !sov->visible) continue;
                const SurfaceSemantic sem = (sov && sov->has_semantic) ? sov->semantic : sm.semantic;
                if (sem == SurfaceSemantic::Water) {
                    model_has_water = true;
                    if (sm.lod_bounds.valid()) {
                        const glm::vec3 wc = glm::vec3(asset.world_matrix * glm::vec4(sm.lod_bounds.center(), 1.0f));
                        sum_y += static_cast<double>(wc.y);
                        ++cnt_y;
                    }
                }
            }
        }
        if (cnt_y > 0) model_water_y = static_cast<float>(sum_y / static_cast<double>(cnt_y));
    }
    const bool has_any_water = draw_water || model_has_water;
    const auto* water_normal = in.env->imported_water_normal.get();
    const bool imported_normal = draw_water && sync_imported_water_normal(water_normal);
    // Keep XeSS-FG + XeLL active during live preview when Reactive Mask is enabled (fountain spray writes 1.0 to RT2).
    // Offline deterministic export still pauses FG unconditionally via evaluate_frame_policy(is_offline_export=true).
    const bool has_drone_led = !is_cad && !in.drone_led_points.empty();
    const bool has_drone_mesh = !is_cad && !in.drone_airframes.empty();
    const bool has_firework_hdr = !is_cad && !in.firework_points.empty();
    const bool has_firework_smoke = !is_cad && !in.firework_smoke.empty();
    const bool has_laser_seg = !is_cad && !in.laser_segments.empty();
    const bool has_laser_fan = !is_cad && in.visual_scene && !in.visual_scene->laser_fans.empty();
    const bool has_laser_ap = !is_cad && !in.laser_apertures.empty();
    const bool has_laser_surf = !is_cad && !in.laser_surface_rays.empty();
    const bool exact_transparency = !is_cad && !in.is_offline_export &&
        !frame_gen_.config().reactive_mask_enabled &&
        frame_gen_.config().fg_mode == FrameGenMode::Auto120Hz &&
        (has_drone_led || has_firework_hdr || has_laser_seg || has_laser_fan ||
         (in.simulation && (in.simulation->active_water_particles() != 0 ||
          !in.simulation->fx_particles().empty() || !in.simulation->water_contacts().empty())));
    // Keep the existing swap chain while inspecting in CAD. Proxy attachment can wait for show view.
    if (!is_cad && !in.is_offline_export && !sync_preview_frame_generation(exact_transparency, out_error)) return false;
    mark_render_stage(in.stage_timing, RenderStage::PreviewPolicy);
    const auto t0 = std::chrono::steady_clock::now();
    float live_interval_ms = 0.0f;
    if (!in.is_offline_export && !swapchain_.is_headless()) {
        if (last_live_frame_start_.time_since_epoch().count() != 0) {
            live_interval_ms = std::chrono::duration<float, std::milli>(t0 - last_live_frame_start_).count();
        }
        last_live_frame_start_ = t0;
    }

    const auto& fg_cfg = frame_gen_.config();
    const uint32_t out_w = swapchain_.width();
    const uint32_t out_h = swapchain_.height();
    const float target_fps = static_cast<float>(std::max(30u, in.quality->limit_fps));

    upscaler_.set_mode(is_cad ? UpscaleMode::Native : in.quality->upscale_mode);
    upscaler_.set_manual_scale(is_cad ? 1.0f : in.quality->render_scale);
    upscaler_.set_responsive_mask_enabled(fg_cfg.reactive_mask_enabled);
    upscaler_.set_sharpness(in.quality->rcas_sharpness);
    upscaler_.update_resolution(dev_, out_w, out_h, last_frame_ms_, target_fps);

    upscaler_.apply_responsive_mask_limit(fg_cfg.responsive_mask_max);

    // The original offline water uses the live capture budget and renders its mirror every output frame.
    const bool use_half_refl = in.is_offline_export || fg_cfg.half_res_reflection;
    const bool use_half_froxel = !in.is_offline_export && fg_cfg.half_res_froxel;
    const bool use_half_bloom = in.is_offline_export || fg_cfg.half_res_bloom;

    const auto up_st = upscaler_.status();
    if (!ensure_targets(up_st.render_width, up_st.render_height, swapchain_.width(), swapchain_.height(),
                        use_half_refl, use_half_froxel, use_half_bloom, !is_cad)) {
        out_error = "Failed to resize DX12 intermediate render targets";
        return false;
    }

    const bool offline_generation = in.offline_frame_generation != OfflineFrameGeneration::None;
    const bool interpolate_offline = in.offline_frame_generation == OfflineFrameGeneration::Interpolate;
    const double anchor_interval = in.now_seconds - offline_anchor_seconds_;
    if (offline_generation && (!in.is_offline_export || !in.live_mode || is_cad ||
        !offline_generated_.resource || out_w != swapchain_.width() || out_h != swapchain_.height() ||
        up_st.render_width != out_w || up_st.render_height != out_h)) {
        out_error = "AMD FidelityFX export needs a native-size offline scene without editing overlays";
        return false;
    }
    if (interpolate_offline && (offline_anchor_id_ == 0 || !std::isfinite(anchor_interval) || anchor_interval <= 0.0)) {
        out_error = "AMD FidelityFX export needs consecutive chronological anchors";
        return false;
    }
    offline_generated_ready_ = false;
    if (in.is_offline_export && !offline_generation && !in.advance_offline_history && offline_generated_.resource) {
        offline_frame_gen_.reset_history();
        offline_anchor_id_ = 0;
    }
    const auto precipitation = is_cad ? PrecipitationFrame{}
        : sample_precipitation(*in.env, *in.look, in.authored_seconds);
    if (precipitation.visible() && !precipitation_.initialized() && !precipitation_.initialize(dev_, out_error)) {
        return false;
    }
    const bool is_hdr = swapchain_.is_hdr_active();
    const bool smaa_requested = !is_cad && (in.is_offline_export
        ? !is_hdr
        : use_smaa_for_preview(in.dpi_scale, out_w, out_h, swapchain_.width(), swapchain_.height()));
    const bool display_fsr = smaa_requested && up_st.backend == ActiveUpscalerBackend::BuiltInFsr1;
    // Explicit XeSS SR is independent of the display passes and produces output-sized color.
    const bool temporal_sr = !is_cad && up_st.backend == ActiveUpscalerBackend::IntelXeSS;
    const uint32_t smaa_width = temporal_sr ? swapchain_.width() : up_st.render_width;
    const uint32_t smaa_height = temporal_sr ? swapchain_.height() : up_st.render_height;
    // XeSS can fail at execution. Keep the spatial fallback ready before recording the command list.
    if (smaa_requested) {
        if (!smaa_.initialized()) {
            SmaaLookupTextures lookups;
            if (!decode_smaa_lookup_textures(lookups)) {
                out_error = "Failed to decode the original Three SMAA lookup textures";
                return false;
            }
            const auto upload_lookup = [&](GpuTexture2D& target, const DecodedSceneTexture& lookup) {
                return target.srv.cpu.ptr != 0 || create_static_texture(target, lookup.width, lookup.height,
                    DXGI_FORMAT_R8G8B8A8_UNORM, lookup.rgba8.data());
            };
            if (!upload_lookup(smaa_area_tex_, lookups.area) || !upload_lookup(smaa_search_tex_, lookups.search)) {
                out_error = "Failed to upload the SMAA lookup textures";
                return false;
            }
            if (!smaa_.initialize(dev_, out_error)) return false;
        }
        if (!smaa_.ensure_targets(dev_, smaa_width, smaa_height, display_fsr,
                                  swapchain_.width(), swapchain_.height(), is_hdr)) {
            out_error = "Failed to resize SMAA display targets";
            return false;
        }
    }

    mark_render_stage(in.stage_timing, RenderStage::Targets);
    const uint32_t frame_idx = arena_frame_idx_ % kFrameCount;
    const bool borrowed = in.frame_slot_ticket &&
        accept_frame_slot(*in.frame_slot_ticket, in.frame_slot_wait);
    if (!borrowed && !dev_.wait_for_frame(frame_idx)) {
        out_error = "DX12 frame slot fence did not complete";
        return false;
    }
    arena_frame_idx_ = (arena_frame_idx_ + 1u) % kFrameCount;
    const bool trace_gpu = sample_gpu_passes_ && gpu_pass_capture_.ready() && !in.is_offline_export &&
                           ((in.stage_timing && !swapchain_.is_headless()) ||
                            (swapchain_.is_headless() && !dev_.gpu_profile().is_warp));
    if (trace_gpu) gpu_pass_capture_.collect(dev_, frame_idx);
    video_media_.collect_retired();
    collect_scene_asset_drags();

    auto& fctx = dev_.frame_context(frame_idx);
    auto& arena = frame_arenas_[frame_idx];
    arena.reset();
    water_contact_scratch_.clear();
    if (!is_cad && in.simulation && has_any_water && in.env->contact_splash) {
        in.simulation->prepare_water_contact_geometry(*in.look, water_contact_scratch_);
    }
    const size_t water_contact_count = water_contact_scratch_.size();
    D3D12_GPU_VIRTUAL_ADDRESS water_contact_gpu = 0;
    if (water_contact_count > 0) {
        auto& water_contacts = water_contact_arenas_[frame_idx];
        const uint64_t bytes = static_cast<uint64_t>(water_contact_count) * sizeof(GpuWaterContact);
        const uint64_t capacity = water_contacts.capacity();
        constexpr uint64_t max_capacity = 0xFFFF0000u; // Upload arenas round to a 64 KiB block.
        const uint64_t grown = std::min(max_capacity, std::max(bytes, capacity * 2));
        if (bytes > max_capacity || (bytes > capacity && !water_contacts.init(dev_, static_cast<uint32_t>(grown)))) {
            out_error = "Failed to allocate the water contact vertices";
            return false;
        }
        water_contacts.reset();
        const auto upload = water_contacts.allocate(static_cast<uint32_t>(bytes), 16);
        if (!upload.cpu_ptr) {
            out_error = "Failed to map the water contact vertices";
            return false;
        }
        std::memcpy(upload.cpu_ptr, water_contact_scratch_.data(), static_cast<size_t>(bytes));
        water_contact_gpu = upload.gpu_addr;
    }
    mark_render_stage(in.stage_timing, RenderStage::WaterContact);

    if (FAILED(fctx.allocator->Reset())) {
        out_error = "CommandAllocator::Reset failed";
        return false;
    }
    auto* cmd = dev_.cmd_list();
    if (FAILED(cmd->Reset(fctx.allocator.Get(), nullptr))) {
        out_error = "CommandList::Reset failed";
        return false;
    }
    struct VideoLeaseGuard {
        std::vector<VideoFrameLease> leases;
        ~VideoLeaseGuard() {
            for (auto& l : leases) {
                if (l.gpu_lease) l.gpu_lease->discard_unsubmitted();
            }
        }
        void commit(uint64_t fence) {
            for (auto& l : leases) {
                if (l.gpu_lease) l.gpu_lease->submitted(fence);
            }
            leases.clear();
        }
    } video_lease_guard;
    const auto submit_commands = [&] {
        for (auto& l : video_lease_guard.leases) {
            if (l.resource && l.state != D3D12_RESOURCE_STATE_COMMON) {
                transition_resource(cmd, l.resource, l.state, D3D12_RESOURCE_STATE_COMMON);
            }
        }
        if (FAILED(cmd->Close())) {
            out_error = "CommandList::Close failed";
            return false;
        }
        ID3D12CommandList* lists[] = {cmd};
        dev_.queue()->ExecuteCommandLists(1, lists);
        return true;
    };

    ID3D12DescriptorHeap* heaps[] = {dev_.srv_heap().heap()};
    cmd->SetDescriptorHeaps(1, heaps);
    const auto gpu_mark = [&](GpuPassPoint point) {
        if (trace_gpu) gpu_pass_capture_.mark(cmd, frame_idx, point);
    };
    const auto gpu_water_fx_mark = [&](WaterFxPoint point) {
        if (trace_gpu) gpu_pass_capture_.mark_water_fx(cmd, frame_idx, point);
    };
    gpu_mark(GpuPassPoint::Begin);
    mark_render_stage(in.stage_timing, RenderStage::ResetCommands);

    /* W2-BUG-02 FIX: Pass explicit in.is_offline_export (NEVER !present_to_screen!) */
    FrameGenPolicyTiming policy_timing;
    frame_gen_.evaluate_frame_policy(live_interval_ms, is_cad, in.is_offline_export, exact_transparency,
                                     in.stage_timing ? &policy_timing : nullptr);
    if (in.stage_timing) {
        mark_render_stage(in.stage_timing, RenderStage::FrameGenPolicy);
        auto& stages = in.stage_timing->milliseconds;
        stages[static_cast<size_t>(RenderStage::IntelSetMultiplier)] = policy_timing.intel_multiplier_ms;
        stages[static_cast<size_t>(RenderStage::IntelSetEnabled)] = policy_timing.intel_enable_ms;
        auto& other = stages[static_cast<size_t>(RenderStage::FrameGenPolicy)];
        other = std::max(0.0f, other - policy_timing.intel_multiplier_ms - policy_timing.intel_enable_ms);
    }
    const bool painter_mode = !is_cad && in.env->render_mode == 2;
    // Brush coverage is in the scene color alpha. Color-only rendering keeps its single target.
    const bool scene_motion_data = temporal_sr || offline_generation || frame_gen_.is_fg_active();
    const uint32_t present_id = frame_gen_.next_present_id();
    last_present_id_ = present_id;
    if (!frame_gen_.is_fast_passthrough()) {
        frame_gen_.begin_simulation(present_id);
        frame_gen_.end_simulation(present_id);
        frame_gen_.begin_render_submit(present_id);
    }
    mark_render_stage(in.stage_timing, RenderStage::XeLL);

    // DXGI scales the monitor-sized finished frame into the editor's client area.
    // Match projection and pointer overlays to that area, including non-16:10 windows.
    const uint32_t view_w = in.viewport_pixels.x ? in.viewport_pixels.x : swapchain_.width();
    const uint32_t view_h = in.viewport_pixels.y ? in.viewport_pixels.y : swapchain_.height();
    const float aspect = static_cast<float>(view_w) / static_cast<float>(std::max(1u, view_h));
    glm::vec2 jitter_px(0.0f);
    float jitter_ndc_x = 0.0f, jitter_ndc_y = 0.0f;
    if (upscaler_.needs_jitter() && !is_cad) {
        jitter_px = halton_jitter_pixels(static_cast<uint32_t>(frame_counter_));
        jitter_ndc_x = (jitter_px.x * 2.0f) / static_cast<float>(up_st.render_width);
        jitter_ndc_y = -(jitter_px.y * 2.0f) / static_cast<float>(up_st.render_height);
    }

    const glm::mat4 view = in.camera->view_matrix();
    const glm::mat4 proj = in.camera->projection_matrix(aspect, use_ortho, jitter_ndc_x, jitter_ndc_y);
    const glm::mat4 vp = proj * view;
    const glm::mat4 prev_vp = has_prev_vp_ ? prev_view_proj_ : vp;
    const glm::vec2 jitter_ndc(jitter_ndc_x, jitter_ndc_y);
    // The perspective divide has w = -view.z, so the projection offsets enter screen NDC with opposite sign.
    const auto jitter_delta = has_prev_vp_ ? previous_jitter_ndc_ - jitter_ndc : glm::vec2(0.0f);
    const glm::mat4 inv_vp = glm::inverse(vp);
    const Frustum frustum = Frustum::from_view_proj(vp);
    const glm::vec3 cam_eye = in.camera->eye();

    // Preserve fixture detail even when a large landscape surrounds the stage.
    const glm::vec3 key_dir = glm::normalize(in.look->key_direction);
    glm::vec3 shadow_center(0.0f);
    float shadow_half_extent = 56.0f;
    if (in.rig && in.rig->configured_bounds.valid()) {
        shadow_center = in.rig->configured_bounds.center();
        shadow_half_extent = std::clamp(in.rig->configured_bounds.radius() * 1.18f, 22.0f, 88.0f);
    } else if (in.camera) {
        shadow_center = glm::vec3(in.camera->target.x, 0.0f, in.camera->target.z);
        shadow_half_extent = std::clamp(in.camera->distance * 1.15f, 24.0f, 88.0f);
    }
    const bool wide_shadows = has_landscape && in.categories.models && !in.orbit_preview &&
                              !in.quality->live_performance_mode && !in.env->lighting_policy.night_lamp_only;
    if (wide_shadows && !(in.rig && in.rig->configured_bounds.valid())) shadow_half_extent = 64.0f;
    const auto sun_shadow = fit_sun_shadow(shadow_center, key_dir, shadow_half_extent, wide_shadows);
    const glm::mat4& light_vp = sun_shadow.local;

    const float water_y = draw_water ? (in.simulation ? in.simulation->effective_water_y() : in.env->water_y) : model_water_y;
    const bool do_planar_refl = has_any_water && in.env->reflection_enabled && cam_eye.y > water_y;

    /* W2-BUG-03 FIX: Exact integer bitmask for independent moon/stars/aurora/planar_refl flags */
    const uint32_t sky_bits =
        ((in.look->has_moon && in.env->art.moon) ? 1u : 0u) |
        (in.env->art.stars ? 2u : 0u) |
        (in.env->show_sky_art() && in.env->art.aurora ? 4u : 0u) |
        (do_planar_refl ? 8u : 0u);

    const uint32_t lamp_count = (in.quality->real_lights && in.simulation)
                                    ? static_cast<uint32_t>(in.simulation->lamps().size())
                                    : 0u;
    const auto fixture_policy = in.env->lighting_policy.enabled ? in.env->lighting_policy : LightingPolicy{};
    const float fixture_pool_power = fixture_policy.lamp_power();
    std::span<const FixtureLightPoolSource> fixture_sources;
    std::array<size_t, kFixtureLightPoolSize> fixture_pool{};
    size_t fixture_pool_count = 0;
    std::array<uint32_t, kFixtureLightPoolSize> bulk_exclusions{};
    size_t bulk_exclusion_count = 0;
    size_t fixture_shadow_source = kNoFixtureLight;
    int fixture_shadow_slot = -1;
    glm::mat4 fixture_shadow_vp(1.0f);
    std::array<glm::mat4, kFixtureLightPoolSize> fixture_atlas_vps{
        glm::mat4(1.0f), glm::mat4(1.0f), glm::mat4(1.0f), glm::mat4(1.0f)};
    std::array<size_t, kFixtureLightPoolSize> fixture_atlas_sources{
        kNoFixtureLight, kNoFixtureLight, kNoFixtureLight, kNoFixtureLight};
    uint32_t fixture_atlas_mask = 0u;
    const bool allow_spot_shadows = in.quality->fixture_spot_shadow && !in.quality->live_performance_mode;
    const auto fixture_layout = in.simulation ? in.simulation->fixture_light_layout_revision() : 0;
    if (!is_cad && in.simulation && fixture_pool_power > 0.0f) {
        fixture_sources = in.simulation->fixture_light_sources();
        if (last_fixture_pool_range_ != fixture_policy.range_m) {
            last_fixture_pool_range_ = fixture_policy.range_m;
            ++fixture_pool_policy_revision_;
        }
        fixture_light_pool_.refresh(fixture_sources, in.simulation->fixture_light_water_rows(),
            {cam_eye, in.camera->projection_matrix(aspect, false) * view}, in.now_seconds, fixture_policy.range_m,
            fixture_layout, in.simulation->fixture_light_color_revision(), fixture_pool_policy_revision_);
        if (in.quality->real_lights) {
            if (allow_spot_shadows) {
                fixture_shadow_source = fixture_light_pool_.first_directional(fixture_sources);
            }
            // Three evaluates point lights before spot lights, with the rank order retained within each type.
            for (const bool directional : {false, true}) {
                for (const auto index : fixture_light_pool_.ranked()) {
                    if (fixture_sources[index].directional != directional) continue;
                    const size_t slot = fixture_pool_count;
                    if (index == fixture_shadow_source) fixture_shadow_slot = static_cast<int>(slot);
                    fixture_pool[fixture_pool_count++] = index;
                    if (allow_spot_shadows && directional && slot < kFixtureLightPoolSize) {
                        fixture_atlas_sources[slot] = index;
                        fixture_atlas_vps[slot] = fixture_shadow_view_projection(
                            fixture_sources[index], glm::radians(static_cast<double>(fixture_policy.outer_degrees)),
                            fixture_policy.range_m);
                        fixture_atlas_mask |= (1u << static_cast<uint32_t>(slot));
                    }
                    const auto bulk_index = fixture_sources[index].bulk_index;
                    if (bulk_index >= 0 && static_cast<uint32_t>(bulk_index) < lamp_count) {
                        bulk_exclusions[bulk_exclusion_count++] = static_cast<uint32_t>(bulk_index);
                    }
                }
            }
            if (fixture_shadow_source != kNoFixtureLight) {
                fixture_shadow_vp = fixture_shadow_view_projection(fixture_sources[fixture_shadow_source],
                    glm::radians(static_cast<double>(fixture_policy.outer_degrees)), fixture_policy.range_m);
            }
        }
    }
    last_fixture_pool_size_ = static_cast<uint32_t>(fixture_pool_count);
    last_fixture_shadow_draws_ = 0;
    const auto bulk_end = bulk_exclusions.begin() + bulk_exclusion_count;
    std::sort(bulk_exclusions.begin(), bulk_end);
    bulk_exclusion_count = static_cast<size_t>(std::unique(bulk_exclusions.begin(), bulk_end) - bulk_exclusions.begin());
    pbr_lamps_scratch_.clear();
    if (lamp_count > 0 && in.simulation) {
        compact_and_sort_pbr_lamps(
            {in.simulation->lamps().data(), lamp_count},
            {bulk_exclusions.data(), bulk_exclusion_count},
            pbr_lamps_scratch_,
            pbr_sort_keys_scratch_);
    }
    if (!is_cad && !in.firework_flash_lights.empty()) {
        for (const auto& fl : in.firework_flash_lights) {
            GpuLampSource src{};
            src.pos_radius = fl.pos_radius;
            src.dir_flags = fl.dir_flags;
            src.color_intensity = fl.color_intensity;
            src.cone_range = fl.cone_range;
            pbr_lamps_scratch_.push_back(src);
        }
    }
    const auto pbr_lamp_count = static_cast<uint32_t>(pbr_lamps_scratch_.size());
    last_active_pbr_lamps_ = pbr_lamp_count;
    const float wave_scale = in.env->art.ocean ? in.env->art.wave_scale : 0.0f;
    const float rain_ripple = in.env->rain_enabled && in.env->atmosphere_enabled
        ? std::min(1.0f, std::sqrt(std::max(0.0f, in.env->rain_mm_h) / 40.0f)) : 0.0f;
    // Web Environment.update lights the scene before updating the rain veil.
    const float model_light_scale = 1.0f - 0.32f * previous_rain_dim_;
    if (!in.is_offline_export && ocean_live_epoch_ < 0.0) ocean_live_epoch_ = in.now_seconds;
    const double water_time = in.is_offline_export ? in.now_seconds : in.now_seconds - ocean_live_epoch_;
    const float ocean_wind = ocean_wind_speed(in.env->wind_xz.x, in.env->wind_xz.y);
    glm::vec3 fog_color(0.0f);
    glm::vec4 fog_params(0.0f);
    float sky_fog = 0.0f;
    if (!is_cad && in.env->atmosphere_enabled) {
        const float wet = std::clamp(in.env->wetness, 0.0f, 1.0f);
        const float rain = std::min(1.0f, std::sqrt(std::max(0.0f, in.env->rain_mm_h) / 40.0f));
        const float snow = std::clamp(in.env->snow_density, 0.0f, 1.0f);
        const float veil = std::max(rain_ripple, 0.8f * snow);
        const float extinction = in.env->fog_extinction + 0.003f * veil;
        sky_fog = std::min(0.98f, 1.0f - std::exp(-extinction * 700.0f));
        fog_params.w = 8.0f - 6.5f * veil;
        fog_color = in.look->sky_lower * (0.88f + 0.08f * wet)
            + in.look->key_radiance * (0.035f * (1.0f - in.look->night)) + in.look->sky_upper * (0.06f * wet);
        if (extinction > 0.0f) {
            fog_params.z = extinction / std::sqrt(3.912f) * (1.0f + 0.35f * wet + 0.22f * rain);
        } else {
            const AABB* extent = in.rig ? &in.rig->configured_bounds : nullptr;
            const float reach = extent && extent->valid()
                ? (glm::distance(cam_eye, extent->center()) + extent->radius()) * 0.5f : 0.0f;
            const float distance = std::max(in.camera->distance, reach);
            const float cloud = in.look->cloud;
            fog_params.x = std::max(45.0f, distance * (1.85f + 0.65f * (1.0f - cloud)));
            fog_params.y = std::max(fog_params.x + 180.0f, distance * (10.5f - 2.0f * cloud));
        }
    }
    const bool impact_enabled = !is_cad && has_any_water && in.env->contact_splash
        && in.simulation && in.simulation->jet_count() != 0;
    const bool environment_enabled = !is_cad && in.env->show_sky_art() && !in.env->lighting_policy.night_lamp_only;
    const bool cloud_enabled = in.env->clouds_enabled && in.env->show_sky_art();
    const bool stars_enabled = environment_enabled && in.env->art.stars;
    const bool draw_stars = stars_enabled && in.look->night > 0.0f && night_stars_.count() > 0;
    constexpr uint32_t strips = 16;
    bool milky_way_ready = milky_way_strips_ == strips;
    if (stars_enabled && milky_way_.resource && !milky_way_ready) {
        transition_resource(cmd, milky_way_.resource.Get(), milky_way_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
        cmd->SetGraphicsRootSignature(pipelines_.main_root_sig.Get());
        cmd->SetPipelineState(pipelines_.pso_milky_way.Get());
        cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        cmd->OMSetRenderTargets(1, &milky_way_.rtv.cpu, FALSE, nullptr);
        const D3D12_VIEWPORT full{0.0f, 0.0f, 2048.0f, 1024.0f, 0.0f, 1.0f};
        const auto first = static_cast<LONG>(milky_way_strips_) * 64;
        const D3D12_RECT strip{0, first, 2048, first + 64};
        cmd->RSSetViewports(1, &full);
        cmd->RSSetScissorRects(1, &strip);
        cmd->DrawInstanced(3, 1, 0, 0);
        milky_way_ready = ++milky_way_strips_ == strips;
        transition_resource(cmd, milky_way_.resource.Get(), milky_way_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    }
    const auto galactic_srv = milky_way_.resource ? milky_way_.srv.gpu : default_white_tex_.srv.gpu;
    const glm::vec3 up(0.0f, 1.0f, 0.0f);
    const auto& sun_direction = in.look->sun;
    const float east_sign = std::cos((in.look->hour - 6.0f) * kPi / 12.0f) < 0.0f ? -1.0f : 1.0f;
    glm::vec3 east = glm::vec3(sun_direction.x, 0.0f, sun_direction.z) * east_sign;
    const float east_length = glm::length(east);
    east = east_length > 1e-4f ? east / east_length : glm::vec3(1.0f, 0.0f, 0.0f);
    const glm::vec3 north = glm::cross(up, east);
    const float latitude = 30.0f * kDegToRad;
    const float sidereal = (in.look->hour - 4.0f) * (kPi / 12.0f);
    const glm::vec3 pole = north * std::cos(latitude) + up * std::sin(latitude);
    const glm::vec3 meridian = north * -std::sin(latitude) + up * std::cos(latitude);
    const glm::vec3 star_x = meridian * std::cos(sidereal) - east * std::sin(sidereal);
    const glm::vec3 star_y = meridian * std::sin(sidereal) + east * std::cos(sidereal);
    const float night = in.look->night;
    const float golden = in.look->golden;
    const float cloud = sample_visible_cloud_coverage(*in.env, *in.look);
    bool use_published_sky = false;
    bool use_sky_view = false;
    const float cloud_fade = 1.0f - glm::smoothstep(0.1f, 0.8f, night);
    const double sky_exposure = 10.0 * std::max(0.0f, in.env->sunlight_scale) * std::pow(400.0, night);
    auto& reflection_target = water_targets_.reflection;
    auto& reflection_depth = water_targets_.reflection_depth;
    auto& refraction_target = water_targets_.refraction;
    const glm::mat4 water_capture_proj = in.camera->projection_matrix(aspect, use_ortho);
    const glm::mat4 water_capture_view_proj = water_capture_proj * view;
    // Web water uses the drawing buffer's pixel scale for every capture camera.
    const float water_pixel = 2.0f / (std::max(1u, swapchain_.height()) * water_capture_proj[1][1]);
    WaterCaptureDue water_captures{};
    if (has_any_water) {
        const bool camera_moved = water_capture_view_proj != water_capture_view_proj_;
        const bool update_capture = camera_moved ||
            do_planar_refl != water_capture_mirror_ || environment_enabled != water_capture_sky_;
        // 60Hz planar reflection cadence during active motion or live jets; refraction also enabled for custom pools (SSR + depth caustics).
        const bool fast_refl_motion = (camera_moved || in.water_live) &&
            (last_motion_refl_s_ < 0.0 || (water_time - last_motion_refl_s_) >= (1.0 / 60.0));
        water_captures = water_capture_.due(water_time, do_planar_refl, update_capture, in.water_live || fast_refl_motion);
        if (do_planar_refl && fast_refl_motion) water_captures.reflection = true;
        if (water_captures.reflection) last_motion_refl_s_ = water_time;
    } else {
        water_capture_.reset();
    }
    const auto main_eye = glm::dvec3(cam_eye);
    const auto main_forward = -glm::dvec3(in.camera->direction());
    const auto mirror_eye = glm::dvec3(main_eye.x, 2.0 * water_y - main_eye.y, main_eye.z);
    const auto mirror_forward = glm::dvec3(main_forward.x, -main_forward.y, main_forward.z);
    const double projection_scale = std::abs(water_capture_proj[1][1]) * 0.5;
    const double lod_height = std::min(static_cast<double>(up_st.render_height),
        static_cast<double>(swapchain_.height()) * 1.5 / std::max(1.0f, in.dpi_scale));
    const std::array main_lod_views{
        FixtureLodView{main_eye, main_forward, lod_height * projection_scale, is_cad},
        FixtureLodView{mirror_eye, mirror_forward, reflection_target.height * projection_scale, is_cad},
    };
    const auto display_lod_views = std::span(main_lod_views).first(do_planar_refl ? 2 : 1);
    const double capture_lod_height = lod_height * (in.water_live ? 0.4 : 1.0);
    const std::array mirror_lod_views{FixtureLodView{
        mirror_eye, mirror_forward, capture_lod_height * projection_scale, is_cad}};
    const std::array refraction_lod_views{FixtureLodView{
        main_eye, main_forward, capture_lod_height * projection_scale, is_cad}};
    const std::array<std::span<const FixtureLodView>, 3> views_by_pass{
        display_lod_views, mirror_lod_views, refraction_lod_views};
    const std::vector<WaterContactLanding> no_contacts;
    if (!water_impact_.advance(cmd, arena, water_time, impact_enabled, glm::vec2(in.camera->target.x, in.camera->target.z),
                               rain_ripple, in.simulation ? in.simulation->water_contacts() : no_contacts)) {
        out_error = "Water impact contact upload exceeds the frame arena";
        return false;
    }

    bool arena_exhausted = false;
    auto write_frame_cb = [&](const glm::mat4& v_mat, const glm::mat4& p_mat, const glm::mat4& prev_vp_mat,
                              uint32_t rw, uint32_t rh, const glm::vec3& eye_pos, const glm::vec4& clip_refl,
                              uint32_t face = 0, bool fixture_shadow_depth = false,
                              const glm::mat4* override_light_vp = nullptr,
                              bool allow_scene_refraction_read = false,
                              const TakramSkySnapshot* sky_capture = nullptr) -> D3D12_GPU_VIRTUAL_ADDRESS {
        const auto alloc = arena.allocate(sizeof(FrameCBData), 256);
        if (!alloc.cpu_ptr) {
            arena_exhausted = true;
            return 0;
        }
        auto* fcb = static_cast<FrameCBData*>(alloc.cpu_ptr);
        const glm::mat4 cur_vp = p_mat * v_mat;
        fcb->view = v_mat;
        fcb->proj = p_mat;
        fcb->view_proj = cur_vp;
        fcb->prev_view_proj = prev_vp_mat;
        fcb->inv_view_proj = glm::inverse(cur_vp);
        fcb->light_view_proj = override_light_vp ? *override_light_vp
                                                 : (fixture_shadow_depth ? fixture_shadow_vp : light_vp);
        fcb->cam_pos_time = glm::vec4(eye_pos, static_cast<float>(in.now_seconds));
        fcb->cam_fwd_near = glm::vec4(-in.camera->direction(), in.camera->near_plane);
        fcb->cam_right_far = glm::vec4(in.camera->right(), in.camera->effective_far());
        fcb->cam_up_fov = glm::vec4(in.camera->upward(), in.camera->vertical_fov_radians);
        fcb->sky_upper_day = glm::vec4(in.look->sky_upper, in.look->daylight);
        fcb->sky_lower_night = glm::vec4(in.look->sky_lower, in.look->night);
        fcb->ambient_cloud = glm::vec4(in.look->ambient, in.look->cloud);
        fcb->sun_dir_golden = glm::vec4(in.look->sun, in.look->golden);
        fcb->key_dir_shadow = glm::vec4(key_dir, (!is_cad && !in.env->lighting_policy.night_lamp_only) ? sun_shadow.scale : 0.0f);
        fcb->key_rad_twilight = glm::vec4(in.look->key_radiance, in.look->twilight);
        fcb->moon_dir_flags = glm::vec4(in.look->moon, static_cast<float>(sky_bits));
        fcb->water_color_emit = glm::vec4(in.look->water_body, in.look->water_emit_scale);
        fcb->water_params = glm::vec4(water_y, wave_scale, rain_ripple, in.env->fog_extinction);
        fcb->impact_bounds = water_impact_.bounds();
        fcb->lamp_policy = glm::vec4(
            std::cos(in.env->lighting_policy.outer_degrees * kDegToRad),
            std::cos(in.env->lighting_policy.inner_degrees * kDegToRad),
            in.env->lighting_policy.source_radius_m,
            static_cast<float>(pbr_lamp_count));
        fcb->screen_params = glm::vec4(
            static_cast<float>(rw), static_cast<float>(rh),
            1.0f / static_cast<float>(std::max(1u, rw)), 1.0f / static_cast<float>(std::max(1u, rh)));
        fcb->misc_flags = glm::vec4(
            is_cad ? 1.0f : 0.0f,
            in.env->lighting_policy.night_lamp_only ? 1.0f : 0.0f,
            water_impact_.enabled() ? 1.0f : 0.0f,
            cloud_enabled ? 1.0f : 0.0f);
        fcb->clip_refl_params = clip_refl;
        fcb->clip_refl_params.w = water_pixel;
        const float water_aerial = in.env->art.aerial
            ? 1.0f / std::max(1.0f, in.env->art.aerial_distance_m) : in.env->fog_extinction;
        fcb->sky_params = glm::vec4(in.env->sunlight_scale, atmosphere_luts_.ready() ? 1.0f : 0.0f,
                                     in.env->art.cloud_altitude_km, water_aerial);
        fcb->ocean_optics = glm::vec4(in.env->water_body_color, ocean_wind);
        fcb->ocean_layout = glm::vec4(in.camera->target.x, in.camera->target.z, static_cast<float>(water_time),
            in.env->show_sky_art() && !in.env->lighting_policy.night_lamp_only ? 1.0f : 0.0f);
        fcb->scene_fog_color = glm::vec4(fog_color, model_light_scale);
        fcb->scene_fog_params = fog_params;
        fcb->environment_view = glm::vec4(environment_atlas_.ready() ? 1.0f : 0.0f, static_cast<float>(face),
                                           environment_enabled ? 1.0f : 0.0f,
                                           use_published_sky ? cloud_sky_.mix() : -1.0f);
        fcb->star_basis_x = glm::vec4(star_x, 0.0f);
        fcb->star_basis_y = glm::vec4(star_y, 0.0f);
        fcb->star_basis_z = glm::vec4(pole, 0.0f);
        fcb->night_sky = glm::vec4(stars_enabled && milky_way_ready ? 1.0f : 0.0f, environment_enabled ? 1.0f : 0.0f,
                                  static_cast<float>(water_time), sky_fog);
        fcb->sky_view = glm::vec4(use_sky_view ? 1.0f : 0.0f, static_cast<float>(sky_exposure), cloud_fade, 0.0f);
        fcb->fx_viewport = glm::vec4(static_cast<float>(swapchain_.height()), jitter_delta,
                                     is_cad ? 0.0f : static_cast<float>(in.env->render_mode));
        if (sky_capture) {
            fcb->sky_lower_night.w = static_cast<float>(sky_capture->night);
            fcb->sun_dir_golden = glm::vec4(glm::vec3(sky_capture->sun_world), fcb->sun_dir_golden.w);
            fcb->fx_viewport.w = sky_capture->painter ? 2.0f : 0.0f;
        }
        fcb->imported_water_origin_period = imported_normal
            ? glm::vec4(water_normal->origin, water_normal->inverse_period) : glm::vec4(0.0f);
        fcb->imported_water_tangents = imported_normal
            ? glm::vec4(water_normal->tangent_u, water_normal->tangent_v) : glm::vec4(0.0f);
        const bool can_ssr = allow_scene_refraction_read && in.quality->ssr_enabled &&
            !in.quality->live_performance_mode && has_any_water && refraction_target.initialized();
        fcb->imported_water_strength = glm::vec4(
            imported_normal ? water_normal->bump_scale : 0.0f,
            std::clamp(in.env->wetness, 0.0f, 1.0f),
            can_ssr ? 1.0f : 0.0f,
            static_cast<float>(fixture_atlas_mask));
        fcb->fixture_shadow_view_proj = fixture_shadow_vp;
        fcb->fixture_shadow_view_projs = fixture_atlas_vps;
        fcb->graphic_brush = in.graphic_brush;
        fcb->optical_params = glm::vec4(
            std::clamp(in.dt_seconds, 0.004f, 0.05f),
            water_y,
            in.quality->live_performance_mode ? 1.0f : 0.0f,
            model_has_water ? 1.0f : 0.0f);
        fcb->fixture_pool_settings = glm::vec4(static_cast<float>(fixture_pool_count),
            static_cast<float>(fixture_shadow_slot), fixture_pool_power, fixture_policy.range_m);
        for (size_t i = 0; i < fixture_pool_count; ++i) {
            const auto& source = fixture_sources[fixture_pool[i]];
            fcb->fixture_pool_positions[i] = glm::vec4(source.position, source.directional ? 1.0f : 0.0f);
            fcb->fixture_pool_directions[i] = glm::vec4(source.direction, 0.0f);
            fcb->fixture_pool_colors[i] = glm::vec4(source.color, 0.0f);
        }
        const auto* fill = !is_cad && in.quality->real_lights ? in.virtual_fill_points : nullptr;
        size_t fill_count = fill ? std::min(fill->size(), FrameCBData::kMaxSceneFillLights) : 0u;
        for (size_t i = 0; i < fill_count; ++i) {
            const auto& point = (*fill)[i];
            fcb->virtual_fill_position_range[i] = glm::vec4(point.position, point.range_m);
            fcb->virtual_fill_color_intensity[i] = glm::vec4(point.color_linear, point.intensity);
        }
        // Auto-spawned scene lamp point lights from semantic Lamp submeshes (casts warm/cyan light pools onto plaza & water!)
        if (!is_cad && in.quality->real_lights && in.scene_assets && fill_count < FrameCBData::kMaxSceneFillLights) {
            const float lamp_p_gain = night > 0.3f ? 165.0f : (golden > 0.12f ? 78.0f : 24.0f);
            for (const auto& [_, asset] : in.scene_assets->entries()) {
                if (!asset.visible || !asset.loaded || !asset.geometry || !asset.lights_enabled) continue;
                for (const auto& sm : asset.render_submeshes()) {
                    if (fill_count >= FrameCBData::kMaxSceneFillLights) break;
                    const auto* sov = asset.find_surface_override(sm);
                    if (sov && sov->has_visible && !sov->visible) continue;
                    const SurfaceSemantic sem = (sov && sov->has_semantic) ? sov->semantic : sm.semantic;
                    const bool want_light = (sov && sov->has_auto_light) ? sov->auto_light : (sem == SurfaceSemantic::Lamp);
                    if (!want_light || sm.auto_light_centroids.empty()) continue;
                    glm::vec3 lcol = (sov && sov->has_emissive_color) ? sov->emissive_color
                        : (glm::max(sm.emissive_radiance.r, glm::max(sm.emissive_radiance.g, sm.emissive_radiance.b)) > 0.05f
                            ? glm::normalize(sm.emissive_radiance + glm::vec3(1e-4f))
                            : ((sm.base_color_hint.b > sm.base_color_hint.r * 1.25f)
                                ? glm::vec3(0.42f, 0.84f, 1.0f) : glm::vec3(1.0f, 0.72f, 0.34f)));
                    const float gain_mul = (sov && sov->has_emissive_gain) ? std::max(0.2f, sov->emissive_gain / 5.0f) : 1.0f;
                    for (const auto& local_c : sm.auto_light_centroids) {
                        if (fill_count >= FrameCBData::kMaxSceneFillLights) break;
                        const glm::vec3 wp = glm::vec3(asset.world_matrix * glm::vec4(local_c, 1.0f));
                        fcb->virtual_fill_position_range[fill_count] = glm::vec4(wp, 48.0f);
                        fcb->virtual_fill_color_intensity[fill_count] = glm::vec4(lcol, lamp_p_gain * gain_mul * asset.light_intensity_scale);
                        ++fill_count;
                    }
                }
            }
        }
        fcb->virtual_fill_info = glm::uvec4(static_cast<uint32_t>(fill_count), 0u, 0u, 0u);
        return alloc.gpu_addr;
    };

    if (cloud_sky_initialized_) {
        TakramSkySnapshot sky;
        sky.camera_position = glm::dvec3(cam_eye);
        sky.sun_world = glm::dvec3(sun_direction);
        sky.wind = sample_environment_wind(*in.env, in.authored_seconds);
        sky.clock = in.now_seconds;
        sky.time = in.authored_seconds;
        sky.altitude_m = in.env->art.cloud_altitude_km * 1000.0;
        sky.exposure = sky_exposure;
        sky.night = night;
        sky.coverage = cloud;
        sky.visible = environment_enabled;
        sky.aurora = in.env->art.aurora;
        sky.painter = painter_mode;
        const auto compose = [&](ID3D12GraphicsCommandList* command, const TakramSkyFace& face) {
            if (!face.snapshot.painter && face.snapshot.night <= 0.0) return false;
            constexpr auto size = TakramCloudCube::kFaceSize;
            const auto face_view = glm::mat4(glm::inverse(face.camera_world));
            const auto face_proj = glm::mat4(glm::inverse(face.inverse_projection));
            const auto eye = glm::vec3(face.camera_world[3]);
            const auto fcb = write_frame_cb(face_view, face_proj, face_proj * face_view, size, size,
                eye, glm::vec4(face.cloud_fade, face.snapshot.exposure, 0.0f, 0.0f),
                0, false, nullptr, false, &face.snapshot);
            command->SetGraphicsRootSignature(pipelines_.main_root_sig.Get());
            command->SetGraphicsRootConstantBufferView(0, fcb);
            command->SetGraphicsRootDescriptorTable(16, galactic_srv);
            command->SetGraphicsRootDescriptorTable(18, face.aerial_and_cloud);
            command->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            command->SetPipelineState(pipelines_.pso_sky_publish_face.Get());
            command->DrawInstanced(3, 1, 0, 0);
            return true;
        };
        TakramSkyViewFrame sky_view;
        sky_view.sky = sky;
        sky_view.camera_world = glm::inverse(glm::dmat4(view));
        sky_view.near_plane = in.camera->near_plane;
        sky_view.far_plane = in.camera->effective_far();
        sky_view.webgl_projection = glm::perspectiveRH_NO(static_cast<double>(in.camera->vertical_fov_radians),
            static_cast<double>(aspect), sky_view.near_plane, sky_view.far_plane);
        sky_view.drawing_width = up_st.render_width;
        sky_view.drawing_height = up_st.render_height;
        sky_view.live = in.timeline_playing;
        sky_view.draw_screen_clouds = in.env->render_mode != 1;
        const auto overlay = [&](ID3D12GraphicsCommandList* command, DynamicUploadArena& upload,
                                 const TakramSkyAerialFrame& frame) {
            return cloud_aurora_.draw(command, upload, frame);
        };
        if (!cloud_view_.update(cmd, arena, sky_view, cloud_sky_, out_error, overlay)) return false;
        if (const auto* polled = cloud_view_.polled_sky()) {
            if (!cloud_sky_.update(cmd, arena, *polled, out_error, compose, overlay)) return false;
        } else if (!sky.visible && !cloud_sky_.update(cmd, arena, sky, out_error, compose, overlay)) return false;
    }
    use_sky_view = environment_enabled && in.env->render_mode != 1 && cloud_view_.ready();
    use_published_sky = environment_enabled && cloud_sky_.ready();
    const auto sky_table = use_published_sky ? cloud_sky_.table() : null_sky_cube_table_.gpu;
    const auto sky_view_table = use_sky_view ? cloud_view_.table() : null_sky_view_table_.gpu;

    if (environment_enabled && atmosphere_luts_.ready()) {
        const std::array key{
            in.look->sun.y > -0.04f ? 1.0f : 0.0f,
            std::round(in.look->hour * 10.0f), std::round(in.look->cloud * 100.0f),
            in.env->art.cloud_altitude_km, in.env->sunlight_scale, static_cast<float>(sky_bits & 7u),
            in.env->art.aurora ? 1.0f : 0.0f, milky_way_ready ? 1.0f : 0.0f, sky_fog,
            cloud_enabled ? 1.0f : 0.0f, use_published_sky ? 1.0f : 0.0f};
        // A lighting change reaches the model atlas again when its complete cube is published.
        // Repeated captures of the same lighting state only animate the visible sky and water.
        const uint64_t published_revision = use_published_sky ? cloud_sky_.lighting_revision() : 0;
        if (!environment_atlas_.ready() || key != environment_lighting_key_
            || published_revision != filtered_sky_lighting_revision_) {
            auto& atlas = environment_atlas_.source_target();
            transition_resource(cmd, atlas.resource.Get(), atlas.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
            cmd->SetGraphicsRootSignature(pipelines_.main_root_sig.Get());
            cmd->SetGraphicsRootDescriptorTable(9, atmosphere_luts_.table());
            cmd->SetGraphicsRootDescriptorTable(16, galactic_srv);
            cmd->SetGraphicsRootDescriptorTable(17, sky_table);
            cmd->SetPipelineState(pipelines_.pso_sky_cube_uv.Get());
            cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            cmd->OMSetRenderTargets(1, &atlas.rtv.cpu, FALSE, nullptr);
            constexpr uint32_t size = SkyReflectionAtlas::kCubeSize;
            for (uint32_t face = 0; face < 6; ++face) {
                const LONG x = static_cast<LONG>((face % 3) * size);
                const LONG y = static_cast<LONG>((face / 3) * size);
                const D3D12_VIEWPORT face_viewport{static_cast<float>(x), static_cast<float>(y), size, size, 0.0f, 1.0f};
                const D3D12_RECT face_rect{x, y, x + static_cast<LONG>(size), y + static_cast<LONG>(size)};
                cmd->RSSetViewports(1, &face_viewport);
                cmd->RSSetScissorRects(1, &face_rect);
                cmd->SetGraphicsRootConstantBufferView(0, write_frame_cb(view, proj, prev_vp, size, size, cam_eye,
                    glm::vec4(0.0f), face));
                cmd->DrawInstanced(3, 1, 0, 0);
            }
            if (!environment_atlas_.filter(cmd)) {
                out_error = "Failed to filter the sky reflection atlas";
                return false;
            }
            environment_lighting_key_ = key;
            filtered_sky_lighting_revision_ = published_revision;
        }
    }

    const D3D12_GPU_VIRTUAL_ADDRESS main_fcb_gpu = write_frame_cb(
        view, proj, prev_vp, up_st.render_width, up_st.render_height, cam_eye,
        glm::vec4(0.0f, water_y, do_planar_refl ? 0.82f : 0.0f, 0.0f), 0, false, nullptr, true);
    if (arena_exhausted || main_fcb_gpu == 0) {
        cmd->Close();
        out_error = "DX12 frame upload arena exhausted while writing FrameCB";
        return false;
    }

    auto upload_array = [&](const void* data, size_t count, size_t elem_size) -> D3D12_GPU_VIRTUAL_ADDRESS {
        const uint64_t raw_bytes = std::max<size_t>(1, count) * elem_size;
        if (raw_bytes > 0x7FFFFFFFull) {
            arena_exhausted = true;
            return 0;
        }
        const uint32_t bytes = static_cast<uint32_t>(raw_bytes);
        const auto a = arena.allocate(bytes, 16);
        if (!a.cpu_ptr) {
            arena_exhausted = true;
            return 0;
        }
        if (data && count > 0) std::memcpy(a.cpu_ptr, data, count * elem_size);
        else std::memset(a.cpu_ptr, 0, bytes);
        return a.gpu_addr;
    };

    /* Uncompacted full lamp table for water particles & volumetric passes (indices stay 1:1 with simulation_->lamps()). */
    const D3D12_GPU_VIRTUAL_ADDRESS lamps_gpu = upload_array(
        in.simulation && !in.simulation->lamps().empty() ? in.simulation->lamps().data() : nullptr,
        lamp_count, sizeof(GpuLampSource));
    /* Spatially sorted, lit-only PBR lamps with adjacent 16-light groups and 64-light blocks. */
    const D3D12_GPU_VIRTUAL_ADDRESS pbr_lamps_gpu = upload_array(
        pbr_lamp_count > 0 ? pbr_lamps_scratch_.data() : nullptr,
        pbr_lamp_count, sizeof(GpuLampSource));
    D3D12_GPU_VIRTUAL_ADDRESS pbr_bounds_gpu = 0;
    if (pbr_lamp_count >= kPbrBoundsMinimumLights) {
        const uint32_t groups = (pbr_lamp_count + kPbrLightsPerGroup - 1) / kPbrLightsPerGroup;
        const uint32_t blocks = pbr_light_block_count(groups);
        const uint32_t grid_rows = pbr_light_grid_rows(groups);
        const auto storage = arena.allocate((groups + blocks + grid_rows) * sizeof(PbrLightBounds), 16);
        if (!storage.cpu_ptr) {
            cmd->Close();
            out_error = "GPU fixture light bounds upload failed";
            return false;
        }
        auto* bounds = static_cast<PbrLightBounds*>(storage.cpu_ptr);
        const std::span<PbrLightBounds> group_bounds(bounds, groups);
        write_pbr_light_bounds(pbr_lamps_scratch_, {}, fixture_policy.source_radius_m,
                               group_bounds, fixture_policy.range_m);
        write_pbr_light_blocks(group_bounds, {bounds + groups, blocks});
        if (grid_rows != 0) write_pbr_light_grid(group_bounds, {bounds + groups + blocks, grid_rows});
        pbr_bounds_gpu = storage.gpu_addr;
    } else {
        const auto empty_bounds = unbounded_pbr_light_bounds();
        pbr_bounds_gpu = upload_array(&empty_bounds, 1, sizeof(PbrLightBounds));
    }
    if (arena_exhausted || lamps_gpu == 0 || pbr_lamps_gpu == 0 || pbr_bounds_gpu == 0) {
        cmd->Close();
        out_error = "DX12 frame upload arena exhausted during lamp upload";
        return false;
    }
    const uint32_t water_count = in.simulation ? static_cast<uint32_t>(in.simulation->water_billboards().size()) : 0u;
    const D3D12_GPU_VIRTUAL_ADDRESS water_gpu = upload_array(
        in.simulation && water_count > 0 ? in.simulation->water_billboards().data() : nullptr,
        water_count, sizeof(GpuWaterBillboard));
    mark_render_stage(in.stage_timing, RenderStage::LightingAndAtmosphere);
    const auto* droplet_frame = in.simulation ? &in.simulation->water_particles() : nullptr;
    D3D12_GPU_VIRTUAL_ADDRESS droplets_gpu = 0;
    bool can_compact_droplets = false;
    if (droplet_frame && !droplet_frame->draws.empty()) {
        const auto size = static_cast<uint32_t>(droplet_frame->records.size() * sizeof(glm::vec4));
        const auto allocation = arena.allocate(size, 16);
        if (!allocation.cpu_ptr) {
            out_error = "GPU fountain launch-history upload failed";
            return false;
        }
        std::memcpy(allocation.cpu_ptr, droplet_frame->records.data(), size);
        droplets_gpu = allocation.gpu_addr;
        can_compact_droplets = droplet_frame->submitted > 0 &&
            pipelines_.water_cull_root_sig && pipelines_.pso_water_particles_reset &&
            pipelines_.pso_water_particles_cull && pipelines_.pso_water_particles_compact &&
            pipelines_.pso_water_particles_compact_refl &&
            ensure_water_compact_buffers(static_cast<uint32_t>(droplet_frame->submitted));
    }
    const uint32_t fx_count = in.simulation ? static_cast<uint32_t>(in.simulation->fx_particles().size()) : 0u;
    const D3D12_GPU_VIRTUAL_ADDRESS fx_gpu = upload_array(
        in.simulation && fx_count > 0 ? in.simulation->fx_particles().data() : nullptr,
        fx_count, sizeof(GpuFxParticle));
    D3D12_GPU_VIRTUAL_ADDRESS drone_led_gpu = 0;
    uint32_t drone_led_count = 0;
    if (has_drone_led) {
        // Point 3: Luminous HDR LED Point-Light Swarm Core is ALWAYS the visual hero at every distance!
        drone_led_count = static_cast<uint32_t>(in.drone_led_points.size());
        drone_led_gpu = upload_array(in.drone_led_points.data(), in.drone_led_points.size(), sizeof(GpuFxParticle));
        if (drone_led_gpu == 0) {
            cmd->Close();
            out_error = "DX12 frame upload arena exhausted during drone LED upload";
            return false;
        }
    }
    D3D12_GPU_VIRTUAL_ADDRESS drone_mesh_gpu = 0;
    uint32_t drone_mesh_count = 0;
    if (has_drone_mesh && drone_airframe_mesh_.index_count > 0) {
        // Hide chunky glowing rotor discs: only a tiny (<0.08m) dark unlit micro-body within <4m close-up.
        std::vector<GpuPbrInstance> drone_insts;
        drone_insts.reserve(in.drone_airframes.size());
        for (const auto& da : in.drone_airframes) {
            const glm::vec3 dpos(da.world[3]);
            const glm::vec3 dv = dpos - cam_eye;
            if (glm::dot(dv, dv) > 4.0f * 4.0f) continue;
            GpuPbrInstance gi{};
            gi.world = da.world * glm::scale(glm::mat4(1.0f), glm::vec3(0.14f));
            gi.prev_world = da.prev_world * glm::scale(glm::mat4(1.0f), glm::vec3(0.14f));
            gi.emissive_rgba = glm::vec4(0.0f, 0.0f, 0.0f, 0.0f);
            gi.tint_flags = glm::vec4(0.06f, 0.07f, 0.09f, 0.0f);
            gi.airburst_stub_max_radius = glm::vec4(0.0f, 0.0f, 0.0f, da.water_reflection ? -10.0f : -11.0f);
            drone_insts.push_back(gi);
        }
        if (!drone_insts.empty()) {
            drone_mesh_count = static_cast<uint32_t>(drone_insts.size());
            drone_mesh_gpu = upload_array(drone_insts.data(), drone_insts.size(), sizeof(GpuPbrInstance));
        }
    }
    const D3D12_GPU_VIRTUAL_ADDRESS firework_smoke_gpu = has_firework_smoke
        ? upload_array(in.firework_smoke.data(), in.firework_smoke.size(), sizeof(VisualFireworkSmoke))
        : 0;
    const D3D12_GPU_VIRTUAL_ADDRESS firework_gpu = has_firework_hdr
        ? upload_array(in.firework_points.data(), in.firework_points.size(), sizeof(VisualFxParticle))
        : 0;
    const D3D12_GPU_VIRTUAL_ADDRESS laser_gpu = has_laser_seg
        ? upload_array(in.laser_segments.data(), in.laser_segments.size(), sizeof(VisualFxParticle))
        : 0;
    D3D12_GPU_VIRTUAL_ADDRESS laser_fan_gpu = 0;
    uint32_t laser_fan_count = 0;
    if (has_laser_fan) {
        std::vector<GpuWaterBillboard> fans;
        fans.reserve(in.visual_scene->laser_fans.size() * 2u);
        for (const auto& f : in.visual_scene->laser_fans) {
            GpuWaterBillboard b0{};
            b0.head_size = glm::vec4(f.p1, f.beam_haze);
            b0.tail_alpha = glm::vec4(f.p0, f.alpha);
            b0.color_style = glm::vec4(f.color, f.water_reflection ? 1.0f : 0.0f);
            b0.velocity_and_crown = glm::vec4(f.origin, 1.0f);
            fans.push_back(b0);
            GpuWaterBillboard b1{};
            b1.head_size = glm::vec4(f.color_end, f.has_color_end ? 1.0f : 0.0f);
            b1.tail_alpha = glm::vec4(f.beam_divergence_mrad * 0.001f, f.aperture_flare, 0.0f, 0.0f);
            fans.push_back(b1);
        }
        laser_fan_count = static_cast<uint32_t>(in.visual_scene->laser_fans.size());
        laser_fan_gpu = upload_array(fans.data(), fans.size(), sizeof(GpuWaterBillboard));
    }
    D3D12_GPU_VIRTUAL_ADDRESS laser_ap_gpu = 0;
    uint32_t laser_ap_count = 0;
    if (has_laser_ap) {
        std::vector<GpuWaterBillboard> aps;
        aps.reserve(in.laser_apertures.size());
        for (const auto& ap : in.laser_apertures) {
            GpuWaterBillboard b{};
            b.head_size = glm::vec4(ap.origin, ap.size);
            b.tail_alpha = glm::vec4(0.0f, 0.0f, 0.0f, ap.alpha);
            b.color_style = glm::vec4(ap.color, ap.water_reflection ? 1.0f : 0.0f);
            aps.push_back(b);
        }
        laser_ap_count = static_cast<uint32_t>(aps.size());
        laser_ap_gpu = upload_array(aps.data(), aps.size(), sizeof(GpuWaterBillboard));
    }
    D3D12_GPU_VIRTUAL_ADDRESS laser_surf_gpu = 0;
    uint32_t laser_surf_count = 0;
    if (has_laser_surf) {
        std::vector<GpuLampSource> sbuf;
        sbuf.reserve(in.laser_surface_rays.size() * 2u);
        for (const auto& sr : in.laser_surface_rays) {
            GpuLampSource l0{};
            l0.pos_radius = glm::vec4(sr.origin, sr.beam_width);
            l0.dir_flags = glm::vec4(sr.p0, sr.alpha);
            l0.color_intensity = glm::vec4(sr.color0, 1.0f);
            l0.cone_range = glm::vec4(sr.p1, sr.divergence_rad);
            sbuf.push_back(l0);
            GpuLampSource l1{};
            l1.pos_radius = glm::vec4(sr.color1, sr.has_color_end ? 1.0f : 0.0f);
            sbuf.push_back(l1);
        }
        laser_surf_count = static_cast<uint32_t>(in.laser_surface_rays.size());
        laser_surf_gpu = upload_array(sbuf.data(), sbuf.size(), sizeof(GpuLampSource));
    }

    auto resolve_tex_srv = [&](uint32_t tex_id, D3D12_GPU_DESCRIPTOR_HANDLE fallback) {
        if (tex_id == 0u) return fallback;
        const auto it = uploaded_textures_.find(tex_id);
        return it != uploaded_textures_.end() ? it->second.srv.gpu : fallback;
    };
    if (has_any_water) {
        if (!ocean_spectrum_.update(cmd, arena, water_time, in.env->wind_xz.x, in.env->wind_xz.y, out_error)) return false;
        ocean_spectrum_.prepare_foam(cmd);
    }

    const double media_clock = in.video_show_seconds >= 0.0 ? in.video_show_seconds : std::max(0.0, in.authored_seconds);
    const bool sync_video_wait = in.is_offline_export || !in.live_mode;
    std::vector<std::string> wanted_video_paths;
    std::unordered_map<std::string, D3D12_GPU_DESCRIPTOR_HANDLE> frame_video_srvs;
    auto collect_payload_paths = [&](const VideoTexturePayload& payload) {
        if (!payload.video_path.empty()) wanted_video_paths.push_back(payload.video_path);
        for (const auto& clip : payload.clips) {
            if (!clip.local_path.empty()) wanted_video_paths.push_back(clip.local_path);
        }
    };
    bool imag_requested = false;
    auto acquire_video_srv = [&](const VideoTexturePayload& payload, D3D12_GPU_DESCRIPTOR_HANDLE fallback,
                                 bool* out_stream_active = nullptr) -> D3D12_GPU_DESCRIPTOR_HANDLE {
        double local_sec = 0.0;
        const std::string path = resolve_video_path_for_time(payload, media_clock, &local_sec);
        if (path == "__live_camera__" || path == "live_camera") {
            imag_requested = true;
            if (!imag_color_.resource) {
                const float zero4[4] = {0.0f, 0.0f, 0.0f, 1.0f};
                if (create_render_target_2d(dev_, 960u, 540u, DXGI_FORMAT_R16G16B16A16_FLOAT, false, imag_color_, zero4)) {
                    transition_resource(cmd, imag_color_.resource.Get(), imag_color_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
                    cmd->ClearRenderTargetView(imag_color_.rtv.cpu, zero4, 0, nullptr);
                    transition_resource(cmd, imag_color_.resource.Get(), imag_color_.state,
                                        D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
                }
            }
            if (imag_color_.resource && !imag_depth_.resource) {
                create_depth_target_2d(dev_, 960u, 540u, imag_depth_);
            }
            if (imag_color_.resource && imag_depth_.resource) {
                if (out_stream_active) *out_stream_active = true;
                return imag_color_.srv.gpu;
            }
            if (out_stream_active) *out_stream_active = false;
            return default_black_tex_.srv.gpu;
        }
        if (!path.empty()) {
            const std::string cache_key = path + "#" + std::to_string(std::llround(local_sec * 1000.0));
            if (auto cit = frame_video_srvs.find(cache_key); cit != frame_video_srvs.end()) {
                if (out_stream_active) *out_stream_active = true;
                return cit->second;
            }
            if (auto* player = video_media_.obtain_stream(path, payload.loop, payload.playback_rate)) {
                if (auto frame = player->acquire_frame(local_sec, sync_video_wait, 600)) {
                    player->ensure_srv_and_transition(cmd, *frame, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
                    const D3D12_GPU_DESCRIPTOR_HANDLE srv = frame->srv;
                    if (srv.ptr != 0) {
                        video_lease_guard.leases.push_back(std::move(*frame));
                        frame_video_srvs.emplace(cache_key, srv);
                        if (out_stream_active) *out_stream_active = true;
                        return srv;
                    }
                }
            }
            if (out_stream_active) *out_stream_active = payload.gpu_tex_id != 0;
            return resolve_tex_srv(payload.gpu_tex_id, default_black_tex_.srv.gpu);
        }
        if (!payload.clips.empty()) {
            if (out_stream_active) *out_stream_active = payload.gpu_tex_id != 0;
            return resolve_tex_srv(payload.gpu_tex_id, fallback);
        }
        if (out_stream_active) *out_stream_active = true;
        return resolve_tex_srv(payload.gpu_tex_id, fallback);
    };

    std::array<const VideoProjectorRenderable*, 4> active_projectors{};
    uint32_t active_proj_count = 0;
    std::array<D3D12_GPU_DESCRIPTOR_HANDLE, 4> main_proj_video_srvs{
        default_black_tex_.srv.gpu, default_black_tex_.srv.gpu,
        default_black_tex_.srv.gpu, default_black_tex_.srv.gpu};
    std::array<D3D12_GPU_DESCRIPTOR_HANDLE, 4> main_proj_depth_srvs{
        null_projector_depth_.gpu, null_projector_depth_.gpu,
        null_projector_depth_.gpu, null_projector_depth_.gpu};
    VideoProjectorCBData base_proj_cb{};

    uint32_t proj_target_mask = 0u;
    uint32_t proj_ws_slot_mask = 0u;
    uint32_t proj_mirror_ws_slot_mask = 0u;
    uint32_t proj_mdl_slot_mask = 0u;
    if (!is_cad && in.visual_scene && in.categories.projectors) {
        for (const auto& proj : in.visual_scene->projectors) {
            collect_payload_paths(proj.texture);
            if (!proj.params.ready || active_proj_count >= 4u) continue;
            bool stream_ready = false;
            const auto vsrv = acquire_video_srv(proj.texture, default_white_tex_.srv.gpu, &stream_ready);
            if (!stream_ready) continue;
            const uint32_t slot = active_proj_count++;
            active_projectors[slot] = &proj;
            const auto& p = proj.params;
            if (p.allow_waterscreen) {
                proj_target_mask |= 1u;
                proj_ws_slot_mask |= (1u << slot);
                if (p.water_reflection) proj_mirror_ws_slot_mask |= (1u << slot);
            }
            if (p.allow_models) { proj_target_mask |= 2u; proj_mdl_slot_mask |= (1u << slot); }
            if (p.allow_ground) proj_target_mask |= 4u;
            auto& gs = base_proj_cb.slots[slot];
            gs.world_to_clip = p.world_to_clip;
            const bool flat_source = is_flat_video_texture(proj.texture);
            const float source_mode = flat_source ? 2.0f : 1.0f;
            gs.params = glm::vec4(p.depth_bias, p.brightness, source_mode, p.alpha_key ? 1.0f : 0.0f);
            gs.flags = glm::vec4(
                p.allow_waterscreen ? 1.0f : 0.0f,
                p.allow_models ? 1.0f : 0.0f,
                p.allow_ground ? 1.0f : 0.0f,
                p.water_reflection ? 1.0f : 0.0f);
            gs.chroma = glm::vec4(p.chroma_key_linear, p.chroma_tolerance);
            gs.optics_a = glm::vec4(
                p.waterscreen_mask ? 1.0f : 0.0f,
                p.mask_edge,
                p.keystone_h,
                p.keystone_v);
            gs.optics_b = glm::vec4(p.soft_edge_l, p.soft_edge_r, p.soft_edge_t, p.soft_edge_b);
            gs.optics_c = glm::vec4(
                std::clamp(p.lumens / 25000.0f, 0.02f, 8.0f),
                std::clamp(p.soft_edge_gamma, 0.5f, 4.0f),
                std::max(0.5f, p.focus_distance),
                std::clamp(p.defocus_blur, 0.0f, 1.0f));
            gs.optics_d = glm::vec4(proj.position, std::clamp(p.beam_haze, 0.0f, 2.0f));
            gs.warp0 = flat_source ? linear_solid_projector_color(proj.texture.rgba8)
                : glm::vec4(p.warp_corners[0], p.warp_corners[1], p.warp_corners[2], p.warp_corners[3]);
            gs.warp1 = glm::vec4(p.warp_corners[4], p.warp_corners[5], p.warp_corners[6], p.warp_corners[7]);
            main_proj_video_srvs[slot] = vsrv;
            main_proj_depth_srvs[slot] = projector_depths_[slot].srv.gpu;
        }
    }
    const uint32_t proj_water_slots = proj_ws_slot_mask | (proj_mirror_ws_slot_mask << 4u);
    base_proj_cb.header = glm::uvec4(active_proj_count, proj_water_slots, proj_target_mask, proj_mdl_slot_mask);
    D3D12_GPU_VIRTUAL_ADDRESS proj_beam_gpu = 0;
    uint32_t proj_beam_slots = 0;
    bool mirror_has_projector_beams = false;
    if (active_proj_count > 0u) {
        std::array<GpuWaterBillboard, 4> beam_recs{};
        bool any_haze = false;
        for (uint32_t slot = 0; slot < active_proj_count; ++slot) {
            const auto& proj = *active_projectors[slot];
            if (proj.params.beam_haze > 0.001f) any_haze = true;
            mirror_has_projector_beams |= proj.params.water_reflection;
            glm::mat4 m(1.0f);
            m = glm::rotate(m, glm::radians(proj.rotation_deg.y), glm::vec3(0.0f, 1.0f, 0.0f));
            m = glm::rotate(m, glm::radians(proj.rotation_deg.x), glm::vec3(1.0f, 0.0f, 0.0f));
            m = glm::rotate(m, glm::radians(proj.rotation_deg.z), glm::vec3(0.0f, 0.0f, 1.0f));
            const glm::vec3 right = glm::vec3(m[0]);
            const glm::vec3 up = glm::vec3(m[1]);
            const glm::vec3 fwd = -glm::vec3(m[2]);
            const float tan_y = std::tan(0.5f * glm::radians(proj.fov_deg));
            const float tan_x = tan_y * proj.aspect;
            beam_recs[slot].head_size = glm::vec4(fwd, proj.throw_distance);
            beam_recs[slot].tail_alpha = glm::vec4(right, tan_x);
            beam_recs[slot].color_style = glm::vec4(up, proj.params.water_reflection ? 1.0f : 0.0f);
            beam_recs[slot].velocity_and_crown = glm::vec4(0.35f, tan_y, proj.params.lens_shift_h, proj.params.lens_shift_v);
        }
        if (any_haze) {
            proj_beam_slots = active_proj_count;
            proj_beam_gpu = upload_array(beam_recs.data(), proj_beam_slots, sizeof(GpuWaterBillboard));
        }
    }

    std::vector<D3D12_GPU_DESCRIPTOR_HANDLE> wall_video_srvs;
    if (!is_cad && in.visual_scene && !in.visual_scene->walls.empty()) {
        wall_video_srvs.reserve(in.visual_scene->walls.size());
        for (const auto& wall : in.visual_scene->walls) {
            collect_payload_paths(wall.texture);
            wall_video_srvs.push_back(acquire_video_srv(wall.texture, default_white_tex_.srv.gpu));
        }
    }
    video_media_.retire_unused_except(wanted_video_paths);

    auto write_proj_cb = [&](const VideoProjectorCBData& cb) -> D3D12_GPU_VIRTUAL_ADDRESS {
        const auto alloc = arena.allocate(sizeof(VideoProjectorCBData), 256);
        if (!alloc.cpu_ptr) {
            arena_exhausted = true;
            return 0;
        }
        std::memcpy(alloc.cpu_ptr, &cb, sizeof(VideoProjectorCBData));
        return alloc.gpu_addr;
    };
    const D3D12_GPU_VIRTUAL_ADDRESS main_proj_cb_gpu = write_proj_cb(base_proj_cb);
    const uint32_t gas_fx_count = in.simulation ? in.simulation->gas_fx_count() : 0u;
    const uint32_t gas_fx_offset = in.simulation ? in.simulation->gas_fx_offset() : 0u;

    /* Gather PBR Draw Batches with Conservative 6-Plane Frustum Culling + True GPU Instancing + Front-to-Back Sorting!
       FINAL-BUG-04 & 05a FIX:
       - Main pass culls against main camera frustum (+1.0m..1.5m safety margin).
       - Shadow pass (only when shadow_dirty is true!) culls independently against the LIGHT orthographic frustum
         so rotating the camera or off-screen tall casters NEVER drop shadows! */
    uint32_t reduced_fixture_groups = 0;
    uint64_t saved_fixture_triangles = 0;
    auto gather_pbr_batches = [&](
        const Frustum& cull_frustum,
        bool for_shadow,
        FixtureLodPass lod_pass,
        std::vector<DrawBatch>& out_batches,
        std::unordered_map<uint64_t, std::vector<GpuPbrInstance>>& mesh_instances,
        std::unordered_map<uint64_t, float>* batch_min_dist,
        std::vector<GpuPbrInstance>& fallback_nozzles,
        std::vector<GpuPbrInstance>& fallback_lamps,
        uint32_t* out_vis,
        uint32_t* out_culled) {
        out_batches.clear();
        for (auto& [_, vec] : mesh_instances) vec.clear();
        if (batch_min_dist) batch_min_dist->clear();
        fallback_nozzles.clear();
        fallback_lamps.clear();

        uint32_t vis_cnt = 0;
        uint32_t culled_cnt = 0;
        float fallback_nozzle_min_d2 = 1e30f;
        float fallback_lamp_min_d2 = 1e30f;

        struct BatchMeta {
            bool is_scene_asset = false;
            bool double_sided = false;
            SceneAlphaMode alpha_mode = SceneAlphaMode::Opaque;
            uint32_t normal_tex_id = 0;
            uint32_t orm_tex_id = 0;
            glm::vec2 orm_factors{};
            D3D12_GPU_VIRTUAL_ADDRESS dynamic_vb_gpu = 0;
            uint32_t dynamic_vertex_count = 0;
        };
        std::unordered_map<uint64_t, BatchMeta> batch_meta;
        auto push_batch_instance = [&](uint32_t mesh_id, uint32_t tex_id, const GpuPbrInstance& gi, const glm::vec3& pos) {
            const uint64_t key = pack_batch_key(mesh_id, for_shadow ? 0u : tex_id);
            mesh_instances[key].push_back(gi);
            if (batch_min_dist) {
                const glm::vec3 dv = pos - cam_eye;
                const float d2 = glm::dot(dv, dv);
                auto it = batch_min_dist->find(key);
                if (it == batch_min_dist->end() || d2 < it->second) (*batch_min_dist)[key] = d2;
            }
            return key;
        };

        const bool collect_blueprint = !for_shadow && lod_pass == FixtureLodPass::Main &&
            !in.live_mode && !in.is_offline_export && in.overlays.show_overlays && in.overlays.show_selection_outline;
        if (collect_blueprint) {
            blueprint_batches_scratch_.clear();
            for (auto& [_, vec] : blueprint_instances_scratch_) vec.clear();
            blueprint_fallback_nozzles_scratch_.clear();
            blueprint_fallback_lamps_scratch_.clear();
        }
        auto push_blueprint_instance = [&](uint32_t mesh_id, const GpuPbrInstance& gi_in, float bp_mode) {
            GpuPbrInstance bgi = gi_in;
            bgi.tint_flags.w = bp_mode;
            blueprint_instances_scratch_[pack_batch_key(mesh_id, 0u)].push_back(bgi);
        };

        const auto gather_fixtures = [&](const RigState& rig, const DeviceModelLibrary* models, bool draft) {
            const bool has_isolate = in.isolated_ids && !in.isolated_ids->empty();
            for (size_t fi = 0; fi < rig.fixtures.size(); ++fi) {
                const auto& f = rig.fixtures[fi];
                if (!draft && in.point_layout_models && in.point_layout_models->replaced_fixture_ids.contains(f.id)) {
                    continue;
                }
                if (has_isolate && in.isolated_ids->count(f.id) == 0) {
                    ++culled_cnt;
                    continue;
                }
                const bool is_sel = !draft && !for_shadow && in.selected_ids && in.selected_ids->count(f.id) > 0;
                const bool is_pre = !draft && !for_shadow && in.preview_selected_ids && in.preview_selected_ids->count(f.id) > 0;
                const bool is_hov = !draft && !for_shadow && !in.hovered_fixture_id.empty() && in.hovered_fixture_id == f.id;
                const float bp_mode = is_pre
                    ? (in.preview_modifier_mode == 1 ? 3.0f : 2.0f)
                    : (is_sel ? 1.0f : (is_hov ? 4.0f : 0.0f));
                const bool replace_with_blueprint = collect_blueprint && (is_sel || is_pre);
                if (models && f.model_instance_index >= 0 &&
                    static_cast<size_t>(f.model_instance_index) < models->instances().size()) {
                    const auto& mi = models->instances()[static_cast<size_t>(f.model_instance_index)];
                    if (mi.asset && mi.asset->loaded) {
                        AABB safe_box = mi.world_bounds;
                        if (safe_box.valid()) {
                            safe_box.min_pt -= glm::vec3(1.0f);
                            safe_box.max_pt += glm::vec3(1.0f);
                        }
                        if (!cull_frustum.intersects_aabb(safe_box)) {
                            ++culled_cnt;
                            continue;
                        }
                        ++vis_cnt;
                        const auto& cap = mi.asset->airburst_cap;
                        const bool draw_cap = !for_shadow && !in.is_offline_export && cap.valid && f.water_spec.role == "airburst";
                        for (const auto& grp : mi.asset->groups) {
                            const bool optical = grp.lamp_index >= 0;
                            if (grp.gpu_mesh_id == 0 || (for_shadow && (optical || !mi.asset->casts_shadow))) continue;
                            auto nit = mi.asset->node_id_to_topo.find(grp.node_id);
                            GpuPbrInstance gi;
                            gi.world = (nit != mi.asset->node_id_to_topo.end()) ? mi.curr_node_worlds[nit->second] : mi.base_matrix;
                            gi.prev_world = (nit != mi.asset->node_id_to_topo.end()) ? mi.prev_node_worlds[nit->second] : mi.base_matrix;
                            if (draw_cap && !optical && std::find(cap.cut_groups.begin(), cap.cut_groups.end(), grp.node_id) != cap.cut_groups.end()) {
                                gi.airburst_stub_min_split = glm::vec4(cap.stub.valid() ? cap.stub.min_pt : glm::vec3(0.0f), cap.split_y);
                                gi.airburst_stub_max_radius = glm::vec4(cap.stub.valid() ? cap.stub.max_pt : glm::vec3(0.0f), cap.clip_reach);
                            }
                            if (optical) {
                                const size_t li = static_cast<size_t>(grp.lamp_index);
                                const glm::vec3 rgb = mi.lamp_color(rig, li) * 2.2f;
                                gi.tint_flags = glm::vec4(rgb, 0.0f);
                                gi.emissive_rgba = glm::vec4(rgb, mi.display_leds_only ? -1.8f * 1.1f : 1.8f);
                                if (mi.display_leds_only) {
                                    const glm::vec3 center = (grp.local_bounds.max_pt + grp.local_bounds.min_pt) * 0.5f;
                                    glm::mat4 lens = glm::scale(glm::mat4(1.0f), glm::vec3(1.1f));
                                    lens[3] = glm::vec4(center * (1.0f - 1.1f), 1.0f);
                                    gi.world *= lens;
                                    gi.prev_world *= lens;
                                }
                            }
                            uint32_t mesh_id = grp.gpu_mesh_id;
                            if (!grp.lod_levels.empty()) {
                                const auto pass_index = static_cast<size_t>(lod_pass);
                                size_t initial_level = 0;
                                const auto key = pack_batch_key(mesh_id, static_cast<uint32_t>(fi));
                                auto& previous = draft ? initial_level : fixture_lod_levels_[pass_index][key];
                                const auto level = choose_fixture_lod(grp, gi.world, views_by_pass[pass_index], previous);
                                const bool main_draw = !draft && !for_shadow && lod_pass == FixtureLodPass::Main;
                                if (main_draw && previous != level) meshes_synced_dirty_ = true;
                                previous = level;
                                if (level != 0) {
                                    const auto& option = grp.lod_levels[level - 1];
                                    mesh_id = option.gpu_mesh_id;
                                    if (main_draw) {
                                        ++reduced_fixture_groups;
                                        saved_fixture_triangles += (grp.indices.size() - option.indices.size()) / 3;
                                    }
                                }
                            }
                            if (collect_blueprint && bp_mode > 0.5f) {
                                push_blueprint_instance(mesh_id, gi, bp_mode);
                            }
                            if (!replace_with_blueprint) {
                                push_batch_instance(mesh_id, 0u, gi, glm::vec3(gi.world[3]));
                            }
                        }

                        if (draw_cap) {
                            const float cap_open = draft ? 0.0f : in.screensaver ? in.screensaver->cap_open(fi) :
                                (in.simulation ? in.simulation->airburst_cap_open_for_fixture(fi) : 0.0f);
                            const float s = cap_open * cap_open * cap_open * (cap_open * (cap_open * 6.0f - 15.0f) + 10.0f);
                            const glm::vec3 pin = cap.pin_bind;
                            const glm::mat4 hinge = glm::translate(glm::mat4(1.0f), pin) *
                                                    glm::rotate(glm::mat4(1.0f), -s * kPi, cap.axis_bind) *
                                                    glm::translate(glm::mat4(1.0f), -pin);
                            const auto opened = mi.base_matrix * hinge;
                            for (const auto& part : cap.parts) {
                                if (part.gpu_mesh_id == 0) continue;
                                GpuPbrInstance cap_gi;
                                cap_gi.world = part.moving ? opened : mi.base_matrix;
                                cap_gi.prev_world = cap_gi.world;
                                cap_gi.airburst_stub_min_split.w = cap.split_y;
                                cap_gi.airburst_stub_max_radius.w = part.unlit ? -1.0f : part.clip_below_split ? -3.0f : -2.0f;
                                if (collect_blueprint && bp_mode > 0.5f) {
                                    push_blueprint_instance(part.gpu_mesh_id, cap_gi, bp_mode);
                                }
                                if (!replace_with_blueprint) {
                                    push_batch_instance(part.gpu_mesh_id, 0u, cap_gi, glm::vec3(cap_gi.world[3]));
                                }
                            }
                        }
                        continue;
                    }
                }

                /* Fallback procedural fixture body/lamp with conservative sphere frustum culling */
                // Hide unmodeled overhead water-curtain emitter cylinders ("水帘泵") unless selected/CAD so they never draw a floating silver wire across the sky!
                if (f.water_spec.valid && f.water_spec.role == "curtain" && !is_sel && !is_pre && !is_cad) {
                    continue;
                }
                const glm::vec3 eff_anchor = f.effective_anchor();
                if (!cull_frustum.intersects_sphere(eff_anchor, 1.5f)) {
                    ++culled_cnt;
                    continue;
                }
                ++vis_cnt;
                const glm::mat4 w = glm::translate(glm::mat4(1.0f), eff_anchor + glm::vec3(0.0f, f.lift, 0.0f)) * f.effective_mount();
                GpuPbrInstance gi;
                gi.world = w;
                gi.prev_world = w;
                gi.emissive_rgba = (!draft && !for_shadow && f.has_light)
                    ? glm::vec4(f.rgb, f.light * 2.0f) : glm::vec4(0.0f);
                gi.tint_flags = glm::vec4(1.0f, 1.0f, 1.0f, (!collect_blueprint && is_sel) ? 1.0f : 0.0f);
                const glm::vec3 dv = eff_anchor - cam_eye;
                const float d2 = glm::dot(dv, dv);
                if (f.water_spec.valid) {
                    if (collect_blueprint && bp_mode > 0.5f) {
                        GpuPbrInstance bgi = gi; bgi.tint_flags.w = bp_mode;
                        blueprint_fallback_nozzles_scratch_.push_back(bgi);
                    }
                    if (!replace_with_blueprint) {
                        fallback_nozzles.push_back(gi);
                        fallback_nozzle_min_d2 = std::min(fallback_nozzle_min_d2, d2);
                    }
                } else {
                    if (collect_blueprint && bp_mode > 0.5f) {
                        GpuPbrInstance bgi = gi; bgi.tint_flags.w = bp_mode;
                        blueprint_fallback_lamps_scratch_.push_back(bgi);
                    }
                    if (!replace_with_blueprint) {
                        fallback_lamps.push_back(gi);
                        fallback_lamp_min_d2 = std::min(fallback_lamp_min_d2, d2);
                    }
                }
            }
        };
        if (in.categories.lights) {
            if (in.rig) gather_fixtures(*in.rig, in.models, false);
            if (in.point_layout_models) {
                const auto& draft = *in.point_layout_models;
                gather_fixtures(draft.rig, &draft.models, true);
            }
        }

        // The placement preview uses the authored model in the main view only.
        if (!for_shadow && lod_pass == FixtureLodPass::Main && in.library_ghost) {
            for (const auto& model : in.library_ghost->instances()) {
                if (!model.asset || !cull_frustum.intersects_aabb(model.world_bounds)) continue;
                for (const auto& group : model.asset->groups) {
                    if (!group.gpu_mesh_id) continue;
                    const auto node = model.asset->node_id_to_topo.find(group.node_id);
                    GpuPbrInstance preview;
                    preview.world = node == model.asset->node_id_to_topo.end() ? model.base_matrix : model.curr_node_worlds[node->second];
                    preview.prev_world = preview.world;
                    preview.tint_flags.w = 0.0f;
                    push_batch_instance(group.gpu_mesh_id, 0u, preview, glm::vec3(preview.world[3]));
                }
            }
        }

        /* Imported glTF / GLB / FBX / OBJ scene assets: frustum-culled + textured GPU-instanced submeshes! */
        const auto add_scene_batches = [&](const SceneAssetManager* assets) {
            if (!assets || !in.categories.models) return;
            const bool orbit_view = in.orbit_preview && assets == in.scene_assets &&
                                    !for_shadow && lod_pass == FixtureLodPass::Main;
            glm::vec3 orbit_key(0.0f);
            if (orbit_view) {
                proxy_instances_scratch_.clear();
                if (painter_mode) {
                    // Match the 21:45, -0.4541 rad preview key in camera space.
                    // Keep the sky and temporal history independent of this turn.
                    const float yaw = in.camera->yaw_radians;
                    const glm::vec3 right(std::cos(yaw), 0.0f, -std::sin(yaw));
                    const glm::vec3 up(0.0f, 1.0f, 0.0f);
                    orbit_key = right * 0.878f + up * 0.357f + glm::cross(right, up) * 0.319f;
                }
            }
            for (const auto& [id, asset] : assets->entries()) {
                if (!asset.visible || !asset.loaded || !asset.geometry) continue;
                AABB safe_box = asset.world_bounds;
                if (safe_box.valid()) {
                    safe_box.min_pt -= glm::vec3(1.5f);
                    safe_box.max_pt += glm::vec3(1.5f);
                }
                if (!cull_frustum.intersects_aabb(safe_box)) {
                    ++culled_cnt;
                    continue;
                }
                ++vis_cnt;
                GpuPbrInstance gi;
                gi.world = asset.world_matrix;
                gi.prev_world = asset.prev_world_matrix;
                const float orbit_tag = orbit_view && asset.locked && asset.format == "glb"
                    ? orbit_planet_tag(id, asset.local_path) : 0.0f;
                const glm::vec3 orbit_sun = orbit_tag < 0.0f && !painter_mode
                    ? glm::normalize(glm::mat3(asset.world_matrix) * glm::vec3(-0.82f, 0.51f, 0.31f))
                    : orbit_key;
                bool has_atmosphere = false;
                const glm::vec3 center = asset.world_bounds.valid() ? asset.world_bounds.center() : asset.position;
                const bool has_dynamic = !asset.animated_submeshes.empty();
                const auto& submeshes = asset.render_submeshes();
                for (size_t sm_idx = 0; sm_idx < submeshes.size(); ++sm_idx) {
                    const auto& sm = submeshes[sm_idx];
                    const auto* sov = asset.find_surface_override(sm);
                    if (sov && sov->has_visible && !sov->visible) continue;
                    const uint32_t static_gpu_mesh_id = (sm_idx < asset.geometry->submeshes.size())
                        ? asset.geometry->submeshes[sm_idx].gpu_mesh_id
                        : sm.gpu_mesh_id;
                    if (static_gpu_mesh_id == 0) continue;
                    const SurfaceSemantic eff_sem = (sov && sov->has_semantic) ? sov->semantic : sm.semantic;
                    const auto texture_id = [&](int index) -> uint32_t {
                        if (for_shadow || index < 0 || static_cast<size_t>(index) >= asset.geometry->textures.size())
                            return 0u;
                        return asset.geometry->textures[static_cast<size_t>(index)].gpu_tex_id;
                    };
                    const uint32_t tex_id = texture_id(sm.texture_index);
                    const uint32_t norm_tex_id = texture_id(sm.normal_texture_index);
                    glm::vec3 eff_emissive = sm.emissive_radiance;
                    if (eff_sem == SurfaceSemantic::Lamp) {
                        const glm::vec3 base_c = (sov && sov->has_emissive_color) ? sov->emissive_color
                            : (glm::max(eff_emissive.r, glm::max(eff_emissive.g, eff_emissive.b)) > 0.05f
                                ? eff_emissive
                                : ((sm.base_color_hint.b > sm.base_color_hint.r * 1.25f)
                                    ? glm::vec3(0.45f, 0.88f, 1.0f) : glm::vec3(1.0f, 0.74f, 0.34f)));
                        const float gain = (sov && sov->has_emissive_gain) ? sov->emissive_gain
                            : (night > 0.3f ? 7.2f : (golden > 0.12f ? 5.2f : 3.6f));
                        eff_emissive = base_c * gain;
                    } else if (eff_sem == SurfaceSemantic::Window) {
                        const glm::vec3 base_c = (sov && sov->has_emissive_color) ? sov->emissive_color
                            : (glm::max(eff_emissive.r, glm::max(eff_emissive.g, eff_emissive.b)) > 0.05f
                                ? eff_emissive : glm::vec3(1.0f, 0.70f, 0.28f));
                        const float gain = (sov && sov->has_emissive_gain) ? sov->emissive_gain
                            : (night > 0.3f ? 6.4f : (golden > 0.12f ? 4.2f : 1.55f));
                        eff_emissive = base_c * gain;
                    } else if (sov && (sov->has_emissive_gain || sov->has_emissive_color)) {
                        const glm::vec3 base_c = sov->has_emissive_color ? sov->emissive_color : glm::max(eff_emissive, glm::vec3(1.0f));
                        eff_emissive = base_c * (sov->has_emissive_gain ? sov->emissive_gain : 1.0f);
                    }
                    const float water_wave = (eff_sem == SurfaceSemantic::Water)
                        ? ((sov && sov->has_water_wave_scale) ? std::max(0.08f, sov->water_wave_scale) : 1.0f)
                        : 0.0f;
                    const float eff_alpha = (sov && sov->has_opacity) ? sov->opacity : sm.base_alpha;
                    const SceneAlphaMode eff_alpha_mode = (eff_alpha < 0.995f && sm.alpha_mode == SceneAlphaMode::Opaque)
                        ? SceneAlphaMode::Blend : sm.alpha_mode;
                    gi.tint_flags = glm::vec4(1.0f, 1.0f, 1.0f, 0.0f);
                    gi.emissive_rgba = glm::vec4(eff_emissive, 1.0f);
                    gi.airburst_stub_max_radius = glm::vec4(
                        norm_tex_id != 0u ? 1.0f : 0.0f,
                        water_wave,
                        (sov && sov->has_roughness) ? sov->roughness : -1.0f,
                        -4.0f);
                    gi.airburst_stub_min_split = glm::vec4(
                        sm.double_sided ? 1.0f : 0.0f,
                        static_cast<float>(eff_alpha_mode),
                        sm.alpha_cutoff,
                        eff_alpha);
                    // Only the opaque mapped globe uses the planet payload. Free's
                    // untextured survey rings retain ordinary tint and emission.
                    if (orbit_tag < 0.0f && tex_id != 0u && eff_alpha_mode == SceneAlphaMode::Opaque) {
                        gi.tint_flags = glm::vec4(asset.position, orbit_tag);
                        gi.emissive_rgba = glm::vec4(orbit_sun, eff_emissive.r);
                        gi.airburst_stub_max_radius.y = 0.0f;
                        if (!has_atmosphere) {
                            constexpr float radius = kOrbitSeaRadius;
                            const float inv_radius = 1.0f / (radius * std::max(0.001f, asset.scale));
                            // The mirrored unit box rasterizes only its far faces. The
                            // planet's own depth clips the interior of the visible limb.
                            auto& shell = proxy_instances_scratch_.emplace_back(gi);
                            shell.world = glm::scale(gi.world, glm::vec3(-1, 1, 1) * (2.2f * radius));
                            shell.prev_world = shell.world;
                            shell.airburst_stub_max_radius = glm::vec4(0.0f, 0.0f, inv_radius, -5.0f);
                            has_atmosphere = true;
                        }
                    }
                    const auto mesh_id = has_dynamic
                        ? static_gpu_mesh_id
                        : scene_mesh_for_view(sm, asset, views_by_pass[static_cast<size_t>(lod_pass)]);
                    const uint64_t key = push_batch_instance(mesh_id, tex_id, gi, center);
                    auto& meta = batch_meta[key];
                    meta.is_scene_asset = true;
                    meta.double_sided = sm.double_sided;
                    meta.alpha_mode = eff_alpha_mode;
                    meta.normal_tex_id = norm_tex_id;
                    meta.orm_tex_id = texture_id(sm.orm_texture_index);
                    meta.orm_factors = glm::vec2(sm.occlusion_strength, sm.has_metallic_roughness_map ? 1.0f : 0.0f);
                    if (has_dynamic && meta.dynamic_vb_gpu == 0 && !sm.vertices.empty()) {
                        meta.dynamic_vb_gpu = upload_array(sm.vertices.data(), sm.vertices.size(), sizeof(PbrVertex));
                        meta.dynamic_vertex_count = static_cast<uint32_t>(sm.vertices.size());
                    }
                }
            }
            if (orbit_view && !proxy_instances_scratch_.empty()) {
                const auto count = static_cast<uint32_t>(proxy_instances_scratch_.size());
                const auto gpu = upload_array(proxy_instances_scratch_.data(), count, sizeof(GpuPbrInstance));
                // Blended batches run in reverse order. Composite after the sky GLB.
                if (gpu) out_batches.push_back({&proxy_box_mesh_, default_white_tex_.srv.gpu,
                    gpu, count, -1.0f, true, false, SceneAlphaMode::Blend});
            }
        };
        add_scene_batches(in.scene_assets);
        if (!for_shadow && lod_pass == FixtureLodPass::Main) add_scene_batches(in.scene_asset_drag);

        for (const auto& [key, vec] : mesh_instances) {
            if (vec.empty()) continue;
            const uint32_t mid = static_cast<uint32_t>(key >> 32);
            const uint32_t tid = static_cast<uint32_t>(key & 0xFFFFFFFFull);
            auto mit = uploaded_meshes_.find(mid);
            if (mit == uploaded_meshes_.end()) continue;
            D3D12_GPU_DESCRIPTOR_HANDLE srv_gpu = default_white_tex_.srv.gpu;
            D3D12_GPU_DESCRIPTOR_HANDLE norm_srv_gpu = default_normal_tex_.srv.gpu;
            D3D12_GPU_DESCRIPTOR_HANDLE orm_srv_gpu{};
            if (!for_shadow && tid != 0u) {
                auto tit = uploaded_textures_.find(tid);
                if (tit != uploaded_textures_.end()) srv_gpu = tit->second.srv.gpu;
            }
            const float d2 = batch_min_dist ? (*batch_min_dist)[key] : 0.0f;
            const auto meta_it = batch_meta.find(key);
            const BatchMeta meta = meta_it != batch_meta.end() ? meta_it->second : BatchMeta{};
            if (!for_shadow && meta.normal_tex_id != 0u) {
                auto ntit = uploaded_textures_.find(meta.normal_tex_id);
                if (ntit != uploaded_textures_.end()) norm_srv_gpu = ntit->second.srv.gpu;
            }
            if (!for_shadow && meta.orm_tex_id != 0u) {
                auto it = uploaded_textures_.find(meta.orm_tex_id);
                if (it != uploaded_textures_.end()) orm_srv_gpu = it->second.srv.gpu;
            }
            out_batches.push_back({&mit->second, srv_gpu, upload_array(vec.data(), vec.size(), sizeof(GpuPbrInstance)),
                                   static_cast<uint32_t>(vec.size()), d2,
                                   meta.is_scene_asset, meta.double_sided, meta.alpha_mode,
                                   norm_srv_gpu, meta.dynamic_vb_gpu, meta.dynamic_vertex_count,
                                   orm_srv_gpu, meta.orm_factors});
        }
        if (!fallback_nozzles.empty()) {
            out_batches.push_back({&fallback_nozzle_mesh_, default_white_tex_.srv.gpu,
                                   upload_array(fallback_nozzles.data(), fallback_nozzles.size(), sizeof(GpuPbrInstance)),
                                   static_cast<uint32_t>(fallback_nozzles.size()), fallback_nozzle_min_d2});
        }
        if (!fallback_lamps.empty()) {
            out_batches.push_back({&fallback_lamp_mesh_, default_white_tex_.srv.gpu,
                                   upload_array(fallback_lamps.data(), fallback_lamps.size(), sizeof(GpuPbrInstance)),
                                   static_cast<uint32_t>(fallback_lamps.size()), fallback_lamp_min_d2});
        }
        if (collect_blueprint) {
            for (const auto& [key, vec] : blueprint_instances_scratch_) {
                if (vec.empty()) continue;
                const uint32_t mid = static_cast<uint32_t>(key >> 32);
                auto mit = uploaded_meshes_.find(mid);
                if (mit == uploaded_meshes_.end()) continue;
                blueprint_batches_scratch_.push_back({&mit->second, default_white_tex_.srv.gpu,
                    upload_array(vec.data(), vec.size(), sizeof(GpuPbrInstance)),
                    static_cast<uint32_t>(vec.size()), 0.0f});
            }
            if (!blueprint_fallback_nozzles_scratch_.empty()) {
                blueprint_batches_scratch_.push_back({&fallback_nozzle_mesh_, default_white_tex_.srv.gpu,
                    upload_array(blueprint_fallback_nozzles_scratch_.data(), blueprint_fallback_nozzles_scratch_.size(), sizeof(GpuPbrInstance)),
                    static_cast<uint32_t>(blueprint_fallback_nozzles_scratch_.size()), 0.0f});
            }
            if (!blueprint_fallback_lamps_scratch_.empty()) {
                blueprint_batches_scratch_.push_back({&fallback_lamp_mesh_, default_white_tex_.srv.gpu,
                    upload_array(blueprint_fallback_lamps_scratch_.data(), blueprint_fallback_lamps_scratch_.size(), sizeof(GpuPbrInstance)),
                    static_cast<uint32_t>(blueprint_fallback_lamps_scratch_.size()), 0.0f});
            }
        }
        if (out_vis) *out_vis = vis_cnt;
        if (out_culled) *out_culled = culled_cnt;
    };

    auto& pbr_batches = pbr_batches_scratch_;
    uint32_t vis_instances = 0;
    uint32_t culled_instances = 0;
    gather_pbr_batches(
        frustum, false, FixtureLodPass::Main, pbr_batches, mesh_instances_scratch_, &batch_min_dist_scratch_,
        fallback_nozzles_scratch_, fallback_lamps_scratch_,
        &vis_instances, &culled_instances);

    /* Opaque Front-to-Back Sorting (#23 bit-exact Early-Z overdraw reduction!) */
    std::sort(pbr_batches.begin(), pbr_batches.end(), [](const DrawBatch& a, const DrawBatch& b) {
        return a.min_dist_sq < b.min_dist_sq;
    });
    mark_render_stage(in.stage_timing, RenderStage::UploadAndBatches);
    gpu_mark(GpuPassPoint::Environment);

    uint32_t draw_calls = 0;
    enum class WaterPass { Main, Reflection, Capture };
    const auto draw_water_droplets = [&](D3D12_GPU_VIRTUAL_ADDRESS fcb_gpu, const glm::mat4& view_proj,
                                         ID3D12PipelineState* legacy_pso,
                                         ID3D12PipelineState* compact_pso, float keep, WaterPass pass) {
        if (droplets_gpu == 0) return;
        const uint32_t submitted = static_cast<uint32_t>(droplet_frame->submitted);
        if (can_compact_droplets && submitted > 0) {
            bool preserve_dark = false;
            glm::vec4 proj_ws_bounds_xz(1e9f, 1e9f, -1e9f, -1e9f);
            for (uint32_t s = 0; s < active_proj_count; ++s) {
                // Main and camera captures may also use a color-only PSO.
                const bool slot_ws = (base_proj_cb.slots[s].params.z > 0.5f) &&
                                     (base_proj_cb.slots[s].flags.x > 0.5f) &&
                                     (pass != WaterPass::Reflection || base_proj_cb.slots[s].flags.w > 0.5f);
                if (!slot_ws || !active_projectors[s]) continue;
                preserve_dark = true;
                const auto& proj = *active_projectors[s];
                glm::mat4 m(1.0f);
                m = glm::rotate(m, glm::radians(proj.rotation_deg.y), glm::vec3(0.0f, 1.0f, 0.0f));
                m = glm::rotate(m, glm::radians(proj.rotation_deg.x), glm::vec3(1.0f, 0.0f, 0.0f));
                m = glm::rotate(m, glm::radians(proj.rotation_deg.z), glm::vec3(0.0f, 0.0f, 1.0f));
                const glm::vec3 right = glm::vec3(m[0]);
                const glm::vec3 up = glm::vec3(m[1]);
                const glm::vec3 fwd = -glm::vec3(m[2]);
                const float td = proj.throw_distance;
                const float hy = std::tan(0.5f * glm::radians(proj.fov_deg)) * td;
                const float hx = hy * proj.aspect;
                auto expand_xz = [&](const glm::vec3& pt) {
                    proj_ws_bounds_xz.x = std::min(proj_ws_bounds_xz.x, pt.x - 1.5f);
                    proj_ws_bounds_xz.y = std::min(proj_ws_bounds_xz.y, pt.z - 1.5f);
                    proj_ws_bounds_xz.z = std::max(proj_ws_bounds_xz.z, pt.x + 1.5f);
                    proj_ws_bounds_xz.w = std::max(proj_ws_bounds_xz.w, pt.z + 1.5f);
                };
                expand_xz(proj.position);
                const glm::vec3 fc = proj.position + fwd * td;
                expand_xz(fc + right * hx + up * hy);
                expand_xz(fc - right * hx + up * hy);
                expand_xz(fc + right * hx - up * hy);
                expand_xz(fc - right * hx - up * hy);
            }
            dispatch_water_particles_cull(cmd, fcb_gpu, view_proj, lamps_gpu, droplets_gpu,
                                          droplet_frame->range_offset, droplet_frame->tile_offset,
                                          keep, lamp_count, submitted, preserve_dark, proj_ws_bounds_xz);
            cmd->SetGraphicsRootShaderResourceView(3, compact_water_buf_->GetGPUVirtualAddress());
            cmd->SetPipelineState(compact_pso);
            cmd->IASetVertexBuffers(0, 0, nullptr);
            cmd->IASetIndexBuffer(nullptr);
            cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLESTRIP);
            cmd->ExecuteIndirect(water_draw_cmd_sig_.Get(), 1, water_indirect_args_buf_.Get(), 0, nullptr, 0);
            cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            ++draw_calls;
            return;
        }
        cmd->SetGraphicsRootShaderResourceView(3, droplets_gpu);
        cmd->SetPipelineState(legacy_pso);
        cmd->IASetVertexBuffers(0, 0, nullptr);
        cmd->IASetIndexBuffer(nullptr);
        const uint32_t constants[]{droplet_frame->range_offset, droplet_frame->tile_offset, std::bit_cast<uint32_t>(keep), lamp_count};
        cmd->SetGraphicsRoot32BitConstants(14, 4, constants, 0);
        cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLESTRIP);
        cmd->DrawInstanced(4u, submitted, 0, 0);
        cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        ++draw_calls;
    };
    const auto draw_fountain_water = [&](D3D12_GPU_VIRTUAL_ADDRESS fcb_gpu, const glm::mat4& view_proj, bool color_only,
                                         bool include_spray, float mirror_keep, WaterPass pass) {
        const bool mark_subpasses = trace_gpu && pass == WaterPass::Main;
        /* Bind uncompacted lamps_gpu so waterDropLight indices match simulation_->lamps() 1:1
           across main, planar reflection, and refraction passes! */
        cmd->SetGraphicsRootShaderResourceView(1, lamps_gpu);
        if (include_spray) {
            const bool use_premul_jets = (!is_cad && in.env->render_mode == 1);
            if (water_count > 0) {
                cmd->SetGraphicsRootShaderResourceView(3, water_gpu);
                auto* jets_pso = use_premul_jets
                    ? (color_only ? pipelines_.pso_water_jets_premul_refl.Get() : pipelines_.pso_water_jets_premul.Get())
                    : (color_only ? pipelines_.pso_water_jets_refl.Get() : pipelines_.pso_water_jets.Get());
                cmd->SetPipelineState(jets_pso);
                cmd->IASetVertexBuffers(0, 0, nullptr);
                cmd->IASetIndexBuffer(nullptr);
                cmd->DrawInstanced(6, water_count, 0, 0);
                ++draw_calls;
            }
            if (mark_subpasses) gpu_water_fx_mark(WaterFxPoint::AfterJets);
            auto* legacy_p_pso = use_premul_jets
                ? (color_only ? pipelines_.pso_water_particles_premul_refl.Get() : pipelines_.pso_water_particles_premul.Get())
                : (color_only ? pipelines_.pso_water_particles_refl.Get() : pipelines_.pso_water_particles.Get());
            auto* compact_p_pso = use_premul_jets
                ? (color_only ? pipelines_.pso_water_particles_compact_premul_refl.Get() : pipelines_.pso_water_particles_compact_premul.Get())
                : (color_only ? pipelines_.pso_water_particles_compact_refl.Get() : pipelines_.pso_water_particles_compact.Get());
            draw_water_droplets(fcb_gpu, view_proj, legacy_p_pso, compact_p_pso, mirror_keep, pass);
            if (mark_subpasses) gpu_water_fx_mark(WaterFxPoint::AfterDroplets);
        }
        if (water_contact_count > 0) {
            cmd->SetGraphicsRootShaderResourceView(3, water_contact_gpu);
            cmd->SetPipelineState(color_only ? pipelines_.pso_water_contact_refl.Get() : pipelines_.pso_water_contact.Get());
            cmd->IASetVertexBuffers(0, 0, nullptr);
            cmd->IASetIndexBuffer(nullptr);
            cmd->DrawInstanced(18, static_cast<uint32_t>(water_contact_count), 0, 0);
            ++draw_calls;
        }
        if (mark_subpasses) gpu_water_fx_mark(WaterFxPoint::AfterContact);
        cmd->SetGraphicsRootShaderResourceView(1, pbr_lamps_gpu);
        cmd->SetGraphicsRootShaderResourceView(3, water_gpu);
    };
    const auto draw_drone_leds = [&](bool color_only) {
        if (has_drone_mesh && drone_mesh_gpu != 0 && drone_mesh_count > 0 && drone_airframe_mesh_.index_count > 0) {
            cmd->SetPipelineState(color_only ? pipelines_.pso_drone_mesh_refl.Get() : pipelines_.pso_drone_mesh.Get());
            cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            cmd->SetGraphicsRootShaderResourceView(2, drone_mesh_gpu);
            cmd->IASetVertexBuffers(0, 1, &drone_airframe_mesh_.vbv);
            cmd->IASetIndexBuffer(&drone_airframe_mesh_.ibv);
            cmd->DrawIndexedInstanced(drone_airframe_mesh_.index_count, drone_mesh_count, 0, 0, 0);
            ++draw_calls;
        }
        if (!has_drone_led || drone_led_gpu == 0 || drone_led_count == 0) return;
        cmd->SetGraphicsRootShaderResourceView(4, drone_led_gpu);
        cmd->SetPipelineState(color_only ? pipelines_.pso_fx_additive_refl.Get() : pipelines_.pso_fx_additive.Get());
        cmd->IASetVertexBuffers(0, 0, nullptr);
        cmd->IASetIndexBuffer(nullptr);
        cmd->DrawInstanced(6, drone_led_count, 0, 0);
        ++draw_calls;
        cmd->SetGraphicsRootShaderResourceView(4, fx_gpu);
    };
    const auto draw_firework_smoke = [&](bool color_only) {
        if (!has_firework_smoke || firework_smoke_gpu == 0) return;
        cmd->IASetVertexBuffers(0, 0, nullptr);
        cmd->IASetIndexBuffer(nullptr);
        cmd->SetGraphicsRootShaderResourceView(4, firework_smoke_gpu);
        cmd->SetPipelineState(color_only ? pipelines_.pso_fx_alpha_refl.Get() : pipelines_.pso_fx_alpha.Get());
        cmd->DrawInstanced(6, static_cast<uint32_t>(in.firework_smoke.size()), 0, 0);
        ++draw_calls;
        cmd->SetGraphicsRootShaderResourceView(4, fx_gpu);
    };
    const auto draw_projector_beams = [&](bool color_only) {
        if (proj_beam_gpu == 0 || proj_beam_slots == 0) return;
        cmd->SetPipelineState(color_only ? pipelines_.pso_projector_beam_refl.Get() : pipelines_.pso_projector_beam.Get());
        cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        cmd->IASetVertexBuffers(0, 0, nullptr);
        cmd->IASetIndexBuffer(nullptr);
        cmd->SetGraphicsRootShaderResourceView(3, proj_beam_gpu);
        cmd->DrawInstanced(18, proj_beam_slots, 0, 0);
        ++draw_calls;
        cmd->SetGraphicsRootShaderResourceView(3, water_gpu);
    };
    const auto draw_visual_segments = [&](bool color_only) {
        if (!has_firework_hdr && !has_laser_seg) return;
        cmd->SetPipelineState(color_only ? pipelines_.pso_visual_segment_refl.Get() : pipelines_.pso_visual_segment.Get());
        cmd->IASetVertexBuffers(0, 0, nullptr);
        cmd->IASetIndexBuffer(nullptr);
        if (has_firework_hdr && firework_gpu != 0) {
            cmd->SetGraphicsRootShaderResourceView(3, firework_gpu);
            cmd->DrawInstanced(6, static_cast<uint32_t>(in.firework_points.size()), 0, 0);
            ++draw_calls;
        }
        if (has_laser_seg && laser_gpu != 0) {
            cmd->SetGraphicsRootShaderResourceView(3, laser_gpu);
            cmd->DrawInstanced(6, static_cast<uint32_t>(in.laser_segments.size()), 0, 0);
            ++draw_calls;
        }
        cmd->SetGraphicsRootShaderResourceView(3, water_gpu);
    };
    const auto draw_laser_fans = [&](bool color_only) {
        if (has_laser_fan && laser_fan_gpu != 0 && laser_fan_count > 0) {
            cmd->SetPipelineState(color_only ? pipelines_.pso_laser_fan_refl.Get() : pipelines_.pso_laser_fan.Get());
            cmd->IASetVertexBuffers(0, 0, nullptr);
            cmd->IASetIndexBuffer(nullptr);
            cmd->SetGraphicsRootShaderResourceView(3, laser_fan_gpu);
            cmd->DrawInstanced(3, laser_fan_count, 0, 0);
            ++draw_calls;
            cmd->SetGraphicsRootShaderResourceView(3, water_gpu);
        }
        if (has_laser_ap && laser_ap_gpu != 0 && laser_ap_count > 0) {
            cmd->SetPipelineState(color_only ? pipelines_.pso_laser_aperture_refl.Get() : pipelines_.pso_laser_aperture.Get());
            cmd->IASetVertexBuffers(0, 0, nullptr);
            cmd->IASetIndexBuffer(nullptr);
            cmd->SetGraphicsRootShaderResourceView(3, laser_ap_gpu);
            cmd->DrawInstanced(6, laser_ap_count, 0, 0);
            ++draw_calls;
            cmd->SetGraphicsRootShaderResourceView(3, water_gpu);
        }
    };
    const auto draw_video_walls = [&](bool color_only, bool is_mirror, bool depth_only) {
        if (is_cad || !in.visual_scene || in.visual_scene->walls.empty()) return;
        ID3D12PipelineState* wall_pso = depth_only
            ? pipelines_.pso_video_wall_depth.Get()
            : (color_only ? pipelines_.pso_video_wall_refl.Get() : pipelines_.pso_video_wall.Get());
        cmd->SetPipelineState(wall_pso);
        cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        for (size_t wi_idx = 0; wi_idx < in.visual_scene->walls.size(); ++wi_idx) {
            const auto& wall = in.visual_scene->walls[wi_idx];
            if (is_mirror && !wall.water_reflection) continue;
            if (wall.gpu_mesh_id == 0) continue;
            const auto mit = uploaded_meshes_.find(wall.gpu_mesh_id);
            if (mit == uploaded_meshes_.end()) continue;
            GpuPbrInstance wi{};
            wi.world = wall.world_matrix;
            wi.prev_world = wall.world_matrix;
            wi.tint_flags = glm::vec4(1.0f, 1.0f, 1.0f, 0.0f);
            wi.emissive_rgba = glm::vec4(0.0f);
            wi.airburst_stub_max_radius = glm::vec4(0.0f, 0.0f, 0.0f, -4.0f);
            wi.airburst_stub_min_split = glm::vec4(1.0f, 0.0f, 0.0f, 1.0f);
            const auto wi_gpu = upload_array(&wi, 1, sizeof(GpuPbrInstance));
            if (wi_gpu == 0) continue;
            VideoProjectorCBData wall_cb = base_proj_cb;
            wall_cb.header.y = 1u;
            wall_cb.wall_params = glm::vec4(wall.brightness, wall.alpha_mask ? 1.0f : 0.0f,
                                          wall.water_reflection ? 1.0f : 0.0f,
                                          is_flat_video_texture(wall.texture) ? 1.0f : 0.0f);
            wall_cb.wall_chroma = glm::vec4(wall.chroma_key_linear, wall.chroma_tolerance);
            wall_cb.wall_dims = glm::vec4(wall.width_m, wall.height_m, wall.pixel_pitch_mm * 0.001f, wall.hole_ratio);
            const auto wall_cb_gpu = write_proj_cb(wall_cb);
            if (wall_cb_gpu != 0) cmd->SetGraphicsRootConstantBufferView(24, wall_cb_gpu);
            const auto srv = wi_idx < wall_video_srvs.size() ? wall_video_srvs[wi_idx] : default_white_tex_.srv.gpu;
            cmd->SetGraphicsRootDescriptorTable(25, srv);
            cmd->SetGraphicsRootShaderResourceView(2, wi_gpu);
            cmd->IASetVertexBuffers(0, 1, &mit->second.vbv);
            cmd->IASetIndexBuffer(&mit->second.ibv);
            cmd->DrawIndexedInstanced(mit->second.index_count, 1, 0, 0, 0);
            ++draw_calls;
        }
        if (main_proj_cb_gpu != 0) cmd->SetGraphicsRootConstantBufferView(24, main_proj_cb_gpu);
        cmd->SetGraphicsRootDescriptorTable(25, main_proj_video_srvs[0]);
    };
    const auto draw_fluid_fx = [&](bool color_only, bool mark_subpasses = false) {
        if (fx_count == 0 || is_cad || !in.simulation) {
            if (mark_subpasses) {
                gpu_water_fx_mark(WaterFxPoint::AfterFxAdditive);
                gpu_water_fx_mark(WaterFxPoint::AfterFxAlpha);
                gpu_water_fx_mark(WaterFxPoint::AfterFxGas);
            }
            return;
        }
        cmd->IASetVertexBuffers(0, 0, nullptr);
        cmd->IASetIndexBuffer(nullptr);
        const auto draw = [&](uint32_t offset, uint32_t count, ID3D12PipelineState* pipeline) {
            if (count == 0) return;
            cmd->SetGraphicsRootShaderResourceView(4, fx_gpu + static_cast<uint64_t>(offset) * sizeof(GpuFxParticle));
            cmd->SetPipelineState(pipeline);
            cmd->DrawInstanced(6, count, 0, 0);
            ++draw_calls;
        };
        // The Web scene draws flame at order 1, then mist and gas at order 5.
        draw(gas_fx_offset + gas_fx_count, in.simulation->additive_fx_count(),
             color_only ? pipelines_.pso_fx_additive_refl.Get() : pipelines_.pso_fx_additive.Get());
        if (mark_subpasses) gpu_water_fx_mark(WaterFxPoint::AfterFxAdditive);
        draw(0, in.simulation->alpha_fx_count(),
             color_only ? pipelines_.pso_fx_alpha_refl.Get() : pipelines_.pso_fx_alpha.Get());
        if (mark_subpasses) gpu_water_fx_mark(WaterFxPoint::AfterFxAlpha);
        draw(gas_fx_offset, gas_fx_count, color_only ? pipelines_.pso_fx_gas_refl.Get() : pipelines_.pso_fx_gas.Get());
        if (mark_subpasses) gpu_water_fx_mark(WaterFxPoint::AfterFxGas);
    };

    /* ---------------- PASS 1: Cached directional shadow atlas ---------------- */
    const uint64_t cur_pose_rev = in.models ? in.models->pose_revision() : 0ull;
    const uint64_t cur_rig_pose_rev = in.rig ? in.rig->pose_revision : 0ull;
    const uint64_t cur_assets_rev = in.scene_assets ? in.scene_assets->revision() : 0ull;
    const uint64_t cur_point_layout = in.point_layout_models ? in.point_layout_models->revision : 0ull;
    // Visibility switches don't advance mesh/pose revisions. Cache the caster
    // set per tile, as some projectors or fixture lights may be inactive.
    const uint8_t casters = static_cast<uint8_t>((in.categories.models ? 1 : 0) | (in.categories.lights ? 2 : 0));
    const bool shadow_dirty = (frame_counter_ == 0) || (light_vp != prev_light_vp_) ||
                              (casters != last_sun_casters_) ||
                              meshes_synced_dirty_ || (cur_pose_rev != last_shadow_pose_rev_) ||
                              (cur_rig_pose_rev != last_shadow_rig_pose_rev_) ||
                              (cur_assets_rev != last_shadow_assets_rev_) ||
                              (cur_point_layout != last_shadow_point_layout_);
    const bool meshes_changed = meshes_synced_dirty_;
    const auto draw_shadow_tile = [&](LONG x, D3D12_GPU_VIRTUAL_ADDRESS frame_cb) {
        constexpr LONG size = kSunTileSize;
        const D3D12_VIEWPORT viewport{static_cast<float>(x), 0.0f, size, size, 0.0f, 1.0f};
        const D3D12_RECT scissors{x, 0, x + size, size};
        cmd->RSSetViewports(1, &viewport);
        cmd->RSSetScissorRects(1, &scissors);
        cmd->SetGraphicsRootSignature(pipelines_.main_root_sig.Get());
        cmd->SetPipelineState(pipelines_.pso_shadow.Get());
        cmd->SetGraphicsRootConstantBufferView(0, frame_cb);
        cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        for (const auto& b : shadow_batches_scratch_) {
            if (b.is_scene_asset && b.alpha_mode == SceneAlphaMode::Blend) continue;
            cmd->SetGraphicsRootShaderResourceView(2, b.instances_gpu);
            cmd->IASetVertexBuffers(0, 1, &b.mesh->vbv);
            cmd->IASetIndexBuffer(&b.mesh->ibv);
            cmd->DrawIndexedInstanced(b.mesh->index_count, b.instance_count, 0, 0, 0);
            ++draw_calls;
        }
    };
    const bool update_shadow = !is_cad && shadow_dirty;
    last_shadow_skipped_ = !update_shadow;
    if (update_shadow) {
        const Frustum light_frustum = Frustum::from_view_proj(sun_shadow.landscape);
        gather_pbr_batches(
            light_frustum, true, FixtureLodPass::Main, shadow_batches_scratch_, shadow_mesh_instances_scratch_, nullptr,
            shadow_fallback_nozzles_scratch_, shadow_fallback_lamps_scratch_,
            nullptr, nullptr);
        D3D12_GPU_VIRTUAL_ADDRESS landscape_cb = 0;
        if (wide_shadows) {
            landscape_cb = write_frame_cb(view, proj, prev_vp, kSunTileSize, kSunTileSize, cam_eye,
                                          glm::vec4(0.0f), 0, false, &sun_shadow.landscape);
            if (!landscape_cb) {
                cmd->Close();
                out_error = "DX12 frame upload arena exhausted while writing landscape shadow";
                return false;
            }
        }
        prev_light_vp_ = light_vp;
        last_sun_casters_ = casters;
        last_shadow_pose_rev_ = cur_pose_rev;
        last_shadow_rig_pose_rev_ = cur_rig_pose_rev;
        last_shadow_assets_rev_ = cur_assets_rev;
        last_shadow_point_layout_ = cur_point_layout;
        meshes_synced_dirty_ = false;

        // Clear even for an empty list so deleting the last caster cannot leave a ghost.
        auto& target = shadow_depth_;
        transition_resource(cmd, target.resource.Get(), target.state, D3D12_RESOURCE_STATE_DEPTH_WRITE);
        cmd->OMSetRenderTargets(0, nullptr, FALSE, &target.dsv.cpu);
        cmd->ClearDepthStencilView(target.dsv.cpu, D3D12_CLEAR_FLAG_DEPTH, 1.0f, 0, 0, nullptr);
        draw_shadow_tile(0, main_fcb_gpu);
        if (wide_shadows) draw_shadow_tile(kSunTileSize, landscape_cb);
        transition_resource(cmd, target.resource.Get(), target.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    }

    // 4-tile dirty-cached 1024x1024 spot shadow atlas (2x2 x 512x512 tiles; skipped cleanly in Live Performance Mode!)
    const bool atlas_scene_dirty =
        (last_fixture_shadow_layout_ != fixture_layout) ||
        meshes_changed ||
        (last_fixture_shadow_pose_ != cur_pose_rev) ||
        (last_fixture_shadow_assets_ != cur_assets_rev) ||
        (last_fixture_shadow_point_layout_ != cur_point_layout);
    const bool atlas_rig_dirty = (last_fixture_shadow_rig_ != cur_rig_pose_rev);
    if (fixture_atlas_mask != 0u) {
        bool any_tile_dirty = false;
        std::array<bool, kFixtureLightPoolSize> tile_dirty{false, false, false, false};
        for (size_t slot = 0; slot < kFixtureLightPoolSize; ++slot) {
            if ((fixture_atlas_mask & (1u << static_cast<uint32_t>(slot))) == 0u) continue;
            const bool vp_or_src_changed =
                (casters != last_fixture_casters_[slot]) ||
                (fixture_atlas_sources[slot] != last_fixture_atlas_src_[slot]) ||
                (fixture_atlas_vps[slot] != last_fixture_atlas_vp_[slot]);
            if (vp_or_src_changed || atlas_scene_dirty || (atlas_rig_dirty && !update_shadow)) {
                tile_dirty[slot] = true;
                any_tile_dirty = true;
            }
        }
        if (any_tile_dirty) {
            transition_resource(cmd, fixture_shadow_depth_.resource.Get(), fixture_shadow_depth_.state, D3D12_RESOURCE_STATE_DEPTH_WRITE);
            cmd->OMSetRenderTargets(0, nullptr, FALSE, &fixture_shadow_depth_.dsv.cpu);
            cmd->SetGraphicsRootSignature(pipelines_.main_root_sig.Get());
            cmd->SetPipelineState(pipelines_.pso_shadow.Get());
            cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            for (size_t slot = 0; slot < kFixtureLightPoolSize; ++slot) {
                if (!tile_dirty[slot]) continue;
                const LONG tx = static_cast<LONG>((slot & 1u) * kFixtureShadowSize);
                const LONG ty = static_cast<LONG>((slot >> 1u) * kFixtureShadowSize);
                const D3D12_VIEWPORT tvp{
                    static_cast<float>(tx), static_cast<float>(ty),
                    static_cast<float>(kFixtureShadowSize), static_cast<float>(kFixtureShadowSize), 0.0f, 1.0f};
                const D3D12_RECT tsc{tx, ty, tx + static_cast<LONG>(kFixtureShadowSize), ty + static_cast<LONG>(kFixtureShadowSize)};
                cmd->RSSetViewports(1, &tvp);
                cmd->RSSetScissorRects(1, &tsc);
                cmd->ClearDepthStencilView(fixture_shadow_depth_.dsv.cpu, D3D12_CLEAR_FLAG_DEPTH, 1.0f, 0, 1, &tsc);
                gather_pbr_batches(Frustum::from_view_proj(fixture_atlas_vps[slot]), true, FixtureLodPass::Main,
                    shadow_batches_scratch_, shadow_mesh_instances_scratch_, nullptr, shadow_fallback_nozzles_scratch_,
                    shadow_fallback_lamps_scratch_, nullptr, nullptr);
                const auto tile_cb = write_frame_cb(view, proj, prev_vp, kFixtureShadowSize, kFixtureShadowSize,
                                                    cam_eye, glm::vec4(0.0f), 0, true, &fixture_atlas_vps[slot]);
                cmd->SetGraphicsRootConstantBufferView(0, tile_cb);
                for (const auto& b : shadow_batches_scratch_) {
                    if (b.is_scene_asset && b.alpha_mode == SceneAlphaMode::Blend) continue;
                    cmd->SetGraphicsRootShaderResourceView(2, b.instances_gpu);
                    cmd->IASetVertexBuffers(0, 1, &b.mesh->vbv);
                    cmd->IASetIndexBuffer(&b.mesh->ibv);
                    cmd->DrawIndexedInstanced(b.mesh->index_count, b.instance_count, 0, 0, 0);
                    ++draw_calls;
                }
                last_fixture_shadow_draws_ += static_cast<uint32_t>(shadow_batches_scratch_.size());
                last_fixture_casters_[slot] = casters;
                last_fixture_atlas_src_[slot] = fixture_atlas_sources[slot];
                last_fixture_atlas_vp_[slot] = fixture_atlas_vps[slot];
            }
            transition_resource(cmd, fixture_shadow_depth_.resource.Get(), fixture_shadow_depth_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
            last_fixture_shadow_layout_ = fixture_layout;
            last_fixture_shadow_vp_ = fixture_shadow_vp;
            last_fixture_shadow_pose_ = cur_pose_rev;
            last_fixture_shadow_rig_ = cur_rig_pose_rev;
            last_fixture_shadow_assets_ = cur_assets_rev;
            last_fixture_shadow_point_layout_ = cur_point_layout;
            last_fixture_atlas_mask_ = fixture_atlas_mask;
        }
    }
    last_fixture_shadow_source_ = fixture_shadow_source;
    const auto fixture_shadow_srv = fixture_atlas_mask != 0u
        ? fixture_shadow_depth_.srv.gpu : null_fixture_shadow_.gpu;

    auto pso_for_batch = [&](const DrawBatch& b, bool motion_data, bool is_refl,
                             bool depth_prepass, bool depth_equal) -> ID3D12PipelineState* {
        if (!b.is_scene_asset) {
            if (depth_prepass) return pipelines_.pso_pbr_depth.Get();
            if (depth_equal) {
                return motion_data ? pipelines_.pso_pbr_visible.Get() : pipelines_.pso_pbr_visible_color.Get();
            }
            return motion_data ? pipelines_.pso_pbr.Get() : pipelines_.pso_pbr_refl.Get();
        }
        if (b.alpha_mode == SceneAlphaMode::Blend) {
            if (is_refl) {
                return b.double_sided ? pipelines_.pso_scene_pbr_blend_double_refl.Get()
                                      : pipelines_.pso_scene_pbr_blend_cull_refl.Get();
            }
            if (!motion_data) {
                return b.double_sided ? pipelines_.pso_scene_pbr_blend_double_color.Get()
                                      : pipelines_.pso_scene_pbr_blend_cull_color.Get();
            }
            return b.double_sided ? pipelines_.pso_scene_pbr_blend_double.Get()
                                  : pipelines_.pso_scene_pbr_blend_cull.Get();
        }
        if (depth_prepass) {
            return b.double_sided ? pipelines_.pso_scene_pbr_double_depth.Get()
                                  : pipelines_.pso_scene_pbr_cull_depth.Get();
        }
        if (depth_equal) {
            if (motion_data) {
                return b.double_sided ? pipelines_.pso_scene_pbr_double_visible.Get()
                                      : pipelines_.pso_scene_pbr_cull_visible.Get();
            }
            return b.double_sided ? pipelines_.pso_scene_pbr_double_visible_color.Get()
                                  : pipelines_.pso_scene_pbr_cull_visible_color.Get();
        }
        if (is_refl) {
            return b.double_sided ? pipelines_.pso_scene_pbr_double_refl.Get()
                                  : pipelines_.pso_scene_pbr_cull_refl.Get();
        }
        if (!motion_data) {
            return b.double_sided ? pipelines_.pso_scene_pbr_double_color.Get()
                                  : pipelines_.pso_scene_pbr_cull_color.Get();
        }
        return b.double_sided ? pipelines_.pso_scene_pbr_double.Get()
                              : pipelines_.pso_scene_pbr_cull.Get();
    };
    const auto bind_surface_maps = [&](const DrawBatch& batch) {
        const auto factors = batch.orm_srv.ptr ? batch.orm_factors : glm::vec2(0.0f);
        cmd->SetGraphicsRootDescriptorTable(23, batch.normal_srv.ptr ? batch.normal_srv : default_normal_tex_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(33, batch.orm_srv.ptr ? batch.orm_srv : default_white_tex_.srv.gpu);
        cmd->SetGraphicsRoot32BitConstants(34, 2, &factors, 0);
    };
    auto draw_pbr_batches = [&](const std::vector<DrawBatch>& batches, bool motion_data, bool is_refl,
                                bool depth_prepass, bool depth_equal, bool bind_material, bool draw_blend) {
        ID3D12PipelineState* active_pso = nullptr;
        const auto emit = [&](const DrawBatch& b) {
            const bool is_blend = b.is_scene_asset && b.alpha_mode == SceneAlphaMode::Blend;
            if (draw_blend != is_blend) return;
            ID3D12PipelineState* wanted = pso_for_batch(b, motion_data, is_refl, depth_prepass, depth_equal);
            if (wanted != active_pso) {
                cmd->SetPipelineState(wanted);
                active_pso = wanted;
            }
            cmd->SetGraphicsRootShaderResourceView(2, b.instances_gpu);
            // The dense-rig depth pass and EQUAL shading must discard exactly
            // the same texels. Opaque meshes don't need any maps during depth.
            if (bind_material || (depth_prepass && b.alpha_mode == SceneAlphaMode::Mask))
                cmd->SetGraphicsRootDescriptorTable(6, b.albedo_srv);
            if (bind_material) bind_surface_maps(b);
            if (b.dynamic_vb_gpu != 0) {
                D3D12_VERTEX_BUFFER_VIEW dyn_vbv{
                    b.dynamic_vb_gpu, b.dynamic_vertex_count * static_cast<UINT>(sizeof(PbrVertex)), sizeof(PbrVertex)};
                cmd->IASetVertexBuffers(0, 1, &dyn_vbv);
            } else {
                cmd->IASetVertexBuffers(0, 1, &b.mesh->vbv);
            }
            cmd->IASetIndexBuffer(&b.mesh->ibv);
            cmd->DrawIndexedInstanced(b.mesh->index_count, b.instance_count, 0, 0, 0);
            ++draw_calls;
        };
        if (draw_blend) {
            for (auto it = batches.rbegin(); it != batches.rend(); ++it) emit(*it);
        } else {
            for (const auto& b : batches) emit(b);
        }
    };

    /* ---------------- PASS 1.2: Video Projector Depth Maps (cached per frustum/geometry rev, up to 4 x 1024x1024) ---------------- */
    if (!is_cad && active_proj_count > 0u) {
        const size_t wall_cnt = in.visual_scene ? in.visual_scene->walls.size() : 0u;
        bool dynamic_wall_caster = false;
        if (in.visual_scene) {
            for (const auto& wall : in.visual_scene->walls) {
                if (wall.alpha_mask && (!wall.texture.video_path.empty() || !wall.texture.clips.empty())) {
                    dynamic_wall_caster = true;
                    break;
                }
            }
        }
        const bool static_proj_geo_dirty = meshes_changed ||
            last_proj_depth_pose_rev_ != cur_pose_rev ||
            last_proj_depth_assets_rev_ != cur_assets_rev ||
            last_proj_depth_wall_count_ != wall_cnt;
        for (uint32_t pi = 0; pi < active_proj_count; ++pi) {
            const auto* proj_p = active_projectors[pi];
            if (!proj_p) continue;
            if (!proj_p->params.allow_models && !proj_p->params.allow_ground) continue;
            const bool vp_changed = (last_proj_depth_vp_[pi] != proj_p->params.world_to_clip);
            const bool rig_throttled_dirty = (last_proj_depth_rig_rev_ != cur_rig_pose_rev) && ((frame_counter_ & 127ull) == (pi * 32ull));
            if (casters == last_proj_casters_[pi] && !static_proj_geo_dirty && !dynamic_wall_caster &&
                !vp_changed && !rig_throttled_dirty &&
                projector_depths_[pi].state == D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE) {
                continue;
            }
            const Frustum proj_frustum = Frustum::from_view_proj(proj_p->params.world_to_clip);
            gather_pbr_batches(proj_frustum, true, FixtureLodPass::Main, shadow_batches_scratch_,
                shadow_mesh_instances_scratch_, nullptr, shadow_fallback_nozzles_scratch_,
                shadow_fallback_lamps_scratch_, nullptr, nullptr);
            const auto proj_depth_fcb = write_frame_cb(
                glm::mat4(1.0f), proj_p->params.world_to_clip,
                proj_p->params.world_to_clip, 512u, 512u,
                proj_p->position, glm::vec4(0.0f));
            transition_resource(cmd, projector_depths_[pi].resource.Get(), projector_depths_[pi].state, D3D12_RESOURCE_STATE_DEPTH_WRITE);
            const D3D12_VIEWPORT pvp{0.0f, 0.0f, 512.0f, 512.0f, 0.0f, 1.0f};
            const D3D12_RECT psc{0, 0, 512, 512};
            cmd->RSSetViewports(1, &pvp);
            cmd->RSSetScissorRects(1, &psc);
            cmd->OMSetRenderTargets(0, nullptr, FALSE, &projector_depths_[pi].dsv.cpu);
            cmd->ClearDepthStencilView(projector_depths_[pi].dsv.cpu, D3D12_CLEAR_FLAG_DEPTH, 1.0f, 0, 0, nullptr);
            cmd->SetGraphicsRootSignature(pipelines_.main_root_sig.Get());
            cmd->SetGraphicsRootConstantBufferView(0, proj_depth_fcb);
            cmd->SetGraphicsRootDescriptorTable(6, default_white_tex_.srv.gpu);
            bind_surface_maps({});
            if (main_proj_cb_gpu != 0) cmd->SetGraphicsRootConstantBufferView(24, main_proj_cb_gpu);
            for (uint32_t k = 0; k < 4u; ++k) {
                cmd->SetGraphicsRootDescriptorTable(25u + k, main_proj_video_srvs[k]);
                cmd->SetGraphicsRootDescriptorTable(29u + k, null_projector_depth_.gpu);
            }
            cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
            if (!shadow_batches_scratch_.empty()) {
                draw_pbr_batches(shadow_batches_scratch_, false, false, true, false, true, false);
            }
            draw_video_walls(false, false, true);
            transition_resource(cmd, projector_depths_[pi].resource.Get(), projector_depths_[pi].state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
            last_proj_casters_[pi] = casters;
            last_proj_depth_vp_[pi] = proj_p->params.world_to_clip;
        }
        last_proj_depth_pose_rev_ = cur_pose_rev;
        last_proj_depth_rig_rev_ = cur_rig_pose_rev;
        last_proj_depth_assets_rev_ = cur_assets_rev;
        last_proj_depth_wall_count_ = wall_cnt;
    }

    /* ---------------- PASS 1.5: Half/Full-Res Planar Water Mirror Reflection Pass (1-RT PSOs [FINAL-BUG-03]) ---------------- */
    if (water_captures.reflection) {
        const glm::mat4 mirror_y = glm::translate(glm::mat4(1.0f), glm::vec3(0.0f, water_y, 0.0f)) *
                                   glm::scale(glm::mat4(1.0f), glm::vec3(1.0f, -1.0f, 1.0f)) *
                                   glm::translate(glm::mat4(1.0f), glm::vec3(0.0f, -water_y, 0.0f));
        const glm::mat4 refl_view = view * mirror_y;
        const glm::mat4 refl_proj = mirror_projection(water_capture_proj, refl_view, water_y, in.camera->effective_far());
        const glm::vec3 refl_eye(cam_eye.x, 2.0f * water_y - cam_eye.y, cam_eye.z);
        const Frustum refl_frustum = Frustum::from_view_proj(refl_proj * refl_view);
        gather_pbr_batches(refl_frustum, false, FixtureLodPass::Mirror, shadow_batches_scratch_, shadow_mesh_instances_scratch_, nullptr,
            shadow_fallback_nozzles_scratch_, shadow_fallback_lamps_scratch_,
            nullptr, nullptr);
        const D3D12_GPU_VIRTUAL_ADDRESS refl_fcb_gpu = write_frame_cb(
            refl_view, refl_proj, refl_proj * refl_view, reflection_target.width, reflection_target.height, refl_eye,
            glm::vec4(1.0f, water_y, 0.0f, 0.0f));
        const auto refl_sky_fcb_gpu = write_frame_cb(
            refl_view, water_capture_proj, water_capture_proj * refl_view,
            reflection_target.width, reflection_target.height, refl_eye,
            glm::vec4(1.0f, water_y, 0.0f, 0.0f));

        transition_resource(cmd, reflection_target.resource.Get(), reflection_target.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
        transition_resource(cmd, reflection_depth.resource.Get(), reflection_depth.state, D3D12_RESOURCE_STATE_DEPTH_WRITE);
        D3D12_VIEWPORT rvp{0.0f, 0.0f, static_cast<float>(reflection_target.width), static_cast<float>(reflection_target.height), 0.0f, 1.0f};
        D3D12_RECT rsc{0, 0, static_cast<LONG>(reflection_target.width), static_cast<LONG>(reflection_target.height)};
        cmd->RSSetViewports(1, &rvp);
        cmd->RSSetScissorRects(1, &rsc);
        cmd->OMSetRenderTargets(1, &reflection_target.rtv.cpu, FALSE, &reflection_depth.dsv.cpu);
        const float clear_zero[4] = {0.0f, 0.0f, 0.0f, 0.0f};
        cmd->ClearRenderTargetView(reflection_target.rtv.cpu, clear_zero, 0, nullptr);
        cmd->ClearDepthStencilView(reflection_depth.dsv.cpu, D3D12_CLEAR_FLAG_DEPTH, 1.0f, 0, 0, nullptr);

        cmd->SetGraphicsRootSignature(pipelines_.main_root_sig.Get());
        cmd->SetGraphicsRootConstantBufferView(0, refl_sky_fcb_gpu);
        cmd->SetGraphicsRootShaderResourceView(1, pbr_lamps_gpu);
        cmd->SetGraphicsRootShaderResourceView(22, pbr_bounds_gpu);
        cmd->SetGraphicsRootShaderResourceView(3, water_gpu);
        cmd->SetGraphicsRootShaderResourceView(4, fx_gpu);
        cmd->SetGraphicsRootDescriptorTable(5, water_impact_.scene_table());
        cmd->SetGraphicsRootDescriptorTable(6, default_white_tex_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(7, default_white_tex_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(8, ocean_spectrum_.scene_table());
        cmd->SetGraphicsRootDescriptorTable(11, ocean_spectrum_.foam_table());
        cmd->SetGraphicsRootDescriptorTable(9, atmosphere_luts_.table());
        cmd->SetGraphicsRootDescriptorTable(12, environment_atlas_.srv());
        cmd->SetGraphicsRootDescriptorTable(13, environment_dfg_tex_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(16, galactic_srv);
        cmd->SetGraphicsRootDescriptorTable(17, sky_table);
        cmd->SetGraphicsRootDescriptorTable(19, sky_view_table);
        cmd->SetGraphicsRootDescriptorTable(21, fixture_shadow_srv);
        bind_surface_maps({});
        if (main_proj_cb_gpu != 0) cmd->SetGraphicsRootConstantBufferView(24, main_proj_cb_gpu);
        for (uint32_t k = 0; k < 4u; ++k) {
            cmd->SetGraphicsRootDescriptorTable(25u + k, main_proj_video_srvs[k]);
            cmd->SetGraphicsRootDescriptorTable(29u + k, main_proj_depth_srvs[k]);
        }
        cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);

        /* Mirrored Sky (1-RT PSO) */
        cmd->SetPipelineState(pipelines_.pso_sky_refl.Get());
        cmd->DrawInstanced(3, 1, 0, 0);
        ++draw_calls;
        if (draw_stars) {
            cmd->SetGraphicsRootShaderResourceView(15, night_stars_.address());
            cmd->SetPipelineState(pipelines_.pso_star_catalog_refl.Get());
            cmd->DrawInstanced(6, night_stars_.count(), 0, 0);
            ++draw_calls;
        }

        cmd->SetGraphicsRootConstantBufferView(0, refl_fcb_gpu);
        /* Mirrored Instanced PBR (1-RT PSO) */
        if (!shadow_batches_scratch_.empty()) {
            draw_pbr_batches(shadow_batches_scratch_, false, true, false, false, true, false);
            draw_pbr_batches(shadow_batches_scratch_, false, true, false, false, true, true);
        }
        draw_video_walls(true, true, false);
        const double main_pixels = static_cast<double>(up_st.render_width) * up_st.render_height;
        const double mirror_pixels = static_cast<double>(reflection_target.width) * reflection_target.height;
        const float keep = in.is_offline_export ? 1.0f
            : static_cast<float>(std::clamp(1.25 * mirror_pixels / std::max(1.0, main_pixels), 0.08, 0.26));
        draw_fountain_water(refl_fcb_gpu, refl_proj * refl_view, true, true, keep, WaterPass::Reflection);
        draw_fluid_fx(true);
        draw_firework_smoke(true);
        draw_visual_segments(true);
        draw_laser_fans(true);
        if (mirror_has_projector_beams) draw_projector_beams(true);
        draw_calls += precipitation_.draw(cmd, precipitation, refl_view, refl_proj, cam_eye, water_y,
                                          reflection_target.height, PrecipitationTargets::ColorOnly);
        transition_resource(cmd, reflection_target.resource.Get(), reflection_target.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    }

    const auto bind_scene_globals = [&](D3D12_GPU_VIRTUAL_ADDRESS frame_cb, bool draw_imag = false) {
        cmd->SetGraphicsRootSignature(pipelines_.main_root_sig.Get());
        cmd->SetGraphicsRootConstantBufferView(0, frame_cb);
        cmd->SetGraphicsRootShaderResourceView(1, pbr_lamps_gpu);
        cmd->SetGraphicsRootShaderResourceView(22, pbr_bounds_gpu);
        cmd->SetGraphicsRootShaderResourceView(3, water_gpu);
        cmd->SetGraphicsRootShaderResourceView(4, fx_gpu);
        cmd->SetGraphicsRootDescriptorTable(5, water_impact_.scene_table());
        cmd->SetGraphicsRootDescriptorTable(6, default_white_tex_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(7, do_planar_refl ? reflection_target.srv.gpu : default_white_tex_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(8, ocean_spectrum_.scene_table());
        cmd->SetGraphicsRootDescriptorTable(11, ocean_spectrum_.foam_table());
        cmd->SetGraphicsRootDescriptorTable(9, atmosphere_luts_.table());
        cmd->SetGraphicsRootDescriptorTable(12, environment_atlas_.srv());
        cmd->SetGraphicsRootDescriptorTable(13, environment_dfg_tex_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(16, galactic_srv);
        cmd->SetGraphicsRootDescriptorTable(17, sky_table);
        cmd->SetGraphicsRootDescriptorTable(19, sky_view_table);
        cmd->SetGraphicsRootDescriptorTable(21, fixture_shadow_srv);
        bind_surface_maps({});
        if (main_proj_cb_gpu != 0) cmd->SetGraphicsRootConstantBufferView(24, main_proj_cb_gpu);
        for (uint32_t k = 0; k < 4u; ++k) {
            // A projector may use the IMAG target that this pass is currently writing.
            const auto source = main_proj_video_srvs[k];
            cmd->SetGraphicsRootDescriptorTable(25u + k, draw_imag && source.ptr == imag_color_.srv.gpu.ptr
                ? default_black_tex_.srv.gpu : source);
            cmd->SetGraphicsRootDescriptorTable(29u + k, main_proj_depth_srvs[k]);
        }
        cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
    };
    const auto capture_refraction = [&] {
        // The reference draws a separate scene at the refraction target's resolution and model LOD.
        const auto capture_cb = write_frame_cb(view, water_capture_proj, water_capture_view_proj,
            refraction_target.width(), refraction_target.height(), cam_eye, glm::vec4(0.0f, water_y, 0.0f, 0.0f));
        gather_pbr_batches(Frustum::from_view_proj(water_capture_view_proj), false, FixtureLodPass::Refraction,
            shadow_batches_scratch_, shadow_mesh_instances_scratch_, nullptr,
            shadow_fallback_nozzles_scratch_, shadow_fallback_lamps_scratch_, nullptr, nullptr);
        refraction_target.begin_capture(cmd);
        bind_scene_globals(capture_cb);
        cmd->SetPipelineState(pipelines_.pso_sky_refl.Get());
        cmd->DrawInstanced(3, 1, 0, 0);
        ++draw_calls;
        if (draw_stars) {
            cmd->SetGraphicsRootShaderResourceView(15, night_stars_.address());
            cmd->SetPipelineState(pipelines_.pso_star_catalog_refl.Get());
            cmd->DrawInstanced(6, night_stars_.count(), 0, 0);
            ++draw_calls;
        }
        if (!shadow_batches_scratch_.empty()) {
            draw_pbr_batches(shadow_batches_scratch_, false, false, false, false, true, false);
            draw_pbr_batches(shadow_batches_scratch_, false, false, false, false, true, true);
        }
        draw_video_walls(true, false, false);
        draw_fountain_water(capture_cb, water_capture_view_proj, true, in.is_offline_export, 1.0f, WaterPass::Capture);
        draw_fluid_fx(true);
        draw_calls += precipitation_.draw(cmd, precipitation, view, water_capture_proj, cam_eye, water_y,
                                          refraction_target.height(), PrecipitationTargets::ColorOnly);
        refraction_target.end_capture(cmd);
    };
    const auto update_capture_history = [&] {
        if (!water_captures.refraction && !water_captures.reflection) return;
        water_capture_.captured(water_time, water_captures);
        water_capture_view_proj_ = water_capture_view_proj;
        water_capture_mirror_ = do_planar_refl;
        water_capture_sky_ = environment_enabled;
    };
    if (in.advance_offline_history) {
        // Advance state shared by later real frames and leave the display-size scene to interpolation.
        if (water_captures.refraction) capture_refraction();
        update_capture_history();
        if (arena_exhausted) {
        cmd->Close();
        out_error = "DX12 frame upload arena exhausted during render pass";
        return false;
    }
    if (!submit_commands()) return false;
        const auto off_fence = dev_.signal_frame(frame_idx);
        if (!off_fence) {
            out_error = hr_to_string(dev_.frame_signal_error(), "DX12 offline frame queue Signal");
            return false;
        }
        video_lease_guard.commit(off_fence);
        previous_rain_dim_ = rain_ripple;
        return true;
    }

    /* ---------------- PASS 1.6: Optional On-Demand Live CameraSwitcher IMAG Target (<=960x540, 0ms when unused!) ---------------- */
    if (imag_requested && !is_cad && imag_color_.resource && imag_depth_.resource) {
        const CameraState& icam = in.live_imag_camera ? *in.live_imag_camera : *in.camera;
        const float iaspect = static_cast<float>(imag_color_.width) / static_cast<float>(std::max(1u, imag_color_.height));
        const glm::mat4 iview = icam.view_matrix();
        const glm::mat4 iproj = icam.projection_matrix(iaspect, false);
        const glm::mat4 ivp = iproj * iview;
        const auto imag_cb = write_frame_cb(iview, iproj, ivp, imag_color_.width, imag_color_.height, icam.eye(),
                                            glm::vec4(0.0f, water_y, 0.0f, 0.0f));
        transition_resource(cmd, imag_color_.resource.Get(), imag_color_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
        transition_resource(cmd, imag_depth_.resource.Get(), imag_depth_.state, D3D12_RESOURCE_STATE_DEPTH_WRITE);
        const D3D12_VIEWPORT ivp_rect{0.0f, 0.0f, static_cast<float>(imag_color_.width), static_cast<float>(imag_color_.height), 0.0f, 1.0f};
        const D3D12_RECT isc{0, 0, static_cast<LONG>(imag_color_.width), static_cast<LONG>(imag_color_.height)};
        cmd->RSSetViewports(1, &ivp_rect);
        cmd->RSSetScissorRects(1, &isc);
        cmd->OMSetRenderTargets(1, &imag_color_.rtv.cpu, FALSE, &imag_depth_.dsv.cpu);
        const float izero[4] = {0.0f, 0.0f, 0.0f, 1.0f};
        cmd->ClearRenderTargetView(imag_color_.rtv.cpu, izero, 0, nullptr);
        cmd->ClearDepthStencilView(imag_depth_.dsv.cpu, D3D12_CLEAR_FLAG_DEPTH, 1.0f, 0, 0, nullptr);
        bind_scene_globals(imag_cb, true);
        cmd->SetPipelineState(pipelines_.pso_sky_refl.Get());
        cmd->DrawInstanced(3, 1, 0, 0);
        ++draw_calls;
        if (!pbr_batches.empty()) {
            draw_pbr_batches(pbr_batches, false, false, false, false, true, false);
        }
        draw_fountain_water(imag_cb, ivp, true, true, 0.35f, WaterPass::Capture);
        draw_fluid_fx(true);
        transition_resource(cmd, imag_color_.resource.Get(), imag_color_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    }

    /* Pre-capture refraction target BEFORE Main Pass so custom architectural pools, ocean, AND ps_fx soft fade all read gOceanScene/gOceanDepth cleanly! */
    if (has_any_water && water_captures.refraction) {
        capture_refraction();
    }
    if (has_any_water) {
        update_capture_history();
    }

    auto set_post_cb = [&](const PostCBData& pcb) {
        const auto a = arena.allocate(sizeof(PostCBData), 256);
        if (!a.cpu_ptr) {
            arena_exhausted = true;
            return false;
        }
        std::memcpy(a.cpu_ptr, &pcb, sizeof(PostCBData));
        cmd->SetGraphicsRootConstantBufferView(0, a.gpu_addr);
        return true;
    };
    const auto set_post_target = [&](D3D12_CPU_DESCRIPTOR_HANDLE target, uint32_t width, uint32_t height) {
        D3D12_VIEWPORT viewport{0, 0, static_cast<float>(width), static_cast<float>(height), 0, 1};
        D3D12_RECT scissor{0, 0, static_cast<LONG>(width), static_cast<LONG>(height)};
        cmd->RSSetViewports(1, &viewport);
        cmd->RSSetScissorRects(1, &scissor);
        cmd->OMSetRenderTargets(1, &target, FALSE, nullptr);
    };

    float wipe_t = 1.0f;
    const int render_mode = in.env->render_mode;
    const int wipe_from = in.env->prev_render_mode;
    if (!is_cad && !is_hdr && !in.is_offline_export && !in.preview_cut && wipe_from != render_mode) {
        if (in.env->render_mode_wipe_override >= 0.0f) {
            wipe_t = std::clamp(in.env->render_mode_wipe_override, 0.0f, 1.0f);
        } else if (in.env->render_mode_wipe_start_s >= 0.0) {
            const auto now_s = std::chrono::duration<double>(t0.time_since_epoch()).count();
            wipe_t = std::clamp(static_cast<float>((now_s - in.env->render_mode_wipe_start_s) / 0.42), 0.0f, 1.0f);
        }
    }
    // FSR1's scene-linear RCAS owns upscale_b_. FG owns hudless_copy_. Reuse whichever is idle.
    RenderTarget2D* wipe_storage = nullptr;
    if (wipe_t < 0.999f) {
        if (display_fsr || up_st.backend != ActiveUpscalerBackend::BuiltInFsr1) {
            wipe_storage = &upscale_b_;
        } else if (!frame_gen_.is_fg_active()) {
            wipe_storage = &hudless_copy_;
        }
    }
    if (mode_wipe_snapshot_ != wipe_storage || mode_wipe_from_ != wipe_from || mode_wipe_to_ != render_mode) {
        mode_wipe_snapshot_ = nullptr;
    }
    if (wipe_storage && !mode_wipe_snapshot_ && has_prev_vp_ &&
        mode_wipe_scene_.mode >= 0 && mode_wipe_scene_.mode != render_mode) {
        // Only at switch start, tone-map the previous scene before any scene targets are overwritten.
        // The top-left half-size rectangle of the existing target needs no new resource or GPU wait.
        const uint32_t width = (wipe_storage->width + 1u) / 2u;
        const uint32_t height = (wipe_storage->height + 1u) / 2u;
        transition_resource(cmd, wipe_storage->resource.Get(), wipe_storage->state, D3D12_RESOURCE_STATE_RENDER_TARGET);
        transition_resource(cmd, scene_hdr_.resource.Get(), scene_hdr_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
        transition_resource(cmd, scene_depth_.resource.Get(), scene_depth_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
        cmd->SetGraphicsRootSignature(pipelines_.post_root_sig.Get());
        cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        set_post_target(wipe_storage->rtv.cpu, width, height);
        PostCBData pcb{};
        pcb.input_size = glm::vec4(scene_hdr_.width, scene_hdr_.height, 1.0f / scene_hdr_.width, 1.0f / scene_hdr_.height);
        pcb.output_size = glm::vec4(width, height, 1.0f / width, 1.0f / height);
        pcb.params0 = glm::vec4(1.0f, mode_wipe_scene_.bloom, 0.0f, 1.0f);
        pcb.params1.w = 1.0f;
        pcb.cam_pos_mode = glm::vec4(mode_wipe_scene_.eye, 0.0f);
        pcb.inv_view_proj = glm::inverse(prev_view_proj_);
        pcb.lamp_info = glm::vec4(mode_wipe_scene_.brush ? 1.0f : 0.0f,
            mode_wipe_scene_.sunrays ? 1.0f : 0.0f, 1.0f, static_cast<float>(mode_wipe_scene_.mode));
        if (set_post_cb(pcb)) {
            cmd->SetGraphicsRootDescriptorTable(1, scene_hdr_.srv.gpu);
            cmd->SetGraphicsRootDescriptorTable(2, mode_wipe_scene_.bloom > 0.0f ? bloom_a_.srv.gpu : default_black_tex_.srv.gpu);
            cmd->SetGraphicsRootDescriptorTable(3, volumetric_rt_.srv.gpu);
            cmd->SetGraphicsRootDescriptorTable(4, scene_depth_.srv.gpu);
            cmd->SetGraphicsRootDescriptorTable(6, default_black_tex_.srv.gpu);
            cmd->SetGraphicsRootDescriptorTable(8, mode_wipe_scene_.sunrays ? painter_sunrays_.srv.gpu : default_black_tex_.srv.gpu);
            cmd->SetGraphicsRootDescriptorTable(9, scene_hdr_.srv.gpu);
            cmd->SetPipelineState(wipe_storage == &upscale_b_ ? pipelines_.pso_tonemap_hdr.Get() : pipelines_.pso_tonemap_sdr.Get());
            cmd->DrawInstanced(3, 1, 0, 0);
            ++draw_calls;
            mode_wipe_snapshot_ = wipe_storage;
            mode_wipe_from_ = wipe_from;
            mode_wipe_to_ = render_mode;
        }
        transition_resource(cmd, wipe_storage->resource.Get(), wipe_storage->state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    }

    /* ---------------- PASS 2-6: Main Scene HDR, with optional temporal inputs ---------------- */
    gpu_mark(GpuPassPoint::MirrorsAndShadows);
    mark_render_stage(in.stage_timing, RenderStage::ShadowsAndMirror);
    transition_resource(cmd, scene_hdr_.resource.Get(), scene_hdr_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
    if (scene_motion_data) {
        transition_resource(cmd, motion_vectors_.resource.Get(), motion_vectors_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
        transition_resource(cmd, reactive_mask_.resource.Get(), reactive_mask_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
    }
    transition_resource(cmd, scene_depth_.resource.Get(), scene_depth_.state, D3D12_RESOURCE_STATE_DEPTH_WRITE);

    D3D12_VIEWPORT mvp{0.0f, 0.0f, static_cast<float>(up_st.render_width), static_cast<float>(up_st.render_height), 0.0f, 1.0f};
    D3D12_RECT msc{0, 0, static_cast<LONG>(up_st.render_width), static_cast<LONG>(up_st.render_height)};
    cmd->RSSetViewports(1, &mvp);
    cmd->RSSetScissorRects(1, &msc);

    D3D12_CPU_DESCRIPTOR_HANDLE mrt_rtvs[3] = {scene_hdr_.rtv.cpu, motion_vectors_.rtv.cpu, reactive_mask_.rtv.cpu};
    const uint32_t scene_target_count = scene_motion_data ? 3u : 1u;
    cmd->OMSetRenderTargets(scene_target_count, mrt_rtvs, FALSE, &scene_depth_.dsv.cpu);
    const float clear_zero[4] = {0.0f, 0.0f, 0.0f, 0.0f};
    cmd->ClearRenderTargetView(scene_hdr_.rtv.cpu, clear_zero, 0, nullptr);
    if (scene_motion_data) {
        cmd->ClearRenderTargetView(motion_vectors_.rtv.cpu, clear_zero, 0, nullptr);
        cmd->ClearRenderTargetView(reactive_mask_.rtv.cpu, clear_zero, 0, nullptr);
    }
    cmd->ClearDepthStencilView(scene_depth_.dsv.cpu, D3D12_CLEAR_FLAG_DEPTH, 1.0f, 0, 0, nullptr);

    bind_scene_globals(main_fcb_gpu);
    if (has_any_water && refraction_target.initialized()) {
        cmd->SetGraphicsRootDescriptorTable(10, refraction_target.scene_table());
    }

    /* Pass 2: Sky Dome */
    cmd->SetPipelineState(scene_motion_data ? pipelines_.pso_sky.Get() : pipelines_.pso_sky_refl.Get());
    cmd->DrawInstanced(3, 1, 0, 0);
    ++draw_calls;
    if (draw_stars) {
        cmd->SetGraphicsRootShaderResourceView(15, night_stars_.address());
        cmd->SetPipelineState(scene_motion_data ? pipelines_.pso_star_catalog.Get() : pipelines_.pso_star_catalog_refl.Get());
        cmd->DrawInstanced(6, night_stars_.count(), 0, 0);
        ++draw_calls;
    }

    /* Pass 3: Instanced PBR Device Models + Textured Scene Assets (Front-to-Back) */
    gpu_mark(GpuPassPoint::Sky);
    if (!pbr_batches.empty()) {
        // Resolve the same opaque coverage first on dense rigs. Depth-equal shading
        // keeps submission order for coincident faces and avoids lighting hidden fragments.
        constexpr uint32_t dense_light_count = 128;
        if (!is_cad && lamp_count >= dense_light_count) {
            cmd->OMSetRenderTargets(0, nullptr, FALSE, &scene_depth_.dsv.cpu);
            draw_pbr_batches(pbr_batches, scene_motion_data, false, true, false, false, false);
            cmd->OMSetRenderTargets(scene_target_count, mrt_rtvs, FALSE, &scene_depth_.dsv.cpu);
            draw_pbr_batches(pbr_batches, scene_motion_data, false, false, true, true, false);
        } else {
            draw_pbr_batches(pbr_batches, scene_motion_data, false, false, false, true, false);
        }
        draw_pbr_batches(pbr_batches, scene_motion_data, false, false, false, true, true);
    }
    draw_video_walls(false, false, false);

    /* Pass 3.5: Depth-Tested GPU Instanced Visual Proxies (Projectors, Lasers, Fireworks, Drone Pads, Fill Lights) */
    if (!in.live_mode && !in.is_offline_export && !in.timeline_playing && in.overlays.show_overlays && proxy_box_mesh_.index_count > 0) {
        proxy_instances_scratch_.clear();
        auto push_proxy = [&](const glm::vec3& pos, const glm::vec3& rot_deg, const glm::vec3& sz,
                              const glm::vec3& tint, bool selected, float emissive_gain) {
            glm::mat4 m = glm::translate(glm::mat4(1.0f), pos);
            m = glm::rotate(m, glm::radians(rot_deg.y), glm::vec3(0.0f, 1.0f, 0.0f));
            m = glm::rotate(m, glm::radians(rot_deg.x), glm::vec3(1.0f, 0.0f, 0.0f));
            m = glm::rotate(m, glm::radians(rot_deg.z), glm::vec3(0.0f, 0.0f, 1.0f));
            m = glm::scale(m, sz);
            GpuPbrInstance inst{};
            inst.world = m;
            inst.prev_world = m;
            inst.tint_flags = glm::vec4(tint, selected ? 1.0f : 0.0f);
            inst.emissive_rgba = glm::vec4(tint, emissive_gain);
            proxy_instances_scratch_.push_back(inst);
        };
        if (in.visual_scene) {
            if (in.categories.projectors) {
                for (const auto& pr : in.visual_scene->projectors) {
                    const bool sel = (in.selected_visual_object.role == "video-projector" && in.selected_visual_object.id == pr.id);
                    push_proxy(pr.position, pr.rotation_deg, {0.72f, 0.44f, 0.88f},
                               sel ? glm::vec3(0.0f, 0.90f, 1.0f) : glm::vec3(0.26f, 0.78f, 0.96f), sel, sel ? 1.2f : 0.35f);
                }
            }
            if (in.categories.lasers) {
                for (const auto& ll : in.visual_scene->laser_locators) {
                    const bool sel = (in.selected_visual_object.role == "laser-point" && in.selected_visual_object.id == ll.id);
                    push_proxy(ll.position, ll.rotation_deg, {0.46f, 0.36f, 0.54f},
                               sel ? glm::vec3(0.0f, 0.92f, 1.0f) : glm::vec3(0.18f, 0.95f, 0.50f), sel, sel ? 1.2f : 0.38f);
                }
            }
            if (in.categories.fireworks) {
                for (const auto& fl : in.visual_scene->firework_locators) {
                    const bool sel = (in.selected_visual_object.role == "firework-point" && in.selected_visual_object.id == fl.id);
                    push_proxy(fl.position + glm::vec3(0.0f, 0.25f, 0.0f), fl.rotation_deg, {0.82f, 0.52f, 0.64f},
                               sel ? glm::vec3(0.0f, 0.92f, 1.0f) : glm::vec3(0.98f, 0.68f, 0.20f), sel, sel ? 1.2f : 0.35f);
                }
            }
            if (in.categories.drones) {
                for (const auto& dl : in.visual_scene->drone_locators) {
                    const bool sel = (in.selected_visual_object.role == "drone-point" && in.selected_visual_object.id == dl.id);
                    push_proxy(dl.position + glm::vec3(0.0f, 0.06f, 0.0f), dl.rotation_deg, {1.4f, 0.12f, 1.4f},
                               sel ? glm::vec3(0.0f, 0.92f, 1.0f) : glm::vec3(0.28f, 0.80f, 0.96f), sel, sel ? 1.1f : 0.28f);
                }
            }
        }
        if (in.categories.lights && in.virtual_fill_points) {
            for (const auto& fp : *in.virtual_fill_points) {
                const bool sel = (in.selected_visual_object.role == "fill-light" && in.selected_visual_object.id == fp.id);
                push_proxy(fp.position, {0.0f, 45.0f, 0.0f}, {0.42f, 0.42f, 0.42f},
                           sel ? glm::vec3(0.0f, 0.92f, 1.0f) : glm::vec3(1.0f, 0.86f, 0.38f), sel, sel ? 1.3f : 0.45f);
            }
        }
        if (!proxy_instances_scratch_.empty()) {
            const auto proxy_gpu = upload_array(proxy_instances_scratch_.data(), proxy_instances_scratch_.size(), sizeof(GpuPbrInstance));
            if (proxy_gpu != 0) {
                cmd->SetPipelineState(scene_motion_data ? pipelines_.pso_pbr.Get() : pipelines_.pso_pbr_refl.Get());
                cmd->SetGraphicsRootShaderResourceView(2, proxy_gpu);
                cmd->SetGraphicsRootDescriptorTable(6, default_white_tex_.srv.gpu);
                bind_surface_maps({});
                cmd->IASetVertexBuffers(0, 1, &proxy_box_mesh_.vbv);
                cmd->IASetIndexBuffer(&proxy_box_mesh_.ibv);
                cmd->DrawIndexedInstanced(proxy_box_mesh_.index_count, static_cast<uint32_t>(proxy_instances_scratch_.size()), 0, 0, 0);
                ++draw_calls;
            }
        }
    }

    /* Pass 4: depth-aware ocean refraction and planar mirror composition. */
    gpu_mark(GpuPassPoint::MainModels);
    if (draw_water) {
        cmd->SetPipelineState(scene_motion_data ? pipelines_.pso_ocean.Get() : pipelines_.pso_ocean_color.Get());
        cmd->SetGraphicsRootDescriptorTable(8, ocean_spectrum_.scene_table());
        cmd->SetGraphicsRootDescriptorTable(10, refraction_target.scene_table());
        cmd->SetGraphicsRootDescriptorTable(11, ocean_spectrum_.foam_table());
        cmd->SetGraphicsRootDescriptorTable(20, imported_normal ? imported_water_normal_tex_.srv.gpu : default_white_tex_.srv.gpu);
        cmd->IASetVertexBuffers(0, 1, &ocean_mesh_.vbv);
        cmd->IASetIndexBuffer(&ocean_mesh_.ibv);
        cmd->DrawIndexedInstanced(ocean_mesh_.index_count, 1, 0, 0, 0);
        ++draw_calls;
    }

    /* Pass 5: Fountain Water Jets & Core Ribbons (Additive HDR / Mode 1 Premul + Real RT1 MV + Reactive Mask) */
    gpu_mark(GpuPassPoint::RefractionAndOcean);
    gpu_water_fx_mark(WaterFxPoint::Begin);
    const uint32_t wfx_draws_before = draw_calls;
    draw_fountain_water(main_fcb_gpu, vp, !scene_motion_data, true, 1.0f, WaterPass::Main);

    /* Pass 6: Flame, mist, AirShooter vapour, firework/laser segments, projector cones, then precipitation. */
    draw_fluid_fx(!scene_motion_data, trace_gpu);
    draw_firework_smoke(!scene_motion_data);
    draw_drone_leds(!scene_motion_data);
    draw_visual_segments(!scene_motion_data);
    draw_laser_fans(!scene_motion_data);
    draw_projector_beams(!scene_motion_data);
    /* Pass 6.2: Boat Oarsmen AA Flow-Ribbon Rails & Blueprint Ghost Formation (zero draw calls when inactive!) */
    if (!in.spatial_flow_ribbons.empty()) {
        const auto rib_gpu = upload_array(in.spatial_flow_ribbons.data(), in.spatial_flow_ribbons.size(), sizeof(GpuWaterBillboard));
        if (rib_gpu != 0) {
            cmd->SetPipelineState(scene_motion_data ? pipelines_.pso_visual_segment.Get() : pipelines_.pso_visual_segment_refl.Get());
            cmd->IASetVertexBuffers(0, 0, nullptr);
            cmd->IASetIndexBuffer(nullptr);
            cmd->SetGraphicsRootShaderResourceView(3, rib_gpu);
            cmd->DrawInstanced(6, static_cast<uint32_t>(in.spatial_flow_ribbons.size()), 0, 0);
            ++draw_calls;
            cmd->SetGraphicsRootShaderResourceView(3, water_gpu);
        }
    }
    if (!in.spatial_ghost_instances.empty() && pipelines_.pso_pbr_blueprint && fallback_nozzle_mesh_.index_count > 0) {
        const auto ghost_gpu = upload_array(in.spatial_ghost_instances.data(), in.spatial_ghost_instances.size(), sizeof(GpuPbrInstance));
        if (ghost_gpu != 0) {
            cmd->SetPipelineState(scene_motion_data ? pipelines_.pso_pbr_blueprint.Get() : pipelines_.pso_pbr_blueprint_color.Get());
            cmd->SetGraphicsRootShaderResourceView(2, ghost_gpu);
            cmd->IASetVertexBuffers(0, 1, &fallback_nozzle_mesh_.vbv);
            cmd->IASetIndexBuffer(&fallback_nozzle_mesh_.ibv);
            cmd->DrawIndexedInstanced(fallback_nozzle_mesh_.index_count, static_cast<uint32_t>(in.spatial_ghost_instances.size()), 0, 0, 0);
            ++draw_calls;
        }
    }
    gpu_water_fx_mark(WaterFxPoint::AfterDroneLed);

    const auto precipitation_targets = scene_motion_data ? PrecipitationTargets::ColorAndMotion : PrecipitationTargets::ColorOnly;
    draw_calls += precipitation_.draw(cmd, precipitation, view, proj, cam_eye, water_y,
                                      up_st.render_height, precipitation_targets);
    gpu_water_fx_mark(WaterFxPoint::AfterPrecipitation);
    /* Pass 6.5: Translucent Blueprint Hologram Pass for Selected & Pre-Selected Devices (0 draw calls when empty!) */
    if (!blueprint_batches_scratch_.empty() && pipelines_.pso_pbr_blueprint && pipelines_.pso_pbr_blueprint_xray) {
        bind_scene_globals(main_fcb_gpu);
        // 1. Subtle X-Ray silhouette behind underwater/occluding geometry (DepthFunc=GREATER)
        cmd->SetPipelineState(scene_motion_data ? pipelines_.pso_pbr_blueprint_xray.Get() : pipelines_.pso_pbr_blueprint_xray_color.Get());
        for (const auto& b : blueprint_batches_scratch_) {
            cmd->SetGraphicsRootShaderResourceView(2, b.instances_gpu);
            cmd->IASetVertexBuffers(0, 1, &b.mesh->vbv);
            cmd->IASetIndexBuffer(&b.mesh->ibv);
            cmd->DrawIndexedInstanced(b.mesh->index_count, b.instance_count, 0, 0, 0);
            ++draw_calls;
        }
        // 2. Crisp front-visible translucent Blueprint body + Fresnel + drafting grid (DepthFunc=LESS_EQUAL)
        cmd->SetPipelineState(scene_motion_data ? pipelines_.pso_pbr_blueprint.Get() : pipelines_.pso_pbr_blueprint_color.Get());
        for (const auto& b : blueprint_batches_scratch_) {
            cmd->SetGraphicsRootShaderResourceView(2, b.instances_gpu);
            cmd->IASetVertexBuffers(0, 1, &b.mesh->vbv);
            cmd->IASetIndexBuffer(&b.mesh->ibv);
            cmd->DrawIndexedInstanced(b.mesh->index_count, b.instance_count, 0, 0, 0);
            ++draw_calls;
        }
    }
    const uint32_t water_fx_draws = draw_calls - wfx_draws_before;
    transition_resource(cmd, scene_depth_.resource.Get(), scene_depth_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    if (has_laser_surf && laser_surf_gpu != 0 && laser_surf_count > 0 && pipelines_.pso_laser_surface) {
        cmd->SetGraphicsRootSignature(pipelines_.post_root_sig.Get());
        cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        cmd->RSSetViewports(1, &mvp);
        cmd->RSSetScissorRects(1, &msc);
        cmd->OMSetRenderTargets(1, &scene_hdr_.rtv.cpu, FALSE, nullptr);
        PostCBData spcb{};
        spcb.input_size = glm::vec4(up_st.render_width, up_st.render_height, 1.0f / up_st.render_width, 1.0f / up_st.render_height);
        spcb.output_size = spcb.input_size;
        spcb.cam_pos_mode = glm::vec4(cam_eye, 0.0f);
        spcb.inv_view_proj = inv_vp;
        spcb.volume_view_proj = vp;
        set_post_cb(spcb);
        cmd->SetGraphicsRootDescriptorTable(4, scene_depth_.srv.gpu);
        cmd->SetGraphicsRootShaderResourceView(5, laser_surf_gpu);
        cmd->SetPipelineState(pipelines_.pso_laser_surface.Get());
        cmd->DrawInstanced(6, laser_surf_count, 0, 0);
        ++draw_calls;
    }
    transition_resource(cmd, scene_hdr_.resource.Get(), scene_hdr_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    if (scene_motion_data) {
        transition_resource(cmd, motion_vectors_.resource.Get(), motion_vectors_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
        transition_resource(cmd, reactive_mask_.resource.Get(), reactive_mask_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    }
    gpu_water_fx_mark(WaterFxPoint::AfterBarriers);

    /* ---------------- PASS 7: Volumetric Lamp Atmosphere ---------------- */
    gpu_mark(GpuPassPoint::WaterAndFx);
    mark_render_stage(in.stage_timing, RenderStage::MainScene);

    cmd->SetGraphicsRootSignature(pipelines_.post_root_sig.Get());
    cmd->SetGraphicsRootShaderResourceView(5, lamps_gpu);
    cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);

    {
        transition_resource(cmd, volumetric_rt_.resource.Get(), volumetric_rt_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
        const float clear_volume[4] = {};
        cmd->ClearRenderTargetView(volumetric_rt_.rtv.cpu, clear_volume, 0, nullptr);
        const auto& policy = in.env->lighting_policy;
        if (lamp_count > 0 && !is_cad && in.env->atmosphere_enabled && policy.volume_response > 0.0f) {
            const float width = static_cast<float>(volumetric_rt_.width);
            const float height = static_cast<float>(volumetric_rt_.height);
            D3D12_VIEWPORT hvp{0, 0, width, height, 0, 1};
            D3D12_RECT hsc{0, 0, static_cast<LONG>(volumetric_rt_.width), static_cast<LONG>(volumetric_rt_.height)};
            cmd->RSSetViewports(1, &hvp);
            cmd->RSSetScissorRects(1, &hsc);
            cmd->OMSetRenderTargets(1, &volumetric_rt_.rtv.cpu, FALSE, nullptr);
            PostCBData pcb{};
            pcb.input_size = glm::vec4(up_st.render_width, up_st.render_height, 1.0f / up_st.render_width, 1.0f / up_st.render_height);
            pcb.output_size = glm::vec4(width, height, 1.0f / width, 1.0f / height);
            pcb.cam_pos_mode = glm::vec4(cam_eye, 0.0f);
            pcb.inv_view_proj = inv_vp;
            pcb.volume_view_proj = vp;
            pcb.lamp_info = glm::vec4(std::min({policy.outer_degrees * kDegToRad, 0.4f,
                                               std::max(0.04f, policy.inner_degrees * kDegToRad * 0.55f)}),
                                      policy.volume_response, 0.0f,
                                      is_cad ? 0.0f : static_cast<float>(in.env->render_mode));
            pcb.rim_light_dir_and_flags = glm::vec4(
                0.0f, 0.0f, (!is_cad && shadow_depth_.resource) ? 1.0f : 0.0f, in.look->daylight);
            pcb.shadow_view_proj = light_vp;
            set_post_cb(pcb);
            cmd->SetGraphicsRootDescriptorTable(4, scene_depth_.srv.gpu);
            cmd->SetGraphicsRootDescriptorTable(6, shadow_depth_.resource ? shadow_depth_.srv.gpu : default_white_tex_.srv.gpu);
            cmd->SetPipelineState(pipelines_.pso_volumetric.Get());
            constexpr uint32_t proxy_vertices = 16 * 12; // Two side triangles and two end caps per segment.
            cmd->DrawInstanced(proxy_vertices, lamp_count, 0, 0);
            ++draw_calls;
        }
        transition_resource(cmd, volumetric_rt_.resource.Get(), volumetric_rt_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    }

    glm::vec2 sun_ndc(0.0f);
    // A skyless inspection view must be invariant to the viewport token.
    // Only atmospherically lit environments use the local exposure pyramid.
    const bool photographic = environment_enabled && !use_ortho && render_mode == 0 &&
                              !in.orbit_preview && !in.quality->live_performance_mode;
    const bool shafts = photographic && in.quality->bloom && in.look->sun.y > 0.0f && in.look->sun.y < 0.55f;
    bool run_painter_sunrays = false;
    if ((painter_mode || shafts) && environment_enabled && !use_ortho && in.look->daylight > 0.02f) {
        const glm::vec4 sun_clip = vp * glm::vec4(cam_eye + in.look->sun * 1000.0f, 1.0f);
        const float clip_margin = sun_clip.w * 1.35f;
        run_painter_sunrays = sun_clip.w > 1e-5f &&
            std::abs(sun_clip.x) < clip_margin && std::abs(sun_clip.y) < clip_margin;
        if (run_painter_sunrays) sun_ndc = glm::vec2(sun_clip) / sun_clip.w;
    }
    if (run_painter_sunrays) {
        auto& target = painter_sunrays_;
        transition_resource(cmd, target.resource.Get(), target.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
        const D3D12_VIEWPORT viewport{0, 0, float(target.width), float(target.height), 0, 1};
        const D3D12_RECT scissor{0, 0, static_cast<LONG>(target.width), static_cast<LONG>(target.height)};
        cmd->RSSetViewports(1, &viewport);
        cmd->RSSetScissorRects(1, &scissor);
        cmd->OMSetRenderTargets(1, &target.rtv.cpu, FALSE, nullptr);
        PostCBData pcb{};
        pcb.input_size = glm::vec4(scene_hdr_.width, scene_hdr_.height, 0.0f, 0.0f);
        pcb.output_size = glm::vec4(target.width, target.height, 0.0f, 0.0f);
        const float scattering = shafts ? std::clamp(1.0f - in.look->sun.y * 1.82f, 0.0f, 1.0f) : 1.0f;
        pcb.params0 = glm::vec4(sun_ndc.x * 0.5f + 0.5f, 0.5f - sun_ndc.y * 0.5f,
                                in.look->daylight * scattering, shafts ? 1.0f : 0.0f);
        set_post_cb(pcb);
        cmd->SetGraphicsRootDescriptorTable(1, scene_hdr_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(4, scene_depth_.srv.gpu);
        cmd->SetPipelineState(pipelines_.pso_painter_sunrays.Get());
        cmd->DrawInstanced(3, 1, 0, 0);
        ++draw_calls;
        transition_resource(cmd, target.resource.Get(), target.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
    }

    /* ---------------- PASS 8: CoD:AW 13-Tap Downsample + 9-Tap Tent Upsample Bloom (CPU-skipped in Mode 1!) ---------------- */
    gpu_mark(GpuPassPoint::Atmosphere);
    const bool run_bloom = in.quality->bloom && !is_cad && in.env->render_mode != 1;
    if (run_bloom) {
        PostCBData pcb{};
        auto draw_bloom = [&](RenderTarget2D& target, ID3D12PipelineState* pipeline, uint32_t src_w, uint32_t src_h) {
            const float width = static_cast<float>(target.width), height = static_cast<float>(target.height);
            pcb.input_size = glm::vec4(static_cast<float>(src_w), static_cast<float>(src_h),
                                       1.0f / static_cast<float>(std::max(1u, src_w)),
                                       1.0f / static_cast<float>(std::max(1u, src_h)));
            pcb.output_size = glm::vec4(width, height, 1.0f / width, 1.0f / height);
            const D3D12_VIEWPORT bvp{0, 0, width, height, 0, 1};
            const D3D12_RECT bsc{0, 0, static_cast<LONG>(target.width), static_cast<LONG>(target.height)};
            cmd->RSSetViewports(1, &bvp);
            cmd->RSSetScissorRects(1, &bsc);
            transition_resource(cmd, target.resource.Get(), target.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
            cmd->OMSetRenderTargets(1, &target.rtv.cpu, FALSE, nullptr);
            set_post_cb(pcb);
            cmd->SetPipelineState(pipeline);
            cmd->DrawInstanced(3, 1, 0, 0);
            ++draw_calls;
            transition_resource(cmd, target.resource.Get(), target.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
        };
        const auto& key = in.look->key_radiance;
        const float day_thresh = 0.95f + 0.85f * std::min(1.0f, (key.r + key.g + key.b) / 9.0f);
        // Petalwake src/core/pipeline.js, 25443ce (MIT), adapted to the native Karis prefilter.
        pcb.params1 = glm::vec4(painter_mode ? 0.85f : day_thresh * (photographic ? 0.68f : 1.0f),
                                painter_mode ? 0.16f : 0.08f, 0.0f, photographic ? 1.0f : 0.0f);
        cmd->SetGraphicsRootDescriptorTable(1, scene_hdr_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(2, volumetric_rt_.srv.gpu);
        draw_bloom(bloom_a_, pipelines_.pso_bloom_prefilter.Get(), scene_hdr_.width, scene_hdr_.height);

        // CoD:AW 13-tap Downsample chain into bloom_horizontal_[0..kBloomMipCount-1]
        const RenderTarget2D* down_src = &bloom_a_;
        for (size_t mip = 0; mip < kBloomMipCount; ++mip) {
            pcb.params1 = glm::vec4(1.0f, 0.0f, mip == 0 ? -2.0f : -1.0f, 0.0f);
            cmd->SetGraphicsRootDescriptorTable(1, down_src->srv.gpu);
            draw_bloom(bloom_horizontal_[mip], pipelines_.pso_bloom_blur.Get(), down_src->width, down_src->height);
            down_src = &bloom_horizontal_[mip];
        }
        // CoD:AW 9-tap Tent Upsample chain back up into bloom_vertical_[kBloomMipCount-2 .. 0]
        const RenderTarget2D* up_src = &bloom_horizontal_[kBloomMipCount - 1];
        for (int mip = static_cast<int>(kBloomMipCount) - 2; mip >= 0; --mip) {
            const size_t idx = static_cast<size_t>(mip);
            pcb.params1 = glm::vec4(1.15f, 0.72f, 0.85f, 0.0f);
            cmd->SetGraphicsRootDescriptorTable(1, up_src->srv.gpu);
            cmd->SetGraphicsRootDescriptorTable(2, bloom_horizontal_[idx].srv.gpu);
            draw_bloom(bloom_vertical_[idx], pipelines_.pso_bloom_blur.Get(), up_src->width, up_src->height);
            up_src = &bloom_vertical_[idx];
        }
        // Final fast scale pass into bloom_a_
        pcb.params1 = glm::vec4(photographic ? 1.90f : 1.65f, 0.0f, 1.0f, photographic ? 1.0f : 0.0f);
        cmd->SetGraphicsRootDescriptorTable(1, bloom_vertical_[0].srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(2, bloom_horizontal_[0].srv.gpu);
        draw_bloom(bloom_a_, pipelines_.pso_bloom_composite.Get(), bloom_vertical_[0].width, bloom_vertical_[0].height);
    }

    /* ---------------- PASS 9: Intel XeSS-SR OR Built-in HLSL FSR 1.0 (EASU + RCAS) ---------------- */
    RenderTarget2D* final_hdr_src = &scene_hdr_;
    bool xess_ok = false;
    if (temporal_sr) {
        // SDK execution reads these textures from compute. The post compositor samples them again below.
        auto set_sr_inputs = [&](D3D12_RESOURCE_STATES state) {
            for (auto* rt : {&scene_hdr_, &motion_vectors_, &scene_depth_})
                transition_resource(cmd, rt->resource.Get(), rt->state, state);
            if (fg_cfg.reactive_mask_enabled)
                transition_resource(cmd, reactive_mask_.resource.Get(), reactive_mask_.state, state);
        };
        set_sr_inputs(D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
        transition_resource(cmd, upscale_a_.resource.Get(), upscale_a_.state, D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
        xess_ok = upscaler_.execute_xess_sr(
            cmd,
            scene_hdr_.resource.Get(),
            motion_vectors_.resource.Get(),
            scene_depth_.resource.Get(),
            fg_cfg.reactive_mask_enabled ? reactive_mask_.resource.Get() : nullptr,
            upscale_a_.resource.Get(),
            jitter_px.x,
            jitter_px.y,
            !has_prev_vp_ || in.preview_cut);
        transition_resource(cmd, upscale_a_.resource.Get(), upscale_a_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
        set_sr_inputs(D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
        cmd->SetDescriptorHeaps(1, heaps);
        cmd->SetGraphicsRootSignature(pipelines_.post_root_sig.Get());
        cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        if (xess_ok) final_hdr_src = &upscale_a_;
        else if (mode_wipe_snapshot_ == &upscale_b_) mode_wipe_snapshot_ = nullptr;
    }
    if (!is_cad && !display_fsr && final_hdr_src == &scene_hdr_ &&
        (temporal_sr || up_st.backend == ActiveUpscalerBackend::BuiltInFsr1)) {
        D3D12_VIEWPORT uvp{0, 0, static_cast<float>(upscale_a_.width), static_cast<float>(upscale_a_.height), 0, 1};
        D3D12_RECT usc{0, 0, static_cast<LONG>(upscale_a_.width), static_cast<LONG>(upscale_a_.height)};
        cmd->RSSetViewports(1, &uvp);
        cmd->RSSetScissorRects(1, &usc);

        transition_resource(cmd, upscale_a_.resource.Get(), upscale_a_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
        cmd->OMSetRenderTargets(1, &upscale_a_.rtv.cpu, FALSE, nullptr);
        PostCBData pcb{};
        pcb.input_size = glm::vec4(up_st.render_width, up_st.render_height, 1.0f / up_st.render_width, 1.0f / up_st.render_height);
        pcb.output_size = glm::vec4(upscale_a_.width, upscale_a_.height, 1.0f / upscale_a_.width, 1.0f / upscale_a_.height);
        set_post_cb(pcb);
        cmd->SetGraphicsRootDescriptorTable(1, scene_hdr_.srv.gpu);
        cmd->SetPipelineState(pipelines_.pso_fsr_easu.Get());
        cmd->DrawInstanced(3, 1, 0, 0);
        ++draw_calls;
        transition_resource(cmd, upscale_a_.resource.Get(), upscale_a_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);

        transition_resource(cmd, upscale_b_.resource.Get(), upscale_b_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
        cmd->OMSetRenderTargets(1, &upscale_b_.rtv.cpu, FALSE, nullptr);
        pcb.input_size = pcb.output_size;
        pcb.params0 = glm::vec4(1.0f, 0.0f, up_st.rcas_sharpness, 1.0f);
        set_post_cb(pcb);
        cmd->SetGraphicsRootDescriptorTable(1, upscale_a_.srv.gpu);
        cmd->SetPipelineState(pipelines_.pso_fsr_rcas.Get());
        cmd->DrawInstanced(3, 1, 0, 0);
        ++draw_calls;
        transition_resource(cmd, upscale_b_.resource.Get(), upscale_b_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
        final_hdr_src = &upscale_b_;
    }

    /* ---------------- PASS 10: ACES Filmic SDR / scRGB FP16 HDR / Offline HDR10 Linear Composite ---------------- */
    gpu_mark(GpuPassPoint::BloomAndUpscale);
    // A successful XeSS frame already contains temporal AA. Use the native display encoding directly.
    const bool use_smaa = smaa_requested && !xess_ok;
    auto* swap_image = swapchain_.current_resource();
    auto& swap_state = swapchain_.current_state();
    const auto swap_rtv = swapchain_.current_rtv();
    const bool preview_pq = swapchain_.uses_pq();
    auto* backbuffer = preview_pq ? preview_hdr_linear_.resource.Get() : swap_image;
    auto& bb_state = preview_pq ? preview_hdr_linear_.state : swap_state;
    const auto bb_rtv = preview_pq ? preview_hdr_linear_.rtv : swap_rtv;
    transition_resource(cmd, backbuffer, bb_state, D3D12_RESOURCE_STATE_RENDER_TARGET);

    const auto encode_preview_pq = [&](D3D12_CPU_DESCRIPTOR_HANDLE rtv) {
        transition_resource(cmd, backbuffer, bb_state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
        cmd->SetGraphicsRootSignature(pipelines_.post_root_sig.Get());
        cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        set_post_target(rtv, swapchain_.width(), swapchain_.height());
        PostCBData pcb{};
        pcb.params0 = glm::vec4(80.0f, 10000.0f, 0.0f, 0.0f);
        set_post_cb(pcb);
        cmd->SetGraphicsRootDescriptorTable(1, preview_hdr_linear_.srv.gpu);
        cmd->SetPipelineState(pipelines_.pso_preview_hdr_pq.Get());
        cmd->DrawInstanced(3, 1, 0, 0);
        ++draw_calls;
    };

    const float white_nits = in.is_offline_export
                                 ? std::clamp(in.hdr_white_nits, 80.0f, 500.0f)
                                 : std::clamp(swapchain_.hdr_info().os_sdr_white_nits, 80.0f, 480.0f);
    const float sc_rgb_white = white_nits / 80.0f;
    const uint32_t tonemap_width = use_smaa ? smaa_width : swapchain_.width();
    const uint32_t tonemap_height = use_smaa ? smaa_height : swapchain_.height();
    auto tonemap_target = bb_rtv.cpu;
    if (use_smaa) {
        auto& working = smaa_.input();
        transition_resource(cmd, working.resource.Get(), working.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
        tonemap_target = working.rtv.cpu;
    }
    set_post_target(tonemap_target, tonemap_width, tonemap_height);
    const float bloom_strength = run_bloom ? (painter_mode ? 0.085f : 0.16f) : 0.0f;
    {
        PostCBData pcb{};
        pcb.input_size = glm::vec4(final_hdr_src->width, final_hdr_src->height, 1.0f / final_hdr_src->width, 1.0f / final_hdr_src->height);
        pcb.output_size = glm::vec4(tonemap_width, tonemap_height, 1.0f / tonemap_width, 1.0f / tonemap_height);
        const float peak_nits = std::max(white_nits * 1.5f, in.hdr_peak_nits);
        const float hdr_param = (is_hdr && in.is_offline_export) ? (peak_nits / white_nits) : sc_rgb_white;
        const float hdr_mode = is_hdr ? (in.is_offline_export ? 2.0f : 1.0f) : 0.0f;
        pcb.params0 = glm::vec4(1.0f, bloom_strength, up_st.rcas_sharpness, hdr_param);
        const float headroom = std::clamp(swapchain_.hdr_info().headroom, 1.0f, 16.0f);
        pcb.params1.x = headroom;
        pcb.params1.y = use_smaa ? 1.0f : 0.0f;
        if (mode_wipe_snapshot_) {
            const glm::vec2 extent(mode_wipe_snapshot_->width, mode_wipe_snapshot_->height);
            const glm::vec2 half_extent((mode_wipe_snapshot_->width + 1u) / 2u,
                                       (mode_wipe_snapshot_->height + 1u) / 2u);
            pcb.rim_light_dir_and_flags = glm::vec4((half_extent - 1.0f) / extent, glm::vec2(0.5f) / extent);
            pcb.params1.z = 1.0f;
        }
        pcb.params1.w = mode_wipe_snapshot_ ? wipe_t : 1.0f;
        pcb.cam_pos_mode = glm::vec4(cam_eye, hdr_mode);
        pcb.inv_view_proj = inv_vp;
        pcb.lamp_info = glm::vec4(painter_mode && in.env->soft_kuwahara ? 1.0f : 0.0f,
            run_painter_sunrays ? 1.0f : 0.0f, is_cad ? 0.0f : 1.0f,
            is_cad ? 0.0f : static_cast<float>(in.env->render_mode));
        set_post_cb(pcb);
        cmd->SetGraphicsRootDescriptorTable(1, final_hdr_src->srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(2, bloom_a_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(3, volumetric_rt_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(4, scene_depth_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(6, mode_wipe_snapshot_ ? mode_wipe_snapshot_->srv.gpu : default_black_tex_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(8, run_painter_sunrays ? painter_sunrays_.srv.gpu : default_black_tex_.srv.gpu);
        cmd->SetGraphicsRootDescriptorTable(9, scene_hdr_.srv.gpu);
        cmd->SetPipelineState(is_hdr || use_smaa ? pipelines_.pso_tonemap_hdr.Get() : pipelines_.pso_tonemap_sdr.Get());
        cmd->DrawInstanced(3, 1, 0, 0);
        ++draw_calls;
    }

    if (use_smaa) {
        smaa_.draw(cmd, smaa_area_tex_.srv.gpu, smaa_search_tex_.srv.gpu, bb_rtv.cpu,
                   swapchain_.width(), swapchain_.height(), is_hdr, sc_rgb_white, display_fsr);
        draw_calls += 3;
        cmd->SetGraphicsRootSignature(pipelines_.post_root_sig.Get());
        if (display_fsr) {
            auto& input = smaa_.filtered();
            auto& output = smaa_.upscale_target();
            transition_resource(cmd, output.resource.Get(), output.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
            set_post_target(output.rtv.cpu, output.width, output.height);
            PostCBData pcb{};
            pcb.input_size = glm::vec4(input.width, input.height, 1.0f / input.width, 1.0f / input.height);
            pcb.output_size = glm::vec4(output.width, output.height, 1.0f / output.width, 1.0f / output.height);
            pcb.params1.y = 1.0f; // Spatial FSR consumes the same perceptual color as Web.
            set_post_cb(pcb);
            cmd->SetGraphicsRootDescriptorTable(1, input.srv.gpu);
            cmd->SetPipelineState(is_hdr ? pipelines_.pso_fsr_easu.Get() : pipelines_.pso_fsr_easu_sdr.Get());
            cmd->DrawInstanced(3, 1, 0, 0);
            transition_resource(cmd, output.resource.Get(), output.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);

            set_post_target(bb_rtv.cpu, swapchain_.width(), swapchain_.height());
            pcb.input_size = pcb.output_size;
            pcb.params0.z = up_st.rcas_sharpness;
            pcb.params0.w = sc_rgb_white;
            pcb.cam_pos_mode.w = is_hdr ? 1.0f : 0.0f;
            set_post_cb(pcb);
            cmd->SetGraphicsRootDescriptorTable(1, output.srv.gpu);
            cmd->SetPipelineState(is_hdr ? pipelines_.pso_fsr_rcas.Get() : pipelines_.pso_fsr_rcas_sdr.Get());
            cmd->DrawInstanced(3, 1, 0, 0);
            draw_calls += 2;
        }
    }

    auto& ov_3d = ov_3d_scratch_;
    auto& ov_2d = ov_2d_scratch_;
    const bool editor_hud = !in.live_mode && !in.is_offline_export && in.rig && !swapchain_.is_headless();
    const bool show_names = editor_hud && native_names_enabled_ && in.quality->names;
    const bool show_frame_timing = editor_hud && in.overlays.show_overlays && in.overlays.show_frame_timing;
    std::optional<AxisGizmoView> axis_view;
    if (in.gizmo) {
        in.gizmo->clear_imguizmo_draw();
        if (editor_hud && !in.timeline_playing && !use_ortho && in.overlays.show_overlays &&
            in.overlays.show_gizmos && in.gizmo->imguizmo_requested() && in.scene_assets &&
            !in.modal_transform.active && view_w == swapchain_.width() && view_h == swapchain_.height()) {
            axis_view.emplace(AxisGizmoView{view, in.camera->projection_matrix(aspect),
                in.gizmo->imguizmo_anchor(*in.rig, *in.scene_assets), static_cast<float>(view_w),
                static_cast<float>(view_h), in.gizmo->allowed_axis(), swapchain_.presentation_generation(),
                in.gizmo->mode() == "rotate"});
        }
    }
    std::optional<ViewCubeFrame> cube_view;
    if (in.allow_view_cube && !view_cube_upload_failed_ && editor_hud && !in.timeline_playing &&
        !in.modal_transform.active && in.overlays.show_overlays && in.overlays.show_axis_gizmo &&
        view_w == swapchain_.width() && view_h == swapchain_.height()) {
        cube_view.emplace(ViewCubeFrame{*in.camera, static_cast<float>(view_w), static_cast<float>(view_h),
            swapchain_.presentation_generation()});
    }
    if (!show_frame_timing && viewport_hud_.frame_time_count()) viewport_hud_.clear_frame_timing();
    const bool has_visual_proxies = !in.timeline_playing && ((in.visual_scene && (
            (in.categories.projectors && (!in.visual_scene->projectors.empty() || !in.visual_scene->walls.empty())) ||
            (in.categories.lasers && !in.visual_scene->laser_locators.empty()) ||
            (in.categories.fireworks && !in.visual_scene->firework_locators.empty()) ||
            (in.categories.drones && !in.visual_scene->drone_locators.empty()))) ||
        (in.categories.lights && in.virtual_fill_points && !in.virtual_fill_points->empty()));
    const bool has_volumetric_overlay = !in.live_mode && !in.is_offline_export && in.rig && in.overlays.show_overlays && (
        has_visual_proxies ||
        (in.overlays.show_selection_outline && (
            (in.selected_ids && !in.selected_ids->empty()) ||
            (in.preview_selected_ids && !in.preview_selected_ids->empty()) ||
            (in.preview_selected_visuals && !in.preview_selected_visuals->empty()) ||
            !in.hovered_fixture_id.empty() || !in.hovered_visual_object.empty() || !in.selected_visual_object.empty() ||
            (in.gizmo && !in.gizmo->selected_asset().empty()))) ||
        in.marquee.active || in.circle_select.active || (in.lasso_select && in.lasso_select->active) ||
        (in.overlays.show_gizmos && (in.selection_handle_visible || (in.gizmo && in.gizmo->enabled() && !in.gizmo->imguizmo_drew_axis()))));
    const bool show_spatial_points = !in.live_mode && !in.is_offline_export && in.rig &&
        in.overlays.show_overlays && !in.spatial_point_markers.empty();
    bool has_hud = false;
    const auto names_swapchain_generation = swapchain_.presentation_generation();
    if (show_names || show_frame_timing || axis_view || cube_view || has_volumetric_overlay || show_spatial_points) {
        const std::string measure_str = in.cad ? in.cad->measure_text() : std::string{};
        ViewportHudFrame hud{
            *in.rig, in.selected_ids, in.camera->projection_matrix(aspect, use_ortho) * view,
            swapchain_.width(), swapchain_.height(), in.dpi_scale, in.dt_seconds,
            in.overlays.show_overlays && in.overlays.show_axis_gizmo, show_names, show_frame_timing,
            axis_view ? &*axis_view : nullptr, in.gizmo, cube_view ? &*cube_view : nullptr, &view_cube_};
        hud.show_volumetric_overlay = has_volumetric_overlay;
        if (show_spatial_points) hud.spatial_point_markers = in.spatial_point_markers;
        hud.show_selection_outline = in.overlays.show_selection_outline;
        hud.show_gizmos = in.overlays.show_gizmos;
        hud.show_frustums = in.overlays.show_frustums;
        hud.cat_lights = in.categories.lights;
        hud.cat_lasers = in.categories.lasers;
        hud.cat_drones = in.categories.drones;
        hud.cat_fireworks = in.categories.fireworks;
        hud.cat_projectors = in.categories.projectors;
        hud.ortho = use_ortho;
        hud.camera = in.camera;
        hud.models = in.models;
        hud.scene_assets = in.scene_assets;
        hud.visual_scene = in.visual_scene;
        hud.virtual_fill_points = in.virtual_fill_points;
        hud.isolated_ids = in.isolated_ids;
        hud.preview_selected_ids = in.preview_selected_ids;
        hud.preview_selected_visuals = in.preview_selected_visuals;
        hud.hovered_fixture_id = in.hovered_fixture_id.empty() ? nullptr : &in.hovered_fixture_id;
        hud.hovered_visual_object = in.hovered_visual_object.empty() ? nullptr : &in.hovered_visual_object;
        hud.selected_visual_object = in.selected_visual_object.empty() ? nullptr : &in.selected_visual_object;
        hud.preview_modifier_mode = in.preview_modifier_mode;
        hud.cursor_xy = in.cursor_xy;
        hud.marquee = in.marquee;
        hud.circle_select = in.circle_select.active ? &in.circle_select : nullptr;
        hud.lasso_select = in.lasso_select;
        hud.selection_handle_visible = in.selection_handle_visible;
        hud.selection_handle_xy = in.selection_handle_xy;
        hud.selection_handle_over_curve = in.selection_handle_over_curve;
        hud.measure_text = measure_str.empty() ? nullptr : &measure_str;
        if (in.modal_transform.active) {
            hud.modal_operation = in.modal_transform.operation;
            hud.modal_axis = in.modal_transform.plane_exclude ? -1 : in.modal_transform.axis;
            hud.modal_value = in.modal_transform.value;
            hud.modal_axes = &in.modal_transform.axes;
        }
        const auto format = preview_pq ? DXGI_FORMAT_R16G16B16A16_FLOAT : swapchain_.format();
        const auto hud_generation = viewport_hud_.resource_generation();
        has_hud = viewport_hud_.prepare(dev_, format, hud);
        if (viewport_hud_.resource_generation() != hud_generation || viewport_hud_.names_failed()) {
            invalidate_native_names();
        }
    }
    const bool cube_prepared = cube_view && has_hud && viewport_hud_.view_cube_prepared();
    build_overlay_geometry(in, view_w, view_h, ov_3d, ov_2d, cube_prepared);
    // The orbital picker is live-mode UI. It must never enter a stage or export.
    if (in.orbit_preview && in.live_mode && !in.is_offline_export && !swapchain_.is_headless() &&
        !use_ortho && in.categories.models && in.scene_assets) {
        std::array<glm::vec4, 6> spheres;
        size_t count = 0;
        for (const auto& [id, asset] : in.scene_assets->entries()) {
            if (!asset.visible || !asset.loaded || !asset.geometry || !asset.locked || asset.format != "glb" ||
                orbit_planet_tag(id, asset.local_path) >= 0.0f) continue;
            if (count == spheres.size()) break;
            const glm::vec3 center(view * glm::vec4(asset.position, 1.0f));
            spheres[count++] = glm::vec4(center, kOrbitSeaRadius * asset.scale);
        }
        if (count == spheres.size()) {
            append_orbit_focus(spheres, glm::vec2(view_w, view_h), std::abs(proj[1][1]) * view_h * 0.5f,
                               in.dpi_scale, swapchain_.is_hdr_active(), ov_2d);
        }
    }
    const bool has_overlays = !ov_3d.empty() || !ov_2d.empty();
    const bool copy_hudless = frame_gen_.is_fg_active() && (has_overlays || has_hud) && hudless_copy_.resource;
    if (copy_hudless) {
        if (preview_pq) {
            transition_resource(cmd, hudless_copy_.resource.Get(), hudless_copy_.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
            encode_preview_pq(hudless_copy_.rtv.cpu);
        } else {
            transition_resource(cmd, backbuffer, bb_state, D3D12_RESOURCE_STATE_COPY_SOURCE);
            transition_resource(cmd, hudless_copy_.resource.Get(), hudless_copy_.state, D3D12_RESOURCE_STATE_COPY_DEST);
            cmd->CopyResource(hudless_copy_.resource.Get(), backbuffer);
        }
        transition_resource(cmd, hudless_copy_.resource.Get(), hudless_copy_.state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
        transition_resource(cmd, backbuffer, bb_state, D3D12_RESOURCE_STATE_RENDER_TARGET);
        cmd->OMSetRenderTargets(1, &bb_rtv.cpu, FALSE, nullptr);
    }

    /* ---------------- PASS 11: Native-resolution overlays & HUD after scene tone and brush ---------------- */
    if (has_overlays) {
        const auto ocb_alloc = arena.allocate(sizeof(OverlayCBData), 256);
        if (ocb_alloc.cpu_ptr) {
            auto* ocb = static_cast<OverlayCBData*>(ocb_alloc.cpu_ptr);
            ocb->view_proj = in.camera->projection_matrix(aspect, use_ortho) * view;
            ocb->screen = glm::vec4(static_cast<float>(view_w), static_cast<float>(view_h), 0.0f, 0.0f);
            cmd->SetGraphicsRootConstantBufferView(0, ocb_alloc.gpu_addr);
            cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_LINELIST);

            if (!ov_3d.empty()) {
                const uint32_t bytes = static_cast<uint32_t>(ov_3d.size() * sizeof(OverlayLineVertex));
                const auto vb_a = arena.allocate(bytes, 16);
                if (vb_a.cpu_ptr) {
                    std::memcpy(vb_a.cpu_ptr, ov_3d.data(), bytes);
                    D3D12_VERTEX_BUFFER_VIEW vbv{vb_a.gpu_addr, bytes, sizeof(OverlayLineVertex)};
                    cmd->SetPipelineState(swapchain_.is_hdr_active() ? pipelines_.pso_overlay_3d_hdr.Get() : pipelines_.pso_overlay_3d_sdr.Get());
                    cmd->IASetVertexBuffers(0, 1, &vbv);
                    cmd->DrawInstanced(static_cast<UINT>(ov_3d.size()), 1, 0, 0);
                    ++draw_calls;
                }
            }
            if (!ov_2d.empty()) {
                const uint32_t bytes = static_cast<uint32_t>(ov_2d.size() * sizeof(OverlayLineVertex));
                const auto vb_a = arena.allocate(bytes, 16);
                if (vb_a.cpu_ptr) {
                    std::memcpy(vb_a.cpu_ptr, ov_2d.data(), bytes);
                    D3D12_VERTEX_BUFFER_VIEW vbv{vb_a.gpu_addr, bytes, sizeof(OverlayLineVertex)};
                    cmd->SetPipelineState(swapchain_.is_hdr_active() ? pipelines_.pso_overlay_2d_hdr.Get() : pipelines_.pso_overlay_2d_sdr.Get());
                    cmd->IASetVertexBuffers(0, 1, &vbv);
                    cmd->DrawInstanced(static_cast<UINT>(ov_2d.size()), 1, 0, 0);
                    ++draw_calls;
                }
            }
        } else {
            arena_exhausted = true;
        }
    }

    if (has_hud) {
        cmd->OMSetRenderTargets(1, &bb_rtv.cpu, FALSE, nullptr);
        viewport_hud_.draw(cmd);
        if (viewport_hud_.names_failed()) invalidate_native_names();
        cmd->SetDescriptorHeaps(1, heaps);
        ++draw_calls;
        if (cube_prepared && !viewport_hud_.view_cube_recorded()) {
            // Keep the last presented frame. The next render restores the legacy orb.
            view_cube_upload_failed_ = true;
            cmd->Close();
            out_error = "DX12 orientation HUD upload failed";
            return false;
        }
    }

    if (preview_pq) {
        transition_resource(cmd, swap_image, swap_state, D3D12_RESOURCE_STATE_RENDER_TARGET);
        encode_preview_pq(swap_rtv.cpu);
    }

    if (frame_gen_.is_fg_active()) {
        bool camera_cut = false;
        if (const auto& previous = previous_fg_camera_) {
            camera_cut = glm::dot(previous->direction(), in.camera->direction()) < 0.9925f ||
                glm::distance(previous->eye(), in.camera->eye()) > std::max(0.75f, previous->distance * 0.12f) ||
                std::abs(previous->vertical_fov_radians - in.camera->vertical_fov_radians) > 0.06f;
        }
        previous_fg_camera_ = *in.camera;
        const bool amd = frame_gen_.has_fsr3_preview_proxy();
        if (amd) {
            transition_resource(cmd, motion_vectors_.resource.Get(), motion_vectors_.state,
                                D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
            transition_resource(cmd, scene_depth_.resource.Get(), scene_depth_.state,
                                D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
            if (copy_hudless) {
                transition_resource(cmd, hudless_copy_.resource.Get(), hudless_copy_.state,
                                    D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
            }
        }
        FrameGenResourceInputs fg_res{};
        fg_res.hudless_color = copy_hudless ? hudless_copy_.resource.Get() : nullptr;
        fg_res.hudless_color_state = hudless_copy_.state;
        fg_res.hudless_width = swapchain_.width();
        fg_res.hudless_height = swapchain_.height();
        fg_res.backbuffer = swap_image;
        fg_res.backbuffer_width = swapchain_.width();
        fg_res.backbuffer_height = swapchain_.height();
        fg_res.motion_vectors = motion_vectors_.resource.Get();
        fg_res.motion_vectors_state = motion_vectors_.state;
        fg_res.mv_width = motion_vectors_.width;
        fg_res.mv_height = motion_vectors_.height;
        fg_res.depth = scene_depth_.resource.Get();
        fg_res.depth_state = scene_depth_.state;
        fg_res.depth_width = scene_depth_.width;
        fg_res.depth_height = scene_depth_.height;
        fg_res.reactive_mask = fg_cfg.reactive_mask_enabled ? reactive_mask_.resource.Get() : nullptr;
        fg_res.reactive_mask_state = reactive_mask_.state;
        fg_res.reactive_width = reactive_mask_.width;
        fg_res.reactive_height = reactive_mask_.height;
        FrameGenConstantInputs fg_const{};
        fg_const.view_matrix = view;
        fg_const.projection_matrix = in.camera->projection_matrix(aspect, is_cad);
        fg_const.jitter_offset_x = jitter_px.x;
        fg_const.jitter_offset_y = jitter_px.y;
        // Scene motion is half of current-minus-previous NDC. XeSS-FG takes current-to-previous motion.
        fg_const.motion_vector_scale_x = fg_cfg.ndc_velocity ? -2.0f : -static_cast<float>(up_st.render_width);
        fg_const.motion_vector_scale_y = fg_cfg.ndc_velocity ? -2.0f : static_cast<float>(up_st.render_height);
        fg_const.camera_near = in.camera->near_plane;
        fg_const.camera_far = in.camera->effective_far();
        fg_const.camera_fov_vertical_rad = in.camera->vertical_fov_radians;
        fg_const.frame_render_time_ms = live_interval_ms > 0.0f ? live_interval_ms : 1000.0f / 60.0f;
        fg_const.reset_history = !has_prev_vp_ || in.preview_cut || camera_cut || live_interval_ms > 125.0f;
        if (amd) {
            std::string fg_error;
            frame_gen_.prepare_fsr3_preview(cmd, present_id, fg_res, fg_const, fg_error);
        } else {
            frame_gen_.tag_frame_resources(cmd, present_id, fg_res);
            frame_gen_.tag_frame_constants(present_id, fg_const);
            frame_gen_.prepare_present(present_id);
        }
    } else {
        previous_fg_camera_.reset();
    }

    if (offline_generation) {
        transition_resource(cmd, backbuffer, bb_state, D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
        transition_resource(cmd, motion_vectors_.resource.Get(), motion_vectors_.state,
                            D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
        transition_resource(cmd, scene_depth_.resource.Get(), scene_depth_.state,
                            D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE);
        transition_resource(cmd, offline_generated_.resource.Get(), offline_generated_.state,
                            D3D12_RESOURCE_STATE_UNORDERED_ACCESS);
        Fsr3FrameGenerationFrame frame{};
        frame.color = {backbuffer, bb_state};
        frame.depth = {scene_depth_.resource.Get(), scene_depth_.state};
        frame.motion = {motion_vectors_.resource.Get(), motion_vectors_.state};
        frame.output = {offline_generated_.resource.Get(), offline_generated_.state};
        frame.render_width = out_w;
        frame.render_height = out_h;
        frame.frame_id = offline_anchor_id_ + 1;
        frame.view_matrix = view;
        frame.jitter_x = jitter_px.x;
        frame.jitter_y = jitter_px.y;
        frame.camera_near = in.camera->near_plane;
        frame.camera_far = in.camera->effective_far();
        frame.camera_fov_vertical_rad = in.camera->vertical_fov_radians;
        frame.frame_time_ms = interpolate_offline ? static_cast<float>(anchor_interval * 1000.0) : 1000.0f / 60.0f;
        frame.reset = !interpolate_offline;
        if (!offline_frame_gen_.dispatch_offscreen(cmd, frame, offline_generated_ready_, out_error) ||
            (interpolate_offline && !offline_generated_ready_)) {
            if (out_error.empty()) out_error = "AMD FidelityFX did not produce the requested midpoint";
            cmd->Close();
            return false;
        }
        offline_anchor_id_ = frame.frame_id;
        offline_anchor_seconds_ = in.now_seconds;
    }

    if (in.pack_offline_hdr) {
        cmd->SetDescriptorHeaps(1, heaps);
        cmd->SetGraphicsRootSignature(pipelines_.post_root_sig.Get());
        cmd->IASetPrimitiveTopology(D3D_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        cmd->SetPipelineState(pipelines_.pso_export_hdr_pq.Get());
        PostCBData pcb{};
        pcb.params0 = glm::vec4(in.hdr_white_nits, in.hdr_peak_nits, 0.0f, 0.0f);
        set_post_cb(pcb);
        const auto pack_hdr = [&](ID3D12Resource* source, D3D12_RESOURCE_STATES& state,
                                  D3D12_GPU_DESCRIPTOR_HANDLE srv, RenderTarget2D& target) {
            transition_resource(cmd, source, state, D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE);
            transition_resource(cmd, target.resource.Get(), target.state, D3D12_RESOURCE_STATE_RENDER_TARGET);
            set_post_target(target.rtv.cpu, target.width, target.height);
            cmd->SetGraphicsRootDescriptorTable(1, srv);
            cmd->DrawInstanced(3, 1, 0, 0);
            ++draw_calls;
        };
        pack_hdr(backbuffer, bb_state, swapchain_.headless_srv(), offline_pq_frame_);
        if (offline_generated_ready_) {
            pack_hdr(offline_generated_.resource.Get(), offline_generated_.state,
                     offline_generated_.srv.gpu, offline_pq_generated_);
        }
    }

    if (!swapchain_.is_headless()) {
        transition_resource(cmd, swap_image, swap_state, D3D12_RESOURCE_STATE_PRESENT);
    }

    if (arena_exhausted) {
        cmd->Close();
        out_error = "DX12 frame upload arena exhausted during render pass";
        return false;
    }
    mark_render_stage(in.stage_timing, RenderStage::PostAndFrameGen);
    if (trace_gpu) {
        gpu_mark(GpuPassPoint::FinalCompositing);
        gpu_pass_capture_.resolve(cmd, frame_idx);
    }
    const bool names_recorded = show_names && has_hud && viewport_hud_.names_recorded();
    if (!submit_commands()) {
        if (names_recorded) invalidate_native_names();
        return false;
    }
    if (names_recorded && !native_names_presented() &&
        names_swapchain_generation == swapchain_.presentation_generation()) {
        pending_native_names_ = NativeNamesCandidate{present_id, names_swapchain_generation};
    }
    if (cube_prepared) {
        pending_view_cube_ = ViewCubeFrame{cube_view->camera, cube_view->width / in.dpi_scale,
            cube_view->height / in.dpi_scale, cube_view->swapchain_generation};
    }
    if (in.gizmo) in.gizmo->publish_imguizmo_draw(axis_view ? &*axis_view : nullptr, in.dpi_scale);
    if (!frame_gen_.is_fast_passthrough()) {
        frame_gen_.end_render_submit(present_id);
    }
    mark_render_stage(in.stage_timing, RenderStage::Submit);
    if (show_frame_timing) {
        const auto elapsed = std::chrono::steady_clock::now() - t0;
        viewport_hud_.record_frame_time(std::chrono::duration<float, std::milli>(elapsed).count());
    }
    if (present_to_screen) {
        const auto attempt = present_frame(
            in.quality->limit_fps, -1, -1, nullptr, synchronous_names_attempt && has_native_names_candidate());
        if (swapchain_.device_lost()) dev_.mark_device_removed(swapchain_.last_present_hr());
        if (synchronous_names_attempt) *synchronous_names_attempt = attempt;
        if (FAILED(swapchain_.last_present_hr())) invalidate_native_names();
        confirm_view_cube_present(static_cast<int32_t>(swapchain_.last_present_hr()),
                                  swapchain_.presentation_generation());
    }
    const auto fence = dev_.signal_frame(frame_idx);
    if (!fence) {
        invalidate_native_names();
        pending_view_cube_.reset();
        if (in.gizmo) in.gizmo->clear_imguizmo_draw();
        out_error = hr_to_string(dev_.frame_signal_error(), "DX12 frame queue Signal");
        return false;
    }
    video_lease_guard.commit(fence);
    if (trace_gpu) {
        const GpuPassCapture::WaterFxCounts wfx_counts{
            water_count,
            droplet_frame ? static_cast<uint32_t>(droplet_frame->submitted) : 0u,
            droplet_frame ? static_cast<uint32_t>(droplet_frame->draws.size()) : 0u,
            static_cast<uint32_t>(water_contact_count),
            (!is_cad && fx_count > 0 && in.simulation) ? in.simulation->additive_fx_count() : 0u,
            (!is_cad && fx_count > 0 && in.simulation) ? in.simulation->alpha_fx_count() : 0u,
            (!is_cad && fx_count > 0 && in.simulation) ? gas_fx_count : 0u,
            has_drone_led ? static_cast<uint32_t>(in.drone_led_points.size()) : 0u,
            precipitation.rain,
            precipitation.splashes,
            precipitation.snow,
            lamp_count,
            pbr_lamp_count,
            water_captures.reflection ? 1u : 0u,
            water_captures.refraction ? 1u : 0u,
            water_fx_draws,
        };
        gpu_pass_capture_.submitted(frame_idx, present_id, wfx_counts);
    }

    const bool used_fsr = display_fsr || final_hdr_src == &upscale_b_;
    const auto used_sr = xess_ok ? ActiveUpscalerBackend::IntelXeSS :
        (used_fsr ? ActiveUpscalerBackend::BuiltInFsr1 : ActiveUpscalerBackend::NoneNative);
    passes_ = {used_sr, scene_motion_data, water_captures.reflection, water_captures.refraction,
               lamp_count > 0 && !is_cad && in.env->atmosphere_enabled && in.env->lighting_policy.volume_response > 0.0f,
               run_bloom, run_painter_sunrays, use_smaa, use_sky_view && !is_cad && render_mode != 1};
    xess_submissions_ += xess_ok;
    fsr_submissions_ += used_fsr;
    xess_failures_ += temporal_sr && !xess_ok;
    prev_view_proj_ = vp;
    previous_jitter_ndc_ = jitter_ndc;
    has_prev_vp_ = true;
    mode_wipe_scene_ = !is_cad && !is_hdr && !in.is_offline_export
        ? ModeWipeScene{cam_eye, bloom_strength, render_mode, painter_mode && in.env->soft_kuwahara, run_painter_sunrays}
        : ModeWipeScene{};
    previous_rain_dim_ = rain_ripple;
    ++frame_counter_;
    last_draw_calls_ = draw_calls;
    last_visible_instances_ = vis_instances;
    last_culled_instances_ = culled_instances;
    last_reduced_fixture_groups_ = reduced_fixture_groups;
    last_saved_fixture_triangles_ = saved_fixture_triangles;

    const auto t1 = std::chrono::steady_clock::now();
    last_frame_ms_ = std::chrono::duration<float, std::milli>(t1 - t0).count();
    TracyPlot("dx12_frame_ms", static_cast<double>(last_frame_ms_));
    TracyPlot("dx12_draw_calls", static_cast<double>(draw_calls));
    FrameMarkNamed("DX12Frame");
    return true;
}

bool Dx12Renderer::native_names_presented() const {
    return initialized_ && native_names_enabled_ && swapchain_.raw() && !swapchain_.is_headless() &&
        presented_native_names_ &&
        presented_native_names_->swapchain_generation == swapchain_.presentation_generation();
}

void Dx12Renderer::invalidate_native_names() {
    pending_native_names_.reset();
    presented_native_names_.reset();
}

void Dx12Renderer::confirm_native_names_present(const WindowPresentAttempt& attempt, bool exposed) {
    const auto pending = pending_native_names_;
    pending_native_names_.reset();
    if (attempt.attempted && FAILED(attempt.hresult)) {
        invalidate_native_names();
        return;
    }
    if (pending && exposed && attempt.attempted && !attempt.occluded && attempt.hresult == S_OK &&
        attempt.render_id == pending->render_id &&
        attempt.swapchain_generation == pending->swapchain_generation &&
        attempt.swapchain_generation == swapchain_.presentation_generation() &&
        swapchain_.raw() && !swapchain_.is_headless()) {
        presented_native_names_ = pending;
    }
}

void Dx12Renderer::confirm_view_cube_present(int32_t result, uint64_t generation) {
    if (result == S_OK) presented_view_cube_ = pending_view_cube_;
    if (presented_view_cube_ && presented_view_cube_->swapchain_generation != generation) {
        presented_view_cube_.reset();
    }
    pending_view_cube_.reset();
}

WindowPresentAttempt Dx12Renderer::present_frame(uint32_t limit_fps, int64_t control_sequence, int64_t control_tick,
                                              RenderStageTiming* timing, bool capture_attempt) {
    ZoneScopedN("Dx12Renderer::present_frame");
    mark_render_stage(timing, RenderStage::BeforePresent);
    if (!frame_gen_.is_fast_passthrough()) {
        frame_gen_.begin_present(last_present_id_);
    }
    const bool use_vsync = (limit_fps <= 120u);
    WindowPresentAttempt attempt;
    attempt.attempted = capture_attempt && !swapchain_.is_headless() && swapchain_.raw() != nullptr;
    if (attempt.attempted) {
        attempt.render_id = last_present_id_;
        attempt.swapchain_generation = swapchain_.presentation_generation();
        attempt.proxy_swapchain = frame_gen_.has_proxy_swapchain() || frame_gen_.has_fsr3_preview_proxy();
        attempt.started_qpc = read_frame_timing_qpc();
    }
    const bool submitted = swapchain_.present(use_vsync);
    if (attempt.attempted) {
        attempt.returned_qpc = read_frame_timing_qpc();
    }
    const auto presented_at = std::chrono::steady_clock::now();
    if (timing) timing->mark(RenderStage::Present, presented_at);
    if (attempt.attempted) {
        attempt.hresult = static_cast<int32_t>(swapchain_.last_present_hr());
        attempt.occluded = swapchain_.last_present_hr() == DXGI_STATUS_OCCLUDED;
        if (swapchain_.last_present_hr() == S_OK) {
            uint32_t present_count = 0;
            if (swapchain_.actual_present_count(present_count)) attempt.dxgi_last_present_count = present_count;
        }
    }
    if (use_vsync && !frame_gen_.has_fsr3_preview_proxy() && !frame_gen_.has_proxy_swapchain()) {
        swapchain_.wait_for_frame_latency(16);
    }
    if (!frame_gen_.is_fast_passthrough()) {
        frame_gen_.end_present(last_present_id_);
    }
    frame_gen_.observe_preview_present(swapchain_, submitted);
    mark_render_stage(timing, RenderStage::AfterPresent);
    if (submitted && sample_presents_.load(std::memory_order_relaxed)) {
        std::lock_guard lock(present_samples_mutex_);
        const bool with_stages = sample_render_stages_.load(std::memory_order_relaxed);
        if (sample_presents_.load(std::memory_order_relaxed) && present_samples_ms_.size() < kPresentSampleCapacity &&
            presented_at >= present_samples_start_ &&
            (!with_stages || (timing && timing->started_at >= present_samples_start_))) {
            present_samples_ms_.push_back(
                std::chrono::duration<double, std::milli>(presented_at - present_samples_start_).count());
            if (with_stages) {
                present_render_stages_.push_back(timing->milliseconds);
                present_stage_identities_.push_back({
                    static_cast<int64_t>(attempt.swapchain_generation), attempt.render_id,
                    attempt.started_qpc, attempt.returned_qpc,
                    timing->control_drain_started_qpc, timing->control_drain_returned_qpc,
                });
            }
            if (sample_gpu_passes_) present_render_ids_.push_back(last_present_id_);
            if (sample_present_controls_) {
                uint32_t present_id = 0;
                const int64_t observed_id = swapchain_.actual_present_count(present_id) ? present_id : int64_t{-1};
                present_sample_controls_.push_back({control_sequence, control_tick, observed_id});
            }
        }
    }
    return attempt;
}

nlohmann::json Dx12Renderer::frame_timing(const std::string& action) {
    if (action == "display") {
        auto* chain = swapchain_.raw();
        if (!chain) return {{"state", "unavailable"}};
        const auto now = std::chrono::steady_clock::now();
        nlohmann::json data = {{"state", "sample"}, {"atQpcMs",
            std::chrono::duration<double, std::milli>(now.time_since_epoch()).count()}};
        uint32_t count = 0;
        if (swapchain_.actual_present_count(count)) data["submitted"] = count;
        DXGI_FRAME_STATISTICS stats{};
        if (SUCCEEDED(chain->GetFrameStatistics(&stats))) {
            LARGE_INTEGER frequency{};
            QueryPerformanceFrequency(&frequency);
            data["latestDisplayedPresentId"] = stats.PresentCount;
            data["latestDisplayedRefresh"] = stats.PresentRefreshCount;
            data["syncQpcMs"] = 1000.0 * static_cast<double>(stats.SyncQPCTime.QuadPart) / frequency.QuadPart;
        }
        return data;
    }
    std::lock_guard lock(present_samples_mutex_);
    if (action == "start" || action == "startControl" || action == "startControlStages" ||
        action == "startControlStagesGpu") {
        const bool with_gpu = action == "startControlStagesGpu";
        const bool with_stages = action == "startControlStages" || with_gpu;
        if (with_gpu && (!initialized_ || (swapchain_.is_headless() && dev_.gpu_profile().is_warp) || !gpu_pass_capture_.initialize(dev_)))
            return {{"state", "unavailable"}, {"error", "Direct-queue GPU timestamps are unavailable"}};
        sample_gpu_passes_ = with_gpu;
        present_render_ids_.clear();
        if (with_gpu) {
            present_render_ids_.reserve(kPresentSampleCapacity);
            gpu_pass_capture_.clear();
            gpu_pass_capture_.calibrate(dev_);
        }
        present_samples_ms_.clear();
        present_samples_ms_.reserve(kPresentSampleCapacity);
        present_sample_controls_.clear();
        sample_present_controls_ = action != "start";
        if (sample_present_controls_) present_sample_controls_.reserve(kPresentSampleCapacity);
        present_render_stages_.clear();
        present_stage_identities_.clear();
        if (with_stages) {
            present_render_stages_.reserve(kPresentSampleCapacity);
            present_stage_identities_.reserve(kPresentSampleCapacity);
        }
        sample_render_stages_.store(with_stages, std::memory_order_relaxed);
        present_samples_start_ = std::chrono::steady_clock::now();
        sample_presents_.store(true, std::memory_order_relaxed);
        return {{"state", "recording"}};
    }
    if (action == "reset") {
        present_samples_ms_.clear();
        present_sample_controls_.clear();
        present_render_stages_.clear();
        present_stage_identities_.clear();
        present_render_ids_.clear();
        gpu_pass_capture_.clear();
        present_samples_start_ = std::chrono::steady_clock::now();
    }
    if (action == "stop") {
        sample_presents_.store(false, std::memory_order_relaxed);
        if (sample_gpu_passes_ && gpu_pass_capture_.ready()) {
            if (swapchain_.is_headless()) dev_.wait_idle();
            for (uint32_t slot = 0; slot < kFrameCount; ++slot) gpu_pass_capture_.collect(dev_, slot);
            gpu_pass_capture_.calibrate(dev_);
        }
    }
    nlohmann::json result = {{"state", sample_presents_.load(std::memory_order_relaxed) ? "recording" : "stopped"},
                             {"source", "present_return_monotonic_ms"}, {"samplesMs", present_samples_ms_}};
    if (sample_present_controls_) {
        result["controlColumns"] = {"sequence", "tick", "dxgiPresentId"};
        result["controlSamples"] = present_sample_controls_;
    }
    if (sample_render_stages_.load(std::memory_order_relaxed)) {
        result["stageColumns"] = kRenderStageColumns;
        result["stageSamplesMs"] = present_render_stages_;
        result["stageIdentityColumns"] = {"swapchainGeneration", "renderId", "presentStartedQpc",
                                           "presentReturnedQpc", "controlDrainStartedQpc", "controlDrainReturnedQpc"};
        result["stageIdentities"] = present_stage_identities_;
    }
    if (sample_gpu_passes_) {
        LARGE_INTEGER qpc_frequency{};
        QueryPerformanceFrequency(&qpc_frequency);
        result["gpuSource"] = "d3d12_direct_queue_timestamp_after_existing_fence";
        result["gpuColumns"] = kGpuPassColumns;
        result["gpuSamples"] = gpu_pass_capture_.samples();
        result["waterFxSubpassColumns"] = kWaterFxSubpassColumns;
        result["waterFxSubpassSamples"] = gpu_pass_capture_.water_fx_samples();
        result["waterFxCountColumns"] = kWaterFxCountColumns;
        result["waterFxCounts"] = gpu_pass_capture_.water_fx_counts();
        result["gpuClockHz"] = gpu_pass_capture_.timestamp_frequency();
        result["cpuQpcHz"] = qpc_frequency.QuadPart;
        result["gpuCalibrationColumns"] = {"gpuTicks", "cpuQpc"};
        result["gpuCalibration"] = gpu_pass_capture_.calibration();
        result["gpuBoundsColumns"] = {"renderId", "firstGpuTick", "lastGpuTick"};
        result["gpuBounds"] = gpu_pass_capture_.bounds();
        result["presentRenderIds"] = present_render_ids_;
    }
    return result;
}

bool Dx12Renderer::capture_raw_pixels(
    std::vector<uint8_t>& out_bytes,
    std::string& out_encoding,
    uint32_t& out_w,
    uint32_t& out_h,
    bool packed_hdr) {
    if (!initialized_) return false;
    // The export copy is submitted after the rendering on the same direct queue.
    if (!swapchain_.is_headless()) dev_.wait_idle();
    out_w = swapchain_.width();
    out_h = swapchain_.height();
    if (packed_hdr) {
        auto& target = offline_pq_frame_;
        out_encoding = "rgb10a2_pq";
        return readback_texture_2d(dev_, target.resource.Get(), target.state, out_w, out_h, target.format,
                                   out_bytes, &readback_staging_, &readback_capacity_);
    }
    if (swapchain_.uses_pq()) {
        auto& target = preview_hdr_linear_;
        out_encoding = "float16";
        return readback_texture_2d(dev_, target.resource.Get(), target.state, out_w, out_h, target.format,
                                   out_bytes, &readback_staging_, &readback_capacity_);
    }
    const DXGI_FORMAT fmt = swapchain_.format();
    out_encoding = (fmt == DXGI_FORMAT_R16G16B16A16_FLOAT) ? "float16" : "rgba8";
    return readback_texture_2d(
        dev_, swapchain_.current_resource(), swapchain_.current_state(),
        out_w, out_h, fmt, out_bytes, &readback_staging_, &readback_capacity_);
}

bool Dx12Renderer::begin_offline_frame_generation(
    const std::filesystem::path& runtime, float white_nits, float peak_nits, std::string& error) {
    end_offline_frame_generation();
    DXGI_ADAPTER_DESC1 adapter{};
    if (!swapchain_.is_headless() || !dev_.adapter() || FAILED(dev_.adapter()->GetDesc1(&adapter)) ||
        (adapter.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) != 0) {
        error = "AMD FidelityFX export requires a hardware Direct3D 12 device";
        return false;
    }
    const uint32_t width = swapchain_.width();
    const uint32_t height = swapchain_.height();
    const auto format = swapchain_.format();
    const auto encoding = swapchain_.is_hdr_active() ? Fsr3ColorEncoding::ScRgb : Fsr3ColorEncoding::Srgb;
    // Offline FP16 uses the configured paper white for 1.0. FidelityFX normalizes scRGB in 80-nit units.
    const float safe_white = (std::isfinite(white_nits) && white_nits > 0.0f)
        ? std::clamp(white_nits, 1.0f, 10000.0f)
        : 203.0f;
    const float safe_peak = (std::isfinite(peak_nits) && peak_nits > 0.0f)
        ? std::clamp(peak_nits, safe_white, 10000.0f)
        : std::max(safe_white, 1000.0f);
    const float sdk_peak = swapchain_.is_hdr_active() ? safe_peak * 80.0f / safe_white : 80.0f;
    if (!offline_frame_gen_.load(runtime, error) ||
        !offline_frame_gen_.initialize(dev_.device(), {width, height, width, height, format, encoding, 0.0f,
                                                       sdk_peak}, error)) {
        offline_frame_gen_.shutdown();
        return false;
    }
    const float clear[4] = {0, 0, 0, 1};
    if (!create_render_target_2d(dev_, width, height, format, true, offline_generated_, clear)) {
        offline_frame_gen_.shutdown();
        error = "Unable to allocate the native-size AMD FidelityFX export output";
        return false;
    }
    return true;
}

void Dx12Renderer::end_offline_frame_generation() {
    if (offline_generated_.resource) dev_.wait_idle();
    offline_frame_gen_.shutdown();
    offline_generated_.resource.Reset();
    offline_anchor_id_ = 0;
    offline_anchor_seconds_ = 0.0;
    offline_generated_ready_ = false;
}

bool Dx12Renderer::begin_offline_hdr_packing(bool include_generated) {
    if (!swapchain_.is_headless() || !swapchain_.is_hdr_active() || !pipelines_.pso_export_hdr_pq) return false;
    constexpr auto format = DXGI_FORMAT_R10G10B10A2_UNORM;
    const auto width = swapchain_.width();
    const auto height = swapchain_.height();
    if (create_render_target_2d(dev_, width, height, format, false, offline_pq_frame_, nullptr) &&
        (!include_generated || create_render_target_2d(dev_, width, height, format, false, offline_pq_generated_, nullptr))) {
        return true;
    }
    end_offline_hdr_packing();
    return false;
}

void Dx12Renderer::end_offline_hdr_packing() {
    if (offline_pq_frame_.resource || offline_pq_generated_.resource) dev_.wait_idle();
    offline_pq_frame_.resource.Reset();
    offline_pq_generated_.resource.Reset();
}

bool Dx12Renderer::capture_generated_pixels(std::vector<uint8_t>& out_bytes, bool packed_hdr) {
    if (!offline_generated_ready_) return false;
    auto& target = packed_hdr ? offline_pq_generated_ : offline_generated_;
    return readback_texture_2d(dev_, target.resource.Get(), target.state,
        target.width, target.height, target.format, out_bytes,
        &readback_staging_, &readback_capacity_);
}

} // namespace e3d::dx12
