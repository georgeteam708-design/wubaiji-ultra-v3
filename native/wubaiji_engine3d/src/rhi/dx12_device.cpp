#include "rhi/dx12_device.hpp"
#include "rhi/fence_event_wait.hpp"

#include <cstdio>
#include <cwchar>
#include <functional>
#include <vector>

namespace e3d::dx12 {
namespace {

std::string wide_to_utf8(const wchar_t* w) {
    if (!w || !w[0]) return {};
    const int len = WideCharToMultiByte(CP_UTF8, 0, w, -1, nullptr, 0, nullptr, nullptr);
    if (len <= 1) return {};
    std::string s(static_cast<size_t>(len - 1), '\0');
    WideCharToMultiByte(CP_UTF8, 0, w, -1, s.data(), len, nullptr, nullptr);
    return s;
}

void query_advanced_color_for_device(const wchar_t* gdi_name, HdrDisplayCapabilities& out) {
    UINT32 path_count = 0, mode_count = 0;
    LONG status = ERROR_INSUFFICIENT_BUFFER;
    std::vector<DISPLAYCONFIG_PATH_INFO> paths;
    std::vector<DISPLAYCONFIG_MODE_INFO> modes;
    for (int attempt = 0; attempt < 3 && status == ERROR_INSUFFICIENT_BUFFER; ++attempt) {
        status = GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, &path_count, &mode_count);
        if (status != ERROR_SUCCESS) return;
        paths.resize(path_count);
        modes.resize(mode_count);
        status = QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, &path_count, paths.data(), &mode_count, modes.data(), nullptr);
    }
    if (status != ERROR_SUCCESS) return;

    for (UINT32 i = 0; i < path_count; ++i) {
        const auto& path = paths[i];
        DISPLAYCONFIG_SOURCE_DEVICE_NAME src{};
        src.header = {DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME, sizeof(src), path.sourceInfo.adapterId, path.sourceInfo.id};
        if (DisplayConfigGetDeviceInfo(&src.header) != ERROR_SUCCESS || std::wcscmp(gdi_name, src.viewGdiDeviceName) != 0) {
            continue;
        }
        DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO ac{};
        ac.header = {DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO, sizeof(ac), path.targetInfo.adapterId, path.targetInfo.id};
        if (DisplayConfigGetDeviceInfo(&ac.header) == ERROR_SUCCESS) {
            out.supported = ac.advancedColorSupported != 0;
            out.enabled = ac.advancedColorEnabled != 0;
            out.bits_per_channel = ac.bitsPerColorChannel;
        }
        DISPLAYCONFIG_TARGET_DEVICE_NAME tgt{};
        tgt.header = {DISPLAYCONFIG_DEVICE_INFO_GET_TARGET_NAME, sizeof(tgt), path.targetInfo.adapterId, path.targetInfo.id};
        if (DisplayConfigGetDeviceInfo(&tgt.header) == ERROR_SUCCESS) {
            const std::string friendly = wide_to_utf8(tgt.monitorFriendlyDeviceName);
            if (!friendly.empty()) out.display_name = friendly;
        }
        DISPLAYCONFIG_SDR_WHITE_LEVEL white{};
        white.header = {DISPLAYCONFIG_DEVICE_INFO_GET_SDR_WHITE_LEVEL, sizeof(white), path.targetInfo.adapterId, path.targetInfo.id};
        if (DisplayConfigGetDeviceInfo(&white.header) == ERROR_SUCCESS && white.SDRWhiteLevel > 0) {
            out.os_sdr_white_nits = static_cast<float>(white.SDRWhiteLevel) * 0.08f;
        }
        return;
    }
}

} // namespace

std::string hr_to_string(HRESULT hr, const char* op) {
    char buf[160];
    std::snprintf(buf, sizeof(buf), "%s failed (HRESULT=0x%08lX)", op ? op : "DX12", static_cast<unsigned long>(hr));
    return buf;
}

