shader_type spatial;

// Both the full-detail and the clustered batches store (metallic, roughness) in UV.
global uniform float stage_water_level;
uniform bool is_lamp;
uniform bool articulated;
uniform bool parked;
uniform float park_gain = 1.0;
uniform sampler2D park_axes : filter_nearest, repeat_disable;
uniform uint lamp_nodes;
uniform sampler2D axes : filter_nearest, repeat_disable;
uniform vec4 linkage[32];
uniform vec4 lens_optics[32];
uniform sampler2D launches : filter_nearest, repeat_disable;
uniform int row;
varying vec3 emission;
varying vec3 local_point;
varying vec3 local_normal;
// Bind-space position in lens radii. W separates the cup and optical faces.
varying vec4 optic;

#include "slot_axis.gdshaderinc"

// Recover Rx*Rz directly from the desired local +Y direction. At the
// horizontal pole there is no unique outer rotation. Keep it upright.
mat3 aim(vec3 d, bool outer) {
    float r = length(d.yz);
    vec2 cs = r > 0.0001 ? d.yz / r : vec2(1.0, 0.0);
    vec3 x = vec3(1.0, 0.0, 0.0);
    vec3 y = vec3(0.0, cs.x, cs.y);
    vec3 z = vec3(0.0, -cs.y, cs.x);
    if (outer) return mat3(x, y, z);
    return mat3(x * r - y * d.x, d, z);
}

// The driver has already blended these local joint angles. Keeping both
// angles preserves the outer yoke even where a direction alone loses roll.
mat3 park_rotation(vec2 angles, bool outer) {
    vec2 c = cos(angles);
    vec2 s = sin(angles);
    vec3 x = vec3(1.0, 0.0, 0.0);
    vec3 y = vec3(0.0, c.x, s.x);
    vec3 z = vec3(0.0, -s.x, c.x);
    if (outer) return mat3(x, y, z);
    return mat3(x * c.y + y * s.y, y * c.y - x * s.y, z);
}

