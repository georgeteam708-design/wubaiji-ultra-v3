extends Control
## A pending layout owns its control points until the operator commits a single placement transaction.
const Math := preload("res://sandbox/layout_math.gd")
const Bar := preload("res://sandbox/bar.gd")
const Storage := preload("res://sandbox/storage.gd")
const Grid := preload("res://sandbox/metric_grid.gd")
const Footprints := preload("res://sandbox/footprints.gd")
const MAX_POINTS := 128

signal changed
signal apply
signal notice(text: String)

var mode := ""
var points := PackedVector2Array()
var slots: Array[Vector3] = []
var dragging := false
var overflow := false
var conflicts := PackedInt32Array()
var _sites: Footprints
var _remaining := Storage.LIMIT
var _undo: Array[Dictionary] = []
var _redo: Array[Dictionary] = []
var _before := {}
var _adjusting := false
var _control := -1
var _pressed := Vector2.ZERO
var _last := Vector2.ZERO
var _drawing := false
var _camera: Camera3D
const Layout := preload("res://sandbox/arrangement.gd")
var _layout: Layout
var _face: Font
var _water: float
var _pose: Callable
var _batch: Node3D
var _shape := PackedVector2Array()
var _pins := PackedVector2Array()
var _marks := PackedVector2Array()
var _line := PackedVector2Array()
var _frames: Array[Transform3D] = []
var _view := Transform3D.IDENTITY
var _projection := Projection()
var _area := Vector2.ZERO
var _key := ""
var _params := {}
var _paused := {}
var _length := 0.0
var _step := 0.0
var _hover := Vector3.INF
var _hover_pixel := Vector2.INF


func setup(camera: Camera3D, water_y: float, face: Font, panel: Control,
        batch: Node3D, pose: Callable, sites: Footprints = null) -> void:
    mouse_filter = MOUSE_FILTER_IGNORE
    set_anchors_and_offsets_preset(PRESET_FULL_RECT)
    _camera = camera
    _water = water_y
    _face = face if face else ThemeDB.fallback_font
    _layout = panel
    _batch = batch
    _pose = pose
    _sites = sites
    reset()


func reset() -> void:
    _paused.clear()
    _reset_active()


func suspend() -> void:
    if not mode:
        return
    finish()
    if not points.is_empty() or can_undo() or can_redo():
        # Keep only value data. The ghost, GPU batches and projected pins can be released.
        _paused[mode] = {"points":points.duplicate(), "settings":_params.duplicate(),
            "undo":_undo.duplicate(), "redo":_redo.duplicate()}
    _reset_active()


func _reset_active() -> void:
    mode = ""
    _key = ""
    points.clear()
    slots.clear()
    conflicts.clear()
    overflow = false
    _params.clear()
    _undo.clear()
    _redo.clear()
    dragging = false
    _adjusting = false
    _before = {}
    _hover = Vector3.INF
    _pins.clear()
    _marks.clear()
    _line.clear()
    _shape.clear()
    _frames.clear()
    _batch.clear()
    hide()


func configure(key: String, source: Node3D, available: bool, remaining := Storage.LIMIT) -> void:
    _remaining = remaining
    var next: String = _layout.mode() if available else ""
    if next not in ["circle", "path"]:
        suspend()
        return
    if mode != next:
        suspend()
        mode = next
        if _paused.has(mode):
            var state: Dictionary = _paused[mode]
            _paused.erase(mode)
            points = state.points
            _undo.assign(state.undo)
            _redo.assign(state.redo)
            _layout.restore_draft(state.settings)
    if _key != key:
        _key = key
        _batch.set_source(source)
        show()
        _rebuild()
        return
    var values := _settings()
    if values != _params:
        if not points.is_empty() and not dragging and not _adjusting:
            _remember({"points": points.duplicate(), "settings": _params})
        _rebuild()


func _settings() -> Dictionary:
    return {"key":_key, "mode":mode, "radius":_layout.radius(), "count":_layout.count(),
        "gap":_layout.gap(), "smooth":_layout.smooth(), "yaw":_layout.yaw(), "scale":_layout.factor()}


func snapshot() -> Dictionary:
    if mode.is_empty() or points.is_empty():
        return {}
    return _encode(_settings(), points)


