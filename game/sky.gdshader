shader_type sky;

// Use the measured horizon and sun longitude of each lat-long panorama.
// Anchor the background and its irradiance to the same azimuth as the sun.
uniform sampler2D panorama : source_color, filter_linear, repeat_enable;
uniform sampler2D stars : source_color, filter_linear, repeat_enable;
uniform sampler2D vapor : filter_linear_mipmap, repeat_enable;
uniform float solar_phase = 1.0;
uniform float moon_visibility = 0.0;
uniform float afternoon = 0.0;
uniform float day = 1.0;
uniform float noon = 0.5;
uniform float longitude;
uniform bool polar;
uniform bool harbor;
uniform bool highland;
uniform bool sunset;
global uniform vec4 stage_weather;
uniform float sun_elevation;
uniform float sun_yaw;
uniform vec3 warmth : source_color = vec3(1.0);

// The density texture already contains the octave stack. Two displaced
// samples towards the key approximate the short and long optical paths
// through the cloud; seams close after exactly one revolution.
vec3 cloud_bank(vec3 sky_color, vec3 ray, vec3 sun, float az, float drift, float haze, vec3 sunlight, float edge) {
    float altitude = ray.y;
    float coastal = harbor ? 1.0 : 0.0;
    float influence = smoothstep(0.012,0.10-0.04*coastal,altitude)*(1.0-smoothstep(0.36,0.69,altitude));
    vec2 p = vec2(az / TAU * 3.0 - drift, 0.59 * altitude + 0.36 + drift * 0.125);
    vec2 eddies = vec2(drift * 0.375, -drift * 0.25 + 0.009*stage_weather.z*sin(drift*TAU));
    float shape = texture(vapor, p).r;
    float detail = texture(vapor, p * 3.0 + eddies).r;
    float breakup = texture(vapor, p * 9.0 - eddies).r;
    // Flatten the cloud base and erode successive banks at different rates.
    float tall = altitude - 0.134;
    float profile = tall * tall * 3.32 + 0.15*(1.0-smoothstep(0.05,0.099,altitude));
    float bank = shape*0.68 + detail*0.24 + breakup*0.08 - profile + haze*0.13;
    float density = max(bank - 0.503 + 0.074 * coastal, 0.0);
    float alpha = influence * (1.0 - exp(-density*17.0));
    vec2 towards = vec2(dot(sun.xz,vec2(cos(az),sin(az))),sun.y);
    vec2 shift = towards * vec2(0.023,0.028);
    float near_density = texture(vapor,p + shift * 0.51).r;
    float far_density = texture(vapor,p + shift * 1.72).r;
    float darkening = max(0.0,near_density*0.55 + far_density*0.45 - shape*0.32 - 0.22);
    float transmitted = exp(-8.1*darkening - density * 2.85);
    float direct = smoothstep(-0.09,0.115,solar_phase);
    vec3 fill = mix(vec3(0.38,0.33,0.46), vec3(0.57,0.69,0.93),noon);
    vec3 shaft = mix(vec3(1.0,0.42,0.28),sunlight,direct);
    float silver = (0.32+edge*1.35) * (1.0-smoothstep(0.0,0.085,density));
    vec3 cloud = fill * (0.40+0.65*transmitted+altitude*0.51)
        + shaft * transmitted * (1.62+1.6*direct+silver) * (0.39+direct*0.61);
    return mix(sky_color, cloud, alpha * (0.39+0.49*direct+0.05*noon));
}

