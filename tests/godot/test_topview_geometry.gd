extends SceneTree
## godot --headless --path game --script "$PWD/tests/godot/test_topview_geometry.gd"
const Geo := preload("res://topview/geometry.gd")

var _checks := 0
var _failures := 0


func _check(ok: bool, message: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(message)


func _initialize() -> void:
    _selection()
    _edits()
    _layouts()
    _clusters()
    _large_rig()
    print("TopView geometry checks=", _checks, " failures=", _failures)
    quit(int(_failures > 0))


func _selection() -> void:
    var points := PackedVector2Array([Vector2.UP, Vector2.RIGHT, Vector2.DOWN, Vector2.LEFT,
        Vector2.ZERO, Vector2(0, -1.125), Vector2(0, -1.5), Vector2.UP])
    var ids := PackedInt32Array([3, 1, 2, 0, 5, 4, 6, 7])
    var radius := PackedVector2Array([Vector2.ZERO, Vector2.RIGHT])
    var ring := Geo.select(points, ids, "ring", radius, 0.125)
    _check(ring == PackedInt32Array([0, 7, 5, 1, 2, 3]), "ring start, distance and ID ties")
    _check(Geo.select(points, ids, "ring", radius, 0.125, false, 0.0)
        == PackedInt32Array([1, 0, 7, 5, 3, 2]), "counter-clockwise from right")
    var four := ids.slice(0, 4)
    _check(Geo.order(points, four, "cw") == PackedInt32Array([0, 1, 2, 3]), "ring centroid")
    _check(Geo.order(points, four, "ccw") == PackedInt32Array([0, 3, 2, 1]), "reverse winding")
    _check(Geo.order(points, four, "reverse") == PackedInt32Array([0, 2, 1, 3])
        and four[0] == 3, "reverse keeps input order intact")
    _check(Geo.select(points, ids, "spiral", radius) == PackedInt32Array([4, 1, 2, 3, 0, 7]),
        "spiral outward and clockwise from positive X")
    var line := PackedVector2Array([Vector2.RIGHT, Vector2.LEFT])
    _check(Geo.select(points, ids, "line", line) == PackedInt32Array([1, 4, 3]), "right-to-left line")
    _check(Geo.select(points, ids, "line", PackedVector2Array([Vector2.ZERO, Vector2.ZERO]))
        == PackedInt32Array([4]), "zero-length line")
    var box := PackedVector2Array([Vector2.ONE, -Vector2.ONE])
    _check(Geo.select(points, ids, "box", box) == PackedInt32Array([0, 7, 3, 4, 1, 2]),
        "reversed box, inclusive edges, rows in X order")
    _check(Geo.select(points, four, "lasso", line).is_empty(), "incomplete lasso")
    var lasso := PackedVector2Array([Vector2(-0.1, -1.5), Vector2(1.5, 0), Vector2(-0.1, 0.1)])
    _check(Geo.select(points, four, "lasso", lasso) == PackedInt32Array([0, 1]), "lasso respects mask")
    _check(Geo.select(points, four, "lasso", PackedVector2Array([Vector2.UP, Vector2.RIGHT, Vector2.ZERO]))
        == PackedInt32Array([0, 1]), "lasso includes boundary")
    _check(Geo.wing(0, 8, 4) == Geo.wing(7, 8, 4) and Geo.wing(2, 8, 4) == 1,
        "symmetric wing bands")


func _edits() -> void:
    var points := PackedVector2Array([Vector2(-4, -1), Vector2(90, 90), Vector2(0, 3), Vector2(2, 0)])
    var copy := points.duplicate()
    var ids := PackedInt32Array([3, 0, 2])
    _check(Geo.edit(points, ids, "mirror_x") == PackedVector2Array([
        Vector2(-4, 0), Vector2(2, -1), Vector2(-2, 3)]), "mirror X around selection in order")
    _check(Geo.edit(points, ids, "mirror_z") == PackedVector2Array([
        Vector2(2, 2), Vector2(-4, 3), Vector2(0, -1)]), "mirror Z")
    _check(Geo.edit(points, ids, "rotate", 90.0)[0].is_equal_approx(Vector2(0, 4)), "rotate around bounds")
    _check(Geo.edit(points, ids, "distribute_x") == PackedVector2Array([
        Vector2(2, 0), Vector2(-4, -1), Vector2(-1, 3)]), "distribute X, preserve unrelated axis")
    _check(Geo.edit(points, ids, "distribute_z")[0] == Vector2(2, 1), "distribute Z")
    _check(Geo.edit(points, ids, "left")[0] == Vector2(-4, 0), "align left")
    _check(Geo.edit(points, ids, "right")[1] == Vector2(2, -1), "align right")
    _check(Geo.edit(points, ids, "top")[2] == Vector2(0, -1), "align top")
    _check(Geo.edit(points, ids, "bottom")[0] == Vector2(2, 3), "align bottom")
    _check(Geo.edit(points, ids, "center_x")[0] == Vector2(-1, 0), "center X")
    _check(Geo.edit(points, ids, "center_z")[2] == Vector2(0, 1), "center Z")
    _check(Geo.edit(points, PackedInt32Array(), "mirror_z").is_empty(), "empty selection")
    _check(Geo.edit(points, ids, "grid", 2.0) == PackedVector2Array([
        Vector2(-4, -1), Vector2(2, -1), Vector2(-4, 3)]), "grid follows selection")
    _check(points == copy, "preview edits never mutate the rig")


func _layouts() -> void:
    var knots := PackedVector2Array([Vector2.ZERO, Vector2.RIGHT, Vector2.RIGHT, Vector2(1, 3)])
    var corners := PackedVector2Array([knots[0], knots[-1]])
    _check(Geo.layout("line", corners, 1)[0] == Vector2(0.5, 1.5), "one fixture at midpoint")
    _check(Geo.layout("grid", corners, 2, 2) == PackedVector2Array([Vector2(0.5, 0), Vector2(0.5, 3)]),
        "single column centered")
    _check(Geo.layout("grid", corners, 5, 4) == PackedVector2Array([Vector2.ZERO, Vector2.RIGHT,
        Vector2.DOWN, Vector2(0, 2), Vector2(0, 3)]), "five devices reach all four rows and both extents")
    _check(Geo.layout("grid", corners, 7, 3) == PackedVector2Array([Vector2.ZERO, Vector2(0.5, 0),
        Vector2.RIGHT, Vector2(0, 1.5), Vector2(0.5, 1.5), Vector2(1, 1.5), Vector2(0, 3)]),
        "existing complete rows and left-aligned short final row")
    _check(Geo.layout("grid", corners, 3, 1) == PackedVector2Array([Vector2(0, 1.5),
        Vector2(0.5, 1.5), Vector2(1, 1.5)]), "single row centered")
    _check(Geo.layout("polyline", knots, 5) == PackedVector2Array([Vector2.ZERO, Vector2.RIGHT,
        Vector2.ONE, Vector2(1, 2), Vector2(1, 3)]), "arclength with repeated interior vertex")
    _check(Geo.layout("polyline", knots.slice(1, 3), 2) == knots.slice(1, 3), "coincident path")
    var rim := PackedVector2Array([Vector2.ZERO, Vector2.UP])
    var square := Geo.layout("polygon", rim, 8, 2, 180.0, 4)
    _check(square.size() == 8 and square[7].is_equal_approx(Vector2(-0.5, -0.5)),
        "polygon closes without a repeated first pose")
    var circle := Geo.layout("circle", rim, 4)
    _check(circle[0] == Vector2.UP and circle[-1].is_equal_approx(Vector2.LEFT), "full circle")
    var arc := Geo.layout("arc", rim, 3, 2, -180.0)
    _check(arc[1].is_equal_approx(Vector2.LEFT) and arc[-1].is_equal_approx(Vector2.DOWN), "signed arc")
    _check(Geo.layout("line", rim, 0).is_empty(), "no hidden points")


func _clusters() -> void:
    var points := PackedVector2Array([Vector2.ZERO, Vector2(1.2, 0), Vector2(2.4, 0),
        Vector2(0, -4), Vector2(0, -4), Vector2(0, -5.3)])
    var groups := Geo.groups(points, PackedInt32Array([3, 0, 2, 4, 1, 5]))
    _check(groups.size() == 3 and groups[0] == PackedInt32Array([3, 4])
        and groups[1] == PackedInt32Array([0, 1, 2]) and groups[2] == PackedInt32Array([5]),
        "transitive metric clusters with overlap and inclusive 1.2 m threshold")
    _check(Geo.groups(points, PackedInt32Array([0, 2])).size() == 2, "filtered bridge excluded")
    points[1] = Vector2(1.2001, 0)
    _check(Geo.groups(points, PackedInt32Array([0, 1])).size() == 2, "0.1 mm gap beyond threshold")


func _large_rig() -> void:
    var points := PackedVector2Array()
    var ids := PackedInt32Array()
    for z in 100:
        for x in 200:
            ids.append(points.size())
            points.append(Vector2((x - 100) * 0.25, z - 50))
    var start := Time.get_ticks_usec()
    var box := PackedVector2Array([Vector2(-25, -50), Vector2(25, 50)])
    var selected := Geo.select(points, ids, "box", box)
    var after_box := Time.get_ticks_usec()
    var clusters := Geo.groups(points, ids, 0.25)
    var after_groups := Time.get_ticks_usec()
    _check(selected == ids, "20k row order")
    _check(clusters.size() == 100 and clusters[0] == ids.slice(0, 200)
        and clusters[-1] == ids.slice(-200), "20k group count and endpoints")
    print("TopView 20000 points box_ms=", (after_box - start) / 1000.0,
        " groups_ms=", (after_groups - after_box) / 1000.0)
