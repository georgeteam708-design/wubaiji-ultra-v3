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
    var count := mini(BUDGET, plan.selected.size())
    var stride := float(plan.selected.size() - 1) / (count - 1) if count > 1 else 1.0
    # Replace the nearest sample with the primary. Switching focus leaves
    # the other samples stationary and never needs an extra marker.
    var reserved := -1
    if plan.rank.has(primary):
        reserved = roundi((plan.rank[primary] - 1) / stride)
        _ids.append(primary)
        _moving = plan.family(primary) == "lift"
    for slot in count:
        if slot == reserved:
            continue
        var id := plan.selected[roundi(slot * stride)]
        _ids.append(id)
        _moving = _moving or plan.family(id) == "lift"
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
    # The reserved slot draws last so a dense cluster cannot hide the pivot.
    for slot in range(_ids.size() - 1, -1, -1):
        var id := _ids[slot]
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
            var pivot := id == plan.primary and plan.selected.size() > 1
            if pivot:
                draw_circle(pos, 10, Style.INK, false, 4.0, true)
                draw_circle(pos, 10, Style.IVORY, false, 2.0, true)
            if pivot or _ids.size() <= 32:
                var at := pos + Vector2(15 if pivot else 9, 5)
                draw_string(get_theme_default_font(), at, str(plan.rank[id]), 0, 56, 14, Style.IVORY)
