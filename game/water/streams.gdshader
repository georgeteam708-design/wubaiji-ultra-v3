shader_type spatial;
render_mode cull_disabled, depth_draw_never, skip_vertex_transform, blend_mix, fog_disabled;

// The launch texture is raw linear flow plus three sRGB fixture channels.
uniform sampler2D background : hint_screen_texture, filter_linear, repeat_disable;
uniform sampler2D launches : filter_nearest, repeat_disable;
uniform sampler2D axes : filter_nearest, repeat_disable;
uniform sampler2D lamp_pivots : filter_nearest, repeat_disable;
uniform bool has_lamp_rigs;
uniform sampler2D fixture_lenses : filter_nearest, repeat_disable;
uniform bool has_fixture_lenses;
uniform vec4 cluster_heads = vec4(-1.0);
uniform vec4 cluster_weights = vec4(0.0);
varying float scatter_response;
global uniform vec4 stage_weather;
varying vec3 lens_axis;
uniform sampler2D turbulence : filter_linear_mipmap, repeat_enable;
uniform float water_y;
uniform float clock;
uniform float park_visibility = 1.0;
uniform float launch_hz;
uniform int row;
uniform float subtick;
global uniform float stage_daylight;
global uniform vec4 stage_haze;
varying float drop_scale;
varying vec3 tint;
varying vec4 film;
varying vec3 point;
varying float fraction_along;

vec4 spray_random(float id) {
    vec4 p = fract(id * vec4(0.1031, 0.1099, 0.0973, 0.1277));
    p += dot(p, p.wzxy + 33.33);
    return fract((p.xxyz + p.yzzz) * p.zywx);
}

vec4 flow_at(float age, int jet) {
    int rows = textureSize(launches, 0).y;
    float dt = clamp(age * launch_hz - subtick, 0.0, float(rows - 1));
    int j = (row - int(dt) + rows) % rows;
    vec4 a = texelFetch(launches, ivec2(jet, j), 0);
    vec4 b = texelFetch(launches, ivec2(jet, (j + rows - 1) % rows), 0);
    return mix(a, b, fract(dt));
}

#include "slot_axis.gdshaderinc"

// A small subset of fixtures rotate. Their own history is indexed by motor
// slot, never by the order of instances inside a visual batch.
vec3 launch_orientation(float age, int motor, vec3 fallback, bool sheet, inout vec3 across) {
    int rows = textureSize(axes, 0).y;
    float dt = clamp(age * launch_hz - subtick, 0.0, float(rows - 1));
    int j = (row - int(dt) + rows) % rows;
    vec4 a = texelFetch(axes, ivec2(motor, j), 0);
    vec4 b = texelFetch(axes, ivec2(motor, (j + rows - 1) % rows), 0);
    if (sheet && a.a < 1.0 && b.a < 1.0) {
        // Interpolate vectors, never cyclic turn bytes (255 -> 0).
        vec3 newer = sheet_across(a);
        vec3 older = sheet_across(b);
        // An abrupt cue reversal must not collapse the slot into a point.
        across = dot(newer, older) < -0.95
            ? (fract(dt) < 0.5 ? newer : older) : mix(newer, older, fract(dt));
    }
    vec3 direction = mix(a.rgb, b.rgb, fract(dt)) * 255.0 - vec3(128.0);
    return dot(direction, direction) > 0.2 ? normalize(direction) : fallback;
}

vec3 orientation_at(float age, int motor, vec3 fallback) {
    vec3 unused_axis = vec3(0.0);
    return launch_orientation(age, motor, fallback, false, unused_axis);
}

// Same horizontal drag and slot gravity integral as native FountainSimulation.
float jet_drift(float age) {
    float x = age * 0.12;
    return x < 0.05 ? age * (1.0 - x * 0.5 + x * x / 6.0 - x * x * x / 24.0)
                    : (1.0 - exp(-x)) / 0.12;
}

float slot_fall(float age, float drift) {
    float x = 0.12 * age;
    return x < 0.05 ? age * age * (0.5 - x / 6.0 + x * x / 24.0)
                    : (age - drift) / 0.12;
}

// Relative Henyey-Greenstein phase, normalized to an isotropic scatterer.
float spray_phase(float cosine) {
    float d = max(0.01, 1.1225 - 0.70 * cosine);
    return 0.8775 * inversesqrt(d * d * d);
}

// Evaluate the installed lenses outside the shadowed Forward+ pool.
// The mechanical arm follows the current motor sample, never the historic
// direction of a water parcel. Retire this term as real lights fade in.
vec3 fixture_light(vec3 world, vec3 eye, int slot, int motor, vec3 up, vec3 base) {
    vec4 installation = vec4(0.0);
    if (has_lamp_rigs && motor >= 0) installation = texelFetch(lamp_pivots, ivec2(slot, 4), 0);
    bool registered = installation.w != 0.0;
    bool sleeve = installation.w < 0.0;
    bool moving = registered && (sleeve || texelFetch(lamp_pivots, ivec2(slot, 0), 0).w > 0.0);
    float share = 0.0;
    if (registered) {
        vec4 hit = vec4(1.0) - step(vec4(0.5), abs(cluster_heads - vec4(float(slot))));
        share = dot(hit, cluster_weights);
        if (share >= 1.0) return vec3(0.0);
    }
    vec3 aim = moving ? orientation_at(0.0, motor, up) : up;
    int count = int(abs(installation.w));
    if (!registered && has_fixture_lenses) count = int(texelFetch(fixture_lenses, ivec2(slot, 0), 0).w);
    vec2 lamp_profile = has_fixture_lenses ? texelFetch(fixture_lenses, ivec2(slot, 8), 0).xy : vec2(15.0, 5.4);
    float range_sq = lamp_profile.x * lamp_profile.x;
    float cutoff = sleeve ? 0.96363045 : 0.91706007;
    mat3 pose = mat3(1.0);
    if (sleeve) {
        mat3 mount = mat3(texelFetch(lamp_pivots, ivec2(slot, 5), 0).xyz,
                          texelFetch(lamp_pivots, ivec2(slot, 6), 0).xyz,
                          texelFetch(lamp_pivots, ivec2(slot, 7), 0).xyz);
        vec3 local = transpose(mount) * aim;
        float r = length(local.yz);
        vec2 cs = r > 0.0001 ? local.yz / r : vec2(1.0, 0.0);
        pose = mount * mat3(vec3(r, -cs * local.x), local, vec3(0.0, -cs.y, cs.x));
    }
    vec3 irradiance = vec3(0.0);
    for (int i = 0; i < max(1, count); i++) {
        vec3 source = base - aim * 0.15;
        if (registered) {
            vec4 pivot = texelFetch(lamp_pivots, ivec2(slot, i), 0);
            source = sleeve ? installation.xyz + pose * pivot.xyz : pivot.xyz + aim * pivot.w;
        } else if (count > 0) {
            source = texelFetch(fixture_lenses, ivec2(slot, i), 0).xyz;
        }
        vec3 delta = world - source;
        float d2 = max(dot(delta, delta), 0.00001);
        vec3 ray = delta * inversesqrt(d2);
        float cosine = dot(ray, aim);
        if (cosine <= cutoff || d2 >= range_sq) continue;
        float cone = 1.0 - pow(max(0.0, 1.0 - cosine) / (1.0 - cutoff), 1.4);
        float normalized = d2 / range_sq;
        float window = 1.0 - normalized * normalized;
        float power = lamp_profile.y * window * window * pow(max(0.16, d2), -0.775);
        float path = clamp((water_y - source.y) / max(0.05, ray.y), 0.0, sqrt(d2));
        vec3 transmission = exp(-vec3(0.32, 0.126, 0.046) * path);
        irradiance += transmission * (power * cone * spray_phase(dot(ray, eye)));
    }
    return irradiance * (1.0 - share);
}

