// stage_weather = rain, snow, wind and fog. Opaque passes keep glTF depth and shadows.
global uniform vec4 stage_weather;
global uniform float stage_daylight;
uniform bool quay;
uniform int finish = 0;
uniform vec3 terrain = vec3(0.0, 100.0, 0.0);
uniform int detail = 0;
uniform vec4 tint : source_color = vec4(1.0);
uniform vec4 glow_color : source_color;
uniform float power;
uniform float rough;
uniform float metal;
uniform bool painted;
uniform bool packed_pbr;
uniform bool occlusion;
uniform float ao_light;
uniform float depth_scale;
uniform sampler2D paint : source_color, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D orm : hint_default_white, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D relief : hint_normal, filter_linear_mipmap_anisotropic, repeat_enable;

const int FOLIAGE = 1;
const int WINDOW = 2;
const int BEACON = 3;
const int FALLS = 4;
const int LAVA = 5;
const int CRYSTAL = 6;
const int CLIFF = 1;
const int SUMMIT = 2;
const int CRAG = 3;
const int MASONRY = 4;
const int COPPER = 5;
const int GILT = 6;
const int GLACIER = 7;
const int DRUM = 8;
const int TOWER = 9;
const int ROAD = 10;

#ifndef LIVING_MOTION
#include "res://living/skyline.gdshaderinc"
#endif

// A continuous metre-space field across split normals and UV islands.
// No noise texture, CPU readback or time-varying grain on stationary rocks.
float fault(vec2 p) {
    vec2 cell = floor(p);
    vec2 t = fract(p);
    t = t * t * (3.0 - 2.0 * t);
    vec4 x = fract((cell.x + vec4(0.0, 1.0, 0.0, 1.0)) * 0.1031);
    vec4 y = fract((cell.y + vec4(0.0, 0.0, 1.0, 1.0)) * 0.11369);
    vec4 seed = (x + 19.19) * (y + 7.21) + x * y;
    vec4 values = fract(seed * (x + y + 1.0));
    vec2 row = mix(values.xz, values.yw, t.x);
    return mix(row.x, row.y, t.y);
}

varying vec3 place;
varying float slope;
varying vec3 face_axis;

void vertex() {
    // Positions remain in authored metres as the basin scales for large shows.
    slope = normalize(MODEL_NORMAL_MATRIX * NORMAL).y;
    face_axis = NORMAL;
    if (finish == SUMMIT) {
        // Fixed shared boundary at the foot of the range. Recut the silhouette
        // in three scales and keep the construction ring and shoreline intact.
        vec2 q = VERTEX.xz;
        float ridge = smoothstep(4.0, 32.0, VERTEX.y) * smoothstep(173.0, 220.0, length(q));
        float spur = 0.5 - abs(1.0 - 2.0 * fault(q * 0.047 + 19.0));
        float split = fault(q * 0.174 - 7.0) - 0.5;
        VERTEX.y += ridge * (spur * 10.0 + split * 5.4 + 11.0 * (fault(q * 0.016) - 0.53));
        VERTEX.xz += vec2(split, spur) * (2.6 * ridge);
    }
    place = VERTEX;
    #ifdef LIVING_MOTION
    if (detail == FOLIAGE) {
        float breeze = dot(place.xz, vec2(0.215, 0.128)) - TIME * 1.37;
        float gust = sin(breeze) * 0.73 + sin(1.86 * breeze + place.y * 0.7) * 0.27;
        float branch = smoothstep(0.0, 6.0, place.y);
        float needles = smoothstep(0.0, 0.025, COLOR.g - COLOR.r);
        float sway = (0.04 + stage_weather.z * 0.19) * branch * mix(0.24, 1.0, needles);
        VERTEX.xz += vec2(1.0, 0.36) * (sway * gust);
    } else if (detail == FALLS) {
        float veil = sin(place.x * 0.63 + place.y * 0.95 + 3.1 * TIME);
        VERTEX.x += (0.025 + 0.065 * stage_weather.z) * veil;
    }
    #endif
}

