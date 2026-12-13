extends SceneTree
## godot --headless --path game --script <absolute path to this file>
## Fixed steps, in-memory fixtures. No OS events, file dialogs or GLB reads.

const Selector := preload("res://orbit/selector.gd")
const KEYS := ["tide", "cloud", "aurora", "forest", "ember", "aether", "quay"]
const DT := 1.0 / 60.0
var orbit: Selector
var checks := 0
var failures := 0
var entries := 0


func _initialize() -> void:
    _run.call_deferred()


func _run() -> void:
    root.size = Vector2i(1600, 900)
    await process_frame
    for count in [6, 7, 8]:
        entries = count
        var worlds := []
        for key in KEYS.slice(0, entries - 1):
            worlds.append({"key": key, "name": key})
        orbit = Selector.new()
        root.add_child(orbit)
        orbit.setup(worlds, 0, "", null)
        orbit._pending.clear()
        orbit._age = 10.0
        orbit._process(0.0)
        _exercise()
        _check_layout()
        _check_layers()
        _check_controls()
        orbit.free()
    print("SNAP %s checks=%d failures=%d" % ["PASS" if failures == 0 else "FAIL", checks, failures])
    quit(0 if failures == 0 else 1)


func _check(ok: bool, label: String) -> void:
    checks += 1
    if not ok:
        failures += 1
        print("FAIL entries=%d %s" % [entries, label])


func _sample(frames: int) -> float:
    # Run synchronously. Advance all active scene tweens after node processing,
    # independent of which properties use tweens and which use frame integration.
    var z := orbit._camera.position.z
    var peak := 0.0
    for frame in frames:
        orbit._process(DT)
        peak = maxf(peak, absf(orbit._camera.position.z - z))
        for motion: Tween in get_processed_tweens():
            if motion.is_valid() and motion.is_running():
                motion.custom_step(DT)
    return peak


func _grab(dx: float) -> Vector2:
    var press := InputEventMouseButton.new()
    press.position = root.get_visible_rect().get_center()
    press.button_index = MOUSE_BUTTON_MIDDLE
    press.pressed = true
    orbit._unhandled_input(press)
    var drag := InputEventMouseMotion.new()
    drag.relative = Vector2(dx, 0)
    drag.position = press.position + drag.relative
    orbit._input(drag)
    return drag.position


func _settled(target: int) -> bool:
    var half := entries * 0.5
    return orbit._index == target and absf(wrapf(orbit._angle - target, -half, half)) < 0.0001


func _check_layout() -> void:
    # Angular separation is independent of the projected HUD radius estimate.
    var camera := orbit._camera
    var gap := INF
    var rim := INF
    for zoom in [0.70, 1.0, 1.14]:
        orbit._zoom = zoom
        for age in [5.0, 22.5, 37.5]:
            orbit._age = age
            orbit._layout()
            var vertical := deg_to_rad(camera.fov * 0.5)
            var size := root.get_visible_rect().size
            var horizontal := atan(tan(vertical) * size.x / size.y)
            for i in entries:
                var a := orbit._planets[i].global_position - camera.global_position
                var local := camera.global_basis.inverse() * a
                for axis in [Vector2(horizontal, local.x), Vector2(vertical, local.y)]:
                    var clearance := -local.z * sin(axis.x) - absf(axis.y) * cos(axis.x)
                    rim = minf(rim, clearance - Selector.RADIUS)
                for j in i:
                    var b := orbit._planets[j].global_position - camera.global_position
                    var limit := asin(Selector.RADIUS / a.length()) + asin(Selector.RADIUS / b.length())
                    gap = minf(gap, a.angle_to(b) - limit)
    print("entries=%d minimum_angle_gap_degrees=%.3f rim_m=%.3f" % [entries, rad_to_deg(gap), rim])
    _check(gap > 0.0, "settled planets have disjoint silhouettes across zoom range")
    _check(rim >= 0.0, "globe edges fit the frustum at all zoom stops")


