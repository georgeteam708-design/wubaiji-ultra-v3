extends CanvasLayer
## A single edit session survives clean view, building and returning to the show.
const Style = preload("res://hud/style.gd")
const TC = preload("res://cues/timecode.gd")
const HEIGHT := 90.0
const MAX_TRANSFER_BYTES := 2 * 1024 * 1024

var _app: Node
var _model := preload("res://cues/model.gd").new()
var _tools := preload("res://cues/tools.gd").new()
var _track := preload("res://cues/track.gd").new()
var _card := Panel.new()
var _clock: LineEdit
var _buttons: Dictionary[String, Button] = {}
var _count := Label.new()
var _open := false
var _resume := false
var _stamp := -1.0
var _clock_before := ""
var _can_submit := true
var _reveal:Tween


func setup(app: Node) -> void:
    _app = app
    layer = 7
    hide()
    _model.setup(app.data, app.duration)
    var source: Variant = app.data.get("markers", [])
    _can_submit = source is Array and source.size() == _model.markers.size() \
        and (app.data.get("loop") == null or _model.loop != null)
    _card.name = "CueEditor"
    _card.theme = app.hud.screen.theme
    _card.mouse_force_pass_scroll_events = false
    _card.focus_mode = Control.FOCUS_CLICK
    var plate := StyleBoxFlat.new()
    plate.bg_color = Color(Style.IVORY, 0.97)
    plate.set_corner_radius_all(5)
    _card.add_theme_stylebox_override("panel", plate)
    add_child(_card)
    _card.draw.connect(_divider)
    _card.add_child(_tools)
    _tools.setup(app)
    _tools.command.connect(_command)
    _card.add_child(_track)
    _track.setup(app)
    _track.command.connect(_command)
    _navigation()
    app.hud.screen.resized.connect(_layout)
    app.hud.bottom.item_rect_changed.connect(_layout)
    for overlay in [app.hud, app.hud.panel, app.hud.bottom, app.studio, app.probe.panel]:
        overlay.visibility_changed.connect(_visibility)
    _layout()
    _visibility()


func _navigation() -> void:
    _clock = _tools.make_time_field()
    _clock.name = "PlayheadTime"
    _clock.accessibility_name = "播放头时间"
    _clock.tooltip_text = "输入秒数或分:秒.毫秒定位"
    _clock.position = Vector2(43, 51)
    _clock.size = Vector2(96, 28)
    _clock.focus_entered.connect(func(): _clock_before = _clock.text)
    _clock.focus_exited.connect(_finish_clock.bind(true))
    _card.add_child(_clock)
    _count.position = Vector2(191, 51)
    _count.size = Vector2(64, 28)
    _count.clip_text = true
    _count.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
    _count.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
    _count.add_theme_color_override("font_color", Color(Style.INK, 0.76))
    _count.add_theme_font_size_override("font_size", 13)
    _card.add_child(_count)
    _button("prev", "上一点", "上一标记  PgUp", 142)
    _button("next", "下一点", "下一标记  PgDn", 254)
    _button("jump_a", "到 A", "跳至循环起点", 0)
    _button("jump_b", "到 B", "跳至循环终点", 0)


func _button(action: String, label: String, hint: String, x: float) -> void:
    var button := Button.new()
    button.position = Vector2(x, 51)
    button.size = Vector2(50, 28)
    button.focus_mode = Control.FOCUS_NONE
    button.text = label
    button.tooltip_text = hint
    button.accessibility_name = hint
    button.mouse_force_pass_scroll_events = false
    button.add_theme_font_size_override("font_size", 14)
    for state in ["normal", "disabled", "hover", "pressed"]:
        var box := StyleBoxFlat.new()
        box.set_corner_radius_all(3)
        box.bg_color = Color.TRANSPARENT
        if state in ["hover", "pressed"]:
            box.bg_color = Color(Style.ORANGE, 0.16 if state == "hover" else 0.34)
        button.add_theme_stylebox_override(state, box)
    button.add_theme_color_override("font_color", Style.INK)
    button.add_theme_color_override("font_disabled_color", Color(Style.INK, 0.39))
    button.add_theme_color_override("font_hover_color", Style.INK)
    button.add_theme_color_override("font_pressed_color", Style.INK)
    button.pressed.connect(_command.bind(action, null))
    _buttons[action] = button
    _card.add_child(button)


func _divider() -> void:
    _card.draw_rect(Rect2(9, 40, _card.size.x - 18, 1), Color(Style.INK, 0.13))
    _card.draw_string(_app.face, Vector2(10, 70), "定位", HORIZONTAL_ALIGNMENT_LEFT, 32, 14, Style.INK)


