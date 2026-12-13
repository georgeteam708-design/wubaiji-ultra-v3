extends Control
## Independent work, camera and venue controls. The scene between them always
## accepts stage input. Geometry is shared with hit testing and occlusion.
const Style := preload("res://hud/style.gd")
const Layout := preload("res://hud/navigation_layout.gd")
const Marks := preload("res://orbit/nav_marks.gd")
const TITLES := ["星图", "建造", "全场", "归位", "工程", "观演", "选项", "查设备", "拍摄", "休眠", "预演", "水面", "编排", "平面"]
const KEYS := ["M", "B", "Tab", "Home", "Ctrl K", "V", "F2", "Ctrl F", "F12", "", "Space", "", "", ""]
const NAMES := ["Orbit", "Build", "Area", "Reset", "Studio", "Spectator", "Options", "Find", "Photo", "Park", "Preview", "Water", "Score", "Plan"]
enum { ORBIT, BUILD, AREA, RESET, STUDIO, SPECTATOR, OPTIONS, FIND, PHOTO, PARK, PREVIEW, WATER, SCORE, PLAN }

var _hud: CanvasLayer
var _host: Node
var _navigation: Font
var _buttons: Array[Button] = []
var _labels := PackedStringArray(TITLES)
var _world := ""
var _tint := PackedFloat32Array()
var _motion: Array[Tween] = []
var _bound := false


func setup(hud: CanvasLayer) -> void:
    _hud = hud
    _host = hud.host
    _navigation = _host.face
    mouse_filter = MOUSE_FILTER_IGNORE
    var blank := StyleBoxEmpty.new()
    _tint.resize(TITLES.size())
    _motion.resize(TITLES.size())
    for i in TITLES.size():
        var tab := Button.new()
        tab.name = NAMES[i]
        tab.focus_mode = FOCUS_NONE
        tab.mouse_filter = MOUSE_FILTER_STOP
        tab.mouse_force_pass_scroll_events = false
        tab.mouse_default_cursor_shape = CURSOR_POINTING_HAND
        for state in ["normal", "hover", "pressed", "disabled", "focus", "hover_pressed"]:
            tab.add_theme_stylebox_override(state, blank)
        tab.draw.connect(_draw_tab.bind(i))
        tab.mouse_entered.connect(_hover.bind(i, 1.0))
        tab.mouse_exited.connect(_hover.bind(i, 0.0))
        tab.pressed.connect(_activate.bind(i))
        _buttons.append(tab)
        add_child(tab)
    _host.camera.viewpoint_changed.connect(refresh, CONNECT_DEFERRED)
    _hud.screen.resized.connect(_layout)
    _layout()
    refresh()


func bind_panels() -> void:
    _bound = true
    for overlay in [_hud.panel, _host.studio, _host.probe.panel, _host.probe]:
        overlay.visibility_changed.connect(refresh)
    refresh()


func _activate(i: int) -> void:
    match i:
        ORBIT: _host.show_orbit()
        BUILD: _host.build_mode(not _host.building)
        AREA: _host.toggle_area()
        RESET: _host.camera.reset_view()
        STUDIO: _host.open_studio()
        SPECTATOR: _host.camera.toggle_spectator()
        OPTIONS: _hud.toggle_options()
        FIND: _hud.toggle_find()
        PHOTO: _host.photo()
        PARK: _host.set_parked(not _host.parked)
        PREVIEW: _host.toggle_play()
        WATER: _host.toggle_water_view()
        SCORE: _host.toggle_score()
        PLAN: _host.toggle_plan()


func _active(i: int) -> bool:
    match i:
        BUILD: return _host.building
        STUDIO: return _bound and _host.studio.visible
        FIND: return _bound and _host.probe.visible and _host.probe.panel.visible
        SPECTATOR: return _host.camera.watching()
        AREA: return _host.camera.overview
        OPTIONS: return _hud.panel.visible
        PARK: return _host.parked
        PREVIEW: return _host.playing
        WATER: return _host.basin.inspecting
        PLAN: return "plan" in _host and _host.plan.visible
        SCORE: return "score" in _host and _host.score.is_inside_tree() and _host.score.visible
    return false


