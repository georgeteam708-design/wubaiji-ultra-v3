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
var _surface: Control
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
var _recalled := {}
var _redo_layouts: Array[Dictionary] = []
var _batch: Batch
var _selected := -1
var _repeat_from := -1
var _selection_epoch := 0
var _moving := false
var _origin := Vector2.ZERO
var _offset := Vector3.ZERO
var _bounds: Dictionary[String, AABB] = {}


func _init() -> void:
    _history.max_steps = 96


func _ready() -> void:
    set_process(_active)
    set_process_unhandled_input(_active)


func setup(camera: Camera3D, water_y: float, content_root: String, save_id: String,
        face: Font, world_key := "") -> void:
    if not prepare_leave():
        return
    set_active(false)
    _clear_models()
    _history.clear_history()
    _recalled = {}
    _redo_layouts.clear()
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
        _surface = Control.new()
        _surface.mouse_filter = Control.MOUSE_FILTER_IGNORE
        _surface.clip_contents = true
        _layer.add_child(_surface)
        _surface.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
        get_viewport().size_changed.connect(_clip_guides)
        _draft = Draft.new()
        _surface.add_child(_draft)
        _draft.changed.connect(_draft_changed)
        _draft.apply.connect(_action.bind("apply"))
        _draft.notice.connect(notice.emit)
        _marker = Selection.new()
        _guide = Guide.new()
        _surface.add_child(_guide)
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
        _layout.adjustment_started.connect(_draft.start_adjustment)
        _layout.adjustment_finished.connect(_draft.finish)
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
    _draft.setup(camera, water_y, face, _layout, _batch, _pose, _sites)
    _clip_guides()
    var saved := _store.load_items()
    _pending = _store.draft
    _draft.load_paused(_store.paused)
    _blocked = _store.last_error
    if _pending and not _models.is_device(_pending.key):
        _blocked = "草稿设备不可用，已保留原存档"
    if _blocked.is_empty() and not _replace(saved):
        _blocked = "模型加载失败，已保留原存档"
    # The HUD may not be connected yet. Report the issue once on entry.
    _sync()


func _clip_guides() -> void:
    # Keep projection coordinates in viewport space while clipping the drawn lines.
    var bottom := Bar.bottom_reserve(get_viewport().get_visible_rect().size)
    _surface.offset_top = Bar.HUD
    _surface.offset_bottom = -bottom
    for overlay: Control in [_draft, _guide]:
        overlay.offset_top = -Bar.HUD
        overlay.offset_bottom = bottom


func _request_page(keys: Array) -> void:
    if _active:
        _studio.request(keys)


func _image_ready(key: String, image: Texture2D) -> void:
    if key == _key and _ghost and _models.is_device(key):
        _layout.sync(true, _models.title(key), image, _bounds[key].size, _yaw, _size)


func _layout_changed() -> void:
    if _draft.points.size() or _layout.mode() in _draft.paused_modes():
        _dirty = true
    _yaw = _layout.yaw()
    _size = _layout.factor()
    _sync()


func _draft_changed() -> void:
    _dirty = true
    _layout_changed()


var _entrance:Tween

func _restore_on_entry() -> bool:
    # Never start an edit that a protected save would prevent us from leaving.
    if not _blocked.is_empty():
        notice.emit(_blocked)
        return false
    if _pending.is_empty() or _resume_layout(_pending, false):
        return true
    if _dirty:
        # A failed temporary save is retryable, including while hidden.
        notice.emit("草稿模型加载失败，修改尚未保存")
    else:
        _blocked = "草稿模型加载失败，已保留原存档"
        notice.emit(_blocked)
    return false


func set_active(value: bool) -> void:
    if _active == value or not _bar:
        return
    if not value:
        _finish_input()
    _active = value
    if value and not _restore_on_entry():
        _active = false
        closed.emit()
        return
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
            _pending = {}
        elif _editing:
            _sync()
        else:
            var initial := "jet_oase" if _models.has_item("jet_oase") else str(_entries[0].key)
            select(initial if _key.is_empty() else _key)
    else:
        _studio.stop()
        _pending = _draft.snapshot()
        _pointer = Vector2(-1, -1)
        _drop_ghost()
        # A temporary hide may proceed after a failed write. Keep all dirty
        # state in memory and retry before any destructive stage transition.
        if _dirty and not _write_snapshot():
            return


func _exit_tree() -> void:
    if _studio:
        _studio.stop()
    if (_dirty or _drawing or _moving or (_draft and _draft.dragging)) and _blocked.is_empty():
        var active := _draft.snapshot() if _active else _pending
        _store.save_items(_items, active, _draft.paused_data(active))
    _models.clear()


func serialize() -> Array:
    return _items.duplicate(true)


