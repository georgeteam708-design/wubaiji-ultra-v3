#pragma once

namespace e3d::dx12 {

// DX12 Multi-Projector (up to 4) Video Projection + R4 Optics (Keystone, 4-Side Soft-Edge, Semicircular Waterscreen Mask),
// Transparent Perforated Mesh Video Wall & Waterscreen Receiver HLSL (SM 5.0 FXC safe).
// Projector frustum & clipping math adapted from MIT Three.js 0.185.1 ProjectorLightNode.js & SpotLightNode.js.
inline constexpr char kVideoProjectorHlsl[] = R"HLSL(
struct GpuProjectorSlot {
    float4x4 worldToClip;
    float4   params;     // x=depthBias, y=brightness, z=source mode (0=inactive, 1=texture, 2=flat), w=alphaKey
    float4   flags;      // x=allowWaterscreen, y=allowModels, z=allowGround, w=allowWaterReflection(0/1)
    float4   chroma;     // rgb=chromaKeyLinear, w=chromaTolerance(0=off)
    float4   opticsA;    // x=waterscreenMask(0/1), y=maskEdge, z=keystoneH, w=keystoneV
    float4   opticsB;    // x=softEdgeL, y=softEdgeR, z=softEdgeT, w=softEdgeB
    float4   opticsC;    // x=lumensScale, y=softEdgeGamma, z=focusDist, w=defocusBlur
    float4   opticsD;    // xyz=projWorldPos, w=beamHaze
    float4   warp0;      // xy=c0(TL), zw=c1(TR) for video; linear rgba for a verified solid source
    float4   warp1;      // xy=c2(BR), zw=c3(BL)
};

cbuffer VideoProjectorCB : register(b8) {
    uint4            uProjHeader;   // x=active count, y=water slot bits (main low, mirror high), z=target mask, w=model slots
    float4           uWallParams;   // x=wallBrightness, y=wallAlphaMask, z=wallWaterRefl, w=flat texture
    float4           uWallChroma;   // rgb=wallChromaLinear, w=wallChromaTolerance
    float4           uWallDims;     // x=widthM, y=heightM, z=pitchM, w=holeRatio
    GpuProjectorSlot uProjectors[4];
};

Texture2D<float4> gProjectorVideoTex0 : register(t31);
Texture2D<float4> gProjectorVideoTex1 : register(t32);
Texture2D<float4> gProjectorVideoTex2 : register(t33);
Texture2D<float4> gProjectorVideoTex3 : register(t34);
Texture2D<float>  gProjectorDepthTex0 : register(t35);
Texture2D<float>  gProjectorDepthTex1 : register(t36);
Texture2D<float>  gProjectorDepthTex2 : register(t37);
Texture2D<float>  gProjectorDepthTex3 : register(t38);

SamplerState           gProjectorClamp    : register(s6);
SamplerComparisonState gProjectorDepthCmp : register(s7);

struct ProjectorSample {
    float2 uv;
    float2 projUv;
    float  depth;
    float  feather;
    bool   valid;
};

float eval_edge_feather(float2 uv, float4 softEdges) {
    // Well inside all four fades, each original saturate already returns one.
    const float4 edgeDistance = float4(uv.x, 1.0f - uv.x, uv.y, 1.0f - uv.y);
    [branch] if (all(edgeDistance > softEdges + 1e-6f)) {
        return 1.0f;
    }
    float fL = softEdges.x > 0.0001f ? saturate(uv.x / softEdges.x) : 1.0f;
    float fR = softEdges.y > 0.0001f ? saturate((1.0f - uv.x) / softEdges.y) : 1.0f;
    float fT = softEdges.z > 0.0001f ? saturate(uv.y / softEdges.z) : 1.0f;
    float fB = softEdges.w > 0.0001f ? saturate((1.0f - uv.y) / softEdges.w) : 1.0f;
    float raw = fL * fR * fT * fB;
    return raw * raw * (3.0f - 2.0f * raw);
}

float eval_waterscreen_dome_mask(float2 uv, float enabled, float maskEdge) {
    if (enabled < 0.5f) {
        return 1.0f;
    }
    // Semicircular fan silhouette anchored along bottom nozzle baseline (uv.y = 1.0, uv.x = 0.5).
    float2 p = float2((uv.x - 0.5f) * 2.0f, 1.0f - uv.y);
    const float edge = clamp(maskEdge, 0.0f, 0.6f);
    const float innerRadius = 1.0f - edge;
    // Keep the original computation around the feather boundary.
    [branch] if (dot(p, p) + 2e-6f < innerRadius * innerRadius) {
        return 1.0f;
    }
    float r = length(p);
    if (r >= 1.0f) {
        return 0.0f;
    }
    if (edge <= 0.0001f) {
        return 1.0f;
    }
    return smoothstep(1.0f, 1.0f - edge, r);
}

ProjectorSample eval_projector_coords(float3 worldPos, GpuProjectorSlot slot) {
    ProjectorSample outCoord;
    outCoord.uv = float2(0.0f, 0.0f);
    outCoord.projUv = float2(0.0f, 0.0f);
    outCoord.depth = 0.0f;
    outCoord.feather = 0.0f;
    outCoord.valid = false;
    float4 clip = mul(slot.worldToClip, float4(worldPos, 1.0f));
    bool ok = isfinite(clip.x) && isfinite(clip.y) && isfinite(clip.z) && isfinite(clip.w);
    [branch] if (ok && clip.w > 0.0f && abs(clip.x) <= clip.w && abs(clip.y) <= clip.w &&
        clip.z >= 0.0f && clip.z <= clip.w) {
        float2 puv = float2(clip.x / clip.w * 0.5f + 0.5f, 0.5f - clip.y / clip.w * 0.5f);
        outCoord.projUv = puv;
        outCoord.depth = clip.z / clip.w;

        // Horizontal / vertical trapezoid keystone warp around frame center.
        float2 c = puv - float2(0.5f, 0.5f);
        float scaleX = max(0.25f, 1.0f + slot.opticsA.z * c.y * 2.0f);
        float scaleY = max(0.25f, 1.0f + slot.opticsA.w * c.x * 2.0f);
        float2 kuv = float2(0.5f + c.x / scaleX, 0.5f + c.y / scaleY);
        if (kuv.x >= 0.0f && kuv.x <= 1.0f && kuv.y >= 0.0f && kuv.y <= 1.0f) {
            float feather = eval_edge_feather(kuv, slot.opticsB);
            float gamma = max(0.5f, slot.opticsC.y);
            // The interior and the completed fade do not need an exponent.
            [branch] if (feather != 1.0f && feather != 0.0f && abs(gamma - 1.0f) > 0.02f) {
                feather = pow(saturate(feather), gamma);
            }
            feather *= eval_waterscreen_dome_mask(kuv, slot.opticsA.x, slot.opticsA.y);
            outCoord.feather = feather;
            outCoord.valid = (feather > 0.0005f) && (outCoord.depth > 0.0001f) && (outCoord.depth < 0.9999f);
            outCoord.uv = float2(0.5f, 0.5f);
            [branch] if (outCoord.valid && slot.params.z < 1.5f) {
                float2 topW = lerp(slot.warp0.xy, slot.warp0.zw, kuv.x);
                float2 botW = lerp(slot.warp1.zw, slot.warp1.xy, kuv.x);
                outCoord.uv = saturate(lerp(topW, botW, kuv.y));
            }
        }
    }
    return outCoord;
}

float eval_chroma_alpha(float4 videoSample, float alphaKeyEnabled, float4 chromaKey) {
    float a = alphaKeyEnabled > 0.5f ? saturate(videoSample.a) : 1.0f;
    if (chromaKey.w > 0.0001f) {
        float dist = length(videoSample.rgb - chromaKey.rgb);
        a *= smoothstep(chromaKey.w * 0.7f, chromaKey.w, dist);
    }
    return a;
}

// targetKind: 0=waterscreen, 1=models, 2=ground
// Evaluates linear HDR contribution across up to 4 active projectors; enforces per-projector water_reflection default OFF.
#define E3D_SAMPLE_PROJ_SLOT(IDX, UV, DIST)                                                                         \
    float4 tex;                                                                                                    \
    [branch] if (slot.params.z > 1.5f) tex = slot.warp0;                                                             \
    else tex = gProjectorVideoTex##IDX.SampleLevel(gProjectorClamp, UV, 0.0f);                                       \
    [branch] if (targetKind != 0u && slot.opticsC.w > 0.01f) {                                                      \
        float blurR = slot.opticsC.w * 0.006f * saturate(abs(DIST - slot.opticsC.z) / max(1.0f, slot.opticsC.z));  \
        if (blurR > 0.0005f) {                                                                                      \
            float4 bSum = tex * 0.4f;                                                                               \
            [branch] if (slot.params.z > 1.5f) {                                                                    \
                [unroll] for (uint tap = 0u; tap < 4u; ++tap) bSum += tex * 0.15f;                                    \
            } else {                                                                                                \
                bSum += gProjectorVideoTex##IDX.SampleLevel(gProjectorClamp, saturate(UV + float2(-blurR, -blurR)), 0.0f) * 0.15f; \
                bSum += gProjectorVideoTex##IDX.SampleLevel(gProjectorClamp, saturate(UV + float2( blurR, -blurR)), 0.0f) * 0.15f; \
                bSum += gProjectorVideoTex##IDX.SampleLevel(gProjectorClamp, saturate(UV + float2(-blurR,  blurR)), 0.0f) * 0.15f; \
                bSum += gProjectorVideoTex##IDX.SampleLevel(gProjectorClamp, saturate(UV + float2( blurR,  blurR)), 0.0f) * 0.15f; \
            }                                                                                                       \
            tex = bSum;                                                                                             \
        }                                                                                                           \
    }

#define E3D_EVAL_PROJ_SLOT(IDX)                                                                                     \
    [branch] if (count > IDX##u && ((slotMask & (1u << IDX##u)) != 0u)) {                                           \
        GpuProjectorSlot slot = uProjectors[IDX];                                                                   \
        float allowTarget = targetKind == 0u ? slot.flags.x : (targetKind == 1u ? slot.flags.y : slot.flags.z);    \
        float bias = slot.params.x;                                                                                 \
        bool mirrorAllowed = (!mirrorPass) || (slot.flags.w > 0.5f);                                                \
        [branch] if (slot.params.z > 0.5f && allowTarget > 0.5f && mirrorAllowed &&                                 \
                     isfinite(bias) && bias >= 0.0f && bias <= 0.002f) {                                            \
            ProjectorSample proj = eval_projector_coords(worldPos, slot);                                           \
            [branch] if (proj.valid) {                                                                              \
                float lit = (targetKind == 0u) ? 1.0f : gProjectorDepthTex##IDX.SampleCmpLevelZero(                 \
                    gProjectorDepthCmp, proj.projUv, max(0.0f, proj.depth - bias));                                 \
                [branch] if (lit > 0.001f) {                                                                        \
                    float3 toProj = slot.opticsD.xyz - worldPos;                                                    \
                    float distSq = dot(toProj, toProj);                                                             \
                    float dist = (hasNormal || (targetKind != 0u && slot.opticsC.w > 0.01f)) ? sqrt(max(distSq, 1e-4f)) : 1.0f; \
                    float nDot = hasNormal ? smoothstep(-0.08f, 0.28f, dot(worldNormal, toProj / dist)) : 1.0f;     \
                    float falloff = slot.opticsC.x / max(0.35f, 1.0f + 0.015f * distSq);                            \
                    E3D_SAMPLE_PROJ_SLOT(IDX, proj.uv, dist)                                                        \
                    float keyA = eval_chroma_alpha(tex, slot.params.w, slot.chroma);                                \
                    totalRadiance += max(tex.rgb, 0.0f) * (keyA * proj.feather * lit * nDot * falloff * slot.params.y); \
                }                                                                                                   \
            }                                                                                                       \
        }                                                                                                           \
    }

)HLSL"
R"HLSL(uint waterscreen_projector_slots(bool mirrorPass) {
    return (uProjHeader.y >> (mirrorPass ? 4u : 0u)) & 15u;
}

