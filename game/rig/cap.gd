extends MultiMeshInstance3D
## Single pivot-local mesh for the four-lamp airburst. Only the preview follows
## the water byte. Neither the sampled pressure nor the programme is modified.
const Nozzle := preload("res://water/nozzle.gd")
const Assets := preload("res://assets.gd")
const Pulses := preload("res://water/pulses.gd")
const SHOT := Pulses.DEFAULT_SHOT
const REFILL := 0.30
const MAX_STEP := 0.50
const WATER := preload("res://rig/cap_water.gdshader")

var _slots := PackedInt32Array()
var _timings := PackedVector2Array()
var _rest: Array[Transform3D] = []
var _throats: Array[Transform3D] = []
var _phase := PackedFloat32Array()
var _until := PackedFloat64Array()
var _held := PackedFloat32Array()
var _wet := PackedByteArray()
var _jets: MultiMesh
var _last := -1.0


func setup(fixtures: Array, content_root: String) -> void:
    var path := content_root.path_join("equipment/live")
    var file := path.path_join("airburst_cap.glb")
    if not FileAccess.file_exists(file) or not FileAccess.file_exists(path.path_join("pin.json")):
        return
    var value: Variant = JSON.parse_string(FileAccess.get_file_as_string(path.path_join("pin.json")))
    if not value is Array or value.size() != 3:
        return
    var pin := Assets.vec(value)
    var length := -pin.y - 0.0205
    if not pin.is_finite() or length <= 0:
        return
    var bounds := AABB()
    for i in fixtures.size():
        var row: Dictionary = fixtures[i]
        if row.get("equipment_id", Nozzle.FAMILY.get(row.get("family", ""), "")) != "jet_air_rig":
            continue
        var outlet := Assets.vec(row.position)
        var basis := Basis.from_euler(Assets.vec(row.get("rotation_deg", [0,0,0])) * (PI / 180.0))
        var factor := float(row.get("model_scale", 1.0))
        basis = basis.scaled_local(Vector3.ONE * factor)
        var origin := outlet + basis * pin
        var local := AABB(origin,Vector3.ZERO).grow(0.40 * factor)
        bounds = local if _slots.is_empty() else bounds.merge(local)
        _slots.append(i * 4)
        # Unprofiled recordings admit every rising edge. REFILL is then
        # just the hinge return time, not a lockout for the next burst.
        _timings.append(Vector2(Pulses.shot_seconds(row), Pulses.refill_seconds(row, -1.0)))
        _rest.append(Transform3D(basis, origin))
        # The exported launch point is the closed tip. Connect the exposed seat
        # to that same point without changing the solver's launch history.
        var pose := basis.scaled_local(Vector3(0.042, length+0.015, 0.042))
        _throats.append(Transform3D(pose,outlet - basis.y * (length*0.5 - 0.005)))
    if _slots.is_empty():
        return
    var mesh := Nozzle._equipment(file)
    if not mesh:
        return
    name = "AirburstCaps"
    var count := _slots.size()
    _phase.resize(count)
    _until.resize(count)
    _held.resize(count)
    _held.fill(-1.0)
    _wet.resize(count)
    multimesh = _batch(mesh,bounds,count)
    for i in count:
        multimesh.set_instance_transform(i,_rest[i])
    custom_aabb = bounds
    cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    visibility_range_end = 130.0 + bounds.size.length() * 0.5
    visibility_range_end_margin = 8.0
    var throat := CylinderMesh.new()
    throat.top_radius=1.0
    throat.bottom_radius=0.78
    throat.height=1.0
    throat.radial_segments=10
    throat.rings=1
    throat.cap_top=false
    throat.cap_bottom=false
    var film:=ShaderMaterial.new()
    film.shader=WATER
    throat.material=film
    _jets = _batch(throat,bounds,count)
    _jets.visible_instance_count=0
    var flow := MultiMeshInstance3D.new()
    flow.name = "OpenSeats"
    flow.multimesh = _jets
    flow.custom_aabb = bounds
    flow.cast_shadow = GeometryInstance3D.SHADOW_CASTING_SETTING_OFF
    flow.visibility_range_end = visibility_range_end
    add_child(flow)


static func _batch(mesh: Mesh, bounds: AABB, count:int) -> MultiMesh:
    var batch := MultiMesh.new()
    batch.transform_format=MultiMesh.TRANSFORM_3D
    batch.instance_count=count
    batch.mesh=mesh
    batch.custom_aabb=bounds
    return batch


## Manual progress matches the original screensaver. A negative value releases
## the override and the next sample resumes automatic preview animation.
func set_manual(fixture_index:int, progress:float=-1.0) -> bool:
    if not multimesh or not is_finite(progress):
        return false
    var i:=_slots.find(fixture_index * 4)
    if i<0:
        return false
    _held[i] = clampf(progress,0.0,1.0) if progress >= 0 else -1.0
    if progress >= 0:
        _turn(i, _held[i])
    _update_jets()
    return true


func _turn(i:int, amount:float) -> void:
    if _phase[i] == amount:
        return
    _phase[i]=amount
    # Same quintic easing and handedness as the native DX12 cap pass.
    var s:=amount*amount*amount*(amount*(amount*6.0-15.0)+10.0)
    var pose:=_rest[i]
    pose.basis = pose.basis * Basis(Vector3.BACK, -PI*s)
    multimesh.set_instance_transform(i, pose)


func _flowing(i: int, seconds: float) -> bool:
    # The hinge can stay open on a held signal. The connector only carries
    # the finite charge feeding the particles in airburst.gdshaderinc.
    return seconds >= 0.0 and seconds < _until[i] and _phase[i] >= 0.44


func _update_jets() -> void:
    var n:=0
    for i in _wet.size():
        if _flowing(i, _last):
            _jets.set_instance_transform(n,_throats[i])
            n+=1
    _jets.visible_instance_count=n


func sample(seconds:float, samples:PackedByteArray) -> void:
    if not multimesh or samples.size() <= _slots[-1] or not is_finite(seconds):
        return
    var dt := seconds - _last
    var seek := _last < 0.0 or dt < 0.0 or dt > MAX_STEP
    var dirty := seek
    for i in _slots.size():
        var high := samples[_slots[i]] > 0
        # Settled hinges have no work after the final parcel has left.
        # Check the previous time so we never skip the expiry frame.
        if not seek and high == bool(_wet[i]) and _until[i] <= _last and _phase[i] == float(_wet[i]):
            continue
        var was_flowing := _flowing(i, _last)
        var rising := high and not _wet[i]
        _wet[i] = int(high)
        var timing := _timings[i] if i < _timings.size() else Vector2(SHOT, -1.0)
        if seek:
            _until[i] = seconds + timing.x if high else -INF
        elif rising and (timing.y < 0.0 or seconds + 1e-7 >= _until[i] + timing.y):
            # As in Pulses, a rejected edge consumes the high state.
            _until[i] = seconds + timing.x
        if _held[i] < 0.0:
            var p := _phase[i]
            if seek:
                _turn(i, 1.0 if high else 0.0)
            elif high or seconds <= _until[i]:
                if p < 1.0:
                    _turn(i, minf(1.0, p + dt / timing.x))
            elif p > 0.0:
                var refill := timing.y if timing.y >= 0.0 else REFILL
                _turn(i, maxf(0.0, p - dt / refill) if refill > 0.0 else 0.0)
        if was_flowing != _flowing(i, seconds):
            dirty = true
    _last = seconds
    if dirty:
        _update_jets()
