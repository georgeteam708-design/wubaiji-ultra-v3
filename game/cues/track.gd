extends Control
## Cue and rehearsal loop gestures. Only the editor commits a finished gesture.

signal command(action: String, value: Variant)

const Style = preload("res://hud/style.gd")
const Timecode = preload("res://cues/timecode.gd")
const PAD := 16.0
const EMPTY := -1
const FIRST := -2
const LAST := -3
const IDLE := -4
const STEPS := [0.001, 0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5,
    1.0, 2.0, 5.0, 10.0, 15.0, 30.0, 60.0, 120.0, 300.0, 600.0, 900.0, 1800.0, 3600.0]

var dragging := false
var _length := 1.0
var _face: Font
var _digits: Font
var _markers: Array = []
var _selected := -1
var _loop: Variant
var _pins := Control.new()
var _overlay := Control.new()
var _head := Control.new()
var _clock := 0.0
var _hot := IDLE
var _down := IDLE
var _press_x := 0.0
var _fine := false
var _origin := 0.0
var _preview := 0.0
var _pointer := -1.0


func setup(app: Node) -> void:
    _length = maxf(0.001, app.duration)
    _face = app.face
    _digits = app.hud.latin_face if app.hud.latin_face else _face
    mouse_filter = MOUSE_FILTER_STOP
    mouse_force_pass_scroll_events = false
    clip_contents = true
    _pins.name = "CueMarks"
    _overlay.name = "Gesture"
    for layer: Control in [_pins, _overlay]:
        layer.mouse_filter = MOUSE_FILTER_IGNORE
        add_child(layer)
        layer.set_anchors_and_offsets_preset(PRESET_FULL_RECT)
    _pins.draw.connect(_draw_pins)
    _overlay.draw.connect(_draw_overlay)
    _head.name = "Playhead"
    _head.mouse_filter = MOUSE_FILTER_IGNORE
    _head.draw.connect(_draw_head)
    add_child(_head)
    move_child(_head, 0)
    mouse_exited.connect(_leave)
    resized.connect(_layout)
    visibility_changed.connect(_visibility)
    get_window().focus_exited.connect(cancel_drag)
    _layout()
    update_clock(app.clock)


func sync(markers: Array, selected: int, loop: Variant) -> void:
    var loop_changed: bool = _loop != loop
    _markers = markers
    _selected = selected
    _loop = loop
    if _down >= markers.size() or (_down in [FIRST, LAST] and loop == null):
        cancel_drag()
    if loop_changed:
        queue_redraw()
    # The model edits its array in place. During a live preview it stays
    # unchanged, even when a seek causes the parent to call sync again.
    if not dragging or _down == IDLE:
        _pins.queue_redraw()
    _overlay.queue_redraw()


func update_clock(clock: float) -> void:
    _clock = clampf(clock, 0.0, _length)
    _head.position.x = _x(_clock)


func _layout() -> void:
    _head.size = Vector2(1, size.y)
    _head.queue_redraw()
    update_clock(_clock)
    _pins.queue_redraw()
    _overlay.queue_redraw()
    queue_redraw()


func _span() -> float:
    return maxf(1.0, size.x - 2.0 * PAD)


func _x(t: float) -> float:
    return PAD + clampf(t / _length, 0.0, 1.0) * _span()


func _time(x: float) -> float:
    return clampf((x - PAD) / _span(), 0.0, 1.0) * _length


func _at(item: int) -> float:
    if dragging and item == _down:
        return _preview
    if item >= 0:
        return float(_markers[item].t)
    return float(_loop.start) if item == FIRST else float(_loop.end)


func _draw_head() -> void:
    _head.draw_line(Vector2(0, 5), Vector2(0, size.y), Style.ORANGE, 1.5, true)
    _head.draw_colored_polygon(PackedVector2Array([
        Vector2(-4, 1), Vector2(4, 1), Vector2(4, 4), Vector2(0, 9), Vector2(-4, 4)
    ]), Style.ORANGE)


func _draw() -> void:
    if not _face or size.x < 2 * PAD:
        return
    if _loop != null:
        _draw_loop()
    _ruler()


# Use committed times for searches: a dragged preview can cross any neighbour.
func _lower_bound(seconds: float, lo := 0) -> int:
    var hi := _markers.size()
    while lo < hi:
        var mid := (lo + hi) >> 1
        if _markers[mid].t < seconds:
            lo = mid + 1
        else:
            hi = mid
    return lo


func _draw_pins() -> void:
    if not _face or size.x <= 2 * PAD:
        return
    var i := 0
    var increment := _length * 13.0 / _span()
    while i < _markers.size():
        var t: float = _markers[i].t
        if t > _length:
            break
        if i != _selected and (not dragging or i != _down):
            _mark(_pins, i, false)
        i = _lower_bound(t + increment, i + 1)


