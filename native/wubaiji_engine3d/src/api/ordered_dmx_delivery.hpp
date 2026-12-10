#pragma once

#include "wubaiji_abi.h"
#include "render/control_presentation_receipts.hpp"
#include <nlohmann/json.hpp>

#include <algorithm>
#include <deque>
#include <optional>
#include <string>
#include <string_view>
#include <utility>

namespace e3d::dx12 {

// EngineSession serializes this queue and its counters with queue_mutex_.
// The render thread holds one receipt identity through submission and Present.
inline bool ordered_final_token(std::string_view token) {
    constexpr std::string_view prefix = "dx12-ordered-v1:";
    return token.starts_with(prefix) && token.size() > prefix.size();
}

template<class Frame>
class OrderedDmxDelivery {
public:
    void configure(std::string token, size_t domain_bytes) {
        cancelled_ += queue_.size() + static_cast<size_t>(inflight_.has_value());
        queue_.clear();
        inflight_.reset();
        ++epoch_;
        token_ = std::move(token);
        domain_bytes_ = domain_bytes;
        last_tick_ = -1;
        failed_presents_ = 0;
    }

    bool enabled() const { return domain_bytes_ != 0; }
    bool failed() const { return failed_presents_ >= 16; }
    bool work_pending() const { return !failed() && !inflight_ && !queue_.empty(); }
    bool inflight() const { return inflight_.has_value(); }
    uint64_t epoch() const { return epoch_; }

    WubaijiDx12Status offer(Frame&& frame) {
        if (!enabled() || frame.token != token_ || frame.tick <= last_tick_ || frame.sequence < 0
            || frame.bytes.size() != domain_bytes_) return WUBAIJI_DX12_ERR_INVALID_ARG;
        if (failed()) return WUBAIJI_DX12_ERR_STATE;
        const size_t max_bytes = 16u * 1024u * 1024u;
        const size_t limit = std::clamp(max_bytes / domain_bytes_, size_t{1}, size_t{32});
        if (queue_.size() + static_cast<size_t>(inflight()) >= limit) {
            ++busy_;
            return WUBAIJI_DX12_ERR_CONTROL_BUSY;
        }
        queue_.push_back(std::move(frame));
        last_tick_ = queue_.back().tick;
        ++accepted_;
        return WUBAIJI_DX12_OK;
    }

    std::optional<Frame> begin_for_render() {
        if (!work_pending()) return std::nullopt;
        auto frame = std::move(queue_.front());
        queue_.pop_front();
        inflight_ = ControlInputIdentity{frame.sequence, frame.tick, domain_bytes_, true};
        return frame;
    }

    bool confirm(uint64_t epoch, const std::optional<ControlInputIdentity>& input,
                 const WindowPresentAttempt& present, uint64_t render_generation) {
        if (!inflight_ || !input || epoch != epoch_ || inflight_->sequence != input->sequence
            || inflight_->tick != input->tick || inflight_->payload_bytes != input->payload_bytes
            || !input->complete_domain || !present.attempted || present.occluded
            || present.swapchain_generation != render_generation || failed()) {
            return false;
        }
        if (present.hresult != 0) {
            ++failed_presents_;
            return false;
        }
        failed_presents_ = 0;
        inflight_.reset();
        ++presented_;
        return true;
    }

    auto status() const {
        return nlohmann::json{{"enabled", enabled()}, {"epoch", epoch_}, {"accepted", accepted_},
                              {"pending", queue_.size()}, {"inFlight", inflight()},
                              {"presented", presented_}, {"busy", busy_}, {"cancelled", cancelled_},
                              {"failedPresents", failed_presents_}, {"failed", failed()}};
    }

private:
    std::string token_;
    size_t domain_bytes_ = 0;
    int64_t last_tick_ = -1;
    uint32_t failed_presents_ = 0;
    uint64_t epoch_ = 0, accepted_ = 0, presented_ = 0, busy_ = 0, cancelled_ = 0;
    std::deque<Frame> queue_;
    std::optional<ControlInputIdentity> inflight_;
};

} // namespace e3d::dx12
