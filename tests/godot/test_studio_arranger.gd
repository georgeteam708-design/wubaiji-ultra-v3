extends SceneTree
## Exercise the real Control through the local viewport with synthetic tracks.
## No stage assets, project files, workbench, OS input or output devices.
const Arranger := preload("res://studio/arranger.gd")
var _checks := 0
var _failures := 0
var _changed := 0
var _selected := 0
var _panel: Arranger


class Stage extends Node:
    var face: Font = ThemeDB.fallback_font
    var data: Dictionary
    var duration := 24.0
    var clock := 0.0
    var playing := false

    func seek_to(seconds: float) -> void:
        clock = clampf(seconds, 0.0, duration)


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(label)


func _tracks(count: int, clips_per_track: int) -> Array:
    # Duplicate captions deliberately. Export must use stable track and clip IDs.
    var rows := []
    for i in count:
        var clips := []
        for j in clips_per_track:
            clips.append({"id": "clip-%d-%d" % [i, j], "name": "主喷",
                "start": 3.0 + j * 12.0, "duration": 6.0, "rate": 1.25})
        rows.append({"id": "track-%d" % i, "name": "喷泉", "kind": "dmx", "clips": clips})
    return rows


func _mount(data: Dictionary, minimal: bool, duration := 24.0) -> Stage:
    var app := Stage.new()
    app.data = data
    app.duration = duration
    root.add_child(app)
    _panel = Arranger.new()
    app.add_child(_panel)
    _panel.position = Vector2(67, 31)
    _panel.size = Vector2(1100, 240)
    _panel.setup(app)
    _panel.set_minimal(minimal)
    _changed = 0
    _selected = 0
    _panel.changed.connect(func(): _changed += 1)
    _panel.selection_changed.connect(func(): _selected += 1)
    return app


func _button(point: Vector2, down: bool) -> void:
    var event := InputEventMouseButton.new()
    event.position = point
    event.global_position = point
    event.pressed = down
    event.button_index = MOUSE_BUTTON_LEFT
    event.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
    root.push_input(event, true)


func _start_drag(local: Vector2, dx: float) -> Vector2:
    var point := _panel.get_global_transform_with_canvas() * local
    _button(point, true)
    if dx != 0.0:
        for i in 3:
            var step := InputEventMouseMotion.new()
            step.relative = Vector2(dx / 3.0, 0)
            point += step.relative
            step.position = point
            step.global_position = point
            step.button_mask = MOUSE_BUTTON_MASK_LEFT
            root.push_input(step, true)
    return point


func _key(code: Key, ctrl := false) -> void:
    for down in [true, false]:
        var event := InputEventKey.new()
        event.keycode = code
        event.ctrl_pressed = ctrl
        event.pressed = down
        root.push_input(event, true)


func _wheel(local: Vector2, direction: MouseButton, modifier := KEY_NONE, factor := 1.0) -> void:
    for down in [true, false]:
        var event := InputEventMouseButton.new()
        event.position = _panel.get_global_transform_with_canvas() * local
        event.global_position = event.position
        event.button_index = direction
        event.ctrl_pressed = modifier == KEY_CTRL
        event.shift_pressed = modifier == KEY_SHIFT
        event.factor = factor
        event.pressed = down
        root.push_input(event, true)


func _drag(local: Vector2, dx := 0.0, cancel := false) -> void:
    var point := _start_drag(local, dx)
    if cancel:
        _check(_panel.dragging and _panel.selection().get("start", 0.0) > 3.0, "live drag preview")
        _check(_panel.export_edits().is_empty(), "preview stays out of the transfer")
        _key(KEY_ESCAPE)
    _button(point, false)


func _single_edit(label: String) -> Dictionary:
    var edits: Array = _panel.export_edits()
    _check(edits.size() == 1 and _panel.dirty(), label + " exports one changed clip")
    if edits.size() != 1:
        return {}
    var edit: Dictionary = edits[0]
    var selected: Dictionary = _panel.selection()
    var fields := ["track", "clip", "start", "duration", "rate"]
    _check(edit.size() == fields.size() and edit.has_all(fields), label + " transfer fields")
    for key in fields:
        _check(edit.has(key) and selected.get(key) == edit.get(key), label + " selection matches " + key)
    return edit.duplicate()


