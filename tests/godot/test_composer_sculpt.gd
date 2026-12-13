extends SceneTree
## Run with Godot --headless --path game --script <this file>.
## Synthetic viewport events only. No stage, project, output or provider access.
const Sculpt := preload("res://composer/sculpt.gd")
const CLIPS := [
    {"track": "a", "clip": "c", "name": "主喷", "start": 2.0, "duration": 4.0, "rate": 1.25,
        "fade_in": 0.3, "fade_out": 0.4, "curve": "linear", "private": ["omit"]},
    {"track": "b", "clip": "c", "name": "主喷", "start": 8.0, "duration": 0.5, "rate": 1.0},
    {"track": "b", "clip": "d", "name": "双轴", "start": 5.0, "duration": 1.0, "rate": 1.0},
]
const SHIFT := {"shift_ms": 500, "stagger_ms": 250, "alternate": false, "fade_in_ms": 0,
    "fade_out_ms": 800, "rate_cent": 150, "curve": "exp"}
var _checks := 0
var _failed := 0
var _panel := Sculpt.new()
var _last := []
var _requests := []
var _batches := []


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        push_error(label)
        _failed += 1


func _field(key: String) -> LineEdit:
    return _panel.get_node(key) as LineEdit


func _write(key: String, value: String) -> void:
    var field := _field(key)
    field.text = value
    field.text_changed.emit(value)
    field.grab_focus()


func _press(key: String) -> void:
    var button := _panel.get_node(key) as Button
    var point := button.get_global_transform_with_canvas() * (button.size / 2.0)
    for down in [true, false]:
        var event := InputEventMouseButton.new()
        event.position = point
        event.global_position = point
        event.pressed = down
        event.button_index = MOUSE_BUTTON_LEFT
        event.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
        root.push_input(event, true)


func _key(code: Key, repeat := false) -> void:
    for down in [true, false]:
        var event := InputEventKey.new()
        event.keycode = code
        event.pressed = down
        event.echo = down and repeat
        root.push_input(event, true)


func _layout() -> void:
    var area := Rect2(Vector2.ZERO, _panel.size)
    var taken: Array[Rect2] = []
    for child: Control in _panel.get_children():
        if not child.visible:
            continue
        var rect := child.get_rect()
        _check(area.encloses(rect) and rect.size.y >= 28, "usable hit bounds for " + child.name)
        _check(taken.all(func(other): return not other.intersects(rect)), "no overlap for " + child.name)
        taken.append(rect)


func _manual() -> void:
    _check(_panel.get_node("Apply").disabled, "requires selection")
    _check(not _field("Instruction").visible, "no pretend providers")
    _panel.set_selection(CLIPS)
    _write("shift_ms", "500")
    _write("stagger_ms", "250")
    _write("fade_in_ms", "0")
    _write("fade_out_ms", "800")
    _write("rate_cent", "150")
    _press("Curve")
    _press("Curve")
    _press("Apply")
    _check(_panel.has_preview() and _last.size() == 3, "manual proposal via real controls")
    if _last.size() != 3:
        return
    _check(_last[0].start == 2.5 and _last[1].start == 8.75 and _last[2].start == 6.0,
        "same ordered stagger as the Qt minimal VM")
    _check(_last[0].fade_in == 0 and _last[1].fade_out == 0.25 and _last[2].fade_out == 0.5,
        "zero preserved and fades capped at half duration")
    _check(_last[1].track == "b" and _last[1].clip == "c" and _last[0].rate == 1.5
        and _last[0].curve == "exp" and not _last[0].has("private") and not _last[0].has("name"),
        "stable keys and only transferable data")
    _key(KEY_ESCAPE)
    _check(_last.is_empty() and _batches.is_empty(), "Escape clears overlay and never commits")
    _press("Order")
    _field("shift_ms").grab_focus()
    _key(KEY_ENTER)
    _check(_last.size() == 3 and _last[2].start == 5.5, "alternating stagger")
    _key(KEY_ENTER, true)
    _check(_batches.is_empty(), "key repeat does not accept a preview")
    _last[0].start = 99.0
    _key(KEY_ENTER)
    _check(_batches.size() == 1 and _batches[0][0].start == 2.5 and _last.is_empty(),
        "commit once, immune to an overlay listener changing its copy")
    _check(not _panel.commit_preview() and _batches.size() == 1, "single-use proposal")
    _write("shift_ms", "two")
    _key(KEY_ENTER)
    _check(not _panel.has_preview(), "invalid manual value rejected")
    _write("shift_ms", "100")
    _key(KEY_KP_ENTER)
    _write("shift_ms", "-150")
    _check(not _panel.has_preview() and _last.is_empty(), "field changes discard stale preview")