func restore(items: Array) -> bool:
    var clean := _store.validate(items)
    if not _store.last_error.is_empty():
        notice.emit(_store.last_error)
        return false
    if not _replace(clean):
        notice.emit("模型加载失败，沙盘未变")
        return false
    _before = []
    _drawing = false
    _pending = {}
    _recalled = {}
    _redo_layouts.clear()
    _draft.reset()
    _history.clear_history()
    _dirty = true
    _sync()
    return true


func _finish_input() -> void:
    if is_inside_tree() and _layout and _inspector:
        var focus := get_viewport().gui_get_focus_owner()
        if focus is LineEdit and (_layout.is_ancestor_of(focus) or _inspector.is_ancestor_of(focus)):
            focus.release_focus()
    _finish()


## Call before replacing the stage or quitting. Leaves the live tools intact on failure.
func prepare_leave() -> bool:
    _finish_input()
    return not _dirty or _write_snapshot()


func _write_snapshot() -> bool:
    if not _blocked.is_empty():
        notice.emit(_blocked)
        return false
    var active := _draft.snapshot() if _active else _pending
    if not _store.save_items(_items, active, _draft.paused_data(active)):
        notice.emit(_store.last_error)
        return false
    _dirty = false
    return true


func save() -> bool:
    _finish_input()
    if not _write_snapshot():
        return false
    notice.emit("已保存到本地")
    return true


## Share the packaged tree pair and its wind materials with the venue.
## Scenery is owned by the venue and never enters the player's undo stack.
func scenery_tree(factor: float) -> Node3D:
    return _models.placed("tree", _bounds, factor)


func _clear_models() -> void:
    for body in _bodies:
        remove_child(body)
        body.queue_free()
    _items = []
    _bodies.clear()
    _sites.clear()
    _choose_instance(-1)
    _moving = false


func _replace(rows: Array) -> bool:
    # Prepare all nodes off-tree before replacing even one existing object.
    var fresh: Array[Node3D] = []
    for row: Dictionary in rows:
        var model := _models.placed(row.key, _bounds, row.scale)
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
    _draft.suspend()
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


func select(key: String, report_failure := true) -> void:
    if _active and _ghost and not _editing and _key == key:
        return
    _finish()
    if key != "" and not _models.has_item(key):
        if report_failure:
            notice.emit("找不到该模型")
        return
    var next: Node3D
    if _active and not key.is_empty():
        next = _models.ghost(key, _bounds)
        if not next:
            if report_failure:
                notice.emit("模型加载失败，请检查场景资源")
            return
    if _key != key and (_draft.points.size() or _layout.mode() in _draft.paused_modes()):
        _dirty = true
    _drop_ghost()
    _editing = false
    _choose_instance(-1)
    if key != _key:
        _yaw = 0.0
        _size = 1.0
    _key = key
    if next:
        _ghost = next
        Models.preview(_ghost, Bar.ORANGE)
        add_child(_ghost)
    _sync()


func _sync() -> void:
    if _bar:
        _marker.visible = _selected >= 0
        if _selected < 0:
            _details = false
        _inspector.visible = _details
        var device := _ghost != null and _models.is_device(_key)
        _layout.set_item(_key, _items.size())
        _layout.sync(device, _models.title(_key), _studio.get_image(_key),
            _bounds[_key].size if device else Vector3.ZERO, _yaw, _size)
        _draft.configure(_key, _ghost, device, Storage.LIMIT - _items.size())
        _layout.set_paused(_draft.paused_modes())
        if _draft.mode:
            _yaw = _layout.yaw()
            _size = _layout.factor()
        var travel := _can_replay()
        _bar.sync("@edit" if _editing else _key, _items.size(), _yaw, _size, _snap,
            _draft.can_undo() or (travel and _history.has_undo()),
            _draft.can_redo() or (travel and _history.has_redo()), _grid_on)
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
        notice.emit("先选圆心" if _draft.mode == "circle" else "路径至少需要 2 个点")
        return
    if _items.size() + arc_rows.size() > Storage.LIMIT or _draft.overflow:
        var remaining := Storage.LIMIT - _items.size()
        notice.emit("仅余 %d 件" % remaining if remaining > 0 else Storage.LIMIT_ERROR % Storage.LIMIT)
        return
    var seen := {}
    for row in arc_rows:
        var at := Vector2(row.x,row.z)
        if seen.has(at) or not _available(row):
            notice.emit("位置重合或越界")
            return
        seen[at] = true
    var start := _items.size()
    if not _append_layout(arc_rows):
        return
    var layout := _draft.snapshot()
    _draft.clear_points(false)
    _history.create_action("曲线布置")
    _history.add_do_method(_append_layout.bind(arc_rows))
    _history.add_undo_method(_remove_layout.bind(start))
    if layout:
        _history.add_undo_method(_recall_layout.bind(layout))
    _commit_history()


