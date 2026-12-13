extends SceneTree
## Generate content using tools.stage_content. Run with --headless --audio-driver Dummy
## --path game --script <absolute script> -- --mute --linked [--balanced].
## A real return ticket is allowed only inside a separately redirected test profile.
## In that case expect the normal linked-player exit code 90 and a .cues file.

class Host extends "res://stage.gd":
    var fixture_root := ""

    func _read_stage() -> bool:
        if not fixture_root.is_empty():
            root = fixture_root.path_join("content")
            if not OS.get_cmdline_user_args().has("--stage"):
                input_path = root.path_join("demo.json")
        return super._read_stage()


var _app: Host
var _view := SubViewport.new()
var _checks := 0
var _errors := 0
var _output := ""


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, description: String) -> bool:
    _checks += 1
    if not ok:
        _errors += 1
        push_error(description)
    return ok


func _hover(point: Vector2, expected: Control, down := false) -> bool:
    var event := InputEventMouseMotion.new()
    event.position = point
    event.global_position = point
    event.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
    _view.push_input(event, true)
    var actual := _view.gui_get_hovered_control()
    return _check(actual == expected, "%s hit %s at %s" % [expected, actual, point])


func _mouse(point: Vector2, pressed: bool) -> void:
    var event := InputEventMouseButton.new()
    event.position = point
    event.global_position = point
    event.pressed = pressed
    event.button_index = MOUSE_BUTTON_LEFT
    event.button_mask = MOUSE_BUTTON_MASK_LEFT if pressed else 0
    _view.push_input(event, true)


func _click(node: Control, point := Vector2.INF) -> void:
    if node and not _check(node.is_visible_in_tree() and not (node is Button and node.disabled),
            str(node.name) + " available"):
        return
    if point == Vector2.INF:
        point = node.get_global_rect().get_center()
    if _hover(point, node):
        _mouse(point, true)
        _mouse(point, false)


func _key(code: Key, ctrl := false, unicode := 0) -> void:
    for pressed in [true, false]:
        var event := InputEventKey.new()
        event.keycode = code
        event.pressed = pressed
        event.ctrl_pressed = ctrl
        event.unicode = unicode if pressed else 0
        _view.push_input(event, true)


func _enter(field: LineEdit, text: String) -> void:
    _click(field)
    _check(field.has_focus(), field.name + " focused")
    _key(KEY_A, true)
    for i in text.length():
        var code := text.unicode_at(i)
        _key(code as Key, false, code)
    # LineEdit coalesces text_changed until the end of the current frame.
    await process_frame
    _check(field.text == text, "%s expected %s got %s" % [field.name, text, field.text])


func _shot(label: String) -> void:
    await create_timer(0.25).timeout
    if _output.is_empty():
        return
    await RenderingServer.frame_post_draw
    var file := _output.path_join(label + ".png")
    var frame := _view.get_texture().get_image()
    _check(frame != null and not frame.is_empty() and frame.save_png(file) == OK, label + " screenshot")


func _select_nozzle() -> int:
    var window := _view.get_visible_rect().grow(-100)
    for i in _app.data.fixtures.size():
        var origin: Vector3 = _app.probe.index.rows[i].origin
        var point := _app.camera.unproject_position(origin)
        if window.has_point(point) and _app.probe._pick(point) == i and _app.probe._in_stage(point):
            _click(null, point)
            return i
    return -1


func _properties() -> void:
    var index := _select_nozzle()
    var probe := _app.probe
    if not _check(index >= 0 and probe.selected == index and probe.panel.visible, "pick real 3D outlet"):
        return
    var item: Dictionary = _app.data.fixtures[index]
    var original := item.duplicate(true)
    var props := probe.panel.properties
    _click(probe.panel._properties_button)
    _check(props.visible and props.height.visible and props.diameter.visible, "nozzle properties visible")
    _check(props.height.text.to_float() == item.max_height_m, "original height in metres")
    _check(is_equal_approx(props.diameter.text.to_float(), 2000 * item.nozzle_radius_m), "original diameter in mm")
    await _enter(props.height, "250.000001")
    _check(props._apply.disabled and props._send.disabled, "reject excessive height")
    await _enter(props.height, "0")
    await _enter(props.diameter, "1000.00001")
    _check(props._apply.disabled and props._send.disabled, "reject excessive diameter")
    await _enter(props.diameter, "0")
    _click(props._apply)
    _check(item.max_height_m == 0.0 and item.nozzle_radius_m == 0.0, "apply explicit zeros")
    _check(props.dirty() and props.export_edits().size() == 1, "one edit for both properties")
    _click(props._reset)
    _check(not props.dirty() and item == original, "restore complete outlet and authored flag")
    await _enter(props.height, "18.625")
    await _enter(props.diameter, "47")
    _click(props._apply)
    _check(item.max_height_m == 18.625 and item.nozzle_radius_m == 0.0235, "diameter mm converts to radius m")
    _check(item.position == original.position and probe.selected == index, "outlet position and selection unchanged")
    _check(item.anchor_position == original.anchor_position, "authored mounting coordinates preserved")
    _check(props._coordinates() == "X %.2f    Y %.2f    Z %.2f  m" % original.anchor_position,
        "inspector shows the mounting anchor instead of the render outlet")
    _check(_app.data.fixtures[index] == item, "inspector references the active stage fixture")
    _check(probe.index.rows[index].origin == _app.Assets.vec(original.position), "3D anchor remains in place")
    _check(not props._send.disabled and props._apply.disabled, "applied draft ready to return")
    print("OUTLET ", item.id, " anchor=", item.anchor_position, " outlet=", item.position, " edit=", props.export_edits())
    await _shot("01_properties")
    _key(KEY_ESCAPE)
    _check(not props.visible and probe.selected == index, "first Escape restores selected device")
    _key(KEY_ESCAPE)
    _check(not probe.panel.visible and props.dirty(), "second Escape dismisses inspector and retains edit")


