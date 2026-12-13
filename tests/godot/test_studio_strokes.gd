extends SceneTree
## Synthetic project and local viewport input. Use the same vault model and
## slot drag source as the composer, without starting playback or a workbench.
const Arranger := preload("res://studio/arranger.gd")
const Vault := preload("res://composer/vault_model.gd")
const Slots := preload("res://composer/slots.gd")
const LIMIT := 2 * 1024 * 1024
const ENTRY := {"id": "scene-a", "name": "落雨", "category": "静态", "trigger_mode": "latch",
    "fixture_ids": ["unit-b", "unit-a"], "channels": [[1, 2, 0], [1, 8, 200]],
    "channel_values": {"dimmer": 0}, "macro_values": {"size": 0.5}}
var _checks := 0
var _failures := 0
var _model := Vault.new()
var _panel := Arranger.new()
var _viewport := SubViewport.new()
var _snapshot := {}


class Stage extends Node:
    var face: Font = ThemeDB.fallback_font
    var duration := 24.0
    var clock := 0.0
    var playing := false
    var data: Dictionary

    func seek_to(seconds: float) -> void:
        clock = seconds


var _app := Stage.new()


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(label)


func _setup() -> void:
    var clip := {"id": "original", "name": "开场", "start": 63.0, "duration": 6.0, "rate": 1.0}
    var tracks := [
        {"id": "main", "name": "主喷", "kind": "dmx", "clips": [clip]},
        {"id": "empty", "name": "备轨", "kind": "dmx", "clips": []},
        {"id": "media", "name": "视频", "kind": "video", "clips": [clip.duplicate()]},
        {"id": "group", "name": "目录", "kind": "dmx", "is_folder": true, "clips": []},
        {"id": "mod", "name": "调制", "kind": "dmx", "is_audio_mod": true, "clips": []},
    ]
    _snapshot = {"start_s": 60.0, "arrangement": {"tracks": tracks},
        "vault": {"entries": [ENTRY.duplicate(true)], "bpm": 120.0}}
    _app.data = _snapshot.duplicate(true)
    # A standalone SubViewport uses its last local event for native drop
    # coordinates. The root window would query a system pointer in headless mode.
    _viewport.size = Vector2i(1200, 520)
    _viewport.disable_3d = true
    root.add_child(_viewport)
    _viewport.add_child(_app)
    _viewport.notify_mouse_entered()
    _app.add_child(_panel)
    _panel.position = Vector2(36, 42)
    _panel.size = Vector2(1100, 240)
    _panel.setup(_app)
    _model.load_snapshot(_app.data.vault)
    _model.selected = ENTRY.id
    _model.set_option("unit", "beats")
    _model.set_option("duration", 4.0)
    _model.set_option("hold_mode", "last_cycle")
    _model.set_option("live", false)


func _point(row: int, seconds := 12.0) -> Vector2:
    # Calibrate from the original six-second clip, independent of either layout.
    var first := _panel.clip_rect(0, 0)
    var height := (_panel.clip_rect(2, 0).get_center().y - first.get_center().y) / 2.0
    return first.get_center() + Vector2(first.size.x * (seconds - 6.0) / 6.0, row * height)


func _press(point: Vector2, down: bool) -> void:
    var event := InputEventMouseButton.new()
    event.position = point
    event.global_position = point
    event.button_index = MOUSE_BUTTON_LEFT
    event.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
    event.pressed = down
    _viewport.push_input(event, true)


func _motion(a: Vector2, b: Vector2) -> void:
    var event := InputEventMouseMotion.new()
    event.position = b
    event.global_position = b
    event.relative = b - a
    event.button_mask = MOUSE_BUTTON_MASK_LEFT
    _viewport.push_input(event, true)


func _drag(local: Vector2, end: Vector2) -> void:
    var transform := _panel.get_global_transform_with_canvas()
    var a := transform * local
    var b := transform * end
    _press(a, true)
    if a != b:
        _motion(a, (a + b) / 2.0)
        _motion((a + b) / 2.0, b)
    _press(b, false)


