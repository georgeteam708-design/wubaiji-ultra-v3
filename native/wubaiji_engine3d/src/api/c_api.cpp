#include "wubaiji_abi.h"

#include "api/engine_session.hpp"
#include "api/wire_bridge.hpp"
#include "core/native_diagnostics.h"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <exception>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

struct WubaijiDx12Session {
    e3d::dx12::EngineSession impl;

    /* Probe-then-fetch cache for synchronous FlatBuffers queries so two-call
       (NULL,0) + (buf,needed) never executes side-effectful queries twice. */
    std::mutex query_cache_mutex;
    bool has_cached_query = false;
    std::vector<uint8_t> cached_query_req;
    std::vector<uint8_t> cached_query_reply;

    /* Probe-then-fetch cache for batched outgoing events so BUFFER_TOO_SMALL
       never loses queued events. */
    std::mutex event_cache_mutex;
    uint64_t next_event_seq = 0;
    std::vector<uint8_t> pending_event_batch;

    /* Probe-then-fetch cache for offline pixel readback. */
    std::mutex offline_cache_mutex;
    bool has_cached_offline = false;
    WubaijiOfflineFrameDesc cached_offline_desc{};
    std::vector<WubaijiDmxUniverseFrame> cached_offline_universes;
    WubaijiOfflineFrameResult cached_offline_result{};
    std::vector<uint8_t> cached_offline_pixels;

    void invalidate_caches() {
        {
            std::lock_guard<std::mutex> lk(query_cache_mutex);
            has_cached_query = false;
            cached_query_req.clear();
            cached_query_reply.clear();
        }
        {
            std::lock_guard<std::mutex> lk(offline_cache_mutex);
            has_cached_offline = false;
            cached_offline_universes.clear();
            cached_offline_pixels.clear();
        }
    }
};

namespace {

void copy_str(const std::string& src, char* dst, size_t dst_size) {
    if (!dst || dst_size == 0) return;
    const size_t n = std::min(src.size(), dst_size - 1);
    std::memcpy(dst, src.data(), n);
    dst[n] = '\0';
}

WubaijiDx12Status copy_bytes_buffer(
    const std::vector<uint8_t>& src,
    uint8_t* out_buf,
    size_t out_cap,
    size_t* out_written) {
    if (out_written) *out_written = src.size();
    if (!out_buf || out_cap < src.size()) {
        return WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL;
    }
    if (!src.empty()) {
        std::memcpy(out_buf, src.data(), src.size());
    }
    return WUBAIJI_DX12_OK;
}

} // namespace