void vertex() {
    local_point = VERTEX;
    local_normal = NORMAL;
    optic = vec4(0.0);
    if (is_lamp) {
        // Shape the ring in local space before the rigid rotation. Its
        // instance transform stays uniformly scaled for the normal matrix.
        if (INSTANCE_CUSTOM.w > 0.5) {
            // The model already contains individual optics. Keep only a
            // thin glass seal around them so their geometry remains visible.
            VERTEX.xz = normalize(VERTEX.xz) * mix(1.12, length(VERTEX.xz), 0.18);
            VERTEX.y *= 0.3;
            // Radial and axial scale of the seal's toroidal cross-section.
            NORMAL.y *= 0.18 / 0.3;
        }
        VERTEX.y *= 0.25;
        NORMAL = normalize(NORMAL * vec3(1.0, 4.0, 1.0));
    }
    int motor = int(abs(INSTANCE_CUSTOM.y) + 0.5) - 1;
    bool use_park = parked && articulated && motor >= 0 && motor < textureSize(park_axes, 0).x;
    vec4 pose = use_park ? texelFetch(park_axes, ivec2(motor, 0), 0) : vec4(0.0, 0.0, 0.0, 1.0);
    if (articulated && INSTANCE_CUSTOM.y > 0.5) {
        // The seal's linkage is P - lens in ring units. Both batches now use
        // the same P + Rx * Rz * (vertex - P), including off-axis emitters.
        int node = clamp(int((is_lamp ? INSTANCE_CUSTOM.z : UV2.x) + 0.5), 0, 31);
        vec4 joint = linkage[node];
        if (!is_lamp) {
            if (INSTANCE_CUSTOM.z < 0.5 && (lamp_nodes & (1u << uint(node))) != 0u) {
                joint.w = 0.0;
            }
            local_point -= joint.xyz;
            vec4 lens = lens_optics[node];
            if (lens.w > 0.0) {
                optic = vec4((VERTEX - lens.xyz) / lens.w, UV2.y > 1.5 ? 2.0 : 1.0);
                // Work in the lamp's own frame, not the axis of the entire rig.
                local_point = VERTEX - lens.xyz;
                if (UV2.y > 1.5) {
                    // The clear cover is slightly convex. Preserve the normals of
                    // individual optics and bend only the forward-facing facets.
                    NORMAL = normalize(NORMAL + vec3(optic.x, 0.0, optic.z)
                        * (0.145 * smoothstep(0.4, 0.96, NORMAL.y)));
                } else if (NORMAL.y > 0.8 && optic.y > -0.05) {
                    // Both shoulders of the retaining ring roll away from the
                    // crown. Keep its silhouette, pivots and launch data intact.
                    float radial = length(optic.xz);
                    float crown = smoothstep(0.98, 1.22, radial) - 0.5;
                    NORMAL = normalize(NORMAL + vec3(optic.x, 0.0, optic.z) * crown
                        * 0.46 * (1.0 - smoothstep(1.25, 1.4, radial)));
                }
            }
        }
        if (joint.w > 0.5) {
            bool slot = joint.w > 3.5;
            vec4 heading = use_park && !slot ? vec4(1.0) : texelFetch(axes, ivec2(motor, row), 0);
            vec3 raw = heading.rgb * 255.0 - vec3(128.0);
            if (use_park || dot(raw, raw) > 0.2) {
                mat3 rotation;
                if (use_park) {
                    rotation = park_rotation(pose.xy, joint.w < 1.5);
                } else {
                    vec3 axis = normalize(transpose(mat3(MODEL_MATRIX)) * raw);
                    rotation = aim(axis, joint.w < 1.5);
                }
                if (slot && heading.a < 1.0 && dot(raw, raw) > 0.2) {
                    // Preserve the slot's axial offset through a park/reopen
                    // stroke. The park override only replaces the two yokes.
                    mat3 mount_inverse = transpose(mat3(MODEL_MATRIX));
                    vec3 side = mount_inverse * sheet_across(heading);
                    mat3 live = use_park ? aim(normalize(mount_inverse * raw), false) : rotation;
                    vec2 turn = normalize(vec2(dot(live[0], side), dot(live[2], side)));
                    vec3 x = rotation[0] * turn.x + rotation[2] * turn.y;
                    rotation = mat3(x, rotation[1], cross(x, rotation[1]));
                }
                // Bind the hose's foot to the plinth and its ferrules to
                // the moving inlet. Intermediate rings carry a longitudinal
                // skin weight instead of stretching along a world axis.
                float weight = joint.w > 2.5 && !slot ? smoothstep(0.0, 0.96, UV2.y) : 1.0;
                vec3 moved = joint.xyz + rotation * (VERTEX - joint.xyz);
                VERTEX = mix(VERTEX, moved, weight);
                vec3 rotated = rotation * NORMAL;
                vec3 blended = mix(NORMAL, rotated, weight);
                NORMAL = dot(blended, blended) > 0.00001 ? normalize(blended) : rotated;
            }
        }
    }
    emission = vec3(0.0);
    if (is_lamp) {
        vec3 channels = texelFetch(launches, ivec2(int(INSTANCE_CUSTOM.x + 0.5), row), 0).yzw;
        emission = pow(channels, vec3(2.2)) * mix(1.0, 0.12, INSTANCE_CUSTOM.w);
    } else if (articulated && INSTANCE_CUSTOM.x > 0.5 &&
            (UV2.y > 1.5 || (optic.w > 0.5 && optic.y > -0.32))) {
        vec3 channels = texelFetch(launches, ivec2(int(INSTANCE_CUSTOM.x + 0.5) - 1, row), 0).yzw;
        emission = pow(channels, vec3(2.2));
        if (UV2.y > 1.5) {
            emission *= 0.46 + 2.8 * max(0.0, local_normal.y);
        } else {
            // Diffuse return from the edge of the glass onto its steel retaining lip.
            // No direct beam intersects this surface behind the actual aperture.
            float edge = abs(length(optic.xz) - 1.0) + 0.8 * abs(optic.y);
            float lip = (1.0 - smoothstep(0.02, 0.19, edge)) * smoothstep(0.45, 0.7, UV.x);
            emission *= COLOR.rgb * lip * (0.09 + 0.17 * max(0.0, local_normal.y));
        }
    }
    emission *= clamp(use_park ? pose.w : park_gain, 0.0, 1.0);
}