// Overlay glTF normal detail from a smaller, offset sample of the same scan.
// Keep the main UV relief; the secondary slope vanishes smoothly at distance.
vec3 relief_layer(vec3 broad, vec3 fine, float weight) {
    vec2 a = broad.xy * 2.0 - 1.0;
    vec2 b = fine.xy * 2.0 - 1.0;
    vec3 n = normalize(vec3(a + b * weight, sqrt(max(0.03, 1.0 - dot(a, a)))));
    return 0.5 + 0.5 * n;
}

// Mikkelsen's surface gradient in view space. Derive the unfiltered
// displacement first so no second-order screen derivatives are needed.
vec3 stone_normal(vec3 pos, vec3 n, float height, float coverage) {
    vec3 dx = dFdx(pos);
    vec3 dy = dFdy(pos);
    vec3 across = cross(dy, n);
    vec3 along = cross(n, dx);
    float area = dot(dx, across);
    vec3 gradient = across * dFdx(height) + along * dFdy(height);
    gradient *= sign(area) / max(abs(area), 1e-9);
    return normalize(n - gradient * coverage / max(1.0, 2.5 * length(gradient)));
}

void fragment() {
    vec3 base = tint.rgb * COLOR.rgb;
    if (painted) {
        base *= texture(paint, UV).rgb;
    }
    vec3 channels = vec3(1.0);
    if (packed_pbr) {
        channels = texture(orm, UV).rgb;
    }
    // Opaque quay meshes store sky visibility in their vertex alpha.
    // This must not enable transparency or shadow the direct sun twice.
    float access = occlusion ? channels.r : 1.0;
    if (quay) access *= clamp(COLOR.a, 0.19, 1.0);
    AO = access;
    AO_LIGHT_AFFECT = occlusion ? ao_light : (quay ? 0.08 : 0.0);
    if (!FRONT_FACING) {
        NORMAL = -NORMAL;
    }
    vec3 normal_sample = vec3(0.5, 0.5, 1.0);
    if (depth_scale > 0.0) {
        normal_sample = texture(relief, UV).rgb;
    }
    float depth = depth_scale;
    float grain = rough * channels.g;
    float metallic = metal * channels.b;
    vec3 glow = glow_color.rgb * power;
    float daylight = smoothstep(0.05, 0.94, stage_daylight);
    float shore = 0.0;
    #ifndef LIVING_MOTION
    vec2 plane = vec2(place.x * 0.78 + place.z * 0.63, place.y - 0.36 * place.z);
    if (finish == TOWER) {
        harbour_windows(UV, daylight, base, grain, metallic, glow);
    } else if (finish == ROAD) {
        harbour_streets(UV, daylight, base, glow);
    } else if (finish == CLIFF || finish == SUMMIT || finish == CRAG || finish == GLACIER) {
        bool hill = finish == SUMMIT;
        // Tilt bedding relative to the terrain, and break up bands with the
        // original scanned cavities rather than painting stripes on the mesh.
        float footprint = length(fwidth(place));
        float near_weight = 1.0 - smoothstep(0.065, 0.42, footprint);
        float macro = fault(plane * (hill ? 0.033 : 0.117));
        float fleck = fault(plane * (hill ? 0.165 : 0.72) + macro);
        float feldspar = mix(fleck, channels.g, 0.38);
        float heights = place.y + dot(place.xz, vec2(0.096, 0.053)) + 1.63 * macro + 0.23 * fleck;
        float deposit = fault(vec2(plane.x * 0.12, heights * (hill ? 0.34 : 1.21)));
        float seam = (1.0 - smoothstep(0.12, 0.36, deposit + 0.23 * (channels.r - 0.72)));
        float patina = smoothstep(0.39, 0.86, macro + 0.26 * (fleck - 0.5));
        float bright = 0.79 + 0.40 * deposit + 0.14 * (feldspar - 0.46);
        base *= mix(vec3(0.89, 0.95, 1.04), vec3(1.10, 1.015, 0.91), patina);
        base *= bright * (1.0 - seam * 0.29);
        grain = clamp(grain * 0.75 + 0.22 + 0.14 * (deposit - 0.5) + 0.07 * seam, 0.49, 0.98);
        if (depth_scale > 0.0) {
            vec2 chipped = UV * 3.67 + vec2(0.374, 0.763);
            vec3 flakes = texture(relief, chipped).rgb;
            normal_sample = relief_layer(normal_sample, flakes, 0.52 * near_weight);
            depth *= 0.92 + 0.22 * near_weight + 0.11 * seam;
            // Retain mineral colour in larger features, with a second finer
            // wavelength for the broken aggregate between them.
            float pebble = dot(texture(paint, chipped).rgb, vec3(0.30, 0.54, 0.16));
            base *= 1.0 + (pebble - 0.39) * near_weight * 0.41;
        }
        if (hill) {
            // Recover the fragment-scale inclination of the recut peaks.
            vec3 gradient = cross(dFdx(VERTEX), dFdy(VERTEX));
            vec3 face = gradient * inversesqrt(max(1e-15, dot(gradient, gradient)));
            vec3 plane_normal = face * sign(dot(face, NORMAL));
            NORMAL = normalize(mix(NORMAL, plane_normal, 0.28));
            float upward = (INV_VIEW_MATRIX * vec4(NORMAL, 0.0)).y;
            float drifts = smoothstep(terrain.y - 9.0, terrain.y + 4.0,
                place.y + 9.0 * (macro - 0.5) + 6.0 * (deposit - 0.5));
            float snow = smoothstep(0.21, 0.73, upward + 0.5 * (fleck - 0.5)) * drifts;
            base = mix(base, vec3(0.72, 0.785, 0.86) * (0.77 + 0.23 * channels.r), snow * 0.73);
            grain = mix(grain, 0.83, snow);
            depth *= 1.0 - 0.34 * snow;
        } else if (finish == GLACIER) {
            float blue = smoothstep(0.18, 0.76, 1.0 - slope + 0.16 * macro);
            base *= mix(vec3(1.09), vec3(0.63, 0.92, 1.19), blue);
            grain = mix(grain, 0.31, blue * 0.74);
        } else {
            float bench = smoothstep(0.24, 0.88, slope + 0.72 * (fleck - 0.49));
            float moss = bench * smoothstep(0.25, 0.64, macro) * terrain.x;
            moss *= smoothstep(0.4, 2.0, place.y);
            base = mix(base, base * vec3(0.69, 0.97, 0.47) + vec3(0.016, 0.037, 0.005), moss);
            float line = place.y - 0.62 * (fleck - 0.45) - 0.29 * (deposit - 0.5);
            shore = terrain.z * (1.0 - smoothstep(0.18, 1.41, line));
            float salt = terrain.z * (1.0 - smoothstep(0.016, 0.186, abs(line - 0.96)));
            base = mix(base, vec3(0.58, 0.55, 0.44), salt * 0.20 * feldspar);
            base *= mix(vec3(1.0), vec3(0.56, 0.69, 0.73), shore);
            grain = mix(grain, 0.20 + 0.17 * deposit, shore);
        }
    } else if (finish == MASONRY || finish == DRUM || finish == COPPER || finish == GILT) {
        float rain = fault(plane * vec2(1.37, 0.286));
        float wear = fault(plane * vec2(4.92, 1.83) + rain);
        float polish = 0.29 * (rain - 0.5) + 0.15 * (wear - 0.5);
        if (finish == GILT || finish == COPPER) {
            grain = clamp(grain - 0.048 + polish * 0.51, 0.20, 0.75);
            base *= 1.09 - 0.36 * polish;
            if (finish == COPPER) {
                // Keep a broad patina at night without mirror-black oxide.
                base = mix(base, vec3(0.209, 0.246, 0.213), 0.09);
                metallic *= 0.91;
                grain = max(0.32, grain);
            }
        } else {
            base *= (1.11 + 0.36 * polish) * vec3(1.0, 1.028, 1.068);
            grain = clamp(grain - 0.12 + 0.37 * polish, 0.45, 0.98);
            depth *= 0.79;
            if (!painted) {
                // Architects' ashlar for the original unwrapped columns and
                // terrace slabs. Align the courses to gravity on upright faces.
                vec3 axis = abs(face_axis);
                vec2 wall = vec2(axis.x > axis.z ? place.z : place.x, place.y);
                vec2 q = (axis.y > max(axis.x, axis.z) ? place.xz : wall) * vec2(1.12, 2.24);
                vec2 pixel = min(fwidth(q), vec2(1.0));
                q.x += 0.5 * mod(floor(q.y), 2.0);
                vec2 mortar = abs(fract(q) - 0.5);
                vec2 line = smoothstep(vec2(0.478, 0.457) - pixel * 0.46,
                                       vec2(0.5) + pixel * 0.46, mortar);
                float joints = max(line.x, line.y);
                float resolve = 1.0 - smoothstep(0.06, 0.42, max(pixel.x, pixel.y));
                float porosity = fault(plane * 17.0 + wear) - 0.5;
                float variation = fault(floor(q) + vec2(1.0, 52.0)) - 0.5;
                vec2 edge = smoothstep(vec2(0.458, 0.416), vec2(0.5), mortar);
                float height = porosity * 0.004 - max(edge.x, edge.y) * 0.012;
                NORMAL = stone_normal(VERTEX, NORMAL, height, resolve);
                base *= 1.0 + resolve * (-0.41 * joints + 0.16 * variation + 0.115 * porosity);
                grain = clamp(grain + resolve * (joints * 0.17 + 0.12 * porosity), 0.27, 1.0);
            }
            if (finish == DRUM) {
                float glass = 1.0 - smoothstep(0.009, 0.036, COLOR.r);
                glass *= 1.0 - smoothstep(0.3, 0.89, abs(slope));
                grain = mix(grain, 0.193, glass);
                float pane = dot(place.xz, vec2(0.74, 0.56));
                float rooms = fault(vec2(pane * 1.23, place.y * 1.05));
                float brass = abs(fract(place.y * 0.879) - 0.5);
                float strip = 1.0 - smoothstep(0.011, 0.047, brass);
                float inside = mix(0.30, 1.17, rooms) * (1.0 - strip * 0.51);
                inside *= mix(0.37, 1.0, smoothstep(25.5, 29.0, place.y));
                glow += vec3(1.0, 0.51, 0.176) * mix(1.49, 0.043, daylight) * glass * inside;
            }
        }
    }
    #endif
    #ifdef LIVING_MOTION
    if (detail == FOLIAGE) {
        vec2 branch = vec2(place.x - place.z * 0.75, place.y + place.z * 0.47);
        float needles = fault(branch * 14.5);
        float branch_tips = fault(branch * 4.0 + needles * 0.31);
        float reach = 1.0 - smoothstep(0.045, 0.24, length(fwidth(place)));
        float bud = reach * ((needles - 0.5) + (branch_tips - 0.5));
        base *= 1.11 + 0.71 * bud;
        base += vec3(0.029, 0.038, 0.009) * smoothstep(0.04, 0.86, slope + 0.69 * bud);
        grain = clamp(rough - 0.06 + 0.22 * bud, 0.42, 0.95);
        NORMAL = normalize(NORMAL + mat3(VIEW_MATRIX) * vec3(0.36 * bud, 0.21 * bud, 0.04));
    } else if (detail == FALLS) {
        // Advect white strands down the face. Filter fine bands as the camera recedes.
        float lane = dot(place.xz, vec2(3.25, 1.47));
        float flow = place.y * 1.25 + TIME * 5.6 + 0.83 * sin(lane);
        float resolve = 1.0 / (1.0 + 1.8 * fwidth(flow));
        float thread = sin(flow) * 0.61 + sin(flow * 2.43 + lane * 2.1) * 0.39;
        float bubbles = fault(vec2(lane * 1.72, flow * 0.38)) - 0.5;
        float foam = fault(vec2(lane * 5.62, flow * 0.54 + bubbles)) - 0.5;
        float aeration = clamp(thread + bubbles * 1.62 + foam * 0.82, 0.0, 1.0) * resolve;
        NORMAL = normalize(NORMAL + mat3(VIEW_MATRIX) * vec3(0.39 * bubbles, 0.19 * foam, 0.01) * resolve);
        base = mix(base * (1.0 + 0.19 * thread * resolve), vec3(0.85, 0.95, 1.0), 0.27 * aeration);
        grain = mix(0.22, rough, 0.45 + aeration * 0.55);
        glow += vec3(0.06, 0.095, 0.12) * aeration;
    } else if (detail == LAVA) {
        float channel = place.x * 1.87 - place.z * 1.32;
        float current = place.y * 1.2 + TIME * 0.91 + 0.6 * sin(channel);
        float heat = 0.5 + 0.31 * sin(current) + 0.19 * sin(current * 2.3 + channel);
        glow *= mix(vec3(0.56, 0.28, 0.15), vec3(1.28, 1.53, 1.95), heat);
        base *= 0.62 + heat * 0.52;
    } else if (detail == WINDOW || detail == BEACON) {
        float phase = dot(place, vec3(0.17, 0.38, 0.11));
        float pulse = 0.95 + 0.06 * sin(0.78 * TIME + phase);
        if (detail == BEACON) {
            float lens = dot(normalize((INV_VIEW_MATRIX * vec4(NORMAL, 0.0)).xz + vec2(0.0001)),
                             vec2(cos(TIME * 0.61), sin(TIME * 0.61)));
            pulse += smoothstep(0.76, 1.0, lens) * 1.68;
        }
        if (quay) glow *= COLOR.rgb;
        glow *= pulse * mix(1.36, 0.085, daylight) * (1.0 + 0.25 * stage_weather.w + 0.1 * stage_weather.x);
    } else if (detail == CRYSTAL) {
        float shimmer = sin(TIME * 0.59 + dot(place, vec3(0.68, 0.55, -0.82)));
        glow *= 1.0 + 0.13 * shimmer;
        glow += vec3(0.09, 0.26, 0.43) * pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), 3.0);
    }
    #endif
    if (detail == 0 || detail == FOLIAGE) {
        float wet = stage_weather.x * (0.28 + 0.72 * clamp(slope, 0.0, 1.0));
        float frost = stage_weather.y * smoothstep(0.27, 0.92, slope + (channels.g - 0.68) * 0.23);
        frost *= 1.0 - 0.92 * shore;
        base = mix(base * (1.0 - 0.17 * wet), vec3(0.68, 0.76, 0.81), frost * 0.83);
        grain = mix(mix(grain, 0.19, wet * 0.77), 0.87, frost);
        metallic *= 1.0 - frost;
    }
    #ifndef LIVING_MOTION
    // The sky cubemap contains no neighbouring buildings. Estimate the
    // visible hemisphere at street level, transitioning to full sky above
    // the mid-rise terraces. The open water and inner arcade are unaffected.
    if (quay && length(place.xz) > 123.0) {
        float urban = smoothstep(123.0, 154.0, length(place.xz));
        float street = urban * (1.0 - smoothstep(3.0, 57.0, place.y));
        float block = fault(place.xz * 0.044);
        float sky_view = 1.0 - street * (0.77 - 0.24 * block);
        // Local occluders and the distant skyline overlap at street level.
        AO = min(sky_view, access);
        AO_LIGHT_AFFECT = mix(0.08, 0.21, street);
        if (finish == TOWER) {
            // Louvres cast a local shadow and attenuate the sky reflection
            // between blocks. Avoid bright mirror glass all the way down.
            grain += 0.098 * street;
            base *= (1.0 - 0.32 * street) * (0.93 + 0.18 * block);
            metallic *= 1.0 - 0.36 * street;
        } else if (finish != ROAD && slope > 0.72) {
            // Drainage channels border long stone slabs. The derivative
            // footprint filters the joints before they become subpixel.
            vec2 p = place.xz * vec2(0.44, 0.88);
            vec2 footprint = fwidth(p);
            p.x += 0.5 * mod(floor(p.y), 2.0);
            vec2 border = 0.5 - abs(fract(p) - 0.5);
            vec2 width = max(vec2(0.013), footprint * 0.49);
            vec2 grout = 1.0 - smoothstep(vec2(0.0), width, border);
            float joint = max(grout.x, grout.y) * (1.0 - smoothstep(0.14, 0.65, max(width.x, width.y)));
            float stone = fault(floor(p) + 26.71);
            float salt = fault(place.xz * 0.96);
            float stain = 0.54 + block * 0.24 + salt * 0.15 + stone * 0.22;
            base *= mix(1.0, stain * (1.0 - 0.37 * joint), urban);
            grain = clamp(grain + urban * (0.16 * joint - 0.12 * salt), 0.19, 1.0);
        }
    }
    #endif
    NORMAL_MAP = normal_sample;
    NORMAL_MAP_DEPTH = depth;
    ALBEDO = base;
    METALLIC = metallic;
    ROUGHNESS = clamp(grain, 0.04, 1.0);
    EMISSION = glow;
}
