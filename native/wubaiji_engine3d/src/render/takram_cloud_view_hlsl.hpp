#pragma once

namespace e3d::dx12 {

// The temporal main-view variant of the bundled Takram three-clouds 0.7.6
// and three-atmosphere 0.19.1. Translated from the expanded WebGL shaders with
// glslang 16.6.0 and SPIRV-Cross vulkan-sdk-1.4.341.0 into SM5.1.
// Shader compatibility changes isolate constant-buffer layout, rename reserved
// identifiers, use explicit LOD zero for one-mip textures and initialize an
// inactive debug diagnostic. The cloud, scattering and overlay equations follow
// the bundled source. See the bundled Takram MIT and Bruneton BSD notices.

inline constexpr const char* kTakramViewShadowVertexHlsl =
R"HLSL(static float4 gl_Position;
static float2 vUv;
static float3 position;

struct SPIRV_Cross_Input
{
    float3 position : TEXCOORD0;
};

struct SPIRV_Cross_Output
{
    float2 vUv : TEXCOORD0;
    float4 gl_Position : SV_Position;
};

void vert_main()
{
    vUv = (position.xy * 0.5f) + 0.5f.xx;
    gl_Position = float4(position.xy, 1.0f, 1.0f);
    gl_Position.y = -gl_Position.y;
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    position = stage_input.position;
    vert_main();
    SPIRV_Cross_Output stage_output;
    stage_output.gl_Position = gl_Position;
    stage_output.vUv = vUv;
    return stage_output;
}
)HLSL";

inline constexpr const char* kTakramViewShadowPixelHlsl =
R"HLSL(struct CloudDensityProfile
{
    float4 expTerms;
    float4 exponents;
    float4 linearTerms;
    float4 constantTerms;
};

struct WeatherSample
{
    float4 heightFraction;
    float4 density;
};

struct MediaSample
{
    float density;
    float4 weight;
    float scattering;
    float extinction;
};

static const float _1267[4] = { 0.0f, 0.5f, 1.0f, 2.0f };

cbuffer CloudCB : register(b0, space0)
{
    float2 _214_resolution : packoffset(c0);
    int _214_frame : packoffset(c0.z);
    float _214_bottomRadius : packoffset(c0.w);
    row_major float4x4 _214_worldToECEFMatrix : packoffset(c1);
    row_major float4x4 _214_ecefToWorldMatrix : packoffset(c5);
    float3 _214_altitudeCorrection : packoffset(c9);
    float3 _214_sunDirection : packoffset(c10);
    float _214_scatteringCoefficient : packoffset(c10.w);
    float _214_absorptionCoefficient : packoffset(c11);
    float _214_minDensity : packoffset(c11.y);
    float _214_minExtinction : packoffset(c11.z);
    float _214_minTransmittance : packoffset(c11.w);
    float2 _214_localWeatherRepeat : packoffset(c12);
    float2 _214_localWeatherOffset : packoffset(c12.z);
    float _214_coverage : packoffset(c13);
    float3 _214_shapeRepeat : packoffset(c13.y);
    float3 _214_shapeOffset : packoffset(c14);
    float3 _214_shapeDetailRepeat : packoffset(c15);
    float3 _214_shapeDetailOffset : packoffset(c16);
    float4 _214_minLayerHeights : packoffset(c17);
    float4 _214_maxLayerHeights : packoffset(c18);
    float3 _214_minIntervalHeights : packoffset(c19);
    float3 _214_maxIntervalHeights : packoffset(c20);
    float4 _214_densityScales : packoffset(c21);
    float4 _214_shapeAmounts : packoffset(c22);
    float4 _214_shapeDetailAmounts : packoffset(c23);
    float4 _214_weatherExponents : packoffset(c24);
    float4 _214_shapeAlteringBiases : packoffset(c25);
    float4 _214_coverageFilterWidths : packoffset(c26);
    float _214_minHeight : packoffset(c27);
    float _214_maxHeight : packoffset(c27.y);
    float _214_shadowTopHeight : packoffset(c27.z);
    float _214_shadowBottomHeight : packoffset(c27.w);
    float4 _214_shadowLayerMask : packoffset(c28);
    float4 _214_fixed_densityProfile_expTerms : packoffset(c29);
    float4 _214_fixed_densityProfile_exponents : packoffset(c30);
    float4 _214_fixed_densityProfile_linearTerms : packoffset(c31);
    float4 _214_fixed_densityProfile_constantTerms : packoffset(c32);
    row_major float4x4 _214_inverseShadowMatrices[2] : packoffset(c33);
    row_major float4x4 _214_reprojectionMatrices[2] : packoffset(c41);
    int _214_maxIterationCount : packoffset(c49);
    float _214_minStepSize : packoffset(c49.y);
    float _214_maxStepSize : packoffset(c49.z);
    float _214_opticalDepthTailScale : packoffset(c49.w);
};

Texture3D<float4> stbnTexture : register(t1, space0);
SamplerState _stbnTexture_sampler : register(s1, space0);
Texture2D<float4> localWeatherTexture : register(t2, space0);
SamplerState _localWeatherTexture_sampler : register(s2, space0);
Texture3D<float4> shapeTexture : register(t3, space0);
SamplerState _shapeTexture_sampler : register(s3, space0);
Texture3D<float4> shapeDetailTexture : register(t4, space0);
SamplerState _shapeDetailTexture_sampler : register(s4, space0);

static float4 gl_FragCoord;
static float2 vUv;
static float4 outputColor[2];
static float3 outputDepthVelocity[2];

struct SPIRV_Cross_Input
{
    float2 vUv : TEXCOORD0;
    float4 gl_FragCoord : SV_Position;
};

struct SPIRV_Cross_Output
{
    float4 outputColor[2] : SV_Target0;
    float3 outputDepthVelocity[2] : SV_Target2;
};

float mod(float x, float y)
{
    return x - y * floor(x / y);
}

float2 mod(float2 x, float2 y)
{
    return x - y * floor(x / y);
}

float3 mod(float3 x, float3 y)
{
    return x - y * floor(x / y);
}

float4 mod(float4 x, float4 y)
{
    return x - y * floor(x / y);
}

uint3 spvTextureSize(Texture3D<float4> Tex, uint Level, out uint Param)
{
    uint3 ret;
    Tex.GetDimensions(Level, ret.x, ret.y, ret.z, Param);
    return ret;
}

float4 raySphereFirstIntersection(float3 origin, float3 direction, float3 center, float4 radius)
{
    float3 a = origin - center;
    float b = 2.0f * dot(direction, a);
    float4 c = dot(a, a).xxxx - (radius * radius);
    float4 discriminant = (b * b).xxxx - (c * 4.0f);
    float4 mask = step(discriminant, 0.0f.xxxx);
    return lerp(((-b).xxxx - sqrt(max(0.0f.xxxx, discriminant))) * 0.5f, (-1.0f).xxxx, mask);
}

void getRayNearFar(float3 sunPosition, float3 rayDirection, out float rayNear, inout float rayFar)
{
    float4 firstIntersections = raySphereFirstIntersection(sunPosition, rayDirection, 0.0f.xxx, _214_bottomRadius.xxxx + float4(_214_shadowTopHeight, _214_shadowBottomHeight, 0.0f, 0.0f));
    rayNear = max(0.0f, firstIntersections.x);
    rayFar = firstIntersections.y;
    if (rayFar < 0.0f)
    {
        rayFar = 1000000.0f;
    }
}

float getSTBN()
{
    uint _461_dummy_parameter;
    int3 size = int3(spvTextureSize(stbnTexture, uint(0), _461_dummy_parameter));
    float3 scale = 1.0f.xxx / float3(size);
    return stbnTexture.SampleLevel(_stbnTexture_sampler, float3(gl_FragCoord.xy, float(_214_frame % size.z)) * scale, 0).x;
}

void getIcosahedralVertices(float3 direction, inout float3 v1, inout float3 v2, inout float3 v3)
{
    float3 absD = abs(direction);
    float selector1 = dot(absD, float3(1.0f, 0.3819660246372222900390625f, -0.61803400516510009765625f));
    float selector2 = dot(absD, float3(-0.61803400516510009765625f, 1.0f, 0.3819660246372222900390625f));
    float selector3 = dot(absD, float3(0.3819660246372222900390625f, -0.61803400516510009765625f, 1.0f));
    bool3 _262 = (selector1 > 0.0f).xxx;
    v1 = float3(_262.x ? float3(0.850650787353515625f, 0.52573108673095703125f, 0.0f).x : float3(-0.52573108673095703125f, 0.0f, 0.850650787353515625f).x, _262.y ? float3(0.850650787353515625f, 0.52573108673095703125f, 0.0f).y : float3(-0.52573108673095703125f, 0.0f, 0.850650787353515625f).y, _262.z ? float3(0.850650787353515625f, 0.52573108673095703125f, 0.0f).z : float3(-0.52573108673095703125f, 0.0f, 0.850650787353515625f).z);
    bool3 _268 = (selector2 > 0.0f).xxx;
    v2 = float3(_268.x ? float3(0.0f, 0.850650787353515625f, 0.52573108673095703125f).x : float3(0.850650787353515625f, -0.52573108673095703125f, 0.0f).x, _268.y ? float3(0.0f, 0.850650787353515625f, 0.52573108673095703125f).y : float3(0.850650787353515625f, -0.52573108673095703125f, 0.0f).y, _268.z ? float3(0.0f, 0.850650787353515625f, 0.52573108673095703125f).z : float3(0.850650787353515625f, -0.52573108673095703125f, 0.0f).z);
    bool3 _274 = (selector3 > 0.0f).xxx;
    v3 = float3(_274.x ? float3(0.52573108673095703125f, 0.0f, 0.850650787353515625f).x : float3(0.0f, 0.850650787353515625f, -0.52573108673095703125f).x, _274.y ? float3(0.52573108673095703125f, 0.0f, 0.850650787353515625f).y : float3(0.0f, 0.850650787353515625f, -0.52573108673095703125f).y, _274.z ? float3(0.52573108673095703125f, 0.0f, 0.850650787353515625f).z : float3(0.0f, 0.850650787353515625f, -0.52573108673095703125f).z);
    float3 octantSign = sign(direction);
    v1 *= octantSign;
    v2 *= octantSign;
    v3 *= octantSign;
}

void swapIfBigger(inout float4 a, inout float4 b)
{
    if (a.w > b.w)
    {
        float4 t = a;
        a = b;
        b = t;
    }
}

void sortVertices(inout float3 a, inout float3 b, inout float3 c)
{
    float4 aw = float4(a, dot(a, float3(0.5f, 0.5f, 1.0f)));
    float4 bw = float4(b, dot(b, float3(0.5f, 0.5f, 1.0f)));
    float4 cw = float4(c, dot(c, float3(0.5f, 0.5f, 1.0f)));
    float4 param = aw;
    float4 param_1 = bw;
    swapIfBigger(param, param_1);
    aw = param;
    bw = param_1;
    float4 param_2 = bw;
    float4 param_3 = cw;
    swapIfBigger(param_2, param_3);
    bw = param_2;
    cw = param_3;
    float4 param_4 = aw;
    float4 param_5 = bw;
    swapIfBigger(param_4, param_5);
    aw = param_4;
    bw = param_5;
    a = aw.xyz;
    b = bw.xyz;
    c = cw.xyz;
}

float3 getPentagonalWeights(float3 direction, float3 v1, float3 v2, float3 v3)
{
    float d1 = dot(v1, direction);
    float d2 = dot(v2, direction);
    float d3 = dot(v3, direction);
    float3 w = exp(float3(d1, d2, d3) * 40.0f);
    return w / ((w.x + w.y) + w.z).xxx;
}

float3 getStructureNormal(float3 direction, float jitter, inout float3 a, inout float3 b, inout float3 c, inout float3 weights)
{
    float3 param;
    float3 param_1;
    float3 param_2;
    getIcosahedralVertices(direction, param, param_1, param_2);
    a = param;
    b = param_1;
    c = param_2;
    float3 param_3 = a;
    float3 param_4 = b;
    float3 param_5 = c;
    sortVertices(param_3, param_4, param_5);
    a = param_3;
    b = param_4;
    c = param_5;
    weights = getPentagonalWeights(direction, a, b, c);
    float3 _404;
    if (jitter < weights.x)
    {
        _404 = a;
    }
    else
    {
        bool3 _417 = (jitter < (weights.x + weights.y)).xxx;
        _404 = float3(_417.x ? b.x : c.x, _417.y ? b.y : c.y, _417.z ? b.z : c.z);
    }
    return _404;
}

float3 getStructureNormal(float3 direction, float jitter)
{
    float3 param;
    float3 param_1;
    float3 param_2;
    float3 param_3;
    float3 _430 = getStructureNormal(direction, jitter, param, param_1, param_2, param_3);
    float3 a = param;
    float3 b = param_1;
    float3 c = param_2;
    float3 weights = param_3;
    return _430;
}

void intersectStructuredPlanes(float3 normal, float3 rayOrigin, float3 rayDirection, float samplePeriod, inout float stepOffset, inout float stepSize)
{
    float NoD = dot(rayDirection, normal);
    stepSize = samplePeriod / abs(NoD);
    stepOffset = (-mod(dot(rayOrigin, normal), samplePeriod)) / NoD;
    if (stepOffset < 0.0f)
    {
        stepOffset += stepSize;
    }
}

bool insideLayerIntervals(float height)
{
    float3 _638 = height.xxx;
    bool3 gt = bool3(_638.x > _214_minIntervalHeights.x, _638.y > _214_minIntervalHeights.y, _638.z > _214_minIntervalHeights.z);
    float3 _645 = height.xxx;
    bool3 lt = bool3(_645.x < _214_maxIntervalHeights.x, _645.y < _214_maxIntervalHeights.y, _645.z < _214_maxIntervalHeights.z);
    return any(bool3(gt.x && lt.x, gt.y && lt.y, gt.z && lt.z));
}

float2 getCubeSphereUv(float3 position)
{
    float3 n = normalize(position);
    float3 f = abs(n);
    float3 c = n / max(f.x, max(f.y, f.z)).xxx;
    float2 m;
    if (all(bool2(f.yy.x > f.xz.x, f.yy.y > f.xz.y)))
    {
        float2 _520;
        if (c.y > 0.0f)
        {
            _520 = float2(-n.x, n.z);
        }
        else
        {
            _520 = n.xz;
        }
        m = _520;
    }
    else
    {
        if (all(bool2(f.xx.x > f.yz.x, f.xx.y > f.yz.y)))
        {
            float2 _545;
            if (c.x > 0.0f)
            {
                _545 = n.yz;
            }
            else
            {
                _545 = float2(-n.y, n.z);
            }
            m = _545;
        }
        else
        {
            float2 _562;
            if (c.z > 0.0f)
            {
                _562 = n.xy;
            }
            else
            {
                _562 = float2(n.x, -n.y);
            }
            m = _562;
        }
    }
    float2 m2 = m * m;
    // Rationalize the cube-sphere coordinate. Subtracting nearly equal roots
    // collapses many metres of weather U to the same value near a face axis.
    const float radial = 1.5f + m2.x - m2.y;
    const float root = sqrt(max(0.0f, radial * radial - 6.0f * m2.x));
    float2 uv;
    uv.x = m.x * sqrt(6.0f / (radial + root));
    uv.y = sqrt(6.0f / (3.0f - (uv.x * uv.x))) * m.y;
    return (uv * 0.5f) + 0.5f.xx;
}

float2 getGlobeUv(float3 position)
{
    return getCubeSphereUv(position);
}

float4 remapClamped(float4 x, float4 min1, float4 max1)
{
    return clamp((x - min1) / (max1 - min1), 0.0f.xxxx, 1.0f.xxxx);
}

float4 shapeAlteringFunction(float4 heightFraction, float4 bias)
{
    float4 biased = pow(heightFraction, bias);
    float4 x = clamp((biased * 2.0f) - 1.0f.xxxx, (-1.0f).xxxx, 1.0f.xxxx);
    return 1.0f.xxxx - (x * x);
}

WeatherSample sampleWeather(float2 uv, float height, float mipLevel)
{
    WeatherSample weather;
    weather.heightFraction = float4(saturate((height - _214_minLayerHeights.xyz) /
        (_214_maxLayerHeights.xyz - _214_minLayerHeights.xyz)), 1.0f);
)HLSL"
R"HLSL(    float4 localWeather = pow(localWeatherTexture.SampleLevel(_localWeatherTexture_sampler, (uv * _214_localWeatherRepeat) + _214_localWeatherOffset, mipLevel), _214_weatherExponents);
    // The unused weather A channel separates cloud banks across both low layers.
    const float clearing = smoothstep(0.25f, 0.56f, localWeather.a);
    const float openness = lerp(clearing, 1.0f, smoothstep(0.58f, 0.94f, _214_coverage));
    const float2 core = smoothstep(0.16f, 0.83f, localWeather.rg * 0.68f + localWeather.aa * 0.32f);
    const float2 bankBase = _214_minLayerHeights.xy + lerp(float2(210.0f, 325.0f), float2(28.0f, 65.0f), core);
    const float2 bankTop = lerp(_214_minLayerHeights.xy, _214_maxLayerHeights.xy, 0.52f + 0.48f * core);
    weather.heightFraction.xy = saturate((height - bankBase) / (bankTop - bankBase));
    float4 heightScale = shapeAlteringFunction(weather.heightFraction, _214_shapeAlteringBiases);
    float4 factor = 1.0f.xxxx - (heightScale * _214_coverage);
    weather.density = remapClamped(lerp(localWeather, 1.0f.xxxx, _214_coverageFilterWidths), factor, factor + _214_coverageFilterWidths);
    weather.density.xy *= openness;
    weather.density *= _214_shadowLayerMask;
    return weather;
}

CloudDensityProfile get_densityProfile()
{
    CloudDensityProfile value;
    value.expTerms = _214_fixed_densityProfile_expTerms;
    value.exponents = _214_fixed_densityProfile_exponents;
    value.linearTerms = _214_fixed_densityProfile_linearTerms;
    value.constantTerms = _214_fixed_densityProfile_constantTerms;
    return value;
}

float4 getLayerDensity(float4 heightFraction)
{
    return ((get_densityProfile().expTerms * exp(get_densityProfile().exponents * heightFraction)) + (get_densityProfile().linearTerms * heightFraction)) + get_densityProfile().constantTerms;
}

MediaSample sampleMedia(WeatherSample weather, float3 position, float2 uv, float mipLevel, float jitter, int3 sampleCount)
{
    float4 density = weather.density;
    float3 surfaceNormal = normalize(position);
    float localWeatherSpeed = length(_214_localWeatherOffset);
    float3 evolution = ((-surfaceNormal) * localWeatherSpeed) * 20000.0f;
    float3 turbulence = 0.0f.xxx;
    float3 shapePosition = (((position + evolution) + turbulence) * _214_shapeRepeat) + _214_shapeOffset;
    float shape = shapeTexture.SampleLevel(_shapeTexture_sampler, shapePosition, 0).x;
    density = remapClamped(density, (1.0f - shape).xxxx * _214_shapeAmounts, 1.0f.xxxx);
    if (mipLevel < 1.0f)
    {
        float3 detailPosition = ((position + turbulence) * _214_shapeDetailRepeat) + _214_shapeDetailOffset;
        float detail = shapeDetailTexture.SampleLevel(_shapeDetailTexture_sampler, detailPosition, 0).x;
        float4 lift = smoothstep(0.15f, 0.53f, weather.heightFraction);
        float4 cut = lerp(pow(detail, 6.0f).xxxx, (1.0f - detail).xxxx, lift) * _214_shapeDetailAmounts * 0.36f;
        float4 eroded = saturate((density * 1.74f - cut) / (1.0f - cut));
        density = lerp(density, eroded, 1.0f - smoothstep(0.15f, 1.0f, mipLevel));
    }
    density = clamp((density * _214_densityScales) * getLayerDensity(weather.heightFraction), 0.0f.xxxx, 1.0f.xxxx);
    float densitySum = ((density.x + density.y) + density.z) + density.w;
    MediaSample media;
    media.weight = density / max(densitySum, 1e-7f);
    media.scattering = densitySum * _214_scatteringCoefficient;
    media.extinction = (densitySum * _214_absorptionCoefficient) + media.scattering;
    return media;
}

MediaSample sampleMedia(WeatherSample weather, float3 position, float2 uv, float mipLevel, float jitter)
{
    int3 param;
    int3 sampleCount = param;
    return sampleMedia(weather, position, uv, mipLevel, jitter, param);
}

float4 marchClouds(float3 rayOrigin, float3 rayDirection, float maxRayDistance, float jitter, float mipLevel)
{
    float3 normal = getStructureNormal(rayDirection, jitter);
    float param;
    float param_1;
    intersectStructuredPlanes(normal, rayOrigin, rayDirection, clamp(maxRayDistance / float(_214_maxIterationCount), _214_minStepSize, _214_maxStepSize), param, param_1);
    float rayDistance = param;
    float stepSize = param_1;
    rayDistance -= (stepSize * jitter);
    float extinctionSum = 0.0f;
    float maxOpticalDepth = 0.0f;
    float maxOpticalDepthTail = 0.0f;
    float transmittanceIntegral = 1.0f;
    float weightedDistanceSum = 0.0f;
    float transmittanceSum = 0.0f;
    int sampleCount = 0;
    for (int i = 0; i < _214_maxIterationCount; i++)
    {
        if (rayDistance > maxRayDistance)
        {
            break;
        }
        float3 position = (rayDirection * rayDistance) + rayOrigin;
        float height = length(position) - _214_bottomRadius;
        if (insideLayerIntervals(height))
        {
            rayDistance += stepSize;
            continue;
        }
        float2 uv = getGlobeUv(position);
        WeatherSample weather = sampleWeather(uv, height, mipLevel);
        float4 _996 = _214_minDensity.xxxx;
        if (any(bool4(weather.density.x > _996.x, weather.density.y > _996.y, weather.density.z > _996.z, weather.density.w > _996.w)))
        {
            MediaSample media = sampleMedia(weather, position, uv, mipLevel, jitter);
            if (media.extinction > _214_minExtinction)
            {
                extinctionSum += media.extinction;
                maxOpticalDepth += (media.extinction * stepSize);
                transmittanceIntegral *= exp((-media.extinction) * stepSize);
                weightedDistanceSum += (rayDistance * transmittanceIntegral);
                transmittanceSum += transmittanceIntegral;
                sampleCount++;
            }
        }
        if (transmittanceIntegral <= _214_minTransmittance)
        {
            maxOpticalDepthTail = min((_214_opticalDepthTailScale * stepSize) * exp(float(1 - sampleCount)), stepSize * 0.5f);
            break;
        }
        rayDistance += stepSize;
    }
    if (sampleCount == 0)
    {
        return float4(maxRayDistance, 0.0f, 0.0f, 0.0f);
    }
    float frontDepth = min(weightedDistanceSum / transmittanceSum, maxRayDistance);
    float meanExtinction = extinctionSum / float(sampleCount);
    return float4(frontDepth, meanExtinction, maxOpticalDepth, maxOpticalDepthTail);
}

