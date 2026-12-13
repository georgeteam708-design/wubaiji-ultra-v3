extends RefCounted
## Compact keyboard-accessible desktop controls shared by the three views.
const Style := preload("res://hud/style.gd")


static func plate(color: Color, underline := false) -> StyleBoxFlat:
    var box := StyleBoxFlat.new()
    box.bg_color = color
    box.border_width_bottom = 2 if underline else 0
    box.border_color = Style.ORANGE
    box.content_margin_bottom = 0.0
    return box


static func place(parent: Control, widget: Control, key: String, rect: Rect2) -> void:
    widget.name = key
    widget.position = rect.position
    widget.mouse_force_pass_scroll_events = false
    parent.add_child(widget)
    widget.size = rect.size


static func button(parent: Control, key: String, title: String, rect: Rect2, action: Callable) -> Button:
    var b := Button.new()
    b.clip_text = true
    b.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
    b.add_theme_font_size_override("font_size", 14)
    for state in ["normal", "pressed", "hover", "hover_pressed", "disabled"]:
        var pressed: bool = state.contains("pressed")
        var opacity := 0.25 if pressed else (0.14 if state == "hover" else 0.0)
        b.add_theme_stylebox_override(state, plate(Color(Style.ORANGE, opacity), pressed))
        var color := Color(Style.INK, 0.37 if state == "disabled" else 1.0)
        b.add_theme_color_override("font_color" if state == "normal" else "font_" + state + "_color", color)
    b.add_theme_stylebox_override("focus", plate(Color.TRANSPARENT, true))
    b.add_theme_color_override("font_focus_color", Style.INK)
    b.text = title
    b.pressed.connect(action)
    place(parent, b, key, rect)
    return b


static func field(parent: Control, key: String, hint: String, rect: Rect2) -> LineEdit:
    var edit := LineEdit.new()
    edit.max_length = 256
    edit.placeholder_text = hint
    edit.accessibility_name = hint
    edit.add_theme_font_size_override("font_size", 14)
    edit.add_theme_constant_override("minimum_character_width", 1)
    for state in ["normal", "focus", "read_only"]:
        var box := plate(Color(Style.INK, 0.055), state == "focus")
        box.content_margin_left = 6
        box.content_margin_right = 6
        edit.add_theme_stylebox_override(state, box)
    for color in ["font_color", "font_selected_color", "clear_button_color"]:
        edit.add_theme_color_override(color, Style.INK)
    edit.add_theme_color_override("font_placeholder_color", Color(Style.INK, 0.6))
    edit.add_theme_color_override("selection_color", Color(Style.ORANGE, 0.35))
    edit.add_theme_color_override("caret_color", Style.ORANGE)
    place(parent, edit, key, rect)
    return edit


static func scrub(parent: Control, key: String, title: String, rect: Rect2,
        low: float, high: float, step: float, unit := "") -> Scrub:
    var knob := Scrub.new()
    knob.title = title
    knob.accessibility_name = title
    knob.unit = unit
    knob.low = low
    knob.high = high
    knob.step = step
    knob.focus_mode = Control.FOCUS_ALL
    knob.mouse_default_cursor_shape = Control.CURSOR_HSIZE
    knob.tooltip_text = title + "   拖动调节 · Shift 精调 · 双击输入"
    place(parent, knob, key, rect)
    knob.edit = field(knob, "Value", title, Rect2(Vector2.ZERO, rect.size))
    knob.edit.hide()
    knob.edit.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
    knob.edit.text_submitted.connect(knob._submit)
    knob.edit.focus_exited.connect(knob._end_edit)
    knob.edit.gui_input.connect(knob._edit_key)
    return knob


