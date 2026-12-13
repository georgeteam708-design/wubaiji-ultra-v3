shader_type spatial;

uniform sampler2D colors : filter_nearest, repeat_disable;
uniform float water_y;
uniform bool proxy;
varying vec3 emitted;
varying vec3 local;

void vertex() {
    // Both LODs have the same floor datum. The authored lens is 2 mm thick.
    if (proxy) {
        VERTEX.y += 0.060;
    }
    local = VERTEX;
    float center_y = MODEL_MATRIX[3].y + MODEL_MATRIX[1].y * 0.115;
    float depth = max(0.0, water_y - center_y);
    vec3 rgb = texelFetch(colors, ivec2(int(INSTANCE_CUSTOM.x), 0), 0).rgb;
    emitted = pow(rgb, vec3(2.2)) * exp(-depth * vec3(1.35, 1.12, 0.91));
}

void fragment() {
    if (CAMERA_POSITION_WORLD.y < water_y && (INV_VIEW_MATRIX * vec4(VERTEX, 1.0)).y < water_y) discard;
    float lens = 1.0;
    if (proxy) {
        float radius = length(local.xz);
        float aa = clamp(fwidth(radius) * 0.5, 0.0005, 0.029);
        lens = step(0.119, local.y) * (1.0 - smoothstep(0.059 - aa, 0.059 + aa, radius));
    }
    float facing = clamp(dot(NORMAL, VIEW), 0.0, 1.0);
    vec3 glass = proxy ? vec3(0.328, 0.539, 0.591) : COLOR.rgb;
    // The catalogue preview is pale cyan. Tint the unlit glass while keeping
    // the driving colour independent of the static vertex colour.
    ALBEDO = mix(vec3(0.17, 0.195, 0.215), glass * 0.145, lens);
    METALLIC = mix(0.84, 0.05, lens);
    ROUGHNESS = mix(0.34, 0.20, lens);
    EMISSION = emitted * lens * (0.72 + 0.78 * facing);
}
