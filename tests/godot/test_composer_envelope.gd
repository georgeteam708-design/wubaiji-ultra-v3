extends SceneTree
## Only the local headless viewport receives these events.
const Envelope := preload("res://composer/envelope.gd")
const Desk := preload("res://composer/desk.gd")

var _editor: Envelope
var _commits: Array[Dictionary] = []
var _previews: Array[Dictionary] = []
var _checks := 0
var _failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, why: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(why)


func _pixel(at: Vector2) -> Vector2:
    var margin := Vector2.ONE * Envelope.PAD
    var local := margin + Vector2(at.x, 1.0 - at.y) * (_editor.size - margin * 2.0)
    return _editor.get_global_transform_with_canvas() * local


func _button(at: Vector2, down: bool, twice := false, button := MOUSE_BUTTON_LEFT) -> void:
    var event := InputEventMouseButton.new()
    event.position = _pixel(at)
    event.global_position = event.position
    event.pressed = down
    event.button_index = button
    event.double_click = twice
    event.button_mask = 1 << (button - 1) if down else 0
    root.push_input(event, true)


func _click(at: Vector2, twice := false, button := MOUSE_BUTTON_LEFT) -> void:
    _button(at, true, twice, button)
    _button(at, false, false, button)


func _move(at: Vector2, fine := false) -> void:
    var motion := InputEventMouseMotion.new()
    motion.position = _pixel(at)
    motion.global_position = motion.position
    motion.button_mask = MOUSE_BUTTON_MASK_LEFT
    motion.shift_pressed = fine
    root.push_input(motion, true)


func _key(code: Key) -> void:
    var event := InputEventKey.new()
    event.keycode = code
    event.pressed = true
    root.push_input(event, true)
    event.pressed = false
    root.push_input(event, true)


func _sample_check() -> void:
    # Goldens from domain.effects.CurveMapping.evaluate, with intentionally
    # crossed X handles and an asymmetric y profile to expose interpolation errors.
    var raw := {"source": "preset", "expression": "", "points": [
        {"x": 0.0, "y": 0.0, "c2x": 0.7, "c2y": 0.85},
        {"x": 1.0, "y": 1.0, "c1x": 0.1, "c1y": 0.2}]}
    _editor.set_curve(raw)
    var xs := [0.1, 0.25, 0.5, 0.75, 0.9]
    var expected := [0.11631975846, 0.2712850021, 0.45709247906, 0.56505198015, 0.7630287112]
    for i in xs.size():
        _check(absf(_editor.evaluate(xs[i]) - expected[i]) < 0.000001, "Bezier sample %d" % i)
    _check(_editor.evaluate(-1) == 0 and _editor.evaluate(2) == 1, "constant extrapolation")
    _check(Envelope.sample({"points": [{"x": 0, "y": 1}, {"x": 0.5, "y": 0},
        {"x": 1, "y": 1}]}, 0.75) == 0.5, "multi-segment linear interpolation")
    raw.points[0].y = 0.75
    _editor.curve().points[1].y = 0.0
    _check(_editor.evaluate(0) == 0 and _editor.evaluate(1) == 1, "caller references are isolated")
    for invalid in [{}, {"points": []}, {"points": [{"x": NAN, "y": 0.5}]},
            {"points": [{"x": 1, "y": 0.5}, {"x": 0, "y": 0.2}]}]:
        _editor.set_curve(invalid)
        _check(_editor.curve() == Envelope.LINEAR, "invalid imports reset to normalized linear")
    _check(_commits.is_empty() and _previews.is_empty(), "loading is always silent")


