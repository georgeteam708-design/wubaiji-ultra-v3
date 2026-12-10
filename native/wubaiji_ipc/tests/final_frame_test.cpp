#include "final_frame.hpp"

#include <algorithm>
#include <limits>
#include <stdexcept>
#include <vector>

using namespace wubaiji::ipc;

void require(bool condition) {
    if (!condition) throw std::runtime_error("Final frame check failed");
}

int main() {
    FinalEncoder encoder;
    std::array<Row, max_rows> rows{};
    for (size_t index = 0; index < rows.size(); ++index) {
        rows[index].universe = static_cast<uint32_t>(2 * index + 1);
        rows[index].revision = std::numeric_limits<uint64_t>::max() - index;
        for (size_t channel = 0; channel < payload_size; ++channel) {
            rows[index].payload[channel] = static_cast<uint8_t>(5 * index + channel);
        }
    }
    FinalStamp stamp{3, 4, 5, 6, 7, wire::FrameSource::FinalOutputJournal, true,
                     wire::FrameClock(2.5, 121.25, 102.5, 100), wire::PhysicalInput(9, 10, 0.5, 102)};
    const auto bytes = encoder.encode(stamp, rows);
    const auto* cooked = verify_final(bytes);
    require(cooked && cooked->generation() == 3 && cooked->document_revision() == 4 && cooked->epoch() == 5
            && cooked->sequence() == 6 && cooked->initial_unsubmitted_prefix() == 7 && cooked->playing());
    require(cooked->clock()->authored_seconds() == 121.25 && cooked->physical_input()->ordinal() == 10);
    require(cooked->rows()->size() == rows.size());
    for (size_t index = 0; index < rows.size(); ++index) {
        const auto* encoded = cooked->rows()->Get(static_cast<flatbuffers::uoffset_t>(index));
        require(encoded->revision() == rows[index].revision && encoded->universe() == rows[index].universe);
        require(std::equal(rows[index].payload.begin(), rows[index].payload.end(), encoded->payload()->data()));
    }

    std::vector<uint8_t> corrupted(bytes.begin(), bytes.end());
    corrupted[8] = 0;
    require(!verify_final(corrupted));
    require(!verify_final(bytes.first(bytes.size() - 1)));
    std::vector<uint8_t> padded(bytes.begin(), bytes.end());
    padded.push_back(0);
    require(!verify_final(padded));
    require(encoder.encode(stamp, {}).empty());
    rows[1].universe = rows[0].universe;
    require(encoder.encode(stamp, rows).empty());
    rows[1].universe = 3;
    stamp.clock = wire::FrameClock(0.25, 10, 102.5, 100);
    require(encoder.encode(stamp, rows).empty());
    stamp.source = wire::FrameSource::StoppedLayers;
    require(verify_final(encoder.encode(stamp, rows)));
    stamp.clock = wire::FrameClock(0, std::numeric_limits<double>::quiet_NaN(), 100, 100);
    require(encoder.encode(stamp, rows).empty());
}
