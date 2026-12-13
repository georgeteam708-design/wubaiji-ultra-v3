extends HBoxContainer
## A session-local floor plan. Camera and device coordinates stay in XZ metres.
## The toolbar can collapse independently of the overlay drawn by the map.
signal changed

const Style := preload("res://hud/style.gd")
const Chrome := preload("res://topview/chrome.gd")
enum Tool { NONE, SCALE, MOVE }


# Like the soundtrack loader, the worker owns only the input and decoded data.
# The main thread uploads one texture after a complete, still-current request.
class Decode extends RefCounted:
    signal completed(job: Decode)

    const MAX_BYTES := 32 * 1024 * 1024
    const MAX_PIXELS := 4096 * 4096
    var image: Image
    var error := ""
    var discarded := false
    var _task: int

    func start(path: String) -> void:
        _task = WorkerThreadPool.add_task(_read.bind(path, self), false, "TopView image")

    func _read(path: String, keep_alive: Decode) -> void:
        error = _decode(path)
        _finish.call_deferred(keep_alive)

    func _finish(job: Decode) -> void:
        WorkerThreadPool.wait_for_task_completion(_task)
        completed.emit(job)

    func _decode(path: String) -> String:
        var local := path.replace("\\", "/")
        var ext := local.get_extension().to_lower()
        if not local.is_absolute_path() or local.begins_with("//") or local.contains("://") \
                or ext not in ["png", "jpg", "jpeg"]:
            return "请选择本机 PNG 或 JPG 图片"
        var file := FileAccess.open(local, FileAccess.READ)
        if not file:
            return "无法读取底图"
        var length := file.get_length()
        if length > MAX_BYTES:
            return "底图文件超过 32 MB"
        var bytes := file.get_buffer(length)
        file.close()
        # Inspect the same bounded bytes we decode, before allocating pixel data.
        var dims := _dimensions(bytes, ext == "png")
        if dims.x <= 0 or dims.y <= 0 or bytes.size() != length:
            return "底图格式无效"
        if dims.x > 8192 or dims.y > 8192 or dims.x * dims.y > MAX_PIXELS:
            return "底图过大，单边最多 8192 px，总计最多 1677 万像素"
        var bitmap := Image.new()
        var result := bitmap.load_png_from_buffer(bytes) if ext == "png" else bitmap.load_jpg_from_buffer(bytes)
        if result != OK or bitmap.get_size() != dims:
            return "底图解码失败"
        image = bitmap
        return ""

    static func _dimensions(bytes: PackedByteArray, png: bool) -> Vector2i:
        if bytes.size() < 24:
            return Vector2i.ZERO
        if png:
            if bytes.slice(0, 16).hex_encode() != "89504e470d0a1a0a0000000d49484452":
                return Vector2i.ZERO
            return Vector2i(bytes.slice(16, 20).hex_encode().hex_to_int(),
                bytes.slice(20, 24).hex_encode().hex_to_int())
        if bytes[0] != 0xff or bytes[1] != 0xd8:
            return Vector2i.ZERO
        # JPEG frame headers follow optional APP, comment and table segments.
        var i := 2
        while i + 8 < bytes.size() and i < 1024 * 1024 and bytes[i] == 0xff:
            if bytes[i + 1] == 0xff:
                i += 1
                continue
            var marker := bytes[i + 1]
            var length := bytes[i + 2] * 256 + bytes[i + 3]
            if length < 2 or i + 2 + length > bytes.size() or marker in [0xda, 0xd9]:
                break
            if marker in [0xc0, 0xc1, 0xc2] and length >= 8:
                return Vector2i(bytes[i + 7] * 256 + bytes[i + 8], bytes[i + 5] * 256 + bytes[i + 6])
            i += length + 2
        return Vector2i.ZERO


var _job: Decode
var _dialog: FileDialog
var _texture: ImageTexture
var _center := Vector2.ZERO
var _pivot := Vector2.ZERO
var _metres_per_pixel := 1.0
var _angle := 0.0
var _opacity := 0.45
var _shown := true
var _locked := false
var _view_center := Vector2.ZERO
var _view_width := 100.0
var _tool := Tool.NONE
var _first := Vector2.INF
var _metres := 10.0
var _hint: Label
var _tools := HBoxContainer.new()
var _choose: Button
var _abort: Button
var _show: Button
var _lock: Button
var _distance: LineEdit
var _degrees: LineEdit
var _percent: LineEdit
var _actions: Array[Button] = []


