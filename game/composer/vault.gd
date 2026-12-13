extends Control
## setup(app) reads app.data.vault. Use dirty(), export_changes() and
## mark_saved() around a successful handoff, or export_vault() for a snapshot.
## Native drag data and brush_changed carry a flat scene: kind="vault", id,
## name, duration (seconds), hold_mode, fade_in, fade_out, live and scene fields.
## Blank freehand paint is {kind:"brush", name:"制作效果", duration, fixture_ids}.
## make_stroke(track, a, b, alt) returns {track, start, payload} or {}.
signal changed
signal brush_changed(enabled: bool, payload: Dictionary)
signal scene_dragged(payload: Dictionary)
signal drag_ended(success: bool)
signal preview_changed(layer: Dictionary)
signal apply_requested(payload: Dictionary)
signal sculpt_previewed(edits: Array)
signal sculpt_committed(edits: Array)
signal micro_sculpt_requested(provider_id: String, instruction: String, request_id: int)
signal notice(message: String)

const Style := preload("res://hud/style.gd")
const UI := preload("res://composer/controls.gd")
const Model := preload("res://composer/vault_model.gd")
const HEIGHT := 152
const WIDTH := 900
const HOLD_TITLES := ["不保持", "末帧", "末周期"]
const STUDIO := 1
const SCULPT := 2

var model := Model.new()
var grid := preload("res://composer/slots.gd").new()
var desk := preload("res://composer/desk.gd").new()
var sculpt := preload("res://composer/sculpt.gd").new()
var brush_enabled := false
var dragging: bool:
    get: return grid.dragging
var _app: Node
var _view := 0
var _clip_history: Control
var _library := Control.new()
var _flash := Timer.new()
var _capture := preload("res://composer/capture.gd").new()
var _tabs: Array[Button] = []
var _brush: Button
var _undo: Button
var _redo: Button
var _query: LineEdit
var _category: Button
var _page: Label
var _duration: UI.Scrub
var _fade_in: UI.Scrub
var _fade_out: UI.Scrub
var _master: UI.Scrub
var _fixtures := []
var _selected_clips := []
var _editing: Variant = null
var _preview := {}
var _reference_check: Callable


func setup(app: Node) -> void:
    _app = app
    var source: Variant = app.data.get("vault", {})
    model = Model.new()
    model.reference_check = _reference_check
    model.deletion_blocked.connect(_blocked)
    if source is Dictionary:
        model.load_snapshot(source)
    _capture.setup(source if source is Dictionary else {})
    if not _tabs:
        name = "Vault"
        theme = Theme.new()
        theme.default_font = app.face if "face" in app and app.face else ThemeDB.fallback_font
        custom_minimum_size = Vector2(WIDTH, HEIGHT)
        mouse_force_pass_scroll_events = false
        clip_contents = true
        _build()
        resized.connect(_layout)
        visibility_changed.connect(_visibility)
    _flash.stop()
    _fixtures.clear()
    _editing = null
    brush_enabled = false
    _brush.set_pressed_no_signal(false)
    grid.model = model
    desk.load_scene({})
    sculpt.setup(app)
    set_selection([])
    _query.clear()
    _layout()
    _show(0)
    _refresh()
    _preview_layer()


func _build() -> void:
    add_child(_flash)
    _flash.one_shot = true
    _flash.timeout.connect(_preview_layer)
    UI.place(self, _library, "Library", Rect2(0, 0, WIDTH, HEIGHT))
    UI.place(self, desk, "Desk", Rect2(0, 0, WIDTH, HEIGHT))
    UI.place(self, sculpt, "Sculpt", Rect2(0, 39, WIDTH, 108))
    desk.setup()
    desk.save_requested.connect(_store)
    desk.previewed.connect(preview_changed.emit)
    desk.apply_requested.connect(_apply_to_selection)
    desk.history_changed.connect(_sync_history)
    sculpt.can_submit = func(): return not sculpt_committed.get_connections().is_empty()
    sculpt.micro_sculpt_requested.connect(micro_sculpt_requested.emit)
    sculpt.previewed.connect(sculpt_previewed.emit)
    sculpt.committed.connect(sculpt_committed.emit)
    _build_library()
    for i in 3:
        var label: String = ["存储台", "创作", "微雕"][i]
        var b := UI.button(self, "Tab%d" % i, label, Rect2(i * 65, 2, 64, 29), _show.bind(i))
        b.toggle_mode = true
        _tabs.append(b)
    _brush = UI.button(self, "Brush", "画笔", Rect2(715, 2, 60, 29), _toggle_brush)
    _brush.toggle_mode = true
    _undo = UI.button(self, "Undo", "撤销", Rect2(776, 2, 61, 29), undo)
    _redo = UI.button(self, "Redo", "重做", Rect2(838, 2, 62, 29), redo)


