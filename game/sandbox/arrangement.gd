extends Control
## Metric, local-only layout. The arc is specified by its signed central angle and chord spacing.
signal changed
signal adjustment_started
signal adjustment_finished
signal command(id: String)
const Bar := preload("res://sandbox/bar.gd")
const MODES := ["single", "arc", "circle", "path"]
const LABELS := ["朝向", "缩放", "数量", "间距", "弧角", "半径", "数量", "间距"]
const UNITS := ["°", "×", "件", "m", "°", "m", "件", "m"]
const ROWS := [[0,1], [0,1,2,3,4], [0,1,5,6], [0,1,7]]
const LIMITS := [[0.0,360.0,0.1,0.0],[0.25,4.0,0.01,1.0],[2,16,1,7],
    [0.5,12.0,0.01,2.5],[-180.0,180.0,0.1,72.0],[0.5,1000,0.01,6.0],
    [3,256,1,12],[0.1,1000,0.01,2.5]]
# Fields use the same indices as ROWS. Model scale and yaw stay independent of array geometry.
const JET_PRESETS := [
    {"mode": "arc", "fields": {2: 5, 3: 1.0, 4: 0.0}},
    {"mode": "circle", "fields": {5: 2.0, 6: 12}},
]
var _sliders: Array[HSlider] = []
var _edits: Array[LineEdit] = []
var _modes: Array[Button] = []
var _actions: Array[Button] = []
var _presets: Array[Button] = []
var _jet := false
var _face: Font
var _title := ""
var _image: Texture2D
var _bounds := Vector3.ZERO
var _expanded := false
var _can_expand := false
var _show_metric := false
var _mode := 0
var _smooth := false
var _summary := ""
var _capacity := ""
var _head := 0.0
var _active := false
var _show_summary := false
var _paused: Array = []
var _camera_buttons := Rect2()


func setup(face: Font) -> void:
    _face = face if face else ThemeDB.fallback_font
    _mode = 0
    _jet = false
    _smooth = false
    _summary = ""
    _paused.clear()
    _show_metric = false
    theme = Theme.new()
    theme.default_font = _face
    theme.default_font_size = 13
    if not _sliders.is_empty():
        _layout()
        return
    mouse_filter = MOUSE_FILTER_STOP
    mouse_force_pass_scroll_events = false
    var blank := StyleBoxEmpty.new()
    var thumb := GradientTexture2D.new()
    thumb.width = 10
    thumb.height = 10
    thumb.gradient = Gradient.new()
    thumb.gradient.colors = PackedColorArray([Color.TRANSPARENT,Color.TRANSPARENT])
    for i in LIMITS.size():
        var slider := HSlider.new()
        slider.name = "Value" + str(i)
        slider.accessibility_name = LABELS[i]
        slider.min_value = LIMITS[i][0]
        slider.max_value = LIMITS[i][1]
        slider.step = LIMITS[i][2]
        slider.value = LIMITS[i][3]
        # A linear kilometre-wide range skips several metres per mouse pixel.
        slider.exp_edit = i == 5 or i == 7
        slider.focus_mode = FOCUS_NONE
        slider.scrollable = false
        slider.mouse_force_pass_scroll_events = false
        slider.mouse_default_cursor_shape = CURSOR_POINTING_HAND
        for style in ["slider", "grabber_area", "grabber_area_highlight"]:
            slider.add_theme_stylebox_override(style, blank)
        for icon in ["grabber", "grabber_highlight", "grabber_disabled"]:
            slider.add_theme_icon_override(icon, thumb)
        slider.drag_started.connect(adjustment_started.emit)
        slider.drag_ended.connect(adjustment_finished.emit.unbind(1))
        slider.value_changed.connect(_change.bind(i))
        _sliders.append(slider)
        add_child(slider)
        _edits.append(_editor(i))
    var names := ["Single", "Curve", "Circle", "Path", "Smooth", "Clear", "Apply", "JetLine", "JetRing"]
    var titles := ["单件", "弧线", "整圆", "路径", "平滑", "清空", "放置", "直排", "环形"]
    for i in names.size():
        var button := Button.new()
        button.name = names[i]
        button.accessibility_name = titles[i]
        button.toggle_mode = i == 4
        button.focus_mode = FOCUS_NONE
        button.mouse_force_pass_scroll_events = false
        button.mouse_default_cursor_shape = CURSOR_POINTING_HAND
        for style in ["normal","pressed","focus","hover","hover_pressed"]:
            button.add_theme_stylebox_override(style, blank)
        button.mouse_entered.connect(queue_redraw)
        button.mouse_exited.connect(queue_redraw)
        add_child(button)
        if i < MODES.size():
            button.pressed.connect(_choose.bind(i))
            _modes.append(button)
        elif i < 7:
            button.pressed.connect(_choose.bind(i))
            _actions.append(button)
        else:
            button.hide()
            button.pressed.connect(_preset.bind(_presets.size()))
            _presets.append(button)
    _layout()


