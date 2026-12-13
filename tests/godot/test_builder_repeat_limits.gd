extends SceneTree
## godot --headless --path game --script <absolute path to this file>
const Workshop := preload("res://sandbox/workshop.gd")
const Storage := preload("res://sandbox/storage.gd")


class NoDiskStore extends Storage:
    func setup(_save_id: String) -> void:
        last_error = ""

    func load_items() -> Array:
        return []

    func save_items(_items: Array, _pending := {}, _others := {}) -> bool:
        return true


var tool := Workshop.new()
var checks := 0
var failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, message: String) -> void:
    checks += 1
    if not ok:
        failures += 1
        push_error(message)


func _run() -> void:
    var camera := Camera3D.new()
    root.add_child(camera)
    camera.position = Vector3(0, 22, 16)
    camera.look_at(Vector3.ZERO)
    root.add_child(tool)
    tool._store = NoDiskStore.new()
    tool.setup(camera, 0.0, "res://test-builder-models", "repeat", null)
    for key in ["jet", "tree", "land"]:
        var body := Node3D.new()
        var part := MeshInstance3D.new()
        var mesh := BoxMesh.new()
        mesh.size = Vector3.ONE * 0.2
        part.mesh = mesh
        body.add_child(part)
        tool._models._templates[key] = body
    tool.select("jet")
    tool.set_active(true)
    tool._action("edit")
    _occupied()
    _tree()
    _edges()
    _missing_model()
    _land_height()
    _capacity()
    if FileAccess.file_exists("res://content/equipment/jet_dual_basic.glb"):
        tool.setup(camera, 0, ProjectSettings.globalize_path("res://content"), "repeat-model", null)
        tool.select("jet")
        tool.set_active(true)
        tool._action("edit")
        _capacity(true)
    tool.queue_free()
    await process_frame
    await process_frame
    print("builder_repeat_limits checks=", checks, " failures=", failures)
    quit(1 if failures else 0)


func _jet(x: float, z: float) -> Dictionary:
    return {"key":"jet", "x":x, "z":z, "yaw":0.0, "scale":1.0}


func _start(rows: Array) -> void:
    _check(tool.restore(rows), "load in-memory placements")
    tool._selected = 0
    tool._sync()


func _copy_to(x: float, z: float) -> void:
    var previous := tool._items.size()
    tool._action("duplicate")
    _check(tool._items.size() == previous + 1 and tool._selected == previous, "append and select one copy")
    _check(tool._items.back() == _jet(x, z), "exact repeat at %s" % Vector2(x, z))
    _check(tool._sites.slot("jet", Vector2(x, z)) == previous, "new position indexed")


func _history_state() -> Array:
    var history := tool._history
    return [history.get_current_action(), history.get_history_count(), history.get_version(),
        history.has_undo(), history.has_redo(), tool._bar._undo, tool._bar._redo]


func _reject(reason: String) -> void:
    var rows := tool.serialize()
    var bodies := tool._bodies.duplicate()
    var selected := tool._selected
    var history := _history_state()
    var dirty := tool._dirty
    tool._action("duplicate")
    _check(tool.serialize() == rows and tool._bodies == bodies, reason + " leaves layout intact")
    _check(tool._selected == selected and tool._dirty == dirty, reason + " preserves selection and dirty flag")
    _check(_history_state() == history, reason + " preserves both history branches")


func _occupied() -> void:
    # The first copy skips the occupied half-metre site. Its actual one-metre
    # step must be repeated exactly and stop at 3 m, even though 4 m is free.
    _start([_jet(0, 0), _jet(0, 0.5), _jet(0, 3)])
    _copy_to(0, 1)
    _copy_to(0, 2)
    _reject("occupied repeat")
    _reject("second attempt at occupied repeat")
    tool.undo()
    _check(tool._items.size() == 4 and tool._selected == 3, "undo last successful copy after rejection")
    tool.redo()
    _reject("occupied after redo")


func _tree() -> void:
    # The 0.5 m trunk crosses the x=6 cell boundary. The target is 0.375 m away.
    var trunk := {"key":"tree", "x":6.25, "z":4.0, "yaw":0.0, "scale":2.0}
    _start([_jet(3.125, -0.5), trunk])
    _copy_to(3.125, 0)
    tool._change("x", 4.5)
    tool._change("z", 1.75)
    _reject("tree across cell boundary")
    tool._change("z", 1.125)
    tool.undo()
    _check(tool._history.has_redo(), "parameter redo available")
    _reject("tree preserves parameter redo")
    tool.redo()
    _copy_to(5.875, 2.75)


