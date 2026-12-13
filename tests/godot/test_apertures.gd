extends SceneTree
## Validate the actual launch poses and instance channels without a rendering device.
const Basin := preload("res://water/basin.gd")
const Bindings := preload("res://rig/waterline.gd")
const Assets := preload("res://assets.gd")
var _failures := 0


func _check(ok: bool, message: String) -> void:
    if not ok:
        _failures += 1
        push_error(message)


func _initialize() -> void:
    var models := {
        "duck": {"equipment_id":"jet_duckbill", "floor":0.0, "anchor":[0,0,0], "slot":true,
            "lamps":[], "outlet":[0,2.261,0], "pivot":[0,1.1,0], "radius":1.161},
        "film": {"equipment_id":"jet_film", "floor":0.04, "anchor":[0,0,0], "slot":true,
            "lamps":[], "outlet":[0,3.161,0], "pivot":[0,2,0], "radius":1.161},
    }
    var rows := [
        {"role":"fan", "device_library_id":"duck", "direction_index":1},
        {"role":"film", "device_library_id":"film", "direction_index":0},
        {"role":"waterscreen", "device_library_id":"duck"},
        {"role":"fan", "device_library_id":"generic"},
        {"role":"jet", "device_library_id":"duck"},
        {"role":"jet", "family":"two_axis_jet"},
    ]
    var fixtures := []
    for row: Dictionary in rows:
        row.position = [4, 6, 8]
        row.rotation_deg = [18, 30, -42]
        row.nozzle_radius_m = 0.008
        fixtures.append(Bindings._bind(row, models, {}, true))
        _check(row.position == [4, 6, 8] and not row.has("model_position"), "immutable input")
    var up := Basis.from_euler(Vector3(18, 30, -42) * (PI / 180.0)).y
    var anchor := Vector3(4, 6, 8)
    var basin := Basin.new()
    basin._orientation = Image.create_empty(2, 1, false, Image.FORMAT_RGBAH)
    basin._streams = ShaderMaterial.new()
    basin._add_batch(fixtures, PackedInt32Array([0,1,2,3,4,5]), true, false)
    # Near detail retains the same CPU transform and channels as both GPU batches.
    var detail: Basin.Detail = basin.get_node("NearSpray")
    var batch: Array = detail._cells[Vector3i.ZERO]
    var expected := [11,11,11,1,0,0]
    for i in rows.size():
        var pose: Transform3D = batch[i][0]
        var channels: Color = batch[i][1]
        _check(channels.r == i and channels.g == rows[i].get("direction_index", -1), "fixture/motor identity")
        _check(channels.b == expected[i], "slot encoding %d" % i)
        _check(is_equal_approx(pose.basis.x.length(), 0.008), "project radius unchanged")
        if i < 3:
            var pivot := anchor + up * (2.0 if i == 1 else 1.1)
            var lip := pivot + up * 1.161
            _check(Assets.vec(fixtures[i].position).is_equal_approx(lip), "slot center %d" % i)
            _check(pose.origin.is_equal_approx(pivot if i < 2 else lip), "rotated pivot or static lip")
            if i < 2:
                _check(is_equal_approx(pose.basis.z.length(), 2.161), "rotating lever")
        elif i == 3:
            _check(pose.origin.is_equal_approx(anchor + Vector3.UP * 0.14), "legacy fan drop")
        elif i == 4:
            _check(pose.origin.is_equal_approx(anchor + up * 2.261 - Vector3.UP * 0.12), "non-fan slot")
    basin.free()
    print("APERTURES failures=", _failures)
    quit(0 if _failures == 0 else 1)
