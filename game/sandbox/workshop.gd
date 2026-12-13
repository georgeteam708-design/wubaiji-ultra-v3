extends Node3D
## Local sandbox. No physics bodies, show controls, or device output.
signal closed
signal notice(text: String)

const Models := preload("res://sandbox/models.gd")
const Storage := preload("res://sandbox/storage.gd")
const Bar := preload("res://sandbox/bar.gd")
const Inspector := preload("res://sandbox/inspector.gd")
const Selection := preload("res://sandbox/selection.gd")
const Footprints := preload("res://sandbox/footprints.gd")
const Thumbnails := preload("res://sandbox/thumbnails.gd")
const Arrangement := preload("res://sandbox/arrangement.gd")
const Guide := preload("res://sandbox/guide.gd")
const Draft := preload("res://sandbox/draft.gd")
const Grid := preload("res://sandbox/metric_grid.gd")
const Batch := preload("res://sandbox/batch_preview.gd")
const TILES := Footprints.TILES
const STROKE_LIMIT := 96
const ROOT_THREE := Footprints.SQRT3

var _models := Models.new()
var _store := Storage.new()
var _history := UndoRedo.new()
var _camera: Camera3D
var _water := 0.0
var _items: Array = []
var _bodies: Array[Node3D] = []
var _entries: Array[Dictionary] = []
var _bar: Bar
var _layer: CanvasLayer
var _ghost: Node3D
var _key := ""
var _yaw := 0.0
var _size := 1.0
var _snap := true
var _active := false
var _pointer := Vector2(-1, -1)
var _dirty := false
var _blocked := ""
var _drawing := false
var _before: Array = []
var _last := Vector3.ZERO
var _stroke_count := 0
var _sites := Footprints.new()
var _inspector: Inspector
var _marker: Selection
var _details := false
var _studio: Thumbnails
var _layout: Arrangement
var _guide: Guide
var _last_hit := Vector3.INF
var _last_view := Transform3D.IDENTITY
var _last_projection := Projection()
var _last_size := Vector2.ZERO
var _copies: Array[Node3D] = []
var _arc: Array[Vector3] = []
var _editing := false
var _draft: Draft
var _grid: Grid
var _grid_on := true
var _pending := {}
var _batch: Batch
var _selected := -1
var _moving := false
var _origin := Vector2.ZERO
var _offset := Vector3.ZERO
var _bounds: Dictionary[String, AABB] = {}


func _init() -> void:
    set_process(false)
    set_process_unhandled_input(false)
    _history.max_steps = 96


func setup(camera: Camera3D, water_y: float, content_root: String, save_id: String,
        face: Font, world_key := "") -> void:
    set_active(false)
    _clear_models()
    _history.clear_history()
    _camera = camera
    _water = water_y
    var parts := save_id.rsplit("/", true, 2)
    if world_key.is_empty():
        world_key = parts[1] if parts.size() == 3 else save_id
    _models.setup(content_root, world_key)
    _entries = _models.catalog()
    _bounds.clear()
    _store.setup(save_id)
    _key = ""
    _editing = false
    _dirty = false
    _snap = true
    _pointer = Vector2(-1, -1)
    if not _layer:
        _layer = CanvasLayer.new()
        _layer.name = "WorkshopHUD"
        _layer.layer = 4
        _layer.visible = false
        add_child(_layer)
        _grid = Grid.new()
        add_child(_grid)
        _batch = Batch.new()
        add_child(_batch)
        _draft = Draft.new()
        _layer.add_child(_draft)
        _draft.changed.connect(_draft_changed)
        _draft.apply.connect(_action.bind("apply"))
        _draft.notice.connect(notice.emit)
        _marker = Selection.new()
        _guide = Guide.new()
        _layer.add_child(_guide)
        _guide.hide()
        _marker.visible = false
        _layer.add_child(_marker)
        _bar = Bar.new()
        _layer.add_child(_bar)
        _studio = Thumbnails.new()
        add_child(_studio)
        _bar.page_changed.connect(_request_page)
        _studio.ready_image.connect(_bar.set_thumbnail)
        _layout = Arrangement.new()
        _layout.visible = false
        _layer.add_child(_layout)
        _layout.changed.connect(_layout_changed)
        _layout.command.connect(_action)
        _studio.ready_image.connect(_image_ready)
        _bar.picked.connect(select)
        _bar.action.connect(_action)
        _bar.adjusted.connect(_adjust)
        _inspector = Inspector.new()
        _inspector.visible = false
        _layer.add_child(_inspector)
        _inspector.changed.connect(_change)
        _inspector.action.connect(_action)
    _studio.setup(_model, _bounds, content_root)
    _bar.setup(face, _entries)
    _inspector.setup(face)
    _marker.setup(face)
    _layout.setup(face)
    _grid.setup(camera, water_y, face)
    _draft.setup(camera, water_y, face, _layout, _batch, _pose)
    var saved := _store.load_items()
    _pending = _store.draft
    _blocked = _store.last_error
    if _pending and not _models.is_device(_pending.key):
        _blocked = "草稿设备暂不可用，原存档已保留。"
        _pending = {}
    if _blocked.is_empty() and not _replace(saved):
        _blocked = "沙盘模型暂不可用，原存档已保留。"
    if not _blocked.is_empty():
        notice.emit(_blocked)
    _sync()