func _draw_overlay() -> void:
    if not _face or size.x <= 2 * PAD:
        return
    var active := _down if dragging else _hot
    if _selected >= 0 and _selected < _markers.size() and _selected != active:
        _mark(_overlay, _selected, true)
    if active >= 0 and active < _markers.size():
        _mark(_overlay, active, true)
    if active != IDLE and _pointer >= 0:
        var t := _preview if dragging else _time(_pointer)
        if not dragging and active != EMPTY:
            if active >= _markers.size() or (active < 0 and _loop == null):
                return
            t = _at(active)
        _readout(t)


func _ruler() -> void:
    var step := maxf(0.001, _length * 72.0 / _span())
    for interval: float in STEPS:
        if interval >= step:
            step = interval
            break
    var base := size.y - 1.5
    draw_line(Vector2(PAD, base), Vector2(size.x - PAD, base), Color(Style.INK, 0.32))
    var ticks := PackedVector2Array()
    for i in range(floori(_length / step * 10) + 1):
        var x := floorf(_x(step * i / 10.0)) + 0.5
        var depth := 9 if i % 10 == 0 else 6 if i % 5 == 0 else 3
        ticks.append(Vector2(x, base))
        ticks.append(Vector2(x, base - depth))
    draw_multiline(ticks, Color(Style.INK, 0.42), 1.0)


func _draw_loop() -> void:
    var a := _x(_at(FIRST))
    var b := _x(_at(LAST))
    var ink := Style.ORANGE.darkened(0.22) if _loop.enabled else Color(Style.INK, 0.61)
    draw_rect(Rect2(a, 4, b - a, size.y - 6), Color(ink, 0.10 if _loop.enabled else 0.04))
    draw_line(Vector2(a, 5), Vector2(b, 5), ink, 1.5, true)
    for item in [FIRST, LAST]:
        var x := a if item == FIRST else b
        var side := -1 if item == FIRST else 1
        var tint := Style.INK if item == _hot or item == _down else ink
        draw_colored_polygon(PackedVector2Array([Vector2(x, 4), Vector2(x + side * 15, 4),
            Vector2(x + side * 15, 16), Vector2(x, 22)]), tint)
        draw_string(_digits, Vector2(x - 7.5 + side * 7.5, 16), "A" if item == FIRST else "B",
            HORIZONTAL_ALIGNMENT_CENTER, 15, 12, Style.IVORY)
        draw_line(Vector2(x, 5), Vector2(x, size.y - 2), tint, 1.0, true)


func _mark(canvas: Control, index: int, active: bool) -> void:
    var mark: Dictionary = _markers[index]
    var ink := Color.from_string(str(mark.color), Style.ORANGE)
    var x := _x(_at(index))
    var p := Vector2(x, 30)
    var r := 7.0 if active else 5.0
    var outline := PackedVector2Array([p + Vector2.UP * r, p + Vector2.RIGHT * r,
        p + Vector2.DOWN * r, p + Vector2.LEFT * r])
    canvas.draw_line(p, Vector2(x, size.y - 2), ink, 2.0, true)
    canvas.draw_colored_polygon(outline, ink)
    outline.append(outline[0])
    canvas.draw_polyline(outline, Style.INK if active else Color(Style.INK, 0.48), 1.2, true)
    if active:
        canvas.draw_circle(p, 2, Style.IVORY, true, -1, true)
    var label := str(mark.text).left(32)
    var room := minf(124, size.x - x - 14)
    var left := x + 11
    if room < 52 and active:
        room = minf(124, x - 14)
        left = x - room - 11
    if not active and index + 1 < _markers.size():
        room = minf(room, _x(_at(index + 1)) - x - 20)
    if room >= 24:
        var width := minf(room, _face.get_string_size(label, 0, -1, 13).x)
        if active:
            canvas.draw_rect(Rect2(left - 3, 21, width + 6, 18), Style.IVORY)
        canvas.draw_string(_face, Vector2(left, 35), label, HORIZONTAL_ALIGNMENT_LEFT,
            width, 13, Style.INK if active else Color(Style.INK, 0.77))


func _readout(t: float) -> void:
    var x := _x(t)
    var left := x + 18 if x + 107 < size.x else x - 105
    left = clampf(left, 0.0, maxf(0, size.x - 87))
    if _hot == EMPTY or dragging:
        _overlay.draw_line(Vector2(x, 5), Vector2(x, size.y), Color(Style.INK, 0.66), 1.0, true)
    _overlay.draw_rect(Rect2(left, 1, 87, 19), Style.INK)
    _overlay.draw_string(_digits, Vector2(left, 15), Timecode.format_time(t),
        HORIZONTAL_ALIGNMENT_CENTER, 87, 13, Style.IVORY)


