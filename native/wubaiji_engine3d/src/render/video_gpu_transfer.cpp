// Shared BGRA texture/device setup adapted from Microsoft VideoTexturePC12
// (Copyright (c) Microsoft Corporation, MIT; commit 4024860de9600d0d).
#include "render/video_gpu_transfer.hpp"

#include <dxgi1_4.h>
#include <mfapi.h>
#include <mferror.h>

#include <array>
#include <atomic>
#include <chrono>
#include <limits>
#include <thread>
#include <utility>

namespace e3d::dx12 {
namespace {

using Microsoft::WRL::ComPtr;
constexpr unsigned kSlots = 4;
constexpr uint64_t kRemoved = (std::numeric_limits<uint64_t>::max)();
constexpr auto kOutputFormat = DXGI_FORMAT_B8G8R8A8_UNORM;
constexpr auto kOutputSpace = DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709;
constexpr auto kAllStreams = static_cast<DWORD>(MF_SOURCE_READER_ALL_STREAMS);
constexpr auto kFirstVideo = static_cast<DWORD>(MF_SOURCE_READER_FIRST_VIDEO_STREAM);
enum class SlotPhase { empty, writing, ready, leased, quarantined };

struct NtHandle {
    ~NtHandle() { if (handle) CloseHandle(handle); }
    HANDLE handle = nullptr;
};

struct VideoSlot {
    std::atomic<SlotPhase> phase{SlotPhase::empty};
    ComPtr<ID3D12Resource> tex12;
    ComPtr<ID3D11Texture2D> tex11;
    ComPtr<ID3D11VideoProcessorOutputView> output;
    ComPtr<IMFSample> input_sample;
    ComPtr<ID3D11VideoProcessorInputView> input_view;
    VideoSampleInterval interval{};
    uint64_t writer_value = 0;
    uint64_t reader_value = 0;
};

bool complete(ID3D12Fence& fence, uint64_t value) noexcept {
    if (value == 0) return true;
    const auto reached = fence.GetCompletedValue();
    return reached != kRemoved && reached >= value;
}

bool admitted_color(DXGI_COLOR_SPACE_TYPE input) {
    return input == DXGI_COLOR_SPACE_YCBCR_STUDIO_G22_LEFT_P709 ||
           input == DXGI_COLOR_SPACE_YCBCR_FULL_G22_LEFT_P709 ||
           input == DXGI_COLOR_SPACE_YCBCR_STUDIO_G22_LEFT_P601;
}

constexpr bool time_matches(int64_t pts, int64_t origin, int64_t begin) noexcept {
    return pts >= origin && begin >= 0 &&
           static_cast<uint64_t>(pts) - static_cast<uint64_t>(origin) == static_cast<uint64_t>(begin);
}

bool same_rect(const RECT& a, const RECT& b) noexcept {
    return a.left == b.left && a.top == b.top && a.right == b.right && a.bottom == b.bottom;
}

bool valid_aperture(UINT coded_w, UINT coded_h, const RECT& r) noexcept {
    return r.left >= 0 && r.top >= 0 && r.right > r.left && r.bottom > r.top &&
           r.right <= static_cast<LONG>(coded_w) && r.bottom <= static_cast<LONG>(coded_h);
}

} // namespace

struct VideoTransferState {
    ComPtr<ID3D12Device> render_device;
    ComPtr<ID3D12Fence> render_fence;
    ComPtr<ID3D12Fence> ready12;
    ComPtr<ID3D11Fence> ready11;
    ComPtr<ID3D11Device1> device11;
    ComPtr<ID3D11DeviceContext4> context11;
    ComPtr<IMFDXGIDeviceManager> dxgi_manager;
    ComPtr<ID3D11VideoDevice> video_device;
    ComPtr<ID3D11VideoContext1> video_context;
    ComPtr<ID3D11VideoProcessorEnumerator> enumerator;
    ComPtr<ID3D11VideoProcessor> processor;
    std::array<VideoSlot, kSlots> slots;
    VideoSampleInterval last_interval{};
    uint64_t last_writer = 0;
    unsigned next_slot = 0;
    UINT width = 0;
    UINT height = 0;
    UINT coded_width = 0;
    UINT coded_height = 0;
    RECT source_aperture{};
    DXGI_COLOR_SPACE_TYPE input_space = DXGI_COLOR_SPACE_YCBCR_STUDIO_G22_LEFT_P709;

