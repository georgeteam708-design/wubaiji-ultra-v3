extends RefCounted
## Contextual editing strips. Every completed gesture or command produces
## one undo record, never one per device.
const UI := preload("res://topview/chrome.gd")
const Geometry := preload("res://topview/geometry.gd")
const Plan := preload("res://topview/plan.gd")
const Drawing := preload("res://topview/canvas.gd")
const Draft := preload("res://topview/draft.gd")

signal changed
signal ordered(ids: PackedInt32Array)
signal feedback(message: String)

var plan: Plan
var canvas: Drawing
var project_key := ""
var strips := {}
var active := ""
var _angle: LineEdit
var _count: LineEdit
var _value: LineEdit
var _unit: Label
var _shape := {}
var _groups: LineEdit
var _gap: LineEdit
var _name: LineEdit
var _offset_x: LineEdit
var _offset_z: LineEdit
var _factor: LineEdit
var _selector := -1
var _width: LineEdit
var _depth: LineEdit
var _apply_size: Button
var _same_x: Button
var _same_z: Button
var _pivot: Label
var _bounds := Rect2()
var _original := PackedStringArray()


func setup(parent: Control, model: Plan, drawing: Drawing) -> void:
    plan = model
    canvas = drawing
    for key in ["align", "dimensions", "layout", "group", "order", "position", "draft"]:
        var row := HBoxContainer.new()
        row.name = key
        row.size_flags_horizontal = Control.SIZE_EXPAND_FILL
        parent.add_child(row)
        strips[key] = row
        row.hide()
    _arrange(strips.align)
    _dimensions(strips.dimensions)
    _placement(strips.layout)
    _grouping(strips.group)
    _order(strips.order)
    _position(strips.position)
    _draft(strips.draft)
    var image := canvas.backdrop
    image.size_flags_horizontal = Control.SIZE_EXPAND_FILL
    parent.add_child(image)
    strips["image"] = image
    image.setup()


func show_strip(key: String) -> void:
    active = key
    for id in strips:
        strips[id].visible = id == key
    sync()


func sync() -> void:
    _count.editable = plan.selected.is_empty()
    _count.text = str(canvas.count if _count.editable else plan.selected.size())
    _selector = mini(_selector, plan.groups.size() - 1)
    if _selector < 0 and not plan.groups.is_empty():
        _selector = 0
    _groups.text = "" if _selector < 0 else plan.groups.keys()[_selector]
    _groups.tooltip_text = _groups.text
    if active == "dimensions":
        _sync_dimensions()


func _dimensions(row: HBoxContainer) -> void:
    UI.label(row, "宽 X")
    _width = UI.field(row, "", 96, "左右点位中心间的跨度，单位米")
    UI.label(row, "深 Z")
    _depth = UI.field(row, "", 96, "前后点位中心间的跨度，单位米")
    UI.label(row, "m")
    _apply_size = UI.button(row, "应用尺寸", _resize, "固定主点，沿输入轴缩放选区   Enter")
    for field in [_width, _depth]:
        field.text_submitted.connect(func(_text: String): _resize())
        field.text_changed.connect(_preview_size)
    UI.space(row)
    _same_x = UI.button(row, "同 X", _resize.bind(0), "将选区对齐到主点的 X 坐标")
    _same_z = UI.button(row, "同 Z", _resize.bind(1), "将选区对齐到主点的 Z 坐标")
    UI.space(row)
    _pivot = UI.label(row, "", true)


func _sync_dimensions() -> void:
    var hidden := plan.hidden_selection()
    var ready := plan.selected.size() > 1 and not hidden and plan.rank.has(plan.primary)
    _bounds = plan.selected_bounds() if ready else Rect2()
    canvas.dimension_bounds = _bounds
    _original = PackedStringArray([String.num(_bounds.size.x, 6), String.num(_bounds.size.y, 6)])
    _width.text = _original[0] if ready else ""
    _depth.text = _original[1] if ready else ""
    _width.editable = _bounds.size.x > 0.0
    _depth.editable = _bounds.size.y > 0.0
    _same_x.disabled = not _width.editable
    _same_z.disabled = not _depth.editable
    _apply_size.disabled = not _width.editable and not _depth.editable
    _pivot.text = "选区含隐藏点位" if hidden else "至少选中两个点位"
    if ready:
        _pivot.text = "固定  %s" % plan.label(plan.primary)
    _pivot.tooltip_text = _pivot.text + "    点选选区内的设备切换主点"


func _factors(align_axis: int, report: bool) -> Array[float]:
    var factors: Array[float] = [1.0, 1.0]
    if align_axis >= 0:
        factors[align_axis] = 0.0
        return factors
    for axis in 2:
        var field := _width if axis == 0 else _depth
        var value := field.text.strip_edges()
        if value == _original[axis] or not field.editable:
            continue
        if not _valid(value, 0.000001, Plan.MAX_METRES * 2.0):
            if report:
                feedback.emit("请输入有效的正数尺寸")
                field.grab_focus()
                field.select_all()
            return []
        factors[axis] = value.to_float() / _bounds.size[axis]
    return factors


