#pragma once

namespace e3d::dx12 {

// Takram three-clouds 0.7.6 clouds.glsl and structuredSampling.glsl, Medium preset.
// Copyright (c) Shota Matsuda, MIT; see the bundled Takram-MIT-LICENSE.txt.
inline constexpr const char* kTakramCloudMediaHlsl = R"HLSL(
Texture2D<float4> gCloudWeather : register(t0);
Texture3D<float> gCloudShape : register(t1);
Texture3D<float> gCloudDetail : register(t2);
Texture3D<float> gCloudStbn : register(t3);
SamplerState gCloudRepeat : register(s0);

static const float kCloudBottomRadius = 6360000.0;

float cloud_stbn(float2 pixel, uint frame) {
    return gCloudStbn.Load(int4(uint2(pixel) % 128u, frame % 64u, 0));
}

float2 cloud_globe_uv(float3 position) {
    const float3 n = normalize(position);
    const float3 f = abs(n);
    float2 m;
    if (all(f.yy > f.xz)) {
        m = n.y > 0.0 ? float2(-n.x, n.z) : n.xz;
    } else if (all(f.xx > f.yz)) {
        m = n.x > 0.0 ? n.yz : float2(-n.y, n.z);
    } else {
        m = n.z > 0.0 ? n.xy : float2(n.x, -n.y);
    }
    const float2 m2 = m * m;
    // Rationalize the cube-sphere coordinate. Subtracting nearly equal roots
    // collapses many metres of weather U to the same value near a face axis.
    const float radial = 1.5f + m2.x - m2.y;
    const float root = sqrt(max(0.0f, radial * radial - 6.0f * m2.x));
    const float u = m.x * sqrt(6.0f / (radial + root));
    const float v = sqrt(6.0 / (3.0 - u * u)) * m.y;
    return float2(u, v) * 0.5 + 0.5;
}

float4 cloud_remap(float4 value, float4 lower, float4 upper) {
    return saturate((value - lower) / (upper - lower));
}

struct CloudWeather {
    float4 height_fraction;
    float4 density;
};

CloudWeather cloud_sample_weather(float2 uv, float height, float mip, float2 offset,
                                  float coverage, float altitude, bool shadow) {
    CloudWeather weather;
    const float3 bottom = altitude + float3(0.0, 250.0, 6100.0);
    const float3 top = bottom + float3(650.0, 1200.0, 500.0);
    // The fourth authored layer has zero thickness and contributes no coverage.
    weather.height_fraction = float4(saturate((height - bottom) / (top - bottom)), 1.0f);
    float4 local_weather = gCloudWeather.SampleLevel(gCloudRepeat, uv * 100.0 + offset, mip);
    const float clearing = smoothstep(0.25, 0.56, local_weather.a);
    const float openness = lerp(clearing, 1.0, smoothstep(0.58, 0.94, coverage));
    const float2 core = smoothstep(0.16, 0.83, local_weather.rg * 0.68 + local_weather.aa * 0.32);
    const float2 bank_base = bottom.xy + lerp(float2(210.0, 325.0), float2(28.0, 65.0), core);
    const float2 bank_top = lerp(bottom.xy, top.xy, 0.52 + 0.48 * core);
    weather.height_fraction.xy = saturate((height - bank_base) / (bank_top - bank_base));
    const float4 biased = pow(weather.height_fraction, 0.35);
    const float4 x = clamp(biased * 2.0 - 1.0, -1.0, 1.0);
    const float4 factor = 1.0 - coverage * (1.0 - x * x);
    const float4 width = float4(0.6, 0.6, 0.5, 0.6);
    weather.density = cloud_remap(lerp(local_weather, 1.0, width), factor, factor + width);
    weather.density.xy *= openness;
    weather.density.z *= shadow ? 0.0 : lerp(0.68, 1.0, openness);
    weather.density.w = 0.0;
    return weather;
}

struct CloudMedia {
    float4 weight;
    float scattering;
    float extinction;
};

CloudMedia cloud_sample_media(CloudWeather weather, float3 position, float mip, float jitter,
                              float2 weather_offset, float3 shape_offset) {
    const float3 evolution = -normalize(position) * length(weather_offset) * 2e4;
    const float3 shape_position = (position + evolution) * 0.0003 + shape_offset;
    const float shape = gCloudShape.SampleLevel(gCloudRepeat, shape_position, 0);
    float4 density = cloud_remap(weather.density, (1.0 - shape) * float4(1.0, 1.0, 0.4, 1.0), 1.0);
    if (mip < 1.0) {
        const float detail = gCloudDetail.SampleLevel(gCloudRepeat, position * 0.006, 0);
        const float4 lift = smoothstep(0.15, 0.53, weather.height_fraction);
        const float4 cut = lerp(pow(detail, 6.0), 1.0 - detail, lift) * float4(0.36, 0.36, 0.0, 0.36);
        const float4 eroded = saturate((density * 1.74 - cut) / (1.0 - cut));
        density = lerp(density, eroded, 1.0 - smoothstep(0.15, 1.0, mip));
    }
    const float4 height_profile = 0.75 * weather.height_fraction + 0.25;
    density = saturate(density * float4(0.2, 0.2, 0.003, 0.2) * height_profile);
    const float total = density.x + density.y + density.z + density.w;
    CloudMedia media;
    media.weight = density / max(total, 1e-7f);
    media.scattering = total;
    media.extinction = media.scattering;
    return media;
}

void cloud_order_vertices(inout float4 a, inout float4 b) {
    if (a.w > b.w) {
        const float4 initial = a;
        a = b;
        b = initial;
    }
}

float3 cloud_structure_normal(float3 direction, float jitter) {
    const float a = 0.85065080835204;
    const float b = 0.5257311121191336;
    const float t = 0.6180339887498948;
    const float t2 = 0.38196601125010515;
    const float3 magnitude = abs(direction);
    const float3 selector = float3(dot(magnitude, float3(1.0, t2, -t)),
        dot(magnitude, float3(-t, 1.0, t2)), dot(magnitude, float3(t2, -t, 1.0)));
    const float3 octant = sign(direction);
    const float3 p = (selector.x > 0.0 ? float3(a, b, 0.0) : float3(-b, 0.0, a)) * octant;
    const float3 q = (selector.y > 0.0 ? float3(0.0, a, b) : float3(a, -b, 0.0)) * octant;
    const float3 r = (selector.z > 0.0 ? float3(b, 0.0, a) : float3(0.0, a, -b)) * octant;
    const float3 basis = float3(0.5, 0.5, 1.0);
    float4 first = float4(p, dot(p, basis));
    float4 middle = float4(q, dot(q, basis));
    float4 last = float4(r, dot(r, basis));
    cloud_order_vertices(first, middle);
    cloud_order_vertices(middle, last);
    cloud_order_vertices(first, middle);
    float3 weights = exp(float3(dot(first.xyz, direction), dot(middle.xyz, direction), dot(last.xyz, direction)) * 40.0);
    weights /= weights.x + weights.y + weights.z;
    return jitter < weights.x ? first.xyz : (jitter < weights.x + weights.y ? middle.xyz : last.xyz);
}

void cloud_intersect_strata(float3 normal, float3 origin, float3 direction, float period,
                            out float offset, out float step_size) {
    const float projection = dot(direction, normal);
    step_size = period / abs(projection);
    const float location = dot(origin, normal);
    offset = -(location - floor(location / period) * period) / projection;
    if (offset < 0.0) offset += step_size;
}

float4 cloud_sphere_entry(float3 origin, float3 direction, float4 radius) {
    const float b = 2.0 * dot(direction, origin);
    const float4 c = dot(origin, origin) - radius * radius;
    const float4 discriminant = b * b - 4.0 * c;
    return lerp((-b - sqrt(max(0.0, discriminant))) * 0.5, -1.0, step(discriminant, 0.0));
}
)HLSL";

}  // namespace e3d::dx12
