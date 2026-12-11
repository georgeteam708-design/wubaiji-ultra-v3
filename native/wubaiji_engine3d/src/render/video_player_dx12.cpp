#include "render/video_player_dx12.hpp"

#include <mfapi.h>
#include <mferror.h>
#include <objbase.h>

#include <algorithm>
#include <cmath>
#include <cstring>
#include <filesystem>

namespace e3d::dx12 {
namespace {

using Microsoft::WRL::ComPtr;

std::wstring utf8_to_wide(const std::string& s) {
    if (s.empty()) return {};
    const int needed = MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), nullptr, 0);
    if (needed <= 0) return {};
    std::wstring out(static_cast<size_t>(needed), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), static_cast<int>(s.size()), out.data(), needed);
    return out;
}

DXGI_COLOR_SPACE_TYPE detect_yuv_color_space(IMFMediaType& media) {
    UINT32 yuv_matrix = MFVideoTransferMatrix_BT709;
    UINT32 nominal_range = MFNominalRange_16_235;
    (void)media.GetUINT32(MF_MT_YUV_MATRIX, &yuv_matrix);
    (void)media.GetUINT32(MF_MT_VIDEO_NOMINAL_RANGE, &nominal_range);
    if (yuv_matrix == MFVideoTransferMatrix_BT601) {
        return DXGI_COLOR_SPACE_YCBCR_STUDIO_G22_LEFT_P601;
    }
    if (nominal_range == MFNominalRange_0_255) {
        return DXGI_COLOR_SPACE_YCBCR_FULL_G22_LEFT_P709;
    }
    return DXGI_COLOR_SPACE_YCBCR_STUDIO_G22_LEFT_P709;
}

HRESULT set_reader_position_100ns(IMFSourceReader& reader, int64_t pos_100ns) {
    PROPVARIANT var{};
    PropVariantInit(&var);
    var.vt = VT_I8;
    var.hVal.QuadPart = std::max<int64_t>(0, pos_100ns);
    const HRESULT hr = reader.SetCurrentPosition(GUID_NULL, var);
    PropVariantClear(&var);
    return hr;
}

bool probe_stream_properties(
    IMFByteStream& byte_stream,
    UINT& out_w,
    UINT& out_h,
    DXGI_COLOR_SPACE_TYPE& out_space,
    double& out_duration_sec,
    int64_t& out_frame_step_100ns,
    std::string& out_error
) {
    ComPtr<IMFSourceReader> probe;
    HRESULT hr = MFCreateSourceReaderFromByteStream(&byte_stream, nullptr, probe.GetAddressOf());
    if (FAILED(hr)) {
        out_error = hr_to_string(hr, "ProbeSourceReaderFromByteStream");
        return false;
    }
    PROPVARIANT dur_var{};
    PropVariantInit(&dur_var);
    if (SUCCEEDED(probe->GetPresentationAttribute(
            static_cast<DWORD>(MF_SOURCE_READER_MEDIASOURCE), MF_PD_DURATION, &dur_var)) &&
        dur_var.vt == VT_UI8) {
        out_duration_sec = static_cast<double>(dur_var.uhVal.QuadPart) / 10'000'000.0;
    }
    PropVariantClear(&dur_var);

    ComPtr<IMFMediaType> cur;
    hr = probe->GetCurrentMediaType(static_cast<DWORD>(MF_SOURCE_READER_FIRST_VIDEO_STREAM), cur.GetAddressOf());
    if (FAILED(hr)) {
        out_error = hr_to_string(hr, "ProbeGetCurrentMediaType");
        return false;
    }
    VideoSourceGeometry geom{};
    hr = VideoGpuTransfer::read_media_geometry(*cur.Get(), geom);
    if (FAILED(hr)) {
        out_error = hr_to_string(hr, "ProbeReadMediaGeometry");
        return false;
    }
    const UINT ap_w = static_cast<UINT>(std::max<LONG>(2, geom.aperture.right - geom.aperture.left));
    const UINT ap_h = static_cast<UINT>(std::max<LONG>(2, geom.aperture.bottom - geom.aperture.top));
    out_w = std::clamp<UINT>(ap_w & ~1u, 2u, 4096u);
    out_h = std::clamp<UINT>(ap_h & ~1u, 2u, 2160u);
    out_space = detect_yuv_color_space(*cur.Get());

    UINT32 fps_num = 30, fps_den = 1;
    if (SUCCEEDED(MFGetAttributeRatio(cur.Get(), MF_MT_FRAME_RATE, &fps_num, &fps_den)) && fps_num > 0 && fps_den > 0) {
        const int64_t step = (10'000'000LL * static_cast<int64_t>(fps_den)) / static_cast<int64_t>(fps_num);
        out_frame_step_100ns = std::clamp<int64_t>(step, 80'000LL, 1'000'000LL);
    } else {
        out_frame_step_100ns = 333'333LL;
    }
    (void)byte_stream.SetCurrentPosition(0);
    return true;
}

} // namespace

