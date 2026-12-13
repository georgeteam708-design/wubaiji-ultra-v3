#include "api/engine_session.hpp"
#include "render/capture_export.hpp"

#include <dwmapi.h>
#include <glm/gtc/matrix_transform.hpp>

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <exception>
#include <limits>
#include <stdexcept>
#include <utility>

namespace e3d::dx12 {
namespace {

constexpr uint32_t kModShift = 1u;
constexpr uint32_t kModCtrl = 2u;
constexpr uint32_t kModAlt = 4u;
constexpr UINT kWmDx12BridgeEvent = WUBAIJI_WM_DX12_EVENT;
constexpr uint32_t kEnvironmentIdleFps = 15u;
constexpr auto kExposurePollInterval = std::chrono::milliseconds(250);
constexpr size_t kMaxPendingDmx = 16;
constexpr size_t kControlUniverseBytes = 512;
constexpr size_t kMaxPointLayoutRows = 65536;
constexpr size_t kMaxPointLayoutWireBytes = 72u * 1024u * 1024u;

void pack_dmx_universes_into(
    const std::vector<int>& domain,
    const WubaijiDmxUniverseFrame* universes,
    uint32_t universe_count,
    std::vector<uint8_t>& packed) {
    if (!domain.empty()) {
        const size_t expected_bytes = domain.size() * WUBAIJI_DMX_UNIVERSE_SLOTS;
        if (packed.size() != expected_bytes) {
            packed.assign(expected_bytes, 0u);
        }
        // Per wubaiji_abi.h, ABI universe_id is 0-based while rig_.domain is 1-based (1, 2, 3, ...).
        // Only treat domain as 0-based when 0 is explicitly configured in domain.
        const bool domain_zero_based = std::find(domain.begin(), domain.end(), 0) != domain.end();
        for (uint32_t i = 0; i < universe_count; ++i) {
            const auto& u = universes[i];
            if (u.universe_id >= static_cast<uint32_t>(std::numeric_limits<int>::max())) continue;
            const int target_dom_id = domain_zero_based
                ? static_cast<int>(u.universe_id)
                : (static_cast<int>(u.universe_id) + 1);
            for (size_t slot = 0; slot < domain.size(); ++slot) {
                if (domain[slot] == target_dom_id) {
                    std::memcpy(packed.data() + slot * WUBAIJI_DMX_UNIVERSE_SLOTS,
                                u.channels, WUBAIJI_DMX_UNIVERSE_SLOTS);
                    break;
                }
            }
        }
    } else {
        packed.resize(static_cast<size_t>(universe_count) * WUBAIJI_DMX_UNIVERSE_SLOTS);
        for (uint32_t i = 0; i < universe_count; ++i) {
            std::memcpy(packed.data() + static_cast<size_t>(i) * WUBAIJI_DMX_UNIVERSE_SLOTS,
                        universes[i].channels, WUBAIJI_DMX_UNIVERSE_SLOTS);
        }
    }
}

bool point_layout_row_limit_exceeded(const nlohmann::json& request) {
    const auto rig = request.find("rig");
    const auto models = request.find("models");
    const auto replacements = request.find("replaceFixtureIds");
    const auto too_many = [](const nlohmann::json& object, const char* field) {
        const auto rows = object.find(field);
        return rows != object.end() && rows->size() > kMaxPointLayoutRows;
    };
    return (rig != request.end() && too_many(*rig, "fixtures")) ||
        (models != request.end() && (too_many(*models, "instances") || too_many(*models, "assets"))) ||
        (replacements != request.end() && replacements->size() > kMaxPointLayoutRows);
}

bool read_receipt_argument(const nlohmann::json& args, const char* name, uint64_t& value) {
    const auto entry = args.find(name);
    if (entry == args.end()) return true;
    if (entry->is_number_unsigned()) {
        value = entry->get<uint64_t>();
        return true;
    }
    if (!entry->is_number_integer()) return false;
    const int64_t signed_value = entry->get<int64_t>();
    if (signed_value < 0) return false;
    value = static_cast<uint64_t>(signed_value);
    return true;
}

nlohmann::json control_presentation_json(const ControlPresentationReceipt& row) {
    const auto& present = row.present;
    nlohmann::json value{
        {"cursor", row.cursor},
        {"token", nullptr},
        {"control", nullptr},
        {"result", present.result()},
        {"hresult", present.hresult},
        {"renderId", present.render_id},
        {"swapchainGeneration", present.swapchain_generation},
        {"proxySwapchain", present.proxy_swapchain},
        {"presentStartedQpc", present.started_qpc},
        {"presentReturnedQpc", present.returned_qpc},
        {"dxgiLastPresentCount", nullptr},
    };
    if (row.token) value["token"] = *row.token;
    if (row.input) {
        value["control"] = {
            {"sequence", row.input->sequence}, {"tick", row.input->tick},
            {"payloadBytes", row.input->payload_bytes}, {"completeDomain", row.input->complete_domain},
        };
    }
    if (present.dxgi_last_present_count) value["dxgiLastPresentCount"] = *present.dxgi_last_present_count;
    return value;
}

bool client_area_on_screen(HWND window, RECT& area) {
    if (!GetClientRect(window, &area)) return false;
    MapWindowPoints(window, nullptr, reinterpret_cast<POINT*>(&area), 2);
    return !IsRectEmpty(&area);
}

bool has_exposed_viewport(HWND viewport) {
    const HWND window = GetAncestor(viewport, GA_ROOT);
    if (!window || !IsWindowVisible(viewport) || IsIconic(window)) return false;
    RECT viewport_area{}, window_area{}, area{};
    if (!client_area_on_screen(viewport, viewport_area) || !client_area_on_screen(window, window_area) ||
        !IntersectRect(&area, &viewport_area, &window_area) || !MonitorFromRect(&area, MONITOR_DEFAULTTONULL)) {
        return false;
    }
    DWORD cloaked = 0;
    if (SUCCEEDED(DwmGetWindowAttribute(window, DWMWA_CLOAKED, &cloaked, sizeof(cloaked))) && cloaked != 0) {
        return false;
    }
    const HWND first_cover = GetWindow(window, GW_HWNDPREV);
    if (!first_cover) return true;

    // Flip-model swap chains do not report DXGI_STATUS_OCCLUDED. A redirected
    // GDI DC also retains its client region under DWM. Subtract opaque client
    // regions in front of our top-level window, without treating transparent
    // composition surfaces or decorations as occluders.
    const HRGN remaining = CreateRectRgnIndirect(&area);
    const HRGN cover = CreateRectRgn(0, 0, 0, 0);
    const HRGN shape = CreateRectRgn(0, 0, 0, 0);
    bool exposed = true;
    if (remaining && cover && shape) {
        unsigned checked = 0;
        for (HWND front = first_cover; front && checked < 256;
             front = GetWindow(front, GW_HWNDPREV), ++checked) {
            if (!IsWindowVisible(front) || IsIconic(front)) continue;
            const LONG_PTR flags = GetWindowLongPtrW(front, GWL_EXSTYLE);
            if (flags & (WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOREDIRECTIONBITMAP)) continue;
            RECT front_area{}, overlap{};
            if (!client_area_on_screen(front, front_area) || !IntersectRect(&overlap, &area, &front_area)) continue;
            cloaked = 0;
            if (SUCCEEDED(DwmGetWindowAttribute(front, DWMWA_CLOAKED, &cloaked, sizeof(cloaked))) && cloaked != 0) continue;
            if (!SetRectRgn(cover, overlap.left, overlap.top, overlap.right, overlap.bottom)) continue;
            const int window_shape = GetWindowRgn(front, shape);
            if (window_shape == NULLREGION) continue;
            if (window_shape != ERROR) {
                RECT front_bounds{};
                if (!GetWindowRect(front, &front_bounds) ||
                    OffsetRgn(shape, front_bounds.left, front_bounds.top) == ERROR ||
                    CombineRgn(cover, cover, shape, RGN_AND) == ERROR) continue;
            }
            if (CombineRgn(remaining, remaining, cover, RGN_DIFF) == NULLREGION) {
                exposed = false;
                break;
            }
        }
    }
    if (shape) DeleteObject(shape);
    if (cover) DeleteObject(cover);
    if (remaining) DeleteObject(remaining);
    return exposed;
}

std::string upscale_backend_name(ActiveUpscalerBackend b) {
    switch (b) {
        case ActiveUpscalerBackend::IntelXeSS: return "Intel XeSS";
        case ActiveUpscalerBackend::BuiltInFsr1: return "DX12 HLSL FSR 1.0 (EASU+RCAS)";
        default: return "Native";
    }
}

std::string upscale_mode_name(UpscaleMode m) {
    switch (m) {
        case UpscaleMode::Native: return "native";
        case UpscaleMode::UltraQuality: return "ultra_quality";
        case UpscaleMode::Quality: return "quality";
        case UpscaleMode::Balanced: return "balanced";
        case UpscaleMode::Performance: return "performance";
        case UpscaleMode::AutoDrs: return "auto_drs";
        case UpscaleMode::Fsr1: return "fsr1";
    }
    return "native";
}

UpscaleMode parse_upscale_mode(const std::string& s) {
    if (s == "ultra_quality" || s == "xess_ultra_quality") return UpscaleMode::UltraQuality;
    if (s == "quality" || s == "xess_quality") return UpscaleMode::Quality;
    if (s == "balanced" || s == "xess_balanced") return UpscaleMode::Balanced;
    if (s == "performance" || s == "xess_performance") return UpscaleMode::Performance;
    if (s == "auto_drs" || s == "auto" || s == "drs") return UpscaleMode::AutoDrs;
    if (s == "fsr1" || s == "fsr") return UpscaleMode::Fsr1;
    return UpscaleMode::Native;
}

} // namespace

EngineSession::~EngineSession() {
    shutdown();
}

double EngineSession::monotonic_now() const {
    using clock = std::chrono::steady_clock;
    return std::chrono::duration<double>(clock::now().time_since_epoch()).count() - start_monotonic_;
}

std::string EngineSession::last_error() const {
    std::lock_guard<std::mutex> lk(error_mutex_);
    return last_error_;
}

void EngineSession::set_last_error(std::string err) {
    std::lock_guard<std::mutex> lk(error_mutex_);
    last_error_ = std::move(err);
}

void EngineSession::emit_event(const std::string& slot, nlohmann::json args) {
    nlohmann::json ev{{"slot", slot}, {"args", std::move(args)}};
    bool notify_hwnd = false;
    {
        std::lock_guard<std::mutex> lk(event_mutex_);
        const bool was_empty = outgoing_events_.empty();
        if (outgoing_events_.size() > 2048) outgoing_events_.pop_front();
        outgoing_events_.push_back(ev.dump(-1, ' ', false, nlohmann::json::error_handler_t::replace));
        notify_hwnd = was_empty && !headless_mode_ && notify_hwnd_ != 0;
    }
    if (notify_hwnd) {
        HWND hwnd = reinterpret_cast<HWND>(static_cast<uintptr_t>(notify_hwnd_));
        if (IsWindow(hwnd)) {
            PostMessageW(hwnd, static_cast<UINT>(notify_msg_id_), 0, 0);
        }
    }
}

WubaijiDx12Status EngineSession::poll_event(char* out_buf, size_t out_buf_size, size_t* out_written) {
    std::lock_guard<std::mutex> lk(event_mutex_);
    if (outgoing_events_.empty()) {
        if (out_written) *out_written = 0;
        if (out_buf && out_buf_size > 0) out_buf[0] = '\0';
        return WUBAIJI_DX12_OK;
    }
    const std::string& front = outgoing_events_.front();
    const size_t needed = front.size() + 1;
    if (out_written) *out_written = needed;
    if (!out_buf || out_buf_size < needed) {
        return WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL;
    }
    std::memcpy(out_buf, front.data(), front.size());
    out_buf[front.size()] = '\0';
    outgoing_events_.pop_front();
    return WUBAIJI_DX12_OK;
}

std::vector<std::string> EngineSession::drain_events() {
    std::lock_guard<std::mutex> lk(event_mutex_);
    std::vector<std::string> out;
    out.reserve(outgoing_events_.size());
    while (!outgoing_events_.empty()) {
        out.push_back(std::move(outgoing_events_.front()));
        outgoing_events_.pop_front();
    }
    return out;
}

void EngineSession::wake_render_loop() {
    wake_cv_.notify_one();
}

bool EngineSession::refresh_preview_monitor(HWND viewport) {
    MONITORINFO info{};
    info.cbSize = sizeof(info);
    const HMONITOR monitor = MonitorFromWindow(viewport, MONITOR_DEFAULTTONEAREST);
    if (!monitor || !GetMonitorInfoW(monitor, &info)) return false;
    if (preview_monitor_ == monitor && EqualRect(&info.rcMonitor, &preview_desktop_)) return false;
    preview_monitor_ = monitor;
    preview_desktop_ = info.rcMonitor;
    return true;
}

bool EngineSession::update_preview_extent() {
    // physical_w_/h_ are already in device pixels. Preserve aspect when a project caps its preview.
    const double scale = std::min({1.0, double(quality_.limit_width) / physical_w_,
                                        double(quality_.limit_height) / physical_h_});
    const glm::uvec2 size(std::max(1u, uint32_t(std::round(physical_w_ * scale))),
                          std::max(1u, uint32_t(std::round(physical_h_ * scale))));
    if (size == preview_output_) return false;
    preview_output_ = size;
    return true;
}

bool EngineSession::initialize(const WubaijiDx12CreateParams& params, std::string& out_error) {
    shutdown();
    create_params_ = params;
    notify_hwnd_ = params.notify_hwnd ? params.notify_hwnd : params.hwnd;
    notify_msg_id_ = params.notify_msg_id ? params.notify_msg_id : WUBAIJI_WM_DX12_EVENT;
    resource_root_ = params.resource_root_utf8 ? params.resource_root_utf8 : "";
    xess_dll_dir_ = params.xess_dll_dir_utf8 ? params.xess_dll_dir_utf8 : "";
    fsr_dll_dir_ = params.fsr_dll_dir_utf8 ? params.fsr_dll_dir_utf8 : "";
    physical_w_ = std::max(1u, params.width);
    physical_h_ = std::max(1u, params.height);
    dpi_scale_ = params.dpi_scale > 0.1f ? params.dpi_scale : 1.0f;
    headless_mode_ = (params.hwnd == 0) || ((params.flags & WUBAIJI_CREATE_HEADLESS) != 0);
    env_.hdr_preview = (params.flags & WUBAIJI_CREATE_HDR_SWAPCHAIN) != 0;
    const bool prefer_warp = (params.flags & WUBAIJI_CREATE_PREFER_WARP) != 0;
    const bool debug_layer = (params.flags & WUBAIJI_CREATE_DEBUG_LAYER) != 0;
    wchar_t imguizmo_setting[2]{};
    gizmo_.enable_imguizmo(!headless_mode_ &&
        GetEnvironmentVariableW(L"QASCADE_DX12_IMGUIZMO", imguizmo_setting, 2) == 1 && imguizmo_setting[0] == L'1');
    start_monotonic_ = std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
    fps_window_start_ = 0.0;

    HWND hwnd = headless_mode_ ? nullptr : reinterpret_cast<HWND>(static_cast<uintptr_t>(params.hwnd));
    preview_monitor_ = nullptr;
    preview_output_ = {physical_w_, physical_h_};
    queued_viewport_resize_.reset();
    pending_resize_ = false;
    update_preview_extent();
    if (hwnd) refresh_preview_monitor(hwnd);
    if (!renderer_.initialize(hwnd, preview_output_.x, preview_output_.y, prefer_warp,
                              debug_layer, xess_dll_dir_, out_error, resource_root_,
                              env_.hdr_preview, fsr_dll_dir_)) {
        std::lock_guard<std::mutex> lk(error_mutex_);
        last_error_ = out_error;
        return false;
    }

    /* Tune initial target refresh rate & default XeSS-SR mode for Intel Arc B390 2.8K 120Hz OLED */
    quality_.limit_fps = renderer_.device().gpu_profile().target_refresh_hz;
    if (renderer_.device().gpu_profile().prefer_xess_when_available && !renderer_.device().gpu_profile().is_warp) {
        quality_.upscale_mode = renderer_.frame_gen().config().upscale_mode;
        renderer_.upscaler().set_mode(quality_.upscale_mode);
    }
    device_recovery_attempts_ = 0;
    last_look_ = sample_workspace_look(env_, env_.cloud_cover, 0.0);

    emit_event("ready", nlohmann::json::array());
    emit_event("capabilities", nlohmann::json::array({build_capabilities_json_locked().dump()}));

    if (!headless_mode_) {
        stop_requested_.store(false);
        running_.store(true);
        render_thread_ = std::thread(&EngineSession::render_thread_main, this);
    }
    return true;
}

void EngineSession::shutdown() {
    stop_requested_.store(true);
    {
        std::lock_guard lk(programme_visual_mutex_);
        programme_visual_worker_.request_stop();
        programme_visual_pending_.reset();
    }
    programme_visual_wake_.notify_all();
    if (programme_visual_worker_.joinable()) programme_visual_worker_.join();
    wake_render_loop();
    if (render_thread_.joinable()) {
        render_thread_.join();
    }
    running_.store(false);
    std::lock_guard<std::mutex> lk(state_mutex_);
    {
        std::lock_guard qlk(queue_mutex_);
        // A new initialize must not consume the previous document's configure or queued reads.
        pending_commands_.clear();
        pending_dmx_.clear();
        pending_programme_clock_.reset();
        pending_operator_read_.reset();
        pending_snapshot_.reset();
    }
    {
        std::lock_guard elk(event_mutex_);
        outgoing_events_.clear();
    }
    active_token_.clear();
    renderer_.shutdown();
    clear_point_layout_models_locked();
    if (point_layout_job_.valid()) point_layout_job_.wait();
    point_layout_job_ = {};
    point_layout_asset_cache_ = {};
    rig_.clear();
    models_.clear();
    scene_assets_.clear();
    virtual_fill_points_.clear();
    programme_visual_.reset();
    simulation_.clear();
}

bool EngineSession::resize(uint32_t physical_w, uint32_t physical_h, float dpi_scale) {
    /* Minimized window (0x0) protection: ignore safely without touching DXGI swapchain */
    if (physical_w == 0 || physical_h == 0) return true;
    if (headless_mode_) {
        std::lock_guard<std::mutex> lk(state_mutex_);
        physical_w_ = std::max(1u, physical_w);
        physical_h_ = std::max(1u, physical_h);
        update_preview_extent();
        if (dpi_scale > 0.1f) dpi_scale_ = dpi_scale;
        if (offline_.active.load(std::memory_order_acquire)) return true;
        std::string err;
        const bool ok = renderer_.resize(preview_output_.x, preview_output_.y, env_.hdr_preview, err);
        pending_resize_ = false;
        scene_dirty_ = true;
        if (!ok) {
            std::lock_guard<std::mutex> elk(error_mutex_);
            last_error_ = err;
        }
        return ok;
    }
    {
        std::lock_guard<std::mutex> qlk(queue_mutex_);
        queued_viewport_resize_ = ViewportResize{physical_w, physical_h, dpi_scale};
    }
    wake_render_loop();
    return true;
}

void EngineSession::set_visible(bool visible) {
    {
        std::lock_guard<std::mutex> qlk(queue_mutex_);
        visible_ = visible;
        if (visible) scene_dirty_ = true;
    }
    wake_render_loop();
}

WubaijiDx12Status EngineSession::push_dmx_frame(
    const std::string& token,
    int64_t tick,
    int64_t sequence,
    double seconds,
    double authored_seconds,
    bool has_authored,
    bool playing,
    const uint8_t* bytes,
    size_t len) {
    const bool ordered = ordered_final_token(token);
    if (ordered && (headless_mode_ || offline_.active.load(std::memory_order_acquire)))
        return WUBAIJI_DX12_ERR_STATE;
    /* Atomic lock-free check before staging raw binary DMX during offline export */
    if (offline_.active.load(std::memory_order_acquire)) {
        std::lock_guard<std::mutex> lk(state_mutex_);
        if (offline_.active.load(std::memory_order_acquire)) {
            if (bytes && len > 0) offline_.staged_dmx_bytes.assign(bytes, bytes + len);
            else offline_.staged_dmx_bytes.clear();
            offline_.has_staged_dmx = true;
            return WUBAIJI_DX12_OK;
        }
    }
    PendingDmx frame{token, tick, sequence, seconds, authored_seconds, has_authored, playing};
    if (bytes && len > 0) frame.bytes.assign(bytes, bytes + len);
    if (headless_mode_) {
        std::lock_guard<std::mutex> lk(state_mutex_);
        flush_pending_locked();
        apply_dmx_locked(frame);
        return WUBAIJI_DX12_OK;
    }
    frame.received_seconds = monotonic_now();
    {
        std::lock_guard<std::mutex> qlk(queue_mutex_);
        if (ordered != ordered_dmx_.enabled()) return WUBAIJI_DX12_ERR_STATE;
        if (ordered) {
            if (!running_.load() || stop_requested_.load() || offline_.active.load())
                return WUBAIJI_DX12_ERR_STATE;
            const auto status = ordered_dmx_.offer(std::move(frame));
            if (status == WUBAIJI_DX12_OK) wake_render_loop();
            return status;
        }
        if (!pending_dmx_.empty() && pending_dmx_.back().token == token && !pending_dmx_.back().playing) {
            pending_dmx_.pop_back();
        }
        if (pending_dmx_.size() == kMaxPendingDmx) {
            pending_dmx_.pop_front();
            skipped_pending_dmx_.fetch_add(1, std::memory_order_relaxed);
        }
        pending_dmx_.push_back(std::move(frame));
        scene_dirty_ = true;
    }
    wake_render_loop();
    return WUBAIJI_DX12_OK;
}

WubaijiDx12Status EngineSession::push_dmx_universes(
    const std::string& token,
    const WubaijiDmxFrameMeta& meta,
    const WubaijiDmxUniverseFrame* universes,
    uint32_t universe_count) {
    const bool playing = (meta.flags & WUBAIJI_DMX_FLAG_PLAYING) != 0;
    const bool has_authored = (meta.flags & WUBAIJI_DMX_FLAG_HAS_AUTHORED_SECONDS) != 0;
    const bool is_cut = (meta.flags & WUBAIJI_DMX_FLAG_IS_CUT) != 0;
    const bool is_hold = (meta.flags & WUBAIJI_DMX_FLAG_HOLD_WATERMARK) != 0;

    if (is_cut) {
        std::lock_guard<std::mutex> lk(state_mutex_);
        preview_cut_ = true;
    }

    if (is_hold || universe_count == 0) {
        return push_dmx_frame(token, meta.tick, meta.sequence, meta.seconds,
                              meta.authored_seconds, has_authored, playing, nullptr, 0);
    }

    std::vector<uint8_t> packed;
    {
        std::lock_guard<std::mutex> lk(state_mutex_);
        if (headless_mode_) {
            flush_pending_locked();
        }
        const bool token_matches = token.empty() || active_token_.empty() || token == active_token_;
        if (!rig_.domain.empty()) {
            const size_t expected_bytes = rig_.domain.size() * WUBAIJI_DMX_UNIVERSE_SLOTS;
            if (last_packed_dmx_.size() == expected_bytes) {
                packed = last_packed_dmx_;
            } else {
                packed.assign(expected_bytes, 0u);
            }
            pack_dmx_universes_into(rig_.domain, universes, universe_count, packed);
            if (token_matches) {
                last_packed_dmx_ = packed;
            }
        } else {
            pack_dmx_universes_into(rig_.domain, universes, universe_count, packed);
        }
    }
    return push_dmx_frame(token, meta.tick, meta.sequence, meta.seconds,
                          meta.authored_seconds, has_authored, playing,
                          packed.data(), packed.size());
}

void EngineSession::configure_ordered_dmx(std::string token, size_t bytes) {
    std::lock_guard qlk(queue_mutex_);
    if (!bytes && !ordered_dmx_.enabled()) return;
    pending_dmx_.clear();
    ordered_dmx_.configure(std::move(token), bytes);
}

bool EngineSession::apply_ordered_dmx_for_render(uint64_t& epoch) {
    if (!ordered_dmx_.enabled()) return false;
    std::optional<PendingDmx> next;
    {
        std::lock_guard qlk(queue_mutex_);
        if (ordered_dmx_.failed()) return false;
        next = ordered_dmx_.begin_for_render();
        if (!ordered_dmx_.inflight()) return false;
        epoch = ordered_dmx_.epoch();
    }
    if (next) apply_dmx_locked(*next);
    return true;
}

void EngineSession::apply_dmx_locked(const PendingDmx& dmx) {
    if (!dmx.token.empty() && !active_token_.empty() && dmx.token != active_token_) {
        return;
    }
    const double show_time = dmx.has_authored ? dmx.authored_seconds : dmx.seconds;
    const double jump = show_time - authored_seconds_;
    const auto fg_mode = renderer_.frame_gen().config().fg_mode;
    if (fg_mode != FrameGenMode::Off && (fg_mode != FrameGenMode::Auto120Hz || renderer_.frame_gen().is_fg_active())) {
        preview_cut_ |= info_playing_ != dmx.playing || jump < -0.001 || jump > 0.125;
        if (!dmx.bytes.empty()) {
            if (preview_previous_dmx_.size() == dmx.bytes.size()) {
                const bool control_cut = !std::equal(dmx.bytes.begin(), dmx.bytes.end(), preview_previous_dmx_.begin(),
                    [](uint8_t current, uint8_t previous) {
                        return std::abs(static_cast<int>(current) - static_cast<int>(previous)) < 64;
                    });
                preview_cut_ |= control_cut;
            }
            preview_previous_dmx_.assign(dmx.bytes.begin(), dmx.bytes.end());
        }
    } else {
        preview_previous_dmx_.clear();
    }
    if (!dmx.bytes.empty()) {
        if (!rig_.domain.empty() &&
            dmx.bytes.size() == rig_.domain.size() * WUBAIJI_DMX_UNIVERSE_SLOTS &&
            last_packed_dmx_.size() != dmx.bytes.size()) {
            last_packed_dmx_ = dmx.bytes;
        }
        rig_.decode_targets(dmx.bytes.data(), dmx.bytes.size());
        if (!headless_mode_ && !offline_.active.load(std::memory_order_acquire)) {
            preview_control_input_ = ControlInputIdentity{
                dmx.sequence, dmx.tick, dmx.bytes.size(),
                !rig_.domain.empty() && dmx.bytes.size() == rig_.domain.size() * kControlUniverseBytes,
            };
        }
        const double received = dmx.received_seconds > 0.0 ? dmx.received_seconds : monotonic_now();
        const double elapsed = last_water_control_seconds_ >= 0.0 && info_playing_ && dmx.playing
            ? std::max(0.0, received - last_water_control_seconds_) : 0.0;
        // Sparse playback packets can legitimately advance the show by more than 125 ms.
        const bool seek = has_authored_seconds_ && dmx.has_authored && (jump < -0.001 || jump > elapsed + 0.125);
        if (seek || dmx.seconds < info_seconds_ - 0.001) simulation_.reset_timed_playback();
        last_water_control_seconds_ = std::max(last_water_control_seconds_, received);
        if (!headless_mode_ && !cad_.is_cad()) {
            simulation_.observe_timed_controls(rig_, last_water_control_seconds_);
        }
    }
    info_tick_ = dmx.tick;
    info_control_sequence_ = dmx.sequence;
    info_seconds_ = dmx.seconds;
    authored_seconds_ = show_time;
    has_authored_seconds_ = dmx.has_authored;
    info_playing_ = dmx.playing;
    ++applied_dmx_frames_;
    scene_dirty_ = true;
    emit_event("ack", nlohmann::json::array({active_token_, dmx.sequence}));
}

void EngineSession::flush_pending_locked(SnapshotRequest* snapshot) {
    std::deque<PendingCommand> cmds;
    std::deque<PendingDmx> frames;
    std::optional<ProgrammeClock> clock;
    {
        std::lock_guard<std::mutex> qlk(queue_mutex_);
        if (!pending_commands_.empty()) {
            cmds.swap(pending_commands_);
        }
        frames.swap(pending_dmx_);
        clock.swap(pending_programme_clock_);
        if (snapshot) snapshot->swap(pending_snapshot_);
    }
    while (!cmds.empty()) {
        auto cmd = std::move(cmds.front());
        cmds.pop_front();
        const bool heavy_io = !headless_mode_ && (cmd.method == "configure" || cmd.method == "setSceneAssets");
        if (heavy_io) {
            pin_current_thread_e_cores(renderer_.device().cpu_caps(), L"QascadeDX12AssetIO");
        }
        try {
            process_command_locked(cmd.method, cmd.arg);
        } catch (const std::exception& error) {
            throw std::runtime_error(cmd.method + ": " + error.what());
        }
        if (heavy_io) {
            pin_current_thread_p_cores(renderer_.device().cpu_caps(), L"QascadeDX12Render");
        }
        scene_dirty_ = true;
    }
    if (clock && has_programme_visual_locked() &&
        clock->matches(active_token_, programme_visual_->programme(), programme_visual_->revision())) {
        programme_clock_ = *clock;
        scene_dirty_ = true;
    }
    if (ordered_dmx_.enabled()) return;
    const auto latest = std::find_if(frames.rbegin(), frames.rend(), [&](const PendingDmx& frame) {
        return frame.token.empty() || active_token_.empty() || frame.token == active_token_;
    });
    if (latest == frames.rend()) return;
    const double source_end = latest->seconds;
    const double receive_end = latest->received_seconds;
    const auto& latest_token = latest->token;
    for (auto& dmx : frames) {
        const double age = source_end - dmx.seconds;
        if (dmx.token == latest_token && dmx.playing && std::isfinite(age) && age >= 0.0 && age < 0.4) {
            dmx.received_seconds = std::min(dmx.received_seconds, receive_end - age);
        }
        apply_dmx_locked(dmx);
    }
}

bool EngineSession::invoke_json(const std::string& method, std::string args_json, std::string& out_error) {
    if (method == "setProgrammeVisualSources") return queue_programme_visual(std::move(args_json), out_error);
    const bool point_layout = method == "setPointLayoutModels";
    const auto reject_point_layout = [&](const char* error) {
        std::string clear_error;
        invoke_json("setPointLayoutModels", "{}", clear_error);
        out_error = error;
        return false;
    };
    if (point_layout && args_json.size() > kMaxPointLayoutWireBytes) {
        return reject_point_layout("Point layout model payload exceeds 72 MiB");
    }
    nlohmann::json parsed = nullptr;
    if (!args_json.empty()) {
        try {
            parsed = nlohmann::json::parse(args_json);
        } catch (const std::exception& ex) {
            out_error = std::string("Invalid JSON for ") + method + ": " + ex.what();
            return false;
        }
    }
    if (point_layout && point_layout_row_limit_exceeded(parsed)) {
        return reject_point_layout("Point layout model payload exceeds 65536 rows");
    }
    if (method == "operatorRead3d") {
        if (!parsed.is_object() || args_json.size() > 1024) {
            out_error = "Operator read requires an active windowed DX12 session and a bounded request";
            return false;
        }
        {
            // The UI owns at most one outstanding read. Supersede a retired read that has not started.
            std::lock_guard<std::mutex> qlk(queue_mutex_);
            if (stop_requested_.load() || !running_.load() || headless_mode_) {
                out_error = "Operator read requires an active windowed DX12 session";
                return false;
            }
            pending_operator_read_ = std::move(parsed);
        }
        wake_render_loop();
        return true;
    }
    if (headless_mode_) {
        std::lock_guard<std::mutex> lk(state_mutex_);
        try {
            flush_pending_locked();
            process_command_locked(method, parsed);
        } catch (const std::exception& error) {
            out_error = method + ": " + error.what();
            std::lock_guard<std::mutex> elk(error_mutex_);
            last_error_ = out_error;
            return false;
        }
        if (method != "operatorHitTest") scene_dirty_ = true;
        return true;
    }
    if (!running_.load()) {
        out_error = last_error();
        return false;
    }
    {
        std::lock_guard<std::mutex> qlk(queue_mutex_);
        pending_commands_.push_back({method, std::move(parsed)});
        if (method != "operatorHitTest") scene_dirty_ = true;
    }
    wake_render_loop();
    return true;
}

bool EngineSession::queue_programme_visual(std::string document, std::string& out_error) {
    if (headless_mode_ || document.empty() || document.size() > ProgrammeVisualSourcesV2::max_wire_bytes) {
        out_error = "Programme visual preview request exceeds its input contract";
        return false;
    }
    try {
        std::lock_guard lk(programme_visual_mutex_);
        if (stop_requested_.load() || !running_.load()) {
            out_error = "Programme visual preview session is closed";
            return false;
        }
        if (!programme_visual_worker_.joinable()) {
            programme_visual_worker_ = std::jthread([this](std::stop_token stop) { prepare_programme_visual(stop); });
        }
        programme_visual_pending_ = std::move(document);
    } catch (const std::exception& error) {
        out_error = error.what();
        return false;
    }
    programme_visual_wake_.notify_one();
    return true;
}

void EngineSession::prepare_programme_visual(std::stop_token stop) {
    SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_BELOW_NORMAL);
    for (;;) {
        std::string document;
        {
            std::unique_lock lk(programme_visual_mutex_);
            if (!programme_visual_wake_.wait(lk, stop, [this] { return programme_visual_pending_.has_value(); }) ||
                stop.stop_requested()) {
                return;
            }
            document.swap(*programme_visual_pending_);
            programme_visual_pending_.reset();
        }
        auto receipt = publish_programme_visual(document, stop);
        if (stop.stop_requested()) return;
        emit_event("programmeVisualSourcesReady", nlohmann::json::array({std::move(receipt)}));
    }
}

nlohmann::json EngineSession::publish_programme_visual(const std::string& document, std::stop_token stop) {
    using Json = nlohmann::json;
    Json receipt{{"state", "failed"}};
    try {
        if (document.empty() || document.size() > ProgrammeVisualSourcesV2::max_wire_bytes) {
            throw std::invalid_argument("Programme visual input exceeds the wire budget");
        }
        const auto json = Json::parse(document, [&](int depth, Json::parse_event_t, Json&) {
            if (stop.stop_requested()) throw std::invalid_argument("Programme visual publication cancelled");
            if (depth > 32) throw std::invalid_argument("Programme visual JSON exceeds nesting limit");
            return true;
        });
        for (const char* key : {"token", "programmeId"}) {
            const auto value = json.find(key);
            if (value != json.end() && value->is_string() && value->get_ref<const std::string&>().size() <= 128) {
                receipt[key] = *value;
            }
        }
        if (json.contains("revision") && json["revision"].is_number_integer()) receipt["revision"] = json["revision"];
        auto prepared = ProgrammeVisualSourcesV2::parse(json, stop);
        {
            std::lock_guard lk(state_mutex_);
            if (stop.stop_requested() || prepared->token() != active_token_) {
                throw std::invalid_argument("Programme visual snapshot belongs to another scene");
            }
            if (programme_visual_ && programme_visual_->token() == prepared->token() &&
                programme_visual_->revision() >= prepared->revision()) {
                throw std::invalid_argument("Programme visual revision is stale");
            }
            if (headless_mode_ && offline_.native_interpolation && prepared->has_renderables()) {
                throw std::invalid_argument("Programme visual sources require exact offline frames");
            }
            // The retired source is destroyed on the publishing thread after this lock is dropped.
            programme_visual_.swap(prepared);
            {
                std::lock_guard queue_lock(queue_mutex_);
                programme_clock_scope_ = {};
                pending_programme_clock_.reset();
                if (programme_visual_->has_renderables()) {
                    const auto& token = programme_visual_->token();
                    const auto& programme = programme_visual_->programme();
                    std::copy(token.begin(), token.end(), programme_clock_scope_.token.begin());
                    std::copy(programme.begin(), programme.end(), programme_clock_scope_.programme.begin());
                    programme_clock_scope_.revision = programme_visual_->revision();
                }
            }
            offline_.visual_ready = false;
            preview_cut_ = true;
            scene_dirty_ = true;
        }
        wake_render_loop();
        receipt["state"] = "ready";
    } catch (const std::exception& error) {
        receipt["error"] = error.what();
    }
    return receipt;
}

bool EngineSession::has_programme_visual_locked() const {
    return programme_visual_ && programme_visual_->has_renderables() && programme_visual_->token() == active_token_;
}

WubaijiDx12Status EngineSession::publish_programme_clock(std::string_view token, std::string_view programme,
                                                         uint64_t revision, int64_t position_us, bool playing) {
    if (token.empty() || token.size() > 128 || programme.empty() || programme.size() > 128 ||
        revision == 0 || position_us < 0 || position_us > 86'400'000'000LL) {
        return WUBAIJI_DX12_ERR_INVALID_ARG;
    }
    if (headless_mode_ || offline_.active.load() || !running_.load() || stop_requested_.load()) {
        return WUBAIJI_DX12_ERR_STATE;
    }
    ProgrammeClock clock;
    std::copy(token.begin(), token.end(), clock.token.begin());
    std::copy(programme.begin(), programme.end(), clock.programme.begin());
    clock.revision = revision;
    clock.position_us = position_us;
    clock.playing = playing;
    {
        std::lock_guard lk(queue_mutex_);
        if (!programme_clock_scope_.matches(token, programme, revision)) return WUBAIJI_DX12_ERR_STATE;
        pending_programme_clock_ = clock;
        scene_dirty_ = true;
    }
    wake_render_loop();
    return WUBAIJI_DX12_OK;
}

bool EngineSession::uses_programme_clock_locked() const {
    return programme_visual_ && !headless_mode_ && !offline_.active.load() &&
           programme_clock_.matches(active_token_, programme_visual_->programme(), programme_visual_->revision());
}

double EngineSession::programme_show_seconds_locked(double authored_seconds) const {
    return uses_programme_clock_locked() ? programme_clock_.position_us / 1'000'000.0 : authored_seconds;
}

