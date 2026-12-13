extends Control
## The stage owns keyboard shortcuts, environment state and preference persistence.
const Style = preload("res://hud/style.gd")
const WeatherMarks = preload("res://hud/weather_marks.gd")
const Scaling = preload("res://hud/scaling.gd")
const WEATHER := ["晴朗", "雨幕", "飞雪", "浓雾", "大风", "风暴"]
const SCALE_ROW := 58.0
const EXTRA := 2 * SCALE_ROW
const CARD := Vector2(370, 470 + EXTRA)
const EDGE := 30.0
const ROW := 37.0
const LABELS := ["高精度反射与间接光", "时域抗锯齿", "辉光", "全屏", "氛围音乐"]

var _host: Node
var _scaling := Scaling.new()
var _mode: Button
var _output: Button
var _library: Button
var _music_page := preload("res://hud/music.gd").new()
var _card := Control.new()
var _paper := StyleBoxFlat.new()
var _hot: Dictionary[Button, float] = {}
var _hover: Dictionary[Button, Tween] = {}
var _switches: Array[Button] = []
var _weather: Array[Button] = []
var _weather_group := ButtonGroup.new()
var _travel: Array[float] = []
var _motion: Array[Tween] = []
var _navigation: Array[Control] = []
var _selected := 0
var _held := -1
var _exposure := HSlider.new()
var _slide: Tween
var _display: Font
var _latin: Font


func setup(stage: Node) -> void:
    _host = stage
    _scaling.setup(get_viewport(), stage._prefs)
    _scaling.restore_display(Callable(stage, "fullscreen"))
    _display = stage.hud.display_face if stage.hud.display_face else stage.face
    _latin = stage.hud.latin_face if stage.hud.latin_face else stage.face
    mouse_filter = MOUSE_FILTER_STOP
    mouse_force_pass_scroll_events = false
    _paper.bg_color = Color(Style.IVORY, 0.985)
    _paper.set_corner_radius_all(5)
    _paper.shadow_color = Color(Style.INK, 0.28)
    _paper.shadow_size = 16
    _paper.shadow_offset = Vector2(0, 5)
    _card.name = "SettingsCard"
    _card.mouse_filter = MOUSE_FILTER_STOP
    _card.mouse_force_pass_scroll_events = false
    add_child(_card)
    _card.set_anchors_preset(PRESET_CENTER_RIGHT)
    _card.size = CARD
    _card.pivot_offset = Vector2(CARD.x, CARD.y * 0.5)
    _card.draw.connect(_draw_card)
    var close := _button("Close", "", Rect2(321, 8, 36, 36))
    close.tooltip_text = "关闭选项"
    close.accessibility_name = close.tooltip_text
    close.pressed.connect(hide)
    close.draw.connect(_draw_close.bind(close))
    _mode = _button("Scaling", "", Rect2(10, 54 + ROW, 350, SCALE_ROW), true)
    _output = _button("Resolution", "", Rect2(10, 54 + ROW * 3 + SCALE_ROW, 350, SCALE_ROW), true)
    for selector: Button in [_mode, _output]:
        selector.draw.connect(_draw_selector.bind(selector))
        selector.pressed.connect(_click_selector.bind(selector))
    for i in LABELS.size():
        var y := 54 + ROW * i + (SCALE_ROW if i > 0 else 0.0)
        if i >= 3:
            y += SCALE_ROW
        var b := _button("Setting%d" % i, LABELS[i], Rect2(10, y, 350, ROW))
        b.toggle_mode = true
        b.alignment = HORIZONTAL_ALIGNMENT_LEFT
        b.toggled.connect(_apply_switch.bind(i))
        b.button_down.connect(_press.bind(i))
        b.button_up.connect(_press.bind(-1))
        b.draw.connect(_draw_switch.bind(i))
        _switches.append(b)
        _travel.append(0.0)
        _motion.append(null)
    var sound := _switches[4]
    sound.text = ""
    sound.position.x = 297
    sound.size.x = 63
    sound.tooltip_text = LABELS[4]
    _library = _button("MusicLibrary", "", Rect2(10, sound.position.y, 287, ROW))
    _library.accessibility_name = "选择氛围音乐"
    _library.draw.connect(_draw_library)
    _library.pressed.connect(open_music)
    _build_exposure()
    _build_weather()
    var photo := _button("Photo", "拍摄", Rect2(20, 416 + EXTRA, 106, 35), true)
    photo.pressed.connect(stage.photo)
    photo.draw.connect(_draw_action.bind(photo, false))
    var done := _button("Return", "返回演出", Rect2(208, 416 + EXTRA, 142, 35), true)
    done.pressed.connect(hide)
    done.draw.connect(_draw_action.bind(done, true))
    _navigation.assign(_switches)
    _navigation.insert(4, _library)
    _navigation.insert(3, _output)
    if _scaling.available:
        _navigation.insert(1, _mode)
    else:
        _mode.mouse_filter = MOUSE_FILTER_IGNORE
        _mode.focus_mode = FOCUS_NONE
        _mode.mouse_default_cursor_shape = CURSOR_ARROW
        _navigation.erase(_switches[1])
        _switches[1].hide()
    _navigation.append(_exposure)
    _navigation.append_array(_weather)
    _navigation.append_array([photo, done, close])
    for i in _navigation.size():
        var item := _navigation[i]
        item.focus_mode = FOCUS_CLICK
        item.focus_entered.connect(_select.bind(i))
        item.focus_exited.connect(item.queue_redraw)
        item.draw.connect(_draw_focus.bind(item))
    _card.add_child(_music_page)
    _music_page.setup(stage)
    _music_page.closed.connect(_music_closed)
    stage.music.changed.connect(_sync_music)
    visibility_changed.connect(_sync_visibility)
    get_window().size_changed.connect(_window_resized, CONNECT_DEFERRED)
    _update_font_sampling()
    _sync_visibility()


