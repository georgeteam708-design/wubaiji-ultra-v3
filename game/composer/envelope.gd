extends Control
## Normalized Unified Studio CurveMapping. Each gesture has one undo boundary.
signal previewed(value: Dictionary)
signal committed(value: Dictionary)

const Style := preload("res://hud/style.gd")
const LINEAR := {"source": "manual", "expression": "", "points": [
    {"x": 0.0, "y": 0.0}, {"x": 1.0, "y": 1.0}]}
const MAX_POINTS := 1024
const STEPS := 32
const GAP := 0.0001
const PAD := 8.0
const HIT := 8.0

var dragging := false
var _value := LINEAR.duplicate(true)
var _before := {}
var _had_preview := false
var _selected := -1
var _handle := ""
var _press := Vector2.ZERO


func _init() -> void:
    focus_mode = FOCUS_ALL
    accessibility_name = "宏包络"
    mouse_default_cursor_shape = CURSOR_CROSS
    clip_contents = true
    tooltip_text = "双击增点或切换手柄，右键删点，Shift 微调，Esc 取消"
    focus_exited.connect(cancel_drag)
    visibility_changed.connect(cancel_drag)


func _notification(what: int) -> void:
    if what == NOTIFICATION_WM_WINDOW_FOCUS_OUT:
        cancel_drag()


func set_curve(value: Dictionary) -> void:
    # Loading another selection invalidates the old gesture without writing to the new one.
    if not dragging and is_inside_tree() and has_focus() and _value == value:
        # The parent echoes committed data. Keep the keyboard selection alive.
        return
    dragging = false
    _before = {}
    _selected = -1
    _value = value.duplicate(true) if _valid(value) else LINEAR.duplicate(true)
    queue_redraw()


func curve() -> Dictionary:
    return _value.duplicate(true)


func reset_linear() -> void:
    cancel_drag()
    if _value != LINEAR:
        set_curve({})
        committed.emit(curve())


func cancel_drag() -> void:
    if not dragging:
        return
    dragging = false
    _value = _before
    _before = {}
    queue_redraw()
    previewed.emit(curve())


static func _valid(value: Dictionary) -> bool:
    var points: Variant = value.get("points")
    if not points is Array or points.size() < 2 or points.size() > MAX_POINTS:
        return false
    var previous := -1.0
    for p in points:
        if not p is Dictionary:
            return false
        for key in ["x", "y", "c1x", "c1y", "c2x", "c2y"]:
            var v: Variant = p.get(key)
            if v == null and key != "x" and key != "y":
                continue
            if not (v is float or v is int) or not is_finite(v) or v < 0.0 or v > 1.0:
                return false
        if p.x <= previous:
            return false
        previous = p.x
    return true


static func _coord(p: Dictionary, key: String, fallback: float) -> float:
    return fallback if p.get(key) == null else p[key]


static func _segment(a: Dictionary, b: Dictionary, x: float) -> float:
    if a.get("c2x") == null and a.get("c2y") == null and b.get("c1x") == null and b.get("c1y") == null:
        return lerpf(a.y, b.y, inverse_lerp(a.x, b.x, x))
    # Match domain.effects._eval_curve_segment, including crossed handles. Find
    # the two neighboring samples on the 32-step grid without allocating it.
    var out_x := clampf(_coord(a, "c2x", a.x), a.x, b.x)
    var in_x := clampf(_coord(b, "c1x", b.x), out_x, b.x)
    var out_y := _coord(a, "c2y", a.y)
    var in_y := _coord(b, "c1y", b.y)
    var lo := 0
    var hi := STEPS
    var left: float = a.x
    var right: float = b.x
    while hi - lo > 1:
        var mid := (hi + lo) >> 1
        var sx := bezier_interpolate(a.x, out_x, in_x, b.x, float(mid) / STEPS)
        if sx < x:
            lo = mid
            left = sx
        else:
            hi = mid
            right = sx
    var y0 := bezier_interpolate(a.y, out_y, in_y, b.y, float(lo) / STEPS)
    var y1 := bezier_interpolate(a.y, out_y, in_y, b.y, float(hi) / STEPS)
    return lerpf(y0, y1, inverse_lerp(left, right, x)) if right > left else y0


static func sample(value: Dictionary, x: float) -> float:
    # Trusted, sorted CurveMapping input. Validation belongs at import/setup.
    var points: Array = value.get("points", [])
    if points.is_empty():
        return clampf(x, 0.0, 1.0)
    if x <= points[0].x:
        return points[0].y
    if x >= points[-1].x:
        return points[-1].y
    var lo := 0
    var hi := points.size() - 1
    while hi - lo > 1:
        var mid := (hi + lo) >> 1
        if points[mid].x < x:
            lo = mid
        else:
            hi = mid
    return _segment(points[lo], points[hi], x)


