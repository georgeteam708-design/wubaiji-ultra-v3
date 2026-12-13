extends Control
## A local cursor browses the existing probe index. Only Focus changes the
## stage selection. No new timeline, device registry or renderer resources.
const Style := preload("res://hud/style.gd")
const OPEN_HEIGHT := 151
const CLOSED_HEIGHT := 40

signal folded
signal locate_requested(id: int)
signal cues_requested
signal build_requested

var expanded := true
var cursor := -1
var query := LineEdit.new()
var _matches := PackedInt32Array()
var _match_index := 0
var _anchor := -1
var _selection := -1
var _app: Node
var _stamp := -1
var _live := {}
var _point := Vector3.ZERO
var _header: Button
var _previous: Button
var _next: Button
var _focus: Button
var _body := Control.new()
var _reveal: Tween


func setup(host: Node) -> void:
    _app = host
    name = "Production"
    mouse_filter = MOUSE_FILTER_STOP
    mouse_force_pass_scroll_events = false
    _header = _action(self, "Fold", "设备", Rect2(0, 0, 404, 38), _toggle)
    _header.draw.connect(_draw_header)
    _setup_filter()
    add_child(_body)
    _body.name = "Device"
    _body.position = Vector2(0, 38)
    _body.size = Vector2(404, OPEN_HEIGHT - 38)
    _body.mouse_filter = MOUSE_FILTER_STOP
    _body.mouse_force_pass_scroll_events = false
    _body.draw.connect(_draw_body)
    _previous = _action(_body, "Previous", "上一台", Rect2(287, 0, 57, 34), _step.bind(-1))
    _next = _action(_body, "Next", "下一台", Rect2(347, 0, 57, 34), _step.bind(1))
    _focus = _action(_body, "Locate", "聚焦", Rect2(0, 68, 130, 36), _locate)
    _action(_body, "Cues", "标记", Rect2(137, 68, 130, 36), cues_requested.emit)
    _action(_body, "Build", "建造", Rect2(274, 68, 130, 36), build_requested.emit)
    visibility_changed.connect(_sync)
    _sync()


func _setup_filter() -> void:
    query.name = "DeviceFilter"
    query.position = Vector2(111, 4)
    query.size = Vector2(153, 30)
    query.max_length = 256
    query.placeholder_text = "筛选设备"
    query.accessibility_name = "按设备名称或类型筛选"
    query.tooltip_text = "筛选设备   Ctrl+F"
    query.clear_button_enabled = true
    query.keep_editing_on_text_submit = true
    query.add_theme_font_size_override("font_size", 14)
    for state in ["normal", "focus"]:
        var plate := StyleBoxFlat.new()
        plate.bg_color = Color(Style.INK, 0.05)
        plate.set_content_margin_all(4)
        plate.content_margin_left = 8
        plate.border_color = Style.ORANGE
        plate.border_width_bottom = 2 if state == "focus" else 0
        query.add_theme_stylebox_override(state, plate)
    for key in ["font_color", "font_selected_color", "clear_button_color"]:
        query.add_theme_color_override(key, Style.INK)
    query.add_theme_color_override("font_placeholder_color", Color(Style.INK, 0.64))
    query.add_theme_color_override("selection_color", Color(Style.ORANGE, 0.33))
    query.add_theme_color_override("caret_color", Style.ORANGE)
    query.text_changed.connect(_filter)
    query.text_submitted.connect(func(_text): _locate())
    add_child(query)


func focus_filter() -> void:
    if not expanded:
        _toggle()
    query.grab_focus()
    query.select_all()


func handle_filter_key(event: InputEventKey) -> bool:
    if not query.has_focus():
        return false
    if query.has_ime_text():
        if event.keycode == KEY_ESCAPE:
            query.cancel_ime()
            return true
        return false
    if event.keycode == KEY_ESCAPE and not query.text.is_empty():
        query.text = ""
        _filter("")
        return true
    if event.keycode in [KEY_UP, KEY_DOWN]:
        _step(1 if event.keycode == KEY_DOWN else -1)
        return true
    return false


func _filter(value: String) -> void:
    var text := value.strip_edges()
    if text.is_empty():
        _matches.clear()
        _choose(_anchor if _anchor >= 0 else cursor)
        _anchor = -1
        return
    if _anchor < 0:
        _anchor = cursor
    # Use the probe's precomputed keys and exact-name ranking. The unfiltered
    # case navigates rows by index, without allocating an all-device list.
    _matches = _app.probe.index.find(text, _app.probe.index.rows.size())
    _match_index = 0
    _choose(_matches[0] if not _matches.is_empty() else -1)


func _action(parent: Control, key: String, title: String, box: Rect2, action: Callable) -> Button:
    var button := Button.new()
    button.name = key
    button.accessibility_name = title
    button.mouse_default_cursor_shape = CURSOR_POINTING_HAND
    button.position = box.position
    button.size = box.size
    button.pressed.connect(action)
    var blank := StyleBoxEmpty.new()
    for state in ["normal", "hover", "pressed", "disabled", "focus", "hover_pressed"]:
        button.add_theme_stylebox_override(state, blank)
    if parent == _body:
        button.draw.connect(_draw_action.bind(button, title))
    parent.add_child(button)
    return button


func _toggle() -> void:
    expanded = not expanded
    _sync()
    folded.emit()
    if _reveal:
        _reveal.kill()
    if expanded:
        _reveal = create_tween().set_parallel().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
        _reveal.tween_property(_body, "modulate:a", 1.0, 0.14).from(0.0)
        _reveal.tween_property(_body, "position:y", 38.0, 0.16).from(31.0)


