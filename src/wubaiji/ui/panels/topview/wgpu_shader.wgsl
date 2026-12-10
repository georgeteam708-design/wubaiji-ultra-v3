// TopView & Boat Oarsmen unified 120Hz WGPU shader (pre-native PySide6 QWindow surface).
// Supports:
// - Periodic anti-aliased CAD grid & origin axes
// - Instanced fixture markers (selection highlight & SpatialPoseOverride positions)
// - Instanced anti-aliased CAD segments, drag vectors & Boat Oarsmen flow ribbons
// - Instanced ghost formation target rings & motion rail control beads
// - Foreground CAD precision crosshair pass

struct View {
    viewport: vec4f,
    origin_step: vec4f,
    bed_top: vec4f,
    bed_bottom: vec4f,
    grid_minor: vec4f,
    grid_major: vec4f,
    axis: vec4f,
    fixture_fill: vec4f,
    fixture_stroke: vec4f,
    selection_fill: vec4f,
    selection_stroke: vec4f,
    output_flags: vec4f,
    crosshair_xy: vec4f,
    crosshair_core: vec4f,
    crosshair_halo: vec4f,
};

struct RibbonSegment {
    endpoints: vec4f,
    rgba: vec4f,
};

@group(0) @binding(0) var<uniform> view: View;
@group(0) @binding(1) var<storage, read> points: array<vec4f>;
@group(0) @binding(1) var<storage, read> ribbons: array<RibbonSegment>;

fn channel_to_linear(value: vec3f) -> vec3f {
    let base = max(vec3f(0.0), (value + vec3f(0.055)) / vec3f(1.055));
    return select(
        value / vec3f(12.92),
        pow(base, vec3f(2.4)),
        value > vec3f(0.04045),
    );
}

fn target_color(color: vec3f) -> vec3f {
    return select(color, channel_to_linear(color), view.output_flags.x > 0.5);
}

fn over(front: vec4f, back: vec4f) -> vec4f {
    return front + back * (1.0 - front.a);
}

fn ink(color: vec4f, coverage: f32) -> vec4f {
    let alpha = color.a * coverage;
    return vec4f(color.rgb * alpha, alpha);
}

fn line(color: vec4f, d: f32, width: f32) -> vec4f {
    return ink(color, clamp(0.5 + 0.5 * width - d, 0.0, 1.0));
}

fn periodic_distance(x: f32, origin: f32, period: f32) -> f32 {
    return abs(fract((x - origin) / period + 0.5) - 0.5) * period;
}

fn grid_line(x: f32, origin: f32) -> vec4f {
    let step = view.origin_step.z;
    let dpr = view.viewport.z;
    let major_distance = periodic_distance(x, origin, step * 4.0);
    if major_distance < 0.5 + 0.5 * dpr {
        return line(view.grid_major, major_distance, dpr);
    }
    return line(view.grid_minor, periodic_distance(x, origin, step), 0.75 * dpr);
}

@vertex
fn grid_vertex(@builtin(vertex_index) index: u32) -> @builtin(position) vec4f {
    let triangle = array<vec2f, 3>(vec2f(-1.0, -1.0), vec2f(3.0, -1.0), vec2f(-1.0, 3.0));
    return vec4f(triangle[index], 0.0, 1.0);
}

@fragment
fn grid_pixel(@builtin(position) location: vec4f) -> @location(0) vec4f {
    let origin = view.origin_step.xy;
    let dpr = view.viewport.z;
    let bed = mix(view.bed_top, view.bed_bottom, clamp(location.y / max(1.0, view.viewport.y), 0.0, 1.0));
    let verticals = grid_line(location.x, origin.x);
    let horizontals = grid_line(location.y, origin.y);
    let horizontal_axis = line(view.axis, abs(location.y - origin.y), 1.25 * dpr);
    let vertical_axis = line(view.axis, abs(location.x - origin.x), 1.25 * dpr);
    let rgb = over(vertical_axis, over(horizontal_axis, over(horizontals, over(verticals, bed)))).rgb;
    return vec4f(target_color(rgb), 1.0);
}

struct Marker {
    @builtin(position) position: vec4f,
    @location(0) radial: vec2f,
    @location(1) @interpolate(flat) selected: f32,
    @location(2) @interpolate(flat) role: f32,
};