func _request_page(keys: Array) -> void:
    if _active:
        _studio.request(keys)


func _image_ready(key: String, image: Texture2D) -> void:
    if key == _key and _ghost and _models.is_device(key):
        _layout.sync(true, _models.title(key), image, _bounds[key].size, _yaw, _size)


func _layout_changed() -> void:
    if _draft.points.size():
        _dirty = true
    _yaw = _layout.yaw()
    _size = _layout.factor()
    _sync()


func _draft_changed() -> void:
    _dirty = true
    _sync()


var _entrance:Tween

func set_active(value: bool) -> void:
    if _active == value or not _bar:
        return
    _active = value
    set_process(value)
    set_process_unhandled_input(value)
    _layer.visible = value
    _grid.set_active(value and _grid_on)
    if _entrance: _entrance.kill()
    if value:
        _entrance=create_tween().set_parallel().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT)
        _entrance.tween_property(_bar,"modulate:a",1.0,0.20).from(0.0)
        _entrance.tween_property(_bar,"scale",Vector2.ONE,0.28).from(Vector2(0.985,0.94))
        _request_page(_bar.visible_keys())
        if _pending:
            select(_pending.key)
            _layout.restore_draft(_pending)
            _layout_changed()
            _draft.resume(_pending)
            _pending = {}
        elif _editing:
            _sync()
        else:
            var initial := "jet_oase" if _models.has_item("jet_oase") else str(_entries[0].key)
            select(initial if _key.is_empty() else _key)
        if not _blocked.is_empty():
            notice.emit(_blocked)
    else:
        _studio.stop()
        _finish()
        _pending = _draft.snapshot()
        _pointer = Vector2(-1, -1)
        if _dirty:
            save()
        _drop_ghost()


func _exit_tree() -> void:
    if _studio:
        _studio.stop()
    if (_dirty or _drawing or _moving) and _blocked.is_empty():
        _store.save_items(_items, _draft.snapshot() if _active else _pending)
    _models.clear()


func serialize() -> Array:
    return _items.duplicate(true)


func restore(items: Array) -> bool:
    var clean := _store.validate(items)
    if not _store.last_error.is_empty():
        notice.emit(_store.last_error)
        return false
    if not _replace(clean):
        notice.emit("有模型无法载入，沙盘未改变。")
        return false
    _before = []
    _drawing = false
    _pending = {}
    _draft.reset()
    _history.clear_history()
    _dirty = true
    _sync()
    return true


func save() -> bool:
    _finish()
    if not _blocked.is_empty():
        notice.emit(_blocked)
        return false
    if not _store.save_items(_items, _draft.snapshot() if _active else _pending):
        notice.emit(_store.last_error)
        return false
    _dirty = false
    notice.emit("本地沙盘已保存 · %d 件" % _items.size())
    return true


