shader_type spatial;
render_mode cull_disabled;
global uniform vec4 stage_weather;
varying vec3 pigment;

mat2 turn(float angle) {
    float c = cos(angle);
    float s = sin(angle);
    return mat2(vec2(c, s), vec2(-s, c));
}

void vertex() {
    vec4 seed = INSTANCE_CUSTOM;
    float wind = stage_weather.z;
    float age = fract(seed.x + TIME * (0.067 + seed.z * 0.045));
    float wave = TAU * (seed.z + age * (3.0 + seed.y * 2.0));
    float size = (0.61 + 0.66 * seed.y) * smoothstep(0.0, 0.10, age)
        * (1.0 - smoothstep(0.83, 1.0, age));
    vec3 offset = vec3((age - 0.25) * (4.0 + 7.0 * wind), seed.w * age, 2.1 * age);
    offset += vec3(sin(wave), 0.32 * cos(2.0 * wave), cos(0.72 * wave)) * (0.83 + wind);
    pigment = mix(vec3(0.64, 0.115, 0.019), vec3(1.0, 0.62, 0.13), seed.z);
    pigment *= 1.0 - 0.74 * stage_weather.x - 0.30 * stage_weather.y;
    pigment *= 1.0 + 0.86 * VERTEX.x;
    NORMAL = normalize(vec3(VERTEX.x * 2.5, VERTEX.y, 1.0));
    mat2 pitch = turn(0.84 + 0.98 * cos(wave));
    mat2 roll = turn(seed.x * TAU + wave * 0.52);
    VERTEX.yz = pitch * VERTEX.yz;
    NORMAL.yz = pitch * NORMAL.yz;
    VERTEX.xz = roll * VERTEX.xz;
    NORMAL.xz = roll * NORMAL.xz;
    VERTEX = VERTEX * size + offset;
}

void fragment() {
    if (!FRONT_FACING) {
        NORMAL = -NORMAL;
    }
    ALBEDO = pigment;
    EMISSION = pigment * 0.22;
    ROUGHNESS = 0.62;
}