func _trim(minimal: bool, left: bool) -> void:
    var label := ("minimal " if minimal else "full ") + ("left trim" if left else "right trim")
    var box := _panel.clip_rect(0, 0)
    var edge := box.position.x + 2.0 if left else box.end.x - 2.0
    _drag(Vector2(edge, box.get_center().y), 30.0 if left else -30.0)
    var edit := _single_edit(label)
    if not edit.is_empty():
        _check(edit.duration > 0.0 and edit.duration < 6.0, label + " shortens the clip")
        if left:
            _check(edit.start > 3.0 and is_equal_approx(edit.start + edit.duration, 9.0),
                label + " fixes the end")
        else:
            _check(is_equal_approx(edit.start, 3.0), label + " fixes the start")
    _panel.undo()
    _check(not _panel.dirty() and _panel.export_edits().is_empty(), label + " is one undo step")
    _drag(Vector2(edge, box.get_center().y), box.size.x * (1.5 if left else -1.5))
    _check(is_equal_approx(_panel.selection().get("duration", 0.0), 0.024),
        label + " crossing the other handle retains 24 ms")
    _panel.undo()


func _rates(label: String) -> void:
    for invalid in [0.0, 0.049, 16.001, INF, NAN]:
        _check(not _panel.set_rate(invalid), label + " rejects invalid playback rate")
    _check(not _panel.can_undo() and not _panel.dirty(), label + " rejection leaves no history")
    for value in [0.05, 16.0, 2.5]:
        _check(_panel.set_rate(value) and _panel.selection().get("rate") == value,
            label + " sets playback rate " + str(value))
        _check(not _panel.set_rate(-1.0), label + " rejection after an edit")
        _panel.undo()
        _check(_panel.selection().get("rate") == 1.25 and _panel.export_edits().is_empty(),
            label + " one undo returns to original rate")
        _check(not _panel.set_rate(32.0) and _panel.can_redo(), label + " rejection retains redo")
        _panel.redo()
        _check(_panel.export_edits() == [{"track": "track-0", "clip": "clip-0-0", "start": 3.0,
            "duration": 6.0, "rate": value}], label + " redo preserves rate and timing")
        _panel.undo()


func _exercise(minimal: bool) -> void:
    var label := "minimal" if minimal else "full"
    var source := {"arrangement": {"tracks": _tracks(2, 2)}}
    var app := _mount(source.duplicate(true), minimal)
    await process_frame
    _check(not _panel.dirty() and _panel.export_edits().is_empty(), label + " starts clean")
    var first := _panel.clip_rect(0, 0)
    _check(first.has_area() and Rect2(Vector2.ZERO, _panel.size).encloses(first), label + " visible clip")
    _drag(first.get_center())
    var selected := _panel.selection()
    _check(selected.get("track") == "track-0" and selected.get("clip") == "clip-0-0",
        label + " center selects by identity")
    _check(_selected > 0 and not _panel.dirty(), label + " selection is observable and clean")
    _drag(first.get_center(), 54.0, true)
    _check(_panel.selection() == selected and not _panel.dirty() and not _panel.can_undo(),
        label + " Escape cancels preview without committing on release")
    _rates(label)
    _trim(minimal, true)
    _trim(minimal, false)
    _drag(first.get_center(), -first.get_center().x)
    var clamped := _single_edit(label + " start boundary")
    _check(clamped.get("start") == 0.0 and clamped.get("duration") == 6.0,
        label + " negative movement clamps at zero without shrinking")
    _panel.undo()
    var before := _changed
    _drag(first.get_center(), 60.0)
    var moved := _single_edit(label + " move")
    _check(_changed > before and moved.get("start", 0.0) > 3.0, label + " movement notified")
    _check(moved.get("duration") == 6.0 and moved.get("rate") == 1.25, label + " stable duration and rate")
    _check(_panel.clip_rect(0, 0).position.x > first.position.x, label + " moved rectangle")
    _panel.set_minimal(not minimal)
    _check(_panel.selection().get("clip") == "clip-0-0" and _panel.export_edits() == [moved],
        label + " switching layouts retains selection and edit")
    _panel.undo()
    _check(not _panel.dirty() and _panel.export_edits().is_empty(), label + " undo reaches snapshot")
    _panel.redo()
    _check(_panel.dirty() and _panel.export_edits() == [moved], label + " redo restores same edit")
    _panel.mark_saved()
    _check(not _panel.dirty() and _panel.export_edits() == [moved], label + " save retains snapshot delta")
    _panel.undo()
    _check(_panel.dirty() and _panel.export_edits().is_empty(), label + " undo across save point")
    _panel.redo()
    _check(not _panel.dirty() and _panel.export_edits() == [moved], label + " redo to save point")
    _drag(_panel.clip_rect(1, 1).get_center(), -45.0)
    var both: Array = _panel.export_edits()
    _check(_panel.dirty() and both.size() == 2 and both.has(moved), label + " exports both tracks")
    _check(_panel.selection().get("track") == "track-1" and _panel.selection().get("clip") == "clip-1-1",
        label + " edits second track despite duplicate captions")
    _panel.undo()
    _drag(_panel.clip_rect(0, 0).get_center(), 24.0)
    var branch := _single_edit(label + " replacement")
    _panel.redo()
    _check(branch != moved and _panel.export_edits() == [branch], label + " new edit discards stale redo")
    _check(app.data == source, label + " snapshot untouched")
    app.free()


