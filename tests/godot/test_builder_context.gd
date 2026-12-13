extends SceneTree
## Run with --headless --path game --script <absolute path>. No user save or catalogue required.
const Workshop := preload("res://sandbox/workshop.gd")
const Storage := preload("res://sandbox/storage.gd")

class MemoryStore extends Storage:
    var fail := false
    var writes := 0
    var records := []

    func load_items() -> Array:
        return records.duplicate(true)

    func save_items(items: Array, pending := {}, others := {}) -> bool:
        writes += 1
        if fail or not _valid_sketches(pending, others):
            last_error = "write failed"
            return false
        last_error = ""
        records = items.duplicate(true)
        draft = pending.duplicate(true)
        paused = others.duplicate(true)
        return true

var tool := Workshop.new()
var store := MemoryStore.new()
var camera := Camera3D.new()
var checks := 0
var failed := 0
var last_notice := ""
var notices := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, message: String) -> void:
    checks += 1
    if not ok:
        failed += 1
        push_error(message)


func _notice(message: String) -> void:
    last_notice = message
    notices += 1


func _check_warnings(pending: Dictionary) -> void:
    var bad := MemoryStore.new()
    var broken := Workshop.new()
    root.add_child(broken)
    bad.draft = pending.duplicate(true)
    bad.draft.key = "jet"
    broken._store = bad
    broken.notice.connect(_notice)
    var closed := []
    broken.closed.connect(func():
        closed.append(true)
        broken.set_active(false))
    var before := notices
    broken.setup(camera, 0, "res://test-builder-models", "missing", null)
    broken._models._templates["jet"] = null
    broken.set_active(true)
    _check(notices == before + 1 and last_notice.contains("原存档"), "one warning for failed draft recovery")
    _check(not broken._active and closed.size() == 1 and not broken._layer.visible \
        and not broken.is_processing_unhandled_input(), "failed recovery returns to stage before editing")
    _check(broken._pending == bad.draft and broken.prepare_leave(), "protected draft intact, exit available")
    _check(not broken.save() and bad.writes == 0 and notices == before + 2, "protected save explains refusal")
    bad.draft.clear()
    broken.setup(camera, 0, "res://test-builder-models", "", null)
    broken.set_active(true)
    _check(not broken._active and closed.size() == 2 and notices == before + 3 \
        and last_notice.contains("标识") and broken.prepare_leave(), "protected stage never becomes dirty")
    broken.setup(camera, 0, "res://test-builder-models", "working", null)
    broken.select("jet")
    broken.set_active(true)
    _check(broken._active and broken._blocked.is_empty(), "a new stage can enter after protected load")
    broken.queue_free()
    var row := {"key":"jet", "x":0.0, "z":0.0, "yaw":0, "scale":1.0}
    var invalid := row.duplicate()
    invalid.scale = INF
    _check(bad.validate([row, invalid]).is_empty() and bad.last_error.contains("2") \
        and bad.last_error.contains("缩放"), "validation identifies item and field")


func _template(id: String) -> void:
    var item := Node3D.new()
    var body := MeshInstance3D.new()
    body.mesh = BoxMesh.new()
    item.add_child(body)
    tool._models._templates[id] = item


func _point(x: float, z: float, release := true) -> void:
    var p := Vector3(x, 0, z)
    tool._draft.press(camera.unproject_position(p), p, false, false)
    if release:
        tool._draft.finish()


