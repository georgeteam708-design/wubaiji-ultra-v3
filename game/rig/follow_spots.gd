extends Node3D
## One RGB sample per fixture. The lens count and mobility come from its
## actual installation. Keep a bounded pool for the three nearest lit groups.
const Assets := preload("res://assets.gd")
const CELL := 16.0
const RANGE := 24.0
const COUNT := 3
const HOLD_M := 0.65
const TRANSFER_S := 0.085
const EMPTY_HEADS := Vector4(-1, -1, -1, -1)
const HEADS := ["jet_dual_rig","jet_duckbill","jet_phoenix","jet_oase"]
var _cells := {}
var _lights:Array[SpotLight3D]=[]
var _selected:Array[Dictionary]=[]
var _nearby: Array[Dictionary] = []
var _wanted: Array[Dictionary] = []
var _material: ShaderMaterial
var _heads := EMPTY_HEADS
var _weights := Vector4.ZERO
var _last_draw := Vector3(INF, INF, INF)
var _transition := false
var _last_eye:=Vector3(INF,INF,INF)
var _elapsed:=1.0
var _emission:Image
var _orientation:Image
var _row:=-1
var _dirty:=true
var _park_image: Image
var _park_gain := 1.0


func set_park(poses: Image, gain: float) -> void:
    _park_image = poses
    _park_gain = gain
    _dirty = true


func setup(fixtures:Array, material:ShaderMaterial, flow:Image, orientation:Image, high:bool) -> void:
    _material = material
    _material.set_shader_parameter("cluster_heads", EMPTY_HEADS)
    _material.set_shader_parameter("cluster_weights", Vector4.ZERO)
    _emission=flow
    _orientation=orientation
    # Four lens origins, then a shared axis centre and three bind axes.
    var pivots := Image.create_empty(maxi(1, fixtures.size()), 8, false, Image.FORMAT_RGBAF)
    for index in fixtures.size():
        var item: Dictionary = fixtures[index]
        var lenses: Array = item.get("lamp_positions", [])
        if lenses.size() not in [3, 4] or item.get("equipment_id", "") not in HEADS:
            continue
        var motor := int(item.get("direction_index", -1))
        if not orientation or motor < 0 or motor >= orientation.get_width():
            continue
        var mount := Basis.from_euler(Assets.vec(item.get("rotation_deg", [0,0,0])) * (PI / 180.0))
        var mode := preload("res://rig/park_pose.gd").lamp_mount(item)
        var profile := preload("res://water/fixture_optics.gd").photometry(item)
        var sleeve := mode == "sleeve" and lenses.size() == 3 and item.has("pivot_position")
        var frame := mode == "frame" and lenses.size() == 4
        var arm := 0.25 if frame else 0.0
        var base := Assets.vec(item.position)
        var hub := Assets.vec(item.pivot_position) if sleeve else base
        var points := PackedVector3Array()
        for k in lenses.size():
            var lens := Assets.vec(lenses[k])
            var point := mount.transposed() * (lens - hub) if sleeve else lens - mount.y * arm
            points.append(point)
            pivots.set_pixel(index, k, Color(point.x, point.y, point.z, arm))
        pivots.set_pixel(index, 4, Color(hub.x, hub.y, hub.z, -3 if sleeve else lenses.size()))
        if sleeve:
            for k in 3:
                var column := mount[k]
                pivots.set_pixel(index, k + 5, Color(column.x, column.y, column.z, 0.0))
        var cell := Vector2i(floori(base.x / CELL), floori(base.z / CELL))
        if not _cells.has(cell): _cells[cell] = []
        _cells[cell].append({"base":base, "index":index, "motor":motor, "up":mount.y,
            "mount":mount, "profile":profile, "points":points, "hub":hub, "sleeve":sleeve, "arm":arm,
            "held":false, "wanted":false, "gain":1.0})
    material.set_shader_parameter("lamp_pivots",ImageTexture.create_from_image(pivots))
    material.set_shader_parameter("has_lamp_rigs",not _cells.is_empty())
    set_process(high and not _cells.is_empty() and flow != null)
    if not is_processing(): return
    for i in COUNT*4:
        var lamp:=SpotLight3D.new()
        lamp.spot_range=15.0
        lamp.spot_angle=23.5
        lamp.spot_angle_attenuation=1.4
        lamp.spot_attenuation=1.55
        lamp.light_volumetric_fog_energy=0.035
        # Adapt the frustum to each assigned beam in _bind_lenses.
        # Fade its map first. The light itself already fades over 13–24 m.
        lamp.shadow_bias = 0.045
        lamp.shadow_normal_bias = 0.8
        lamp.distance_fade_enabled = true
        lamp.distance_fade_shadow = 18.0
        lamp.distance_fade_length = 6.0
        lamp.distance_fade_begin = RANGE + 2.0
        lamp.shadow_enabled=false
        lamp.visible=false
        add_child(lamp)
        _lights.append(lamp)


