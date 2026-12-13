extends SceneTree
## godot --headless --path game --script <absolute path to this file>
## Exercise the stage/selector signal boundary without opening a project or a picker.

const Selector := preload("res://orbit/selector.gd")


class Host:
    extends "res://stage.gd"

    var loads: Array[String] = []

    func _ready() -> void:
        data = {"worlds": []}
        for key in ["tide", "cloud", "aurora", "forest", "ember", "aether", "quay"]:
            data.worlds.append({"key": key, "name": key})
        selected = 3
        landscape = Node3D.new()
        add_child(stage)
        stage.add_child(landscape)
        stage.add_child(camera)
        camera.make_current()
        camera._fly(Vector3(9, 4, 2), 0.6, 0.35, 42.0, true)
        studio.hide()
        add_child(hud)
        face = null
        _ready_for_input = true

    func _process(_delta: float) -> void:
        pass

    func _exit_tree() -> void:
        catalog.clear()

    func build_mode(value: bool) -> void:
        building = value
        camera.construction(value)

    # Stop at the venue-loading boundary. Real choose() also touches the
    # workshop's save namespace, stage assets, lighting and playback.
    func choose(key: String) -> void:
        loads.append(key)
        selected = data.worlds.find_custom(func(row): return row.key == key)


var host: Host
var checks := 0
var failures := 0
var events: Array[String] = []


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    checks += 1
    if not ok:
        failures += 1
        print("FAIL ", label)


func _key(code: Key) -> InputEventKey:
    var event := InputEventKey.new()
    event.pressed = true
    event.keycode = code
    return event


func _open() -> Selector:
    events.clear()
    host._unhandled_input(_key(KEY_M))
    var chart := host.orbit as Selector
    _check(chart != null, "stage M opens the selector")
    if not chart:
        return null
    chart._pending.clear()
    chart.closed.connect(func(): events.append("closed"))
    chart.chosen.connect(func(key: String): events.append("chosen/" + key))
    _check(not host.stage.visible and not host.hud.visible and not host.stage.can_process(),
        "selector suspends stage and HUD")
    _check(root.get_camera_3d() == chart._camera, "selector takes camera ownership")
    var expected: int = host.selected if host.selected >= 0 else host.data.worlds.size()
    _check(chart._index == expected, "opens on current venue")
    return chart


func _returned(chart: Selector) -> void:
    _check(not host.orbit and not chart.is_inside_tree() and chart.is_queued_for_deletion(),
        "selector detached and queued for release")
    if host.orbit:
        host._return_stage()
    _check(host.stage.visible and host.hud.visible and host.stage.can_process(), "stage restored")
    _check(root.get_camera_3d() == host.camera, "stage camera restored")


func _exercise() -> void:
    var initial_stage := host.stage
    var initial_map := host.landscape
    var initial_camera := host.camera
    var pose := initial_camera.transform
    for code: Key in [KEY_ESCAPE, KEY_M, KEY_ENTER]:
        var chart := _open()
        if not chart:
            return
        chart._input(_key(KEY_7))
        _check(chart._index == 6 and host.selected == 3, "preview does not commit")
        if code == KEY_ENTER:
            chart._input(_key(KEY_4))
        chart._input(_key(code))
        var expected := ["chosen/forest"] if code == KEY_ENTER else ["closed"]
        _check(events == expected, "cancel closes and original venue uses its own key")
        _returned(chart)
        _check(host.stage == initial_stage and host.landscape == initial_map
            and initial_map.get_parent() == initial_stage, "same stage and venue instances")
        _check(host.selected == 3 and host.loads.is_empty(), "original venue not reloaded")
        _check(host.camera == initial_camera and initial_camera.transform.is_equal_approx(pose)
            and initial_camera._transition == 0.0, "camera pose preserved without reset flight")

    var next := _open()
    if not next:
        return
    next._input(_key(KEY_7))
    next._input(_key(KEY_ENTER))
    next._input(_key(KEY_ENTER))
    _returned(next)
    _check(events == ["chosen/quay"] and host.loads == ["quay"] and host.selected == 6,
        "changed venue selected exactly once")

    # Use the real import callback and the catalog's in-memory template path.
    const MODEL := "res://orbit_fixture.glb"
    host.catalog.cache[MODEL] = Node3D.new()
    host._import_scene(MODEL)
    var custom := host._custom
    _check(custom != null and custom.get_parent() == initial_stage and host.selected == -1,
        "import callback attaches the custom scene")
    var free_chart := _open()
    if not free_chart:
        return
    free_chart._input(_key(KEY_1))
    free_chart._input(_key(KEY_ESCAPE))
    _returned(free_chart)
    _check(host._custom == custom and host.selected == -1 and host.loads == ["quay", ""],
        "cancel preserves the imported scene")
    var same := _open()
    if not same:
        return
    same._hud._enter.pressed.emit()
    _returned(same)
    _check(events == ["chosen/@custom"] and host.loads == ["quay", ""],
        "continue custom venue bypasses import and scene reconstruction")
    var away := _open()
    if not away:
        return
    away._input(_key(KEY_4))
    away._input(_key(KEY_ENTER))
    _returned(away)
    _check(host.selected == 3 and host._custom == custom, "custom venue retained in another world")
    var resume := _open()
    if not resume:
        return
    resume._input(_key(KEY_8))
    resume._input(_key(KEY_ENTER))
    _returned(resume)
    _check(events == ["chosen/@custom"] and host.selected == -1 and host._custom == custom
        and host.loads == ["quay", "", "forest", ""], "custom venue restored without picker")


func _run() -> void:
    await process_frame
    # Stage initializes many detached widgets before setup. Keep only the
    # allocations from this synchronous constructor for fixture cleanup.
    var existing := Node.get_orphan_node_ids()
    host = Host.new()
    var allocated := Node.get_orphan_node_ids().filter(func(id): return id not in existing)
    root.add_child(host)
    _exercise()
    host._ready_for_input = false
    host.free()
    for id in allocated:
        if is_instance_id_valid(id):
            var item := instance_from_id(id) as Node
            if item and not item.get_parent():
                item.free()
    await process_frame
    print("ORBIT_RETURN ", "PASS" if failures == 0 else "FAIL", " checks=", checks, " failures=", failures)
    quit(0 if failures == 0 else 1)
