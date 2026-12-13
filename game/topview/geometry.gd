extends RefCounted
## TopView works in metres on (X, Z), with +Z down the drawing. The caller
## owns the ordered probe IDs and can restrict selection to a spatial query.

# Vector2 stores 32-bit coordinates. Keep decimal distances such as 1.2 m
# inclusive even after subtracting positions on opposite ends of the rig.
const _EPSILON_M := 0.00001


# Godot sorts vectors lexicographically in native code. The last component
# breaks ties, even for several fixtures at exactly the same world position.
static func _ranked(keys: Array[Vector3]) -> PackedInt32Array:
    keys.sort()
    var result := PackedInt32Array()
    result.resize(keys.size())
    for i in keys.size():
        result[i] = int(keys[i].z)
    return result


static func _phase(delta: Vector2, start: float, clockwise: bool) -> float:
    var radians := atan2(delta.y, delta.x) - start
    var phase := fposmod(radians if clockwise else -radians, TAU)
    # Avoid moving the start fixture to the end due to Vector2 precision.
    return 0.0 if TAU - phase < 0.000001 else phase


static func select(points: PackedVector2Array, ids: PackedInt32Array, tool: String,
        path: PackedVector2Array, half_width: float = 0.25, clockwise: bool = true,
        start_deg: float = -90.0, turns: float = 2.0) -> PackedInt32Array:
    var keys: Array[Vector3] = []
    if path.size() < 2 or (tool == "lasso" and path.size() < 3):
        return PackedInt32Array()
    var a := path[0]
    var b := path[-1]
    var edge := b - a
    var radius := edge.length()
    var width := maxf(half_width, 0.0) + _EPSILON_M
    var start := deg_to_rad(start_deg)
    var lo := a.min(b)
    var hi := a.max(b)
    for id in ids:
        var p := points[id]
        match tool:
            "box":
                if p.x >= lo.x and p.x <= hi.x and p.y >= lo.y and p.y <= hi.y:
                    keys.append(Vector3(roundf(p.y * 10.0), p.x, id))
            "lasso":
                if Geometry2D.is_point_in_polygon(p, path):
                    keys.append(Vector3(p.x, p.y, id))
            "line":
                var t := clampf((p - a).dot(edge) / edge.length_squared(), 0.0, 1.0) if radius > 0.0 else 0.0
                var d2 := p.distance_squared_to(a + edge * t)
                if d2 <= width * width:
                    keys.append(Vector3(t, d2, id))
            "ring":
                var distance := p.distance_to(a)
                if absf(distance - radius) <= width:
                    keys.append(Vector3(_phase(p - a, start, clockwise), distance, id))
            "spiral":
                var distance := p.distance_to(a)
                if distance <= radius + _EPSILON_M:
                    var angle := _phase(p - a, 0.0, clockwise)
                    var k := distance / maxf(radius, 0.01) * maxf(turns, 0.25)
                    keys.append(Vector3(k + angle / TAU * 0.25, 0.0, id))
    return _ranked(keys)


static func order(points: PackedVector2Array, ids: PackedInt32Array, mode: String,
        start_deg: float = -90.0) -> PackedInt32Array:
    if mode == "reverse" or ids.size() < 2:
        var copy := ids.duplicate()
        copy.reverse()
        return copy
    var center := Vector2.ZERO
    if mode == "cw" or mode == "ccw":
        # Accumulate in 64-bit so the average of a large, symmetric rig
        # stays at its center even for a stage far from the origin.
        var x := 0.0
        var z := 0.0
        for id in ids:
            x += points[id].x
            z += points[id].y
        center = Vector2(x / ids.size(), z / ids.size())
    var keys: Array[Vector3] = []
    for id in ids:
        var p := points[id]
        match mode:
            "cw", "ccw":
                var phase := _phase(p - center, deg_to_rad(start_deg), mode == "cw")
                keys.append(Vector3(phase, p.distance_squared_to(center), id))
            "rows":
                keys.append(Vector3(roundf(p.y * 10.0), p.x, id))
            "x":
                keys.append(Vector3(p.x, p.y, id))
            "z":
                keys.append(Vector3(p.y, p.x, id))
            _:
                return ids.duplicate()
    return _ranked(keys)


