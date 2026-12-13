extends "test_score_edits.gd"
## Run after tools.stage_content with --headless --audio-driver Dummy --path game
## --script <absolute test path> -- --linked --mute --balanced. No outgoing ticket.


func _run() -> void:
    var args := OS.get_cmdline_user_args()
    if not args.has("--linked") or not args.has("--mute") or args.has("--return-id"):
        quit(2)
        return
    _view.size = Vector2i(1280,720)
    _view.size_2d_override = Vector2i(1600,900)
    _view.size_2d_override_stretch = true
    _view.handle_input_locally = true
    root.add_child(_view)
    _view.notify_mouse_entered()
    _app = Host.new()
    var i := args.find("--fixture-root")
    if i >= 0 and i+1 < args.size():
        _app.fixture_root = args[i+1]
    _view.add_child(_app)
    if _check(_app._ready_for_input, "demo loaded"):
        if _app.playing: _app.toggle_play()
        await _exercise()
    _view.notify_mouse_exited()
    _view.free()
    print("SCORE INTEGRATION checks=", _checks, " errors=", _errors)
    quit(1 if _errors else 0)


func _layout_shortcut() -> void:
    for down in [true, false]:
        var event := InputEventKey.new()
        event.keycode = KEY_M
        event.ctrl_pressed = true
        event.shift_pressed = true
        event.pressed = down
        _view.push_input(event, true)


func _sculpt() -> void:
    var score := _app.score
    var timeline := score.arranger
    var vault := score.vault
    var tool := vault.sculpt
    var point := timeline.global_position + timeline.clip_rect(0,1).get_center()
    _hover(point, timeline)
    for down in [true, false]:
        var event := InputEventMouseButton.new()
        event.position = point
        event.global_position = point
        event.ctrl_pressed = true
        event.button_index = MOUSE_BUTTON_LEFT
        event.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
        event.pressed = down
        _view.push_input(event, true)
    var before := timeline.selected_clips()
    var baseline := timeline.export_edits()
    var library := vault.export_changes().duplicate(true)
    _check(before.size() == 2, "Ctrl-click adds a second clip")
    _click(vault._tabs[2])
    await _enter(tool._fields.shift_ms, "125")
    await _enter(tool._fields.stagger_ms, "250")
    await _enter(tool._fields.fade_in_ms, "300")
    await _enter(tool._fields.rate_cent, "75")
    _click(tool._action)
    _check(tool.has_preview() and timeline.export_edits() == baseline, "preview keeps source timing")
    _key(KEY_ESCAPE)
    _check(score.visible and not tool.has_preview() and timeline.export_edits() == baseline, "cancel preview only")
    _click(tool._action)
    _click(tool._action)
    var committed := timeline.export_edits()
    _check(not tool.has_preview() and committed.size() == 2, "commit both timing changes")
    if committed.size() == 2 and before.size() == 2:
        for i in 2:
            _check(committed[i].clip == before[i].clip and committed[i].rate == 0.75
                and committed[i].get("fade_in") == 0.3
                and is_equal_approx(committed[i].start, before[i].start + 0.125 + i * 0.25), "stagger in order")
    _key(KEY_Z, true)
    _check(timeline.export_edits() == baseline and timeline.selected_clips() == before
        and vault.export_changes() == library, "sculpt undo preserves saved effect and selected clips")
    _key(KEY_Y, true)
    _check(timeline.export_edits() == committed and vault.export_changes() == library, "redo full timing batch")
    _click(score._buttons.Undo)
    _check(timeline.export_edits() == baseline, "timeline undo restores pre-sculpt state")
    _click(vault._tabs[0])


func _drag_title() -> void:
    var score := _app.score
    var timeline := score.arranger
    var source := timeline.selection()
    var title := score._name.text
    var prior := timeline.export_edits()
    var rect := timeline.clip_rect(0,0)
    for side in [0, -1, 1]:
        var point := timeline.global_position + rect.get_center()
        point.x += (rect.size.x * 0.5 - 2.0) * side
        var end := point + Vector2(-14.0 if side == 1 else 14.0, 0)
        _hover(point, timeline)
        _mouse(point, true)
        var selection := score.vault.sculpt._selection.duplicate(true)
        _hover(end, timeline, true)
        var live := timeline.selection()
        var expected := "%.3f s  ·  %.3f s" % [live.start, live.duration]
        _check(live != source and score._name.text.contains(expected), "title follows move and trim while held")
        _check(timeline.export_edits() == prior and score.vault.sculpt._selection == selection,
            "drag preview stays out of project and sculpt")
        if side == 0:
            _hover(point, timeline, true)
            end = point
        elif side < 0:
            _key(KEY_ESCAPE)
        else:
            timeline.release_focus()
        _mouse(end, false)
        _check(score.visible and score._name.text == title and timeline.selection() == source,
            "return, escape and focus loss restore title")
        _check(timeline.export_edits() == prior, "cancelled preview leaves prior edits untouched")
    _slide(timeline.global_position + Vector2(rect.end.x - 2, rect.get_center().y), -14.0)
    var committed := timeline.selection()
    var new_title := score._name.text
    _check(committed.duration < source.duration and new_title.contains("%.3f s" % committed.duration),
        "release commits the displayed duration")
    _key(KEY_Z, true)
    _check(score._name.text == title and timeline.export_edits() == prior, "undo restores timing and dirty flag")
    _key(KEY_Y, true)
    _check(score._name.text == new_title and timeline.selection() == committed, "redo restores title")
    _key(KEY_Z, true)


