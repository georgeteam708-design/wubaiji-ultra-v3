extends SceneTree
## Run with --headless --path game --script <absolute path to this file>.
const Spatial := preload("res://topview/spatial.gd")
const ProjectedSelection := preload("res://topview/projection.gd")

var checks := 0
var failures := 0
var index := Spatial.new()


class Stage extends Node:
    var data: Dictionary
    var lamps: Node = self
    var basin: Node = self
    var _hoist: Node


func _initialize() -> void:
    _edges()
    _random_queries()
    _large_grid()
    _projection()
    for path in OS.get_cmdline_user_args():
        _stage_snapshot(path)
    print("TOPVIEW_SPATIAL checks=", checks, " failures=", failures)
    quit(1 if failures else 0)


func check(ok: bool, label: String) -> void:
    checks += 1
    if not ok:
        failures += 1
        push_error(label)


func _edges() -> void:
    check(index.nearest(Vector2.ZERO, 10) == -1, "fresh index before first bind")
    var points := PackedVector2Array([
        Vector2(-4, 3), Vector2(0, 3), Vector2(-4, 3), Vector2(8, 3),
        Vector2(-4, 3), Vector2(10, -5), Vector2.INF,
    ])
    index.build(points, PackedInt32Array([3, 0, 1, 2, 4, 0, -1, 6, 9]))
    check(index.bounds == Rect2(-4, 3, 12, 0), "only visible finite devices define bounds")
    check(index.query(index.bounds).size() == 5, "invalid and repeated ids excluded")
    check(index.query(Rect2(8, 3, -12, 0)).size() == 5, "reversed zero-height marquee")
    check(index.query(Rect2(-4, 3, 0, 0)).size() == 3, "point marquee includes all coincident ids")
    check(index.nearest(points[0], 0) == 0, "row zero and zero radius valid")
    check(index.nearest(points[0], 1, 0) == 2, "cycle overlapping nozzles")
    check(index.nearest(points[0], 1, 2) == 4, "cycle to final coincident device")
    check(index.nearest(points[0], 1, 4) == 0, "cycle wraps")
    check(index.nearest(Vector2(-2, 3), 2, 0) == 1, "equal distances include radius edge")
    check(index.nearest(Vector2(-2, 3), 1.99) == -1, "nearby outside radius")
    check(index.nearest(Vector2(8.9, 3.9), 1) == -1, "radial hit test excludes corners")
    check(index.nearest(points[5], 0.1) == -1, "filtered device never picked")
    check(index.nearest(points[1], -1) == -1, "invalid radius")
    index.build(points, PackedInt32Array([4]))
    check(index.bounds == Rect2(points[4], Vector2.ZERO), "single device bounds")
    check(index.nearest(points[0], 1, 0) == 4, "rebuild clears previous ties")
    index.build(points, PackedInt32Array([4, 0, 2]))
    check(index.nearest(points[0], 0, 2) == 4, "coincident-only index follows id order")
    check(index.nearest(points[0], 0, 4) == 0, "coincident-only index wraps")
    index.build(points, PackedInt32Array())
    check(index.bounds == Rect2() and index.query(Rect2(-100, -100, 200, 200)).is_empty(), "empty filter")
    check(index.nearest(points[0], 100) == -1, "empty index")
    points = PackedVector2Array([Vector2(-38.5, -200.1), Vector2(0.1, 1.2)])
    index.build(points, PackedInt32Array([0, 1]))
    check(index.query(index.bounds).size() == 2, "fractional bounds across the origin include the far corner")
    check(index.nearest(Vector2(0, 1.2), 0.1) == 1, "decimal radius at vector precision")
    points.clear()
    for i in 4096:
        points.append(Vector2(0, i))
    index.build(points, PackedInt32Array(range(points.size())))
    check(index.query(Rect2(0, 23, 0, 2600)).size() == 2601, "single-column partial view")
    check(index.query(Rect2(0, 4095, 0, -2047)).size() == 2048, "single-column bottom edge")
    check(index.query(Rect2(0, 0, 0, 100)).size() == 101, "single-column top edge")


func _random_queries() -> void:
    var rng := RandomNumberGenerator.new()
    rng.seed = 7821
    var points := PackedVector2Array()
    var ids := PackedInt32Array()
    for i in 4096:
        points.append(Vector2(rng.randi_range(-1000, 1000), rng.randi_range(-250, 250)))
        if i % 7:
            ids.append(i)
    index.build(points, ids)
    for i in 150:
        var a := Vector2(rng.randi_range(-1200, 1200), rng.randi_range(-360, 360))
        var b := points[rng.randi_range(0, points.size() - 1)]
        var rect := Rect2(a, b - a)
        var low := a.min(b)
        var high := a.max(b)
        var expected := PackedInt32Array()
        for id in ids:
            var p := points[id]
            if p.x >= low.x and p.x <= high.x and p.y >= low.y and p.y <= high.y:
                expected.append(id)
        var actual := index.query(rect)
        actual.sort()
        check(actual == expected, "exact marquee vs brute force %s" % rect)
        var sampled := index.sample(rect, 29)
        check(sampled.size() == mini(29, expected.size()), "bounded display count")
        var seen := {}
        for id in sampled:
            if expected.has(id):
                seen[id] = true
        check(seen.size() == sampled.size(), "sample contains unique in-window devices")