float3 eval_video_projector_radiance_normal(float3 worldPos, float3 worldNormal, bool hasNormal, uint targetKind, bool mirrorPass) {
    uint targetBit = 1u << targetKind;
    if ((uProjHeader.z & targetBit) == 0u) {
        return float3(0.0f, 0.0f, 0.0f);
    }
    float3 totalRadiance = float3(0.0f, 0.0f, 0.0f);
    uint count = min(uProjHeader.x, 4u);
    uint slotMask = targetKind == 0u ? waterscreen_projector_slots(mirrorPass) : (targetKind == 1u ? uProjHeader.w : 15u);
    E3D_EVAL_PROJ_SLOT(0)
    E3D_EVAL_PROJ_SLOT(1)
    E3D_EVAL_PROJ_SLOT(2)
    E3D_EVAL_PROJ_SLOT(3)
    return totalRadiance;
}

float3 eval_video_projector_radiance(float3 worldPos, uint targetKind, bool mirrorPass) {
    return eval_video_projector_radiance_normal(worldPos, float3(0.0f, 1.0f, 0.0f), false, targetKind, mirrorPass);
}

// Fine commercial P10-P31.25 micro-LED mesh wall: physical perforated holes, dark wire lattice, glowing SMD diodes, and slim bezel frame.
float4 eval_transparent_video_wall(float2 uv, float brightness, float alphaMask, float4 chromaKey, out bool discarded) {
    float2 su = saturate(uv);
    float2 wallSize = max(uWallDims.xy, float2(0.2f, 0.2f));
    float2 posM = su * wallSize;
    float bezel = min(0.032f, min(wallSize.x, wallSize.y) * 0.025f);
    if (posM.x < bezel || posM.x > wallSize.x - bezel || posM.y < bezel || posM.y > wallSize.y - bezel) {
        discarded = false;
        return float4(0.022f, 0.026f, 0.032f, 1.0f);
    }

    float pitchM = clamp(uWallDims.z, 0.006f, 0.20f);
    float holeRatio = clamp(uWallDims.w, 0.05f, 0.90f);
    float openSide = sqrt(holeRatio);
    float2 cellCoord = posM / pitchM;
    float footprint = max(fwidth(cellCoord.x), fwidth(cellCoord.y));
    float2 sampleUv = float2(0.5f, 0.5f);
    [branch] if (uWallParams.w < 0.5f) {
        float2 cellCenterUv = saturate(((floor(cellCoord) + 0.5f) * pitchM) / wallSize);
        sampleUv = footprint < 0.7f ? cellCenterUv : su;
    }

    float4 tex = gProjectorVideoTex0.SampleLevel(gProjectorClamp, sampleUv, 0.0f);
    float mask = eval_chroma_alpha(tex, alphaMask, chromaKey);
    if (mask <= 0.05f) {
        discarded = true;
        return float4(0.0f, 0.0f, 0.0f, 0.0f);
    }

    float2 cellUv = frac(cellCoord) - 0.5f;
    float openHalf = 0.5f * openSide;
    float holeDist = openHalf - max(abs(cellUv.x), abs(cellUv.y));
    float detailFade = 1.0f - smoothstep(0.45f, 1.35f, footprint);

    // Physical perforated hole interior: discard at close/mid range so sky/water/lights pass through and micro-shadows cast cleanly.
    if (holeDist > 0.0f && detailFade > 0.35f) {
        discarded = true;
        return float4(0.0f, 0.0f, 0.0f, 0.0f);
    }
    discarded = false;

    // Micro-LED diode centered on top horizontal bar of each pitch cell; dark carbon wire lattice elsewhere.
    float2 diodeOff = float2(cellUv.x, cellUv.y - 0.5f * (0.5f + openHalf));
    float barHalf = 0.5f * (0.5f - openHalf);
    float diodeR = length(diodeOff) / max(0.03f, barHalf * 1.15f);
    float diodeGlow = lerp(1.0f - holeRatio * 0.35f, exp(-1.9f * diodeR * diodeR) * 2.25f, detailFade);
    float3 wireTint = float3(0.015f, 0.018f, 0.022f);
    float3 ledCol = max(tex.rgb, 0.0f) * brightness * mask;
    float3 finalRgb = lerp(wireTint, ledCol * diodeGlow + wireTint, saturate(diodeGlow));
    float meshAlpha = lerp(mask * (1.0f - holeRatio * 0.58f), mask, detailFade);
    return float4(finalRgb, saturate(meshAlpha));
}

