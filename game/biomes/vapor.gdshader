shader_type spatial;
render_mode unshaded, cull_disabled, depth_draw_never;
global uniform vec4 stage_weather;
uniform sampler2D noise_map : repeat_enable, filter_linear_mipmap;
varying float phase;
varying vec4 tint;

void vertex() {
    phase = float(INSTANCE_ID) * 0.391;
    tint = INSTANCE_CUSTOM;
    // Wind changes the gust amplitude, keeping the path continuous through transitions.
    float gust = sin(TIME * 0.139626 + phase * TAU);
    VERTEX.x += (0.09 + 0.05 * stage_weather.z) * gust;
    VERTEX.y += cos(TIME * 0.10472 + phase * TAU) * 0.06;
}

void fragment() {
    vec2 p = UV * vec2(0.47, 0.28) + vec2(phase - TIME * 0.00333333, phase);
    float body = texture(noise_map, p).r;
    float fibers = texture(noise_map, p * 3.1 + vec2(TIME * 0.005, phase)).r;
    float density = mix(body, fibers, 0.2);
    float taper = 1.0 - smoothstep(0.07, 0.49, length(UV - vec2(0.5)));
    float veil = smoothstep(0.09, 0.81, density) * taper;
    float weather = clamp(stage_weather.x + 0.58 * stage_weather.y, 0.0, 1.0);
    vec3 sunward = vec3(1.55, 1.64, 1.78);
    vec3 base = vec3(0.55, 0.65, 0.88);
    ALBEDO = mix(sunward, base, smoothstep(0.24, 0.82, UV.y + 0.24 * (0.5 - fibers)));
    ALBEDO *= tint.rgb * (1.0 - 0.49 * weather);
    ALPHA = veil * (tint.a + 0.14 * stage_weather.w);
}