func _ready() -> void:
    get_viewport().size_changed.connect(_resize)
    _resize()


func _resize() -> void:
    var screen := get_viewport_rect().size
    _camera_buttons = Rect2()
    if screen.x >= Bar.MIN_NAV_WIDTH and screen.y >= 460:
        var regions := Bar.Navigation.regions(screen)
        var top: Rect2 = regions.Area
        _camera_buttons = top.merge(regions.Photo).grow(8.0)
    _layout()


func set_item(key: String, placed := 0) -> void:
    _capacity = "%d / %d" % [placed, Bar.Storage.LIMIT]
    var jet := key == "jet"
    if _jet == jet:
        return
    _jet = jet
    _layout()


func sync(enabled: bool, title: String, image: Texture2D, extents: Vector3, yaw: float, factor: float) -> void:
    _active = enabled
    if not enabled:
        _summary = ""
        hide()
        return
    _title = title
    _image = image
    _bounds = extents
    _put(0, yaw)
    _put(1, factor)
    _layout()


func mode() -> String:
    return MODES[_mode]


func set_paused(modes: Array) -> void:
    if _paused != modes:
        _paused = modes.duplicate()
        queue_redraw()


func radius() -> float:
    return _sliders[5].value


func set_radius(m: float) -> void:
    _put(5, m)


func count() -> int:
    return int(_sliders[6].value)


func gap() -> float:
    return _sliders[7].value


func smooth() -> bool:
    return _smooth


func restore_draft(data: Dictionary) -> void:
    var index := MODES.find(data.get("mode", ""))
    if index < 2:
        return
    for i in _edits.size():
        if _edits[i].has_focus():
            _edits[i].text = _number(i,_sliders[i].value)
            _edits[i].release_focus()
    _mode = index
    _summary = ""
    if data.get("smooth") is bool:
        _smooth = data.smooth
    var fields := {"radius":5, "count":6, "gap":7, "yaw":0, "scale":1}
    for field in fields:
        var value: Variant = data.get(field)
        if value is float or value is int:
            _put(fields[field], float(value), true)
    _layout()


func summary(amount: int, length_m: float, step_m: float, points: int, issue := "") -> void:
    var line := ""
    if not issue.is_empty():
        line = issue
    elif amount > 0 and _mode == 2:
        line = "周长 %.2f m · 间距 %.2f m" % [length_m, step_m]
    elif amount > 0 and _mode == 3:
        line = "%d 件 · %.2f m · %d 点" % [amount, length_m, points]
        if step_m > 0 and absf(step_m - gap()) >= 0.005:
            line = "%d 件 · %.2f m · 实距 %.2f m · %d 点" % [amount, length_m, step_m, points]
    if _summary != line:
        _summary = line
        queue_redraw()


func _editor(i: int) -> LineEdit:
    var edit := LineEdit.new()
    edit.name = "Entry" + str(i)
    edit.accessibility_name = LABELS[i]
    edit.alignment = HORIZONTAL_ALIGNMENT_CENTER
    edit.mouse_force_pass_scroll_events = false
    edit.select_all_on_focus = true
    edit.max_length = 14
    edit.add_theme_constant_override("minimum_character_width", 1)
    edit.add_theme_color_override("font_color", Bar.INK)
    edit.add_theme_color_override("caret_color", Bar.INK)
    edit.add_theme_color_override("font_selected_color", Bar.INK)
    edit.add_theme_color_override("selection_color", Color("ffc296"))
    edit.add_theme_stylebox_override("normal", StyleBoxEmpty.new())
    edit.add_theme_stylebox_override("focus", StyleBoxEmpty.new())
    edit.text = _number(i,_sliders[i].value)
    edit.text_submitted.connect(func(_text: String): _commit(i))
    edit.focus_exited.connect(_commit.bind(i))
    edit.focus_entered.connect(queue_redraw)
    edit.gui_input.connect(_edit_key.bind(i))
    add_child(edit)
    return edit