func _run() -> void:
    root.add_child(camera)
    camera.position = Vector3(0, 19, 12)
    camera.look_at(Vector3.ZERO)
    root.add_child(tool)
    tool._store = store
    tool.notice.connect(_notice)
    tool.setup(camera, 0, "res://test-builder-models", "stage", null)
    for id in ["jet", "jet_line", "house"]:
        _template(id)
    tool.select("jet")
    tool.set_active(true)
    var snap := tool._bar._dock.get_node("snap") as Button
    snap.pressed.emit()
    _check(not tool._snap and not snap.button_pressed and notices == 0, "snap changes without a toast")
    snap.pressed.emit()
    _check(tool._snap and snap.button_pressed and notices == 0 and snap.tooltip_text.contains("0.5 m"),
        "snap button preserves state and units")
    tool._begin(Vector3.ZERO)
    _check(tool.save() and notices == 1 and last_notice == "已保存到本地", "single manual save confirmation")
    tool._layout.get_node("Path").pressed.emit()
    _check(tool._layout._summary.is_empty(), "no metrics before a path exists")
    tool._layout.get_node("Smooth").pressed.emit()
    _check(tool._layout.get_node("Smooth").button_pressed, "smooth state remains available without a suffix")
    tool._layout.get_node("Value1").value = 1.25
    _point(-9, -2)
    _check(tool._layout._summary.is_empty(), "a single pin is not a path")
    _point(-2, -5)
    _point(5, 2)
    _check(tool._layout._summary.contains(" m") and tool._layout._summary.contains("件"), "path metrics keep units")
    var path := tool._draft.snapshot()
    tool.undo()
    tool.select("jet_line")
    _check(tool._draft.points.size() == 2 and tool._draft.can_redo(), "switch device preserves redo")
    tool.redo()
    path.key = "jet_line"
    _check(tool._draft.snapshot() == path and tool._size == 1.25, "new device inherits drawing")
    _check(tool._draft.rows().all(func(r): return r.key == "jet_line"), "new model used in all poses")
    tool.select("tower")
    _check(tool._draft.snapshot() == path and tool._ghost != null, "failed model keeps current preview")
    tool._layout.get_node("Circle").pressed.emit()
    _check(tool._layout._summary.is_empty(), "no previous path gap on an empty circle")
    tool._action("apply")
    _check(last_notice.contains("圆心"), "missing center has an actionable message")
    _point(7, 4)
    _check(tool._layout._summary.contains("周长") and tool._layout._summary.contains(" m"), "circle metrics keep units")
    var ring := tool._draft.snapshot()
    tool._layout.get_node("Single").pressed.emit()
    _check(not tool._batch.visible and tool._draft.paused_modes().size() == 2, "pause both layouts")
    tool._layout.get_node("Path").pressed.emit()
    _check(tool._draft.snapshot() == path and tool._batch.visible, "return to path")
    var pick := InputEventMouseButton.new()
    pick.button_index = MOUSE_BUTTON_LEFT
    pick.pressed = true
    pick.shift_pressed = true
    pick.position = camera.unproject_position(Vector3.ZERO)
    tool._unhandled_input(pick)
    pick.pressed = false
    tool._unhandled_input(pick)
    _check(tool._editing and tool._selected == 0, "Shift click from path selects an existing device")
    tool._action("details")
    var before_hide := notices
    tool.set_active(false)
    _check(notices == before_hide, "silent successful automatic save")
    _check(not tool._batch.visible and store.paused.size() == 2, "inactive controls and both sketches")
    tool.set_active(true)
    _check(tool._editing and tool._selected == 0 and tool._details, "restore selected object and inspector")
    tool._action("edit")
    _check(tool._draft.snapshot() == path and tool._draft.can_undo(), "edit back to placement")
    tool.select("house")
    _check(not tool._batch.visible, "terrain hides device ghosts")
    tool.select("jet_line")
    _check(tool._draft.snapshot() == path, "terrain round trip")
    tool._layout.get_node("Circle").pressed.emit()
    _check(tool._draft.snapshot() == ring and tool._draft.can_undo(), "circle retains own controls")
    tool._layout.get_node("Path").pressed.emit()
    tool.undo()
    tool.set_active(false)
    tool.set_active(true)
    _check(tool._draft.can_redo() and tool._draft.points.size() == 2, "temporary close keeps point history")
    tool.redo()
    _check(tool._draft.snapshot() == path, "redo after return")
    _check(tool.prepare_leave(), "flush live layout")
    var before := store.writes
    _check(tool.prepare_leave() and store.writes == before, "clean leave avoids disk write")
    var gap := tool._layout.get_node("Entry7") as LineEdit
    gap.grab_focus()
    gap.text = "1.75"
    _check(tool.prepare_leave() and store.draft.gap == 1.75 and not gap.has_focus(),
        "leave commits the focused numeric input")
    path.gap = 1.75
    _point(9, -3, false)
    store.fail = true
    _check(not tool.prepare_leave() and last_notice == "write failed", "reject leave on failed write")
    _check(tool._dirty and not tool._draft.dragging and tool._draft.points.size() == 4, "keep pending input")
    tool._action("close")
    _check(tool._active and tool._dirty and last_notice == "write failed", "explicit exit rejected")
    tool.setup(camera, 4, "res://other", "other", null)
    _check(tool._water == 0 and tool._active and tool._draft.points.size() == 4, "failed setup cannot discard")
    tool.set_active(false)
    _check(tool._dirty and not tool.prepare_leave(), "retry while hidden and still reject")
    store.fail = false
    _check(tool.prepare_leave() and not tool._dirty, "retry succeeds")
    _check(store.draft.points.size() == 4 and store.paused.circle == ring, "write active and paused only once")
    _check(not store._valid_sketches(store.draft, {"path":store.draft}), "reject duplicate mode")
    _check(not store._valid_sketches({}, {"circle":store.draft}), "reject incorrect mode")
    _check(store._valid_sketches(path, {}), "old one-sketch records remain valid")
    tool.set_active(true)
    tool.undo()
    _check(tool._draft.snapshot() == path, "undo last pin after failed exit")
    tool._action("apply")
    _check(tool._draft.points.is_empty() and tool._draft.mode == "path", "ready for next path")
    tool.undo()
    _check(tool._draft.snapshot() == path, "edit committed shape again")
    tool.redo()
    _check(tool._draft.points.is_empty() and tool._draft.paused_modes() == ["circle"], "redo keeps other shape")
    tool.prepare_leave()
    _point(0, 0)
    _point(6, -3)
    var newer := tool._draft.snapshot()
    tool._action("edit")
    tool.undo()
    _check(tool._items.size() == 1, "remove old path while editing")
    tool._action("edit")
    _check(tool._draft.snapshot() == newer, "preserve new path across undo of old placement")
    tool._action("clear")
    tool.select("jet")
    _point(0, 0)
    _point(8, 0)
    _check(tool._draft.conflicts.has(0) and tool._layout._summary.contains("重合"), "live occupancy")
    tool._action("apply")
    _check(tool._items.size() == 1 and tool._draft.points.size() == 2, "conflict does not erase path")
    _check(tool.prepare_leave(), "prepare two sketches for reload")
    var paused := store.paused.duplicate(true)
    var pending := store.draft.duplicate(true)
    var recovered := Workshop.Draft.new()
    recovered.load_paused(paused)
    _check(recovered.paused_data(pending) == paused and paused.circle == ring, "paused storage round trip")
    recovered.free()
    _check(tool._surface.get_global_rect().position.y == 62, "top clipping")
    _check(tool._draft.get_global_rect() == root.get_visible_rect(), "projection stays in screen coordinates")
    _check(not tool._valid_pointer(Vector2(820, 61)), "reserved navigation row")
    _check_warnings(pending)
    tool.queue_free()
    camera.queue_free()
    await process_frame
    print("builder_context checks=", checks, " failed=", failed)
    quit(1 if failed else 0)
