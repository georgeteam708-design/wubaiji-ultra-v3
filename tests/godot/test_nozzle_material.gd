extends SceneTree
## Check the OASE 45077 three-lamp head and its promoted detail without a rendering device.
const Rig := preload("res://water/nozzle.gd")
const Detail := preload("res://water/rig_detail.gd")
const Motion := preload("res://water/rig_motion.gd")
const Waterline := preload("res://rig/waterline.gd")
const Assets := preload("res://assets.gd")
const KEY := "jet_oase"
const SOURCE := "res://content/equipment/motion/jet_oase"
const PIVOT := Vector3(-0.185, 0.759, 0.0)
const RADIUS := 0.072
const CENTERS := {
    11: Vector3(-0.185, 0.998, 0.149),
    15: Vector3(-0.055962215, 0.998, -0.0745),
    19: Vector3(-0.314037785, 0.998, -0.0745),
}
# The two GLBs share the same five (metallic, roughness) pairs.
const LENS := Vector2(0.30, 0.14)
const FINISHES := [Vector2(0.76, 0.34), Vector2(0.82, 0.226), Vector2(0.08, 0.42),
        Vector2(0.64, 0.42), LENS]
var _failures := 0


func _check(ok: bool, message: String) -> bool:
    if not ok:
        push_error(message)
        _failures += 1
    return ok


func _check_source(data: Dictionary) -> void:
    var ids := {}
    for node: Dictionary in data.nodes:
        var id := int(node.node_id)
        ids[id] = true
        if id != 0:
            _check(Assets.vec(node.pivot_bind).is_equal_approx(PIVOT), "shared node pivot %d" % id)
    var expected: Array = [0, 1, 2] + CENTERS.keys()
    _check(data.nodes.size() == expected.size() and ids.has_all(expected), "OASE nodes")
    var followers := {}
    for link: Dictionary in data.frame_follow:
        var id := int(link.node_id)
        followers[id] = true
        _check(int(link.driver_node_id) == 2, "inner joint driver %d" % id)
        _check(Assets.vec(link.target_pivot_bind).is_equal_approx(PIVOT), "target pivot %d" % id)
        _check(Assets.vec(link.driver_pivot_bind).is_equal_approx(PIVOT), "driver pivot %d" % id)
    _check(data.frame_follow.size() == CENTERS.size() and followers.has_all(CENTERS.keys()), "shared yoke")
    for i in data.lamps.size():
        var lamp: Dictionary = data.lamps[i]
        var id: int = CENTERS.keys()[i]
        _check(int(lamp.mount_node_id) == id, "mount order %d" % i)
        _check(Assets.vec(lamp.lens_center_bind).is_equal_approx(CENTERS[id]), "bind center %d" % id)
        _check(is_equal_approx(lamp.source_radius_reference, RADIUS), "lens radius %d" % id)