void cascade(int cascadeIndex, float mipLevel, out float4 outputColor_1, out float3 outputDepthVelocity_1)
{
    float2 clip = (vUv * 2.0f) - 1.0f.xx;
    float4 _point = mul(float4(clip, -1.0f, 1.0f), _214_inverseShadowMatrices[cascadeIndex]);
    _point /= _point.w.xxxx;
    float3 sunPosition = mul(float4(_point.xyz, 1.0f), _214_worldToECEFMatrix).xyz + _214_altitudeCorrection;
    float3 rayDirection = normalize(-_214_sunDirection);
    float param;
    float param_1;
    getRayNearFar(sunPosition, rayDirection, param, param_1);
    float rayNear = param;
    float rayFar = param_1;
    float3 rayOrigin = (rayDirection * rayNear) + sunPosition;
    float stbn = getSTBN();
    float4 color = marchClouds(rayOrigin, rayDirection, rayFar - rayNear, stbn, mipLevel);
    outputColor_1 = color;
    float3 frontPosition = (rayDirection * color.x) + rayOrigin;
    float3 frontPositionWorld = mul(float4(frontPosition - _214_altitudeCorrection, 1.0f), _214_ecefToWorldMatrix).xyz;
    float4 prevClip = mul(float4(frontPositionWorld, 1.0f), _214_reprojectionMatrices[cascadeIndex]);
    prevClip /= prevClip.w.xxxx;
    float2 prevUv = (prevClip.xy * 0.5f) + 0.5f.xx;
    float2 velocity = (vUv - prevUv) * _214_resolution;
    outputDepthVelocity_1 = float3(color.x, velocity);
}

void frag_main()
{
    int arg = 0;
    float4 param;
    float3 param_1;
    cascade(arg, 0.0f, param, param_1);
    outputColor[0] = param;
    outputDepthVelocity[0] = param_1;
    int arg_1 = 1;
    float4 param_2;
    float3 param_3;
    cascade(arg_1, 0.5f, param_2, param_3);
    outputColor[1] = param_2;
    outputDepthVelocity[1] = param_3;
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    gl_FragCoord = stage_input.gl_FragCoord;
    gl_FragCoord.w = 1.0 / gl_FragCoord.w;
    vUv = stage_input.vUv;
    frag_main();
    SPIRV_Cross_Output stage_output;
    stage_output.outputColor = outputColor;
    stage_output.outputDepthVelocity = outputDepthVelocity;
    return stage_output;
}
)HLSL";

inline constexpr const char* kTakramViewShadowResolveVertexHlsl =
R"HLSL(static float4 gl_Position;
static float2 vUv;
static float3 position;

struct SPIRV_Cross_Input
{
    float3 position : TEXCOORD0;
};

struct SPIRV_Cross_Output
{
    float2 vUv : TEXCOORD0;
    float4 gl_Position : SV_Position;
};

void vert_main()
{
    vUv = (position.xy * 0.5f) + 0.5f.xx;
    gl_Position = float4(position.xy, 1.0f, 1.0f);
    gl_Position.y = -gl_Position.y;
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    position = stage_input.position;
    vert_main();
    SPIRV_Cross_Output stage_output;
    stage_output.gl_Position = gl_Position;
    stage_output.vUv = vUv;
    return stage_output;
}
)HLSL";

inline constexpr const char* kTakramViewShadowResolvePixelHlsl =
R"HLSL(static const int2 _469[8] = { int2(-1, -1), int2(-1, 1), int2(1, -1), int2(1, 1), int2(1, 0), int2(0, -1), int2(0, 1), int2(-1, 0) };
static const int2 _472[9] = { int2(-1, -1), int2(-1, 0), int2(-1, 1), int2(0, -1), int2(0, 0), int2(0, 1), int2(1, -1), int2(1, 0), int2(1, 1) };

cbuffer CloudCB : register(b0, space0)
{
    float2 _388_texelSize : packoffset(c0);
    float _388_varianceGamma : packoffset(c0.z);
    float _388_temporalAlpha : packoffset(c0.w);
};

Texture2DArray<float4> inputBuffer : register(t1, space0);
SamplerState _inputBuffer_sampler : register(s1, space0);
Texture2DArray<float4> historyBuffer : register(t2, space0);
SamplerState _historyBuffer_sampler : register(s2, space0);

static float4 gl_FragCoord;
static float2 vUv;
static float4 outputColor[2];

struct SPIRV_Cross_Input
{
    float2 vUv : TEXCOORD0;
    float4 gl_FragCoord : SV_Position;
};

struct SPIRV_Cross_Output
{
    float4 outputColor[2] : SV_Target0;
};

float4 getClosestFragment(int3 coord)
{
    float4 result = float4(10000000.0f, 0.0f, 0.0f, 0.0f);
    float4 neighbor = inputBuffer.Load(int4(coord + int3(0, 0, 2), 0), int2(-1, -1));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = inputBuffer.Load(int4(coord + int3(0, 0, 2), 0), int2(-1, 0));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = inputBuffer.Load(int4(coord + int3(0, 0, 2), 0), int2(-1, 1));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = inputBuffer.Load(int4(coord + int3(0, 0, 2), 0), int2(0, -1));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = inputBuffer.Load(int4(coord + int3(0, 0, 2), 0), int2(0, 0));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = inputBuffer.Load(int4(coord + int3(0, 0, 2), 0), int2(0, 1));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = inputBuffer.Load(int4(coord + int3(0, 0, 2), 0), int2(1, -1));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = inputBuffer.Load(int4(coord + int3(0, 0, 2), 0), int2(1, 0));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = inputBuffer.Load(int4(coord + int3(0, 0, 2), 0), int2(1, 1));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    return result;
}

float4 clipAABB(float4 current, float4 history, float4 minColor, float4 maxColor)
{
    float3 pClip = (maxColor.xyz + minColor.xyz) * 0.5f;
    float3 eClip = ((maxColor.xyz - minColor.xyz) * 0.5f) + 1.0000000116860974230803549289703e-07f.xxx;
    float4 vClip = history - float4(pClip, current.w);
    float3 vUnit = vClip.xyz / eClip;
    float3 aUnit = abs(vUnit);
    float maUnit = max(aUnit.x, max(aUnit.y, aUnit.z));
    if (maUnit > 1.0f)
    {
        return float4(pClip, current.w) + (vClip / maUnit.xxxx);
    }
    return history;
}

float4 varianceClipping(Texture2DArray<float4> inputBuffer_1, SamplerState _inputBuffer_1_sampler, int3 coord, float4 current, float4 history, float gamma)
{
    float4 moment1 = current;
    float4 moment2 = current * current;
    float4 neighbor = inputBuffer_1.Load(int4(coord, 0), int2(-1, -1));
    moment1 += neighbor;
    moment2 += (neighbor * neighbor);
    neighbor = inputBuffer_1.Load(int4(coord, 0), int2(-1, 1));
    moment1 += neighbor;
    moment2 += (neighbor * neighbor);
    neighbor = inputBuffer_1.Load(int4(coord, 0), int2(1, -1));
    moment1 += neighbor;
    moment2 += (neighbor * neighbor);
    neighbor = inputBuffer_1.Load(int4(coord, 0), int2(1, 1));
    moment1 += neighbor;
    moment2 += (neighbor * neighbor);
    neighbor = inputBuffer_1.Load(int4(coord, 0), int2(1, 0));
    moment1 += neighbor;
    moment2 += (neighbor * neighbor);
    neighbor = inputBuffer_1.Load(int4(coord, 0), int2(0, -1));
    moment1 += neighbor;
    moment2 += (neighbor * neighbor);
    neighbor = inputBuffer_1.Load(int4(coord, 0), int2(0, 1));
    moment1 += neighbor;
    moment2 += (neighbor * neighbor);
    neighbor = inputBuffer_1.Load(int4(coord, 0), int2(-1, 0));
    moment1 += neighbor;
    moment2 += (neighbor * neighbor);
    float4 mean = moment1 / 9.0f.xxxx;
    float4 varianceGamma = sqrt(max((moment2 / 9.0f.xxxx) - (mean * mean), 0.0f.xxxx)) * gamma;
    float4 minColor = mean - varianceGamma;
    float4 maxColor = mean + varianceGamma;
    return clipAABB(clamp(mean, minColor, maxColor), history, minColor, maxColor);
}

void cascade(int cascadeIndex, out float4 outputColor_1)
{
    int3 coord = int3(int2(gl_FragCoord.xy), cascadeIndex);
    float4 current = inputBuffer.Load(int4(coord, 0));
    float4 depthVelocity = getClosestFragment(coord);
    float2 velocity = depthVelocity.yz * _388_texelSize;
    float2 prevUv = vUv - velocity;
    bool _401 = prevUv.x < 0.0f;
    bool _408;
    if (!_401)
    {
        _408 = prevUv.x > 1.0f;
    }
    else
    {
        _408 = _401;
    }
    bool _415;
    if (!_408)
    {
        _415 = prevUv.y < 0.0f;
    }
    else
    {
        _415 = _408;
    }
    bool _422;
    if (!_415)
    {
        _422 = prevUv.y > 1.0f;
    }
    else
    {
        _422 = _415;
    }
    if (_422)
    {
        outputColor_1 = current;
        return;
    }
    float4 history = historyBuffer.SampleLevel(_historyBuffer_sampler, float3(prevUv, float(cascadeIndex)), 0);
    float4 clippedHistory = varianceClipping(inputBuffer, _inputBuffer_sampler, coord, current, history, _388_varianceGamma);
    outputColor_1 = lerp(clippedHistory, current, _388_temporalAlpha.xxxx);
}

void frag_main()
{
    int arg = 0;
    float4 param;
    cascade(arg, param);
    outputColor[0] = param;
    int arg_1 = 1;
    float4 param_1;
    cascade(arg_1, param_1);
    outputColor[1] = param_1;
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    gl_FragCoord = stage_input.gl_FragCoord;
    gl_FragCoord.w = 1.0 / gl_FragCoord.w;
    vUv = stage_input.vUv;
    frag_main();
    SPIRV_Cross_Output stage_output;
    stage_output.outputColor = outputColor;
    return stage_output;
}
)HLSL";

inline constexpr const char* kTakramViewRayVertexHlsl =
R"HLSL(struct DensityProfileLayer
{
    float width;
    float exp_term;
    float exp_scale;
    float linear_term;
    float constant_term;
};

struct DensityProfile
{
    DensityProfileLayer layers[2];
};

struct AtmosphereParameters
{
    float3 solar_irradiance;
    float sun_angular_radius;
    float bottom_radius;
    float top_radius;
    DensityProfile rayleigh_density;
    float3 rayleigh_scattering;
    DensityProfile mie_density;
    float3 mie_scattering;
    float3 mie_extinction;
    float mie_phase_function_g;
    DensityProfile absorption_density;
    float3 absorption_extinction;
    float3 ground_albedo;
    float mu_s_min;
};

struct GroundIrradiance
{
    float3 sun;
    float3 sky;
};

struct CloudsIrradiance
{
    float3 minSun;
    float3 minSky;
    float3 maxSun;
    float3 maxSky;
};

cbuffer CloudCB : register(b0, space0)
{
    float3 _97_fixed_ATMOSPHERE_solar_irradiance : packoffset(c0);
    float _97_fixed_ATMOSPHERE_sun_angular_radius : packoffset(c0.w);
    float _97_fixed_ATMOSPHERE_bottom_radius : packoffset(c1);
    float _97_fixed_ATMOSPHERE_top_radius : packoffset(c1.y);
    float _97_fixed_ATMOSPHERE_rayleigh_density_layers_0_width : packoffset(c1.z);
    float _97_fixed_ATMOSPHERE_rayleigh_density_layers_0_exp_term : packoffset(c1.w);
    float _97_fixed_ATMOSPHERE_rayleigh_density_layers_0_exp_scale : packoffset(c2);
    float _97_fixed_ATMOSPHERE_rayleigh_density_layers_0_linear_term : packoffset(c2.y);
    float _97_fixed_ATMOSPHERE_rayleigh_density_layers_0_constant_term : packoffset(c2.z);
    float _97_fixed_ATMOSPHERE_rayleigh_density_layers_1_width : packoffset(c2.w);
    float _97_fixed_ATMOSPHERE_rayleigh_density_layers_1_exp_term : packoffset(c3);
    float _97_fixed_ATMOSPHERE_rayleigh_density_layers_1_exp_scale : packoffset(c3.y);
    float _97_fixed_ATMOSPHERE_rayleigh_density_layers_1_linear_term : packoffset(c3.z);
    float _97_fixed_ATMOSPHERE_rayleigh_density_layers_1_constant_term : packoffset(c3.w);
    float3 _97_fixed_ATMOSPHERE_rayleigh_scattering : packoffset(c4);
    float _97_fixed_ATMOSPHERE_mie_density_layers_0_width : packoffset(c4.w);
    float _97_fixed_ATMOSPHERE_mie_density_layers_0_exp_term : packoffset(c5);
    float _97_fixed_ATMOSPHERE_mie_density_layers_0_exp_scale : packoffset(c5.y);
    float _97_fixed_ATMOSPHERE_mie_density_layers_0_linear_term : packoffset(c5.z);
    float _97_fixed_ATMOSPHERE_mie_density_layers_0_constant_term : packoffset(c5.w);
    float _97_fixed_ATMOSPHERE_mie_density_layers_1_width : packoffset(c6);
    float _97_fixed_ATMOSPHERE_mie_density_layers_1_exp_term : packoffset(c6.y);
    float _97_fixed_ATMOSPHERE_mie_density_layers_1_exp_scale : packoffset(c6.z);
    float _97_fixed_ATMOSPHERE_mie_density_layers_1_linear_term : packoffset(c6.w);
    float _97_fixed_ATMOSPHERE_mie_density_layers_1_constant_term : packoffset(c7);
    float3 _97_fixed_ATMOSPHERE_mie_scattering : packoffset(c7.y);
    float3 _97_fixed_ATMOSPHERE_mie_extinction : packoffset(c8);
    float _97_fixed_ATMOSPHERE_mie_phase_function_g : packoffset(c8.w);
    float _97_fixed_ATMOSPHERE_absorption_density_layers_0_width : packoffset(c9);
    float _97_fixed_ATMOSPHERE_absorption_density_layers_0_exp_term : packoffset(c9.y);
    float _97_fixed_ATMOSPHERE_absorption_density_layers_0_exp_scale : packoffset(c9.z);
    float _97_fixed_ATMOSPHERE_absorption_density_layers_0_linear_term : packoffset(c9.w);
    float _97_fixed_ATMOSPHERE_absorption_density_layers_0_constant_term : packoffset(c10);
    float _97_fixed_ATMOSPHERE_absorption_density_layers_1_width : packoffset(c10.y);
    float _97_fixed_ATMOSPHERE_absorption_density_layers_1_exp_term : packoffset(c10.z);
    float _97_fixed_ATMOSPHERE_absorption_density_layers_1_exp_scale : packoffset(c10.w);
    float _97_fixed_ATMOSPHERE_absorption_density_layers_1_linear_term : packoffset(c11);
    float _97_fixed_ATMOSPHERE_absorption_density_layers_1_constant_term : packoffset(c11.y);
    float3 _97_fixed_ATMOSPHERE_absorption_extinction : packoffset(c12);
    float3 _97_fixed_ATMOSPHERE_ground_albedo : packoffset(c13);
    float _97_fixed_ATMOSPHERE_mu_s_min : packoffset(c13.w);
    float3 _97_SUN_SPECTRAL_RADIANCE_TO_LUMINANCE : packoffset(c14);
    float3 _97_SKY_SPECTRAL_RADIANCE_TO_LUMINANCE : packoffset(c15);
    row_major float4x4 _97_inverseProjectionMatrix : packoffset(c16);
    row_major float4x4 _97_inverseViewMatrix : packoffset(c20);
    float3 _97_cameraPosition : packoffset(c24);
    row_major float4x4 _97_worldToECEFMatrix : packoffset(c25);
    float3 _97_altitudeCorrection : packoffset(c29);
    float _97_bottomRadius : packoffset(c29.w);
    float3 _97_sunDirection : packoffset(c30);
    float _97_minHeight : packoffset(c30.w);
    float _97_maxHeight : packoffset(c31);
};

Texture2D<float4> transmittance_texture : register(t1, space0);
SamplerState _transmittance_texture_sampler : register(s1, space0);
Texture2D<float4> irradiance_texture : register(t2, space0);
SamplerState _irradiance_texture_sampler : register(s2, space0);
Texture3D<float4> scattering_texture : register(t0, space0);
SamplerState _scattering_texture_sampler : register(s0, space0);
Texture3D<float4> single_mie_scattering_texture : register(t0, space0);
SamplerState _single_mie_scattering_texture_sampler : register(s0, space0);
Texture3D<float4> higher_order_scattering_texture : register(t0, space0);
SamplerState _higher_order_scattering_texture_sampler : register(s0, space0);

static float4 gl_Position;
static GroundIrradiance vGroundIrradiance;
static CloudsIrradiance vCloudsIrradiance;
static float2 vUv;
static float3 position;
static float3 vCameraPosition;
static float3 vCameraDirection;
static float3 vRayDirection;
static float3 vViewPosition;

struct SPIRV_Cross_Input
{
    float3 position : TEXCOORD0;
};

struct SPIRV_Cross_Output
{
    float2 vUv : TEXCOORD0;
    float3 vCameraPosition : TEXCOORD1;
    float3 vCameraDirection : TEXCOORD2;
    float3 vRayDirection : TEXCOORD3;
    float3 vViewPosition : TEXCOORD4;
    GroundIrradiance vGroundIrradiance : TEXCOORD5;
    CloudsIrradiance vCloudsIrradiance : TEXCOORD7;
    float4 gl_Position : SV_Position;
};

AtmosphereParameters get_ATMOSPHERE()
{
    AtmosphereParameters value;
    value.solar_irradiance = _97_fixed_ATMOSPHERE_solar_irradiance;
    value.sun_angular_radius = _97_fixed_ATMOSPHERE_sun_angular_radius;
    value.bottom_radius = _97_fixed_ATMOSPHERE_bottom_radius;
    value.top_radius = _97_fixed_ATMOSPHERE_top_radius;
    value.rayleigh_density.layers[0].width = _97_fixed_ATMOSPHERE_rayleigh_density_layers_0_width;
    value.rayleigh_density.layers[0].exp_term = _97_fixed_ATMOSPHERE_rayleigh_density_layers_0_exp_term;
    value.rayleigh_density.layers[0].exp_scale = _97_fixed_ATMOSPHERE_rayleigh_density_layers_0_exp_scale;
    value.rayleigh_density.layers[0].linear_term = _97_fixed_ATMOSPHERE_rayleigh_density_layers_0_linear_term;
    value.rayleigh_density.layers[0].constant_term = _97_fixed_ATMOSPHERE_rayleigh_density_layers_0_constant_term;
    value.rayleigh_density.layers[1].width = _97_fixed_ATMOSPHERE_rayleigh_density_layers_1_width;
    value.rayleigh_density.layers[1].exp_term = _97_fixed_ATMOSPHERE_rayleigh_density_layers_1_exp_term;
    value.rayleigh_density.layers[1].exp_scale = _97_fixed_ATMOSPHERE_rayleigh_density_layers_1_exp_scale;
    value.rayleigh_density.layers[1].linear_term = _97_fixed_ATMOSPHERE_rayleigh_density_layers_1_linear_term;
    value.rayleigh_density.layers[1].constant_term = _97_fixed_ATMOSPHERE_rayleigh_density_layers_1_constant_term;
    value.rayleigh_scattering = _97_fixed_ATMOSPHERE_rayleigh_scattering;
    value.mie_density.layers[0].width = _97_fixed_ATMOSPHERE_mie_density_layers_0_width;
    value.mie_density.layers[0].exp_term = _97_fixed_ATMOSPHERE_mie_density_layers_0_exp_term;
    value.mie_density.layers[0].exp_scale = _97_fixed_ATMOSPHERE_mie_density_layers_0_exp_scale;
    value.mie_density.layers[0].linear_term = _97_fixed_ATMOSPHERE_mie_density_layers_0_linear_term;
    value.mie_density.layers[0].constant_term = _97_fixed_ATMOSPHERE_mie_density_layers_0_constant_term;
    value.mie_density.layers[1].width = _97_fixed_ATMOSPHERE_mie_density_layers_1_width;
    value.mie_density.layers[1].exp_term = _97_fixed_ATMOSPHERE_mie_density_layers_1_exp_term;
    value.mie_density.layers[1].exp_scale = _97_fixed_ATMOSPHERE_mie_density_layers_1_exp_scale;
    value.mie_density.layers[1].linear_term = _97_fixed_ATMOSPHERE_mie_density_layers_1_linear_term;
    value.mie_density.layers[1].constant_term = _97_fixed_ATMOSPHERE_mie_density_layers_1_constant_term;
    value.mie_scattering = _97_fixed_ATMOSPHERE_mie_scattering;
    value.mie_extinction = _97_fixed_ATMOSPHERE_mie_extinction;
    value.mie_phase_function_g = _97_fixed_ATMOSPHERE_mie_phase_function_g;
    value.absorption_density.layers[0].width = _97_fixed_ATMOSPHERE_absorption_density_layers_0_width;
    value.absorption_density.layers[0].exp_term = _97_fixed_ATMOSPHERE_absorption_density_layers_0_exp_term;
    value.absorption_density.layers[0].exp_scale = _97_fixed_ATMOSPHERE_absorption_density_layers_0_exp_scale;
    value.absorption_density.layers[0].linear_term = _97_fixed_ATMOSPHERE_absorption_density_layers_0_linear_term;
    value.absorption_density.layers[0].constant_term = _97_fixed_ATMOSPHERE_absorption_density_layers_0_constant_term;
    value.absorption_density.layers[1].width = _97_fixed_ATMOSPHERE_absorption_density_layers_1_width;
    value.absorption_density.layers[1].exp_term = _97_fixed_ATMOSPHERE_absorption_density_layers_1_exp_term;
    value.absorption_density.layers[1].exp_scale = _97_fixed_ATMOSPHERE_absorption_density_layers_1_exp_scale;
    value.absorption_density.layers[1].linear_term = _97_fixed_ATMOSPHERE_absorption_density_layers_1_linear_term;
    value.absorption_density.layers[1].constant_term = _97_fixed_ATMOSPHERE_absorption_density_layers_1_constant_term;
    value.absorption_extinction = _97_fixed_ATMOSPHERE_absorption_extinction;
    value.ground_albedo = _97_fixed_ATMOSPHERE_ground_albedo;
    value.mu_s_min = _97_fixed_ATMOSPHERE_mu_s_min;
    return value;
}

float GetTextureCoordFromUnitRange(float x, int texture_size)
{
    return (0.5f / float(texture_size)) + (x * (1.0f - (1.0f / float(texture_size))));
}

float2 GetIrradianceTextureUvFromRMuS(AtmosphereParameters atmosphere, float r, float mu_s)
{
    float x_r = (r - atmosphere.bottom_radius) / (atmosphere.top_radius - atmosphere.bottom_radius);
    float x_mu_s = (mu_s * 0.5f) + 0.5f;
    return float2(GetTextureCoordFromUnitRange(x_mu_s, 64), GetTextureCoordFromUnitRange(x_r, 16));
}

