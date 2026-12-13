extends RefCounted
## A private, one-row override beside the immutable playback history. Each
## texel is outer X, inner Z, override enabled, lamp brightness. Radians are
## kept unwrapped so a half-turn survives the direction-vector singularity.
const Pose := preload("res://rig/park_pose.gd")
const OFF := Color(0, 0, 0, 1)
var texture: ImageTexture
var image: Image
var active := false
var progress := 0.0
var closed := false
var cap_progress := 0.0

var _motors := PackedInt32Array()
var _models := PackedInt32Array()
var _inverse: Array[Basis] = []
var _live := PackedVector3Array()
var _has_cap := false


func setup(fixtures: Array, axes: Image, row: int) -> void:
    _motors.clear()
    _models.clear()
    _inverse.clear()
    _live.clear()
    _has_cap = false
    progress = 0.0
    cap_progress = 0.0
    active = false
    closed = false
    var width := axes.get_width() if axes else 0
    var found := PackedByteArray()
    found.resize(width)
    for fixture: Dictionary in fixtures:
        var model := Pose.kind(fixture)
        if model == Pose.CAP:
            _has_cap = true
            continue
        var motor := int(fixture.get("direction_index", -1))
        if model == Pose.FIXED or motor < 0 or motor >= width or found[motor]:
            continue
        found[motor] = 1
        _motors.append(motor)
        _models.append(model)
        var xyz: Array = fixture.get("rotation_deg", [0, 0, 0])
        var rotation := Vector3(xyz[0], xyz[1], xyz[2]) * (PI / 180.0)
        _inverse.append(Basis.from_euler(rotation).transposed())
    _live.resize(_motors.size())
    _snapshot(axes, row)
    image = Image.create_empty(maxi(1, width), 1, false, Image.FORMAT_RGBAF)
    image.fill(OFF)
    texture = ImageTexture.create_from_image(image)


func _snapshot(axes: Image, row: int) -> void:
    if not axes or axes.is_empty():
        return
    var line := posmod(row, axes.get_height())
    for i in _motors.size():
        var motor := _motors[i]
        if motor >= axes.get_width():
            continue
        var px := axes.get_pixel(motor, line)
        var raw := Vector3(px.r, px.g, px.b) * 255.0 - Vector3.ONE * 128.0
        if raw.length_squared() > 0.2:
            _live[i] = Pose.live_angles(_inverse[i] * raw)
        else:
            _live[i] = Vector3.ZERO


func begin(axes: Image, row: int) -> void:
    # On a mid-stroke reversal retain the original live endpoint. Once
    # parked, a seek can safely choose a new wake endpoint without a jump.
    if not image or (active and not closed):
        return
    _snapshot(axes, row)
    active = true
    _publish()


func advance(delta: float, close: bool) -> bool:
    if not active or not is_finite(delta) or delta <= 0.0:
        return false
    if closed and close:
        return false
    var previous := progress
    var cap_before := cap_progress
    var model := Pose.CAP if _motors.is_empty() and _has_cap else Pose.FRAME
    progress = Pose.advance(model, progress, close, delta)
    cap_progress = Pose.advance(Pose.CAP, cap_progress, close, delta) if _has_cap else progress
    closed = progress >= 1.0 and cap_progress >= 1.0
    active = close or progress > 0.0 or cap_progress > 0.0
    if active and previous == progress and cap_before == cap_progress:
        return false
    _publish()
    return true


func _publish() -> void:
    if _motors.is_empty():
        return
    var brightness := 1.0 - Pose.smoother(progress)
    for i in _motors.size():
        var pixel := OFF
        if active:
            var rotation := Pose.angles(_models[i], progress, _live[i])
            pixel = Color(rotation.x, rotation.z, 1.0, brightness)
        image.set_pixel(_motors[i], 0, pixel)
    texture.update(image)
