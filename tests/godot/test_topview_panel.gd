extends SceneTree
## --headless --audio-driver Dummy --path game --script <absolute path>
## Optional arguments after -- are read-only stage snapshots. The probe,
## camera and viewport are real. No player, outputs or OS input are started.
const TopView := preload("res://topview/panel.gd")
const Inspector := preload("res://probe/inspect.gd")
const Rig := preload("res://rig/camera_rig.gd")
const Waterline := preload("res://rig/waterline.gd")

var checks := 0
var failures := 0
var paints := 0
var panel: TopView
var host: Stage
var captures := ""


class HUD extends CanvasLayer:
    var top := Control.new()
    var panel := Control.new()
    var bottom := Control.new()
    var screen := Control.new()
    var toast := Control.new()
    var display_face := ThemeDB.fallback_font

    func _init() -> void:
        screen.theme = Theme.new()
        for node in [top, panel, bottom, screen, toast]:
            add_child(node)
            node.hide()

    func navigation_hit(_point: Vector2, _margin: float) -> bool:
        return false

    func sync_camera() -> void:
        pass


class Stage extends Node:
    var face: Font = ThemeDB.fallback_font
    var data := {"name":"Test", "revision":"test", "water_y":-0.1, "fixtures":[], "devices":[], "fps":30, "lamp_count":1}
    var commits: Array = []
    var camera := Rig.new()
    var hud := HUD.new()
    var studio := Control.new()
    var probe := Inspector.new()
    var lamps: Node = self
    var basin: Node = self
    var _hoist: Node
    var _last := 0
    var _rgb := PackedByteArray([0, 0, 0])
    var _latest := PackedByteArray([0, 255, 128, 0])
    var _prior_axes := PackedByteArray()
    var _lift := PackedByteArray()
    var clock := 0.0
    var duration := 20.0
    var building := false
    var orbit: Node

    func _init() -> void:
        var font := FontFile.new()
        var path := "res://content/fonts/ChillRoundGothic_Medium.otf"
        if FileAccess.file_exists(path) and font.load_dynamic_font(path) == OK:
            face = font
            hud.display_face = face
        for node in [camera, hud, studio, probe]:
            add_child(node)
        studio.hide()

    func setup() -> void:
        camera.position = Vector3(0, 12, 24)
        camera.look_at(Vector3.ZERO)
        camera.current = true
        camera.set_process(false)
        probe.setup(self)

    func commit_cues() -> void:
        commits.append(get_node("TopView").export_edits())


func _initialize() -> void:
    _run.call_deferred()


func check(ok: bool, hint: String) -> void:
    checks += 1
    if not ok:
        failures += 1
        push_error(hint)


func _button(at: Vector2, down: bool, key := MOUSE_BUTTON_LEFT, mod := KEY_NONE, double := false) -> void:
    var event := InputEventMouseButton.new()
    event.position = at
    event.global_position = at
    event.button_index = key
    event.pressed = down
    event.double_click = double
    event.shift_pressed = mod == KEY_SHIFT
    event.ctrl_pressed = mod == KEY_CTRL
    event.button_mask = MOUSE_BUTTON_MASK_LEFT if down and key == MOUSE_BUTTON_LEFT else 0
    root.push_input(event, true)
    if down and key in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN]:
        event.pressed = false
        root.push_input(event, true)


func _motion(at: Vector2, mask := MOUSE_BUTTON_MASK_LEFT) -> void:
    var event := InputEventMouseMotion.new()
    event.position = at
    event.global_position = at
    event.button_mask = mask
    root.push_input(event, true)


func _key(code: Key, ctrl := false, shift := false) -> void:
    var event := InputEventKey.new()
    event.keycode = code
    event.pressed = true
    event.ctrl_pressed = ctrl
    event.shift_pressed = shift
    root.push_input(event, true)


func _at(p: Vector2) -> Vector2:
    return panel.canvas.global_position + panel.canvas.screen(p)