namespace {

glm::vec3 parse_visual_vec3(const nlohmann::json& arr, const glm::vec3& def) {
    if (!arr.is_array() || arr.size() != 3) return def;
    return glm::vec3(arr[0].get<float>(), arr[1].get<float>(), arr[2].get<float>());
}

glm::vec3 parse_hex_chroma(const nlohmann::json& val) {
    if (!val.is_string()) return glm::vec3(0.0f);
    const std::string& s = val.get_ref<const std::string&>();
    if (s.size() != 7 || s[0] != '#') return glm::vec3(0.0f);
    auto hex_byte = [&](size_t off) -> float {
        unsigned v = 0;
        for (size_t i = 0; i < 2; ++i) {
            const char c = s[off + i];
            v <<= 4u;
            if (c >= '0' && c <= '9') v |= static_cast<unsigned>(c - '0');
            else if (c >= 'a' && c <= 'f') v |= static_cast<unsigned>(10 + c - 'a');
            else if (c >= 'A' && c <= 'F') v |= static_cast<unsigned>(10 + c - 'A');
        }
        return std::pow(static_cast<float>(v) / 255.0f, 2.2f);
    };
    return glm::vec3(hex_byte(1), hex_byte(3), hex_byte(5));
}

glm::mat4 build_visual_matrix(const glm::vec3& pos, const glm::vec3& rot_deg, float scale) {
    glm::mat4 m = glm::translate(glm::mat4(1.0f), pos);
    m = glm::rotate(m, glm::radians(rot_deg.y), glm::vec3(0.0f, 1.0f, 0.0f));
    m = glm::rotate(m, glm::radians(rot_deg.x), glm::vec3(1.0f, 0.0f, 0.0f));
    m = glm::rotate(m, glm::radians(rot_deg.z), glm::vec3(0.0f, 0.0f, 1.0f));
    return glm::scale(m, glm::vec3(std::clamp(scale, 0.0001f, 10000.0f)));
}

void parse_video_texture_payload(const nlohmann::json& obj, VideoTexturePayload& out_tex) {
    if (obj.contains("local_path") && obj["local_path"].is_string()) {
        const auto& s = obj["local_path"].get_ref<const std::string&>();
        if (!s.empty()) out_tex.video_path = s;
    } else if (obj.contains("video_path") && obj["video_path"].is_string()) {
        const auto& s = obj["video_path"].get_ref<const std::string&>();
        if (!s.empty()) out_tex.video_path = s;
    }
    if (obj.contains("loop") && obj["loop"].is_boolean()) out_tex.loop = obj["loop"].get<bool>();
    if (obj.contains("clip_start_sec") && obj["clip_start_sec"].is_number()) {
        out_tex.clip_start_sec = std::max(0.0, obj["clip_start_sec"].get<double>());
    }
    if (obj.contains("playback_rate") && obj["playback_rate"].is_number()) {
        out_tex.playback_rate = std::clamp(obj["playback_rate"].get<double>(), 0.05, 16.0);
    }
    if (obj.contains("video_clips") && obj["video_clips"].is_array()) {
        out_tex.clips.clear();
        for (const auto& c : obj["video_clips"]) {
            if (!c.is_object()) continue;
            VideoClipRef ref;
            ref.clip_id = c.value("clip_id", std::string{});
            ref.asset_id = c.value("asset_id", std::string{});
            ref.start_us = c.value("start_us", int64_t{0});
            ref.duration_us = c.value("duration_us", int64_t{0});
            ref.sha256 = c.value("sha256", std::string{});
            ref.project_key = c.value("project_key", std::string{});
            ref.local_path = c.value("local_path", std::string{});
            out_tex.clips.push_back(std::move(ref));
        }
    }
    if (obj.contains("rgba_b64") && obj["rgba_b64"].is_string() &&
        obj.contains("width") && obj.contains("height")) {
        const uint32_t w = std::clamp(obj["width"].get<uint32_t>(), 1u, 4096u);
        const uint32_t h = std::clamp(obj["height"].get<uint32_t>(), 1u, 4096u);
        auto bytes = base64_decode(obj["rgba_b64"].get_ref<const std::string&>());
        if (bytes.size() == static_cast<size_t>(w) * h * 4u) {
            out_tex.width = w;
            out_tex.height = h;
            out_tex.rgba8 = std::move(bytes);
            out_tex.dirty = true;
            return;
        }
    }
    if (obj.contains("solid_rgba") && obj["solid_rgba"].is_array() && obj["solid_rgba"].size() == 4) {
        const uint8_t r = static_cast<uint8_t>(std::clamp(obj["solid_rgba"][0].get<int>(), 0, 255));
        const uint8_t g = static_cast<uint8_t>(std::clamp(obj["solid_rgba"][1].get<int>(), 0, 255));
        const uint8_t b = static_cast<uint8_t>(std::clamp(obj["solid_rgba"][2].get<int>(), 0, 255));
        const uint8_t a = static_cast<uint8_t>(std::clamp(obj["solid_rgba"][3].get<int>(), 0, 255));
        out_tex.width = 4;
        out_tex.height = 4;
        out_tex.rgba8.resize(64);
        for (size_t i = 0; i < 16; ++i) {
            out_tex.rgba8[i * 4 + 0] = r;
            out_tex.rgba8[i * 4 + 1] = g;
            out_tex.rgba8[i * 4 + 2] = b;
            out_tex.rgba8[i * 4 + 3] = a;
        }
        out_tex.dirty = true;
    }
}

} // namespace

float EngineSession::active_stage_y_locked() const {
    if (!env_.water_enabled) {
        float pool_y = env_.water_y;
        if (scene_assets_.has_water_surface(&pool_y)) return pool_y;
    }
    return env_.water_y;
}

WubaijiDx12Status EngineSession::push_spatial_poses(const WubaijiSpatialPose* poses, uint32_t count) {
    std::lock_guard<std::mutex> lk(state_mutex_);
    bool any_changed = false;
    for (auto& f : rig_.fixtures) {
        if (f.has_spatial_override) {
            f.has_spatial_override = false;
            f.pose_dirty = true;
            any_changed = true;
        }
    }
    if (poses && count > 0u) {
        for (uint32_t i = 0; i < count; ++i) {
            const auto& p = poses[i];
            if (p.fixture_index >= rig_.fixtures.size()) continue;
            if (!std::isfinite(p.x) || !std::isfinite(p.y) || !std::isfinite(p.z) || !std::isfinite(p.yaw_rad)) continue;
            auto& f = rig_.fixtures[p.fixture_index];
            f.has_spatial_override = true;
            f.spatial_anchor = glm::vec3(p.x, p.y, p.z);
            f.spatial_yaw_rad = p.yaw_rad;
            f.pose_dirty = true;
            any_changed = true;
        }
    }
    if (any_changed) {
        models_.update_poses(rig_, screensaver_, false);
        scene_dirty_ = true;
        wake_render_loop();
    }
    return WUBAIJI_DX12_OK;
}

WubaijiDx12Status EngineSession::push_input(const WubaijiViewportInput& input) {
    switch (input.kind) {
        case WUBAIJI_INPUT_POINTER_MOVE:
        case WUBAIJI_INPUT_POINTER_DOWN:
        case WUBAIJI_INPUT_POINTER_UP:
        case WUBAIJI_INPUT_POINTER_CANCEL:
            if (!std::isfinite(input.x) || !std::isfinite(input.y)) return WUBAIJI_DX12_ERR_INVALID_ARG;
            on_pointer(static_cast<int32_t>(input.kind), input.x, input.y,
                       input.button_or_pressed, input.buttons_or_repeat, input.modifiers);
            return WUBAIJI_DX12_OK;
        case WUBAIJI_INPUT_WHEEL:
            if (!std::isfinite(input.x) || !std::isfinite(input.y) || !std::isfinite(input.delta_y)) {
                return WUBAIJI_DX12_ERR_INVALID_ARG;
            }
            on_wheel(input.x, input.y, input.delta_y, input.modifiers);
            return WUBAIJI_DX12_OK;
        case WUBAIJI_INPUT_KEY:
            if (!input.text_or_key_utf8) return WUBAIJI_DX12_ERR_INVALID_ARG;
            on_key(input.button_or_pressed != 0, input.text_or_key_utf8, input.modifiers, input.buttons_or_repeat != 0);
            return WUBAIJI_DX12_OK;
        case WUBAIJI_INPUT_DROP:
            if (!input.text_or_key_utf8 || !std::isfinite(input.x) || !std::isfinite(input.y)) {
                return WUBAIJI_DX12_ERR_INVALID_ARG;
            }
            on_drop(input.x, input.y, input.text_or_key_utf8);
            return WUBAIJI_DX12_OK;
        case WUBAIJI_INPUT_FOCUS:
            on_focus(input.button_or_pressed != 0);
            return WUBAIJI_DX12_OK;
        default:
            return WUBAIJI_DX12_ERR_INVALID_ARG;
    }
}

void EngineSession::apply_visual_objects_locked(const nlohmann::json& arg, const VisualSceneData* previous) {
    const auto& source = previous ? *previous : visual_scene_;
    if (arg.contains("clear_ghost_token") && arg["clear_ghost_token"].is_string()) {
        const auto tok = arg["clear_ghost_token"].get<std::string>();
        if (tok.empty() || tok == library_ghost_token_) {
            library_ghost_target_.reset();
            component_ghost_kind_.clear();
            drag_ghost_lines_.clear();
        }
    }
    if (arg.contains("video_projectors") && arg["video_projectors"].is_array()) {
        std::unordered_map<std::string, uint32_t> prev_proj_tex_ids;
        for (const auto& existing : source.projectors) {
            if (existing.texture.gpu_tex_id != 0) {
                prev_proj_tex_ids.emplace(existing.id, existing.texture.gpu_tex_id);
            }
        }
        visual_scene_.projectors.clear();
        for (const auto& row : arg["video_projectors"]) {
            if (!row.is_object()) continue;
            VideoProjectorRenderable pr;
            pr.id = row.value("id", std::string("proj"));
            pr.position = parse_visual_vec3(row.value("position", nlohmann::json::array()), {0.0f, 2.0f, 10.0f});
            pr.rotation_deg = parse_visual_vec3(row.value("rotation_deg", nlohmann::json::array()), {0.0f, 0.0f, 0.0f});
            pr.aspect = std::clamp(row.value("aspect", 16.0f / 9.0f), 0.25f, 4.0f);
            pr.params.throw_ratio = std::clamp(row.value("throw_ratio", 0.0f), 0.0f, 10.0f);
            if (row.contains("fov_deg")) {
                pr.fov_deg = std::clamp(row.value("fov_deg", 45.0f), 5.0f, 150.0f);
            } else if (pr.params.throw_ratio >= 0.2f) {
                const float fov_h = 2.0f * std::atan(0.5f / pr.params.throw_ratio);
                const float fov_v = 2.0f * std::atan(std::tan(0.5f * fov_h) / pr.aspect);
                pr.fov_deg = std::clamp(glm::degrees(fov_v), 5.0f, 150.0f);
            } else {
                pr.fov_deg = 45.0f;
            }
            pr.fov_deg = std::clamp(pr.fov_deg, 5.0f, 150.0f);
            pr.throw_distance = std::clamp(row.value("throw_distance", 40.0f), 0.5f, 1000.0f);
            pr.show_frustum = row.value("show_frustum", true);
            pr.params.lens_shift_h = std::clamp(row.value("lens_shift_h", 0.0f), -1.0f, 1.0f);
            pr.params.lens_shift_v = std::clamp(row.value("lens_shift_v", 0.0f), -1.0f, 1.0f);
            pr.params.lumens = std::clamp(row.value("lumens", 25000.0f), 100.0f, 200000.0f);
            pr.params.focus_distance = std::clamp(row.value("focus_distance", 12.0f), 0.5f, 500.0f);
            pr.params.defocus_blur = std::clamp(row.value("defocus_blur", 0.0f), 0.0f, 1.0f);
            pr.params.beam_haze = std::clamp(row.value("beam_haze", 0.35f), 0.0f, 2.0f);
            pr.params.soft_edge_gamma = std::clamp(row.value("soft_edge_gamma", 2.2f), 0.5f, 4.0f);
            if (row.contains("warp_corners") && row["warp_corners"].is_array() && row["warp_corners"].size() == 8) {
                for (size_t k = 0; k < 8; ++k) {
                    if (row["warp_corners"][k].is_number()) {
                        pr.params.warp_corners[k] = std::clamp(row["warp_corners"][k].get<float>(), -2.0f, 2.0f);
                    }
                }
            }
            pr.params.world_to_clip = compute_projector_world_to_clip(
                pr.position, pr.rotation_deg, pr.fov_deg, pr.aspect, 0.2f, pr.throw_distance,
                pr.params.lens_shift_h, pr.params.lens_shift_v);
            pr.params.edge_width_uv = std::clamp(row.value("soft_edge", 0.02f), 0.0f, 0.5f);
            pr.params.soft_edge_l = std::clamp(row.value("soft_edge_l", pr.params.edge_width_uv), 0.0f, 0.5f);
            pr.params.soft_edge_r = std::clamp(row.value("soft_edge_r", pr.params.edge_width_uv), 0.0f, 0.5f);
            pr.params.soft_edge_t = std::clamp(row.value("soft_edge_t", pr.params.edge_width_uv), 0.0f, 0.5f);
            pr.params.soft_edge_b = std::clamp(row.value("soft_edge_b", pr.params.edge_width_uv), 0.0f, 0.5f);
            pr.params.waterscreen_mask = row.value("waterscreen_mask", false);
            pr.params.mask_edge = std::clamp(row.value("mask_edge", 0.08f), 0.0f, 0.6f);
            pr.params.keystone_h = std::clamp(row.value("keystone_h", 0.0f), -0.65f, 0.65f);
            pr.params.keystone_v = std::clamp(row.value("keystone_v", 0.0f), -0.65f, 0.65f);
            pr.params.depth_bias = std::clamp(row.value("depth_bias", 0.0003f), 0.0f, 0.002f);
            pr.params.brightness = std::clamp(row.value("brightness", 1.0f), 0.0f, 100.0f);
            pr.params.allow_waterscreen = row.value("receive_waterscreen", true);
            pr.params.allow_models = row.value("receive_models", true);
            pr.params.allow_ground = row.contains("receive_ground")
                ? row.value("receive_ground", true)
                : !pr.params.waterscreen_mask;
            pr.params.alpha_key = row.value("alpha_key", false);
            if (row.contains("chroma_key")) pr.params.chroma_key_linear = parse_hex_chroma(row["chroma_key"]);
            pr.params.chroma_tolerance = (row.contains("chroma_key") && !row["chroma_key"].is_null())
                ? std::clamp(row.value("chroma_tolerance", 0.12f), 0.0f, 1.0f) : 0.0f;
            pr.params.water_reflection = row.value("water_reflection", false);
            parse_video_texture_payload(row, pr.texture);
            if (row.contains("video_frame") && row["video_frame"].is_object()) {
                parse_video_texture_payload(row["video_frame"], pr.texture);
            }
            if (!pr.texture.rgba8.empty()) {
                if (auto prev_it = prev_proj_tex_ids.find(pr.id); prev_it != prev_proj_tex_ids.end()) {
                    pr.texture.gpu_tex_id = prev_it->second;
                    prev_proj_tex_ids.erase(prev_it);
                }
            }
            const bool has_media = !pr.texture.rgba8.empty() || !pr.texture.video_path.empty() || !pr.texture.clips.empty();
            pr.params.ready = row.value("ready", has_media);
            visual_scene_.projectors.push_back(std::move(pr));
        }
    }
    if (arg.contains("video_walls") && arg["video_walls"].is_array()) {
        struct PrevWallGpu {
            uint32_t tex_id = 0;
            uint32_t mesh_id = 0;
            float width_m = 0.0f;
            float height_m = 0.0f;
        };
        std::unordered_map<std::string, PrevWallGpu> prev_walls;
        for (const auto& existing : source.walls) {
            if (existing.texture.gpu_tex_id != 0 || existing.gpu_mesh_id != 0) {
                prev_walls.emplace(existing.id, PrevWallGpu{
                    existing.texture.gpu_tex_id, existing.gpu_mesh_id, existing.width_m, existing.height_m});
            }
        }
        visual_scene_.walls.clear();
        for (const auto& row : arg["video_walls"]) {
            if (!row.is_object()) continue;
            VideoWallRenderable wall;
            wall.id = row.value("id", std::string("wall"));
            const glm::vec3 pos = parse_visual_vec3(row.value("position", nlohmann::json::array()), {0.0f, 3.0f, 0.0f});
            const glm::vec3 rot = parse_visual_vec3(row.value("rotation_deg", nlohmann::json::array()), {0.0f, 0.0f, 0.0f});
            const float scale = row.value("scale", 1.0f);
            wall.position = pos;
            wall.rotation_deg = rot;
            wall.scale = scale;
            wall.world_matrix = build_visual_matrix(pos, rot, scale);
            wall.width_m = std::clamp(row.value("width_m", 8.0f), 0.2f, 200.0f);
            wall.height_m = std::clamp(row.value("height_m", 4.5f), 0.2f, 200.0f);
            wall.pixel_pitch_mm = std::clamp(row.value("pixel_pitch_mm", 20.0f), 1.0f, 200.0f);
            wall.hole_ratio = std::clamp(row.value("hole_ratio", 0.45f), 0.05f, 0.90f);
            wall.brightness = std::clamp(row.value("brightness", 1.5f), 0.0f, 100.0f);
            wall.alpha_mask = row.value("alpha_mask", true);
            if (row.contains("chroma_key")) wall.chroma_key_linear = parse_hex_chroma(row["chroma_key"]);
            wall.chroma_tolerance = (row.contains("chroma_key") && !row["chroma_key"].is_null())
                ? std::clamp(row.value("chroma_tolerance", 0.12f), 0.0f, 1.0f) : 0.0f;
            wall.water_reflection = row.value("water_reflection", false);
            build_commercial_led_wall_pbr(wall.width_m, wall.height_m, wall.vertices, wall.indices);
            parse_video_texture_payload(row, wall.texture);
            if (row.contains("video_frame") && row["video_frame"].is_object()) {
                parse_video_texture_payload(row["video_frame"], wall.texture);
            }
            if (auto prev_it = prev_walls.find(wall.id); prev_it != prev_walls.end()) {
                if (!wall.texture.rgba8.empty() && prev_it->second.tex_id != 0) {
                    wall.texture.gpu_tex_id = prev_it->second.tex_id;
                }
                if (prev_it->second.mesh_id != 0 &&
                    prev_it->second.width_m == wall.width_m &&
                    prev_it->second.height_m == wall.height_m) {
                    wall.gpu_mesh_id = prev_it->second.mesh_id;
                }
                prev_walls.erase(prev_it);
            }
            visual_scene_.walls.push_back(std::move(wall));
        }
    }
    if (arg.contains("firework_points") && arg["firework_points"].is_array()) {
        direct_firework_points_.clear();
        bool has_locators = false;
        for (const auto& row : arg["firework_points"]) {
            if (!row.is_object()) continue;
            if (!row.contains("from") && (row.contains("position") || row.contains("id"))) {
                if (!has_locators) { visual_scene_.firework_locators.clear(); has_locators = true; }
                FireworkLocatorRenderable fl;
                fl.id = row.value("id", std::string("fw_") + std::to_string(visual_scene_.firework_locators.size()));
                fl.position = parse_visual_vec3(row.value("position", nlohmann::json::array()), {0.0f, 0.0f, 0.0f});
                fl.rotation_deg = parse_visual_vec3(row.value("rotation_deg", nlohmann::json::array()), {0.0f, 0.0f, 0.0f});
                fl.apex_height_m = std::clamp(row.value("apex_height_m",
                    row.value("burst_height_m", row.value("height_m", 24.0f))), 2.0f, 200.0f);
                fl.elevation_deg = std::clamp(row.value("elevation_deg", 85.0f), 0.0f, 90.0f);
                fl.spread_deg = std::clamp(row.value("spread_deg", 35.0f), 0.0f, 180.0f);
                if (row.contains("color") && row["color"].is_array()) fl.color = parse_visual_vec3(row["color"], fl.color);
                visual_scene_.firework_locators.push_back(std::move(fl));
                continue;
            }
            const glm::vec3 p0 = parse_visual_vec3(row.value("from", nlohmann::json::array()), {0.0f, 0.0f, 0.0f});
            const glm::vec3 p1 = parse_visual_vec3(row.value("to", nlohmann::json::array()), p0);
            const glm::vec3 rgb = parse_visual_vec3(row.value("emission", nlohmann::json::array()), {1.0f, 1.0f, 1.0f});
            const float diameter = std::max(0.005f, row.value("diameter", 0.08f));
            const float alpha = std::clamp(row.value("alpha", 1.0f), 0.0f, 1.0f);
            const float refl = row.value("water_reflection", false) ? 1.0f : 0.0f;
            const float bloom = std::clamp(row.value("bloom", 1.15f), 0.0f, 4.0f);
            direct_firework_points_.push_back({glm::vec4(p1, diameter), glm::vec4(p0, alpha), glm::vec4(rgb, refl), glm::vec4(1.0f, bloom, 0.0f, 0.0f)});
        }
    }
    if (arg.contains("firework_locators") && arg["firework_locators"].is_array()) {
        visual_scene_.firework_locators.clear();
        for (const auto& row : arg["firework_locators"]) {
            if (!row.is_object()) continue;
            FireworkLocatorRenderable fl;
            fl.id = row.value("id", std::string("fw_") + std::to_string(visual_scene_.firework_locators.size()));
            fl.position = parse_visual_vec3(row.value("position", nlohmann::json::array()), {0.0f, 0.0f, 0.0f});
            fl.rotation_deg = parse_visual_vec3(row.value("rotation_deg", nlohmann::json::array()), {0.0f, 0.0f, 0.0f});
            fl.apex_height_m = std::clamp(row.value("apex_height_m",
                row.value("burst_height_m", row.value("height_m", 24.0f))), 2.0f, 200.0f);
            fl.elevation_deg = std::clamp(row.value("elevation_deg", 85.0f), 0.0f, 90.0f);
            fl.spread_deg = std::clamp(row.value("spread_deg", 35.0f), 0.0f, 180.0f);
            if (row.contains("color") && row["color"].is_array()) fl.color = parse_visual_vec3(row["color"], fl.color);
            visual_scene_.firework_locators.push_back(std::move(fl));
        }
    }
    if (arg.contains("laser_points") && arg["laser_points"].is_array()) {
        direct_laser_segments_.clear();
        direct_laser_fans_.clear();
        direct_laser_apertures_.clear();
        direct_laser_surface_rays_.clear();
        // A supplied empty list clears locators as well as the transient preview.
        if (arg["laser_points"].empty()) visual_scene_.laser_locators.clear();
        bool has_locators = false;
        for (const auto& row : arg["laser_points"]) {
            if (!row.is_object()) continue;
            if (!row.contains("from") && (row.contains("position") || row.contains("id"))) {
                if (!has_locators) { visual_scene_.laser_locators.clear(); has_locators = true; }
                LaserLocatorRenderable ll;
                ll.id = row.value("id", std::string("laser_") + std::to_string(visual_scene_.laser_locators.size()));
                ll.position = parse_visual_vec3(row.value("position", nlohmann::json::array()), {0.0f, 2.0f, 0.0f});
                ll.rotation_deg = parse_visual_vec3(row.value("rotation_deg", nlohmann::json::array()), {0.0f, 0.0f, 0.0f});
                ll.scan_angle_deg = std::clamp(row.value("scan_angle_deg", 45.0f), 5.0f, 150.0f);
                ll.range_m = std::clamp(row.value("range_m", 28.0f), 2.0f, 200.0f);
                ll.test_pattern = row.value("test_pattern", false);
                if (row.contains("color") && row["color"].is_array()) ll.color = parse_visual_vec3(row["color"], ll.color);
                visual_scene_.laser_locators.push_back(std::move(ll));
                continue;
            }
            const glm::vec3 p0 = parse_visual_vec3(row.value("from", nlohmann::json::array()), {0.0f, 0.0f, 0.0f});
            const glm::vec3 p1 = parse_visual_vec3(row.value("to", nlohmann::json::array()), p0);
            const glm::vec3 rgb0 = parse_visual_vec3(row.value("emission", nlohmann::json::array()), {1.0f, 1.0f, 1.0f});
            const bool has_c1 = row.contains("color_end") && row["color_end"].is_array();
            const glm::vec3 rgb1 = has_c1 ? parse_visual_vec3(row["color_end"], rgb0) : rgb0;
            const float raw_diam = row.contains("diameter") ? row.value("diameter", 0.08f) : row.value("beam_thickness", 0.08f);
            const float diameter = std::max(0.005f, raw_diam);
            const float alpha = std::clamp(row.value("alpha", 1.0f), 0.0f, 1.0f);
            const bool water_refl = row.value("water_reflection", false);
            const float refl = water_refl ? 1.0f : 0.0f;
            const float div_mrad = std::clamp(row.value("beam_divergence_mrad", 1.5f), 0.05f, 50.0f);
            const float ap_flare = std::clamp(row.value("aperture_flare", 0.75f), 0.0f, 10.0f);
            const bool surf_proj = row.value("surface_project", false);
            direct_laser_segments_.push_back({
                glm::vec4(p1, diameter), glm::vec4(p0, alpha),
                glm::vec4(rgb0, refl), glm::vec4(rgb1, has_c1 ? 1.0f : 0.0f)});
            if (row.contains("origin") && row["origin"].is_array()) {
                const glm::vec3 origin = parse_visual_vec3(row["origin"], p0);
                if (ap_flare > 0.01f && direct_laser_apertures_.size() < 256u) {
                    bool seen = false;
                    for (const auto& ap : direct_laser_apertures_) {
                        if (glm::length(ap.origin - origin) < 0.05f) { seen = true; break; }
                    }
                    if (!seen) {
                        direct_laser_apertures_.push_back({origin, rgb0 * ap_flare, 0.24f, alpha, water_refl});
                    }
                }
                const float haze = std::clamp(row.contains("haze_density") ? row.value("haze_density", 0.28f) : row.value("beam_haze", 0.28f), 0.0f, 5.0f);
                if (haze > 0.001f && glm::length(glm::cross(p0 - origin, p1 - origin)) > 1e-4f) {
                    LaserFanInstance lf{};
                    lf.origin = origin;
                    lf.p0 = p0;
                    lf.p1 = p1;
                    lf.color = rgb0;
                    lf.color_end = rgb1;
                    lf.has_color_end = has_c1;
                    lf.beam_haze = haze;
                    lf.alpha = alpha;
                    lf.water_reflection = water_refl;
                    lf.surface_project = surf_proj;
                    lf.beam_divergence_mrad = div_mrad;
                    lf.aperture_flare = ap_flare;
                    direct_laser_fans_.push_back(lf);
                    if (surf_proj && direct_laser_surface_rays_.size() < 2048u) {
                        direct_laser_surface_rays_.push_back({
                            origin, p0, p1, rgb0, rgb1, has_c1, diameter, div_mrad * 0.001f, alpha});
                    }
                }
            }
        }
    }
    if (arg.contains("laser_locators") && arg["laser_locators"].is_array()) {
        visual_scene_.laser_locators.clear();
        for (const auto& row : arg["laser_locators"]) {
            if (!row.is_object()) continue;
            LaserLocatorRenderable ll;
            ll.id = row.value("id", std::string("laser_") + std::to_string(visual_scene_.laser_locators.size()));
            ll.position = parse_visual_vec3(row.value("position", nlohmann::json::array()), {0.0f, 2.0f, 0.0f});
            ll.rotation_deg = parse_visual_vec3(row.value("rotation_deg", nlohmann::json::array()), {0.0f, 0.0f, 0.0f});
            ll.scan_angle_deg = std::clamp(row.value("scan_angle_deg", 45.0f), 5.0f, 150.0f);
            ll.range_m = std::clamp(row.value("range_m", 28.0f), 2.0f, 200.0f);
            ll.test_pattern = row.value("test_pattern", false);
            if (row.contains("color") && row["color"].is_array()) ll.color = parse_visual_vec3(row["color"], ll.color);
            visual_scene_.laser_locators.push_back(std::move(ll));
        }
    }
    if (arg.contains("drone_locators") && arg["drone_locators"].is_array()) {
        visual_scene_.drone_locators.clear();
        for (const auto& row : arg["drone_locators"]) {
            if (!row.is_object()) continue;
            DroneLocatorRenderable dl;
            dl.id = row.value("id", std::string("drone_") + std::to_string(visual_scene_.drone_locators.size()));
            dl.position = parse_visual_vec3(row.value("position", nlohmann::json::array()), {0.0f, 0.0f, 0.0f});
            dl.rotation_deg = parse_visual_vec3(row.value("rotation_deg", nlohmann::json::array()), {0.0f, 0.0f, 0.0f});
            dl.box_size = parse_visual_vec3(row.value("box_size", nlohmann::json::array()), {16.0f, 18.0f, 16.0f});
            dl.count = std::clamp(row.value("count", 64u), 1u, 10000u);
            visual_scene_.drone_locators.push_back(std::move(dl));
        }
    }
    if (arg.contains("fill_lights") && arg["fill_lights"].is_object()) {
        replace_virtual_fill_points(arg["fill_lights"], active_token_, virtual_fill_points_);
    }
    reconcile_scene_selection_locked();
}

void EngineSession::reconcile_scene_selection_locked() {
    const auto exists = [&](const VisualObjectRef& ref) {
        glm::vec3 pos{}, rot{};
        return get_visual_object_pose_locked(ref.role, ref.id, pos, rot);
    };
    const auto viewable = [&](const std::string& id) {
        return scene_assets_.find_interactive(id) != nullptr;
    };
    if (modal_transform_.active &&
        ((modal_transform_.asset_mode && !viewable(modal_transform_.asset_id)) ||
         (modal_transform_.visual_mode && !exists(modal_transform_.visual_ref)))) {
        cancel_modal_transform_locked();
    }
    if (!gizmo_.selected_asset().empty() && !viewable(gizmo_.selected_asset())) {
        cancel_transform_gizmo_locked();
        gizmo_.set_selected_asset("");
        emit_event("sceneAssetSelected", nlohmann::json::array({active_token_, ""}));
    }
    if (!hovered_visual_object_.empty() && !exists(hovered_visual_object_)) hovered_visual_object_ = {};
    // A box/circle preview is transient. Recompute on the next pointer sample.
    preview_selected_visuals_.clear();
    if (selected_visual_object_.empty()) return;
    glm::vec3 pos{}, rot{};
    if (get_visual_object_pose_locked(selected_visual_object_.role, selected_visual_object_.id, pos, rot)) {
        gizmo_.update_selected_visual_pose(pos, rot);
        return;
    }
    cancel_transform_gizmo_locked();
    selected_visual_object_ = {};
    gizmo_.clear_selected_visual();
    emit_event("visualObjectSelected", nlohmann::json::array({active_token_, "", ""}));
}

void EngineSession::populate_visual_inputs_locked(double look_t, bool is_cad, FrameRenderInput& fin) {
    if (is_cad) return;
    fin.orbit_preview = active_token_ == "orbit";
    visual_drone_scratch_.clear();
    visual_drone_airframe_scratch_.clear();
    visual_firework_scratch_.clear();
    visual_firework_smoke_scratch_.clear();
    visual_firework_flash_scratch_.clear();
    visual_laser_scratch_.clear();
    visual_laser_ap_scratch_.clear();
    visual_laser_surf_scratch_.clear();
    visual_scene_.laser_fans.clear();
    const double show_t = programme_show_seconds_locked(look_t);
    fin.video_show_seconds = show_t;
    if (has_programme_visual_locked()) {
        programme_visual_->sample(show_t);
        const auto drones = programme_visual_->drone_points();
        visual_drone_scratch_.reserve(drones.size());
        for (const auto& d : drones) {
            visual_drone_scratch_.push_back({
                d.head_size,
                glm::vec4(0.0f, 0.0f, 0.0f, d.tail_alpha.w),
                glm::vec4(d.color_style.x, d.color_style.y, d.color_style.z, 5.0f)});
        }
        const auto da = programme_visual_->drone_airframes();
        visual_drone_airframe_scratch_.insert(visual_drone_airframe_scratch_.end(), da.begin(), da.end());
        const auto fw = programme_visual_->firework_points();
        visual_firework_scratch_.insert(visual_firework_scratch_.end(), fw.begin(), fw.end());
        const auto fs = programme_visual_->firework_smoke();
        visual_firework_smoke_scratch_.insert(visual_firework_smoke_scratch_.end(), fs.begin(), fs.end());
        const auto ff = programme_visual_->firework_flash_lights();
        visual_firework_flash_scratch_.insert(visual_firework_flash_scratch_.end(), ff.begin(), ff.end());
        const auto ls = programme_visual_->laser_segments();
        visual_laser_scratch_.insert(visual_laser_scratch_.end(), ls.begin(), ls.end());
        const auto lf = programme_visual_->laser_fans();
        visual_scene_.laser_fans.insert(visual_scene_.laser_fans.end(), lf.begin(), lf.end());
        const auto la = programme_visual_->laser_apertures();
        visual_laser_ap_scratch_.insert(visual_laser_ap_scratch_.end(), la.begin(), la.end());
        const auto lr = programme_visual_->laser_surface_rays();
        visual_laser_surf_scratch_.insert(visual_laser_surf_scratch_.end(), lr.begin(), lr.end());
    }
    visual_firework_scratch_.insert(
        visual_firework_scratch_.end(), direct_firework_points_.begin(), direct_firework_points_.end());
    visual_laser_scratch_.insert(
        visual_laser_scratch_.end(), direct_laser_segments_.begin(), direct_laser_segments_.end());
    visual_scene_.laser_fans.insert(
        visual_scene_.laser_fans.end(), direct_laser_fans_.begin(), direct_laser_fans_.end());
    visual_laser_ap_scratch_.insert(
        visual_laser_ap_scratch_.end(), direct_laser_apertures_.begin(), direct_laser_apertures_.end());
    visual_laser_surf_scratch_.insert(
        visual_laser_surf_scratch_.end(), direct_laser_surface_rays_.begin(), direct_laser_surface_rays_.end());

    // Live Laser Test Pattern calibration fan/grid preview
    if (categories_.lasers) {
        for (const auto& loc : visual_scene_.laser_locators) {
            if (!loc.test_pattern) continue;
            glm::mat4 m = build_visual_matrix(loc.position, loc.rotation_deg, 1.0f);
            const glm::vec3 right = glm::normalize(glm::vec3(m[0]));
            const glm::vec3 up = glm::normalize(glm::vec3(m[1]));
            const glm::vec3 fwd = glm::normalize(-glm::vec3(m[2]));
            const float half_rad = glm::radians(std::clamp(loc.scan_angle_deg, 5.0f, 150.0f) * 0.5f);
            const float r = std::clamp(loc.range_m, 4.0f, 120.0f);
            const float span = std::tan(half_rad) * r;
            const glm::vec3 end_c = loc.position + fwd * r;
            const glm::vec3 left_pt = end_c - right * span;
            const glm::vec3 right_pt = end_c + right * span;
            const glm::vec3 top_pt = end_c + up * (span * 0.65f);
            const glm::vec3 bot_pt = end_c - up * (span * 0.65f);
            const glm::vec3 c_cyan(0.05f, 1.25f, 1.55f);
            const glm::vec3 c_mag(1.45f, 0.18f, 1.15f);
            const glm::vec3 c_lime(0.25f, 1.55f, 0.45f);
            visual_laser_ap_scratch_.push_back({loc.position, c_lime, 0.28f, 1.0f, false});
            const std::array<std::tuple<glm::vec3, glm::vec3, glm::vec3, glm::vec3>, 4> rays{{
                {left_pt, right_pt, c_cyan, c_mag},
                {bot_pt, top_pt, c_lime, c_cyan},
                {left_pt + up * (span * 0.45f), right_pt - up * (span * 0.45f), c_mag, c_lime},
                {left_pt - up * (span * 0.45f), right_pt + up * (span * 0.45f), c_lime, c_mag},
            }};
            for (const auto& [pa, pb, ca, cb] : rays) {
                visual_laser_scratch_.push_back({glm::vec4(pb, 0.09f), glm::vec4(pa, 0.95f), glm::vec4(ca, 0.0f), glm::vec4(cb, 1.0f)});
                LaserFanInstance lf{};
                lf.origin = loc.position;
                lf.p0 = pa;
                lf.p1 = pb;
                lf.color = ca;
                lf.color_end = cb;
                lf.has_color_end = true;
                lf.beam_haze = 0.45f;
                lf.alpha = 0.92f;
                visual_scene_.laser_fans.push_back(lf);
            }
        }
    }

    // Live Firework Inspector Preview Bursts (single live shell burst on triggerFireworkPreview!)
    if (categories_.fireworks && !live_firework_previews_.empty()) {
        const double now_s = monotonic_now();
        std::erase_if(live_firework_previews_, [&](const LiveFireworkPreview& fp) {
            return (now_s - fp.start_s) > 3.2;
        });
        for (const auto& fp : live_firework_previews_) {
            const float age = static_cast<float>(std::max(0.0, now_s - fp.start_s));
            const float lift_t = 0.55f;
            if (age < lift_t) {
                const float u = age / lift_t;
                const glm::vec3 cur = fp.origin + fp.dir * (fp.apex_m * (1.0f - (1.0f - u) * (1.0f - u)));
                const glm::vec3 tail = fp.origin + fp.dir * (fp.apex_m * std::max(0.0f, (1.0f - (1.0f - std::max(0.0f, u - 0.18f)) * (1.0f - std::max(0.0f, u - 0.18f)))));
                visual_firework_scratch_.push_back({glm::vec4(cur, 0.24f), glm::vec4(tail, 1.0f), glm::vec4(fp.color * 3.0f, 1.0f), glm::vec4(1.0f, 1.8f, 0.0f, 0.0f)});
            } else {
                const float bt = age - lift_t;
                const float life = std::clamp(bt / 2.2f, 0.0f, 1.0f);
                const float fade = std::pow(1.0f - life, 0.72f);
                const glm::vec3 center = fp.origin + fp.dir * fp.apex_m;
                constexpr int kStars = 96;
                for (int i = 0; i < kStars; ++i) {
                    const float u = (static_cast<float>(i) + 0.5f) / static_cast<float>(kStars);
                    const float cz = -1.0f + 2.0f * u;
                    const float sz = std::sqrt(std::max(0.0f, 1.0f - cz * cz));
                    const float phi = 2.3999632f * static_cast<float>(i);
                    const glm::vec3 dir(sz * std::cos(phi), cz, sz * std::sin(phi));
                    const float spd = 11.0f * (0.85f + 0.25f * std::sin(static_cast<float>(i) * 1.7f));
                    const float drag = (1.0f - std::exp(-0.75f * bt)) / 0.75f;
                    const float drag_prev = (1.0f - std::exp(-0.75f * std::max(0.0f, bt - 0.14f))) / 0.75f;
                    const glm::vec3 head = center + dir * (spd * drag) + glm::vec3(0.0f, -3.2f * bt * bt, 0.0f);
                    const glm::vec3 tail = center + dir * (spd * drag_prev) + glm::vec3(0.0f, -3.2f * std::max(0.0f, bt - 0.14f) * std::max(0.0f, bt - 0.14f), 0.0f);
                    visual_firework_scratch_.push_back({glm::vec4(head, 0.22f), glm::vec4(tail, fade), glm::vec4(fp.color * (3.2f * fade), 1.0f), glm::vec4(1.0f, 1.5f, 0.0f, 0.0f)});
                }
            }
        }
    }

    if (categories_.drones) {
        fin.drone_led_points = visual_drone_scratch_;
        fin.drone_airframes = visual_drone_airframe_scratch_;
    }
    if (categories_.fireworks) {
        fin.firework_points = visual_firework_scratch_;
        fin.firework_smoke = visual_firework_smoke_scratch_;
        fin.firework_flash_lights = visual_firework_flash_scratch_;
    }
    if (categories_.lasers) {
        fin.laser_segments = visual_laser_scratch_;
        fin.laser_apertures = visual_laser_ap_scratch_;
        fin.laser_surface_rays = visual_laser_surf_scratch_;
    } else {
        visual_scene_.laser_fans.clear();
    }
    fin.visual_scene = (!visual_scene_.projectors.empty() || !visual_scene_.walls.empty() ||
                        !visual_scene_.laser_fans.empty() || !visual_scene_.laser_locators.empty() ||
                        !visual_scene_.firework_locators.empty() || !visual_scene_.drone_locators.empty())
        ? &visual_scene_ : nullptr;
}