func _encode(settings: Dictionary, knots: PackedVector2Array) -> Dictionary:
    var data := settings.duplicate()
    data.points = []
    for p in knots:
        data.points.append([p.x, p.y])
    return data


func paused_modes() -> Array:
    return _paused.keys()


func discard_recalled(data: Dictionary) -> void:
    var state: Dictionary = _paused.get(data.mode, {})
    if state and _encode(state.settings, state.points) == data:
        _paused.erase(data.mode)


func paused_data(active: Dictionary) -> Dictionary:
    var sketches := {}
    for name_: String in _paused:
        var state: Dictionary = _paused[name_]
        if name_ != active.get("mode", "") and not state.points.is_empty():
            sketches[name_] = _encode(state.settings, state.points)
    return sketches


func load_paused(sketches: Dictionary) -> void:
    for name_: String in sketches:
        var settings: Dictionary = sketches[name_].duplicate()
        var knots := PackedVector2Array()
        for point in settings.points:
            knots.append(Vector2(point[0], point[1]))
        settings.erase("points")
        _paused[name_] = {"settings":settings, "points":knots, "undo":[], "redo":[]}


func resume(data: Dictionary) -> void:
    points.clear()
    _undo.clear()
    _redo.clear()
    for p in data.points:
        points.append(Vector2(p[0],p[1]))
    _rebuild()


func on_key(event: InputEventKey) -> bool:
    if mode.is_empty() or not event.pressed or event.echo:
        return false
    match event.keycode:
        KEY_ENTER, KEY_KP_ENTER:
            finish()
            apply.emit()
        KEY_BACKSPACE:
            finish()
            history(false)
        KEY_DELETE:
            finish()
            clear_points()
        _: return false
    return true


func on_pointer(event: InputEventMouse, hit: Vector3) -> bool:
    if mode.is_empty() or event.button_mask & (MOUSE_BUTTON_MASK_MIDDLE | MOUSE_BUTTON_MASK_RIGHT):
        finish()
        return false
    if event is InputEventMouseMotion and dragging:
        if event.button_mask & MOUSE_BUTTON_MASK_LEFT:
            move(event.position,hit)
        else:
            finish()
        return true
    if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT:
        if event.pressed:
            press(event.position,hit,event.double_click,event.ctrl_pressed)
        else:
            finish()
        return true
    return false


func rows() -> Array[Dictionary]:
    var result: Array[Dictionary] = []
    for slot in slots:
        result.append({"key": _key,"x":slot.x,"z":slot.z,"yaw":slot.y,"scale":_layout.factor()})
    return result


func can_undo() -> bool:
    return not _undo.is_empty()


func can_redo() -> bool:
    return not _redo.is_empty()


func _snapshot() -> Dictionary:
    return {"points": points.duplicate(), "settings": _settings()}


func start_adjustment() -> void:
    finish()
    if not points.is_empty():
        _before = _snapshot()
        _adjusting = true


func history(redo: bool) -> bool:
    var stack := _redo if redo else _undo
    if stack.is_empty():
        return false
    var other := _undo if redo else _redo
    other.append(_snapshot())
    var data: Dictionary = stack.pop_back()
    points = data.points
    _layout.restore_draft(data.settings)
    _rebuild()
    changed.emit()
    return true


func clear_points(record := true) -> void:
    if points.is_empty():
        return
    if record:
        _before = _snapshot()
    points.clear()
    _rebuild()
    if record:
        _record()
    else:
        _undo.clear()
        _redo.clear()
        dragging = false


func _remember(previous: Dictionary) -> void:
    if _undo.size() == 96:
        _undo.pop_front()
    _undo.append(previous)
    _redo.clear()


func _record() -> void:
    if _snapshot() != _before:
        _remember(_before)
        changed.emit()
    _before = {}


func _find_pin(pixel: Vector2) -> int:
    var best := 14.0
    var found := -1
    for i in _pins.size():
        var distance := pixel.distance_to(_pins[i])
        if distance < best:
            best = distance
            found = i
    return found


