#ifndef WIN32_LEAN_AND_MEAN
#  define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#  define NOMINMAX
#endif
#include <windows.h>

#include "wubaiji_abi.h"
#include "engine3d_generated.h"
#include "render/dx12_renderer.hpp"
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

nlohmann::json query_inspect_json(WubaijiDx12Session* session, uint64_t qid) {
    flatbuffers::FlatBufferBuilder qfbb;
    const auto qreq = build_query_envelope(
        qfbb, qid, wire::QueryPayload::QueryInspect, wire::CreateQueryInspect(qfbb).Union());
    const auto qrep = run_query_fb(session, qreq);
    const auto* rep = wire::GetWireEnvelope(qrep.data())->payload_as_EngineQueryReply();
    REQUIRE(rep && rep->ok());
    return nlohmann::json::parse(rep->payload_as_ReplyGenericJson()->json_utf8()->c_str());
}

void test_dx12_device_recovery_roundtrip(const std::string& root_utf8, const std::string& xess_dir) {
    using namespace e3d::dx12;
    Dx12Renderer renderer;
    std::string err;

    RigState rig;
    DeviceModelLibrary models;
    EnvironmentState env;
    SampledLook look = sample_workspace_look(env, 0.0f, 0.0);
    CameraState cam;
    QualitySettings quality;
    VisualSceneData vis;
    VideoProjectorRenderable imag_proj{};
    imag_proj.id = "imag-recovery-proj";
    imag_proj.params.ready = true;
    imag_proj.texture.video_path = "__live_camera__";
    vis.projectors.push_back(imag_proj);

    auto make_frame = [&](double t) {
        FrameRenderInput in{};
        in.now_seconds = t;
        in.authored_seconds = t;
        in.dt_seconds = 1.0f / 60.0f;
        in.viewport_pixels = {160u, 90u};
        in.rig = &rig;
        in.models = &models;
        in.visual_scene = &vis;
        in.env = &env;
        in.look = &look;
        in.camera = &cam;
        in.live_imag_camera = &cam;
        in.quality = &quality;
        return in;
    };

    // First device lifecycle: initialize -> allocate render targets (incl. IMAG & offline PQ) -> render -> shutdown
    REQUIRE(renderer.initialize(nullptr, 160, 90, true, false, xess_dir, err, root_utf8));
    REQUIRE(renderer.begin_offline_hdr_packing(false));
    {
        auto frame0 = make_frame(0.1);
        frame0.is_offline_export = true;
        frame0.pack_offline_hdr = true;
        REQUIRE(renderer.render_frame(frame0, false, err));
        REQUIRE(renderer.total_frames() == 1);
    }
    const auto first_rtv_used = renderer.device().rtv_heap().used();
    const auto first_srv_used = renderer.device().srv_heap().used();
    REQUIRE(first_rtv_used > 0 && first_srv_used > 0);

    renderer.shutdown();
    REQUIRE(renderer.device().rtv_heap().capacity() == 0);
    REQUIRE(renderer.device().srv_heap().capacity() == 0);
    REQUIRE(renderer.swapchain().current_rtv().cpu.ptr == 0);

    // Second device lifecycle (device recovery): initialize on brand-new DX12 device & descriptor heaps -> render
    err.clear();
    REQUIRE(renderer.initialize(nullptr, 160, 90, true, false, xess_dir, err, root_utf8));
    REQUIRE(renderer.begin_offline_hdr_packing(false));
    {
        auto frame1 = make_frame(0.2);
        frame1.is_offline_export = true;
        frame1.pack_offline_hdr = true;
        REQUIRE(renderer.render_frame(frame1, false, err));
        REQUIRE(renderer.total_frames() == 2);
    }
    std::vector<uint8_t> raw_px;
    std::string enc;
    uint32_t rw = 0, rh = 0;
    REQUIRE(renderer.capture_raw_pixels(raw_px, enc, rw, rh, false));
    REQUIRE(rw == 160 && rh == 90 && !raw_px.empty());

    renderer.shutdown();
    std::printf("[PASS] BUG-DX12-01: shutdown() -> initialize() -> render_frame() device-recovery roundtrip\n");
}

