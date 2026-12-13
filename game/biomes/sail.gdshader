shader_type spatial;
render_mode cull_disabled;
global uniform vec4 stage_weather;

mat2 pitch(float a) {
    return mat2(vec2(cos(a), sin(a)), vec2(-sin(a), cos(a)));
}

void vertex() {
    float angle = TIME * INSTANCE_CUSTOM.x + INSTANCE_CUSTOM.y;
    vec2 arc = vec2(sin(angle), cos(angle));
    vec2 heading = normalize(vec2(14.0 * arc.y, -7.0 * arc.x));
    mat2 yaw = mat2(heading, vec2(-heading.y, heading.x));
    float wind = stage_weather.z;
    // Flex both spars about the longitudinal axis and bank into the turn.
    float gust = sin(1.7 * TIME + angle + 0.62*UV.y);
    float flex = UV.x * (0.12 + 0.085 * wind) * gust * UV.y;
    mat2 bank = pitch(0.19 + 0.13*sin(3.0*angle) + flex);
    VERTEX.yz = bank * VERTEX.yz;
    NORMAL.yz = bank * NORMAL.yz;
    VERTEX.xz = yaw * VERTEX.xz;
    NORMAL.xz = yaw * NORMAL.xz;
    VERTEX.xz += arc * vec2(14.0, 7.0);
    VERTEX.y += 0.45 * sin(angle * 6.0) - 0.94 * arc.y;
}

void fragment() {
    if (!FRONT_FACING) {
        NORMAL = -NORMAL;
    }
    float sun = 1.0 - clamp(dot(stage_weather.xyw, vec3(0.65, 0.42, 0.72)), 0.0, 0.94);
    ALBEDO = COLOR.rgb;
    ROUGHNESS = 0.41;
    METALLIC = 0.55;
    EMISSION = COLOR.rgb * sun * (0.14 + 0.22 * abs(UV.x));
}