void fragment() {
    float level = (INV_VIEW_MATRIX * vec4(VERTEX, 1.0)).y;
    // The reflected eye is below the water. Prevent it from looking
    // straight into submerged housings and projecting them above the lake.
    if (CAMERA_POSITION_WORLD.y < stage_water_level && level < stage_water_level) discard;
    vec3 color = COLOR.rgb;
    float metal = UV.x;
    float rough = UV.y;
    float wet = 0.0;
    if (is_lamp) {
        // Each emitter sits in a dark bezel under a single polished lens.
        float front = smoothstep(-0.1, 0.62, local_normal.y);
        float angular = UV.x * 24.0;
        float band = 1.0 - smoothstep(0.12, 0.78, fwidth(angular));
        float diode = mix(0.72, smoothstep(0.0, 0.24, abs(fract(angular) - 0.5)), band);
        color = mix(vec3(0.055, 0.076, 0.099), vec3(0.12, 0.17, 0.21), front);
        rough = 0.31 - front * 0.18;
        metal = 0.81 - front * 0.65;
        float depth = max(0.0, stage_water_level - level);
        vec3 attenuation = exp(-depth * vec3(2.9, 2.3, 1.9));
        EMISSION = emission * attenuation * (0.08 + front * (0.54 + 1.48 * diode));
        wet = 0.72;
    } else if (optic.w > 1.5) {
        // Fresnel transmission across the cover. The same normal also feeds
        // Godot's direct lights and the scene's filtered environment reflection.
        float cosine = clamp(dot(NORMAL, VIEW), 0.0, 1.0);
        float transmission = 0.96 * (1.0 - pow(1.0 - cosine, 5.0));
        // The individual diodes merge into a single disk on the coarse mesh.
        // Restore the integrated disk before the 7.5 m detail handoff.
        float resolved = 1.0 - smoothstep(4.0, 30.25, dot(VERTEX, VERTEX));
        float inset = smoothstep(0.068, 0.136, -optic.y) * resolved;
        color *= transmission * mix(0.34, 0.088, inset);
        metal = 0.0;
        rough = mix(0.28, 0.43, inset);
        wet = 0.24 * (1.0 - inset);
        EMISSION = emission * transmission * mix(1.0, 0.068, inset);
    } else {
        EMISSION = emission;
        float steel = smoothstep(0.45, 0.76, metal);
        // Move the specular lobe with the tool path rather than drawing dark
        // stripes in albedo. Band-limit machining before it becomes subpixel.
        float turned = 1.0 - smoothstep(0.25, 0.34, rough);
        float face = smoothstep(0.58, 0.92, abs(local_normal.y));
        float path = mix(dot(local_point, vec3(0.13, 1.0, 0.23)),
            mix(local_point.y, length(local_point.xz), face), turned);
        float phase = path * 775.0;
        vec2 slope = vec2(dFdx(phase), dFdy(phase));
        float visible = 1.0 - smoothstep(0.015, 0.28, dot(slope, slope));
        vec3 dx = dFdx(VERTEX);
        vec3 dy = dFdy(VERTEX);
        vec3 gradient = cross(dy * slope.x - dx * slope.y, NORMAL);
        float variance = dot(dFdx(NORMAL), dFdx(NORMAL)) + dot(dFdy(NORMAL), dFdy(NORMAL));
        if (steel * visible > 0.001) {
            float grain = sin(phase * TAU + 1.17 * sin(phase * 1.78));
            gradient *= inversesqrt(max(dot(gradient, gradient), 1e-18));
            NORMAL = normalize(NORMAL + gradient * (0.019 * steel * visible * grain));
            rough += 0.013 * steel * visible * grain;
        }
        // Unresolved microfacets broaden the reflection. A wet oxide layer is
        // continuous at the waterline but drains off dry components above it.
        float film = 1.0 - smoothstep(0.0, 0.23, level - stage_water_level);
        rough = sqrt(rough * rough + steel * mix(0.044, 0.018, film) + min(0.085, 0.35 * variance));
        wet = steel * mix(0.035, 0.19, film);
    }
    ALBEDO = color;
    METALLIC = metal;
    ROUGHNESS = clamp(rough, 0.115, 0.97);
    CLEARCOAT = wet;
    CLEARCOAT_ROUGHNESS = mix(0.34, 0.21, wet);
}

// GGX direct response. Use the renderer's per-light attenuation and shadow
// visibility. Compress the brightest glints together in linear RGB, so the
// wet steel keeps its tint even when an entire flange faces the sun.
void light() {
    float nl = max(dot(NORMAL, LIGHT), 0.0);
    if (nl > 0.0 && ATTENUATION > 0.0) {
        vec3 h = normalize(VIEW + LIGHT);
        float nv = max(dot(NORMAL, VIEW), 0.001);
        float nh = clamp(dot(NORMAL, h), 0.0, 1.0);
        float vh = clamp(dot(VIEW, h), 0.0, 1.0);
        float a = ROUGHNESS * ROUGHNESS;
        float a2 = a * a;
        float d = 1.0 + nh * nh * (a2 - 1.0);
        float visibility = 0.5 / max(mix(2.0 * nl * nv, nl + nv, a), 0.0001);
        vec3 f0 = mix(vec3(0.04), ALBEDO, METALLIC);
        vec3 fresnel = f0 + (1.0 - f0) * pow(1.0 - vh, 5.0);
        vec3 incident = LIGHT_COLOR * (ATTENUATION * nl / PI);
        DIFFUSE_LIGHT += incident * (1.0 - fresnel);
        vec3 reflection = incident * fresnel * (SPECULAR_AMOUNT * visibility * a2 / max(d * d, 1e-7));
        float peak = max(reflection.r, max(reflection.g, reflection.b));
        SPECULAR_LIGHT += reflection / (1.0 + peak * 1.12);
    }
}
