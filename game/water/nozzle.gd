extends RefCounted
## The jet's hydraulic origin is always fixture.position. Only the display body
## receives the installation offset. The lamp stream retains its original row order.
const DIGEST := "a37cd608d259c9162f51fb4913176581eb42b2d183a252dfb1676bb74eb7f0f3"
const VERTICES := 10632
const STRIDE := 12
const OUTLET := Vector3(0.0, 0.64, 0.0)
const STEEL := preload("res://water/nozzle.gdshader")
const Assets := preload("res://assets.gd")
const Detail := preload("res://water/rig_detail.gd")
const DRY := ["jet_curtain", "jet_mist", "jet_flame", "jet_valve"]
# source_radius_reference of the installed glass. Other lamp heads use 151.8 mm.
const GLASS := {"jet_air_rig": 0.1334, "jet_hollow": 0.20056, "jet_vario_rig": 0.1196, "jet_oase": 0.072}
const FAMILY := {
    "two_axis_jet": "jet_oase",
    "fan_jet": "jet_duckbill",
    "three_axis_fan": "jet_phoenix",
    "mdd_three_axis": "jet_three_axis",
    "water_film": "jet_film",
    "hollow_jet": "jet_hollow",
    "reversible_vario": "jet_reversible",
    "axial_vario": "jet_vario_rig",
    "airburst": "jet_air_rig",
    "water_curtain": "jet_curtain",
    "mist": "jet_mist",
    "water_flame": "jet_flame",
    "valve_jet": "jet_valve",
}
# For older snapshots without a resolved model_position. Native ModelLoader uses
# the first outlet, not the mesh AABB. stage_equipment._reference subtracts min Y.
const OUTLETS := {
    "jet_dual_rig": Vector3(0, 2.351, 0),
    "jet_oase": Vector3(-0.185, 1.404, 0.0),
    "jet_three_axis": Vector3(0, 0.64, 0),
    "jet_duckbill": Vector3(0, 2.261, 0),
    "jet_phoenix": Vector3(-0.27253978, 2.17865955, 0),
    "jet_fan": Vector3(-0.34940998, 3.77340968, 0),
    "jet_film": Vector3(0, 3.121, 0),
    "jet_hollow": Vector3(0, 1.9425, 0.92),
    "jet_vario_rig": Vector3(0, 2.94, 0),
    "jet_axial": Vector3(0, 2.94, 0),
    "jet_reversible": Vector3(0, 2.455, 0),
    "jet_swirl": Vector3(0, 2.455, 0),
    "jet_air_rig": Vector3(0, 3.1465, 0),
    "jet_air": Vector3(0, 3.778, 0),
    "jet_air_multi": Vector3(0, 1.53564885, 0),
    "jet_curtain": Vector3.ZERO,
    "jet_mist": Vector3(0, 0.26, 0),
    "jet_flame": Vector3(0, 0.26, 0),
    "jet_valve": Vector3(0, 0.26, 0),
}