    HRESULT initialize(DXGI_COLOR_SPACE_TYPE input);
    HRESULT make_devices();
    HRESULT make_processor(DXGI_COLOR_SPACE_TYPE input);
    HRESULT make_texture(VideoSlot& slot);
    HRESULT bind_output_views();
    HRESULT drain_writers() noexcept;
    std::optional<unsigned> reserve();
    HRESULT make_input_view(IMFSample& sample, ID3D11VideoProcessorInputView** out);
};

HRESULT VideoTransferState::make_devices() {
    ComPtr<IDXGIFactory4> factory;
    HRESULT hr = CreateDXGIFactory1(IID_PPV_ARGS(factory.GetAddressOf()));
    if (FAILED(hr)) return hr;
    ComPtr<IDXGIAdapter1> adapter;
    hr = factory->EnumAdapterByLuid(render_device->GetAdapterLuid(), IID_PPV_ARGS(adapter.GetAddressOf()));
    if (FAILED(hr)) return hr;
    ComPtr<ID3D11Device> base;
    ComPtr<ID3D11DeviceContext> immediate;
    hr = D3D11CreateDevice(adapter.Get(), D3D_DRIVER_TYPE_UNKNOWN, nullptr,
        D3D11_CREATE_DEVICE_BGRA_SUPPORT | D3D11_CREATE_DEVICE_VIDEO_SUPPORT, nullptr, 0,
        D3D11_SDK_VERSION, base.GetAddressOf(), nullptr, immediate.GetAddressOf());
    if (FAILED(hr)) return hr;
    ComPtr<ID3D11Multithread> multithread;
    ComPtr<ID3D11Device5> fence_device;
    if (FAILED(hr = base.As(&device11)) || FAILED(hr = base.As(&fence_device)) ||
        FAILED(hr = immediate.As(&context11)) || FAILED(hr = immediate.As(&multithread)) ||
        FAILED(hr = base.As(&video_device)) || FAILED(hr = immediate.As(&video_context))) return hr;
    multithread->SetMultithreadProtected(TRUE);
    hr = render_device->CreateFence(0, D3D12_FENCE_FLAG_SHARED, IID_PPV_ARGS(ready12.GetAddressOf()));
    if (FAILED(hr)) return hr;
    NtHandle handle;
    hr = render_device->CreateSharedHandle(ready12.Get(), nullptr, GENERIC_ALL, nullptr, &handle.handle);
    if (FAILED(hr)) return hr;
    hr = fence_device->OpenSharedFence(handle.handle, IID_PPV_ARGS(ready11.GetAddressOf()));
    if (FAILED(hr)) return hr;
    UINT reset_token = 0;
    hr = MFCreateDXGIDeviceManager(&reset_token, dxgi_manager.GetAddressOf());
    return FAILED(hr) ? hr : dxgi_manager->ResetDevice(device11.Get(), reset_token);
}

HRESULT VideoTransferState::make_processor(DXGI_COLOR_SPACE_TYPE input) {
    D3D11_VIDEO_PROCESSOR_CONTENT_DESC desc{};
    desc.InputFrameFormat = D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE;
    desc.InputFrameRate = desc.OutputFrameRate = {60, 1};
    desc.InputWidth = coded_width;
    desc.InputHeight = coded_height;
    desc.OutputWidth = width;
    desc.OutputHeight = height;
    desc.Usage = D3D11_VIDEO_USAGE_PLAYBACK_NORMAL;
    HRESULT hr = video_device->CreateVideoProcessorEnumerator(&desc, enumerator.GetAddressOf());
    if (FAILED(hr)) return hr;
    ComPtr<ID3D11VideoProcessorEnumerator1> format_query;
    if (FAILED(hr = enumerator.As(&format_query))) return hr;
    BOOL supported = FALSE;
    hr = format_query->CheckVideoProcessorFormatConversion(DXGI_FORMAT_NV12, input, kOutputFormat, kOutputSpace, &supported);
    if (FAILED(hr) || !supported) return FAILED(hr) ? hr : DXGI_ERROR_UNSUPPORTED;
    hr = video_device->CreateVideoProcessor(enumerator.Get(), 0, processor.GetAddressOf());
    if (FAILED(hr)) return hr;
    video_context->VideoProcessorSetStreamFrameFormat(processor.Get(), 0, D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE);
    video_context->VideoProcessorSetStreamAutoProcessingMode(processor.Get(), 0, FALSE);
    video_context->VideoProcessorSetStreamColorSpace1(processor.Get(), 0, input);
    video_context->VideoProcessorSetOutputColorSpace1(processor.Get(), kOutputSpace);
    video_context->VideoProcessorSetOutputAlphaFillMode(processor.Get(), D3D11_VIDEO_PROCESSOR_ALPHA_FILL_MODE_OPAQUE, 0);
    const RECT dest{0, 0, static_cast<LONG>(width), static_cast<LONG>(height)};
    video_context->VideoProcessorSetStreamSourceRect(processor.Get(), 0, TRUE, &source_aperture);
    video_context->VideoProcessorSetStreamDestRect(processor.Get(), 0, TRUE, &dest);
    video_context->VideoProcessorSetOutputTargetRect(processor.Get(), TRUE, &dest);
    return S_OK;
}

HRESULT VideoTransferState::make_texture(VideoSlot& slot) {
    D3D12_HEAP_PROPERTIES heap{};
    heap.Type = D3D12_HEAP_TYPE_DEFAULT;
    heap.CreationNodeMask = heap.VisibleNodeMask = 1;
    D3D12_RESOURCE_DESC desc{};
    desc.Dimension = D3D12_RESOURCE_DIMENSION_TEXTURE2D;
    desc.Width = width;
    desc.Height = height;
    desc.DepthOrArraySize = desc.MipLevels = 1;
    desc.Format = kOutputFormat;
    desc.SampleDesc.Count = 1;
    desc.Layout = D3D12_TEXTURE_LAYOUT_UNKNOWN;
    desc.Flags = D3D12_RESOURCE_FLAG_ALLOW_RENDER_TARGET | D3D12_RESOURCE_FLAG_ALLOW_SIMULTANEOUS_ACCESS;
    HRESULT hr = render_device->CreateCommittedResource(&heap, D3D12_HEAP_FLAG_SHARED, &desc,
        D3D12_RESOURCE_STATE_COMMON, nullptr, IID_PPV_ARGS(slot.tex12.GetAddressOf()));
    if (FAILED(hr)) return hr;
    NtHandle handle;
    hr = render_device->CreateSharedHandle(slot.tex12.Get(), nullptr, GENERIC_ALL, nullptr, &handle.handle);
    if (FAILED(hr)) return hr;
    hr = device11->OpenSharedResource1(handle.handle, IID_PPV_ARGS(slot.tex11.GetAddressOf()));
    return hr;
}

HRESULT VideoTransferState::bind_output_views() {
    D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC view{};
    view.ViewDimension = D3D11_VPOV_DIMENSION_TEXTURE2D;
    for (auto& slot : slots) {
        slot.output.Reset();
        const HRESULT hr = video_device->CreateVideoProcessorOutputView(
            slot.tex11.Get(), enumerator.Get(), &view, slot.output.GetAddressOf());
        if (FAILED(hr)) return hr;
    }
    return S_OK;
}

HRESULT VideoTransferState::drain_writers() noexcept {
    if (last_writer == 0) return S_OK;
    const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(3);
    while (std::chrono::steady_clock::now() < deadline) {
        const auto reached = ready12->GetCompletedValue();
        if (reached == kRemoved) return DXGI_ERROR_DEVICE_REMOVED;
        if (reached >= last_writer) return S_OK;
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    return HRESULT_FROM_WIN32(ERROR_TIMEOUT);
}

HRESULT VideoTransferState::initialize(DXGI_COLOR_SPACE_TYPE input) {
    input_space = input;
    coded_width = width;
    coded_height = height;
    source_aperture = {0, 0, static_cast<LONG>(width), static_cast<LONG>(height)};
    HRESULT hr = make_devices();
    if (FAILED(hr)) return hr;
    hr = make_processor(input);
    if (FAILED(hr)) return hr;
    for (auto& slot : slots) {
        if (FAILED(hr = make_texture(slot))) return hr;
    }
    return bind_output_views();
}

std::optional<unsigned> VideoTransferState::reserve() {
    for (unsigned n = 0; n < kSlots; ++n) {
        const unsigned index = (next_slot + n) % kSlots;
        auto& slot = slots[index];
        auto prior = slot.phase.load(std::memory_order_acquire);
        if (prior != SlotPhase::empty && prior != SlotPhase::ready) continue;
        if (!slot.phase.compare_exchange_strong(prior, SlotPhase::writing)) continue;
        if (complete(*ready12.Get(), slot.writer_value) && complete(*render_fence.Get(), slot.reader_value)) {
            next_slot = (index + 1) % kSlots;
            return index;
        }
        slot.phase.store(prior, std::memory_order_release);
    }
    return {};
}

HRESULT VideoTransferState::make_input_view(IMFSample& sample, ID3D11VideoProcessorInputView** out) {
    DWORD count = 0;
    HRESULT hr = sample.GetBufferCount(&count);
    if (FAILED(hr) || count != 1) return FAILED(hr) ? hr : MF_E_INVALIDMEDIATYPE;
    ComPtr<IMFMediaBuffer> buffer;
    ComPtr<IMFDXGIBuffer> gpu_buffer;
    hr = sample.GetBufferByIndex(0, buffer.GetAddressOf());
    if (FAILED(hr) || FAILED(hr = buffer.As(&gpu_buffer))) return hr;
    ComPtr<ID3D11Texture2D> texture;
    UINT subresource = 0;
    hr = gpu_buffer->GetResource(IID_PPV_ARGS(texture.GetAddressOf()));
    if (FAILED(hr) || FAILED(hr = gpu_buffer->GetSubresourceIndex(&subresource))) return hr;
    ComPtr<ID3D11Device> sample_device;
    texture->GetDevice(sample_device.GetAddressOf());
    ComPtr<ID3D11Device> our_device;
    hr = device11.As(&our_device);
    if (FAILED(hr) || sample_device.Get() != our_device.Get()) return FAILED(hr) ? hr : MF_E_INVALIDMEDIATYPE;
    D3D11_TEXTURE2D_DESC desc{};
    texture->GetDesc(&desc);
    if (desc.Format != DXGI_FORMAT_NV12 || desc.Width < coded_width || desc.Height < coded_height ||
        desc.MipLevels != 1 || subresource >= desc.ArraySize) return MF_E_INVALIDMEDIATYPE;
    D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC view{};
    view.ViewDimension = D3D11_VPIV_DIMENSION_TEXTURE2D;
    view.Texture2D.ArraySlice = subresource;
    return video_device->CreateVideoProcessorInputView(texture.Get(), enumerator.Get(), &view, out);
}

VideoGpuReadLease::VideoGpuReadLease(std::shared_ptr<VideoTransferState> owner, unsigned slot,
    VideoSampleInterval interval) noexcept : owner_(std::move(owner)), slot_(slot), interval_(interval) {}

VideoGpuReadLease::VideoGpuReadLease(VideoGpuReadLease&& other) noexcept
    : owner_(std::move(other.owner_)), slot_(other.slot_), interval_(other.interval_) {}

VideoGpuReadLease::~VideoGpuReadLease() {
    release(0, false);
}

ID3D12Resource* VideoGpuReadLease::texture() const noexcept {
    return owner_ ? owner_->slots[slot_].tex12.Get() : nullptr;
}

void VideoGpuReadLease::submitted(uint64_t renderer_fence_value) noexcept {
    release(renderer_fence_value, renderer_fence_value != 0 && renderer_fence_value != kRemoved);
}

void VideoGpuReadLease::discard_unsubmitted() noexcept {
    release(0, true);
}

void VideoGpuReadLease::release(uint64_t fence, bool safe) noexcept {
    if (!owner_) return;
    auto& slot = owner_->slots[slot_];
    if (safe && fence > slot.reader_value) slot.reader_value = fence;
    slot.phase.store(safe ? SlotPhase::ready : SlotPhase::quarantined, std::memory_order_release);
    owner_.reset();
}

VideoGpuTransfer::VideoGpuTransfer(std::shared_ptr<VideoTransferState> state) noexcept : state_(std::move(state)) {}
VideoGpuTransfer::~VideoGpuTransfer() = default;

HRESULT VideoGpuTransfer::create(ID3D12Device& renderer, ID3D12Fence& render_fence, UINT width, UINT height,
    DXGI_COLOR_SPACE_TYPE input, std::unique_ptr<VideoGpuTransfer>& out) {
    if (out || width == 0 || height == 0 || width > 4096 || height > 2160 ||
        ((width | height) & 1) || !admitted_color(input)) return E_INVALIDARG;
    ComPtr<ID3D12Device> fence_owner;
    HRESULT hr = render_fence.GetDevice(IID_PPV_ARGS(fence_owner.GetAddressOf()));
    if (FAILED(hr) || fence_owner.Get() != &renderer) return FAILED(hr) ? hr : E_INVALIDARG;
    auto state = std::make_shared<VideoTransferState>();
    state->render_device = &renderer;
    state->render_fence = &render_fence;
    state->width = width;
    state->height = height;
    hr = state->initialize(input);
    if (FAILED(hr)) return hr;
    out.reset(new VideoGpuTransfer(std::move(state)));
    return S_OK;
}

HRESULT VideoGpuTransfer::read_media_geometry(IMFMediaType& media, VideoSourceGeometry& out) {
    out = {};
    HRESULT hr = MFGetAttributeSize(&media, MF_MT_FRAME_SIZE, &out.coded_width, &out.coded_height);
    if (FAILED(hr)) return hr;
    if (out.coded_width == 0 || out.coded_height == 0) return MF_E_INVALIDMEDIATYPE;
    MFVideoArea area{};
    UINT32 bytes = 0;
    hr = media.GetBlob(MF_MT_MINIMUM_DISPLAY_APERTURE, reinterpret_cast<UINT8*>(&area), sizeof(area), &bytes);
    if (hr == MF_E_ATTRIBUTENOTFOUND) {
        out.aperture = {0, 0, static_cast<LONG>(out.coded_width), static_cast<LONG>(out.coded_height)};
        return S_OK;
    }
    if (FAILED(hr)) return hr;
    if (bytes < sizeof(MFVideoArea) || area.OffsetX.fract != 0 || area.OffsetY.fract != 0 ||
        area.Area.cx <= 0 || area.Area.cy <= 0) return MF_E_INVALIDMEDIATYPE;
    out.aperture = {
        area.OffsetX.value,
        area.OffsetY.value,
        area.OffsetX.value + area.Area.cx,
        area.OffsetY.value + area.Area.cy,
    };
    return valid_aperture(out.coded_width, out.coded_height, out.aperture) ? S_OK : MF_E_INVALIDMEDIATYPE;
}

HRESULT VideoGpuTransfer::configure_input(UINT coded_width, UINT coded_height, RECT source_aperture) {
    auto& state = *state_;
    if (coded_width < state.width || coded_height < state.height ||
        !valid_aperture(coded_width, coded_height, source_aperture)) {
        return E_INVALIDARG;
    }
    if (coded_width == state.coded_width && coded_height == state.coded_height &&
        same_rect(source_aperture, state.source_aperture)) {
        return S_OK;
    }
    HRESULT hr = state.drain_writers();
    if (FAILED(hr)) return hr;
    collect_completed_inputs();
    for (auto& slot : state.slots) {
        slot.output.Reset();
        slot.input_view.Reset();
        slot.input_sample.Reset();
    }
    state.processor.Reset();
    state.enumerator.Reset();
    state.coded_width = coded_width;
    state.coded_height = coded_height;
    state.source_aperture = source_aperture;
    hr = state.make_processor(state.input_space);
    if (FAILED(hr)) return hr;
    return state.bind_output_views();
}

HRESULT VideoGpuTransfer::open_nv12(IMFByteStream& local_file_stream, IMFSourceReader** out,
                                    const char** failed_step) {
    if (failed_step) *failed_step = nullptr;
    const auto check = [failed_step](HRESULT result, const char* operation) {
        if (FAILED(result) && failed_step) *failed_step = operation;
        return result;
    };
    if (!out || *out) return check(E_INVALIDARG, "validate reader output pointer");
    ComPtr<IMFAttributes> attrs;
    HRESULT hr = check(MFCreateAttributes(attrs.GetAddressOf(), 3), "MFCreateAttributes");
    if (FAILED(hr) || FAILED(hr = check(attrs->SetUnknown(MF_SOURCE_READER_D3D_MANAGER, state_->dxgi_manager.Get()),
                                        "set MF_SOURCE_READER_D3D_MANAGER")) ||
        FAILED(hr = check(attrs->SetUINT32(MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS, TRUE),
                          "set MF_READWRITE_ENABLE_HARDWARE_TRANSFORMS")) ||
        FAILED(hr = check(attrs->SetUINT32(MF_SOURCE_READER_DISABLE_DXVA, FALSE),
                          "set MF_SOURCE_READER_DISABLE_DXVA"))) return hr;
    ComPtr<IMFSourceReader> reader;
    hr = check(MFCreateSourceReaderFromByteStream(&local_file_stream, attrs.Get(), reader.GetAddressOf()),
               "MFCreateSourceReaderFromByteStream");
    if (FAILED(hr) || FAILED(hr = check(reader->SetStreamSelection(kAllStreams, FALSE), "deselect source streams")) ||
        FAILED(hr = check(reader->SetStreamSelection(kFirstVideo, TRUE), "select first video stream"))) return hr;
    ComPtr<IMFMediaType> format;
    hr = check(MFCreateMediaType(format.GetAddressOf()), "MFCreateMediaType");
    if (FAILED(hr) || FAILED(hr = check(format->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video), "set media kind")) ||
        FAILED(hr = check(format->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_NV12), "set NV12 subtype"))) return hr;
    hr = check(reader->SetCurrentMediaType(kFirstVideo, nullptr, format.Get()), "negotiate NV12 media type");
    if (FAILED(hr)) return hr;
    ComPtr<IMFMediaType> actual;
    hr = check(reader->GetCurrentMediaType(kFirstVideo, actual.GetAddressOf()), "read negotiated media type");
    if (FAILED(hr)) return hr;
    VideoSourceGeometry geom{};
    hr = check(read_media_geometry(*actual.Get(), geom), "read negotiated media geometry");
    if (FAILED(hr)) return hr;
    hr = check(configure_input(geom.coded_width, geom.coded_height, geom.aperture), "configure video processor input");
    if (FAILED(hr)) return hr;
    *out = reader.Detach();
    return S_OK;
}

