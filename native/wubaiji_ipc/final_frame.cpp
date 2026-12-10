#include "final_frame.hpp"

#include <cmath>

namespace wubaiji::ipc {
namespace {

bool valid_time(double value) {
    return std::isfinite(value) && value >= 0 && value <= 1e9;
}

bool valid_clock(const wire::FrameClock& clock, wire::FrameSource source) {
    return valid_time(clock.seconds()) && valid_time(clock.authored_seconds()) &&
           valid_time(clock.captured_at()) && valid_time(clock.epoch_started_at()) &&
           (source != wire::FrameSource::FinalOutputJournal ||
            clock.seconds() == clock.captured_at() - clock.epoch_started_at());
}

bool valid_alias(const wire::PhysicalInput* alias, double captured_at) {
    return !alias || (alias->owner_epoch() && alias->ordinal() && valid_time(alias->origin()) &&
                      valid_time(alias->seconds()) && alias->seconds() == captured_at - alias->origin());
}

bool valid_source(wire::FrameSource source) {
    return source == wire::FrameSource::FinalOutputJournal || source == wire::FrameSource::StoppedLayers;
}

bool valid_universe(uint32_t current, uint32_t previous) {
    return current > previous && current <= 63999;
}

} // namespace

FinalEncoder::FinalEncoder() : builder_(max_wire_size) {}

std::span<const uint8_t> FinalEncoder::encode(const FinalStamp& stamp, std::span<const Row> rows) {
    builder_.Clear();
    const auto* alias = stamp.physical_input ? &*stamp.physical_input : nullptr;
    if (rows.empty() || rows.size() > max_rows || !stamp.generation || !stamp.epoch || !stamp.sequence ||
        !valid_source(stamp.source) || !valid_clock(stamp.clock, stamp.source) ||
        !valid_alias(alias, stamp.clock.captured_at())) {
        return {};
    }

    wire::FinalRow* serialized = nullptr;
    const auto rows_offset = builder_.CreateUninitializedVectorOfStructs(rows.size(), &serialized);
    uint32_t previous = 0;
    for (const auto& row : rows) {
        if (!valid_universe(row.universe, previous)) return {};
        const flatbuffers::span<const uint8_t, payload_size> values(row.payload.data(), row.payload.size());
        *serialized++ = wire::FinalRow(row.revision, row.universe, values);
        previous = row.universe;
    }
    const auto frame = wire::CreateFinalFrame(builder_, stamp.generation, stamp.document_revision, stamp.epoch,
                                              stamp.sequence, stamp.initial_unsubmitted_prefix, stamp.source,
                                              stamp.playing, &stamp.clock, alias, rows_offset);
    const auto envelope = wire::CreateWireEnvelope(
        builder_, kWireSchemaVersion, wire::WirePayload::FinalFrame, frame.Union());
    wire::FinishSizePrefixedWireEnvelopeBuffer(builder_, envelope);
    return {builder_.GetBufferPointer(), builder_.GetSize()};
}

const wire::FinalFrame* verify_final(std::span<const uint8_t> packet) {
    if (packet.size() < 12 || packet.size() > max_wire_size) return nullptr;
    const auto body_size = flatbuffers::ReadScalar<flatbuffers::uoffset_t>(packet.data());
    if (body_size != packet.size() - sizeof(body_size)) return nullptr;
    if (!wire::SizePrefixedWireEnvelopeBufferHasIdentifier(packet.data())) return nullptr;
    flatbuffers::Verifier verifier(packet.data(), packet.size(), 8, 64);
    if (!wire::VerifySizePrefixedWireEnvelopeBuffer(verifier)) return nullptr;
    const auto* env = wire::GetSizePrefixedWireEnvelope(packet.data());
    if (!env || env->schema_version() != kWireSchemaVersion ||
        env->payload_type() != wire::WirePayload::FinalFrame) {
        return nullptr;
    }
    const auto* frame = env->payload_as_FinalFrame();
    if (!frame || !frame->generation() || !frame->epoch() || !frame->sequence() || !valid_source(frame->source()) ||
        !frame->clock() || !valid_clock(*frame->clock(), frame->source()) ||
        !valid_alias(frame->physical_input(), frame->clock()->captured_at())) {
        return nullptr;
    }
    const auto* rows = frame->rows();
    if (!rows || !rows->size() || rows->size() > max_rows) return nullptr;
    uint32_t previous = 0;
    for (const auto* row : *rows) {
        if (!valid_universe(row->universe(), previous)) return nullptr;
        previous = row->universe();
    }
    return frame;
}

} // namespace wubaiji::ipc
