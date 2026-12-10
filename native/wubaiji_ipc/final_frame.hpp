#pragma once

#include "engine3d_generated.h"

#include <array>
#include <cstddef>
#include <cstdint>
#include <optional>
#include <span>

namespace wubaiji::ipc {

namespace wire = wubaiji::engine3d::wire;

inline constexpr uint32_t kWireSchemaVersion = 3u;
inline constexpr size_t payload_size = 512;
inline constexpr size_t max_rows = 96;
inline constexpr size_t max_wire_size = 64 * 1024;

using Payload = std::array<uint8_t, payload_size>;

struct Row {
    uint32_t universe;
    uint64_t revision;
    Payload payload;
};

struct FinalStamp {
    uint64_t generation;
    uint64_t document_revision;
    uint64_t epoch;
    uint64_t sequence;
    uint64_t initial_unsubmitted_prefix;
    wire::FrameSource source;
    bool playing;
    wire::FrameClock clock;
    std::optional<wire::PhysicalInput> physical_input;
};

class FinalEncoder {
public:
    FinalEncoder();

    // The returned bytes remain valid until this encoder is used again.
    std::span<const uint8_t> encode(const FinalStamp& stamp, std::span<const Row> rows);

private:
    flatbuffers::FlatBufferBuilder builder_;
};

// Validate before access. The caller owns the backing buffer for the returned view.
const wire::FinalFrame* verify_final(std::span<const uint8_t> packet);

} // namespace wubaiji::ipc
