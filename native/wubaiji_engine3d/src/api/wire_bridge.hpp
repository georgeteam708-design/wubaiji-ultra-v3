#pragma once

#include "wubaiji_abi.h"

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace e3d::dx12 {

class EngineSession;

/** Verify and dispatch a FlatBuffers WireEnvelope(EngineCommand) into EngineSession. */
WubaijiDx12Status dispatch_command_fb(
    EngineSession& session,
    const uint8_t* fb_bytes,
    size_t fb_len,
    std::string& out_error);

/**
 * Verify and execute a synchronous FlatBuffers WireEnvelope(EngineQuery), returning
 * a verified FlatBuffers WireEnvelope(EngineQueryReply) in `out_reply_fb`.
 *
 * When `session == nullptr`, pure-CPU stateless queries (`QueryWorkspaceDefaults`,
 * `QueryValidateAdmission`, `QueryDeviceLibraryCatalog`) succeed without GPU allocation.
 */
WubaijiDx12Status execute_query_fb(
    EngineSession* session,
    const uint8_t* req_fb_bytes,
    size_t req_fb_len,
    std::vector<uint8_t>& out_reply_fb,
    std::string& out_error);

/**
 * Drain all pending outgoing events from `session` and encode them into a single
 * FlatBuffers WireEnvelope(EventBatch). Returns false when no events are queued.
 */
bool drain_events_fb(
    EngineSession& session,
    uint64_t& next_event_seq,
    std::vector<uint8_t>& out_batch_fb);

} // namespace e3d::dx12
