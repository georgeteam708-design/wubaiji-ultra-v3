extends SceneTree
## --headless --path game --script <absolute script path> runs the fixture checks.
## On an isolated Forward+ desktop append -- --gpu [--out <absolute folder>].
## Measure linear HDR, before any optional preview conversion. No DMX or audio.
const Basin := preload("res://water/basin.gd")
const Binding := preload("res://rig/waterline.gd")
const ParkPose := preload("res://rig/park_pose.gd")
const Spots := preload("res://rig/follow_spots.gd")
const VIEW_SIZE := Vector2i(640, 900)
const TIME_S := 7.375
const HEIGHT := 6.8
const AXIS := Vector3.UP
const TEST_RGB := Color8(154, 223, 201)
const ALL_THREE := 0b111
const OFFSETS := [
    Vector3(0, 0.239, 0.149),
    Vector3(0.129037785, 0.239, -0.0745),
    Vector3(-0.129037785, 0.239, -0.0745),
]
var _view := SubViewport.new()
var _camera := Camera3D.new()
var _basin := Basin.new()
var _occluder := MeshInstance3D.new()
var _origin: Vector3
var _out := ""
var _checks := 0
var _failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(label)


func _fixture() -> Dictionary:
    var row := {"id":"probe", "role":"jet", "direction_index":0, "family":"two_axis_jet",
        "position":[0,0,0], "max_height_m":HEIGHT, "nozzle_radius_m":0.008}
    if FileAccess.file_exists("res://content/rig.json"):
        return Binding.resolve({"fixtures":[row]}, "res://content").fixtures[0]
    # The source-only checkout has no baked catalogue. Exercise the same
    # default selection and mount transform using the exported bind geometry.
    var oase := {"equipment_id":"jet_oase","floor":0.0,"anchor":[-0.185,-0.947,0.0],
        "outlet":[-0.185,1.404,0.0],"pivot":[-0.185,0.759,0.0],"radius":0.645,
        "lamps":[[-0.185,0.998,0.149],[-0.055962215,0.998,-0.0745],[-0.314037785,0.998,-0.0745]]}
    return Binding._bind(row, {"jet_oase":oase}, {}, true)


func _setup() -> bool:
    _view.size = VIEW_SIZE
    _view.world_3d = World3D.new()
    _view.use_hdr_2d = true
    _view.use_taa = false
    _view.use_debanding = false
    _view.gui_disable_input = true
    _view.positional_shadow_atlas_size = 4096
    _view.render_target_update_mode = SubViewport.UPDATE_ALWAYS
    root.add_child(_view)
    var env := Environment.new()
    env.background_mode = Environment.BG_COLOR
    env.background_color = Color.BLACK
    env.ambient_light_source = Environment.AMBIENT_SOURCE_DISABLED
    env.reflected_light_source = Environment.REFLECTION_SOURCE_DISABLED
    env.tonemap_mode = Environment.TONE_MAPPER_LINEAR
    env.tonemap_exposure = 0.25
    _view.world_3d.environment = env
    var sun := DirectionalLight3D.new()
    sun.light_energy = 0.0
    sun.add_to_group("sun")
    _view.add_child(sun)
    RenderingServer.global_shader_parameter_set("stage_daylight", 0.0)
    RenderingServer.global_shader_parameter_set("stage_weather", Vector4.ZERO)
    RenderingServer.global_shader_parameter_set("stage_haze", Vector4.ZERO)
    var fixture := _fixture()
    _check(fixture.get("equipment_id","") == "jet_oase", "default two-axis head")
    _check(ParkPose.lamp_mount(fixture) == "sleeve", "OASE moves around the nozzle hub")
    _check(fixture.get("lamp_positions",[]).size() == 3, "three native lenses")
    _origin = Basin.RIG.Assets.vec(fixture.position)
    var pivot := _origin - AXIS * 0.645
    _check(Basin.RIG.Assets.vec(fixture.pivot_position).distance_to(pivot) < 0.00001, "nozzle pivot")
    for k in mini(3, fixture.lamp_positions.size()):
        var bound := Basin.RIG.Assets.vec(fixture.lamp_positions[k])
        _check(bound.distance_to(pivot + OFFSETS[k]) < 0.00001, "native sleeve seat %d" % k)
    _view.add_child(_camera)
    _camera.position = _origin + Vector3(0, HEIGHT * 0.48, 9.0)
    _camera.fov = 52.0
    _camera.current = true
    _view.add_child(_basin)
    _basin.setup("tide", [fixture], Binding._automatic([fixture]), true)
    _basin.sync_light(0.0)
    _check(_basin._sun == sun and sun.light_energy == 0.0, "no key light")
    # Keep only the production spray. Neither ripples driven by TIME nor
    # hardware shadows should enter the isolated direct-light measurement.
    _basin.get_node("Lake").hide()
    _basin.get_node("HydraulicDisplay").hide()
    _basin._spots.set_process(false)
    var box := BoxMesh.new()
    box.size = Vector3(4.0,0.20,4.0)
    _occluder.mesh = box
    _occluder.position = _origin + AXIS * 2.7
    _occluder.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_SHADOWS_ONLY
    _occluder.hide()
    _view.add_child(_occluder)
    return true


