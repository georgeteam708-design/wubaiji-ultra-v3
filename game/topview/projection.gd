extends Control
## Project only the ordered selection in linked mode. The normal 3D view
## continues to own picking, camera motion, and the device inspector.
const Style := preload("res://hud/style.gd")
const Plan := preload("res://topview/plan.gd")
const BUDGET := 640

var camera: Camera3D
var plan: Plan
var _pose := Transform3D.IDENTITY
var _fov := -1.0
var _ids := PackedInt32Array()
var _moving := false


func setup(model: Plan) -> void:
    plan = model
    name = "ProjectedSelection"
    mouse_filter = MOUSE_FILTER_IGNORE
    clip_contents = true
    hide()


func sync(primary: int) -> void:
    _ids.clear()
    _moving = false
    if not visible or not camera:
        return
    if plan.rank.has(primary):
        _ids.append(primary)
    var stride := maxi(1, ceili(float(plan.selected.size()) / BUDGET))
    for i in range(0, plan.selected.size(), stride):
        var id := plan.selected[i]
        if id != primary:
            _ids.append(id)
        if plan.family(id) == "lift":
            _moving = true
    queue_redraw()


func update_view(advanced: bool) -> void:
    if not camera or _ids.is_empty():
        return
    if _pose != camera.global_transform or _fov != camera.fov or (advanced and _moving):
        _pose = camera.global_transform
        _fov = camera.fov
        queue_redraw()


func _draw() -> void:
    if not camera:
        return
    var origin := get_global_rect().position
    var area := Rect2(Vector2.ZERO, size).grow(-6)
    for id in _ids:
        var p := plan.points[id]
        var pending := id >= plan.base.size()
        var target := Vector3(p.x, 0.0 if pending else plan.heights[id], p.y)
        var point: Vector3 = target if pending else plan.index.position(id)
        if not pending and plan.base[id] != p and not camera.is_position_behind(target):
            var tip := camera.unproject_position(target) - origin
            if not camera.is_position_behind(point):
                draw_line(camera.unproject_position(point) - origin, tip, Color(Style.ORANGE, 0.72), 1.5, true)
            draw_rect(Rect2(tip - Vector2.ONE * 4, Vector2.ONE * 8), Style.ORANGE)
        if camera.is_position_behind(point):
            continue
        var pos := camera.unproject_position(point) - origin
        if area.has_point(pos):
            draw_circle(pos, 5, Color(Style.INK, 0.8), false, 4.0, true)
            draw_circle(pos, 5, Style.IVORY if pending else Style.ORANGE, false, 2.0, true)
            if _ids.size() <= 32:
                draw_string(get_theme_default_font(), pos + Vector2(9, 5), str(plan.rank[id]), 0, 56, 14, Style.IVORY)
