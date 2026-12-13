extends Node3D
## A temporary 3D scene. The host hides its stage and releases this node on exit.
signal chosen(key: String)
signal closed

const RESUME_CUSTOM := "@custom"
const Decode := preload("res://orbit/loader.gd")
const Atmosphere := preload("res://orbit/atmosphere.gd")
const Navigator := preload("res://orbit/navigator.gd")
const Aether := preload("res://orbit/aether.gd")
const Tracks := preload("res://orbit/tracks.gd")
const DOME := -1
const PANORAMA := -2
const RADIUS := Atmosphere.RADIUS
const SUN := Vector3(-0.84, 0.39, 0.34)
const Course := preload("res://orbit/path.gd")
const SPACE := -2
const DRAG_PIXELS := 5.0
const FRONT := Vector3(0.0, 0.0, -30.0)
# Minimum angle from the featured world to its neighbours at rest. Ensures
# both side silhouettes fit the horizontal field at the closest camera stop.
const FRONT_ARC := deg_to_rad(57.0)

var _worlds: Array
var _index := 0
var _has_custom := false
var _camera := Camera3D.new()
var _planets: Array[Node3D] = []
var _shell_meshes: Dictionary[float, SphereMesh] = {}
var _environment := Environment.new()
var _hud := Navigator.new()
var _pending: Dictionary = {}
var _job: Decode
var _loading_path := ""
var _sky: Node3D
var _travel: Tween
var _angle := 0.0
var _placed_angle := INF
var _age := 0.0
var _zoom := 1.0
var _zoom_target := 1.0
var _active := false
var _pressed := -1
var _grab_button := MOUSE_BUTTON_NONE
var _recent_pick := -1
var _double_pick := false
var _down := Vector2.ZERO
var _dragging := false
var _centers := PackedVector2Array()
var _radii := PackedFloat32Array()
var _pointer := Vector2(-1, -1)
var _swipe_angle := 0.0
var _pitch := 0.0
var _target_pitch := 0.0
var _pass := 0.0


func _ready() -> void:
    # A release after a resize belongs to a different coordinate system.
    get_viewport().size_changed.connect(_cancel_pointer)


func setup(worlds: Array, index: int, content_root: String, face: Font, has_custom := false) -> void:
    _has_custom = has_custom
    _worlds = worlds.duplicate()
    _worlds.append({"key": "", "name": "自由存档" if has_custom else "自定义场地"})
    _centers.resize(_worlds.size())
    _radii.resize(_worlds.size())
    _index = clampi(index, 0, _worlds.size() - 1)
    _angle = float(_index)
    _build_camera()
    add_child(Tracks.new())
    var folder := content_root.path_join("orbit")
    for i in _worlds.size():
        var key := str(_worlds[i].key)
        var pivot := Node3D.new()
        pivot.name = key if key != "" else "free"
        _planets.append(pivot)
        add_child(pivot)
        var source := str(pivot.name)
        if key == "aether": source = "cloud"
        if key == "quay": source = "tide"
        _pending[i] = folder.path_join(source + ".glb")
    _pending[DOME] = folder.path_join("sky.glb")
    _pending[PANORAMA] = content_root.path_join("skies/rogland_clear_night.hdr")
    add_child(_hud)
    _hud.setup(_worlds, face, _index, has_custom)
    _hud.focused.connect(_select)
    _hud.accepted.connect(_accept)
    _hud.import_requested.connect(_choose.bind(""))
    _hud.back.connect(_back)
    _active = true
    if is_inside_tree():
        _layout()


