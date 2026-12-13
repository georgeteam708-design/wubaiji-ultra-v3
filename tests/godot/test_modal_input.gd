extends SceneTree
## Run with --headless --audio-driver Dummy --path game --script <absolute file>.
## Dispatch within Godot's own viewport. No window, user preferences or OS events.
const Rig := preload("res://rig/camera_rig.gd")
const Options := preload("res://hud/options.gd")
const Ambient := preload("res://ambient.gd")
const Soundtrack := preload("res://soundtrack.gd")

class Host:
    extends Node
    var music := Ambient.new()
    var _prefs := ConfigFile.new()
    var face := ThemeDB.fallback_font
    var hud := {"display_face":face, "latin_face":face}
    var weather := {"environment":Environment.new()}
    var high := true
    var climate_index := 0
    var leaked: Array[Key] = []

    func _unhandled_input(event: InputEvent) -> void:
        if event is InputEventKey:
            leaked.append(event.keycode)

    func set_quality(on: bool) -> void:
        high = on

    func set_climate(index: int) -> void:
        climate_index = index

    func fullscreen(_on: bool) -> void:
        pass

    func photo() -> void:
        pass

    func sound(on: bool) -> void:
        music.set_enabled(on)


var _errors := 0
var _checks := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _errors += 1
        push_error(label)


func _key(code: Key, modifier: Key = KEY_NONE, pressed := true, echo := false) -> void:
    var event := InputEventKey.new()
    event.keycode = code
    event.pressed = pressed
    event.echo = echo
    event.ctrl_pressed = modifier == KEY_CTRL
    event.shift_pressed = modifier == KEY_SHIFT
    event.alt_pressed = modifier == KEY_ALT
    event.meta_pressed = modifier == KEY_META
    root.push_input(event, true)


func _camera(cam: Rig) -> void:
    var origin := cam.target
    for mod in [KEY_CTRL, KEY_ALT, KEY_META]:
        _key(KEY_D, mod)
        _key(KEY_S, mod)
        cam._process(0.1)
        _check(cam.target == origin, "no camera motion from modified D/S")
        _key(KEY_D, KEY_NONE, false)
        _key(KEY_S, KEY_NONE, false)
    _key(KEY_W)
    cam._process(0.1)
    _check(cam.target.z < origin.z, "fresh W moves forward")
    origin = cam.target
    _key(KEY_CTRL, KEY_CTRL)
    _key(KEY_CTRL, KEY_NONE, false)
    _key(KEY_W, KEY_NONE, true, true)
    cam._process(0.1)
    _check(cam.target == origin, "no stale W after shortcut")
    _key(KEY_D)
    cam.notification(Node.NOTIFICATION_WM_WINDOW_FOCUS_OUT)
    _key(KEY_A)
    cam.notification(Node.NOTIFICATION_WM_WINDOW_FOCUS_IN)
    cam._process(0.1)
    _check(cam.target == origin, "losing focus cancels keys")
    _key(KEY_Q)
    cam.notification(Node.NOTIFICATION_DISABLED)
    cam.notification(Node.NOTIFICATION_ENABLED)
    cam._process(0.1)
    _check(cam.target == origin, "disabled camera forgets movement")
    for field in [LineEdit.new(), TextEdit.new()]:
        _key(KEY_D)
        root.add_child(field)
        field.grab_focus()
        _key(KEY_E)
        cam._process(0.1)
        field.free()
        cam._process(0.1)
        _check(cam.target == origin, "text editing suspends movement")
    var mouse := InputEventMouseButton.new()
    mouse.button_index = MOUSE_BUTTON_RIGHT
    mouse.pressed = true
    root.push_input(mouse, true)
    _check(cam._drag == MOUSE_BUTTON_RIGHT, "drag started")
    mouse.pressed = false
    cam._input(mouse)
    _check(cam._drag == 0, "mouse release over UI clears drag before GUI handles it")
    mouse.pressed = true
    root.push_input(mouse, true)
    cam.set_input_blocked(true)
    _check(cam._drag == 0, "modal cancels drag")
    var radius := cam.radius
    mouse.button_index = MOUSE_BUTTON_WHEEL_UP
    root.push_input(mouse, true)
    _key(KEY_HOME)
    _key(KEY_A)
    cam.set_input_blocked(false)
    cam._process(0.1)
    _check(cam.target == origin and cam.radius == radius, "no blocked movement, reset or zoom")
    _key(KEY_D)
    cam._process(0.1)
    _check(cam.target.x > origin.x, "new input works after unblocking")
    _key(KEY_D, KEY_NONE, false)
    origin = cam.target
    cam._process(0.1)
    _check(cam.target == origin, "release stops movement")


