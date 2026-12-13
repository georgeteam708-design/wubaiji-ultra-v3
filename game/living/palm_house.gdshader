shader_type spatial;
render_mode cull_disabled, diffuse_burley, specular_schlick_ggx;
#include "res://living/forest_air.gdshaderinc"

uniform int finish;
uniform vec4 tint : source_color = vec4(1.0);
uniform float rough;
uniform float metal;
varying vec3 local;

void vertex() {
    local = VERTEX;
}

void fragment() {
    if (!FRONT_FACING) {
        NORMAL = -NORMAL;
    }
    vec3 base = COLOR.rgb * tint.rgb;
    float rain = stage_weather.x;
    vec2 section = vec2(local.x * 0.81 + local.z * 0.58, local.y - 0.19 * local.z);
    float weathering = ravine_noise(section * vec2(3.6, 1.08));
    float height = (INV_VIEW_MATRIX * vec4(NORMAL, 0.0)).y;
    float frost = stage_weather.y * smoothstep(0.23, 0.91, height + (weathering - 0.5) * 0.24);
    float grain = rough;
    float reflectivity = metal;
    vec3 light = vec3(0.0);
    if (finish == 0) {
        // Opaque inner glazing keeps the external ironwork and plant layers
        // depth-tested, including when seen from the mirrored lake camera.
        vec2 rim = min(UV, 1.0 - UV);
        vec2 near_edge = smoothstep(vec2(0.0), vec2(0.065) + fwidth(UV) * 0.48, rim);
        float inner = near_edge.x * near_edge.y;
        float streak = ravine_noise(section * vec2(18.0, 2.2));
        vec2 ripple = vec2(sin(UV.x * 6.283 + weathering), cos(UV.y * 6.283 + 0.4));
        NORMAL = normalize(NORMAL + vec3(ripple * (0.009 + 0.016 * rain), 0.0));
        vec3 reflected = mat3(INV_VIEW_MATRIX) * reflect(-VIEW, NORMAL);
        vec2 direction = reflected.xz * 24.0 + 0.38 * local.xz;
        float ridge = ravine_noise(direction * 0.36);
        float canopy = ravine_noise(direction * 1.93 + ridge);
        float leaves = ravine_noise(direction * 5.17 + 2.0 * canopy);
        float slope = reflected.y - 0.17 - 0.40 * ridge - 0.21 * (canopy - 0.5) - 0.12 * (leaves - 0.5);
        float fade = clamp(fwidth(slope) * 0.63, 0.055, 0.22);
        float sky = smoothstep(-fade, fade, slope);
        float grazing = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), 4.0);
        float roof = smoothstep(0.11, 0.64, height);
        base *= vec3(1.26, 1.05, 0.79) * (0.41 + 0.67 * sky + 0.23 * weathering) * (0.47 + 0.53 * inner);
        reflectivity = clamp(metal * 0.48 + 0.12 * sky + 0.19 * grazing, 0.0, 0.8);
        grain = rough + 0.038 + 0.064 * streak + 0.16 * (1.0 - inner);
        grain *= 1.0 - 0.31 * rain;
        // The reflection probe contains open sky. Restrict it under the eaves
        // where the reflected hemisphere is occupied by the opposite bank.
        float view_sky = 0.38 + 0.51 * sky + 0.11 * grazing;
        AO = view_sky * (0.65 + 0.35 * inner);
        float lantern = ravine_noise(section * vec2(0.47, 0.26) + reflected.xz * 0.31);
        float interior = (1.0 - roof * 0.91) * (0.18 + 0.82 * inner);
        float night = 1.0 - smoothstep(0.03, 0.80, stage_daylight);
        light = vec3(1.0, 0.463, 0.175) * interior * (0.060 + 0.42 * night)
            * (0.034 + 0.966 * smoothstep(0.28, 0.88, lantern));
        // The stage cubemap is open sky. Account for the close opposite bank
        // below its irregular horizon, without a second camera or screen reads.
        float gleam = (1.0 - sky) * (0.27 + 0.73 * canopy) * (0.43 + leaves);
        light += vec3(0.026, 0.054, 0.049) * gleam * stage_daylight;
        SPECULAR = 0.43;
    } else {
        float grain_detail = ravine_noise(section * 12.0);
        float wear = weathering * 0.68 + grain_detail * 0.32;
        if (finish == 1) {
            base *= 0.82 + 0.41 * wear;
            grain = clamp(rough + 0.22 * (wear - 0.5) - 0.09 * rain, 0.18, 0.66);
        } else {
            base *= (0.67 + 0.56 * wear) * (1.0 - 0.27 * rain);
            grain = mix(rough, 0.38, rain);
        }
    }
    ALBEDO = mix(base, vec3(0.69, 0.76, 0.82), frost * 0.84);
    METALLIC = reflectivity * (1.0 - frost);
    ROUGHNESS = mix(grain, 0.87, frost);
    EMISSION = light * (1.0 - frost);
    FOG = ravine_air(-VERTEX.z);
}
