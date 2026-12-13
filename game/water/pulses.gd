extends RefCounted
## Index the recorded water channel once. Each occupied column stores only its
## rising edges. A held valve (even with changing pressure) cannot retrigger.
const HISTORY := 8
const DEFAULT_SHOT := 0.12
const EMPTY := Color(0.0, 0.0, 0.0, 0.0)

var _material: ShaderMaterial
var _image: Image
var _texture: ImageTexture
var _slots := PackedInt32Array()
var _frames: Array[PackedInt32Array] = []
var _pressures: Array[PackedByteArray] = []
var _shots := PackedFloat32Array()
var _cursor := PackedInt32Array()
var _fps := 0.0
var _length := 0
# A seek anywhere in this half-open interval would produce identical pixels.
var _begin := -1
var _end := -1


static func shot_seconds(fixture: Dictionary) -> float:
    var value: Variant = fixture.get("shot_seconds", fixture.get("shot", DEFAULT_SHOT))
    if (value is float or value is int) and is_finite(value) and value > 0.0:
        return maxf(0.00001, value)
    return DEFAULT_SHOT


static func refill_seconds(fixture: Dictionary, fallback: float) -> float:
    var value: Variant = fixture.get("refill_seconds", fixture.get("refill"))
    if (value is float or value is int) and is_finite(value) and value >= 0.0:
        return value
    return fallback


func _unbind() -> void:
    if _material:
        _material.set_shader_parameter("has_burst_events", false)
        _material.set_shader_parameter("burst_events", null)
    _material = null
    _texture = null
    _image = null
    _slots.clear()
    _frames.clear()
    _pressures.clear()
    _shots.clear()
    _cursor.clear()
    _begin = -1
    _end = -1


func setup(material: ShaderMaterial, fixtures: Array, bank: PackedByteArray, fps: float) -> void:
    _unbind()
    if not material:
        return
    _material = material
    material.set_shader_parameter("has_burst_events", false)
    material.set_shader_parameter("burst_events", null)
    var stride := fixtures.size() * 4
    if stride == 0 or bank.is_empty() or bank.size() % stride or not is_finite(fps) or fps <= 0.0:
        return
    _fps = fps
    _length = bank.size() / stride
    for slot in fixtures.size():
        var fixture: Dictionary = fixtures[slot]
        if fixture.get("role") != "airburst" or not fixture.get("active", true):
            continue
        _index(slot, fixture, bank, stride)
    if _slots.is_empty():
        return
    _cursor.resize(_slots.size())
    _image = Image.create_empty(fixtures.size(), HISTORY, false, Image.FORMAT_RGBAF)
    _image.fill(EMPTY)
    _resolve(0)
    _texture = ImageTexture.create_from_image(_image)
    material.set_shader_parameter("burst_events", _texture)
    material.set_shader_parameter("has_burst_events", true)


func _index(slot: int, fixture: Dictionary, bank: PackedByteArray, stride: int) -> void:
    var frames := PackedInt32Array()
    var pressures := PackedByteArray()
    var shot := shot_seconds(fixture)
    var refill := refill_seconds(fixture, -1.0)
    # Older recordings have no refill field and retain every rising edge.
    # Compare in frames so a release exactly at the boundary is accepted.
    var cycle := (shot + refill) * _fps if refill >= 0.0 else 0.0
    var ready := 0.0
    var offset := slot * 4
    var high := false
    for frame in _length:
        var pressure := bank[offset]
        # In the native unprofiled cycle the threshold is 0.003, below 1/255.
        if pressure > 0 and not high and frame + 1e-7 >= ready:
            frames.append(frame)
            pressures.append(pressure)
            ready = frame + cycle
        # A rejected edge still consumes the high state. Never queue a shot.
        high = pressure > 0
        offset += stride
    if frames.is_empty():
        return
    _shots.append(shot)
    _slots.append(slot)
    _frames.append(frames)
    _pressures.append(pressures)


func sample(seconds: float) -> void:
    if not _texture or not is_finite(seconds):
        return
    var tick := floori(clampf(seconds * _fps, -1.0, _length - 1))
    if tick >= _begin and tick < _end:
        return
    _resolve(tick)
    _texture.update(_image)


func _resolve(tick: int) -> void:
    _begin = -1
    _end = _length
    for i in _slots.size():
        var frames := _frames[i]
        var count := frames.bsearch(tick, false)
        if count > 0:
            _begin = maxi(_begin, frames[count - 1])
        if count < frames.size():
            _end = mini(_end, frames[count])
        if count == _cursor[i]:
            continue
        var pressures := _pressures[i]
        # On rewind, clear rows that used to refer to now-future events.
        for row in mini(HISTORY, maxi(count, _cursor[i])):
            var event := count - 1 - row
            var pixel := EMPTY
            if event >= 0:
                pixel = Color(frames[event] / _fps, pressures[event] / 255.0, _shots[i], 0.0)
            _image.set_pixel(_slots[i], row, pixel)
        _cursor[i] = count