VisualObjectRef EngineSession::pick_visual_object_locked(float x, float y, float cw, float ch, bool ortho) const {
    const float aspect = cw / std::max(1.0f, ch);
    const glm::mat4 vp = navigator_.state.projection_matrix(aspect, ortho) * navigator_.state.view_matrix();
    const glm::vec2 cursor(x, y);
    float best_d = 22.0f;
    VisualObjectRef best{};

    auto test_point = [&](const std::string& role, const std::string& id, const glm::vec3& wp, float hit_r) {
        const glm::vec4 clip = vp * glm::vec4(wp, 1.0f);
        if (clip.w <= 1e-4f) return;
        const glm::vec3 ndc = glm::vec3(clip) / clip.w;
        if (ndc.z < 0.0f || ndc.z > 1.0f) return;
        const glm::vec2 sc((ndc.x + 1.0f) * 0.5f * cw, (1.0f - ndc.y) * 0.5f * ch);
        const float d = glm::length(cursor - sc);
        if (d <= hit_r && d < best_d) {
            best_d = d;
            best = {role, id};
        }
    };

    if (categories_.projectors) {
        for (const auto& p : visual_scene_.projectors) {
            test_point("video-projector", p.id, p.position, 22.0f);
        }
        for (const auto& w : visual_scene_.walls) {
            test_point("video-wall", w.id, w.position, 28.0f);
            // Also ray-box test against wall plane for easy clicking anywhere on the LED wall
            const Ray ray = unproject_cursor_ray(x, y, cw, ch, navigator_.state.view_matrix(),
                                                 navigator_.state.projection_matrix(aspect, ortho));
            const glm::mat4 inv_w = glm::inverse(w.world_matrix);
            const glm::vec3 ro = glm::vec3(inv_w * glm::vec4(ray.origin, 1.0f));
            const glm::vec3 rd = glm::vec3(inv_w * glm::vec4(ray.direction, 0.0f));
            if (std::abs(rd.z) > 1e-5f) {
                const float t = -ro.z / rd.z;
                if (t > 0.0f) {
                    const glm::vec3 hit = ro + rd * t;
                    if (std::abs(hit.x) <= w.width_m * 0.5f && std::abs(hit.y) <= w.height_m * 0.5f) {
                        if (10.0f < best_d) { best_d = 10.0f; best = {"video-wall", w.id}; }
                    }
                }
            }
        }
    }
    if (categories_.lasers) {
        for (const auto& l : visual_scene_.laser_locators) test_point("laser-point", l.id, l.position, 22.0f);
    }
    if (categories_.fireworks) {
        for (const auto& f : visual_scene_.firework_locators) test_point("firework-point", f.id, f.position + glm::vec3(0.0f, 0.35f, 0.0f), 22.0f);
    }
    if (categories_.drones) {
        for (const auto& d : visual_scene_.drone_locators) test_point("drone-point", d.id, d.position, 24.0f);
    }
    if (categories_.lights) {
        for (const auto& fp : virtual_fill_points_) test_point("fill-light", fp.id, fp.position, 20.0f);
    }
    return best;
}

nlohmann::json EngineSession::hit_test_locked(float x, float y, bool include_asset) const {
    const float cw = static_cast<float>(physical_w_) / dpi_scale_;
    const float ch = static_cast<float>(physical_h_) / dpi_scale_;
    const bool ortho = is_ortho_active_locked();
    const auto ids = categories_.lights
        ? navigator_.pick_fixtures(x, y, x, y, true, cw, ch, ortho, rig_, models_, &isolated_ids_)
        : std::vector<std::string>{};
    const VisualObjectRef visual = ids.empty() ? pick_visual_object_locked(x, y, cw, ch, ortho) : VisualObjectRef{};
    nlohmann::json hit{
        {"ids", ids},
        {"visualObject", visual.empty() ? nlohmann::json(nullptr)
            : nlohmann::json{{"role", visual.role}, {"id", visual.id}}},
        {"local", {x, y}}, {"camera", navigator_.camera_to_json()}, {"moving", navigator_.is_moving()},
    };
    if (ids.empty() && visual.empty() && include_asset) {
        const float aspect = cw / std::max(1.0f, ch);
        const Ray ray = unproject_cursor_ray(x, y, cw, ch, navigator_.state.view_matrix(),
                                             navigator_.state.projection_matrix(aspect, ortho));
        hit["assetId"] = categories_.models ? scene_assets_.pick(ray) : std::string{};
    }
    return hit;
}

void EngineSession::operator_hit_test_locked(const nlohmann::json& arg) {
    const auto request = arg.value("request", uint64_t(0));
    const float x = arg.value("x", -1.0f), y = arg.value("y", -1.0f);
    const float width = static_cast<float>(physical_w_) / dpi_scale_;
    const float height = static_cast<float>(physical_h_) / dpi_scale_;
    const bool viewport_matches = std::abs(arg.value("width", 0.0f) - width) <= 1.0f &&
        std::abs(arg.value("height", 0.0f) - height) <= 1.0f &&
        std::abs(arg.value("dpi", 0.0f) - dpi_scale_) < 0.01f;
    nlohmann::json hit = nullptr;
    if (request && arg.value("token", std::string{}) == active_token_ && viewport_matches &&
        x >= 0.0f && y >= 0.0f && x < width && y < height && !navigator_.is_moving()) {
        hit = hit_test_locked(x, y, true);
    }
    emit_event("operatorPointerTarget", nlohmann::json::array({active_token_, request, std::move(hit)}));
}

bool EngineSession::get_visual_object_pose_locked(const std::string& role, const std::string& id,
                                                  glm::vec3& out_pos, glm::vec3& out_rot_deg) const {
    if (role == "video-projector") {
        for (const auto& p : visual_scene_.projectors) if (p.id == id) { out_pos = p.position; out_rot_deg = p.rotation_deg; return true; }
    } else if (role == "video-wall") {
        for (const auto& w : visual_scene_.walls) if (w.id == id) { out_pos = w.position; out_rot_deg = w.rotation_deg; return true; }
    } else if (role == "laser-point") {
        for (const auto& l : visual_scene_.laser_locators) if (l.id == id) { out_pos = l.position; out_rot_deg = l.rotation_deg; return true; }
    } else if (role == "firework-point") {
        for (const auto& f : visual_scene_.firework_locators) if (f.id == id) { out_pos = f.position; out_rot_deg = f.rotation_deg; return true; }
    } else if (role == "drone-point") {
        for (const auto& d : visual_scene_.drone_locators) if (d.id == id) { out_pos = d.position; out_rot_deg = d.rotation_deg; return true; }
    } else if (role == "fill-light") {
        for (const auto& fp : virtual_fill_points_) if (fp.id == id) { out_pos = fp.position; out_rot_deg = glm::vec3(0.0f); return true; }
    }
    return false;
}

bool EngineSession::apply_visual_object_pose_locked(const std::string& role, const std::string& id,
                                                    const glm::vec3& pos, const glm::vec3& rot_deg) {
    if (role == "video-projector") {
        for (auto& p : visual_scene_.projectors) {
            if (p.id != id) continue;
            p.position = pos;
            p.rotation_deg = rot_deg;
            p.params.world_to_clip = compute_projector_world_to_clip(
                p.position, p.rotation_deg, p.fov_deg, p.aspect, 0.2f, p.throw_distance,
                p.params.lens_shift_h, p.params.lens_shift_v);
            return true;
        }
    } else if (role == "video-wall") {
        for (auto& w : visual_scene_.walls) {
            if (w.id != id) continue;
            w.position = pos;
            w.rotation_deg = rot_deg;
            w.world_matrix = build_visual_matrix(w.position, w.rotation_deg, w.scale);
            return true;
        }
    } else if (role == "laser-point") {
        for (auto& l : visual_scene_.laser_locators) {
            if (l.id != id) continue;
            l.position = pos;
            l.rotation_deg = rot_deg;
            return true;
        }
    } else if (role == "firework-point") {
        for (auto& f : visual_scene_.firework_locators) {
            if (f.id != id) continue;
            f.position = pos;
            f.rotation_deg = rot_deg;
            return true;
        }
    } else if (role == "drone-point") {
        for (auto& d : visual_scene_.drone_locators) {
            if (d.id != id) continue;
            d.position = pos;
            d.rotation_deg = rot_deg;
            return true;
        }
    } else if (role == "fill-light") {
        for (auto& fp : virtual_fill_points_) {
            if (fp.id != id) continue;
            fp.position = pos;
            return true;
        }
    }
    return false;
}

bool EngineSession::get_visual_object_bounds_locked(const std::string& role, const std::string& id, AABB& out_bounds) const {
    glm::vec3 pos{}, rot{};
    if (!get_visual_object_pose_locked(role, id, pos, rot)) return false;
    float half = 2.0f;
    if (role == "video-wall") {
        for (const auto& w : visual_scene_.walls) if (w.id == id) { half = std::max(w.width_m, w.height_m) * 0.6f; break; }
    } else if (role == "drone-point") {
        for (const auto& d : visual_scene_.drone_locators) if (d.id == id) { half = std::max({d.box_size.x, d.box_size.y, d.box_size.z}) * 0.55f; break; }
    }
    out_bounds.min_pt = pos - glm::vec3(half);
    out_bounds.max_pt = pos + glm::vec3(half);
    return true;
}

void EngineSession::clear_live_preselection_locked() {
    preview_selected_ids_.clear();
    preview_selected_visuals_.clear();
    preview_modifier_mode_ = 0;
}

void EngineSession::clear_hover_preview_locked() {
    const bool idle_circle = drag_mode_ == DragMode::None && selection_mode_ == "circle";
    const bool dirty = !hovered_fixture_id_.empty() || !hovered_visual_object_.empty() ||
        (idle_circle && (!preview_selected_ids_.empty() || !preview_selected_visuals_.empty()));
    hovered_fixture_id_.clear();
    hovered_visual_object_ = {};
    if (idle_circle) clear_live_preselection_locked();
    if (dirty) {
        scene_dirty_ = true;
        wake_render_loop();
    }
}

void EngineSession::update_live_preselection_locked(float x, float y, float cw, float ch, bool ortho, uint32_t modifiers) {
    const bool ctrl = (modifiers & kModCtrl) != 0;
    const bool shift = (modifiers & kModShift) != 0;
    preview_modifier_mode_ = ctrl ? 1 : (shift ? 2 : 0);
    preview_selected_ids_.clear();
    preview_selected_visuals_.clear();

    const float aspect = cw / std::max(1.0f, ch);
    const glm::mat4 vp = navigator_.state.projection_matrix(aspect, ortho) * navigator_.state.view_matrix();
    auto project_2d = [&](const glm::vec3& wp, glm::vec2& sc) -> bool {
        const glm::vec4 clip = vp * glm::vec4(wp, 1.0f);
        if (clip.w <= 1e-4f) return false;
        const glm::vec3 ndc = glm::vec3(clip) / clip.w;
        if (ndc.z < 0.0f || ndc.z > 1.0f) return false;
        sc = glm::vec2((ndc.x + 1.0f) * 0.5f * cw, (1.0f - ndc.y) * 0.5f * ch);
        return true;
    };
    auto collect_visuals_in = [&](auto&& inside_fn) {
        auto check = [&](const std::string& role, const std::string& id, const glm::vec3& wp) {
            glm::vec2 sc{};
            if (project_2d(wp, sc) && inside_fn(sc)) preview_selected_visuals_.push_back({role, id});
        };
        if (categories_.projectors) {
            for (const auto& p : visual_scene_.projectors) check("video-projector", p.id, p.position);
            for (const auto& w : visual_scene_.walls) check("video-wall", w.id, w.position);
        }
        if (categories_.lasers) {
            for (const auto& l : visual_scene_.laser_locators) check("laser-point", l.id, l.position);
        }
        if (categories_.fireworks) {
            for (const auto& f : visual_scene_.firework_locators) check("firework-point", f.id, f.position);
        }
        if (categories_.drones) {
            for (const auto& d : visual_scene_.drone_locators) check("drone-point", d.id, d.position);
        }
        if (categories_.lights) {
            for (const auto& fp : virtual_fill_points_) check("fill-light", fp.id, fp.position);
        }
    };

    if (drag_mode_ == DragMode::Select && marquee_.active) {
        const float x0 = marquee_.left;
        const float y0 = marquee_.top;
        const float x1 = marquee_.left + marquee_.width;
        const float y1 = marquee_.top + marquee_.height;
        if (categories_.lights) {
            const auto ids = navigator_.pick_fixtures(x0, y0, x1, y1, false, cw, ch, ortho, rig_, models_, &isolated_ids_);
            for (const auto& id : ids) preview_selected_ids_.insert(id);
        }
        collect_visuals_in([&](const glm::vec2& sc) {
            return sc.x >= x0 && sc.x <= x1 && sc.y >= y0 && sc.y <= y1;
        });
    } else if (drag_mode_ == DragMode::LassoSelect && lasso_select_.active && lasso_select_.points.size() >= 3) {
        if (categories_.lights) {
            const auto ids = navigator_.pick_fixtures_lasso(lasso_select_.points, cw, ch, ortho, rig_, &isolated_ids_, &models_);
            for (const auto& id : ids) preview_selected_ids_.insert(id);
        }
        const auto& poly = lasso_select_.points;
        collect_visuals_in([&](const glm::vec2& sc) {
            bool inside = false;
            for (size_t i = 0, j = poly.size() - 1; i < poly.size(); j = i++) {
                const bool cond = ((poly[i].y > sc.y) != (poly[j].y > sc.y)) &&
                    (sc.x < (poly[j].x - poly[i].x) * (sc.y - poly[i].y) / std::max(1e-5f, poly[j].y - poly[i].y) + poly[i].x);
                if (cond) inside = !inside;
            }
            return inside;
        });
    } else if (selection_mode_ == "circle" && circle_select_.active) {
        if (categories_.lights) {
            const auto ids = navigator_.pick_fixtures_circle(x, y, circle_select_.radius, cw, ch, ortho, rig_, &isolated_ids_, &models_);
            for (const auto& id : ids) preview_selected_ids_.insert(id);
        }
        const float r2 = circle_select_.radius * circle_select_.radius;
        collect_visuals_in([&](const glm::vec2& sc) {
            const glm::vec2 d = sc - glm::vec2(x, y);
            return glm::dot(d, d) <= r2;
        });
    }
}

bool EngineSession::query_control_present_receipts(const nlohmann::json& args, std::string& out_result_json,
                                                   std::string& out_error) const {
    uint64_t after = 0;
    uint64_t limit = 64;
    if ((!args.is_null() && !args.is_object()) || !read_receipt_argument(args, "after", after)
        || !read_receipt_argument(args, "limit", limit) || limit == 0
        || limit > ControlPresentationReceipts<>::max_page_size) {
        out_error = "Invalid controlPresentReceipts cursor or limit";
        return false;
    }
    const auto page = control_present_receipts_.read(after, static_cast<size_t>(limit));
    if (after > page.latest) {
        out_error = "controlPresentReceipts cursor belongs to another or expired session";
        return false;
    }
    auto records = nlohmann::json::array();
    for (const auto& row : page.records) records.push_back(control_presentation_json(row));
    out_result_json = nlohmann::json{
        {"version", 1}, {"state", headless_mode_ ? "headless" : "available"},
        {"displayConfirmation", "not_observed"},
        {"oldest", page.oldest}, {"latest", page.latest}, {"nextCursor", page.next_cursor},
        {"lost", page.lost}, {"records", std::move(records)},
    }.dump();
    return true;
}

bool EngineSession::snapshot_png(
    std::vector<uint8_t>& png, uint32_t& width, uint32_t& height, std::string& out_error) {
    SnapshotPixels frame;
    if (headless_mode_ || offline_.active.load()) {
        std::lock_guard lk(state_mutex_);
        if (!headless_mode_ && !offline_.active.load()) {
            out_error = "Offline snapshot expired";
            return false;
        }
        flush_pending_locked();
        if ((renderer_.total_frames() == 0 || (headless_mode_ && scene_dirty_)) &&
            !render_synchronous_locked(out_error)) return false;
        if (!renderer_.capture_raw_pixels(frame.raw, frame.encoding, frame.width, frame.height)) {
            out_error = "DX12 snapshot readback failed";
            return false;
        }
    } else {
        // A live FLIP_DISCARD buffer is valid only before Present. Ask the rendering
        // thread for a single frame, without holding either lock while waiting.
        auto request = std::make_shared<std::promise<SnapshotPixels>>();
        auto ready = request->get_future();
        {
            std::lock_guard qlk(queue_mutex_);
            if (!visible_ || !running_.load() || stop_requested_.load() || !pending_snapshot_.expired()) {
                out_error = "Windowed snapshot unavailable";
                return false;
            }
            pending_snapshot_ = request;
        }
        wake_render_loop();
        if (ready.wait_for(std::chrono::seconds(1)) != std::future_status::ready) {
            out_error = "Windowed snapshot timed out";
            return false;
        }
        frame = ready.get();
    }
    if (frame.raw.empty()) {
        out_error = "No visible frame for DX12 snapshot";
        return false;
    }
    // PNG encoding runs on the querying thread after releasing the engine locks.
    std::vector<uint8_t> rgba8;
    const uint8_t* ptr = frame.raw.data();
    if (frame.encoding == "float16") {
        convert_rgba16f_to_rgba8_srgb(ptr, frame.width, frame.height, rgba8);
        ptr = rgba8.data();
    }
    if (!encode_png_rgba8(ptr, frame.width, frame.height, png)) {
        out_error = "DX12 snapshot PNG encoding failed";
        return false;
    }
    width = frame.width;
    height = frame.height;
    return true;
}

bool EngineSession::query_json(
    const std::string& method,
    const std::string& args_json,
    std::string& out_result_json,
    std::string& out_error) {
    if (method == "setProgrammeVisualSources") {
        if (!headless_mode_) {
            out_error = "Programme visual preview requires asynchronous invoke";
            return false;
        }
        out_result_json = publish_programme_visual(args_json).dump();
        return true;
    }
    nlohmann::json parsed = nullptr;
    if (!args_json.empty()) {
        try {
            parsed = nlohmann::json::parse(args_json);
        } catch (const std::exception& ex) {
            out_error = std::string("Invalid JSON for query ") + method + ": " + ex.what();
            return false;
        }
    }

    if (method == "orderedControlDelivery") {
        std::lock_guard qlk(queue_mutex_);
        out_result_json = ordered_dmx_.status().dump();
        return true;
    }
    if (method == "controlPresentReceipts") {
        // A reader must not apply queued input or touch the active swap chain.
        return query_control_present_receipts(parsed, out_result_json, out_error);
    }
    if (method == "snapshot") {
        std::vector<uint8_t> png;
        uint32_t width = 0, height = 0;
        if (!snapshot_png(png, width, height, out_error)) return false;
        out_result_json = nlohmann::json("data:image/png;base64," + base64_encode(png.data(), png.size())).dump();
        return true;
    }
    std::lock_guard<std::mutex> lk(state_mutex_);
    if (headless_mode_ || running_.load()) flush_pending_locked();
    if (auto value = operator_query_locked(method, parsed)) {
        out_result_json = value->dump();
        return true;
    }
    if (method == "programmeVisualSourcesStatus") {
        const bool current = programme_visual_ && programme_visual_->token() == active_token_;
        const size_t total_visual_pts = current
            ? (programme_visual_->drone_points().size() +
               programme_visual_->firework_points().size() +
               programme_visual_->laser_segments().size())
            : 0u;
        out_result_json = nlohmann::json{
            {"token", active_token_},
            {"programmeId", current ? programme_visual_->programme() : ""},
            {"revision", current ? programme_visual_->revision() : 0},
            {"pointCount", total_visual_pts},
            {"programmeClock", current && uses_programme_clock_locked()},
            {"clockPlaying", current && uses_programme_clock_locked() && programme_clock_.playing},
            {"clockPositionUs", current && uses_programme_clock_locked()
                ? nlohmann::json(programme_clock_.position_us) : nlohmann::json(nullptr)},
            {"sampledPositionUs", current ? programme_visual_->sampled_position_us() : -1},
            {"state", current ? "ready" : "empty"},
        }.dump();
        return true;
    }
    if (method == "virtualFillPoints") {
        out_result_json = nlohmann::json{{"token", active_token_},
            {"points", virtual_fill_points_json(virtual_fill_points_)}}.dump();
        return true;
    }
    if (method == "cameraState") {
        out_result_json = navigator_.camera_to_json().dump();
        return true;
    }
    if (method == "offlineVideo") {
        out_result_json = handle_offline_video_locked(parsed).dump();
        return true;
    }
    if (method == "frameTiming") {
        const auto action = parsed.is_object() ? parsed.value("action", std::string("read")) : std::string("read");
        out_result_json = renderer_.frame_timing(action).dump();
        return true;
    }
    if (method == "displayFrameStatistics") {
        const auto& chain = renderer_.swapchain();
        DXGI_FRAME_STATISTICS statistics{};
        const HRESULT hr = chain.read_display_frame_statistics(statistics);
        LARGE_INTEGER read_at{}, frequency{};
        QueryPerformanceCounter(&read_at);
        QueryPerformanceFrequency(&frequency);
        nlohmann::json result{
            {"source", "IDXGISwapChain::GetFrameStatistics"},
            {"hresult", static_cast<int32_t>(hr)},
            {"swapchainGeneration", chain.presentation_generation()},
            {"queryQpc", read_at.QuadPart}, {"qpcHz", frequency.QuadPart},
            {"frameGenerationProxy", renderer_.frame_gen().has_proxy_swapchain() ||
                                    renderer_.frame_gen().has_fsr3_preview_proxy()},
            {"sample", nullptr},
        };
        if (hr == S_OK) {
            result["sample"] = {{"presentCount", statistics.PresentCount},
                                {"presentRefreshCount", statistics.PresentRefreshCount},
                                {"syncRefreshCount", statistics.SyncRefreshCount},
                                {"syncQpc", statistics.SyncQPCTime.QuadPart}};
        }
        out_result_json = result.dump();
        return true;
    }
    if (method == "offlineFrameRaw") {
        out_result_json.assign(reinterpret_cast<const char*>(offline_.last_frame_bytes.data()),
                               offline_.last_frame_bytes.size());
        return true;
    }
    if (method == "offlineGeneratedFrameRaw") {
        if (offline_.generated_frame_bytes.empty()) {
            out_error = "No generated offline frame is available";
            return false;
        }
        out_result_json.assign(reinterpret_cast<const char*>(offline_.generated_frame_bytes.data()),
                               offline_.generated_frame_bytes.size());
        return true;
    }
    if (method == "moving") {
        out_result_json = navigator_.is_moving() ? "true" : "false";
        return true;
    }
    if (method == "fixtureNamesOverlay") {
        out_result_json = build_name_labels_json_locked().dump();
        return true;
    }
    if (method == "selectionHandlePos") {
        glm::vec2 xy{0.0f};
        const bool vis = compute_selection_handle_locked(xy);
        out_result_json = nlohmann::json{
            {"visible", vis},
            {"x", xy.x},
            {"y", xy.y},
            {"overCurve", handle_over_curve_},
        }.dump();
        return true;
    }
    if (method == "quality") {
        process_command_locked("quality", parsed);
        out_result_json = "true";
        return true;
    }

    process_command_locked(method, parsed);
    out_result_json = "null";
    return true;
}

std::optional<nlohmann::json> EngineSession::operator_query_locked(
    const std::string& method, const nlohmann::json& args) const {
    if (method == "inspect") return build_inspect_json_locked();
    if (method == "viewStateSnapshot") {
        nlohmann::json bookmarks = nlohmann::json::object();
        for (const auto& [key, pose] : navigator_.bookmarks) {
            CameraNavigator bookmark;
            bookmark.state = pose;
            bookmarks[key] = bookmark.camera_to_json();
        }
        return nlohmann::json{{"token", active_token_}, {"camera", navigator_.camera_to_json()},
                              {"bookmarks", std::move(bookmarks)}};
    }
    if (method == "gpuHardware") {
        const auto& dxr = renderer_.device().dxr_caps();
        const auto sm = static_cast<unsigned>(dxr.shader_model);
        const auto& gp = renderer_.device().gpu_profile();
        return nlohmann::json{
            {"renderer", gp.adapter_name},
            {"vendor", gp.is_intel ? "Intel" : (gp.vendor_id == 0x1002u ? "AMD" : (gp.vendor_id == 0x10DEu ? "NVIDIA" : "Other"))},
            {"vendorId", gp.vendor_id},
            {"deviceId", gp.device_id},
            {"dedicatedVramMb", gp.dedicated_vram_bytes / (1024ull * 1024ull)},
            {"isWarp", gp.is_warp},
            {"version", "DirectX 12 (Native C++20)"},
            {"isIntelArcB390", gp.is_arc_xe3_b390},
            {"isUma", gp.is_uma},
            {"isCacheCoherentUma", gp.is_cache_coherent_uma},
            {"zeroCopyL0Upload", gp.prefer_zero_copy_l0_upload},
            {"nativeFp16", gp.has_native_fp16},
            {"waveOps", gp.has_wave_ops},
            {"meshShaders", gp.has_mesh_shaders},
            {"raytracing", gp.has_raytracing},
            {"raytracingTier", SUCCEEDED(dxr.options5_hr) ? nlohmann::json(static_cast<int>(dxr.tier)) : nullptr},
            {"shaderModel", SUCCEEDED(dxr.shader_model_hr)
                ? nlohmann::json(std::to_string(sm >> 4) + "." + std::to_string(sm & 15u)) : nullptr},
            {"hardwareRayQuery", dxr.hardware_rayquery()},
            {"maxTextureSize", 16384},
        };
    }
    const bool point_array = args.is_array() && args.size() >= 2;
    if (method == "hitTest") {
        const float x = point_array ? args[0].get<float>() : args.value("x", 0.0f);
        const float y = point_array ? args[1].get<float>() : args.value("y", 0.0f);
        return hit_test_locked(x, y, args.is_object() && args.value("includeAsset", false));
    }
    if (method == "scenePoint") {
        const float x = point_array ? args[0].get<float>() : 0.0f;
        const float y = point_array ? args[1].get<float>() : 0.0f;
        const float width = static_cast<float>(physical_w_) / dpi_scale_;
        const float height = static_cast<float>(physical_h_) / dpi_scale_;
        const auto point = navigator_.scene_point(
            x, y, width, height, is_ortho_active_locked(), rig_, models_, scene_assets_, active_stage_y_locked());
        return point ? nlohmann::json{point->x, point->y, point->z} : nlohmann::json(nullptr);
    }
    return std::nullopt;
}

void EngineSession::reply_operator_read_locked() {
    std::optional<nlohmann::json> request;
    {
        std::lock_guard qlk(queue_mutex_);
        request.swap(pending_operator_read_);
    }
    if (!request) return;
    const auto id = request->find("id");
    if (id == request->end() || !id->is_string() || id->get_ref<const std::string&>().size() != 32) return;
    auto results = nlohmann::json::array();
    nlohmann::json error = nullptr;
    try {
        const auto& token = request->at("token").get_ref<const std::string&>();
        if (token.empty() || token != active_token_) {
            throw std::invalid_argument("Native DX12 document changed before operator readback");
        }
        const auto& queries = request->at("queries");
        if (!queries.is_array() || queries.empty() || queries.size() > 2) {
            throw std::invalid_argument("Expected one or two native operator queries");
        }
        for (const auto& query : queries) {
            const auto method = query.at("method").get<std::string>();
            const auto args = query.at("args").get<std::string>();
            auto result = operator_query_locked(method, args.empty() ? nlohmann::json(nullptr) : nlohmann::json::parse(args));
            if (!result) throw std::invalid_argument("Unsupported native operator query");
            results.push_back(std::move(*result));
        }
    } catch (const std::exception& failure) {
        error = failure.what();
    }
    emit_event("operatorRead3dResult",
               nlohmann::json::array({active_token_, *id, std::move(results), std::move(error)}));
}

void EngineSession::parse_guide_lines(
    const nlohmann::json& scene_json,
    std::vector<OverlayLineVertex>& out_lines,
    const glm::vec4& default_color) {
    out_lines.clear();
    if (!scene_json.is_object()) return;
    auto push_seg = [&](const glm::vec3& a, const glm::vec3& b, const glm::vec4& c) {
        out_lines.push_back({{a.x, a.y, a.z}, {c.r, c.g, c.b, c.a}});
        out_lines.push_back({{b.x, b.y, b.z}, {c.r, c.g, c.b, c.a}});
    };
    auto read_vec3 = [](const nlohmann::json& pt, glm::vec3& out) -> bool {
        if (!pt.is_array() || pt.size() < 3 || !pt[0].is_number() || !pt[1].is_number() || !pt[2].is_number()) {
            return false;
        }
        const glm::vec3 v(pt[0].get<float>(), pt[1].get<float>(), pt[2].get<float>());
        if (!std::isfinite(v.x) || !std::isfinite(v.y) || !std::isfinite(v.z)) return false;
        out = v;
        return true;
    };
    auto read_points = [&](const nlohmann::json& arr, const glm::vec4& col, bool closed = false) {
        if (!arr.is_array() || arr.size() < 2) return;
        for (size_t i = 0; i + 1 < arr.size(); ++i) {
            glm::vec3 a, b;
            if (!read_vec3(arr[i], a) || !read_vec3(arr[i + 1], b)) continue;
            push_seg(a, b, col);
        }
        if (closed && arr.size() >= 3) {
            glm::vec3 a, b;
            if (read_vec3(arr.back(), a) && read_vec3(arr.front(), b)) push_seg(a, b, col);
        }
    };

    /* 1. TopView guides schema (topview_guides.py: {"pages": [{"shapes": [{"closed": bool, "points": [...]}]}]}) */
    if (scene_json.contains("pages") && scene_json["pages"].is_array()) {
        for (const auto& page : scene_json["pages"]) {
            if (!page.is_object() || !page.contains("shapes") || !page["shapes"].is_array()) continue;
            for (const auto& shape : page["shapes"]) {
                if (!shape.is_object() || !shape.contains("points")) continue;
                read_points(shape["points"], default_color, shape.value("closed", false));
            }
        }
    }

    /* 2. Curve guides & generic polylines schema (curve_guides.py: {"curves": [{"samples": [...], "points": [...], "selected": bool}]}) */
    for (const char* key : {"lines", "guides", "curves", "polylines"}) {
        if (!scene_json.contains(key) || !scene_json[key].is_array()) continue;
        for (const auto& item : scene_json[key]) {
            if (item.is_object()) {
                const bool sel = item.value("selected", false);
                const glm::vec4 col = sel ? glm::vec4(1.0f, 0.88f, 0.32f, 1.0f) : default_color;
                if (item.contains("samples") && item["samples"].is_array() && item["samples"].size() >= 2) {
                    read_points(item["samples"], col, item.value("closed", false));
                } else if (item.contains("points")) {
                    read_points(item["points"], col, item.value("closed", false));
                }
                /* Draw small 3D cross markers at control points of curves */
                if (std::strcmp(key, "curves") == 0 && item.contains("points") && item["points"].is_array()) {
                    const glm::vec4 pt_col = sel ? glm::vec4(1.0f, 0.95f, 0.45f, 1.0f) : glm::vec4(0.95f, 0.55f, 0.20f, 0.85f);
                    for (const auto& pt : item["points"]) {
                        glm::vec3 p;
                        if (!read_vec3(pt, p)) continue;
                        push_seg(p - glm::vec3(0.12f, 0.0f, 0.0f), p + glm::vec3(0.12f, 0.0f, 0.0f), pt_col);
                        push_seg(p - glm::vec3(0.0f, 0.0f, 0.12f), p + glm::vec3(0.0f, 0.0f, 0.12f), pt_col);
                    }
                }
            } else if (item.is_array()) {
                read_points(item, default_color, false);
            }
        }
    }
}

void EngineSession::prepare_library_ghost_locked(const nlohmann::json& arg) {
    const auto token = arg.value("token", std::string{});
    if (token.empty() || token.size() > 128 || token == library_ghost_token_) return;
    if (arg.contains("scene_asset") && arg["scene_asset"].is_object()) {
        const auto& source = arg["scene_asset"];
        const auto url = source.value("url", std::string{});
        const auto format = source.value("format", std::string{});
        if (url.rfind("file:", 0) != 0 || url.size() > 8192 ||
            (format != "glb" && format != "gltf" && format != "obj" && format != "fbx")) return;
        library_ghost_token_ = token;
        library_ghost_target_.reset();
        component_ghost_kind_.clear();
        pending_library_ghost_ = nullptr;
        ++library_ghost_revision_;
        drag_ghost_lines_.clear();
        clear_scene_asset_drag_locked();
        scene_asset_drag_.sync_rows(nlohmann::json::array({
            {{"id", "drag-preview"}, {"url", url}, {"format", format}, {"lights_enabled", false}}
        }), true);
        scene_dirty_ = true;
        return;
    }
    clear_scene_asset_drag_locked();
    if (arg.contains("component_kind") && arg["component_kind"].is_string()) {
        library_ghost_token_ = token;
        component_ghost_kind_ = arg["component_kind"].get<std::string>();
        const auto detail = arg.find("componentGhost");
        component_ghost_geometry_ = detail != arg.end() && detail->is_object()
            ? detail->value("geometry", nlohmann::json::object()) : nlohmann::json::object();
        if (!component_ghost_geometry_.is_object()) component_ghost_geometry_ = nlohmann::json::object();
        library_ghost_.reset();
        library_ghost_target_.reset();
        pending_library_ghost_ = nullptr;
        ++library_ghost_revision_;
        drag_ghost_lines_.clear();
        scene_dirty_ = true;
        return;
    }
    const auto rig = arg.find("rig"), assets = arg.find("assets"), instances = arg.find("instances");
    if (rig == arg.end() || !rig->is_object() || !rig->contains("fixtures") ||
        !(*rig)["fixtures"].is_array() || (*rig)["fixtures"].size() != 1 ||
        assets == arg.end() || !assets->is_object() || assets->size() > 8 ||
        instances == arg.end() || !instances->is_array() || instances->size() > 1) return;
    component_ghost_kind_.clear();
    drag_ghost_lines_.clear();
    library_ghost_token_ = token;
    library_ghost_target_.reset();
    ++library_ghost_revision_;
    pending_library_ghost_ = arg;
    poll_library_ghost_locked();
}

void EngineSession::refresh_library_ghost_pose_locked() {
    if (const auto* asset = scene_asset_drag_.find("drag-preview")) {
        if (library_ghost_target_ && asset->loaded) {
            const auto point = *library_ghost_target_ - glm::vec3(0.0f,
                asset->local_bounds.valid() ? asset->local_bounds.min_pt.y * asset->scale : 0.0f, 0.0f);
            if (point != asset->position) scene_asset_drag_.set_asset_pose(asset->id, point, asset->rotation_deg);
        }
        return;
    }
    if (!component_ghost_kind_.empty()) {
        drag_ghost_lines_.clear();
        if (!library_ghost_target_) return;
        const glm::vec3 p = *library_ghost_target_;
        const auto& geometry = component_ghost_geometry_;
        const glm::vec3 degrees = parse_visual_vec3(geometry.value("rotation_deg", nlohmann::json::array()), glm::vec3(0.0f));
        glm::mat4 pose(1.0f);
        pose = glm::rotate(pose, glm::radians(degrees.y), glm::vec3(0.0f, 1.0f, 0.0f));
        pose = glm::rotate(pose, glm::radians(degrees.x), glm::vec3(1.0f, 0.0f, 0.0f));
        pose = glm::rotate(pose, glm::radians(degrees.z), glm::vec3(0.0f, 0.0f, 1.0f));
        auto push_seg = [&](const glm::vec3& a, const glm::vec3& b, const glm::vec4& col) {
            const glm::vec3 start = p + glm::vec3(pose * glm::vec4(a - p, 0.0f));
            const glm::vec3 end = p + glm::vec3(pose * glm::vec4(b - p, 0.0f));
            drag_ghost_lines_.push_back({{start.x, start.y, start.z}, {col.r, col.g, col.b, col.a}});
            drag_ghost_lines_.push_back({{end.x, end.y, end.z}, {col.r, col.g, col.b, col.a}});
        };
        auto push_ring = [&](const glm::vec3& c, float r, const glm::vec4& col) {
            constexpr int kSegs = 24;
            for (int i = 0; i < kSegs; ++i) {
                const float a0 = (6.2831853f * i) / kSegs;
                const float a1 = (6.2831853f * (i + 1)) / kSegs;
                push_seg(c + glm::vec3(std::cos(a0) * r, 0.04f, std::sin(a0) * r),
                         c + glm::vec3(std::cos(a1) * r, 0.04f, std::sin(a1) * r), col);
            }
        };
        auto push_box = [&](const glm::vec3& c, const glm::vec3& h, const glm::vec4& col) {
            const glm::vec3 b00 = c + glm::vec3(-h.x, -h.y, -h.z), b10 = c + glm::vec3( h.x, -h.y, -h.z);
            const glm::vec3 b11 = c + glm::vec3( h.x, -h.y,  h.z), b01 = c + glm::vec3(-h.x, -h.y,  h.z);
            const glm::vec3 t00 = c + glm::vec3(-h.x,  h.y, -h.z), t10 = c + glm::vec3( h.x,  h.y, -h.z);
            const glm::vec3 t11 = c + glm::vec3( h.x,  h.y,  h.z), t01 = c + glm::vec3(-h.x,  h.y,  h.z);
            push_seg(b00, b10, col); push_seg(b10, b11, col); push_seg(b11, b01, col); push_seg(b01, b00, col);
            push_seg(t00, t10, col); push_seg(t10, t11, col); push_seg(t11, t01, col); push_seg(t01, t00, col);
            push_seg(b00, t00, col); push_seg(b10, t10, col); push_seg(b11, t11, col); push_seg(b01, t01, col);
        };
        const glm::vec4 cyan(.36f, .73f, .97f, .86f);
        const glm::vec4 gold(.98f, .72f, .39f, .86f);
        const glm::vec4 green(.37f, .86f, .56f, .86f);
        push_ring(p, .45f, {.82f, .85f, .90f, .58f});
        if (component_ghost_kind_ == "projector") {
            const glm::vec3 lens = p + glm::vec3(0.0f, 0.0f, -.52f);
            push_box(p, {.42f, .26f, .52f}, gold);
            const float distance = geometry.value("throw_distance", 40.0f);
            const float half_y = std::tan(glm::radians(geometry.value("fov_deg", 45.0f) * .5f)) * distance;
            const float half_x = half_y * geometry.value("aspect", 16.0f / 9.0f);
            const glm::vec3 fc[4] = {
                p + glm::vec3(-half_x, half_y, -distance), p + glm::vec3(half_x, half_y, -distance),
                p + glm::vec3(half_x, -half_y, -distance), p + glm::vec3(-half_x, -half_y, -distance)
            };
            for (int k = 0; k < 4; ++k) {
                push_seg(lens, fc[k], {gold.r, gold.g, gold.b, .35f});
                push_seg(fc[k], fc[(k + 1) & 3], gold);
            }
        } else if (component_ghost_kind_ == "waterscreen_arc") {
            const float distance = geometry.value("throw_distance", 40.0f);
            const float half_y = std::tan(glm::radians(geometry.value("fov_deg", 45.0f) * .5f)) * distance;
            const float half_x = half_y * geometry.value("aspect", 16.0f / 9.0f);
            const glm::vec3 base = p + glm::vec3(0.0f, -half_y, -distance);
            constexpr int kArc = 24;
            for (int i = 0; i < kArc; ++i) {
                const float t0 = 3.14159265f * i / kArc, t1 = 3.14159265f * (i + 1) / kArc;
                const glm::vec3 a0 = base + glm::vec3(std::cos(t0) * half_x, std::sin(t0) * half_y * 2.0f, 0.0f);
                const glm::vec3 a1 = base + glm::vec3(std::cos(t1) * half_x, std::sin(t1) * half_y * 2.0f, 0.0f);
                push_seg(a0, a1, cyan);
            }
            push_seg(base - glm::vec3(half_x, 0.0f, 0.0f), base + glm::vec3(half_x, 0.0f, 0.0f), cyan);
        } else if (component_ghost_kind_ == "wall") {
            const float scale = geometry.value("scale", 1.0f);
            push_box(p, {geometry.value("width_m", 8.0f) * scale * .5f,
                         geometry.value("height_m", 4.5f) * scale * .5f, .04f}, cyan);
        } else if (component_ghost_kind_ == "laser") {
            const float range = geometry.value("range_m", 28.0f);
            const float span = std::tan(glm::radians(geometry.value("scan_angle_deg", 45.0f) * .5f)) * range;
            const glm::vec3 left = p + glm::vec3(-span, 0.0f, -range), right = p + glm::vec3(span, 0.0f, -range);
            push_box(p, {.30f, .22f, .34f}, green);
            push_seg(p, left, green);
            push_seg(p, right, green);
            push_seg(left, right, green);
        } else if (component_ghost_kind_ == "firework" || component_ghost_kind_ == "stage_pyro") {
            const float height = geometry.value("burst_height_m", 24.0f);
            const float elevation = glm::radians(std::max(geometry.value("elevation_deg", 85.0f), 10.0f));
            push_box(p + glm::vec3(0.0f, .14f, 0.0f), {.50f, .14f, .36f}, gold);
            push_seg(p + glm::vec3(0.0f, .7f, 0.0f),
                     p + glm::vec3(0.0f, height, -height / std::tan(elevation)), gold);
        } else if (component_ghost_kind_ == "drone") {
            const glm::vec3 dp = p + glm::vec3(0.0f, 3.0f, 0.0f);
            push_seg(dp + glm::vec3(-0.6f, 0.0f, -0.6f), dp + glm::vec3(0.6f, 0.0f, 0.6f), cyan);
            push_seg(dp + glm::vec3(-0.6f, 0.0f,  0.6f), dp + glm::vec3(0.6f, 0.0f,-0.6f), cyan);
            push_seg(p, dp, {0.4f, 0.8f, 1.0f, 0.5f});
        } else {
            push_box(p + glm::vec3(0.0f, 0.75f, 0.0f), {0.75f, 0.75f, 0.75f}, gold);
        }
        return;
    }
    if (!library_ghost_ || library_ghost_->revision != library_ghost_revision_ || !library_ghost_target_) return;
    const auto target = library_ghost_->base_anchor + *library_ghost_target_;
    auto& fixture = library_ghost_->rig.fixtures.front();
    if (fixture.anchor == target) return;
    fixture.anchor = target;
    library_ghost_->models.update_poses(library_ghost_->rig, NozzleScreensaver{}, true);
}