vec2 wind_deflection(float age) {
    // Integrate horizontal drag relative to the wind velocity.
    return vec2(2.3,0.54)*max(0.0, stage_weather.z-0.1)*(age-jet_drift(age));
}

#include "airburst.gdshaderinc"

void vertex() {
    lens_axis=vec3(1.0,0.0,0.0);
    vec3 origin = MODEL_MATRIX[3].xyz;
    float radius = length(MODEL_MATRIX[0].xyz);
    float section_radius = length(MODEL_MATRIX[1].xyz);
    drop_scale = 0.0;
    float height = INSTANCE_CUSTOM.w;
    int slot = int(INSTANCE_CUSTOM.x);
    int motor = int(INSTANCE_CUSTOM.y);
    int type_id = int(INSTANCE_CUSTOM.z);
    bool curved_slot = type_id == 11;
    if (curved_slot) type_id = 1;
    bool curtain = type_id == 4;
    bool airburst = type_id == 3;
    bool vario = type_id == 5;
    bool numeric = type_id == 0 && motor >= 0;
    bool compact = numeric || airburst;
    vec3 axis = normalize(MODEL_MATRIX[1].xyz);
    vec3 across = normalize(MODEL_MATRIX[0].xyz);
    float g = 9.81;
    float lever = max(0.0, length(MODEL_MATRIX[2].xyz) - 1.0);
    float gnd = max(0.0, origin.y + lever * axis.y - water_y);
    float rise = sqrt(2.0 * height / g);
    float period = rise + sqrt(2.0 * (height + gnd) / g);
    bool dispersed = UV2.x == 7.0;
    float family = dispersed ? 0.0 : UV2.x;
    bool micro = UV2.y >= 1.0;
    float token = fract(UV2.y);
    // Stable fixture ID survives a change of order in the close-up pool.
    float key = mod(float(slot), 197.0) * 79.0 + token * 1652.0 + (micro ? 851.29 : 11.77);
    if (airburst && has_burst_events && family < 4.5) {
        if (family < 0.5) {
            // Decode one stable quad from the two launch endpoints.
            key += (VERTEX.y + VERTEX.z) * 1723.71 + (dispersed ? 443.0 : 0.0);
            UV.y = float(VERTEX.y > VERTEX.z);
        }
        key += family * 43.337;
        vec4 droplet;
        float progress;
        float scale;
        vec3 light_flux;
        point = burst_packet(slot, origin, axis, rise, period, CAMERA_POSITION_WORLD,
            INV_VIEW_MATRIX[0].xyz, INV_VIEW_MATRIX[1].xyz,
            abs(PROJECTION_MATRIX[1].y) * VIEWPORT_SIZE.y, key, micro,
            CAMERA_POSITION_WORLD.y < water_y, vec2(UV.x, UV.y * 2.0 - 1.0),
            droplet, progress, scale, light_flux);
        film = droplet;
        fraction_along = progress;
        drop_scale = scale;
        tint = light_flux;
        VERTEX = (VIEW_MATRIX * vec4(point, 1.0)).xyz;
    } else {
    vec4 seed = spray_random(key);
    // Stratified times keep neighbouring parcels on the steering curve.
    // Phase stays emitter-local when the particle budget changes.
    float spacing = VERTEX.x;
    float sample_t = seed.x;
    if ((family == 1.0 || family == 2.0) && compact) {
        sample_t = token + fract(float(slot) * 0.61803399) + (seed.x - 0.5) * 0.22 * spacing;
    }
    float cycle = fract(sample_t + clock / period);
    // Reserve a stratified subset of the existing cohort for glints on
    // the descending column. The return shares the original launch history.
    bool return_glint = compact && family == 1.0 && mod(round(token / spacing), 3.0) < 0.5;
    bool throw_arc = type_id == 0 && (motor >= 0 || axis.y < 0.985 || gnd > 0.6);
    float span = (throw_arc || dispersed) ? period : rise * 0.98;
    float age = family < 0.5 ? UV.y * span : cycle * period;
    // Find the launch contributing to the local impact without expanding the
    // stream history into CPU-side particle positions.
    vec4 current = texelFetch(launches, ivec2(slot, row), 0);
    if (family > 4.5) {
        age = 0.0;
    } else if (family > 2.5) {
        float vy = axis.y * sqrt(current.x) * rise;
        age = vy + sqrt(vy * vy + 2.0 * gnd / g);
        if (motor >= 0) {
            // Correct the initial flight estimate for the actual aiming
            // direction at launch. Prevents impact patches running ahead.
            vy = orientation_at(age, motor, axis).y * sqrt(flow_at(age, slot).x) * rise;
            age = vy + sqrt(vy * vy + 2.0 * gnd / g);
        }
    }
    if (curtain) {
        age = sqrt(2.0 * gnd / g) * (family < 0.5 ? UV.y : 1.0);
    } else if (motor >= 0) {
        axis = launch_orientation(age, motor, axis, type_id == 1, across);
        vec3 spindle = cross(across, axis);
        if (length(spindle) > 0.001) across = normalize(cross(axis, spindle));
    }
    // A moving nozzle and every parcel it emitted share a pivot, but
    // each parcel retains its direction and outlet at its own birth time.
    origin += axis * lever;
    if (curved_slot) {
        float u = family < 0.5 ? UV.x : seed.z * 2.0 - 1.0;
        origin += across * (u * 0.260) - axis * (u * u * 0.043);
    }
    gnd = max(0.0, origin.y - water_y);
    vec4 launch = flow_at(age, slot);
    float pressure = launch.x;
    // When all four corners of a quad have zero flow, collapse the quad
    // before any lighting, drag or noise. Retain old cohorts after a cut.
    if (pressure <= 0.001 && family > 0.5 && family < 4.5) {
        film = vec4(0.0);
        fraction_along = 0.0;
        tint = vec3(0.0);
        point = origin;
        VERTEX = vec3(0.0, 0.0, 1.0);
    } else {
    float speed = rise * g * sqrt(pressure);
    float apex = max(speed * max(axis.y, 0.16) / g, 0.002);
    float vy = axis.y * speed / g;
    float landing = vy + sqrt(vy * vy + 2.0 * gnd / g);
    float fraction = age / apex;
    float crown = 1.0 - smoothstep(0.04, 0.31, abs(1.0 - fraction));
    float upright = smoothstep(0.935, 0.999, axis.y);
    float night = 1.0 - stage_daylight;
    float drift = jet_drift(age);
    float detachment = 0.0;
    vec3 sweep = vec3(0.0);
    float energy = smoothstep(0.001, 0.08, pressure);
    if (family < 0.5 && !curtain) {
        float other_age = VERTEX.z * span;
        float other_speed = rise * g * sqrt(flow_at(other_age, slot).x);
        vec3 other_axis = axis;
        vec3 other_across = across;
        if (motor >= 0) {
            other_axis = launch_orientation(other_age, motor, normalize(MODEL_MATRIX[1].xyz),
                type_id == 1, other_across);
        }
        vec3 gradient = other_axis * other_speed - axis * speed;
        float split = length(gradient) * max(age, other_age);
        if (numeric) {
            sweep = (gradient * vec3(drift, age, drift) + (other_axis - axis) * lever) / (other_age - age);
        }
        // Never draw a line between two distant launched cohorts. Where
        // steering is fast, let the ballistic droplets carry the arc.
        if (numeric && min(speed, other_speed) > 0.2) {
            // A turning head spreads a given volume over a longer arc.
            // Fade with that extension, breaking only at a true discontinuity.
            detachment = 1.0 - (1.0 - smoothstep(1.4, 2.9, split)) / (1.0 + 0.42 * split);
        } else {
            detachment = smoothstep(0.18, 0.85, split);
            // Unlike a round jet, a slot can turn with an unchanged axis.
            // Break just the stretched segment, retaining ballistic drops.
            if (type_id == 1) {
                float turn = length(other_across - across);
                detachment = max(detachment, smoothstep(0.52, 1.41, turn));
            }
        }
        energy *= 1.0 - detachment;
    }
    vec3 camera_x = INV_VIEW_MATRIX[0].xyz;
    vec3 camera_y = INV_VIEW_MATRIX[1].xyz;
    vec3 world = origin;
    // Retain subpixel jets under TAA at engineering scales. The width floor
    // tracks pixel footprint, independent of gravity or the authored path.
    // Forward+ flips the vertical projection on Vulkan. A signed scale
    // removes every minimum footprint, including the distant spray beads.
    float scale_y = abs(PROJECTION_MATRIX[1].y) * VIEWPORT_SIZE.y;
    float pixel = min(0.31, 2.0 * distance(origin, CAMERA_POSITION_WORLD) / scale_y);
    // Conservation of discharge Q=A*v before breakup. Only the optical
    // footprint has a minimum, never the physical radius in metres.
    vec3 parcel_v = axis*speed - vec3(0.0,g*age,0.0);
    float section = sqrt(clamp(speed/max(length(parcel_v),0.35),0.33,2.56));
    float bore = radius*section*(0.74+0.26*pressure);
    // The hydraulic bore remains unchanged. Entrained air and ligaments
    // broaden the optical section with distance from the physical lip.
    float travel_m = age * speed;
    float mixing = (airburst ? 0.065 : 0.054) * (1.0 - exp(-travel_m * 0.146));
    float opening = smoothstep(0.0, 0.47, travel_m);
    float width = mix(bore, section_radius * (0.72 + 0.28 * pressure) + mixing, opening);
    if (type_id == 2) width *= 2.2;
    float alpha = 1.0;
    vec2 corners = vec2(UV.x, UV.y * 2.0 - 1.0);

    vec3 lamp = pow(current.yzw, vec3(2.2));
    float lamp_power = max(lamp.r, max(lamp.g, lamp.b));
    if (curtain && family < 0.5) {
        float fall = UV.y;
        world.y -= 0.5 * g * age * age;
        float twist = (clock - age) * 20.0 + origin.x * 5.4 + seed.x * 6.2;
        world.xz += (sin(vec2(twist, twist * 0.83)) * 0.04 + vec2(0.14, 0.009)) * fall * fall;
        vec3 profile = normalize(cross(vec3(0.0, 1.0, 0.0), CAMERA_POSITION_WORLD - world) + vec3(0.00001));
        world += profile * UV.x * max(section_radius, 0.049) * (0.79 + 0.58 * fall) * energy;
        alpha = 0.46 - 0.09 * fall;

    } else if (family < 0.5) {
        // Continuous rising film separates into ribbons as it slows down.
        float t = clock - age;
        float phase = float(INSTANCE_ID) * 8.3 + token * 17.2;
        // Old, low-pressure samples can be far past impact. Bound the tip
        // width before multiplying by alpha so a closed jet costs no overdraw.
        float tip = min(fraction, 1.0);
        vec2 wobble = sin(vec2(phase, phase * 1.82) + vec2(17.3, 22.1) * t);
        float ruffle = 0.5 + 0.5 * sin(phase + t * 24.0 + 1.42 * sin(phase * 0.67 + t * 10.0));
        vec3 ribbon = axis;
        if (type_id == 1) ribbon = normalize(axis + across * (UV.x * 0.4142));
        world.xz += ribbon.xz * speed * drift;
        if (type_id == 1) world.y += ribbon.y * speed * drift - g * slot_fall(age, drift);
        else world.y += ribbon.y * speed * age - 0.5 * g * age * age;
        if (type_id == 2) world.xz += wobble * 0.16 * age;
        float spread = airburst ? 0.008 : (numeric ? 0.008 : 0.016);
        world.xz += wobble * age * spread * (0.44 + 0.56 * tip);
        vec3 facing = normalize(CAMERA_POSITION_WORLD - world);
        if (dispersed) {
            float returning = smoothstep(0.7, 1.44, fraction);
            float travel = min(2.5, max(0.0, age - apex * 0.85));
            world.xz += (vec2(0.22, 0.054) * travel * (0.8 + stage_weather.z)
                + vec2(0.147, 0.052) * age * returning * (0.6 + stage_weather.z)) * upright;
        }
        // Project the flight tangent, not the initial firing direction.
        // The latter collapses the arc near its apex when viewed end-on.
        vec3 tangent = ribbon * speed - vec3(0.0, age * g, 0.0);
        tangent.xz *= exp(-age * 0.12);
        vec3 edge = cross(tangent + sweep, facing);
        // Preserve the winding at the top of a near-vertical jet.
        if (axis.y > 0.985 && dot(edge, cross(axis, facing)) < 0.0) edge = -edge;
        edge = length(edge) > 0.001 ? normalize(edge) : camera_x;
        lens_axis = vec3(dot(camera_x,edge),dot(camera_y,edge),bore/max(pixel,0.0001));
        float end_fade = 1.0 - smoothstep(0.966, 1.0, age / max(landing, 0.001));
        // Filter the full section at the parcel's depth. Width does not
        // depend on the time of day, lamp colour or the glow post-process.
        float footprint = min(0.31, 2.0 * distance(world, CAMERA_POSITION_WORLD) / scale_y);
        float minimum = (airburst ? 2.32 : (numeric ? 1.86 : 2.25)) * footprint;
        // Preserve the bore at the lip. Reduce the optical envelope only
        // after the jet has lifted clear of the nozzle.
        float envelope = compact ? mix(1.52, 1.29, opening) : 1.52;
        float extent = max(minimum, width * envelope) * (0.96 + tip * tip * 0.15 + ruffle * 0.29);
        if (compact && !dispersed) {
            // The last continuous sheets fray into short, separated strands.
            // Move their crests independently, retaining the launch anchor.
            float fretting = smoothstep(0.16, 0.87, fraction);
            float packet = sin(19.0 * t + phase) + 0.41 * sin(29.0 * t + 1.31 * phase);
            world.xz += (wobble * 0.032 + vec2(packet, -packet) * 0.018) * fretting;
            extent *= 1.0 + 0.21 * fretting * packet;
        }
        if (type_id == 1) extent = 0.0;
        if (dispersed) {
            float spreading = smoothstep(0.22, 1.27, fraction);
            // Bound the screen footprint in a close-up, and cull envelopes
            // of unlit heads and the reflected eye before rasterization.
            float max_size = 38.0 * distance(world, CAMERA_POSITION_WORLD) / scale_y;
            extent = min(max_size, 0.17 + radius * 2.2 + spreading * min(0.49, age * 0.37));
            // Where the vertical tangent changes sign, contract the sleeve
            // into the spray rather than drawing a horizontal cap.
            float cap = upright * (1.0 - smoothstep(0.0, 0.23, abs(1.0 - fraction)));
            extent *= 1.0 - 0.94 * cap;
            edge = normalize(mix(edge, camera_x * sign(dot(edge, camera_x) + 0.00001), cap));
            energy *= smoothstep(0.001, 0.07, lamp_power) * step(water_y, CAMERA_POSITION_WORLD.y);
            if (type_id != 0 && !airburst && !vario) energy = 0.0;
        }
        world += edge * UV.x * extent * energy * end_fade;
        alpha = (1.0 - smoothstep(0.33, 0.95, fraction)) * (0.41 + 0.23 * ruffle);
        if (throw_arc) {
            float bend = 0.46 + 0.4 * smoothstep(0.10, 0.53, 1.0 - axis.y);
            alpha = max(alpha, bend * (0.62 + 0.33 * ruffle)) * end_fade;
        }
        if (numeric) {
            alpha *= mix(0.66, 0.47, smoothstep(0.48, 1.08, fraction));
            alpha *= mix(1.0, 0.27, smoothstep(1.04, 1.86, fraction));
        } else if (airburst) {
            alpha *= mix(0.26, 0.08, smoothstep(0.13, 0.61, fraction));
        }
        // Finish the narrow coherent core at the crown. Returning water
        // is carried by drops, not by a second straight luminous line.
        if (type_id == 0 || airburst) {
            float column = upright * (1.0 - smoothstep(0.85, 1.03, fraction));
            alpha = mix(alpha, max(alpha, 0.69 + 0.16 * ruffle), column);
            alpha *= 1.0 - upright * smoothstep(0.64, 0.976, fraction);
            if (airburst) alpha *= 1.0 - 0.58 * smoothstep(0.17, 0.81, fraction);
            // The faster coherent phase gives way to atomized spray. Avoid
            // tracing the entire parabolic return with a continuous bright wire.
            if (numeric) {
                float rupture = smoothstep(0.43, 1.09, fraction);
                float tumble = 0.48 + 0.52 * ruffle;
                alpha *= mix(1.0, mix(0.61, 0.12, upright) * tumble, rupture);
            }
        }
        if (vario || type_id == 2) alpha *= 0.34;
        if (dispersed) {
            float below = 1.0 - smoothstep(1.11, 1.93, fraction);
            float column = smoothstep(0.28, 1.1, max(0.0, age * speed));
            float scatter = 0.008 + 0.008 * column + 0.035 * crown;
            scatter *= mix(0.75, 1.5, smoothstep(0.02, 0.64, lamp_power - min(lamp.r, min(lamp.g, lamp.b))));
            float view_weight = smoothstep(1.8, 10.0, distance(world, CAMERA_POSITION_WORLD));
            alpha = scatter * below * end_fade * (0.32 + 0.68 * view_weight) * night;
        }

    } else if (family < 2.5) {
        float haze = step(1.5, family);
        float theta = seed.z * TAU;
        if (vario) theta = floor(seed.z * 6.0) * (TAU / 6.0) + 0.16 * (seed.x - 0.5);
        if (type_id == 6) theta += (clock - age) * 4.0;
        vec2 radial = vec2(cos(theta), sin(theta));
        float plume = smoothstep(0.06, 0.86, fraction);
        float variation = airburst ? mix(0.015, 0.092, plume) : (numeric ? mix(0.003, 0.007, plume) : 0.019);
        float packet = sin((clock - age) * 28.1 + float(slot) * 8.2 + 0.8 * sin(17.31 * (clock - age)));
        // Fast and slow parcels cluster at the crest, then diverge during
        // descent. Breakup follows launch time so it travels with the stream.
        float aeration = numeric ? smoothstep(0.17, 0.87, fraction) : 0.0;
        variation += aeration * (0.031 + 0.014 * packet);
        float velocity = speed * (1.0 + variation * (seed.w - 0.5));
        if (airburst) velocity *= 1.0 + 0.013 * packet * plume;
        vec3 motion = axis * velocity;
        vec3 thin = cross(axis, across);
        vec3 side = across * radial.x + thin * radial.y;
        float aperture = 0.017;
        if (type_id == 2) aperture = 0.60;
        if (type_id == 6) aperture = 0.25;
        if (vario) aperture = 0.10;
        float radial_scale = vario ? (0.97 + 0.06 * seed.y) : seed.y * (compact ? 0.18 : 1.0);
        if (type_id == 1) {
            vec3 launch_dir = axis + (across * (seed.z * 2.0 - 1.0) + thin * ((seed.y - 0.5) * 0.05)) * 0.4142;
            motion = normalize(launch_dir) * velocity;
        } else {
            motion += side * (velocity * radial_scale * aperture);
        }
        world.xz += motion.xz * drift;
        if (type_id == 1) world.y += motion.y * drift - g * slot_fall(age, drift);
        else world.y += motion.y * age - 0.5 * g * age * age;
        motion.y -= g * age;
        motion.xz *= exp(-0.12 * age);
        float drift_after_apex = max(0.0, age - apex * 0.85);
        float breakup = compact ? 0.018 : (0.4 * aperture + 0.02);
        float dispersion = radius * seed.y + breakup * drift_after_apex * drift_after_apex;
        if (airburst) {
            // A narrow clear spine surrounded by increasingly separated drops.
            dispersion += plume * plume * (0.036 + 0.051 * seed.y) * age;
            dispersion += seed.x * seed.x * (0.016 + 0.036 * plume) * smoothstep(0.0, 0.32, age);
            dispersion *= 0.81 + 0.31 * packet;
            world.xz += vec2(packet, sin(4.7 * (clock - age) + float(slot))) * min(age, 1.2) * 0.016;
        }
        if (numeric) {
            float open = smoothstep(0.40, 1.1, fraction);
            float spread_m = mix(0.019, mix(0.13, 0.224, upright), open);
            spread_m *= 0.88 + 0.24 * packet + 0.33 * seed.z;
            dispersion += spread_m * seed.y * age * (0.41 + 0.97 * seed.x);
        }
        if ((numeric || airburst || type_id == 0) && haze < 0.5) {
            // A slight common cross-drift segregates the return plume from
            // the rising water. The gust is sampled at launch, not per frame.
            float returning = smoothstep(0.7, 1.44, fraction);
            float flight = age * returning * upright;
            // Wind entrains the lighter falling spray into a distinct
            // downwind arc after it slows at the top.
            float travel = min(2.5, drift_after_apex);
            if (return_glint) {
                float relative = max(fraction - 0.94, 0.0);
                dispersion *= mix(1.0, 0.48, smoothstep(0.0, 0.18, relative));
                dispersion += min(0.32, relative) * seed.w * 0.28;
            }
            world.xz += vec2(0.22, 0.054) * upright * travel * (0.8 + stage_weather.z);
            float gust = 0.86 + 0.14 * sin(1.3 * (clock - age) + 0.31 * origin.z);
            world.xz += vec2(0.147, 0.052) * gust * flight * (0.6 + stage_weather.z);
            dispersion += seed.y * flight * 0.039;
        }
        // Fine spray stays near the emitting parcels at first. Drag entrains
        // it farther downwind as the larger returning drops accelerate.
        float entrainment = smoothstep(0.81, 1.6, fraction);
        dispersion += haze * (0.18 + 0.25 * seed.w) * plume * age
            * (numeric ? 0.28 + 0.53 * entrainment : 1.0);
        if (numeric && haze > 0.5) {
            float drift_time = max(0.0, age - 0.72 * apex);
            world.xz += vec2(0.24, 0.068) * (0.75 + stage_weather.z) * min(2.7, drift_time);
        }
        world.xz += radial * dispersion;
        vec2 screen_motion = vec2(dot(camera_x, motion), dot(camera_y, motion));
        float projected = length(screen_motion);
        float elongation = 0.016 * projected;
        if (numeric && haze < 0.5 && pressure > 0.001) {
            // A swept spray follows the locus of successive launches. The
            // instantaneous velocity alone points across that arc.
            float dt = period * spacing;
            float speed2 = rise * g * sqrt(flow_at(age + dt, slot).x);
            vec3 axis2 = orientation_at(age + dt, motor, axis);
            vec3 delta = (axis2 * speed2 - axis * speed) * vec3(drift, age, drift);
            delta += motion * dt + (axis2 - axis) * lever;
            float continuous = 1.0 - smoothstep(0.36, 0.85, length(delta));
            vec2 track = vec2(dot(camera_x, delta), dot(camera_y, delta));
            screen_motion = mix(screen_motion * dt, track, continuous);
            projected = length(screen_motion);
            elongation = mix(0.55 * elongation, min(0.32, 1.08 * projected), continuous);
        }
        vec2 tangent = projected > 0.001 ? screen_motion / projected : vec2(0.0, 1.0);
        vec2 normal = vec2(tangent.y, -tangent.x);
        float bead = mix(0.012 + 0.039 * seed.w, 0.23 + 0.51 * seed.y, haze);
        float natural = bead * clamp(0.6 + radius * 5.0, 0.6, 1.65);
        if (numeric && haze < 0.5) natural *= 1.12 + 0.48 * plume;
        if (airburst && haze < 0.5) natural *= 0.78 + 0.45 * plume;
        // A returning drop can pass the lens even if its emitter is far away.
        // Below 15 m resolve individual drops with a short exposure. Only
        // aggregate them into a larger optical footprint in the far field.
        float range_m = distance(world, CAMERA_POSITION_WORLD);
        float near_lens = 1.0 - smoothstep(13.0, 48.0, range_m);
        if (haze < 0.5) {
            natural = mix(natural, 0.0017 + 0.0042 * seed.w * seed.w, near_lens);
            elongation = mix(elongation, min(0.013, 0.00066 * length(motion)), near_lens);
        }
        if (haze < 0.5) {
            // Subpixel highlights cluster around the slow crest and
            // contract away from it without stretching all the way down.
            float fall = smoothstep(0.85, 1.31, fraction);
            elongation = min(elongation, mix(0.085, 0.036, fall));
            if (return_glint) {
                float shower = smoothstep(0.94, 1.18, fraction) * upright;
                elongation += shower * min(0.068, abs(motion.y) * 0.006) * (1.0 - 0.89 * near_lens);
                natural *= 1.0 + 0.43 * shower;
            }
            natural *= mix(1.0, 0.64 + 0.32 * crown, fall);
        }
        pixel = min(0.31, 2.0 * range_m / scale_y);
        // Cap the angular diameter of distant returns, keeping the fluid
        // granular as a group of outlets recedes into the background.
        if (numeric && haze < 0.5) {
            natural = min(natural, 0.008 + 0.00086 * range_m);
        }
        if (compact && haze < 0.5) {
            // One far sample represents a small cluster of returning beads,
            // not an isolated pixel. Keep individual drops in a close view.
            float swarm = smoothstep(0.19, 0.88, fraction) * (1.0 - smoothstep(1.13, 1.74, fraction));
            float far_field = smoothstep(9.0, 32.0, range_m);
            natural *= 1.0 + far_field * swarm * (airburst ? 0.62 : 0.47);
            elongation += far_field * 0.038 * swarm * seed.z;
        }
        bead = max(natural, pixel * (compact ? 0.92 : 0.63));
        if (numeric && haze > 0.5) {
            // Limit overdraw at the lens without capping the physical core.
            bead = min(16.0 * pixel, bead * (0.63 + 0.49 * aeration));
        }
        if (haze < 0.5) drop_scale = smoothstep(1.05, 3.3, bead / max(pixel, 0.00001));
        float halo_extent = numeric ? min(0.28, 11.0 * pixel) : 0.42;
        vec2 offset = normal * corners.x * bead + tangent * corners.y * (bead + elongation + haze * halo_extent);
        // Keep the coherent core visible. A droplet loses contrast as
        // it diffuses after the apex and near its final water contact.
        alpha = mix(0.34 - 0.16 * smoothstep(0.90, 1.75, fraction), 0.004, haze);
        if (airburst) alpha *= 1.0 - 0.62 * smoothstep(1.20, 1.82, fraction);
        if (airburst && haze < 0.5) alpha *= (0.58 + 1.68 * plume) * (0.86 + packet * 0.23);
        if (numeric && haze < 0.5) {
            alpha *= 1.06 + 0.66 * smoothstep(0.7, 1.4, fraction);
            alpha *= 0.68 + 0.48 * smoothstep(0.12, 0.65, fraction);
        }
        if (airburst && haze > 0.5) alpha *= 1.38;
        if (numeric && haze > 0.5) {
            // A small population of unresolved droplets, visible only
            // around a backlit crest. Never lift the whole dark background.
            float saturation = lamp_power - min(lamp.r, min(lamp.g, lamp.b));
            float backlight = night * smoothstep(0.08, 0.75, saturation);
            float mist = smoothstep(0.19, 0.88, fraction) * (1.0 - smoothstep(1.1, 1.64, fraction));
            float volume = min(1.0, speed / 9.0) * smoothstep(0.10, 0.55, pressure);
            alpha += (0.008 + 0.094 * mist) * backlight * volume;
        }
        alpha *= max(0.34, natural / bead) * smoothstep(0.28, 1.3, range_m);
        if (haze > 0.5 && type_id != 2) {
            if (numeric) {
                alpha *= smoothstep(3.0, 21.0, range_m) * (0.70 + 0.30 * seed.y);
            } else {
                alpha *= (1.0 - 0.94 * near_lens) * (compact ? 0.07 : 0.38);
            }
        }
        if (haze < 0.5 && (type_id == 0 || airburst)) {
            float down = smoothstep(1.09, 1.68, fraction);
            alpha *= mix(0.94 + 1.04 * crown, 0.52 + 0.54 * seed.w, down);
            if (numeric) alpha *= 1.0 + 0.62 * near_lens * aeration;
            if (return_glint) {
                float fall = smoothstep(0.96, 1.18, fraction) * (1.0 - smoothstep(1.30, 1.82, fraction));
                alpha += 0.54 * fall * upright * smoothstep(0.45, 1.7, range_m);
            }
        }
        float onset = compact && haze < 0.5 ? 0.37 + 0.63 * plume : plume;
        alpha *= onset * smoothstep(0.0, 0.16, world.y - water_y);
        world += (camera_x * offset.x + camera_y * offset.y) * step(0.0001, alpha * energy);
    } else if (family > 5.5) {
        // A reflected fixture is stretched along the viewing plane and
        // fragmented by the local water slope. Omit it in the mirror pass.
        vec2 view_xz = CAMERA_POSITION_WORLD.xz - origin.xz;
        float range_to_eye = max(0.001, length(view_xz));
        vec2 forward = view_xz / range_to_eye;
        vec2 lateral = vec2(-forward.y, forward.x);
        float eye_height = max(0.001, CAMERA_POSITION_WORLD.y - water_y);
        float slope = max(0.08, (eye_height + gnd) / range_to_eye);
        float projected_range = range_to_eye * eye_height / (eye_height + gnd);
        float length_m = clamp((0.92 + height * pressure * 0.33) / slope, 1.0, min(32.0, max(projected_range * 0.7, 1.0)));
        float reach = UV.y * 1.08 - 0.08;
        energy = max(energy, lamp_power) * step(water_y, CAMERA_POSITION_WORLD.y) * (1.0 - smoothstep(1.1, 4.4, slope));
        energy *= smoothstep(-1.75, -0.08, origin.y - water_y);
        world.xz += forward * (range_to_eye - projected_range);
        world.xz += (lateral * UV.x * (0.42 + 0.87 * UV.y + pixel) + forward * length_m * reach) * energy;
        world.y = water_y + 0.012;
        alpha = 0.25;
    } else if (family > 4.5) {
        // On a submerged head the scattering point is the intersection
        // of the rising jet with the lake, not the hidden valve beneath it.
        float depth = max(0.0, water_y - origin.y);
        // This quad represents wet spray, not the lamp lens. A held
        // pneumatic trigger cannot keep scattering after the charge passes.
        // The emitter glass and its specular return keep their own RGB.
        float jet_speed = speed;
        vec4 pulse = vec4(0.0);
        if (airburst && has_burst_events) {
            pulse = texelFetch(burst_events, ivec2(slot, 0), 0);
            jet_speed = rise * g * sqrt(max(0.0, pulse.y));
        }
        float vertical = jet_speed * axis.y;
        float residual = vertical * vertical - 2.0 * g * depth;
        float dt = 2.0 * depth / max(0.01, vertical + sqrt(max(0.0, residual)));
        if (airburst && has_burst_events) {
            float elapsed = clock - pulse.x - dt;
            float wet = smoothstep(0.0, min(0.025, max(0.00001, pulse.z)), elapsed);
            wet *= 1.0 - smoothstep(pulse.z, pulse.z + 0.095, elapsed);
            energy = smoothstep(0.001, 0.08, pulse.y) * wet;
        }
        world.xz += axis.xz * jet_speed * jet_drift(min(dt, period));
        world.y += depth;
        energy *= smoothstep(0.0, 0.8, residual) * step(water_y, CAMERA_POSITION_WORLD.y);
        float chromatic = smoothstep(0.08, 0.75, lamp_power - min(lamp.r, min(lamp.g, lamp.b)));
        float spray = chromatic * night * smoothstep(0.12, 0.89, pressure);
        float radius_m = max(0.06 + radius * 1.1, pixel * 7.2);
        radius_m += min(0.51, pixel * 20.0) * spray;
        world += (camera_x * corners.x + camera_y * corners.y) * radius_m * energy;
        alpha = (0.022 + 0.52 * night * lamp_power) * smoothstep(4.0, 26.0, distance(origin, CAMERA_POSITION_WORLD));
        alpha *= 1.0 - 0.56 * spray;
    } else {
        float touchdown = landing;
        if (curtain) {
            world.xz += vec2(0.14, 0.009);
        } else {
            world.xz += axis.xz * speed * jet_drift(touchdown);
        }
        world.y = water_y + 0.011;
        if (family < 3.5) {
            float bounce = fract(clock * (1.12 + seed.z) + seed.w);
            vec2 ray = vec2(cos(seed.y * TAU), sin(seed.y * TAU));
            world.xz += ray * (0.03 + seed.x * (0.54 + bounce * 0.38));
            world.y += (0.23 + 0.97 * seed.z) * bounce * (1.0 - bounce);
            float range_m = distance(world, CAMERA_POSITION_WORLD);
            float distant = smoothstep(12.0, 65.0, range_m);
            float drop = mix(0.0016 + seed.w * 0.0048, 0.019 + seed.w * 0.042, distant);
            drop = max(drop, 1.34 * range_m / scale_y);
            world += (camera_x * corners.x + camera_y * corners.y) * drop * energy;
            alpha = 0.49 * (1.0 - bounce) * smoothstep(0.25, 0.9, range_m);
        } else {
            float distant = smoothstep(10.0, 44.0, distance(world, CAMERA_POSITION_WORLD));
            world.xz += corners * (curtain ? 0.44 : mix(0.42, 0.78 + height * 0.032, distant)) * energy;
            alpha = mix(0.14, 0.26, distant);
        }
    }
    if (family < 4.5) {
        float flight = family>2.5 && !curtain ? landing : age;
        world.xz += wind_deflection(flight);
    }
    if (family < 3.5) alpha *= smoothstep(water_y - 0.024, water_y + 0.018, world.y);
    fraction_along = clamp(fraction, 0.0, 2.5);
    tint = vec3(0.0);
    if (family > 4.5) {
        // The lens itself and the low-cost reflection are separate meshes.
        tint = lamp * (family > 5.5 ? 2.75 : 5.0);
    } else if (lamp_power > 0.001 && alpha * energy > 0.00001) {
        vec3 eye = normalize(CAMERA_POSITION_WORLD - world + vec3(0.00001));
        tint = lamp * fixture_light(world, eye, slot, motor, normalize(MODEL_MATRIX[1].xyz), MODEL_MATRIX[3].xyz);
    }
    // A half-resolution mirror samples a larger footprint than the eye.
    // Limit subpixel energy there so nearby reflected jets remain separate.
    if (CAMERA_POSITION_WORLD.y < water_y) {
        alpha *= family < 0.5 ? mix(0.092, 0.46, stage_daylight) : 0.045;
    }
    if (micro) {
        float d = distance(origin, CAMERA_POSITION_WORLD);
        alpha *= (1.0 - smoothstep(11.0, 26.0, d)) * 0.75;
        if (CAMERA_POSITION_WORLD.y < water_y) alpha = 0.0;
    }
    float family_id = family;
    if (dispersed) family_id = 9.0;
    if (family > 4.5) family_id = family + 2.0;
    if (family < 0.5 && curtain) family_id = 5.0;
    if (family < 0.5 && type_id == 1) family_id = 6.0;
    film = vec4(alpha * energy, family_id, age, seed.w);
    point = world;
    VERTEX = (VIEW_MATRIX * vec4(world, 1.0)).xyz;
    }
    }
}

