extends Node3D
## Visual player only. Stage snapshots never contain a transport configuration.
const Assets = preload("res://assets.gd")
const Basin = preload("res://water/basin.gd")
const Rig = preload("res://rig/camera_rig.gd")
const Atmosphere = preload("res://env.gd")

var catalog := Assets.new()
var landscape: Node3D
var stage := Node3D.new()
var weather := Atmosphere.new()
var camera := Rig.new()
var basin := Basin.new()
var _pulses := preload("res://water/pulses.gd").new()
var data: Dictionary
var bank: PackedByteArray
var clock := 0.0
var duration := 1.0
var playing := true
var parked := false
var _park_resume := false
var _park_clock := 0.0
var _park_colors := PackedByteArray()
var _last_dimmer := -1
var high := true
var selected := -1
var root := ""
var face := FontFile.new()
var input_path := ""
var hud := preload("res://hud.gd").new()
var workshop := preload("res://sandbox/workshop.gd").new()
var lamps := preload("res://show_devices.gd").new()
var orbit: Node3D
var building := false
var directions := PackedByteArray()
var music := preload("res://ambient.gd").new()
var _custom: Node3D
var _prefs := ConfigFile.new()
var _ready_for_input := false
var climate_index := 0
const STARTS:={"quay":21.3,"tide":17.57,"forest":8.38,"aether":9.1,"cloud":10.3,"ember":18.25,"aurora":21.53,"":16.0}
const SEASONS:={
    "tide":[0,4,1,0,3,0,5], "forest":[0,3,1,0,4,5,1], "cloud":[0,4,0,3,1,0,5],
    "aether":[0,4,0,2,3,0,1], "ember":[0,3,4,0,5,1], "aurora":[0,2,4,0,3,2,0]}
var day_hour:=17.57
var day_minutes:=30
var auto_weather:=true
var _location:="?"
var _hours:Dictionary={}
var _season:=0
var _next_front:=105.0
var _sun_tick:=0.0
var sky_clock:=preload("res://sky_clock.gd").new()
var _idle:=0.0
var _quiet:=false
var _idle_fade:Tween
var climate:=preload("res://climate.gd").new()
var track:=preload("res://soundtrack.gd").new()
var cues:=preload("res://cues/editor.gd").new()
var score := preload("res://studio/score.gd").new()
var plan := preload("res://topview/panel.gd").new()
var probe:=preload("res://probe/inspect.gd").new()
var studio:=preload("res://studio.gd").new()

func set_climate(index: int) -> void:
    auto_weather=false
    climate_index = clampi(index,0,5)
    climate.select(climate_index)

func set_day(hour:float,minutes:int) -> void:
    day_minutes=clampi(minutes,0,60)
    day_hour=fposmod(hour,24.0)
    _light()

func set_weather_auto(value:bool) -> void:
    auto_weather=value
    _next_front=40.0

func _light() -> void:
    var day := weather.solar(day_hour,STARTS.get(_location,16.0),climate)
    basin.sync_light(day)

func _cycle(delta: float) -> void:
    if day_minutes>0:
        day_hour=fposmod(day_hour+delta*0.4/day_minutes,24.0)
        _sun_tick+=delta
        if _sun_tick>=0.38:
            _sun_tick=0
            _light()
    if auto_weather:
        _next_front-=delta
        if _next_front<=0:
            var steps:Array=SEASONS.get(_location,SEASONS.tide)
            _season=(_season+1)%steps.size()
            climate_index=steps[_season]
            _next_front=85.0+float((_season*37)%65)
            climate.select(climate_index,false,15.0)

func _input(event:InputEvent) -> void:
    if _ready_for_input and (event is InputEventMouse or event is InputEventKey):
        _idle=0
        _fade_idle(false)

func _fade_idle(quiet:bool) -> void:
    if _quiet==quiet: return
    _quiet=quiet
    if _idle_fade: _idle_fade.kill()
    _idle_fade=create_tween()
    _idle_fade.tween_property(hud.screen,"modulate:a",0.0 if quiet else 1.0,1.3 if quiet else 0.14)

