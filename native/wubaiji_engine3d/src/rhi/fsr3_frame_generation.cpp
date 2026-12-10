#include "rhi/fsr3_frame_generation.hpp"

#include <ffx_api/dx12/ffx_api_dx12.h>
#include <ffx_api/ffx_api_loader.h>
#include <ffx_api/ffx_framegeneration.h>

#include <atomic>
#include <cmath>
#include <system_error>

namespace e3d::dx12 {
namespace {

bool sdk_ok(ffxReturnCode_t result, const char* operation, std::string& error) {
    if (result == FFX_API_RETURN_OK) return true;
    error = std::string("AMD FidelityFX ") + operation + " failed (code " + std::to_string(result) + ")";
    return false;
}

uint32_t api_state(D3D12_RESOURCE_STATES state) {
    switch (state) {
    case D3D12_RESOURCE_STATE_COMMON: return FFX_API_RESOURCE_STATE_COMMON;
    case D3D12_RESOURCE_STATE_UNORDERED_ACCESS: return FFX_API_RESOURCE_STATE_UNORDERED_ACCESS;
    case D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE: return FFX_API_RESOURCE_STATE_COMPUTE_READ;
    case D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE: return FFX_API_RESOURCE_STATE_PIXEL_READ;
    case D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE | D3D12_RESOURCE_STATE_PIXEL_SHADER_RESOURCE:
        return FFX_API_RESOURCE_STATE_PIXEL_COMPUTE_READ;
    case D3D12_RESOURCE_STATE_COPY_SOURCE: return FFX_API_RESOURCE_STATE_COPY_SRC;
    case D3D12_RESOURCE_STATE_COPY_DEST: return FFX_API_RESOURCE_STATE_COPY_DEST;
    case D3D12_RESOURCE_STATE_RENDER_TARGET: return FFX_API_RESOURCE_STATE_RENDER_TARGET;
    default: return 0;
    }
}

FfxApiResource api_resource(const Fsr3FrameGenerationResource& resource, uint32_t usage = 0) {
    return ffxApiGetResourceDX12(resource.texture, api_state(resource.state), usage);
}

bool texture_matches(const Fsr3FrameGenerationResource& resource, uint32_t width, uint32_t height,
                     DXGI_FORMAT format, D3D12_RESOURCE_FLAGS flags = D3D12_RESOURCE_FLAG_NONE) {
    if (!resource.texture || !api_state(resource.state)) return false;
    const auto desc = resource.texture->GetDesc();
    return desc.Dimension == D3D12_RESOURCE_DIMENSION_TEXTURE2D && desc.Width == width &&
           desc.Height == height && desc.DepthOrArraySize == 1 && desc.SampleDesc.Count == 1 &&
           (format == DXGI_FORMAT_UNKNOWN || desc.Format == format) && (desc.Flags & flags) == flags;
}

uint32_t transfer_function(Fsr3ColorEncoding encoding) {
    switch (encoding) {
    case Fsr3ColorEncoding::ScRgb: return FFX_API_BACKBUFFER_TRANSFER_FUNCTION_SCRGB;
    case Fsr3ColorEncoding::Pq: return FFX_API_BACKBUFFER_TRANSFER_FUNCTION_PQ;
    case Fsr3ColorEncoding::Srgb: return FFX_API_BACKBUFFER_TRANSFER_FUNCTION_SRGB;
    }
    return FFX_API_BACKBUFFER_TRANSFER_FUNCTION_SRGB;
}

void set_camera_vector(float (&target)[3], glm::vec3 vector) {
    target[0] = vector.x;
    target[1] = vector.y;
    target[2] = vector.z;
}

} // namespace

struct Fsr3FrameGeneration::Impl {
    HMODULE module = nullptr;
    ffxFunctions sdk{};
    ffxContext context = nullptr;
    ffxContext swap_context = nullptr;
    ComPtr<IDXGISwapChain4> proxy;
    Fsr3FrameGenerationConfig config{};
    std::string version;
    uint64_t last_frame_id = 0;
    bool has_history = false;
    bool proxy_enabled = false;
    bool proxy_async = false;
    std::atomic<uint64_t> interpolations{0};

    FfxApiRect2D full_frame() const {
        return {0, 0, static_cast<int32_t>(config.display_width), static_cast<int32_t>(config.display_height)};
    }