bool DescriptorHeapAllocator::init(
    ID3D12Device* device,
    D3D12_DESCRIPTOR_HEAP_TYPE type,
    uint32_t capacity,
    bool shader_visible) {
    D3D12_DESCRIPTOR_HEAP_DESC desc{};
    desc.Type = type;
    desc.NumDescriptors = capacity;
    desc.Flags = shader_visible ? D3D12_DESCRIPTOR_HEAP_FLAG_SHADER_VISIBLE : D3D12_DESCRIPTOR_HEAP_FLAG_NONE;
    if (FAILED(device->CreateDescriptorHeap(&desc, IID_PPV_ARGS(&heap_)))) return false;
    descriptor_size_ = device->GetDescriptorHandleIncrementSize(type);
    cpu_start_ = heap_->GetCPUDescriptorHandleForHeapStart();
    if (shader_visible) gpu_start_ = heap_->GetGPUDescriptorHandleForHeapStart();
    capacity_ = capacity;
    next_index_ = 0;
    shader_visible_ = shader_visible;
    return true;
}

void DescriptorHeapAllocator::shutdown() {
    heap_.Reset();
    cpu_start_ = {};
    gpu_start_ = {};
    descriptor_size_ = 0;
    capacity_ = 0;
    next_index_ = 0;
    shader_visible_ = false;
}

void DescriptorHeapAllocator::reset() {
    next_index_ = 0;
}

DescriptorHandle DescriptorHeapAllocator::allocate() {
    if (!heap_ || next_index_ >= capacity_) {
        return {};
    }
    return at(next_index_++);
}

DescriptorHandle DescriptorHeapAllocator::at(uint32_t index) const {
    DescriptorHandle h{};
    if (!heap_ || index >= capacity_) {
        return h;
    }
    h.index = index;
    h.cpu.ptr = cpu_start_.ptr + static_cast<SIZE_T>(index) * descriptor_size_;
    if (shader_visible_) {
        h.gpu.ptr = gpu_start_.ptr + static_cast<UINT64>(index) * descriptor_size_;
    }
    return h;
}

Dx12Device::~Dx12Device() {
    shutdown();
}