func press(pixel: Vector2, hit: Vector3, twice: bool, remove: bool) -> void:
    if not hit.is_finite():
        return
    finish()
    var p := Vector2(hit.x,hit.z)
    var pick := _find_pin(pixel)
    if twice and not points.is_empty():
        apply.emit()
        return
    if maxf(absf(p.x), absf(p.y)) > 10000 and pick < 0:
        notice.emit("超出建造范围")
        return
    _before = _snapshot()
    if remove and pick >= 0:
        points.remove_at(0 if mode == "circle" else pick)
        _rebuild()
        _record()
        return
    _pressed = pixel
    _last = pixel
    _drawing = false
    dragging = true
    if mode == "circle":
        _control = 0 if pick == 0 else 1
        if points.is_empty():
            points.append(p)
        elif pick < 0:
            _radius(p)
    elif pick >= 0:
        _control = pick
    elif points.size() < MAX_POINTS:
        _drawing = true
        _control = points.size()
        points.append(p)
    else:
        dragging = false
        notice.emit("控制点上限 %d" % MAX_POINTS)
    _rebuild()


func _radius(point: Vector2) -> void:
    _layout.set_radius(clampf(snappedf(points[0].distance_to(point),0.01),0.5,1000.0))


func move(pixel: Vector2, hit: Vector3) -> void:
    if not dragging or not hit.is_finite() or pixel.distance_squared_to(_pressed) < 9:
        return
    var p := Vector2(hit.x,hit.z)
    if maxf(absf(p.x), absf(p.y)) > 10000:
        return
    if mode == "circle" and _control == 1:
        _radius(p)
    elif _drawing:
        if points[-1].is_equal_approx(p) or points.size() >= MAX_POINTS:
            return
        if _control == points.size()-1 or pixel.distance_to(_last) >= 26.0:
            points.append(p)
            _last = pixel
        else:
            points[-1] = p
    else:
        points[_control] = p
    _rebuild()


func finish() -> void:
    if dragging or _adjusting:
        dragging = false
        _adjusting = false
        _record()


func _rebuild() -> void:
    _params = _settings()
    _shape.clear()
    slots.clear()
    _length = 0.0
    _step = _layout.gap()
    if mode == "circle" and not points.is_empty():
        var radius: float = _layout.radius()
        slots = Math.circle(points[0], radius, _layout.count(), _layout.yaw())
        _length = TAU * radius
        _step = 2.0 * radius * sin(PI / slots.size())
        for i in 97:
            _shape.append(points[0] + Vector2.from_angle(TAU*i/96.0)*radius)
    elif mode == "path" and points.size() >= 2:
        var sample := Math.sample_path(points, _step, _layout.smooth(), Storage.LIMIT + 1)
        _shape = sample.line
        _length = sample.length
        slots = sample.poses
        for i in slots.size():
            slots[i].y = wrapf(slots[i].y + _layout.yaw(),0.0,360.0)
    var amount := slots.size()
    if mode == "path" and amount > Storage.LIMIT:
        amount = maxi(amount, floori(_length / _step) + 1)
    overflow = amount > _remaining
    _frames.clear()
    conflicts.clear()
    var seen := {}
    for i in slots.size():
        var slot := slots[i]
        # Use identical cardinal coordinates for occupancy, rendering and JSON.
        if absf(slot.x) < 1e-9:
            slot.x = 0.0
        if absf(slot.z) < 1e-9:
            slot.z = 0.0
        slots[i] = slot
        var at := Vector2(slot.x, slot.z)
        if seen.has(at) or (_sites and not _sites.available(_key, at)):
            conflicts.append(i)
        seen[at] = true
        _frames.append(_pose.call(at, _key, slot.y, _layout.factor()))
    var issue := ""
    if overflow:
        issue = "需 %d 件 · 余 %d 件" % [amount, _remaining]
    elif not conflicts.is_empty():
        issue = "%d 件 · %d 处重合或越界" % [amount, conflicts.size()]
    _layout.summary(amount, _length, _step, points.size(), issue)
    _batch.show_poses(_frames)
    _area = Vector2.ZERO
    follow(_hover)


func _pixel(p: Vector2) -> Vector2:
    var pt := Vector3(p.x,_water,p.y)
    return Vector2.INF if _camera.is_position_behind(pt) else _camera.unproject_position(pt)