func refresh() -> void:
    _world = str(_host.data.worlds[_host.selected].name) if _host.selected >= 0 else "自由存档"
    _labels[BUILD] = "回演出" if _host.building else "建造"
    _labels[SPECTATOR] = "返回" if _host.camera.watching() else "观演"
    _labels[AREA] = "演出区" if _host.camera.overview else "全场"
    _labels[PARK] = "唤醒" if _host.parked else "休眠"
    _labels[PREVIEW] = "暂停" if _host.playing else "预演"
    _buttons[PREVIEW].visible = _host.building
    _buttons[WATER].visible = _host.building
    _labels[WATER] = "显水面" if _host.basin.inspecting else "看水下"
    _buttons[SPECTATOR].disabled = not _host.camera.can_watch()
    for i in _buttons.size():
        var tab := _buttons[i]
        tab.accessibility_name = _labels[i] if i != ORBIT else "星图 · " + _world
        tab.tooltip_text = tab.accessibility_name + ("   " + KEYS[i] if KEYS[i] else "")
        if i == SPECTATOR and tab.disabled:
            tab.tooltip_text = "返回演出后使用观演视角" if _host.building else "当前场地没有演出"
        if i == PARK:
            tab.tooltip_text = "恢复设备姿态" if _host.parked else "暂停演出并收起设备"
        if i == FIND and _host.building:
            tab.tooltip_text = "返回演出查找工程设备"
        tab.queue_redraw()
    queue_redraw()


func _layout() -> void:
    var boxes := Layout.regions(_hud.screen.size)
    for tab in _buttons:
        var rect: Rect2 = boxes[String(tab.name)]
        tab.position = rect.position
        tab.size = rect.size
    queue_redraw()


func covers(point: Vector2, margin := 0.0) -> bool:
    for tab in _buttons:
        if tab.visible and tab.get_global_rect().grow(margin).has_point(point):
            return true
    return false


func _hover(i: int, target: float) -> void:
    if _motion[i]:
        _motion[i].kill()
    _motion[i] = create_tween().set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_OUT)
    _motion[i].tween_method(_mix.bind(i), _tint[i], target, 0.14)


func _mix(heat: float, i: int) -> void:
    _tint[i] = heat
    _buttons[i].queue_redraw()


func _plate(first: int, last: int) -> void:
    var bounds := _buttons[first].get_rect().merge(_buttons[last].get_rect())
    Layout.surface(self, bounds, Color(Style.INK, 0.81), Color(Style.IVORY, 0.29))


func _draw() -> void:
    if _buttons.is_empty(): return
    _plate(ORBIT, ORBIT)
    _plate(BUILD, STUDIO)
    _plate(AREA, PHOTO)
    _plate(PARK, PARK)
    if _host.building: _plate(PREVIEW, WATER)
    Layout.surface(self, Layout.environment(size.x).merge(_buttons[OPTIONS].get_rect()),
        Color(Style.INK, 0.81), Color(Style.IVORY, 0.29))
    for index in [FIND, SCORE, PLAN, STUDIO, RESET, SPECTATOR, PHOTO]:
        var tab := _buttons[index]
        draw_rect(Rect2(tab.position + Vector2(12, 0), Vector2(tab.size.x - 24, 1)), Color(Style.IVORY, 0.18))
    draw_rect(Rect2(_buttons[OPTIONS].position + Vector2(0, 10), Vector2(1, 24)), Color(Style.IVORY, 0.28))


