extends Control
## CanvasLayer overlay. The stage owns shortcuts and the authoritative build state.
signal picked(key: String)
signal action(command: String)
signal adjusted(code: Key, reverse: bool)
signal page_changed(keys: Array)

const TOOLS := ["edit", "undo", "redo", "grid", "snap", "save", "close"]
const LABELS := ["编辑", "撤销", "重做", "网格", "吸附", "保存", "退出"]
const GROUPS := {
    "common": "常用", "terrain": "地貌", "jet": "喷头", "light": "灯光",
    "laser": "激光", "projector": "投影", "utility": "配套",
}
const SLOTS := 9
const HUD := 62.0
const Navigation := preload("res://hud/navigation_layout.gd")
const MIN_NAV_WIDTH := Navigation.INSET + 680.0 + Navigation.EDGE
const Storage := preload("res://sandbox/storage.gd")
const INK := Color("30241f")
const PAPER := Color("f6eadcf7")
const ORANGE := Color("ff671a")
const RULE := Color("755c4c80")

class Shelf extends Control:
    var cut := 0.0
    var rail := 0.0
    var gutter := 0.0

    func _has_point(point: Vector2) -> bool:
        if point.y >= rail and (point.x < gutter or point.x > size.x - gutter):
            return false
        var diagonal := point.x + point.y
        return (Rect2(Vector2.ZERO, size).has_point(point)
                and diagonal >= cut and diagonal <= size.x + size.y - cut)

var _face: Font
var _items: Array[Dictionary] = []
var _dock := Shelf.new()
var _buttons: Array[Button] = []
var _tabs: Array[Button] = []
var _arrows: Array[Button] = []
var _groups: Dictionary[String, Array] = {}
var _indices: Dictionary[String, int] = {}
var _page: Array[int] = []
var _group := "common"
var _offset := 0
var _scroll := 0.0
var _capacity := SLOTS
var _blank := StyleBoxEmpty.new()
var _thumbnails: Dictionary[String, Texture2D] = {}
var _published: Array = []
var _key := ""
var _count := 0
var _yaw := 0.0
var _size := 1.0
var _snap := false
var _grid := false
var _undo := false
var _redo := false
var _compact := false
var _rail := 0.0
var _tools_x := 0.0
var _collapsed := false
var _inset := 0.0
var _device := false
var _lift := 0.0
var _pick_tween: Tween


static func _compact_width(width: float) -> bool:
    return width < 692.0


static func navigation_area(view: Vector2) -> Rect2:
    var camera: Rect2 = Navigation.regions(view).Area
    return Rect2(Navigation.INSET, 0, maxf(0, camera.position.x - Navigation.INSET), view.y)


static func _item_height(height: float) -> float:
    return 32.0 if height < 390.0 else 80.0


## Full shelf including its bottom inset. Shared with the layout panel and overlays.
static func bottom_reserve(screen: Vector2) -> float:
    var rails := 59.0 if _compact_width(screen.x) else 32.0
    return rails + _item_height(screen.y) + 4.0 + (6.0 if screen.y < 600 else 10.0)


func _init() -> void:
    mouse_filter = MOUSE_FILTER_IGNORE
    set_anchors_and_offsets_preset(PRESET_FULL_RECT)
    _dock.name = "BuildShelf"
    _dock.mouse_filter = MOUSE_FILTER_STOP
    _dock.mouse_force_pass_scroll_events = false
    _dock.focus_mode = FOCUS_NONE
    _dock.gui_input.connect(_wheel)
    add_child(_dock)
    resized.connect(_layout)


