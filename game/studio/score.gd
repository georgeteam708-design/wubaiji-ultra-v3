extends CanvasLayer
## Both editing layouts keep the same selection, edit history and viewport.
const Style := preload("res://hud/style.gd")
const RATES := [0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 4.0]
var arranger := preload("res://studio/arranger.gd").new()
var vault := preload("res://composer/vault.gd").new()
var minimal := false
var _targets := []
var _host: Node
var _open := false
var _card := Panel.new()
var _bar := Control.new()
var _buttons := {}
var _name := Label.new()
var _reveal: Tween


func setup(app: Node) -> void:
    _host = app
    layer = 6
    hide()
    _card.name = "Score"
    _card.theme = app.hud.screen.theme
    _card.mouse_force_pass_scroll_events = false
    var paper := StyleBoxFlat.new()
    paper.bg_color = Color(Style.IVORY, 0.97)
    paper.set_corner_radius_all(4)
    paper.shadow_size = 6
    paper.shadow_color = Color(Style.INK, 0.18)
    _card.add_theme_stylebox_override("panel", paper)
    add_child(_card)
    _card.add_child(_bar)
    _card.add_child(arranger)
    arranger.name = "Timeline"
    arranger.setup(app)
    vault.name = "Vault"
    _card.add_child(vault)
    vault.hide()
    vault.setup(app)
    vault.notice.connect(app.hud.notice)
    vault.changed.connect(_sync)
    vault.apply_requested.connect(_place_effect)
    arranger.bind_vault(vault)
    vault.bind_clip_history(arranger)
    vault.set_reference_check(arranger.references_scene)
    vault.sculpt_committed.connect(_sculpt)
    app.probe.selection_changed.connect(_device_selection)
    arranger.selection_changed.connect(_selection)
    arranger.timing_previewed.connect(_timing_title)
    arranger.changed.connect(_sync)
    _button("Classic", "传统", 12, 68, set_minimal.bind(false))
    _button("Minimal", "极简", 80, 68, set_minimal.bind(true))
    _button("Recording", "录制工作台", 158, 108, _open_recording)
    _name.add_theme_color_override("font_color", Style.INK)
    _name.add_theme_font_size_override("font_size", 16)
    _name.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
    _name.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
    _name.position = Vector2(282, 4)
    _name.mouse_filter = Control.MOUSE_FILTER_IGNORE
    _bar.add_child(_name)
    _button("Slower", "−", -450, 38, _rate.bind(-1))
    _button("Rate", "1×", -412, 78, _normal_rate)
    _button("Faster", "+", -334, 38, _rate.bind(1))
    _button("Undo", "撤销", -282, 62, arranger.undo)
    _button("Redo", "重做", -218, 62, arranger.redo)
    _button("Apply", "送回工程", -144, 92, app.commit_cues)
    _button("Close", "×", -50, 40, close)
    _buttons.Rate.tooltip_text = "恢复原速"
    _buttons.Close.accessibility_name = "收起编排"
    _buttons.Apply.tooltip_text = "送回工作台，重新生成演出预览"
    for node in [app.hud, app.hud.bottom, app.hud.panel, app.studio, app.cues, app.probe.panel]:
        node.visibility_changed.connect(_visibility)
    app.hud.bottom.item_rect_changed.connect(_layout)
    _layout()
    _visibility()


func _button(key: String, title: String, x: int, width: int, callback: Callable) -> void:
    var button := Button.new()
    button.name = key
    button.text = title
    button.focus_mode = Control.FOCUS_NONE
    button.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
    button.size = Vector2(width, 34)
    button.set_meta("x", x)
    _bar.add_child(button)
    _buttons[key] = button
    for state in ["normal", "disabled", "hover", "pressed"]:
        var fill := StyleBoxFlat.new()
        fill.bg_color = Color(Style.ORANGE, 0.21) if state in ["hover", "pressed"] else Color(Style.INK, 0.055)
        button.add_theme_stylebox_override(state, fill)
        button.add_theme_color_override("font_" + state + "_color", Style.INK)
    button.add_theme_color_override("font_disabled_color", Color(Style.INK, 0.36))
    button.add_theme_color_override("font_color", Style.INK)
    button.pressed.connect(callback)


func _device_selection(id: int) -> void:
    # The plan mirrors just the primary marker in 3D. Only an independent
    # stage pick may replace the full ordered selection sent on plan close.
    if _host.plan.visible: return
    _targets.clear()
    if id >= 0: _targets.append(_host.probe.index.rows[id].source.id)
    vault.set_fixture_ids(_targets)


func plan_selection() -> void:
    _targets.clear()
    var rows: Array = _host.probe.index.rows
    for id in _host.plan.selected_ids():
        if id >= 0 and id < rows.size():
            _targets.append(rows[id].source.id)
    vault.set_fixture_ids(_targets)


func dirty() -> bool:
    return arranger.dirty() or vault.dirty()


func add_changes(changes: Dictionary) -> void:
    if arranger.dirty():
        var edits := arranger.export_edits()
        var strokes := arranger.export_strokes()
        if not edits.is_empty(): changes["edits"] = edits
        if not strokes.is_empty(): changes["strokes"] = strokes
    if vault.dirty(): changes["vault"] = vault.export_changes()


func _selection() -> void:
    vault.set_selection(arranger.selected_clips())
    _sync()


func _sculpt(edits: Array) -> void:
    if not arranger.apply_sculpt(edits):
        _host.hud.notice("片段未改变，请检查时长、重叠和选区")


func _place_effect(payload: Dictionary) -> void:
    var sel := arranger.selection()
    if sel.is_empty():
        _host.hud.notice("请先选择轨道中的片段")
        return
    if not arranger.insert_stroke({"track": sel.track, "start": sel.start, "payload": payload}):
        _host.hud.notice("此处无法插入效果")


