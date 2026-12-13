extends SceneTree
## Exercise native Controls only through a private, headless viewport.
const Vault := preload("res://composer/vault.gd")
const Model := preload("res://composer/vault_model.gd")
const DMX := {"id": "t", "kind": "dmx"}
var _vault: Vault
var _checks := 0
var _failed := 0
var _brush := {}
var _launches := []
var _ends := []
var _previews := []
var _edits := 0


class ProbeIndex extends RefCounted:
    var rows := [{"kind": "jet", "source": {"id": "f1"}}, {"kind": "lamp", "source": {"id": "f2"}}]
    var reads := 0

    func read(index: int) -> Dictionary:
        reads += 1
        return {"color": Color8(0, 42, index * 50), "level": 0.0}


class Stage extends Node:
    var face := ThemeDB.fallback_font
    var data := {}
    var probe := {"index": ProbeIndex.new(), "selected": -1}


class Target extends Control:
    var received := {}

    func _can_drop_data(_point: Vector2, data: Variant) -> bool:
        return data is Dictionary and data.get("kind") == "vault"

    func _drop_data(_point: Vector2, data: Variant) -> void:
        received = data


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, info: String) -> void:
    _checks += 1
    if not ok:
        push_error(info)
        _failed += 1


func _snapshot(count: int) -> Dictionary:
    var rows := []
    for i in count:
        rows.append({"id": "s%d" % i, "name": "海湾 %04d" % i, "category": "水景" if i % 2 else "灯光",
            "trigger_mode": "flash" if i == 1 else ("solo" if i == 2 else "latch"),
            "solo_group": "pool", "fixture_ids": ["f1"], "preset_id": "", "color": "",
            "channels": [[2, 1, i % 256]], "channel_values": {"pump": i % 256, "R": 0, "G": 64},
            "macro_values": {"macro_1": 0.65}, "macro_envelopes": {}, "duration_s": 4.0})
    return {"entries": rows, "bpm": 90.0}


func _model_checks() -> void:
    var model := Model.new()
    var source := _snapshot(8192)
    source.protected_ids = ["s4"]
    model.load_snapshot(source)
    _check(not model.can_remove("s4") and not model.remove("s4") and not model.dirty(), "protect existing references")
    _check(model.count() == 8192 and model.pages() == 547, "large catalogue paging")
    _check(model.save({}) == "", "refuse to overflow the supported catalogue")
    model.filter_by("Bay", "")
    _check(model.slot(0).is_empty() and model.pages() == 1, "empty page")
    model.filter_by("  S8191 ", "水景")
    _check(model.slot(0).id == "s8191" and not model.slot(1), "exact group and case-folded id search")
    model.filter_by("", "")
    _check(model.slot(14).id == "s14" and not model.slot(15), "exactly 15 slots")
    model.trigger("s0", 35)
    model.trigger("s1", 45)
    _check(model.preview().channels == [[2, 1, 1]], "overlap picks highest level")
    model.trigger("s1", 60)
    _check(model.expire(115) == 130 and model.active.size() == 2, "70 ms pulse can be retriggered")
    _check(not model.expire(130) and model.active.keys() == ["s0"], "only pulse expires")
    model.trigger("s2", 150)
    _check(model.active.keys() == ["s0", "s2"], "solo leaves latched controls alone")
    model.trigger("s0", 152)
    model.save({"id": "s3", "trigger_mode": "solo"}, true)
    model.trigger("s3", 154)
    _check(model.active.keys() == ["s3"], "mutually exclusive solo group")
    model.undo()
    model.trigger("s2", 159)
    model.trigger("s2", 160)
    _check(not model.active, "click again releases")
    var before: Dictionary = source.entries[27].duplicate(true)
    var after := before.merged({"name": "改名"}, true)
    model.save(after, true)
    _check(model.export_changes() == {"upsert": [{"id": "s27", "name": "改名"}], "remove": []},
        "a rename does not resend captured channels or envelopes")
    _check(model.page == 1 and model.slot(12).name == "改名", "reveal updated item")
    _check(model.undo() and not model.dirty() and model.redo(), "reversible replace")
    model.mark_saved()
    _check(not model.dirty() and model.undo() and model.dirty(), "undo across savepoint")
    _check(model.redo() and not model.dirty(), "recover savepoint")
    model.remove("s27")
    _check(model.export_changes().remove == ["s27"], "removal by identity")
    _check(model.undo() and model.slot(12).name == "改名", "restore original order")
    _check(source.entries[27] == before, "source snapshot unchanged")
    _check(not model.set_option("duration", INF) and not model.set_option("hold_mode", "bad"), "reject invalid options")
    model.set_option("duration", 0.025)
    model.set_option("unit", "beats")
    _check(model.seconds() == 0.024, "24 ms minimum after beat conversion")
    for track in [{}, DMX.merged({"is_folder": true}), DMX.merged({"is_audio_mod": true}),
            {"kind": "audio", "id": "other"}]:
        _check(not model.stroke(track, 1, 2, [], true), "only place on writable DMX tracks")


