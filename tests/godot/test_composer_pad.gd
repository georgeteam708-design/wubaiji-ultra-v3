extends SceneTree
## Exercise the pad in a private viewport. No hardware, OS input or project data.
const Pad := preload("res://composer/pad.gd")
const Desk := preload("res://composer/desk.gd")

var _pad: Pad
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


func _pos(offset: Vector2) -> Vector2:
    var radius := 0.5 * minf(_pad.size.x, _pad.size.y) - 7.0
    return _pad.get_global_transform_with_canvas() * (_pad.size * 0.5 + offset * radius)


func _button(offset: Vector2, down: bool, right := false, fine := false) -> void:
    var event := InputEventMouseButton.new()
    event.position = _pos(offset)
    event.global_position = event.position
    event.pressed = down
    event.shift_pressed = fine
    event.button_index = MOUSE_BUTTON_RIGHT if right else MOUSE_BUTTON_LEFT
    event.button_mask = 1 << (event.button_index - 1) if down else 0
    root.push_input(event, true)


func _click(offset: Vector2, right := false) -> void:
    _button(offset, true, right)
    _button(offset, false, right)


func _move(offset: Vector2, fine := false) -> void:
    var event := InputEventMouseMotion.new()
    event.position = _pos(offset)
    event.global_position = event.position
    event.shift_pressed = fine
    event.button_mask = MOUSE_BUTTON_MASK_LEFT
    root.push_input(event, true)


func _key(code: Key, fine := false) -> void:
    var event := InputEventKey.new()
    event.keycode = code
    event.pressed = true
    event.shift_pressed = fine
    root.push_input(event, true)
    event.pressed = false
    root.push_input(event, true)


func _motors() -> void:
    _pad.setup(false)
    _pad.display({"motor_x": 0, "motor_y": 255, "pump": 102, "R": 4})
    _click(Vector2(-1, 1))
    _check(_commits.is_empty() and _previews.is_empty(), "display and unchanged click stay silent")
    _button(Vector2(1, -1), true)
    _check(_pad.dragging and _commits.is_empty(), "press starts a preview only")
    _check(_previews[-1] == {"motor_x": 255, "motor_y": 0}, "Qt motor orientation and isolated XY keys")
    _move(Vector2(0.25, -0.25))
    _move(Vector2(0.5, -0.5))
    _check(_previews.size() == 3 and _pad.dragging, "synchronous display echo preserves drag")
    _button(Vector2(0.5, -0.5), false)
    _check(_commits.size() == 1 and _commits[0] == {"motor_x": 191, "motor_y": 64},
        "drag rounds and commits exactly once")
    _button(Vector2.ONE, true)
    _move(Vector2(2, -2))
    _check(_previews[-1] == {"motor_x": 255, "motor_y": 0}, "outside drag clamps both axes")
    _key(KEY_ESCAPE)
    _button(Vector2(2, -2), false)
    _check(not _pad.dragging and _commits.size() == 1 and _previews[-1] == _commits[0],
        "cancel restores previous preview without a commit")
    _click(Vector2.ZERO, true)
    _check(_commits[-1] == Pad.XY, "right button centers both motors")
    _key(KEY_UP)
    _key(KEY_RIGHT, true)
    _check(_commits[-1] == {"motor_x": 129, "motor_y": 123}, "keyboard and Shift precision")
    _key(KEY_HOME)
    _button(Vector2.LEFT, true, false, true)
    _move(Vector2.RIGHT, true)
    _button(Vector2.RIGHT, false)
    _check(_commits[-1] == {"motor_x": 159, "motor_y": 128}, "fine drag uses 12 percent relative motion")


func _lock() -> void:
    var mark := _commits.size()
    _button(Vector2.ZERO, true)
    _move(Vector2.UP)
    var shown := _previews.size()
    _pad.display({"motor_x": 0, "motor_y": 0}, true)
    _button(Vector2.UP, false)
    _click(Vector2.RIGHT)
    _click(Vector2.ZERO, true)
    _key(KEY_DOWN)
    _check(not _pad.dragging and _previews.size() == shown and _commits.size() == mark,
        "locking mid-drag quietly blocks mouse, reset and keyboard changes")
    _pad.display({"motor_x": 0, "motor_y": 0})
    _button(Vector2.RIGHT, true)
    _pad.hide()
    _pad.show()
    _button(Vector2.RIGHT, false)
    _check(_previews[-1] == {"motor_x": 0, "motor_y": 0} and _commits.size() == mark,
        "hide cancels and preserves explicit zero channels")