func open_music() -> void:
    _music_page.open()


func _music_closed() -> void:
    if is_visible_in_tree():
        _library.grab_focus()


func _sync_music() -> void:
    if not is_visible_in_tree():
        return
    var on: bool = _host.music.enabled()
    if _switches[4].button_pressed != on:
        if _motion[4]:
            _motion[4].kill()
        _switches[4].set_pressed_no_signal(on)
        _set_travel(1.0 if on else 0.0, 4)
    _library.queue_redraw()


func _draw_library() -> void:
    var b := _library
    var heat := _hot[b]
    if heat > 0.0:
        b.draw_rect(Rect2(0, 1, b.size.x, ROW - 1), Color(Style.ORANGE, 0.075 * heat))
    b.draw_string(_host.face, Vector2(10, 24), LABELS[4], HORIZONTAL_ALIGNMENT_LEFT, -1, 16, Style.INK)
    var ink := Style.INK.lerp(Style.ORANGE.darkened(0.18), heat)
    var title := "选曲" if _host.music.selected.is_empty() else "本地配乐"
    b.draw_string(_host.face, Vector2(100, 24), title, HORIZONTAL_ALIGNMENT_RIGHT, 159, 15, ink)
    var center := Vector2(271 + 2 * heat, 18)
    b.draw_polyline(PackedVector2Array([center + Vector2(-3, -5), center + Vector2(2, 0),
        center + Vector2(-3, 5)]), ink, 1.6, true)


func _click_selector(b: Button) -> void:
    _cycle_selector(b, -1 if b.get_local_mouse_position().x < 180 else 1)


func _cycle_selector(b: Button, step: int) -> void:
    if b == _output:
        _scaling.step_output(step)
        _sync_output()
    else:
        _scaling.select(posmod(_scaling.index + step, Scaling.IDS.size()))
        _sync_filter()


func _window_resized() -> void:
    _update_font_sampling()
    _scaling.remember_window()
    _sync_output()


func _update_font_sampling() -> void:
    # Avoid rasterizing sub-native glyphs before the small-window card is enlarged.
    var win := get_window()
    var minimum := 1.0 if win.get_stretch_transform().get_scale().x < 1.0 else 0.0
    if win.oversampling_override != minimum:
        win.oversampling_override = minimum


func _sync_output() -> void:
    if not is_visible_in_tree():
        return
    # Keep the card readable on a small HiDPI client without upscaling a 2D framebuffer.
    # canvas_items already draws at physical resolution and oversamples font outlines.
    var stretch := get_window().get_stretch_transform().get_scale().x
    _card.scale = Vector2.ONE * clampf(1.0 / maxf(stretch, 0.1), 1.0, 1.35)
    var on := _scaling.is_fullscreen()
    _switches[3].set_pressed_no_signal(on)
    if _motion[3]:
        _motion[3].kill()
    _set_travel(1.0 if on else 0.0, 3)
    _output.accessibility_name = "输出分辨率 · " + _dimensions(get_window().size)
    _output.queue_redraw()
    _mode.queue_redraw()


