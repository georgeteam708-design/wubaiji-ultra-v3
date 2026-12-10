#include "control_message.hpp"

#include <cmath>

namespace wubaiji::ipc {
namespace {

bool valid_time(double value) {
    return std::isfinite(value) && value >= 0 && value <= 1e9;
}

bool valid_clock(const wire::HoldClock& clock, const wire::PhysicalInput* input) {
    if (!valid_time(clock.seconds()) || !valid_time(clock.confirmed_at()) || !valid_time(clock.epoch_started_at()) ||
        clock.seconds() != clock.confirmed_at() - clock.epoch_started_at()) {
        return false;
    }
    return !input || (input->owner_epoch() && input->ordinal() && valid_time(input->seconds()) &&
                      valid_time(input->origin()) && input->seconds() == clock.confirmed_at() - input->origin());
}

const wire::ConfirmedHold* verify_hold_table(const wire::ConfirmedHold* hold) {
    if (!hold || !hold->generation() || !hold->epoch() || !hold->actual_sequence() ||
        !hold->clock() || !valid_clock(*hold->clock(), hold->physical_input())) {
        return nullptr;
    }
    return hold;
}

const wire::ProgrammeClockUpdate* verify_programme_clock_table(const wire::ProgrammeClockUpdate* update) {
    if (!update || !update->revision() || update->position_us() < 0) return nullptr;
    return update;
}

} // namespace

std::span<const uint8_t> HoldEncoder::encode(const HoldStamp& stamp) {
    builder_.Clear();
    const auto* alias = stamp.physical_input ? &*stamp.physical_input : nullptr;
    if (!stamp.generation || !stamp.epoch || !stamp.actual_sequence || !valid_clock(stamp.clock, alias)) return {};
    const auto hold = wire::CreateConfirmedHold(builder_, stamp.generation, stamp.document_revision,
                                                stamp.epoch, stamp.actual_sequence, stamp.source_observer_epoch,
                                                &stamp.clock, alias);
    const auto envelope = wire::CreateWireEnvelope(
        builder_, kWireSchemaVersion, wire::WirePayload::ConfirmedHold, hold.Union());
    wire::FinishSizePrefixedWireEnvelopeBuffer(builder_, envelope);
    return {builder_.GetBufferPointer(), builder_.GetSize()};
}

std::span<const uint8_t> ProgrammeClockEncoder::encode(const ProgrammeClockStamp& stamp) {
    builder_.Clear();
    if (!stamp.revision || stamp.position_us < 0 || stamp.token.size() > 256 || stamp.programme_id.size() > 256) {
        return {};
    }
    const auto tok = builder_.CreateString(stamp.token.data(), stamp.token.size());
    const auto pid = builder_.CreateString(stamp.programme_id.data(), stamp.programme_id.size());
    const auto clock = wire::CreateProgrammeClockUpdate(
        builder_, tok, pid, stamp.revision, stamp.position_us, stamp.playing);
    const auto envelope = wire::CreateWireEnvelope(
        builder_, kWireSchemaVersion, wire::WirePayload::ProgrammeClockUpdate, clock.Union());
    wire::FinishSizePrefixedWireEnvelopeBuffer(builder_, envelope);
    return {builder_.GetBufferPointer(), builder_.GetSize()};
}

ControlView verify_control(std::span<const uint8_t> packet, bool allow_hold) {
    if (packet.size() < 12 || packet.size() > max_wire_size) return {};
    const auto body_size = flatbuffers::ReadScalar<flatbuffers::uoffset_t>(packet.data());
    if (body_size != packet.size() - sizeof(body_size)) return {};
    if (!wire::SizePrefixedWireEnvelopeBufferHasIdentifier(packet.data())) return {};
    flatbuffers::Verifier verifier(packet.data(), packet.size(), 8, 64);
    if (!wire::VerifySizePrefixedWireEnvelopeBuffer(verifier)) return {};
    const auto* env = wire::GetSizePrefixedWireEnvelope(packet.data());
    if (!env || env->schema_version() != kWireSchemaVersion) return {};
    switch (env->payload_type()) {
        case wire::WirePayload::FinalFrame:
            return ControlView(verify_final(packet));
        case wire::WirePayload::ConfirmedHold:
            if (!allow_hold) return {};
            return ControlView(verify_hold_table(env->payload_as_ConfirmedHold()));
        case wire::WirePayload::ProgrammeClockUpdate:
            return ControlView(verify_programme_clock_table(env->payload_as_ProgrammeClockUpdate()));
        default:
            return {};
    }
}

} // namespace wubaiji::ipc