void EngineSession::move_library_ghost_locked(const nlohmann::json& arg) {
    const auto tok = arg.value("token", std::string{});
    if (library_ghost_token_.empty() || (!tok.empty() && tok != library_ghost_token_)) return;
    const float x = arg.value("x", -1.0f), y = arg.value("y", -1.0f);
    library_ghost_target_ = project_library_placement_locked(x, y);
    refresh_library_ghost_pose_locked();
    scene_dirty_ = true;
}

void EngineSession::clear_scene_asset_drag_locked() {
    renderer_.retire_scene_asset_drag(scene_asset_drag_);
    scene_asset_drag_.clear();
}

void EngineSession::poll_library_ghost_locked() {
    if (scene_asset_drag_.poll_pending()) {
        renderer_.sync_meshes(models_, &scene_asset_drag_, nullptr, true);
        refresh_library_ghost_pose_locked();
        scene_dirty_ = true;
    }
    if (library_ghost_job_.valid()) {
        if (library_ghost_job_.wait_for(std::chrono::seconds(0)) != std::future_status::ready) return;
        std::unique_ptr<LibraryGhost> prepared;
        try { prepared = library_ghost_job_.get(); } catch (const std::exception&) { }
        if (prepared && prepared->revision == library_ghost_revision_) {
            renderer_.sync_meshes(prepared->models);
            library_ghost_ = std::move(prepared);
            refresh_library_ghost_pose_locked();
            scene_dirty_ = true;
        }
    }
    if (pending_library_ghost_.is_null()) return;
    auto request = std::move(pending_library_ghost_);
    pending_library_ghost_ = nullptr;
    auto prepared = std::make_unique<LibraryGhost>();
    prepared->revision = library_ghost_revision_;
    if (!prepared->rig.load_from_json(request["rig"], {}) || prepared->rig.fixtures.size() != 1) return;
    const auto& fixture = prepared->rig.fixtures.front();
    prepared->base_anchor = fixture.anchor;
    const bool airburst = fixture.water_spec.role == "airburst";
    prepared->models.reuse_asset_cache(models_, airburst);
    if (library_ghost_) prepared->models.reuse_asset_cache(library_ghost_->models, airburst);
    auto model_rows = nlohmann::json{{"assets", std::move(request["assets"])}, {"instances", std::move(request["instances"])}};
    library_ghost_job_ = std::async(std::launch::async,
        [prepared = std::move(prepared), model_rows = std::move(model_rows), root = resource_root_]() mutable {
            prepared->models.load_from_rig_json(model_rows, prepared->rig, root);
            prepared->models.update_poses(prepared->rig, NozzleScreensaver{}, true);
            return std::move(prepared);
        });
}

const DeviceModelLibrary* EngineSession::visible_library_ghost_locked() const {
    return library_ghost_ && library_ghost_target_ && library_ghost_->revision == library_ghost_revision_
        ? &library_ghost_->models : nullptr;
}

void EngineSession::set_point_layout_models_locked(const nlohmann::json& arg) {
    if (arg.is_null() || (arg.is_object() && arg.empty())) {
        clear_point_layout_models_locked();
        return;
    }
    if (!arg.is_object() || !arg.contains("rig") || !arg["rig"].is_object() ||
        !arg["rig"].contains("fixtures") || !arg["rig"]["fixtures"].is_array() ||
        !arg.contains("models") || !arg["models"].is_object()) return;
    const auto& rig = arg["rig"];
    const auto& models = arg["models"];
    if (!models.contains("assets") || !models["assets"].is_object() ||
        !models.contains("instances") || !models["instances"].is_array()) return;
    if (arg.contains("replaceFixtureIds") && !arg["replaceFixtureIds"].is_array()) return;
    if (rig["fixtures"].empty() && models["instances"].empty()) {
        clear_point_layout_models_locked();
        return;
    }
    ++point_layout_revision_;
    pending_point_layout_models_ = arg;
}

void EngineSession::clear_point_layout_models_locked() {
    ++point_layout_revision_;
    pending_point_layout_models_ = nullptr;
    if (point_layout_models_) {
        point_layout_models_.reset();
        preview_cut_ = true;
        scene_dirty_ = true;
    }
}

void EngineSession::poll_point_layout_models_locked() {
    if (point_layout_job_.valid()) {
        if (point_layout_job_.wait_for(std::chrono::seconds(0)) != std::future_status::ready) return;
        try {
            auto prepared = point_layout_job_.get();
            if (prepared && prepared->revision == point_layout_revision_) {
                renderer_.sync_meshes(prepared->models);
                std::unordered_set<std::string> ready_replacements;
                const auto& instances = prepared->models.instances();
                for (auto& fixture : prepared->rig.fixtures) {
                    const auto i = static_cast<size_t>(fixture.model_instance_index);
                    const auto* asset = i < instances.size() ? instances[i].asset.get() : nullptr;
                    if (asset && std::any_of(asset->groups.begin(), asset->groups.end(),
                           [](const auto& group) { return group.gpu_mesh_id != 0; })) {
                        ++prepared->uploaded_models;
                    } else {
                        fixture.model_instance_index = -1;
                    }
                    const auto& id = fixture.id;
                    if (prepared->replaced_fixture_ids.contains(id) && rig_.id_to_index.contains(id)) {
                        ready_replacements.insert(id);
                    }
                }
                prepared->replaced_fixture_ids = std::move(ready_replacements);
                point_layout_asset_cache_.reuse_asset_cache(prepared->models, false);
                point_layout_models_ = std::move(prepared);
                preview_cut_ = true;
                scene_dirty_ = true;
            }
        } catch (const std::exception&) {
            // A rejected draft leaves the current valid preview and project intact.
        }
    }
    if (pending_point_layout_models_.is_null()) return;
    auto request = std::exchange(pending_point_layout_models_, nullptr);
    auto prepared = std::make_unique<PointLayoutModelPreview>();
    prepared->revision = point_layout_revision_;
    const bool needs_airburst = std::any_of(request["rig"]["fixtures"].begin(), request["rig"]["fixtures"].end(),
        [](const auto& fixture) {
            const auto water = fixture.find("water");
            return water != fixture.end() && water->is_object() &&
                water->contains("role") && (*water)["role"] == "airburst";
        });
    const auto& assets = request["models"]["assets"];
    prepared->models.reuse_requested_assets(models_, assets, resource_root_, needs_airburst);
    prepared->models.reuse_requested_assets(point_layout_asset_cache_, assets, resource_root_, needs_airburst);
    point_layout_job_ = std::async(std::launch::async,
        [prepared = std::move(prepared), request = std::move(request), root = resource_root_,
         cpu = renderer_.device().cpu_caps()]() mutable {
            pin_current_thread_e_cores(cpu, L"QascadeDX12PointLayout");
            const auto& rig = request["rig"];
            if (!prepared->rig.load_from_json(rig, {}) ||
                prepared->rig.fixtures.size() != rig["fixtures"].size() ||
                prepared->rig.fixtures.size() != prepared->rig.id_to_index.size()) {
                return std::unique_ptr<PointLayoutModelPreview>{};
            }
            if (const auto ids = request.find("replaceFixtureIds"); ids != request.end()) {
                for (const auto& id : *ids) if (id.is_string()) prepared->replaced_fixture_ids.insert(id.get<std::string>());
            }
            prepared->models.load_from_rig_json(request["models"], prepared->rig, root);
            prepared->models.update_poses(prepared->rig, NozzleScreensaver{}, true);
            return std::move(prepared);
        });
}

void EngineSession::process_command_locked(const std::string& method, const nlohmann::json& arg) {
    if (method == "operatorHitTest" && arg.is_object()) {
        operator_hit_test_locked(arg);
        return;
    }
    if (method == "libraryGhostPrepare" && arg.is_object()) {
        prepare_library_ghost_locked(arg);
        return;
    }
    if (method == "setPointLayoutModels") {
        set_point_layout_models_locked(arg);
        return;
    }
    if (method == "libraryGhostMove" && arg.is_object()) {
        move_library_ghost_locked(arg);
        return;
    }
    if (method == "libraryGhostClear" && arg.is_object()) {
        const auto tok = arg.value("token", std::string{});
        if (tok.empty() || tok == library_ghost_token_) {
            library_ghost_target_.reset();
            component_ghost_kind_.clear();
            drag_ghost_lines_.clear();
            clear_scene_asset_drag_locked();
            scene_dirty_ = true;
        }
        return;
    }
    if (method == "upsertFixture" && arg.is_object()) {
        if (arg.contains("clear_ghost_token") && arg["clear_ghost_token"].is_string()) {
            const auto tok = arg["clear_ghost_token"].get<std::string>();
            if (tok.empty() || tok == library_ghost_token_) {
                library_ghost_target_.reset();
                component_ghost_kind_.clear();
                drag_ghost_lines_.clear();
            }
        }
        if (arg.contains("fixture") && arg["fixture"].is_object()) {
            size_t fidx = 0;
            if (rig_.upsert_fixture(arg["fixture"], fidx)) {
                if (library_ghost_) {
                    const bool air = rig_.fixtures[fidx].water_spec.role == "airburst";
                    models_.reuse_asset_cache(library_ghost_->models, air);
                }
                if (arg.contains("instance") && arg["instance"].is_object()) {
                    const auto assets_j = arg.contains("assets") ? arg["assets"] : nlohmann::json::object();
                    if (assets_j.is_object()) {
                        const bool needs_airburst = rig_.fixtures[fidx].water_spec.role == "airburst";
                        models_.reuse_requested_assets(point_layout_asset_cache_, assets_j, resource_root_, needs_airburst);
                    }
                    models_.attach_single_instance(assets_j, arg["instance"], rig_, fidx, resource_root_);
                }
                models_.update_poses(rig_, screensaver_, true);
                simulation_.configure(rig_, models_, quality_.density, env_.water_y, true);
                meshes_dirty_ = true;
                scene_dirty_ = true;
                if (headless_mode_) {
                    renderer_.sync_meshes(models_, &scene_assets_, &visual_scene_);
                    meshes_dirty_ = false;
                }
                emit_event("fixtureUpserted", nlohmann::json::array({active_token_, rig_.fixtures[fidx].id, fidx}));
            }
        }
        return;
    }
    if (method == "configure" && arg.is_object()) {
        cancel_imguizmo_locked();
        const std::string req_token = arg.value("token", "");
        if (!arg.contains("rig") || !arg["rig"].is_object()) {
            emit_event("configureFailed", nlohmann::json::array({req_token, active_token_, "Missing rig payload"}));
            return;
        }
        std::vector<int> dom;
        if (arg.contains("domain") && arg["domain"].is_array()) {
            for (const auto& u : arg["domain"]) if (u.is_number_integer()) dom.push_back(u.get<int>());
        }
        if (!rig_.load_from_json(arg["rig"], dom)) {
            emit_event("configureFailed", nlohmann::json::array({req_token, active_token_, "Invalid rig JSON"}));
            return;
        }
        const bool scene_changed = active_token_ != req_token;
        if (scene_changed) {
            // Only reset after successful admission. A same-token rig refresh
            // keeps the model cache and media, and still clears fills below.
            if (modal_transform_.active && (modal_transform_.asset_mode || modal_transform_.visual_mode)) {
                cancel_modal_transform_locked();
            }
            cancel_transform_gizmo_locked();
            scene_assets_.clear();
            visual_scene_ = {};
            direct_firework_points_.clear();
            direct_laser_segments_.clear();
            direct_laser_fans_.clear();
            direct_laser_apertures_.clear();
            direct_laser_surface_rays_.clear();
        }
        preview_control_input_.reset();
        if (arg["rig"].contains("models") && arg["rig"]["models"].is_object()) {
            const auto& layout = arg["rig"]["models"];
            if (layout.contains("assets") && layout["assets"].is_object()) {
                const bool needs_airburst = std::any_of(rig_.fixtures.begin(), rig_.fixtures.end(),
                    [](const auto& fixture) { return fixture.water_spec.role == "airburst"; });
                models_.reuse_requested_assets(point_layout_asset_cache_, layout["assets"], resource_root_, needs_airburst);
            }
            models_.load_from_rig_json(arg["rig"]["models"], rig_, resource_root_);
        } else {
            models_.clear();
        }
        screensaver_.reset(rig_, models_);
        models_.update_poses(rig_, screensaver_, true);
        simulation_.configure(rig_, models_, quality_.density, env_.water_y, true);
        renderer_.viewport_hud().reset_names_atlas();
        navigator_.set_water_clearance(!underwater_inspect_, active_stage_y_locked());
        spatial_flow_ribbons_.clear();
        spatial_point_markers_.clear();
        spatial_ghost_instances_.clear();
        clear_point_layout_models_locked();
        meshes_dirty_ = true;

        if (active_token_ != req_token) {
            info_control_sequence_ = -1;
            std::lock_guard lk(queue_mutex_);
            programme_clock_scope_ = {};
            pending_programme_clock_.reset();
        }
        active_token_ = req_token;
        virtual_fill_points_.clear();
        const bool ordered = !headless_mode_ && !offline_.active.load()
            && req_token.size() <= ControlPresentationReceipts<>::max_token_size
            && !rig_.domain.empty() && ordered_final_token(req_token)
            && arg.contains("orderedControlV1") && arg["orderedControlV1"] == true;
        configure_ordered_dmx(ordered ? req_token : std::string{},
                              ordered ? rig_.domain.size() * kControlUniverseBytes : 0);
        library_ghost_token_.clear();
        library_ghost_target_.reset();
        pending_library_ghost_ = nullptr;
        ++library_ghost_revision_;
        preview_cut_ = true;
        preview_previous_dmx_.clear();
        last_packed_dmx_.clear();
        offline_.staged_dmx_bytes.clear();
        offline_.has_staged_dmx = false;
        selected_ids_.clear();
        isolated_ids_.clear();
        hovered_fixture_id_.clear();
        hovered_visual_object_ = {};
        selected_visual_object_ = {};
        gizmo_.clear_selected_visual();
        if (scene_changed) gizmo_.set_selected_asset("");
        clear_live_preselection_locked();
        last_click_stack_.clear();
        last_click_cycle_index_ = 0;
        if (arg.contains("selected") && arg["selected"].is_array()) {
            for (const auto& id : arg["selected"]) if (id.is_string()) selected_ids_.insert(id.get<std::string>());
        }
        if (arg.contains("camera") && arg["camera"].is_object()) {
            navigator_.set_camera_from_json(arg["camera"]);
        }
        if (arg.value("frame", false)) {
            const float aspect = static_cast<float>(physical_w_) / static_cast<float>(std::max(1u, physical_h_));
            navigator_.frame_fixtures(rig_, selected_ids_, false, aspect, arg.value("frameAuthored", false));
        }

        if (headless_mode_) {
            renderer_.sync_meshes(models_, &scene_assets_);
            meshes_dirty_ = false;
        }
        nlohmann::json ready_info{
            {"instances", models_.instances().size()},
            {"fixtures", rig_.fixtures.size()},
            {"jets", simulation_.jet_count()},
            {"backend", "dx12"},
            {"orderedControlV1", ordered},
        };
        emit_event("modelsReady", nlohmann::json::array({active_token_, ready_info.dump()}));
        if (!headless_mode_) emit_viewport_ux_state_locked();
        return;
    }

    if (method == "setDomain" && arg.is_object()) {
        std::vector<int> dom;
        if (arg.contains("domain") && arg["domain"].is_array()) {
            for (const auto& u : arg["domain"]) if (u.is_number_integer()) dom.push_back(u.get<int>());
        }
        configure_ordered_dmx({}, 0);
        rig_.set_domain(dom);
        preview_previous_dmx_.clear();
        last_packed_dmx_.clear();
        offline_.staged_dmx_bytes.clear();
        offline_.has_staged_dmx = false;
        preview_control_input_.reset();
        return;
    }

    if (method == "frame" && arg.is_object()) {
        if (ordered_dmx_.enabled()) return;
        PendingDmx dmx;
        dmx.token = arg.value("token", "");
        dmx.tick = arg.value("tick", int64_t{0});
        dmx.sequence = arg.value("sequence", int64_t{0});
        dmx.seconds = arg.value("seconds", 0.0);
        dmx.has_authored = arg.contains("authored") && arg["authored"].is_number();
        dmx.authored_seconds = dmx.has_authored ? arg["authored"].get<double>() : dmx.seconds;
        dmx.playing = arg.value("playing", false);
        if (arg.contains("data") && arg["data"].is_string()) {
            dmx.bytes = base64_decode(arg["data"].get<std::string>());
        }
        apply_dmx_locked(dmx);
        return;
    }

    if (method == "moveFixtures" && arg.is_object()) {
        if (arg.contains("rows")) rig_.move_fixtures(arg["rows"]);
        models_.update_poses(rig_, screensaver_, true);
        return;
    }

    if (method == "setWireSelection" && arg.is_object()) {
        // Check at dequeue, after pending configure commands. A stale selection must
        // not change fixture IDs, mode, isolation, or either kind of scene selection.
        const auto token = arg.value("token", std::string{});
        if (!token.empty() && token != active_token_) return;
        const auto& ids = arg.at("ids");
        process_command_locked("setSelection", ids);
        process_command_locked("setSelectionMode", arg.at("mode"));
        if (arg.contains("visual") || !ids.empty()) {
            const auto visual = arg.value("visual", nlohmann::json::object());
            const auto id = visual.value("id", std::string{});
            const auto role = visual.value("role", std::string{});
            // Missing visual + no fixture is a mode-only update. An explicit
            // empty ref has kind Model3D by default and clears both owners.
            if (modal_transform_.active && (modal_transform_.asset_mode || modal_transform_.visual_mode)) {
                cancel_modal_transform_locked();
            }
            if (id.empty() || role == "model3d") {
                process_command_locked("setSelectedVisualObject", nullptr);
                process_command_locked("selectModel", id);
                if (!gizmo_.selected_asset().empty()) selected_ids_.clear();
            } else {
                process_command_locked("selectModel", "");
                process_command_locked("setSelectedVisualObject", visual);
            }
        }
        if (arg.contains("isolate")) process_command_locked("toggleIsolateSelected", arg.at("isolate"));
        return;
    }

    if (method == "setSelection" && arg.is_array()) {
        selected_ids_.clear();
        for (const auto& id : arg) if (id.is_string()) selected_ids_.insert(id.get<std::string>());
        return;
    }

    if (method == "frameAll") {
        const bool authored = arg.is_boolean() ? arg.get<bool>() : true;
        const float aspect = static_cast<float>(physical_w_) / static_cast<float>(std::max(1u, physical_h_));
        navigator_.frame_fixtures(rig_, selected_ids_, false, aspect, authored);
        last_camera_emit_due_ = monotonic_now() + 0.05;
        return;
    }

    if (method == "setCamera" && arg.is_object()) {
        cancel_view_cube_locked();
        navigator_.set_camera_from_json(arg);
        return;
    }

    if (method == "setBookmarks" && arg.is_object()) {
        navigator_.set_bookmarks_from_json(arg);
        return;
    }

    if (method == "setTool" && arg.is_object()) {
        // Select also draws move axes after selection. Only the actual toolbar tool enables hover preview.
        const auto tool = arg.find("tool");
        const bool move_tool = tool != arg.end() && tool->is_string() && *tool == "move";
        if (move_tool_hover_preview_ != move_tool) {
            move_tool_hover_preview_ = move_tool;
            clear_hover_preview_locked();
        }
        const auto before = gizmo_.imguizmo_dragging() ? gizmo_.target_id() : std::string{};
        const auto targets = before.empty() ? std::vector<std::string>{} : gizmo_.targets();
        const int axis = gizmo_.allowed_axis();
        gizmo_.set_tool_from_json(arg);
        if (!before.empty() && (before != gizmo_.target_id() || axis != gizmo_.allowed_axis() ||
                                targets != gizmo_.targets() ||
                                !gizmo_.imguizmo_requested())) cancel_imguizmo_locked();
        return;
    }

    if (method == "clearHoverPreview") {
        clear_hover_preview_locked();
        return;
    }

    if (method == "cancelTool") {
        if (modal_transform_.active) cancel_modal_transform_locked();
        cancel_transform_gizmo_locked();
        return;
    }

    if (method == "setNames") {
        quality_.names = arg.is_boolean() ? arg.get<bool>() : false;
        return;
    }

    if (method == "selectModel") {
        const std::string id = arg.is_string() ? arg.get<std::string>() : "";
        if (id != gizmo_.selected_asset()) cancel_transform_gizmo_locked();
        if (!id.empty()) {
            cancel_imguizmo_locked();
            selected_visual_object_ = {};
            gizmo_.clear_selected_visual();
        }
        gizmo_.set_selected_asset(scene_assets_.find_interactive(id) ? id : "");
        return;
    }

    if (method == "frameModel" && arg.is_string()) {
        if (const auto* a = scene_assets_.find_interactive(arg.get<std::string>())) {
            const float aspect = static_cast<float>(physical_w_) / static_cast<float>(std::max(1u, physical_h_));
            navigator_.frame_bounds(a->world_bounds, aspect, true);
        }
        return;
    }

    if (method == "setVirtualFillPoints") {
        if (replace_virtual_fill_points(arg, active_token_, virtual_fill_points_)) {
            reconcile_scene_selection_locked();
            preview_cut_ = true;
        }
        return;
    }
    if (method == "setSceneAssets") {
        // One queued command for both vectors. Check the token on the render owner.
        if (arg.is_object()) {
            const auto token = arg.value("token", std::string{});
            if ((!token.empty() && token != active_token_) || !arg.contains("assets")) return;
            if (arg.contains("points") && !replace_virtual_fill_points(arg, active_token_, virtual_fill_points_)) return;
            scene_assets_.sync_rows(arg["assets"], !headless_mode_);
        } else {
            scene_assets_.sync_rows(arg, !headless_mode_);
        }
        reconcile_scene_selection_locked();
        preview_cut_ = true;
        meshes_dirty_ = true;
        if (headless_mode_) {
            renderer_.sync_meshes(models_, &scene_assets_, &visual_scene_);
            meshes_dirty_ = false;
        }
        return;
    }

    if (method == "setVisualObjects" && arg.is_object()) {
        const auto token = arg.value("token", std::string{});
        if (!token.empty() && token != active_token_) return;
        if (!arg.contains("wireSnapshot")) {
            apply_visual_objects_locked(arg);
        } else {
            // Move old vectors, preserving GPU reuse by ID. No copy of decoded textures.
            auto previous = std::exchange(visual_scene_, VisualSceneData{});
            auto segments = std::move(direct_laser_segments_);
            auto fans = std::move(direct_laser_fans_);
            auto apertures = std::move(direct_laser_apertures_);
            auto rays = std::move(direct_laser_surface_rays_);
            try {
                apply_visual_objects_locked(arg, &previous);
            } catch (const nlohmann::json::exception& ex) {
                visual_scene_ = std::move(previous);
                direct_laser_segments_ = std::move(segments);
                direct_laser_fans_ = std::move(fans);
                direct_laser_apertures_ = std::move(apertures);
                direct_laser_surface_rays_ = std::move(rays);
                if (headless_mode_) throw;
                std::lock_guard<std::mutex> guard(error_mutex_);
                last_error_ = std::string("Invalid visual snapshot: ") + ex.what();
                return;
            }
        }
        preview_cut_ = true;
        meshes_dirty_ = true;
        if (headless_mode_) {
            renderer_.sync_meshes(models_, &scene_assets_, &visual_scene_);
            meshes_dirty_ = false;
        }
        return;
    }

    if (method == "setEnvironment" && arg.is_object()) {
        const bool prev_hdr = env_.hdr_preview;
        const int prev_mode = env_.render_mode;
        env_.apply_json(arg);
        if (env_.render_mode != prev_mode) {
            env_.prev_render_mode = prev_mode;
            env_.render_mode_wipe_start_s = -10.0;
            env_.render_mode_wipe_override = -1.0f;
        }
        preview_cut_ = true;
        last_look_ = sample_workspace_look(env_, env_.cloud_cover, authored_seconds_);
        if (prev_hdr != env_.hdr_preview && !offline_.active.load(std::memory_order_acquire)) pending_resize_ = true;
        return;
    }

    if (method == "setRenderMode") {
        const int old_mode = env_.render_mode;
        int next_mode = old_mode;
        bool instant = false;
        float override_t = -1.0f;
        auto parse_mode_str = [&](const std::string& s) {
            if (s == "stylized_2d_graphic" || s == "2d" || s == "arknights") return 1;
            if (s == "anime_genshin" || s == "genshin" || s == "anime") return 2;
            return 0;
        };
        if (arg.is_string()) {
            next_mode = parse_mode_str(arg.get<std::string>());
        } else if (arg.is_object()) {
            for (const char* k : {"mode", "render_mode", "renderMode"}) {
                if (arg.contains(k)) {
                    if (arg[k].is_string()) next_mode = parse_mode_str(arg[k].get<std::string>());
                    else if (arg[k].is_number_integer()) next_mode = std::clamp(arg[k].get<int>(), 0, 2);
                    break;
                }
            }
            instant = arg.value("instant", false);
            if (arg.contains("transition_t") && arg["transition_t"].is_number()) {
                override_t = std::clamp(arg["transition_t"].get<float>(), 0.0f, 1.0f);
            }
        } else if (arg.is_number_integer()) {
            next_mode = std::clamp(arg.get<int>(), 0, 2);
        }
        env_.render_mode = next_mode;
        if (instant) {
            env_.prev_render_mode = next_mode;
            env_.render_mode_wipe_start_s = -10.0;
            env_.render_mode_wipe_override = -1.0f;
        } else if (override_t >= 0.0f) {
            env_.prev_render_mode = (old_mode != next_mode) ? old_mode : env_.prev_render_mode;
            env_.render_mode_wipe_override = override_t;
            env_.render_mode_wipe_start_s = monotonic_now();
        } else if (next_mode != old_mode) {
            env_.prev_render_mode = old_mode;
            env_.render_mode_wipe_start_s = monotonic_now();
            env_.render_mode_wipe_override = -1.0f;
        }
        if (arg.is_object() && arg.contains("soft_kuwahara") && arg["soft_kuwahara"].is_boolean())
            env_.soft_kuwahara = arg["soft_kuwahara"].get<bool>();
        emit_viewport_ux_state_locked();
        return;
    }

    if (method == "setHdrDisplay" && arg.is_object()) {
        has_hdr_display_override_ = true;
        hdr_display_enabled_override_ = arg.value("hdr_enabled", false);
        emit_event("capabilities", nlohmann::json::array({build_capabilities_json_locked().dump()}));
        return;
    }

    if (method == "setLimits" && arg.is_object()) {
        if (arg.contains("width") && arg["width"].is_number()) quality_.limit_width = std::clamp<uint32_t>(arg["width"].get<uint32_t>(), 64u, 8192u);
        if (arg.contains("height") && arg["height"].is_number()) quality_.limit_height = std::clamp<uint32_t>(arg["height"].get<uint32_t>(), 64u, 8192u);
        if (arg.contains("fps") && arg["fps"].is_number()) quality_.limit_fps = std::clamp<uint32_t>(arg["fps"].get<uint32_t>(), 15u, 240u);
        if (update_preview_extent()) {
            pending_resize_ = true;
            preview_cut_ = true;
        }
        return;
    }

    if (method == "setTopViewGuides") {
        parse_guide_lines(arg, topview_lines_, glm::vec4(0.35f, 0.85f, 0.95f, 0.85f));
        topview_shapes_.clear();
        if (arg.is_object() && arg.contains("pages") && arg["pages"].is_array()) {
            for (const auto& page : arg["pages"]) {
                if (!page.is_object() || !page.contains("shapes") || !page["shapes"].is_array()) continue;
                for (const auto& shape : page["shapes"]) {
                    if (!shape.is_object() || !shape.contains("points") || !shape["points"].is_array()) continue;
                    TopViewGuideShape gs;
                    gs.shape_meta = shape;
                    for (const auto& pt : shape["points"]) {
                        if (pt.is_array() && pt.size() >= 3) {
                            gs.points.emplace_back(pt[0].get<float>(), pt[1].get<float>(), pt[2].get<float>());
                        }
                    }
                    if (gs.points.size() >= 2) topview_shapes_.push_back(std::move(gs));
                }
            }
        }
        return;
    }

    if (method == "setCurveGuides") {
        parse_guide_lines(arg, curve_guide_lines_, glm::vec4(1.0f, 0.65f, 0.20f, 0.95f));
        return;
    }

    if (method == "setMode" && arg.is_string()) {
        live_mode_ = (arg.get<std::string>() == "live");
        if (live_mode_) cancel_imguizmo_locked();
        return;
    }

    if (method == "setViewMode" && arg.is_object()) {
        const bool was_cad = cad_.is_cad();
        cad_.set_view_mode(arg.value("mode", "render"), arg.value("projection", "top"), navigator_);
        if (was_cad != cad_.is_cad()) {
            preview_cut_ = true;
            simulation_.discard_timed_controls();
        }
        return;
    }

    if (method == "setCadPrecision" && arg.is_object()) {
        cad_.set_precision(arg);
        return;
    }

    if (method == "setShowIdle") {
        screensaver_.set_show_idle(arg.is_boolean() ? arg.get<bool>() : true, monotonic_now());
        return;
    }

    if (method == "quality" && arg.is_object()) {
        if (arg.contains("bloom") && arg["bloom"].is_boolean()) quality_.bloom = arg["bloom"].get<bool>();
        if (arg.contains("beams") && arg["beams"].is_boolean()) quality_.beams = arg["beams"].get<bool>();
        if (arg.contains("density") && arg["density"].is_number()) {
            quality_.density = std::clamp(arg["density"].get<float>(), 0.1f, 2.0f);
            simulation_.configure(rig_, models_, quality_.density, env_.water_y, true);
        }
        if (arg.contains("names") && arg["names"].is_boolean()) quality_.names = arg["names"].get<bool>();
        if (arg.contains("realLights") && arg["realLights"].is_boolean()) quality_.real_lights = arg["realLights"].get<bool>();
        if (arg.contains("fixtureSpotShadow") && arg["fixtureSpotShadow"].is_boolean())
            quality_.fixture_spot_shadow = arg["fixtureSpotShadow"].get<bool>();
        if (arg.contains("ssrEnabled") && arg["ssrEnabled"].is_boolean())
            quality_.ssr_enabled = arg["ssrEnabled"].get<bool>();
        else if (arg.contains("ssr_enabled") && arg["ssr_enabled"].is_boolean())
            quality_.ssr_enabled = arg["ssr_enabled"].get<bool>();
        if (arg.contains("livePerformanceMode") && arg["livePerformanceMode"].is_boolean())
            quality_.live_performance_mode = arg["livePerformanceMode"].get<bool>();
        else if (arg.contains("live_performance_mode") && arg["live_performance_mode"].is_boolean())
            quality_.live_performance_mode = arg["live_performance_mode"].get<bool>();
        if (arg.contains("renderScale") && arg["renderScale"].is_number()) {
            quality_.render_scale = std::clamp(arg["renderScale"].get<float>(), 0.50f, 1.0f);
        }
        if (arg.contains("upscaleMode") && arg["upscaleMode"].is_string()) {
            quality_.upscale_mode = parse_upscale_mode(arg["upscaleMode"].get<std::string>());
        } else if (arg.contains("preferFsr1") && arg["preferFsr1"].is_boolean() && arg["preferFsr1"].get<bool>()) {
            quality_.upscale_mode = UpscaleMode::Fsr1;
        }
        if (arg.contains("sharpness") && arg["sharpness"].is_number()) {
            quality_.rcas_sharpness = std::clamp(arg["sharpness"].get<float>(), 0.0f, 2.0f);
        }
        return;
    }

    if (method == "setB390Config" && arg.is_object()) {
        std::string err;
        renderer_.frame_gen().apply_config_json(arg, err);
        if (renderer_.frame_gen().config().fg_mode == FrameGenMode::Off) preview_previous_dmx_.clear();
        quality_.upscale_mode = renderer_.frame_gen().config().upscale_mode;
        quality_.rcas_sharpness = renderer_.frame_gen().config().rcas_sharpness;
        renderer_.upscaler().set_mode(quality_.upscale_mode);
        renderer_.upscaler().set_sharpness(quality_.rcas_sharpness);
        return;
    }

    if (method == "startRecording" && arg.is_object()) {
        active_record_id_ = arg.value("id", std::string("rec"));
        return;
    }

    if (method == "stopRecording") {
        emit_event("recordDone", nlohmann::json::array({active_record_id_, ""}));
        active_record_id_.clear();
        return;
    }

    /* R1.1 Export Safe-Frame / Aspect Gate Overlay */
    if (method == "setExportSafeFrame") {
        if (arg.is_boolean()) {
            safe_frame_.enabled = arg.get<bool>();
        } else if (arg.is_object()) {
            if (arg.contains("enabled") && arg["enabled"].is_boolean()) {
                safe_frame_.enabled = arg["enabled"].get<bool>();
            }
            if (arg.contains("targetAspect") && arg["targetAspect"].is_number()) {
                safe_frame_.target_aspect = std::clamp(arg["targetAspect"].get<float>(), 0.25f, 4.0f);
            } else if (arg.contains("target_aspect") && arg["target_aspect"].is_number()) {
                safe_frame_.target_aspect = std::clamp(arg["target_aspect"].get<float>(), 0.25f, 4.0f);
            }
            if (arg.contains("passepartoutAlpha") && arg["passepartoutAlpha"].is_number()) {
                safe_frame_.passepartout_alpha = std::clamp(arg["passepartoutAlpha"].get<float>(), 0.0f, 1.0f);
            } else if (arg.contains("passepartout_alpha") && arg["passepartout_alpha"].is_number()) {
                safe_frame_.passepartout_alpha = std::clamp(arg["passepartout_alpha"].get<float>(), 0.0f, 1.0f);
            }
        }
        emit_viewport_ux_state_locked();
        return;
    }

    /* R2.6 Viewport Overlays Popover */
    if (method == "setViewportOverlays" && arg.is_object()) {
        if (arg.contains("showOverlays") && arg["showOverlays"].is_boolean()) overlays_.show_overlays = arg["showOverlays"].get<bool>();
        if (arg.contains("showGrid") && arg["showGrid"].is_boolean()) overlays_.show_grid = arg["showGrid"].get<bool>();
        if (arg.contains("showAxisGizmo") && arg["showAxisGizmo"].is_boolean()) overlays_.show_axis_gizmo = arg["showAxisGizmo"].get<bool>();
        if (arg.contains("showGuides") && arg["showGuides"].is_boolean()) overlays_.show_guides = arg["showGuides"].get<bool>();
        if (arg.contains("showSelectionOutline") && arg["showSelectionOutline"].is_boolean()) overlays_.show_selection_outline = arg["showSelectionOutline"].get<bool>();
        if (arg.contains("showGizmos") && arg["showGizmos"].is_boolean()) overlays_.show_gizmos = arg["showGizmos"].get<bool>();
        if (!overlays_.show_overlays || !overlays_.show_gizmos) cancel_imguizmo_locked();
        if (arg.contains("showFrameTiming") && arg["showFrameTiming"].is_boolean()) {
            overlays_.show_frame_timing = arg["showFrameTiming"].get<bool>();
        }
        if (arg.contains("showFrustums") && arg["showFrustums"].is_boolean()) {
            overlays_.show_frustums = arg["showFrustums"].get<bool>();
        }
        if (arg.contains("categories") && arg["categories"].is_object()) {
            process_command_locked("setCategoryVisibility", arg["categories"]);
        }
        if (arg.contains("safeFrame") && arg["safeFrame"].is_boolean()) safe_frame_.enabled = arg["safeFrame"].get<bool>();
        if (arg.contains("targetAspect") && arg["targetAspect"].is_number()) {
            safe_frame_.target_aspect = std::clamp(arg["targetAspect"].get<float>(), 0.25f, 4.0f);
        }
        if (arg.contains("render_mode") || arg.contains("renderMode")) {
            process_command_locked("setRenderMode", arg);
            return;
        }
        emit_viewport_ux_state_locked();
        return;
    }

    if (method == "setSelectionMode") {
        std::string mode = selection_mode_;
        if (arg.is_string()) {
            mode = arg.get<std::string>();
        } else if (arg.is_object()) {
            if (arg.contains("mode") && arg["mode"].is_string()) mode = arg["mode"].get<std::string>();
            if (arg.contains("circleRadius") && arg["circleRadius"].is_number()) {
                circle_select_.radius = std::clamp(arg["circleRadius"].get<float>(), 12.0f, 240.0f);
            }
        }
        if (mode == "marquee" || mode == "box") selection_mode_ = "marquee";
        else if (mode == "circle") selection_mode_ = "circle";
        else if (mode == "lasso") selection_mode_ = "lasso";
        circle_select_.active = (selection_mode_ == "circle");
        lasso_select_.active = false;
        lasso_select_.points.clear();
        emit_viewport_ux_state_locked();
        return;
    }

    if (method == "setLockCameraToView") {
        lock_camera_to_view_ = arg.is_boolean() ? arg.get<bool>() :
            (arg.is_object() && arg.value("locked", false));
        if (lock_camera_to_view_ && export_camera_view_) {
            export_camera_pose_ = navigator_.state;
        }
        emit_viewport_ux_state_locked();
        return;
    }

    if (method == "toggleOrtho") {
        ortho_override_ = arg.is_boolean() ? arg.get<bool>() : !ortho_override_;
        preview_cut_ = true;
        emit_viewport_ux_state_locked();
        return;
    }

    if (method == "toggleExportCameraView") {
        const bool next = arg.is_boolean() ? arg.get<bool>() : !export_camera_view_;
        if (next != export_camera_view_) {
            export_camera_view_ = next;
            safe_frame_.enabled = next;
            if (next) {
                saved_preview_camera_ = navigator_.state;
                if (export_camera_pose_.has_value()) {
                    navigator_.set_camera(*export_camera_pose_);
                } else {
                    export_camera_pose_ = navigator_.state;
                }
            } else {
                if (lock_camera_to_view_) export_camera_pose_ = navigator_.state;
                if (saved_preview_camera_.has_value()) {
                    navigator_.set_camera(*saved_preview_camera_);
                }
            }
            preview_cut_ = true;
            last_camera_emit_due_ = monotonic_now() + 0.05;
        }
        emit_viewport_ux_state_locked();
        return;
    }

    if (method == "toggleIsolateSelected") {
        const bool want_isolate = arg.is_boolean() ? arg.get<bool>() : isolated_ids_.empty();
        if (!want_isolate || selected_ids_.empty()) {
            isolated_ids_.clear();
        } else {
            isolated_ids_ = selected_ids_;
            const float aspect = static_cast<float>(physical_w_) / static_cast<float>(std::max(1u, physical_h_));
            navigator_.frame_fixtures(rig_, isolated_ids_, true, aspect, true);
            last_camera_emit_due_ = monotonic_now() + 0.05;
        }
        preview_cut_ = true;
        emit_viewport_ux_state_locked();
        return;
    }

    if (method == "setTransformSpace") {
        if (arg.is_string()) {
            default_local_space_ = (arg.get<std::string>() == "local");
        } else if (arg.is_boolean()) {
            default_local_space_ = arg.get<bool>();
        }
        if (modal_transform_.active) {
            modal_transform_.local_space = default_local_space_;
        }
        emit_viewport_ux_state_locked();
        return;
    }

    if (method == "focusSelection") {
        const float aspect = static_cast<float>(physical_w_) / static_cast<float>(std::max(1u, physical_h_));
        if (!selected_visual_object_.empty()) {
            AABB vb{};
            if (get_visual_object_bounds_locked(selected_visual_object_.role, selected_visual_object_.id, vb)) {
                navigator_.frame_bounds(vb, aspect, true);
            }
        } else if (!selected_ids_.empty()) {
            navigator_.frame_fixtures(rig_, selected_ids_, true, aspect, true);
        } else if (!gizmo_.selected_asset().empty()) {
            if (const auto* a = scene_assets_.find_interactive(gizmo_.selected_asset())) {
                navigator_.frame_bounds(a->world_bounds, aspect, true);
            }
        } else {
            navigator_.frame_fixtures(rig_, selected_ids_, false, aspect, true);
        }
        last_camera_emit_due_ = monotonic_now() + 0.05;
        scene_dirty_ = true;
        return;
    }

    if (method == "setSelectedVisualObject") {
        cancel_imguizmo_locked();
        std::string role, id;
        if (arg.is_object()) {
            role = arg.value("role", std::string{});
            id = arg.value("id", std::string{});
        }
        if (role != selected_visual_object_.role || id != selected_visual_object_.id) {
            cancel_transform_gizmo_locked();
        }
        if (role.empty() || id.empty()) {
            selected_visual_object_ = {};
            gizmo_.clear_selected_visual();
        } else {
            glm::vec3 pos{}, rot{};
            if (get_visual_object_pose_locked(role, id, pos, rot)) {
                selected_visual_object_ = {role, id};
                gizmo_.set_selected_visual(role, id, pos, rot);
                selected_ids_.clear();
                if (arg.contains("mode") && arg["mode"].is_string()) {
                    gizmo_.set_tool_from_json(nlohmann::json{{"mode", arg["mode"].get<std::string>()}, {"axis", -1}});
                }
            } else {
                selected_visual_object_ = {};
                gizmo_.clear_selected_visual();
            }
        }
        scene_dirty_ = true;
        return;
    }

    if (method == "setCategoryVisibility" && arg.is_object()) {
        if (arg.contains("lights") && arg["lights"].is_boolean()) categories_.lights = arg["lights"].get<bool>();
        if (arg.contains("lasers") && arg["lasers"].is_boolean()) categories_.lasers = arg["lasers"].get<bool>();
        if (arg.contains("drones") && arg["drones"].is_boolean()) categories_.drones = arg["drones"].get<bool>();
        if (arg.contains("fireworks") && arg["fireworks"].is_boolean()) categories_.fireworks = arg["fireworks"].get<bool>();
        if (arg.contains("projectors") && arg["projectors"].is_boolean()) categories_.projectors = arg["projectors"].get<bool>();
        if (arg.contains("models") && arg["models"].is_boolean()) categories_.models = arg["models"].get<bool>();
        preview_cut_ = true;
        scene_dirty_ = true;
        emit_viewport_ux_state_locked();
        return;
    }

    if (method == "storeBookmark" && arg.is_object()) {
        std::string key;
        if (arg.contains("slot") && arg["slot"].is_number_integer()) {
            key = "F" + std::to_string(std::clamp(arg["slot"].get<int>(), 1, 12));
        } else if (arg.contains("key") && arg["key"].is_string()) {
            key = arg["key"].get<std::string>();
        }
        if (!key.empty()) {
            if (arg.contains("camera") && arg["camera"].is_object()) {
                CameraNavigator tmp;
                tmp.set_camera_from_json(arg["camera"]);
                navigator_.bookmarks[key] = tmp.state;
            } else {
                navigator_.store_bookmark(key);
            }
            emit_event("cameraBookmark", nlohmann::json::array({active_token_, key, "store", navigator_.camera_to_json().dump()}));
        }
        return;
    }

    if (method == "recallBookmark" && arg.is_object()) {
        std::string key;
        if (arg.contains("slot") && arg["slot"].is_number_integer()) {
            key = "F" + std::to_string(std::clamp(arg["slot"].get<int>(), 1, 12));
        } else if (arg.contains("key") && arg["key"].is_string()) {
            key = arg["key"].get<std::string>();
        }
        if (!key.empty()) {
            if (navigator_.recall_bookmark(key)) {
                emit_event("cameraBookmark", nlohmann::json::array({active_token_, key, "recall", ""}));
                last_camera_emit_due_ = monotonic_now() + 0.05;
                scene_dirty_ = true;
            } else {
                emit_event("cameraBookmark", nlohmann::json::array({active_token_, key, "missing", ""}));
            }
        }
        return;
    }

    if (method == "triggerFireworkPreview" && arg.is_object()) {
        const std::string id = arg.value("id", std::string{});
        LiveFireworkPreview fp;
        fp.id = id;
        fp.start_s = monotonic_now() - arg.value("elapsed_s", 0.0);
        bool found = false;
        for (const auto& loc : visual_scene_.firework_locators) {
            if (loc.id == id || id.empty()) {
                fp.origin = loc.position;
                glm::mat4 m = build_visual_matrix(glm::vec3(0.0f), loc.rotation_deg, 1.0f);
                fp.dir = glm::normalize(glm::vec3(m * glm::vec4(0.0f, 1.0f, 0.0f, 0.0f)));
                fp.color = loc.color;
                fp.apex_m = loc.apex_height_m;
                found = true;
                break;
            }
        }
        if (!found) {
            fp.origin = parse_visual_vec3(
                arg.contains("position") ? arg["position"] : arg.value("origin", nlohmann::json::array()),
                {0.0f, 0.5f, 0.0f});
            if (arg.contains("dir") && arg["dir"].is_array()) {
                const glm::vec3 d = parse_visual_vec3(arg["dir"], {0.0f, 1.0f, 0.0f});
                if (glm::length(d) > 1e-4f) fp.dir = glm::normalize(d);
            }
            const float raw_apex = arg.contains("apex_height_m")
                ? arg.value("apex_height_m", 24.0f)
                : arg.value("apex_m", 24.0f);
            fp.apex_m = std::clamp(raw_apex, 4.0f, 120.0f);
        }
        if (arg.contains("color") && arg["color"].is_array()) fp.color = parse_visual_vec3(arg["color"], fp.color);
        live_firework_previews_.push_back(std::move(fp));
        scene_dirty_ = true;
        return;
    }

    if (method == "setLaserTestPattern" && arg.is_object()) {
        const std::string id = arg.value("id", std::string{});
        const bool enabled = arg.value("enabled", true);
        for (auto& loc : visual_scene_.laser_locators) {
            if (id.empty() || loc.id == id) {
                loc.test_pattern = enabled;
            }
        }
        scene_dirty_ = true;
        return;
    }

    if (method == "setCameraPreset") {
        std::string preset = arg.is_string() ? arg.get<std::string>()
            : (arg.is_object() ? arg.value("preset", std::string("overview")) : std::string("overview"));
        const float aspect = static_cast<float>(physical_w_) / static_cast<float>(std::max(1u, physical_h_));
        if (preset.rfind("bookmark:", 0) == 0) {
            navigator_.recall_bookmark(preset.substr(9));
        } else if (preset == "front") {
            CameraGoal g{navigator_.state.target, navigator_.state.distance, 0.0f, 0.08f};
            navigator_.move_to(g);
        } else if (preset == "back") {
            CameraGoal g{navigator_.state.target, navigator_.state.distance, kPi, 0.08f};
            navigator_.move_to(g);
        } else if (preset == "right") {
            CameraGoal g{navigator_.state.target, navigator_.state.distance, kPi * 0.5f, 0.08f};
            navigator_.move_to(g);
        } else if (preset == "left") {
            CameraGoal g{navigator_.state.target, navigator_.state.distance, -kPi * 0.5f, 0.08f};
            navigator_.move_to(g);
        } else if (preset == "top") {
            CameraGoal g{navigator_.state.target, navigator_.state.distance, 0.0f, 1.52f};
            navigator_.move_to(g);
        } else if (preset == "bottom") {
            CameraGoal g{navigator_.state.target, navigator_.state.distance, 0.0f, -1.52f};
            navigator_.move_to(g);
        } else if (preset == "iso" || preset == "isometric") {
            CameraGoal g{navigator_.state.target, navigator_.state.distance, kPi * 0.25f, 0.62f};
            navigator_.move_to(g);
        } else if (preset == "hero" || preset == "stage_hero") {
            CameraGoal g{navigator_.state.target, std::max(14.0f, navigator_.state.distance), 0.35f, 0.22f};
            navigator_.move_to(g);
        } else if (preset == "perspective") {
            ortho_override_ = false;
            CameraGoal g{navigator_.state.target, navigator_.state.distance, 0.52f, 0.32f};
            navigator_.move_to(g);
        } else if (preset == "waterscreen") {
            CameraGoal g{{0.0f, 4.5f, 0.0f}, 24.0f, 0.0f, 0.14f};
            navigator_.move_to(g);
        } else {
            navigator_.frame_fixtures(rig_, selected_ids_, false, aspect, true);
        }
        last_camera_emit_due_ = monotonic_now() + 0.05;
        scene_dirty_ = true;
        return;
    }

    if (method == "boxSelect" && arg.is_object()) {
        const float x0 = arg.value("x0", arg.value("left", 0.0f));
        const float y0 = arg.value("y0", arg.value("top", 0.0f));
        const float x1 = arg.value("x1", arg.value("right", 0.0f));
        const float y1 = arg.value("y1", arg.value("bottom", 0.0f));
        const bool additive = arg.value("additive", false);
        const float cw = static_cast<float>(physical_w_) / dpi_scale_;
        const float ch = static_cast<float>(physical_h_) / dpi_scale_;
        const auto ids = navigator_.pick_fixtures(x0, y0, x1, y1, false, cw, ch, cad_.is_cad() || ortho_override_,
                                                  rig_, models_, &isolated_ids_);
        if (!additive) selected_ids_.clear();
        for (const auto& id : ids) selected_ids_.insert(id);
        emit_event("gesture", nlohmann::json::array({active_token_, nlohmann::json(ids).dump(), additive, false, false}));
        scene_dirty_ = true;
        return;
    }

    if (method == "setSpatialPoses") {
        bool any_changed = false;
        for (auto& f : rig_.fixtures) {
            if (f.has_spatial_override) {
                f.has_spatial_override = false;
                f.pose_dirty = true;
                any_changed = true;
            }
        }
        const nlohmann::json* rows = nullptr;
        if (arg.is_array()) rows = &arg;
        else if (arg.is_object() && arg.contains("poses") && arg["poses"].is_array()) rows = &arg["poses"];
        if (rows) {
            for (const auto& row : *rows) {
                if (!row.is_object()) continue;
                if (row.contains("valid") && row["valid"].is_boolean() && !row["valid"].get<bool>()) continue;
                size_t idx = rig_.fixtures.size();
                if (row.contains("fixture_index") && row["fixture_index"].is_number_integer()) {
                    const int ri = row["fixture_index"].get<int>();
                    if (ri >= 0 && static_cast<size_t>(ri) < rig_.fixtures.size()) idx = static_cast<size_t>(ri);
                } else {
                    const std::string fid = row.value("fixture_id", row.value("id", std::string{}));
                    auto it = rig_.id_to_index.find(fid);
                    if (it != rig_.id_to_index.end()) idx = it->second;
                }
                if (idx >= rig_.fixtures.size()) continue;
                const float px = row.value("x", rig_.fixtures[idx].anchor.x);
                const float py = row.value("y", rig_.fixtures[idx].anchor.y);
                const float pz = row.value("z", rig_.fixtures[idx].anchor.z);
                const float yaw_rad = row.contains("yaw_rad") && row["yaw_rad"].is_number()
                    ? row["yaw_rad"].get<float>()
                    : (row.value("yaw_deg", 0.0f) * kDegToRad);
                if (!std::isfinite(px) || !std::isfinite(py) || !std::isfinite(pz) || !std::isfinite(yaw_rad)) continue;
                auto& f = rig_.fixtures[idx];
                f.has_spatial_override = true;
                f.spatial_anchor = glm::vec3(px, py, pz);
                f.spatial_yaw_rad = yaw_rad;
                f.pose_dirty = true;
                any_changed = true;
            }
        }
        if (any_changed) {
            models_.update_poses(rig_, screensaver_, false);
            scene_dirty_ = true;
        }
        return;
    }

    if (method == "setSpatialRails") {
        spatial_flow_ribbons_.clear();
        spatial_point_markers_.clear();
        const nlohmann::json* rails = nullptr;
        if (arg.is_array()) rails = &arg;
        else if (arg.is_object() && arg.contains("rails") && arg["rails"].is_array()) rails = &arg["rails"];
        if (rails) {
            for (const auto& rail : *rails) {
                if (!rail.is_object()) continue;
                if (const auto point = rail.find("point"); point != rail.end()) {
                    if (!point->is_array() || point->size() != 3 ||
                        !(*point)[0].is_number() || !(*point)[1].is_number() || !(*point)[2].is_number()) continue;
                    const glm::vec3 position = parse_visual_vec3(*point, glm::vec3(0.0f));
                    if (!std::isfinite(position.x) || !std::isfinite(position.y) || !std::isfinite(position.z)) continue;
                    const auto size = rail.find("diameter_px");
                    const float diameter = size == rail.end() ? 4.0f : (size->is_number() ? size->get<float>() : 0.0f);
                    if (!std::isfinite(diameter) || diameter <= 0.0f) continue;
                    spatial_point_markers_.push_back({position, std::clamp(diameter, 2.0f, 16.0f)});
                    continue;
                }
                if (!rail.contains("points") || !rail["points"].is_array()) continue;
                const auto& pts = rail["points"];
                if (pts.size() < 2) continue;
                glm::vec4 col(0.18f, 0.86f, 1.0f, 0.92f);
                if (rail.contains("color") && rail["color"].is_array() && rail["color"].size() >= 3) {
                    col.r = rail["color"][0].get<float>();
                    col.g = rail["color"][1].get<float>();
                    col.b = rail["color"][2].get<float>();
                    if (rail["color"].size() >= 4) col.a = rail["color"][3].get<float>();
                }
                const float width = std::clamp(rail.value("width", 0.16f), 0.03f, 2.0f);
                const bool closed = rail.value("closed", false);
                const size_t seg_count = closed ? pts.size() : (pts.size() - 1);
                for (size_t s = 0; s < seg_count; ++s) {
                    const auto& pa = pts[s];
                    const auto& pb = pts[(s + 1) % pts.size()];
                    if (!pa.is_array() || pa.size() < 3 || !pb.is_array() || pb.size() < 3) continue;
                    GpuWaterBillboard seg{};
                    seg.head_size = glm::vec4(pb[0].get<float>(), pb[1].get<float>(), pb[2].get<float>(), width);
                    seg.tail_alpha = glm::vec4(pa[0].get<float>(), pa[1].get<float>(), pa[2].get<float>(), col.a);
                    seg.color_style = glm::vec4(col.r, col.g, col.b, 3.0f);
                    seg.velocity_and_crown = glm::vec4(0.0f, -1.0f, 0.0f, 1.0f);
                    spatial_flow_ribbons_.push_back(seg);
                }
            }
        }
        scene_dirty_ = true;
        return;
    }

    if (method == "setSpatialGhosts") {
        spatial_ghost_instances_.clear();
        const nlohmann::json* ghosts = nullptr;
        if (arg.is_array()) ghosts = &arg;
        else if (arg.is_object() && arg.contains("ghosts") && arg["ghosts"].is_array()) ghosts = &arg["ghosts"];
        if (ghosts) {
            for (const auto& g : *ghosts) {
                if (!g.is_object()) continue;
                glm::vec3 pos(0.0f);
                if (g.contains("position") && g["position"].is_array() && g["position"].size() >= 3) {
                    pos = glm::vec3(g["position"][0].get<float>(), g["position"][1].get<float>(), g["position"][2].get<float>());
                } else {
                    pos = glm::vec3(g.value("x", 0.0f), g.value("y", 0.0f), g.value("z", 0.0f));
                }
                const float yaw = g.contains("yaw_rad") && g["yaw_rad"].is_number()
                    ? g["yaw_rad"].get<float>()
                    : (g.value("yaw_deg", 0.0f) * kDegToRad);
                const float sc = std::clamp(g.value("scale", 1.0f), 0.1f, 8.0f);
                glm::vec3 col(0.24f, 0.85f, 1.0f);
                if (g.contains("color") && g["color"].is_array() && g["color"].size() >= 3) {
                    col = glm::vec3(g["color"][0].get<float>(), g["color"][1].get<float>(), g["color"][2].get<float>());
                }
                const glm::mat4 w = glm::translate(glm::mat4(1.0f), pos) *
                                    glm::rotate(glm::mat4(1.0f), yaw, glm::vec3(0.0f, 1.0f, 0.0f)) *
                                    glm::scale(glm::mat4(1.0f), glm::vec3(sc));
                GpuPbrInstance inst{};
                inst.world = w;
                inst.prev_world = w;
                inst.emissive_rgba = glm::vec4(col, 0.9f);
                inst.tint_flags = glm::vec4(col, 3.0f); /* Blueprint ghost mode */
                spatial_ghost_instances_.push_back(inst);
            }
        }
        scene_dirty_ = true;
        return;
    }

    if (method == "setLiveImagCamera" && arg.is_object()) {
        live_imag_camera_enabled_ = arg.value("enabled", false);
        CameraNavigator tmp;
        tmp.state = live_imag_camera_;
        if (arg.contains("camera") && arg["camera"].is_object()) {
            tmp.set_camera_from_json(arg["camera"]);
        } else {
            tmp.set_camera_from_json(arg);
            if (arg.contains("eye") && arg["eye"].is_array() && arg["eye"].size() >= 3 &&
                arg.contains("target") && arg["target"].is_array() && arg["target"].size() >= 3) {
                const glm::vec3 eye(arg["eye"][0].get<float>(), arg["eye"][1].get<float>(), arg["eye"][2].get<float>());
                const glm::vec3 tgt(arg["target"][0].get<float>(), arg["target"][1].get<float>(), arg["target"][2].get<float>());
                const glm::vec3 d = eye - tgt;
                const float dist = std::max(0.2f, glm::length(d));
                tmp.state.target = tgt;
                tmp.state.distance = dist;
                tmp.state.pitch_radians = std::clamp(std::asin(std::clamp(d.y / dist, -1.0f, 1.0f)), -kPitchLimit, kPitchLimit);
                tmp.state.yaw_radians = std::atan2(d.x, d.z);
            }
            if (arg.contains("fov_deg") && arg["fov_deg"].is_number()) {
                tmp.state.vertical_fov_radians = std::clamp(arg["fov_deg"].get<float>(), 12.0f, 110.0f) * kDegToRad;
            }
        }
        live_imag_camera_ = tmp.state;
        scene_dirty_ = true;
        return;
    }

    if (method == "setPivotMode") {
        std::string req = arg.is_string() ? arg.get<std::string>()
            : (arg.is_object() ? arg.value("mode", std::string("cycle")) : std::string("cycle"));
        if (req == "cycle") {
            if (pivot_mode_ == "median") pivot_mode_ = "individual";
            else if (pivot_mode_ == "individual") pivot_mode_ = "active";
            else if (pivot_mode_ == "active") pivot_mode_ = "cursor";
            else pivot_mode_ = "median";
        } else if (req == "median" || req == "individual" || req == "active" || req == "cursor") {
            pivot_mode_ = req;
        }
        if (arg.is_object() && arg.contains("cursor") && arg["cursor"].is_array() && arg["cursor"].size() >= 3) {
            cursor_3d_ = glm::vec3(arg["cursor"][0].get<float>(), arg["cursor"][1].get<float>(), arg["cursor"][2].get<float>());
        }
        emit_viewport_ux_state_locked();
        return;
    }

    if (method == "setWalkFly") {
        bool en = !navigator_.walk_fly_active();
        if (arg.is_boolean()) en = arg.get<bool>();
        else if (arg.is_object() && arg.contains("enabled") && arg["enabled"].is_boolean()) en = arg["enabled"].get<bool>();
        navigator_.set_walk_fly(en);
        if (!en) walk_fly_keys_.clear();
        emit_viewport_ux_state_locked();
        scene_dirty_ = true;
        return;
    }

    if (method == "setUnderwaterInspect") {
        underwater_inspect_ = arg.is_boolean() ? arg.get<bool>()
            : (arg.is_object() && arg.value("enabled", false));
        navigator_.set_water_clearance(!underwater_inspect_, active_stage_y_locked());
        emit_viewport_ux_state_locked();
        scene_dirty_ = true;
        return;
    }
}

