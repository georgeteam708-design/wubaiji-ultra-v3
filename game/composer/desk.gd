extends Control
## Unified studio. History holds small parameter deltas. The original sparse
## channel list stays shared until the user saves a new version of this scene.
const UI := preload("res://composer/controls.gd")
const Model := preload("res://composer/vault_model.gd")
const Envelope := preload("res://composer/envelope.gd")
const Pad := preload("res://composer/pad.gd")
const Style := preload("res://hud/style.gd")
const DEFAULTS := {"dimmer": 0, "pump": 0, "motor_x": 128, "motor_y": 128, "R": 255, "G": 255, "B": 255}
const LABELS := ["亮度", "水泵", "水平", "垂直", "红", "绿", "蓝"]
const MODES := ["开关", "点触", "独奏"]
const MACROS := ["幅度", "速度", "相位"]
# _vm_studio.STUDIO_STARTERS in the desktop editor. Normalized macro values
# and 8-bit colours are actual preset parameters, independent of HUD colours.
const STARTERS := {
    "涟漪": [[0.65, 0.65, 0.55], [40, 185, 255], 220],
    "顺序追光": [[0.65, 0.65, 0.35], [255, 165, 48], 240],
    "螺旋": [[0.65, 0.40, 0.72], [235, 175, 115], 210],
}

signal save_requested(row: Dictionary, overwrite: bool)
signal apply_requested(row: Dictionary)
signal previewed(layer: Dictionary)
signal history_changed

var title: LineEdit
var category: LineEdit
var curve := Envelope.new()
var wheel := Pad.new()
var xy := Pad.new()
var _data := {}
var _quick := {}
var _macros := {}
var _choose: Array[Button] = []
var _key := "macro_1"
var _lock: Button
var _trigger: Button
var _update: Button
var _apply: Button
var _highlight: Button
var _undo: Array[Dictionary] = []
var _redo: Array[Dictionary] = []
var _preview := {}


func setup() -> void:
    title = UI.field(self, "Title", "效果名称", Rect2(202, 2, 171, 29))
    category = UI.field(self, "Category", "分类", Rect2(379, 2, 90, 29))
    _trigger = UI.button(self, "Trigger", "开关", Rect2(473, 2, 65, 29), _cycle_trigger)
    _trigger.tooltip_text = "触发方式   开关 / 点触 / 独奏"
    _lock = UI.button(self, "Lock", "锁定基底", Rect2(541, 2, 79, 29), _sync)
    _lock.toggle_mode = true
    _lock.tooltip_text = "锁定水平与垂直电机"
    _apply = UI.button(self, "Apply", "插入效果", Rect2(622, 2, 86, 29), _apply_selection)
    _apply.tooltip_text = "在所选片段起点插入新效果"
    _apply.disabled = true
    var i := 0
    for recipe: String in STARTERS:
        UI.button(self, "Preset%d" % i, recipe, Rect2(0, 36 + 28 * i, 72, 27), apply_starter.bind(recipe))
        i += 1
    UI.button(self, "Full", "全亮", Rect2(0, 120, 72, 27), set_quick.bind({"dimmer": 255, "pump": 220}))
    for j in DEFAULTS.size():
        var code: String = DEFAULTS.keys()[j]
        var box := Rect2(76 + 84 * floori(j / 4.0), 36 + 28 * (j % 4), 80, 27)
        var control := UI.scrub(self, code, LABELS[j], box, 0, 255, 1)
        control.previewed.connect(_quick_preview.bind(code))
        control.committed.connect(_quick_commit.bind(code))
        _quick[code] = control
    _highlight = UI.button(self, "Highlight", "高亮", Rect2(160, 120, 80, 27), _show_preview)
    _highlight.toggle_mode = true
    UI.place(self, xy, "XY", Rect2(246, 41, 82, 98))
    UI.place(self, wheel, "Colour", Rect2(330, 41, 82, 98))
    xy.setup(false)
    wheel.setup(true)
    for pad in [xy, wheel]:
        pad.previewed.connect(_preview_quick.bind(pad))
        pad.committed.connect(set_quick)
    for j in 3:
        var code := "macro_%d" % (j + 1)
        var pick := UI.button(self, "Select%d" % (j + 1), MACROS[j],
            Rect2(416, 36 + j * 28, 44, 27), select_curve.bind(code))
        pick.toggle_mode = true
        pick.tooltip_text = "编辑" + MACROS[j] + "包络"
        _choose.append(pick)
        var amount := UI.scrub(self, code, "", Rect2(464, 36 + j * 28, 88, 27), 0, 100, 0.1, "%")
        amount.accessibility_name = MACROS[j]
        amount.previewed.connect(_preview_macro.bind(code))
        amount.committed.connect(_macro_commit.bind(code))
        _macros[code] = amount
    UI.button(self, "Linear", "复位包络", Rect2(416, 120, 136, 27), curve.reset_linear)
    UI.place(self, curve, "Envelope", Rect2(560, 39, 264, 104))
    curve.previewed.connect(_envelope_preview)
    curve.committed.connect(_envelope_commit)
    _update = UI.button(self, "Update", "更新", Rect2(830, 40, 70, 32), _save.bind(true))
    UI.button(self, "New", "另存", Rect2(830, 76, 70, 32), _save.bind(false))
    UI.button(self, "Release", "释放", Rect2(830, 112, 70, 32), release_live)
    resized.connect(_layout)
    load_scene({})
    _layout()


