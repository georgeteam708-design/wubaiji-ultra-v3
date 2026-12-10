#pragma once

#include "core/math_types.hpp"

#include <array>
#include <cstdint>
#include <span>
#include <vector>

namespace e3d::dx12 {

enum class WaterParticleKind : uint32_t { plain, numeric, vario, airburst, slot, curtain, waterscreen };

struct WaterParticleEmitter {
    WaterParticleKind kind = WaterParticleKind::plain;
    double height = 1.0;
    double rate_per_sqrt_meter = 220.0;
    double outlet_y = 0.0;
    double shot = 0.12;
};

uint32_t water_particle_count(const WaterParticleEmitter& emitter, size_t emitter_count,
                              double density, double period, double floor_y);

struct WaterParticlePhaseRange {
    uint32_t first = 0;
    uint32_t count = 0;
};

using WaterParticlePhaseRanges = std::array<WaterParticlePhaseRange, 2>;

/* Sampled `.w` is launch speed. Advancing age selects the older row first. */
WaterParticlePhaseRanges water_particle_phase_ranges(uint32_t count, std::span<const glm::vec4> motion,
    uint32_t head, float lag, float period, float time);

struct WaterParticleDraw {
    uint32_t emitter = 0;
    uint32_t first = 0;
    uint32_t count = 0;
};

struct WaterParticleFrame {
    /* Header, emitter metadata, launch rows, wind rows and fixture lamp links. */
    std::vector<glm::vec4> records;
    std::vector<WaterParticleDraw> draws;
    uint64_t allocated = 0;
    uint64_t submitted = 0;
    uint32_t range_offset = 0;
    uint32_t tile_offset = 0;

    void pack_draws();
};

class WaterParticleWindHistory {
public:
    void reset(size_t length);
    void step(uint32_t slot, const glm::vec2& wind);
    std::span<const std::array<glm::vec4, 2>> rows() const { return rows_; }

private:
    glm::dvec2 integral_{0.0};
    std::array<glm::dvec2, 3> filtered_{};
    std::vector<std::array<glm::vec4, 2>> rows_;
};

} // namespace e3d::dx12