func _build_camera() -> void:
    _camera.name = "OrbitalCamera"
    _camera.fov = 38.0
    _camera.near = 0.5
    _camera.far = 650.0
    _camera.current = true
    add_child(_camera)
    # A camera override leaves the host World3D and its lighting settings intact.
    _camera.environment = _environment
    _environment.background_mode = Environment.BG_COLOR
    _environment.background_color = Color(0.022, 0.035, 0.068)
    _environment.ambient_light_source = Environment.AMBIENT_SOURCE_COLOR
    _environment.ambient_light_color = Color(0.35, 0.47, 0.68)
    _environment.ambient_light_energy = 0.28
    _environment.tonemap_mode = Environment.TONE_MAPPER_AGX
    _environment.adjustment_enabled = true
    _environment.adjustment_contrast = 1.09
    _environment.adjustment_saturation = 1.14
    _environment.glow_enabled = true
    _environment.glow_intensity = 0.28
    _environment.glow_hdr_threshold = 1.0
    _environment.glow_blend_mode = Environment.GLOW_BLEND_MODE_ADDITIVE
    _light("Sun", SUN, Color(1.0, 0.928, 0.828), 3.16)
    _light("Rim", Vector3(0.8, 0.32, -0.9), Color(0.46, 0.66, 1.0), 0.49)


func _light(label: String, direction: Vector3, tint: Color, energy: float) -> void:
    var light := DirectionalLight3D.new()
    light.name = label
    light.light_color = tint
    light.light_energy = energy
    light.basis = Basis.looking_at(-direction.normalized(), Vector3.UP)
    add_child(light)


func _start_next() -> void:
    # Re-prioritize after a click. Never decode the six 7 MiB files in parallel.
    var count := _worlds.size()
    var priority := [_index, DOME, (_index + 1) % count, posmod(_index - 1, count), PANORAMA]
    var slot := int(_pending.keys()[0])
    for candidate in priority:
        if _pending.has(candidate):
            slot = candidate
            break
    _job = Decode.new()
    _job.decoded.connect(_attach, CONNECT_ONE_SHOT)
    _loading_path = _pending[slot]
    _job.start(slot, _loading_path)
    _pending.erase(slot)


func _attach(slot: int, job: Decode) -> void:
    _job = null
    if not _active or not is_inside_tree():
        return
    if slot == PANORAMA:
        _set_panorama(job.image)
        return
    var model := job.scene()
    if model == null:
        push_warning("Missing orbit preview: " + str(slot))
        return
    if slot == DOME:
        _set_dome(model)
        return
    # Cloud and Aether use the same source mesh and four embedded textures.
    # Instance it before setting per-planet overrides or attaching weather.
    var twin: Variant = _pending.find_key(_loading_path)
    if twin != null:
        var instance := model.duplicate(0) as Node3D
        if instance:
            _pending.erase(twin)
            _mount(int(twin), instance)
    _mount(slot, model)


func _mount(slot: int, model: Node3D) -> void:
    var pivot := _planets[slot]
    model.rotation = Vector3(0.21, slot * 0.054 - 0.12, 0.0)
    pivot.add_child(model)
    var air := Atmosphere.new()
    pivot.add_child(air)
    air.setup(str(pivot.name), model, SUN.normalized(), _shell_meshes)
    if pivot.name == &"aether":
        model.rotation = Vector3(0.0, -0.31, 0.0)
        model.add_child(Aether.new())
    pivot.scale = Vector3.ONE * 0.91
    create_tween().set_trans(Tween.TRANS_CUBIC).set_ease(Tween.EASE_OUT).tween_property(
        pivot, "scale", Vector3.ONE, 0.35
    )


func _set_panorama(image: Image) -> void:
    if image == null or image.is_empty():
        return
    var panorama := PanoramaSkyMaterial.new()
    panorama.panorama = ImageTexture.create_from_image(image)
    var sky := Sky.new()
    sky.radiance_size = Sky.RADIANCE_SIZE_128
    sky.sky_material = panorama
    _environment.sky = sky
    _environment.background_mode = Environment.BG_SKY
    _environment.background_energy_multiplier = 0.085
    # Aim up into the zenith, outside the panorama's terrestrial horizon.
    _environment.sky_rotation = Vector3(-1.16, 0.0, 0.04)
    _environment.reflected_light_source = Environment.REFLECTION_SOURCE_SKY


