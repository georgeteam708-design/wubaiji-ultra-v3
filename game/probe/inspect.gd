extends CanvasLayer
## Read-only picking for the existing MultiMesh stage. No colliders or new
## render passes. Projection of the whole rig is only needed on a click.

signal selection_changed(id: int)

const Style := preload("res://hud/style.gd")
const CLICK_SLOP := 6.0
const HIT_RADIUS := 14.0
const MARK_MARGIN := 22.0

var index := preload("res://probe/device_index.gd").new()
var panel := preload("res://probe/panel.gd").new()
var marker := Node2D.new()
var selected := -1
var searching := false
var _previous := -1
var _app: Node
var _camera: Camera3D
var _anchors := PackedVector3Array()
var _moving := PackedInt32Array()
var _armed := false
var _skip_press := false
var _down := Vector2.ZERO
var _sample := -1


func setup(app: Node) -> void:
    _app = app
    _camera = app.camera
    layer = 6
    index.setup(app)
    for i in index.rows.size():
        var row := index.rows[i]
        _anchors.append(row.origin)
        if row.kind == "lift":
            _moving.append(i)
    marker.name = "DeviceAnchor"
    marker.hide()
    marker.draw.connect(_draw_marker)
    add_child(marker)
    add_child(panel)
    panel.setup(app, index)
    panel.selected.connect(_locate)
    panel.focus_requested.connect(focus)
    panel.clear_requested.connect(_dismiss)
    panel.search_requested.connect(search)
    for overlay in [app.hud, app.hud.panel, app.studio, app.hud.bottom]:
        overlay.visibility_changed.connect(_sync)
    get_window().focus_exited.connect(_cancel_click)
    clear()
    _sync()


func _dismiss() -> void:
    if searching: cancel_search()
    else: clear()


func _blocked() -> bool:
    return _app.building or _app.orbit != null or _app.studio.visible \
        or not _app.hud.visible or _app.hud.panel.visible


func _sync() -> void:
    visible = not _blocked()
    if not visible:
        _cancel_click()
        if searching:
            panel.query.release_focus()
    elif searching and not panel.query.has_focus():
        panel.query.grab_focus()
    set_process(visible and (selected >= 0 or searching))


func _cancel_click() -> void:
    _armed = false


func _input(event: InputEvent) -> void:
    if not _app:
        return
    # Studio dismisses itself in _input, before _unhandled_input runs. Keep
    # the state at press time so that closing it cannot also select a device.
    if event is InputEventMouseButton and event.pressed:
        _cancel_click()
        _skip_press = _blocked()
    elif event is InputEventMouseMotion and _armed:
        if _down.distance_to(event.position) > CLICK_SLOP:
            _cancel_click()
    elif searching and event is InputEventKey and event.pressed and event.keycode == KEY_ESCAPE:
        if not _blocked() and not event.echo:
            if panel.query.has_ime_text():
                panel.query.cancel_ime()
            else:
                cancel_search()
            get_viewport().set_input_as_handled()


func _unhandled_input(event: InputEvent) -> void:
    if not _app or _blocked():
        return
    if event is InputEventKey:
        if searching:
            get_viewport().set_input_as_handled()
        elif selected >= 0 and event.pressed and not event.echo and event.keycode == KEY_ESCAPE:
            if panel.properties.visible: panel.toggle_properties()
            else: clear()
            get_viewport().set_input_as_handled()
        return
    if not event is InputEventMouseButton or event.button_index != MOUSE_BUTTON_LEFT:
        return
    if event.pressed:
        if _skip_press or event.button_mask & (MOUSE_BUTTON_MASK_RIGHT | MOUSE_BUTTON_MASK_MIDDLE):
            return
        if searching:
            cancel_search()
            get_viewport().set_input_as_handled()
        elif _in_stage(event.position):
            _down = event.position
            _armed = true
        return
    if not _armed:
        return
    _cancel_click()
    if event.canceled or not _in_stage(event.position) or _down.distance_to(event.position) > CLICK_SLOP:
        return
    var id := _pick(event.position)
    if id >= 0:
        _select(id)
    elif selected >= 0:
        clear()
    else:
        return
    get_viewport().set_input_as_handled()


func _in_stage(point: Vector2, margin: float = 0.0) -> bool:
    if not get_viewport().get_visible_rect().grow(-margin).has_point(point):
        return false
    var hud: CanvasLayer = _app.hud
    if hud.navigation_hit(point, margin):
        return false
    if hud.bottom.visible and hud.bottom.get_global_rect().grow(margin).has_point(point):
        return false
    return not hud.toast.visible or not hud.toast.get_global_rect().grow(margin + 28).has_point(point)