func setup() -> void:
    hide()
    mouse_force_pass_scroll_events = false
    _choose = _button(self, "导入底图", _browse)
    _hint = Chrome.label(self, "", true)
    _hint.custom_minimum_size.x = 220
    add_child(_tools)
    _show = _button(_tools, "隐藏", _toggle_visible)
    _lock = _button(_tools, "锁定", _toggle_lock)
    _percent = _number(48, "%", "不透明度")
    _distance = _number(68, "m", "标定两点的实际距离")
    _actions.append(_button(_tools, "标定", _begin.bind(Tool.SCALE)))
    _actions.append(_button(_tools, "移位", _begin.bind(Tool.MOVE)))
    _degrees = _number(65, "°", "顺时针旋转，以标定起点或移位落点为轴")
    _actions.append(_button(_tools, "归位", _fit))
    _actions.append(_button(_tools, "移除", reset))
    _abort = _button(self, "取消", cancel)
    visibility_changed.connect(_visibility)
    _sync()


func _button(row: HBoxContainer, caption: String, action: Callable) -> Button:
    var button := Chrome.button(row, caption, action)
    # Commit a distance entry before starting its two-point interaction.
    button.focus_mode = FOCUS_CLICK
    return button


func _number(width: int, unit: String, hint: String) -> LineEdit:
    var field := Chrome.field(_tools, "", width, hint)
    field.max_length = 12
    field.alignment = HORIZONTAL_ALIGNMENT_RIGHT
    field.focus_exited.connect(_commit.bind(field))
    Chrome.label(_tools, unit)
    return field


func _commit(field: LineEdit) -> void:
    var text := field.text.strip_edges()
    if not _texture or not is_visible_in_tree():
        return
    if text.to_lower().contains("e") or not text.is_valid_float():
        _sync("请输入有效数值")
        return
    var value := text.to_float()
    var opacity := _opacity
    var angle := _angle
    if field == _percent:
        _opacity = clampf(value * 0.01, 0.0, 1.0)
    elif field == _distance and not _locked:
        if value < 0.001 or value > 100000.0:
            _sync("标定距离需在 0.001 至 100000 m 之间")
            return
        _metres = snappedf(value, 0.001)
    elif field == _degrees and not _locked:
        _angle = deg_to_rad(fmod(value, 360.0))
        _center = _pivot + (_center - _pivot).rotated(_angle - angle)
    _sync()
    if opacity != _opacity or angle != _angle:
        changed.emit()


func _sync(message := "") -> void:
    var busy := _job != null and not _job.discarded
    var picking := _tool != Tool.NONE
    _choose.disabled = _job != null or _locked
    _choose.visible = not picking and not busy
    _choose.text = "更换" if _texture else "导入底图"
    _tools.visible = _texture != null and not busy and not picking and message.is_empty()
    _hint.visible = not _tools.visible
    _hint.text = message if not message.is_empty() else "PNG / JPG"
    _hint.tooltip_text = _hint.text
    _abort.visible = picking or busy or not message.is_empty()
    _abort.text = "返回" if not picking and not busy else "取消"
    _show.text = "隐藏" if _shown else "显示"
    _lock.text = "解锁" if _locked else "锁定"
    for button: Button in [_choose, _abort, _show, _lock]:
        button.accessibility_name = button.text
    _degrees.editable = not _locked
    _distance.editable = not _locked
    _degrees.text = String.num(rad_to_deg(_angle), 3)
    _percent.text = String.num(_opacity * 100.0, 2)
    _distance.text = String.num(_metres, 3)
    for button in _actions:
        button.disabled = _locked


func _browse() -> void:
    if _job or _locked or is_instance_valid(_dialog):
        return
    _dialog = FileDialog.new()
    _dialog.access = FileDialog.ACCESS_FILESYSTEM
    _dialog.file_mode = FileDialog.FILE_MODE_OPEN_FILE
    _dialog.use_native_dialog = false
    _dialog.deleting_enabled = false
    _dialog.favorites_enabled = false
    _dialog.recent_list_enabled = false
    _dialog.theme = _picker_theme()
    _dialog.title = "导入底图"
    _dialog.add_filter("*.png,*.jpg,*.jpeg", "图片")
    add_child(_dialog)
    _dialog.file_selected.connect(import_image)
    _dialog.canceled.connect(_close_dialog)
    _dialog.popup_centered_clamped(Vector2i(820, 540), 0.8)


func _picker_theme() -> Theme:
    var picker := Chrome.theme(get_theme_default_font())
    var panel := Chrome.box(Style.IVORY)
    panel.set_content_margin_all(12)
    picker.set_stylebox("panel", "AcceptDialog", panel)
    picker.set_stylebox("panel", "Tree", Chrome.box(Color(Style.INK, 0.035)))
    picker.set_color("folder_icon_color", "FileDialog", Style.ORANGE)
    picker.set_color("file_icon_color", "FileDialog", Style.INK)
    for state in ["font_color", "font_selected_color", "font_hovered_color", "font_hovered_selected_color"]:
        picker.set_color(state, "Tree", Style.INK)
    for state in ["selected", "selected_focus", "hovered_selected", "hovered_selected_focus"]:
        picker.set_stylebox(state, "Tree", Chrome.box(Color(Style.ORANGE, 0.24)))
    picker.set_stylebox("hovered", "Tree", Chrome.box(Color(Style.ORANGE, 0.10)))
    for state in ["normal", "hover", "pressed", "focus"]:
        picker.set_color("icon_" + state + "_color", "Button", Style.INK)
    return picker