func _clear_models() -> void:
    for body in _bodies:
        remove_child(body)
        body.queue_free()
    _items = []
    _bodies.clear()
    _sites.clear()
    _selected = -1
    _moving = false


func _replace(rows: Array) -> bool:
    # Prepare all nodes off-tree before replacing even one existing object.
    var fresh: Array[Node3D] = []
    for row: Dictionary in rows:
        var model := _model(row.key)
        if not model:
            for pending in fresh:
                pending.free()
            return false
        fresh.append(model)
    _clear_models()
    _items = rows.duplicate()
    _bodies = fresh
    for model in fresh:
        add_child(model)
    _align_all()
    return true


func _model(key: String) -> Node3D:
    return _models.measured(key, _bounds)


func _align_all() -> void:
    _sites.clear()
    for i in _items.size():
        _sites.index_item(i, _items[i])
    for i in _items.size():
        _align(i)


func _align(index: int) -> void:
    var row: Dictionary = _items[index]
    var position_xz := Vector2(row.x, row.z)
    _bodies[index].global_transform = _pose(position_xz, row.key, row.yaw, row.scale)


func _pose(point: Vector2, key: String, yaw: float, factor: float) -> Transform3D:
    var base := Vector3(point.x, _water, point.y)
    if key not in TILES and key != "bridge":
        base.y += _sites.height(point)
    return Transform3D(Basis(Vector3.UP, deg_to_rad(yaw)).scaled(Vector3.ONE * factor), base)


func _drop_ghost() -> void:
    _draft.reset()
    _guide.hide()
    _arc.clear()
    _copy_preview(0)
    if _ghost:
        remove_child(_ghost)
        _ghost.queue_free()
        _ghost = null


func _copy_preview(count: int) -> void:
    while _copies.size() > count:
        var extra: Node3D = _copies.pop_back()
        remove_child(extra)
        extra.queue_free()
    while _copies.size() < count:
        var extra := _ghost.duplicate() as Node3D
        _copies.append(extra)
        add_child(extra)


func select(key: String) -> void:
    if _active and _ghost and not _editing and _key == key:
        return
    _finish()
    if key != "" and not _models.has_item(key):
        notice.emit("没有这个建造项目。")
        return
    _drop_ghost()
    _editing = false
    _selected = -1
    if key != _key:
        _yaw = 0.0
        _size = 1.0
    _key = key
    if _active and key != "":
        _ghost = _model(key)
        if _ghost:
            Models.preview(_ghost, Bar.ORANGE)
            add_child(_ghost)
        else:
            _key = ""
            notice.emit("模型未就绪，请检查场景资源。")
    _sync()


func _sync() -> void:
    if _bar:
        _bar.sync("@edit" if _editing else _key, _items.size(), _yaw, _size, _snap,
            _history.has_undo() or _draft.can_undo(), _history.has_redo() or _draft.can_redo(), _grid_on)
        _marker.visible = _selected >= 0
        if _selected < 0:
            _details = false
        _inspector.visible = _details
        var device := _ghost != null and _models.is_device(_key)
        _layout.set_item(_key)
        _layout.sync(device, _models.title(_key), _studio.get_image(_key),
            _bounds[_key].size if device else Vector3.ZERO, _yaw, _size)
        _draft.configure(_key, _ghost, device)
        _arc = _layout.offsets()
        _copy_preview(maxi(0, _arc.size() - 1))
        if _selected >= 0:
            var row: Dictionary = _items[_selected]
            _marker.sync(row)
            _inspector.sync(_models.title(row.key), row)
            _follow_selection()
    _last_hit = Vector3.INF
    _preview()


func _process(_delta: float) -> void:
    # Camera inertia moves the intersection even with a stationary pointer.
    if (_drawing or _moving or _draft.dragging) and get_viewport().gui_get_hovered_control() != null:
        _finish()
    _follow_selection()
    _preview()


