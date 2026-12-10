#include "scene/model_loader.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <map>
#include <numbers>

namespace e3d::dx12 {
namespace {

constexpr double kPiD = std::numbers::pi;

glm::dvec3 position(const PbrVertex& v) {
    return {v.pos[0], v.pos[1], v.pos[2]};
}

double radial(const glm::dvec3& p) {
    return std::hypot(p.x, p.z);
}

bool inside(const AABB& box, const glm::dvec3& p) {
    return box.valid() && glm::all(glm::greaterThanEqual(p, glm::dvec3(box.min_pt))) &&
           glm::all(glm::lessThanEqual(p, glm::dvec3(box.max_pt)));
}

template<class Visit>
void for_model_vertex(const AuthoredModelAsset& asset, bool include_lamps, Visit visit) {
    for (const auto& group : asset.groups) {
        if (group.lamp_index >= 0 && !include_lamps) continue;
        for (const uint32_t idx : group.indices) visit(position(group.vertices[idx]));
    }
}

AABB side_stub(const AuthoredModelAsset& asset, double top, double reach) {
    std::vector<AABB> parts;
    for (const auto& group : asset.groups) {
        if (group.lamp_index >= 0) continue;
        std::map<std::array<int64_t, 3>, size_t> ids;
        std::vector<size_t> parent;
        std::vector<size_t> slots;
        slots.reserve(group.indices.size());
        for (const uint32_t idx : group.indices) {
            const auto p = position(group.vertices[idx]) * 10000.0;
            const auto rounded = [](double v) { return static_cast<int64_t>(std::floor(v + 0.5)); };
            const std::array<int64_t, 3> key{rounded(p.x), rounded(p.y), rounded(p.z)};
            auto [node, inserted] = ids.try_emplace(key, parent.size());
            if (inserted) parent.push_back(node->second);
            slots.push_back(node->second);
        }

        const auto root = [&](size_t node) {
            while (parent[node] != node) {
                parent[node] = parent[parent[node]];
                node = parent[node];
            }
            return node;
        };
        for (size_t k = 0; k + 2 < slots.size(); k += 3) {
            const size_t a = root(slots[k]);
            parent[root(slots[k + 1])] = a;
            parent[root(slots[k + 2])] = a;
        }
        std::vector<int> box_idx(parent.size(), -1);
        for (size_t k = 0; k < slots.size(); ++k) {
            auto& target = box_idx[root(slots[k])];
            if (target < 0) {
                target = static_cast<int>(parts.size());
                parts.emplace_back();
            }
            parts[target].expand(glm::vec3(position(group.vertices[group.indices[k]])));
        }
    }

    std::vector<const AABB*> off_axis;
    AABB stub;
    for (const auto& box : parts) {
        const auto size = box.max_pt - box.min_pt;
        if (radial(glm::dvec3(box.center())) > reach * 1.5 && box.max_pt.y < top - 0.02 &&
            box.max_pt.y > top - 1.5 && std::max({size.x, size.y, size.z}) < 0.45f) {
            off_axis.push_back(&box);
            if (box.max_pt.y > stub.max_pt.y) stub = box;
        }
    }
    if (stub.valid()) {
        for (const auto* box : off_axis) {
            if (glm::all(glm::lessThanEqual(stub.min_pt - glm::vec3(0.02f), box->max_pt)) &&
                glm::all(glm::greaterThanEqual(stub.max_pt + glm::vec3(0.02f), box->min_pt))) {
                stub.expand(*box);
            }
        }
        stub.min_pt -= glm::vec3(0.005f);
        stub.max_pt += glm::vec3(0.005f);
    }
    return stub;
}

void triangle(AirburstCapPart& part, const PbrVertex& a, const PbrVertex& b, const PbrVertex& c) {
    const auto idx = static_cast<uint32_t>(part.vertices.size());
    part.vertices.insert(part.vertices.end(), {a, b, c});
    part.indices.insert(part.indices.end(), {idx, idx + 1, idx + 2});
}

struct Material {
    glm::vec3 color;
    float metalness;
    float roughness;
};

glm::vec3 color(uint32_t hex) {
    return {srgb_to_linear(static_cast<float>((hex >> 16) & 255u) / 255.0f),
            srgb_to_linear(static_cast<float>((hex >> 8) & 255u) / 255.0f),
            srgb_to_linear(static_cast<float>(hex & 255u) / 255.0f)};
}

struct PartBuilder {
    AirburstCapPart& mesh;
    const Material& material;
    glm::dmat4 matrix;

