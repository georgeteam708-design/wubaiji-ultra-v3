#pragma once

#include <cstdint>

namespace e3d::dx12::detail {

enum class FenceWake { signaled, timeout, failed };
enum class FenceWait { complete, device_removed, registration_failed, wait_failed, cancelled };

struct FrameFenceIdentity {
    const void* fence;
    const void* device;
    const void* event;
    uint64_t value;
    uint32_t index;
};

inline bool same_frame_fence(const FrameFenceIdentity& current, const FrameFenceIdentity& borrowed) {
    return current.fence == borrowed.fence && current.device == borrowed.device &&
           current.event == borrowed.event && current.value == borrowed.value && current.index == borrowed.index;
}

struct ContinueWaiting {
    bool operator()() const { return true; }
};

template<class Completed, class DeviceAlive, class Register, class Wait, class KeepWaiting = ContinueWaiting>
FenceWait wait_for_target_fence(uint64_t target, Completed completed, DeviceAlive device_alive,
                                Register register_event, Wait wait_for_event, KeepWaiting keep_waiting = {}) {
    bool registered = false;
    for (;;) {
        if (!keep_waiting()) return FenceWait::cancelled;
        const uint64_t reached = completed();
        if (reached == UINT64_MAX) return FenceWait::device_removed;
        if (reached >= target) return FenceWait::complete;
        if (!device_alive()) return FenceWait::device_removed;
        if (!registered) {
            if (!register_event(target)) return FenceWait::registration_failed;
            registered = true;
        }
        if (wait_for_event() == FenceWake::failed) return FenceWait::wait_failed;
    }
}

} // namespace e3d::dx12::detail