func evaluate(x: float) -> float:
    return sample(_value, x)


func _span() -> Vector2:
    return (size - Vector2.ONE * PAD * 2.0).max(Vector2.ONE)


func _position(p: Dictionary, handle := "") -> Vector2:
    return Vector2(_coord(p, handle + "x", p.x), _coord(p, handle + "y", p.y))


func _screen(p: Vector2) -> Vector2:
    return Vector2(PAD, PAD) + Vector2(p.x, 1.0 - p.y) * _span()


func _hit(pos: Vector2) -> int:
    var best := HIT * HIT
    var index := -1
    _handle = ""
    for i in _value.points.size():
        var p: Dictionary = _value.points[i]
        for side in ["", "c1", "c2"]:
            if side and p.get(side + "x") == null and p.get(side + "y") == null:
                continue
            var d := _screen(_position(p, side)).distance_squared_to(pos)
            if d < best:
                index = i
                _handle = side
                best = d
    return index


func _apply(points: Array) -> void:
    _value = {"points": points, "source": "manual", "expression": ""}
    queue_redraw()
    if dragging:
        _had_preview = true
        previewed.emit(curve())
    else:
        committed.emit(curve())


func _delete() -> void:
    var points: Array = _value.points.duplicate()
    if _selected <= 0 or _selected >= points.size() - 1:
        return
    points.remove_at(_selected)
    _selected = -1
    _apply(points)


func _double_click(pos: Vector2) -> void:
    var points: Array = _value.points.duplicate()
    if _selected < 0:
        if points.size() >= MAX_POINTS:
            return
        var unit := ((pos - Vector2.ONE * PAD) / _span()).clampf(0.0, 1.0)
        var index := 0
        for p in points:
            if absf(p.x - unit.x) < GAP:
                return
            if p.x < unit.x:
                index += 1
        points.insert(index, {"x": unit.x, "y": 1.0 - unit.y})
        _selected = index
    elif _handle.is_empty():
        var old: Dictionary = points[_selected]
        var p := {"x": old.x, "y": old.y}
        if old.get("c1x") == null and old.get("c2x") == null and old.get("c1y") == null and old.get("c2y") == null:
            if _selected > 0:
                var left: Dictionary = points[_selected - 1]
                p.c1x = old.x - minf(0.12, (old.x - _coord(left, "c2x", left.x)) * 0.5)
                p.c1y = old.y
            if _selected + 1 < points.size():
                var right: Dictionary = points[_selected + 1]
                p.c2x = old.x + minf(0.12, (_coord(right, "c1x", right.x) - old.x) * 0.5)
                p.c2y = old.y
        points[_selected] = p
    else:
        return
    _apply(points)


func _move(delta: Vector2) -> void:
    var points: Array = _before.points.duplicate() if dragging else _value.points.duplicate()
    var p: Dictionary = points[_selected].duplicate()
    # Preserve exact imported decimals on the untouched axis. Vector2 would
    # round them to float32 even for a zero delta.
    var tx := clampf(_coord(p, _handle + "x", p.x) + delta.x, 0.0, 1.0)
    var ty := clampf(_coord(p, _handle + "y", p.y) + delta.y, 0.0, 1.0)
    var prev: Dictionary = points[_selected - 1] if _selected > 0 else {}
    var next: Dictionary = points[_selected + 1] if _selected + 1 < points.size() else {}
    if delta == Vector2.ZERO:
        if dragging and _value != _before:
            _value = _before
            queue_redraw()
            previewed.emit(curve())
        return
    if _handle == "c1" and not prev.is_empty():
        p.c1x = clampf(tx, minf(_coord(prev, "c2x", prev.x), p.x), p.x)
        p.c1y = ty
    elif _handle == "c2" and not next.is_empty():
        p.c2x = clampf(tx, p.x, maxf(_coord(next, "c1x", next.x), p.x))
        p.c2y = ty
    elif _handle.is_empty():
        var x: float = p.x
        if not prev.is_empty() and not next.is_empty() and next.x - prev.x > GAP * 2:
            x = clampf(tx, prev.x + GAP, next.x - GAP)
        for side in ["c1", "c2"]:
            if p.get(side + "x") != null:
                p[side + "x"] = clampf(p[side + "x"] + (x - p.x), 0.0, 1.0)
            if p.get(side + "y") != null:
                p[side + "y"] = clampf(p[side + "y"] + (ty - p.y), 0.0, 1.0)
        p.x = x
        p.y = ty
    if p != _value.points[_selected]:
        points[_selected] = p
        _apply(points)


