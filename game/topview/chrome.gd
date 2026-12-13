extends RefCounted
## Shared HUD tokens, typography and focus indicators for the editor.
const Style := preload("res://hud/style.gd")


static func box(fill: Color, edge := Color.TRANSPARENT) -> StyleBoxFlat:
    var b := StyleBoxFlat.new()
    b.bg_color = fill
    b.border_color = edge
    b.set_border_width_all(1)
    b.set_content_margin_all(3)
    b.content_margin_left = 8
    b.content_margin_right = 8
    b.set_corner_radius_all(3)
    return b


static func theme(face: Font) -> Theme:
    var t := Theme.new()
    t.default_font = face
    t.default_font_size = 15
    var wash := Color(Style.INK, 0.045)
    var warm := Color(Style.ORANGE, 0.20)
    t.set_constant("separation", "HBoxContainer", 4)
    t.set_color("font_color", "Label", Style.INK)
    for type in ["LineEdit", "Button"]:
        t.set_color("font_color", type, Style.INK)
        t.set_color("font_disabled_color", type, Color(Style.INK, 0.40))
        t.set_color("font_focus_color", type, Style.INK)
        t.set_stylebox("normal", type, box(wash))
        t.set_stylebox("focus", type, box(Color.TRANSPARENT, Style.ORANGE))
    for state in ["hover", "pressed", "hover_pressed"]:
        t.set_stylebox(state, "Button", box(warm if state != "hover" else Color(Style.ORANGE, 0.12),
            Style.ORANGE if state != "hover" else Color.TRANSPARENT))
        t.set_color("font_" + state + "_color", "Button", Style.INK)
    t.set_stylebox("disabled", "Button", box(Color.TRANSPARENT))
    t.set_stylebox("read_only", "LineEdit", box(wash))
    t.set_color("font_placeholder_color", "LineEdit", Color(Style.INK, 0.60))
    t.set_color("selection_color", "LineEdit", Color(Style.ORANGE, 0.34))
    t.set_color("caret_color", "LineEdit", Style.ORANGE)
    t.set_color("clear_button_color", "LineEdit", Style.INK)
    t.set_color("clear_button_color_pressed", "LineEdit", Style.ORANGE)
    t.set_color("font_uneditable_color", "LineEdit", Color(Style.INK, 0.65))
    t.set_color("font_selected_color", "LineEdit", Style.INK)
    t.set_stylebox("panel", "TooltipPanel", box(Color(Style.INK, 0.97)))
    t.set_color("font_color", "TooltipLabel", Style.IVORY)
    return t


static func button(parent: Control, title: String, action: Callable, hint := "") -> Button:
    var b := Button.new()
    b.text = title
    b.name = title
    b.accessibility_name = hint if hint else title
    b.tooltip_text = hint
    b.custom_minimum_size = Vector2(32, 32)
    b.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
    b.mouse_force_pass_scroll_events = false
    b.focus_mode = Control.FOCUS_NONE
    b.pressed.connect(action)
    parent.add_child(b)
    return b


static func label(parent: Control, title: String, expand := false) -> Label:
    var l := Label.new()
    l.text = title
    if expand:
        l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
        l.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
    parent.add_child(l)
    return l


static func field(parent: Control, initial: String, width: int, hint: String) -> LineEdit:
    var e := LineEdit.new()
    e.text = initial
    e.accessibility_name = hint
    e.tooltip_text = hint
    e.custom_minimum_size.x = width
    e.add_theme_constant_override("minimum_character_width", 1)
    e.max_length = 24
    e.select_all_on_focus = true
    e.mouse_force_pass_scroll_events = false
    e.text_submitted.connect(func(_text: String): e.release_focus())
    parent.add_child(e)
    return e


static func space(parent: Control, width := 10) -> Control:
    var item := Control.new()
    item.custom_minimum_size.x = width
    parent.add_child(item)
    return item
