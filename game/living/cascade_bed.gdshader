shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx;
#include "res://living/forest_air.gdshaderinc"

uniform sampler2D paint : source_color, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D relief : hint_normal, filter_linear_mipmap_anisotropic, repeat_enable;
uniform sampler2D orm : hint_default_white, filter_linear_mipmap_anisotropic, repeat_enable;
uniform vec4 tint : source_color;
uniform float strength;
varying vec3 ledge;
varying float up;

void vertex() {
    ledge = VERTEX;
    up = NORMAL.y;
}

void fragment() {
    vec3 channels = texture(orm, UV).rgb;
    vec3 stone = texture(paint, UV).rgb * tint.rgb * COLOR.rgb;
    vec2 q = vec2(ledge.x + 0.58 * ledge.z, ledge.y + ledge.z * 0.15);
    float fluting = ravine_noise(q * vec2(1.85, 0.31));
    float beds = ravine_noise(q * vec2(0.32, 3.58) + 0.65 * fluting);
    float bank = smoothstep(0.2, 0.83, up + 0.42 * (beds - 0.52));
    float wet = clamp(0.19 + stage_weather.x + 0.63 * fluting +
        (1.0 - smoothstep(0.02, 1.29, ledge.y)) - 0.31 * bank, 0.0, 1.0);
    float moss = bank * smoothstep(0.09, 0.66, beds + 0.27 * fluting);
    stone *= (1.09 + 0.93 * beds) * (1.0 - 0.32 * wet);
    stone = mix(stone, stone * vec3(0.74, 1.31, 0.51) + vec3(0.022, 0.049, 0.008), moss);
    float frost = stage_weather.y * bank;
    ALBEDO = mix(stone, vec3(0.66, 0.71, 0.77), frost);
    ROUGHNESS = mix(0.38 + 0.43 * channels.g, 0.19, wet * (1.0 - frost));
    METALLIC = channels.b * 0.12;
    NORMAL_MAP = texture(relief, UV).rgb;
    NORMAL_MAP_DEPTH = strength * (1.0 - 0.23 * wet);
    FOG = ravine_air(-VERTEX.z);
}
