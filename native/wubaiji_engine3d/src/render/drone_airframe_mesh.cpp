#include "render/drone_airframe_mesh.hpp"

#include <glm/glm.hpp>
#include <glm/gtc/matrix_transform.hpp>

#include <cmath>

namespace e3d::dx12 {
namespace {

void append_box(
    std::vector<PbrVertex>& verts,
    std::vector<uint32_t>& indices,
    const glm::mat4& xf,
    const glm::vec3& half_extents,
    const glm::vec3& color,
    float metallic,
    float roughness,
    const glm::vec2& uv = {0.5f, 0.5f}
) {
    static constexpr glm::vec3 kNormals[6] = {
        { 1, 0, 0}, {-1, 0, 0}, {0,  1, 0},
        { 0,-1, 0}, { 0, 0, 1}, {0,  0,-1}
    };
    static constexpr glm::vec3 kCorners[6][4] = {
        {{ 1,-1,-1}, { 1, 1,-1}, { 1, 1, 1}, { 1,-1, 1}},
        {{-1,-1, 1}, {-1, 1, 1}, {-1, 1,-1}, {-1,-1,-1}},
        {{-1, 1,-1}, {-1, 1, 1}, { 1, 1, 1}, { 1, 1,-1}},
        {{-1,-1, 1}, {-1,-1,-1}, { 1,-1,-1}, { 1,-1, 1}},
        {{-1,-1, 1}, { 1,-1, 1}, { 1, 1, 1}, {-1, 1, 1}},
        {{ 1,-1,-1}, {-1,-1,-1}, {-1, 1,-1}, { 1, 1,-1}},
    };
    const glm::mat3 nmat = glm::mat3(xf);
    for (int f = 0; f < 6; ++f) {
        const uint32_t base = static_cast<uint32_t>(verts.size());
        const glm::vec3 n = glm::normalize(nmat * kNormals[f]);
        for (int k = 0; k < 4; ++k) {
            const glm::vec3 lp = kCorners[f][k] * half_extents;
            const glm::vec3 wp = glm::vec3(xf * glm::vec4(lp, 1.0f));
            PbrVertex pv{};
            pv.pos[0] = wp.x; pv.pos[1] = wp.y; pv.pos[2] = wp.z;
            pv.normal[0] = n.x; pv.normal[1] = n.y; pv.normal[2] = n.z;
            pv.color[0] = color.r; pv.color[1] = color.g; pv.color[2] = color.b;
            pv.metallic = metallic;
            pv.roughness = roughness;
            pv.uv[0] = uv.x; pv.uv[1] = uv.y;
            verts.push_back(pv);
        }
        indices.push_back(base + 0); indices.push_back(base + 1); indices.push_back(base + 2);
        indices.push_back(base + 0); indices.push_back(base + 2); indices.push_back(base + 3);
    }
}

void append_rotor_disc(
    std::vector<PbrVertex>& verts,
    std::vector<uint32_t>& indices,
    const glm::vec3& center,
    float radius,
    int segments = 12
) {
    const uint32_t center_idx = static_cast<uint32_t>(verts.size());
    auto push_v = [&](const glm::vec3& p, const glm::vec2& uv) {
        PbrVertex pv{};
        pv.pos[0] = p.x; pv.pos[1] = p.y; pv.pos[2] = p.z;
        pv.normal[0] = 0.0f; pv.normal[1] = 1.0f; pv.normal[2] = 0.0f;
        pv.color[0] = 0.55f; pv.color[1] = 0.65f; pv.color[2] = 0.78f;
        pv.metallic = 0.15f;
        pv.roughness = 0.25f;
        pv.uv[0] = uv.x; pv.uv[1] = uv.y;
        verts.push_back(pv);
    };
    push_v(center, {0.0f, 2.0f});
    for (int s = 0; s < segments; ++s) {
        const float a = (2.0f * kPi * static_cast<float>(s)) / static_cast<float>(segments);
        const glm::vec3 p = center + glm::vec3(std::cos(a) * radius, 0.0f, std::sin(a) * radius);
        // Pack [-1..1] disc local coords into uv.x and flag >= 2.0 into uv.y so PS evaluates spinning rotor blades.
        push_v(p, {a, 3.0f});
    }
    for (int s = 0; s < segments; ++s) {
        const uint32_t i0 = center_idx + 1u + static_cast<uint32_t>(s);
        const uint32_t i1 = center_idx + 1u + static_cast<uint32_t>((s + 1) % segments);
        indices.push_back(center_idx);
        indices.push_back(i0);
        indices.push_back(i1);
    }
}

void append_led_dome(
    std::vector<PbrVertex>& verts,
    std::vector<uint32_t>& indices,
    const glm::vec3& center,
    float radius
) {
    constexpr int kRings = 3;
    constexpr int kSectors = 10;
    const uint32_t base = static_cast<uint32_t>(verts.size());
    for (int r = 0; r <= kRings; ++r) {
        const float phi = (0.5f * kPi) * (static_cast<float>(r) / static_cast<float>(kRings)); // 0 (equator) .. pi/2 (bottom pole)
        const float y = -std::sin(phi) * radius;
        const float ring_r = std::cos(phi) * radius;
        for (int s = 0; s < kSectors; ++s) {
            const float theta = (2.0f * kPi * static_cast<float>(s)) / static_cast<float>(kSectors);
            const glm::vec3 n = glm::normalize(glm::vec3(std::cos(theta) * ring_r, y, std::sin(theta) * ring_r));
            const glm::vec3 p = center + n * radius;
            PbrVertex pv{};
            pv.pos[0] = p.x; pv.pos[1] = p.y; pv.pos[2] = p.z;
            pv.normal[0] = n.x; pv.normal[1] = n.y; pv.normal[2] = n.z;
            pv.color[0] = 1.0f; pv.color[1] = 1.0f; pv.color[2] = 1.0f;
            pv.metallic = 0.0f;
            pv.roughness = 0.15f;
            pv.uv[0] = 2.0f; // Tag >= 1.5 triggers vivid underbody RGBW diffuser dome shading in ps_drone_mesh.
            pv.uv[1] = static_cast<float>(r) / static_cast<float>(kRings);
            verts.push_back(pv);
        }
    }
    for (int r = 0; r < kRings; ++r) {
        for (int s = 0; s < kSectors; ++s) {
            const uint32_t a = base + static_cast<uint32_t>(r * kSectors + s);
            const uint32_t b = base + static_cast<uint32_t>(r * kSectors + (s + 1) % kSectors);
            const uint32_t c = base + static_cast<uint32_t>((r + 1) * kSectors + s);
            const uint32_t d = base + static_cast<uint32_t>((r + 1) * kSectors + (s + 1) % kSectors);
            indices.push_back(a); indices.push_back(c); indices.push_back(b);
            indices.push_back(b); indices.push_back(c); indices.push_back(d);
        }
    }
}

} // namespace

void build_quadcopter_airframe_mesh(
    std::vector<PbrVertex>& out_vertices,
    std::vector<uint32_t>& out_indices
) {
    out_vertices.clear();
    out_indices.clear();

    const glm::vec3 carbon_dark(0.055f, 0.062f, 0.072f);
    const glm::vec3 battery_slate(0.11f, 0.125f, 0.145f);
    const glm::vec3 motor_alu(0.22f, 0.24f, 0.27f);

    // Central fuselage + chamfered top battery pack
    append_box(out_vertices, out_indices, glm::mat4(1.0f), {0.14f, 0.045f, 0.19f}, carbon_dark, 0.45f, 0.38f);
    append_box(out_vertices, out_indices, glm::translate(glm::mat4(1.0f), {0.0f, 0.068f, -0.01f}),
               {0.095f, 0.032f, 0.135f}, battery_slate, 0.25f, 0.48f);

    // 4 X-arms + motor pods + rotor discs
    constexpr float kArmAngle = 0.78539816f;
    constexpr float kMotorDist = 0.42f;
    for (int i = 0; i < 4; ++i) {
        const float yaw = kArmAngle + static_cast<float>(i) * (0.5f * kPi);
        const glm::vec3 dir(std::cos(yaw), 0.0f, std::sin(yaw));
        const glm::mat4 arm_xf = glm::translate(glm::mat4(1.0f), dir * (0.5f * kMotorDist)) *
                                 glm::rotate(glm::mat4(1.0f), -yaw, {0.0f, 1.0f, 0.0f});
        append_box(out_vertices, out_indices, arm_xf, {0.5f * kMotorDist, 0.018f, 0.024f}, carbon_dark, 0.55f, 0.35f);

        const glm::vec3 motor_pos = dir * kMotorDist + glm::vec3(0.0f, 0.028f, 0.0f);
        append_box(out_vertices, out_indices, glm::translate(glm::mat4(1.0f), motor_pos),
                   {0.036f, 0.030f, 0.036f}, motor_alu, 0.85f, 0.22f);

        // Dual counter-rotating translucent prop discs
        append_rotor_disc(out_vertices, out_indices, motor_pos + glm::vec3(0.0f, 0.036f, 0.0f), 0.23f, 12);
    }

    // Glowing bottom RGBW diffuser dome
    append_led_dome(out_vertices, out_indices, {0.0f, -0.042f, 0.0f}, 0.095f);
}

} // namespace e3d::dx12
