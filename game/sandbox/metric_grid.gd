extends Node3D
## One metre-space plane plus screen-space ticks. No viewport or scene traversal.
const GRID := preload("res://sandbox/metric_grid.gdshader")
const SURFACE_LAYER := 1 << 19  # Mirror exclusion shared with water/basin.gd.
const Bar := preload("res://sandbox/bar.gd")
const TOP := Bar.HUD
const AMBER := Color("ffbf6d")
const BLUE := Color("87cdff")

var _camera: Camera3D
var _level := 0.0
var _step := 1.0
var _plane := MeshInstance3D.new()
var _material := ShaderMaterial.new()
var _layer := CanvasLayer.new()
var _marks := Ruler.new()
var _view := Transform3D.IDENTITY
var _lens := Projection()
var _area := Vector2.ZERO
var _active := false


class Ruler extends Control:
    var face: Font
    var ticks: Array[Dictionary] = []

    func _draw() -> void:
        var dark := Color("201a15e0")
        for tick in ticks:
            var base: Vector2 = tick.box.position + Vector2(0, face.get_ascent(14))
            draw_line(tick.point, tick.end, dark, 4.0)
            draw_line(tick.point, tick.end, tick.ink, 2.0)
            draw_string_outline(face, base, tick.text, HORIZONTAL_ALIGNMENT_LEFT, -1, 14, 4, dark)
            draw_string(face, base, tick.text, HORIZONTAL_ALIGNMENT_LEFT, -1, 14, tick.ink)


func _init() -> void:
    _plane.name = "MetricPlane"
    _plane.layers = SURFACE_LAYER
    _plane.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    _plane.gi_mode = GeometryInstance3D.GI_MODE_DISABLED
    var plane := PlaneMesh.new()
    plane.size = Vector2(2, 2)
    _plane.mesh = plane
    _plane.top_level = true
    _material.shader = GRID
    _material.render_priority = -95  # Above the transparent lake (-110), below the spray.
    _plane.material_override = _material
    add_child(_plane)
    _layer.name = "MetricScale"
    _layer.layer = 3
    add_child(_layer)
    _marks.mouse_filter = Control.MOUSE_FILTER_IGNORE
    _marks.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
    _layer.add_child(_marks)
    process_priority = 10
    set_active(false)


func _ready() -> void:
    # Godot enables an overridden _process when the node first enters the tree.
    set_process(_active)
    if _active:
        _refresh()


func setup(camera: Camera3D, water_y: float, face: Font) -> void:
    _camera = camera
    _level = water_y
    _marks.face = face if face else ThemeDB.fallback_font
    _area = Vector2.ZERO
    if _active:
        _refresh()


func set_active(value: bool) -> void:
    if value and _active:
        _refresh()
        return
    _active = value
    set_process(value)
    visible = value
    _plane.hide()
    _layer.hide()
    _area = Vector2.ZERO
    if value:
        _refresh()
    else:
        _marks.ticks.clear()


func minor_step() -> float:
    return _step


func _process(_delta: float) -> void:
    if not is_instance_valid(_camera):
        set_active(false)
        return
    _refresh()


func _hit(pixel: Vector2) -> Vector3:
    var eye := _camera.project_ray_origin(pixel)
    var ray := _camera.project_ray_normal(pixel)
    if absf(ray.y) > 0.00001:
        var distance := (_level - eye.y) / ray.y
        if distance > 0 and distance < _camera.far:
            return eye + ray * distance
    return Vector3.INF


static func _nice(target: float) -> float:
    var value := clampf(target, 0.001, 10000.0)
    var decade := pow(10.0, floorf(log(value) / log(10.0)))
    var ratio := value / decade
    if ratio < sqrt(2.0):
        return decade
    if ratio < sqrt(10.0):
        return 2.0 * decade
    return (5.0 if ratio < sqrt(50.0) else 10.0) * decade