func _preview_size(_text: String) -> void:
    # The bounds are cached when selection changes. Typing never scans
    # the positions or writes history, even with the whole show selected.
    if _apply_size.disabled or not canvas.dimensions_active:
        return
    var factors := _factors(-1, false)
    var preview := _bounds
    if not factors.is_empty():
        var p := plan.points[plan.primary]
        for axis in 2:
            preview.position[axis] = p[axis] + (_bounds.position[axis] - p[axis]) * factors[axis]
            preview.size[axis] = _bounds.size[axis] * factors[axis]
    canvas.dimension_bounds = preview


func _resize(align_axis := -1) -> void:
    if active != "dimensions" or _apply_size.disabled or not can_edit():
        return
    var factors := _factors(align_axis, true)
    if factors.is_empty():
        return
    var pivot := plan.points[plan.primary]
    var poses := PackedVector2Array()
    for id in plan.selected:
        var point := plan.points[id]
        # Never round the untouched axis to the displayed precision.
        if factors[0] != 1.0:
            point.x = pivot.x + (point.x - pivot.x) * factors[0]
        if factors[1] != 1.0:
            point.y = pivot.y + (point.y - pivot.y) * factors[1]
        poses.append(point)
    canvas.grab_focus()
    if plan.apply_positions(poses):
        changed.emit()
        canvas.fit(true)
    else:
        feedback.emit("尺寸未改变或坐标超出范围")


func _arrange(row: HBoxContainer) -> void:
    var actions := {"left":"左", "center_x":"水平居中", "right":"右", "top":"顶", "center_z":"垂直居中",
        "bottom":"底", "distribute_x":"横向均布", "distribute_z":"纵向均布", "mirror_x":"左右镜像", "mirror_z":"上下镜像"}
    for id in actions:
        UI.button(row, actions[id], _edit.bind(id))
    UI.space(row)
    _angle = UI.field(row, "15", 62, "顺时针角度，可为负数")
    UI.label(row, "°")
    UI.button(row, "旋转", _edit.bind("rotate"))


func _edit(mode: String) -> void:
    if not can_edit():
        return
    if plan.selected.size() < 2:
        feedback.emit("请至少选择两台设备")
        return
    if mode == "rotate" and not _valid(_angle.text, -360, 360):
        feedback.emit("角度范围 −360° 至 360°")
        return
    if plan.apply_positions(Geometry.edit(plan.points, plan.selected, mode, _angle.text.to_float())):
        changed.emit()


func _placement(row: HBoxContainer) -> void:
    var shapes := {"line":"直线", "arc":"圆弧", "circle":"圆周", "grid":"矩阵", "polyline":"折线", "polygon":"多边形"}
    for key in shapes:
        var button := UI.button(row, shapes[key], _choose.bind(key))
        button.toggle_mode = true
        _shape[key] = button
    UI.space(row)
    UI.label(row, "数量")
    _count = UI.field(row, "8", 68, "空选时创建待配接点，已选时按顺序重排")
    _count.focus_exited.connect(_set_count)
    _unit = UI.label(row, "行数")
    _value = UI.field(row, "2", 68, "布点参数")
    _value.focus_exited.connect(_set_value)
    UI.label(row, "拖动布点，松开应用", true)
    _choose("line")


func _choose(key: String) -> void:
    canvas.shape = key
    for id in _shape:
        _shape[id].set_pressed_no_signal(id == key)
    _unit.text = {"grid":"行数", "polygon":"边数", "arc":"角度"}.get(key, "")
    _unit.visible = not _unit.text.is_empty()
    _value.visible = _unit.visible
    _value.text = str({"grid":canvas.rows, "polygon":canvas.sides, "arc":canvas.sweep}.get(key, ""))


func _set_count() -> void:
    if _count.editable and _count.text.is_valid_int():
        canvas.count = clampi(_count.text.to_int(), 1, 256)
    sync()


func _set_value() -> void:
    var v := _value.text
    match canvas.shape:
        "grid":
            if v.is_valid_int(): canvas.rows = clampi(v.to_int(), 1, 256)
        "polygon":
            if v.is_valid_int(): canvas.sides = clampi(v.to_int(), 3, 64)
        "arc":
            if _valid(v, -360, 360) and v.to_float() != 0.0: canvas.sweep = v.to_float()
    _choose(canvas.shape)


func _order(row: HBoxContainer) -> void:
    var modes := {"rows":"逐行", "x":"从左到右", "z":"从上到下", "cw":"顺时针", "ccw":"逆时针", "reverse":"反序"}
    for mode in modes:
        UI.button(row, modes[mode], _reorder.bind(mode))
    UI.space(row)
    for n in [0, 4, 6, 8]:
        UI.button(row, "%d 翼" % n if n else "单色", _wing.bind(n))


func _wing(n: int) -> void:
    canvas.wings = n
    canvas.invalidate()


