shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx;
#include "res://living/forest_air.gdshaderinc"

// Cross-stream metres, then distance travelled from the spring. The mesh
// continues through each lip and basin. The two layers travel along that
// path. Keep the pool inlets and the submerged ends on their authored sills.
varying vec3 bank;

// The impact mounds use V = 1 + t, with inner rings at -0.34 and 0.29.
// Only their narrow ends can fragment. The curtain itself uses distance in V.
float splash_tip(float v) {
    return smoothstep(0.40, 0.90, abs(v - 1.0));
}

void vertex() {
    bank = VERTEX;
    float whitecap = step(0.98, COLOR.r) * (1.0 - step(0.05, COLOR.g));
    float falling = smoothstep(0.32, 0.92, COLOR.g) * (1.0 - smoothstep(0.61, 0.95, COLOR.r));
    float pulse = sin(2.23 * VERTEX.x + 2.7 * VERTEX.y + 1.79 * VERTEX.z + TIME * 8.9);
    VERTEX.x += pulse * falling * (0.022 + 0.033 * stage_weather.z);
    // Roll the crest above the receiving pool while keeping the tips low.
    float core = 1.0 - splash_tip(UV.y);
    VERTEX.y += whitecap * (mix(-0.038, 0.034, core) + pulse * mix(0.016, 0.042, core));
}

void fragment() {
    float froth = COLOR.r;
    float steep = COLOR.g;
    float fringe = COLOR.b;
    vec2 footprint = fwidth(UV);
    float detail = 1.0 - smoothstep(0.047, 0.31, max(footprint.x, 0.48 * footprint.y));
    float cycle = TIME * (128.0 / 3600.0);
    float curl = ravine_noise(UV * vec2(1.54, 0.68) - vec2(0.0, cycle * 79.0)) - 0.5;
    float lane = UV.x + curl * (0.10 + 0.074 * stage_weather.z);
    float stream = ravine_noise(vec2(3.7 * lane, UV.y * 0.8 - cycle * 126.0));
    float thread = ravine_noise(vec2(10.5 * lane, UV.y * 1.7 - cycle * 311.0));
    float boil = ravine_noise(UV * vec2(7.91, 6.34) + vec2(curl * 0.86, -cycle * 227.0));
    float ripples = mix(boil, thread, steep);
    float breakup = (ripples - 0.5) * detail;
    float impact = smoothstep(0.93, 0.99, froth) * (1.0 - smoothstep(0.02, 0.08, steep));
    float current = 0.38 * (stream - 0.5) + 0.69 * breakup + 0.32 * curl;
    float grain = ravine_noise(vec2(22.0 * lane, UV.y * 3.7 - cycle * 693.0));
    float specks = (grain - 0.5) * detail;
    float air = smoothstep(0.05, 1.08, 0.61 * froth + 0.235 * steep + 0.11 * fringe + current);
    vec3 water = mix(vec3(0.012, 0.075, 0.095), vec3(0.052, 0.138, 0.174), steep);
    vec3 foam = vec3(0.73, 0.86, 0.91) * (0.94 + 0.17 * breakup);
    float white = clamp(mix(0.12 * steep, 0.96, air) + 0.39 * specks, 0.0, 1.0);
    float spray = 0.0;
    if (impact > 0.0) {
        float tip = splash_tip(UV.y);
        spray = impact * tip;
        float roll = ravine_noise(bank.xz * 6.1 - vec2(curl, cycle * 112.0));
        float bubbles = smoothstep(0.11, 0.85, roll + 0.39 * specks);
        white = mix(white, mix(0.12 * (1.0 - tip), 1.0, bubbles), impact);
    }
    // Only the thin side strands and broken tips of the splash separate.
    // A depth-writing cutout avoids transparent sorting with the lake.
    float lip = smoothstep(0.67, 1.0, fringe) * steep;
    float ejection = max(lip, spray) * detail;
    if (ejection * (0.51 + specks - 0.32 * current) > 0.76) {
        discard;
    }
    ALBEDO = mix(water, foam, white);
    // Scattering within aerated water remains visible in the cliff's shadow.
    EMISSION = mix(vec3(0.005, 0.020, 0.028), vec3(0.115, 0.149, 0.158), white)
        * mix(0.045, 1.0, stage_daylight) * (1.0 - 0.51 * stage_weather.w);
    vec3 wave = vec3(0.31 * (stream - 0.5) + 0.51 * breakup, 0.23 * curl, 0.29 * breakup);
    NORMAL = normalize(NORMAL + mat3(VIEW_MATRIX) * wave);
    ROUGHNESS = mix(0.136, 0.67, white);
    SPECULAR = mix(0.26, 0.15, white);
    FOG = ravine_air(-VERTEX.z);
}