func sample(row:int) -> void:
    _row=row
    _dirty=true


func _refresh(eye:Vector3) -> void:
    # Sort local geometry only on camera motion. Off fixtures remain eligible
    # for the next cue without requiring another camera movement.
    var center:=Vector2i(floori(eye.x/CELL),floori(eye.z/CELL))
    _nearby.clear()
    for x in range(-2,3):
        for z in range(-2,3):
            var address:=center+Vector2i(x,z)
            if not _cells.has(address): continue
            for item:Dictionary in _cells[address]:
                var d := eye.distance_to(item.base)
                if d >= RANGE: continue
                item.dist = d
                _nearby.append(item)
    _nearby.sort_custom(_closer)
    _last_eye=eye
    _dirty=true


func _closer(a: Dictionary, b: Dictionary) -> bool:
    return a.dist < b.dist if a.dist != b.dist else a.index < b.index


func _lit(head: Dictionary) -> bool:
    # R is water pressure. Only GBA are the three fixture colour channels.
    var rgb := _emission.get_pixel(head.index, _row)
    return maxf(rgb.g, maxf(rgb.b, rgb.a)) > 0.005


func _choose() -> void:
    for head in _selected:
        head.wanted = false
    _wanted.clear()
    for head in _nearby:
        # Keep a small overlap band so jitter around third place does not
        # keep reassigning four moving lights. Never retain a dark head.
        if _wanted.size() == COUNT and head.dist - HOLD_M > _wanted.back().score:
            break
        if not _lit(head):
            continue
        head.score = head.dist - (HOLD_M if head.held else 0.0)
        var at := _wanted.size()
        while at > 0 and _wanted[at - 1].score > head.score:
            at -= 1
        if at < COUNT:
            _wanted.insert(at, head)
            if _wanted.size() > COUNT:
                _wanted.pop_back()
    for head in _wanted:
        head.wanted = true


func _handoff(delta: float, eye: Vector3) -> void:
    var step := minf(delta / TRANSFER_S, 0.35)
    _transition = false
    for i in range(_selected.size() - 1, -1, -1):
        var head := _selected[i]
        if head.wanted:
            head.gain = move_toward(head.gain, 1.0, step)
            if head.gain < 1.0:
                _transition = true
            continue
        # Only a distance-driven reassignment fades. A programmed blackout
        # must release all four lenses on the very same sample.
        var fading := _lit(head) and eye.distance_squared_to(head.base) < RANGE * RANGE
        if fading:
            head.gain = move_toward(head.gain, 0.0, step)
            _transition = true
            if head.gain > 0.0:
                continue
        head.held = false
        var replacement := _next_head()
        if replacement.is_empty():
            _selected.remove_at(i)
        else:
            replacement.gain = step if fading else 1.0
            _selected[i] = replacement
    while _selected.size() < COUNT:
        var extra := _next_head()
        if extra.is_empty():
            break
        extra.gain = 1.0
        _selected.append(extra)


func _next_head() -> Dictionary:
    for head in _wanted:
        if not head.held:
            head.held = true
            return head
    return {}


