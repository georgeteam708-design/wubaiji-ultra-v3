extends SceneTree
## godot --headless --audio-driver Dummy --path game --script "$PWD/tests/godot/test_topview_cad.gd"
const Canvas := preload("res://topview/canvas.gd")
const Backdrop := preload("res://topview/backdrop.gd")

class Index extends RefCounted:
    var rows: Array[Dictionary] = []


var plan := Canvas.Plan.new()
var canvas := Canvas.new()
var image := Backdrop.new()
var picks: Array[PackedInt32Array] = []
var modifiers := Vector2i.ZERO
var checks := 0
var failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, message: String) -> void:
    checks += 1
    if not ok:
        failures += 1
        push_error(message)


func _press(start: Vector2, finish: Vector2, shift := false, ctrl := false) -> void:
    var event := InputEventMouseButton.new()
    event.pressed = true
    event.button_index = MOUSE_BUTTON_LEFT
    event.position = start
    event.shift_pressed = shift
    event.ctrl_pressed = ctrl
    canvas._gui_input(event)
    var motion := InputEventMouseMotion.new()
    motion.position = finish
    canvas._gui_input(motion)


func _release() -> void:
    var event := InputEventMouseButton.new()
    event.button_index = MOUSE_BUTTON_LEFT
    event.position = canvas._pointer
    canvas._gui_input(event)


func _drag(a: Vector2, b: Vector2) -> PackedInt32Array:
    var before := picks.size()
    _press(a, b)
    _release()
    _check(picks.size() == before + 1, "one signal per release")
    return picks[-1] if picks.size() > before else PackedInt32Array()


func _capture(ids: PackedInt32Array, add: bool, toggle: bool) -> void:
    picks.append(ids)
    modifiers = Vector2i(int(add), int(toggle))


func _run() -> void:
    var index := Index.new()
    for x in [0, 1, 2, 1]:
        index.rows.append({"origin": Vector3(x, 9, 0), "kind": "jet", "source": {}, "name": "J"})
    plan.bind(index)
    plan.apply_positions(PackedVector2Array([Vector2(3, 0)]), true)
    plan.select_ids(PackedInt32Array())
    root.add_child(image)
    image.setup()
    root.add_child(canvas)
    canvas.size = Vector2(700, 420)
    canvas.setup(plan, image)
    canvas.zoom = 20.0
    canvas.offset = Vector2(100, 100)
    canvas.picked.connect(_capture)
    await process_frame
    await process_frame
    await _directions()
    _edges()
    await _dense()
    print("TOPVIEW_CAD checks=", checks, " failures=", failures)
    quit(int(failures > 0))


func _directions() -> void:
    var a := Vector2(100, 90)
    var b := Vector2(138, 110)
    _press(a, b, true)
    await process_frame
    _check(picks.is_empty(), "solid preview does not commit")
    var label := canvas._box_label()
    _check(label.begins_with("全包含") and label.contains("1.9") and label.contains("× 1")
        and label.ends_with(" m"), "window dimensions in metres")
    _release()
    _check(picks[-1] == PackedInt32Array([1, 3]) and modifiers == Vector2i(1, 0),
        "left to right excludes cut-off centers, preserves overlaps and Shift")
    _press(b, a, false, true)
    await process_frame
    _check(canvas._box_label().begins_with("交叉") and picks.size() == 1, "dashed preview")
    _release()
    _check(picks[-1] == PackedInt32Array([0, 1, 3, 2]) and modifiers == Vector2i(0, 1),
        "crossing includes exterior center and retains row order and Ctrl")
    _check(_drag(Vector2(100, 110), Vector2(138, 90)) == picks[0], "vertical reversal keeps window mode")
    _press(b, a)
    canvas.cancel()
    _release()
    _check(picks.size() == 3, "cancelled marquee never commits")


func _edges() -> void:
    _check(_drag(Vector2(96.5, 96.5), Vector2(103.5, 103.5)) == PackedInt32Array([0]),
        "exactly enclosed at minimum symbol radius")
    _check(_drag(Vector2(114, 90), Vector2(103.5, 110)) == PackedInt32Array([0]),
        "touching one exterior edge counts")
    _check(_drag(Vector2(114, 90), Vector2(103.6, 110)).is_empty(), "0.1 pixel clearance")
    _check(_drag(Vector2(170, 90), Vector2(164, 110)) == PackedInt32Array([4]),
        "draft outline contributes half stroke")
    plan.select_ids(PackedInt32Array([0]))
    _check(_drag(Vector2(96, 96), Vector2(104, 104)).is_empty(), "selected symbol expands")
    _check(_drag(Vector2(114, 90), Vector2(105, 110)) == PackedInt32Array([0]),
        "selected edge at five pixels")
    canvas.zoom_at(canvas.offset, 5.0)
    _check(_drag(Vector2(130, 90), Vector2(108.5, 110)) == PackedInt32Array([0]),
        "large detail symbol at zoom")
    _check(_drag(Vector2(130, 90), Vector2(108.6, 110)).is_empty(), "no focus halo hits")
    plan.spatial.build(plan.points, PackedInt32Array([3]))
    _check(_drag(Vector2(500, 80), Vector2(70, 120)) == PackedInt32Array([3]), "spatial filter")


func _dense() -> void:
    plan.bind(Index.new())
    plan.points = PackedVector2Array()
    for z in 100:
        for x in 200:
            plan.points.append(Vector2(x, z))
    plan.filter("", "")
    plan.select_ids(PackedInt32Array([0]))
    canvas.zoom = 2.0
    canvas.invalidate()
    await process_frame
    await process_frame
    _check(not canvas._batches.is_empty(), "dense display batched")
    var a := Vector2(80, 80)
    var b := Vector2(520, 320)
    var t := Time.get_ticks_usec()
    var selected := _drag(a, b)
    print("TOPVIEW_CAD 20000 rows complete drag us=", Time.get_ticks_usec() - t)
    _check(selected == plan.matches and selected.size() > Canvas.LIMIT, "all rows beyond sample budget")
    _check(_drag(b, a) == selected, "all rows in crossing mode")
    _check(_drag(Vector2(105, 95), Vector2(95, 97.5)) == PackedInt32Array([0]),
        "selected batch thickness matches five pixels")
    canvas.zoom_at(canvas.offset, 1.1)
    await process_frame
    await process_frame
    _check(canvas._batch_zoom == 2.0, "small wheel change reuses batch")
    _check(_drag(Vector2(102, 90), Vector2(101.85, 105)).has(0), "reused segment scales in X")
    _check(not _drag(Vector2(102, 90), Vector2(101.95, 105)).has(0), "stroke width does not pad X")
