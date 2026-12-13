extends RefCounted
## One cache per workshop biome. Never retain the detached import or a placed node.

const WIND := preload("res://sandbox/tree_wind.gdshader")
const SURFACES := ["Maple bark", "Maple foliage"]
const SWAY_LIMIT := 0.14
const SIZE_TOLERANCE := 0.2

var _paths: Array[NodePath] = []
var _wind: Array[ShaderMaterial] = []
var _reduced: Array[Mesh] = []
var _bounds: AABB
var _picker: TriangleMesh
var _proxies: Array[TriangleMesh] = []
var _task := -1


static func _parts(root: Node3D) -> Array[MeshInstance3D]:
    var found: Dictionary[String, MeshInstance3D] = {}
    for part: MeshInstance3D in root.find_children("*", "MeshInstance3D", true, false):
        if part.name == &"BiomeTrim":
            continue
        var mesh := part.mesh as ArrayMesh
        if not mesh or mesh.get_surface_count() != 1 or part.skin or mesh.get_blend_shape_count():
            return []
        var source := mesh.surface_get_material(0) as BaseMaterial3D
        if not source or source.resource_name not in SURFACES or found.has(source.resource_name) \
                or source.transparency != BaseMaterial3D.TRANSPARENCY_DISABLED \
                or source.cull_mode != BaseMaterial3D.CULL_BACK or source.albedo_texture \
                or not (mesh.surface_get_format(0) & Mesh.ARRAY_FORMAT_COLOR):
            return []
        var node: Node3D = part
        while node:
            if not node.transform.is_equal_approx(Transform3D.IDENTITY):
                return []
            node = node.get_parent() as Node3D
        found[source.resource_name] = part
    if found.size() != SURFACES.size():
        return []
    return [found[SURFACES[0]], found[SURFACES[1]]]


static func _material(part: MeshInstance3D, height: float) -> ShaderMaterial:
    var source := part.get_active_material(0) as BaseMaterial3D
    var mesh := part.mesh as ArrayMesh
    var mat := ShaderMaterial.new()
    mat.shader = WIND
    mat.set_shader_parameter(&"foliage", mesh.surface_get_material(0).resource_name == "Maple foliage")
    mat.set_shader_parameter(&"leaf_uv", (mesh.surface_get_format(0) & Mesh.ARRAY_FORMAT_TEX_UV) != 0)
    mat.set_shader_parameter(&"inverse_height", 1.0 / height)
    mat.set_shader_parameter(&"sway_limit", SWAY_LIMIT)
    mat.set_shader_parameter(&"tint", source.albedo_color)
    mat.set_shader_parameter(&"roughness", source.roughness)
    mat.set_shader_parameter(&"metallic", source.metallic)
    if source.backlight_enabled:
        mat.set_shader_parameter(&"backlight_tint", source.backlight)
    if source.emission_enabled:
        mat.set_shader_parameter(&"glow", source.emission)
        mat.set_shader_parameter(&"glow_energy", source.emission_energy_multiplier)
    return mat


func setup(body: Node3D, load_low: Callable) -> void:
    var high := _parts(body)
    if high.is_empty():
        return
    _bounds = high[0].get_aabb().merge(high[1].get_aabb())
    if not _bounds.has_volume() or _bounds.end.y <= 0.0:
        return
    for part in high:
        _paths.append(body.get_path_to(part))
        _wind.append(_material(part, _bounds.end.y))
    var source: Node3D = load_low.call()
    if source:
        _match(high, _parts(source))
        source.free()
    # Visibility range uses the AABB centre. Switch trunk and canopy together.
    _bounds = _bounds.grow(SWAY_LIMIT)


func _match(high: Array[MeshInstance3D], low: Array[MeshInstance3D]) -> void:
    if low.is_empty() or low[0].name != high[0].name or low[1].name != high[1].name:
        return
    var box := low[0].get_aabb().merge(low[1].get_aabb())
    if not box.has_volume() or box.get_center().distance_to(_bounds.get_center()) > SIZE_TOLERANCE \
            or (box.size - _bounds.size).abs().length() > SIZE_TOLERANCE:
        return
    _bounds = _bounds.merge(box)
    for part in low:
        _reduced.append(part.mesh)


func preview(body: Node3D) -> void:
    for i in _reduced.size():
        var part := body.get_node(_paths[i]) as MeshInstance3D
        var finish := part.get_active_material(0)
        part.mesh = _reduced[i]
        part.set_surface_override_material(0, finish)


static func _compile(picker: TriangleMesh, arrays: Array) -> void:
    var faces := PackedVector3Array()
    for surface: Array in arrays:
        var vertices: PackedVector3Array = surface[0]
        if surface[1] == null:
            faces.append_array(vertices)
            continue
        var indices: PackedInt32Array = surface[1]
        var offset := faces.size()
        faces.resize(offset + indices.size())
        for i in indices.size():
            faces[offset + i] = vertices[indices[i]]
    picker.create_from_faces(faces)


func place(body: Node3D) -> Array[MeshInstance3D]:
    var pairs: Array[MeshInstance3D] = []
    if not _picker and not _paths.is_empty():
        var surfaces := []
        for path in _paths:
            var part := body.get_node(path) as MeshInstance3D
            # Mesh.get_faces() would already build a synchronous BVH on the main thread.
            var data := part.mesh.surface_get_arrays(0)
            surfaces.append([data[Mesh.ARRAY_VERTEX], data[Mesh.ARRAY_INDEX]])
        # No scene node, mesh resource or renderer operations on the worker.
        _picker = TriangleMesh.new()
        _task = WorkerThreadPool.add_task(_compile.bind(_picker, surfaces), false, "Maple picking")
    for i in _paths.size():
        var high := body.get_node(_paths[i]) as MeshInstance3D
        high.custom_aabb = _bounds
        high.set_surface_override_material(0, _wind[i])
        if _reduced.is_empty():
            continue
        var low := MeshInstance3D.new()
        low.mesh = _reduced[i]
        low.custom_aabb = _bounds
        low.set_surface_override_material(0, _wind[i])
        body.add_child(low)
        pairs.append(high)
        pairs.append(low)
    return pairs


func hit(origin: Vector3, direction: Vector3, box_hit: Vector3) -> Variant:
    if not _picker:
        return box_hit
    if _task >= 0 and WorkerThreadPool.is_task_completed(_task):
        WorkerThreadPool.wait_for_task_completion(_task)
        _task = -1
    # The cheap solid proxy also covers a click in the first frame of placement.
    var far := origin.distance_to(_bounds.get_center()) > _bounds.get_longest_axis_size() * 6.0
    if (_task >= 0 or far) and not _reduced.is_empty():
        if _proxies.is_empty():
            for mesh in _reduced:
                _proxies.append(mesh.generate_triangle_mesh())
        var nearest: Variant = null
        for shape in _proxies:
            var point: Variant = shape.intersect_ray(origin, direction).get("position")
            if point != null and (nearest == null or origin.distance_squared_to(point) < origin.distance_squared_to(nearest)):
                nearest = point
        return nearest
    if _task >= 0:
        return box_hit
    return _picker.intersect_ray(origin, direction).get("position")


func _notification(what: int) -> void:
    if what == NOTIFICATION_PREDELETE and _task >= 0:
        WorkerThreadPool.wait_for_task_completion(_task)