func _hit(p: Vector2) -> int:
    if not Rect2(Vector2.ZERO, size).has_point(p):
        return IDLE
    if _loop != null and p.y <= 22:
        var a := p.x - _x(_at(FIRST))
        var b := p.x - _x(_at(LAST))
        if a >= -16 and a <= 6 and absf(a) <= absf(b):
            return FIRST
        if b <= 16 and b >= -6:
            return LAST
    if p.y < 18:
        return EMPTY
    var best := EMPTY
    var distance := 9.0
    var right := _lower_bound(_time(p.x))
    for i in range(maxi(0, right - 1), mini(_markers.size(), right + 1)):
        var d := absf(p.x - _x(_markers[i].t))
        if d < distance:
            distance = d
            best = i
    # Preserve the chosen record when multiple cues share a timestamp.
    if best >= 0 and _selected >= 0 and _selected < _markers.size():
        if _markers[best].t == _markers[_selected].t:
            return _selected
    return best


func _gui_input(event: InputEvent) -> void:
    if event is InputEventMouseMotion:
        if _down != IDLE:
            _slide(event.position.x, event.shift_pressed)
        _hover(event.position)
    if not event is InputEventMouseButton or event.button_index != MOUSE_BUTTON_LEFT:
        return
    accept_event()
    if event.canceled:
        cancel_drag()
        return
    _hover(event.position)
    if event.pressed:
        _down = _hot
        _press_x = event.position.x
        if _down == IDLE:
            return
        _origin = _time(_press_x) if _down == EMPTY else _at(_down)
        _preview = _origin
        if event.double_click and _down >= EMPTY:
            var item := _down
            _down = IDLE
            if item == EMPTY:
                command.emit("add", _origin)
            else:
                command.emit("rename", item)
    elif _down != IDLE:
        _slide(event.position.x, event.shift_pressed)
        _finish()
        if is_visible_in_tree():
            _hover(event.position)


func _slide(x: float, fine: bool) -> void:
    if not dragging:
        if absf(x - _press_x) < 2.0:
            return
        dragging = true
        _fine = fine
        if _down >= 0:
            _pins.queue_redraw()
        command.emit("begin_drag", null)
        if not dragging:
            return
    elif _fine != fine:
        # Re-anchor at the last preview when Shift changes mid-drag.
        _origin = _preview
        _press_x = x
        _fine = fine
    var delta := (x - _press_x) * _length / _span()
    var resolution := minf(0.1, 0.001 * _span() / _length) if fine else 1.0
    _preview = clampf(_origin + delta * resolution, 0.0, _length)
    if _down == FIRST:
        _preview = minf(_preview, maxf(0.0, _at(LAST) - 0.001))
    elif _down == LAST:
        _preview = maxf(_preview, minf(_length, _at(FIRST) + 0.001))
    elif _down == EMPTY:
        command.emit("seek", _preview)
    if _down in [FIRST, LAST]:
        queue_redraw()


func _finish() -> void:
    var item := _down
    _down = IDLE
    if dragging:
        if item >= 0:
            command.emit("move", Vector2(item, _preview))
        elif item == FIRST:
            command.emit("loop", Vector2(_preview, _at(LAST)))
        elif item == LAST:
            command.emit("loop", Vector2(_at(FIRST), _preview))
    elif item >= 0:
        command.emit("select", item)
    elif item == EMPTY:
        command.emit("seek", _origin)
    cancel_drag()


func cancel_drag() -> void:
    _down = IDLE
    if dragging:
        dragging = false
        _pins.queue_redraw()
        queue_redraw()
        command.emit("end_drag", null)
    _leave()


func _hover(p: Vector2) -> void:
    _pointer = clampf(p.x, PAD, size.x - PAD)
    var previous := _hot
    _hot = _down if dragging else _hit(p)
    if previous != _hot and (previous in [FIRST, LAST] or _hot in [FIRST, LAST]):
        queue_redraw()
    mouse_default_cursor_shape = CURSOR_HSIZE if _hot != EMPTY else CURSOR_CROSS
    _overlay.queue_redraw()


func _leave() -> void:
    if _hot in [FIRST, LAST]:
        queue_redraw()
    _hot = IDLE
    _pointer = -1
    _overlay.queue_redraw()


func _visibility() -> void:
    if not is_visible_in_tree():
        cancel_drag()


func _get_tooltip(at_position: Vector2) -> String:
    if dragging:
        return ""
    var hit := _hit(at_position)
    if hit >= 0:
        return "%s   %s\n拖动调整 · Shift 微调 · 双击重命名" % [
            _markers[hit].text, Timecode.format_time(_at(hit))]
    if hit == FIRST or hit == LAST:
        return "循环%s点   %s   ·   Shift 微调" % ["起" if hit == FIRST else "终", Timecode.format_time(_at(hit))]
    return "单击定位 · 双击添加标记 · Shift 拖动微调"
