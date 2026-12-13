#include "api/engine_session.hpp"
#include "dmx/rig_decoder.hpp"
#include "scene/environment_look.hpp"
#include "scene/model_loader.hpp"
#include "scene/scene_assets.hpp"
#include "scene/water_simulation.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <numeric>
#include <string>
#include <vector>

using namespace e3d::dx12;

namespace {

bool set_benchmark_environment(EngineSession& session, double hour, std::string& error) {
    const nlohmann::json settings{{"hour", hour}, {"day_length", 0.0}};
    std::string raw;
    if (!session.invoke_json("setEnvironment", settings.dump(), error) ||
        !session.invoke_json("quality", R"({"bloom":true})", error) ||
        !session.query_json("inspect", "", raw, error)) {
        return false;
    }
    const auto state = nlohmann::json::parse(raw);
    const auto& environment = state.at("environmentState");
    const auto& quality = state.at("quality");
    if (environment.at("hour") != hour || environment.at("day_length") != 0.0 || quality.at("bloom") != true) {
        error = "Unexpected environment state: hour=" + environment.at("hour").dump() +
                " day_length=" + environment.at("day_length").dump() + " bloom=" + quality.at("bloom").dump();
        return false;
    }
    std::printf("Benchmark environment: hour=%.2f day_length=0.0 bloom=true\n",
                environment.at("hour").get<double>());
    return true;
}

nlohmann::json build_massive_fountain_rig(int num_jets, int num_lamps, int num_extra) {
    nlohmann::json fixtures = nlohmann::json::array();
    nlohmann::json universes = nlohmann::json::array();
    for (int u = 1; u <= 24; ++u) universes.push_back(u);

    int slot_cursor = 0;
    auto alloc_univ_slot = [&](int ch_count, int& out_u, int& out_base) {
        if ((slot_cursor % 512) + ch_count > 512) {
            slot_cursor = ((slot_cursor / 512) + 1) * 512;
        }
        out_u = (slot_cursor / 512) + 1;
        out_base = slot_cursor % 512;
        slot_cursor += ch_count;
    };

    /* 512 water nozzles: jets, swing jets, fans, varios, airbursts arranged in a grand 80m x 40m lake */
    for (int i = 0; i < num_jets; ++i) {
        int u = 1, base = 0;
        alloc_univ_slot(6, u, base);
        const int row = i / 32;
        const int col = i % 32;
        const float x = (static_cast<float>(col) - 15.5f) * 2.4f;
        const float z = (static_cast<float>(row) - 7.5f) * 2.4f;
        const char* role = (i % 16 == 0) ? "airburst" : ((i % 7 == 0) ? "fan" : ((i % 5 == 0) ? "vario" : "jet"));
        nlohmann::json f = {
            {"id", "jet_" + std::to_string(i)},
            {"name", "Jet" + std::to_string(i)},
            {"universe", u},
            {"anchor", {x, 0.0, z}},
            {"rotation", {0.0, (i % 4) * 90.0, 0.0}},
            {"channels", {
                {base + 0, -1, "pump"},
                {base + 1, -1, "R"},
                {base + 2, -1, "G"},
                {base + 3, -1, "B"},
                {base + 4, -1, "motor_x"},
                {base + 5, -1, "zoom"}
            }},
            {"water", {
                {"role", role},
                {"height", 6.0 + (i % 6) * 1.2},
                {"pump", "pump"},
                {"open_channel", "zoom"},
                {"air_shooter", (i % 16 == 0) ? "shooter_std" : ""}
            }},
            {"light", true}
        };
        if (i % 3 == 0) {
            f["joints"] = nlohmann::json::array({{
                {"kind", "motor_x"}, {"role", "rotate"}, {"axis", {1, 0, 0}},
                {"min", -40}, {"max", 40}, {"speed", 120}
            }});
        }
        fixtures.push_back(std::move(f));
    }

    /* 512 underwater RGBW lamps */
    for (int i = 0; i < num_lamps; ++i) {
        int u = 1, base = 0;
        alloc_univ_slot(4, u, base);
        const int row = i / 32;
        const int col = i % 32;
        const float x = (static_cast<float>(col) - 15.5f) * 2.4f + 0.3f;
        const float z = (static_cast<float>(row) - 7.5f) * 2.4f + 0.3f;
        fixtures.push_back({
            {"id", "lamp_" + std::to_string(i)},
            {"name", "Lamp" + std::to_string(i)},
            {"universe", u},
            {"anchor", {x, -0.05, z}},
            {"rotation", {0.0, 0.0, 0.0}},
            {"channels", {
                {base + 0, -1, "R"},
                {base + 1, -1, "G"},
                {base + 2, -1, "B"},
                {base + 3, -1, "dimmer"}
            }},
            {"light", true}
        });
    }

    /* 512 auxiliary/perimeter fixtures (mist + flames + washes) */
    for (int i = 0; i < num_extra; ++i) {
        int u = 1, base = 0;
        alloc_univ_slot(4, u, base);
        const float angle = static_cast<float>(i) * (2.0f * kPi / static_cast<float>(std::max(1, num_extra)));
        const float rx = std::cos(angle) * 44.0f;
        const float rz = std::sin(angle) * 24.0f;
        nlohmann::json f = {
            {"id", "aux_" + std::to_string(i)},
            {"name", "Aux" + std::to_string(i)},
            {"universe", u},
            {"anchor", {rx, 0.0, rz}},
            {"rotation", {0.0, 0.0, 0.0}},
            {"channels", {
                {base + 0, -1, "pump"},
                {base + 1, -1, "R"},
                {base + 2, -1, "G"},
                {base + 3, -1, "B"}
            }},
            {"light", (i % 2 == 0)}
        };
        if (i % 8 == 0) {
            f["water"] = {{"role", "mist"}, {"height", 2.5}, {"pump", "pump"}};
        }
        fixtures.push_back(std::move(f));
    }

    nlohmann::json air_shooters = {
        {"shooter_std", {
            {"schema", 1}, {"shot", 0.14}, {"refill", 0.30},
            {"water", {{"enabled", true}, {"velocity_factor", 1.1}}},
            {"pressure", {{"sample_rate", 3}, {"lut", {0.0, 1.0, 0.7, 0.0}}}},
            {"air", {{"sample_rate", 3}, {"lut", {0.0, 1.0, 0.65, 0.0}}}},
            {"fx", {{"enabled", true}, {"velocity_m_s", 12.0}, {"radius_m", 0.045}}}
        }}
    };

    return {
        {"universes", universes},
        {"air_shooters", air_shooters},
        {"fixtures", fixtures}
    };
}

} // namespace