func _rest(delta:float) -> void:
    if building or studio.visible or cues.visible or score.visible or plan.visible or probe.panel.visible or hud.panel.visible or not hud.visible or not playing or sky_clock.get_node("SkyControls").visible:
        _idle=0
        _fade_idle(false)
        return
    _idle+=delta
    if _idle>14.0: _fade_idle(true)

func toggle_score() -> void:
    if plan.visible: plan.close()
    score.toggle()


func toggle_plan() -> void:
    if plan.visible:
        plan.close()
        return
    if building: build_mode(false)
    if studio.visible: studio.close()
    hud.panel.hide()
    if cues.visible: cues.toggle()
    score.close()
    plan.open()


func _layout_edits() -> Array:
    return plan.export_edits() if plan.is_inside_tree() else []


func _edit_pending() -> bool:
    return cues.dirty() or score.dirty() or probe.panel.properties.dirty() \
        or (plan.is_inside_tree() and plan.plan.has_layout_edits())

func open_cues() -> void:
    if orbit or building: return
    if plan.visible: plan.close()
    if studio.visible: studio.close()
    probe.clear()
    hud.panel.hide()
    cues.toggle()

func commit_cues() -> void:
    var changes := cues.timeline_state()
    if changes.is_empty() or not data.has("revision"):
        hud.notice("工程预览不完整，无法合并")
        return
    score.add_changes(changes)
    var positions := _layout_edits()
    if not positions.is_empty(): changes["layout_edits"] = positions
    if probe.panel.properties.dirty():
        changes["fixture_edits"] = probe.panel.properties.export_edits()
    if not cues.dirty() and changes.size() == 2: return
    if JSON.stringify(changes, "", true, true).to_utf8_buffer().size() + 128 > cues.MAX_TRANSFER_BYTES:
        hud.notice("改动超过 2 MiB，请分批提交")
        return
    if studio.send_cues(changes):
        cues.mark_saved()
    else:
        hud.notice("未能发送，改动已保留")

func confirm_leave(callback:Callable) -> void:
    if not workshop.prepare_leave():
        hud.show()
        return
    if not _edit_pending():
        callback.call()
        return
    var prompt:=ConfirmationDialog.new()
    prompt.title="未提交的编辑"
    prompt.dialog_text="放弃尚未送回工程的改动？"
    prompt.ok_button_text="放弃改动"
    prompt.cancel_button_text="继续编辑"
    prompt.theme=hud.screen.theme
    # A failed editor launch must leave the current timeline dirty.
    prompt.confirmed.connect(callback)
    prompt.visibility_changed.connect(func():
        if not prompt.visible: prompt.queue_free())
    add_child(prompt)
    prompt.popup_centered()

func _notification(what:int) -> void:
    if what==NOTIFICATION_WM_CLOSE_REQUEST and _ready_for_input:
        confirm_leave(func():get_tree().quit())

func find_device() -> void:
    if plan.visible: plan.close()
    if building: build_mode(false)
    probe.search()

func open_studio() -> void:
    if plan.visible: plan.close()
    studio.open()

