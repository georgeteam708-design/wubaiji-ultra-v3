extends Control
## Only the visible panel intercepts pointer events. The workshop owns selection and undo.
signal changed(field: String, value: float)
signal action(command: String)

const Bar := preload("res://sandbox/bar.gd")
const FIELDS := ["x", "z", "yaw", "scale"]
const LABELS := ["X 轴", "Z 轴", "旋转", "缩放"]
const UNITS := ["m", "m", "°", "×"]
const LOW := [-10000.0, -10000.0, 0.0, 0.25]
const HIGH := [10000.0, 10000.0, 360.0, 4.0]
const STEP := [0.1, 0.1, 1.0, 0.05]
const INK := Color("332921")
const DIM := Color("736154")
const ORANGE := Color("ff7425")
const PAPER := Color("fff7ecf8")
const RULE := Color("563a282d")
const RED := Color("ad3e25")

var _face: Font
var _title := ""
var _values: Array[float] = []
var _edits: Array[LineEdit] = []
var _minus: Array[Button] = []
var _plus: Array[Button] = []
var _close: Button
var _copy: Button
var _delete: Button


func _ready() -> void:
    get_viewport().size_changed.connect(_layout)
    _layout()


func setup(face: Font) -> void:
    _face = face if face else ThemeDB.fallback_font
    mouse_filter = MOUSE_FILTER_STOP
    mouse_force_pass_scroll_events = false
    theme = Theme.new()
    theme.default_font = _face
    if _edits.is_empty():
        _close = _button("done", "完成", _command.bind("done"))
        _copy = _button("duplicate", "复制", _command.bind("duplicate"))
        _copy.tooltip_text = "Ctrl+D  等距复制\nCtrl+Shift+D  自动找空位"
        _delete = _button("delete", "删除", _command.bind("delete"))
        for i in FIELDS.size():
            _values.append(1.0 if i == 3 else 0.0)
            _minus.append(_button(FIELDS[i] + "_minus", "减少" + LABELS[i], _commit.bind(i, -1)))
            _edits.append(_editor(i))
            _plus.append(_button(FIELDS[i] + "_plus", "增加" + LABELS[i], _commit.bind(i, 1)))
    _layout()


func _button(id: String, title: String, callback: Callable) -> Button:
    var b := Button.new()
    b.name = id
    b.accessibility_name = title
    b.mouse_filter = MOUSE_FILTER_STOP
    b.mouse_force_pass_scroll_events = false
    b.mouse_default_cursor_shape = CURSOR_POINTING_HAND
    b.focus_mode = FOCUS_NONE
    var blank := StyleBoxEmpty.new()
    for state in ["normal", "hover", "pressed", "focus", "hover_pressed"]:
        b.add_theme_stylebox_override(state, blank)
    b.pressed.connect(callback)
    b.mouse_entered.connect(queue_redraw)
    b.mouse_exited.connect(queue_redraw)
    b.button_down.connect(queue_redraw)
    b.button_up.connect(queue_redraw)
    add_child(b)
    return b


func _editor(i: int) -> LineEdit:
    var edit := LineEdit.new()
    edit.name = FIELDS[i]
    edit.accessibility_name = LABELS[i]
    edit.tooltip_text = "%s – %s %s" % [_format(LOW[i]), _format(HIGH[i]), UNITS[i]]
    edit.alignment = HORIZONTAL_ALIGNMENT_CENTER
    edit.mouse_filter = MOUSE_FILTER_STOP
    edit.mouse_force_pass_scroll_events = false
    edit.select_all_on_focus = true
    edit.keep_editing_on_text_submit = true
    edit.add_theme_constant_override("minimum_character_width", 1)
    edit.add_theme_color_override("font_color", INK)
    edit.add_theme_color_override("caret_color", INK)
    edit.add_theme_color_override("font_selected_color", INK)
    edit.add_theme_color_override("selection_color", Color("ffc296"))
    edit.add_theme_stylebox_override("normal", StyleBoxEmpty.new())
    edit.add_theme_stylebox_override("focus", StyleBoxEmpty.new())
    edit.text = _format(_values[i])
    edit.text_submitted.connect(func(_text: String): _commit(i))
    edit.text_changed.connect(func(_text: String): queue_redraw())
    edit.focus_entered.connect(queue_redraw)
    edit.focus_exited.connect(_commit.bind(i))
    edit.gui_input.connect(_key.bind(i))
    add_child(edit)
    return edit