static func load_reference(path: String) -> Mesh:
    var source := FileAccess.open(path, FileAccess.READ)
    if not source or source.get_length() < 1 or source.get_length() > VERTICES * STRIDE * 4:
        push_warning("Cannot load the authored jet geometry. Using the outlet reference.")
        return null
    var packed := source.get_buffer(source.get_length())
    var raw := packed.decompress(VERTICES * STRIDE * 4, FileAccess.COMPRESSION_DEFLATE)
    var checksum := HashingContext.new()
    checksum.start(HashingContext.HASH_SHA256)
    checksum.update(raw)
    if checksum.finish().hex_encode() != DIGEST or raw.size() != VERTICES * STRIDE * 4:
        push_warning("The jet mesh checksum does not match its authored reference.")
        return null
    var data := raw.to_float32_array()
    var points := PackedVector3Array()
    var normals := PackedVector3Array()
    var colors := PackedColorArray()
    var finish := PackedVector2Array()
    for i in VERTICES:
        # Convert the DX12 non-indexed triangles to Godot's clockwise winding.
        var offset := (i + 2 - 2 * (i % 3)) * STRIDE
        points.append(Vector3(data[offset], data[offset + 1], data[offset + 2]) - OUTLET)
        normals.append(Vector3(data[offset + 3], data[offset + 4], data[offset + 5]))
        colors.append(Color(data[offset + 6], data[offset + 7], data[offset + 8]).srgb_to_linear())
        finish.append(Vector2(data[offset + 9], data[offset + 10]))
    var arrays := []
    arrays.resize(Mesh.ARRAY_MAX)
    arrays[Mesh.ARRAY_VERTEX] = points
    arrays[Mesh.ARRAY_NORMAL] = normals
    arrays[Mesh.ARRAY_COLOR] = colors
    arrays[Mesh.ARRAY_TEX_UV] = finish
    var body := ArrayMesh.new()
    body.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
    var material := ShaderMaterial.new()
    material.shader = STEEL
    body.surface_set_material(0, material)
    # Basin owns this mesh across scene switches. Bound the cache to that lifetime
    # and that content root. No global resources, permanent nodes or frame polling.
    body.set_meta("rig_directory", path.get_base_dir().path_join("equipment"))
    body.set_meta("rig_meshes", {})
    return body


# Lathed fittings have separate vertices per face. Smooth only coincident
# vertices in the same finish and below 25 degrees, never hex flats or caps.
static func _rounded(points: PackedVector3Array, normals: PackedVector3Array, groups: PackedVector2Array) -> PackedVector3Array:
    var heads := {}
    var links := PackedInt32Array()
    links.resize(points.size())
    var result := normals.duplicate()
    for i in points.size():
        var p := Vector3i((points[i] * 1000000.0).round())
        var group := int(groups[i].x) if not groups.is_empty() else 0
        var key := Vector4i(p.x, p.y, p.z, group)
        links[i] = heads.get(key, -1)
        heads[key] = i
    for start: int in heads.values():
        var i := start
        while i >= 0:
            var normal := normals[i]
            var sum := normal
            var j := start
            while j >= 0:
                if i != j and normal.dot(normals[j]) > 0.90631:
                    sum += normals[j]
                j = links[j]
            result[i] = sum.normalized()
            i = links[i]
    return result


