#include "scene/ocean_spectrum.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <numbers>

namespace e3d::dx12 {
namespace {

constexpr double kGravity = 9.81;
constexpr double kTau = 2.0 * std::numbers::pi;
constexpr double kReferenceWavelength = 47.0;
constexpr uint32_t kCascadePixels = kOceanSize * kOceanSize;

/* Keep the round-to-float boundaries of the reference's Float32Array. */
double random_uniform(uint32_t& state) {
    state = state * 1664525u + 1013904223u;
    return (static_cast<double>(state) + 1.0) / 4294967297.0;
}

double amplitude(double kx, double kz, double k, double dk, double peak, bool capillary) {
    const double omega = std::sqrt(kGravity * k);
    const double sigma = omega <= peak ? 0.07 : 0.09;
    const double peak_distance = (omega - peak) / (sigma * peak);
    const double enhancement = std::exp(-peak_distance * peak_distance * 0.5);
    const double density_omega = 0.0081 * kGravity * kGravity / std::pow(omega, 5.0)
        * std::exp(-1.25 * std::pow(peak / omega, 4.0)) * std::pow(3.3, enhancement);
    const double alignment = std::max((kx * 0.94 + kz * 0.342) / k, 0.0);
    const double directional = 0.12 + 0.88 * std::pow(alignment, 4.0);
    const double damping = capillary ? std::exp(-std::pow(k / 18.0, 2.0)) : 1.0;
    const double density_k = density_omega * 0.5 * std::sqrt(kGravity / k) / k;
    return std::sqrt(density_k * directional * damping * dk * dk * 0.5);
}

}  // namespace

float ocean_wind_speed(float wind_x, float wind_z) {
    const double magnitude = std::hypot(static_cast<double>(wind_x), static_cast<double>(wind_z));
    const double breeze = std::isfinite(magnitude) && magnitude > 0.01 ? magnitude : 8.0;
    return static_cast<float>(std::round(breeze * 2.0) * 0.5);
}

bool OceanSpectrum::update(float wind_x, float wind_z) {
    const float speed = ocean_wind_speed(wind_x, wind_z);
    if (speed == wind_) return false;
    wind_ = speed;
    frequencies_.assign(kOceanCascades * kCascadePixels, {});
    for (uint32_t cascade = 0; cascade < kOceanCascades; ++cascade) {
        initialize_cascade(cascade);
    }
    return true;
}

void OceanSpectrum::initialize_cascade(uint32_t cascade) {
    const std::array<double, kOceanCascades + 1> edges{0.00001, kTau / 18.0, kTau / 2.0,
        std::numeric_limits<double>::infinity()};
    const std::array<double, kOceanCascades> rms{0.7, 0.23, 0.045};
    const double dk = kTau / kOceanLengths[cascade];
    const double peak = std::sqrt(kGravity * kTau / kReferenceWavelength);
    uint32_t seed = 73013u + cascade * 9749u;
    double variance = 0.0;
    auto* modes = frequencies_.data() + cascade * kCascadePixels;

    /* Match source spectrum.ts sample order, including skipped DC and Nyquist axes. */
    for (uint32_t z = 1; z < kOceanSize; ++z) {
        const double kz = (static_cast<double>(z) - kOceanSize / 2) * dk;
        for (uint32_t x = 1; x < kOceanSize; ++x) {
            const double kx = (static_cast<double>(x) - kOceanSize / 2) * dk;
            const double k = std::hypot(kx, kz);
            if (k < edges[cascade] || k >= edges[cascade + 1]) continue;
            const double radius = amplitude(kx, kz, k, dk, peak, cascade == 2)
                * std::sqrt(-2.0 * std::log(random_uniform(seed)));
            const double phase = kTau * random_uniform(seed);
            const double re = radius * std::cos(phase);
            const double im = radius * std::sin(phase);
            modes[z * kOceanSize + x] = {static_cast<float>(re), static_cast<float>(im), 0.0f, 0.0f};
            variance += 2.0 * (re * re + im * im);
        }
    }

    const double target = rms[cascade] * (0.035 + std::pow(static_cast<double>(wind_) / 15.0, 1.2));
    const double scale = variance > 0.0 ? target / std::sqrt(variance) : 0.0;
    height_rms_[cascade] = static_cast<float>(target);
    for (uint32_t i = 0; i < kCascadePixels; ++i) {
        modes[i][0] = static_cast<float>(modes[i][0] * scale);
        modes[i][1] = static_cast<float>(modes[i][1] * scale);
    }
    for (uint32_t z = 0; z < kOceanSize; ++z) {
        for (uint32_t x = 0; x < kOceanSize; ++x) {
            const uint32_t other_z = (kOceanSize - z) % kOceanSize;
            const uint32_t other_x = (kOceanSize - x) % kOceanSize;
            auto& mode = modes[z * kOceanSize + x];
            const auto& partner = modes[other_z * kOceanSize + other_x];
            mode[2] = partner[0];
            mode[3] = -partner[1];
        }
    }
}

}  // namespace e3d::dx12
