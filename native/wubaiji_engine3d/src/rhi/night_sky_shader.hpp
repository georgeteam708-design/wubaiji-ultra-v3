#pragma once

namespace e3d::dx12 {

// HLSL translation of the released workspace night_stars.js and its
// galactic bake. Catalogue bytes stay in the original Takram assets.
inline constexpr const char* kNightSkyHlsl = R"HLSL(
float nightHash(float3 p) {
    p = frac(p * 0.1031);
    p += dot(p, p.zyx + 31.32);
    return frac((p.x + p.y) * p.z);
}

float3 nightTransmit(float y) {
    float airmass = 1.0 / (y + 0.025 * exp(-11.0 * y));
    return exp2(-1.3287712 * float3(0.12, 0.2, 0.32) * airmass);
}

float3 fromEquatorial(float3 p) {
    return uStarBasisX.xyz * p.x + uStarBasisY.xyz * p.y + uStarBasisZ.xyz * p.z;
}

float3 toEquatorial(float3 direction) {
    return float3(dot(uStarBasisX.xyz, direction), dot(uStarBasisY.xyz, direction),
                  dot(uStarBasisZ.xyz, direction));
}

float3 toGalactic(float3 eq) {
    return float3(dot(float3(-0.0548755604, -0.8734370902, -0.4838350155), eq),
                  dot(float3(0.4941094279, -0.4448296300, 0.7469822445), eq),
                  dot(float3(-0.8676661490, -0.1980763734, 0.4559837762), eq));
}

float3 milkyWay(float3 eq) {
    if (uNightSky.x < 0.5) return 0.0;
    float3 g = toGalactic(eq);
    float2 uv = float2(atan2(g.y, g.x) * 0.15915494 + 0.5,
        clamp(g.z * 0.5 + 0.5, 0.5 / 1024.0, 1.0 - 0.5 / 1024.0));
    return gMilkyWay.SampleLevel(gLinearWrap, uv, 0.0).rgb;
}

float3 faintNightStars(float3 eq, float pixelAngle) {
    float3 a = abs(eq);
    float face;
    float2 uv;
    if (a.x >= a.y && a.x >= a.z) {
        face = eq.x > 0.0 ? 0.0 : 1.0;
        uv = eq.yz / a.x;
    } else if (a.y >= a.z) {
        face = eq.y > 0.0 ? 2.0 : 3.0;
        uv = eq.xz / a.y;
    } else {
        face = eq.z > 0.0 ? 4.0 : 5.0;
        uv = eq.xy / a.z;
    }
    float2 cell = floor((uv * 0.5 + 0.5) * 512.0);
    float select = nightHash(float3(cell, face));
    if (select > 0.11) return 0.0;
    float2 jitter = 0.35 + 0.3 * float2(nightHash(float3(cell, face + 7.0)), nightHash(float3(cell, face + 13.0)));
    float2 p = (cell + jitter) / 256.0 - 1.0;
    float3 star;
    if (face < 2.0) star = float3(1.0 - 2.0 * face, p);
    else if (face < 4.0) star = float3(p.x, 5.0 - 2.0 * face, p.y);
    else star = float3(p, 9.0 - 2.0 * face);
    star = normalize(star);
    const float3 luma = float3(0.2126, 0.7152, 0.0722);
    if (select > 0.012 + 0.1 * saturate(dot(milkyWay(star), luma) * 2.0)) return 0.0;
    float d = length(cross(eq, star));
    float sigma = max(0.00045, 0.6 * pixelAngle);
    float m = 6.6 + 3.2 * sqrt(nightHash(float3(cell, face + 29.0)));
    float peak = 0.2 * pow(exp2(-1.3287712 * (m - 6.0)), 0.55);
    float3 tint = lerp(float3(1.0, 0.8, 0.62), float3(0.76, 0.85, 1.0), nightHash(float3(cell, face + 41.0)));
    return tint * (peak * exp(-0.5 * d * d / (sigma * sigma)) / dot(tint, luma));
}

float3 nightSkyOverlay(float3 ray, float cloud, bool faint, float pixelAngle) {
    float night = smoothstep(0.0, 1.0, uSkyLowerNight.w);
    if (night <= 0.0 || uNightSky.y < 0.5) return 0.0;
    float moonOn = ((uint)(uMoonDirFlags.w + 0.5) & 1u) != 0u ? 1.0 : 0.0;
    float3 moonDirection = moonOn > 0.5 ? uMoonDirFlags.xyz : float3(0.0, -1.0, 0.0);
    float md = acos(clamp(dot(ray, moonDirection), -1.0, 1.0));
    float3 moonCloud = float3(0.52, 0.58, 0.72) * (0.05 * night * cloud) *
        (moonOn > 0.5 ? 1.0 : 0.35) * (1.0 + 2.5 * exp(-md / 0.45));
    if (ray.y <= 0.0) return moonCloud;
    float x = md / 0.014;
    float3 c = cross(moonDirection, ray) / 0.014;
    float maria = 0.86 + 0.07 * sin(c.x * 4.1 + 1.3) * sin(c.y * 3.7 + 0.4)
        + 0.07 * sin(c.y * 7.3 + c.x * 2.9 + 2.1);
    float disc = (1.0 - smoothstep(0.9, 1.08, x)) * maria * (0.72 + 0.28 * sqrt(max(0.0, 1.0 - x * x)));
    float3 moon = float3(1.0, 0.96, 0.88) * (2.2 * disc)
        + float3(0.55, 0.62, 0.78) * (0.05 * (exp(-md / 0.05) + 0.3 * exp(-md / 0.32)));
    float3 eq = toEquatorial(ray);
    float3 stars = faint ? faintNightStars(eq, pixelAngle) : 0.0;
    float horizon = 1.0 - ray.y;
    float3 base = float3(0.003, 0.0048, 0.011) * (1.0 + 1.6 * horizon * horizon);
    return moonCloud + night * (1.0 - cloud) *
        (base + (milkyWay(eq) * 0.28 + stars + moon) * nightTransmit(ray.y));
}
)HLSL";