func _layout() -> void:
    var deck: Control = _app.hud.bottom
    var lane: Vector2 = deck.cue_lane()
    _card.position = deck.position - Vector2(0, HEIGHT + 3)
    _card.size = Vector2(deck.size.x, HEIGHT)
    _tools.size = Vector2(deck.size.x, 40)
    _track.position = Vector2(lane.x - _track.PAD, 40)
    _track.size = Vector2(lane.y + _track.PAD * 2, HEIGHT - 40)
    _buttons.jump_a.position.x = deck.size.x - 114
    _buttons.jump_b.position.x = deck.size.x - 60


func toggle() -> void:
    if not visible and _app.probe.panel.visible:
        _app.probe.clear()
        _open = true
    else:
        _open = not _open
    _visibility()


func _visibility() -> void:
    var hud: CanvasLayer = _app.hud
    var active: bool = _open and hud.visible and hud.bottom.visible and not hud.panel.visible \
        and not _app.building and not _app.studio.visible and not _app.probe.panel.visible
    if visible and not active:
        _finish_edit(true)
        _track.cancel_drag()
    var appearing:=active and not visible
    visible = active
    set_process(active)
    set_process_input(active)
    set_process_unhandled_input(active)
    hud.bottom.set_cues_open(active)
    if active:
        _layout()
        _sync()
        if appearing:
            if _reveal: _reveal.kill()
            _reveal=create_tween().set_parallel().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
            _reveal.tween_property(_card,"modulate:a",1.0,0.16).from(0.0)
            _reveal.tween_property(_card,"position:y",_card.position.y,0.22).from(_card.position.y+12.0)


func _sync() -> void:
    var selected := _model.selected
    var count := _model.markers.size()
    _tools.sync(_model.markers, selected, _model.loop, _model.can_undo(), _model.can_redo(), dirty())
    _track.sync(_model.markers, selected, _model.loop)
    _count.text = "%d / %d" % [selected + 1, count] if selected >= 0 else "%d 个点" % count
    _count.tooltip_text = _count.text
    if count >= 1000:
        _count.text = str(selected + 1) if selected >= 0 else str(count)
    for key in _buttons:
        var button := _buttons[key]
        button.disabled = _model.loop == null if key.begins_with("jump") else count == 0
        button.mouse_default_cursor_shape = Control.CURSOR_ARROW if button.disabled else Control.CURSOR_POINTING_HAND
    _update_clock()


func _process(_delta: float) -> void:
    if _stamp != _app.clock:
        _update_clock()


func _update_clock() -> void:
    _stamp = _app.clock
    _track.update_clock(_stamp)
    if not _clock.has_focus():
        _clock.text = TC.format_time(_stamp)


func _finish_clock(commit: bool) -> void:
    var raw := _clock.text
    _clock.text = TC.format_time(_app.clock)
    if commit and raw != _clock_before and raw != _clock.text:
        var target := TC.parse_time(raw)
        if target < 0 or target > _app.duration:
            _app.hud.notice("时间超出演出范围")
        else:
            _app.seek_to(target)
    _update_clock()


func _finish_edit(commit: bool) -> void:
    if _clock.has_focus():
        if not commit:
            _clock.text = _clock_before
        _clock.release_focus()
    else:
        _tools.finish_edit(commit)


func _jump(index: int) -> void:
    if not _model.markers.is_empty():
        _model.select(posmod(index, _model.markers.size()))
        _app.seek_to(_model.markers[_model.selected].t)


func _navigate(direction: int) -> void:
    if _model.selected >= 0:
        _jump(_model.selected + direction)
        return
    var lo := 0
    var hi := _model.markers.size()
    while lo < hi:
        var mid := (lo + hi) >> 1
        var t: float = _model.markers[mid].t
        if t < _app.clock or (direction > 0 and t == _app.clock):
            lo = mid + 1
        else:
            hi = mid
    _jump(lo if direction > 0 else lo - 1)


func _loop_command(action: String, value: Variant) -> void:
    var region: Variant = _model.loop
    if action == "clear":
        _model.clear_loop()
        return
    if action == "loop" and value == null:
        if region == null:
            _model.set_loop(0, _app.duration, true)
        else:
            _model.toggle_loop()
        return
    var a: float = region.start if region != null else 0.0
    var b: float = region.end if region != null else _app.duration
    match action:
        "a", "set_a": a = _app.clock if value == null else value
        "b", "set_b": b = _app.clock if value == null else value
        "loop":
            a = value.x
            b = value.y
    if b <= a or a < 0 or b > _app.duration + 0.0001:
        _app.hud.notice("请将 A 设在 B 之前，并保持在演出范围内")
        return
    _model.set_loop(a, b, region != null and region.enabled)


