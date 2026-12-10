#include "api/wire_bridge.hpp"

#include "api/engine_session.hpp"
#include "engine3d_generated.h"
#include "render/capture_export.hpp"
#include "scene/cpu_admission.hpp"

#include <nlohmann/json.hpp>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstring>
#include <string>
#include <vector>

namespace e3d::dx12 {
namespace {

namespace wire = wubaiji::engine3d::wire;

constexpr uint32_t kWireSchemaVersion = 3u;
constexpr size_t kMaxFlatBufferBytes = 64u * 1024u * 1024u;

const wire::WireEnvelope* verify_envelope(const uint8_t* bytes, size_t len, std::string& out_error) {
    if (!bytes || len < 8 || len > kMaxFlatBufferBytes) {
        out_error = "Invalid FlatBuffer length";
        return nullptr;
    }
    if (!wire::WireEnvelopeBufferHasIdentifier(bytes)) {
        out_error = "Missing WB3D FlatBuffer identifier";
        return nullptr;
    }
    flatbuffers::Verifier verifier(bytes, len, 64, 1000000);
    if (!wire::VerifyWireEnvelopeBuffer(verifier)) {
        out_error = "FlatBuffer structural verification failed";
        return nullptr;
    }
    const auto* env = wire::GetWireEnvelope(bytes);
    if (!env || env->schema_version() != kWireSchemaVersion) {
        out_error = "Unsupported WireEnvelope schema_version";
        return nullptr;
    }
    return env;
}

std::string fb_str(const flatbuffers::String* s) {
    return s ? std::string(s->c_str(), s->size()) : std::string{};
}

nlohmann::json vec3_to_json(const wire::Vec3f* v) {
    if (!v) return nlohmann::json::array({0.0f, 0.0f, 0.0f});
    return nlohmann::json::array({v->x(), v->y(), v->z()});
}

nlohmann::json vec2_to_json(const wire::Vec2f* v) {
    if (!v) return nlohmann::json::array({0.0f, 0.0f});
    return nlohmann::json::array({v->x(), v->y()});
}

nlohmann::json color_to_json(const wire::ColorRgb* c) {
    if (!c) return nlohmann::json::array({0.0f, 0.0f, 0.0f});
    return nlohmann::json::array({c->r(), c->g(), c->b()});
}

nlohmann::json camera_pose_to_json(const wire::CameraPose* pose) {
    nlohmann::json j = nlohmann::json::object();
    if (!pose) return j;
    if (const auto* t = pose->target()) j["target"] = vec3_to_json(t);
    j["distance"] = pose->distance();
    j["yaw_radians"] = pose->yaw();
    j["pitch_radians"] = pose->pitch();
    j["roll_radians"] = pose->roll();
    j["vertical_fov_radians"] = pose->fov_deg() * (kPi / 180.0f);
    j["ortho"] = pose->ortho();
    return j;
}

const char* camera_preset_name(wire::CameraPreset preset) {
    switch (preset) {
        case wire::CameraPreset::Top: return "top";
        case wire::CameraPreset::Front: return "front";
        case wire::CameraPreset::Right: return "right";
        case wire::CameraPreset::Back: return "back";
        case wire::CameraPreset::Left: return "left";
        case wire::CameraPreset::Bottom: return "bottom";
        case wire::CameraPreset::Isometric: return "iso";
        case wire::CameraPreset::StageHero: return "hero";
        case wire::CameraPreset::Perspective:
        default: return "perspective";
    }
}

const char* tool_mode_name(wire::ToolMode mode) {
    switch (mode) {
        case wire::ToolMode::Move: return "move";
        case wire::ToolMode::Rotate: return "rotate";
        case wire::ToolMode::Scale: return "scale";
        case wire::ToolMode::Place: return "place";
        case wire::ToolMode::CadBlueprint: return "cad";
        case wire::ToolMode::Select:
        default: return "select";
    }
}

const char* pivot_mode_name(wire::PivotMode mode) {
    switch (mode) {
        case wire::PivotMode::Individual: return "individual";
        case wire::PivotMode::Active: return "active";
        case wire::PivotMode::Cursor3D: return "cursor";
        case wire::PivotMode::Median:
        default: return "median";
    }
}

const char* selection_mode_name(wire::SelectionMode mode) {
    switch (mode) {
        case wire::SelectionMode::Circle: return "circle";
        case wire::SelectionMode::Lasso: return "lasso";
        case wire::SelectionMode::Marquee:
        default: return "marquee";
    }
}

const char* upscale_mode_wire_name(wire::UpscaleMode mode) {
    switch (mode) {
        case wire::UpscaleMode::AutoDrs: return "auto_drs";
        case wire::UpscaleMode::XeSS: return "quality";
        case wire::UpscaleMode::Fsr3: return "quality";
        case wire::UpscaleMode::Fsr1: return "fsr1";
        case wire::UpscaleMode::Native:
        default: return "native";
    }
}

const char* visual_media_role(wire::VisualMediaKind kind) {
    switch (kind) {
        case wire::VisualMediaKind::Model3D: return "model3d";
        case wire::VisualMediaKind::DroneSwarm: return "drone";
        case wire::VisualMediaKind::Firework: return "firework";
        case wire::VisualMediaKind::LaserPreview: return "laser";
        case wire::VisualMediaKind::VideoWaterscreen: return "video";
        case wire::VisualMediaKind::VirtualFillLight: return "fill_light";
        default: return "model3d";
    }
}

const char* offline_action_name(wire::OfflineAction action) {
    switch (action) {
        case wire::OfflineAction::Begin: return "begin";
        case wire::OfflineAction::Step: return "step";
        case wire::OfflineAction::Advance: return "advance";
        case wire::OfflineAction::Chunk: return "chunk";
        case wire::OfflineAction::Proof: return "proof";
        case wire::OfflineAction::Finish: return "finish";
        case wire::OfflineAction::Cancel: return "cancel";
        case wire::OfflineAction::Release: return "release";
        case wire::OfflineAction::Status:
        default: return "status";
    }
}

EnvironmentState env_state_from_fb(const wire::EnvironmentConfig* cfg) {
    EnvironmentState env;
    if (!cfg) return env;
    env.render_mode = static_cast<int>(cfg->visual_mode());
    env.soft_kuwahara = cfg->soft_kuwahara();
    env.hdr_preview = cfg->hdr_preview();
    env.solar_hour = cfg->solar_hour();
    env.day_length_seconds = cfg->day_length_seconds();
    env.azimuth_radians = cfg->azimuth_radians();
    env.sunlight_scale = cfg->sunlight_scale();
    if (const auto* wb = cfg->water_body_color()) {
        env.water_body_color = glm::vec3(wb->r(), wb->g(), wb->b());
    }
    env.cloud_cover = cfg->cloud_cover();
    env.fog_extinction = cfg->fog_extinction();
    env.rain_mm_h = cfg->rain_mm_h();
    if (const auto* wind = cfg->wind_xz()) {
        env.wind_xz = glm::vec2(wind->x(), wind->y());
    }
    env.snow_density = cfg->snow_density();
    env.wetness = cfg->wetness();
    env.gust_amplitude = cfg->gust_amplitude();
    env.gust_period_seconds = cfg->gust_period_seconds();
    env.atmosphere_enabled = cfg->atmosphere_enabled();
    env.rain_enabled = cfg->rain_enabled();
    env.water_y = cfg->water_y();
    env.contact_splash = cfg->contact_splash();
    env.wind_enabled = cfg->wind_enabled();
    env.water_enabled = cfg->water_enabled();
    env.reflection_enabled = cfg->reflection_enabled();
    env.rain_quality = cfg->rain_quality();
    env.clouds_enabled = cfg->clouds_enabled();
    env.device_overlay = cfg->device_overlay();
    if (const auto* art = cfg->art()) {
        env.art.sky = art->sky();
        env.art.weather = art->weather();
        env.art.ocean = art->ocean();
        env.art.cloud_coverage_bias = art->cloud_coverage_bias();
        env.art.cloud_altitude_km = art->cloud_altitude_km();
        env.art.wave_scale = art->wave_scale();
        env.art.aerial = art->aerial();
        env.art.aerial_distance_m = art->aerial_distance_m();
        env.art.stars = art->stars();
        env.art.aurora = art->aurora();
        env.art.moon = art->moon();
    }
    if (const auto* lp = cfg->lighting_policy()) {
        env.lighting_policy.enabled = lp->enabled();
        env.lighting_policy.integrated_lamps = lp->integrated_lamps();
        env.lighting_policy.lamp_intensity = lp->lamp_intensity();
        env.lighting_policy.range_m = lp->range_m();
        env.lighting_policy.inner_degrees = lp->inner_degrees();
        env.lighting_policy.outer_degrees = lp->outer_degrees();
        env.lighting_policy.source_radius_m = lp->source_radius_m();
        env.lighting_policy.source_response = lp->source_response();
        env.lighting_policy.volume_response = lp->volume_response();
        env.lighting_policy.night_lamp_only = lp->night_lamp_only();
    }
    if (const auto* keys = cfg->weather_keys()) {
        env.weather_keys.reserve(keys->size());
        for (const auto* k : *keys) {
            if (!k) continue;
            WeatherKey wk;
            wk.time_seconds = k->time_seconds();
            if (const auto* st = k->state()) {
                if (const auto* w = st->wind_m_s()) wk.state.wind_m_s = glm::vec3(w->x(), w->y(), w->z());
                wk.state.rain_mm_h = st->rain_mm_h();
                wk.state.wetness = st->wetness();
                wk.state.fog_extinction_per_m = st->fog_extinction_per_m();
                wk.state.cloud_cover = st->cloud_cover();
                wk.state.gust_amplitude_m_s = st->gust_amplitude_m_s();
            }
            env.weather_keys.push_back(wk);
        }
    }
    return env;
}

nlohmann::json env_config_to_json(const wire::EnvironmentConfig* cfg) {
    if (!cfg) return nlohmann::json::object();
    EnvironmentState st = env_state_from_fb(cfg);
    nlohmann::json j = st.to_json();
    j["render_mode"] = st.render_mode;
    j["soft_kuwahara"] = st.soft_kuwahara;
    if (const auto* wn = cfg->imported_water_normal()) {
        j["imported_water_normal"] = {
            {"path", fb_str(wn->path())},
            {"origin", vec2_to_json(wn->origin())},
            {"tangent_u", vec2_to_json(wn->tangent_u())},
            {"tangent_v", vec2_to_json(wn->tangent_v())},
            {"inverse_period", vec2_to_json(wn->inverse_period())},
            {"bump_scale", wn->bump_scale()},
        };
    }
    return j;
}

nlohmann::json quality_config_to_json(const wire::QualityConfig* q) {
    nlohmann::json j = nlohmann::json::object();
    if (!q) return j;
    j["upscaleMode"] = upscale_mode_wire_name(q->upscale_mode());
    j["sharpness"] = q->rcas_sharpness();
    j["renderScale"] = q->render_scale();
    j["frameGenEnabled"] = q->frame_gen_enabled();
    j["hdrDisplayEnabled"] = q->hdr_display_enabled();
    j["maxFps"] = q->max_fps();
    j["particleBudget"] = q->particle_budget();
    j["shadowQuality"] = q->shadow_quality();
    if (q->b390_profile_json() && q->b390_profile_json()->size() > 0) {
        try {
            const auto extra = nlohmann::json::parse(q->b390_profile_json()->c_str());
            if (extra.is_object()) j.update(extra);
        } catch (...) {
        }
    }
    return j;
}

nlohmann::json fixture_entry_to_json(const wire::FixtureRigEntry* f) {
    nlohmann::json j = nlohmann::json::object();
    if (!f) return j;
    if (f->spec_json() && f->spec_json()->size() > 0) {
        try {
            auto parsed = nlohmann::json::parse(f->spec_json()->c_str());
            if (parsed.is_object()) j = std::move(parsed);
        } catch (...) {
        }
    }
    j["id"] = fb_str(f->id());
    if (f->name()) j["name"] = fb_str(f->name());
    if (f->label()) j["label"] = fb_str(f->label());
    if (f->family()) j["family"] = fb_str(f->family());
    if (f->device_library_id()) j["device_library_id"] = fb_str(f->device_library_id());
    j["universe"] = f->universe();
    if (f->base_offset() >= 0) j["base_offset"] = f->base_offset();
    if (f->anchor()) j["anchor"] = vec3_to_json(f->anchor());
    if (f->rotation_deg()) j["rotation_deg"] = vec3_to_json(f->rotation_deg());
    if (f->light_mode()) j["light_mode"] = fb_str(f->light_mode());
    if (const auto* wi = f->water_input_ids(); wi && wi->size() > 0) {
        nlohmann::json arr = nlohmann::json::array();
        for (const auto* s : *wi) arr.push_back(fb_str(s));
        j["water_input_ids"] = std::move(arr);
    }
    j["pipe_loss"] = f->pipe_loss();
    j["check_valve_decay"] = f->check_valve_decay();
    j["alc_enabled"] = f->alc_enabled();
    if (f->alc_target_id()) j["alc_target_id"] = fb_str(f->alc_target_id());
    j["alc_gain"] = f->alc_gain();
    j["move_in_dry"] = f->move_in_dry();
    return j;
}

std::vector<uint8_t> decode_base64_str(std::string_view input) {
    static constexpr int8_t kTable[128] = {
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,
        -1,-1,-1,-1,-1,-1,-1,-1,-1,-1,-1,62,-1,-1,-1,63,
        52,53,54,55,56,57,58,59,60,61,-1,-1,-1,-1,-1,-1,
        -1, 0, 1, 2, 3, 4, 5, 6, 7, 8, 9,10,11,12,13,14,
        15,16,17,18,19,20,21,22,23,24,25,-1,-1,-1,-1,-1,
        -1,26,27,28,29,30,31,32,33,34,35,36,37,38,39,40,
        41,42,43,44,45,46,47,48,49,50,51,-1,-1,-1,-1,-1
    };
    std::vector<uint8_t> out;
    out.reserve((input.size() * 3) / 4);
    uint32_t val = 0;
    int valb = -8;
    for (unsigned char c : input) {
        if (c >= 128) continue;
        const int8_t d = kTable[c];
        if (d < 0) continue;
        val = (val << 6) | static_cast<uint32_t>(d);
        valb += 6;
        if (valb >= 0) {
            out.push_back(static_cast<uint8_t>((val >> valb) & 0xFFu));
            valb -= 8;
        }
    }
    return out;
}

void finish_reply_envelope(
    flatbuffers::FlatBufferBuilder& fbb,
    uint64_t query_id,
    bool ok,
    const std::string& error_message,
    wire::QueryReplyPayload payload_type,
    flatbuffers::Offset<void> payload_off,
    std::vector<uint8_t>& out_bytes) {
    const auto err_off = error_message.empty() ? flatbuffers::Offset<flatbuffers::String>(0)
                                               : fbb.CreateString(error_message);
    const auto reply = wire::CreateEngineQueryReply(fbb, query_id, ok, err_off, payload_type, payload_off);
    const auto env = wire::CreateWireEnvelope(fbb, kWireSchemaVersion, wire::WirePayload::EngineQueryReply, reply.Union());
    wire::FinishWireEnvelopeBuffer(fbb, env);
    out_bytes.assign(fbb.GetBufferPointer(), fbb.GetBufferPointer() + fbb.GetSize());
}

void finish_json_reply(
    uint64_t query_id,
    bool ok,
    const std::string& error_message,
    const std::string& json_utf8,
    std::vector<uint8_t>& out_bytes) {
    flatbuffers::FlatBufferBuilder fbb(json_utf8.size() + 128);
    const auto j_off = fbb.CreateString(json_utf8);
    const auto payload = wire::CreateReplyGenericJson(fbb, j_off);
    finish_reply_envelope(fbb, query_id, ok, error_message,
                          wire::QueryReplyPayload::ReplyGenericJson, payload.Union(), out_bytes);
}

flatbuffers::Offset<wire::CameraPose> build_camera_pose_fb(
    flatbuffers::FlatBufferBuilder& fbb, const nlohmann::json& cam) {
    wire::Vec3f eye(0.0f, 0.0f, 0.0f);
    wire::Vec3f target(0.0f, 0.0f, 0.0f);
    wire::Vec3f up(0.0f, 1.0f, 0.0f);
    if (cam.contains("target") && cam["target"].is_array() && cam["target"].size() >= 3) {
        target = wire::Vec3f(cam["target"][0].get<float>(), cam["target"][1].get<float>(), cam["target"][2].get<float>());
    }
    const float dist = cam.value("distance", 24.0f);
    const float yaw = cam.value("yaw_radians", 0.0f);
    const float pitch = cam.value("pitch_radians", 0.12f);
    const float roll = cam.value("roll_radians", 0.0f);
    const float fov_deg = cam.value("vertical_fov_radians", 0.785398f) * (180.0f / kPi);
    const bool ortho = cam.value("ortho", false);
    const float cp = std::cos(pitch);
    eye = wire::Vec3f(
        target.x() + dist * cp * std::sin(yaw),
        target.y() + dist * std::sin(pitch),
        target.z() + dist * cp * std::cos(yaw));
    return wire::CreateCameraPose(fbb, &eye, &target, &up, fov_deg, yaw, pitch, roll, dist, ortho);
}

wire::CameraPreset parse_camera_preset_str(const std::string& s) {
    if (s == "top" || s == "+Y") return wire::CameraPreset::Top;
    if (s == "bottom" || s == "-Y") return wire::CameraPreset::Bottom;
    if (s == "front" || s == "+Z") return wire::CameraPreset::Front;
    if (s == "back" || s == "-Z") return wire::CameraPreset::Back;
    if (s == "right" || s == "+X") return wire::CameraPreset::Right;
    if (s == "left" || s == "-X") return wire::CameraPreset::Left;
    if (s == "iso" || s == "isometric") return wire::CameraPreset::Isometric;
    if (s == "hero") return wire::CameraPreset::StageHero;
    return wire::CameraPreset::Perspective;
}

wire::ToolMode parse_tool_mode_str(const std::string& s) {
    if (s == "move") return wire::ToolMode::Move;
    if (s == "rotate") return wire::ToolMode::Rotate;
    if (s == "scale") return wire::ToolMode::Scale;
    if (s == "place") return wire::ToolMode::Place;
    if (s == "cad" || s == "cad_blueprint") return wire::ToolMode::CadBlueprint;
    return wire::ToolMode::Select;
}

wire::PivotMode parse_pivot_mode_str(const std::string& s) {
    if (s == "individual") return wire::PivotMode::Individual;
    if (s == "active") return wire::PivotMode::Active;
    if (s == "cursor") return wire::PivotMode::Cursor3D;
    return wire::PivotMode::Median;
}

wire::SelectionMode parse_selection_mode_str(const std::string& s) {
    if (s == "circle") return wire::SelectionMode::Circle;
    if (s == "lasso") return wire::SelectionMode::Lasso;
    return wire::SelectionMode::Marquee;
}

} // namespace

WubaijiDx12Status dispatch_command_fb(
    EngineSession& session,
    const uint8_t* fb_bytes,
    size_t fb_len,
    std::string& out_error) {
    const auto* env = verify_envelope(fb_bytes, fb_len, out_error);
    if (!env) return WUBAIJI_DX12_ERR_INVALID_FLATBUFFER;
    if (env->payload_type() != wire::WirePayload::EngineCommand) {
        out_error = "Expected WirePayload::EngineCommand";
        return WUBAIJI_DX12_ERR_INVALID_FLATBUFFER;
    }
    const auto* cmd = env->payload_as_EngineCommand();
    if (!cmd) {
        out_error = "Null EngineCommand payload";
        return WUBAIJI_DX12_ERR_INVALID_FLATBUFFER;
    }

    auto invoke = [&](const char* method, const nlohmann::json& arg) -> WubaijiDx12Status {
        return session.invoke_json(method, arg.dump(), out_error) ? WUBAIJI_DX12_OK : WUBAIJI_DX12_ERR_STATE;
    };

    switch (cmd->payload_type()) {
        case wire::CommandPayload::CmdConfigureScene: {
            const auto* c = cmd->payload_as_CmdConfigureScene();
            nlohmann::json fixtures = nlohmann::json::array();
            if (const auto* fvec = c->fixtures()) {
                for (const auto* f : *fvec) fixtures.push_back(fixture_entry_to_json(f));
            }
            nlohmann::json domain = nlohmann::json::array();
            if (const auto* dvec = c->domain_universes()) {
                for (uint32_t u : *dvec) domain.push_back(u);
            }
            nlohmann::json rig{{"fixtures", std::move(fixtures)}};
            if (c->rig_models_json() && c->rig_models_json()->size() > 0) {
                try {
                    rig["models"] = nlohmann::json::parse(c->rig_models_json()->c_str());
                } catch (...) {
                    out_error = "Invalid rig_models_json in CmdConfigureScene";
                    return WUBAIJI_DX12_ERR_INVALID_ARG;
                }
            }
            nlohmann::json arg{
                {"token", fb_str(c->token())},
                {"rig", std::move(rig)},
                {"domain", std::move(domain)},
                {"orderedControlV1", c->ordered_control_delivery()},
            };
            if (c->camera()) arg["camera"] = camera_pose_to_json(c->camera());
            if (c->environment()) arg["environment"] = env_config_to_json(c->environment());
            auto st = invoke("configure", arg);
            if (st != WUBAIJI_DX12_OK) return st;
            if (c->environment()) {
                st = invoke("setEnvironment", env_config_to_json(c->environment()));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->quality()) {
                st = invoke("quality", quality_config_to_json(c->quality()));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->limit_width() > 0 || c->limit_height() > 0 || c->limit_fps() > 0) {
                nlohmann::json lim = nlohmann::json::object();
                if (c->limit_width() > 0) lim["width"] = c->limit_width();
                if (c->limit_height() > 0) lim["height"] = c->limit_height();
                if (c->limit_fps() > 0) lim["fps"] = c->limit_fps();
                st = invoke("setLimits", lim);
                if (st != WUBAIJI_DX12_OK) return st;
            }
            return invoke("setShowIdle", nlohmann::json(c->show_idle()));
        }

        case wire::CommandPayload::CmdUpsertFixture: {
            const auto* c = cmd->payload_as_CmdUpsertFixture();
            return invoke("upsertFixture", fixture_entry_to_json(c->fixture()));
        }

        case wire::CommandPayload::CmdMoveFixtures: {
            const auto* c = cmd->payload_as_CmdMoveFixtures();
            nlohmann::json rows = nlohmann::json::array();
            if (const auto* uvec = c->updates()) {
                for (const auto* u : *uvec) {
                    if (!u) continue;
                    rows.push_back({
                        {"id", fb_str(u->fixture_id())},
                        {"anchor", vec3_to_json(u->position())},
                        {"rotation_deg", vec3_to_json(u->rotation_deg())},
                        {"scale", u->scale()},
                    });
                }
            }
            return invoke("moveFixtures", rows);
        }

        case wire::CommandPayload::CmdSetSelection: {
            const auto* c = cmd->payload_as_CmdSetSelection();
            nlohmann::json ids = nlohmann::json::array();
            if (const auto* fids = c->fixture_ids()) {
                for (const auto* s : *fids) ids.push_back(fb_str(s));
            }
            auto st = invoke("setSelection", ids);
            if (st != WUBAIJI_DX12_OK) return st;
            st = invoke("setSelectionMode", nlohmann::json(selection_mode_name(c->selection_mode())));
            if (st != WUBAIJI_DX12_OK) return st;
            if (const auto* vo = c->visual_object()) {
                st = invoke("setSelectedVisualObject", {
                    {"role", fb_str(vo->role()).empty() ? visual_media_role(vo->kind()) : fb_str(vo->role())},
                    {"id", fb_str(vo->id())},
                });
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_isolate_flag()) {
                return invoke("toggleIsolateSelected", nlohmann::json(c->isolate_selected()));
            }
            return WUBAIJI_DX12_OK;
        }

        case wire::CommandPayload::CmdBoxSelect: {
            const auto* c = cmd->payload_as_CmdBoxSelect();
            return invoke("boxSelect", {{"x0", c->x0()}, {"y0", c->y0()}, {"x1", c->x1()}, {"y1", c->y1()}, {"modifiers", c->modifiers()}});
        }

        case wire::CommandPayload::CmdSetCamera: {
            const auto* c = cmd->payload_as_CmdSetCamera();
            if (c->pose()) {
                auto st = invoke("setCamera", camera_pose_to_json(c->pose()));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_preset()) {
                auto st = invoke("setCameraPreset", nlohmann::json(camera_preset_name(c->preset())));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->frame_all()) {
                auto st = invoke("frameAll", nlohmann::json(true));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->frame_selection()) {
                auto st = invoke("focusSelection", nlohmann::json(true));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->frame_model_id() && c->frame_model_id()->size() > 0) {
                auto st = invoke("frameModel", nlohmann::json(fb_str(c->frame_model_id())));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (const auto* bms = c->bookmarks(); bms && bms->size() > 0) {
                nlohmann::json bm_obj = nlohmann::json::object();
                for (const auto* bm : *bms) {
                    if (bm && bm->key() && bm->pose()) {
                        bm_obj[fb_str(bm->key())] = camera_pose_to_json(bm->pose());
                    }
                }
                auto st = invoke("setBookmarks", bm_obj);
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->store_bookmark_key() && c->store_bookmark_key()->size() > 0) {
                auto st = invoke("storeBookmark", nlohmann::json(fb_str(c->store_bookmark_key())));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->recall_bookmark_key() && c->recall_bookmark_key()->size() > 0) {
                auto st = invoke("recallBookmark", nlohmann::json(fb_str(c->recall_bookmark_key())));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->toggle_ortho()) {
                auto st = invoke("toggleOrtho", nlohmann::json(true));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->set_lock_to_view()) {
                auto st = invoke("setLockCameraToView", nlohmann::json(c->lock_to_view()));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->toggle_export_camera_view()) {
                auto st = invoke("toggleExportCameraView", nlohmann::json(true));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->set_walk_fly()) {
                auto st = invoke("setWalkFly", nlohmann::json(c->walk_fly()));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->set_underwater_inspect()) {
                auto st = invoke("setUnderwaterInspect", nlohmann::json(c->underwater_inspect()));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            return WUBAIJI_DX12_OK;
        }

        case wire::CommandPayload::CmdSetEnvironment: {
            const auto* c = cmd->payload_as_CmdSetEnvironment();
            const auto* env_cfg = c->environment();
            if (!env_cfg) {
                out_error = "CmdSetEnvironment missing environment table";
                return WUBAIJI_DX12_ERR_INVALID_ARG;
            }
            auto st = invoke("setEnvironment", env_config_to_json(env_cfg));
            if (st != WUBAIJI_DX12_OK) return st;
            nlohmann::json mode_arg{
                {"mode", static_cast<int>(env_cfg->visual_mode())},
                {"soft_kuwahara", env_cfg->soft_kuwahara()},
                {"instant", c->mode_transition_instant()},
            };
            if (c->mode_transition_override() >= 0.0f) {
                mode_arg["transition_t"] = c->mode_transition_override();
            }
            return invoke("setRenderMode", mode_arg);
        }

        case wire::CommandPayload::CmdSetQuality: {
            const auto* c = cmd->payload_as_CmdSetQuality();
            auto st = invoke("quality", quality_config_to_json(c->quality()));
            if (st != WUBAIJI_DX12_OK) return st;
            if (c->quality() && c->quality()->hdr_display_enabled()) {
                st = invoke("setHdrDisplay", {{"hdr_enabled", true}});
                if (st != WUBAIJI_DX12_OK) return st;
            }
            return WUBAIJI_DX12_OK;
        }

        case wire::CommandPayload::CmdSetViewportTools: {
            const auto* c = cmd->payload_as_CmdSetViewportTools();
            if (c->has_tool()) {
                if (c->tool() == wire::ToolMode::CadBlueprint) {
                    auto st = invoke("setViewMode", nlohmann::json("cad_blueprint"));
                    if (st != WUBAIJI_DX12_OK) return st;
                } else {
                    auto st = invoke("setTool", nlohmann::json(tool_mode_name(c->tool())));
                    if (st != WUBAIJI_DX12_OK) return st;
                }
            }
            if (c->cancel_tool()) {
                auto st = invoke("cancelTool", nlohmann::json(true));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_transform_space()) {
                auto st = invoke("setTransformSpace", nlohmann::json(c->transform_space() == wire::TransformSpace::Local ? "local" : "world"));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_pivot_mode()) {
                auto st = invoke("setPivotMode", nlohmann::json(pivot_mode_name(c->pivot_mode())));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_cad_precision()) {
                auto st = invoke("setCadPrecision", nlohmann::json(c->cad_precision_m()));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_overlays_mask()) {
                const uint32_t m = c->overlays_mask();
                auto st = invoke("setViewportOverlays", {
                    {"show_overlays", (m & 1u) != 0},
                    {"show_grid", (m & 2u) != 0},
                    {"show_gizmos", (m & 4u) != 0},
                    {"show_guides", (m & 8u) != 0},
                });
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_category_visibility_mask()) {
                const uint32_t m = c->category_visibility_mask();
                auto st = invoke("setCategoryVisibility", {
                    {"lights", (m & 1u) != 0},
                    {"water", (m & 2u) != 0},
                    {"models", (m & 4u) != 0},
                    {"visuals", (m & 8u) != 0},
                });
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (const auto* sf = c->safe_frame()) {
                auto st = invoke("setExportSafeFrame", {
                    {"enabled", sf->enabled()},
                    {"aspect_ratio", sf->aspect_ratio()},
                    {"opacity", sf->opacity()},
                });
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_show_idle()) {
                auto st = invoke("setShowIdle", nlohmann::json(c->show_idle()));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_names_visible()) {
                auto st = invoke("setNames", nlohmann::json(c->names_visible()));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->clear_hover_preview()) {
                auto st = invoke("clearHoverPreview", nlohmann::json(true));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_live_mode()) {
                auto st = invoke("setMode", nlohmann::json(c->live_mode() ? "live" : "edit"));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            return WUBAIJI_DX12_OK;
        }

        case wire::CommandPayload::CmdSetSceneAssets: {
            const auto* c = cmd->payload_as_CmdSetSceneAssets();
            if (c->has_assets()) {
                nlohmann::json rows = nlohmann::json::array();
                if (const auto* avec = c->assets()) {
                    for (const auto* a : *avec) {
                        if (!a) continue;
                        rows.push_back({
                            {"id", fb_str(a->id())},
                            {"name", fb_str(a->name())},
                            {"url", fb_str(a->asset_path())},
                            {"position", vec3_to_json(a->position())},
                            {"rotation_deg", vec3_to_json(a->rotation_deg())},
                            {"scale", vec3_to_json(a->scale())},
                            {"visible", a->visible()},
                            {"locked", a->locked()},
                        });
                    }
                }
                auto st = invoke("setSceneAssets", rows);
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_virtual_fills()) {
                nlohmann::json pts = nlohmann::json::array();
                if (const auto* pvec = c->virtual_fill_points()) {
                    for (const auto* p : *pvec) {
                        if (!p) continue;
                        pts.push_back({
                            {"id", fb_str(p->id())},
                            {"position", vec3_to_json(p->position())},
                            {"color", color_to_json(p->color())},
                            {"intensity", p->intensity()},
                            {"range_m", p->range_m()},
                            {"enabled", p->enabled()},
                        });
                    }
                }
                auto st = invoke("setVirtualFillPoints", pts);
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->point_layout_json() && c->point_layout_json()->size() > 0) {
                auto st = session.invoke_json("setPointLayoutModels", fb_str(c->point_layout_json()), out_error)
                              ? WUBAIJI_DX12_OK : WUBAIJI_DX12_ERR_STATE;
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->library_ghost_op() == 1 && c->library_ghost_payload_json()) {
                return session.invoke_json("libraryGhostPrepare", fb_str(c->library_ghost_payload_json()), out_error)
                           ? WUBAIJI_DX12_OK : WUBAIJI_DX12_ERR_STATE;
            }
            if (c->library_ghost_op() == 2 && c->library_ghost_xy()) {
                return invoke("libraryGhostMove", {{"x", c->library_ghost_xy()->x()}, {"y", c->library_ghost_xy()->y()}});
            }
            if (c->library_ghost_op() == 3) {
                return invoke("libraryGhostClear", nlohmann::json(true));
            }
            return WUBAIJI_DX12_OK;
        }

        case wire::CommandPayload::CmdSetVisualMedia: {
            const auto* c = cmd->payload_as_CmdSetVisualMedia();
            if (c->has_objects()) {
                nlohmann::json objs = nlohmann::json::array();
                if (const auto* ovec = c->objects()) {
                    for (const auto* o : *ovec) {
                        if (!o || !o->ref()) continue;
                        nlohmann::json item = nlohmann::json::object();
                        if (o->params_json() && o->params_json()->size() > 0) {
                            try {
                                auto parsed = nlohmann::json::parse(o->params_json()->c_str());
                                if (parsed.is_object()) item = std::move(parsed);
                            } catch (...) {
                            }
                        }
                        item["role"] = fb_str(o->ref()->role()).empty()
                                           ? visual_media_role(o->ref()->kind())
                                           : fb_str(o->ref()->role());
                        item["id"] = fb_str(o->ref()->id());
                        item["name"] = fb_str(o->name());
                        item["source_path"] = fb_str(o->source_path());
                        item["position"] = vec3_to_json(o->position());
                        item["rotation_deg"] = vec3_to_json(o->rotation_deg());
                        item["scale"] = vec3_to_json(o->scale());
                        item["visible"] = o->visible();
                        item["water_reflection_enabled"] = o->water_reflection_enabled();
                        objs.push_back(std::move(item));
                    }
                }
                auto st = invoke("setVisualObjects", {{"objects", std::move(objs)}});
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_programme_visual_sources() && c->programme_visual_sources_json()) {
                auto st = session.invoke_json("setProgrammeVisualSources", fb_str(c->programme_visual_sources_json()), out_error)
                              ? WUBAIJI_DX12_OK : WUBAIJI_DX12_ERR_STATE;
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->laser_test_pattern() >= 0) {
                auto st = invoke("setLaserTestPattern", nlohmann::json(c->laser_test_pattern()));
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->trigger_firework_id() && c->trigger_firework_id()->size() > 0) {
                return invoke("triggerFireworkPreview", {
                    {"id", fb_str(c->trigger_firework_id())},
                    {"origin", vec3_to_json(c->trigger_firework_origin())},
                    {"dir", vec3_to_json(c->trigger_firework_dir())},
                    {"color", color_to_json(c->trigger_firework_color())},
                    {"apex_m", c->trigger_firework_apex_m()},
                });
            }
            return WUBAIJI_DX12_OK;
        }

        case wire::CommandPayload::CmdSetSpatialOverlays: {
            const auto* c = cmd->payload_as_CmdSetSpatialOverlays();
            if (c->has_rails()) {
                nlohmann::json rails = nlohmann::json::array();
                if (const auto* rvec = c->rails()) {
                    for (const auto* r : *rvec) {
                        if (!r) continue;
                        nlohmann::json pts = nlohmann::json::array();
                        if (const auto* pvec = r->points()) {
                            for (const auto* pt : *pvec) pts.push_back({pt->x(), pt->y(), pt->z()});
                        }
                        nlohmann::json col = {1.0f, 1.0f, 1.0f, 1.0f};
                        if (const auto* rc = r->color()) col = {rc->x(), rc->y(), rc->z(), rc->w()};
                        rails.push_back({
                            {"id", fb_str(r->id())},
                            {"points", std::move(pts)},
                            {"color", std::move(col)},
                            {"width_m", r->width_m()},
                            {"dashed", r->dashed()},
                        });
                    }
                }
                auto st = invoke("setSpatialRails", {{"rails", std::move(rails)}});
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_ghosts()) {
                nlohmann::json ghosts = nlohmann::json::array();
                if (const auto* gvec = c->ghosts()) {
                    for (const auto* g : *gvec) {
                        if (!g) continue;
                        nlohmann::json col = {0.4f, 0.8f, 1.0f, 0.5f};
                        if (const auto* gc = g->color()) col = {gc->x(), gc->y(), gc->z(), gc->w()};
                        ghosts.push_back({
                            {"fixture_id", fb_str(g->fixture_id())},
                            {"position", vec3_to_json(g->position())},
                            {"yaw_rad", g->yaw_rad()},
                            {"color", std::move(col)},
                        });
                    }
                }
                auto st = invoke("setSpatialGhosts", {{"ghosts", std::move(ghosts)}});
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->topview_guides_json() && c->topview_guides_json()->size() > 0) {
                auto st = session.invoke_json("setTopViewGuides", fb_str(c->topview_guides_json()), out_error)
                              ? WUBAIJI_DX12_OK : WUBAIJI_DX12_ERR_STATE;
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->curve_guides_json() && c->curve_guides_json()->size() > 0) {
                auto st = session.invoke_json("setCurveGuides", fb_str(c->curve_guides_json()), out_error)
                              ? WUBAIJI_DX12_OK : WUBAIJI_DX12_ERR_STATE;
                if (st != WUBAIJI_DX12_OK) return st;
            }
            if (c->has_live_imag_camera()) {
                nlohmann::json arg{{"enabled", c->live_imag_enabled()}};
                if (c->live_imag_camera()) arg["camera"] = camera_pose_to_json(c->live_imag_camera());
                return invoke("setLiveImagCamera", arg);
            }
            return WUBAIJI_DX12_OK;
        }

        case wire::CommandPayload::CmdOfflineVideoControl: {
            const auto* c = cmd->payload_as_CmdOfflineVideoControl();
            nlohmann::json opts{
                {"jobId", fb_str(c->job_id())},
                {"width", c->width()},
                {"height", c->height()},
                {"fps", c->fps()},
                {"hdr", c->hdr()},
                {"nativeInterpolation", !c->freeze_xess_fg()},
                {"hdrPolicy", {{"hdr", c->hdr()}, {"white", c->hdr_white_nits()}, {"peak", c->hdr_peak_nits()}}},
                {"seconds", c->show_seconds()},
                {"showSeconds", c->authored_seconds()},
                {"frame", c->frame_index()},
                {"render", c->action() == wire::OfflineAction::Step},
            };
            std::string dummy_out;
            return session.query_json("offlineVideo",
                                      nlohmann::json::array({offline_action_name(c->action()), opts}).dump(),
                                      dummy_out, out_error)
                       ? WUBAIJI_DX12_OK : WUBAIJI_DX12_ERR_STATE;
        }

        case wire::CommandPayload::CmdRecordingControl: {
            const auto* c = cmd->payload_as_CmdRecordingControl();
            return invoke(c->start() ? "startRecording" : "stopRecording", nlohmann::json(fb_str(c->record_id())));
        }

        default:
            out_error = "Unsupported CommandPayload union variant";
            return WUBAIJI_DX12_ERR_NOT_SUPPORTED;
    }
}

WubaijiDx12Status execute_query_fb(
    EngineSession* session,
    const uint8_t* req_fb_bytes,
    size_t req_fb_len,
    std::vector<uint8_t>& out_reply_fb,
    std::string& out_error) {
    const auto* env = verify_envelope(req_fb_bytes, req_fb_len, out_error);
    if (!env) return WUBAIJI_DX12_ERR_INVALID_FLATBUFFER;
    if (env->payload_type() != wire::WirePayload::EngineQuery) {
        out_error = "Expected WirePayload::EngineQuery";
        return WUBAIJI_DX12_ERR_INVALID_FLATBUFFER;
    }
    const auto* q = env->payload_as_EngineQuery();
    if (!q) {
        out_error = "Null EngineQuery payload";
        return WUBAIJI_DX12_ERR_INVALID_FLATBUFFER;
    }
    const uint64_t qid = q->query_id();

    // Pure-CPU stateless queries (valid even when session == nullptr, replacing legacy engine3d.dll CPU validators)
    if (q->payload_type() == wire::QueryPayload::QueryWorkspaceDefaults) {
        finish_json_reply(qid, true, "", native_workspace_defaults_json().dump(), out_reply_fb);
        return WUBAIJI_DX12_OK;
    }

    if (q->payload_type() == wire::QueryPayload::QueryValidateAdmission) {
        const auto* req = q->payload_as_QueryValidateAdmission();
        const std::string section = fb_str(req->section());
        EnvironmentState env_st;
        const EnvironmentState* env_ptr = nullptr;
        if (req->environment()) {
            env_st = env_state_from_fb(req->environment());
            env_ptr = &env_st;
        }
        nlohmann::json fixtures = nlohmann::json::array();
        if (const auto* fvec = req->fixtures()) {
            for (const auto* f : *fvec) fixtures.push_back(fixture_entry_to_json(f));
        }
        std::vector<uint32_t> domain;
        if (const auto* dvec = req->domain_universes()) {
            domain.assign(dvec->begin(), dvec->end());
        }
        SimulationAdmissionSettings sim{
            req->packet_capacity(), req->fixed_step_seconds(), req->maximum_ports()
        };
        nlohmann::json extra_json = nlohmann::json::object();
        if (req->payload_json() && req->payload_json()->size() > 0) {
            try {
                extra_json = nlohmann::json::parse(req->payload_json()->c_str());
            } catch (const std::exception& ex) {
                finish_json_reply(qid, false, std::string("Invalid payload_json: ") + ex.what(), "{}", out_reply_fb);
                return WUBAIJI_DX12_OK;
            }
        }
        const auto res = admit_cpu_section(section, env_ptr, fixtures, domain, sim, extra_json);
        finish_json_reply(qid, res.ok, res.error, res.summary.is_null() ? "{}" : res.summary.dump(), out_reply_fb);
        return WUBAIJI_DX12_OK;
    }

    if (q->payload_type() == wire::QueryPayload::QueryDeviceLibraryCatalog) {
        const auto* req = q->payload_as_QueryDeviceLibraryCatalog();
        const std::string root = session ? session->resource_root() : std::string{};
        nlohmann::json cat;
        std::string err;
        const bool ok = load_device_library_catalog(root, fb_str(req->family_filter()), cat, err);
        finish_json_reply(qid, ok, err, cat.dump(), out_reply_fb);
        return WUBAIJI_DX12_OK;
    }

    if (!session) {
        out_error = "Live session required for GPU/viewport query";
        return WUBAIJI_DX12_ERR_INVALID_ARG;
    }

    std::string raw_json;
    auto run_json_query = [&](const char* method, const std::string& args = "") -> bool {
        return session->query_json(method, args, raw_json, out_error);
    };

    switch (q->payload_type()) {
        case wire::QueryPayload::QueryInspect:
            if (!run_json_query("inspect")) return WUBAIJI_DX12_ERR_STATE;
            finish_json_reply(qid, true, "", raw_json, out_reply_fb);
            return WUBAIJI_DX12_OK;

        case wire::QueryPayload::QueryCapabilities:
            if (!run_json_query("inspect")) return WUBAIJI_DX12_ERR_STATE;
            finish_json_reply(qid, true, "", raw_json, out_reply_fb);
            return WUBAIJI_DX12_OK;

        case wire::QueryPayload::QueryGpuHardware: {
            if (!run_json_query("gpuHardware")) return WUBAIJI_DX12_ERR_STATE;
            const auto j = nlohmann::json::parse(raw_json);
            std::string insp_raw;
            std::string ign_err;
            nlohmann::json insp = nlohmann::json::object();
            if (session->query_json("inspect", "", insp_raw, ign_err)) {
                try { insp = nlohmann::json::parse(insp_raw); } catch (...) {}
            }
            flatbuffers::FlatBufferBuilder fbb(256);
            const auto adapter_off = fbb.CreateString(j.value("renderer", std::string{}));
            const bool is_warp = j.value("renderer", std::string{}).find("Basic Render Driver") != std::string::npos;
            const bool hdr_cap = insp.contains("hdr") && insp["hdr"].is_object() && insp["hdr"].value("supported", false);
            const bool xess_ok = insp.value("xessDllFound", false);
            const bool xess_fg_ok = insp.value("xessFgDllFound", false);
            const bool fsr3_ok = insp.contains("b390_framegen") && insp["b390_framegen"].is_object() &&
                                 insp["b390_framegen"].value("fsr3_fg_loaded", false);
            const auto hw = wire::CreateReplyGpuHardware(
                fbb, adapter_off, j.value("vendorId", 0u), j.value("deviceId", 0u), 0ull,
                is_warp, hdr_cap, xess_ok, xess_fg_ok, fsr3_ok);
            finish_reply_envelope(fbb, qid, true, "", wire::QueryReplyPayload::ReplyGpuHardware, hw.Union(), out_reply_fb);
            return WUBAIJI_DX12_OK;
        }

        case wire::QueryPayload::QueryCameraState: {
            if (!run_json_query("cameraState")) return WUBAIJI_DX12_ERR_STATE;
            const auto cam = nlohmann::json::parse(raw_json);
            std::string moving_raw, ign_err;
            bool moving = false;
            if (session->query_json("moving", "", moving_raw, ign_err)) {
                moving = (moving_raw == "true");
            }
            flatbuffers::FlatBufferBuilder fbb(256);
            const auto pose_off = build_camera_pose_fb(fbb, cam);
            const auto reply = wire::CreateReplyCameraState(fbb, pose_off, moving, false, false);
            finish_reply_envelope(fbb, qid, true, "", wire::QueryReplyPayload::ReplyCameraState, reply.Union(), out_reply_fb);
            return WUBAIJI_DX12_OK;
        }

        case wire::QueryPayload::QueryViewStateSnapshot:
            if (!run_json_query("viewStateSnapshot")) return WUBAIJI_DX12_ERR_STATE;
            finish_json_reply(qid, true, "", raw_json, out_reply_fb);
            return WUBAIJI_DX12_OK;

        case wire::QueryPayload::QuerySelectionHandle: {
            if (!run_json_query("selectionHandlePos")) return WUBAIJI_DX12_ERR_STATE;
            const auto j = nlohmann::json::parse(raw_json);
            flatbuffers::FlatBufferBuilder fbb(128);
            const wire::Vec2f xy(j.value("x", 0.0f), j.value("y", 0.0f));
            const auto reply = wire::CreateReplySelectionHandle(fbb, j.value("visible", false), &xy);
            finish_reply_envelope(fbb, qid, true, "", wire::QueryReplyPayload::ReplySelectionHandle, reply.Union(), out_reply_fb);
            return WUBAIJI_DX12_OK;
        }

        case wire::QueryPayload::QueryOrderedControlStatus:
            if (!run_json_query("orderedControlDelivery")) return WUBAIJI_DX12_ERR_STATE;
            finish_json_reply(qid, true, "", raw_json, out_reply_fb);
            return WUBAIJI_DX12_OK;

        case wire::QueryPayload::QueryProgrammeVisualStatus:
            if (!run_json_query("programmeVisualSourcesStatus")) return WUBAIJI_DX12_ERR_STATE;
            finish_json_reply(qid, true, "", raw_json, out_reply_fb);
            return WUBAIJI_DX12_OK;

        case wire::QueryPayload::QueryOfflineVideoStatus:
            if (!run_json_query("offlineVideo", R"(["status",{}])")) return WUBAIJI_DX12_ERR_STATE;
            finish_json_reply(qid, true, "", raw_json, out_reply_fb);
            return WUBAIJI_DX12_OK;

        case wire::QueryPayload::QueryFixtureNamesOverlay:
            if (!run_json_query("fixtureNamesOverlay")) return WUBAIJI_DX12_ERR_STATE;
            finish_json_reply(qid, true, "", raw_json, out_reply_fb);
            return WUBAIJI_DX12_OK;

        case wire::QueryPayload::QueryHitTest: {
            const auto* req = q->payload_as_QueryHitTest();
            const nlohmann::json arg{{"x", req->x()}, {"y", req->y()}, {"includeAsset", req->include_asset()}};
            if (!run_json_query("hitTest", arg.dump())) return WUBAIJI_DX12_ERR_STATE;
            const auto j = nlohmann::json::parse(raw_json);
            flatbuffers::FlatBufferBuilder fbb(256);
            const bool hit = j.is_object() && (!j.value("fixtureId", std::string{}).empty() ||
                                               !j.value("assetId", std::string{}).empty() ||
                                               j.value("hit", false));
            const auto fix_off = fbb.CreateString(j.is_object() ? j.value("fixtureId", std::string{}) : std::string{});
            const auto ast_off = fbb.CreateString(j.is_object() ? j.value("assetId", std::string{}) : std::string{});
            wire::Vec3f wp(0.0f, 0.0f, 0.0f);
            if (j.is_object() && j.contains("point") && j["point"].is_array() && j["point"].size() >= 3) {
                wp = wire::Vec3f(j["point"][0].get<float>(), j["point"][1].get<float>(), j["point"][2].get<float>());
            }
            const auto reply = wire::CreateReplyHitTest(
                fbb, hit, fix_off, ast_off, 0, &wp, j.is_object() ? j.value("distance", 0.0f) : 0.0f);
            finish_reply_envelope(fbb, qid, true, "", wire::QueryReplyPayload::ReplyHitTest, reply.Union(), out_reply_fb);
            return WUBAIJI_DX12_OK;
        }

        case wire::QueryPayload::QueryScenePoint: {
            const auto* req = q->payload_as_QueryScenePoint();
            const nlohmann::json arg = nlohmann::json::array({req->x(), req->y()});
            if (!run_json_query("scenePoint", arg.dump())) return WUBAIJI_DX12_ERR_STATE;
            const auto j = nlohmann::json::parse(raw_json);
            flatbuffers::FlatBufferBuilder fbb(128);
            const bool valid = j.is_array() && j.size() >= 3;
            const wire::Vec3f pt = valid ? wire::Vec3f(j[0].get<float>(), j[1].get<float>(), j[2].get<float>())
                                         : wire::Vec3f(0.0f, 0.0f, 0.0f);
            const auto reply = wire::CreateReplyScenePoint(fbb, valid, &pt);
            finish_reply_envelope(fbb, qid, true, "", wire::QueryReplyPayload::ReplyScenePoint, reply.Union(), out_reply_fb);
            return WUBAIJI_DX12_OK;
        }

        case wire::QueryPayload::QueryFrameTiming: {
            const auto* req = q->payload_as_QueryFrameTiming();
            const nlohmann::json arg{{"action", req->reset() ? "reset" : "read"}};
            if (!run_json_query("frameTiming", arg.dump())) return WUBAIJI_DX12_ERR_STATE;
            finish_json_reply(qid, true, "", raw_json, out_reply_fb);
            return WUBAIJI_DX12_OK;
        }

        case wire::QueryPayload::QueryDisplayFrameStatistics:
            if (!run_json_query("displayFrameStatistics")) return WUBAIJI_DX12_ERR_STATE;
            finish_json_reply(qid, true, "", raw_json, out_reply_fb);
            return WUBAIJI_DX12_OK;

        case wire::QueryPayload::QueryControlPresentReceipts: {
            const auto* req = q->payload_as_QueryControlPresentReceipts();
            const nlohmann::json arg{{"after", req->after_cursor()}, {"limit", req->limit()}};
            if (!run_json_query("controlPresentReceipts", arg.dump())) return WUBAIJI_DX12_ERR_STATE;
            finish_json_reply(qid, true, "", raw_json, out_reply_fb);
            return WUBAIJI_DX12_OK;
        }

        case wire::QueryPayload::QuerySnapshotPng: {
            if (!run_json_query("snapshot")) return WUBAIJI_DX12_ERR_STATE;
            const auto url = nlohmann::json::parse(raw_json).get<std::string>();
            constexpr std::string_view kPrefix = "data:image/png;base64,";
            const std::string_view b64 = url.starts_with(kPrefix) ? std::string_view(url).substr(kPrefix.size()) : std::string_view(url);
            const auto png = decode_base64_str(b64);
            uint32_t w = 0, h = 0;
            if (png.size() >= 24 && png[0] == 0x89 && png[1] == 'P' && png[2] == 'N' && png[3] == 'G') {
                w = (uint32_t(png[16]) << 24) | (uint32_t(png[17]) << 16) | (uint32_t(png[18]) << 8) | uint32_t(png[19]);
                h = (uint32_t(png[20]) << 24) | (uint32_t(png[21]) << 16) | (uint32_t(png[22]) << 8) | uint32_t(png[23]);
            }
            const std::string digest = sha256_hex(png.data(), png.size());
            flatbuffers::FlatBufferBuilder fbb(png.size() + 256);
            const auto png_off = fbb.CreateVector(png);
            const auto sha_off = fbb.CreateString(digest);
            const auto reply = wire::CreateReplySnapshotPng(fbb, w, h, png_off, sha_off);
            finish_reply_envelope(fbb, qid, true, "", wire::QueryReplyPayload::ReplySnapshotPng, reply.Union(), out_reply_fb);
            return WUBAIJI_DX12_OK;
        }

        case wire::QueryPayload::QueryOperatorRead3D: {
            const auto* req = q->payload_as_QueryOperatorRead3D();
            nlohmann::json arg{
                {"id", fb_str(req->request_id())},
                {"includeFixtures", req->include_fixtures()},
                {"includeVisuals", req->include_visuals()},
            };
            if (!run_json_query("inspect")) return WUBAIJI_DX12_ERR_STATE;
            finish_json_reply(qid, true, "", raw_json, out_reply_fb);
            return WUBAIJI_DX12_OK;
        }

        default:
            out_error = "Unsupported QueryPayload union variant";
            return WUBAIJI_DX12_ERR_NOT_SUPPORTED;
    }
}

bool drain_events_fb(
    EngineSession& session,
    uint64_t& next_event_seq,
    std::vector<uint8_t>& out_batch_fb) {
    const auto raw_events = session.drain_events();
    if (raw_events.empty()) {
        out_batch_fb.clear();
        return false;
    }

    flatbuffers::FlatBufferBuilder fbb(1024 + raw_events.size() * 128);
    std::vector<flatbuffers::Offset<wire::EngineEvent>> fb_events;
    fb_events.reserve(raw_events.size());
    const int64_t now_us = std::chrono::duration_cast<std::chrono::microseconds>(
                               std::chrono::steady_clock::now().time_since_epoch())
                               .count();

    for (const auto& ev_str : raw_events) {
        nlohmann::json ev;
        try {
            ev = nlohmann::json::parse(ev_str);
        } catch (...) {
            continue;
        }
        const std::string slot = ev.value("slot", "");
        const auto args = ev.contains("args") && ev["args"].is_array() ? ev["args"] : nlohmann::json::array();

        wire::EventPayload ptype = wire::EventPayload::NONE;
        flatbuffers::Offset<void> poff = 0;

        if (slot == "ready") {
            const auto tok = fbb.CreateString("");
            const auto bk = fbb.CreateString("dx12");
            const auto ad = fbb.CreateString("");
            poff = wire::CreateEvtReady(fbb, tok, bk, ad, false).Union();
            ptype = wire::EventPayload::EvtReady;
        } else if (slot == "capabilities" && !args.empty() && args[0].is_string()) {
            nlohmann::json cap = nlohmann::json::object();
            try { cap = nlohmann::json::parse(args[0].get<std::string>()); } catch (...) {}
            const bool hdr = cap.contains("hdr") && cap["hdr"].is_object() && cap["hdr"].value("supported", false);
            const std::vector<wire::Visual3DMode> modes{
                wire::Visual3DMode::FantasyAAA,
                wire::Visual3DMode::Stylized2DGraphic,
                wire::Visual3DMode::AnimeGenshin,
            };
            const auto modes_off = fbb.CreateVector(modes);
            poff = wire::CreateEvtCapabilities(
                       fbb, hdr, cap.value("xessDllFound", false), cap.value("xessFgDllFound", false),
                       cap.contains("b390_framegen") && cap["b390_framegen"].value("fsr3_fg_loaded", false),
                       true, modes_off)
                       .Union();
            ptype = wire::EventPayload::EvtCapabilities;
        } else if (slot == "ack" && args.size() >= 3) {
            const auto tok = fbb.CreateString(args[0].is_string() ? args[0].get<std::string>() : "");
            const int64_t seq = args[1].is_number_integer() ? args[1].get<int64_t>() : 0;
            const int64_t tick = args[2].is_number_integer() ? args[2].get<int64_t>() : 0;
            poff = wire::CreateEvtAck(fbb, tok, seq, tick, 1ull).Union();
            ptype = wire::EventPayload::EvtAck;
        } else if (slot == "camera" && args.size() >= 2 && args[1].is_string()) {
            nlohmann::json cam = nlohmann::json::object();
            try { cam = nlohmann::json::parse(args[1].get<std::string>()); } catch (...) {}
            const auto pose_off = build_camera_pose_fb(fbb, cam);
            poff = wire::CreateEvtCameraChanged(fbb, pose_off, true).Union();
            ptype = wire::EventPayload::EvtCameraChanged;
        } else if (slot == "axisGizmoSnap" && args.size() >= 2 && args[1].is_string()) {
            poff = wire::CreateEvtAxisGizmoSnap(fbb, parse_camera_preset_str(args[1].get<std::string>())).Union();
            ptype = wire::EventPayload::EvtAxisGizmoSnap;
        } else if (slot == "viewportUxState" && args.size() >= 2 && args[1].is_string()) {
            nlohmann::json ux = nlohmann::json::object();
            try { ux = nlohmann::json::parse(args[1].get<std::string>()); } catch (...) {}
            const auto mop = fbb.CreateString(ux.value("modalOperation", std::string{}));
            const auto mnum = fbb.CreateString(ux.value("modalNumeric", std::string{}));
            poff = wire::CreateEvtViewportUxState(
                       fbb,
                       parse_tool_mode_str(ux.value("tool", std::string("select"))),
                       ux.value("localSpace", false) ? wire::TransformSpace::Local : wire::TransformSpace::World,
                       parse_pivot_mode_str(ux.value("pivotMode", std::string("median"))),
                       parse_selection_mode_str(ux.value("selectionMode", std::string("marquee"))),
                       ux.value("ortho", false),
                       ux.value("walkFly", false),
                       ux.value("isolatedCount", 0u),
                       ux.value("lockCameraToView", false),
                       ux.value("exportCameraView", false),
                       ux.value("underwaterInspect", false),
                       mop,
                       ux.value("modalAxis", -1),
                       mnum)
                       .Union();
            ptype = wire::EventPayload::EvtViewportUxState;
        } else if (slot == "stats" && args.size() >= 2 && args[1].is_string()) {
            nlohmann::json st = nlohmann::json::object();
            try { st = nlohmann::json::parse(args[1].get<std::string>()); } catch (...) {}
            poff = wire::CreateEvtStats(
                       fbb,
                       st.value("fps", 0.0f),
                       st.value("frameMs", 0.0f),
                       st.value("gpuMs", 0.0f),
                       st.value("drawCalls", 0u),
                       st.value("particles", 0u),
                       st.value("vramMb", 0.0f),
                       wire::UpscaleMode::Native,
                       static_cast<wire::Visual3DMode>(std::clamp(st.value("renderMode", 0), 0, 2)))
                       .Union();
            ptype = wire::EventPayload::EvtStats;
        } else if (slot == "fixtureUpserted" && args.size() >= 2 && args[1].is_string()) {
            poff = wire::CreateEvtFixtureUpserted(fbb, fbb.CreateString(args[1].get<std::string>())).Union();
            ptype = wire::EventPayload::EvtFixtureUpserted;
        } else if (slot == "modelsReady") {
            poff = wire::CreateEvtModelsReady(fbb, 1u, 0u).Union();
            ptype = wire::EventPayload::EvtModelsReady;
        } else if (slot == "deviceRecovered") {
            const uint32_t attempt = args.size() >= 2 && args[1].is_number_unsigned() ? args[1].get<uint32_t>() : 1u;
            poff = wire::CreateEvtDeviceRecovered(fbb, attempt).Union();
            ptype = wire::EventPayload::EvtDeviceRecovered;
        } else if (slot == "configureFailed" || slot == "orderedControlFailed" || slot == "failed") {
            const auto code_off = fbb.CreateString(slot);
            const auto msg_off = fbb.CreateString(args.dump());
            poff = wire::CreateEvtError(fbb, code_off, msg_off).Union();
            ptype = wire::EventPayload::EvtError;
        } else {
            const auto slot_off = fbb.CreateString(slot);
            const auto payload_off = fbb.CreateString(args.dump());
            poff = wire::CreateEvtGenericJson(fbb, slot_off, payload_off).Union();
            ptype = wire::EventPayload::EvtGenericJson;
        }

        fb_events.push_back(wire::CreateEngineEvent(fbb, ++next_event_seq, now_us, ptype, poff));
    }

    if (fb_events.empty()) {
        out_batch_fb.clear();
        return false;
    }

    const auto vec_off = fbb.CreateVector(fb_events);
    const auto batch = wire::CreateEventBatch(fbb, vec_off);
    const auto env = wire::CreateWireEnvelope(fbb, kWireSchemaVersion, wire::WirePayload::EventBatch, batch.Union());
    wire::FinishWireEnvelopeBuffer(fbb, env);
    out_batch_fb.assign(fbb.GetBufferPointer(), fbb.GetBufferPointer() + fbb.GetSize());
    return true;
}

} // namespace e3d::dx12
