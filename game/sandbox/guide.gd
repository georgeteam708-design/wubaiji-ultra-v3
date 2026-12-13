extends Control
## World-anchored placement guide for devices that are small at the stage camera's distance.
const Bar := preload("res://sandbox/bar.gd")
var _points := PackedVector2Array()


func _init() -> void:
    mouse_filter = MOUSE_FILTER_IGNORE
    set_anchors_and_offsets_preset(PRESET_FULL_RECT)


func follow(camera: Camera3D, first: Node3D, others: Array[Node3D]) -> void:
    var points := PackedVector2Array()
    for i in others.size() + 1:
        var anchor := first.global_position if not i else others[i-1].global_position
        if camera.is_position_behind(anchor):
            hide()
            return
        points.append(camera.unproject_position(anchor))
    show()
    if _points != points:
        _points = points
        queue_redraw()


func _draw() -> void:
    if _points.is_empty():
        return
    if _points.size() > 1:
        var path := Curve2D.new()
        for i in _points.size():
            var tangent := (_points[mini(i+1,_points.size()-1)] - _points[maxi(0,i-1)]) / 6
            path.add_point(_points[i], -tangent, tangent)
        var line := path.get_baked_points()
        if line.size() >= 2:
            draw_polyline(line, Color(Bar.INK,0.35), 8, true)
            draw_polyline(line, Color(Bar.ORANGE,0.82), 4, true)
            draw_polyline(line, Color(1,0.93,0.76), 1.8, true)
    for p in _points:
        draw_circle(p, 8, Color(Bar.INK,0.65), true, -1, true)
        draw_circle(p, 6.4, Bar.ORANGE, true, -1, true)
        draw_circle(p, 4.4, Color(1,0.95,0.80), true, -1, true)
        if _points.size() == 1:
            for i in 4:
                var start := PI * 0.5 * i
                draw_arc(p, 13, start+0.25, start+1.32, 12, Bar.ORANGE, 2.1, true)
