extends Control
## Navigation over the live stage. Only the buttons intercept pointer input.

const Style = preload("res://hud/style.gd")
const Marks = preload("res://orbit/nav_marks.gd")
const TITLES := ["星图", "建造", "全场", "归位", "工程", "观演", "选项"]
const KEYS := ["M", "B", "Tab", "Home", "", "V", "F2"]
const NAMES := ["Orbit", "Build", "Area", "Reset", "Studio", "Spectator", "Options"]
const BUILD := 1
const AREA := 2
const SPECTATOR := 5
const OPTIONS := 6

var _hud: CanvasLayer
var _host: Node
var _navigation: Font
var _buttons: Array[Button] = []
var _labels := PackedStringArray(TITLES)
var _world := ""
var _pitch := 92.0
var _start := 0.0
var _hot := -1
var _marker := Control.new()
var _motion: Tween


func setup(hud: CanvasLayer) -> void:
    _hud = hud
    _host = hud.host
    _navigation = _host.face
    mouse_filter = MOUSE_FILTER_IGNORE
    var blank := StyleBoxEmpty.new()
    var actions: Array[Callable] = [
        _host.show_orbit, _toggle_build, _host.toggle_area,
        _host.camera.reset_view, _open_studio, _host.camera.toggle_spectator, _hud.toggle_options
    ]
    for i in TITLES.size():
        var tab := Button.new()
        tab.name = NAMES[i]
        tab.focus_mode = FOCUS_NONE # Tab, Space and Home belong to the stage.
        tab.mouse_filter = MOUSE_FILTER_STOP
        tab.mouse_force_pass_scroll_events = false
        tab.mouse_default_cursor_shape = CURSOR_POINTING_HAND
        for state in ["normal", "hover", "pressed", "disabled", "focus", "hover_pressed"]:
            tab.add_theme_stylebox_override(state, blank)
        tab.draw.connect(_draw_tab.bind(i))
        tab.mouse_entered.connect(_hover.bind(i))
        tab.mouse_exited.connect(_leave.bind(i))
        tab.pressed.connect(actions[i])
        _buttons.append(tab)
        add_child(tab)
    _marker.name = "CurrentMode"
    _marker.mouse_filter = MOUSE_FILTER_IGNORE
    _marker.draw.connect(_draw_marker)
    add_child(_marker)
    _host.camera.viewpoint_changed.connect(refresh, CONNECT_DEFERRED)
    resized.connect(_layout)
    _hud.panel.visibility_changed.connect(_retarget)
    _layout()
    refresh()


func _toggle_build() -> void:
    _host.build_mode(not _host.building)


func _open_studio() -> void:
    if _host.has_method("open_studio"):
        _host.open_studio()
    else:
        _hud.notice("工程入口暂不可用")


func refresh() -> void:
    _world = str(_host.data.worlds[_host.selected].name) if _host.selected >= 0 else "自由存档"
    _labels[BUILD] = "收起" if _host.building else "建造"
    _buttons[SPECTATOR].disabled = not _host.camera.can_watch()
    _labels[SPECTATOR] = "返回" if _host.camera.watching() else "观演"
    _labels[AREA] = "演出区" if _host.camera.overview else "全场"
    for i in _buttons.size():
        var tab := _buttons[i]
        tab.accessibility_name = _labels[i]
        tab.tooltip_text = _labels[i] + ("   " + KEYS[i] if KEYS[i] else "")
        tab.queue_redraw()
    _retarget()
    queue_redraw()


func _layout() -> void:
    var padding := 14.0 if size.x > 660 else 4.0
    var reserve := minf(224.0, size.x * 0.26)
    _pitch = clampf(floorf((size.x - reserve - padding) / TITLES.size()), 38.0, 92.0)
    _start = size.x - padding - _pitch * TITLES.size()
    for i in _buttons.size():
        _buttons[i].position = Vector2(_start + i * _pitch, 0)
        _buttons[i].size = Vector2(_pitch, size.y)
    _marker.size = Vector2(_pitch, 2)
    _retarget(true)
    queue_redraw()


func _hover(index: int) -> void:
    _hot = index
    _retarget()


func _leave(index: int) -> void:
    if _hot == index:
        _hot = -1
        _retarget()


func _retarget(snap := false) -> void:
    var index := _hot
    if index < 0:
        index = OPTIONS if _hud.panel.visible else BUILD if _host.building else AREA
    var target := Vector2(_start + index * _pitch, size.y - 2)
    if _motion:
        _motion.kill()
    if snap or not is_visible_in_tree():
        _marker.position = target
    elif not _marker.position.is_equal_approx(target):
        _motion = create_tween().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
        _motion.tween_property(_marker, "position", target, 0.115)


func _draw_marker() -> void:
    var inset := roundf(_pitch * 0.22)
    _marker.draw_rect(Rect2(inset, 0, _pitch - 2 * inset, 2), Style.ORANGE)


func _draw() -> void:
    if not _host:
        return
    var cy := roundf(size.y / 2)
    var rule := Color(Style.IVORY, 0.20)
    for i in range(1, TITLES.size()):
        var x := _start + i * _pitch + 0.5
        draw_line(Vector2(x, cy - 9), Vector2(x, cy + 9), rule, 1)
    if _start >= 63:
        draw_set_transform(Vector2(0, cy - 29.52), 0, Vector2.ONE * 0.82)
        Marks.brand(self)
        draw_set_transform(Vector2.ZERO)
    if _start >= 142:
        var pixels := 17 if _start > 184 else 15
        _text(self, _world, 74, cy, _start - 83, pixels, Style.IVORY)