static func wing(index: int, total: int, wings: int) -> int:
    var mirrored := mini(index, total - index - 1)
    if mirrored <= 0 or wings <= 1:
        return 0
    return floori(mirrored * ceilf(wings * 0.5) / ceilf(total * 0.5))


# Flood each connected component over neighbouring cells. Claim each point
# once, removing it from the bucket in O(1), including coincident fixtures.
static func groups(points: PackedVector2Array, ids: PackedInt32Array,
        gap: float = 1.2) -> Array[PackedInt32Array]:
    var result: Array[PackedInt32Array] = []
    var buckets := {}
    var size := maxf(0.01, gap) + _EPSILON_M
    var radius2 := size * size
    for id in ids:
        var cell := Vector2i((points[id] / size).floor())
        if not buckets.has(cell):
            buckets[cell] = []
        buckets[cell].append(id)
    var expanded := {}
    for seed in ids:
        if expanded.has(points[seed]):
            continue
        var cluster := PackedInt32Array()
        var cursor := 0
        var current := seed
        while true:
            var position := points[current]
            expanded[position] = true
            var cell := Vector2i((position / size).floor())
            for y in range(cell.y - 1, cell.y + 2):
                for x in range(cell.x - 1, cell.x + 2):
                    var key := Vector2i(x, y)
                    if not buckets.has(key):
                        continue
                    var bucket: Array = buckets[key]
                    for i in range(bucket.size() - 1, -1, -1):
                        var candidate: int = bucket[i]
                        if position.distance_squared_to(points[candidate]) <= radius2:
                            cluster.append(candidate)
                            bucket[i] = bucket.back()
                            bucket.pop_back()
                    if bucket.is_empty():
                        buckets.erase(key)
            # Stacked devices keep all their IDs but need only one
            # neighbourhood query at their shared position.
            while cursor < cluster.size() and expanded.has(points[cluster[cursor]]):
                cursor += 1
            if cursor >= cluster.size():
                break
            current = cluster[cursor]
            cursor += 1
        result.append(order(points, cluster, "x"))
    return result


# One monotonic walk over the cumulative lengths for open polylines and
# closed polygons. A repeated knot contributes no length and no extra pose.
static func _resample(path: PackedVector2Array, count: int, closed: bool) -> PackedVector2Array:
    var length := 0.0
    for i in range(1, path.size()):
        length += path[i - 1].distance_to(path[i])
    var result := PackedVector2Array()
    result.resize(count)
    if length == 0.0:
        result.fill(path[0])
        return result
    var spacing := length / (count if closed else maxi(1, count - 1))
    var previous := 0.0
    var index := 0
    for i in range(1, path.size()):
        var span := path[i - 1].distance_to(path[i])
        if span == 0.0:
            continue
        var end := previous + span
        while index < count and spacing * index <= end:
            result[index] = path[i - 1].lerp(path[i], (spacing * index - previous) / span)
            index += 1
        previous = end
    if not closed and count > 1:
        result[-1] = path[-1]
    return result


## For radial layouts use a center and a point on the rim. All other
## shapes use the path's endpoints, except polyline which uses every knot.
static func layout(shape: String, path: PackedVector2Array, count: int, rows: int = 2,
        sweep_deg: float = 180.0, sides: int = 5) -> PackedVector2Array:
    var result := PackedVector2Array()
    if path.size() < 2 or count < 1:
        return result
    var a := path[0]
    var b := path[-1]
    match shape:
        "line":
            for i in count:
                result.append(a.lerp(b, float(i) / (count - 1) if count > 1 else 0.5))
        "grid":
            rows = clampi(rows, 1, count)
            var cols := ceili(float(count) / rows)
            for row in rows:
                # Fill from the left, reserving one device for every remaining row.
                var available := count - result.size() - (rows - row - 1)
                var v := float(row) / (rows - 1) if rows > 1 else 0.5
                var z := lerpf(a.y, b.y, v)
                for col in mini(cols, available):
                    var u := float(col) / (cols - 1) if cols > 1 else 0.5
                    result.append(Vector2(lerpf(a.x, b.x, u), z))
        "circle", "arc":
            var sweep := TAU if shape == "circle" else deg_to_rad(sweep_deg)
            var closed := shape == "circle" or absf(sweep_deg) >= 359.5
            var step := sweep / (count if closed else maxi(1, count - 1))
            for i in count:
                result.append(a + (b - a).rotated(i * step))
        "polygon":
            var corners := layout("circle", path, maxi(3, sides))
            corners.append(corners[0])
            return _resample(corners, count, true)
        "polyline":
            return _resample(path, count, false)
    return result