func _edit_key(event: InputEvent, i: int) -> void:
    if event is InputEventKey and event.pressed and event.keycode == KEY_ESCAPE:
        _edits[i].text = _number(i,_sliders[i].value)
        _edits[i].release_focus()
        accept_event()


func _unhandled_key_input(_event: InputEvent) -> void:
    if is_visible_in_tree() and get_viewport().gui_get_focus_owner() in _edits:
        get_viewport().set_input_as_handled()


func _number(i: int, value: float) -> String:
    return str(roundi(value)) if i in [2,6] else String.num(value, 3)


func _put(i: int, value: float, force := false) -> void:
    if not is_finite(value):
        return
    var field := _sliders[i]
    if not force and is_equal_approx(field.value, value):
        return
    field.set_value_no_signal(value)
    _edits[i].text = _number(i,field.value)
    queue_redraw()


func _commit(i: int) -> void:
    var edit := _edits[i]
    var raw := edit.text.strip_edges()
    var field := _sliders[i]
    if _active and edit.is_visible_in_tree() and raw.is_valid_float() and not raw.containsn("e"):
        var value := raw.to_float()
        if value >= field.min_value and value <= field.max_value and (field.step != 1 or value == floorf(value)):
            field.value = value
    edit.text = _number(i,field.value)
    queue_redraw()


func _finish_entry() -> void:
    for edit in _edits:
        if edit.has_focus():
            edit.release_focus()


func _preset(index: int) -> void:
    if not _jet:
        return
    _finish_entry()
    if index == _active_preset():
        return
    var preset: Dictionary = JET_PRESETS[index]
    _mode = MODES.find(preset.mode)
    for field in preset.fields:
        _put(field, preset.fields[field])
    _summary = ""
    _layout()
    changed.emit()


func _choose(index: int) -> void:
    _finish_entry()
    if index == 4:
        _smooth = not _smooth
    elif index >= 5:
        command.emit("apply" if index == 6 else "clear")
        return
    elif index == _mode:
        return
    else:
        _mode = index
        _summary = ""
    _layout()
    changed.emit()


func _active_preset() -> int:
    if not _jet:
        return -1
    for i in JET_PRESETS.size():
        var preset: Dictionary = JET_PRESETS[i]
        if mode() != preset.mode:
            continue
        for field in preset.fields:
            if not is_equal_approx(_sliders[field].value, preset.fields[field]):
                return -1
        return i
    return -1


func _gui_input(event: InputEvent) -> void:
    if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT \
            and event.pressed and event.position.y < 34 and _can_expand:
        _show_metric = not _show_metric
        _layout()
        accept_event()


func _change(value: float, index: int) -> void:
    _edits[index].text = _number(index,value)
    queue_redraw()
    changed.emit()


func yaw() -> float:
    return _sliders[0].value


func factor() -> float:
    return _sliders[1].value


func offsets() -> Array[Vector3]:
    var result: Array[Vector3] = []
    if _mode != 1 or not _active:
        return result
    var count := int(_sliders[2].value)
    var gap := _sliders[3].value
    var delta := deg_to_rad(_sliders[4].value) / float(count - 1)
    for i in count:
        var k := i - 0.5 * (count - 1)
        var angle := delta * k
        var local := Vector3(k * gap, 0.0, 0.0)
        if not is_zero_approx(delta):
            var radius := gap / (2.0 * sin(delta * 0.5))
            local = Vector3(sin(angle), 0, cos(angle) - 1.0) * radius
        var offset := local.rotated(Vector3.UP, deg_to_rad(yaw()))
        offset.y = wrapf(yaw() + rad_to_deg(angle), 0.0, 360.0)
        result.append(offset)
    return result


