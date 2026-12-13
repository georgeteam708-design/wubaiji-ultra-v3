extends Control
## The show timeline is independent of the optional, shuffled ambient soundtrack.
const Style = preload("res://hud/style.gd")
const MAX_FRAMES := 1024
const MAX_OUTPUTS := 48
enum Hit { NONE, PLAY, BACK, NEXT, SEEK, CUES, CLEAN }

var host: Node
var _title_font: Font
var _digits: Font
var _length := 1.0
var _levels := PackedFloat32Array()
var _activity := PackedFloat32Array()
var _bars := PackedVector2Array()
var _accents := PackedVector2Array()
var _left := 330.0
var _width := 1.0
var _surface := StyleBoxFlat.new()
var _keycap := StyleBoxFlat.new()
var _clip := Control.new()
var _fill := Control.new()
var _front := Control.new()
var _down := Hit.NONE
var _over := Hit.NONE
var _resume := false
var _position := -1.0
var _preview := -1.0
var _cues_open := false

func setup(stage: Node) -> void:
    host = stage
    _length = maxf(0.001, host.duration)
    _title_font = host.face
    _digits = host.hud.latin_face if host.hud.latin_face else host.face
    _surface.bg_color = Color(Style.IVORY, 0.96)
    _surface.set_corner_radius_all(5)
    _surface.set_border_width_all(1)
    _surface.border_color = Color(Color.WHITE, 0.8)
    _surface.shadow_size = 5
    _surface.shadow_offset = Vector2(0, 2)
    _surface.shadow_color = Color(Style.INK, 0.20)
    _keycap.set_corner_radius_all(3)
    focus_mode = Control.FOCUS_CLICK
    mouse_filter = Control.MOUSE_FILTER_STOP
    mouse_force_pass_scroll_events = false
    for child in [_clip, _fill, _front]:
        child.mouse_filter = Control.MOUSE_FILTER_IGNORE
    add_child(_clip)
    _clip.clip_contents = true
    _clip.add_child(_fill)
    _fill.draw.connect(_draw_played)
    add_child(_front)
    _front.draw.connect(_draw_front)
    mouse_exited.connect(_leave)
    visibility_changed.connect(_visibility)
    get_window().focus_exited.connect(_cancel)
    resized.connect(_layout)
    _sample_show()
    _layout()

func _sample_show() -> void:
    # godot_stage._Feed.sample packs pressure, R, G, B. Reuse the decoded
    # independent lamp buffer for light-only shows, never decode a second copy.
    var count: int = host.data.fixtures.size()
    var frames := int(host.data.frame_count)
    var bank: PackedByteArray = host.bank
    var stride := 4
    if count == 0:
        count = int(host.data.get("lamp_count", 0))
        if count == 0 or not host.lamps:
            return
        bank = host.lamps.lamps._rgb
        stride = 3
    if bank.size() != frames * count * stride:
        return
    var outputs := mini(count, MAX_OUTPUTS)
    var samples := mini(frames, MAX_FRAMES)
    _levels.resize(samples)
    _activity.resize(samples)
    var slots := PackedInt32Array()
    var heights := PackedFloat32Array()
    for j in outputs:
        var slot := floori((j + 0.5) * count / outputs)
        slots.append(slot)
        if stride == 4:
            heights.append(maxf(0.0, host.data.fixtures[slot].get("max_height_m", 1.0)))
    var peak := 0.0
    var motion_sum := 0.0
    for i in samples:
        var frame := floori((i + 0.5) * frames / samples)
        var energy := 0.0
        var brightness := 0.0
        var motion := 0.0
        for j in outputs:
            var offset := (frame * count + slots[j]) * stride
            var rgb := offset + stride - 3
            var light := 0.213 * bank[rgb] + 0.715 * bank[rgb+1] + 0.072 * bank[rgb+2]
            brightness += light / 255.0
            var previous := offset - count * stride if frame > 0 else offset
            if stride == 4:
                # Match the jet shader's v = sqrt(2gh), with h scaled by flow.
                var h := heights[j] * bank[offset] / 255.0
                var prior := heights[j] * bank[previous] / 255.0
                energy += h
                motion += absf(sqrt(19.62 * h) - sqrt(19.62 * prior))
            else:
                var prior_light := 0.213 * bank[previous] + 0.715 * bank[previous+1] + 0.072 * bank[previous+2]
                motion += absf(light - prior_light)
        _levels[i] = energy + brightness
        _activity[i] = motion
        motion_sum += motion
        peak = maxf(peak, _levels[i])
    if peak > 0:
        for i in samples:
            _levels[i] /= peak
            # Limit the influence of a single ignition spike on quieter passages.
            var transient := clampf(_activity[i] * samples / maxf(motion_sum, 0.0001), 0.0, 1.0)
            _activity[i] = _levels[i] * (0.28 + 0.72 * transient)

