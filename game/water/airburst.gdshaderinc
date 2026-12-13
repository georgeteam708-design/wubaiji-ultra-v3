// A held trigger releases a finite charge. Reuse each stream segment as
// an independent ballistic packet rather than joining its ends into a tube.
uniform sampler2D burst_events : filter_nearest, repeat_disable;
uniform bool has_burst_events;

vec3 burst_packet(int slot, vec3 origin, vec3 axis, float rise, float period,
        vec3 camera, vec3 right, vec3 vertical, float scale_y, float key,
        bool micro, bool reflected, vec2 corner, out vec4 parcel, out float progress,
        out float cluster, out vec3 flux) {
    parcel = vec4(0.0, 1.0, 0.0, 0.0);
    progress = 0.0;
    cluster = 0.0;
    flux = vec3(0.0);
    vec4 newest = texelFetch(burst_events, ivec2(slot, 0), 0);
    if (newest.y <= 0.0 || clock - newest.x > period + newest.z + 0.25) return origin;

    // Assign a fixed subset of the same GPU budget to earlier releases.
    // Stable phases keep a paused frame reproducible after a backwards seek.
    vec4 randoms = spray_random(key);
    vec4 event = newest;
    if (randoms.z < 0.38) {
        int index = 1 + int(6.99 * pow(randoms.z / 0.38, 3.0));
        vec4 prior = texelFetch(burst_events, ivec2(slot, index), 0);
        if (prior.y > 0.0 && clock - prior.x < period + prior.z) event = prior;
    }
    vec4 seed = spray_random(key + 273.73 * fract(event.x * 0.389) + 4.74);
    float age = clock - event.x - event.z * seed.w;
    if (age < 0.0) return origin;
    float charge = sqrt(event.y);
    float speed = 9.81 * rise * charge;
    float fraction = age / max(0.01, rise * charge);
    progress = clamp(fraction, 0.0, 2.5);
    float f = seed.w;
    // Pressure subsides during the shot. The first parcels form a broken
    // crest while entrained spray lags behind in radial, slower fingers.
    float rim = sqrt(seed.x);
    float lag = f * f * f * 0.32 + 0.11 * seed.y * rim;
    float velocity = speed * (1.0 - lag);
    // Bundles separate along a few dominant flow directions. Residual
    // droplets continue through the space between them.
    float finger = floor(randoms.x * 7.0);
    float angle = TAU * (finger + 0.34 * seed.z + 0.1 * f) / 7.0 + float(slot);
    float lobes = 0.68 + 0.32 * sin(angle * 5.0 + float(slot) * 1.7 + 2.1 * f);
    vec2 radial = vec2(cos(angle), sin(angle)) * lobes;
    float drift = jet_drift(age);
    // Concentrate the leading charge while retaining individual trailing
    // fingers. Shot timing, pressure, height and fall remain fixture-driven.
    float spread = rim * (0.0081 + 0.010 * f + 0.019 * seed.z * seed.z);
    vec3 motion = axis * velocity;
    motion.xz += radial * speed * spread;
    vec3 world = origin + motion * vec3(drift, age, drift);
    world.y -= 4.905 * age * age;
    world.xz += wind_deflection(age) * (0.75 + seed.y) + radial * rim * 0.045;
    motion.y -= 9.81 * age;
    if (world.y < water_y - 0.14 || motion.y < -0.01 && world.y < water_y) return origin;
    float range_m = distance(camera, world);
    float pixel = max(0.0001, 2.0 * range_m / scale_y);
    float section = smoothstep(0.0, 0.17, age);
    float far_field = smoothstep(8.0, 56.0, range_m);
    float packet = (0.019 + 0.053 * seed.y) * (0.44 + 0.56 * section) * (0.55 + 0.45 * far_field);
    if (micro) packet = 0.0019 + 0.005 * seed.z;
    float width = max(0.81 * pixel, packet);
    float opacity = (0.40 + 0.45 * randoms.w) * smoothstep(-0.05, 0.10, world.y - water_y);
    opacity *= mix(1.0, 0.32, smoothstep(0.45, 1.8, fraction));
    opacity *= 1.0 - 0.73 * smoothstep(0.56, 0.99, f);
    opacity *= smoothstep(0.48, 1.60, range_m) * min(1.0, packet / width);
    if (micro) opacity *= 1.0 - smoothstep(11.0, 26.0, range_m);
    if (reflected) opacity *= 0.39;
    vec2 streak = vec2(dot(motion, right), dot(motion, vertical));
    float rate = length(streak);
    vec2 along = rate > 0.001 ? streak / rate : vec2(0.0, 1.0);
    float shutter = micro ? 0.00061 : 0.0067 + 0.0046 * seed.z;
    vec2 offset = along.yx * vec2(1.0, -1.0) * corner.x * width;
    offset += along * corner.y * (width + min(0.32, rate * shutter));
    parcel = vec4(opacity, 1.0, age, seed.z);
    cluster = smoothstep(0.98, 2.85, width / pixel);
    vec3 lamp = texelFetch(launches, ivec2(slot, row), 0).gba;
    if (max(lamp.r, max(lamp.g, lamp.b)) > 0.001) {
        flux = pow(lamp, vec3(2.2)) * fixture_light(world, normalize(camera - world), slot, -1, axis, origin);
    }
    return world + right * offset.x + vertical * offset.y;
}
