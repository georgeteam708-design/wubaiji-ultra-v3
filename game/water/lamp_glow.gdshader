shader_type spatial;
render_mode unshaded, blend_add, depth_draw_never, fog_disabled;

uniform sampler2D colors : filter_nearest, repeat_disable;
uniform float water_y = -0.02;
varying vec3 radiance;
varying vec2 surface_coord;
varying float in_pool;
varying vec2 footprint_xz;
varying float escape;
global uniform float stage_daylight;
global uniform vec4 stage_weather;
void vertex() {
    vec3 lamp = pow(texelFetch(colors, ivec2(INSTANCE_ID, 0), 0).rgb, vec3(2.2));
    float power = max(lamp.r, max(lamp.g, lamp.b));
    float distance_m = distance(CAMERA_POSITION_WORLD, MODEL_MATRIX[3].xyz);
    float pixel = distance_m * 2.0 / (abs(PROJECTION_MATRIX[1].y) * VIEWPORT_SIZE.y);
    float extent = clamp(pixel * 2.6, 0.23, 0.78);
    float depth = water_y - MODEL_MATRIX[3].y;
    in_pool = smoothstep(0.0, 0.18, depth);
    // The real diffuser is resolved at close range. A projected surface
    // patch there would appear detached from the submerged housing.
    float far_field = smoothstep(8.0, 46.0, distance_m);
    float illuminate = mix(0.035 * (1.0 - in_pool), 1.0, far_field);
    surface_coord = NORMAL.xz;
    vec3 position = NORMAL * extent;
    if (depth > 0.0) {
        float reach = min(2.8, 0.32 + 0.82 * depth);
        // A wider cone intercepts the same flux over more water. Bound the
        // near field by the diffuser footprint. Keep the actual lens separate.
        float dilution = min(1.0, 0.62 / reach);
        illuminate *= mix(1.0, dilution * dilution, in_pool);
        vec3 footprint = vec3(NORMAL.x * reach, depth + 0.009 + NORMAL.y * 0.004, NORMAL.z * reach);
        position = mix(position, footprint, in_pool);
        illuminate *= (1.0 - smoothstep(4.5, 6.0, depth)) * step(water_y, CAMERA_POSITION_WORLD.y);
    }
    footprint_xz = MODEL_MATRIX[3].xz + position.xz;
    // At grazing incidence most light reflects back into the basin.
    float cosine = clamp((CAMERA_POSITION_WORLD.y-water_y)/max(distance_m,0.01),0.0,1.0);
    escape = 0.98*(1.0-pow(1.0-cosine,5.0));
    // Never scale the vertical offset with the dimmer. A dim cue changes
    // radiance, not the water level. Collapse only fully culled instances.
    VERTEX = (power > 0.0001 && illuminate > 0.0) ? position : vec3(0.0);
    radiance = lamp * illuminate * mix(vec3(min(1.0, 0.38 / extent)),
        exp(-vec3(0.42, 0.27, 0.23) * max(depth, 0.0)), in_pool);
}

void fragment() {
    float facing = clamp(dot(NORMAL, VIEW), 0.0, 1.0);
    float core = pow(facing, 24.0);
    float bloom = pow(facing, 5.0);
    vec2 phase = vec2(dot(footprint_xz,vec2(2.1,-4.1))-TIME*2.4,
                      dot(footprint_xz,vec2(3.9,1.8))+TIME*1.9);
    // Keep the phase in pool coordinates so neighbouring lights share the swell.
    vec2 ripple = sin(phase+0.62*sin(phase.yx+TIME));
    // Anchor the maximum to the lens. Perturbing the entire footprint can
    // fold a broad pool into several bright lobes around a hollow centre.
    float radius2 = dot(surface_coord, surface_coord);
    float edge = smoothstep(0.0, 0.24, radius2);
    vec2 shifted = surface_coord + ripple*(0.030+0.015*stage_weather.z)*edge;
    float r2 = dot(shifted,shifted);
    float fringe = 1.0-smoothstep(0.40,0.86,radius2);
    float variance = 1.0-smoothstep(1.3,4.5,max(fwidth(phase.x),fwidth(phase.y)));
    // The surface normal redirects light over the entire patch. Filter
    // subpixel waves towards their mean instead of introducing sparkle.
    float focus = 0.68 + variance*(0.20+0.07*edge)*(ripple.x+ripple.y);
    float lobe = (0.245*exp(-12.0*r2)+0.066*exp(-3.4*r2))*fringe*focus;
    float transmission = escape*mix(0.96,0.43,stage_daylight);
    ALBEDO = radiance * mix(1.31 * core + 0.18 * bloom, lobe*transmission, in_pool);
    ALPHA = mix(facing, fringe, in_pool);
}