func _process(delta:float) -> void:
    if _lights.is_empty(): return
    var viewer:=get_viewport().get_camera_3d()
    if not viewer or _row < 0 or _row >= _emission.get_height():
        if not _selected.is_empty():
            _wanted.clear()
            for head in _selected:
                head.held = false
            _selected.clear()
            _apply(Vector3.ZERO)
            _last_eye = Vector3(INF, INF, INF)
        return
    _elapsed+=delta
    var eye:=viewer.global_position
    if eye.distance_squared_to(_last_eye) > 4.0 or (_elapsed >= 0.10 and not eye.is_equal_approx(_last_eye)):
        _elapsed=0.0
        _refresh(eye)
    if _dirty:
        _choose()
    if _dirty or _transition:
        _handoff(delta, eye)
    elif eye == _last_draw:
        return
    _dirty=false
    _last_draw = eye
    _apply(eye)


func _apply(eye: Vector3) -> void:
    var heads := EMPTY_HEADS
    var weights := Vector4.ZERO
    var nearest := -1
    var closest := RANGE
    for i in _selected.size():
        var head := _selected[i]
        var distance := eye.distance_to(head.base)
        var weight: float = (1.0 - smoothstep(13.0, RANGE, distance)) * head.gain
        if weight <= 0.0:
            continue
        if distance < closest:
            closest = distance
            nearest = i
        heads[i] = head.index
        weights[i] = weight
    for i in COUNT:
        if heads[i] >= 0:
            _bind_lenses(i, _selected[i], weights[i], i == nearest)
        elif _heads[i] >= 0:
            for k in 4:
                var lamp := _lights[4 * i + k]
                lamp.visible = false
                lamp.shadow_enabled = false
                lamp.light_energy = 0.0
    # Keep the shader's analytical cones complementary to the real pool.
    if heads != _heads:
        _heads = heads
        _material.set_shader_parameter("cluster_heads", heads)
    if weights != _weights:
        _weights = weights
        _material.set_shader_parameter("cluster_weights", weights)


func _bind_lenses(i: int, head: Dictionary, weight: float, cast: bool) -> void:
    var rgb := _emission.get_pixel(head.index, _row)
    var color := Color(rgb.g, rgb.b, rgb.a)
    var axis: Vector3 = head.up
    var pose: Basis = head.mount
    if head.sleeve or head.arm > 0.0:
        var packed := _orientation.get_pixel(head.motor, _row)
        var direction := Vector3(packed.r, packed.g, packed.b) * 255.0 - Vector3.ONE * 128.0
        if _park_image and head.motor < _park_image.get_width():
            var angles := _park_image.get_pixel(head.motor, 0)
            pose = pose * Basis(Vector3.RIGHT, angles.r) * Basis(Vector3.BACK, angles.g)
            axis = pose.y
        elif direction.length_squared() > 0.2:
            axis = direction.normalized()
            var local := pose.transposed() * axis
            var pitch := atan2(local.z, local.y) if Vector2(local.y, local.z).length() > 0.0001 else 0.0
            pose = pose * Basis(Vector3.RIGHT, pitch) * Basis(Vector3.BACK, -asin(clampf(local.x, -1.0, 1.0)))
    var rot := Basis.looking_at(axis, Vector3.RIGHT if absf(axis.y) > 0.98 else Vector3.UP)
    for k in 4:
        var light := _lights[4 * i + k]
        if k >= head.points.size() or _park_gain <= 0:
            light.visible = false
            light.shadow_enabled = false
            light.light_energy = 0.0
            continue
        var center: Vector3 = head.hub + pose * head.points[k] if head.sleeve else head.points[k] + axis * head.arm
        light.transform = Transform3D(rot, center)
        light.spot_angle = 15.5 if head.sleeve else 23.5
        light.light_color = color
        light.spot_range = head.profile.x
        light.light_energy = head.profile.y * weight * _park_gain
        if light.shadow_enabled != cast:
            light.shadow_enabled = cast
        light.visible = true