func _build_library() -> void:
    _query = UI.field(_library, "Search", "搜索效果", Rect2(202, 2, 145, 29))
    _query.clear_button_enabled = true
    _query.text_changed.connect(_filter)
    _query.text_submitted.connect(_search_submit)
    _category = UI.button(_library, "Category", "全部", Rect2(351, 2, 78, 29), _cycle_category)
    UI.button(_library, "Previous", "‹", Rect2(430, 2, 28, 29), _turn.bind(-1))
    _page = Label.new()
    _page.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
    _page.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
    _page.add_theme_color_override("font_color", Style.INK)
    _page.add_theme_font_size_override("font_size", 13)
    UI.place(_library, _page, "Page", Rect2(459, 2, 67, 29))
    UI.button(_library, "Next", "›", Rect2(527, 2, 28, 29), _turn.bind(1))
    UI.button(_library, "Edit", "编辑", Rect2(557, 2, 50, 29), _edit)
    UI.button(_library, "New", "新建", Rect2(608, 2, 50, 29), edit_scene.bind(""))
    UI.button(_library, "Capture", "捕获", Rect2(659, 2, 52, 29), capture).tooltip_text = "按选区和总控捕获当前效果或舞台采样"
    UI.place(_library, grid, "Slots", Rect2(0, 34, WIDTH, 84))
    grid.activated.connect(trigger)
    grid.edit_requested.connect(edit_scene)
    grid.page_requested.connect(_turn)
    grid.drag_started.connect(_drag_start)
    grid.drag_ended.connect(drag_ended.emit)
    _duration = UI.scrub(_library, "Duration", "时长", Rect2(0, 120, 103, 29), 0.025, 120, 0.1)
    UI.button(_library, "Unit", "秒", Rect2(104, 120, 44, 29), _toggle_unit)
    UI.button(_library, "Hold", "不保持", Rect2(150, 120, 70, 29), _cycle_hold)
    _fade_in = UI.scrub(_library, "In", "淡入", Rect2(223, 120, 108, 29), 0, 120, 0.1, " s")
    _fade_out = UI.scrub(_library, "Out", "淡出", Rect2(337, 120, 108, 29), 0, 120, 0.1, " s")
    _duration.committed.connect(_option.bind("duration"))
    _fade_in.committed.connect(_option.bind("fade_in"))
    _fade_out.committed.connect(_option.bind("fade_out"))
    var live := UI.button(_library, "Live", "活体", Rect2(450, 120, 60, 29), _toggle_live)
    live.toggle_mode = true
    live.tooltip_text = "启用活体参数化"
    _master = UI.scrub(_library, "Master", "总控", Rect2(618, 120, 122, 29), 0, 100, 1, "%")
    _master.committed.connect(_master_changed)
    _master.previewed.connect(_master_changed)
    UI.button(_library, "Release", "全释放", Rect2(746, 120, 80, 29), release_all)
    UI.button(_library, "Remove", "删除", Rect2(828, 120, 72, 29), remove_selected)


func _layout() -> void:
    var extra := maxf(0.0, size.x - WIDTH)
    for node in [_library, grid, desk, sculpt]:
        node.size.x = WIDTH + extra
    _query.size.x = 145 + extra
    for key in ["Category", "Previous", "Page", "Next", "Edit", "New", "Capture", "Master", "Release", "Remove"]:
        var widget := _library.get_node(key) as Control
        _anchor_right(widget, extra)
    for widget in [_brush, _undo, _redo]:
        _anchor_right(widget, extra)
    queue_redraw()


func _anchor_right(widget: Control, extra: float) -> void:
    if not widget.has_meta("left"):
        widget.set_meta("left", widget.position.x)
    widget.position.x = float(widget.get_meta("left")) + extra


