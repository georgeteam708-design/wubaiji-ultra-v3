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

// A low, slow line of distant towers. The base dissolves into the horizon
// haze before the nearer clouds take over. The angular scale separates
// the banks even through the 24 degree lens used over the harbor.
vec3 distant_clouds(vec3 sky_color, vec3 ray, float turn, float drift, float light, float haze, float lod) {
    float height = ray.y;
    vec2 uv = vec2(6.0 * turn, 1.74 * height) + vec2(0.235, 0.61);
    uv += ray.xz * 0.16 + vec2(-0.75, 0.125) * drift;
    float shape = textureLod(vapor, uv, max(lod + 0.9, 0.0)).r;
    float detail = textureLod(vapor, 3.0 * uv + vec2(0.23, drift * 0.125), max(lod + 2.4, 0.0)).r;
    // Uneven condensation height softens the dark underside at twilight.
    float floor_y = 0.002 + max(0.0, 0.024 * (0.74 - shape));
    float rise = smoothstep(floor_y, floor_y + 0.038 - 0.013 * detail, height);
    float profile = max(0.0, height - 0.037);
    float density = mix(shape, detail, 0.23) - 0.483 - 41.0 * profile * profile + haze * 0.09;
    float cover = rise * (1.0 - smoothstep(0.084, 0.15, height)) * smoothstep(-0.014, 0.072, density);
    float top = smoothstep(0.009, 0.079, height) * (0.83 + detail * 0.29 - smoothstep(0.03, 0.25, density) * 0.42);
    vec3 shade = mix(vec3(0.19, 0.116, 0.21), vec3(0.24, 0.33, 0.49), noon);
    vec3 lit = mix(vec3(1.6, 0.56, 0.28), vec3(1.5, 1.54, 1.69), noon);
    vec3 bank = shade + lit * (0.12 + 1.03 * top) * (0.17 + 0.83 * light);
    return mix(sky_color, bank, cover * (harbor ? 0.64 : 0.39) * (0.69 + 0.31 * light));
}