static func _decode(path: String, detail := true) -> Array:
    if not FileAccess.file_exists(path):
        return []
    # This private catalogue has one static mesh per GLB. Read CPU arrays
    # directly instead of instantiating and freeing a complete scene.
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    state.create_animations = false
    if doc.append_from_file(path, state, 0, path.get_base_dir()) != OK:
        return []
    var parts := state.get_meshes()
    if parts.size() != 1:
        return []
    var key := path.get_file().get_basename()
    var rounded := detail and (key == "jet_oase" or key in DRY)
    var articulated := path.replace("\\", "/").contains("/motion/")
    var links := PackedVector2Array()
    var source: ImporterMesh = parts[0].mesh
    if not source or not source.get_surface_count():
        return []
    # All catalogue GLBs contain a single static, untextured mesh. Encode the
    # different finishes in UV to keep one submission per batch and per pass.
    var points := PackedVector3Array()
    var normals := PackedVector3Array()
    var colors := PackedColorArray()
    var finish := PackedVector2Array()
    var indices := PackedInt32Array()
    for surface in source.get_surface_count():
        var section := source.get_surface_arrays(surface)
        var mat := source.get_surface_material(surface) as BaseMaterial3D
        if not mat or not section[Mesh.ARRAY_INDEX] or not section[Mesh.ARRAY_NORMAL]:
            return []
        var offset := points.size()
        points.append_array(section[Mesh.ARRAY_VERTEX])
        if articulated:
            if not section[Mesh.ARRAY_TEX_UV]:
                return []
            # Keep original diode faces distinct from the metal housing.
            # Hose progress occupies [0,1] and only node 3 reads that range.
            var ids: PackedVector2Array = section[Mesh.ARRAY_TEX_UV]
            if mat.resource_name == "Reflective lens preview":
                ids = ids.duplicate()
                for vertex in ids.size():
                    ids[vertex] = Vector2(ids[vertex].x, 2.0)
            links.append_array(ids)
        if rounded:
            var groups: PackedVector2Array = section[Mesh.ARRAY_TEX_UV] if articulated else PackedVector2Array()
            normals.append_array(_rounded(section[Mesh.ARRAY_VERTEX], section[Mesh.ARRAY_NORMAL], groups))
        else:
            normals.append_array(section[Mesh.ARRAY_NORMAL])
        if section[Mesh.ARRAY_COLOR]:
            var pigment := mat.albedo_color.srgb_to_linear()
            var tint: PackedColorArray = section[Mesh.ARRAY_COLOR]
            if not pigment.is_equal_approx(Color.WHITE):
                tint = tint.duplicate()
                for vertex in tint.size():
                    tint[vertex] *= pigment
            colors.append_array(tint)
        else:
            var plain := PackedColorArray()
            plain.resize(points.size() - offset)
            plain.fill(mat.albedo_color.srgb_to_linear())
            colors.append_array(plain)
        var coating := Vector2(mat.metallic, mat.roughness)
        var block := PackedVector2Array()
        block.resize(points.size() - offset)
        block.fill(coating)
        finish.append_array(block)
        for i: int in section[Mesh.ARRAY_INDEX]:
            indices.append(offset + i)
    var arrays := []
    arrays.resize(Mesh.ARRAY_MAX)
    arrays[Mesh.ARRAY_VERTEX] = points
    arrays[Mesh.ARRAY_NORMAL] = normals
    arrays[Mesh.ARRAY_COLOR] = colors
    arrays[Mesh.ARRAY_TEX_UV] = finish
    if articulated:
        arrays[Mesh.ARRAY_TEX_UV2] = links
    arrays[Mesh.ARRAY_INDEX] = indices
    return arrays


static func _detail(arrays: Array) -> ArrayMesh:
    if arrays.is_empty():
        return null
    var steel := ShaderMaterial.new()
    steel.shader = STEEL
    var mesh := ArrayMesh.new()
    mesh.add_surface_from_arrays(Mesh.PRIMITIVE_TRIANGLES, arrays)
    mesh.surface_set_material(0, steel)
    mesh.set_meta("triangles", int(arrays[Mesh.ARRAY_INDEX].size() / 3.0))
    return mesh


static func _equipment(path: String) -> Mesh:
    var arrays := _decode(path, false)
    if arrays.is_empty():
        return null
    var steel := ShaderMaterial.new()
    steel.shader = STEEL
    var importer := ImporterMesh.new()
    importer.add_surface(Mesh.PRIMITIVE_TRIANGLES, arrays, [], {}, steel)
    importer.generate_lods(45.0, 0.0, [])
    var mesh := importer.get_mesh()
    mesh.resource_name = path.get_file().get_basename()
    return mesh


static func _equipment_batches(parent: Detail, reference: Mesh, fixtures: Array) -> void:
    var directory := "res://content/equipment"
    var cache := {}
    if reference and reference.has_meta("rig_directory"):
        directory = reference.get_meta("rig_directory")
        cache = reference.get_meta("rig_meshes")
    parent.cache = cache
    parent.decoder = _decode
    parent.upload = _detail
    var groups := {}
    var legacy := []
    for slot in fixtures.size():
        var fixture: Dictionary = fixtures[slot]
        if fixture.has("direction_index"):
            parent.motion.bind_column(int(fixture.direction_index), slot)
        var family: String = fixture.get("family", "generic")
        var key: String = fixture.get("equipment_id", FAMILY.get(family, ""))
        if not OUTLETS.has(key):
            if family in ["generic", "two_axis_jet", "valve_jet"]:
                legacy.append(fixture)
            continue
        if not groups.has(key):
            groups[key] = []
        groups[key].append(fixture)
    for key: String in groups:
        # Whitelisted catalogue keys only. Cache misses as well as successful imports.
        var folder := parent.motion.choose(directory, key)
        var high := folder.path_join(key + ".glb")
        var low := folder.path_join("lod").path_join(key + ".glb")
        if FileAccess.file_exists(low) and FileAccess.file_exists(high):
            parent.library[key] = high
        if not cache.has(key):
            cache[key] = _equipment(low if parent.library.has(key) else high)
            if not cache[key] and parent.library.has(key):
                cache[key] = _equipment(high)
        var mesh: Mesh = cache[key]
        if not mesh:
            if key in DRY:
                push_warning("Missing static equipment mesh: " + key)
                continue
            legacy.append_array(groups[key])
            continue
        _cluster(parent, mesh, groups[key], key, fixtures.size() > 512)
    if reference and not legacy.is_empty():
        _instances(parent, reference, legacy)


