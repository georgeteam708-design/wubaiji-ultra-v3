#include "control_authority.hpp"

#include <limits>

namespace wubaiji::ipc {
namespace {

bool follows(uint64_t next, uint64_t last) {
    return last != std::numeric_limits<uint64_t>::max() && next == last + 1;
}

bool within(double next, double last, double maximum) {
    const auto gap = next - last;
    return gap >= 0 && gap <= maximum;
}

} // namespace

bool ControlAuthority::compatible(const DocumentStamp& lhs, const DocumentStamp& rhs) {
    return lhs.generation == rhs.generation && lhs.control_key == rhs.control_key;
}

bool ControlAuthority::begin_document(const DocumentStamp& next) {
    if (pending_ || !next.generation || !next.revision) return false;
    if (document_ && (next.generation < document_->generation ||
                      (next.generation == document_->generation && next.revision <= document_->revision))) {
        return false;
    }
    pending_ = next;
    return true;
}

bool ControlAuthority::acknowledge_document(const DocumentStamp& installed) {
    if (pending_ != installed) return false;
    if (!document_ || !compatible(*document_, installed)) {
        actual_.reset();
        physical_.reset();
    }
    document_ = installed;
    pending_.reset();
    return true;
}

ControlResult ControlAuthority::check_document(uint64_t generation, uint64_t revision) const {
    if (!document_ || generation != document_->generation || revision != document_->revision) {
        return ControlResult::wrong_document;
    }
    if (pending_ && !compatible(*document_, *pending_)) return ControlResult::document_change_pending;
    return ControlResult::accepted;
}

ControlResult ControlAuthority::accept(const ControlView& view, ControlSink sink) {
    if (view.final()) return accept_final(view, sink);
    if (view.hold()) return accept_hold(view, sink);
    return ControlResult::invalid_message;
}

ControlResult ControlAuthority::accept_final(const ControlView& view, ControlSink sink) {
    const auto& frame = *view.final();
    const auto document = check_document(frame.generation(), frame.document_revision());
    if (document != ControlResult::accepted) return document;
    const auto& clock = *frame.clock();
    const Actual input{frame.epoch(), frame.sequence(), clock.seconds(), clock.epoch_started_at()};
    if (actual_ && (input.epoch < actual_->epoch ||
        (input.epoch == actual_->epoch && (input.origin != actual_->origin ||
         !follows(input.sequence, actual_->sequence) ||
         !within(input.seconds, actual_->seconds, confirmed_hold_ ? 2.5 : 0.5))))) {
        return ControlResult::discontinuous_final;
    }
    const auto native = target(frame.physical_input(), input, false);
    if (!native) return ControlResult::invalid_physical_input;
    if (!sink.submit || !sink.submit(sink.context, view, *native)) return ControlResult::sink_rejected;
    actual_ = input;
    if (physical_alias_) {
        physical_ = Physical{native->epoch, native->ordinal, native->seconds, frame.physical_input()->origin()};
    }
    return ControlResult::accepted;
}

ControlResult ControlAuthority::accept_hold(const ControlView& view, ControlSink sink) {
    const auto& hold = *view.hold();
    const auto document = check_document(hold.generation(), hold.document_revision());
    if (document != ControlResult::accepted) return document;
    const auto& clock = *hold.clock();
    const Actual input{hold.epoch(), hold.actual_sequence(), clock.seconds(), clock.epoch_started_at()};
    if (!confirmed_hold_ || !actual_ || input.epoch != actual_->epoch || input.sequence != actual_->sequence ||
        input.origin != actual_->origin || input.seconds <= actual_->seconds || !within(input.seconds, actual_->seconds, 2.5)) {
        return ControlResult::invalid_hold;
    }
    const auto native = target(hold.physical_input(), input, true);
    if (!native) return ControlResult::invalid_physical_input;
    if (!sink.submit || !sink.submit(sink.context, view, *native)) return ControlResult::sink_rejected;
    actual_->seconds = input.seconds;
    if (physical_) physical_->seconds = native->seconds;
    return ControlResult::accepted;
}

std::optional<NativeInput> ControlAuthority::target(
    const wire::PhysicalInput* alias, const Actual& input, bool held) const {
    const bool wire_rebind = !actual_ || input.epoch != actual_->epoch;
    if (!physical_alias_) return NativeInput{input.epoch, input.sequence, input.seconds, wire_rebind};
    if (!alias) return std::nullopt;

    const bool physical_rebind = !physical_ || alias->owner_epoch() != physical_->owner;
    if (physical_rebind) {
        if (held || !wire_rebind || (physical_ && alias->owner_epoch() <= physical_->owner) ||
            alias->ordinal() != 1 || alias->seconds() != 0) {
            return std::nullopt;
        }
    } else {
        const bool ordered = held ? alias->ordinal() == physical_->ordinal && alias->seconds() > physical_->seconds
                                  : follows(alias->ordinal(), physical_->ordinal) && (!wire_rebind || input.sequence == 1);
        if (!ordered || alias->origin() != physical_->origin || !within(alias->seconds(), physical_->seconds, 2.5)) {
            return std::nullopt;
        }
    }
    return NativeInput{alias->owner_epoch(), alias->ordinal(), alias->seconds(), physical_rebind};
}

} // namespace wubaiji::ipc
