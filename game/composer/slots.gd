extends Control
## Draw only the fifteen visible slots, even in a large document. Use
## force_drag only after the original 6 px + outside-slot test succeeds.
const Style := preload("res://hud/style.gd")
const Model := preload("res://composer/vault_model.gd")
const UI := preload("res://composer/controls.gd")
const COLS := 5
const THRESHOLD := 6.0

signal activated(id: String)
signal edit_requested(id: String)
signal page_requested(delta: int)
signal drag_started(payload: Dictionary)
signal drag_ended(success: bool)

var model: Model
var dragging := false
var _down := Vector2.ZERO
var _pending := -1
var _hot := -1
var _cursor := 0


func _ready() -> void:
    focus_mode = FOCUS_ALL
    mouse_force_pass_scroll_events = false
    mouse_exited.connect(_hover.bind(-1))
    focus_entered.connect(queue_redraw)
    focus_exited.connect(queue_redraw)
    accessibility_name = "效果存储台"


func slot_rect(index: int) -> Rect2:
    var x := index % COLS
    var y := floori(index / float(COLS))
    var unit := size / Vector2(COLS, 3)
    var start := (Vector2(x, y) * unit).round()
    return Rect2(start, (Vector2(x + 1, y + 1) * unit).round() - start)


func _slot_at(p: Vector2) -> int:
    if Rect2(Vector2.ZERO, size).has_point(p):
        for index in Model.SLOTS:
            if slot_rect(index).has_point(p):
                return index
    return -1


func _draw() -> void:
    if not model:
        return
    var face := get_theme_default_font()
    for index in Model.SLOTS:
        var box := slot_rect(index)
        var row := model.slot(index)
        var id := str(row.get("id", ""))
        var active := model.active.has(id)
        var selected := id and model.selected == id
        var focused := has_focus() and _cursor == index
        var hot := index == _hot
        var paper := Color(Style.INK, 0.019 if not row else 0.041)
        if selected or focused or hot or active:
            paper = Color(Style.ORANGE, 0.24 if active else (0.14 if selected else 0.09))
        draw_rect(box.grow(-1), paper)
        if selected or focused:
            draw_rect(box.grow(-1.5), Style.ORANGE, false, 1.0)
        var center := box.get_center()
        var pen := box.position.x
        var label := "%02d" % (model.page * Model.SLOTS + index + 1)
        draw_string(face, Vector2(pen + 7, center.y + 4), label, 0, 34, 12, Color(Style.INK, 0.60 if row else 0.43))
        if row.is_empty():
            if hot or focused:
                draw_string(face, Vector2(pen + 47, center.y + 5), "新建", 0, box.size.x - 53, 14, Style.INK)
            continue
        var tag: String = {"flash": "闪", "solo": "独"}.get(row.get("trigger_mode", ""), "")
        var x := pen + (42 if label.length() > 2 else 31)
        var color := Color.from_string(str(row.get("color", "")), Style.ORANGE)
        draw_rect(Rect2(x, center.y - 6, 4, 12), color)
        var width := box.end.x - x - (38 if tag else 19)
        draw_string(face, Vector2(x + 11, center.y + 5), str(row.get("name", id)), 0, width, 14, Style.INK)
        if active:
            draw_rect(Rect2(pen + 1, center.y - 9, 3, 18), Style.ORANGE)
        if tag:
            draw_string(face, Vector2(box.end.x - 21, center.y + 4), tag, 0, 18, 12, Color(Style.INK, 0.68))


func _hover(index: int) -> void:
    if index != _hot:
        _hot = index
        mouse_default_cursor_shape = CURSOR_DRAG if model and model.slot(index) else CURSOR_POINTING_HAND
        queue_redraw()


func _get_tooltip(at_position: Vector2) -> String:
    var index := _slot_at(at_position)
    if not model or dragging or index < 0:
        return ""
    var row := model.slot(index)
    if not row:
        return "新建效果"
    var mode: String = {"flash": "点触 70 ms", "solo": "独奏"}.get(row.get("trigger_mode", ""), "开关")
    return "%s  ·  %s  ·  %s\n拖到时间线   右键编辑" % [row.get("name", ""), row.get("category", ""), mode]


func _gui_input(event: InputEvent) -> void:
    if event is InputEventKey and event.pressed and _keyboard(event):
        accept_event()
    if not event is InputEventMouse:
        return
    accept_event()
    var index := _slot_at(event.position)
    if event is InputEventMouseMotion:
        _hover(index)
        if _pending >= 0 and event.button_mask & MOUSE_BUTTON_MASK_LEFT and _pending != index \
                and _down.distance_to(event.position) >= THRESHOLD:
            _drag()
    elif event is InputEventMouseButton:
        if event.canceled:
            cancel_drag()
        elif event.pressed:
            _press(event, index)
        elif event.button_index == MOUSE_BUTTON_LEFT:
            var pending := _pending
            _pending = -1
            if pending >= 0 and pending == index and _down.distance_to(event.position) < THRESHOLD:
                _activate(index, false)


func _press(event: InputEventMouseButton, index: int) -> void:
    _pending = -1
    if index < 0:
        return
    if event.button_index in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN]:
        page_requested.emit(-1 if event.button_index == MOUSE_BUTTON_WHEEL_UP else 1)
        return
    grab_focus()
    _cursor = index
    queue_redraw()
    if event.button_index == MOUSE_BUTTON_RIGHT or event.double_click:
        _activate(index, true)
    elif event.button_index == MOUSE_BUTTON_LEFT:
        _down = event.position
        _pending = index


func _keyboard(event: InputEventKey) -> bool:
    match event.keycode:
        KEY_LEFT: _cursor = maxi(0, _cursor - 1)
        KEY_RIGHT: _cursor = mini(Model.SLOTS - 1, _cursor + 1)
        KEY_UP: _cursor = maxi(0, _cursor - COLS)
        KEY_DOWN: _cursor = mini(Model.SLOTS - 1, _cursor + COLS)
        KEY_PAGEUP: page_requested.emit(-1)
        KEY_PAGEDOWN: page_requested.emit(1)
        KEY_ENTER, KEY_KP_ENTER, KEY_SPACE, KEY_F2:
            if not event.echo:
                _activate(_cursor, event.keycode == KEY_F2)
        _: return false
    queue_redraw()
    return true


func _activate(index: int, edit: bool) -> void:
    var row := model.slot(index)
    if edit or not row:
        edit_requested.emit(row.get("id", ""))
    else:
        activated.emit(row.id)


func _drag() -> void:
    var row := model.slot(_pending)
    _pending = -1
    if not row:
        return
    var payload := model.placement(row)
    var ghost := Label.new()
    ghost.mouse_filter = MOUSE_FILTER_IGNORE
    ghost.size = Vector2(156, 33)
    ghost.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
    ghost.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
    ghost.text = "  " + str(row.get("name", row.id))
    ghost.add_theme_font_override("font", get_theme_default_font())
    ghost.add_theme_font_size_override("font_size", 14)
    ghost.add_theme_color_override("font_color", Style.INK)
    ghost.add_theme_stylebox_override("normal", UI.plate(Style.IVORY, true))
    dragging = true
    force_drag(payload, ghost)
    drag_started.emit(payload.duplicate(true))


func cancel_drag() -> void:
    _pending = -1
    if dragging and is_inside_tree():
        get_viewport().gui_cancel_drag()


func _notification(what: int) -> void:
    if what == NOTIFICATION_DRAG_END and dragging:
        dragging = false
        drag_ended.emit(is_drag_successful())
    elif what == NOTIFICATION_WM_WINDOW_FOCUS_OUT:
        cancel_drag()