func _pose(rgb: Color, mask: int, blocked: bool) -> void:
    var packet := PackedByteArray([255,rgb.r8,rgb.g8,rgb.b8])
    var axis := PackedByteArray([128,255,128])
    # Force a seek in both directions. Every flight cohort has the same RGB
    # and identical launch phase regardless of the preceding test case.
    _basin.animate(TIME_S + 1.0,packet,axis)
    _basin.animate(TIME_S,packet,axis)
    _basin._spots._process(0.12)
    var lit := rgb != Color.BLACK
    var heads := Spots.EMPTY_HEADS
    var weights := Vector4.ZERO
    if lit:
        heads.x = 0.0
        weights.x = 1.0
    var material := _basin._streams
    _check(material.get_shader_parameter("cluster_heads") == heads, "real pool owns slot zero only when lit")
    _check(material.get_shader_parameter("cluster_weights") == weights, "full physical weight below 13 m")
    var enabled := 0
    for child in _basin._spots.get_children():
        var lamp := child as SpotLight3D
        if not lamp or not lamp.visible:
            continue
        _check(lamp.shadow_enabled and lamp.light_energy > 0.0, "nearest rig casts real shadows")
        _check(lamp.light_color.is_equal_approx(rgb), "spot colour comes from launch texture")
        _check((-lamp.global_basis.z).dot(AXIS) > 0.999, "vertical optical axis")
        _check(is_equal_approx(lamp.spot_angle, 15.5), "sleeve optical aperture")
        if enabled < 3:
            var seat: Vector3 = _origin - AXIS * 0.645 + OFFSETS[enabled]
            _check(lamp.global_position.distance_to(seat) < 0.00001, "spot matches lens %d" % enabled)
        # Hide only the physical lights; never alter cluster weights or flow.
        lamp.visible = (mask & (1 << enabled)) != 0
        enabled += 1
    _check(enabled == (3 if lit else 0), "production light count before test isolation")
    _occluder.visible = blocked
    _basin.refresh_reflection()


func _energy(image: Image, bottom: float, top: float) -> Vector3:
    var a := _camera.unproject_position(_origin+Vector3(-0.7,top,0))
    var b := _camera.unproject_position(_origin+Vector3(0.7,bottom,0))
    var area := Rect2i(Vector2i(a),Vector2i(b-a)).intersection(Rect2i(Vector2i.ZERO,image.get_size()))
    var total := Vector3.ZERO
    for y in range(area.position.y,area.end.y):
        for x in range(area.position.x,area.end.x):
            var c := image.get_pixel(x,y)
            total += Vector3(c.r,c.g,c.b)
    return total


func _capture(label: String, rgb: Color, mask: int, blocked := false, analytic := false) -> Dictionary:
    _pose(rgb,mask,blocked)
    var material := _basin._streams
    var native_weights: Vector4 = material.get_shader_parameter("cluster_weights")
    if analytic:
        # Simulate the distant analytical fallback without changing the lens
        # transforms, shadow geometry, RGB, camera or pressure history.
        _check(mask == 0 and not blocked, "analytic reference excludes all physical beams")
        material.set_shader_parameter("cluster_weights", Vector4.ZERO)
    for i in 5:
        await RenderingServer.frame_post_draw
    var image := _view.get_texture().get_image()
    if analytic:
        # FollowSpots caches its last upload and will skip an unchanged value.
        material.set_shader_parameter("cluster_weights",native_weights)
    if not image or image.get_size() != VIEW_SIZE:
        _check(false,"missing HDR readback for "+label)
        return {"top":Vector3.ZERO,"base":Vector3.ZERO}
    var top := _energy(image,3.55,5.85)
    var base := _energy(image,1.72,2.25)
    print("WATER_LIGHT sample=",label," top=",top," lower=",base)
    if not _out.is_empty():
        image.convert(Image.FORMAT_RGBA8)
        image.linear_to_srgb()
        _check(image.save_png(_out.path_join(label+".png")) == OK,"save "+label)
    return {"top":top,"base":base}