func _validation() -> void:
    var missing := SHIFT.duplicate()
    missing.erase("curve")
    _check(not _panel.preview_manual(missing), "strict shape")
    for patch: Dictionary in [{"shift_ms": true}, {"shift_ms": -10000000}, {"stagger_ms": null},
            {"alternate": 0}, {"fade_in_ms": INF}, {"fade_out_ms": 4.5}, {"rate_cent": 801},
            {"rate_cent": 9}, {"curve": "quad"}, {"extra": 0}]:
        _check(not _panel.preview_manual(SHIFT.merged(patch, true)), "reject " + str(patch))
    var relative := {"shift_ms": -9999999, "stagger_ms": 0, "alternate": false,
        "fade_in_ms": null, "fade_out_ms": null, "rate_cent": null, "curve": null}
    _check(_panel.preview_manual(relative), "optional values null")
    if _last.size() == 3:
        _check(_last[0].start == 0 and _last[0].fade_in == 0.3 and _last[0].curve == "linear"
            and not _last[1].has("fade_in") and _last[0].rate == 1.25, "keep individual values and omissions")
    _panel.set_selection([CLIPS[0], CLIPS[0]])
    _check(_last.is_empty() and not _panel.preview_manual(SHIFT), "reject duplicate target")
    _panel.set_selection([CLIPS[0], CLIPS[1].merged({"duration": NAN}, true)])
    _check(not _panel.preview_manual(SHIFT), "malformed selection rejected atomically")
    var clips := [CLIPS[0].merged({"start": 86395.9}, true)]
    _panel.set_selection(clips)
    clips[0].duration = 2.0
    _check(_panel.preview_manual(SHIFT) and _last[0].start == 86396.0, "snapshot and clamp project end")
    _panel.set_selection(CLIPS)
    _check(not _panel.has_preview() and _last.is_empty(), "selection invalidates preview")


func _providers() -> void:
    _panel.set_providers([{"provider_id": "offline", "available": false},
        {"provider_id": "malformed", "available": "false"}, "a", "a",
        {"provider_id": "b", "name": "B", "available": true}])
    _layout()
    _press("Provider")
    _write("Instruction", "  错峰  ")
    _press("Generate")
    _check(_requests.size() == 1 and _requests[0][0] == "b" and _requests[0][1] == "错峰",
        "only available registered providers, trimmed input")
    if _requests.is_empty():
        return
    var first: int = _requests[-1][2]
    _key(KEY_ESCAPE)
    _check(not _panel.accept_proposal(first, SHIFT), "cancel invalidates pending provider")
    _key(KEY_ENTER)
    var second: int = _requests[-1][2]
    _panel.set_selection([CLIPS[2]])
    _check(second > first and not _panel.accept_proposal(second, SHIFT), "stale selection rejected")
    _key(KEY_ENTER)
    var third: int = _requests[-1][2]
    _check(not _panel.accept_proposal(first, SHIFT), "old request cannot consume the current one")
    _check(_panel.accept_proposal(third, JSON.parse_string(JSON.stringify(SHIFT))), "JSON number handling")
    _check(not _panel.accept_proposal(third, SHIFT) and _last.size() == 1, "reject replay")
    _key(KEY_ENTER)
    _check(_batches.size() == 2 and _batches[-1][0].clip == "d" and _last.is_empty(), "provider commit")
    _key(KEY_ENTER)
    _panel.hide()
    _check(not _panel.accept_proposal(_requests[-1][2], SHIFT), "hidden view invalidates pending requests")


func _comparison() -> void:
    var keep := {"shift_ms": 0, "stagger_ms": 0, "alternate": false,
        "fade_in_ms": null, "fade_out_ms": null, "rate_cent": null, "curve": null}
    _panel.set_selection(CLIPS)
    _check(not _panel.preview_manual(keep), "do not generate undo records for unchanged values")
    for change: Dictionary in [{"stagger_ms": 10}, {"fade_in_ms": 0}, {"fade_out_ms": 500},
            {"rate_cent": 100}, {"curve": "exp"}]:
        _check(_panel.preview_manual(keep.merged(change, true)), "single change " + str(change))
        await process_frame
    var batch := []
    for i in 8192:
        batch.append({"track": "a", "clip": str(i), "start": float(i), "duration": 0.25, "rate": 1.0})
    _panel.set_selection(batch)
    var start := Time.get_ticks_usec()
    _check(_panel.preview_manual(SHIFT) and _last.size() == batch.size() and _last[-1].start == 10239.25,
        "all selected clips processed in selection order")
    print("composer sculpt: 8192-clip preview in %.2f ms" % ((Time.get_ticks_usec() - start) / 1000.0))
    _check(_panel.get_node("Apply").disabled and not _panel.commit_preview() and _panel.has_preview(),
        "oversized batch stays visible and cannot be silently lost on submit")
    _panel.set_selection(batch.slice(0, 4096))
    _check(_panel.preview_manual(SHIFT) and _panel.commit_preview() and _batches[-1].size() == 4096,
        "wire maximum commits in a single batch")
    _panel.setup(root)
    _check(_last.is_empty() and _field("Instruction").text.is_empty(), "reload drops requests and text")


func _run() -> void:
    var host := Node.new()
    root.add_child(host)
    host.add_child(_panel)
    _panel.position = Vector2(12, 19)
    _panel.size = Vector2(900, 105)
    _panel.setup(host)
    _panel.previewed.connect(func(edits): _last = edits)
    _panel.committed.connect(func(edits): _batches.append(edits))
    _panel.micro_sculpt_requested.connect(func(id, text, request): _requests.append([id, text, request]))
    await process_frame
    _layout()
    _manual()
    _validation()
    _providers()
    _panel.show()
    _panel.size.x = 1280
    _layout()
    _panel.set_providers([])
    await _comparison()
    host.free()
    print("composer sculpt: %d checks, %d failures" % [_checks, _failed])
    quit(1 if _failed else 0)
