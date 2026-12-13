extends SceneTree
## --headless --path game --script <this file> [-- <stage.json>]
## Inspect the exact half-float history shared by both rendering passes.
const Basin := preload("res://water/basin.gd")
const Motion := preload("res://water/rig_motion.gd")
var pool := Basin.new()
var checks := 0
var failures := 0


func _initialize() -> void:
    _run.call_deferred()


func _check(value: bool, label: String) -> void:
    checks += 1
    if not value:
        failures += 1
        if failures <= 8:
            push_error(label)


func _read(motor: int, tick: int) -> Color:
    return pool._orientation.get_pixel(motor, posmod(tick, pool._orientation.get_height()))


func _history() -> void:
    var fixtures := [
        {"role":"fan", "position":[0,2,0], "direction_index":2, "roll_index":1},
        {"role":"jet", "position":[1,2,0], "direction_index":1},
        {"role":"fan", "position":[2,2,0], "direction_index":0, "roll_index":0}
    ]
    var turns := PackedByteArray([0,255, 64,0, 128,1, 192,2])
    var axes := PackedByteArray()
    for i in 4:
        axes.append_array(PackedByteArray([128,255,128, 128,255,128, 128+i,255,128]))
    var command := PackedByteArray([220,11,22,33, 100,44,55,66, 0,77,88,99])
    var data := {"fixtures":fixtures, "fps":30, "frame_count":4, "direction_count":3,
        "roll_count":2, "rolls":Marshalls.raw_to_base64(turns)}
    var period := 4.0 / 30.0
    _check(not pool.bind_rolls(data, axes.slice(0,9), period), "missing direction rows")
    data.roll_count = 1
    _check(not pool.bind_rolls(data, axes, period), "mismatched turn stream")
    data.roll_count = 2
    fixtures[0].roll_index = 0
    _check(not pool.bind_rolls(data, axes, period), "duplicate turn index")
    fixtures[0].roll_index = 1
    _check(pool.bind_rolls(data, axes, period), "complete sparse record")
    pool.setup("tide", fixtures, 0.0, false)
    pool.animate(0.0, command, axes.slice(0,9))
    pool.animate(3.0 / 30.0, command, axes.slice(27,36))
    for i in 4:
        _check(_read(0,i).a == turns[2*i] / 256.0, "dry roll %d" % i)
        _check(_read(1,i).a == 1.0, "dual-axis sentinel %d" % i)
        _check(_read(2,i).a == turns[2*i+1] / 256.0, "roll wrap %d" % i)
        _check(_read(2,i).r8 == 128+i, "direction and roll at the same launch %d" % i)
        _check(pool._emission.get_pixel(0,i) == Color8(220,11,22,33), "flow and lamps %d" % i)
    pool.animate(period, command, axes.slice(0,9))
    _check(_read(0,4).a == 0.0 and _read(2,4).a == 255.0 / 256.0, "programme wrap")
    pool.animate(1.0 / 30.0, command, axes.slice(9,18))
    _check(_read(0,3).a == 0.25 and _read(2,-1).a == 0.0, "seek refills both slot histories")
    pool.begin_park()
    pool.advance_park(0.1, true)
    pool.setup("tide", fixtures, 0.0, false)
    pool.animate(1.0 / 30.0, command, axes.slice(9,18))
    _check(_read(0,1).a == 0.25, "park rebuild retains roll")
    _check(pool.bind_rolls({}, axes, period), "old stage loads")
    pool.setup("tide", fixtures.duplicate(true), 0.0, false)
    pool.animate(0.0, command, axes.slice(0,9))
    _check(_read(0,0).a == 1.0 and _read(2,0).a == 1.0, "old stage keeps legacy orientation")
    data.fps = 120
    _check(pool.bind_rolls(data, axes, period / 4.0), "subtick record")
    pool.setup("tide", fixtures, 0.0, false)
    pool.animate(0.0, command, axes.slice(0,9))
    pool.animate(1.0 / 120.0, command, axes.slice(0,9))
    _check(_read(0,0).a == 0.25, "roll-only change accepted inside a launch tick")


func _body() -> void:
    var motion := Motion.new()
    var model := {"nodes":[
        {"node_id":2, "control_semantic":"motor_y_rad", "pivot_bind":[0,1.1,0]},
        {"node_id":5, "control_semantic":"device_z_rad", "pivot_bind":[0,1.5285,0]},
        {"node_id":11, "kind":"follow"}], "lamps":[],
        "frame_follow":[{"node_id":11, "driver_node_id":2, "target_pivot_bind":[1,1,1]}]}
    motion._bind("jet_duckbill", model)
    var joints: PackedVector4Array = motion.materials.jet_duckbill.get_shader_parameter("linkage")
    _check(joints[5].is_equal_approx(Vector4(0,1.1,0,4)), "slot rotates about the outlet axis")
    _check(joints[11].w == 2.0 and joints[2].w == 2.0, "lamp and inner yoke ignore slot turn")


func _programme(path: String) -> void:
    var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(path))
    var axes := Marshalls.base64_to_raw(data.directions)
    var turns := Marshalls.base64_to_raw(data.get("rolls",""))
    var bank := Marshalls.base64_to_raw(data.samples)
    var width := int(data.direction_count) * 3
    var count := int(data.get("roll_count",0))
    var size: int = data.fixtures.size() * 4
    _check(pool.bind_rolls(data, axes, data.duration), "project binding")
    var fans := []
    for fixture: Dictionary in data.fixtures:
        if fixture.has("roll_index"):
            fans.append(fixture)
    _check(fans.size() == count, "only registered fans")
    pool.setup("tide", data.fixtures, 0.0, false)
    var frames := int(data.frame_count)
    var stride := maxi(1,frames / 60)
    for frame in range(0, frames, stride):
        var seconds := (frame + 0.01) / float(data.fps)
        pool.animate(seconds, bank.slice(frame*size,(frame+1)*size), axes.slice(frame*width,(frame+1)*width))
        var tick := floori(seconds * Basin.LAUNCH_HZ + 0.0001)
        for fan: Dictionary in fans:
            var motor := int(fan.direction_index)
            var pose := _read(motor, tick)
            var expected := frame*width + motor*3
            _check(pose.r8 == axes[expected] and pose.g8 == axes[expected+1] and pose.b8 == axes[expected+2],
                "recorded axis at %d" % frame)
            _check(pose.a == turns[frame*count + int(fan.roll_index)] / 256.0, "recorded turn at %d" % frame)
    print("programme frames=", frames, " rolls=", count, " bytes=", turns.size())


func _run() -> void:
    root.add_child(pool)
    _history()
    _body()
    var args := OS.get_cmdline_user_args()
    if args.size() > 0:
        _programme(args[0])
    pool.free()
    print("ROLL checks=", checks, " failures=", failures)
    quit(0 if failures == 0 else 1)
