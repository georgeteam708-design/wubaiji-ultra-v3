#pragma once

#include "rhi/dx12_device.hpp"
#include "rhi/dx12_memory.hpp"

#include <array>
#include <cstdint>
#include <string>

namespace e3d::dx12 {

class Dx12SwapChain {
public:
    bool initialize(Dx12Device& dev, HWND hwnd, uint32_t width, uint32_t height, bool prefer_hdr,
                    std::string& out_error, bool hdr10 = false);
    void shutdown();
    bool resize(Dx12Device& dev, uint32_t width, uint32_t height, bool prefer_hdr, std::string& out_error);

    uint32_t current_backbuffer_index() const;
    ID3D12Resource* current_resource() const;
    DescriptorHandle current_rtv() const;
    D3D12_RESOURCE_STATES& current_state();

    bool present(bool vsync);
    HRESULT last_present_hr() const { return last_present_hr_; }
    uint64_t presentation_generation() const { return presentation_generation_; }
    bool device_lost() const {
        return last_present_hr_ == DXGI_ERROR_DEVICE_REMOVED || last_present_hr_ == DXGI_ERROR_DEVICE_RESET;
    }
    bool actual_present_count(uint32_t& count) const;
    HRESULT read_display_frame_statistics(DXGI_FRAME_STATISTICS& statistics) const;
    void wait_for_frame_latency(uint32_t timeout_ms = 16);
    bool adopt_proxy_swapchain(Dx12Device& dev, ComPtr<IDXGISwapChain4> proxy, std::string& out_error,
                               bool owns_latency_waitable = true);
    // Rebuild on the same idle device without discarding its descriptor slots.
    bool restore_native(Dx12Device& dev, std::string& out_error);
    bool restore_native(Dx12Device& dev, std::string& out_error, bool hdr10);
    void release_backbuffers();
    bool refresh_after_proxy_resize(Dx12Device& dev, uint32_t width, uint32_t height, DXGI_FORMAT fmt, bool hdr_active, std::string& out_error);
    UINT swapchain_flags() const noexcept;
    ComPtr<IDXGISwapChain4> detach_raw();

    bool is_headless() const { return headless_; }
    HWND window() const { return hwnd_; }
    bool is_hdr_active() const { return hdr_active_; }
    bool uses_pq() const { return format_ == DXGI_FORMAT_R10G10B10A2_UNORM; }
    DXGI_FORMAT format() const { return format_; }
    uint32_t width() const { return width_; }
    uint32_t height() const { return height_; }
    const HdrDisplayCapabilities& hdr_info() const { return hdr_info_; }
    IDXGISwapChain4* raw() const { return swapchain_.Get(); }
    D3D12_GPU_DESCRIPTOR_HANDLE headless_srv() const { return headless_target_.srv.gpu; }

private:
    bool create_backbuffer_views(Dx12Device& dev, std::string& out_error);
    void release_latency_waitable();

    ComPtr<IDXGISwapChain4> swapchain_;
    std::array<ComPtr<ID3D12Resource>, kFrameCount> buffers_;
    std::array<DescriptorHandle, kFrameCount> rtvs_{};
    std::array<D3D12_RESOURCE_STATES, kFrameCount> states_{};
    RenderTarget2D headless_target_;

    HWND hwnd_ = nullptr;
    uint32_t width_ = 1;
    uint32_t height_ = 1;
    DXGI_FORMAT format_ = DXGI_FORMAT_R8G8B8A8_UNORM;
    HdrDisplayCapabilities hdr_info_;
    bool headless_ = true;
    bool hdr_active_ = false;
    bool prefer_hdr_ = false;
    bool tearing_enabled_ = false;
    bool waitable_enabled_ = false;
    bool owns_latency_waitable_ = true;
    HANDLE frame_latency_waitable_ = nullptr;
    uint32_t headless_frame_idx_ = 0;
    uint64_t presentation_generation_ = 0;
    HRESULT last_present_hr_ = S_OK;
};

} // namespace e3d::dx12
