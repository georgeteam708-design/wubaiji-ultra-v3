extends Node3D
## Upgrade individual heads within reach of the camera. Record positions once
## during assembly, and never re-scan the entire show to decide which heads.
const CELL := 12.0
const PRELOAD_DISTANCE := 11.5
const DETAIL_DISTANCE := 7.5
const MAX_HEADS := 12
const MAX_TRIANGLES := 260000

class Seat:
    var body: MultiMesh
    var index: int
    var pose: Transform3D
    var point: Vector3
    var custom: Color
    var key: String
    var range_sq: float
    var score: float

var motion := preload("res://water/rig_motion.gd").new()
var library := {}
var cache := {}
var decoder: Callable
var upload: Callable
var _worker: Thread
var _loading := ""
var _cells := {}
var _near := {}
var _batches := {}
var _previous := Vector3.INF
var _facing := Vector3.ZERO
var _time := 0.0
var _pending := false


func _ready() -> void:
    set_process(not _cells.is_empty())


func register(key: String, body: MultiMesh, index: int, pose: Transform3D, outlet: Vector3, custom: Color) -> void:
    if not library.has(key):
        return
    var seat := Seat.new()
    seat.body = body
    seat.index = index
    seat.pose = pose
    seat.custom = custom
    seat.point = outlet
    seat.key = key
    var cell := Vector3i((outlet / CELL).floor())
    if not _cells.has(cell):
        _cells[cell] = []
    _cells[cell].append(seat)


func _exit_tree() -> void:
    if _worker:
        _worker.wait_to_finish()
        _worker = null


func _collect() -> void:
    if _worker and not _worker.is_alive():
        var data: Array = _worker.wait_to_finish()
        _worker = null
        cache[_loading] = upload.call(data)
        _pending = true
        _time = 0.12


func _process(delta: float) -> void:
    _collect()
    _time += delta
    if _time < 0.12 or not is_visible_in_tree():
        return
    _time = 0.0
    var eye := get_viewport().get_camera_3d()
    if not eye:
        return
    var p := to_local(eye.global_position)
    var facing := -(global_basis.inverse() * eye.global_basis.z).normalized()
    if not _pending and p.distance_squared_to(_previous) < 0.04 and facing.dot(_facing) > 0.999:
        return
    _previous = p
    _facing = facing
    _promote(p)


func _promote(p: Vector3) -> void:
    var candidates: Array[Seat] = []
    var center := Vector3i((p / CELL).floor())
    for x in range(-1, 2):
        for y in range(-1, 2):
            for z in range(-1, 2):
                var cell := center + Vector3i(x, y, z)
                if not _cells.has(cell):
                    continue
                for seat: Seat in _cells[cell]:
                    var offset := seat.point - p
                    seat.range_sq = offset.length_squared()
                    if seat.range_sq >= PRELOAD_DISTANCE * PRELOAD_DISTANCE:
                        continue
                    # Prioritise the equipment under inspection. Devices just
                    # behind the camera must not consume its triangle budget.
                    var depth := offset.dot(_facing)
                    if depth < -0.5:
                        continue
                    var lateral_sq := maxf(0.0, seat.range_sq - depth * depth)
                    seat.score = seat.range_sq + lateral_sq * 5.0
                    if _near.has(seat):
                        seat.score *= 0.88
                        seat.range_sq *= 0.86
                    candidates.append(seat)
    candidates.sort_custom(func(a: Seat, b: Seat) -> bool: return a.score < b.score)
    var next := {}
    var budget := MAX_TRIANGLES

    _pending = false
    for seat in candidates:
        if next.size() >= MAX_HEADS:
            break
        var id := "detail/" + seat.key
        if not cache.has(id):
            # Only CPU arrays are decoded in the background. At most one
            # worker per assembly, and all GPU uploads stay on the main thread.
            if not _worker:
                _loading = id
                _worker = Thread.new()
                if _worker.start(decoder.bind(library[seat.key]), Thread.PRIORITY_LOW) != OK:
                    _worker = null
                    cache[id] = null
            continue
        var mesh: Mesh = cache[id]
        if not mesh or seat.range_sq > DETAIL_DISTANCE * DETAIL_DISTANCE:
            continue
        var cost := int(mesh.get_meta("triangles"))
        if cost > budget:
            continue
        budget -= cost
        next[seat] = mesh
    if next == _near:
        return
    for seat: Seat in _near:
        if not next.has(seat):
            seat.body.set_instance_transform(seat.index, seat.pose)
    var groups := {}
    for seat: Seat in next:
        if not _near.has(seat):
            # Keep the original order and its explicit bounds. Collapse only
            # the promoted instance, without a singular inverse-transpose.
            var hidden := Transform3D(seat.pose.basis.scaled(Vector3.ONE * 0.00001), seat.pose.origin)
            seat.body.set_instance_transform(seat.index, hidden)
        if not groups.has(seat.key):
            groups[seat.key] = []
        groups[seat.key].append(seat)
    for key: String in _batches:
        if not groups.has(key):
            _batches[key].visible = false
    for key: String in groups:
        _display(key, cache["detail/" + key], groups[key])
    _near = next


func _display(key: String, mesh: Mesh, poses: Array) -> void:
    if not _batches.has(key):
        var instance := MultiMeshInstance3D.new()
        instance.name = "Detail_" + key
        var batch := MultiMesh.new()
        batch.transform_format = MultiMesh.TRANSFORM_3D
        batch.mesh = mesh
        if motion.materials.has(key):
            batch.use_custom_data = true
            instance.material_override = motion.materials[key]
            instance.extra_cull_margin = 2.0
        batch.instance_count = MAX_HEADS
        instance.multimesh = batch
        add_child(instance)
        _batches[key] = instance
    var node: MultiMeshInstance3D = _batches[key]
    node.multimesh.visible_instance_count = poses.size()
    var bounds := AABB()
    var local := mesh.get_aabb()
    for index in poses.size():
        var seat: Seat = poses[index]
        var pose := seat.pose
        node.multimesh.set_instance_transform(index, pose)
        if node.multimesh.use_custom_data:
            node.multimesh.set_instance_custom_data(index, seat.custom)
        var box := pose * local
        bounds = box if index == 0 else bounds.merge(box)
    node.custom_aabb = bounds
    node.visible = true