VideoStreamPlayer::VideoStreamPlayer(Dx12Device& dev, std::string file_path, bool loop, double playback_rate)
    : dev_(dev), file_path_(std::move(file_path)), loop_(loop), playback_rate_(std::clamp(playback_rate, 0.05, 8.0)) {}

VideoStreamPlayer::~VideoStreamPlayer() {
    request_stop();
    if (worker_.joinable()) {
        worker_.join();
    }
    transfer_.reset();
}

void VideoStreamPlayer::start() {
    if (worker_.joinable()) return;
    worker_finished_.store(false, std::memory_order_release);
    fatal_error_.store(false, std::memory_order_release);
    worker_ = std::jthread([this](std::stop_token stop) { worker_main(stop); });
}

void VideoStreamPlayer::request_stop() {
    if (worker_.joinable()) {
        worker_.request_stop();
    }
    wake_worker_.notify_all();
    wake_caller_.notify_all();
}

bool VideoStreamPlayer::can_release() const noexcept {
    if (!worker_finished_.load(std::memory_order_acquire)) return false;
    return !transfer_ || transfer_->can_release();
}

void VideoStreamPlayer::set_playback(bool loop, double playback_rate) {
    loop_.store(loop, std::memory_order_release);
    playback_rate_.store(std::clamp(playback_rate, 0.05, 8.0), std::memory_order_release);
}

int64_t VideoStreamPlayer::wrap_time_100ns(double source_seconds) const {
    double t = std::max(0.0, source_seconds) * playback_rate_.load(std::memory_order_acquire);
    const double dur = duration_sec_.load(std::memory_order_acquire);
    if (dur > 0.02) {
        if (loop_.load(std::memory_order_acquire)) {
            t = std::fmod(t, dur);
            if (t < 0.0) t += dur;
        } else {
            t = std::min(t, std::max(0.0, dur - 0.005));
        }
    }
    return std::llround(t * 10'000'000.0);
}