static func _cluster(parent: Detail, mesh: Mesh, fixtures: Array, key: String, wide: bool) -> void:
    # Godot selects one LOD for a whole MultiMesh. Keep distant populations in
    # independent 32 m cells on large sets so a nearby jet cannot pin all LODs.
    if not wide or fixtures.size() < 128:
        _instances(parent, mesh, fixtures, key)
        return
    # Bound the number of cells even for sparse sites spread over kilometres.
    var first: Array = fixtures[0].position
    var area := Rect2(Vector2(first[0], first[2]), Vector2.ZERO)
    for fixture: Dictionary in fixtures:
        var p: Array = fixture.position
        area = area.expand(Vector2(p[0], p[2]))
    var step := maxf(32.0, maxf(area.size.x, area.size.y) / 8.0)
    var cells := {}
    for fixture: Dictionary in fixtures:
        var p: Array = fixture.position
        var cell := Vector2i(((Vector2(p[0], p[2]) - area.position) / step).floor())
        if not cells.has(cell):
            cells[cell] = []
        cells[cell].append(fixture)
    for group: Array in cells.values():
        _instances(parent, mesh, group, key)


static func _lenses(fixture: Dictionary) -> int:
    var mounted: int = fixture.get("lamp_positions", []).size()
    if mounted != 0 or fixture.has("model_id"):
        return mounted
    var key: String = fixture.get("equipment_id", FAMILY.get(fixture.get("family", ""), ""))
    return 0 if key in DRY else 1


static func build(mesh: Mesh, fixtures: Array, streams: ShaderMaterial) -> Node3D:
    var assembly := Detail.new()
    assembly.name = "HydraulicDisplay"
    assembly.motion.configure(streams)
    _equipment_batches(assembly, mesh, fixtures)
    var count := 0
    for fixture: Dictionary in fixtures:
        count += _lenses(fixture)
    var rim := TorusMesh.new()
    rim.rings = 32 if count < 256 else 12 if count < 2048 else 8
    rim.ring_segments = 8 if count < 256 else 4
    rim.inner_radius = 0.66
    rim.outer_radius = 1.14
    var lamp := ShaderMaterial.new()
    lamp.shader = STEEL
    lamp.set_shader_parameter("is_lamp", true)
    if assembly.motion.axes:
        lamp.set_shader_parameter("axes", assembly.motion.axes)
        lamp.set_shader_parameter("articulated", true)
    lamp.set_shader_parameter("launches", streams.get_shader_parameter("launches"))
    rim.material = lamp
    # Pack all installed heads in a single batch. The custom channel retains
    # the launch-texture column regardless of lens count or which families mix.
    var batch := MultiMesh.new()
    batch.transform_format = MultiMesh.TRANSFORM_3D
    batch.mesh = rim
    batch.use_custom_data = true
    batch.instance_count = count
    var cursor := 0
    var bounds := AABB()
    for index in fixtures.size():
        var fixture: Dictionary = fixtures[index]
        if _lenses(fixture) == 0:
            continue
        var locations: Array = fixture.get("lamp_positions", [])
        var scale := clampf(fixture.get("nozzle_radius_m", 0.05) * 1.8, 0.06, 0.36)
        var orient := Basis.from_euler(Assets.vec(fixture.get("rotation_deg", [0, 0, 0])) * (PI / 180.0))
        var key: String = fixture.get("equipment_id", "")
        var motor := assembly.motion.motor(key, fixture)
        var model_scale := float(fixture.get("model_scale", 1.0))
        if locations.is_empty():
            locations = [fixture.position]
            motor = -1
        else:
            scale = GLASS.get(key, 0.1518) * model_scale / rim.outer_radius
        var basis := orient.scaled_local(Vector3.ONE * scale)
        for j in locations.size():
            var origin := Assets.vec(locations[j])
            var radius := assembly.motion.arm(key, j) * model_scale / scale if motor >= 0 else 0.0
            batch.set_instance_transform(cursor, Transform3D(basis, origin))
            var rim_only := 1.0 if assembly.motion.column(motor) >= 0 else 0.0
            batch.set_instance_custom_data(cursor, Color(index, motor + 1, radius, rim_only))
            bounds = AABB(origin, Vector3.ZERO) if cursor == 0 else bounds.expand(origin)
            cursor += 1
    batch.custom_aabb = bounds.grow(0.5)
    var lamps := MultiMeshInstance3D.new()
    lamps.name = "WetLampRings"
    lamps.visible = count > 0
    lamps.multimesh = batch
    lamps.custom_aabb = batch.custom_aabb
    lamps.extra_cull_margin = 0.6
    lamps.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    assembly.add_child(lamps)
    return assembly


