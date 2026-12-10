#include "control_authority.hpp"
#include "final_inbox.hpp"
#include "windows_pipe.hpp"

#include <windows.h>

#include <array>
#include <cstdio>
#include <exception>
#include <memory>
#include <stdexcept>
#include <string>
#include <thread>

using namespace wubaiji::ipc;

namespace {

void require(bool cond, const char* msg) {
    if (!cond) throw std::runtime_error(msg);
}

struct SinkState {
    unsigned finals = 0;
    unsigned holds = 0;
    static bool on_control(void* ctx, const ControlView& view, const NativeInput& input) noexcept {
        auto& s = *static_cast<SinkState*>(ctx);
        if (const auto* f = view.final()) {
            if (f->rows()->size() != 2) return false;
            if (f->rows()->Get(0)->universe() != 1 || f->rows()->Get(1)->universe() != 2) return false;
            if (f->rows()->Get(0)->payload()->Get(0) != 0xA5 || f->rows()->Get(1)->payload()->Get(511) != 0x5A) {
                return false;
            }
            if (input.epoch != 7 || input.ordinal != 1) return false;
            ++s.finals;
            return true;
        }
        if (const auto* h = view.hold()) {
            if (h->actual_sequence() != 1 || h->source_observer_epoch() != 42) return false;
            if (input.epoch != 7 || input.ordinal != 1) return false;
            ++s.holds;
            return true;
        }
        return false;
    }
};

} // namespace

int main() try {
    const int self_pid = static_cast<int>(GetCurrentProcessId());
    char session_buf[33]{};
    std::snprintf(session_buf, sizeof(session_buf), "a1b2c3d4e5f60718%08x%08x",
                  static_cast<unsigned>(self_pid), 0x20261209u);
    const std::string session(session_buf);

    std::exception_ptr sender_err;
    std::thread server([&]() {
        try {
            WindowsPipe pipe;
            pipe.listen_and_accept(session, self_pid, 5000);
            FinalEncoder fenc;
            HoldEncoder henc;
            ProgrammeClockEncoder penc;

            std::array<Row, 2> rows{};
            rows[0].universe = 1;
            rows[0].revision = 10;
            rows[0].payload[0] = 0xA5;
            rows[1].universe = 2;
            rows[1].revision = 11;
            rows[1].payload[511] = 0x5A;

            const FinalStamp fstamp{
                1, 1, 7, 1, 0, wire::FrameSource::FinalOutputJournal, true,
                wire::FrameClock(0.0, 12.5, 100.0, 100.0), std::nullopt};
            const auto fpkt = fenc.encode(fstamp, rows);
            require(!fpkt.empty(), "FinalFrame encode failed");
            require(pipe.write_all(fpkt, nng_clock() + 2000) == NNG_OK, "write FinalFrame failed");

            const HoldStamp hstamp{
                1, 1, 7, 1, 42, wire::HoldClock(0.125, 100.125, 100.0), std::nullopt};
            const auto hpkt = henc.encode(hstamp);
            require(!hpkt.empty(), "ConfirmedHold encode failed");
            require(pipe.write_all(hpkt, nng_clock() + 2000) == NNG_OK, "write ConfirmedHold failed");

            const ProgrammeClockStamp pstamp{"tok-1", "prog-main", 3, 250000, true};
            const auto ppkt = penc.encode(pstamp);
            require(!ppkt.empty(), "ProgrammeClockUpdate encode failed");
            require(pipe.write_all(ppkt, nng_clock() + 2000) == NNG_OK, "write ProgrammeClock failed");

            std::array<uint8_t, 1> ack{};
            require(pipe.read_exact(ack, nng_clock() + 2000) == NNG_OK && ack[0] == 0x77, "ack failed");
        } catch (...) {
            sender_err = std::current_exception();
        }
    });

    WindowsPipe client;
    client.connect(session, self_pid, 5000);
    auto inbox = std::make_unique<FinalInbox>(client, InboxMode::final_and_hold);
    ControlAuthority auth(true, false);
    const DocumentStamp doc{1, 1, {0x33}};
    require(auth.begin_document(doc) && auth.acknowledge_document(doc), "document ack failed");

    SinkState sink{};
    require(inbox->receive(nng_clock() + 2000) == NNG_OK, "recv FinalFrame failed");
    require(auth.accept(inbox->front_control(), {SinkState::on_control, &sink}) == ControlResult::accepted,
            "accept FinalFrame failed");
    inbox->pop();

    require(inbox->receive(nng_clock() + 2000) == NNG_OK, "recv ConfirmedHold failed");
    require(auth.accept(inbox->front_control(), {SinkState::on_control, &sink}) == ControlResult::accepted,
            "accept ConfirmedHold failed");
    inbox->pop();

    require(inbox->receive(nng_clock() + 2000) == NNG_OK, "recv ProgrammeClock failed");
    const auto view = inbox->front_control();
    require(view.programme_clock() != nullptr, "expected ProgrammeClockUpdate");
    require(view.programme_clock()->revision() == 3 && view.programme_clock()->position_us() == 250000 &&
            view.programme_clock()->playing(), "ProgrammeClock fields mismatch");
    inbox->pop();

    const std::array<uint8_t, 1> ack{0x77};
    require(client.write_all(ack, nng_clock() + 2000) == NNG_OK, "send ack failed");

    server.join();
    if (sender_err) std::rethrow_exception(sender_err);
    require(sink.finals == 1 && sink.holds == 1, "unexpected sink counts");
    std::printf("wubaiji_ipc_pipe_roundtrip PASS (WB3D WireEnvelope FinalFrame + ConfirmedHold + ProgrammeClock)\n");
    return 0;
} catch (const std::exception& ex) {
    std::fprintf(stderr, "wubaiji_ipc_pipe_roundtrip FAIL: %s\n", ex.what());
    return 1;
}