func _edges() -> void:
    for sign_value in [-1.0, 1.0]:
        _start([_jet(sign_value * 9999.0, 0)])
        _copy_to(sign_value * 9999.0, 0.5)
        tool._change("x", sign_value * 9999.5)
        _copy_to(sign_value * 10000.0, 1)
        _reject("X outside world")
        _start([_jet(0, sign_value * 9999.0)])
        _copy_to(0, sign_value * 9998.5)
        tool._change("z", sign_value * 9999.5)
        _copy_to(0, sign_value * 10000.0)
        _reject("Z outside world")


func _missing_model() -> void:
    _start([_jet(0, 0)])
    _copy_to(0, 0.5)
    var template: Node3D = tool._models._templates["jet"]
    tool._models._templates["jet"] = null
    _reject("unavailable template")
    tool._models._templates["jet"] = template
    _copy_to(0, 1)


func _land_height() -> void:
    var land := {"key":"land", "x":0.0, "z":0.0, "yaw":0.0, "scale":1.0}
    var anchor := Vector2(0, 3.0 * sqrt(3.0))
    _start([land, _jet(0, anchor.y)])
    var jet_id := tool._bodies[1].get_instance_id()
    _check(is_zero_approx(tool._bodies[1].global_position.y), "existing jet starts at water level")
    for action in ["duplicate", "undo", "redo"]:
        tool._action(action)
        var raised: bool = action != "undo"
        var expected := 1.35 if raised else 0.0
        _check(tool._items.size() == (3 if raised else 2) and tool._items[0].key == "land"
            and tool._items[1].key == "jet", action + " preserves original land and jet")
        _check(tool._sites.slot("land", anchor) == (2 if raised else -1)
            and (not raised or tool._items.back().key == "land"), action + " indexes copied land")
        _check(tool._bodies[1].get_instance_id() == jet_id, action + " keeps existing jet node")
        _check(is_equal_approx(tool._sites.height(anchor), expected)
            and is_equal_approx(tool._bodies[1].global_position.y, expected), action + " aligns jet height")


func _capacity(packaged := false) -> void:
    var rows := [_jet(0, 0)]
    for i in 509:
        rows.append(_jet(-25, i))
    _start(rows)
    if packaged:
        _check(not tool._models._jet_checked, "packaged jet loaded from GLB without fallback")
        tool._action("duplicate")
        _check(tool._selected == 510 and tool._items.back().z > 0, "first copy uses model bounds")
    else:
        _copy_to(0, 0.5)
    tool._change("x", 1.375)
    tool._change("z", -2.25)
    var retained := tool._bodies.duplicate()
    var before := tool.serialize()
    var end := Vector2(2.75, -4.5)
    _copy_to(end.x, end.y)
    _check(tool._items.size() == Storage.LIMIT, "exact capacity")
    _check(tool.save() and not tool._dirty, "clean state before capacity rejection")
    _reject("full sandbox")
    var full := tool.serialize()
    var undo_us: Array[int] = []
    var redo_us: Array[int] = []
    for i in 9:
        var start := Time.get_ticks_usec()
        tool.undo()
        undo_us.append(Time.get_ticks_usec() - start)
        _check(tool.serialize() == before and tool._bodies == retained, "undo preserves all 511 source nodes")
        _check(tool._selected == 510 and tool._sites.slot("jet", end) == -1, "undo selects source and frees slot")
        start = Time.get_ticks_usec()
        tool.redo()
        redo_us.append(Time.get_ticks_usec() - start)
        _check(tool.serialize() == full and tool._bodies.slice(0, 511) == retained, "redo retains source nodes")
        _check(tool._selected == 511 and tool._sites.slot("jet", end) == 511, "redo selects copy and indexes it")
    undo_us.sort()
    redo_us.sort()
    var material := "jet_dual_basic.glb" if packaged else "stand-in"
    print("511 + 1 ", material, " devices, 9 pairs, median us undo=", undo_us[4], " redo=", redo_us[4])