func cue_lane() -> Vector2:
    # item_rect_changed precedes resized, so clients need the current bounds.
    return Vector2(_left, maxf(1.0, size.x - _left - 136.0))

func set_cues_open(active: bool) -> void:
    _cues_open = active
    queue_redraw()

func _layout() -> void:
    _width = cue_lane().y
    _front.size = size
    _fill.size = size
    _clip.position.x = _left
    _clip.size.y = size.y
    _fill.position.x = -_left
    _bars.clear()
    _accents.clear()
    var columns := clampi(roundi(_width / 4.0), 1, 420)
    for column in columns:
        var x := _left + (column + 0.5) * _width / columns
        var first := floori(float(column) * _levels.size() / columns)
        var last := ceili(float(column+1) * _levels.size() / columns)
        var level := 0.0
        var accent := 0.0
        for index in range(first, last):
            level = maxf(level, _levels[index])
            accent = maxf(accent, _activity[index])
        _bars.append(Vector2(x, 33))
        _bars.append(Vector2(x, 33 - maxf(1.0, level * 25.0)))
        _accents.append(Vector2(x, 33))
        _accents.append(Vector2(x, 33 - maxf(1.0, accent * 25.0)))
    _fill.queue_redraw()
    refresh()

func refresh() -> void:
    if not host:
        return
    _position = fposmod(host.clock, _length)
    _clip.size.x = _width * _position / _length
    queue_redraw()
    _front.queue_redraw()

func _process(_delta: float) -> void:
    if not is_visible_in_tree() or not host:
        return
    var seconds := fposmod(host.clock, _length)
    if seconds == _position:
        return
    _position = seconds
    _clip.size.x = _width * seconds / _length
    _front.queue_redraw()

func _stamp(seconds: float) -> String:
    if _length < 1.0:
        return "%.3fs" % seconds
    return "%02d:%02d" % [floori(seconds / 60.0), int(seconds) % 60]

func _draw() -> void:
    if not host:
        return
    draw_style_box(_surface, Rect2(Vector2.ZERO, size))
    for x in [150.5, size.x - 56.5]:
        draw_line(Vector2(x, 12), Vector2(x, 52), Color(Style.INK, 0.19), 1.0)
    var title := str(host.data.name).strip_edges().replace("\n"," ").left(64)
    var room := _left - 191.0
    if title.contains(" · ") and _title_font.get_string_size(title, 0, -1, 16).x > room:
        title = title.get_slice(" · ", 0)
    var face := _digits if title.to_utf8_buffer().size() == title.length() else _title_font
    if face.get_string_size(title,0,-1,16).x > room:
        while title.length() > 1 and face.get_string_size(title+"…",0,-1,16).x > room:
            title = title.left(-1)
        title += "…"
    draw_string(face,Vector2(165,27),title,HORIZONTAL_ALIGNMENT_LEFT,room,16,Style.INK)
    draw_multiline(_bars, Color(Style.INK,0.17), 2.4, true)
    draw_multiline(_accents, Color(Style.INK,0.37), 2.4, true)
    _draw_scale()
    _draw_controls()

func _draw_played() -> void:
    _fill.draw_multiline(_bars, Style.ORANGE.lightened(0.38), 2.4, true)
    _fill.draw_multiline(_accents, Style.ORANGE, 2.4, true)