func _follow_selection() -> void:
    if _selected >= 0 and is_instance_valid(_camera):
        _marker.follow(_camera, _bodies[_selected], _bounds[_items[_selected].key], _bar._dock.position.y)
        if _details:
            _inspector.visible = _marker.in_view()
            _inspector.position = _marker.details_position(_inspector.size)


func _preview() -> void:
    if not _ghost:
        return
    var hit := _point(_pointer)
    if _draft.mode:
        _draft.follow(hit)
        if _draft.points.size():
            _ghost.hide()
            _guide.hide()
            return
    var valid := hit.is_finite() and is_processing_unhandled_input()
    if not valid:
        _guide.hide()
        if not _ghost.visible:
            return
    else:
        var view := _camera.get_camera_transform()
        var projection := _camera.get_camera_projection()
        var extent := get_viewport().get_visible_rect().size
        if _ghost.visible and hit == _last_hit and _last_view == view and _last_projection == projection \
                and extent == _last_size:
            return
        _last_hit = hit
        _last_view = view
        _last_projection = projection
        _last_size = extent
    for i in _copies.size() + 1:
        var part := _ghost if i == 0 else _copies[i - 1]
        part.visible = valid
        if valid:
            var d := Vector3(0, _yaw, 0) if _arc.is_empty() else _arc[i]
            part.global_transform = _pose(Vector2(hit.x + d.x, hit.z + d.z), _key, d.y, _size)
    if valid and _models.is_device(_key) and not _draft.mode:
        _guide.follow(_camera, _ghost, _copies)
    else:
        _guide.hide()


func _valid_pointer(point: Vector2) -> bool:
    return _active and is_inside_tree() and is_instance_valid(_camera) and _camera.is_inside_tree() \
        and point.y >= Bar.HUD and get_viewport().get_visible_rect().has_point(point) \
        and get_viewport().gui_get_hovered_control() == null


func _point(point: Vector2, raw := false) -> Vector3:
    if not _valid_pointer(point):
        return Vector3.INF
    var origin := _camera.project_ray_origin(point)
    var ray := _camera.project_ray_normal(point)
    var hit: Variant = Plane(Vector3.UP, _water).intersects_ray(origin, ray)
    if hit == null or origin.distance_to(hit) > _camera.far:
        return Vector3.INF
    if not raw and _key not in TILES and _key != "bridge":
        hit = _sites.on_surface(hit, ray)
    return _snapped(hit, _key, _size) if _snap and not raw else hit


func _snapped(hit: Vector3, key: String, factor: float) -> Vector3:
    if _models.is_device(key):
        return Vector3(snappedf(hit.x, 0.5), _water, snappedf(hit.z, 0.5))
    return Footprints.snap_tile(hit, _water, key, factor)


func _begin(point: Vector3) -> void:
    _finish()
    if not _arc.is_empty():
        _place_arc(point)
        return
    _before = _items.duplicate()
    _drawing = true
    _stroke_count = 0
    _last = point
    _stamp(point)
    if _key not in TILES and _key != "tree":
        _finish()


func _place_arc(point: Vector3) -> void:
    var arc_rows: Array[Dictionary] = []
    for offset in _arc:
        var row := {"key": _key, "x": point.x + offset.x, "z": point.z + offset.z,
            "yaw": offset.y, "scale": _size}
        arc_rows.append(row)
    _commit_layout(arc_rows)


func _commit_layout(arc_rows: Array[Dictionary]) -> void:
    if arc_rows.is_empty():
        notice.emit("布置点不足。")
        return
    if _items.size() + arc_rows.size() > Storage.LIMIT or _draft.overflow:
        notice.emit("空间不足 · 最多 %d 件" % Storage.LIMIT)
        return
    var seen := {}
    for row in arc_rows:
        var at := Vector2(row.x,row.z)
        if seen.has(at) or not _available(row):
            notice.emit("曲线超出范围或位置已占用。")
            return
        seen[at] = true
    var previous := _items.duplicate()
    for row in arc_rows:
        if not _put(row, -1):
            _replay(previous)
            return
    _draft.clear_points(false)
    _record(previous, "曲线布置")


