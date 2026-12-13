extends Control
## Inline cue editing. The editor owns the document, timebase and undo history.
signal command(action: String, value: Variant)

const Style = preload("res://hud/style.gd")
const TC = preload("res://cues/timecode.gd")
const WIDTHS := {
    # Minimum and preferred widths. The name receives all remaining space.
    "add": Vector2(58, 76), "time": Vector2(91, 100), "rename": Vector2.ZERO,
    "color": Vector2(54, 64), "delete": Vector2(38, 46),
    "set_a": Vector2(32, 42), "a": Vector2(91, 100),
    "set_b": Vector2(32, 42), "b": Vector2(91, 100),
    "loop": Vector2(56, 66), "clear": Vector2(40, 50),
    "undo": Vector2(28, 34), "redo": Vector2(28, 34),
    "commit": Vector2(92, 108), "close": Vector2(28, 32),
}
const GROUPS := ["set_a", "undo", "commit"]
const SWATCHES := [Style.ORANGE, Color("b84944"), Color("994362"),
    Style.COPPER, Color("a47526"), Style.INK]

var _app: Node
var _buttons: Dictionary[String, Button] = {}
var _fields: Dictionary[String, LineEdit] = {}
var _values: Dictionary[String, String] = {}
var _seams := PackedFloat32Array()
var _editing := ""
var _selected := -1
var _color := Style.ORANGE
var _looping := false


func setup(app: Node) -> void:
    _app = app
    mouse_filter = MOUSE_FILTER_STOP
    mouse_force_pass_scroll_events = false
    focus_mode = FOCUS_CLICK
    _button("add", "＋ 标记", "在播放头添加标记  Insert")
    _field("time", "标记时间 · 方向键调一帧 · Shift 微调 1 毫秒", "--:--.---")
    _field("rename", "标记名称  Enter", "选中标记后改名")
    _button("color", "换色", "切换标记颜色")
    _button("delete", "删除", "删除选中的标记  Delete")
    _button("set_a", "设 A", "在播放头设置循环起点")
    _field("a", "循环起点", "--:--.---")
    _button("set_b", "设 B", "在播放头设置循环终点")
    _field("b", "循环终点", "--:--.---")
    _button("loop", "循环", "启用或暂停 A/B 循环")
    _button("clear", "清除", "清除循环范围")
    _button("undo", "", "撤销  Ctrl+Z")
    _button("redo", "", "重做  Ctrl+Shift+Z")
    _button("commit", "送至工作台", "将本次编辑送至工作台")
    _button("close", "", "关闭标记轨道  Esc")
    resized.connect(_layout)
    visibility_changed.connect(_visibility)
    _layout()
    sync([], -1, null, false, false, false)


func _box(fill: Color, edge := Color.TRANSPARENT) -> StyleBoxFlat:
    var box := StyleBoxFlat.new()
    box.bg_color = fill
    box.set_corner_radius_all(3)
    box.set_border_width_all(1)
    box.border_color = edge
    return box


func _button(key: String, label: String, hint: String) -> void:
    var b := Button.new()
    b.name = key.to_pascal_case()
    b.accessibility_name = hint
    b.tooltip_text = hint
    b.focus_mode = FOCUS_NONE
    b.mouse_force_pass_scroll_events = false
    b.clip_text = true
    b.text = label
    if key in ["color", "loop"]:
        b.alignment = HORIZONTAL_ALIGNMENT_RIGHT
    b.add_theme_font_override("font", _app.face)
    b.add_theme_font_size_override("font_size", 14)
    var primary := key == "commit"
    var normal := Style.INK if primary else Color(Style.ORANGE, 0.18) if key == "add" else Color.TRANSPARENT
    var hot := Style.ORANGE if primary else Color(Style.ORANGE, 0.14)
    var styles := {
        "normal": normal, "hover": hot, "pressed": Color(Style.ORANGE, 0.42),
        "disabled": Color(Style.INK, 0.06) if primary else Color.TRANSPARENT,
    }
    for state in styles:
        var box := _box(styles[state])
        box.content_margin_right = 7 if key in ["color", "loop"] else 1
        b.add_theme_stylebox_override(state, box)
    b.add_theme_color_override("font_color", Style.IVORY if primary else Style.INK)
    b.add_theme_color_override("font_hover_color", Style.INK)
    b.add_theme_color_override("font_pressed_color", Style.INK)
    b.add_theme_color_override("font_disabled_color", Color(Style.INK, 0.44))
    b.pressed.connect(_invoke.bind(key))
    if key in ["color", "loop", "undo", "redo", "close"]:
        b.draw.connect(_icon.bind(key))
    _buttons[key] = b
    add_child(b)


