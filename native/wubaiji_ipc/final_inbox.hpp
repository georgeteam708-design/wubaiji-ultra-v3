#pragma once

#include "control_message.hpp"
#include "windows_pipe.hpp"

#include <rigtorp/SPSCQueue.h>

namespace wubaiji::ipc {

struct FinalReadInfo {
    size_t from_buffer;
    size_t tail;
    size_t buffered_for_next;
    unsigned initial_reads;
};

enum class InboxMode { final_only, final_and_hold };

// One pipe reader fills slots and one renderer consumes them. A frame view is
// valid through pop(). Full queues stop reading and let the pipe apply pressure.
class FinalInbox {
public:
    explicit FinalInbox(WindowsPipe& pipe, InboxMode mode = InboxMode::final_only);
    nng_err receive(nng_time deadline, FinalReadInfo* info = nullptr);
    const wire::FinalFrame* front();
    ControlView front_control();
    void pop();

private:
    static constexpr uint8_t slot_count = 16;
    struct Slot {
        alignas(uint64_t) std::array<uint8_t, max_wire_size> bytes;
        ControlView view;
    };

    std::array<Slot, slot_count> slots_;
    WindowsPipe& pipe_;
    InboxMode mode_;
    std::array<uint8_t, max_wire_size> pending_;
    size_t pending_size_ = 0;
    rigtorp::SPSCQueue<uint8_t> available_{slot_count};
    rigtorp::SPSCQueue<uint8_t> ready_{slot_count};
};

} // namespace wubaiji::ipc
