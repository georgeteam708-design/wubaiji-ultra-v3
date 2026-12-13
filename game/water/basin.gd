extends Node3D
## Meter-space water and deterministic spray. One surface, one shared mirror
## camera and a fixed set of instanced batches for spray and contact patches.

const SURFACE := preload("res://water/surface.gdshader")
const STREAMS := preload("res://water/streams.gdshader")
const Detail := preload("res://water/spray_detail.gd")
const MESHES := preload("res://water/stream_mesh.gd")
const RIG := preload("res://water/nozzle.gd")
const JointRig := preload("res://water/rig_motion.gd")
const LAUNCH_HZ := 30
const SURFACE_LAYER := 1 << 19
const SPRAY_LAYER := 1 << 18
const DEEP_TINT := {
    "tide": Vector3(0.022, 0.104, 0.131),
    "cloud": Vector3(0.017, 0.181, 0.184),
    "forest": Vector3(0.014, 0.080, 0.070),
    "ember": Vector3(0.045, 0.036, 0.080),
    "aurora": Vector3(0.010, 0.066, 0.106),
    "aether": Vector3(0.051, 0.233, 0.378),
}

var _surface: ShaderMaterial
var inspecting := false


func inspect_water(active: bool) -> void:
    inspecting = active
    if _surface:
        _surface.set_shader_parameter("inspect_equipment", active)
var _streams: ShaderMaterial
var _mirror: SubViewport
var _eye: Camera3D
var _emission: Image
var _history: ImageTexture
var _tick := -1
var _water_y: float
var _sun: DirectionalLight3D
var _wave_texture: ImageTexture
var _latest := PackedByteArray()
var _nozzle_mesh: Mesh
var _lamps: ShaderMaterial
var _joints: JointRig
var _orientation: Image
var _axis_strip: Image
var _rotations: ImageTexture
var _prior_axes := PackedByteArray()
var _rolls := PackedByteArray()
var _roll_axes := PackedByteArray()
var _roll_slots := PackedInt32Array()
var _roll_count := 0
var _roll_stride := 0
var _roll_fps := 0.0
var _roll_duration := 0.0
var _prior_roll_frame := -1
var _moving := PackedInt32Array()
var _headings := PackedVector3Array()
var _pressures := PackedFloat32Array()
var _reflecting := false
var _world_key := ""
var _weather := Vector4.ZERO
var _daylight := 0.0
var _idle_time := 0.0
var _sun_dir := Vector3.INF
var _sunlight := Vector3.INF
var mirror_pixels:=Vector2i.ZERO
var _viewer_pose := Transform3D.IDENTITY
var _viewer_projection := Projection()
var _last_time := -INF
const FollowSpots:=preload("res://rig/follow_spots.gd")
var _spots:FollowSpots
const Cap:=preload("res://rig/cap.gd")
var _cap:Cap
const ParkPose := preload("res://rig/park_pose.gd")
var park := preload("res://rig/park_driver.gd").new()
var park_gain := 1.0
var _park_rig: Array
var _cap_home := PackedFloat32Array()
var _cap_position := -1.0
var _restore_axes: Image
var _restore_flow := PackedByteArray()