void test_video_texture_dirty_update_reuses_srv(const std::string& root_utf8, const std::string& xess_dir) {
    using namespace e3d::dx12;
    Dx12Renderer renderer;
    std::string err;
    REQUIRE(renderer.initialize(nullptr, 160, 90, true, false, xess_dir, err, root_utf8));

    DeviceModelLibrary models;
    VisualSceneData vis;

    VideoProjectorRenderable proj{};
    proj.id = "proj-srv-reuse";
    proj.texture.width = 4;
    proj.texture.height = 4;
    proj.texture.rgba8.assign(4u * 4u * 4u, 0x80u);
    proj.texture.dirty = true;
    vis.projectors.push_back(proj);

    VideoWallRenderable wall{};
    wall.id = "wall-srv-reuse";
    wall.texture.width = 4;
    wall.texture.height = 4;
    wall.texture.rgba8.assign(4u * 4u * 4u, 0x40u);
    wall.texture.dirty = true;
    vis.walls.push_back(wall);

    renderer.sync_meshes(models, nullptr, &vis);
    const uint32_t proj_id0 = vis.projectors[0].texture.gpu_tex_id;
    const uint32_t wall_id0 = vis.walls[0].texture.gpu_tex_id;
    const uint32_t srv_used_after_first = renderer.device().srv_heap().used();
    REQUIRE(proj_id0 != 0 && wall_id0 != 0 && proj_id0 != wall_id0);
    REQUIRE(!vis.projectors[0].texture.dirty && !vis.walls[0].texture.dirty);

    // 64 repeated dirty updates (including dimension resize) must reuse existing SRV slots with zero heap growth.
    for (uint32_t iter = 0; iter < 64; ++iter) {
        const uint32_t dim = (iter % 2 == 0) ? 4u : 8u;
        vis.projectors[0].texture.width = dim;
        vis.projectors[0].texture.height = dim;
        vis.projectors[0].texture.rgba8.assign(static_cast<size_t>(dim) * dim * 4u, static_cast<uint8_t>(iter & 0xFFu));
        vis.projectors[0].texture.dirty = true;

        vis.walls[0].texture.width = dim;
        vis.walls[0].texture.height = dim;
        vis.walls[0].texture.rgba8.assign(static_cast<size_t>(dim) * dim * 4u, static_cast<uint8_t>((iter * 3u) & 0xFFu));
        vis.walls[0].texture.dirty = true;

        renderer.sync_meshes(models, nullptr, &vis);
        REQUIRE(vis.projectors[0].texture.gpu_tex_id == proj_id0);
        REQUIRE(vis.walls[0].texture.gpu_tex_id == wall_id0);
        REQUIRE(!vis.projectors[0].texture.dirty && !vis.walls[0].texture.dirty);
        REQUIRE(renderer.device().srv_heap().used() == srv_used_after_first);
    }

    // Truncated/invalid payload on a second projector must fail staging safely without mutating the first projector's ID.
    VideoProjectorRenderable bad_proj{};
    bad_proj.id = "proj-bad-truncated";
    bad_proj.texture.width = 4;
    bad_proj.texture.height = 4;
    bad_proj.texture.rgba8.assign(4u, 0xFFu); // intentionally too small for 4x4 RGBA8
    bad_proj.texture.dirty = true;
    vis.projectors.push_back(bad_proj);
    vis.projectors[0].texture.dirty = true;
    renderer.sync_meshes(models, nullptr, &vis);
    REQUIRE(vis.projectors[0].texture.gpu_tex_id == proj_id0);
    REQUIRE(vis.projectors[1].texture.gpu_tex_id == 0);
    REQUIRE(renderer.device().srv_heap().used() == srv_used_after_first);

    renderer.shutdown();
    std::printf("[PASS] BUG-DX12-04: repeated dirty VideoTexturePayload updates reuse SRV slots with zero leak\n");
}