@vertex
fn marker_vertex(@builtin(vertex_index) vertex: u32, @builtin(instance_index) index: u32) -> Marker {
    let corners = array<vec2f, 6>(
        vec2f(-1.0, -1.0), vec2f(1.0, -1.0), vec2f(-1.0, 1.0),
        vec2f(-1.0, 1.0), vec2f(1.0, -1.0), vec2f(1.0, 1.0),
    );
    let point = points[index];
    let radius_factor = view.origin_step.w;
    let dpr = view.viewport.z;
    let extent = (3.5 + 0.5) * radius_factor * dpr + 1.0;
    let offset = corners[vertex] * extent;
    let center = point.xy * (dpr * view.viewport.w) + view.origin_step.xy;
    let location = center + offset;
    let clip = location / view.viewport.xy * vec2f(2.0, -2.0) + vec2f(-1.0, 1.0);
    return Marker(vec4f(clip, 0.0, 1.0), offset, point.z, point.w);
}

@fragment
fn marker_pixel(marker: Marker) -> @location(0) vec4f {
    let radius_factor = view.origin_step.w;
    let dpr = view.viewport.z;
    let distance = length(marker.radial);
    let fill = select(view.fixture_fill, view.selection_fill, marker.selected > 0.5);
    let stroke = select(view.fixture_stroke, view.selection_stroke, marker.selected > 0.5);
    let radius = 3.5 * radius_factor * dpr;
    let half_stroke = 0.5 * radius_factor * dpr;
    let inner = clamp(0.5 + radius - half_stroke - distance, 0.0, 1.0);
    let outer = clamp(0.5 + radius + half_stroke - distance, 0.0, 1.0);
    let face = ink(vec4f(target_color(fill.rgb), fill.a), inner);
    let edge = ink(vec4f(target_color(stroke.rgb), stroke.a), outer - inner);
    return face + edge;
}

@vertex
fn ghost_vertex(@builtin(vertex_index) vertex: u32, @builtin(instance_index) index: u32) -> Marker {
    let corners = array<vec2f, 6>(
        vec2f(-1.0, -1.0), vec2f(1.0, -1.0), vec2f(-1.0, 1.0),
        vec2f(-1.0, 1.0), vec2f(1.0, -1.0), vec2f(1.0, 1.0),
    );
    let point = points[index];
    let dpr = view.viewport.z;
    let extent = 7.5 * dpr + 1.5;
    let offset = corners[vertex] * extent;
    let center = point.xy * (dpr * view.viewport.w) + view.origin_step.xy;
    let location = center + offset;
    let clip = location / view.viewport.xy * vec2f(2.0, -2.0) + vec2f(-1.0, 1.0);
    return Marker(vec4f(clip, 0.0, 1.0), offset, point.z, point.w);
}

@fragment
fn ghost_pixel(marker: Marker) -> @location(0) vec4f {
    let dpr = view.viewport.z;
    let dist = length(marker.radial);
    let ring_r = 5.2 * dpr;
    let half_w = 1.15 * dpr;
    let ring = clamp(0.5 + half_w - abs(dist - ring_r), 0.0, 1.0);
    let core = clamp(0.5 + 1.8 * dpr - dist, 0.0, 1.0);
    if marker.selected > 2.5 {
        let color = select(
            vec3f(0.396, 0.400, 0.467),
            select(vec3f(0.463, 0.384, 0.494), vec3f(0.667, 0.349, 0.114), marker.selected > 4.5),
            marker.selected > 3.5,
        );
        let diamond = abs(marker.radial.x) + abs(marker.radial.y);
        let saved_outline = clamp(0.5 + half_w - abs(diamond - ring_r), 0.0, 1.0);
        if marker.selected > 4.5 {
            let box = max(abs(marker.radial.x), abs(marker.radial.y));
            let edge = clamp(0.5 + half_w - abs(box - ring_r), 0.0, 1.0);
            let tick = select(
                0.0,
                clamp(0.5 + half_w - abs(marker.radial.x), 0.0, 1.0),
                marker.radial.y >= -ring_r && marker.radial.y <= 0.0,
            );
            return ink(vec4f(target_color(color), marker.role), max(edge, tick));
        }
        let outline = select(ring, saved_outline, marker.selected < 3.5);
        return ink(vec4f(target_color(color), marker.role), outline);
    }
    let base_rgb = select(
        vec3f(0.22, 0.90, 1.00),
        select(vec3f(1.00, 0.68, 0.16), vec3f(1.00, 0.30, 0.38), marker.selected > 1.5),
        marker.selected > 0.5,
    );
    let alpha = clamp(marker.role, 0.15, 1.0);
    return ink(vec4f(target_color(base_rgb), alpha), max(ring, core * 0.65));
}

