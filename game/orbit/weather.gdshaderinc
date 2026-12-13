// Air masses, terrain shadows and high cirrus all move in the body's frame.
uniform vec4 weather;
uniform vec3 to_sun;
uniform bool aether;
varying vec3 local_pos;
varying vec3 local_sun;

void vertex() {
    local_pos = VERTEX;
    local_sun = normalize(to_sun * mat3(MODEL_MATRIX));
}

vec4 cells(vec4 n) {
    n = fract(n * 0.1031);
    n *= n + 33.33;
    return fract(n * (n + n));
}

float field(vec3 p) {
    vec3 i = floor(p);
    vec3 f = fract(p);
    f = f * f * (3.0 - 2.0 * f);
    vec4 cell = vec4(0.0, 1.0, 47.0, 48.0) + dot(i, vec3(1.0, 47.0, 113.0));
    vec4 band = mix(cells(cell), cells(cell + 113.0), f.z);
    vec2 pair = mix(band.xy, band.zw, f.y);
    return mix(pair.x, pair.y, f.x);
}

vec3 flow(vec3 p, float time) {
    float latitude = p.y;
    float angle = time * weather.w + 0.28 * sin(latitude * 7.0 + weather.x);
    float c = cos(angle);
    float s = sin(angle);
    p.xz = mat2(vec2(c, s), vec2(-s, c)) * p.xz;
    p.y *= weather.z;
    p += vec3(weather.x, 0.0, 0.0);
    vec3 warp = vec3(field(3.3 * p), field(4.1 * p.yzx), field(3.0 * p.zxy));
    return p + warp * 0.115;
}

float front(vec3 p) {
    return 0.46 * field(p * 5.2) + 0.29 * field(p.yzx * 12.4)
        + 0.16 * field(p.zxy * 26.5) + 0.09 * field(p * 53.2);
}
