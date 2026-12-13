shader_type spatial;

// A single weight per vertex, matching the two endpoints in the equipment
// manifest. The fixed drum never inherits tube motion. There is no free-running
// animation, so a seek always gives the exact pose for the current frame.
uniform sampler2D travel : filter_nearest, repeat_disable;
uniform sampler2D colors : filter_nearest, repeat_disable;
uniform float bind_floor;
uniform bool diffuser;
uniform float metal;
uniform float rough;
varying vec3 emitted;

void vertex() {
    float amount = texelFetch(travel, ivec2(int(INSTANCE_CUSTOM.y), 0), 0).r;
    float payout = mix(INSTANCE_CUSTOM.z, INSTANCE_CUSTOM.w, amount);
    VERTEX.y += bind_floor;
    // End caps extend 12 mm to either side of the diffuser. Only the bare
    // cable has vertices inside the open interval below.
    float weight = VERTEX.y <= -0.337 ? 1.0 : clamp((-0.08 - VERTEX.y) / 0.27, 0.0, 1.0);
    float pixel = 2.0 * distance(CAMERA_POSITION_WORLD, MODEL_MATRIX[3].xyz)
        / (abs(PROJECTION_MATRIX[1].y) * VIEWPORT_SIZE.y);
    if (VERTEX.y < -0.079 && VERTEX.y >= -0.351 && length(VERTEX.xz) < 0.0018) {
        // The exported cable starts 25 mm below the bare drum. Carry its
        // fixed end through the fairlead so zooming in never reveals a gap.
        VERTEX.y += 0.036 * (1.0 - weight);
        VERTEX.xz *= clamp(0.73 * pixel / 0.0015, 1.0, 13.0);
    }
    VERTEX.y -= weight * payout;
    emitted = vec3(0.0);
    if (diffuser) {
        vec3 rgb = texelFetch(colors, ivec2(int(INSTANCE_CUSTOM.x), 0), 0).rgb;
        emitted = pow(rgb, vec3(2.2)) * 4.1;
        // Preserve the slim luminous tube at sub-pixel scales. End caps,
        // cable length and tube endpoints always keep their authored heights.
        VERTEX.xz *= clamp(0.63 * pixel / 0.025, 1.0, 2.55);
    }
}

void fragment() {
    ALBEDO = COLOR.rgb;
    METALLIC = metal;
    ROUGHNESS = rough;
    EMISSION = emitted * (0.68 + 0.32 * max(0.0, dot(NORMAL, VIEW)));
}
