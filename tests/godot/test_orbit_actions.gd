extends SceneTree
## Exercise Godot's actual viewport routing. Never create an OS file picker.
const Selector := preload("res://orbit/selector.gd")
const KEYS := ["tide", "cloud", "aurora", "forest", "ember", "aether", "quay"]
var chart: Selector
var events: Array[String] = []
var checks := 0
var failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(value: bool, label: String) -> void:
    checks += 1
    if not value:
        print("FAIL ", label)
        failures += 1


func _open(count: int, selected: int, custom: bool) -> void:
    if is_instance_valid(chart):
        chart.free()
    events.clear()
    chart = Selector.new()
    root.add_child(chart)
    var worlds := []
    for key in KEYS.slice(0, count):
        worlds.append({"key": key, "name": key})
    chart.setup(worlds, selected, "", null, custom)
    chart._pending.clear()
    chart.chosen.connect(func(key: String): events.append("chosen/" + key))
    chart.closed.connect(func(): events.append("closed"))
    chart._age = 10.0
    chart._layout()
    _check(worlds.size() == count and chart._worlds.size() == count + 1, "unique free slot")


func _click(button: Button, mouse := MOUSE_BUTTON_LEFT) -> void:
    var point := button.get_global_rect().get_center()
    var move := InputEventMouseMotion.new()
    move.position = point
    move.global_position = point
    root.push_input(move, true)
    for pressed in [true, false]:
        var event := InputEventMouseButton.new()
        event.position = point
        event.global_position = point
        event.button_index = mouse
        event.pressed = pressed
        root.push_input(event, true)


func _key(code: Key, ctrl := false, alt := false) -> void:
    var event := InputEventKey.new()
    event.keycode = code
    event.pressed = true
    event.ctrl_pressed = ctrl
    event.alt_pressed = alt
    root.push_input(event, true)


func _actions(count: int) -> void:
    _open(count, 0, false)
    var pick := chart._hud._import
    _check(chart._hud._page.accessibility_name == "星图"
        and chart._hud.find_children("*", "Label", true, false).is_empty(), "accessible name without title")
    _check(pick.is_visible_in_tree() and pick.text == "导入地图", "discoverable before GLB decode")
    _check(chart._hud._enter.text == "继续", "current destination")
    var rect := pick.get_global_rect()
    _click(chart._hud._tabs[2])
    chart._layout()
    _check(chart._index == 2 and events.is_empty() and chart._hud._enter.text == "进入", "preview only")
    _check(pick.get_global_rect() == rect and not rect.intersects(chart._hud._return.get_global_rect()), "fixed import")
    _click(pick)
    _key(KEY_ENTER)
    _check(events == ["chosen/"], "direct import even during travel")

    _open(count, 2, true)
    _check(chart._hud._import.text == "重新导入", "replace action")
    _click(chart._hud._tabs[count])
    _check(chart._index == count and events.is_empty(), "free slot preview")
    _check(chart._hud._enter.text == "继续" and chart._hud._tabs[count].text == "自由存档", "resume existing")
    _key(KEY_ENTER)
    _check(events == ["chosen/@custom"], "resume from built-in venue")

    _open(count, count, true)
    _click(chart._hud._import)
    _check(events == ["chosen/"], "explicit re-import from current custom map")
    _open(count, count, true)
    _click(chart._hud._enter)
    _check(events == ["chosen/@custom"], "continue current custom map without picker")
    _open(count, count, false)
    var primary := chart._hud._enter
    _check(primary.text.is_empty() and primary.accessibility_name == "导入地图"
        and primary.size.x >= 40 and primary.size.x < chart._hud.ACTION_WIDTH, "one caption and usable icon")
    _click(primary)
    _check(events == ["chosen/"], "first import icon activates the picker")
    _open(count, count, false)
    _key(KEY_1)
    _check(chart._hud._enter.text == "进入" and chart._hud._enter.accessibility_name == "进入"
        and chart._hud._enter.size.x == chart._hud.ACTION_WIDTH, "restore destination label and width")
    _open(count, count, false)
    _click(chart._hud._tabs[count])
    _check(events == ["chosen/"], "free label opens first import")


func _guards() -> void:
    _open(7, 0, false)
    _key(KEY_A, true)
    _key(KEY_ENTER, false, true)
    _check(chart._index == 0 and events.is_empty(), "modified keys ignored")
    chart._planets[0].add_child(Node3D.new())
    var press := InputEventMouseButton.new()
    press.button_index = MOUSE_BUTTON_LEFT
    press.position = chart._centers[0]
    press.pressed = true
    root.push_input(press, true)
    _check(chart._pressed == 0, "primary grabbed")
    _key(KEY_SPACE)
    press.pressed = false
    press.canceled = true
    root.push_input(press, true)
    _check(chart._pressed == -1 and events.is_empty(), "canceled press never accepts")
    _key(KEY_M)
    _check(events == ["closed"], "M closes exactly once")
    _open(7, 0, false)
    _click(chart._hud._import, MOUSE_BUTTON_RIGHT)
    _check(events == ["closed"], "right click over import returns")


func _run() -> void:
    await process_frame
    root.notify_mouse_entered()
    for size in [Vector2i(1600, 900), Vector2i(1024, 640), Vector2i(960, 540)]:
        root.size = size
        await process_frame
        for count in [6, 7]:
            _actions(count)
        _guards()
        print("viewport=", size, " checks=", checks, " failures=", failures)
    chart.free()
    root.notify_mouse_exited()
    print("ACTIONS ", "PASS" if failures == 0 else "FAIL", " checks=", checks, " failures=", failures)
    quit(0 if failures == 0 else 1)
