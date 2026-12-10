#pragma once

namespace e3d::dx12 {

/* Compute form of the existing Web water spectral evolution, inverse FFT and derivatives. */
inline constexpr const char* kOceanSpectrumHlsl = R"HLSL(
cbuffer OceanCB : register(b0) {
    float uTime;
    float uDelta;
    float uWind;
    uint uHistoryValid;
    float3 uHeightRms;
    uint uMipSize;
}
StructuredBuffer<float4> gInitial : register(t0);
Texture2DArray<float4> gInput : register(t1);
Texture2DArray<float4> gHistory : register(t2);
RWTexture2DArray<float4> gOutput : register(u0);
SamplerState gWrap : register(s0);

static const uint kSize = 128;
static const float kTau = 6.283185307;
static const float kCascadeLength[3] = {256.0, 32.0, 4.0};
static const float kChoppiness[3] = {1.18, 1.08, 0.42};
groupshared float4 gButterfly[256];

float2 complex_product(float2 a, float2 b) {
    return float2(a.x * b.x - a.y * b.y, a.x * b.y + a.y * b.x);
}

float4 evolve(uint x, uint z, uint cascade) {
    const float2 k = (float2(x, z) - 64.0) * (kTau / kCascadeLength[cascade]);
    const float magnitude = length(k);
    float sine, cosine;
    sincos(sqrt(9.81 * magnitude) * uTime, sine, cosine);
    const float4 h0 = gInitial[(cascade * kSize + z) * kSize + x];
    const float2 h = (complex_product(h0.xy, float2(cosine, -sine))
                    + complex_product(h0.zw, float2(cosine, sine))) * (kSize * kSize);
    const float2 ih = float2(-h.y, h.x) * (kChoppiness[cascade] / max(magnitude, 0.00001));
    const float2 dx = ih * k.x;
    return float4(h + float2(-dx.y, dx.x), ih * k.y);
}

float4 inverse_fft_lane(uint lane, float4 bit_reversed_input) {
    gButterfly[lane] = bit_reversed_input;
    GroupMemoryBarrierWithGroupSync();
    uint source = 0;
    [unroll]
    for (uint half_size = 1; half_size < kSize; half_size *= 2) {
        const uint local = lane & (half_size - 1);
        const uint first = (lane & ~(2 * half_size - 1)) + local;
        const float4 a = gButterfly[source + first];
        const float4 b = gButterfly[source + first + half_size];
        float sine, cosine;
        sincos(3.141592654 * (float)local / half_size, sine, cosine);
        const float2 rotation = float2(cosine, sine);
        const float4 rotated = float4(complex_product(b.xy, rotation), complex_product(b.zw, rotation));
        const float sign = (lane & half_size) == 0 ? 1.0 : -1.0;
        const uint target = kSize - source;
        gButterfly[target + lane] = (a + rotated * sign) * 0.5;
        GroupMemoryBarrierWithGroupSync();
        source = target;
    }
    return gButterfly[source + lane];
}

[numthreads(128, 1, 1)]
void cs_ocean_rows(uint3 group : SV_GroupID, uint lane : SV_GroupIndex) {
    const uint reversed = reversebits(lane) >> 25;
    const float4 spatial = inverse_fft_lane(lane, evolve(reversed, group.x, group.y));
    gOutput[uint3(lane, group.x, group.y)] = spatial;
}

[numthreads(128, 1, 1)]
void cs_ocean_columns(uint3 group : SV_GroupID, uint lane : SV_GroupIndex) {
    const uint reversed = reversebits(lane) >> 25;
    const float4 spectral = gInput.Load(int4(group.x, reversed, group.y, 0));
    const float4 spatial = inverse_fft_lane(lane, spectral);
    const float sign = ((group.x + lane) & 1) == 0 ? 1.0 : -1.0;
    gOutput[uint3(group.x, lane, group.y)] = float4(spatial.yxz * sign, 1.0);
}

float3 displacement(int2 coordinate, uint cascade) {
    return gInput.Load(int4(coordinate & 127, cascade, 0)).xyz;
}

[numthreads(8, 8, 1)]
void cs_ocean_derivatives(uint3 at : SV_DispatchThreadID) {
    const int2 texel = int2(at.xy);
    const float length_m = kCascadeLength[at.z];
    const float grad_scale = kSize / (2.0 * length_m);
    const float3 dx = (displacement(texel + int2(1, 0), at.z) - displacement(texel - int2(1, 0), at.z)) * grad_scale;
    const float3 dz = (displacement(texel + int2(0, 1), at.z) - displacement(texel - int2(0, 1), at.z)) * grad_scale;
    const float jacobian = (1.0 + dx.x) * (1.0 + dz.z) - dx.z * dz.x;
    const float3 normal = normalize(cross(dz + float3(0.0, 0.0, 1.0), dx + float3(1.0, 0.0, 0.0)));
    const float height = displacement(texel, at.z).y;
    const float2 uv = (at.xy + 0.5) / kSize;
    const float2 drift = float2(0.94, 0.342) * uWind * 0.035 * uDelta / length_m;
    const float previous = uHistoryValid != 0
        ? gHistory.SampleLevel(gWrap, float3(uv - drift, at.z), 0).a * exp(-uDelta * 1.6) : 0.0;
    const float elevated = smoothstep(1.05, 2.3, height / max(uHeightRms[at.z], 0.001));
    const float compression = 1.0 - smoothstep(0.7, 0.98, jacobian);
    const float breaking = length_m >= 10.0
        ? smoothstep(0.24, 0.76, elevated * compression) * smoothstep(4.0, 12.0, uWind) : 0.0;
    gOutput[at] = float4(normal, max(previous, breaking));
}

[numthreads(8, 8, 1)]
void cs_ocean_mip(uint3 at : SV_DispatchThreadID) {
    if (at.x >= uMipSize || at.y >= uMipSize) return;
    const int2 base = int2(at.xy) * 2;
    const float4 a = gInput.Load(int4(base, at.z, 0));
    const float4 b = gInput.Load(int4(base + int2(1, 0), at.z, 0));
    const float4 c = gInput.Load(int4(base + int2(0, 1), at.z, 0));
    const float4 d = gInput.Load(int4(base + int2(1, 1), at.z, 0));
    gOutput[at] = (a + b + c + d) * 0.25;
}

// Reference foam texture from reference_foam.js, originally tidewater.
// Copyright (c) 2026 DRG Software Solutions LLC. MIT; see vendor/tidewater/LICENSE.
float2 foam_hash(float2 p) {
    return frac(sin(float2(dot(p, float2(127.1, 311.7)), dot(p, float2(269.5, 183.3)))) * 43758.5453);
}

float2 foam_wrap(float2 p, float cells) {
    return p - floor(p / cells) * cells;
}

float foam_worley(float2 uv, float cells) {
    const float2 p = uv * cells;
    const float2 cell = floor(p);
    const float2 local = frac(p);
    float nearest = 8.0;
    [unroll] for (int y = -1; y <= 1; ++y) {
        [unroll] for (int x = -1; x <= 1; ++x) {
            const float2 offset = float2(x, y);
            nearest = min(nearest, length(offset + foam_hash(foam_wrap(cell + offset, cells)) - local));
        }
    }
    return nearest;
}

float foam_value_noise(float2 uv, float cells) {
    const float2 p = uv * cells;
    const float2 cell = floor(p);
    const float2 f = frac(p);
    const float2 u = f * f * (3.0 - 2.0 * f);
    return lerp(
        lerp(foam_hash(foam_wrap(cell, cells)).x, foam_hash(foam_wrap(cell + float2(1, 0), cells)).x, u.x),
        lerp(foam_hash(foam_wrap(cell + float2(0, 1), cells)).x, foam_hash(foam_wrap(cell + 1.0, cells)).x, u.x), u.y);
}

float foam_fbm(float2 uv, float cells, int octaves) {
    float value = 0.0;
    float total = 0.0;
    float amplitude = 0.5;
    for (int octave = 0; octave < octaves; ++octave) {
        value += foam_value_noise(uv, cells) * amplitude;
        total += amplitude;
        cells *= 2.0;
        amplitude *= 0.5;
    }
    return value / total;
}

[numthreads(8, 8, 1)]
void cs_ocean_foam(uint3 at : SV_DispatchThreadID) {
    const float2 uv = (at.xy + 0.5) / uMipSize;
    const float2 warp = (float2(foam_fbm(uv, 3.0, 4), foam_fbm(uv + 0.43, 3.0, 4)) - 0.5) * 0.14;
    const float2 warped = uv + warp;
    const float density = foam_fbm(warped, 4.0, 6);
    const float hole_a = 1.0 - smoothstep(0.12, 0.28, foam_worley(warped, 7.0) + (foam_fbm(uv, 16.0, 3) - 0.5) * 0.25);
    const float hole_b = 1.0 - smoothstep(0.16, 0.30, foam_worley(warped + 0.17, 19.0) + (foam_fbm(uv, 32.0, 2) - 0.5) * 0.3);
    const float hole_c = 1.0 - smoothstep(0.18, 0.32, foam_worley(warped + 0.61, 47.0));
    const float holes = saturate(hole_a * 0.9 + hole_b * 0.7 + hole_c * 0.45);
    const float bubbles = (1.0 - smoothstep(0.08, 0.24, foam_worley(uv + 0.33, 140.0))) * 0.8
                        + (1.0 - smoothstep(0.05, 0.20, foam_worley(uv + 0.71, 260.0))) * 0.5;
    gOutput[at] = float4(saturate(density * 1.35 - holes * 0.55 + bubbles * 0.08), saturate(bubbles),
                        foam_fbm(uv, 2.0, 3), foam_fbm(uv + warp * 2.0, 12.0, 4));
}
)HLSL";

}  // namespace e3d::dx12
