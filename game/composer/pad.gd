extends Control
## Unified Studio hue/saturation wheel or motor XY pad. No mixer or timer.
signal previewed(changes: Dictionary)
signal committed(changes: Dictionary)

const Style := preload("res://hud/style.gd")
const RGB := {"R": 255, "G": 255, "B": 255}
const XY := {"motor_x": 128, "motor_y": 128}
const WEDGES := 48

var dragging := false
var _wheel := false
var _locked := false
var _value := XY.duplicate()
var _before := {}
var _original_keys := {}
var _had_preview := false
var _press := Vector2.ZERO


func _init() -> void:
    clip_contents = true
    focus_exited.connect(cancel_drag)
    visibility_changed.connect(cancel_drag)


func _notification(what: int) -> void:
    if what == NOTIFICATION_WM_WINDOW_FOCUS_OUT:
        cancel_drag()


func setup(color_wheel: bool) -> void:
    dragging = false
    _before = {}
    _wheel = color_wheel
    _value = {}
    accessibility_name = "色相与饱和度" if _wheel else "电机 XY"
    tooltip_text = accessibility_name + "   Shift 微调，右键复位，Esc 取消"
    display({})


func display(values: Dictionary, locked := false) -> void:
    if dragging and not locked:
        return
    var next := RGB.duplicate() if _wheel else XY.duplicate()
    # Sparse scenes distinguish missing channels from explicit zero or white.
    _original_keys = {}
    for key in next:
        if values.has(key):
            next[key] = clampi(int(values[key]), 0, 255)
            _original_keys[key] = next[key]
    if next == _value and locked == _locked:
        return
    dragging = false
    _before = {}
    _locked = locked
    focus_mode = FOCUS_NONE if locked else FOCUS_ALL
    mouse_default_cursor_shape = CURSOR_ARROW if locked else CURSOR_CROSS
    _value = next
    queue_redraw()


func cancel_drag() -> void:
    if not dragging:
        return
    dragging = false
    _value = _before
    _before = {}
    queue_redraw()
    previewed.emit(_original_keys.duplicate())


func _radius() -> float:
    return maxf(1.0, minf(size.x, size.y) * 0.5 - 7.0)


func _offset(values: Dictionary) -> Vector2:
    if _wheel:
        var rgb := Color.from_rgba8(values.R, values.G, values.B)
        return Vector2.from_angle(-TAU * rgb.h) * rgb.s
    return Vector2(values.motor_x, values.motor_y) / 127.5 - Vector2.ONE


func _pick(offset: Vector2) -> Dictionary:
    if _wheel:
        var hue := fposmod(-offset.angle() / TAU, 1.0)
        var rgb := Color.from_hsv(hue, minf(1.0, offset.length()), 1.0)
        return {"R": rgb.r8, "G": rgb.g8, "B": rgb.b8}
    var xy := (offset.clampf(-1, 1) + Vector2.ONE) * 127.5
    return {"motor_x": roundi(xy.x), "motor_y": roundi(xy.y)}


func _change(next: Dictionary) -> void:
    if next == _value:
        return
    _value = next
    queue_redraw()
    if dragging:
        _had_preview = true
        previewed.emit(_value.duplicate())
    else:
        _commit()


func _commit() -> void:
    _original_keys = _value
    committed.emit(_value.duplicate())


func _button(event: InputEventMouseButton) -> void:
    if event.canceled:
        cancel_drag()
    elif event.button_index == MOUSE_BUTTON_RIGHT and event.pressed:
        if dragging:
            cancel_drag()
        else:
            _change(RGB.duplicate() if _wheel else XY.duplicate())
    elif event.button_index == MOUSE_BUTTON_LEFT:
        if event.pressed:
            grab_focus()
            _press = event.position
            _before = _value
            dragging = true
            _had_preview = false
            if not event.shift_pressed:
                _change(_pick((_press - size * 0.5) / _radius()))
        elif dragging:
            dragging = false
            var changed := _value != _before
            _before = {}
            if changed:
                _commit()
            elif _had_preview:
                previewed.emit(_original_keys.duplicate())


