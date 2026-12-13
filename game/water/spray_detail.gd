extends MultiMeshInstance3D
## One extra draw for the closest emitters. Keep slot IDs and the same launch
## history as the main batch so particles do not jump as the shortlist changes.
const StreamMesh := preload("res://water/stream_mesh.gd")
const RANGE := 26.0
const MAX_SLOTS := 16

var _cells := {}
var _last := Vector3.INF
var _elapsed := 1.0


func register(pose: Transform3D, channels: Color) -> void:
    var cell := Vector3i((pose.origin / RANGE).floor())
    if not _cells.has(cell):
        _cells[cell] = []
    _cells[cell].append([pose, channels])


func setup(material: ShaderMaterial) -> void:
    name = "NearSpray"
    cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    material_override = material
    var pool := MultiMesh.new()
    pool.transform_format = MultiMesh.TRANSFORM_3D
    pool.use_custom_data = true
    pool.instance_count = MAX_SLOTS
    pool.visible_instance_count = 0
    pool.mesh = StreamMesh.make(true, MAX_SLOTS, false, true)
    multimesh = pool


func _process(delta: float) -> void:
    _elapsed += delta
    if _elapsed < 0.12 or not is_visible_in_tree():
        return
    _elapsed = 0.0
    var viewer := get_viewport().get_camera_3d()
    if not viewer:
        return
    var eye := viewer.global_position
    if eye.distance_squared_to(_last) < 0.16:
        return
    _last = eye
    var center := Vector3i((eye / RANGE).floor())
    var picks: Array[Array] = []
    for x in range(-1, 2):
        for y in range(-1, 2):
            for z in range(-1, 2):
                var cell := center + Vector3i(x, y, z)
                if not _cells.has(cell):
                    continue
                for entry: Array in _cells[cell]:
                    var pose: Transform3D = entry[0]
                    var d := eye.distance_squared_to(pose.origin)
                    if d >= RANGE * RANGE:
                        continue
                    var slot := picks.size()
                    while slot > 0 and picks[slot - 1][0] > d:
                        slot -= 1
                    if slot < MAX_SLOTS:
                        picks.insert(slot, [d, entry])
                        if picks.size() > MAX_SLOTS:
                            picks.pop_back()
    for index in picks.size():
        var item: Array = picks[index][1]
        multimesh.set_instance_transform(index, item[0])
        multimesh.set_instance_custom_data(index, item[1])
    multimesh.visible_instance_count = picks.size()