func _draw_scale() -> void:
    draw_line(Vector2(_left,36.5),Vector2(_left+_width,36.5),Color(Style.INK,0.35),1.0)
    var step := 1.0
    var intervals := [1.0,2.0,5.0,10.0,15.0,30.0,60.0,120.0,300.0,600.0,900.0,1800.0,3600.0]
    if _length < 1.0:
        intervals = [0.001,0.002,0.005,0.01,0.02,0.05,0.1,0.2,0.5]
    for interval in intervals:
        step = interval
        if step * _width / _length >= 68.0:
            break
    var marks := mini(128, ceili(_length / step))
    for i in range(marks+1):
        var seconds := step*i if i < marks else _length
        var x := _left + seconds * _width / _length
        if i < marks and x > _left + _width - 62:
            continue
        draw_line(Vector2(x,37),Vector2(x,42),Color(Style.INK,0.63),1.0,true)
        _number(self, x, 56, _stamp(seconds), 13, Color(Style.INK,0.77))
        for j in range(1,4):
            var minor := x + j * step * _width / (4.0 * _length)
            if minor < _left + _width - 5:
                draw_line(Vector2(minor,37),Vector2(minor,39),Color(Style.INK,0.38),1.0,true)

func _number(canvas: Control, x: float, y: float, text: String, pt: int, color: Color) -> void:
    canvas.draw_string(_digits,Vector2(x-43,y),text,HORIZONTAL_ALIGNMENT_CENTER,86,pt,color)

func _button_color(hit: Hit, x: float) -> Color:
    var pressed := _down == hit
    var hovered := _over == hit
    if hit == Hit.PLAY:
        _keycap.bg_color = Style.ORANGE.lightened(0.10) if hovered else Style.ORANGE
        if pressed:
            _keycap.bg_color = Style.ORANGE.darkened(0.10)
        draw_style_box(_keycap, Rect2(x - 19, 13, 38, 38))
        return Color.WHITE
    if pressed or hovered:
        _keycap.bg_color = Color(Style.ORANGE, 0.21 if pressed else 0.11)
        draw_style_box(_keycap, Rect2(x - 20, 10, 40, 44))
        return Style.ORANGE.darkened(0.17)
    return Style.INK

func _counter(seconds: float) -> String:
    if _length < 1 or _length >= 6000:
        return _stamp(seconds)
    return _stamp(seconds) + ".%02d" % (floori(seconds * 100.0) % 100)

func _draw_controls() -> void:
    var play_color := _button_color(Hit.PLAY, 32)
    if host.playing or (_down == Hit.SEEK and _resume):
        for x in [26, 34]:
            draw_rect(Rect2(x, 24, 4, 16), play_color)
    else:
        draw_colored_polygon(PackedVector2Array([Vector2(27,23), Vector2(41,32), Vector2(27,41)]), play_color)
    for direction in [-1, 1]:
        var p := Vector2(100 + direction * 22, 23)
        var ink := _button_color(Hit.BACK if direction < 0 else Hit.NEXT, p.x)
        var v := Vector2(5 * direction, 0)
        draw_colored_polygon(PackedVector2Array([p-v+Vector2.UP*6, p+v, p-v+Vector2.DOWN*6]), ink)
        draw_line(p+v+Vector2(2*direction,-6), p+v+Vector2(2*direction,6), ink, 1.6, true)
        _number(self, p.x, 47, "-10s" if direction < 0 else "+10s", 14, ink)
    var flag := Vector2(size.x - 83, 22)
    var tint := _button_color(Hit.CUES, flag.x)
    if _cues_open:
        tint = Style.ORANGE.darkened(0.2)
    draw_line(flag + Vector2(-6, -7), flag + Vector2(-6, 8), tint, 1.6, true)
    draw_colored_polygon(PackedVector2Array([flag + Vector2(-6,-6), flag + Vector2(8,-6),
        flag + Vector2(5,-2), flag + Vector2(8,2), flag + Vector2(-6,2)]), tint)
    draw_string(_title_font, flag + Vector2(-20,25), "标记", HORIZONTAL_ALIGNMENT_CENTER, 40, 14, tint)
    var corner := _button_color(Hit.CLEAN, size.x - 30)
    for dx in [-1, 1]:
        for dy in [-1, 1]:
            var p := Vector2(size.x - 30 + dx * 9, 32 + dy * 8)
            draw_polyline(PackedVector2Array([p-Vector2(6*dx,0), p, p-Vector2(0,6*dy)]), corner, 1.65, true)
    _number(self, 232, 49, "/", 14, Color(Style.INK, 0.48))
    _number(self, 271, 49, _counter(_length), 15, Color(Style.INK, 0.68))

