#pragma once

#include "final_frame.hpp"

#include <string_view>

namespace wubaiji::ipc {

struct HoldStamp {
    uint64_t generation;
    uint64_t document_revision;
    uint64_t epoch;
    uint64_t actual_sequence;
    uint64_t source_observer_epoch;
    wire::HoldClock clock;
    std::optional<wire::PhysicalInput> physical_input;
};

struct ProgrammeClockStamp {
    std::string_view token;
    std::string_view programme_id;
    uint64_t revision = 0;
    int64_t position_us = 0;
    bool playing = false;
};

class HoldEncoder {
public:
    // Remains valid until this encoder is used again.
    std::span<const uint8_t> encode(const HoldStamp& stamp);

private:
    flatbuffers::FlatBufferBuilder builder_{256};
};

class ProgrammeClockEncoder {
public:
    // Remains valid until this encoder is used again.
    std::span<const uint8_t> encode(const ProgrammeClockStamp& stamp);

private:
    flatbuffers::FlatBufferBuilder builder_{256};
};

// Initiated only by structural and semantic wire verification. Borrows packet bytes.
class ControlView {
public:
    ControlView() = default;
    explicit operator bool() const { return final_ || hold_ || clock_; }
    const wire::FinalFrame* final() const { return final_; }
    const wire::ConfirmedHold* hold() const { return hold_; }
    const wire::ProgrammeClockUpdate* programme_clock() const { return clock_; }

private:
    explicit ControlView(const wire::FinalFrame* frame) : final_(frame) {}
    explicit ControlView(const wire::ConfirmedHold* hold) : hold_(hold) {}
    explicit ControlView(const wire::ProgrammeClockUpdate* clock) : clock_(clock) {}
    friend ControlView verify_control(std::span<const uint8_t>, bool);

    const wire::FinalFrame* final_ = nullptr;
    const wire::ConfirmedHold* hold_ = nullptr;
    const wire::ProgrammeClockUpdate* clock_ = nullptr;
};

ControlView verify_control(std::span<const uint8_t> packet, bool allow_hold);

} // namespace wubaiji::ipc
