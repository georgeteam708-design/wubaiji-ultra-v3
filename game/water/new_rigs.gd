extends SceneTree
## Offline catalogue smoke check, run with --headless --script res://water/new_rigs.gd.
const Rig = preload("res://water/nozzle.gd")
const Streams = preload("res://water/streams.gdshader")
const Waterline = preload("res://rig/waterline.gd")
const Assets = preload("res://assets.gd")


func _check_installed(mesh: Mesh, streams: ShaderMaterial) -> bool:
    var catalog: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://content/rig.json"))
    var fixtures := []
    var ring_count := 0
    for model_id: String in catalog.models:
        var spec: Dictionary = catalog.models[model_id]
        if not spec.has("outlet"):
            continue
        var outlet := Assets.vec(spec.outlet) - Vector3.UP * float(spec.floor)
        if not Rig.OUTLETS.has(spec.equipment_id) or not outlet.is_equal_approx(Rig.OUTLETS[spec.equipment_id]):
            push_error("Bind pose diverged: " + model_id)
            return false
        fixtures.append({"device_library_id": model_id, "position": [2, 3, 4], "rotation_deg": [15, 33, 24]})
        ring_count += spec.lamps.size()
    var installed := Waterline.resolve({"fixtures": fixtures}, "res://content")
    var assembly := Rig.build(mesh, installed.fixtures, streams)
    var glass := assembly.get_node("WetLampRings").multimesh as MultiMesh
    var ok := glass.instance_count == ring_count and glass.use_custom_data
    for row: Dictionary in installed.fixtures:
        var part := assembly.get_node_or_null(row.equipment_id) as MultiMeshInstance3D
        if not part:
            ok = false
            continue
        var pose := Basis.from_euler(Assets.vec(row.rotation_deg) * (PI / 180.0))
        var expected := Transform3D(pose, Assets.vec(row.model_position)) * part.multimesh.mesh.get_aabb()
        ok = ok and expected.is_equal_approx(part.custom_aabb)
    print("mounted=", fixtures.size(), " optical seats=", glass.instance_count, " expected=", ring_count)
    assembly.free()
    return ok


func _check_show(mesh: Mesh, streams: ShaderMaterial) -> bool:
    var data: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://content/demo.json"))
    var installed := Waterline.resolve(data, "res://content")
    var display := Rig.build(mesh, installed.fixtures, streams)
    var count := 0
    var expected := 0
    for row: Dictionary in installed.fixtures:
        expected += row.get("lamp_positions", []).size()
    for item: MultiMeshInstance3D in display.get_children():
        if item.name != "WetLampRings":
            count += item.multimesh.instance_count
    var rings: int = display.get_node("WetLampRings").multimesh.instance_count
    print("show bodies=", count, " fixtures=", installed.fixtures.size(), " lamps=", rings, " expected=", expected)
    display.free()
    return rings == expected and count == installed.fixtures.size()


func _check_curtain(mesh: Mesh, streams: ShaderMaterial) -> bool:
    var fixtures := []
    for i in 2000:
        fixtures.append({"family":"water_curtain", "position":[i * 0.097, 36.0, 0], "rotation_deg":[-180, 0, 0]})
    for family in ["valve_jet", "mist", "water_flame"]:
        fixtures.append({"family":family, "position":[0, 0, 0]})
    var resolved := Waterline.resolve({"fixtures":fixtures}, "res://content")
    var display := Rig.build(mesh, resolved.fixtures, streams)
    var count := 0
    var valid := true
    var batches := 0
    for node: MultiMeshInstance3D in display.get_children():
        if node.name == "WetLampRings":
            valid = valid and not node.visible and node.multimesh.instance_count == 0
        elif node.multimesh.mesh.resource_name == "jet_curtain":
            count += node.multimesh.instance_count
            batches += 1
            valid = valid and absf(node.custom_aabb.position.y - 36.0) < 0.001
    for key in ["jet_mist", "jet_valve", "jet_flame"]:
        valid = valid and display.has_node(key)
    print("curtain=",count," batches=",batches," unlit_static=",valid)
    display.free()
    return valid and count == 2000 and batches <= 9