bool Dx12Device::initialize(bool prefer_warp, bool enable_debug_layer, std::string& out_error) {
    if (initialized_) return true;
    cpu_caps_ = detect_cpu_capabilities();

    UINT factory_flags = 0;
    if (enable_debug_layer) {
        ComPtr<ID3D12Debug> debug_ctrl;
        if (SUCCEEDED(D3D12GetDebugInterface(IID_PPV_ARGS(&debug_ctrl)))) {
            debug_ctrl->EnableDebugLayer();
            factory_flags |= DXGI_CREATE_FACTORY_DEBUG;
        }
    }

    HRESULT hr = CreateDXGIFactory2(factory_flags, IID_PPV_ARGS(&factory_));
    if (FAILED(hr)) {
        out_error = hr_to_string(hr, "CreateDXGIFactory2");
        return false;
    }

    BOOL allow_tearing = FALSE;
    if (SUCCEEDED(factory_->CheckFeatureSupport(DXGI_FEATURE_PRESENT_ALLOW_TEARING, &allow_tearing, sizeof(allow_tearing)))) {
        tearing_supported_ = (allow_tearing == TRUE);
    }

    bool is_warp = false;
    if (!prefer_warp) {
        for (UINT idx = 0;; ++idx) {
            ComPtr<IDXGIAdapter1> cand;
            if (factory_->EnumAdapterByGpuPreference(idx, DXGI_GPU_PREFERENCE_HIGH_PERFORMANCE, IID_PPV_ARGS(&cand)) == DXGI_ERROR_NOT_FOUND) {
                break;
            }
            DXGI_ADAPTER_DESC1 desc{};
            if (FAILED(cand->GetDesc1(&desc))) continue;
            if (desc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) continue;
            if (SUCCEEDED(D3D12CreateDevice(cand.Get(), D3D_FEATURE_LEVEL_11_0, IID_PPV_ARGS(&device_)))) {
                adapter_ = cand;
                break;
            }
        }
    }

    if (!device_) {
        ComPtr<IDXGIAdapter1> warp;
        hr = factory_->EnumWarpAdapter(IID_PPV_ARGS(&warp));
        if (FAILED(hr)) {
            out_error = hr_to_string(hr, "EnumWarpAdapter");
            return false;
        }
        hr = D3D12CreateDevice(warp.Get(), D3D_FEATURE_LEVEL_11_0, IID_PPV_ARGS(&device_));
        if (FAILED(hr)) {
            out_error = hr_to_string(hr, "D3D12CreateDevice(WARP)");
            return false;
        }
        adapter_ = warp;
        is_warp = true;
    }

    /* Probe DX12 hardware architecture & Intel Arc Xe3 / B390 capabilities */
    DXGI_ADAPTER_DESC1 adesc{};
    const bool has_desc = SUCCEEDED(adapter_->GetDesc1(&adesc));
    D3D12_FEATURE_DATA_ARCHITECTURE1 arch{};
    arch.NodeIndex = 0;
    const bool has_arch = SUCCEEDED(device_->CheckFeatureSupport(D3D12_FEATURE_ARCHITECTURE1, &arch, sizeof(arch)));

    D3D12_FEATURE_DATA_D3D12_OPTIONS1 opt1{};
    const bool has_opt1 = SUCCEEDED(device_->CheckFeatureSupport(D3D12_FEATURE_D3D12_OPTIONS1, &opt1, sizeof(opt1)));
    D3D12_FEATURE_DATA_D3D12_OPTIONS4 opt4{};
    const bool has_opt4 = SUCCEEDED(device_->CheckFeatureSupport(D3D12_FEATURE_D3D12_OPTIONS4, &opt4, sizeof(opt4)));
    const bool software = is_warp || !has_desc || (adesc.Flags & DXGI_ADAPTER_FLAG_SOFTWARE) != 0;
    dxr_caps_ = query_dxr_caps(device_.Get(), software);
    D3D12_FEATURE_DATA_D3D12_OPTIONS7 opt7{};
    const bool has_opt7 = SUCCEEDED(device_->CheckFeatureSupport(D3D12_FEATURE_D3D12_OPTIONS7, &opt7, sizeof(opt7)));

    gpu_profile_ = classify_gpu_profile(
        wide_to_utf8(adesc.Description),
        adesc.VendorId,
        adesc.DeviceId,
        has_arch && arch.UMA != FALSE,
        has_arch && arch.CacheCoherentUMA != FALSE,
        has_opt4 && opt4.Native16BitShaderOpsSupported != FALSE,
        has_opt1 && opt1.WaveOps != FALSE,
        has_opt7 && opt7.MeshShaderTier != D3D12_MESH_SHADER_TIER_NOT_SUPPORTED,
        dxr_caps_.tier != D3D12_RAYTRACING_TIER_NOT_SUPPORTED,
        is_warp,
        static_cast<uint64_t>(adesc.DedicatedVideoMemory),
        static_cast<uint64_t>(adesc.SharedSystemMemory));

    /* Live-probe UMA L0 zero-copy WRITE_COMBINE custom heap on the actual driver/adapter. */
    if (gpu_profile_.prefer_zero_copy_l0_upload) {
        D3D12_HEAP_PROPERTIES hp{};
        hp.Type = D3D12_HEAP_TYPE_CUSTOM;
        hp.CPUPageProperty = D3D12_CPU_PAGE_PROPERTY_WRITE_COMBINE;
        hp.MemoryPoolPreference = D3D12_MEMORY_POOL_L0;
        hp.CreationNodeMask = 1;
        hp.VisibleNodeMask = 1;
        D3D12_RESOURCE_DESC probe_desc{};
        probe_desc.Dimension = D3D12_RESOURCE_DIMENSION_BUFFER;
        probe_desc.Width = 65536;
        probe_desc.Height = 1;
        probe_desc.DepthOrArraySize = 1;
        probe_desc.MipLevels = 1;
        probe_desc.Format = DXGI_FORMAT_UNKNOWN;
        probe_desc.SampleDesc.Count = 1;
        probe_desc.Layout = D3D12_TEXTURE_LAYOUT_ROW_MAJOR;
        ComPtr<ID3D12Resource> probe_buf;
        void* mapped = nullptr;
        D3D12_RANGE none{0, 0};
        const HRESULT probe_hr = device_->CreateCommittedResource(
            &hp, D3D12_HEAP_FLAG_NONE, &probe_desc, D3D12_RESOURCE_STATE_GENERIC_READ, nullptr, IID_PPV_ARGS(&probe_buf));
        if (FAILED(probe_hr) || !probe_buf || FAILED(probe_buf->Map(0, &none, &mapped))) {
            gpu_profile_.prefer_zero_copy_l0_upload = false;
        } else {
            probe_buf->Unmap(0, nullptr);
        }
    }
    device_removed_ = false;
    device_removed_reason_ = S_OK;
    frame_signal_error_ = S_OK;

    D3D12_COMMAND_QUEUE_DESC qdesc{};
    qdesc.Type = D3D12_COMMAND_LIST_TYPE_DIRECT;
    qdesc.Priority = D3D12_COMMAND_QUEUE_PRIORITY_HIGH;
    hr = device_->CreateCommandQueue(&qdesc, IID_PPV_ARGS(&queue_));
    if (FAILED(hr)) {
        qdesc.Priority = D3D12_COMMAND_QUEUE_PRIORITY_NORMAL;
        hr = device_->CreateCommandQueue(&qdesc, IID_PPV_ARGS(&queue_));
        if (FAILED(hr)) {
            out_error = hr_to_string(hr, "CreateCommandQueue");
            return false;
        }
    }

    for (auto& f : frames_) {
        hr = device_->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT, IID_PPV_ARGS(&f.allocator));
        if (FAILED(hr)) {
            out_error = hr_to_string(hr, "CreateCommandAllocator");
            return false;
        }
        f.fence_value = 0;
    }

    hr = device_->CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT, frames_[0].allocator.Get(), nullptr, IID_PPV_ARGS(&cmd_list_));
    if (FAILED(hr)) {
        out_error = hr_to_string(hr, "CreateCommandList");
        return false;
    }
    cmd_list_->Close();

    hr = device_->CreateCommandAllocator(D3D12_COMMAND_LIST_TYPE_DIRECT, IID_PPV_ARGS(&immediate_alloc_));
    if (FAILED(hr)) {
        out_error = hr_to_string(hr, "CreateImmediateAllocator");
        return false;
    }
    hr = device_->CreateCommandList(0, D3D12_COMMAND_LIST_TYPE_DIRECT, immediate_alloc_.Get(), nullptr, IID_PPV_ARGS(&immediate_cmd_));
    if (FAILED(hr)) {
        out_error = hr_to_string(hr, "CreateImmediateCommandList");
        return false;
    }
    immediate_cmd_->Close();

    hr = device_->CreateFence(0, D3D12_FENCE_FLAG_NONE, IID_PPV_ARGS(&fence_));
    if (FAILED(hr)) {
        out_error = hr_to_string(hr, "CreateFence");
        return false;
    }
    if (!rtv_heap_.init(device_.Get(), D3D12_DESCRIPTOR_HEAP_TYPE_RTV, 64, false) ||
        !dsv_heap_.init(device_.Get(), D3D12_DESCRIPTOR_HEAP_TYPE_DSV, 16, false) ||
        !srv_heap_.init(device_.Get(), D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV, 4096, true)) {
        out_error = "DescriptorHeapAllocator initialization failed";
        return false;
    }

    const HANDLE frame_event = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    if (!frame_event) {
        out_error = "CreateEventW for render worker GPU pacing failed";
        return false;
    }
    std::shared_ptr<void> worker_event(frame_event, [](HANDLE handle) { CloseHandle(handle); });
    fence_event_ = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    if (!fence_event_) {
        out_error = "CreateEventW for synchronized GPU work failed";
        return false;
    }
    frame_slot_event_ = std::move(worker_event);

    initialized_ = true;
    return true;
}

