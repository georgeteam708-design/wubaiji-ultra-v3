shader_type spatial;
render_mode unshaded, cull_disabled, blend_add, depth_draw_never, fog_disabled;
global uniform vec4 stage_weather;
varying float flight;
varying float intensity;

void vertex() {
    float age = mod(TIME + INSTANCE_CUSTOM.x, 18.0) * INSTANCE_CUSTOM.y;
    float cover = dot(stage_weather.xyw, vec3(0.90, 0.59, 0.88));
    flight = age;
    intensity = INSTANCE_CUSTOM.z * max(0.0, 1.0 - cover);
    // Collapse the entire ribbon while dormant, including in the reflection pass.
    VERTEX *= (age < 1.55 && intensity > 0.0) ? 1.0 : 0.0;
}

void fragment() {
    // Each point cools in place after the leading flash has passed it.
    float lag = flight - UV.x;
    float y = (UV.y - 0.5) * 2.0;
    float light = smoothstep(0.0, 0.22, UV.x) * (1.0 - smoothstep(0.73, 1.0, UV.x));
    float core = exp(-62.0*y*y - 7100.0*lag*lag);
    float corona = exp(-6.5*y*y - 1360.0*lag*lag);
    float train = smoothstep(-0.006, 0.01, lag) * exp(-8.8 * max(0.0, lag));
    float thread = exp(-217.0*y*y) + 0.10 * exp(-13.0*y*y);
    ALBEDO = vec3(1.0, 0.84, 0.57) * (core*6.8 + corona*0.41)
        + vec3(0.51, 0.69, 1.0) * (train * thread * 2.8);
    ALPHA = intensity * light * (1.0 - smoothstep(1.0, 1.54, flight));
}
