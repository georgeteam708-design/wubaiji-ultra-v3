shader_type spatial;
render_mode cull_disabled, depth_draw_never, specular_disabled;
global uniform vec4 stage_weather;
global uniform float stage_daylight;
uniform sampler2D noise_map : repeat_enable, filter_linear_mipmap;
uniform float offset;
varying vec3 bank_right;
varying vec3 bank_up;
varying vec3 optical_depth;

void vertex() {
    bank_right = normalize(MODELVIEW_MATRIX[0].xyz);
    bank_up = normalize(MODELVIEW_MATRIX[1].xyz);
}

void fragment() {
    float speed = TIME * (8.0 / 3600.0);
    vec2 p = UV*vec2(0.52,0.21) + vec2(offset-speed,offset*0.33);
    vec2 eddies = vec2(speed*0.75,sin(speed*TAU)*stage_weather.z*0.013);
    float base = texture(noise_map,p).r;
    float n = base*0.62 + texture(noise_map,p*2.25+eddies).r*0.25 + texture(noise_map,p*6.0).r*0.13;
    float cut = length((UV-vec2(0.5))*vec2(1.0,0.94));
    float fall = 1.0-smoothstep(0.17,0.47,cut+0.38*(0.5-n));
    fall *= 1.0-smoothstep(0.42,0.5,max(abs(UV.x-0.5),abs(UV.y-0.5)));
    optical_depth = vec3(p,n);
    ALBEDO = vec3(0.69,0.79,0.96)*(0.72+0.22*base);
    ROUGHNESS = 1.0;
    ALPHA = smoothstep(0.09,0.67,n)*fall*mix(0.33,0.92,stage_daylight);
}

void light() {
    if (LIGHT_IS_DIRECTIONAL) {
        vec2 shift = vec2(dot(bank_right,LIGHT),-dot(bank_up,LIGHT))*0.033;
        float cap = texture(noise_map,optical_depth.xy+shift).r;
        float transmittance = exp(-6.0*max(0.0,cap-0.36)-optical_depth.z);
        float forward = 1.0/(1.14+dot(LIGHT,VIEW));
        DIFFUSE_LIGHT += LIGHT_COLOR * ATTENUATION * (0.046+transmittance*(0.27+0.077*forward));
    }
}