void sky() {
    vec3 d = normalize(EYEDIR);
    float az = atan(d.x, -d.z);
    float alt = asin(clamp(d.y, -1.0, 1.0));
    float wind = stage_weather.z;
    float haze = clamp(stage_weather.x * 0.81 + stage_weather.y * 0.43 + stage_weather.w * 0.64,0.0,0.98);
    // A weather transition changes the turbulence, never the accumulated
    // displacement. TIME wraps at 3600 s so use whole periods on both axes.
    float drift = TIME / 3600.0 * 8.0;
    if (sunset) alt *= 1.29;
    if (highland) alt = 0.12 + alt*0.88;
    float lat = 0.5 - alt / PI;
    vec3 bg = texture(panorama, vec2(az / TAU + longitude + sin(drift * TAU) * 0.008, clamp(lat, 0.001, 0.999))).rgb;
    float night_lat = 0.5 - (max(alt, 0.0) * 0.81 + 0.296) / PI;
    vec3 starlight = texture(stars, vec2(az/TAU+0.606,night_lat)).rgb;
    vec3 daylight = bg;
    bg=starlight;
    {
        // Optical extinction near the horizon also softens stars in the IBL.
        float elevation = max(d.y, 0.0);
        float airglow = exp(-elevation * 8.5);
        vec3 dark = harbor ? vec3(0.009, 0.021, 0.043) : vec3(0.017, 0.018, 0.024);
        vec3 rim = harbor ? vec3(0.013, 0.047, 0.085) : vec3(0.031, 0.035, 0.046);
        vec3 peaks = max(vec3(0.0), starlight - vec3(0.48));
        float visibility = smoothstep(0.09, 0.78, elevation) * (harbor ? 0.004 : 0.082);
        bg = mix(dark, rim, airglow) + visibility * peaks / (1.0 + peaks * 0.38);
        if (harbor) {
            float clouds = dot(daylight, vec3(0.21, 0.72, 0.07));
            float bounce = clouds / (clouds + 0.45);
            bg += (vec3(0.023,0.011,0.005)*bounce + vec3(0.024,0.022,0.018)*exp(-elevation*15.0))*exp(-elevation*5.0);
        }
        float x = d.x * 4.0 + d.z * 1.2 + (0.11+0.045*wind)*sin(drift*TAU*11.0);
        if (polar) for(int i = 0; i < 3; i++) {
            float phase = float(i) * 2.17;
            float edge = 0.17 + float(i) * 0.09 + sin(x * 1.6 + phase) * 0.045 + cos(4.0 * x + phase) * 0.015;
            float h = d.y - edge;
            float tail = smoothstep(-0.036, 0.021, h) * exp(-max(h, 0.0) * 11.0);
            float folds = 0.45 + 0.24 * sin(x * 6.5 + phase) + 0.12 * sin(49.0 * x + sin(x * 8.0) + phase);
            folds += 0.07 * sin(x * 127.0 + phase) + 0.032 * sin(x * 338.0);
            vec3 band = mix(vec3(0.04, 1.45, 1.28), vec3(1.2, 0.38, 2.25), smoothstep(0.0, 0.19, h));
            bg += tail * band * folds * 0.54;
        }
        bg = mix(dark * 0.54, bg, smoothstep(-0.24, 0.0, d.y));
    }
    vec3 dark_sky=bg;
    vec3 sun = vec3(sin(sun_yaw)*cos(sun_elevation),sin(sun_elevation),-cos(sun_yaw)*cos(sun_elevation));
    float distance2 = max(0.0,2.0-2.0*dot(d,sun));
    float disc_dist = sqrt(distance2);
    float edge = 1.0/(1.0+distance2*5.2);
    float height = max(0.0,d.y);
    float path = exp(-height * (highland ? 7.4 : 5.95));
    // The survey HDR supplies high wisps and horizon detail. Do not retain
    // the photographed sun or the day will have two different key lights.
    float hdr = dot(max(daylight,vec3(0.0)), vec3(0.21,0.72,0.07));
    float cirrus = hdr/(hdr+1.48);
    vec3 zenith = mix(vec3(0.060,0.241,0.455),vec3(0.038,0.219,0.665),noon);
    vec3 horizon = mix(vec3(1.18,0.80,0.63),vec3(1.15,1.37,1.69),noon);
    if (harbor) {
        horizon *= mix(vec3(0.96, 0.94, 0.97), vec3(0.64, 0.76, 0.88), noon);
        path *= exp(-height * 5.5);
    }
    vec3 clear = mix(zenith,horizon,path);
    float haze_band = exp(-abs(height-0.125)*5.5);
    float afterglow = 1.0-smoothstep(-0.08,0.056,solar_phase);
    vec3 sunset_band = mix(vec3(2.1,0.78,0.24),vec3(2.52,0.52,0.80),afternoon);
    vec3 twilight = mix(vec3(0.055,0.14,0.42),vec3(0.326,0.183,0.374),path);
    twilight += sunset_band * haze_band * (0.40 + 0.91*edge);
    clear += vec3(0.63,0.71,0.94) * cirrus * (0.42+path*0.35);
    clear += warmth * (1.0-noon) * (0.26+1.37*edge) * haze_band;
    clear = mix(clear,twilight,afterglow);
    float solar = smoothstep(-0.018,0.031,solar_phase);
    float solar_disc = 1.0-smoothstep(0.0040,0.0058,disc_dist);
    clear += warmth * solar * (0.039 / (distance2+0.006) + 32.0 * solar_disc);
    if(day > 0.0 && d.y > 0.012 && d.y < 0.69) {
        clear = cloud_bank(clear,d,sun,az,drift,haze,warmth,edge);
    }
    clear *= mix(0.19,1.0,smoothstep(-0.47,0.0,d.y));
    dark_sky += moon_visibility*vec3(0.69,0.76,1.0)
        *(0.00026/(distance2+0.002)+4.0*(1.0-smoothstep(0.008,0.009,disc_dist)));
    bg = mix(dark_sky,clear,day*mix(0.90,1.0,day));
    float lightness = dot(min(bg,vec3(1.6)),vec3(0.21,0.72,0.07));
    vec3 overcast = vec3(0.57,0.68,0.83) * (mix(0.016,0.48,day)+lightness*0.49);
    COLOR = mix(bg,overcast,haze);
}