func _slide(start: Vector2, pixels: float) -> void:
    var finish := start + Vector2(pixels,0)
    var track := _app.score.arranger
    _hover(start, track)
    _mouse(start, true)
    _hover(finish, track, true)
    _mouse(finish, false)


func _timeline() -> void:
    var score := _app.score
    var track := score.arranger
    var buttons := score._buttons
    _click(_app.hud.top.get_node("Score"))
    if not _check(score.visible and not score.minimal, "open classic timeline"):
        return
    await _shot("02_classic")
    var rect := track.clip_rect(0,0)
    if not _check(rect.size.x > 50, "first demo clip long enough for handle drag"):
        return
    var point := rect.get_center() + track.global_position
    _click(track, point)
    var original := track.selection()
    if not _check(not original.is_empty() and not track.dirty(), "click selects without editing"):
        return
    _mouse(point, true)
    _hover(point + Vector2(12,0), track, true)
    _key(KEY_ESCAPE)
    _mouse(point, false)
    _check(not track.dragging and track.selection() == original and not track.dirty(), "Escape cancels drag")
    _slide(point, 20)
    var moved := track.selection()
    _check(moved.start > original.start and moved.duration == original.duration, "move without trimming")
    _click(buttons.Minimal)
    _check(score.minimal and track.selection() == moved and track.can_undo(), "minimal keeps selection and history")
    await create_timer(0.23).timeout
    rect = track.clip_rect(0,0)
    var edge := track.global_position + Vector2(rect.end.x - 2, rect.get_center().y)
    _slide(edge, -13)
    var trimmed := track.selection()
    _check(trimmed.duration < moved.duration and trimmed.start == moved.start, "right trim preserves start")
    _click(buttons.Faster)
    var fast := track.selection()
    _check(fast.rate == 1.5 and fast.duration == trimmed.duration, "speed independent of timeline duration")
    _click(buttons.Undo)
    _check(track.selection() == trimmed, "undo speed")
    _key(KEY_Z, true)
    _check(track.selection() == moved, "Ctrl Z undoes trim across layouts")
    _key(KEY_Z, true)
    _check(track.selection() == original and not track.dirty(), "undo all returns original draft")
    _key(KEY_Y, true)
    _click(buttons.Redo)
    _click(buttons.Redo)
    var patch := fast.duplicate()
    for field in ["fade_in", "fade_out", "curve"]:
        _check(fast.get(field) == original.get(field), "retiming preserves " + field)
        patch.erase(field)
    _check(track.selection() == fast and track.export_edits() == [patch], "redo exports only changed timing")
    _check(_app.data.arrangement.tracks[0].clips[0].start == original.start, "snapshot timing unchanged")
    await _shot("03_minimal")
    _click(buttons.Classic)
    _check(not score.minimal and track.selection() == fast, "classic retained edited clip")
    _click(buttons.Close)
    _check(not score.visible and track.dirty(), "collapse keeps pending edits")
    _click(_app.hud.top.get_node("Score"))
    _check(score.visible and not buttons.Apply.disabled, "reopen pending changes")
    _check(_app.probe.panel.properties.dirty(), "device edit survives layout changes")
    print("CLIP ", original, " -> ", track.export_edits())
    await _shot("04_return")


func _run() -> void:
    var args := OS.get_cmdline_user_args()
    if not args.has("--mute") or not args.has("--linked") or AudioServer.get_driver_name() != "Dummy":
        push_error("Use --audio-driver Dummy and -- --mute --linked")
        quit(2)
        return
    var i := args.find("--fixture-root")
    var folder := args[i+1].replace("\\","/").simplify_path() if i >= 0 and i+1 < args.size() else ""
    if args.has("--return-id") or args.has("--gpu"):
        var profile := ProjectSettings.globalize_path("user://").replace("\\","/").simplify_path().trim_suffix("/")
        if folder.is_empty() or not folder.is_absolute_path() or profile != folder.path_join("WubaijiUltra/Stage"):
            push_error("Redirect APPDATA to the disposable --fixture-root before testing linked transfer")
            quit(2)
            return
    if args.has("--gpu"):
        _output = folder
    _view.size = Vector2i(1600,900)
    _view.world_3d = World3D.new()
    _view.handle_input_locally = true
    _view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    root.add_child(_view)
    _view.notify_mouse_entered()
    _app = Host.new()
    _app.fixture_root = folder
    _view.add_child(_app)
    await process_frame
    if _check(_app._ready_for_input, "stage loaded"):
        if _app.playing: _app.toggle_play()
        _app.seek_to(151.35)
        await process_frame
        await _properties()
        await _timeline()
    if _errors == 0:
        print("SCORE E2E transfer checks=", _checks, " errors=", _errors)
        _click(_app.score._buttons.Apply)
        if args.has("--return-id"):
            # Normal Stage.send_cues writes to the isolated inbox and exits with 90.
            await process_frame
            _check(false, "linked transfer did not exit")
        else:
            _check(_app.probe.panel.properties.dirty() and _app.score.arranger.dirty(), "failed send keeps drafts")
    print("SCORE E2E checks=", _checks, " errors=", _errors)
    _view.notify_mouse_exited()
    _view.free()
    quit(1 if _errors else 0)