func _draw() -> void:
    draw_rect(Rect2(Vector2.ZERO, size), Style.IVORY)
    draw_line(Vector2(0, 32), Vector2(size.x, 32), Color(Style.INK, 0.16))
    if _view != 0 or not _preview:
        return
    var levels: Dictionary = _preview.channel_values
    var rgb := Color8(levels.get("R", 255), levels.get("G", 255), levels.get("B", 255))
    var power := maxf(levels.get("dimmer", 0), levels.get("pump", 0)) * model.master / 25500.0
    var x := size.x - 375
    draw_rect(Rect2(x, 128, 16, 12), rgb.darkened(1.0 - power) if model.active else Style.IVORY)
    draw_rect(Rect2(x, 128, 16, 12), Color(Style.INK, 0.23), false)
    draw_string(get_theme_default_font(), Vector2(x + 23, 139), "%d 活跃" % model.active.size(), 0, 68, 13, Style.INK)


func _visibility() -> void:
    if is_visible_in_tree():
        _notify_brush()
    else:
        cancel_drag()
        release_all()
        sculpt.cancel_preview()
        if brush_enabled:
            brush_changed.emit(false, {})


func _show(index: int) -> void:
    if index == STUDIO and _editing != model.selected:
        _load_desk(model.scene(model.selected))
    if _view == STUDIO and index != _view:
        _preview_layer()
    _view = index
    _library.visible = index == 0
    desk.visible = index == STUDIO
    sculpt.visible = index == SCULPT
    for i in _tabs.size():
        _tabs[i].set_pressed_no_signal(index == i)
    _sync_history()
    queue_redraw()


func _load_desk(row: Dictionary) -> void:
    _editing = row.get("id", "")
    desk.load_scene(row, _target_ids())


func edit_scene(id: String) -> void:
    if id and not model.scene(id):
        return
    model.selected = id
    _load_desk(model.scene(id))
    _show(STUDIO)
    desk.title.grab_focus()
    desk.title.select_all()
    _notify_brush()


func open_clip(clip: Dictionary) -> void:
    set_selection([clip])
    model.selected = str(clip.get("scene_id", ""))
    var row := model.scene(model.selected).duplicate()
    for key in ["name", "fixture_ids", "channel_values", "macro_values", "macro_envelopes"]:
        if clip.has(key):
            row[key] = clip[key]
    if not row.has("id"):
        model.selected = ""
    _load_desk(row)
    _show(STUDIO)


func _edit() -> void:
    edit_scene(model.selected)


func set_selection(clips: Array) -> void:
    _selected_clips = clips.duplicate()
    var draft: bool = clips.size() == 1 and clips[0].get("clip", "") == ""
    sculpt.set_selection([] if draft else clips)
    desk.set_selection_available(not clips.is_empty())


func set_providers(providers: Array) -> void:
    sculpt.set_providers(providers)


func accept_proposal(request_id: int, proposal: Dictionary) -> bool:
    return sculpt.accept_proposal(request_id, proposal)


func set_fixture_ids(ids: Array) -> void:
    _fixtures = ids.duplicate()
    if _editing == "":
        desk.retarget_draft(_fixtures)
    _notify_brush()


func _target_ids() -> Array:
    if _fixtures:
        return _fixtures.duplicate()
    if "probe" in _app and _app.probe and _app.probe.selected >= 0:
        var row: Dictionary = _app.probe.index.rows[_app.probe.selected]
        var id: String = row.source.get("id", "")
        if id:
            return [id]
    return []


func _apply_to_selection(row: Dictionary) -> void:
    if _selected_clips.is_empty():
        return
    if not row.get("id"):
        var id := _store(row, false)
        if not id:
            return
        row = model.scene(id)
    apply_requested.emit(model.placement(row))


func _store(row: Dictionary, overwrite: bool) -> String:
    var item := row.duplicate()
    _capture.reconcile(model.scene(item.get("id", "")), item)
    if not overwrite or not item.has("duration_s"):
        item.duration_s = model.seconds()
    var id := model.save(item, overwrite)
    if not id:
        notice.emit("存储台已满" if not overwrite else "原效果已移除")
        return ""
    _editing = null
    _show(0)
    _after_edit()
    return id