func _pixels() -> bool:
    var dark := await _capture("off",Color.BLACK,0)
    var zero := await _capture("masked",TEST_RGB,0)
    var fallback := await _capture("analytic",TEST_RGB,0,false,true)
    var first := await _capture("single",TEST_RGB,0b001)
    var second := await _capture("second",TEST_RGB,0b010)
    var third := await _capture("third",TEST_RGB,0b100)
    var full := await _capture("three",TEST_RGB,ALL_THREE)
    var shadow := await _capture("shadow",TEST_RGB,ALL_THREE,true)
    var restored := await _capture("restored",TEST_RGB,ALL_THREE)
    var red := await _capture("red",Color.RED,ALL_THREE)
    var blue := await _capture("blue",Color.BLUE,ALL_THREE)
    var sum := Vector3.ONE
    # The water has no self-emission. At full cluster weight, hiding every
    # physical beam must leave both bands black, even with lit RGB channels.
    var darkness := sum.dot(dark.top+dark.base)
    var masked := sum.dot(zero.top+zero.base)
    _check(darkness < 0.001 and masked < 0.001, "no emission or analytical leak at full cluster weight")
    var direct := sum.dot(full.top-zero.top)
    var singles := Vector3(sum.dot(first.top-zero.top), sum.dot(second.top-zero.top), sum.dot(third.top-zero.top))
    var leak := sum.dot(shadow.top-zero.top)
    var lower := sum.dot(full.base-zero.base)
    var repeat_error := sum.dot((restored.top-full.top).abs())
    print("WATER_LIGHT direct=",direct," singles=",singles," shadow=",leak,
        " lower=",lower," repeat_error=",repeat_error)
    var top_model := sum.dot(fallback.top-zero.top)
    var lower_model := sum.dot(fallback.base-zero.base)
    print("WATER_LIGHT analytic_top=",top_model," analytic_lower=",lower_model,
        " analytic_over_real_top=",top_model/maxf(0.000001,direct),
        " analytic_over_real_lower=",lower_model/maxf(0.000001,lower)," masked=",masked)
    _check(top_model > 0.01 and lower_model > 0.001, "zero cluster weight activates analytical illumination")
    _check(sum.dot(full.top-dark.top) > 0.01,"RGB changes the upper column")
    _check(red.top.x > blue.top.x and blue.top.z > red.top.z,"red and blue drive the matching channels")
    for k in 3:
        _check(singles[k] > 0.001 and direct > singles[k] * 1.10, "lens %d contributes to the three-light sum" % k)
    _check(direct > 0.01 and absf(leak) < direct * 0.30,"shadow-only blocker removes upper direct light")
    _check(lower > 0.001 and absf(sum.dot(shadow.base-full.base)) < lower * 0.15,
        "column below the blocker stays lit")
    _check(repeat_error <= maxf(0.001,direct*0.03), "removing blocker restores original light")
    return true


func _run() -> void:
    var args := OS.get_cmdline_user_args()
    var gpu := args.has("--gpu")
    var folder := args.find("--out")
    if folder >= 0 and folder+1 < args.size():
        _out = args[folder+1]
        _check(DirAccess.make_dir_recursive_absolute(_out) == OK,"capture directory")
    var ready := _setup()
    _check(ready,"fixture and viewport setup completed")
    if ready and gpu:
        if RenderingServer.get_rendering_device() == null:
            _check(false,"--gpu needs a real Forward+ renderer")
        else:
            var measured := await _pixels()
            _check(measured, "completed all GPU comparisons")
    elif ready:
        _pose(Color.BLACK,0,false)
        _pose(TEST_RGB,1,false)
        _pose(TEST_RGB,ALL_THREE,true)
        _pose(Color.BLACK,0,false)
    _view.free()
    await process_frame
    print("WATER_LIGHT gpu=",gpu," checks=",_checks," failures=",_failures)
    quit(0 if _failures == 0 else 1)