inline constexpr const char* kStarPointsHlsl = R"HLSL(
struct StarQuad {
    float4 pos : SV_Position;
    float2 uv : TEXCOORD0;
    nointerpolation float3 direction : TEXCOORD1;
    nointerpolation float3 color : TEXCOORD2;
    nointerpolation float sigma : TEXCOORD3;
    nointerpolation float size : TEXCOORD4;
};

StarQuad vs_star_points(uint vertex : SV_VertexID, uint index : SV_InstanceID) {
    static const float2 corners[6] = {
        float2(0, 0), float2(0, 1), float2(1, 0),
        float2(1, 0), float2(0, 1), float2(1, 1)
    };
    float4 packed = gNightStarCatalog[index * 2];
    float3 dir = fromEquatorial(normalize(packed.xyz));
    float m = lerp(-2.0, 8.0, packed.w);
    float night = smoothstep(0.0, 1.0, uSkyLowerNight.w);
    float limit = lerp(-1.5, 6.6, night);
    StarQuad o;
    o.pos = float4(2.0, 2.0, 2.0, 1.0);
    o.uv = corners[vertex];
    o.direction = dir;
    o.color = 0.0;
    o.sigma = 1.0;
    o.size = 1.0;
    if (dir.y <= 0.0 || night <= 0.0 || m > limit + 0.5) return o;
    float time = uNightSky.z;
    float airmass = 1.0 / (dir.y + 0.025 * exp(-11.0 * dir.y));
    float rel = exp2(-1.3287712 * (m - 6.0)), seed = nightHash(packed.xyz * 97.0);
    float scint = 0.35 * min(1.0, 0.1 * airmass) *
        (0.6 * sin(time * (3.0 + 4.0 * seed) + 6.283 * nightHash(packed.xyz * 31.0)) +
        0.4 * sin(time * (7.0 + 5.0 * nightHash(packed.xyz * 53.0)) + 6.283 * seed));
    float fade = (1.0 - smoothstep(limit - 1.0, limit + 0.5, m)) * night * max(0.0, 1.0 + scint);
    float sigma = 0.00045 * (1.0 + 0.18 * max(0.0, log2(rel) * 0.30103));
    float pixelAngle = 2.0 * uScreenParams.w / abs(uProj[1][1]);
    o.sigma = max(sigma / pixelAngle, 0.55);
    o.size = min(64.0, 2.0 * ceil(3.0 * o.sigma) + 1.0);
    float3 color = gNightStarCatalog[index * 2 + 1].rgb;
    float3 tint = color / max(0.001, dot(color, float3(0.2126, 0.7152, 0.0722)));
    float fog = 1.0 - uNightSky.w * exp(-dir.y * 8.0);
    o.color = tint * nightTransmit(dir.y) * (0.2 * pow(rel, 0.55) * fade * fog) * (6.2831853 * o.sigma * o.sigma);
    float4 clip = mul(uProj, float4(mul((float3x3)uView, dir), 1.0));
    if (clip.w <= 0.0) return o;
    float2 pixel = (clip.xy / clip.w * float2(0.5, -0.5) + 0.5) * uScreenParams.xy;
    float odd = fmod(o.size, 2.0);
    pixel = floor(pixel + (1.0 - odd) * 0.5) + odd * 0.5;
    pixel += (o.uv - 0.5) * o.size;
    clip.xy = (pixel * uScreenParams.zw * 2.0 - 1.0) * float2(1.0, -1.0) * clip.w;
    clip.z = clip.w * 0.999999;
    o.pos = clip;
    return o;
}

