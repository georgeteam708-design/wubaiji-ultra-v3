extends CanvasLayer
## Planet labels live in the same logical coordinates as Camera3D.unproject_position().
## Keep the transparent parts of the chart available for ray picking and dragging.

signal focused(index: int)
signal accepted
signal import_requested
signal back

const Marks := preload("res://orbit/nav_marks.gd")
const NAME_HEIGHT := 38.0
const ACTION_WIDTH := 78.0
const ACTION_GAP := 5.0
const EDGE := Vector2(14, 14)
# Each unit vector aims from the globe to the closest corner or edge of its caption.
const ANCHORS := [
    Vector2.DOWN, Vector2.UP, Vector2.RIGHT, Vector2.LEFT,
    Vector2(0.6, 0.8), Vector2(-0.6, 0.8), Vector2(0.6, -0.8), Vector2(-0.6, -0.8)
]

var _worlds: Array
var _page := Control.new()
var _names := Control.new()
var _sight := Control.new()
var _target := -1
var _aim: Tween
var _tabs: Array[Button] = []
var _enter: Button
var _import: Button
var _return: Button
var _held: Button
var _released_inside := false
var _origin := -1
var _has_custom := false
var _index := -1
var _hovered := -1
var _moving := false
var _fade: Tween
var _reserved: Array[Rect2] = []
var _centers := PackedVector2Array()
var _radii := PackedFloat32Array()


func setup(worlds: Array, face: Font, origin: int, has_custom: bool) -> void:
    layer = 20
    _worlds = worlds
    _origin = origin
    _has_custom = has_custom
    _page.name = "OrbitNavigation"
    _page.accessibility_name = "星图"
    _page.mouse_filter = Control.MOUSE_FILTER_IGNORE
    _page.theme = Theme.new()
    if face:
        _page.theme.default_font = face
    add_child(_page)
    _page.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
    _page.draw.connect(Marks.brand.bind(_page, false))
    _header()
    _sight.mouse_filter = Control.MOUSE_FILTER_IGNORE
    _sight.modulate.a = 0.0
    _page.add_child(_sight)
    _sight.draw.connect(Marks.sight.bind(_sight))

    _names.mouse_filter = Control.MOUSE_FILTER_IGNORE
    _page.add_child(_names)
    _names.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
    _names.visible = false
    for i in worlds.size():
        var tab := _button(_names, "World%d" % (i + 1), str(worlds[i].name), 19)
        _bind_action(tab, _activate.bind(i))
        _tabs.append(tab)
    _enter = _button(_names, "Enter", "", 17)
    _enter.size = Vector2(ACTION_WIDTH, NAME_HEIGHT)
    _enter.draw.connect(Marks.advance.bind(_enter))
    _enter.add_theme_constant_override("outline_size", 0)
    _bind_action(_enter, accepted.emit)
    _tint(_enter, Marks.INK)
    _action_style("normal", Marks.ORANGE)
    _action_style("hover", Marks.ORANGE.lightened(0.25))
    _action_style("pressed", Marks.ORANGE.darkened(0.1))
    select(origin)


func _activate(index: int) -> void:
    if index == _index:
        accepted.emit()
    else:
        focused.emit(index)


func _header() -> void:
    # This action stays still and available even during a flyby or asset load.
    _import = _header_action("ImportMap", "重新导入" if _has_custom else "导入地图", -247, -119)
    _import.draw.connect(Marks.import_map.bind(_import))
    _bind_action(_import, import_requested.emit)
    _return = _header_action("Back", "返回", -108, -18)
    _return.draw.connect(Marks.arrow.bind(_return))
    _bind_action(_return, back.emit)


func _bind_action(item: Button, action: Callable) -> void:
    item.button_down.connect(_hold.bind(item))
    item.gui_input.connect(_button_input.bind(item))
    item.pressed.connect(_dispatch.bind(item, action))
    item.button_up.connect(cancel_press)


func _hold(item: Button) -> void:
    _held = item
    _released_inside = false


func has_press() -> bool:
    return _held != null and _held.button_pressed


func cancel_press() -> void:
    _held = null
    _released_inside = false


func _button_input(event: InputEvent, item: Button) -> void:
    if item != _held or not event.is_released():
        return
    if event is InputEventScreenTouch or (event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT):
        _released_inside = Rect2(Vector2.ZERO, item.size).has_point(event.position)


func _dispatch(item: Button, action: Callable) -> void:
    # A focus drop can synthesize a native release without a GUI input event.
    # Direct accessibility activation has no pointer press to validate.
    if not item.button_pressed or (item == _held and _released_inside):
        action.call()


func _header_action(id: String, text: String, left: float, right: float) -> Button:
    var item := _button(_page, id, text, 18)
    item.anchor_left = 1.0
    item.anchor_right = 1.0
    item.offset_left = left
    item.offset_right = right
    item.offset_top = 16
    item.offset_bottom = 56
    item.add_theme_color_override("font_hover_color", Marks.ORANGE)
    item.add_theme_color_override("font_pressed_color", Marks.ORANGE.darkened(0.15))
    return item


