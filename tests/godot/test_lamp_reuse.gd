extends SceneTree
## godot --headless --path game --script <absolute path to this file>
## Synthetic light and lift channels exercise the catalogue-free fallback.
const Devices := preload("res://show_devices.gd")
const Probe := preload("res://probe/device_index.gd")
var _checks := 0
var _failures := 0
var _updates := 0
var _probe := Probe.new()
var _strip: ImageTexture


class TestStage extends Node:
    var lamps := Devices.new()
    var basin: Node
    var data: Dictionary


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, message: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(message)


func _sample(devices: Devices, frame: int, last: int, updates: int, y: float, blue: int) -> void:
    devices.sample(frame)
    var label := "sample %d -> frame %d: " % [frame, last]
    var lamps := devices.lamps
    _check(lamps._last == last, label + "probe timestamp")
    _check(lamps._strip == _strip, label + "same texture")
    _check(_updates == updates, label + "expected %d texture updates, got %d" % [updates, _updates])
    _check(_probe.read(1).color.b8 == blue, label + "second lamp colour")
    var target := Vector3(2, y, 3)
    _check(_probe.position(1).is_equal_approx(target), label + "independent lift channel")
    # The dummy renderer has no instance buffer. On a real device also verify
    # the rendered transform and texel, independent of the CPU probe.
    if RenderingServer.get_rendering_device():
        var pose := lamps.multimesh.get_instance_transform(1)
        _check(pose.origin.is_equal_approx(target), label + "instance position")
        _check(_strip.get_image().get_pixel(1, 0).b8 == blue, label + "uploaded texel")


func _run() -> void:
    var app := TestStage.new()
    app.add_child(app.lamps)
    # Change only the final byte of the second lamp. Lift slot 0 drives lamp 1.
    var rgb := PackedByteArray()
    for blue in [0, 0, 127, 127, 128, 127]:
        rgb.append_array(PackedByteArray([0, 0, 0, 0, 0, blue]))
    var travel := PackedByteArray([0, 255, 255, 85, 85, 0])
    app.data = {
        "fixtures": [], "water_y": 0.0, "lamp_count": 2, "lift_count": 1,
        "frame_count": travel.size(), "lamps": Marshalls.raw_to_base64(rgb),
        "lifts": Marshalls.raw_to_base64(travel),
        "devices": [
            {"family": "luminaire", "lamp_index": 0, "position": [0, 1, 0]},
            {"family": "lift_luminaire", "lamp_index": 1, "lift_index": 0,
                "position": [2, 8, 3], "lift_axis": [0, -1, 0], "lift_min_m": 1, "lift_max_m": 4},
        ],
    }
    app.lamps.setup(app.data)
    _probe.setup(app)
    _strip = app.lamps.lamps._strip
    _strip.changed.connect(func(): _updates += 1)
    _sample(app.lamps, 0, 0, 1, 7, 0)
    _sample(app.lamps, 0, 0, 1, 7, 0)
    _sample(app.lamps, 1, 1, 1, 4, 0)
    _sample(app.lamps, 2, 2, 2, 4, 127)
    _sample(app.lamps, 3, 3, 2, 6, 127)
    _sample(app.lamps, 4, 4, 3, 6, 128)
    _sample(app.lamps, 5, 5, 4, 7, 127)
    _sample(app.lamps, 2, 2, 4, 4, 127)
    _sample(app.lamps, -1, 2, 4, 4, 127)
    _sample(app.lamps, 6, 2, 4, 4, 127)
    _sample(app.lamps, 0, 0, 5, 7, 0)
    app.free()
    print("LAMP_REUSE updates=", _updates, " checks=", _checks, " failures=", _failures)
    quit(0 if _failures == 0 else 1)