func _drop(minimal: bool) -> void:
    _panel.set_minimal(minimal)
    var data := _model.placement(_model.slot(0))
    var target := _point(1)
    _check(data.duration == 2.0 and data.fade_out == 0.0 and not data.live, "vault timing and explicit false")
    _check(_panel._can_drop_data(target, data), "both layouts accept the native placement")
    _check(not _panel.dirty() and _panel.export_strokes().is_empty(), "hover has no document effect")
    _panel._drop_data(target, data)
    var expected := {"track": "empty", "start": 72.0, "payload": data.duplicate(true)}
    _check(_panel.export_strokes() == [expected], "drop uses project time and the entire vault payload")
    _check(_panel.export_edits().is_empty() and _panel.dirty(), "drop is separate from clip timing changes")
    data.channels[0][2] = 128
    var exported: Array = _panel.export_strokes()
    if not exported.is_empty():
        exported[0].payload.fixture_ids.clear()
    _check(_panel.export_strokes() == [expected], "input and exported payloads cannot mutate history")
    _panel.undo()
    _check(not _panel.dirty() and _panel.export_strokes().is_empty(), "one undo removes a drop")
    _panel.redo()
    _check(_panel.export_strokes() == [expected], "redo restores nested values including zero")
    _panel.undo()


func _native_drag() -> void:
    var slots := Slots.new()
    slots.model = _model
    slots.position = Vector2(36, 340)
    slots.size = Vector2(800, 150)
    _app.add_child(slots)
    await process_frame
    var src := slots.get_global_transform_with_canvas() * slots.slot_rect(0).get_center()
    var dst := _panel.get_global_transform_with_canvas() * _point(1)
    var outside := src + Vector2(0, -42)
    _press(src, true)
    _motion(src, outside)
    _check(slots.dragging and _viewport.gui_is_dragging(), "leaving the slot begins a real viewport drag")
    _motion(outside, dst)
    await process_frame
    _check(_viewport.gui_get_hovered_control() == _panel, "arranger owns the drop target")
    _press(dst, false)
    await process_frame
    _check(_viewport.gui_is_drag_successful(), "viewport accepts vault drag")
    var inserted: Array = _panel.export_strokes()
    _check(not slots.dragging and inserted.size() == 1, "release routes slot data to the arranger")
    if inserted.size() == 1:
        _check(inserted[0].track == "empty" and is_equal_approx(inserted[0].start, 72.0)
            and inserted[0].payload == _model.placement(_model.slot(0)), "native placement matches the composer")
    _check(_model.active.is_empty() and not _model.dirty(), "drag does not activate or edit the source")
    _panel.undo()
    slots.free()


func _paint() -> void:
    _panel.set_brush(_model, ["unit-a"])
    _panel.set_minimal(false)
    _drag(_point(1), _point(1, 16))
    _check(not _panel.dirty() and is_equal_approx(_app.clock, 16.0), "classic empty lane still scrubs")
    _panel.set_minimal(true)
    _drag(_point(1), _point(1))
    _check(not _panel.dirty() and is_equal_approx(_app.clock, 12.0), "single click seeks, no stroke")
    _drag(_point(0, 6), _point(0, 7))
    _check(_panel.export_strokes().is_empty() and _panel.export_edits().size() == 1,
        "existing clip takes priority over brush")
    _panel.undo()
    for row in [2, 3, 4]:
        _drag(_point(row), _point(row, 14))
        _check(not _panel.dirty() and _panel.export_strokes().is_empty(), "cannot paint lane " + str(row))
    _drag(_point(1, 18), _point(1))
    var target: Dictionary = _app.data.arrangement.tracks[1]
    var stroke := _model.stroke(target, 78.0, 72.0, ["unit-a"], false)
    _check(_panel.export_strokes() == [stroke], "reverse brush drag normalizes endpoints")
    _panel.undo()
    _panel.set_brush(_model, ["unit-b", "unit-a"], true)
    _drag(_point(1), _point(1, 18))
    var blank := _model.stroke(target, 72.0, 78.0, ["unit-b", "unit-a"], true)
    _check(_panel.export_strokes() == [blank] and blank.payload.kind == "brush",
        "blank stroke uses the ordered fixture selection instead of the active scene")
    _panel.undo()
    _panel.set_brush(null)
    _drag(_point(1), _point(1, 16))
    _check(not _panel.dirty() and is_equal_approx(_app.clock, 16.0), "unbinding restores scrub")