func _layout() -> void:
    if not _active or not is_inside_tree():
        return
    var screen := get_viewport_rect().size
    var margin := 5.0 if screen.y < 460 else 10.0
    var room := screen.y - Bar.HUD - Bar.bottom_reserve(screen) - 2 * margin
    var width := clampf(floorf(screen.x * 0.56), 192.0, 276.0)
    var rows: Array = ROWS[_mode]
    var row_min := maxf(22, ceilf(_edits[0].get_combined_minimum_size().y) + 2)
    _show_summary = _mode >= 2 and room >= 138 + rows.size() * row_min
    var footer := 102 if _show_summary else (68 if _mode >= 2 else 43)
    if room < 72:
        # Keep the mode strip reachable even below the two-row minimum.
        footer = 63 if _mode >= 2 and room >= 63 else 34
    visible = room >= footer and screen.x >= width + 10
    if not visible:
        return
    _can_expand = width == 276 and room >= 150 + rows.size() * maxf(27, row_min) + footer
    _expanded = _can_expand and _show_metric
    _head = 150.0 if _expanded else (36.0 if room >= 36 + rows.size() * row_min + footer else 0.0)
    var available := room - _head - footer
    var fit := floori(available / row_min)
    if fit < rows.size():
        # Keep geometry controls first. Yaw and scale also have keyboard shortcuts.
        var priority: Array = rows.slice(2) + rows.slice(0, 2)
        rows = priority.slice(0, fit)
    var step := minf(maxf(28, row_min), floorf(available / maxi(rows.size(), 1)))
    size = Vector2(width, _head + step * rows.size() + footer)
    position = Vector2(screen.x - size.x - (14 if width == 276 else 6), Bar.HUD + margin)
    if get_rect().intersects(_camera_buttons):
        position.x = _camera_buttons.position.x - size.x
    _place_fields(rows, step)
    _place_commands(footer)
    queue_redraw()


func _place_fields(rows: Array, step: float) -> void:
    for i in _sliders.size():
        var row := rows.find(i)
        var slider := _sliders[i]
        var edit := _edits[i]
        slider.visible = row >= 0
        edit.visible = slider.visible
        if row >= 0:
            var y := _head + row * step
            slider.position = Vector2(51, y)
            slider.size = Vector2(size.x - 149, step)
            edit.position = Vector2(size.x - 90, y + 1)
            edit.size = Vector2(61, step - 2)


func _place_commands(footer: float) -> void:
    _actions[0].set_pressed_no_signal(_smooth)
    var presets := _jet and size.x == 276
    var pitch := 42.0 if presets else floorf((size.x - 20) / 4)
    for i in _modes.size():
        var x: float = 141 + 42 * (i - 1) if presets and i > 0 else 10 + pitch * i
        _modes[i].position = Vector2(x, size.y - footer + 4)
        _modes[i].size = Vector2(pitch - 3, 29)
    for i in _presets.size():
        var button := _presets[i]
        button.visible = presets
        button.position = Vector2(52 + 42 * i, size.y - footer + 4)
        button.size = Vector2(39, 29)
    for i in _actions.size():
        var b := _actions[i]
        b.visible = footer >= 63 and (_mode == 3 or (_mode == 2 and i > 0))
        var width := floorf((size.x - 20) / (3 if _mode == 3 else 2))
        b.position = Vector2(10 + (i if _mode == 3 else i - 1) * width, size.y - (39 if _show_summary else 30))
        b.size = Vector2(width - 3, 29)


func _text(text: String, pos: Vector2, width: float, px: int, color := Bar.INK) -> void:
    draw_string(_face, pos, text, HORIZONTAL_ALIGNMENT_CENTER, width, px, color)