func _layout() -> void:
    var extra := maxf(0.0, size.x - 900)
    title.size.x = 171 + extra
    category.position.x = 379 + extra
    _trigger.position.x = 473 + extra
    _lock.position.x = 541 + extra
    _apply.position.x = 622 + extra
    curve.size.x = 264 + extra
    for key in ["Update", "New", "Release"]:
        get_node(key).position.x = 830 + extra
    queue_redraw()


func _draw() -> void:
    for x in [74, 243, 414, 556, size.x - 73]:
        draw_line(Vector2(x, 40), Vector2(x, 143), Color(Style.INK, 0.12))
    if not _data:
        return
    var values: Dictionary = _preview.get("channel_values", _data.channel_values)
    var tint := Color8(values.get("R", 255), values.get("G", 255), values.get("B", 255))
    var power: float = values.get("dimmer", 0) / 255.0
    draw_rect(Rect2(253, 140, 68, 4), Color(Style.INK, 0.12))
    draw_rect(Rect2(253, 140, 68 * values.get("pump", 0) / 255.0, 4), Style.ORANGE)
    draw_rect(Rect2(337, 140, 68, 4), tint.darkened(1.0 - power))
    draw_rect(Rect2(337, 140, 68, 4), Color(Style.INK, 0.15), false)


func load_scene(row: Dictionary, fixture_ids: Array = []) -> void:
    cancel_drag()
    _data = {"id": "", "name": "", "category": "场景", "trigger_mode": "latch",
        "channel_values": DEFAULTS.duplicate(), "fixture_ids": fixture_ids.duplicate(),
        "channels": [], "macro_values": {}, "macro_envelopes": {}, "color": ""}
    _data.merge(row, true)
    _undo.clear()
    _redo.clear()
    _preview = {}
    _highlight.set_pressed_no_signal(false)
    title.text = _data.name
    category.text = _data.category
    _sync()
    queue_redraw()


func retarget_draft(ids: Array) -> void:
    if not _data.id:
        _data.fixture_ids = ids.duplicate()
        for step in _undo + _redo:
            step.fixture_ids = _data.fixture_ids
        if _preview:
            _show_preview()


func set_selection_available(enabled: bool) -> void:
    _apply.disabled = not enabled


func current() -> Dictionary:
    var result := _data.duplicate(true)
    result.name = title.text.strip_edges()
    result.category = category.text.strip_edges()
    return result


func _save(overwrite: bool) -> void:
    save_requested.emit(current(), overwrite)


func _apply_selection() -> void:
    apply_requested.emit(current())


func _cycle_trigger() -> void:
    var next := posmod(Model.MODES.find(_data.trigger_mode) + 1, Model.MODES.size())
    _change({"trigger_mode": Model.MODES[next]})


func can_undo() -> bool:
    return not _undo.is_empty()


func can_redo() -> bool:
    return not _redo.is_empty()


func _change(delta: Dictionary, publish := true) -> void:
    var value := _data.merged(delta, true)
    if value != _data:
        _undo.append(_data)
        if _undo.size() > Model.HISTORY:
            _undo.pop_front()
        _redo.clear()
        _data = value
        _sync()
    if publish:
        _show_preview()


func undo() -> void:
    cancel_drag()
    if can_undo():
        _redo.append(_data)
        _data = _undo.pop_back()
        _sync()
        _show_preview()


func redo() -> void:
    cancel_drag()
    if can_redo():
        _undo.append(_data)
        _data = _redo.pop_back()
        _sync()
        _show_preview()


func select_curve(key: String) -> void:
    curve.cancel_drag()
    _key = key
    _sync()


