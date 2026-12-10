#include "scene/water_contact.hpp"

#include "scene/water_simulation.hpp"

#include <algorithm>
#include <cmath>

namespace e3d::dx12 {
namespace {

constexpr float kGravity = FountainSimulation::kGravity;
constexpr float kRate = FountainSimulation::kHistoryRate;
constexpr float kDrag = 0.12f;
constexpr float kSeedY = 0.65f;
constexpr float kSeedZ = 0.5f;

struct Birth {
    glm::vec3 origin{0.0f};
    glm::vec3 velocity{0.0f};
    glm::vec3 side{0.0f};
    float spread = 0.0f;
    float speed = 0.0f;
};

uint32_t contact_samples(const JetRuntime& jet) {
    if (jet.role == "fan" || jet.role == "film") return 12;
    if (jet.role == "vario") return 16;
    return jet.role == "curtain" ? 1 : 3;
}

bool compact_column(const JetRuntime& jet, float spread) {
    return spread >= 0.0f && (jet.is_numeric || jet.is_airburst);
}

// The contact mesh uses the shared Web launch evaluator with its fixed lane seeds and zero birth radius.
Birth contact_birth_sample(const JetRuntime& jet, uint32_t column, float seed_x, const glm::vec2& cone) {
    const glm::vec4 velocity = jet.vel_speed_hist[column];
    const glm::vec4 origin = jet.origin_spread_hist[column];
    Birth birth{};
    birth.origin = glm::vec3(origin);
    birth.spread = origin.w;
    birth.speed = velocity.w;
    if (birth.speed < 0.05f) return birth;

    const glm::vec3 dir = glm::normalize(glm::vec3(velocity));
    if (birth.spread < 0.0f) {
        const glm::vec3 slot_axis = jet.slot_hist[column];
        const glm::vec3 projected_slot = slot_axis - glm::dot(slot_axis, dir) * dir;
        const glm::vec3 fallback = glm::cross(dir, std::abs(dir.z) < 0.95f ? glm::vec3(0, 0, 1) : glm::vec3(1, 0, 0));
        const glm::vec3 slot = glm::normalize(glm::dot(slot_axis, slot_axis) > 0.25f
            && glm::dot(projected_slot, projected_slot) > 1e-12f ? projected_slot : fallback);
        const glm::vec3 thin = glm::cross(dir, slot);
        birth.side = slot * (seed_x * 2.0f - 1.0f) + thin * ((kSeedY - 0.5f) * 0.05f);
        birth.velocity = glm::normalize(dir + birth.side * std::abs(birth.spread)) * birth.speed;
        return birth;
    }

    const glm::vec3 t1 = glm::normalize(glm::cross(dir, std::abs(dir.y) < 0.95f ? glm::vec3(0, 1, 0) : glm::vec3(1, 0, 0)));
    const glm::vec3 t2 = glm::cross(dir, t1);
    birth.side = cone.x * t1 + cone.y * t2;
    float side_gain = std::abs(birth.spread) * kSeedY;
    if (jet.is_vario) {
        const float opening = glm::smoothstep(0.14f, 0.32f, std::abs(birth.spread));
        birth.side *= 0.97f + 0.06f * kSeedY;
        side_gain = std::abs(birth.spread) * glm::mix(1.0f, 1.5f, opening);
    }
    const bool compact = compact_column(jet, birth.spread);
    if (compact) side_gain *= 0.18f;
    const float axial_gain = compact ? 0.995f + 0.01f * kSeedZ : 0.97f + 0.06f * kSeedZ;
    birth.velocity = dir * birth.speed * axial_gain + birth.side * (side_gain * birth.speed);
    return birth;
}

Birth contact_birth(const JetRuntime& jet, uint32_t head, float lag, float age, float seed_x, const glm::vec2& cone) {
    const auto length = static_cast<uint32_t>(jet.vel_speed_hist.size());
    const float coordinate = std::min(static_cast<float>(head), static_cast<float>(head) - age * kRate + lag);
    const float lower = std::floor(coordinate);
    const auto column = static_cast<uint32_t>(static_cast<int64_t>(lower) + length * 8) % length;
    auto birth = contact_birth_sample(jet, column, seed_x, cone);
    const float blend = coordinate - lower;
    if (blend <= 0.0f || birth.speed < 0.05f) return birth;
    const auto newer = contact_birth_sample(jet, (column + 1) % length, seed_x, cone);
    if (newer.speed < 0.05f) return birth;
    birth.origin = glm::mix(birth.origin, newer.origin, blend);
    birth.velocity = glm::mix(birth.velocity, newer.velocity, blend);
    birth.side = glm::mix(birth.side, newer.side, blend);
    birth.spread = glm::mix(birth.spread, newer.spread, blend);
    birth.speed = glm::mix(birth.speed, newer.speed, blend);
    return birth;
}

glm::vec3 contact_flight(const JetRuntime& jet, const Birth& birth, float age, const glm::vec2& wind) {
    const bool fan = birth.spread < 0.0f;
    const float x = kDrag * age;
    const float normal_drift = (1.0f - std::exp(-x)) / kDrag;
    const float drift = fan && x < 0.05f ? age * (1.0f - x * 0.5f + x * x / 6.0f - x * x * x / 24.0f) : normal_drift;
    const float fan_integral = x < 0.05f ? age * age * (0.5f - x / 6.0f + x * x / 24.0f - x * x * x / 120.0f)
                                        : (age - drift) / kDrag;
    const auto v = birth.velocity;
    const float height = fan ? v.y * drift - kGravity * fan_integral : v.y * age - 4.905f * age * age;
    glm::vec3 p = birth.origin + glm::vec3(v.x * drift, height, v.z * drift);
    if (glm::dot(wind, wind) >= 0.0025f) {
        const float tau = glm::mix(3.0f, 2.2f, kSeedZ / 0.7f);
        const float distance = std::max(0.0f, age - tau * (1.0f - std::exp(-age / tau)));
        p += glm::vec3(wind.x, 0.0f, wind.y) * distance;
    }
    const float up = std::max(0.0f, v.y);
    const float apex = fan ? std::log(1.0f + kDrag * up / kGravity) / kDrag : up / kGravity;
    const float past_apex = std::max(0.0f, age - apex * 0.85f);
    const float breakup = compact_column(jet, birth.spread) ? 0.0f : 0.4f * std::abs(birth.spread) + 0.02f;
    return p + birth.side * (past_apex * past_apex * breakup * (0.5f + kSeedZ));
}

float landing_age(const JetRuntime& jet, const Birth& birth, const glm::vec2& wind, float water_y) {
    if (birth.speed < 0.05f) return -1.0f;
    const float discriminant = birth.velocity.y * birth.velocity.y + 19.62f * (birth.origin.y - water_y);
    if (discriminant < 0.0f) return -1.0f;
    float result = (birth.velocity.y + std::sqrt(discriminant)) / kGravity;
    for (int i = 0; i < 3; ++i) {
        const float y = contact_flight(jet, birth, result, wind).y - water_y;
        const float slope = (contact_flight(jet, birth, result + 0.01f, wind).y - water_y - y) / 0.01f;
        result = std::max(0.01f, result - y / std::min(-0.1f, slope));
    }
    return result;
}

}  // namespace

void evaluate_water_contacts(const std::vector<JetRuntime>& jets, uint32_t history_head, float history_lag,
                             float water_y, const glm::vec2& wind, std::vector<WaterContactLanding>& result) {
    result.clear();
    for (size_t jet_index = 0; jet_index < jets.size(); ++jet_index) {
        const auto& jet = jets[jet_index];
        const auto length = jet.vel_speed_hist.size();
        if (jet.contact_width <= 0.0f || length < 3) continue;
        const float flight = 2.0f * std::sqrt(2.0f * std::max(0.01f, jet.contact_height) / kGravity);
        const float history_limit = static_cast<float>(length - 2) / kRate;
        const auto lanes = contact_samples(jet);
        for (uint32_t lane = 0; lane < lanes; ++lane) {
            const float weight = 1.0f / static_cast<float>(lanes);
            const float seed_x = (static_cast<float>(lane) + 0.5f) / static_cast<float>(lanes);
            const float angle = seed_x * 6.2831853f;
            const glm::vec2 cone(std::cos(angle), std::sin(angle));
            const auto birth_at = [&](float age) { return contact_birth(jet, history_head, history_lag, age, seed_x, cone); };
            float best_error = 1e6f;
            float best_age = 0.0f;
            for (int seed = 0; seed < 3 && best_error >= 1e-4f; ++seed) {
                float age = flight * (1.0f - static_cast<float>(seed) * 0.4f);
                for (int step = 0; step < 3; ++step) {
                    const float next_age = landing_age(jet, birth_at(age), wind, water_y);
                    if (!(next_age > 0.015f && next_age <= history_limit)) break;
                    const float error = std::abs(age - next_age);
                    if (error < best_error) {
                        best_error = error;
                        best_age = next_age;
                    }
                    age = next_age;
                    if (error < 1e-4f) break;
                }
            }
            // Current Web scene leaves the collision texture in its no-hit state.
            if (best_error > 0.075f) continue;
            const auto birth = birth_at(best_age);
            const float actual_age = landing_age(jet, birth, wind, water_y);
            if (actual_age < 0.0f || std::abs(actual_age - best_age) > 0.075f) continue;
            const auto impact = contact_flight(jet, birth, best_age, wind);
            if (std::abs(impact.y - water_y) > 0.25f) continue;
            const auto incoming = (contact_flight(jet, birth, best_age + 0.01f, wind) - impact) / 0.01f;
            const float energy = std::clamp(-incoming.y / 18.0f, 0.0f, 1.0f);
            const float radius = std::clamp(jet.contact_width * 2.0f + energy * 0.28f, 0.08f, 0.55f);
            result.push_back({impact, radius, energy, weight, glm::length(birth.velocity), jet_index});
        }
    }
}

}  // namespace e3d::dx12
