shader_type spatial;
render_mode cull_back;

#include "res://living/forest_air.gdshaderinc"

uniform vec4 tint : source_color = vec4(1.0);
uniform vec4 backlight_tint : source_color = vec4(0.0);
uniform vec4 glow : source_color = vec4(0.0);
uniform float glow_energy = 0.0;
uniform float roughness = 1.0;
uniform float metallic = 0.0;
uniform float inverse_height;
uniform float sway_limit;
uniform bool foliage = false;
uniform bool leaf_uv = false;

varying vec3 rest;
varying flat float detail;

void vertex() {
    rest = VERTEX;
    float scale = max(0.0001, length(MODEL_MATRIX[1].xyz));
    float distance_in_heights = length(MODELVIEW_MATRIX[3].xyz) * inverse_height / scale;
    detail = 1.0 - smoothstep(1.25, 3.35, distance_in_heights);
    // Both meshes and both detail levels share tree-local positions and the same wind field.
    vec3 wind = normalize(transpose(mat3(MODEL_MATRIX)) * vec3(1.0, 0.0, 0.245));
    float h = clamp((VERTEX.y * inverse_height - 0.08) / 0.92, 0.0, 1.0);
    float phase = dot(MODEL_MATRIX[3].xz, vec2(0.34, 0.083)) - TIME * 1.67;
    float gust = 0.28 + 0.54 * sin(phase) + 0.18 * sin(phase * 2.4 + dot(VERTEX, wind));
    float bend = sway_limit * clamp(stage_weather.z, 0.0, 1.0) * gust;
    VERTEX += wind * (bend * h * h);
    if (foliage && leaf_uv) {
        // Flutter is zero at the petiole. The two sides of the leaf share rim positions.
        vec2 blade = UV - vec2(0.0, 0.5);
        float flutter = sin(4.7 * phase + dot(rest, vec3(4.2, 3.1, 5.3)));
        VERTEX.y += 0.011 * stage_weather.z * flutter * min(1.0, dot(blade, blade));
    }
    NORMAL.y -= dot(NORMAL, wind) * (2.0 * h * bend * inverse_height / 0.92);
    NORMAL = normalize(NORMAL);
}

float stroke(float d, float radius, float pixel) {
    float aa = max(0.0001, pixel * 0.55);
    return (1.0 - smoothstep(max(0.0, radius - aa), radius + aa, d)) * min(1.0, radius / aa);
}

// Fold the PALM outline at its midrib and project onto the closest of five rays.
float leaf_surface(vec2 uv, float pixel, inout vec3 base, inout float grain) {
    vec2 p = vec2(uv.x, abs(uv.y - 0.5));
    bool upper = uv.y > 0.5;
    vec2 tip = vec2(1.0, 0.0);
    if (p.y > 0.31 * p.x) {
        tip = upper ? vec2(0.75, 0.50) : vec2(0.73, 0.52);
    }
    if (p.y > 1.24 * p.x) {
        tip = upper ? vec2(0.15, 0.46) : vec2(0.18, 0.49);
    }
    float span = length(tip);
    float along = dot(p, tip) / span;
    float side = abs(dot(p, vec2(-tip.y, tip.x))) / span;
    float taper = clamp(along / span, 0.0, 1.0);
    float rib = stroke(side, mix(0.013, 0.0015, taper), pixel);
    float fork = along - side * (0.89 + side * 1.45);
    float cross_rib = stroke(abs(fract(9.0 * fork + 0.5) - 0.5) / 9.0, 0.005, pixel * 1.15);
    cross_rib *= smoothstep(0.02, 0.11, fork) * (1.0 - smoothstep(0.055, 0.155, side));
    cross_rib *= 1.0 - smoothstep(0.018, 0.055, pixel);
    float veins = max(rib, 0.68 * cross_rib);
    float fade = detail * (1.0 - smoothstep(0.038, 0.105, pixel));
    vec3 pigment = mix(vec3(0.76, 0.83, 0.64), vec3(1.10, 0.97, 0.87), length(p));
    base *= mix(vec3(1.0), pigment * (1.0 + 0.56 * veins), fade);
    grain -= fade * (0.26 + 0.11 * taper - 0.095 * veins + 0.16 * stage_weather.x);
    return fade * 0.00042 * veins;
}

// Authored metre space keeps the bark fixed on moving, rotated and scaled trunks.
float bark_surface(vec3 p, float pixel, inout vec3 base, inout float grain) {
    vec2 q = vec2(20.0 * (p.x + 0.63 * p.z), 2.6 * p.y + 1.7 * p.z);
    vec2 tile = q * vec2(0.21, 0.92) + vec2(0.51, 0.19);
    vec2 cell = floor(tile);
    vec3 seed = fract((cell.xyx + 7.0) * vec3(0.1031, 0.11369, 0.13787));
    seed += dot(seed, seed.yzx + 19.19);
    seed = fract((seed.xxy + seed.yzz) * seed.zyx);
    vec2 knot = fract(tile) - 0.5 - (seed.xy - 0.5) * 0.36;
    float ring = length(knot * vec2(1.32, 1.12));
    float eye = (1.0 - smoothstep(0.06, 0.32, ring)) * smoothstep(0.46, 0.84, seed.z);
    float wave = sin(4.3 * q.y + 0.72 * q.x + 13.0 * p.z);
    float fault = ravine_noise(q * vec2(1.45, 2.75) + 0.21 * wave);
    float flow = q.x + 0.26 * wave + 0.45 * fault - knot.x * eye * 4.9;
    float split = smoothstep(0.24, 0.68, fault + 0.13 * wave);
    float crack = stroke(abs(fract(flow + 0.5) - 0.5), 0.048, 23.0 * pixel) * split;
    float fibre = ravine_noise(vec2(5.3 * flow, q.y * 7.9)) - 0.5;
    fibre *= 1.0 - smoothstep(0.002, 0.008, pixel);
    float scar = eye * (0.6 + 0.4 * cos(67.0 * ring));
    float fade = detail * (1.0 - smoothstep(0.007, 0.024, pixel));
    float relief = 0.17 * (fault - 0.5) + 0.29 * fibre - 0.46 * crack - 0.4 * scar;
    base *= 1.0 + fade * relief;
    grain += fade * (0.18 * crack - 0.09 - 0.14 * stage_weather.x);
    return 0.0031 * fade * relief;
}

vec3 bumped(vec3 pos, vec3 n, float height) {
    vec3 dx = dFdx(pos);
    vec3 dy = dFdy(pos);
    vec3 u = cross(dy, n);
    vec3 v = cross(n, dx);
    float area = dot(dx, u);
    vec3 slope = u * dFdx(height) + v * dFdy(height);
    return normalize(n - slope * sign(area) / max(abs(area), 1e-8));
}

void fragment() {
    vec3 base = COLOR.rgb * tint.rgb;
    float grain = roughness;
    // A flat per-tree distance excludes far draws before derivatives and microrelief.
    if (detail > 0.0) {
        float height = 0.0;
        if (foliage) {
            if (leaf_uv) {
                height = leaf_surface(UV, length(fwidth(UV)), base, grain);
            }
        } else {
            height = bark_surface(rest, length(fwidth(rest)), base, grain);
        }
        NORMAL = bumped(VERTEX, NORMAL, height * length(MODEL_MATRIX[1].xyz));
    }
    ALBEDO = base;
    ROUGHNESS = clamp(grain, 0.22, 1.0);
    METALLIC = metallic;
    BACKLIGHT = backlight_tint.rgb;
    EMISSION = glow.rgb * glow_energy;
}