func _pick(point: Vector2) -> int:
    # The native camera is perspective. Compare slopes in its local space
    # instead of asking Camera3D to rebuild the projection for every anchor.
    var view := _camera.get_camera_transform().affine_inverse()
    var local := view * _anchors
    for id in _moving:
        local.append(view * index.position(id))
    var ray := _camera.project_local_ray_normal(point)
    var slope := Vector2(ray.x, ray.y) / -ray.z
    var focal := _camera.get_camera_projection().y.y * get_viewport().get_visible_rect().size.y * 0.5
    var front := _camera.near
    var back := _camera.far
    var best := -1
    var best_distance := INF
    var nearest := INF
    for i in local.size():
        var p := local[i]
        var depth := -p.z
        if depth <= front or depth >= back:
            continue
        var scale := focal / depth
        var dx := (p.x - slope.x * depth) * scale
        # Keep the full lens selectable in close-up, with a pixel minimum
        # for distant sub-pixel outlets in a full-stage view.
        var reach := maxf(HIT_RADIUS, 0.17 * scale)
        if absf(dx) > reach:
            continue
        var dy := (p.y - slope.y * depth) * scale
        var distance := dx * dx + dy * dy
        if distance > reach * reach or distance > best_distance:
            continue
        if is_equal_approx(distance, best_distance) and depth >= nearest:
            continue
        # Both the fixed drum and its moving diffuser resolve to one row.
        best = i
        best_distance = distance
        nearest = depth
    return best if best < _anchors.size() else _moving[best - _anchors.size()]


func search() -> void:
    if _blocked() or searching:
        return
    _cancel_click()
    _previous = selected
    selected = -1
    marker.hide()
    searching = true
    # CameraRig already suspends WASDQE while a LineEdit owns focus.
    panel.open_search()
    _sync()
    _app.hud.sync_camera()


func cancel_search() -> void:
    if _previous >= 0 and not _blocked():
        _select(_previous)
    else:
        clear()


func clear() -> void:
    _cancel_click()
    searching = false
    _previous = -1
    selected = -1
    marker.hide()
    panel.close()
    set_process(false)
    selection_changed.emit(-1)


func select_device(id: int) -> void:
    _select(id)


func _locate(id: int) -> void:
    _select(id)
    focus()


func _select(id: int) -> void:
    if _blocked() or id < 0 or id >= index.rows.size():
        return
    searching = false
    selected = id
    _sample = -1
    panel.show_device(index.rows[id])
    selection_changed.emit(id)
    _app.hud.sync_camera()
    _sync()
    _update_selection()


func focus() -> void:
    if selected < 0 or _blocked():
        return
    var row := index.rows[selected]
    var target := index.position(selected)
    var radius := 8.0
    var pitch := 0.42 if row.kind == "jet" else 0.18
    var water_y: float = _app.data.water_y
    if row.kind == "jet":
        radius = clampf(row.source.get("max_height_m", 8.0) * 0.85, 10.0, 24.0)
        if target.y >= water_y:
            target.y += radius * 0.07
    elif row.kind == "lift":
        radius = clampf((row.source.lift_max_m - row.source.lift_min_m) * 1.65, 8.0, 32.0)
    if target.y < water_y:
        # The rig clamps its pivot to the water. Intersect the viewing ray
        # with that plane, preserving the true submerged device projection.
        pitch = 0.94
        var axis := Basis.from_euler(Vector3(-pitch, _camera.yaw, 0)).z
        target += axis * ((water_y - target.y) / axis.y)
        target.y = water_y
    # Keep the rig's heading, home pose and native exponential smoothing.
    _camera.target = target
    _camera.radius = radius
    _camera.pitch = pitch


func _process(_delta: float) -> void:
    if _blocked():
        _sync()
    elif selected >= 0:
        _update_selection()


func _update_selection() -> void:
    var frame := floori(fposmod(_app.clock, _app.duration) * _app.data.fps)
    if _sample != frame:
        _sample = frame
        panel.update_live(index.read(selected))
    var world := index.position(selected)
    marker.visible = _camera.is_position_in_frustum(world)
    if not marker.visible:
        return
    marker.position = _camera.unproject_position(world)
    marker.visible = _in_stage(marker.position, MARK_MARGIN)
    if marker.visible:
        panel.avoid(marker.position)


func _draw_marker() -> void:
    # Open corners keep the actual lens or outlet visible. The ink keyline
    # provides contrast on both emissive water and pale sky.
    var ink := Color(Style.INK, 0.85)
    for i in 4:
        var axis := Vector2.RIGHT.rotated(PI * 0.5 * i)
        var edge := axis.orthogonal()
        var corner := PackedVector2Array([axis * 10 - edge * 6, axis * 16, axis * 10 + edge * 6])
        marker.draw_polyline(corner, ink, 5.5, true)
        marker.draw_polyline(corner, Style.ORANGE if i % 2 else Style.IVORY, 3.0, true)
    marker.draw_circle(Vector2.ZERO, 3.5, ink, true, -1, true)
    marker.draw_circle(Vector2.ZERO, 2, Style.ORANGE, true, -1, true)
