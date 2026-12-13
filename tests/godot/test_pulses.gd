extends SceneTree
## godot --headless --path game --script <absolute path to this file>
const Pulses := preload("res://water/pulses.gd")
const CLEAR := Color(0, 0, 0, 0)
var _checks := 0
var _failures := 0
var _pulses := Pulses.new()


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, message: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(message)


func _material() -> ShaderMaterial:
    var shader := Shader.new()
    shader.code = "shader_type spatial; uniform sampler2D burst_events; uniform bool has_burst_events;"
    var material := ShaderMaterial.new()
    material.shader = shader
    return material


func _pixel(slot: int, row: int, value: Color) -> void:
    var pixel := _pulses._image.get_pixel(slot, row)
    _check(pixel.is_equal_approx(value), "slot %d row %d: %s expected %s" % [slot, row, pixel, value])


func _run() -> void:
    var material := _material()
    var fixtures := [
        {"role":"jet"}, {"role":"airburst"}, {"role":"airburst", "active":false},
        {"role":"airburst", "shot_seconds":0.19}, {"role":"airburst", "shot":0.08}
    ]
    var bank := PackedByteArray()
    for frame in 50:
        bank.append_array(PackedByteArray([
            255, 0, 0, 0,
            (127 + frame) if frame < 30 else 0, 255, 255, 255,
            90, 0, 0, 0,
            1 + frame if frame % 2 == 1 else 0, 155, 0, 0,
            255 if frame == 41 else 0, 255, 0, 0
        ]))
    var original := bank.duplicate()
    _pulses.setup(material, fixtures, bank, 10.0)
    _check(material.get_shader_parameter("has_burst_events") == true, "events available")
    var texture: ImageTexture = material.get_shader_parameter("burst_events")
    _check(texture != null and texture.get_size() == Vector2(5,8), "absolute fixture columns")
    _check(_pulses._image.get_format() == Image.FORMAT_RGBAF, "full-precision event texture")
    _pixel(1, 0, Color(0, 127.0 / 255.0, 0.12, 0))
    _pixel(3, 0, CLEAR)
    _pulses.sample(3.0)
    _pixel(1, 0, Color(0, 127.0 / 255.0, 0.12, 0))
    _pixel(1, 1, CLEAR)
    _pixel(0, 0, CLEAR)
    _pixel(2, 0, CLEAR)
    _pixel(4, 0, CLEAR)
    for row in 8:
        var frame := 29 - 2 * row
        _pixel(3, row, Color(frame / 10.0, (frame + 1) / 255.0, 0.19, 0))
    _pulses.sample(4.7)
    _pixel(4, 0, Color(4.1, 1, 0.08, 0))
    _pulses.sample(4.099)
    _pixel(4, 0, CLEAR)
    _pulses.sample(0.299)
    _pixel(3, 0, Color(0.1, 2.0 / 255.0, 0.19, 0))
    for row in range(1, 8):
        _pixel(3, row, CLEAR)
    _pulses.sample(0.3)
    _pixel(3, 0, Color(0.3, 4.0 / 255.0, 0.19, 0))
    _pulses.sample(0.3)
    _pulses.sample(0.49)
    _pulses.sample(NAN)
    _check(_pulses._begin == 3 and _pulses._end == 5, "cached across duplicate and quiet frames")
    _check(texture == material.get_shader_parameter("burst_events"), "texture allocated only once")
    _pulses.sample(-1.0)
    _pixel(1, 0, CLEAR)
    _pulses.sample(0.0)
    _pixel(1, 0, Color(0, 127.0 / 255.0, 0.12, 0))
    _check(bank == original, "event sampling never mutates the recording")
    _boundary(material)
    _timed_edges()
    _caps()
    var args := OS.get_cmdline_user_args()
    if args.size() == 2 and args[1].is_valid_int():
        _programme(args[0], args[1].to_int())
    print("PULSES checks=", _checks, " failures=", _failures)
    quit(0 if _failures == 0 else 1)


