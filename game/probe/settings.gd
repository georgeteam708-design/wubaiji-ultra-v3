extends Control
## One inspector for the currently selected 3D object. Input is in metres and
## diameter millimetres. Stage data and the edit protocol use radius metres.
const Style := preload("res://hud/style.gd")
var height := LineEdit.new()
var diameter := LineEdit.new()
var _reset := Button.new()
var _apply := Button.new()
var _send := Button.new()
var _row := {}
var _editable := false
var _app: Node
var _original := {}
var _updates := {}
var _reveal: Tween


func setup(app: Node) -> void:
    _app = app
    name = "ObjectProperties"
    mouse_filter = MOUSE_FILTER_STOP
    mouse_force_pass_scroll_events = false
    position = Vector2(0, 144)
    size = Vector2(340, 173)
    hide()
    _field(height, "Height", "喷高", 40)
    _field(diameter, "Diameter", "口径", 80)
    _button(_reset, "还原", 16, _revert)
    _button(_apply, "应用", 118, _commit)
    _button(_send, "送回工程", 220, _submit)


func _field(field: LineEdit, key: String, title: String, y: int) -> void:
    field.name = key
    field.accessibility_name = title
    field.position = Vector2(85, y)
    field.size = Vector2(190, 33)
    field.max_length = 24
    field.alignment = HORIZONTAL_ALIGNMENT_RIGHT
    field.select_all_on_focus = true
    field.text_submitted.connect(func(_value): _commit())
    field.text_changed.connect(func(_value): _sync())
    for state in ["normal", "focus"]:
        var paper := StyleBoxFlat.new()
        paper.bg_color = Style.IVORY
        paper.set_border_width_all(1)
        paper.content_margin_right = 10
        paper.border_color = Style.ORANGE if state == "focus" else Color(Style.INK, 0.22)
        field.add_theme_stylebox_override(state, paper)
    field.add_theme_color_override("font_color", Style.INK)
    field.add_theme_color_override("caret_color", Style.ORANGE)
    field.add_theme_color_override("selection_color", Color(Style.ORANGE, 0.35))
    add_child(field)


func _button(button: Button, title: String, x: int, action: Callable) -> void:
    button.text = title
    button.focus_mode = FOCUS_NONE
    button.mouse_default_cursor_shape = CURSOR_POINTING_HAND
    button.position = Vector2(x, 124)
    button.size = Vector2(100, 36)
    for state in ["normal", "hover", "pressed", "disabled"]:
        var paper := StyleBoxFlat.new()
        paper.bg_color = Color(Style.ORANGE, 0.26) if state in ["hover", "pressed"] else Color(Style.INK, 0.06)
        button.add_theme_stylebox_override(state, paper)
        button.add_theme_color_override("font_" + state + "_color", Style.INK)
    button.add_theme_color_override("font_color", Style.INK)
    button.add_theme_color_override("font_disabled_color", Color(Style.INK, 0.38))
    button.pressed.connect(action)
    add_child(button)


static func _finite_number(value: Variant) -> bool:
    return (value is float or value is int) and is_finite(value)


static func _editable_jet(row: Dictionary) -> bool:
    var item: Variant = row.get("source")
    if row.get("kind") != "jet" or not item is Dictionary:
        return false
    var id: Variant = item.get("id")
    return id is String and not id.strip_edges().is_empty() and id.length() <= 256 \
        and _finite_number(item.get("max_height_m")) and _finite_number(item.get("nozzle_radius_m"))


func present(row: Dictionary) -> void:
    _row = row
    _editable = _editable_jet(row)
    for control in [height, diameter, _reset, _apply, _send]:
        control.visible = _editable
    size.y = 173 if _editable else 80
    if _editable:
        _load_values()
    else:
        height.clear()
        diameter.clear()
        _sync()
    show()
    if _reveal: _reveal.kill()
    _reveal = create_tween().set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_OUT)
    _reveal.tween_property(self, "modulate:a", 1.0, 0.13).from(0.0)
    queue_redraw()


func dismiss() -> void:
    height.release_focus()
    diameter.release_focus()
    hide()


func _load_values() -> void:
    height.text = String.num(_row.source.max_height_m, 10)
    diameter.text = String.num(float(_row.source.nozzle_radius_m) * 2000.0, 10)
    _sync()


func _valid() -> bool:
    if not _editable or not height.text.is_valid_float() or not diameter.text.is_valid_float():
        return false
    # Keep the same 64-bit precision as the JSON transfer, even at the limits.
    var metres := height.text.to_float()
    var mm := diameter.text.to_float()
    return is_finite(metres) and metres >= 0 and metres <= 250 and is_finite(mm) and mm >= 0 and mm <= 1000