extern "C" {

WUBAIJI_DX12_API uint32_t wubaiji_dx12_abi_version(void) {
    return WUBAIJI_DX12_ABI_VERSION;
}

WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_create(
    const WubaijiDx12CreateParams* params,
    WubaijiDx12Session** out_session,
    char* error_buf,
    size_t error_buf_size) {
    if (!params || !out_session) {
        copy_str("Null params or out_session", error_buf, error_buf_size);
        return WUBAIJI_DX12_ERR_INVALID_ARG;
    }
    if (params->struct_size < sizeof(WubaijiDx12CreateParams) ||
        params->abi_version != WUBAIJI_DX12_ABI_VERSION) {
        copy_str("WubaijiDx12CreateParams struct_size or ABI version mismatch", error_buf, error_buf_size);
        return WUBAIJI_DX12_ERR_ABI_MISMATCH;
    }
    *out_session = nullptr;
    try {
        auto s = std::make_unique<WubaijiDx12Session>();
        std::string err;
        if (!s->impl.initialize(*params, err)) {
            copy_str(err, error_buf, error_buf_size);
            return WUBAIJI_DX12_ERR_DEVICE;
        }
        *out_session = s.release();
        return WUBAIJI_DX12_OK;
    } catch (const std::exception& ex) {
        copy_str(ex.what(), error_buf, error_buf_size);
        return WUBAIJI_DX12_ERR_INTERNAL;
    } catch (...) {
        copy_str("Unknown C++ exception in wubaiji_dx12_create", error_buf, error_buf_size);
        return WUBAIJI_DX12_ERR_INTERNAL;
    }
}

WUBAIJI_DX12_API void wubaiji_dx12_destroy(WubaijiDx12Session* session) {
    if (!session) return;
    try {
        session->impl.shutdown();
        delete session;
    } catch (...) {
    }
}

WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_configure_viewport(
    WubaijiDx12Session* session,
    uint32_t physical_width,
    uint32_t physical_height,
    float dpi_scale,
    uint32_t visible) {
    if (!session) return WUBAIJI_DX12_ERR_INVALID_ARG;
    if (!std::isfinite(dpi_scale) || dpi_scale <= 0.0f || dpi_scale > 16.0f) return WUBAIJI_DX12_ERR_INVALID_ARG;
    if (physical_width > 16384u || physical_height > 16384u) return WUBAIJI_DX12_ERR_INVALID_ARG;
    try {
        session->impl.set_visible(visible != 0);
        if (physical_width > 0 && physical_height > 0) {
            if (!session->impl.resize(physical_width, physical_height, dpi_scale)) {
                return WUBAIJI_DX12_ERR_DEVICE;
            }
        }
        return WUBAIJI_DX12_OK;
    } catch (...) {
        return WUBAIJI_DX12_ERR_INTERNAL;
    }
}

WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_push_dmx_universes(
    WubaijiDx12Session* session,
    const char* scene_token_utf8,
    const WubaijiDmxFrameMeta* meta,
    const WubaijiDmxUniverseFrame* universes,
    uint32_t universe_count) {
    constexpr uint32_t kMaxUniverses = 1024u;
    if (!session || !meta) return WUBAIJI_DX12_ERR_INVALID_ARG;
    if ((!universes && universe_count > 0u) || universe_count > kMaxUniverses) return WUBAIJI_DX12_ERR_INVALID_ARG;
    if (!std::isfinite(meta->seconds) ||
        ((meta->flags & WUBAIJI_DMX_FLAG_HAS_AUTHORED_SECONDS) != 0 && !std::isfinite(meta->authored_seconds))) {
        return WUBAIJI_DX12_ERR_INVALID_ARG;
    }
    try {
        session->invalidate_caches();
        return session->impl.push_dmx_universes(
            scene_token_utf8 ? scene_token_utf8 : "", *meta, universes, universe_count);
    } catch (...) {
        return WUBAIJI_DX12_ERR_INTERNAL;
    }
}

WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_publish_programme_clock(
    WubaijiDx12Session* session,
    const char* scene_token_utf8,
    const char* programme_id_utf8,
    uint64_t revision,
    int64_t position_us,
    uint32_t playing) {
    if (!session || !scene_token_utf8 || !programme_id_utf8 || playing > 1u) return WUBAIJI_DX12_ERR_INVALID_ARG;
    try {
        return session->impl.publish_programme_clock(
            scene_token_utf8, programme_id_utf8, revision, position_us, playing != 0);
    } catch (...) {
        return WUBAIJI_DX12_ERR_INTERNAL;
    }
}

WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_push_spatial_poses(
    WubaijiDx12Session* session,
    const WubaijiSpatialPose* poses,
    uint32_t count) {
    constexpr uint32_t kMaxSpatialPoses = 65536u;
    if (!session) return WUBAIJI_DX12_ERR_INVALID_ARG;
    if ((!poses && count > 0u) || count > kMaxSpatialPoses) return WUBAIJI_DX12_ERR_INVALID_ARG;
    try {
        session->invalidate_caches();
        return session->impl.push_spatial_poses(poses, count);
    } catch (...) {
        return WUBAIJI_DX12_ERR_INTERNAL;
    }
}

WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_push_input(
    WubaijiDx12Session* session,
    const WubaijiViewportInput* input) {
    if (!session || !input) return WUBAIJI_DX12_ERR_INVALID_ARG;
    try {
        return session->impl.push_input(*input);
    } catch (...) {
        return WUBAIJI_DX12_ERR_INTERNAL;
    }
}

WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_submit_command_fb(
    WubaijiDx12Session* session,
    const uint8_t* fb_bytes,
    size_t fb_len) {
    if (!session || !fb_bytes || fb_len == 0) return WUBAIJI_DX12_ERR_INVALID_ARG;
    try {
        session->invalidate_caches();
        std::string err;
        const auto st = e3d::dx12::dispatch_command_fb(session->impl, fb_bytes, fb_len, err);
        if (st != WUBAIJI_DX12_OK) {
            session->impl.set_last_error(err.empty() ? "submit_command_fb failed" : std::move(err));
        }
        return st;
    } catch (const std::exception& ex) {
        session->impl.set_last_error(ex.what());
        return WUBAIJI_DX12_ERR_INTERNAL;
    } catch (...) {
        session->impl.set_last_error("Unknown C++ exception in submit_command_fb");
        return WUBAIJI_DX12_ERR_INTERNAL;
    }
}

WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_query_fb(
    WubaijiDx12Session* session,
    const uint8_t* req_fb_bytes,
    size_t req_fb_len,
    uint8_t* out_fb_buf,
    size_t out_fb_cap,
    size_t* out_fb_written) {
    if (!req_fb_bytes || req_fb_len == 0) return WUBAIJI_DX12_ERR_INVALID_ARG;
    try {
        if (session) {
            std::lock_guard<std::mutex> lk(session->query_cache_mutex);
            if (session->has_cached_query &&
                session->cached_query_req.size() == req_fb_len &&
                std::memcmp(session->cached_query_req.data(), req_fb_bytes, req_fb_len) == 0) {
                const auto st = copy_bytes_buffer(session->cached_query_reply, out_fb_buf, out_fb_cap, out_fb_written);
                if (st == WUBAIJI_DX12_OK) {
                    session->has_cached_query = false;
                    session->cached_query_req.clear();
                    session->cached_query_reply.clear();
                }
                return st;
            }
            session->has_cached_query = false;
        }

        std::vector<uint8_t> reply;
        std::string err;
        const auto qst = e3d::dx12::execute_query_fb(
            session ? &session->impl : nullptr, req_fb_bytes, req_fb_len, reply, err);
        if (qst != WUBAIJI_DX12_OK) {
            if (session) {
                session->impl.set_last_error(err.empty() ? "query_fb failed" : std::move(err));
            }
            return qst;
        }

        const auto st = copy_bytes_buffer(reply, out_fb_buf, out_fb_cap, out_fb_written);
        if (st == WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL && session) {
            std::lock_guard<std::mutex> lk(session->query_cache_mutex);
            session->has_cached_query = true;
            session->cached_query_req.assign(req_fb_bytes, req_fb_bytes + req_fb_len);
            session->cached_query_reply = std::move(reply);
        }
        return st;
    } catch (...) {
        return WUBAIJI_DX12_ERR_INTERNAL;
    }
}

WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_poll_events_fb(
    WubaijiDx12Session* session,
    uint8_t* out_fb_buf,
    size_t out_fb_cap,
    size_t* out_fb_written) {
    if (!session) return WUBAIJI_DX12_ERR_INVALID_ARG;
    try {
        std::lock_guard<std::mutex> lk(session->event_cache_mutex);
        if (session->pending_event_batch.empty()) {
            if (!e3d::dx12::drain_events_fb(session->impl, session->next_event_seq, session->pending_event_batch)) {
                if (out_fb_written) *out_fb_written = 0;
                return WUBAIJI_DX12_OK;
            }
        }
        const auto st = copy_bytes_buffer(session->pending_event_batch, out_fb_buf, out_fb_cap, out_fb_written);
        if (st == WUBAIJI_DX12_OK) {
            session->pending_event_batch.clear();
        }
        return st;
    } catch (...) {
        return WUBAIJI_DX12_ERR_INTERNAL;
    }
}

WUBAIJI_DX12_API WubaijiDx12Status wubaiji_dx12_render_offline_frame(
    WubaijiDx12Session* session,
    const WubaijiOfflineFrameDesc* desc,
    const WubaijiDmxUniverseFrame* universes,
    uint32_t universe_count,
    uint8_t* out_pixels,
    size_t out_pixels_cap,
    WubaijiOfflineFrameResult* out_result) {
    if (!session || !desc) return WUBAIJI_DX12_ERR_INVALID_ARG;
    if (!universes && universe_count > 0u) return WUBAIJI_DX12_ERR_INVALID_ARG;
    try {
        auto dmx_matches = [&](const std::vector<WubaijiDmxUniverseFrame>& cached) -> bool {
            if (cached.size() != static_cast<size_t>(universe_count)) return false;
            if (universe_count == 0u) return true;
            return std::memcmp(cached.data(), universes,
                               static_cast<size_t>(universe_count) * sizeof(WubaijiDmxUniverseFrame)) == 0;
        };
        if ((desc->flags & WUBAIJI_OFFLINE_SYNC_RENDER_ONLY) == 0) {
            std::lock_guard<std::mutex> lk(session->offline_cache_mutex);
            if (session->has_cached_offline &&
                std::memcmp(&session->cached_offline_desc, desc, sizeof(*desc)) == 0 &&
                dmx_matches(session->cached_offline_universes) &&
                out_pixels && out_pixels_cap >= session->cached_offline_pixels.size()) {
                if (out_result) *out_result = session->cached_offline_result;
                if (!session->cached_offline_pixels.empty()) {
                    std::memcpy(out_pixels, session->cached_offline_pixels.data(), session->cached_offline_pixels.size());
                }
                session->has_cached_offline = false;
                session->cached_offline_universes.clear();
                session->cached_offline_pixels.clear();
                return WUBAIJI_DX12_OK;
            }
            session->has_cached_offline = false;
            session->cached_offline_universes.clear();
        }

        WubaijiOfflineFrameResult local_res{};
        const auto st = session->impl.render_offline_frame(
            *desc, universes, universe_count, out_pixels, out_pixels_cap,
            out_result ? out_result : &local_res);
        if (st == WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL && (desc->flags & WUBAIJI_OFFLINE_SYNC_RENDER_ONLY) == 0) {
            const auto& r = out_result ? *out_result : local_res;
            std::vector<uint8_t> pixels(static_cast<size_t>(r.byte_size));
            size_t written = 0;
            const bool gen = (desc->flags & WUBAIJI_OFFLINE_RETURN_GENERATED) != 0;
            // copy_offline_pixels expects +1 for NUL; match render_offline_frame's fallback when generated is empty.
            std::vector<char> tmp(pixels.size() + 1);
            if (session->impl.copy_offline_pixels(gen, tmp.data(), tmp.size(), &written, true) == WUBAIJI_DX12_OK) {
                const size_t copy_len = (written > 0) ? std::min(pixels.size(), written - 1) : 0u;
                std::lock_guard<std::mutex> lk(session->offline_cache_mutex);
                session->has_cached_offline = true;
                session->cached_offline_desc = *desc;
                if (universes && universe_count > 0u) {
                    session->cached_offline_universes.assign(universes, universes + universe_count);
                } else {
                    session->cached_offline_universes.clear();
                }
                session->cached_offline_result = r;
                session->cached_offline_pixels.assign(
                    reinterpret_cast<const uint8_t*>(tmp.data()),
                    reinterpret_cast<const uint8_t*>(tmp.data()) + copy_len);
            }
        }
        return st;
    } catch (const std::exception& ex) {
        session->impl.set_last_error(ex.what());
        return WUBAIJI_DX12_ERR_INTERNAL;
    } catch (...) {
        session->impl.set_last_error("Unknown C++ exception in render_offline_frame");
        return WUBAIJI_DX12_ERR_INTERNAL;
    }
}

WUBAIJI_DX12_API size_t wubaiji_dx12_last_error(
    WubaijiDx12Session* session,
    char* out_buf,
    size_t out_buf_size) {
    if (!session) return 0;
    try {
        const std::string err = session->impl.last_error();
        copy_str(err, out_buf, out_buf_size);
        return err.size();
    } catch (...) {
        copy_str("Internal error reading last_error", out_buf, out_buf_size);
        return 0;
    }
}

WUBAIJI_DX12_API int32_t wubaiji_diag_init_crash_handler(
    const char* crash_dir_utf8,
    const char* release_utf8,
    const char* dsn_utf8) {
    try {
        return e3d::dx12::diag::init_crash_handler(crash_dir_utf8, release_utf8, dsn_utf8);
    } catch (...) {
        return 0;
    }
}

WUBAIJI_DX12_API void wubaiji_diag_add_breadcrumb(
    const char* category_utf8,
    const char* message_utf8,
    const char* level_utf8) {
    try {
        e3d::dx12::diag::add_breadcrumb(category_utf8, message_utf8, level_utf8);
    } catch (...) {
    }
}

WUBAIJI_DX12_API void wubaiji_diag_shutdown(void) {
    try {
        e3d::dx12::diag::shutdown();
    } catch (...) {
    }
}

WUBAIJI_DX12_API int32_t wubaiji_diag_write_minidump(const char* dump_path_utf8) {
    try {
        return e3d::dx12::diag::write_minidump(dump_path_utf8);
    } catch (...) {
        return 0;
    }
}

WUBAIJI_DX12_API int32_t wubaiji_tracy_is_enabled(void) {
    return e3d::dx12::diag::tracy_is_enabled();
}

WUBAIJI_DX12_API uint64_t wubaiji_tracy_zone_begin(
    const char* name_utf8,
    const char* func_utf8,
    const char* file_utf8,
    uint32_t line,
    uint32_t color) {
    try {
        return e3d::dx12::diag::tracy_zone_begin(name_utf8, func_utf8, file_utf8, line, color);
    } catch (...) {
        return 0;
    }
}

WUBAIJI_DX12_API void wubaiji_tracy_zone_end(uint64_t zone_ctx) {
    try {
        e3d::dx12::diag::tracy_zone_end(zone_ctx);
    } catch (...) {
    }
}

WUBAIJI_DX12_API void wubaiji_tracy_frame_mark(const char* name_utf8) {
    try {
        e3d::dx12::diag::tracy_frame_mark(name_utf8);
    } catch (...) {
    }
}

WUBAIJI_DX12_API void wubaiji_tracy_plot(const char* name_utf8, double value) {
    try {
        e3d::dx12::diag::tracy_plot(name_utf8, value);
    } catch (...) {
    }
}

} // extern "C"