func _captures() -> void:
    var capture := preload("res://composer/capture.gd").new()
    var devices := ProbeIndex.new()
    var patch := {"profiles": [{"pump": 0, "B": 3}, {"dimmer": 0, "B": 3}],
        "fixtures": [["f1", 1, 7, 0], ["f2", 2, 7, 1]]}
    capture.setup({"capture": JSON.parse_string(JSON.stringify(patch))})
    var snapshot := capture.stage(devices, [])
    _check(snapshot.channels == [[1, 7, 0], [1, 10, 0], [2, 7, 255], [2, 10, 50]],
        "capture keeps per-device RGB and explicit zeros on another universe")
    var edit := snapshot.merged({"channel_values": snapshot.channel_values.merged({"pump": 91}, true)}, true)
    capture.reconcile(snapshot, edit)
    _check(edit.channels == [[1, 7, 91], [1, 10, 0], [2, 7, 255], [2, 10, 50]],
        "editing pressure preserves individual blue levels")
    _check(snapshot.channels[0][2] == 0, "reconciliation does not change its source")
    _check(capture.stage(devices, ["missing"]).is_empty(), "missing target never broadens selection")
    var model := Model.new()
    model.load_snapshot({"entries": [
        {"id": "a", "fixture_ids": ["f1"], "channel_values": {"pump": 17, "B": 120}, "channels": [[1, 10, 0]]},
        {"id": "b", "fixture_ids": ["f2"], "channel_values": {"B": 88}},
    ]})
    model.trigger("a", 1)
    model.trigger("b", 2)
    var mixed := capture.active(model)
    _check(mixed.fixture_ids == ["f1", "f2"], "active captures preserve target order")
    _check(mixed.channels == [[1, 7, 17], [1, 10, 0], [2, 10, 88]], "explicit values override aggregate controls")
    capture.setup({})
    _check(not capture.stage(devices, []).channels, "legacy snapshot fallback never invents a channel patch")


func _point(widget: Control, p := Vector2.INF) -> Vector2:
    return widget.get_global_transform_with_canvas() * (widget.size * 0.5 if p == Vector2.INF else p)


func _button(p: Vector2, down: bool, code := MOUSE_BUTTON_LEFT) -> void:
    var event := InputEventMouseButton.new()
    event.position = p
    event.global_position = p
    event.button_index = code
    event.pressed = down
    event.button_mask = MOUSE_BUTTON_MASK_LEFT if down and code == MOUSE_BUTTON_LEFT else 0
    root.push_input(event, true)


func _move(p: Vector2, delta: Vector2) -> void:
    var event := InputEventMouseMotion.new()
    event.position = p
    event.global_position = p
    event.relative = delta
    event.button_mask = MOUSE_BUTTON_MASK_LEFT
    root.push_input(event, true)


func _key(code: Key, ctrl := false) -> void:
    for pressed in [true, false]:
        var event := InputEventKey.new()
        event.keycode = code
        event.pressed = pressed
        event.ctrl_pressed = ctrl
        root.push_input(event, true)


func _click(path: String) -> void:
    var point := _point(_vault.get_node(path))
    _button(point, true)
    _button(point, false)


func _slot(index: int, button := MOUSE_BUTTON_LEFT) -> void:
    var p := _point(_vault.grid, _vault.grid.slot_rect(index).get_center())
    _button(p, true, button)
    _button(p, false, button)