# Sparse, frame-major turns. Keep a reference to the decoded heading bank to
# recover matching launch poses on a dropped frame, without a second texture.
func bind_rolls(data: Dictionary, directions: PackedByteArray, duration: float) -> bool:
    _roll_count = 0
    _rolls = PackedByteArray()
    _roll_axes = PackedByteArray()
    _roll_slots.clear()
    _prior_roll_frame = -1
    if data.get("roll_count", 0) == 0:
        return data.get("rolls", "") == ""
    if not (data.roll_count is int or data.roll_count is float):
        return false
    var count := int(data.roll_count)
    var width := int(data.get("direction_count", 0))
    if count != data.roll_count or count < 1 or count > width or width > data.fixtures.size():
        return false
    if not data.get("rolls") is String or not is_finite(duration) or duration <= 0.0:
        return false
    var turns := Marshalls.base64_to_raw(data.rolls)
    if turns.is_empty() or turns.size() != count * data.frame_count or directions.size() != width * 3 * data.frame_count:
        return false
    var seen := {}
    var slots := PackedInt32Array()
    slots.resize(width)
    slots.fill(-1)
    for fixture: Dictionary in data.fixtures:
        if not fixture.has("roll_index"):
            continue
        if not (fixture.roll_index is int or fixture.roll_index is float):
            return false
        var index := int(fixture.roll_index)
        var motor := int(fixture.get("direction_index", -1))
        if index < 0 or index >= count or seen.has(index) or motor < 0 or motor >= width:
            return false
        if index != fixture.roll_index or slots[motor] != -1 or MESHES.family(fixture.get("role", "")) != 1:
            return false
        seen[index] = true
        # Nonnegative slots use pump slew. -1 is an ordinary unfiltered
        # heading, -2 and below address only the sparse sheet turns.
        slots[motor] = -2 - index
    if seen.size() != count:
        return false
    _roll_axes = directions
    _roll_slots = slots
    _roll_stride = width * 3
    _rolls = turns
    _roll_count = count
    _roll_fps = data.fps
    _roll_duration = duration
    return true


func _roll_frame(seconds: float) -> int:
    return clampi(floori(fposmod(seconds, _roll_duration) * _roll_fps), 0, _rolls.size() / _roll_count - 1)


func setup(world_key: String, fixtures: Array, water_y: float, high: bool, jet_path: String = "") -> void:
    # A world/quality rebuild keeps the same show. Carry the last *presented*
    # row across it: a motor may still have been following a previous target.
    var retain := park.active and is_same(fixtures, _park_rig)
    _restore_axes = _axis_strip if retain else null
    _restore_flow.clear()
    if retain and _emission and _tick >= 0:
        var row := posmod(_tick, _emission.get_height())
        _restore_flow = _emission.get_region(Rect2i(0, row, _emission.get_width(), 1)).get_data()
    _park_rig = fixtures
    _cap_position = -1.0
    _suspend_mirror()
    for part in get_children():
        remove_child(part)
        part.queue_free()
    _spots=null
    _cap=null
    _streams = null
    _lamps = null
    _joints = null
    _orientation = null
    _axis_strip = null
    _rotations = null
    _prior_axes = PackedByteArray()
    _prior_roll_frame = -1
    _moving.clear()
    _headings.clear()
    _pressures.clear()
    _emission = null
    _history = null
    _mirror = null
    _eye = null
    _tick = -1
    _last_time = -INF
    _world_key = world_key
    _sun_dir = Vector3.INF
    _sunlight = Vector3.INF
    _latest = PackedByteArray()
    _water_y = water_y
    RenderingServer.global_shader_parameter_set("stage_water_level", water_y)
    _sun = get_tree().get_first_node_in_group("sun") as DirectionalLight3D
    _surface = ShaderMaterial.new()
    _surface.shader = SURFACE
    inspect_water(inspecting)
    _surface.render_priority = -110
    _surface.set_shader_parameter("deep_tint", DEEP_TINT.get(world_key, DEEP_TINT.tide))

    _surface.set_shader_parameter("clear_water", world_key == "aether")
    if not _wave_texture:
        var swells := FastNoiseLite.new()
        swells.seed = 7319
        swells.frequency = 0.042
        swells.fractal_octaves = 4
        var field := swells.get_seamless_image(256, 256)
        field.generate_mipmaps()
        _wave_texture = ImageTexture.create_from_image(field)
    _surface.set_shader_parameter("wave_texture", _wave_texture)
    var sea := MeshInstance3D.new()
    sea.name = "Lake"
    sea.layers = SURFACE_LAYER
    sea.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    var sheet := PlaneMesh.new()
    if high:
        sheet.subdivide_width=223
        sheet.subdivide_depth=223
    _surface.set_shader_parameter("displace",high)
    var domain := Rect2()
    for fixture in fixtures:
        var p: Array = fixture.position
        domain = domain.expand(Vector2(p[0], p[2]))
    var middle := domain.get_center() if domain.size.length() > 350.0 else Vector2.ZERO
    var half_extent := (domain.end - middle).abs().max((domain.position - middle).abs())
    sheet.size = Vector2(4096.0, 4096.0).max(2.0 * (half_extent + Vector2(460.0, 460.0)))
    _surface.set_shader_parameter("extent",sheet.size*0.5)
    sea.extra_cull_margin=0.4
    sea.mesh = sheet
    sea.position = Vector3(middle.x, _water_y, middle.y)
    sea.material_override = _surface
    add_child(sea)
    if high:
        _setup_mirror()
    if not fixtures.is_empty():
        if not _nozzle_mesh and not jet_path.is_empty():
            _nozzle_mesh = RIG.load_reference(jet_path)
        _setup_streams(fixtures, high)
        _spots=FollowSpots.new()
        add_child(_spots)
        _spots.setup(fixtures,_streams,_emission,_orientation,high)
        preload("res://water/fixture_optics.gd").bind_lenses(_streams, fixtures)
        _cap=Cap.new()
        add_child(_cap)
        _cap.setup(fixtures,jet_path.get_base_dir())
    if not retain:
        park.setup(fixtures, _orientation, 0)
        park_gain = 1.0
        _cap_home.clear()
    else:
        _apply_park()
    set_process(high)
    if high:
        _process(0.0)
    else:
        _sync_sun()