class Scrub extends Control:
    signal previewed(value: float)
    signal committed(value: float)
    var title: String
    var unit: String
    var low: float
    var high: float
    var step: float
    var value := 0.0
    var edit: LineEdit
    var dragging := false
    var disabled := false
    var _start := 0.0
    var _down := 0.0

    func _ready() -> void:
        for hook in [focus_entered, focus_exited, mouse_entered, mouse_exited]:
            hook.connect(queue_redraw)
        visibility_changed.connect(_visibility)
        focus_exited.connect(_lost_focus)

    func _lost_focus() -> void:
        if dragging:
            cancel_drag()

    func _notification(what: int) -> void:
        if what == NOTIFICATION_WM_WINDOW_FOCUS_OUT and dragging:
            cancel_drag()

    func _visibility() -> void:
        if not is_visible_in_tree():
            cancel_drag()

    func display(number: float, muted := false) -> void:
        disabled = muted
        mouse_default_cursor_shape = CURSOR_ARROW if muted else CURSOR_HSIZE
        if not dragging:
            value = clampf(number, low, high)
        queue_redraw()

    func _draw() -> void:
        var hot := has_focus() or dragging or Rect2(Vector2.ZERO, size).has_point(get_local_mouse_position())
        var ink := Color(Style.INK, 0.39 if disabled else 1.0)
        if hot and not disabled:
            draw_rect(Rect2(Vector2.ZERO, size), Color(Style.ORANGE, 0.1))
        draw_rect(Rect2(4, size.y - 3, size.x - 8, 2), Color(Style.INK, 0.13))
        if not disabled:
            draw_rect(Rect2(4, size.y - 3, (size.x - 8) * (value - low) / (high - low), 2), Style.ORANGE)
        var face := get_theme_default_font()
        var y := size.y * 0.5 + 4
        draw_string(face, Vector2(4, y), title, 0, size.x - 8, 13, ink)
        var digits := 0 if step >= 1 else (1 if unit == "%" else 3)
        var label := "—" if disabled else String.num(value, digits) + unit
        draw_string(face, Vector2(4, y), label, HORIZONTAL_ALIGNMENT_RIGHT, size.x - 8, 13, ink)

    func _gui_input(event: InputEvent) -> void:
        if disabled:
            return
        if event is InputEventMouseButton:
            accept_event()
            if event.canceled or event.button_index == MOUSE_BUTTON_RIGHT:
                cancel_drag()
            elif event.button_index == MOUSE_BUTTON_LEFT:
                if event.pressed:
                    grab_focus()
                    _start = value
                    _down = event.position.x
                    if event.double_click:
                        _start_edit()
                    else:
                        dragging = true
                elif dragging:
                    dragging = false
                    if not is_equal_approx(value, _start):
                        committed.emit(value)
            elif event.pressed and event.button_index in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN]:
                _increment(1 if event.button_index == MOUSE_BUTTON_WHEEL_UP else -1, event.shift_pressed)
        elif event is InputEventMouseMotion and dragging:
            var scale := maxf(1.0, (high - low) / size.x) if step >= 1 or unit == "%" else 0.025
            var delta: float = (event.position.x - _down) * scale * (0.1 if event.shift_pressed else 1.0)
            _quantize(_start + delta)
            previewed.emit(value)
            accept_event()
        elif event is InputEventKey and event.pressed:
            match event.keycode:
                KEY_LEFT, KEY_DOWN: _increment(-1, event.shift_pressed)
                KEY_RIGHT, KEY_UP: _increment(1, event.shift_pressed)
                KEY_ESCAPE: cancel_drag()
                KEY_ENTER, KEY_KP_ENTER: _start_edit()
                _: return
            accept_event()

    func _quantize(number: float) -> void:
        value = clampf(snappedf(number, 1.0 if step >= 1 else 0.001), low, high)
        queue_redraw()

    func _increment(direction: int, fine: bool) -> void:
        var increment := step * (0.1 if fine else 1.0)
        _quantize(value + direction * (maxf(1.0, increment) if step >= 1 else increment))
        committed.emit(value)

    func _start_edit() -> void:
        dragging = false
        edit.text = String.num(value, 3)
        edit.show()
        edit.grab_focus()
        edit.select_all()

    func _submit(text: String) -> void:
        if not edit.visible:
            return
        edit.hide()
        if text.is_valid_float() and is_finite(text.to_float()):
            _quantize(text.to_float())
            committed.emit(value)

    func _end_edit() -> void:
        if edit.visible:
            _submit(edit.text)

    func _edit_key(event: InputEvent) -> void:
        if event is InputEventKey and event.pressed and event.keycode == KEY_ESCAPE:
            edit.hide()
            accept_event()

    func cancel_drag() -> void:
        if dragging:
            dragging = false
            value = _start
            previewed.emit(value)
            queue_redraw()
        if edit:
            edit.hide()
