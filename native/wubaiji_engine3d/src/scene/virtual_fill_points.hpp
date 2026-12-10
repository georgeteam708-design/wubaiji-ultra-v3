#pragma once

#include <glm/glm.hpp>
#include <nlohmann/json.hpp>

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace e3d::dx12 {

inline constexpr std::size_t kMaxVirtualFillPoints = 8;

struct VirtualFillPoint {
    std::string id;
    glm::vec3 position;
    glm::vec3 color_linear;
    float intensity;
    float range_m;
};

inline bool virtual_fill_number(const nlohmann::json& value, double min, double max, float& out) {
    if (!value.is_number()) return false;
    const auto number = value.get<double>();
    if (!std::isfinite(number) || number < min || number > max) return false;
    out = static_cast<float>(number);
    return true;
}

inline bool virtual_fill_vector(const nlohmann::json& value, double min, double max, glm::vec3& out) {
    return value.is_array() && value.size() == 3 && virtual_fill_number(value[0], min, max, out.x) &&
        virtual_fill_number(value[1], min, max, out.y) && virtual_fill_number(value[2], min, max, out.z);
}

inline bool virtual_fill_row(const nlohmann::json& row, VirtualFillPoint& out) {
    if (!row.is_object()) return false;
    const auto id = row.find("id");
    if (id == row.end() || !id->is_string()) return false;
    const auto& identity = id->get_ref<const std::string&>();
    if (identity.empty() || identity.size() > 128 || identity.find('\0') != std::string::npos) return false;
    const auto pos = row.find("position");
    const auto color = row.find("colorLinear");
    const auto intensity = row.find("intensity");
    const auto range = row.find("rangeMeters");
    if (pos == row.end() || color == row.end() || intensity == row.end() || range == row.end()) return false;
    out.id = identity;
    return virtual_fill_vector(*pos, -1'000'000.0, 1'000'000.0, out.position) &&
        virtual_fill_vector(*color, 0.0, 1.0, out.color_linear) &&
        virtual_fill_number(*intensity, 0.0, 10'000.0, out.intensity) &&
        virtual_fill_number(*range, 0.01, 10'000.0, out.range_m);
}

inline bool replace_virtual_fill_points(const nlohmann::json& message, std::string_view token,
                                       std::vector<VirtualFillPoint>& points) {
    if (token.empty() || !message.is_object()) return false;
    const auto generation = message.find("token");
    const auto rows = message.find("points");
    if (generation == message.end() || !generation->is_string() ||
        generation->get_ref<const std::string&>() != token ||
        rows == message.end() || !rows->is_array() || rows->size() > kMaxVirtualFillPoints) return false;
    std::vector<VirtualFillPoint> next;
    next.reserve(rows->size());
    for (const auto& row : *rows) {
        VirtualFillPoint point{};
        if (!virtual_fill_row(row, point) || std::any_of(next.begin(), next.end(), [&](const auto& previous) {
            return previous.id == point.id;
        })) return false;
        next.push_back(std::move(point));
    }
    points.swap(next);
    return true;
}

inline nlohmann::json virtual_fill_points_json(const std::vector<VirtualFillPoint>& points) {
    auto result = nlohmann::json::array();
    for (const auto& point : points) {
        result.push_back({{"id", point.id}, {"position", {point.position.x, point.position.y, point.position.z}},
            {"colorLinear", {point.color_linear.r, point.color_linear.g, point.color_linear.b}},
            {"intensity", point.intensity}, {"rangeMeters", point.range_m}});
    }
    return result;
}

} // namespace e3d::dx12