func _append_layout(rows: Array[Dictionary]) -> bool:
    var start := _items.size()
    for row in rows:
        if not _put(row, -1):
            _remove_layout(start)
            return false
    _choose_instance(-1)
    _dirty = true
    return true


func _remove_layout(start: int, keep_selection := false) -> void:
    # Layouts append devices only. A single copied tile can also support older props.
    var affected := {}
    while _items.size() > start:
        var i := _items.size() - 1
        var row: Dictionary = _items.pop_back()
        if row.key in TILES:
            _sites.dependents(row, affected)
        _sites.index_item(i, row, true)
        _remove_body(i)
        _bodies.pop_back()
    for index: int in affected:
        if index < start:
            _align(index)
    if not keep_selection or _selected >= start:
        _choose_instance(-1)
    _last_hit = Vector3.INF
    _dirty = true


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
        notice.emit("超出建造范围")
        return
    if _stroke_count >= STROKE_LIMIT:
        _finish()
        return
    var row := {"key": _key, "x": point.x, "z": point.z, "yaw": _yaw, "scale": _size}
    var slot := _sites.slot(_key, Vector2(point.x, point.z))
    if slot >= 0 and _items[slot] == row:
        return
    if not _available(row, slot):
        _finish()
        notice.emit("树干与已有物件重叠")
        return
    if slot == -1 and _items.size() >= Storage.LIMIT:
        _finish()
        notice.emit(Storage.LIMIT_ERROR % Storage.LIMIT)
        return
    if not _put(row, slot):
        _finish()
        return
    _stroke_count += 1


func _put(row: Dictionary, slot: int) -> bool:
    var body := _models.placed(row.key, _bounds, row.scale)
    if not body:
        notice.emit("模型加载失败，未放置")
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
        if old.scale != row.scale:
            Models.update_detail(_bodies[index], row.scale)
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
        if local != null and _items[i].key == "tree":
            local = _models.tree_hit(inverse * eye, inverse.basis * ray, local)
        if local != null:
            var distance := eye.distance_to(_bodies[i].global_transform * local)
            if distance <= closest:
                target = i
                closest = distance
    return target


func _choose_instance(index: int) -> void:
    if index != _selected:
        _selection_epoch += 1
        _repeat_from = -1
        _selected = index


func _pick_and_move(double_click := false) -> void:
    _finish()
    if not _valid_pointer(_pointer):
        return
    var tool := _marker.hit(_pointer)
    if tool in ["details", "duplicate", "delete"]:
        _action(tool)
        return
    if tool.is_empty():
        _details = false
        _choose_instance(_pick())
        _sync()
        tool = "move"
    if _selected < 0:
        return
    if double_click and tool == "move":
        _action("details")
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
    return _sites.available(row.key, Vector2(row.x, row.z), except_index, row.scale)


func _duplicate_selection(fresh := false) -> void:
    if _selected < 0:
        return
    if _items.size() >= Storage.LIMIT:
        notice.emit(Storage.LIMIT_ERROR % Storage.LIMIT)
        return
    var source: Dictionary = _items[_selected]
    var row := source.duplicate()
    if not fresh and _repeat_from >= 0 and _selected == _items.size() - 1:
        # Use the edited positions, including precise off-grid inspector entries.
        var prior: Dictionary = _items[_repeat_from]
        row.x = source.x + (source.x - prior.x)
        row.z = source.z + (source.z - prior.z)
        if _available(row):
            _commit_copy(row)
        else:
            notice.emit("下一位置已占用或越界")
        return
    var gap := ROOT_THREE * Models.TILE_RADIUS * float(row.scale)
    if _models.is_device(row.key):
        gap = ceilf(maxf(0.5, _bounds[row.key].size.z * float(row.scale) + 0.2) * 2.0) / 2.0
    for i in range(1, Storage.LIMIT + 1):
        row.z = source.z + gap * i * (1.0 if float(source.z) <= 0 else -1.0)
        if _available(row):
            _commit_copy(row)
            return
    notice.emit("无可用位置")


func _commit_copy(row: Dictionary) -> void:
    var source := _selected
    var previous := _repeat_from
    var child := _items.size()
    if not _append_copy(row, source, _selection_epoch):
        return
    _history.create_action("复制")
    _history.add_do_method(_append_copy.bind(row, source, _selection_epoch))
    _history.add_undo_method(_undo_copy.bind(child, source, previous, _selection_epoch))
    _commit_history()


