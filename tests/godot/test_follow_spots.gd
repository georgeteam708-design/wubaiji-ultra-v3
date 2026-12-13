extends SceneTree
## godot --headless --path game --script <absolute path to this file>
## Uses real Camera3D and SpotLight3D nodes. No stage, media or hardware output.
const Spots := preload("res://rig/follow_spots.gd")
const Streams := preload("res://water/streams.gdshader")
const BASE := Vector3(-2.0, 1.0, -17.0)
const ANGLES := Vector3(14.0, 31.0, -17.0)
const RGB := Color8(73, 147, 226)
const SLEEVE := [
    Vector3(0, 0.239, 0.149),
    Vector3(0.129037785, 0.239, -0.0745),
    Vector3(-0.129037785, 0.239, -0.0745),
]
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


func _pose(rig: Spots, kind: String, bind: PackedVector3Array, axis: Vector3, rgb: Color) -> void:
    var mount := Basis.from_euler(ANGLES * (PI / 180.0))
    var hub := BASE - mount.y * 0.645
    # Independent Rx * Rz reference. The Z axis stays in the local YZ plane
    # under the inner rotation. Rebuild the remaining axis by cross product.
    var local := mount.transposed() * axis
    var z := Vector3.RIGHT.cross(local).normalized()
    var rotation := Basis(local.cross(z), local, z)
    var direction := axis if kind in ["sleeve", "frame"] else mount.y
    var lamps := _active(rig)
    _check(lamps.size() == bind.size(), "%s lens count" % kind)
    for k in mini(lamps.size(), bind.size()):
        var lamp := lamps[k]
        var target := bind[k]
        if kind == "sleeve":
            target = hub + mount * rotation * SLEEVE[k]
        elif kind == "frame":
            target += (axis - mount.y) * 0.25
        _check((-lamp.global_basis.z).distance_to(direction) < 0.00002, "%s axis %d" % [kind,k])
        _check(lamp.global_position.distance_to(target) < 0.00002, "%s lens position %d" % [kind,k])
        _check(is_equal_approx(lamp.spot_angle, 15.5 if kind == "sleeve" else 23.5), "cone %d" % k)
        _check(lamp.light_color.is_equal_approx(rgb), "fixture RGB %d" % k)
        _check(is_equal_approx(lamp.light_energy, 5.4), "near-field energy %d" % k)
        _check(lamp.shadow_enabled, "nearest fixture casts shadow %d" % k)


func _fixture(kind: String) -> void:
    var mount := Basis.from_euler(ANGLES * (PI / 180.0))
    var bind := PackedVector3Array()
    var hub := BASE - mount.y * 0.645
    if kind == "sleeve":
        for offset: Vector3 in SLEEVE:
            bind.append(hub + mount * offset)
    else:
        for x in [-0.5, 0.5]:
            for z in [-0.7, 0.7]:
                bind.append(BASE + mount * Vector3(x, -0.25, z))
    var lenses := []
    for lens in bind:
        lenses.append([lens.x, lens.y, lens.z])
    # Fixture slot 1 is driven by motor 0. An unrelated first slot has no motor.
    var fixture := {"direction_index":0, "position":[BASE.x, BASE.y, BASE.z],
        "rotation_deg":[ANGLES.x, ANGLES.y, ANGLES.z], "lamp_positions":lenses}
    fixture.equipment_id = "jet_oase" if kind == "sleeve" else "jet_dual_rig"
    if kind != "unspecified":
        fixture.lamp_mount = kind
    if kind == "sleeve":
        fixture.pivot_position = [hub.x, hub.y, hub.z]
    var rows := [{}, fixture]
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
    _pose(rig, kind, bind, axis, RGB)
    rig.sample(1)
    rig._process(0.01)
    _pose(rig, kind, bind, Vector3.UP, Color.RED)
    rig.sample(2)
    rig._process(0.01)
    _check(_active(rig).is_empty(), "zero RGB turns lights off despite full water")
    rig.sample(3)
    rig._process(0.01)
    _pose(rig, kind, bind, mount.y, RGB)
    _eye.position = BASE + Vector3.RIGHT * 19.0
    rig._process(0.12)
    var fading := _active(rig)
    _check(fading.size() == bind.size(), "still in range")
    for lamp in fading:
        _check(lamp.light_energy > 0.0 and lamp.light_energy < 5.4, "smooth distance attenuation")
    _eye.position = BASE + Vector3.RIGHT * (Spots.RANGE + 1.0)
    rig._process(0.12)
    _check(_active(rig).is_empty(), "camera exit releases all lenses without a new sample")
    _eye.position = BASE
    rig._process(0.12)
    _check(rig.get_children() == pool and _active(rig).size() == bind.size(), "camera return reuses original nodes")
    rig.free()
    var low := Spots.new()
    var fallback := ShaderMaterial.new()
    fallback.shader = Streams
    root.add_child(low)
    low.setup(rows, fallback, flow, axes, false)
    _check(not low.is_processing() and low.get_child_count() == 0, "low tier allocates no spot lights")
    _check(fallback.get_shader_parameter("has_lamp_rigs") == true, "low tier retains shader lighting")
    var points := fallback.get_shader_parameter("lamp_pivots") as ImageTexture
    _check(points != null and points.get_size() == Vector2(2, 8), "low tier carries lenses, hub and mount basis")
    low.free()
    var absent := Spots.new()
    root.add_child(absent)
    absent.setup(rows, material, flow, null, true)
    _check(not absent.is_processing() and absent.get_child_count() == 0, "missing axes have no local lights")
    _check(material.get_shader_parameter("has_lamp_rigs") == false, "no stale pivots without motor data")
    absent.free()
    if kind == "unspecified":
        fixture.erase("equipment_id")
        var unknown := Spots.new()
        root.add_child(unknown)
        unknown.setup(rows, material, flow, axes, true)
        _check(unknown.get_child_count() == 0, "lens count cannot imply a moving quartet")
        unknown.free()


func _run() -> void:
    root.add_child(_eye)
    _eye.current = true
    for kind in ["frame", "sleeve", "fixed", "unspecified"]:
        _fixture(kind)
    _eye.free()
    print("FOLLOW_SPOTS checks=", _checks, " failures=", _failures)
    quit(0 if _failures == 0 else 1)
