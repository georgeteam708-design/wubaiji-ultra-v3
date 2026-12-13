extends SceneTree
## godot --headless --audio-driver Dummy --path game --script <absolute path>
## Exercise the production HUD and its click routing without a show, GPU or settings file.
const OUTPUTS := [Vector2i(1280,720), Vector2i(1600,900), Vector2i(2520,1080), Vector2i(1024,768)]
const ACTIONS := ["Orbit", "Build", "Area", "Reset", "Studio", "Spectator", "Options",
    "Find", "Photo", "Park", "Preview", "Water", "Score"]
const FONT := "assets/brand/fonts/ChillRoundGothic_Medium.otf"


class MeasuredBar extends "res://hud/top_bar.gd":
    # Observe the actual draw parameters, including animated icon offsets.
    var measured := {}
    var clipped := {}

    func _text(canvas: Control, label: String, x: float, y: float, available: float, pixels: int, tint: Color) -> void:
        var bounds := _navigation.get_string_size(label, HORIZONTAL_ALIGNMENT_LEFT, -1, pixels)
        measured[label] = true
        if bounds.x > minf(available, canvas.size.x - x) + 0.5 or bounds.y > canvas.size.y:
            clipped[label] = [bounds, available, canvas.size.x - x]
        super._text(canvas, label, x, y, available, pixels, tint)


class Probe extends Control:
    var panel := Control.new()
    var searching := false

    func cancel_search() -> void:
        searching = false
        panel.hide()


class Host extends Node:
    var hud := preload("res://hud.gd").new()
    var camera := preload("res://rig/camera_rig.gd").new()
    var sky_clock := preload("res://sky_clock.gd").new()
    var shelf := preload("res://sandbox/bar.gd").new()
    var music := preload("res://ambient.gd").new()
    var face := FontFile.new()
    var studio := Control.new()
    var score := CanvasLayer.new()
    var plan := CanvasLayer.new()
    var probe := Probe.new()
    var data := {"name":"测试工程", "worlds":[{"name":"灯港都会"}],
        "fixtures":[{"position":[0,0,0], "max_height_m":10.0}], "frame_count":2}
    var bank := PackedByteArray([0,0,0,0, 255,200,180,255])
    var _prefs := ConfigFile.new()
    var weather := {"environment":Environment.new()}
    var basin := {"inspecting":false}
    var day_hour := 12.0
    var day_minutes := 0
    var auto_weather := false
    var climate_index := 0
    var high := true
    var selected := 0
    var orbit := false
    var building := false
    var parked := false
    var playing := false
    var clock := 0.0
    var duration := 120.0
    var photos := 0
    var background_clicks := 0

    func _ready() -> void:
        var track := preload("res://soundtrack.gd").new()
        for node in [track, music, camera, studio, probe, shelf, hud, score, plan]:
            add_child(node)
        music.setup("", _prefs, track, true, true)
        camera.fit(data.fixtures, [])
        camera.reset_view(true)
        studio.hide()
        score.hide()
        plan.hide()
        probe.add_child(probe.panel)
        probe.cancel_search()
        shelf.hide()
        shelf.setup(face, [{"kind":"device", "key":"jet", "title":"双轴喷头", "category":"jet"}])
        shelf.sync("jet", 1, 0.0, 1.0, true, true, true)
        hud.top.free()
        hud.top = MeasuredBar.new()
        hud.setup(self)
        hud.screen.add_child(sky_clock)
        sky_clock.setup(self)
        hud.bind_panels()

    func _unhandled_input(event: InputEvent) -> void:
        if event is InputEventMouseButton and event.pressed:
            background_clicks += 1

    func fullscreen(_value: bool) -> void:
        pass

    func find_device() -> void:
        probe.searching = true
        probe.panel.show()

    func open_studio() -> void:
        studio.show()

    func show_orbit() -> void:
        orbit = true

    func photo() -> void:
        photos += 1

    func toggle_score() -> void:
        score.visible = not score.visible
        hud.refresh()

    func toggle_plan() -> void:
        plan.visible = not plan.visible
        hud.refresh()

    func toggle_area() -> void:
        camera.toggle_area()

    func set_parked(value: bool) -> void:
        parked = value
        hud.refresh()

    func seek_to(value: float) -> void:
        clock = value

    func toggle_play() -> void:
        playing = not playing
        hud.refresh()

    func toggle_water_view() -> void:
        basin.inspecting = not basin.inspecting
        hud.refresh()

    func build_mode(value: bool) -> void:
        building = value
        shelf.visible = building
        camera.construction(value)
        hud.refresh()