func _insert_and_move() -> void:
    var a := Vector2(0.5, 0.5)
    _click(a, true)
    _check(_editor.curve().points.size() == 3 and _commits.size() == 1, "insert one point")
    _click(a)
    _check(_commits.size() == 1, "plain click leaves no history")
    _button(a, true)
    for i in 4:
        _move(a + (i + 1) * Vector2(0.05, 0.04))
    _check(_editor.dragging and _previews.size() == 4, "preview each step of a drag")
    _check(_commits.size() == 1 and _commits[0].points[1].y == 0.5, "preview is non-destructive")
    await process_frame
    _button(Vector2(0.7, 0.66), false)
    _check(not _editor.dragging and _commits.size() == 2, "multi-step drag commits exactly once")
    _check(is_equal_approx(_editor.evaluate(0.7), 0.66), "drag writes normalized x and y")
    _editor.set_curve(_commits[0])
    _button(a, true)
    _move(a + Vector2(0.2, -0.2), true)
    _button(a + Vector2(0.2, -0.2), false)
    _check(is_equal_approx(_editor.evaluate(0.53), 0.47), "Shift applies 15 percent of the delta")
    _editor.set_curve(_commits[0])
    _button(a, true)
    _move(Vector2(1.5, -0.5))
    var p: Dictionary = _editor.curve().points[1]
    _check(p.x < 1.0 and p.x > 0.99 and p.y == 0.0, "clamp across bounds and preserve ordering")
    _key(KEY_ESCAPE)
    _button(Vector2(1.5, -0.5), false)
    _check(not _editor.dragging and _previews[-1] == _commits[0] and _commits.size() == 3,
        "Escape restores the old preview and leaves no edit")


func _handles() -> void:
    var a := Vector2(0.5, 0.5)
    _click(a, true)
    var p: Dictionary = _editor.curve().points[1]
    _check(is_equal_approx(p.get("c1x", 0), 0.38) and is_equal_approx(p.get("c2x", 0), 0.62),
        "toggle absolute incoming and outgoing handles")
    _button(Vector2(0.38, 0.5), true)
    _move(Vector2(0.26, 0.9))
    _button(Vector2(0.26, 0.9), false)
    _check(_editor.evaluate(0.25) > 0.35 and not is_equal_approx(_editor.evaluate(0.75), 0.75),
        "live handles curve both segments")
    _button(Vector2(0.62, 0.5), true)
    _move(Vector2(0.2, 0.2))
    _button(Vector2(0.2, 0.2), false)
    p = _editor.curve().points[1]
    _check(is_equal_approx(p.c2x, 0.5) and is_equal_approx(p.c2y, 0.2),
        "outgoing handle stays on its side")
    _click(a, true)
    _check(not _editor.curve().points[1].has("c1x") and is_equal_approx(_editor.evaluate(0.25), 0.25),
        "toggle back to linear")
    _click(a, false, MOUSE_BUTTON_RIGHT)
    _check(_editor.curve().points.size() == 2, "right-click deletes an interior point")
    _click(Vector2.ZERO, false, MOUSE_BUTTON_RIGHT)
    _check(_editor.curve().points.size() == 2, "endpoints cannot be removed")


func _lifecycle() -> void:
    _editor.size = Vector2(520, 94)
    _button(Vector2.ZERO, true)
    _move(Vector2(0.4, 0.75))
    _button(Vector2(0.4, 0.75), false)
    var point: Dictionary = _editor.curve().points[0]
    _check(point.x == 0 and is_equal_approx(point.y, 0.75), "resized control keeps endpoint x pinned")
    _key(KEY_UP)
    _check(is_equal_approx(_editor.evaluate(0), 0.76), "up arrow nudges selected point")
    var mark := _commits.size()
    _button(Vector2.ONE, true)
    _move(Vector2(0.8, 0.5))
    _editor.hide()
    _editor.show()
    _button(Vector2(0.8, 0.5), false)
    _check(_commits.size() == mark and _editor.evaluate(1) == 1.0, "hide cancels pending edit")
    _editor.reset_linear()
    _editor.reset_linear()
    _check(_commits.size() == mark + 1 and _editor.curve() == Envelope.LINEAR, "reset is idempotent")
    _button(Vector2.ZERO, true)
    _move(Vector2(0.2, 0.5))
    _editor.set_curve(_commits[0])
    _button(Vector2(0.2, 0.5), false)
    _check(not _editor.dragging and _editor.curve() == _commits[0] and _commits.size() == mark + 1,
        "loading another clip cannot commit the previous gesture")


