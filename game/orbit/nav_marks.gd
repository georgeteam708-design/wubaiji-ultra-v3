extends RefCounted
## Small, resolution-independent marks for the star chart.

const IVORY := Color(1.0, 0.966, 0.91)
const ORANGE := Color(1.0, 0.45, 0.11)
const INK := Color(0.135, 0.078, 0.047)


static func brand(on: Control, with_divider := true) -> void:
    for i in 3:
        var p := Vector2(26 + i * 11, 46)
        var shape := PackedVector2Array([
            p, p + Vector2(12, -20), p + Vector2(18, -20), p + Vector2(6, 0)
        ])
        on.draw_colored_polygon(shape, ORANGE)
        shape.append(p)
        on.draw_polyline(shape, ORANGE, 1.0, true)
    if with_divider:
        on.draw_line(Vector2(74, 25), Vector2(74, 47), Color(IVORY, 0.6), 1.4, true)


static func sight(on: Control) -> void:
    var length := clampf(on.size.x * 0.075, 8.0, 15.0)
    var middle := on.size * 0.5
    for axis: Vector2 in [Vector2(-1, -1), Vector2(1, -1), Vector2(-1, 1), Vector2(1, 1)]:
        var p := middle + middle * axis
        var line := PackedVector2Array([p - Vector2(length * axis.x, 0), p, p - Vector2(0, length * axis.y)])
        on.draw_polyline(line, Color(INK, 0.44), 3.4, true)
        on.draw_polyline(line, ORANGE, 1.8, true)


static func arrow(on: Button) -> void:
    var tint := ORANGE if on.is_hovered() else IVORY
    var line := PackedVector2Array([Vector2(20, 13), Vector2(13, 20), Vector2(20, 27)])
    on.draw_polyline(line, tint, 2.0, true)
    on.draw_line(Vector2(13, 20), Vector2(31, 20), tint, 2.0, true)


static func import_map(on: Button) -> void:
    _import_icon(on, ORANGE if on.is_hovered() else IVORY)
    on.draw_line(Vector2(on.size.x + 5, 11), Vector2(on.size.x + 5, 29), Color(IVORY, 0.32))


static func _import_icon(on: Button, tint: Color) -> void:
    on.draw_line(Vector2(22, 10), Vector2(22, 22), tint, 2.0, true)
    on.draw_polyline(PackedVector2Array([
        Vector2(16, 17), Vector2(22, 23), Vector2(28, 17)
    ]), tint, 2.0, true)
    on.draw_polyline(PackedVector2Array([
        Vector2(13, 23), Vector2(13, 28), Vector2(31, 28), Vector2(31, 23)
    ]), tint, 2.0, true)


static func advance(on: Button) -> void:
    if on.text.is_empty():
        _import_icon(on, INK)
        return
    var p := Vector2(on.size.x - 16, on.size.y * 0.5)
    on.draw_polyline(PackedVector2Array([
        p + Vector2(-4, -5), p + Vector2(1, 0), p + Vector2(-4, 5)
    ]), INK, 1.8, true)
