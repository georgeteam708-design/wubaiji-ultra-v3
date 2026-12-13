shader_type spatial;
render_mode blend_mix, depth_draw_never, cull_back;

// Between the physical seat and the solver's fixed launch point only.
void fragment() {
    float edge = pow(1.0 - max(dot(NORMAL, VIEW), 0.0), 2.5);
    ALBEDO = mix(vec3(0.22, 0.36, 0.42), vec3(0.77, 0.86, 0.92), edge);
    ROUGHNESS = 0.12;
    SPECULAR = 0.48;
    ALPHA = 0.35 + edge * 0.46;
}
