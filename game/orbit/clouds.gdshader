shader_type spatial;
render_mode unshaded, blend_mix, depth_draw_never, cull_back, fog_disabled;
#include "res://orbit/weather.gdshaderinc"

uniform bool ash;

void fragment() {
    vec3 unit = normalize(local_pos);
    vec3 p = flow(unit, TIME);
    float incidence = dot(unit, local_sun);
    float day = smoothstep(-0.17, 0.28, incidence);
    float high = front(p);
    float footprint = length(fwidth(unit));
    float detail = 1.0 - smoothstep(0.004, 0.016, footprint);
    float fringe = field(p * 93.0 + vec3(TIME * 0.04, 0.0, 0.0)) - 0.5;
    float erosion = field(p.yzx * 177.0) - 0.5;
    float cover = high + detail * (0.122 * fringe + 0.060 * erosion);
    float ice = smoothstep(0.524, 0.737, cover);
    float wisp = smoothstep(0.458, 0.705, cover);
    float alpha = weather.y * (0.76 * ice + 0.24 * wisp);
    float edge = clamp((high - front(p + local_sun * 0.013)) * 3.5, -0.33, 0.37);
    vec3 light = mix(vec3(1.0, 0.48, 0.21), vec3(1.0, 0.975, 0.95),
        smoothstep(0.0, 0.36, incidence));
    if (aether) {
        light *= mix(vec3(0.032, 0.25, 0.34), vec3(0.67, 0.48, 0.19), ice);
    }
    if (ash) {
        light *= vec3(0.43, 0.32, 0.26);
    }
    float relief = 0.57 + 0.5 * ice + edge + 0.36 * detail * fringe;
    ALBEDO = vec3(0.007, 0.015, 0.032) + light * day * relief *
        (0.33 + max(incidence, 0.0));
    ALPHA = alpha * smoothstep(0.05, 0.36, dot(NORMAL, VIEW));
}
