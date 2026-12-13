extends SceneTree
## Two real native controls in a private viewport. The optional --emit-draft
## prints only the synthetic test fixture for a Python edit_command roundtrip.
const Vault := preload("res://composer/vault.gd")
const Arranger := preload("res://studio/arranger.gd")
var _viewport := SubViewport.new()
var _panel := Vault.new()
var _timeline := Arranger.new()
var _checks := 0
var _failed := 0


class Stage extends Node:
    var face: Font = ThemeDB.fallback_font
    var data := {"arrangement": {"tracks": [{"id": "water", "name": "喷口", "kind": "dmx",
        "clips": [{"id": "seed", "start": 24.0, "duration": 3.0, "rate": 1.0}]}]},
        "vault": {"bpm": 96.0, "entries": []}}
    var duration := 32.0
    var clock := 0.0

    func seek_to(value: float) -> void:
        clock = value


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, info: String) -> void:
    _checks += 1
    if not ok:
        _failed += 1
        push_error(info)


func _mouse(p: Vector2, down: bool, alt := false) -> void:
    var event := InputEventMouseButton.new()
    event.position = p
    event.global_position = p
    event.pressed = down
    event.button_index = MOUSE_BUTTON_LEFT
    event.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
    event.alt_pressed = alt
    _viewport.push_input(event, true)


func _motion(a: Vector2, b: Vector2) -> void:
    var event := InputEventMouseMotion.new()
    event.position = b
    event.global_position = b
    event.relative = b - a
    event.button_mask = MOUSE_BUTTON_MASK_LEFT
    _viewport.push_input(event, true)


func _click(path: String) -> void:
    var control := _panel.get_node(path) as Control
    var p := control.get_global_rect().get_center()
    _mouse(p, true)
    _mouse(p, false)


func _paint(a: Vector2, b: Vector2, alt: bool) -> void:
    _mouse(a, true, alt)
    _motion(a, b)
    _mouse(b, false, alt)


func _sculpt() -> void:
    _panel.sculpt_committed.connect(_timeline.apply_sculpt)
    _panel.set_selection([{"track": "water", "clip": "seed", "start": 24.0, "duration": 3.0, "rate": 1.0}])
    _click("Tab2")
    var proposal := {"shift_ms": -250, "stagger_ms": 0, "alternate": false,
        "fade_in_ms": 0, "fade_out_ms": 4000, "rate_cent": 125, "curve": "exp"}
    _check(_panel.sculpt.preview_manual(proposal) and not _timeline.dirty(), "micro-sculpt preview stays local")
    _click("Sculpt/Apply")
    var edits := _timeline.export_edits()
    _check(edits.size() == 1, "batch accepted by native timeline")
    if edits:
        _check(edits[0].start == 23.75 and edits[0].fade_in == 0 and edits[0].fade_out == 1.5
            and edits[0].rate == 1.25 and edits[0].curve == "exp", "complete projected edit")
    _timeline.undo()
    _check(not _timeline.dirty(), "one undo restores micro-sculpt")
    _click("Tab0")


func _protect_identity(id: String) -> void:
    var notices := []
    _panel.notice.connect(func(message): notices.append(message))
    var draft := _panel.export_changes()
    var original: Dictionary = _timeline.export_strokes()[0]
    var branch := {"track": "water", "start": 0.0, "payload": {"kind": "brush", "duration": 0.5,
        "fixture_ids": [], "name": "制作效果"}}
    _check(not _panel.can_remove(id) and not _panel.remove_selected(), "block direct deletion")
    _panel.undo()
    _check(notices.size() == 2 and _panel.export_changes() == draft and _panel.can_undo(),
        "undoing scene creation is also blocked, without popping history")
    _timeline.undo()
    _timeline.undo()
    _check(not _panel.can_remove(id), "last remaining reference prevents deletion")
    _timeline.undo()
    _check(_timeline.can_redo(), "timeline can still restore the stroke")
    _check(not _panel.can_remove(id), "recoverable strokes also protect the identity")
    _check(_timeline.insert_stroke(branch) and not _timeline.can_redo(), "new branch releases redo references")
    _check(_panel.can_remove(id) and _panel.remove_selected(), "deletion allowed when all references are gone")
    _panel.undo()
    _check(_timeline.insert_stroke(original), "reuse the same scene after restoring it")
    _panel.redo()
    _check(notices.size() == 3 and _panel.can_redo() and _panel.export_changes() == draft,
        "redoing a deletion cannot orphan the restored stroke")
    _timeline.undo()
    _timeline.insert_stroke(branch)
    _panel.redo()
    _check(not _panel.dirty(), "blocked redo remains usable after reference release")


