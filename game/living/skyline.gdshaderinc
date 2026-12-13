// The city is two opaque batches. All masks below are stable in local UVs,
// including when the camera crosses the inlet or the scenery is scaled up.
// No light nodes or per-frame facade updates are needed.
float room_seed(vec2 p) {
    vec3 v = fract(vec3(p.xyx) * vec3(0.1031, 0.11369, 0.13787));
    v += dot(v, v.yzx + 19.19);
    return fract((v.x + v.y) * v.z);
}

void harbour_windows(vec2 uv, float day, inout vec3 base, inout float grain,
                      inout float metallic, inout vec3 glow) {
    vec2 room = floor(uv);
    vec2 unit = fract(uv);
    vec2 delta = min(vec2(0.72), fwidth(uv) * 0.56 + 0.005);
    float far = smoothstep(0.23, 0.7, max(delta.x, delta.y));
    vec2 parcel = floor(uv / 32.0);
    float tint_seed = room_seed(parcel);
    float floor_seed = room_seed(vec2(parcel.x, room.y));
    float wing_seed = room_seed(floor(room * vec2(0.25, 1.0)));
    float room_rand = room_seed(room);
    // Every face of one shell shares the Blender vertex pigment. Keep the
    // material continuous round corners, even as blinds and tenants vary.
    float limestone = smoothstep(0.176, 0.211, base.r);
    float bronze = smoothstep(0.126, 0.15, base.r) * (1.0 - limestone);
    float graphite = 1.0 - smoothstep(0.081, 0.103, base.r);
    float residential = max(limestone, bronze * 0.63);
    float curtain_wall = 1.0 - residential;
    vec2 district = mod(uv, vec2(32.0));
    float ground = 1.0 - smoothstep(1.0, 1.14, district.y);
    float shop = ground * smoothstep(0.51, 0.96, tint_seed);
    float column = (1.0 - smoothstep(0.13, 0.31 + delta.x, district.x)) *
                   smoothstep(0.811, 0.957, tint_seed);
    float cornice = 1.0 - smoothstep(0.031, 0.075 + delta.y * 0.5, abs(fract(uv.y * 0.25) - 0.93));
    vec2 clear = mix(vec2(0.462, 0.402), vec2(0.308, 0.249), residential);
    clear -= vec2(0.043, 0.086) * graphite;
    vec2 inside = 1.0 - smoothstep(clear - delta, clear + delta, abs(unit - 0.5));
    float pane = mix(inside.x * inside.y, 4.0 * clear.x * clear.y, far);
    pane = mix(pane, 0.26 + 0.37 * inside.x, shop);
    float shade = smoothstep(0.21, 0.89, unit.y);
    float jamb = 1.0 - smoothstep(0.008, 0.024 + 0.39 * delta.x, abs(unit.x - 0.51));
    float frame = 1.0 - smoothstep(0.018, 0.039 + delta.y, abs(unit.y - 0.651));
    float partition = 1.0 - (1.0 - far) * max(0.53 * jamb, 0.24 * frame);
    float blinds = 1.0 - smoothstep(0.55 + 0.45 * room_rand - delta.y,
                                     0.55 + 0.45 * room_rand + delta.y, unit.y);
    float interior = (0.42 + 0.8 * shade) * (0.24 + 0.76 * blinds);
    float lit = smoothstep(0.555, 0.784, mix(room_rand, wing_seed, 0.32) + 0.11 * (floor_seed - 0.5));
    float intensity = mix(lit * interior * partition * (0.064 + 0.68 * room_rand * (1.0 - wing_seed)), 0.032, far);
    vec3 lamps = mix(vec3(1.0, 0.56, 0.24), vec3(0.58, 0.74, 1.0),
                     smoothstep(0.39, 0.73, wing_seed * 0.12 + floor_seed * 0.41 + tint_seed * 0.47));
    // Limestone ribs, terracotta spandrels, two types of low-emissivity
    // glass and anodised aluminium. Recess the glazing behind sunshades.
    float pillar = 1.0 - smoothstep(0.052 - delta.x, 0.11 + delta.x, abs(mod(uv.x + 1.0, 2.0) - 1.0));
    float floor_edge = 1.0 - smoothstep(0.012, 0.064 + delta.y, abs(unit.y - 0.091));
    float reveal = 1.0 - smoothstep(0.03, 0.24 + delta.y, 1.0 - unit.y);
    float reveal_shade = mix(1.0 - 0.57 * reveal, 0.924, far);
    vec3 trim = mix(vec3(0.156, 0.22, 0.258), vec3(0.023, 0.036, 0.053), graphite);
    trim = mix(trim, vec3(0.274, 0.132, 0.069), bronze);
    trim = mix(trim, vec3(0.588, 0.469, 0.341), limestone);
    // Vertical metal panels sit in front of darker, recessed spandrels.
    // Salt streaks follow drainage joints and disappear at subpixel scale.
    float falloff = 1.0 - smoothstep(0.08, 0.44, max(delta.x, delta.y));
    float rainline = room_seed(vec2(floor(uv.x * 8.0), parcel.y));
    float runoff = (0.5 - rainline) * reveal * falloff;
    float spine = 1.0 - smoothstep(0.22, 0.34 + delta.x, district.x);
    float coarse = room_seed(vec2(parcel.x, floor(room.y / 4.0)));
    trim *= (0.74 + 0.23 * wing_seed + 0.25 * coarse) * (1.0 + 0.45 * runoff);
    trim *= 1.0 - 0.21 * spine;
    trim *= mix(vec3(0.73, 0.76, 0.81), vec3(1.09, 1.06, 0.99), tint_seed);
    trim *= 1.0 + (0.41 * floor_edge - 0.64 * cornice) * (1.0 - far);
    trim += vec3(0.062, 0.074, 0.093) * pillar * curtain_wall * (1.0 - far);
    vec3 glass = mix(vec3(0.019, 0.064, 0.115), vec3(0.01, 0.024, 0.049), graphite);
    glass = mix(glass, vec3(0.077, 0.059, 0.063), bronze);
    glass = mix(glass, vec3(0.042, 0.066, 0.077), limestone);
    float sky = smoothstep(0.5, 13.0, district.y + floor_seed);
    glass *= 0.52 + 1.08 * sky + 0.31 * room_rand;
    // Tenant blinds and the shadow cast by a slab above the window.
    float occupied = smoothstep(0.5, 0.91, wing_seed);
    float screen = 1.0 - smoothstep(0.04, 0.19 + delta.y, abs(unit.y - 0.59));
    float curtain_edge = 1.0 - smoothstep(0.04, 0.17 + delta.x, abs(unit.x - room_rand));
    glass += vec3(0.145, 0.122, 0.094) * (1.0 - blinds) * (0.36 + 0.64 * residential);
    glass += vec3(0.07, 0.092, 0.127) * occupied * (0.41 + 0.59 * screen);
    glass *= (1.0 - 0.49 * occupied * curtain_edge * falloff) * (0.79 + 0.47 * coarse);
    glass *= mix(partition * (0.79 + 0.33 * shade), 0.90, far);
    base = mix(trim, glass, pane) * reveal_shade;
    base *= mix(0.57 + 0.44 * smoothstep(0.0, 1.82, district.y), 1.0, far);
    grain = mix(0.36 + 0.36 * limestone, 0.089 + 0.071 * floor_seed, pane);
    metallic = mix(0.61 * curtain_wall + 0.37 * bronze, 0.44 + 0.33 * graphite, pane);
    vec3 uplight = mix(vec3(0.24, 0.3, 0.56), vec3(0.77, 0.17, 0.075), floor_seed);
    float curtain = smoothstep(1.0, 4.7, district.y);
    vec3 light = vec3(0.0025, 0.0036, 0.007) + vec3(0.019, 0.01, 0.005) * ground;
    light += lamps * intensity * pane * (0.51 + 0.54 * curtain)
             * (1.0 - 0.58 * curtain_edge * falloff);
    light += vec3(0.56, 0.325, 0.125) * shop * pane * (0.19 + 0.46 * room_rand) * partition;
    light += uplight * column * curtain * (1.0 - far);
    glow += light * mix(1.04, 0.047, day);
}

