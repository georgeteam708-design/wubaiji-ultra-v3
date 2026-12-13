extends SceneTree
## godot --headless --path game --script <absolute path to this file>
## Uses real Camera3D and SpotLight3D nodes. No stage, media or hardware output.
const Spots := preload("res://rig/follow_spots.gd")
const Streams := preload("res://water/streams.gdshader")
const BASE := Vector3(-2.0, 1.0, -17.0)
const ANGLES := Vector3(14.0, 31.0, -17.0)
const RGB := Color8(73, 147, 226)
var _checks := 0
var _failures := 0
var _eye := Camera3D.new()


func _initialize() -> void:
    _run.call_deferred()


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(label)


func _active(rig: Spots) -> Array[SpotLight3D]:
    var result: Array[SpotLight3D] = []
    for child in rig.get_children():
        if child is SpotLight3D and child.visible:
            result.append(child)
    return result


func _pose(rig: Spots, pivots: PackedVector3Array, arm: float, axis: Vector3, rgb: Color) -> void:
    var lamps := _active(rig)
    _check(lamps.size() == 4, "exactly four live lenses")
    for k in lamps.size():
        var lamp := lamps[k]
        _check((-lamp.global_basis.z).is_equal_approx(axis), "light axis %d" % k)
        _check(lamp.global_position.is_equal_approx(pivots[k] + arm * axis), "independent pivot %d" % k)
        _check(lamp.light_color.is_equal_approx(rgb), "fixture RGB %d" % k)
        _check(is_equal_approx(lamp.light_energy, 5.4), "near-field energy %d" % k)


func _fixture(key: String, arm: float) -> void:
    var mount := Basis.from_euler(ANGLES * (PI / 180.0))
    var pivots := PackedVector3Array()
    var lenses := []
    for x in [-0.5, 0.5]:
        for z in [-0.7, 0.7]:
            var pivot := BASE + mount * Vector3(x, -0.5, z)
            var lens := pivot + mount.y * arm
            pivots.append(pivot)
            lenses.append([lens.x, lens.y, lens.z])
    # Fixture slot 1 is driven by motor 0. An unrelated first slot has no motor.
    var rows := [{}, {"equipment_id":key, "direction_index":0, "position":[BASE.x, BASE.y, BASE.z],
        "rotation_deg":[ANGLES.x, ANGLES.y, ANGLES.z], "lamp_positions":lenses}]
    var flow := Image.create_empty(2, 4, false, Image.FORMAT_RGBA8)
    flow.fill(Color8(255, 0, 0, 0))
    flow.set_pixel(1, 0, Color8(0, 73, 147, 226))
    flow.set_pixel(1, 1, Color8(255, 255, 0, 0))
    flow.set_pixel(1, 3, Color8(44, 73, 147, 226))
    var axes := Image.create_empty(1, 4, false, Image.FORMAT_RGB8)
    axes.fill(Color8(128, 128, 128))
    axes.set_pixel(0, 0, Color8(188, 208, 68))
    axes.set_pixel(0, 1, Color8(128, 255, 128))
    var material := ShaderMaterial.new()
    material.shader = Streams
    var rig := Spots.new()
    root.add_child(rig)
    rig.setup(rows, material, flow, axes, true)
    var pool := rig.get_children()
    _check(pool.size() == 4 * Spots.COUNT, "bounded pool")
    _check(_active(rig).is_empty(), "inactive before first sample")
    _eye.position = BASE + Vector3.RIGHT * 4.0
    rig.sample(0)
    rig._process(0.12)
    var axis := Vector3(60, 80, -60).normalized()
    _pose(rig, pivots, arm, axis, RGB)
    rig.sample(1)
    rig._process(0.01)
    _pose(rig, pivots, arm, Vector3.UP, Color.RED)
    rig.sample(2)
    rig._process(0.01)
    _check(_active(rig).is_empty(), "zero RGB turns lights off despite full water")
    rig.sample(3)
    rig._process(0.01)
    _pose(rig, pivots, arm, mount.y, RGB)
    _eye.position = BASE + Vector3.RIGHT * 19.0
    rig._process(0.12)
    var fading := _active(rig)
    _check(fading.size() == 4, "still in range")
    for lamp in fading:
        _check(lamp.light_energy > 0.0 and lamp.light_energy < 5.4, "smooth distance attenuation")
    _eye.position = BASE + Vector3.RIGHT * (Spots.RANGE + 1.0)
    rig._process(0.12)
    _check(_active(rig).is_empty(), "camera exit releases all four without a new sample")
    _eye.position = BASE
    rig._process(0.12)
    _check(rig.get_children() == pool and _active(rig).size() == 4, "camera return reuses original nodes")
    rig.free()
    var low := Spots.new()
    var fallback := ShaderMaterial.new()
    fallback.shader = Streams
    root.add_child(low)
    low.setup(rows, fallback, flow, axes, false)
    _check(not low.is_processing() and low.get_child_count() == 0, "low tier allocates no spot lights")
    _check(fallback.get_shader_parameter("has_lamp_rigs") == true, "low tier retains shader lighting")
    var points := fallback.get_shader_parameter("lamp_pivots") as ImageTexture
    _check(points != null and points.get_size() == Vector2(2, 4), "low tier keeps a four-row pivot texture")
    low.free()
    var absent := Spots.new()
    root.add_child(absent)
    absent.setup(rows, material, flow, null, true)
    _check(not absent.is_processing() and absent.get_child_count() == 0, "missing axes have no local lights")
    _check(material.get_shader_parameter("has_lamp_rigs") == false, "no stale pivots without motor data")
    absent.free()


func _run() -> void:
    root.add_child(_eye)
    _eye.current = true
    for key in ["jet_dual_rig", "jet_duckbill", "jet_phoenix", "jet_oase"]:
        _fixture(key, 0.224 if key == "jet_oase" else 0.25)
    _eye.free()
    print("FOLLOW_SPOTS checks=", _checks, " failures=", _failures)
    quit(0 if _failures == 0 else 1)