func _precision() -> void:
    var mark := _commits.size()
    var input := {"source": "preset", "expression": "", "points": [
        {"x": 0.0, "y": 0.0}, {"x": 0.314159265, "y": 0.3, "c2x": null, "c2y": null},
        {"x": 1.0, "y": 1.0}]}
    _editor.set_curve(input)
    var start := Vector2(0.314159265, 0.3)
    _button(start, true)
    _move(Vector2(0.8, 0.7))
    _move(start)
    _button(start, false)
    _check(_editor.curve() == input and _commits.size() == mark and _previews[-1] == input,
        "returning to the start keeps source metadata and creates no edit")
    _button(start, true)
    _move(Vector2(0.8, 0.7))
    _editor.notification(Node.NOTIFICATION_WM_WINDOW_FOCUS_OUT)
    _button(start, false)
    _check(_editor.curve() == input and _commits.size() == mark, "window blur cancels dragging")
    _key(KEY_DOWN)
    _check(_editor.curve().points[1].x == 0.314159265, "keyboard nudge preserves other axis precision")
    _click(start, true)
    _check(_editor.curve().points[1].get("c2x") != null, "explicit null handle can be toggled")
    _key(KEY_DELETE)
    _check(_editor.curve().points.size() == 2, "Delete erases selected interior point")


func _dense() -> void:
    var points := []
    for i in Envelope.MAX_POINTS:
        var t := float(i) / (Envelope.MAX_POINTS - 1)
        points.append({"x": t, "y": 1.0 - t})
    _editor.set_curve({"points": points})
    await process_frame
    var mark := _commits.size()
    _click(Vector2(0.251, 0.15), true)
    _check(_editor.curve().points.size() == Envelope.MAX_POINTS and _commits.size() == mark,
        "dense curve stays editable within the transfer limit")
    _check(is_equal_approx(_editor.evaluate(0.333), 0.667), "dense binary lookup")


func _desk() -> void:
    var desk := Desk.new()
    root.add_child(desk)
    desk.size = Vector2(900, 152)
    desk.setup()
    desk.load_scene({"name": "测试", "macro_values": {"macro_2": 0.65}})
    desk.select_curve("macro_2")
    _editor = desk.curve
    var live: Array[Dictionary] = []
    desk.previewed.connect(func(layer: Dictionary): live.append(layer))
    await process_frame
    var original := desk.current()
    _button(Vector2.ZERO, true)
    _move(Vector2(0.3, 0.5))
    _check(desk.current() == original and is_equal_approx(live[-1].macro_values.macro_2, 0.75),
        "preview samples the selected macro without changing the document")
    _move(Vector2.ZERO)
    _button(Vector2.ZERO, false)
    _check(not desk.can_undo() and live[-1].macro_values == original.macro_values,
        "returning to the origin restores the original manual macro")
    _button(Vector2.ZERO, true)
    _move(Vector2(0.3, 0.25))
    _move(Vector2(0.3, 0.5))
    _button(Vector2(0.3, 0.5), false)
    var edited := desk.current()
    _check(edited.macro_envelopes.keys() == ["macro_2"] and edited.macro_envelopes.macro_2 == _editor.curve(),
        "desk stores only the selected envelope")
    _check(is_equal_approx(edited.macro_values.macro_2, 0.75), "committed macro matches preview")
    desk.undo()
    _check(not desk.can_undo() and desk.current() == original, "one undo restores the complete scene")
    desk.redo()
    _check(desk.current() == edited and is_equal_approx(_editor.evaluate(0), 0.5), "redo reloads the edited curve")
    _click(Vector2(0, 0.5))
    _key(KEY_UP)
    _key(KEY_UP)
    _check(is_equal_approx(_editor.evaluate(0), 0.52), "selection survives the desk commit echo")
    desk.free()


func _run() -> void:
    _editor = Envelope.new()
    root.add_child(_editor)
    _editor.position = Vector2(44, 80)
    _editor.size = Vector2(240, 94)
    _editor.committed.connect(func(value: Dictionary): _commits.append(value))
    _editor.previewed.connect(func(value: Dictionary): _previews.append(value))
    await process_frame
    _sample_check()
    await _insert_and_move()
    _handles()
    _lifecycle()
    _precision()
    await _dense()
    await process_frame
    _editor.free()
    await _desk()
    print("Composer envelope: %d checks, %d failures" % [_checks, _failures])
    quit(1 if _failures else 0)
