#include "render/viewport_hud.hpp"
#include "render/viewport_view_cube.hpp"
#include "render/video_projection_pass.hpp"

#include "dmx/rig_decoder.hpp"
#include "interaction/cad_blueprint.hpp"
#include "interaction/camera_navigator.hpp"
#include "interaction/gizmo_controller.hpp"
#include "scene/model_loader.hpp"
#include "scene/scene_assets.hpp"
#include "scene/virtual_fill_points.hpp"
#include "imgui.h"
#include "imgui_internal.h"
#include "imgui_impl_dx12.h"
#include "implot.h"

#include <algorithm>
#include <array>
#include <bit>
#include <cassert>
#include <cmath>
#include <cstdio>
#include <filesystem>
#include <limits>
#include <glm/gtc/matrix_transform.hpp>

thread_local ImGuiContext* e3d_imgui_context = nullptr;
thread_local ImPlotContext* e3d_implot_context = nullptr;

namespace e3d::dx12 {
namespace {

constexpr uint32_t kMaxLabels = 256;
constexpr uint32_t kTextureSlots = 32; // Only the ImGui font atlas uses this heap.

class ContextScope {
public:
    explicit ContextScope(ImGuiContext* context) : previous_(ImGui::GetCurrentContext()) {
        ImGui::SetCurrentContext(context);
    }
    ~ContextScope() { ImGui::SetCurrentContext(previous_); }
private:
    ImGuiContext* previous_;
};

std::wstring ui_environment(const wchar_t* name) {
    const DWORD capacity = GetEnvironmentVariableW(name, nullptr, 0);
    if (!capacity) return {};
    std::wstring result(capacity, L'\0');
    const DWORD count = GetEnvironmentVariableW(name, result.data(), capacity);
    if (!count || count >= capacity) return {};
    result.resize(count);
    return result;
}

std::filesystem::path windows_fonts_directory() {
    wchar_t path[MAX_PATH]{};
    const auto count = GetSystemWindowsDirectoryW(path, MAX_PATH);
    if (count == 0 || count >= MAX_PATH) return {};
    return std::filesystem::path(path) / L"Fonts";
}

ImFont* load_font_file(ImFontAtlas& atlas, const std::filesystem::path& file, bool merge = false) {
    if (file.empty() || !file.is_absolute()) return nullptr;
    const auto extension = file.extension().wstring();
    if (_wcsicmp(extension.c_str(), L".ttf") != 0 && _wcsicmp(extension.c_str(), L".otf") != 0 &&
        _wcsicmp(extension.c_str(), L".ttc") != 0) return nullptr;
    std::error_code error;
    if (!std::filesystem::is_regular_file(file, error)) return nullptr;
    const auto bytes = std::filesystem::file_size(file, error);
    if (error || bytes <= 100 || bytes > std::numeric_limits<int>::max()) return nullptr;
    const auto utf8 = file.u8string();
    ImFontConfig config;
    config.Flags = ImFontFlags_NoLoadError;
    config.MergeMode = merge;
    return atlas.AddFontFromFileTTF(reinterpret_cast<const char*>(utf8.c_str()), 0.0f, &config);
}

bool same_registered_font_family(std::wstring_view title, std::wstring_view expected) {
    title = title.substr(0, title.rfind(L" ("));
    while (!title.empty()) {
        const auto separator = title.find(L" & ");
        const auto family = title.substr(0, separator);
        if (CompareStringOrdinal(family.data(), static_cast<int>(family.size()),
                                 expected.data(), static_cast<int>(expected.size()), TRUE) == CSTR_EQUAL) return true;
        if (separator == std::wstring_view::npos) break;
        title.remove_prefix(separator + 3);
    }
    return false;
}

std::filesystem::path configured_font_family(const std::filesystem::path& system_fonts) {
    const auto family = ui_environment(L"QASCADE_UI_FONT_FAMILY");
    if (family.empty()) return {};
    constexpr auto key_path = L"SOFTWARE\\Microsoft\\Windows NT\\CurrentVersion\\Fonts";
    for (HKEY root : {HKEY_CURRENT_USER, HKEY_LOCAL_MACHINE}) {
        HKEY key{};
        if (RegOpenKeyExW(root, key_path, 0, KEY_QUERY_VALUE, &key) != ERROR_SUCCESS) continue;
        std::filesystem::path found;
        for (DWORD index = 0; ; ++index) {
            wchar_t title[512]{}, value[MAX_PATH]{};
            DWORD count = static_cast<DWORD>(std::size(title)), bytes = sizeof(value), type = 0;
            const auto status = RegEnumValueW(key, index, title, &count, nullptr, &type,
                                             reinterpret_cast<BYTE*>(value), &bytes);
            if (status == ERROR_NO_MORE_ITEMS) break;
            if (status != ERROR_SUCCESS || type != REG_SZ || bytes < sizeof(wchar_t) ||
                !same_registered_font_family(std::wstring_view(title, count), family)) continue;
            value[std::size(value) - 1] = L'\0';
            found = std::filesystem::path(value);
            if (!found.is_absolute()) found = system_fonts / found;
            std::error_code error;
            if (std::filesystem::is_regular_file(found, error)) break;
            found.clear();
        }
        RegCloseKey(key);
        if (!found.empty()) return found;
    }
    return {};
}

ImFont* load_windows_font(ImFontAtlas& atlas) {
    const auto fonts = windows_fonts_directory();
    auto requested = std::filesystem::path(ui_environment(L"QASCADE_UI_FONT_FILE"));
    ImFont* font = load_font_file(atlas, requested);
    if (!font) {
        requested = configured_font_family(fonts);
        font = load_font_file(atlas, requested);
    }
    if (fonts.empty()) return font;
    for (const auto* filename : {L"msyh.ttc", L"simsun.ttc"}) {
        const auto file = fonts / filename;
        std::error_code error;
        if (font && std::filesystem::equivalent(file, requested, error)) return font;
        if (auto* fallback = load_font_file(atlas, file, font != nullptr)) return font ? font : fallback;
    }
    return font;
}

struct LabelBounds {
    float left, top, right, bottom;
    bool overlaps(const LabelBounds& other) const {
        return left < other.right && right > other.left && top < other.bottom && bottom > other.top;
    }
};

LabelBounds timing_bounds(const ViewportHudFrame& frame) {
    const float scale = std::clamp(frame.dpi_scale, 0.75f, 4.0f);
    const float margin = 12.0f * scale;
    const float bottom = static_cast<float>(frame.height) - margin;
    return {margin, bottom - 116.0f * scale, margin + 256.0f * scale, bottom};
}

bool project_label(const ViewportHudFrame& frame, const FixtureRuntime& fixture, ImVec2& screen) {
    const auto clip = frame.view_projection * glm::vec4(
        fixture.effective_anchor() + glm::vec3(0.0f, fixture.lift + 0.35f, 0.0f), 1.0f);
    if (clip.w <= 1e-4f) return false;
    const auto ndc = glm::vec3(clip) / clip.w;
    if (std::abs(ndc.x) > 1.0f || std::abs(ndc.y) > 1.0f || ndc.z < 0.0f || ndc.z > 1.0f) {
        return false;
    }
    screen = {frame.width * (ndc.x + 1.0f) * 0.5f, frame.height * (1.0f - ndc.y) * 0.5f};
    return std::isfinite(screen.x) && std::isfinite(screen.y);
}

glm::vec3 hud_color(float r, float g, float b, bool linear) {
    const auto convert = [linear](float value) {
        return linear ? (value <= 0.04045f ? value / 12.92f : std::pow((value + 0.055f) / 1.055f, 2.4f)) : value;
    };
    return {convert(r), convert(g), convert(b)};
}

ImU32 label_color(float r, float g, float b, float alpha, bool linear) {
    const auto color = hud_color(r, g, b, linear);
    return ImGui::ColorConvertFloat4ToU32({color.r, color.g, color.b, alpha});
}

struct PlannedLabel {
    ImVec2 origin;
    const char* begin;
    const char* end;
    bool selected;
};

bool label_glyphs_available(ImFontBaked& font, const char* begin, const char* end) {
    while (begin < end) {
        unsigned value = 0;
        const int length = ImTextCharFromUtf8(&value, begin, end);
        if (length <= 0 || value == 0 || value == IM_UNICODE_CODEPOINT_INVALID ||
            value > IM_UNICODE_CODEPOINT_MAX) return false;
        begin += length;
        if (value == '\n' || value == '\r') continue;
        if (!font.FindGlyphNoFallback(static_cast<ImWchar>(value))) return false;
    }
    return true;
}

// The dedicated name commands share the foreground draw list with other editor HUD.
bool name_textures_ready(const ImDrawList& draw_list, unsigned first_index, unsigned end_index) {
    bool found = false;
    for (const auto& command : draw_list.CmdBuffer) {
        if (command.UserCallback || !command.ElemCount ||
            command.IdxOffset < first_index || command.IdxOffset >= end_index) continue;
        auto* texture = command.TexRef._TexData;
        if (!texture) return false;
        if (texture->Status == ImTextureStatus_WantCreate || texture->Status == ImTextureStatus_WantUpdates) {
            ImGui_ImplDX12_UpdateTexture(texture);
        }
        if (texture->Status != ImTextureStatus_OK || !texture->BackendUserData ||
            texture->TexID == ImTextureID_Invalid) return false;
        found = true;
    }
    return found;
}

void suppress_name_draws(ImDrawList& draw_list, unsigned first_index, unsigned end_index) {
    for (auto& command : draw_list.CmdBuffer) {
        if (command.UserCallback || !command.ElemCount ||
            command.IdxOffset < first_index || command.IdxOffset >= end_index) continue;
        command.UserCallback = [](const ImDrawList*, const ImDrawCmd*) {};
    }
}

void retire_name_textures(ImFontAtlas& atlas, bool shutdown) {
    // This atlas is managed here and is absent from the backend's shared texture list.
    for (auto* texture : atlas.TexList) {
        if (shutdown && texture->BackendUserData) {
            texture->UnusedFrames = static_cast<int>(kFrameCount);
            texture->SetStatus(ImTextureStatus_WantDestroy);
        }
        if (texture->Status == ImTextureStatus_WantDestroy) ImGui_ImplDX12_UpdateTexture(texture);
    }
}

bool draw_labels(const ViewportHudFrame& frame, ImFont& names_font, bool linear, bool timing_visible,
                 bool& resource_failed) {
    auto* list = ImGui::GetForegroundDrawList();
    auto* font = &names_font;
    const float size = std::round(12.0f * std::clamp(frame.dpi_scale, 0.75f, 4.0f));
    const ImU32 normal = label_color(232 / 255.0f, 244 / 255.0f, 1.0f, 230 / 255.0f, linear);
    const ImU32 selected = label_color(1.0f, 210 / 255.0f, 80 / 255.0f, 245 / 255.0f, linear);
    const float screen_width = static_cast<float>(frame.width);
    const float screen_height = static_cast<float>(frame.height);
    std::array<LabelBounds, kMaxLabels + 2> occupied{};
    std::array<PlannedLabel, kMaxLabels> labels;
    uint32_t entries = 0;
    const float axes_extent = std::min(110.0f * frame.dpi_scale, screen_width * 0.5f);
    if (frame.avoid_view_axes) occupied[entries++] = {screen_width - axes_extent, 0, screen_width, axes_extent};
    if (timing_visible) occupied[entries++] = timing_bounds(frame);
    const uint32_t reserved = entries;

    const auto append_labels = [&](bool picked) {
        for (const auto& fixture : frame.rig.fixtures) {
            if (entries - reserved == kMaxLabels) break;
            const bool is_selected = frame.selected_ids && frame.selected_ids->contains(fixture.id);
            if (is_selected != picked || fixture.label.empty()) continue;
            ImVec2 origin;
            if (!project_label(frame, fixture, origin)) continue;
            const char* begin = fixture.label.data();
            const char* end = begin + fixture.label.size();
            const float max_width = std::min(320.0f * frame.dpi_scale, screen_width);
            const ImVec2 extent = font->CalcTextSizeA(size, max_width, 0.0f, begin, end, &end);
            if (end == begin || extent.x <= 0.0f) continue;
            if (extent.y > screen_height || extent.x > screen_width) continue;
            origin.x = std::clamp(origin.x, 0.0f, screen_width - extent.x);
            origin.y = std::clamp(origin.y - size, 0.0f, screen_height - extent.y);
            LabelBounds bounds{origin.x - 2.0f, origin.y - 2.0f, origin.x + extent.x + 2.0f, origin.y + extent.y + 2.0f};
            const auto occupied_end = occupied.begin() + entries;
            if (std::any_of(occupied.begin(), occupied_end, [&](const auto& prior) { return prior.overlaps(bounds); })) {
                continue;
            }
            labels[entries - reserved] = {origin, begin, end, picked};
            occupied[entries++] = bounds;
        }
    };
    if (frame.selected_ids && !frame.selected_ids->empty()) append_labels(true);
    append_labels(false);
    const auto count = entries - reserved;
    if (!count) return false;
    auto* baked = font->GetFontBaked(size);
    if (!baked) {
        resource_failed = true;
        return false;
    }
    for (uint32_t i = 0; i < count; ++i) {
        const auto& label = labels[i];
        if (!label_glyphs_available(*baked, label.begin, label.end)) {
            resource_failed = true;
            return false;
        }
    }
    // Start a separate batch so unrelated HUD commands cannot satisfy name readiness.
    const int first_index = list->IdxBuffer.Size;
    list->PushTexture(font->OwnerAtlas->TexRef);
    for (uint32_t i = 0; i < count; ++i) {
        const auto& label = labels[i];
        list->AddText(font, size, {label.origin.x + 1, label.origin.y + 1},
                      IM_COL32(0, 0, 0, 210), label.begin, label.end);
        list->AddText(font, size, label.origin, label.selected ? selected : normal, label.begin, label.end);
    }
    list->PopTexture();
    return list->IdxBuffer.Size > first_index;
}

bool project_world_pt(const ViewportHudFrame& frame, const glm::vec3& world, ImVec2& out, float* out_ndc_z = nullptr) {
    const auto clip = frame.view_projection * glm::vec4(world, 1.0f);
    if (clip.w <= 1e-4f) return false;
    const auto ndc = glm::vec3(clip) / clip.w;
    if (ndc.z < -0.1f || ndc.z > 1.05f) return false;
    out = {static_cast<float>(frame.width) * (ndc.x + 1.0f) * 0.5f,
           static_cast<float>(frame.height) * (1.0f - ndc.y) * 0.5f};
    if (out_ndc_z) *out_ndc_z = ndc.z;
    return std::isfinite(out.x) && std::isfinite(out.y);
}

bool draw_spatial_points(const ViewportHudFrame& frame, bool linear) {
    if (frame.spatial_point_markers.empty()) return false;
    auto* dl = ImGui::GetForegroundDrawList();
    const ImU32 edge = label_color(.42f, .42f, .42f, .62f, linear);
    const ImU32 white = label_color(1.0f, 1.0f, 1.0f, 1.0f, linear);
    bool drawn = false;
    for (const auto& marker : frame.spatial_point_markers) {
        ImVec2 center;
        float depth;
        if (!project_world_pt(frame, marker.position, center, &depth) || depth < 0.0f || depth > 1.0f) continue;
        // The HUD is rendered at output resolution after super resolution, in physical pixels.
        const float radius = .5f * marker.diameter_px;
        if (center.x < -radius || center.y < -radius ||
            center.x > static_cast<float>(frame.width) + radius ||
            center.y > static_cast<float>(frame.height) + radius) continue;
        dl->AddCircleFilled(center, radius, edge);
        dl->AddCircleFilled(center, radius - .28f, white);
        drawn = true;
    }
    return drawn;
}

void draw_rhine_pill_badge(ImDrawList* dl, ImFont* font, float size, ImVec2 pos, const char* text,
                           ImU32 accent_col, bool linear, float sw, float sh) {
    if (!text || !text[0] || !font) return;
    const ImVec2 ts = font->CalcTextSizeA(size, 360.0f, 0.0f, text);
    const float pad_x = size * 0.62f;
    const float pad_y = size * 0.34f;
    const float bw = ts.x + pad_x * 2.0f;
    const float bh = ts.y + pad_y * 2.0f;
    const float x = std::clamp(pos.x, 8.0f, std::max(8.0f, sw - bw - 8.0f));
    const float y = std::clamp(pos.y, 8.0f, std::max(8.0f, sh - bh - 8.0f));
    const ImU32 bg = label_color(0.985f, 0.951f, 0.884f, 0.88f, linear);
    const ImU32 txt = label_color(0.19f, 0.15f, 0.12f, 0.99f, linear);
    const ImU32 border = label_color(0.28f, 0.23f, 0.18f, 0.76f, linear);
    const float r = bh * 0.28f;
    dl->AddRectFilled({x, y}, {x + bw, y + bh}, bg, r);
    dl->AddRect({x, y}, {x + bw, y + bh}, border, r, 0, 1.0f);
    dl->AddRectFilled({x + 2.5f, y + 3.0f}, {x + 4.5f, y + bh - 3.0f}, accent_col, 1.0f);
    dl->AddText(font, size, {x + pad_x + 2.0f, y + pad_y}, txt, text);
}

void draw_l_corner_brackets(ImDrawList* dl, const ViewportHudFrame& frame, const glm::vec3& lo, const glm::vec3& hi,
                            float r, float g, float b, float alpha, float thickness, bool linear, bool draw_footprint) {
    const glm::vec3 ext = hi - lo;
    const float frac = 0.24f;
    const ImU32 halo_col = label_color(r, g, b, alpha * 0.24f, linear);
    const ImU32 main_col = label_color(r, g, b, alpha, linear);
    const ImU32 tip_col = label_color(std::min(1.0f, r * 1.25f + 0.15f),
                                      std::min(1.0f, g * 1.25f + 0.15f),
                                      std::min(1.0f, b * 1.25f + 0.15f), alpha, linear);
    for (int cx = 0; cx < 2; ++cx) {
        for (int cy = 0; cy < 2; ++cy) {
            for (int cz = 0; cz < 2; ++cz) {
                const glm::vec3 corner(cx ? hi.x : lo.x, cy ? hi.y : lo.y, cz ? hi.z : lo.z);
                ImVec2 sc{};
                if (!project_world_pt(frame, corner, sc)) continue;
                const glm::vec3 arms[3] = {
                    corner + glm::vec3((cx ? -ext.x : ext.x) * frac, 0.0f, 0.0f),
                    corner + glm::vec3(0.0f, (cy ? -ext.y : ext.y) * frac, 0.0f),
                    corner + glm::vec3(0.0f, 0.0f, (cz ? -ext.z : ext.z) * frac),
                };
                for (const auto& arm : arms) {
                    ImVec2 sa{};
                    if (!project_world_pt(frame, arm, sa)) continue;
                    dl->AddLine(sc, sa, halo_col, thickness * 2.4f);
                    dl->AddLine(sc, sa, main_col, thickness);
                }
                dl->AddCircleFilled(sc, thickness * 0.72f, tip_col, 8);
            }
        }
    }
    if (draw_footprint) {
        const glm::vec3 center((lo.x + hi.x) * 0.5f, lo.y + 0.015f, (lo.z + hi.z) * 0.5f);
        const float rad = std::max(0.28f, std::hypot(ext.x, ext.z) * 0.56f);
        constexpr int kSegs = 28;
        ImVec2 pts[kSegs];
        int n = 0;
        for (int i = 0; i < kSegs; ++i) {
            const float a = 2.0f * kPi * static_cast<float>(i) / static_cast<float>(kSegs);
            ImVec2 sp{};
            if (project_world_pt(frame, center + glm::vec3(std::cos(a) * rad, 0.0f, std::sin(a) * rad), sp)) {
                pts[n++] = sp;
            }
        }
        if (n >= 6) {
            dl->AddConvexPolyFilled(pts, n, label_color(r, g, b, alpha * 0.11f, linear));
            dl->AddPolyline(pts, n, label_color(r, g, b, alpha * 0.62f, linear), ImDrawFlags_Closed,
                            std::max(1.2f, thickness * 0.65f));
        }
    }
}

bool visual_object_bounds(const ViewportHudFrame& frame, const VisualObjectRef& ref, glm::vec3& out_lo, glm::vec3& out_hi) {
    if (ref.empty()) return false;
    if (frame.visual_scene) {
        if (ref.role == "video-projector") {
            for (const auto& p : frame.visual_scene->projectors) {
                if (p.id == ref.id) {
                    out_lo = p.position - glm::vec3(0.55f, 0.35f, 0.60f);
                    out_hi = p.position + glm::vec3(0.55f, 0.45f, 0.60f);
                    return true;
                }
            }
        } else if (ref.role == "video-wall") {
            for (const auto& w : frame.visual_scene->walls) {
                if (w.id == ref.id) {
                    const float hw = w.width_m * 0.5f * w.scale;
                    const float hh = w.height_m * 0.5f * w.scale;
                    out_lo = glm::vec3(1e9f);
                    out_hi = glm::vec3(-1e9f);
                    for (int sx : {-1, 1}) for (int sy : {-1, 1}) for (int sz : {-1, 1}) {
                        const glm::vec3 wp = glm::vec3(w.world_matrix * glm::vec4(sx * hw, sy * hh, sz * 0.18f, 1.0f));
                        out_lo = glm::min(out_lo, wp);
                        out_hi = glm::max(out_hi, wp);
                    }
                    return true;
                }
            }
        } else if (ref.role == "laser-point") {
            for (const auto& l : frame.visual_scene->laser_locators) {
                if (l.id == ref.id) {
                    out_lo = l.position - glm::vec3(0.45f, 0.30f, 0.45f);
                    out_hi = l.position + glm::vec3(0.45f, 0.45f, 0.45f);
                    return true;
                }
            }
        } else if (ref.role == "firework-point") {
            for (const auto& f : frame.visual_scene->firework_locators) {
                if (f.id == ref.id) {
                    out_lo = f.position - glm::vec3(0.65f, 0.12f, 0.65f);
                    out_hi = f.position + glm::vec3(0.65f, 0.90f, 0.65f);
                    return true;
                }
            }
        } else if (ref.role == "drone-point") {
            for (const auto& d : frame.visual_scene->drone_locators) {
                if (d.id == ref.id) {
                    out_lo = d.position - glm::vec3(d.box_size.x * 0.5f, 0.10f, d.box_size.z * 0.5f);
                    out_hi = d.position + glm::vec3(d.box_size.x * 0.5f, d.box_size.y, d.box_size.z * 0.5f);
                    return true;
                }
            }
        }
    }
    if (ref.role == "fill-light" && frame.virtual_fill_points) {
        for (const auto& fp : *frame.virtual_fill_points) {
            if (fp.id == ref.id) {
                out_lo = fp.position - glm::vec3(0.55f);
                out_hi = fp.position + glm::vec3(0.55f);
                return true;
            }
        }
    }
    return false;
}

bool draw_volumetric_3d_gizmo(ImDrawList* dl, ImFont* font, const ViewportHudFrame& frame, bool linear) {
    if (!frame.show_gizmos || !frame.gizmo || !frame.camera || !frame.scene_assets) return false;
    if (!frame.gizmo->enabled() || frame.gizmo->imguizmo_drew_axis()) return false;
    const float dpr = std::clamp(frame.dpi_scale, 0.75f, 4.0f);
    const glm::vec3 pivot = frame.gizmo->anchor(frame.rig, *frame.scene_assets);
    const float stroke_dpi = std::clamp(dpr, 0.8f, 2.0f);
    const float scale = frame.gizmo->handle_scale(*frame.camera, pivot);
    const glm::vec3 cam_eye = frame.camera->eye();
    const glm::vec3 cam_fwd = glm::normalize(pivot - cam_eye);
    const bool modal = !frame.modal_operation.empty();
    const std::string_view mode = modal ? frame.modal_operation : frame.gizmo->mode();
    const int allowed = modal ? frame.modal_axis : frame.gizmo->allowed_axis();
    const GizmoHandle active = frame.gizmo->active_handle();
    const GizmoHandle hover = frame.gizmo->hover_handle();

    ImVec2 p0{};
    if (!project_world_pt(frame, pivot, p0)) return false;

    constexpr std::array<glm::vec3, 3> world_axes{{{1, 0, 0}, {0, 1, 0}, {0, 0, 1}}};
    const auto& axis_dirs = frame.modal_axes ? *frame.modal_axes : world_axes;
    // Luminous industrial palette: Coral Red, Mint Jade, PRTS Cobalt
    const glm::vec3 axis_rgb[3] = {
        {1.00f, 0.30f, 0.35f},
        {0.17f, 0.88f, 0.48f},
        {0.23f, 0.56f, 1.00f},
    };
    const char* axis_lbl[3] = {"X", "Y", "Z"};
    const glm::vec3 hot_rgb(0.98f, 0.87f, 0.52f);

    if (modal) {
        char value[40];
        if (mode == "rotate") std::snprintf(value, sizeof(value), "%+.1f deg", frame.modal_value);
        else if (mode == "scale") std::snprintf(value, sizeof(value), "x %.2f", frame.modal_value);
        else std::snprintf(value, sizeof(value), "%+.2f m", frame.modal_value);
        draw_rhine_pill_badge(dl, font, 13.0f * dpr, {p0.x + 18.0f * dpr, p0.y - 34.0f * dpr}, value,
                              label_color(.96f, .90f, .69f, 1.0f, linear), linear,
                              static_cast<float>(frame.width), static_cast<float>(frame.height));
    }

    if (mode == "rotate") {
        // 1. Frosted outer screen-space gimbal reference ring
        ImVec2 edge_pt{};
        const glm::vec3 cam_right = glm::normalize(glm::cross(cam_fwd, glm::vec3(0, 1, 0)));
        if (project_world_pt(frame, pivot + cam_right * (scale * 1.12f), edge_pt)) {
            const float outer_r = std::hypot(edge_pt.x - p0.x, edge_pt.y - p0.y);
            if (outer_r > 12.0f && outer_r < static_cast<float>(frame.width) * 0.65f) {
                dl->AddCircle(p0, outer_r, label_color(0.75f, 0.86f, 0.96f, 0.24f, linear), 48, 1.05f * stroke_dpi);
            }
        }
        // 2. Active drag translucent filled angle-sweep pie sector!
        if (frame.gizmo->active() && static_cast<int>(active) >= 0 && static_cast<int>(active) <= 2) {
            const int a = static_cast<int>(active);
            const glm::vec3 ax = axis_dirs[a];
            const glm::vec3 start_v = frame.gizmo->drag_start_hit() - frame.gizmo->drag_pivot();
            glm::vec3 u0 = start_v - ax * glm::dot(start_v, ax);
            if (glm::length(u0) < 1e-4f) {
                u0 = std::abs(ax.y) < 0.9f ? glm::cross(ax, glm::vec3(0, 1, 0)) : glm::cross(ax, glm::vec3(1, 0, 0));
            }
            u0 = glm::normalize(u0);
            const glm::vec3 v0 = glm::cross(ax, u0);
            const float sweep = frame.gizmo->last_scalar_delta();
            const int pie_segs = std::clamp(static_cast<int>(std::abs(sweep) * 20.0f) + 6, 8, 48);
            const ImU32 pie_fill = label_color(axis_rgb[a].r, axis_rgb[a].g, axis_rgb[a].b, 0.28f, linear);
            const ImU32 pie_edge = label_color(1.0f, 0.90f, 0.35f, 0.95f, linear);
            ImVec2 prev_pt{};
            bool has_prev = false;
            for (int i = 0; i <= pie_segs; ++i) {
                const float ang = sweep * static_cast<float>(i) / static_cast<float>(pie_segs);
                const glm::vec3 wp = pivot + (u0 * std::cos(ang) + v0 * std::sin(ang)) * scale;
                ImVec2 sp{};
                if (!project_world_pt(frame, wp, sp)) continue;
                if (has_prev) {
                    dl->AddTriangleFilled(p0, prev_pt, sp, pie_fill);
                }
                if (i == 0 || i == pie_segs) {
                    dl->AddLine(p0, sp, pie_edge, 1.35f * stroke_dpi);
                }
                prev_pt = sp;
                has_prev = true;
            }
            char deg_buf[48];
            std::snprintf(deg_buf, sizeof(deg_buf), "∠ %s %+.1f°", axis_lbl[a], sweep * kRadToDeg);
            draw_rhine_pill_badge(dl, font, 13.0f * dpr, {p0.x + 18.0f * dpr, p0.y - 34.0f * dpr},
                                  deg_buf, pie_edge, linear,
                                  static_cast<float>(frame.width), static_cast<float>(frame.height));
        }
        // Separate the brighter front arc from the quieter reference arc.
        for (int a = 0; a < 3; ++a) {
            if (allowed >= 0 && allowed != a) continue;
            const bool is_hot = (active == static_cast<GizmoHandle>(a)) || (hover == static_cast<GizmoHandle>(a));
            const glm::vec3 col = is_hot ? glm::mix(axis_rgb[a], glm::vec3(1.0f), 0.34f) : axis_rgb[a];
            const glm::vec3 ax = axis_dirs[a];
            const glm::vec3 u = glm::normalize(std::abs(ax.y) < 0.9f ? glm::cross(ax, glm::vec3(0, 1, 0)) : glm::cross(ax, glm::vec3(1, 0, 0)));
            const glm::vec3 v = glm::cross(ax, u);
            constexpr int kRingSegs = 64;
            for (int s = 0; s < kRingSegs; ++s) {
                const float t0 = 2.0f * kPi * static_cast<float>(s) / static_cast<float>(kRingSegs);
                const float t1 = 2.0f * kPi * static_cast<float>(s + 1) / static_cast<float>(kRingSegs);
                const glm::vec3 off0 = (u * std::cos(t0) + v * std::sin(t0)) * scale;
                const glm::vec3 off1 = (u * std::cos(t1) + v * std::sin(t1)) * scale;
                ImVec2 q0{}, q1{};
                if (!project_world_pt(frame, pivot + off0, q0) || !project_world_pt(frame, pivot + off1, q1)) continue;
                const float front_dot = -glm::dot(glm::normalize(off0 + off1), cam_fwd);
                const bool front = front_dot >= -0.08f;
                const float seg_alpha = front ? (is_hot ? 1.0f : 0.98f) : (is_hot ? 0.48f : 0.28f);
                const float w_px = (front ? (is_hot ? 2.05f : 1.55f) : 1.0f) * stroke_dpi;
                if (front) {
                    dl->AddLine(q0, q1, label_color(0.03f, 0.05f, 0.08f, 0.74f, linear), w_px + 1.35f * stroke_dpi);
                }
                dl->AddLine(q0, q1, label_color(col.r, col.g, col.b, seg_alpha, linear), w_px);
                if (front) {
                    dl->AddLine(q0, q1, label_color(1.0f, 0.91f, 0.77f, is_hot ? 0.48f : 0.25f, linear),
                                std::max(0.65f, w_px * 0.34f));
                }
            }
        }
    } else {
        // Plane tabs and axis ends use the existing interaction geometry for picking.
        if (allowed < 0) {
            const float p_in = scale * 0.21f;
            const float p_out = scale * 0.44f;
            struct PlaneTab { GizmoHandle h; glm::vec3 u, v, rgb; };
            const std::array<PlaneTab, 3> tabs{{
                {GizmoHandle::PlaneXY, axis_dirs[0], axis_dirs[1], {0.26f, 0.68f, 1.00f}},
                {GizmoHandle::PlaneYZ, axis_dirs[1], axis_dirs[2], {1.00f, 0.42f, 0.38f}},
                {GizmoHandle::PlaneXZ, axis_dirs[0], axis_dirs[2], {0.24f, 0.90f, 0.54f}},
            }};
            for (const auto& tb : tabs) {
                ImVec2 q[4];
                if (project_world_pt(frame, pivot + tb.u * p_in + tb.v * p_in, q[0]) &&
                    project_world_pt(frame, pivot + tb.u * p_out + tb.v * p_in, q[1]) &&
                    project_world_pt(frame, pivot + tb.u * p_out + tb.v * p_out, q[2]) &&
                    project_world_pt(frame, pivot + tb.u * p_in + tb.v * p_out, q[3])) {
                    const bool hot = (active == tb.h) || (hover == tb.h);
                    const glm::vec3 c = hot ? hot_rgb : tb.rgb;
                    dl->AddQuadFilled(q[0], q[1], q[2], q[3], label_color(c.r, c.g, c.b, hot ? 0.41f : 0.22f, linear));
                    dl->AddQuad(q[0], q[1], q[2], q[3], label_color(c.r, c.g, c.b, hot ? 1.0f : 0.86f, linear),
                                (hot ? 1.5f : 1.1f) * stroke_dpi);
                }
            }
        }
        // Depth-sort 3 axes back-to-front so closer axis cones cleanly overlap farther ones!
        std::array<int, 3> order{0, 1, 2};
        std::sort(order.begin(), order.end(), [&](int a, int b) {
            return glm::dot(axis_dirs[a], cam_fwd) > glm::dot(axis_dirs[b], cam_fwd);
        });
        const glm::vec3 light_dir = glm::normalize(glm::vec3(0.45f, 0.82f, 0.35f));
        for (int a : order) {
            if (allowed >= 0 && allowed != a) continue;
            const bool is_hot = (active == static_cast<GizmoHandle>(a)) || (hover == static_cast<GizmoHandle>(a));
            const glm::vec3 col = is_hot ? glm::mix(axis_rgb[a], glm::vec3(1.0f), 0.34f) : axis_rgb[a];
            const glm::vec3 ax = axis_dirs[a];
            const glm::vec3 base_end = pivot + ax * (scale * 0.86f);
            const glm::vec3 tip = pivot + ax * (scale * 1.10f);
            ImVec2 s_base{}, s_tip{};
            if (!project_world_pt(frame, base_end, s_base) || !project_world_pt(frame, tip, s_tip)) continue;

            const float shaft_w = (is_hot ? 2.0f : 1.55f) * stroke_dpi;
            dl->AddLine(p0, s_base, label_color(0.03f, 0.05f, 0.08f, 0.86f, linear), shaft_w + 1.35f * stroke_dpi);
            dl->AddLine(p0, s_base, label_color(col.r, col.g, col.b, 0.99f, linear), shaft_w);
            dl->AddLine(p0, s_base, label_color(std::min(1.0f, col.r * 0.45f + 0.55f),
                                                std::min(1.0f, col.g * 0.45f + 0.55f),
                                                std::min(1.0f, col.b * 0.45f + 0.55f), 0.63f, linear),
                        std::max(0.65f, shaft_w * 0.36f));

            if (mode == "scale") {
                const float h = (is_hot ? 4.1f : 3.45f) * stroke_dpi;
                const ImVec2 lo{s_tip.x - h, s_tip.y - h}, hi{s_tip.x + h, s_tip.y + h};
                dl->AddRectFilled(lo, hi, label_color(col.r, col.g, col.b, 1.0f, linear), 1.75f * dpr);
                dl->AddRect(lo, hi, label_color(.04f, .05f, .07f, .92f, linear), 1.5f * stroke_dpi, 0, 1.05f * stroke_dpi);
                dl->AddLine({lo.x + dpr, lo.y + dpr}, {hi.x - dpr, lo.y + dpr},
                            label_color(1.0f, 0.91f, 0.77f, .50f, linear), 0.8f * stroke_dpi);
                continue;
            }

            const glm::vec3 u = glm::normalize(std::abs(ax.y) < 0.9f ? glm::cross(ax, glm::vec3(0, 1, 0)) : glm::cross(ax, glm::vec3(1, 0, 0)));
            const glm::vec3 v = glm::cross(ax, u);
            const float cone_r = scale * (is_hot ? 0.071f : 0.061f);
            constexpr int kSides = 8;
            struct ConeFace { ImVec2 a, b, c; float depth; float shade; };
            std::array<ConeFace, kSides> faces;
            int nf = 0;
            for (int k = 0; k < kSides; ++k) {
                const float a0 = 2.0f * kPi * static_cast<float>(k) / static_cast<float>(kSides);
                const float a1 = 2.0f * kPi * static_cast<float>(k + 1) / static_cast<float>(kSides);
                const glm::vec3 r0 = u * std::cos(a0) + v * std::sin(a0);
                const glm::vec3 r1 = u * std::cos(a1) + v * std::sin(a1);
                const glm::vec3 w0 = base_end + r0 * cone_r;
                const glm::vec3 w1 = base_end + r1 * cone_r;
                ImVec2 pA{}, pB{};
                if (!project_world_pt(frame, w0, pA) || !project_world_pt(frame, w1, pB)) continue;
                const glm::vec3 fn = glm::normalize(r0 + r1 + ax * 0.35f);
                const float ndl = glm::dot(fn, light_dir) * 0.5f + 0.5f;
                const float d = glm::dot(((w0 + w1 + tip) / 3.0f) - cam_eye, cam_fwd);
                faces[nf++] = {s_tip, pA, pB, d, 0.52f + 0.62f * ndl};
            }
            std::sort(faces.begin(), faces.begin() + nf, [](const ConeFace& lhs, const ConeFace& rhs) {
                return lhs.depth > rhs.depth;
            });
            for (int k = 0; k < nf; ++k) {
                const float sh = faces[k].shade;
                const ImU32 fc = label_color(std::min(1.0f, col.r * sh + 0.08f * (sh > 0.9f ? 1.0f : 0.0f)),
                                             std::min(1.0f, col.g * sh + 0.08f * (sh > 0.9f ? 1.0f : 0.0f)),
                                             std::min(1.0f, col.b * sh + 0.08f * (sh > 0.9f ? 1.0f : 0.0f)), 0.98f, linear);
                dl->AddTriangleFilled(faces[k].a, faces[k].b, faces[k].c, fc);
            }
            // Crisp axis letter tag just past cone tip
            ImVec2 lbl_pt{};
            if (font && project_world_pt(frame, pivot + ax * (scale * 1.18f), lbl_pt)) {
                const float fs = 10.5f * stroke_dpi;
                const ImVec2 lo{lbl_pt.x - fs * .46f, lbl_pt.y - fs * .56f};
                const ImVec2 hi{lbl_pt.x + fs * .46f, lbl_pt.y + fs * .56f};
                dl->AddRectFilled(lo, hi, label_color(.985f, .951f, .884f, .88f, linear), 2.0f * stroke_dpi);
                dl->AddRect(lo, hi, label_color(.28f, .23f, .18f, .66f, linear), 2.0f * stroke_dpi);
                dl->AddText(font, fs, {lbl_pt.x - fs * .31f, lbl_pt.y - fs * .49f},
                            label_color(.19f, .15f, .12f, 1.0f, linear), axis_lbl[a]);
            }
        }
    }

    const float hub_r = 5.0f * stroke_dpi;
    dl->AddCircleFilled(p0, hub_r + 1.35f * stroke_dpi, label_color(0.04f, 0.07f, 0.12f, 0.88f, linear), 24);
    dl->AddCircleFilled(p0, hub_r, label_color(0.94f, 0.97f, 1.00f, 0.96f, linear), 24);
    dl->AddCircle(p0, hub_r, label_color(0.60f, 0.67f, 0.77f, 0.96f, linear), 24, 1.05f * stroke_dpi);
    if (frame.gizmo->active() && frame.measure_text && !frame.measure_text->empty() && mode != "rotate") {
        draw_rhine_pill_badge(dl, font, 12.5f * dpr, {p0.x + 16.0f * dpr, p0.y - 32.0f * dpr},
                              frame.measure_text->c_str(), label_color(0.0f, 0.85f, 1.0f, 0.95f, linear),
                              linear, static_cast<float>(frame.width), static_cast<float>(frame.height));
    }
    return true;
}

// Round 6 (#437): Solid Shaded 3D Architectural Visual Proxies + Translucent Volumetric Frustums/Curtains!
bool draw_solid_3d_visual_proxies(ImDrawList* dl, const ViewportHudFrame& frame, bool linear) {
    if (!frame.camera) return false;
    const float dpr = std::clamp(frame.dpi_scale, 0.75f, 4.0f);
    const glm::vec3 cam_eye = frame.camera->eye();
    const glm::vec3 cam_fwd = glm::normalize(frame.camera->target - cam_eye);
    const glm::vec3 key_dir = glm::normalize(glm::vec3(0.42f, 0.80f, 0.42f));
    const glm::vec3 rim_dir = glm::normalize(glm::vec3(-0.65f, 0.35f, -0.68f));

    struct ShadedTri {
        ImVec2 a, b, c;
        float depth;
        ImU32 fill;
        ImU32 edge;
        float edge_w;
        bool is_vol; // draw solid opaque hardware first or depth-sorted together
    };
    std::vector<ShadedTri> tris;
    tris.reserve(512);

    auto rot_basis = [](const glm::vec3& deg) {
        glm::mat4 m(1.0f);
        m = glm::rotate(m, glm::radians(deg.y), glm::vec3(0, 1, 0));
        m = glm::rotate(m, glm::radians(deg.x), glm::vec3(1, 0, 0));
        m = glm::rotate(m, glm::radians(deg.z), glm::vec3(0, 0, 1));
        return m;
    };

    auto push_tri = [&](const glm::vec3& w0, const glm::vec3& w1, const glm::vec3& w2,
                        const glm::vec3& base_rgb, float alpha, bool lit,
                        const glm::vec4& edge_rgba = glm::vec4(0.0f), float edge_w = 0.0f, bool is_vol = false) {
        // Solid hardware proxy bodies are rendered depth-tested on GPU in Pass 3.5; keep HUD strictly for volumetric frustums!
        if (!is_vol) return;
        ImVec2 s0{}, s1{}, s2{};
        if (!project_world_pt(frame, w0, s0) || !project_world_pt(frame, w1, s1) || !project_world_pt(frame, w2, s2)) return;
        const glm::vec3 ctr = (w0 + w1 + w2) * (1.0f / 3.0f);
        const float d = glm::dot(ctr - cam_eye, cam_fwd);
        if (d <= 0.05f) return;
        glm::vec3 col = base_rgb;
        if (lit) {
            const glm::vec3 cr = glm::cross(w1 - w0, w2 - w0);
            const float cr_len = glm::length(cr);
            const glm::vec3 n = cr_len > 1e-6f ? (cr / cr_len) : glm::vec3(0, 1, 0);
            const float ndl = std::abs(glm::dot(n, key_dir));
            const float rim = std::pow(1.0f - std::abs(glm::dot(n, glm::normalize(cam_eye - ctr))), 2.2f);
            const float hemi = 0.34f + 0.62f * ndl + 0.14f * std::max(0.0f, glm::dot(n, rim_dir));
            col = glm::clamp(base_rgb * hemi + glm::vec3(0.18f, 0.28f, 0.36f) * (rim * 0.38f), glm::vec3(0.0f), glm::vec3(1.0f));
        }
        const ImU32 fill = label_color(col.r, col.g, col.b, alpha, linear);
        const ImU32 ec = edge_rgba.a > 0.01f ? label_color(edge_rgba.r, edge_rgba.g, edge_rgba.b, edge_rgba.a, linear) : 0u;
        tris.push_back({s0, s1, s2, d, fill, ec, edge_w * dpr, is_vol});
    };

    auto push_quad = [&](const glm::vec3& w0, const glm::vec3& w1, const glm::vec3& w2, const glm::vec3& w3,
                         const glm::vec3& rgb, float alpha, bool lit,
                         const glm::vec4& edge_rgba = glm::vec4(0.0f), float edge_w = 0.0f, bool is_vol = false) {
        push_tri(w0, w1, w2, rgb, alpha, lit, edge_rgba, edge_w, is_vol);
        push_tri(w0, w2, w3, rgb, alpha, lit, edge_rgba, edge_w, is_vol);
    };

    auto push_obox = [&](const glm::vec3& c, const glm::vec3& right, const glm::vec3& up, const glm::vec3& fwd,
                         const glm::vec3& h, const glm::vec3& rgb, float alpha, const glm::vec4& rim_c) {
        auto pt = [&](float sx, float sy, float sz) {
            return c + right * (sx * h.x) + up * (sy * h.y) + fwd * (sz * h.z);
        };
        const glm::vec3 v000 = pt(-1,-1,-1), v100 = pt( 1,-1,-1), v110 = pt( 1, 1,-1), v010 = pt(-1, 1,-1);
        const glm::vec3 v001 = pt(-1,-1, 1), v101 = pt( 1,-1, 1), v111 = pt( 1, 1, 1), v011 = pt(-1, 1, 1);
        push_quad(v001, v101, v111, v011, rgb, alpha, true, rim_c, 0.9f); // +Z front
        push_quad(v100, v000, v010, v110, rgb, alpha, true, rim_c, 0.9f); // -Z back
        push_quad(v011, v111, v110, v010, rgb * 1.12f, alpha, true, rim_c, 0.9f); // +Y top
        push_quad(v000, v100, v101, v001, rgb * 0.72f, alpha, true, rim_c, 0.8f); // -Y bot
        push_quad(v101, v100, v110, v111, rgb * 0.94f, alpha, true, rim_c, 0.9f); // +X right
        push_quad(v000, v001, v011, v010, rgb * 0.88f, alpha, true, rim_c, 0.9f); // -X left
    };

    auto push_cyl = [&](const glm::vec3& p0, const glm::vec3& p1, const glm::vec3& u, const glm::vec3& v,
                        float r0, float r1, int segs, const glm::vec3& rgb, float alpha, const glm::vec3& cap_rgb, bool draw_cap) {
        for (int k = 0; k < segs; ++k) {
            const float a0 = 2.0f * kPi * static_cast<float>(k) / static_cast<float>(segs);
            const float a1 = 2.0f * kPi * static_cast<float>(k + 1) / static_cast<float>(segs);
            const glm::vec3 d0 = u * std::cos(a0) + v * std::sin(a0);
            const glm::vec3 d1 = u * std::cos(a1) + v * std::sin(a1);
            push_quad(p0 + d0 * r0, p0 + d1 * r0, p1 + d1 * r1, p1 + d0 * r1, rgb, alpha, true);
            if (draw_cap) {
                push_tri(p1, p1 + d0 * r1, p1 + d1 * r1, cap_rgb, alpha, false);
            }
        }
    };

    auto draw_seg = [&](const glm::vec3& a, const glm::vec3& b, const glm::vec4& c, float w_px) {
        ImVec2 sa{}, sb{};
        if (project_world_pt(frame, a, sa) && project_world_pt(frame, b, sb)) {
            dl->AddLine(sa, sb, label_color(c.r, c.g, c.b, c.a, linear), w_px * dpr);
        }
    };
    auto focused = [&](const char* role, const std::string& id) {
        const auto matches = [&](const auto* ref) { return ref && ref->role == role && ref->id == id; };
        return matches(frame.selected_visual_object) || matches(frame.hovered_visual_object);
    };

    bool any_proxy = false;
    if (frame.visual_scene) {
        if (frame.cat_projectors) {
            for (const auto& pr : frame.visual_scene->projectors) {
                any_proxy = true;
                const bool is_sel = frame.selected_visual_object && frame.selected_visual_object->role == "video-projector" && frame.selected_visual_object->id == pr.id;
                const glm::mat4 rm = rot_basis(pr.rotation_deg);
                const glm::vec3 right = glm::vec3(rm[0]);
                const glm::vec3 up = glm::vec3(rm[1]);
                const glm::vec3 fwd = -glm::vec3(rm[2]);
                const glm::vec3 chassis_rgb = is_sel ? glm::vec3(0.24f, 0.34f, 0.44f) : glm::vec3(0.18f, 0.22f, 0.28f);
                const glm::vec4 rim_c = is_sel ? glm::vec4(0.15f, 0.94f, 1.0f, 0.85f) : glm::vec4(0.42f, 0.56f, 0.72f, 0.50f);
                // Solid anodized cinema projector chassis + top cooling fin + U-yoke + cylindrical lens barrel + glowing cyan lens ring
                push_obox(pr.position, right, up, fwd, {0.42f, 0.26f, 0.52f}, chassis_rgb, 0.97f, rim_c);
                push_obox(pr.position + up * 0.28f - fwd * 0.08f, right, up, fwd, {0.30f, 0.05f, 0.34f}, chassis_rgb * 0.82f, 0.97f, rim_c);
                // U-yoke arms & base bar
                const glm::vec3 yoke_rgb(0.46f, 0.52f, 0.60f);
                push_obox(pr.position - right * 0.48f - up * 0.14f, right, up, fwd, {0.045f, 0.30f, 0.08f}, yoke_rgb, 0.96f, rim_c);
                push_obox(pr.position + right * 0.48f - up * 0.14f, right, up, fwd, {0.045f, 0.30f, 0.08f}, yoke_rgb, 0.96f, rim_c);
                push_obox(pr.position - up * 0.44f, right, up, fwd, {0.52f, 0.045f, 0.10f}, yoke_rgb, 0.96f, rim_c);
                // Extruded lens barrel + glowing cyan optic face
                push_cyl(pr.position + fwd * 0.50f, pr.position + fwd * 0.88f, right, up, 0.19f, 0.22f, 12,
                         glm::vec3(0.28f, 0.33f, 0.40f), 0.98f, glm::vec3(0.12f, 0.92f, 1.0f), true);
                if (frame.show_frustums && pr.show_frustum && focused("video-projector", pr.id)) {
                    const float td = pr.throw_distance;
                    const float hy = std::tan(0.5f * glm::radians(pr.fov_deg)) * td;
                    const float hx = hy * pr.aspect;
                    const glm::vec3 shift_off = right * (pr.params.lens_shift_h * hx * 2.0f) + up * (pr.params.lens_shift_v * hy * 2.0f);
                    const glm::vec3 fc_c = pr.position + fwd * td + shift_off;
                    const glm::vec3 fc[4] = {
                        fc_c - right * hx + up * hy, fc_c + right * hx + up * hy,
                        fc_c + right * hx - up * hy, fc_c - right * hx - up * hy,
                    };
                    const glm::vec3 nc_c = pr.position + fwd * 0.88f;
                    const float nhy = std::tan(0.5f * glm::radians(pr.fov_deg)) * 0.88f;
                    const float nhx = nhy * pr.aspect;
                    const glm::vec3 nc[4] = {
                        nc_c - right * nhx + up * nhy, nc_c + right * nhx + up * nhy,
                        nc_c + right * nhx - up * nhy, nc_c - right * nhx - up * nhy,
                    };
                    const glm::vec3 f_rgb = pr.params.waterscreen_mask ? glm::vec3(.30f, .73f, .96f)
                                                                     : glm::vec3(.98f, .74f, .40f);
                    const glm::vec4 edge(f_rgb, is_sel ? .86f : .48f);
                    for (int k = 0; k < 4; ++k) {
                        const int kn = (k + 1) & 3;
                        draw_seg(nc[k], fc[k], glm::vec4(f_rgb, is_sel ? .46f : .27f), 1.05f);
                        if (!pr.params.waterscreen_mask) draw_seg(fc[k], fc[kn], edge, 1.75f);
                    }
                    if (pr.params.waterscreen_mask) {
                        const glm::vec3 base_c = fc_c - up * hy;
                        constexpr int kArc = 24;
                        for (int i = 0; i < kArc; ++i) {
                            const float a0 = kPi * static_cast<float>(i) / static_cast<float>(kArc);
                            const float a1 = kPi * static_cast<float>(i + 1) / static_cast<float>(kArc);
                            const glm::vec3 p0 = base_c + right * (std::cos(a0) * hx) + up * (std::sin(a0) * hy * 2.0f);
                            const glm::vec3 p1 = base_c + right * (std::cos(a1) * hx) + up * (std::sin(a1) * hy * 2.0f);
                            draw_seg(p0, p1, edge, 1.85f);
                        }
                        draw_seg(base_c - right * hx, base_c + right * hx, edge, 1.5f);
                    } else {
                        draw_seg(fc_c - right * (hx * .12f), fc_c + right * (hx * .12f), edge, 1.25f);
                        draw_seg(fc_c - up * (hy * .12f), fc_c + up * (hy * .12f), edge, 1.25f);
                    }
                }
            }
            for (const auto& w : frame.visual_scene->walls) {
                any_proxy = true;
                const bool is_sel = frame.selected_visual_object && frame.selected_visual_object->role == "video-wall" && frame.selected_visual_object->id == w.id;
                const float hw = w.width_m * 0.5f;
                const float hh = w.height_m * 0.5f;
                const glm::vec3 c = glm::vec3(w.world_matrix[3]);
                const glm::vec3 right = glm::normalize(glm::vec3(w.world_matrix[0]));
                const glm::vec3 up = glm::normalize(glm::vec3(w.world_matrix[1]));
                const glm::vec3 fwd = glm::normalize(glm::vec3(w.world_matrix[2]));
                const glm::vec3 alu_rgb = is_sel ? glm::vec3(0.42f, 0.78f, 0.94f) : glm::vec3(0.56f, 0.62f, 0.70f);
                const glm::vec4 rim_c = is_sel ? glm::vec4(0.0f, 0.92f, 1.0f, 0.92f) : glm::vec4(0.76f, 0.84f, 0.92f, 0.60f);
                const float bz = 0.14f;
                // Solid 4-sided aluminum truss bezel framing the LED wall
                push_obox(c + up * (hh + bz * 0.5f) - fwd * 0.08f, right, up, fwd, {hw + bz, bz * 0.5f, 0.14f}, alu_rgb, 0.96f, rim_c);
                push_obox(c - up * (hh + bz * 0.5f) - fwd * 0.08f, right, up, fwd, {hw + bz, bz * 0.5f, 0.14f}, alu_rgb, 0.96f, rim_c);
                push_obox(c - right * (hw + bz * 0.5f) - fwd * 0.08f, right, up, fwd, {bz * 0.5f, hh, 0.14f}, alu_rgb, 0.96f, rim_c);
                push_obox(c + right * (hw + bz * 0.5f) - fwd * 0.08f, right, up, fwd, {bz * 0.5f, hh, 0.14f}, alu_rgb, 0.96f, rim_c);
                // Rear aluminum support struts
                for (float sx : {-hw * 0.62f, hw * 0.62f}) {
                    push_obox(c + right * sx - fwd * 0.36f, right, up, fwd, {0.06f, hh * 0.92f, 0.06f}, alu_rgb * 0.76f, 0.92f, rim_c);
                }
            }
        }
        if (frame.cat_lasers) {
            for (const auto& l : frame.visual_scene->laser_locators) {
                any_proxy = true;
                const bool is_sel = frame.selected_visual_object && frame.selected_visual_object->role == "laser-point" && frame.selected_visual_object->id == l.id;
                const glm::mat4 rm = rot_basis(l.rotation_deg);
                const glm::vec3 right = glm::vec3(rm[0]);
                const glm::vec3 up = glm::vec3(rm[1]);
                const glm::vec3 fwd = -glm::vec3(rm[2]);
                const glm::vec3 head_rgb = is_sel ? glm::vec3(0.20f, 0.38f, 0.32f) : glm::vec3(0.16f, 0.21f, 0.24f);
                const glm::vec4 rim_c = is_sel ? glm::vec4(0.0f, 0.95f, 1.0f, 0.92f) : glm::vec4(0.24f, 0.96f, 0.56f, 0.70f);
                // Solid machined laser projector head + U-yoke + beveled front aperture + glowing green/cyan lens
                push_obox(l.position, right, up, fwd, {0.30f, 0.22f, 0.34f}, head_rgb, 0.97f, rim_c);
                push_obox(l.position - right * 0.35f - up * 0.10f, right, up, fwd, {0.035f, 0.24f, 0.07f}, glm::vec3(0.45f, 0.52f, 0.58f), 0.96f, rim_c);
                push_obox(l.position + right * 0.35f - up * 0.10f, right, up, fwd, {0.035f, 0.24f, 0.07f}, glm::vec3(0.45f, 0.52f, 0.58f), 0.96f, rim_c);
                push_obox(l.position - up * 0.34f, right, up, fwd, {0.39f, 0.04f, 0.08f}, glm::vec3(0.45f, 0.52f, 0.58f), 0.96f, rim_c);
                push_cyl(l.position + fwd * 0.34f, l.position + fwd * 0.44f, right, up, 0.12f, 0.10f, 10,
                         glm::vec3(0.12f, 0.16f, 0.18f), 0.98f, glm::vec3(0.18f, 1.0f, 0.62f), true);
                if (frame.show_frustums && focused("laser-point", l.id)) {
                    const float r = l.range_m;
                    const float span = std::tan(glm::radians(l.scan_angle_deg * 0.5f)) * r;
                    const glm::vec3 apex = l.position + fwd * 0.44f;
                    const glm::vec3 end_c = l.position + fwd * r;
                    const glm::vec3 color(.37f, .89f, .57f);
                    const glm::vec4 edge(color, is_sel ? .89f : .49f);
                    const glm::vec3 left = end_c - right * span, tip = end_c + right * span;
                    push_tri(apex, left, tip, color, is_sel ? .065f : .03f, false, glm::vec4(0.0f), 0.0f, true);
                    draw_seg(apex, left, edge, 1.45f);
                    draw_seg(apex, tip, edge, 1.45f);
                    draw_seg(left, tip, edge, 1.6f);
                    draw_seg(apex, end_c, glm::vec4(color, .43f), 1.0f);
                    draw_seg(end_c - up * std::min(r * .04f, 1.0f), end_c + up * std::min(r * .04f, 1.0f),
                             edge, 1.35f);
                }
            }
        }
        if (frame.cat_fireworks) {
            for (const auto& f : frame.visual_scene->firework_locators) {
                any_proxy = true;
                const bool is_sel = frame.selected_visual_object && frame.selected_visual_object->role == "firework-point" && frame.selected_visual_object->id == f.id;
                const glm::mat4 rm = rot_basis(f.rotation_deg);
                const glm::vec3 right = glm::vec3(rm[0]);
                const glm::vec3 up = glm::vec3(rm[1]);
                const glm::vec3 fwd = -glm::vec3(rm[2]);
                const glm::vec4 rim_c = is_sel ? glm::vec4(0.0f, 0.95f, 1.0f, 0.95f) : glm::vec4(1.0f, 0.74f, 0.22f, 0.82f);
                // Solid steel mortar rack base + glowing amber safety collar + 3 angled launch tubes
                push_obox(f.position + up * 0.14f, right, up, fwd, {0.50f, 0.14f, 0.36f}, glm::vec3(0.24f, 0.26f, 0.30f), 0.97f, rim_c);
                push_obox(f.position + up * 0.30f, right, up, fwd, {0.52f, 0.035f, 0.38f}, glm::vec3(1.0f, 0.68f, 0.14f), 0.96f, rim_c);
                for (int t = -1; t <= 1; ++t) {
                    const glm::vec3 t_base = f.position + right * (t * 0.26f) + up * 0.24f;
                    const glm::vec3 t_dir = glm::normalize(up + right * (t * 0.16f));
                    const glm::vec3 t_u = glm::normalize(glm::cross(t_dir, fwd));
                    push_cyl(t_base, t_base + t_dir * 0.78f, t_u, fwd, 0.09f, 0.095f, 8,
                             glm::vec3(0.32f, 0.36f, 0.42f), 0.98f, glm::vec3(1.0f, 0.78f, 0.24f), true);
                }
                if (frame.show_frustums && focused("firework-point", f.id)) {
                    const float h_apex = f.apex_height_m;
                    const glm::vec3 p_start = f.position + up * 0.95f;
                    const float elevation = glm::radians(std::max(f.elevation_deg, 10.0f));
                    const glm::vec3 p_end = f.position + up * h_apex + fwd * (h_apex / std::tan(elevation));
                    const glm::vec4 arc_c(1.0f, .61f, .37f, is_sel ? .86f : .53f);
                    constexpr int kSteps = 18;
                    for (int s = 0; s < kSteps; s += 2) {
                        const float u0 = static_cast<float>(s) / static_cast<float>(kSteps);
                        const float u1 = static_cast<float>(s + 1) / static_cast<float>(kSteps);
                        auto eval_arc = [&](float t) {
                            return glm::mix(p_start, p_end, t) + up * (h_apex * t * (1.0f - t));
                        };
                        draw_seg(eval_arc(u0), eval_arc(u1), arc_c, 2.0f);
                    }
                    const float spread = glm::radians(std::min(f.spread_deg * .5f, 76.0f));
                    const float radius = std::max(.25f, h_apex * std::tan(spread) * .25f);
                    constexpr int kHalo = 24;
                    for (int k = 0; k < kHalo; ++k) {
                        const float a0 = 2.0f * kPi * static_cast<float>(k) / static_cast<float>(kHalo);
                        const float a1 = 2.0f * kPi * static_cast<float>(k + 1) / static_cast<float>(kHalo);
                        draw_seg(p_end + radius * (right * std::cos(a0) + fwd * std::sin(a0)),
                                 p_end + radius * (right * std::cos(a1) + fwd * std::sin(a1)), arc_c, 1.55f);
                    }
                }
            }
        }
        if (frame.cat_drones) {
            for (const auto& d : frame.visual_scene->drone_locators) {
                any_proxy = true;
                const bool is_sel = frame.selected_visual_object && frame.selected_visual_object->role == "drone-point" && frame.selected_visual_object->id == d.id;
                const glm::vec3 pad_rgb = is_sel ? glm::vec3(0.18f, 0.34f, 0.44f) : glm::vec3(0.16f, 0.22f, 0.30f);
                const glm::vec3 accent = is_sel ? glm::vec3(1.0f, 0.86f, 0.25f) : glm::vec3(0.20f, 0.88f, 1.0f);
                // Solid octagonal takeoff helipad + 4 illuminated corner beacons + concentric reticle
                push_cyl(d.position + glm::vec3(0, 0.01f, 0), d.position + glm::vec3(0, 0.14f, 0),
                         glm::vec3(1, 0, 0), glm::vec3(0, 0, 1), 1.48f, 1.38f, 8, pad_rgb, 0.94f, pad_rgb * 1.15f, true);
                const float hx = d.box_size.x * 0.5f;
                const float hz = d.box_size.z * 0.5f;
                const glm::vec3 corners[4] = {
                    d.position + glm::vec3(-hx, 0.0f, -hz), d.position + glm::vec3( hx, 0.0f, -hz),
                    d.position + glm::vec3( hx, 0.0f,  hz), d.position + glm::vec3(-hx, 0.0f,  hz),
                };
                for (int k = 0; k < 4; ++k) {
                    push_obox(corners[k] + glm::vec3(0, 0.18f, 0), {1,0,0}, {0,1,0}, {0,0,1}, {0.14f, 0.18f, 0.14f},
                              glm::vec3(0.22f, 0.28f, 0.36f), 0.96f, glm::vec4(accent, 0.90f));
                    push_obox(corners[k] + glm::vec3(0, 0.40f, 0), {1,0,0}, {0,1,0}, {0,0,1}, {0.10f, 0.07f, 0.10f},
                              accent, 0.98f, glm::vec4(1.0f, 1.0f, 1.0f, 0.90f));
                }
                if (frame.show_frustums) {
                    // Subtle vertical translucent gradient airspace curtain (replaces bare wireframe cube!)
                    const float h_lo = d.box_size.y * 0.45f;
                    const float h_hi = d.box_size.y;
                    for (int k = 0; k < 4; ++k) {
                        const int kn = (k + 1) & 3;
                        const glm::vec3 b0 = corners[k] + glm::vec3(0, 0.12f, 0);
                        const glm::vec3 b1 = corners[kn] + glm::vec3(0, 0.12f, 0);
                        const glm::vec3 m0 = corners[k] + glm::vec3(0, h_lo, 0);
                        const glm::vec3 m1 = corners[kn] + glm::vec3(0, h_lo, 0);
                        const glm::vec3 t0 = corners[k] + glm::vec3(0, h_hi, 0);
                        const glm::vec3 t1 = corners[kn] + glm::vec3(0, h_hi, 0);
                        push_quad(b0, b1, m1, m0, accent, is_sel ? 0.11f : 0.065f, false, glm::vec4(0.0f), 0.0f, true);
                        push_quad(m0, m1, t1, t0, accent, is_sel ? 0.045f : 0.025f, false, glm::vec4(0.0f), 0.0f, true);
                        draw_seg(b0, t0, glm::vec4(accent, is_sel ? 0.72f : 0.36f), 1.3f);
                        draw_seg(b0, b1, glm::vec4(accent, is_sel ? 0.85f : 0.50f), 1.5f);
                    }
                }
            }
        }
    }
    if (frame.cat_lights && frame.virtual_fill_points && !frame.virtual_fill_points->empty()) {
        for (const auto& fp : *frame.virtual_fill_points) {
            any_proxy = true;
            const bool is_sel = frame.selected_visual_object && frame.selected_visual_object->role == "fill-light" && frame.selected_visual_object->id == fp.id;
            const glm::vec3 housing(0.22f, 0.25f, 0.30f);
            const glm::vec3 glow = is_sel ? glm::vec3(0.20f, 0.94f, 1.0f) : glm::vec3(1.0f, 0.90f, 0.56f);
            const glm::vec4 rim_c(glow, 0.88f);
            // Solid Fresnel/softbox housing + warm glowing diffuser face + soft downward light cone
            push_obox(fp.position + glm::vec3(0, 0.16f, 0), {1,0,0}, {0,1,0}, {0,0,1}, {0.38f, 0.22f, 0.38f}, housing, 0.97f, rim_c);
            push_quad(fp.position + glm::vec3(-0.34f, -0.07f, -0.34f), fp.position + glm::vec3(0.34f, -0.07f, -0.34f),
                      fp.position + glm::vec3(0.34f, -0.07f, 0.34f), fp.position + glm::vec3(-0.34f, -0.07f, 0.34f),
                      glow, 0.96f, false, glm::vec4(1.0f, 0.98f, 0.88f, 0.95f), 1.4f);
            if (frame.show_frustums) {
                const float r_cone = std::clamp(fp.range_m * 0.16f, 0.9f, 3.2f);
                const float h_cone = std::min(fp.position.y, 4.5f);
                const glm::vec3 apex = fp.position - glm::vec3(0, 0.08f, 0);
                const glm::vec3 base_c = apex - glm::vec3(0, h_cone, 0);
                constexpr int kSeg = 12;
                for (int k = 0; k < kSeg; ++k) {
                    const float a0 = 2.0f * kPi * static_cast<float>(k) / static_cast<float>(kSeg);
                    const float a1 = 2.0f * kPi * static_cast<float>(k + 1) / static_cast<float>(kSeg);
                    push_tri(apex,
                             base_c + glm::vec3(std::cos(a0) * r_cone, 0.0f, std::sin(a0) * r_cone),
                             base_c + glm::vec3(std::cos(a1) * r_cone, 0.0f, std::sin(a1) * r_cone),
                             glow, is_sel ? 0.11f : 0.06f, false, glm::vec4(0.0f), 0.0f, true);
                }
            }
        }
    }

    if (!tris.empty()) {
        std::sort(tris.begin(), tris.end(), [](const ShadedTri& a, const ShadedTri& b) {
            return a.depth > b.depth;
        });
        for (const auto& t : tris) {
            dl->AddTriangleFilled(t.a, t.b, t.c, t.fill);
            if (t.edge != 0u && t.edge_w > 0.1f) {
                dl->AddTriangle(t.a, t.b, t.c, t.edge, t.edge_w);
            }
        }
        any_proxy = true;
    }

    // Crisp concentric landing reticle + 'H' markings on top of drone helipads
    if (frame.visual_scene && frame.cat_drones) {
        for (const auto& d : frame.visual_scene->drone_locators) {
            const glm::vec3 p = d.position + glm::vec3(0, 0.16f, 0);
            const glm::vec4 rc(0.22f, 0.94f, 1.0f, 0.88f);
            constexpr int kRing = 24;
            for (float rad : {0.58f, 1.08f}) {
                for (int k = 0; k < kRing; ++k) {
                    const float a0 = 2.0f * kPi * static_cast<float>(k) / static_cast<float>(kRing);
                    const float a1 = 2.0f * kPi * static_cast<float>(k + 1) / static_cast<float>(kRing);
                    draw_seg(p + glm::vec3(std::cos(a0) * rad, 0.0f, std::sin(a0) * rad),
                             p + glm::vec3(std::cos(a1) * rad, 0.0f, std::sin(a1) * rad), rc, 1.6f);
                }
            }
            draw_seg(p + glm::vec3(-1.30f, 0, 0), p + glm::vec3(1.30f, 0, 0), rc, 1.4f);
            draw_seg(p + glm::vec3(0, 0, -1.30f), p + glm::vec3(0, 0, 1.30f), rc, 1.4f);
        }
    }
    return any_proxy;
}

bool draw_volumetric_selection_and_gizmo(const ViewportHudFrame& frame, ImFont* font, bool linear) {
    if (!frame.show_volumetric_overlay) return false;
    auto* dl = ImGui::GetForegroundDrawList();
    if (!dl) return false;
    const float dpr = std::clamp(frame.dpi_scale, 0.75f, 4.0f);
    const float sw = static_cast<float>(frame.width);
    const float sh = static_cast<float>(frame.height);
    bool drew_any = draw_solid_3d_visual_proxies(dl, frame, linear);

    const auto fixture_bounds = [&](const FixtureRuntime& f, glm::vec3& lo, glm::vec3& hi) {
        const glm::vec3 eff_a = f.effective_anchor();
        lo = eff_a - glm::vec3(0.24f, 0.04f, 0.24f);
        hi = eff_a + glm::vec3(0.24f, 0.42f, 0.24f);
        if (frame.models && f.model_instance_index >= 0 &&
            static_cast<size_t>(f.model_instance_index) < frame.models->instances().size()) {
            const auto& wb = frame.models->instances()[static_cast<size_t>(f.model_instance_index)].world_bounds;
            if (wb.valid()) {
                lo = wb.min_pt - glm::vec3(0.05f);
                hi = wb.max_pt + glm::vec3(0.05f);
            }
        }
    };

    // 1. Architectural 3D L-Corner Brackets for selected, pre-selected & hovered devices/models/visual objects
    if (frame.show_selection_outline) {
        const bool has_isolate = frame.isolated_ids && !frame.isolated_ids->empty();
        const bool has_preview = (frame.preview_selected_ids && !frame.preview_selected_ids->empty()) ||
                                 (frame.preview_selected_visuals && !frame.preview_selected_visuals->empty());
        const glm::vec3 pre_rgb = (frame.preview_modifier_mode == 1)
            ? glm::vec3(0.20f, 0.91f, 0.62f)   // Ctrl Add: PRTS Mint #34E89E
            : (frame.preview_modifier_mode == 2
                ? glm::vec3(1.00f, 0.69f, 0.12f) // Shift Toggle: Warm Amber #FFB020
                : glm::vec3(1.00f, 0.76f, 0.18f)); // Normal Marquee Pre-Select: Warm Gold-Amber

        glm::vec3 group_lo(1e9f), group_hi(-1e9f);
        uint32_t sel_count = 0;
        glm::vec3 pre_lo(1e9f), pre_hi(-1e9f);
        uint32_t pre_count = 0;

        for (const auto& f : frame.rig.fixtures) {
            if (has_isolate && !frame.isolated_ids->count(f.id)) continue;
            const bool is_sel = frame.selected_ids && frame.selected_ids->count(f.id) > 0;
            const bool is_pre = frame.preview_selected_ids && frame.preview_selected_ids->count(f.id) > 0;
            const bool is_hov = frame.hovered_fixture_id && !frame.hovered_fixture_id->empty() && (*frame.hovered_fixture_id == f.id);
            if (!is_sel && !is_pre && !is_hov) continue;
            glm::vec3 lo{}, hi{};
            fixture_bounds(f, lo, hi);
            if (is_pre) {
                draw_l_corner_brackets(dl, frame, lo, hi, pre_rgb.r, pre_rgb.g, pre_rgb.b, 0.96f, 2.5f * dpr, linear, true);
                pre_lo = glm::min(pre_lo, lo);
                pre_hi = glm::max(pre_hi, hi);
                ++pre_count;
                drew_any = true;
            } else if (is_sel) {
                // Active selection: Blueprint Cyan #00D8FF
                draw_l_corner_brackets(dl, frame, lo, hi, 0.0f, 0.85f, 1.0f, 0.96f, 2.4f * dpr, linear, true);
                group_lo = glm::min(group_lo, lo);
                group_hi = glm::max(group_hi, hi);
                ++sel_count;
                drew_any = true;
            } else if (is_hov) {
                draw_l_corner_brackets(dl, frame, lo, hi, 0.48f, 0.93f, 1.0f, 0.72f, 1.8f * dpr, linear, false);
                drew_any = true;
            }
        }
        // Selected 3D scene asset bracket frame
        if (frame.gizmo && !frame.gizmo->selected_asset().empty() && frame.scene_assets) {
            if (const auto* a = frame.scene_assets->find(frame.gizmo->selected_asset()); a && a->world_bounds.valid()) {
                draw_l_corner_brackets(dl, frame, a->world_bounds.min_pt, a->world_bounds.max_pt,
                                       0.0f, 0.85f, 1.0f, 0.92f, 2.5f * dpr, linear, false);
                drew_any = true;
            }
        }
        // Selected / Pre-Selected / Hovered Visual Objects
        if (frame.selected_visual_object && !frame.selected_visual_object->empty()) {
            glm::vec3 lo{}, hi{};
            if (visual_object_bounds(frame, *frame.selected_visual_object, lo, hi)) {
                draw_l_corner_brackets(dl, frame, lo, hi, 0.0f, 0.85f, 1.0f, 0.96f, 2.6f * dpr, linear, true);
                drew_any = true;
            }
        }
        if (frame.preview_selected_visuals) {
            for (const auto& vref : *frame.preview_selected_visuals) {
                glm::vec3 lo{}, hi{};
                if (visual_object_bounds(frame, vref, lo, hi)) {
                    draw_l_corner_brackets(dl, frame, lo, hi, pre_rgb.r, pre_rgb.g, pre_rgb.b, 0.96f, 2.5f * dpr, linear, true);
                    pre_lo = glm::min(pre_lo, lo);
                    pre_hi = glm::max(pre_hi, hi);
                    ++pre_count;
                    drew_any = true;
                }
            }
        }
        if (frame.hovered_visual_object && !frame.hovered_visual_object->empty() &&
            (!frame.selected_visual_object || !(*frame.hovered_visual_object == *frame.selected_visual_object))) {
            glm::vec3 lo{}, hi{};
            if (visual_object_bounds(frame, *frame.hovered_visual_object, lo, hi)) {
                draw_l_corner_brackets(dl, frame, lo, hi, 0.48f, 0.93f, 1.0f, 0.72f, 1.8f * dpr, linear, false);
                drew_any = true;
            }
        }
        // Outer Group Frame + "N 台已选" badge when multiple fixtures are selected
        if (sel_count >= 2u && !has_preview) {
            const glm::vec3 pad(0.22f);
            draw_l_corner_brackets(dl, frame, group_lo - pad, group_hi + pad, 0.0f, 0.85f, 1.0f, 0.65f, 2.0f * dpr, linear, false);
            ImVec2 top_pt{};
            if (font && project_world_pt(frame, glm::vec3((group_lo.x + group_hi.x) * 0.5f, group_hi.y + 0.55f,
                                                          (group_lo.z + group_hi.z) * 0.5f), top_pt)) {
                char badge[48];
                std::snprintf(badge, sizeof(badge), "%u 台已选", sel_count);
                draw_rhine_pill_badge(dl, font, 12.5f * dpr, {top_pt.x - 36.0f * dpr, top_pt.y - 26.0f * dpr},
                                      badge, label_color(0.0f, 0.85f, 1.0f, 0.95f, linear), linear, sw, sh);
            }
        }
        if (pre_count >= 2u) {
            const glm::vec3 pad(0.20f);
            draw_l_corner_brackets(dl, frame, pre_lo - pad, pre_hi + pad, pre_rgb.r, pre_rgb.g, pre_rgb.b, 0.62f, 1.8f * dpr, linear, false);
        }
    }

    // 2. Translucent Frosted Marquee / Lasso / Circle Selection Overlay + "预选 N 台" HUD Badge
    const uint32_t total_pre =
        (frame.preview_selected_ids ? static_cast<uint32_t>(frame.preview_selected_ids->size()) : 0u) +
        (frame.preview_selected_visuals ? static_cast<uint32_t>(frame.preview_selected_visuals->size()) : 0u);
    const glm::vec3 mq_rgb = (frame.preview_modifier_mode == 1)
        ? glm::vec3(0.20f, 0.91f, 0.62f)
        : (frame.preview_modifier_mode == 2
            ? glm::vec3(1.00f, 0.69f, 0.12f)
            : glm::vec3(0.22f, 0.91f, 1.00f));
    if (frame.marquee.active) {
        const float l = frame.marquee.left * dpr;
        const float t = frame.marquee.top * dpr;
        const float r = (frame.marquee.left + frame.marquee.width) * dpr;
        const float b = (frame.marquee.top + frame.marquee.height) * dpr;
        dl->AddRectFilled({l, t}, {r, b}, label_color(mq_rgb.r, mq_rgb.g, mq_rgb.b, 0.14f, linear), 3.0f * dpr);
        dl->AddRect({l, t}, {r, b}, label_color(mq_rgb.r, mq_rgb.g, mq_rgb.b, 0.95f, linear), 3.0f * dpr, 0, 1.8f * dpr);
        // Corner architectural tick marks on marquee
        const float tk = std::min(12.0f * dpr, std::min(r - l, b - t) * 0.25f);
        const ImU32 tk_col = label_color(1.0f, 0.88f, 0.35f, 0.96f, linear);
        dl->AddLine({l, t}, {l + tk, t}, tk_col, 2.4f * dpr); dl->AddLine({l, t}, {l, t + tk}, tk_col, 2.4f * dpr);
        dl->AddLine({r, t}, {r - tk, t}, tk_col, 2.4f * dpr); dl->AddLine({r, t}, {r, t + tk}, tk_col, 2.4f * dpr);
        dl->AddLine({l, b}, {l + tk, b}, tk_col, 2.4f * dpr); dl->AddLine({l, b}, {l, b - tk}, tk_col, 2.4f * dpr);
        dl->AddLine({r, b}, {r - tk, b}, tk_col, 2.4f * dpr); dl->AddLine({r, b}, {r, b - tk}, tk_col, 2.4f * dpr);
        if (font) {
            char buf[64];
            if (frame.preview_modifier_mode == 1) std::snprintf(buf, sizeof(buf), "+ 预选 %u 台", total_pre);
            else if (frame.preview_modifier_mode == 2) std::snprintf(buf, sizeof(buf), "± 预选 %u 台", total_pre);
            else std::snprintf(buf, sizeof(buf), "预选 %u 台", total_pre);
            const ImVec2 badge_pos{r + 10.0f * dpr, b - 24.0f * dpr};
            draw_rhine_pill_badge(dl, font, 13.0f * dpr, badge_pos, buf,
                                  label_color(mq_rgb.r, mq_rgb.g, mq_rgb.b, 0.96f, linear), linear, sw, sh);
        }
        drew_any = true;
    }
    if (frame.circle_select && frame.circle_select->active) {
        const ImVec2 cc{frame.circle_select->cx * dpr, frame.circle_select->cy * dpr};
        const float cr = std::max(6.0f, frame.circle_select->radius) * dpr;
        dl->AddCircleFilled(cc, cr, label_color(mq_rgb.r, mq_rgb.g, mq_rgb.b, 0.11f, linear), 40);
        dl->AddCircle(cc, cr, label_color(mq_rgb.r, mq_rgb.g, mq_rgb.b, 0.95f, linear), 40, 1.8f * dpr);
        if (font && total_pre > 0u) {
            char buf[48];
            std::snprintf(buf, sizeof(buf), "预选 %u 台", total_pre);
            draw_rhine_pill_badge(dl, font, 12.5f * dpr, {cc.x + cr + 8.0f * dpr, cc.y - 12.0f * dpr}, buf,
                                  label_color(mq_rgb.r, mq_rgb.g, mq_rgb.b, 0.95f, linear), linear, sw, sh);
        }
        drew_any = true;
    }
    if (frame.lasso_select && frame.lasso_select->active && frame.lasso_select->points.size() >= 2) {
        std::vector<ImVec2> pts;
        pts.reserve(frame.lasso_select->points.size());
        for (const auto& p : frame.lasso_select->points) pts.emplace_back(p.x * dpr, p.y * dpr);
        if (pts.size() >= 3) {
            dl->AddConcavePolyFilled(pts.data(), static_cast<int>(pts.size()),
                                     label_color(0.24f, 0.92f, 0.72f, 0.13f, linear));
        }
        dl->AddPolyline(pts.data(), static_cast<int>(pts.size()),
                        label_color(0.24f, 0.92f, 0.72f, 0.95f, linear), ImDrawFlags_Closed, 1.8f * dpr);
        if (font) {
            char buf[48];
            std::snprintf(buf, sizeof(buf), "预选 %u 台", total_pre);
            draw_rhine_pill_badge(dl, font, 12.5f * dpr, {pts.back().x + 12.0f * dpr, pts.back().y - 12.0f * dpr},
                                  buf, label_color(0.24f, 0.92f, 0.72f, 0.95f, linear), linear, sw, sh);
        }
        drew_any = true;
    }

    // 3. SelectionHandle target badge
    if (frame.show_gizmos && frame.selection_handle_visible) {
        const ImVec2 hc{frame.selection_handle_xy.x * dpr, frame.selection_handle_xy.y * dpr};
        const float hr = 14.0f * dpr;
        const glm::vec3 c = frame.selection_handle_over_curve ? glm::vec3(0.20f, 0.94f, 0.56f) : glm::vec3(1.00f, 0.72f, 0.18f);
        dl->AddCircleFilled(hc, hr, label_color(0.05f, 0.08f, 0.13f, 0.80f, linear), 24);
        dl->AddCircle(hc, hr, label_color(c.r, c.g, c.b, 0.96f, linear), 24, 2.0f * dpr);
        dl->AddCircle(hc, hr * 0.62f, label_color(c.r, c.g, c.b, 0.45f, linear), 20, 1.2f * dpr);
        const float cr = 5.5f * dpr;
        const ImU32 col = label_color(c.r, c.g, c.b, 0.98f, linear);
        dl->AddLine({hc.x - cr, hc.y}, {hc.x + cr, hc.y}, col, 1.8f * dpr);
        dl->AddLine({hc.x, hc.y - cr}, {hc.x, hc.y + cr}, col, 1.8f * dpr);
        drew_any = true;
    }

    // 4. Volumetric Metallic-Luminous 3D Transform Gizmo (Translate / Rotate)
    if (draw_volumetric_3d_gizmo(dl, font, frame, linear)) drew_any = true;
    return drew_any;
}

} // namespace

void append_orbit_focus(std::span<const glm::vec4> spheres, glm::vec2 viewport, float focal_px,
                        float dpi, bool linear, std::vector<OverlayLineVertex>& lines) {
    struct Disc {
        glm::vec2 center;
        float radius;
        float depth;
    };
    std::array<Disc, 6> discs;
    if (spheres.size() != discs.size() || !(focal_px > 0.0f)) return;
    size_t count = 0;
    for (const auto& s : spheres) {
        const float d = -s.z, r = s.w;
        if (!(d > r && r > 0.0f)) continue;
        // The tangent cone projects to an ellipse off-axis. Enclose its major
        // axis so a mark cannot slide onto the globe at the edge of the view.
        const float q = (d - r) * (d + r);
        const glm::vec2 offset(s.x, -s.y);
        const auto center = viewport * 0.5f + offset * (focal_px * d / q);
        const float radius = focal_px * r * std::sqrt(q + glm::dot(offset, offset)) / q;
        if (center.x + radius < 0 || center.y + radius < 0 ||
            center.x - radius > viewport.x || center.y - radius > viewport.y) continue;
        discs[count++] = {center, radius, d};
    }
    if (!count) return;
    std::sort(discs.begin(), discs.begin() + count, [](const Disc& a, const Disc& b) {
        return a.depth < b.depth;
    });
    const Disc& focus = discs[0];
    const float unit = std::max(1.0f, dpi);
    const float radius = focus.radius;
    const float handoff = count == 1 ? 1.0f :
        glm::smoothstep(0.0f, 0.55f * radius * focus.depth / focal_px, discs[1].depth - focus.depth);
    const float fade = handoff * glm::smoothstep(9.0f, 20.0f, radius / unit) *
        (1.0f - glm::smoothstep(0.42f, 0.52f, radius / std::min(viewport.x, viewport.y)));
    if (!(fade > 0.01f)) return;

    const float rail = radius * 1.085f + 6.0f * unit;
    const float span = std::clamp(rail * 0.19f, 6.0f * unit, 23.0f * unit);
    const auto opacity = [&](glm::vec2 point, float clearance) {
        float gap = std::min({point.x, point.y, viewport.x - point.x, viewport.y - point.y});
        for (size_t i = 1; i < count; ++i)
            gap = std::min(gap, glm::distance(discs[i].center, point) - discs[i].radius * 1.08f);
        return fade * glm::smoothstep(clearance, clearance + 7.0f * unit, gap);
    };
    const auto ivory = hud_color(1.0f, 0.965f, 0.86f, linear);
    const auto orange = hud_color(242.0f / 255, 118.0f / 255, 36.0f / 255, linear);
    const auto stroke = [&](glm::vec2 a, glm::vec2 b, glm::vec3 color, float alpha) {
        if (alpha <= 0.01f) return;
        lines.push_back({{a.x, a.y, 0.0f}, {color.r, color.g, color.b, alpha}});
        lines.push_back({{b.x, b.y, 0.0f}, {color.r, color.g, color.b, alpha}});
    };
    for (const float side : {-1.0f, 1.0f}) {
        const glm::vec2 normal(side, 0.0f);
        const auto anchor = focus.center + normal * rail;
        const float alpha = opacity(anchor, std::max(span + unit, 10.0f * unit));
        if (alpha <= 0.01f) continue;
        // Short tangent scales leave the upper and lower contours open.
        for (const float sign : {-1.0f, 1.0f}) {
            const auto point = [&](float t) {
                const float y = span * t;
                return focus.center + glm::vec2(side * std::sqrt(rail * rail - y * y), sign * y);
            };
            for (int i = 1; i < 6; ++i)
                stroke(point(i / 6.0f), point((i + 1) / 6.0f), ivory, alpha * (0.95f - i * 0.09f));
            stroke(point(0.72f), point(0.72f) + normal * (3.0f * unit), ivory, alpha * 0.8f);
        }
        for (int row = 0; row < 2; ++row) {
            const auto start = anchor + glm::vec2(0.0f, row - 0.5f);
            stroke(start - normal * unit, start + normal * (7.0f * unit), orange, alpha);
        }
    }
    const auto tip = focus.center - glm::vec2(0.0f, rail);
    const float alpha = opacity(tip, 9.0f * unit);
    for (const float side : {-1.0f, 1.0f}) {
        const auto wing = glm::vec2(side * 5.0f, -5.0f) * unit;
        stroke(tip, tip + wing, orange, alpha);
        stroke(tip - glm::vec2(0, 1), tip + wing - glm::vec2(0, 1), orange, alpha);
    }
}

bool ViewportHud::initialize(Dx12Device& device, DXGI_FORMAT format) {
    if (context_ && format_ == format) return true;
    if (context_) {
        device.wait_idle();
        shutdown();
    }
    if (!descriptors_.init(device.device(), D3D12_DESCRIPTOR_HEAP_TYPE_CBV_SRV_UAV, kTextureSlots, true)) return false;

    ContextScope restore(nullptr);
    context_ = ImGui::CreateContext();
    ImGuiIO& io = ImGui::GetIO();
    io.IniFilename = nullptr;
    io.LogFilename = nullptr;
    io.FontDefault = load_windows_font(*io.Fonts);
    uses_windows_font_ = io.FontDefault != nullptr;
    if (!uses_windows_font_) io.FontDefault = io.Fonts->AddFontDefault();

    ImGui_ImplDX12_InitInfo init{};
    init.Device = device.device();
    init.CommandQueue = device.queue();
    init.NumFramesInFlight = kFrameCount;
    init.RTVFormat = format;
    init.DSVFormat = DXGI_FORMAT_UNKNOWN;
    init.UserData = this;
    init.SrvDescriptorHeap = descriptors_.heap();
    init.SrvDescriptorAllocFn = [](auto* info, auto* cpu, auto* gpu) {
        auto& hud = *static_cast<ViewportHud*>(info->UserData);
        const auto slot = static_cast<uint32_t>(std::countr_one(hud.descriptors_in_use_));
        assert(slot < kTextureSlots);
        const auto handle = hud.descriptors_.at(slot);
        hud.descriptors_in_use_ |= uint32_t{1} << slot;
        *cpu = handle.cpu;
        *gpu = handle.gpu;
    };
    init.SrvDescriptorFreeFn = [](auto* info, auto cpu, auto) {
        auto& hud = *static_cast<ViewportHud*>(info->UserData);
        const auto slot = (cpu.ptr - hud.descriptors_.at(0).cpu.ptr) / hud.descriptors_.descriptor_size();
        assert(slot < kTextureSlots);
        hud.descriptors_in_use_ &= ~(uint32_t{1} << slot);
    };
    if (!ImGui_ImplDX12_Init(&init) || !ImGui_ImplDX12_CreateDeviceObjects()) {
        shutdown();
        return false;
    }
    format_ = format;
    return true;
}

void ViewportHud::shutdown() {
    if (!context_) return;
    ++resource_generation_;
    const auto restore = ImGui::GetCurrentContext() == context_ ? nullptr : ImGui::GetCurrentContext();
    ImGui::SetCurrentContext(context_);
    if (timing_context_) {
        ImPlot::DestroyContext(timing_context_);
        timing_context_ = nullptr;
    }
    clear_frame_timing();
    if (names_atlas_) {
        retire_name_textures(*names_atlas_, true);
        IM_DELETE(names_atlas_);
        names_atlas_ = nullptr;
        names_font_ = nullptr;
    }
    names_atlas_failed_ = false;
    names_atlas_needs_rebuild_ = false;
    names_atlas_retries_ = 0u;
    if (ImGui::GetIO().BackendRendererUserData) ImGui_ImplDX12_Shutdown();
    ImGui::DestroyContext(context_);
    ImGui::SetCurrentContext(restore);
    context_ = nullptr;
    descriptors_.reset();
    descriptors_in_use_ = 0;
    format_ = DXGI_FORMAT_UNKNOWN;
}

bool ViewportHud::prepare(Dx12Device& device, DXGI_FORMAT format, const ViewportHudFrame& frame) {
    names_draw_list_ = nullptr;
    names_prepared_ = false;
    names_recorded_ = false;
    names_failed_ = false;
    timing_prepared_ = false;
    view_cube_prepared_ = false;
    view_cube_recorded_ = false;
    const bool has_names = frame.show_names && !frame.rig.fixtures.empty();
    const auto bounds = timing_bounds(frame);
    const bool has_timing = frame.show_frame_timing &&
        bounds.right + bounds.left <= frame.width && bounds.top >= bounds.left;
    const bool has_volumetric = frame.show_volumetric_overlay;
    if (!has_names && !has_timing && !frame.axis_view && !frame.view_cube_frame && !has_volumetric &&
        frame.spatial_point_markers.empty()) return false;
    if (!initialize(device, format)) {
        names_failed_ = has_names;
        return false;
    }
    ContextScope use_context(context_);
    auto& io = ImGui::GetIO();
    io.DisplaySize = {static_cast<float>(frame.width), static_cast<float>(frame.height)};
    io.DeltaTime = std::max(frame.delta_seconds, 0.001f);
    ImGui_ImplDX12_NewFrame();
    ImGui::NewFrame();
    const bool linear = format == DXGI_FORMAT_R16G16B16A16_FLOAT;
    const bool spatial_points_drawn = draw_spatial_points(frame, linear);
    const bool axis = frame.axis_view && frame.gizmo->draw_imguizmo(*frame.axis_view, frame.dpi_scale, linear);
    const bool volumetric_drawn = has_volumetric && draw_volumetric_selection_and_gizmo(frame, io.FontDefault, linear);
    if (axis && frame.gizmo->imguizmo_dragging()) {
        ImVec2 anchor{};
        if (project_world_pt(frame, frame.axis_view->pivot, anchor)) {
            const float dpr = frame.dpi_scale;
            const float delta = frame.gizmo->last_scalar_delta();
            char value[40];
            if (frame.axis_view->rotate) std::snprintf(value, sizeof(value), "%+.1f deg", delta * kRadToDeg);
            else std::snprintf(value, sizeof(value), "%+.2f m", delta);
            draw_rhine_pill_badge(ImGui::GetForegroundDrawList(), io.FontDefault, 13.0f * dpr,
                                  {anchor.x + 14.0f * dpr, anchor.y - 30.0f * dpr}, value,
                                  label_color(.96f, .90f, .69f, 1.0f, linear), linear,
                                  static_cast<float>(frame.width), static_cast<float>(frame.height));
        }
    }
    timing_prepared_ = has_timing && draw_frame_timing(frame, linear);
    if (has_names && names_atlas_needs_rebuild_ && names_atlas_) {
        retire_name_textures(*names_atlas_, true);
        IM_DELETE(names_atlas_);
        names_atlas_ = nullptr;
        names_font_ = nullptr;
        names_atlas_needs_rebuild_ = false;
    }
    if (has_names && !names_atlas_) {
        names_atlas_ = IM_NEW(ImFontAtlas)();
        names_font_ = load_windows_font(*names_atlas_);
        if (names_font_) {
            // Pre-bake all rig label UTF-8 codepoints (including CJK) upfront so runtime draw never stalls/fails!
            ImFontAtlasUpdateNewFrame(names_atlas_, ImGui::GetFrameCount(), true);
            const float bake_size = std::round(12.0f * std::clamp(frame.dpi_scale, 0.75f, 4.0f));
            if (auto* baked = names_font_->GetFontBaked(bake_size)) {
                for (const auto& fixture : frame.rig.fixtures) {
                    const char* p = fixture.label.data();
                    const char* e = p + fixture.label.size();
                    while (p < e) {
                        unsigned int cp = 0;
                        const int len = ImTextCharFromUtf8(&cp, p, e);
                        if (len <= 0) break;
                        p += len;
                        if (cp >= 32u) baked->FindGlyph(static_cast<ImWchar>(cp));
                    }
                }
            }
            for (auto* texture : names_atlas_->TexList) {
                if (texture && (texture->Status == ImTextureStatus_WantCreate || texture->Status == ImTextureStatus_WantUpdates)) {
                    ImGui_ImplDX12_UpdateTexture(texture);
                }
            }
        }
    }
    if (has_names && names_font_ && !names_atlas_failed_) {
        ImFontAtlasUpdateNewFrame(names_atlas_, ImGui::GetFrameCount(), true);
        auto* list = ImGui::GetForegroundDrawList();
        names_first_index_ = static_cast<unsigned>(list->IdxBuffer.Size);
        names_prepared_ = draw_labels(frame, *names_font_, linear, timing_prepared_, names_failed_);
        if (names_failed_ && !names_prepared_ && names_atlas_retries_ < 3u) {
            // Transient missing glyph/baked font miss: schedule clean atlas rebuild instead of permanent 15Hz latch!
            names_atlas_needs_rebuild_ = true;
            ++names_atlas_retries_;
        }
        if (names_prepared_) {
            names_atlas_retries_ = 0u;
            names_draw_list_ = list;
            names_end_index_ = static_cast<unsigned>(list->IdxBuffer.Size);
            // The backend reaches this only after vertex/index upload and the preceding name draws.
            list->AddCallback([](const ImDrawList*, const ImDrawCmd* command) {
                auto& hud = *static_cast<ViewportHud*>(command->UserCallbackData);
                hud.names_recorded_ = !hud.names_failed_;
            }, this);
        }
    } else if (has_names) {
        names_failed_ = true;
    }
    view_cube_prepared_ = frame.view_cube_frame && frame.view_cube->paint(*frame.view_cube_frame, frame.dpi_scale, linear);
    if (view_cube_prepared_) {
        // Runs in the official backend after its vertex and index uploads have succeeded.
        ImGui::GetForegroundDrawList()->AddCallback(
            [](const ImDrawList*, const ImDrawCmd* command) {
                *static_cast<bool*>(command->UserCallbackData) = true;
            }, &view_cube_recorded_);
    }
    ImGui::Render();
    return names_prepared_ || timing_prepared_ || axis || view_cube_prepared_ || volumetric_drawn || spatial_points_drawn;
}

bool ViewportHud::draw_frame_timing(const ViewportHudFrame& frame, bool linear) {
    auto* previous = ImPlot::GetCurrentContext();
    if (!timing_context_) timing_context_ = ImPlot::CreateContext();
    ImPlot::SetCurrentContext(timing_context_);

    const auto bounds = timing_bounds(frame);
    ImGui::SetNextWindowPos({bounds.left, bounds.top});
    ImGui::SetNextWindowSize({bounds.right - bounds.left, bounds.bottom - bounds.top});
    ImGui::PushStyleVar(ImGuiStyleVar_WindowPadding, {0.0f, 0.0f});
    ImGui::PushFont(nullptr, 12.0f * std::clamp(frame.dpi_scale, 0.75f, 4.0f));
    const auto flags = ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_NoInputs |
        ImGuiWindowFlags_NoBackground | ImGuiWindowFlags_NoSavedSettings | ImGuiWindowFlags_NoFocusOnAppearing;
    bool drawn = false;
    if (ImGui::Begin("##NativeFrameTiming", nullptr, flags)) {
        const auto panel = ImGui::ColorConvertU32ToFloat4(label_color(.985f, .951f, .884f, .88f, linear));
        const auto plot = ImGui::ColorConvertU32ToFloat4(label_color(.965f, .928f, .862f, .78f, linear));
        const auto ink = ImGui::ColorConvertU32ToFloat4(label_color(.19f, .15f, .12f, 1.0f, linear));
        ImPlot::PushStyleColor(ImPlotCol_FrameBg, panel);
        ImPlot::PushStyleColor(ImPlotCol_PlotBg, plot);
        ImPlot::PushStyleColor(ImPlotCol_PlotBorder, ink);
        ImGui::PushStyleColor(ImGuiCol_Text, ink);
        const auto plot_flags = ImPlotFlags_NoInputs | ImPlotFlags_NoLegend | ImPlotFlags_NoMenus |
            ImPlotFlags_NoBoxSelect | ImPlotFlags_NoMouseText;
        const char* title = uses_windows_font_ ? "CPU 渲染提交耗时 (ms)###FrameTiming"
                                              : "CPU render submit (ms)###FrameTiming";
        if (ImPlot::BeginPlot(title, {-1.0f, -1.0f}, plot_flags)) {
            float peak = 1000.0f / 120.0f;
            for (int i = 0; i < frame_time_count_; ++i) peak = std::max(peak, frame_times_[i]);
            ImPlot::SetupAxes(nullptr, nullptr, ImPlotAxisFlags_NoDecorations);
            ImPlot::SetupAxesLimits(0, kFrameTimeSamples - 1, 0, peak * 1.08, ImPlotCond_Always);
            ImPlotSpec line;
            line.LineColor = ImGui::ColorConvertU32ToFloat4(label_color(.13f, .34f, .42f, 1.0f, linear));
            line.Offset = frame_time_count_ == kFrameTimeSamples ? frame_time_next_ : 0;
            if (frame_time_count_ > 0) {
                ImPlot::PlotLine("##FrameTime", frame_times_.data(), frame_time_count_, 1.0,
                                 kFrameTimeSamples - frame_time_count_, line);
            }
            ImPlot::EndPlot();
            drawn = true;
        }
        ImGui::PopStyleColor();
        ImPlot::PopStyleColor(3);
    }
    ImGui::End();
    ImGui::PopFont();
    ImGui::PopStyleVar();
    ImPlot::SetCurrentContext(previous);
    return drawn;
}

void ViewportHud::record_frame_time(float milliseconds) {
    if (!std::isfinite(milliseconds) || milliseconds <= 0.0f) return;
    frame_times_[frame_time_next_] = milliseconds;
    frame_time_next_ = (frame_time_next_ + 1) % kFrameTimeSamples;
    frame_time_count_ = std::min(frame_time_count_ + 1, kFrameTimeSamples);
}

void ViewportHud::clear_frame_timing() {
    frame_time_count_ = 0;
    frame_time_next_ = 0;
}

void ViewportHud::draw(ID3D12GraphicsCommandList* command) {
    ContextScope use_context(context_);
    ID3D12DescriptorHeap* heaps[] = {descriptors_.heap()};
    command->SetDescriptorHeaps(1, heaps);
    if (names_prepared_) {
        ++names_frames_drawn_;
        if (!name_textures_ready(*names_draw_list_, names_first_index_, names_end_index_)) {
            // Schedule a clean glyph atlas rebuild on transient texture misses instead of permanently latching!
            names_failed_ = true;
            ++names_atlas_retries_;
            if (names_atlas_retries_ >= 3u) {
                names_atlas_failed_ = true;
            } else {
                names_atlas_needs_rebuild_ = true;
            }
            suppress_name_draws(*names_draw_list_, names_first_index_, names_end_index_);
        }
        retire_name_textures(*names_atlas_, false);
    }
    ImGui_ImplDX12_RenderDrawData(ImGui::GetDrawData(), command);
    if (names_prepared_ && !names_recorded_) names_failed_ = true;
    if (timing_prepared_) ++timing_frames_drawn_;
}

} // namespace e3d::dx12
