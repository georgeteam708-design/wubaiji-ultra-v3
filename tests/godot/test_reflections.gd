extends SceneTree
## Use the real camera, weather, light and GPU launch scheduler. The headless
## dummy backend cannot draw, so consume each queued frame as the renderer does.
const Basin := preload("res://water/basin.gd")
const Stage := preload("res://stage.gd")
const ONCE := SubViewport.UPDATE_ONCE
const OFF := SubViewport.UPDATE_DISABLED
var _checks := 0
var _failures := 0
var _pool := Basin.new()
var _camera := Camera3D.new()


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(label)


func _consume() -> bool:
    var mode := _pool._mirror.render_target_update_mode
    if mode == ONCE:
        _pool._mirror.render_target_update_mode = OFF
    return mode != OFF


func _frames(count: int, step: float = 1.0/60.0) -> int:
    var draws := 0
    for i in count:
        _pool._process(step)
        if _consume():
            draws += 1
    return draws


func _run() -> void:
    root.add_child(_camera)
    _camera.position = Vector3(1,5,4)
    root.add_child(_pool)
    _pool.setup("tide", [], 1.0, true)
    _check(_pool._mirror.render_target_update_mode == ONCE, "setup must not leave the viewport running")
    _check(_frames(120) == 1, "static setup draws only once")
    _pool.sync_light()
    _pool.sync_light()
    _check(_frames(30) == 0, "an unchanged sun stays asleep")
    _pool.refresh_reflection()
    _pool.refresh_reflection()
    _check(_frames(30) == 1, "property edits coalesce to one draw")
    _camera.set_cull_mask_value(4,false)
    _check(_frames(20) == 1 and not _pool._eye.get_cull_mask_value(4), "layer-only changes must invalidate")
    _camera_cases()
    _pool.free()
    _camera.free()
    _stage_cases()
    await process_frame
    print("REFLECTION checks=",_checks," failures=",_failures)
    quit(0 if _failures == 0 else 1)


func _camera_cases() -> void:
    var eye := _pool._eye
    _check(_pool._mirror.positional_shadow_atlas_size == 1024, "reflected local lights cast shadows")
    _check(not eye.get_cull_mask_value(20) and eye.get_cull_mask_value(19),
        "mirror sees coherent jets but excludes the lake and fine spray")
    _check(eye.position.is_equal_approx(Vector3(1,-3,4)), "eye reflected at actual pool level")
    var native_size := _pool._mirror.size
    var expected := Vector2i((Vector2(root.size)*0.75).round()).max(Vector2i(2,2))
    _check(native_size == expected, "native mirror density retained")
    _pool.mirror_pixels = Vector2i(1920,1080)
    _check(_frames(2) == 1 and _pool._mirror.size == _pool.mirror_pixels, "capture uses requested pixels")
    _pool.mirror_pixels = Vector2i.ZERO
    _check(_frames(2) == 1 and _pool._mirror.size == native_size, "capture restores native target")
    _camera.fov = 49.0
    _check(_frames(3) == 1 and eye.fov == 49.0, "lens-only update")
    _camera.set_frustum(2.4, Vector2(0.25,0.07), 0.1, 1500)
    _check(_frames(5) == 1 and eye.frustum_offset.is_equal_approx(Vector2(0.25,-0.07)),
        "asymmetric frustum is inverted vertically")
    _camera.set_perspective(45,0.1,1500)
    var draws := 0
    for i in 120:
        _camera.position.x += 0.01
        draws += _frames(1,1.0/120.0)
    _check(draws == 120 and eye.position.x == _camera.position.x, "camera is not rate-limited")
    _camera.position.y = 0.5
    _pool.refresh_reflection()
    _check(_frames(10) == 0, "below-water pose cancels pending frame")
    _camera.position.y = 5.0
    _check(_frames(10) == 1, "same camera pose must wake on resurfacing")


