#include "rhi/dx12_swapchain.hpp"

#include <algorithm>

namespace e3d::dx12 {
namespace {

DXGI_COLOR_SPACE_TYPE color_space(DXGI_FORMAT format) {
    if (format == DXGI_FORMAT_R10G10B10A2_UNORM) return DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020;
    if (format == DXGI_FORMAT_R16G16B16A16_FLOAT) return DXGI_COLOR_SPACE_RGB_FULL_G10_NONE_P709;
    return DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709;
}

void apply_hdr10_metadata(IDXGISwapChain4* chain, const HdrDisplayCapabilities& display) {
    const float peak = std::clamp(display.max_nits, 80.0f, 10000.0f);
    DXGI_HDR_METADATA_HDR10 metadata{
        {35400, 14600}, {8500, 39850}, {6550, 2300}, {15635, 16450},
        static_cast<UINT>(peak),
        static_cast<UINT>(std::clamp(display.min_nits, 0.0f, peak) * 10000.0f),
        0, 0};
    chain->SetHDRMetaData(DXGI_HDR_METADATA_TYPE_HDR10, sizeof(metadata), &metadata);
}

} // namespace

bool Dx12SwapChain::initialize(
    Dx12Device& dev,
    HWND hwnd,
    uint32_t width,
    uint32_t height,
    bool prefer_hdr,
    std::string& out_error,
    bool hdr10) {
    shutdown();
    hwnd_ = hwnd;
    prefer_hdr_ = prefer_hdr;
    width_ = std::clamp(width, 1u, 8192u);
    height_ = std::clamp(height, 1u, 8192u);
    return restore_native(dev, out_error, hdr10);
}

bool Dx12SwapChain::restore_native(Dx12Device& dev, std::string& out_error) {
    return restore_native(dev, out_error, false);
}

bool Dx12SwapChain::restore_native(Dx12Device& dev, std::string& out_error, bool hdr10) {
    // The heap advances monotonically. Drop the old buffers and wait handle,
    // then overwrite the same views. Only a full shutdown forgets the slots.
    detach_raw().Reset();
    headless_target_.resource.Reset();
    headless_ = (hwnd_ == nullptr || !IsWindow(hwnd_));
    hdr_info_ = dev.query_hdr_display(hwnd_);
    hdr_active_ = prefer_hdr_ && (headless_ || hdr_info_.enabled);
    if (hdr10 && (!hdr_active_ || headless_)) {
        out_error = "The window cannot use an HDR10 swap chain";
        return false;
    }
    format_ = hdr10 ? DXGI_FORMAT_R10G10B10A2_UNORM :
        hdr_active_ ? DXGI_FORMAT_R16G16B16A16_FLOAT : DXGI_FORMAT_R8G8B8A8_UNORM;

    if (headless_) {
        const float clear[4] = {0.0f, 0.0f, 0.0f, 1.0f};
        if (!create_render_target_2d(dev, width_, height_, format_, false, headless_target_, clear)) {
            out_error = "Failed to create headless DX12 render target";
            return false;
        }
        return true;
    }

    DXGI_SWAP_CHAIN_DESC1 desc{};
    desc.Width = width_;
    desc.Height = height_;
    desc.Format = format_;
    desc.SampleDesc.Count = 1;
    desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    desc.BufferCount = kFrameCount;
    desc.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
    desc.AlphaMode = DXGI_ALPHA_MODE_IGNORE;
    desc.Scaling = DXGI_SCALING_STRETCH;
    tearing_enabled_ = dev.tearing_supported();
    waitable_enabled_ = true;
    desc.Flags = DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT |
                 (tearing_enabled_ ? DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING : 0u);

    ComPtr<IDXGISwapChain1> sc1;
    HRESULT hr = dev.factory()->CreateSwapChainForHwnd(dev.queue(), hwnd_, &desc, nullptr, nullptr, &sc1);
    if (FAILED(hr) && hdr_active_ && !hdr10) {
        /* Fallback to SDR RGBA8 if FP16 scRGB swapchain rejected by driver */
        hdr_active_ = false;
        format_ = DXGI_FORMAT_R8G8B8A8_UNORM;
        desc.Format = format_;
        hr = dev.factory()->CreateSwapChainForHwnd(dev.queue(), hwnd_, &desc, nullptr, nullptr, &sc1);
    }
    if (FAILED(hr)) {
        waitable_enabled_ = false;
        desc.Flags = tearing_enabled_ ? DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING : 0u;
        hr = dev.factory()->CreateSwapChainForHwnd(dev.queue(), hwnd_, &desc, nullptr, nullptr, &sc1);
    }
    if (FAILED(hr)) {
        out_error = hr_to_string(hr, "CreateSwapChainForHwnd");
        return false;
    }
    dev.factory()->MakeWindowAssociation(hwnd_, DXGI_MWA_NO_ALT_ENTER);
    hr = sc1.As(&swapchain_);
    if (FAILED(hr)) {
        out_error = hr_to_string(hr, "IDXGISwapChain4");
        return false;
    }
    if (waitable_enabled_) {
        swapchain_->SetMaximumFrameLatency(2);
        frame_latency_waitable_ = swapchain_->GetFrameLatencyWaitableObject();
    }

    if (hdr_active_) {
        UINT support = 0;
        const auto space = color_space(format_);
        if (SUCCEEDED(swapchain_->CheckColorSpaceSupport(space, &support)) &&
            (support & DXGI_SWAP_CHAIN_COLOR_SPACE_SUPPORT_FLAG_PRESENT) &&
            SUCCEEDED(swapchain_->SetColorSpace1(space))) {
            if (hdr10) apply_hdr10_metadata(swapchain_.Get(), hdr_info_);
        } else if (hdr10) {
            out_error = "The swap chain cannot present HDR10 BT.2020";
            detach_raw().Reset();
            return false;
        } else {
            hdr_active_ = false;
        }
    }

    return create_backbuffer_views(dev, out_error);
}

bool Dx12SwapChain::create_backbuffer_views(Dx12Device& dev, std::string& out_error) {
    for (uint32_t i = 0; i < kFrameCount; ++i) {
        buffers_[i].Reset();
        HRESULT hr = swapchain_->GetBuffer(i, IID_PPV_ARGS(&buffers_[i]));
        if (FAILED(hr)) {
            out_error = hr_to_string(hr, "SwapChain GetBuffer");
            return false;
        }
        if (rtvs_[i].cpu.ptr == 0) rtvs_[i] = dev.rtv_heap().allocate();
        if (rtvs_[i].cpu.ptr == 0) {
            out_error = "DX12 RTV descriptor heap exhausted";
            return false;
        }
        dev.device()->CreateRenderTargetView(buffers_[i].Get(), nullptr, rtvs_[i].cpu);
        states_[i] = D3D12_RESOURCE_STATE_PRESENT;
    }
    ++presentation_generation_;
    return true;
}

bool Dx12SwapChain::resize(
    Dx12Device& dev,
    uint32_t width,
    uint32_t height,
    bool prefer_hdr,
    std::string& out_error) {
    /* Minimized window (0x0) protection: preserve valid swapchain buffers without failing DXGI! */
    if (width == 0 || height == 0) return true;
    prefer_hdr_ = prefer_hdr;
    const uint32_t w = std::clamp(width, 1u, 8192u);
    const uint32_t h = std::clamp(height, 1u, 8192u);
    hdr_info_ = dev.query_hdr_display(hwnd_);
    const bool want_hdr = prefer_hdr && (headless_ || hdr_info_.enabled);
    const DXGI_FORMAT want_fmt = want_hdr ? (uses_pq() ? format_ : DXGI_FORMAT_R16G16B16A16_FLOAT) :
        DXGI_FORMAT_R8G8B8A8_UNORM;

    if (w == width_ && h == height_ && want_fmt == format_) return true;

    dev.wait_idle();
    width_ = w;
    height_ = h;
    hdr_active_ = want_hdr;
    format_ = want_fmt;

    if (headless_) {
        headless_target_.resource.Reset();
        const float clear[4] = {0.0f, 0.0f, 0.0f, 1.0f};
        if (!create_render_target_2d(dev, width_, height_, format_, false, headless_target_, clear)) {
            out_error = "Failed to resize headless DX12 render target";
            return false;
        }
        return true;
    }

    for (auto& b : buffers_) b.Reset();
    const UINT flags = (waitable_enabled_ ? DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT : 0u) |
                       (tearing_enabled_ ? DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING : 0u);
    HRESULT hr = swapchain_->ResizeBuffers(kFrameCount, width_, height_, format_, flags);
    if (FAILED(hr)) {
        out_error = hr_to_string(hr, "SwapChain ResizeBuffers");
        return false;
    }
    swapchain_->SetColorSpace1(color_space(format_));
    if (uses_pq()) apply_hdr10_metadata(swapchain_.Get(), hdr_info_);
    return create_backbuffer_views(dev, out_error);
}

void Dx12SwapChain::shutdown() {
    detach_raw().Reset();
    rtvs_.fill({});
    states_.fill(D3D12_RESOURCE_STATE_COMMON);
    headless_target_ = {};
    headless_ = true;
}

void Dx12SwapChain::release_latency_waitable() {
    if (frame_latency_waitable_ && owns_latency_waitable_) CloseHandle(frame_latency_waitable_);
    frame_latency_waitable_ = nullptr;
    owns_latency_waitable_ = true;
}

ComPtr<IDXGISwapChain4> Dx12SwapChain::detach_raw() {
    release_backbuffers();
    release_latency_waitable();
    return std::move(swapchain_);
}

void Dx12SwapChain::wait_for_frame_latency(uint32_t timeout_ms) {
    if (!headless_ && frame_latency_waitable_) {
        WaitForSingleObjectEx(frame_latency_waitable_, timeout_ms, TRUE);
    }
}

void Dx12SwapChain::release_backbuffers() {
    for (auto& b : buffers_) b.Reset();
}

UINT Dx12SwapChain::swapchain_flags() const noexcept {
    return (waitable_enabled_ ? DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT : 0u) |
           (tearing_enabled_ ? DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING : 0u);
}

bool Dx12SwapChain::refresh_after_proxy_resize(
    Dx12Device& dev,
    uint32_t width,
    uint32_t height,
    DXGI_FORMAT fmt,
    bool hdr_active,
    std::string& out_error) {
    width_ = std::clamp(width, 1u, 8192u);
    height_ = std::clamp(height, 1u, 8192u);
    format_ = fmt;
    hdr_active_ = hdr_active;
    if (swapchain_) {
        swapchain_->SetColorSpace1(color_space(format_));
        if (uses_pq()) apply_hdr10_metadata(swapchain_.Get(), hdr_info_);
    }
    return create_backbuffer_views(dev, out_error);
}

bool Dx12SwapChain::adopt_proxy_swapchain(Dx12Device& dev, ComPtr<IDXGISwapChain4> proxy, std::string& out_error,
                                          bool owns_latency_waitable) {
    DXGI_SWAP_CHAIN_DESC1 desc{};
    if (!proxy || FAILED(proxy->GetDesc1(&desc)) || desc.BufferCount != kFrameCount ||
        desc.Width != width_ || desc.Height != height_ || desc.Format != format_) {
        out_error = "DX12 proxy does not match the current swap chain";
        return false;
    }
    const HRESULT color_result = proxy->SetColorSpace1(color_space(format_));
    if (hdr_active_ && FAILED(color_result)) {
        out_error = hr_to_string(color_result, "Set DX12 proxy HDR color space");
        return false;
    }
    detach_raw().Reset();
    swapchain_ = std::move(proxy);
    if (uses_pq()) apply_hdr10_metadata(swapchain_.Get(), hdr_info_);
    waitable_enabled_ = (desc.Flags & DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT) != 0;
    tearing_enabled_ = (desc.Flags & DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING) != 0;
    owns_latency_waitable_ = owns_latency_waitable;
    if (waitable_enabled_) {
        swapchain_->SetMaximumFrameLatency(2);
        frame_latency_waitable_ = swapchain_->GetFrameLatencyWaitableObject();
    }
    return create_backbuffer_views(dev, out_error);
}

uint32_t Dx12SwapChain::current_backbuffer_index() const {
    return headless_ ? (headless_frame_idx_ % kFrameCount) : swapchain_->GetCurrentBackBufferIndex();
}

ID3D12Resource* Dx12SwapChain::current_resource() const {
    return headless_ ? headless_target_.resource.Get() : buffers_[current_backbuffer_index()].Get();
}

DescriptorHandle Dx12SwapChain::current_rtv() const {
    return headless_ ? headless_target_.rtv : rtvs_[current_backbuffer_index()];
}

D3D12_RESOURCE_STATES& Dx12SwapChain::current_state() {
    return headless_ ? headless_target_.state : states_[current_backbuffer_index()];
}

bool Dx12SwapChain::present(bool vsync) {
    if (headless_) {
        ++headless_frame_idx_;
        last_present_hr_ = S_OK;
        return true;
    }
    if (!swapchain_) {
        last_present_hr_ = E_FAIL;
        return false;
    }
    const UINT sync_interval = vsync ? 1u : 0u;
    const UINT flags = (!vsync && tearing_enabled_) ? DXGI_PRESENT_ALLOW_TEARING : 0u;
    last_present_hr_ = swapchain_->Present(sync_interval, flags);
    return SUCCEEDED(last_present_hr_);
}

bool Dx12SwapChain::actual_present_count(uint32_t& count) const {
    return swapchain_ && SUCCEEDED(swapchain_->GetLastPresentCount(&count));
}

HRESULT Dx12SwapChain::read_display_frame_statistics(DXGI_FRAME_STATISTICS& statistics) const {
    statistics = {};
    return swapchain_ ? swapchain_->GetFrameStatistics(&statistics) : DXGI_ERROR_UNSUPPORTED;
}

} // namespace e3d::dx12