func _click(p: Vector2, mod := KEY_NONE) -> void:
    _button(p, true, MOUSE_BUTTON_LEFT, mod)
    _button(p, false, MOUSE_BUTTON_LEFT, mod)


func _drag(a: Vector2, b: Vector2) -> void:
    _button(a, true)
    _motion(b)
    _button(b, false)


func _mount() -> void:
    root.add_child(host)
    host.setup()
    panel = TopView.new()
    host.add_child(panel)
    panel.setup(host)
    check(not panel.visible and not panel.is_processing() and not panel.sheet, "startup is lazy")
    panel.open()
    panel.canvas.draw.connect(func(): paints += 1)


func _safe_rect() -> void:
    var area := panel.sheet.get_global_rect()
    var extent := root.get_visible_rect().size
    check(area.position.x >= 138 and area.position.y >= 60 and area.end.x <= extent.x - 120 \
        and area.end.y <= extent.y - 100, "reserved navigation and transport stay clear")
    check(area.encloses(panel.canvas.get_global_rect()), "canvas is contained")
    check(area.encloses(panel._header.get_global_rect()) and area.encloses(panel._footer.get_global_rect()),
        "header and footer fit")


func _empty() -> void:
    host = Stage.new()
    _mount()
    await process_frame
    _safe_rect()
    check(panel.plan.matches.is_empty() and panel._locate.disabled and panel._commit.disabled, "empty stage")
    panel._place(PackedVector2Array([Vector2.ZERO]))
    check(panel.plan.points.size() == 1 and panel.export_edits().is_empty(), "draft without a probe row")
    panel._history(false)
    check(panel.plan.points.is_empty() and host.probe.selected == -1, "undo the first draft point")
    panel.close()
    host.free()


func _paths() -> void:
    panel._set_tool("line")
    _drag(_at(Vector2(5.4, 3)), _at(Vector2(-5.4, 3)))
    check(panel.selected_ids() == PackedInt32Array([3, 2]), "line order follows drag")
    panel._set_tool("ring")
    _drag(_at(Vector2.ZERO), _at(Vector2(5, 3)))
    check(panel.selected_ids() == PackedInt32Array([1, 3, 2, 0]), "ring starts at north and travels clockwise")
    panel._set_tool("spiral")
    _drag(_at(Vector2.ZERO), _at(Vector2(5, 3)))
    check(panel.selected_ids().size() == 5 and panel.selected_ids()[0] == 4, "spiral includes centre")
    panel._set_tool("lasso")
    _button(_at(Vector2(-1, -1)), true)
    _motion(_at(Vector2(1, -1)))
    _motion(_at(Vector2(1, 1)))
    _motion(_at(Vector2(-1, 1)))
    check(panel.selected_ids().size() == 5, "lasso is still a preview")
    _button(_at(Vector2(-1, -1)), false)
    check(panel.selected_ids() == PackedInt32Array([4]), "lasso commits once on release")
    panel._set_tool("box")