func _ready() -> void:
    root = (ProjectSettings.globalize_path("res://") if OS.has_feature("editor") else OS.get_executable_path().get_base_dir()).path_join("content")
    var args := OS.get_cmdline_user_args()
    var idx := args.find("--stage")
    var provided := idx >= 0 and idx + 1 < args.size()
    input_path = args[idx + 1] if provided else root.path_join("demo.json")
    var source: String=root.path_join("to_the_moon_fountain.dmxt") if not provided else ""
    var transfer:=get_tree().has_meta("stage_transfer")
    if transfer:
        var ticket:Array=get_tree().get_meta("stage_transfer")
        input_path=ticket[0]
        source=ticket[1]
        provided=true
        get_tree().remove_meta("stage_transfer")
    if face.load_dynamic_font(root.path_join("fonts/ChillRoundGothic_Medium.otf")) != OK:
        push_warning("Stage typeface unavailable")
    var valid:=_read_stage()
    if transfer: DirAccess.remove_absolute(ProjectSettings.globalize_path(input_path))
    if not valid: return
    if not data.worlds.any(func(w): return w.key=="aether"):
        data.worlds.append({"key":"aether","name":"天穹庭","subtitle":"云端悬瀑","path":root.path_join("worlds/aether.glb")})
    var quay_path := root.path_join("worlds/quay.glb")
    if FileAccess.file_exists(quay_path) and not data.worlds.any(func(w): return w.key=="quay"):
        data.worlds.append({"key":"quay","name":"灯港","subtitle":"临水剧场","path":quay_path})
    var rig := preload("res://rig/waterline.gd").resolve(data,root)
    data.authored_water_y = data.water_y
    data.water_y = rig.level
    data.fixtures = rig.fixtures
    data.devices = rig.devices
    _prefs.load("user://settings.cfg")
    day_minutes=clampi(int(_prefs.get_value("display","cycle",30)),0,60)
    auto_weather=_prefs.get_value("display","automatic",true)
    high = _prefs.get_value("display","quality",true) and not args.has("--balanced")
    directions = Marshalls.base64_to_raw(data.directions) if data.get("direction_count",0)>0 else PackedByteArray()
    if directions.size() != data.frame_count * data.get("direction_count",0) * 3:
        data.clear()
        _alert("转向数据缺失")
        return
    if not basin.bind_rolls(data, directions, duration):
        data.clear()
        _alert("扇面转向数据不完整")
        return
    add_child(track)
    track.failed.connect(func(reason): hud.notice(reason))
    track.setup(data,args.has("--mute"))
    add_child(music)
    music.notice.connect(hud.notice)
    add_child(stage)
    stage.add_child(camera)
    stage.add_child(weather)
    stage.add_child(climate)
    stage.add_child(basin)
    climate.changed.connect(func():
        basin.set_weather(climate.current_weather())
        if not playing: basin.sync_light())
    camera.water_y = data.water_y
    camera.fit(data.fixtures, data.get("devices",[]))
    camera.reset_view(true)
    stage.add_child(lamps)
    lamps.setup(data,root)
    stage.add_child(workshop)
    catalog.populate(stage, data, root)
    var choice := str(data.world)
    idx = args.find("--world")
    if idx >= 0 and idx + 1 < args.size():
        choice = args[idx+1]
    if choice == "" and data.models.is_empty() and not data.fixtures.is_empty():
        choice = "tide"
    if not provided:
        clock = minf(152.0, duration * 0.9)
    choose(choice)
    climate_index=clampi(int(_prefs.get_value("display","climate",0)),0,5)
    climate.select(climate_index,true)
    weather.environment.glow_enabled = _prefs.get_value("display","bloom",true)
    weather.environment.tonemap_exposure = _prefs.get_value("display","exposure",1.0)
    get_viewport().use_taa = _prefs.get_value("display","taa",false)
    music.setup(root, _prefs, track, provided, args.has("--mute"))
    add_child(hud)
    hud.setup(self)
    add_child(studio)
    studio.setup(self,source,args.has("--linked"))
    add_child(probe)
    probe.setup(self)
    add_child(cues)
    cues.setup(self)
    hud.screen.add_child(sky_clock)
    sky_clock.setup(self)
    hud.bind_panels()
    add_child(score)
    score.setup(self)
    score.visibility_changed.connect(hud.top.refresh)
    add_child(plan)
    plan.setup(self)
    plan.visibility_changed.connect(hud.top.refresh)
    plan.visibility_changed.connect(hud.sync_camera)
    plan.closed.connect(score.plan_selection)
    get_tree().auto_accept_quit=false
    workshop.notice.connect(hud.notice)
    workshop.closed.connect(func(): build_mode(false))
    _ready_for_input = true
    if not catalog.missing.is_empty():
        _alert("部分模型未能载入  ·  " + catalog.missing[0].get_file())
    print("STAGE_READY ", data.name, " water=",data.water_y," world=",choice," fixtures=",data.fixtures.size()," models=",data.models.size()," missing=",catalog.missing.size())