func _setup_mirror() -> void:
    _mirror = SubViewport.new()
    _mirror.name = "WaterReflection"
    _mirror.render_target_update_mode = SubViewport.UPDATE_DISABLED
    _mirror.gui_disable_input = true
    _mirror.use_hdr_2d = true
    _mirror.positional_shadow_atlas_size = 1024
    add_child(_mirror)
    _eye = Camera3D.new()
    _eye.cull_mask = 0xfffff & ~SURFACE_LAYER
    _mirror.add_child(_eye)
    _surface.set_shader_parameter("mirror", _mirror.get_texture())
    process_priority = 90


## UPDATE_ONCE is consumed on the next draw. Multiple events before that draw
## (including a weather tween after _process) target the same physical frame.
func refresh_reflection() -> void:
    if _reflecting:
        _idle_time = 0.0
        _mirror.render_target_update_mode = SubViewport.UPDATE_ONCE


func set_weather(state: Vector4) -> void:
    if state == _weather:
        return
    _weather = state
    # The tween advances after node processing, even on a playing stage.
    # Sample its light before this draw, without reading GPU globals back.
    _sync_sun()
    refresh_reflection()


func _idle_period() -> float:
    # Only time-driven effects need another draw after their controls settle.
    # Calm water itself scrolls in the main shader, outside the mirrored pass.
    if _weather.x + _weather.y > 0.005 or _weather.z > 0.25:
        return 1.0 / 12.0
    if _world_key == "aether" or (_world_key == "aurora" and _daylight < 1.0):
        return 1.0 / 8.0
    return 0.5 if _daylight > 0.0 else INF


func _suspend_mirror() -> void:
    if _reflecting:
        _reflecting = false
        _mirror.render_target_update_mode = SubViewport.UPDATE_DISABLED
        _surface.set_shader_parameter("reflect_scene", false)


func _notification(what: int) -> void:
    # Opening the world selector hides and disables the stage in the same
    # frame. Cancel a pending draw even when _process won't run again.
    if what == NOTIFICATION_VISIBILITY_CHANGED and _reflecting and not is_visible_in_tree():
        _suspend_mirror()