func _drag(hit: Vector3) -> void:
    var step := (Models.TILE_RADIUS * 1.48 if _key in TILES else 2.0) * _size
    var distance := _last.distance_to(hit)
    if distance < step:
        return
    var from := _last
    var steps := mini(ceili(distance / step) if _snap else floori(distance / step), STROKE_LIMIT)
    for i in range(1, steps + 1):
        var sample_point := from.move_toward(hit, step * i)
        var snapped_point := _snapped(sample_point, _key, _size) if _snap else sample_point
        if snapped_point != _last:
            _stamp(snapped_point)
            _last = snapped_point
        if not _drawing:
            break


func _stamp(point: Vector3) -> void:
    if absf(point.x) > 10000 or absf(point.z) > 10000:
        _finish()
        notice.emit("超出建造范围。")
        return
    if _stroke_count >= STROKE_LIMIT:
        _finish()
        return
    var row := {"key": _key, "x": point.x, "z": point.z, "yaw": _yaw, "scale": _size}
    var slot := _sites.slot(_key, Vector2(point.x, point.z))
    if slot >= 0 and _items[slot] == row:
        return
    if slot == -1 and _items.size() >= Storage.LIMIT:
        _finish()
        notice.emit("沙盘已满 · 最多 %d 件" % Storage.LIMIT)
        return
    if not _put(row, slot):
        _finish()
        return
    _stroke_count += 1


func _put(row: Dictionary, slot: int) -> bool:
    var body := _model(row.key)
    if not body:
        return false
    add_child(body)
    if slot < 0:
        slot = _items.size()
        _items.append({})
        _bodies.append(body)
    else:
        _remove_body(slot)
        _bodies[slot] = body
    _update_row(slot, row)
    return true


func _update_row(index: int, row: Dictionary) -> void:
    var old: Dictionary = _items[index]
    var affected := {}
    if not old.is_empty():
        if old.key in TILES:
            _sites.dependents(old, affected)
        _sites.index_item(index, old, true)
    _items[index] = row
    _sites.index_item(index, row)
    _last_hit = Vector3.INF
    _align(index)
    if row.key in TILES:
        _sites.dependents(row, affected)
    for other: int in affected:
        _align(other)


func _remove_body(index: int) -> void:
    var body := _bodies[index]
    remove_child(body)
    body.queue_free()


func _pick() -> int:
    if not _valid_pointer(_pointer):
        return -1
    var eye := _camera.project_ray_origin(_pointer)
    var ray := _camera.project_ray_normal(_pointer)
    var closest := _camera.far
    var target := -1
    for i in _bodies.size():
        var inverse := _bodies[i].global_transform.affine_inverse()
        var box := _bounds[str(_items[i].key)]
        var local: Variant = box.intersects_ray(inverse * eye, inverse.basis * ray)
        if local != null:
            var distance := eye.distance_to(_bodies[i].global_transform * local)
            if distance <= closest:
                target = i
                closest = distance
    return target


func _pick_and_move() -> void:
    _finish()
    if not _valid_pointer(_pointer):
        return
    var tool := _marker.hit(_pointer)
    if tool in ["details", "duplicate", "delete"]:
        _action(tool)
        return
    if tool.is_empty():
        _details = false
        _selected = _pick()
        _sync()
        tool = "move"
    if _selected < 0:
        return
    var point := _point(_pointer, true)
    if point.is_finite() or tool != "move":
        _marker.begin(tool, _pointer)
        _origin = _pointer
        _offset = _bodies[_selected].global_position - point
        _before = _items.duplicate()
        _moving = true


func _move(point: Vector3) -> void:
    if _pointer.distance_squared_to(_origin) < 16.0 and _before[_selected] == _items[_selected]:
        return
    var row := _marker.transformed(_before[_selected], _pointer, _snap)
    if _marker.active == "move":
        var hit := point + _offset
        if _snap:
            hit = _snapped(hit, row.key, row.scale)
        row.x = hit.x
        row.z = hit.z
    if _items[_selected] != row and _available(row, _selected):
        _update_row(_selected, row)
        _sync()