func capture() -> String:
    var sample := {}
    var targets := _target_ids()
    if model.active:
        sample = _capture.active(model, targets)
    elif "probe" in _app and _app.probe:
        sample = _capture.stage(_app.probe.index, targets, model.master)
    if not sample:
        var reason := "当前选区没有可捕获的通道" if targets else "舞台没有可捕获的采样"
        notice.emit(_capture.selection_error if _capture.selection_error else reason)
        return ""
    var row := {"channel_values": sample.channel_values, "channels": sample.get("channels", []),
        "fixture_ids": sample.get("fixture_ids", targets), "color": desk.rgb(sample.channel_values)}
    return _store(row, false)


func _drag_start(payload: Dictionary) -> void:
    model.selected = payload.id
    _refresh()
    _notify_brush()
    scene_dragged.emit(payload)


func _toggle_brush() -> void:
    set_brush(not brush_enabled)


func set_brush(enabled: bool) -> void:
    brush_enabled = enabled
    _brush.set_pressed_no_signal(enabled)
    _notify_brush()


func brush_payload() -> Dictionary:
    var item := model.scene(model.selected)
    if item:
        return model.placement(item)
    return {"kind": "brush", "name": "制作效果", "fixture_ids": _target_ids(), "duration": model.seconds()}


func make_stroke(track: Dictionary, a: float, b: float, alt := false) -> Dictionary:
    if not brush_enabled and not alt:
        return {}
    return model.stroke(track, a, b, _target_ids(), alt)


func _notify_brush() -> void:
    _brush.tooltip_text = "画笔   " + str(model.scene(model.selected).get("name", "制作效果"))
    if brush_enabled:
        brush_changed.emit(true, brush_payload())
    else:
        brush_changed.emit(false, {})


func trigger(id: String) -> void:
    model.trigger(id, Time.get_ticks_msec())
    _refresh()
    _preview_layer()
    _notify_brush()


func _preview_layer() -> void:
    var now := Time.get_ticks_msec()
    var due := model.expire(now)
    if due:
        _flash.start(maxf(0.001, (due - now) / 1000.0))
    else:
        _flash.stop()
    _preview = model.preview()
    preview_changed.emit(_preview)
    grid.queue_redraw()
    queue_redraw()


func release_all() -> void:
    model.active.clear()
    _preview_layer()


func _master_changed(value: float) -> void:
    model.master = clampi(roundi(value), 0, 100)
    _preview = _preview.merged({"master": model.master}, true)
    preview_changed.emit(_preview)
    queue_redraw()


func _option(value: Variant, key: String) -> void:
    if model.set_option(key, value):
        _refresh()
        _notify_brush()


func _toggle_unit() -> void:
    _option("seconds" if model.options.unit == "beats" else "beats", "unit")


func _cycle_hold() -> void:
    _option(Model.HOLDS[(Model.HOLDS.find(model.options.hold_mode) + 1) % 3], "hold_mode")


func _toggle_live() -> void:
    _option(not model.options.live, "live")


func _filter(value: String) -> void:
    model.filter_by(value, model.category)
    _refresh()


func _search_submit(_text: String) -> void:
    var item := model.slot(0)
    if item:
        trigger(item.id)
        grid.grab_focus()


func _cycle_category() -> void:
    var i := model.categories.find(model.category) + 1
    model.filter_by(_query.text, model.categories[i] if i < model.categories.size() else "")
    _refresh()


func _turn(delta: int) -> void:
    model.page = clampi(model.page + delta, 0, model.pages() - 1)
    _refresh()


func _refresh() -> void:
    if not model.query and _query.text.strip_edges():
        _query.clear()
    _category.text = model.category if model.category else "全部"
    _category.tooltip_text = "分类   " + _category.text
    _page.text = "%d / %d" % [model.page + 1, model.pages()]
    _library.get_node("Previous").disabled = model.page == 0
    _library.get_node("Next").disabled = model.page + 1 == model.pages()
    var off_page := not model.selection_visible()
    _library.get_node("Remove").disabled = off_page
    _library.get_node("Edit").disabled = off_page
    var options := model.options
    _library.get_node("Unit").text = "秒" if options.unit == "seconds" else "拍"
    _library.get_node("Unit").tooltip_text = "切换时长单位   %.2f BPM" % model.bpm
    _library.get_node("Hold").text = HOLD_TITLES[Model.HOLDS.find(options.hold_mode)]
    _library.get_node("Live").set_pressed_no_signal(options.live)
    _duration.display(options.duration)
    _fade_in.display(options.fade_in)
    _fade_out.display(options.fade_out, options.hold_mode != "none")
    _master.display(model.master)
    _sync_history()
    grid.queue_redraw()