func _synthetic() -> void:
    host = Stage.new()
    for p in [Vector2(-5,-3), Vector2(5,-3), Vector2(-5,3), Vector2(5,3), Vector2.ZERO]:
        var id: int = host.data.fixtures.size()
        host.data.fixtures.append({"name":"喷口 %d" % (id + 1), "id":str(id), "family":"two_axis_jet",
            "position":[p.x, 2.45, p.y], "anchor_position":[p.x, 2.125, p.y], "max_height_m":8.0})
    host.data.devices = [{"id":"lamp", "name":"远灯", "lamp_index":0, "position":[8, -1, 4]}]
    _mount()
    await process_frame
    await process_frame
    _safe_rect()
    var plan := panel.plan
    var canvas := panel.canvas
    check(plan.points.size() == 6 and plan.matches.size() == 6, "jet and lamp share index")
    check(panel._commit.disabled, "original stage cannot submit an empty edit")
    var before := paints
    for i in 8:
        await process_frame
    check(before == paints, "idle view does not repaint points")
    _paths()
    _click(_at(Vector2(-5, -3)))
    check(plan.selected == PackedInt32Array([0]) and host.probe.selected == 0, "click reaches actual stage probe")
    panel._process(0.0)
    check(panel._live.text.contains("0%"), "preserve zero sample")
    _click(_at(Vector2(5, 3)), KEY_SHIFT)
    _click(_at(Vector2(-5, -3)), KEY_CTRL)
    check(panel.selected_ids() == PackedInt32Array([3]) and host.probe.selected == 3, "append and toggle")
    var a := _at(Vector2(-5.5, -3.5))
    var b := _at(Vector2(5.5, -2.5))
    _button(a, true)
    _motion(b)
    check(plan.selected == PackedInt32Array([3]), "no commit during a drag")
    _button(b, false)
    check(plan.selected == PackedInt32Array([0, 1]) and host.probe.selected == 0, "ordered box with one primary")
    _button(a, true)
    _motion(panel.canvas.global_position - Vector2.ONE)
    _button(b, false)
    check(plan.selected == PackedInt32Array([0, 1]), "leaving cancels drag")
    _key(KEY_M)
    _drag(_at(Vector2(-5, -3)), _at(Vector2(-4, -2)))
    var edits := panel.export_edits()
    check(not panel._commit.disabled, "real position edit enables workbench")
    _click(panel._commit.get_global_rect().get_center())
    check(host.commits.size() == 1 and host.commits[0] == edits, "commit button uses host exactly once")
    check(edits.size() == 2 and edits[0].position[1] == 2.125 and plan.base[0] == Vector2(-5, -3),
        "one command per drag preserves stored height and originals")
    _key(KEY_Z, true)
    check(panel.export_edits().is_empty() and panel._commit.disabled, "undo restores both and disables commit")
    _key(KEY_Z, true, true)
    check(panel.export_edits() == edits and not panel._commit.disabled, "redo restores changes and commit")
    panel._commands._edit("mirror_x")
    check(plan.points[1].x < plan.points[0].x and host.data.fixtures[0].position[0] == -5, "mirror leaves source unmodified")
    _key(KEY_Z, true)
    _key(KEY_Z, true)
    var anchor := Vector2(161.0, 110.0)
    var world := canvas.world(anchor)
    var radius := host.camera.radius
    for i in 12:
        _button(canvas.global_position + anchor, true, MOUSE_BUTTON_WHEEL_UP)
    check(canvas.world(anchor).distance_to(world) < 0.0001 and host.camera.radius == radius,
        "stable mouse anchor, no camera zoom leak")
    _key(KEY_HOME)
    _key(KEY_F, true)
    check(panel.search.has_focus(), "search shortcut")
    panel.search.text = "喷口 5"
    panel.search.text_changed.emit(panel.search.text)
    check(plan.current() == 4 and host.probe.selected == 0, "search browses without changing 3D")
    panel._commands._edit("mirror_x")
    check(panel.export_edits().is_empty(), "no edits to hidden search results")
    _key(KEY_ENTER)
    check(plan.selected == PackedInt32Array([4]) and host.probe.selected == 4, "Enter commits exact hit")
    panel.search.text = "missing"
    panel.search.text_changed.emit(panel.search.text)
    _key(KEY_ENTER)
    check(plan.matches.is_empty() and host.probe.selected == 4, "empty query result cannot select a fallback")
    _key(KEY_ESCAPE)
    _key(KEY_ESCAPE)
    _key(KEY_A, true)
    check(plan.selected.size() == 6, "select filtered set")
    _key(KEY_F)
    check(panel.linked and host.camera.target.x == -5 and plan.selected.size() == 6, "linked focus keeps multiselect")
    await process_frame
    _safe_rect()
    host.probe.select_device(5)
    panel._process(0)
    check(panel._primary == 5 and plan.selected.size() == 6, "3D chooses another member")
    _key(KEY_ESCAPE)
    _key(KEY_B)
    canvas.fit()
    _click(_at(Vector2.ZERO))
    host.probe.select_device(3)
    panel._process(0)
    check(plan.selected == PackedInt32Array([3]), "external 3D pick replaces unrelated group")
    for section in ["order", "align", "group", "position", "draft", "image", "layout"]:
        panel._section(section)
        await process_frame
        _safe_rect()
    panel._pick(PackedInt32Array(), false, false)
    _drag(_at(Vector2(-2, -1)), _at(Vector2(2, 1)))
    check(plan.points.size() == 14 and host.probe.selected == -1, "new points have no probe slots")
    check(panel.export_edits().is_empty() and panel._commit.disabled, "pending only cannot be sent")
    panel._pick(PackedInt32Array([0, 6]), false, false)
    panel._move(Vector2(0.25, 1.0))
    await process_frame
    _motion(panel._commit.get_global_rect().get_center(), 0)
    _click(panel._commit.get_global_rect().get_center())
    check(host.commits.size() == 2 and host.commits[1].size() == 1 and host.commits[1][0].id == "0",
        "mixed draft submits only existing devices")
    _key(KEY_DELETE)
    check(plan.points.size() == 13 and panel.export_edits() == host.commits[1],
        "removing pending points retains edited patched positions")
    panel._history(false)
    check(plan.points.size() == 14 and panel.export_edits() == host.commits[1], "undo pending deletion")
    panel._history(true)
    check(plan.points.size() == 13 and panel.export_edits() == host.commits[1], "redo retains patched positions")
    panel._history(false)
    panel._history(false)
    check(panel._commit.disabled and plan.points.size() == 14, "undo last patched edit retains pending points")
    _key(KEY_DELETE)
    check(plan.points.size() == 13 and plan.selected == PackedInt32Array([0]), "delete cannot remove patched devices")
    panel._history(false)
    panel._history(false)
    check(plan.points.size() == 6 and panel.export_edits().is_empty(), "undo pending placements")
    panel._section("")
    await _dimensions_flow()
    _key(KEY_ESCAPE)
    check(not panel.visible and not panel.is_processing() and not panel.is_processing_input(), "closed layer stops")
    host.probe.select_device(2)
    host.probe.search()
    panel.open()
    check(not host.probe.searching and plan.selected == PackedInt32Array([2]), "opening from 3D search restores selection")
    host.probe.clear()
    host.data.fixtures[0].position = [10, 0, 22]
    host.probe.index.setup(host)
    panel._process(0)
    check(plan.selected.is_empty() and plan.undo_stack.is_empty(), "same-count rebind drops old state")
    panel.close()
    host.free()