func toggle() -> void:
    if visible:
        close()
    else:
        open(minimal)


func open(compact: bool) -> void:
    if _host.plan.visible: _host.plan.close()
    if _host.building: _host.build_mode(false)
    if _host.studio.visible: _host.studio.close()
    _host.hud.show()
    _host.hud.panel.hide()
    if _host.probe.searching: _host.probe.cancel_search()
    if _host.probe.panel.visible: _host.probe.panel.close()
    if _host.cues.visible: _host.cues.toggle()
    _open = true
    set_minimal(compact)
    _visibility()


func close() -> void:
    _open = false
    _visibility()


func set_minimal(value: bool) -> void:
    var animate := visible and minimal != value
    minimal = value
    vault.visible = value
    arranger.set_minimal(value)
    _layout()
    _sync()
    if animate: _animate()


func _open_recording() -> void:
    _host.studio.recording_workspace(minimal)


func _animate() -> void:
    if _reveal: _reveal.kill()
    _reveal = create_tween().set_parallel().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
    _reveal.tween_property(_card, "modulate:a", 1.0, 0.15).from(0.42)
    _reveal.tween_property(arranger, "position:y", 48.0, 0.2).from(58.0)


func _visibility() -> void:
    var hud: CanvasLayer = _host.hud
    var active: bool = _open and hud.visible and hud.bottom.visible and not hud.panel.visible \
        and not _host.studio.visible and not _host.cues.visible and not _host.probe.panel.visible
    if visible == active: return
    visible = active
    if active:
        _layout()
        _sync()
        _animate()
    else:
        arranger.cancel_drag()
        arranger.release_focus()


func _layout() -> void:
    var deck: Control = _host.hud.bottom
    var h := 404 if minimal else 304
    _card.size = Vector2(deck.size.x, h)
    _card.position = deck.position - Vector2(0, h + 6)
    _bar.size = Vector2(deck.size.x, 46)
    var available := deck.size.x - _name.position.x - 465
    _name.visible = available >= 80
    _name.size = Vector2(maxf(1, available), 39)
    for b: Button in _buttons.values():
        var x: int = b.get_meta("x")
        b.position = Vector2(deck.size.x + x if x < 0 else x, 6)
    arranger.position = Vector2(8, 48)
    arranger.size = Vector2(deck.size.x - 16, h - 56 - (vault.HEIGHT + 6 if minimal else 0))
    vault.position = Vector2(8, h - vault.HEIGHT - 4)
    vault.size = Vector2(deck.size.x - 16, vault.HEIGHT)


# Preview motion only changes this label. Leave the committed multi-selection,
# sculpt draft and edit history alone until the drag is accepted.
func _timing_title(start: float, duration: float) -> void:
    var title := "%s      %.3f s  ·  %.3f s" % [arranger.selection_name(), start, duration]
    _name.text = title + ("  •" if arranger.dirty() else "")


func _sync() -> void:
    var sel := arranger.selection()
    if not sel.is_empty():
        _timing_title(sel.start, sel.duration)
    else:
        var title := "" if _host.data.has("arrangement") else "请重新生成工程预览"
        _name.text = title + ("  •" if arranger.dirty() else "")
    _buttons.Recording.tooltip_text = "极简时间线 · 效果存储台 · 统一效果创作台" if minimal else "编曲与时间线 · 节目 · 编程器"
    var retime := not str(sel.get("clip", "")).is_empty()
    for id in ["Slower", "Faster", "Rate"]:
        _buttons[id].disabled = not retime
    _buttons.Rate.text = String.num(sel.rate, 3) + "×" if retime else "—"
    _buttons.Undo.disabled = not arranger.can_undo()
    _buttons.Redo.disabled = not arranger.can_redo()
    _buttons.Apply.disabled = not _host._edit_pending()
    for id in ["Minimal", "Classic"]:
        var selected: bool = (id == "Minimal") == minimal
        var fill: StyleBoxFlat = _buttons[id].get_theme_stylebox("normal")
        fill.bg_color = Style.INK if selected else Color(Style.INK, 0.06)
        _buttons[id].add_theme_color_override("font_color", Style.IVORY if selected else Style.INK)


func _normal_rate() -> void:
    arranger.set_rate(1.0)


func _rate(step: int) -> void:
    var selected := arranger.selection()
    if selected.is_empty(): return
    for i in RATES.size():
        var choice: float = RATES[i] if step > 0 else RATES[-i - 1]
        if (choice - float(selected.rate)) * step > 0.000001:
            arranger.set_rate(choice)
            return


func _input(event: InputEvent) -> void:
    if not event is InputEventKey or not event.pressed or event.echo: return
    if _host.orbit or _host.hud.panel.visible or _host.studio.visible: return
    var focus := get_viewport().gui_get_focus_owner()
    if focus is LineEdit or focus is TextEdit:
        if visible and event.keycode == KEY_ESCAPE and _card.is_ancestor_of(focus):
            if focus is LineEdit and focus.has_ime_text():
                focus.cancel_ime()
            else:
                focus.release_focus()
            get_viewport().set_input_as_handled()
        return
    if event.ctrl_pressed and event.shift_pressed and event.keycode == KEY_M:
        open(not minimal)
    elif visible and event.keycode == KEY_ESCAPE and not arranger.dragging:
        close()
    elif visible and event.ctrl_pressed and event.keycode in [KEY_Z, KEY_Y]:
        if event.keycode == KEY_Y or event.shift_pressed: arranger.redo()
        else: arranger.undo()
    else: return
    get_viewport().set_input_as_handled()
