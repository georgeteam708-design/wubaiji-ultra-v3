extends SceneTree
## Run with --headless --audio-driver Dummy --path game --script <absolute test path>.
## For pixel checks use an isolated Forward+ desktop and append -- --gpu.
const Basin := preload("res://water/basin.gd")
const Nozzle := preload("res://water/nozzle.gd")
const Pulses := preload("res://water/pulses.gd")
const Streams := preload("res://water/stream_mesh.gd")
const STREAM_SHADER := preload("res://water/streams.gdshader")
const FPS := 50
const CHARGE := 160
const DEPTH := 2.0
const HEIGHT := 8.0
const SHOT := 0.12
const LAMP := Vector3(1.0, 0.0, 0.0)
const SIZE := Vector2i(288, 160)

var _view := SubViewport.new()
var _camera := Camera3D.new()
var _events := Pulses.new()
var _spray := ShaderMaterial.new()
var _lamp: ShaderMaterial
var _checks := 0
var _failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(valid: bool, message: String) -> void:
    _checks += 1
    if not valid:
        _failures += 1
        push_error(message)


func _patch() -> ArrayMesh:
    # Isolate the actual wet-air quad, excluding airborne water, impacts
    # and the independent specular return. Preserve the production UV layout.
    var mesh := Streams.make(true, 1, false, false, Streams.Pass.EYE_ONLY)
    var arrays := mesh.surface_get_arrays(0)
    var seeds: PackedVector2Array = arrays[Mesh.ARRAY_TEX_UV2]
    var indices := PackedInt32Array()
    for vertex in arrays[Mesh.ARRAY_INDEX]:
        if seeds[vertex].x == 5.0: indices.append(vertex)
    _check(indices.size() == 6, "one production scattering quad")
    arrays[Mesh.ARRAY_INDEX] = indices
    var isolated := ArrayMesh.new()
    if indices.size() == 6: isolated.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
    return isolated


func _setup() -> void:
    _view.size = SIZE
    _view.world_3d = World3D.new()
    _view.use_hdr_2d = true
    _view.use_taa = false
    _view.use_debanding = false
    _view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    root.add_child(_view)
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color.BLACK
    env.ambient_light_source = Environment.AMBIENT_SOURCE_DISABLED
    env.reflected_light_source = Environment.REFLECTION_SOURCE_DISABLED
    env.tonemap_mode = Environment.TONE_MAPPER_LINEAR
    _view.world_3d.environment = env
    RenderingServer.global_shader_parameter_set("stage_daylight", 0.0)
    RenderingServer.global_shader_parameter_set("stage_water_level", 0.0)
    RenderingServer.global_shader_parameter_set("stage_weather", Vector4.ZERO)
    RenderingServer.global_shader_parameter_set("stage_haze", Vector4.ZERO)
    _camera.fov = 5.0
    _view.add_child(_camera)
    _camera.look_at_from_position(Vector3(0.5, 16, 17), LAMP * 0.5)
    _camera.make_current()

    var bank := PackedByteArray()
    for frame in 7 * FPS:
        var press := frame >= FPS and (frame < 5 * FPS or frame >= 6 * FPS)
        bank.append_array(PackedByteArray([CHARGE if press else 0, 255, 255, 255]))
    var fixture := {"role": "airburst", "position": [0,-DEPTH,0], "shot_seconds": SHOT,
        "lamp_positions": [[LAMP.x,LAMP.y,LAMP.z]], "max_height_m": HEIGHT}
    _spray.shader = STREAM_SHADER
    var rows := Image.create_from_data(1, 7 * FPS, false, Image.FORMAT_RGBA8, bank)
    _spray.set_shader_parameter("launches", ImageTexture.create_from_image(rows))
    _spray.set_shader_parameter("launch_hz", float(FPS))
    _spray.set_shader_parameter("water_y", 0.0)
    _events.setup(_spray, [fixture], bank, FPS)
    _check(_spray.get_shader_parameter("has_burst_events") == true, "real pulse history enabled")
    var pool := Basin._pool(1, _patch())
    pool.set_instance_transform(0, Transform3D(Basis.IDENTITY.scaled(Vector3.ONE * 0.07), Vector3.DOWN * DEPTH))
    pool.set_instance_custom_data(0, Color(0, -1, Streams.family(fixture.role), HEIGHT))
    var spray := MultiMeshInstance3D.new()
    spray.multimesh = pool
    spray.material_override = _spray
    spray.custom_aabb = AABB(Vector3.ZERO, Vector3.ZERO).grow(4)
    _view.add_child(spray)
    # Use the same RGB row for a genuine emitter in a separate readback region.
    var assembly := Nozzle.build(null, [fixture], _spray)
    _view.add_child(assembly)
    var ring: MultiMeshInstance3D = assembly.get_node("WetLampRings")
    _lamp = ring.multimesh.mesh.surface_get_material(0)
    _check(_lamp.get_shader_parameter("launches") == _spray.get_shader_parameter("launches"), "shared RGB source")


func _energy(image: Image, position: Vector3) -> float:
    var center := Vector2i(_camera.unproject_position(position))
    var sum := 0.0
    for y in range(center.y - 18, center.y + 19):
        for x in range(center.x - 18, center.x + 19):
            sum += image.get_pixel(x,y).get_luminance()
    return sum


func _run() -> void:
    _setup()
    var requested := OS.get_cmdline_user_args().has("--gpu")
    var gpu := requested and RenderingServer.get_rendering_device() != null
    if requested: _check(gpu, "--gpu requires a real rendering device")
    if not gpu: print("BURST_LIGHT SKIP GPU readback, checking event and lamp bindings")
    # The submerged head starts below the waterline. Its first packet
    # reaches the surface later than the valve's entire open interval.
    var speed := sqrt(2.0 * 9.81 * HEIGHT * CHARGE / 255.0)
    var delay := 2.0 * DEPTH / (speed + sqrt(speed * speed - 2.0 * 9.81 * DEPTH))
    _check(delay > SHOT, "nontrivial crossing delay")
    var samples := [0.9, 1.06, 1.0 + delay + 0.06, 1.0 + delay + SHOT + 0.15,
        4.8, 6.0 + delay + 0.06, 4.8]
    for index in samples.size():
        var time: float = samples[index]
        var row := floori(time * FPS)
        _events.sample(time)
        _spray.set_shader_parameter("clock", time)
        _spray.set_shader_parameter("row", row)
        _lamp.set_shader_parameter("row", row)
        var pulse := _events._image.get_pixel(0,0)
        var expected := Color(6 if time > 6 else 1, CHARGE / 255.0, SHOT, 0) if time >= 1 else Pulses.EMPTY
        _check(pulse.is_equal_approx(expected), "event time, pressure and width at %.3f" % time)
        if not gpu: continue
        for frame in 4: await RenderingServer.frame_post_draw
        var image := _view.get_texture().get_image()
        if not image or image.get_size() != SIZE:
            _check(false, "missing HDR readback")
            break
        var spray := _energy(image, Vector3.ZERO)
        var glass := _energy(image, LAMP)
        print("BURST_LIGHT t=%.3f scatter=%.6f lens=%.6f" % [time, spray, glass])
        _check(glass > 0.01, "lamp remains lit at %.3f" % time)
        if index in [2,5]:
            _check(spray > 0.01, "discharge lights the waterline at %.3f" % time)
        else:
            _check(spray < 0.0001, "no wet-air highlight outside discharge at %.3f" % time)
    _view.free()
    await process_frame
    print("BURST_LIGHT gpu=", gpu, " checks=", _checks, " failures=", _failures)
    quit(1 if _failures else 0)