WubaijiDx12Status EngineSession::copy_offline_pixels(
    bool generated, char* out_buffer, size_t capacity, size_t* written, bool allow_fallback) {
    std::lock_guard lock(state_mutex_);
    const bool use_generated = generated && (!offline_.generated_frame_bytes.empty() || !allow_fallback);
    const auto& bytes = use_generated ? offline_.generated_frame_bytes : offline_.last_frame_bytes;
    if (use_generated && bytes.empty()) return WUBAIJI_DX12_ERR_STATE;
    const size_t needed = bytes.size() + 1;
    if (written) *written = needed;
    if (!out_buffer || capacity < needed) return WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL;
    if (!bytes.empty()) std::memcpy(out_buffer, bytes.data(), bytes.size());
    out_buffer[bytes.size()] = '\0';
    return WUBAIJI_DX12_OK;
}

WubaijiDx12Status EngineSession::render_offline_frame(
    const WubaijiOfflineFrameDesc& desc,
    const WubaijiDmxUniverseFrame* universes,
    uint32_t universe_count,
    uint8_t* out_pixels,
    size_t out_pixels_cap,
    WubaijiOfflineFrameResult* out_result) {
    if (desc.struct_size < sizeof(WubaijiOfflineFrameDesc)) return WUBAIJI_DX12_ERR_ABI_MISMATCH;
    if (!std::isfinite(desc.show_seconds) || !std::isfinite(desc.authored_seconds)) return WUBAIJI_DX12_ERR_INVALID_ARG;
    if (!universes && universe_count > 0) return WUBAIJI_DX12_ERR_INVALID_ARG;

    if ((desc.flags & WUBAIJI_OFFLINE_SYNC_RENDER_ONLY) != 0) {
        std::string err;
        if (!render_synchronous(err, OfflineFrameGeneration::None, false, false)) {
            std::lock_guard<std::mutex> elk(error_mutex_);
            last_error_ = err;
            return WUBAIJI_DX12_ERR_DEVICE;
        }
        if (out_result) {
            std::lock_guard<std::mutex> lk(state_mutex_);
            std::memset(out_result, 0, sizeof(*out_result));
            out_result->width = preview_output_.x;
            out_result->height = preview_output_.y;
            out_result->pixel_format = desc.pixel_format;
        }
        return WUBAIJI_DX12_OK;
    }

    if (desc.width < 64u || desc.width > 8192u || desc.height < 64u || desc.height > 8192u) {
        return WUBAIJI_DX12_ERR_INVALID_ARG;
    }

    std::lock_guard<std::mutex> lk(state_mutex_);
    flush_pending_locked();

    const bool want_hdr = (desc.pixel_format == WUBAIJI_PIXEL_RGBA16_FLOAT) ||
                          (desc.pixel_format == WUBAIJI_PIXEL_RGB10A2_PQ) ||
                          ((desc.flags & WUBAIJI_OFFLINE_PACK_HDR) != 0);
    const bool pack_hdr = (desc.pixel_format == WUBAIJI_PIXEL_RGB10A2_PQ) ||
                          ((desc.flags & WUBAIJI_OFFLINE_PACK_HDR) != 0);
    const bool freeze_fg = (desc.flags & WUBAIJI_OFFLINE_FREEZE_XESS_FG) != 0;
    const bool return_gen = (desc.flags & WUBAIJI_OFFLINE_RETURN_GENERATED) != 0;
    const bool advance_hist = (desc.flags & WUBAIJI_OFFLINE_ADVANCE_HISTORY) != 0;

    if (!offline_.active.load(std::memory_order_acquire) ||
        offline_.width != desc.width || offline_.height != desc.height ||
        offline_.hdr != want_hdr || offline_.packed_hdr != pack_hdr) {
        nlohmann::json begin_opts{
            {"jobId", "abi-v3-offline"},
            {"width", desc.width},
            {"height", desc.height},
            {"hdr", want_hdr},
            {"packedHdr", pack_hdr},
            {"nativeInterpolation", !freeze_fg && return_gen},
            {"hdrPolicy", {
                {"hdr", want_hdr},
                {"white", desc.hdr_white_nits > 0.0f ? desc.hdr_white_nits : 203.0f},
                {"peak", desc.hdr_peak_nits > 0.0f ? desc.hdr_peak_nits : 1000.0f},
            }},
        };
        const auto res = handle_offline_video_locked(nlohmann::json::array({"begin", begin_opts}));
        if (res.value("state", "") != "ready") {
            std::lock_guard<std::mutex> elk(error_mutex_);
            last_error_ = res.value("error", "Offline render begin failed");
            return WUBAIJI_DX12_ERR_DEVICE;
        }
    }

    if (universes && universe_count > 0) {
        std::vector<uint8_t> packed;
        if (!rig_.domain.empty()) {
            const size_t expected_bytes = rig_.domain.size() * WUBAIJI_DMX_UNIVERSE_SLOTS;
            if (offline_.staged_dmx_bytes.size() == expected_bytes) {
                packed = offline_.staged_dmx_bytes;
            } else if (last_packed_dmx_.size() == expected_bytes) {
                packed = last_packed_dmx_;
            } else {
                packed.assign(expected_bytes, 0u);
            }
        }
        pack_dmx_universes_into(rig_.domain, universes, universe_count, packed);
        offline_.staged_dmx_bytes = std::move(packed);
        offline_.has_staged_dmx = true;
    }

    const double prev_seconds = offline_.visual_ready ? offline_.visual_seconds : desc.show_seconds;
    const float dt = advance_hist ? static_cast<float>(std::max(0.0, desc.show_seconds - prev_seconds)) : 0.0f;

    nlohmann::json step_opts{
        {"frame", desc.frame_index},
        {"seconds", desc.show_seconds},
        {"showSeconds", desc.authored_seconds},
        {"dt", dt},
        {"render", true},
        {"linearReadback", desc.pixel_format == WUBAIJI_PIXEL_RGBA16_FLOAT && !pack_hdr},
    };
    const auto step_res = handle_offline_video_locked(nlohmann::json::array({"step", step_opts}));
    if (step_res.value("state", "") != "frame") {
        std::lock_guard<std::mutex> elk(error_mutex_);
        last_error_ = step_res.value("error", "Offline render step failed");
        return WUBAIJI_DX12_ERR_DEVICE;
    }

    const auto& src_bytes = (return_gen && !offline_.generated_frame_bytes.empty())
                                ? offline_.generated_frame_bytes
                                : offline_.last_frame_bytes;
    const uint32_t rw = step_res.value("width", offline_.width);
    const uint32_t rh = step_res.value("height", offline_.height);
    const uint32_t bpp = (rh > 0 && rw > 0) ? static_cast<uint32_t>(src_bytes.size() / (static_cast<size_t>(rw) * rh)) : 4u;

    if (out_result) {
        out_result->width = rw;
        out_result->height = rh;
        out_result->stride_bytes = rw * bpp;
        WubaijiPixelFormat resolved_fmt = WUBAIJI_PIXEL_RGBA8_UNORM;
        if (offline_.last_frame_encoding == "rgb10a2_pq") {
            resolved_fmt = WUBAIJI_PIXEL_RGB10A2_PQ;
        } else if (offline_.last_frame_encoding == "float16") {
            resolved_fmt = WUBAIJI_PIXEL_RGBA16_FLOAT;
        }
        out_result->pixel_format = resolved_fmt;
        out_result->byte_size = static_cast<uint64_t>(src_bytes.size());
        std::memset(out_result->sha256, 0, sizeof(out_result->sha256));
        const std::string hex = sha256_hex(src_bytes.data(), src_bytes.size());
        if (hex.size() == 64) {
            auto hex_val = [](char c) -> uint8_t {
                if (c >= '0' && c <= '9') return static_cast<uint8_t>(c - '0');
                if (c >= 'a' && c <= 'f') return static_cast<uint8_t>(10 + (c - 'a'));
                if (c >= 'A' && c <= 'F') return static_cast<uint8_t>(10 + (c - 'A'));
                return 0;
            };
            for (size_t i = 0; i < 32; ++i) {
                out_result->sha256[i] = static_cast<uint8_t>((hex_val(hex[i * 2]) << 4) | hex_val(hex[i * 2 + 1]));
            }
        }
    }

    if (!out_pixels || out_pixels_cap < src_bytes.size()) {
        return WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL;
    }
    if (!src_bytes.empty()) {
        std::memcpy(out_pixels, src_bytes.data(), src_bytes.size());
    }
    return WUBAIJI_DX12_OK;
}

nlohmann::json EngineSession::handle_offline_video_locked(const nlohmann::json& arg) {
    if (!arg.is_array() || arg.empty() || !arg[0].is_string()) {
        return {{"state", "failed"}, {"error", "Invalid offlineVideo arguments"}};
    }
    const std::string action = arg[0].get<std::string>();
    const nlohmann::json val = arg.size() >= 2 ? arg[1] : nlohmann::json::object();

    if (action == "begin") {
        renderer_.end_offline_frame_generation();
        renderer_.end_offline_hdr_packing();
        if (headless_mode_) programme_visual_.reset();
        configure_ordered_dmx({}, 0);
        offline_.reset();
        simulation_.reset_timed_playback();
        preview_control_input_.reset();
        offline_.active.store(true, std::memory_order_release);
        offline_.job_id = val.value("jobId", "");
        offline_.width = std::clamp<uint32_t>(val.value("width", 1280u), 64u, 8192u);
        offline_.height = std::clamp<uint32_t>(val.value("height", 720u), 64u, 8192u);
        offline_.hdr = val.value("hdr", false);
        if (val.contains("hdrPolicy") && val["hdrPolicy"].is_object()) {
            const auto& hp = val["hdrPolicy"];
            if (hp.contains("hdr") && hp["hdr"].is_boolean()) {
                offline_.hdr = offline_.hdr || hp["hdr"].get<bool>();
            }
            offline_.hdr_white_nits = std::clamp(hp.value("white", 203.0f), 80.0f, 500.0f);
            offline_.hdr_peak_nits = std::clamp(hp.value("peak", 1000.0f), offline_.hdr_white_nits, 10000.0f);
        }
        std::string err;
        const bool resized = renderer_.resize(offline_.width, offline_.height, offline_.hdr, err);
        publish_native_names_change_locked();
        if (!resized) {
            offline_.active.store(false, std::memory_order_release);
            pending_resize_ = true;
            return {{"state", "failed"}, {"error", err}};
        }
        pending_resize_ = false;
        if (val.contains("rig") && val["rig"].is_object()) {
            nlohmann::json cfg{
                {"token", active_token_.empty() ? "offline" : active_token_},
                {"rig", val["rig"]},
                {"domain", val.value("domain", nlohmann::json::array())},
                {"camera", val.value("camera", nlohmann::json::object())},
            };
            process_command_locked("configure", cfg);
        }
        if (val.contains("environment") && val["environment"].is_object()) {
            process_command_locked("setEnvironment", val["environment"]);
        }
        /* Offline deterministic video export always renders at 100% native resolution unless explicitly overridden. */
        quality_.upscale_mode = UpscaleMode::Native;
        quality_.render_scale = 1.0f;
        renderer_.upscaler().set_mode(UpscaleMode::Native);
        if (val.contains("quality") && val["quality"].is_object()) {
            process_command_locked("quality", val["quality"]);
        }

        /* R1.1 3D Export Camera FOV/Aspect Parity: preserve 100% of preview horizontal & vertical bounds. */
        std::string framing_mode = "native";
        if (val.contains("framingMode") && val["framingMode"].is_string()) {
            framing_mode = val["framingMode"].get<std::string>();
        } else if (val.contains("framing_mode") && val["framing_mode"].is_string()) {
            framing_mode = val["framing_mode"].get<std::string>();
        }
        float preview_aspect = 0.0f;
        if (val.contains("previewAspect") && val["previewAspect"].is_number()) {
            preview_aspect = val["previewAspect"].get<float>();
        } else if (val.contains("preview_aspect") && val["preview_aspect"].is_number()) {
            preview_aspect = val["preview_aspect"].get<float>();
        }
        const float export_aspect = static_cast<float>(offline_.width) / static_cast<float>(std::max(1u, offline_.height));
        if (framing_mode == "fit_preview" && preview_aspect > 0.05f) {
            navigator_.state.vertical_fov_radians = fit_preview_vertical_fov(
                navigator_.state.vertical_fov_radians, preview_aspect, export_aspect);
        }

        live_mode_ = true;
        nlohmann::json ready = {{"state", "ready"}, {"width", offline_.width}, {"height", offline_.height},
            {"encoding", renderer_.swapchain().is_hdr_active() ? "float16" : "rgba8"},
            {"framingMode", framing_mode},
            {"previewAspect", preview_aspect},
            {"exportAspect", export_aspect},
            {"effectiveVerticalFovRadians", navigator_.state.vertical_fov_radians}};
        if (val.value("nativeInterpolation", false)) {
            const auto runtime = !fsr_dll_dir_.empty()
                ? (path_from_utf8(fsr_dll_dir_) / "amd_fidelityfx_dx12.dll")
                : (path_from_utf8(resource_root_) / "resources" / "engine3d" / "fsr3" / "amd_fidelityfx_dx12.dll");
            if (quality_.upscale_mode != UpscaleMode::Native || quality_.render_scale != 1.0f) {
                err = "AMD FidelityFX interpolation requires native resolution for video export";
            } else {
                offline_.native_interpolation = renderer_.begin_offline_frame_generation(
                    runtime, offline_.hdr_white_nits, offline_.hdr_peak_nits, err);
            }
            ready["nativeInterpolation"] = offline_.native_interpolation;
            if (offline_.native_interpolation) {
                ready["nativeInterpolationProvider"] = renderer_.offline_frame_generation_version();
                ready["preservesRenderHistory"] = true;
            } else {
                ready["nativeInterpolationReason"] = err;
            }
        }
        if (val.value("packedHdr", false)) {
            offline_.packed_hdr = renderer_.begin_offline_hdr_packing(offline_.native_interpolation);
            ready["packedHdr"] = offline_.packed_hdr;
            if (offline_.packed_hdr) ready["encoding"] = "rgb10a2_pq";
        }
        return ready;
    }

    if (action == "step" || action == "advance") {
        if (!offline_.active.load(std::memory_order_acquire)) return {{"state", "failed"}, {"error", "No active offlineVideo job"}};
        offline_.generated_frame_bytes.clear();
        bool output_frame = val.value("render", false);
        bool advance_history = val.value("advanceHistory", false);
        if (advance_history && (output_frame || !offline_.native_interpolation || !val.contains("frame") ||
                                !val["frame"].is_number_integer())) {
            return {{"state", "failed"}, {"error", "Invalid offline temporal history request"}};
        }
        const bool collect_timing = output_frame && val.value("telemetry", false);
        const auto clock = [collect_timing] {
            return collect_timing ? std::chrono::steady_clock::now() : std::chrono::steady_clock::time_point{};
        };
        const auto elapsed_ms = [](auto from, auto to) {
            return std::chrono::duration<double, std::milli>(to - from).count();
        };
        const auto simulate_at = clock();
        const auto requested = val.value("frameGeneration", std::string{});
        OfflineFrameGeneration generation = OfflineFrameGeneration::None;
        if (!requested.empty()) {
            if (!offline_.native_interpolation || !output_frame ||
                (requested != "prepare" && requested != "interpolate")) {
                return {{"state", "failed"}, {"error", "Invalid offline frame generation request"}};
            }
            generation = requested == "prepare" ? OfflineFrameGeneration::Prepare : OfflineFrameGeneration::Interpolate;
            const auto right = val.value("frame", int64_t{0});
            if (generation == OfflineFrameGeneration::Interpolate &&
                (!val.contains("generatedFrame") || !val["generatedFrame"].is_number_integer() ||
                 right <= 0 || val["generatedFrame"].get<int64_t>() != right - 1)) {
                return {{"state", "failed"}, {"error", "An interpolated frame must immediately precede its right anchor"}};
            }
        }
        const double seconds = val.value("seconds", 0.0);
        const double show_seconds = val.value("showSeconds", seconds);
        const float dt = val.value("dt", 0.0f);
        const bool has_dmx = offline_.has_staged_dmx || (val.contains("data") && val["data"].is_string());
        if (val.contains("data") && val["data"].is_string()) {
            const auto raw = base64_decode(val["data"].get<std::string>());
            rig_.decode_targets(raw.data(), raw.size());
            offline_.has_staged_dmx = false;
        } else if (offline_.has_staged_dmx) {
            rig_.decode_targets(offline_.staged_dmx_bytes.data(), offline_.staged_dmx_bytes.size());
            offline_.has_staged_dmx = false;
        }
        rig_.advance_motion(dt);
        info_seconds_ = seconds;
        authored_seconds_ = show_seconds;
        has_authored_seconds_ = true;
        WeatherPoint wp_const{glm::vec3(env_.wind_xz.x, 0.0f, env_.wind_xz.y), env_.rain_mm_h, env_.wetness,
                              env_.fog_extinction, env_.cloud_cover, env_.gust_amplitude};
        const WeatherPoint wp = sample_weather(env_.weather_keys, wp_const, show_seconds);
        EnvironmentState eff_env = env_;
        eff_env.wind_xz = glm::vec2(wp.wind_m_s.x, wp.wind_m_s.z);
        eff_env.rain_mm_h = wp.rain_mm_h;
        eff_env.wetness = wp.wetness;
        eff_env.fog_extinction = wp.fog_extinction_per_m;
        eff_env.cloud_cover = wp.cloud_cover;
        eff_env.gust_amplitude = wp.gust_amplitude_m_s;
        last_look_ = sample_workspace_look(eff_env, wp.cloud_cover, show_seconds);
        const NozzleScreensaver no_screensaver;
        models_.update_poses(rig_, no_screensaver, true);
        if (dt > 0.0f) {
            simulation_.step(seconds, dt, rig_, models_, scene_assets_, no_screensaver, eff_env, last_look_,
                             navigator_.state, false, nullptr, static_cast<float>(offline_.height), show_seconds);
        }
        // The motion/depth inputs describe opaque surfaces. Active spray and other transparent effects
        // need the original render when optical flow could create an extra contour.
        const bool exact_for_transparency = advance_history && (simulation_.active_water_particles() != 0 ||
            !simulation_.fx_particles().empty() || !simulation_.water_contacts().empty());
        if (exact_for_transparency) {
            output_frame = true;
            advance_history = false;
        }
        const bool prepare_first_view = !offline_.visual_ready && seconds == 0.0;
        const bool unchanged_view = offline_.visual_ready && offline_.visual_seconds == seconds &&
            offline_.visual_show_seconds == show_seconds && !has_dmx && dt <= 0.0f && !scene_dirty_;
        const auto draw_at = clock();
        const bool pack_hdr = output_frame && offline_.packed_hdr && !val.value("linearReadback", false);
        if (advance_history || ((output_frame || prepare_first_view) &&
            (!unchanged_view || generation != OfflineFrameGeneration::None || pack_hdr))) {
            std::string err;
            if (!render_synchronous_locked(err, generation, pack_hdr, advance_history)) return {{"state", "failed"}, {"error", err}};
            if (!advance_history) {
                offline_.visual_ready = true;
                offline_.visual_seconds = seconds;
                offline_.visual_show_seconds = show_seconds;
            }
        }
        if (output_frame) {
            offline_.current_frame = val.value("frame", int64_t{0});
            uint32_t rw = 0, rh = 0;
            const auto read_at = clock();
            if (!renderer_.capture_raw_pixels(offline_.last_frame_bytes, offline_.last_frame_encoding, rw, rh, pack_hdr)) {
                return {{"state", "failed"}, {"error", "DX12 offline frame readback failed"}};
            }
            const auto hash_at = clock();
            offline_.last_frame_sha256 = sha256_hex(offline_.last_frame_bytes.data(), offline_.last_frame_bytes.size());
            const auto proof_at = clock();
            nlohmann::json result = {
                {"state", "frame"},
                {"frame", offline_.current_frame},
                {"width", rw},
                {"height", rh},
                {"encoding", offline_.last_frame_encoding},
                {"totalBytes", offline_.last_frame_bytes.size()},
                {"bytes", offline_.last_frame_bytes.size()},
                {"sha256", offline_.last_frame_sha256},
            };
            if (exact_for_transparency) result["exactFallback"] = true;
            if (collect_timing) {
                result["nativeTiming"] = {{"simulationMs", elapsed_ms(simulate_at, draw_at)},
                    {"renderSubmitMs", elapsed_ms(draw_at, read_at)}, {"readbackMs", elapsed_ms(read_at, hash_at)},
                    {"frameHashMs", elapsed_ms(hash_at, proof_at)}};
            }
            if (generation == OfflineFrameGeneration::Interpolate) {
                if (!renderer_.capture_generated_pixels(offline_.generated_frame_bytes, pack_hdr)) {
                    return {{"state", "failed"}, {"error", "DX12 generated-frame readback failed"}};
                }
                const auto generated_hash_at = clock();
                const auto& generated = offline_.generated_frame_bytes;
                result["interpolated"] = {{"frame", val["generatedFrame"]}, {"width", rw}, {"height", rh},
                    {"encoding", offline_.last_frame_encoding}, {"totalBytes", generated.size()},
                    {"sha256", sha256_hex(generated.data(), generated.size())}};
                if (collect_timing) {
                    result["nativeTiming"]["generatedReadbackMs"] = elapsed_ms(proof_at, generated_hash_at);
                    result["nativeTiming"]["generatedHashMs"] = elapsed_ms(generated_hash_at, clock());
                }
            }
            return result;
        }
        return {{"state", "stepped"}};
    }

    if (action == "chunk") {
        const size_t offset = val.value("offset", size_t{0});
        const size_t req_len = val.contains("bytes") ? val.value("bytes", size_t{524288}) : val.value("length", size_t{524288});
        const size_t max_bytes = std::min<size_t>(req_len, size_t{524288});
        if (offset >= offline_.last_frame_bytes.size()) {
            return {{"state", "failed"}, {"error", "Chunk offset out of range"}};
        }
        const size_t n = std::min(max_bytes, offline_.last_frame_bytes.size() - offset);
        const std::string b64 = base64_encode(offline_.last_frame_bytes.data() + offset, n);
        return {
            {"state", "chunk"},
            {"frame", offline_.current_frame},
            {"offset", offset},
            {"bytes", n},
            {"length", n},
            {"totalBytes", offline_.last_frame_bytes.size()},
            {"encoding", offline_.last_frame_encoding},
            {"base64", b64},
            {"data", b64},
        };
    }

    if (action == "status" || action == "proof") {
        return {
            {"state", offline_.active.load(std::memory_order_acquire) ? "ready" : "idle"},
            {"jobId", offline_.job_id},
            {"frame", offline_.current_frame},
            {"width", offline_.width},
            {"height", offline_.height},
            {"encoding", offline_.last_frame_encoding},
            {"totalBytes", offline_.last_frame_bytes.size()},
            {"sha256", offline_.last_frame_sha256},
        };
    }

    if (action == "finish" || action == "cancel" || action == "release") {
        offline_.active.store(false, std::memory_order_release);
        pending_resize_ = true;
        preview_cut_ = true;
        scene_dirty_ = true;
        simulation_.reset_timed_playback();
        offline_.last_frame_bytes.clear();
        offline_.generated_frame_bytes.clear();
        renderer_.end_offline_frame_generation();
        renderer_.end_offline_hdr_packing();
        live_mode_ = false;
        return {{"state", action == "cancel" ? "cancelled" : "finished"}};
    }

    return {{"state", offline_.active.load(std::memory_order_acquire) ? "active" : "idle"}};
}