float3 GetIrradiance(AtmosphereParameters atmosphere, Texture2D<float4> irradiance_texture_1, SamplerState _irradiance_texture_1_sampler, float r, float mu_s)
{
    float2 uv = GetIrradianceTextureUvFromRMuS(atmosphere, r, mu_s);
    return float3(irradiance_texture_1.SampleLevel(_irradiance_texture_1_sampler, uv, 0.0f).xyz);
}

float SafeSqrt(float a)
{
    return sqrt(max(a, 0.0f));
}

float ClampDistance(float d)
{
    return max(d, 0.0f);
}

float DistanceToTopAtmosphereBoundary(AtmosphereParameters atmosphere, float r, float mu)
{
    float discriminant = ((r * r) * ((mu * mu) - 1.0f)) + (atmosphere.top_radius * atmosphere.top_radius);
    return ClampDistance(((-r) * mu) + SafeSqrt(discriminant));
}

float2 GetTransmittanceTextureUvFromRMu(AtmosphereParameters atmosphere, float r, float mu)
{
    float H = sqrt((atmosphere.top_radius * atmosphere.top_radius) - (atmosphere.bottom_radius * atmosphere.bottom_radius));
    float rho = SafeSqrt((r * r) - (atmosphere.bottom_radius * atmosphere.bottom_radius));
    float d = DistanceToTopAtmosphereBoundary(atmosphere, r, mu);
    float d_min = atmosphere.top_radius - r;
    float d_max = rho + H;
    float x_mu = (d - d_min) / (d_max - d_min);
    float x_r = rho / H;
    return float2(GetTextureCoordFromUnitRange(x_mu, 256), GetTextureCoordFromUnitRange(x_r, 64));
}

float3 GetTransmittanceToTopAtmosphereBoundary(AtmosphereParameters atmosphere, Texture2D<float4> transmittance_texture_1, SamplerState _transmittance_texture_1_sampler, float r, float mu)
{
    float2 uv = GetTransmittanceTextureUvFromRMu(atmosphere, r, mu);
)HLSL"
R"HLSL(    return float3(transmittance_texture_1.SampleLevel(_transmittance_texture_1_sampler, uv, 0.0f).xyz);
}

float3 GetTransmittanceToSun(AtmosphereParameters atmosphere, Texture2D<float4> transmittance_texture_1, SamplerState _transmittance_texture_1_sampler, float r, float mu_s)
{
    float sin_theta_h = atmosphere.bottom_radius / r;
    float cos_theta_h = -sqrt(max(1.0f - (sin_theta_h * sin_theta_h), 0.0f));
    return GetTransmittanceToTopAtmosphereBoundary(atmosphere, transmittance_texture_1, _transmittance_texture_1_sampler, r, mu_s) * smoothstep(((-sin_theta_h) * atmosphere.sun_angular_radius) / 1.0f, (sin_theta_h * atmosphere.sun_angular_radius) / 1.0f, mu_s - cos_theta_h);
}

float3 GetSunAndSkyScalarIrradiance(AtmosphereParameters atmosphere, Texture2D<float4> transmittance_texture_1, SamplerState _transmittance_texture_1_sampler, Texture2D<float4> irradiance_texture_1, SamplerState _irradiance_texture_1_sampler, float3 _point, float3 sun_direction, out float3 sky_irradiance)
{
    float r = length(_point);
    float mu_s = dot(_point, sun_direction) / r;
    sky_irradiance = (GetIrradiance(atmosphere, irradiance_texture_1, _irradiance_texture_1_sampler, r, mu_s) * 2.0f) * 3.1415927410125732421875f;
    return atmosphere.solar_irradiance * GetTransmittanceToSun(atmosphere, transmittance_texture_1, _transmittance_texture_1_sampler, r, mu_s);
}

float3 GetSunAndSkyScalarIlluminance(float3 p, float3 sun_direction, inout float3 sky_irradiance)
{
    float3 param;
    float3 _441 = GetSunAndSkyScalarIrradiance(get_ATMOSPHERE(), transmittance_texture, _transmittance_texture_sampler, irradiance_texture, _irradiance_texture_sampler, p, sun_direction, param);
    sky_irradiance = param;
    float3 sun_irradiance = _441;
    sky_irradiance *= _97_SKY_SPECTRAL_RADIANCE_TO_LUMINANCE;
    return sun_irradiance * _97_SUN_SPECTRAL_RADIANCE_TO_LUMINANCE;
}

void sampleSunSkyIrradiance(float3 positionECEF)
{
    float3 param;
    float3 _464 = GetSunAndSkyScalarIlluminance(positionECEF * 0.001000000047497451305389404296875f, _97_sunDirection, param);
    vGroundIrradiance.sky = param;
    vGroundIrradiance.sun = _464;
    float3 surfaceNormal = normalize(positionECEF);
    float2 radii = (_97_bottomRadius.xx + float2(_97_minHeight, _97_maxHeight)) * 0.001000000047497451305389404296875f;
    float3 param_1;
    float3 _496 = GetSunAndSkyScalarIlluminance(surfaceNormal * radii.x, _97_sunDirection, param_1);
    vCloudsIrradiance.minSky = param_1;
    vCloudsIrradiance.minSun = _496;
    float3 param_2;
    float3 _508 = GetSunAndSkyScalarIlluminance(surfaceNormal * radii.y, _97_sunDirection, param_2);
    vCloudsIrradiance.maxSky = param_2;
    vCloudsIrradiance.maxSun = _508;
}

void vert_main()
{
    vUv = (position.xy * 0.5f) + 0.5f.xx;
    float3 viewPosition = mul(float4(position, 1.0f), _97_inverseProjectionMatrix).xyz;
    float3 worldDirection = mul(float4(viewPosition, 0.0f), _97_inverseViewMatrix).xyz;
    float3 cameraDirection = normalize(mul(float4(0.0f, 0.0f, -1.0f, 0.0f), _97_inverseViewMatrix).xyz);
    vCameraPosition = mul(float4(_97_cameraPosition, 1.0f), _97_worldToECEFMatrix).xyz;
    vCameraDirection = mul(float4(cameraDirection, 0.0f), _97_worldToECEFMatrix).xyz;
    vRayDirection = mul(float4(worldDirection, 0.0f), _97_worldToECEFMatrix).xyz;
    vViewPosition = viewPosition;
    float3 _587 = vCameraPosition;
    sampleSunSkyIrradiance(_587 + _97_altitudeCorrection);
    gl_Position = float4(position.xy, 1.0f, 1.0f);
    gl_Position.y = -gl_Position.y;
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    position = stage_input.position;
    vert_main();
    SPIRV_Cross_Output stage_output;
    stage_output.gl_Position = gl_Position;
    stage_output.vGroundIrradiance = vGroundIrradiance;
    stage_output.vCloudsIrradiance = vCloudsIrradiance;
    stage_output.vUv = vUv;
    stage_output.vCameraPosition = vCameraPosition;
    stage_output.vCameraDirection = vCameraDirection;
    stage_output.vRayDirection = vRayDirection;
    stage_output.vViewPosition = vViewPosition;
    return stage_output;
}
)HLSL";

inline constexpr const char* kTakramViewRayPixelHlsl =
R"HLSL(struct DensityProfileLayer
{
    float width;
    float exp_term;
    float exp_scale;
    float linear_term;
    float constant_term;
};

struct DensityProfile
{
    DensityProfileLayer layers[2];
};

struct AtmosphereParameters
{
    float3 solar_irradiance;
    float sun_angular_radius;
    float bottom_radius;
    float top_radius;
    DensityProfile rayleigh_density;
    float3 rayleigh_scattering;
    DensityProfile mie_density;
    float3 mie_scattering;
    float3 mie_extinction;
    float mie_phase_function_g;
    DensityProfile absorption_density;
    float3 absorption_extinction;
    float3 ground_albedo;
    float mu_s_min;
};

struct CloudDensityProfile
{
    float4 expTerms;
    float4 exponents;
    float4 linearTerms;
    float4 constantTerms;
};

struct WeatherSample
{
    float4 heightFraction;
    float4 density;
};

struct MediaSample
{
    float density;
    float4 weight;
    float scattering;
    float extinction;
};

struct IntersectionResult
{
    bool ground;
    float4 first;
    float4 second;
};

struct GroundIrradiance
{
    float3 sun;
    float3 sky;
};

struct CloudsIrradiance
{
    float3 minSun;
    float3 minSky;
    float3 maxSun;
    float3 maxSky;
};

cbuffer CloudCB : register(b0, space0)
{
    float3 _748_fixed_ATMOSPHERE_solar_irradiance : packoffset(c0);
    float _748_fixed_ATMOSPHERE_sun_angular_radius : packoffset(c0.w);
    float _748_fixed_ATMOSPHERE_bottom_radius : packoffset(c1);
    float _748_fixed_ATMOSPHERE_top_radius : packoffset(c1.y);
    float _748_fixed_ATMOSPHERE_rayleigh_density_layers_0_width : packoffset(c1.z);
    float _748_fixed_ATMOSPHERE_rayleigh_density_layers_0_exp_term : packoffset(c1.w);
    float _748_fixed_ATMOSPHERE_rayleigh_density_layers_0_exp_scale : packoffset(c2);
    float _748_fixed_ATMOSPHERE_rayleigh_density_layers_0_linear_term : packoffset(c2.y);
    float _748_fixed_ATMOSPHERE_rayleigh_density_layers_0_constant_term : packoffset(c2.z);
    float _748_fixed_ATMOSPHERE_rayleigh_density_layers_1_width : packoffset(c2.w);
    float _748_fixed_ATMOSPHERE_rayleigh_density_layers_1_exp_term : packoffset(c3);
    float _748_fixed_ATMOSPHERE_rayleigh_density_layers_1_exp_scale : packoffset(c3.y);
    float _748_fixed_ATMOSPHERE_rayleigh_density_layers_1_linear_term : packoffset(c3.z);
    float _748_fixed_ATMOSPHERE_rayleigh_density_layers_1_constant_term : packoffset(c3.w);
    float3 _748_fixed_ATMOSPHERE_rayleigh_scattering : packoffset(c4);
    float _748_fixed_ATMOSPHERE_mie_density_layers_0_width : packoffset(c4.w);
    float _748_fixed_ATMOSPHERE_mie_density_layers_0_exp_term : packoffset(c5);
    float _748_fixed_ATMOSPHERE_mie_density_layers_0_exp_scale : packoffset(c5.y);
    float _748_fixed_ATMOSPHERE_mie_density_layers_0_linear_term : packoffset(c5.z);
    float _748_fixed_ATMOSPHERE_mie_density_layers_0_constant_term : packoffset(c5.w);
    float _748_fixed_ATMOSPHERE_mie_density_layers_1_width : packoffset(c6);
    float _748_fixed_ATMOSPHERE_mie_density_layers_1_exp_term : packoffset(c6.y);
    float _748_fixed_ATMOSPHERE_mie_density_layers_1_exp_scale : packoffset(c6.z);
    float _748_fixed_ATMOSPHERE_mie_density_layers_1_linear_term : packoffset(c6.w);
    float _748_fixed_ATMOSPHERE_mie_density_layers_1_constant_term : packoffset(c7);
    float3 _748_fixed_ATMOSPHERE_mie_scattering : packoffset(c7.y);
    float3 _748_fixed_ATMOSPHERE_mie_extinction : packoffset(c8);
    float _748_fixed_ATMOSPHERE_mie_phase_function_g : packoffset(c8.w);
    float _748_fixed_ATMOSPHERE_absorption_density_layers_0_width : packoffset(c9);
    float _748_fixed_ATMOSPHERE_absorption_density_layers_0_exp_term : packoffset(c9.y);
    float _748_fixed_ATMOSPHERE_absorption_density_layers_0_exp_scale : packoffset(c9.z);
    float _748_fixed_ATMOSPHERE_absorption_density_layers_0_linear_term : packoffset(c9.w);
    float _748_fixed_ATMOSPHERE_absorption_density_layers_0_constant_term : packoffset(c10);
    float _748_fixed_ATMOSPHERE_absorption_density_layers_1_width : packoffset(c10.y);
    float _748_fixed_ATMOSPHERE_absorption_density_layers_1_exp_term : packoffset(c10.z);
    float _748_fixed_ATMOSPHERE_absorption_density_layers_1_exp_scale : packoffset(c10.w);
    float _748_fixed_ATMOSPHERE_absorption_density_layers_1_linear_term : packoffset(c11);
    float _748_fixed_ATMOSPHERE_absorption_density_layers_1_constant_term : packoffset(c11.y);
    float3 _748_fixed_ATMOSPHERE_absorption_extinction : packoffset(c12);
    float3 _748_fixed_ATMOSPHERE_ground_albedo : packoffset(c13);
    float _748_fixed_ATMOSPHERE_mu_s_min : packoffset(c13.w);
    float3 _748_SUN_SPECTRAL_RADIANCE_TO_LUMINANCE : packoffset(c14);
    float3 _748_SKY_SPECTRAL_RADIANCE_TO_LUMINANCE : packoffset(c15);
    float2 _748_resolution : packoffset(c16);
    int _748_frame : packoffset(c16.z);
    float _748_bottomRadius : packoffset(c16.w);
    row_major float4x4 _748_worldToECEFMatrix : packoffset(c17);
    row_major float4x4 _748_ecefToWorldMatrix : packoffset(c21);
    float3 _748_altitudeCorrection : packoffset(c25);
    float3 _748_sunDirection : packoffset(c26);
    float _748_scatteringCoefficient : packoffset(c26.w);
    float _748_absorptionCoefficient : packoffset(c27);
    float _748_minDensity : packoffset(c27.y);
    float _748_minExtinction : packoffset(c27.z);
    float _748_minTransmittance : packoffset(c27.w);
    float2 _748_localWeatherRepeat : packoffset(c28);
    float2 _748_localWeatherOffset : packoffset(c28.z);
    float _748_coverage : packoffset(c29);
    float3 _748_shapeRepeat : packoffset(c29.y);
    float3 _748_shapeOffset : packoffset(c30);
    float3 _748_shapeDetailRepeat : packoffset(c31);
    float3 _748_shapeDetailOffset : packoffset(c32);
    float _748_hazeDensityScale : packoffset(c32.w);
    float _748_hazeExponent : packoffset(c33);
    float _748_hazeScatteringCoefficient : packoffset(c33.y);
    float _748_hazeAbsorptionCoefficient : packoffset(c33.z);
    float4 _748_minLayerHeights : packoffset(c34);
    float4 _748_maxLayerHeights : packoffset(c35);
    float3 _748_minIntervalHeights : packoffset(c36);
    float3 _748_maxIntervalHeights : packoffset(c37);
    float4 _748_densityScales : packoffset(c38);
    float4 _748_shapeAmounts : packoffset(c39);
    float4 _748_shapeDetailAmounts : packoffset(c40);
    float4 _748_weatherExponents : packoffset(c41);
    float4 _748_shapeAlteringBiases : packoffset(c42);
    float4 _748_coverageFilterWidths : packoffset(c43);
    float _748_minHeight : packoffset(c44);
    float _748_maxHeight : packoffset(c44.y);
    float _748_shadowTopHeight : packoffset(c44.z);
    float _748_shadowBottomHeight : packoffset(c44.w);
    float4 _748_shadowLayerMask : packoffset(c45);
    float4 _748_fixed_densityProfile_expTerms : packoffset(c46);
    float4 _748_fixed_densityProfile_exponents : packoffset(c47);
    float4 _748_fixed_densityProfile_linearTerms : packoffset(c48);
    float4 _748_fixed_densityProfile_constantTerms : packoffset(c49);
    row_major float4x4 _748_viewMatrix : packoffset(c50);
    row_major float4x4 _748_reprojectionMatrix : packoffset(c54);
    row_major float4x4 _748_viewReprojectionMatrix : packoffset(c58);
    float _748_cameraNear : packoffset(c62);
    float _748_cameraFar : packoffset(c62.y);
    float _748_cameraHeight : packoffset(c62.z);
    float2 _748_temporalJitter : packoffset(c63);
    float2 _748_targetUvScale : packoffset(c63.z);
    float _748_mipLevelScale : packoffset(c64);
    float _748_skyLightScale : packoffset(c64.y);
    float _748_groundBounceScale : packoffset(c64.z);
    float _748_powderScale : packoffset(c64.w);
    float _748_powderExponent : packoffset(c65);
    int _748_maxIterationCount : packoffset(c65.y);
    float _748_minStepSize : packoffset(c65.z);
    float _748_maxStepSize : packoffset(c65.w);
    float _748_maxRayDistance : packoffset(c66);
    float _748_perspectiveStepScale : packoffset(c66.y);
    int _748_maxIterationCountToSun : packoffset(c66.z);
    int _748_maxIterationCountToGround : packoffset(c66.w);
    float _748_minSecondaryStepSize : packoffset(c67);
    float _748_secondaryStepScale : packoffset(c67.y);
    float2 _748_shadowTexelSize : packoffset(c67.z);
    float2 _748_shadowIntervals[2] : packoffset(c68);
    row_major float4x4 _748_shadowMatrices[2] : packoffset(c70);
    float _748_shadowFar : packoffset(c78);
    float _748_maxShadowFilterRadius : packoffset(c78.y);
};

Texture3D<float4> higher_order_scattering_texture : register(t4, space0);
SamplerState _higher_order_scattering_texture_sampler : register(s4, space0);
Texture2D<float4> transmittance_texture : register(t1, space0);
SamplerState _transmittance_texture_sampler : register(s1, space0);
Texture3D<float4> scattering_texture : register(t2, space0);
SamplerState _scattering_texture_sampler : register(s2, space0);
Texture3D<float4> single_mie_scattering_texture : register(t3, space0);
SamplerState _single_mie_scattering_texture_sampler : register(s3, space0);
Texture3D<float4> stbnTexture : register(t5, space0);
SamplerState _stbnTexture_sampler : register(s5, space0);
Texture2D<float4> localWeatherTexture : register(t6, space0);
SamplerState _localWeatherTexture_sampler : register(s6, space0);
Texture3D<float4> shapeTexture : register(t7, space0);
SamplerState _shapeTexture_sampler : register(s7, space0);
Texture3D<float4> shapeDetailTexture : register(t8, space0);
SamplerState _shapeDetailTexture_sampler : register(s8, space0);
Texture2DArray<float4> shadowBuffer : register(t10, space0);
SamplerState _shadowBuffer_sampler : register(s10, space0);
Texture2D<float4> depthBuffer : register(t9, space0);
SamplerState _depthBuffer_sampler : register(s9, space0);
Texture2D<float4> irradiance_texture : register(t0, space0);
SamplerState _irradiance_texture_sampler : register(s0, space0);

static float4 gl_FragCoord;
static GroundIrradiance vGroundIrradiance;
static CloudsIrradiance vCloudsIrradiance;
static float2 vUv;
static float3 vCameraDirection;
static float3 vCameraPosition;
static float3 vRayDirection;
static float3 vViewPosition;
static float4 outputColor;
static float3 outputDepthVelocity;

struct SPIRV_Cross_Input
{
    float2 vUv : TEXCOORD0;
    float3 vCameraPosition : TEXCOORD1;
    float3 vCameraDirection : TEXCOORD2;
    float3 vRayDirection : TEXCOORD3;
    float3 vViewPosition : TEXCOORD4;
    GroundIrradiance vGroundIrradiance : TEXCOORD5;
    CloudsIrradiance vCloudsIrradiance : TEXCOORD7;
    float4 gl_FragCoord : SV_Position;
};

struct SPIRV_Cross_Output
{
    float4 outputColor : SV_Target0;
    float3 outputDepthVelocity : SV_Target1;
};

uint3 spvTextureSize(Texture3D<float4> Tex, uint Level, out uint Param)
{
    uint3 ret;
    Tex.GetDimensions(Level, ret.x, ret.y, ret.z, Param);
    return ret;
}

bool rayIntersectsGround(float3 cameraPosition, float3 rayDirection)
{
    float r = length(cameraPosition);
    float mu = dot(cameraPosition, rayDirection) / r;
    bool _3426 = mu < 0.0f;
    bool _3444;
    if (_3426)
    {
        _3444 = (((r * r) * ((mu * mu) - 1.0f)) + (_748_bottomRadius * _748_bottomRadius)) >= 0.0f;
    }
    else
    {
        _3444 = _3426;
    }
    return _3444;
}

void raySphereIntersections(float3 origin, float3 direction, float3 center, float4 radius, out float4 intersection1, out float4 intersection2)
{
    float3 a = origin - center;
    float b = 2.0f * dot(direction, a);
    float4 c = dot(a, a).xxxx - (radius * radius);
    float4 discriminant = (b * b).xxxx - (c * 4.0f);
    float4 mask = step(discriminant, 0.0f.xxxx);
    float4 Q = sqrt(max(0.0f.xxxx, discriminant));
    intersection1 = lerp(((-b).xxxx - Q) * 0.5f, (-1.0f).xxxx, mask);
    intersection2 = lerp(((-b).xxxx + Q) * 0.5f, (-1.0f).xxxx, mask);
}

void raySphereIntersections(float3 origin, float3 direction, float4 radius, out float4 intersection1, out float4 intersection2)
{
    float4 param;
    float4 param_1;
    raySphereIntersections(origin, direction, 0.0f.xxx, radius, param, param_1);
    intersection1 = param;
    intersection2 = param_1;
}

IntersectionResult getIntersections(float3 cameraPosition, float3 rayDirection)
{
    IntersectionResult intersections;
    intersections.ground = rayIntersectsGround(cameraPosition, rayDirection);
    float4 param;
)HLSL"
R"HLSL(    float4 param_1;
    raySphereIntersections(cameraPosition, rayDirection, _748_bottomRadius.xxxx + float4(0.0f, _748_minHeight, _748_maxHeight, _748_shadowTopHeight), param, param_1);
    intersections.first = param;
    intersections.second = param_1;
    return intersections;
}

float2 getRayNearFar(IntersectionResult intersections)
{
    float2 nearFar;
    if (_748_cameraHeight < _748_minHeight)
    {
        if (intersections.ground)
        {
            nearFar = (-1.0f).xx;
        }
        else
        {
            nearFar = float2(intersections.second.y, intersections.second.z);
            nearFar.y = min(nearFar.y, _748_maxRayDistance);
        }
    }
    else
    {
        if (_748_cameraHeight < _748_maxHeight)
        {
            if (intersections.ground)
            {
                nearFar = float2(_748_cameraNear, intersections.first.y);
            }
            else
            {
                nearFar = float2(_748_cameraNear, intersections.second.z);
            }
        }
        else
        {
            nearFar = float2(intersections.first.z, intersections.second.z);
            if (intersections.ground)
            {
                nearFar.y = intersections.first.y;
            }
        }
    }
    return nearFar;
}

float2 getHazeRayNearFar(IntersectionResult intersections)
{
    float2 nearFar;
    if (_748_cameraHeight < _748_maxHeight)
    {
        if (intersections.ground)
        {
            nearFar = float2(_748_cameraNear, intersections.first.x);
        }
        else
        {
            nearFar = float2(_748_cameraNear, intersections.second.z);
        }
    }
    else
    {
        nearFar = float2(_748_cameraNear, intersections.second.z);
        if (intersections.ground)
        {
            nearFar.y = intersections.first.x;
        }
    }
    return nearFar;
}

float readDepthValue(Texture2D<float4> depthBuffer_1, SamplerState _depthBuffer_1_sampler, float2 uv)
{
    float _465 = depthBuffer_1.SampleLevel(_depthBuffer_1_sampler, uv, 0).x;
    return _465;
}