    PbrVertex vertex(const glm::dvec3& p, const glm::dvec3& n) const {
        const glm::vec3 pos(matrix * glm::dvec4(p, 1.0));
        const glm::vec3 normal(glm::dmat3(matrix) * n);
        return {{pos.x, pos.y, pos.z}, {normal.x, normal.y, normal.z},
                {material.color.x, material.color.y, material.color.z}, material.metalness, material.roughness, {0.0f, 0.0f}};
    }

    void box(const glm::dvec3& dimensions) const {
        const auto half = dimensions * 0.5;
        const auto v = [&](const glm::dvec3& p, const glm::dvec3& n) { return vertex(p * half, n); };
        const auto face = [&](glm::dvec3 a, glm::dvec3 b, glm::dvec3 c, glm::dvec3 d) {
            const auto n = glm::normalize(glm::cross(b - a, c - a));
            triangle(mesh, v(a, n), v(b, n), v(c, n));
            triangle(mesh, v(a, n), v(c, n), v(d, n));
        };
        face({1,-1,1}, {1,-1,-1}, {1,1,-1}, {1,1,1});
        face({-1,-1,-1}, {-1,-1,1}, {-1,1,1}, {-1,1,-1});
        face({-1,1,1}, {1,1,1}, {1,1,-1}, {-1,1,-1});
        face({-1,-1,-1}, {1,-1,-1}, {1,-1,1}, {-1,-1,1});
        face({-1,-1,1}, {1,-1,1}, {1,1,1}, {-1,1,1});
        face({1,-1,-1}, {-1,-1,-1}, {-1,1,-1}, {1,1,-1});
    }

    void cylinder(double radius, double height, int segments = 32, bool open = false) const {
        const double hh = 0.5 * height;
        for (int i = 0; i < segments; ++i) {
            const double a0 = 2 * kPiD * i / segments, a1 = 2 * kPiD * (i + 1) / segments;
            const glm::dvec3 n0(std::sin(a0), 0, std::cos(a0)), n1(std::sin(a1), 0, std::cos(a1));
            const glm::dvec3 y(0, hh, 0), r0 = n0 * radius, r1 = n1 * radius;
            triangle(mesh, vertex(r0+y, n0), vertex(r0-y, n0), vertex(r1+y, n1));
            triangle(mesh, vertex(r1+y, n1), vertex(r0-y, n0), vertex(r1-y, n1));
            if (open) {
                triangle(mesh, vertex(r0+y, -n0), vertex(r1+y, -n1), vertex(r0-y, -n0));
                triangle(mesh, vertex(r1+y, -n1), vertex(r1-y, -n1), vertex(r0-y, -n0));
            } else {
                const glm::dvec3 up(0, 1, 0);
                triangle(mesh, vertex(y, up), vertex(r0+y, up), vertex(r1+y, up));
                triangle(mesh, vertex(-y, -up), vertex(r1-y, -up), vertex(r0-y, -up));
            }
        }
    }

    void circle(double radius) const {
        const glm::dvec3 n(0, 0, 1);
        for (int i = 0; i < 32; ++i) {
            const double a = 2 * kPiD * i / 32, b = 2 * kPiD * (i + 1) / 32;
            triangle(mesh, vertex({}, n), vertex({radius * std::cos(a), radius * std::sin(a), 0}, n),
                     vertex({radius * std::cos(b), radius * std::sin(b), 0}, n));
        }
    }

