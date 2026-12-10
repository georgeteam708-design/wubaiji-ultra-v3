#include "final_inbox.hpp"

#include <algorithm>

namespace wubaiji::ipc {

FinalInbox::FinalInbox(WindowsPipe& pipe, InboxMode mode) : pipe_(pipe), mode_(mode) {
    for (uint8_t index = 0; index < slot_count; ++index) available_.emplace(index);
}

nng_err FinalInbox::receive(nng_time deadline, FinalReadInfo* info) {
    const auto* index = available_.front();
    if (!index) return NNG_EAGAIN;

    constexpr size_t prefix_size = sizeof(flatbuffers::uoffset_t);
    auto& slot = slots_[*index];
    std::span bytes(slot.bytes);
    const auto buffered = pending_size_;
    auto received = buffered;
    std::copy_n(pending_.data(), pending_size_, bytes.data());
    pending_size_ = 0;
    unsigned initial_reads = 0;
    while (received < prefix_size) {
        // A byte pipe may return part of a frame, the entire frame or the start of the next frame.
        const auto result = pipe_.read_some(bytes.subspan(received), deadline);
        if (result.error != NNG_OK) {
            if (result.error == NNG_ETIMEDOUT && received > 0) {
                pending_size_ = received;
                std::copy_n(bytes.data(), received, pending_.data());
            }
            return result.error;
        }
        received += result.bytes;
        ++initial_reads;
    }
    const auto size = flatbuffers::ReadScalar<flatbuffers::uoffset_t>(bytes.data());
    if (size < 8 || size > bytes.size() - prefix_size) {
        pipe_.close();
        return NNG_EPROTO;
    }
    const auto packet_size = prefix_size + size;
    const size_t tail = received < packet_size ? packet_size - received : 0;
    if (tail) {
        const auto result = pipe_.read_exact(bytes.subspan(received, tail), deadline);
        if (result != NNG_OK) return result;
        received += tail;
    }

    slot.view = verify_control(bytes.first(packet_size), mode_ == InboxMode::final_and_hold);
    if (!slot.view) {
        pipe_.close();
        return NNG_EPROTO;
    }
    pending_size_ = received - packet_size;
    std::copy_n(bytes.data() + packet_size, pending_size_, pending_.data());
    if (info) *info = {buffered, tail, pending_size_, initial_reads};
    const auto accepted = *index;
    available_.pop();
    ready_.emplace(accepted);
    return NNG_OK;
}

const wire::FinalFrame* FinalInbox::front() {
    return front_control().final();
}

ControlView FinalInbox::front_control() {
    const auto* index = ready_.front();
    return index ? slots_[*index].view : ControlView{};
}

void FinalInbox::pop() {
    const auto index = *ready_.front();
    ready_.pop();
    available_.emplace(index);
}

} // namespace wubaiji::ipc