static func _instances(parent: Detail, mesh: Mesh, fixtures: Array, key: String = "") -> void:
    var batch := MultiMesh.new()
    batch.transform_format = MultiMesh.TRANSFORM_3D
    batch.mesh = mesh
    batch.use_custom_data = parent.motion.materials.has(key)
    batch.instance_count = fixtures.size()
    var bounds := AABB()
    var local := mesh.get_aabb()
    for index in fixtures.size():
        var fixture: Dictionary = fixtures[index]
        var p: Array = fixture.position
        var angles: Array = fixture.get("rotation_deg", [0, 0, 0])
        var orient := Basis.from_euler(Vector3(angles[0], angles[1], angles[2]) * PI / 180.0)
        # Native curtain heads point local +Y downwards. The authored
        # manifold already points along -Y. Cancel the duplicate half turn.
        if key == "jet_curtain" and orient.y.y < 0.0:
            orient = orient * Basis(Vector3.RIGHT, PI)
        var size := 0.26 / OUTLET.y if fixture.get("family") == "valve_jet" else 1.0
        var origin := Vector3(p[0], p[1], p[2])
        if not key.is_empty():
            size = float(fixture.get("model_scale", 1.0))
            if fixture.has("model_position"):
                origin = Assets.vec(fixture.model_position)
            else:
                origin -= orient * OUTLETS[key] * size
        var pose := Transform3D(orient.scaled(Vector3.ONE * size), origin)
        batch.set_instance_transform(index, pose)
        var custom := Color(0.0, 0.0, 0.0, 0.0)
        if batch.use_custom_data:
            var motor := parent.motion.motor(key, fixture)
            custom.r = parent.motion.column(motor) + 1
            custom.g = motor + 1
            batch.set_instance_custom_data(index, custom)
        parent.register(key, batch, index, pose, Vector3(p[0], p[1], p[2]), custom)
        var box := pose * local
        bounds = box if index == 0 else bounds.merge(box)
    batch.custom_aabb = bounds
    var node := MultiMeshInstance3D.new()
    node.name = "JetAssemblies" if key.is_empty() else key
    if batch.use_custom_data:
        node.material_override = parent.motion.materials[key]
        node.extra_cull_margin = 2.0
    if not key.is_empty():
        node.visibility_range_end = (138.0 if key == "jet_curtain" else 320.0) + bounds.size.length() * 0.5
        if key == "jet_curtain":
            node.lod_bias = 0.5
        node.visibility_range_end_margin = 12.0
    node.multimesh = batch
    node.custom_aabb = bounds
    if fixtures.size() > 128 or key == "jet_curtain":
        node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    parent.add_child(node)