func _check_surface(mesh: Mesh, label: String, data: Dictionary) -> int:
    if not _check(mesh.get_surface_count() == 1, label + " single batch"):
        return 0
    var arrays := mesh.surface_get_arrays(0)
    var points: PackedVector3Array = arrays[Mesh.ARRAY_VERTEX]
    if not _check(arrays[Mesh.ARRAY_TEX_UV] != null and arrays[Mesh.ARRAY_TEX_UV2] != null, label + " UVs"):
        return 0
    var finish: PackedVector2Array = arrays[Mesh.ARRAY_TEX_UV]
    var tags: PackedVector2Array = arrays[Mesh.ARRAY_TEX_UV2]
    var nodes := {}
    for node: Dictionary in data.nodes:
        nodes[int(node.node_id)] = false
    var coatings := {}
    var boxes := {}
    var marked := 0
    for i in points.size():
        var tag := tags[i]
        var id := int(tag.x)
        if not nodes.has(id) or tag.x != float(id) or tag.y != (2.0 if finish[i] == LENS else 0.0):
            _check(false, "%s vertex %d has mismatched UV %s UV2 %s" % [label, i, finish[i], tag])
            return 0
        coatings[finish[i]] = true
        nodes[id] = true
        if tag.y == 2.0:
            marked += 1
            boxes[id] = boxes[id].expand(points[i]) if boxes.has(id) else AABB(points[i], Vector3.ZERO)
    _check(not nodes.values().has(false), label + " lost a motion node")
    _check(coatings.size() == FINISHES.size() and coatings.has_all(FINISHES), label + " authored finishes")
    _check(boxes.size() == CENTERS.size() and boxes.has_all(CENTERS.keys()), label + " reflective faces")
    for lamp: Dictionary in data.lamps:
        var id := int(lamp.mount_node_id)
        if not _check(boxes.has(id), label + " missing lens on mount %d" % id):
            continue
        var box: AABB = boxes[id]
        var center := box.get_center() + Vector3.UP * box.size.y * 0.5
        _check(center.is_equal_approx(Assets.vec(lamp.lens_center_bind)), label + " lens center %d" % id)
        var diameter := 2.0 * float(lamp.source_radius_reference)
        _check(Vector2(box.size.x, box.size.z).is_equal_approx(Vector2.ONE * diameter), label + " lens size")
    print(label, " vertices=", points.size(), " reflective=", marked, " mounts=", boxes.keys())
    return points.size()


func _check_material(steel: ShaderMaterial, row: Dictionary, lamps: Array) -> void:
    var optics = steel.get_shader_parameter("lens_optics")
    if not _check(optics is PackedVector4Array and optics.size() == 32, "lens_optics[32]"):
        return
    var joints = steel.get_shader_parameter("linkage")
    if not _check(joints is PackedVector4Array and joints.size() == 32, "linkage[32]"):
        return
    var hub := Vector4(PIVOT.x, PIVOT.y, PIVOT.z, 2.0)
    _check(joints[0] == Vector4.ZERO, "stationary skid")
    _check(joints[1].is_equal_approx(Vector4(PIVOT.x, PIVOT.y, PIVOT.z, 1.0)), "outer motor pivot")
    _check(joints[2].is_equal_approx(hub), "inner motor pivot")
    var pose := Transform3D(Basis.from_euler(Assets.vec(row.rotation_deg) * (PI / 180.0)), Assets.vec(row.model_position))
    var expected := PackedVector4Array()
    expected.resize(32)
    var mask := 0
    for i in lamps.size():
        var lamp: Dictionary = lamps[i]
        var center := Assets.vec(lamp.lens_center_bind)
        mask |= 1 << int(lamp.mount_node_id)
        _check(joints[int(lamp.mount_node_id)].is_equal_approx(hub), "lamp shares inner motor %d" % i)
        expected[int(lamp.mount_node_id)] = Vector4(center.x, center.y, center.z, lamp.source_radius_reference)
        _check((pose * center).is_equal_approx(Assets.vec(row.lamp_positions[i])), "installed lamp %d" % i)
    _check(steel.get_shader_parameter("lamp_nodes") == mask, "fixed mode affects only the lamp nodes")
    for i in expected.size():
        _check(optics[i].is_equal_approx(expected[i]), "optical parameters at node %d" % i)