void Dx12Device::shutdown() {
    if (!initialized_) return;
    wait_idle();
    immediate_cmd_.Reset();
    immediate_alloc_.Reset();
    cmd_list_.Reset();
    for (auto& f : frames_) f.allocator.Reset();
    fence_.Reset();
    frame_slot_event_.reset();
    CloseHandle(fence_event_);
    fence_event_ = nullptr;
    next_fence_value_ = 1;
    rtv_heap_.shutdown();
    dsv_heap_.shutdown();
    srv_heap_.shutdown();
    queue_.Reset();
    device_.Reset();
    dxr_caps_ = {};
    adapter_.Reset();
    factory_.Reset();
    initialized_ = false;
}

bool Dx12Device::is_device_removed() const {
    if (device_removed_) return true;
    if (!device_) return false;
    return FAILED(device_->GetDeviceRemovedReason());
}

HRESULT Dx12Device::device_removed_reason() const {
    if (device_removed_ && FAILED(device_removed_reason_)) return device_removed_reason_;
    if (device_) {
        const HRESULT reason = device_->GetDeviceRemovedReason();
        if (FAILED(reason)) return reason;
    }
    return device_removed_reason_;
}

void Dx12Device::mark_device_removed(HRESULT hr) {
    device_removed_ = true;
    if (FAILED(hr)) {
        device_removed_reason_ = hr;
    } else if (device_) {
        const HRESULT reason = device_->GetDeviceRemovedReason();
        device_removed_reason_ = FAILED(reason) ? reason : DXGI_ERROR_DEVICE_REMOVED;
    } else {
        device_removed_reason_ = DXGI_ERROR_DEVICE_REMOVED;
    }
}