func make_time_field() -> LineEdit:
    # Unparented and unbound so the playhead can use its own edit lifecycle.
    var field := LineEdit.new()
    field.alignment = HORIZONTAL_ALIGNMENT_CENTER
    field.select_all_on_focus = true
    field.keep_editing_on_text_submit = true
    field.context_menu_enabled = false
    field.mouse_force_pass_scroll_events = false
    field.add_theme_constant_override("minimum_character_width", 1)
    if _app:
        field.add_theme_font_override("font", _app.hud.latin_face if _app.hud.latin_face else _app.face)
    field.add_theme_font_size_override("font_size", 14)
    for state in ["normal", "read_only", "focus"]:
        var edge := Style.ORANGE if state == "focus" else Color(Style.INK, 0.16)
        var box := _box(Style.IVORY if state == "focus" else Color(Style.INK, 0.025), edge)
        box.content_margin_left = 6
        box.content_margin_right = 6
        field.add_theme_stylebox_override(state, box)
    field.add_theme_color_override("font_color", Style.INK)
    field.add_theme_color_override("font_placeholder_color", Color(Style.INK, 0.47))
    field.add_theme_color_override("font_selected_color", Style.INK)
    field.add_theme_color_override("selection_color", Color(Style.ORANGE, 0.36))
    field.add_theme_color_override("caret_color", Style.INK)
    return field


func _field(key: String, hint: String, placeholder: String) -> void:
    var field := make_time_field()
    field.name = key.to_pascal_case()
    field.accessibility_name = hint
    field.tooltip_text = hint if key == "rename" else hint + "  ·  分:秒.毫秒"
    field.placeholder_text = placeholder
    if key == "rename":
        field.alignment = HORIZONTAL_ALIGNMENT_LEFT
        field.add_theme_font_override("font", _app.face)
    field.focus_entered.connect(_begin.bind(key))
    field.focus_exited.connect(_blur.bind(key))
    field.text_submitted.connect(func(_text: String): finish_edit(true))
    field.gui_input.connect(_key.bind(field))
    _fields[key] = field
    _values[key] = ""
    add_child(field)


func _layout() -> void:
    _seams.clear()
    var fit := clampf((size.x - 900.0) / 200.0, 0.0, 1.0)
    var gap := 4 if size.x >= 1150 else 2
    var group_gap := 18 if size.x >= 1150 else 8
    var space := size.x - 16 - gap * (WIDTHS.size() - 1) - group_gap * GROUPS.size()
    var widths: Dictionary[String, float] = {}
    for key in WIDTHS:
        var bounds: Vector2 = WIDTHS[key]
        widths[key] = floorf(lerpf(bounds.x, bounds.y, fit))
        space -= widths[key]
    widths["rename"] = space
    var x := 8.0
    for key in WIDTHS:
        if key in GROUPS:
            _seams.append(x + (group_gap - gap) * 0.5)
            x += group_gap
        var item: Control = _fields[key] if _fields.has(key) else _buttons[key]
        var width := widths[key]
        item.position = Vector2(x, roundf((size.y - 28) * 0.5))
        item.size = Vector2(maxf(1, width), 28)
        x += width + gap
    queue_redraw()


func _draw() -> void:
    for x in _seams:
        draw_rect(Rect2(roundf(x), 9, 1, size.y - 18), Color(Style.INK, 0.16))


