shader_type spatial;
render_mode unshaded, blend_mix, depth_draw_never, cull_disabled, fog_disabled;

uniform vec3 center;
uniform vec3 sun_dir;
varying vec3 offset;

void vertex() {
    offset = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz - center;
}

float lane(float delta, float width, float pixel) {
    float sigma = sqrt(width * width + 0.18 * pixel * pixel);
    float d = delta / sigma;
    return width * exp(-d * d) / sigma;
}

void fragment() {
    float r = UV.x;
    float t = UV.y;
    float pixel = max(fwidth(r), 0.0001);
    if (r < 0.0) {
        // The outer ephemeris follows the same spatial path as the worlds.
        float spark = exp(-160.0 * (1.0 - cos(t * 3.0 - TIME * 0.26)));
        float core = abs(dot(normalize(NORMAL), VIEW));
        ALBEDO = mix(vec3(0.22, 0.42, 0.67), vec3(1.05, 0.52, 0.21), 0.59 + 0.40 * cos(t));
        ALPHA = 0.024 + core * (0.094 + 0.24 * spark);
    } else {
        float orbit = t + TIME * 0.038 * pow(7.75 / length(offset), 1.5);
        float surge = cos(5.0 * orbit + 3.5 * r) * 0.12 + cos(13.0 * orbit - 1.2 * r) * 0.05;
        float striae = 0.88 + 0.12 * sin(43.0 * r) * (1.0 - smoothstep(0.04, 0.12, pixel));
        float inner = lane(r - 9.46, 0.33, pixel);
        float body = lane(r - 10.60, 0.53, pixel);
        float fringe = lane(r - 12.12, 0.43, pixel);
        float density = 0.26 * inner + 0.27 * body + 0.087 * fringe;
        density *= (1.0 + surge) * striae;
        density += 0.37 * lane(r - 9.22, 0.060, pixel) + 0.19 * lane(r - 9.57, 0.103, pixel);
        density += 0.25 * lane(r - 10.36, 0.095, pixel) + 0.32 * lane(r - 11.06, 0.044, pixel);
        density += 0.26 * lane(r - 12.27, 0.052, pixel);
        float distance_to_sun = length(offset + max(0.0, -dot(offset, sun_dir)) * sun_dir);
        float lit = smoothstep(5.20, 5.82, distance_to_sun);
        float silver = 0.18 + 0.64 * smoothstep(9.7, 12.2, r) + surge;
        vec3 albedo = mix(vec3(0.98, 0.49, 0.19), vec3(0.38, 0.63, 0.96), silver);
        ALBEDO = albedo * (0.065 + 0.58 * lit) * (1.0 + surge);
        ALPHA = 0.73 * density;
    }
}