float reverseLogDepth(float depth, float near, float far)
{
    return depth;
}

float perspectiveDepthToViewZ(float depth, float near, float far)
{
    return (near * far) / (((far - near) * depth) - far);
}

float getViewZ(float depth)
{
    return perspectiveDepthToViewZ(depth, _748_cameraNear, _748_cameraFar);
}

float getRayDistanceToScene(float3 rayDirection, inout float viewZ)
{
    float depth = readDepthValue(depthBuffer, _depthBuffer_sampler, (vUv * _748_targetUvScale) + _748_temporalJitter);
    if (depth < 0.99999988079071044921875f)
    {
        depth = reverseLogDepth(depth, _748_cameraNear, _748_cameraFar);
        viewZ = getViewZ(depth);
        return (-viewZ) / dot(rayDirection, vCameraDirection);
    }
    viewZ = 0.0f;
    return 0.0f;
}

float getSTBN()
{
    uint _1769_dummy_parameter;
    int3 size = int3(spvTextureSize(stbnTexture, uint(0), _1769_dummy_parameter));
    float3 scale = 1.0f.xxx / float3(size);
    return stbnTexture.SampleLevel(_stbnTexture_sampler, float3(gl_FragCoord.xy, float(_748_frame % size.z)) * scale, 0).x;
}

float2 getCubeSphereUv(float3 position)
{
    float3 n = normalize(position);
    float3 f = abs(n);
    float3 c = n / max(f.x, max(f.y, f.z)).xxx;
    float2 m;
    if (all(bool2(f.yy.x > f.xz.x, f.yy.y > f.xz.y)))
    {
        float2 _1827;
        if (c.y > 0.0f)
        {
            _1827 = float2(-n.x, n.z);
        }
        else
        {
            _1827 = n.xz;
        }
        m = _1827;
    }
    else
    {
        if (all(bool2(f.xx.x > f.yz.x, f.xx.y > f.yz.y)))
        {
            float2 _1852;
            if (c.x > 0.0f)
            {
                _1852 = n.yz;
            }
            else
            {
                _1852 = float2(-n.y, n.z);
            }
            m = _1852;
        }
        else
        {
            float2 _1869;
            if (c.z > 0.0f)
            {
                _1869 = n.xy;
            }
            else
            {
                _1869 = float2(n.x, -n.y);
            }
            m = _1869;
        }
    }
    float2 m2 = m * m;
    // Rationalize the cube-sphere coordinate. Subtracting nearly equal roots
    // collapses many metres of weather U to the same value near a face axis.
    const float radial = 1.5f + m2.x - m2.y;
    const float root = sqrt(max(0.0f, radial * radial - 6.0f * m2.x));
    float2 uv;
    uv.x = m.x * sqrt(6.0f / (radial + root));
    uv.y = sqrt(6.0f / (3.0f - (uv.x * uv.x))) * m.y;
    return (uv * 0.5f) + 0.5f.xx;
}

float2 getGlobeUv(float3 position)
{
    return getCubeSphereUv(position);
}

float getMipLevel(float2 uv)
{
    float2 coord = uv * _748_resolution;
    float2 uvDerivativeX = ddx(coord);
    float2 uvDerivativeY = ddy(coord);
    float deltaMaxSqr = max(dot(uvDerivativeX, uvDerivativeX), dot(uvDerivativeY, uvDerivativeY)) * 0.100000001490116119384765625f;
    return max(0.0f, 0.5f * log2(max(1.0f, deltaMaxSqr)));
}

bool insideLayerIntervals(float height)
{
    float3 _1973 = height.xxx;
    bool3 gt = bool3(_1973.x > _748_minIntervalHeights.x, _1973.y > _748_minIntervalHeights.y, _1973.z > _748_minIntervalHeights.z);
    float3 _1979 = height.xxx;
    bool3 lt = bool3(_1979.x < _748_maxIntervalHeights.x, _1979.y < _748_maxIntervalHeights.y, _1979.z < _748_maxIntervalHeights.z);
    return any(bool3(gt.x && lt.x, gt.y && lt.y, gt.z && lt.z));
}

float4 remapClamped(float4 x, float4 min1, float4 max1)
{
    return clamp((x - min1) / (max1 - min1), 0.0f.xxxx, 1.0f.xxxx);
}

float4 shapeAlteringFunction(float4 heightFraction, float4 bias)
{
    float4 biased = pow(heightFraction, bias);
    float4 x = clamp((biased * 2.0f) - 1.0f.xxxx, (-1.0f).xxxx, 1.0f.xxxx);
    return 1.0f.xxxx - (x * x);
}

WeatherSample sampleWeather(float2 uv, float height, float mipLevel)
{
    WeatherSample weather;
    weather.heightFraction = float4(saturate((height - _748_minLayerHeights.xyz) /
        (_748_maxLayerHeights.xyz - _748_minLayerHeights.xyz)), 1.0f);
    float4 localWeather = pow(localWeatherTexture.SampleLevel(_localWeatherTexture_sampler, (uv * _748_localWeatherRepeat) + _748_localWeatherOffset, mipLevel), _748_weatherExponents);
    // The unused weather A channel separates cloud banks across both low layers.
    const float clearing = smoothstep(0.25f, 0.56f, localWeather.a);
    const float openness = lerp(clearing, 1.0f, smoothstep(0.58f, 0.94f, _748_coverage));
    const float2 core = smoothstep(0.16f, 0.83f, localWeather.rg * 0.68f + localWeather.aa * 0.32f);
    const float2 bankBase = _748_minLayerHeights.xy + lerp(float2(210.0f, 325.0f), float2(28.0f, 65.0f), core);
    const float2 bankTop = lerp(_748_minLayerHeights.xy, _748_maxLayerHeights.xy, 0.52f + 0.48f * core);
    weather.heightFraction.xy = saturate((height - bankBase) / (bankTop - bankBase));
    float4 heightScale = shapeAlteringFunction(weather.heightFraction, _748_shapeAlteringBiases);
    float4 factor = 1.0f.xxxx - (heightScale * _748_coverage);
    weather.density = remapClamped(lerp(localWeather, 1.0f.xxxx, _748_coverageFilterWidths), factor, factor + _748_coverageFilterWidths);
    weather.density.xy *= openness;
    weather.density.z *= lerp(0.68f, 1.0f, openness);
    weather.density.w = 0.0f;
    return weather;
}

CloudDensityProfile get_densityProfile()
{
    CloudDensityProfile value;
    value.expTerms = _748_fixed_densityProfile_expTerms;
    value.exponents = _748_fixed_densityProfile_exponents;
    value.linearTerms = _748_fixed_densityProfile_linearTerms;
    value.constantTerms = _748_fixed_densityProfile_constantTerms;
    return value;
}

float4 getLayerDensity(float4 heightFraction)
{
    return ((get_densityProfile().expTerms * exp(get_densityProfile().exponents * heightFraction)) + (get_densityProfile().linearTerms * heightFraction)) + get_densityProfile().constantTerms;
}

MediaSample sampleMedia(WeatherSample weather, float3 position, float2 uv, float mipLevel, float jitter, int3 sampleCount)
{
    float4 density = weather.density;
    float3 surfaceNormal = normalize(position);
    float localWeatherSpeed = length(_748_localWeatherOffset);
    float3 evolution = ((-surfaceNormal) * localWeatherSpeed) * 20000.0f;
    float3 turbulence = 0.0f.xxx;
    float3 shapePosition = (((position + evolution) + turbulence) * _748_shapeRepeat) + _748_shapeOffset;
    float shape = shapeTexture.SampleLevel(_shapeTexture_sampler, shapePosition, 0).x;
    density = remapClamped(density, (1.0f - shape).xxxx * _748_shapeAmounts, 1.0f.xxxx);
    if (mipLevel < 1.0f)
    {
        float3 detailPosition = ((position + turbulence) * _748_shapeDetailRepeat) + _748_shapeDetailOffset;
        float detail = shapeDetailTexture.SampleLevel(_shapeDetailTexture_sampler, detailPosition, 0).x;
        float4 lift = smoothstep(0.15f, 0.53f, weather.heightFraction);
        float4 cut = lerp(pow(detail, 6.0f).xxxx, (1.0f - detail).xxxx, lift) * _748_shapeDetailAmounts * 0.36f;
        float4 eroded = saturate((density * 1.74f - cut) / (1.0f - cut));
        density = lerp(density, eroded, 1.0f - smoothstep(0.15f, 1.0f, mipLevel));
    }
    density = clamp((density * _748_densityScales) * getLayerDensity(weather.heightFraction), 0.0f.xxxx, 1.0f.xxxx);
    float densitySum = ((density.x + density.y) + density.z) + density.w;
    MediaSample media;
    media.weight = density / max(densitySum, 1e-7f);
    media.scattering = densitySum * _748_scatteringCoefficient;
    media.extinction = (densitySum * _748_absorptionCoefficient) + media.scattering;
    return media;
}

float remapClamped(float x, float min1, float max1)
{
    return clamp((x - min1) / (max1 - min1), 0.0f, 1.0f);
}

float3 getCloudsSunSkyIrradiance(float3 position, float height, out float3 skyIrradiance)
{
    float alpha = remapClamped(height, _748_minHeight, _748_maxHeight);
    skyIrradiance = lerp(vCloudsIrradiance.minSky, vCloudsIrradiance.maxSky, alpha.xxx);
    return lerp(vCloudsIrradiance.minSun, vCloudsIrradiance.maxSun, alpha.xxx);
}

float remap(float x, float min1, float max1, float min2, float max2)
{
    return min2 + (((x - min1) / (max1 - min1)) * (max2 - min2));
}

MediaSample sampleMedia(WeatherSample weather, float3 position, float2 uv, float mipLevel, float jitter)
{
    int3 param;
    int3 sampleCount = param;
    return sampleMedia(weather, position, uv, mipLevel, jitter, param);
}

float marchOpticalDepth(float3 rayOrigin, float3 rayDirection, int maxIterationCount, float mipLevel, float jitter, inout float rayDistance)
{
    float arg = float(maxIterationCount + 1);
    int iterationCount = int(max(0.0f, remap(mipLevel, 0.0f, 1.0f, arg, 1.0f) - jitter));
    if (iterationCount == 0)
    {
        return 0.5f;
    }
    float stepSize = _748_minSecondaryStepSize / float(iterationCount);
    float nextDistance = stepSize * jitter;
    float opticalDepth = 0.0f;
    for (int i = 0; i < iterationCount; i++)
    {
        rayDistance = nextDistance;
        float3 position = (rayDirection * rayDistance) + rayOrigin;
        float2 uv = getGlobeUv(position);
        float height = length(position) - _748_bottomRadius;
        WeatherSample weather = sampleWeather(uv, height, mipLevel);
        MediaSample media = sampleMedia(weather, position, uv, mipLevel, jitter);
        opticalDepth += (media.extinction * stepSize);
        nextDistance += stepSize;
        stepSize *= _748_secondaryStepScale;
    }
    return opticalDepth;
}

float raySphereSecondIntersection(float3 origin, float3 direction, float3 center, float radius)
{
    float3 a = origin - center;
    float b = 2.0f * dot(direction, a);
    float c = dot(a, a) - (radius * radius);
    float discriminant = (b * b) - (4.0f * c);
    float _518;
    if (discriminant < 0.0f)
    {
        _518 = -1.0f;
    }
    else
    {
        _518 = ((-b) + sqrt(discriminant)) * 0.5f;
    }
    return _518;
}

float getDistanceToShadowTop(float3 rayPosition)
{
    return raySphereSecondIntersection(rayPosition, _748_sunDirection, 0.0f.xxx, _748_bottomRadius + _748_shadowTopHeight);
}

float3 ecefToWorld(float3 positionECEF)
{
    return mul(float4(positionECEF - _748_altitudeCorrection, 1.0f), _748_ecefToWorldMatrix).xyz;
}

float viewZToOrthographicDepth(float viewZ, float near, float far)
{
    return (viewZ + near) / (near - far);
}

int getFadedCascadeIndex(float4x4 viewMatrix, float3 worldPosition, float2 intervals[2], float near, float far, float jitter)
{
    float4 viewPosition = mul(float4(worldPosition, 1.0f), viewMatrix);
    float depth = viewZToOrthographicDepth(viewPosition.z, near, far);
    int nextIndex = -1;
    int prevIndex = -1;
    float2 interval = intervals[0];
    float intervalCenter = (interval.x + interval.y) * 0.5f;
    float _615;
    if (depth < intervalCenter)
    {
        _615 = interval.x;
    }
    else
    {
        _615 = interval.y;
    }
    float closestEdge = _615;
    float margin = (closestEdge * closestEdge) * 0.5f;
    interval += (float2(-0.5f, 0.5f) * margin);
    bool _638 = depth >= interval.x;
    bool _645;
    if (_638)
    {
        _645 = depth < interval.y;
    }
    else
    {
        _645 = _638;
    }
    float alpha;
    if (_645)
    {
)HLSL"
R"HLSL(        prevIndex = nextIndex;
        nextIndex = 0;
        alpha = clamp(min(depth - interval.x, interval.y - depth) / margin, 0.0f, 1.0f);
    }
    interval = intervals[1];
    intervalCenter = (interval.x + interval.y) * 0.5f;
    float _673;
    if (depth < intervalCenter)
    {
        _673 = interval.x;
    }
    else
    {
        _673 = interval.y;
    }
    closestEdge = _673;
    margin = (closestEdge * closestEdge) * 0.5f;
    interval += (float2(-0.5f, 0.5f) * margin);
    if (depth >= interval.x)
    {
        prevIndex = nextIndex;
        nextIndex = 1;
        alpha = clamp((depth - interval.x) / margin, 0.0f, 1.0f);
    }
    return (jitter <= alpha) ? nextIndex : prevIndex;
}

float2 getShadowUv(float3 worldPosition, int cascadeIndex)
{
    float4 clip = mul(float4(worldPosition, 1.0f), _748_shadowMatrices[cascadeIndex]);
    clip /= clip.w.xxxx;
    return (clip.xy * 0.5f) + 0.5f.xx;
}

float readShadowOpticalDepth(float2 uv, float distanceToTop, float distanceOffset, int cascadeIndex)
{
    float4 shadow = shadowBuffer.SampleLevel(_shadowBuffer_sampler, float3(uv, float(cascadeIndex)), 0);
    float distanceToFront = max(0.0f, (distanceToTop - distanceOffset) - shadow.x);
    return min(shadow.z + shadow.w, shadow.y * distanceToFront);
}

float interleavedGradientNoise(float2 coord)
{
    return frac(52.98291778564453125f * frac(dot(coord, float2(0.067110560834407806396484375f, 0.005837149918079376220703125f))));
}

float2 vogelDisk(int index, int sampleCount, float phi)
{
    float r = sqrt(float(index) + 0.5f) / sqrt(float(sampleCount));
    float theta = (float(index) * 2.3999631404876708984375f) + phi;
    return float2(cos(theta), sin(theta)) * r;
}

float sampleShadowOpticalDepthPCF(float3 worldPosition, float distanceToTop, float distanceOffset, float radius, int cascadeIndex)
{
    float2 uv = getShadowUv(worldPosition, cascadeIndex);
    bool _2332 = uv.x < 0.0f;
    bool _2339;
    if (!_2332)
    {
        _2339 = uv.x > 1.0f;
    }
    else
    {
        _2339 = _2332;
    }
    bool _2346;
    if (!_2339)
    {
        _2346 = uv.y < 0.0f;
    }
    else
    {
        _2346 = _2339;
    }
    bool _2353;
    if (!_2346)
    {
        _2353 = uv.y > 1.0f;
    }
    else
    {
        _2353 = _2346;
    }
    if (_2353)
    {
        return 0.0f;
    }
    if (radius < 0.100000001490116119384765625f)
    {
        return readShadowOpticalDepth(uv, distanceToTop, distanceOffset, cascadeIndex);
    }
    float sum = 0.0f;
    int arg = 0;
    int arg_1 = 8;
    float2 offset = vogelDisk(arg, arg_1, interleavedGradientNoise(gl_FragCoord.xy + (_748_temporalJitter * _748_resolution)) * 6.283185482025146484375f);
    sum += readShadowOpticalDepth(uv + ((offset * radius) * _748_shadowTexelSize), distanceToTop, distanceOffset, cascadeIndex);
    int arg_2 = 1;
    int arg_3 = 8;
    offset = vogelDisk(arg_2, arg_3, interleavedGradientNoise(gl_FragCoord.xy + (_748_temporalJitter * _748_resolution)) * 6.283185482025146484375f);
    sum += readShadowOpticalDepth(uv + ((offset * radius) * _748_shadowTexelSize), distanceToTop, distanceOffset, cascadeIndex);
    int arg_4 = 2;
    int arg_5 = 8;
    offset = vogelDisk(arg_4, arg_5, interleavedGradientNoise(gl_FragCoord.xy + (_748_temporalJitter * _748_resolution)) * 6.283185482025146484375f);
    sum += readShadowOpticalDepth(uv + ((offset * radius) * _748_shadowTexelSize), distanceToTop, distanceOffset, cascadeIndex);
    int arg_6 = 3;
    int arg_7 = 8;
    offset = vogelDisk(arg_6, arg_7, interleavedGradientNoise(gl_FragCoord.xy + (_748_temporalJitter * _748_resolution)) * 6.283185482025146484375f);
    sum += readShadowOpticalDepth(uv + ((offset * radius) * _748_shadowTexelSize), distanceToTop, distanceOffset, cascadeIndex);
    int arg_8 = 4;
    int arg_9 = 8;
    offset = vogelDisk(arg_8, arg_9, interleavedGradientNoise(gl_FragCoord.xy + (_748_temporalJitter * _748_resolution)) * 6.283185482025146484375f);
    sum += readShadowOpticalDepth(uv + ((offset * radius) * _748_shadowTexelSize), distanceToTop, distanceOffset, cascadeIndex);
    int arg_10 = 5;
    int arg_11 = 8;
    offset = vogelDisk(arg_10, arg_11, interleavedGradientNoise(gl_FragCoord.xy + (_748_temporalJitter * _748_resolution)) * 6.283185482025146484375f);
    sum += readShadowOpticalDepth(uv + ((offset * radius) * _748_shadowTexelSize), distanceToTop, distanceOffset, cascadeIndex);
    int arg_12 = 6;
    int arg_13 = 8;
    offset = vogelDisk(arg_12, arg_13, interleavedGradientNoise(gl_FragCoord.xy + (_748_temporalJitter * _748_resolution)) * 6.283185482025146484375f);
    sum += readShadowOpticalDepth(uv + ((offset * radius) * _748_shadowTexelSize), distanceToTop, distanceOffset, cascadeIndex);
    int arg_14 = 7;
    int arg_15 = 8;
    offset = vogelDisk(arg_14, arg_15, interleavedGradientNoise(gl_FragCoord.xy + (_748_temporalJitter * _748_resolution)) * 6.283185482025146484375f);
    sum += readShadowOpticalDepth(uv + ((offset * radius) * _748_shadowTexelSize), distanceToTop, distanceOffset, cascadeIndex);
    return sum / 8.0f;
}

float sampleShadowOpticalDepth(float3 rayPosition, float distanceOffset, float radius, float jitter)
{
    float distanceToTop = getDistanceToShadowTop(rayPosition);
    if (distanceToTop <= 0.0f)
    {
        return 0.0f;
    }
    float3 worldPosition = ecefToWorld(rayPosition);
    float2 arg[2];
    arg[0] = _748_shadowIntervals[0];
    arg[1] = _748_shadowIntervals[1];
    int cascadeIndex = getFadedCascadeIndex(_748_viewMatrix, worldPosition, arg, _748_cameraNear, _748_shadowFar, jitter);
    float _2605;
    if (cascadeIndex >= 0)
    {
        _2605 = sampleShadowOpticalDepthPCF(worldPosition, distanceToTop, distanceOffset, radius, cascadeIndex);
    }
    else
    {
        _2605 = 0.0f;
    }
    return _2605;
}

float2 henyeyGreenstein(float2 g, float cosTheta)
{
    float2 g2 = g * g;
    return ((1.0f.xx - g2) / max(1.0000000116860974230803549289703e-07f.xx, pow((1.0f.xx + g2) - ((g * 2.0f) * cosTheta), 1.5f.xx))) * 0.079577468335628509521484375f;
}

float phaseFunction(float cosTheta, float attenuation)
{
    return dot(henyeyGreenstein(float2(0.699999988079071044921875f, -0.20000000298023223876953125f) * attenuation, cosTheta), 0.5f.xx);
}

float approximateMultipleScattering(float opticalDepth, float cosTheta)
{
    float3 coeffs = 1.0f.xxx;
    float scattering = 0.0f;
    float beerLambert = exp((-opticalDepth) * coeffs.y);
    scattering += ((coeffs.x * beerLambert) * phaseFunction(cosTheta, coeffs.z));
    coeffs *= 0.5f.xxx;
    beerLambert = exp((-opticalDepth) * coeffs.y);
    scattering += ((coeffs.x * beerLambert) * phaseFunction(cosTheta, coeffs.z));
    coeffs *= 0.5f.xxx;
    beerLambert = exp((-opticalDepth) * coeffs.y);
    scattering += ((coeffs.x * beerLambert) * phaseFunction(cosTheta, coeffs.z));
    coeffs *= 0.5f.xxx;
    beerLambert = exp((-opticalDepth) * coeffs.y);
    scattering += ((coeffs.x * beerLambert) * phaseFunction(cosTheta, coeffs.z));
    coeffs *= 0.5f.xxx;
    beerLambert = exp((-opticalDepth) * coeffs.y);
    scattering += ((coeffs.x * beerLambert) * phaseFunction(cosTheta, coeffs.z));
    coeffs *= 0.5f.xxx;
    beerLambert = exp((-opticalDepth) * coeffs.y);
    scattering += ((coeffs.x * beerLambert) * phaseFunction(cosTheta, coeffs.z));
    coeffs *= 0.5f.xxx;
    beerLambert = exp((-opticalDepth) * coeffs.y);
    scattering += ((coeffs.x * beerLambert) * phaseFunction(cosTheta, coeffs.z));
    coeffs *= 0.5f.xxx;
    beerLambert = exp((-opticalDepth) * coeffs.y);
    scattering += ((coeffs.x * beerLambert) * phaseFunction(cosTheta, coeffs.z));
    coeffs *= 0.5f.xxx;
    return scattering;
}

float marchOpticalDepth(float3 rayOrigin, float3 rayDirection, int maxIterationCount, float mipLevel, float jitter)
{
    float param;
    float _2727 = marchOpticalDepth(rayOrigin, rayDirection, maxIterationCount, mipLevel, jitter, param);
    float rayDistance = param;
    return _2727;
}

float3 getGroundSunSkyIrradiance(float3 position, float3 surfaceNormal, float height, out float3 skyIrradiance)
{
    skyIrradiance = vGroundIrradiance.sky;
    return vGroundIrradiance.sun;
}

