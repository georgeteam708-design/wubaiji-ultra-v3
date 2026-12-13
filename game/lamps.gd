extends MultiMeshInstance3D
## The lens and its halo share the same batch and RGB / lift channels.
var _lamp_slots := PackedInt32Array()
var _lift_slots := PackedInt32Array()
var _rgb: PackedByteArray
var _lift: PackedByteArray
var _strip: ImageTexture
var _last_rgb := PackedByteArray()
var _last_lift := PackedByteArray()
var _last := -1
var _length := 0
var _lift_count := 0
var _origins := PackedVector3Array()
var _spans := PackedVector3Array()

func setup(data: Dictionary) -> void:
    _length = int(data.get("lamp_count", 0))
    _lift_count = int(data.get("lift_count", 0))
    if not _length: return
    _rgb = Marshalls.base64_to_raw(data.lamps)
    _lift = Marshalls.base64_to_raw(data.lifts) if _lift_count else PackedByteArray()
    if _rgb.size()!=data.frame_count*_length*3 or _lift.size()!=data.frame_count*_lift_count:
        push_error("Invalid light track")
        return
    var material := ShaderMaterial.new()
    material.shader = preload("res://water/lamp.gdshader")
    var halo := ShaderMaterial.new()
    halo.shader = preload("res://water/lamp_glow.gdshader")
    material.next_pass = halo
    _strip = ImageTexture.create_from_image(Image.create_empty(_length, 1, false, Image.FORMAT_RGB8))
    material.set_shader_parameter("colors", _strip)
    halo.set_shader_parameter("colors", _strip)
    var lamp := SphereMesh.new()
    lamp.radius=0.17
    lamp.height=0.23
    lamp.radial_segments = 16 if _length <= 64 else 8
    lamp.rings = 7 if _length <= 64 else 3
    lamp.material=material
    cast_shadow=GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    var batch := MultiMesh.new()
    batch.transform_format=MultiMesh.TRANSFORM_3D
    batch.use_colors = false
    batch.mesh=lamp
    batch.instance_count=_length
    var bounds := AABB()
    var first := true
    for dev in data.devices:
        if not dev.has("lamp_index"): continue
        var p := preload("res://assets.gd").vec(dev.position)
        var axis := preload("res://assets.gd").vec(dev.get("lift_axis",[0,1,0]))
        var low := axis * float(dev.get("lift_min_m",0))
        var high := axis * float(dev.get("lift_max_m",0))
        if first:
            bounds = AABB(p + low, Vector3.ZERO)
            first = false
        bounds=bounds.expand(p+low).expand(p+high)
        batch.set_instance_transform(dev.lamp_index,Transform3D(Basis.IDENTITY,p))
        if dev.has("lift_index"):
            _lamp_slots.append(int(dev.lamp_index))
            _lift_slots.append(int(dev.lift_index))
            _origins.append(p + low)
            _spans.append(high-low)
    batch.custom_aabb = bounds.grow(1.4)
    multimesh=batch

func sample(frame: int) -> void:
    if frame == _last or not _strip: return
    var width := _length * 3
    var start := frame * width
    if start < 0 or start + width > _rgb.size(): return
    _last = frame
    # The probe follows the timeline even when the colours hold across frames.
    var colors := _rgb.slice(start, start + width)
    if colors != _last_rgb:
        _last_rgb = colors
        _strip.update(Image.create_from_data(_length, 1, false, Image.FORMAT_RGB8, colors))
    if _lift_slots.is_empty(): return
    var travel := _lift.slice(frame * _lift_count, (frame + 1) * _lift_count)
    if travel == _last_lift: return
    _last_lift = travel
    var batch := multimesh
    for i in _lift_slots.size():
        var amount := travel[_lift_slots[i]] / 255.0
        var p := _origins[i] + _spans[i] * amount
        batch.set_instance_transform(_lamp_slots[i], Transform3D(Basis.IDENTITY, p))