func _dimensions(pixels: Vector2i) -> String:
    return "%d × %d" % [pixels.x, pixels.y]


func _sync_filter() -> void:
    if not _scaling.available:
        return
    _mode.accessibility_name = "渲染模式 · " + Scaling.TITLES[_scaling.index]
    _mode.queue_redraw()
    var b := _switches[1]
    if _motion[1]:
        _motion[1].kill()
    b.text = "FSR 2 锐化" if _scaling.uses_fsr() else LABELS[1]
    b.accessibility_name = b.text
    b.set_pressed_no_signal(_scaling.sharpen if _scaling.uses_fsr() else _scaling.native_taa)
    _set_travel(1.0 if b.button_pressed else 0.0, 1)


func _draw_selector(b: Button) -> void:
    var heat := _hot[b]
    if heat > 0.0:
        b.draw_rect(Rect2(0, 1, 350, SCALE_ROW - 1), Color(Style.ORANGE, 0.075 * heat))
    var output := b == _output
    var label := "输出分辨率" if output else "渲染模式"
    b.draw_string(_host.face, Vector2(10, 23), label, HORIZONTAL_ALIGNMENT_LEFT, -1, 16, Style.INK)
    if not output and not _scaling.available:
        b.draw_string(_host.face, Vector2(10, 45), "需要 Forward+", HORIZONTAL_ALIGNMENT_LEFT, -1, 14, Style.INK)
        return
    var title: String = _dimensions(get_window().size) if output else Scaling.TITLES[_scaling.index]
    b.draw_string(_host.face, Vector2(180, 23), title, HORIZONTAL_ALIGNMENT_CENTER, 140, 16, Style.INK)
    for side in [-1, 1]:
        var center := Vector2(250 + side * (84 + 2 * heat), 17)
        b.draw_polyline(PackedVector2Array([
            center + Vector2(-3 * side, -5), center + Vector2(2 * side, 0), center + Vector2(-3 * side, 5)
        ]), Style.ORANGE.darkened(0.18), 1.8, true)
    var detail := _scaling.resolution_text()
    if output:
        detail = ("全屏" if _scaling.is_fullscreen() else "窗口") + "   ·   桌面 " + _dimensions(_scaling.desktop_size())
    b.draw_string(_host.face if output else _latin, Vector2(10, 46), detail,
        HORIZONTAL_ALIGNMENT_RIGHT, 330, 14, Color(Style.INK, 0.79))


func _build_weather() -> void:
    for i in WEATHER.size():
        var b := _button("Weather%d" % i, "", Rect2(20 + i * 55, 340 + EXTRA, 55, 54))
        b.accessibility_name = "天气场景 · " + WEATHER[i]
        b.toggle_mode = true
        b.button_group = _weather_group
        b.toggled.connect(_choose_weather.bind(i))
        b.draw.connect(_draw_weather.bind(b, i))
        _weather.append(b)


func _choose_weather(enabled: bool, index: int) -> void:
    if enabled and index != _host.climate_index:
        _host.set_climate(index)


func _draw_weather(b: Button, index: int) -> void:
    var active := b.button_pressed
    var heat := _hot[b]
    if active or heat > 0.0:
        b.draw_rect(Rect2(1, 0, 53, 54), Color(Style.ORANGE, 0.11 if active else 0.07 * heat))
    if active:
        b.draw_rect(Rect2(6, 52, 43, 2), Style.ORANGE)
    WeatherMarks.draw_icon(b, index, Vector2(27, 16 - heat), Style.ORANGE.darkened(0.18) if active else Style.INK)
    b.draw_string(_host.face, Vector2(0, 45), WEATHER[index], HORIZONTAL_ALIGNMENT_CENTER, 55, 15, Style.INK)


func _update_hover(value: float, b: Button) -> void:
    _hot[b] = value
    b.queue_redraw()


func _retarget(b: Button, target: float) -> void:
    if _hover.has(b):
        _hover[b].kill()
    if not is_visible_in_tree():
        _update_hover(0.0, b)
        return
    var tween := b.create_tween().set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_OUT)
    _hover[b] = tween
    tween.tween_method(_update_hover.bind(b), _hot[b], target, 0.11)