func _navigation(minimal: bool) -> void:
    var app := _mount({"arrangement": {"tracks": _tracks(2, 2)}}, minimal)
    var other := Control.new()
    other.focus_mode = Control.FOCUS_ALL
    app.add_child(other)
    var received: Array[Key] = []
    other.gui_input.connect(func(event: InputEvent):
        if event is InputEventKey and event.pressed and event.ctrl_pressed:
            received.append(event.keycode))
    await process_frame
    var box := _panel.clip_rect(0, 0)
    _drag(box.get_center(), 30.0)
    var saved: Array = _panel.export_edits()
    _check(_panel.has_focus() and saved.size() == 1, "clip drag transfers keyboard focus")
    other.grab_focus()
    _key(KEY_Z, true)
    _check(received == [KEY_Z] and _panel.export_edits() == saved, "other control receives Ctrl+Z")
    _panel.grab_focus()
    _key(KEY_Z, true)
    _check(_panel.can_redo() and not _panel.dirty(), "focused Ctrl+Z reverts move")
    other.grab_focus()
    _key(KEY_Y, true)
    _check(received == [KEY_Z, KEY_Y] and not _panel.dirty(), "other control receives Ctrl+Y")
    _panel.grab_focus()
    _key(KEY_Y, true)
    _check(_panel.export_edits() == saved and _panel.dirty(), "focused Ctrl+Y replays move")
    _key(KEY_Z, true)
    _wheel(box.get_center(), MOUSE_BUTTON_WHEEL_UP, KEY_CTRL)
    var zoomed := _panel.clip_rect(0, 0)
    _check(zoomed.size.x > box.size.x and zoomed.get_center().is_equal_approx(box.get_center()),
        "Ctrl+wheel zooms around the pointer")
    _drag(_panel.clip_rect(1, 1).get_center())
    _check(_panel.selection().get("clip") == "clip-1-1", "zoomed hit follows the second track")
    _wheel(zoomed.get_center(), MOUSE_BUTTON_WHEEL_DOWN, KEY_SHIFT)
    var shifted := _panel.clip_rect(0, 0)
    _check(shifted.position.x < zoomed.position.x and shifted.size == zoomed.size,
        "Shift+wheel pans without zooming or scrolling vertically")
    _drag(shifted.get_center())
    _check(_panel.selection().get("clip") == "clip-0-0" and not _panel.dirty(),
        "same clip remains selectable at its new screen position")
    var position := _start_drag(shifted.get_center(), 45.0)
    _check(_panel.dragging and _panel.selection().get("start", 0.0) > 3.0, "preview active before hiding")
    _panel.hide()
    _check(not _panel.dragging and not _panel.is_processing(), "hiding cancels drag and playhead updates")
    _button(position, false)
    _panel.show()
    _check(_panel.selection().get("start") == 3.0 and not _panel.dirty() and _panel.can_redo(),
        "release while hidden cannot commit a preview or discard redo")
    app.free()


func _video() -> void:
    var tracks := _tracks(1, 2)
    tracks[0].kind = "video"
    for item in tracks[0].clips:
        item.start += 60.0
    var app := _mount({"start_s": 60.0, "arrangement": {"tracks": tracks}}, false)
    await process_frame
    var first := _panel.clip_rect(0, 0)
    _drag(Vector2(first.get_center().x, 13.0))
    _check(is_equal_approx(app.clock, 6.0), "ruler seeks relative to the preview start")
    _drag(first.get_center(), first.size.x * 1.5)
    _check(not _panel.can_undo() and not _panel.dirty(), "video clips cannot overlap")
    _drag(first.get_center(), first.size.x * 0.5)
    _check(_panel.dirty() and is_equal_approx(_panel.selection().get("start", 0.0), 66.0),
        "video edit exports absolute project time")
    app.free()


