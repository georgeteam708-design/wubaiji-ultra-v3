shader_type spatial;
render_mode cull_disabled, depth_draw_never, specular_disabled;
global uniform vec4 stage_weather;
global uniform float stage_daylight;
global uniform float stage_water_level;
uniform sampler2D noise_map : filter_linear_mipmap, repeat_enable;
uniform float offset;
varying float clearance;
varying vec3 across;
varying vec3 up;
varying float aeration;

void vertex() {
    float t = UV.y;
    float flight = sqrt(max(t,0.0));
    // Keep the crest anchored; entrained spray spreads as the fall accelerates.
    float flare = smoothstep(0.30,0.77,t);
    VERTEX.x *= 1.0 + flare * (0.32 + stage_weather.z*0.15);
    VERTEX.x += sin(t*3.1+offset)*t*0.47 + t*t*(stage_weather.z*4.2 + sin(TIME*1.6+offset)*0.6);
    VERTEX.z += flight*2.8 + sin(t*17.0 + TIME)*0.09*t;
    // Keep the same breakup height when the world expands around a large rig.
    clearance = ((MODEL_MATRIX*vec4(VERTEX,1.0)).y-stage_water_level)/max(0.01,length(MODEL_MATRIX[1].xyz));
    // The last rows curl out at the receiving surface and spread into foam.
    float toe = 1.0-smoothstep(-0.15,2.1,clearance);
    VERTEX.x *= 1.0 + toe * 0.14;
    VERTEX.z += toe*toe*0.52;
    across = normalize(MODELVIEW_MATRIX[0].xyz);
    up = normalize(MODELVIEW_MATRIX[1].xyz);
}

void fragment() {
    float t = UV.y;
    float flight = sqrt(t+0.003);
    float dissolve = 1.0-smoothstep(0.0,8.0,clearance);
    float bend = texture(noise_map,vec2(flight*0.28-TIME*0.0375,offset)).r-0.5;
    float u = UV.x + bend*(0.012+0.11*t);
    float lane = texture(noise_map,vec2(u*0.67+offset,flight*(0.12+0.29*t)-TIME*0.0325)).r;
    float flow = texture(noise_map,vec2(u*0.48+offset,flight*0.59-TIME*0.24)).r;
    float streak = texture(noise_map,vec2(u*1.57,flight*0.86-TIME*0.35+offset)).r;
    float billow = texture(noise_map,vec2(u*0.32+offset,flight*1.18-TIME*0.21)).r;
    float foam = texture(noise_map,vec2(u*1.29,clearance*0.26+TIME*0.168)+offset).r;
    float density = 0.29*lane + 0.31*flow + 0.23*streak + 0.17*billow;
    aeration = smoothstep(0.37,0.65,density + t*0.04);
    float span = abs(u-0.5)+0.25*(0.5-flow)+t*(0.55-lane)*0.48;
    float rim = 1.0-smoothstep(0.21,0.49,span);
    float veil = smoothstep(0.26,0.56,density - dissolve*0.15);
    float spray = dissolve * smoothstep(0.36,0.67,billow) * 0.39;
    float contact = smoothstep(-0.01,0.45,clearance);
    float edge = smoothstep(0.0,0.22,0.47-abs(UV.x-0.5));
    float boiling = (1.0-smoothstep(0.10,0.47+foam*1.85,clearance))*edge;
    float mist = boiling * smoothstep(0.34,0.68,foam);
    aeration = mix(aeration,0.76+0.21*foam,boiling);
    float ripple = (lane-0.5)*2.1 + (flow-0.5)*0.84;
    NORMAL = normalize(NORMAL + across*ripple + up*(0.19 + 0.5*(streak-0.5)));
    vec3 albedo = mix(vec3(0.09,0.24,0.34),vec3(0.76,0.87,0.94),aeration);
    ALBEDO = albedo * mix(0.89,0.93,stage_daylight);
    ROUGHNESS = 0.55 + 0.38*aeration;
    SPECULAR = 0.12;
    float core = contact*rim*(0.14+0.68*veil+spray)*(1.0-0.52*dissolve);
    ALPHA = clamp(contact*mist*0.72+core*(1.0-boiling),0.0,0.89);
}

void light() {
    // Foam scatters at grazing incidence as well as against the sun. Let
    // Forward+ apply the same atmosphere and shadow maps as the island.
    if (LIGHT_IS_DIRECTIONAL) {
        float forward = pow(max(0.0,-dot(VIEW,LIGHT)),5.0);
        float wrap = max(0.0,0.49+0.51*dot(NORMAL,LIGHT));
        float phase = 0.10 + 0.51*wrap + 0.32*forward;
        DIFFUSE_LIGHT += LIGHT_COLOR*(ATTENUATION/PI)*phase*(0.71+0.46*aeration);
    }
}
