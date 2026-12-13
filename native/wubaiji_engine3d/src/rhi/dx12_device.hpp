#pragma once

#ifndef WIN32_LEAN_AND_MEAN
#  define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#  define NOMINMAX
#endif
#include <windows.h>
#include <d3d12.h>
#include <dxgi1_6.h>
#include <wrl/client.h>

#include "core/platform_intel.hpp"
#include "rhi/dxr_caps.hpp"

#include <array>
#include <cstdint>
#include <atomic>
#include <functional>
#include <memory>
#include <optional>
#include <string>

namespace e3d::dx12 {

using Microsoft::WRL::ComPtr;

constexpr uint32_t kFrameCount = 3;

struct HdrDisplayCapabilities {
    bool supported = false;
    bool enabled = false;
    uint32_t bits_per_channel = 8;
    uint32_t color_space = 0;
    float min_nits = 0.0f;
    float max_nits = 80.0f;
    float max_full_frame_nits = 80.0f;
    float os_sdr_white_nits = 80.0f;
    float headroom = 1.0f;
    std::string display_name;
};

struct DescriptorHandle {
    D3D12_CPU_DESCRIPTOR_HANDLE cpu{};
    D3D12_GPU_DESCRIPTOR_HANDLE gpu{};
    uint32_t index = 0;
};

class DescriptorHeapAllocator {
public:
    bool init(ID3D12Device* device, D3D12_DESCRIPTOR_HEAP_TYPE type, uint32_t capacity, bool shader_visible);
    void shutdown();
    void reset();
    DescriptorHandle allocate();
    DescriptorHandle at(uint32_t index) const;
    ID3D12DescriptorHeap* heap() const { return heap_.Get(); }
    uint32_t descriptor_size() const { return descriptor_size_; }
    uint32_t used() const { return next_index_; }
    uint32_t capacity() const { return capacity_; }

private:
    ComPtr<ID3D12DescriptorHeap> heap_;
    D3D12_CPU_DESCRIPTOR_HANDLE cpu_start_{};
    D3D12_GPU_DESCRIPTOR_HANDLE gpu_start_{};
    uint32_t descriptor_size_ = 0;
    uint32_t capacity_ = 0;
    uint32_t next_index_ = 0;
    bool shader_visible_ = false;
};

struct FrameContext {
    ComPtr<ID3D12CommandAllocator> allocator;
    uint64_t fence_value = 0;
};

struct FrameSlotWaitTicket {
    // Keep the HANDLE alive until after the borrowed fence and device are released.
    std::shared_ptr<void> event;
    ComPtr<ID3D12Device> device;
    ComPtr<ID3D12Fence> fence;
    uint64_t value;
    uint32_t index;
};

struct FrameSlotWaitResult {
    bool complete = false;
    HRESULT device_error = S_OK;
};

class Dx12Device {
public:
    Dx12Device() = default;
    ~Dx12Device();

    bool initialize(bool prefer_warp, bool enable_debug_layer, std::string& out_error);
    void shutdown();

    void wait_idle();
    bool wait_for_frame(uint32_t frame_index);
    std::optional<FrameSlotWaitTicket> borrow_frame_slot(uint32_t index) const;
    static FrameSlotWaitResult await_frame_slot(const FrameSlotWaitTicket& ticket,
                                               const std::atomic<bool>& stop_requested);
    bool accept_frame_slot(const FrameSlotWaitTicket& ticket, FrameSlotWaitResult result, uint32_t index);
    HRESULT frame_signal_error() const { return frame_signal_error_; }
    bool frame_complete(uint32_t frame_index) const;
    uint64_t signal_frame(uint32_t frame_index);
    bool is_device_removed() const;
    HRESULT device_removed_reason() const;
    void mark_device_removed(HRESULT hr);

    IDXGIFactory6* factory() const { return factory_.Get(); }
    IDXGIAdapter1* adapter() const { return adapter_.Get(); }
    ID3D12Device* device() const { return device_.Get(); }
    ID3D12CommandQueue* queue() const { return queue_.Get(); }
    ID3D12GraphicsCommandList* cmd_list() const { return cmd_list_.Get(); }
    ID3D12Fence* frame_fence() const { return fence_.Get(); }
    FrameContext& frame_context(uint32_t idx) { return frames_[idx % kFrameCount]; }

    DescriptorHeapAllocator& rtv_heap() { return rtv_heap_; }
    DescriptorHeapAllocator& dsv_heap() { return dsv_heap_; }
    DescriptorHeapAllocator& srv_heap() { return srv_heap_; }

    const IntelGpuProfile& gpu_profile() const { return gpu_profile_; }
    const DxrCaps& dxr_caps() const { return dxr_caps_; }
    const CpuCapabilities& cpu_caps() const { return cpu_caps_; }
    bool tearing_supported() const { return tearing_supported_; }

    /* Query live Windows Advanced Color + DXGI 1.6 HDR state for a given HWND. */
    HdrDisplayCapabilities query_hdr_display(HWND hwnd) const;

    /* Helper for creating transient upload command execution synchronously (startup/asset load). */
    bool execute_immediate(const std::function<void(ID3D12GraphicsCommandList*)>& record);

private:
    ComPtr<IDXGIFactory6> factory_;
    ComPtr<IDXGIAdapter1> adapter_;
    ComPtr<ID3D12Device> device_;
    ComPtr<ID3D12CommandQueue> queue_;
    ComPtr<ID3D12GraphicsCommandList> cmd_list_;
    ComPtr<ID3D12CommandAllocator> immediate_alloc_;
    ComPtr<ID3D12GraphicsCommandList> immediate_cmd_;

    std::array<FrameContext, kFrameCount> frames_;
    ComPtr<ID3D12Fence> fence_;
    HANDLE fence_event_ = nullptr;
    std::shared_ptr<void> frame_slot_event_;
    uint64_t next_fence_value_ = 1;

    DescriptorHeapAllocator rtv_heap_;
    DescriptorHeapAllocator dsv_heap_;
    DescriptorHeapAllocator srv_heap_;

    CpuCapabilities cpu_caps_;
    IntelGpuProfile gpu_profile_;
    DxrCaps dxr_caps_;
    bool tearing_supported_ = false;
    bool initialized_ = false;
    bool device_removed_ = false;
    HRESULT device_removed_reason_ = S_OK;
    HRESULT frame_signal_error_ = S_OK;
    bool wait_for_fence_value(uint64_t value, HANDLE event);
};

std::string hr_to_string(HRESULT hr, const char* op);

} // namespace e3d::dx12
