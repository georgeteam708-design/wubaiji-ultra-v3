extends SceneTree
## godot --headless --path game --script <absolute path to this file>
## No stage content, user preferences, renderer or wall-clock sleeps required.
const Stage := preload("res://stage.gd")
const WORLDS := ["tide", "forest", "aether", "cloud", "ember", "aurora", "quay"]
var _checks := 0
var _failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(label)


func _run() -> void:
    # Leave the real stage outside the tree so its project/audio bootstrap never runs.
    # Own only the nodes created during its constructor, including detached UI children.
    var before := Node.get_orphan_node_ids()
    var app := Stage.new()
    var owned := Node.get_orphan_node_ids().filter(func(id): return id not in before)
    root.add_child(app.weather)
    root.add_child(app.camera)
    root.add_child(app.climate)
    root.add_child(app.sky_clock)
    app.sky_clock.setup(app)
    # Seed the HDR cache in memory. Keep the production preset, sky and light math.
    app.weather._night = ImageTexture.new()
    var sky := ShaderMaterial.new()
    sky.shader = app.weather.ATMOSPHERE
    app.weather.environment.sky.sky_material = sky
    for key in WORLDS:
        _check(_world(app, key, sky), key + " finished all solar samples")
    _check(_manual(app), "finished all weather transitions")
    for id in owned:
        if is_instance_id_valid(id):
            var node := instance_from_id(id) as Node
            if node and (not node.get_parent() or node.get_parent() == root):
                node.free()
    print("CLIMATE worlds=", WORLDS.size(), " checks=", _checks, " failures=", _failures)
    quit(0 if _failures == 0 else 1)


func _world(app: Stage, key: String, sky: ShaderMaterial) -> bool:
    var env := app.weather
    var air := app.climate
    var preset: Array = env.PRESETS[key]
    var hdr: String = env.PRESETS.forest[0] if key == "aurora" else preset[0]
    env._sky_path = "res://".path_join(hdr + ".hdr")
    var bearing := 0.37
    env.setup(key, "res://", true, bearing)
    air.bind(env, app.camera, 1.0)
    air.select(1, true)
    app._location = key
    app.set_day(app.STARTS[key], 0)
    var anchor := env.sun.global_basis.z
    _check(is_equal_approx(atan2(anchor.x, -anchor.z), float(preset[5]) - bearing),
        key + " sun follows rotated world at its starting hour")
    var morning := Vector3.ZERO
    var noon := Vector3.ZERO
    var day_fog := 0.0
    var day_volume := 0.0
    var day_light := 0.0
    for hour in [8, 12, 16, 0, 24]:
        app.set_day(hour, 0)
        var az: float = sky.get_shader_parameter("sun_yaw")
        var alt: float = sky.get_shader_parameter("sun_elevation")
        var disc := Vector3(sin(az) * cos(alt), sin(alt), -cos(az) * cos(alt))
        var direction := env.sun.global_basis.z
        _check(direction.is_equal_approx(disc), "%s %02d sky and directional light agree" % [key, hour])
        match hour:
            8:
                morning = direction
            12:
                noon = direction
                day_fog = env.environment.fog_density
                day_volume = env.environment.volumetric_fog_density
                day_light = env.sun.light_energy
                _check(noon.y > morning.y, key + " sun rises before noon")
            16:
                _check(direction.y < noon.y and direction.dot(morning) < 0.5, key + " afternoon arc")
            0:
                _check(env.environment.fog_density < day_fog, key + " night rain has lighter fog")
                _check(env.environment.volumetric_fog_density < day_volume, key + " lighter volumetric fog at night")
                _check(env.sun.light_energy < day_light, key + " moonlight is dimmer")
            24:
                _check(is_zero_approx(app.day_hour), key + " day wraps at midnight")
    return true


func _manual(app: Stage) -> bool:
    var air := app.climate
    air.select(0, true)
    app.set_day(23.0, 5)
    app.set_weather_auto(true)
    app._cycle(25.0)
    _check(is_equal_approx(app.day_hour, 1.0), "five-minute cycle crosses midnight")
    app.set_day(13.0, 0)
    app._cycle(16.0)
    var target: Vector4 = air.STATES[app.climate_index]
    _check(app.climate_index != 0 and air._wind == air.STATES[0], "automatic change starts gradually")
    var transition := air._fade
    transition.pause()
    transition.custom_step(7.5)
    var midpoint := air._wind
    _check(midpoint != air.STATES[0] and midpoint != target, "automatic weather interpolates")
    app.sky_clock.get_node("SkyTime").pressed.emit()
    var panel := app.sky_clock.get_node("SkyControls")
    panel.get_node("Weather5").pressed.emit()
    _check(not app.auto_weather and app.climate_index == 5, "manual storm takes over")
    _check(not transition.is_valid() and air._wind == midpoint, "manual change preserves current blend")
    air._fade.pause()
    air._fade.custom_step(3.0)
    app._cycle(300.0)
    _check(air._wind.is_equal_approx(air.STATES[5]) and app.climate_index == 5, "manual weather holds")
    _check(is_equal_approx(app.day_hour, 13.0), "paused day holds while weather changes")
    panel.get_node("Auto").pressed.emit()
    _check(app.auto_weather, "automatic forecasts resume")
    return true
