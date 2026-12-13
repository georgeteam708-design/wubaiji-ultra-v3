extends Control
## A proposal only reads the selected clip timings. The host owns the document,
## the provider registry and the single undo transaction for a committed batch.
signal micro_sculpt_requested(provider_id: String, instruction: String, request_id: int)
signal previewed(edits: Array)
signal committed(edits: Array)

const Style := preload("res://hud/style.gd")
const UI := preload("res://composer/controls.gd")
const Model := preload("res://composer/vault_model.gd")
const TC := preload("res://cues/timecode.gd")
const MAX_EDITS := 4096  # Shared wire limit of CueEdit.edits and Arranger.apply_sculpt.
const LIMITS := {
    "shift_ms": [-9999999, 9999999], "stagger_ms": [-9999999, 9999999],
    "fade_in_ms": [0, 999999], "fade_out_ms": [0, 999999], "rate_cent": [10, 800],
}
const REQUIRED := ["shift_ms", "stagger_ms"]
const TITLES := ["平移  ms", "错峰  ms", "淡入  ms", "淡出  ms", "速度  %", "顺序", "淡出曲线"]
const CURVES := [null, "linear", "exp"]
const CURVE_NAMES := ["沿用", "线性", "指数"]

var can_submit: Callable
var _face: Font
var _selection := []
var _preview := []
var _example := -1
var _caption := ""
var _status := ""
var _providers: Dictionary[String, String] = {}
var _provider := ""
var _next_id := 0
var _pending := 0
var _alternate := false
var _curve := 0
var _fields: Dictionary[String, LineEdit] = {}
var _order: Button
var _transition: Button
var _action: Button
var _cancel: Button
var _switch: Button
var _instruction: LineEdit
var _generate: Button


func setup(app: Node) -> void:
    _face = app.face if "face" in app and app.face else ThemeDB.fallback_font
    if _fields.is_empty():
        mouse_force_pass_scroll_events = false
        clip_contents = true
        for key: String in LIMITS:
            var hint := "0" if key in REQUIRED else "沿用"
            var field := UI.field(self, key, hint, Rect2())
            field.accessibility_name = TITLES[_fields.size()]
            field.tooltip_text = "%s   %d 至 %d" % [field.accessibility_name, LIMITS[key][0], LIMITS[key][1]]
            field.max_length = 10
            field.keep_editing_on_text_submit = true
            field.text_changed.connect(_on_input)
            _fields[key] = field
        _order = UI.button(self, "Order", "依次", Rect2(), _toggle_order)
        _order.tooltip_text = "依次累加错峰，或仅对偶数位应用一次"
        _transition = UI.button(self, "Curve", "沿用", Rect2(), _next_curve)
        _transition.tooltip_text = "切换淡出曲线"
        _action = UI.button(self, "Apply", "预览", Rect2(), _apply)
        _action.tooltip_text = "回车预览，再次回车提交"
        _cancel = UI.button(self, "Cancel", "取消", Rect2(), cancel_preview)
        _cancel.tooltip_text = "取消预览或请求   Esc"
        _switch = UI.button(self, "Provider", "", Rect2(), _next_provider)
        _instruction = UI.field(self, "Instruction", "描述微雕效果", Rect2())
        _instruction.max_length = 1024
        _instruction.keep_editing_on_text_submit = true
        _instruction.text_changed.connect(_on_input)
        _generate = UI.button(self, "Generate", "生成提案", Rect2(), _request)
        resized.connect(_layout)
        visibility_changed.connect(_on_visibility)
    _instruction.text = ""
    _alternate = false
    _curve = 0
    for field in _fields.values():
        field.text = ""
    set_selection([])
    set_providers([])
    _layout()


func _layout() -> void:
    var width := (size.x + 8.0) / 9.0
    var columns := _fields.values() + [_order, _transition, _action, _cancel]
    for i in columns.size():
        columns[i].position = Vector2(roundf(width * i), 23)
        columns[i].size = Vector2(roundf(width * (i + 1)) - columns[i].position.x - 8, 32)
    _switch.position = Vector2(300, 65)
    _switch.size = Vector2(134, 32)
    _instruction.position = Vector2(442, 65)
    _instruction.size = Vector2(maxf(0, size.x - 550), 32)
    _generate.position = Vector2(size.x - 100, 65)
    _generate.size = Vector2(100, 32)
    queue_redraw()


static func _number(value: Variant) -> bool:
    return (value is int or value is float) and is_finite(value)


static func _clip(raw: Dictionary) -> Dictionary:
    var result := {}
    for key in ["track", "clip"]:
        if not raw.get(key) is String or raw[key].strip_edges().is_empty():
            return {}
        result[key] = raw[key]
    for key in ["start", "duration", "rate", "fade_in", "fade_out"]:
        if key in ["fade_in", "fade_out"] and not raw.has(key):
            continue
        if not _number(raw.get(key)) or raw[key] < 0:
            return {}
        result[key] = float(raw[key])
    if result.duration < Model.MIN_DURATION or result.start + result.duration > Model.DAY or result.rate <= 0:
        return {}
    if raw.has("curve"):
        if not raw.curve is String:
            return {}
        result.curve = raw.curve
    return result


