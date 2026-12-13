extends MultiMeshInstance3D
## Meter-scale authored_winch_tube_v1, medium. The workshop floors each mesh
## before writing its GLB. Undo that translation around the installation datum.

const Assets := preload("res://assets.gd")
const SURFACE := preload("res://show_devices/winch.gdshader")
const BIND_FLOOR := -0.962

var _lift: PackedByteArray
var _count := 0
var _last := -1
var _travel: ImageTexture
var _surfaces: Array[ShaderMaterial] = []


func prepare(data: Dictionary, rows: Array, rig: Mesh) -> bool:
    _count = int(data.get("lift_count", 0))
    if _count <= 0 or _count != rows.size():
        return false
    _lift = Marshalls.base64_to_raw(data.lifts)
    if _lift.size() != data.frame_count * _count:
        return false
    _travel = ImageTexture.create_from_image(Image.create_empty(_count, 1, false, Image.FORMAT_R8))
    var lens_count := 0
    for i in rig.get_surface_count():
        var finish := rig.surface_get_material(i) as BaseMaterial3D
        if not finish:
            return false
        var diffuser := finish.resource_name.begins_with("Reflective lens preview")
        if diffuser:
            lens_count += 1
        var coating := ShaderMaterial.new()
        coating.shader = SURFACE
        coating.set_shader_parameter("travel", _travel)
        coating.set_shader_parameter("diffuser", diffuser)
        coating.set_shader_parameter("metal", finish.metallic)
        coating.set_shader_parameter("rough", finish.roughness)
        coating.set_shader_parameter("bind_floor", BIND_FLOOR)
        rig.surface_set_material(i, coating)
        _surfaces.append(coating)
    if lens_count != 1:
        return false
    var batch := MultiMesh.new()
    batch.transform_format = MultiMesh.TRANSFORM_3D
    batch.use_custom_data = true
    batch.mesh = rig
    batch.instance_count = rows.size()
    var bounds := AABB()
    for i in rows.size():
        var device: Dictionary = rows[i]
        var origin := Assets.vec(device.position)
        var pose := Basis.from_euler(Assets.vec(device.rotation_deg) * (PI / 180.0))
        var axis := Assets.vec(device.lift_axis).normalized()
        # This catalogue model pays out in local -Y. Leave other mounting
        # conventions to the original position trace, preserving its axis.
        if not axis.is_equal_approx(-pose.y):
            return false
        var low := float(device.lift_min_m)
        var high := float(device.lift_max_m)
        if low < 0.0 or high < low or int(device.lift_index) < 0 or int(device.lift_index) >= _count:
            return false
        var payload := Color(device.lamp_index, device.lift_index, low, high)
        batch.set_instance_custom_data(i, payload)
        batch.set_instance_transform(i, Transform3D(pose, origin))
        if i == 0:
            bounds = AABB(origin, Vector3.ZERO)
        bounds = bounds.expand(origin).expand(origin + axis * (high - BIND_FLOOR))
    batch.custom_aabb = bounds.grow(0.4)
    name = "WinchTubes"
    multimesh = batch
    cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    return true


func attach_colors(colors: ImageTexture) -> void:
    for surface in _surfaces:
        surface.set_shader_parameter("colors", colors)


func sample(frame: int) -> void:
    var start := frame * _count
    if frame == _last or start < 0 or start + _count > _lift.size():
        return
    _last = frame
    _travel.update(Image.create_from_data(_count, 1, false, Image.FORMAT_R8, _lift.slice(start, start + _count)))