func _button(event: InputEventMouseButton) -> void:
    if event.canceled:
        cancel_drag()
        return
    if not event.pressed:
        if dragging and event.button_index == MOUSE_BUTTON_LEFT:
            dragging = false
            var changed: bool = _value.points != _before.points
            if not changed:
                _value = _before
            _before = {}
            queue_redraw()
            if changed:
                committed.emit(curve())
            elif _had_preview:
                previewed.emit(curve())
        return
    if dragging:
        if event.button_index == MOUSE_BUTTON_RIGHT:
            cancel_drag()
        return
    if event.button_index not in [MOUSE_BUTTON_LEFT, MOUSE_BUTTON_RIGHT]:
        return
    grab_focus()
    _selected = _hit(event.position)
    queue_redraw()
    if event.button_index == MOUSE_BUTTON_RIGHT:
        if _handle.is_empty():
            _delete()
    elif event.double_click:
        _double_click(event.position)
    elif _selected >= 0:
        dragging = true
        _had_preview = false
        _before = _value
        _press = event.position


func _gui_input(event: InputEvent) -> void:
    if event is InputEventMouseButton:
        _button(event)
        accept_event()
    elif event is InputEventMouseMotion and dragging:
        var delta: Vector2 = (event.position - _press) / _span()
        _move(delta * Vector2(1, -1) * (0.15 if event.shift_pressed else 1.0))
        accept_event()
    elif event is InputEventKey and event.pressed:
        if dragging and event.keycode == KEY_ESCAPE:
            cancel_drag()
        elif _selected >= 0 and not dragging:
            match event.keycode:
                KEY_DELETE, KEY_BACKSPACE: _delete()
                KEY_LEFT, KEY_RIGHT, KEY_UP, KEY_DOWN:
                    var step := 0.001 if event.shift_pressed else 0.01
                    var direction := {KEY_LEFT: Vector2.LEFT, KEY_RIGHT: Vector2.RIGHT,
                        KEY_UP: Vector2.DOWN, KEY_DOWN: Vector2.UP}
                    _move(direction[event.keycode] * step)
                _: return
        else:
            return
        accept_event()


func _draw() -> void:
    var span := _span()
    var origin := Vector2.ONE * PAD
    draw_rect(Rect2(Vector2.ZERO, size), Style.IVORY)
    for i in 5:
        var fraction := i * 0.25
        var left := origin + Vector2(0, span.y * fraction)
        var top := origin + Vector2(span.x * fraction, 0)
        var grid := Color(Style.INK, 0.14 if i == 2 else 0.08)
        draw_line(left, left + Vector2(span.x, 0), grid)
        draw_line(top, top + Vector2(0, span.y), grid)
    var path := PackedVector2Array()
    var fill := PackedVector2Array()
    var samples := ceili(span.x)
    for i in samples + 1:
        var x := float(i) / samples
        var point := _screen(Vector2(x, evaluate(x)))
        path.append(point)
        fill.append(point)
        fill.append(Vector2(point.x, origin.y + span.y))
    draw_multiline(fill, Color(Style.ORANGE, 0.12))
    draw_polyline(path, Style.ORANGE, 2.0, true)
    for i in _value.points.size():
        var p: Dictionary = _value.points[i]
        var center := _screen(_position(p))
        var selected: bool = i == _selected
        for side in ["c1", "c2"]:
            if p.get(side + "x") == null and p.get(side + "y") == null:
                continue
            var tip := _screen(_position(p, side))
            draw_line(center, tip, Color(Style.INK, 0.52), 1.0, true)
            draw_circle(tip, 3.0, Style.IVORY, true, -1, true)
            draw_circle(tip, 3.0, Style.INK, false, 1.0, true)
        if selected:
            draw_circle(center, 7.0, Color(Style.ORANGE, 0.22), true, -1, true)
        draw_circle(center, 4.0, Style.ORANGE if selected else Style.IVORY, true, -1, true)
        draw_circle(center, 4.0, Style.ORANGE if selected else Style.INK, false, 1.3, true)
    if dragging:
        var at := _position(_value.points[_selected], _handle)
        var pos := Vector2(size.x - 97 if at.x < 0.5 else 12, 23)
        draw_rect(Rect2(pos - Vector2(3, 13), Vector2(88, 17)), Color(Style.IVORY, 0.92))
        draw_string(get_theme_default_font(), pos, "%.3f   %.3f" % [at.x, at.y],
            HORIZONTAL_ALIGNMENT_LEFT, -1, 12, Style.INK)
