extends RefCounted
## Set storage flags before allocating instance data. Bounds include shader motion.

static func allocate(mesh: Mesh, count: int) -> MultiMesh:
    var batch := MultiMesh.new()
    batch.transform_format = MultiMesh.TRANSFORM_3D
    batch.use_custom_data = true
    batch.mesh = mesh
    batch.instance_count = count
    return batch


static func attach(parent: Node3D, label: String, batch: MultiMesh, material: ShaderMaterial = null) -> void:
    var node := MultiMeshInstance3D.new()
    node.name = label
    node.multimesh = batch
    node.material_override = material
    node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    parent.add_child(node)