func _text(canvas: Control, label: String, x: float, y: float, available: float, pixels: int, tint: Color) -> void:
    var baseline := y + (_navigation.get_ascent(pixels) - _navigation.get_descent(pixels)) * 0.5
    canvas.draw_string(_navigation, Vector2(x, roundf(baseline)), label, HORIZONTAL_ALIGNMENT_LEFT,
        available, pixels, tint)


func _draw_tab(index: int) -> void:
    var tab := _buttons[index]
    var over := tab.is_hovered()
    var down := tab.get_draw_mode() == BaseButton.DRAW_PRESSED
    var cy := roundf(size.y / 2)
    var pixels := 16 if _pitch >= 86 else 15
    var label := _labels[index]
    var advance := _navigation.get_string_size(label, HORIZONTAL_ALIGNMENT_LEFT, -1, pixels).x
    var show_text := _pitch >= advance + 32
    var span := 20.0 + (7 + advance if show_text else 0.0)
    var x := roundf((_pitch - span) / 2)
    var tint: Color = Style.COPPER if down else Style.IVORY if over else Color(Style.IVORY, 0.93)
    if tab.disabled: tint.a = 0.32
    if down or over:
        tab.draw_rect(Rect2(3, cy - 17, _pitch - 6, 34), Color(Style.IVORY, 0.13 if down else 0.065))
    var factor := 0.42 if index == 0 else 0.48
    tab.draw_set_transform(Vector2(x + 10, cy), 0, Vector2.ONE * factor)
    _glyph(tab, index, Style.COPPER if over else tint, 3.1)
    tab.draw_set_transform(Vector2.ZERO)
    if show_text:
        _text(tab, label, x + 27, cy, advance + 2, pixels, tint)


func _glyph(tab: Button, index: int, tint: Color, width: float) -> void:
    match index:
        0:
            for ring in 2:
                var ellipse := PackedVector2Array()
                for i in 49:
                    var angle := TAU * i / 48.0
                    var v := Vector2((25 - ring * 11) * cos(angle), (13 - ring * 6) * sin(angle))
                    ellipse.append(v.rotated(-0.41))
                tab.draw_polyline(ellipse, tint, width * 0.76, true)
            tab.draw_circle(Vector2.ZERO, 4, tint, true, -1, true)
            tab.draw_circle(Vector2(22, -11), 3.5, tint, true, -1, true)
        BUILD:
            tab.draw_polyline(PackedVector2Array([
                Vector2(-18, 15), Vector2(3, -6), Vector2(-1, -11), Vector2(-7, -13),
                Vector2(-3, -19), Vector2(6, -14), Vector2(10, -10), Vector2(13, -10),
                Vector2(19, -4), Vector2(12, 3), Vector2(7, -2), Vector2(-14, 19), Vector2(-18, 15)
            ]), tint, width, true)
            tab.draw_line(Vector2(3, -6), Vector2(7, -2), tint, width, true)
        AREA:
            for sx in [-1, 1]:
                for sy in [-1, 1]:
                    tab.draw_polyline(PackedVector2Array([
                        Vector2(9 * sx, 19 * sy), Vector2(20 * sx, 19 * sy), Vector2(20 * sx, 9 * sy)
                    ]), tint, width, true)
            tab.draw_line(Vector2(-6, 0), Vector2(6, 0), tint, width, true)
            if not _host.camera.overview:
                tab.draw_line(Vector2(0, -6), Vector2(0, 6), tint, width, true)
        3:
            tab.draw_arc(Vector2.ZERO, 16, -2.40, 2.98, 48, tint, width, true)
            tab.draw_polyline(PackedVector2Array([
                Vector2(-11, -20), Vector2(-12, -10), Vector2(-2, -10)
            ]), tint, width, true)
            tab.draw_polyline(PackedVector2Array([
                Vector2(-6, 5), Vector2(0, -8), Vector2(6, 5), Vector2(0, 2), Vector2(-6, 5)
            ]), tint, width, true)
        4:
            tab.draw_polyline(PackedVector2Array([
                Vector2(-20, -14), Vector2(-6, -14), Vector2(-1, -9), Vector2(16, -9),
                Vector2(16, -3), Vector2(-13, -3), Vector2(-19, 14), Vector2(-20, -14)
            ]), tint, width, true)
            tab.draw_polyline(PackedVector2Array([
                Vector2(15, -3), Vector2(21, -3), Vector2(15, 14), Vector2(-19, 14)
            ]), tint, width, true)
        SPECTATOR:
            for sign_y in [-1.0, 1.0]:
                tab.draw_polyline(PackedVector2Array([
                    Vector2(-21, 0), Vector2(-12, 9 * sign_y), Vector2(0, 13 * sign_y),
                    Vector2(12, 9 * sign_y), Vector2(21, 0)
                ]), tint, width, true)
            tab.draw_arc(Vector2.ZERO, 6.0, 0, TAU, 32, tint, width, true)
        OPTIONS:
            var teeth := PackedVector2Array()
            for i in 8:
                for j in 4:
                    var angle: float = i * TAU / 8.0 + [-0.23, -0.13, 0.13, 0.23][j]
                    teeth.append(Vector2.RIGHT.rotated(angle) * (20.0 if j in [1, 2] else 16.0))
            teeth.append(teeth[0])
            tab.draw_polyline(teeth, tint, width, true)
            tab.draw_arc(Vector2.ZERO, 7, 0, TAU, 40, tint, width, true)