func _append_copy(row: Dictionary, source: int, epoch: int) -> bool:
    if not _put(row, -1):
        return false
    # Follow history only until the user deliberately changes selection.
    if _editing and _selection_epoch == epoch and _selected == source:
        _selected = _items.size() - 1
        _repeat_from = source
    _dirty = true
    return true


func _undo_copy(child: int, source: int, previous: int, epoch: int) -> void:
    if _editing and _selection_epoch == epoch and _selected == child:
        _selected = source
        _repeat_from = previous
    _remove_layout(child, true)


func _change(field: String, value: float) -> void:
    if _selected < 0 or not is_finite(value) or field not in Inspector.FIELDS:
        return
    _finish()
    var row: Dictionary = _items[_selected].duplicate()
    row[field] = wrapf(value, 0.0, 360.0) if field == "yaw" else value
    if row.scale < 0.25 or row.scale > 4.0 or not _available(row, _selected):
        notice.emit("位置已占用或数值越界")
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
        if not _draft.points.is_empty():
            _dirty = true
        _sync()


func _erase() -> void:
    var target := _selected if _editing else _pick()
    if target < 0:
        return
    _choose_instance(-1)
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
    _commit_history()


func _commit_history() -> void:
    _recalled = {}
    _redo_layouts.clear()
    _history.commit_action(false)
    _dirty = true
    _sync()


func _replay(rows: Array) -> void:
    # Keep every unchanged object in the tree, including those after a deletion.
    if _selected >= 0 and (rows.size() != _items.size() or _items[_selected].key != rows[_selected].key):
        _choose_instance(-1)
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
            body = _models.placed(row.key, _bounds, row.scale)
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


func _resume_layout(data: Dictionary, report_failure := true) -> bool:
    select(data.key, report_failure)
    if not _ghost or _key != data.key:
        return false
    _layout.restore_draft(data)
    _yaw = _layout.yaw()
    _size = _layout.factor()
    _sync()
    if _draft.snapshot() != data:
        _draft.resume(data)
        _sync()
    return true


func _recall_layout(data: Dictionary) -> void:
    # Undoing an older placement in Edit must not destroy a newer parked sketch.
    if data.mode in _draft.paused_modes():
        return
    _recalled = data
    if _active:
        _resume_layout(data)
    else:
        _pending = data


func _can_replay() -> bool:
    # A changed sketch owns the next edit. Never overwrite it with an older batch.
    if not _active:
        return _pending.is_empty() or _pending == _recalled
    if _draft.points.is_empty():
        # Clearing the last point is a local edit, even though nothing is drawn.
        return not _draft.can_undo()
    return not _recalled.is_empty() and _draft.snapshot() == _recalled


func _leave_recalled() -> void:
    if _recalled:
        _draft.discard_recalled(_recalled)
        _recalled = {}
        _pending = {}
        _draft.clear_points(false)


func undo() -> void:
    _finish()
    if _draft.history(false):
        return
    if _history.has_undo() and _can_replay():
        # Redo must return to the next uncommitted layout after consecutive undos.
        _redo_layouts.append(_recalled if not _draft.points.is_empty() or _pending else {})
        _leave_recalled()
        _history.undo()
        _sync()


func redo() -> void:
    _finish()
    if _draft.history(true):
        return
    if _history.has_redo() and _can_replay():
        _leave_recalled()
        _history.redo()
        var next: Dictionary = _redo_layouts.pop_back()
        if next:
            _recall_layout(next)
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
        "duplicate_fresh": _duplicate_selection(true)
        "delete": _erase()
        "undo": undo()
        "redo": redo()
        "save": save()
        "close":
            if not prepare_leave():
                return
            set_active(false)
            closed.emit()
        "snap":
            _snap = not _snap
            _sync()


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
    if event.button_mask & (MOUSE_BUTTON_MASK_RIGHT | MOUSE_BUTTON_MASK_MIDDLE):
        _finish()
        return
    if not _editing and event is InputEventMouseButton and event.pressed \
            and event.button_index == MOUSE_BUTTON_LEFT and event.shift_pressed and _pick() >= 0:
        _action("edit")
    if _draft.mode and _draft.on_pointer(event, _point(_pointer)):
        get_viewport().set_input_as_handled()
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
    elif _editing:
        _pick_and_move(event.double_click)
    else:
        var point := _point(_pointer)
        if point.is_finite():
            _begin(point)
        else:
            notice.emit("超出建造范围")
    get_viewport().set_input_as_handled()


func _notification(what: int) -> void:
    if what == NOTIFICATION_PREDELETE and is_instance_valid(_history):
        _history.free()
        return
    if what in [NOTIFICATION_WM_WINDOW_FOCUS_OUT, NOTIFICATION_WM_MOUSE_EXIT, NOTIFICATION_DISABLED]:
        _pointer = Vector2(-1, -1)
        _finish()
