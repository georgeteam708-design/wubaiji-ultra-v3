#include "control_authority.hpp"

#include <limits>
#include <stdexcept>
#include <vector>

using namespace wubaiji::ipc;

void check(bool result, const char* message) {
    if (!result) throw std::runtime_error(message);
}

struct Witness {
    bool succeed = true;
    unsigned actual = 0, holds = 0;
    NativeInput native{};

    ControlSink sink() {
        return {[](void* context, const ControlView& view, const NativeInput& native) noexcept {
            auto& log = *static_cast<Witness*>(context);
            if (!log.succeed) return false;
            if (const auto* frame = view.final()) {
                if (frame->rows()->size() != 1 || frame->rows()->Get(0)->payload()->Get(511) != 0xcc) return false;
                ++log.actual;
            } else {
                if (view.hold()->source_observer_epoch() != 8) return false;
                ++log.holds;
            }
            log.native = native;
            return true;
        }, this};
    }
};

struct Fixture {
    FinalEncoder finals;
    HoldEncoder holds;
    DocumentStamp doc{3, 4, {21}};
    Row row{1, 9, {}};

    Fixture() { row.payload.back() = 0xcc; }

    ControlView actual(uint64_t epoch, uint64_t sequence, double origin, double captured,
                       std::optional<wire::PhysicalInput> physical = std::nullopt) {
        const FinalStamp stamp{doc.generation, doc.revision, epoch, sequence, 0, wire::FrameSource::FinalOutputJournal,
                               true, {captured - origin, 120.0, captured, origin}, physical};
        return verify_control(finals.encode(stamp, std::span(&row, 1)), true);
    }

    ControlView confirmed(uint64_t epoch, uint64_t sequence, double origin, double captured,
                          std::optional<wire::PhysicalInput> physical = std::nullopt) {
        const HoldStamp stamp{doc.generation, doc.revision, epoch, sequence, 8,
                              {captured - origin, captured, origin}, physical};
        return verify_control(holds.encode(stamp), true);
    }
};

void document_barrier() {
    ControlAuthority authority(true, false);
    Fixture fixture;
    Witness log;
    const auto before = fixture.doc;
    const auto a = fixture.actual(2, 1, 100, 100);
    check(authority.accept(a, log.sink()) == ControlResult::wrong_document, "accepted before any document");
    check(authority.begin_document(before) && !authority.begin_document(before), "pending document overwritten");
    check(authority.accept(a, log.sink()) == ControlResult::wrong_document, "pending treated as acknowledged");
    check(authority.acknowledge_document(before) && !authority.acknowledge_document(before), "duplicate ack");
    check(authority.accept(a, log.sink()) == ControlResult::accepted && log.native.rebind, "first final");
    check(!authority.begin_document(before), "allowed stale document");

    auto compatible = before;
    compatible.revision++;
    check(authority.begin_document(compatible), "rejected compatible revision");
    check(authority.accept(fixture.actual(2, 2, 100, 100.125), log.sink()) == ControlResult::accepted,
          "compatible pending revision blocked old frames");
    fixture.doc = compatible;
    check(authority.accept(fixture.actual(2, 3, 100, 100.25), log.sink()) == ControlResult::wrong_document,
          "ack advanced too soon");
    check(!authority.acknowledge_document(before) && authority.acknowledge_document(compatible), "incorrect ack matched");
    check(authority.accept(fixture.actual(2, 3, 100, 100.25), log.sink()) == ControlResult::accepted &&
          !log.native.rebind, "compatible metadata reset the live binding");

    auto changed = compatible;
    changed.revision++;
    changed.control_key[0]++;
    check(authority.begin_document(changed), "failed to offer binding change");
    check(authority.accept(fixture.actual(2, 4, 100, 100.375), log.sink()) == ControlResult::document_change_pending,
          "incompatible metadata allowed old actual");
    check(authority.accept(fixture.confirmed(2, 3, 100, 100.375), log.sink()) == ControlResult::document_change_pending,
          "incompatible metadata allowed old hold");
    check(authority.acknowledge_document(changed), "failed binding ack");
    fixture.doc = changed;
    check(authority.accept(fixture.confirmed(2, 3, 100, 100.375), log.sink()) == ControlResult::invalid_hold,
          "hold established new binding");
    check(authority.accept(fixture.actual(4, 1, 200, 200), log.sink()) == ControlResult::accepted && log.native.rebind,
          "binding change did not rearm the first final");
}