float3 approximateRadianceFromGround(float3 position, float3 surfaceNormal, float height, float mipLevel, float jitter)
{
    float opticalDepthToGround = marchOpticalDepth(position, -surfaceNormal, _748_maxIterationCountToGround, mipLevel, jitter);
    float3 param;
    float3 _2920 = getGroundSunSkyIrradiance(position, surfaceNormal, height, param);
    float3 skyIrradiance = param;
    float3 sunIrradiance = _2920;
    float3 groundIrradiance = skyIrradiance + (sunIrradiance * (1.0f - _748_coverage));
    float3 bouncedRadiance = groundIrradiance * 0.095492966473102569580078125f;
    return bouncedRadiance * exp(-opticalDepthToGround);
}

float4 marchClouds(float3 rayOrigin, float3 rayDirection, float2 rayNearFar, float cosTheta, float jitter, float rayStartTexelsPerPixel, inout float frontDepth, inout int3 sampleCount)
{
    sampleCount = int3(0, 0, 0);
    float3 radianceIntegral = 0.0f.xxx;
    float transmittanceIntegral = 1.0f;
    float weightedDistanceSum = 0.0f;
    float transmittanceSum = 0.0f;
    float maxRayDistance = rayNearFar.y - rayNearFar.x;
    float stepSize = _748_minStepSize + ((_748_perspectiveStepScale - 1.0f) * rayNearFar.x);
    // Stratify the first in-layer sample over one step. A two-step offset
    // randomly skipped thin portions of the lower deck near the horizon.
    float rayDistance = stepSize * jitter;
    int3 param;
    float3 param_1;
    float param_2;
    for (int i = 0; i < _748_maxIterationCount; i++)
    {
        if (rayDistance > maxRayDistance)
        {
            break;
        }
        float3 position = (rayDirection * rayDistance) + rayOrigin;
        float height = length(position) - _748_bottomRadius;
        float mipLevel = log2(max(1.0f, rayStartTexelsPerPixel + (rayDistance * 9.9999997473787516355514526367188e-06f)));
        if (insideLayerIntervals(height))
        {
            stepSize *= _748_perspectiveStepScale;
            rayDistance += lerp(stepSize, _748_maxStepSize, min(1.0f, mipLevel));
            continue;
        }
        float2 uv = getGlobeUv(position);
        WeatherSample weather = sampleWeather(uv, height, mipLevel);
        float4 _3028 = _748_minDensity.xxxx;
        if (!any(bool4(weather.density.x > _3028.x, weather.density.y > _3028.y, weather.density.z > _3028.z, weather.density.w > _3028.w)))
        {
            stepSize *= _748_perspectiveStepScale;
            rayDistance += lerp(stepSize, _748_maxStepSize, min(1.0f, mipLevel));
            continue;
        }
        MediaSample media = sampleMedia(weather, position, uv, mipLevel, jitter, param);
        if (media.extinction > _748_minExtinction)
        {
            float3 _3069 = getCloudsSunSkyIrradiance(position, height, param_1);
            float3 skyIrradiance = param_1;
            float3 sunIrradiance = _3069;
            float3 surfaceNormal = normalize(position);
            float sunRayDistance = 0.0f;
            float _3084 = marchOpticalDepth(position, _748_sunDirection, _748_maxIterationCountToSun, mipLevel, jitter, param_2);
            sunRayDistance = param_2;
            float opticalDepth = _3084;
            if (height < _748_shadowTopHeight)
            {
                opticalDepth += sampleShadowOpticalDepth(position, sunRayDistance, _748_maxShadowFilterRadius * remapClamped(dot(_748_sunDirection, surfaceNormal), 0.100000001490116119384765625f, 0.0f), jitter);
            }
            float3 radiance = sunIrradiance * approximateMultipleScattering(opticalDepth, cosTheta);
            if ((height < _748_shadowTopHeight) && (mipLevel < 0.5f))
            {
                float3 groundRadiance = approximateRadianceFromGround(position, surfaceNormal, height, mipLevel, jitter);
                radiance += ((groundRadiance * 0.079577468335628509521484375f) * _748_groundBounceScale);
            }
            // Reuse the light march to separate exposed crowns from shaded cloud bases.
            float level = dot(weather.heightFraction, media.weight);
            float skyAccess = rcp(1.0f + 0.22f * max(0.0f, opticalDepth));
            float skyGradient = (0.42f + 0.78f * level) * (0.81f + 0.36f * skyAccess);
            radiance += (((skyIrradiance * 0.079577468335628509521484375f) * skyGradient) * _748_skyLightScale);
            radiance *= media.scattering;
            // Keep forward-scattered light in the translucent rim.
            float powder = _748_powderScale * (1.0f - 0.40f * saturate(cosTheta));
            radiance *= 1.0f - powder * exp(-media.extinction * _748_powderExponent);
            float transmittance = exp((-media.extinction) * stepSize);
)HLSL"
R"HLSL(            float clampedExtinction = max(media.extinction, 1.0000000116860974230803549289703e-07f);
            float3 scatteringIntegral = (radiance - (radiance * transmittance)) / clampedExtinction.xxx;
            radianceIntegral += (scatteringIntegral * transmittanceIntegral);
            transmittanceIntegral *= transmittance;
            weightedDistanceSum += (rayDistance * transmittanceIntegral);
            transmittanceSum += transmittanceIntegral;
        }
        if (transmittanceIntegral <= _748_minTransmittance)
        {
            break;
        }
        stepSize *= _748_perspectiveStepScale;
        rayDistance += stepSize;
    }
    float _3227;
    if (transmittanceSum > 0.0f)
    {
        _3227 = weightedDistanceSum / transmittanceSum;
    }
    else
    {
        _3227 = -1.0f;
    }
    frontDepth = _3227;
    return float4(radianceIntegral, remapClamped(transmittanceIntegral, 1.0f, _748_minTransmittance));
}

AtmosphereParameters get_ATMOSPHERE()
{
    AtmosphereParameters value;
    value.solar_irradiance = _748_fixed_ATMOSPHERE_solar_irradiance;
    value.sun_angular_radius = _748_fixed_ATMOSPHERE_sun_angular_radius;
    value.bottom_radius = _748_fixed_ATMOSPHERE_bottom_radius;
    value.top_radius = _748_fixed_ATMOSPHERE_top_radius;
    value.rayleigh_density.layers[0].width = _748_fixed_ATMOSPHERE_rayleigh_density_layers_0_width;
    value.rayleigh_density.layers[0].exp_term = _748_fixed_ATMOSPHERE_rayleigh_density_layers_0_exp_term;
    value.rayleigh_density.layers[0].exp_scale = _748_fixed_ATMOSPHERE_rayleigh_density_layers_0_exp_scale;
    value.rayleigh_density.layers[0].linear_term = _748_fixed_ATMOSPHERE_rayleigh_density_layers_0_linear_term;
    value.rayleigh_density.layers[0].constant_term = _748_fixed_ATMOSPHERE_rayleigh_density_layers_0_constant_term;
    value.rayleigh_density.layers[1].width = _748_fixed_ATMOSPHERE_rayleigh_density_layers_1_width;
    value.rayleigh_density.layers[1].exp_term = _748_fixed_ATMOSPHERE_rayleigh_density_layers_1_exp_term;
    value.rayleigh_density.layers[1].exp_scale = _748_fixed_ATMOSPHERE_rayleigh_density_layers_1_exp_scale;
    value.rayleigh_density.layers[1].linear_term = _748_fixed_ATMOSPHERE_rayleigh_density_layers_1_linear_term;
    value.rayleigh_density.layers[1].constant_term = _748_fixed_ATMOSPHERE_rayleigh_density_layers_1_constant_term;
    value.rayleigh_scattering = _748_fixed_ATMOSPHERE_rayleigh_scattering;
    value.mie_density.layers[0].width = _748_fixed_ATMOSPHERE_mie_density_layers_0_width;
    value.mie_density.layers[0].exp_term = _748_fixed_ATMOSPHERE_mie_density_layers_0_exp_term;
    value.mie_density.layers[0].exp_scale = _748_fixed_ATMOSPHERE_mie_density_layers_0_exp_scale;
    value.mie_density.layers[0].linear_term = _748_fixed_ATMOSPHERE_mie_density_layers_0_linear_term;
    value.mie_density.layers[0].constant_term = _748_fixed_ATMOSPHERE_mie_density_layers_0_constant_term;
    value.mie_density.layers[1].width = _748_fixed_ATMOSPHERE_mie_density_layers_1_width;
    value.mie_density.layers[1].exp_term = _748_fixed_ATMOSPHERE_mie_density_layers_1_exp_term;
    value.mie_density.layers[1].exp_scale = _748_fixed_ATMOSPHERE_mie_density_layers_1_exp_scale;
    value.mie_density.layers[1].linear_term = _748_fixed_ATMOSPHERE_mie_density_layers_1_linear_term;
    value.mie_density.layers[1].constant_term = _748_fixed_ATMOSPHERE_mie_density_layers_1_constant_term;
    value.mie_scattering = _748_fixed_ATMOSPHERE_mie_scattering;
    value.mie_extinction = _748_fixed_ATMOSPHERE_mie_extinction;
    value.mie_phase_function_g = _748_fixed_ATMOSPHERE_mie_phase_function_g;
    value.absorption_density.layers[0].width = _748_fixed_ATMOSPHERE_absorption_density_layers_0_width;
    value.absorption_density.layers[0].exp_term = _748_fixed_ATMOSPHERE_absorption_density_layers_0_exp_term;
    value.absorption_density.layers[0].exp_scale = _748_fixed_ATMOSPHERE_absorption_density_layers_0_exp_scale;
    value.absorption_density.layers[0].linear_term = _748_fixed_ATMOSPHERE_absorption_density_layers_0_linear_term;
    value.absorption_density.layers[0].constant_term = _748_fixed_ATMOSPHERE_absorption_density_layers_0_constant_term;
    value.absorption_density.layers[1].width = _748_fixed_ATMOSPHERE_absorption_density_layers_1_width;
    value.absorption_density.layers[1].exp_term = _748_fixed_ATMOSPHERE_absorption_density_layers_1_exp_term;
    value.absorption_density.layers[1].exp_scale = _748_fixed_ATMOSPHERE_absorption_density_layers_1_exp_scale;
    value.absorption_density.layers[1].linear_term = _748_fixed_ATMOSPHERE_absorption_density_layers_1_linear_term;
    value.absorption_density.layers[1].constant_term = _748_fixed_ATMOSPHERE_absorption_density_layers_1_constant_term;
    value.absorption_extinction = _748_fixed_ATMOSPHERE_absorption_extinction;
    value.ground_albedo = _748_fixed_ATMOSPHERE_ground_albedo;
    value.mu_s_min = _748_fixed_ATMOSPHERE_mu_s_min;
    return value;
}

float3 ClosestPointOnRay(float3 camera, float3 _point)
{
    float3 ray = _point - camera;
    float t = clamp((-dot(camera, ray)) / dot(ray, ray), 0.0f, 1.0f);
    return camera + (ray * t);
}

float2 RaySphereIntersections(float3 camera, float3 direction, float radius)
{
    float b = 2.0f * dot(direction, camera);
    float c = dot(camera, camera) - (radius * radius);
    float discriminant = (b * b) - (4.0f * c);
    float Q = sqrt(discriminant);
    return float2((-b) - Q, (-b) + Q) * 0.5f;
}

bool ClipAtBottomAtmosphere(AtmosphereParameters atmosphere, float3 view_ray, inout float3 camera, inout float3 _point)
{
    float bottom_radius = atmosphere.bottom_radius + 0.0f;
    float r_camera = length(camera);
    float r_point = length(_point);
    bool camera_below = r_camera < bottom_radius;
    bool point_below = r_point < bottom_radius;
    float2 t = RaySphereIntersections(camera, view_ray, bottom_radius);
    float _1462;
    if (camera_below)
    {
        _1462 = t.y;
    }
    else
    {
        _1462 = t.x;
    }
    float3 intersection = camera + (view_ray * _1462);
    bool3 _1477 = camera_below.xxx;
    camera = float3(_1477.x ? intersection.x : camera.x, _1477.y ? intersection.y : camera.y, _1477.z ? intersection.z : camera.z);
    bool3 _1482 = point_below.xxx;
    _point = float3(_1482.x ? intersection.x : _point.x, _1482.y ? intersection.y : _point.y, _1482.z ? intersection.z : _point.z);
    return camera_below && point_below;
}

float SafeSqrt(float a)
{
    return sqrt(max(a, 0.0f));
}

bool RayIntersectsGround(AtmosphereParameters atmosphere, float r, float mu)
{
    bool _948 = mu < 0.0f;
    bool _960;
    if (_948)
    {
        _960 = (((r * r) * ((mu * mu) - 1.0f)) + (atmosphere.bottom_radius * atmosphere.bottom_radius)) >= 0.0f;
    }
    else
    {
        _960 = _948;
    }
    return _960;
}

float ClampRadius(AtmosphereParameters atmosphere, float r)
{
    return clamp(r, atmosphere.bottom_radius, atmosphere.top_radius);
}

float ClampCosine(float mu)
{
    return clamp(mu, -1.0f, 1.0f);
}

float ClampDistance(float d)
{
    return max(d, 0.0f);
}

float DistanceToTopAtmosphereBoundary(AtmosphereParameters atmosphere, float r, float mu)
{
    float discriminant = ((r * r) * ((mu * mu) - 1.0f)) + (atmosphere.top_radius * atmosphere.top_radius);
    return ClampDistance(((-r) * mu) + SafeSqrt(discriminant));
}

float GetTextureCoordFromUnitRange(float x, int texture_size)
{
    return (0.5f / float(texture_size)) + (x * (1.0f - (1.0f / float(texture_size))));
}

float2 GetTransmittanceTextureUvFromRMu(AtmosphereParameters atmosphere, float r, float mu)
{
    float H = sqrt((atmosphere.top_radius * atmosphere.top_radius) - (atmosphere.bottom_radius * atmosphere.bottom_radius));
    float rho = SafeSqrt((r * r) - (atmosphere.bottom_radius * atmosphere.bottom_radius));
    float d = DistanceToTopAtmosphereBoundary(atmosphere, r, mu);
    float d_min = atmosphere.top_radius - r;
    float d_max = rho + H;
    float x_mu = (d - d_min) / (d_max - d_min);
    float x_r = rho / H;
    int arg = 256;
    int arg_1 = 64;
    return float2(GetTextureCoordFromUnitRange(x_mu, arg), GetTextureCoordFromUnitRange(x_r, arg_1));
}

float3 GetTransmittanceToTopAtmosphereBoundary(AtmosphereParameters atmosphere, Texture2D<float4> transmittance_texture_1, SamplerState _transmittance_texture_1_sampler, float r, float mu)
{
    float2 uv = GetTransmittanceTextureUvFromRMu(atmosphere, r, mu);
    return float3(transmittance_texture_1.SampleLevel(_transmittance_texture_1_sampler, uv, 0).xyz);
}

float3 GetTransmittance(AtmosphereParameters atmosphere, Texture2D<float4> transmittance_texture_1, SamplerState _transmittance_texture_1_sampler, float r, float mu, float d, bool ray_r_mu_intersects_ground)
{
    float r_d = ClampRadius(atmosphere, sqrt(((d * d) + (((2.0f * r) * mu) * d)) + (r * r)));
    float mu_d = ClampCosine(((r * mu) + d) / r_d);
    if (ray_r_mu_intersects_ground)
    {
        return min(GetTransmittanceToTopAtmosphereBoundary(atmosphere, transmittance_texture_1, _transmittance_texture_1_sampler, r_d, -mu_d) / GetTransmittanceToTopAtmosphereBoundary(atmosphere, transmittance_texture_1, _transmittance_texture_1_sampler, r, -mu), 1.0f.xxx);
    }
    else
    {
        return min(GetTransmittanceToTopAtmosphereBoundary(atmosphere, transmittance_texture_1, _transmittance_texture_1_sampler, r, mu) / GetTransmittanceToTopAtmosphereBoundary(atmosphere, transmittance_texture_1, _transmittance_texture_1_sampler, r_d, mu_d), 1.0f.xxx);
    }
}

float4 GetScatteringTextureUvwzFromRMuMuSNu(AtmosphereParameters atmosphere, float r, float mu, float mu_s, float nu, bool ray_r_mu_intersects_ground)
{
    float H = sqrt((atmosphere.top_radius * atmosphere.top_radius) - (atmosphere.bottom_radius * atmosphere.bottom_radius));
    float rho = SafeSqrt((r * r) - (atmosphere.bottom_radius * atmosphere.bottom_radius));
    int arg = 32;
    float u_r = GetTextureCoordFromUnitRange(rho / H, arg);
    float r_mu = r * mu;
    float discriminant = ((r_mu * r_mu) - (r * r)) + (atmosphere.bottom_radius * atmosphere.bottom_radius);
    float u_mu;
    if (ray_r_mu_intersects_ground)
    {
        float d = (-r_mu) - SafeSqrt(discriminant);
        float d_min = r - atmosphere.bottom_radius;
        float d_max = rho;
        float _1152;
        if (d_max == d_min)
        {
            _1152 = 0.0f;
        }
        else
        {
            _1152 = (d - d_min) / (d_max - d_min);
        }
        int arg_1 = 64;
        u_mu = 0.5f - (0.5f * GetTextureCoordFromUnitRange(_1152, arg_1));
    }
    else
    {
        float d_1 = (-r_mu) + SafeSqrt(discriminant + (H * H));
        float d_min_1 = atmosphere.top_radius - r;
        float d_max_1 = rho + H;
        int arg_2 = 64;
        u_mu = 0.5f + (0.5f * GetTextureCoordFromUnitRange((d_1 - d_min_1) / (d_max_1 - d_min_1), arg_2));
    }
    float d_2 = DistanceToTopAtmosphereBoundary(atmosphere, atmosphere.bottom_radius, mu_s);
    float d_min_2 = atmosphere.top_radius - atmosphere.bottom_radius;
    float d_max_2 = H;
    float a = (d_2 - d_min_2) / (d_max_2 - d_min_2);
    float D = DistanceToTopAtmosphereBoundary(atmosphere, atmosphere.bottom_radius, atmosphere.mu_s_min);
    float A = (D - d_min_2) / (d_max_2 - d_min_2);
    int arg_3 = 32;
    float u_mu_s = GetTextureCoordFromUnitRange(max(1.0f - (a / A), 0.0f) / (1.0f + a), arg_3);
    float u_nu = (nu + 1.0f) / 2.0f;
    return float4(u_nu, u_mu_s, u_mu, u_r);
}

float3 GetExtrapolatedSingleMieScattering(AtmosphereParameters atmosphere, float4 scattering)
{
    if (scattering.x < 9.9999997473787516355514526367188e-06f)
    {
        return 0.0f.xxx;
    }
    return (((scattering.xyz * scattering.w) / scattering.x.xxx) * (atmosphere.rayleigh_scattering.x / atmosphere.mie_scattering.x)) * (atmosphere.mie_scattering / atmosphere.rayleigh_scattering);
}

float3 GetCombinedScattering(AtmosphereParameters atmosphere, Texture3D<float4> scattering_texture_1, SamplerState _scattering_texture_1_sampler, Texture3D<float4> single_mie_scattering_texture_1, SamplerState _single_mie_scattering_texture_1_sampler, float r, float mu, float mu_s, float nu, bool ray_r_mu_intersects_ground, out float3 single_mie_scattering)
{
)HLSL"
R"HLSL(    float4 uvwz = GetScatteringTextureUvwzFromRMuMuSNu(atmosphere, r, mu, mu_s, nu, ray_r_mu_intersects_ground);
    float tex_coord_x = uvwz.x * 7.0f;
    float tex_x = floor(tex_coord_x);
    float lerp = tex_coord_x - tex_x;
    float3 uvw0 = float3((tex_x + uvwz.y) / 8.0f, uvwz.z, uvwz.w);
    float3 uvw1 = float3(((tex_x + 1.0f) + uvwz.y) / 8.0f, uvwz.z, uvwz.w);
    float4 combined_scattering = (scattering_texture_1.SampleLevel(_scattering_texture_1_sampler, uvw0, 0) * (1.0f - lerp)) + (scattering_texture_1.SampleLevel(_scattering_texture_1_sampler, uvw1, 0) * lerp);
    float3 scattering = float3(combined_scattering.xyz);
    single_mie_scattering = GetExtrapolatedSingleMieScattering(atmosphere, combined_scattering);
    return scattering;
}

float3 GetScattering(AtmosphereParameters atmosphere, Texture3D<float4> scattering_texture_1, SamplerState _scattering_texture_1_sampler, float r, float mu, float mu_s, float nu, bool ray_r_mu_intersects_ground)
{
    float4 uvwz = GetScatteringTextureUvwzFromRMuMuSNu(atmosphere, r, mu, mu_s, nu, ray_r_mu_intersects_ground);
    float tex_coord_x = uvwz.x * 7.0f;
    float tex_x = floor(tex_coord_x);
    float lerp = tex_coord_x - tex_x;
    float3 uvw0 = float3((tex_x + uvwz.y) / 8.0f, uvwz.z, uvwz.w);
    float3 uvw1 = float3(((tex_x + 1.0f) + uvwz.y) / 8.0f, uvwz.z, uvwz.w);
    float3 scattering = float3(((scattering_texture_1.SampleLevel(_scattering_texture_1_sampler, uvw0, 0) * (1.0f - lerp)) + (scattering_texture_1.SampleLevel(_scattering_texture_1_sampler, uvw1, 0) * lerp)).xyz);
    return scattering;
}

float RayleighPhaseFunction(float nu)
{
    float k = 0.0596831031143665313720703125f;
    return k * (1.0f + (nu * nu));
}

float MiePhaseFunction(float g, float nu)
{
    float k = (0.119366206228733062744140625f * (1.0f - (g * g))) / (2.0f + (g * g));
    return (k * (1.0f + (nu * nu))) / pow((1.0f + (g * g)) - ((2.0f * g) * nu), 1.5f);
}