func _gui_input(event: InputEvent) -> void:
    if _locked:
        return
    if event is InputEventMouseButton:
        _button(event)
    elif event is InputEventMouseMotion and dragging:
        var offset: Vector2 = (event.position - size * 0.5) / _radius()
        if event.shift_pressed:
            offset = _offset(_before) + (event.position - _press) * 0.12 / _radius()
        _change(_before if event.shift_pressed and event.position == _press else _pick(offset))
    elif event is InputEventKey and event.pressed:
        if dragging and event.keycode == KEY_ESCAPE:
            cancel_drag()
        elif not dragging:
            match event.keycode:
                KEY_HOME: _change(RGB.duplicate() if _wheel else XY.duplicate())
                KEY_LEFT, KEY_RIGHT, KEY_UP, KEY_DOWN:
                    var delta := {KEY_LEFT: Vector2.LEFT, KEY_RIGHT: Vector2.RIGHT,
                        KEY_UP: Vector2.UP, KEY_DOWN: Vector2.DOWN}
                    var step := (1.0 if event.shift_pressed else 5.0) / 127.5
                    _change(_pick(_offset(_value) + delta[event.keycode] * step))
                _: return
        else:
            return
    else:
        return
    accept_event()


func _draw_wheel(center: Vector2, radius: float) -> void:
    # Inline triangle fan with per-vertex colors. CanvasItem retains the mesh
    # between redraws. Red is east and the hue increases counterclockwise.
    var prev := center + Vector2.RIGHT * radius
    var color := Color.from_hsv(0.0, 1.0, 1.0)
    for i in range(1, WEDGES + 1):
        var t := float(i) / WEDGES
        var edge := center + Vector2.from_angle(-TAU * t) * radius
        var next := Color.from_hsv(t, 1.0, 1.0)
        draw_polygon(PackedVector2Array([center, prev, edge]), PackedColorArray([Color.WHITE, color, next]))
        prev = edge
        color = next
    draw_circle(center, radius, Color(Style.INK, 0.24), false, 1.0, true)


func _draw_xy(center: Vector2, radius: float, cursor: Vector2) -> void:
    var frame := Rect2(center - Vector2.ONE * radius, Vector2.ONE * radius * 2)
    draw_rect(frame, Color(Style.INK, 0.035))
    for i in 5:
        var d := i * radius * 0.5
        var grid := Color(Style.INK, 0.23 if i == 2 else 0.10)
        draw_line(frame.position + Vector2(d, 0), frame.position + Vector2(d, frame.size.y), grid)
        draw_line(frame.position + Vector2(0, d), frame.position + Vector2(frame.size.x, d), grid)
    draw_circle(center, radius, Color(Style.INK, 0.14), false, 1.0, true)
    var guide := Color(Style.ORANGE, 0.65)
    draw_line(Vector2(frame.position.x, cursor.y), Vector2(frame.end.x, cursor.y), guide)
    draw_line(Vector2(cursor.x, frame.position.y), Vector2(cursor.x, frame.end.y), guide)
    draw_circle(cursor, 4.0, Style.ORANGE, true, -1.0, true)


func _draw() -> void:
    var center := size * 0.5
    var radius := _radius()
    var cursor := center + _offset(_value) * radius
    draw_rect(Rect2(Vector2.ZERO, size), Style.IVORY)
    if _wheel:
        _draw_wheel(center, radius)
    else:
        _draw_xy(center, radius, cursor)
    draw_circle(cursor, 5.0, Style.INK, false, 1.5, true)
    draw_circle(cursor, 4.0, Style.IVORY, false, 1.3, true)
    if _locked:
        draw_rect(Rect2(Vector2.ZERO, size), Color(Style.IVORY, 0.62))
