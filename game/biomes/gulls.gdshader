shader_type spatial;
render_mode cull_disabled, specular_disabled;
global uniform vec4 stage_weather;
uniform bool alpine;

void vertex() {
    float seed = INSTANCE_CUSTOM.w;
    float wind = stage_weather.z;
    float gust = sin(TIME * 0.83 + seed);
    float angle = INSTANCE_CUSTOM.x + TIME * (alpine ? 0.349066 : 0.279253);
    float radius = INSTANCE_CUSTOM.y;
    float s = sin(angle);
    float c = cos(angle);
    float heave = sin(2.0 * angle + seed);
    vec3 center = vec3(c * radius, 1.45 * heave, s * radius * 0.79);
    center.x += wind * (1.9 + gust * 0.72);
    center.y += 0.8 * wind * gust - 1.8 * stage_weather.x;

    // Glide between short bursts of wingbeats. The wrist lags behind the shoulder.
    float envelope = smoothstep(-0.13, 0.76, sin(1.24 * TIME + seed));
    float beat = TIME * ((alpine ? 17.1 : 11.8) + seed * 0.32) + seed;
    float drive = envelope * (0.67 + wind * 0.14);
    float shoulder = 0.21 + drive * sin(beat);
    float wrist = -0.19 + drive * sin(beat - 0.72);
    float span = abs(VERTEX.x);
    float arm_span = min(span, 0.46);
    float hand_span = span - arm_span;
    vec3 p = VERTEX;
    vec3 n = NORMAL;
    if (UV.x > 0.5) {
        float side = sign(p.x);
        p.x = side * (arm_span * cos(shoulder) + hand_span * cos(wrist));
        p.y += arm_span * sin(shoulder) + hand_span * sin(wrist);
        float tilt = side * mix(shoulder, wrist, smoothstep(0.35, 0.56, span));
        n.xy = mat2(vec2(cos(tilt), sin(tilt)), vec2(-sin(tilt), cos(tilt))) * n.xy;
    }
    center.y -= 0.069 * drive * sin(beat);
    vec3 heading = normalize(vec3(-s, 2.9 * cos(2.0 * angle + seed) / radius, c * 0.79));
    vec3 side_axis = normalize(cross(heading, vec3(0.0, 1.0, 0.0)));
    vec3 lift = cross(side_axis, heading);
    float bank = 0.21 + 0.23 * c * c + 0.09 * gust;
    vec3 lateral = side_axis * cos(bank) - lift * sin(bank);
    mat3 frame = mat3(lateral, cross(lateral, heading), -heading);
    VERTEX = center + frame * p * INSTANCE_CUSTOM.z;
    NORMAL = frame * n;
}

void fragment() {
    if (!FRONT_FACING) { NORMAL = -NORMAL; }
    ALBEDO = COLOR.rgb * (1.0 - 0.3 * stage_weather.x);
    ROUGHNESS = 0.9;
}