func _timed_edges() -> void:
    var fixtures := [
        {"role":"airburst", "shot_seconds":0.12, "refill_seconds":0.30},
        {"role":"airburst", "shot":0.20, "refill":0.0},
        {"role":"airburst"}
    ]
    var bank := PackedByteArray()
    for frame in 100:
        var ramp := 0
        if frame < 4:
            ramp = [1, 3, 5, 9][frame]
        elif frame < 10 or (frame >= 15 and frame < 50):
            ramp = 255
        elif frame in [53, 75, 95]:
            ramp = frame
        var tap := 127 if frame in [0, 10, 20] else 0
        bank.append_array(PackedByteArray([ramp, 9, 4, 7, tap, 0, 0, 0, tap, 0, 0, 0]))
    var original := bank.duplicate()
    _pulses.setup(_material(), fixtures, bank, 100.0)
    _pulses.sample(0.49)
    # The ramp commits its first sample. A rejected edge cannot fire later
    # just because its high level survives beyond the ready time.
    _pixel(0, 0, Color(0, 1.0 / 255.0, 0.12, 0))
    _pixel(0, 1, CLEAR)
    _pixel(1, 0, Color(0.20, 127.0 / 255.0, 0.20, 0))
    _pixel(1, 1, Color(0, 127.0 / 255.0, 0.20, 0))
    _pixel(2, 1, Color(0.10, 127.0 / 255.0, 0.12, 0))
    _pulses.sample(0.95)
    _pixel(0, 0, Color(0.95, 95.0 / 255.0, 0.12, 0))
    _pixel(0, 1, Color(0.53, 53.0 / 255.0, 0.12, 0))
    _pulses.sample(0.20)
    _pixel(0, 1, CLEAR)
    _check(bank == original, "cooldown never rewrites water or lamp bytes")


func _caps() -> void:
    if not FileAccess.file_exists("res://content/equipment/live/airburst_cap.glb"):
        return
    var cap := preload("res://rig/cap.gd").new()
    cap.setup([
        {"position":[0,0,0], "equipment_id":"jet_air_rig", "shot_seconds":0.20, "refill_seconds":0.40},
        {"position":[2,0,0], "equipment_id":"jet_air_rig", "shot_seconds":0.10, "refill_seconds":0.0}
    ], "res://content")
    var low := PackedByteArray([0,0,0,0, 0,0,0,0])
    var high := PackedByteArray([1,0,0,0, 1,0,0,0])
    cap.sample(0.0, low)
    cap.sample(0.1, high)
    _check(is_equal_approx(cap._phase[0], 0.5), "first lid uses authored opening")
    _check(is_equal_approx(cap._phase[1], 1.0), "other lid opens faster")
    cap.sample(0.2, high)
    cap.sample(0.4, low)
    _check(is_equal_approx(cap._phase[0], 0.5), "first lid uses its own refill")
    _check(cap._phase[1] == 0.0, "zero refill closes without division by zero")
    cap.free()


func _boundary(previous: ShaderMaterial) -> void:
    var material := _material()
    var fixtures := []
    fixtures.resize(8192)
    fixtures.fill({"role":"jet"})
    fixtures[-1] = {"role":"airburst", "shot_seconds":0.0}
    var bank := PackedByteArray()
    bank.resize(2 * 8192 * 4)
    bank[-4] = 1
    _pulses.setup(material, fixtures, bank, 30.0)
    _check(previous.get_shader_parameter("has_burst_events") == false, "old material detached")
    _pixel(8191, 0, CLEAR)
    _pulses.sample(1.0 / 30.0)
    _pixel(8191, 0, Color(1.0 / 30.0, 1.0 / 255.0, 0.12, 0))
    _pulses.setup(null, [], PackedByteArray(), 0.0)
    _check(material.get_shader_parameter("has_burst_events") == false, "null material resets")
    for args in [[[], [], 30.0], [[{"role":"airburst"}], [0,255,255,255], 10.0],
            [[{"role":"airburst"}], [255], 1.0], [[{"role":"airburst"}], [255,0,0,0], 0.0]]:
        _pulses.setup(material, args[0], PackedByteArray(args[1]), args[2])
        _pulses.sample(1.0)
        _check(material.get_shader_parameter("has_burst_events") == false and not _pulses._texture,
            "empty or malformed bank disabled")


## Optional playback check: append -- <stage.json> <independent rising-edge count>.
func _programme(path: String, expected: int) -> void:
    var stage: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(path))
    var bank := Marshalls.base64_to_raw(stage.samples)
    var fps := float(stage.fps)
    var material := _material()
    var before := Time.get_ticks_usec()
    _pulses.setup(material, stage.fixtures, bank, fps)
    var after := Time.get_ticks_usec()
    var total := 0
    for events in _pulses._frames:
        total += events.size()
    _check(total == expected, "full programme edge count")
    for frame in int(stage.frame_count):
        _pulses.sample(frame / fps)
    var end := Time.get_ticks_usec()
    for i in _pulses._slots.size():
        var slot := _pulses._slots[i]
        var frames := _pulses._frames[i]
        for row in mini(frames.size(), Pulses.HISTORY):
            var frame := frames[-1 - row]
            var value := bank[(frame * stage.fixtures.size() + slot) * 4]
            _pixel(slot, row, Color(frame / fps, value / 255.0, _pulses._shots[i], 0.0))
    print("recorded slots=", _pulses._slots.size(), " edges=", total,
        " setup_ms=", (after - before) * 0.001, " sample_us=", (end - after) / stage.frame_count)
