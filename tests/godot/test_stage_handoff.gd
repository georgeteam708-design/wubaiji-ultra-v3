extends SceneTree
## Headless. Optional -- --mute --balanced --stage <tests/fixtures/stage/bay_stage.dmxt snapshot>.
## Capture the actual stage send in memory. No inbox file or workbench process is created.
var errors := 0
var checks := 0


class Recorder extends "res://studio.gd":
    var bundle := {}

    func send_cues(changes: Dictionary) -> bool:
        bundle = changes.duplicate(true)
        bundle.revision = app.data.revision
        return false


class SilentMusic extends "res://ambient.gd":
    func setup(folder: String, prefs: ConfigFile, track: Soundtrack, provided: bool, _mute: bool) -> void:
        super.setup(folder, prefs, track, provided, true)


class Host extends "res://stage.gd":
    func _read_stage() -> bool:
        if OS.get_cmdline_user_args().has("--stage"):
            return super._read_stage()
        var items := []
        for i in 2:
            items.append({"id": "jet%d" % i, "name": "喷口", "role": "jet", "family": "generic",
                "position": [i, 0.0, 0.0], "rotation_deg": [0, 0, 0], "max_height_m": 6.0,
                "nozzle_radius_m": 0.072, "nozzle_radius_authored": true})
        duration = 10.0
        bank.resize(8)
        data = {"name": "交接校验", "revision": "offline", "duration": duration, "start_s": 0.0,
            "fps": 1, "frame_count": 1, "fixtures": items, "models": [], "worlds": [], "world": "",
            "water_y": 0.0, "markers": [], "loop": null, "devices": [], "fills": [], "visuals": [],
            "arrangement": {"tracks": [{"id": "main", "name": "喷泉", "kind": "dmx",
                "clips": [{"id": "old", "name": "原有片段", "start": 0.0, "duration": 3.0, "rate": 1.0}]}]}}
        return true


func _initialize() -> void:
    _run.call_deferred()


func _expect(condition: bool, label: String) -> void:
    checks += 1
    if not condition:
        errors += 1
        push_error(label)


func _run() -> void:
    var args := OS.get_cmdline_user_args()
    if args.has("--return-id") or DisplayServer.get_name() != "headless" or AudioServer.get_driver_name() != "Dummy":
        push_error("Requires a detached headless rehearsal with no return ticket")
        quit(2)
        return
    root.size = Vector2i(1600, 900)
    var host := Host.new()
    host.music.free()
    host.music = SilentMusic.new()
    root.add_child(host)
    await process_frame
    if not host._ready_for_input or host.data.fixtures.size() < 2 or not host.data.has("arrangement"):
        push_error("Generate a stage with tests/fixtures/stage/bay_stage.dmxt")
        quit(2)
        return
    if host.playing:
        host.toggle_play()
    var score = host.score
    var plan = host.plan
    var rows: Array = host.probe.index.rows
    var ids := [rows[1].source.id, rows[0].source.id]
    host.toggle_plan()
    plan._pick(PackedInt32Array([1, 0]), false, false)
    _expect(plan.plan.move(Vector2(0.5, -0.25)), "Move the two visible devices")
    _expect(host._layout_edits().size() == 2, "Two layout rows")
    _expect(plan.plan.history(false) and host._layout_edits().is_empty(), "Undo clears the layout draft")
    _expect(plan.plan.history(true), "Redo layout")
    plan.close()
    _expect(score.vault._target_ids() == ids, "Plan close retains selection order")
    score.open(true)
    _expect(score.vault._target_ids() == ids, "Opening the score must not narrow a plan selection")
    var track: Dictionary = host.data.arrangement.tracks[0]
    var stroke: Dictionary = score.vault.make_stroke(track, 1.0, 2.0, true)
    _expect(stroke.payload.fixture_ids == ids, "Brush targets must match plan order")
    _expect(score.arranger.insert_stroke(stroke), "Insert a freehand clip")
    _expect(score._buttons.Faster.disabled, "New strokes have no rate control")
    score.arranger.undo()
    _expect(not score.dirty() and host._edit_pending(), "Undoing paint retains layout edits")
    score.arranger.redo()
    _expect(score.arranger.export_strokes() == [stroke], "Redo preserves the brush stroke")
    var effect: String = score.vault.model.save({"name":"潮", "fixture_ids":ids, "channel_values":{"pump":0}})
    score.vault.model.selected = effect
    score.vault.set_brush(true)
    var drop: Dictionary = score.vault.make_stroke(track, 2.0, 3.0)
    _expect(score.arranger.insert_stroke(drop), "Drop a newly captured scene")
    score.arranger._select(Vector2i(0, 0), false)
    _expect(score.arranger.set_rate(1.5), "Retime an original clip")
    _expect(host.cues._model.add(1.125), "Insert a marker")
    var props = host.probe.panel.properties
    props.present(rows[0])
    props.height.text = "0"
    _expect(props._commit(), "Keep explicit height zero")
    var recorder := Recorder.new()
    host.add_child(recorder)
    recorder.setup(host, "", true)
    var studio := host.studio
    host.studio = recorder
    host.commit_cues()
    host.studio = studio
    _expect(host.cues.dirty() and host._layout_edits().size() == 2, "Failed transfer preserves marker and layout")
    _expect(score.vault.dirty() and score.arranger.dirty() and props.dirty(), "Failed transfer preserves every editor")
    var bundle: Dictionary = recorder.bundle
    _expect(bundle.has_all(["edits", "vault", "strokes", "markers", "loop", "layout_edits", "fixture_edits"]), "Complete draft")
    _expect(bundle.fixture_edits == [{"id":ids[1], "height_m":0.0}], "Height zero must not author the radius")
    _expect(bundle.strokes.size() == 2 and bundle.edits.size() == 1, "Existing and new clips stay separate")
    if args.has("--emit-test-bundle") and ids == ["ws-nozzle-02", "ws-nozzle-01"]:
        print("TEST_BUNDLE ", JSON.stringify(bundle, "", true, true))
    print("STAGE_HANDOFF checks=", checks, " errors=", errors)
    host._ready_for_input = false
    host.free()
    quit(1 if errors else 0)
