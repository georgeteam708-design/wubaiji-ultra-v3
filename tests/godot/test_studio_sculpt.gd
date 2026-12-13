extends SceneTree
## Real composer signals and viewport clicks over an immutable synthetic score.
## No providers, media, workbench processes, projects or device output.
const Arranger := preload("res://studio/arranger.gd")
const Vault := preload("res://composer/vault.gd")
const SCORE := {"arrangement": {"tracks": [
    {"id": "a", "kind": "dmx", "name": "喷泉", "clips": [
        {"id": "same", "name": "主喷", "start": 3.0, "duration": 4.0, "rate": 1.25},
        {"id": "tail", "name": "收束", "start": 8.0, "duration": 2.0, "rate": 1.0}]},
    {"id": "b", "kind": "dmx", "name": "喷泉", "clips": [
        {"id": "same", "name": "主喷", "start": 12.0, "duration": 1.0, "rate": 1.0}]},
]}, "vault": {"entries": [{"id": "scene-1", "name": "主喷", "fixture_ids": ["fixture-a"]}]}}
const MANUAL := {"shift_ms": 500, "stagger_ms": 250, "alternate": false,
    "fade_in_ms": 125, "fade_out_ms": 750, "rate_cent": 150, "curve": "exp"}
const FIRST := {"track": "a", "clip": "same", "start": 4.0, "duration": 3.0, "rate": 2.0}
const SECOND := {"track": "b", "clip": "same", "start": 13.0, "duration": 1.0, "rate": 1.5,
    "fade_in": 0.0, "fade_out": 0.25, "curve": "linear"}
var _checks := 0
var _failures := 0
var _proposals := []
var _batches := 0
var _app := Stage.new()
var _panel := Arranger.new()
var _vault := Vault.new()


class Stage extends Node:
    var face: Font = ThemeDB.fallback_font
    var data: Dictionary
    var duration := 24.0
    var clock := 0.0
    var playing := false

    func seek_to(seconds: float) -> void:
        clock = seconds


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(label)


func _setup() -> void:
    _app.data = SCORE.duplicate(true)
    root.add_child(_app)
    _app.add_child(_panel)
    _panel.position = Vector2(36, 32)
    _panel.size = Vector2(1100, 240)
    _panel.setup(_app)
    _app.add_child(_vault)
    _vault.position = Vector2(36, 310)
    _vault.size = Vector2(1100, 152)
    _vault.setup(_app)
    _vault.set_reference_check(_panel.references_scene)
    _vault.bind_clip_history(_panel)
    _vault.get_node("Tab2").pressed.emit()
    _panel.selection_changed.connect(func(): _vault.set_selection(_panel.selected_clips()))
    _vault.sculpt_previewed.connect(func(edits): _proposals = edits.duplicate(true))
    _vault.sculpt_committed.connect(_panel.apply_sculpt)
    _vault.sculpt_committed.connect(func(_edits): _batches += 1)


func _select(row: int, index: int, add := false) -> void:
    var local := _panel.clip_rect(row, index).get_center()
    var point := _panel.get_global_transform_with_canvas() * local
    for down in [true, false]:
        var event := InputEventMouseButton.new()
        event.position = point
        event.global_position = point
        event.ctrl_pressed = add
        event.button_index = MOUSE_BUTTON_LEFT
        event.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
        event.pressed = down
        root.push_input(event, true)


func _order(rows: Array) -> Array:
    return rows.map(func(row): return [row.track, row.clip])