func _settings(host: Host, cam: Rig) -> void:
    var panel := Options.new()
    panel.hide()
    host.add_child(panel)
    panel.size = Vector2(1600, 900)
    panel.setup(host)
    panel.visibility_changed.connect(func(): cam.set_input_blocked(panel.visible))
    _key(KEY_D)
    var origin := cam.target
    host.leaked.clear()
    panel.show()
    _check(panel._switches[0].has_focus(), "first control focused on opening")
    _key(KEY_TAB)
    _check(panel._navigation[1].has_focus(), "Tab focuses next")
    _key(KEY_TAB, KEY_SHIFT)
    _check(panel._switches[0].has_focus(), "Shift Tab focuses previous")
    _key(KEY_SPACE)
    _key(KEY_SPACE, KEY_NONE, true, true)
    _key(KEY_SPACE, KEY_NONE, false)
    _check(not host.high, "Space toggles exactly once")
    panel._exposure.grab_focus()
    var exposure := panel._exposure.value
    _key(KEY_RIGHT)
    _check(panel._exposure.value > exposure, "arrow adjusts exposure")
    _key(KEY_TAB)
    _check(panel._weather[0].has_focus(), "Tab enters weather")
    _key(KEY_RIGHT)
    _check(host.climate_index == 1 and panel._weather[1].has_focus(), "weather keys select")
    _key(KEY_TAB)
    _check(not panel._weather.has(root.gui_get_focus_owner()), "weather is one Tab stop")
    _key(KEY_TAB, KEY_SHIFT)
    _check(panel._weather[1].has_focus(), "Tab returns to selected weather")
    for code in [KEY_B, KEY_H, KEY_M, KEY_V, KEY_DELETE, KEY_HOME, KEY_D]:
        _key(code)
        _key(code, KEY_NONE, false)
    _key(KEY_Z, KEY_CTRL)
    _key(KEY_S, KEY_CTRL)
    _key(KEY_SPACE, KEY_ALT)
    _check(host.leaked.is_empty(), "settings consumes all stage shortcuts and releases")
    panel._library.grab_focus()
    _key(KEY_SPACE)
    var page := panel._music_page
    _check(page.visible and page._pick.has_focus(), "Space opens music page")
    _key(KEY_TAB)
    _check(not page._pick.has_focus() and page.is_ancestor_of(root.gui_get_focus_owner()), "Tab stays in music")
    _key(KEY_B)
    _key(KEY_S, KEY_CTRL)
    _key(KEY_ESCAPE)
    _check(not page.visible and panel.visible and panel._library.has_focus(), "Escape restores library focus")
    _key(KEY_ESCAPE, KEY_NONE, true, true)
    _check(panel.visible, "held Escape does not exit two layers")
    _key(KEY_ESCAPE)
    _check(not panel.visible and host.leaked.is_empty(), "second Escape exits settings only")
    _key(KEY_D, KEY_NONE, true, true)
    cam._process(0.1)
    _check(cam.target == origin, "no motion if a held key repeats on return")
    panel.show()
    panel.open_music()
    _key(KEY_F2)
    _check(not panel.visible and not page.visible, "F2 dismisses the whole stack")
    _key(KEY_B)
    _check(host.leaked.back() == KEY_B, "stage receives fresh keys after closing")


func _run() -> void:
    var cam := Rig.new()
    root.add_child(cam)
    cam.make_current()
    cam.set_process(false)
    _camera(cam)
    var host := Host.new()
    root.add_child(host)
    host.add_child(host.music)
    var track := Soundtrack.new()
    host.add_child(track)
    host.music.setup("", host._prefs, track, true, false)
    _settings(host, cam)
    host.free()
    cam.free()
    print("MODAL INPUT checks=", _checks, " failures=", _errors)
    quit(1 if _errors else 0)
