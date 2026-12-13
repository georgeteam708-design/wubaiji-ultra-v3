extends RefCounted
## One template per unique file. Duplicates share meshes and materials.
var cache := {}
var missing: Array[String] = []

# Scene instances receive their own overrides, weather and habitat children.
# Only the two most recent packaged venues share the original GLB resources.
const WORLD_HANDOFF := &"_stage_venue"
const Living := preload("res://living_world.gd")
var _world_dir := ""
var _worlds := {}
var _tree: SceneTree

static func vec(a: Array) -> Vector3:
    return Vector3(a[0], a[1], a[2])

func load_glb(path: String, reuse := true) -> Node3D:
    if cache.has(path):
        return cache[path].duplicate()
    if path in missing:
        return null
    var venue := not reuse and not _world_dir.is_empty() and path.get_base_dir() == _world_dir \
        and path.get_extension() == "glb" and path.get_file().get_basename() in Living.WORLDS
    var modified := FileAccess.get_modified_time(path) if venue else 0
    if venue and _worlds.has(path):
        var entry: Dictionary = _worlds[path]
        _worlds.erase(path)
        if modified and entry.modified == modified:
            _worlds[path] = entry
            return _venue_instance(entry.scene.instantiate())
    # Evict before decoding a third venue, while the live stage still owns
    # its meshes. Never keep three sets of textures during import.
    if venue and _worlds.size() >= 2:
        _worlds.erase(_worlds.keys().front())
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
    if modified:
        # Pack before the caller fits the terrain or installs material overrides.
        var scene := PackedScene.new()
        if scene.pack(model) == OK:
            _worlds[path] = {"modified": modified, "scene": scene}
            return _venue_instance(model)
    return model

static func _venue_instance(model: Node3D) -> Node3D:
    model.tree_exiting.connect(_hold_overrides.bind(model))
    return model

static func _hold_overrides(model: Node3D) -> void:
    # With shared meshes Godot can still query overrides while deleting sibling
    # surfaces. Keep those materials alive until the root has freed its children.
    var overrides: Array[Material] = []
    for part: MeshInstance3D in model.find_children("*", "MeshInstance3D", true, false):
        for i in part.get_surface_override_material_count():
            var material := part.get_surface_override_material(i)
            if material:
                overrides.append(material)
    model.set_meta(&"_venue_overrides", overrides)

func clear() -> void:
    # The studio reloads the scene for a project change. Carry only its latest
    # venue through that reload, never the project's models or light textures.
    if is_instance_valid(_tree) and _tree.has_meta("stage_transfer") and not _worlds.is_empty():
        var last: String = _worlds.keys().back()
        _tree.set_meta(WORLD_HANDOFF, {last: _worlds[last]})
        # Invalid incoming projects can exit _ready before calling populate.
        _tree.scene_changed.connect(_tree.remove_meta.bind(WORLD_HANDOFF), CONNECT_ONE_SHOT)
    _tree = null
    _world_dir = ""
    _worlds.clear()
    for node in cache.values():
        node.free()
    cache.clear()
    missing.clear()

func populate(parent: Node3D, data: Dictionary, root: String) -> void:
    _tree = parent.get_tree() if parent.is_inside_tree() else null
    if _tree and _tree.has_meta(WORLD_HANDOFF):
        _worlds = _tree.get_meta(WORLD_HANDOFF)
        _tree.remove_meta(WORLD_HANDOFF)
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
    _world_dir = root.path_join("worlds")
    for row in data.get("fills", []):
        var light := OmniLight3D.new()
        light.position = vec(row.position)
        light.light_color = Color(row.color[0], row.color[1], row.color[2])
        light.light_energy = row.intensity
        light.omni_range = row.range_m
        parent.add_child(light)