func _run() -> void:
    _viewport.size = Vector2i(1200, 550)
    _viewport.disable_3d = true
    root.add_child(_viewport)
    _viewport.notify_mouse_entered()
    var app := Stage.new()
    var face := FontFile.new()
    var path := ProjectSettings.globalize_path("res://../assets/brand/fonts/ChillRoundGothic_Medium.otf")
    if FileAccess.file_exists(path) and face.load_dynamic_font(path) == OK:
        app.face = face
    _viewport.add_child(app)
    app.add_child(_panel)
    _panel.position = Vector2(64, 312)
    _panel.size = Vector2(1024, 152)
    _panel.setup(app)
    _panel.set_fixture_ids(["left", "right"])
    app.add_child(_timeline)
    _timeline.position = Vector2(64, 30)
    _timeline.size = Vector2(1024, 220)
    _timeline.setup(app)
    _timeline.set_minimal(true)
    _timeline.bind_vault(_panel)
    _panel.set_reference_check(_timeline.references_scene)
    await process_frame
    _sculpt()
    _click("Library/New")
    _click("Desk/Preset2")
    _panel.desk.set_quick({"pump": 0})
    _panel.desk.curve.committed.emit({"points": [{"x": 0, "y": 0, "c2x": 0.3, "c2y": 1}, {"x": 1, "y": 1}]})
    _click("Desk/New")
    _click("Library/Unit")
    _click("Library/Hold")
    _click("Brush")
    _check(_panel.dirty() and not _timeline.dirty(), "saving a custom effect edits only the vault")
    _check(_panel.brush_enabled and _panel.brush_payload().duration == 2.5, "armed actual BPM-aware brush")
    var src := _panel.grid.get_global_transform_with_canvas() * _panel.grid.slot_rect(0).get_center()
    var end := _timeline.get_global_transform_with_canvas() * Vector2(250, 48)
    var mid := src - Vector2(0, 28)
    _mouse(src, true)
    _motion(src, mid)
    _motion(mid, end)
    await process_frame
    _check(_viewport.gui_is_dragging() and _viewport.gui_get_hovered_control() == _timeline, "native target")
    _mouse(end, false)
    await process_frame
    _check(_viewport.gui_is_drag_successful() and not _panel.dragging, "slot delivered to arranger")
    _paint(end + Vector2(310, 0), end + Vector2(240, 0), false)
    _paint(end + Vector2(395, 0), end + Vector2(485, 0), true)
    var strokes := _timeline.export_strokes()
    _check(strokes.size() == 3, "native drag followed by reverse paint and Alt paint")
    if strokes.size() == 3:
        var scene: Dictionary = _panel.export_changes().upsert[0]
        for i in 2:
            var payload: Dictionary = strokes[i].payload
            _check(payload.kind == "vault" and payload.id == scene.id and payload.name == "螺旋", "identity survives")
            _check(payload.channel_values.pump == 0 and payload.macro_envelopes == scene.macro_envelopes,
                "zero and Bezier data survive placement")
            _check(payload.hold_mode == "last_frame" and payload.fade_out == 0.0, "hold and fade")
        _check(strokes[2].payload.kind == "brush" and strokes[2].payload.fixture_ids == ["left", "right"],
            "blank stroke keeps the device selection")
        _timeline.undo()
        _check(_timeline.export_strokes().size() == 2 and _panel.dirty(), "independent timeline undo")
        _timeline.redo()
        _check(_timeline.export_strokes() == strokes, "redo deterministic")
        if OS.get_cmdline_user_args().has("--emit-draft"):
            print("COMPOSER_DRAFT ", JSON.stringify({"vault": _panel.export_changes(), "strokes": strokes}, "", true, true))
        _protect_identity(scene.id)
    app.free()
    _viewport.free()
    await process_frame
    print("COMPOSER_TRANSFER checks=", _checks, " failed=", _failed)
    quit(1 if _failed else 0)