func _draw_front() -> void:
    _number(_front, 193, 49, _counter(_position), 15, Style.INK)
    var x := _left + _clip.size.x
    if _preview >= 0 and _down != Hit.SEEK:
        _front.draw_line(Vector2(_preview,7), Vector2(_preview,42), Color(Style.INK,0.58), 1.0, true)
    _front.draw_line(Vector2(x,6), Vector2(x,42), Style.ORANGE, 2.0 if _down == Hit.SEEK else 1.4, true)
    var half := 6.0 if _over == Hit.SEEK or _down == Hit.SEEK else 4.0
    _front.draw_colored_polygon(PackedVector2Array([Vector2(x-half,4), Vector2(x+half,4), Vector2(x,11)]), Style.ORANGE)

func _hit(p: Vector2) -> Hit:
    if not Rect2(Vector2.ZERO, size).has_point(p):
        return Hit.NONE
    if p.x >= _left - 12 and p.x <= _left + _width + 12:
        return Hit.SEEK
    if p.y < 7 or p.y > 57:
        return Hit.NONE
    if p.x > size.x - 54 and p.x < size.x - 6:
        return Hit.CLEAN
    if p.x >= size.x - 109 and p.x <= size.x - 57:
        return Hit.CUES
    if p.x >= 8 and p.x < 56:
        return Hit.PLAY
    if p.x >= 56 and p.x < 144:
        return Hit.BACK if p.x < 100 else Hit.NEXT
    return Hit.NONE

func _seek(x: float) -> void:
    host.seek_to(clampf((x-_left)/_width,0.0,1.0)*_length)

func _gui_input(event: InputEvent) -> void:
    if event is InputEventKey and event.pressed and event.keycode in [KEY_LEFT, KEY_RIGHT]:
        host.seek_to(fposmod(host.clock,_length) + (-10 if event.keycode == KEY_LEFT else 10))
        accept_event()
    if event is InputEventMouseMotion:
        var hit := _hit(event.position)
        if hit != _over:
            _over = hit
            queue_redraw()
        _preview = clampf(event.position.x,_left,_left+_width) if _over == Hit.SEEK else -1.0
        mouse_default_cursor_shape = CURSOR_POINTING_HAND if _over != Hit.NONE else CURSOR_ARROW
        if _down == Hit.SEEK:
            _seek(event.position.x)
        _front.queue_redraw()
    if not event is InputEventMouseButton or event.button_index != MOUSE_BUTTON_LEFT:
        return
    accept_event()
    var target := _hit(event.position)
    if event.pressed:
        _down = target
        queue_redraw()
        if target == Hit.SEEK:
            _resume = host.playing
            host.playing = false
            _seek(event.position.x)
    else:
        if _down == Hit.SEEK:
            _seek(event.position.x)
        elif target == _down:
            match target:
                Hit.PLAY: host.toggle_play()
                Hit.BACK: host.seek_to(fposmod(host.clock,_length)-10.0)
                Hit.NEXT: host.seek_to(fposmod(host.clock,_length)+10.0)
                Hit.CUES: host.open_cues()
                Hit.CLEAN: host.hud.hide()
        _cancel()
    _front.queue_redraw()

func _get_tooltip(at_position: Vector2) -> String:
    if at_position.x > 150 and at_position.x < _left - 12:
        return str(host.data.name)
    match _hit(at_position):
        Hit.PLAY: return "暂停  Space" if host.playing else "播放  Space"
        Hit.BACK: return "后退 10 秒"
        Hit.NEXT: return "前进 10 秒"
        Hit.CUES: return "标记与 A/B 循环"
        Hit.CLEAN: return "净屏  H"
        Hit.SEEK: return "演出强度   " + _counter(clampf((at_position.x-_left)/_width,0,1)*_length)
    return ""

func _leave() -> void:
    _over = Hit.NONE
    _preview = -1.0
    queue_redraw()
    _front.queue_redraw()

func _cancel() -> void:
    if _down == Hit.SEEK:
        host.playing = _resume
    _down = Hit.NONE
    queue_redraw()
    _front.queue_redraw()

func _visibility() -> void:
    if not is_visible_in_tree():
        _cancel()
        _leave()
    else:
        refresh()