void original_and_hold() {
    ControlAuthority authority(true, true);
    Fixture fixture;
    Witness log;
    check(authority.begin_document(fixture.doc) && authority.acknowledge_document(fixture.doc), "document setup");
    const auto a = fixture.actual(7, 1, 100, 100, wire::PhysicalInput(3, 1, 0, 100));
    log.succeed = false;
    check(authority.accept(a, log.sink()) == ControlResult::sink_rejected, "failed native first final");
    log.succeed = true;
    check(authority.accept(a, log.sink()) == ControlResult::accepted && log.native.rebind, "state consumed before submit");
    check(authority.accept(fixture.confirmed(7, 2, 100, 100.125, wire::PhysicalInput(3, 1, 0.125, 100)), log.sink())
              == ControlResult::invalid_hold, "hold advanced actual sequence");
    check(authority.accept(fixture.confirmed(7, 1, 100, 100.125, wire::PhysicalInput(3, 2, 0.125, 100)), log.sink())
              == ControlResult::invalid_physical_input, "hold consumed another ordinal");
    const auto h = fixture.confirmed(7, 1, 100, 100.125, wire::PhysicalInput(3, 1, 0.125, 100));
    log.succeed = false;
    check(authority.accept(h, log.sink()) == ControlResult::sink_rejected, "native hold failure not returned");
    log.succeed = true;
    check(authority.accept(h, log.sink()) == ControlResult::accepted && !log.native.rebind &&
          log.native.ordinal == 1 && log.native.seconds == 0.125 && log.actual == 1 && log.holds == 1,
          "hold altered the last actual identity or was synthesized as an actual");
    check(authority.accept(h, log.sink()) == ControlResult::invalid_hold, "same watermark accepted twice");
    check(authority.accept(fixture.actual(7, 2, 100, 100.25), log.sink()) == ControlResult::invalid_physical_input,
          "missing alias accepted");
    check(authority.accept(fixture.actual(7, 3, 100, 100.25, wire::PhysicalInput(3, 2, 0.25, 100)), log.sink())
              == ControlResult::discontinuous_final, "lost sequence accepted");
    check(authority.accept(fixture.actual(7, 2, 99, 100.25, wire::PhysicalInput(3, 2, 0.25, 100)), log.sink())
              == ControlResult::discontinuous_final, "changed original clock accepted");
    check(authority.accept(fixture.actual(7, 2, 100, 100.25, wire::PhysicalInput(3, 2, 0.25, 100)), log.sink())
              == ControlResult::accepted, "hold consumed a wire or native ordinal");
    check(authority.accept(fixture.actual(8, 2, 100.25, 100.375, wire::PhysicalInput(3, 3, 0.375, 100)), log.sink())
              == ControlResult::invalid_physical_input, "wire rebind within an alias without its first frame");
    check(authority.accept(fixture.actual(8, 1, 100.25, 100.375, wire::PhysicalInput(3, 3, 0.375, 100)), log.sink())
              == ControlResult::accepted && !log.native.rebind && log.native.epoch == 3 && log.native.ordinal == 3,
          "play/stop wire transition discarded the existing physical continuity");
    check(authority.accept(fixture.actual(9, 1, 101, 101, wire::PhysicalInput(4, 1, 0, 101)), log.sink())
              == ControlResult::accepted && log.native.rebind && log.native.epoch == 4, "physical owner change");
}

void wire_and_legacy_bounds() {
    Fixture fixture;
    HoldStamp stamp{3, 4, 1, 2, 8, {0.25, 100.25, 100}, wire::PhysicalInput(3, 2, 0.25, 100)};
    const auto bytes = fixture.holds.encode(stamp);
    check(verify_control(bytes, true).hold() && !verify_control(bytes, false), "hold negotiation changed wire mode");
    check(!verify_control(bytes.first(bytes.size() - 1), true), "truncated hold verified");
    std::vector<uint8_t> padded(bytes.begin(), bytes.end());
    padded.push_back(0);
    check(!verify_control(padded, true), "trailing bytes verified");
    padded.pop_back();
    padded[8] = 0;
    check(!verify_control(padded, true), "wrong identifier verified");
    stamp.clock = wire::HoldClock(0.125, 100.25, 100);
    check(fixture.holds.encode(stamp).empty(), "encoder admitted a forged watermark");

    ControlAuthority authority(false, false);
    Witness log;
    check(authority.begin_document(fixture.doc) && authority.acknowledge_document(fixture.doc), "legacy setup");
    const auto maximum = std::numeric_limits<uint64_t>::max();
    check(authority.accept(fixture.actual(1, maximum, 100, 100), log.sink()) == ControlResult::accepted,
          "legacy first final lost support for known sequence");
    check(authority.accept(fixture.actual(1, 1, 100, 100.125), log.sink()) == ControlResult::discontinuous_final,
          "allowed counter wrap");
    check(authority.accept(fixture.confirmed(1, maximum, 100, 100.125), log.sink()) == ControlResult::invalid_hold,
          "unnegotiated hold accepted");
    check(authority.accept(fixture.actual(2, 1, 101, 101), log.sink()) == ControlResult::accepted, "next legacy epoch");
    check(authority.accept(fixture.actual(2, 2, 101, 101.75), log.sink()) == ControlResult::discontinuous_final,
          "legacy maximum gap enlarged");
}

int main() {
    document_barrier();
    original_and_hold();
    wire_and_legacy_bounds();
}
