extends Control
## Read-only stage HUD. Only the visible card takes pointer events.
const Style = preload("res://hud/style.gd")
const WIDTH := 340
const PAGE := 6
const ROW := 40

signal selected(id: int)
signal focus_requested
signal clear_requested
signal search_requested

var query := LineEdit.new()
var searching := false
var focus_button: Button
var clear_button: Button
var results: Array[Button] = []
var _search_button: Button
var _prev: Button
var _next: Button
var _index: RefCounted
var _header: Control
var _font: Font
var _title: Font
var _heading_face: Font
var _heading_size := 22
var _heading := ""
var properties := preload("res://probe/settings.gd").new()
var _properties_button: Button
var _hits := PackedInt32Array()
var _cursor := 0
var _start := 0
var _row: Dictionary
var _live: Dictionary
var _left := false


func setup(app: Node, index: RefCounted) -> void:
    hide()
    _index = index
    _header = app.hud.top
    _font = app.face
    _title = app.hud.display_face
    theme = app.hud.screen.theme
    mouse_filter = MOUSE_FILTER_STOP
    mouse_force_pass_scroll_events = false
    clear_button = _action("关闭", Rect2(290, 6, 42, 40), clear_requested.emit)
    add_child(properties)
    properties.setup(app)
    _properties_button = _action("属性", Rect2(15, 94, 102, 36), toggle_properties)
    focus_button = _action("聚焦", Rect2(222, 94, 102, 36), focus_requested.emit)
    _search_button = _action("查找", Rect2(122, 94, 92, 36), search_requested.emit)
    _prev = _action("上一页", Rect2(232, 0, 42, 36), _page.bind(-1))
    _next = _action("下一页", Rect2(276, 0, 42, 36), _page.bind(1))
    for i in PAGE:
        var btn := _button(Rect2(10, 58 + i * ROW, WIDTH - 20, ROW - 1), _choose.bind(i))
        btn.draw.connect(_draw_result.bind(i))
        results.append(btn)
    _setup_query()
    get_viewport().size_changed.connect(_place)


func _button(area: Rect2, action: Callable) -> Button:
    var btn := Button.new()
    btn.position = area.position
    btn.size = area.size
    btn.focus_mode = FOCUS_NONE
    btn.mouse_default_cursor_shape = CURSOR_POINTING_HAND
    var blank := StyleBoxEmpty.new()
    for state in ["normal", "hover", "pressed", "disabled", "focus", "hover_pressed"]:
        btn.add_theme_stylebox_override(state, blank)
    btn.pressed.connect(action)
    add_child(btn)
    return btn


func _action(title: String, area: Rect2, action: Callable) -> Button:
    var btn := _button(area, action)
    btn.accessibility_name = title
    btn.draw.connect(_draw_action.bind(btn, title))
    return btn


func _setup_query() -> void:
    query.position = Vector2(47, 7)
    query.size = Vector2(236, 40)
    query.placeholder_text = "输入设备名称"
    query.clear_button_enabled = true
    query.keep_editing_on_text_submit = true
    query.max_length = 256
    query.add_theme_font_size_override("font_size", 18)
    for key in ["normal", "focus"]:
        query.add_theme_stylebox_override(key, StyleBoxEmpty.new())
    for key in ["font_color", "font_selected_color", "clear_button_color"]:
        query.add_theme_color_override(key, Style.INK)
    query.add_theme_color_override("font_placeholder_color", Color(Style.INK, 0.62))
    query.add_theme_color_override("selection_color", Color(Style.ORANGE, 0.38))
    query.add_theme_color_override("caret_color", Style.ORANGE)
    query.add_theme_color_override("clear_button_color_pressed", Style.ORANGE)
    query.text_changed.connect(_find)
    query.text_submitted.connect(func(_value): _choose(_cursor - _start))
    query.gui_input.connect(_navigate)
    add_child(query)


func _place() -> void:
    var viewport := get_viewport_rect().size
    var inset := preload("res://hud/navigation_layout.gd").INSET
    position = Vector2(inset if _left or searching else viewport.x - size.x - 16, _header.get_global_rect().end.y + 12)


func avoid(point: Vector2) -> void:
    if visible and not searching and get_global_rect().grow(38).has_point(point):
        _left = point.x > get_viewport_rect().size.x * 0.5
        _place()


func toggle_properties() -> void:
    if searching or _row.is_empty(): return
    if properties.visible:
        properties.dismiss()
    else:
        properties.present(_row)
    size.y = properties.position.y + properties.size.y if properties.visible else 142.0
    _place()
    queue_redraw()