func setup(face: Font, entries: Array[Dictionary]) -> void:
    _face = face if face else ThemeDB.fallback_font
    _items = entries.duplicate()
    for b in _dock.get_children():
        _dock.remove_child(b)
        b.queue_free()
    _buttons.clear()
    _tabs.clear()
    _arrows.clear()
    _indices.clear()
    _groups.clear()
    _page.clear()
    _published.clear()
    reset_thumbnails()
    _group = "common"
    _scroll = 0.0
    _collapsed = false
    _device = false
    _lift = 0.0
    if _pick_tween:
        _pick_tween.kill()
    _offset = 0
    _groups[_group] = []
    var nozzle := "jet_oase" if _items.any(func(entry): return entry.key=="jet_oase") else "jet"
    # Keep catalog indices and the trailing tools stable while navigating the library.
    for i in _items.size() + TOOLS.size():
        var j := i - _items.size()
        if j < 0:
            var item := _items[i]
            var id := str(item.key)
            _indices[id] = i
            if _items.size() <= SLOTS or item.kind == "terrain" or id in [nozzle, "laser", "projector"]:
                _groups["common"].append(i)
            var category := _category(item)
            if not _groups.has(category):
                _groups[category] = []
            _groups[category].append(i)
            _buttons.append(_button(id, item.title, picked.emit.bind(id)))
            _buttons.back().hide()
        else:
            var tool := _button(TOOLS[j], LABELS[j], action.emit.bind(TOOLS[j]))
            if TOOLS[j] == "snap":
                tool.tooltip_text = "设备 0.5 m · 地形六角格"
                tool.toggle_mode = true
                tool.set_pressed_no_signal(_snap)
            _buttons.append(tool)
    if _groups["common"].is_empty():
        _groups["common"] = range(mini(SLOTS, _items.size()))
    if _items.size() > SLOTS:
        for id: String in GROUPS:
            if _groups.has(id):
                _tabs.append(_button("tab_" + id, GROUPS[id], _browse.bind(id)))
        _arrows.append(_button("previous", "上一页", _turn.bind(-1)))
        _arrows.append(_button("next", "下一页", _turn.bind(1)))
    _reveal(_key)
    _history()
    _layout()


func _button(id: String, title: String, callback: Callable) -> Button:
    var b := Button.new()
    b.name = id
    b.accessibility_name = title
    b.focus_mode = FOCUS_NONE
    b.mouse_filter = MOUSE_FILTER_STOP
    b.mouse_force_pass_scroll_events = false
    b.mouse_default_cursor_shape = CURSOR_POINTING_HAND
    for state in ["normal", "hover", "pressed", "disabled", "focus", "hover_pressed"]:
        b.add_theme_stylebox_override(state, _blank)
    b.pressed.connect(callback)
    b.mouse_entered.connect(queue_redraw)
    b.mouse_exited.connect(queue_redraw)
    b.button_down.connect(queue_redraw)
    b.button_up.connect(queue_redraw)
    b.gui_input.connect(_wheel)
    _dock.add_child(b)
    return b


func _category(item: Dictionary) -> String:
    if item.kind == "terrain":
        return "terrain"
    var category := str(item.get("category", ""))
    if category in GROUPS and category != "common":
        return category
    return "jet" if str(item.key).begins_with("jet") else "utility"


func key_at(index: int) -> String:
    if index < 0 or index >= _page.size():
        return ""
    return str(_items[_page[index]].key)


func visible_keys() -> Array:
    if _collapsed:
        return []
    var keys := []
    for i in _page:
        keys.append(_items[i].key)
    return keys


func set_thumbnail(key: String, texture: Texture2D) -> void:
    if not _indices.has(key):
        return
    if texture:
        _thumbnails[key] = texture
    else:
        _thumbnails.erase(key)
    if _indices[key] in _page:
        queue_redraw()


func reset_thumbnails() -> void:
    _thumbnails.clear()
    queue_redraw()


func _browse(category: String) -> void:
    _collapsed = false
    _group = category
    _offset = 0
    _layout()


func browse_relative(direction: int) -> void:
    var categories := _groups.keys()
    var ordered: Array[String] = []
    for id: String in GROUPS:
        if id in categories:
            ordered.append(id)
    if not _tabs.is_empty():
        _browse(ordered[posmod(ordered.find(_group) + direction, ordered.size())])


func _wheel(event: InputEvent) -> void:
    if not event is InputEventMouseButton or not event.pressed:
        return
    if event.button_index not in [MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN]:
        return
    accept_event()
    var step := 1 if event.button_index == MOUSE_BUTTON_WHEEL_DOWN else -1
    if _scroll * step < 0:
        _scroll = 0.0
    _scroll += step * (event.factor if event.factor > 0.0 else 1.0)
    if absf(_scroll) < 0.999:
        return
    _scroll = 0.0
    if not event.shift_pressed and not _collapsed and _groups[_group].size() > _capacity:
        _turn(step)
    else:
        browse_relative(step)


func _turn(direction: int) -> void:
    var pages := ceili(float(_groups[_group].size()) / _capacity)
    _offset = posmod(_offset + direction * _capacity, pages * _capacity)
    _layout()


func _reveal(key: String) -> void:
    # A history or pose update must not pull the user back to their last selection.
    if not _indices.has(key):
        return
    var index := _indices[key]
    if index in _page:
        return
    if index not in _groups[_group]:
        _group = "common" if index in _groups["common"] else _category(_items[index])
    _offset = _groups[_group].find(index)