func _bounds() -> void:
    var area := Rect2(Vector2.ZERO, _vault.size)
    var taken := {}
    for group in [_vault, _vault.get_node("Library"), _vault.desk, _vault.sculpt]:
        for widget in group.get_children():
            if not widget is Control or not widget.is_visible_in_tree() or widget in [
                    _vault.get_node("Library"), _vault.desk, _vault.sculpt]:
                continue
            var rect: Rect2 = widget.get_global_rect()
            rect.position -= _vault.get_global_rect().position
            _check(area.encloses(rect), "%s visible at width %d: %s" % [widget.name, area.size.x, rect])
            for other in taken:
                if rect.intersects(taken[other]):
                    _check(false, "%s %s overlaps %s %s" % [widget.name, rect, other, taken[other]])
            taken[widget.name] = rect


func _exercise_library(stage: Stage) -> void:
    _check(not _vault.dirty() and _vault.export_vault().entries == stage.data.vault.entries, "stage loaded")
    _check(not _vault.make_stroke(DMX, 1, 2), "brush disabled by default")
    _click("Brush")
    _check(_brush.get("kind") == "brush" and _brush.name == "制作效果", "blank paint arm")
    _vault.set_fixture_ids(["f1"])
    _check(_vault.make_stroke(DMX, 1.024, 1).payload.fixture_ids == ["f1"], "reverse 24 ms paint")
    _check(not _vault.make_stroke(DMX, 0, 0.0239) and not _vault.make_stroke(DMX, NAN, 4), "short or invalid rejected")
    _slot(0)
    _check(_vault.model.selected == "s0" and _brush.kind == "vault", "click selects stamp")
    _check(_previews.back().channel_values.pump == 0, "zero channel stays active")
    _click("Library/Unit")
    _click("Library/Hold")
    _click("Library/Live")
    _check(is_equal_approx(_brush.duration, 4.0 * 60 / 90) and _brush.hold_mode == "last_frame", "seconds from BPM")
    _check(_brush.fade_out == 0 and not _brush.live, "holds disable outgoing fade")
    var stroke := _vault.make_stroke(DMX, 3.1, 3.0)
    _check(stroke.track == "t" and is_equal_approx(stroke.payload.fade_in, 0.05), "short painted fade clips to half")
    _check(_vault.make_stroke(DMX, 3, 4, true).payload.kind == "brush", "Alt forces blank brush")
    _click("Library/Next")
    _check(_vault.model.slot(0).id == "s15", "page button")
    _check(not _vault.remove_selected(), "cannot delete invisible selection from another page")
    _click("Library/Previous")
    _slot(1)
    _check(_vault.model.active.has("s1"), "flash on")
    await create_timer(0.13).timeout
    _check(not _vault.model.active.has("s1") and _vault.model.active.has("s0"), "flash timeout independent of latch")
    _click("Library/Release")
    _check(not _vault.model.active, "release")
    _click("Library/Capture")
    _check(_vault.dirty() and stage.probe.index.reads == 1, "capture reads selected stage device once")
    var stored: Dictionary = _vault.export_changes().upsert[0]
    _check(stored.channel_values == {"R": 0, "G": 42, "B": 0, "pump": 0} and stored.fixture_ids == ["f1"],
        "capture uses raw stage sample, including black")
    _click("Undo")
    _check(not _vault.dirty(), "undo capture")
    _click("Redo")
    _check(_vault.dirty(), "redo capture")
    _click("Library/Remove")
    _check(not _vault.dirty() and _edits == 4, "delete new row leaves no transfer")
    _click("Library/Previous")
    _check(stage.probe.index.reads == 1, "no idle sampling")