// Use the shared seamless field at three scales. Slope towards the sun
// controls highlights on the lobes, optical thickness darkens their bases.
vec3 cumulus(vec3 sky_color, vec3 ray, vec3 sun, float turn, float drift, float haze, float edge, float lod) {
    float h = ray.y;
    float wind = stage_weather.z;
    float light = smoothstep(-0.12, 0.16, solar_phase);
    if (!AT_CUBEMAP_PASS && h < 0.15) {
        sky_color = distant_clouds(sky_color, ray, turn, drift, light, haze, lod);
    }

    vec2 p = vec2(3.0 * turn, 0.74 * h + 0.36) + ray.xz * vec2(0.085, 0.042);
    p += vec2(-1.375, 0.125) * drift;
    float lift = sin(TAU * 3.0 * drift + 4.0 * ray.x - ray.z) * (0.003 + 0.006 * wind);
    float base = h - 0.068 - lift;
    float depth = smoothstep(-0.037, 0.033, base) * (1.0 - smoothstep(0.40, 0.67, h));
    if (depth <= 0.0) {
        return sky_color;
    }
    float tall = h - 0.163;
    float profile = tall * tall * 2.27 + 0.115 * (1.0 - smoothstep(-0.01, 0.036, base));
    float shape = textureLod(vapor, p, max(lod - 0.4, 0.0)).r;
    float bank = shape;
    vec2 shear = vec2(0.5, -0.375) * drift + vec2(lift, -lift);
    vec2 cells = p * 3.0 + shear;
    float lobes = 0.0;
    if (!AT_CUBEMAP_PASS) {
        lobes = textureLod(vapor, cells, max(lod + 1.2, 0.0)).r;
        float breakup = textureLod(vapor, p * 9.0 - shear, max(lod + 2.75, 0.0)).r;
        bank = mix(shape, lobes, 0.245) + (breakup - 0.5) * 0.087;
    }
    float density = bank - profile - (harbor ? 0.479 : 0.506) + haze * 0.12;
    // Keep the lit edges defined, but thin the outer fragments of the cloud.
    if (density <= -0.026) {
        return sky_color;
    }
    float alpha = depth * mix(smoothstep(-0.026, 0.11, density), smoothstep(-0.006, 0.046, density), 0.64);
    float shadow = shape;
    if (!AT_CUBEMAP_PASS) {
        // Tangent to the latitude circle, with a small upward component
        // even at sunset so the illuminated cap stays above the dark belly.
        vec2 toward = vec2(dot(sun.xz, vec2(-ray.z, ray.x)), max(0.18, sun.y - h * dot(ray, sun)));
        vec2 step_uv = toward * vec2(0.016, 0.023);
        float near_field = textureLod(vapor, p + step_uv, max(lod, 0.0)).r;
        float lit_lobes = textureLod(vapor, cells + step_uv * 1.45, max(lod + 1.2, 0.0)).r;
        near_field += 0.32 * (lit_lobes - lobes);
        float far_field = textureLod(vapor, p + step_uv * 2.8, max(lod, 1.0)).r;
        shadow = mix(near_field, far_field, 0.38);
    }
    float mass = max(0.0, density);
    float blocker = max(0.0, shadow - 0.42 + (shadow - bank) * 0.48);
    float transmitted = exp(-5.5 * blocker - 2.5 * mass);
    float cap = smoothstep(0.015, 0.156, base);
    float lining = (1.0 - smoothstep(0.006, 0.079, mass)) * (0.25 + edge * edge * 1.9);
    vec3 shade = mix(vec3(0.20, 0.125, 0.204), vec3(0.34, 0.435, 0.626), noon);
    vec3 lit = mix(vec3(1.0, 0.32, 0.185), warmth, light);
    vec3 cloud = shade * (0.64 + 0.43 * cap + 0.33 * transmitted);
    cloud += lit * (0.42 + 0.58 * light) * transmitted * (1.5 + 1.05 * cap + lining);
    cloud += min(sky_color, vec3(3.8)) * (1.0 - light) * (0.17 + 0.29 * cap);
    return mix(sky_color, cloud, alpha * (0.59 + 0.33 * light));
}

// A separate high sheet projected onto the viewing hemisphere. No longitude
// singularity or pole pinch. Advect the streamers along their long axis.
vec3 high_clouds(vec3 sky_color, vec3 ray, float drift, float lod, float edge) {
    vec2 uv = ray.xz * vec2(0.17, 0.58) / (0.48 + ray.y);
    uv += vec2(-0.5, 0.125) * drift;
    float streak = textureLod(vapor, uv, max(0.0, lod)).r;
    uv.y += 0.08 * streak;
    float filament = textureLod(vapor, uv * 3.0 - vec2(0.25 * drift, 0.0), max(0.0, lod + 1.4)).r;
    float veil = smoothstep(0.458, 0.78, mix(streak, filament, 0.32));
    float weight = smoothstep(0.15, 0.36, ray.y) * (0.27 + 0.07 * stage_weather.w);
    vec3 frost = mix(vec3(1.13, 0.47, 0.36), vec3(1.4, 1.54, 1.66), noon);
    return mix(sky_color, frost * (0.76 + 0.4 * edge), veil * weight);
}