HRESULT VideoGpuTransfer::push(IMFSample& sample, int64_t origin, VideoSampleInterval interval) {
    auto& state = *state_;
    if (interval.epoch == 0 || interval.end <= interval.begin) return E_INVALIDARG;
    LONGLONG pts = 0;
    HRESULT hr = sample.GetSampleTime(&pts);
    if (FAILED(hr) || !time_matches(pts, origin, interval.begin)) return FAILED(hr) ? hr : E_INVALIDARG;
    if (interval.epoch < state.last_interval.epoch ||
        (interval.epoch == state.last_interval.epoch && interval.begin < state.last_interval.end)) return S_FALSE;
    if (state.last_writer >= kRemoved - 1 || state.ready12->GetCompletedValue() == kRemoved ||
        state.render_fence->GetCompletedValue() == kRemoved) return DXGI_ERROR_DEVICE_REMOVED;
    collect_completed_inputs();
    const auto selected = state.reserve();
    if (!selected) return S_FALSE;
    auto& slot = state.slots[*selected];
    ComPtr<ID3D11VideoProcessorInputView> input;
    hr = state.make_input_view(sample, input.GetAddressOf());
    if (FAILED(hr)) {
        slot.phase.store(slot.writer_value ? SlotPhase::ready : SlotPhase::empty, std::memory_order_release);
        return hr;
    }
    slot.input_sample = &sample;
    slot.input_view = std::move(input);
    D3D11_VIDEO_PROCESSOR_STREAM stream{};
    stream.Enable = TRUE;
    stream.pInputSurface = slot.input_view.Get();
    hr = state.video_context->VideoProcessorBlt(state.processor.Get(), slot.output.Get(), 0, 1, &stream);
    const auto value = state.last_writer + 1;
    if (SUCCEEDED(hr)) hr = state.context11->Signal(state.ready11.Get(), value);
    if (FAILED(hr)) {
        slot.phase.store(SlotPhase::quarantined, std::memory_order_release);
        return hr;
    }
    state.context11->Flush();
    state.last_writer = slot.writer_value = value;
    state.last_interval = slot.interval = interval;
    slot.phase.store(SlotPhase::ready, std::memory_order_release);
    return S_OK;
}

