extends RefCounted
## Rigid bindings for the two-axis outer and inner yokes. Both LODs share a
## single material per instrument. The water history owns the direction texture.
const Assets := preload("res://assets.gd")
const Steel := preload("res://water/nozzle.gdshader")
const NODE_CAP := 32
const MODELS := ["jet_dual_rig", "jet_duckbill", "jet_phoenix", "jet_oase"]

var materials := {}
# The rings share a single MultiMesh across all models. Their local origins
# are individual lenses, whereas body vertices are in model bind space.
var ring_joints := PackedVector4Array()
var ring_material: ShaderMaterial
var _ring_slots := {}
var _ring_offsets := PackedVector4Array()
var _park_texture: Texture2D
var _parked := false
var axes: Texture2D
var _samples: Texture2D
var _columns := PackedInt32Array()


func configure(streams: ShaderMaterial) -> void:
    ring_joints.resize(NODE_CAP)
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
    var lamp_nodes := 0
    var hub := Vector3.ZERO
    for node: Dictionary in data.nodes:
        if node.get("control_semantic") == "motor_y_rad":
            hub = Assets.vec(node.pivot_bind)
            break
    for link: Dictionary in data.get("frame_follow", []):
        followers[int(link.node_id)] = link
    for node: Dictionary in data.nodes:
        var id := int(node.node_id)
        if id <= 0 or id >= NODE_CAP or node.get("kind", "") == "fixed":
            continue
        var semantic: String = node.get("control_semantic", "")
        var driver := 0
        var pivot := Vector3.ZERO
        if semantic == "motor_x_rad":
            driver = 1
            pivot = Assets.vec(node.pivot_bind)
        elif semantic == "motor_y_rad" or semantic == "device_z_rad":
            # The slot rotates about the outlet line through the inner hub.
            # Only this child gets roll. Lamps and yokes follow their parents.
            driver = 4 if semantic == "device_z_rad" else 2
            pivot = hub
        elif id == 3 and data.get("hose_weights", false):
            driver = 3
            pivot = hub
        elif followers.has(id):
            var link: Dictionary = followers[id]
            driver = int(link.driver_node_id)
            pivot = Assets.vec(link.target_pivot_bind)
            lamp_nodes |= 1 << id
        joints[id] = Vector4(pivot.x, pivot.y, pivot.z, driver)
    var slots := PackedInt32Array()
    # The seal, reflector and chips share a mount on both mesh levels.
    # Keep the origin in bind space so it tracks the yoke without another pose upload.
    var optics := PackedVector4Array()
    optics.resize(NODE_CAP)
    for lamp: Dictionary in data.lamps:
        var id := int(lamp.get("mount_node_id", 0))
        if id <= 0 or id >= NODE_CAP:
            slots.append(-1)
            continue
        var mount := joints[id]
        var center := Assets.vec(lamp.lens_center_bind)
        optics[id] = Vector4(center.x, center.y, center.z, lamp.get("source_radius_reference", 0.0))
        if mount.w != 1.0 and mount.w != 2.0:
            slots.append(-1)
            continue
        var offset := Vector3(mount.x, mount.y, mount.z) - center
        var joint := Vector4(offset.x, offset.y, offset.z, mount.w)
        var slot := -1
        if _ring_offsets.size() < NODE_CAP:
            slot = _ring_offsets.size()
            _ring_offsets.append(joint)
        slots.append(slot)
    var material := ShaderMaterial.new()
    material.shader = Steel
    material.set_shader_parameter("articulated", true)
    material.set_shader_parameter("axes", axes)
    material.set_shader_parameter("launches", _samples)
    material.set_shader_parameter("linkage", joints)
    material.set_shader_parameter("lens_optics", optics)
    material.set_shader_parameter("lamp_nodes", lamp_nodes)
    materials[key] = material
    _ring_slots[key] = slots


func motor(key: String, fixture: Dictionary) -> int:
    if not materials.has(key):
        return -1
    var index := int(fixture.get("direction_index", -1))
    return index if index >= 0 and index < axes.get_width() else -1


func follows_lamps(key: String, fixture: Dictionary) -> bool:
    var mode: String = fixture.get("lamp_mount", "sleeve" if key == "jet_oase" else "fixed")
    return mode == "sleeve" or mode == "frame"


func body_custom(key: String, fixture: Dictionary) -> Color:
    var drive := motor(key, fixture)
    return Color(column(drive) + 1, drive + 1, 1.0 if follows_lamps(key, fixture) else 0.0, 0)


func ring_custom(key: String, j: int, index: int, motor_index: int, model_to_ring: float,
        follows: bool = true) -> Color:
    if motor_index < 0 or not _ring_slots.has(key):
        return Color(index, 0, 0, 0)
    var slots: PackedInt32Array = _ring_slots[key]
    var slot := slots[j] if j < slots.size() else -1
    var seal := 1.0 if column(motor_index) >= 0 else 0.0
    if slot < 0 or not follows:
        # Keep the motor index for the shutdown dimmer, without rotating the lamp.
        return Color(index, -motor_index - 1, 0, seal)
    if ring_joints[slot].w == 0.0:
        var lever := _ring_offsets[slot]
        ring_joints[slot] = Vector4(lever.x * model_to_ring, lever.y * model_to_ring,
            lever.z * model_to_ring, lever.w)
    return Color(index, motor_index + 1, slot, seal)


func set_park(poses: Texture2D, active: bool) -> void:
    # The driver updates the same texture in place. Neither the lens table nor
    # a running water stream is necessary to park a dry installation.
    var enabled := active and poses != null
    var texture := poses if enabled else null
    if _parked == enabled and _park_texture == texture:
        return
    _parked = enabled
    _park_texture = texture
    for material: ShaderMaterial in materials.values():
        _set_park_material(material)
    if ring_material:
        _set_park_material(ring_material)


func _set_park_material(material: ShaderMaterial) -> void:
    material.set_shader_parameter("park_axes", _park_texture)
    material.set_shader_parameter("parked", _parked)


func set_row(row: int) -> void:
    for key: String in materials:
        materials[key].set_shader_parameter("row", row)
