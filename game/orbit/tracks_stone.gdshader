shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx;

uniform vec3 center;
uniform vec3 sun_dir;
varying vec3 mineral;
varying float lit;

void vertex() {
    vec4 seed = INSTANCE_CUSTOM;
    vec3 offset = MODEL_MATRIX[3].xyz - center;
    float ray = max(0.0, -dot(sun_dir, offset));
    lit = smoothstep(5.20, 5.82, length(offset + sun_dir * ray));
    VERTEX *= 0.95 + 0.19 * sin(dot(VERTEX, vec3(2.3, 3.8, 2.6)) + seed.x * TAU);
    VERTEX.x += 0.26 * VERTEX.y * (seed.w - 0.5);
    mineral = mix(vec3(0.96, 0.57, 0.29), vec3(0.46, 0.68, 0.96), seed.z)
        * (0.14 + 0.60 * seed.y);
}

void fragment() {
    ALBEDO = mineral * (0.085 + 0.915 * lit);
    ROUGHNESS = 0.77;
    SPECULAR = 0.27 * lit;
    EMISSION = mineral * (0.021 + 0.16 * lit);
}
