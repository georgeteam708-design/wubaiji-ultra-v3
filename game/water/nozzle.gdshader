shader_type spatial;

// Both the full-detail and the clustered batches store (metallic, roughness) in UV.
global uniform float stage_water_level;
uniform bool is_lamp;
uniform bool articulated;
uniform sampler2D axes : filter_nearest, repeat_disable;
uniform vec4 linkage[32];
uniform sampler2D launches : filter_nearest, repeat_disable;
uniform int row;
varying vec3 emission;
varying vec3 local_point;
varying vec3 local_normal;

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

void vertex() {
    local_point = VERTEX;
    local_normal = NORMAL;
    if (is_lamp) {
        // Shape the ring in local space before the rigid rotation. Its
        // instance transform stays uniformly scaled for the normal matrix.
        if (INSTANCE_CUSTOM.w > 0.5) {
            // The model already contains individual optics. Keep only a
            // thin glass seal around them so their geometry remains visible.
            VERTEX.xz = normalize(VERTEX.xz) * mix(1.12, length(VERTEX.xz), 0.18);
            VERTEX.y *= 0.3;
        }
        VERTEX.y *= 0.25;
        NORMAL = normalize(NORMAL * vec3(1.0, 4.0, 1.0));
    }
    if (articulated && INSTANCE_CUSTOM.y > 0.5) {
        vec4 joint = is_lamp ? vec4(0.0, -INSTANCE_CUSTOM.z, 0.0, 2.0)
                             : linkage[clamp(int(UV2.x + 0.5), 0, 31)];
        if (joint.w > 0.5) {
            int motor = int(INSTANCE_CUSTOM.y + 0.5) - 1;
            vec3 raw = texelFetch(axes, ivec2(motor, row), 0).rgb * 255.0 - vec3(128.0);
            if (dot(raw, raw) > 0.2) {
                vec3 axis = normalize(transpose(mat3(MODEL_MATRIX)) * raw);
                mat3 rotation = aim(axis, joint.w < 1.5);
                // Bind the hose's foot to the plinth and its ferrules to
                // the moving inlet. Intermediate rings carry a longitudinal
                // skin weight instead of stretching along a world axis.
                float weight = joint.w > 2.5 ? smoothstep(0.0, 0.96, UV2.y) : 1.0;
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
    } else if (articulated && UV2.y > 1.5 && INSTANCE_CUSTOM.x > 0.5) {
        vec3 channels = texelFetch(launches, ivec2(int(INSTANCE_CUSTOM.x + 0.5) - 1, row), 0).yzw;
        emission = pow(channels, vec3(2.2)) * (0.46 + 2.8 * max(0.0, local_normal.y));
    }
}

void fragment() {
    // The reflected eye is below the water. Prevent it from looking
    // straight into submerged housings and projecting them above the lake.
    if (CAMERA_POSITION_WORLD.y < stage_water_level &&
            (INV_VIEW_MATRIX * vec4(VERTEX, 1.0)).y < stage_water_level) discard;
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
        float level = (INV_VIEW_MATRIX * vec4(VERTEX, 1.0)).y;
        float depth = max(0.0, stage_water_level - level);
        vec3 attenuation = exp(-depth * vec3(2.9, 2.3, 1.9));
        EMISSION = emission * attenuation * (0.08 + front * (0.54 + 1.48 * diode));
        wet = 0.72;
    } else {
        EMISSION = emission;
        // Turning marks are authored in metres, so the machining stays
        // attached to each housing and fades before it aliases at range.
        float polar = length(local_point.xz);
        float lathe = mix(local_point.y, polar, smoothstep(0.58, 0.92, abs(local_normal.y)));
        float phase = lathe * 260.0;
        float visible = 1.0 - smoothstep(0.16, 0.62, fwidth(phase));
        float satin = smoothstep(0.14, 0.53, metal);
        float cut = sin(phase * TAU + 1.25 * sin(phase * 2.3)) * satin * visible;
        float grain = dot(local_point, vec3(6.2, 37.4, 5.9));
        float brush = sin(grain + 0.82 * sin(grain * 2.23)) * (1.0 - smoothstep(0.7, 2.5, fwidth(grain)));
        color *= 1.0 + 0.025 * cut + 0.017 * brush * satin;
        metal = mix(metal, min(0.88, 1.09 * metal), satin);
        rough = rough * (1.0 - 0.11 * satin) + 0.043 * cut + 0.023 * brush * satin;
        wet = max(0.32 * satin, 0.72 * (1.0 - smoothstep(0.15, 0.27, rough)));
    }
    ALBEDO = color;
    METALLIC = metal;
    ROUGHNESS = clamp(rough, 0.115, 0.97);
    CLEARCOAT = wet;
    CLEARCOAT_ROUGHNESS = 0.17;
}
