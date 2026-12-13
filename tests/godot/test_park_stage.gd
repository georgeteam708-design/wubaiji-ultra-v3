extends SceneTree
## godot --headless --path game --script <absolute path to this file>
## A real stage, render history and soundtrack clock. No files, audio or window.

class Stage:
    extends "res://stage.gd"

    func _ready() -> void:
        set_process(false)
        add_child(camera)
        camera.position = Vector3(0, 4, 8)
        camera.make_current()
        add_child(basin)
        add_child(track)
        add_child(lamps)
        duration = 2.0
        var fixtures := [
            {"equipment_id":"jet_oase", "role":"jet", "position":[0,1,0], "direction_index":0},
            {"equipment_id":"jet_air_rig", "role":"airburst", "position":[2,1,0]}
        ]
        bank = PackedByteArray([180,180,120,40, 255,90,95,10, 192,20,0,160, 0,0,0,0])
        directions = PackedByteArray([128,255,128, 255,128,128])
        data = {"fixtures":fixtures, "frame_count":2, "fps":1.0, "direction_count":1,
            "devices":[{"position":[1,2,3], "lamp_index":0}], "lamp_count":1,
            "lamps":Marshalls.raw_to_base64(PackedByteArray([110,220,30, 21,70,99]))}
        lamps.setup(data)
        track.setup({},true)
        rebind()

    func rebind(mirror := false) -> void:
        basin.setup("tide", data.fixtures, 0.0, mirror)
        # A single hinge in bind space, without an installed GLB catalogue.
        var cap := basin._cap
        cap._slots = PackedInt32Array([4])
        cap._phase = PackedFloat32Array([0])
        cap._held = PackedFloat32Array([-1])
        cap._wet = PackedByteArray([0])
        cap._until = PackedFloat64Array([0])
        cap._rest.append(Transform3D.IDENTITY)
        cap._throats.append(Transform3D.IDENTITY)
        cap.multimesh = cap._batch(BoxMesh.new(), AABB(), 1)
        cap._jets = cap._batch(BoxMesh.new(), AABB(), 1)
        _pulses.setup(basin._streams, data.fixtures, bank, data.fps)
        _draw_frame()

var checks := 0
var failures := 0


func _check(value: bool, label: String) -> void:
    checks += 1
    if not value:
        failures += 1
        push_error(label)


func _initialize() -> void:
    _run.call_deferred()


func _run() -> void:
    var existing := Node.get_orphan_node_ids()
    var host := Stage.new()
    var allocated := Node.get_orphan_node_ids().filter(func(id): return id not in existing)
    root.add_child(host)
    _exercise(host)
    host.free()
    for id in allocated:
        if is_instance_id_valid(id):
            var item := instance_from_id(id) as Node
            if item and not item.get_parent():
                item.free()
    await process_frame
    print("PARK_STAGE checks=", checks, " failures=", failures)
    quit(0 if failures == 0 else 1)


func _exercise(host: Stage) -> void:
    var basin := host.basin
    var saved := host.bank.duplicate()
    var directions := host.directions.duplicate()
    var rgb := host.lamps.lamps._rgb.duplicate()
    _check(basin._cap._phase[0] == 1.0, "running shot starts with an open cap")
    host.set_parked(true)
    _check(host.parked and not host.playing and not host.track._active, "freeze playback and sound")
    _check(basin._joints._parked and basin._spots._park_image == basin.park.image, "bind lenses and joints")
    host._advance_park(0.9)
    _check(is_equal_approx(basin._cap._phase[0], 0.5), "cap moves from actual open position")
    _check(basin._streams.get_shader_parameter("park_visibility") == basin.park_gain, "water fades")
    _check(basin._lamps.get_shader_parameter("park_gain") == basin.park_gain, "fixed rings fade")
    _check(host._park_colors[1] < 220 and host._park_colors[1] > 0, "winch and standalone lamps fade")
    var captured := basin.park.image.get_data()
    host.rebind(true)
    _check(captured == basin.park.image.get_data() and basin._joints._parked, "rebuild preserves transition")
    _check(is_equal_approx(basin._cap._phase[0], 0.5), "cap rebound without opening flash")
    basin._mirror.render_target_update_mode = SubViewport.UPDATE_DISABLED
    host.set_parked(false)
    host._advance_park(0.9)
    _check(basin._mirror.render_target_update_mode == SubViewport.UPDATE_ONCE, "moving heads refresh the reflection")
    _check(not basin.park.active and host.playing and host.track._active, "wake restores play and sound")
    _check(not basin._joints._parked and not basin._spots._park_image, "live motor handoff")
    _check(basin._cap._phase[0] == 1.0, "original cap phase restored")
    host.playing = false
    host.set_parked(true)
    host._advance_park(0.8)
    host.seek_to(1.5)
    _check(host.clock == 1.5 and basin._last_time == 0.0, "scrub records position while visible")
    host._advance_park(3.0)
    _check(basin.park.closed and basin.park_gain == 0.0 and basin._last_time == 1.5, "seek at blackout")
    _check(basin._cap._phase[0] == 0.0 and basin._cap._wet[0] == 0, "cap sealed on dry target")
    _check(host._park_colors == PackedByteArray([0,0,0]), "lamp remains dark after seek")
    _check(host.lamps.lamps._last_rgb == rgb.slice(3), "new RGB ready without changing the source")
    host.set_parked(false)
    host._advance_park(3.1999)
    # 128/255 is stored as 0.501953125 in the RGBAH direction history.
    _check(absf(basin.park.image.get_pixel(0,0).g + PI/2) < 0.00005, "wake at newly selected heading")
    host._advance_park(0.001)
    _check(not host.playing and not host.track._active, "paused before shutdown stays paused")
    host.set_parked(true)
    host._advance_park(4.0)
    basin._mirror.render_target_update_mode = SubViewport.UPDATE_DISABLED
    host._advance_park(0.1)
    _check(basin._mirror.render_target_update_mode == SubViewport.UPDATE_DISABLED, "settled pose has no extra draw")
    host.seek_to(0.0)
    _check(basin._cap._phase[0] == 0.0 and basin._cap._wet[0] == 1, "closed seek neither flashes nor vents")
    host.toggle_play()
    host._advance_park(4.0)
    _check(host.playing and not host.parked and not basin.park.active, "play wakes the stage")
    _check(host.bank == saved and host.directions == directions and host.lamps.lamps._rgb == rgb,
        "all programme channels untouched")
