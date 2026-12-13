extends SceneTree
## godot --headless --path game --script <absolute path to this file>
const Workshop := preload("res://sandbox/workshop.gd")
var tool := Workshop.new()
var checks := 0
var failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    checks += 1
    if not ok:
        failures += 1
        push_error(label)


func _pin(x: float, z: float) -> void:
    var hit := Vector3(x, 0, z)
    tool._draft.press(tool._camera.unproject_position(hit), hit, false, false)
    tool._draft.finish()


func _run() -> void:
    var camera := Camera3D.new()
    root.add_child(camera)
    camera.position = Vector3(0, 28, 24)
    camera.look_at(Vector3.ZERO)
    root.add_child(tool)
    tool.setup(camera, 0, ProjectSettings.globalize_path("res://content"),
        "builder-history-%d" % Time.get_ticks_usec(), null)
    # Simulate a write failure after a valid load, without touching a save file.
    tool._store.setup("")
    if not FileAccess.file_exists("res://content/jet.bin.zlib") and \
            not FileAccess.file_exists("res://content/equipment/jet_dual_basic.glb"):
        # Exercise history on a source checkout without the generated catalogue.
        var stand_in := Node3D.new()
        var geometry := MeshInstance3D.new()
        geometry.mesh = BoxMesh.new()
        stand_in.add_child(geometry)
        tool._models._templates["jet"] = stand_in
    tool.select("jet")
    tool.set_active(true)
    tool._begin(Vector3(-20, 0, -20))
    var anchor := tool._bodies[0]
    var original := tool.serialize()
    tool._layout.get_node("Path").pressed.emit()
    tool._layout.get_node("Smooth").pressed.emit()
    for point: Vector2 in [Vector2(-12, 0), Vector2(-4, -5), Vector2(3, 4), Vector2(12, 0)]:
        _pin(point.x, point.y)
    var draft := tool._draft.snapshot()
    var rows := tool._draft.rows()
    _check(draft.points.size() == 4 and draft.smooth and rows.size() > 4, "smooth preview")
    tool._action("apply")
    var committed := tool.serialize()
    _check(committed.size() == rows.size() + 1 and tool._draft.points.is_empty(), "single commit")
    tool.undo()
    _check(tool.serialize() == original and tool._bodies[0] == anchor, "keep existing nodes")
    _check(tool._draft.snapshot() == draft and tool._draft.rows() == rows, "undo restores path")
    _check(tool._batch.visible and not tool._ghost.visible, "visible draft after undo")
    tool.redo()
    _check(tool.serialize() == committed and tool._draft.points.is_empty(), "redo once")
    tool.undo()
    _pin(15, 6)
    var edited := tool._draft.snapshot()
    tool.redo()
    _check(tool.serialize() == original and tool._draft.snapshot() == edited, "protect edits")
    tool.undo()
    _check(tool._draft.snapshot() == draft, "undo last point only")
    tool.redo()
    _check(tool._draft.snapshot() == edited, "redo last point only")
    tool._action("apply")
    var branch := tool.serialize()
    _check(branch.size() > committed.size() and not tool._history.has_redo(), "replace branch")
    tool._layout.get_node("Circle").pressed.emit()
    tool._layout.get_node("Value5").value = 7.25
    tool._layout.get_node("Value6").value = 16
    tool._layout.get_node("Value0").value = 27.5
    _pin(0, 14)
    var circle := tool._draft.snapshot()
    tool._action("apply")
    var both := tool.serialize()
    _check(both.size() == branch.size() + 16, "ring commit")
    tool._action("edit")
    tool.undo()
    _check(tool.serialize() == branch and tool._draft.snapshot() == circle, "recover ring from edit")
    tool._action("clear")
    tool.redo()
    _check(tool.serialize() == branch and tool._draft.points.is_empty() and not tool._bar._redo,
        "a cleared draft cannot trigger stale batch redo")
    tool.undo()
    _check(tool.serialize() == branch and tool._draft.snapshot() == circle, "undo clear before replay")
    tool._action("edit")
    tool.redo()
    _check(tool.serialize() == both and tool._draft.points.is_empty(), "ring redo")
    tool.undo()
    tool.undo()
    _check(tool.serialize() == original and tool._draft.snapshot() == edited, "two commits back")
    tool.redo()
    _check(tool.serialize() == branch and tool._draft.snapshot() == circle, "next ring recalled")
    var radius := tool._layout.get_node("Value5") as HSlider
    radius.drag_started.emit()
    radius.value = 6.0
    radius.value = 5.0
    radius.drag_ended.emit(true)
    _check(tool._bar._undo and not tool._bar._redo, "parameter edits own toolbar")
    tool.undo()
    _check(tool._draft.snapshot() == circle, "one undo for a full slider drag")
    tool.redo()
    _check(tool._layout.radius() == 5.0 and tool.serialize() == branch, "redo drag")
    tool._dirty = false
    tool._adjust(KEY_R, false)
    _check(tool._dirty and tool._layout.yaw() == 42.5, "rotate marks draft dirty")
    tool.undo()
    _check(tool._layout.yaw() == 27.5 and tool._yaw == 27.5, "rotate undo")
    tool._layout.get_node("Value6").value = 20
    tool.redo()
    _check(tool._draft.rows().size() == 20 and tool.serialize() == branch, "protect new count")
    tool._action("apply")
    _check(tool.serialize().size() == branch.size() + 20, "edited ring")
    tool.undo()
    var amended := tool._draft.snapshot()
    tool.set_active(false)
    tool.set_active(true)
    _check(tool._draft.snapshot() == amended and tool._bar._redo, "resume recalled layout")
    tool.redo()
    _check(tool._draft.points.is_empty() and tool.serialize().size() == branch.size() + 20, "redo on return")
    _arc_and_conflict()
    _capacity()
    tool.queue_free()
    camera.queue_free()
    await process_frame
    print("builder_history checks=", checks, " failures=", failures)
    quit(1 if failures else 0)