func open_search() -> void:
    properties.dismiss()
    _properties_button.hide()
    searching = true
    tooltip_text = ""
    show()
    query.show()
    focus_button.hide()
    _search_button.hide()
    clear_button.tooltip_text = "关闭查找   Esc"
    clear_button.queue_redraw()
    _find(query.text)
    query.grab_focus()
    query.select_all()


func close() -> void:
    properties.dismiss()
    searching = false
    if query.has_focus():
        query.release_focus()
    hide()


func show_device(row: Dictionary) -> void:
    close()
    _row = row
    _live = {}
    var title: String = row.name
    _heading_face = _title if title.to_utf8_buffer().size() != title.length() else _font
    _heading_size = 22
    while _heading_size > 16 and _heading_face.get_string_size(title, 0, -1, _heading_size).x > 248:
        _heading_size -= 1
    _heading = _fit_name(title, _heading_face, _heading_size, 248)
    tooltip_text = title if title != _heading else ""
    query.hide()
    _prev.hide()
    _next.hide()
    for button in results:
        button.hide()
    _properties_button.show()
    focus_button.show()
    _search_button.show()
    clear_button.tooltip_text = "清除选择   Esc"
    clear_button.queue_redraw()
    size = Vector2(WIDTH, 142)
    _place()
    show()
    queue_redraw()


func update_live(live: Dictionary) -> void:
    if not searching and live != _live:
        _live = live
        queue_redraw()


func _fit_name(title: String, face: Font, pixels: int, width: int) -> String:
    # Keep the trailing device number visible even when the name is very long.
    if face.get_string_size(title, 0, -1, pixels).x <= width:
        return title
    var suffix := "…" + title.right(6)
    var length := mini(28, title.length() - 6)
    while length > 0 and face.get_string_size(title.left(length) + suffix, 0, -1, pixels).x > width:
        length -= 1
    return title.left(length) + suffix


func _find(value: String) -> void:
    if not searching:
        return
    _hits = _index.find(value, _index.rows.size())
    _cursor = 0
    _refresh_results()


func _refresh_results() -> void:
    _start = _cursor - _cursor % PAGE
    var count := mini(PAGE, _hits.size() - _start)
    var footer := 51 if _hits.is_empty() or _hits.size() > PAGE else 10
    size = Vector2(WIDTH, 58 + footer + mini(PAGE, _hits.size()) * ROW)
    _place()
    _prev.position.y = size.y - 44
    _next.position.y = size.y - 44
    _prev.visible = _hits.size() > PAGE
    _next.visible = _prev.visible
    _prev.disabled = _start == 0
    _next.disabled = _start + PAGE >= _hits.size()
    for i in PAGE:
        var btn := results[i]
        btn.visible = i < count
        if btn.visible:
            var row: Dictionary = _index.rows[_hits[_start + i]]
            btn.accessibility_name = row.name
            btn.tooltip_text = row.name
            btn.queue_redraw()
    queue_redraw()


func _choose(i: int) -> void:
    if searching and i >= 0 and _start + i < _hits.size():
        selected.emit(_hits[_start + i])


func _page(direction: int) -> void:
    if not query.has_focus():
        query.grab_focus()
    var destination := _start + PAGE * direction
    if destination >= 0 and destination < _hits.size():
        _cursor = destination
        _refresh_results()


func _navigate(event: InputEvent) -> void:
    if not event is InputEventKey or not event.pressed or query.has_ime_text():
        return
    match event.keycode:
        KEY_UP, KEY_DOWN:
            _cursor = clampi(_cursor + (1 if event.keycode == KEY_DOWN else -1), 0, maxi(0, _hits.size()-1))
            _refresh_results()
        KEY_PAGEUP, KEY_PAGEDOWN:
            _page(1 if event.keycode == KEY_PAGEDOWN else -1)
        _: return
    query.accept_event()


func _gui_input(event: InputEvent) -> void:
    if not searching or not event is InputEventMouseButton or not event.pressed:
        return
    if event.button_index in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN]:
        _page(1 if event.button_index == MOUSE_BUTTON_WHEEL_DOWN else -1)
        accept_event()