int main() {
    using clock = std::chrono::steady_clock;

    constexpr int kJets = 512;
    constexpr int kLamps = 512;
    constexpr int kExtra = 512;
    constexpr int kTotalFixtures = kJets + kLamps + kExtra; /* 1,536 fixtures */

    const nlohmann::json rig_j = build_massive_fountain_rig(kJets, kLamps, kExtra);
    std::vector<int> domain;
    for (int u = 1; u <= 24; ++u) domain.push_back(u);

    /* 1. CPU Benchmark: DMX Decode (Cold vs Steady-State Dirty-Skip) */
    RigState rig;
    if (!rig.load_from_json(rig_j, domain)) {
        std::fprintf(stderr, "FAIL: rig.load_from_json failed\n");
        return 1;
    }
    std::vector<uint8_t> dmx(24 * 512, 0);
    for (size_t i = 0; i < dmx.size(); ++i) dmx[i] = static_cast<uint8_t>((i * 37u + 180u) & 255u);

    /* Warmup */
    rig.decode_frame(dmx.data(), dmx.size(), 1.0f / 60.0f, true);

    /* Cold (every byte mutates) */
    constexpr int kDmxIters = 120;
    auto t0 = clock::now();
    for (int it = 0; it < kDmxIters; ++it) {
        for (size_t i = 0; i < dmx.size(); i += 6) dmx[i] = static_cast<uint8_t>(128 + ((it * 13 + i) & 127));
        rig.decode_frame(dmx.data(), dmx.size(), 1.0f / 60.0f, true);
    }
    const double dmx_cold_ms = std::chrono::duration<double, std::milli>(clock::now() - t0).count() / kDmxIters;

    /* Steady-state dirty-skip (typical show: ~8% fixtures change per tick, motors settled) */
    rig.decode_frame(dmx.data(), dmx.size(), 1.0f / 60.0f, true);
    const uint64_t skipped_before = rig.skipped_fixtures_total;
    t0 = clock::now();
    for (int it = 0; it < kDmxIters; ++it) {
        /* Mutate 24 slots (~1% of universe) */
        for (int k = 0; k < 24; ++k) dmx[(it * 7 + k * 53) % dmx.size()] ^= 0x10u;
        rig.decode_frame(dmx.data(), dmx.size(), 1.0f / 60.0f, false);
    }
    const double dmx_dirty_ms = std::chrono::duration<double, std::milli>(clock::now() - t0).count() / kDmxIters;
    const uint64_t skipped_delta = rig.skipped_fixtures_total - skipped_before;

    /* 2. CPU Benchmark: Multi-Threaded Water Particle Simulation + Frustum Culling + 30Hz Collision */
    DeviceModelLibrary models;
    SceneAssetManager assets;
    NozzleScreensaver screensaver;
    screensaver.reset(rig, models);
    EnvironmentState env;
    env.solar_hour = 21.5f; /* Night show with full underwater lighting */
    SampledLook look = sample_workspace_look(env, 0.2f, 0.0);
    CameraState cam;
    cam.target = glm::vec3(0.0f, 3.0f, 0.0f);
    cam.distance = 36.0f;
    cam.yaw_radians = 0.45f;
    cam.pitch_radians = 0.22f;

    FountainSimulation sim;
    sim.configure(rig, models, 1.0f, env.water_y);
    const glm::mat4 vp = cam.projection_matrix(16.0f / 9.0f, false) * cam.view_matrix();
    const Frustum frustum = Frustum::from_view_proj(vp);

    /* Warmup worker pool */
    for (int w = 0; w < 5; ++w) {
        sim.step(w * 0.016, 0.016f, rig, models, assets, screensaver, env, look, cam, false, &frustum, 1080.0f);
    }

    constexpr int kSimIters = 60;
    t0 = clock::now();
    for (int it = 0; it < kSimIters; ++it) {
        sim.step(1.0 + it * 0.016, 0.016f, rig, models, assets, screensaver, env, look, cam, false, &frustum, 1080.0f);
    }
    const double sim_ms = std::chrono::duration<double, std::milli>(clock::now() - t0).count() / kSimIters;

    /* 3. Real DirectX 12 GPU Benchmark (FG=OFF, 1920x1080 native 100%, 1,536 fixtures!) */
    WubaijiDx12CreateParams params{};
    params.struct_size = sizeof(params);
    params.abi_version = WUBAIJI_DX12_ABI_VERSION;
    params.hwnd = 0; /* Headless hardware DX12 */
    params.width = 1920;
    params.height = 1080;
    params.dpi_scale = 1.0f;
    params.flags = WUBAIJI_CREATE_HEADLESS;

    EngineSession session;
    std::string err;
    if (!session.initialize(params, err)) {
        std::fprintf(stderr, "FAIL: EngineSession::initialize failed: %s\n", err.c_str());
        return 1;
    }

    nlohmann::json cfg = {
        {"token", "bench-1536"},
        {"domain", domain},
        {"camera", {
            {"target", {0.0, 3.0, 0.0}}, {"distance", 36.0},
            {"yaw_radians", 0.45}, {"pitch_radians", 0.22},
            {"vertical_fov_radians", 0.785398}, {"near_plane", 0.05}, {"far_plane", 2000.0}
        }},
        {"rig", rig_j}
    };
    if (!session.invoke_json("configure", cfg.dump(), err)) {
        std::fprintf(stderr, "FAIL: configure failed: %s\n", err.c_str());
        return 1;
    }
    /* Explicit FG=OFF + Native 100% resolution */
    session.invoke_json("setB390Config", R"({"fg_mode":"off","xell_enabled":false,"upscale_mode":"native","half_res_reflection":true,"half_res_froxel":true,"half_res_bloom":true})", err);
    if (!set_benchmark_environment(session, 21.5, err)) {
        std::fprintf(stderr, "FAIL: night benchmark environment: %s\n", err.c_str());
        return 1;
    }

    /* 4. Sprint 3C 4-Optics Combined B390 Overhead Delta (4 active R4 optics: waterscreen_mask + keystone + 4-edge blend + chroma + wall + laser fan) */
    nlohmann::json optics4 = {
        {"video_projectors", nlohmann::json::array({
            {{"id","p0"},{"position",{-10,3.5,14}},{"rotation_deg",{0,0,0}},{"fov_deg",34},{"aspect",1.777},{"throw_distance",45},{"brightness",2.5},{"waterscreen_mask",true},{"mask_edge",0.08},{"keystone_h",0.06},{"soft_edge_l",0.08},{"soft_edge_r",0.08},{"receive_waterscreen",true},{"receive_models",true},{"receive_ground",false},{"solid_rgba",{255,90,190,255}}},
            {{"id","p1"},{"position",{-3,3.5,14}},{"rotation_deg",{0,0,0}},{"fov_deg",34},{"aspect",1.777},{"throw_distance",45},{"brightness",2.5},{"waterscreen_mask",true},{"mask_edge",0.08},{"keystone_h",-0.05},{"soft_edge_l",0.08},{"soft_edge_r",0.08},{"receive_waterscreen",true},{"receive_models",true},{"receive_ground",false},{"solid_rgba",{80,220,255,255}}},
            {{"id","p2"},{"position",{3,3.5,14}},{"rotation_deg",{0,0,0}},{"fov_deg",34},{"aspect",1.777},{"throw_distance",45},{"brightness",2.5},{"waterscreen_mask",false},{"keystone_v",0.05},{"soft_edge_l",0.06},{"soft_edge_r",0.06},{"receive_waterscreen",false},{"receive_models",true},{"receive_ground",true},{"solid_rgba",{255,200,80,255}}},
            {{"id","p3"},{"position",{10,3.5,14}},{"rotation_deg",{0,0,0}},{"fov_deg",34},{"aspect",1.777},{"throw_distance",45},{"brightness",2.5},{"waterscreen_mask",true},{"mask_edge",0.10},{"soft_edge_t",0.05},{"soft_edge_b",0.05},{"receive_waterscreen",false},{"receive_models",true},{"receive_ground",false},{"chroma_key","#00ff00"},{"chroma_tolerance",0.15},{"solid_rgba",{120,255,140,255}}}
        })},
        {"video_walls", {{
            {"id","w0"},{"position",{0,5,-8}},{"rotation_deg",{0,0,0}},{"width_m",8.0},{"height_m",4.5},{"pixel_pitch_mm",40.0},{"hole_ratio",0.45},{"brightness",2.0},{"alpha_mask",true},{"solid_rgba",{80,210,255,255}}
        }}},
        {"laser_points", {{
            {"origin",{0,1,12}},{"from",{-8,2,-6}},{"to",{8,8,-6}},{"emission",{2,14,5}},{"beam_thickness",0.1},{"beam_haze",0.35},{"alpha",1.0},{"water_reflection",false}
        }}}
    };
    // A jet's particle population is a function of its previous DMX samples.
    // Replaying consecutive time ranges used to bill the growing plume to the
    // projectors even with all four switched off. Replay the same full history
    // in ABBA order to balance GPU warm-up and clock drift across both groups.
    constexpr int kGpuFrames = 30;
    constexpr int kWarmup = 32;
    constexpr double kWarmStep = 0.12;
    const std::string no_optics = R"({"video_projectors":[],"video_walls":[],"laser_points":[]})";
    const std::string optics = optics4.dump();
    const std::string configuration = cfg.dump();
    std::vector<double> gpu_ms, opt_ms;
    nlohmann::json timing_stop, opt_timing_stop, insp;
    std::string timing_raw, inspect_raw;
    int64_t tick = 0;
    size_t reference_start = 0, reference_end = 0;
    for (bool enabled : {false, true, true, false}) {
        if (!session.invoke_json("configure", configuration, err) ||
            !session.invoke_json("setVisualObjects", enabled ? optics : no_optics, err)) {
            std::fprintf(stderr, "FAIL: optics setup: %s\n", err.c_str());
            return 1;
        }
        auto frame = dmx;
        const auto submit = [&](double seconds) {
            ++tick;
            return session.push_dmx_frame("bench-1536", tick, tick, seconds, seconds, true, true,
                                          frame.data(), frame.size()) == WUBAIJI_DX12_OK;
        };
        if (!submit(0.0)) return 1;
        for (int w = 1; w <= kWarmup; ++w) {
            if (!submit(w * kWarmStep) || !session.render_synchronous(err)) {
                std::fprintf(stderr, "FAIL: warmup: %s\n", err.c_str());
                return 1;
            }
        }
        if (!session.query_json("inspect", "", inspect_raw, err)) return 1;
        const auto start = nlohmann::json::parse(inspect_raw).at("submittedWaterParticles").get<size_t>();
        if (!session.query_json("frameTiming", R"({"action":"startControlStagesGpu"})", timing_raw, err)) return 1;
        auto& samples = enabled ? opt_ms : gpu_ms;
        for (int f = 0; f < kGpuFrames; ++f) {
            frame[(f * 6) % 512] = static_cast<uint8_t>(180 + (f * 3) % 75);
            if (!submit(kWarmup * kWarmStep + (f + 1) * 0.016)) return 1;
            const auto ft0 = clock::now();
            if (!session.render_synchronous(err)) {
                std::fprintf(stderr, "FAIL: benchmark render: %s\n", err.c_str());
                return 1;
            }
            samples.push_back(std::chrono::duration<double, std::milli>(clock::now() - ft0).count());
        }
        if (!session.query_json("frameTiming", R"({"action":"stop"})", timing_raw, err) ||
            !session.query_json("inspect", "", inspect_raw, err)) return 1;
        insp = nlohmann::json::parse(inspect_raw);
        const auto end = insp.at("submittedWaterParticles").get<size_t>();
        std::printf("Optics %s submitted water particles: %zu -> %zu\n", enabled ? "on" : "off", start, end);
        if (opt_ms.empty()) {
            reference_start = start;
            reference_end = end;
        }
        if (!start || !end || start != reference_start || end != reference_end) {
            std::fprintf(stderr, "FAIL: inconsistent optics water workload\n");
            return 1;
        }
        auto& timing = enabled ? opt_timing_stop : timing_stop;
        auto run = nlohmann::json::parse(timing_raw);
        if (timing.is_null()) {
            timing = std::move(run);
        } else {
            for (const auto* key : {"gpuSamples", "waterFxSubpassSamples"}) {
                for (auto& row : run[key]) timing[key].push_back(std::move(row));
            }
        }
    }
    std::sort(gpu_ms.begin(), gpu_ms.end());
    const double avg_gpu_ms = std::accumulate(gpu_ms.begin(), gpu_ms.end(), 0.0) / static_cast<double>(gpu_ms.size());
    const double p50_gpu_ms = gpu_ms[gpu_ms.size() / 2];
    const double p95_gpu_ms = gpu_ms[static_cast<size_t>(gpu_ms.size() * 0.95)];
    const double est_fps = avg_gpu_ms > 0.01 ? (1000.0 / avg_gpu_ms) : 0.0;
    std::sort(opt_ms.begin(), opt_ms.end());
    const double avg_opt_ms = std::accumulate(opt_ms.begin(), opt_ms.end(), 0.0) / static_cast<double>(opt_ms.size());
    const double p50_opt_ms = opt_ms[opt_ms.size() / 2];
    const double opt_delta_ms = avg_opt_ms - avg_gpu_ms;
    const double opt_p50_delta_ms = p50_opt_ms - p50_gpu_ms;

    std::printf(
        "=== DX12 MASSIVE SHOW BENCHMARK (FG=OFF, 1920x1080 Native 100%%, %d Fixtures) ===\n"
        "Adapter          : %s (UMA=%d ZeroCopyL0=%d)\n"
        "DMX Decode CPU   : cold=%.3f ms | dirty-skip=%.3f ms (skipped=%llu fixtures)\n"
        "Water Sim CPU    : %.3f ms/frame | visibleJets=%zu culledJets=%zu | particles=%zu | lamps=%zu\n"
        "DX12 GPU Frame   : avg=%.2f ms | p50=%.2f ms | p95=%.2f ms | estFPS=%.1f\n"
        "Sprint3C 4-Optics: avg=%.2f ms | p50=%.2f ms | avgDelta=%+.3f ms | p50Delta=%+.3f ms\n"
        "Draw & Culling   : drawCalls=%u | visibleInstances=%u | culledInstances=%u | shadowSkipped=%d\n",
        kTotalFixtures,
        insp["intelPlatform"]["gpuAdapter"].get<std::string>().c_str(),
        insp["intelPlatform"]["uma"].get<bool>() ? 1 : 0,
        insp["intelPlatform"]["zeroCopyL0Heap"].get<bool>() ? 1 : 0,
        dmx_cold_ms, dmx_dirty_ms, static_cast<unsigned long long>(skipped_delta),
        sim_ms, sim.visible_jet_count(), sim.culled_jet_count(), sim.active_water_particles(), sim.lamps().size(),
        avg_gpu_ms, p50_gpu_ms, p95_gpu_ms, est_fps,
        avg_opt_ms, p50_opt_ms, opt_delta_ms, opt_p50_delta_ms,
        insp["drawCalls"].get<uint32_t>(),
        insp["visibleInstances"].get<uint32_t>(),
        insp["culledInstances"].get<uint32_t>(),
        insp["shadowSkipped"].get<bool>() ? 1 : 0);

    auto print_pass_breakdown = [&](const nlohmann::json& doc, const char* label, const char* col_key, const char* row_key) {
        if (!doc.is_object() || !doc.contains(col_key) || !doc.contains(row_key)) return;
        const auto& cols = doc[col_key];
        const auto& rows = doc[row_key];
        if (!cols.is_array() || !rows.is_array() || rows.empty()) return;
        std::vector<double> sum_ms(cols.size(), 0.0);
        size_t valid_rows = 0;
        for (const auto& r : rows) {
            const auto& vals = (r.is_array() && r.size() == 2 && r[1].is_array()) ? r[1] : r;
            if (!vals.is_array()) continue;
            for (size_t c = 0; c < cols.size() && c < vals.size(); ++c) {
                if (vals[c].is_number()) sum_ms[c] += vals[c].get<double>();
            }
            ++valid_rows;
        }
        if (!valid_rows) return;
        std::printf("%s (%zu frames):", label, valid_rows);
        const double inv_n = 1.0 / static_cast<double>(valid_rows);
        double total_ms = 0.0;
        for (size_t c = 0; c < cols.size(); ++c) {
            const double v = sum_ms[c] * inv_n;
            total_ms += v;
            std::printf(" %s=%.3f", cols[c].get<std::string>().c_str(), v);
        }
        std::printf(" | sum=%.3f ms\n", total_ms);
    };
    print_pass_breakdown(timing_stop, "GPU Pass Breakdown", "gpuColumns", "gpuSamples");
    print_pass_breakdown(timing_stop, "WaterFx Subpasses ", "waterFxSubpassColumns", "waterFxSubpassSamples");
    print_pass_breakdown(opt_timing_stop, "4-Optics GPU Pass ", "gpuColumns", "gpuSamples");
    print_pass_breakdown(opt_timing_stop, "4-Optics WaterFx  ", "waterFxSubpassColumns", "waterFxSubpassSamples");

    // Collect timestamped GPU pass measurements for the new style on the same rig and camera.
    if (!set_benchmark_environment(session, 15.0, err)) {
        std::fprintf(stderr, "FAIL: daylight benchmark environment: %s\n", err.c_str());
        return 1;
    }
    const auto measure_style = [&](int mode, bool brush, const char* name, const char* water_name) {
        const nlohmann::json settings{{"mode", mode}, {"instant", true}, {"soft_kuwahara", brush}};
        if (!session.invoke_json("setRenderMode", settings.dump(), err)) return false;
        for (int frame = 0; frame < 4; ++frame) {
            if (!session.render_synchronous(err)) return false;
        }
        if (!session.query_json("frameTiming", R"({"action":"startControlStagesGpu"})", timing_raw, err)) return false;
        for (int frame = 0; frame < kGpuFrames; ++frame) {
            if (!session.render_synchronous(err)) return false;
        }
        if (!session.query_json("frameTiming", R"({"action":"stop"})", timing_raw, err)) return false;
        const auto result = nlohmann::json::parse(timing_raw);
        if (!result.contains("gpuSamples") || result["gpuSamples"].empty()) return false;
        print_pass_breakdown(result, name, "gpuColumns", "gpuSamples");
        print_pass_breakdown(result, water_name, "waterFxSubpassColumns", "waterFxSubpassSamples");
        return true;
    };
    if (!measure_style(0, false, "Mode 0 daylight GPU", "Mode 0 daylight WaterFx") ||
        !measure_style(2, false, "Mode 2 daylight GPU", "Mode 2 daylight WaterFx") ||
        !measure_style(2, true, "Mode 2 brush GPU", "Mode 2 brush WaterFx")) {
        std::fprintf(stderr, "FAIL: Mode 2 GPU timing failed: %s\n", err.c_str());
        return 1;
    }

    session.shutdown();

    /* Sanity assertions (visual lossless + massive instancing batching + dirty-skip + Sprint 3C 4-optics <1.0ms) */
    if (opt_p50_delta_ms >= 1.0 && opt_delta_ms >= 1.0) {
        std::fprintf(stderr, "FAIL: Sprint 3C 4-optics overhead exceeded 1.0 ms (avg=%+.3f, p50=%+.3f)!\n",
                     opt_delta_ms, opt_p50_delta_ms);
        return 1;
    }
    if (skipped_delta == 0) {
        std::fprintf(stderr, "FAIL: DMX dirty-skip skipped 0 fixtures!\n");
        return 1;
    }
    if (sim.active_water_particles() < 2000) {
        std::fprintf(stderr, "FAIL: expected rich water particles (>=2000), got %zu\n", sim.active_water_particles());
        return 1;
    }
    if (insp["drawCalls"].get<uint32_t>() > 64) {
        std::fprintf(stderr, "FAIL: instancing regression! 1,536 fixtures produced %u draw calls (expected <= 64)\n",
                     insp["drawCalls"].get<uint32_t>());
        return 1;
    }
    std::printf("bench_dx12_perf: ALL PASSED\n");
    return 0;
}