func _button(id: String, caption: String, bounds: Rect2, custom_text := false) -> Button:
    var b := Button.new()
    b.name = id
    b.accessibility_name = caption
    b.mouse_default_cursor_shape = CURSOR_POINTING_HAND
    b.text = caption
    b.position = bounds.position
    b.size = bounds.size
    var empty := StyleBoxEmpty.new()
    empty.content_margin_left = 10
    for state in ["normal", "hover", "pressed", "hover_pressed", "focus"]:
        b.add_theme_stylebox_override(state, empty)
    for key in ["font_color", "font_hover_color", "font_pressed_color", "font_hover_pressed_color"]:
        b.add_theme_color_override(key, Color.TRANSPARENT if custom_text else Style.INK)
    b.add_theme_font_size_override("font_size", 16)
    _hot[b] = 0.0
    b.mouse_entered.connect(_retarget.bind(b, 1.0))
    b.mouse_exited.connect(_retarget.bind(b, 0.0))
    _card.add_child(b)
    return b


func _build_exposure() -> void:
    _exposure.name = "Exposure"
    _exposure.position = Vector2(11, 268 + EXTRA)
    _exposure.size = Vector2(348, 36)
    _exposure.min_value = 0.35
    _exposure.max_value = 2.4
    _exposure.step = 0.05
    _exposure.accessibility_name = "曝光"
    _exposure.add_theme_stylebox_override("focus", StyleBoxEmpty.new())
    _exposure.mouse_default_cursor_shape = CURSOR_HSIZE
    # Keep native slider input and grabber margins aligned with the drawn diamond.
    var grip := GradientTexture2D.new()
    grip.width = 18
    grip.height = 18
    grip.gradient = Gradient.new()
    grip.gradient.colors = PackedColorArray([Color.TRANSPARENT, Color.TRANSPARENT])
    for key in ["grabber", "grabber_highlight"]:
        _exposure.add_theme_icon_override(key, grip)
    for key in ["slider", "grabber_area", "grabber_area_highlight"]:
        _exposure.add_theme_stylebox_override(key, StyleBoxEmpty.new())
    _card.add_child(_exposure)
    _exposure.draw.connect(_draw_exposure)
    _exposure.mouse_entered.connect(_exposure.queue_redraw)
    _exposure.mouse_exited.connect(_exposure.queue_redraw)
    _exposure.value_changed.connect(func(value: float):
        _host.weather.environment.tonemap_exposure = value
        _exposure.queue_redraw())


func _sync_visibility() -> void:
    set_process_input(is_visible_in_tree())
    _held = -1
    for b in _hover:
        _hover[b].kill()
        _hot[b] = 0.0
    _hover.clear()
    if _slide:
        _slide.kill()
    for tween in _motion:
        if tween:
            tween.kill()
    if not is_visible_in_tree():
        _music_page.dismiss()
        return
    var mode := DisplayServer.window_get_mode()
    var states := [
        _host.high, get_viewport().use_taa, _host.weather.environment.glow_enabled,
        mode in [DisplayServer.WINDOW_MODE_FULLSCREEN, DisplayServer.WINDOW_MODE_EXCLUSIVE_FULLSCREEN],
        _host.music.enabled(),
    ]
    for i in _switches.size():
        _switches[i].set_pressed_no_signal(states[i])
        _set_travel(1.0 if states[i] else 0.0, i)
    _sync_filter()
    _sync_output()
    _exposure.set_value_no_signal(_host.weather.environment.tonemap_exposure)
    for i in _weather.size():
        _weather[i].set_pressed_no_signal(_host.climate_index == i)
        _weather[i].queue_redraw()
    _exposure.queue_redraw()
    _navigation[0].grab_focus()
    _card.position = Vector2(size.x - CARD.x - EDGE + 18, (size.y - CARD.y) * 0.5 - 16)
    modulate.a = 0.0
    _slide = create_tween().set_parallel().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
    _slide.tween_property(self, "modulate:a", 1.0, 0.15)
    _slide.tween_property(_card, "offset_right", -EDGE, 0.20)
    _slide.tween_property(_card, "offset_left", -EDGE - CARD.x, 0.20)


func _apply_switch(on: bool, index: int) -> void:
    match index:
        0: _host.set_quality(on)
        1: _scaling.set_filter(on)
        2: _host.weather.environment.glow_enabled = on
        3:
            _scaling.set_fullscreen(on)
            _sync_output()
        4:
            var reason: String = _host.music.blocked()
            if not reason.is_empty():
                _host.hud.notice(reason)
            _host.sound(on)
            _switches[index].set_pressed_no_signal(_host.music.enabled())
    if _motion[index]:
        _motion[index].kill()
    var target := 1.0 if _switches[index].button_pressed else 0.0
    var tween := create_tween().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
    _motion[index] = tween
    tween.tween_method(_set_travel.bind(index), _travel[index], target, 0.14)