// Sample a folded curtain in magnetic coordinates. Layers share a wind
// field with the clouds but move on a slower, independent time scale.
// Use continuous direction coordinates at the longitude seam and mip the
// fine rays for reflections and the much smaller irradiance cubemap.
vec3 magnetic_curtain(vec3 ray, float drift, float lod) {
    vec2 p = ray.xz / max(0.32, 0.93 + ray.y * 0.24);
    float t = TAU * drift;
    vec2 advection = 0.024 * vec2(sin(2.0 * t), cos(t));
    vec2 flow = p * 0.31 + advection;
    float swirl = textureLod(vapor, flow, 1.5).r - 0.5;
    float wave = textureLod(vapor, flow * 0.36 + 0.17, 1.9).r - 0.5;
    float warp = 0.17 * swirl + 0.41 * wave;
    float altitude = ray.y - warp - 0.20;
    float lean = dot(p, vec2(0.56, -0.83)) + 0.19 * ray.y;
    vec3 glow = vec3(0.0);
    for (int i = 0; i < 2; i++) {
        float layer = float(i);
        float x = lean + warp * 0.24 + layer * 0.37;
        float edge = 0.032 * sin(x * 12.0 + 0.44 * sin(t * 3.0)) + 0.11 * layer;
        float above = altitude - edge;
        vec2 strip = vec2(x * 0.78 + advection.y, 0.62 + layer * 0.19 + 0.044 * above);
        float billow = textureLod(vapor, strip, max(lod, 0.0)).r;
        float rays = textureLod(vapor, strip * vec2(6.3, 0.43) + 0.31 * wave, max(0.0, lod + 2.25)).r;
        float density = smoothstep(0.23, 0.75, billow * 0.66 + rays * 0.34);
        float veil = smoothstep(-0.034, 0.013, above) * exp(-max(above, 0.0) * 12.1);
        vec3 emission = mix(vec3(0.077, 0.69, 0.54), vec3(0.44, 0.16, 0.67),
            smoothstep(0.017, 0.164, above));
        glow += emission * veil * (0.08 + density * 0.87) * (0.85 - 0.38 * layer);
    }
    return glow * smoothstep(0.034, 0.125, ray.y);
}