func sync(title: String, row: Dictionary) -> void:
    var reset := title != _title
    _title = title
    for i in FIELDS.size():
        var value := float(row[FIELDS[i]])
        if i == 2 and (value < 0.0 or value > 360.0):
            value = wrapf(value, 0.0, 360.0)
        if reset or value != _values[i]:
            _values[i] = value
            _edits[i].text = _format(value)
            queue_redraw()


func _format(value: float) -> String:
    return String.num(value, 3)


func _parse(text: String, i: int) -> float:
    var raw := text.strip_edges()
    # Decimal entry only. Reject scientific notation before the engine parses a huge exponent.
    if raw.containsn("e") or not raw.is_valid_float():
        return NAN
    var value := raw.to_float()
    return value if is_finite(value) and value >= LOW[i] and value <= HIGH[i] else NAN


func _commit(i: int, direction := 0) -> bool:
    var edit := _edits[i]
    var old := _values[i]
    var value := old if edit.text == _format(old) else _parse(edit.text, i)
    queue_redraw()
    if not is_finite(value) or not is_visible_in_tree():
        edit.text = _format(old)
        return false
    if direction:
        value = clampf(value + STEP[i] * direction, LOW[i], HIGH[i])
    edit.text = _format(value)
    if old != value:
        _values[i] = value
        changed.emit(FIELDS[i], value)
    # The workshop synchronously restores the previous value on a collision.
    return _values[i] == (wrapf(value, 0.0, 360.0) if FIELDS[i] == "yaw" else value)


func _command(command: String) -> void:
    for i in _edits.size():
        if _edits[i].has_focus():
            if command == "delete":
                _edits[i].text = _format(_values[i])
            elif command in ["duplicate", "duplicate_fresh"] and not _commit(i):
                return
            _edits[i].release_focus()
    action.emit(command)


func _key(event: InputEvent, i: int) -> void:
    if not event is InputEventKey or not event.pressed:
        return
    match event.keycode:
        KEY_D:
            if not event.is_command_or_control_pressed() or event.alt_pressed:
                return
            if not event.echo:
                _command("duplicate_fresh" if event.shift_pressed else "duplicate")
        KEY_ESCAPE:
            _edits[i].text = _format(_values[i])
            _edits[i].release_focus()
        KEY_UP, KEY_DOWN:
            if not event.echo:
                _commit(i, 1 if event.keycode == KEY_UP else -1)
        _:
            return
    accept_event()


func _unhandled_key_input(_event: InputEvent) -> void:
    # The scene also binds numbers and Delete. Only shield keys while editing a value.
    if is_visible_in_tree() and get_viewport().gui_get_focus_owner() in _edits:
        get_viewport().set_input_as_handled()


static func edit_area(view: Vector2) -> Rect2:
    var area := Bar.navigation_area(view)
    # Reserve the camera rail even at the outermost edge of the handle hit disk.
    area.size.x -= 4
    var required := 224 + 8 + (234 if view.x < 900 else 254)
    return area if area.size.x >= required else Rect2(Vector2.ZERO, view)


func _layout() -> void:
    if not is_inside_tree() or _edits.is_empty():
        return
    var view := get_viewport_rect().size
    var narrow := view.x < 900
    var margin := 12.0 if narrow else 26.0
    var top := 101.0 if view.y < 540 else 115.0
    var w := minf(234 if narrow else 254, view.x - 2 * margin)
    var room := view.y - Bar.HUD - Bar.bottom_reserve(view) - 10
    var h := clampf(view.y - top - (182.0 if narrow else 225.0), clampf(room, 164, 180), 268)
    if narrow and view.x < w + 244:
        # In portrait mode the controls and the property editor stack vertically.
        h = clampf(view.y - 376.0, 180.0, h)
    position = Vector2(edit_area(view).end.x - margin - w, top)
    size = Vector2(w, h)
    var header := maxf(32, roundf(h * 0.18))
    # Copy/delete also live on the selection toolbar. Keep space for the edits.
    var footer := roundf(h * 0.19) if h >= 180 else 0.0
    var stride := (h - header - footer) / 4.0
    var side := minf(32, floorf(stride - 3))
    _close.position = Vector2(w - 41, roundf((header - 32) / 2))
    _close.size = Vector2(32, 32)
    for i in FIELDS.size():
        var y := roundf(header + stride * (i + 0.5) - side * 0.5)
        _minus[i].position = Vector2(53, y)
        _plus[i].position = Vector2(w - side - 11, y)
        _minus[i].size = Vector2(side, side)
        _plus[i].size = Vector2(side, side)
        var e := _edits[i]
        e.position = Vector2(54 + side, y)
        e.add_theme_font_size_override("font_size", 14 if narrow else 16)
        e.size = Vector2(w - 85 - 2 * side, side)
    for i in 2:
        var b := _copy if i == 0 else _delete
        b.visible = footer > 0
        if not b.visible:
            continue
        b.position = Vector2(11 + i * (w / 2 - 8), h - footer + 5)
        b.size = Vector2(w / 2 - 14, footer - 12)
    queue_redraw()