void fragment() {
    vec2 coord = vec2(UV.x, UV.y * 2.0 - 1.0);
    float fade;
    float radiance = 1.0;
    vec3 through = vec3(0.0);
    float backing = 0.0;
    float bubbles = smoothstep(0.12, 0.96, fraction_along);
    float rough = 0.23 + 0.17 * film.w;
    vec2 slope = coord;
    if (film.y > 8.5) {
        // Path-integrated extinction through a Gaussian radial density.
        // Advect the eddies by launch time so they remain attached during a sweep.
        vec2 uv = vec2((clock - film.z) * 0.43, 0.078 * coord.x) + film.w;
        float eddy = texture(turbulence, uv).r - 0.5;
        float fine = texture(turbulence, 2.65 * uv - vec2(0.019 * clock, 0.0)).r;
        float radial = coord.x + (0.11 + 0.34 * bubbles) * eddy;
        float profile = exp(-4.6 * radial * radial) * (1.0 - smoothstep(0.72, 1.0, abs(coord.x)));
        fade = profile * max(0.05, 0.69 + bubbles * (0.94 * eddy + 0.71 * (fine - 0.5)));
        radiance *= 0.59 + 0.56 * smoothstep(0.26, 0.61, fine);
    } else if (film.y > 7.5) {
        // Asymmetric glitter fades down the projected plume. UV.y increases
        // toward the viewer, never along a fixed world-space axis.
        vec2 ripples = point.xz * vec2(0.069, 0.31) + clock * vec2(0.013, 0.048);
        float facets = texture(turbulence, ripples).r;
        float cloud = texture(turbulence, ripples.yx * vec2(-0.71, 1.2) + clock * 0.061).r;
        float axis = coord.x + (facets - 0.5) * 1.29;
        float center = exp(-11.0 * axis * axis) * (1.0 - smoothstep(0.65, 1.0, abs(coord.x)));
        fade = center * (0.16 + smoothstep(0.42, 0.74, cloud + 0.25 * (facets - 0.5)));
        fade *= smoothstep(0.0, 0.12, UV.y) * (1.0 - UV.y);
        radiance *= 0.37 + 1.69 * smoothstep(0.49, 0.77, facets);
    } else if (film.y > 6.5) {
        float rr = dot(coord, coord);
        float wing = max(0.0, 1.0 - rr);
        float footprint = exp(-2.6 * coord.x * coord.x - 164.0 * coord.y * coord.y);
        // The source and its counterpart below the waterline are separated
        // by the pool. Break up the outer return with the animated ripple map.
        float breakup = texture(turbulence, point.xz * 0.22 + vec2(0.06, 0.02) * clock + coord * 0.071).r;
        fade = wing * wing * (0.14 * breakup + 0.91 * exp(-52.0 * rr) + 0.28 * footprint);
    } else if (film.y > 5.5) {
        // A fan is coherent at the slot, then ruptures into ligaments.
        // Its advected gaps open to the background instead of painting
        // an opaque triangular film behind the falling particles.
        vec2 uv = vec2(coord.x * 1.15 + film.w, (clock - film.z) * 0.37);
        float strands = texture(turbulence, uv).r;
        float rip = texture(turbulence, uv * vec2(1.91, 2.42) + film.w).r;
        float open = smoothstep(0.16 + bubbles * 0.35, 0.62 + bubbles * 0.18, strands + (rip - 0.5) * 0.58);
        slope = vec2(1.38 * (strands - 0.5), 0.68 * (rip - 0.5));
        fade = (1.0 - smoothstep(0.66, 1.0, abs(coord.x))) * open * mix(0.91, 0.38, bubbles);
        radiance *= 0.29 + 1.47 * smoothstep(0.42, 0.78, rip);
    } else if (film.y > 4.5) {
        float t = clock - film.z;
        float threads = sin(t * 59.0 + point.x * 4.2 + 40.0 * film.w);
        float envelope = 0.48 + 0.27 * sin(t * 11.0 + point.x * 2.7 + film.w * 12.0) + 0.23 * threads;
        fade = (0.9 - smoothstep(0.0, 1.0, abs(coord.x)) * 0.9) * (0.58 + envelope);
        radiance *= 0.49 + 0.55 * envelope;
    } else if (film.y < 0.5) {
        // Advect surface corrugation with the launch parcel. The radial
        // profile acts as a cylindrical lens rather than a glowing centre.
        float t = clock - film.z;
        vec2 uv = vec2(t * 0.93 + film.w, coord.x * 0.032 + film.w * 2.3);
        float undulation = texture(turbulence, uv).r - 0.5;
        float ripple = sin(41.0 * t + film.w * 127.0 + undulation * 5.4);
        float curl = coord.x + (0.045 + 0.064 * bubbles) * ripple + undulation * 0.18;
        // Sample the flow transversely as well as along the flight. Isolate
        // thin backlit ligaments and gaps inside a wider aerated envelope.
        vec2 jet_uv = vec2(coord.x * 0.27 + undulation * 0.14, t * 0.62) + film.w;
        float eddy = texture(turbulence, jet_uv).r;
        float grain = texture(turbulence, jet_uv * vec2(3.7, 5.2) + eddy * 0.088).r;
        float open = smoothstep(0.31, 0.74, eddy * 0.57 + grain * 0.43);
        curl += (eddy - 0.5) * (0.12 + 0.37 * bubbles);
        float r = abs(curl);
        float rim = exp(-48.0 * (r - 0.59) * (r - 0.59));
        float center = exp(-3.1 * r * r);
        float breakup = smoothstep(-0.63, 0.71, 2.7 * undulation + 0.65 * ripple);
        fade = (0.27 * rim + 0.73 * center + 0.16 * exp(-2.0 * r * r))
            * (1.0 - smoothstep(0.77, 1.0, abs(coord.x)));
        float fragments = smoothstep(0.07, 0.68, fraction_along);
        fade *= mix(0.82, 1.09, breakup) * mix(0.74 + 0.51 * open, 0.012 + 1.6 * open * open, fragments);
        float caustic = smoothstep(0.38, 0.98, sin(t * 96.0 + film.w * 61.0 + curl * 5.0));
        slope = vec2(curl * 1.93, undulation * 0.56 + 0.26 * ripple);
        rough = mix(0.08, 0.36, bubbles) + 0.045 * breakup;
        // Reconstruct a round cross section in the plane normal to the
        // flight tangent. Snell refraction and Fresnel vary across the bore.
        vec2 transverse = normalize(lens_axis.xy + vec2(0.00001));
        float chord = sqrt(max(0.001,1.0-curl*curl));
        vec2 tangent = vec2(-transverse.y,transverse.x);
        vec3 facet = normalize(VIEW*chord + vec3(transverse*curl+tangent*slope.y*0.17,0.0));
        float cosine = clamp(dot(VIEW,facet),0.0,1.0);
        float fresnel = 0.0204+0.9796*pow(1.0-cosine,5.0);
        vec3 ray = refract(-VIEW,facet,1.0/1.333);
        vec2 lens = SCREEN_UV + (ray.xy+VIEW.xy)*min(18.0,2.0*lens_axis.z*chord)/VIEWPORT_SIZE;
        vec3 transmitted = textureLod(background,clamp(lens,vec2(0.002),vec2(0.998)),0.0).rgb;
        slope = transverse*curl/max(0.2,chord) + tangent*slope.y*0.17;
        float filament = mix(0.39, 1.0, smoothstep(0.05, 0.72, breakup + 0.22*caustic));
        radiance *= (0.36 + 0.43*rim + 0.83*center + 0.85*caustic*breakup) * filament * (0.48 + 1.06 * open);
        backing = dot(transmitted, vec3(0.2126, 0.7152, 0.0722));
        through = min(transmitted, vec3(2.0)) * vec3(0.45, 0.51, 0.54) * center * (1.0 - fresnel);
    } else if (film.y < 3.5) {
        float rr = dot(coord, coord);
        fade = max(0.0, 1.0 - rr);
        fade *= fade;
        if (drop_scale > 0.01) {
            // A distant sample covers several beads. Resolve the gaps,
            // not a solid disc. The cell pattern travels with each parcel.
            vec2 pattern = coord * vec2(2.0, 2.7) + film.w * 12.0;
            vec2 key = floor(pattern);
            vec4 cells = spray_random(dot(key, vec2(1.0, 41.0)) + film.w * 73.0);
            vec2 offset = fract(pattern) - (0.24 + 0.52 * cells.xy);
            float glints = exp(-dot(offset, offset) * (9.0 + 13.0 * cells.z));
            fade *= mix(1.0, 0.075 + 2.35 * glints, drop_scale);
            radiance *= mix(1.0, 0.43 + 1.48 * cells.w, drop_scale);
        }
        if (film.y > 1.5 && film.y < 2.5) {
            vec2 uv = vec2(point.x + point.z, point.y - point.z * 0.58) * 0.097;
            float vapor = texture(turbulence, uv + vec2(-0.01, 0.063) * clock + film.w).r;
            fade *= 0.29 + 1.35 * smoothstep(0.25, 0.75, vapor);
        }
        if (stage_daylight > 0.01) {
            // In daylight the sky occupies much more dynamic range than
            // white LED light. Resolve a refracting bead's dark internal
            // angles and its small specular rim against that sky.
            vec2 shift = coord * (1.333 / VIEWPORT_SIZE);
            vec3 beyond = textureLod(background, clamp(SCREEN_UV + shift, vec2(0.001), vec2(0.999)), 0.0).rgb;
            backing = dot(beyond, vec3(0.2126, 0.7152, 0.0722));
            through = min(beyond, vec3(1.6)) * vec3(0.085, 0.123, 0.142) * stage_daylight;
        }
        float glitter = smoothstep(0.78, 1.0, film.w);
        float flash = 0.5 + 0.5 * sin(film.w * 117.0 + film.z * 19.0);
        float bulk = step(1.5, film.y) * (1.0 - step(2.5, film.y));
        radiance *= mix(0.24 + 0.62 * flash + 1.65 * glitter * flash, 0.74 + 0.18 * flash, bulk);
        // Refracted lamp highlights concentrate in a moving crescent.
        float bead_glint = smoothstep(0.76, 0.96, 1.0 - length(coord - vec2(-0.2, 0.24)));
        radiance += bead_glint * (0.90 + 1.81 * flash) * (1.0 - bulk);
        fade *= 0.92 + 0.27 * flash;
        slope += 0.37 * vec2(flash - 0.5, film.w - 0.5);
        rough = mix(0.34, 0.08, glitter);
    } else {
        float radius = length(coord);
        vec2 uv = point.xz * 0.18 + vec2(0.029, 0.051) * clock;
        float foam = texture(turbulence, uv).r;
        float breakup = texture(turbulence, uv.yx * 2.98 - clock * 0.15).r;
        float spray = smoothstep(0.34, 0.76, foam + (breakup - 0.5) * 0.43);
        float phase = radius * 36.0 - 7.0 * clock + foam * 6.3 + 9.0 * film.w;
        float wave = 0.5 + 0.5 * sin(phase);
        fade = (1.0 - smoothstep(0.08, 1.0, radius)) * (0.23 * wave + 0.11) * spray;
        fade += (1.0 - smoothstep(0.0, 0.41, radius)) * (0.14 + 0.47 * spray + 0.24 * breakup);
        radiance *= 0.58 + breakup;
    }
    // Only the fixture glass and simplified reflection can emit. Both
    // the coherent jet and dispersed spray respond to scene illumination.
    bool water = film.y < 6.5 || film.y > 8.5;
    if (film.y > 4.5 && film.y < 8.5) {
        float phase = (clock - film.z) * 47.0 + film.w * 21.0;
        slope.y = 0.35 * sin(phase + coord.x);
    }
    NORMAL = normalize(VIEW + vec3(slope * 0.83, 0.0));
    ROUGHNESS = water ? rough : 1.0;
    SPECULAR = water ? 0.24 : 0.0;
    float air = exp(-max(0.0, -VERTEX.z) * stage_haze.w);
    // Adapt only the water phase to bright backgrounds. Keep isolated
    // glints and the real sky exposure, never outline the screen silhouette.
    float skylit = stage_daylight * smoothstep(0.18, 0.88, backing);
    // More of the incident light scatters towards the viewer when the
    // column breaks into drops. Both light paths use the same response.
    float bulk = mix(0.86, mix(3.62, 2.8, stage_daylight), bubbles);
    bulk *= mix(1.0, 0.28, skylit);
    through *= mix(1.0, 0.31, skylit);
    if (water) fade *= 1.0 + 0.43 * skylit;
    scatter_response = water ? radiance * bulk : 0.0;
    ALBEDO = water ? vec3(0.14, 0.17, 0.19) * (0.7 + 0.95 * bubbles) : vec3(0.0);
    if (water) {
        vec3 scatter = tint * scatter_response * mix(1.0, 0.42, stage_daylight);
        float peak = max(scatter.r, max(scatter.g, scatter.b));
        vec3 indirect = through + scatter / (1.0 + (0.326 + 0.71 * stage_daylight) * peak);
        // Preserve the sky component as the analytic contribution vanishes.
        float weight = clamp(5.0 * max(indirect.r, max(indirect.g, indirect.b)), 0.0, 1.0);
        IRRADIANCE = vec4(indirect / (ALBEDO * max(weight, 0.001)), weight);
    } else {
        EMISSION = tint * radiance;
    }
    ALPHA = clamp(film.x * fade * air * park_visibility, 0.0, 1.0);
}

void light() {
    if (scatter_response > 0.0) {
        vec3 incident = LIGHT_COLOR * (ATTENUATION / PI);
        float phase = spray_phase(-dot(VIEW, LIGHT));
        vec3 h = normalize(LIGHT + VIEW + vec3(0.0001));
        float glint = pow(max(0.0, dot(h, NORMAL)), 71.0);
        float response = scatter_response * phase;
        if (LIGHT_IS_DIRECTIONAL) {
            response *= 0.15;
        } else {
            response *= mix(1.0, 0.42, stage_daylight);
        }
        vec3 scatter = incident * response;
        float peak = max(scatter.r, max(scatter.g, scatter.b));
        float knee = LIGHT_IS_DIRECTIONAL ? 0.372 : 0.372 + 2.84 * stage_daylight;
        SPECULAR_LIGHT += scatter / (1.0 + knee * peak) + incident * (0.82 * glint);
    }
}
