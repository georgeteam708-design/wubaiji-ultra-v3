extends SceneTree
## Run headless with --path game and this script's absolute path. Only generated
## images in a private temporary directory are used. Append -- --large-plan
## to include a 4096 by 4096 input at the top of the pixel budget.
const Backdrop := preload("res://topview/backdrop.gd")
const Drawing := preload("res://topview/canvas.gd")

var checks := 0
var failures := 0
var updates := 0
var draws := 0
var plan := Backdrop.new()


func _initialize() -> void:
    run.call_deferred()


func check(ok: bool, name: String) -> void:
    checks += 1
    if not ok:
        failures += 1
        push_error(name)


func _wait() -> void:
    for frame in 300:
        if not plan._job:
            return
        await process_frame
    check(false, "decoder completed within frame budget")


func _source_at(world: Vector2) -> Vector2:
    return (world - plan._center).rotated(-plan._angle) / plan._metres_per_pixel


func _edit(field: LineEdit, value: String) -> void:
    field.grab_focus()
    field.text = value
    field.text_submitted.emit(value)


func _geometry() -> void:
    var anchor := Vector2(10, -7)
    var endpoint := anchor + Vector2(3, 4)
    var pixel := _source_at(anchor)
    var other := _source_at(endpoint)
    _edit(plan._distance, "12.5")
    plan._begin(Backdrop.Tool.SCALE)
    plan.pick(Vector2(200, -7))
    check(plan.active() and not plan._first.is_finite(), "outside pick rejected")
    plan.pick(anchor)
    plan.pick(anchor)
    check(plan.active() and plan._first == anchor, "coincident points rejected")
    plan.pick(endpoint)
    check(not plan.active(), "two point scaling ends on release")
    check(_source_at(anchor).is_equal_approx(pixel), "scaling preserves first point")
    check(_source_at(anchor + Vector2(7.5, 10)).is_equal_approx(other), "distance in metres")
    _edit(plan._degrees, "90")
    check(_source_at(anchor).is_equal_approx(pixel), "rotation preserves reference")
    check(_source_at(anchor + Vector2(-10, 7.5)).is_equal_approx(other), "rotated calibration")
    plan._begin(Backdrop.Tool.MOVE)
    plan.pick(anchor)
    var target := Vector2(-320, 88)
    plan.pick(target)
    check(_source_at(target).is_equal_approx(pixel), "move a point to another XZ position")
    check(plan._inside(target) and not plan._inside(anchor), "hit region follows transform")
    var previous := plan._center
    plan._begin(Backdrop.Tool.MOVE)
    plan.pick(target)
    plan.hide()
    plan.show()
    plan.pick(anchor)
    check(not plan.active() and plan._center == previous, "collapse aborts pending move")
    plan._lock.pressed.emit()
    plan._begin(Backdrop.Tool.SCALE)
    check(not plan.active() and plan._choose.disabled and not plan._degrees.editable, "locked geometry")
    plan._show.pressed.emit()
    check(not plan._shown, "locked layer can still hide")
    plan._show.pressed.emit()
    plan._lock.pressed.emit()
    _edit(plan._percent, "0")
    check(plan._opacity == 0.0 and plan._shown, "explicit zero is transparent")
    _edit(plan._percent, "42")
    check(is_equal_approx(plan._opacity, 0.42), "opacity edit")
    _edit(plan._degrees, "1e999")
    check(is_equal_approx(plan._angle, PI / 2), "reject non-finite rotation")
    plan.cancel()
    _edit(plan._distance, "0")
    check(plan._hint.visible and not plan.active() and plan._metres == 12.5, "reject zero-length calibration")
    plan.cancel()


func _decode_failures(folder: String, source: Image) -> void:
    var old := plan._texture
    var path := folder.path_join("invalid.png")
    var bytes := source.save_png_to_buffer()
    bytes[18] = 0x21
    var output := FileAccess.open(path, FileAccess.WRITE)
    output.store_buffer(bytes)
    output.close()
    plan.import_image(path)
    await _wait()
    check(plan._hint.text.contains("8192") and plan._texture == old, "reject oversized header before decode")
    for invalid in ["relative.jpg", "//remote/plan.png", "https://example.invalid/plan.png",
            folder.path_join("missing.jpg"), folder.path_join("plan.svg")]:
        plan.import_image(invalid)
        await _wait()
        check(plan._hint.visible and plan._texture == old, "invalid source keeps last valid texture")
    plan.cancel()
    check(plan._tools.visible, "return to previous plan")