func _dimensions_flow() -> void:
    var plan := panel.plan
    var tools := panel._commands
    var ids := PackedInt32Array([0, 1, 2, 3])
    panel._pick(ids, false, false)
    panel.canvas.fit()
    var at := _at(plan.points[2])
    _click(at)
    _button(at, true, MOUSE_BUTTON_LEFT, KEY_NONE, true)
    _button(at, false)
    check(panel.linked and plan.selected == ids and host.probe.selected == 2,
        "real click sequence focuses member without losing ordered selection")
    host.probe.select_device(3)
    panel._process(0)
    panel._toggle_link()
    panel._section("dimensions")
    await process_frame
    await process_frame
    _safe_rect()
    check(tools._width.text.to_float() == 10 and tools._depth.text.to_float() == 6
        and tools._pivot.text.contains(plan.label(3)), "authored spans and 3D primary in the strip")
    panel.canvas.fit()
    _click(_at(plan.points[1]))
    check(plan.primary == 1 and plan.selected == ids and host.probe.selected == 1,
        "single click in dimensions switches pivot without reordering")
    panel._row(3, false, false)
    check(plan.primary == 3 and plan.selected == ids and host.probe.selected == 3,
        "roster also switches pivot without reordering")
    panel.canvas.fit()
    var steps := plan.undo_stack.size()
    tools._width.text = "8.25"
    tools._width.text_changed.emit(tools._width.text)
    await process_frame
    check(panel.canvas.dimension_bounds == Rect2(-3.25, -3, 8.25, 6)
        and plan.points == plan.base and panel._commit.disabled, "read-only dimension preview anchored to primary")
    tools._width.text = "-1"
    _click(tools._apply_size.get_global_rect().get_center())
    check(plan.undo_stack.size() == steps and tools._width.has_focus(), "invalid size does not record")
    _key(KEY_ESCAPE)
    check(tools._width.text.to_float() == 10 and panel.canvas.has_focus(), "escape resets uncommitted input")
    tools._width.text = "20"
    _click(tools._apply_size.get_global_rect().get_center())
    check(plan.selected == ids and plan.primary == 3 and host.probe.selected == 3,
        "resizing preserves 3D primary independent of first rank")
    check(plan.points[0] == Vector2(-15, -3) and plan.points[3] == plan.base[3]
        and plan.undo_stack.size() == steps + 1, "one width command keeps the pivot fixed")
    _click(panel._commit.get_global_rect().get_center())
    check(host.commits.size() == 3 and host.commits[-1].size() == 2
        and host.commits[-1][0].position == [-15.0, 2.125, -3.0], "commit changed rows and preserve Y")
    _key(KEY_Z, true)
    check(panel._commit.disabled and plan.primary == 3 and plan.points == plan.base, "undo width and retain pivot")
    _key(KEY_Y, true)
    check(plan.primary == 3 and host.probe.selected == 3 and plan.points[2].x == -15, "redo width with pivot")
    tools._width.text = "8.25"
    tools._depth.text = "4.125"
    tools._depth.grab_focus()
    _key(KEY_ENTER)
    check(plan.selected_bounds().size == Vector2(8.25, 4.125) and plan.points[3] == plan.base[3]
        and plan.undo_stack.size() == steps + 2, "Enter commits exact dual-axis dimensions as one edit")
    _click(tools._same_x.get_global_rect().get_center())
    check(plan.points[0].x == 5 and not tools._width.editable and tools._depth.editable,
        "align X to nonfirst primary, disable only degenerate axis")
    _key(KEY_Z, true)
    _click(tools._same_z.get_global_rect().get_center())
    check(plan.points[0].y == 3 and not tools._depth.editable and tools._width.editable,
        "align Z to primary, preserve X")
    panel._search("喷口 5")
    check(tools._apply_size.disabled and tools._same_x.disabled, "disable sizes when selection is filtered out")
    panel._confirm_match()
    check(plan.primary == 4 and tools._apply_size.disabled, "single point has no span")
    panel._history(false)
    check(plan.query.is_empty() and panel.canvas.primary == 3 and host.probe.selected == 3
        and plan.selected == ids, "history restores a different selection visibly on both views")
    panel._history(false)
    panel._history(false)
    check(plan.points == plan.base and panel.export_edits().is_empty(), "all size edits reversible")
    panel._clear_selection()
    panel._section("")
    panel.canvas.grab_focus()