func _set_dome(model: Node3D) -> void:
    # The atlas contains a textured inward-facing shell and real stellar geometry.
    # Keep it emissive, layered over the HDR, away from the directional lights.
    _sky = model
    for mesh: MeshInstance3D in _sky.find_children("*", "MeshInstance3D", true, false):
        mesh.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
        for surface in mesh.mesh.get_surface_count():
            var material := mesh.get_active_material(surface) as BaseMaterial3D
            if material:
                material.shading_mode = BaseMaterial3D.SHADING_MODE_UNSHADED
                material.transparency = BaseMaterial3D.TRANSPARENCY_ALPHA
                material.blend_mode = BaseMaterial3D.BLEND_MODE_ADD
                material.render_priority = -110
    add_child(_sky)


func _process(delta: float) -> void:
    if not _active:
        return
    if not _job and not _pending.is_empty():
        _start_next()
    _age += delta
    if _pressed == SPACE and _dragging:
        _pass *= exp(-12.0 * delta)
    _pitch = lerpf(_pitch, _target_pitch, 1.0 - exp(-11.0 * delta))
    _zoom = lerpf(_zoom, _zoom_target, 1.0 - exp(-9.0 * delta))
    _layout()
    for i in _planets.size():
        var pivot := _planets[i]
        if pivot.get_child_count() and i != _pressed:
            var model := pivot.get_child(0) as Node3D
            var rate := 0.022 if pivot.name == &"aether" else 0.034 + 0.004 * i
            model.rotation.y += delta * rate
    if _sky:
        _sky.rotation = Vector3(-0.08, 0.37 + _angle * 0.047 + _age * 0.001, 0.16)


func _place_planets() -> void:
    if _placed_angle == _angle:
        return
    _placed_angle = _angle
    var spacing := TAU / _planets.size()
    # Redistribute the crowded flanks continuously along the same rail. The
    # sine is zero at both poles, so the featured planet remains on its ring.
    var spread := (FRONT_ARC - spacing) / sin(spacing) if spacing < FRONT_ARC else 0.0
    for i in _planets.size():
        var phase := (i - _angle) * spacing
        _planets[i].position = Course.center(phase + spread * sin(phase))


func _layout() -> void:
    var size := get_viewport().get_visible_rect().size
    if size.x < 1.0 or size.y < 1.0:
        return
    # Keep all worlds in the short dimension on both wide and tall displays.
    var tangent := tan(deg_to_rad(19.0)) * maxf(1.0, 16.0 * size.y / (9.0 * size.x))
    var fov := rad_to_deg(2.0 * atan(tangent))
    if not is_equal_approx(_camera.fov, fov):
        _camera.fov = fov
    var lift := sin(_pass * PI)
    var dolly := 30.0 / _zoom + 5.2 * exp(-2.5 * _age) + 4.2 * lift
    var view := Vector3(0.33 * sin(_age * 0.21) - 0.92 * lift, 0.13 * sin(_age * 0.31) - 1.67 * lift, dolly)
    _camera.position = FRONT + view.rotated(Vector3.RIGHT, _pitch)
    _camera.look_at(to_global(FRONT))
    _camera.rotate_object_local(Vector3.BACK, 0.023 * lift)
    _place_planets()
    var focal := 0.5 * size.y / tangent
    for i in _planets.size():
        var pivot := _planets[i]
        # Off-axis spheres project to ellipses. Account for the shift of the
        # silhouette centre and its vertical tangent, especially at full zoom.
        var v := _camera.to_local(pivot.global_position)
        var radius := RADIUS * pivot.scale.x
        var denom := maxf(0.01, v.z * v.z - radius * radius)
        var projected := _camera.unproject_position(pivot.global_position)
        _centers[i] = projected + (projected - size * 0.5) * radius * radius / denom
        _radii[i] = focal * radius * sqrt(denom + v.y * v.y) / denom
    var is_moving := (_pressed != -1 and _dragging) or (_travel != null and _travel.is_running())
    var hovered := -1
    if not is_moving and Rect2(Vector2.ZERO, size).has_point(_pointer):
        hovered = _pick(_pointer)
    _hud.project(_centers, _radii, hovered, is_moving)