func _close_dialog() -> void:
    if is_instance_valid(_dialog):
        _dialog.hide()
        _dialog.queue_free()
        _dialog = null


func import_image(path: String) -> void:
    _close_dialog()
    if _job or _locked or _tool != Tool.NONE or not is_visible_in_tree():
        return
    _job = Decode.new()
    _job.completed.connect(_decoded)
    _job.start(path)
    _sync("正在读取底图…")


func _decoded(job: Decode) -> void:
    _job = null
    if job.discarded or not is_visible_in_tree():
        _sync()
        return
    if not job.error.is_empty():
        _sync(job.error)
        return
    _texture = ImageTexture.create_from_image(job.image)
    _shown = true
    _opacity = 0.45
    _fit()


func set_view(world_center: Vector2, width_m: float) -> void:
    if world_center.is_finite() and is_finite(width_m) and width_m > 0.0:
        _view_center = world_center
        _view_width = width_m


func _fit() -> void:
    _center = _view_center
    _pivot = _center
    _metres_per_pixel = 0.8 * _view_width / _texture.get_width()
    _angle = 0.0
    _shown = true
    _sync()
    changed.emit()


func _toggle_visible() -> void:
    _shown = not _shown
    _sync()
    changed.emit()


func _toggle_lock() -> void:
    _locked = not _locked
    _sync()


func _visibility() -> void:
    if not is_visible_in_tree():
        cancel()


func reset() -> void:
    var had_image := _texture != null
    _texture = null
    _locked = false
    _shown = true
    _metres = 10.0
    _opacity = 0.45
    _center = Vector2.ZERO
    _pivot = Vector2.ZERO
    _metres_per_pixel = 1.0
    _angle = 0.0
    _first = Vector2.INF
    cancel()
    if had_image:
        changed.emit()


func active() -> bool:
    return _tool != Tool.NONE and is_visible_in_tree()


func cancel() -> void:
    _close_dialog()
    if _job:
        _job.discarded = true
    var redraw := _first.is_finite()
    _first = Vector2.INF
    _tool = Tool.NONE
    _sync()
    if redraw:
        changed.emit()


func _begin(tool: Tool) -> void:
    if _locked or not _texture or _job or not is_visible_in_tree():
        return
    if not _shown or _opacity == 0.0:
        _sync("请先显示底图并提高不透明度")
        return
    _tool = tool
    _first = Vector2.INF
    _sync("选取标定起点" if tool == Tool.SCALE else "选取底图基准点")


func _inside(world: Vector2) -> bool:
    var point := (world - _center).rotated(-_angle).abs() / _metres_per_pixel
    return point.x <= 0.5 * _texture.get_width() + 0.001 and point.y <= 0.5 * _texture.get_height() + 0.001


func pick(world: Vector2) -> void:
    if not active() or not world.is_finite():
        return
    if (_tool == Tool.SCALE or not _first.is_finite()) and not _inside(world):
        _sync("请在底图范围内取点")
        return
    if not _first.is_finite():
        _first = world
        _sync("选取终点，实际距离 %s m" % _distance.text if _tool == Tool.SCALE else "选取目标位置")
        changed.emit()
        return
    if _tool == Tool.SCALE:
        var distance := _first.distance_to(world)
        if distance < 0.00001:
            _sync("请另选一个终点")
            return
        var ratio := _metres / distance
        _metres_per_pixel *= ratio
        _center = _first + (_center - _first) * ratio
        _pivot = _first
    else:
        _center += world - _first
        _pivot = world
    cancel()


func paint(canvas: Control, scale: float, offset: Vector2) -> void:
    if not _texture or not _shown or _opacity <= 0.0:
        return
    var extent := _texture.get_size() * (_metres_per_pixel * scale)
    canvas.draw_set_transform(offset + _center * scale, _angle)
    canvas.draw_texture_rect(_texture, Rect2(-extent * 0.5, extent), false, Color(Color.WHITE, _opacity))
    canvas.draw_set_transform(Vector2.ZERO, 0.0)
    if active() and _first.is_finite():
        var anchor := offset + _first * scale
        canvas.draw_circle(anchor, 6, Style.IVORY, true, -1, true)
        canvas.draw_circle(anchor, 5, Style.ORANGE, false, 2, true)