func _edit_inserted(minimal: bool) -> void:
    _panel.set_minimal(minimal)
    var target: Dictionary = _app.data.arrangement.tracks[1]
    var source := _model.stroke(target, 72.0, 78.0, [], false)
    var original := source.duplicate(true)
    _check(_panel.insert_stroke(source), "insert a clip for timing edits")
    var step := _point(1, 16.0) - _point(1, 15.0)
    _drag(_point(1, 15.0), _point(1, 16.0))
    var moved := _model.stroke(target, 73.0, 79.0, [], false)
    _check(_panel.export_strokes() == [moved], "moving the new clip retains scene and timing options")
    var left := _point(1, 13.0) + Vector2(2, 0)
    _drag(left, left + step)
    var left_trim := _model.stroke(target, 74.0, 79.0, [], false)
    _check(_panel.export_strokes() == [left_trim], "trim start preserves the new clip end and payload")
    var right := _point(1, 19.0) - Vector2(2, 0)
    _drag(right, right - step)
    var both := _model.stroke(target, 74.0, 78.0, [], false)
    _check(_panel.export_strokes() == [both], "trim end preserves the new clip start and payload")
    _check(_panel.export_edits().is_empty() and source == original, "insert edits leave originals untouched")
    for expected in [left_trim, moved, original]:
        _panel.undo()
        _check(_panel.export_strokes() == [expected], "undo one gesture on the inserted clip")
    _panel.redo()
    _check(_panel.export_strokes() == [moved], "redo insertion move without losing nested data")
    _panel.undo()
    _panel.undo()
    _check(not _panel.dirty() and _panel.export_strokes().is_empty(), "back to the unmodified source")


func _history() -> void:
    var tracks: Array = _app.data.arrangement.tracks
    var first := _model.stroke(tracks[1], 70.0, 73.0, [], false)
    var second := _model.stroke(tracks[0], 74.0, 78.0, ["unit-a"], true)
    _check(_panel.insert_stroke(first), "insert a real vault model stroke")
    _drag(_point(0, 6), _point(0, 7))
    var timing: Array = _panel.export_edits()
    _check(timing.size() == 1 and _panel.export_strokes() == [first], "original clip can still move")
    _panel.mark_saved()
    _panel.set_minimal(false)
    _check(not _panel.dirty() and _panel.export_strokes() == [first], "layout change preserves save point")
    _check(_panel.insert_stroke(second) and _panel.dirty(), "second stroke makes a saved view dirty")
    _panel.undo()
    _check(not _panel.dirty() and _panel.export_strokes() == [first] and _panel.export_edits() == timing,
        "undo second stroke reaches mixed save point")
    _panel.undo()
    _check(_panel.dirty() and _panel.export_edits().is_empty() and _panel.export_strokes() == [first],
        "undo timing only across save point")
    _panel.undo()
    _check(_panel.dirty() and _panel.export_strokes().is_empty(), "undo first stroke leaves snapshot unsaved")
    _panel.redo()
    _panel.redo()
    _check(not _panel.dirty() and _panel.export_edits() == timing, "redo reaches saved mixture")
    _panel.redo()
    _check(_panel.dirty() and _panel.export_strokes() == [first, second], "redo preserves order")
    _panel.undo()
    _check(_panel.insert_stroke(_model.stroke(tracks[1], 78.0, 79.0, [], false))
        and not _panel.can_redo() and _panel.dirty(), "new brush branch replaces stale redo")
    _check(_app.data == _snapshot, "mixed edits leave the project and vault snapshot untouched")