func _select(index: int, snap := false) -> void:
    if not _active:
        return
    var n := float(_planets.size())
    var step := wrapf(float(index) - _angle, -n * 0.5, n * 0.5)
    if index == _index and is_zero_approx(step) and not snap:
        return
    _index = index
    _hud.select(index)
    if _travel:
        _travel.kill()
    if snap:
        # A drag has already travelled the rail. Only settle its remainder.
        if is_zero_approx(step) and is_zero_approx(_pass):
            _angle += step
            _pass = 0.0
            return
        var settle := 0.12 + 0.22 * maxf(absf(step), _pass)
        _travel = create_tween().set_ease(Tween.EASE_OUT).set_trans(Tween.TRANS_QUAD)
        _travel.tween_property(self, "_angle", _angle + step, settle)
        _travel.parallel().tween_property(self, "_pass", 0.0, settle)
        return
    _travel = create_tween().set_ease(Tween.EASE_IN_OUT).set_trans(Tween.TRANS_SINE)
    var duration := 0.34 + minf(0.62, sqrt(absf(step)) * 0.36)
    _travel.tween_property(self, "_angle", _angle + step, duration)
    _travel.parallel().tween_property(self, "_pass", 1.0, duration).from(minf(_pass, 1.0 - _pass))


func _pick(pixel: Vector2) -> int:
    var origin := _camera.project_ray_origin(pixel)
    var direction := _camera.project_ray_normal(pixel)
    var nearest := _camera.far
    var hit := -1
    for i in _planets.size():
        var pivot := _planets[i]
        if not pivot.get_child_count():
            continue
        var v := pivot.global_position - origin
        var along := direction.dot(v)
        var half_sq := pow(RADIUS * pivot.scale.x, 2) - (v - along * direction).length_squared()
        if half_sq < 0.0 or along <= 0.0:
            continue
        var distance := along - sqrt(half_sq)
        if distance < nearest:
            nearest = distance
            hit = i
    return hit


func _accept() -> void:
    var key := str(_worlds[_index].key)
    # Keep the asset key empty (free.glb). Only the host understands @custom.
    _choose(RESUME_CUSTOM if key.is_empty() and _has_custom else key)


func _choose(key: String) -> void:
    if _active:
        _active = false
        chosen.emit(key)


func _back() -> void:
    if _active:
        _active = false
        closed.emit()


func _input(event: InputEvent) -> void:
    if not _active:
        return
    if event is InputEventMouse:
        _pointer = event.position
    if event is InputEventKey and event.pressed and not event.echo:
        if event.ctrl_pressed or event.alt_pressed or event.meta_pressed:
            return
        if event.keycode in [KEY_ESCAPE, KEY_BACKSPACE, KEY_M]:
            get_viewport().set_input_as_handled()
            _back()
            return
        if _pressed != -1 or _hud.has_press():
            get_viewport().set_input_as_handled()
            return
        match event.keycode:
            KEY_LEFT, KEY_UP, KEY_A:
                _select(posmod(_index - 1, _worlds.size()))
            KEY_RIGHT, KEY_DOWN, KEY_D:
                _select((_index + 1) % _worlds.size())
            KEY_1, KEY_2, KEY_3, KEY_4, KEY_5, KEY_6, KEY_7, KEY_8, KEY_9:
                var slot: int = event.keycode - KEY_1
                if slot >= _worlds.size():
                    return
                _select(slot)
            KEY_ENTER, KEY_KP_ENTER, KEY_SPACE:
                get_viewport().set_input_as_handled()
                _accept()
                return
            _:
                return
        get_viewport().set_input_as_handled()
    elif _pressed != -1 and event is InputEventMouseMotion:
        _drag(event)
        get_viewport().set_input_as_handled()
    elif _pressed != -1 and event is InputEventMouseButton and not event.pressed:
        if event.button_index == _grab_button:
            get_viewport().set_input_as_handled()
            if event.canceled:
                _cancel_grab()
            else:
                _release(event.position)
    elif event is InputEventMouseButton and event.pressed and not event.canceled:
        if _pressed != -1 or _hud.has_press():
            get_viewport().set_input_as_handled()
        elif event.button_index == MOUSE_BUTTON_RIGHT:
            get_viewport().set_input_as_handled()
            _back()