    void torus(double radius, double tube) const {
        const auto point = [&](int ring, int radial_i) {
            const double u = 2 * kPiD * ring / 32, v = 2 * kPiD * radial_i / 8;
            const glm::dvec3 axis(std::cos(u), std::sin(u), 0.0);
            const glm::dvec3 n = axis * std::cos(v) + glm::dvec3(0, 0, std::sin(v));
            return vertex(axis * radius + n * tube, n);
        };
        for (int i = 0; i < 32; ++i) {
            for (int j = 0; j < 8; ++j) {
                const auto a = point(i, j), b = point(i+1, j), c = point(i+1, j+1), d = point(i, j+1);
                triangle(mesh, a, b, d);
                triangle(mesh, b, c, d);
            }
        }
    }
};

void connector(AirburstCapSpec& cap, double cut, double reach_out, const glm::dmat4& frame, double split) {
    const Material metal{color(0x9aa1a8), 0.7f, 0.35f}, seal{color(0x24282c), 0, 0.8f};
    const Material bore{color(0x07090b), 0, 1}, liner{color(0x6d747a), 0.6f, 0.45f};
    AirburstCapPart fixed, moving, fixed_bore, moving_bore;
    moving.moving = moving_bore.moving = true;
    fixed_bore.unlit = moving_bore.unlit = true;
    const auto part = [&](AirburstCapPart& mesh, const Material& mat, glm::dvec3 p, double rx = 0.0, bool turned = false) {
        const auto xform = glm::translate(glm::dmat4(1), p) * glm::rotate(glm::dmat4(1), rx, glm::dvec3(1,0,0));
        return PartBuilder{mesh, mat, turned ? frame * xform : xform};
    };
    constexpr double knuckle = 0.012, gap = 0.0015, outer = 0.016, mid = 0.02;
    constexpr double side = mid / 2 + gap + outer / 2;
    const double pin_y = split + 0.02, bottom_band = split - 0.028, cap_band = split + 0.07;
    const double riser = pin_y - bottom_band, lift = cap_band - pin_y;
    const double mid_x = (reach_out + cut) / 2;
    part(fixed, metal, {0, bottom_band, 0}).cylinder(cut * 1.1, 0.024);
    for (const double z : {-side, side}) {
        part(fixed, metal, {mid_x, bottom_band, z}, 0, true).box({reach_out - cut, 0.018, outer});
        part(fixed, metal, {reach_out, bottom_band + riser / 2, z}, 0, true).box({knuckle * 1.6, riser, outer});
        part(fixed, metal, {reach_out, pin_y, z}, kPiD / 2, true).cylinder(knuckle, outer, 20);
    }
    part(fixed, seal, {reach_out, pin_y, 0}, kPiD / 2, true).cylinder(0.005, mid + 2 * (outer + gap) + 0.008, 12);
    for (const double z : {-1.0, 1.0}) {
        part(fixed, metal, {reach_out, pin_y, z * (mid / 2 + gap + outer + 0.002)}, kPiD / 2, true)
            .cylinder(knuckle * 0.8, 0.004, 20);
    }
    part(fixed, metal, {0, split + 0.005, 0}).cylinder(cut * 1.04, 0.01);
    part(fixed, metal, {0, split + 0.02, 0}).cylinder(cut * 0.8, 0.04);
    part(fixed, seal, {0, split + 0.028, 0}, kPiD / 2).torus(cut * 0.8, 0.004);
    part(fixed_bore, bore, {0, split + 0.0405, 0}, -kPiD / 2).circle(cut * 0.48);
    part(moving, liner, {0, split + 0.0225, 0}).cylinder(cut * 0.9, 0.045, 32, true);
    part(moving_bore, bore, {0, split + 0.045, 0}, kPiD / 2).circle(cut * 0.9);
    part(moving, metal, {0, cap_band, 0}).cylinder(cut * 1.1, 0.024);
    part(moving, metal, {mid_x, cap_band, 0}, 0, true).box({reach_out - cut, 0.018, mid});
    part(moving, metal, {reach_out, pin_y + lift / 2, 0}, 0, true).box({knuckle * 1.6, lift, mid});
    part(moving, metal, {reach_out, pin_y, 0}, kPiD / 2, true).cylinder(knuckle, mid, 20);

    cap.parts.push_back(std::move(fixed));
    cap.parts.push_back(std::move(moving));
    cap.parts.push_back(std::move(fixed_bore));
    cap.parts.push_back(std::move(moving_bore));
}

} // namespace

AirburstCapSpec prepare_airburst_cap(const AuthoredModelAsset& asset) {
    AirburstCapSpec out;
    if (!asset.outlet.valid || !asset.bounds.valid()) return out;
    const double top = asset.outlet.position_bind.y;
    double tip = 0;
    for_model_vertex(asset, false, [&](const auto& p) { if (p.y > top - 0.02) tip = std::max(tip, radial(p)); });
    const double reach = std::max(0.02, tip) * 1.35;
    const AABB stub = side_stub(asset, top, reach);
    double base = top - 1.0;
    for_model_vertex(asset, false, [&](const auto& p) {
        if (p.y < top - 0.02 && p.y > base && radial(p) >= reach && !inside(stub, p)) base = p.y;
    });
    const double split = base + (top - base) * 0.2;
    const double cut_height = std::round(split * 10000.0) / 10000.0;
    double cut = 0.0, radius = 0.03;
    AirburstCapPart hull;
    hull.moving = true;
    hull.clip_below_split = true;
    for (const auto& group : asset.groups) {
        if (group.lamp_index >= 0) continue;
        bool selected = false;
        for (size_t k = 0; k + 2 < group.indices.size(); k += 3) {
            const std::array<PbrVertex, 3> tri{group.vertices[group.indices[k]], group.vertices[group.indices[k+1]],
                                               group.vertices[group.indices[k+2]]};
            if (std::max({tri[0].pos[1], tri[1].pos[1], tri[2].pos[1]}) <= split) continue;
            if (std::any_of(tri.begin(), tri.end(), [&](const auto& v) { return radial(position(v)) >= reach; })) continue;
            for (const auto& v : tri) {
                const auto p = position(v);
                if (p.y >= split && p.y < split + 0.03) cut = std::max(cut, radial(p));
                radius = std::max({radius, std::abs(p.x), std::abs(p.z)});
            }
            triangle(hull, tri[0], tri[1], tri[2]);
            selected = true;
        }
        if (selected) out.cut_groups.push_back(group.node_id);
    }
    if (hull.indices.empty()) return {};
    if (cut == 0) cut = tip > 0 ? tip : radius;

    const double pin_y = split + 0.02, y0 = 2 * pin_y - top - 0.02, y1 = 2 * pin_y - split + 0.02;
    double best_clear = std::numeric_limits<double>::infinity(), azimuth = 0;
    for (int k = 0; k < 24; ++k) {
        const double theta = k * kPiD / 12;
        double clear = 0;
        for_model_vertex(asset, true, [&](const auto& p) {
            const double r = radial(p);
            if (p.y < y0 || p.y > y1 || r < reach || inside(stub, p)) return;
            const double d = std::atan2(p.z, p.x) - theta;
            if (std::abs(std::atan2(std::sin(d), std::cos(d))) <= 0.35) clear = std::max(clear, r);
        });
        if (clear < best_clear) {
            azimuth = theta;
            best_clear = clear;
        }
    }
    const double reach_out = std::max(radius + 0.03, (best_clear + radius) / 2 + 0.016);
    const auto frame = glm::rotate(glm::dmat4(1), -azimuth, glm::dvec3(0, 1, 0));
    out.valid = true;
    out.split_y = static_cast<float>(cut_height);
    out.top_y = static_cast<float>(top);
    out.cut_radius = static_cast<float>(cut);
    out.clip_reach = static_cast<float>(std::round(reach * 10000.0) / 10000.0);
    out.stub = stub;
    if (out.stub.valid()) {
        out.stub.min_pt = glm::round(out.stub.min_pt * 10000.0f) / 10000.0f;
        out.stub.max_pt = glm::round(out.stub.max_pt * 10000.0f) / 10000.0f;
    }
    out.pin_bind = glm::vec3(frame * glm::dvec4(reach_out, pin_y, 0, 1));
    out.axis_bind = glm::vec3(frame * glm::dvec4(0, 0, 1, 0));
    out.parts.push_back(std::move(hull));
    connector(out, cut, reach_out, frame, split);
    return out;
}

} // namespace e3d::dx12
