#include "control_authority.hpp"
#include "final_inbox.hpp"

#include <windows.h>

#include <algorithm>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string>

using namespace wubaiji::ipc;

namespace {

constexpr DocumentStamp document{3, 4, {77}};

void require(bool value, const char* problem) {
    if (!value) throw std::runtime_error(problem);
}

std::span<const uint8_t> actual(FinalEncoder& encoder, const Row& row, uint64_t sequence, double elapsed) {
    const FinalStamp stamp{3, 4, 7, sequence, 0, wire::FrameSource::FinalOutputJournal,
                           true, {elapsed, 120 + elapsed, 100 + elapsed, 100},
                           wire::PhysicalInput(8, sequence, elapsed, 100)};
    return encoder.encode(stamp, std::span(&row, 1));
}

bool disconnected(nng_err code) {
    // The pinned Winpipe callback also maps internal close and zero-byte receive codes as Win32 errors.
    const auto remapped = static_cast<int>(code) - static_cast<int>(NNG_ESYSERR);
    return code == NNG_ECLOSED || code == NNG_ECONNSHUT || code == NNG_ECONNRESET ||
           remapped == NNG_ECLOSED || remapped == NNG_ECONNSHUT;
}

void sender(WindowsPipe& pipe, bool final_only) {
    FinalEncoder final;
    HoldEncoder hold;
    std::array<uint8_t, max_wire_size> joined{};
    size_t length = 0;
    const auto append = [&](std::span<const uint8_t> bytes) {
        require(!bytes.empty() && length + bytes.size() <= joined.size(), "section overflow");
        std::copy(bytes.begin(), bytes.end(), joined.data() + length);
        length += bytes.size();
    };
    Row row{2, 9, {}};
    for (size_t index = 0; index < row.payload.size(); ++index) row.payload[index] = static_cast<uint8_t>(index + 47);
    append(actual(final, row, 1, 0));
    append(hold.encode({3, 4, 7, 1, 29, {0.125, 100.125, 100}, wire::PhysicalInput(8, 1, 0.125, 100)}));
    row.revision++;
    append(actual(final, row, 2, 0.25));
    const auto packet = std::span(joined).first(length);
    require(pipe.write_all(packet.first(2), nng_clock() + 1000) == NNG_OK, "prefix send failed");
    nng_msleep(8);
    require(pipe.write_all(packet.subspan(2), nng_clock() + 1000) == NNG_OK, "body send failed");
    std::array<uint8_t, 1> receipt{};
    const auto reply = pipe.read_exact(receipt, nng_clock() + 2000);
    auto terminal = reply;
    if (!final_only) {
        require(reply == NNG_OK && receipt[0] == 54, "acceptance receipt missing");
        std::array<uint8_t, 12> bad_prefix{8};
        require(pipe.write_all(bad_prefix, nng_clock() + 1000) == NNG_OK, "malformed witness not sent");
        terminal = pipe.read_exact(receipt, nng_clock() + 2000);
    }
    if (!disconnected(terminal)) throw std::runtime_error("Unexpected terminal status " + std::to_string(terminal));
    std::cout << "{\"peer_disconnect_code\":" << static_cast<int>(terminal) << "}\n";
}

struct Applied {
    unsigned packets = 0;
    size_t bytes = 0;