func _refresh() -> void:
    if not is_inside_tree() or not is_instance_valid(_camera) or not _camera.is_inside_tree() \
            or not is_visible_in_tree() or not _camera.is_current() or (_camera.cull_mask & SURFACE_LAYER) == 0:
        _layer.hide()
        _plane.hide()
        _area = Vector2.ZERO
        return
    var view := _camera.get_camera_transform()
    var lens := _camera.get_camera_projection()
    var area := get_viewport().get_visible_rect().size
    if area == _area and view == _view and lens == _lens:
        return
    var reset := _area == Vector2.ZERO or not _plane.visible
    _view = view
    _lens = lens
    _area = area
    _marks.ticks.clear()
    _marks.queue_redraw()
    var center := Vector3.INF
    var dx := Vector3.INF
    var dy := Vector3.INF
    for y in [0.62, 0.78, 0.9, 0.38]:
        var pixel := Vector2(0.5 * area.x, y * area.y)
        center = _hit(pixel)
        if not center.is_finite():
            continue
        # Integrate across several pixels for sub-centimetre grids at large map offsets.
        dx = (_hit(pixel + Vector2(8, 0)) - center) / 8.0
        dy = (_hit(pixel + Vector2(0, 8)) - center) / 8.0
        if dx.is_finite() and dy.is_finite():
            break
    if not center.is_finite() or not dx.is_finite() or not dy.is_finite():
        _plane.hide()
        _layer.hide()
        return
    var target := 28.0 * sqrt(absf(dx.cross(dy).y))
    var next := _nice(target)
    # A little hysteresis keeps a stationary camera near a threshold from alternating.
    if reset or (next > _step and _nice(target * 0.93) > _step) or (next < _step and _nice(target * 1.07) < _step):
        _step = next
        _material.set_shader_parameter("spacing", _step)
    var major := _step * 5.0
    var radius := maxf(major * 14.0, maxf(dx.length() * area.x, dy.length() * area.y) * 1.4)
    _plane.position = Vector3(snappedf(center.x, major), _level, snappedf(center.z, major))
    _plane.scale = Vector3(radius, 1.0, radius)
    _plane.show()
    _layer.visible = area.y > TOP + Bar.bottom_reserve(area) + 63.0 and area.x >= 180.0
    if _layer.visible:
        var horizontal := 0 if absf(dx.x) >= absf(dx.z) else 2
        _ruler(horizontal, true, major)
        _ruler(2 - horizontal, false, major)


static func label_area(view: Vector2) -> Rect2:
    # Include the text outline and the tick stroke in the navigation clearance.
    return Bar.navigation_area(view).grow_individual(
        0, -TOP, 0, -Bar.bottom_reserve(view) - 9.0).grow(-5)


func _ruler(axis: int, horizontal: bool, major: float) -> void:
    var safe := label_area(_area)
    if safe.size.x < 100 or safe.size.y < 64:
        return
    var bottom := safe.end.y - 30
    var start := safe.position + Vector2(5, 22)
    if horizontal:
        start = Vector2(safe.position.x + 40, bottom)
    var direction := Vector2.RIGHT if horizontal else Vector2.DOWN
    var span := safe.size.x - 80 if horizontal else bottom - start.y - 20
    if span <= 0:
        return
    var count := clampi(ceili(span / (140 if horizontal else 95)), 1, 9 if horizontal else 5)
    for i in count:
        var pixel := start + direction * (span * (i + 0.5) / count)
        var here := _hit(pixel)
        var along := _hit(pixel + direction * 8) - here
        if not here.is_finite() or not along.is_finite() or absf(along[axis]) < 0.000001:
            continue
        var value := snappedf(here[axis], major)
        var mark := here + along * ((value - here[axis]) / along[axis])
        var depth := _view.basis.z.dot(_view.origin - mark)
        var edge := (mark - _plane.position).abs() / _plane.scale
        if depth < _camera.near or depth > _camera.far or maxf(edge.x, edge.z) > 0.85:
            continue
        # Keep the tick on the exact projected coordinate. Only snap the glyph baseline.
        var point := _camera.unproject_position(mark)
        if not point.is_finite() or point.distance_to(pixel) > 85.0:
            continue
        var label := ("X " if axis == 0 else "Z ") + String.num(value, 4).trim_suffix(".0") + " m"
        var size := _marks.face.get_string_size(label, HORIZONTAL_ALIGNMENT_LEFT, -1, 14)
        var offset := Vector2(-size.x / 2, 7) if horizontal else Vector2(9, -size.y / 2)
        var box := Rect2((point + offset).round(), size)
        var end := point + direction.orthogonal().abs() * 5
        if not safe.encloses(box) or not safe.has_point(point) or not safe.has_point(end):
            continue
        var overlap := false
        for existing in _marks.ticks:
            if existing.box.grow(18).intersects(box):
                overlap = true
                break
        if not overlap:
            _marks.ticks.append({"box": box, "text": label, "ink": AMBER if axis == 0 else BLUE,
                "point": point, "end": end})
