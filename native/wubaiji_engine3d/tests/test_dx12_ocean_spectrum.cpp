#include "render/ocean_refraction.hpp"
#include "scene/ocean_spectrum.hpp"
#include "scene/ocean_level.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>

using namespace e3d::dx12;

namespace {

void check(bool condition, const char* text) {
    if (condition) return;
    std::fprintf(stderr, "%s\n", text);
    std::exit(EXIT_FAILURE);
}

struct GoldenSample {
    uint32_t band;
    uint32_t texel;
    OceanFrequency expected;
};

/* Captured from reference spectrum.ts (128 cells, 47 m wavelength). */
constexpr std::array<GoldenSample, 3> kBreezeGolden{{
    {0, 6462, {0.000827738724f, -0.001449640025f, 0.001708382973f, 0.000247353571f}},
    {1, 8258, {-0.008822133765f, 0.018192321062f, 0.002296423307f, 0.003094136948f}},
    {2, 8258, {-0.005612157751f, 0.003168817610f, -0.001160837361f, 0.002539007459f}},
}};
constexpr std::array<GoldenSample, 3> kStrongWindGolden{{
    {0, 6462, {0.002301492728f, -0.004030663054f, 0.004750086926f, 0.000687756226f}},
    {1, 8258, {-0.024529570714f, 0.050582982600f, 0.006385108456f, 0.008603117429f}},
    {2, 8258, {-0.015604369342f, 0.008810764179f, -0.003227659501f, 0.007059603464f}},
}};

void check_golden(const OceanSpectrum& ocean, const std::array<GoldenSample, 3>& golden) {
    check(ocean.frequencies().size() == kOceanSize * kOceanSize * kOceanCascades, "Incorrect FFT layout");
    for (const auto& sample : golden) {
        const auto& value = ocean.frequencies()[sample.band * kOceanSize * kOceanSize + sample.texel];
        for (uint32_t i = 0; i < value.size(); ++i) {
            check(std::abs(value[i] - sample.expected[i]) <= 2.0e-7f * std::abs(sample.expected[i]),
                  "Native initial spectrum differs from the Web reference seed");
        }
    }
}

void check_orthographic_mirror() {
    CameraState camera;
    camera.pitch_radians = 1.2f;
    camera.target.y = 2.0f;
    const auto projection = camera.projection_matrix(16.0f / 9.0f, true);
    auto mirror = glm::mat4(1.0f);
    mirror[1][1] = -1.0f;
    mirror[3][1] = 2.0f * camera.target.y;
    const auto view = camera.view_matrix() * mirror;
    const auto vp = mirror_projection(projection, view, camera.target.y, camera.effective_far()) * view;
    const auto above = vp * glm::vec4(2.0f, camera.target.y + 6.0f, 0.0f, 1.0f);
    const auto below = vp * glm::vec4(2.0f, camera.target.y - 0.1f, 0.0f, 1.0f);
    check(std::abs(above.x) < above.w && std::abs(above.y) < above.w &&
          above.z >= 0.0f && above.z <= above.w, "Orthographic mirror clipped an above-water fixture");
    check(below.z < 0.0f, "Orthographic mirror admitted submerged geometry");
}

void check_capture_cadence() {
    WaterCaptureCadence cadence;
    const auto expect = [&](double now, bool mirror, bool force, bool live, bool refraction, bool reflection) {
        const auto due = cadence.due(now, mirror, force, live);
        check(due.refraction == refraction && due.reflection == reflection, "Water capture cadence differs from the Web reference");
        cadence.captured(now, due);
    };
    expect(0.0, true, false, false, true, true);
    expect(0.08, true, false, false, false, false);
    expect(0.09, true, false, false, true, false);
    expect(0.10, true, false, false, false, true);
    expect(0.11, true, false, true, false, true);
    expect(0.22, true, false, true, true, true);
    expect(0.23, true, true, true, true, true);
    expect(0.12, false, true, true, true, false);
}

}  // namespace

int main() {
    check_capture_cadence();
    check_orthographic_mirror();
    OceanSpectrum ocean;
    check(ocean.update(0.0f, 0.0f) && ocean.wind_speed() == 8.0f, "Default sea breeze");
    check_golden(ocean, kBreezeGolden);
    check(std::abs(ocean.height_rms()[0] - 0.3537278103f) < 1.0e-7f, "Default wave height RMS");
    check(!ocean.update(0.0f, 8.1f), "Repeating quantized wind must preserve the spectrum");
    check(ocean.update(19.49f, 0.0f) && ocean.wind_speed() == 19.5f, "Wind step quantization");
    check_golden(ocean, kStrongWindGolden);
    check(std::abs(ocean.height_rms()[2] - 0.0632266262f) < 1.0e-7f, "Capillary wave height RMS");
    const std::array pool{1.10f, 1.28f, 1.29f, 1.33f, 12.0f, 12.0f, 12.0f, 12.0f};
    check(std::abs(ocean_pool_level(pool, 0.15f) - 1.15f) < 1.0e-6f, "Exclude raised jets from pool height");
    check(!has_authored_ocean_level(0.0f) && !has_authored_ocean_level(-0.02f), "Automatic water presets");
    check(has_authored_ocean_level(1.2f), "Preserve authored water height");
    return EXIT_SUCCESS;
}