func _available(row: Dictionary, except_index := -1) -> bool:
    if absf(row.x) > 10000 or absf(row.z) > 10000:
        return false
    var existing := _sites.slot(row.key, Vector2(row.x, row.z))
    return existing < 0 or existing == except_index


func _duplicate_selection() -> void:
    if _selected < 0:
        return
    if _items.size() >= Storage.LIMIT:
        notice.emit("沙盘已满 · 最多 %d 件" % Storage.LIMIT)
        return
    var source: Dictionary = _items[_selected]
    var row := source.duplicate()
    var gap := ROOT_THREE * Models.TILE_RADIUS * float(row.scale)
    if _models.is_device(row.key):
        gap = ceilf(maxf(0.5, _bounds[row.key].size.z * float(row.scale) + 0.2) * 2.0) / 2.0
    for i in range(1, Storage.LIMIT + 1):
        row.z = source.z + gap * i * (1.0 if float(source.z) <= 0 else -1.0)
        if _available(row):
            var previous := _items.duplicate()
            if _put(row, -1):
                _selected = _items.size() - 1
                _record(previous, "复制")
            return
    notice.emit("没有可用位置。")


func _change(field: String, value: float) -> void:
    if _selected < 0 or not is_finite(value) or field not in Inspector.FIELDS:
        return
    _finish()
    var row: Dictionary = _items[_selected].duplicate()
    row[field] = wrapf(value, 0.0, 360.0) if field == "yaw" else value
    if row.scale < 0.25 or row.scale > 4.0 or not _available(row, _selected):
        notice.emit("位置已占用或数值超出范围。")
        _sync()
        return
    if row != _items[_selected]:
        var previous := _items.duplicate()
        _update_row(_selected, row)
        _record(previous, "调整")
    else:
        _sync()


func _adjust(code: Key, reverse: bool) -> void:
    _finish()
    var row: Dictionary = _items[_selected] if _selected >= 0 else {
        "key": _key, "yaw": _yaw, "scale": _size}
    var field := "yaw" if code == KEY_R else "scale"
    var value: float
    if field == "yaw":
        var step := 60.0 if row.key in TILES and _snap else 15.0
        value = wrapf(row.yaw + (-step if reverse else step), 0.0, 360.0)
    else:
        value = clampf(row.scale + (0.25 if code == KEY_BRACKETRIGHT else -0.25), 0.25, 4.0)
    if _selected >= 0:
        _change(field, value)
    else:
        row[field] = value
        _yaw = row.yaw
        _size = row.scale
        _sync()


func _erase() -> void:
    var target := _selected if _editing else _pick()
    if target < 0:
        return
    _selected = -1
    var previous := _items.duplicate()
    _remove_body(target)
    _bodies.remove_at(target)
    _items.remove_at(target)
    _align_all()
    _record(previous, "移除")


func _finish() -> void:
    if _draft:
        _draft.finish()
    if not _drawing and not _moving:
        return
    var label := "移动" if _moving else "放置"
    if _moving:
        _marker.finish()
    _moving = false
    _drawing = false
    if _before != _items:
        _record(_before, label)
    _before = []


func _record(previous: Array, title: String) -> void:
    # Snapshots only reference immutable rows, never model instances or resources.
    _history.create_action(title)
    _history.add_do_method(_replay.bind(_items.duplicate()))
    _history.add_undo_method(_replay.bind(previous))
    _history.commit_action(false)
    _dirty = true
    _sync()