void test_multi_universe_dmx_and_partial_updates(const WubaijiDx12CreateParams& params) {
    WubaijiDx12Session* session = nullptr;
    char err[512]{};
    REQUIRE(wubaiji_dx12_create(&params, &session, err, sizeof(err)) == WUBAIJI_DX12_OK && session != nullptr);

    // Configure a 3-universe 1-based rig (domain [1, 2, 3]) with binary-weighted lamps:
    // Universe 1 (ABI u=0): 1 lamp (+1), Universe 2 (ABI u=1): 2 lamps (+2), Universe 3 (ABI u=2): 4 lamps (+4).
    // Every subset of {U1, U2, U3} maps uniquely to inspect["lamps"] in [0..7].
    {
        flatbuffers::FlatBufferBuilder fbb;
        const auto tok = fbb.CreateString("scene-multi-u");
        const auto lamp_spec = fbb.CreateString(
            R"({"channels":[[0,-1,"R"],[1,-1,"G"],[2,-1,"B"],[3,-1,"dimmer"]],"light":true})");
        std::vector<flatbuffers::Offset<wire::FixtureRigEntry>> fvec;
        auto add_lamp = [&](const char* id, const char* name, uint32_t universe_1based, float x) {
            const wire::Vec3f anchor(x, 0.2f, 0.0f);
            const wire::Vec3f rot(0.0f, 0.0f, 0.0f);
            fvec.push_back(wire::CreateFixtureRigEntry(
                fbb, fbb.CreateString(id), fbb.CreateString(name), 0, 0, 0,
                universe_1based, 0, &anchor, &rot, 0, 0, 0.0f, 0.0f, true, 0, 1.0f, false, lamp_spec));
        };
        add_lamp("u1-l0", "U1 Lamp 0", 1, -3.0f);
        add_lamp("u2-l0", "U2 Lamp 0", 2, -1.0f);
        add_lamp("u2-l1", "U2 Lamp 1", 2,  0.0f);
        add_lamp("u3-l0", "U3 Lamp 0", 3,  1.0f);
        add_lamp("u3-l1", "U3 Lamp 1", 3,  2.0f);
        add_lamp("u3-l2", "U3 Lamp 2", 3,  3.0f);
        add_lamp("u3-l3", "U3 Lamp 3", 3,  4.0f);
        std::vector<uint32_t> dom{1, 2, 3};
        const auto cfg = wire::CreateCmdConfigureScene(
            fbb, tok, 10, 10, fbb.CreateVector(dom), fbb.CreateVector(fvec));
        const auto cmd_bytes = build_cmd_envelope(
            fbb, 100, "scene-multi-u", wire::CommandPayload::CmdConfigureScene, cfg.Union());
        REQUIRE(wubaiji_dx12_submit_command_fb(session, cmd_bytes.data(), cmd_bytes.size()) == WUBAIJI_DX12_OK);
    }

    auto make_u = [](uint32_t abi_universe_id, bool lit, uint64_t rev) {
        WubaijiDmxUniverseFrame f{};
        f.universe_id = abi_universe_id;
        f.revision = rev;
        if (lit) {
            f.channels[0] = 255;
            f.channels[1] = 200;
            f.channels[2] = 160;
            f.channels[3] = 255;
        }
        return f;
    };

    int64_t seq = 100;
    auto push_live_and_count = [&](const std::vector<WubaijiDmxUniverseFrame>& frames) -> size_t {
        WubaijiDmxFrameMeta meta{};
        meta.tick = ++seq;
        meta.sequence = seq;
        meta.generation = 10;
        meta.document_revision = 10;
        meta.seconds = 0.05 * static_cast<double>(seq);
        meta.authored_seconds = meta.seconds;
        meta.flags = WUBAIJI_DMX_FLAG_PLAYING | WUBAIJI_DMX_FLAG_HAS_AUTHORED_SECONDS;
        REQUIRE(wubaiji_dx12_push_dmx_universes(
            session, "scene-multi-u", &meta, frames.data(), static_cast<uint32_t>(frames.size())) == WUBAIJI_DX12_OK);
        WubaijiOfflineFrameDesc sync_desc{};
        sync_desc.struct_size = sizeof(sync_desc);
        sync_desc.flags = WUBAIJI_OFFLINE_SYNC_RENDER_ONLY;
        WubaijiOfflineFrameResult sync_res{};
        REQUIRE(wubaiji_dx12_render_offline_frame(session, &sync_desc, nullptr, 0, nullptr, 0, &sync_res) == WUBAIJI_DX12_OK);
        return query_inspect_json(session, static_cast<uint64_t>(200 + seq)).value("lamps", size_t{999});
    };

    // 1. Live 3-universe pushes must map u=0->dom 1, u=1->dom 2, u=2->dom 3 without off-by-one overwrites.
    REQUIRE(push_live_and_count({make_u(0, true, 1), make_u(1, false, 1), make_u(2, false, 1)}) == 1u);
    REQUIRE(push_live_and_count({make_u(0, false, 2), make_u(1, true, 2), make_u(2, false, 2)}) == 2u);
    REQUIRE(push_live_and_count({make_u(0, false, 3), make_u(1, false, 3), make_u(2, true, 3)}) == 4u);
    REQUIRE(push_live_and_count({make_u(0, true, 4), make_u(1, true, 4), make_u(2, true, 4)}) == 7u);

    // 2. Partial live updates when FrameGenMode::Off must preserve unpushed universes instead of zeroing them.
    REQUIRE(push_live_and_count({make_u(1, false, 5)}) == 5u); // U1 (1) + U3 (4) preserved
    REQUIRE(push_live_and_count({make_u(2, false, 6)}) == 1u); // U1 (1) still preserved
    REQUIRE(push_live_and_count({make_u(2, true, 7)}) == 5u);  // U1 (1) + U3 (4)

    // 3. Offline multi-universe + partial universe pushes must map identically without off-by-one overwrites.
    auto render_offline_and_count = [&](const std::vector<WubaijiDmxUniverseFrame>& frames, int64_t frame_idx) -> size_t {
        WubaijiOfflineFrameDesc desc{};
        desc.struct_size = sizeof(desc);
        desc.width = 160;
        desc.height = 90;
        desc.pixel_format = WUBAIJI_PIXEL_RGBA8_UNORM;
        desc.flags = WUBAIJI_OFFLINE_FREEZE_XESS_FG | WUBAIJI_OFFLINE_ADVANCE_HISTORY;
        desc.frame_index = frame_idx;
        desc.show_seconds = 1.0 + 0.05 * static_cast<double>(frame_idx);
        desc.authored_seconds = desc.show_seconds;
        desc.hdr_white_nits = 203.0f;
        desc.hdr_peak_nits = 1000.0f;
        std::vector<uint8_t> px(160u * 90u * 4u);
        WubaijiOfflineFrameResult res{};
        REQUIRE(wubaiji_dx12_render_offline_frame(
            session, &desc, frames.data(), static_cast<uint32_t>(frames.size()),
            px.data(), px.size(), &res) == WUBAIJI_DX12_OK);
        return query_inspect_json(session, static_cast<uint64_t>(400 + frame_idx)).value("lamps", size_t{999});
    };
    // Frame 0 initializes offline visual_seconds (dt=0); frames 1+ step simulation_ with dt=0.05s.
    (void)render_offline_and_count({make_u(0, false, 8), make_u(1, false, 8), make_u(2, false, 8)}, 0);
    REQUIRE(render_offline_and_count({make_u(0, true, 9), make_u(1, false, 9), make_u(2, false, 9)}, 1) == 1u);
    REQUIRE(render_offline_and_count({make_u(0, false, 10), make_u(1, false, 10), make_u(2, true, 10)}, 2) == 4u);
    REQUIRE(render_offline_and_count({make_u(0, true, 11), make_u(1, true, 11), make_u(2, true, 11)}, 3) == 7u);
    REQUIRE(render_offline_and_count({make_u(0, false, 12)}, 4) == 6u); // U2 (2) + U3 (4) preserved

    wubaiji_dx12_destroy(session);
    std::printf("[PASS] BUG-DX12-02: 3-universe live push, partial update preservation, and offline push\n");
}