void EngineSession::emit_viewport_ux_state_locked() {
    nlohmann::json st{
        {"tool", cad_.is_cad() ? "cad" : gizmo_.mode()},
        {"ortho", is_ortho_active_locked()},
        {"orthoOverride", ortho_override_},
        {"exportCameraView", export_camera_view_},
        {"lockCameraToView", lock_camera_to_view_},
        {"isolatedCount", isolated_ids_.size()},
        {"isolated", !isolated_ids_.empty()},
        {"selectionMode", selection_mode_},
        {"circleRadius", circle_select_.radius},
        {"renderMode", env_.render_mode == 1 ? "stylized_2d_graphic" : (env_.render_mode == 2 ? "anime_genshin" : "fantasy_aaa")},
        {"softKuwahara", env_.soft_kuwahara},
        {"transformSpace", default_local_space_ ? "local" : "world"},
        {"pivotMode", pivot_mode_},
        {"walkFly", navigator_.walk_fly_active()},
        {"walkFlySpeed", navigator_.walk_speed()},
        {"livePerformanceMode", quality_.live_performance_mode},
        {"ssrEnabled", quality_.ssr_enabled},
        {"underwaterInspect", underwater_inspect_},
        {"safeFrame", {
            {"enabled", safe_frame_.enabled},
            {"targetAspect", safe_frame_.target_aspect},
            {"passepartoutAlpha", safe_frame_.passepartout_alpha},
        }},
        {"overlays", {
            {"showOverlays", overlays_.show_overlays},
            {"showGrid", overlays_.show_grid},
            {"showAxisGizmo", overlays_.show_axis_gizmo},
            {"showGuides", overlays_.show_guides},
            {"showSelectionOutline", overlays_.show_selection_outline},
            {"showGizmos", overlays_.show_gizmos},
            {"showFrameTiming", overlays_.show_frame_timing},
        }},
        {"modalTransform", {
            {"active", modal_transform_.active},
            {"operation", modal_transform_.operation},
            {"axis", modal_transform_.axis},
            {"planeExclude", modal_transform_.plane_exclude},
            {"space", modal_transform_.local_space ? "local" : "world"},
            {"numeric", modal_transform_.numeric_buf},
            {"delta", {modal_transform_.current_delta.x, modal_transform_.current_delta.y, modal_transform_.current_delta.z}},
            {"angleDeg", modal_transform_.current_angle_deg},
            {"scale", modal_transform_.current_scale},
        }},
    };
    emit_event("viewportUxState", nlohmann::json::array({active_token_, st.dump()}));
}

int EngineSession::hit_test_axis_gizmo_locked(float x, float y, float cw, float ch) const {
    if (live_mode_ || !overlays_.show_overlays || !overlays_.show_axis_gizmo || cw < 140.0f || ch < 140.0f) {
        return -1;
    }
    const float orb_cx = cw - 56.0f;
    const float orb_cy = 56.0f;
    const float orb_r = 34.0f;
    if (std::hypot(x - orb_cx, y - orb_cy) > orb_r + 18.0f) return -1;

    const glm::mat3 rot(navigator_.state.view_matrix());
    const std::array<glm::vec3, 6> dirs{{
        {1.0f, 0.0f, 0.0f}, {-1.0f, 0.0f, 0.0f},
        {0.0f, 1.0f, 0.0f}, {0.0f, -1.0f, 0.0f},
        {0.0f, 0.0f, 1.0f}, {0.0f, 0.0f, -1.0f},
    }};
    int best_id = -1;
    float best_depth = -1e9f;
    for (int i = 0; i < 6; ++i) {
        const glm::vec3 v = rot * dirs[static_cast<size_t>(i)];
        const float sx = orb_cx + v.x * orb_r;
        const float sy = orb_cy - v.y * orb_r;
        const float hit_r = (i % 2 == 0) ? 12.0f : 10.0f;
        if (std::hypot(x - sx, y - sy) <= hit_r && v.z > best_depth) {
            best_depth = v.z;
            best_id = i;
        }
    }
    return best_id;
}

ModalTransformOverlay EngineSession::modal_transform_overlay_locked() const {
    const auto& modal = modal_transform_;
    if (!modal.active) return {};
    ModalTransformOverlay overlay;
    overlay.active = true;
    overlay.axis = modal.axis;
    overlay.plane_exclude = modal.plane_exclude;
    overlay.pivot = modal.pivot;
    overlay.operation = modal.operation;
    if (modal.local_space) overlay.axes = modal.local_axes;
    if (modal.axis >= 0 && modal.axis < 3) {
        overlay.axis_dir = overlay.axes[static_cast<size_t>(modal.axis)];
    }
    overlay.value = modal.operation == "scale" ? modal.current_scale :
        (modal.operation == "rotate" ? modal.current_angle_deg :
         (modal.axis >= 0 && !modal.plane_exclude ? glm::dot(modal.current_delta, overlay.axis_dir)
                                                 : glm::length(modal.current_delta)));
    return overlay;
}

bool EngineSession::begin_modal_transform_locked(const std::string& operation, float cx, float cy) {
    if (live_mode_) return false;
    if (modal_transform_.active) cancel_modal_transform_locked();

    ModalTransformState st{};
    st.operation = operation;
    st.local_space = default_local_space_;
    st.start_x = cx;
    st.start_y = cy;

    if (!gizmo_.selected_asset().empty()) {
        if (const auto* a = scene_assets_.find_interactive(gizmo_.selected_asset())) {
            st.asset_mode = true;
            st.asset_id = gizmo_.selected_asset();
            st.asset_orig_pos = a->position;
            st.asset_orig_rot = a->rotation_deg;
            st.asset_orig_scale = a->scale;
            st.pivot = (pivot_mode_ == "cursor") ? cursor_3d_ : a->position;
            const glm::mat3 r(a->world_matrix);
            for (int i = 0; i < 3; ++i) {
                const float len = glm::length(r[i]);
                st.local_axes[static_cast<size_t>(i)] = len > 1e-4f ? (r[i] / len) : glm::vec3(i == 0, i == 1, i == 2);
            }
        }
    } else if (!selected_visual_object_.empty()) {
        glm::vec3 vp{}, vr{};
        if (get_visual_object_pose_locked(selected_visual_object_.role, selected_visual_object_.id, vp, vr)) {
            st.visual_mode = true;
            st.visual_ref = selected_visual_object_;
            st.visual_orig_pos = vp;
            st.visual_orig_rot = vr;
            st.pivot = (pivot_mode_ == "cursor") ? cursor_3d_ : vp;
            const glm::mat3 r(mount_matrix_deg(vr));
            for (int i = 0; i < 3; ++i) {
                const float len = glm::length(r[i]);
                st.local_axes[static_cast<size_t>(i)] = len > 1e-4f ? (r[i] / len) : glm::vec3(i == 0, i == 1, i == 2);
            }
        } else {
            return false;
        }
    } else if (!selected_ids_.empty()) {
        glm::vec3 sum(0.0f);
        glm::vec3 active_anchor(0.0f);
        bool got_local = false;
        for (size_t i = 0; i < rig_.fixtures.size(); ++i) {
            if (selected_ids_.count(rig_.fixtures[i].id) == 0) continue;
            const auto& f = rig_.fixtures[i];
            st.orig_anchors.emplace_back(i, f.anchor);
            st.orig_fixtures.emplace_back(i, f.anchor, f.rotation_deg, f.mount);
            sum += f.anchor;
            active_anchor = f.anchor;
            if (!got_local) {
                const glm::mat3 m(f.mount);
                for (int ax = 0; ax < 3; ++ax) {
                    const float len = glm::length(m[ax]);
                    st.local_axes[static_cast<size_t>(ax)] = len > 1e-4f ? (m[ax] / len) : glm::vec3(ax == 0, ax == 1, ax == 2);
                }
                got_local = true;
            }
        }
        if (st.orig_anchors.empty()) return false;
        if (pivot_mode_ == "cursor") {
            st.pivot = cursor_3d_;
        } else if (pivot_mode_ == "active") {
            st.pivot = active_anchor;
        } else {
            st.pivot = sum / static_cast<float>(st.orig_anchors.size());
        }
    } else {
        return false;
    }

    st.active = true;
    modal_transform_ = std::move(st);
    emit_viewport_ux_state_locked();
    wake_render_loop();
    return true;
}

void EngineSession::update_modal_transform_locked(float cx, float cy, uint32_t modifiers) {
    if (!modal_transform_.active) return;
    const bool ctrl_snap = (modifiers & kModCtrl) != 0;
    const bool shift_fine = (modifiers & kModShift) != 0;
    const float fine = shift_fine ? 0.1f : 1.0f;

    bool has_num = false;
    float num_val = 0.0f;
    if (!modal_transform_.numeric_buf.empty() && modal_transform_.numeric_buf != "-" && modal_transform_.numeric_buf != ".") {
        try {
            num_val = std::stof(modal_transform_.numeric_buf);
            has_num = std::isfinite(num_val);
        } catch (...) {
            has_num = false;
        }
    }

    auto axis_dir = [&](int ax) -> glm::vec3 {
        if (ax < 0 || ax > 2) return glm::vec3(1.0f, 0.0f, 0.0f);
        if (modal_transform_.local_space) return modal_transform_.local_axes[static_cast<size_t>(ax)];
        return glm::vec3(ax == 0 ? 1.0f : 0.0f, ax == 1 ? 1.0f : 0.0f, ax == 2 ? 1.0f : 0.0f);
    };

    const float dx = cx - modal_transform_.start_x;
    const float dy = cy - modal_transform_.start_y;
    const float ch = std::max(1.0f, static_cast<float>(physical_h_) / std::max(0.5f, dpi_scale_));

    if (modal_transform_.operation == "move") {
        glm::vec3 delta(0.0f);
        if (has_num) {
            const int ax = modal_transform_.axis >= 0 ? modal_transform_.axis : 0;
            delta = axis_dir(ax) * num_val;
        } else {
            const float depth = std::max(1.0f, CameraNavigator::depth_of(navigator_.state, modal_transform_.pivot));
            glm::vec3 raw = CameraNavigator::pan_vector(navigator_.state, -dx * fine, -dy * fine, depth, ch);
            if (modal_transform_.axis >= 0 && modal_transform_.axis <= 2) {
                const glm::vec3 d = axis_dir(modal_transform_.axis);
                if (modal_transform_.plane_exclude) {
                    delta = raw - d * glm::dot(raw, d);
                } else {
                    delta = d * glm::dot(raw, d);
                }
            } else {
                delta = raw;
            }
            if (ctrl_snap) {
                const float step = std::max(0.05f, cad_.precision().grid_step);
                delta.x = std::round(delta.x / step) * step;
                delta.y = std::round(delta.y / step) * step;
                delta.z = std::round(delta.z / step) * step;
            }
        }
        modal_transform_.current_delta = delta;
        if (modal_transform_.asset_mode) {
            scene_assets_.set_asset_pose(modal_transform_.asset_id, modal_transform_.asset_orig_pos + delta, modal_transform_.asset_orig_rot);
        } else if (modal_transform_.visual_mode) {
            apply_visual_object_pose_locked(modal_transform_.visual_ref.role, modal_transform_.visual_ref.id,
                                            modal_transform_.visual_orig_pos + delta, modal_transform_.visual_orig_rot);
            gizmo_.set_selected_visual(modal_transform_.visual_ref.role, modal_transform_.visual_ref.id,
                                       modal_transform_.visual_orig_pos + delta, modal_transform_.visual_orig_rot);
        } else {
            for (const auto& [idx, orig] : modal_transform_.orig_anchors) {
                if (idx < rig_.fixtures.size()) {
                    rig_.fixtures[idx].anchor = orig + delta;
                    rig_.fixtures[idx].pose_dirty = true;
                }
            }
            models_.update_poses(rig_, screensaver_, true);
        }
    } else if (modal_transform_.operation == "rotate") {
        float deg = has_num ? num_val : (dx * 0.45f * fine);
        if (!has_num && ctrl_snap) {
            const float step = std::max(1.0f, cad_.precision().angle_step_deg);
            deg = std::round(deg / step) * step;
        }
        modal_transform_.current_angle_deg = deg;
        const int ax = modal_transform_.axis >= 0 ? modal_transform_.axis : 1;
        if (modal_transform_.asset_mode) {
            glm::vec3 rot = modal_transform_.asset_orig_rot;
            rot[ax] += deg;
            scene_assets_.set_asset_pose(modal_transform_.asset_id, modal_transform_.asset_orig_pos, rot);
        } else if (modal_transform_.visual_mode) {
            glm::vec3 rot = modal_transform_.visual_orig_rot;
            rot[ax] += deg;
            apply_visual_object_pose_locked(modal_transform_.visual_ref.role, modal_transform_.visual_ref.id,
                                            modal_transform_.visual_orig_pos, rot);
            gizmo_.set_selected_visual(modal_transform_.visual_ref.role, modal_transform_.visual_ref.id,
                                       modal_transform_.visual_orig_pos, rot);
        } else {
            const float rad = deg * kDegToRad;
            const glm::vec3 d = axis_dir(ax);
            const glm::mat4 r4 = glm::rotate(glm::mat4(1.0f), rad, d);
            const glm::mat3 rmat(r4);
            const bool individual_pivot = (pivot_mode_ == "individual");
            for (const auto& [idx, orig_pos, orig_rot, orig_mount] : modal_transform_.orig_fixtures) {
                if (idx < rig_.fixtures.size()) {
                    auto& f = rig_.fixtures[idx];
                    f.anchor = individual_pivot ? orig_pos : (modal_transform_.pivot + rmat * (orig_pos - modal_transform_.pivot));
                    glm::vec3 next_rot = orig_rot;
                    next_rot[ax] += deg;
                    f.rotation_deg = next_rot;
                    f.mount = r4 * orig_mount;
                    f.pose_dirty = true;
                }
            }
            models_.update_poses(rig_, screensaver_, true);
        }
    } else if (modal_transform_.operation == "scale") {
        float sc = has_num ? std::clamp(num_val, 0.05f, 20.0f) : std::clamp(1.0f + (dx - dy) * 0.005f * fine, 0.05f, 20.0f);
        if (!has_num && ctrl_snap) sc = std::max(0.1f, std::round(sc * 10.0f) * 0.1f);
        modal_transform_.current_scale = sc;
        if (modal_transform_.asset_mode) {
            scene_assets_.set_asset_scale(modal_transform_.asset_id, modal_transform_.asset_orig_scale * sc);
        } else if (!modal_transform_.visual_mode) {
            for (const auto& [idx, orig] : modal_transform_.orig_anchors) {
                if (idx < rig_.fixtures.size()) {
                    glm::vec3 off = orig - modal_transform_.pivot;
                    if (modal_transform_.axis >= 0 && modal_transform_.axis <= 2) {
                        const glm::vec3 d = axis_dir(modal_transform_.axis);
                        const float proj = glm::dot(off, d);
                        off = modal_transform_.plane_exclude
                                  ? (d * proj + (off - d * proj) * sc)
                                  : (off + d * (proj * (sc - 1.0f)));
                    } else {
                        off *= sc;
                    }
                    rig_.fixtures[idx].anchor = modal_transform_.pivot + off;
                    rig_.fixtures[idx].pose_dirty = true;
                }
            }
            models_.update_poses(rig_, screensaver_, true);
        }
    }
    scene_dirty_ = true;
    emit_viewport_ux_state_locked();
    wake_render_loop();
}

void EngineSession::commit_modal_transform_locked() {
    if (!modal_transform_.active) return;
    const ModalTransformState finished = modal_transform_;
    modal_transform_ = {};

    if (finished.asset_mode) {
        if (const auto* a = scene_assets_.find_interactive(finished.asset_id)) {
            nlohmann::json pose{
                {"position", {a->position.x, a->position.y, a->position.z}},
                {"rotation_deg", {a->rotation_deg.x, a->rotation_deg.y, a->rotation_deg.z}},
                {"scale", a->scale},
            };
            emit_event("sceneAssetPose", nlohmann::json::array({active_token_, finished.asset_id, pose.dump()}));
        }
    } else if (finished.visual_mode) {
        glm::vec3 vp{}, vr{};
        if (get_visual_object_pose_locked(finished.visual_ref.role, finished.visual_ref.id, vp, vr)) {
            emit_event("visualObjectTransformed", nlohmann::json::array({
                active_token_, finished.visual_ref.role, finished.visual_ref.id,
                nlohmann::json::array({vp.x, vp.y, vp.z}),
                nlohmann::json::array({vr.x, vr.y, vr.z})
            }));
        }
    } else {
        /* Restore live-previewed anchors/mounts and emit authoritative transform commit to Python project model. */
        for (const auto& [idx, orig_pos, orig_rot, orig_mount] : finished.orig_fixtures) {
            if (idx < rig_.fixtures.size()) {
                rig_.fixtures[idx].anchor = orig_pos;
                rig_.fixtures[idx].rotation_deg = orig_rot;
                rig_.fixtures[idx].mount = orig_mount;
                rig_.fixtures[idx].pose_dirty = true;
            }
        }
        models_.update_poses(rig_, screensaver_, true);
        if (finished.operation == "move") {
            if (finished.axis >= 0 && finished.axis <= 2 && !finished.plane_exclude && !finished.local_space) {
                const float d = finished.current_delta[finished.axis];
                emit_event("transform", nlohmann::json::array({active_token_, "commit", "move", finished.axis, d}));
            } else {
                emit_event("transformPlane", nlohmann::json::array({active_token_, "commit",
                    finished.current_delta.x, finished.current_delta.y, finished.current_delta.z}));
            }
        } else if (finished.operation == "rotate") {
            const int ax = finished.axis >= 0 ? finished.axis : 1;
            emit_event("transform", nlohmann::json::array({active_token_, "commit", "rotate", ax, finished.current_angle_deg * kDegToRad}));
        } else if (finished.operation == "scale") {
            nlohmann::json payload{
                {"operation", "scale"},
                {"scale", finished.current_scale},
                {"axis", finished.axis},
                {"planeExclude", finished.plane_exclude},
                {"space", finished.local_space ? "local" : "world"},
                {"pivot", {finished.pivot.x, finished.pivot.y, finished.pivot.z}},
            };
            emit_event("modalTransformCommit", nlohmann::json::array({active_token_, payload.dump()}));
        }
    }
    scene_dirty_ = true;
    emit_viewport_ux_state_locked();
    wake_render_loop();
}

void EngineSession::cancel_modal_transform_locked() {
    if (!modal_transform_.active) return;
    if (modal_transform_.asset_mode) {
        scene_assets_.set_asset_pose(modal_transform_.asset_id, modal_transform_.asset_orig_pos, modal_transform_.asset_orig_rot);
        scene_assets_.set_asset_scale(modal_transform_.asset_id, modal_transform_.asset_orig_scale);
    } else if (modal_transform_.visual_mode) {
        apply_visual_object_pose_locked(modal_transform_.visual_ref.role, modal_transform_.visual_ref.id,
                                        modal_transform_.visual_orig_pos, modal_transform_.visual_orig_rot);
        gizmo_.set_selected_visual(modal_transform_.visual_ref.role, modal_transform_.visual_ref.id,
                                   modal_transform_.visual_orig_pos, modal_transform_.visual_orig_rot);
    } else {
        for (const auto& [idx, orig_pos, orig_rot, orig_mount] : modal_transform_.orig_fixtures) {
            if (idx < rig_.fixtures.size()) {
                rig_.fixtures[idx].anchor = orig_pos;
                rig_.fixtures[idx].rotation_deg = orig_rot;
                rig_.fixtures[idx].mount = orig_mount;
                rig_.fixtures[idx].pose_dirty = true;
            }
        }
        models_.update_poses(rig_, screensaver_, true);
    }
    modal_transform_ = {};
    scene_dirty_ = true;
    emit_viewport_ux_state_locked();
    wake_render_loop();
}

bool EngineSession::recover_device_locked(std::string& out_error) {
    renderer_.invalidate_native_names();
    publish_native_names_change_locked();
    if (device_recovery_attempts_ >= 2u) {
        out_error = "DX12 device recovery limit exceeded";
        return false;
    }
    ++device_recovery_attempts_;
    const HRESULT reason = renderer_.device().device_removed_reason();
    std::fprintf(stderr, "DX12 Device Removed/Reset detected (0x%08lX); attempting clean recovery #%u...\n",
                 static_cast<unsigned long>(reason), device_recovery_attempts_);
    std::fflush(stderr);
    renderer_.shutdown();
    /* Clear cached GPU mesh/texture IDs so sync_meshes re-uploads cleanly on the new device. */
    models_.reset_gpu_mesh_ids();
    point_layout_asset_cache_.reset_gpu_mesh_ids();
    if (library_ghost_) library_ghost_->models.reset_gpu_mesh_ids();
    for (auto& [_, asset] : scene_assets_.entries()) {
        if (!asset.geometry) continue;
        for (auto& tex : asset.geometry->textures) tex.gpu_tex_id = 0;
        for (auto& sm : asset.geometry->submeshes) {
            sm.gpu_mesh_id = 0;
            for (auto& lod : sm.lod_levels) lod.gpu_mesh_id = 0;
        }
    }
    for (auto& proj : visual_scene_.projectors) proj.texture.gpu_tex_id = 0;
    for (auto& wall : visual_scene_.walls) {
        wall.gpu_mesh_id = 0;
        wall.texture.gpu_tex_id = 0;
    }
    HWND hwnd = headless_mode_ ? nullptr : reinterpret_cast<HWND>(static_cast<uintptr_t>(create_params_.hwnd));
    if (!renderer_.initialize(hwnd, preview_output_.x, preview_output_.y,
                              (create_params_.flags & WUBAIJI_CREATE_PREFER_WARP) != 0,
                              (create_params_.flags & WUBAIJI_CREATE_DEBUG_LAYER) != 0,
                              xess_dll_dir_, out_error, resource_root_,
                              env_.hdr_preview, fsr_dll_dir_)) {
        return false;
    }
    renderer_.upscaler().set_mode(quality_.upscale_mode);
    renderer_.upscaler().set_sharpness(quality_.rcas_sharpness);
    renderer_.sync_meshes(models_, &scene_assets_, &visual_scene_);
    if (point_layout_models_) renderer_.sync_meshes(point_layout_models_->models);
    if (library_ghost_) renderer_.sync_meshes(library_ghost_->models);
    meshes_dirty_ = false;
    pending_resize_ = false;
    preview_cut_ = true;
    scene_dirty_ = true;
    emit_event("deviceRecovered", nlohmann::json::array({static_cast<uint32_t>(reason), device_recovery_attempts_}));
    return true;
}

void EngineSession::cancel_imguizmo_locked() {
    if (gizmo_.imguizmo_dragging()) cancel_transform_gizmo_locked();
}

void EngineSession::cancel_transform_gizmo_locked() {
    if (!gizmo_.active()) return;
    std::vector<GizmoEvent> events;
    gizmo_.cancel(scene_assets_, events);
    cad_.set_measure_text("");
    dispatch_gizmo_events_locked(events);
    scene_dirty_ = true;
    wake_render_loop();
}

void EngineSession::dispatch_gizmo_events_locked(const std::vector<GizmoEvent>& events) {
    for (const auto& ev : events) {
        if (ev.kind == GizmoEvent::Kind::Axis) {
            emit_event("transform", nlohmann::json::array({active_token_, ev.phase, ev.operation, ev.axis, ev.delta}));
        } else if (ev.kind == GizmoEvent::Kind::Plane) {
            emit_event("transformPlane", nlohmann::json::array({active_token_, ev.phase, ev.plane_delta.x,
                ev.plane_delta.y, ev.plane_delta.z}));
        } else if (ev.kind == GizmoEvent::Kind::SceneAssetPose) {
            nlohmann::json pose{
                {"position", {ev.asset_pos.x, ev.asset_pos.y, ev.asset_pos.z}},
                {"rotation_deg", {ev.asset_rot_deg.x, ev.asset_rot_deg.y, ev.asset_rot_deg.z}},
            };
            if (const auto* a = scene_assets_.find(ev.asset_id)) pose["scale"] = a->scale;
            emit_event("sceneAssetPose", nlohmann::json::array({active_token_, ev.asset_id, pose.dump()}));
        } else if (ev.kind == GizmoEvent::Kind::VisualObjectPose) {
            apply_visual_object_pose_locked(ev.visual_role, ev.visual_id, ev.asset_pos, ev.asset_rot_deg);
            if (ev.phase == "commit") {
                emit_event("visualObjectTransformed", nlohmann::json::array({
                    active_token_, ev.visual_role, ev.visual_id,
                    nlohmann::json::array({ev.asset_pos.x, ev.asset_pos.y, ev.asset_pos.z}),
                    nlohmann::json::array({ev.asset_rot_deg.x, ev.asset_rot_deg.y, ev.asset_rot_deg.z})
                }));
            }
        }
    }
}

bool EngineSession::allow_view_cube_locked() const {
    return gizmo_.imguizmo_opted_in() && !headless_mode_ && !live_mode_ && !info_playing_ &&
        !cad_.is_cad() && !modal_transform_.active && !(export_camera_view_ && lock_camera_to_view_) &&
        overlays_.show_overlays && overlays_.show_axis_gizmo;
}

void EngineSession::cancel_view_cube_locked() {
    if (!view_cube_expected_camera_) return;
    renderer_.view_cube().cancel();
    view_cube_expected_camera_.reset();
}

void EngineSession::apply_view_cube_locked(const ViewCubeUpdate& update, double now) {
    if (update.camera) {
        navigator_.set_camera(*update.camera);
        view_cube_expected_camera_ = navigator_.state;
        navigator_.set_navigation_authored(true);
        last_camera_emit_due_ = now + 0.05;
        wake_render_loop();
    }
    const auto* face = view_cube_face_name(update.released_panel);
    if (face) emit_event("axisGizmoSnap", nlohmann::json::array({active_token_, face}));
}

bool EngineSession::begin_view_cube_locked(float x, float y, const ViewCubeFrame& frame) {
    const auto& visible = renderer_.presented_view_cube();
    if (!visible || !view_cube_contains(*visible, x, y)) return false;
    view_cube_owns_pointer_ = true;
    const bool current = visible->swapchain_generation == frame.swapchain_generation &&
        visible->width == frame.width && visible->height == frame.height &&
        same_view_cube_camera(visible->camera, frame.camera);
    if (current && allow_view_cube_locked() && !gizmo_.active() && drag_mode_ == DragMode::None &&
        renderer_.view_cube().begin(frame, x, y)) {
        view_cube_expected_camera_ = frame.camera;
    }
    return true;
}

bool EngineSession::route_owned_view_cube_locked(int32_t action, float x, float y, int32_t button, uint32_t buttons,
                                                 const ViewCubeFrame& frame, double now) {
    if (!view_cube_owns_pointer_) return false;
    if (action == WUBAIJI_INPUT_POINTER_DOWN && button == 0) {
        // Qt can lose the previous release during focus loss. A new left press can start normally.
        cancel_view_cube_locked();
        view_cube_owns_pointer_ = false;
        return false;
    }
    auto& cube = renderer_.view_cube();
    const bool current = view_cube_expected_camera_ && same_view_cube_camera(*view_cube_expected_camera_, frame.camera) &&
        allow_view_cube_locked();
    if (!current || action == WUBAIJI_INPUT_POINTER_CANCEL) cancel_view_cube_locked();
    if (current && action == WUBAIJI_INPUT_POINTER_MOVE) {
        constexpr uint32_t kLeftButton = 1u;
        if ((buttons & kLeftButton) != 0) apply_view_cube_locked(cube.move(frame, x, y), now);
        else cancel_view_cube_locked();
    }
    if (current && action == WUBAIJI_INPUT_POINTER_UP && button == 0) {
        apply_view_cube_locked(cube.end(frame, x, y), now);
    }
    if (!cube.active()) view_cube_expected_camera_.reset();
    if (action == WUBAIJI_INPUT_POINTER_CANCEL || (action == WUBAIJI_INPUT_POINTER_UP && button == 0)) {
        view_cube_owns_pointer_ = false;
    }
    return true;
}

