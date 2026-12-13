extends SceneTree
## The short column between the hinge and the launch point must end with the
## finite charge, even when the recorded valve is briefer or held for seconds.
const Cap := preload("res://rig/cap.gd")
var _failures := 0
var _checks := 0


func _check(ok: bool, message: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(message)


func _caps() -> Cap:
    # A pair of hinge and throat batches, independent of private models.
    # The first programme slot belongs to a different device.
    var cap := Cap.new()
    cap._slots = PackedInt32Array([4, 8])
    cap._timings = PackedVector2Array([Vector2(0.12, -1), Vector2(0.12, 0.30)])
    cap._phase.resize(2)
    cap._until.resize(2)
    cap._held.resize(2)
    cap._held.fill(-1)
    cap._wet.resize(2)
    for i in 2:
        var pose := Transform3D(Basis.IDENTITY, Vector3(i, 0, 0))
        cap._rest.append(pose)
        cap._throats.append(pose)
    cap.multimesh = cap._batch(BoxMesh.new(), AABB(), 2)
    cap._jets = cap._batch(BoxMesh.new(), AABB(), 2)
    cap._jets.visible_instance_count = 0
    return cap


func _initialize() -> void:
    var cap := _caps()
    var off := PackedByteArray([255,0,0,0, 0,255,255,255, 0,255,255,255])
    var both := off.duplicate()
    both[4] = 1
    both[8] = 255
    var held := off.duplicate()
    held[8] = 255
    var original := held.duplicate()
    cap.sample(0.0, off)
    cap.sample(1.0 / 30, both)
    _check(cap._jets.visible_instance_count == 0, "sealed at the leading edge")
    cap.sample(2.0 / 30, held)
    _check(cap._jets.visible_instance_count == 2, "single-frame trigger still supplies the rising jet")
    cap.sample(4.0 / 30, held)
    _check(cap._jets.visible_instance_count == 2, "the charge lasts for its shot interval")
    cap.sample(5.0 / 30, held)
    _check(cap._jets.visible_instance_count == 0, "a sustained trigger does not leave a column")
    _check(cap._phase[1] == 1.0, "held hinge remains open after the charge ends")
    cap.sample(0.2, off)
    cap.sample(0.25, both)
    _check(cap._jets.visible_instance_count == 1, "legacy edge accepted, authored refill rejects the other")
    _check(cap._flowing(0, 0.25) and not cap._flowing(1, 0.25), "accepted slot keeps its bank index")
    cap.sample(0.5, held)
    _check(cap._jets.visible_instance_count == 0, "suppressed high is not queued")
    cap.sample(0.52, off)
    cap.sample(0.60, held)
    _check(cap._jets.visible_instance_count == 1, "fresh edge after refill")
    cap.set_manual(2, 0.0)
    _check(cap._jets.visible_instance_count == 0, "manual closure masks flow")
    cap.set_manual(2, 1.0)
    _check(cap._jets.visible_instance_count == 1, "opening exposes the live charge")
    cap.sample(0.76, held)
    _check(cap._jets.visible_instance_count == 0, "manual pose cannot extend the charge")
    cap.set_manual(2)
    cap.sample(2.0, held)
    _check(cap._jets.visible_instance_count == 1, "seek primes the current high")
    cap.sample(0.0, off)
    _check(cap._jets.visible_instance_count == 0, "backward seek clears stale flow")
    _check(held == original and cap._slots == PackedInt32Array([4,8]), "preserve bank and fixture columns")
    cap.free()
    print("CAP_FLOW checks=", _checks, " failures=", _failures)
    quit(0 if _failures == 0 else 1)
