extends RefCounted
## Rigid bindings for the two-axis outer and inner yokes. Both LODs share a
## single material per instrument. The water history owns the direction texture.
const Assets := preload("res://assets.gd")
const Steel := preload("res://water/nozzle.gdshader")
const NODE_CAP := 32
const MODELS := ["jet_dual_rig", "jet_duckbill", "jet_phoenix", "jet_oase"]

var materials := {}
var _arms := {}
var axes: Texture2D
var _samples: Texture2D
var _columns := PackedInt32Array()


func configure(streams: ShaderMaterial) -> void:
    axes = streams.get_shader_parameter("axes") as Texture2D
    _samples = streams.get_shader_parameter("launches") as Texture2D
    if axes:
        _columns.resize(axes.get_width())
        _columns.fill(-1)


func bind_column(motor_index: int, slot: int) -> void:
    if motor_index >= 0 and motor_index < _columns.size():
        _columns[motor_index] = slot


func column(motor_index: int) -> int:
    return _columns[motor_index] if _samples and motor_index >= 0 else -1


func choose(directory: String, key: String) -> String:
    var live := directory.path_join("live")
    if key == "jet_air_rig" and FileAccess.file_exists(live.path_join("airburst_cap.glb")):
        return live
    if key not in MODELS:
        return directory
    var motion := directory.path_join("motion")
    var path := motion.path_join(key + ".json")
    if not FileAccess.file_exists(path) or not FileAccess.file_exists(motion.path_join(key + ".glb")):
        return directory
    var data = JSON.parse_string(FileAccess.get_file_as_string(path))
    if not data is Dictionary or data.get("schema", 0) != 1:
        return directory
    if axes:
        _bind(key, data)
    return motion


func _bind(key: String, data: Dictionary) -> void:
    var joints := PackedVector4Array()
    joints.resize(NODE_CAP)
    var followers := {}
    var hub := Vector3.ZERO
    for node: Dictionary in data.nodes:
        if node.get("control_semantic") == "motor_y_rad":
            hub = Assets.vec(node.pivot_bind)
            break
    for link: Dictionary in data.get("frame_follow", []):
        followers[int(link.node_id)] = link
    for node: Dictionary in data.nodes:
        var id := int(node.node_id)
        if id <= 0 or id >= NODE_CAP:
            continue
        var semantic: String = node.get("control_semantic", "")
        var driver := 0
        var pivot := Vector3.ZERO
        if semantic == "motor_x_rad":
            driver = 1
            pivot = Assets.vec(node.pivot_bind)
        elif semantic == "motor_y_rad" or semantic == "device_z_rad":
            # A direction vector provides no independent axial roll. Carry
            # the slot with its parent, without fabricating a third angle.
            driver = 2
            pivot = hub
        elif id == 3 and data.get("hose_weights", false):
            driver = 3
            pivot = hub
        elif followers.has(id):
            var link: Dictionary = followers[id]
            driver = int(link.driver_node_id)
            pivot = Assets.vec(link.target_pivot_bind)
        joints[id] = Vector4(pivot.x, pivot.y, pivot.z, driver)
    var arms := PackedFloat32Array()
    for lamp: Dictionary in data.lamps:
        var mount := joints[int(lamp.mount_node_id)]
        var center := Assets.vec(lamp.lens_center_bind)
        arms.append(center.y - mount.y if mount.w > 0.0 else 0.0)
    var material := ShaderMaterial.new()
    material.shader = Steel
    material.set_shader_parameter("articulated", true)
    material.set_shader_parameter("axes", axes)
    material.set_shader_parameter("launches", _samples)
    material.set_shader_parameter("linkage", joints)
    materials[key] = material
    _arms[key] = arms


func motor(key: String, fixture: Dictionary) -> int:
    if not materials.has(key):
        return -1
    var index := int(fixture.get("direction_index", -1))
    return index if index >= 0 and index < axes.get_width() else -1


func arm(key: String, index: int) -> float:
    var lengths: PackedFloat32Array = _arms[key]
    return lengths[index] if index < lengths.size() else 0.0


func set_row(row: int) -> void:
    for key: String in materials:
        materials[key].set_shader_parameter("row", row)