func _check_rings(display: Detail, row: Dictionary) -> void:
    var batch: MultiMesh = display.get_node("WetLampRings").multimesh
    _check(batch.use_custom_data and batch.instance_count == CENTERS.size(), "one ring per lens")
    var rim := batch.mesh as TorusMesh
    var material := rim.material as ShaderMaterial
    var offsets = material.get_shader_parameter("linkage")
    if not _check(offsets is PackedVector4Array and offsets.size() == 32, "ring linkage[32]"):
        return
    var scale := RADIUS * float(row.model_scale) / rim.outer_radius
    var ratio := float(row.model_scale) / scale
    var motor := display.motion.motor(KEY, row)
    var slots := {}
    var rotation := Basis(Vector3.RIGHT, deg_to_rad(31.0)) * Basis(Vector3.BACK, deg_to_rad(-37.0))
    # Reconstruct the local ring basis from the direction, as the shader must do.
    var axis := rotation.y
    var z := Vector3.RIGHT.cross(axis).normalized()
    var aim := Basis(axis.cross(z), axis, z)
    var error := 0.0
    for i in CENTERS.size():
        # The headless renderer has no instance buffer. Reuse the production channel encoder.
        var custom := display.motion.ring_custom(KEY, i, 0, motor, ratio)
        var slot := int(custom.b)
        _check(custom.r == 0.0 and custom.g == 1.0 and custom.a == 1.0, "moving physical lamp %d" % i)
        if not _check(slot >= 0 and slot < offsets.size() and custom.b == float(slot), "ring slot %d" % i):
            continue
        slots[slot] = true
        var center: Vector3 = CENTERS[CENTERS.keys()[i]]
        var joint: Vector4 = offsets[slot]
        var offset := Vector3(joint.x, joint.y, joint.z)
        _check(joint.w == 2.0 and offset.is_equal_approx((PIVOT - center) * ratio), "3D offset %d" % i)
        var moved := center + (offset - aim * offset) / ratio
        var expected := PIVOT + rotation * (center - PIVOT)
        error = maxf(error, moved.distance_to(expected))
        _check(moved.distance_to(expected) < 0.00001 and moved.distance_to(center) > 0.01, "ring follows lens %d" % i)
    _check(slots.size() == CENTERS.size(), "distinct ring offsets")
    print("OASE ring slots=", slots.keys(), " dual-axis max error (m)=", error)


func _check_fixed(streams: ShaderMaterial, data: Dictionary) -> void:
    # Exercise the fixed-mount branch in memory without modifying the catalogue.
    var fixed := data.duplicate(true)
    fixed.frame_follow.clear()
    for node: Dictionary in fixed.nodes:
        if CENTERS.has(int(node.node_id)):
            node.kind = "fixed"
    var motion := Motion.new()
    motion.configure(streams)
    motion.bind_column(1, 0)
    motion._bind(KEY, fixed)
    var joints: PackedVector4Array = motion.materials[KEY].get_shader_parameter("linkage")
    for i in fixed.lamps.size():
        var id := int(fixed.lamps[i].mount_node_id)
        var custom := motion.ring_custom(KEY, i, 0, 1, 1.0)
        _check(joints[id].w == 0.0 and custom == Color(0, -2, 0, 1), "fixed glass and ring %d" % id)
    _check(motion.ring_custom("", 0, 1, -1, 1.0) == Color(1, 0, 0, 0), "generic lamp has no physical seal")


func _check_mounts(motion: Motion, row: Dictionary) -> void:
    for model: String in Motion.MODELS:
        _check(motion.follows_lamps(model, {}) == (model == KEY), model + " default lamp mount")
        for option: String in ["frame", "sleeve", "fixed"]:
            var follows := option != "fixed"
            _check(motion.follows_lamps(model, {"lamp_mount": option}) == follows, model + " " + option)
    _check(motion.body_custom(KEY, row).b == 1.0, "OASE defaults to sleeve")
    var fixture := row.duplicate()
    for option: String in ["frame", "sleeve", "fixed"]:
        fixture.lamp_mount = option
        var follows := motion.follows_lamps(KEY, fixture)
        var body := motion.body_custom(KEY, fixture)
        _check(body.r == 1.0 and body.g == 1.0, "mount keeps hydraulic channel and motor")
        _check(body.b == (1.0 if follows else 0.0), "body mount " + option)
        if not follows:
            for i in CENTERS.size():
                var ring := motion.ring_custom(KEY, i, 0, 0, 1.0, false)
                _check(ring == Color(0, -1, 0, 1), "fixed ring retains motor identity for park pose")