func _draw() -> void:
    if not _active or size.x < 30 or size.y < 30:
        return
    var w := size.x
    var h := size.y
    var edge := PackedVector2Array([Vector2(0,15), Vector2(15,0), Vector2(w-15,0), Vector2(w,15),
        Vector2(w,h-15),Vector2(w-15,h), Vector2(15,h),Vector2(0,h-15),Vector2(0,15)])
    draw_set_transform(Vector2(0,5))
    draw_colored_polygon(edge, Color(Bar.INK,0.28))
    draw_set_transform(Vector2.ZERO)
    draw_colored_polygon(edge, Bar.PAPER)
    draw_polyline(edge, Color.WHITE, 1.4, true)
    if _head > 0:
        _draw_title(w)
    if _expanded:
        _draw_metric()
    for i in _sliders.size():
        if _sliders[i].visible:
            _draw_slider(i)
    var preset := _active_preset() if _presets[0].visible else -1
    for i in _modes.size():
        _draw_mode(_modes[i], i == _mode and preset < 0)
        if i >= 2 and i != _mode and MODES[i] in _paused:
            var button := _modes[i]
            draw_circle(button.position + Vector2(button.size.x - 4, 4), 2.6, Bar.ORANGE, true, -1, true)
    if _presets[0].visible:
        var y := _presets[0].position.y
        draw_line(Vector2(137,y+4),Vector2(137,y+25),Bar.RULE)
        for i in _presets.size():
            _draw_mode(_presets[i], i == preset)
    if _show_summary and not _summary.is_empty():
        var px := 13
        while px > 10 and _face.get_string_size(_summary,HORIZONTAL_ALIGNMENT_LEFT,-1,px).x > w-16:
            px -= 1
        _text(_summary, Vector2(8,h-48),w-16,px)
    if _mode >= 2:
        for i in _actions.size():
            var b := _actions[i]
            if not b.visible:
                continue
            var active := i == 2 or (i == 0 and _smooth)
            if i == 2 or b.is_hovered():
                draw_rect(b.get_rect(),Color(Bar.ORANGE, 0.29 if active else 0.09))
            if active:
                draw_rect(Rect2(b.position + Vector2(5,27), Vector2(b.size.x-10,2)), Bar.ORANGE)
            _text(b.accessibility_name,b.position+Vector2(0,20),b.size.x,14)


func _draw_title(w: float) -> void:
    draw_line(Vector2(16,26),Vector2(24,10),Bar.ORANGE,5,true)
    var right := w - (43 if _can_expand else 10)
    var space := right - 102
    var title_size := 17
    while title_size > 12 and _face.get_string_size(_title, HORIZONTAL_ALIGNMENT_LEFT, -1, title_size).x > space:
        title_size -= 1
    draw_string(_face, Vector2(33,24), _title, HORIZONTAL_ALIGNMENT_LEFT,space,title_size,Bar.INK)
    draw_string(_face, Vector2(right-65,23), _capacity, HORIZONTAL_ALIGNMENT_RIGHT,65,13,Bar.INK)
    if _can_expand:
        var y := -3 if _expanded else 3
        draw_polyline([Vector2(w-30,18-y),Vector2(w-23,18+y),Vector2(w-16,18-y)],Bar.INK,1.6,true)
    draw_line(Vector2(10,34),Vector2(w-10,34),Bar.RULE)


func _draw_mode(button: Button, active: bool) -> void:
    if button.is_hovered():
        draw_rect(button.get_rect(), Color(Bar.ORANGE, 0.09))
    if active:
        draw_rect(Rect2(button.position + Vector2(3,27), Vector2(button.size.x-6,2)), Bar.ORANGE)
    _text(button.accessibility_name, button.position + Vector2(0,20), button.size.x, 14)


func _draw_metric() -> void:
    if _image:
        var pixels := _image.get_size()
        var extent := pixels * minf(119.0 / pixels.x, 91.0 / pixels.y)
        draw_texture_rect(_image, Rect2(Vector2(71,90)-extent*0.5,extent),false)
    draw_line(Vector2(140,45),Vector2(140,134),Bar.RULE)
    for i in 3:
        var labels := ["宽","高","深"]
        var value := _bounds[i] * factor()
        _text(labels[i], Vector2(148,68+27*i),24,13)
        _text("%.2f m" % value,Vector2(173,68+27*i),92,15)
    draw_line(Vector2(10,145),Vector2(size.x-10,145),Bar.RULE)


func _draw_slider(i: int) -> void:
    var slider := _sliders[i]
    var y := slider.get_rect().get_center().y
    _text(LABELS[i],Vector2(4,y+5),48,13)
    var start := Vector2(slider.position.x+5,y)
    var end := start + Vector2(slider.size.x-10,0)
    var p := start.lerp(end,slider.ratio)
    draw_line(start,end,Bar.RULE,3,true)
    draw_line(start,p,Bar.ORANGE,4,true)
    draw_circle(p,6.8,Bar.INK,true,-1,true)
    draw_circle(p,5.2,Bar.PAPER,true,-1,true)
    draw_circle(p,3.5,Bar.ORANGE,true,-1,true)
    var edit := _edits[i]
    draw_rect(edit.get_rect(),Color.WHITE)
    draw_rect(edit.get_rect(),Bar.ORANGE if edit.has_focus() else Bar.RULE,false)
    _text(UNITS[i],Vector2(size.x-28,y+5),20,13)