func _canvas() -> void:
    var map := Drawing.new()
    root.add_child(map)
    map.setup(Drawing.Plan.new(), plan)
    map.size = Vector2(940, 480)
    map.zoom = 8
    map.offset = map.size * 0.5 - plan._center * map.zoom
    map.draw.connect(func(): draws += 1)
    plan.changed.connect(map.queue_redraw)
    plan._begin(Backdrop.Tool.SCALE)
    var button := InputEventMouseButton.new()
    button.button_index = MOUSE_BUTTON_LEFT
    button.pressed = true
    button.position = map.size * 0.5
    map._gui_input(button)
    check(plan._first == plan._center and map._gesture.is_empty(), "map forwards pick without starting selection")
    var reference := plan._first
    map.zoom_at(button.position, 2.0)
    await process_frame
    await process_frame
    check(draws > 0 and map.world(button.position) == reference, "draw supports zoom about pivot")
    button.position.x += map.zoom * 5.0
    map._gui_input(button)
    check(not plan.active() and plan._center == reference, "finish after camera moved")
    plan._begin(Backdrop.Tool.MOVE)
    map._gui_input(button)
    button.button_index = MOUSE_BUTTON_RIGHT
    map._gui_input(button)
    check(not plan.active() and map._gesture.is_empty(), "cancel does not pan")
    map.free()


func _large(folder: String) -> void:
    var large := Image.create_empty(4096, 4096, false, Image.FORMAT_RGB8)
    large.fill(Color.WHITE)
    var path := folder.path_join("large.png")
    check(large.save_png(path) == OK, "generated 4K input")
    large = null
    var start := Time.get_ticks_usec()
    var frame := Engine.get_process_frames()
    plan.import_image(path)
    await _wait()
    check(plan._texture != null and plan._texture.get_width() == 4096, "4K import")
    print("TOPVIEW_4K import_us=", Time.get_ticks_usec() - start, " frames=", Engine.get_process_frames() - frame)


func run() -> void:
    var temp := DirAccess.create_temp("topview_plan")
    if not temp:
        quit(1)
        return
    var folder := temp.get_current_dir()
    var png := folder.path_join("剧场.png")
    var jpg := folder.path_join("venue.jpeg")
    var source := Image.create_empty(160, 80, false, Image.FORMAT_RGB8)
    source.fill(Color.WHITE)
    check(source.save_png(png) == OK and source.save_jpg(jpg) == OK, "private input data")
    root.add_child(plan)
    plan.theme = Backdrop.Chrome.theme(ThemeDB.fallback_font)
    plan.setup()
    plan.changed.connect(func(): updates += 1)
    check(not plan.visible and not plan.active() and not plan.is_processing(), "starts collapsed and idle")
    plan.show()
    plan._choose.pressed.emit()
    check(plan._dialog.visible and not plan._dialog.use_native_dialog and not plan._dialog.deleting_enabled,
        "in-game read-only picker")
    plan.cancel()
    check(not plan._dialog, "picker closes")
    plan.set_view(Vector2(12, -4), 100.0)
    plan.import_image(png)
    await _wait()
    if not plan._texture:
        push_error("PNG import failed")
        quit(1)
        return
    check(plan._texture.get_size() == Vector2(160, 80), "PNG dimensions")
    check(plan._center == Vector2(12, -4) and plan._metres_per_pixel == 0.5, "initial view fit")
    check(plan._inside(Vector2(-28, -24)) and plan._inside(Vector2(52, 16)), "corners included")
    check(plan.get_combined_minimum_size().x < 650, "tools fit narrow workspace")
    _geometry()
    await _decode_failures(folder, source)
    var old := plan._texture
    plan.import_image(jpg)
    plan.cancel()
    await _wait()
    check(plan._texture == old, "cancel ignores in-flight decode")
    plan.import_image(jpg)
    await _wait()
    check(plan._texture != old and plan._texture.get_width() == 160, "JPEG replacement")
    await _canvas()
    var count := updates
    await process_frame
    await process_frame
    check(updates == count and not plan.is_processing(), "no idle updates")
    plan.import_image(png)
    plan.reset()
    await _wait()
    check(not plan._texture and not plan.active() and not plan._choose.disabled, "project change drops stale image")
    if "--large-plan" in OS.get_cmdline_user_args():
        await _large(folder)
    plan.free()
    print("TOPVIEW_BACKDROP checks=", checks, " failures=", failures)
    quit(1 if failures else 0)