var _view := SubViewport.new()
var _host := Host.new()
var _checks := 0
var _failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> bool:
    _checks += 1
    if not ok:
        _failures += 1
        push_error("%s build=%s %s" % [_view.size, _host.building, label])
    return ok


func _hover(point: Vector2, expected: Control) -> bool:
    var motion := InputEventMouseMotion.new()
    motion.position = point
    motion.global_position = point
    _view.push_input(motion, true)
    var actual := _view.gui_get_hovered_control()
    return _check(actual == expected, "%s expected %s hit %s" % [point, expected, actual])


func _click(point: Vector2) -> void:
    for pressed in [true, false]:
        var event := InputEventMouseButton.new()
        event.position = point
        event.global_position = point
        event.button_index = MOUSE_BUTTON_LEFT
        event.button_mask = MOUSE_BUTTON_MASK_LEFT if pressed else 0
        event.pressed = pressed
        _view.push_input(event, true)


func _tap(key: String) -> void:
    var target := _host.hud.top.get_node_or_null(key) as Button
    if not _check(target != null and target.is_visible_in_tree() and not target.disabled, key + " actionable"):
        return
    var center := target.get_global_rect().get_center()
    if _hover(center, target):
        _click(center)


func _layout() -> void:
    var hud := _host.hud
    var bar := hud.top as MeasuredBar
    var screen := _view.get_visible_rect()
    var dial := _host.sky_clock.get_node("SkyTime") as Button
    var controls: Array[Control] = [dial]
    if _host.building:
        controls.append(_host.shelf._dock)
    else:
        controls.append(hud.bottom)
    _check(hud.bottom.visible != _host.building, "transport hidden only in build mode")
    var controls_to_test := ACTIONS.duplicate()
    if bar.has_node("Plan"):
        controls_to_test.append("Plan")
    for key in controls_to_test:
        var tab := bar.get_node_or_null(key) as Button
        if not _check(tab != null, key + " present"):
            continue
        var visible: bool = _host.building or key not in ["Water", "Preview"]
        _check(tab.visible == visible, key + " mode visibility")
        if not visible:
            var hidden_center := tab.get_global_rect().get_center()
            _check(not hud.navigation_hit(hidden_center), key + " hidden hit box")
            _hover(hidden_center, null)
            continue
        _check(not tab.accessibility_name.is_empty() and not tab.tooltip_text.is_empty(), key + " named")
        controls.append(tab)
        var rect := tab.get_global_rect()
        if key in ["Build", "Find", "Studio", "Park", "Water", "Preview", "Orbit", "Score", "Plan"]:
            _check(rect.position.x < screen.size.x * 0.1, key + " left")
        else:
            _check(rect.end.x > screen.size.x * 0.9, key + " right")
        if key in ["Orbit", "Options"]:
            _check(rect.end.y <= hud.HEADER_HEIGHT, key + " top")
        if key == "Park":
            _check(rect.end.y > screen.size.y * 0.9, "Park bottom")
    var occupied := {}
    for item in controls:
        var box := item.get_global_rect()
        _check(item.is_visible_in_tree() and box.has_area() and screen.encloses(box), str(item.name) + " on screen")
        for other in occupied:
            _check(not box.intersects(occupied[other]), "%s overlaps %s" % [item.name, other])
        occupied[item.name] = box
        if not item is Button:
            continue
        for x in [0.15, 0.5, 0.85]:
            var point := box.position + box.size * Vector2(x, 0.5)
            _check(hud.navigation_hit(point), str(item.name) + " in navigation")
            _hover(point, item)
    for point in [screen.get_center(), Vector2(screen.size.x * 0.5, 26)]:
        _check(not hud.navigation_hit(point), "open stage outside buttons")
        if _hover(point, null):
            var before := _host.background_clicks
            _click(point)
            _check(_host.background_clicks == before + 1, "stage receives empty-space clicks")
    bar.measured.clear()
    bar._tint.fill(1.0)
    for tab in bar._buttons:
        tab.queue_redraw()
    await process_frame
    await process_frame
    _check(bar.measured.has("灯港都会") and bar.measured.has("查设备"), "actual navigation labels measured")
    _check(bar.clipped.is_empty(), "clipped labels %s" % [bar.clipped])