func _sync() -> void:
    _trigger.text = MODES[maxi(0, Model.MODES.find(_data.trigger_mode))]
    _update.disabled = not _data.id
    _display_quick(_data.channel_values)
    for i in 3:
        var code := "macro_%d" % (i + 1)
        _choose[i].set_pressed_no_signal(code == _key)
        _macros[code].display(100.0 * _data.macro_values.get(code, 0.5))
    curve.set_curve(_data.macro_envelopes.get(_key, {}))
    history_changed.emit()


func _display_quick(values: Dictionary) -> void:
    for code: String in _quick:
        _quick[code].display(values.get(code, DEFAULTS[code]), _lock.button_pressed and code.begins_with("motor_"))
    xy.display(values, _lock.button_pressed)
    wheel.display(values)


func _show_preview() -> void:
    _publish(_data.channel_values, _data.macro_values)


func _publish(values: Dictionary, macros: Dictionary) -> void:
    var output := values.duplicate()
    if _highlight.button_pressed:
        output.dimmer = 255
    _preview = {"channel_values": output, "macro_values": macros.duplicate(),
        "fixture_ids": _data.fixture_ids.duplicate(), "locked": _lock.button_pressed}
    queue_redraw()
    previewed.emit(_preview)


func release_live() -> void:
    _highlight.set_pressed_no_signal(false)
    set_quick({"dimmer": 0, "pump": 0, "motor_x": 128, "motor_y": 128}, false)
    _preview = {}
    queue_redraw()
    previewed.emit({})


func apply_starter(recipe: String) -> void:
    if not STARTERS.has(recipe):
        return
    var preset: Array = STARTERS[recipe]
    var rgb: Array = preset[1]
    var levels: Dictionary = _data.channel_values.merged({"dimmer": 220, "pump": preset[2],
        "R": rgb[0], "G": rgb[1], "B": rgb[2]}, true)
    var macros: Dictionary = _data.macro_values.duplicate()
    for i in 3:
        macros["macro_%d" % (i + 1)] = preset[0][i]
    if not _data.id and (title.text.strip_edges().is_empty() or title.text in STARTERS):
        title.text = recipe
    _change({"channel_values": levels, "macro_values": macros, "color": rgb(levels)})


static func rgb(values: Dictionary) -> String:
    return Color8(values.get("R", 255), values.get("G", 255), values.get("B", 255)).to_html(false)


func set_quick(changes: Dictionary, publish := true) -> void:
    var values: Dictionary = _data.channel_values.duplicate()
    var tint := false
    for code: String in changes:
        if code in DEFAULTS and not (_lock.button_pressed and code.begins_with("motor_")):
            values[code] = clampi(roundi(changes[code]), 0, 255)
            tint = tint or code in ["R", "G", "B"]
    var delta := {"channel_values": values}
    if tint:
        delta.color = rgb(values)
    _change(delta, publish)


func _quick_commit(value: float, code: String) -> void:
    set_quick({code: value})


func _quick_preview(value: float, code: String) -> void:
    if not _quick[code].dragging:
        _display_quick(_data.channel_values)
        _show_preview()
    else:
        _preview_quick({code: roundi(value)})


func _preview_quick(changes: Dictionary, pad: Pad = null) -> void:
    if pad and not pad.dragging:
        _display_quick(_data.channel_values)
        _show_preview()
        return
    var values: Dictionary = _data.channel_values.merged(changes, true)
    _display_quick(values)
    _publish(values, _data.macro_values)


func _preview_macro(value: float, key: String) -> void:
    if _macros[key].dragging:
        _publish(_data.channel_values, _data.macro_values.merged({key: value * 0.01}, true))
    else:
        _show_preview()


func _macro_commit(value: float, key: String) -> void:
    _change({"macro_values": _data.macro_values.merged({key: value * 0.01}, true)})


func _envelope_preview(value: Dictionary) -> void:
    if not curve.dragging:
        _macros[_key].display(100.0 * _data.macro_values.get(_key, 0.5))
        _show_preview()
        return
    var mid := clampf(Envelope.sample(value, 0.5), 0, 1)
    _macros[_key].display(mid * 100.0)
    _publish(_data.channel_values, _data.macro_values.merged({_key: mid}, true))


func _envelope_commit(value: Dictionary) -> void:
    var mid := clampf(Envelope.sample(value, 0.5), 0, 1)
    _change({"macro_envelopes": _data.macro_envelopes.merged({_key: value}, true),
        "macro_values": _data.macro_values.merged({_key: mid}, true)})


func dragging() -> bool:
    for control in _quick.values() + _macros.values() + [xy, wheel, curve]:
        if control.dragging:
            return true
    return false


func cancel_drag() -> void:
    for control in _quick.values() + _macros.values() + [xy, wheel, curve]:
        if control.dragging:
            control.cancel_drag()