func set_selection(clips: Array) -> void:
    cancel_preview()
    _selection = []
    _caption = ""
    var seen := {}
    for raw in clips:
        var row := _clip(raw) if raw is Dictionary else {}
        if row.is_empty() or seen.get(row.track, {}).has(row.clip):
            _selection.clear()
            _refresh("片段数据无效")
            return
        if not seen.has(row.track):
            seen[row.track] = {}
        seen[row.track][row.clip] = true
        _selection.append(row)
    if not clips.is_empty():
        _caption = str(clips[0].get("name", clips[0].clip)).replace("\n", " ")
    _refresh()


func set_providers(providers: Array) -> void:
    cancel_preview()
    _providers.clear()
    for item in providers:
        var row: Dictionary = {"provider_id": item} if item is String else (item if item is Dictionary else {})
        if not row.get("provider_id") is String or not is_same(row.get("available", true), true):
            continue
        var id: String = row.provider_id.strip_edges()
        if not id.is_empty():
            _providers[id] = str(row.get("name", id))
    if not _providers.has(_provider):
        _provider = "" if _providers.is_empty() else _providers.keys()[0]
    for widget in [_switch, _instruction, _generate]:
        widget.visible = not _providers.is_empty()
    _switch.disabled = _providers.size() <= 1
    _refresh()


func _next_provider() -> void:
    cancel_preview()
    var ids := _providers.keys()
    _provider = ids[(ids.find(_provider) + 1) % ids.size()]
    _refresh()


func _request() -> void:
    if _provider.is_empty() or _pending or _selection.is_empty():
        return
    var text := _instruction.text.strip_edges()
    if text.is_empty():
        _instruction.grab_focus()
        return
    cancel_preview()
    _next_id += 1
    _pending = _next_id
    _instruction.grab_focus()
    _refresh("等待提案")
    micro_sculpt_requested.emit(_provider, text, _pending)


func accept_proposal(request_id: int, proposal: Dictionary) -> bool:
    if request_id <= 0 or request_id != _pending:
        return false
    _pending = 0
    return preview_manual(proposal)


static func _valid(proposal: Dictionary) -> bool:
    if proposal.size() != 7 or not proposal.get("alternate") is bool:
        return false
    if not proposal.has("curve") or proposal.curve not in CURVES or not proposal.has_all(LIMITS.keys()):
        return false
    for key in LIMITS:
        var value: Variant = proposal[key]
        if value == null and key not in REQUIRED:
            continue
        # Godot JSON numbers can be integral floats. Reject fractions and booleans.
        if not _number(value) or value != floorf(value) or value < LIMITS[key][0] or value > LIMITS[key][1]:
            return false
    return true


static func _edit(item: Dictionary, i: int, params: Dictionary) -> Dictionary:
    var result := item.duplicate()
    var factor := i % 2 if params.alternate else i
    var delta := (int(params.shift_ms) + int(params.stagger_ms) * factor) / 1000.0
    result.start = clampf(item.start + delta, 0.0, Model.DAY - item.duration)
    if params.fade_in_ms != null:
        result.fade_in = minf(item.duration * 0.5, params.fade_in_ms / 1000.0)
    if params.fade_out_ms != null:
        result.fade_out = minf(item.duration * 0.5, params.fade_out_ms / 1000.0)
    if params.rate_cent != null:
        result.rate = params.rate_cent / 100.0
    if params.curve != null:
        result.curve = params.curve
    return result


func preview_manual(proposal: Dictionary) -> bool:
    cancel_preview()
    if _selection.is_empty():
        return false
    if not _valid(proposal):
        _refresh("微雕参数无效")
        return false
    for key in LIMITS:
        _fields[key].text = "" if proposal[key] == null else str(int(proposal[key]))
    _alternate = proposal.alternate
    _curve = CURVES.find(proposal.curve)
    var edits := []
    _example = -1
    for i in _selection.size():
        edits.append(_edit(_selection[i], i, proposal))
        if _example < 0 and edits[i] != _selection[i]:
            _example = i
    if _example < 0:
        _refresh("未改变选区")
        return false
    _preview = edits
    _refresh()
    previewed.emit(_preview.duplicate(true))
    return true


func has_preview() -> bool:
    return not _preview.is_empty()


func cancel_preview() -> bool:
    var active := has_preview()
    var changed := active or _pending != 0
    _pending = 0
    _preview = []
    _refresh()
    if active:
        previewed.emit([])
    return changed


func _preview_limit() -> String:
    if _preview.size() > MAX_EDITS:
        return "每次最多提交 %d 段" % MAX_EDITS
    if has_preview() and can_submit.is_valid() and not can_submit.call():
        return "当前时间线不支持提交微雕"
    return ""


func commit_preview() -> bool:
    if not has_preview() or not _preview_limit().is_empty():
        return false
    var edits := _preview
    cancel_preview()
    committed.emit(edits)
    return true


