#pragma once

#include "render/video_gpu_transfer.hpp"
#include "rhi/dx12_device.hpp"

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <memory>
#include <mutex>
#include <optional>
#include <stop_token>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

namespace e3d::dx12 {

struct VideoFrameLease {
    std::unique_ptr<VideoGpuReadLease> gpu_lease;
    ID3D12Resource* resource = nullptr;
    D3D12_GPU_DESCRIPTOR_HANDLE srv{};
    D3D12_RESOURCE_STATES state = D3D12_RESOURCE_STATE_COMMON;
};

class VideoStreamPlayer {
public:
    VideoStreamPlayer(Dx12Device& dev, std::string file_path, bool loop, double playback_rate);
    ~VideoStreamPlayer();

    VideoStreamPlayer(const VideoStreamPlayer&) = delete;
    VideoStreamPlayer& operator=(const VideoStreamPlayer&) = delete;

    void start();
    void request_stop();
    bool can_release() const noexcept;
    void set_playback(bool loop, double playback_rate);
    const std::string& file_path() const noexcept { return file_path_; }
    double duration_seconds() const noexcept { return duration_sec_.load(std::memory_order_acquire); }
    const std::string& last_error() const noexcept { return last_error_; }

    // Acquires a ready D3D12 BGRA texture lease from VideoGpuTransfer for the given authoritative source time.
    // When wait_for_frame is true (offline export / deterministic snap), waits up to wait_ms for decode + push.
    std::optional<VideoFrameLease> acquire_frame(double source_seconds, bool wait_for_frame, uint32_t wait_ms = 500);

    // Records COMMON <-> PIXEL_SHADER_RESOURCE transition for a leased video texture.
    void ensure_srv_and_transition(ID3D12GraphicsCommandList* cmd, VideoFrameLease& lease,
                                   D3D12_RESOURCE_STATES wanted_state);

private:
    void worker_main(std::stop_token stop);
    int64_t wrap_time_100ns(double source_seconds) const;

    Dx12Device& dev_;
    std::string file_path_;
    std::atomic<bool> loop_{true};
    std::atomic<double> playback_rate_{1.0};
    std::atomic<double> duration_sec_{0.0};
    std::atomic<int64_t> requested_time_100ns_{0};
    std::atomic<uint64_t> active_epoch_{0};
    std::atomic<uint64_t> pushed_seq_{0};
    std::atomic<bool> worker_finished_{false};
    std::atomic<bool> fatal_error_{false};

    mutable std::mutex mutex_;
    std::condition_variable wake_worker_;
    std::condition_variable wake_caller_;
    bool seek_requested_ = true;
    std::string last_error_;

    std::unique_ptr<VideoGpuTransfer> transfer_;
    struct CachedTextureSrv {
        DescriptorHandle handle{};
        D3D12_RESOURCE_STATES state = D3D12_RESOURCE_STATE_COMMON;
    };
    std::mutex srv_mutex_;
    std::unordered_map<ID3D12Resource*, CachedTextureSrv> srv_cache_;
    std::jthread worker_;
};

// Manages live & offline VideoGpuTransfer streams cleanly across seeks, media switches, and teardown.
class VideoMediaManager {
public:
    void initialize(Dx12Device& dev);
    void shutdown();
    void collect_retired();

    VideoStreamPlayer* obtain_stream(const std::string& file_path, bool loop, double playback_rate);
    void retire_unused_except(const std::vector<std::string>& active_paths);

private:
    Dx12Device* dev_ = nullptr;
    std::unordered_map<std::string, std::unique_ptr<VideoStreamPlayer>> active_;
    std::vector<std::unique_ptr<VideoStreamPlayer>> retired_;
};

} // namespace e3d::dx12