bool Dx12Device::wait_for_fence_value(uint64_t value, HANDLE event) {
    if (value == 0) return true;
    if (!fence_ || !event) return false;
    using detail::FenceWake;
    using detail::FenceWait;
    const FenceWait result = detail::wait_for_target_fence(value,
        [this] { return fence_->GetCompletedValue(); },
        [this] { return !device_ || SUCCEEDED(device_->GetDeviceRemovedReason()); },
        [this, event](uint64_t target) { return SUCCEEDED(fence_->SetEventOnCompletion(target, event)); },
        [event] {
            const DWORD status = WaitForSingleObject(event, 2000);
            if (status == WAIT_OBJECT_0) return FenceWake::signaled;
            if (status == WAIT_TIMEOUT) return FenceWake::timeout;
            return FenceWake::failed;
        });
    if (result != FenceWait::complete) {
        const HRESULT reason = device_ ? device_->GetDeviceRemovedReason() : DXGI_ERROR_DEVICE_REMOVED;
        if (FAILED(reason) || result == FenceWait::device_removed) mark_device_removed(reason);
    }
    return result == FenceWait::complete;
}

void Dx12Device::wait_idle() {
    if (!queue_ || !fence_ || !fence_event_ || is_device_removed()) return;
    const uint64_t val = next_fence_value_++;
    const HRESULT hr = queue_->Signal(fence_.Get(), val);
    if (FAILED(hr)) {
        if (hr == DXGI_ERROR_DEVICE_REMOVED || hr == DXGI_ERROR_DEVICE_RESET) {
            mark_device_removed(hr);
        }
        return;
    }
    wait_for_fence_value(val, fence_event_);
}

bool Dx12Device::wait_for_frame(uint32_t frame_index) {
    if (!fence_ || !fence_event_ || is_device_removed()) return false;
    return wait_for_fence_value(frames_[frame_index % kFrameCount].fence_value, fence_event_);
}

std::optional<FrameSlotWaitTicket> Dx12Device::borrow_frame_slot(uint32_t index) const {
    if (!initialized_ || !device_ || !fence_ || !frame_slot_event_ || device_removed_ ||
        FAILED(frame_signal_error_) || index >= kFrameCount) {
        return std::nullopt;
    }
    return FrameSlotWaitTicket{frame_slot_event_, device_, fence_, frames_[index].fence_value, index};
}

FrameSlotWaitResult Dx12Device::await_frame_slot(const FrameSlotWaitTicket& ticket,
                                               const std::atomic<bool>& stop_requested) {
    using detail::FenceWake;
    using detail::FenceWait;
    HRESULT device_error = S_OK;
    const auto state = detail::wait_for_target_fence(ticket.value,
        [&ticket] { return ticket.fence->GetCompletedValue(); },
        [&ticket, &device_error] {
            device_error = ticket.device->GetDeviceRemovedReason();
            return SUCCEEDED(device_error);
        },
        [&ticket](uint64_t target) {
            return SUCCEEDED(ticket.fence->SetEventOnCompletion(target, ticket.event.get()));
        },
        [&ticket] {
            const DWORD status = WaitForSingleObject(ticket.event.get(), 50);
            if (status == WAIT_OBJECT_0) return FenceWake::signaled;
            if (status == WAIT_TIMEOUT) return FenceWake::timeout;
            return FenceWake::failed;
        },
        [&stop_requested] { return !stop_requested.load(std::memory_order_acquire); });
    if (state == FenceWait::complete) return {true, S_OK};
    if (state == FenceWait::cancelled) return {};
    if (SUCCEEDED(device_error)) device_error = ticket.device->GetDeviceRemovedReason();
    if (state == FenceWait::device_removed && SUCCEEDED(device_error)) device_error = DXGI_ERROR_DEVICE_REMOVED;
    return {false, device_error};
}

