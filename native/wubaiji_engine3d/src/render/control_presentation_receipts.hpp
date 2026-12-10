#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <optional>
#include <string>
#include <utility>
#include <vector>

namespace e3d::dx12 {

struct ControlInputIdentity {
    int64_t sequence;
    int64_t tick;
    size_t payload_bytes;
    bool complete_domain;
};

struct WindowPresentAttempt {
    bool attempted = false;
    bool occluded = false;
    bool proxy_swapchain = false;
    int32_t hresult = 0;
    uint32_t render_id = 0;
    uint64_t swapchain_generation = 0;
    int64_t started_qpc = 0;
    int64_t returned_qpc = 0;
    std::optional<uint32_t> dxgi_last_present_count;

    const char* result() const {
        if (!attempted) return "not_attempted";
        if (hresult == 0) return "submitted";
        if (occluded) return "occluded";
        return hresult < 0 ? "failed" : "other_status";
    }
};

struct ControlPresentationReceipt {
    uint64_t cursor = 0;
    std::optional<std::string> token;
    std::optional<ControlInputIdentity> input;
    WindowPresentAttempt present;
};

struct ControlPresentationPage {
    uint64_t oldest = 0;
    uint64_t latest = 0;
    uint64_t next_cursor = 0;
    uint64_t lost = 0;
    std::vector<ControlPresentationReceipt> records;
};

// Bounded window Present attempts. There is no display or physical output
// confirmation here. A reader never drains or waits on the render state.
template <size_t Capacity = 512>
class ControlPresentationReceipts {
    static_assert(Capacity > 0);

public:
    static constexpr size_t max_page_size = 128;
    static constexpr size_t max_token_size = 256;

    void record(std::optional<std::string> token, std::optional<ControlInputIdentity> input,
                const WindowPresentAttempt& attempt) {
        if (!attempt.attempted) return;
        std::lock_guard lock(mutex_);
        ++latest_;
        rows_[(latest_ - 1) % Capacity] = {latest_, std::move(token), input, attempt};
    }

    ControlPresentationPage read(uint64_t after, size_t limit) const {
        ControlPresentationPage page;
        page.next_cursor = after;
        page.records.reserve(std::min(limit, max_page_size));
        std::lock_guard lock(mutex_);
        page.latest = latest_;
        page.oldest = latest_ == 0 ? 0 : latest_ - std::min<uint64_t>(latest_, Capacity) + 1;
        if (after >= latest_) return page;
        const uint64_t first = std::max(after + 1, page.oldest);
        page.lost = first - (after + 1);
        const uint64_t count = std::min<uint64_t>(latest_ - first + 1, std::min(limit, max_page_size));
        for (uint64_t index = 0; index < count; ++index) {
            page.records.push_back(rows_[(first + index - 1) % Capacity]);
        }
        if (!page.records.empty()) page.next_cursor = page.records.back().cursor;
        return page;
    }

private:
    mutable std::mutex mutex_;
    uint64_t latest_ = 0;
    std::array<ControlPresentationReceipt, Capacity> rows_;
};

} // namespace e3d::dx12