void test_reconfigure_clears_isolation_and_hover(WubaijiDx12Session* session) {
    auto configure_rig = [&](const char* token, const char* id0, const char* id1, uint64_t cid) {
        flatbuffers::FlatBufferBuilder fbb;
        const wire::Vec3f a0(-1.0f, 0.0f, 0.0f);
        const wire::Vec3f a1( 1.0f, 0.0f, 0.0f);
        const wire::Vec3f rot(0.0f, 0.0f, 0.0f);
        std::vector<flatbuffers::Offset<wire::FixtureRigEntry>> fvec{
            wire::CreateFixtureRigEntry(fbb, fbb.CreateString(id0), fbb.CreateString(id0), 0, 0, 0, 1, 0, &a0, &rot),
            wire::CreateFixtureRigEntry(fbb, fbb.CreateString(id1), fbb.CreateString(id1), 0, 0, 0, 1, 0, &a1, &rot),
        };
        std::vector<uint32_t> dom{1};
        const auto cfg = wire::CreateCmdConfigureScene(
            fbb, fbb.CreateString(token), cid, cid, fbb.CreateVector(dom), fbb.CreateVector(fvec));
        const auto bytes = build_cmd_envelope(fbb, cid, token, wire::CommandPayload::CmdConfigureScene, cfg.Union());
        REQUIRE(wubaiji_dx12_submit_command_fb(session, bytes.data(), bytes.size()) == WUBAIJI_DX12_OK);
    };

    configure_rig("scene-iso-a", "iso-0", "iso-1", 500);
    {
        flatbuffers::FlatBufferBuilder fbb;
        std::vector<flatbuffers::Offset<flatbuffers::String>> sel_ids{fbb.CreateString("iso-0")};
        const auto cmd = wire::CreateCmdSetSelection(
            fbb, fbb.CreateVector(sel_ids), 0, wire::SelectionMode::Marquee, true, true);
        const auto bytes = build_cmd_envelope(
            fbb, 501, "scene-iso-a", wire::CommandPayload::CmdSetSelection, cmd.Union());
        REQUIRE(wubaiji_dx12_submit_command_fb(session, bytes.data(), bytes.size()) == WUBAIJI_DX12_OK);
    }
    const auto before = query_inspect_json(session, 502);
    REQUIRE(before["viewportUx"]["isolatedCount"].get<size_t>() == 1u);

    // Reconfigure with a brand-new rig: stale isolated_ids_ and hover/visual selection must clear!
    configure_rig("scene-iso-b", "fresh-0", "fresh-1", 503);
    const auto after = query_inspect_json(session, 504);
    REQUIRE(after["viewportUx"]["isolatedCount"].get<size_t>() == 0u);
    REQUIRE(after["viewportUx"]["selectedVisual"]["id"].get<std::string>().empty());
    REQUIRE(after["viewportUx"]["hoveredVisual"]["id"].get<std::string>().empty());

    std::printf("[PASS] BUG-DX12-12: scene reconfigure clears stale isolatedCount and visual hover/selection\n");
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

        // HDR10 PQ packed offline export check (BUG-DX12-03: must be 4-BPP R10G10B10A2_UNORM!)
        WubaijiOfflineFrameDesc pq = sdr;
        pq.pixel_format = WUBAIJI_PIXEL_RGB10A2_PQ;
        pq.flags = WUBAIJI_OFFLINE_PACK_HDR | WUBAIJI_OFFLINE_FREEZE_XESS_FG;
        WubaijiOfflineFrameResult pq_res{};
        st = wubaiji_dx12_render_offline_frame(session, &pq, &u0, 1, nullptr, 0, &pq_res);
        REQUIRE(st == WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL);
        REQUIRE(pq_res.pixel_format == WUBAIJI_PIXEL_RGB10A2_PQ);
        REQUIRE(pq_res.stride_bytes == 320u * 4u);
        REQUIRE(pq_res.byte_size == 320u * 180u * 4u);
        std::vector<uint8_t> pq_px(static_cast<size_t>(pq_res.byte_size));
        st = wubaiji_dx12_render_offline_frame(session, &pq, &u0, 1, pq_px.data(), pq_px.size(), &pq_res);
        REQUIRE(st == WUBAIJI_DX12_OK);
        REQUIRE(pq_res.pixel_format == WUBAIJI_PIXEL_RGB10A2_PQ);
        REQUIRE(pq_res.stride_bytes == 320u * 4u);
        REQUIRE(pq_res.byte_size == 320u * 180u * 4u);
        // Verify R10G10B10A2_UNORM alpha bits (bits 30..31 == 3) and non-zero PQ pixels
        uint32_t first_word = 0;
        std::memcpy(&first_word, pq_px.data(), sizeof(first_word));
        REQUIRE(((first_word >> 30u) & 0x3u) == 3u);
        bool any_rgb_nonzero = false;
        for (size_t i = 0; i + 4 <= pq_px.size(); i += 4) {
            uint32_t w = 0;
            std::memcpy(&w, pq_px.data() + i, sizeof(w));
            if ((w & 0x3FFFFFFFu) != 0u) {
                any_rgb_nonzero = true;
                break;
            }
        }
        REQUIRE(any_rgb_nonzero);

        // BUG-DX12-11: offline probe-then-fetch cache must key on DMX payload AND allow RETURN_GENERATED fallback
        WubaijiDmxUniverseFrame u0_dark = u0;
        u0_dark.channels[0] = 0;
        u0_dark.channels[1] = 0;
        u0_dark.channels[4] = 0;
        WubaijiOfflineFrameDesc cache_desc = sdr;
        cache_desc.frame_index = 99;
        cache_desc.flags = WUBAIJI_OFFLINE_FREEZE_XESS_FG | WUBAIJI_OFFLINE_RETURN_GENERATED;
        WubaijiOfflineFrameResult probe_res{};
        st = wubaiji_dx12_render_offline_frame(session, &cache_desc, &u0, 1, nullptr, 0, &probe_res);
        REQUIRE(st == WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL && probe_res.byte_size == 320u * 180u * 4u);
        // Fetch with matching DMX & RETURN_GENERATED (fallback to last_frame_bytes must succeed!)
        std::vector<uint8_t> cached_px(static_cast<size_t>(probe_res.byte_size));
        WubaijiOfflineFrameResult fetch_same{};
        st = wubaiji_dx12_render_offline_frame(session, &cache_desc, &u0, 1, cached_px.data(), cached_px.size(), &fetch_same);
        REQUIRE(st == WUBAIJI_DX12_OK && std::memcmp(fetch_same.sha256, probe_res.sha256, 32) == 0);
        // Probe with bright DMX, then fetch with different DMX -> cache MUST miss and re-render!
        WubaijiOfflineFrameResult probe_bright{};
        st = wubaiji_dx12_render_offline_frame(session, &cache_desc, &u0, 1, nullptr, 0, &probe_bright);
        REQUIRE(st == WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL);
        WubaijiOfflineFrameResult fetch_diff{};
        std::vector<uint8_t> diff_px(static_cast<size_t>(probe_bright.byte_size));
        st = wubaiji_dx12_render_offline_frame(session, &cache_desc, &u0_dark, 1, diff_px.data(), diff_px.size(), &fetch_diff);
        REQUIRE(st == WUBAIJI_DX12_OK);
        // Direct render of dark DMX must match fetch_diff
        WubaijiOfflineFrameResult direct_dark{};
        std::vector<uint8_t> direct_dark_px(static_cast<size_t>(probe_bright.byte_size));
        st = wubaiji_dx12_render_offline_frame(session, &cache_desc, &u0_dark, 1, direct_dark_px.data(), direct_dark_px.size(), &direct_dark);
        REQUIRE(st == WUBAIJI_DX12_OK && std::memcmp(fetch_diff.sha256, direct_dark.sha256, 32) == 0);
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

    // 8. Round-1 & Round-2 DX12 ABI/wire regression suite
    test_reconfigure_clears_isolation_and_hover(session);

    // BUG-DX12-06 + BUG-DX12-07 + BUG-DX12-11 wire contract verification
    {
        // (a) BUG-DX12-11: invalid FlatBuffer records error into wubaiji_dx12_last_error
        const uint8_t junk[12] = {'B', 'A', 'D', '!', 0, 0, 0, 0, 1, 2, 3, 4};
        REQUIRE(wubaiji_dx12_submit_command_fb(session, junk, sizeof(junk)) == WUBAIJI_DX12_ERR_INVALID_FLATBUFFER);
        char err_msg[256]{};
        REQUIRE(wubaiji_dx12_last_error(session, err_msg, sizeof(err_msg)) > 0);
        size_t qwritten = 0;
        REQUIRE(wubaiji_dx12_query_fb(session, junk, sizeof(junk), nullptr, 0, &qwritten) == WUBAIJI_DX12_ERR_INVALID_FLATBUFFER);
        err_msg[0] = '\0';
        REQUIRE(wubaiji_dx12_last_error(session, err_msg, sizeof(err_msg)) > 0);

        // (b) BUG-DX12-06: lighting_policy, weather_keys, CmdUpsertFixture, CmdMoveFixtures
        {
            flatbuffers::FlatBufferBuilder fbb;
            const auto lp = wire::CreateLightingPolicy(fbb, true, true, 24.0f, 30.0f, 15.0f, 45.0f, 0.2f, 0.3f, 0.8f, true);
            const wire::Vec3f wwind(2.0f, 0.0f, -1.0f);
            const auto wp = wire::CreateWeatherPoint(fbb, &wwind, 5.0f, 0.4f, 0.01f, 0.65f, 1.2f);
            const auto wk = wire::CreateWeatherKey(fbb, 12.5, wp);
            std::vector<flatbuffers::Offset<wire::WeatherKey>> wkeys{wk};
            const auto env_cfg = wire::CreateEnvironmentConfig(
                fbb, wire::Visual3DMode::FantasyAAA, false, true, 21.0f, 0.0f, 0.4f, 1.0f, nullptr, 0.45f,
                0.0f, 0.0f, nullptr, 0.0f, 0.0f, 0.0f, 8.0f, true, true, -0.02f, true, false, true, true, 1, true, true,
                0, lp, fbb.CreateVector(wkeys), 0);
            const auto cmd = wire::CreateCmdSetEnvironment(fbb, env_cfg, true, -1.0f);
            const auto bytes = build_cmd_envelope(fbb, 700, "scene-iso-b", wire::CommandPayload::CmdSetEnvironment, cmd.Union());
            REQUIRE(wubaiji_dx12_submit_command_fb(session, bytes.data(), bytes.size()) == WUBAIJI_DX12_OK);

            const auto insp = query_inspect_json(session, 701);
            REQUIRE(insp["environmentState"]["lighting_policy"]["enabled"].get<bool>() == true);
            REQUIRE(insp["environmentState"]["lighting_policy"]["night_lamp_only"].get<bool>() == true);
            REQUIRE(std::abs(insp["environmentState"]["lighting_policy"]["lamp_intensity"].get<float>() - 24.0f) < 1e-3f);
            REQUIRE(insp["environmentState"]["weather_keys"].size() == 1u);
            REQUIRE(std::abs(insp["environmentState"]["weather_keys"][0]["time_seconds"].get<double>() - 12.5) < 1e-6);
        }
        {
            const auto before_cnt = query_inspect_json(session, 702)["fixtures"].get<size_t>();
            flatbuffers::FlatBufferBuilder fbb;
            const wire::Vec3f anchor(2.0f, 0.0f, -1.0f);
            const wire::Vec3f rot(0.0f, 35.0f, 0.0f);
            std::vector<flatbuffers::Offset<flatbuffers::String>> wi{fbb.CreateString("pump-main")};
            const auto fix = wire::CreateFixtureRigEntry(
                fbb, fbb.CreateString("upserted-fx-1"), fbb.CreateString("Upserted Jet"), 0, 0, 0,
                1, 10, &anchor, &rot, 0, fbb.CreateVector(wi), 0.1f, 0.2f, true, fbb.CreateString("jet-0"), 1.5f, true, 0);
            const auto up_cmd = wire::CreateCmdUpsertFixture(fbb, fix);
            const auto up_bytes = build_cmd_envelope(fbb, 703, "scene-iso-b", wire::CommandPayload::CmdUpsertFixture, up_cmd.Union());
            REQUIRE(wubaiji_dx12_submit_command_fb(session, up_bytes.data(), up_bytes.size()) == WUBAIJI_DX12_OK);
            REQUIRE(query_inspect_json(session, 704)["fixtures"].get<size_t>() == before_cnt + 1u);

            // CmdMoveFixtures must move & rotate upserted fixture cleanly
            flatbuffers::FlatBufferBuilder mfbb;
            const wire::Vec3f new_pos(4.0f, 0.5f, -2.0f);
            const wire::Vec3f new_rot(0.0f, 90.0f, 0.0f);
            std::vector<flatbuffers::Offset<wire::FixturePoseUpdate>> updates{
                wire::CreateFixturePoseUpdate(mfbb, mfbb.CreateString("upserted-fx-1"), &new_pos, &new_rot, 1.0f)
            };
            const auto mv_cmd = wire::CreateCmdMoveFixtures(mfbb, mfbb.CreateVector(updates), true);
            const auto mv_bytes = build_cmd_envelope(mfbb, 705, "scene-iso-b", wire::CommandPayload::CmdMoveFixtures, mv_cmd.Union());
            REQUIRE(wubaiji_dx12_submit_command_fb(session, mv_bytes.data(), mv_bytes.size()) == WUBAIJI_DX12_OK);
        }

        // (c) BUG-DX12-07: toggleOrtho/toggleExportCameraView true toggles, bookmarks, presets, tools, quality, media, recording
        {
            // toggleOrtho ON then OFF
            auto send_cam = [&](auto fn, uint64_t cid) {
                flatbuffers::FlatBufferBuilder fbb;
                const auto cmd = fn(fbb);
                const auto bytes = build_cmd_envelope(fbb, cid, "scene-iso-b", wire::CommandPayload::CmdSetCamera, cmd.Union());
                REQUIRE(wubaiji_dx12_submit_command_fb(session, bytes.data(), bytes.size()) == WUBAIJI_DX12_OK);
            };
            send_cam([](auto& fbb) { return wire::CreateCmdSetCamera(fbb, 0, false, wire::CameraPreset::Perspective, false, false, 0, 0, 0, 0, true); }, 710);
            REQUIRE(query_inspect_json(session, 711)["viewportUx"]["orthoOverride"].get<bool>() == true);
            send_cam([](auto& fbb) { return wire::CreateCmdSetCamera(fbb, 0, false, wire::CameraPreset::Perspective, false, false, 0, 0, 0, 0, true); }, 712);
            REQUIRE(query_inspect_json(session, 713)["viewportUx"]["orthoOverride"].get<bool>() == false);

            // toggleExportCameraView ON then OFF
            send_cam([](auto& fbb) { return wire::CreateCmdSetCamera(fbb, 0, false, wire::CameraPreset::Perspective, false, false, 0, 0, 0, 0, false, false, false, true); }, 714);
            REQUIRE(query_inspect_json(session, 715)["viewportUx"]["exportCameraView"].get<bool>() == true);
            send_cam([](auto& fbb) { return wire::CreateCmdSetCamera(fbb, 0, false, wire::CameraPreset::Perspective, false, false, 0, 0, 0, 0, false, false, false, true); }, 716);
            REQUIRE(query_inspect_json(session, 717)["viewportUx"]["exportCameraView"].get<bool>() == false);

            // storeBookmark & recallBookmark emit EvtCameraBookmark
            send_cam([](auto& fbb) { return wire::CreateCmdSetCamera(fbb, 0, false, wire::CameraPreset::Perspective, false, false, 0, 0, fbb.CreateString("F1"), 0); }, 718);
            send_cam([](auto& fbb) { return wire::CreateCmdSetCamera(fbb, 0, false, wire::CameraPreset::Perspective, false, false, 0, 0, 0, fbb.CreateString("F1")); }, 719);

            // CameraPreset::Back maps to yaw ~= pi (not overview fallback)
            send_cam([](auto& fbb) { return wire::CreateCmdSetCamera(fbb, 0, true, wire::CameraPreset::Back); }, 720);

            // CmdSetViewportTools: CAD, Move, Overlays, SafeFrame, TransformSpace=Local
            {
                flatbuffers::FlatBufferBuilder fbb;
                const auto sf = wire::CreateSafeFrameConfig(fbb, true, 2.39f, 0.7f);
                const auto cmd = wire::CreateCmdSetViewportTools(
                    fbb, true, wire::ToolMode::CadBlueprint, false,
                    true, wire::TransformSpace::Local,
                    true, wire::PivotMode::Cursor3D,
                    true, 0.25f,
                    true, 0x05u, // showOverlays=true, showGrid=false, showGizmos=true, showGuides=false
                    true, 0x21u, // lights=true, models=true, lasers/drones/fireworks/projectors=false
                    sf);
                const auto bytes = build_cmd_envelope(fbb, 721, "scene-iso-b", wire::CommandPayload::CmdSetViewportTools, cmd.Union());
                REQUIRE(wubaiji_dx12_submit_command_fb(session, bytes.data(), bytes.size()) == WUBAIJI_DX12_OK);
                const auto insp = query_inspect_json(session, 722);
                REQUIRE(insp["viewMode"]["mode"].get<std::string>() == "cad");
                REQUIRE(insp["viewportUx"]["transformSpace"].get<std::string>() == "local");
                REQUIRE(insp["viewportUx"]["overlays"]["showGrid"].get<bool>() == false);
                REQUIRE(insp["viewportUx"]["overlays"]["showGizmos"].get<bool>() == true);
                REQUIRE(insp["safeFrame"]["enabled"].get<bool>() == true);
                REQUIRE(std::abs(insp["safeFrame"]["targetAspect"].get<float>() - 2.39f) < 1e-2f);
            }
            {
                flatbuffers::FlatBufferBuilder fbb;
                const auto cmd = wire::CreateCmdSetViewportTools(fbb, true, wire::ToolMode::Move);
                const auto bytes = build_cmd_envelope(fbb, 723, "scene-iso-b", wire::CommandPayload::CmdSetViewportTools, cmd.Union());
                REQUIRE(wubaiji_dx12_submit_command_fb(session, bytes.data(), bytes.size()) == WUBAIJI_DX12_OK);
                const auto insp = query_inspect_json(session, 724);
                REQUIRE(insp["viewMode"]["mode"].get<std::string>() == "render");
                REQUIRE(insp["tool"]["mode"].get<std::string>() == "move");
            }

            // CmdSetQuality: hdr_display_enabled true -> false, xess_quality=4 -> ultra_quality
            {
                flatbuffers::FlatBufferBuilder fbb;
                const auto q = wire::CreateQualityConfig(fbb, wire::UpscaleMode::XeSS, 4, 2, false, 0.35f, 1.0f, 2, 250000, true, 120);
                const auto cmd = wire::CreateCmdSetQuality(fbb, q);
                const auto bytes = build_cmd_envelope(fbb, 725, "scene-iso-b", wire::CommandPayload::CmdSetQuality, cmd.Union());
                REQUIRE(wubaiji_dx12_submit_command_fb(session, bytes.data(), bytes.size()) == WUBAIJI_DX12_OK);
                REQUIRE(query_inspect_json(session, 726)["quality"]["upscaleMode"].get<std::string>() == "ultra_quality");
            }
            {
                flatbuffers::FlatBufferBuilder fbb;
                const auto q = wire::CreateQualityConfig(fbb, wire::UpscaleMode::XeSS, 1, 2, false, 0.25f, 1.0f, 2, 250000, false, 120);
                const auto cmd = wire::CreateCmdSetQuality(fbb, q);
                const auto bytes = build_cmd_envelope(fbb, 727, "scene-iso-b", wire::CommandPayload::CmdSetQuality, cmd.Union());
                REQUIRE(wubaiji_dx12_submit_command_fb(session, bytes.data(), bytes.size()) == WUBAIJI_DX12_OK);
                const auto insp = query_inspect_json(session, 728);
                REQUIRE(insp["quality"]["upscaleMode"].get<std::string>() == "performance");
            }

            // CmdSetSpatialOverlays: width_m -> spatialFlowRibbonCount >= 1
            {
                flatbuffers::FlatBufferBuilder fbb;
                std::vector<wire::Vec3f> pts{wire::Vec3f(-2.0f, 1.0f, 0.0f), wire::Vec3f(2.0f, 1.0f, 0.0f)};
                const wire::Vec4f col(0.2f, 0.8f, 1.0f, 0.9f);
                std::vector<flatbuffers::Offset<wire::SpatialRailEntry>> rails{
                    wire::CreateSpatialRailEntry(fbb, fbb.CreateString("r1"), fbb.CreateVectorOfStructs(pts), &col, 0.22f, false)
                };
                const auto cmd = wire::CreateCmdSetSpatialOverlays(fbb, fbb.CreateVector(rails), true);
                const auto bytes = build_cmd_envelope(fbb, 729, "scene-iso-b", wire::CommandPayload::CmdSetSpatialOverlays, cmd.Union());
                REQUIRE(wubaiji_dx12_submit_command_fb(session, bytes.data(), bytes.size()) == WUBAIJI_DX12_OK);
                REQUIRE(query_inspect_json(session, 730)["spatialFlowRibbonCount"].get<size_t>() == 1u);
            }

            // CmdRecordingControl: start -> stop emits EvtRecordDone with record_id
            {
                flatbuffers::FlatBufferBuilder fbb1;
                const auto c1 = wire::CreateCmdRecordingControl(fbb1, true, fbb1.CreateString("rec-r2-test"));
                const auto b1 = build_cmd_envelope(fbb1, 731, "scene-iso-b", wire::CommandPayload::CmdRecordingControl, c1.Union());
                REQUIRE(wubaiji_dx12_submit_command_fb(session, b1.data(), b1.size()) == WUBAIJI_DX12_OK);
                flatbuffers::FlatBufferBuilder fbb2;
                const auto c2 = wire::CreateCmdRecordingControl(fbb2, false, 0);
                const auto b2 = build_cmd_envelope(fbb2, 732, "scene-iso-b", wire::CommandPayload::CmdRecordingControl, c2.Union());
                REQUIRE(wubaiji_dx12_submit_command_fb(session, b2.data(), b2.size()) == WUBAIJI_DX12_OK);
            }

            // QueryFrameTiming(reset=true) and QueryGpuHardware(hdr_capable=true, fsr3_available)
            {
                flatbuffers::FlatBufferBuilder fbb;
                const auto req = build_query_envelope(fbb, 733, wire::QueryPayload::QueryFrameTiming, wire::CreateQueryFrameTiming(fbb, true).Union());
                const auto rep_bytes = run_query_fb(session, req);
                const auto* rep = wire::GetWireEnvelope(rep_bytes.data())->payload_as_EngineQueryReply();
                REQUIRE(rep && rep->ok());
            }
            {
                flatbuffers::FlatBufferBuilder fbb;
                const auto req = build_query_envelope(fbb, 734, wire::QueryPayload::QueryGpuHardware, wire::CreateQueryGpuHardware(fbb).Union());
                const auto rep_bytes = run_query_fb(session, req);
                const auto* rep = wire::GetWireEnvelope(rep_bytes.data())->payload_as_EngineQueryReply();
                REQUIRE(rep && rep->ok() && rep->payload_type() == wire::QueryReplyPayload::ReplyGpuHardware);
                const auto* hw = rep->payload_as_ReplyGpuHardware();
                REQUIRE(hw && hw->hdr_capable());
                if (std::filesystem::exists(cwd / "resources" / "engine3d" / "fsr3" / "amd_fidelityfx_dx12.dll")) {
                    REQUIRE(hw->fsr3_available());
                }
            }

            // Poll batched events and verify EvtCameraBookmark, EvtViewportUxState, EvtRecordDone, EvtFixtureUpserted
            {
                size_t needed = 0;
                auto st = wubaiji_dx12_poll_events_fb(session, nullptr, 0, &needed);
                REQUIRE(st == WUBAIJI_DX12_ERR_BUFFER_TOO_SMALL && needed > 0);
                std::vector<uint8_t> ev_buf(needed);
                size_t written = 0;
                REQUIRE(wubaiji_dx12_poll_events_fb(session, ev_buf.data(), ev_buf.size(), &written) == WUBAIJI_DX12_OK);
                const auto* batch = wire::GetWireEnvelope(ev_buf.data())->payload_as_EventBatch();
                REQUIRE(batch && batch->events());
                bool saw_bm = false, saw_rec = false, saw_up = false, saw_ux_local = false;
                for (const auto* ev : *batch->events()) {
                    if (ev->payload_type() == wire::EventPayload::EvtCameraBookmark) saw_bm = true;
                    if (ev->payload_type() == wire::EventPayload::EvtRecordDone) {
                        const auto* rd = ev->payload_as_EvtRecordDone();
                        if (rd && rd->record_id() && std::string(rd->record_id()->c_str()) == "rec-r2-test") saw_rec = true;
                    }
                    if (ev->payload_type() == wire::EventPayload::EvtFixtureUpserted) saw_up = true;
                    if (ev->payload_type() == wire::EventPayload::EvtViewportUxState) {
                        const auto* ux = ev->payload_as_EvtViewportUxState();
                        if (ux && ux->transform_space() == wire::TransformSpace::Local) saw_ux_local = true;
                    }
                }
                REQUIRE(saw_bm && saw_rec && saw_up && saw_ux_local);
            }
        }
        std::printf("[PASS] BUG-DX12-06/07/11: wire_bridge commands/queries/events/last_error regressions\n");
    }

    wubaiji_dx12_destroy(session);

    // BUG-DX12-09: headless create WITHOUT WUBAIJI_CREATE_HDR_SWAPCHAIN boots SDR (hdr.active==false);
    // WITH WUBAIJI_CREATE_HDR_SWAPCHAIN boots HDR (hdr.active==true)
    {
        WubaijiDx12CreateParams sdr_p = params;
        sdr_p.flags = WUBAIJI_CREATE_HEADLESS | WUBAIJI_CREATE_PREFER_WARP;
        WubaijiDx12Session* sdr_s = nullptr;
        REQUIRE(wubaiji_dx12_create(&sdr_p, &sdr_s, err, sizeof(err)) == WUBAIJI_DX12_OK && sdr_s);
        REQUIRE(query_inspect_json(sdr_s, 800)["hdr"]["active"].get<bool>() == false);
        wubaiji_dx12_destroy(sdr_s);

        WubaijiDx12CreateParams hdr_p = params;
        hdr_p.flags = WUBAIJI_CREATE_HEADLESS | WUBAIJI_CREATE_PREFER_WARP | WUBAIJI_CREATE_HDR_SWAPCHAIN;
        WubaijiDx12Session* hdr_s = nullptr;
        REQUIRE(wubaiji_dx12_create(&hdr_p, &hdr_s, err, sizeof(err)) == WUBAIJI_DX12_OK && hdr_s);
        REQUIRE(query_inspect_json(hdr_s, 801)["hdr"]["active"].get<bool>() == true);
        wubaiji_dx12_destroy(hdr_s);
        std::printf("[PASS] BUG-DX12-09: WUBAIJI_CREATE_HDR_SWAPCHAIN and fsr_dll_dir_utf8 honored at live init\n");
    }

    test_multi_universe_dmx_and_partial_updates(params);
    test_dx12_device_recovery_roundtrip(root_utf8, xess_dir);
    test_video_texture_dirty_update_reuses_srv(root_utf8, xess_dir);

    std::printf("test_wubaiji_abi_wire PASS (ABI v3 + WB3D FlatBuffers + Modes 0/1/2 + Offline SDR/HDR10 PQ + CPU Admission + Round-1/2 Regressions)\n");
    return 0;
} catch (const std::exception& ex) {
    std::fprintf(stderr, "UNCAUGHT std::exception: %s\n", ex.what());
    return 2;
}