func _check_layers() -> void:
    var meshes := {}
    var overrides := {}
    for i in entries:
        orbit._mount(i, Node3D.new())
        for item: MeshInstance3D in orbit._planets[i].find_children("*", "MeshInstance3D", true, false):
            if item.name not in [&"Limb", &"CloudDeck"]:
                continue
            var mesh := item.mesh as SphereMesh
            _check(mesh != null and mesh.radial_segments == 96 and mesh.rings == 48, "shell detail")
            meshes[mesh] = true
            overrides[item.material_override] = true
    _check(meshes.size() == 2, "shared cloud and atmosphere geometry")
    _check(overrides.size() == 2 * entries - 1, "independent weather and atmosphere materials")


func _check_controls() -> void:
    var wheel := InputEventMouseButton.new()
    wheel.pressed = true
    wheel.button_index = MOUSE_BUTTON_WHEEL_UP
    wheel.factor = 0.25
    var initial := orbit._zoom_target
    for tick in 4:
        orbit._unhandled_input(wheel)
    _check(is_equal_approx(orbit._zoom_target, initial + 0.055), "four fractional ticks equal one detent")
    wheel.button_index = MOUSE_BUTTON_WHEEL_DOWN
    wheel.factor = 0.0
    orbit._unhandled_input(wheel)
    _check(is_equal_approx(orbit._zoom_target, initial), "wheel fallback when delta unavailable")
    var previous := orbit._index
    var key := InputEventKey.new()
    key.pressed = true
    key.keycode = KEY_9
    orbit._input(key)
    _check(orbit._index == previous, "unassigned shortcut does not select import")
    key.keycode = (KEY_1 + entries - 1) as Key
    orbit._input(key)
    _check(orbit._index == entries - 1 and orbit._hud._enter.accessibility_name == "导入地图",
        "last slot selects import")
    var choices: Array[String] = []
    orbit.chosen.connect(func(id: String): choices.append(id))
    key.keycode = KEY_ENTER
    orbit._input(key)
    orbit._input(key)
    _check(choices == [""], "one import signal and no duplicate on confirmation")


func _exercise() -> void:
    var slot := root.get_visible_rect().size.x * 0.25
    var end := _grab(6.0)
    _check(orbit._angle < -0.001, "six-pixel drag took effect")
    orbit._release(end)
    var micro := _sample(15)
    _check(_settled(0), "micro snap within 250 ms")
    micro = maxf(micro, _sample(30))
    _check(micro < 0.2, "no fly-through on micro snap")

    orbit._release(_grab(-slot))
    var whole := _sample(45)
    _check(_settled(1) and whole < 0.2, "whole-slot release stays put")
    orbit._release(_grab(1.8 * slot))
    var wrap := _sample(45)
    _check(_settled(entries - 1) and wrap < 0.2, "wrap to import slot")
    _grab(-0.85 * slot)
    orbit._notification(Node.NOTIFICATION_WM_WINDOW_FOCUS_OUT)
    var blur := _sample(45)
    _check(_settled(0) and blur < 0.2, "focus loss snaps across zero")

    orbit._select(1)
    var flight := _sample(60)
    _check(_settled(1) and flight > 1.0, "ordinary selection retains camera flight")
    orbit._select(2)
    _sample(21)
    var before := orbit._camera.position
    _check(before.z > 1.0, "intercept during flight")
    end = _grab(6.0)
    var target := posmod(roundi(orbit._angle), entries)
    _sample(1)
    var jump := before.distance_to(orbit._camera.position)
    _check(jump < 0.9, "no camera cut on takeover")
    orbit._release(end)
    _sample(60)
    _check(_settled(target) and absf(orbit._camera.position.z) < 0.05, "takeover settles")
    print("entries=%d micro_z=%.4f whole_z=%.4f wrap_z=%.4f blur_z=%.4f flight_z=%.4f jump=%.4f"
        % [entries, micro, whole, wrap, blur, flight, jump])