func _sync_history() -> void:
    if _undo:
        _undo.disabled = not can_undo()
        _redo.disabled = not can_redo()


func _after_edit() -> void:
    _editing = null
    _refresh()
    _preview_layer()
    _notify_brush()
    changed.emit()


## Supply arranger.references_scene after binding the two controls. Check
## current strokes lazily so moving a clip does not invalidate the catalogue.
func set_reference_check(check: Callable) -> void:
    _reference_check = check
    model.reference_check = check


func can_remove(id: String) -> bool:
    return model.can_remove(id)


func _blocked(id: String) -> void:
    var label := str(model.scene(id).get("name", id))
    notice.emit("「%s」仍被调度台、片段或时间线历史引用" % label)


func remove_selected() -> bool:
    if not model.selection_visible() or not model.remove(model.selected):
        return false
    _after_edit()
    return true


func dirty() -> bool:
    return model.dirty()


func export_vault() -> Dictionary:
    return model.export_vault()


func export_changes() -> Dictionary:
    return model.export_changes()


func mark_saved() -> void:
    model.mark_saved()
    changed.emit()


## Sculpt edits are timeline transactions. Library and desk histories stay
## independent, including when focus remains on a tab after a batch commit.
func bind_clip_history(history: Control) -> void:
    _clip_history = history
    history.changed.connect(_sync_history)
    _sync_history()


func can_undo() -> bool:
    if _view == SCULPT:
        return is_instance_valid(_clip_history) and _clip_history.can_undo()
    return desk.can_undo() if _view == STUDIO else model.can_undo()


func can_redo() -> bool:
    if _view == SCULPT:
        return is_instance_valid(_clip_history) and _clip_history.can_redo()
    return desk.can_redo() if _view == STUDIO else model.can_redo()


func undo() -> void:
    if _view == SCULPT:
        if can_undo(): _clip_history.undo()
    elif _view == STUDIO:
        desk.undo()
    elif model.undo():
        _after_edit()


func redo() -> void:
    if _view == SCULPT:
        if can_redo(): _clip_history.redo()
    elif _view == STUDIO:
        desk.redo()
    elif model.redo():
        _after_edit()


func cancel_drag() -> void:
    grid.cancel_drag()
    desk.cancel_drag()
    for knob in [_duration, _fade_in, _fade_out, _master]:
        knob.cancel_drag()


func _input(event: InputEvent) -> void:
    if not event is InputEventKey or not event.pressed or not is_visible_in_tree():
        return
    var target := get_viewport().gui_get_focus_owner()
    if not target or not is_ancestor_of(target):
        return
    if target is LineEdit:
        if target == _query and event.keycode == KEY_ESCAPE and not target.has_ime_text():
            _query.clear()
            _filter("")
            grid.grab_focus()
        else:
            return
    elif event.is_command_or_control_pressed() and event.keycode in [KEY_Z, KEY_Y]:
        if not event.echo:
            if event.shift_pressed or event.keycode == KEY_Y:
                redo()
            else:
                undo()
    elif event.is_command_or_control_pressed() and event.keycode == KEY_F:
        _show(0)
        _query.grab_focus()
        _query.select_all()
    elif target == grid and event.keycode == KEY_DELETE:
        if not event.echo:
            remove_selected()
    elif event.keycode == KEY_ESCAPE and (grid.dragging or desk.dragging() or _duration.dragging \
            or _fade_in.dragging or _fade_out.dragging or _master.dragging):
        cancel_drag()
    elif event.keycode == KEY_ESCAPE and _view == STUDIO:
        _show(0)
    elif event.keycode == KEY_ESCAPE and target == grid and model.selected:
        model.selected = ""
        _refresh()
        _notify_brush()
    else:
        return
    get_viewport().set_input_as_handled()
