#pragma once

#include <d3d12.h>
#include <d3d11_4.h>
#include <mfidl.h>
#include <mfreadwrite.h>
#include <wrl/client.h>

#include <cstdint>
#include <memory>
#include <optional>

namespace e3d::dx12 {

// Exact source-reader time in signed 100 ns units, after the caller's chosen
// origin normalization. Intervals are half-open. A seek always uses a new epoch.
struct VideoSampleInterval {
    uint64_t epoch;
    int64_t begin;
    int64_t end;
};

struct VideoSourceGeometry {
    UINT coded_width = 0;
    UINT coded_height = 0;
    RECT aperture{};
};

struct VideoTransferState;

// A lease pins a slot during CPU command recording. Return the real successfully
// submitted rendering-fence value after Execute/Signal. If no work was submitted,
// discard explicitly; destruction without either proof quarantines the slot.
class VideoGpuReadLease {
public:
    VideoGpuReadLease(VideoGpuReadLease&& other) noexcept;
    VideoGpuReadLease& operator=(VideoGpuReadLease&&) = delete;
    VideoGpuReadLease(const VideoGpuReadLease&) = delete;
    ~VideoGpuReadLease();

    ID3D12Resource* texture() const noexcept;
    VideoSampleInterval interval() const noexcept { return interval_; }
    void submitted(uint64_t renderer_fence_value) noexcept;
    void discard_unsubmitted() noexcept;

private:
    friend class VideoGpuTransfer;
    VideoGpuReadLease(std::shared_ptr<VideoTransferState> owner, unsigned slot,
                      VideoSampleInterval interval) noexcept;
    void release(uint64_t fence, bool safe) noexcept;
    std::shared_ptr<VideoTransferState> owner_;
    unsigned slot_;
    VideoSampleInterval interval_;
};

// This object binds one DX12 device generation and the one direct queue fence
// used by the consuming renderer. One media worker writes; one renderer reads.
// Create, decoder operations and retirement belong off the render thread. Hold
// the pool in the device owner's retire list until can_release() is true, or
// until the entire associated device generation is torn down.
class VideoGpuTransfer {
public:
    static HRESULT create(ID3D12Device& renderer, ID3D12Fence& render_fence, UINT width, UINT height,
                          DXGI_COLOR_SPACE_TYPE input, std::unique_ptr<VideoGpuTransfer>& out);
    ~VideoGpuTransfer();

    // Reads MF_MT_FRAME_SIZE and MF_MT_MINIMUM_DISPLAY_APERTURE (falling back to full coded
    // rectangle only when MF_E_ATTRIBUTENOTFOUND is returned).
    static HRESULT read_media_geometry(IMFMediaType& media, VideoSourceGeometry& out);

    // Updates coded input dimensions and VideoProcessor source aperture rectangle.
    HRESULT configure_input(UINT coded_width, UINT coded_height, RECT source_aperture);

    // Caller owns MTA and MFStartup/MFShutdown. The decoder and returned samples
    // must be released before shutting down that apartment.
    HRESULT open_nv12(IMFByteStream& local_file_stream, IMFSourceReader** out,
                      const char** failed_step = nullptr);

    // Ready contains only GPU submissions with a successful writer fence. S_FALSE
    // means no reusable slot (or duplicate frame); no thread will wait for one.
    // The sample's actual Media Foundation time must equal origin + interval.begin.
    HRESULT push(IMFSample& sample, int64_t origin, VideoSampleInterval interval);
    std::optional<VideoGpuReadLease> try_acquire(uint64_t epoch, int64_t time) const noexcept;

    // Media worker only. Release decoded surfaces after GPU conversion, including
    // when the pool stays idle awaiting the next source-reader sample.
    void collect_completed_inputs() noexcept;

    // Call after closing decoder ingress. No new reads or writes may be started.
    bool can_release() const noexcept;

private:
    explicit VideoGpuTransfer(std::shared_ptr<VideoTransferState> state) noexcept;
    std::shared_ptr<VideoTransferState> state_;
};

} // namespace e3d::dx12
