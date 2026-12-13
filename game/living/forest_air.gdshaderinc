// Air in the sheltered ravine. Use the same linear extinction and horizontal
// visibility as the lake, with less forward scatter under the canopy.
global uniform vec4 stage_haze;
global uniform vec4 stage_weather;
global uniform float stage_daylight;

vec4 ravine_air(float distance_m) {
    float mist = clamp(stage_weather.w + 0.65 * (stage_weather.x + stage_weather.y), 0.0, 1.0);
    float sheltered = stage_daylight * (1.0 - mist);
    float path = max(0.0, distance_m) * stage_haze.w;
    vec3 air = mix(stage_haze.rgb, vec3(dot(stage_haze.rgb, vec3(0.21, 0.72, 0.07))), 0.42 * sheltered);
    return vec4(air, 1.0 - exp(-path));
}

// Interpolated metre-space noise. The wrap is an integer period in both axes.
float ravine_noise(vec2 p) {
    vec2 a = floor(p);
    vec2 t = fract(p);
    t = t * t * (3.0 - 2.0 * t);
    vec4 x = mod(a.x + vec4(0.0, 1.0, 0.0, 1.0), 128.0);
    vec4 y = mod(a.y + vec4(0.0, 0.0, 1.0, 1.0), 128.0);
    vec4 v = fract(x * 0.11369 + y * 0.1031);
    v *= v * 19.19 + 7.17;
    vec2 r = mix(fract(v.xz * (v.xz + 1.91)), fract(v.yw * (v.yw + 1.91)), t.x);
    return mix(r.x, r.y, t.y);
}