func _draw() -> void:
    var h := size.y
    var shape := PackedVector2Array([Vector2(0, 9), Vector2(9, 0), Vector2(WIDTH, 0),
        Vector2(WIDTH, h-9), Vector2(WIDTH-9, h), Vector2(0, h)])
    draw_set_transform(Vector2(0, 5))
    draw_colored_polygon(shape, Color(Style.INK, 0.2))
    draw_set_transform(Vector2.ZERO)
    draw_colored_polygon(shape, Color(Style.IVORY, 0.98))
    if searching:
        _glass(self, Vector2(27, 26), Style.INK)
        draw_line(Vector2(17, 50), Vector2(323, 50), Style.ORANGE, 2)
        if _hits.is_empty() or _hits.size() > PAGE:
            var summary := "未找到设备"
            if not _hits.is_empty():
                summary = "%d – %d   /   %d" % [_start + 1, mini(_start + PAGE, _hits.size()), _hits.size()]
            draw_string(_font, Vector2(20, h-20), summary, HORIZONTAL_ALIGNMENT_LEFT, 200, 16, Style.INK)
    elif not _row.is_empty():
        _draw_device()


func _draw_device() -> void:
    draw_line(Vector2(17, 37), Vector2(26, 15), Style.ORANGE, 5, true)
    draw_string(_heading_face, Vector2(36, 34), _heading, HORIZONTAL_ALIGNMENT_LEFT, 248, _heading_size, Style.INK)
    draw_circle(Vector2(26, 60), 8, _live.get("color", Style.IVORY), true, -1, true)
    draw_circle(Vector2(26, 60), 8, Color(Style.INK, 0.45), false, 1, true)
    draw_string(_font, Vector2(44, 66), _live.get("status", ""), HORIZONTAL_ALIGNMENT_LEFT, 280, 17, Style.INK)
    draw_rect(Rect2(18, 80, 304, 3), Color(Style.INK, 0.14))
    draw_rect(Rect2(18, 80, 304 * clampf(_live.get("level", 0), 0, 1), 3), Style.ORANGE)


func _draw_result(i: int) -> void:
    if not searching or _start + i >= _hits.size():
        return
    var btn := results[i]
    var row: Dictionary = _index.rows[_hits[_start + i]]
    var current := _cursor == _start + i
    var ink := Style.IVORY if current else Style.INK
    if current or btn.is_hovered():
        btn.draw_rect(Rect2(Vector2.ZERO, btn.size), Style.INK if current else Color(Style.ORANGE, 0.20))
        btn.draw_rect(Rect2(0, 0, 4, btn.size.y), Style.ORANGE)
    var name_text := _fit_name(row.name, _font, 17, 292)
    btn.draw_string(_font, Vector2(12, 26), name_text, HORIZONTAL_ALIGNMENT_LEFT, 292, 17, ink)


func _draw_action(btn: Button, title: String) -> void:
    var hot := btn.is_hovered() and not btn.disabled
    var tint := Color(Style.INK, 0.25) if btn.disabled else Style.INK
    var mid := btn.size / 2
    if hot or btn == focus_button:
        var fill := Style.ORANGE if btn == focus_button else Color(Style.ORANGE, 0.20)
        btn.draw_rect(Rect2(Vector2.ZERO, btn.size), fill.lightened(0.18) if hot else fill)
    match title:
        "关闭":
            if searching:
                btn.draw_string(_font, Vector2(0, 26), "取消", HORIZONTAL_ALIGNMENT_CENTER, btn.size.x, 16, tint)
                return
            for dx in [-7, 7]:
                var axis := Vector2(dx, 7)
                btn.draw_line(mid - axis, mid + axis, tint, 2, true)
        "上一页", "下一页":
            var x := 4 if btn == _prev else -4
            btn.draw_polyline(PackedVector2Array([mid + Vector2(x, -7), mid - Vector2(x, 0),
                mid + Vector2(x, 7)]), tint, 2, true)
        _:
            if btn == focus_button:
                var p := Vector2(24, 18)
                btn.draw_arc(p, 7, 0, TAU, 28, tint, 1.65, true)
                for v in [Vector2.LEFT, Vector2.UP, Vector2.RIGHT, Vector2.DOWN]:
                    btn.draw_line(p + v * 5, p + v * 11, tint, 1.6, true)
            elif btn == _properties_button:
                for line in 3:
                    var y := 12 + 6 * line
                    btn.draw_line(Vector2(14,y), Vector2(31,y), tint, 1.5, true)
                    btn.draw_circle(Vector2(19 if line != 1 else 26, y), 2.5, tint, true, -1, true)
            else:
                _glass(btn, Vector2(22, 18), tint)
            btn.draw_string(_font, Vector2(39, 24), title, HORIZONTAL_ALIGNMENT_LEFT, 48, 17, tint)


func _glass(on: Control, center: Vector2, tint: Color) -> void:
    on.draw_arc(center - Vector2.ONE * 2, 7, 0, TAU, 28, tint, 1.8, true)
    on.draw_line(center + Vector2.ONE * 3, center + Vector2.ONE * 9, tint, 2.0, true)
