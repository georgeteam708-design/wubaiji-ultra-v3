extends SceneTree
## Optional full-scene verification. Requires the local player content and
## -- --mute --balanced --stage <snapshot>. Use a private desktop for GPU runs.
const TopView := preload("res://topview/panel.gd")
const Scene := preload("res://stage.tscn")
const DeviceIndex := preload("res://probe/device_index.gd")
const Plan := preload("res://topview/plan.gd")

var failures := 0
var checks := 0
var host: Node
var panel: TopView
var capture := ""


class ReadOnlyRig extends Node:
    var data: Dictionary
    var lamps: Node = self
    var basin: Node = self
    var _hoist: Node


func _initialize() -> void:
    run.call_deferred()


func check(ok: bool, message: String) -> void:
    checks += 1
    if not ok:
        failures += 1
        push_error(message)


func _photo(label: String) -> void:
    if capture.is_empty():
        return
    await RenderingServer.frame_post_draw
    var path := capture.path_join("stage-" + label + ".png")
    if not FileAccess.file_exists(path):
        check(root.get_texture().get_image().save_png(path) == OK, "capture panel")


func _sample(label: String, zoom: bool) -> void:
    var intervals := PackedInt64Array()
    var previous := Time.get_ticks_usec()
    for i in 56:
        if zoom:
            var event := InputEventMouseButton.new()
            event.pressed = true
            event.button_index = MOUSE_BUTTON_WHEEL_UP if i % 12 < 6 else MOUSE_BUTTON_WHEEL_DOWN
            event.position = panel.canvas.get_global_rect().get_center()
            event.global_position = event.position
            root.push_input(event, true)
            event.pressed = false
            root.push_input(event, true)
        await RenderingServer.frame_post_draw
        var current := Time.get_ticks_usec()
        if i >= 16:
            intervals.append(current - previous)
        previous = current
    intervals.sort()
    print("TOPVIEW_STAGE phase=", label, " frames=", intervals.size(),
        " p50_us=", intervals[19], " p95_us=", intervals[37])


func _round_trip(args: PackedStringArray) -> void:
    var stage := ReadOnlyRig.new()
    stage.data = {"water_y":0.0, "fixtures":[{"position":[0, 1.125, 0], "id":"a"}],
        "devices":[{"position":[-5, -2.5, 3], "lamp_index":0, "id":"b"}], "lamp_count":1}
    var i := args.find("--stage")
    if i >= 0 and i + 1 < args.size():
        stage.data = JSON.parse_string(FileAccess.get_file_as_string(args[i+1]))
    var resolved := preload("res://rig/waterline.gd").resolve(stage.data, "res://content")
    stage.data.fixtures = resolved.fixtures
    stage.data.devices = resolved.devices
    var index := DeviceIndex.new()
    index.setup(stage)
    var model := Plan.new()
    model.bind(index)
    var original := model.points.duplicate()
    model.select_ids(model.matches)
    check(model.move(Vector2(1.25, -2.5)), "apply metre offset to all rows")
    var changed := model.export_edits()
    check(changed.size() == original.size() and model.base == original, "all edits and immutable anchors")
    var heights_match := true
    for edit in changed:
        var source: Dictionary = index.rows[edit.row].source
        if edit.id != source.id or edit.position[1] != source.anchor_position[1]:
            heights_match = false
    check(heights_match, "installation Y and IDs preserved")
    if args.has("--emit-edits"):
        print("TOPVIEW_EDITS ", JSON.stringify(changed, "", false, true))
    check(model.history(false) and model.export_edits().is_empty(), "undo exported positions")
    stage.free()
    print("TOPVIEW_ROUND_TRIP checks=", checks, " failures=", failures)
    quit(1 if failures else 0)


func run() -> void:
    var args := OS.get_cmdline_user_args()
    if DisplayServer.get_name() == "headless":
        _round_trip(args)
        return
    if not args.has("--mute") or not args.has("--stage"):
        print("TOPVIEW_STAGE needs GPU, --mute and a snapshot")
        quit(2)
        return
    capture = OS.get_environment("WBJ_TOPVIEW_CAPTURE")
    host = Scene.instantiate()
    root.add_child(host)
    await process_frame
    if not host.probe.index or host.probe.index.rows.is_empty():
        push_error("stage or probe unavailable")
        quit(1)
        return
    panel = host.plan
    check(not panel.visible and panel.is_inside_tree(), "stage owns a closed plan")
    var n: int = host.probe.index.rows.size()
    var id := maxi(0, floori(n * 0.42))
    await _sample("stage", false)
    host.probe.select_device(id)
    var start := Time.get_ticks_usec()
    host.toggle_plan()
    print("TOPVIEW_STAGE rows=", n, " open_us=", Time.get_ticks_usec() - start)
    await process_frame
    check(panel.selected_ids() == PackedInt32Array([id]), "open follows stage")
    check(not host.probe.panel.visible, "expanded panel covers no partial inspector")
    var camera_radius: float = host.camera.radius
    var clock: float = host.clock
    await _sample("open", false)
    await _photo("fit")
    await _sample("zoom", true)
    check(clock != host.clock and host.playing, "editor leaves playback running")
    check(camera_radius == host.camera.radius, "zoom stays on the map")
    panel.canvas.fit()
    var anchor := panel.canvas.screen(panel.plan.points[id])
    var ids := panel.plan.spatial.query(Rect2(panel.canvas.world(anchor - Vector2.ONE * 45),
        Vector2.ONE * 90 / panel.canvas.zoom))
    panel._pick(ids, false, false)
    panel._section("align")
    panel._move(Vector2(0.75, 0.25))
    var edits: Array = host._layout_edits()
    check(edits.size() == ids.size() and not panel._commit.disabled, "stage sees only moved devices")
    panel._history(false)
    check(host._layout_edits().is_empty() and panel._commit.disabled, "undo removes pending stage edits")
    await process_frame
    await _photo("selection")
    panel._focus()
    for i in 36:
        await process_frame
    check(panel.linked and host.probe.panel.visible and host.probe.selected == ids[0], "linked focus restores card")
    check(panel.selected_ids() == ids, "order survives linked focus")
    await _photo("linked")
    panel.close()
    check(not panel.visible and not panel.is_processing(), "editor dormant on exit")
    host.queue_free()
    await process_frame
    print("TOPVIEW_STAGE checks=", checks, " failures=", failures)
    quit(1 if failures else 0)