void sky() {
    vec3 d = normalize(EYEDIR);
    float az = atan(d.x, -d.z);
    float altitude = asin(clamp(d.y, -1.0, 1.0));
    // EYEDIR is continuous across the longitude seam, unlike atan(). Use
    // its angular footprint for mip selection and the apparent solar disc.
    float pixel = max(length(dFdx(d)), length(dFdy(d)));
    float lod = log2(max(pixel * float(textureSize(vapor, 0).x), 0.001));
    float wind = stage_weather.z;
    float haze = clamp(stage_weather.x * 0.81 + stage_weather.y * 0.43 + stage_weather.w * 0.64,0.0,0.98);
    // A weather transition changes the turbulence, never the accumulated
    // displacement. TIME wraps at 3600 s so use whole periods on both axes.
    float drift = TIME / 3600.0 * 8.0;
    float alt = sunset ? altitude * 1.29 : altitude;
    if (highland) alt = 0.12 + alt*0.88;
    float lat = 0.5 - alt / PI;
    vec3 bg = texture(panorama, vec2(az / TAU + longitude + sin(drift * TAU) * 0.008, clamp(lat, 0.001, 0.999))).rgb;
    vec3 daylight = bg;
    if (day < 1.0) {
        // Photograph-specific daylight remapping must not wrap the stars at the pole.
        float night_lat = clamp(0.5 - (max(altitude, 0.0) * 0.81 + 0.296) / PI, 0.001, 0.999);
        vec3 starlight = texture(stars, vec2(az/TAU+0.606,night_lat)).rgb;
        // Optical extinction near the horizon also softens stars in the IBL.
        float elevation = max(d.y, 0.0);
        float airglow = exp(-elevation * 8.5);
        vec3 dark = harbor ? vec3(0.009, 0.021, 0.043) : vec3(0.008, 0.016, 0.039);
        vec3 rim = harbor ? vec3(0.013, 0.047, 0.085) : vec3(0.032, 0.052, 0.088);
        // Separate the photographed diffuse sky from compact highlights by
        // luminance to retain the original star colour through extinction.
        float value = dot(starlight, vec3(0.213, 0.715, 0.072));
        float extinction = exp(-0.138 / max(elevation, 0.012));
        float peaks = max(0.0, value - 0.68);
        vec3 star = starlight * (peaks / max(0.68, value)) / (1.0 + 0.29 * peaks);
        float visibility = extinction * (harbor ? 0.026 : 0.36);
        bg = mix(dark, rim, airglow) + visibility * star;
        if (!harbor) {
            bg += vec3(0.025, 0.038, 0.066) * min(0.62, value) * extinction;
        }
        if (harbor) {
            float clouds = dot(daylight, vec3(0.21, 0.72, 0.07));
            float bounce = clouds / (clouds + 0.45);
            bg += (vec3(0.023,0.011,0.005)*bounce + vec3(0.024,0.022,0.018)*exp(-elevation*15.0))*exp(-elevation*5.0);
        }
        if (polar && d.y > 0.034) {
            bg += magnetic_curtain(d, drift, lod) * (1.0 - haze);
        }
        bg = mix(dark * 0.54, bg, smoothstep(-0.24, 0.0, d.y));
    }
    vec3 dark_sky=bg;
    vec3 sun = vec3(sin(sun_yaw)*cos(sun_elevation),sin(sun_elevation),-cos(sun_yaw)*cos(sun_elevation));
    float distance2 = dot(d - sun, d - sun);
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
    // Earth shadow below the illuminated belt. The upper layer retains the
    // last warm light while the skyline falls into cooler violet shadow.
    float belt = height - 0.129 + 0.23 * solar_phase;
    float haze_band = exp(-22.0 * (height - 0.11) * (height - 0.11));
    float afterglow = 1.0 - smoothstep(-0.12, 0.16, solar_phase);
    vec3 sunset_band = mix(vec3(1.92, 0.78, 0.37), vec3(2.63, 0.72, 0.87), afternoon);
    vec3 twilight = mix(vec3(0.067, 0.122, 0.35), vec3(0.39, 0.178, 0.345), path);
    float veil = smoothstep(0.002, 0.122, height + 0.21 * solar_phase);
    twilight += sunset_band * exp(-31.0 * belt * belt) * (0.13 + 2.06 * veil) * (0.79 + 0.67 * edge);
    clear += vec3(0.63,0.71,0.94) * cirrus * (0.42+path*0.35);
    clear += warmth * (1.0-noon) * (0.18+1.28*edge) * haze_band;
    clear = mix(clear,twilight,afterglow);
    float solar = smoothstep(-0.018,0.031,solar_phase);
    float aa = max(0.00013, pixel * 0.68);
    // The directional light owns the direct beam. Keep only the broad glow
    // in the 256px diffuse/specular radiance map to avoid sub-texel flashes.
    float solar_disc = AT_CUBEMAP_PASS ? 0.0 : 1.0 - smoothstep(0.0049-aa, 0.0049+aa, disc_dist);
    clear += warmth * solar * (0.039 / (distance2+0.006) + 32.0 * solar_disc);
    if (day > 0.0 && !AT_CUBEMAP_PASS && d.y > 0.15) {
        clear = high_clouds(clear, d, drift, lod, edge);
    }
    if (day > 0.0 && d.y > 0.002 && d.y < 0.67) {
        clear = cumulus(clear, d, sun, az / TAU, drift, haze, edge, lod);
    }
    clear *= mix(0.19,1.0,smoothstep(-0.47,0.0,d.y));
    float moon_disc = AT_CUBEMAP_PASS ? 0.0 : 1.0 - smoothstep(0.0085-aa, 0.0085+aa, disc_dist);
    dark_sky += moon_visibility * vec3(0.69,0.76,1.0) * (0.00026 / (distance2 + 0.002) + 4.0 * moon_disc);
    bg = mix(dark_sky,clear,day*mix(0.90,1.0,day));
    float lightness = dot(min(bg,vec3(1.6)),vec3(0.21,0.72,0.07));
    vec3 overcast = vec3(0.57,0.68,0.83) * (mix(0.016,0.48,day)+lightness*0.49);
    COLOR = mix(bg,overcast,haze);
}
