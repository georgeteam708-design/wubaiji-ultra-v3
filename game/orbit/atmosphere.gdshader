shader_type spatial;
render_mode unshaded, blend_mix, depth_draw_never, cull_back, fog_disabled;

uniform sampler2D opaque_depth : hint_depth_texture, filter_nearest, repeat_disable;
uniform vec4 profile;
uniform vec3 to_sun;
uniform float ground_radius;
uniform float outer_radius;

varying vec3 center_view;
varying vec3 sun_view;
varying float radius_view;

void vertex() {
    center_view = MODELVIEW_MATRIX[3].xyz;
    sun_view = mat3(VIEW_MATRIX) * to_sun;
    radius_view = ground_radius * length(MODELVIEW_MATRIX[0].xyz);
}

void fragment() {
    // Parameterize the chord relative to the closest approach, in units of
    // ground radii. The shell only bounds rasterization, not the optical edge.
    vec3 ray = -VIEW;
    vec3 center = center_view / radius_view;
    float closest = dot(ray, center);
    vec3 offset = ray * closest - center;
    float chord = sqrt(max(0.0, outer_radius * outer_radius - dot(offset, offset)));

    // Forward+ uses reversed Z. End the integral at the actual terrain or
    // instrument, even where mountains rise above the nominal sphere.
    float depth = textureLod(opaque_depth, SCREEN_UV, 0.0).r;
    vec4 hit = INV_PROJECTION_MATRIX * vec4(SCREEN_UV * 2.0 - 1.0, depth, 1.0);
    float stop = -hit.z / max(hit.w * VIEW.z * radius_view, 0.00001) - closest;
    float step_size = max(0.0, chord + min(chord, stop)) / 8.0;

    float cosine = dot(ray, sun_view);
    float phase = 1.49 * (1.0 + cosine * cosine);
    float forward = 0.075 / pow(max(0.14, 1.42 - 1.30 * cosine), 1.5);
    float transmission = 1.0;
    vec3 radiance = vec3(0.0);
    for (int i = 0; i < 8; i++) {
        vec3 p = offset + ray * ((float(i) + 0.5) * step_size - chord);
        float r2 = dot(p, p);
        float height = max(0.0, sqrt(r2) - 1.0);
        float density = (1.17 * exp(-height * 139.0) + 0.075 * exp(-height * 42.0))
            * (1.0 - smoothstep(0.045, outer_radius - 1.0, height));
        // The sun stays above the local horizon longer at altitude. Soften
        // its penumbra and let the longer sunset path shift the spectrum.
        float elevation = dot(p, sun_view) + sqrt(max(0.0, r2 - 1.0));
        float daylight = smoothstep(-0.12, 0.21, elevation);
        float dusk = 1.0 - smoothstep(0.06, 0.40, elevation);
        vec3 tint = mix(profile.rgb, vec3(1.0, 0.42, 0.16), 0.63 * dusk);
        vec3 source = daylight * (phase * tint + vec3(forward * density));
        float extinction = exp(-step_size * density * profile.a);
        radiance += transmission * (1.0 - extinction) * source;
        transmission *= extinction;
    }
    // blend_mix applies alpha once more, so output straight radiance.
    ALBEDO = radiance / max(1.0 - transmission, 0.00001);
    ALPHA = 1.0 - transmission;
}