func _check_park(display: Detail, steel: ShaderMaterial) -> void:
    var rim := display.get_node("WetLampRings").multimesh.mesh as TorusMesh
    var materials := [steel, rim.material]
    var image := Image.create_empty(2, 1, false, Image.FORMAT_RGBAF)
    var poses := ImageTexture.create_from_image(image)
    for pose: Color in [Color(deg_to_rad(31), deg_to_rad(-37), 1, 0.75), Color(0, 0, 1, 0)]:
        image.fill(pose)
        poses.update(image)
        display.motion.set_park(poses, true)
        for material: ShaderMaterial in materials:
            _check(material.get_shader_parameter("parked") == true, "park enabled")
            _check(material.get_shader_parameter("park_axes") == poses, "body and rings share park texture")
            _check(material.get_shader_parameter("axes") == display.motion.axes, "live axis texture preserved")
    display.motion.set_park(poses, false)
    for material: ShaderMaterial in materials:
        _check(material.get_shader_parameter("parked") == false, "return to live pose")
        _check(material.get_shader_parameter("park_axes") == null, "release park texture")


func _exercise(display: Detail, row: Dictionary, data: Dictionary, streams: ShaderMaterial) -> void:
    var low := display.get_node_or_null(KEY) as MultiMeshInstance3D
    if not _check(low != null and display.library.get(KEY) == SOURCE + ".glb", "motion assets available"):
        return
    var steel := display.motion.materials.get(KEY) as ShaderMaterial
    if not _check(steel != null and low.material_override == steel, "LOD motion material"):
        return
    # Decode through the actual detail callbacks synchronously so promotion needs no timer.
    var mesh: Mesh = display.upload.call(display.decoder.call(display.library[KEY]))
    if not _check(mesh != null, "detail decode"):
        return
    display.cache["detail/" + KEY] = mesh
    display._promote(Assets.vec(row.position))
    var high := display.get_node_or_null("Detail_" + KEY) as MultiMeshInstance3D
    if not _check(high != null and high.multimesh.mesh == mesh, "detail promoted"):
        return
    _check(high.material_override == steel, "detail shares the LOD material")
    _check(high.multimesh.use_custom_data and low.multimesh.use_custom_data, "motion channels preserved")
    display.motion.set_row(1)
    _check(steel.get_shader_parameter("row") == 1 and steel.get_shader_parameter("articulated"), "motion row")
    for texture in ["axes", "launches"]:
        _check(steel.get_shader_parameter(texture) == streams.get_shader_parameter(texture), texture + " shared")
    _check_material(steel, row, data.lamps)
    _check_rings(display, row)
    _check_fixed(streams, data)
    _check_mounts(display.motion, row)
    _check_park(display, steel)
    var count := _check_surface(low.multimesh.mesh, "LOD", data)
    _check(_check_surface(high.multimesh.mesh, "detail", data) > count, "detail adds geometry")


func _initialize() -> void:
    var data = JSON.parse_string(FileAccess.get_file_as_string(SOURCE + ".json"))
    if not _check(data is Dictionary and data.lamps.size() == CENTERS.size(), "three authored lamps required"):
        quit(1)
        return
    _check_source(data)
    if _failures > 0:
        quit(1)
        return
    # A dry fixture has no water geometry. The motor and lamp table still exist.
    var fixture := {"device_library_id": KEY, "position": [2, 3, 4], "rotation_deg": [15, 33, 24],
        "direction_index": 0, "active": false}
    var resolved := Waterline.resolve({"fixtures": [fixture]}, "res://content")
    var row: Dictionary = resolved.fixtures[0]
    if not _check(row.get("lamp_positions", []).size() == CENTERS.size(), "three resolved lamps"):
        quit(1)
        return
    var streams := ShaderMaterial.new()
    streams.shader = preload("res://water/streams.gdshader")
    for texture in ["axes", "launches"]:
        var image := Image.create_empty(2, 2, false, Image.FORMAT_RGBA8)
        streams.set_shader_parameter(texture, ImageTexture.create_from_image(image))
    var display := Rig.build(null, resolved.fixtures, streams) as Detail
    _exercise(display, row, data, streams)
    display.free()
    print("NOZZLE_MATERIAL failures=", _failures)
    quit(0 if _failures == 0 else 1)
