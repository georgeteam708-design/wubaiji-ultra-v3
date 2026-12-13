extends Node3D
## Placement ghosts only. Layout math and commit retain all poses, including unsampled ones.

const MAX_PREVIEWS := 64
const SURFACE_LAYER := 1 << 19  # Excluded from the mirror by water/basin.gd.


class Part:
    var batch: MultiMesh
    var local: Array[Transform3D] = []
    var bounds: AABB


var _parts: Array[Part] = []
var _poses: Array[Transform3D] = []
var _source_id := 0


func _init() -> void:
    top_level = true
    hide()


func set_source(ghost: Node3D) -> void:
    if is_instance_valid(ghost) and ghost.get_instance_id() == _source_id:
        return
    clear()
    if is_instance_valid(ghost):
        _source_id = ghost.get_instance_id()
        # The supplied world pose replaces the root transform, even for a hidden ghost.
        _collect(ghost, Transform3D.IDENTITY)


func _collect(node: Node, local: Transform3D) -> void:
    if node is MeshInstance3D and node.mesh:
        var part := Part.new()
        part.local.append(local)
        _add_part(node, _surface_mesh(node), part)
    elif node is MultiMeshInstance3D and node.multimesh:
        var source: MultiMesh = node.multimesh
        if source.mesh and source.transform_format == MultiMesh.TRANSFORM_3D:
            var part := Part.new()
            var count := source.visible_instance_count
            if count < 0:
                count = source.instance_count
            # Authored jet arrays retain CPU poses even with the headless renderer.
            var poses: Array = source.get_meta("layout_poses", [])
            for i in count:
                var offset: Transform3D = poses[i] if i < poses.size() else source.get_instance_transform(i)
                part.local.append(local * offset)
            if not part.local.is_empty():
                _add_part(node, source.mesh, part)
    for child in node.get_children():
        if child is Node3D:
            if child.visible:
                _collect(child, local * child.transform)
        else:
            _collect(child, local)


static func _surface_mesh(source: MeshInstance3D) -> Mesh:
    # MultiMesh has no per-surface overrides. Copy only a mesh that actually needs them.
    var mesh := source.mesh
    if not source.material_override:
        for i in source.get_surface_override_material_count():
            var material := source.get_surface_override_material(i)
            if material:
                if mesh == source.mesh:
                    mesh = mesh.duplicate() as Mesh
                mesh.surface_set_material(i, material)
    return mesh


func _add_part(source: GeometryInstance3D, mesh: Mesh, part: Part) -> void:
    var batch := MultiMesh.new()
    batch.transform_format = MultiMesh.TRANSFORM_3D
    batch.mesh = mesh
    batch.instance_count = MAX_PREVIEWS * part.local.size()
    batch.visible_instance_count = 0
    part.batch = batch
    var box := mesh.get_aabb()
    part.bounds = part.local[0] * box
    for i in range(1, part.local.size()):
        part.bounds = part.bounds.merge(part.local[i] * box)
    _parts.append(part)
    var draw := MultiMeshInstance3D.new()
    draw.multimesh = batch
    draw.layers = SURFACE_LAYER
    draw.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    draw.gi_mode = GeometryInstance3D.GI_MODE_DISABLED
    draw.material_override = source.material_override
    draw.material_overlay = source.material_overlay
    draw.transparency = source.transparency
    add_child(draw)


func show_poses(poses: Array[Transform3D]) -> void:
    if poses.is_empty() or _parts.is_empty():
        if not _poses.is_empty():
            for part in _parts:
                part.batch.visible_instance_count = 0
            _poses.clear()
        hide()
        return
    var count := mini(MAX_PREVIEWS, poses.size())
    var changed := count != _poses.size()
    if changed:
        _poses.resize(count)
    var step := float(poses.size() - 1) / maxi(1, count - 1)
    for i in count:
        var pose := poses[roundi(i * step)]
        if changed or _poses[i] != pose:
            changed = true
            _poses[i] = pose
    if changed:
        for part in _parts:
            var bounds := _poses[0] * part.bounds
            var index := 0
            for pose in _poses:
                bounds = bounds.merge(pose * part.bounds)
                for offset in part.local:
                    part.batch.set_instance_transform(index, pose * offset)
                    index += 1
            part.batch.custom_aabb = bounds
            part.batch.visible_instance_count = index
    show()


func clear() -> void:
    hide()
    _source_id = 0
    _poses.clear()
    _parts.clear()
    for child in get_children():
        child.free()