func _project_end() -> void:
    # The preview includes time beyond the project's 24-hour edit limit.
    var tracks := _tracks(1, 1)
    tracks[0].clips[0].start = 86391.0
    var app := _mount({"start_s": 86388.0, "arrangement": {"tracks": tracks}}, false)
    await process_frame
    var box := _panel.clip_rect(0, 0)
    _drag(box.get_center(), box.size.x)
    var moved := _single_edit("24-hour move")
    _check(moved.get("start") == 86394.0 and moved.get("duration") == 6.0,
        "moving beyond 86400 preserves duration and clamps the end")
    _panel.undo()
    _drag(Vector2(box.end.x - 2.0, box.get_center().y), box.size.x)
    var trimmed := _single_edit("24-hour trim")
    _check(trimmed.get("start") == 86391.0 and trimmed.get("duration") == 9.0,
        "extending beyond 86400 preserves start and clamps the end")
    _panel.undo()
    _check(not _panel.dirty() and _panel.export_edits().is_empty(), "revert project boundary edits")
    app.free()


func _unsorted_lane() -> void:
    var tracks := _tracks(1, 3)
    var items: Array = tracks[0].clips
    items[0].start = 17.0
    items[1].start = 0.0
    items[1].duration = 23.0
    items[2].start = 7.0
    var app := _mount({"arrangement": {"tracks": tracks}}, false)
    await process_frame
    _panel.size = Vector2(900.0, 192.0)
    var point := _panel.clip_rect(0, 2).get_center()
    _drag(point)
    _check(_panel.selection().get("clip") == "clip-0-2", "time order does not change source identity")
    _check(_panel.selection_name() == "主喷", "toolbar reads the selected name")
    var gap := Vector2(_panel.clip_rect(0, 2).end.x + 40, point.y)
    for i in 10:
        _wheel(gap, MOUSE_BUTTON_WHEEL_UP, KEY_CTRL)
    _drag(gap)
    _check(_panel.selection().get("clip") == "clip-0-1",
        "long clip spanning both viewport edges survives nested clips")
    _check(_panel.set_rate(1.5), "edit indexed item")
    var output := _panel.export_edits()
    output[0].rate = 14.0
    var current := _panel.selection()
    current.rate = 7.0
    _check(_panel.selection().rate == 1.5, "callers cannot mutate edit history through returned dictionaries")
    _panel.undo()
    _check(_panel.selection().rate == 1.25 and not _panel.dirty(), "undo restores original indexed item")
    app.free()


func _large_show() -> void:
    var large := _mount({"arrangement": {"tracks": _tracks(512, 8)}}, false, 96.0)
    await process_frame
    _drag(_panel.clip_rect(0, 0).get_center(), 18.0)
    var edit := _single_edit("512 tracks / 4096 clips")
    _check(edit.get("clip") == "clip-0-0" and edit.get("track") == "track-0", "sparse export on a large show")
    _panel.undo()
    _check(_panel.export_edits().is_empty() and not _panel.dirty(), "large show undo")
    _wheel(_panel.size * 0.5, MOUSE_BUTTON_WHEEL_DOWN, KEY_NONE, 512.0)
    var last := _panel.clip_rect(511, 7)
    _check(Rect2(Vector2.ZERO, _panel.size).encloses(last), "last track reachable by scrolling")
    _drag(last.get_center(), -18.0)
    var tail := _single_edit("last visible clip")
    _check(tail.get("clip") == "clip-511-7" and tail.get("track") == "track-511",
        "scroll preserves source indices")
    large.free()


func _run() -> void:
    var script: Script = Arranger
    if not script.can_instantiate():
        push_error("Studio arranger did not compile")
        quit(1)
        return
    for data in [{}, {"arrangement": {"tracks": []}}, {"arrangement": {"tracks": _tracks(1, 0)}}]:
        var empty := _mount(data, false)
        await process_frame
        _drag(Vector2(510, 77), 30.0)
        _panel.undo()
        _panel.redo()
        _check(not _panel.set_rate(1.5), "a rate requires a selection")
        _check(_panel.selection().is_empty() and not _panel.dirty() and _panel.export_edits().is_empty(),
            "legacy or empty preview cannot create a phantom edit")
        empty.free()
    await _exercise(false)
    await _exercise(true)
    await _navigation(false)
    await _navigation(true)
    await _video()
    await _project_end()
    await _unsorted_lane()
    await _large_show()
    print("STUDIO_ARRANGER checks=", _checks, " failures=", _failures)
    quit(1 if _failures else 0)
