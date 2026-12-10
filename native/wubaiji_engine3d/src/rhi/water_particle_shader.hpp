#pragma once

namespace e3d::dx12 {

/* Released Web water_trajectory.js, water_shaders.js and jet_wind.js, using the
   same launch history format as the native emitter. The seed array is procedural. */
inline constexpr char kWaterParticleHlsl[] = R"HLSL(
ByteAddressBuffer gWaterParticleData : register(t2);
StructuredBuffer<CompactWaterBillboard> gCompactWater : register(t2);

cbuffer WaterParticleDrawCB : register(b1) {
    uint waterParticleRanges;
    uint waterParticleTiles;
    float waterParticleKeep;
    uint waterParticleLampCount;
};

cbuffer WaterParticleCullCB : register(b2) {
    uint waterParticleTotalSubmitted;
    uint waterParticleMaxCapacity;
    uint waterParticleDispatchStride;
    uint waterParticlePreserveDark;
    float4 waterProjWsBoundsXZ;
    float4 waterClipPlaneLengthsXY;
    float2 waterClipPlaneLengthsZ;
};

RWStructuredBuffer<CompactWaterBillboard> gOutWaterBillboards : register(u0);
RWByteAddressBuffer gOutWaterArgs : register(u1);

float4 waterParticleRecord(uint row) {
    return asfloat(gWaterParticleData.Load4(row * 16));
}

float dropRandom(uint x) {
    x ^= x >> 16;
    x *= 0x7feb352du;
    x ^= x >> 15;
    x *= 0x846ca68bu;
    x ^= x >> 16;
    return float(x >> 8) * (1.0 / 16777216.0);
}

float dropSequence(uint i, uint high, uint low) {
    // Fractional (i + 0.5) times a Q48 step reproduces the Web slot's sequence
    // without loss of mantissa for large emitter counts or FP64 support.
    uint lowProduct = (i & 65535u) * low;
    uint lowWithHalf = lowProduct + ((high & 1u) << 15) + (low >> 1);
    uint carry = lowWithHalf < lowProduct ? 65536u : 0u;
    uint phase = i * high + (high >> 1) + (i >> 16) * low + (lowWithHalf >> 16) + carry;
    return float(phase) * (1.0 / 4294967296.0);
}

float dropSize(float size, bool slot, bool grain, uint i, float variation) {
    if (!slot) return size * (grain ? 0.63 + 0.40 * variation : 0.7 + 0.6 * variation);
    float cohort = dropSequence(i, 0xc13fa9a9u, 0x02a6u);
    if (cohort < 0.55) return size * (0.26 + 0.10 * variation);
    if (cohort < 0.90) return size * (0.42 + 0.14 * variation);
    return size * (0.62 + 0.16 * variation);
}

struct DropBirth {
    float3 origin;
    float3 velocity;
    float3 side;
    float speed;
    float spread;
    float nozzleY;
};

DropBirth waterDropBirth(uint column, uint history, float3 seed, uint kind, uint outlet) {
    uint row = history + 3 * column;
    float4 motion = waterParticleRecord(row);
    float4 origin = waterParticleRecord(row + 1);
    DropBirth b = (DropBirth)0;
    b.origin = origin.xyz;
    b.nozzleY = origin.y;
    b.spread = origin.w;
    b.speed = motion.w;
    if (b.speed < 0.05) return b;
    float3 dir = normalize(motion.xyz);
    if (outlet != 0) {
        b.origin = waterParticleRecord(outlet).xyz;
        dir = waterParticleRecord(outlet + 1).xyz;
    }
    float baseAxial = 0.97 + 0.06 * seed.z;
    if (b.spread < 0.0) {
        float3 born = waterParticleRecord(row + 2).xyz;
        float3 slot = born - dot(born, dir) * dir;
        if (dot(born, born) <= 0.25 || dot(slot, slot) < 1e-6) {
            slot = cross(dir, abs(dir.z) < 0.95 ? float3(0, 0, 1) : float3(1, 0, 0));
        }
        slot = normalize(slot);
        float thicknessJitter = (kind == 6u) ? 0.14 : 0.05;
        b.side = slot * (seed.x * 2.0 - 1.0) + cross(dir, slot) * ((seed.y - 0.5) * thicknessJitter);
        b.velocity = normalize(dir + b.side * abs(b.spread)) * b.speed * baseAxial;
        return b;
    }
    float3 t1 = normalize(cross(dir, abs(dir.y) < 0.95 ? float3(0, 1, 0) : float3(1, 0, 0)));
    float sine, cosine;
    sincos(seed.x * 6.2831853, sine, cosine);
    b.side = cosine * t1 + sine * cross(dir, t1);
    float sideGain = abs(b.spread) * seed.y;
    if (kind == 2) {
        float opening = smoothstep(0.14, 0.32, abs(b.spread));
        b.side *= 0.97 + 0.06 * seed.y;
        sideGain = abs(b.spread) * lerp(1.0, 1.5, opening);
    }
    if (kind == 1 || kind == 3) {
        sideGain *= 0.18;
        baseAxial = 0.995 + 0.010 * seed.z;
    }
    b.velocity = dir * b.speed * baseAxial + b.side * (sideGain * b.speed);
    return b;
}

float3 waterDropWind(float age, float3 seed, uint head, uint historyLength, uint windBase, float2 wind) {
    if (age <= 0.0 || dot(wind, wind) < 0.0025) return float3(0, 0, 0);
    uint born = uint(floor(float(head) - age * 30.0 + 0.5) + historyLength * 8) % historyLength;
    float4 a0 = waterParticleRecord(windBase + 2 * head);
    float4 a1 = waterParticleRecord(windBase + 2 * head + 1);
    float4 b0 = waterParticleRecord(windBase + 2 * born);
    float4 b1 = waterParticleRecord(windBase + 2 * born + 1);
    float2 total = a0.xy - b0.xy;
    float2 g0 = a0.zw - exp(-age / 0.5) * b0.zw;
    float2 g1 = a1.xy - exp(-age / 1.2) * b1.xy;
    float2 g2 = a1.zw - exp(-age / 3.0) * b1.zw;
    float tau = seed.z < 0.7 ? lerp(3.0, 2.2, seed.z / 0.7) : lerp(1.2, 0.4, (seed.z - 0.7) / 0.3);
    float2 lag = tau < 1.2 ? lerp(g0, g1, (tau - 0.5) / 0.7) : lerp(g1, g2, (tau - 1.2) / 1.8);
    float2 drift = total - lag + (seed.xy - 0.5) * length(total) * 0.25 * (1.0 - smoothstep(0.6, 2.2, tau));
    return float3(drift.x, 0.0, drift.y);
}

float3 waterDropPosition(DropBirth birth, float age, float apex, float breakup, float3 wind) {
    float x = 0.12 * age;
    float drift = (1.0 - exp(-x)) / 0.12;
    float height = birth.velocity.y * age - 4.905 * age * age;
    if (birth.spread < 0.0) {
        if (x < 0.05) drift = age * (1.0 - x * 0.5 + x * x / 6.0 - x * x * x / 24.0);
        float gravity = x < 0.05 ? age * age * (0.5 - x / 6.0 + x * x / 24.0 - x * x * x / 120.0)
                                 : (age - drift) / 0.12;
        height = birth.velocity.y * drift - 9.81 * gravity;
    }
    float over = max(0.0, age - apex * 0.85);
    return birth.origin + float3(birth.velocity.x * drift, height, birth.velocity.z * drift) + wind
        + birth.side * (over * over * breakup);
}

float3 waterDropLight(float3 pos, uint offset, uint count, float4 lampParams, float response) {
    float3 ambient = uMiscFlags.y > 0.5 ? float3(0, 0, 0) :
        lerp(float3(0.09, 0.10, 0.13), float3(0.012, 0.016, 0.026), uSkyLowerNight.w);
    float3 light = float3(0, 0, 0);
    for (uint base = 0; base < count; base += 4) {
        float4 idx4 = waterParticleRecord(offset + (base >> 2));
        [unroll] for (uint lane = 0; lane < 4; ++lane) {
            if (base + lane >= count) break;
            uint index = uint(idx4[lane]);
            if (index >= waterParticleLampCount) continue;
            GpuLamp lamp = gLamps[index];
            if (lamp.dirFlags.w > 1.5) {
                light += lamp.colorIntensity.xyz * (lamp.colorIntensity.w * response);
                continue;
            }
            float3 delta = pos - lamp.posRadius.xyz;
            float distance2 = dot(delta, delta);
            float radius = max(lamp.posRadius.w, lampParams.w);
            float irradiance = lamp.colorIntensity.w * response / (1.0 + distance2 + radius * radius);
            float intensity = irradiance * 0.25;
            if (lamp.dirFlags.w > 0.5) {
                float cosOuter = lamp.coneRange.x >= -1.5 ? lamp.coneRange.x : lampParams.y;
                float cosInner = lamp.coneRange.x >= -1.5 ? lamp.coneRange.y : lampParams.z;
                float dist = sqrt(distance2);
                float projection = dot(delta, lamp.dirFlags.xyz);
                float farRadius = radius * 2.0 + 0.001;
                if (dist >= farRadius && projection <= cosOuter * dist) continue;
                float cone = smoothstep(cosOuter, cosInner, projection / max(1e-6, max(dist, radius)));
                intensity = irradiance * lerp(1.0, cone, smoothstep(radius, farRadius, dist));
            }
            light += lamp.colorIntensity.xyz * intensity;
        }
    }
    return ambient + light / (1.0 + 0.90 * max(light.r, max(light.g, light.b)));
}
)HLSL" R"HLSL(
bool eval_water_particle(uint instanceId, bool frustumCull, out GpuWaterBillboard wb) {
    wb = (GpuWaterBillboard)0;
    float4 clock = waterParticleRecord(0);
    float4 field = waterParticleRecord(1);
    float4 lampParams = waterParticleRecord(2);
    uint tile = instanceId / 128;
    uint range = gWaterParticleData.Load(waterParticleTiles * 16 + tile * 4);
    uint4 draw = gWaterParticleData.Load4((waterParticleRanges + range) * 16);
    [loop] while (instanceId >= draw.w) {
        ++range;
        draw = gWaterParticleData.Load4((waterParticleRanges + range) * 16);
    }
    float4 emitter = waterParticleRecord(draw.x);
    float4 offsets = waterParticleRecord(draw.x + 1);
    uint outlets = uint(waterParticleRecord(draw.x + 2).x);
    uint index = draw.y + instanceId - draw.z;
    uint kind = uint(emitter.y);
    uint hashSeed = index ^ ((uint(emitter.w) + 1u) * 0x9e3779b9u);
    float3 seed = float3(dropRandom(hashSeed ^ 0x9f9159a9u), dropRandom(hashSeed ^ 0xfab74bb7u), dropRandom(hashSeed ^ 0x4e6d81e3u));
    if (frac(seed.z * 97.0) >= waterParticleKeep) return false;
    bool waterscreen = kind == 6u;
    if (kind == 2 || kind == 4 || waterscreen) seed.x = dropSequence(index, 0x9e3779b9u, 0x7f4au);
    float phase = (float(index) + dropRandom(hashSeed ^ 0x580f79c9u) * 0.5) / emitter.x;
    float age = frac(waterParticleRecord(3).x / clock.x + phase) * clock.x;
    float coordinate = min(clock.y, clock.y - age * 30.0 + clock.w);
    float lower = floor(coordinate);
    uint histLen = uint(clock.z);
    uint column = uint(lower + clock.z * 8.0) % histLen;
    uint outlet = outlets > 0 ? uint(offsets.w) + 2 * (index % outlets) : 0;
    DropBirth birth = waterDropBirth(column, uint(offsets.x), seed, kind, outlet);
    if (birth.speed < 0.05 || emitter.z <= 0.0) return false;
    float blend = frac(coordinate);
    if (blend > 0.0) {
        DropBirth next = waterDropBirth((column + 1) % histLen, uint(offsets.x), seed, kind, outlet);
        if (next.speed >= 0.05) {
            birth.origin = lerp(birth.origin, next.origin, blend);
            birth.velocity = lerp(birth.velocity, next.velocity, blend);
            birth.side = lerp(birth.side, next.side, blend);
            birth.speed = lerp(birth.speed, next.speed, blend);
            birth.spread = lerp(birth.spread, next.spread, blend);
            birth.nozzleY = lerp(birth.nozzleY, next.nozzleY, blend);
        }
    }
    bool fan = birth.spread < 0.0 || waterscreen;
    bool film = fan || kind == 2;
    bool compact = !fan && (kind == 1 || kind == 3);
    float upward = max(0.0, birth.velocity.y);
    float apex = fan ? log(1.0 + 0.12 * upward / 9.81) / 0.12 : upward / 9.81;
    float breakup = compact ? 0.0 : (0.4 * abs(birth.spread) + 0.02) * (0.5 + seed.z);
    float3 wind = waterDropWind(age, seed, uint(clock.y), histLen, uint(lampParams.x), field.yz);
    float3 head = waterDropPosition(birth, age, apex, breakup, wind);
    if (head.y < field.x) return false;
    float landing = (birth.velocity.y + sqrt(birth.velocity.y * birth.velocity.y +
        2.0 * 9.81 * max(0.0, birth.nozzleY - field.x))) / 9.81;
    float lifetime = fan ? max(0.25, landing + 0.15) : 2.0 * apex + 0.35;
    float life = saturate(age / lifetime);
    if (life >= 1.0) return false;

    float falling = smoothstep(0.0, 0.5, age - apex);
    float alpha = smoothstep(0.0, (film || waterscreen) ? 0.07 : 0.03, age) * (1.0 - smoothstep(0.82, 1.0, life)) *
        (0.75 + 0.25 * seed.y) * (1.0 - 0.3 * falling);
    if (alpha <= 0.0035) return false;

    if (frustumCull) {
        float4 hc = mul(uViewProj, float4(head, 1.0));
        float maxR = 0.045 * birth.speed + emitter.z * 3.5 + 0.35;
        float padW = maxR + 0.02 * max(abs(hc.w), 1.0);
        const float4 clipXY = float4(hc.w + hc.x, hc.w - hc.x, hc.w + hc.y, hc.w - hc.y);
        const float2 clipZ = float2(hc.z, hc.w - hc.z);
        if (any(clipXY < -padW * waterClipPlaneLengthsXY) || any(clipZ < -padW * waterClipPlaneLengthsZ)) {
            return false;
        }
    }

    float3 lit = waterDropLight(head, uint(offsets.y), uint(offsets.z), lampParams, field.w);
    float left = 1.0 - life;
    float3 color = lit * 0.34 * (0.55 + 0.45 * min(1.0, left * 1.4)) * (0.4 + 0.6 * left);
    if (film) {
        if (uMiscFlags.y < 0.5) lit += float3(0.32, 0.35, 0.38) * (1.0 - uSkyLowerNight.w);
        color = lit * 0.58 * (0.7 + 0.3 * left);
    } else if (compact) {
        color *= 1.35 * lerp(1.0, 0.25 + 1.5 * frac(seed.y * 7.13), 0.6);
    }
    float diameter = kind == 3 ? 1.68 : kind == 1 ? 1.12 : 1.0;
    float size = dropSize(emitter.z * diameter, fan, compact || kind == 2, index, dropRandom(hashSeed ^ 0x381bbb67u));
    size *= (1.0 + 0.6 * life) * rsqrt(waterParticleKeep);
    if (waterscreen) {
        size *= 2.35 * (0.85 + 0.85 * life);
        alpha *= 0.42 * (0.82 + 0.18 * sin(age * 4.5 + seed.x * 6.2831853));
    } else if (film) {
        size *= lerp(1.58, 1.00, smoothstep(0.0, 0.065, age));
    }
    float streakScale = 1.0;
    [branch] if (uFxViewport.w > 0.5 && uFxViewport.w < 1.5 && !waterscreen) {
        // Fine spray separates with flight age while the ribbon carries the continuous rising stream.
        // The phase belongs to the emitter and follows flight age, so neighboring droplets do not blink independently.
        float emitterPhase = float((uint(emitter.w) * 17u) % 37u) * (6.2831853 / 37.0);
        float density = 0.5 + 0.5 * sin(uCamPosTime.w * 1.8 + emitterPhase - age * 4.1);
        float largeDrop = smoothstep(0.48, 0.88, seed.z);
        float separated = smoothstep(max(0.035, 0.66 * apex), apex + 0.42, age);
        bool hasRibbon = kind == 0u || kind == 2u || kind == 5u;
        float airy = lerp(0.67, 0.95, density * 0.42 + largeDrop * 0.58);
        alpha *= lerp(hasRibbon ? 0.67 : 0.79, airy, separated);
        size *= lerp(1.12, 1.42, largeDrop) * lerp(1.0, 0.89, separated);
        // Keep the simulation trajectory. Bound the projected streak at high speeds to a soft bead.
        float speed = max(1.0, length(birth.velocity + float3(0.0, -9.81 * age, 0.0)));
        float exposure = film ? 0.018 : (compact ? 0.0225 : 0.045);
        float beadAspect = lerp(2.35, 1.30, separated);
        streakScale = min(0.76, size * beadAspect / (speed * exposure));
    }
    bool inProjWs = (waterParticlePreserveDark != 0u) &&
        head.x >= waterProjWsBoundsXZ.x && head.x <= waterProjWsBoundsXZ.z &&
        head.z >= waterProjWsBoundsXZ.y && head.z <= waterProjWsBoundsXZ.w;
    if (frustumCull && !(film && inProjWs && alpha > 0.38) && !waterscreen) {
        float vz = max(0.2, -mul(uView, float4(head, 1.0)).z);
        float floorFactor = (film || compact) ? 1.9 : 1.6;
        float effW = max(size, uClipReflParams.w * floorFactor * vz);
        float coverage = size / max(1e-6, effW);
        float peakRgb = max(color.r, max(color.g, color.b));
        if (uFxViewport.w > 0.5 && uFxViewport.w < 1.5 && uMiscFlags.y < 0.5)
            peakRgb = max(peakRgb, 0.14 + 0.30 * saturate(uSkyUpperDay.w));
        if (peakRgb * coverage * alpha <= 3.5e-4) {
            return false;
        }
    }
    float streak = waterscreen ? 0.010 : (film ? 0.018 : (compact ? 0.0225 : 0.045));
    float3 tail = waterDropPosition(birth, max(0.0, age - streak * streakScale), apex, breakup, wind);
    float crown = 1.0;
    if (compact) {
        float agePhase = age / max(0.05, apex);
        crown = 1.25 * (1.0 + 0.25 * smoothstep(0.72, 1.0, agePhase) * (1.0 - smoothstep(1.05, 1.35, agePhase)));
    }
    wb.headSize = float4(head, size);
    wb.tailAlpha = float4(tail, alpha);
    wb.colorStyle = float4(color, waterscreen ? 4.0 : (film ? 2.0 : compact ? 1.0 : 0.0));
    wb.velocityAndCrown.w = crown;
    return true;
}

WaterVsOut vs_water_particles(uint vertexId : SV_VertexID, uint instanceId : SV_InstanceID) {
    GpuWaterBillboard wb;
    if (!eval_water_particle(instanceId, false, wb)) {
        WaterVsOut hidden = (WaterVsOut)0;
        hidden.pos = float4(2.0, 2.0, 2.0, 1.0);
        return hidden;
    }
    return water_billboard_vertex(vertexId < 3 ? vertexId : 5, wb, false);
}

WaterVsOut vs_water_particles_compact(uint vertexId : SV_VertexID, uint instanceId : SV_InstanceID) {
    CompactWaterBillboard cb = gCompactWater[instanceId];
    GpuWaterBillboard wb;
    float size = f16tof32(cb.sizeStyle & 0xFFFFu);
    float3 tailDelta = float3(
        f16tof32(cb.packed.x & 0xFFFFu),
        f16tof32(cb.packed.x >> 16),
        f16tof32(cb.packed.y & 0xFFFFu));
    float alpha = f16tof32(cb.packed.y >> 16);
    float3 color = float3(
        f16tof32(cb.packed.z & 0xFFFFu),
        f16tof32(cb.packed.z >> 16),
        f16tof32(cb.packed.w & 0xFFFFu));
    float crown = f16tof32(cb.packed.w >> 16);
    wb.headSize = float4(cb.head, size);
    wb.tailAlpha = float4(cb.head + tailDelta, alpha);
    wb.colorStyle = float4(color, float(cb.sizeStyle >> 16));
    wb.velocityAndCrown = float4(0.0, 0.0, 0.0, crown);
    return water_billboard_vertex(vertexId < 3 ? vertexId : 5, wb, false);
}

[numthreads(1, 1, 1)]
void cs_water_particles_reset_args(uint3 tid : SV_DispatchThreadID) {
    gOutWaterArgs.Store4(0, uint4(4u, 0u, 0u, 0u));
}

groupshared uint gsWaterCullCount;
groupshared uint gsWaterCullBase;

[numthreads(256, 1, 1)]
void cs_water_particles_cull(uint3 tid : SV_DispatchThreadID, uint gidx : SV_GroupIndex) {
    if (gidx == 0) {
        gsWaterCullCount = 0;
        gsWaterCullBase = 0;
    }
    GroupMemoryBarrierWithGroupSync();
    uint instanceId = tid.x + tid.y * waterParticleDispatchStride;
    GpuWaterBillboard wb;
    bool emit = false;
    if (instanceId < waterParticleTotalSubmitted) {
        emit = eval_water_particle(instanceId, true, wb);
    }
    uint localIdx = 0;
    if (emit) {
        InterlockedAdd(gsWaterCullCount, 1u, localIdx);
    }
    GroupMemoryBarrierWithGroupSync();
    if (gidx == 0 && gsWaterCullCount > 0) {
        gOutWaterArgs.InterlockedAdd(4u, gsWaterCullCount, gsWaterCullBase);
    }
    GroupMemoryBarrierWithGroupSync();
    if (emit) {
        uint dst = gsWaterCullBase + localIdx;
        if (dst < waterParticleMaxCapacity) {
            float3 td = wb.tailAlpha.xyz - wb.headSize.xyz;
            uint styleInt = uint(wb.colorStyle.w + 0.5);
            CompactWaterBillboard cb;
            cb.head = wb.headSize.xyz;
            cb.sizeStyle = f32tof16(wb.headSize.w) | (styleInt << 16);
            cb.packed = uint4(
                f32tof16(td.x) | (f32tof16(td.y) << 16),
                f32tof16(td.z) | (f32tof16(wb.tailAlpha.w) << 16),
                f32tof16(wb.colorStyle.r) | (f32tof16(wb.colorStyle.g) << 16),
                f32tof16(wb.colorStyle.b) | (f32tof16(wb.velocityAndCrown.w) << 16));
            gOutWaterBillboards[dst] = cb;
        }
    }
}
)HLSL";

} // namespace e3d::dx12