func _colors() -> void:
    _pad.size = Vector2(150, 98)
    _pad.setup(true)
    _pad.display({"R": 20, "G": 30, "B": 40, "motor_x": 78, "dimmer": 77})
    _commits.clear()
    _previews.clear()
    await process_frame
    _click(Vector2.RIGHT)
    _check(_commits[-1] == {"R": 255, "G": 0, "B": 0}, "red at east with RGB keys only")
    _click(Vector2.from_angle(-TAU / 3.0))
    _check(_commits[-1] == {"R": 0, "G": 255, "B": 0}, "counterclockwise green")
    _click(Vector2.from_angle(TAU / 3.0))
    _check(_commits[-1] == {"R": 0, "G": 0, "B": 255}, "clockwise blue")
    _click(Vector2.LEFT * 0.5)
    _check(_commits[-1] == {"R": 128, "G": 255, "B": 255}, "half saturation rounds to 8 bits")
    _click(Vector2.ZERO)
    _check(_commits[-1] == Pad.RGB, "wheel center is white")
    _button(Vector2.UP, true)
    _move(Vector2(1.7, 0))
    _button(Vector2(1.7, 0), false)
    _check(_commits.size() == 6 and _commits[-1] == _commits[0], "radial clamp and one RGB commit")
    _click(Vector2.UP, true)
    _check(_commits[-1] == Pad.RGB, "wheel right button resets to white")
    _pad.display({"R": 0, "G": 1, "B": 2})
    _button(Vector2.RIGHT, true)
    _pad.notification(Node.NOTIFICATION_WM_WINDOW_FOCUS_OUT)
    _button(Vector2.RIGHT, false)
    _check(_commits.size() == 7 and _previews[-1] == {"R": 0, "G": 1, "B": 2},
        "focus loss restores exact input including dim colors")


func _desk() -> void:
    var desk := Desk.new()
    root.add_child(desk)
    desk.size = Vector2(900, 152)
    desk.setup()
    var live: Array[Dictionary] = []
    desk.previewed.connect(func(layer: Dictionary): live.append(layer))
    desk.load_scene({"channel_values": {"pump": 55, "dimmer": 0}, "fixture_ids": ["a"]})
    await process_frame
    var original := desk.current()
    _pad = desk.xy
    _button(Vector2.ONE, true)
    _move(Vector2.LEFT)
    _check(desk.current() == original and live[-1].channel_values.motor_x == 0,
        "live XY preview is independent from the original scene")
    _key(KEY_ESCAPE)
    _button(Vector2.LEFT, false)
    _check(live[-1].channel_values == original.channel_values and not desk.can_undo(),
        "Escape restores sparse channels without synthesizing default motors")
    _button(Vector2.UP, true)
    _move(Vector2.ZERO)
    _button(Vector2.ZERO, false)
    _check(live[-1].channel_values == original.channel_values and not desk.can_undo(),
        "ending at the original position also restores sparse channels")
    _button(Vector2.ONE, true)
    _move(Vector2(-1, 1))
    _button(Vector2(-1, 1), false)
    var aimed := desk.current()
    _check(aimed.channel_values == {"pump": 55, "dimmer": 0, "motor_x": 0, "motor_y": 255}
        and live[-1].fixture_ids == ["a"], "committed position preserves the fixture and unrelated channels")
    _pad = desk.wheel
    _click(Vector2.LEFT)
    var colored := desk.current()
    _check(colored.channel_values == aimed.channel_values.merged({"R": 0, "G": 255, "B": 255}),
        "wheel sets only RGB while the master stays dark")
    desk.undo()
    _check(desk.current() == aimed, "one undo removes the RGB group")
    desk.undo()
    _check(not desk.can_undo() and desk.current() == original, "one more removes the entire XY gesture")
    desk.redo()
    desk.redo()
    _check(desk.current() == colored and live[-1].channel_values == colored.channel_values,
        "redo restores both controls and the preview layer")
    desk.free()


func _run() -> void:
    _pad = Pad.new()
    root.add_child(_pad)
    _pad.size = Vector2(82, 98)
    _pad.position = Vector2(58, 45)
    _pad.previewed.connect(func(values: Dictionary):
        _previews.append(values)
        _pad.display(values))
    _pad.committed.connect(func(values: Dictionary):
        _commits.append(values)
        _pad.display(values))
    await process_frame
    _motors()
    _lock()
    await _colors()
    await process_frame
    _pad.free()
    await _desk()
    print("Composer pads: %d checks, %d failures" % [_checks, _failures])
    quit(1 if _failures else 0)