float erfStar(float x) {
    float x2 = x * x;
    return sign(x) * sqrt(max(0.0, 1.0 - exp(-x2 * (1.2732395 + 0.147 * x2) / (1.0 + 0.147 * x2))));
}

float starCoverage(float d, float k) {
    return 0.5 * (erfStar((d + 0.5) * k) - erfStar((d - 0.5) * k));
}

float4 ps_star_points(StarQuad i) : SV_Target0 {
    float2 d = (i.uv - 0.5) * i.size;
    float k = 0.70710678 / i.sigma;
    float mass = starCoverage(d.x, k) * starCoverage(d.y, k);
    if (mass < 1.0e-5) discard;
    bool painter = uFxViewport.w >= 1.5;
    float clear = 1.0;
    if (uClipReflParams.x < 0.5 && uSkyView.x > 0.5) {
        float2 uv = i.pos.xy * uScreenParams.zw;
        float alpha = saturate(gSkyViewCloud.SampleLevel(gLinearClamp, float2(uv.x, 1.0 - uv.y), 0.0).a);
        clear = 1.0 - alpha;
    } else if (uClipReflParams.x > 0.5 && uEnvironmentView.w >= 0.0) {
        clear = publishedSky(i.direction, false).a;
    } else if (!painter) {
        clear = 1.0 - workspaceCloudMask(i.direction);
    }
    return float4(i.color * mass * saturate(clear), 1.0);
}
)HLSL";

inline constexpr const char* kMilkyWayBakeHlsl = R"HLSL(
float galacticNoise(float3 p) {
    float3 i = floor(p), f = frac(p);
    f = f * f * (3.0 - 2.0 * f);
    return lerp(
        lerp(lerp(nightHash(i), nightHash(i + float3(1,0,0)), f.x),
             lerp(nightHash(i + float3(0,1,0)), nightHash(i + float3(1,1,0)), f.x), f.y),
        lerp(lerp(nightHash(i + float3(0,0,1)), nightHash(i + float3(1,0,1)), f.x),
             lerp(nightHash(i + float3(0,1,1)), nightHash(i + float3(1,1,1)), f.x), f.y), f.z);
}

float galacticFbm(float3 p) {
    float sum = 0.0, amplitude = 0.5;
    [unroll] for (int i = 0; i < 5; ++i) {
        sum += amplitude * galacticNoise(p);
        p = p * 2.03 + float3(1.7, 9.2, 3.1);
        amplitude *= 0.5;
    }
    return sum / 0.969;
}

float4 ps_milky_way(FsOut i) : SV_Target0 {
    float l = (i.uv.x - 0.5) * 6.2831853, sb = clamp(i.uv.y * 2.0 - 1.0, -1.0, 1.0);
    float cb = sqrt(max(0.0, 1.0 - sb * sb));
    float3 g = float3(cb * cos(l), cb * sin(l), sb);
    float b = asin(sb) * 57.29578 + (galacticFbm(g * 3.0 + 11.0) - 0.5) * 3.0;
    float centre = 0.5 + 0.5 * cos(l), width = lerp(3.2, 8.0, centre * centre * centre);
    float disk = exp(-abs(b) / width) * (0.16 + 0.84 * centre * centre);
    float bulge = exp(-(l * l) / (2.0 * 0.21 * 0.21) - (b * b) / (2.0 * 7.5 * 7.5));
    float clouds = galacticFbm(g * 7.0), grain = galacticFbm(g * 23.0 + 5.0);
    float light = disk * (0.35 + 1.3 * clouds * clouds) * (0.75 + 0.5 * grain) + 1.2 * bulge * (0.6 + 0.8 * clouds);
    float rift = 1.0 - smoothstep(0.7, 1.95, abs(l - 0.15));
    float lz = (b - 1.0 - 2.2 * (galacticFbm(g * 4.0 + 3.0) - 0.5)) / (1.1 + 2.4 * galacticFbm(g * 9.0 + 21.0));
    float lane = exp(-lz * lz) * rift;
    float tau = lane * (0.5 + 1.6 * galacticFbm(g * 15.0 + 7.0)) + disk * 0.9 * smoothstep(0.45, 0.8, galacticFbm(g * 28.0 + 17.0));
    float3 color = lerp(float3(0.74, 0.84, 1.0), float3(1.0, 0.83, 0.64), saturate(1.6 * bulge + 0.45 * centre)) * light;
    color *= exp(-tau * float3(1.5, 1.9, 2.5));
    color += float3(0.9, 0.35, 0.45) * (0.25 * smoothstep(0.78, 0.92, galacticFbm(g * 19.0 + 31.0))
        * exp(-abs(b) / 2.0) * (0.3 + 0.7 * centre));
    return float4(pow(max(color * 0.45, 0.0), 0.7), 1.0);
}
)HLSL";

} // namespace e3d::dx12