func _batch(minimal: bool, curve: String) -> void:
    _panel.set_minimal(minimal)
    _select(1, 0)
    _select(0, 0, true)
    _select(0, 1, true)
    var order := [["b", "same"], ["a", "same"], ["a", "tail"]]
    _check(_order(_panel.selected_clips()) == order, "Ctrl-click preserves click order and track identity")
    _check(not _panel.dirty() and not _panel.can_undo(), "multi-selection is not an edit")
    var proposal := MANUAL.merged({"curve": curve}, true)
    var commits := _batches
    _check(_vault.sculpt.preview_manual(proposal), "manual preview in the real vault")
    _check(_order(_proposals) == order, "vault receives selection order")
    _check(_panel.export_edits().is_empty() and not _panel.dirty(), "preview cannot alter the timeline")
    var edits := _proposals.duplicate(true)
    _check(_vault.sculpt.commit_preview() and _batches == commits + 1, "one committed signal")
    _check(not _vault.sculpt.commit_preview() and _batches == commits + 1, "proposal cannot be reused")
    var exported := _panel.export_edits()
    _check(exported.size() == 3 and _panel.dirty(), "one signal applies the whole batch")
    for i in edits.size():
        var item: Dictionary = edits[i]
        _check(item.start == [12.5, 3.75, 9.0][i], "shift and stagger in user order")
        _check(item.fade_in == 0.125 and item.fade_out == [0.5, 0.75, 0.75][i],
            "convert ms to seconds and cap at half duration")
        _check(item.rate == 1.5 and item.curve == curve and exported.has(item),
            "export timing, rate and " + curve + " curve for " + item.track + "/" + item.clip)
    _panel.undo()
    _check(not _panel.dirty() and not _panel.can_undo() and _panel.export_edits().is_empty(),
        "one undo removes all three changes")
    _panel.redo()
    _check(_panel.export_edits() == exported and not _panel.can_redo(), "one redo restores entire batch")
    _panel.undo()


func _reject(edits: Array, label: String) -> void:
    var old := _panel.export_edits()
    var selection := _panel.selected_clips()
    _check(not _panel.apply_sculpt(edits), "reject " + label)
    _check(_panel.export_edits() == old and _panel.selected_clips() == selection and not _panel.dirty()
        and _panel.can_redo() and not _panel.can_undo(), "no partial write or lost redo after " + label)


func _invalid() -> void:
    # The last undone real preview is a sentinel for accidental history changes.
    _reject([], "empty batch")
    _reject([FIRST, FIRST.duplicate()], "duplicate pair")
    _reject([FIRST, null], "missing record")
    for field in ["track", "clip", "start", "duration", "rate"]:
        var item := SECOND.duplicate()
        item.erase(field)
        _reject([FIRST, item], "missing " + field)
    for patch in [{"track": "missing"}, {"clip": "unavailable"}, {"clip": ""}, {"start": -1.0},
            {"start": 86400.0}, {"start": NAN}, {"duration": 0.023}, {"duration": true},
            {"duration": INF}, {"rate": "1.5"}, {"rate": 0.0}, {"fade_in": -0.1},
            {"fade_out": INF}, {"fade_out": "0.25"}, {"curve": "other"}]:
        _reject([FIRST, SECOND.merged(patch, true)], "invalid " + str(patch))
    _panel.redo()
    _check(_panel.export_edits().size() == 3, "rejected batches leave the actual redo intact")
    _panel.undo()


func _mixed() -> void:
    _select(0, 1)
    _check(_panel.set_rate(0.75), "ordinary timing edit")
    var ordinary := _panel.export_edits()
    var track: Dictionary = _app.data.arrangement.tracks[1]
    var stroke := _vault.model.stroke(track, 16.0, 19.0, ["fixture-a"], true)
    _check(_panel.insert_stroke(stroke), "insert a brush clip")
    _check(not _vault.sculpt.preview_manual(MANUAL), "new clips have no saved identity to sculpt")
    _check(not _panel.apply_sculpt([FIRST, SECOND.merged({"clip": ""}, true)]),
        "draft identity cannot be smuggled into a real batch")
    _check(_panel.export_edits() == ordinary and _panel.export_strokes() == [stroke],
        "draft rejection preserves existing timing and insertion")
    _select(0, 0, true)
    var selected := _panel.selected_clips()
    _check(selected.size() <= 1 or selected.all(func(row): return row.clip != ""),
        "Ctrl selection never mixes draft and saved identities")
    _panel.mark_saved()
    var changes := [FIRST.duplicate(), SECOND.duplicate()]
    _check(_panel.apply_sculpt(changes), "apply arbitrary existing targets, including an unselected track")
    changes[1].start = 0.0
    var batch := _panel.export_edits()
    _check(batch.size() == 3 and batch.has(SECOND) and batch.has(FIRST),
        "optional fades, explicit zero and copied accepted values")
    _panel.undo()
    _check(not _panel.dirty() and _panel.export_edits() == ordinary and _panel.export_strokes() == [stroke],
        "undo batch returns to saved timing plus draft")
    _panel.undo()
    _check(_panel.dirty() and _panel.export_strokes().is_empty() and _panel.export_edits() == ordinary,
        "undo insertion independently")
    _panel.undo()
    _check(_panel.export_edits().is_empty() and not _panel.can_undo(), "undo original timing")
    _panel.redo()
    _panel.redo()
    _check(not _panel.dirty(), "redo across save point")
    _panel.redo()
    _check(_panel.dirty() and _panel.export_edits() == batch and _panel.export_strokes() == [stroke],
        "one common redo sequence for timing, insert and sculpt")


