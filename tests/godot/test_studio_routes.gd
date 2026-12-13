extends SceneTree
## Run headless with --path game --script <absolute path to this file>.
## Only the catalogue is read. Process creation and native dialogs are replaced.

const PROJECT := "示例 工程.dmxt"
var _checks := 0
var _failures := 0


class RecordingStudio extends "res://studio.gd":
    var launches: Array[PackedStringArray] = []
    var picks: Array[bool] = []

    func _launch(args: PackedStringArray) -> int:
        launches.append(args)
        return -1

    func _pick(audio: bool) -> void:
        picks.append(audio)


class Hud extends CanvasLayer:
    var screen := Control.new()
    var panel := Control.new()
    var warning := ""

    func notice(text: String) -> void:
        warning = text

    func _init() -> void:
        screen.theme = Theme.new()
        add_child(screen)
        screen.add_child(panel)
        panel.hide()


class Sandbox extends RefCounted:
    var writable := true

    func prepare_leave() -> bool:
        return writable


class Host extends Node:
    var root := "res://content"
    var data := {"name": "路由测试"}
    var face := ThemeDB.fallback_font
    var hud := Hud.new()
    var workshop := Sandbox.new()
    var probe := {"selected": -1, "index": {"rows": []}}
    var orbit: Node
    var building := false
    var accepted := true
    var prompts := 0

    func confirm_leave(callback: Callable) -> void:
        prompts += 1
        if workshop.prepare_leave() and accepted:
            callback.call()


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(label)


func _key(code: Key, ctrl := false) -> void:
    var event := InputEventKey.new()
    event.keycode = code
    event.ctrl_pressed = ctrl
    for down in [true, false]:
        event.pressed = down
        root.push_input(event, true)


func _catalogue(studio: RecordingStudio) -> void:
    var visited := {}
    for group in studio._groups:
        studio._switch(group)
        for i in studio._tiles.size():
            var route := studio._results[i]
            var expected := PackedStringArray(["--workspace", "arrangement"])
            if group == "工作区":
                expected[1] = route.id
            else:
                expected.append_array(["--focus-panel", route.id])
            expected.append_array(["--project", PROJECT])
            var count := studio.launches.size()
            studio._tiles[i].pressed.emit()
            _check(studio.launches.size() == count + 1 and studio.launches.back() == expected,
                "Unexpected standalone arguments for " + route.id)
            visited[route.id] = true
    _check(visited.size() == 33 and studio._groups["工作区"].size() == 6, "6 layouts + 27 panels")
    var channel: Dictionary = studio._flat.back()
    _check(channel.id == "channel_controller" and channel.code == 52 and channel.group == "平面与配接",
        "direct channel access appended after existing routes")


func _shortcuts(studio: RecordingStudio, app: Host) -> void:
    studio.launches.clear()
    studio._switch("工作区")
    studio.source = ""
    _key(KEY_K, true)
    _check(studio.visible and studio._find.has_focus(), "Ctrl+K focuses search")
    studio._find.text = "o"
    studio._find.text_changed.emit(studio._find.text)
    var total := studio._results.size()
    _check(total > studio.PAGE_SIZE and studio._next_page.visible, "Long searches are not truncated")
    _key(KEY_UP)
    _check(studio._cursor == total - 1 and studio._tiles.back().get_meta("slot") == total - 1,
        "Search wraps across pages")
    _key(KEY_ENTER)
    _check(studio.launches.back()[3] == studio._results.back().id, "Last result opens its own route")
    studio.launches.clear()
    studio._prev_page.pressed.emit()
    _check(studio._cursor == 0 and studio._tiles[0].get_meta("slot") == 0, "Previous page")
    studio._next_page.pressed.emit()
    _check(studio._cursor == studio.PAGE_SIZE, "Next page")
    _key(KEY_K, true)
    studio._find.text = "三维视口"
    studio._find.text_changed.emit(studio._find.text)
    _check(studio._results.size() == 2 and not studio._next_page.visible, "Both 3D views are available")
    _key(KEY_UP)
    _check(studio._cursor == 1, "Up wraps to the last result")
    _key(KEY_DOWN)
    _check(studio._cursor == 0, "Down wraps to the first result")
    _key(KEY_ENTER)
    var expected := PackedStringArray(["--workspace", "arrangement", "--focus-panel", "viewer"])
    _check(studio.launches.size() == 1 and studio.launches[0] == expected, "Enter without --project")
    _check(studio.visible, "Unavailable workbench keeps the stage open")
    _key(KEY_ESCAPE)
    _check(not studio.visible and not studio._find.has_focus(), "Esc releases focus")
    var prompts := app.prompts
    studio.busy = "busy"
    studio._tiles[0].pressed.emit()
    _key(KEY_O, true)
    _check(app.prompts == prompts and studio.picks.is_empty(), "Busy blocks routing and Ctrl+O")
    studio.busy = ""
    app.workshop.writable = false
    studio._tiles[0].pressed.emit()
    _check(studio.launches.size() == 1, "Failed sandbox save blocks external launch")
    app.workshop.writable = true
    prompts = app.prompts
    app.accepted = false
    studio._tiles[0].pressed.emit()
    _check(app.prompts == prompts + 1 and studio.launches.size() == 1, "Cancellation stops launch")
    _key(KEY_O, true)
    _check(studio.picks == [false], "Standalone Ctrl+O requests project picker")
    studio.close()
    app.hud.panel.show()
    _key(KEY_K, true)
    _key(KEY_O, true)
    _check(not studio.visible and studio.picks == [false], "Options retain both shortcuts")
    app.hud.panel.hide()


func _run() -> void:
    var app := Host.new()
    root.add_child(app)
    app.add_child(app.hud)
    var studio := RecordingStudio.new()
    app.add_child(studio)
    studio.setup(app, PROJECT, false)
    _catalogue(studio)
    studio.launches.clear()
    studio._filter("录制")
    var found := studio._results.map(func(route): return route.id)
    _check("arrangement" in found and "minimal_studio" in found and "timeline" in found,
        "recording search includes both original workspaces")
    for compact in [false, true]:
        var key := "minimal_studio" if compact else "arrangement"
        studio.recording_workspace(compact)
        _check(studio.launches.back() == PackedStringArray(["--workspace", key, "--project", PROJECT]),
            "recording preserves the project and mode without transport flags")
    app.accepted = false
    studio.recording_workspace(true)
    _check(studio.launches.size() == 2, "cancel retains draft and does not start the editor")
    app.accepted = true
    studio.source = ""
    studio.recording_workspace(false)
    _check(studio.launches.size() == 2 and not app.hud.warning.is_empty(), "do not silently open a blank project")
    _shortcuts(studio, app)
    studio.free()
    var linked := RecordingStudio.new()
    app.add_child(linked)
    linked.setup(app, "", true)
    _key(KEY_O, true)
    linked.prepare(PROJECT)
    _check(linked._load == null and linked.picks.is_empty() and linked.launches.is_empty(),
        "Linked session does not open a second project")
    app.free()
    print("STUDIO_ROUTES checks=", _checks, " failures=", _failures)
    quit(0 if _failures == 0 else 1)