func _set_travel(value: float, index: int) -> void:
    _travel[index] = value
    _switches[index].queue_redraw()


func _press(index: int) -> void:
    var previous := _held
    _held = index
    if previous >= 0:
        _switches[previous].queue_redraw()
    if index >= 0:
        _switches[index].queue_redraw()


func _select(index: int) -> void:
    _selected = index
    _navigation[index].queue_redraw()


func _draw_focus(item: Control) -> void:
    if item.has_focus():
        item.draw_line(Vector2(2, 9), Vector2(2, item.size.y - 9), Style.ORANGE, 2.0)


func _move_focus(step: int, weather_row: bool) -> void:
    # Treat the radio group as one Tab stop. Arrows choose a specific preset.
    var index := _selected
    if weather_row:
        index = _navigation.find(_weather.front() if step < 0 else _weather.back())
    for i in _navigation.size():
        index = posmod(index + step, _navigation.size())
        var item := _navigation[index]
        if not item.is_visible_in_tree() or (item is Button and item.disabled):
            continue
        if item is Button and item.button_group == _weather_group:
            _weather[_host.climate_index].grab_focus()
        else:
            item.grab_focus()
        return


func _input(event: InputEvent) -> void:
    if not event is InputEventKey or not is_visible_in_tree() or _navigation.is_empty():
        return
    # Keep all key events here, including releases and unbound stage shortcuts.
    get_viewport().set_input_as_handled()
    if not event.pressed or event.ctrl_pressed or event.alt_pressed or event.meta_pressed:
        return
    var key: Key = event.keycode
    if event.echo and key not in [KEY_UP, KEY_DOWN, KEY_LEFT, KEY_RIGHT]:
        return
    if key == KEY_F2:
        hide()
        return
    if _music_page.visible:
        _music_page.handle_key(event)
        return
    var current := _navigation[_selected]
    var weather_row: bool = current is Button and current.button_group == _weather_group
    var step := -1 if key in [KEY_LEFT, KEY_UP] or (key == KEY_TAB and event.shift_pressed) else 1
    match key:
        KEY_ESCAPE:
            hide()
        KEY_TAB, KEY_UP, KEY_DOWN:
            _move_focus(step, weather_row)
        KEY_LEFT, KEY_RIGHT:
            if current is Button and current.disabled:
                return
            current.grab_focus()
            if current == _mode or current == _output:
                if not event.echo:
                    _cycle_selector(current, step)
            elif current == _exposure:
                _exposure.value += step * _exposure.step
            elif weather_row:
                var choice := _weather[posmod(_weather.find(current) + step, _weather.size())]
                choice.grab_focus()
                choice.button_pressed = true
            elif _switches.has(current):
                current.button_pressed = step > 0
            else:
                _move_focus(step, weather_row)
        KEY_ENTER, KEY_KP_ENTER, KEY_SPACE:
            if current is Button and not current.disabled:
                if current == _mode or current == _output:
                    _cycle_selector(current, 1)
                elif weather_row:
                    current.button_pressed = true
                elif current.toggle_mode:
                    current.button_pressed = not current.button_pressed
                else:
                    current.pressed.emit()


func _gui_input(event: InputEvent) -> void:
    if event is InputEventMouseButton and event.pressed and event.button_index == MOUSE_BUTTON_LEFT:
        accept_event()
        hide()


func _draw() -> void:
    draw_rect(Rect2(Vector2.ZERO, size), Color(Style.INK, 0.16))


func _rule(y: float, alpha: float) -> void:
    _card.draw_rect(Rect2(20, y, 330, 1), Color(Style.INK, alpha))


func _draw_card() -> void:
    _card.draw_style_box(_paper, Rect2(Vector2.ZERO, CARD))
    _card.draw_string(_display, Vector2(20, 33), "画面与声音", HORIZONTAL_ALIGNMENT_LEFT, -1, 20, Style.INK)
    _rule(51, 0.19)
    _card.draw_rect(Rect2(20, 51, 40, 1), Style.ORANGE)
    _rule(_mode.position.y + SCALE_ROW, 0.09)
    _rule(_output.position.y + SCALE_ROW, 0.09)
    for b in _switches:
        if b.visible:
            _rule(b.position.y + ROW, 0.09)
    _card.draw_string(_host.face, Vector2(20, 263 + EXTRA), "曝光", HORIZONTAL_ALIGNMENT_LEFT, -1, 16, Style.INK)
    _rule(305 + EXTRA, 0.12)
    _card.draw_string(_host.face, Vector2(20, 329 + EXTRA), "天气场景", HORIZONTAL_ALIGNMENT_LEFT, -1, 16, Style.INK)
    _rule(404 + EXTRA, 0.16)