func _icon(key: String) -> void:
    var b := _buttons[key]
    var c := b.size * 0.5 + Vector2.DOWN * int(b.button_pressed)
    var ink := Color(Style.INK, 0.34 if b.disabled else 1.0)
    match key:
        "color":
            b.draw_circle(Vector2(11, c.y), 5, ink if b.disabled else _color, true, -1, true)
        "loop":
            b.draw_circle(Vector2(15, c.y), 4, Style.ORANGE if _looping else ink,
                _looping, -1.0 if _looping else 1.4, true)
            if _looping:
                b.draw_rect(Rect2(7, 26, b.size.x - 14, 2), Style.ORANGE)
        "close":
            for side in [-1, 1]:
                var span := Vector2(5, 5 * side)
                b.draw_line(c - span, c + span, ink, 1.6, true)
        "undo", "redo":
            var d := 1 if key == "undo" else -1
            var tip := c + Vector2(-7 * d, -3)
            b.draw_polyline(PackedVector2Array([tip + Vector2(4 * d, -4), tip, tip + Vector2(4 * d, 4)]), ink, 1.6, true)
            b.draw_line(tip, c + Vector2(d, -3), ink, 1.6, true)
            var start := -PI / 2 if d == 1 else PI / 2
            b.draw_arc(c + Vector2(d, 1.5), 4.5, start, start + PI, 20, ink, 1.6, true)
            b.draw_line(c + Vector2(d, 6), c + Vector2(-4 * d, 6), ink, 1.6, true)


func sync(markers: Array, selected: int, loop: Variant, can_undo: bool, can_redo: bool, dirty: bool) -> void:
    if _selected != selected and _editing in ["time", "rename"]:
        finish_edit(false)
    _selected = selected
    var valid := selected >= 0 and selected < markers.size()
    var mark: Dictionary = markers[selected] if valid else {}
    var raw_color := str(mark.get("color", ""))
    _color = Color.from_string(raw_color, Style.ORANGE) if not raw_color.is_empty() else Style.ORANGE
    _looping = loop != null and loop.enabled
    _values.time = TC.format_time(mark.t) if valid else ""
    _values.rename = str(mark.text) if valid else ""
    _fields["rename"].placeholder_text = "标记名称" if valid else "选中标记"
    _values.a = TC.format_time(loop.start) if loop != null else ""
    _values.b = TC.format_time(loop.end) if loop != null else ""
    for key in _fields:
        var field := _fields[key]
        var enabled := valid or key in ["a", "b"]
        field.editable = enabled
        field.focus_mode = FOCUS_ALL if enabled else FOCUS_NONE
        if key != _editing and field.text != _values[key]:
            field.text = _values[key]
    _buttons["color"].disabled = not valid
    _buttons["delete"].disabled = not valid
    _buttons["clear"].disabled = loop == null
    _buttons["undo"].disabled = not can_undo
    _buttons["redo"].disabled = not can_redo
    _buttons["commit"].disabled = not dirty
    for b in _buttons.values():
        b.mouse_default_cursor_shape = CURSOR_ARROW if b.disabled else CURSOR_POINTING_HAND
    _buttons["color"].queue_redraw()
    _buttons["loop"].queue_redraw()


func _invoke(key: String) -> void:
    finish_edit(true)
    if _buttons[key].disabled:
        return
    if key == "color":
        var next := 0
        for i in SWATCHES.size():
            if SWATCHES[i].to_html(false) == _color.to_html(false):
                next = (i + 1) % SWATCHES.size()
                break
        command.emit(key, "#" + SWATCHES[next].to_html(false))
    else:
        command.emit(key, null)


func focus_name() -> void:
    var field := _fields["rename"]
    if field.editable and is_visible_in_tree():
        field.grab_focus()
        field.edit()
        field.select_all()


func _begin(key: String) -> void:
    _editing = key


func has_draft() -> bool:
    return not _editing.is_empty() and _fields[_editing].text != _values[_editing]


func _blur(key: String) -> void:
    if _editing == key:
        finish_edit(is_visible_in_tree())


func _visibility() -> void:
    if not is_visible_in_tree():
        finish_edit(false)


func _key(event: InputEvent, field: LineEdit) -> void:
    if event is InputEventKey and event.pressed and event.keycode == KEY_ESCAPE:
        field.accept_event()
        finish_edit(false)


func finish_edit(commit: bool) -> void:
    if _editing.is_empty():
        return
    var key := _editing
    var field := _fields[key]
    var text := field.text if key == "rename" else field.text.strip_edges()
    # Clear the active field before releasing focus, which can synchronously emit focus_exited.
    _editing = ""
    if field.has_focus():
        field.release_focus()
    field.deselect()
    field.text = _values[key]
    if not commit or text == _values[key]:
        return
    if key == "rename":
        command.emit(key, text)
        return
    var seconds: float = TC.parse_time(text)
    if seconds < 0 or not is_finite(seconds):
        _app.hud.notice("请输入秒数或分:秒.毫秒")
        return
    command.emit(key, seconds)
