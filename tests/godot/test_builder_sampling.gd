extends SceneTree
## godot --headless --path game --script <absolute path to this file>
const Layout := preload("res://sandbox/layout_math.gd")
const LIMIT := 513
var _failed := 0
var _checks := 0


func _check(condition: bool, label: String) -> void:
    _checks += 1
    if not condition:
        _failed += 1
        push_error(label)


func _compare(points: PackedVector2Array, spacing: float, smooth: bool, limit: int) -> void:
    var original := points.duplicate()
    var sample := Layout.sample_path(points, spacing, smooth, limit)
    _check(sample.line == Layout.curve(points, smooth), "guide geometry")
    _check(sample.length == Layout.path_length(points, smooth), "full length")
    _check(sample.poses == Layout.path(points, spacing, smooth, limit), "position and yaw")
    _check(original == points, "control points left intact")


func _dual(points: PackedVector2Array) -> int:
    var start := Time.get_ticks_usec()
    var line := Layout.curve(points, true)
    var length := 0.0
    for i in range(1, line.size()):
        length += line[i - 1].distance_to(line[i])
    var poses := Layout.path(points, 0.5, true, LIMIT)
    var elapsed := Time.get_ticks_usec() - start
    _check(length > 256.0 and poses.size() == LIMIT, "dual sampling workload")
    return elapsed


func _single(points: PackedVector2Array) -> int:
    var start := Time.get_ticks_usec()
    var sample := Layout.sample_path(points, 0.5, true, LIMIT)
    var elapsed := Time.get_ticks_usec() - start
    _check(sample.length > 256.0 and sample.poses.size() == LIMIT, "combined sampling workload")
    return elapsed


func _benchmark(points: PackedVector2Array) -> void:
    var dual: Array[int] = []
    var single: Array[int] = []
    _dual(points)
    _single(points)
    for i in 15:
        if i % 2 == 0:
            dual.append(_dual(points))
            single.append(_single(points))
        else:
            single.append(_single(points))
            dual.append(_dual(points))
    dual.sort()
    single.sort()
    print("Smooth path, 128 controls, 513 poses, 15 pairs, median us dual=", dual[7],
        " combined=", single[7])


func _initialize() -> void:
    var corner := PackedVector2Array([Vector2.ZERO, Vector2(4, 0), Vector2(4, 0), Vector2(4, 4)])
    var sample := Layout.sample_path(corner, 2.0, false)
    _check(sample.length == 8.0 and sample.poses.size() == 5, "exact end and coincident controls")
    _check(sample.poses[2] == Vector3(4, 270, 0), "corner uses outgoing direction")
    var long_line := PackedVector2Array([Vector2.ZERO, Vector2(9000, 0), Vector2(9000, 3000)])
    var capped := Layout.sample_path(long_line, 0.5, false, LIMIT)
    _check(capped.length == 12000.0 and capped.poses.size() == LIMIT, "full length past overflow")
    _check(capped.poses[-1] == Vector3(256, 0, 0), "last overflow sentinel")
    for points in [PackedVector2Array(), PackedVector2Array([Vector2.ONE, Vector2.ONE]),
            PackedVector2Array([Vector2.ZERO, Vector2.INF]), corner, long_line]:
        for smooth in [false, true]:
            _compare(points, 0.75, smooth, LIMIT)
            _compare(points, 2.0, smooth, 1)
    for spacing in [0.0, -1.0, INF, NAN]:
        _compare(corner, spacing, true, LIMIT)
    _compare(corner, 1.0, true, 0)
    var many := PackedVector2Array()
    for i in 128:
        many.append(Vector2(i * 3.0, 5.0 * sin(i * 0.63)))
    _compare(many, 0.5, true, LIMIT)
    _compare(many, 2.5, true, LIMIT)
    _benchmark(many)
    print("Builder sampling checks=", _checks, " failures=", _failed)
    quit(1 if _failed else 0)
