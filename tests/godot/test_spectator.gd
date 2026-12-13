extends SceneTree
## Run with --headless --path game --script <absolute path to this file>.
const Rig := preload("res://rig/camera_rig.gd")
var failures := 0
var checks := 0


func _initialize() -> void:
    run.call_deferred()


func check(ok: bool, label: String) -> void:
    checks += 1
    if not ok:
        push_error(label)
        failures += 1


func press(cam: Rig, key: Key, repeat := false, control := false) -> void:
    var event := InputEventKey.new()
    event.pressed = true
    event.keycode = key
    event.echo = repeat
    event.ctrl_pressed = control
    cam._unhandled_input(event)


func finish(cam: Rig) -> void:
    cam._process(cam.FLIGHT + 0.01)


func run() -> void:
    var cam := Rig.new()
    root.add_child(cam)
    cam.set_process(false)
    cam.water_y = 13.0
    press(cam, KEY_V)
    check(cam._spectator_pose.is_empty(), "empty stage stays put")
    cam.fit([
        {"position":[238,13,-120], "max_height_m":15.0},
        {"position":[250,13,-120], "max_height_m":12.0},
        {"position":[261,13,-120], "max_height_m":10.0},
        {"position":[-900,13,1400], "max_height_m":120.0, "active":false}
    ], [])
    cam.reset_view(true)
    var initial := cam.transform
    press(cam, KEY_V, false, true)
    check(cam._spectator_pose.is_empty(), "preserve Ctrl+V")
    cam._fly(cam.home + Vector3.RIGHT, 0.17, 0.29, 46.0, true)
    var custom := cam.transform
    press(cam, KEY_V)
    check(cam.transform == custom and cam._transition > 0.0, "smooth entry")
    finish(cam)
    var low := cam.transform
    check(cam.position.y > 13.2 and cam.position.y < 15.0, "eye relative to water")
    check(cam.is_position_in_frustum(Vector3(238,28,-120)), "active peak fits")
    check(cam.is_position_in_frustum(Vector3(261,13,-120)), "near bank fits")
    press(cam, KEY_V, true)
    check(cam._transition == 0.0, "ignore repeat")
    cam.construction(true)
    finish(cam)
    var build := cam.transform
    press(cam, KEY_V)
    check(cam.transform == build and cam._transition == 0.0, "ignore during construction")
    cam.construction(false)
    finish(cam)
    check(cam.transform.is_equal_approx(low), "construction restores spectator")
    press(cam, KEY_V)
    finish(cam)
    check(cam.transform.is_equal_approx(custom), "recover free camera")
    cam.yaw += 0.4
    cam._process(0.016)
    custom = cam.transform
    press(cam, KEY_V)
    finish(cam)
    press(cam, KEY_V)
    finish(cam)
    check(cam.transform.is_equal_approx(custom), "restore displayed pose during orbit easing")
    press(cam, KEY_V)
    cam._process(cam.FLIGHT * 0.4)
    var midway := cam.position
    var mouse := InputEventMouseButton.new()
    mouse.pressed = true
    mouse.button_index = MOUSE_BUTTON_RIGHT
    cam._unhandled_input(mouse)
    finish(cam)
    check(cam.position.is_equal_approx(midway), "drag interrupts at live pose")
    press(cam, KEY_V)
    finish(cam)
    check(cam.transform.is_equal_approx(custom), "drag retains return pose")
    press(cam, KEY_V)
    press(cam, KEY_HOME)
    finish(cam)
    check(cam.transform.is_equal_approx(initial) and cam._spectator_pose.is_empty(), "Home exits")
    press(cam, KEY_V)
    cam.toggle_area()
    finish(cam)
    check(cam.overview and cam._spectator_pose.is_empty(), "Tab resets and shows all")
    var wide := cam.transform
    press(cam, KEY_V)
    cam._process(0.19)
    press(cam, KEY_V)
    finish(cam)
    check(cam.overview and cam.transform.is_equal_approx(wide), "rapid reversal from overview")
    cam.free()
    check_sparse_bank()
    print("SPECTATOR checks=", checks, " failures=", failures)
    quit(1 if failures else 0)


func check_sparse_bank() -> void:
    var win := SubViewport.new()
    win.size = Vector2i(720, 1280)
    root.add_child(win)
    var cam := Rig.new()
    win.add_child(cam)
    cam.set_process(false)
    cam.water_y = -22.0
    var groups := []
    for x in [-88, 92]:
        for i in 18:
            groups.append({"position":[x+i,-22,70 + i * 0.3], "max_height_m":9.0})
    cam.fit(groups, [{"position":[400,100,-500]}])
    cam.reset_view(true)
    press(cam, KEY_V)
    finish(cam)
    for size in [Vector2i(720,1280),Vector2i(1920,820)]:
        win.size = size
        var framed := 0
        for row in groups:
            var p := Vector3(row.position[0], -22, row.position[2])
            if cam.is_position_in_frustum(p) and cam.is_position_in_frustum(p + Vector3.UP * 9):
                framed += 1
        check(framed > 0 and framed <= 18, "one bank framed at %s" % size)
        check(absf(cam.position.y + 20.22) < 0.01, "relative viewing height after resize")
    win.free()
