extends Control
## A single virtual list, even for six-figure shows.
const Style := preload("res://hud/style.gd")
const Plan := preload("res://topview/plan.gd")
const ROW := 35
const TOP := 36

signal chosen(id: int, add: bool, toggle: bool)
signal focused(id: int)
var plan: Plan
var start := 0
var _hot := -1


func setup(model: Plan) -> void:
    name = "DeviceList"
    plan = model
    mouse_force_pass_scroll_events = false
    mouse_default_cursor_shape = CURSOR_POINTING_HAND
    clip_contents = true
    mouse_exited.connect(func(): _hot = -1; queue_redraw())
    resized.connect(reveal)


func _page() -> int:
    return maxi(1, floori((size.y - TOP) / float(ROW)))


func reveal() -> void:
    var page := _page()
    if plan.cursor < start or plan.cursor >= start + page:
        start = plan.cursor - (page >> 1)
    start = clampi(start, 0, maxi(0, plan.matches.size() - page))
    queue_redraw()


func _gui_input(event: InputEvent) -> void:
    if not event is InputEventMouse:
        return
    var row := floori((event.position.y - TOP) / float(ROW))
    var hit := start + row if row >= 0 and row < _page() and start + row < plan.matches.size() else -1
    if event is InputEventMouseMotion:
        if hit != _hot:
            _hot = hit
            tooltip_text = "" if hit < 0 else plan.label(plan.matches[hit])
            queue_redraw()
    elif event is InputEventMouseButton and event.pressed:
        if event.button_index in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN]:
            start = clampi(start + (3 if event.button_index == MOUSE_BUTTON_WHEEL_DOWN else -3),
                0, maxi(0, plan.matches.size() - _page()))
            _hot = -1
            queue_redraw()
        elif hit >= 0 and event.button_index == MOUSE_BUTTON_LEFT:
            if event.double_click:
                focused.emit(plan.matches[hit])
            else:
                plan.cursor = hit
                chosen.emit(plan.matches[hit], event.shift_pressed, event.ctrl_pressed or event.meta_pressed)
    accept_event()


func _draw() -> void:
    if not plan:
        return
    var font := get_theme_default_font()
    var n := plan.matches.size()
    var page := _page()
    draw_rect(Rect2(Vector2.ZERO, size), Style.IVORY.lerp(Style.INK, 0.018))
    draw_string(font, Vector2(11, 23), "设备   %d" % n, 0, size.x - 85, 14, Style.INK)
    draw_string(font, Vector2(0, 23), "选中 %d" % plan.selected.size(), 2, size.x - 10, 14, Style.INK)
    draw_line(Vector2(0, TOP - 1), Vector2(size.x, TOP - 1), Color(Style.INK, 0.16))
    for i in range(start, mini(n, start + page)):
        var id := plan.matches[i]
        var order: int = plan.rank.get(id, 0)
        var y := (i - start) * ROW + TOP
        if i == plan.cursor or i == _hot or order:
            var tint := Color(Style.ORANGE, 0.16) if order else Color(Style.INK, 0.06)
            draw_rect(Rect2(0, y, size.x, ROW), tint)
        if i == plan.cursor:
            draw_rect(Rect2(0, y + 4, 3, ROW - 8), Style.ORANGE)
        var caption := str(order) if order else {"jet":"喷", "lift":"升", "lamp":"灯", "draft":"点"}[plan.family(id)] as String
        draw_string(font, Vector2(4, y + 22), caption, 1, 36, 13, Color(Style.INK, 0.66))
        var text := plan.label(id).replace("\n", " ")
        draw_string(font, Vector2(44, y + 23), text, 0, size.x - 53, 15, Style.INK)
    if n > page:
        var track := size.y - TOP
        var thumb := maxf(18, track * page / n)
        draw_rect(Rect2(size.x - 4, TOP + start * (track - thumb) / (n - page),
            3, thumb), Color(Style.INK, 0.38))