std::optional<VideoGpuReadLease> VideoGpuTransfer::try_acquire(uint64_t epoch, int64_t time) const noexcept {
    for (unsigned index = 0; index < kSlots; ++index) {
        auto& slot = state_->slots[index];
        auto expected = SlotPhase::ready;
        if (!slot.phase.compare_exchange_strong(expected, SlotPhase::leased)) continue;
        const auto interval = slot.interval;
        if (interval.epoch == epoch && interval.begin <= time && time < interval.end &&
            complete(*state_->ready12.Get(), slot.writer_value)) return VideoGpuReadLease(state_, index, interval);
        slot.phase.store(SlotPhase::ready, std::memory_order_release);
    }
    return {};
}

void VideoGpuTransfer::collect_completed_inputs() noexcept {
    const auto reached = state_->ready12->GetCompletedValue();
    if (reached == kRemoved) return;
    for (auto& slot : state_->slots) {
        if (slot.phase.load(std::memory_order_acquire) == SlotPhase::quarantined ||
            slot.writer_value == 0 || slot.writer_value > reached) continue;
        slot.input_view.Reset();
        slot.input_sample.Reset();
    }
}

bool VideoGpuTransfer::can_release() const noexcept {
    for (const auto& slot : state_->slots) {
        const auto phase = slot.phase.load(std::memory_order_acquire);
        if ((phase != SlotPhase::empty && phase != SlotPhase::ready) ||
            !complete(*state_->ready12.Get(), slot.writer_value) ||
            !complete(*state_->render_fence.Get(), slot.reader_value)) return false;
    }
    return true;
}

} // namespace e3d::dx12
