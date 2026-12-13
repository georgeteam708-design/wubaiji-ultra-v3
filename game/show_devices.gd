extends Node3D
## Render-only stage attachments. The workshop catalogue supplies the equipment
## geometry; the exported timeline is the sole source of colour and motion.

const Models := preload("res://sandbox/models.gd")
const Assets := preload("res://assets.gd")
const Lamps := preload("res://lamps.gd")
const Winches := preload("res://show_devices/winches.gd")
const RGBW := preload("res://show_devices/rgbw.gd")
const STATIC := {
    "laser-point": "laser",
    "video-wall": "wall",
    "video-projector": "projector",
}

var lamps := Lamps.new()
var _hoist: Winches


func setup(data: Dictionary, root: String = "") -> void:
    var models := Models.new()
    models.setup(root)
    var fixed := {}
    var hoists: Array = []
    var ordinary: Array = []
    var luminaires: Array = []
    for device in data.get("devices", []):
        if device.get("family") == "lift_luminaire" and device.has("lift_index") and device.has("lamp_index"):
            hoists.append(device)
        else:
            ordinary.append(device)
            if device.get("family") == "luminaire" and device.has("lamp_index"):
                luminaires.append(device)
        if device.get("family") == "pump":
            _group(fixed, "pump", device)
    for point in data.get("visuals", []):
        if point.get("visible", true) and STATIC.has(point.get("role")):
            _group(fixed, STATIC[point.role], point)
    for key: String in fixed:
        var mesh := _equipment_mesh(models, key)
        if mesh:
            add_child(_static_batch(key, mesh, fixed[key]))
    if not hoists.is_empty():
        var rig := _equipment_mesh(models, "light_winch")
        if rig:
            _hoist = Winches.new()
            if not _hoist.prepare(data, hoists, rig):
                _hoist.free()
                _hoist = null
    var housing: Mesh
    if not luminaires.is_empty():
        housing = _equipment_mesh(models, "light_rgbw")
    models.clear()
    add_child(lamps)
    if not _hoist:
        lamps.setup(data)
        _waterline(data, housing, luminaires, 0)
        return
    # Preserve original lamp_index addressing, including interleaved colours.
    # Lamps owns the one RGB texture. The lift stream is consumed by the GPU
    # exactly once. Static RGBW lenses read the same strip by original slot.
    var regular := data.duplicate(false)
    regular.devices = ordinary
    regular.lift_count = 0
    regular.lifts = ""
    lamps.setup(regular)
    if not lamps.multimesh:
        _hoist.free()
        _hoist = null
        return
    _waterline(data, housing, luminaires, hoists.size())
    _hoist.attach_colors(lamps.multimesh.mesh.material.get_shader_parameter("colors"))
    add_child(_hoist)
    if hoists.size() == int(data.lamp_count):
        lamps.hide()
    else:
        # The reserved slots have no primitive area. Do not move them offstage
        # or overwrite their colour indices with the indices of other lamps.
        for row in hoists:
            var anchor := Assets.vec(row.position)
            lamps.multimesh.set_instance_transform(row.lamp_index, Transform3D(Basis.IDENTITY.scaled(Vector3.ZERO), anchor))


func _waterline(data: Dictionary, housing: Mesh, rows: Array, moving: int) -> void:
    if not lamps.multimesh:
        return
    var lens: ShaderMaterial = lamps.multimesh.mesh.material
    var halo := lens.next_pass as ShaderMaterial
    var water_y := float(data.get("water_y", -0.02))
    lens.set_shader_parameter("water_y", water_y)
    halo.set_shader_parameter("water_y", water_y)
    # Refract the submerged housing with the opaque pass. Scatter its light
    # across the transparent surface (-110) before airborne particles (0).
    halo.render_priority = -92
    lamps.multimesh.custom_aabb = lamps.multimesh.custom_aabb.grow(6.0)
    # The original sphere still drives the screen-space halo. Its opaque
    # surface is replaced by the catalogue body and its separate diffuser.
    if housing and rows.size() + moving == lamps.multimesh.instance_count:
        if RGBW.install(self, housing, rows, lens.get_shader_parameter("colors"), water_y):
            lamps.material_override = halo


func sample(frame: int) -> void:
    lamps.sample(frame)
    if _hoist:
        _hoist.sample(frame)


func _group(groups: Dictionary, key: String, row: Dictionary) -> void:
    if not groups.has(key):
        groups[key] = []
    groups[key].append(row)


func _equipment_mesh(models: Models, key: String) -> Mesh:
    if not models.has_item(key):
        return null
    var assembly := models.instantiate_item(key)
    if not assembly:
        return null
    var nodes := assembly.find_children("*", "MeshInstance3D", true, false)
    var mesh: Mesh
    if nodes.size() == 1:
        mesh = nodes[0].mesh
    assembly.free()
    return mesh


func _static_batch(key: String, mesh: Mesh, rows: Array) -> MultiMeshInstance3D:
    var batch := MultiMesh.new()
    batch.transform_format = MultiMesh.TRANSFORM_3D
    batch.mesh = mesh
    batch.instance_count = rows.size()
    var local := mesh.get_aabb()
    var bounds := AABB()
    for i in rows.size():
        var row: Dictionary = rows[i]
        var pose := Basis.from_euler(Assets.vec(row.get("rotation_deg", [0,0,0])) * (PI / 180))
        var origin := Assets.vec(row.get("model_position", row.position))
        var transform_m := Transform3D(pose.scaled(Vector3.ONE * float(row.get("model_scale", 1.0))), origin)
        var extent := transform_m * local
        bounds = extent if i == 0 else bounds.merge(extent)
        batch.set_instance_transform(i, transform_m)
    batch.custom_aabb = bounds
    var node := MultiMeshInstance3D.new()
    node.name = key
    node.multimesh = batch
    node.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    return node