#define E3D_BEAM_SLOT(IDX)                                                                                          \
    if (slotIdx == IDX##u) {                                                                                        \
        GpuProjectorSlot slot = uProjectors[IDX];                                                                   \
        ProjectorSample proj = eval_projector_coords(worldPos, slot);                                               \
        if (!proj.valid) return float3(0.0f, 0.0f, 0.0f);                                                           \
        float lit = gProjectorDepthTex##IDX.SampleCmpLevelZero(                                                     \
            gProjectorDepthCmp, proj.projUv, max(0.0f, proj.depth - slot.params.x));                                \
        if (lit <= 0.001f) return float3(0.0f, 0.0f, 0.0f);                                                         \
        /* Wide diffuse atmospheric cone scatter (2-tap broad aperture + elliptical vignette so NO ghost image floats in empty sky!) */ \
        float4 tex;                                                                                                 \
        [branch] if (slot.params.z > 1.5f) {                                                                        \
            tex = slot.warp0;                                                                                       \
        } else {                                                                                                    \
            float2 cUv = lerp(proj.uv, float2(0.5f, 0.5f), 0.62f);                                                  \
            float4 t1 = gProjectorVideoTex##IDX.SampleLevel(gProjectorClamp, saturate(cUv + float2(0.16f, 0.12f)), 0.0f); \
            float4 t2 = gProjectorVideoTex##IDX.SampleLevel(gProjectorClamp, saturate(cUv - float2(0.16f, 0.12f)), 0.0f); \
            tex = (t1 + t2) * 0.50f;                                                                                \
        }                                                                                                           \
        float keyA = eval_chroma_alpha(tex, slot.params.w, slot.chroma);                                            \
        float2 rN = (proj.projUv - 0.5f) * 2.0f;                                                                    \
        float coneSoft = smoothstep(1.0f, 0.22f, length(rN)) * smoothstep(0.95f, 0.22f, proj.depth);                \
        return max(tex.rgb, 0.0f) * (keyA * proj.feather * coneSoft * lit * slot.params.y * slot.opticsC.x * 0.42f);\
    }

float3 eval_projector_beam_radiance(uint slotIdx, float3 worldPos) {
    E3D_BEAM_SLOT(0)
    E3D_BEAM_SLOT(1)
    E3D_BEAM_SLOT(2)
    E3D_BEAM_SLOT(3)
    return float3(0.0f, 0.0f, 0.0f);
}
)HLSL";

} // namespace e3d::dx12