func _process(delta: float) -> void:
    if not _mirror:
        return
    var viewport := get_viewport()
    var viewer := viewport.get_camera_3d()
    if not viewer or not is_visible_in_tree():
        _suspend_mirror()
        return
    var pose := viewer.get_camera_transform()
    if pose.origin.y <= _water_y:
        _suspend_mirror()
        return
    _sync_sun()
    var waking := not _reflecting
    if waking:
        _reflecting = true
        _surface.set_shader_parameter("reflect_scene", true)
    # UI units are unrelated to the physical HDR image on high DPI displays.
    var output := Vector2(get_window().size)
    var scale_3d := minf(1.0, viewport.scaling_3d_scale)
    var dims := Vector2i((output*(0.75*scale_3d)).round()).max(Vector2i(2,2))
    if mirror_pixels != Vector2i.ZERO:
        dims = mirror_pixels
    var resized := dims != _mirror.size
    if resized:
        _mirror.size = dims
    var projection := viewer.get_camera_projection()
    var mask := viewer.cull_mask & ~SURFACE_LAYER
    var changed := waking or resized or projection != _viewer_projection or mask != _eye.cull_mask
    if changed:
        _viewer_projection = projection
        _eye.projection = viewer.projection
        _eye.keep_aspect = viewer.keep_aspect
        _eye.size = viewer.size
        _eye.fov = viewer.fov
        _eye.near = viewer.near
        _eye.far = viewer.far
        _eye.frustum_offset = viewer.frustum_offset * Vector2(1,-1)
        _eye.cull_mask = mask
    if waking or pose != _viewer_pose:
        _viewer_pose = pose
        var horizontal := Vector3(1.0, -1.0, 1.0)
        pose.origin.y = 2.0 * _water_y - pose.origin.y
        pose.basis = Basis(
            pose.basis.x * horizontal, -pose.basis.y * horizontal, pose.basis.z * horizontal
        )
        _eye.global_transform = pose
        changed = true
    _idle_time += delta
    if changed or _idle_time + 0.000001 >= _idle_period():
        refresh_reflection()


func _setup_streams(fixtures: Array, high: bool) -> void:
    var jets := PackedInt32Array()
    var curtains := PackedInt32Array()
    var airtime := 0.0
    var motor_count := 0
    var motors := PackedInt32Array()
    for index in fixtures.size():
        var fixture: Dictionary = fixtures[index]
        var motor := int(fixture.get("direction_index", -1))
        motor_count = maxi(motor_count, motor + 1)
        if motor >= 0 and fixture.get("role", "jet") == "jet":
            motors.append(index)
        # The exporter tests every pressure sample in the playback interval.
        # Skip only the particle geometry of proven dry jets. Their motors,
        # meshes, lamp samples and the original channel slots stay intact.
        if fixture.get("active", true) == false:
            continue
        var p: Array = fixture.position
        var drop := maxf(0.0, p[1] - _water_y)
        var height := _launch_height(fixture)
        if fixture.get("role") == "curtain":
            curtains.append(index)
            airtime = maxf(airtime, sqrt(2.0 * drop / 9.81))
        else:
            jets.append(index)
            var duration := sqrt(2.0 * height / 9.81) + sqrt(2.0 * (height + drop) / 9.81)
            airtime = maxf(airtime, duration)
    var rows := clampi(ceili(airtime * LAUNCH_HZ) + 12, 12, 512)
    _emission = Image.create_empty(fixtures.size(), rows, false, Image.FORMAT_RGBA8)
    _history = ImageTexture.create_from_image(_emission)
    _streams = ShaderMaterial.new()
    _streams.shader = STREAMS
    _streams.set_shader_parameter("launches", _history)
    _streams.set_shader_parameter("turbulence", _wave_texture)
    _streams.set_shader_parameter("water_y", _water_y)
    _streams.set_shader_parameter("launch_hz", float(LAUNCH_HZ))

    if motor_count > 0 and motor_count <= fixtures.size():
        if _roll_slots.size() == motor_count:
            _moving = _roll_slots.duplicate()
        else:
            _moving.resize(motor_count)
            _moving.fill(-1)
        _headings.resize(motor_count)
        _pressures.resize(motor_count)
        for index in motors:
            _moving[int(fixtures[index].direction_index)] = index * 4
        # Keep the controller's 8-bit input intact. Rounding the filtered
        # heading again makes 20 m throws jump up to 16 cm per step.
        _axis_strip = Image.create_empty(motor_count, 1, false, Image.FORMAT_RGBAH)
        _orientation = Image.create_empty(motor_count, rows, false, Image.FORMAT_RGBAH)
        _orientation.fill(Color8(128, 128, 128))
        _rotations = ImageTexture.create_from_image(_orientation)
        _streams.set_shader_parameter("axes", _rotations)
    if not jets.is_empty():
        _add_batch(fixtures, jets, high, false)
    if not curtains.is_empty():
        _add_batch(fixtures, curtains, high, true)
    var rig := RIG.build(_nozzle_mesh, fixtures, _streams)
    _joints = rig.motion
    add_child(rig)
    _lamps = rig.get_node("WetLampRings").multimesh.mesh.material