func _on_input(_value: String) -> void:
    cancel_preview()


func _toggle_order() -> void:
    _alternate = not _alternate
    cancel_preview()


func _next_curve() -> void:
    _curve = (_curve + 1) % CURVES.size()
    cancel_preview()


func _apply() -> void:
    if commit_preview():
        return
    var proposal := {"alternate": _alternate, "curve": CURVES[_curve]}
    for key in LIMITS:
        var field := _fields[key]
        var text := field.text.strip_edges()
        if text.is_empty():
            proposal[key] = 0 if key in REQUIRED else null
        elif text.is_valid_int() and text.to_int() >= LIMITS[key][0] and text.to_int() <= LIMITS[key][1]:
            proposal[key] = text.to_int()
        else:
            _refresh(field.tooltip_text)
            field.grab_focus()
            field.select_all()
            return
    preview_manual(proposal)


func _on_visibility() -> void:
    if not is_visible_in_tree():
        cancel_preview()


func handle_key(event: InputEventKey) -> bool:
    if not event.pressed or not is_visible_in_tree() or event.is_command_or_control_pressed() or event.alt_pressed:
        return false
    var target := get_viewport().gui_get_focus_owner()
    if not target or not is_ancestor_of(target) or (target is LineEdit and target.has_ime_text()):
        return false
    if event.keycode == KEY_ESCAPE:
        return cancel_preview()
    if event.keycode not in [KEY_ENTER, KEY_KP_ENTER] or target is Button:
        return false
    if not event.echo:
        if has_preview():
            commit_preview()
        elif target == _instruction:
            _request()
        else:
            _apply()
    return true


func _input(event: InputEvent) -> void:
    if event is InputEventKey and handle_key(event):
        get_viewport().set_input_as_handled()


func _refresh(message := "") -> void:
    _status = message
    var reason := _preview_limit()
    _action.disabled = not reason.is_empty() or _selection.is_empty() or _pending != 0
    _action.text = "仅预览" if reason else ("提交" if has_preview() else "预览")
    _action.tooltip_text = reason if reason else "回车预览，再次回车提交"
    _cancel.disabled = not has_preview() and _pending == 0
    _generate.disabled = _selection.is_empty() or _pending != 0 or _instruction.text.strip_edges().is_empty()
    _switch.text = _providers.get(_provider, "")
    _switch.tooltip_text = _provider
    _order.text = "交替" if _alternate else "依次"
    _transition.text = CURVE_NAMES[_curve]
    queue_redraw()


func _example_text() -> String:
    var old: Dictionary = _selection[_example]
    var next: Dictionary = _preview[_example]
    var label := "%d 段   " % _selection.size()
    if old.start != next.start:
        return label + TC.format_time(old.start) + "  →  " + TC.format_time(next.start)
    if old.rate != next.rate:
        return label + "速度  %s%%  →  %s%%" % [String.num(old.rate * 100, 2), String.num(next.rate * 100, 2)]
    for key in ["fade_in", "fade_out"]:
        if old.get(key) != next.get(key):
            var value := String.num(old[key] * 1000, 1) if old.has(key) else "—"
            var title := "淡入" if key == "fade_in" else "淡出"
            return label + "%s  %s  →  %s ms" % [title, value, String.num(next[key] * 1000, 1)]
    return label + "淡出曲线  →  " + CURVE_NAMES[_curve]


func _draw() -> void:
    if not _face:
        return
    var width := (size.x + 8.0) / 9.0
    var muted := Color(Style.INK, 0.72)
    for i in TITLES.size():
        draw_string(_face, Vector2(roundf(width * i) + 4, 16), TITLES[i], 0, width - 10, 13, muted)
    var label := _status
    if not label:
        if _selection.is_empty():
            label = "选择时间线片段"
        elif has_preview():
            label = _example_text()
        else:
            label = "%d 段   %s" % [_selection.size(), _caption]
    draw_string(_face, Vector2(4, 86), label, 0, 290, 14, Style.INK)
    if _providers.is_empty() and not _selection.is_empty():
        _draw_comparison()


func _draw_comparison() -> void:
    # Fit an excerpt of the original and proposed starts on the same scale.
    var count := mini(_selection.size(), 5)
    var rows := [_selection, _preview] if has_preview() else [_selection]
    var lo := Model.DAY
    var hi := 0.0
    for source: Array in rows:
        for i in count:
            lo = minf(lo, source[i].start)
            hi = maxf(hi, source[i].start + source[i].duration)
    var scale_x := (size.x - 306.0) / (hi - lo)
    for i in count:
        var y := 81.0 + (i - (count - 1) * 0.5) * 8.0
        for source: Array in rows:
            var item: Dictionary = source[i]
            var x := 302.0 + (float(item.start) - lo) * scale_x
            var color := Style.ORANGE if is_same(source, _preview) else Color(Style.INK, 0.23)
            draw_rect(Rect2(x, y - 2, maxf(1, item.duration * scale_x), 4), color)