func _exercise() -> void:
    await _layout()
    var hits := _host.background_clicks
    var photos := _host.photos
    var deck := _host.hud.bottom
    var play := deck.global_position + Vector2(32, 32)
    if _hover(play, deck):
        for expected in [true, false]:
            _click(play)
            _check(_host.playing == expected, "transport play/pause")
    var lane := deck.cue_lane()
    var scrub := deck.global_position + Vector2(lane.x + lane.y * 0.37, 32)
    if _hover(scrub, deck):
        _click(scrub)
        _check(absf(_host.clock / _host.duration - 0.37) < 0.002, "timeline tracks cursor")
    _tap("Photo")
    _check(_host.photos == photos + 1, "photo dispatches once")
    for state in [true, false]:
        _tap("Find")
        _check(_host.probe.searching == state and _host.camera._input_blocked == state, "search state and camera guard")
        _tap("Area")
        _check(_host.camera.overview == state, "area state")
        _tap("Park")
        _check(_host.parked == state, "park state")
    # Changing area resets the spectator pose. Test those toggles independently.
    for state in [true, false]:
        _tap("Spectator")
        _check(_host.camera.watching() == state, "spectator state")
    _tap("Reset")
    _check(_host.camera.target.is_equal_approx(_host.camera.home), "reset view")
    _tap("Options")
    _check(_host.hud.panel.visible and _host.camera._input_blocked, "settings opens")
    _click(_view.get_visible_rect().get_center())
    _check(not _host.hud.panel.visible and not _host.camera._input_blocked, "outside press closes settings")
    var dial := _host.sky_clock.get_node("SkyTime") as Button
    var center := dial.get_global_rect().get_center()
    _click(center)
    var popup := _host.sky_clock._popup
    _check(popup.visible and _host.camera._input_blocked, "environment opens")
    _check(_view.get_visible_rect().encloses(popup.get_global_rect()), "environment on screen")
    for button in _host.hud.top._buttons:
        if button.visible:
            _check(not popup.get_global_rect().intersects(button.get_global_rect()),
                "environment leaves %s unobstructed" % button.name)
    _click(_view.get_visible_rect().get_center())
    _check(not _host.sky_clock._popup.visible and not _host.camera._input_blocked, "outside press closes environment")
    _check(_host.background_clicks == hits, "toolbar and dismissal clicks never reach stage")
    _tap("Build")
    _check(_host.building and _host.hud.top.get_node("Spectator").disabled, "build guards spectator")
    await _layout()
    hits = _host.background_clicks
    for state in [true, false]:
        _tap("Preview")
        _check(_host.playing == state, "preview toggles")
        _tap("Water")
        _check(_host.basin.inspecting == state, "water inspection toggles")
        _check(_host.hud.top.get_node("Water").accessibility_name == ("显水面" if state else "看水下"),
            "water label offers the reverse action")
        _check(_host.hud.top.get_node("Preview").accessibility_name == ("暂停" if state else "预演"),
            "preview reflects playback")
    _tap("Build")
    _check(not _host.building and _host.hud.bottom.visible, "return from build")
    for state in [true, false]:
        _tap("Score")
        _check(_host.score.visible == state, "score toggles")
        if _host.hud.top.has_node("Plan"):
            _tap("Plan")
            _check(_host.plan.visible == state, "plan toggles")
    _tap("Studio")
    _check(_host.studio.visible, "studio opens")
    _host.studio.hide()
    _tap("Orbit")
    _check(_host.orbit, "orbit opens")
    _host.orbit = false
    _check(_host.background_clicks == hits, "build actions never reach stage")


func _run() -> void:
    var repo := ProjectSettings.globalize_path("res://").trim_suffix("/").get_base_dir()
    if not _check(_host.face.load_dynamic_font(repo.path_join(FONT)) == OK, "repository font"):
        quit(1)
        return
    _view.size_2d_override_stretch = true
    _view.handle_input_locally = true
    root.add_child(_view)
    _view.notify_mouse_entered()
    var canvas := Vector2(ProjectSettings.get_setting("display/window/size/viewport_width"),
        ProjectSettings.get_setting("display/window/size/viewport_height"))
    for size: Vector2i in OUTPUTS:
        var scale := minf(size.x / canvas.x, size.y / canvas.y)
        _view.size = size
        _view.size_2d_override = Vector2i((Vector2(size) / scale).round())
        if not _host.is_inside_tree():
            _view.add_child(_host)
        await process_frame
        _check(_view.get_visible_rect().size == Vector2(_view.size_2d_override), "canvas matches expand aspect")
        _check(_host.hud.screen.size == _view.get_visible_rect().size, "HUD resizes to full canvas")
        _check(_view.get_stretch_transform().get_scale().is_equal_approx(Vector2.ONE * scale), "physical output scale")
        await _exercise()
    _view.notify_mouse_exited()
    _view.free()
    print("STAGE NAVIGATION sizes=", OUTPUTS.size(), " checks=", _checks, " failures=", _failures)
    quit(1 if _failures else 0)