func _replay(rows: Array) -> void:
    # Keep every unchanged object in the tree, including those after a deletion.
    if _selected >= 0 and (rows.size() != _items.size() or _items[_selected].key != rows[_selected].key):
        _selected = -1
    if rows.size() == _items.size():
        var changed := -1
        for i in rows.size():
            if rows[i] != _items[i]:
                if changed >= 0:
                    changed = -1
                    break
                changed = i
        if changed >= 0 and _items[changed].key == rows[changed].key:
            _update_row(changed, rows[changed])
            _dirty = true
            return
    var available := {}
    for i in _items.size():
        if not available.has(_items[i]):
            available[_items[i]] = []
        available[_items[i]].append(_bodies[i])
    var bodies: Array[Node3D] = []
    for row: Dictionary in rows:
        var body: Node3D
        if available.has(row) and not available[row].is_empty():
            body = available[row].pop_back()
        else:
            body = _model(row.key)
            add_child(body)
        bodies.append(body)
    for group: Array in available.values():
        for spare: Node3D in group:
            remove_child(spare)
            spare.queue_free()
    _items = rows.duplicate()
    _bodies = bodies
    _align_all()
    _dirty = true


func undo() -> void:
    _finish()
    if _draft.history(false):
        return
    if _history.has_undo():
        _history.undo()
        _sync()


func redo() -> void:
    _finish()
    if _draft.history(true):
        return
    if _history.has_redo():
        _history.redo()
        _sync()


func _action(command: String) -> void:
    _finish()
    match command:
        "grid":
            _grid_on = not _grid_on
            _grid.set_active(_grid_on and _active)
            _sync()
        "apply": _commit_layout(_draft.rows())
        "clear": _draft.clear_points()
        "edit":
            if _editing:
                select(_key if _key != "" else _entries[0].key)
            else:
                _drop_ghost()
                _editing = true
                _sync()
        "details":
            _details = not _details
            _sync()
        "done":
            _details = false
            _sync()
        "duplicate": _duplicate_selection()
        "delete": _erase()
        "undo": undo()
        "redo": redo()
        "save": save()
        "close":
            set_active(false)
            closed.emit()
        "snap":
            _snap = not _snap
            _sync()
            notice.emit("吸附 · 地形六角格，设备半米格" if _snap else "自由放置")


func _unhandled_input(event: InputEvent) -> void:
    if not _active or not is_processing_unhandled_input():
        return
    if event is InputEventKey:
        if _draft.on_key(event) or _bar.shortcut(event, _selected >= 0, _ghost != null or _selected >= 0):
            get_viewport().set_input_as_handled()
        return
    if not event is InputEventMouse:
        return
    _pointer = event.position
    if _draft.mode and _draft.on_pointer(event, _point(_pointer)):
        get_viewport().set_input_as_handled()
        return
    if event.button_mask & (MOUSE_BUTTON_MASK_RIGHT | MOUSE_BUTTON_MASK_MIDDLE):
        _finish()
        return
    if event is InputEventMouseMotion:
        if _selected >= 0:
            _marker.hover(_pointer)
        if _drawing or _moving:
            var point := _point(_pointer, _moving)
            var needs_plane := _drawing or _marker.active == "move"
            if not (event.button_mask & MOUSE_BUTTON_MASK_LEFT) or (needs_plane and not point.is_finite()):
                _finish()
            elif _moving:
                _move(point)
            else:
                _drag(point)
        return
    if not event is InputEventMouseButton or event.button_index != MOUSE_BUTTON_LEFT:
        return
    if not _ghost and not _editing:
        return
    if not event.pressed:
        _finish()
    elif _editing or (event.shift_pressed and _pick() >= 0):
        if not _editing:
            _action("edit")
        _pick_and_move()
        if event.double_click and _selected >= 0:
            _action("details")
    else:
        var point := _point(_pointer)
        if point.is_finite():
            _begin(point)
        else:
            notice.emit("超出建造范围。")
    get_viewport().set_input_as_handled()


func _notification(what: int) -> void:
    if what == NOTIFICATION_PREDELETE and is_instance_valid(_history):
        _history.free()
        return
    if what in [NOTIFICATION_WM_WINDOW_FOCUS_OUT, NOTIFICATION_WM_MOUSE_EXIT, NOTIFICATION_DISABLED]:
        _pointer = Vector2(-1, -1)
        _finish()