func _snapshot(path: String) -> void:
    var data = JSON.parse_string(FileAccess.get_file_as_string(path))
    if not data is Dictionary or not data.has("fixtures"):
        check(false, "valid snapshot required")
        return
    host = Stage.new()
    var rig := Waterline.resolve(data, "res://content")
    host.data = data
    host.data.fixtures = rig.fixtures
    host.data.devices = rig.devices
    host.data.water_y = rig.level
    host._latest = Marshalls.base64_to_raw(data.samples).slice(0, rig.fixtures.size() * 4)
    host._rgb = Marshalls.base64_to_raw(data.get("lamps", "")).slice(0, int(data.get("lamp_count", 0)) * 3)
    var started := Time.get_ticks_usec()
    _mount()
    var opened := Time.get_ticks_usec() - started
    await process_frame
    await process_frame
    _safe_rect()
    var plan := panel.plan
    var n := plan.points.size()
    var canvas := panel.canvas
    check(n == host.probe.index.rows.size() and n > 0, "entire probe index")
    var a := canvas.global_position + Vector2(8, 8)
    var b := canvas.global_position + canvas.size - Vector2(8, 8)
    started = Time.get_ticks_usec()
    _drag(a, b)
    var boxed := Time.get_ticks_usec() - started
    check(plan.selected.size() == n and host.probe.selected == plan.selected[0], "full real box and first linked")
    var resized := _whole_show_dimensions()
    await process_frame
    var middle := canvas.global_position + canvas.size * 0.5
    _drag(middle - canvas.size * 0.16, middle + canvas.size * 0.16)
    var timings := PackedInt64Array()
    var frame_start := Time.get_ticks_usec()
    for i in 76:
        var key := MOUSE_BUTTON_WHEEL_UP if i % 12 < 6 else MOUSE_BUTTON_WHEEL_DOWN
        _button(middle, true, key)
        await process_frame
        var end := Time.get_ticks_usec()
        if i >= 4:
            timings.append(end - frame_start)
        frame_start = end
    timings.sort()
    check(canvas.world(canvas.size * 0.5).distance_to(plan.spatial.bounds.get_center()) < 0.001,
        "repeat zoom stays anchored in centre")
    await _capture("%d-plan" % n)
    var t := Time.get_ticks_usec()
    panel.search.text = plan.label(n - 1)
    panel.search.text_changed.emit(panel.search.text)
    var searched := Time.get_ticks_usec() - t
    check(plan.matches.has(n - 1), "last real row is searchable")
    panel._confirm_match()
    check(plan.rank.has(plan.current()) and host.probe.selected == plan.current(), "search -> linked probe")
    panel._search("")
    canvas.fit()
    panel._focus()
    await process_frame
    await _capture("%d-linked" % n)
    check(panel.linked, "linked view")
    print("TOPVIEW_PANEL rows=", n, " probe_and_open_us=", opened, " full_box_us=", boxed, " size_us=", resized,
        " search_us=", searched, " frames=", timings.size(), " zoom_interval_p50_us=", timings[35],
        " p95_us=", timings[68], " display=", DisplayServer.get_name())
    panel.close()
    host.free()


