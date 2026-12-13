shader_type spatial;
render_mode unshaded, cull_disabled, depth_draw_never, fog_disabled;

// Forward+ depth is reversed Z. Keep the glass in the transparent pass so
// both the opaque shore and the bottom are available to the optical path.
uniform sampler2D scene : hint_screen_texture, filter_linear, repeat_disable;
uniform sampler2D depths : hint_depth_texture, filter_nearest, repeat_disable;
uniform sampler2D mirror : filter_linear, repeat_disable;
uniform sampler2D wave_texture : filter_linear_mipmap, repeat_enable;
uniform bool reflect_scene;
global uniform float stage_daylight;
global uniform vec4 stage_haze;
uniform bool clear_water;
uniform bool inspect_equipment = false;
global uniform vec4 stage_weather;
uniform vec3 deep_tint;
uniform vec3 sun_dir = vec3(-0.45, 0.29, -0.84);
uniform vec3 sunlight = vec3(1.7, 1.45, 1.1);

uniform bool displace;
uniform vec2 extent;
varying vec3 world;
varying vec2 macro_slope;

// Phase and wavelength are measured in world space, independent of the stage clock.
// Resolve metre-scale swells in geometry and leave shorter waves to the normals.
void vertex() {
    macro_slope=vec2(0.0);
    if (displace) {
        vec2 uv=VERTEX.xz/extent;
        vec2 r=abs(uv);
        // Dense quads around the lens, progressively coarser toward the horizon.
        vec2 center=clamp(CAMERA_POSITION_WORLD.xz-MODEL_MATRIX[3].xz,-0.76*extent,0.76*extent);
        VERTEX.xz=uv*34.0 + center + uv*r*r*r*(extent-34.0-sign(uv)*center);
        vec2 p=VERTEX.xz+MODEL_MATRIX[3].xz;
        vec2 a=vec2(0.16,0.53);
        vec2 b=vec2(-0.33,0.25);
        vec2 c=vec2(0.91,0.46);
        float radius=length(VERTEX.xz-center);
        float near_weight=1.0-smoothstep(17.0,65.0,radius);
        float far_weight=1.0-smoothstep(75.0,220.0,radius);
        vec3 phase=vec3(dot(p,a),dot(p,b),dot(p,c))-TIME*vec3(2.33,2.02,3.16);
        vec3 amplitude=vec3(0.013,0.008,0.006*near_weight)*far_weight*(0.82+1.94*stage_weather.z);
        VERTEX.y+=dot(amplitude,sin(phase));
        vec3 gradient=amplitude*cos(phase);
        macro_slope=-(a*gradient.x+b*gradient.y+c*gradient.z);
    }
    world = (MODEL_MATRIX * vec4(VERTEX, 1.0)).xyz;
}

float optical_path(vec2 coords, mat4 inverse, float front_z) {
    float z = textureLod(depths, coords, 0.0).r;
    vec4 behind = inverse * vec4(coords * 2.0 - 1.0, z, 1.0);
    return -behind.z / max(behind.w, 0.00001) - front_z;
}

vec2 slope(vec2 uv) {
    const float dx = 0.009;
    return vec2(
        texture(wave_texture, uv + vec2(dx, 0.0)).r - texture(wave_texture, uv - vec2(dx, 0.0)).r,
        texture(wave_texture, uv + vec2(0.0, dx)).r - texture(wave_texture, uv - vec2(0.0, dx)).r
    );
}

// Jittered, short-lived impact rings. Each ring expires inside its cell,
// keeping neighbours independent. Fade subpixel rings before the horizon.
vec2 rain_rings(vec2 p, float t) {
    vec2 cell = floor(p);
    vec3 hash = fract(cell.xyx * vec3(0.1071, 0.1187, 0.0973));
    hash += dot(hash, hash.yzx + 41.71);
    hash = fract((hash.xxy + hash.yzz) * hash.zyx);
    vec2 offset = fract(p) - 0.5 - (hash.xy - 0.5) * 0.38;
    float d = length(offset);
    float age = fract(t * (1.48 + hash.x * 0.81) + hash.z);
    float phase = d - age * 0.28;
    float ripple = sin(phase * 62.0) * exp(-210.0 * phase * phase);
    ripple *= (1.0 - age) * (1.0 - smoothstep(0.24, 0.305, d));
    ripple *= 1.0 - smoothstep(0.03, 0.15, max(length(dFdx(p)), length(dFdy(p))));
    return offset * ripple / max(d, 0.015);
}