func _exercise_desk() -> void:
    _slot(0, MOUSE_BUTTON_RIGHT)
    _check(_vault.desk.visible and _vault.desk.title.text == "海湾 0000", "right click opens same scene")
    _click("Desk/Preset1")
    var data := _vault.desk.current()
    _check(data.channel_values.G == 165 and data.channel_values.pump == 240 and data.macro_values.macro_3 == 0.35,
        "starter recipe")
    _click("Undo")
    _check(_vault.desk.current().channel_values.G == 64 and not _vault.dirty(), "local undo isolates draft")
    _click("Redo")
    _click("Desk/Lock")
    _vault.desk.set_quick({"motor_x": 243, "pump": 0})
    _check(not _vault.desk.current().channel_values.has("motor_x") and _vault.desk.current().channel_values.pump == 0,
        "lock only guards base pose")
    _click("Desk/Highlight")
    _check(_previews.back().channel_values.dimmer == 255, "temporary highlight")
    _click("Desk/Highlight")
    _check(_previews.back().channel_values.dimmer == 220, "restore highlight")
    var pump := _vault.desk.get_node("pump") as Control
    var point := _point(pump)
    _button(point, true)
    _move(point + Vector2(20, 0), Vector2(20, 0))
    _button(point + Vector2(20, 0), false)
    _check(_vault.desk.current().channel_values.pump > 0, "drag numeric fader")
    _key(KEY_Z, true)
    _check(_vault.desk.current().channel_values.pump == 0, "one history step per gesture")
    _vault.desk.title.text = "新名称"
    _click("Desk/Update")
    _check(_vault.export_changes().upsert[0].name == "新名称" and _vault.model.selected == "s0", "update existing scene")
    _click("Undo")
    _check(not _vault.dirty(), "undo saved effect")
    _click("Library/New")
    _click("Desk/Preset0")
    _click("Desk/New")
    _check(_vault.model.count() == 19 and _vault.model.scene(_vault.model.selected).name == "涟漪", "new recipe")
    _click("Undo")
    _check(not _vault.dirty(), "creation reversible")
    _vault.edit_scene("s0")
    _vault.desk.set_quick({"pump": 117})
    _click("Desk/New")
    _check(_vault.model.scene(_vault.model.selected).channels == [[2, 1, 117]],
        "save as carries the changed fader to the captured address")
    _check(_vault.model.scene("s0").channels == [[2, 1, 0]], "save as retains original capture")
    _click("Undo")
    _check(not _vault.dirty(), "undo removes only the edited copy")


func _sculpt_bridge() -> void:
    var selection := [{"track": "water", "clip": "show", "start": 2.0, "duration": 4.0, "rate": 1.0}]
    _vault.set_selection(selection)
    _click("Tab2")
    var proposal := {"shift_ms": -500, "stagger_ms": 0, "alternate": false, "curve": "exp",
        "fade_in_ms": 0, "fade_out_ms": null, "rate_cent": 125}
    _check(_vault.sculpt.preview_manual(proposal), "manual proposal without a provider")
    _check(not _vault.sculpt.commit_preview() and _vault.sculpt.has_preview(), "cannot discard edit without listener")
    var batches := []
    _vault.sculpt_committed.connect(func(edits): batches.append(edits))
    _check(_vault.sculpt.commit_preview() and batches.size() == 1, "one batch crosses the bridge")
    var edit: Dictionary = batches[0][0]
    _check(edit.start == 1.5 and edit.rate == 1.25 and edit.fade_in == 0 and edit.curve == "exp",
        "typed timing, fade, rate and curve reach host")
    _check(_vault.sculpt.preview_manual(proposal), "reopen preview")
    _vault.set_selection([])
    _check(not _vault.sculpt.has_preview() and not _vault.sculpt.commit_preview(), "selection change invalidates preview")
    _click("Tab0")


func _drag(target: Target) -> void:
    _vault.model.page = 0
    var start := _point(_vault.grid, _vault.grid.slot_rect(0).get_center())
    var mid := start + Vector2(13, 0)
    var end := _point(target)
    _button(start, true)
    _move(mid, mid - start)
    _check(not _vault.dragging, "moving within tile is not a drag")
    _move(end, end - mid)
    _check(_vault.dragging and _launches.size() == 1, "native drag begins outside threshold")
    _move(end + Vector2.ONE, Vector2.ONE)
    _button(end + Vector2.ONE, false)
    _check(not _vault.dragging and _ends == [true], "native drag end")
    _check(_launches.size() == 1 and target.received == _launches[0] and target.received.id == "s0",
        "drop target received complete payload")
    _check(not _vault.model.active and not _vault.dirty(), "drag does not toggle live state or mutate scenes")


