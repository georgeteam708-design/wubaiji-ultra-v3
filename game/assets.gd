extends RefCounted
## One template per unique file. Duplicates share meshes and materials.
var cache := {}
var missing: Array[String] = []

static func vec(a: Array) -> Vector3:
    return Vector3(a[0], a[1], a[2])

func load_glb(path: String, reuse := true) -> Node3D:
    if cache.has(path):
        return cache[path].duplicate()
    if path in missing:
        return null
    var doc := GLTFDocument.new()
    var state := GLTFState.new()
    state.create_animations = false
    if doc.append_from_file(path, state, 0, path.get_base_dir()) != OK:
        missing.append(path)
        return null
    var model := doc.generate_scene(state) as Node3D
    if model == null:
        missing.append(path)
        return null
    for mesh: MeshInstance3D in model.find_children("*", "MeshInstance3D", true, false):
        if not mesh.mesh:
            continue
        for i in mesh.mesh.get_surface_count():
            var mat := mesh.get_active_material(i) as BaseMaterial3D
            if mat:
                mat.texture_filter = BaseMaterial3D.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS_ANISOTROPIC
    if reuse:
        cache[path] = model
        return model.duplicate()
    return model

func clear() -> void:
    for node in cache.values():
        node.free()
    cache.clear()
    missing.clear()

func populate(parent: Node3D, data: Dictionary, root: String) -> void:
    var counts := {}
    for row in data.models:
        counts[row.path] = counts.get(row.path, 0) + 1
    for row in data.models:
        var path: String = row.path
        if not path.is_absolute_path():
            path = root.path_join(path)
        var node := load_glb(path, counts[row.path] > 1)
        if node:
            parent.add_child(node)
            node.position = vec(row.position)
            node.rotation_degrees = vec(row.rotation_deg)
            node.scale = vec(row.scale)
    for row in data.get("fills", []):
        var light := OmniLight3D.new()
        light.position = vec(row.position)
        light.light_color = Color(row.color[0], row.color[1], row.color[2])
        light.light_energy = row.intensity
        light.omni_range = row.range_m
        parent.add_child(light)
