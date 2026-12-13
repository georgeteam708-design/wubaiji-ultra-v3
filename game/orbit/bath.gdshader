shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx, depth_draw_always, fog_disabled;

uniform sampler2D opaque : hint_screen_texture, filter_linear, repeat_disable;
uniform sampler2D depths : hint_depth_texture, filter_nearest, repeat_disable;
varying vec2 pool;
varying vec3 east;
varying vec3 south;
varying float radius;
varying float top;

void vertex() {
    // Work in the disc's own frame. The instanced cylinders have widely
    // different vertical scales and do not share a world-up direction.
    pool = VERTEX.xz;
    east = normalize(MODELVIEW_MATRIX[0].xyz);
    south = normalize(MODELVIEW_MATRIX[2].xyz);
    radius = length(MODELVIEW_MATRIX[0].xyz);
    top = max(NORMAL.y, 0.0);
}

vec3 reflection(vec3 origin, vec3 ray, vec3 fallback, mat4 projection, mat4 inverse_proj) {
    // Short reflected paths encounter the stone rim, colonnade or armillary.
    // Only accept a crossing close to the actual opaque Forward+ depth.
    for (int i = 1; i <= 16; i++) {
        float t = float(i) * 0.0625;
        vec3 p = origin + ray * radius * (0.043 + 2.24 * t * t);
        vec4 projected = projection * vec4(p, 1.0);
        vec2 coord = projected.xy / projected.w * 0.5 + 0.5;
        vec2 margin = min(coord, vec2(1.0) - coord);
        if (min(margin.x, margin.y) < 0.0) {
            break;
        }
        float z = textureLod(depths, coord, 0.0).r;
        vec4 scene = inverse_proj * vec4(coord * 2.0 - 1.0, z, 1.0);
        float gap = scene.z / max(scene.w, 0.00001) - p.z;
        if (gap >= 0.0 && gap < radius * (0.08 + t * 0.26)) {
            float fade = smoothstep(0.0, 0.025, min(margin.x, margin.y));
            return mix(fallback, textureLod(opaque, coord, 0.0).rgb, fade);
        }
    }
    return fallback;
}

void fragment() {
    vec2 p = pool;
    float d = length(p);
    float fine = 1.0 - smoothstep(0.035, 0.14, length(fwidth(p)));
    float a = sin(dot(p, vec2(9.5, 27.0)) - 1.97 * TIME);
    float b = sin(dot(p, vec2(-25.0, 17.0)) + 2.36 * TIME + 1.7 * a);
    float c = sin(dot(p, vec2(23.0, 58.0)) + 2.73 * TIME - 2.4 * b);
    float ripple = sin(46.0 * d - 3.73 * TIME + 1.2 * c);
    vec2 slope = vec2(0.036 * b, 0.056 * a) + fine * vec2(0.042 * c, 0.053 * ripple);
    vec3 n = normalize(NORMAL + top * (slope.x * east + slope.y * south));
    float facing = clamp(dot(n, VIEW), 0.0, 1.0);
    float fresnel = 0.0204 + 0.9796 * pow(1.0 - facing, 5.0);

    float depth = 0.16 + 1.38 * (1.0 - smoothstep(0.17, 0.99, d + 0.047 * b));
    vec3 transmission = exp(-depth * vec3(4.21, 1.58, 0.92));
    float caustic = pow(max(0.0, 0.5 * (c + ripple)), 5.0);
    vec3 bed = vec3(0.14, 0.91, 0.71) * transmission * (0.88 + fine * caustic);
    vec3 water = bed + vec3(0.004, 0.062, 0.126);
    vec3 ray = reflect(-VIEW, n);
    vec3 sky = mix(vec3(1.3, 1.01, 0.63), vec3(0.07, 0.38, 0.73),
        smoothstep(0.08, 0.79, dot(ray, NORMAL)));
    vec3 reflected = reflection(VERTEX, ray, sky, PROJECTION_MATRIX, INV_PROJECTION_MATRIX);
    NORMAL = n;
    ALBEDO = water * (1.0 - fresnel);
    ROUGHNESS = 0.16 + 0.065 * (1.0 - fine);
    SPECULAR = 0.357;
    EMISSION = 0.24 * water + reflected * fresnel;
    ALPHA = 1.0;
}