func _read_stage() -> bool:
    var file := FileAccess.open(input_path, FileAccess.READ)
    if file == null or file.get_length() > 100 * 1024 * 1024:
        _alert("无法读取舞台文件，请重新生成演出。")
        return false
    var raw = JSON.parse_string(file.get_as_text())
    if not raw is Dictionary or raw.get("schema") != 1 or not raw.has_all(["worlds","models","world","fixtures","samples","fps","frame_count","name","water_y","duration"]):
        _alert("舞台数据格式不匹配")
        return false
    if not raw.worlds is Array or not raw.fixtures is Array or not raw.models is Array or raw.fps < 1 or raw.fps > 120 or raw.frame_count < 1 or raw.fixtures.size() > 8192:
        _alert("无效的演出参数")
        return false
    bank = Marshalls.base64_to_raw(raw.samples) if raw.samples else PackedByteArray()
    if bank.size() != raw.fixtures.size() * raw.frame_count * 4:
        _alert("节目采样不完整")
        return false
    data = raw
    duration = maxf(1.0 / data.fps, data.duration)
    return true

func _alert(message: String) -> void:
    push_warning(message)
    var note := AcceptDialog.new()
    add_child(note)
    note.title = "雾白纪 ULTRA"
    note.dialog_text = message
    note.add_theme_font_override("font", face)
    if data.is_empty():
        note.confirmed.connect(get_tree().quit)
        note.canceled.connect(get_tree().quit)
    note.popup_centered()

func choose(key: String) -> void:
    if _ready_for_input and not workshop.prepare_leave():
        return
    var index := -1
    for i in data.worlds.size():
        if data.worlds[i].key == key:
            index = i
            break
    var model: Node3D
    if index >= 0:
        var path := root.path_join("worlds").path_join(key + ".glb")
        if not FileAccess.file_exists(path):
            path = data.worlds[index].path
        model = catalog.load_glb(path, false)
        if not model:
            _alert("无法加载场地 " + data.worlds[index].name)
            if landscape:
                return
            index = -1
    if key!=_location:
        if _location!="?": _hours[_location]=day_hour
        _location=key
        day_hour=_hours.get(key,_prefs.get_value("hours",key if key else "custom",STARTS.get(key,16.0)))
        _season=0
        _next_front=93.0
    if landscape:
        landscape.free()
    landscape = model
    if landscape:
        stage.add_child(model)
        preload("res://living_world.gd").animate(model,key)
        if key=="aether": preload("res://aether.gd").populate(model)
        _fit_world(model)
    selected = index
    if _custom: _custom.visible = selected < 0
    if _ready_for_input:
        hud.refresh()
    var save_id := preload("res://rig/stage_identity.gd").resolve(self, key)
    workshop.setup(camera, data.water_y, root, save_id, face, key)
    if landscape and key == "quay":
        preload("res://biomes/avenue.gd").populate(landscape, workshop.scenery_tree)
    if building:
        workshop.set_active(true)
    _look()
    _draw_frame()

func _look() -> void:
    var key: String = data.worlds[selected].key if selected >= 0 else ""
    if landscape: preload("res://biomes/habitat.gd").populate(landscape,key,high)
    weather.setup(key, root.path_join("skies"), high,camera.scenery_yaw)
    var scale_factor := maxf(camera.scenery_radius / 80.0,1.0)
    weather.environment.fog_density /= scale_factor
    weather.environment.volumetric_fog_density /= scale_factor
    weather.environment.volumetric_fog_length=260.0*scale_factor
    weather.sun.directional_shadow_max_distance *= scale_factor
    climate.bind(weather,camera,scale_factor)
    refresh_equipment(false)


func refresh_equipment(redraw := true) -> void:
    var key: String = data.worlds[selected].key if selected >= 0 else ""
    basin.setup(key, data.fixtures, data.water_y, high, root.path_join("jet.bin.zlib"))
    _pulses.setup(basin._streams, data.fixtures, bank, data.fps)
    _light()
    if redraw: _draw_frame()

func _draw_frame(parked_seek := false) -> void:
    var at := _park_clock if basin.park.active else clock
    var seconds := fposmod(at, duration)
    var stride: int = data.fixtures.size() * 4
    var frame := clampi(floori(seconds * data.fps), 0, int(data.frame_count)-1)
    var offset := frame * stride
    var size := int(data.get("direction_count",0)) * 3
    basin.animate(at, bank.slice(offset, offset + stride), directions.slice(frame*size,(frame+1)*size), parked_seek)
    _pulses.sample(seconds)
    lamps.sample(frame)
    if basin.park.active:
        _dim_lamps(true)


