extends SceneTree
## Run standalone for the fallback contract or from the Qt integration test.

const Bridge := preload("res://studio/live_bridge.gd")


func _initialize() -> void:
    _run.call_deferred()


func _run() -> void:
    if not OS.get_cmdline_user_args().has("--live-routes"):
        quit(1 if Bridge.request({"id": "timeline"}) else 0)
        return
    if not OS.get_cmdline_user_args().has("--stage"):
        quit(1 if Bridge.request({"id": "timeline"}) else 0)
        return
    var app = load("res://stage.tscn").instantiate()
    root.add_child(app)
    await RenderingServer.frame_post_draw
    await process_frame
    if not app._ready_for_input or not app.studio.linked or not app.cues._model.add(0.1):
        quit(1)
        return
    for bad in [{}, {"id": 26}, {"code": 21}, {"id": "../timeline"}, {"id": "timeline\nmonitor"}]:
        if Bridge.request(bad):
            quit(2)
            return
    for route in app.studio._flat:
        await process_frame
        app.studio.open()
        app.studio._go(route)
        if app.studio.visible or not app.cues.dirty():
            quit(3)
            return
    app.cues._model.undo()
    if app.cues.dirty():
        quit(4)
        return
    # The Qt host must send the ordinary close request to this same scene.
    await create_timer(12.0).timeout
    quit(5)