func _arc_and_conflict() -> void:
    _check(tool.restore([]), "independent empty scene")
    tool._layout.get_node("Curve").pressed.emit()
    tool._begin(Vector3.ZERO)
    var arc := tool.serialize()
    _check(arc.size() == 7, "arc placed")
    tool.undo()
    _check(tool._items.is_empty() and tool._draft.mode.is_empty(), "arc stays a one-click tool")
    tool.redo()
    _check(tool.serialize() == arc and tool._draft.points.is_empty(), "arc redo")
    tool._layout.get_node("Path").pressed.emit()
    _pin(arc[0].x, arc[0].z)
    _pin(14, 3)
    var conflict := tool._draft.snapshot()
    tool._action("apply")
    _check(tool.serialize() == arc and tool._draft.snapshot() == conflict, "occupied site preserves draft")
    tool._action("clear")
    _pin(-15, 3)
    _pin(14, 3)
    var draft := tool._draft.snapshot()
    tool._action("apply")
    tool.undo()
    var decoded: Dictionary = JSON.parse_string(JSON.stringify(tool._draft.snapshot(), "", false, true))
    _check(tool._store._valid_draft(decoded), "v1 draft schema")
    tool.select("")
    tool._resume_layout(decoded)
    _check(tool._draft.snapshot() == draft, "v1 draft JSON round trip")
    var pin := tool._draft._pins[0]
    tool._draft.press(pin, Vector3(-15, 0, 3), false, false)
    tool._draft.move(pin + Vector2(45, 0), Vector3(-12, 0, 3))
    tool._draft.finish()
    _check(tool._draft.points.size() == 2 and tool._draft.points[0] == Vector2(-12, 3), "move restored pin")
    tool.undo()
    _check(tool._draft.snapshot() == draft, "undo move of restored pin")


func _capacity() -> void:
    var full := []
    for i in 480:
        full.append({"key": "jet", "x": -50.0, "z": 2.0 * i, "yaw": 0.0, "scale": 1.0})
    _check(tool.restore(full), "fill sandbox")
    var untouched := tool._bodies.duplicate()
    tool._layout.get_node("Circle").pressed.emit()
    tool._layout.get_node("Value6").value = 33
    _pin(0, 0)
    var draft := tool._draft.snapshot()
    tool._action("apply")
    _check(tool._draft.snapshot() == draft and tool.serialize() == full, "reject batch without truncation")
    tool._layout.get_node("Value6").value = 32
    tool._action("apply")
    var placed := tool.serialize()
    _check(placed.size() == 512, "fill exact limit")
    var undo_us: Array[int] = []
    var redo_us: Array[int] = []
    for i in 7:
        var start := Time.get_ticks_usec()
        tool.undo()
        undo_us.append(Time.get_ticks_usec() - start)
        _check(tool._bodies == untouched and tool._draft.slots.size() == 32, "retain original 480 nodes")
        _check(tool._sites.slot("jet", Vector2(placed[-1].x, placed[-1].z)) == -1, "release slot")
        start = Time.get_ticks_usec()
        tool.redo()
        redo_us.append(Time.get_ticks_usec() - start)
        _check(tool.serialize() == placed and tool._bodies.slice(0, 480) == untouched, "restore 512")
        _check(tool._sites.slot("jet", Vector2(placed[-1].x, placed[-1].z)) == 511, "restore slot")
    undo_us.sort()
    redo_us.sort()
    print("480 + 32 devices, 7 pairs, median us undo=", undo_us[3], " redo=", redo_us[3])