@warning_ignore("shadowed_variable_base_class")
func sync(key: String, count: int, yaw: float, size: float, snap: bool, can_undo: bool,
        can_redo: bool, grid := false) -> void:
    if (_key == key and _count == count and _yaw == yaw and _size == size
            and _snap == snap and _undo == can_undo and _redo == can_redo and _grid == grid):
        return
    var changed := key != _key
    _key = key
    _count = count
    _yaw = yaw
    _size = size
    _snap = snap
    if not _buttons.is_empty():
        _buttons[_items.size() + TOOLS.find("snap")].set_pressed_no_signal(_snap)
    _grid = grid
    _undo = can_undo
    _redo = can_redo
    _history()
    if changed:
        _collapsed = key == "@edit" and not _tabs.is_empty()
        _device = _indices.has(key) and _items[_indices[key]].kind == "device"
        _reveal(key)
        _layout()
        if _pick_tween:
            _pick_tween.kill()
        _lift = 0.0
        if is_visible_in_tree() and _indices.has(key):
            _pick_tween = create_tween().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
            _pick_tween.tween_method(_lift_item, 0.0, 3.0, 0.16)
    else:
        queue_redraw()


func _lift_item(height: float) -> void:
    _lift = height
    queue_redraw()


func _history() -> void:
    if _buttons.is_empty():
        return
    for command in ["undo", "redo"]:
        var b := _buttons[_items.size() + TOOLS.find(command)]
        b.disabled = not (_undo if command == "undo" else _redo)
        b.mouse_default_cursor_shape = CURSOR_ARROW if b.disabled else CURSOR_POINTING_HAND


func _layout() -> void:
    if _items.is_empty():
        _dock.size = Vector2.ZERO
        _dock.hide()
        queue_redraw()
        return
    _dock.show()
    var width := size.x if size.x > 0 else 1600.0
    var w := clampf(width - (32 if width > 800 else 12), 1, 1272)
    var x := roundf((width - w) * 0.5)
    if x < Navigation.INSET and width >= MIN_NAV_WIDTH:
        x = Navigation.INSET
        w = minf(w, width - x - Navigation.EDGE)
    _compact = _compact_width(width)
    _rail = 30 if _compact else 32
    var item_height := _item_height(size.y)
    var h: float = _rail + (29 if _compact else 0) + (2.0 if _collapsed else item_height + 4.0)
    var cut := 7.0 if _compact else 12.0
    _dock.cut = cut
    _dock.size = Vector2(w, h)
    _dock.position = Vector2(x, size.y - h - (6 if size.y < 600 else 10))
    var capacity := clampi(floori((w - 34) / 72), 3, 17) if not _tabs.is_empty() else SLOTS
    _refresh_page(capacity)
    var tools_width := w - 20 if _compact else clampf(w * 0.392, 306, 495)
    _tools_x = 10 if _compact else w - 8 - tools_width
    var step := tools_width / TOOLS.size()
    for i in TOOLS.size():
        var y: float = h - 29.0 if _compact else 1.0
        _place(_buttons[_items.size() + i], _tools_x + i * step, step, y, 27 if _compact else _rail - 2)
    var paging := not _collapsed and _groups[_group].size() > _capacity
    var arrow := 25.0 if paging else 0.0
    var padding := maxf(cut + 1, arrow + 5)
    var slot := minf(108, (w - 2 * padding) / _page.size())
    _inset = (w - slot * _page.size()) * 0.5
    _dock.rail = _rail
    var side := 12 if _device else 136
    _dock.gutter = floorf(_inset - side) if not paging and not _compact and not _collapsed \
        and _inset > side + 19 and not _tabs.is_empty() else 0.0
    for i in _page.size():
        _place(_buttons[_page[i]], _inset + slot * i, slot, _rail + 1, item_height)
    if not _tabs.is_empty():
        var end := w - 5 if _compact else _tools_x - 8
        var span := (end - cut) / _tabs.size()
        for i in _tabs.size():
            _place(_tabs[i], cut + span * i, span, 1, _rail - 1)
        for i in _arrows.size():
            _arrows[i].visible = paging
            if paging:
                _place(_arrows[i], 3 if i == 0 else w - 3 - arrow, arrow, _rail + 3, item_height - 5)
    queue_redraw()
    var keys := visible_keys()
    if keys != _published:
        _published = keys
        page_changed.emit(keys.duplicate())