func follow(hit: Vector3) -> void:
    if not mode:
        return
    var eye := _camera.get_camera_transform()
    var project := _camera.get_camera_projection()
    var refresh := size != _area or _view != eye or _projection != project
    if not refresh and hit == _hover:
        return
    _hover = hit
    _hover_pixel = _pixel(Vector2(hit.x,hit.z)) if hit.is_finite() else Vector2.INF
    if refresh:
        _area = size
        _view = eye
        _projection = project
        _pins.clear()
        _line.clear()
        _marks.clear()
        for p in points:
            _pins.append(_pixel(p))
        if mode == "circle" and not slots.is_empty():
            _pins.append(_pixel(Vector2(slots[0].x,slots[0].z)))
        var stride := maxi(1,ceili(_shape.size()/1536.0))
        for i in range(0,_shape.size(),stride):
            _line.append(_pixel(_shape[i]))
        if not _shape.is_empty() and (_shape.size()-1) % stride:
            _line.append(_pixel(_shape[-1]))
        for t in _frames:
            _marks.append(Vector2.INF if _camera.is_position_behind(t.origin) else _camera.unproject_position(t.origin))
    queue_redraw()


func _tag(at: Vector2, label: String) -> void:
    var w := _face.get_string_size(label, HORIZONTAL_ALIGNMENT_LEFT, -1, 13).x + 15.0
    var safe := Grid.label_area(size)
    if w > safe.size.x or at.y < safe.position.y + 11 or at.y > safe.end.y - 11:
        return
    var box := Rect2((at-Vector2(w/2,11)).round(),Vector2(w,22))
    box.position.x = clampf(box.position.x, safe.position.x, safe.end.x - w)
    if _layout.visible and _layout.get_global_rect().intersects(box):
        return
    draw_rect(box,Color(Bar.INK,0.92))
    draw_string(_face,box.position+Vector2(0,16),label,HORIZONTAL_ALIGNMENT_CENTER,w,13,Bar.PAPER)


func _draw() -> void:
    var warm := Color("ff7a25") if not overflow else Color("f4452d")
    if _line.size() > 1 and not _line.has(Vector2.INF):
        draw_polyline(_line, Color(Bar.INK,0.55),5,true)
        draw_polyline(_line, warm,2.4,true)
    if mode == "circle" and _pins.size()==2 and not _pins.has(Vector2.INF):
        draw_dashed_line(_pins[0],_pins[1],Bar.PAPER,1.7,5,true,true)
        _tag(_pins[0].lerp(_pins[1],0.5)-Vector2(0,16),"R %.2f m" % _layout.radius())
    if mode == "path" and not _pins.is_empty() and not dragging and _hover_pixel.is_finite() \
            and _pins[-1].is_finite():
        draw_dashed_line(_pins[-1],_hover_pixel,Bar.PAPER,1.2,6,true,true)
    var area := Rect2(0, Bar.HUD, size.x, size.y - Bar.HUD - Bar.bottom_reserve(size)).grow(-9)
    for p in _marks:
        if area.has_point(p):
            draw_circle(p,4.8,Bar.INK,true,-1,true)
            draw_circle(p,3.6,warm,true,-1,true)
            draw_circle(p,2.0,Bar.PAPER,true,-1,true)
    for i in _pins.size():
        var p := _pins[i]
        if not area.has_point(p):
            continue
        var r := 7 if dragging and _control == i else 5
        draw_rect(Rect2(p-Vector2.ONE*(r+1),Vector2.ONE*(2*r+2)),Bar.INK)
        draw_rect(Rect2(p-Vector2.ONE*r,Vector2.ONE*(2*r)),Bar.PAPER)
        draw_rect(Rect2(p-Vector2(3,3),Vector2(6,6)),warm)
    for index in conflicts:
        var p := _marks[index]
        if area.has_point(p):
            draw_circle(p, 8, Bar.INK, true, -1, true)
            draw_circle(p, 7, Color("d83c20"), true, -1, true)
            for v: Vector2 in [Vector2(3,3), Vector2(-3,3)]:
                draw_line(p - v, p + v, Color.WHITE, 2, true)
    if _hover_pixel.is_finite() and area.has_point(_hover_pixel):
        draw_arc(_hover_pixel,8,0,TAU,20,Bar.PAPER,1.6,true)
        if _pins.is_empty() or dragging:
            _tag(_hover_pixel-Vector2(0,24),"X %.2f   Z %.2f" % [_hover.x,_hover.z])
