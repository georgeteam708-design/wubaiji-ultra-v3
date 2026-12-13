// See _godot_motion._slot_roll. Alpha 1 means no axial channel. Decode
// each launch separately: the reference changes near the world X poles.
vec3 sheet_across(vec4 heading) {
    vec3 raw = round(heading.rgb * 255.0) - vec3(128.0);
    if (dot(raw, raw) < 0.5) return vec3(1.0, 0.0, 0.0);
    vec3 normal = normalize(raw);
    vec3 ref_axis = abs(raw.x) <= 100.0 ? vec3(1.0, 0.0, 0.0) : vec3(0.0, 0.0, 1.0);
    vec3 tangent = normalize(cross(normal, ref_axis));
    float angle = TAU * heading.a;
    return cross(tangent, normal) * cos(angle) + tangent * sin(angle);
}