func _stage_cases() -> void:
    # Keep Stage outside the tree so no project or audio bootstrap can run.
    var before := Node.get_orphan_node_ids()
    var app := Stage.new()
    var owned := Node.get_orphan_node_ids().filter(func(id): return id not in before)
    _pool = app.basin
    root.add_child(app.stage)
    app.stage.add_child(app.camera)
    app.camera.position = Vector3(1,3,5)
    app.stage.add_child(app.weather)
    app.stage.add_child(app.climate)
    app.stage.add_child(_pool)
    app.playing = false
    app.climate.changed.connect(func():
        _pool.set_weather(app.climate.current_weather())
        if not app.playing: _pool.sync_light())
    var env := app.weather
    env._night = ImageTexture.new()
    env._sky_path = "res://".path_join(env.PRESETS.tide[0]+".hdr")
    var sky := ShaderMaterial.new()
    sky.shader = env.ATMOSPHERE
    env.environment.sky.sky_material = sky
    env.setup("tide","res://",true)
    app.climate.bind(env,app.camera,1.0)
    var fixtures := [{"position":[0,0,0], "direction_index":0, "role":"jet"}]
    _pool.setup("tide",fixtures,0.0,true)
    app._location = "tide"
    app.set_day(22.0,0)
    _check(_frames(120) == 1, "paused night sky does not rerender")
    _check(_pool._surface.get_shader_parameter("sun_dir") == env.sun.global_basis.z, "initial sunlight direction")
    app.set_day(22.0,0)
    _check(_frames(6) == 0, "same hour and weather do not invalidate")
    app.set_day(22.0,30)
    app._cycle(0.40)
    _check(_frames(6) == 1, "paused automatic clock updates once per solar change")
    app.set_day(12.0,0)
    _check(_consume(), "manual noon change arms immediately")
    _check(_frames(120) == 4, "slow drifting clouds refresh twice a second")
    app.set_day(22.0,0)
    _consume()
    env.sun.light_energy += 0.01
    _check(_frames(4) == 1, "paused direct light edits are observed")
    _weather_cases(app)
    _playback_cases()
    _pool.refresh_reflection()
    app.stage.hide()
    app.stage.process_mode = Node.PROCESS_MODE_DISABLED
    _check(not _consume(), "planet picker cancels a queued frame before the stage sleeps")
    app.stage.show()
    app.stage.process_mode = Node.PROCESS_MODE_INHERIT
    _check(_frames(3) == 1, "return from picker wakes culling and camera")
    _pool.setup("aether", [], 0.0, true)
    _consume()
    var animated := _frames(120,1.0/120.0)
    _check(animated == 8, "waterfalls stay live on a paused stage")
    _pool.setup("tide", fixtures, 0.0, false)
    _check(not _pool._mirror and not _pool.is_processing(), "budget mode has no mirror or tick")
    app.set_day(12.0,0)
    _check(_pool._surface.get_shader_parameter("sun_dir") == env.sun.global_basis.z, "budget-mode lighting")
    for id in owned:
        if is_instance_id_valid(id):
            var node := instance_from_id(id) as Node
            if node and (not node.get_parent() or node.get_parent() == root):
                node.free()


func _weather_cases(app: Stage) -> void:
    var air := app.climate
    air.select(1,false,2.0)
    var tween := air._fade
    tween.pause()
    _pool._process(0.016)
    tween.custom_step(1.0)
    _check(_consume(), "weather tween after node processing arms this frame")
    var sun := app.weather.sun
    var incident := Vector3(sun.light_color.r,sun.light_color.g,sun.light_color.b)*sun.light_energy
    _check(_pool._surface.get_shader_parameter("sunlight") == incident, "updated light precedes tween draw")
    tween.custom_step(1.1)
    _consume()
    for state in [1,2,4,5]:
        air.select(state,true)
        _consume()
        var draws := _frames(120)
        _check(draws == 24, "weather %d remains animated at 12 Hz, got %d" % [state,draws])
    air.select(0,true)
    _check(_frames(120) == 1, "rain stops with one terminal draw")


func _playback_cases() -> void:
    var packet := PackedByteArray([225,27,64,255])
    var axis := PackedByteArray([128,255,128])
    var draws := 0
    for i in 120:
        _pool.animate(i/120.0,packet,axis)
        draws += _frames(1,1.0/120.0)
    _check(draws == 120, "all 120 playback frames including launch subticks are reflected")
    _pool.animate(119.0/120.0,packet,axis)
    _check(_frames(120) == 0, "paused packet replay stays asleep")
    axis[0] += 1
    _pool.animate(119.0/120.0,packet,axis)
    _check(_frames(4) == 1, "same-time motor edit redraws")
    packet[1] += 1
    _pool.animate(119.0/120.0,packet,axis)
    _check(_frames(4) == 1, "same-time RGB edit redraws")
    _pool.animate(0.01,packet,axis)
    _check(_frames(4) == 1, "seeking backward clears stale reflection")