func _submit() -> void:
    if not _can_submit:
        _app.hud.notice("原标记数据不完整，已阻止覆盖")
        return
    if not dirty():
        return
    # Check the exact encoding used by studio.send_cues only on explicit
    # submission. The workbench rejects larger messages after the game exits.
    var body := {"markers": _model.markers, "loop": _model.loop,
        "revision": _app.data.get("revision", "")}
    if JSON.stringify(body, "", true, true).to_utf8_buffer().size() > MAX_TRANSFER_BYTES:
        _app.hud.notice("标记数据超过 2 MiB，请精简后再发送")
        return
    _app.commit_cues()


func _command(action: String, value: Variant) -> void:
    match action:
        "begin_drag":
            _resume = _app.playing
            if _resume: _app.toggle_play()
            return
        "end_drag":
            if _resume and not _app.playing: _app.toggle_play()
            _resume = false
            return
        "seek":
            _app.seek_to(value)
            return
        "close":
            toggle()
            return
        "commit":
            _submit()
            return
    _finish_edit(true)
    match action:
        "add":
            if not _model.add(_app.clock if value == null else value):
                _app.hud.notice("已达标记数量上限")
            elif value != null:
                _app.seek_to(value)
        "select": _jump(value)
        "prev": _navigate(-1)
        "next": _navigate(1)
        "rename":
            if value is int:
                _jump(value)
                _sync()
                _tools.focus_name()
                return
            if value.length() > _model.MAX_TEXT:
                _app.hud.notice("名称过长，最多 1024 字")
            else:
                _model.rename(value)
        "color": _model.recolor(value)
        "delete": _model.remove_selected()
        "undo": _model.undo()
        "redo": _model.redo()
        "time", "move":
            if action == "move":
                _model.select(int(value.x))
                value = value.y
            if value < 0 or value > _app.duration + 0.0001:
                _app.hud.notice("时间超出演出范围")
            elif _model.move_selected(value):
                _app.seek_to(value)
        "jump_a", "jump_b":
            if _model.loop != null:
                _app.seek_to(_model.loop.start if action == "jump_a" else _model.loop.end)
        "a", "b", "set_a", "set_b", "loop", "clear": _loop_command(action, value)
    _sync()


func _input(event: InputEvent) -> void:
    if event is InputEventMouseButton and event.pressed and event.button_index == MOUSE_BUTTON_LEFT:
        var field := get_viewport().gui_get_focus_owner()
        if field is LineEdit and _card.is_ancestor_of(field) and not field.get_global_rect().has_point(event.position):
            _finish_edit(true)
        return
    if not event is InputEventKey or not event.pressed:
        return
    var focus := get_viewport().gui_get_focus_owner()
    if focus is LineEdit or focus is TextEdit:
        if not _card.is_ancestor_of(focus) or not focus is LineEdit:
            return
        if event.keycode not in [KEY_ESCAPE, KEY_ENTER, KEY_KP_ENTER]:
            return
        if focus.has_ime_text():
            if event.keycode != KEY_ESCAPE: return
            focus.cancel_ime()
        else:
            _finish_edit(event.keycode != KEY_ESCAPE)
    elif _track.dragging:
        if event.keycode == KEY_ESCAPE: _track.cancel_drag()
    elif event.echo and event.keycode not in [KEY_LEFT, KEY_RIGHT]:
        return
    elif event.is_command_or_control_pressed():
        match event.keycode:
            KEY_Z: _command("redo" if event.shift_pressed else "undo", null)
            KEY_Y: _command("redo", null)
            _: return
    else:
        match event.keycode:
            KEY_ESCAPE: toggle()
            KEY_ENTER, KEY_KP_ENTER: _tools.focus_name()
            KEY_DELETE: _command("delete", null)
            KEY_INSERT: _command("add", null)
            KEY_PAGEUP: _command("prev", null)
            KEY_PAGEDOWN: _command("next", null)
            KEY_LEFT, KEY_RIGHT:
                var step := 0.001 if event.shift_pressed else 1.0 / float(_app.data.fps)
                if event.keycode == KEY_LEFT: step = -step
                if _model.selected >= 0:
                    _command("time", _model.markers[_model.selected].t + step)
                else:
                    _app.seek_to(_app.clock + step)
            _: return
    get_viewport().set_input_as_handled()


func _unhandled_input(event: InputEvent) -> void:
    var focus := get_viewport().gui_get_focus_owner()
    if event is InputEventKey and focus is LineEdit and _card.is_ancestor_of(focus):
        get_viewport().set_input_as_handled()


func advance(old_clock: float, delta: float, duration: float) -> float:
    return _model.advance(old_clock, delta, duration)


func dirty() -> bool:
    return _model.dirty() or _tools.has_draft()


func timeline_state() -> Dictionary:
    _tools.finish_edit(true)
    if not _can_submit: return {}
    return {"markers": _model.markers, "loop": _model.loop}


func export_changes() -> Dictionary:
    _tools.finish_edit(true)
    return _model.export_changes() if _can_submit else {}


func mark_saved() -> void:
    _model.mark_saved()
    _sync()