# Match FountainSimulation::rebuild, including the vario head adjustment.
static func _launch_height(fixture: Dictionary) -> float:
    var gain := 1.15 if fixture.get("role") == "vario" else 1.0
    return clampf(float(fixture.get("max_height_m", 12.0)) * gain, 0.2, 250.0)


# Legacy role sizes describe an observed column after it leaves the nozzle.
# Old stage exports never recorded provenance. Only the common catalogue
# fallback is inferred there. The physical lip stays in the first basis axis.
static func _column_radius(fixture: Dictionary, lip: float) -> float:
    if fixture.get("nozzle_radius_authored", not is_equal_approx(lip, 0.008)):
        return lip
    match fixture.get("role", "jet"):
        "airburst": return 0.070
        "vario": return 0.060
        "mist": return 0.150
        "curtain": return 0.065
        "fan", "film", "waterscreen", "mist_curtain": return 0.012
        _: return 0.050


func _add_batch(fixtures: Array, slots: PackedInt32Array, high: bool, curtain: bool) -> void:
    const Waterline := preload("res://rig/waterline.gd")
    var split := high and not curtain
    var pass_id := MESHES.Pass.REFLECTED if split else MESHES.Pass.ALL
    var batch := _pool(slots.size(), MESHES.make(high, slots.size(), curtain, false, pass_id))
    var fine := _pool(slots.size(), MESHES.make(high, slots.size(), false, false, MESHES.Pass.EYE_ONLY)) if split else null
    var detail := Detail.new() if split else null
    var bounds := AABB()
    for index in slots.size():
        var fixture: Dictionary = fixtures[slots[index]]
        var p: Array = fixture.position
        var origin := Vector3(p[0], p[1], p[2])
        var angles: Array = fixture.get("rotation_deg", [0, 0, 0])
        var euler := Vector3(angles[0], angles[1], angles[2]) * PI / 180.0
        var height := _launch_height(fixture)
        var radius := clampf(fixture.get("nozzle_radius_m", 0.05), 0.002, 0.5)
        var motor := int(fixture.get("direction_index", -1))
        if not _orientation or motor >= _orientation.get_width():
            motor = -1
        var family := Waterline.stream_type(fixture.get("role", "jet"), fixture.get("equipment_id", ""))
        var basis := Basis.from_euler(euler).scaled(Vector3.ONE * radius)
        # Preserve the axis direction while packing its visible column size.
        basis.y = basis.y.normalized() * _column_radius(fixture, radius)
        var pivot: Array = fixture.get("pivot_position", [])
        var arm := float(fixture.get("pivot_radius", 0.0))
        if motor >= 0 and pivot.size() == 3 and arm > 0.0:
            origin = Vector3(pivot[0], pivot[1], pivot[2])
            basis.z = basis.z.normalized() * (1.0 + arm)
        var pose := Transform3D(basis, origin)
        var channels := Color(slots[index], motor, family, height)
        batch.set_instance_transform(index, pose)
        batch.set_instance_custom_data(index, channels)
        if detail:
            fine.set_instance_transform(index, pose)
            fine.set_instance_custom_data(index, channels)
            detail.register(pose, channels)
        var reach := height * 2.0 + maxf(0.0, origin.y - _water_y) + 5.0
        var extent := AABB(origin, Vector3.ZERO).grow(reach)
        bounds = extent if index == 0 else bounds.merge(extent)
    _attach("FallingCurtains" if curtain else "TurbulentJets", batch, bounds, SPRAY_LAYER)
    if detail:
        _attach("FineSpray", fine, bounds, SURFACE_LAYER)
        detail.layers = SURFACE_LAYER
        detail.custom_aabb = bounds
        detail.setup(_streams)
        add_child(detail)


static func _pool(count: int, geometry: Mesh) -> MultiMesh:
    var pool := MultiMesh.new()
    pool.transform_format = MultiMesh.TRANSFORM_3D
    pool.use_custom_data = true
    pool.instance_count = count
    pool.mesh = geometry
    return pool