func _check_motion(mesh: Mesh, streams: ShaderMaterial) -> bool:
    var keys := ["jet_dual_rig", "jet_duckbill", "jet_phoenix", "jet_oase"]
    var fixtures := []
    var catalog: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://content/rig.json"))
    for id: String in catalog.models:
        if catalog.models[id].equipment_id not in keys:
            continue
        fixtures.append({"device_library_id":id, "position":[0, 1, 0], "rotation_deg":[0, 22, 0],
            "direction_index":fixtures.size()})
    if fixtures.size() != keys.size():
        push_error("Missing two-axis rig metadata")
        return false
    var directions := Image.create_empty(keys.size(), 2, false, Image.FORMAT_RGB8)
    directions.fill(Color8(205, 222, 164))
    streams.set_shader_parameter("axes", ImageTexture.create_from_image(directions))
    streams.set_shader_parameter("launches", ImageTexture.create_from_image(
        Image.create_empty(keys.size(), 2, false, Image.FORMAT_RGBA8)))
    var resolved := Waterline.resolve({"fixtures":fixtures}, "res://content")
    var display := Rig.build(mesh, resolved.fixtures, streams)
    display.motion.set_row(1)
    var valid: bool = display.motion.materials.size() == keys.size()
    for row: Dictionary in resolved.fixtures:
        var key: String = row.equipment_id
        var body := display.get_node_or_null(key) as MultiMeshInstance3D
        if not body or not body.multimesh.use_custom_data or not body.material_override:
            valid = false
            continue
        var steel := body.material_override as ShaderMaterial
        var joints: PackedVector4Array = steel.get_shader_parameter("linkage")
        var tags: PackedVector2Array = body.multimesh.mesh.surface_get_arrays(0)[Mesh.ARRAY_TEX_UV2]
        var emitter := false
        var hose := false
        for uv in tags:
            emitter = emitter or uv.y > 1.5
            hose = hose or (is_equal_approx(uv.x, 3.0) and uv.y > 0.01 and uv.y < 0.99)
        valid = valid and emitter and steel.get_shader_parameter("row") == 1
        if key in ["jet_duckbill", "jet_phoenix"]:
            valid = valid and hose and joints[3].w == 3.0
        var lenses: Array = catalog.models[row.model_id].lamps
        var sleeve := key == "jet_oase"
        valid = valid and lenses.size() == (3 if sleeve else 4)
        valid = valid and display.motion.follows_lamps(key, row) == sleeve
        var optics: PackedVector4Array = steel.get_shader_parameter("lens_optics")
        for k in lenses.size():
            var lens := Assets.vec(lenses[k])
            var mount := 11 + k * 4
            var pivot := joints[mount]
            var optical := optics[mount]
            valid = valid and pivot.w == 2.0 and optical.w > 0.0
            valid = valid and lens.is_equal_approx(Vector3(optical.x, optical.y, optical.z))
            if sleeve:
                valid = valid and pivot.is_equal_approx(joints[2])
            else:
                valid = valid and joints[mount - 1].w == 1.0
    print("motion models=",fixtures.size()," linked=",valid)
    display.free()
    return valid


func _initialize() -> void:
    var mesh := Rig.load_reference("res://content/jet.bin.zlib")
    var streams := ShaderMaterial.new()
    streams.shader = Streams
    var fixtures := []
    var angles := Vector3(15, 33, 24)
    var pose := Basis.from_euler(angles * PI / 180.0)
    var start := Time.get_ticks_usec()
    for key: String in Rig.OUTLETS:
        fixtures.append({"equipment_id": key, "position": [2, 3, 4], "rotation_deg": [15, 33, 24]})
    var group := Rig.build(mesh, fixtures, streams)
    var elapsed := Time.get_ticks_usec() - start
    var checks := 0
    for key: String in Rig.OUTLETS:
        var body := group.get_node_or_null(key) as MultiMeshInstance3D
        if not body:
            push_error("Missing " + key)
            continue
        var rig := body.multimesh.mesh
        var anchor: Vector3 = Vector3(2,3,4) - pose * Rig.OUTLETS[key]
        var expected := Transform3D(pose, anchor) * rig.get_aabb()
        # Headless Godot has no render buffers. Check the explicit instance bounds.
        if expected.is_equal_approx(body.custom_aabb) and rig.get_surface_count() == 1:
            checks += 1
    var many := []
    for i in 8192:
        var x := i % 128
        var z := i >> 7
        many.append({"equipment_id": "jet_dual_rig", "position": [x, 2.351, z],
            "model_position": [x, 0, z], "lamp_positions": [[x-1,1,z], [x+1,1,z], [x,1,z-1], [x,1,z+1]]})
    start = Time.get_ticks_usec()
    var large := Rig.build(mesh, many, streams)
    var elapsed_large := Time.get_ticks_usec() - start
    var registered := 0
    for part: MultiMeshInstance3D in large.get_children():
        if part.multimesh.mesh == group.get_node("jet_dual_rig").multimesh.mesh:
            registered += part.multimesh.instance_count
    var lamps := large.get_node("WetLampRings") as MultiMeshInstance3D
    print("checks=", checks, " populated=", registered, " lamps=", lamps.multimesh.instance_count,
        " batches=", large.get_child_count(), " cold_us=", elapsed, " warm_us=", elapsed_large)
    var ok := checks == Rig.OUTLETS.size() and registered == 8192 and lamps.multimesh.instance_count == 32768
    ok = _check_installed(mesh, streams) and ok
    ok = _check_curtain(mesh, streams) and ok
    if "--with-show" in OS.get_cmdline_user_args():
        ok = _check_show(mesh, streams) and ok
    ok = _check_motion(mesh, streams) and ok
    group.free()
    large.free()
    quit(0 if ok else 1)
