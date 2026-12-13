extends Control
## One compact, non-modal environment control. The stage owns the clock and the weather.
const Style := preload("res://hud/style.gd")
const Icons := preload("res://hud/weather_marks.gd")
const WEATHER := preload("res://hud/options.gd").WEATHER
const RATES := [0, 5, 15, 30, 60]
const CARD := Vector2(348, 236)
const ACCENT := Style.ORANGE
const INK := Style.INK
const PAPER := Style.IVORY
const LEFT := 23.0
const SPAN := CARD.x - LEFT * 2.0

var _app: Node
var _dial := Button.new()
var _popup := Control.new()
var _line := Control.new()
var _motion: Tween
var _clock := -1
var _state := -1
var _dragging := false
var _below := false
var _font: Font
var _plate := StyleBoxFlat.new()
var _ramp := GradientTexture1D.new()
var _switch_plate := StyleBoxFlat.new()
var _switch_motion: Tween
var _travel := 0.0


func setup(app: Node) -> void:
    _app = app
    _font = app.face
    name = "Environment"
    mouse_filter = MOUSE_FILTER_IGNORE
    set_anchors_and_offsets_preset(PRESET_FULL_RECT)
    _button(self, _dial, "SkyTime", "环境", Rect2(), _toggle, _draw_dial)
    _popup.name = "SkyControls"
    _popup.size = CARD
    _popup.mouse_filter = MOUSE_FILTER_STOP
    _popup.mouse_force_pass_scroll_events = false
    _popup.hide()
    add_child(_popup)
    _plate.bg_color = Color(PAPER, 0.982)
    _plate.set_corner_radius_all(5)
    _plate.shadow_color = Color(INK, 0.26)
    _plate.shadow_size = 11
    _plate.shadow_offset = Vector2(0, 4)
    _switch_plate.set_corner_radius_all(10)
    _popup.draw.connect(_draw_popup)
    var gradient := Gradient.new()
    gradient.offsets = PackedFloat32Array([0, 0.19, 0.265, 0.5, 0.73, 0.82, 1])
    gradient.colors = PackedColorArray([Color(0.15,0.17,0.28), Color(0.40,0.42,0.61),
        Style.COPPER, Color(1.0,0.84,0.54), ACCENT, Color(0.52,0.36,0.46), Color(0.15,0.17,0.28)])
    _ramp.gradient = gradient
    _line.name = "Hour"
    _line.position = Vector2(8, 36)
    _line.size = Vector2(CARD.x - 16, 48)
    _line.mouse_default_cursor_shape = CURSOR_HSIZE
    _line.mouse_force_pass_scroll_events = false
    _line.gui_input.connect(_seek)
    _line.draw.connect(_draw_line)
    _popup.add_child(_line)
    for i in RATES.size():
        var label := "暂停" if i == 0 else "%d分" % RATES[i]
        _button(_popup, Button.new(), "Cycle%d" % RATES[i], label,
            Rect2(77 + 51 * i, 86, 51, 34), _rate.bind(i), _draw_rate.bind(i, label))
    _button(_popup, Button.new(), "Auto", "自动天气", Rect2(223, 129, 109, 35), _auto, _draw_auto)
    for i in WEATHER.size():
        _button(_popup, Button.new(), "Weather%d" % i, WEATHER[i],
            Rect2(15 + i * 53, 168, 53, 56), _climate.bind(i), _draw_weather.bind(i))
    resized.connect(_layout)
    app.hud.panel.visibility_changed.connect(_options)
    app.hud.visibility_changed.connect(_close)
    _layout()
    _process(0.0)


func _button(parent: Control, b: Button, id: String, label: String, bounds: Rect2,
        action: Callable, paint: Callable) -> void:
    b.name = id
    b.accessibility_name = label
    b.focus_mode = FOCUS_NONE
    b.position = bounds.position
    b.size = bounds.size
    b.mouse_default_cursor_shape = CURSOR_POINTING_HAND
    var blank := StyleBoxEmpty.new()
    for state in ["normal", "hover", "pressed", "focus", "hover_pressed"]:
        b.add_theme_stylebox_override(state, blank)
    b.pressed.connect(action)
    b.draw.connect(paint.bind(b))
    parent.add_child(b)