func _attach(label: String, pool: MultiMesh, bounds: AABB, layer: int) -> void:
    var spray := MultiMeshInstance3D.new()
    spray.name = label
    spray.custom_aabb = bounds
    spray.multimesh = pool
    spray.layers = layer
    spray.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    spray.material_override = _streams
    add_child(spray)


func sync_light(day: float = -1.0) -> void:
    if day >= 0.0 and day != _daylight:
        _daylight = day
        refresh_reflection()
    _sync_sun()


func _sync_sun() -> void:
    if not _surface or not is_instance_valid(_sun):
        return
    var direction := _sun.global_basis.z
    var color := _sun.light_color
    var sunlight := Vector3(color.r, color.g, color.b) * _sun.light_energy
    if direction == _sun_dir and sunlight == _sunlight:
        return
    _sun_dir = direction
    _sunlight = sunlight
    _surface.set_shader_parameter("sun_dir", direction)
    _surface.set_shader_parameter("sunlight", sunlight)
    refresh_reflection()


func begin_park() -> void:
    var row := posmod(_tick, _orientation.get_height()) if _orientation and _tick >= 0 else 0
    if not park.active or park.closed:
        if _cap and _cap.multimesh:
            _cap_home = _cap._phase.duplicate()
        _cap_position = -1.0
    park.begin(_orientation, row)
    _apply_park()


func advance_park(delta: float, close: bool) -> bool:
    if not park.advance(delta, close):
        return false
    _apply_park()
    return true


func _apply_park() -> void:
    park_gain = clampf(1.0 - ParkPose.smoother(park.progress), 0.0, 1.0)
    if _joints:
        _joints.set_park(park.texture, park.active)
    if _spots:
        _spots.set_park(park.image if park.active else null, park_gain)
    if _streams:
        _streams.set_shader_parameter("park_visibility", park_gain)
    if _lamps:
        _lamps.set_shader_parameter("park_gain", park_gain)
    if _cap and _cap.multimesh and _cap_position != park.cap_progress:
        # A single pass, independent of the cap's user-controlled overrides.
        # Calling set_manual per nozzle would rebuild the whole batch N times.
        _cap_position = park.cap_progress
        for i in mini(_cap_home.size(), _cap._phase.size()):
            _cap._turn(i, ParkPose.cap_open(_cap_position, _cap_home[i]))
        _cap._update_jets()
    refresh_reflection()


func animate(seconds: float, samples: PackedByteArray, directions: PackedByteArray = PackedByteArray(),
        parked_seek := false) -> void:
    var roll_frame := _roll_frame(seconds) if _roll_count else -1
    if seconds != _last_time or samples != _latest or directions != _prior_axes or roll_frame != _prior_roll_frame:
        refresh_reflection()
        _last_time = seconds

    if not _mirror:
        _sync_sun()
    if not _streams:
        return
    _streams.set_shader_parameter("clock", seconds)
    if not _emission or samples.size() != _emission.get_width() * 4:
        return
    if parked_seek:
        _tick = -1
        _restore_axes = null
        _restore_flow.clear()
        if _cap:
            _cap._last = -1.0
    if _cap:
        _cap.sample(seconds,samples)
        _cap_position = -1.0
    var tick := floori(seconds * LAUNCH_HZ + 0.0001)
    var rows := _emission.get_height()
    _streams.set_shader_parameter("row", posmod(tick, rows))
    _lamps.set_shader_parameter("row", posmod(tick, rows))
    _joints.set_row(posmod(tick, rows))
    _streams.set_shader_parameter("subtick", maxf(0.0, seconds * LAUNCH_HZ - tick))
    if tick == _tick and _latest == samples and directions == _prior_axes and roll_frame == _prior_roll_frame:
        return
    # Native water simulation commits launches at 30 Hz. On a seek establish a
    # steady-state plume at the new value, without replaying old hydraulic data.
    var elapsed := tick - _tick
    var fill := rows if _tick < 0 or elapsed < 0 or elapsed > LAUNCH_HZ / 2 else maxi(1, elapsed)
    if _orientation and directions.size() == _orientation.get_width() * 3:
        # Substep only the short moving-head history on a missed launch tick.
        # Upload both textures once, even when multiple rows were filled.
        var count := fill if fill < rows else 1
        for i in count:
            var time := tick - count + 1 + i
            var jets := samples.duplicate()
            if _restore_axes and _restore_flow.size() == samples.size() and _restore_axes.get_size() == _axis_strip.get_size():
                jets = _restore_launch()
            else:
                var pose := _roll_frame(float(time) / LAUNCH_HZ) if _roll_count and time != tick else roll_frame
                _steer(jets, directions, fill == rows, pose)
            var n := rows if fill == rows else 1
            _append_strip(_orientation, _axis_strip, time, n)
            _append(_emission, jets, time, n)
        _rotations.update(_orientation)
        _prior_axes = directions.duplicate()
        _prior_roll_frame = roll_frame
    else:
        _append(_emission, samples, tick, fill)
    _history.update(_emission)
    if _spots: _spots.sample(posmod(tick,rows))
    # The caller may edit a reusable packet while the timeline is paused.
    # Snapshot accepted launches only; subticks never copy either buffer.
    _latest = samples.duplicate()
    _tick = tick
    if parked_seek:
        begin_park()
    elif park.active:
        _restore_axes = null
        _restore_flow.clear()
        _apply_park()


