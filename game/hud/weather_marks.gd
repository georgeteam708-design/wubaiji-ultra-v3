extends RefCounted
## Weather silhouettes in a 24 px square, drawn in the caller's current transform.


static func _line(target: Control, center: Vector2, ink: Color, coords: Array) -> void:
    var points := PackedVector2Array()
    for i in range(0, coords.size(), 2):
        points.append(center + Vector2(coords[i], coords[i + 1]))
    target.draw_polyline(points, ink, 1.8, true)


static func draw_icon(target: Control, index: int, center: Vector2, ink: Color) -> void:
    if index in [1, 3, 5]:
        target.draw_arc(center + Vector2(-6, -2), 4, PI / 2, PI * 1.5, 20, ink, 1.8, true)
        target.draw_arc(center + Vector2(-0.5, -5), 5.5, PI + 0.12, TAU, 26, ink, 1.8, true)
        target.draw_arc(center + Vector2(6.5, -1.5), 3.5, -1.98, PI / 2, 20, ink, 1.8, true)
        _line(target, center, ink, [-6, 2, -2 if index == 5 else 6.5, 2])
        if index == 5:
            _line(target, center, ink, [4, 2, 6.5, 2])
    match index:
        0:
            target.draw_arc(center, 5.4, 0, TAU, 32, ink, 1.8, true)
            for i in 8:
                var axis := Vector2.RIGHT.rotated(i * TAU / 8.0)
                target.draw_line(center + axis * 8, center + axis * 11, ink, 1.8, true)
        1:
            for x in [-5, 1, 7]:
                _line(target, center, ink, [x, 5, x - 2, 11 if x == 1 else 9])
        2:
            for i in 6:
                var ray := Vector2.UP.rotated(i * TAU / 6.0)
                var tip := center + ray * 6
                target.draw_line(center, center + ray * 11, ink, 1.7, true)
                for side in [-1, 1]:
                    target.draw_line(tip, tip + ray.rotated(side * 0.9) * 4.5, ink, 1.7, true)
        3:
            _line(target, center, ink, [-10, 6, 5, 6])
            _line(target, center, ink, [-5, 10, 10, 10])
        4:
            _line(target, center, ink, [-10, -3, 0, -3])
            target.draw_arc(center + Vector2(0, -6), 3, PI / 2, -PI, 24, ink, 1.8, true)
            _line(target, center, ink, [-7, 1, 8, 1])
            target.draw_arc(center + Vector2(8, -1.8), 2.8, PI / 2, -PI, 24, ink, 1.8, true)
            _line(target, center, ink, [-10, 5, 3, 5])
            target.draw_arc(center + Vector2(3, 7.7), 2.7, -PI / 2, PI, 24, ink, 1.8, true)
        5:
            _line(target, center, ink, [1, 0, -3, 6, 2, 6, -2, 11])
