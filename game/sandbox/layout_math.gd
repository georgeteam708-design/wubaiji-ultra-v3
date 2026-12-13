extends RefCounted
## Absolute XZ coordinates in metres. A pose stores Godot Y rotation in its middle field.

const _FLATNESS := 0.001
const _MAX_STEPS := 192


class PathSample:
    var line := PackedVector2Array()
    var poses: Array[Vector3] = []
    var length := 0.0


static func circle(center: Vector2, radius: float, count: int, start_degrees: float) -> Array[Vector3]:
    var poses: Array[Vector3] = []
    if count < 3 or radius <= 0.0 or not center.is_finite() or not is_finite(radius) or not is_finite(start_degrees):
        return poses
    # Same winding as world_layout._ring: the picked radial bearing increases from +X to +Z.
    var start := deg_to_rad(wrapf(start_degrees, 0.0, 360.0))
    for i in count:
        var angle := start + TAU * i / count
        var p := center + Vector2(cos(angle), sin(angle)) * radius
        poses.append(Vector3(p.x, wrapf(-90.0 - rad_to_deg(angle), 0.0, 360.0), p.y))
    return poses


static func _handle(knots: PackedVector2Array, i: int) -> Vector2:
    if i == 0:
        return (knots[1] - knots[0]) / 3.0
    if i == knots.size() - 1:
        return (knots[i] - knots[i - 1]) / 3.0
    var incoming := knots[i] - knots[i - 1]
    var outgoing := knots[i + 1] - knots[i]
    # The shared tangent bisects the turn. Both handles project into the first
    # third of their own chord, so even very unequal spans cannot loop back.
    return (incoming.normalized() + outgoing.normalized()) * (minf(incoming.length(), outgoing.length()) / 6.0)


static func _sample(points: PackedVector2Array, smooth: bool, directions: PackedVector2Array) -> PackedVector2Array:
    var knots := PackedVector2Array()
    for p in points:
        if not p.is_finite():
            return PackedVector2Array()
        if knots.is_empty() or knots[-1] != p:
            knots.append(p)
    if not smooth or knots.size() < 3:
        return knots
    var line := PackedVector2Array([knots[0]])
    var first := _handle(knots, 0)
    directions.append(first.normalized())
    for i in range(1, knots.size()):
        var start := knots[i - 1]
        var delta := knots[i] - start
        var last := _handle(knots, i)
        var second := delta - last
        # Bound linear interpolation error by max |B''| / (8 * steps²).
        # Compute locally so distant world origins do not distort short spans.
        var bend := maxf((second - 2.0 * first).length(), (first - second + last).length())
        var steps := clampi(ceili(sqrt(0.75 * bend / _FLATNESS)), 8, _MAX_STEPS)
        for j in range(1, steps):
            var t := float(j) / steps
            var p := start + Vector2.ZERO.bezier_interpolate(first, second, delta, t)
            if p != line[-1] and p != knots[i]:
                line.append(p)
                directions.append(Vector2.ZERO.bezier_derivative(first, second, delta, t).normalized())
        line.append(knots[i])
        directions.append(last.normalized())
        first = last
    return line


static func curve(points: PackedVector2Array, smooth: bool) -> PackedVector2Array:
    return _sample(points, smooth, PackedVector2Array())


static func path_length(points: PackedVector2Array, smooth: bool) -> float:
    var line := curve(points, smooth)
    var distance := 0.0
    for i in range(1, line.size()):
        distance += line[i - 1].distance_to(line[i])
    return distance


static func path(points: PackedVector2Array, spacing: float, smooth: bool, limit: int = 512) -> Array[Vector3]:
    var poses: Array[Vector3] = []
    if limit <= 0 or spacing <= 0.0 or not is_finite(spacing):
        return poses
    var directions := PackedVector2Array()
    var line := _sample(points, smooth, directions)
    _walk(line, directions, spacing, limit, poses, false)
    return poses


## One tessellation for the guide, its full length and the capped device preview.
static func sample_path(points: PackedVector2Array, spacing: float, smooth: bool, limit: int = 512) -> PathSample:
    var sample := PathSample.new()
    var directions := PackedVector2Array()
    sample.line = _sample(points, smooth, directions)
    if spacing <= 0.0 or not is_finite(spacing):
        limit = 0
    sample.length = _walk(sample.line, directions, spacing, limit, sample.poses, true)
    return sample


static func _walk(line: PackedVector2Array, directions: PackedVector2Array, spacing: float,
        limit: int, poses: Array[Vector3], measure_full: bool) -> float:
    var distance := 0.0
    var epsilon := minf(0.00001, spacing * 0.000001)
    for i in range(1, line.size()):
        var a := line[i - 1]
        var b := line[i]
        var span := a.distance_to(b)
        var end := distance + span
        # Walk the arc-length table once. An exact interior corner uses its outgoing edge.
        while poses.size() < limit:
            var target := spacing * poses.size()
            if target > end + epsilon or (i < line.size() - 1 and target >= end - epsilon):
                break
            var t := clampf((target - distance) / span, 0.0, 1.0)
            var point := a.lerp(b, t)
            var tangent := b - a
            if not directions.is_empty():
                var direction := directions[i - 1].lerp(directions[i], t)
                if not direction.is_zero_approx():
                    tangent = direction
            var yaw := wrapf(-rad_to_deg(tangent.angle()), 0.0, 360.0)
            poses.append(Vector3(point.x, yaw, point.y))
        distance = end
        if not measure_full and poses.size() == limit:
            break
    return distance