func _refresh_page(capacity: int) -> void:
    # Spread the last few entries across the pages instead of isolating a single card.
    var members := _groups[_group]
    if members.size() > capacity:
        var pages := ceili(float(members.size()) / capacity)
        capacity = ceili(float(members.size()) / pages)
    if capacity != _capacity:
        var selected := int(_indices.get(_key, -1))
        if selected in _page and selected in members:
            _offset = _groups[_group].find(selected)
        _capacity = capacity
    _offset -= _offset % capacity
    var previous := _page
    _page = []
    for i in range(_offset, mini(_offset + _capacity, members.size())):
        _page.append(members[i])
        _buttons[members[i]].visible = not _collapsed
    for i in previous:
        if i not in _page:
            _buttons[i].hide()


# Round absolute edges together to avoid gaps accumulating across the row.
func _place(b: Button, x: float, step: float, y: float, height: float) -> void:
    b.position = Vector2(roundf(x), y)
    b.size = Vector2(maxf(1, roundf(x + step) - roundf(x) - 2), height)


func _label(words: String, x: float, baseline: float, width: float, px: int, color: Color) -> void:
    if width <= 0:
        return
    while px > 10 and _face.get_string_size(words, HORIZONTAL_ALIGNMENT_LEFT, -1, px).x > width:
        px -= 1
    draw_string(_face, Vector2(x, baseline), words, HORIZONTAL_ALIGNMENT_CENTER, width, px, color)


func _plate(box: Rect2, cut: float, tint: Color) -> void:
    var a := box.position
    var z := box.end
    var p := PackedVector2Array([
        a + Vector2(cut, 0), Vector2(z.x - 4, a.y), Vector2(z.x, a.y + 4),
        z - Vector2(0, cut), z - Vector2(cut, 0), Vector2(a.x + 4, z.y),
        Vector2(a.x, z.y - 4), a + Vector2(0, cut), a + Vector2(cut, 0)])
    if tint == PAPER:
        var highlight := Color("fff7ecf6")
        var shade := Color("ead6c5f6")
        draw_polygon(p.slice(0, 8), PackedColorArray([
            shade, shade, highlight, tint, tint, tint, tint, highlight]))
    else:
        draw_colored_polygon(p.slice(0, 8), tint)
    draw_polyline(p, tint, 1, true)


func _brand_mark(p: Vector2, height: float) -> void:
    var lean := Vector2(height * 0.61, -height)
    var thickness := Vector2(height * 0.32, 0)
    for i in 3:
        var a := p + Vector2(i * height * 0.54, 0)
        draw_colored_polygon([a, a + lean, a + lean + thickness, a + thickness], ORANGE)
        draw_line(a, a + lean, ORANGE, 1, true)


func _draw() -> void:
    if _items.is_empty() or _dock.size.x < 1:
        return
    var panel := _dock.get_rect()
    var o := panel.position
    var edge := Color("fff9ed")
    var surface := Rect2(o + Vector2(2 + _dock.gutter, _rail),
        panel.size - Vector2(4 + _dock.gutter * 2, _rail + 3))
    if _dock.gutter:
        panel.size.y = _rail + 1
    _plate(Rect2(o + Vector2(0, 2), panel.size), _dock.cut, Color("26190950"))
    _plate(panel, _dock.cut, edge)
    _plate(panel.grow(-1.5), _dock.cut - 1, Color("deccba"))
    if not _collapsed:
        if _dock.gutter:
            _plate(surface.grow(1.0), 7, edge)
        _plate(surface, 6, PAPER)
    if _compact:
        var y := panel.end.y - 30
        draw_line(Vector2(o.x + 10, y), Vector2(panel.end.x - 16, y), RULE)
    if _tabs.is_empty():
        _brand_mark(o + Vector2(26, _rail * 0.73), _rail * 0.45)
        if not _device:
            _label("%d / %d 件" % [_count, Storage.LIMIT], o.x + 80, o.y + _rail * 0.67, 126, 16, INK)
    else:
        _draw_tabs(o)
    if not _collapsed:
        for slot in _page.size():
            _draw_item(slot, o)
        if not _device and _inset >= 132 and not _arrows.is_empty() and not _arrows[0].visible \
                and _item_height(size.y) >= 60:
            _draw_status(o)
    for i in TOOLS.size():
        _draw_tool(i, o)