func _large_grid() -> void:
    var points := PackedVector2Array()
    var ids := PackedInt32Array()
    for y in 256:
        for x in 512:
            ids.append(points.size())
            points.append(Vector2(x - 256, y - 128))
    var start := Time.get_ticks_usec()
    index.build(points, ids)
    var built := Time.get_ticks_usec()
    var count := 0
    for i in 1000:
        count += index.query(Rect2(i % 128, i % 64, 10, 10)).size()
    var queried := Time.get_ticks_usec()
    check(count == 121000, "large-grid exact local queries")
    var samples := index.sample(index.bounds)
    check(samples.size() == 4096 and samples == index.sample(index.bounds), "stable global display budget")
    check(index.sample(index.bounds, 0).is_empty(), "zero budget")
    check(index.query(index.bounds).size() == points.size(), "display sample never affects selection")
    var window := Rect2(-185, -90, 300, 180)
    var before_pan := {}
    for id in index.sample(window):
        before_pan[id] = true
    var retained := 0
    for id in index.sample(Rect2(window.position + Vector2.RIGHT, window.size)):
        if before_pan.has(id):
            retained += 1
    check(retained > samples.size() / 2, "one-column pan retains most device markers")
    var timings := PackedInt64Array()
    for i in 100:
        window.position.x += 0.5
        var before := Time.get_ticks_usec()
        samples = index.sample(window)
        timings.append(Time.get_ticks_usec() - before)
    timings.sort()
    print("TOPVIEW_SPATIAL rows=", points.size(), " build_us=", built - start, " box_avg_us=", (queried - built) / 1000.0,
        " sample_p50_us=", timings[49], " sample_p95_us=", timings[94], " retained=", retained)


func _projection() -> void:
    var plan := preload("res://topview/plan.gd").new()
    var probe := preload("res://probe/device_index.gd").new()
    var ids := PackedInt32Array()
    for i in ProjectedSelection.BUDGET * 2:
        probe.rows.append({"kind": "lift" if i == 1 else "jet", "source": {}, "origin": Vector3(i, 1, 0)})
        ids.append(i)
    plan.bind(probe)
    plan.select_ids(ids)
    var overlay := ProjectedSelection.new()
    overlay.setup(plan)
    overlay.camera = Camera3D.new()
    overlay.show()
    overlay.sync(1)
    check(overlay._moving, "off-stride primary lift requests a redraw when playback advances")
    check(overlay._ids.size() == ProjectedSelection.BUDGET, "primary uses one of the 640 projection slots")
    check(overlay._ids[0] == 1 and overlay._ids.count(1) == 1, "primary appears once")
    overlay.sync(0)
    check(not overlay._moving, "off-screen sample no longer refreshes for an omitted lift")
    check(overlay._ids.has(ids[-1]) and plan.selected == ids, "sampling spans the selection without reordering it")
    for n in [0, 1, 2, ProjectedSelection.BUDGET, ProjectedSelection.BUDGET + 1]:
        plan.select_ids(ids.slice(0, n))
        overlay.sync(n - 1)
        check(overlay._ids.size() == mini(n, ProjectedSelection.BUDGET), "projection count for %d devices" % n)
    overlay.hide()
    overlay.sync(1)
    check(overlay._ids.is_empty() and not overlay._moving, "hidden projection has no motion work")
    overlay.camera.free()
    overlay.free()


## Optional absolute snapshot paths after --. Only the existing rig and
## device index are used, without instantiating the player or starting playback.
func _stage_snapshot(path: String) -> void:
    var data = JSON.parse_string(FileAccess.get_file_as_string(path))
    if not data is Dictionary or not data.has("fixtures"):
        check(false, "stage snapshot required")
        return
    var stage := Stage.new()
    var rig := preload("res://rig/waterline.gd").resolve(data, "res://content")
    stage.data = data
    stage.data.fixtures = rig.fixtures
    stage.data.devices = rig.devices
    var probe := preload("res://probe/device_index.gd").new()
    probe.setup(stage)
    var points := PackedVector2Array()
    var ids := PackedInt32Array()
    for row in probe.rows:
        ids.append(points.size())
        points.append(Vector2(row.origin.x, row.origin.z))
    var start := Time.get_ticks_usec()
    index.build(points, ids)
    var elapsed := Time.get_ticks_usec() - start
    var all := index.query(index.bounds)
    all.sort()
    check(not ids.is_empty() and all == ids, "real probe ids round-trip")
    var found := 0
    for id in ids:
        if index.query(Rect2(points[id], Vector2.ZERO)).has(id):
            found += 1
    check(found == ids.size(), "every visible rig anchor remains selectable")
    print("TOPVIEW_SNAPSHOT rows=", ids.size(), " found=", found, " build_us=", elapsed)
    stage.free()