float3 GetSkyRadianceToPoint(AtmosphereParameters atmosphere, Texture2D<float4> transmittance_texture_1, SamplerState _transmittance_texture_1_sampler, Texture3D<float4> scattering_texture_1, SamplerState _scattering_texture_1_sampler, Texture3D<float4> single_mie_scattering_texture_1, SamplerState _single_mie_scattering_texture_1_sampler, inout float3 camera, inout float3 _point, float shadow_length, float3 sun_direction, inout float3 transmittance)
{
    if (length(ClosestPointOnRay(camera, _point)) > atmosphere.top_radius)
    {
        transmittance = 1.0f.xxx;
        return 0.0f.xxx;
    }
    float3 view_ray = normalize(_point - camera);
    float3 param = camera;
    float3 param_1 = _point;
    bool _1508 = ClipAtBottomAtmosphere(atmosphere, view_ray, param, param_1);
    camera = param;
    _point = param_1;
    if (_1508)
    {
        transmittance = 1.0f.xxx;
        return 0.0f.xxx;
    }
    float r = length(camera);
    float rmu = dot(camera, view_ray);
    float distance_to_top_atmosphere_boundary = (-rmu) - SafeSqrt(((rmu * rmu) - (r * r)) + (atmosphere.top_radius * atmosphere.top_radius));
    if (distance_to_top_atmosphere_boundary > 0.0f)
    {
        camera += (view_ray * distance_to_top_atmosphere_boundary);
        r = atmosphere.top_radius;
        rmu += distance_to_top_atmosphere_boundary;
    }
    float mu = rmu / r;
    float mu_s = dot(camera, sun_direction) / r;
    float nu = dot(view_ray, sun_direction);
    float d = length(_point - camera);
    bool ray_r_mu_intersects_ground = RayIntersectsGround(atmosphere, r, mu);
    if (!ray_r_mu_intersects_ground)
    {
        float mu_horizon = -SafeSqrt(1.0f - ((atmosphere.bottom_radius * atmosphere.bottom_radius) / (r * r)));
        mu = max(mu, mu_horizon + 0.0040000001899898052215576171875f);
    }
    transmittance = GetTransmittance(atmosphere, transmittance_texture_1, _transmittance_texture_1_sampler, r, mu, d, ray_r_mu_intersects_ground);
    float3 param_2;
    float3 _1604 = GetCombinedScattering(atmosphere, scattering_texture_1, _scattering_texture_1_sampler, single_mie_scattering_texture_1, _single_mie_scattering_texture_1_sampler, r, mu, mu_s, nu, ray_r_mu_intersects_ground, param_2);
    float3 single_mie_scattering = param_2;
    float3 scattering = _1604;
    d = max(d - shadow_length, 0.0f);
    float r_p = ClampRadius(atmosphere, sqrt(((d * d) + (((2.0f * r) * mu) * d)) + (r * r)));
    float mu_p = ((r * mu) + d) / r_p;
    float mu_s_p = ((r * mu_s) + (d * nu)) / r_p;
    float3 param_3;
    float3 _1652 = GetCombinedScattering(atmosphere, scattering_texture_1, _scattering_texture_1_sampler, single_mie_scattering_texture_1, _single_mie_scattering_texture_1_sampler, r_p, mu_p, mu_s_p, nu, ray_r_mu_intersects_ground, param_3);
    float3 single_mie_scattering_p = param_3;
    float3 scattering_p = _1652;
    float3 shadow_transmittance = transmittance;
    if (shadow_length > 0.0f)
    {
        shadow_transmittance = GetTransmittance(atmosphere, transmittance_texture_1, _transmittance_texture_1_sampler, r, mu, d, ray_r_mu_intersects_ground);
    }
    float3 higher_order_scattering = GetScattering(atmosphere, higher_order_scattering_texture, _higher_order_scattering_texture_sampler, r, mu, mu_s, nu, ray_r_mu_intersects_ground);
    float3 single_scattering = scattering - higher_order_scattering;
    float3 higher_order_scattering_p = GetScattering(atmosphere, higher_order_scattering_texture, _higher_order_scattering_texture_sampler, r_p, mu_p, mu_s_p, nu, ray_r_mu_intersects_ground);
    float3 single_scattering_p = scattering_p - higher_order_scattering_p;
    scattering = ((single_scattering - (shadow_transmittance * single_scattering_p)) + higher_order_scattering) - (transmittance * higher_order_scattering_p);
    single_mie_scattering -= (shadow_transmittance * single_mie_scattering_p);
    single_mie_scattering = GetExtrapolatedSingleMieScattering(atmosphere, float4(scattering, single_mie_scattering.x));
    single_mie_scattering *= smoothstep(0.0f, 0.00999999977648258209228515625f, mu_s);
    return (scattering * RayleighPhaseFunction(nu)) + (single_mie_scattering * MiePhaseFunction(atmosphere.mie_phase_function_g, nu));
}

float3 GetSkyLuminanceToPoint(float3 camera, float3 _point, float shadow_length, float3 sun_direction, out float3 transmittance)
{
    float3 param = camera;
    float3 param_1 = _point;
    float3 param_2;
    float3 _1735 = GetSkyRadianceToPoint(get_ATMOSPHERE(), transmittance_texture, _transmittance_texture_sampler, scattering_texture, _scattering_texture_sampler, single_mie_scattering_texture, _single_mie_scattering_texture_sampler, param, param_1, shadow_length, sun_direction, param_2);
    transmittance = param_2;
    return _1735 * _748_SKY_SPECTRAL_RADIANCE_TO_LUMINANCE;
}

void applyAerialPerspective(float3 cameraPosition, float3 frontPosition, float shadowLength, inout float4 color)
{
    float3 param;
    float3 _3402 = GetSkyLuminanceToPoint(cameraPosition * 0.001000000047497451305389404296875f, frontPosition * 0.001000000047497451305389404296875f, shadowLength * 0.001000000047497451305389404296875f, _748_sunDirection, param);
    float3 transmittance = param;
    float3 inscatter = _3402;
    float4 _3404 = color;
    float _3410 = color.w;
    float3 _3412 = (_3404.xyz * transmittance) + (inscatter * _3410);
    color.x = _3412.x;
    color.y = _3412.y;
    color.z = _3412.z;
}

float phaseFunction(float cosTheta)
{
    return phaseFunction(cosTheta, 1.0f);
}

float4 approximateHaze(float3 rayOrigin, float3 rayDirection, float maxRayDistance, float cosTheta, float shadowLength)
{
    float modulation = remapClamped(_748_coverage, 0.20000000298023223876953125f, 0.4000000059604644775390625f);
    if ((_748_cameraHeight * modulation) < 0.0f)
    {
        return 0.0f.xxxx;
    }
    float density = (modulation * _748_hazeDensityScale) * exp((-_748_cameraHeight) * _748_hazeExponent);
    if (density < 1.0000000116860974230803549289703e-07f)
    {
        return 0.0f.xxxx;
    }
    float3 normalAtOrigin = normalize(rayOrigin);
    float3 normalAtHorizon = (rayOrigin - (rayDirection * dot(rayOrigin, rayDirection))) / _748_bottomRadius.xxx;
    float alpha = remapClamped(dot(normalAtOrigin, normalAtHorizon), 0.89999997615814208984375f, 1.0f);
    float3 normal = lerp(normalAtOrigin, normalAtHorizon, alpha.xxx);
    float angle = max(dot(normal, rayDirection), 9.9999997473787516355514526367188e-06f);
    float exponent = angle * _748_hazeExponent;
    float linearTerm = (density / _748_hazeExponent) / angle;
    float expTerm = 1.0f - exp((-maxRayDistance) * exponent);
    float shadowExpTerm = 1.0f - exp((-min(maxRayDistance, shadowLength)) * exponent);
    float opticalDepth = expTerm * linearTerm;
    float shadowOpticalDepth = max((expTerm - shadowExpTerm) * linearTerm, 0.0f);
    float transmittance = clamp(1.0f - exp(-opticalDepth), 0.0f, 1.0f);
    float shadowTransmittance = clamp(1.0f - exp(-shadowOpticalDepth), 0.0f, 1.0f);
    float3 skyIrradiance = vGroundIrradiance.sky;
    float3 sunIrradiance = vGroundIrradiance.sun;
    float3 inscatter = (sunIrradiance * phaseFunction(cosTheta)) * shadowTransmittance;
    inscatter += (((skyIrradiance * 0.079577468335628509521484375f) * _748_skyLightScale) * transmittance);
    inscatter *= (_748_hazeScatteringCoefficient / (_748_hazeAbsorptionCoefficient + _748_hazeScatteringCoefficient));
    return float4(inscatter, transmittance);
}

void frag_main()
{
    float3 cameraPosition = vCameraPosition + _748_altitudeCorrection;
    float3 rayDirection = normalize(vRayDirection);
    float cosTheta = dot(_748_sunDirection, rayDirection);
    IntersectionResult intersections = getIntersections(cameraPosition, rayDirection);
    float2 rayNearFar = getRayNearFar(intersections);
    float2 hazeRayNearFar = getHazeRayNearFar(intersections);
    float param;
    float _3624 = getRayDistanceToScene(rayDirection, param);
    float sceneViewZ = param;
    float rayDistanceToScene = _3624;
    if (rayDistanceToScene > 0.0f)
    {
        rayNearFar.y = min(rayNearFar.y, rayDistanceToScene);
        hazeRayNearFar.y = min(hazeRayNearFar.y, rayDistanceToScene);
    }
    bool intersectsGround = any(bool2(rayNearFar.x < 0.0f.xx.x, rayNearFar.y < 0.0f.xx.y));
    bool intersectsScene = rayNearFar.y < rayNearFar.x;
    float stbn = getSTBN();
    float4 color = 0.0f.xxxx;
    float frontDepth = rayNearFar.y;
    float3 depthVelocity = 0.0f.xxx;
    float shadowLength = 0.0f;
    bool hitClouds = false;
    if ((!intersectsGround) && (!intersectsScene))
    {
        float3 rayOrigin = (rayDirection * rayNearFar.x) + cameraPosition;
        float2 globeUv = getGlobeUv(rayOrigin);
        float mipLevel = getMipLevel(globeUv * _748_localWeatherRepeat) * _748_mipLevelScale;
        mipLevel = lerp(0.0f, mipLevel, min(1.0f, (0.20000000298023223876953125f * _748_cameraHeight) / _748_maxHeight));
        int3 sampleCount = int3(0, 0, 0);
        float param_1;
        int3 param_2;
        float4 _3709 = marchClouds(rayOrigin, rayDirection, rayNearFar, cosTheta, stbn, pow(2.0f, mipLevel), param_1, param_2);
        float marchedFrontDepth = param_1;
        sampleCount = param_2;
        color = _3709;
        hitClouds = marchedFrontDepth >= 0.0f;
        if (hitClouds)
        {
            frontDepth = rayNearFar.x + marchedFrontDepth;
            hazeRayNearFar.y = lerp(hazeRayNearFar.y, min(frontDepth, hazeRayNearFar.y), color.w);
            float3 frontPosition = cameraPosition + (rayDirection * frontDepth);
            float4 param_3 = color;
            applyAerialPerspective(cameraPosition, frontPosition, shadowLength, param_3);
            color = param_3;
            float3 frontPositionWorld = ecefToWorld(frontPosition);
            float4 prevClip = mul(float4(frontPositionWorld, 1.0f), _748_reprojectionMatrix);
            prevClip /= prevClip.w.xxxx;
            float2 prevUv = (prevClip.xy * 0.5f) + 0.5f.xx;
            float2 velocity = vUv - prevUv;
            depthVelocity = float3(frontDepth, velocity);
        }
    }
    if (!hitClouds)
    {
        float _3783;
        if (sceneViewZ < 0.0f)
        {
            _3783 = -sceneViewZ;
        }
        else
        {
            _3783 = _748_cameraFar;
        }
        frontDepth = _3783;
)HLSL"
R"HLSL(        float3 frontView = vViewPosition * frontDepth;
        float4 prevClip_1 = mul(float4(frontView, 1.0f), _748_viewReprojectionMatrix);
        prevClip_1 /= prevClip_1.w.xxxx;
        float2 prevUv_1 = (prevClip_1.xy * 0.5f) + 0.5f.xx;
        float2 velocity_1 = vUv - prevUv_1;
        depthVelocity = float3(frontDepth, velocity_1);
    }
    float4 haze = approximateHaze((rayDirection * _748_cameraNear) + cameraPosition, rayDirection, hazeRayNearFar.y - hazeRayNearFar.x, cosTheta, shadowLength);
    float4 _3843 = color;
    float3 _3850 = lerp(_3843.xyz, haze.xyz, haze.w.xxx);
    color.x = _3850.x;
    color.y = _3850.y;
    color.z = _3850.z;
    color.w = (color.w * (1.0f - haze.w)) + haze.w;
    outputColor = color;
    outputDepthVelocity = depthVelocity;
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    gl_FragCoord = stage_input.gl_FragCoord;
    gl_FragCoord.w = 1.0 / gl_FragCoord.w;
    vGroundIrradiance = stage_input.vGroundIrradiance;
    vCloudsIrradiance = stage_input.vCloudsIrradiance;
    vUv = stage_input.vUv;
    vCameraDirection = stage_input.vCameraDirection;
    vCameraPosition = stage_input.vCameraPosition;
    vRayDirection = stage_input.vRayDirection;
    vViewPosition = stage_input.vViewPosition;
    frag_main();
    SPIRV_Cross_Output stage_output;
    stage_output.outputColor = outputColor;
    stage_output.outputDepthVelocity = outputDepthVelocity;
    return stage_output;
}
)HLSL";

inline constexpr const char* kTakramViewResolveVertexHlsl =
R"HLSL(static float4 gl_Position;
static float2 vUv;
static float3 position;

struct SPIRV_Cross_Input
{
    float3 position : TEXCOORD0;
};

struct SPIRV_Cross_Output
{
    float2 vUv : TEXCOORD0;
    float4 gl_Position : SV_Position;
};

void vert_main()
{
    vUv = (position.xy * 0.5f) + 0.5f.xx;
    gl_Position = float4(position.xy, 1.0f, 1.0f);
    gl_Position.y = -gl_Position.y;
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    position = stage_input.position;
    vert_main();
    SPIRV_Cross_Output stage_output;
    stage_output.gl_Position = gl_Position;
    stage_output.vUv = vUv;
    return stage_output;
}
)HLSL";

inline constexpr const char* kTakramViewResolvePixelHlsl =
R"HLSL(static const int2 _439[4] = { int2(1, 0), int2(0, -1), int2(0, 1), int2(-1, 0) };
static const int2 _442[9] = { int2(-1, -1), int2(-1, 0), int2(-1, 1), int2(0, -1), int2(0, 0), int2(0, 1), int2(1, -1), int2(1, 0), int2(1, 1) };

cbuffer CloudCB : register(b0, space0)
{
    float2 _367_texelSize : packoffset(c0);
    int _367_frame : packoffset(c0.z);
    float _367_varianceGamma : packoffset(c0.w);
    float _367_temporalAlpha : packoffset(c1);
    float2 _367_jitterOffset : packoffset(c1.y);
};

Texture2D<float4> depthVelocityBuffer : register(t2, space0);
SamplerState _depthVelocityBuffer_sampler : register(s2, space0);
Texture2D<float4> colorBuffer : register(t1, space0);
SamplerState _colorBuffer_sampler : register(s1, space0);
Texture2D<float4> colorHistoryBuffer : register(t3, space0);
SamplerState _colorHistoryBuffer_sampler : register(s3, space0);

static float4 gl_FragCoord;
static float2 vUv;
static float4 outputColor;

struct SPIRV_Cross_Input
{
    float2 vUv : TEXCOORD0;
    float4 gl_FragCoord : SV_Position;
};

struct SPIRV_Cross_Output
{
    float4 outputColor : SV_Target0;
};

float4 getClosestFragment(int2 coord)
{
    float4 result = float4(10000000.0f, 0.0f, 0.0f, 0.0f);
    float4 neighbor = depthVelocityBuffer.Load(int3(coord, 0), int2(-1, -1));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = depthVelocityBuffer.Load(int3(coord, 0), int2(-1, 0));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = depthVelocityBuffer.Load(int3(coord, 0), int2(-1, 1));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = depthVelocityBuffer.Load(int3(coord, 0), int2(0, -1));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = depthVelocityBuffer.Load(int3(coord, 0), int2(0, 0));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = depthVelocityBuffer.Load(int3(coord, 0), int2(0, 1));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = depthVelocityBuffer.Load(int3(coord, 0), int2(1, -1));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = depthVelocityBuffer.Load(int3(coord, 0), int2(1, 0));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    neighbor = depthVelocityBuffer.Load(int3(coord, 0), int2(1, 1));
    if (neighbor.x < result.x)
    {
        result = neighbor;
    }
    return result;
}

float4 clipAABB(float4 current, float4 history, float4 minColor, float4 maxColor)
{
    // Clip premultiplied radiance and opacity together. A twilight bank can
    // move against dark sky without appreciably changing the RGB bounds.
    float4 extent = (maxColor - minColor) * 0.5f + float4(1e-6f, 1e-6f, 1e-6f, 0.003f);
    float4 delta = history - current;
    float4 unit = abs(delta) / extent;
    float maximum = max(max(unit.x, unit.y), max(unit.z, unit.w));
    return current + delta / max(1.0f, maximum);
}

float4 varianceClipping(Texture2D<float4> inputBuffer, SamplerState _inputBuffer_sampler, float2 coord, float4 current, float4 history, float gamma)
{
    float4 moment1 = current;
    float4 moment2 = current * current;
    float4 neighbor = inputBuffer.SampleLevel(_inputBuffer_sampler, coord, 0, int2(1, 0));
    moment1 += neighbor;
    moment2 += (neighbor * neighbor);
    neighbor = inputBuffer.SampleLevel(_inputBuffer_sampler, coord, 0, int2(0, -1));
    moment1 += neighbor;
    moment2 += (neighbor * neighbor);
    neighbor = inputBuffer.SampleLevel(_inputBuffer_sampler, coord, 0, int2(0, 1));
    moment1 += neighbor;
    moment2 += (neighbor * neighbor);
    neighbor = inputBuffer.SampleLevel(_inputBuffer_sampler, coord, 0, int2(-1, 0));
    moment1 += neighbor;
    moment2 += (neighbor * neighbor);
    float4 mean = moment1 / 5.0f.xxxx;
    float4 varianceGamma = sqrt(max((moment2 / 5.0f.xxxx) - (mean * mean), 0.0f.xxxx)) * gamma;
    float4 minColor = mean - varianceGamma;
    float4 maxColor = mean + varianceGamma;
    return clipAABB(clamp(mean, minColor, maxColor), history, minColor, maxColor);
}

void temporalUpscale(int2 coord, int2 lowResCoord, bool currentFrame, out float4 outputColor_1, float outputShadowLength)
{
    // Each ray represents a jittered point, not a constant 3x3 tile. Centre
    // the reconstruction and variance taps on that same subpixel footprint.
    uint lowWidth, lowHeight;
    colorBuffer.GetDimensions(lowWidth, lowHeight);
    float2 rayUv = (float2(coord) + 0.5f - _367_jitterOffset) / (3.0f * float2(lowWidth, lowHeight));
    float4 currentColor = colorBuffer.SampleLevel(_colorBuffer_sampler, rayUv, 0);
    if (_367_frame <= 1)
    {
        outputColor_1 = currentColor;
        return;
    }
    float4 depthVelocity = currentFrame ? depthVelocityBuffer.Load(int3(lowResCoord, 0)) : getClosestFragment(lowResCoord);
    float2 velocity = depthVelocity.yz;
    float2 prevUv = vUv - velocity;
    bool _330 = prevUv.x < 0.0f;
    bool _337;
    if (!_330)
    {
        _337 = prevUv.x > 1.0f;
    }
    else
    {
        _337 = _330;
    }
    bool _344;
    if (!_337)
    {
        _344 = prevUv.y < 0.0f;
    }
    else
    {
        _344 = _337;
    }
    bool _351;
    if (!_344)
    {
        _351 = prevUv.y > 1.0f;
    }
    else
    {
        _351 = _344;
    }
    if (_351)
    {
        outputColor_1 = currentColor;
        return;
    }
    float4 historyColor = colorHistoryBuffer.SampleLevel(_colorHistoryBuffer_sampler, prevUv, 0);
    float4 clippedColor = varianceClipping(colorBuffer, _colorBuffer_sampler, rayUv, currentColor, historyColor, _367_varianceGamma);
    // Do not overwrite one pixel in nine with a single noisy ray. Retain
    // more of a new exact sample than its interpolated neighbours.
    float change = smoothstep(0.15f, 0.65f, abs(currentColor.a - historyColor.a));
    float blend = lerp(currentFrame ? 0.38f : 0.115f, 0.72f, change);
    outputColor_1 = lerp(clippedColor, currentColor, blend);
}

void frag_main()
{
    int2 coord = int2(gl_FragCoord.xy);
    // Match the 3x3 footprint and the active tracing offset supplied by TakramCloudView.
    int2 lowResCoord = coord / 3;
    int2 phase = int2(_367_jitterOffset + 1.0f);
    bool currentFrame = all(coord - lowResCoord * 3 == phase);
    float4 param;
    float param_1;
    temporalUpscale(coord, lowResCoord, currentFrame, param, param_1);
    outputColor = param;
    float outputShadowLength = param_1;
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    gl_FragCoord = stage_input.gl_FragCoord;
    gl_FragCoord.w = 1.0 / gl_FragCoord.w;
    vUv = stage_input.vUv;
    frag_main();
    SPIRV_Cross_Output stage_output;
    stage_output.outputColor = outputColor;
    return stage_output;
}
)HLSL";

inline constexpr const char* kTakramViewAerialVertexHlsl =
R"HLSL(cbuffer CloudCB : register(b0, space0)
{
    row_major float4x4 _26_modelMatrix : packoffset(c0);
    row_major float4x4 _26_modelViewMatrix : packoffset(c4);
    row_major float4x4 _26_projectionMatrix : packoffset(c8);
    row_major float4x4 _26_viewMatrix : packoffset(c12);
    row_major float3x3 _26_normalMatrix : packoffset(c16);
    float3 _26_cameraPosition : packoffset(c19);
    uint _26_isOrthographic : packoffset(c19.w);
    float2 _26_resolution : packoffset(c20);
    float2 _26_texelSize : packoffset(c20.z);
    float _26_cameraNear : packoffset(c21);
    float _26_cameraFar : packoffset(c21.y);
    float _26_aspect : packoffset(c21.z);
    float _26_time : packoffset(c21.w);
    row_major float4x4 _26_e1InverseViewMatrix : packoffset(c22);
    row_major float4x4 _26_e1InverseProjectionMatrix : packoffset(c26);
    float3 _26_e1CameraPosition : packoffset(c30);
    row_major float4x4 _26_e1WorldToECEFMatrix : packoffset(c31);
    float3 _26_e1AltitudeCorrection : packoffset(c35);
    float _26_e1GeometricErrorCorrectionAmount : packoffset(c35.w);
    float3 _26_e1EllipsoidRadii : packoffset(c36);
};


static float4 gl_Position;
static float3 position;
static float3 e1VCameraPosition;
static float3 e1VRayDirection;
static float3 e1VGeometryAltitudeCorrection;
static float3 e1VEllipsoidRadiiSquared;
static float2 vUv;
static float3 normal;
static float2 uv;

struct SPIRV_Cross_Input
{
    float3 position : TEXCOORD0;
    float3 normal : TEXCOORD1;
    float2 uv : TEXCOORD2;
};

struct SPIRV_Cross_Output
{
    float2 vUv : TEXCOORD0;
    float3 e1VCameraPosition : TEXCOORD1;
    float3 e1VRayDirection : TEXCOORD2;
    float3 e1VGeometryAltitudeCorrection : TEXCOORD3;
    float3 e1VEllipsoidRadiiSquared : TEXCOORD4;
    float4 gl_Position : SV_Position;
};

void e1GetCameraRay(out float3 origin, out float3 direction)
{
    bool isPerspective = _26_e1InverseProjectionMatrix[2].w != 0.0f;
    if (isPerspective)
    {
        float4 viewPosition = mul(float4(position, 1.0f), _26_e1InverseProjectionMatrix);
        float4 worldDirection = mul(float4(viewPosition.xyz, 0.0f), _26_e1InverseViewMatrix);
        origin = _26_e1CameraPosition;
        direction = worldDirection.xyz;
    }
    else
    {
        float4 nearPoint = mul(float4(position.xy, -1.0f, 1.0f), _26_e1InverseProjectionMatrix);
        float4 farPoint = mul(float4(position.xy, -0.89999997615814208984375f, 1.0f), _26_e1InverseProjectionMatrix);
        nearPoint /= nearPoint.w.xxxx;
        farPoint /= farPoint.w.xxxx;
        float4 worldDirection_1 = mul(float4(farPoint.xyz - nearPoint.xyz, 0.0f), _26_e1InverseViewMatrix);
        float4 worldOrigin = mul(nearPoint, _26_e1InverseViewMatrix);
        direction = worldDirection_1.xyz;
        origin = worldOrigin.xyz;
    }
}