func _draw_status(origin: Vector2) -> void:
    var left := origin.x + 8 + _dock.gutter
    var span := 122.0
    var right := origin.x + _dock.size.x - span - 8 - _dock.gutter
    var y := origin.y + _rail
    var off_page := _indices.has(_key) and _indices[_key] not in _page
    if off_page:
        _label(_items[_indices[_key]].title, left, y + 36, span, 15, INK)
    _label("%d / %d 件" % [_count, Storage.LIMIT], left, y + (58 if off_page else 44), span, 13, INK)
    if _indices.has(_key):
        _label("%.1f°  ×%.2f" % [_yaw, _size], right, y + 44, span, 13, INK)


func _draw_tabs(origin: Vector2) -> void:
    var symbols := {"terrain":"house", "jet":"jet", "light":"light_rgbw",
        "laser":"laser", "projector":"wall", "utility":"truss"}
    for i in _tabs.size():
        var b := _tabs[i]
        var id := str(b.name).trim_prefix("tab_")
        var current := id == _group and not _collapsed
        var active := b.is_hovered() or current
        var w := b.size.x
        var x := origin.x + b.position.x
        var y := origin.y + _rail
        var tint := Color("c74805") if active else INK
        if active:
            var skew := minf(8, w * 0.12)
            var top := origin.y + 2
            var p := PackedVector2Array([Vector2(x-skew, y-1), Vector2(x+skew, top),
                Vector2(x+w-skew, top), Vector2(x+w+skew, y-1)])
            draw_polygon(p, PackedColorArray([PAPER, Color("ffd2ab"), Color("ffd2ab"), PAPER]))
            draw_polyline(p, Color("fff9ed"), 1.4, true)
            draw_rect(Rect2(x + w * 0.18, y - 3, w * 0.64, 2), ORANGE if current else RULE)
        elif i > 0 and _tabs[i-1].name != "tab_" + _group:
            draw_line(Vector2(x, y-11), Vector2(x, origin.y+11), RULE)
        var icon := w >= 64
        var pt := 14 if w >= 80 else 13
        var label_x := x
        var area := w
        if icon:
            var centre := Vector2(x + w * 0.5 - 17, y - _rail * 0.5)
            if id == "common":
                _brand_mark(centre + Vector2(-12, 5), 11)
            else:
                draw_set_transform(centre, 0, Vector2.ONE * 0.61)
                _symbol(symbols[id], tint, tint)
                draw_set_transform(Vector2.ZERO)
            label_x += 24
            area -= 24
        _label(b.accessibility_name, label_x, y - _rail * 0.5 + pt * 0.36, area, pt, tint)
    if _arrows[0].visible:
        _draw_arrows(origin)


func _draw_arrows(origin: Vector2) -> void:
    for i in _arrows.size():
        var button := _arrows[i]
        var p := origin + button.get_rect().get_center()
        var delta := 5 if i == 0 else -5
        var tint := ORANGE if button.is_hovered() else INK
        _stroke([p + Vector2(delta,-9), p - Vector2(delta,0), p + Vector2(delta,9)], tint)
    var next := _arrows[1].get_rect()
    if next.size.y >= 50:
        var pages := ceili(float(_groups[_group].size()) / _capacity)
        var current := 1 + floori(float(_offset) / _capacity)
        _label("%d/%d" % [current, pages], origin.x + next.position.x,
            origin.y + next.end.y - 5, next.size.x, 11, INK)


func _diamond(p: Vector2, d: float, color: Color) -> void:
    draw_colored_polygon([p + Vector2.LEFT*d, p + Vector2.UP*d, p + Vector2.RIGHT*d, p + Vector2.DOWN*d], color)


func _draw_tool(i: int, origin: Vector2) -> void:
    var b := _buttons[_items.size() + i]
    var box := Rect2(origin + b.position, b.size)
    var active: bool = (TOOLS[i] == "edit" and _key == "@edit") or (TOOLS[i] == "snap" and _snap) \
        or (TOOLS[i] == "grid" and _grid)
    var tint := INK
    if b.disabled:
        tint = Color("978575")
    elif active or b.is_hovered():
        tint = Color("aa4008")
        _plate(box.grow(-3), 6, Color("ffd7ac") if b.is_pressed() else Color("fff1db"))
        if active:
            draw_rect(Rect2(box.get_center().x - 11, box.end.y - 5, 22, 3), ORANGE)
    var area := box.size.x
    var x := box.position.x
    if area >= 69:
        draw_set_transform(box.get_center() - Vector2(16,0), 0, Vector2.ONE * 0.59)
        _symbol(TOOLS[i], tint, tint)
        draw_set_transform(Vector2.ZERO)
        x += 21
        area -= 21
    _label(LABELS[i], x, box.get_center().y + 5, area, 13, tint)