func _render_review(directory: String) -> void:
    # Opt-in isolated QA only. Capture our own viewport without touching the
    # desktop framebuffer, physical input, the audio system or hardware output.
    var view := SubViewport.new()
    view.size = Vector2i(900, 456)
    view.disable_3d = true
    view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    root.add_child(view)
    var app := Stage.new()
    var face := FontFile.new()
    var file := ProjectSettings.globalize_path("res://../assets/brand/fonts/ChillRoundGothic_Medium.otf")
    _check(face.load_dynamic_font(file) == OK, "QA brand typeface")
    app.face = face
    view.add_child(app)
    app.data = {"vault": _snapshot(8)}
    var names := ["海湾", "涟漪", "水幕", "金色追光", "螺旋", "暮色", "晨雾", "海岸线"]
    for i in names.size():
        app.data.vault.entries[i].name = names[i]
        app.data.vault.entries[i].channel_values.pump = 143
    var panels: Array[Control] = []
    for i in 3:
        var panel := Vault.new()
        app.add_child(panel)
        panel.setup(app)
        panel.position.y = i * Vault.HEIGHT
        panels.append(panel)
    panels[0].trigger("s3")
    panels[0].set_brush(true)
    panels[1].edit_scene("s1")
    panels[1].desk.apply_starter("涟漪")
    panels[1].desk.title.release_focus()
    panels[1].desk.curve.committed.emit({"points": [
        {"x": 0.0, "y": 0.0, "c2x": 0.3, "c2y": 0.8},
        {"x": 0.7, "y": 0.6, "c1x": 0.5, "c1y": 0.1},
        {"x": 1.0, "y": 1.0}]})
    panels[2].set_selection([{"track": "t1", "clip": "c", "name": "水幕", "start": 3, "duration": 3, "rate": 1.0}])
    panels[2].get_node("Tab2").pressed.emit()
    var edits := []
    panels[2].sculpt_committed.connect(func(batch): edits.append(batch))
    panels[2].sculpt.preview_manual({"shift_ms": 500, "stagger_ms": 0, "alternate": false,
        "fade_in_ms": 300, "fade_out_ms": null, "rate_cent": 125, "curve": "exp"})
    for width in [900, 1260]:
        view.size.x = width
        for panel in panels:
            panel.size.x = width
        await process_frame
        await RenderingServer.frame_post_draw
        var path := directory.path_join("review-%d.png" % width)
        _check(view.get_texture().get_image().save_png(path) == OK, "review snapshot")
    _check(panels[2].sculpt.commit_preview() and edits.size() == 1, "reviewed proposal emitted once")
    view.free()
    quit(1 if _failed else 0)


func _run() -> void:
    var directory := OS.get_environment("WBJ_COMPOSER_REVIEW")
    if directory and DisplayServer.get_name() != "headless":
        await _render_review(directory)
        return
    _vault = Vault.new()
    _model_checks()
    _captures()
    var app := Stage.new()
    app.data = {"vault": _snapshot(18)}
    app.data.vault.capture = {"profiles": [{"pump": 0}], "fixtures": [["f1", 2, 1, 0]]}
    var source := app.data.duplicate(true)
    root.add_child(app)
    app.add_child(_vault)
    _vault.position = Vector2(20, 30)
    _vault.size = Vector2(900, 152)
    _vault.setup(app)
    _vault.brush_changed.connect(func(enabled, data): _brush = data if enabled else {})
    _vault.changed.connect(func(): _edits += 1)
    _vault.scene_dragged.connect(func(data): _launches.append(data))
    _vault.drag_ended.connect(func(success): _ends.append(success))
    _vault.preview_changed.connect(func(data): _previews.append(data))
    var target := Target.new()
    target.position = Vector2(40, 230)
    target.size = Vector2(600, 180)
    app.add_child(target)
    await process_frame
    for width in [900, 1280, 900]:
        _vault.size.x = width
        for i in [0, 1, 2, 0]:
            _click("Tab%d" % i)
            await process_frame
            _bounds()
    await _exercise_library(app)
    _exercise_desk()
    _sculpt_bridge()
    _drag(target)
    _vault.hide()
    _check(not _brush and not _vault.model.active, "hide suspends brush and releases preview")
    _check(source == app.data, "stage input remained immutable")
    app.data = {}
    _vault.setup(app)
    _check(not _vault.dirty() and not _vault.model.count(), "legacy snapshot opens with empty editable vault")
    app.free()
    await process_frame
    print("COMPOSER_VAULT checks=", _checks, " failed=", _failed)
    quit(1 if _failed else 0)