static func _distribute(poses: PackedVector2Array, axis: int, bounds: Rect2) -> void:
    if poses.size() < 3:
        return
    var keys: Array[Vector3] = []
    for i in poses.size():
        # Break ties by input order, as for the stable Qt distribution.
        keys.append(Vector3(poses[i][axis], 0.0, i))
    var sorted := _ranked(keys)
    for i in range(1, poses.size() - 1):
        var t := float(i) / (poses.size() - 1)
        poses[sorted[i]][axis] = lerpf(bounds.position[axis], bounds.end[axis], t)


static func _arrange(mode: String, poses: PackedVector2Array, bounds: Rect2,
        value: float) -> PackedVector2Array:
    var count := poses.size()
    var center := bounds.get_center()
    var radius := maxf(0.5, maxf(bounds.size.x, bounds.size.y) * 0.5)
    if mode == "line":
        var path := PackedVector2Array([poses[0], poses[-1]])
        if path[0] == path[-1]:
            path = PackedVector2Array([center + Vector2.LEFT * radius, center + Vector2.RIGHT * radius])
        return layout(mode, path, count)
    if mode == "grid":
        var rows := roundi(value) if value > 0.0 else roundi(sqrt(count))
        var half := bounds.size * 0.5
        if half.x == 0.0:
            half.x = radius
        if half.y == 0.0:
            half.y = radius
        return layout(mode, PackedVector2Array([center - half, center + half]), count, rows)
    var start := Vector2.LEFT if mode == "arc" else Vector2.UP
    var rim := PackedVector2Array([center, center + start * radius])
    var sweep := value if mode == "arc" and value != 0.0 else 180.0
    var sides := roundi(value) if mode == "polygon" and value >= 3.0 else 5
    return layout(mode, rim, count, 2, sweep, sides)


## Return only the selected positions, in the exact order of ids. The
## input array is never changed, including during a live drag preview.
static func edit(points: PackedVector2Array, ids: PackedInt32Array, mode: String,
        value: float = 0.0) -> PackedVector2Array:
    var poses := PackedVector2Array()
    if ids.is_empty():
        return poses
    var bounds := Rect2(points[ids[0]], Vector2.ZERO)
    for id in ids:
        poses.append(points[id])
        bounds = bounds.expand(points[id])
    if poses.size() == 1:
        return poses
    var center := bounds.get_center()
    match mode:
        "grid", "line", "circle", "arc", "polygon":
            return _arrange(mode, poses, bounds, value)
        "distribute_x", "distribute_z":
            _distribute(poses, 0 if mode == "distribute_x" else 1, bounds)
        "rotate":
            var rotation := deg_to_rad(value)
            for i in poses.size():
                poses[i] = center + (poses[i] - center).rotated(rotation)
        "mirror_x", "mirror_z":
            var axis := 0 if mode == "mirror_x" else 1
            for i in poses.size():
                poses[i][axis] = center[axis] * 2.0 - poses[i][axis]
        "left", "right", "top", "bottom", "center_x", "center_z":
            var targets := {
                "left": bounds.position.x, "right": bounds.end.x, "center_x": center.x,
                "top": bounds.position.y, "bottom": bounds.end.y, "center_z": center.y,
            }
            var axis := 0 if mode in ["left", "right", "center_x"] else 1
            for i in poses.size():
                poses[i][axis] = targets[mode]
    return poses