func _options() -> void:
    _close()
    visible = not _app.hud.panel.visible


func _layout() -> void:
    if not _app:
        return
    var first := get_parent().get_node_or_null("Navigation/Orbit") as Control
    var right := first.position.x if first else size.x
    # Match the top bar's responsive world title, including the four-character free save.
    var left := 151.0 if right >= 142 else 63.0
    _below = right - left < 37
    _dial.position = Vector2(10, 65) if _below else Vector2(left, 7)
    var width := 111.0 if _below or right - left >= 114 else (90.0 if right - left >= 93 else 35.0)
    _dial.size = Vector2(width, 39 if _below else 44)
    var y := _dial.position.y + _dial.size.y + (7.0 if _below else 15.0)
    var factor := minf(1.0, minf((size.x - 18) / CARD.x, (size.y - y - 10) / CARD.y))
    _popup.scale = Vector2.ONE * maxf(0.1, factor)
    _popup.position = Vector2(clampf(_dial.position.x - 8, 9, maxf(9, size.x - CARD.x * factor - 9)), y)
    _dial.queue_redraw()


func _toggle() -> void:
    if _popup.visible:
        _close()
        return
    _layout()
    _popup.show()
    _popup.modulate.a = 0.0
    var y := _popup.position.y
    _popup.position.y -= 6
    _motion = create_tween().set_parallel().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
    _motion.tween_property(_popup, "position:y", y, 0.16)
    _motion.tween_property(_popup, "modulate:a", 1.0, 0.12)
    _paint()


func _close() -> void:
    if _motion:
        _motion.kill()
    _dragging = false
    _popup.hide()
    _dial.queue_redraw()


func _input(event: InputEvent) -> void:
    if not _popup.visible or not is_visible_in_tree():
        return
    if event is InputEventMouseButton and event.pressed:
        var p := get_global_mouse_position()
        if not _popup.get_global_rect().has_point(p) and not _dial.get_global_rect().has_point(p):
            _close()
    elif event is InputEventKey and event.pressed and not event.echo and event.keycode == KEY_ESCAPE:
        _close()
        get_viewport().set_input_as_handled()


func _seek(event: InputEvent) -> void:
    if event is InputEventMouseButton:
        if event.button_index == MOUSE_BUTTON_LEFT:
            _dragging = event.pressed
        elif event.pressed and event.button_index in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN]:
            var step := 5 if event.button_index == MOUSE_BUTTON_WHEEL_UP else -5
            _app.set_day(posmod(_clock + step, 1440) / 60.0, _app.day_minutes)
            _process(0.0)
            _line.accept_event()
            return
    if _dragging and (event is InputEventMouseMotion or event is InputEventMouseButton):
        var minute := clampi(roundi((event.position.x - LEFT + 8) * 1440.0 / SPAN), 0, 1439)
        if minute != _clock:
            _app.set_day(minute / 60.0, _app.day_minutes)
            _process(0.0)
        _line.accept_event()


func _rate(index: int) -> void:
    _app.set_day(_app.day_hour, RATES[index])


func _auto() -> void:
    _app.set_weather_auto(not _app.auto_weather)


func _climate(index: int) -> void:
    if _app.auto_weather:
        _app.set_weather_auto(false)
    _app.set_climate(index)


func _process(_delta: float) -> void:
    if not _app or not is_visible_in_tree():
        return
    var minute := posmod(floori(_app.day_hour * 60.0 + 0.00001), 1440)
    var bits := int(_app.day_minutes) * 16 + int(_app.climate_index) * 2 + int(_app.auto_weather)
    if minute != _clock or bits != _state:
        if _state == -1 or (bits & 1) != (_state & 1):
            var to := 1.0 if _app.auto_weather else 0.0
            if _switch_motion:
                _switch_motion.kill()
            if _popup.visible:
                _switch_motion = create_tween().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
                _switch_motion.tween_method(_slide, _travel, to, 0.15)
            else:
                _travel = to
        _clock = minute
        _state = bits
        _paint()


func _paint() -> void:
    _dial.queue_redraw()
    if _popup.visible:
        _popup.queue_redraw()
        for item in _popup.get_children():
            item.queue_redraw()


func _time() -> String:
    return "%02d:%02d" % [floori(_clock / 60.0), _clock % 60]