void e1MainSupport()
{
    float3 param;
    float3 param_1;
    e1GetCameraRay(param, param_1);
    float3 origin = param;
    float3 direction = param_1;
    float3 cameraPositionECEF = mul(float4(origin, 1.0f), _26_e1WorldToECEFMatrix).xyz;
    e1VCameraPosition = (cameraPositionECEF + _26_e1AltitudeCorrection) * 0.001000000047497451305389404296875f;
    e1VRayDirection = mul(float4(direction, 0.0f), _26_e1WorldToECEFMatrix).xyz;
    e1VGeometryAltitudeCorrection = _26_e1AltitudeCorrection * 0.001000000047497451305389404296875f;
    e1VGeometryAltitudeCorrection *= (1.0f - _26_e1GeometricErrorCorrectionAmount);
    float3 radii = _26_e1EllipsoidRadii * 0.001000000047497451305389404296875f;
    e1VEllipsoidRadiiSquared = radii * radii;
}

void vert_main()
{
    vUv = (position.xy * 0.5f) + 0.5f.xx;
    e1MainSupport();
    gl_Position = float4(position.xy, 1.0f, 1.0f);
    gl_Position.y = -gl_Position.y;
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    position = stage_input.position;
    normal = stage_input.normal;
    uv = stage_input.uv;
    vert_main();
    SPIRV_Cross_Output stage_output;
    stage_output.gl_Position = gl_Position;
    stage_output.e1VCameraPosition = e1VCameraPosition;
    stage_output.e1VRayDirection = e1VRayDirection;
    stage_output.e1VGeometryAltitudeCorrection = e1VGeometryAltitudeCorrection;
    stage_output.e1VEllipsoidRadiiSquared = e1VEllipsoidRadiiSquared;
    stage_output.vUv = vUv;
    return stage_output;
}
)HLSL";

inline constexpr const char* kTakramViewAerialPixelHlsl =
R"HLSL(struct DensityProfileLayer
{
    float width;
    float exp_term;
    float exp_scale;
    float linear_term;
    float constant_term;
};

struct DensityProfile
{
    DensityProfileLayer layers[2];
};

struct AtmosphereParameters
{
    float3 solar_irradiance;
    float sun_angular_radius;
    float bottom_radius;
    float top_radius;
    DensityProfile rayleigh_density;
    float3 rayleigh_scattering;
    DensityProfile mie_density;
    float3 mie_scattering;
    float3 mie_extinction;
    float mie_phase_function_g;
    DensityProfile absorption_density;
    float3 absorption_extinction;
    float3 ground_albedo;
    float mu_s_min;
};

cbuffer CloudCB : register(b0, space0)
{
    row_major float4x4 _281_viewMatrix : packoffset(c0);
    float3 _281_cameraPosition : packoffset(c4);
    uint _281_isOrthographic : packoffset(c4.w);
    float2 _281_resolution : packoffset(c5);
    float2 _281_texelSize : packoffset(c5.z);
    float _281_cameraNear : packoffset(c6);
    float _281_cameraFar : packoffset(c6.y);
    float _281_aspect : packoffset(c6.z);
    float _281_time : packoffset(c6.w);
    float _281_e0BlendOpacity : packoffset(c7);
    float _281_e1BlendOpacity : packoffset(c7.y);
    float3 _281_fixed_e1ATMOSPHERE_solar_irradiance : packoffset(c8);
    float _281_fixed_e1ATMOSPHERE_sun_angular_radius : packoffset(c8.w);
    float _281_fixed_e1ATMOSPHERE_bottom_radius : packoffset(c9);
    float _281_fixed_e1ATMOSPHERE_top_radius : packoffset(c9.y);
    float _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_0_width : packoffset(c9.z);
    float _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_0_exp_term : packoffset(c9.w);
    float _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_0_exp_scale : packoffset(c10);
    float _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_0_linear_term : packoffset(c10.y);
    float _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_0_constant_term : packoffset(c10.z);
    float _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_1_width : packoffset(c10.w);
    float _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_1_exp_term : packoffset(c11);
    float _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_1_exp_scale : packoffset(c11.y);
    float _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_1_linear_term : packoffset(c11.z);
    float _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_1_constant_term : packoffset(c11.w);
    float3 _281_fixed_e1ATMOSPHERE_rayleigh_scattering : packoffset(c12);
    float _281_fixed_e1ATMOSPHERE_mie_density_layers_0_width : packoffset(c12.w);
    float _281_fixed_e1ATMOSPHERE_mie_density_layers_0_exp_term : packoffset(c13);
    float _281_fixed_e1ATMOSPHERE_mie_density_layers_0_exp_scale : packoffset(c13.y);
    float _281_fixed_e1ATMOSPHERE_mie_density_layers_0_linear_term : packoffset(c13.z);
    float _281_fixed_e1ATMOSPHERE_mie_density_layers_0_constant_term : packoffset(c13.w);
    float _281_fixed_e1ATMOSPHERE_mie_density_layers_1_width : packoffset(c14);
    float _281_fixed_e1ATMOSPHERE_mie_density_layers_1_exp_term : packoffset(c14.y);
    float _281_fixed_e1ATMOSPHERE_mie_density_layers_1_exp_scale : packoffset(c14.z);
    float _281_fixed_e1ATMOSPHERE_mie_density_layers_1_linear_term : packoffset(c14.w);
    float _281_fixed_e1ATMOSPHERE_mie_density_layers_1_constant_term : packoffset(c15);
    float3 _281_fixed_e1ATMOSPHERE_mie_scattering : packoffset(c15.y);
    float3 _281_fixed_e1ATMOSPHERE_mie_extinction : packoffset(c16);
    float _281_fixed_e1ATMOSPHERE_mie_phase_function_g : packoffset(c16.w);
    float _281_fixed_e1ATMOSPHERE_absorption_density_layers_0_width : packoffset(c17);
    float _281_fixed_e1ATMOSPHERE_absorption_density_layers_0_exp_term : packoffset(c17.y);
    float _281_fixed_e1ATMOSPHERE_absorption_density_layers_0_exp_scale : packoffset(c17.z);
    float _281_fixed_e1ATMOSPHERE_absorption_density_layers_0_linear_term : packoffset(c17.w);
    float _281_fixed_e1ATMOSPHERE_absorption_density_layers_0_constant_term : packoffset(c18);
    float _281_fixed_e1ATMOSPHERE_absorption_density_layers_1_width : packoffset(c18.y);
    float _281_fixed_e1ATMOSPHERE_absorption_density_layers_1_exp_term : packoffset(c18.z);
    float _281_fixed_e1ATMOSPHERE_absorption_density_layers_1_exp_scale : packoffset(c18.w);
    float _281_fixed_e1ATMOSPHERE_absorption_density_layers_1_linear_term : packoffset(c19);
    float _281_fixed_e1ATMOSPHERE_absorption_density_layers_1_constant_term : packoffset(c19.y);
    float3 _281_fixed_e1ATMOSPHERE_absorption_extinction : packoffset(c20);
    float3 _281_fixed_e1ATMOSPHERE_ground_albedo : packoffset(c21);
    float _281_fixed_e1ATMOSPHERE_mu_s_min : packoffset(c21.w);
    float3 _281_e1SUN_SPECTRAL_RADIANCE_TO_LUMINANCE : packoffset(c22);
    float3 _281_e1SKY_SPECTRAL_RADIANCE_TO_LUMINANCE : packoffset(c23);
    row_major float4x4 _281_e1ProjectionMatrix : packoffset(c24);
    row_major float4x4 _281_e1ViewMatrix : packoffset(c28);
    row_major float4x4 _281_e1InverseProjectionMatrix : packoffset(c32);
    row_major float4x4 _281_e1InverseViewMatrix : packoffset(c36);
    float _281_e1BottomRadius : packoffset(c40);
    row_major float4x4 _281_e1WorldToECEFMatrix : packoffset(c41);
    float _281_e1GeometricErrorCorrectionAmount : packoffset(c45);
    float3 _281_e1SunDirection : packoffset(c45.y);
    float _281_e1CosSunAngularRadius : packoffset(c46);
    float3 _281_e1MoonDirection : packoffset(c46.y);
    float _281_e1MoonAngularRadius : packoffset(c47);
    float _281_e1LunarRadianceScale : packoffset(c47.y);
    float _281_e1AlbedoScale : packoffset(c47.z);
};

Texture3D<float4> e1Higher_order_scattering_texture : register(t6, space0);
SamplerState _e1Higher_order_scattering_texture_sampler : register(s6, space0);
Texture2D<float4> e1Transmittance_texture : register(t3, space0);
SamplerState _e1Transmittance_texture_sampler : register(s3, space0);
Texture3D<float4> e1Scattering_texture : register(t4, space0);
SamplerState _e1Scattering_texture_sampler : register(s4, space0);
Texture3D<float4> e1Single_mie_scattering_texture : register(t5, space0);
SamplerState _e1Single_mie_scattering_texture_sampler : register(s5, space0);
Texture2D<float4> e1OverlayBuffer : register(t7, space0);
SamplerState _e1OverlayBuffer_sampler : register(s7, space0);
Texture2D<float4> depthBuffer : register(t2, space0);
SamplerState _depthBuffer_sampler : register(s2, space0);
Texture2D<float4> inputBuffer : register(t1, space0);
SamplerState _inputBuffer_sampler : register(s1, space0);
Texture2D<float4> e0CloudsBuffer : register(t0, space0);
SamplerState _e0CloudsBuffer_sampler : register(s0, space0);
Texture2D<float4> e1Irradiance_texture : register(t0, space0);
SamplerState _e1Irradiance_texture_sampler : register(s0, space0);
Texture2D<float4> e1NormalBuffer : register(t0, space0);
SamplerState _e1NormalBuffer_sampler : register(s0, space0);

static float3 e1VEllipsoidRadiiSquared;
static float3 e1VCameraPosition;
static float3 e1VRayDirection;
static float3 e1VGeometryAltitudeCorrection;
static float2 vUv;
static float4 pc_fragColor;

struct SPIRV_Cross_Input
{
    float2 vUv : TEXCOORD0;
    float3 e1VCameraPosition : TEXCOORD1;
    float3 e1VRayDirection : TEXCOORD2;
    float3 e1VGeometryAltitudeCorrection : TEXCOORD3;
    float3 e1VEllipsoidRadiiSquared : TEXCOORD4;
};

struct SPIRV_Cross_Output
{
    float4 pc_fragColor : SV_Target0;
};

void e0MainImage(float4 inputColor, float2 uv, out float4 outputColor)
{
    outputColor = inputColor;
}

float4 blend23(float4 dst, float4 src, float opacity)
{
    return lerp(dst, src, opacity.xxxx);
}

float e1ReadDepthValue(Texture2D<float4> depthBuffer_1, SamplerState _depthBuffer_1_sampler, float2 uv)
{
    return depthBuffer_1.SampleLevel(_depthBuffer_1_sampler, uv, 0).x;
}

AtmosphereParameters get_e1ATMOSPHERE()
{
    AtmosphereParameters value;
    value.solar_irradiance = _281_fixed_e1ATMOSPHERE_solar_irradiance;
    value.sun_angular_radius = _281_fixed_e1ATMOSPHERE_sun_angular_radius;
    value.bottom_radius = _281_fixed_e1ATMOSPHERE_bottom_radius;
    value.top_radius = _281_fixed_e1ATMOSPHERE_top_radius;
    value.rayleigh_density.layers[0].width = _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_0_width;
    value.rayleigh_density.layers[0].exp_term = _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_0_exp_term;
    value.rayleigh_density.layers[0].exp_scale = _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_0_exp_scale;
    value.rayleigh_density.layers[0].linear_term = _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_0_linear_term;
    value.rayleigh_density.layers[0].constant_term = _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_0_constant_term;
    value.rayleigh_density.layers[1].width = _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_1_width;
    value.rayleigh_density.layers[1].exp_term = _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_1_exp_term;
    value.rayleigh_density.layers[1].exp_scale = _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_1_exp_scale;
    value.rayleigh_density.layers[1].linear_term = _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_1_linear_term;
    value.rayleigh_density.layers[1].constant_term = _281_fixed_e1ATMOSPHERE_rayleigh_density_layers_1_constant_term;
    value.rayleigh_scattering = _281_fixed_e1ATMOSPHERE_rayleigh_scattering;
    value.mie_density.layers[0].width = _281_fixed_e1ATMOSPHERE_mie_density_layers_0_width;
    value.mie_density.layers[0].exp_term = _281_fixed_e1ATMOSPHERE_mie_density_layers_0_exp_term;
    value.mie_density.layers[0].exp_scale = _281_fixed_e1ATMOSPHERE_mie_density_layers_0_exp_scale;
    value.mie_density.layers[0].linear_term = _281_fixed_e1ATMOSPHERE_mie_density_layers_0_linear_term;
    value.mie_density.layers[0].constant_term = _281_fixed_e1ATMOSPHERE_mie_density_layers_0_constant_term;
    value.mie_density.layers[1].width = _281_fixed_e1ATMOSPHERE_mie_density_layers_1_width;
    value.mie_density.layers[1].exp_term = _281_fixed_e1ATMOSPHERE_mie_density_layers_1_exp_term;
    value.mie_density.layers[1].exp_scale = _281_fixed_e1ATMOSPHERE_mie_density_layers_1_exp_scale;
    value.mie_density.layers[1].linear_term = _281_fixed_e1ATMOSPHERE_mie_density_layers_1_linear_term;
    value.mie_density.layers[1].constant_term = _281_fixed_e1ATMOSPHERE_mie_density_layers_1_constant_term;
    value.mie_scattering = _281_fixed_e1ATMOSPHERE_mie_scattering;
    value.mie_extinction = _281_fixed_e1ATMOSPHERE_mie_extinction;
    value.mie_phase_function_g = _281_fixed_e1ATMOSPHERE_mie_phase_function_g;
    value.absorption_density.layers[0].width = _281_fixed_e1ATMOSPHERE_absorption_density_layers_0_width;
    value.absorption_density.layers[0].exp_term = _281_fixed_e1ATMOSPHERE_absorption_density_layers_0_exp_term;
    value.absorption_density.layers[0].exp_scale = _281_fixed_e1ATMOSPHERE_absorption_density_layers_0_exp_scale;
    value.absorption_density.layers[0].linear_term = _281_fixed_e1ATMOSPHERE_absorption_density_layers_0_linear_term;
    value.absorption_density.layers[0].constant_term = _281_fixed_e1ATMOSPHERE_absorption_density_layers_0_constant_term;
    value.absorption_density.layers[1].width = _281_fixed_e1ATMOSPHERE_absorption_density_layers_1_width;
    value.absorption_density.layers[1].exp_term = _281_fixed_e1ATMOSPHERE_absorption_density_layers_1_exp_term;
    value.absorption_density.layers[1].exp_scale = _281_fixed_e1ATMOSPHERE_absorption_density_layers_1_exp_scale;
    value.absorption_density.layers[1].linear_term = _281_fixed_e1ATMOSPHERE_absorption_density_layers_1_linear_term;
    value.absorption_density.layers[1].constant_term = _281_fixed_e1ATMOSPHERE_absorption_density_layers_1_constant_term;
    value.absorption_extinction = _281_fixed_e1ATMOSPHERE_absorption_extinction;
    value.ground_albedo = _281_fixed_e1ATMOSPHERE_ground_albedo;
    value.mu_s_min = _281_fixed_e1ATMOSPHERE_mu_s_min;
    return value;
}

float e1SafeSqrt(float a)
{
    return sqrt(max(a, 0.0f));
}

float e1ClampDistance(float d)
{
    return max(d, 0.0f);
}

float e1DistanceToTopAtmosphereBoundary(AtmosphereParameters atmosphere, float r, float mu)
{
    float discriminant = ((r * r) * ((mu * mu) - 1.0f)) + (atmosphere.top_radius * atmosphere.top_radius);
    return e1ClampDistance(((-r) * mu) + e1SafeSqrt(discriminant));
}

)HLSL"
R"HLSL(float e1GetTextureCoordFromUnitRange(float x, int texture_size)
{
    return (0.5f / float(texture_size)) + (x * (1.0f - (1.0f / float(texture_size))));
}

float2 e1GetTransmittanceTextureUvFromRMu(AtmosphereParameters atmosphere, float r, float mu)
{
    float H = sqrt((atmosphere.top_radius * atmosphere.top_radius) - (atmosphere.bottom_radius * atmosphere.bottom_radius));
    float rho = e1SafeSqrt((r * r) - (atmosphere.bottom_radius * atmosphere.bottom_radius));
    float d = e1DistanceToTopAtmosphereBoundary(atmosphere, r, mu);
    float d_min = atmosphere.top_radius - r;
    float d_max = rho + H;
    float x_mu = (d - d_min) / (d_max - d_min);
    float x_r = rho / H;
    return float2(e1GetTextureCoordFromUnitRange(x_mu, 256), e1GetTextureCoordFromUnitRange(x_r, 64));
}

float3 e1GetTransmittanceToTopAtmosphereBoundary(AtmosphereParameters atmosphere, Texture2D<float4> e1Transmittance_texture_1, SamplerState _e1Transmittance_texture_1_sampler, float r, float mu)
{
    float2 uv = e1GetTransmittanceTextureUvFromRMu(atmosphere, r, mu);
    return float3(e1Transmittance_texture_1.SampleLevel(_e1Transmittance_texture_1_sampler, uv, 0).xyz);
}

float4 e1GetScatteringTextureUvwzFromRMuMuSNu(AtmosphereParameters atmosphere, float r, float mu, float mu_s, float nu, bool ray_r_mu_intersects_ground)
{
    float H = sqrt((atmosphere.top_radius * atmosphere.top_radius) - (atmosphere.bottom_radius * atmosphere.bottom_radius));
    float rho = e1SafeSqrt((r * r) - (atmosphere.bottom_radius * atmosphere.bottom_radius));
    float u_r = e1GetTextureCoordFromUnitRange(rho / H, 32);
    float r_mu = r * mu;
    float discriminant = ((r_mu * r_mu) - (r * r)) + (atmosphere.bottom_radius * atmosphere.bottom_radius);
    float u_mu;
    if (ray_r_mu_intersects_ground)
    {
        float d = (-r_mu) - e1SafeSqrt(discriminant);
        float d_min = r - atmosphere.bottom_radius;
        float d_max = rho;
        float _740;
        if (d_max == d_min)
        {
            _740 = 0.0f;
        }
        else
        {
            _740 = (d - d_min) / (d_max - d_min);
        }
        u_mu = 0.5f - (0.5f * e1GetTextureCoordFromUnitRange(_740, 64));
    }
    else
    {
        float d_1 = (-r_mu) + e1SafeSqrt(discriminant + (H * H));
        float d_min_1 = atmosphere.top_radius - r;
        float d_max_1 = rho + H;
        u_mu = 0.5f + (0.5f * e1GetTextureCoordFromUnitRange((d_1 - d_min_1) / (d_max_1 - d_min_1), 64));
    }
    float d_2 = e1DistanceToTopAtmosphereBoundary(atmosphere, atmosphere.bottom_radius, mu_s);
    float d_min_2 = atmosphere.top_radius - atmosphere.bottom_radius;
    float d_max_2 = H;
    float a = (d_2 - d_min_2) / (d_max_2 - d_min_2);
    float D = e1DistanceToTopAtmosphereBoundary(atmosphere, atmosphere.bottom_radius, atmosphere.mu_s_min);
    float A = (D - d_min_2) / (d_max_2 - d_min_2);
    float u_mu_s = e1GetTextureCoordFromUnitRange(max(1.0f - (a / A), 0.0f) / (1.0f + a), 32);
    float u_nu = (nu + 1.0f) / 2.0f;
    return float4(u_nu, u_mu_s, u_mu, u_r);
}

float3 e1GetExtrapolatedSingleMieScattering(AtmosphereParameters atmosphere, float4 scattering)
{
    if (scattering.x < 9.9999997473787516355514526367188e-06f)
    {
        return 0.0f.xxx;
    }
    return (((scattering.xyz * scattering.w) / scattering.x.xxx) * (atmosphere.rayleigh_scattering.x / atmosphere.mie_scattering.x)) * (atmosphere.mie_scattering / atmosphere.rayleigh_scattering);
}

float3 e1GetCombinedScattering(AtmosphereParameters atmosphere, Texture3D<float4> e1Scattering_texture_1, SamplerState _e1Scattering_texture_1_sampler, Texture3D<float4> e1Single_mie_scattering_texture_1, SamplerState _e1Single_mie_scattering_texture_1_sampler, float r, float mu, float mu_s, float nu, bool ray_r_mu_intersects_ground, out float3 single_mie_scattering)
{
    float4 uvwz = e1GetScatteringTextureUvwzFromRMuMuSNu(atmosphere, r, mu, mu_s, nu, ray_r_mu_intersects_ground);
    float tex_coord_x = uvwz.x * 7.0f;
    float tex_x = floor(tex_coord_x);
    float lerp = tex_coord_x - tex_x;
    float3 uvw0 = float3((tex_x + uvwz.y) / 8.0f, uvwz.z, uvwz.w);
    float3 uvw1 = float3(((tex_x + 1.0f) + uvwz.y) / 8.0f, uvwz.z, uvwz.w);
    float4 combined_scattering = (e1Scattering_texture_1.SampleLevel(_e1Scattering_texture_1_sampler, uvw0, 0) * (1.0f - lerp)) + (e1Scattering_texture_1.SampleLevel(_e1Scattering_texture_1_sampler, uvw1, 0) * lerp);
    float3 scattering = float3(combined_scattering.xyz);
    single_mie_scattering = e1GetExtrapolatedSingleMieScattering(atmosphere, combined_scattering);
    return scattering;
}

float e1ClampRadius(AtmosphereParameters atmosphere, float r)
{
    return clamp(r, atmosphere.bottom_radius, atmosphere.top_radius);
}

float e1ClampCosine(float mu)
{
    return clamp(mu, -1.0f, 1.0f);
}

float3 e1GetTransmittance(AtmosphereParameters atmosphere, Texture2D<float4> e1Transmittance_texture_1, SamplerState _e1Transmittance_texture_1_sampler, float r, float mu, float d, bool ray_r_mu_intersects_ground)
{
    float r_d = e1ClampRadius(atmosphere, sqrt(((d * d) + (((2.0f * r) * mu) * d)) + (r * r)));
    float mu_d = e1ClampCosine(((r * mu) + d) / r_d);
    if (ray_r_mu_intersects_ground)
    {
        return min(e1GetTransmittanceToTopAtmosphereBoundary(atmosphere, e1Transmittance_texture_1, _e1Transmittance_texture_1_sampler, r_d, -mu_d) / e1GetTransmittanceToTopAtmosphereBoundary(atmosphere, e1Transmittance_texture_1, _e1Transmittance_texture_1_sampler, r, -mu), 1.0f.xxx);
    }
    else
    {
        return min(e1GetTransmittanceToTopAtmosphereBoundary(atmosphere, e1Transmittance_texture_1, _e1Transmittance_texture_1_sampler, r, mu) / e1GetTransmittanceToTopAtmosphereBoundary(atmosphere, e1Transmittance_texture_1, _e1Transmittance_texture_1_sampler, r_d, mu_d), 1.0f.xxx);
    }
}