func _draw_tab(index: int) -> void:
    var tab := _buttons[index]
    var active := _active(index)
    var down := tab.get_draw_mode() == BaseButton.DRAW_PRESSED
    var heat := 0.0 if tab.disabled else _tint[index]
    var cy := roundf(tab.size.y / 2)
    var tint := Style.IVORY
    var key: bool = index == BUILD and not _host.building
    if key or active or heat > 0:
        var accent := Style.ORANGE if active or key else Style.IVORY
        var fill := Color(accent, 0.24 if down else (0.13 if active or key else 0.0) + heat * 0.11)
        Layout.surface(tab, Rect2(Vector2.ZERO, tab.size).grow(-2), fill, Color(accent, 0))
        tab.draw_rect(Rect2(0, cy - 10 - 4 * heat, 3, 20 + 8 * heat), Color(accent, 1.0 if active or key else heat))
    if tab.disabled: tint.a = 0.48
    var glyph := Style.COPPER if active or key or down else tint.lerp(Style.COPPER, heat)
    var x := (24.0 if index != ORBIT else 130.0) + roundf(2.0 * heat)
    if index == ORBIT:
        tab.draw_set_transform(Vector2(-4, cy - 26), 0, Vector2.ONE * 0.72)
        Marks.brand(tab)
        tab.draw_set_transform(Vector2.ZERO)
        _text(tab, _world, 50, cy, 76, 17, tint)
        x = 148
    tab.draw_set_transform(Vector2(x, cy + int(down)), 0, Vector2.ONE * (0.46 + heat * 0.04))
    _glyph(tab, index, glyph, 3.2)
    tab.draw_set_transform(Vector2.ZERO)
    _text(tab, _labels[index], x + 18, cy, tab.size.x - x - 18, 17 if index in [BUILD, FIND, SCORE, PLAN, STUDIO] else 16, tint)


func _text(canvas: Control, label: String, x: float, y: float, available: float, pixels: int, tint: Color) -> void:
    var baseline := y + (_navigation.get_ascent(pixels) - _navigation.get_descent(pixels)) * 0.5
    canvas.draw_string(_navigation, Vector2(x, roundf(baseline)), label, HORIZONTAL_ALIGNMENT_LEFT,
        available, pixels, tint)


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
        FIND:
            tab.draw_arc(Vector2(-4, -4), 13, 0, TAU, 40, tint, width, true)
            tab.draw_line(Vector2(5, 5), Vector2(19, 19), tint, width + 0.6, true)
            tab.draw_circle(Vector2(-4, -4), 3.5, tint, true, -1, true)
        PHOTO:
            tab.draw_polyline(PackedVector2Array([Vector2(-20,-10), Vector2(-10,-10), Vector2(-6,-16),
                Vector2(6,-16), Vector2(10,-10), Vector2(20,-10), Vector2(20,15),
                Vector2(-20,15), Vector2(-20,-10)]), tint, width, true)
            tab.draw_arc(Vector2(0,2), 8, 0, TAU, 28, tint, width, true)
        PARK:
            tab.draw_line(Vector2(0,-21), Vector2(0,0), tint, width, true)
            tab.draw_arc(Vector2(0,1), 16, -0.97, 4.11, 44, tint, width, true)
        PLAN:
            for side in [-1, 1]:
                tab.draw_polyline(PackedVector2Array([Vector2(side * 7,-18), Vector2(side * 19,-12),
                    Vector2(side * 19,15), Vector2(side * 7,9), Vector2(side * 7,-18)]), tint, width, true)
            for y in [-18,9]:
                tab.draw_line(Vector2(-7,y), Vector2(7,y), tint, width, true)
        SCORE:
            for r in 3:
                var x := -19 + (8 if r == 1 else 0)
                tab.draw_rect(Rect2(x, r * 12 - 15, 32 - r * 3, 6), tint)
            tab.draw_line(Vector2(5, -21), Vector2(5, 21), tint, 2.5, true)
        WATER:
            for dy in [-7, 7]:
                var wave := PackedVector2Array()
                for j in 33:
                    wave.append(Vector2((j - 16) * 1.25, dy + sin(j * TAU / 24.0) * 4))
                tab.draw_polyline(wave, tint, width, true)
        PREVIEW:
            if _host.playing:
                for dx in [-8, 8]:
                    tab.draw_line(Vector2(dx,-14), Vector2(dx,14), tint, width * 1.6, true)
            else:
                tab.draw_colored_polygon(PackedVector2Array([Vector2(-11,-15), Vector2(16,0), Vector2(-11,15)]), tint)