void EngineSession::on_pointer(int32_t action, float x, float y, int32_t button, uint32_t buttons, uint32_t modifiers) {
    std::lock_guard<std::mutex> lk(state_mutex_);
    if (!renderer_.frame_gen().is_fast_passthrough()) {
        renderer_.frame_gen().on_input_sample(renderer_.frame_gen().current_present_id());
    }
    const double now = monotonic_now();
    bool graphic_brush_changed = false;
    if (action == WUBAIJI_INPUT_POINTER_MOVE && buttons == 0 && !live_mode_ && env_.render_mode == 1 &&
        !cad_.is_cad() && last_pointer_event_ >= 0.0 && now - last_pointer_event_ < 0.28) {
        // Use successive native viewport events, in logical pixels. No screen sampling or OS cursor polling.
        const glm::vec2 delta(x - last_pointer_x_, y - last_pointer_y_);
        const float length = glm::length(delta);
        if (length > 0.08f) {
            const float dt = static_cast<float>(std::max(0.004, now - last_pointer_event_));
            const glm::vec2 target = delta / length * std::min(1.0f, length / (650.0f * dt));
            const float mix = 1.0f - std::exp(-dt * 28.0f);
            graphic_brush_velocity_ = glm::mix(graphic_brush_velocity_, target, mix);
            graphic_brush_at_ = now;
            graphic_brush_changed = true;
        }
    } else {
        graphic_brush_changed = graphic_brush_at_ >= 0.0;
        graphic_brush_velocity_ = {};
        graphic_brush_at_ = -1.0;
    }
    last_pointer_event_ = action == WUBAIJI_INPUT_POINTER_CANCEL ? -1.0 : now;
    last_pointer_x_ = x;
    last_pointer_y_ = y;
    scene_dirty_ = true;
    if (action == WUBAIJI_INPUT_POINTER_CANCEL) clear_hover_preview_locked();
    if (graphic_brush_changed) wake_render_loop();
    screensaver_.poke(now, "input");
    const float cw = static_cast<float>(physical_w_) / dpi_scale_;
    const float ch = static_cast<float>(physical_h_) / dpi_scale_;
    const bool shift = (modifiers & kModShift) != 0;
    const bool ctrl = (modifiers & kModCtrl) != 0;
    const bool alt = (modifiers & kModAlt) != 0;
    const bool ortho = is_ortho_active_locked();
    if (!overlays_.show_overlays || !overlays_.show_gizmos || live_mode_ || info_playing_ || ortho) {
        cancel_imguizmo_locked();
    }
    const uint64_t swapchain_generation = renderer_.swapchain().presentation_generation();
    if (view_cube_owns_pointer_ && route_owned_view_cube_locked(action, x, y, button, buttons,
        ViewCubeFrame{navigator_.state, cw, ch, swapchain_generation}, now)) return;

    /* Blender Shift+` Walk/Fly mouse look (LMB/RMB confirms or exits cleanly) */
    if (navigator_.walk_fly_active()) {
        if (action == WUBAIJI_INPUT_POINTER_MOVE) {
            const float dx = x - drag_last_x_;
            const float dy = y - drag_last_y_;
            if (std::abs(dx) < 200.0f && std::abs(dy) < 200.0f && (dx != 0.0f || dy != 0.0f)) {
                navigator_.apply_walk_look(dx, dy);
                navigator_.set_navigation_authored(true);
                last_camera_emit_due_ = now + 0.12;
                wake_render_loop();
            }
            drag_last_x_ = x;
            drag_last_y_ = y;
            return;
        }
        if (action == WUBAIJI_INPUT_POINTER_DOWN && (button == 0 || button == 2)) {
            navigator_.set_walk_fly(false);
            walk_fly_keys_.clear();
            emit_viewport_ux_state_locked();
            wake_render_loop();
            return;
        }
        return;
    }

    /* Modal G/R/S transform intercepts pointer move / LMB confirm / RMB cancel */
    if (modal_transform_.active) {
        if (action == WUBAIJI_INPUT_POINTER_MOVE) {
            update_modal_transform_locked(x, y, modifiers);
        } else if (action == WUBAIJI_INPUT_POINTER_DOWN) {
            if (button == 0) commit_modal_transform_locked();
            else cancel_modal_transform_locked();
        } else if (action == WUBAIJI_INPUT_POINTER_CANCEL) {
            cancel_modal_transform_locked();
        }
        return;
    }

    if (action == WUBAIJI_INPUT_POINTER_DOWN) {
        DragMode mode = DragMode::None;
        if (button == 0) {
            if (held_nav_key_ == "Digit1") mode = DragMode::Pan;
            else if (held_nav_key_ == "Digit2") mode = DragMode::Dolly;
            else if (held_nav_key_ == "Digit3" || alt) mode = DragMode::Orbit;
            else mode = DragMode::Select;
        } else if (button == 1) {
            mode = alt ? DragMode::Pan : DragMode::Orbit;
        } else if (button == 2) {
            mode = alt ? DragMode::Dolly : DragMode::Pan;
        }

        auto hit_ground = [&](float px, float py, glm::vec3& out_pt) -> bool {
            const float aspect = cw / std::max(1.0f, ch);
            const Ray ray = unproject_cursor_ray(px, py, cw, ch, navigator_.state.view_matrix(),
                                                 navigator_.state.projection_matrix(aspect, ortho));
            if (std::abs(ray.direction.y) <= 1e-6f) return false;
            const float stage_y = active_stage_y_locked();
            const float t = (stage_y - ray.origin.y) / ray.direction.y;
            if (t <= 0.0f || t > 5000.0f) return false;
            out_pt = ray.at(t);
            return true;
        };

        /* RMB exits active Circle Select mode (Blender parity) */
        if (button == 2 && selection_mode_ == "circle") {
            selection_mode_ = "marquee";
            circle_select_.active = false;
            emit_viewport_ux_state_locked();
            wake_render_loop();
            return;
        }

        if (mode == DragMode::Select && !live_mode_) {
            /* 0. Top-right Orientation Axis Gizmo Orb click -> snap view */
            const bool cube_visible = renderer_.presented_view_cube().has_value();
            if (cube_visible && begin_view_cube_locked(x, y, ViewCubeFrame{navigator_.state, cw, ch,
                swapchain_generation})) return;
            const int hit_orb = cube_visible ? -1 : hit_test_axis_gizmo_locked(x, y, cw, ch);
            if (hit_orb >= 0) {
                float target_yaw = navigator_.state.yaw_radians;
                float target_pitch = navigator_.state.pitch_radians;
                const char* axis_names[6] = {"+X", "-X", "+Y", "-Y", "+Z", "-Z"};
                if (hit_orb == 0) { target_yaw = kPi * 0.5f; target_pitch = 0.0f; }
                else if (hit_orb == 1) { target_yaw = -kPi * 0.5f; target_pitch = 0.0f; }
                else if (hit_orb == 2) { target_yaw = 0.0f; target_pitch = kPitchLimit; }
                else if (hit_orb == 3) { target_yaw = 0.0f; target_pitch = -kPitchLimit; }
                else if (hit_orb == 4) { target_yaw = 0.0f; target_pitch = 0.0f; }
                else if (hit_orb == 5) { target_yaw = kPi; target_pitch = 0.0f; }
                navigator_.set_navigation_authored(true);
                navigator_.move_to({navigator_.state.target, navigator_.state.distance, target_yaw, target_pitch});
                last_camera_emit_due_ = now + 0.05;
                emit_event("axisGizmoSnap", nlohmann::json::array({active_token_, axis_names[hit_orb]}));
                wake_render_loop();
                return;
            }
            /* 0b. Circle Select or Lasso Select mode */
            if (selection_mode_ == "circle") {
                drag_mode_ = DragMode::CircleSelect;
                circle_select_.active = true;
                circle_select_.cx = x;
                circle_select_.cy = y;
                const auto ids = navigator_.pick_fixtures_circle(x, y, circle_select_.radius, cw, ch, ortho, rig_, &isolated_ids_, &models_);
                if (!ids.empty()) {
                    emit_event("gesture", nlohmann::json::array({active_token_, nlohmann::json(ids).dump(), ctrl, true /* additive */, true}));
                }
                wake_render_loop();
                return;
            }
            if (selection_mode_ == "lasso") {
                drag_mode_ = DragMode::LassoSelect;
                drag_start_x_ = drag_last_x_ = x;
                drag_start_y_ = drag_last_y_ = y;
                drag_moved_ = false;
                lasso_select_.active = true;
                lasso_select_.points.clear();
                lasso_select_.points.emplace_back(x, y);
                wake_render_loop();
                return;
            }
            /* 1. SelectionHandle grip above selected devices */
            glm::vec2 handle_xy{0.0f};
            if (compute_selection_handle_locked(handle_xy) &&
                std::hypot(x - handle_xy.x, y - handle_xy.y) <= 18.0f) {
                glm::vec3 start_world{0.0f};
                if (hit_ground(x, y, start_world)) {
                    handle_start_world_ = start_world;
                    handle_orig_anchors_.clear();
                    for (size_t i = 0; i < rig_.fixtures.size(); ++i) {
                        if (selected_ids_.count(rig_.fixtures[i].id) > 0) {
                            handle_orig_anchors_.emplace_back(i, rig_.fixtures[i].anchor);
                        }
                    }
                    if (!handle_orig_anchors_.empty()) {
                        drag_mode_ = DragMode::Handle;
                        drag_start_x_ = drag_last_x_ = x;
                        drag_start_y_ = drag_last_y_ = y;
                        drag_moved_ = false;
                        handle_over_curve_ = false;
                        marquee_.active = false;
                        wake_render_loop();
                        return;
                    }
                }
            }
            /* 2. 3D Transform Gizmo */
            std::vector<GizmoEvent> evs;
            if (gizmo_.pointer_down(x, y, cw, ch, navigator_.state, ortho, rig_, scene_assets_, swapchain_generation, evs)) {
                dispatch_gizmo_events_locked(evs);
                wake_render_loop();
                return;
            }
        } else {
            cancel_transform_gizmo_locked();
        }

        drag_mode_ = mode;
        drag_start_x_ = drag_last_x_ = x;
        drag_start_y_ = drag_last_y_ = y;
        drag_moved_ = false;
        marquee_.active = false;

        if (mode != DragMode::Select && mode != DragMode::None) {
            const auto hit = navigator_.scene_point(x, y, cw, ch, ortho, rig_, models_, scene_assets_, active_stage_y_locked());
            if (mode == DragMode::Pan) {
                drag_pan_depth_ = hit.has_value() ? CameraNavigator::depth_of(navigator_.state, *hit) : navigator_.state.distance;
            } else if (mode == DragMode::Orbit) {
                drag_pivot_ = hit;
            } else {
                drag_pivot_ = hit.value_or(navigator_.state.target);
            }
        }
        wake_render_loop();
        return;
    }

    if (action == WUBAIJI_INPUT_POINTER_MOVE) {
        cad_.set_hover(x, y);
        if (selection_mode_ == "circle") {
            circle_select_.active = true;
            circle_select_.cx = x;
            circle_select_.cy = y;
        }
        if (gizmo_.active()) {
            std::vector<GizmoEvent> evs;
            std::string measure;
            gizmo_.pointer_move(x, y, cw, ch, shift || ctrl, navigator_.state, ortho, cad_, scene_assets_,
                                swapchain_generation, evs, measure);
            cad_.set_measure_text(measure);
            dispatch_gizmo_events_locked(evs);
            wake_render_loop();
            return;
        }
        if (drag_mode_ == DragMode::None) {
            const int prev_orb = hovered_axis_orb_;
            hovered_axis_orb_ = renderer_.presented_view_cube() ? -1 : hit_test_axis_gizmo_locked(x, y, cw, ch);
            const GizmoHandle prev_gh = gizmo_.hover_handle();
            if (!live_mode_ && overlays_.show_overlays && overlays_.show_gizmos && gizmo_.enabled()) {
                gizmo_.set_hover_handle(gizmo_.hit_test(x, y, cw, ch, navigator_.state, ortho, rig_, scene_assets_));
            } else {
                gizmo_.set_hover_handle(GizmoHandle::None);
            }
            std::string next_hov_fix;
            VisualObjectRef next_hov_vis{};
            if (move_tool_hover_preview_ && !live_mode_ && hovered_axis_orb_ < 0
                && gizmo_.hover_handle() == GizmoHandle::None) {
                if (selection_mode_ == "circle") {
                    update_live_preselection_locked(x, y, cw, ch, ortho, modifiers);
                } else {
                    clear_live_preselection_locked();
                    if (categories_.lights) {
                        const auto hids = navigator_.pick_fixtures(x, y, x, y, true, cw, ch, ortho, rig_, models_, &isolated_ids_);
                        if (!hids.empty()) next_hov_fix = hids.front();
                    }
                    if (next_hov_fix.empty()) next_hov_vis = pick_visual_object_locked(x, y, cw, ch, ortho);
                }
            }
            const bool hov_changed = (next_hov_fix != hovered_fixture_id_) || !(next_hov_vis == hovered_visual_object_);
            hovered_fixture_id_ = std::move(next_hov_fix);
            hovered_visual_object_ = std::move(next_hov_vis);
            if (hovered_axis_orb_ != prev_orb || gizmo_.hover_handle() != prev_gh || hov_changed || selection_mode_ == "circle") {
                wake_render_loop();
            }
            return;
        }
        if (drag_mode_ == DragMode::CircleSelect) {
            update_live_preselection_locked(x, y, cw, ch, ortho, modifiers);
            const auto ids = navigator_.pick_fixtures_circle(x, y, circle_select_.radius, cw, ch, ortho, rig_, &isolated_ids_, &models_);
            if (!ids.empty()) {
                emit_event("gesture", nlohmann::json::array({active_token_, nlohmann::json(ids).dump(), ctrl, true, true}));
            }
            wake_render_loop();
            return;
        }
        if (drag_mode_ == DragMode::LassoSelect) {
            if (lasso_select_.points.empty() ||
                std::hypot(x - lasso_select_.points.back().x, y - lasso_select_.points.back().y) >= 4.0f) {
                lasso_select_.points.emplace_back(x, y);
                if (lasso_select_.points.size() >= 3) drag_moved_ = true;
            }
            update_live_preselection_locked(x, y, cw, ch, ortho, modifiers);
            wake_render_loop();
            return;
        }
        if (drag_mode_ == DragMode::Handle) {
            if (std::hypot(x - drag_start_x_, y - drag_start_y_) > 4.0f) drag_moved_ = true;
            if (drag_moved_) {
                const float aspect = cw / std::max(1.0f, ch);
                const Ray ray = unproject_cursor_ray(x, y, cw, ch, navigator_.state.view_matrix(),
                                                     navigator_.state.projection_matrix(aspect, ortho));
                if (std::abs(ray.direction.y) > 1e-6f) {
                    const float t = (active_stage_y_locked() - ray.origin.y) / ray.direction.y;
                    if (t > 0.0f && t < 5000.0f) {
                        const glm::vec3 at = ray.at(t);
                        const float ddx = at.x - handle_start_world_.x;
                        const float ddz = at.z - handle_start_world_.z;
                        for (const auto& [idx, orig] : handle_orig_anchors_) {
                            if (idx < rig_.fixtures.size()) {
                                rig_.fixtures[idx].anchor = glm::vec3(orig.x + ddx, orig.y, orig.z + ddz);
                            }
                        }
                        models_.update_poses(rig_, screensaver_, true);
                        handle_over_curve_ = !find_topview_shape_at_locked(x, y).is_null();
                    }
                }
            }
            drag_last_x_ = x;
            drag_last_y_ = y;
            wake_render_loop();
            return;
        }
        const float dx = x - drag_last_x_;
        const float dy = y - drag_last_y_;
        drag_last_x_ = x;
        drag_last_y_ = y;
        if (drag_mode_ != DragMode::Select && (dx != 0.0f || dy != 0.0f)) {
            navigator_.set_navigation_authored(true);
            last_camera_emit_due_ = now + 0.12;
        }
        if (drag_mode_ == DragMode::Select) {
            if (std::abs(x - drag_start_x_) + std::abs(y - drag_start_y_) >= 4.0f) drag_moved_ = true;
            if (drag_moved_) {
                marquee_.active = true;
                marquee_.left = std::min(x, drag_start_x_);
                marquee_.top = std::min(y, drag_start_y_);
                marquee_.width = std::abs(x - drag_start_x_);
                marquee_.height = std::abs(y - drag_start_y_);
                update_live_preselection_locked(x, y, cw, ch, ortho, modifiers);
            }
        } else if (drag_mode_ == DragMode::Orbit) {
            navigator_.add_orbit(drag_pivot_, -dx * CameraNavigator::kRotatePerPixel, dy * CameraNavigator::kRotatePerPixel);
        } else if (drag_mode_ == DragMode::Pan) {
            navigator_.add_pan(CameraNavigator::pan_vector(navigator_.state, dx, dy, drag_pan_depth_, ch));
        } else if (drag_mode_ == DragMode::Dolly) {
            navigator_.add_dolly(drag_pivot_.value_or(navigator_.state.target), -(dx - dy) * CameraNavigator::kDragDolly);
        }
        wake_render_loop();
        return;
    }

    if (action == WUBAIJI_INPUT_POINTER_UP || action == WUBAIJI_INPUT_POINTER_CANCEL) {
        if (gizmo_.active()) {
            if (action == WUBAIJI_INPUT_POINTER_CANCEL ||
                !gizmo_.release_imguizmo(x, y, cw, ch, navigator_.state, swapchain_generation)) {
                cancel_transform_gizmo_locked();
            } else {
                std::vector<GizmoEvent> evs;
                std::string measure;
                gizmo_.pointer_up(scene_assets_, evs, measure);
                cad_.set_measure_text(measure);
                dispatch_gizmo_events_locked(evs);
                wake_render_loop();
            }
            return;
        }
        const DragMode finished = drag_mode_;
        const bool single = !drag_moved_;
        const float sx = drag_start_x_, sy = drag_start_y_;
        drag_mode_ = DragMode::None;
        marquee_.active = false;
        clear_live_preselection_locked();

        if (finished == DragMode::Handle) {
            /* Always restore live-previewed anchors; Python commits authoritative 3D-owned coordinates. */
            for (const auto& [idx, orig] : handle_orig_anchors_) {
                if (idx < rig_.fixtures.size()) rig_.fixtures[idx].anchor = orig;
            }
            handle_orig_anchors_.clear();
            handle_over_curve_ = false;
            models_.update_poses(rig_, screensaver_, true);

            if (action == WUBAIJI_INPUT_POINTER_UP) {
                if (single) {
                    emit_event("selectionHandle", nlohmann::json::array({active_token_, nlohmann::json{{"action", "menu"}}.dump()}));
                } else {
                    const float aspect = cw / std::max(1.0f, ch);
                    const Ray ray = unproject_cursor_ray(x, y, cw, ch, navigator_.state.view_matrix(),
                                                         navigator_.state.projection_matrix(aspect, cad_.is_cad()));
                    if (std::abs(ray.direction.y) > 1e-6f) {
                        const float t = (active_stage_y_locked() - ray.origin.y) / ray.direction.y;
                        if (t > 0.0f && t < 5000.0f) {
                            const glm::vec3 at = ray.at(t);
                            const nlohmann::json curve = find_topview_shape_at_locked(x, y);
                            nlohmann::json payload{
                                {"action", "drop"},
                                {"dx", at.x - handle_start_world_.x},
                                {"dz", at.z - handle_start_world_.z},
                                {"curve", curve},
                            };
                            emit_event("selectionHandle", nlohmann::json::array({active_token_, payload.dump()}));
                        }
                    }
                }
            }
            wake_render_loop();
            return;
        }

        if (finished == DragMode::CircleSelect) {
            wake_render_loop();
            return;
        }

        if (finished == DragMode::LassoSelect) {
            const auto poly = lasso_select_.points;
            lasso_select_.active = false;
            lasso_select_.points.clear();
            if (action == WUBAIJI_INPUT_POINTER_UP && poly.size() >= 3) {
                const auto ids = navigator_.pick_fixtures_lasso(poly, cw, ch, ortho, rig_, &isolated_ids_, &models_);
                emit_event("gesture", nlohmann::json::array({active_token_, nlohmann::json(ids).dump(), ctrl, shift, true}));
            }
            wake_render_loop();
            return;
        }

        if (finished == DragMode::Select && action == WUBAIJI_INPUT_POINTER_UP) {
            std::vector<std::string> ids;
            if (categories_.lights) {
                if (single) {
                    const auto stack = navigator_.pick_fixtures_depth_sorted(x, y, cw, ch, ortho, rig_, models_, &isolated_ids_);
                    if (stack.size() > 1 && std::hypot(x - last_click_xy_.x, y - last_click_xy_.y) <= 3.0f &&
                        stack == last_click_stack_) {
                        last_click_cycle_index_ = (last_click_cycle_index_ + 1u) % stack.size();
                    } else {
                        last_click_xy_ = glm::vec2(x, y);
                        last_click_stack_ = stack;
                        last_click_cycle_index_ = 0u;
                    }
                    if (!stack.empty()) ids.push_back(stack[last_click_cycle_index_]);
                } else {
                    last_click_stack_.clear();
                    ids = navigator_.pick_fixtures(sx, sy, x, y, false, cw, ch, ortho, rig_, models_, &isolated_ids_);
                }
            }
            if (single && ids.empty()) {
                const VisualObjectRef vhit = pick_visual_object_locked(x, y, cw, ch, ortho);
                if (!vhit.empty()) {
                    glm::vec3 vp{}, vr{};
                    if (get_visual_object_pose_locked(vhit.role, vhit.id, vp, vr)) {
                        selected_visual_object_ = vhit;
                        gizmo_.set_selected_visual(vhit.role, vhit.id, vp, vr);
                        selected_ids_.clear();
                    }
                    emit_event("visualObjectSelected", nlohmann::json::array({active_token_, vhit.role, vhit.id}));
                } else {
                    if (!selected_visual_object_.empty()) {
                        selected_visual_object_ = {};
                        gizmo_.clear_selected_visual();
                        emit_event("visualObjectSelected", nlohmann::json::array({active_token_, "", ""}));
                    }
                    const float aspect = cw / std::max(1.0f, ch);
                    const Ray ray = unproject_cursor_ray(x, y, cw, ch, navigator_.state.view_matrix(),
                                                         navigator_.state.projection_matrix(aspect, ortho));
                    const std::string picked_model = categories_.models ? scene_assets_.pick(ray) : std::string{};
                    gizmo_.set_selected_asset(picked_model);
                    emit_event("sceneAssetSelected", nlohmann::json::array({active_token_, picked_model}));
                }
            } else if (!ids.empty()) {
                if (!gizmo_.selected_asset().empty()) {
                    gizmo_.set_selected_asset("");
                    emit_event("sceneAssetSelected", nlohmann::json::array({active_token_, ""}));
                }
                if (!selected_visual_object_.empty()) {
                    selected_visual_object_ = {};
                    gizmo_.clear_selected_visual();
                    emit_event("visualObjectSelected", nlohmann::json::array({active_token_, "", ""}));
                }
            }
            emit_event("gesture", nlohmann::json::array({active_token_, nlohmann::json(ids).dump(), ctrl, shift, !single}));
        }
        wake_render_loop();
    }
}

void EngineSession::on_wheel(float x, float y, float angle_delta_y, uint32_t /*modifiers*/) {
    std::lock_guard<std::mutex> lk(state_mutex_);
    const double now = monotonic_now();
    screensaver_.poke(now, "input");
    cancel_imguizmo_locked();
    cancel_view_cube_locked();
    if (navigator_.walk_fly_active()) {
        const float notches = std::clamp(angle_delta_y / 120.0f, -4.0f, 4.0f);
        navigator_.adjust_walk_speed(notches);
        emit_viewport_ux_state_locked();
        wake_render_loop();
        return;
    }
    if (selection_mode_ == "circle" && circle_select_.active) {
        const float notches = std::clamp(angle_delta_y / 120.0f, -4.0f, 4.0f);
        circle_select_.radius = std::clamp(circle_select_.radius + notches * 6.0f, 12.0f, 240.0f);
        scene_dirty_ = true;
        emit_viewport_ux_state_locked();
        wake_render_loop();
        return;
    }
    cancel_transform_gizmo_locked();
    const float cw = static_cast<float>(physical_w_) / dpi_scale_;
    const float ch = static_cast<float>(physical_h_) / dpi_scale_;
    const auto pt = navigator_.scene_point(x, y, cw, ch, is_ortho_active_locked(), rig_, models_, scene_assets_, active_stage_y_locked());
    const float notches = std::clamp(-angle_delta_y / 120.0f, -4.0f, 4.0f);
    if (notches != 0.0f) {
        navigator_.set_navigation_authored(true);
        navigator_.add_dolly(pt.value_or(navigator_.state.target), notches * CameraNavigator::kWheelStep);
        last_camera_emit_due_ = now + 0.12;
        wake_render_loop();
    }
}

void EngineSession::on_key(bool pressed, const std::string& code, uint32_t modifiers, bool is_repeat) {
    std::lock_guard<std::mutex> lk(state_mutex_);
    const double now = monotonic_now();
    screensaver_.poke(now, "input");
    const bool shift = (modifiers & kModShift) != 0;
    const bool ctrl = (modifiers & kModCtrl) != 0;

    auto walk_mask_for = [](const std::string& c) -> uint32_t {
        if (c == "KeyW") return CameraNavigator::kWalkForward;
        if (c == "KeyS") return CameraNavigator::kWalkBack;
        if (c == "KeyA") return CameraNavigator::kWalkLeft;
        if (c == "KeyD") return CameraNavigator::kWalkRight;
        if (c == "KeyE") return CameraNavigator::kWalkUp;
        if (c == "KeyQ") return CameraNavigator::kWalkDown;
        if (c == "ShiftLeft" || c == "ShiftRight") return CameraNavigator::kWalkFast;
        return 0u;
    };
    if (!pressed) {
        if (held_nav_key_ == code) held_nav_key_.clear();
        walk_fly_keys_.erase(code);
        if (const uint32_t m = walk_mask_for(code)) navigator_.set_walk_key(m, false);
        return;
    }
    if (navigator_.walk_fly_active()) {
        if (code == "Escape" || (shift && code == "Backquote")) {
            navigator_.set_walk_fly(false);
            walk_fly_keys_.clear();
            emit_viewport_ux_state_locked();
            wake_render_loop();
            return;
        }
        if (const uint32_t m = walk_mask_for(code)) {
            walk_fly_keys_.insert(code);
            navigator_.set_walk_key(m, true);
            wake_render_loop();
            return;
        }
    }
    if (shift && code == "Backquote" && !is_repeat && !modal_transform_.active) {
        navigator_.set_walk_fly(!navigator_.walk_fly_active());
        if (!navigator_.walk_fly_active()) walk_fly_keys_.clear();
        drag_last_x_ = last_pointer_x_;
        drag_last_y_ = last_pointer_y_;
        emit_viewport_ux_state_locked();
        wake_render_loop();
        return;
    }
    if (code == "Digit1" || code == "Digit2" || code == "Digit3") {
        if (!modal_transform_.active) {
            held_nav_key_ = code;
            return;
        }
    }
    if (is_repeat) return;

    /* Modal G/R/S keyboard handling: X/Y/Z axis + Local/World cycle + Shift plane + Numeric + Enter/Esc */
    if (modal_transform_.active) {
        if (code == "Escape") {
            cancel_modal_transform_locked();
            return;
        }
        if (code == "Enter" || code == "NumpadEnter") {
            commit_modal_transform_locked();
            return;
        }
        if (code == "KeyX" || code == "KeyY" || code == "KeyZ") {
            const int req = (code == "KeyX") ? 0 : ((code == "KeyY") ? 1 : 2);
            if (modal_transform_.axis != req || modal_transform_.plane_exclude != shift) {
                modal_transform_.axis = req;
                modal_transform_.plane_exclude = shift;
                modal_transform_.local_space = false;
            } else if (!modal_transform_.local_space) {
                modal_transform_.local_space = true;
            } else {
                modal_transform_.axis = -1;
                modal_transform_.plane_exclude = false;
                modal_transform_.local_space = default_local_space_;
            }
            update_modal_transform_locked(last_pointer_x_, last_pointer_y_, modifiers);
            return;
        }
        if (code == "Backspace") {
            if (!modal_transform_.numeric_buf.empty()) modal_transform_.numeric_buf.pop_back();
            update_modal_transform_locked(last_pointer_x_, last_pointer_y_, modifiers);
            return;
        }
        char ch_digit = '\0';
        if (code.rfind("Digit", 0) == 0 && code.size() == 6) ch_digit = code[5];
        else if (code.rfind("Numpad", 0) == 0 && code.size() == 7 && std::isdigit(static_cast<unsigned char>(code[6]))) ch_digit = code[6];
        else if (code == "Period" || code == "NumpadDecimal") ch_digit = '.';
        else if (code == "Minus" || code == "NumpadSubtract") ch_digit = '-';
        if (ch_digit != '\0') {
            if (ch_digit == '-') {
                if (!modal_transform_.numeric_buf.empty() && modal_transform_.numeric_buf.front() == '-') {
                    modal_transform_.numeric_buf.erase(modal_transform_.numeric_buf.begin());
                } else {
                    modal_transform_.numeric_buf.insert(modal_transform_.numeric_buf.begin(), '-');
                }
            } else if (ch_digit != '.' || modal_transform_.numeric_buf.find('.') == std::string::npos) {
                if (modal_transform_.numeric_buf.size() < 12) modal_transform_.numeric_buf.push_back(ch_digit);
            }
            update_modal_transform_locked(last_pointer_x_, last_pointer_y_, modifiers);
            return;
        }
        return;
    }

    const float aspect = static_cast<float>(physical_w_) / static_cast<float>(std::max(1u, physical_h_));
    if (code == "KeyH") {
        navigator_.frame_fixtures(rig_, selected_ids_, false, aspect, true);
        last_camera_emit_due_ = now + 0.05;
        wake_render_loop();
        return;
    }
    /* Frame Selected: KeyF / KeyO / Numpad . */
    if ((code == "KeyF" && !ctrl) || code == "KeyO" || code == "NumpadDecimal") {
        process_command_locked("focusSelection", nullptr);
        wake_render_loop();
        return;
    }
    /* Blender Period: cycle transform Pivot Mode (median -> individual -> active -> cursor) */
    if (code == "Period" && !ctrl && !shift) {
        process_command_locked("setPivotMode", "cycle");
        wake_render_loop();
        return;
    }
    /* Blender Numpad 5: Ortho / Perspective toggle */
    if (code == "Numpad5") {
        process_command_locked("toggleOrtho", nullptr);
        wake_render_loop();
        return;
    }
    /* Blender Numpad 0: Export Camera View + Safe-Frame gate toggle */
    if (code == "Numpad0") {
        process_command_locked("toggleExportCameraView", nullptr);
        wake_render_loop();
        return;
    }
    /* Blender /: Isolate Selected toggle */
    if (code == "Slash" || code == "NumpadDivide") {
        process_command_locked("toggleIsolateSelected", nullptr);
        wake_render_loop();
        return;
    }
    /* Blender Selection Modes: B (Box/Marquee), C (Circle), L (Lasso) */
    if (code == "KeyB" && !ctrl) {
        process_command_locked("setSelectionMode", "marquee");
        wake_render_loop();
        return;
    }
    if (code == "KeyC" && !ctrl) {
        process_command_locked("setSelectionMode", selection_mode_ == "circle" ? "marquee" : "circle");
        wake_render_loop();
        return;
    }
    if (code == "KeyL" && !ctrl) {
        process_command_locked("setSelectionMode", selection_mode_ == "lasso" ? "marquee" : "lasso");
        wake_render_loop();
        return;
    }
    /* Standard orthographic Numpad 7/1/3 views */
    if (code == "Numpad7") {
        navigator_.set_navigation_authored(true);
        navigator_.move_to({navigator_.state.target, navigator_.state.distance, navigator_.state.yaw_radians, ctrl ? -kPitchLimit : kPitchLimit});
        last_camera_emit_due_ = now + 0.05;
        wake_render_loop();
        return;
    }
    if (code == "Numpad1") {
        navigator_.set_navigation_authored(true);
        navigator_.move_to({navigator_.state.target, navigator_.state.distance, ctrl ? kPi : 0.0f, 0.0f});
        last_camera_emit_due_ = now + 0.05;
        wake_render_loop();
        return;
    }
    if (code == "Numpad3") {
        navigator_.set_navigation_authored(true);
        navigator_.move_to({navigator_.state.target, navigator_.state.distance, ctrl ? -kPi * 0.5f : kPi * 0.5f, 0.0f});
        last_camera_emit_due_ = now + 0.05;
        wake_render_loop();
        return;
    }

    /* F1-F12 Stage Camera Bookmarks */
    if (code.size() >= 2 && code[0] == 'F' && std::isdigit(static_cast<unsigned char>(code[1]))) {
        if (ctrl) {
            navigator_.store_bookmark(code);
            emit_event("cameraBookmark", nlohmann::json::array({active_token_, code, "store", navigator_.camera_to_json().dump()}));
        } else if (navigator_.recall_bookmark(code)) {
            emit_event("cameraBookmark", nlohmann::json::array({active_token_, code, "recall", ""}));
            last_camera_emit_due_ = now + 0.05;
            wake_render_loop();
        } else {
            emit_event("cameraBookmark", nlohmann::json::array({active_token_, code, "missing", ""}));
        }
        return;
    }

    /* Blender G / R / S modal transform + legacy transform tool hotkeys E/R/X/Y/Z/A/Escape */
    if (code == "KeyG" && !ctrl) {
        if (!begin_modal_transform_locked("move", last_pointer_x_, last_pointer_y_)) {
            emit_event("transformKey", nlohmann::json::array({active_token_, "G"}));
        }
        return;
    }
    if (code == "KeyS" && !ctrl) {
        if (!begin_modal_transform_locked("scale", last_pointer_x_, last_pointer_y_)) {
            emit_event("transformKey", nlohmann::json::array({active_token_, "S"}));
        }
        return;
    }
    if (code == "Escape") {
        cancel_view_cube_locked();
        cancel_transform_gizmo_locked();
        clear_live_preselection_locked();
        marquee_.active = false;
        if (selection_mode_ != "marquee") {
            process_command_locked("setSelectionMode", "marquee");
        }
        if (!gizmo_.selected_asset().empty()) {
            gizmo_.set_selected_asset("");
            emit_event("sceneAssetSelected", nlohmann::json::array({active_token_, ""}));
        }
        if (!selected_visual_object_.empty()) {
            selected_visual_object_ = {};
            gizmo_.clear_selected_visual();
            emit_event("visualObjectSelected", nlohmann::json::array({active_token_, "", ""}));
        }
        emit_event("transformKey", nlohmann::json::array({active_token_, "Escape"}));
    } else if (code == "KeyE") emit_event("transformKey", nlohmann::json::array({active_token_, "E"}));
    else if (code == "KeyR") {
        if (ctrl || !begin_modal_transform_locked("rotate", last_pointer_x_, last_pointer_y_)) {
            emit_event("transformKey", nlohmann::json::array({active_token_, "R"}));
        }
    } else if (code == "KeyX") emit_event("transformKey", nlohmann::json::array({active_token_, "X"}));
    else if (code == "KeyY") emit_event("transformKey", nlohmann::json::array({active_token_, "Y"}));
    else if (code == "KeyZ") emit_event("transformKey", nlohmann::json::array({active_token_, "Z"}));
    else if (code == "KeyA") emit_event("transformKey", nlohmann::json::array({active_token_, "A"}));
}

std::optional<glm::vec3> EngineSession::project_library_placement_locked(float x, float y) const {
    const float cw = static_cast<float>(physical_w_) / dpi_scale_;
    const float ch = static_cast<float>(physical_h_) / dpi_scale_;
    if (!std::isfinite(x) || !std::isfinite(y) || x < 0.0f || y < 0.0f || x > cw || y > ch) return std::nullopt;
    const float aspect = cw / std::max(1.0f, ch);
    const Ray ray = unproject_cursor_ray(x, y, cw, ch, navigator_.state.view_matrix(),
                                         navigator_.state.projection_matrix(aspect, is_ortho_active_locked()));
    if (ray.direction.y < -1e-6f) {
        const float stage_y = active_stage_y_locked();
        const float t = (stage_y - ray.origin.y) / ray.direction.y;
        if (t > 0.0f) {
            glm::vec3 p = ray.at(t);
            if (cad_.is_cad()) p = cad_.snap_point(p);
            return glm::vec3(p.x, stage_y, p.z);
        }
    }
    return std::nullopt;
}

void EngineSession::on_drop(float x, float y, const std::string& text) {
    std::lock_guard<std::mutex> lk(state_mutex_);
    static constexpr std::string_view model_prefix = "QASCADE-MODEL/1\n";
    const bool model_drop = text.rfind(model_prefix, 0) == 0;
    if ((!model_drop && text.rfind("QASCADE-DEVICE/1\n", 0) != 0 &&
         text.rfind("QASCADE-COMPONENT/1\n", 0) != 0) ||
        text.size() > 8192) {
        return;
    }
    auto point = project_library_placement_locked(x, y);
    if (model_drop) {
        const auto* asset = scene_asset_drag_.find("drag-preview");
        if (!asset || !asset->loaded || text.substr(model_prefix.size()) != library_ghost_token_) point.reset();
        else if (point && asset->local_bounds.valid()) point->y -= asset->local_bounds.min_pt.y * asset->scale;
    }
    const auto pt_json = point ? nlohmann::json({point->x, point->y, point->z}) : nlohmann::json(nullptr);
    // Keep active ghost visible until upsertFixture/setVisualObjects/libraryGhostClear commits so drop has zero blank frame.
    scene_dirty_ = true;
    emit_event("libraryDrop", nlohmann::json::array({active_token_, text, pt_json.dump()}));
}

void EngineSession::on_focus(bool focused) {
    std::lock_guard<std::mutex> lk(state_mutex_);
    if (!focused) {
        clear_hover_preview_locked();
        held_nav_key_.clear();
        walk_fly_keys_.clear();
        if (navigator_.walk_fly_active()) navigator_.set_walk_fly(false);
        cancel_view_cube_locked();
        if (modal_transform_.active) cancel_modal_transform_locked();
        cancel_transform_gizmo_locked();
    }
}

void EngineSession::emit_camera_if_due_locked(double now) {
    if (last_camera_emit_due_ > 0.0 && now >= last_camera_emit_due_) {
        last_camera_emit_due_ = 0.0;
        nlohmann::json payload{{"camera", navigator_.camera_to_json()}, {"authored", navigator_.navigation_authored()}};
        emit_event("camera", nlohmann::json::array({active_token_, payload.dump()}));
    }
}

bool EngineSession::render_synchronous(std::string& out_error, OfflineFrameGeneration generation, bool pack_offline_hdr,
                                       bool advance_offline_history) {
    /* Thread-safety guard: when a live windowed render_thread_ owns the DXGI swapchain and command queue,
       waking the render loop avoids racing on non-thread-safe ID3D12GraphicsCommandList / IDXGISwapChain. */
    if (!headless_mode_ && running_.load(std::memory_order_acquire) &&
        std::this_thread::get_id() != render_thread_.get_id()) {
        {
            std::lock_guard<std::mutex> qlk(queue_mutex_);
            scene_dirty_ = true;
        }
        wake_render_loop();
        return true;
    }
    std::lock_guard<std::mutex> lk(state_mutex_);
    return render_synchronous_locked(out_error, generation, pack_offline_hdr, advance_offline_history);
}

bool EngineSession::render_synchronous_locked(std::string& out_error, OfflineFrameGeneration generation, bool pack_offline_hdr,
                                              bool advance_offline_history) {
    flush_pending_locked();
    poll_library_ghost_locked();
    poll_point_layout_models_locked();
    const bool is_offline = offline_.active.load(std::memory_order_acquire);
    const bool is_cad = cad_.is_cad();
    if (pending_resize_) {
        const uint32_t rw = is_offline ? offline_.width : preview_output_.x;
        const uint32_t rh = is_offline ? offline_.height : preview_output_.y;
        const bool rhdr = is_offline ? offline_.hdr : env_.hdr_preview;
        const bool resized = renderer_.resize(rw, rh, rhdr, out_error);
        publish_native_names_change_locked();
        if (!resized) return false;
        pending_resize_ = false;
    }
    if (meshes_dirty_) {
        renderer_.sync_meshes(models_, &scene_assets_, &visual_scene_);
        meshes_dirty_ = false;
    }
    const double now = monotonic_now();
    const double look_t = has_authored_seconds_ ? authored_seconds_ : info_seconds_;
    WeatherPoint wp_const{glm::vec3(env_.wind_xz.x, 0.0f, env_.wind_xz.y), env_.rain_mm_h, env_.wetness,
                          env_.fog_extinction, env_.cloud_cover, env_.gust_amplitude};
    const WeatherPoint wp = sample_weather(env_.weather_keys, wp_const, look_t);
    EnvironmentState eff_env = env_;
    eff_env.wind_xz = glm::vec2(wp.wind_m_s.x, wp.wind_m_s.z);
    eff_env.rain_mm_h = wp.rain_mm_h;
    eff_env.wetness = wp.wetness;
    eff_env.fog_extinction = wp.fog_extinction_per_m;
    eff_env.cloud_cover = wp.cloud_cover;
    eff_env.gust_amplitude = wp.gust_amplitude_m_s;
    last_look_ = sample_workspace_look(eff_env, wp.cloud_cover, look_t);

    if (headless_mode_ && !is_offline) {
        rig_.advance_motion(1.0f / 60.0f);
        models_.update_poses(rig_, screensaver_, true);
        scene_assets_.update_animations(look_t);
        if (!is_cad) {
            const float aspect = static_cast<float>(std::max(1u, physical_w_)) / static_cast<float>(std::max(1u, physical_h_));
            const glm::mat4 live_vp = navigator_.state.projection_matrix(aspect, false) * navigator_.state.view_matrix();
            const Frustum frustum = Frustum::from_view_proj(live_vp);
            simulation_.step(
                (has_authored_seconds_ || info_tick_ > 0) ? look_t : now,
                1.0f / 30.0f, rig_, models_, scene_assets_, screensaver_,
                eff_env, last_look_, navigator_.state, false, &frustum, static_cast<float>(physical_h_), look_t);
        }
    }

    FrameRenderInput fin;
    fin.now_seconds = is_offline ? info_seconds_ : now;
    fin.authored_seconds = look_t;
    fin.dt_seconds = 1.0f / 60.0f;
    fin.dpi_scale = dpi_scale_;
    if (!is_offline && !headless_mode_) fin.viewport_pixels = {physical_w_, physical_h_};
    fin.live_mode = live_mode_;
    fin.ortho_override = ortho_override_;
    fin.allow_view_cube = !is_offline && allow_view_cube_locked();
    fin.timeline_playing = info_playing_ && !is_offline;
    fin.water_live = !is_cad && (is_offline || fin.timeline_playing || simulation_.is_animating());
    fin.is_offline_export = is_offline;
    fin.pack_offline_hdr = pack_offline_hdr;
    fin.advance_offline_history = advance_offline_history;
    fin.preview_cut = preview_cut_;
    fin.offline_frame_generation = generation;
    fin.hdr_white_nits = offline_.hdr_white_nits;
    fin.hdr_peak_nits = offline_.hdr_peak_nits;
    fin.selection_handle_visible = compute_selection_handle_locked(fin.selection_handle_xy);
    fin.selection_handle_over_curve = handle_over_curve_;
    fin.rig = &rig_;
    fin.models = &models_;
    fin.library_ghost = is_offline ? nullptr : visible_library_ghost_locked();
    fin.point_layout_models = is_offline ? nullptr : point_layout_models_.get();
    fin.scene_asset_drag = (!is_offline && library_ghost_target_) ? &scene_asset_drag_ : nullptr;
    fin.scene_assets = &scene_assets_;
    fin.virtual_fill_points = &virtual_fill_points_;
    populate_visual_inputs_locked(look_t, is_cad, fin);
    fin.simulation = is_cad ? nullptr : &simulation_;
    fin.screensaver = is_cad && !headless_mode_ ? &screensaver_ : nullptr;
    fin.env = &eff_env;
    fin.look = &last_look_;
    fin.camera = &navigator_.state;
    fin.cad = &cad_;
    fin.gizmo = &gizmo_;
    fin.selected_ids = &selected_ids_;
    fin.preview_selected_ids = preview_selected_ids_.empty() ? nullptr : &preview_selected_ids_;
    fin.preview_selected_visuals = preview_selected_visuals_.empty() ? nullptr : &preview_selected_visuals_;
    fin.hovered_fixture_id = hovered_fixture_id_;
    fin.hovered_visual_object = hovered_visual_object_;
    fin.selected_visual_object = selected_visual_object_;
    fin.preview_modifier_mode = preview_modifier_mode_;
    fin.cursor_xy = {last_pointer_x_, last_pointer_y_};
    fin.isolated_ids = isolated_ids_.empty() ? nullptr : &isolated_ids_;
    fin.topview_lines = &topview_lines_;
    fin.curve_guide_lines = &curve_guide_lines_;
    fin.drag_ghost_lines = (is_offline || drag_ghost_lines_.empty()) ? nullptr : &drag_ghost_lines_;
    fin.spatial_flow_ribbons = (is_offline || spatial_flow_ribbons_.empty())
        ? std::span<const GpuWaterBillboard>{} : std::span<const GpuWaterBillboard>(spatial_flow_ribbons_);
    if (!is_offline) fin.spatial_point_markers = spatial_point_markers_;
    fin.spatial_ghost_instances = (is_offline || spatial_ghost_instances_.empty())
        ? std::span<const GpuPbrInstance>{} : std::span<const GpuPbrInstance>(spatial_ghost_instances_);
    fin.live_imag_camera = live_imag_camera_enabled_ ? &live_imag_camera_ : nullptr;
    fin.marquee = marquee_;
    fin.safe_frame = safe_frame_;
    fin.overlays = overlays_;
    fin.categories = categories_;
    fin.circle_select = circle_select_;
    fin.lasso_select = lasso_select_.active ? &lasso_select_ : nullptr;
    if (!is_offline) fin.modal_transform = modal_transform_overlay_locked();
    fin.hovered_axis_orb = hovered_axis_orb_;
    fin.quality = &quality_;

    WindowPresentAttempt names_attempt;
    const bool ok = renderer_.render_frame(fin, !headless_mode_ && !is_offline, out_error, &names_attempt);
    publish_native_names_change_locked();
    if (renderer_.has_native_names_candidate() && names_attempt.attempted) {
        const bool exposed = names_attempt.hresult == S_OK &&
            has_exposed_viewport(reinterpret_cast<HWND>(static_cast<uintptr_t>(create_params_.hwnd)));
        renderer_.confirm_native_names_present(names_attempt, exposed);
        publish_native_names_change_locked();
    }
    if (ok) {
        scene_dirty_ = false;
        if (!is_offline) preview_cut_ = false;
    }
    return ok;
}