func _reorder(mode: String) -> void:
    var ids := plan.matches if plan.selected.is_empty() else plan.selected
    ordered.emit(Geometry.order(plan.points, ids, mode))


func _grouping(row: HBoxContainer) -> void:
    _name = UI.field(row, "", 134, "将当前选区及顺序保存为分组")
    _name.placeholder_text = "新组名称"
    _name.max_length = 40
    UI.button(row, "建组", _store_group)
    UI.space(row)
    UI.button(row, "‹", _browse.bind(-1), "上一组")
    _groups = UI.field(row, "", 148, "当前分组")
    _groups.placeholder_text = "暂无分组"
    _groups.editable = false
    UI.button(row, "›", _browse.bind(1), "下一组")
    UI.button(row, "选取", _recall)
    UI.button(row, "解散", _remove)
    UI.space(row)
    _gap = UI.field(row, "1.2", 68, "邻近点最大间距")
    UI.label(row, "m")
    UI.button(row, "按距离分组", _cluster, "有选区时只处理选中项，否则处理筛选结果")


func _browse(direction: int) -> void:
    if not plan.groups.is_empty():
        _selector = posmod(_selector + direction, plan.groups.size())
        sync()


func _store_group() -> void:
    if plan.save_group(_name.text):
        _name.clear()
        _selector = plan.groups.size() - 1
        changed.emit()
    else:
        feedback.emit("请选择设备并填写未使用的组名")


func _recall() -> void:
    if plan.groups.has(_groups.text):
        ordered.emit(plan.groups[_groups.text])


func _remove() -> void:
    if plan.remove_group(_groups.text):
        changed.emit()


func _cluster() -> void:
    if not _valid(_gap.text, 0.01, 10000):
        feedback.emit("间距范围 0.01 至 10000 m")
        return
    var n := plan.cluster(_gap.text.to_float())
    if n > 0:
        _selector = plan.groups.size() - n
        changed.emit()
        feedback.emit("已创建 %d 组" % n)
    else:
        feedback.emit("没有可分组的点位或分组超过上限")


func _position(row: HBoxContainer) -> void:
    UI.label(row, "X")
    _offset_x = UI.field(row, "0", 93, "首台位置或平移距离，单位米")
    UI.label(row, "Z")
    _offset_z = UI.field(row, "0", 93, "首台位置或平移距离，单位米")
    UI.label(row, "m")
    UI.button(row, "平移", _transform.bind("translate"))
    UI.button(row, "首台移至", _transform.bind("anchor"), "保留选中设备间的相对位置")
    UI.space(row)
    UI.label(row, "倍率")
    _factor = UI.field(row, "1", 65, "绕原点调整平面坐标倍率，保留高度")
    UI.button(row, "标定", _transform.bind("scale"), "先缩放后平移，保持原始高度")
    UI.button(row, "还原选区", _restore)


func _valid(text: String, low: float, high: float) -> bool:
    return text.is_valid_float() and text.to_float() >= low and text.to_float() <= high


func can_edit() -> bool:
    if not plan.hidden_selection():
        return true
    feedback.emit("选区含隐藏点位，请清除筛选或重选")
    return false


func _transform(mode: String) -> void:
    if not can_edit():
        return
    if plan.selected.is_empty():
        feedback.emit("请先选择设备")
        return
    if not _valid(_offset_x.text, -100000, 100000) or not _valid(_offset_z.text, -100000, 100000) \
            or (mode == "scale" and not _valid(_factor.text, 0.0001, 10000)):
        feedback.emit("请检查坐标和倍率")
        return
    var delta := Vector2(_offset_x.text.to_float(), _offset_z.text.to_float())
    if mode == "anchor":
        delta -= plan.points[plan.selected[0]]
    var factor := _factor.text.to_float() if mode == "scale" else 1.0
    var poses := PackedVector2Array()
    for id in plan.selected:
        poses.append(plan.points[id] * factor + delta)
    if plan.apply_positions(poses):
        changed.emit()
        canvas.fit(true)


func _restore() -> void:
    if not can_edit():
        return
    var poses := PackedVector2Array()
    for id in plan.selected:
        poses.append(plan.base[id] if id < plan.base.size() else plan.points[id])
    if plan.apply_positions(poses):
        changed.emit()


func _draft(row: HBoxContainer) -> void:
    UI.button(row, "保存草稿", _persist.bind(false))
    UI.button(row, "载入草稿", _persist.bind(true))
    UI.button(row, "移除待配接点", remove_pending, "仅移除选中的待配接点   Delete")
    UI.space(row)
    UI.label(row, "本机保存点位、选序和分组。底图仅本次使用", true)


func remove_pending() -> void:
    if can_edit() and plan.remove_pending():
        changed.emit()


func _persist(restore: bool) -> void:
    var error := Draft.load_saved(plan, project_key) if restore else Draft.save(plan, project_key)
    if not error.is_empty():
        feedback.emit(error)
        return
    if restore:
        changed.emit()
        canvas.fit()
    feedback.emit("已载入草稿" if restore else "已保存草稿")