std::optional<VideoFrameLease> VideoStreamPlayer::acquire_frame(
    double source_seconds, bool wait_for_frame, uint32_t wait_ms) {
    if (fatal_error_.load(std::memory_order_acquire) && !transfer_) return std::nullopt;
    const int64_t initial_t100 = wrap_time_100ns(source_seconds);
    {
        std::lock_guard lk(mutex_);
        const int64_t prev = requested_time_100ns_.load(std::memory_order_relaxed);
        if (initial_t100 < prev - 200'000LL || initial_t100 > prev + 10'000'000LL) {
            seek_requested_ = true;
        }
        requested_time_100ns_.store(initial_t100, std::memory_order_release);
    }
    wake_worker_.notify_one();

    auto try_pop = [&]() -> std::optional<VideoFrameLease> {
        if (!transfer_) return std::nullopt;
        const uint64_t ep = active_epoch_.load(std::memory_order_acquire);
        if (ep == 0) return std::nullopt;
        const int64_t t100 = wrap_time_100ns(source_seconds);
        auto acquire_lease = [&]() -> std::optional<VideoGpuReadLease> {
            if (auto l = transfer_->try_acquire(ep, t100)) return l;
            if (!wait_for_frame) return transfer_->try_acquire(ep, std::max<int64_t>(0, t100 - 400'000LL));
            return std::nullopt;
        };
        auto lease = acquire_lease();
        if (!lease) return std::nullopt;
        VideoFrameLease out;
        out.resource = lease->texture();
        out.gpu_lease = std::make_unique<VideoGpuReadLease>(std::move(*lease));
        return out;
    };

    if (auto hit = try_pop()) return hit;
    if (!wait_for_frame || fatal_error_.load(std::memory_order_acquire)) return std::nullopt;

    const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(wait_ms);
    std::unique_lock lk(mutex_);
    while (std::chrono::steady_clock::now() < deadline && !fatal_error_.load(std::memory_order_acquire)) {
        const uint64_t seen_seq = pushed_seq_.load(std::memory_order_acquire);
        lk.unlock();
        if (auto hit = try_pop()) return hit;
        lk.lock();
        wake_caller_.wait_until(lk, deadline, [&] {
            return fatal_error_.load(std::memory_order_acquire) ||
                   pushed_seq_.load(std::memory_order_acquire) != seen_seq;
        });
    }
    lk.unlock();
    if (auto hit = try_pop()) return hit;
    std::fprintf(stderr, "[video-player] %s: acquire_frame(t=%.3fs, ep=%llu, err=%s) timed out\n",
                 file_path_.c_str(), source_seconds,
                 static_cast<unsigned long long>(active_epoch_.load(std::memory_order_acquire)),
                 last_error_.c_str());
    return std::nullopt;
}

void VideoStreamPlayer::ensure_srv_and_transition(
    ID3D12GraphicsCommandList* cmd, VideoFrameLease& lease, D3D12_RESOURCE_STATES wanted_state) {
    if (!cmd || !lease.resource) return;
    CachedTextureSrv entry;
    {
        std::lock_guard lk(srv_mutex_);
        auto it = srv_cache_.find(lease.resource);
        if (it == srv_cache_.end()) {
            CachedTextureSrv created;
            created.handle = dev_.srv_heap().allocate();
            if (created.handle.cpu.ptr == 0) {
                lease.srv = {};
                return;
            }
            D3D12_SHADER_RESOURCE_VIEW_DESC srv{};
            srv.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
            srv.ViewDimension = D3D12_SRV_DIMENSION_TEXTURE2D;
            srv.Shader4ComponentMapping = D3D12_DEFAULT_SHADER_4_COMPONENT_MAPPING;
            srv.Texture2D.MipLevels = 1;
            dev_.device()->CreateShaderResourceView(lease.resource, &srv, created.handle.cpu);
            it = srv_cache_.emplace(lease.resource, created).first;
        }
        if (it->second.state != wanted_state) {
            D3D12_RESOURCE_BARRIER b{};
            b.Type = D3D12_RESOURCE_BARRIER_TYPE_TRANSITION;
            b.Transition = {lease.resource, D3D12_RESOURCE_BARRIER_ALL_SUBRESOURCES, it->second.state, wanted_state};
            cmd->ResourceBarrier(1, &b);
            it->second.state = wanted_state;
        }
        entry = it->second;
    }
    lease.srv = entry.handle.gpu;
    lease.state = entry.state;
}

void VideoStreamPlayer::worker_main(std::stop_token stop) {
    const HRESULT co_hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    const HRESULT mf_hr = MFStartup(MF_VERSION, MFSTARTUP_LITE);
    auto finish_worker = [&]() {
        if (SUCCEEDED(mf_hr)) MFShutdown();
        if (SUCCEEDED(co_hr)) CoUninitialize();
        worker_finished_.store(true, std::memory_order_release);
        wake_caller_.notify_all();
    };

    if (FAILED(mf_hr) || !dev_.device() || !dev_.frame_fence()) {
        last_error_ = "MediaFoundation or DX12 fence unavailable for VideoGpuTransfer";
        fatal_error_.store(true, std::memory_order_release);
        finish_worker();
        return;
    }

    const std::wstring wpath = utf8_to_wide(file_path_);
    auto open_local_stream = [&](ComPtr<IMFByteStream>& out_bs, const char* stage) -> bool {
        HRESULT fhr = MFCreateFile(MF_ACCESSMODE_READ, MF_OPENMODE_FAIL_IF_NOT_EXIST, MF_FILEFLAGS_NONE,
                                   wpath.c_str(), out_bs.GetAddressOf());
        if (FAILED(fhr)) {
            last_error_ = hr_to_string(fhr, stage);
            std::fprintf(stderr, "[video-player] %s: %s\n", file_path_.c_str(), last_error_.c_str());
            return false;
        }
        ComPtr<IMFAttributes> bs_attrs;
        if (SUCCEEDED(out_bs.As(&bs_attrs)) && bs_attrs) {
            (void)bs_attrs->SetString(MF_BYTESTREAM_ORIGIN_NAME, wpath.c_str());
            const auto ext = std::filesystem::path(wpath).extension().wstring();
            if (_wcsicmp(ext.c_str(), L".mp4") == 0 || _wcsicmp(ext.c_str(), L".m4v") == 0 || _wcsicmp(ext.c_str(), L".mov") == 0) {
                (void)bs_attrs->SetString(MF_BYTESTREAM_CONTENT_TYPE, L"video/mp4");
            }
        }
        return true;
    };

    UINT target_w = 0, target_h = 0;
    DXGI_COLOR_SPACE_TYPE color_space = DXGI_COLOR_SPACE_YCBCR_STUDIO_G22_LEFT_P709;
    double dur_sec = 0.0;
    int64_t frame_step_100ns = 333'333LL;
    {
        ComPtr<IMFByteStream> probe_stream;
        if (!open_local_stream(probe_stream, "MFCreateFile(probe)") ||
            !probe_stream_properties(*probe_stream.Get(), target_w, target_h, color_space, dur_sec, frame_step_100ns, last_error_)) {
            std::fprintf(stderr, "[video-player] %s: %s\n", file_path_.c_str(), last_error_.c_str());
            fatal_error_.store(true, std::memory_order_release);
            finish_worker();
            return;
        }
    }
    duration_sec_.store(dur_sec, std::memory_order_release);

    HRESULT hr = VideoGpuTransfer::create(*dev_.device(), *dev_.frame_fence(), target_w, target_h, color_space, transfer_);
    if (FAILED(hr) || !transfer_) {
        last_error_ = hr_to_string(hr, "VideoGpuTransfer::create");
        std::fprintf(stderr, "[video-player] %s: %s\n", file_path_.c_str(), last_error_.c_str());
        fatal_error_.store(true, std::memory_order_release);
        finish_worker();
        return;
    }

    ComPtr<IMFByteStream> byte_stream;
    ComPtr<IMFSourceReader> reader;
    const char* failed_step = nullptr;
    if (!open_local_stream(byte_stream, "MFCreateFile(decode)")) {
        fatal_error_.store(true, std::memory_order_release);
        finish_worker();
        return;
    }
    hr = transfer_->open_nv12(*byte_stream.Get(), reader.GetAddressOf(), &failed_step);
    if (FAILED(hr) || !reader) {
        last_error_ = hr_to_string(hr, failed_step ? failed_step : "VideoGpuTransfer::open_nv12");
        std::fprintf(stderr, "[video-player] %s: %s\n", file_path_.c_str(), last_error_.c_str());
        fatal_error_.store(true, std::memory_order_release);
        reader.Reset();
        byte_stream.Reset();
        finish_worker();
        return;
    }

    uint64_t epoch = 0;
    int64_t origin_100ns = 0;
    bool origin_set = false;
    int64_t last_pushed_end = 0;
    ComPtr<IMFSample> pending_sample;
    int64_t pending_begin = 0;
    int64_t pending_end = 0;
    ComPtr<IMFSample> buffered_sample;
    LONGLONG buffered_pts = 0;
    LONGLONG buffered_dur = 0;
    bool buffered_eos = false;

    auto read_next_sample = [&](ComPtr<IMFSample>& out_s, LONGLONG& out_pts, LONGLONG& out_dur, bool& out_eos) -> bool {
        out_s.Reset();
        out_pts = 0;
        out_dur = frame_step_100ns;
        out_eos = false;
        DWORD stream_idx = 0, flags = 0;
        LONGLONG s_pts = 0;
        ComPtr<IMFSample> sample;
        const HRESULT rhr = reader->ReadSample(static_cast<DWORD>(MF_SOURCE_READER_FIRST_VIDEO_STREAM), 0,
                                               &stream_idx, &flags, &s_pts, sample.GetAddressOf());
        if (FAILED(rhr)) {
            last_error_ = hr_to_string(rhr, "SourceReader::ReadSample");
            std::fprintf(stderr, "[video-player] %s: %s\n", file_path_.c_str(), last_error_.c_str());
            std::this_thread::sleep_for(std::chrono::milliseconds(5));
            return false;
        }
        if (flags & MF_SOURCE_READERF_CURRENTMEDIATYPECHANGED) {
            ComPtr<IMFMediaType> actual;
            if (SUCCEEDED(reader->GetCurrentMediaType(
                    static_cast<DWORD>(MF_SOURCE_READER_FIRST_VIDEO_STREAM), actual.GetAddressOf()))) {
                VideoSourceGeometry geom{};
                if (SUCCEEDED(VideoGpuTransfer::read_media_geometry(*actual.Get(), geom))) {
                    (void)transfer_->configure_input(geom.coded_width, geom.coded_height, geom.aperture);
                }
            }
        }
        if (flags & MF_SOURCE_READERF_ENDOFSTREAM) {
            out_eos = true;
            return true;
        }
        if (!sample) return true;
        LONGLONG s_dur = 0;
        if (FAILED(sample->GetSampleDuration(&s_dur)) || s_dur <= 0) s_dur = frame_step_100ns;
        out_s = std::move(sample);
        out_pts = s_pts;
        out_dur = s_dur;
        return true;
    };

    while (!stop.stop_requested()) {
        transfer_->collect_completed_inputs();

        int64_t wanted = 0;
        bool do_seek = false;
        {
            std::lock_guard lk(mutex_);
            wanted = wrap_time_100ns(static_cast<double>(requested_time_100ns_.load(std::memory_order_acquire)) / 10'000'000.0);
            if (seek_requested_) {
                do_seek = true;
                seek_requested_ = false;
            }
        }
        if (epoch == 0 || (origin_set && wanted < last_pushed_end - frame_step_100ns * 60)) {
            do_seek = true;
        }

        if (do_seek) {
            pending_sample.Reset();
            buffered_sample.Reset();
            buffered_eos = false;
            ++epoch;
            origin_set = false;
            last_pushed_end = 0;
            active_epoch_.store(epoch, std::memory_order_release);
            (void)reader->Flush(static_cast<DWORD>(MF_SOURCE_READER_FIRST_VIDEO_STREAM));
            (void)set_reader_position_100ns(*reader.Get(), wanted);
        }

        if (pending_sample) {
            const HRESULT phr = transfer_->push(*pending_sample.Get(), origin_100ns, {epoch, pending_begin, pending_end});
            if (phr == S_OK) {
                last_pushed_end = pending_end;
                pending_sample.Reset();
                {
                    std::lock_guard lk(mutex_);
                    pushed_seq_.fetch_add(1, std::memory_order_release);
                }
                wake_caller_.notify_all();
                continue;
            }
            if (phr != S_FALSE) {
                last_error_ = hr_to_string(phr, "VideoGpuTransfer::push(pending)");
                std::fprintf(stderr, "[video-player] %s: %s\n", file_path_.c_str(), last_error_.c_str());
                pending_sample.Reset();
            } else {
                std::unique_lock lk(mutex_);
                wake_worker_.wait_for(lk, std::chrono::milliseconds(4), [&] {
                    return stop.stop_requested() || seek_requested_;
                });
                continue;
            }
        }

        if (origin_set && last_pushed_end >= wanted + frame_step_100ns) {
            std::unique_lock lk(mutex_);
            wake_worker_.wait_for(lk, std::chrono::milliseconds(8), [&] {
                return stop.stop_requested() || seek_requested_ ||
                       requested_time_100ns_.load(std::memory_order_acquire) >= last_pushed_end - frame_step_100ns;
            });
            continue;
        }

        if (buffered_eos) {
            buffered_eos = false;
            if (loop_.load(std::memory_order_acquire)) {
                ++epoch;
                origin_set = false;
                last_pushed_end = 0;
                active_epoch_.store(epoch, std::memory_order_release);
                (void)reader->Flush(static_cast<DWORD>(MF_SOURCE_READER_FIRST_VIDEO_STREAM));
                (void)set_reader_position_100ns(*reader.Get(), 0);
            } else {
                std::unique_lock lk(mutex_);
                wake_worker_.wait_for(lk, std::chrono::milliseconds(16), [&] {
                    return stop.stop_requested() || seek_requested_;
                });
            }
            continue;
        }

        if (!buffered_sample) {
            bool eos = false;
            if (!read_next_sample(buffered_sample, buffered_pts, buffered_dur, eos)) continue;
            if (eos) {
                buffered_eos = true;
                continue;
            }
            if (!buffered_sample) continue;
        }

        if (!origin_set) {
            origin_100ns = (buffered_pts > wanted && (buffered_pts - wanted) < 2'500'000LL)
                ? (buffered_pts - wanted)
                : (buffered_pts < 0 ? buffered_pts : 0);
            origin_set = true;
        }

        int64_t begin = buffered_pts - origin_100ns;
        if (begin < last_pushed_end) {
            buffered_sample.Reset();
            continue;
        }

        ComPtr<IMFSample> next_sample;
        LONGLONG next_pts = 0, next_dur = frame_step_100ns;
        bool next_eos = false;
        while (!stop.stop_requested()) {
            if (!read_next_sample(next_sample, next_pts, next_dur, next_eos)) {
                break;
            }
            if (next_eos || next_sample) break;
        }

        int64_t end = begin + std::max<int64_t>(buffered_dur, 1000LL);
        if (next_sample && next_pts > buffered_pts) {
            end = next_pts - origin_100ns;
        } else if (next_eos) {
            end = begin + std::max<int64_t>(buffered_dur, frame_step_100ns);
        }

        ComPtr<IMFSample> push_sample = std::move(buffered_sample);
        if (next_sample && next_pts > buffered_pts) {
            buffered_sample = std::move(next_sample);
            buffered_pts = next_pts;
            buffered_dur = next_dur;
        }
        if (next_eos) buffered_eos = true;

        if (end <= wanted - frame_step_100ns) {
            // Fast-forward preroll from the previous IDR keyframe without burning GPU blits/slots.
            last_pushed_end = end;
            continue;
        }

        const HRESULT phr = transfer_->push(*push_sample.Get(), origin_100ns, {epoch, begin, end});
        if (phr == S_OK) {
            last_pushed_end = end;
            {
                std::lock_guard lk(mutex_);
                pushed_seq_.fetch_add(1, std::memory_order_release);
            }
            wake_caller_.notify_all();
        } else if (phr == S_FALSE) {
            pending_sample = std::move(push_sample);
            pending_begin = begin;
            pending_end = end;
        } else {
            last_error_ = hr_to_string(phr, "VideoGpuTransfer::push");
            std::fprintf(stderr, "[video-player] %s: %s (pts=%lld, origin=%lld, begin=%lld, end=%lld)\n",
                         file_path_.c_str(), last_error_.c_str(),
                         static_cast<long long>(buffered_pts), static_cast<long long>(origin_100ns),
                         static_cast<long long>(begin), static_cast<long long>(end));
        }
    }

    pending_sample.Reset();
    buffered_sample.Reset();
    reader.Reset();
    byte_stream.Reset();
    if (transfer_) {
        const auto drain_deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(500);
        while (!transfer_->can_release() && std::chrono::steady_clock::now() < drain_deadline) {
            std::this_thread::sleep_for(std::chrono::milliseconds(2));
        }
        transfer_.reset();
    }
    finish_worker();
}

void VideoMediaManager::initialize(Dx12Device& dev) {
    shutdown();
    dev_ = &dev;
}

void VideoMediaManager::shutdown() {
    for (auto& [_, p] : active_) p->request_stop();
    for (auto& p : retired_) p->request_stop();
    active_.clear();
    retired_.clear();
    dev_ = nullptr;
}

void VideoMediaManager::collect_retired() {
    std::erase_if(retired_, [](const std::unique_ptr<VideoStreamPlayer>& p) { return p->can_release(); });
}

VideoStreamPlayer* VideoMediaManager::obtain_stream(const std::string& file_path, bool loop, double playback_rate) {
    if (!dev_ || file_path.empty()) return nullptr;
    auto it = active_.find(file_path);
    if (it != active_.end()) {
        it->second->set_playback(loop, playback_rate);
        return it->second.get();
    }
    std::error_code ec;
    const auto wpath = utf8_to_wide(file_path);
    if (wpath.empty() || !std::filesystem::is_regular_file(std::filesystem::path(wpath), ec)) {
        return nullptr;
    }
    auto player = std::make_unique<VideoStreamPlayer>(*dev_, file_path, loop, playback_rate);
    player->start();
    auto* raw = player.get();
    active_.emplace(file_path, std::move(player));
    return raw;
}

void VideoMediaManager::retire_unused_except(const std::vector<std::string>& active_paths) {
    for (auto it = active_.begin(); it != active_.end();) {
        const bool keep = std::find(active_paths.begin(), active_paths.end(), it->first) != active_paths.end();
        if (!keep) {
            it->second->request_stop();
            retired_.push_back(std::move(it->second));
            it = active_.erase(it);
        } else {
            ++it;
        }
    }
    collect_retired();
}

} // namespace e3d::dx12
