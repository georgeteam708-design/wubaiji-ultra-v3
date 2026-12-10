#pragma once

namespace e3d::dx12 {

// Port of the installed assets/fountain_lite/precipitation.js. The soft-depth
// uniform is disabled by Environment.captureSceneDepth in the released view.
inline constexpr char kPrecipitationHlsl[] = R"HLSL(
cbuffer PrecipitationCB : register(b0) {
    float4x4 uView;
    float4x4 uProjection;
    float4 uCenterTime;
    float4 uTintPixel;
    float4 uWindWater;
    uint4 uType;
};

struct PrecipitationVertex {
    float4 position : SV_Position;
    float2 quad : TEXCOORD0;
    float opacity : TEXCOORD1;
    float phase : TEXCOORD2;
};

float hash1(float n) { return frac(sin(n) * 43758.5453); }

uint hashSeed(uint n) {
    n = (n ^ (n >> 16)) * 0x7feb352du;
    n = (n ^ (n >> 15)) * 0x846ca68bu;
    return n ^ (n >> 16);
}

float uniformSeed(uint n) {
    return float(hashSeed(n) >> 8) * (1.0 / 16777216.0);
}

float4 seedFor(uint id) {
    // Web independently draws three Math.random values for every instance
    // during construction. Distinct streams preserve that distribution.
    const uint n = 3u * (id + uType.x * 60000u) + 1u;
    return float4(uniformSeed(n) - 0.5, uniformSeed(n + 1u),
                  uniformSeed(n + 2u) - 0.5, float(id));
}

PrecipitationVertex hiddenVertex() {
    PrecipitationVertex v = (PrecipitationVertex)0;
    v.position = float4(2.0, 2.0, 2.0, 1.0);
    return v;
}

PrecipitationVertex visibleVertex(float4 viewPosition, float2 quad, float opacity, float phase) {
    PrecipitationVertex v;
    v.position = mul(uProjection, viewPosition);
    v.quad = quad;
    v.opacity = opacity;
    v.phase = phase;
    return v;
}

float3 fallingPosition(float4 seed, float box, float top, float drift, float fall, float2 sway) {
    float3 p = float3(seed.x * box, top * (1.0 - fall), seed.z * box);
    p.xz += uWindWater.xy * drift + sway;
    p.xz = uCenterTime.xz + (frac((p.xz - uCenterTime.xz) / box + 0.5) - 0.5) * box;
    p.y += uWindWater.z;
    return p;
}

PrecipitationVertex rainVertex(float2 corner, float4 seed) {
    const float speed = 8.60 * lerp(0.78, 1.22, hash1(seed.w * 0.713 + 3.1));
    const float fall = frac(seed.y + uCenterTime.w * speed / 22.0);
    const float3 p = fallingPosition(seed, 34.0, 22.0, fall * 22.0 / speed, fall, 0.0);
    if (p.y < uWindWater.z + 0.02) return hiddenVertex();

    const float3 velocity = float3(uWindWater.x, -speed, uWindWater.y);
    const float3 tail = p - velocity * 0.022 * lerp(0.8, 1.3, hash1(seed.w * 1.37));
    const float4 head_view = mul(uView, float4(p, 1.0));
    const float4 tail_view = mul(uView, float4(tail, 1.0));
    if (head_view.z > -0.35 && tail_view.z > -0.35) return hiddenVertex();

    const float2 axis = head_view.xy - tail_view.xy;
    const float2 across = length(axis) > 1e-5 ? normalize(float2(-axis.y, axis.x)) : float2(1.0, 0.0);
    const float depth = max(0.35, -head_view.z);
    const float width = max(0.0035, uTintPixel.w * 1.25 * depth);
    float4 position = lerp(tail_view, head_view, corner.y);
    position.xy += across * corner.x * width * 0.5;
    const float nearFade = smoothstep(0.35, 2.2, depth);
    const float farFade = 1.0 - smoothstep(10.9, 17.0, length(p.xz - uCenterTime.xz));
    const float topFade = smoothstep(0.0, 0.06, fall);
    const float coverage = clamp(0.0035 / width * 2.2, 0.35, 1.0);
    return visibleVertex(position, corner,
        nearFade * farFade * topFade * coverage * (0.55 + 0.45 * uWindWater.w) * exp(-depth / 16.0), 0.0);
}

PrecipitationVertex splashVertex(float2 corner, float4 seed) {
    const float rate = lerp(1.3, 2.6, hash1(seed.w * 0.37));
    const float cycle = uCenterTime.w * rate + seed.y * 13.0;
    const float life = frac(cycle) / 0.28;
    if (life >= 1.0) return hiddenVertex();

    const float slot = floor(cycle);
    const float2 spot = float2(hash1(seed.w * 1.7 + slot * 3.13),
                               hash1(seed.w * 2.9 + slot * 5.71)) - 0.5;
    const float3 base = float3(uCenterTime.x + spot.x * 32.0, uWindWater.z + 0.01,
                               uCenterTime.z + spot.y * 32.0);
    const float size = lerp(0.10, 0.22, hash1(seed.w * 4.3 + slot)) * (0.7 + 0.3 * uWindWater.w);
    float4 position = mul(uView, float4(base, 1.0));
    position.xy += float2(corner.x * size, (corner.y * 1.1 + 0.05) * size * 1.4);
    const float d = length(base.xz - uCenterTime.xz);
    const float opacity = (1.0 - smoothstep(8.8, 16.0, d)) * smoothstep(0.8, 2.5, -position.z);
    return visibleVertex(position, corner, opacity, life);
}

PrecipitationVertex snowVertex(float2 corner, float4 seed) {
    const float size = lerp(0.005, 0.035, pow(hash1(seed.w * 0.91), 2.6));
    const float speed = 0.95 * lerp(0.65, 1.35, hash1(seed.w * 2.3)) * (0.75 + size * 12.0);
    const float fall = frac(seed.y + uCenterTime.w * speed / 15.0);
    const float ph = seed.w * 1.913;
    const float time = uCenterTime.w;
    const float2 sway = float2(
        sin(time * 1.3 + ph) + 0.45 * sin(time * 3.1 + ph * 2.7),
        cos(time * 1.1 + ph * 1.3) + 0.45 * sin(time * 2.6 + ph * 0.7)) * 0.35;
    const float3 p = fallingPosition(seed, 28.0, 15.0, fall * 15.0 / speed * 1.1, fall, sway);
    const float waterFade = smoothstep(uWindWater.z + 0.02, uWindWater.z + 0.45, p.y);
    if (waterFade <= 0.0) return hiddenVertex();

    float4 position = mul(uView, float4(p, 1.0));
    const float depth = max(0.3, -position.z);
    const float radius = max(size, uTintPixel.w * 1.6 * depth);
    const float2 c = float2(corner.x, corner.y * 2.0 - 1.0);
    position.xy += c * radius;
    const float spin = time * (0.6 + hash1(seed.w * 5.1)) + seed.x * 31.0;
    const float nearFade = smoothstep(0.3, 1.6, depth);
    const float farFade = 1.0 - smoothstep(8.4, 14.0, length(p.xz - uCenterTime.xz));
    const float opacity = nearFade * farFade * waterFade * smoothstep(0.0, 0.05, fall) *
                          clamp(size / radius * 1.4, 0.3, 1.0) * (0.6 + 0.4 * uWindWater.w);
    return visibleVertex(position, c, opacity, spin);
}

PrecipitationVertex vs_precipitation(uint vertex : SV_VertexID, uint instance : SV_InstanceID) {
    const float2 corner = float2((vertex & 1u) ? 1.0 : -1.0, vertex >> 1u);
    const float4 seed = seedFor(instance);
    [branch] if (uType.x == 0u) return rainVertex(corner, seed);
    [branch] if (uType.x == 1u) return splashVertex(corner, seed);
    return snowVertex(corner, seed);
}

float4 precipitationColor(PrecipitationVertex v) {
    if (v.opacity <= 0.002) discard;
    if (uType.x == 0u) {
        const float across = 1.0 - v.quad.x * v.quad.x;
        const float along = smoothstep(0.0, 0.25, v.quad.y) *
                            (1.0 - smoothstep(0.85, 1.0, v.quad.y) * 0.4);
        const float alpha = across * along * v.opacity * 0.42;
        if (alpha <= 0.002) discard;
        return float4(uTintPixel.rgb * (0.82 + 0.45 * across), alpha);
    }
    if (uType.x == 1u) {
        const float spread = 0.25 + 0.75 * v.phase;
        const float rise = sin(v.phase * 3.14159) * 0.75;
        float ring = 0.0;
        [unroll] for (int k = 0; k < 7; ++k) {
            const float side = (float(k) - 3.0) / 3.0;
            const float2 d = v.quad - float2(side * spread, rise * (1.0 - side * side * 0.6));
            ring += exp(-dot(d, d) * 220.0);
        }
        const float jet = exp(-v.quad.x * v.quad.x * 260.0) *
                          smoothstep(rise + 0.25, rise * 0.6, v.quad.y) *
                          step(0.0, v.quad.y) * (1.0 - v.phase);
        const float y = v.quad.y - 0.02;
        const float sheet = exp(-y * y * 120.0) * exp(-v.quad.x * v.quad.x * 3.0) * (1.0 - v.phase) * 0.5;
        const float alpha = saturate(ring + jet + sheet) * (1.0 - v.phase * v.phase) * v.opacity * 0.8;
        if (alpha <= 0.003) discard;
        return float4(uTintPixel.rgb * 1.15, alpha);
    }
    const float cs = cos(v.phase);
    const float sn = sin(v.phase);
    const float2 q = float2(cs * v.quad.x + sn * v.quad.y, -sn * v.quad.x + cs * v.quad.y);
    const float r = length(q);
    const float angle = atan2(q.y, q.x);
    const float edge = 0.92 + 0.06 * sin(angle * 3.0 + v.phase) +
                       0.04 * sin(angle * 5.0 - v.phase * 1.7);
    const float alpha = smoothstep(edge, edge * 0.2, r) * v.opacity;
    if (alpha <= 0.003) discard;
    return float4(uTintPixel.rgb * (1.05 + 0.25 * (1.0 - r)), alpha * 0.92);
}

struct MainPrecipitation {
    float4 color : SV_Target0;
    float reactive : SV_Target2;
};

[earlydepthstencil]
MainPrecipitation ps_precipitation_main(PrecipitationVertex v) {
    MainPrecipitation output;
    output.color = precipitationColor(v);
    output.reactive = 0.85;
    return output;
}

[earlydepthstencil]
float4 ps_precipitation_capture(PrecipitationVertex v) : SV_Target0 {
    return precipitationColor(v);
}
)HLSL";

} // namespace e3d::dx12
