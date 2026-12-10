#include "scene/water_particle_field.hpp"

#include <algorithm>
#include <bit>
#include <cmath>

namespace e3d::dx12 {

uint32_t water_particle_count(const WaterParticleEmitter& emitter, size_t emitter_count,
                              double density, double period, double floor_y) {
    /* Released Web allocation: assets/fountain_lite/water_particles.js. */
    if (emitter.kind == WaterParticleKind::waterscreen) {
        const double visible = std::clamp(320.0 * std::sqrt(emitter.height), 480.0, 960.0);
        const double speed = std::sqrt(2.0 * 9.81 * std::max(0.2, emitter.height));
        const double drop = std::max(0.0, emitter.outlet_y - floor_y);
        const double flight = std::min(period, (speed + std::sqrt(speed * speed + 2.0 * 9.81 * drop)) / 9.81 + 0.6);
        return std::clamp(static_cast<uint32_t>(std::round(visible * period / std::max(0.25, flight))), 2400u, 9600u);
    }
    if (emitter.kind == WaterParticleKind::slot) {
        const double visible = std::clamp(220.0 * std::sqrt(emitter.height), 640.0, 1024.0);
        const double speed = std::sqrt(2.0 * 9.81 * std::max(0.2, emitter.height));
        const double drop = std::max(0.0, emitter.outlet_y - floor_y);
        const double flight = std::min(period, (speed + std::sqrt(speed * speed + 2.0 * 9.81 * drop)) / 9.81 + 0.6);
        return std::max(16800u, static_cast<uint32_t>(std::round(std::min(24576.0, visible * period / flight))));
    }
    if (emitter_count >= 1000 && emitter.kind == WaterParticleKind::curtain) return 24;
    if (emitter_count > 200) density = std::min(density, 0.08);
    const auto count = static_cast<uint32_t>(std::round(std::clamp(
        emitter.rate_per_sqrt_meter * std::sqrt(emitter.height) * density, 120.0, 1800.0)));
    switch (emitter.kind) {
    case WaterParticleKind::airburst:
        return std::max(count, static_cast<uint32_t>(std::ceil(1152.0 * period /
            std::clamp(emitter.shot > 0.0 ? emitter.shot : 0.12, 0.03, 0.15))));
    case WaterParticleKind::vario:
        return std::max(19660u, count);
    case WaterParticleKind::numeric:
        return std::max(5760u, count);
    default:
        return count;
    }
}

WaterParticlePhaseRanges water_particle_phase_ranges(uint32_t count, std::span<const glm::vec4> motion,
    uint32_t head, float lag, float period, float time) {
    /* Same birth-row guard as water_phase_window.js. The index bounds account for
       each procedural phase's half-slot of jitter. Only empty ranges are omitted. */
    constexpr int bins_count = 64;
    constexpr double rate = 30.0;
    if (count == 0 || motion.empty() || !(period > 0.0f)) return {};
    const double ratio = static_cast<float>(time / period);
    const double pad = (std::abs(ratio) + 2.0) * 0x1p-22;
    if (pad >= 0.5) return {{{0, count}, {}}};

    const auto length = static_cast<uint32_t>(motion.size());
    const double guard = (static_cast<double>(length) + 2.0) * 0x1p-20 / rate;
    const auto last = std::min(length - 1, static_cast<uint32_t>(std::ceil((period + guard) * rate + 1.0)));
    std::array<bool, bins_count> bins{};
    const auto mark_birth = [&](uint32_t begin, uint32_t stop) {
        const double younger = begin == 0 ? 0.0 : std::max(0.0, (begin - 1.0 + lag) / rate - guard);
        const double older = std::min(static_cast<double>(period), (stop - 1.0 + lag) / rate + guard);
        if (younger > older) return;
        const double span = (older - younger) / period + 2.0 * pad;
        if (span >= 1.0) {
            bins.fill(true);
            return;
        }
        const double phase = younger / period - ratio - pad;
        const double low = phase - std::floor(phase);
        const double high = low + span;
        const int first = std::clamp(static_cast<int>(std::floor(low * bins_count)), 0, bins_count - 1);
        const int end = std::min(bins_count, static_cast<int>(std::floor(high * bins_count)) + 1);
        std::fill(bins.begin() + first, bins.begin() + end, true);
        if (high >= 1.0) {
            const int wrap_end = std::min(bins_count, static_cast<int>(std::floor((high - 1.0) * bins_count)) + 1);
            std::fill_n(bins.begin(), wrap_end, true);
        }
    };
    uint32_t first = length;
    for (uint32_t back = 0; back <= last + 1; ++back) {
        if (back <= last && motion[(head + length - back) % length].w >= 0.05f) {
            if (first == length) first = back;
        } else if (first != length) {
            mark_birth(first, back);
            first = length;
        }
    }

    int begin_bin = bins_count;
    int end_bin = 0;
    int gap_first = 0;
    int gap_last = 0;
    for (int bin = 0; bin < bins_count; ++bin) {
        if (!bins[bin]) continue;
        if (begin_bin == bins_count) begin_bin = bin;
        else if (bin - end_bin > gap_last - gap_first) {
            gap_first = end_bin;
            gap_last = bin;
        }
        end_bin = bin + 1;
    }
    if (begin_bin == bins_count) return {};
    const auto as_range = [&](int begin, int end) {
        const uint32_t floor_index = static_cast<uint32_t>(static_cast<uint64_t>(count) * begin / bins_count);
        const uint32_t first_index = floor_index > 0 ? floor_index - 1 : 0;
        const uint32_t end_index = std::min(count, static_cast<uint32_t>(
            (static_cast<uint64_t>(count) * end + bins_count - 1) / bins_count) + 1);
        return WaterParticlePhaseRange{first_index, end_index - first_index};
    };
    if (gap_first != gap_last) {
        const auto younger = as_range(begin_bin, gap_first);
        const auto older = as_range(gap_last, end_bin);
        if (younger.first + younger.count < older.first) return {younger, older};
    }
    return {as_range(begin_bin, end_bin), {}};
}

void WaterParticleFrame::pack_draws() {
    if (draws.empty()) return;
    range_offset = static_cast<uint32_t>(records.size());
    uint32_t first = 0;
    for (const auto& draw : draws) {
        const uint32_t end = first + draw.count;
        records.emplace_back(std::bit_cast<float>(draw.emitter), std::bit_cast<float>(draw.first),
                             std::bit_cast<float>(first), std::bit_cast<float>(end));
        first = end;
    }
    submitted = first;
    tile_offset = static_cast<uint32_t>(records.size());
    constexpr uint32_t tile_size = 128;
    const uint32_t tiles = static_cast<uint32_t>((submitted + tile_size - 1) / tile_size);
    uint32_t range = 0;
    uint32_t range_end = draws.front().count;
    for (uint32_t tile = 0; tile < tiles; tile += 4) {
        glm::vec4 packed(0.0f);
        for (uint32_t lane = 0; lane < 4 && tile + lane < tiles; ++lane) {
            const uint32_t tile_first = (tile + lane) * tile_size;
            while (tile_first >= range_end) range_end += draws[++range].count;
            packed[lane] = std::bit_cast<float>(range);
        }
        records.push_back(packed);
    }
}

void WaterParticleWindHistory::reset(size_t length) {
    integral_ = glm::dvec2(0.0);
    filtered_.fill(glm::dvec2(0.0));
    rows_.assign(length, {glm::vec4(0.0f), glm::vec4(0.0f)});
}

void WaterParticleWindHistory::step(uint32_t slot, const glm::vec2& wind) {
    /* Exact constant-wind step from assets/fountain_lite/water_wind_history.js. */
    constexpr double dt = 1.0 / 30.0;
    constexpr std::array<double, 3> taus{0.5, 1.2, 3.0};
    const glm::dvec2 velocity(wind);
    integral_ += velocity * dt;
    for (size_t i = 0; i < taus.size(); ++i) {
        const double decay = std::exp(-dt / taus[i]);
        filtered_[i] = filtered_[i] * decay + velocity * (taus[i] * (1.0 - decay));
    }
    if (std::abs(integral_.x) > 1e4 || std::abs(integral_.y) > 1e4) {
        for (auto& row : rows_) {
            row[0].x -= static_cast<float>(integral_.x);
            row[0].y -= static_cast<float>(integral_.y);
        }
        integral_ = glm::dvec2(0.0);
    }
    rows_[slot] = {glm::vec4(glm::vec2(integral_), glm::vec2(filtered_[0])),
                   glm::vec4(glm::vec2(filtered_[1]), glm::vec2(filtered_[2]))};
}

} // namespace e3d::dx12