func _whole_show_dimensions() -> int:
    var plan := panel.plan
    var primary := plan.selected[-1]
    host.probe.select_device(primary)
    panel._process(0)
    panel._section("dimensions")
    var width := plan.selected_bounds().size.x * 0.75
    panel._commands._width.text = String.num(width, 6)
    var t := Time.get_ticks_usec()
    panel._commands._resize()
    var elapsed := Time.get_ticks_usec() - t
    var edits := panel.export_edits()
    check(not edits.is_empty() and is_equal_approx(plan.selected_bounds().size.x, width),
        "change the full real selection width")
    check(plan.points[primary] == plan.base[primary] and host.probe.selected == primary,
        "real primary remains fixed in both views")
    var valid := true
    for edit in edits:
        var id: int = edit.row
        if edit.position[1] != plan.heights[id] or edit.position[2] != plan.base[id].y:
            valid = false
    check(valid, "all real rows retain untouched Y and Z")
    panel._history(false)
    check(plan.points == plan.base and panel.export_edits().is_empty() and plan.primary == primary,
        "one undo restores the whole stage")
    panel._section("")
    panel.canvas.fit()
    return elapsed


func _capture(tag: String) -> void:
    if captures.is_empty() or DisplayServer.get_name() == "headless":
        return
    await RenderingServer.frame_post_draw
    var pixels := root.get_texture().get_image()
    check(pixels.save_png(captures.path_join(tag + ".png")) == OK, "save QA image")


func _run() -> void:
    captures = OS.get_environment("WBJ_TOPVIEW_CAPTURE")
    await _empty()
    await _synthetic()
    for path in OS.get_cmdline_user_args():
        await _snapshot(path)
    print("TOPVIEW_PANEL checks=", checks, " failures=", failures)
    quit(1 if failures else 0)