func _draw_item(slot: int, origin: Vector2) -> void:
    var i := _page[slot]
    var b := _buttons[i]
    var box := Rect2(origin + b.position, b.size)
    var id := str(_items[i].key)
    var chosen := id == _key
    var w := box.size.x
    var short := box.size.y < 50
    if slot > 0:
        var x := box.position.x - 1
        draw_line(Vector2(x, box.position.y + box.size.y * 0.21), Vector2(x, box.end.y - (7 if short else 27)), RULE)
    if chosen or b.is_hovered():
        draw_rect(box.grow(-3), Color(ORANGE, 0.17 if b.is_pressed() else (0.12 if chosen else 0.07)))
        var length := minf(74, w * 0.79)
        var accent := Rect2(box.get_center().x - length * 0.5, box.end.y - 3, length, 2)
        draw_rect(accent, ORANGE if chosen else Color("ce8b59"))
    var label := str(_items[i].title)
    if w < 46 and id in ["jet", "jet_line", "jet_ring"]:
        label = label.left(2)
    var pt := 13 if _compact else 14
    _label(label, box.position.x, box.end.y - (11 if short else 7), w, pt, INK)
    if short:
        return
    var frame := box.grow_individual(-5, -4, -5, -pt - 10)
    if chosen:
        frame.position.y -= _lift
    var texture := _thumbnails.get(id) as Texture2D
    if texture and texture.get_width() > 0 and texture.get_height() > 0:
        draw_texture_rect(texture, _fit_thumbnail(frame, texture.get_size()), false)
    else:
        var factor := minf(w / 40, minf(frame.size.y / 32, 1.58))
        draw_set_transform(frame.get_center(), 0, Vector2.ONE * factor)
        _symbol(id, INK, Color("a45b2a"))
        draw_set_transform(Vector2.ZERO)


func _fit_thumbnail(frame: Rect2, natural: Vector2) -> Rect2:
    var extent := natural * minf(frame.size.x / natural.x, frame.size.y / natural.y)
    return Rect2(frame.get_center() - extent * 0.5, extent)


func _stroke(points: PackedVector2Array, tint: Color) -> void:
    draw_polyline(points, tint, 1.9, true)


func _symbol(id: String, c: Color, accent: Color) -> void:
    match id:
        "land":
            _stroke([Vector2(-15,0), Vector2(0,-8), Vector2(15,0), Vector2(0,8), Vector2(-15,0)], c)
            _stroke([Vector2(-15,4), Vector2(0,12), Vector2(15,4)], accent)
            _stroke([Vector2(-6,0), Vector2(-2,-3), Vector2(3,0), Vector2(6,-2)], accent)
        "water":
            for y in [-6, 0, 6]:
                var wave := PackedVector2Array()
                for x in range(-14, 15):
                    wave.append(Vector2(x, y + sin(x * 0.41) * 1.8))
                _stroke(wave, c if y != 6 else accent)
        "bridge":
            _stroke([Vector2(-15,8),Vector2(-15,-4),Vector2(15,-4),Vector2(15,8)], c)
            draw_arc(Vector2(0,9), 10, PI, TAU, 22, c, 2, true)
            for x in [-15,-5,5,15]:
                draw_line(Vector2(x,-8),Vector2(x,-4),accent,2)
        "house":
            _stroke([Vector2(-15,0),Vector2(0,-11),Vector2(15,0)], accent)
            _stroke([Vector2(-10,-2),Vector2(-10,9),Vector2(10,9),Vector2(10,-2)], c)
            draw_rect(Rect2(-3,1,6,8), c)
        "tower":
            _stroke([Vector2(-10,-5),Vector2(0,-13),Vector2(10,-5),Vector2(-10,-5)], c)
            _stroke([Vector2(-7,-5),Vector2(-7,11),Vector2(7,11),Vector2(7,-5)], c)
            draw_circle(Vector2(0,1),3.7,accent,false,1.5,true)
            _stroke([Vector2(0,-1),Vector2(0,1),Vector2(2,2)], c)
            draw_line(Vector2(-11,11),Vector2(11,11),c,2)
        "tree":
            for y in [-11,-3]:
                _stroke([Vector2(-10,y+10),Vector2(0,y),Vector2(10,y+10),Vector2(-10,y+10)], c)
            draw_line(Vector2(0,7),Vector2(0,12),accent,3)
        "edit":
            _stroke([Vector2(-9,-12),Vector2(10,-1),Vector2(3,1),Vector2(9,10),
                Vector2(4,13),Vector2(-2,4),Vector2(-7,10),Vector2(-9,-12)], c)
        "undo", "redo":
            var d := 1 if id == "undo" else -1
            _stroke([Vector2(-6*d,-10),Vector2(-13*d,-4),Vector2(-6*d,2)], c)
            _stroke([Vector2(-12*d,-4),Vector2(4*d,-4),Vector2(11*d,2),Vector2(11*d,9)], c)
        "grid":
            draw_rect(Rect2(-11,-11,22,22),c,false,1.7)
            for p in [-4,4]:
                draw_line(Vector2(-11,p),Vector2(11,p),c,1.4)
                draw_line(Vector2(p,-11),Vector2(p,11),c,1.4)
        "snap":
            for p in [-5,5]:
                draw_line(Vector2(-12,p),Vector2(12,p),c,2)
                draw_line(Vector2(p,-12),Vector2(p,12),c,2)
            draw_circle(Vector2(5,-5),4,c)
        "save":
            draw_rect(Rect2(-10,-10,20,20),c,false,2)
            draw_rect(Rect2(-5,-9,10,6),c)
            draw_rect(Rect2(-6,2,12,8),c,false,2)
        "close":
            _stroke([Vector2(0,-10),Vector2(-11,-10),Vector2(-11,10),Vector2(0,10)], c)
            _stroke([Vector2(6,-6),Vector2(13,0),Vector2(6,6)], c)
            draw_line(Vector2(-4,0),Vector2(12,0),c,2)
        _:
            if id.begins_with("jet"):
                _jet(id, c, accent)
            else:
                _equipment(id, c, accent)