func _draw_close(b: Button) -> void:
    var ink := Style.INK.lerp(Style.ORANGE.darkened(0.14), _hot[b])
    b.draw_line(Vector2(12, 12), Vector2(24, 24), ink, 1.6, true)
    b.draw_line(Vector2(12, 24), Vector2(24, 12), ink, 1.6, true)


func _draw_switch(index: int) -> void:
    var b := _switches[index]
    var heat := _hot[b]
    if heat > 0:
        b.draw_rect(Rect2(0, 1, b.size.x, ROW - 1), Color(Style.ORANGE, 0.075 * heat))
    var progress := _travel[index]
    var rail := Color(Style.INK, 0.36).lerp(Style.ORANGE, progress)
    var start := b.size.x - 36
    b.draw_rect(Rect2(start, 10, 18, 17), rail)
    b.draw_arc(Vector2(start, 18.5), 4.25, PI / 2, PI * 1.5, 24, rail, 8.5, true)
    b.draw_arc(Vector2(start + 18, 18.5), 4.25, -PI / 2, PI / 2, 24, rail, 8.5, true)
    var center := Vector2(start + 18 * progress, 18.5)
    b.draw_circle(center, 5.2 if _held == index else 6.1 + heat * 0.5, Style.IVORY, true, -1, true)


func _draw_exposure() -> void:
    var x := 9 + 330 * _exposure.ratio
    _exposure.draw_string(_latin, Vector2(249, -5), "%.2f" % _exposure.value,
        HORIZONTAL_ALIGNMENT_RIGHT, 90, 16, Style.INK)
    _exposure.draw_rect(Rect2(9, 14, 330, 2), Color(Style.INK, 0.22))
    _exposure.draw_rect(Rect2(9, 14, x - 9, 2), Style.ORANGE)
    for i in 42:
        var u := 9.0 + 330.0 * i / 41.0
        var length := 6 if i % 5 == 0 or i == 41 else 3
        _exposure.draw_line(Vector2(u, 21), Vector2(u, 21 + length), Color(Style.INK, 0.35), 1, true)
    var hot := Rect2(Vector2.ZERO, _exposure.size).has_point(_exposure.get_local_mouse_position())
    var c := Vector2(x, 15)
    _exposure.draw_circle(c, 7.5 if hot else 6, Style.ORANGE, true, -1, true)
    _exposure.draw_circle(c, 2, Style.IVORY, true, -1, true)


func _draw_action(b: Button, primary: bool) -> void:
    var heat := _hot[b]
    var bounds := Rect2(Vector2.ZERO, b.size)
    if primary:
        b.draw_rect(bounds, Style.INK.lerp(Style.ORANGE, heat))
    else:
        b.draw_rect(bounds, Color(Style.INK, 0.04 * heat))
        b.draw_rect(bounds.grow(-0.5), Color(Style.INK, 0.24 + 0.35 * heat), false, 1)
    var ink := Style.IVORY if primary and heat < 0.55 else Style.INK
    var dy := int(b.button_pressed)
    b.draw_string(_host.face, Vector2(10, 23 + dy), b.text, HORIZONTAL_ALIGNMENT_CENTER, b.size.x, 15, ink)
    var c := Vector2(28 - heat * 2 if primary else 27, 17 + dy)
    if primary:
        b.draw_polyline(PackedVector2Array([
            c + Vector2(-1, -5), c + Vector2(-6, 0), c + Vector2(-1, 5),
        ]), ink, 1.5, true)
        b.draw_line(c + Vector2(-6, 0), c + Vector2(7, 0), ink, 1.5, true)
    else:
        b.draw_rect(Rect2(c - Vector2(8, 5), Vector2(16, 11)), ink, false, 1.4, true)
        b.draw_arc(c, 3, 0, TAU, 20, ink, 1.4, true)
        b.draw_line(c + Vector2(-4, -8), c + Vector2(4, -8), ink, 1.5, true)
