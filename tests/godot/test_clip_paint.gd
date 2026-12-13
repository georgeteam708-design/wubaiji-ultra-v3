extends "test_studio_arranger.gd"
## Exercise visible clip details without a private project or GPU.

const Paint := preload("res://studio/clip_paint.gd")


func _details(minimal: bool) -> void:
    var tracks := _tracks(1, 1)
    var source: Dictionary = tracks[0].clips[0]
    source.merge({"fade_in": 0.5, "fade_out": 2.0, "curve": "exp"})
    source.name = "REC 6a19-L"
    var original := source.duplicate(true)
    var app := _mount({"arrangement": {"tracks": tracks}}, minimal)
    await process_frame
    var bounds := _panel.clip_rect(0, 0)
    var tip := _panel._get_tooltip(bounds.get_center())
    _check(tip.contains(source.name) and tip.contains("6 s") and tip.contains("1.25×"), "source details")
    _check(tip.contains("入 0.5 s") and tip.contains("出 2 s 指数"), "outgoing curve only")
    _drag(Vector2(bounds.end.x - 2.0, bounds.get_center().y), -bounds.size.x * 0.5)
    var trimmed := _panel._get_tooltip(_panel.clip_rect(0,0).get_center())
    _check(trimmed.contains("3 s") and not trimmed.contains("6 s"), "trim updates visible length")
    _panel.undo()
    _check(_panel._get_tooltip(bounds.get_center()) == tip and source == original, "full details restored")
    _check(_panel.insert_stroke({"track": tracks[0].id, "start": 12.0, "payload": {
        "kind": "vault", "name": "灯带", "id": "v", "duration": 2.0,
        "fade_in": 0.25, "fade_out": 0.0}}), "new effect placed")
    var effect := _panel._get_tooltip(_panel.clip_rect(0,-1).get_center())
    _check(effect.contains("灯带") and effect.contains("入 0.25 s") and not effect.contains("出 "),
        "draft effect uses payload fades")
    _panel.undo()
    _check(_panel._get_tooltip(bounds.get_center()) == tip, "no stale draft metadata")
    app.free()


func _dense() -> void:
    var app := _mount({"arrangement": {"tracks": _tracks(1, 4096)}}, false, 49152.0)
    await process_frame
    _check(_panel.get_child_count() == 1, "one playhead and no per-clip widgets")
    # The active trim handle owns its one-pixel span. Pick the neighbouring
    # strips independently, moving the active handle out of the way first.
    for index in [0, 101, 4095, 102]:
        var strip := _panel.clip_rect(0, index)
        _check(strip.size.x == 1.0, "subpixel strip is visible")
        _drag(Vector2(strip.position.x + 0.01, strip.get_center().y))
        _check(_panel.selection().get("clip") == "clip-0-%d" % index, "pick exact source at dense zoom")
    _check(not _panel.dirty(), "picking merged strips does not change the track")
    app.free()


func _run() -> void:
    _check(Paint.spans(600, 6, {"fade_in": 0.5, "fade_out": 2.0}) == Vector2(50,200),
        "fade distances use full project seconds")
    _check(Paint.spans(600, 6, {"fade_in": 8, "fade_out": 3}) == Vector2(400,200),
        "overlap uses proportional compression")
    _check(Paint.spans(600, 0, {}) == Vector2.ZERO, "zero-duration guard")
    await _details(false)
    await _details(true)
    await _dense()
    print("CLIP PAINT checks=", _checks, " failures=", _failures)
    quit(1 if _failures else 0)
