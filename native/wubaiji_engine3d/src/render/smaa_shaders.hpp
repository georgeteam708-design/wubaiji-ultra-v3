#pragma once

namespace e3d::dx12 {

// Three r185 SMAAShader.js (SMAA v2.8 Medium). MIT; see
// assets/output_preview/vendor/three/LICENSE and the notice in SMAAShader.js.
inline constexpr char kSmaaHlsl[] = R"HLSL(
cbuffer SmaaCB : register(b0) {
    float2 uPixelSize;
    float uRestoreHdr;
    float uScRgbWhite;
};
Texture2D<float4> gDiffuse : register(t0);
Texture2D<float4> gAux : register(t1);
Texture2D<float4> gArea : register(t2);
Texture2D<float4> gSearch : register(t3);
SamplerState gLinearClamp : register(s0);
SamplerState gPointClamp : register(s1);

struct SmaaVertex {
    float4 position : SV_Position;
    float2 uv : TEXCOORD0;
};

SmaaVertex vs_smaa(uint id : SV_VertexID) {
    float2 uv = float2((id << 1) & 2u, id & 2u);
    SmaaVertex result;
    result.position = float4(uv.x * 2.0 - 1.0, 1.0 - uv.y * 2.0, 0.0, 1.0);
    result.uv = float2(uv.x, 1.0 - uv.y);
    return result;
}

// Keep Three's bottom-left UV offsets for screen targets. The lookup image
// textures use Texture.flipY=false and keep the PNG row order.
float2 screenUv(float2 glUv) { return float2(glUv.x, 1.0 - glUv.y); }

float4 diffuseAt(float2 uv) {
    return gDiffuse.SampleLevel(gLinearClamp, screenUv(uv), 0.0);
}

float4 auxiliaryAt(float2 uv) {
    return gAux.SampleLevel(gLinearClamp, screenUv(uv), 0.0);
}

float maxDelta(float3 a, float3 b) {
    float3 d = abs(a - b);
    return max(max(d.r, d.g), d.b);
}

float4 ps_smaa_edges(SmaaVertex i) : SV_Target0 {
    float2 x = float2(uPixelSize.x, 0.0);
    float2 y = float2(0.0, uPixelSize.y);
    float3 c = diffuseAt(i.uv).rgb;
    float2 deltas = float2(maxDelta(c, diffuseAt(i.uv - x).rgb),
                           maxDelta(c, diffuseAt(i.uv + y).rgb));
    float2 edges = step(0.1, deltas);
    if (edges.x + edges.y == 0.0) return 0.0;

    float right = maxDelta(c, diffuseAt(i.uv + x).rgb);
    float bottom = maxDelta(c, diffuseAt(i.uv - y).rgb);
    float left2 = maxDelta(c, diffuseAt(i.uv - 2.0 * x).rgb);
    float top2 = maxDelta(c, diffuseAt(i.uv + 2.0 * y).rgb);
    float contrast = max(max(deltas.x, deltas.y), max(max(right, bottom), max(left2, top2)));
    return float4(edges * step(0.5 * contrast, deltas), 0.0, 0.0);
}

float searchLength(float2 edge, float bias) {
    edge.r = bias + edge.r * 0.5;
    return 255.0 * gSearch.SampleLevel(gPointClamp, edge, 0.0).r;
}

float searchX(float2 uv, float end, float direction, float bias) {
    float2 e = float2(0.0, 1.0);
    [loop] for (int i = 0; i < 8; ++i) {
        e = diffuseAt(uv).rg;
        uv.x += 2.0 * direction * uPixelSize.x;
        if (!((uv.x - end) * direction < 0.0 && e.g > 0.8281 && e.r == 0.0)) break;
    }
    uv.x -= 0.25 * direction * uPixelSize.x;
    uv.x -= direction * uPixelSize.x;
    uv.x -= 2.0 * direction * uPixelSize.x;
    uv.x += direction * uPixelSize.x * searchLength(e, bias);
    return uv.x;
}

float searchY(float2 uv, float end, float direction, float bias) {
    float2 e = float2(1.0, 0.0);
    [loop] for (int i = 0; i < 8; ++i) {
        e = diffuseAt(uv).rg;
        uv.y += 2.0 * direction * uPixelSize.y;
        if (!((uv.y - end) * direction > 0.0 && e.r > 0.8281 && e.g == 0.0)) break;
    }
    uv.y -= 0.25 * direction * uPixelSize.y;
    uv.y -= direction * uPixelSize.y;
    uv.y -= 2.0 * direction * uPixelSize.y;
    uv.y += direction * uPixelSize.y * searchLength(e.gr, bias);
    return uv.y;
}

float2 areaWeights(float2 distances, float2 crossings) {
    // SMAA 1x samples subtexture zero. ANGLE uses HLSL round for WebGL2 round.
    float2 pixel = 16.0 * round(4.0 * crossings) + sqrt(abs(distances));
    return gArea.SampleLevel(gLinearClamp, (pixel + 0.5) / float2(160.0, 560.0), 0.0).rg;
}

float4 ps_smaa_weights(SmaaVertex i) : SV_Target0 {
    float2 px = uPixelSize;
    float2 uv = i.uv;
    float2 pixel = uv / px;
    float4 offsetH = uv.xyxy + float4(-0.25, 0.125, 1.25, 0.125) * px.xyxy;
    float4 offsetV = uv.xyxy + float4(-0.125, 0.25, -0.125, -1.25) * px.xyxy;
    float4 end = float4(offsetH.xz, offsetV.yw) + float4(-16.0, 16.0, -16.0, 16.0) * px.xxyy;
    float2 e = diffuseAt(uv).rg;
    float4 weights = 0.0;
    // The vendored GLSL's crossing offset casts ivec2 to float. At the
    // right crossing (1,0) it adds both resolution components, cancelling
    // the separate y subtraction. At the bottom (0,1) it adds neither.
    if (e.g > 0.0) {
        float left = searchX(offsetH.xy, end.x, -1.0, 0.0);
        float right = searchX(offsetH.zw, end.y, 1.0, 0.5);
        float leftCrossing = diffuseAt(float2(left, offsetV.y)).r;
        float rightCrossing = diffuseAt(float2(right + px.x, offsetV.y)).r;
        weights.rg = areaWeights(float2(left, right) / px.x - pixel.x,
                                 float2(leftCrossing, rightCrossing));
    }
    if (e.r > 0.0) {
        float top = searchY(offsetV.xy, end.z, 1.0, 0.0);
        float bottom = searchY(offsetV.zw, end.w, -1.0, 0.5);
        float topCrossing = diffuseAt(float2(offsetH.x, top)).g;
        float bottomCrossing = diffuseAt(float2(offsetH.x, bottom - px.y)).g;
        weights.ba = areaWeights(float2(top, bottom) / px.y - pixel.y,
                                 float2(topCrossing, bottomCrossing));
    }
    return weights;
}

float4 ps_smaa_blend(SmaaVertex i) : SV_Target0 {
    float2 x = float2(uPixelSize.x, 0.0);
    float2 y = float2(0.0, uPixelSize.y);
    float4 a;
    a.xz = auxiliaryAt(i.uv).xz;
    a.y = auxiliaryAt(i.uv - y).g;
    a.w = auxiliaryAt(i.uv + x).a;
    float3 c = diffuseAt(i.uv).rgb;
    if (dot(a, float4(1.0, 1.0, 1.0, 1.0)) >= 1e-5) {
        float2 offset = float2(a.a > a.b ? a.a : -a.b, a.g > a.r ? -a.g : a.r);
        if (abs(offset.x) > abs(offset.y)) {
            offset.y = 0.0;
        } else {
            offset.x = 0.0;
        }
        float s = max(abs(offset.x), abs(offset.y));
        float3 opposite = diffuseAt(i.uv + sign(offset) * uPixelSize).rgb;
        float3 currentLinear = pow(max(c, 0.0), 2.2);
        float3 oppositeLinear = pow(max(opposite, 0.0), 2.2);
        c = pow(max(lerp(currentLinear, oppositeLinear, s), 0.0), 1.0 / 2.2);
    }
    // The DXGI scRGB swapchain takes linear values scaled from SDR white to 80 nits.
    if (uRestoreHdr > 0.5) c = displayRestoreHdr(c) * uScRgbWhite;
    return float4(c, 1.0);
}
)HLSL";

} // namespace e3d::dx12