func _equipment(id: String, c: Color, accent: Color) -> void:
    match id:
        "light_rgbw":
            draw_circle(Vector2(0, -2), 9, c, false, 1.8, true)
            for x in [-3, 3]:
                for y in [-5, 1]:
                    draw_circle(Vector2(x, y), 2, accent, true, -1, true)
            _stroke([Vector2(-13,-3), Vector2(-13,4), Vector2(-6,10), Vector2(6,10),
                Vector2(13,4), Vector2(13,-3)], c)
        "light_winch":
            draw_rect(Rect2(-12, -12, 24, 5), c, false, 1.8)
            for x in [-9, 9]:
                draw_line(Vector2(x, -6), Vector2(x, 6), c, 1.5)
            draw_rect(Rect2(-14, 6, 28, 4), accent)
        "laser":
            draw_rect(Rect2(-13, 1, 13, 10), c, false, 1.8)
            draw_circle(Vector2(-4, 5), 2, c)
            for angle in [-1.45, -1.03, -0.61, -0.19]:
                var axis := Vector2.from_angle(angle)
                draw_line(Vector2(-4, 5) + axis * 7, Vector2(-4, 5) + axis * 18, accent, 1.6, true)
        "projector":
            draw_rect(Rect2(-15, -9, 30, 17), c, false, 1.7)
            draw_circle(Vector2(6, -1), 5, accent, false, 2, true)
            for y in [-3, 1]:
                draw_line(Vector2(-11, y), Vector2(-3, y), c, 1.6)
            for x in [-10, 10]:
                draw_line(Vector2(x, 9), Vector2(x, 12), c, 3)
        "wall":
            draw_rect(Rect2(-15, -11, 30, 20), c, false, 2)
            for x in [-5, 5]:
                draw_line(Vector2(x, -10), Vector2(x, 8), accent, 1.5)
            draw_line(Vector2(-14,-1), Vector2(14,-1), accent, 1.5)
        "pump":
            draw_circle(Vector2(-3, 1), 9, c, false, 2, true)
            draw_circle(Vector2(-3, 1), 4, accent, false, 1.9, true)
            _stroke([Vector2(-3,-8), Vector2(12,-8), Vector2(12,-2), Vector2(6,-2)], c)
            draw_line(Vector2(13,-11), Vector2(13,1), c, 2)
            draw_line(Vector2(-12,11), Vector2(7,11), c, 2)
        _:
            draw_rect(Rect2(-15, -7, 30, 14), c, false, 1.8)
            _stroke([Vector2(-15,7), Vector2(-8,-7), Vector2(0,7), Vector2(8,-7), Vector2(15,7)], accent)