    static bool append(void* target, const ControlView& view, const NativeInput& input) noexcept {
        auto& seen = *static_cast<Applied*>(target);
        if (input.epoch != 8) return false;
        if (const auto* frame = view.final()) {
            const auto first = seen.packets == 0;
            if ((!first && seen.packets != 2) || input.ordinal != (first ? 1u : 2u) ||
                input.seconds != (first ? 0 : 0.25) || input.rebind != first ||
                frame->rows()->size() != 1 || frame->clock()->authored_seconds() != (first ? 120 : 120.25)) {
                return false;
            }
            const auto* row = frame->rows()->Get(0);
            if (row->universe() != 2 || row->revision() != (first ? 9u : 10u)) return false;
            for (flatbuffers::uoffset_t index = 0; index < payload_size; ++index) {
                if (row->payload()->Get(index) != static_cast<uint8_t>(index + 47)) return false;
            }
            seen.bytes += payload_size;
        } else if (seen.packets != 1 || view.hold()->source_observer_epoch() != 29 ||
                   input.ordinal != 1 || input.seconds != 0.125 || input.rebind) {
            return false;
        }
        ++seen.packets;
        return true;
    }
};

void receiver(WindowsPipe& pipe, bool final_only) {
    auto inbox = final_only ? std::make_unique<FinalInbox>(pipe)
                            : std::make_unique<FinalInbox>(pipe, InboxMode::final_and_hold);
    ControlAuthority authority(!final_only, true);
    require(authority.begin_document(document) && authority.acknowledge_document(document), "invalid document");
    Applied seen;
    FinalReadInfo first{};
    require(inbox->receive(nng_clock() + 2000, &first) == NNG_OK, "first final not delivered");
    require(inbox->front() == inbox->front_control().final() && inbox->front(), "legacy final view differs");
    require(first.initial_reads >= 2 && first.buffered_for_next > 0, "test did not split and coalesce bytes");
    require(authority.accept(inbox->front_control(), {Applied::append, &seen}) == ControlResult::accepted,
            "first native sink rejected");
    inbox->pop();
    if (final_only) {
        require(inbox->receive(nng_clock() + 2000) == NNG_EPROTO && !inbox->front_control(),
                "legacy inbox received an unnegotiated hold");
    } else {
        for (unsigned index = 0; index < 2; ++index) {
            FinalReadInfo info{};
            require(inbox->receive(nng_clock() + 2000, &info) == NNG_OK && info.from_buffer > 0,
                    "coalesced control not delivered in order");
            require(authority.accept(inbox->front_control(), {Applied::append, &seen}) == ControlResult::accepted,
                    "later native sink rejected");
            inbox->pop();
        }
        const std::array<uint8_t, 1> receipt{54};
        require(pipe.write_all(receipt, nng_clock() + 1000) == NNG_OK, "cannot send receipt");
        require(inbox->receive(nng_clock() + 2000) == NNG_EPROTO && !inbox->front_control(),
                "malformed packet was published");
    }
    const auto expected_messages = final_only ? 1u : 3u;
    const auto expected_bytes = final_only ? 512u : 1024u;
    require(seen.packets == expected_messages && seen.bytes == expected_bytes, "native sink coverage differs");
    std::cout << "{\"controls\":" << seen.packets << ",\"compared_bytes\":" << seen.bytes
              << ",\"held_controls\":" << (final_only ? 0 : 1) << ",\"protocol_close\":true"
              << ",\"split_reads\":" << first.initial_reads << ",\"buffered_bytes\":" << first.buffered_for_next << "}\n";
}

} // namespace

int main(int argc, char** argv) try {
    require(argc == 4 || argc == 5, "expected role, session, capability and peer");
    const std::string_view mode(argv[1]), capability(argv[3]);
    require(capability == "hold" || capability == "legacy", "unknown poll mode");
    WindowsPipe pipe;
    if (mode == "send" && argc == 5) {
        pipe.listen_and_accept(argv[2], std::stoi(argv[4]), 5000);
        sender(pipe, capability == "legacy");
    } else if (mode == "receive" && argc == 4) {
        int peer = 0;
        require(static_cast<bool>(std::cin >> peer), "missing named pipe peer");
        pipe.connect(argv[2], peer, 5000);
        receiver(pipe, capability == "legacy");
    } else {
        throw std::runtime_error("unknown role");
    }
    return 0;
} catch (const std::exception& error) {
    std::cerr << error.what() << '\n';
    return 1;
}