void EngineSession::report_render_thread_failure(const char* description) noexcept {
    running_.store(false);
    std::fprintf(stderr, "DirectX 12 render thread stopped: %s\n", description);
    std::fflush(stderr);
    try {
        {
            const std::lock_guard lock(state_mutex_);
            renderer_.invalidate_native_names();
            publish_native_names_change_locked();
        }
        const std::string error = std::string("DirectX 12 render thread stopped: ") + description;
        {
            std::lock_guard<std::mutex> lk(error_mutex_);
            last_error_ = error;
        }
        emit_event("failed", nlohmann::json::array({error}));
    } catch (...) {
        // Keep the failure contained even if memory allocation failed on the render thread.
    }
}

void EngineSession::render_thread_main() try {
    pin_current_thread_p_cores(renderer_.device().cpu_caps(), L"QascadeDX12Render");
    double last_scene_tick = monotonic_now();
    const auto viewport = reinterpret_cast<HWND>(static_cast<uintptr_t>(create_params_.hwnd));
    double next_exposure_check = 0.0;
    bool viewport_exposed = false;
    bool was_visible = false;

    while (!stop_requested_.load()) {
        const double frame_start = monotonic_now();
        bool do_render = false;
        bool publish_view_cube = false;
        bool names_candidate = false;
        bool names_presented = false;
        bool is_active_anim = false;
        bool is_vis = true;
        bool host_visible = true;
        bool preparing_preview_geometry = false;
        uint32_t limit_fps = 120u;
        double next_pose_tick = std::numeric_limits<double>::infinity();
        int64_t submitted_control_sequence = -1;
        int64_t submitted_control_tick = -1;
        std::optional<std::string> submitted_control_token;
        std::optional<ControlInputIdentity> submitted_control_input;
        uint64_t ordered_epoch = 0, ordered_render_generation = 0;

        const bool check_display = frame_start >= next_exposure_check;
        if (check_display) {
            viewport_exposed = has_exposed_viewport(viewport);
            next_exposure_check = frame_start + std::chrono::duration<double>(kExposurePollInterval).count();
        }

        // Snapshot ownership under the state lock, then let Qt and DMX proceed while the GPU retires the slot.
        std::optional<RenderStageTiming> stage_sample;
        if (renderer_.render_stage_sampling()) stage_sample.emplace();
        auto* stages = stage_sample ? &*stage_sample : nullptr;
        const auto slot_ticket = [this] {
            std::lock_guard<std::mutex> lk(state_mutex_);
            return renderer_.borrow_next_frame_slot();
        }();
        const auto slot_wait = slot_ticket
            ? Dx12Device::await_frame_slot(slot_ticket->fence, stop_requested_) : FrameSlotWaitResult{};
        mark_render_stage(stages, RenderStage::FrameSlot);
        if (stop_requested_.load(std::memory_order_acquire)) break;

        {
            std::lock_guard<std::mutex> lk(state_mutex_);
            if (stop_requested_.load(std::memory_order_acquire)) break;
            if (stages) stages->control_drain_started_qpc = read_frame_timing_qpc();
            SnapshotRequest snapshot;
            flush_pending_locked(&snapshot);
            if (stages) stages->control_drain_returned_qpc = read_frame_timing_qpc();
            poll_library_ghost_locked();
            poll_point_layout_models_locked();
            const auto* asset_drag = scene_asset_drag_.find("drag-preview");
            preparing_preview_geometry = library_ghost_job_.valid() || point_layout_job_.valid() ||
                (asset_drag && asset_drag->awaiting_geometry);
            if (check_display && refresh_preview_monitor(viewport)) {
                pending_resize_ = true;
                preview_cut_ = true;
            }
            {
                std::lock_guard<std::mutex> qlk(queue_mutex_);
                host_visible = visible_;
                if (queued_viewport_resize_) {
                    const auto size = *queued_viewport_resize_;
                    queued_viewport_resize_.reset();
                    preview_cut_ |= physical_w_ != size.width || physical_h_ != size.height;
                    physical_w_ = size.width;
                    physical_h_ = size.height;
                    if (size.dpi > 0.1f) dpi_scale_ = size.dpi;
                    if (update_preview_extent()) pending_resize_ = true;
                    scene_dirty_ = true;
                }
            }
            reply_operator_read_locked();
            is_vis = host_visible && viewport_exposed;
            if (is_vis && !was_visible) scene_dirty_ = true;
            was_visible = is_vis;
            if (!offline_.active.load() && pending_resize_.exchange(false)) {
                std::string err;
                if (!renderer_.resize(preview_output_.x, preview_output_.y, env_.hdr_preview, err))
                    throw std::runtime_error(err);
                scene_dirty_ = true;
            }
            if (scene_assets_.poll_pending()) {
                preview_cut_ = true;
                meshes_dirty_ = true;
                scene_dirty_ = true;
            }
            if (meshes_dirty_) {
                renderer_.sync_meshes(models_, &scene_assets_, &visual_scene_);
                meshes_dirty_ = false;
                scene_dirty_ = true;
            }

            if (is_vis && !offline_.active.load(std::memory_order_acquire) && physical_w_ > 0 && physical_h_ > 0) {
                const bool ordered_control_pending = apply_ordered_dmx_for_render(ordered_epoch);
                // Commands received during the GPU wait belong to this visible frame.
                // Use the same sampled time for their water births and motor poses.
                const double scene_now = monotonic_now();
                const double elapsed = scene_now - last_scene_tick;
                last_scene_tick = scene_now;
                const float dt = static_cast<float>(std::clamp(elapsed, 0.001, 0.05));
                const float pose_dt = static_cast<float>(std::clamp(elapsed, 0.0, 0.1));
                navigator_.set_water_clearance(!underwater_inspect_, active_stage_y_locked());
                if (navigator_.step(dt)) {
                    if (export_camera_view_ && lock_camera_to_view_) {
                        export_camera_pose_ = navigator_.state;
                    }
                    last_camera_emit_due_ = scene_now + 0.12;
                    scene_dirty_ = true;
                    screensaver_.poke(scene_now, "camera");
                }
                emit_camera_if_due_locked(scene_now);

                screensaver_.update(scene_now, rig_);
                // Same frame-driven follow as DeviceModels.update in the Web view.
                const bool motor_moving = rig_.advance_motion(pose_dt);
                models_.update_poses(rig_, screensaver_, false);

                const double look_t = has_authored_seconds_ ? authored_seconds_ : info_seconds_;
                const bool asset_anim = scene_assets_.update_animations(look_t);
                WeatherPoint wp_const{glm::vec3(env_.wind_xz.x, 0.0f, env_.wind_xz.y), env_.rain_mm_h, env_.wetness,
                                      env_.fog_extinction, env_.cloud_cover, env_.gust_amplitude};
                const WeatherPoint wp = sample_weather(env_.weather_keys, wp_const, look_t);
                EnvironmentState eff_env = env_;
                eff_env.wind_xz = glm::vec2(wp.wind_m_s.x, wp.wind_m_s.z);
                eff_env.rain_mm_h = wp.rain_mm_h;
                eff_env.wetness = wp.wetness;
                eff_env.fog_extinction = wp.fog_extinction_per_m;
                eff_env.cloud_cover = wp.cloud_cover;
                eff_env.gust_amplitude = wp.gust_amplitude_m_s;
                last_look_ = sample_workspace_look(eff_env, wp.cloud_cover, look_t);

                const bool is_cad = cad_.is_cad();
                const bool water_motion = !is_cad && simulation_.is_animating();
                const bool foreground_motion = info_playing_ || motor_moving || asset_anim ||
                    navigator_.is_moving() || screensaver_.any_animating() || water_motion;
                if (!foreground_motion) next_pose_tick = screensaver_.next_update_seconds();
                const bool water_waves = eff_env.water_enabled && eff_env.art.ocean && eff_env.art.wave_scale > 0.0f;
                const bool ambient = !is_cad && (water_waves || has_visible_precipitation(eff_env) ||
                    sample_visible_cloud_coverage(eff_env, last_look_) > 0.001f);
                const double brush_age = scene_now - graphic_brush_at_;
                const bool brush_active = !is_cad && !live_mode_ && eff_env.render_mode == 1 &&
                                          graphic_brush_at_ >= 0.0 && brush_age >= 0.0 && brush_age < 0.55;
                // Even a quiet preview needs one neutral frame after the force has expired.
                const bool clear_brush = !brush_active &&
                    (last_rendered_graphic_brush_.z != 0.0f || last_rendered_graphic_brush_.w != 0.0f);
                is_active_anim = foreground_motion || ambient || ordered_control_pending || brush_active || clear_brush;
                limit_fps = foreground_motion || brush_active || !ambient ? quality_.limit_fps
                    : std::min(quality_.limit_fps, kEnvironmentIdleFps);
                if (is_active_anim || scene_dirty_ || !snapshot.expired()) {
                    if (!is_cad) {
                        const float aspect = static_cast<float>(physical_w_) / static_cast<float>(std::max(1u, physical_h_));
                        const glm::mat4 live_vp = navigator_.state.projection_matrix(aspect, false) * navigator_.state.view_matrix();
                        const Frustum frustum = Frustum::from_view_proj(live_vp);
                        simulation_.step(
                            scene_now, dt, rig_, models_, scene_assets_, screensaver_,
                            eff_env, last_look_, navigator_.state, true, &frustum, static_cast<float>(preview_output_.y), look_t);
                    }

                    FrameRenderInput fin;
                    fin.now_seconds = scene_now;
                    fin.authored_seconds = look_t;
                    fin.dt_seconds = dt;
                    fin.dpi_scale = dpi_scale_;
                    fin.viewport_pixels = {physical_w_, physical_h_};
                    fin.live_mode = live_mode_;
                    fin.ortho_override = ortho_override_;
                    fin.allow_view_cube = allow_view_cube_locked();
                    if (!fin.allow_view_cube) cancel_view_cube_locked();
                    fin.timeline_playing = info_playing_;
                    fin.water_live = !is_cad && (info_playing_ || motor_moving || screensaver_.any_animating() ||
                        simulation_.is_animating());
                    fin.is_offline_export = false;
                    fin.preview_cut = preview_cut_;
                    fin.frame_slot_ticket = slot_ticket ? &*slot_ticket : nullptr;
                    fin.frame_slot_wait = slot_wait;
                    fin.selection_handle_visible = compute_selection_handle_locked(fin.selection_handle_xy);
                    fin.selection_handle_over_curve = handle_over_curve_;
                    fin.rig = &rig_;
                    fin.models = &models_;
                    fin.library_ghost = visible_library_ghost_locked();
                    fin.point_layout_models = point_layout_models_.get();
                    fin.scene_asset_drag = library_ghost_target_ ? &scene_asset_drag_ : nullptr;
                    fin.scene_assets = &scene_assets_;
                    fin.virtual_fill_points = &virtual_fill_points_;
                    populate_visual_inputs_locked(look_t, is_cad, fin);
                    fin.simulation = is_cad ? nullptr : &simulation_;
                    fin.screensaver = is_cad ? &screensaver_ : nullptr;
                    fin.env = &eff_env;
                    fin.look = &last_look_;
                    fin.camera = &navigator_.state;
                    fin.cad = &cad_;
                    fin.gizmo = &gizmo_;
                    fin.selected_ids = &selected_ids_;
                    fin.preview_selected_ids = preview_selected_ids_.empty() ? nullptr : &preview_selected_ids_;
                    fin.preview_selected_visuals = preview_selected_visuals_.empty() ? nullptr : &preview_selected_visuals_;
                    fin.hovered_fixture_id = hovered_fixture_id_;
                    fin.hovered_visual_object = hovered_visual_object_;
                    fin.selected_visual_object = selected_visual_object_;
                    fin.preview_modifier_mode = preview_modifier_mode_;
                    fin.cursor_xy = {last_pointer_x_, last_pointer_y_};
                    if (brush_active) {
                        const auto uv = fin.cursor_xy * dpi_scale_ / glm::vec2(physical_w_, physical_h_);
                        const auto decay = float(std::exp(-brush_age * 9.0)) * float(1.0 - brush_age / 0.55);
                        fin.graphic_brush = glm::vec4(uv, graphic_brush_velocity_ * decay);
                    }
                    fin.isolated_ids = isolated_ids_.empty() ? nullptr : &isolated_ids_;
                    fin.topview_lines = &topview_lines_;
                    fin.curve_guide_lines = &curve_guide_lines_;
                    fin.drag_ghost_lines = drag_ghost_lines_.empty() ? nullptr : &drag_ghost_lines_;
                    fin.spatial_flow_ribbons = spatial_flow_ribbons_.empty()
                        ? std::span<const GpuWaterBillboard>{} : std::span<const GpuWaterBillboard>(spatial_flow_ribbons_);
                    fin.spatial_point_markers = spatial_point_markers_;
                    fin.spatial_ghost_instances = spatial_ghost_instances_.empty()
                        ? std::span<const GpuPbrInstance>{} : std::span<const GpuPbrInstance>(spatial_ghost_instances_);
                    fin.live_imag_camera = live_imag_camera_enabled_ ? &live_imag_camera_ : nullptr;
                    fin.marquee = marquee_;
                    fin.safe_frame = safe_frame_;
                    fin.overlays = overlays_;
                    fin.categories = categories_;
                    fin.circle_select = circle_select_;
                    fin.lasso_select = lasso_select_.active ? &lasso_select_ : nullptr;
                    fin.modal_transform = modal_transform_overlay_locked();
                    fin.hovered_axis_orb = hovered_axis_orb_;
                    fin.quality = &quality_;

                    /* Record and submit command list under state_mutex_, but present OUTSIDE state_mutex_! */
                    std::string err;
                    fin.stage_timing = stages;
                    mark_render_stage(stages, RenderStage::BeforeRender);
                    if (renderer_.render_frame(fin, false, err)) {
                        last_rendered_graphic_brush_ = fin.graphic_brush;
                        last_graphic_brush_render_frame_ = renderer_.total_frames();
                        do_render = true;
                        publish_view_cube = renderer_.has_view_cube_present_receipt();
                        names_candidate = renderer_.has_native_names_candidate();
                        submitted_control_sequence = info_control_sequence_;
                        submitted_control_tick = info_tick_;
                        if (active_token_.size() <= ControlPresentationReceipts<>::max_token_size) {
                            submitted_control_token = active_token_;
                        }
                        submitted_control_input = preview_control_input_;
                        if (ordered_epoch) ordered_render_generation = renderer_.swapchain().presentation_generation();
                        scene_dirty_ = false;
                        preview_cut_ = false;
                        ++frames_in_window_;
                        if (frame_start - fps_window_start_ >= 0.5) {
                            smoothed_fps_ = static_cast<float>(frames_in_window_ / std::max(0.01, frame_start - fps_window_start_));
                            frames_in_window_ = 0;
                            fps_window_start_ = frame_start;
                        }
                        if (frame_start - last_stats_emit_ >= 0.5) {
                            last_stats_emit_ = frame_start;
                            nlohmann::json st{
                                {"fps", std::round(smoothed_fps_ * 10.0f) / 10.0f},
                                {"frames", renderer_.total_frames()},
                                {"tick", info_tick_},
                                {"frameMs", renderer_.last_frame_ms()},
                                {"backend", "dx12"},
                            };
                            emit_event("stats", nlohmann::json::array({st.dump()}));
                        }
                    } else if (FAILED(renderer_.device().frame_signal_error()) &&
                               !renderer_.device().is_device_removed()) {
                        // An untracked submission cannot authorize allocator reuse or unverified recovery.
                        throw std::runtime_error(err);
                    } else if (renderer_.device().is_device_removed() || renderer_.swapchain().device_lost()) {
                        std::string rec_err;
                        if (!recover_device_locked(rec_err)) {
                            throw std::runtime_error(err + " | recovery failed: " + rec_err);
                        }
                    }
                }
            }
            if (auto request = snapshot.lock()) {
                SnapshotPixels frame;
                if (do_render && !renderer_.capture_raw_pixels(frame.raw, frame.encoding, frame.width, frame.height))
                    frame.raw.clear();
                request->set_value(std::move(frame));
            }
            publish_native_names_change_locked();
            names_presented = renderer_.native_names_presented();
        }

        /* Present and wait for VSync / Frame Latency Waitable Object WITHOUT holding state_mutex_! */
        if (do_render) {
            const auto attempt = renderer_.present_frame(
                limit_fps, submitted_control_sequence, submitted_control_tick, stages, true);
            const bool present_failed = names_presented && attempt.attempted && FAILED(attempt.hresult);
            const bool names_exposed = names_candidate && attempt.attempted &&
                !attempt.occluded && attempt.hresult == S_OK && has_exposed_viewport(viewport);
            const bool present_device_lost = attempt.attempted &&
                (attempt.hresult == DXGI_ERROR_DEVICE_REMOVED || attempt.hresult == DXGI_ERROR_DEVICE_RESET);
            if (publish_view_cube || names_exposed || present_failed || present_device_lost) {
                const std::lock_guard lock(state_mutex_);
                if (present_device_lost &&
                    renderer_.swapchain().presentation_generation() == attempt.swapchain_generation) {
                    renderer_.device().mark_device_removed(attempt.hresult);
                }
                if (publish_view_cube)
                    renderer_.confirm_view_cube_present(attempt.hresult, attempt.swapchain_generation);
                if (names_exposed || present_failed) {
                    renderer_.confirm_native_names_present(attempt, names_exposed);
                    publish_native_names_change_locked();
                }
            }
            control_present_receipts_.record(std::move(submitted_control_token), submitted_control_input, attempt);
            if (ordered_epoch) {
                std::lock_guard qlk(queue_mutex_);
                const bool before_failed = ordered_dmx_.failed();
                ordered_dmx_.confirm(ordered_epoch, submitted_control_input, attempt, ordered_render_generation);
                if (!before_failed && ordered_dmx_.failed()) {
                    emit_event("orderedControlFailed", nlohmann::json::array({ordered_dmx_.status().dump()}));
                }
            }
        }

        /* Zero-busy-spin pacing: deep sleep when hidden/idle, or sleep remaining frame budget on queue_mutex_ */
        {
            std::unique_lock<std::mutex> qlk(queue_mutex_);
            auto has_queued_work = [&]() {
                return stop_requested_.load() || !pending_commands_.empty() || !pending_dmx_.empty() ||
                    pending_programme_clock_.has_value() || pending_operator_read_.has_value() || !pending_snapshot_.expired() ||
                    queued_viewport_resize_.has_value() || (pending_resize_ && !offline_.active.load()) ||
                    visible_ != host_visible ||
                    (is_vis && !offline_.active.load(std::memory_order_acquire) &&
                     (scene_dirty_ || ordered_dmx_.work_pending()));
            };
            if (!is_vis || offline_.active.load(std::memory_order_acquire) || !is_active_anim) {
                const auto idle_interval = preparing_preview_geometry && host_visible ? std::chrono::milliseconds(16)
                    : host_visible ? kExposurePollInterval : std::chrono::milliseconds(2000);
                const double idle_s = std::chrono::duration<double>(idle_interval).count();
                const double until_pose_s = std::max(0.0, next_pose_tick - monotonic_now());
                wake_cv_.wait_for(qlk, std::chrono::duration<double>(std::min(idle_s, until_pose_s)), has_queued_work);
            } else {
                const double target_period = 1.0 / static_cast<double>(std::max(15u, limit_fps));
                const double wait_start = monotonic_now();
                const double frame_elapsed = wait_start - frame_start;
                const double remain_s = target_period - frame_elapsed;
                if (remain_s > 0.0005) {
                    const double until_pose_s = std::max(0.0, next_pose_tick - wait_start);
                    wake_cv_.wait_for(qlk, std::chrono::duration<double>(std::min(remain_s, until_pose_s)), has_queued_work);
                }
            }
        }
    }
} catch (const std::exception& error) {
    report_render_thread_failure(error.what());
} catch (...) {
    report_render_thread_failure("Unknown native exception");
}

void EngineSession::publish_native_names_change_locked() {
    const bool ready = renderer_.native_names_presented();
    if (ready == native_names_announced_) return;
    emit_event("capabilities", nlohmann::json::array({build_capabilities_json_locked().dump()}));
    native_names_announced_ = ready;
}

nlohmann::json EngineSession::build_capabilities_json_locked() const {
    const auto& hdr = renderer_.swapchain().hdr_info();
    const auto& gp = renderer_.device().gpu_profile();
    const auto up = renderer_.upscaler().status();
    const bool hdr_on = has_hdr_display_override_ ? hdr_display_enabled_override_ : hdr.enabled;
    return nlohmann::json{
        {"dx12", true},
        {"webgpu", false},
        {"adapter", !gp.is_warp},
        {"adapterName", gp.adapter_name},
        {"libraryGhost", true},
        {"pointLayoutModels", true},
        {"programmeVisualSources", true},
        {"operatorRead3dV1", !headless_mode_},
        {"viewportNativeNames", renderer_.native_names_presented()},
        {"viewportNativeNamesPresent", renderer_.native_names_presented() ? nlohmann::json{
            {"swapchainGeneration", renderer_.swapchain().presentation_generation()},
            {"renderId", renderer_.native_names_render_id()},
        } : nlohmann::json(nullptr)},
        {"isIntelArcB390", gp.is_arc_xe3_b390},
        {"umaZeroCopyL0", gp.prefer_zero_copy_l0_upload},
        {"xessDllFound", up.xess_dll_found || renderer_.frame_gen().symbol_report().xess_loaded},
        {"xessFgDllFound", up.xess_fg_dll_found || renderer_.frame_gen().symbol_report().xess_fg_loaded},
        {"b390_framegen", renderer_.frame_gen().to_json()},
        {"dynamic_range_high", hdr_on},
        {"brunetonSkyLuts", renderer_.atmosphere_luts_ready()},
        {"skyReflectionAtlas", renderer_.environment_atlas_ready()},
        {"publishedCloudSky", renderer_.published_cloud_sky_ready()},
        {"temporalCloudView", renderer_.temporal_cloud_view_ready()},
        {"hdr", {
            {"available", true},
            {"active", renderer_.swapchain().is_hdr_active()},
            {"headroom", hdr.headroom},
            {"os_sdr_white_nits", hdr.os_sdr_white_nits > 1.0f ? hdr.os_sdr_white_nits : 203.0f},
            {"max_nits", hdr.max_nits},
            {"reason", renderer_.swapchain().is_hdr_active() ?
                (renderer_.swapchain().uses_pq() ? "DirectX 12 HDR10 PQ BT.2020" : "DirectX 12 FP16 scRGB") :
                "SDR ACES Filmic"},
        }},
    };
}

bool EngineSession::compute_selection_handle_locked(glm::vec2& out_xy) const {
    if (live_mode_ || selected_ids_.empty()) return false;
    float sum_x = 0.0f, sum_z = 0.0f, max_y = -1e9f;
    uint32_t count = 0;
    for (const auto& f : rig_.fixtures) {
        if (selected_ids_.count(f.id) == 0) continue;
        const glm::vec3 eff_a = f.effective_anchor();
        sum_x += eff_a.x;
        sum_z += eff_a.z;
        max_y = std::max(max_y, eff_a.y);
        ++count;
    }
    if (count == 0) return false;
    const float cw = static_cast<float>(std::max(1u, physical_w_)) / std::max(0.5f, dpi_scale_);
    const float ch = static_cast<float>(std::max(1u, physical_h_)) / std::max(0.5f, dpi_scale_);
    const float aspect = cw / std::max(1.0f, ch);
    const glm::mat4 vp = navigator_.state.projection_matrix(aspect, cad_.is_cad()) * navigator_.state.view_matrix();
    const glm::vec3 world_pt(sum_x / static_cast<float>(count), max_y + 2.2f, sum_z / static_cast<float>(count));
    const glm::vec4 clip = vp * glm::vec4(world_pt, 1.0f);
    if (clip.w <= 1e-4f) return false;
    const glm::vec3 ndc = glm::vec3(clip) / clip.w;
    if (ndc.z < 0.0f || ndc.z > 1.0f) return false;
    const float sx = std::clamp((ndc.x + 1.0f) * 0.5f * cw, 16.0f, std::max(16.0f, cw - 16.0f));
    const float sy = std::clamp((1.0f - ndc.y) * 0.5f * ch - 18.0f, 16.0f, std::max(16.0f, ch - 16.0f));
    out_xy = glm::vec2(sx, sy);
    return true;
}

nlohmann::json EngineSession::find_topview_shape_at_locked(float x, float y) const {
    if (topview_shapes_.empty()) return nullptr;
    const float cw = static_cast<float>(std::max(1u, physical_w_)) / std::max(0.5f, dpi_scale_);
    const float ch = static_cast<float>(std::max(1u, physical_h_)) / std::max(0.5f, dpi_scale_);
    const float aspect = cw / std::max(1.0f, ch);
    const glm::mat4 vp = navigator_.state.projection_matrix(aspect, cad_.is_cad()) * navigator_.state.view_matrix();
    float best_dist = 14.0f;
    const TopViewGuideShape* best = nullptr;
    const glm::vec2 cursor(x, y);

    auto project_2d = [&](const glm::vec3& p, glm::vec2& out) -> bool {
        const glm::vec4 clip = vp * glm::vec4(p, 1.0f);
        if (clip.w <= 1e-4f) return false;
        const glm::vec3 ndc = glm::vec3(clip) / clip.w;
        if (ndc.z < 0.0f || ndc.z > 1.0f) return false;
        out = glm::vec2((ndc.x + 1.0f) * 0.5f * cw, (1.0f - ndc.y) * 0.5f * ch);
        return true;
    };

    for (const auto& shape : topview_shapes_) {
        for (size_t i = 0; i < shape.points.size(); ++i) {
            glm::vec2 a{0.0f};
            if (!project_2d(shape.points[i], a)) continue;
            const float dv = glm::length(cursor - a);
            if (dv < best_dist) {
                best_dist = dv;
                best = &shape;
            }
            if (i + 1 < shape.points.size()) {
                glm::vec2 b{0.0f};
                if (project_2d(shape.points[i + 1], b)) {
                    const glm::vec2 ab = b - a;
                    const float len2 = glm::dot(ab, ab);
                    const float t = len2 > 1e-4f ? std::clamp(glm::dot(cursor - a, ab) / len2, 0.0f, 1.0f) : 0.0f;
                    const float ds = glm::length(cursor - (a + ab * t));
                    if (ds < best_dist) {
                        best_dist = ds;
                        best = &shape;
                    }
                }
            }
        }
    }
    return best ? best->shape_meta : nlohmann::json(nullptr);
}

nlohmann::json EngineSession::build_name_labels_json_locked() const {
    if (!quality_.names || live_mode_) return nlohmann::json::array();
    const float cw = static_cast<float>(physical_w_) / dpi_scale_;
    const float ch = static_cast<float>(physical_h_) / dpi_scale_;
    const float aspect = cw / std::max(1.0f, ch);
    const glm::mat4 vp = navigator_.state.projection_matrix(aspect, cad_.is_cad()) * navigator_.state.view_matrix();

    nlohmann::json arr = nlohmann::json::array();
    for (const auto& f : rig_.fixtures) {
        const glm::vec4 clip = vp * glm::vec4(f.effective_anchor() + glm::vec3(0.0f, f.lift + 0.35f, 0.0f), 1.0f);
        if (clip.w <= 1e-4f) continue;
        const glm::vec3 ndc = glm::vec3(clip) / clip.w;
        if (ndc.x < -1.0f || ndc.x > 1.0f || ndc.y < -1.0f || ndc.y > 1.0f || ndc.z < 0.0f || ndc.z > 1.0f) continue;
        arr.push_back({
            {"id", f.id},
            {"label", f.label},
            {"x", (ndc.x + 1.0f) * 0.5f * cw},
            {"y", (1.0f - ndc.y) * 0.5f * ch},
            {"selected", selected_ids_.count(f.id) > 0},
        });
        if (arr.size() >= 256) break;
    }
    return arr;
}

nlohmann::json EngineSession::build_inspect_json_locked() const {
    const auto& gp = renderer_.device().gpu_profile();
    const auto& cpu = renderer_.device().cpu_caps();
    const auto up = renderer_.upscaler().status();
    std::vector<std::string> sel(selected_ids_.begin(), selected_ids_.end());
    const auto* asset_drag = scene_asset_drag_.find("drag-preview");
    size_t spatial_override_count = 0;
    for (const auto& f : rig_.fixtures) {
        if (f.has_spatial_override) ++spatial_override_count;
    }
    return nlohmann::json{
        {"backend", "native_cpp_dx12"},
        {"fps", std::round(smoothed_fps_ * 10.0f) / 10.0f},
        {"frameMs", renderer_.last_frame_ms()},
        {"totalFrames", renderer_.total_frames()},
        {"fixtures", rig_.fixtures.size()},
        {"spatialOverrideCount", spatial_override_count},
        {"spatialFlowRibbonCount", spatial_flow_ribbons_.size()},
        {"spatialPointMarkerCount", spatial_point_markers_.size()},
        {"pointLayoutModelCount", point_layout_models_ ? point_layout_models_->rig.fixtures.size() : size_t{0}},
        {"pointLayoutAuthoredModelCount", point_layout_models_ ? point_layout_models_->uploaded_models : size_t{0}},
        {"pointLayoutFallbackModelCount", point_layout_models_
            ? point_layout_models_->rig.fixtures.size() - point_layout_models_->uploaded_models : size_t{0}},
        {"pointLayoutReplacedFixtureCount", point_layout_models_ ? point_layout_models_->replaced_fixture_ids.size() : size_t{0}},
        {"pointLayoutModelsPending", point_layout_job_.valid() || !pending_point_layout_models_.is_null()},
        {"spatialGhostCount", spatial_ghost_instances_.size()},
        {"liveImagCameraActive", live_imag_camera_enabled_},
        {"models", models_.instances().size()},
        {"libraryGhostModels", visible_library_ghost_locked() ? library_ghost_->models.instances().size() : size_t{0}},
        {"libraryGhostSceneReady", library_ghost_target_.has_value() && asset_drag && asset_drag->loaded},
        {"libraryGhostComponent", !drag_ghost_lines_.empty() ? component_ghost_kind_ : std::string{}},
        {"jets", simulation_.jet_count()},
        {"visibleJets", cad_.is_cad() ? 0u : simulation_.visible_jet_count()},
        {"culledJets", cad_.is_cad() ? 0u : simulation_.culled_jet_count()},
        {"activeCollisions", simulation_.active_collision_count()},
        {"particles", cad_.is_cad() ? 0u : simulation_.active_water_particles()},
        {"allocatedWaterParticles", simulation_.water_particles().allocated},
        {"submittedWaterParticles", cad_.is_cad() ? 0u : simulation_.water_particles().submitted},
        {"lamps", simulation_.lamps().size()},
        {"activePbrLamps", renderer_.last_active_pbr_lamps()},
        {"drawCalls", renderer_.last_draw_calls()},
        {"visibleInstances", renderer_.last_visible_instances()},
        {"culledInstances", renderer_.last_culled_instances()},
        {"fixtureLod", {{"reducedGroups", renderer_.last_reduced_fixture_groups()},
                         {"savedTriangles", renderer_.last_saved_fixture_triangles()}}},
        {"cloudTiming", renderer_.cloud_timing()},
        {"renderPasses", renderer_.render_pass_extents()},
        {"shadowSkipped", renderer_.last_shadow_skipped()},
        {"fixtureSpotShadowActive", renderer_.last_fixture_shadow_active()},
        {"fixtureSpotShadowSource", renderer_.last_fixture_shadow_active()
            ? nlohmann::json(renderer_.last_fixture_shadow_source()) : nlohmann::json(nullptr)},
        {"fixtureSpotShadowDraws", renderer_.last_fixture_shadow_draws()},
        {"fixtureLightPoolSize", renderer_.last_fixture_pool_size()},
        {"dmxSkippedFixtures", rig_.skipped_fixtures_total},
        {"proxySwapChain", renderer_.frame_gen().has_proxy_swapchain()},
        {"camera", navigator_.camera_to_json()},
        {"selected", sel},
        {"mode", live_mode_ ? "live" : "preview"},
        {"liveMode", live_mode_},
        {"viewMode", {{"mode", cad_.is_cad() ? "cad" : "render"}, {"projection", cad_.projection()}}},
        {"safeFrame", {{"enabled", safe_frame_.enabled}, {"targetAspect", safe_frame_.target_aspect}, {"passepartoutAlpha", safe_frame_.passepartout_alpha}}},
        {"viewportUx", {
            {"renderMode", env_.render_mode == 1 ? "stylized_2d_graphic" :
                (env_.render_mode == 2 ? "anime_genshin" : "fantasy_aaa")},
            {"softKuwahara", env_.soft_kuwahara},
            {"ortho", is_ortho_active_locked()},
            {"orthoOverride", ortho_override_},
            {"exportCameraView", export_camera_view_},
            {"lockCameraToView", lock_camera_to_view_},
            {"isolatedCount", isolated_ids_.size()},
            {"selectionMode", selection_mode_},
            {"circleRadius", circle_select_.radius},
            {"transformSpace", default_local_space_ ? "local" : "world"},
            {"modalActive", modal_transform_.active},
            {"selectedAsset", gizmo_.selected_asset()},
            {"selectedVisual", {{"role", selected_visual_object_.role}, {"id", selected_visual_object_.id}}},
            {"hoveredVisual", {{"role", hovered_visual_object_.role}, {"id", hovered_visual_object_.id}}},
            {"overlays", {
                {"showOverlays", overlays_.show_overlays},
                {"showGrid", overlays_.show_grid},
                {"showAxisGizmo", overlays_.show_axis_gizmo},
                {"showGuides", overlays_.show_guides},
                {"showSelectionOutline", overlays_.show_selection_outline},
                {"showGizmos", overlays_.show_gizmos},
                {"showFrustums", overlays_.show_frustums},
                {"showFrameTiming", overlays_.show_frame_timing},
            }},
        }},
        {"names", quality_.names},
        {"viewportHud", {
            {"nativeNames", renderer_.native_names_enabled()},
            {"namesFramesDrawn", renderer_.viewport_hud().frames_drawn()},
            {"usesWindowsFont", renderer_.viewport_hud().uses_windows_font()},
            {"frameTimingFramesDrawn", renderer_.viewport_hud().timing_frames_drawn()},
            {"frameTimingSamples", renderer_.viewport_hud().frame_time_count()},
        }},
        {"topviewLines", topview_lines_.size() / 2},
        {"guides", curve_guide_lines_.size() / 2},
        {"tool", gizmo_.inspect(rig_, scene_assets_)},
        {"sceneAssets", scene_assets_.inspect()},
        {"environmentState", env_.to_json()},
        {"graphicBrushPreview", {
            {"nativeFrame", last_graphic_brush_render_frame_},
            {"uv", {last_rendered_graphic_brush_.x, last_rendered_graphic_brush_.y}},
            {"velocity", {last_rendered_graphic_brush_.z, last_rendered_graphic_brush_.w}},
        }},
        {"limits", {{"width", quality_.limit_width}, {"height", quality_.limit_height}, {"fps", quality_.limit_fps}}},
        {"info", {{"tick", info_tick_}, {"seconds", info_seconds_}, {"playing", info_playing_}}},
        {"dmxDelivery", {{"applied", applied_dmx_frames_},
                          {"skippedPending", skipped_pending_dmx_.load(std::memory_order_relaxed)}}},
        {"hdr", build_capabilities_json_locked()["hdr"]},
        {"quality", {
            {"bloom", quality_.bloom},
            {"realLights", quality_.real_lights},
            {"density", quality_.density},
            {"renderScale", up.render_scale},
            {"upscaleMode", upscale_mode_name(up.mode)},
            {"upscalerBackend", upscale_backend_name(renderer_.submitted_upscaler())},
            {"configuredUpscaler", upscale_backend_name(up.backend)},
            {"beams", quality_.beams},
            {"names", quality_.names},
            {"ssrEnabled", quality_.ssr_enabled},
            {"livePerformanceMode", quality_.live_performance_mode},
            {"antialias", renderer_.submitted_upscaler() == ActiveUpscalerBackend::IntelXeSS ? "XeSS" :
                (renderer_.submitted_upscaler() == ActiveUpscalerBackend::BuiltInFsr1 ? "DX12-FSR1-RCAS" :
                 (renderer_.submitted_smaa() ? "SMAA" : "Native"))},
        }},
        {"intelPlatform", {
            {"cpuBrand", cpu.brand},
            {"isIntelCpu", cpu.is_intel},
            {"isHybridCpu", cpu.is_hybrid},
            {"pCores", cpu.p_core_count},
            {"eCores", cpu.e_core_count},
            {"avx2", cpu.has_avx2},
            {"avxVnni", cpu.has_avx_vnni},
            {"gpuAdapter", gp.adapter_name},
            {"isIntelGpu", gp.is_intel},
            {"isArcXe3B390", gp.is_arc_xe3_b390},
            {"uma", gp.is_uma},
            {"cacheCoherentUma", gp.is_cache_coherent_uma},
            {"zeroCopyL0Heap", gp.prefer_zero_copy_l0_upload},
            {"nativeFp16", gp.has_native_fp16},
            {"xessDllFound", up.xess_dll_found},
            {"xessFgDllFound", up.xess_fg_dll_found},
            {"xellDllFound", up.xell_dll_found},
            {"xessVersion", up.xess_version},
            {"renderResolution", {up.render_width, up.render_height}},
            {"outputResolution", {up.output_width, up.output_height}},
            {"viewportResolution", {physical_w_, physical_h_}},
            {"monitorResolution", {preview_desktop_.right - preview_desktop_.left, preview_desktop_.bottom - preview_desktop_.top}},
        }},
        {"b390_framegen", renderer_.frame_gen().to_json()},
        {"screensaver", {
            {"idleSeconds", NozzleScreensaver::kIdleSeconds},
            {"parked", screensaver_.is_parked()},
            {"heads", screensaver_.head_count()},
            {"headsHome", screensaver_.heads_home_count()},
            {"shooters", screensaver_.shooter_count()},
            {"caps", screensaver_.cap_count()},
            {"capsSeated", screensaver_.caps_seated_count()},
        }},
    };
}

} // namespace e3d::dx12