func _exercise() -> void:
    var top := _app.hud.top
    var plan := _app.plan
    var score := _app.score
    var vault := score.vault
    var timeline := score.arranger
    _click(top.get_node("Plan"))
    await process_frame
    await process_frame
    _click(plan._categories.jet)
    _key(KEY_A, true)
    var selection := plan.selected_ids()
    var targets := []
    for id in selection:
        targets.append(_app.probe.index.rows[id].source.id)
    _check(targets.size() == _app.data.fixtures.size() and targets.size() > 1, "select all nozzles")
    _click(top.get_node("Score"))
    _check(not plan.visible and score.visible, "open timeline from plan")
    await create_timer(0.25).timeout
    _click(timeline, timeline.global_position + timeline.clip_rect(0,0).get_center())
    var original := timeline.selection()
    _drag_title()
    _click(score._buttons.Faster)
    var rate := timeline.selection()
    _check(rate.get("rate", 0) > original.get("rate", 0), "speed up a source clip")
    _click(score._buttons.Minimal)
    await create_timer(0.25).timeout
    _drag_title()
    _click(vault._library.get_node("New"))
    var title := vault.desk.title
    _check(title.has_focus(), "new effect focuses the title")
    var before := title.text
    _key(KEY_N, false, 110)
    await process_frame
    _check(title.text == "n", "type into the title")
    _key(KEY_Z, true)
    await process_frame
    _check(title.text == before and timeline.selection() == rate, "text undo stays in the title")
    _key(KEY_Y, true)
    await process_frame
    _check(title.text == "n", "text redo")
    for key in [KEY_SPACE, KEY_H, KEY_B]:
        _key(key, true)
        _check(not _app.playing and not _app.building and score.visible, "modified key kept out of stage")
    _layout_shortcut()
    if not _check(score.visible and score.minimal and not _app.orbit, "title editing blocks view shortcuts"):
        await create_timer(0.25).timeout
        return
    _click(vault.desk.get_node("Preset0"))
    var scene := vault.desk.current()
    _check(scene.fixture_ids == targets, "retain ordered targets on creation")
    _key(KEY_Z, true)
    _check(vault.desk.current().channel_values != scene.channel_values, "undo preset")
    _check(timeline.selection() == rate, "composer undo leaves the timeline intact")
    _key(KEY_Y, true)
    _check(vault.desk.current().channel_values == scene.channel_values, "redo preset")
    _click(vault.desk.get_node("New"))
    await _sculpt()
    _click(vault._brush)
    var gap := Vector2(timeline._x(27.0), timeline.clip_rect(0,0).get_center().y)
    _slide(timeline.global_position + gap, 38)
    var strokes := timeline.export_strokes()
    _check(strokes.size() == 1 and strokes[0].payload.fixture_ids == targets, "paint on all selected devices")
    _check(score._buttons.Rate.disabled and score._buttons.Faster.disabled and score._buttons.Slower.disabled,
        "pending strokes have no editable source playback rate")
    _key(KEY_Z, true)
    _check(timeline.export_strokes().is_empty() and vault.dirty(), "undo stroke leaves stored effect")
    _key(KEY_Y, true)
    _check(timeline.export_strokes() == strokes, "redo keeps ordered targets")
    _key(KEY_ESCAPE)
    _check(not score.visible and score.dirty(), "close keeps draft")
    _click(top.get_node("Plan"))
    _check(plan.selected_ids() == selection, "preserve selection on return")
    _layout_shortcut()
    _check(score.visible and not plan.visible and not score.minimal, "shortcut switches layouts without overlap")
    _check(vault._fixtures == targets, "shortcut retains ordered targets")
    _layout_shortcut()
    await create_timer(0.25).timeout
    _click(vault._library.get_node("New"))
    _key(KEY_ESCAPE)
    _key(KEY_ESCAPE)
    _check(vault._fixtures == targets and _app.probe.selected == selection[0],
        "leaving title editing never clears the stage selection")
    if score.visible: _key(KEY_ESCAPE)
    _check(not plan.visible and not score.visible and not _app.camera._input_blocked, "return to stage")
