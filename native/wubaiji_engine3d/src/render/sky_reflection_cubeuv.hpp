#pragma once

namespace e3d::dx12 {

// Three.js r185 CubeUV conventions, translated from cube_uv_reflection_fragment.glsl.js.
// Copyright (c) 2010-2026 three.js authors. MIT; see assets/output_preview/vendor/three/LICENSE.
// Atlas row 0 represents WebGL's logical y=0. The texture contains one hardware mip.
inline constexpr const char* kSkyCubeUvHlsl = R"HLSL(
float3 sky_cube_uv_direction(float2 uv, uint face) {
    const float2 p = 2.0 * uv - 1.0;
    switch (face) {
    case 0: return float3(1.0, p.y, p.x);
    case 1: return float3(-p.x, 1.0, -p.y);
    case 2: return float3(-p.x, p.y, 1.0);
    case 3: return float3(-1.0, p.y, -p.x);
    case 4: return float3(-p.x, -1.0, p.y);
    default: return float3(p.x, p.y, -1.0);
    }
}

uint sky_cube_uv_face(float3 direction) {
    const float3 magnitude = abs(direction);
    if (magnitude.x > magnitude.z && magnitude.x > magnitude.y) return direction.x > 0.0 ? 0 : 3;
    if (magnitude.x <= magnitude.z && magnitude.z > magnitude.y) return direction.z > 0.0 ? 2 : 5;
    return direction.y > 0.0 ? 1 : 4;
}

float2 sky_cube_uv_coordinates(float3 d, uint face) {
    float2 p = float2(0.0, 0.0);
    switch (face) {
    case 0: p = float2(d.z, d.y) / abs(d.x); break;
    case 1: p = float2(-d.x, -d.z) / abs(d.y); break;
    case 2: p = float2(-d.x, d.y) / abs(d.z); break;
    case 3: p = float2(-d.z, d.y) / abs(d.x); break;
    case 4: p = float2(-d.x, d.z) / abs(d.y); break;
    case 5: p = float2(d.x, d.y) / abs(d.z); break;
    }
    return 0.5 * (p + 1.0);
}

float3 sky_atlas_bilinear(Texture2D<float4> atlas, SamplerState clamp_sampler, float3 direction, float mip) {
    const uint face = sky_cube_uv_face(direction);
    const float filter = max(4.0 - mip, 0.0);
    const float face_size = exp2(max(mip, 4.0));
    float2 uv = sky_cube_uv_coordinates(direction, face) * (face_size - 2.0) + 1.0;
    uv.x += float(face % 3u) * face_size;
    uv.y += face >= 3u ? face_size : 0.0;
    uv.x += filter * 48.0;
    uv.y += 4.0 * (256.0 - face_size);
    return atlas.SampleLevel(clamp_sampler, uv / float2(768.0, 1024.0), 0).rgb;
}

float sky_atlas_roughness_mip(float roughness) {
    if (roughness >= 0.8) return (1.0 - roughness) / (1.0 - 0.8) - 2.0;
    if (roughness >= 0.4) return (0.8 - roughness) * 3.0 / (0.8 - 0.4) - 1.0;
    if (roughness >= 0.305) return (0.4 - roughness) / (0.4 - 0.305) + 2.0;
    if (roughness >= 0.21) return (0.305 - roughness) / (0.305 - 0.21) + 3.0;
    return -2.0 * log2(1.16 * roughness);
}

float3 sky_atlas_radiance(Texture2D<float4> atlas, SamplerState clamp_sampler, float3 direction, float roughness) {
    const float mip = clamp(sky_atlas_roughness_mip(roughness), -2.0, 8.0);
    const float blend = frac(mip);
    const float lower = floor(mip);
    const float3 color = sky_atlas_bilinear(atlas, clamp_sampler, direction, lower);
    if (blend == 0.0) return color;
    return lerp(color, sky_atlas_bilinear(atlas, clamp_sampler, direction, lower + 1.0), blend);
}
)HLSL";

}  // namespace e3d::dx12
