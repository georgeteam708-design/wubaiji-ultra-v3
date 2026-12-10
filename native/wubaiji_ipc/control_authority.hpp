#pragma once

#include "control_message.hpp"

namespace wubaiji::ipc {

struct DocumentStamp {
    uint64_t generation;
    uint64_t revision;
    std::array<uint8_t, 32> control_key;
    bool operator==(const DocumentStamp&) const = default;
};

struct NativeInput {
    uint64_t epoch;
    uint64_t ordinal;
    double seconds;
    bool rebind;
};

struct ControlSink {
    using Submit = bool (*)(void*, const ControlView&, const NativeInput&) noexcept;
    Submit submit;
    void* context;
};

enum class ControlResult {
    accepted,
    invalid_message,
    wrong_document,
    document_change_pending,
    discontinuous_final,
    invalid_hold,
    invalid_physical_input,
    sink_rejected,
};

// Owned by the consumer thread. The document installer advances this state only
// after the original document checks and acknowledgement. The sink must return
// success only after native submission and must not reenter the authority.
class ControlAuthority {
public:
    ControlAuthority(bool confirmed_hold, bool physical_alias)
        : confirmed_hold_(confirmed_hold), physical_alias_(physical_alias) {}

    bool begin_document(const DocumentStamp& next);
    bool acknowledge_document(const DocumentStamp& installed);
    ControlResult accept(const ControlView& view, ControlSink sink);

private:
    struct Actual {
        uint64_t epoch;
        uint64_t sequence;
        double seconds;
        double origin;
    };
    struct Physical {
        uint64_t owner;
        uint64_t ordinal;
        double seconds;
        double origin;
    };

    static bool compatible(const DocumentStamp& lhs, const DocumentStamp& rhs);
    ControlResult check_document(uint64_t generation, uint64_t revision) const;
    ControlResult accept_final(const ControlView& view, ControlSink sink);
    ControlResult accept_hold(const ControlView& view, ControlSink sink);
    std::optional<NativeInput> target(const wire::PhysicalInput* alias, const Actual& input, bool held) const;

    std::optional<DocumentStamp> document_;
    std::optional<DocumentStamp> pending_;
    std::optional<Actual> actual_;
    std::optional<Physical> physical_;
    bool confirmed_hold_;
    bool physical_alias_;
};

} // namespace wubaiji::ipc
