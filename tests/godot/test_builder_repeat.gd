extends SceneTree
## Exercise the workshop's key and pointer handlers in memory, without an OS window.
const Workshop := preload("res://sandbox/workshop.gd")
const Storage := preload("res://sandbox/storage.gd")


class MemoryStore extends Storage:
    func setup(_save_id: String) -> void:
        last_error = ""

    func load_items() -> Array:
        return []

    func save_items(_items: Array, _pending := {}, _others := {}) -> bool:
        return true


var tool := Workshop.new()
var camera := Camera3D.new()
var checks := 0
var failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, why: String) -> void:
    checks += 1
    if not ok:
        failures += 1
        push_error(why)


func _key(code: Key, shift := false, echo := false) -> void:
    var key := InputEventKey.new()
    key.keycode = code
    key.pressed = true
    key.ctrl_pressed = true
    key.shift_pressed = shift
    key.echo = echo
    tool._unhandled_input(key)


func _click(pos: Vector2, twice := false) -> void:
    var event := InputEventMouseButton.new()
    event.button_index = MOUSE_BUTTON_LEFT
    event.position = pos
    event.pressed = true
    event.double_click = twice
    tool._unhandled_input(event)
    event.pressed = false
    tool._unhandled_input(event)


func _start() -> void:
    var first := {"key":"jet", "x":0.0, "z":0.0, "yaw":0.0, "scale":1.0}
    var other := first.duplicate()
    other.x = -7.0
    _check(tool.restore([first, other]), "start with a non-tail source")
    _click(camera.unproject_position(Vector3.ZERO), true)
    _check(tool._selected == 0 and tool._details, "open the source inspector")


func _straight() -> void:
    _start()
    _key(KEY_D, false, true)
    _check(tool._items.size() == 2, "holding the shortcut cannot flood the scene")
    for i in range(1, 4):
        _key(KEY_D)
        _check(tool._items.back().z == i * 0.5 and tool._selected == i + 1, "keep heading across zero")
    for index in [3, 2, 0]:
        _key(KEY_Z)
        _check(tool._selected == index and tool._details, "undo follows the source")
    for index in [2, 3, 4]:
        _key(KEY_Y)
        _check(tool._selected == index and tool._details, "redo follows the copy")
    _key(KEY_D)
    _check(tool._items.back().z == 2.0, "continue the restored chain")


func _precise() -> void:
    _start()
    _key(KEY_D)
    var editor := tool._inspector
    for field in ["x", "yaw", "scale", "z"]:
        var input := editor.get_node(field) as LineEdit
        input.grab_focus()
        input.text = {"x":"1.375", "z":"-2.25", "yaw":"42.5", "scale":"1.25"}[field]
    editor.get_node("duplicate").pressed.emit()
    var target := {"key":"jet", "x":2.75, "z":-4.5, "yaw":42.5, "scale":1.25}
    _check(tool._items.back() == target, "focused Z commits before copying precise X/Z and pose")
    _key(KEY_Z)
    _key(KEY_Z)
    _check(tool._selected == 2 and tool._items[2].z == 0.5, "undo adjustment on the same tip")
    _key(KEY_Z, true)
    _key(KEY_Y)
    _check(tool._items.back() == target and tool._selected == 3, "redo adjustment then repeat")
    _key(KEY_Z)
    tool._change("z", -1.25)
    tool.set_active(false)
    tool.set_active(true)
    _key(KEY_D)
    _check(tool._items.back().z == -2.5 and not tool._history.has_redo(), "resume and branch")
    _key(KEY_D, true)
    _check(tool._items.back().x == 2.75 and tool._items.back().z == -2.0, "restart automatic spacing")
    _key(KEY_Z)
    _key(KEY_D)
    _check(tool._items.back().x == 4.125 and tool._items.back().z == -3.75, "undo restores prior direction")


func _drag_and_switch() -> void:
    _start()
    _click(tool._marker._toolbar.position + Vector2(176, 16), true)
    _check(tool._selected == 2 and tool._details, "double click on copy does not toggle details")
    tool._pointer = tool._marker._origin
    tool._pick_and_move()
    _check(tool._moving, "drag selected copy")
    tool._pointer += Vector2(32, 30)
    tool._move(Vector3(1.5, 0, 1) - tool._offset)
    _key(KEY_D)
    _check(not tool._moving and tool._items.back().x == 3.0 and tool._items.back().z == 2.0,
        "shortcut finishes live drag and adopts its offset")
    _click(camera.unproject_position(Vector3(-7, 0, 0)))
    _key(KEY_Z)
    _check(tool._selected == 1, "undo cannot steal an unrelated selection")
    _click(camera.unproject_position(Vector3(1.5, 0, 1)))
    _key(KEY_Y)
    _check(tool._selected == 2, "redo after reselecting source does not steal selection")
    _key(KEY_D)
    _check(tool._items.back().x == 1.5 and tool._items.back().z == 0.5, "new selection starts fresh")
    tool._action("edit")
    _key(KEY_Z)
    _key(KEY_Y)
    _key(KEY_D)
    _check(not tool._editing and tool._selected == -1 and tool._items.size() == 5,
        "placement keeps mode and ignores copy without a selection")


func _field_shortcut() -> void:
    _start()
    _key(KEY_D)
    var edit := tool._inspector.get_node("z") as LineEdit
    var key := InputEventKey.new()
    key.pressed = true
    key.ctrl_pressed = true
    key.keycode = KEY_D
    edit.grab_focus()
    for invalid in ["bad", "0", "10001"]:
        edit.text = invalid
        edit.gui_input.emit(key)
        _check(edit.has_focus() and tool._items.size() == 3 and tool._items.back().z == 0.5,
            "invalid, blocked or out-of-range edit cannot duplicate the old position")
    edit.text = "0.875"
    edit.gui_input.emit(key)
    _check(not edit.has_focus() and tool._items.size() == 4 and tool._items.back().z == 1.75,
        "field shortcut commits a valid edit and resumes keyboard placement")


func _run() -> void:
    root.add_child(camera)
    camera.position = Vector3(0, 19, 12)
    camera.look_at(Vector3.ZERO)
    root.add_child(tool)
    tool._store = MemoryStore.new()
    tool.setup(camera, 0, "res://test-builder-models", "repeat", null)
    var template := Node3D.new()
    var part := MeshInstance3D.new()
    var mesh := BoxMesh.new()
    mesh.size = Vector3.ONE * 0.2
    part.mesh = mesh
    template.add_child(part)
    tool._models._templates["jet"] = template
    tool.select("jet")
    tool.set_active(true)
    tool._action("edit")
    _straight()
    _precise()
    _field_shortcut()
    _drag_and_switch()
    tool.queue_free()
    await process_frame
    await process_frame
    print("builder_repeat checks=", checks, " failures=", failures)
    quit(1 if failures else 0)