func _past_click_radius(displacement: Vector2) -> bool:
    # Window stretch changes logical distances. Compare only the click slop
    # in physical pixels, keeping picking and rotation in viewport coordinates.
    var pixels := get_viewport().get_final_transform().basis_xform(displacement)
    return pixels.length_squared() > DRAG_PIXELS * DRAG_PIXELS


func _drag(event: InputEventMouseMotion) -> void:
    var displacement := event.position - _down
    if not _dragging:
        if not _past_click_radius(displacement):
            return
        _dragging = true
        if _pressed == SPACE:
            if _travel:
                _travel.kill()
            _swipe_angle = _angle
            # sin(PI * pass) has the same lift on either side of the apex.
            _pass = minf(_pass, 1.0 - _pass)
    if _pressed == SPACE:
        var size := get_viewport().get_visible_rect().size
        _angle = _swipe_angle - 4.0 * displacement.x / maxf(1.0, size.x)
        _target_pitch = clampf(displacement.y / maxf(size.y, 1.0), -0.11, 0.11)
    else:
        var model := _planets[_pressed].get_child(0) as Node3D
        model.rotation.y += event.relative.x * 0.007
        model.rotation.x = clampf(model.rotation.x + event.relative.y * 0.007, -1.3, 1.3)


func _release(pixel: Vector2) -> void:
    # A short gesture may arrive as a down/up pair with no motion in between.
    if not _dragging and _past_click_radius(pixel - _down):
        _cancel_grab()
        return
    var hit := _pressed
    _pressed = -1
    _grab_button = MOUSE_BUTTON_NONE
    _target_pitch = 0.0
    # The second click can arrive after the first has already started the
    # fly-through. Honour the original ray hit, even after that globe moved.
    if _double_pick and not _dragging:
        _accept()
        return
    _recent_pick = -1
    if hit == SPACE:
        if _dragging:
            _select(posmod(roundi(_angle), _worlds.size()), true)
    elif not _dragging and hit == _pick(pixel):
        if hit == _index:
            _accept()
        else:
            _recent_pick = hit
            _select(hit)


func _notification(what: int) -> void:
    if what == NOTIFICATION_WM_WINDOW_FOCUS_OUT:
        _cancel_pointer()


func _cancel_pointer() -> void:
    if not _active:
        return
    _hud.cancel_press()
    _cancel_grab()
    _pointer = Vector2(-1, -1)


func _cancel_grab() -> void:
    if _pressed == SPACE and _dragging:
        _select(posmod(roundi(_angle), _worlds.size()), true)
    _pressed = -1
    _recent_pick = -1
    _grab_button = MOUSE_BUTTON_NONE
    _target_pitch = 0.0


func _unhandled_input(event: InputEvent) -> void:
    if not _active or not event is InputEventMouseButton or not event.pressed:
        return
    if event.canceled or _pressed != -1:
        return
    match event.button_index:
        MOUSE_BUTTON_LEFT, MOUSE_BUTTON_MIDDLE:
            _grab_button = event.button_index
            _double_pick = event.double_click and _grab_button == MOUSE_BUTTON_LEFT and _recent_pick == _index
            _pressed = _pick(event.position) if _grab_button == MOUSE_BUTTON_LEFT else SPACE
            if _pressed < 0:
                _pressed = SPACE
            _down = event.position
            _dragging = false
        MOUSE_BUTTON_WHEEL_UP, MOUSE_BUTTON_WHEEL_DOWN:
            var step := 0.055 if event.button_index == MOUSE_BUTTON_WHEEL_UP else -0.055
            var ticks: float = event.factor if event.factor > 0.0 else 1.0
            _zoom_target = clampf(_zoom_target + step * ticks, 0.70, 1.14)
        _:
            return
    get_viewport().set_input_as_handled()