func set_parked(value: bool) -> void:
    if value == parked:
        return
    parked = value
    if value and not basin.park.active:
        _park_resume = playing
        _park_clock = clock
        playing = false
        track.sync(clock, false)
        basin.begin_park()
    if _ready_for_input:
        hud.refresh()


func _dim_lamps(force := false) -> void:
    # The RGBW housings, halos and winches already share one RGB texture.
    # Dim that presentation strip only. Its source bytes stay seekable.
    var lights := lamps.lamps
    if not lights._strip or lights._last_rgb.is_empty():
        return
    var value := roundi(255.0 * pow(basin.park_gain, 1.0 / 2.2))
    if not force and value == _last_dimmer:
        return
    _last_dimmer = value
    var rgb := lights._last_rgb
    if value < 255:
        _park_colors.resize(rgb.size())
        for i in rgb.size():
            _park_colors[i] = (rgb[i] * value + 127) / 255
        rgb = _park_colors
    lights._strip.update(Image.create_from_data(lights._length, 1, false, Image.FORMAT_RGB8, rgb))


func _advance_park(delta: float) -> void:
    # Scrubbing only changes the requested playhead until the last light
    # goes dark. Evaluate a fresh destination under cover, then reverse.
    var pending := _park_clock != clock
    if basin.advance_park(delta, parked or pending):
        _dim_lamps()
    if pending and basin.park.closed:
        _park_clock = clock
        _draw_frame(true)
    if not basin.park.active:
        playing = _park_resume
        _last_dimmer = -1
        track.sync(clock, playing and not orbit, true)
        if _ready_for_input:
            hud.refresh()

func _process(delta: float) -> void:
    if not _ready_for_input: return
    if not orbit:
        _cycle(delta)
        _rest(delta)
        if basin.park.active:
            _advance_park(delta)
            return
    if not playing or orbit:
        track.sync(fposmod(clock,duration),false)
        return
    clock = cues.advance(clock,delta,duration)
    track.sync(clock,true)
    _draw_frame()

func _fit_world(model: Node3D) -> void:
    # Preserve small authored layouts. Expand only the scenery around large rigs.
    model.position.y = data.water_y + 0.02
    if camera.scenery_radius <= 75: return
    var factor := camera.scenery_radius / 75.0
    model.position = camera.scenery_center
    model.position.y = data.water_y + 0.02*factor
    model.scale = Vector3.ONE * factor
    model.rotation.y = camera.scenery_yaw

func seek_to(seconds: float) -> void:
    clock = clampf(seconds,0.0,maxf(0.0,duration-0.0001))
    if basin.park.active:
        track.sync(clock, false, true)
        if basin.park.closed:
            _advance_park(0.0)
        return
    track.sync(clock,playing and not orbit,true)
    _draw_frame()

func toggle_area() -> void:
    camera.toggle_area()
    hud.refresh()

func toggle_play() -> void:
    if basin.park.active:
        _park_resume = true
        set_parked(false)
        return
    playing = not playing
    track.sync(clock,playing and not orbit,true)
    hud.refresh()

func set_quality(on: bool) -> void:
    high = on
    _look()
    _draw_frame()

func fullscreen(on: bool) -> void:
    DisplayServer.window_set_mode(DisplayServer.WINDOW_MODE_FULLSCREEN if on else DisplayServer.WINDOW_MODE_WINDOWED)

func sound(enabled: bool) -> void:
    music.set_enabled(enabled)

func toggle_water_view() -> void:
    if building:
        basin.inspect_water(not basin.inspecting)
        hud.refresh()

func build_mode(value: bool) -> void:
    if orbit: return
    if plan.visible: plan.close()
    if studio.visible: studio.close()
    if building != value: basin.inspect_water(value)
    building = value
    camera.construction(value)
    workshop.set_active(value)
    hud.panel.hide()
    hud.visible=true
    hud.refresh()
    basin.refresh_reflection()

var _return_hud := true

func show_orbit() -> void:
    if orbit or not workshop.prepare_leave(): return
    if plan.visible: plan.close()
    _return_hud = hud.visible
    if building: workshop.set_active(false)
    track.sync(clock,false)
    stage.hide()
    stage.process_mode=Node.PROCESS_MODE_DISABLED
    hud.hide()
    orbit=preload("res://orbit/selector.gd").new()
    add_child(orbit)
    orbit.chosen.connect(_land)
    orbit.closed.connect(_return_stage)
    orbit.setup(data.worlds, selected if selected>=0 else data.worlds.size(), root, face, is_instance_valid(_custom))

