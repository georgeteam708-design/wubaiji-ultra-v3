extends SceneTree
## godot --headless --path game --script <absolute path to this file>
## Read the same ring-buffer pixels consumed by the stream and lamp shaders.
const Basin := preload("res://water/basin.gd")
const START := 120 * Basin.LAUNCH_HZ
const TOLERANCE := 0.125  # One half-float ULP in [0.5, 1), scaled by 255.
var _checks := 0
var _failures := 0
var _pool := Basin.new()


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, message: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(message)


func _heading(motor: int, tick: int) -> Vector3:
    var row := posmod(tick, _pool._orientation.get_height())
    var pixel := _pool._orientation.get_pixel(motor, row)
    return Vector3(pixel.r, pixel.g, pixel.b) * 255.0 - Vector3.ONE * 128.0


func _jet(tick: int) -> Color:
    return _pool._emission.get_pixel(1, posmod(tick, _pool._emission.get_height()))


func _sample(tick: int, power: int, axes: PackedByteArray) -> void:
    var packet := PackedByteArray([97, 16, 48, 205, power, 17, 33, 201])
    var original := packet.duplicate()
    var commands := axes.duplicate()
    _pool.animate(float(tick) / Basin.LAUNCH_HZ, packet, axes)
    _check(packet == original and axes == commands, "preview leaves input intact at %d" % tick)
    var c := _jet(tick)
    _check(c.g8 == 17 and c.b8 == 33 and c.a8 == 201, "lamp bytes untouched at %d" % tick)
    var row := posmod(tick, _pool._emission.get_height())
    _check(_pool._emission.get_pixel(0, row).r8 == 97, "unrelated fan stays at recorded power")


func _seek(tick: int, power: int, axes: PackedByteArray, aim: Vector3) -> void:
    _sample(tick, power, axes)
    var clean := true
    for i in _pool._orientation.get_height():
        if _jet(i).r8 != power or _heading(0, i).distance_to(aim) >= TOLERANCE:
            clean = false
            break
    _check(clean, "seek replaces every old heading and pressure row at %d" % tick)


func _run() -> void:
    root.add_child(_pool)
    # Fixture order differs from direction order. The fan is not a steerable
    # water jet, but its recorded axis still occupies a column for other users.
    _pool.setup("tide", [
        {"position":[2,0,0], "role":"fan", "direction_index":1},
        {"position":[0,0,0], "role":"jet", "direction_index":0, "max_height_m":20.0}
    ], 0.0, false)
    _check(_pool._orientation.get_format() == Image.FORMAT_RGBAH, "half-float heading history")
    _check(_pool._emission.get_format() == Image.FORMAT_RGBA8, "pressure and RGB remain byte exact")
    var up := PackedByteArray([128,255,128, 128,128,128])
    var turn := PackedByteArray([131,255,128, 188,208,68])
    _seek(START, 255, up, Vector3.UP * 127.0)
    _sample(START+1, 180, turn)
    # The 30 Hz motor response to a +3 command is about 0.405 in the first
    # launch. Reading RGB8 instead would quantize it all the way back to zero.
    var first := _heading(0, START+1).x
    _check(absf(first - 0.405) < 0.065, "first response retains sub-byte displacement")
    _check(_jet(START+1).r8 == 227, "decay applies only to moving pump")
    _check(_heading(1, START+1).distance_to(Vector3(60,80,-60)) < 0.2,
        "non-moving column retains raw axes")
    _check(_heading(1, START).length() < 0.1, "neutral fallback stays below shader threshold")
    _sample(START+3, 180, turn)
    var second := _heading(0, START+2).x
    _check(first < second and second < _heading(0, START+3).x, "missed ticks substep in order")
    _check(_heading(0, START+1).x == first, "previous launches retain original direction")
    var side := PackedByteArray([255,128,128, 128,128,128])
    _sample(START+4, 0, side)
    _check(_jet(START+4).r8 == 0, "closed valve stops this launch immediately")
    _check(_heading(0, START+4).distance_to(Vector3.RIGHT * 127.0) < TOLERANCE,
        "closed valve has no stale slew")
    _sample(START+5, 127, up)
    _check(_jet(START+5).r8 == 127 and _heading(0, START+5).distance_to(Vector3.UP * 127.0) < TOLERANCE,
        "reopening restores raw pressure and heading immediately")
    _seek(START + 6 * Basin.LAUNCH_HZ, 46, side, Vector3.RIGHT * 127.0)
    _seek(START - 1, 201, up, Vector3.UP * 127.0)
    var rows := _pool._orientation.get_height()
    var wrap := (ceili(float(START) / rows) + 1) * rows
    _seek(wrap - 1, 255, up, Vector3.UP * 127.0)
    _sample(wrap, 180, turn)
    _sample(wrap, 180, turn)
    _check(_heading(0, 0).x == first and absf(_heading(0, rows - 1).x) < 0.01,
        "wrap and duplicate frames advance the motor exactly once")
    _pool.setup("tide", [{"position":[0,0,0], "role":"fan"}], 0.0, false)
    _pool.animate(0.0, PackedByteArray([123,45,67,89]))
    _check(not _pool._orientation and _pool._emission.get_pixel(0,0).r8 == 123,
        "a motor-free rig needs no axis texture")
    _pool.free()
    print("SLEW first=", first, " second=", second, " checks=", _checks, " failures=", _failures)
    quit(0 if _failures == 0 else 1)