void fragment() {
    float clock = TIME;
    float z = -VERTEX.z;
    float water_path = max(0.0, optical_path(SCREEN_UV, INV_PROJECTION_MATRIX, z));
    float open = smoothstep(0.0, 1.3, water_path);
    vec3 toward = normalize(CAMERA_POSITION_WORLD - world);
    float distant = smoothstep(54.0, 245.0, z);
    vec2 p = world.xz;
    float rain = stage_weather.x;
    float gust = smoothstep(0.10, 1.0, stage_weather.z);
    float day = stage_daylight;
    mat2 wind = mat2(vec2(0.96, 0.28), vec2(-0.28, 0.96));
    vec2 coast = wind * p;
    vec2 uv = coast * vec2(0.024, 0.054) - vec2(0.008, 0.021) * clock;
    vec2 low = slope(uv);
    vec2 capillary = slope(coast.yx * vec2(-0.151, 0.078) + clock * vec2(0.056, 0.012));
    vec2 chop = slope(p * 0.232 - clock * vec2(0.042, 0.084));
    // Keep small wind ripples independent of the long swell. Filter waves
    // below the pixel footprint before they alias into bands near the horizon.
    vec2 swell = slope(coast * vec2(0.009, 0.023) - clock * vec2(0.005, 0.012));
    float wind_patch = 0.68 + 0.74 * texture(wave_texture, coast * 0.009 + clock * 0.003).r;
    vec2 waves = 0.105 * swell + 0.156 * low
        + (0.181 * capillary.yx + 0.105 * chop) * (1.0 - distant);
    float train = coast.y * 2.08 + 1.3 * sin(coast.x * 0.72 + swell.x * 3.0) - clock * 3.3;
    float wake = dot(coast, vec2(-1.08, 5.01)) + low.x * 4.0 - clock * 5.35;
    float crest = sin(train) * (1.0 + 0.43 * cos(train));
    waves += vec2(0.006, 0.026) * crest * (1.0 - smoothstep(0.45, 2.5, fwidth(train)));
    waves += vec2(-0.004, 0.015) * sin(wake) * (1.0 - smoothstep(0.45, 2.5, fwidth(wake)));
    // Long crosswind ripples stay resolved after the small capillary normals
    // drop below a pixel. They also break up broad planar reflections.
    vec2 swell_phase = vec2(dot(coast,vec2(0.52,1.05))-clock*1.45,
                            dot(coast,vec2(-0.89,0.42))-clock*1.14);
    vec2 group = sin(swell_phase+1.16*swell_phase.yx*0.24+1.8*swell);
    float resolved = 1.0-smoothstep(0.88,3.6,max(fwidth(swell_phase.x),fwidth(swell_phase.y)));
    waves += vec2(0.013,0.021)*group*resolved;
    waves *= wind_patch * mix(0.44, 1.0, open);
    if (gust > 0.001) {
        vec2 front = slope(coast * vec2(0.013, 0.052) - vec2(0.011, 0.066) * clock);
        waves += gust * (waves * 0.56 + front * vec2(0.13, 0.39));
    }
    if (rain > 0.001) {
        vec2 drops = rain_rings(p * 1.97, clock);
        drops += rain_rings(coast * 1.61 + 0.37, clock + 0.63);
        waves += rain * (0.112 * drops + 0.085 * chop);
    }
    waves+=macro_slope;
    vec3 n = normalize(vec3(waves.x, 1.0, waves.y));
    vec3 bend = mat3(VIEW_MATRIX) * vec3(waves.x, 0.0, waves.y);
    float thickness = min(water_path, 2.0) / max(z, 1.0);
    vec2 refract_uv = SCREEN_UV + vec2(bend.x, -bend.y - bend.z) * min(0.22, thickness * 1.35);
    float sampled_path = optical_path(refract_uv, INV_PROJECTION_MATRIX, z);
    // Reject foreground leakage and avoid a hard hand-off at occluder edges.
    float valid = smoothstep(0.0, 0.45, sampled_path);
    vec3 floor_color = textureLod(scene, mix(SCREEN_UV, refract_uv, valid), 0.0).rgb;
    float path = mix(water_path, sampled_path, valid);
    vec3 falloff = exp(-vec3(0.65, 0.39, 0.28) * max(0.0, path));
    float caustic = pow(max(0.0, 1.0 - 8.0 * abs(capillary.x + low.y)), 3.0);
    float focus = min(0.21, sunlight.r * 0.11) * open * caustic;
    if (clear_water) {
        falloff = exp(-vec3(0.29, 0.12, 0.085) * max(0.0, path));
        float cell = abs(low.x + swell.y * 0.57);
        float lace = 1.0 - smoothstep(0.006, 0.024 + fwidth(cell), cell);
        focus += 0.54 * lace * open * (0.46 + caustic);
    }
    vec3 water = mix(deep_tint, floor_color * (0.93 + focus), falloff);
    vec3 reflected = reflect(-toward, n);
    vec3 sky = mix(vec3(0.86, 0.81, 0.72), vec3(0.25, 0.45, 0.72), max(0.0, reflected.y));
    sky *= mix(vec3(0.083, 0.098, 0.17), vec3(1.0), day);
    vec3 light = sky;
    if (reflect_scene) {
        vec2 base = vec2(SCREEN_UV.x, 1.0 - SCREEN_UV.y);
        // Slopes facing the viewer pull reflected features into longer,
        // interrupted vertical streaks. Lateral distortion weakens at grazing.
        vec2 ripple = vec2(-(0.038 + 0.12 * abs(toward.y)) * bend.x, 0.15 * bend.y - 0.47 * bend.z);
        vec2 edge = min(base, 1.0 - base);
        // Compress only the component moving out of range at the viewport edge.
        // Fading to an unrelated sky colour leaves a bright frame in dark bays.
        vec2 weight = smoothstep(vec2(0.0), abs(ripple) + 0.001, edge);
        vec2 sample_uv = base + ripple * open * weight * mix(0.46, 0.96, gust);
        // A rough specular lobe spans multiple mirror texels. Filter
        // before tone mapping so glints do not break into isolated squares.
        vec2 duv = (vec2(0.60,1.18)+vec2(0.34,0.68)*distant)/vec2(textureSize(mirror,0));
        light = textureLod(mirror, sample_uv, 0.0).rgb*0.36;
        light += (textureLod(mirror, sample_uv+duv, 0.0).rgb +
                  textureLod(mirror, sample_uv-duv, 0.0).rgb +
                  textureLod(mirror, sample_uv+vec2(duv.x,-duv.y),0.0).rgb +
                  textureLod(mirror, sample_uv+vec2(-duv.x,duv.y),0.0).rgb)*0.16;
        // At grazing angles the mirrored camera can see sky through the
        // open underside of a cliff. Constrain that bright strip using
        // reflections just in front of it, with a gradual roughness falloff.
        float grazing = (1.0 - smoothstep(0.13, 0.26, abs(toward.y))) * smoothstep(73.0, 131.0, z);
        if (grazing > 0.001) {
            vec3 near_shore = textureLod(mirror, sample_uv - vec2(0.0, 0.026), 0.0).rgb;
            vec3 near_bay = textureLod(mirror, sample_uv - vec2(0.0, 0.048), 0.0).rgb;
            vec3 occluded = min(light, min(near_shore, near_bay) * 1.3 + vec3(0.045));
            light = mix(light, occluded, grazing * 0.94);
        }
    }
    float facing = clamp(dot(n, toward), 0.0, 1.0);
    float fresnel = 0.0204 + 0.9796 * pow(1.0 - facing, 5.0);
    // The captured image already contains scene fog and filmic compression.
    // Recover contrast on shaded mirror patches without re-fogging the water.
    float shore = smoothstep(0.86, 1.0, 1.0 - abs(toward.y)) * smoothstep(38.0, 125.0, z);
    // Suppress narrow repeated peaks from shop lights on rough water
    // without darkening a still sky or doubling the tone-mapped highlights.
    float grazing_lights = (1.0 - day) * (1.0 - shore);
    float shine = max(light.r, max(light.g, light.b));
    light /= 1.0 + 1.5 * grazing_lights * shine;
    light *= mix(mix(0.58, 0.63, day), 1.0, shore) + min(vec3(0.72), light * light * 0.72);
    float reflection = 1.0 - pow(max(0.0, 1.0 - fresnel), mix(1.36, 1.0, day));
    float sky_access = 0.82+0.18*clamp(sunlight.g,0.0,1.0);
    // The bottom was already shaded by the opaque pass. Only the light
    // scattered by deep water should be modulated a second time.
    float scattering = mix(mix(0.19,0.32,day)*sky_access, 0.92, falloff.g);
    vec3 color = mix(water*scattering, light, reflection);
    // Cook-Torrance sun glints with a cap on unresolved specular peaks.
    vec3 beam = normalize(sun_dir);
    vec3 h = normalize(beam + toward);
    float nh = max(0.0, dot(h, n));
    float nl = max(0.0, dot(n, beam));
    float vh = max(0.0, dot(h, toward));
    float alpha2 = mix(0.00026, 0.00128, distant);
    float denominator = nh * nh * (alpha2 - 1.0) + 1.0;
    float brdf = alpha2 / (PI * denominator * denominator);
    float key_fresnel = 0.0204 + 0.9796 * pow(max(0.0, 1.0 - vh), 5.0);
    float visibility = min(1.0, 2.0 * nh * min(nl, facing) / max(vh, 0.001));
    float spec = key_fresnel * brdf * visibility / (4.0 * max(0.1, facing));
    // Broad reflected radiance already comes from the planar camera. Add
    // only the unresolved disk of the sun, with a soft shoulder for AgX.
    float scatter = smoothstep(0.015, 0.38, spec);
    vec3 hue = sunlight / max(0.001, max(max(sunlight.r, sunlight.g), sunlight.b));
    vec3 disk = sunlight * mix(hue * hue, vec3(1.0), 0.15);
    float sun_access = reflect_scene ? mix(0.22, 1.0, smoothstep(0.035, 0.49, light.r)) : 1.0;
    color += disk * (1.02 * spec / (1.02 + spec)) * open * scatter * sun_access;
    float fleck = texture(wave_texture, coast * vec2(0.33, 0.53) + low * 0.08 + clock * 0.013).r;
    float lace = smoothstep(0.48, 0.78, fleck + low.y * 0.35 - water_path * 0.41);
    vec3 foam = mix(vec3(0.15, 0.2, 0.27), vec3(0.79, 0.88, 0.95), day);
    color = mix(color, foam, mix(0.06, 0.40, smoothstep(9.0, 42.0, z)) * lace);
    // The mirror has already traversed the atmosphere. Give just the
    // residual path to the eye the same extinction as the adjacent terrain.
    float optical_depth = max(z, 0.0) * stage_haze.w;
    float scatter_path = mix(1.0, 0.58, reflection * (1.0 - shore));
    ALBEDO = mix(stage_haze.rgb, color, exp(-optical_depth * scatter_path));
    vec4 horizon = INV_PROJECTION_MATRIX * vec4(0.0, 0.0, 0.0, 1.0);
    float far_plane = -horizon.z / max(0.00001, horizon.w);
    ALPHA = 1.0 - smoothstep(0.78 * far_plane, far_plane * 0.98, z);
    // Reveal submerged geometry using the original depth, before refraction.
    // Preserve the deep background, shore and horizon as spatial references.
    if (inspect_equipment) {
        float vertical = water_path * max(abs(toward.y), 0.08);
        ALPHA *= mix(0.09, 1.0, smoothstep(1.8, 3.6, vertical));
    }
}