func _text(c: Control, s: String, x: float, y: float, w: float, px: int, color: Color) -> void:
    var baseline := y + (_font.get_ascent(px) - _font.get_descent(px)) * 0.5
    c.draw_string(_font, Vector2(x, roundf(baseline)), s, HORIZONTAL_ALIGNMENT_CENTER, w, px, color)


func _draw_dial(b: Button) -> void:
    var hot := _popup.visible or b.is_hovered()
    var ink := Style.COPPER if hot else PAPER
    var y := roundf(b.size.y * 0.5)
    if _below:
        b.draw_rect(Rect2(Vector2.ZERO,b.size), Color(INK, 0.79))
    elif b.position.x >= 100:
        b.draw_line(Vector2(-4, y-9),Vector2(-4, y+9), Color(PAPER,0.26))
    if _app.climate_index == 0 and (_clock < 360 or _clock >= 1080):
        b.draw_arc(Vector2(18,y), 9.5, -1.7, 3.28, 30, ink, 1.8, true)
        b.draw_arc(Vector2(9.9,y-8.1), 9.7, -0.165, 1.743, 18, ink, 1.8, true)
    else:
        Icons.draw_icon(b,_app.climate_index,Vector2(18,y),ink)
    if b.size.x >= 90:
        _text(b,_time(),34,y,55,17,ink)
    if b.size.x > 100:
        var sign_y := -1 if _popup.visible else 1
        b.draw_polyline(PackedVector2Array([Vector2(94,y-sign_y*2),Vector2(98,y+sign_y*2),Vector2(102,y-sign_y*2)]),ink,1.6,true)


func _draw_popup() -> void:
    _popup.draw_style_box(_plate,Rect2(Vector2.ZERO,CARD))
    _popup.draw_rect(Rect2(0,13,3,19),ACCENT)
    _text(_popup,"环境",17,22,41,17,INK)
    _text(_popup,_time(),254,22,77,20,INK)
    _text(_popup,"昼夜周期",14,103,65,15,INK)
    _popup.draw_line(Vector2(19,125),Vector2(329,125),Color(INK,0.16))
    _text(_popup,"天气",17,147,41,16,INK)


func _draw_line() -> void:
    var pad := LEFT-8
    _line.draw_texture_rect(_ramp,Rect2(pad,11,SPAN,7),false)
    for i in 5:
        var x := pad + SPAN * i / 4.0
        _line.draw_line(Vector2(x,20),Vector2(x,24),Color(INK,0.4))
        _text(_line,"%02d" % (i*6),x-14,35,28,13,Color(INK,0.75))
    var center := Vector2(pad + SPAN * _clock / 1440.0,14.5)
    _line.draw_circle(center,8.5,INK,true,-1,true)
    _line.draw_circle(center,6.5,PAPER,true,-1,true)
    _line.draw_circle(center,3.75,ACCENT,true,-1,true)


func _choice(b: Button, active: bool) -> Color:
    if b.is_hovered() or active:
        b.draw_rect(Rect2(Vector2(2,0),b.size - Vector2(4,0)),Color(ACCENT,0.11 if active else 0.06))
    if active:
        b.draw_rect(Rect2(5,b.size.y-2,b.size.x-10,2),ACCENT)
    return ACCENT.darkened(0.23) if active else INK


func _draw_rate(b: Button, i: int, label: String) -> void:
    _text(b,label,0,17,b.size.x,14,_choice(b,_app.day_minutes == RATES[i]))


func _draw_weather(b: Button, i: int) -> void:
    var ink := _choice(b,i == _app.climate_index)
    Icons.draw_icon(b,i,Vector2(26.5,15),ink)
    _text(b,WEATHER[i],0,42,53,14,ink)


func _slide(value: float) -> void:
    _travel = value
    _popup.get_node("Auto").queue_redraw()


func _draw_auto(b: Button) -> void:
    _text(b,"自动天气",0,17,66,15,INK)
    _switch_plate.bg_color = Color(INK,0.29).lerp(ACCENT, _travel)
    b.draw_style_box(_switch_plate,Rect2(72,7,35,20))
    b.draw_circle(Vector2(82 + 15 * _travel,17),7.2,PAPER,true,-1,true)
