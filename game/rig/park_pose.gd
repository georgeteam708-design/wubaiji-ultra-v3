extends RefCounted
## Local mechanical coordinates for an explicit visual shutdown. No DMX,
## valve, playback or inactivity state is read here. 0 = live, 1 = parked.
const FIXED := 0
const OASE := 1
const FRAME := 2
const DUCKBILL := 3
const CAP := 4
const HEAD_SECONDS := 3.2
const CAP_SECONDS := 1.8
const PARK_RAD := 2.0 * PI / 3.0


static func kind(fixture: Dictionary) -> int:
    var key: String = fixture.get("equipment_id", fixture.get("model_id", ""))
    match key:
        "jet_oase":
            return OASE
        "jet_duckbill", "jet_film":
            return DUCKBILL
        "jet_dual_rig", "jet_phoenix", "jet_dual_basic", "jet_three_axis", "jet_huaxin", "jet_hjc":
            return FRAME
        "jet_air_rig":
            return CAP
    if key.is_empty():
        match fixture.get("family", ""):
            "two_axis_jet", "three_axis_fan", "mdd_three_axis":
                return FRAME
            "fan_jet", "water_film":
                return DUCKBILL
            "airburst":
                return CAP
        if fixture.get("role") == "airburst":
            return CAP
    return FIXED


static func lamp_mount(fixture: Dictionary) -> String:
    var model := kind(fixture)
    if model in [FIXED, CAP]:
        return "fixed"
    var mount: String = fixture.get("lamp_mount", "")
    if mount in ["frame", "fixed", "sleeve"]:
        return mount
    if model == OASE:
        return "sleeve"
    return "fixed"


static func _unit(value: float) -> float:
    return clampf(value, 0.0, 1.0) if is_finite(value) else 0.0


static func smoother(value: float) -> float:
    var t := _unit(value)
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


static func advance(model: int, progress: float, parked: bool, delta: float) -> float:
    if model == FIXED:
        return 0.0
    var t := _unit(progress)
    if not is_finite(delta) or delta <= 0.0:
        return t
    var duration := CAP_SECONDS if model == CAP else HEAD_SECONDS
    var step := delta / duration
    # Snap only the destination. Accumulated frame fractions otherwise hold
    # the override for an extra tick at e.g. 30 or 120 Hz.
    if parked:
        return 1.0 if t + step >= 1.0 - 1.0e-9 else t + step
    return 0.0 if t - step <= 1.0e-9 else t - step


static func cap_open(progress: float, live_open := 1.0) -> float:
    # The Godot mesh is seated at phase zero. Start from its actual working
    # phase so an already closed cover never flips open on shutdown. The
    # hinge already applies quintic easing around its individual pin.
    return _unit(live_open) * (1.0 - _unit(progress))


static func live_angles(axis: Vector3) -> Vector3:
    # Match aim() in nozzle.gdshader at hand-off, including its pole choice.
    if not axis.is_finite() or axis.length_squared() < 1.0e-10:
        return Vector3.ZERO
    var direction := axis.normalized()
    var r := Vector2(direction.y, direction.z).length()
    var x := atan2(direction.z, direction.y) if r > 0.0001 else 0.0
    return Vector3(x, 0.0, atan2(-direction.x, r))


static func angles(model: int, progress: float, live := Vector3.ZERO) -> Vector3:
    if model == FIXED or model == CAP:
        return Vector3.ZERO
    var t := _unit(progress)
    if t <= 0.0:
        return live
    if model == OASE:
        # Bring the sleeve and all three lenses to horizontal together. At
        # the inner joint's quarter turn the outlet lies on the outer axis.
        # Return the yoke only after that crossing so the bore ends downward.
        if t <= 0.5:
            return live.lerp(Vector3(PI * 0.5, 0, 0), smoother(t * 2.0))
        var outer := PI * 0.5 * (1.0 - smoother((t - 0.75) * 4.0))
        return Vector3(outer, 0.0, PI * smoother(t * 2.0 - 1.0))
    if model == DUCKBILL:
        # Centre the wide lip before dipping it. A lateral flourish would
        # sweep the sheet and its flanges across neighbouring heads.
        var centre := 1.0 - smoother(t / 0.36)
        return Vector3(lerpf(live.x, PARK_RAD, smoother((t - 0.24) / 0.76)), live.y * centre, live.z * centre)
    # Preserve the two-axle half-circle used by NozzleScreensaver.
    var s := smoother(t)
    var arc := 0.5 * sin(PI * s)
    var along := 0.5 * (1.0 - cos(PI * s))
    return Vector3(lerpf(live.x, PARK_RAD, along) + live.z * arc,
        live.y * (1.0 - s), live.z * (1.0 - along) + (PARK_RAD - live.x) * arc)


static func basis(rotation: Vector3, outer := false) -> Basis:
    var yoke := Basis(Vector3.RIGHT, rotation.x)
    if outer:
        return yoke
    return yoke * Basis(Vector3.BACK, rotation.z) * Basis(Vector3.UP, rotation.y)


static func lamp_basis(fixture: Dictionary, rotation: Vector3) -> Basis:
    # Fixed optics stay in installation space. A frame uses a separate
    # lens pivot, a sleeve the central pivot, both with the same rotation.
    return Basis.IDENTITY if lamp_mount(fixture) == "fixed" else basis(rotation)
