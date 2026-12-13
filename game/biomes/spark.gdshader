shader_type spatial;
render_mode unshaded, blend_add, depth_draw_never, cull_disabled, skip_vertex_transform;
global uniform vec4 stage_weather;
uniform bool cinder;
varying vec3 light_color;
varying float intensity;

void vertex() {
    vec4 seed = INSTANCE_CUSTOM;
    float wind = stage_weather.z;
    float phase = seed.x * TAU;
    vec3 offset;
    vec2 corner = VERTEX.xy;
    if (cinder) {
        float age = fract(seed.x + TIME * (0.16 + seed.y * 0.13));
        float curl = phase + 9.0 * age;
        float draft = 1.15 + 6.55 * wind;
        offset = vec3(draft * age, seed.w * age * (1.52 - 0.52 * age), age);
        offset += vec3(sin(curl), 0.16 * cos(curl * 1.8), cos(curl)) * (0.16 + 2.1 * age);
        corner *= vec2(0.54, 0.76 + seed.z * 0.90);
        corner.x += corner.y * (0.3 * cos(curl) + wind * 0.33);
        light_color = mix(vec3(9.2, 3.3, 0.45), vec3(3.8, 0.12, 0.01), age);
        intensity = smoothstep(0.0, 0.14, age) * (1.0 - smoothstep(0.50, 1.0, age));
        intensity *= 0.86 + 0.14 * sin(41.0 * age + phase);
    } else {
        float t = phase + TIME * (0.5 + 0.49 * seed.y);
        offset = vec3(1.7 * sin(t), 0.62 * sin(t * 1.87), cos(t * 0.89));
        offset.x += wind * sin(t * 0.77);
        light_color = vec3(4.7, 2.73, 0.59);
        intensity = 0.10 + 0.90 * smoothstep(-0.45, 0.93, sin(t * 2.21));
    }
    intensity *= 1.0 - dot(stage_weather.xyw, vec3(0.63, 0.45, 0.17));
    vec3 center = (MODELVIEW_MATRIX * vec4(offset, 1.0)).xyz;
    float unit_size = length(MODEL_MATRIX[0].xyz);
    intensity *= smoothstep(2.0, 10.0, -center.z / unit_size);
    VERTEX = center + vec3(corner * unit_size * (0.78 + seed.y * 0.69), 0.0);
}

void fragment() {
    vec2 p = UV * 2.0 - 1.0;
    float r2 = dot(p, p);
    float glow = exp(-5.5 * r2);
    ALBEDO = light_color;
    ALPHA = intensity * (0.82 * exp(-27.0 * r2) + 0.18 * glow);
}