float3 e1GetScattering(AtmosphereParameters atmosphere, Texture3D<float4> e1Scattering_texture_1, SamplerState _e1Scattering_texture_1_sampler, float r, float mu, float mu_s, float nu, bool ray_r_mu_intersects_ground)
{
    float4 uvwz = e1GetScatteringTextureUvwzFromRMuMuSNu(atmosphere, r, mu, mu_s, nu, ray_r_mu_intersects_ground);
    float tex_coord_x = uvwz.x * 7.0f;
    float tex_x = floor(tex_coord_x);
    float lerp = tex_coord_x - tex_x;
    float3 uvw0 = float3((tex_x + uvwz.y) / 8.0f, uvwz.z, uvwz.w);
    float3 uvw1 = float3(((tex_x + 1.0f) + uvwz.y) / 8.0f, uvwz.z, uvwz.w);
    float3 scattering = float3(((e1Scattering_texture_1.SampleLevel(_e1Scattering_texture_1_sampler, uvw0, 0) * (1.0f - lerp)) + (e1Scattering_texture_1.SampleLevel(_e1Scattering_texture_1_sampler, uvw1, 0) * lerp)).xyz);
    return scattering;
}

float e1RayleighPhaseFunction(float nu)
{
    float k = 0.0596831031143665313720703125f;
    return k * (1.0f + (nu * nu));
}

float e1MiePhaseFunction(float g, float nu)
{
    float k = (0.119366206228733062744140625f * (1.0f - (g * g))) / (2.0f + (g * g));
    return (k * (1.0f + (nu * nu))) / pow((1.0f + (g * g)) - ((2.0f * g) * nu), 1.5f);
}

float3 e1GetSkyRadiance(AtmosphereParameters atmosphere, Texture2D<float4> e1Transmittance_texture_1, SamplerState _e1Transmittance_texture_1_sampler, Texture3D<float4> e1Scattering_texture_1, SamplerState _e1Scattering_texture_1_sampler, Texture3D<float4> e1Single_mie_scattering_texture_1, SamplerState _e1Single_mie_scattering_texture_1_sampler, inout float3 camera, float3 view_ray, float shadow_length, float3 sun_direction, out float3 transmittance)
{
    float r = length(camera);
    float rmu = dot(camera, view_ray);
    float distance_to_top_atmosphere_boundary = (-rmu) - e1SafeSqrt(((rmu * rmu) - (r * r)) + (atmosphere.top_radius * atmosphere.top_radius));
    if (distance_to_top_atmosphere_boundary > 0.0f)
    {
        camera += (view_ray * distance_to_top_atmosphere_boundary);
        r = atmosphere.top_radius;
        rmu += distance_to_top_atmosphere_boundary;
    }
    else
    {
        if (r > atmosphere.top_radius)
        {
            transmittance = 1.0f.xxx;
            return 0.0f.xxx;
        }
    }
    float mu = rmu / r;
    float mu_s = dot(camera, sun_direction) / r;
    float nu = dot(view_ray, sun_direction);
    bool ray_r_mu_intersects_ground = false;
    float3 _1030;
    if (ray_r_mu_intersects_ground)
    {
        _1030 = 0.0f.xxx;
    }
    else
    {
        _1030 = e1GetTransmittanceToTopAtmosphereBoundary(atmosphere, e1Transmittance_texture_1, _e1Transmittance_texture_1_sampler, r, mu);
    }
    transmittance = _1030;
    float3 scattering;
    float3 single_mie_scattering;
    if (shadow_length == 0.0f)
    {
        float3 param;
        float3 _1049 = e1GetCombinedScattering(atmosphere, e1Scattering_texture_1, _e1Scattering_texture_1_sampler, e1Single_mie_scattering_texture_1, _e1Single_mie_scattering_texture_1_sampler, r, mu, mu_s, nu, ray_r_mu_intersects_ground, param);
        single_mie_scattering = param;
        scattering = _1049;
    }
    else
    {
        float d = shadow_length;
        float r_p = e1ClampRadius(atmosphere, sqrt(((d * d) + (((2.0f * r) * mu) * d)) + (r * r)));
        float mu_p = ((r * mu) + d) / r_p;
        float mu_s_p = ((r * mu_s) + (d * nu)) / r_p;
        float3 param_1;
        float3 _1094 = e1GetCombinedScattering(atmosphere, e1Scattering_texture_1, _e1Scattering_texture_1_sampler, e1Single_mie_scattering_texture_1, _e1Single_mie_scattering_texture_1_sampler, r_p, mu_p, mu_s_p, nu, ray_r_mu_intersects_ground, param_1);
        single_mie_scattering = param_1;
        scattering = _1094;
        float3 shadow_transmittance = e1GetTransmittance(atmosphere, e1Transmittance_texture_1, _e1Transmittance_texture_1_sampler, r, mu, shadow_length, ray_r_mu_intersects_ground);
        float3 higher_order_scattering = e1GetScattering(atmosphere, e1Higher_order_scattering_texture, _e1Higher_order_scattering_texture_sampler, r_p, mu_p, mu_s_p, nu, ray_r_mu_intersects_ground);
        float3 single_scattering = scattering - higher_order_scattering;
        scattering = (single_scattering * shadow_transmittance) + higher_order_scattering;
        single_mie_scattering *= shadow_transmittance;
    }
    return (scattering * e1RayleighPhaseFunction(nu)) + (single_mie_scattering * e1MiePhaseFunction(atmosphere.mie_phase_function_g, nu));
}

float3 e1GetSkyLuminance(float3 camera, float3 view_ray, float shadow_length, float3 sun_direction, out float3 transmittance)
{
    float3 param = camera;
    float3 param_1;
    float3 _1493 = e1GetSkyRadiance(get_e1ATMOSPHERE(), e1Transmittance_texture, _e1Transmittance_texture_sampler, e1Scattering_texture, _e1Scattering_texture_sampler, e1Single_mie_scattering_texture, _e1Single_mie_scattering_texture_sampler, param, view_ray, shadow_length, sun_direction, param_1);
    transmittance = param_1;
    return _1493 * _281_e1SKY_SPECTRAL_RADIANCE_TO_LUMINANCE;
}

float3 e1GetSolarLuminance()
{
    return (get_e1ATMOSPHERE().solar_irradiance / ((3.1415927410125732421875f * get_e1ATMOSPHERE().sun_angular_radius) * get_e1ATMOSPHERE().sun_angular_radius).xxx) * _281_e1SUN_SPECTRAL_RADIANCE_TO_LUMINANCE;
}

float e1IntersectSphere(float3 ray, float3 _point, float radius)
{
    float3 P = -_point;
    float PoR = dot(P, ray);
    float D = dot(P, P) - (radius * radius);
    return (-PoR) - sqrt((PoR * PoR) - D);
}

float e1OrenNayarDiffuse(float3 L, float3 V, float3 N)
{
    float NoL = dot(N, L);
    float NoV = dot(N, V);
    float s = dot(L, V) - (NoL * NoV);
    float t = lerp(1.0f, max(NoL, NoV), step(0.0f, s));
    return max(0.0f, NoL) * (0.624060153961181640625f + ((0.4128440320491790771484375f * s) / t));
}

float3 e1GetLunarRadiance(float e1MoonAngularRadius)
{
    float3 radiance = ((get_e1ATMOSPHERE().solar_irradiance * 1.9999999949504854157567024230957e-06f) / ((3.1415927410125732421875f * e1MoonAngularRadius) * e1MoonAngularRadius).xxx) * _281_e1SUN_SPECTRAL_RADIANCE_TO_LUMINANCE;
    return radiance;
}

float3 e1GetSkyLuminance(float3 e1CameraPosition, float3 rayDirection, float shadowLength, float3 e1SunDirection, float3 e1MoonDirection, float e1MoonAngularRadius, float e1LunarRadianceScale, float fragmentAngle)
{
    float3 param = rayDirection;
    float3 param_1;
    float3 _1582 = e1GetSkyLuminance(e1CameraPosition, param, shadowLength, e1SunDirection, param_1);
)HLSL"
R"HLSL(    float3 transmittance = param_1;
    float3 radiance = _1582;
    float viewDotSun = dot(rayDirection, e1SunDirection);
    if (viewDotSun > _281_e1CosSunAngularRadius)
    {
        float angle = acos(clamp(viewDotSun, -1.0f, 1.0f));
        float antialias = smoothstep(get_e1ATMOSPHERE().sun_angular_radius, get_e1ATMOSPHERE().sun_angular_radius - fragmentAngle, angle);
        radiance += ((transmittance * e1GetSolarLuminance()) * antialias);
    }
    float intersection = e1IntersectSphere(rayDirection, e1MoonDirection, e1MoonAngularRadius);
    if (intersection > 0.0f)
    {
        float3 normal = normalize(e1MoonDirection - (rayDirection * intersection));
        float diffuse = e1OrenNayarDiffuse(-e1SunDirection, rayDirection, normal);
        float viewDotMoon = dot(rayDirection, e1MoonDirection);
        float angle_1 = acos(clamp(viewDotMoon, -1.0f, 1.0f));
        float antialias_1 = smoothstep(e1MoonAngularRadius, e1MoonAngularRadius - fragmentAngle, angle_1);
        radiance += ((((transmittance * e1GetLunarRadiance(e1MoonAngularRadius)) * e1LunarRadianceScale) * diffuse) * antialias_1);
    }
    return radiance;
}

float e1ReverseLogDepth(float depth, float near, float far)
{
    return depth;
}

float perspectiveDepthToViewZ(float depth, float near, float far)
{
    return (near * far) / (((far - near) * depth) - far);
}

float getViewZ(float depth)
{
    return perspectiveDepthToViewZ(depth, _281_cameraNear, _281_cameraFar);
}

float3 e1ScreenToView(float2 uv, float depth, float viewZ, float4x4 e1ProjectionMatrix, float4x4 e1InverseProjectionMatrix)
{
    float4 clip = float4((float3(uv, depth) * 2.0f) - 1.0f.xxx, 1.0f);
    float clipW = (e1ProjectionMatrix[2].w * viewZ) + e1ProjectionMatrix[3].w;
    clip *= clipW;
    return mul(clip, e1InverseProjectionMatrix).xyz;
}

void e1CorrectGeometricError(inout float3 positionECEF, inout float3 normalECEF)
{
    float3 sphereNormal = normalize(positionECEF / e1VEllipsoidRadiiSquared);
    float3 spherePosition = sphereNormal * get_e1ATMOSPHERE().bottom_radius;
    normalECEF = lerp(normalECEF, sphereNormal, _281_e1GeometricErrorCorrectionAmount.xxx);
    positionECEF = lerp(positionECEF, spherePosition, _281_e1GeometricErrorCorrectionAmount.xxx);
}

float3 e1ClosestPointOnRay(float3 camera, float3 _point)
{
    float3 ray = _point - camera;
    float t = clamp((-dot(camera, ray)) / dot(ray, ray), 0.0f, 1.0f);
    return camera + (ray * t);
}

float2 e1RaySphereIntersections(float3 camera, float3 direction, float radius)
{
    float b = 2.0f * dot(direction, camera);
    float c = dot(camera, camera) - (radius * radius);
    float discriminant = (b * b) - (4.0f * c);
    float Q = sqrt(discriminant);
    return float2((-b) - Q, (-b) + Q) * 0.5f;
}

bool e1ClipAtBottomAtmosphere(AtmosphereParameters atmosphere, float3 view_ray, inout float3 camera, inout float3 _point)
{
    float bottom_radius = atmosphere.bottom_radius + 0.0f;
    float r_camera = length(camera);
    float r_point = length(_point);
    bool camera_below = r_camera < bottom_radius;
    bool point_below = r_point < bottom_radius;
    float2 t = e1RaySphereIntersections(camera, view_ray, bottom_radius);
    float _1204;
    if (camera_below)
    {
        _1204 = t.y;
    }
    else
    {
        _1204 = t.x;
    }
    float3 intersection = camera + (view_ray * _1204);
    bool3 _1219 = camera_below.xxx;
    camera = float3(_1219.x ? intersection.x : camera.x, _1219.y ? intersection.y : camera.y, _1219.z ? intersection.z : camera.z);
    bool3 _1224 = point_below.xxx;
    _point = float3(_1224.x ? intersection.x : _point.x, _1224.y ? intersection.y : _point.y, _1224.z ? intersection.z : _point.z);
    return camera_below && point_below;
}

bool e1RayIntersectsGround(AtmosphereParameters atmosphere, float r, float mu)
{
    bool _540 = mu < 0.0f;
    bool _552;
    if (_540)
    {
        _552 = (((r * r) * ((mu * mu) - 1.0f)) + (atmosphere.bottom_radius * atmosphere.bottom_radius)) >= 0.0f;
    }
    else
    {
        _552 = _540;
    }
    return _552;
}

float3 e1GetSkyRadianceToPoint(AtmosphereParameters atmosphere, Texture2D<float4> e1Transmittance_texture_1, SamplerState _e1Transmittance_texture_1_sampler, Texture3D<float4> e1Scattering_texture_1, SamplerState _e1Scattering_texture_1_sampler, Texture3D<float4> e1Single_mie_scattering_texture_1, SamplerState _e1Single_mie_scattering_texture_1_sampler, inout float3 camera, inout float3 _point, float shadow_length, float3 sun_direction, inout float3 transmittance)
{
    if (length(e1ClosestPointOnRay(camera, _point)) > atmosphere.top_radius)
    {
        transmittance = 1.0f.xxx;
        return 0.0f.xxx;
    }
    float3 view_ray = normalize(_point - camera);
    float3 param = camera;
    float3 param_1 = _point;
    bool _1250 = e1ClipAtBottomAtmosphere(atmosphere, view_ray, param, param_1);
    camera = param;
    _point = param_1;
    if (_1250)
    {
        transmittance = 1.0f.xxx;
        return 0.0f.xxx;
    }
    float r = length(camera);
    float rmu = dot(camera, view_ray);
    float distance_to_top_atmosphere_boundary = (-rmu) - e1SafeSqrt(((rmu * rmu) - (r * r)) + (atmosphere.top_radius * atmosphere.top_radius));
    if (distance_to_top_atmosphere_boundary > 0.0f)
    {
        camera += (view_ray * distance_to_top_atmosphere_boundary);
        r = atmosphere.top_radius;
        rmu += distance_to_top_atmosphere_boundary;
    }
    float mu = rmu / r;
    float mu_s = dot(camera, sun_direction) / r;
    float nu = dot(view_ray, sun_direction);
    float d = length(_point - camera);
    bool ray_r_mu_intersects_ground = e1RayIntersectsGround(atmosphere, r, mu);
    if (!ray_r_mu_intersects_ground)
    {
        float mu_horizon = -e1SafeSqrt(1.0f - ((atmosphere.bottom_radius * atmosphere.bottom_radius) / (r * r)));
        mu = max(mu, mu_horizon + 0.0040000001899898052215576171875f);
    }
    transmittance = e1GetTransmittance(atmosphere, e1Transmittance_texture_1, _e1Transmittance_texture_1_sampler, r, mu, d, ray_r_mu_intersects_ground);
    float3 param_2;
    float3 _1346 = e1GetCombinedScattering(atmosphere, e1Scattering_texture_1, _e1Scattering_texture_1_sampler, e1Single_mie_scattering_texture_1, _e1Single_mie_scattering_texture_1_sampler, r, mu, mu_s, nu, ray_r_mu_intersects_ground, param_2);
    float3 single_mie_scattering = param_2;
    float3 scattering = _1346;
    d = max(d - shadow_length, 0.0f);
    float r_p = e1ClampRadius(atmosphere, sqrt(((d * d) + (((2.0f * r) * mu) * d)) + (r * r)));
    float mu_p = ((r * mu) + d) / r_p;
    float mu_s_p = ((r * mu_s) + (d * nu)) / r_p;
    float3 param_3;
    float3 _1394 = e1GetCombinedScattering(atmosphere, e1Scattering_texture_1, _e1Scattering_texture_1_sampler, e1Single_mie_scattering_texture_1, _e1Single_mie_scattering_texture_1_sampler, r_p, mu_p, mu_s_p, nu, ray_r_mu_intersects_ground, param_3);
    float3 single_mie_scattering_p = param_3;
    float3 scattering_p = _1394;
    float3 shadow_transmittance = transmittance;
    if (shadow_length > 0.0f)
    {
        shadow_transmittance = e1GetTransmittance(atmosphere, e1Transmittance_texture_1, _e1Transmittance_texture_1_sampler, r, mu, d, ray_r_mu_intersects_ground);
    }
    float3 higher_order_scattering = e1GetScattering(atmosphere, e1Higher_order_scattering_texture, _e1Higher_order_scattering_texture_sampler, r, mu, mu_s, nu, ray_r_mu_intersects_ground);
    float3 single_scattering = scattering - higher_order_scattering;
    float3 higher_order_scattering_p = e1GetScattering(atmosphere, e1Higher_order_scattering_texture, _e1Higher_order_scattering_texture_sampler, r_p, mu_p, mu_s_p, nu, ray_r_mu_intersects_ground);
    float3 single_scattering_p = scattering_p - higher_order_scattering_p;
    scattering = ((single_scattering - (shadow_transmittance * single_scattering_p)) + higher_order_scattering) - (transmittance * higher_order_scattering_p);
    single_mie_scattering -= (shadow_transmittance * single_mie_scattering_p);
    single_mie_scattering = e1GetExtrapolatedSingleMieScattering(atmosphere, float4(scattering, single_mie_scattering.x));
    single_mie_scattering *= smoothstep(0.0f, 0.00999999977648258209228515625f, mu_s);
    return (scattering * e1RayleighPhaseFunction(nu)) + (single_mie_scattering * e1MiePhaseFunction(atmosphere.mie_phase_function_g, nu));
}

float3 e1GetSkyLuminanceToPoint(float3 camera, float3 _point, float shadow_length, float3 sun_direction, out float3 transmittance)
{
    float3 param = camera;
    float3 param_1 = _point;
    float3 param_2;
    float3 _1505 = e1GetSkyRadianceToPoint(get_e1ATMOSPHERE(), e1Transmittance_texture, _e1Transmittance_texture_sampler, e1Scattering_texture, _e1Scattering_texture_sampler, e1Single_mie_scattering_texture, _e1Single_mie_scattering_texture_sampler, param, param_1, shadow_length, sun_direction, param_2);
    transmittance = param_2;
    return _1505 * _281_e1SKY_SPECTRAL_RADIANCE_TO_LUMINANCE;
}

void e1ApplyTransmittanceInscatter(float3 positionECEF, float shadowLength, inout float3 radiance)
{
    float3 param;
    float3 _1684 = e1GetSkyLuminanceToPoint(e1VCameraPosition, positionECEF, shadowLength, _281_e1SunDirection, param);
    float3 transmittance = param;
    float3 inscatter = _1684;
    radiance *= transmittance;
    radiance += inscatter;
}

void e1MainImage(float4 inputColor, float2 uv, inout float4 outputColor)
{
    float shadowLength = 0.0f;
    float4 overlay = e1OverlayBuffer.SampleLevel(_e1OverlayBuffer_sampler, uv, 0);
    if (overlay.w == 1.0f)
    {
        outputColor = overlay;
        return;
    }
    float3 rayDirection = normalize(e1VRayDirection);
    float3 dRDdx = ddx(rayDirection);
    float3 dRDdy = ddy(rayDirection);
    float fragmentAngle = length(dRDdx + dRDdy) / length(rayDirection);
    float depth = e1ReadDepthValue(depthBuffer, _depthBuffer_sampler, uv);
    if (depth >= 1.0f)
    {
        float3 _1743 = e1GetSkyLuminance(e1VCameraPosition, rayDirection, shadowLength, _281_e1SunDirection, _281_e1MoonDirection, _281_e1MoonAngularRadius, _281_e1LunarRadianceScale, fragmentAngle);
        outputColor.x = _1743.x;
        outputColor.y = _1743.y;
        outputColor.z = _1743.z;
        outputColor.w = 1.0f;
        float4 _1751 = outputColor;
        float3 _1759 = (_1751.xyz * (1.0f - overlay.w)) + overlay.xyz;
        outputColor.x = _1759.x;
        outputColor.y = _1759.y;
        outputColor.z = _1759.z;
        return;
    }
    depth = e1ReverseLogDepth(depth, _281_cameraNear, _281_cameraFar);
    float3 viewPosition = e1ScreenToView(uv, depth, getViewZ(depth), _281_e1ProjectionMatrix, _281_e1InverseProjectionMatrix);
    float3 worldPosition = mul(float4(viewPosition, 1.0f), _281_e1InverseViewMatrix).xyz;
    float3 positionECEF = mul(float4(worldPosition, 1.0f), _281_e1WorldToECEFMatrix).xyz;
    positionECEF = (positionECEF * 0.001000000047497451305389404296875f) + e1VGeometryAltitudeCorrection;
    bool degenerateNormal = false;
    float3 normalECEF = normalize(positionECEF);
    float3 param = positionECEF;
    float3 param_1 = normalECEF;
    e1CorrectGeometricError(param, param_1);
    positionECEF = param;
    normalECEF = param_1;
    float sunTransmittance = 1.0f;
    float3 radiance = inputColor.xyz;
    float param_2 = shadowLength;
    float3 param_3 = radiance;
    e1ApplyTransmittanceInscatter(positionECEF, param_2, param_3);
    radiance = param_3;
    outputColor = float4(radiance, inputColor.w);
    float4 _1840 = outputColor;
    float3 _1848 = (_1840.xyz * (1.0f - overlay.w)) + overlay.xyz;
    outputColor.x = _1848.x;
    outputColor.y = _1848.y;
    outputColor.z = _1848.z;
}

void frag_main()
{
    float4 color0 = inputBuffer.SampleLevel(_inputBuffer_sampler, vUv, 0);
    float4 color1 = 0.0f.xxxx;
    float4 param;
    e0MainImage(color0, vUv, param);
    color1 = param;
    color0 = blend23(color0, color1, _281_e0BlendOpacity);
    float4 param_1;
    e1MainImage(color0, vUv, param_1);
    color1 = param_1;
    color0 = blend23(color0, color1, _281_e1BlendOpacity);
    color0.w = clamp(color0.w, 0.0f, 1.0f);
    pc_fragColor = color0;
}

SPIRV_Cross_Output main(SPIRV_Cross_Input stage_input)
{
    e1VEllipsoidRadiiSquared = stage_input.e1VEllipsoidRadiiSquared;
)HLSL"
R"HLSL(    e1VCameraPosition = stage_input.e1VCameraPosition;
    e1VRayDirection = stage_input.e1VRayDirection;
    e1VGeometryAltitudeCorrection = stage_input.e1VGeometryAltitudeCorrection;
    vUv = stage_input.vUv;
    frag_main();
    SPIRV_Cross_Output stage_output;
    stage_output.pc_fragColor = pc_fragColor;
    return stage_output;
}
)HLSL";

}  // namespace e3d::dx12