func _text(words: String, rect: Rect2, px: int, color: Color) -> void:
    var baseline := rect.get_center().y + (_face.get_ascent(px) - _face.get_descent(px)) / 2
    draw_string(_face, Vector2(rect.position.x, roundf(baseline)), words,
        HORIZONTAL_ALIGNMENT_CENTER, rect.size.x, px, color)


func _tint(b: Button, resting := INK) -> Color:
    if b.is_pressed() or b.is_hovered():
        draw_rect(b.get_rect(), ORANGE if b.is_pressed() else Color("ffdfc5"))
        return INK
    return resting


func _draw() -> void:
    if not _face or _edits.is_empty():
        return
    var w := size.x
    var h := size.y
    var edge := PackedVector2Array([Vector2(0, 13), Vector2(13, 0), Vector2(w, 0),
        Vector2(w, h - 13), Vector2(w - 13, h), Vector2(0, h)])
    draw_set_transform(Vector2(0, 4))
    draw_colored_polygon(edge, Color("26150830"))
    draw_set_transform(Vector2.ZERO)
    draw_colored_polygon(edge, PAPER)
    var cy := _close.get_rect().get_center().y
    for i in 3:
        var p := Vector2(12 + i * 8, cy + 7)
        draw_colored_polygon(PackedVector2Array([p, p + Vector2(8,-14),
            p + Vector2(13,-14), p + Vector2(5,0)]), ORANGE)
    var pt := 19
    while pt > 12 and _face.get_string_size(_title, HORIZONTAL_ALIGNMENT_LEFT, -1, pt).x > w - 98:
        pt -= 1
    var title_width := minf(_face.get_string_size(_title, HORIZONTAL_ALIGNMENT_LEFT, -1, pt).x + 1, w - 98)
    _text(_title, Rect2(51, 0, title_width, cy * 2), pt, INK)
    var cross := _tint(_close, DIM)
    var c := _close.get_rect().get_center()
    for d in [Vector2(5, 5), Vector2(5, -5)]:
        draw_line(c - d, c + d, cross, 1.7, true)
    draw_line(Vector2(12, cy * 2 - 1), Vector2(w - 12, cy * 2 - 1), RULE, 1)
    for i in FIELDS.size():
        _draw_field(i)
    for b in [_copy, _delete]:
        if not b.visible:
            continue
        var r: Rect2 = b.get_rect()
        draw_rect(r, Color("f0e5d7"))
        var tint := _tint(b, INK if b == _copy else RED)
        _text(b.accessibility_name, Rect2(r.position + Vector2(16,0), r.size - Vector2(16,0)), 14, tint)
        var icon := r.get_center() - Vector2(17, 0)
        if b == _copy:
            draw_rect(Rect2(icon - Vector2(6, 6), Vector2(9, 9)), tint, false, 1.3)
            draw_rect(Rect2(icon - Vector2(2, 2), Vector2(9, 9)), tint, false, 1.3)
        else:
            draw_rect(Rect2(icon - Vector2(4, 3), Vector2(9, 9)), tint, false, 1.3)
            draw_line(icon + Vector2(-6,-5), icon + Vector2(7,-5), tint, 1.5)
            draw_line(icon + Vector2(-2,-7), icon + Vector2(3,-7), tint, 1.5)


func _draw_field(i: int) -> void:
    var edit := _edits[i]
    var r := _minus[i].get_rect().merge(_plus[i].get_rect())
    var active := edit.has_focus()
    draw_rect(r, Color("ffffff") if active else Color("fffcf8"))
    draw_rect(r, RULE, false)
    if active:
        var accent := RED if is_nan(_parse(edit.text, i)) else ORANGE
        draw_rect(Rect2(r.position.x, r.end.y - 2, r.size.x, 2), accent)
    _text(LABELS[i], Rect2(8, r.position.y, 40, r.size.y), 14, INK)
    _text(UNITS[i], Rect2(_plus[i].position.x - 20, r.position.y, 18, r.size.y), 14, DIM)
    for b in [_minus[i], _plus[i]]:
        var tint := _tint(b, DIM)
        var center: Vector2 = b.get_rect().get_center()
        draw_line(center - Vector2(5, 0), center + Vector2(5, 0), tint, 1.6)
        if b == _plus[i]:
            draw_line(center - Vector2(0, 5), center + Vector2(0, 5), tint, 1.6)
