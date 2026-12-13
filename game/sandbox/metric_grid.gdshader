shader_type spatial;
render_mode unshaded, cull_disabled, depth_draw_never, fog_disabled;

uniform float spacing = 1.0;
varying vec2 local_m;
varying vec2 edge;
varying vec2 origin_m;

void vertex() {
    // The origin is an exact major multiple. Keep the fine pattern in local metres
    // so translating a survey view far from zero doesn't erase sub-metre lines.
    local_m = (MODEL_MATRIX * vec4(VERTEX, 0.0)).xz;
    origin_m = MODEL_MATRIX[3].xz;
    edge = VERTEX.xz;
}

float lines(vec2 pixel_m, float interval, float thickness) {
    vec2 phase = abs(fract(local_m / interval + 0.5) - 0.5);
    vec2 px = phase * interval / pixel_m;
    vec2 coverage = 1.0 - smoothstep(vec2(thickness - 0.5), vec2(thickness + 0.5), px);
    // Fade each direction independently where perspective compresses lines together.
    coverage *= 1.0 - smoothstep(vec2(0.045), vec2(0.14), pixel_m / interval);
    return max(coverage.x, coverage.y);
}

void fragment() {
    vec2 pixel_m = max(fwidth(local_m), vec2(0.000001));
    float minor_line = lines(pixel_m, spacing, 0.42);
    float major_line = lines(pixel_m, spacing * 5.0, 0.78);
    vec2 axes = 1.0 - smoothstep(vec2(0.64), vec2(1.64), abs(local_m + origin_m) / pixel_m);
    float opacity = max(0.085 * minor_line, 0.25 * major_line);
    vec3 ink = vec3(1.0, 0.903, 0.74);
    ink = mix(ink, vec3(1.45, 0.47, 0.056), axes.y); // X runs along Z = 0.
    ink = mix(ink, vec3(0.072, 0.54, 1.46), axes.x);
    float fade = 1.0 - smoothstep(0.72, 1.0, max(abs(edge.x), abs(edge.y)));
    ALBEDO = ink;
    ALPHA = max(opacity, 0.68 * max(axes.x, axes.y)) * fade;
}