    void set_color_encoding(ffxDispatchDescFrameGeneration& dispatch) const {
        dispatch.backbufferTransferFunction = transfer_function(config.color_encoding);
        dispatch.minMaxLuminance[0] = config.min_luminance;
        dispatch.minMaxLuminance[1] = config.max_luminance;
    }

    bool validate_frame(ID3D12GraphicsCommandList* list, const Fsr3FrameGenerationFrame& frame,
                        std::string& error) const {
        if (!context || !list || list->GetType() != D3D12_COMMAND_LIST_TYPE_DIRECT) {
            error = "AMD FidelityFX requires an initialized context and a direct DX12 command list";
            return false;
        }
        if (!frame.render_width || !frame.render_height || frame.render_width > config.max_render_width ||
            frame.render_height > config.max_render_height ||
            !texture_matches(frame.depth, frame.render_width, frame.render_height, DXGI_FORMAT_UNKNOWN) ||
            !texture_matches(frame.motion, frame.render_width, frame.render_height, DXGI_FORMAT_R16G16_FLOAT)) {
            error = "AMD FidelityFX depth or motion does not match the render size or format";
            return false;
        }
        const auto depth = frame.depth.texture->GetDesc();
        if (depth.Format != DXGI_FORMAT_R32_TYPELESS && depth.Format != DXGI_FORMAT_D32_FLOAT &&
            depth.Format != DXGI_FORMAT_R32_FLOAT) {
            error = "AMD FidelityFX requires a 32-bit float depth texture";
            return false;
        }
        if (!std::isfinite(frame.camera_near) || !std::isfinite(frame.camera_far) ||
            !std::isfinite(frame.camera_fov_vertical_rad) || !std::isfinite(frame.frame_time_ms) ||
            !std::isfinite(frame.jitter_x) || !std::isfinite(frame.jitter_y) ||
            frame.camera_near <= 0.0f || frame.camera_far <= frame.camera_near ||
            frame.camera_fov_vertical_rad <= 0.0f || frame.camera_fov_vertical_rad >= kPi ||
            frame.frame_time_ms <= 0.0f) {
            error = "AMD FidelityFX received invalid frame timing or camera parameters";
            return false;
        }
        return true;
    }

    bool prepare(ID3D12GraphicsCommandList* list, const Fsr3FrameGenerationFrame& frame, std::string& error) {
        const float determinant = glm::determinant(frame.view_matrix);
        if (!std::isfinite(determinant) || std::abs(determinant) < 1e-6f) {
            error = "AMD FidelityFX requires an invertible camera view matrix";
            return false;
        }
        const glm::mat4 world = glm::inverse(frame.view_matrix);
        ffxDispatchDescFrameGenerationPrepareCameraInfo camera{};
        camera.header.type = FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE_CAMERAINFO;
        set_camera_vector(camera.cameraPosition, glm::vec3(world[3]));
        set_camera_vector(camera.cameraRight, glm::normalize(glm::vec3(world[0])));
        set_camera_vector(camera.cameraUp, glm::normalize(glm::vec3(world[1])));
        set_camera_vector(camera.cameraForward, glm::normalize(-glm::vec3(world[2])));

        ffxDispatchDescFrameGenerationPrepare prep{};
        prep.header = {FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION_PREPARE, &camera.header};
        prep.frameID = frame.frame_id;
        prep.commandList = list;
        prep.renderSize = {frame.render_width, frame.render_height};
        prep.jitterOffset = {frame.jitter_x, frame.jitter_y};
        // Renderer emits (current - previous) NDC motion * 0.5. AMD expects current-to-previous pixels.
        prep.motionVectorScale = {-static_cast<float>(frame.render_width), static_cast<float>(frame.render_height)};
        prep.frameTimeDelta = frame.frame_time_ms;
        prep.cameraNear = frame.camera_near;
        prep.cameraFar = frame.camera_far;
        prep.cameraFovAngleVertical = frame.camera_fov_vertical_rad;
        prep.viewSpaceToMetersFactor = 1.0f;
        prep.depth = api_resource(frame.depth, FFX_API_RESOURCE_USAGE_DEPTHTARGET);
        prep.motionVectors = api_resource(frame.motion);
        return sdk_ok(sdk.Dispatch(&context, &prep.header), "prepare", error);
    }

