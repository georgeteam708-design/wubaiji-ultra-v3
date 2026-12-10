#pragma once

namespace e3d::dx12 {

// Three r185 sRGB and the Web preview's FSR1 reversible tone-map. MIT; see
// assets/output_preview/vendor/three/LICENSE and assets/fountain_lite/vendor/fidelityfx-fsr1/LICENSE.txt.
inline constexpr char kDisplayHdrHlsl[] = R"HLSL(
float3 displayOetf(float3 color) {
    return lerp(pow(max(color, 0.0), 0.41666) * 1.055 - 0.055,
                color * 12.92, step(color, 0.0031308));
}

float3 displayWorkingHdr(float3 color) {
    return color / (1.0 + max(color.r, max(color.g, color.b)));
}

float3 displayRestoreHdr(float3 encoded) {
    float3 rgb = max(encoded, 0.0);
    float3 c = lerp(pow(rgb * 0.9478672986 + 0.0521327014, 2.4),
                    rgb * 0.0773993808, step(rgb, 0.04045));
    return c / max(1.0 / 32768.0, 1.0 - max(c.r, max(c.g, c.b)));
}
)HLSL";

} // namespace e3d::dx12