// Road U measures distance, V spans the footpaths and carriageway. A broad
// pool and two small lamp heads use the same metric interval as the markings.
void harbour_streets(vec2 uv, float day, inout vec3 base, inout vec3 glow) {
    float cross_road = abs(uv.y - 0.5);
    float edge = max(0.001, fwidth(uv.y) * 0.58);
    float curb = smoothstep(0.425 - edge, 0.425 + edge, cross_road);
    float divider = 1.0 - smoothstep(0.009 - edge, 0.011 + edge, cross_road);
    float length_pixel = fwidth(uv.x);
    float resolve = 1.0 - smoothstep(0.24, 2.1, length_pixel);
    float dash = mix(0.5, smoothstep(0.46, 0.54, fract(uv.x / 7.0)), resolve);
    base *= vec3(0.65, 0.69, 0.76) + vec3(1.52 * curb + 2.18 * divider * dash);
    vec2 d = vec2(fract(uv.x / 16.5) - 0.5, cross_road - 0.46);
    float head = dot(d, d);
    float pool = 0.19 / (1.0 + 28.0 * head);
    float lamp = 1.0 - smoothstep(0.00065, 0.0022 + edge * 0.04, head);
    // Opposing streams with speed in authored metres per second. Move
    // complete cells including their random spacing, so lights never pop.
    float direction = step(0.5, uv.y);
    vec2 lane = vec2((uv.x + TIME * mix(-8.2, 9.5, direction)) / 17.0, direction);
    float vehicle = room_seed(floor(lane));
    float along = abs(fract(lane.x) - mix(0.21, 0.79, vehicle));
    float tail = 1.0 - smoothstep(0.011, 0.044 + min(0.13, length_pixel / 30.0), along);
    float marker = 1.0 - smoothstep(0.006, 0.035 + edge, abs(abs(cross_road - 0.214) - 0.052));
    vec3 traffic = mix(vec3(0.73, 0.08, 0.025), vec3(0.94, 0.76, 0.49), lane.y);
    vec3 lamps = vec3(1.0, 0.51, 0.21) * (pool + 1.75 * lamp);
    float active_lane = step(0.53, vehicle);
    float tyre = abs(cross_road - 0.214);
    float spill = max(0.0, 1.0 - 5.6 * along - 5.0 * tyre);
    glow += lamps * (1.0 - day);
    glow += traffic * (tail * marker + 0.12 * spill) * active_lane * mix(1.0, 0.037, day);
    float asphalt = room_seed(floor(uv * vec2(0.42, 4.0)));
    float wear = 1.0 - smoothstep(0.009, 0.041 + edge, abs(tyre - 0.064));
    base *= mix(0.69, 0.98, asphalt) * (1.0 - 0.57 * spill * active_lane);
    base *= 1.0 - 0.35 * wear * resolve;
}
