shader_type spatial;

// Dark fixtures still receive skylight and retain the metallic housing.
uniform sampler2D colors : filter_nearest, repeat_disable;
uniform float water_y = -0.02;
varying vec3 lamp_rgb;

void vertex() {
    // Match the 180 mm diameter of the installed RGBW reference.
    VERTEX *= vec3(0.53, 0.52, 0.53);
    float submerged = max(0.0, water_y - MODEL_MATRIX[3].y);
    lamp_rgb = pow(texelFetch(colors, ivec2(INSTANCE_ID, 0), 0).rgb, vec3(2.2))
        * exp(-submerged * vec3(1.35, 1.12, 0.91));
}

void fragment() {
    if (CAMERA_POSITION_WORLD.y < water_y && (INV_VIEW_MATRIX * vec4(VERTEX, 1.0)).y < water_y) discard;
    float lens = smoothstep(-0.3, 0.29, NORMAL.y * 0.2 + 0.63 - UV.y);
    float fresnel = pow(1.0 - clamp(dot(NORMAL, VIEW), 0.0, 1.0), 3.0);
    ALBEDO = mix(vec3(0.19, 0.22, 0.26), vec3(0.084, 0.125, 0.15), lens);
    METALLIC = 0.88 - 0.39 * lens;
    ROUGHNESS = 0.33 - 0.19 * lens;
    EMISSION = lamp_rgb * (0.065 + lens * (1.94 - fresnel));
}
