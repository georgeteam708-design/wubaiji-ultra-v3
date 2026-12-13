extends SceneTree
## Godot --headless --path game --script <absolute path to this file>
const Park := preload("res://rig/park_pose.gd")
const Driver := preload("res://rig/park_driver.gd")
var _checks := 0
var _failures := 0


func _initialize() -> void:
    _mechanisms()
    _drive()
    _cap_only()
    for fps in [30, 60, 120]:
        var p := 0.0
        for step in roundi(Park.HEAD_SECONDS * fps):
            p = Park.advance(Park.OASE, p, true, 1.0 / fps)
        _check(p == 1.0, "exact close time %d fps" % fps)
        for step in roundi(Park.HEAD_SECONDS * fps):
            p = Park.advance(Park.OASE, p, false, 1.0 / fps)
        _check(p == 0.0, "exact release time %d fps" % fps)
    print("PARK checks=", _checks, " failures=", _failures)
    quit(0 if _failures == 0 else 1)


func _check(ok: bool, label: String) -> void:
    _checks += 1
    if not ok:
        _failures += 1
        push_error(label)


func _mechanisms() -> void:
    var rig := {"equipment_id":"jet_oase"}
    _check(Park.kind(rig) == Park.OASE and Park.lamp_mount(rig) == "sleeve", "coaxial ring")
    var live := Vector3(0.32, -0.21, -0.15)
    _check(Park.angles(Park.OASE, 0.0, live) == live, "start at live command")
    var side := Park.angles(Park.OASE, 0.5, live)
    _check(Park.basis(side).y.is_equal_approx(Vector3.BACK), "sleeve reaches horizontal before turning")
    var pole := Park.angles(Park.OASE, 0.75, live)
    var carriage := Park.basis(pole)
    _check(carriage.y.is_equal_approx(Vector3.LEFT), "inner quarter turn")
    _check(carriage.z.is_equal_approx(Vector3.DOWN), "frame roll preserved at the pole")
    _check(Park.basis(pole, true).x.is_equal_approx(Vector3.RIGHT), "yoke has no inner-axis rotation")
    var end := Park.angles(Park.OASE, 1.0, live)
    _check(is_equal_approx(end.z, PI) and Park.basis(end).y.is_equal_approx(Vector3.DOWN),
        "complete 180 degree inner stroke to downward seat")
    var pin := Vector3(-0.185, 0.759, 0)
    var lens := Vector3(-0.185, 0.998, 0.149)
    var tip := Vector3(-0.185, 1.404, 0)
    for step in range(0, 101, 5):
        var p := step / 100.0
        var rotation := Park.angles(Park.OASE, p, live)
        var head := Park.basis(rotation)
        var plate := Park.lamp_basis(rig, rotation)
        var sleeve := pin + head * (tip - pin)
        var glass := pin + plate * (lens - pin)
        _check(is_equal_approx(glass.distance_to(sleeve), lens.distance_to(tip)), "rigid glass at %d" % step)
        _check(p < 0.5 or head.y.y < 0.0001, "outlet stays below horizon at %d" % step)
    _check(Park.angles(Park.OASE, 0.5001, live).distance_to(side) < 0.00001, "soft stage handoff")
    _check(Park.angles(Park.OASE, 0.9999, live).distance_to(end) < 0.00001, "soft stop")
    for key in ["jet_dual_rig", "jet_duckbill", "jet_phoenix"]:
        _check(Park.lamp_mount({"equipment_id":key}) == "fixed", "unassigned lamps stay still on " + key)
        _check(Park.lamp_mount({"equipment_id":key, "lamp_mount":"frame"}) == "frame", "explicit gimbal on " + key)
    _check(Park.lamp_mount({"equipment_id":"jet_oase","lamp_mount":"fixed"}) == "fixed", "explicit OASE override")
    var fixed := {"equipment_id":"jet_dual_rig", "lamp_mount":"fixed"}
    var swing := Park.angles(Park.kind(fixed), 0.5)
    _check(swing.is_equal_approx(Vector3(PI/3, 0, PI/3)), "native two-axis half-circle")
    _check(Park.lamp_basis(fixed, swing) == Basis.IDENTITY, "fixed lamps ignore head motion")
    fixed.lamp_mount = "frame"
    _check(Park.lamp_basis(fixed, swing).is_equal_approx(Park.basis(swing)), "articulated frame follows")
    var duck := Park.kind({"equipment_id":"jet_duckbill", "lamp_mount":"fixed"})
    var centred := Park.angles(duck, 0.5, live)
    _check(duck == Park.DUCKBILL and is_zero_approx(centred.z) and centred.x > live.x, "wide lip clears")
    _check(Park.angles(duck, 1.0).is_equal_approx(Vector3(Park.PARK_RAD, 0, 0)), "duckbill resting angle")
    _check(Park.kind({"equipment_id":"light_rgbw"}) == Park.FIXED, "lamp is not a head")
    _check(Park.kind({"equipment_id":"my_jet_oase"}) == Park.FIXED, "no model name guessing")
    _check(Park.live_angles(Vector3.ZERO).is_zero_approx(), "missing heading uses bind pose")


