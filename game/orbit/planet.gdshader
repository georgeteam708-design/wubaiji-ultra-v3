shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx;
#include "res://orbit/weather.gdshaderinc"

// The two hemisphere charts share their edge texels. Never repeat one chart
// into the other when sampling a wide anisotropic footprint at the limb.
uniform sampler2D terrain : source_color, filter_linear_mipmap_anisotropic, repeat_disable;
uniform sampler2D relief : hint_normal, filter_linear_mipmap_anisotropic, repeat_disable;
uniform float base_roughness;
uniform float base_metallic;
uniform bool volcanic;
uniform bool survey;
uniform bool quay;

void fragment() {
    vec3 radial = normalize(local_pos);
    float incidence = dot(radial, local_sun);
    float footprint = length(fwidth(radial));
    float detail = 1.0 - smoothstep(0.003, 0.014, footprint);
    vec3 land = texture(terrain, UV, -0.24).rgb;
    vec3 broad = texture(terrain, UV, 1.64).rgb;
    land += clamp(0.28 * (land - broad), -0.15 * land, 0.12 * land) * detail;
    float water = smoothstep(0.025, 0.15, land.b - land.r)
        * (1.0 - smoothstep(0.09, 0.32, land.r));
    float rock = field(radial * 93.0) - 0.5;
    float crests = field(radial.yzx * 185.0) - 0.5;
    float grit = detail * (0.24 * rock + 0.18 * crests);
    float shadow = 0.0;
    if (!survey) {
        vec3 chord = normalize(radial + local_sun * (0.016 / max(0.25, incidence)));
        float cover = front(flow(chord, TIME));
        shadow = smoothstep(0.50, 0.72, cover) * weather.y;
        land *= mix(vec3(0.91, 0.90, 0.88), vec3(0.51, 0.68, 0.81), water);
        land *= 1.0 + grit * (1.0 - 0.47 * water);
    }
    if (aether) {
        float peak = smoothstep(0.36, 0.91, land.r);
        vec3 ocean = vec3(0.003, 0.026, 0.073) + land * vec3(0.021, 0.20, 0.28);
        vec3 pearl = mix(vec3(0.027, 0.18, 0.24), vec3(0.53, 0.339, 0.131), peak);
        land = mix(ocean, pearl, smoothstep(0.18, 0.64, land.r));
    }
    float dusk = (1.0 - smoothstep(0.0, 0.41, incidence)) * smoothstep(-0.08, 0.08, incidence);
    ALBEDO = land * (1.0 - 0.47 * shadow) * mix(vec3(1.0), vec3(1.24, 0.77, 0.58), dusk);
    METALLIC = base_metallic;
    ROUGHNESS = mix(base_roughness + 0.13, 0.335 + 0.29 * grit, water);
    SPECULAR = (survey ? 0.14 : mix(0.13, 0.235, water)) * (1.0 - 0.7 * shadow);
    NORMAL_MAP = texture(relief, UV).rgb;
    NORMAL_MAP_DEPTH = mix(0.86, 0.46, water);

    // Derive emission at texel resolution. Triangle group boundaries otherwise
    // remain visible at night along the thin lava fissures and survey lines.
    vec3 glow = vec3(0.0014, 0.0029, 0.0068) + land * 0.013;
    if (quay) {
        // Harbour lights follow coastal shelves. Suppress subpixel blocks
        // for unselected planets so the terminator remains stable in motion.
        float edge = 1.0 - smoothstep(0.12, 0.53, abs(0.4 - water));
        float network = field(42.0 * radial) + 0.33 * field(119.0 * radial);
        float ports = smoothstep(0.64, 0.87, network) * (0.28 + edge) * (1.0 - water);
        float lit = mix(0.26, smoothstep(0.48, 0.76, field(radial * 390.0)), detail);
        glow += vec3(1.9, 0.79, 0.26) * ports * lit * (1.0 - smoothstep(-0.31, 0.54, incidence));
        ALBEDO = mix(land, vec3(0.018, 0.052, 0.12), 0.46 + water * 0.23);
    } else if (volcanic) {
        float heat = smoothstep(0.32, 0.76, land.r - land.b)
            * smoothstep(0.42, 0.96, land.r);
        glow += land * heat * (0.55 + 1.65 * land.g);
    } else if (survey) {
        float ports = smoothstep(0.42, 0.90, min(land.r, min(land.g, land.b)));
        float brass = smoothstep(0.10, 0.63, land.r - land.b);
        float grid = smoothstep(0.30, 0.88, land.b) * smoothstep(0.18, 0.56, land.g);
        glow += land * (ports * 1.25 + brass * 0.29 + grid * 0.16);
    }
    EMISSION = glow;
}