func _button(parent: Control, id: String, text: String, pixels: int) -> Button:
    var item := Button.new()
    item.name = id
    item.text = text
    item.focus_mode = Control.FOCUS_NONE
    item.mouse_default_cursor_shape = Control.CURSOR_POINTING_HAND
    item.add_theme_font_size_override("font_size", pixels)
    item.add_theme_constant_override("outline_size", 4)
    item.add_theme_color_override("font_outline_color", Color(0.03, 0.025, 0.02, 0.48))
    var empty := StyleBoxEmpty.new()
    if id in ["Back", "ImportMap"]:
        empty.content_margin_left = 28
    for state in ["normal", "hover", "pressed"]:
        item.add_theme_stylebox_override(state, empty)
    _tint(item, Marks.IVORY)
    parent.add_child(item)
    return item


func _tint(item: Button, color: Color) -> void:
    for state in ["font_color", "font_hover_color", "font_pressed_color"]:
        item.add_theme_color_override(state, color)


func _action_style(state: String, color: Color) -> void:
    var box := StyleBoxFlat.new()
    box.bg_color = color
    box.content_margin_right = 15
    box.set_corner_radius_all(3)
    _enter.add_theme_stylebox_override(state, box)


func select(index: int) -> void:
    if index == _index or index < 0 or index >= _tabs.size():
        return
    _index = index
    for i in _tabs.size():
        var tab := _tabs[i]
        var pixels := 23 if i == index else 19
        tab.add_theme_font_size_override("font_size", pixels)
        var width := tab.get_theme_font("font").get_string_size(tab.text, HORIZONTAL_ALIGNMENT_LEFT, -1, pixels).x
        tab.size = Vector2(ceilf(width) + 14, NAME_HEIGHT)
    var custom := str(_worlds[index].key).is_empty()
    # First import already has a permanent caption in the header.
    var first_import := custom and not _has_custom
    _enter.text = "" if first_import else ("继续" if custom or index == _origin else "进入")
    _enter.accessibility_name = _import.text if first_import else _enter.text
    _enter.accessibility_description = _tabs[index].text
    _enter.size.x = 44.0 if first_import else ACTION_WIDTH


func project(centers: PackedVector2Array, radii: PackedFloat32Array, hovered: int, moving: bool) -> void:
    var count := _tabs.size()
    if _index < 0 or centers.size() != count or radii.size() != count:
        return
    _names.visible = true
    if moving != _moving:
        _moving = moving
        if _fade:
            _fade.kill()
        _fade = create_tween()
        _fade.tween_property(_names, "modulate:a", 0.24 if moving else 1.0, 0.14)
    _highlight(hovered)
    _centers = centers
    _radii = radii
    _track(-1 if moving else hovered)
    _reserved.clear()
    _reserved.append(Rect2(15, 10, 62, 54))
    _reserved.append(_import.get_rect())
    _reserved.append(_return.get_rect())
    # Reserve the current world's name and its action as a single unit first.
    for step in count:
        var i := (_index + step) % count
        var item := _tabs[i]
        var extent := item.size
        if i == _index:
            extent.x += _enter.size.x + ACTION_GAP
        var bounds := _locate(i, extent)
        _reserved.append(bounds)
        item.position = bounds.position
        if i == _index:
            _enter.position = bounds.position + Vector2(item.size.x + ACTION_GAP, 0)


func _track(index: int) -> void:
    # Only a ray hit on the actual mesh bounds gets the four corner strokes.
    # Moving from the body onto its name keeps the text tint but loses the sight.
    if index < 0 or index >= _centers.size():
        index = -1
    if _target != index:
        _target = index
        if _aim:
            _aim.kill()
        _aim = create_tween().set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_OUT)
        if index < 0:
            _aim.tween_property(_sight, "modulate:a", 0.0, 0.09)
        else:
            _aim.tween_property(_sight, "modulate:a", 1.0, 0.13).from(0.0)
    if index >= 0:
        var half := roundf(_radii[index] * 0.79 + 6.0)
        _sight.position = (_centers[index] - Vector2.ONE * half).round()
        _sight.size = Vector2.ONE * (2.0 * half)


func _highlight(hovered: int) -> void:
    for i in _tabs.size():
        if _tabs[i].is_hovered():
            hovered = i
            break
    if hovered == _hovered:
        return
    if _hovered >= 0:
        _tint(_tabs[_hovered], Marks.IVORY)
    _hovered = hovered if hovered >= 0 and hovered < _tabs.size() else -1
    if _hovered >= 0:
        _tint(_tabs[_hovered], Marks.ORANGE)


func _locate(i: int, extent: Vector2) -> Rect2:
    var center := _centers[i]
    var space := maxf(_radii[i], 0.0) + 7.0
    var upper := (_page.size - extent - EDGE).max(EDGE)
    var best := Rect2()
    var lowest := INF
    for ray: Vector2 in ANCHORS:
        var offset := ray * space + (ray.sign() - Vector2.ONE) * extent * 0.5
        var point := (center + offset).clamp(EDGE, upper).round()
        var box := Rect2(point, extent)
        var cost := _overlap(box)
        if cost <= 0.0:
            return box
        if cost < lowest:
            lowest = cost
            best = box
    return best


func _overlap(box: Rect2) -> float:
    var cost := 0.0
    for other in _reserved:
        if other.grow(5.0).intersects(box):
            cost += 1000.0
    for i in _centers.size():
        var p := _centers[i]
        var nearest := p.clamp(box.position, box.end)
        var r := _radii[i] + 4.0
        if p.distance_squared_to(nearest) < r * r:
            cost += r - p.distance_to(nearest)
    return cost
