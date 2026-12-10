#ifndef WIN32_LEAN_AND_MEAN
#  define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#  define NOMINMAX
#endif
#include <windows.h>

#include "wubaiji_abi.h"
#include "engine3d_generated.h"
#include <nlohmann/json.hpp>

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <string>
#include <vector>

namespace wire = wubaiji::engine3d::wire;

#define REQUIRE(cond)                                                                              \
    do {                                                                                           \
        if (!(cond)) {                                                                             \
            std::fprintf(stderr, "FAIL [%s:%d]: %s\n", __FILE__, __LINE__, #cond);                 \
            std::exit(1);                                                                          \
        }                                                                                          \
    } while (0)

namespace {

constexpr uint32_t kSchemaVer = 3u;

std::vector<uint8_t> build_query_envelope(
    flatbuffers::FlatBufferBuilder& fbb,
    uint64_t qid,
    wire::QueryPayload ptype,
    flatbuffers::Offset<void> poff) {
    const auto q = wire::CreateEngineQuery(fbb, qid, ptype, poff);
    const auto env = wire::CreateWireEnvelope(fbb, kSchemaVer, wire::WirePayload::EngineQuery, q.Union());
    wire::FinishWireEnvelopeBuffer(fbb, env);
    return {fbb.GetBufferPointer(), fbb.GetBufferPointer() + fbb.GetSize()};
}

std::vector<uint8_t> build_cmd_envelope(
    flatbuffers::FlatBufferBuilder& fbb,
    uint64_t cid,
    const char* token,
    wire::CommandPayload ptype,
    flatbuffers::Offset<void> poff) {
    const auto tok = fbb.CreateString(token ? token : "");
    const auto c = wire::CreateEngineCommand(fbb, cid, tok, ptype, poff);
    const auto env = wire::CreateWireEnvelope(fbb, kSchemaVer, wire::WirePayload::EngineCommand, c.Union());
    wire::FinishWireEnvelopeBuffer(fbb, env);
    return {fbb.GetBufferPointer(), fbb.GetBufferPointer() + fbb.GetSize()};
}

std::vector<uint8_t> run_query_fb(WubaijiDx12Session* session, const std::vector<uint8_t>& req) {
    size_t needed = 0;
    auto st = wubaiji_dx12_query_fb(session, req.data(), req.size(), nullptr, 0, &needed);
    REQUIRE(st == WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL && needed > 0);
    std::vector<uint8_t> out(needed);
    size_t written = 0;
    st = wubaiji_dx12_query_fb(session, req.data(), req.size(), out.data(), out.size(), &written);
    REQUIRE(st == WUBAIJI_DX12_OK && written == needed);
    flatbuffers::Verifier v(out.data(), out.size());
    REQUIRE(wire::WireEnvelopeBufferHasIdentifier(out.data()));
    REQUIRE(wire::VerifyWireEnvelopeBuffer(v));
    const auto* env = wire::GetWireEnvelope(out.data());
    REQUIRE(env && env->schema_version() == kSchemaVer &&
            env->payload_type() == wire::WirePayload::EngineQueryReply);
    return out;
}

void test_stateless_cpu_admission_and_defaults() {
    // 1. QueryWorkspaceDefaults with session == nullptr (zero GPU allocation!)
    {
        flatbuffers::FlatBufferBuilder fbb;
        const auto req = build_query_envelope(
            fbb, 1, wire::QueryPayload::QueryWorkspaceDefaults, wire::CreateQueryWorkspaceDefaults(fbb).Union());
        const auto rep_bytes = run_query_fb(nullptr, req);
        const auto* rep = wire::GetWireEnvelope(rep_bytes.data())->payload_as_EngineQueryReply();
        REQUIRE(rep && rep->ok() && rep->query_id() == 1);
        REQUIRE(rep->payload_type() == wire::QueryReplyPayload::ReplyGenericJson);
        const auto j = nlohmann::json::parse(rep->payload_as_ReplyGenericJson()->json_utf8()->c_str());
        REQUIRE(j.value("version", 0) == 1);
        REQUIRE(j.contains("environment") && j.contains("look") && j.contains("environment_art") &&
                j.contains("water_source_policy") && j.contains("simulation_settings"));
    }

    // 2. QueryValidateAdmission: valid environment_art
    {
        flatbuffers::FlatBufferBuilder fbb;
        const auto art = wire::CreateEnvironmentArt(fbb, true, true, true, 0.1f, 1.5f, 1.2f, true, 4200.0f, true, false, true);
        const auto env_cfg = wire::CreateEnvironmentConfig(fbb, wire::Visual3DMode::AnimeGenshin, true, true,
            10.5f, 0.0f, 0.4f, 1.0f, nullptr, 0.45f, 0.0f, 0.0f, nullptr, 0.0f, 0.0f, 0.0f, 8.0f,
            true, true, -0.02f, true, false, true, true, 1, true, true, art);
        const auto sec = fbb.CreateString("environment_art");
        const auto q = wire::CreateQueryValidateAdmission(fbb, sec, env_cfg);
        const auto req = build_query_envelope(fbb, 2, wire::QueryPayload::QueryValidateAdmission, q.Union());
        const auto rep_bytes = run_query_fb(nullptr, req);
        const auto* rep = wire::GetWireEnvelope(rep_bytes.data())->payload_as_EngineQueryReply();
        REQUIRE(rep && rep->ok());
    }

    // 3. QueryValidateAdmission: reject out-of-range environment_art (cloud_coverage_bias = 0.9)
    {
        flatbuffers::FlatBufferBuilder fbb;
        const auto art = wire::CreateEnvironmentArt(fbb, true, true, true, 0.9f, 1.5f, 1.2f, true, 4200.0f, true, false, true);
        const auto env_cfg = wire::CreateEnvironmentConfig(fbb, wire::Visual3DMode::FantasyAAA, false, true,
            10.5f, 0.0f, 0.4f, 1.0f, nullptr, 0.45f, 0.0f, 0.0f, nullptr, 0.0f, 0.0f, 0.0f, 8.0f,
            true, true, -0.02f, true, false, true, true, 1, true, true, art);
        const auto sec = fbb.CreateString("environment_art");
        const auto q = wire::CreateQueryValidateAdmission(fbb, sec, env_cfg);
        const auto req = build_query_envelope(fbb, 3, wire::QueryPayload::QueryValidateAdmission, q.Union());
        const auto rep_bytes = run_query_fb(nullptr, req);
        const auto* rep = wire::GetWireEnvelope(rep_bytes.data())->payload_as_EngineQueryReply();
        REQUIRE(rep && !rep->ok() && rep->error_message() && rep->error_message()->size() > 0);
    }

    // 4. QueryValidateAdmission: reject experimental water_source_policy game_sprites=true
    {
        flatbuffers::FlatBufferBuilder fbb;
        const auto sec = fbb.CreateString("water_source_policy");
        const auto pj = fbb.CreateString(R"({"version":1,"policy_id":"authored-water-source-candidate-1","enabled":true,"game_sprites":true})");
        const auto q = wire::CreateQueryValidateAdmission(fbb, sec, 0, 0, 0, 262144, 1.0 / 120.0, 65536, pj);
        const auto req = build_query_envelope(fbb, 4, wire::QueryPayload::QueryValidateAdmission, q.Union());
        const auto rep_bytes = run_query_fb(nullptr, req);
        const auto* rep = wire::GetWireEnvelope(rep_bytes.data())->payload_as_EngineQueryReply();
        REQUIRE(rep && !rep->ok());
    }

    // 5. QueryValidateAdmission: curve_layout & device_placement rig admission on CPU
    {
        flatbuffers::FlatBufferBuilder fbb;
        const auto sec = fbb.CreateString("curve_layout");
        const auto fid = fbb.CreateString("fx-jet-01");
        const auto fname = fbb.CreateString("Jet 1");
        const wire::Vec3f anchor(0.0f, 0.0f, 0.0f);
        const wire::Vec3f rot(0.0f, 0.0f, 0.0f);
        const auto fentry = wire::CreateFixtureRigEntry(fbb, fid, fname, 0, 0, 0, 1, 0, &anchor, &rot);
        std::vector<flatbuffers::Offset<wire::FixtureRigEntry>> fvec{fentry};
        std::vector<uint32_t> dom{1};
        const auto q = wire::CreateQueryValidateAdmission(
            fbb, sec, 0, fbb.CreateVector(fvec), fbb.CreateVector(dom), 262144, 1.0 / 120.0, 65536);
        const auto req = build_query_envelope(fbb, 5, wire::QueryPayload::QueryValidateAdmission, q.Union());
        const auto rep_bytes = run_query_fb(nullptr, req);
        const auto* rep = wire::GetWireEnvelope(rep_bytes.data())->payload_as_EngineQueryReply();
        REQUIRE(rep && rep->ok());
        const auto j = nlohmann::json::parse(rep->payload_as_ReplyGenericJson()->json_utf8()->c_str());
        REQUIRE(j.value("fixture_count", 0) == 1 && j.value("domain_count", 0) == 1 && !j.value("gpu_atomic", true));
    }

    std::printf("[PASS] Stateless CPU admission, workspace defaults, and validation (zero GPU/GL)\n");
}

} // namespace

int main() try {
    std::setvbuf(stdout, nullptr, _IONBF, 0);
    std::setvbuf(stderr, nullptr, _IONBF, 0);
    REQUIRE(wubaiji_dx12_abi_version() == WUBAIJI_DX12_ABI_VERSION);

    test_stateless_cpu_admission_and_defaults();

    // Create headless WARP DX12 session using repo root for resources/engine3d/* (strict UTF-8 per ABI contract)
    auto to_utf8 = [](const std::filesystem::path& p) {
        const auto u8 = p.u8string();
        return std::string(reinterpret_cast<const char*>(u8.data()), u8.size());
    };
    const auto cwd = std::filesystem::current_path();
    const std::string root_utf8 = to_utf8(cwd);
    const std::string xess_dir = to_utf8(cwd / "resources" / "engine3d" / "xess3");
    const std::string fsr_dir = to_utf8(cwd / "resources" / "engine3d" / "fsr3");

    WubaijiDx12CreateParams params{};
    params.struct_size = sizeof(WubaijiDx12CreateParams);
    params.abi_version = WUBAIJI_DX12_ABI_VERSION;
    params.hwnd = 0;
    params.width = 320;
    params.height = 180;
    params.dpi_scale = 1.0f;
    params.flags = WUBAIJI_CREATE_HEADLESS | WUBAIJI_CREATE_PREFER_WARP;
    params.resource_root_utf8 = root_utf8.c_str();
    params.xess_dll_dir_utf8 = xess_dir.c_str();
    params.fsr_dll_dir_utf8 = fsr_dir.c_str();

    WubaijiDx12Session* session = nullptr;
    char err[512]{};
    std::printf("[INFO] Creating headless WARP session...\n");
    const auto create_st = wubaiji_dx12_create(&params, &session, err, sizeof(err));
    if (create_st != WUBAIJI_DX12_OK || !session) {
        std::fprintf(stderr, "wubaiji_dx12_create failed (%d): %s\n", static_cast<int>(create_st), err);
        return 1;
    }
    std::printf("[PASS] Created headless WARP session\n");

    // 1. Poll batched startup events (EvtReady + EvtCapabilities) with non-destructive probe
    {
        size_t needed = 0;
        auto st = wubaiji_dx12_poll_events_fb(session, nullptr, 0, &needed);
        REQUIRE(st == WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL && needed > 0);
        std::vector<uint8_t> ev_buf(needed);
        size_t written = 0;
        st = wubaiji_dx12_poll_events_fb(session, ev_buf.data(), ev_buf.size(), &written);
        REQUIRE(st == WUBAIJI_DX12_OK && written == needed);
        flatbuffers::Verifier v(ev_buf.data(), ev_buf.size());
        REQUIRE(wire::WireEnvelopeBufferHasIdentifier(ev_buf.data()));
        REQUIRE(wire::VerifyWireEnvelopeBuffer(v));
        const auto* batch = wire::GetWireEnvelope(ev_buf.data())->payload_as_EventBatch();
        REQUIRE(batch && batch->events() && batch->events()->size() >= 2);
        bool saw_ready = false, saw_caps = false;
        for (const auto* ev : *batch->events()) {
            if (ev->payload_type() == wire::EventPayload::EvtReady) saw_ready = true;
            if (ev->payload_type() == wire::EventPayload::EvtCapabilities) saw_caps = true;
        }
        REQUIRE(saw_ready && saw_caps);
        // Second poll must be empty
        written = 999;
        st = wubaiji_dx12_poll_events_fb(session, ev_buf.data(), ev_buf.size(), &written);
        REQUIRE(st == WUBAIJI_DX12_OK && written == 0);
    }

    // 2. Query DeviceLibraryCatalog on live session (loads resources/engine3d/verified_visual_registry.json)
    {
        flatbuffers::FlatBufferBuilder fbb;
        const auto req = build_query_envelope(
            fbb, 10, wire::QueryPayload::QueryDeviceLibraryCatalog,
            wire::CreateQueryDeviceLibraryCatalog(fbb, 0).Union());
        const auto rep_bytes = run_query_fb(session, req);
        const auto* rep = wire::GetWireEnvelope(rep_bytes.data())->payload_as_EngineQueryReply();
        REQUIRE(rep && rep->ok());
        const auto cat = nlohmann::json::parse(rep->payload_as_ReplyGenericJson()->json_utf8()->c_str());
        REQUIRE(cat.value("format", "") == "wubaiji.device-library-catalog-v1");
        if (std::filesystem::exists(std::filesystem::current_path() / "resources" / "engine3d" / "verified_visual_registry.json")) {
            REQUIRE(cat["families"].size() >= 5);
        }
    }

    // 3. Submit CmdConfigureScene via FlatBuffers (zero JS-string / window.lite.*!)
    {
        flatbuffers::FlatBufferBuilder fbb;
        const auto tok = fbb.CreateString("scene-abi-v3");
        const auto fid = fbb.CreateString("jet-0");
        const auto fname = fbb.CreateString("Center Jet");
        const auto spec = fbb.CreateString(R"({"channels":{"pump":0,"r":1,"g":2,"b":3,"dimmer":4},"maxHeight":8.0,"water":{"role":"jet","height":8.0}})");
        const wire::Vec3f anchor(0.0f, 0.0f, 0.0f);
        const wire::Vec3f rot(0.0f, 0.0f, 0.0f);
        const auto f0 = wire::CreateFixtureRigEntry(fbb, fid, fname, 0, 0, 0, 1, 0, &anchor, &rot, 0, 0, 0.0f, 0.0f, false, 0, 1.0f, false, spec);
        std::vector<flatbuffers::Offset<wire::FixtureRigEntry>> fvec{f0};
        std::vector<uint32_t> dom{1};
        const auto cfg = wire::CreateCmdConfigureScene(
            fbb, tok, 1, 1, fbb.CreateVector(dom), fbb.CreateVector(fvec));
        const auto cmd_bytes = build_cmd_envelope(fbb, 1, "scene-abi-v3", wire::CommandPayload::CmdConfigureScene, cfg.Union());
        REQUIRE(wubaiji_dx12_submit_command_fb(session, cmd_bytes.data(), cmd_bytes.size()) == WUBAIJI_DX12_OK);
    }

    // 4. Verify ALL 3 Visual Modes (Mode 0 Fantasy AAA, Mode 1 Stylized 2D, Mode 2 Anime/Genshin + Soft Kuwahara)
    for (const auto& [mode, kuwahara] : std::vector<std::pair<wire::Visual3DMode, bool>>{
             {wire::Visual3DMode::FantasyAAA, false},
             {wire::Visual3DMode::Stylized2DGraphic, false},
             {wire::Visual3DMode::AnimeGenshin, true},
             {wire::Visual3DMode::AnimeGenshin, false}}) {
        flatbuffers::FlatBufferBuilder fbb;
        const auto env_cfg = wire::CreateEnvironmentConfig(fbb, mode, kuwahara, true);
        const auto cmd = wire::CreateCmdSetEnvironment(fbb, env_cfg, true, -1.0f);
        const auto cmd_bytes = build_cmd_envelope(fbb, 2, "scene-abi-v3", wire::CommandPayload::CmdSetEnvironment, cmd.Union());
        REQUIRE(wubaiji_dx12_submit_command_fb(session, cmd_bytes.data(), cmd_bytes.size()) == WUBAIJI_DX12_OK);

        // Push zero-copy binary DMX universe frame
        WubaijiDmxFrameMeta meta{};
        meta.tick = static_cast<int64_t>(mode) + 1;
        meta.sequence = static_cast<int64_t>(mode) + 1;
        meta.generation = 1;
        meta.document_revision = 1;
        meta.seconds = 0.5 + 0.1 * static_cast<double>(mode);
        meta.authored_seconds = meta.seconds;
        meta.flags = WUBAIJI_DMX_FLAG_PLAYING | WUBAIJI_DMX_FLAG_HAS_AUTHORED_SECONDS;

        WubaijiDmxUniverseFrame u0{};
        u0.universe_id = 0; // matches 1-based universe 1
        u0.revision = 1;
        u0.channels[0] = 220;
        u0.channels[1] = 255;
        u0.channels[2] = 180;
        u0.channels[3] = 90;
        u0.channels[4] = 255;
        REQUIRE(wubaiji_dx12_push_dmx_universes(session, "scene-abi-v3", &meta, &u0, 1) == WUBAIJI_DX12_OK);

        // Push zero-copy spatial pose override
        WubaijiSpatialPose pose{0, 0.5f, 0.0f, -0.5f, 0.25f};
        REQUIRE(wubaiji_dx12_push_spatial_poses(session, &pose, 1) == WUBAIJI_DX12_OK);
        REQUIRE(wubaiji_dx12_push_spatial_poses(session, nullptr, 0) == WUBAIJI_DX12_OK);

        // Synchronous render check
        WubaijiOfflineFrameDesc sync_desc{};
        sync_desc.struct_size = sizeof(sync_desc);
        sync_desc.flags = WUBAIJI_OFFLINE_SYNC_RENDER_ONLY;
        WubaijiOfflineFrameResult sync_res{};
        REQUIRE(wubaiji_dx12_render_offline_frame(session, &sync_desc, nullptr, 0, nullptr, 0, &sync_res) == WUBAIJI_DX12_OK);

        // Inspect state matches requested mode
        flatbuffers::FlatBufferBuilder qfbb;
        const auto qreq = build_query_envelope(qfbb, 20, wire::QueryPayload::QueryInspect, wire::CreateQueryInspect(qfbb).Union());
        const auto qrep = run_query_fb(session, qreq);
        const auto* rep = wire::GetWireEnvelope(qrep.data())->payload_as_EngineQueryReply();
        REQUIRE(rep && rep->ok());
        const auto insp = nlohmann::json::parse(rep->payload_as_ReplyGenericJson()->json_utf8()->c_str());
        const char* expected_mode =
            (mode == wire::Visual3DMode::Stylized2DGraphic)
                ? "stylized_2d_graphic"
                : (mode == wire::Visual3DMode::AnimeGenshin ? "anime_genshin" : "fantasy_aaa");
        REQUIRE(insp["environmentState"]["render_mode"].get<std::string>() == expected_mode);
        REQUIRE(insp["environmentState"]["soft_kuwahara"].get<bool>() == kuwahara);
    }

    // 5. Typed GPU Hardware, CameraState, SelectionHandle, ScenePoint, SnapshotPng queries
    {
        flatbuffers::FlatBufferBuilder fbb;
        const auto req = build_query_envelope(fbb, 30, wire::QueryPayload::QueryGpuHardware, wire::CreateQueryGpuHardware(fbb).Union());
        const auto rep_bytes = run_query_fb(session, req);
        const auto* rep = wire::GetWireEnvelope(rep_bytes.data())->payload_as_EngineQueryReply();
        REQUIRE(rep && rep->ok() && rep->payload_type() == wire::QueryReplyPayload::ReplyGpuHardware);
        const auto* hw = rep->payload_as_ReplyGpuHardware();
        REQUIRE(hw && hw->adapter_name() && hw->adapter_name()->size() > 0);
        std::printf("[INFO] WARP/DX12 Adapter: %s (is_warp=%d)\n", hw->adapter_name()->c_str(), hw->is_warp() ? 1 : 0);
    }
    {
        flatbuffers::FlatBufferBuilder fbb;
        const auto req = build_query_envelope(fbb, 31, wire::QueryPayload::QueryCameraState, wire::CreateQueryCameraState(fbb).Union());
        const auto rep_bytes = run_query_fb(session, req);
        const auto* rep = wire::GetWireEnvelope(rep_bytes.data())->payload_as_EngineQueryReply();
        REQUIRE(rep && rep->ok() && rep->payload_type() == wire::QueryReplyPayload::ReplyCameraState);
        REQUIRE(rep->payload_as_ReplyCameraState()->pose() != nullptr);
    }
    {
        flatbuffers::FlatBufferBuilder fbb;
        const auto req = build_query_envelope(fbb, 32, wire::QueryPayload::QuerySnapshotPng, wire::CreateQuerySnapshotPng(fbb, 0, 0).Union());
        const auto rep_bytes = run_query_fb(session, req);
        const auto* rep = wire::GetWireEnvelope(rep_bytes.data())->payload_as_EngineQueryReply();
        REQUIRE(rep && rep->ok() && rep->payload_type() == wire::QueryReplyPayload::ReplySnapshotPng);
        const auto* snap = rep->payload_as_ReplySnapshotPng();
        REQUIRE(snap && snap->png_bytes() && snap->png_bytes()->size() > 100);
        REQUIRE(snap->png_bytes()->Get(0) == 0x89 && snap->png_bytes()->Get(1) == 'P' &&
                snap->png_bytes()->Get(2) == 'N' && snap->png_bytes()->Get(3) == 'G');
        REQUIRE(snap->sha256_hex() && snap->sha256_hex()->size() == 64);
    }

    // 6. Deterministic Offline Video Export (SDR Rec.709 + HDR10 PQ, XeSS-FG frozen)
    {
        WubaijiDmxUniverseFrame u0{};
        u0.universe_id = 0;
        u0.revision = 10;
        u0.channels[0] = 255;
        u0.channels[1] = 255;
        u0.channels[4] = 255;

        WubaijiOfflineFrameDesc sdr{};
        sdr.struct_size = sizeof(sdr);
        sdr.width = 320;
        sdr.height = 180;
        sdr.pixel_format = WUBAIJI_PIXEL_RGBA8_UNORM;
        sdr.flags = WUBAIJI_OFFLINE_FREEZE_XESS_FG;
        sdr.frame_index = 0;
        sdr.show_seconds = 1.0;
        sdr.authored_seconds = 1.0;
        sdr.hdr_white_nits = 203.0f;
        sdr.hdr_peak_nits = 1000.0f;

        WubaijiOfflineFrameResult res1{};
        auto st = wubaiji_dx12_render_offline_frame(session, &sdr, &u0, 1, nullptr, 0, &res1);
        REQUIRE(st == WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL && res1.byte_size == 320u * 180u * 4u);

        std::vector<uint8_t> px1(static_cast<size_t>(res1.byte_size));
        st = wubaiji_dx12_render_offline_frame(session, &sdr, &u0, 1, px1.data(), px1.size(), &res1);
        REQUIRE(st == WUBAIJI_DX12_OK && res1.width == 320 && res1.height == 180);

        // Second identical deterministic render must produce exact same SHA-256
        std::vector<uint8_t> px2(static_cast<size_t>(res1.byte_size));
        WubaijiOfflineFrameResult res2{};
        st = wubaiji_dx12_render_offline_frame(session, &sdr, &u0, 1, px2.data(), px2.size(), &res2);
        REQUIRE(st == WUBAIJI_DX12_OK);
        REQUIRE(std::memcmp(res1.sha256, res2.sha256, 32) == 0);

        // HDR10 PQ packed offline export check
        WubaijiOfflineFrameDesc pq = sdr;
        pq.pixel_format = WUBAIJI_PIXEL_RGB10A2_PQ;
        pq.flags = WUBAIJI_OFFLINE_PACK_HDR | WUBAIJI_OFFLINE_FREEZE_XESS_FG;
        WubaijiOfflineFrameResult pq_res{};
        st = wubaiji_dx12_render_offline_frame(session, &pq, &u0, 1, nullptr, 0, &pq_res);
        REQUIRE(st == WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL && pq_res.byte_size > 0);
        std::vector<uint8_t> pq_px(static_cast<size_t>(pq_res.byte_size));
        st = wubaiji_dx12_render_offline_frame(session, &pq, &u0, 1, pq_px.data(), pq_px.size(), &pq_res);
        REQUIRE(st == WUBAIJI_DX12_OK);
    }

    // 7. Viewport input forwarding check (zero crash, valid status)
    {
        WubaijiViewportInput inp{};
        inp.kind = WUBAIJI_INPUT_POINTER_MOVE;
        inp.x = 120.0f;
        inp.y = 90.0f;
        inp.button_or_pressed = -1;
        REQUIRE(wubaiji_dx12_push_input(session, &inp) == WUBAIJI_DX12_OK);
        REQUIRE(wubaiji_dx12_configure_viewport(session, 640, 360, 1.5f, 1) == WUBAIJI_DX12_OK);
    }

    wubaiji_dx12_destroy(session);
    std::printf("test_wubaiji_abi_wire PASS (ABI v3 + WB3D FlatBuffers + Modes 0/1/2 + Offline SDR/HDR10 PQ + CPU Admission)\n");
    return 0;
} catch (const std::exception& ex) {
    std::fprintf(stderr, "UNCAUGHT std::exception: %s\n", ex.what());
    return 2;
}