func _reject() -> void:
    _panel.setup(_app)
    var good := _model.stroke(_app.data.arrangement.tracks[0], 71.0, 72.0, [], false)
    for row in [2, 3, 4]:
        var invalid := good.duplicate(true)
        invalid.track = _app.data.arrangement.tracks[row].id
        _check(not _panel.insert_stroke(invalid), "direct insert rejects " + invalid.track)
        _check(not _panel._can_drop_data(_point(row), good.payload), "drop rejects " + invalid.track)
    for point in [Vector2(12, 45), Vector2(550, 5), Vector2(-40, 0), Vector2(550, 255)]:
        _check(not _panel._can_drop_data(point, good.payload), "outside DMX track")
    for value in [-1, "72", true, null, NAN, INF, 86400.0]:
        var invalid := good.duplicate(true)
        invalid.start = value
        _check(not _panel.insert_stroke(invalid), "invalid start " + str(value))
    for value in [-1.0, 0.0, 0.023, "2", false, null, NAN, INF, 86400.0]:
        var invalid := good.duplicate(true)
        invalid.payload.duration = value
        _check(not _panel.insert_stroke(invalid), "invalid duration " + str(value))
        _check(not _panel._can_drop_data(_point(1), invalid.payload), "reject malformed hover " + str(value))
    for kind in ["other", ""]:
        var invalid := good.duplicate(true)
        invalid.payload.kind = kind
        _check(not _panel.insert_stroke(invalid), "invalid payload kind")
    var unknown := good.duplicate(true)
    unknown.track = "removed"
    _check(not _panel.insert_stroke(unknown) and not _panel.insert_stroke({}), "missing track or payload")
    _check(not _panel.can_undo() and not _panel.dirty() and _panel.export_strokes().is_empty(),
        "all rejected inputs leave history clean")


func _limits() -> void:
    var target: Dictionary = _app.data.arrangement.tracks[1]
    var huge := _model.stroke(target, 72.0, 73.0, [], false)
    huge.payload.name = "水".repeat(700000)
    _check(not _panel._can_drop_data(_point(1), huge.payload), "oversized UTF-8 drop refuses hover")
    _panel._drop_data(_point(1), huge.payload)
    _check(not _panel.dirty() and not _panel.can_undo(), "oversized drop records nothing")
    _check(not _panel.insert_stroke(huge), "reject a single payload larger than 2 MiB in UTF-8")
    var accepted := 0
    for i in 256:
        var start := 61.0 + i * 0.0625
        if _panel.insert_stroke(_model.stroke(target, start, start + 0.03125, ["unit-b"], true)):
            accepted += 1
    _check(accepted == 256 and _panel.export_strokes().size() == 256, "all 256 valid strokes accepted")
    var extra := _model.stroke(target, 80.0, 81.0, [], false)
    _check(not _panel.insert_stroke(extra), "reject stroke 257")
    _panel.undo()
    _check(_panel.export_strokes().size() == 255 and _panel.insert_stroke(extra),
        "undo releases one slot and a fresh branch can reuse it")
    _panel.setup(_app)
    var ids := []
    for i in 256:
        ids.append("unit-%d-" % i + "雨".repeat(16))
    var full := false
    for i in 160:
        var start := 61.0 + i * 0.125
        var stroke := _model.stroke(target, start, start + 0.125, ids, true)
        if not _panel.insert_stroke(stroke):
            var existing: Array = _panel.export_strokes()
            var bytes := JSON.stringify(existing, "", true, true).to_utf8_buffer().size()
            _check(existing.size() == i and i > 0 and bytes <= LIMIT, "bounded cumulative UTF-8 transfer")
            existing.append(stroke)
            _check(JSON.stringify(existing, "", true, true).to_utf8_buffer().size() > LIMIT,
                "the next valid stroke would exceed 2 MiB")
            full = true
            break
    _check(full, "cumulative limit reached before the count limit")


func _run() -> void:
    _setup()
    await process_frame
    for minimal in [false, true]:
        _drop(minimal)
        await _native_drag()
    _paint()
    _edit_inserted(false)
    _edit_inserted(true)
    _history()
    _reject()
    _limits()
    _check(_app.data == _snapshot and not _model.dirty(), "no writes through snapshot references")
    _viewport.free()
    print("STUDIO_STROKES checks=", _checks, " failures=", _failures)
    quit(1 if _failures else 0)
