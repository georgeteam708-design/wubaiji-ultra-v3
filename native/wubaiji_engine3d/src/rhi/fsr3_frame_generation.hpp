#pragma once

#include "core/math_types.hpp"
#include "rhi/dx12_device.hpp"

#include <cstdint>
#include <filesystem>
#include <memory>
#include <string>

namespace e3d::dx12 {

enum class Fsr3ColorEncoding { Srgb, ScRgb, Pq };

struct Fsr3FrameGenerationConfig {
    uint32_t display_width = 0;
    uint32_t display_height = 0;
    uint32_t max_render_width = 0;
    uint32_t max_render_height = 0;
    DXGI_FORMAT color_format = DXGI_FORMAT_UNKNOWN;
    Fsr3ColorEncoding color_encoding = Fsr3ColorEncoding::Srgb;
    float min_luminance = 0.0f;
    float max_luminance = 1000.0f;
    bool allow_async_preview = false;
};

struct Fsr3FrameGenerationResource {
    ID3D12Resource* texture = nullptr;
    D3D12_RESOURCE_STATES state = D3D12_RESOURCE_STATE_NON_PIXEL_SHADER_RESOURCE;
};

struct Fsr3FrameGenerationFrame {
    Fsr3FrameGenerationResource color;
    Fsr3FrameGenerationResource depth;
    Fsr3FrameGenerationResource motion;
    Fsr3FrameGenerationResource output;
    uint32_t render_width = 0;
    uint32_t render_height = 0;
    uint64_t frame_id = 0;
    glm::mat4 view_matrix{1.0f};
    float jitter_x = 0.0f;
    float jitter_y = 0.0f;
    float camera_near = 0.05f;
    float camera_far = 4000.0f;
    float camera_fov_vertical_rad = 45.0f * kDegToRad;
    float frame_time_ms = 1000.0f / 60.0f;
    bool reset = false;
};

class Fsr3FrameGeneration {
public:
    Fsr3FrameGeneration();
    ~Fsr3FrameGeneration();
    Fsr3FrameGeneration(const Fsr3FrameGeneration&) = delete;
    Fsr3FrameGeneration& operator=(const Fsr3FrameGeneration&) = delete;

    bool load(const std::filesystem::path& dll, std::string& error);
    bool initialize(ID3D12Device* device, const Fsr3FrameGenerationConfig& config, std::string& error);
    const std::string& version() const;

    // Submit successive frames in order on the same direct queue and wait for its fence before teardown.
    // The SDK writes an output to seed history on reset as well. Expose it only when generated is true.
    bool dispatch_offscreen(ID3D12GraphicsCommandList* list, const Fsr3FrameGenerationFrame& frame,
                            bool& generated, std::string& error);
    void reset_history();

    // Release the window's previous chain first. Release all returned chain references before shutdown().
    bool create_proxy_for_hwnd(HWND window, IDXGIFactory* factory, ID3D12CommandQueue* queue,
                               const DXGI_SWAP_CHAIN_DESC1& desc,
                               const DXGI_SWAP_CHAIN_FULLSCREEN_DESC* fullscreen,
                               ComPtr<IDXGISwapChain4>& chain, std::string& error);
    // Prepare must run in the game command list before Present. Color is optional HUDless content;
    // when absent the proxy uses its own back buffer.
    bool prepare_proxy(ID3D12GraphicsCommandList* list, const Fsr3FrameGenerationFrame& frame,
                       std::string& error);
    bool disable_proxy(std::string& error);
    bool wait_proxy(std::string& error);
    uint64_t proxy_interpolations() const;
    bool proxy_uses_async() const;
    void shutdown();

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

} // namespace e3d::dx12