func _return_stage() -> void:
    if not orbit: return
    remove_child(orbit)
    orbit.queue_free()
    orbit=null
    stage.show()
    stage.process_mode=Node.PROCESS_MODE_INHERIT
    camera.make_current()
    if building: workshop.set_active(true)
    hud.visible = _return_hud
    basin.refresh_reflection()

func _land(key: String) -> void:
    _return_stage()
    if key == "@custom" and is_instance_valid(_custom):
        if selected >= 0:
            choose("")
            camera.reset_view()
        return
    if not key:
        var picker := FileDialog.new()
        picker.access = FileDialog.ACCESS_FILESYSTEM
        picker.file_mode = FileDialog.FILE_MODE_OPEN_FILE
        picker.use_native_dialog = true
        picker.title="导入场地"
        picker.add_filter("*.glb","glTF")
        add_child(picker)
        picker.file_selected.connect(_import_scene)
        picker.file_selected.connect(func(_p):picker.queue_free())
        picker.canceled.connect(picker.queue_free)
        picker.popup_centered_ratio(0.7)
    elif selected < 0 or data.worlds[selected].key != key:
        choose(key)
        if selected >= 0 and data.worlds[selected].key == key:
            camera.reset_view()

func _import_scene(path: String) -> void:
    if not workshop.prepare_leave(): return
    var model := catalog.load_glb(path,false)
    if not model:
        hud.notice("无法读取模型")
        return
    if _custom: _custom.free()
    _custom=model
    _custom.set_meta(&"_sandbox_model_key", path.replace("\\", "/").simplify_path().sha256_text())
    stage.add_child(model)
    choose("")
    camera.reset_view()

func photo() -> void:
    const Capture := preload("res://rig/capture.gd")
    if Capture.busy(self):
        return
    var image := await Capture.take(self)
    if not image:
        hud.notice("无法拍摄当前画面")
        return
    var path := OS.get_system_dir(OS.SYSTEM_DIR_PICTURES).path_join("Wubaiji")
    var file := await Capture.save(self, image, path)
    hud.notice("图片 / Wubaiji / " + file if not file.is_empty() else "无法保存图片")

func _unhandled_input(event: InputEvent) -> void:
    if not _ready_for_input or orbit or studio.visible: return
    if event is InputEventMouseButton and event.pressed and not hud.visible:
        hud.show()
    if not event is InputEventKey or not event.pressed or event.echo: return
    if event.ctrl_pressed or event.alt_pressed or event.meta_pressed or event.shift_pressed: return
    var focus := get_viewport().gui_get_focus_owner()
    if focus is LineEdit or focus is TextEdit: return
    match event.keycode:
        KEY_SPACE: toggle_play()
        KEY_B: build_mode(not building)
        KEY_F2:
            hud.show()
            hud.toggle_options()
        KEY_TAB: toggle_area()
        KEY_M: show_orbit()
        KEY_F12: photo()
        KEY_H: hud.visible = not hud.visible
        KEY_ESCAPE:
            if not hud.visible: hud.show()
            elif hud.panel.visible: hud.panel.hide()
            elif building: build_mode(false)
            else: hud.toggle_options()
        _: return
    get_viewport().set_input_as_handled()

func _exit_tree() -> void:
    if _ready_for_input and not OS.get_cmdline_user_args().has("--mute"):
        _prefs.set_value("display","quality",high)
        _prefs.set_value("display","exposure",weather.environment.tonemap_exposure)
        _prefs.set_value("display","bloom",weather.environment.glow_enabled)
        _prefs.set_value("display","taa",get_viewport().use_taa)
        _prefs.set_value("display","climate",climate_index)
        _prefs.set_value("display","automatic",auto_weather)
        _prefs.set_value("display","cycle",day_minutes)
        _hours[_location]=day_hour
        for zone in _hours:
            _prefs.set_value("hours",zone if zone else "custom",_hours[zone])
        _prefs.save("user://settings.cfg")
    catalog.clear()
