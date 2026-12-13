shader_type spatial;
render_mode cull_disabled, blend_mix, depth_draw_never, fog_disabled;

void fragment() {
    float edge = 1.0 - smoothstep(0.17, 0.5, abs(UV.x - 0.5));
    float streak = sin(UV.x * 59.0 + 2.0 * sin(8.0 * UV.x + UV.y + TIME));
    float v = sqrt(UV.y + 0.08) - TIME * 0.78;
    float sparkle = smoothstep(0.18, 1.0, sin(43.0 * v + 5.1 * streak) * 0.6 + 0.42 * streak);
    float foam = smoothstep(0.61, 1.0, UV.y) + 0.44 * edge + 0.4 * sparkle;
    vec3 water = mix(vec3(0.04, 0.42, 0.55), vec3(0.76, 0.98, 1.0), clamp(foam, 0.0, 1.0));
    ALBEDO = water;
    ROUGHNESS = 0.28;
    EMISSION = 0.65 * water;
    float mist = UV.y + 0.16 * sin(32.0 * UV.x + 2.5 * sin(10.0 * UV.x + v)) + 0.07 * streak;
    ALPHA = (0.73 + 0.27 * streak + 0.22 * sparkle) * edge * (1.0 - smoothstep(0.29, 0.94, mist));
}