func _jet(id: String, c: Color, accent: Color) -> void:
    match id:
        "jet_line":
            draw_line(Vector2(-16,10),Vector2(16,10),c,2)
            for i in range(-2,3):
                var tip := Vector2(i*6, -11 + absf(i)*3)
                draw_line(Vector2(i*6,7),tip+Vector2(0,3),c,2)
                draw_circle(tip,1.3,accent,true,-1,true)
            return
        "jet_ring":
            var loop := PackedVector2Array()
            for i in 37:
                var p := Vector2(cos(i*TAU/36)*14, sin(i*TAU/36)*5+5)
                loop.append(p)
                if i < 36 and i % 3 == 0:
                    draw_line(p,p+Vector2(0,-8),c,1.4,true)
                    draw_circle(p+Vector2(0,-11),1.0,accent,true,-1,true)
            _stroke(loop,c)
            return
        "jet_swirl", "jet_reversible", "jet_vario_rig":
            for side in [-1, 1]:
                var curve := PackedVector2Array()
                for i in 21:
                    curve.append(Vector2(side * sin(i * 0.24) * (4 + i * 0.23), 6 - i * 0.9))
                _stroke(curve, c if side == 1 else accent)
            if id == "jet_reversible":
                draw_arc(Vector2.ZERO, 13, -2.7, -0.45, 16, c, 1.5, true)
        "jet_air", "jet_air_multi", "jet_air_rig":
            var rays := 1 if id == "jet_air" else 3
            for i in rays:
                var tip := Vector2((i - (rays - 1) * 0.5) * 10, -5)
                draw_line(Vector2(0, 7), tip, c, 2, true)
                _diamond(tip - Vector2(0, 5), 2.8, accent)
        "jet_fan", "jet_film", "jet_duckbill", "jet_phoenix":
            var span := 1.15 if id == "jet_phoenix" else 0.85
            var count := 2 if id in ["jet_film", "jet_duckbill"] else 5
            for i in count:
                var tip := Vector2.UP.rotated(lerpf(-span, span, float(i) / (count - 1))) * 17
                draw_line(Vector2(0, 6), Vector2(0, 6) + tip, c, 1.8, true)
            draw_arc(Vector2(0,6), 17, -PI/2 - span, -PI/2 + span, 18, accent, 1.7, true)
        "jet_axial", "jet_hollow":
            for side in [-1, 1]:
                var x: int = side * 4
                draw_line(Vector2(x,6), Vector2(x,-10), c, 2)
                if id == "jet_axial":
                    draw_line(Vector2(0,5), Vector2(side*11,-5), accent, 1.8, true)
            draw_arc(Vector2(0,-8), 4, PI, TAU, 12, accent, 1.8, true)
        _:
            draw_line(Vector2(0,6),Vector2(0,-12),accent,2)
            for d in [-1,1]:
                _stroke([Vector2(0,4),Vector2(5*d,-5),Vector2(10*d,-7),Vector2(15*d,-3)], c)
                if id == "jet_three_axis":
                    draw_circle(Vector2(d*8, 2), 2, accent)
    if id.ends_with("_rig") or id == "jet_duckbill":
        draw_line(Vector2(-13, 8), Vector2(13, 8), c, 2)
        for x in [-12, -4, 4, 12]:
            draw_circle(Vector2(x, 11), 1.7, accent, true, -1, true)
    else:
        draw_rect(Rect2(-7, 6, 14, 5), c)


func shortcut(event: InputEventKey, selected: bool, can_adjust: bool) -> bool:
    if not event.pressed or event.echo or event.alt_pressed:
        return false
    var code := event.keycode
    if event.is_command_or_control_pressed():
        match code:
            KEY_Z: action.emit("redo" if event.shift_pressed else "undo")
            KEY_Y: action.emit("redo")
            KEY_S: action.emit("save")
            KEY_D:
                if not selected:
                    return false
                action.emit("duplicate_fresh" if event.shift_pressed else "duplicate")
            _: return false
    elif code >= KEY_1 and code <= KEY_9:
        var key := key_at(code - KEY_1)
        if key.is_empty():
            return false
        picked.emit(key)
    elif code in [KEY_PAGEUP, KEY_PAGEDOWN]:
        browse_relative(1 if code == KEY_PAGEDOWN else -1)
    elif code in [KEY_R, KEY_BRACKETLEFT, KEY_BRACKETRIGHT] and can_adjust:
        adjusted.emit(code, event.shift_pressed)
    else:
        var commands := {KEY_ESCAPE:"close", KEY_V:"edit", KEY_G:"snap", KEY_F3:"grid", KEY_DELETE:"delete"}
        if not commands.has(code):
            return false
        action.emit(commands[code])
    return true
