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
var _moving := PackedInt32Array()
var _headings := PackedVector3Array()
var _pressures := PackedFloat32Array()
var _mirror_frames := 0
var mirror_pixels:=Vector2i.ZERO
var _viewer_pose := Transform3D.IDENTITY
var _viewer_projection := Projection()
var _last_time := -INF
const FollowSpots:=preload("res://rig/follow_spots.gd")
var _spots:FollowSpots
const Cap:=preload("res://rig/cap.gd")
var _cap:Cap


func setup(world_key: String, fixtures: Array, water_y: float, high: bool, jet_path: String = "") -> void:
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
    _moving.clear()
    _headings.clear()
    _pressures.clear()
    _emission = null
    _history = null
    _mirror = null
    _eye = null
    _tick = -1
    _last_time = -INF
    refresh_reflection()
    _latest = PackedByteArray()
    _water_y = water_y
    RenderingServer.global_shader_parameter_set("stage_water_level", water_y)
    _sun = get_tree().get_first_node_in_group("sun") as DirectionalLight3D
    _surface = ShaderMaterial.new()
    _surface.shader = SURFACE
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
        _cap=Cap.new()
        add_child(_cap)
        _cap.setup(fixtures,jet_path.get_base_dir())
    set_process(high)


func _setup_mirror() -> void:
    _mirror = SubViewport.new()
    _mirror.name = "WaterReflection"
    _mirror.render_target_update_mode = SubViewport.UPDATE_DISABLED
    _mirror.gui_disable_input = true
    _mirror.use_hdr_2d = true
    _mirror.positional_shadow_atlas_size = 0
    add_child(_mirror)
    _eye = Camera3D.new()
    _eye.cull_mask = 0xfffff & ~SURFACE_LAYER
    _mirror.add_child(_eye)
    _surface.set_shader_parameter("mirror", _mirror.get_texture())
    process_priority = 90
    _process(0.0)


## Call after changing props or lighting while the show and camera are paused.
func refresh_reflection() -> void:
    _mirror_frames = 3


func _process(_delta: float) -> void:
    if not _mirror:
        return
    var viewer := get_viewport().get_camera_3d()
    var enabled := viewer != null and is_visible_in_tree() and viewer.global_position.y > _water_y
    if not enabled:
        _mirror.render_target_update_mode = SubViewport.UPDATE_DISABLED
        _surface.set_shader_parameter("reflect_scene", false)
        refresh_reflection()
        return
    # UI layout units are unrelated to the physical HDR image on high DPI displays.
    var output:=Vector2(get_window().size)
    var render_scale:=minf(1.0,get_viewport().scaling_3d_scale)
    var dims:=Vector2i((output*(0.75*render_scale)).round()).max(Vector2i(2,2))
    if mirror_pixels!=Vector2i.ZERO: dims=mirror_pixels
    var pose := viewer.get_camera_transform()
    var projection := viewer.get_camera_projection()
    if dims != _mirror.size or pose != _viewer_pose or projection != _viewer_projection:
        refresh_reflection()
    if _mirror_frames == 0:
        if _mirror.render_target_update_mode != SubViewport.UPDATE_DISABLED:
            _mirror.render_target_update_mode = SubViewport.UPDATE_DISABLED
        return
    _mirror_frames -= 1
    _viewer_pose = pose
    _viewer_projection = projection
    _surface.set_shader_parameter("reflect_scene", true)
    _mirror.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    if dims != _mirror.size:
        _mirror.size = dims
    _eye.projection = viewer.projection
    _eye.keep_aspect = viewer.keep_aspect
    _eye.size = viewer.size
    _eye.fov = viewer.fov
    _eye.near = viewer.near
    _eye.far = viewer.far
    _eye.cull_mask = viewer.cull_mask & ~SURFACE_LAYER
    var horizontal := Vector3(1.0, -1.0, 1.0)
    pose.origin.y = 2.0 * _water_y - pose.origin.y
    pose.basis = Basis(
        pose.basis.x * horizontal, -pose.basis.y * horizontal, pose.basis.z * horizontal
    )
    _eye.global_transform = pose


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


func _add_batch(fixtures: Array, slots: PackedInt32Array, high: bool, curtain: bool) -> void:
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
        var family := MESHES.family(fixture.get("role", "jet"))
        var basis := Basis.from_euler(euler).scaled(Vector3.ONE * radius)
        # The shader uses the first two basis columns for emitter radius
        # and direction. The third can carry arm length without a new texture.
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


func sync_light() -> void:
    if not _surface:
        return
    _sync_sun()
    refresh_reflection()


func _sync_sun() -> void:
    if is_instance_valid(_sun):
        _surface.set_shader_parameter("sun_dir", _sun.global_basis.z)
        var sunlight := Vector3(_sun.light_color.r, _sun.light_color.g, _sun.light_color.b) * _sun.light_energy
        _surface.set_shader_parameter("sunlight", sunlight)
        if _streams:
            _streams.set_shader_parameter("sun_dir", _sun.global_basis.z)
            _streams.set_shader_parameter("sunlight", sunlight)


func animate(seconds: float, samples: PackedByteArray, directions: PackedByteArray = PackedByteArray()) -> void:
    if seconds != _last_time or samples != _latest or directions != _prior_axes:
        refresh_reflection()
        _last_time = seconds

    _sync_sun()
    if not _streams:
        return
    _streams.set_shader_parameter("clock", seconds)
    if not _emission or samples.size() != _emission.get_width() * 4:
        return
    if _cap: _cap.sample(seconds,samples)
    var tick := floori(seconds * LAUNCH_HZ + 0.0001)
    var rows := _emission.get_height()
    _streams.set_shader_parameter("row", posmod(tick, rows))
    _lamps.set_shader_parameter("row", posmod(tick, rows))
    _joints.set_row(posmod(tick, rows))
    _streams.set_shader_parameter("subtick", maxf(0.0, seconds * LAUNCH_HZ - tick))
    if tick == _tick and _latest == samples and directions == _prior_axes:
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
            var jets := samples.duplicate()
            _steer(jets, directions, fill == rows)
            var time := tick - count + 1 + i
            var n := rows if fill == rows else 1
            _append_strip(_orientation, _axis_strip, time, n)
            _append(_emission, jets, time, n)
        _rotations.update(_orientation)
        _prior_axes = directions
    else:
        _append(_emission, samples, tick, fill)
    _history.update(_emission)
    if _spots: _spots.sample(posmod(tick,rows))
    _latest = samples
    _tick = tick


# Preview only. Smooth mechanical slew and pump response on the moving
# heads, never the raw bank, LED channels, closed valves or airbursts.
# A seek snaps the history to its recorded pressure and heading.
func _steer(jets: PackedByteArray, axes: PackedByteArray, reset: bool) -> void:
    for motor in _moving.size():
        var slot := _moving[motor]
        var k := motor * 3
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
