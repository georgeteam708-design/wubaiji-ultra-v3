#pragma once

#include <array>
#include <cstdint>
#include <vector>

namespace e3d::dx12 {

inline constexpr uint32_t kOceanSize = 128;
inline constexpr uint32_t kOceanCascades = 3;
inline constexpr std::array<float, kOceanCascades> kOceanLengths{256.0f, 32.0f, 4.0f};

/* Initial complex amplitudes; components 2/3 are the conjugate partner. */
using OceanFrequency = std::array<float, 4>;

float ocean_wind_speed(float wind_x, float wind_z);

class OceanSpectrum {
public:
    /* Match ReferenceWater's finite half-metre/second wind steps. */
    bool update(float wind_x, float wind_z);
    float wind_speed() const { return wind_; }
    const std::vector<OceanFrequency>& frequencies() const { return frequencies_; }
    const std::array<float, kOceanCascades>& height_rms() const { return height_rms_; }

private:
    void initialize_cascade(uint32_t cascade);

    std::vector<OceanFrequency> frequencies_;
    std::array<float, kOceanCascades> height_rms_{};
    float wind_ = -1.0f;
};

}  // namespace e3d::dx12