bool Dx12Device::accept_frame_slot(const FrameSlotWaitTicket& ticket, FrameSlotWaitResult result, uint32_t index) {
    if (index >= kFrameCount || !initialized_ || device_removed_ || FAILED(frame_signal_error_) ||
        !detail::same_frame_fence(
            {fence_.Get(), device_.Get(), frame_slot_event_.get(), frames_[index].fence_value, index},
            {ticket.fence.Get(), ticket.device.Get(), ticket.event.get(), ticket.value, ticket.index})) {
        return false;
    }
    if (FAILED(result.device_error)) {
        mark_device_removed(result.device_error);
        return false;
    }
    return result.complete;
}

bool Dx12Device::frame_complete(uint32_t frame_index) const {
    if (!fence_) return false;
    const auto value = frames_[frame_index % kFrameCount].fence_value;
    const auto completed = fence_->GetCompletedValue();
    return value != 0 && completed != UINT64_MAX && completed >= value;
}

uint64_t Dx12Device::signal_frame(uint32_t frame_index) {
    if (FAILED(frame_signal_error_)) return 0;
    if (!queue_ || !fence_) {
        frame_signal_error_ = E_UNEXPECTED;
        return 0;
    }
    if (is_device_removed()) {
        frame_signal_error_ = device_removed_reason();
        return 0;
    }
    const uint64_t val = next_fence_value_++;
    const HRESULT hr = queue_->Signal(fence_.Get(), val);
    if (FAILED(hr)) {
        frame_signal_error_ = hr;
        const HRESULT reason = device_->GetDeviceRemovedReason();
        if (FAILED(reason)) {
            mark_device_removed(reason);
        } else if (hr == DXGI_ERROR_DEVICE_REMOVED || hr == DXGI_ERROR_DEVICE_RESET) {
            mark_device_removed(hr);
        }
        return 0;
    }
    frames_[frame_index % kFrameCount].fence_value = val;
    return val;
}

bool Dx12Device::execute_immediate(const std::function<void(ID3D12GraphicsCommandList*)>& record) {
    if (!initialized_) return false;
    if (FAILED(immediate_alloc_->Reset())) return false;
    if (FAILED(immediate_cmd_->Reset(immediate_alloc_.Get(), nullptr))) return false;
    record(immediate_cmd_.Get());
    if (FAILED(immediate_cmd_->Close())) return false;
    ID3D12CommandList* lists[] = {immediate_cmd_.Get()};
    queue_->ExecuteCommandLists(1, lists);
    wait_idle();
    return true;
}

HdrDisplayCapabilities Dx12Device::query_hdr_display(HWND hwnd) const {
    HdrDisplayCapabilities info;
    if (!factory_) return info;
    const HMONITOR mon = hwnd ? MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
                              : MonitorFromPoint(POINT{0, 0}, MONITOR_DEFAULTTOPRIMARY);
    for (UINT a = 0;; ++a) {
        ComPtr<IDXGIAdapter1> ad;
        if (factory_->EnumAdapters1(a, &ad) == DXGI_ERROR_NOT_FOUND) break;
        for (UINT o = 0;; ++o) {
            ComPtr<IDXGIOutput> out;
            if (ad->EnumOutputs(o, &out) == DXGI_ERROR_NOT_FOUND) break;
            DXGI_OUTPUT_DESC desc{};
            if (FAILED(out->GetDesc(&desc)) || !desc.AttachedToDesktop || desc.Monitor != mon) continue;
            info.display_name = wide_to_utf8(desc.DeviceName);
            ComPtr<IDXGIOutput6> out6;
            if (SUCCEEDED(out.As(&out6))) {
                DXGI_OUTPUT_DESC1 d1{};
                if (SUCCEEDED(out6->GetDesc1(&d1))) {
                    info.bits_per_channel = d1.BitsPerColor;
                    info.color_space = static_cast<uint32_t>(d1.ColorSpace);
                    info.enabled = (d1.ColorSpace == DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020);
                    info.supported = info.enabled || (d1.BitsPerColor >= 10);
                    info.min_nits = d1.MinLuminance;
                    info.max_nits = d1.MaxLuminance > 0.0f ? d1.MaxLuminance : 80.0f;
                    info.max_full_frame_nits = d1.MaxFullFrameLuminance > 0.0f ? d1.MaxFullFrameLuminance : info.max_nits;
                }
            }
            query_advanced_color_for_device(desc.DeviceName, info);
            if (info.os_sdr_white_nits > 1.0f && info.max_nits > info.os_sdr_white_nits) {
                info.headroom = info.max_nits / info.os_sdr_white_nits;
            }
            return info;
        }
    }
    return info;
}

} // namespace e3d::dx12