func _sync() -> void:
    size = Vector2(404, OPEN_HEIGHT if expanded else CLOSED_HEIGHT)
    _body.visible = expanded
    query.visible = expanded
    _header.size.x = 105 if expanded else size.x
    _header.accessibility_name = "收起设备" if expanded else "展开设备"
    _header.queue_redraw()
    set_process(false)
    if not is_visible_in_tree():
        query.release_focus()
        return
    if not expanded:
        return
    # Opening cues or building clears the scene probe. Retain the local
    # context until a different device is explicitly selected on stage.
    var current: int = _app.probe.selected
    if current >= 0 and current != _selection:
        if current != cursor:
            query.text = ""
            _matches.clear()
            _anchor = -1
            cursor = current
        elif not _matches.is_empty():
            _anchor = current
    _selection = current
    _choose(cursor)


func _step(direction: int) -> void:
    if not _matches.is_empty():
        _match_index = posmod(_match_index + direction, _matches.size())
        _choose(_matches[_match_index])
        query.grab_focus()
        return
    if not query.text.strip_edges().is_empty():
        return
    var count: int = _app.probe.index.rows.size()
    if count > 0:
        _choose(posmod(cursor + direction, count))


func _choose(id: int) -> void:
    var count: int = _app.probe.index.rows.size()
    var filtered := not query.text.strip_edges().is_empty()
    var available := _matches.size() if filtered else count
    _previous.disabled = available < 2
    _next.disabled = available < 2
    cursor = id if id >= 0 and id < count else (0 if available else -1)
    _focus.disabled = cursor < 0
    _body.tooltip_text = ""
    _stamp = -1
    _live = {}
    if cursor >= 0:
        _read_sample()
    set_process(cursor >= 0 and expanded and is_visible_in_tree())
    _header.queue_redraw()
    _body.queue_redraw()


func _locate() -> void:
    if cursor >= 0:
        locate_requested.emit(cursor)


func _process(_delta: float) -> void:
    _read_sample()


func _read_sample() -> void:
    var frame := clampi(floori(fposmod(_app.clock, _app.duration) * _app.data.fps),
        0, int(_app.data.frame_count) - 1)
    if frame == _stamp:
        return
    _stamp = frame
    var data: Dictionary = _app.probe.index.read(cursor)
    var point: Vector3 = _app.probe.index.position(cursor)
    if data != _live or point != _point:
        _live = data
        _point = point
        _body.queue_redraw()


func _draw_header() -> void:
    var hot := _header.is_hovered() or _header.has_focus()
    var count: int = _app.probe.index.rows.size()
    if hot:
        _header.draw_rect(Rect2(Vector2.ZERO, _header.size), Color(Style.ORANGE, 0.12))
    _header.draw_rect(Rect2(0, 11, 3, 16), Style.ORANGE)
    _header.draw_string(_app.face, Vector2(11, 25), "设备", 0, 105, 17, Style.INK)
    var caption := "%d 台" % count
    if expanded and not query.text.strip_edges().is_empty():
        caption = "%d / %d" % [_match_index + 1, _matches.size()] if _matches.size() else "无匹配"
    _header.draw_string(_app.face, Vector2(267, 24), caption, HORIZONTAL_ALIGNMENT_RIGHT, 136, 14, Color(Style.INK, 0.72))
    var dy := 3 if expanded else -3
    _header.draw_polyline(PackedVector2Array([Vector2(87, 19 + dy), Vector2(93, 19 - dy),
        Vector2(99, 19 + dy)]), Style.INK, 1.8, true)


func _draw() -> void:
    draw_line(Vector2(0, size.y - 1), Vector2(404, size.y - 1), Color(Style.INK, 0.18))


func _draw_action(button: Button, title: String) -> void:
    var hot := not button.disabled and (button.is_hovered() or button.has_focus())
    var tint := Color(Style.ORANGE, 0.23) if hot else Color(Style.INK, 0.06)
    button.draw_rect(Rect2(Vector2.ZERO, button.size), tint)
    button.draw_string(_app.face, Vector2(0, button.size.y * 0.5 + 5), title,
        HORIZONTAL_ALIGNMENT_CENTER, button.size.x, 15, Color(Style.INK, 0.38 if button.disabled else 1.0))


func _draw_body() -> void:
    if cursor < 0:
        var empty := "暂无设备" if _app.probe.index.rows.is_empty() else "未找到匹配设备"
        _body.draw_string(_app.face, Vector2(0, 35), empty, 1, 404, 16, Style.INK)
        return
    var row: Dictionary = _app.probe.index.rows[cursor]
    if cursor == _app.probe.selected:
        _body.draw_rect(Rect2(0, 9, 3, 16), Style.ORANGE)
    _body.draw_string(_app.face, Vector2(10, 23), str(row.name).replace("\n", " "), 0, 267, 18, Style.INK)
    _body.draw_string(_app.face, Vector2(10, 52), _live.status, 0, 283, 15, Style.INK)
    if _live.color.a > 0.0:
        _body.draw_rect(Rect2(384, 38, 16, 16), _live.color)
        _body.draw_rect(Rect2(384, 38, 16, 16), Color(Style.INK, 0.27), false, 1)
        _body.draw_rect(Rect2(302, 44, 73, 4), Color(Style.INK, 0.13))
        _body.draw_rect(Rect2(302, 44, 73 * clampf(_live.level, 0, 1), 4), Style.ORANGE)