func _encode(axis: Vector3) -> Color:
    var packed := (axis * 127.0 + Vector3.ONE * 128.0) / 255.0
    return Color(packed.x, packed.y, packed.z, 1.0)


func _drive() -> void:
    var motion := Driver.new()
    var axes := Image.create_empty(4, 3, false, Image.FORMAT_RGBAH)
    axes.fill(_encode(Vector3.UP))
    var installation := Basis.from_euler(Vector3(0.2, -1.0, 0.3))
    var live := Vector3(0.21, 0, -0.27)
    axes.set_pixel(3, 2, _encode(installation * Park.basis(live).y))
    var saved := axes.get_data()
    var mounts := [
        {"equipment_id":"jet_duckbill","direction_index":1,"lamp_mount":"fixed"},
        {"equipment_id":"jet_air_rig"},
        {"equipment_id":"jet_oase","direction_index":3,
            "rotation_deg":[rad_to_deg(0.2),rad_to_deg(-1.0),rad_to_deg(0.3)]},
        {"equipment_id":"light_rgbw","direction_index":2},
        {"equipment_id":"jet_oase","direction_index":4}
    ]
    var original := mounts.duplicate(true)
    motion.setup(mounts, axes, 0)
    _check(motion.image.get_size() == Vector2i(4,1) and motion.image.get_format() == Image.FORMAT_RGBAF,
        "original motor columns and uncompressed local angles")
    _check(not motion.active and not motion.advance(20.0, true), "explicit command required")
    motion.begin(axes, -1)
    var texture := motion.texture
    var first := motion.image.get_pixel(3, 0)
    _check(Vector2(first.r, first.g).distance_to(Vector2(live.x, live.z)) < 0.002, "world to mount snapshot")
    _check(first.b == 1.0 and first.a == 1.0 and motion.active, "initial handoff")
    _check(motion.image.get_pixel(2, 0).b == 0.0, "fixed lamps not registered")
    _check(motion.advance(1.6, true) and is_equal_approx(motion.progress, 0.5), "head uses 3.2 seconds")
    _check(motion.image.get_pixel(3, 0).is_equal_approx(Color(PI/2, 0, 1, 0.5)), "side posture and lamp fade")
    _check(motion.cap_progress > 0.8 and motion.cap_progress < 1.0, "cap uses 1.8 seconds")
    var checkpoint := motion.image.get_data()
    motion.advance(0.32, true)
    motion.begin(axes, 0)
    motion.advance(0.32, false)
    _check(motion.image.get_data() == checkpoint, "reverse mid-stroke along the very same path")
    motion.advance(3.2, true)
    _check(motion.closed and motion.active and not motion.advance(0.2, true), "latched without redundant uploads")
    _check(motion.image.get_pixel(3, 0).is_equal_approx(Color(0, PI, 1, 0)), "signed radians survive texture")
    _check(motion.image.get_pixel(1, 0).is_equal_approx(Color(Park.PARK_RAD, 0, 1, 0)), "fixed lamp, moving head")
    motion.begin(axes, 2)
    motion.advance(3.1999, false)
    _check(motion.image.get_pixel(3, 0).is_equal_approx(first), "no pop before release")
    motion.advance(0.01, false)
    _check(not motion.active and not motion.closed and motion.image.get_pixel(3, 0) == Driver.OFF,
        "playback resumes with no override")
    _check(motion.texture == texture, "reuse the same texture")
    _check(mounts == original and axes.get_data() == saved, "never alter commands or installations")


func _cap_only() -> void:
    var motion := Driver.new()
    motion.setup([{"equipment_id":"jet_air_rig"}], null, 0)
    motion.begin(null, 0)
    motion.advance(0.9, true)
    _check(is_equal_approx(Park.cap_open(motion.cap_progress), 0.5), "linear command for eased hinge")
    _check(is_equal_approx(Park.cap_open(motion.cap_progress, 0.4), 0.2), "start from current cover phase")
    _check(Park.cap_open(motion.cap_progress, 0.0) == 0.0, "dry caps never open during shutdown")
    motion.advance(0.9, true)
    _check(Park.cap_open(motion.cap_progress) == 0.0, "cover fully seated while parked")
    _check(motion.closed and motion.cap_progress == 1.0 and motion.texture.get_width() == 1, "cap-only stage")
    motion.setup([], null, 0)
    _check(not motion.active and not motion.closed and not motion.advance(1.0, false), "clear old show")