func _restore_launch() -> PackedByteArray:
    _axis_strip = _restore_axes
    for motor in _moving.size():
        if _moving[motor] < 0:
            continue
        var pixel := _axis_strip.get_pixel(motor, 0)
        _headings[motor] = Vector3(pixel.r, pixel.g, pixel.b) * 255.0 - Vector3.ONE * 128.0
        _pressures[motor] = _restore_flow[_moving[motor]]
    return _restore_flow


# Preview only. Smooth mechanical slew and pump response on the moving
# heads, never the raw bank, LED channels, closed valves or airbursts.
# A seek snaps the history to its recorded pressure and heading.
func _steer(jets: PackedByteArray, axes: PackedByteArray, reset: bool, roll_frame := -1) -> void:
    for motor in _moving.size():
        var slot := _moving[motor]
        var k := motor * 3
        if slot < -1 and roll_frame >= 0:
            var j := roll_frame * _roll_stride + k
            var pose := Color8(_roll_axes[j], _roll_axes[j + 1], _roll_axes[j + 2])
            # All 256 turns are exact in half-float. Alpha 1 stays reserved
            # for legacy headings and for every motor without a roll stream.
            pose.a = float(_rolls[roll_frame * _roll_count - slot - 2]) / 256.0
            _axis_strip.set_pixel(motor, 0, pose)
            continue
        if slot < 0:
            _axis_strip.set_pixel(motor, 0, Color8(axes[k], axes[k+1], axes[k+2]))
            continue
        var target := Vector3(axes[k], axes[k+1], axes[k+2]) - Vector3.ONE * 128.0
        var pressure := float(jets[slot])
        if not reset and pressure > 0.0 and _pressures[motor] > 0.0:
            var direction := _headings[motor].lerp(target, 0.135)
            if direction.length_squared() > 0.01:
                target = direction.normalized() * 127.0
            # FountainSimulation's default 30 Hz rise / decay response.
            pressure = lerpf(_pressures[motor], pressure, 0.24 if pressure > _pressures[motor] else 0.38)
            jets[slot] = roundi(pressure)
        var encoded := (target + Vector3.ONE * 128.0) / 255.0
        _axis_strip.set_pixel(motor, 0, Color(encoded.x, encoded.y, encoded.z))
        _headings[motor] = target
        _pressures[motor] = pressure


func _append(dst: Image, bytes: PackedByteArray, tick: int, fill: int) -> void:
    var strip := Image.create_from_data(dst.get_width(), 1, false, dst.get_format(), bytes)
    _append_strip(dst, strip, tick, fill)


func _append_strip(dst: Image, strip: Image, tick: int, fill: int) -> void:
    var bounds := Rect2i(Vector2i.ZERO, strip.get_size())
    for i in fill:
        dst.blit_rect(strip, bounds, Vector2i(0, posmod(tick - i, dst.get_height())))