func _references() -> void:
    # Library deletes and sculpt edits use distinct undo scopes.
    _vault.get_node("Tab0").pressed.emit()
    _panel.setup(_app)
    var id := "scene-1"
    _vault.model.selected = id
    _check(_panel.apply_sculpt([FIRST]), "create a sculpt history entry before the stroke")
    _check(not _panel.references_scene(id) and not _panel.references_scene("") and _vault.can_remove(id),
        "a sculpt history key never becomes a scene reference")
    var track: Dictionary = _app.data.arrangement.tracks[0]
    var stroke := _vault.model.stroke(track, 16.0, 20.0, [], false)
    _check(_panel.insert_stroke(stroke) and _panel.references_scene(id), "visible stroke holds the scene")
    _check(not _vault.can_remove(id) and not _vault.remove_selected() and not _vault.dirty(),
        "vault cannot delete a referenced scene")
    _panel.undo()
    _check(_panel.export_strokes().is_empty() and _panel.references_scene(id) and not _vault.remove_selected(),
        "a pending redo still needs the scene")
    _panel.redo()
    _check(_panel.export_strokes() == [stroke] and _panel.references_scene(id) and not _vault.can_remove(id),
        "restoring the stroke keeps its scene protected")
    _panel.undo()
    _check(_panel.apply_sculpt([SECOND]) and not _panel.can_redo(), "a new sculpt discards the stroke redo")
    _check(not _panel.references_scene(id) and _vault.can_remove(id) and _vault.remove_selected(),
        "discarded branch releases the last scene reference")
    _vault.undo()
    _check(not _vault.model.scene(id).is_empty() and not _vault.dirty(), "undo vault deletion")
    _check(_panel.insert_stroke(stroke), "new stroke references restored scene")
    _vault.redo()
    _check(_vault.can_redo() and not _vault.model.scene(id).is_empty(),
        "redoing a vault deletion cannot leave an orphaned stroke")
    _panel.undo()
    _check(_panel.apply_sculpt([FIRST.merged({"start": 5.0}, true)]), "replace pending stroke with timing")
    _vault.redo()
    _check(_vault.model.scene(id).is_empty(), "retry deletion after releasing the reference")
    _vault.undo()


func _existing_edges() -> void:
    var data := SCORE.duplicate(true)
    var track: Dictionary = data.arrangement.tracks[0]
    track.kind = "video"
    var source: Dictionary = track.clips[0]
    source.fade_in = 0.3
    source.fade_out = 0.8
    source.curve = "exp"
    _app.data = data
    _panel.setup(_app)
    _select(0, 0)
    _check(_panel.selection().fade_in == 0.3 and _panel.selection().curve == "exp", "read existing fades")
    _check(_panel.set_rate(1.5) and not _panel.export_edits()[0].has("fade_in"),
        "timing-only changes omit unedited fades")
    _panel.undo()
    var first := FIRST.merged({"start": 8.0, "fade_out": 0.0}, true)
    var tail := {"track": "a", "clip": "tail", "start": 11.0, "duration": 2.0, "rate": 1.0}
    _check(not _panel.apply_sculpt([first]) and not _panel.dirty(), "video conflict rejects whole batch")
    _check(_panel.apply_sculpt([first, tail]), "moving both video clips validates final positions")
    _check(_panel.export_edits().has(first) and _panel.export_edits().has(tail), "sparse export preserves explicit zero")
    _panel.undo()
    _check(not _panel.dirty() and _panel.selected_clips()[0].fade_out == 0.8, "restore source after video batch")
    _app.data = SCORE.duplicate(true)
    _panel.setup(_app)


func _run() -> void:
    _setup()
    await process_frame
    _batch(false, "exp")
    _batch(true, "linear")
    _invalid()
    _mixed()
    _references()
    _existing_edges()
    await process_frame
    _check(_app.data == SCORE and not _vault.dirty(), "neither timeline nor vault source is mutated")
    _app.free()
    print("STUDIO_SCULPT checks=", _checks, " failures=", _failures)
    quit(1 if _failures else 0)