struct RibbonFrag {
    @builtin(position) position: vec4f,
    @location(0) uv: vec2f,
    @location(1) @interpolate(flat) rgba: vec4f,
    @location(2) @interpolate(flat) seg_len: f32,
};

@vertex
fn ribbon_vertex(@builtin(vertex_index) vertex: u32, @builtin(instance_index) index: u32) -> RibbonFrag {
    let seg = ribbons[index];
    let dpr = view.viewport.z;
    let scale = dpr * view.viewport.w;
    let p0 = seg.endpoints.xy * scale + view.origin_step.xy;
    let p1 = seg.endpoints.zw * scale + view.origin_step.xy;
    let delta = p1 - p0;
    let seg_len = max(0.001, length(delta));
    let dir = delta / seg_len;
    let norm = vec2f(-dir.y, dir.x);
    let half_w = 2.2 * dpr;
    let along = array<f32, 6>(0.0, 1.0, 0.0, 0.0, 1.0, 1.0)[vertex];
    let side = array<f32, 6>(-1.0, -1.0, 1.0, 1.0, -1.0, 1.0)[vertex];
    let pos = mix(p0, p1, along) + norm * (side * (half_w + 1.0));
    let clip = pos / view.viewport.xy * vec2f(2.0, -2.0) + vec2f(-1.0, 1.0);
    return RibbonFrag(vec4f(clip, 0.0, 1.0), vec2f(along, side * (half_w + 1.0)), seg.rgba, seg_len);
}

@fragment
fn ribbon_pixel(frag: RibbonFrag) -> @location(0) vec4f {
    let dpr = view.viewport.z;
    let dist = abs(frag.uv.y);
    let cov = clamp(0.5 + 1.6 * dpr - dist, 0.0, 1.0);
    let pulse = 0.72 + 0.28 * sin(frag.uv.x * frag.seg_len * 0.08 - view.output_flags.y * 6.0);
    return ink(vec4f(target_color(frag.rgba.rgb), frag.rgba.a * pulse), cov);
}

@vertex
fn crosshair_vertex(@builtin(vertex_index) index: u32) -> @builtin(position) vec4f {
    let triangle = array<vec2f, 3>(vec2f(-1.0, -1.0), vec2f(3.0, -1.0), vec2f(-1.0, 3.0));
    return vec4f(triangle[index], 0.0, 1.0);
}

@fragment
fn crosshair_pixel(@builtin(position) location: vec4f) -> @location(0) vec4f {
    if view.crosshair_xy.z < 0.5 {
        return vec4f(0.0);
    }
    let dpr = view.viewport.z;
    let cx = floor(view.crosshair_xy.x) + 0.5;
    let cy = floor(view.crosshair_xy.y) + 0.5;
    let gap = view.crosshair_xy.w;
    let dx = abs(location.x - cx);
    let dy = abs(location.y - cy);
    let on_box = (dx <= gap + 0.6 * dpr && dy <= gap + 0.6 * dpr)
        && (abs(dx - gap) <= 0.6 * dpr || abs(dy - gap) <= 0.6 * dpr);
    let on_v = dx <= 0.6 * dpr && dy >= gap;
    let on_h = dy <= 0.6 * dpr && dx >= gap;
    if on_v || on_h || on_box {
        return ink(vec4f(target_color(view.crosshair_core.rgb), view.crosshair_core.a), 1.0);
    }
    let halo_v = dx <= 1.6 * dpr && dy >= gap;
    let halo_h = dy <= 1.6 * dpr && dx >= gap;
    if halo_v || halo_h {
        return ink(vec4f(target_color(view.crosshair_halo.rgb), view.crosshair_halo.a), 1.0);
    }
    return vec4f(0.0);
}