func _modified() -> bool:
    if not height.text.is_valid_float() or not diameter.text.is_valid_float(): return true
    return height.text.to_float() != String.num(_row.source.max_height_m, 10).to_float() or \
        diameter.text.to_float() != String.num(float(_row.source.nozzle_radius_m) * 2000.0, 10).to_float()


static func _resolve(text: String, current: float, baseline: float, scale: float) -> float:
    # Keep full precision on untouched values and when the displayed value is retyped.
    var value := text.to_float()
    if value == String.num(baseline * scale, 10).to_float(): return baseline
    if value == String.num(current * scale, 10).to_float(): return current
    return value / scale


func _sync() -> void:
    var valid := _valid()
    var changed := _editable and _modified()
    _apply.disabled = not valid or not changed
    _send.disabled = not valid or (not changed and not dirty())
    _reset.disabled = not _editable or (not changed and not _updates.has(_row.source.id))
    queue_redraw()


func _commit() -> bool:
    if not _editable: return false
    if not _valid():
        _app.hud.notice("喷高 0–250 m，口径 0–1000 mm")
        return false
    if not _modified(): return true
    var item: Dictionary = _row.source
    var id: String = item.id
    if not _original.has(id):
        _original[id] = [item.max_height_m, item.nozzle_radius_m,
            item.get("nozzle_radius_authored", false), item.has("nozzle_radius_authored")]
    var baseline: Array = _original[id]
    item.max_height_m = _resolve(height.text, item.max_height_m, baseline[0], 1.0)
    item.nozzle_radius_m = _resolve(diameter.text, item.nozzle_radius_m, baseline[1], 2000.0)
    if baseline[3] or item.nozzle_radius_m != baseline[1]:
        item.nozzle_radius_authored = baseline[2] or item.nozzle_radius_m != baseline[1]
    else:
        item.erase("nozzle_radius_authored")
    var patch := {"id":id}
    if item.max_height_m != baseline[0]: patch.height_m = item.max_height_m
    if item.nozzle_radius_m != baseline[1]: patch.nozzle_radius_m = item.nozzle_radius_m
    if patch.size() == 1:
        _updates.erase(id)
    else:
        _updates[id] = patch
    _refresh()
    return true


func _refresh() -> void:
    _app.refresh_equipment()
    _load_values()
    height.release_focus()
    diameter.release_focus()


func _revert() -> void:
    if not _editable: return
    var item: Dictionary = _row.source
    if not _updates.has(item.id):
        _load_values()
        return
    var before: Array = _original[item.id]
    item.max_height_m = before[0]
    item.nozzle_radius_m = before[1]
    if before[3]: item.nozzle_radius_authored = before[2]
    else: item.erase("nozzle_radius_authored")
    _updates.erase(item.id)
    _refresh()


func _submit() -> void:
    if _commit() and dirty(): _app.commit_cues()


func dirty() -> bool:
    return not _updates.is_empty()


func export_edits() -> Array:
    return _updates.values()


func _coordinates() -> String:
    # Picking follows the elevated outlet. The inspector shows the installation anchor.
    const XYZ := "X %.2f    Y %.2f    Z %.2f  m"
    var item: Variant = _row.get("source")
    if item is Dictionary:
        var anchor: Variant = item.get("anchor_position", item.get("position"))
        if anchor is Array and anchor.size() == 3 and anchor.all(_finite_number):
            return XYZ % anchor
    var point: Variant = _row.get("origin")
    if point is Vector3 and point.is_finite():
        return XYZ % [point.x, point.y, point.z]
    return ""


func _draw() -> void:
    if _row.is_empty(): return
    draw_rect(Rect2(17, 0, 306, 1), Color(Style.INK, 0.17))
    var xyz := _coordinates()
    draw_string(_app.face, Vector2(18, 26), xyz, HORIZONTAL_ALIGNMENT_LEFT, 306, 15, Color(Style.INK, 0.8))
    if not _editable:
        draw_string(_app.face, Vector2(18, 58), str(_row.get("type", "")), HORIZONTAL_ALIGNMENT_LEFT, 306, 16, Style.INK)
        return
    var ink := Style.INK if _valid() else Style.ORANGE.darkened(0.28)
    draw_string(_app.face, Vector2(18, 62), "喷高", 0, 60, 16, ink)
    draw_string(_app.face, Vector2(18, 102), "口径", 0, 60, 16, ink)
    draw_string(_app.face, Vector2(288, 62), "m", 0, 42, 15, ink)
    draw_string(_app.face, Vector2(288, 102), "mm", 0, 42, 15, ink)