    bool reset_needed(const Fsr3FrameGenerationFrame& frame) const {
        return frame.reset || !has_history || frame.frame_id != last_frame_id + 1;
    }

    void accept_frame(uint64_t frame_id) {
        has_history = true;
        last_frame_id = frame_id;
    }

    static ffxReturnCode_t interpolate_proxy(ffxDispatchDescFrameGeneration* dispatch, void* user) {
        auto& self = *static_cast<Impl*>(user);
        self.set_color_encoding(*dispatch);
        const auto result = self.sdk.Dispatch(&self.context, &dispatch->header);
        if (result == FFX_API_RETURN_OK && !dispatch->reset) {
            self.interpolations.fetch_add(1, std::memory_order_relaxed);
        }
        return result;
    }
};

Fsr3FrameGeneration::Fsr3FrameGeneration() : impl_(std::make_unique<Impl>()) {}
Fsr3FrameGeneration::~Fsr3FrameGeneration() { shutdown(); }

bool Fsr3FrameGeneration::load(const std::filesystem::path& dll, std::string& error) {
    error.clear();
    if (impl_->module) return true;
    std::error_code path_error;
    const auto absolute = std::filesystem::absolute(dll, path_error);
    if (dll.empty() || path_error) {
        error = "AMD FidelityFX runtime path is invalid";
        return false;
    }
    HMODULE module = LoadLibraryExW(absolute.c_str(), nullptr,
                                   LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!module) {
        error = "AMD FidelityFX runtime could not be loaded (Windows error " + std::to_string(GetLastError()) + ")";
        return false;
    }
    ffxFunctions sdk{};
    ffxLoadFunctions(&sdk, module);
    if (!sdk.CreateContext || !sdk.DestroyContext || !sdk.Configure || !sdk.Query || !sdk.Dispatch) {
        FreeLibrary(module);
        error = "AMD FidelityFX runtime is missing its required API exports";
        return false;
    }
    impl_->sdk = sdk;
    impl_->module = module;
    return true;
}

bool Fsr3FrameGeneration::initialize(ID3D12Device* device, const Fsr3FrameGenerationConfig& config,
                                      std::string& error) {
    error.clear();
    const uint32_t format = ffxApiGetSurfaceFormatDX12(config.color_format);
    if (!impl_->module || impl_->context || !device ||
        !config.display_width || !config.display_height || !config.max_render_width || !config.max_render_height ||
        config.display_width > D3D12_REQ_TEXTURE2D_U_OR_V_DIMENSION ||
        config.display_height > D3D12_REQ_TEXTURE2D_U_OR_V_DIMENSION ||
        config.max_render_width > config.display_width || config.max_render_height > config.display_height ||
        format == FFX_API_SURFACE_FORMAT_UNKNOWN || !std::isfinite(config.min_luminance) ||
        !std::isfinite(config.max_luminance) || config.min_luminance < 0.0f ||
        config.max_luminance <= config.min_luminance) {
        error = "AMD FidelityFX frame generation configuration is invalid";
        return false;
    }
    ffxCreateBackendDX12Desc backend{};
    backend.header.type = FFX_API_CREATE_CONTEXT_DESC_TYPE_BACKEND_DX12;
    backend.device = device;
    ffxCreateContextDescFrameGeneration create{};
    create.header = {FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATION, &backend.header};
    if (config.color_encoding != Fsr3ColorEncoding::Srgb) {
        create.flags = FFX_FRAMEGENERATION_ENABLE_HIGH_DYNAMIC_RANGE;
    }
    if (config.allow_async_preview) create.flags |= FFX_FRAMEGENERATION_ENABLE_ASYNC_WORKLOAD_SUPPORT;
    create.displaySize = {config.display_width, config.display_height};
    create.maxRenderSize = {config.max_render_width, config.max_render_height};
    create.backBufferFormat = format;
    if (!sdk_ok(impl_->sdk.CreateContext(&impl_->context, &create.header, nullptr), "context creation", error)) {
        impl_->context = nullptr;
        return false;
    }
    ffxQueryGetProviderVersion query{};
    query.header.type = FFX_API_QUERY_DESC_TYPE_GET_PROVIDER_VERSION;
    if (impl_->sdk.Query(&impl_->context, &query.header) == FFX_API_RETURN_OK && query.versionName) {
        impl_->version = query.versionName;
    }
    impl_->config = config;
    return true;
}

const std::string& Fsr3FrameGeneration::version() const { return impl_->version; }

bool Fsr3FrameGeneration::dispatch_offscreen(ID3D12GraphicsCommandList* list,
                                              const Fsr3FrameGenerationFrame& frame,
                                              bool& generated, std::string& error) {
    generated = false;
    error.clear();
    auto& impl = *impl_;
    const bool reset = impl.reset_needed(frame);
    impl.has_history = false;
    if (!impl.validate_frame(list, frame, error)) return false;
    const auto& cfg = impl.config;
    if (impl.proxy || frame.color.texture == frame.output.texture ||
        !texture_matches(frame.color, cfg.display_width, cfg.display_height, cfg.color_format) ||
        !texture_matches(frame.output, cfg.display_width, cfg.display_height, cfg.color_format,
                         D3D12_RESOURCE_FLAG_ALLOW_UNORDERED_ACCESS)) {
        error = "AMD FidelityFX requires distinct display-sized color and UAV output textures for offscreen use";
        return false;
    }
    ffxConfigureDescFrameGeneration config{};
    config.header.type = FFX_API_CONFIGURE_DESC_TYPE_FRAMEGENERATION;
    config.frameGenerationEnabled = true;
    config.flags = FFX_FRAMEGENERATION_FLAG_NO_SWAPCHAIN_CONTEXT_NOTIFY;
    config.generationRect = impl.full_frame();
    config.frameID = frame.frame_id;
    if (!sdk_ok(impl.sdk.Configure(&impl.context, &config.header), "offscreen configuration", error) ||
        !impl.prepare(list, frame, error)) {
        return false;
    }
    ffxDispatchDescFrameGeneration dispatch{};
    dispatch.header.type = FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATION;
    dispatch.commandList = list;
    dispatch.presentColor = api_resource(frame.color);
    dispatch.outputs[0] = api_resource(frame.output);
    dispatch.numGeneratedFrames = 1;
    dispatch.reset = reset;
    dispatch.generationRect = config.generationRect;
    dispatch.frameID = frame.frame_id;
    impl.set_color_encoding(dispatch);
    if (!sdk_ok(impl.sdk.Dispatch(&impl.context, &dispatch.header), "offscreen interpolation", error)) return false;
    impl.accept_frame(frame.frame_id);
    generated = !reset;
    return true;
}

void Fsr3FrameGeneration::reset_history() { impl_->has_history = false; }

bool Fsr3FrameGeneration::create_proxy_for_hwnd(HWND window, IDXGIFactory* factory, ID3D12CommandQueue* queue,
                                                const DXGI_SWAP_CHAIN_DESC1& desc,
                                                const DXGI_SWAP_CHAIN_FULLSCREEN_DESC* fullscreen,
                                                ComPtr<IDXGISwapChain4>& chain, std::string& error) {
    error.clear();
    auto& impl = *impl_;
    if (!impl.module || impl.swap_context || chain || !window || !factory || !queue) {
        error = "AMD FidelityFX proxy requires a DX12 queue and a window without an existing swap chain";
        return false;
    }
    auto proxy_desc = desc;
    DXGI_SWAP_CHAIN_FULLSCREEN_DESC fullscreen_desc{};
    if (fullscreen) fullscreen_desc = *fullscreen;
    IDXGISwapChain4* proxy = nullptr;
    ffxCreateContextDescFrameGenerationSwapChainForHwndDX12 create{};
    create.header.type = FFX_API_CREATE_CONTEXT_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_FOR_HWND_DX12;
    create.swapchain = &proxy;
    create.hwnd = window;
    create.desc = &proxy_desc;
    create.fullscreenDesc = fullscreen ? &fullscreen_desc : nullptr;
    create.dxgiFactory = factory;
    create.gameQueue = queue;
    if (!sdk_ok(impl.sdk.CreateContext(&impl.swap_context, &create.header, nullptr), "proxy creation", error)) {
        impl.swap_context = nullptr;
        return false;
    }
    if (!proxy) {
        impl.sdk.DestroyContext(&impl.swap_context, nullptr);
        impl.swap_context = nullptr;
        error = "AMD FidelityFX proxy creation returned no swap chain";
        return false;
    }
    impl.proxy.Attach(proxy);
    chain = impl.proxy;
    return true;
}

bool Fsr3FrameGeneration::prepare_proxy(ID3D12GraphicsCommandList* list,
                                         const Fsr3FrameGenerationFrame& frame, std::string& error) {
    error.clear();
    auto& impl = *impl_;
    if (!impl.validate_frame(list, frame, error)) return false;
    if (!impl.proxy || (frame.color.texture &&
        !texture_matches(frame.color, impl.config.display_width, impl.config.display_height,
                         impl.config.color_format))) {
        error = "AMD FidelityFX proxy or display-sized HUDless color is unavailable";
        return false;
    }
    // A discontinuity disables generation for this Present. The next enabled Present resets SDK history.
    if (frame.reset || (impl.proxy_enabled && impl.reset_needed(frame))) {
        return disable_proxy(error);
    }
    ffxConfigureDescFrameGeneration config{};
    config.header.type = FFX_API_CONFIGURE_DESC_TYPE_FRAMEGENERATION;
    config.swapChain = impl.proxy.Get();
    config.frameGenerationEnabled = true;
    config.allowAsyncWorkloads = impl.config.allow_async_preview && !frame.color.texture;
    config.frameGenerationCallback = &Impl::interpolate_proxy;
    config.frameGenerationCallbackUserContext = &impl;
    config.HUDLessColor = api_resource(frame.color);
    config.generationRect = impl.full_frame();
    config.frameID = frame.frame_id;
    if (!sdk_ok(impl.sdk.Configure(&impl.context, &config.header), "proxy configuration", error)) return false;
    impl.proxy_enabled = true;
    impl.proxy_async = config.allowAsyncWorkloads;
    if (!impl.prepare(list, frame, error)) {
        std::string ignored;
        disable_proxy(ignored);
        return false;
    }
    impl.accept_frame(frame.frame_id);
    return true;
}

bool Fsr3FrameGeneration::disable_proxy(std::string& error) {
    error.clear();
    auto& impl = *impl_;
    impl.has_history = false;
    if (!impl.proxy_enabled) return true;
    ffxConfigureDescFrameGeneration config{};
    config.header.type = FFX_API_CONFIGURE_DESC_TYPE_FRAMEGENERATION;
    config.swapChain = impl.proxy.Get();
    config.allowAsyncWorkloads = impl.proxy_async;
    config.frameID = impl.last_frame_id + 1;
    if (!sdk_ok(impl.sdk.Configure(&impl.context, &config.header), "proxy disable", error)) return false;
    impl.proxy_enabled = false;
    return true;
}

bool Fsr3FrameGeneration::wait_proxy(std::string& error) {
    error.clear();
    auto& impl = *impl_;
    if (!impl.swap_context) return true;
    ffxDispatchDescFrameGenerationSwapChainWaitForPresentsDX12 wait{};
    wait.header.type = FFX_API_DISPATCH_DESC_TYPE_FRAMEGENERATIONSWAPCHAIN_WAIT_FOR_PRESENTS_DX12;
    return sdk_ok(impl.sdk.Dispatch(&impl.swap_context, &wait.header), "wait for proxy presents", error);
}

uint64_t Fsr3FrameGeneration::proxy_interpolations() const {
    return impl_->interpolations.load(std::memory_order_relaxed);
}

bool Fsr3FrameGeneration::proxy_uses_async() const {
    return impl_->proxy_enabled && impl_->proxy_async;
}

void Fsr3FrameGeneration::shutdown() {
    auto& impl = *impl_;
    if (!impl.module) return;
    std::string ignored;
    disable_proxy(ignored);
    wait_proxy(ignored);
    if (impl.context) impl.sdk.DestroyContext(&impl.context, nullptr);
    if (impl.swap_context) impl.sdk.DestroyContext(&impl.swap_context, nullptr);
    impl.proxy.Reset();
    FreeLibrary(impl.module);
    impl.module = nullptr;
    impl.sdk = {};
    impl.context = nullptr;
    impl.swap_context = nullptr;
    impl.config = {};
    impl.version.clear();
    impl.last_frame_id = 0;
    impl.has_history = false;
    impl.proxy_enabled = false;
    impl.proxy_async = false;
    impl.interpolations.store(0, std::memory_order_relaxed);
}

} // namespace e3d::dx12
