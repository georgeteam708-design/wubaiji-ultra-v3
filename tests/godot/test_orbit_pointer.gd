extends SceneTree
## Physical viewport events only. No desktop input, GLB loader, GPU or file dialog.
const Selector := preload("res://orbit/selector.gd")
const KEYS := ["tide", "cloud", "aurora", "forest", "ember", "aether", "quay"]
var orbit: Selector
var events: Array[String] = []
var checks := 0
var failed := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    checks += 1
    if not ok:
        failed += 1
        print("FAIL ", root.size, " ", label, " index=", orbit._index, " events=", events)


func _open(saved := true) -> void:
    if is_instance_valid(orbit):
        orbit.free()
    events.clear()
    var worlds := []
    for key in KEYS:
        worlds.append({"key": key, "name": key})
    orbit = Selector.new()
    root.add_child(orbit)
    orbit.setup(worlds, 0, "", null, saved)
    orbit.chosen.connect(func(key: String): events.append(key))
    orbit.closed.connect(func(): events.append("closed"))
    orbit._pending.clear()
    for node in orbit._planets:
        node.add_child(Node3D.new())
    orbit._age = 8.0
    orbit._layout()


func _button(point: Vector2, pressed: bool, index := MOUSE_BUTTON_LEFT, canceled := false) -> void:
    var event := InputEventMouseButton.new()
    event.position = point
    event.global_position = point
    event.button_index = index
    event.button_mask = 1 << (index - 1) if pressed else 0
    event.pressed = pressed
    event.canceled = canceled
    root.push_input(event, false)


func _move(point: Vector2, delta := Vector2.ZERO) -> void:
    var motion := InputEventMouseMotion.new()
    motion.position = point
    motion.global_position = point
    motion.relative = delta
    if delta != Vector2.ZERO:
        motion.button_mask = MOUSE_BUTTON_MASK_LEFT
    root.push_input(motion, false)


func _press(item: Button) -> Vector2:
    var point := root.get_final_transform() * item.get_global_rect().get_center()
    _move(point)
    _check(root.gui_get_hovered_control() == item, "projected button hit " + str(item.name))
    _button(point, true)
    _check(item.button_pressed, "button held " + str(item.name))
    return point


func _key(code: Key) -> void:
    var event := InputEventKey.new()
    event.pressed = true
    event.keycode = code
    root.push_input(event, true)


func _mixed_input() -> void:
    for saved in [false, true]:
        _open(saved)
        var target := _press(orbit._hud._tabs[7])
        _key(KEY_8)
        _check(orbit._index == 0 and events.is_empty(), "hold owns preview until release")
        _button(target, false)
        _check(orbit._index == 7 and events.is_empty(), "first release only previews")
        _key(KEY_ENTER)
        _check(events == (["@custom"] if saved else [""]), "separate confirmation")
    _open()
    var down := _press(orbit._hud._enter)
    _key(KEY_RIGHT)
    _button(down, false)
    _check(events == ["tide"], "continue retains original destination")
    _open()
    down = _press(orbit._hud._import)
    _key(KEY_ENTER)
    _check(events.is_empty(), "keyboard cannot confirm behind import")
    _button(down, false)
    _check(events == [""], "only import emitted")
    _open()
    down = _press(orbit._hud._return)
    _move(down + Vector2.DOWN * 90, Vector2.DOWN * 90)
    _key(KEY_SPACE)
    _button(down + Vector2.DOWN * 90, false)
    _check(events.is_empty(), "leaving button does not transfer ownership to keyboard")
    _key(KEY_4)
    _check(orbit._index == 3, "keyboard resumes after outside release")
    _open()
    down = _press(orbit._hud._import)
    _button(down, false, MOUSE_BUTTON_LEFT, true)
    _key(KEY_RIGHT)
    _check(events.is_empty() and orbit._index == 1, "canceled import clears capture")
    _open()
    down = _press(orbit._hud._enter)
    orbit._notification(Node.NOTIFICATION_WM_WINDOW_FOCUS_OUT)
    _button(down, false)
    _key(KEY_RIGHT)
    _check(events.is_empty() and orbit._index == 1, "focus loss invalidates pending click")
    _open()
    down = _press(orbit._hud._import)
    root.propagate_notification(Node.NOTIFICATION_WM_WINDOW_FOCUS_OUT)
    _check(events.is_empty(), "viewport focus drop cannot synthesize an import")
    root.propagate_notification(Node.NOTIFICATION_WM_WINDOW_FOCUS_IN)
    _key(KEY_4)
    _check(events.is_empty() and orbit._index == 3, "keyboard recovers on focus return")
    _open()
    down = _press(orbit._hud._tabs[2])
    _button(down, true, MOUSE_BUTTON_RIGHT)
    _button(down, false, MOUSE_BUTTON_RIGHT)
    _button(down, false)
    _check(events.is_empty() and orbit._index == 2, "secondary press does not take over a HUD click")
    _open()
    down = _press(orbit._hud._tabs[7])
    _key(KEY_ESCAPE)
    _button(down, false)
    _check(events == ["closed"], "escape always wins")


func _physical_drag() -> void:
    for pixels in [2, 4, 8]:
        for with_motion in [false, true]:
            _open()
            var start: Vector2 = root.get_final_transform() * orbit._centers[0]
            var dx: Vector2 = Vector2.RIGHT * pixels
            _move(start)
            _button(start, true)
            _check(orbit._pressed == 0, "primary globe hit at physical coordinates")
            if with_motion:
                _move(start + dx, dx)
            _button(start + dx, false)
            _check(events == (["tide"] if pixels <= 5 else []),
                "release displacement=%d motion=%s" % [pixels, with_motion])
    _open()
    var center := root.get_final_transform() * orbit._centers[0]
    _move(center)
    _button(center, true, MOUSE_BUTTON_MIDDLE)
    var action := root.get_final_transform() * orbit._hud._import.get_global_rect().get_center()
    _move(action, action - center)
    _button(action, true)
    _button(action, false)
    _button(action, false, MOUSE_BUTTON_MIDDLE)
    _check(events.is_empty() and orbit._pressed == -1, "orbit drag cannot open import with another button")


func _resize() -> void:
    _open()
    var center := root.get_final_transform() * orbit._centers[0]
    _move(center)
    _button(center, true)
    root.size = Vector2i(3200, 1800)
    await process_frame
    _button(root.get_final_transform() * orbit._centers[0], false)
    _check(events.is_empty() and orbit._pressed == -1, "a resize cancels a globe press")
    _open()
    _press(orbit._hud._import)
    root.size = Vector2i(1600, 900)
    await process_frame
    _button(root.get_final_transform() * orbit._hud._import.get_global_rect().get_center(), false)
    _check(events.is_empty(), "a resize cancels an import press")
    _key(KEY_RIGHT)
    _check(orbit._index == 1, "keyboard works after resize")


func _run() -> void:
    await process_frame
    root.notify_mouse_entered()
    for size in [Vector2i(1600, 900), Vector2i(2000, 1125), Vector2i(2400, 1350),
            Vector2i(3200, 1800), Vector2i(800, 450)]:
        root.size = size
        await process_frame
        _mixed_input()
        _physical_drag()
        print("size=", size, " scale=", root.get_final_transform().get_scale(), " checks=", checks, " failed=", failed)
    await _resize()
    orbit.free()
    root.notify_mouse_exited()
    print("POINTER ", "PASS" if failed == 0 else "FAIL", " checks=", checks, " failures=", failed)
    quit(int(failed > 0))
